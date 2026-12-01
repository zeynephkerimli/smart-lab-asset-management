"""
models_patterns.py — Business logic layer
=========================================
Smart Lab Asset Management System  (Report Section 7: layered architecture)

    ui_screens.py       presentation  «boundary»   screens only (CustomTkinter)
    models_patterns.py  business      «control» / «entity» classes + Strategy / Observer
    database.py         data access   the only file with SQL

No GUI code and no SQL in this file, so test_suite.py can test it with pytest
without opening a window (a fake database object can be passed in).

Sections (each member edits only their own section, Risk R1):
    1) Shared: AppError, role rules                     — Member 2
    2) AuthService  (sign in / sign up / reset, FR-01)  — Member 2
    3) HomeService  (main menu data + Home buttons)     — Member 2
    3b) ReservationService (Lab Sessions, Bookings,
        Approvals, step 7)                              — Member 2
    4) Strategy (Check-Out stock calculation) and
       Observer (stock / breakage alerts)                — Member 3 (to be added)
"""

from __future__ import annotations

import secrets
import time
from datetime import datetime, timedelta
from typing import Callable, Optional

from database import DatabaseError, get_db


# =====================================================================
# 1) SHARED  (error type for the screens, rules per role)
# =====================================================================
# Only what the login rules need. The screen texts (icons, colours, hints) stay in ui_screens.py.
ROLE_RULES: dict[str, dict] = {
    "UNDERGRAD": {"title": "Undergraduate Student", "is_student": True,
                  "login_label": "Student number", "id_label": "Student number"},
    "GRAD": {"title": "Graduate Student", "is_student": True,
             "login_label": "Student number", "id_label": "Student number"},
    "INSTRUCTOR": {"title": "Instructor", "is_student": False,
                   "login_label": "E-mail", "id_label": "Staff ID"},
    "LAB_ADMIN": {"title": "Lab Admin", "is_student": False,
                  "login_label": "E-mail", "id_label": "Admin ID"},
}

MIN_PASSWORD = 6   # database.py accepts 4, the sign-up design asks for 6

CONNECTION_MESSAGE = "Cannot connect to the database. Check your internet connection and try again."
NO_URL_MESSAGE = "DATABASE_URL is missing. Check the .env file in the project folder."


