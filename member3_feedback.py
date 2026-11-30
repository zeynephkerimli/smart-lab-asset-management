"""
member3_feedback.py — Feedback & Petitions screens (Member 3, step 11 / FR-10)
==============================================================================
Uses only menu tabs that already exist in ui_screens.MENU_RAIL:

    tab        role                         screen
    feedback   UNDERGRAD, GRAD, INSTRUCTOR  FeedbackScreen   (send a fault report, material request,
                                                              suggestion / complaint or petition +
                                                              "My records" with their status)
    petitions  LAB_ADMIN                    PetitionsScreen  (all records, filter, start review,
                                                              mark resolved)

Same look and the same base class as member3_screens.py. The rules are in
feedback_service.py; every database call uses the existing database.py functions
(submit_feedback, get_feedback, update_feedback_status) and runs in the background.
The database is not changed.

member3_screens.py adds these screens to its SCREENS table, so ui_screens.Member3Page
opens them (import member3_screens, not this file, from other files).

Test alone (signs in like the app):  python member3_feedback.py <school_no or e-mail> <password>
"""
from __future__ import annotations

from typing import Optional

import customtkinter as ctk

from feedback_service import (MAX_DESCRIPTION, MAX_TITLE, NEEDS_ASSET, STATUS_LABELS, STATUS_ORDER, TYPES,
                              FeedbackService, type_label)
from inventory_common import AMBER as AMBER_TAG, GREEN as GREEN_TAG, GREY as GREY_TAG
from inventory_common import badge, box
from member3_screens import (SEP, SMALL_SIZE, TAG_SIZE, TEXT_SIZE, Member3Screen, card, card_title, columns,
                             list_item, local, note, status_line, stepper)
from member3_screens import font
from ui_screens import (AMBER, FIELD, FIELD_HOVER, LGREEN, MOSS, MUTED, PINK, SKY, TEXT, WHITE, PillEntry,
                        icon, pill_menu,
                        primary_button, small_button)

NO_ITEM = "No item"
STATUS_TAGS = {"OPEN": ("#FBE4F2", "#A8327A"),      # pink, same as the "New" tab
                "IN_REVIEW": AMBER_TAG, "RESOLVED": GREEN_TAG}
TYPE_ICONS = {"FAULT_DAMAGE": "broken", "MATERIAL_REQUEST": "bottle",
              "SUGGESTION_COMPLAINT": "chat", "PETITION": "petition"}
# Filter tabs of the Petitions page: colour of the selected tab. Same colours and order as the
# role tags on the sign-in page (SKY, PINK, AMBER); Resolved uses the main green; "All" is grey.
FILTER_COLORS = {
    "Open": SKY,            # blue
    "New": PINK,            # pink
    "In review": AMBER,     # yellow
    "Resolved": "#7FAE6B",       # the app's main green
    "All": "#BDBDBD",       # grey
}
# The first and last tab sit 14 px from the capsule's ends so their square corners stay inside
# the round ends of the capsule (with 4 px they stuck out as small points).
TAB_PAD = {"Open": (14, 0), "All": (4, 14)}
STEPS = ["Sent", "Lab Admin\nreviews it", "Resolved"]
STEP_ACTIVE = {"OPEN": 1, "IN_REVIEW": 2, "RESOLVED": 3}          # index of the current step


def status_tag(status: str, sender_view: bool = False) -> tuple[str, tuple]:
    if sender_view and status == "OPEN":
        return "Sent", GREY_TAG
    return STATUS_LABELS.get(status, status.title()), STATUS_TAGS.get(status, GREY_TAG)


def short(text: str, n: int = 23) -> str:
    """List rows are narrow: long titles end with … (the full title is on the right)."""
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def sent_at(r: dict) -> str:
    return f"{local(r['created_at']):%d.%m.%Y %H:%M}"


def asset_label(a: dict) -> str:
    return f"{a['name']} ({a['serial_no']})"


def text_box(parent, value: str = "", height: int = 120) -> ctk.CTkTextbox:
    t = ctk.CTkTextbox(parent, height=height, corner_radius=12, fg_color=FIELD, border_width=0,
                       text_color=TEXT, font=font(TEXT_SIZE), wrap="word")
    if value:
        t.insert("1.0", value)
    return t


