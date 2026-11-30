"""
member3_screens.py — QR Check-In / Check-Out screens (Member 3, steps 8–10)
==========================================================================
Only uses the menu tabs that already exist in ui_screens.py (no new menu item):

    tab        role                 screen
    checkin    UNDERGRAD, GRAD      StudentCheckInScreen   (QR Check-In, then Check-Out on the same page)
    checkout   INSTRUCTOR           InstructorSessionScreen (open the session with a bench QR,
                                                            live attendance, combined Check-Out)
    alerts     LAB_ADMIN            StockAlertsScreen      (Observer: stock / breakage alerts and
                                                            the items broken at Check-Out)
    feedback   UNDERGRAD, GRAD,     FeedbackScreen         (member3_feedback.py, step 11)
               INSTRUCTOR
    petitions  LAB_ADMIN            PetitionsScreen        (member3_feedback.py, step 11)
    reports    LAB_ADMIN            ReportsScreen          (member3_reports.py: consumption and
                                                            breakage reports, CSV export)

Same look as the team's screens (ui_screens.py / inventory_common.py tokens).
UI only: the rules are in models_patterns.py (section 4) and lab_rules.py. Every
database call goes through the existing database.py functions and runs in the
background (run_task). The database is not changed.

Test alone (signs in like the app):  python member3_screens.py <school_no or e-mail> <password>
"""
from __future__ import annotations

import gc
import re
from functools import lru_cache
from datetime import timedelta
from typing import Any, Callable, Optional

import customtkinter as ctk

from database import get_db
from inventory_common import AMBER as AMBER_TAG, GREEN as GREEN_TAG, GREY as GREY_TAG, RED as RED_TAG
from inventory_common import badge, box, run_async
from lab_rules import (CHECKIN_OPENS_BEFORE_MIN, CHECKOUT_OPENS_BEFORE_END_MIN, CHECKOUT_REMINDER,
                       DAY_NAMES, MAX_CHEMICAL_ML_PER_REPORT, SAFETY_CONFIRM_TEXT, SAFETY_RULES,
                       SAFETY_TITLE, checkin_window_text, checkout_window_text, parse_quantity)
from models_patterns import (AlertLog, BreakageRecordWriter, BreakageSubject, CheckInService, CheckOutService,
                             StockSubject, ValidationError, fmt_qty, friendly_error, get_broken_items, is_bench)
from qr_scan_view import QRScanDialog
from ui_screens import (BORDER, CORAL, FIELD, FIELD_HOVER, LGREEN, MOSS, MOSS_HOVER, MUTED, TEXT, WHITE,
                        MessageBox, PillEntry, icon, primary_button, small_button)
from ui_screens import font as _team_font

SEP = "  ·  "

# Font sizes, same as the Home page (ui_screens.HomePage / HomeCard):
# card titles 16, normal text 14, small grey text 13, tags 12.
TEXT_SIZE = 14
SMALL_SIZE = 13
TAG_SIZE = 12


@lru_cache(maxsize=None)
def font(size: int = 13, bold: bool = False) -> ctk.CTkFont:
    """Same fonts as ui_screens.font, but created once and reused (pages are rebuilt often)."""
    return _team_font(size, bold)


# =====================================================================
# Services (one set per database connection, shared by all screens)
# =====================================================================
class Member3Services:
    _cache: dict[int, "Member3Services"] = {}

    def __init__(self, db):
        self.db = db
        self.alert_log = AlertLog()                     # stock alerts of this app run
        stock = StockSubject()
        stock.attach(self.alert_log)
        breakage = BreakageSubject()
        breakage.attach(BreakageRecordWriter(db))       # broken item -> feedback record -> Lab Admin
        self.checkin = CheckInService(db)
        self.checkout = CheckOutService(db, stock, breakage)

    @classmethod
    def of(cls, db) -> "Member3Services":
        if id(db) not in cls._cache:
            cls._cache[id(db)] = cls(db)
        return cls._cache[id(db)]


# =====================================================================
# Small helpers (team look)
# =====================================================================
def by_relevance(rows: list[dict], now) -> list[dict]:
    """Open / running first, then upcoming, finished ones last (so the right one is picked)."""
    def key(r):
        ended = local(r["end_time"]) < local(now)
        gone = r["status"] in ("CANCELLED", "REJECTED")
        return (gone, r["status"] not in ("CHECKED_IN", "REPORTED"), ended, r["start_time"])
    return sorted(rows, key=key)


def local(dt):
    return dt.astimezone() if getattr(dt, "tzinfo", None) else dt


def when(r: dict) -> str:
    s, e = local(r["start_time"]), local(r["end_time"])
    return f"{DAY_NAMES[s.weekday()]} {s:%d.%m.%Y}{SEP}{s:%H:%M} – {e:%H:%M}"


def short_when(r: dict) -> str:
    s = local(r["start_time"])
    return f"{DAY_NAMES[s.weekday()]} {s:%d.%m}  {s:%H:%M}"


def card(parent, **pack) -> ctk.CTkFrame:
    """White card with a light border (same as the Home cards)."""
    c = ctk.CTkFrame(parent, fg_color=WHITE, corner_radius=10, border_width=2, border_color=BORDER)
    c.pack(**({"fill": "x", "pady": (0, 12)} | pack))
    return c


def card_title(parent, title: str, sub: str = "", icon_name: Optional[str] = None) -> ctk.CTkFrame:
    """Card heading. Returns the heading row, so a button can be put on its right side."""
    head = box(parent)
    head.pack(fill="x", padx=18, pady=(14, 0))
    ctk.CTkLabel(head, text=f"  {title}" if icon_name else title, font=font(16, bold=True), text_color=TEXT,
                 image=icon(icon_name, MOSS, 20) if icon_name else None, compound="left",
                 anchor="w").pack(side="left")
    if sub:
        ctk.CTkLabel(parent, text=sub, font=font(SMALL_SIZE), text_color=MUTED, anchor="w", justify="left",
                     wraplength=620).pack(fill="x", padx=18, pady=(2, 0))
    return head


def columns(parent, left_width: int = 290) -> tuple[ctk.CTkFrame, ctk.CTkFrame]:
    row = box(parent)
    row.pack(fill="both", expand=True, pady=(6, 0))
    row.grid_columnconfigure(1, weight=1)
    left = ctk.CTkFrame(row, fg_color="transparent", width=left_width)
    left.grid(row=0, column=0, sticky="nw")
    right = box(row)
    right.grid(row=0, column=1, sticky="nwe", padx=(16, 0))
    return left, right


