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
    def badges(self, user: dict) -> dict[str, int]:
        uid, role = user["user_id"], user["role"]
        out = {"inbox": self._call(lambda: self.db.get_unread_count(uid))}
        if role == "INSTRUCTOR":
            out["approvals"] = len(self._call(lambda: self.db.get_pending_approvals(uid)))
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
        data["badges"] = self.badges(user)
        return data

    def _my_reservations(self, user: dict, limit: int = 4) -> tuple[list[dict], int]:
        rows = self._call(lambda: self.db.get_user_reservations(user["user_id"]))
        # newest first from the database; show the ones that still need something first
        order = {"CHECKED_IN": 0, "APPROVED": 1, "PENDING_APPROVAL": 2, "REPORTED": 3}
        rows = sorted(rows, key=lambda r: order.get(r["status"], 9))
        out = []
        for r in rows[:limit]:
            items = self._call(lambda: self.db.get_reservation_items(r["reservation_id"]))
            bench, materials = split_items(items)
            out.append({**r, "bench": bench, "materials": materials})
        return out, len(rows)

    def _undergrad(self, user: dict) -> dict:
        recents, total = self._my_reservations(user)
        today = datetime.now().astimezone().date()
        sessions = []
        for week in (today, today + timedelta(days=7)):          # this week + next week
            sessions += self._call(lambda w=week: self.db.get_week_sessions(user["user_id"], w))
        cache: dict[int, list] = {}
        for s in sessions:
            if s["template_id"] not in cache:
                cache[s["template_id"]] = self._call(
                    lambda t=s["template_id"]: self.db.get_template_materials(t))
            s["materials"] = split_items(cache[s["template_id"]])[1]
        return {"recents": recents, "recents_total": total, "grid": sessions}

    def _graduate(self, user: dict) -> dict:
        # v5: no inventory cards on Home any more (Member 1 shows them in the Inventory tab)
        recents, total = self._my_reservations(user)
        return {"recents": recents, "recents_total": total, "grid": []}

    def _instructor(self, user: dict) -> dict:
        uid = user["user_id"]
        pending = self._call(lambda: self.db.get_pending_approvals(uid))
        for p in pending[:4]:
            p["materials"] = split_items(self._call(
                lambda r=p["reservation_id"]: self.db.get_reservation_items(r)))[1]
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
        cache: dict[int, list] = {}
        for s in sessions:
            items = self._call(lambda sid=s["session_id"]: self.db.get_reservation_items(sid))
            s["total_benches"] = sum(1 for i in items if is_bench(i["name"]))
            if s["template_id"] not in cache:
                cache[s["template_id"]] = self._call(
                    lambda t=s["template_id"]: self.db.get_template_materials(t))
            s["materials"] = split_items(cache[s["template_id"]])[1]
            s["pending"] = pending_per_session.get(s["session_id"], 0)
            s["reported"] = 0
            if s["status"] == "CHECKED_IN":
                members = self._call(lambda sid=s["session_id"]: self.db.get_session_members(sid))
                s["reported"] = sum(1 for m in members if m["status"] in ("REPORTED", "COMPLETED"))
        return {"recents": pending[:4], "recents_total": len(pending), "grid": sessions}

    def _lab_admin(self, user: dict) -> dict:
        # v5: no inventory cards on Home any more, only the alert cards
        raw = self._call(self.db.get_stock_alerts)
        ids = {al["asset_id"] for al in raw}
        by_id = {a["asset_id"]: a for a in self._call(lambda: self.db.get_assets_by_ids(ids))}
        alerts = [{**al, "asset": by_id.get(al["asset_id"], {})} for al in raw]
        return {"recents": alerts[:6], "recents_total": len(alerts), "grid": []}

    # ---- Home buttons ----------------------------------------------------
    def join_session(self, user: dict, session_id: int, full_name: str, email: str,
                     bench_id: Optional[int] = None) -> dict:
        if not full_name.strip() or not email.strip():
            raise AppError("Please enter your full name and e-mail.", "empty")
        return self._call(lambda: self.db.join_session(user["user_id"], session_id,
                                                       full_name.strip(), email.strip(),
                                                       bench_id=bench_id))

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

    def __init__(self, base: AuthService):
        self.base = base
        self._materials: dict[int, list] = {}

    @property
    def db(self):
        return self.base.db

    def _call(self, func: Callable, *args, **kwargs):
        return self.base._call(func, *args, **kwargs)

    # ---- templates / assets (shared by the forms) -----------------------
    def templates(self) -> list[dict]:
        return self._call(self.db.get_templates)

    def template_materials(self, template_id: int) -> list[dict]:
        if template_id not in self._materials:
            self._materials[template_id] = self._call(
                lambda: self.db.get_template_materials(template_id))
        return self._materials[template_id]

    def assets(self) -> list[dict]:
        return [a for a in self._call(self.db.get_assets) if not is_bench(a["name"])]

    def all_benches(self) -> list[dict]:
        return [a for a in self._call(lambda: self.db.get_assets("DEVICE")) if is_bench(a["name"])]

    def free_benches(self, start: datetime, end: datetime) -> list[dict]:
        return self._call(lambda: self.db.get_free_benches(start, end))

    def availability(self, asset_ids, start: datetime, end: datetime) -> dict[int, float]:
        return {a: self._call(lambda a=a: self.db.get_available_qty(a, start, end))
                for a in asset_ids}

    # ---- UNDERGRAD: Lab Sessions tab ------------------------------------
    def week_sessions(self, user: dict) -> list[dict]:
        today = datetime.now().astimezone().date()
        out = []
        for week, day in ((0, today), (1, today + timedelta(days=7))):
            for s in self._call(lambda d=day: self.db.get_week_sessions(user["user_id"], d)):
                s["week"] = week
                s["materials"] = split_items(self.template_materials(s["template_id"]))[1]
                out.append(s)
        return out

    def session_detail(self, user: dict, session: dict) -> dict:
        """Benches of the session with their state (free / taken / mine) + the
        materials every student gets from the template."""
        sid = session["session_id"]
        items = self._call(lambda: self.db.get_reservation_items(sid))
        benches = [{"asset_id": i["asset_id"], "name": i["name"], "state": "free"}
                   for i in items if is_bench(i["name"])]
        devices = [i["name"] for i in items if not is_bench(i["name"])]
        by_id = {b["asset_id"]: b for b in benches}
        for m in self._call(lambda: self.db.get_session_members(sid)):
            if m["status"] not in ACTIVE_MEMBER:
                continue
            for it in self._call(lambda r=m["reservation_id"]: self.db.get_reservation_items(r)):
                if it["asset_id"] in by_id:
                    by_id[it["asset_id"]]["state"] = ("mine" if m["user_id"] == user["user_id"]
                                                      else "taken")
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
        out = []
        for r in rows[:limit]:
            bench, mats = split_items(self._call(
                lambda i=r["reservation_id"]: self.db.get_reservation_items(i)))
            out.append({**r, "bench": bench, "materials": mats})
        return out

    # ---- INSTRUCTOR: Lab Sessions tab -------------------------------------
    def create_session(self, user: dict, template_id: Optional[int], start: datetime,
                       end: datetime, room: str, target_group: str,
                       class_year: Optional[int], bench_ids: list[int]) -> dict:
        if not template_id:
            raise AppError("Please choose an experiment template.", "empty")
        if not bench_ids:
            raise AppError("Choose at least one lab bench for the students.", "empty")
        if start < datetime.now().astimezone():
            raise AppError("This time is in the past. Please choose a later time.", "empty")
        devices = [(m["asset_id"], m["qty"]) for m in self.template_materials(template_id)
                   if m["category"] == "DEVICE" and not is_bench(m["name"])]
        items = [(b, 1) for b in bench_ids] + devices
        return self._call(lambda: self.db.create_reservation(
            user["user_id"], template_id, "COURSE", start, end, items,
            room=room or None, target_group=(target_group or "").strip() or None,
            target_class_year=class_year))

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
        items = self._call(lambda: self.db.get_reservation_items(session_id))
        bench_ids = {i["asset_id"] for i in items if is_bench(i["name"])}
        members = []
        for m in self._call(lambda: self.db.get_session_members(session_id)):
            if m["status"] in ("REJECTED", "CANCELLED"):
                continue
            its = self._call(lambda r=m["reservation_id"]: self.db.get_reservation_items(r))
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
# 4) STRATEGY + OBSERVER  (Member 3: Check-Out stock calculation, stock alerts)
# =====================================================================
# DeviceStrategy / GlasswareStrategy / ChemicalStrategy, StockSubject / StockObserver ...