def info_row(parent, key: str, value: str) -> None:
    """Grey row: bold label on the left, bold value on the right (detail panel)."""
    r = ctk.CTkFrame(parent, fg_color=FIELD, corner_radius=17)
    r.pack(fill="x", padx=18, pady=3)
    ctk.CTkLabel(r, text=key, font=font(SMALL_SIZE, bold=True), text_color=MUTED).pack(side="left", padx=14, pady=6)
    ctk.CTkLabel(r, text=value, font=font(TEXT_SIZE, bold=True), text_color=TEXT).pack(side="right", padx=14)


def description_block(parent, r: dict) -> None:
    f = ctk.CTkFrame(parent, fg_color=FIELD, corner_radius=8)
    f.pack(fill="x", padx=18, pady=(10, 4))
    ctk.CTkLabel(f, text=r["description"], font=font(TEXT_SIZE), text_color=TEXT, anchor="w", justify="left",
                 wraplength=600).pack(fill="x", padx=14, pady=12)


class FeedbackBase(Member3Screen):
    def __init__(self, *args, **kwargs):
        self.feedback: Optional[FeedbackService] = None
        super().__init__(*args, **kwargs)

    @property
    def fb(self) -> FeedbackService:
        if self.feedback is None:
            self.feedback = FeedbackService(self.db)
        return self.feedback

    def record_head(self, parent, r: dict, sender_view: bool) -> ctk.CTkFrame:
        head = card_title(parent, r["title"], icon_name=TYPE_ICONS.get(r["type"]))
        text, colors = status_tag(r["status"], sender_view)
        badge(head, text, colors, size=TAG_SIZE).pack(side="right")
        ctk.CTkLabel(parent, text=f"#{r['report_id']}{SEP}{type_label(r['type'])}{SEP}{sent_at(r)}",
                     font=font(SMALL_SIZE, bold=True), text_color=MUTED, anchor="w").pack(fill="x", padx=18,
                                                                                          pady=(2, 0))
        return head