def list_item(parent, title: str, sub: str, active: bool, command: Callable, tag=None) -> None:
    """Row of a left list. Selected = light green with a green border (like the chips)."""
    item = ctk.CTkFrame(parent, fg_color=LGREEN if active else FIELD, corner_radius=8,
                        border_width=1, border_color=MOSS if active else FIELD, cursor="hand2")
    item.pack(fill="x", padx=12, pady=4)
    top = box(item)
    top.pack(fill="x", padx=12, pady=(8, 0))
    ctk.CTkLabel(top, text=title, font=font(TEXT_SIZE, bold=True), text_color=TEXT, anchor="w").pack(side="left")
    if tag:
        badge(top, tag[0], tag[1], size=TAG_SIZE).pack(side="right")
    ctk.CTkLabel(item, text=sub, font=font(SMALL_SIZE), text_color=MUTED, anchor="w").pack(fill="x", padx=12,
                                                                                         pady=(0, 8))
    for w in (item, top, *item.winfo_children(), *top.winfo_children()):
        w.bind("<Button-1>", lambda _e: command(), add="+")


def note(parent, text: str) -> None:
    ctk.CTkLabel(parent, text=text, font=font(SMALL_SIZE), text_color=MUTED, justify="left", anchor="w",
                 wraplength=250).pack(fill="x", padx=16, pady=(4, 14))


def status_line(parent, text: str, kind: str = "info") -> None:
    """Coloured status line: ok (green), wait (amber), error (red), info (grey)."""
    bg, fg = {"ok": GREEN_TAG, "wait": AMBER_TAG, "error": RED_TAG}.get(kind, GREY_TAG)
    name = {"ok": "check", "error": "alert", "wait": "bell"}.get(kind, "key")
    line = ctk.CTkFrame(parent, fg_color=bg, corner_radius=8)
    line.pack(fill="x", padx=18, pady=(10, 4))
    ctk.CTkLabel(line, text=f"  {text}", image=icon(name, fg, 18), compound="left", font=font(TEXT_SIZE, bold=True),
                 text_color=fg, anchor="w", justify="left", wraplength=600).pack(fill="x", padx=12, pady=9)


def stepper(parent, labels: list[str], active: int, failed: bool = False) -> None:
    row = box(parent)
    row.pack(fill="x", padx=18, pady=(14, 4))
    for i, text in enumerate(labels):
        done, cur = i < active, i == active
        cell = box(row)
        cell.pack(side="left", expand=True, fill="x")
        bg = MOSS if done else (RED_TAG[0] if cur and failed else (LGREEN if cur else FIELD))
        fg = WHITE if done else (CORAL if cur and failed else (MOSS if cur else MUTED))
        ctk.CTkLabel(cell, text="" if done else str(i + 1), image=icon("check", WHITE, 14) if done else None,
                     width=32, height=32, corner_radius=16, fg_color=bg, text_color=fg,
                     font=font(13, bold=True)).pack()
        ctk.CTkLabel(cell, text=text, font=font(11, bold=cur), text_color=TEXT if done or cur else MUTED,
                     justify="center").pack(pady=(3, 0))


def kv(parent, key: str, value: str) -> None:
    r = ctk.CTkFrame(parent, fg_color=FIELD, corner_radius=17)
    r.pack(fill="x", padx=18, pady=3)
    ctk.CTkLabel(r, text=key, font=font(SMALL_SIZE), text_color=MUTED).pack(side="left", padx=14, pady=6)
    ctk.CTkLabel(r, text=value, font=font(TEXT_SIZE, bold=True), text_color=TEXT).pack(side="right", padx=14)


def secondary_button(parent, text: str, command: Callable, **kw) -> ctk.CTkButton:
    return ctk.CTkButton(parent, text=text, command=command, height=40, corner_radius=20, fg_color=FIELD,
                         hover_color=FIELD_HOVER, text_color=TEXT, font=font(14, bold=True), **kw)


def danger_button(parent, text: str, command: Callable) -> ctk.CTkButton:
    return ctk.CTkButton(parent, text=text, command=command, height=34, corner_radius=17,
                         fg_color=RED_TAG[0], hover_color="#F5D5D1", text_color=RED_TAG[1],
                         font=font(13, bold=True))


def safety_box(parent, title: str, lines: list[str], numbered: bool = True) -> None:
    f = ctk.CTkFrame(parent, fg_color=AMBER_TAG[0], corner_radius=8)
    f.pack(fill="x", padx=18, pady=(10, 4))
    ctk.CTkLabel(f, text=f"  {title}", image=icon("alert", AMBER_TAG[1], 16), compound="left",
                 font=font(13, bold=True), text_color=AMBER_TAG[1], anchor="w").pack(fill="x", padx=12, pady=(9, 2))
    for i, line in enumerate(lines, start=1):
        ctk.CTkLabel(f, text=(f"{i}. " if numbered else "• ") + line, font=font(12), text_color=TEXT,
                     anchor="w", justify="left", wraplength=600).pack(fill="x", padx=14)
    box(f, height=8).pack()


def numbers_only(pill, maximum, decimals: bool) -> None:
    """Only digits can be typed (and one . or , for ml), and never more than `maximum`.
    Other keys are ignored with a short beep, so letters like "KIRIK" cannot be entered."""
    pattern = re.compile(r"\d{0,5}([.,]\d{0,2})?" if decimals else r"\d{0,4}")
    top = float(maximum) if maximum is not None else None

    def allowed(new_text: str) -> bool:
        if new_text == "":
            return True
        ok = pattern.fullmatch(new_text) is not None
        if ok and top is not None and new_text not in (".", ","):
            ok = float(new_text.replace(",", ".")) <= top
        if not ok:
            pill.entry.bell()
        return ok
    pill.entry.configure(validate="key", validatecommand=(pill.entry.register(allowed), "%P"))


def scan_choices(db, reservation_id: int, own: dict,
                 items: Optional[list[dict]] = None) -> list[tuple[str, Optional[str]]]:
    """Labels the simulated camera can 'see': the right one, a wrong one, an unreadable one.
    items: the reservation's items if they are already loaded (saves one query)."""
    items = items if items is not None else db.get_reservation_items(reservation_id)
    serials = {i["serial_no"] for i in items}
    other = next((a for a in db.get_assets(own["category"]) if a["serial_no"] not in serials), None)
    out = [(f"Your label: {own['name']} ({own['serial_no']})", own["serial_no"])]
    if other:
        out.append((f"Wrong label: {other['name']} ({other['serial_no']})", other["serial_no"]))
    out.append(("Dirty / scratched label (unreadable)", None))
    return out