class AppError(Exception):
    """A message that can be shown on the screen.
    kind: "empty" | "wrong" | "wrong_role" | "connection" | "error" """

    def __init__(self, message: str, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


def _friendly(exc: Exception) -> AppError:
    text = str(exc)
    print(f"[database] {text}")           # the full reason, for the terminal (not shown on screen)
    if "DATABASE_URL" in text:
        return AppError(NO_URL_MESSAGE, "connection")
    if text.startswith("Cannot connect") or "server closed" in text or "connection already closed" in text:
        return AppError(CONNECTION_MESSAGE, "connection")
    if "already exists" in text:
        return AppError("This student number or e-mail is already registered. "
                          "Try signing in, or use \u201cForgot password?\u201d.", "error")
    return AppError(text, "error")


def label_lower(label: str) -> str:
    """'Student number' -> 'student number', but 'Staff ID' stays 'Staff ID'."""
    return label if "ID" in label else label.lower()


def _a(word: str) -> str:
    return ("an " if word[0].lower() in "aeiou" else "a ") + word


def generate_password() -> str:
    """Easy-to-read random password, e.g. Lab-7kQ2-mX (no 0/O, 1/l/I)."""
    chars = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    part1 = "".join(secrets.choice(chars) for _ in range(4))
    part2 = "".join(secrets.choice(chars) for _ in range(2))
    return f"Lab-{part1}-{part2}"


# =====================================================================
# 2) AUTH SERVICE  (FR-01)
# =====================================================================
class AuthService:
    """«control» Sign in / sign up / forgotten password (FR-01). Talks only to database.py."""

    def __init__(self, db=None):
        self._db = db                     # tests can pass a fake database here

    @property
    def db(self):
        if self._db is None:
            self._db = get_db()           # raises DatabaseError if DATABASE_URL is missing
        return self._db

    def _call(self, func: Callable, *args, **kwargs):
        try:
            return func(*args, **kwargs)
        except DatabaseError as exc:
            raise _friendly(exc) from exc

    # ---- Sign In (FR-01) ---------------------------------------------
    def sign_in(self, role: str, login: str, password: str) -> dict:
        info = ROLE_RULES[role]
        login = login.strip()
        if not login or not password:
            raise AppError(f"Please enter your {label_lower(info['login_label'])} and password.", "empty")
        if info["is_student"] and "@" in login:
            raise AppError("Students sign in with their student number, not their e-mail.", "wrong")
        if not info["is_student"] and "@" not in login:
            raise AppError("Instructors and the Lab Admin sign in with their e-mail address.", "wrong")

        user = self._call(lambda: self.db.authenticate(login, password))
        if user is None:
            raise AppError(f"That {label_lower(info['login_label'])} or password is not correct. "
                             "Please try again.", "wrong")
        if user["role"] != role:          # e.g. a Graduate number on the Undergraduate page
            raise AppError(f"This account is not {_a(info['title'])} account. "
                             "Go back and choose the right sign-in type.", "wrong_role")
        return user

    # ---- Sign Up (students only) ---------------------------------------
    def sign_up(self, role: str, full_name: str, school_no: str, email: str,
                password: str, confirm: str, department: str,
                phone: str = "", class_year: Optional[int] = None,
                semester: Optional[str] = None) -> dict:
        if role not in ("UNDERGRAD", "GRAD"):
            raise AppError("Only students can create an account here.")
        full_name, school_no, email, phone = (full_name.strip(), school_no.strip(),
                                              email.strip(), phone.strip())
        if not (full_name and school_no and email and password):
            raise AppError("Please fill in full name, student number, e-mail and password.", "empty")
        if "@" not in email or "." not in email.split("@")[-1]:
            raise AppError("E-mail address is not valid.")
        if len(password) < MIN_PASSWORD:
            raise AppError(f"Password must be at least {MIN_PASSWORD} characters.")
        if password != confirm:
            raise AppError("The two passwords are not the same.")
        if role == "UNDERGRAD":
            if not class_year or not semester:
                raise AppError("Please choose your class year and semester.", "empty")
        else:
            class_year = semester = None
        return self._call(lambda: self.db.add_user(
            full_name, school_no, email, role, password, department=department,
            phone=phone or None, class_year=class_year, semester=semester))

    # ---- Forgotten password -------------------------------------------
    def reset_forgotten_password(self, role: str, id_no: str, email: str,
                                 new_password: str) -> None:
        """The user proves who they are with ID number + e-mail, then sets a new password.
        Uses get_users + reset_password from database.py."""
        info = ROLE_RULES[role]
        id_no, email = id_no.strip(), email.strip()
        if not id_no or not email:
            raise AppError(f"Please enter your {label_lower(info['id_label'])} and e-mail.", "empty")
        if len(new_password) < MIN_PASSWORD:
            raise AppError(f"Password must be at least {MIN_PASSWORD} characters.")
        users = self._call(lambda: self.db.get_users(role))
        match = next((u for u in users
                      if u["school_no"] == id_no and (u["email"] or "").lower() == email.lower()),
                     None)
        if match is None:
            raise AppError(f"No {info['title']} account has that {label_lower(info['id_label'])} "
                             "and e-mail. Check both and try again.", "wrong")
        self._call(lambda: self.db.reset_password(match["user_id"], new_password))


# =====================================================================
# 3) HOME SERVICE  (main menu, step 4)
# =====================================================================
# ---- small helpers used by HomeService (and by the Home screen) ----------
def is_bench(name: str) -> bool:
    return (name or "").startswith("Lab Bench")


def fmt_qty(qty, unit: str = "PIECE") -> str:
    """Decimal('50.00'), 'ML' -> '50 ml'   |   Decimal('2'), 'PIECE' -> '2'"""
    try:
        q = float(qty)
    except (TypeError, ValueError):
        return ""
    text = str(int(q)) if q == int(q) else f"{q:g}"
    return f"{text} ml" if unit == "ML" else text


def split_items(items: list[dict]) -> tuple[str, list[tuple[str, str]]]:
    """Reservation items -> ('Lab Bench 2', [('NaOH 0.1 M', '50 ml'), ...])"""
    bench = next((i["name"] for i in items if is_bench(i.get("name", ""))), "")
    rows = [(i["name"], fmt_qty(i.get("requested_qty", i.get("qty")), i.get("unit", "PIECE")))
            for i in items if not is_bench(i.get("name", ""))]
    return bench, rows


def session_materials(session_items: list[dict], template_mats: list[dict]) -> list[tuple[str, str]]:
    """What each student of a lab session gets: [('NaOH 0.1 M', '50 ml'), ...].
    v17: the instructor can edit the template's list when creating the session; the edited
    list is saved as the session's own items (devices + glassware + chemicals, quantity per
    student). Older sessions only have benches + devices -> the template's list is used."""
    own = [i for i in session_items if not is_bench(i.get("name", ""))]
    if any(i.get("category") != "DEVICE" for i in own):
        return split_items(own)[1]
    return split_items(template_mats)[1]


def has_own_materials(session_items: list[dict]) -> bool:
    return any(not is_bench(i.get("name", "")) and i.get("category") != "DEVICE" for i in session_items)


class HomeService:
    """«control» Collects the Home page data for each role and runs the Home buttons.
    Every database call goes through database.py (shares AuthService's connection)."""

    def __init__(self, base: AuthService):
        self.base = base

    @property
    def db(self):
        return self.base.db

    def _call(self, func: Callable, *args, **kwargs):
        return self.base._call(func, *args, **kwargs)

    # ---- badges on the left menu ---------------------------------------
    def badges(self, user: dict, known: Optional[dict] = None) -> dict[str, int]:
        """known: counts the caller already has (no need to ask the database again)."""
        uid, role = user["user_id"], user["role"]
        known = known or {}
        out = {"inbox": self._call(lambda: self.db.get_unread_count(uid))}
        if role == "INSTRUCTOR":
            out["approvals"] = known["approvals"] if "approvals" in known else \
                len(self._call(lambda: self.db.get_pending_approvals(uid)))
        if role == "LAB_ADMIN":
            out["alerts"] = len(self._call(self.db.get_stock_alerts))
            out["petitions"] = len(self._call(lambda: self.db.get_feedback(status="OPEN")))
        return out

    # ---- Home page data ------------------------------------------------
    def home_data(self, user: dict) -> dict:
        role = user["role"]
        loader = {"UNDERGRAD": self._undergrad, "GRAD": self._graduate,
                  "INSTRUCTOR": self._instructor, "LAB_ADMIN": self._lab_admin}[role]
        data = loader(user)
        # the instructor's Home already loaded the waiting requests: reuse their number
        known = {"approvals": data["recents_total"]} if role == "INSTRUCTOR" else None
        data["badges"] = self.badges(user, known)
        return data

    def _my_reservations(self, user: dict, limit: int = 4,
                         rows: Optional[list[dict]] = None) -> tuple[list[dict], int]:
        """rows: the user's reservations if the caller already loaded them."""
        if rows is None:
            rows = self._call(lambda: self.db.get_user_reservations(user["user_id"]))
        # newest first from the database; show the ones that still need something first
        order = {"CHECKED_IN": 0, "APPROVED": 1, "PENDING_APPROVAL": 2, "REPORTED": 3}
        rows = sorted(rows, key=lambda r: order.get(r["status"], 9))
        shown = rows[:limit]
        # ONE query for the items of all shown reservations (not one query per reservation)
        items = self._call(lambda: self.db.get_reservation_items_many(
            [r["reservation_id"] for r in shown]))
        out = []
        for r in shown:
            bench, materials = split_items(items.get(r["reservation_id"], []))
            out.append({**r, "bench": bench, "materials": materials})
        return out, len(rows)

    def _undergrad(self, user: dict) -> dict:
        recents, total = self._my_reservations(user)
        today = datetime.now().astimezone().date()
        sessions = []
        for week in (today, today + timedelta(days=7)):          # this week + next week
            sessions += self._call(lambda w=week: self.db.get_week_sessions(user["user_id"], w))
        # ONE query for the materials of all templates on the cards
        mats = self._call(lambda: self.db.get_template_materials_many(
            {s["template_id"] for s in sessions}))
        s_items = self._call(lambda: self.db.get_reservation_items_many(
            [s["session_id"] for s in sessions]))
        for s in sessions:
            s["materials"] = session_materials(s_items.get(s["session_id"], []), mats.get(s["template_id"], []))
        return {"recents": recents, "recents_total": total, "grid": sessions}

    def _graduate(self, user: dict) -> dict:
        # v6: lower row = devices and lab benches with today's free times (draft "Graduate Home", B)
        rows = self._call(lambda: self.db.get_user_reservations(user["user_id"]))
        recents, total = self._my_reservations(user, rows=rows)
        return {"recents": recents, "recents_total": total, "grid": self._bookable_today(rows)}

    DAY_START, DAY_END, LOOK_AHEAD = 8, 20, 4       # lab hours; how many hours the cards look ahead

    def _bookable_today(self, my_rows: list[dict]) -> list[dict]:
        """Devices + lab benches: free now?  free until / from which hour?  my next booking.
        Few queries for ALL cards: 1 (assets) + 1 (whole day) + LOOK_AHEAD (one per hour) + 1 (my items)."""
        devices = self._call(lambda: self.db.get_assets("DEVICE"))
        now = datetime.now().astimezone()
        tomorrow = now.hour >= self.DAY_END
        if tomorrow:                                       # evening: show tomorrow's lab hours
            start = (now + timedelta(days=1)).replace(hour=self.DAY_START, minute=0, second=0, microsecond=0)
        elif now.hour < self.DAY_START:
            start = now.replace(hour=self.DAY_START, minute=0, second=0, microsecond=0)
        else:
            start = now
        day_end = start.replace(hour=self.DAY_END, minute=0, second=0, microsecond=0)
        ids = [a["asset_id"] for a in devices if a["status"] == "ACTIVE"]
        whole = self._call(lambda: self.db.get_available_qty_many(ids, start, day_end))
        hours = []                                         # [(hour start, {asset_id: qty})]
        h = start
        while h < day_end and len(hours) < self.LOOK_AHEAD:
            nxt = min((h + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0), day_end)
            hours.append((h, self._call(lambda a=h, b=nxt: self.db.get_available_qty_many(ids, a, b))))
            h = nxt
        # my upcoming bookings: which device / bench do I already have, and when
        mine_rows = [r for r in my_rows if r["status"] in ("PENDING_APPROVAL", "APPROVED", "CHECKED_IN")
                     and r["end_time"] > now]
        items = self._call(lambda: self.db.get_reservation_items_many(
            [r["reservation_id"] for r in mine_rows]))
        my_next: dict[int, datetime] = {}
        for r in mine_rows:
            for i in items.get(r["reservation_id"], []):
                if i["asset_id"] not in my_next or r["start_time"] < my_next[i["asset_id"]]:
                    my_next[i["asset_id"]] = r["start_time"]

        out = []
        for a in devices:
            aid = a["asset_id"]
            card = {**a, "bench": is_bench(a["name"]), "tomorrow": tomorrow,
                    "my_next": my_next.get(aid), "free_now": False, "free_text": "", "until": None,
                    "from": None, "free_all_day": False}
            if a["status"] == "ACTIVE" and hours:
                free = [q.get(aid, 0) >= 1 for _h, q in hours]
                card["free_now"] = free[0]
                card["free_all_day"] = whole.get(aid, 0) >= 1
                if free[0] and not card["free_all_day"]:
                    card["until"] = next((hours[k][0] for k in range(1, len(free)) if not free[k]), None)
                if not free[0]:
                    card["from"] = next((hours[k][0] for k in range(1, len(free)) if free[k]), None)
            out.append(card)
        # free ones first, benches before devices, then by name
        out.sort(key=lambda c: (not c["free_now"], not c["bench"], c["name"]))
        return out

    def _instructor(self, user: dict) -> dict:
        uid = user["user_id"]
        pending = self._call(lambda: self.db.get_pending_approvals(uid))
        p_items = self._call(lambda: self.db.get_reservation_items_many(
            [p["reservation_id"] for p in pending[:4]]))
        for p in pending[:4]:
            p["materials"] = split_items(p_items.get(p["reservation_id"], []))[1]
        pending_per_session: dict[int, int] = {}
        for p in pending:
            pending_per_session[p["session_id"]] = pending_per_session.get(p["session_id"], 0) + 1

        now = datetime.now().astimezone()
        week_ago = (now - timedelta(days=7)).date()
        sessions = [s for s in self._call(lambda: self.db.get_session_history(
                    from_date=week_ago, instructor_id=uid)) if s["status"] != "CANCELLED"]
        order = {"CHECKED_IN": 0, "APPROVED": 1, "COMPLETED": 2}
        sessions.sort(key=lambda s: (order.get(s["status"], 9), s["start_time"]))
        sessions = sessions[:12]
        # two queries for all cards: the sessions' items and the templates' materials
        s_items = self._call(lambda: self.db.get_reservation_items_many(
            [s["session_id"] for s in sessions]))
        mats = self._call(lambda: self.db.get_template_materials_many(
            {s["template_id"] for s in sessions}))
        for s in sessions:
            items = s_items.get(s["session_id"], [])
            s["total_benches"] = sum(1 for i in items if is_bench(i["name"]))
            s["materials"] = session_materials(items, mats.get(s["template_id"], []))
            s["pending"] = pending_per_session.get(s["session_id"], 0)
            s["reported"] = 0
            if s["status"] == "CHECKED_IN":
                members = self._call(lambda sid=s["session_id"]: self.db.get_session_members(sid))
                s["reported"] = sum(1 for m in members if m["status"] in ("REPORTED", "COMPLETED"))
        return {"recents": pending[:4], "recents_total": len(pending), "grid": sessions}

    def _lab_admin(self, user: dict) -> dict:
        # v6: alert cards on top + this week's lab sessions below (draft "Lab Admin Home", B)
        raw = self._call(self.db.get_stock_alerts)
        ids = {al["asset_id"] for al in raw}
        by_id = {a["asset_id"]: a for a in self._call(lambda: self.db.get_assets_by_ids(ids))}
        alerts = [{**al, "asset": by_id.get(al["asset_id"], {})} for al in raw]
        sessions = self._call(lambda: self.db.get_week_sessions(user["user_id"]))
        mats = self._call(lambda: self.db.get_template_materials_many(
            {s["template_id"] for s in sessions}))
        s_items = self._call(lambda: self.db.get_reservation_items_many(
            [s["session_id"] for s in sessions]))
        for s in sessions:
            s["materials"] = session_materials(s_items.get(s["session_id"], []), mats.get(s["template_id"], []))
        # in progress first, then upcoming (soonest first), finished ones last
        order = {"CHECKED_IN": 0, "APPROVED": 1, "COMPLETED": 2}
        sessions.sort(key=lambda s: (order.get(s["status"], 9), s["start_time"]))
        return {"recents": alerts[:6], "recents_total": len(alerts), "grid": sessions}

    # ---- Home buttons ----------------------------------------------------
    def join_session(self, user: dict, session_id: int, full_name: str, email: str,
                     bench_id: Optional[int] = None) -> dict:
        if not full_name.strip() or not email.strip():
            raise AppError("Please enter your full name and e-mail.", "empty")
        items = self._call(lambda: self.db.get_reservation_items(session_id))
        if not has_own_materials(items):     # older session: Member 1's join (template materials)
            return self._call(lambda: self.db.join_session(user["user_id"], session_id,
                                                           full_name.strip(), email.strip(),
                                                           bench_id=bench_id))
        return self._call(lambda: self._join_own_list(user, session_id, full_name, email, bench_id, items))

    def _join_own_list(self, user: dict, session_id: int, full_name: str, email: str,
                       bench_id: Optional[int], items: list[dict]) -> dict:
        """Same steps as database.join_session, but the student gets the materials the
        instructor saved in the session (not the template's default list)."""
        from database import _normalize_text
        if user["role"] != "UNDERGRAD":
            raise AppError("Only undergraduate students join lab sessions.", "empty")
        if (_normalize_text(full_name) != _normalize_text(user["full_name"])
                or email.strip().lower() != (user.get("email") or "").lower()):
            raise AppError("Name or e-mail does not match your account.", "empty")
        session = self.db.get_reservation(session_id)
        if session is None or session["session_id"] is not None or session["purpose"] != "COURSE":
            raise AppError(f"Lab session #{session_id} not found.", "empty")
        members = [m for m in self.db.get_session_members(session_id) if m["status"] in ACTIVE_MEMBER]
        taken = {i["asset_id"] for its in self.db.get_reservation_items_many(
                     [m["reservation_id"] for m in members]).values() for i in its}
        free = sorted((i for i in items if is_bench(i["name"]) and i["asset_id"] not in taken),
                      key=lambda i: i["name"])
        if bench_id is None:
            if not free:
                raise AppError("This lab session is full (no free bench).", "empty")
            bench = free[0]
        else:
            bench = next((b for b in free if b["asset_id"] == bench_id), None)
            if bench is None:
                raise AppError("This bench is not part of the session or is already taken.", "empty")
        mats = [(i["asset_id"], i["requested_qty"]) for i in items
                if not is_bench(i["name"]) and i["category"] != "DEVICE"]   # devices belong to the session
        res = self.db.create_reservation(user["user_id"], session["template_id"], "COURSE",
                                         session["start_time"], session["end_time"],
                                         [(bench["asset_id"], 1)] + mats, session_id=session_id)
        return {**res, "bench_id": bench["asset_id"], "bench": bench["name"]}

    def approve(self, user: dict, reservation_id: int) -> dict:
        return self._call(lambda: self.db.approve_reservation(reservation_id, user["user_id"]))

    def reject(self, user: dict, reservation_id: int) -> dict:
        return self._call(lambda: self.db.reject_reservation(reservation_id, user["user_id"]))

    def open_session(self, session_id: int) -> dict:
        """Instructor 'opens' the lab session = Check-In of the session (BR-02)."""
        return self._call(lambda: self.db.check_in(session_id))

    def restock(self, asset: dict, add_amount: str) -> dict:
        try:
            add = float(add_amount.replace(",", "."))
        except ValueError:
            raise AppError("Please enter a number, e.g. 500.", "empty") from None
        if add <= 0:
            raise AppError("The amount must be more than 0.", "empty")
        if asset.get("unit") == "PIECE" and add != int(add):
            raise AppError("Pieces must be a whole number.", "empty")
        new_stock = float(asset["current_stock"]) + add
        return self._call(lambda: self.db.update_asset(asset["asset_id"], current_stock=new_stock))

    def set_active(self, asset_id: int) -> dict:
        return self._call(lambda: self.db.set_asset_status(asset_id, "ACTIVE"))

    # ---- Inbox -------------------------------------------------------------
    def inbox(self, user: dict) -> list[dict]:
        return self._call(lambda: self.db.get_inbox(user["user_id"]))

    def mark_read(self, user: dict, notification_id: int) -> None:
        self._call(lambda: self.db.mark_notification_read(notification_id, user["user_id"]))

    def mark_all_read(self, user: dict) -> None:
        self._call(lambda: self.db.mark_all_notifications_read(user["user_id"]))


# =====================================================================
# 3b) RESERVATION SERVICE  (Lab Sessions, Bookings, Approvals — step 7)
# =====================================================================
ROOMS = ["Chemistry Lab A (Z-12)", "Chemistry Lab B (Z-14)"]
ACTIVE_MEMBER = ("PENDING_APPROVAL", "APPROVED", "CHECKED_IN", "REPORTED")
_DATE_FORMATS = ("%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d", "%d-%m-%Y")


def _parse_time(text: str) -> tuple[int, int]:
    t = (text or "").strip().replace(".", ":")
    if not t:
        raise AppError("Please enter the start and end time, e.g. 14:00.", "empty")
    try:
        h, _, m = t.partition(":")
        hour, minute = int(h), int(m or 0)
    except ValueError:
        raise AppError(f"'{text}' is not a time. Use HH:MM, e.g. 14:00.", "empty") from None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise AppError(f"'{text}' is not a time. Use HH:MM, e.g. 14:00.", "empty")
    return hour, minute


def parse_period(date_text: str, start_text: str, end_text: str) -> tuple[datetime, datetime]:
    """'27/11/2026', '14:00', '16:00' -> two time-zone aware local datetimes."""
    d = (date_text or "").strip()
    if not d:
        raise AppError("Please enter the date, e.g. 27/11/2026.", "empty")
    day = None
    for fmt in _DATE_FORMATS:
        try:
            day = datetime.strptime(d, fmt)
            break
        except ValueError:
            continue
    if day is None:
        raise AppError(f"'{date_text}' is not a date. Use DD/MM/YYYY, e.g. 27/11/2026.", "empty")
    sh, sm = _parse_time(start_text)
    eh, em = _parse_time(end_text)
    start = day.replace(hour=sh, minute=sm).astimezone()
    end = day.replace(hour=eh, minute=em).astimezone()
    if end <= start:
        raise AppError("The end time must be after the start time.", "empty")
    return start, end


def _number(text, unit: str = "PIECE") -> float:
    try:
        q = float(str(text).replace(",", ".").replace("ml", "").strip())
    except ValueError:
        raise AppError(f"'{text}' is not a quantity. Enter a number, e.g. 2 or 50.", "empty") from None
    if q <= 0:
        raise AppError("Every quantity must be more than 0.", "empty")
    if unit == "PIECE" and q != int(q):
        raise AppError("Pieces must be a whole number.", "empty")
    return q


class ReservationService:
    """«control» Step 7 forms: student joins a lab session with a bench, graduate
    books benches/materials, instructor creates a session from a template and
    approves the join requests (FR-03, FR-04, FR-05, FR-06, FR-11)."""

    TEMPLATES_TTL = 300            # seconds the template list is kept before asking the database again

    def __init__(self, base: AuthService):
        self.base = base
        self._materials: dict[int, list] = {}
        self._templates: Optional[list[dict]] = None
        self._templates_at = 0.0

    @property
    def db(self):
        return self.base.db

    def _call(self, func: Callable, *args, **kwargs):
        return self.base._call(func, *args, **kwargs)

    # ---- templates / assets (shared by the forms) -----------------------
    def templates(self) -> list[dict]:
        """Template list, kept for 5 minutes (templates rarely change)."""
        if self._templates is None or time.monotonic() - self._templates_at > self.TEMPLATES_TTL:
            self._templates = self._call(self.db.get_templates)
            self._templates_at = time.monotonic()
        return self._templates

    def template_materials(self, template_id: int) -> list[dict]:
        if template_id not in self._materials:
            self._materials[template_id] = self._call(
                lambda: self.db.get_template_materials(template_id))
        return self._materials[template_id]

    def _prefetch_materials(self, template_ids) -> None:
        """Load the materials of all templates not loaded yet in ONE query."""
        missing = {t for t in template_ids if t not in self._materials}
        if missing:
            self._materials.update(self._call(lambda: self.db.get_template_materials_many(missing)))

    def assets(self) -> list[dict]:
        return [a for a in self._call(self.db.get_assets) if not is_bench(a["name"])]

    def all_benches(self) -> list[dict]:
        return [a for a in self._call(lambda: self.db.get_assets("DEVICE")) if is_bench(a["name"])]

    def free_benches(self, start: datetime, end: datetime) -> list[dict]:
        return self._call(lambda: self.db.get_free_benches(start, end))

    def availability(self, asset_ids, start: datetime, end: datetime) -> dict[int, float]:
        ids = list(asset_ids)               # ONE query for all assets
        avail = self._call(lambda: self.db.get_available_qty_many(ids, start, end))
        return {a: avail.get(a, 0.0) for a in ids}

    DAY_FROM, DAY_TO, SLOT_MIN = 8, 24, 60      # device day plan: 08:00-24:00, hour by hour

    @staticmethod
    def check_whole_hours(start: datetime, end: datetime) -> None:
        """Devices and lab benches are booked by the hour (Inventory: "booked by the hour"):
        start and end must be full hours such as 14:00-16:00."""
        if start.minute or end.minute or start.second or end.second:
            raise AppError("Devices and lab benches are booked by the hour. "
                           "Use whole hours, e.g. 14:00–16:00.", "empty")

    def device_free_times(self, asset_ids, day: datetime) -> dict[int, list[tuple[datetime, datetime]]]:
        """When is each device free on that day?  {asset_id: [(from, to), ...]} (08:00-24:00).
        One query per hour for ALL devices together, so the booking form can say
        "free 08:00-20:00, 22:00-24:00" instead of only "free / busy at the time you typed"."""
        ids = list(dict.fromkeys(asset_ids))
        if not ids:
            return {}
        first = day.replace(hour=self.DAY_FROM, minute=0, second=0, microsecond=0)
        steps = (self.DAY_TO - self.DAY_FROM) * 60 // self.SLOT_MIN
        free: dict[int, list[tuple[datetime, datetime]]] = {a: [] for a in ids}
        for k in range(steps):
            a_ = first + timedelta(minutes=k * self.SLOT_MIN)
            b_ = a_ + timedelta(minutes=self.SLOT_MIN)
            qty = self._call(lambda a_=a_, b_=b_: self.db.get_available_qty_many(ids, a_, b_))
            for aid in ids:
                if qty.get(aid, 0) >= 1:
                    spans = free[aid]
                    if spans and spans[-1][1] == a_:          # joins the free time before it
                        spans[-1] = (spans[-1][0], b_)
                    else:
                        spans.append((a_, b_))
        return free

    # ---- UNDERGRAD: Lab Sessions tab ------------------------------------
    def week_sessions(self, user: dict) -> list[dict]:
        today = datetime.now().astimezone().date()
        out = []
        for week, day in ((0, today), (1, today + timedelta(days=7))):
            for s in self._call(lambda d=day: self.db.get_week_sessions(user["user_id"], d)):
                s["week"] = week
                out.append(s)
        self._prefetch_materials(s["template_id"] for s in out)
        s_items = self._call(lambda: self.db.get_reservation_items_many([s["session_id"] for s in out]))
        for s in out:
            s["materials"] = session_materials(s_items.get(s["session_id"], []),
                                               self.template_materials(s["template_id"]))
        return out

    def session_detail(self, user: dict, session: dict) -> dict:
        """Benches of the session with their state (free / taken / mine) + the
        materials every student gets from the template."""
        sid = session["session_id"]
        members = [m for m in self._call(lambda: self.db.get_session_members(sid))
                   if m["status"] in ACTIVE_MEMBER]
        # ONE query for the items of the session and of all its students
        all_items = self._call(lambda: self.db.get_reservation_items_many(
            [sid] + [m["reservation_id"] for m in members]))
        items = all_items.get(sid, [])
        benches = [{"asset_id": i["asset_id"], "name": i["name"], "state": "free"}
                   for i in items if is_bench(i["name"])]
        devices = [i["name"] for i in items if not is_bench(i["name"]) and i["category"] == "DEVICE"]
        by_id = {b["asset_id"]: b for b in benches}
        for m in members:
            for it in all_items.get(m["reservation_id"], []):
                if it["asset_id"] in by_id:
                    by_id[it["asset_id"]]["state"] = ("mine" if m["user_id"] == user["user_id"]
                                                      else "taken")
        if has_own_materials(items):      # v17: the list the instructor saved in the session
            mats = [{**i, "qty": i["requested_qty"]} for i in items
                    if not is_bench(i["name"]) and i["category"] != "DEVICE"]
        else:
            mats = [m for m in self.template_materials(session["template_id"]) if m["category"] != "DEVICE"]
        materials = [(m["name"], m["category"].title(), fmt_qty(m["qty"], m["unit"])) for m in mats]
        return {"benches": benches, "materials": materials, "devices": devices}

    # ---- GRAD: Bookings tab -----------------------------------------------
    def create_booking(self, user: dict, purpose: str, template_id: Optional[int],
                       start: datetime, end: datetime, bench_id: Optional[int],
                       rows: list[dict]) -> dict:
        """rows: [{"asset_id", "name", "unit", "qty": text}]"""
        if not template_id:
            raise AppError("Please choose an experiment template.", "empty")
        purpose = purpose.upper()
        if purpose not in ("RESEARCH", "THESIS"):
            raise AppError("Purpose must be Research or Thesis.", "empty")
        if start < datetime.now().astimezone():
            raise AppError("This time is in the past. Please choose a later time.", "empty")
        self.check_whole_hours(start, end)
        ids = [r["asset_id"] for r in rows] + ([bench_id] if bench_id else [])
        broken = [f"{a['name']} ({a['status'].lower()})"
                  for a in (self._call(lambda: self.db.get_assets_by_ids(ids)) if ids else [])
                  if a.get("status", "ACTIVE") != "ACTIVE"]
        if broken:   # FR-04 / BR-03: maintenance / faulty assets cannot be reserved
            raise AppError("Cannot be booked right now: " + ", ".join(broken)
                           + ". Remove it from the list.", "empty")
        items: dict[int, float] = {}
        for r in rows:
            items[r["asset_id"]] = items.get(r["asset_id"], 0) + _number(r["qty"], r.get("unit", "PIECE"))
        avail = self.availability(items, start, end)
        short = [r["name"] for r in rows if items[r["asset_id"]] > avail.get(r["asset_id"], 0)]
        if short:
            raise AppError("Not enough available at that time: " + ", ".join(dict.fromkeys(short)), "empty")
        pairs = ([(bench_id, 1)] if bench_id else []) + list(items.items())
        if not pairs:
            raise AppError("Add at least one item or choose a lab bench.", "empty")
        return self._call(lambda: self.db.create_reservation(
            user["user_id"], template_id, purpose, start, end, pairs))

    def my_bookings(self, user: dict, limit: int = 8) -> list[dict]:
        rows = self._call(lambda: self.db.get_user_reservations(user["user_id"]))
        rows = [r for r in rows if r["status"] not in ("CANCELLED", "REJECTED")]
        now = datetime.now().astimezone()
        rows.sort(key=lambda r: (r["end_time"] < now, abs((r["start_time"] - now).total_seconds())))
        shown = rows[:limit]
        items = self._call(lambda: self.db.get_reservation_items_many(   # ONE query for all
            [r["reservation_id"] for r in shown]))
        out = []
        for r in shown:
            bench, mats = split_items(items.get(r["reservation_id"], []))
            out.append({**r, "bench": bench, "materials": mats})
        return out

    # ---- INSTRUCTOR: Lab Sessions tab -------------------------------------
    def create_session(self, user: dict, template_id: Optional[int], start: datetime,
                       end: datetime, room: str, target_group: str,
                       class_year: Optional[int], bench_ids: list[int],
                       materials: Optional[list[dict]] = None) -> dict:
        """materials (v17): the list the instructor edited on the form,
        [{"asset_id", "name", "category", "unit", "qty": text}] = quantity PER STUDENT
        (devices: per session). None -> the template's list as before."""
        if not template_id:
            raise AppError("Please choose an experiment template.", "empty")
        if not bench_ids:
            raise AppError("Choose at least one lab bench for the students.", "empty")
        if start < datetime.now().astimezone():
            raise AppError("This time is in the past. Please choose a later time.", "empty")
        self.check_whole_hours(start, end)            # lab benches are booked by the hour
        if materials is None:
            devices = [(m["asset_id"], m["qty"]) for m in self.template_materials(template_id)
                       if m["category"] == "DEVICE" and not is_bench(m["name"])]
            items = [(b, 1) for b in bench_ids] + devices
        else:
            items = [(b, 1) for b in bench_ids] + self._session_items(template_id, materials)
        return self._call(lambda: self.db.create_reservation(
            user["user_id"], template_id, "COURSE", start, end, items,
            room=room or None, target_group=(target_group or "").strip() or None,
            target_class_year=class_year))

    def _session_items(self, template_id: int, materials: list[dict]) -> list[tuple[int, float]]:
        """Checks the edited list and turns it into (asset_id, qty) pairs."""
        qty: dict[int, float] = {}
        for m in materials:
            if is_bench(m.get("name", "")):
                continue
            qty[m["asset_id"]] = qty.get(m["asset_id"], 0) + _number(m["qty"], m.get("unit", "PIECE"))
        if not any(m.get("category") != "DEVICE" for m in materials if m["asset_id"] in qty):
            # nothing for the students: keep at least one glassware / chemical
            # (otherwise the students would silently get the template's list)
            if any(m["category"] != "DEVICE" for m in self.template_materials(template_id)):
                raise AppError("Keep at least one glassware or chemical for the students.", "empty")
        broken = [f"{a['name']} ({a['status'].lower()})"
                  for a in (self._call(lambda: self.db.get_assets_by_ids(list(qty))) if qty else [])
                  if a.get("status", "ACTIVE") != "ACTIVE"]
        if broken:
            raise AppError("Cannot be used right now: " + ", ".join(broken) + ". Remove it from the list.",
                           "empty")
        return list(qty.items())

    def instructor_sessions(self, user: dict, days_back: int = 0) -> list[dict]:
        since = (datetime.now().astimezone() - timedelta(days=days_back)).date()
        rows = self._call(lambda: self.db.get_session_history(
            from_date=since, instructor_id=user["user_id"]))
        return sorted([r for r in rows if r["status"] != "CANCELLED"], key=lambda r: r["start_time"])

    # ---- INSTRUCTOR: Approvals tab ----------------------------------------
    def approvals_overview(self, user: dict) -> list[dict]:
        pending: dict[int, list[int]] = {}
        for p in self._call(lambda: self.db.get_pending_approvals(user["user_id"])):
            pending.setdefault(p["session_id"], []).append(p["reservation_id"])
        sessions = self.instructor_sessions(user, days_back=14)
        known = {s["session_id"] for s in sessions}
        for sid in pending:                      # an older session that still has requests
            if sid not in known:
                r = self._call(lambda s=sid: self.db.get_session_history(instructor_id=user["user_id"]))
                sessions += [x for x in r if x["session_id"] == sid]
        for s in sessions:
            s["pending_ids"] = pending.get(s["session_id"], [])
            s["pending"] = len(s["pending_ids"])
        now = datetime.now().astimezone()
        # waiting requests first, upcoming sessions before finished ones
        sessions.sort(key=lambda s: (s["pending"] == 0, s["end_time"] < now, s["start_time"]))
        return sessions

    def session_roster(self, session_id: int) -> dict:
        rows = [m for m in self._call(lambda: self.db.get_session_members(session_id))
                if m["status"] not in ("REJECTED", "CANCELLED")]
        # ONE query for the items of the session and of all its students
        all_items = self._call(lambda: self.db.get_reservation_items_many(
            [session_id] + [m["reservation_id"] for m in rows]))
        items = all_items.get(session_id, [])
        bench_ids = {i["asset_id"] for i in items if is_bench(i["name"])}
        members = []
        for m in rows:
            its = all_items.get(m["reservation_id"], [])
            bench = next((i["name"] for i in its if i["asset_id"] in bench_ids or is_bench(i["name"])), "")
            members.append({**m, "bench": bench})
        members.sort(key=lambda m: (m["status"] != "PENDING_APPROVAL", m["bench"] or "~", m["full_name"]))
        taken = sum(1 for m in members if m["bench"])
        return {"members": members, "total_benches": len(bench_ids),
                "free_benches": max(len(bench_ids) - taken, 0)}

    def approve_many(self, user: dict, reservation_ids: list[int]) -> int:
        done = 0
        for rid in reservation_ids:
            self._call(lambda r=rid: self.db.approve_reservation(r, user["user_id"]))
            done += 1
        return done

    @staticmethod
    def attendance_html(session: dict, members: list[dict]) -> str:
        """Printable attendance list (yoklama) of the approved students."""
        from html import escape
        start, end = session["start_time"].astimezone(), session["end_time"].astimezone()
        rows = [m for m in members if m["status"] != "PENDING_APPROVAL"]
        rows.sort(key=lambda m: m["full_name"])
        body = "\n".join(
            f"<tr><td>{n}</td><td>{escape(m['full_name'])}</td><td>{escape(m['school_no'] or '')}</td>"
            f"<td>{escape((m['bench'] or '').replace('Lab ', ''))}</td><td class='sig'></td></tr>"
            for n, m in enumerate(rows, 1)) or "<tr><td colspan=5>No approved students yet.</td></tr>"
        info = (f"{start:%d/%m/%Y} &middot; {start:%H:%M}–{end:%H:%M} &middot; "
                f"{escape(session.get('room') or '')} &middot; {escape(session.get('target_group') or '')}")
        return f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>Attendance list — {escape(session['experiment'])}</title>
<style>
 body{{font-family:Segoe UI,Arial,sans-serif;margin:36px;color:#1f2937}}
 h1{{font-size:20px;margin:0 0 4px}} p{{margin:0 0 18px;color:#4b5563;font-size:13px}}
 table{{border-collapse:collapse;width:100%;font-size:13px}}
 th,td{{border:1px solid #cbd5e1;padding:9px 10px;text-align:left}}
 th{{background:#eef2ff}} td.sig{{width:34%}}
 .foot{{margin-top:28px;font-size:12px;color:#6b7280}}
 @media print{{button{{display:none}}}}
</style></head><body>
<button onclick="window.print()" style="float:right;padding:6px 14px">Print / Save as PDF</button>
<h1>Attendance list — {escape(session['experiment'])}</h1>
<p>{info}<br>Instructor: {escape(session.get('instructor') or '')} &middot; {len(rows)} students</p>
<table><tr><th>#</th><th>Student</th><th>Student no</th><th>Bench</th><th>Signature</th></tr>
{body}
</table>
<div class="foot">Smart Lab Asset Management &middot; printed {datetime.now():%d/%m/%Y %H:%M}</div>
</body></html>"""


# =====================================================================
# 3c) USER SERVICE  (Lab Admin > Users page)
# =====================================================================
STAFF_ROLES = ("INSTRUCTOR", "LAB_ADMIN")     # the only accounts the Lab Admin creates
ALL_ROLES = ("UNDERGRAD", "GRAD", "INSTRUCTOR", "LAB_ADMIN")
SEMESTERS = ("FALL", "SPRING")


def _valid_email(email: str) -> bool:
    return "@" in email and "." in email.split("@")[-1] and " " not in email


class UserService:
    """«control» Lab Admin's Users page: list every account, add staff
    (instructors / lab admins), edit a user, give a new temporary password.
    Students still create their own accounts on the Sign Up page.
    There is no delete: reservations and feedback point to the user."""

    def __init__(self, base: AuthService):
        self.base = base

    @property
    def db(self):
        return self.base.db

    def _call(self, func: Callable, *args, **kwargs):
        return self.base._call(func, *args, **kwargs)

    @staticmethod
    def _only_admin(admin: dict) -> None:
        if (admin or {}).get("role") != "LAB_ADMIN":
            raise AppError("Only the Lab Admin can manage users.")

    def users(self, admin: dict) -> list[dict]:
        self._only_admin(admin)
        return self._call(self.db.get_users)

    def _check(self, full_name: str, school_no: str, email: str, role: str,
               user_id: Optional[int] = None) -> None:
        """Shared checks for add + edit (empty fields, e-mail, number / e-mail already taken)."""
        if not (full_name and school_no and email):
            raise AppError("Please fill in full name, number and e-mail.", "empty")
        if role not in ALL_ROLES:
            raise AppError("Please choose a role.", "empty")
        if not _valid_email(email):
            raise AppError("E-mail address is not valid.")
        for u in self._call(self.db.get_users):
            if u["user_id"] == user_id:
                continue
            if u["school_no"] == school_no:
                raise AppError(f"The number {school_no} already belongs to {u['full_name']}.")
            if (u["email"] or "").lower() == email.lower():
                raise AppError(f"The e-mail {email} already belongs to {u['full_name']}.")

    def add_staff(self, admin: dict, full_name: str, staff_no: str, email: str, role: str,
                  department: str, phone: str = "", password: str = "") -> dict:
        """New instructor / lab admin account. Returns the new user + its temporary password."""
        self._only_admin(admin)
        full_name, staff_no, email, phone = (full_name.strip(), staff_no.strip(),
                                             email.strip(), phone.strip())
        if role not in STAFF_ROLES:
            raise AppError("Only instructor and lab admin accounts are created here. "
                           "Students sign up themselves.")
        self._check(full_name, staff_no, email, role)
        password = password or generate_password()
        if len(password) < MIN_PASSWORD:
            raise AppError(f"Password must be at least {MIN_PASSWORD} characters.")
        user = self._call(lambda: self.db.add_user(
            full_name, staff_no, email, role, password, department=department,
            phone=phone or None))
        return {**user, "password": password}

    def update(self, admin: dict, user: dict, full_name: str, school_no: str, email: str,
               role: str, department: str, phone: str = "",
               class_year: Optional[int] = None, semester: Optional[str] = None) -> dict:
        """Save the Edit dialog. The password is not changed here (see reset_password)."""
        self._only_admin(admin)
        full_name, school_no, email, phone = (full_name.strip(), school_no.strip(),
                                              email.strip(), (phone or "").strip())
        if user["user_id"] == admin["user_id"] and role != user["role"]:
            raise AppError("You cannot change your own role.")
        self._check(full_name, school_no, email, role, user_id=user["user_id"])
        if role == "UNDERGRAD":
            if not class_year or not semester:
                raise AppError("Please choose the class year and semester.", "empty")
            if semester not in SEMESTERS:
                raise AppError("Semester must be Fall or Spring.")
        else:
            class_year = semester = None          # only undergraduates have a class year
        fields = {"full_name": full_name, "school_no": school_no, "email": email,
                  "role": role, "department": department, "phone": phone or None,
                  "class_year": class_year, "semester": semester}
        changed = {k: v for k, v in fields.items() if v != user.get(k)}
        if not changed:
            return user
        return self._call(lambda: self.db.update_user(user["user_id"], **changed))

    def reset_password(self, admin: dict, user: dict, password: str = "") -> str:
        """Give the user a new temporary password; returns it (shown once on the screen)."""
        self._only_admin(admin)
        password = password or generate_password()
        if len(password) < MIN_PASSWORD:
            raise AppError(f"Password must be at least {MIN_PASSWORD} characters.")
        self._call(lambda: self.db.reset_password(user["user_id"], password))
        return password


# =====================================================================
# 4) STRATEGY + OBSERVER  (Member 3: Check-Out stock calculation, stock alerts)
# =====================================================================
# Lab session flow:
#   1. Instructor opens the session: scans a bench QR             -> session CHECKED_IN
#   2. Student scans the QR of their own bench                     -> student CHECKED_IN (saved in the DB)
#   3. Instructor sees the live attendance on any PC, can remove a student (CANCELLED)
#   4. End of class: students report, instructor confirms together -> COMPLETED, stock updated
#   5. Broken glassware -> FAULT_DAMAGE record, shown on the Lab Admin's Stock Alerts page (Observer)
# Graduate students have no class session: they check in AND check out themselves.
# Time windows (lab_rules.py): Check-In from 15 min before the start until the end,
# Check-Out from 30 min before the end (no fake breakage right after Check-In).
from abc import ABC, abstractmethod          # (section 4 imports, kept here so the
from collections import defaultdict          #  other sections stay untouched)
from decimal import Decimal
from pathlib import Path


class ValidationError(AppError):
    """A mistake the user can fix (shown on the screen as it is)."""


def to_decimal(value) -> Decimal:
    """float / int / str / Decimal -> Decimal (matches NUMERIC columns)."""
    if value is None:
        return Decimal("0")
    return Decimal(str(value))


def normalize_serial(serial_no: str) -> str:
    """QR / keyboard input -> DB format: no spaces, upper case."""
    return (serial_no or "").strip().upper()


def friendly_error(exc: Exception) -> str:
    """Text for the screen from any error a Member 3 screen can get."""
    if isinstance(exc, AppError):
        return str(exc)
    if isinstance(exc, DatabaseError):
        return str(_friendly(exc))
    print(f"[member3] {exc!r}")
    return "Something went wrong. Please try again."


# ------------------------------------------------------------------ 8. QR
class QRCodeGenerator:
    """FR-07: QR image of a text (assets.serial_no). Member 1's inventory cards use the
    same content (inventory_common.make_qr_image), so every label scans the same way."""

    def __init__(self, box_size: int = 10, border: int = 2):
        self.box_size = box_size
        self.border = border

    def make(self, serial_no: str):
        """-> (PIL image, module count). Needs: pip install qrcode"""
        import qrcode
        from qrcode.constants import ERROR_CORRECT_M
        serial = normalize_serial(serial_no)
        if not serial:
            raise ValidationError("Serial number cannot be empty.")
        qr = qrcode.QRCode(version=None, error_correction=ERROR_CORRECT_M,
                           box_size=self.box_size, border=self.border)
        qr.add_data(serial)
        qr.make(fit=True)
        return qr.make_image(fill_color="black", back_color="white").convert("RGB"), qr.modules_count

    def make_image(self, serial_no: str):
        return self.make(serial_no)[0]

    def save(self, serial_no: str, folder: str | Path = "qr_codes") -> Path:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{normalize_serial(serial_no)}.png"
        self.make_image(serial_no).save(path)
        return path


# ------------------------------------------------------------------ 10. Strategy
class AssetCheckOutStrategy(ABC):
    """Strategy interface: each category applies its own deduction rule.
    apply() returns what database.finalize_checkout() expects:
    {"asset_id", "stock_delta" (deduction is NEGATIVE), "breakage_delta"}"""

    @abstractmethod
    def apply(self, item: dict, used_qty, damaged_qty) -> dict:
        ...

    @staticmethod
    def _check_common(item: dict, used: Decimal, damaged: Decimal) -> None:
        name = item.get("name", f"#{item['asset_id']}")
        if used < 0 or damaged < 0:
            raise ValidationError(f"{name}: quantity cannot be negative.")
        if item.get("requested_qty") is not None and used > to_decimal(item["requested_qty"]):
            raise ValidationError(f"{name}: used quantity ({used}) cannot exceed the requested "
                                  f"quantity ({to_decimal(item['requested_qty']).normalize():f}).")

    @staticmethod
    def _check_whole(item: dict, *values: Decimal) -> None:
        for v in values:
            if v != v.to_integral_value():
                raise ValidationError(f"{item.get('name')}: pieces must be a whole number (BR-04).")

    @staticmethod
    def _change(item: dict, deduct: Decimal, breakage: int) -> dict:
        return {"asset_id": item["asset_id"], "stock_delta": -deduct, "breakage_delta": breakage}


class DeviceStrategy(AssetCheckOutStrategy):
    """Device and lab bench: stock is not reduced, the time slot becomes free."""

    def apply(self, item, used_qty, damaged_qty) -> dict:
        used, damaged = to_decimal(used_qty), to_decimal(damaged_qty)
        self._check_common(item, used, damaged)
        self._check_whole(item, used, damaged)
        if damaged > 0:   # the DB does not allow it either: chk_breakage_glassware
            raise ValidationError(
                f"{item.get('name')}: open a fault report (FAULT_DAMAGE) for a damaged device.")
        return self._change(item, Decimal("0"), 0)


class GlasswareStrategy(AssetCheckOutStrategy):
    """Glassware (PIECE): only damaged pieces are deducted, the breakage count goes up.
    Glassware returned intact is not deducted from stock (FR-08)."""

    def apply(self, item, used_qty, damaged_qty) -> dict:
        used, damaged = to_decimal(used_qty), to_decimal(damaged_qty)
        self._check_common(item, used, damaged)
        self._check_whole(item, used, damaged)
        if damaged > used:
            raise ValidationError(f"{item.get('name')}: damaged pieces cannot exceed used pieces.")
        return self._change(item, damaged, int(damaged))


class ChemicalStrategy(AssetCheckOutStrategy):
    """Chemical (ML): the used ml is deducted from stock."""

    def apply(self, item, used_qty, damaged_qty) -> dict:
        used, damaged = to_decimal(used_qty), to_decimal(damaged_qty)
        self._check_common(item, used, damaged)
        if damaged != 0:
            raise ValidationError(f"{item.get('name')}: damaged pieces cannot be entered for a chemical.")
        return self._change(item, used, 0)


STRATEGIES: dict[str, AssetCheckOutStrategy] = {
    "DEVICE": DeviceStrategy(),
    "GLASSWARE": GlasswareStrategy(),
    "CHEMICAL": ChemicalStrategy(),
}


# ------------------------------------------------------------------ Observer: stock alerts (BR-05)
class StockObserver(ABC):
    @abstractmethod
    def update(self, asset: dict, message: str) -> None:
        ...


class AlertLog(StockObserver):
    """Keeps the alert messages of this app run (shown on the Stock Alerts page)."""

    def __init__(self):
        self.messages: list[str] = []

    def update(self, asset: dict, message: str) -> None:
        self.messages.append(message)


class StockSubject:
    """Checks thresholds after Check-Out and notifies the observers.
    Same rules as the v_stock_alerts view (LOW_STOCK, BREAKAGE)."""

    def __init__(self):
        self._observers: list[StockObserver] = []

    def attach(self, observer: StockObserver) -> None:
        if observer not in self._observers:
            self._observers.append(observer)

    def detach(self, observer: StockObserver) -> None:
        if observer in self._observers:
            self._observers.remove(observer)

    def notify_observers(self, asset: dict, message: str) -> None:
        for obs in self._observers:
            obs.update(asset, message)

    def check_thresholds(self, assets: list[dict]) -> list[str]:
        messages = []
        for a in assets:
            unit = "ml" if a["unit"] == "ML" else "pcs"
            if a["category"] in ("GLASSWARE", "CHEMICAL") and \
                    to_decimal(a["current_stock"]) <= to_decimal(a["critical_threshold"]):
                msg = (f"Order / Restock Required: {a['name']} "
                       f"(stock {to_decimal(a['current_stock']).normalize():f} {unit})")
                messages.append(msg)
                self.notify_observers(a, msg)
            if a["category"] == "GLASSWARE" and a["breakage_count"] >= a["breakage_threshold"]:
                msg = (f"Breakage alert: {a['name']} "
                       f"({a['breakage_count']} broken / limit {a['breakage_threshold']})")
                messages.append(msg)
                self.notify_observers(a, msg)
        return messages


# ------------------------------------------------------------------ Observer: broken items -> Lab Admin
class BreakageObserver(ABC):
    """One event for every broken glassware line of a confirmed Check-Out.
    event = {asset_id, asset_name, pieces, user_id, full_name, reservation_id,
             template, breakage_count, breakage_threshold, time, report_id}"""

    @abstractmethod
    def on_breakage(self, event: dict) -> None:
        ...


class BreakageSubject:
    def __init__(self):
        self._observers: list[BreakageObserver] = []

    def attach(self, observer: BreakageObserver) -> None:
        if observer not in self._observers:
            self._observers.append(observer)

    def detach(self, observer: BreakageObserver) -> None:
        if observer in self._observers:
            self._observers.remove(observer)

    def notify(self, event: dict) -> None:
        for obs in self._observers:
            obs.on_breakage(event)


class BreakageRecordWriter(BreakageObserver):
    """Writes each broken item to the DB as a FAULT_DAMAGE record (feedback_petitions),
    so the Lab Admin sees it on any PC (Stock Alerts page + Petitions list, submit_feedback)."""

    def __init__(self, db):
        self.db = db

    def on_breakage(self, event: dict) -> None:
        title = f"Broken at Check-Out: {event['asset_name']} ({event['pieces']} pc)"
        text = (f"{event['pieces']} piece(s) of {event['asset_name']} broken by {event['full_name']} "
                f"during {event['template']} (reservation #{event['reservation_id']}). "
                f"Breakage count is now {event['breakage_count']} / {event['breakage_threshold']}.")
        row = self.db.submit_feedback(event["user_id"], "FAULT_DAMAGE", title[:150], text,
                                      asset_id=event["asset_id"])
        event["report_id"] = row.get("report_id")


class LabAdminInbox(BreakageObserver):
    """In-memory list of the broken items of this app run (used by the tests / toasts)."""

    def __init__(self):
        self.notifications: list[dict] = []

    def on_breakage(self, event: dict) -> None:
        self.notifications.append(dict(event))


# ------------------------------------------------------------------ 9. Check-In
class CheckInService:
    """FR-07 / BR-02: APPROVED -> CHECKED_IN by QR or serial number, inside the time window.

    Instructor : open_session()   scans a bench of the session -> session CHECKED_IN
    Student    : check_in()       scans the QR of their own bench -> CHECKED_IN
                                  (only after the instructor opened the session, BR-02)
    Instructor : attendance()     sees who is in (live, from the database)
                 remove_from_session()  takes out a student who should not be in (CANCELLED)
    Graduate   : check_in()       own reservation, no session

    Everything is saved with the existing database.py functions, so every lab PC
    (the student's and the instructor's) sees the same state. Nothing is kept in memory."""

    def __init__(self, db, clock: Optional[Callable[[], datetime]] = None):
        self.db = db
        self.clock = clock or (lambda: datetime.now().astimezone())

    def now(self) -> datetime:
        return self.clock()

    # ---- helpers
    def _load_own(self, reservation_id: int, user: dict) -> dict:
        res = self.db.get_reservation(reservation_id)
        if res is None:
            raise ValidationError("Reservation not found.")
        if res["user_id"] != user["user_id"]:
            raise ValidationError("This reservation is not yours.")
        return res

    def _check_window(self, res: dict) -> None:
        from lab_rules import check_checkin_window
        check_checkin_window(res["start_time"], res["end_time"], self.now())

    def _check_item(self, reservation_id: int, scanned_serial: str) -> str:
        """The serial must belong to the reservation and the asset must be ACTIVE."""
        from lab_rules import parse_serial
        serial = parse_serial(scanned_serial)
        item = next((i for i in self.db.get_reservation_items(reservation_id)
                     if i["serial_no"] == serial), None)
        if item is None:
            raise ValidationError("This QR code / serial number is not part of your reservation.")
        asset = self.db.get_asset(item["asset_id"])
        if asset["status"] != "ACTIVE":
            raise ValidationError(f"{asset['name']} is {asset['status'].lower()}. "
                                  "You can report the faulty item.")
        return serial

    def _verify(self, reservation_id: int, user: dict, scanned_serial: str) -> tuple[dict, str]:
        res = self._load_own(reservation_id, user)
        if res["status"] != "APPROVED":
            raise ValidationError("Check-In is only possible for an APPROVED reservation "
                                  f"(now: {res['status'].replace('_', ' ').lower()}). BR-02")
        self._check_window(res)
        return res, self._check_item(reservation_id, scanned_serial)

    def _own_session(self, session_id: int, instructor: dict, session: Optional[dict] = None) -> dict:
        """session: the row the screen already loaded (saves one query); None -> read it."""
        session = session or self.db.get_reservation(session_id)
        if session is None or session["session_id"] is not None or session["purpose"] != "COURSE":
            raise ValidationError("Not a valid lab session.")
        if session["user_id"] != instructor["user_id"]:
            raise ValidationError("Only the session's instructor can do this.")
        return session

    def _member_of_own_session(self, reservation_id: int, instructor: dict) -> dict:
        res = self.db.get_reservation(reservation_id)
        if res is None or res["session_id"] is None:
            raise ValidationError("Reservation not found.")
        self._own_session(res["session_id"], instructor)
        return res

    def own_label(self, reservation_id: int, items: Optional[list[dict]] = None) -> dict:
        """The item whose QR the user scans: the lab bench (or the first device).
        items: the reservation's items if the screen already loaded them (saves one query)."""
        items = items if items is not None else self.db.get_reservation_items(reservation_id)
        if not items:
            raise ValidationError("The reservation has no items.")
        devices = [i for i in items if i["category"] == "DEVICE"]
        bench = next((i for i in devices if is_bench(i["name"])), None)
        return bench or (devices[0] if devices else items[0])

    def simulate_scan(self, reservation_id: int) -> str:
        return self.own_label(reservation_id)["serial_no"]

    # ---- 1. instructor opens the session (scans any bench of the session)
    def open_session(self, session_id: int, instructor: dict, scanned_serial: str) -> dict:
        self._own_session(session_id, instructor)
        _res, serial = self._verify(session_id, instructor, scanned_serial)
        return self.db.check_in(session_id, serial_no=serial)

    # ---- 2. student / graduate scans their own QR
    def check_in(self, reservation_id: int, user: dict, scanned_serial: str,
                 safety_confirmed: bool = True) -> dict:
        from lab_rules import check_safety_confirmed
        check_safety_confirmed(user, safety_confirmed)
        res, serial = self._verify(reservation_id, user, scanned_serial)
        if res["session_id"] is not None and \
                self.db.get_reservation(res["session_id"])["status"] != "CHECKED_IN":
            raise ValidationError("The instructor has not opened the session yet. Please wait. BR-02")
        return self.db.check_in(reservation_id, serial_no=serial)

    def check_in_by_qr(self, user: dict, scanned_serial: str, safety_confirmed: bool = True) -> dict:
        """Scan without choosing the reservation first (database.find_reservation_by_qr)."""
        from lab_rules import parse_serial
        found = self.db.find_reservation_by_qr(user["user_id"], parse_serial(scanned_serial))
        if found is None:
            raise ValidationError("No approved reservation of yours contains this QR code / serial number.")
        return self.check_in(found["reservation_id"], user, scanned_serial, safety_confirmed)

    # ---- 3. instructor: live attendance
    def attendance(self, session_id: int, instructor: dict, session: Optional[dict] = None) -> list[dict]:
        self._own_session(session_id, instructor, session)
        return self.db.get_session_members(session_id)

    def remove_from_session(self, reservation_id: int, instructor: dict) -> dict:
        """The instructor takes a student out of the session (e.g. checked in but not in
        the lab). APPROVED / CHECKED_IN -> CANCELLED (existing cancel_reservation)."""
        res = self._member_of_own_session(reservation_id, instructor)
        if res["status"] not in ("APPROVED", "CHECKED_IN"):
            raise ValidationError(f"{res['owner']} is already {res['status'].replace('_', ' ').lower()}.")
        return self.db.cancel_reservation(reservation_id)

    def approve_join_request(self, reservation_id: int, instructor: dict) -> dict:
        """The student's request to JOIN the session (PENDING_APPROVAL -> APPROVED).
        Same as Member 2's approval (database.approve_reservation), also offered on the
        attendance list so a late join request can be accepted there."""
        res = self._member_of_own_session(reservation_id, instructor)
        if res["status"] != "PENDING_APPROVAL":
            raise ValidationError(f"{res['owner']}'s join request is already "
                                  f"{res['status'].replace('_', ' ').lower()}.")
        return self.db.approve_reservation(reservation_id, instructor["user_id"])

    # ---- what the student screen shows
    def student_state(self, reservation_id: int, res: Optional[dict] = None,
                      session: Optional[dict] = None) -> tuple[str, str]:
        """(state, message). States: PENDING, CANCELLED, CLOSED, WAITING_SESSION, READY,
        IN, REPORTED, DONE. res / session: rows the screen already loaded (saves queries);
        None -> read from the database."""
        from lab_rules import checkin_window_text, checkout_opens_at
        res = res or self.db.get_reservation(reservation_id)
        st = res["status"]
        if st == "PENDING_APPROVAL":
            if res["session_id"]:
                return "PENDING", ("Your request to JOIN this session is not approved yet. The instructor "
                                   "must accept you first; after that you can scan your bench QR.")
            return "PENDING", "Your reservation is waiting for approval."
        if st == "REJECTED":
            return "CANCELLED", ("The instructor rejected your request to join this session."
                                 if res["session_id"] else "This reservation was rejected.")
        if st == "CANCELLED":
            return "CANCELLED", ("You are no longer in this lab session: the instructor removed you from the "
                                 "attendance list, or the booking was cancelled (e.g. a fault report). "
                                 "Please talk to your instructor." if res["session_id"]
                                 else "This reservation is cancelled.")
        if st == "CHECKED_IN":
            opens = checkout_opens_at(res["start_time"], res["end_time"])
            return "IN", f"You are checked in. Check-Out opens at {opens:%H:%M} (near the end of the session)."
        if st == "REPORTED":
            return "REPORTED", "Report sent. Waiting for the instructor's combined Check-Out."
        if st == "COMPLETED":
            return "DONE", "Completed."
        is_open, text = checkin_window_text(res["start_time"], res["end_time"], self.now())
        if not is_open:
            return "CLOSED", text
        if res["session_id"] and (session or self.db.get_reservation(res["session_id"]))["status"] != "CHECKED_IN":
            return "WAITING_SESSION", ("The instructor has not opened the session yet. "
                                       "This page checks again every 15 seconds.")
        return "READY", text

    def report_fault(self, reservation_id: int, user: dict, asset_id: int, description: str) -> dict:
        """Exception flow 4.6: faulty item -> report + FAULTY + CANCELLED."""
        from lab_rules import validate_fault_description
        res = self._load_own(reservation_id, user)
        if res["status"] != "APPROVED":
            raise ValidationError("A fault can only be reported before Check-In (APPROVED reservation).")
        text = validate_fault_description(description)
        return self.db.report_fault_at_checkin(reservation_id, user["user_id"], asset_id, text)


# ------------------------------------------------------------------ 10. Check-Out
class CheckOutService:
    """FR-08 / BR-03 / BR-04 / BR-07: consumption and damage report, stock deduction.
    After a confirmed Check-Out every broken glassware line goes to the BreakageSubject
    (DB record for the Lab Admin)."""

    def __init__(self, db, subject: Optional[StockSubject] = None,
                 breakage: Optional[BreakageSubject] = None,
                 clock: Optional[Callable[[], datetime]] = None):
        self.db = db
        self.clock = clock or (lambda: datetime.now().astimezone())
        self.subject = subject or StockSubject()
        if breakage is None:
            breakage = BreakageSubject()
            breakage.attach(BreakageRecordWriter(db))       # always written to the DB
        self.breakage = breakage

    def _check_window(self, res: dict) -> None:
        """No Check-Out right after Check-In (lab_rules.CHECKOUT_OPENS_BEFORE_END_MIN)."""
        from lab_rules import check_checkout_window
        check_checkout_window(res["start_time"], res["end_time"], self.clock())

    @staticmethod
    def select_strategy(category: str) -> AssetCheckOutStrategy:
        try:
            return STRATEGIES[category]
        except KeyError:
            raise ValidationError(f"Unknown category: {category}") from None

    def _send_breakage(self, lines: list[dict], updated: list[dict]) -> list[dict]:
        assets = {a["asset_id"]: a for a in updated}
        events = []
        for ln in lines:
            res = self.db.get_reservation(ln["reservation_id"])
            a = assets.get(ln["asset_id"]) or self.db.get_asset(ln["asset_id"])
            event = {"asset_id": ln["asset_id"], "asset_name": ln["name"], "pieces": int(ln["damaged_qty"]),
                     "user_id": res["user_id"], "full_name": res["owner"],
                     "reservation_id": ln["reservation_id"], "template": res["template"],
                     "breakage_count": a["breakage_count"], "breakage_threshold": a["breakage_threshold"],
                     "time": datetime.now().astimezone(), "report_id": None}
            self.breakage.notify(event)
            events.append(event)
        return events

    # ---- student / graduate form
    def submit_report(self, reservation_id: int, user: dict, reports: dict[int, tuple]) -> list[str]:
        """reports = {asset_id: (used_qty, damaged_qty)}.
        In a session -> REPORTED (stock unchanged, can be corrected until the instructor confirms).
        Own reservation (GRAD) -> direct Check-Out: stock and breakage updated, COMPLETED."""
        from lab_rules import validate_used_quantity
        res = self.db.get_reservation(reservation_id)
        if res is None or res["user_id"] != user["user_id"]:
            raise ValidationError("Reservation not found or not yours.")
        if res["status"] not in ("CHECKED_IN", "REPORTED"):
            raise ValidationError("Check-In is required before Check-Out.")
        self._check_window(res)
        items = {i["asset_id"]: i for i in self.db.get_reservation_items(reservation_id)}
        extra = set(reports) - set(items)
        if extra:
            raise ValidationError(f"Items not in the reservation: {sorted(extra)}")

        rows, changes, broken = [], [], []
        for asset_id, item in items.items():
            if asset_id in reports:
                used, damaged = reports[asset_id]
            elif item["category"] == "DEVICE":
                used, damaged = item["requested_qty"], 0      # bench / device: default
            else:
                raise ValidationError(f"No quantity entered for {item['name']}.")
            validate_used_quantity(item, to_decimal(used), to_decimal(damaged))
            change = self.select_strategy(item["category"]).apply(item, used, damaged)
            if -change["stock_delta"] > to_decimal(item["current_stock"]):
                raise ValidationError(f"{item['name']}: insufficient stock (BR-03).")
            rows.append({"asset_id": asset_id, "used_qty": to_decimal(used),
                         "damaged_qty": int(to_decimal(damaged))})
            changes.append(change)
            if change["breakage_delta"]:
                broken.append({"reservation_id": reservation_id, "asset_id": asset_id,
                               "name": item["name"], "damaged_qty": change["breakage_delta"]})

        if res["session_id"] is not None:
            self.db.report_consumption(reservation_id, rows)          # -> REPORTED
            return []
        changes = [c for c in changes if c["stock_delta"] or c["breakage_delta"]]
        updated = self.db.finalize_checkout([reservation_id], changes,
                                            item_reports={reservation_id: rows})
        self._send_breakage(broken, updated)
        return self.subject.check_thresholds(updated)

    # ---- instructor's combined confirmation (BR-07)
    def confirm_session(self, session_id: int, instructor: dict) -> list[str]:
        session = self.db.get_reservation(session_id)
        if session is None or session["session_id"] is not None:
            raise ValidationError("Not a valid lab session.")
        if session["user_id"] != instructor["user_id"]:
            raise ValidationError("Only the session's instructor can confirm it.")
        if session["status"] != "CHECKED_IN":
            raise ValidationError("The session is not open (checked in).")
        self._check_window(session)
        members = self.db.get_session_members(session_id)
        waiting = [m["full_name"] for m in members if m["status"] == "CHECKED_IN"]
        if waiting:
            raise ValidationError("Students without a report: " + ", ".join(waiting))
        member_ids = [m["reservation_id"] for m in members if m["status"] == "REPORTED"]

        totals: dict[int, list] = defaultdict(lambda: [Decimal("0"), 0])
        broken = []
        for row in self.db.get_session_reports(session_id):
            if row["status"] != "REPORTED":
                continue
            ch = self.select_strategy(row["category"]).apply(row, row["used_qty"], row["damaged_qty"])
            totals[ch["asset_id"]][0] += ch["stock_delta"]
            totals[ch["asset_id"]][1] += ch["breakage_delta"]
            if ch["breakage_delta"]:
                broken.append({"reservation_id": row["reservation_id"], "asset_id": row["asset_id"],
                               "name": row["name"], "damaged_qty": ch["breakage_delta"]})
        changes = [{"asset_id": a, "stock_delta": d, "breakage_delta": b}
                   for a, (d, b) in totals.items() if d or b]

        stock = {a["asset_id"]: a for a in self.db.get_assets_by_ids([c["asset_id"] for c in changes])}
        for c in changes:
            a = stock[c["asset_id"]]
            if to_decimal(a["current_stock"]) + c["stock_delta"] < 0:
                raise ValidationError(f"{a['name']}: total reported quantity exceeds stock (BR-03).")

        updated = self.db.finalize_checkout([session_id, *member_ids], changes)
        self._send_breakage(broken, updated)
        return self.subject.check_thresholds(updated)


# ------------------------------------------------------------------ Lab Admin: broken items
def get_broken_items(db, status: Optional[str] = None) -> list[dict]:
    """Broken / faulty item records (FAULT_DAMAGE), newest first, with the asset's
    breakage numbers. status: None, 'OPEN', 'IN_REVIEW' or 'RESOLVED'."""
    rows = []
    assets = {a["asset_id"]: a for a in db.get_assets()}
    for f in db.get_feedback(status=status):
        if f["type"] != "FAULT_DAMAGE":
            continue
        a = assets.get(f.get("asset_id")) or {}
        rows.append({**f, "category": a.get("category"), "breakage_count": a.get("breakage_count"),
                     "breakage_threshold": a.get("breakage_threshold")})
    return rows