# =====================================================================
# 11a) Students and instructors: send + "My records"
#      (menu tab "feedback" of UNDERGRAD, GRAD, INSTRUCTOR)
# =====================================================================
class FeedbackScreen(FeedbackBase):
    def __init__(self, *args, **kwargs):
        self.type_ = "FAULT_DAMAGE"
        self.selected_record: Optional[int] = None
        super().__init__(*args, **kwargs)

    def fetch(self) -> dict:
        assets = [a for a in self.db.get_assets() if a["category"] in ("DEVICE", "GLASSWARE")]
        return {"rows": self.fb.my_records(self.user), "assets": assets}

    def render(self, d: dict) -> None:
        left, right = columns(self.body)
        self.render_list(left, d["rows"])
        info = card(left)
        card_title(info, "What happens next")
        note(info, "The Lab Admin sees your record on the Petitions page.\n\n"
                   "New  →  In review  →  Resolved\n\n"
                   "Something broke during a lab session? Report it at Check-Out; "
                   "it is sent to the Lab Admin automatically.")

        picked = next((r for r in d["rows"] if r["report_id"] == self.selected_record), None)
        if picked:
            self.render_record(right, picked)
        self.render_form(right, d["assets"])

    def render_list(self, parent, rows: list[dict]) -> None:
        lst = card(parent)
        card_title(lst, "My records", f"{len(rows)} sent" if rows else "Nothing sent yet")
        box(lst, height=6).pack()
        if not rows:
            note(lst, "Your fault reports, requests and petitions will be listed here.")
        for r in rows:
            list_item(lst, short(r["title"]),
                      f"{type_label(r['type'])}{SEP}{local(r['created_at']):%d.%m}",
                      r["report_id"] == self.selected_record,
                      lambda r=r: self.pick(r["report_id"]), status_tag(r["status"], sender_view=True))
        box(lst, height=8).pack()

    def pick(self, report_id: int) -> None:
        self.selected_record = None if report_id == self.selected_record else report_id
        self.message.hide()
        self.reload()

    def render_record(self, parent, r: dict) -> None:
        c = card(parent)
        head = self.record_head(c, r, sender_view=True)
        small_button(head, "Close", lambda: self.pick(r["report_id"]), outline=True, width=70
                     ).pack(side="right", padx=(0, 8))
        stepper(c, STEPS, STEP_ACTIVE.get(r["status"], 0))
        if r.get("asset_name"):
            info_row(c, "Item", r["asset_name"])
        description_block(c, r)
        if r["status"] == "RESOLVED":
            status_line(c, "The Lab Admin resolved this record.", "ok")
        elif r["status"] == "IN_REVIEW":
            status_line(c, "The Lab Admin is reviewing it.", "wait")
        else:
            status_line(c, "Sent. Waiting for the Lab Admin.", "info")
        box(c, height=14).pack()

    # ---- the form
    def render_form(self, parent, assets: list[dict]) -> None:
        f = card(parent)
        card_title(f, "Send feedback or a petition", "The Lab Admin reads every record.", "chat")
        ctk.CTkLabel(f, text="What do you want to send?", font=font(TEXT_SIZE, bold=True), text_color=TEXT,
                     anchor="w").pack(fill="x", padx=18, pady=(14, 4))
        grid = box(f)
        grid.pack(fill="x", padx=12)
        grid.grid_columnconfigure((0, 1), weight=1, uniform="t")
        self.tiles: dict[str, tuple] = {}
        for i, (code, (label, hint)) in enumerate(TYPES.items()):
            self.tiles[code] = self.type_tile(grid, code, label, hint, i)

        self.asset_names = {asset_label(a): a["asset_id"] for a in assets}
        self.asset_title = self.field_label(f, "")
        self.asset_menu = pill_menu(f, [NO_ITEM, *self.asset_names])
        self.asset_menu.pack(fill="x", padx=18)

        self.field_label(f, f"Title (max {MAX_TITLE} characters)")
        self.title_entry = PillEntry(f, "e.g. Vacuum pump makes a loud noise")
        self.title_entry.pack(fill="x", padx=18)
        self.field_label(f, "Description")
        self.desc = text_box(f)
        self.desc.pack(fill="x", padx=18)
        self.counter = ctk.CTkLabel(f, text="", font=font(SMALL_SIZE - 1), text_color=MUTED, anchor="e")
        self.counter.pack(fill="x", padx=20)
        self.desc.bind("<KeyRelease>", lambda _e: self.count(), add="+")
        self.count()
        self.set_type(self.type_)
        primary_button(f, "Send", self.send).pack(fill="x", padx=18, pady=(8, 18))

    def field_label(self, parent, text: str) -> ctk.CTkLabel:
        lbl = ctk.CTkLabel(parent, text=text, font=font(TEXT_SIZE, bold=True), text_color=TEXT, anchor="w")
        lbl.pack(fill="x", padx=18, pady=(12, 4))
        return lbl

    def type_tile(self, grid, code: str, label: str, hint: str, i: int) -> tuple:
        tile = ctk.CTkFrame(grid, fg_color=FIELD, corner_radius=8, border_width=1, border_color=FIELD,
                            cursor="hand2")
        tile.grid(row=i // 2, column=i % 2, sticky="nsew", padx=6, pady=4)
        title = ctk.CTkLabel(tile, text=f"  {label}", image=icon(TYPE_ICONS[code], MUTED, 18), compound="left",
                             font=font(TEXT_SIZE, bold=True), text_color=TEXT, anchor="w")
        title.pack(fill="x", padx=12, pady=(9, 0))
        sub = ctk.CTkLabel(tile, text=hint, font=font(SMALL_SIZE), text_color=MUTED, anchor="w", justify="left",
                           wraplength=270)
        sub.pack(fill="x", padx=12, pady=(0, 9))
        for w in (tile, title, sub):
            w.bind("<Button-1>", lambda _e, c=code: self.set_type(c), add="+")
        return tile, title

    def set_type(self, code: str) -> None:
        self.type_ = code
        for c, (tile, title) in self.tiles.items():
            on = c == code
            tile.configure(fg_color=LGREEN if on else FIELD, border_color=MOSS if on else FIELD)
            title.configure(image=icon(TYPE_ICONS[c], MOSS if on else MUTED, 18))
        need = code in NEEDS_ASSET
        self.asset_title.configure(text="Broken item (required)" if need else "Related item (optional)")

    def count(self) -> None:
        n = len(self.desc.get("1.0", "end-1c").strip())
        self.counter.configure(text=f"{n} / {MAX_DESCRIPTION}", text_color=MUTED if n <= MAX_DESCRIPTION else "#B3261E")

    def send(self) -> None:
        type_, title = self.type_, self.title_entry.get()
        description = self.desc.get("1.0", "end-1c")
        asset_id = self.asset_names.get(self.asset_menu.get())

        def done(row: dict) -> str:
            self.selected_record = row["report_id"]
            return (f"{type_label(type_)} #{row['report_id']} was sent. "
                    "The Lab Admin will see it on the Petitions page.")
        self.act(lambda: self.fb.submit(self.user, type_, title, description, asset_id), done)


# =====================================================================
# 11b) Lab Admin: review every record  (menu tab "petitions" of LAB_ADMIN)
# =====================================================================
class PetitionsScreen(FeedbackBase):
    FILTERS = [("Open", ("OPEN", "IN_REVIEW")), ("New", ("OPEN",)), ("In review", ("IN_REVIEW",)),
               ("Resolved", ("RESOLVED",)), ("All", tuple(STATUS_ORDER))]
    REFRESH_MS = 30000

    def __init__(self, *args, **kwargs):
        self.filter = "Open"
        self.selected_record: Optional[int] = None
        super().__init__(*args, **kwargs)

    def auto_refresh(self, data: dict) -> bool:
        return True                                    # new records come from other PCs

    def fetch(self) -> dict:
        return {"rows": self.fb.records()}

    def render(self, d: dict) -> None:
        counts = self.fb.counts(d["rows"])
        statuses = dict(self.FILTERS)[self.filter]
        rows = [r for r in d["rows"] if r["status"] in statuses]
        if self.selected_record not in {r["report_id"] for r in rows}:
            self.selected_record = rows[0]["report_id"] if rows else None

        bar = box(self.body)
        bar.pack(fill="x", pady=(6, 14))                 # space between the tabs and the panels
        # one grey capsule; the selected tab is a coloured pill inside it
        capsule = ctk.CTkFrame(bar, fg_color=FIELD, corner_radius=24, height=48)
        capsule.pack(side="left")
        for name, st in self.FILTERS:
            self.filter_tab(capsule, name, sum(counts[s] for s in st))
        ctk.CTkLabel(bar, text=f"{counts['OPEN']} new{SEP}{counts['IN_REVIEW']} in review{SEP}"
                               f"{counts['RESOLVED']} resolved",
                     font=font(SMALL_SIZE), text_color=MUTED).pack(side="right")

        left, right = columns(self.body, left_width=320)
        lst = card(left)
        card_title(lst, "Records", f"{len(rows)} shown{SEP}newest first")
        box(lst, height=6).pack()
        if not rows:
            note(lst, "Nothing here. Every record in this list is handled.")
        for r in rows:
            list_item(lst, short(r["title"]),
                      f"{type_label(r['type'])}{SEP}{r['full_name']}",
                      r["report_id"] == self.selected_record,
                      lambda r=r: self.pick(r["report_id"]), status_tag(r["status"]))
        box(lst, height=8).pack()

        picked = next((r for r in rows if r["report_id"] == self.selected_record), None)
        if picked:
            self.render_record(right, picked)
        else:
            empty = card(right)
            card_title(empty, "No record selected", "Choose a record on the left.")
            box(empty, height=14).pack()

    def filter_tab(self, capsule, name: str, count: int) -> None:
        """One tab inside the grey capsule. Selected: a round pill in its colour; others: plain text."""
        on = name == self.filter
        ctk.CTkButton(capsule, text=f"{name} ({count})", height=40, width=150, corner_radius=20,
                      font=font(TEXT_SIZE + 1, bold=True), text_color=TEXT,
                      fg_color=FILTER_COLORS[name] if on else FIELD,
                      hover_color=FILTER_COLORS[name] if on else FIELD_HOVER,
                      command=lambda: self.set_filter(name)).pack(side="left", pady=4, padx=TAB_PAD.get(name, (4, 0)))

    def set_filter(self, name: str) -> None:
        self.filter, self.selected_record = name, None
        self.message.hide()
        self.reload()

    def pick(self, report_id: int) -> None:
        self.selected_record = report_id
        self.message.hide()
        self.reload()

    def render_record(self, parent, r: dict) -> None:
        c = card(parent)
        self.record_head(c, r, sender_view=False)
        stepper(c, STEPS, STEP_ACTIVE.get(r["status"], 0))
        info_row(c, "From", r["full_name"])
        info_row(c, "Type", type_label(r["type"]))
        info_row(c, "Item", r.get("asset_name") or "—")
        info_row(c, "Sent", sent_at(r))
        description_block(c, r)

        if r["status"] != "RESOLVED":                  # (an empty frame would leave a big gap)
            actions = box(c)
            actions.pack(fill="x", padx=18, pady=(10, 0))
        if r["status"] == "OPEN":
            primary_button(actions, "Start review", lambda: self.move(r, "IN_REVIEW")
                           ).pack(side="left", expand=True, fill="x", padx=(0, 6))
        if r["status"] in ("OPEN", "IN_REVIEW"):
            b = primary_button(actions, "Mark as resolved", lambda: self.move(r, "RESOLVED"))
            if r["status"] == "OPEN":
                b.configure(fg_color=WHITE, hover_color=FIELD, text_color=MOSS, border_width=2, border_color=MOSS)
            b.pack(side="left", expand=True, fill="x")
        if r["status"] == "RESOLVED":
            status_line(c, "Resolved. The sender sees this status in their records.", "ok")
        if r["type"] == "FAULT_DAMAGE" and r.get("asset_id") and hasattr(self.master, "go"):
            small_button(c, "Item history", lambda: self.go("inventory", asset={"asset_id": r["asset_id"]}),
                         outline=True, width=110).pack(anchor="e", padx=18, pady=(10, 0))
        box(c, height=16).pack()

    def move(self, r: dict, new: str) -> None:
        text = {"IN_REVIEW": f"#{r['report_id']} is now in review.",
                "RESOLVED": f"#{r['report_id']} is resolved."}[new]
        self.selected_record = r["report_id"]          # keep it open (if it is still in this filter)
        self.act(lambda: self.fb.change_status(self.user, r["report_id"], new), text)


# Which screen opens for which menu tab and role (member3_screens.SCREENS adds these).
FEEDBACK_SCREENS: dict[tuple[str, str], tuple[str, type]] = {
    ("feedback", "UNDERGRAD"): ("Feedback & Petitions", FeedbackScreen),
    ("feedback", "GRAD"): ("Feedback & Petitions", FeedbackScreen),
    ("feedback", "INSTRUCTOR"): ("Feedback", FeedbackScreen),
    ("petitions", "LAB_ADMIN"): ("Petitions", PetitionsScreen),
}


if __name__ == "__main__":
    # Test your page alone, signed in like in the app:
    #   python member3_feedback.py 220101001 1234                    (student: send feedback)
    #   python member3_feedback.py mehmet.ozturk@example.edu 1234    (Lab Admin: petitions)
    import sys
    from pathlib import Path

    from dotenv import load_dotenv

    from inventory_common import demo
    from models_patterns import ROLE_RULES, AuthService
    load_dotenv(Path(__file__).with_name(".env"))
    if len(sys.argv) < 3:
        raise SystemExit("Usage: python member3_feedback.py <school number or e-mail> <password>")
    login, password = sys.argv[1], sys.argv[2]
    auth, user, first_error = AuthService(), None, None
    for role in [r for r, info in ROLE_RULES.items() if info["is_student"] == ("@" not in login)]:
        try:
            user = auth.sign_in(role, login, password)
            break
        except Exception as exc:                         # other role page -> try the next one
            first_error = first_error or exc
    if user is None:
        raise SystemExit(f"Cannot sign in: {first_error}")
    title, screen = next(v for k, v in FEEDBACK_SCREENS.items() if k[1] == user["role"])
    demo(f"{title} — {user['full_name']}", lambda area: screen(area, user))