def items_of_many(db, reservation_ids: list[int]) -> dict[int, list[dict]]:
    """Items of many reservations: {reservation_id: [items]}.
    Uses Member 1's get_reservation_items_many (ONE query) when database.py has it,
    otherwise falls back to one query per reservation (older database.py)."""
    if not reservation_ids:
        return {}
    many = getattr(db, "get_reservation_items_many", None)
    if many is not None:
        return many(reservation_ids)
    return {rid: db.get_reservation_items(rid) for rid in reservation_ids}


class ScanBox:
    """'QR code / serial number' card: entry + 'Scan QR (simulation)' + action button."""

    def __init__(self, parent, choices, action_text: str, on_submit: Callable[[str], None],
                 scan_title: str, hint: str):
        self.choices, self.on_submit, self.scan_title, self.hint = choices, on_submit, scan_title, hint
        f = ctk.CTkFrame(parent, fg_color=WHITE, corner_radius=6, border_width=1, border_color=BORDER)
        f.pack(fill="x", padx=18, pady=(10, 0))
        ctk.CTkLabel(f, text="  QR code / serial number", image=icon("qr", MOSS, 16), compound="left",
                     font=font(13, bold=True), text_color=TEXT, anchor="w").pack(fill="x", padx=12, pady=(10, 6))
        line = box(f)
        line.pack(fill="x", padx=12)
        self.entry = PillEntry(line, "e.g. BNC-02", on_enter=self.submit)
        self.entry.pack(side="left", fill="x", expand=True)
        ctk.CTkButton(line, text="  Scan QR (simulation)", image=icon("qr", TEXT, 16), compound="left",
                      height=36, corner_radius=18, fg_color=FIELD, hover_color=FIELD_HOVER, text_color=TEXT,
                      font=font(13, bold=True), command=self.open_scanner).pack(side="left", padx=(8, 0))
        ctk.CTkLabel(f, text="No camera? Type the serial number printed under the QR label.",
                     font=font(12), text_color=MUTED, anchor="w").pack(fill="x", padx=12, pady=(4, 10))
        self.button = primary_button(parent, action_text, self.submit)
        self.button.pack(fill="x", padx=18, pady=(10, 0))

    def open_scanner(self) -> None:
        QRScanDialog(self.entry, self.choices, self.scanned, title=self.scan_title, hint=self.hint)

    def scanned(self, serial: str) -> None:
        self.entry.set(serial)
        self.submit()

    def submit(self) -> None:
        self.on_submit(self.entry.get())


# =====================================================================
# Base class: load in the background, then draw
# =====================================================================
class Member3Screen(ctk.CTkFrame):
    def __init__(self, master: Any, user: dict, db: Any = None, run_task: Optional[Callable] = None,
                 reservation: Optional[dict] = None, session: Optional[dict] = None, **_ignored: Any):
        super().__init__(master, fg_color="transparent")
        self.user, self.run_task = user, run_task
        self.db = db or get_db()
        self.svc = Member3Services.of(self.db)
        # Home cards already send reservation=... ("Check in") / session=... ("Check-Out"):
        # that booking / session is selected first.
        picked = reservation or session or {}
        self.selected: Optional[int] = picked.get("reservation_id") or picked.get("session_id")
        self.message = MessageBox(self)
        self.body = box(self)
        self.body.pack(fill="both", expand=True)
        ctk.CTkLabel(self.body, text="Loading…", font=font(13), text_color=MUTED).pack(anchor="w")
        self._refresh_job = None
        self.reload()

    # ---- data
    def fetch(self) -> dict:
        raise NotImplementedError

    def render(self, data: dict) -> None:
        raise NotImplementedError

    def run(self, work: Callable, ok: Callable, err: Callable) -> None:
        # Clean up old widgets/fonts here on the UI thread first: if Python cleaned them up
        # inside the background thread, Tkinter could freeze (the "Loading…" bug).
        gc.collect()
        run_async(self, self.run_task, work, ok, err)

    def reload(self) -> None:
        self.run(self.fetch, self._show_data, self._load_failed)

    def _show_data(self, data: dict) -> None:
        for w in self.body.winfo_children():
            w.destroy()
        self.render(data)
        self._cancel_refresh()
        if self.auto_refresh(data):
            # Another PC may change the state (e.g. the instructor opens the session):
            # read it again from the database every REFRESH_MS.
            self._refresh_job = self.after(self.REFRESH_MS, self.reload)

    REFRESH_MS = 15000

    def auto_refresh(self, data: dict) -> bool:
        """True = this page waits for something done on another PC, so it reloads itself."""
        return False

    def _cancel_refresh(self) -> None:
        if self._refresh_job is not None:
            self.after_cancel(self._refresh_job)
            self._refresh_job = None

    def destroy(self) -> None:
        self._cancel_refresh()
        super().destroy()

    def _load_failed(self, exc: Exception) -> None:
        for w in self.body.winfo_children():
            w.destroy()
        ctk.CTkLabel(self.body, text=f"Cannot load this page: {friendly_error(exc)}", font=font(13),
                     text_color=CORAL).pack(anchor="w")

    # ---- actions
    def show(self, text: str, kind: str = "success") -> None:
        self.message.show(text, kind, before=self.body)

    def act(self, work: Callable, ok_text, kind: str = "success") -> None:
        """Run a button's database work in the background, then show the result and reload."""
        def ok(result):
            self.show(ok_text(result) if callable(ok_text) else ok_text, kind)
            self.reload()
        self.run(work, ok, lambda exc: self.show(friendly_error(exc), "error"))

    def select(self, rid: int) -> None:
        self.selected = rid
        self.message.hide()
        self.reload()

    def go(self, tab: str, **kwargs) -> None:
        """Open another menu tab (only works inside the app, not in the test window)."""
        if hasattr(self.master, "go"):
            self.master.go(tab, **kwargs)


# =====================================================================
# 9a + 10a) Student page: QR Check-In, then Check-Out on the same page
#           (menu tab "checkin" of UNDERGRAD and GRAD)
# =====================================================================
class StudentCheckInScreen(Member3Screen):
    SESSION_STEPS = ["Join request\naccepted", "Instructor opens\nthe session", "You scan your\nbench QR",
                     "Check-Out at\nthe end"]
    OWN_STEPS = ["Booking\napproved", "Check-In window\nopen", "You scan the\nQR code", "Check-Out at\nthe end"]
    SESSION_ACTIVE = {"PENDING": 0, "CLOSED": 1, "WAITING_SESSION": 1, "READY": 2,
                      "IN": 3, "REPORTED": 3, "DONE": 4, "CANCELLED": 0}
    OWN_ACTIVE = {"PENDING": 0, "CLOSED": 1, "READY": 2, "IN": 3, "REPORTED": 3, "DONE": 4, "CANCELLED": 0}
    TAGS = {"PENDING_APPROVAL": ("Pending", AMBER_TAG), "APPROVED": ("Approved", GREEN_TAG),
            "CHECKED_IN": ("Checked in", GREEN_TAG), "REPORTED": ("Reported", GREY_TAG),
            "CANCELLED": ("Cancelled", RED_TAG), "REJECTED": ("Rejected", RED_TAG)}

    def fetch(self) -> dict:
        grad = self.user["role"] == "GRAD"
        rows = [r for r in self.db.get_user_reservations(self.user["user_id"])
                if r["status"] in self.TAGS
                and (r["session_id"] is None if grad else r["session_id"] is not None)   # GRAD: own only
                and (r["status"] not in ("CANCELLED", "REJECTED")                    # cancelled: show it
                     or local(r["end_time"]) > local(self.svc.checkin.now()) - timedelta(hours=12))]
        rows = by_relevance(rows, self.svc.checkin.now())
        if self.selected not in {r["reservation_id"] for r in rows}:
            self.selected = rows[0]["reservation_id"] if rows else None
        data = {"rows": rows, "res": None}
        if self.selected:
            # Speed-up plan: every row is read ONCE and handed to the helpers
            # (before: 8-9 queries, now 4-5; each query is ~0.24 s to Neon).
            rid = self.selected
            res = self.db.get_reservation(rid)
            items = self.db.get_reservation_items(rid)
            session = self.db.get_reservation(res["session_id"]) if res["session_id"] else None
            own = self.svc.checkin.own_label(rid, items)
            state = self.svc.checkin.student_state(rid, res, session)
            data.update(res=res, items=items, own=own, state=state,
                        teacher=session["owner"] if session else None,
                        # the scanner list is only needed while the student can scan
                        choices=scan_choices(self.db, rid, own, items) if state[0] == "READY" else [])
        return data

    def render(self, d: dict) -> None:
        grad = self.user["role"] == "GRAD"
        left, right = columns(self.body)
        lst = card(left)
        card_title(lst, "My bookings" if grad else "My lab sessions",
                   "Your own thesis / research bookings" if grad else "Sessions you joined")
        box(lst, height=6).pack()
        if not d["rows"]:
            note(lst, "Nothing to check in. Make a booking first." if grad else
                 "You have not joined a lab session yet. Join one on the Lab Sessions page.")
        for r in d["rows"]:
            list_item(lst, r["template"], short_when(r), r["reservation_id"] == self.selected,
                      lambda r=r: self.select(r["reservation_id"]), self.TAGS.get(r["status"]))
        box(lst, height=8).pack()
        info = card(left)
        card_title(info, "Time rules")
        note(info, f"Check-In opens {CHECKIN_OPENS_BEFORE_MIN} minutes before the start and closes at the end."
                   + ("" if grad else " Your instructor opens the session first.")
                   + f"\n\nCheck-Out opens {CHECKOUT_OPENS_BEFORE_END_MIN} minutes before the end.\n\n"
                     f"Chemicals: the used ml is deducted (max {MAX_CHEMICAL_ML_PER_REPORT} ml). "
                     "Glassware: only broken pieces are deducted and reported to the Lab Admin.")

        main = card(right)
        res = d["res"]
        if res is None:
            card_title(main, "Nothing to check in", "")
            box(main, height=14).pack()
            return
        in_session = res["session_id"] is not None
        state, text = d["state"]
        card_title(main, f"{res['template']}", when(res), "qr")
        ctk.CTkLabel(main, text=(f"Lab session of {d['teacher']}{SEP}your place: {d['own']['name']}" if in_session
                                 else f"Own booking ({res['purpose'].lower()}){SEP}{d['own']['name']}"),
                     font=font(12), text_color=MUTED, anchor="w").pack(fill="x", padx=18)
        steps, active = (self.SESSION_STEPS, self.SESSION_ACTIVE) if in_session else (self.OWN_STEPS, self.OWN_ACTIVE)
        stepper(main, steps, active[state], failed=state in ("CLOSED", "CANCELLED"))
        kind = {"IN": "ok", "REPORTED": "ok", "DONE": "ok", "CLOSED": "error", "CANCELLED": "error",
                "READY": "info"}.get(state, "wait")
        status_line(main, text, kind)

        if state == "READY":
            self.ready_view(main, d, in_session)
        elif state in ("WAITING_SESSION", "PENDING"):
            secondary_button(main, "Refresh", self.reload).pack(fill="x", padx=18, pady=(8, 0))
        if state in ("IN", "REPORTED"):
            self.checkout_form(main, res, d["items"])
        else:
            items = box(main)
            items.pack(fill="x", pady=(12, 0))
            ctk.CTkLabel(items, text="Items in this booking", font=font(13, bold=True), text_color=TEXT,
                         anchor="w").pack(fill="x", padx=18, pady=(0, 2))
            for it in d["items"]:
                kv(items, f"{it['serial_no']}   {it['name']}", fmt_qty(it["requested_qty"], it["unit"]) or "1")
        box(main, height=16).pack()

    def auto_refresh(self, d: dict) -> bool:
        # waiting for the instructor on another PC: accept the join request / open the session
        return d["res"] is not None and d["state"][0] in ("WAITING_SESSION", "PENDING")

    # ---- Check-In
    def ready_view(self, main, d: dict, in_session: bool) -> None:
        safety_box(main, SAFETY_TITLE, SAFETY_RULES)
        self.safety = ctk.CTkCheckBox(main, text=SAFETY_CONFIRM_TEXT, font=font(12), text_color=TEXT,
                                      fg_color=MOSS, hover_color=MOSS_HOVER, border_color=MUTED,
                                      corner_radius=4)
        self.safety.pack(anchor="w", padx=18, pady=(8, 0))
        where = "your bench" if in_session else "the device"
        self.scan = ScanBox(main, d["choices"], "Check In",
                            self.submit, f"Scan the QR on {where}",
                            f"Hold the QR label of {where} ({d['own']['serial_no']}) in front of the camera.")
        danger_button(main, "Report a faulty item", self.report_fault).pack(fill="x", padx=18, pady=(8, 0))

    def submit(self, serial: str) -> None:
        rid, safe = self.selected, bool(self.safety.get())
        self.act(lambda: self.svc.checkin.check_in(rid, self.user, serial, safe),
                 "QR code accepted. You are checked in (your instructor sees it on the attendance list). "
                 "Do the Check-Out on this page at the end.")

    def report_fault(self) -> None:
        rid = self.selected
        serial = self.scan.entry.get().strip().upper()
        item = next((i for i in self.db.get_reservation_items(rid) if i["serial_no"] == serial), None)
        if item is None:
            return self.show("Scan or type the serial number of the faulty item first.", "error")
        text = ctk.CTkInputDialog(title="Report a faulty item",
                                  text=f"{item['name']}: describe the fault (at least 10 characters)").get_input()
        if text is None:
            return
        self.act(lambda: self.svc.checkin.report_fault(rid, self.user, item["asset_id"], text),
                 "Fault reported to the Lab Admin. The item is marked faulty and this booking is cancelled.")

    # ---- Check-Out (same page, after Check-In)
    def checkout_form(self, main, res: dict, items: list[dict]) -> None:
        ctk.CTkLabel(main, text="Check-Out", font=font(15, bold=True), text_color=TEXT, anchor="w"
                     ).pack(fill="x", padx=18, pady=(14, 0))
        ctk.CTkLabel(main, text="Your instructor confirms your report at the end of the class; stock changes then."
                     if res["session_id"] else "Own booking: stock is updated when you submit.",
                     font=font(12), text_color=MUTED, anchor="w").pack(fill="x", padx=18)
        is_open, text = checkout_window_text(res["start_time"], res["end_time"], self.svc.checkout.clock())
        if not is_open:
            status_line(main, text, "wait")
        table = ctk.CTkFrame(main, fg_color=WHITE, corner_radius=6, border_width=1, border_color=BORDER)
        table.pack(fill="x", padx=18, pady=(10, 0))
        grid = box(table)
        grid.pack(fill="x", padx=12, pady=10)
        for c, (h, w) in enumerate([("Material", 210), ("Requested", 90), ("Used", 90), ("Broken", 80)]):
            ctk.CTkLabel(grid, text=h, width=w, anchor="w", font=font(12, bold=True), text_color=MUTED
                         ).grid(row=0, column=c, padx=4, pady=(0, 4), sticky="w")
        self.rows: dict[int, tuple] = {}
        for n, it in enumerate(items, start=1):
            ctk.CTkLabel(grid, text=it["name"], width=210, anchor="w", font=font(13), text_color=TEXT
                         ).grid(row=n, column=0, padx=4, sticky="w")
            ctk.CTkLabel(grid, text=fmt_qty(it["requested_qty"], it["unit"]) or "1", width=90, anchor="w",
                         font=font(13), text_color=MUTED).grid(row=n, column=1, padx=4, sticky="w")
            if it["category"] == "DEVICE":
                badge(grid, "released", GREY_TAG, size=11).grid(row=n, column=2, padx=4, pady=3, sticky="w")
                continue
            used = PillEntry(grid)
            used.entry.configure(width=60)
            used.set(fmt_qty(it["used_qty"] if it["used_qty"] is not None else it["requested_qty"]))
            used.grid(row=n, column=2, padx=4, pady=3, sticky="w")
            numbers_only(used, it["requested_qty"], decimals=it["category"] == "CHEMICAL")
            broken = None
            if it["category"] == "GLASSWARE":
                broken = PillEntry(grid)
                broken.entry.configure(width=46)
                broken.set(str(it["damaged_qty"] or 0))
                broken.grid(row=n, column=3, padx=4, pady=3, sticky="w")
                numbers_only(broken, it["requested_qty"], decimals=False)
            self.rows[it["asset_id"]] = (used, broken, it)
        ctk.CTkLabel(main, text="Numbers only: ml for chemicals, whole pieces for glassware. "
                                "Used can be at most the requested amount; broken at most the used pieces.",
                     font=font(12), text_color=MUTED, anchor="w", justify="left", wraplength=620
                     ).pack(fill="x", padx=18, pady=(4, 0))
        safety_box(main, "Before you leave", CHECKOUT_REMINDER, numbered=False)
        btn = primary_button(main, "Update Report" if res["status"] == "REPORTED" else "Submit Report",
                             self.submit_checkout)
        btn.configure(state="normal" if is_open else "disabled", fg_color=MOSS if is_open else FIELD,
                      text_color_disabled=MUTED)
        btn.pack(fill="x", padx=18, pady=(10, 0))

    def submit_checkout(self) -> None:
        reports, broken = {}, 0
        try:
            for aid, (used, dmg, it) in self.rows.items():
                d = parse_quantity(dmg.get() if dmg else "0", it["name"])
                reports[aid] = (parse_quantity(used.get(), it["name"]), d)
                broken += int(d) if it["category"] == "GLASSWARE" else 0
        except ValidationError as err:
            return self.show(str(err), "error")
        rid, in_session = self.selected, None

        def work():
            nonlocal in_session
            in_session = self.db.get_reservation(rid)["session_id"] is not None
            return self.svc.checkout.submit_report(rid, self.user, reports)

        def text(alerts):
            t = ("Report saved. Waiting for the instructor's confirmation (you can still correct it)."
                 if in_session else "Check-Out completed. Stock is updated.")
            if broken:
                t += (f" {broken} broken piece(s) will be sent to the Lab Admin after the instructor confirms."
                      if in_session else f" {broken} broken piece(s) were reported to the Lab Admin.")
            return t + "".join(f"\n• {a}" for a in alerts or [])
        self.act(work, text)


# =====================================================================
# 9b + 10b) Instructor page: open the session (bench QR), live attendance,
#           combined Check-Out at the end  (menu tab "checkout" of INSTRUCTOR)
# =====================================================================
class InstructorSessionScreen(Member3Screen):
    STEPS = ["Open the\nsession", "Students scan\ntheir bench QR", "Combined Check-Out\nat the end"]

    def __init__(self, *args, **kwargs):
        self.confirm_remove: Optional[int] = None      # reservation whose "Remove" was pressed once
        super().__init__(*args, **kwargs)

    def fetch(self) -> dict:
        rows = [r for r in self.db.get_user_reservations(self.user["user_id"])
                if r["session_id"] is None and r["purpose"] == "COURSE" and r["status"] in ("APPROVED", "CHECKED_IN")]
        rows = by_relevance(rows, self.svc.checkin.now())
        if self.selected not in {r["reservation_id"] for r in rows}:
            self.selected = rows[0]["reservation_id"] if rows else None
        data = {"rows": rows, "session": None}
        if self.selected:
            # Speed-up plan: the session and its items are read ONCE, and the benches of all
            # students come in ONE query (before: 8 + one query per student).
            sid = self.selected
            session = self.db.get_reservation(sid)
            items = self.db.get_reservation_items(sid)
            benches = [i for i in items if is_bench(i["name"])]
            members = self.svc.checkin.attendance(sid, self.user, session)  # live, from the database
            member_items = items_of_many(self.db, [m["reservation_id"] for m in members])
            for m in members:
                m["bench"] = next((i["serial_no"] for i in member_items.get(m["reservation_id"], [])
                                   if is_bench(i["name"])), "-")
            own = benches[0] if benches else self.svc.checkin.own_label(sid, items)
            data.update(session=session, benches=benches, members=members, own=own,
                        # the scanner list is only needed before the session is opened
                        choices=scan_choices(self.db, sid, own, items) if session["status"] == "APPROVED" else [],
                        reports=self.db.get_session_reports(sid) if session["status"] == "CHECKED_IN" else [])
        return data

    def auto_refresh(self, d: dict) -> bool:
        # students check in on their own PCs: keep the attendance list up to date
        return d["session"] is not None and d["session"]["status"] == "CHECKED_IN"

    def render(self, d: dict) -> None:
        left, right = columns(self.body)
        lst = card(left)
        card_title(lst, "My lab sessions", "Approved sessions you lead")
        box(lst, height=6).pack()
        if not d["rows"]:
            note(lst, "No approved lab session. Create one on the Lab Sessions page.")
        for r in d["rows"]:
            tag = ("Open", GREEN_TAG) if r["status"] == "CHECKED_IN" else None
            list_item(lst, r["template"], short_when(r), r["reservation_id"] == self.selected,
                      lambda r=r: self.select(r["reservation_id"]), tag)
        box(lst, height=8).pack()

        main = card(right)
        session = d["session"]
        if session is None:
            card_title(main, "No lab session", "")
            box(main, height=14).pack()
            return
        members = d["members"]
        inside = sum(m["status"] in ("CHECKED_IN", "REPORTED") for m in members)
        counts = [("In the lab", inside),
                  ("Not scanned yet", sum(m["status"] == "APPROVED" for m in members)),
                  ("Reported (Check-Out)", sum(m["status"] == "REPORTED" for m in members)),
                  ("Join request not accepted", sum(m["status"] == "PENDING_APPROVAL" for m in members))]
        stats = card(left)
        card_title(stats, "Students")
        box(stats, height=4).pack()
        for k, v in counts:
            kv(stats, k, str(v))
        box(stats, height=12).pack()

        card_title(main, session["template"], f"{when(session)}{SEP}{len(d['benches'])} benches{SEP}"
                                              f"{session.get('room') or 'room not set'}", "calendar")
        if session["status"] == "APPROVED":
            stepper(main, self.STEPS, 0)
            is_open, text = checkin_window_text(session["start_time"], session["end_time"],
                                                self.svc.checkin.now())
            status_line(main, f"{text} Scan any bench QR of this session to open it. "
                              "Students can check in only after that." if is_open else text,
                        "info" if is_open else "error")
            self.scan = ScanBox(main, d["choices"], "Open Session", self.open_session,
                                "Scan a bench QR to open the session",
                                f"Any bench of this session works, e.g. {d['own']['serial_no']}.")
            box(main, height=16).pack()
            return

        checkout_open, _ = checkout_window_text(session["start_time"], session["end_time"],
                                                self.svc.checkout.clock())
        stepper(main, self.STEPS, 2 if checkout_open else 1)
        status_line(main, f"The session is open. {inside} of {len(members)} student(s) checked in with their "
                          f"bench QR. This list updates itself every {self.REFRESH_MS // 1000} seconds.", "ok")
        bar = box(main)
        bar.pack(fill="x", padx=18, pady=(8, 4))
        ctk.CTkLabel(bar, text="Attendance", font=font(13, bold=True), text_color=TEXT, anchor="w"
                     ).pack(side="left")
        secondary_button(bar, "Refresh now", self.reload, width=130).pack(side="right")
        if not members:
            note(main, "No student has joined this session yet.")
        for m in members:
            self.member_row(main, m)
        self.session_checkout(main, session, d["reports"])
        box(main, height=16).pack()

    def member_row(self, parent, m: dict) -> None:
        inside = m["status"] in ("CHECKED_IN", "REPORTED")
        row = ctk.CTkFrame(parent, fg_color=LGREEN if inside else FIELD, corner_radius=8)
        row.pack(fill="x", padx=18, pady=3)
        ctk.CTkLabel(row, text=m["full_name"], font=font(13, bold=True), text_color=TEXT, width=150,
                     anchor="w").pack(side="left", padx=(12, 4), pady=8)
        ctk.CTkLabel(row, text=f"{m['school_no']}{SEP}{m['bench']}", font=font(12), text_color=MUTED
                     ).pack(side="left")
        if m["status"] == "PENDING_APPROVAL":
            small_button(row, "Accept join request", lambda: self.accept_join(m), outline=True, width=140
                         ).pack(side="right", padx=10)
            badge(row, "Not joined yet", AMBER_TAG, size=11).pack(side="right")
            return
        if m["status"] == "CHECKED_IN":
            sure = self.confirm_remove == m["reservation_id"]
            small_button(row, "Sure? Remove" if sure else "Remove", lambda: self.remove(m), outline=not sure,
                         width=110 if sure else 80).pack(side="right", padx=(4, 10))
        text, colors = {"APPROVED": ("Not scanned yet", GREY_TAG), "CHECKED_IN": ("In the lab", GREEN_TAG),
                        "REPORTED": ("Reported", GREY_TAG), "COMPLETED": ("Completed", GREY_TAG),
                        "REJECTED": ("Rejected", RED_TAG), "CANCELLED": ("Removed", RED_TAG)
                        }.get(m["status"], (m["status"].title(), GREY_TAG))
        badge(row, text, colors, size=11).pack(side="right", padx=10)

    def session_checkout(self, main, s: dict, reports: list[dict]) -> None:
        ctk.CTkLabel(main, text="Combined Check-Out (end of class)", font=font(15, bold=True), text_color=TEXT,
                     anchor="w").pack(fill="x", padx=18, pady=(18, 0))
        ctk.CTkLabel(main, text="Students report on their own QR Check-In page. Students who checked in but did "
                                "not report block the confirmation (remove them if they left without a report).", font=font(12), text_color=MUTED,
                     anchor="w", justify="left", wraplength=620).pack(fill="x", padx=18)
        is_open, text = checkout_window_text(s["start_time"], s["end_time"], self.svc.checkout.clock())
        if not is_open:
            status_line(main, text, "wait")
        rows = [r for r in reports if r["category"] != "DEVICE"]
        table = ctk.CTkFrame(main, fg_color=WHITE, corner_radius=6, border_width=1, border_color=BORDER)
        table.pack(fill="x", padx=18, pady=(10, 0))
        grid = box(table)
        grid.pack(fill="x", padx=12, pady=10)
        if not rows:
            ctk.CTkLabel(grid, text="No reports yet.", font=font(13), text_color=MUTED).grid(row=0, column=0, sticky="w")
        else:
            for c, (h, w) in enumerate([("Student", 150), ("Material", 210), ("Used", 80), ("Broken", 70)]):
                ctk.CTkLabel(grid, text=h, width=w, anchor="w", font=font(12, bold=True), text_color=MUTED
                             ).grid(row=0, column=c, padx=4, pady=(0, 4), sticky="w")
        for n, r in enumerate(rows, start=1):
            broken = r["category"] == "GLASSWARE" and r["damaged_qty"]
            vals = [r["full_name"], r["name"], fmt_qty(r["used_qty"], r["unit"]) if r["used_qty"] is not None else "-",
                    str(r["damaged_qty"]) if r["category"] == "GLASSWARE" else "-"]
            for c, v in enumerate(vals):
                ctk.CTkLabel(grid, text=v, anchor="w", font=font(13, bold=bool(broken and c == 3)),
                             text_color=CORAL if broken and c == 3 else TEXT).grid(row=n, column=c, padx=4, pady=1,
                                                                                   sticky="w")
            if r["status"] == "CHECKED_IN":
                badge(grid, "no report", AMBER_TAG, size=11).grid(row=n, column=4, padx=4, sticky="w")
        btn = primary_button(main, "Confirm Combined Check-Out", self.confirm)
        btn.configure(state="normal" if is_open else "disabled", fg_color=MOSS if is_open else FIELD,
                      text_color_disabled=MUTED)
        btn.pack(fill="x", padx=18, pady=(12, 0))

    def open_session(self, serial: str) -> None:
        sid = self.selected
        self.act(lambda: self.svc.checkin.open_session(sid, self.user, serial),
                 "Session opened. Students can scan their bench QR now.")

    def remove(self, m: dict) -> None:
        """First click asks "Sure?", the second one takes the student out (CANCELLED)."""
        if self.confirm_remove != m["reservation_id"]:
            self.confirm_remove = m["reservation_id"]
            return self.reload()
        self.confirm_remove = None
        self.act(lambda: self.svc.checkin.remove_from_session(m["reservation_id"], self.user),
                 f"{m['full_name']} was removed from the session.", "info")

    def accept_join(self, m: dict) -> None:
        self.act(lambda: self.svc.checkin.approve_join_request(m["reservation_id"], self.user),
                 f"{m['full_name']} joined the session and can scan the bench QR now.")

    def confirm(self) -> None:
        sid = self.selected
        broken = None

        def work():
            nonlocal broken
            broken = sum(int(r["damaged_qty"] or 0) for r in self.db.get_session_reports(sid)
                         if r["category"] == "GLASSWARE" and r["status"] == "REPORTED")
            return self.svc.checkout.confirm_session(sid, self.user)

        def text(alerts):
            t = "Combined Check-Out confirmed. Session and reports are completed, stock is updated."
            if broken:
                t += f" {broken} broken piece(s) were reported to the Lab Admin."
            return t + "".join(f"\n• {a}" for a in alerts or [])
        self.act(work, text)


# =====================================================================
# Lab Admin: Stock Alerts (Observer output)  (menu tab "alerts" of LAB_ADMIN)
# Broken items are shown here too, so no new menu item is needed.
# Plan: the alert panel UI belongs to Member 1, the Observer logic to Member 3. This screen
# is a ready panel for the existing "alerts" tab; if Member 1 builds their own panel, it can
# use the same data (db.get_stock_alerts(), get_broken_items(), Member3Services.alert_log).
# =====================================================================
class StockAlertsScreen(Member3Screen):
    KIND = {"LOW_STOCK": ("Low stock", RED_TAG), "BREAKAGE": ("Breakage limit", AMBER_TAG),
            "OUT_OF_SERVICE": ("Out of service", GREY_TAG)}
    STATUS = {"OPEN": ("New", RED_TAG), "IN_REVIEW": ("Seen · in review", AMBER_TAG),
              "RESOLVED": ("Resolved", GREEN_TAG)}

    def fetch(self) -> dict:
        return {"alerts": self.db.get_stock_alerts(), "broken": get_broken_items(self.db)}

    def render(self, d: dict) -> None:
        left, right = columns(self.body)
        rules = card(left)
        card_title(rules, "Alert rules", "The system checks these automatically.")
        note(rules, "Low stock: a glassware or chemical item has reached its critical stock level.\n\n"
                    "Breakage limit: a glassware item has been broken too many times.\n\n"
                    "Out of service: a device is in maintenance or marked faulty.\n\n"
                    "The list is checked again after every confirmed Check-Out.\n\n"
                    "Click an alert to open that item in Inventory.")
        where = card(left)
        card_title(where, "Broken items")
        note(where, "A piece broken at Check-Out is saved in 3 places:\n\n"
                    "• the breakage count of the item (an alert when it reaches the limit),\n"
                    "• the item's history in Inventory (BROKEN),\n"
                    "• a Fault / damage record (Petitions page).")

        now_card = card(right)
        card_title(now_card, "Needs attention now", f"{len(d['alerts'])} alert(s)", "bell")
        box(now_card, height=6).pack()
        for a in d["alerts"]:
            self.alert_row(now_card, a)
        if not d["alerts"]:
            note(now_card, "No alerts. Every stock level is fine.")
        box(now_card, height=14).pack()

        log = self.svc.alert_log.messages
        if log:
            run = card(right)
            card_title(run, "Sent by the Observer (since the app started)", f"{len(log)} message(s)")
            box(run, height=6).pack()
            for m in reversed(log):
                ctk.CTkLabel(run, text=f"• {m}", font=font(SMALL_SIZE), text_color=TEXT, anchor="w"
                             ).pack(fill="x", padx=18)
            box(run, height=14).pack()

        new = [b for b in d["broken"] if b["status"] == "OPEN"]
        broken = card(right)
        head = card_title(broken, "Broken at Check-Out / faulty items",
                          f"{len(new)} new{SEP}{len(d['broken'])} in total", "alert")
        mark = small_button(head, "  Mark all as seen", lambda: self.mark_all_seen(new), outline=True, width=150)
        mark.configure(image=icon("check", MOSS if new else MUTED, 14), compound="left",
                       state="normal" if new else "disabled")
        mark.pack(side="right")
        box(broken, height=6).pack()
        if not d["broken"]:
            note(broken, "Nothing is broken.")
        for b in d["broken"][:8]:
            self.broken_row(broken, b)
        box(broken, height=14).pack()

    def alert_row(self, parent, a: dict) -> None:
        """One alert. The whole row is clickable: it opens the item in Inventory."""
        r = ctk.CTkFrame(parent, fg_color=FIELD, corner_radius=8, border_width=1, border_color=FIELD,
                         cursor="hand2")
        r.pack(fill="x", padx=18, pady=3)
        text, colors = self.KIND.get(a["alert_type"], (a["alert_type"], GREY_TAG))
        badge(r, text, colors, size=TAG_SIZE).pack(side="left", padx=(10, 8), pady=9)
        ctk.CTkLabel(r, text=a["name"], font=font(TEXT_SIZE, bold=True), text_color=TEXT).pack(side="left")
        ctk.CTkLabel(r, text="Open in Inventory  \u203a", font=font(SMALL_SIZE, bold=True),
                     text_color=MOSS).pack(side="right", padx=(8, 12))
        ctk.CTkLabel(r, text=a["message"], font=font(SMALL_SIZE), text_color=MUTED).pack(side="right", padx=8)

        def open_item(_e=None):
            self.go("inventory", asset={"asset_id": a["asset_id"]})
        for w in (r, *r.winfo_children()):
            w.bind("<Button-1>", open_item, add="+")
            w.bind("<Enter>", lambda _e: r.configure(border_color=MOSS), add="+")
            w.bind("<Leave>", lambda _e: r.configure(border_color=FIELD), add="+")

    def mark_all_seen(self, new: list[dict]) -> None:
        """All NEW records -> IN_REVIEW ("seen"), with the existing update_feedback_status.
        Resolving them stays on the Petitions page (member3_feedback.py)."""
        ids = [b["report_id"] for b in new]

        def work():
            for rid in ids:
                self.db.update_feedback_status(rid, "IN_REVIEW")
            return len(ids)
        self.act(work, lambda n: f"{n} record(s) marked as seen (status: in review).")

    def broken_row(self, parent, b: dict) -> None:
        r = ctk.CTkFrame(parent, fg_color=RED_TAG[0] if b["status"] == "OPEN" else FIELD, corner_radius=8)
        r.pack(fill="x", padx=18, pady=3)
        top = box(r)
        top.pack(fill="x", padx=12, pady=(8, 0))
        ctk.CTkLabel(top, text=b["title"], font=font(TEXT_SIZE, bold=True), text_color=TEXT).pack(side="left")
        text, colors = self.STATUS.get(b["status"], (b["status"].title(), GREY_TAG))
        badge(top, text, colors, size=TAG_SIZE).pack(side="right")
        bottom = box(r)
        bottom.pack(fill="x", padx=12, pady=(0, 8))
        meta = f"By {b['full_name']}{SEP}{local(b['created_at']):%d.%m.%Y %H:%M}"
        if b.get("category") == "GLASSWARE":
            meta += f"{SEP}breakage {b['breakage_count']} / {b['breakage_threshold']}"
        ctk.CTkLabel(bottom, text=meta, font=font(SMALL_SIZE), text_color=MUTED).pack(side="left")
        if b.get("asset_id") and hasattr(self.master, "go"):
            small_button(bottom, "Item history", lambda: self.go("inventory", asset={"asset_id": b["asset_id"]}),
                         outline=True, width=110).pack(side="right")


# Which screen opens for which menu tab and role. Only tabs that already exist in
# ui_screens.MENU_RAIL are used; ui_screens.Member3Page opens them.
SCREENS: dict[tuple[str, str], tuple[str, type]] = {
    ("checkin", "UNDERGRAD"): ("QR Check-In", StudentCheckInScreen),
    ("checkin", "GRAD"): ("QR Check-In", StudentCheckInScreen),
    ("checkout", "INSTRUCTOR"): ("Check-Out", InstructorSessionScreen),
    ("alerts", "LAB_ADMIN"): ("Stock Alerts", StockAlertsScreen),
}

# Step 11: Feedback & Petitions (tabs "feedback" and "petitions") are in member3_feedback.py,
# Reports (tab "reports") in member3_reports.py. Imported here at the end because they use the helpers above.
from member3_feedback import FEEDBACK_SCREENS  # noqa: E402
from member3_reports import REPORT_SCREENS  # noqa: E402

SCREENS.update(FEEDBACK_SCREENS)
SCREENS.update(REPORT_SCREENS)                 # Lab Admin "Reports" tab (member3_reports.py)


if __name__ == "__main__":
    # Test your page alone, signed in like in the app:
    #   python member3_screens.py 220101001 1234
    #   python member3_screens.py elif.kaya@example.edu 1234
    import sys
    from pathlib import Path

    from dotenv import load_dotenv

    from inventory_common import demo
    from models_patterns import ROLE_RULES, AuthService
    load_dotenv(Path(__file__).with_name(".env"))
    if len(sys.argv) < 3:
        raise SystemExit("Usage: python member3_screens.py <school number or e-mail> <password>")
    login, password = sys.argv[1], sys.argv[2]
    auth, user, first_error = AuthService(), None, None
    # students sign in with the school number, staff with the e-mail (same rule as the app)
    for role in [r for r, info in ROLE_RULES.items() if info["is_student"] == ("@" not in login)]:
        try:
            user = auth.sign_in(role, login, password)
            break
        except Exception as exc:                         # other role page -> try the next one
            first_error = first_error or exc
    if user is None:
        raise SystemExit(f"Cannot sign in: {first_error}")
    keys = [k for k in SCREENS if k[1] == user["role"]]
    if not keys:
        raise SystemExit(f"{user['role']} has no Member 3 page.")
    title, screen = SCREENS[keys[0]]
    demo(f"{title} — {user['full_name']}", lambda area: screen(area, user))
