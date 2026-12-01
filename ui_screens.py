"""
ui_screens.py — Login screens + Main menu (Member 2)
====================================================
Smart Lab Asset Management System

Screens (design v14-final, Form Hub style, green palette):
    0  Start page        -> choose sign-in type (4 role cards + "Create account")
    1  Sign In           -> one page per role (Undergraduate / Graduate / Instructor / Lab Admin)
    2  Sign Up           -> students only (Undergraduate / Graduate)
    3  Reset Password    -> "Generate one for me" or "I'll choose my own"
    4  Help              -> FAQ + quick links
    5  Main menu (step 4) -> Home page per role (design main-menu/v5), role menu with badges,
                            small pop-ups (restock, confirm).
    6  Step 7 (design main-menu/v5):
         Lab Sessions  -> Undergraduate: choose a bench + send a join request
                          Instructor: create a lab session from an experiment template
         Bookings      -> Graduate: research / thesis booking, template fills the materials
         Approvals     -> Instructor: requests per session, Approve all, attendance list
         Inbox         -> Gmail-style list + reading pane
       Tabs of later steps show a "coming soon" page for now.

Rules from the report:
    * UI only in this file. No SQL here: every database call goes through database.py.
    * AuthService (below) has no GUI code, so test_suite.py can test it with pytest,
      e.g. FR-01 "wrong password is rejected".

Login (database.py v2.3):
    * Students (UNDERGRAD, GRAD)       -> student number + password
    * Staff (INSTRUCTOR, LAB_ADMIN)    -> e-mail + password

Needs:  pip install customtkinter pillow python-dotenv psycopg2-binary
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import threading
import tkinter as tk
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

import customtkinter as ctk
from PIL import Image, ImageDraw

from models_patterns import (MIN_PASSWORD, ROLE_RULES, ROOMS, AppError, AuthService, HomeService,
                             ReservationService, UserService, fmt_qty, generate_password, is_bench,
                             label_lower, parse_period)


# =====================================================================
# 1) DESIGN TOKENS  (colours and fonts from the approved design)
# =====================================================================
MOSS = "#5D8B4B"        # main green (buttons, active items, links)
MOSS_HOVER = "#4E7740"  # darker green for hover
SAGE = "#B4C483"        # light green (Student tag dot)
SAGE2 = "#8FAB64"       # middle green (Instructor tag dot)
WHITE = "#FFFFFF"
BG = "#F4F4F4"          # page background (light gray)
FIELD = "#E9E9E9"       # input fields, feature rows
FIELD_HOVER = "#DEDEDE"
BORDER = "#D9D9D9"
TEXT = "#111111"
MUTED = "#5F5F5F"

# Accent colours (like the coloured tags on SISO Form Hub). Green stays the main colour.
SKY = "#5BB8E8"         # blue   -> Undergraduate, "Student" tag
PINK = "#E055C3"        # pink   -> Graduate, "Research" / "New" tags
AMBER = "#F2B100"       # yellow -> Instructor, "Admin" tag, star
CORAL = "#E5484D"       # red    -> Lab Admin, "Staff" tag, error messages
LGREEN = "#E2EDD5"      # light green (account type picker)
DGREEN = "#2F4A25"      # dark green text on light green
FEATURE_COLORS = [SKY, PINK, AMBER, CORAL]   # icon colours of the 4 feature rows


def tint(color: str, amount: float = 0.16, base: str = FIELD) -> str:
    """Light version of a colour (used behind coloured icons)."""
    c = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(base[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(bb + (cc - bb) * amount):02X}" for cc, bb in zip(c, b))

FONT_FAMILY = "Segoe UI" if sys.platform == "win32" else "Inter"


def font(size: int = 13, bold: bool = False, underline: bool = False,
         family: str = FONT_FAMILY) -> ctk.CTkFont:
    return ctk.CTkFont(family=family, size=size, weight="bold" if bold else "normal",
                       underline=underline)


# =====================================================================
# 2) ROLES  (screen texts for each sign-in type; login rules come from models_patterns.py)
# =====================================================================
ROLES: dict[str, dict] = {
    "UNDERGRAD": {
        **ROLE_RULES["UNDERGRAD"],
        "short": "Undergraduate", "icon": "user_check",
        "accent": SKY, "tags": [("Student", SKY)],
        "card_desc": "Join lab sessions led by your instructor",
        "login_hint": "e.g. 220101001",
        "id_hint": "e.g. 220101001",
        "lead": "Use your student number and password.",
        "hello": "Welcome back!",
        "sub": "Join your instructor's lab session, pick a bench and check in with QR.",
        "features": [("calendar", "Lab Sessions"), ("doc", "Experiment Templates"),
                     ("qr", "QR Check-In"), ("chat", "Feedback & Petitions")],
    },
    "GRAD": {
        **ROLE_RULES["GRAD"],
        "short": "Graduate", "icon": "cap",
        "accent": PINK, "tags": [("Student", SKY), ("Research", PINK)],
        "card_desc": "Book equipment for research and thesis work",
        "login_hint": "e.g. GR2401005",
        "id_hint": "e.g. GR2401005",
        "lead": "Use your student number and password.",
        "hello": "Welcome back, researcher!",
        "sub": "Book benches and devices for your research or thesis work, any time.",
        "features": [("calendar", "Bookings"), ("box", "Inventory"),
                     ("qr", "QR Check-In"), ("chat", "Feedback & Petitions")],
    },
    "INSTRUCTOR": {
        **ROLE_RULES["INSTRUCTOR"],
        "short": "Instructor", "icon": "staff",
        "accent": AMBER, "tags": [("Staff", CORAL)],
        "card_desc": "Run lab sessions and approve requests",
        "login_hint": "e.g. elif.kaya@example.edu",
        "id_hint": "e.g. IN0001",
        "lead": "Use your university e-mail and password.",
        "hello": "Welcome back, instructor!",
        "sub": "Open lab sessions, approve student requests and confirm check-outs.",
        "features": [("calendar", "Lab Sessions"), ("approve", "Approvals"),
                     ("logout", "Check-Out"), ("box", "Inventory")],
        "account_note": "Staff accounts are created by the Lab Admin.",
    },
    "LAB_ADMIN": {
        **ROLE_RULES["LAB_ADMIN"],
        "short": "Lab Admin", "icon": "box",
        "accent": CORAL, "tags": [("Staff", CORAL), ("Admin", AMBER)],
        "card_desc": "Manage inventory, alerts and reports",
        "login_hint": "e.g. mehmet.ozturk@example.edu",
        "id_hint": "e.g. LA0001",
        "lead": "Use your university e-mail and password.",
        "hello": "Lab control center",
        "sub": "Manage the inventory, watch stock and breakage alerts, and handle reports.",
        "features": [("box", "Inventory"), ("bell", "Stock Alerts"),
                     ("chart", "Reports"), ("users", "Users")],
        "account_note": "Admin accounts are set up by the department.",
    },
}
ROLE_ORDER = ["UNDERGRAD", "GRAD", "INSTRUCTOR", "LAB_ADMIN"]

DEPARTMENTS = ["Chemistry", "Chemical Engineering", "Biology", "Physics"]
CLASS_YEARS = ["1st year", "2nd year", "3rd year", "4th year"]
TERMS = ["Fall", "Spring"]          # database.py v2.4 stores users.semester as FALL / SPRING


def term_label(semester) -> str:
    """'FALL' -> 'Fall', 'SPRING' -> 'Spring' (for showing the database value on screen)."""
    return str(semester or "").title()


def ordinal(n: int) -> str:
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n, 'th') }"
# ---- "Remember me": only the login name is saved, never the password ----
REMEMBER_FILE = Path.home() / ".smartlab_remember.json"


def load_remembered(role: str) -> str:
    try:
        return json.loads(REMEMBER_FILE.read_text(encoding="utf-8")).get(role, "")
    except (OSError, ValueError):
        return ""


def save_remembered(role: str, login: Optional[str]) -> None:
    try:
        data = json.loads(REMEMBER_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if login:
        data[role] = login
    else:
        data.pop(role, None)
    try:
        REMEMBER_FILE.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


# =====================================================================
# 4) ICONS  (drawn with Pillow, so no image files are needed)
# =====================================================================
_ICONS: dict = {}



def icon(name: str, color: str = TEXT, size: int = 20) -> ctk.CTkImage:
    key = (name, color, size)
    if key in _ICONS:
        return _ICONS[key]
    img = Image.new("RGBA", (96, 96), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    w = 7

    def L(*pts):
        d.line(list(pts), fill=color, width=w, joint="curve")

    def C(box):
        d.ellipse(box, outline=color, width=w)

    def DOT(box):
        d.ellipse(box, fill=color)

    def A(box, start, end):
        d.arc(box, start, end, fill=color, width=w)

    def R(box, r=10):
        d.rounded_rectangle(box, r, outline=color, width=w)

    def eye():
        A((-12, 27, 108, 147), 220, 320)
        A((-12, -51, 108, 69), 40, 140)
        C((35, 35, 61, 61))

    if name == "flask":
        L((34, 12), (62, 12)); L((42, 12), (42, 40), (18, 82), (78, 82), (54, 40), (54, 12))
        L((28, 64), (68, 64))
    elif name == "signin":
        L((8, 48), (56, 48)); L((40, 32), (56, 48), (40, 64)); L((50, 12), (84, 12), (84, 84), (50, 84))
    elif name == "logout":
        L((40, 48), (88, 48)); L((72, 32), (88, 48), (72, 64)); L((46, 12), (12, 12), (12, 84), (46, 84))
    elif name == "signup":
        C((16, 10, 48, 42)); A((2, 50, 62, 110), 180, 360); L((78, 46), (78, 78)); L((62, 62), (92, 62))
    elif name == "user_check":
        C((16, 10, 48, 42)); A((2, 50, 62, 110), 180, 360); L((58, 64), (68, 74), (90, 52))
    elif name == "key":
        C((8, 32, 40, 64)); L((40, 48), (88, 48)); L((70, 48), (70, 64)); L((82, 48), (82, 62))
    elif name in ("help", "question"):
        C((6, 6, 90, 90)); A((33, 22, 63, 52), 180, 360); A((33, 22, 63, 52), 0, 90)
        L((48, 52), (48, 60)); DOT((43, 66, 53, 76))
    elif name == "cap":
        L((8, 38), (48, 20), (88, 38), (48, 56), (8, 38)); L((24, 46), (24, 66))
        A((24, 50, 72, 80), 0, 180); L((72, 46), (72, 66)); L((84, 40), (84, 62))
    elif name == "staff":
        R((38, 10, 90, 46), 6); C((10, 36, 36, 62)); A((2, 68, 46, 112), 180, 360)
    elif name == "box":
        L((48, 8), (86, 28), (86, 68), (48, 88), (10, 68), (10, 28), (48, 8))
        L((10, 28), (48, 48), (86, 28)); L((48, 48), (48, 88))
    elif name == "plus_circle":
        C((6, 6, 90, 90)); L((48, 26), (48, 70)); L((26, 48), (70, 48))
    elif name == "calendar":
        R((10, 18, 86, 86), 8); L((10, 38), (86, 38)); L((30, 8), (30, 26)); L((66, 8), (66, 26))
        L((34, 62), (44, 72), (64, 52))
    elif name == "asset":                      # table with a header row = asset table
        R((8, 14, 88, 82), 8); L((8, 36), (88, 36)); L((34, 36), (34, 82)); L((34, 58), (88, 58))
    elif name == "doc":
        R((18, 8, 78, 88), 8); L((32, 32), (64, 32)); L((32, 48), (64, 48)); L((32, 64), (52, 64))
    elif name == "qr":
        L((10, 30), (10, 10), (30, 10)); L((66, 10), (86, 10), (86, 30))
        L((86, 66), (86, 86), (66, 86)); L((30, 86), (10, 86), (10, 66)); R((34, 34, 62, 62), 2)
    elif name == "chat":
        R((8, 12, 88, 68), 10); L((24, 68), (24, 86), (44, 68)); L((26, 34), (70, 34)); L((26, 50), (56, 50))
    elif name == "approve":
        C((6, 6, 90, 90)); L((28, 50), (42, 64), (68, 36))
    elif name == "chart":
        L((8, 88), (88, 88)); R((16, 52, 32, 88), 2); R((42, 32, 58, 88), 2); R((68, 12, 84, 88), 2)
    elif name == "users":
        C((14, 12, 42, 40)); A((2, 48, 54, 100), 180, 360); C((54, 12, 82, 40)); A((42, 48, 94, 100), 180, 360)
    elif name == "bell":
        A((20, 12, 76, 68), 180, 360); L((20, 40), (20, 66), (10, 76), (86, 76), (76, 66), (76, 40))
        A((38, 72, 58, 92), 0, 180)
    elif name == "eye":
        eye()
    elif name == "eye_off":
        eye(); L((16, 80), (80, 16))
    elif name == "alert":
        C((6, 6, 90, 90)); L((48, 24), (48, 54)); DOT((43, 64, 53, 74))
    elif name == "check":
        L((16, 50), (38, 72), (82, 26))
    elif name == "chev_left":
        L((60, 16), (30, 48), (60, 80))
    elif name == "chev_up":
        L((16, 62), (48, 30), (80, 62))
    elif name == "chev_down":
        L((16, 34), (48, 66), (80, 34))
    elif name == "grip":
        for x in (34, 62):
            for y in (20, 48, 76):
                DOT((x - 7, y - 7, x + 7, y + 7))
    elif name == "dots_v":
        for y in (18, 48, 78):
            DOT((40, y - 8, 56, y + 8))
    elif name == "dot":
        DOT((6, 6, 90, 90))
    elif name == "home":
        L((8, 46), (48, 12), (88, 46)); L((20, 36), (20, 86), (76, 86), (76, 36))
        L((40, 86), (40, 60), (56, 60), (56, 86))
    elif name == "inbox":
        L((8, 56), (22, 14), (74, 14), (88, 56)); L((8, 56), (8, 86), (88, 86), (88, 56))
        L((8, 56), (30, 56), (36, 68), (60, 68), (66, 56), (88, 56))
    elif name == "search":
        C((8, 8, 66, 66)); L((58, 58), (88, 88))
    elif name == "close":
        L((18, 18), (78, 78)); L((78, 18), (18, 78))
    elif name == "plus":
        L((48, 14), (48, 82)); L((14, 48), (82, 48))
    elif name == "erlen":
        L((34, 10), (62, 10)); L((40, 10), (40, 38), (14, 84), (82, 84), (56, 38), (56, 10))
    elif name == "bottle":
        L((38, 8), (58, 8)); L((40, 8), (40, 24), (26, 38), (26, 88), (70, 88), (70, 38), (56, 24), (56, 8))
        L((26, 56), (70, 56))
    elif name == "device":
        R((8, 12, 88, 64), 8); L((48, 64), (48, 84)); L((26, 86), (70, 86))
        L((24, 30), (44, 30)); L((24, 46), (60, 46))
    elif name == "bench":
        L((4, 36), (92, 36)); L((14, 36), (14, 88)); L((82, 36), (82, 88)); L((4, 62), (92, 62))
        L((34, 36), (34, 14), (62, 14), (62, 36))
    elif name == "petition":
        R((18, 8, 78, 88), 8); L((32, 28), (64, 28)); L((32, 44), (64, 44)); L((32, 66), (42, 74), (62, 56))
    elif name == "checkout":
        L((60, 48), (10, 48)); L((26, 32), (10, 48), (26, 64)); L((48, 12), (84, 12), (84, 84), (48, 84))
    elif name == "clock":
        C((6, 6, 90, 90)); L((48, 24), (48, 50), (66, 62))
    elif name == "pin":
        A((18, 6, 78, 66), 150, 390); L((22, 52), (48, 90), (74, 52)); C((36, 24, 60, 48))
    elif name == "print":
        R((24, 8, 72, 34), 4); R((8, 34, 88, 70), 8); R((24, 56, 72, 90), 4)
    elif name == "trash":
        L((10, 22), (86, 22)); L((36, 22), (36, 10), (60, 10), (60, 22))
        L((20, 22), (26, 88), (70, 88), (76, 22)); L((40, 38), (40, 72)); L((56, 38), (56, 72))
    elif name == "pencil":
        L((14, 82), (20, 60), (66, 14), (82, 30), (36, 76), (14, 82)); L((56, 24), (72, 40))
    elif name in ("star", "star_o"):
        pts = [(48, 8), (59, 34), (88, 37), (66, 56), (73, 85), (48, 70), (23, 85), (30, 56),
               (8, 37), (37, 34)]
        if name == "star":
            d.polygon(pts, fill=color)
        else:                                   # outline star = "not a favourite yet"
            d.line(pts + [pts[0]], fill=color, width=7, joint="curve")

    pil = img.resize((size * 2, size * 2), Image.LANCZOS)     # 2x = sharp on HiDPI screens
    image = ctk.CTkImage(light_image=pil, dark_image=pil, size=(size, size))
    _ICONS[key] = image
    return image


# =====================================================================
# 5) SMALL WIDGETS  (reused on every page)
# =====================================================================
def bind_all(widget, sequence: str, callback) -> None:
    """Bind an event to a widget and all of its children (for clickable cards)."""
    try:
        widget.bind(sequence, callback, add="+")
    except (ValueError, NotImplementedError, TypeError):
        pass
    for child in widget.winfo_children():
        bind_all(child, sequence, callback)


def tag_chip(parent, text: str, color: str, small: bool = False) -> ctk.CTkFrame:
    """White pill with a coloured dot, e.g.  (o) Student"""
    chip = ctk.CTkFrame(parent, fg_color=WHITE, corner_radius=11 if small else 12, border_width=1,
                        border_color=BORDER)
    ctk.CTkLabel(chip, text=f" {text}", image=icon("dot", color, 10 if small else 12), compound="left",
                 font=font(11 if small else 12), text_color=TEXT, height=20 if small else 22
                 ).pack(padx=(6, 8) if small else (8, 10), pady=1)
    return chip


def link(parent, text: str, command: Callable, size: int = 13, image=None,
         underline: bool = True) -> ctk.CTkLabel:
    """Green underlined text that works like a button."""
    lbl = ctk.CTkLabel(parent, text=text, text_color=MOSS, font=font(size, bold=True, underline=underline),
                       image=image, compound="left", cursor="hand2")
    lbl.bind("<Button-1>", lambda _e: command())
    return lbl


class PillEntry(ctk.CTkFrame):
    """Rounded gray input. Turns white with a green border while you type.
    secret=True -> password field with an eye button."""

    def __init__(self, parent, placeholder: str = "", secret: bool = False,
                 on_enter: Optional[Callable] = None):
        super().__init__(parent, fg_color=FIELD, corner_radius=22, height=44,
                         border_width=1, border_color=BORDER)
        self.secret = secret
        self.entry = ctk.CTkEntry(self, placeholder_text=placeholder, fg_color=FIELD, border_width=0,
                                  text_color=TEXT, placeholder_text_color="#8A8A8A", height=36,
                                  font=font(14), show="•" if secret else "")
        self.entry.pack(side="left", fill="x", expand=True, padx=(18, 4 if secret else 18), pady=4)
        self.eye_btn = None
        if secret:
            self.eye_btn = ctk.CTkButton(self, text="", image=icon("eye", MUTED, 18), width=30, height=28,
                                         fg_color="transparent", hover_color=FIELD_HOVER,
                                         corner_radius=14, command=self._toggle)
            self.eye_btn.pack(side="right", padx=(0, 8))
        self.entry.bind("<FocusIn>", lambda _e: self._focus(True), add="+")
        self.entry.bind("<FocusOut>", lambda _e: self._focus(False), add="+")
        if on_enter:
            self.entry.bind("<Return>", lambda _e: on_enter(), add="+")

    def _focus(self, on: bool) -> None:
        color = WHITE if on else FIELD
        self.configure(fg_color=color, border_color=MOSS if on else BORDER)
        self.entry.configure(fg_color=color)

    def _toggle(self) -> None:
        hidden = self.entry.cget("show") == "•"
        self.entry.configure(show="" if hidden else "•")
        self.eye_btn.configure(image=icon("eye_off" if hidden else "eye", MUTED, 18))

    def get(self) -> str:
        return self.entry.get()

    def set(self, text: str) -> None:
        self.entry.delete(0, "end")
        if text:
            self.entry.insert(0, text)


class Segment(ctk.CTkFrame):
    """Two-or-more option switch (e.g. Undergraduate / Graduate). Selected = green."""

    def __init__(self, parent, values: list[str], command: Optional[Callable] = None, big: bool = False):
        # big=True (sign up / reset pages): 54 px tall; normal: 46 px
        super().__init__(parent, fg_color=FIELD, corner_radius=24 if big else 20, height=54 if big else 46)
        self.command = command
        self.value = values[0]
        self.buttons: dict[str, ctk.CTkButton] = {}
        for i, v in enumerate(values):
            b = ctk.CTkButton(self, text=v, height=42 if big else 36, corner_radius=21 if big else 18,
                              font=font(14 if big else 13, bold=True),
                              command=lambda v=v: self.set(v, notify=True))
            # wider gap at the outer ends keeps the buttons inside the rounded corners
            end = 9 if big else 7
            b.pack(side="left", fill="x", expand=True, pady=6 if big else 5,
                   padx=(end if i == 0 else 3, end if i == len(values) - 1 else 3))
            self.buttons[v] = b
        self.set(self.value)

    def set(self, value: str, notify: bool = False) -> None:
        self.value = value
        for v, b in self.buttons.items():
            on = v == value
            b.configure(fg_color=MOSS if on else "transparent", hover_color=MOSS_HOVER if on else FIELD_HOVER,
                        text_color=WHITE if on else TEXT)
        if notify and self.command:
            self.command(value)

    def get(self) -> str:
        return self.value


_open_popup: Optional[ctk.CTkFrame] = None   # the rounded dropdown list that is open now (only one at a time)


def _close_popup(_e=None) -> None:
    global _open_popup
    if _open_popup is not None and _open_popup.winfo_exists():
        _open_popup.destroy()
    _open_popup = None


def _click_outside(e) -> None:
    """Any click outside the open list closes it."""
    pop = _open_popup
    if pop is None or not pop.winfo_exists():
        return
    x, y = e.x_root, e.y_root
    owner = getattr(pop, "owner", None)
    if owner is not None and owner.winfo_exists() and (
            owner.winfo_rootx() <= x < owner.winfo_rootx() + owner.winfo_width()
            and owner.winfo_rooty() <= y < owner.winfo_rooty() + owner.winfo_height()):
        return   # the menu itself handles its own clicks (open / close)
    if not (pop.winfo_rootx() <= x < pop.winfo_rootx() + pop.winfo_width()
            and pop.winfo_rooty() <= y < pop.winfo_rooty() + pop.winfo_height()):
        _close_popup()


class PillMenu(ctk.CTkOptionMenu):
    """Option menu whose list opens as a white card with rounded corners (not the plain system list)."""

    ROW = 38       # height of one option row
    MAX_ROWS = 7   # more options than this -> the list scrolls

    def _open_dropdown_menu(self):
        global _open_popup
        if _open_popup is not None and _open_popup.winfo_exists() and getattr(_open_popup, "owner", None) is self:
            _close_popup()   # clicking the menu again closes it
            return
        _close_popup()
        top = self.winfo_toplevel()
        if not getattr(top, "_pill_binds", False):   # install the close handlers once per window
            top.bind("<Button-1>", _click_outside, add="+")
            top.bind("<Escape>", _close_popup, add="+")
            top.bind("<MouseWheel>", _click_outside, add="+")   # scrolling outside the list closes it
            top.bind("<Configure>", lambda e: e.widget is top and _close_popup(), add="+")
            top._pill_binds = True

        values = self.cget("values") or []
        current = self.get()
        rows = min(len(values), self.MAX_ROWS)
        list_h = rows * self.ROW + 12
        # Windows display scaling (125%, 150%...): CustomTkinter multiplies sizes and place() positions
        # by this number, so screen pixels are divided by it first
        k = self._get_widget_scaling()
        width = self.winfo_width() / k

        pop = ctk.CTkFrame(top, fg_color=WHITE, bg_color=WHITE, corner_radius=18, border_width=1,
                           border_color=BORDER, width=width, height=list_h)
        pop.owner = self
        if len(values) > self.MAX_ROWS:
            body = ctk.CTkScrollableFrame(pop, fg_color=WHITE, corner_radius=0, height=rows * self.ROW)
            body.pack(fill="both", expand=True, padx=6, pady=6)
        else:
            pop.pack_propagate(False)
            body = ctk.CTkFrame(pop, fg_color="transparent")
            body.pack(fill="both", expand=True, padx=6, pady=6)

        def pick(v: str) -> None:
            _close_popup()
            self._dropdown_callback(v)   # same as choosing from the normal list (sets value + runs command)

        for v in values:
            on = v == current
            b = ctk.CTkButton(body, text=v, anchor="w", height=self.ROW - 4, corner_radius=14,
                              fg_color=FIELD if on else "transparent", hover_color=FIELD_HOVER if on else FIELD,
                              text_color=TEXT, font=font(13, bold=on), command=lambda v=v: pick(v))
            b.pack(fill="x", pady=2)
            if on:   # green tick on the right of the chosen option
                tick = ctk.CTkLabel(b, text="", image=icon("check", MOSS, 16), fg_color=FIELD, width=20)
                tick.place(relx=1.0, x=-14, rely=0.5, anchor="e")
                tick.bind("<Button-1>", lambda _e, v=v: pick(v))

        # under the menu; above it if there is no room below (all in screen pixels, then / k)
        x = self.winfo_rootx() - top.winfo_rootx()
        below = self.winfo_rooty() - top.winfo_rooty() + self.winfo_height() + 6 * k
        above = self.winfo_rooty() - top.winfo_rooty() - (list_h + 6) * k
        y = below if below + list_h * k <= top.winfo_height() - 8 * k else above
        pop.place(x=x / k, y=max(8 * k, y) / k)
        pop.lift()
        _open_popup = pop


def pill_menu(parent, values: list[str], command: Optional[Callable] = None) -> ctk.CTkOptionMenu:
    return PillMenu(parent, values=values, command=command, height=44, corner_radius=22,
                    fg_color=FIELD, button_color=FIELD, button_hover_color=FIELD_HOVER,
                    text_color=TEXT, font=font(13), dropdown_font=font(13),
                    dropdown_fg_color=WHITE, dropdown_hover_color=FIELD,
                    dropdown_text_color=TEXT)


class FieldCard(ctk.CTkFrame):
    """White card with a grip icon and a bold label. Put the input inside with .add()."""

    def __init__(self, parent, label: str, label_icon: str = "grip", big: bool = False):
        # big=True (Help questions): larger icon and title
        super().__init__(parent, fg_color=WHITE, corner_radius=6, border_width=1, border_color=BORDER)
        ctk.CTkLabel(self, text="", image=icon(label_icon, MOSS if label_icon != "grip" else TEXT, 22 if big else 14),
                     height=24 if big else 16).pack(anchor="w", padx=12, pady=(12 if big else 10, 0))
        self.title = ctk.CTkLabel(self, text=label, font=font(16 if big else 14, bold=True), text_color=TEXT,
                                  height=26 if big else 22)
        self.title.pack(anchor="w", padx=12, pady=(2, 6))

    def add(self, widget, pady=(0, 12), **pack):
        widget.pack(fill="x", padx=12, pady=pady, **pack)
        return widget


class MessageBox(ctk.CTkFrame):
    """Gray box with a green bar on the left (errors, success notes)."""

    def __init__(self, parent):
        super().__init__(parent, fg_color=FIELD, corner_radius=4)
        self.bar = ctk.CTkFrame(self, width=4, height=10, fg_color=MOSS, corner_radius=0)
        self.bar.pack(side="left", fill="y")
        self.icon_lbl = ctk.CTkLabel(self, text="", width=24)
        self.icon_lbl.pack(side="left", anchor="n", padx=(12, 6), pady=10)
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(side="left", fill="both", expand=True, padx=(0, 12), pady=8)
        self.text = ctk.CTkLabel(self.body, text="", font=font(13), text_color=TEXT,
                                 justify="left", anchor="w", wraplength=560)
        self.text.pack(fill="x", anchor="w")
        self._visible = False

    def show(self, message: str, kind: str = "error", **pack) -> None:
        self.bar.configure(fg_color=SAGE if kind in ("success", "info") else CORAL)
        name = {"success": "check", "info": "key"}.get(kind, "alert")
        color = {"success": MOSS, "info": TEXT}.get(kind, CORAL)
        self.icon_lbl.configure(image=icon(name, color, 20))
        self.text.configure(text=message)
        for child in self.body.winfo_children()[1:]:
            child.destroy()
        if not self._visible:
            self.pack(fill="x", pady=(10, 0), **pack)
            self._visible = True

    def hide(self) -> None:
        if self._visible:
            self.pack_forget()
            self._visible = False


def primary_button(parent, text: str, command: Callable, height: int = 40) -> ctk.CTkButton:
    """Big green button. Sign in / sign up / reset pages use height=52."""
    return ctk.CTkButton(parent, text=text, command=command, height=height, corner_radius=height // 2,
                         fg_color=MOSS, hover_color=MOSS_HOVER, text_color=WHITE,
                         text_color_disabled="#E8EFE4", font=font(15 if height > 44 else 14, bold=True))


# =====================================================================
# 6) PAGE BASE  (crumb + title + left panel + right form panel)
# =====================================================================
class Page(ctk.CTkFrame):
    window_title = "Sign In"
    nav = "signin"          # which rail item is green

    def __init__(self, app: "SmartLabApp", **kwargs):
        super().__init__(app.content, fg_color=BG)
        self.app = app
        self.busy = False
        self.build(**kwargs)

    def build(self, **kwargs) -> None:
        raise NotImplementedError

    # ---- top -----------------------------------------------------------
    def crumb(self, text: str, command: Callable) -> None:
        link(self, f" {text}", command, size=16,
             image=icon("chev_left", MOSS, 18), underline=False).pack(anchor="w", pady=(0, 6))

    def heading(self, title: str, lead: str = "") -> None:
        ctk.CTkLabel(self, text=title, font=font(24, bold=True), text_color=TEXT).pack(anchor="w")
        if lead:
            ctk.CTkLabel(self, text=lead, font=font(15, bold=True), text_color=TEXT).pack(anchor="w", pady=(8, 12))

    # ---- body: left panel + right form ----------------------------------
    def two_columns(self):
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(1, weight=1)
        side = ctk.CTkFrame(body, fg_color=WHITE, corner_radius=18, border_width=1,
                            border_color=BORDER, width=340)
        side.grid(row=0, column=0, sticky="n", padx=(0, 18))
        side_inner = ctk.CTkFrame(side, fg_color="transparent", width=306)
        side_inner.pack(padx=17, pady=(14, 18))
        form = ctk.CTkFrame(body, fg_color=WHITE, corner_radius=4, border_width=1, border_color=BORDER)
        form.grid(row=0, column=1, sticky="new")
        return side_inner, form

    def side_section(self, parent, title: str, subtitle: str = "",
                     tag: Optional[tuple] = None) -> ctk.CTkFrame:
        """Section title with a ^ button that folds the rows below it."""
        head = ctk.CTkFrame(parent, fg_color="transparent")
        head.pack(fill="x", pady=(6, 0))
        ctk.CTkLabel(head, text=title, font=font(15, bold=True), text_color=TEXT).pack(side="left")
        rows = ctk.CTkFrame(parent, fg_color="transparent")
        arrow = ctk.CTkLabel(head, text="", image=icon("chev_up", TEXT, 12), cursor="hand2")
        arrow.pack(side="right", padx=4)

        def toggle(_e=None):
            if rows.winfo_ismapped():
                rows.pack_forget()
                arrow.configure(image=icon("chev_down", TEXT, 12))
            else:
                rows.pack(fill="x", after=head)
                arrow.configure(image=icon("chev_up", TEXT, 12))
        arrow.bind("<Button-1>", toggle)
        rows.pack(fill="x")
        if tag:
            line = ctk.CTkFrame(rows, fg_color="transparent")
            line.pack(anchor="w", pady=(0, 4))
            tag_chip(line, *tag).pack(side="left", padx=(0, 6))
            ctk.CTkLabel(line, text=subtitle, font=font(13), text_color=MUTED).pack(side="left")
        elif subtitle:
            ctk.CTkLabel(rows, text=subtitle, font=font(13), text_color=MUTED).pack(anchor="w", pady=(0, 4))
        return rows

    def side_row(self, parent, icon_name: str, text: str, command: Optional[Callable] = None,
                 is_link: bool = False, color: Optional[str] = None,
                 badge: Optional[tuple] = None, dot: Optional[str] = None) -> None:
        """Gray row in the left panel. color -> icon in a small tinted square,
        badge=("New", PINK) -> tag on the right, dot=SKY -> small dot on the right."""
        row = ctk.CTkFrame(parent, fg_color=FIELD, corner_radius=8, height=48, width=306)
        row.pack(fill="x", pady=4)
        row.pack_propagate(False)
        if color:
            box = ctk.CTkFrame(row, fg_color=tint(color), corner_radius=7, width=30, height=30)
            box.pack(side="left", padx=(10, 10))
            box.pack_propagate(False)
            ctk.CTkLabel(box, text="", image=icon(icon_name, color, 18)).place(relx=0.5, rely=0.5, anchor="center")
        else:
            ctk.CTkLabel(row, text="", image=icon(icon_name, MOSS, 20)).pack(side="left", padx=(14, 10))
        if badge:
            tag_chip(row, *badge, small=True).pack(side="right", padx=6)
        if dot:
            ctk.CTkLabel(row, text="", image=icon("dot", dot, 10)).pack(side="right", padx=12)
        if is_link and command:
            link(row, text, command, size=14).pack(side="left")
        else:
            ctk.CTkLabel(row, text=text, font=font(14, bold=True), text_color=TEXT).pack(side="left")
            if command:
                row.configure(cursor="hand2")
                bind_all(row, "<Button-1>", lambda _e: command())

    def side_note(self, parent, text: str) -> None:
        box = ctk.CTkFrame(parent, fg_color=FIELD, corner_radius=6)
        box.pack(fill="x", pady=4)
        ctk.CTkLabel(box, text=text, font=font(14), text_color=MUTED, wraplength=270,
                     justify="left").pack(anchor="w", padx=14, pady=12)

    def form_header(self, form, title: str, hello: str, sub: str,
                    tag: Optional[tuple] = None) -> ctk.CTkFrame:
        top = ctk.CTkFrame(form, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(14, 12))
        ctk.CTkLabel(top, text=title, font=font(19, bold=True), text_color=TEXT).pack(side="left")
        if tag:
            tag_chip(top, *tag).pack(side="left", padx=10)
        ctk.CTkFrame(form, fg_color=BORDER, height=1, corner_radius=0).pack(fill="x", padx=1)
        ctk.CTkLabel(form, text=hello, font=font(17), text_color=TEXT,
                     anchor="w").pack(fill="x", padx=16, pady=(12, 0))
        ctk.CTkLabel(form, text=sub, font=font(13), text_color=MUTED, anchor="w",
                     justify="left", wraplength=620).pack(fill="x", padx=16, pady=(2, 12))
        ctk.CTkFrame(form, fg_color=BORDER, height=1, corner_radius=0).pack(fill="x", padx=1)
        fields = ctk.CTkFrame(form, fg_color="transparent")
        fields.pack(fill="x", padx=14, pady=(12, 14))
        return fields

    @staticmethod
    def grid_pair(parent) -> ctk.CTkFrame:
        """Row with two equal columns (e.g. Student number | E-mail)."""
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", pady=(0, 10))
        row.grid_columnconfigure((0, 1), weight=1, uniform="pair")
        return row

    @staticmethod
    def enter_chain(*steps) -> None:
        """Enter key moves to the next field; on the last field Enter runs the button.
        A step is a PillEntry, or a function (e.g. submit) for the last step."""
        def go(nxt):
            target = nxt() if callable(nxt) and not isinstance(nxt, PillEntry) else nxt
            if isinstance(target, PillEntry):
                target.entry.focus_set()
            return "break"
        for current, nxt in zip(steps, steps[1:]):
            if isinstance(current, PillEntry):
                current.entry.bind("<Return>", lambda _e, n=nxt: go(n), add="+")

    def set_busy(self, button: ctk.CTkButton, busy: bool, text: str) -> None:
        self.busy = busy
        button.configure(state="disabled" if busy else "normal", text=text)

    def show_error(self, box: MessageBox, exc: Exception) -> None:
        if isinstance(exc, AppError):
            box.show(str(exc))
        else:
            box.show(f"Something went wrong: {exc}")


# =====================================================================
# 7) PAGES
# =====================================================================
class StartPage(Page):
    """0-start: Welcome + 4 role cards + Create account + Need help? chips."""
    window_title = "Welcome"

    def build(self, **_):
        ctk.CTkLabel(self, text="Welcome to SmartLab", font=font(24, bold=True),
                     text_color=TEXT).pack(anchor="w")
        ctk.CTkLabel(self, text="Choose your sign-in type", font=font(20, bold=True),
                     text_color=TEXT).pack(anchor="w", pady=(12, 12))

        self.card_row = ctk.CTkFrame(self, fg_color="transparent")
        self.card_row.pack(fill="x")
        self.cards: list[tuple[str, ctk.CTkFrame]] = []
        for role in ROLE_ORDER:
            info = ROLES[role]
            card = self._card(info["title"], info["card_desc"], info["icon"], info["tags"], info["accent"],
                              lambda r=role: self.app.show("signin", role=r))
            self.cards.append(("staff" if role in ("INSTRUCTOR", "LAB_ADMIN") else "student", card))
        new = self._card("Create account", "Students only", None, [("New", PINK)], None,
                         lambda: self.app.show("signup"))
        self.cards.append(("student", new))
        self._layout_cards("all")

        ctk.CTkLabel(self, text="Need help?", font=font(20, bold=True),
                     text_color=TEXT).pack(anchor="w", pady=(28, 12))
        chips = ctk.CTkFrame(self, fg_color="transparent")
        chips.pack(anchor="w")
        self.chips: dict[str, ctk.CTkButton] = {}
        for key, text, img in (("all", "All", None),
                               ("forgot", "Forgot password", icon("star", AMBER, 16)),
                               ("student", "Students", icon("dot", SKY, 14)),
                               ("staff", "Staff", icon("dot", CORAL, 14))):
            b = ctk.CTkButton(chips, text=text, image=img, compound="left", height=36, corner_radius=18,
                              border_width=1, font=font(14), width=60,
                              command=lambda k=key: self._chip(k))
            b.pack(side="left", padx=(0, 10))
            self.chips[key] = b
        self._chip("all")
        ctk.CTkLabel(self, text="Instructor and Lab Admin accounts are created by the Lab Admin.",
                     font=font(13), text_color=MUTED).pack(anchor="w", pady=(14, 0))

    def _card(self, title, desc, icon_name, tags, accent, command) -> ctk.CTkFrame:
        card = ctk.CTkFrame(self.card_row, fg_color="transparent")
        thumb = ctk.CTkFrame(card, fg_color=WHITE, corner_radius=10, border_width=2,
                             border_color=BORDER, height=184)
        thumb.pack(fill="x")
        thumb.pack_propagate(False)
        if icon_name:
            box = ctk.CTkFrame(thumb, fg_color=FIELD, corner_radius=8, height=100)
            box.pack(fill="x", padx=14, pady=(14, 10))
            box.pack_propagate(False)
            ctk.CTkLabel(box, text="", image=icon(icon_name, accent, 42)).place(relx=0.5, rely=0.5, anchor="center")
            ctk.CTkFrame(thumb, fg_color=FIELD, height=7, width=110, corner_radius=3).pack(
                anchor="w", padx=14, pady=(0, 12))
            chips = ctk.CTkFrame(thumb, fg_color="transparent")
            chips.pack(anchor="w", padx=10)
            for text, color in tags:
                tag_chip(chips, text, color).pack(side="left", padx=(0, 4))
        else:
            inner = ctk.CTkFrame(thumb, fg_color="transparent")
            inner.place(relx=0.5, rely=0.47, anchor="center")
            ctk.CTkLabel(inner, text="", image=icon("plus_circle", TEXT, 52)).pack()
            ctk.CTkLabel(inner, text="New Account", font=font(15), text_color=MUTED).pack(pady=(6, 0))
            for text, color in tags:
                tag_chip(inner, text, color).pack(pady=(6, 0))
        top = ctk.CTkFrame(card, fg_color="transparent")
        top.pack(fill="x", pady=(10, 2))
        ctk.CTkLabel(top, text=title, font=font(18, bold=True), text_color=TEXT).pack(side="left")
        if icon_name:
            ctk.CTkLabel(top, text="", image=icon("dots_v", TEXT, 16)).pack(side="right")
        ctk.CTkLabel(card, text=desc, font=font(14), text_color=MUTED, wraplength=230,
                     justify="left", anchor="w").pack(fill="x")

        def hover(on: bool):
            thumb.configure(border_color=MOSS if on else BORDER)

        def leave(_e):
            x, y = card.winfo_pointerxy()
            inside = (card.winfo_rootx() <= x < card.winfo_rootx() + card.winfo_width()
                      and card.winfo_rooty() <= y < card.winfo_rooty() + card.winfo_height())
            hover(inside)

        card.configure(cursor="hand2")
        bind_all(card, "<Button-1>", lambda _e: command())
        bind_all(card, "<Enter>", lambda _e: hover(True))
        bind_all(card, "<Leave>", lambda e: card.after(20, lambda: leave(e)))
        return card

    def _layout_cards(self, group: str) -> None:
        for _, card in self.cards:
            card.grid_forget()
        col = 0
        for kind, card in self.cards:
            if group == "all" or kind == group:
                card.grid(row=0, column=col, sticky="nwe", padx=(0, 14))
                col += 1
        for c in range(5):
            self.card_row.grid_columnconfigure(c, weight=1, uniform="cards", minsize=150)

    def _chip(self, key: str) -> None:
        if key == "forgot":
            self.app.show("reset", role=self.app.last_role)
            return
        if key != "all" and key == getattr(self, "chip_on", "all"):   # click the chosen chip again -> All
            key = "all"
        self.chip_on = key
        self._layout_cards(key)
        for k, b in self.chips.items():
            on = k == key
            # selected chip: lighter green (#7FAE68)
            b.configure(fg_color="#7FAE68" if on else WHITE, hover_color="#6E9C59" if on else FIELD,
                        text_color=WHITE if on else TEXT, border_color="#7FAE68" if on else BORDER)


class SignInPage(Page):
    """signin-1..4 + error states (wrong password, wrong role, no connection)."""

    def build(self, role: str = "UNDERGRAD", prefill: str = "", **_):
        self.role = role
        info = ROLES[role]
        self.app.last_role = role
        self.crumb("Change sign-in type", lambda: self.app.show("start"))
        self.heading("Sign In", info["lead"])
        side, form = self.two_columns()

        rows = self.side_section(side, "What you can do", info["short"], tag=info["tags"][0])
        for (icon_name, text), color in zip(info["features"], FEATURE_COLORS):
            self.side_row(rows, icon_name, text, color=color)
        if info["is_student"]:
            rows = self.side_section(side, "New here?")
            self.side_row(rows, "signup", "Create an account", lambda: self.app.show("signup"), is_link=True,
                          badge=("New", PINK))
        else:
            rows = self.side_section(side, "Account")
            self.side_note(rows, info["account_note"])

        fields = self.form_header(form, f"{info['title']} — Sign In", info["hello"], info["sub"],
                                  tag=info["tags"][0])
        card = FieldCard(fields, info["login_label"])
        card.pack(fill="x", pady=(0, 10))
        self.login = card.add(PillEntry(card, info["login_hint"]))
        card = FieldCard(fields, "Password")
        card.pack(fill="x")
        self.password = card.add(PillEntry(card, "Your password", secret=True))
        self.enter_chain(self.login, self.password, self.submit)

        row = ctk.CTkFrame(fields, fg_color="transparent")
        row.pack(fill="x", pady=(12, 10))
        self.remember = ctk.CTkCheckBox(row, text="Remember me", font=font(13), text_color=TEXT,
                                        fg_color=MOSS, hover_color=MOSS_HOVER, border_color="#9A9A9A",
                                        corner_radius=4, border_width=2, checkbox_width=18, checkbox_height=18)
        self.remember.pack(side="left")
        link(row, " Forgot password?", lambda: self.app.show("reset", role=role),
             image=icon("star", AMBER, 14)).pack(side="right")

        self.button = primary_button(fields, "Sign In", self.submit, height=52)
        self.button.pack(fill="x")
        self.message = MessageBox(fields)

        saved = load_remembered(role)
        if prefill or saved:
            self.login.set(prefill or saved)
        if saved:
            self.remember.select()
        (self.password if (prefill or saved) else self.login).entry.focus_set()

    def submit(self) -> None:
        if self.busy:
            return
        self.message.hide()
        login, password = self.login.get(), self.password.get()
        self.set_busy(self.button, True, "Signing in…")
        self.app.run_task(lambda: self.app.auth.sign_in(self.role, login, password),
                          self._ok, self._fail, owner=self)

    def _ok(self, user: dict) -> None:
        save_remembered(self.role, self.login.get().strip() if self.remember.get() else None)
        self.app.open_main_menu(user)

    def _fail(self, exc: Exception) -> None:
        self.set_busy(self.button, False, "Sign In")
        self.show_error(self.message, exc)
        if isinstance(exc, AppError) and exc.kind == "wrong":
            self.password.set("")


class SignUpPage(Page):
    """signup + state-signup-success (students only)."""
    window_title = "Sign Up"
    nav = "signup"

    def build(self, **_):
        self.crumb("Back to sign-in types", lambda: self.app.show("start"))
        self.heading("Sign Up", "Fill in your details exactly as on your student card.")
        side, self.form = self.two_columns()
        rows = self.side_section(side, "Who can sign up", "Students only")
        self.side_row(rows, "user_check", "Undergraduate Student", dot=SKY)
        self.side_row(rows, "cap", "Graduate Student", dot=PINK)
        rows = self.side_section(side, "Staff")
        self.side_note(rows, "Instructor and Lab Admin accounts are created by the Lab Admin.")
        self._build_form()

    def _build_form(self) -> None:
        f = self.form_header(self.form, "Student Registration Form", "Hello, new member!",
                             "Create your student account to join lab sessions and reserve equipment.")
        card = FieldCard(f, "Full name")
        card.pack(fill="x", pady=(0, 10))
        self.full_name = card.add(PillEntry(card, "e.g. Ayşe Yılmaz"))

        pair = self.grid_pair(f)
        c1, c2 = FieldCard(pair, "Student number"), FieldCard(pair, "E-mail")
        c1.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        c2.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        self.school_no = c1.add(PillEntry(c1, "e.g. 220101003"))
        self.email = c2.add(PillEntry(c2, "e.g. name.surname@example.edu"))

        pair = self.grid_pair(f)
        c1, c2 = FieldCard(pair, "Department"), FieldCard(pair, "Phone (optional)")
        c1.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        c2.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        self.department = c1.add(pill_menu(c1, DEPARTMENTS))
        self.phone = c2.add(PillEntry(c2, "e.g. 0555 123 4567"))

        card = FieldCard(f, "I am a")
        card.pack(fill="x", pady=(0, 10))
        self.kind = card.add(Segment(card, ["Undergraduate", "Graduate"], command=self._kind_changed, big=True))

        self.year_row = self.grid_pair(f)
        c1, c2 = FieldCard(self.year_row, "Class year"), FieldCard(self.year_row, "Semester")
        c1.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        c2.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        self.class_year = c1.add(pill_menu(c1, CLASS_YEARS, command=lambda _v: self._term_help()))
        self.semester = c2.add(pill_menu(c2, TERMS, command=lambda _v: self._term_help()), pady=(0, 2))
        self.term_help = ctk.CTkLabel(c2, text="", font=font(11), text_color=MUTED, height=16, anchor="w")
        self.term_help.pack(fill="x", padx=16, pady=(0, 8))
        self._term_help()

        self.pw_row = self.grid_pair(f)
        c1, c2 = FieldCard(self.pw_row, "Password"), FieldCard(self.pw_row, "Confirm password")
        c1.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        c2.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        self.password = c1.add(PillEntry(c1, f"At least {MIN_PASSWORD} characters", secret=True))
        self.confirm = c2.add(PillEntry(c2, "Repeat password", secret=True))
        self.enter_chain(self.full_name, self.school_no, self.email, self.phone,
                         self.password, self.confirm, self.submit)

        self.button = primary_button(f, "Create Account", self.submit, height=44)
        self.button.pack(fill="x")
        self.message = MessageBox(f)

    def _kind_changed(self, value: str) -> None:
        if value == "Undergraduate":
            self.year_row.pack(fill="x", pady=(0, 10), before=self.pw_row)
        else:
            self.year_row.pack_forget()

    def _class_year(self) -> int:
        return CLASS_YEARS.index(self.class_year.get()) + 1

    def _term_help(self) -> None:
        """e.g. 'Fall = 5th semester · Spring = 6th semester' for a 3rd-year student."""
        year = self._class_year()
        self.term_help.configure(text=f"Fall = {ordinal(2 * year - 1)} semester · "
                                      f"Spring = {ordinal(2 * year)} semester")

    def submit(self) -> None:
        if self.busy:
            return
        self.message.hide()
        role = "UNDERGRAD" if self.kind.get() == "Undergraduate" else "GRAD"
        data = dict(role=role, full_name=self.full_name.get(), school_no=self.school_no.get(),
                    email=self.email.get(), password=self.password.get(), confirm=self.confirm.get(),
                    department=self.department.get(), phone=self.phone.get(),
                    class_year=self._class_year(),
                    semester=self.semester.get().upper())          # "FALL" / "SPRING" (v2.4)
        self.set_busy(self.button, True, "Creating account…")
        self.app.run_task(lambda: self.app.auth.sign_up(**data), self._ok, self._fail, owner=self)

    def _fail(self, exc: Exception) -> None:
        self.set_busy(self.button, False, "Create Account")
        self.show_error(self.message, exc)

    def _ok(self, user: dict) -> None:
        """state-signup-success: show a summary and a 'Go to Sign In' button."""
        for child in self.form.winfo_children():
            child.destroy()
        f = self.form_header(self.form, "Student Registration Form", "Account created!",
                             "You can sign in now with your student number and password.")
        rows = [("Full name", user["full_name"]), ("Student number", user["school_no"]),
                ("E-mail", user["email"]), ("Account type", ROLES[user["role"]]["title"]),
                ("Department", user["department"])]
        if user.get("class_year"):
            rows.append(("Class / Semester",
                         f"{ordinal(user['class_year'])} year, {term_label(user['semester'])}"))
        for key, value in rows:
            pill = ctk.CTkFrame(f, fg_color=FIELD, corner_radius=17, height=38)
            pill.pack(fill="x", pady=4)
            pill.pack_propagate(False)
            ctk.CTkLabel(pill, text=key, font=font(13), text_color=MUTED).pack(side="left", padx=16)
            ctk.CTkLabel(pill, text=str(value), font=font(13, bold=True), text_color=TEXT).pack(side="right", padx=16)
        primary_button(f, "Go to Sign In", height=52, command=lambda: self.app.show(
            "signin", role=user["role"], prefill=user["school_no"])).pack(fill="x", pady=(12, 0))


class ResetPage(Page):
    """reset-a-generate + reset-b-choose-own."""
    window_title = "Reset Password"
    nav = "reset"
    GENERATE, OWN = "Generate one for me", "I'll choose my own"

    def build(self, role: str = "UNDERGRAD", **_):
        self.role = role
        info = ROLES[role]
        self.crumb("Back to sign in", lambda: self.app.show("signin", role=role))
        self.heading("Reset Password", "Choose how you want to get your new password.")
        side, form = self.two_columns()

        rows = self.side_section(side, "How it works")
        ctk.CTkLabel(rows, text="Choose your account type", font=font(13, bold=True),
                     text_color=TEXT).pack(anchor="w", pady=(0, 4))
        self._build_role_picker(rows, role)
        self.side_row(rows, "user_check", "1. Confirm who you are")
        self.side_row(rows, "key", "2. Pick a new password")
        self.side_row(rows, "signin", "3. Sign in again")
        rows = self.side_section(side, "Remembered it?")
        self.side_row(rows, "signin", "Back to sign in", lambda: self.app.show("signin", role=role), is_link=True)

        f = self.form_header(form, f"{info['title']} — Reset Password", "Forgot your password?",
                             f"Enter your {label_lower(info['id_label'])} and e-mail exactly as registered, "
                             "then get a new password right away.")
        pair = self.grid_pair(f)
        c1, c2 = FieldCard(pair, info["id_label"]), FieldCard(pair, "E-mail")
        c1.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        c2.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        self.id_no = c1.add(PillEntry(c1, info["id_hint"]))
        self.email = c2.add(PillEntry(c2, "Your registered e-mail"))

        card = FieldCard(f, "New password")
        card.pack(fill="x", pady=(0, 10))
        self.mode = card.add(Segment(card, [self.GENERATE, self.OWN], command=self._mode_changed, big=True))

        self.own_row = self.grid_pair(f)
        c1, c2 = FieldCard(self.own_row, "New password"), FieldCard(self.own_row, "Repeat new password")
        c1.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        c2.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        self.new_pw = c1.add(PillEntry(c1, f"At least {MIN_PASSWORD} characters", secret=True))
        self.repeat_pw = c2.add(PillEntry(c2, "Repeat password", secret=True))
        # Enter: number -> e-mail -> (own password: new -> repeat) -> button
        self.enter_chain(self.id_no, self.email,
                         lambda: self.new_pw if self.mode.get() == self.OWN else self.submit())
        self.enter_chain(self.new_pw, self.repeat_pw, self.submit)

        self.button = primary_button(f, "Generate New Password", self.submit, height=44)
        self.button.pack(fill="x")
        self.message = MessageBox(f)
        self._mode_changed(self.GENERATE)

    def _build_role_picker(self, parent, role: str) -> None:
        """Light-green account type picker with its own drop-down list (coloured dots,
        selected row highlighted). The list opens inside the panel, under the picker."""
        info = ROLES[role]
        picker = ctk.CTkFrame(parent, fg_color=LGREEN, corner_radius=20, border_width=2,
                              border_color=SAGE2, height=42)
        picker.pack(fill="x", pady=(0, 8))
        picker.pack_propagate(False)
        ctk.CTkLabel(picker, text="", image=icon("dot", info["accent"], 12)).pack(side="left", padx=(16, 0))
        ctk.CTkLabel(picker, text=info["title"], font=font(13), text_color=DGREEN,
                     anchor="w").pack(side="left", fill="x", expand=True, padx=(10, 0))
        chev = ctk.CTkLabel(picker, text="", image=icon("chev_down", DGREEN, 14))
        chev.pack(side="right", padx=(0, 16))

        # the list (hidden until the picker is clicked)
        drop = ctk.CTkFrame(parent, fg_color=WHITE, corner_radius=12, border_width=1, border_color=BORDER)
        inner = ctk.CTkFrame(drop, fg_color="transparent")
        inner.pack(fill="x", padx=8, pady=8)
        for r in ROLE_ORDER:
            selected = r == role
            row = ctk.CTkFrame(inner, fg_color=LGREEN if selected else WHITE, corner_radius=8, height=36)
            row.pack(fill="x", pady=1)
            row.pack_propagate(False)
            dot = ctk.CTkLabel(row, text="", image=icon("dot", ROLES[r]["accent"], 11))
            dot.pack(side="left", padx=(12, 0))
            lbl = ctk.CTkLabel(row, text=ROLES[r]["title"], font=font(13), text_color=DGREEN, anchor="w")
            lbl.pack(side="left", fill="x", expand=True, padx=(10, 0))

            def choose(_e=None, r=r):
                if r == self.role:
                    toggle()
                else:
                    self.app.show("reset", role=r)

            self._role_choosers = getattr(self, "_role_choosers", {})
            self._role_choosers[r] = choose

            def hover(_e=None, row=row, on=True, selected=selected):
                if not selected:
                    row.configure(fg_color=LGREEN if on else WHITE)

            for w in (row, dot, lbl):
                w.bind("<Button-1>", choose)
                w.bind("<Enter>", lambda e, h=hover: h(on=True))
                w.bind("<Leave>", lambda e, h=hover: h(on=False))
                try:
                    w.configure(cursor="hand2")
                except Exception:
                    pass

        state = {"open": False}

        def toggle(_e=None):
            state["open"] = not state["open"]
            if state["open"]:
                drop.pack(fill="x", pady=(0, 8), after=picker)
                chev.configure(image=icon("chev_up", DGREEN, 14))
            else:
                drop.pack_forget()
                chev.configure(image=icon("chev_down", DGREEN, 14))

        self._toggle_roles = toggle
        for w in [picker, *picker.winfo_children()]:
            w.bind("<Button-1>", toggle)
            try:
                w.configure(cursor="hand2")
            except Exception:
                pass

    def _mode_changed(self, value: str) -> None:
        if value == self.OWN:
            self.own_row.pack(fill="x", pady=(0, 10), before=self.button)
            self.button.configure(text="Save New Password")
        else:
            self.own_row.pack_forget()
            self.button.configure(text="Generate New Password")
        self.message.hide()

    def _button_text(self) -> str:
        return "Save New Password" if self.mode.get() == self.OWN else "Generate New Password"

    def submit(self) -> None:
        if self.busy:
            return
        self.message.hide()
        if self.mode.get() == self.OWN:
            if self.new_pw.get() != self.repeat_pw.get():
                self.message.show("The two passwords are not the same.")
                return
            new_password = self.new_pw.get()
        else:
            new_password = generate_password()
        id_no, email = self.id_no.get(), self.email.get()
        self.set_busy(self.button, True, "Please wait…")
        self.app.run_task(
            lambda: self.app.auth.reset_forgotten_password(self.role, id_no, email, new_password),
            lambda _r: self._ok(new_password), self._fail, owner=self)

    def _fail(self, exc: Exception) -> None:
        self.set_busy(self.button, False, self._button_text())
        self.show_error(self.message, exc)

    def _ok(self, new_password: str) -> None:
        self.set_busy(self.button, False, self._button_text())
        login = self.email.get().strip() if not ROLES[self.role]["is_student"] else self.id_no.get().strip()
        if self.mode.get() == self.GENERATE:
            self.message.show("Your new password is ready. Write it down, then sign in with it.", "info")
            pill = ctk.CTkFrame(self.message.body, fg_color=WHITE, corner_radius=17, height=38)
            pill.pack(fill="x", pady=(6, 2))
            pill.pack_propagate(False)
            ctk.CTkLabel(pill, text=new_password, font=font(15, bold=True, family="Consolas"
                         if sys.platform == "win32" else "DejaVu Sans Mono"),
                         text_color=TEXT).pack(side="left", padx=16)
            copy = link(pill, "Copy", lambda: None, size=13)
            copy.pack(side="right", padx=16)

            def do_copy(_e=None):
                self.clipboard_clear()
                self.clipboard_append(new_password)
                copy.configure(text="Copied!")
            copy.bind("<Button-1>", do_copy)
        else:
            self.message.show("Your password has been changed. You can sign in now.", "success")
        link(self.message.body, "Go to Sign In", lambda: self.app.show(
            "signin", role=self.role, prefill=login)).pack(anchor="w", pady=(4, 0))


class HelpPage(Page):
    """help: quick links + FAQ."""
    window_title = "Help"
    nav = "help"

    FAQ = [
        ("Which sign-in type should I choose?",
         "Undergraduate and Graduate students sign in with their student number. "
         "Instructors and the Lab Admin sign in with their university e-mail."),
        ("I forgot my password.",
         "Open your sign-in page and click “Forgot password?”. Confirm who you are with your "
         "ID number and e-mail, then generate a new password or choose your own."),
        ("Can I create an Instructor or Lab Admin account?",
         "No. Only students can sign up. Staff accounts are created by the Lab Admin."),
        ("“Cannot connect to the database”",
         "Check your internet connection and try again. If it keeps happening, tell the Lab Admin."),
    ]

    def build(self, **_):
        self.crumb("Back to sign-in types", lambda: self.app.show("start"))
        self.heading("Help", "Everything about signing in to SmartLab.")
        side, form = self.two_columns()
        rows = self.side_section(side, "Quick links", "Get started")
        self.side_row(rows, "signin", "Choose sign-in type", lambda: self.app.show("start"))
        self.side_row(rows, "signup", "Create a student account", lambda: self.app.show("signup"))
        self.side_row(rows, "key", "Reset my password", lambda: self.app.show("reset", role=self.app.last_role))

        f = self.form_header(form, "Frequently asked questions", "Need help signing in?",
                             "Short answers to the most common questions.")
        for question, answer in self.FAQ:
            card = FieldCard(f, question, label_icon="question", big=True)
            card.pack(fill="x", pady=(0, 10))
            ctk.CTkLabel(card, text=answer, font=font(14), text_color=MUTED, wraplength=640,
                         justify="left", anchor="w").pack(fill="x", padx=12, pady=(0, 12))


# =====================================================================
# 9) MAIN MENU  (step 4: Home page per role, role menu rail, Inbox)
#    Design: main-menu/v3 (Form Hub layout: New card + recents row + search, chips, card grid)
# =====================================================================
# FR-01: the tabs each role sees in the left menu (icon, label, page key)
MENU_RAIL: dict[str, list[tuple[str, str, str]]] = {
    "UNDERGRAD": [("home", "Home", "home"), ("calendar", "Lab\nSessions", "sessions"),
                  ("doc", "Experiment\nTemplates", "templates"), ("qr", "QR\nCheck-In", "checkin"),
                  ("chat", "Feedback &\nPetitions", "feedback"), ("inbox", "Inbox", "inbox")],
    "GRAD": [("home", "Home", "home"), ("calendar", "Bookings", "bookings"),
             ("box", "Inventory", "inventory"), ("doc", "Experiment\nTemplates", "templates"),
             ("qr", "QR\nCheck-In", "checkin"),
             ("chat", "Feedback &\nPetitions", "feedback"), ("inbox", "Inbox", "inbox")],
    "INSTRUCTOR": [("home", "Home", "home"), ("calendar", "Lab\nSessions", "sessions"),
                   ("box", "Inventory", "inventory"), ("doc", "Experiment\nTemplates", "templates"),
                   ("approve", "Approvals", "approvals"), ("checkout", "Check-Out", "checkout"),
                   ("chat", "Feedback", "feedback"), ("inbox", "Inbox", "inbox")],
    "LAB_ADMIN": [("home", "Home", "home"), ("box", "Inventory", "inventory"),
                  ("asset", "Asset\nManagement", "assets"),
                  ("doc", "Experiment\nTemplates", "templates"),
                  ("bell", "Stock\nAlerts", "alerts"), ("petition", "Petitions", "petitions"),
                  ("chart", "Reports", "reports"), ("users", "Users", "users"), ("inbox", "Inbox", "inbox")],
}
MENU_TABS = {role: [label.replace("\n", " ") for _, label, _ in tabs] for role, tabs in MENU_RAIL.items()}

# Tabs that other steps / members will build. Until then they show a short "coming soon" page.
TAB_INFO: dict[str, tuple[str, str]] = {
    "templates": ("Experiment Templates", "Experiment templates come in step 6 (Member 1). "
                                          "Students can only view them; instructors and the "
                                          "lab admin can add and edit them."),
    "inventory": ("Inventory", "Inventory cards come in step 5 (Member 1)."),
    "assets": ("Asset Management", "The asset table (add, edit, delete) comes in step 5 (Member 1). "
                                   "Only the lab admin sees this tab."),
    "checkin": ("QR Check-In", "QR Check-In and Check-Out come in steps 8–10 (Member 3)."),
    "checkout": ("Check-Out", "The combined Check-Out form comes in step 10 (Member 3)."),
    "feedback": ("Feedback & Petitions", "The petition / complaint form comes in step 11 (Member 2)."),
    "petitions": ("Petitions", "Resolving petitions comes in step 11 (Member 2)."),
    "alerts": ("Stock Alerts", "The alert panel comes with the Observer step (Member 1 + Member 3)."),
    "reports": ("Reports", "Consumption and breakage reports come later (Lab Admin screens)."),
}

RES_STATUS = {"PENDING_APPROVAL": ("Pending approval", AMBER), "APPROVED": ("Approved", MOSS),
              "CHECKED_IN": ("Checked in", SKY), "REPORTED": ("Reported", PINK),
              "COMPLETED": ("Completed", MUTED), "CANCELLED": ("Cancelled", CORAL),
              "REJECTED": ("Rejected", CORAL)}
ASSET_STATUS = {"ACTIVE": ("Active", MOSS), "MAINTENANCE": ("Maintenance", AMBER), "FAULTY": ("Faulty", CORAL)}
# kind -> (chip label, colour, icon)
ASSET_KIND = {"GLASSWARE": ("Glassware", SKY, "erlen"), "CHEMICAL": ("Chemicals", PINK, "bottle"),
              "DEVICE": ("Devices", AMBER, "device"), "BENCH": ("Lab Benches", MOSS, "bench")}

# Card sizes on Home (design main-menu/v5). The page fits in a ~1280x680 window:
# no card is cut off on the right and nothing runs off the bottom.
CARD_SIZES = {"small": (200, 200),      # recents row (v6: every role, all have a lower row now)
              "grid": (206, 214),       # lower grid: one row only
              "tall": (206, 280)}       # recents row when there is no grid (Graduate, Lab Admin)
NEW_CARD_W = {"small": 216, "tall": 224}
GRID_W, GRID_H = CARD_SIZES["grid"]
CARD_GAP = 14
FAV_FILE = Path.home() / ".smartlab_favourites.json"

# ---- small helpers (no GUI, easy to test) ----------------------------
def asset_kind(asset: dict) -> str:
    """GLASSWARE / CHEMICAL / DEVICE, and lab benches (DEVICE assets) -> BENCH."""
    return "BENCH" if is_bench(asset.get("name", "")) else asset.get("category", "DEVICE")


def stock_text(asset: dict) -> str:
    if asset.get("category") == "DEVICE":
        return "Lab bench" if is_bench(asset.get("name", "")) else "1 device"
    unit = "ml" if asset.get("unit") == "ML" else "pcs"
    return f"{fmt_qty(asset.get('current_stock'))} {unit} in stock"


def local(dt):
    """Database times are UTC -> show them in the computer's own time zone (Istanbul)."""
    return dt.astimezone() if dt is not None and dt.tzinfo else dt


def fmt_day(dt, now=None) -> str:
    """'Today', 'Tomorrow', 'Yesterday' or 'Thu 27/11'."""
    if dt is None:
        return ""
    dt = local(dt)
    today = (now or datetime.now().astimezone()).date()
    days = (dt.date() - today).days
    return {0: "Today", 1: "Tomorrow", -1: "Yesterday"}.get(days, dt.strftime("%a %d/%m"))


def fmt_when(start, end=None, now=None) -> str:
    """'Today · 14:00'  or with end: 'Thu 27/11 · 14:00–16:00'"""
    if start is None:
        return ""
    text = f"{fmt_day(start, now)} · {local(start):%H:%M}"
    return text + (f"–{local(end):%H:%M}" if end is not None else "")


def short(text: str, n: int) -> str:
    text = text or ""
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def initials(full_name: str) -> str:
    words = [w for w in (full_name or "").replace(".", " ").split()
             if w.lower() not in ("prof", "dr", "doç", "assoc")]
    return "".join(w[0] for w in words[:2]).upper() or "?"


def first_name(full_name: str) -> str:
    words = [w for w in (full_name or "").split() if w.rstrip(".").lower() not in ("prof", "dr")]
    return words[0] if words else full_name


def load_favourites(user_id: int) -> set[str]:
    try:
        return set(json.loads(FAV_FILE.read_text(encoding="utf-8")).get(str(user_id), []))
    except (OSError, ValueError):
        return set()


def save_favourites(user_id: int, favs: set[str]) -> None:
    try:
        data = json.loads(FAV_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data[str(user_id)] = sorted(favs)
    try:
        FAV_FILE.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


# =====================================================================
# 9b) HOME WIDGETS
# =====================================================================
def small_button(parent, text: str, command: Callable, outline: bool = False,
                 width: int = 60) -> ctk.CTkButton:
    return ctk.CTkButton(parent, text=text, command=command, height=26, width=width, corner_radius=11,
                         fg_color=WHITE if outline else MOSS, hover_color=FIELD if outline else MOSS_HOVER,
                         border_width=1 if outline else 0, border_color=MOSS,
                         text_color=MOSS if outline else WHITE, font=font(11, bold=True))


class HomeCard(ctk.CTkFrame):
    """Form Hub card: white picture (thumb) + bold title + gray subtitle.
    size = 'small' | 'grid' | 'tall' (CARD_SIZES). star=(is_favourite, on_click) puts a
    favourite star in the bottom-right corner. on_click -> the whole picture is clickable.
    Fill self.thumb, then call .finish(tag, buttons)."""

    def __init__(self, parent, title: str, subtitle: str, size: str = "small",
                 star: Optional[tuple[bool, Callable]] = None, on_click: Optional[Callable] = None):
        width, height = CARD_SIZES[size]
        super().__init__(parent, fg_color="transparent", width=width)
        self.w, self.h, self.size, self.star, self.on_click = width, height, size, star, on_click
        self.big = True
        self.fs = 2                                # extra font size inside the picture
        self.chars = width // 9                    # ~22 characters fit in one line
        self.thumb = ctk.CTkFrame(self, fg_color=WHITE, corner_radius=10, border_width=2,
                                  border_color=BORDER, width=width, height=height)
        self.thumb.pack()
        self.thumb.pack_propagate(False)
        self.body = ctk.CTkFrame(self.thumb, fg_color="transparent")
        self.body.pack(fill="x", padx=11, pady=(10, 0))
        top = ctk.CTkFrame(self, fg_color="transparent", width=width, height=22)
        top.pack(pady=(7, 0))
        top.pack_propagate(False)
        ctk.CTkLabel(top, text=short(title, self.chars), font=font(14, bold=True),
                     text_color=TEXT, height=20).pack(side="left")
        ctk.CTkLabel(self, text=short(subtitle, self.chars + 6), font=font(13),
                     text_color=MUTED, height=18, width=width, anchor="w").pack()
        for w in (self, self.thumb):
            w.bind("<Enter>", lambda _e: self.thumb.configure(border_color=MOSS), add="+")
            w.bind("<Leave>", lambda _e: self._leave(), add="+")

    def _leave(self) -> None:
        try:
            x, y = self.winfo_pointerxy()
            inside = (self.winfo_rootx() <= x < self.winfo_rootx() + self.winfo_width()
                      and self.winfo_rooty() <= y < self.winfo_rooty() + self.winfo_height())
            self.thumb.configure(border_color=MOSS if inside else BORDER)
        except Exception:                      # card already destroyed
            pass

    def _paint_star(self, on: bool) -> None:
        self.star_btn.configure(image=icon("star", AMBER, 18) if on else icon("star_o", "#9A9A9A", 18),
                                fg_color="#FFF6D6" if on else WHITE)

    def _star_click(self) -> None:
        on = self.star[1]()                    # the page saves it and returns the new state
        self._paint_star(on)

    # ---- pieces for the white picture ---------------------------------
    def line(self, text: str, size: int = 10, bold: bool = False, color: str = TEXT) -> None:
        size += self.fs
        ctk.CTkLabel(self.body, text=text, font=font(size, bold=bold), text_color=color,
                     height=14 if size <= 10 else (18 if size <= 13 else 24), anchor="w").pack(fill="x")

    def block(self, height: int = 12) -> None:
        ctk.CTkFrame(self.body, fg_color=FIELD, height=height, corner_radius=3).pack(fill="x", pady=(6, 5))

    def materials(self, rows: list[tuple[str, str]], limit: int = 3) -> None:
        f, h = font(10 + self.fs), 19
        if len(rows) == limit + 1:             # "+1 more" would take the same room as the row
            limit += 1
        for name, qty in rows[:limit]:
            r = ctk.CTkFrame(self.body, fg_color="transparent", height=h + 1)
            r.pack(fill="x")
            ctk.CTkLabel(r, text=short(name, self.chars - len(qty) // 2), font=f, text_color=TEXT,
                         height=h).pack(side="left")
            ctk.CTkLabel(r, text=qty, font=f, text_color=TEXT, height=h).pack(side="right")
            ctk.CTkFrame(self.body, fg_color=FIELD, height=1, corner_radius=0).pack(fill="x")
        if len(rows) > limit:
            ctk.CTkLabel(self.body, text=f"+{len(rows) - limit} more", font=f, text_color=MUTED,
                         height=h, anchor="w").pack(fill="x")

    def benches(self, taken: int, total: int) -> None:
        if not total:
            return
        self.line(f"Lab benches · {taken}/{total} taken", 10, color=MUTED)
        strip = ctk.CTkFrame(self.body, fg_color="transparent")
        strip.pack(fill="x", pady=(3, 6))
        gap = 3
        w = max(6, (self.w - 26 - gap * (total - 1)) // total)
        for k in range(total):
            ctk.CTkFrame(strip, fg_color=SKY if k < taken else FIELD, width=w, height=9,
                         corner_radius=2).pack(side="left", padx=(0, gap))

    def finish(self, tag: Optional[tuple] = None, buttons: Optional[list] = None) -> None:
        """tag=('Approved', MOSS) bottom-left;  buttons=[(text, command, outline), ...] above it."""
        if self.on_click:
            self.thumb.configure(cursor="hand2")
            bind_all(self.body, "<Button-1>", lambda _e: self.on_click())
            self.thumb.bind("<Button-1>", lambda _e: self.on_click(), add="+")
        if tag:
            chip = tag_chip(self.thumb, tag[0], tag[1])
            chip.place(x=8, rely=1.0, y=-8, anchor="sw")
            if self.on_click:
                bind_all(chip, "<Button-1>", lambda _e: self.on_click())
        if self.star:
            self.star_btn = ctk.CTkButton(self.thumb, text="", width=30, height=30, corner_radius=15,
                                          border_spacing=0, hover_color="#FFF6D6", command=self._star_click)
            self._paint_star(self.star[0])
            self.star_btn.place(relx=1.0, rely=1.0, x=-7, y=-6, anchor="se")
        if buttons:
            row = ctk.CTkFrame(self.thumb, fg_color="transparent", width=self.w - 22, height=28)
            row.place(x=11, rely=1.0, y=-44, anchor="sw")
            row.pack_propagate(False)
            bw = (self.w - 22 - 6 * (len(buttons) - 1)) // len(buttons)
            for i, (text, command, outline) in enumerate(buttons):
                b = small_button(row, text, command, outline, width=bw)
                b.configure(height=28, font=font(12, bold=True), corner_radius=14)
                b.pack(side="left", padx=(0 if i == 0 else 6, 0))


class FilterBar(ctk.CTkFrame):
    """All · + · ★ My Favourites · (o) Glassware × · ...   One filter at a time (Form Hub style).
    chips: [(key, label, colour or None)]; on_change(key) gets 'all' or a chip key."""

    def __init__(self, parent, chips: list[tuple[str, str, Optional[str]]], on_change: Callable):
        super().__init__(parent, fg_color="transparent")
        self.on_change = on_change
        self.active = "all"
        self.hidden: set[str] = set()
        self.specs = chips
        self.widgets: dict[str, tuple] = {}
        self.all_btn = ctk.CTkButton(self, text="All", height=32, width=58, corner_radius=16,
                                     font=font(13, bold=True), command=lambda: self.select("all"))
        self.all_btn.pack(side="left", padx=(0, 8))
        self.plus = ctk.CTkButton(self, text="", image=icon("plus", TEXT, 14), width=32, height=32,
                                  corner_radius=16, fg_color=WHITE, hover_color=FIELD, border_width=1,
                                  border_color=BORDER)
        self.plus.pack(side="left", padx=(0, 8))
        self.plus.bind("<Button-1>", self._plus_menu)
        for key, label, color in chips:
            chip = ctk.CTkFrame(self, fg_color=WHITE, corner_radius=16, border_width=1,
                                border_color=BORDER, height=32)
            img = icon("star", AMBER, 14) if color is None else icon("dot", color, 11)
            lbl = ctk.CTkLabel(chip, text=f" {label}", image=img, compound="left", font=font(13),
                               text_color=TEXT, height=26, cursor="hand2")
            lbl.pack(side="left", padx=(12, 4 if color else 12), pady=2)
            lbl.bind("<Button-1>", lambda _e, k=key: self.select(k))
            if color is not None:
                x = ctk.CTkLabel(chip, text="", image=icon("close", "#9A9A9A", 10), width=16, cursor="hand2")
                x.pack(side="left", padx=(0, 10))
                x.bind("<Button-1>", lambda _e, k=key: self.hide(k))
            self.widgets[key] = (chip, lbl)
        self._paint()

    def select(self, key: str) -> None:
        self.active = "all" if key == self.active else key
        self._paint()
        self.on_change(self.active)

    def hide(self, key: str) -> None:
        self.hidden.add(key)
        if self.active == key:
            self.active = "all"
            self.on_change("all")
        self._paint()

    def _plus_menu(self, event) -> None:
        m = tk.Menu(self, tearoff=0, font=(FONT_FAMILY, 10))
        hidden = [(k, label) for k, label, _ in self.specs if k in self.hidden]
        if not hidden:
            m.add_command(label="All filters are shown", state="disabled")
        for key, label in hidden:
            m.add_command(label=f"Show “{label}”", command=lambda k=key: self._unhide(k))
        m.tk_popup(event.x_root, event.y_root)

    def _unhide(self, key: str) -> None:
        self.hidden.discard(key)
        self._paint()

    def _paint(self) -> None:
        on = self.active == "all"
        self.all_btn.configure(fg_color=MOSS if on else WHITE, hover_color=MOSS_HOVER if on else FIELD,
                               text_color=WHITE if on else TEXT, border_width=0 if on else 1,
                               border_color=BORDER)
        for key, _, _ in self.specs:
            chip, _lbl = self.widgets[key]
            chip.pack_forget()
        for key, _, _ in self.specs:
            chip, _lbl = self.widgets[key]
            if key not in self.hidden:
                chip.pack(side="left", padx=(0, 8))
                sel = key == self.active
                chip.configure(fg_color=LGREEN if sel else WHITE, border_color=MOSS if sel else BORDER)


class CardGrid(ctk.CTkFrame):
    """Cards in ONE row (v5: the Home page must not run off the bottom of the window).
    The number of cards = how many fit in the width; it changes when the window is resized.
    show(keep) filters them; on_count(shown, total) lets the page update its "See all" link."""

    def __init__(self, parent, make_card: Callable, items: list[dict], gap: int = CARD_GAP,
                 on_count: Optional[Callable[[int, int], None]] = None):
        super().__init__(parent, fg_color="transparent", height=GRID_H + 50)
        self.gap, self.make_card, self.on_count = gap, make_card, on_count
        self.items = items
        self.built: dict[int, ctk.CTkFrame] = {}          # index in items -> card
        self.keep: Callable[[dict], bool] = lambda _i: True
        self.cols = 0
        self.bind("<Configure>", lambda e: self._relayout(e.width))

    def show(self, keep: Callable[[dict], bool]) -> tuple[int, int]:
        """Returns (shown, total matches)."""
        self.keep = keep
        return self._relayout(self.winfo_width(), force=True)

    def _relayout(self, width: int, force: bool = False):
        width = int(width / self._get_widget_scaling())     # Windows display scale (e.g. 125 %)
        cols = max(1, (max(width, GRID_W) + self.gap) // (GRID_W + self.gap))
        if cols == self.cols and not force:
            return None
        self.cols = cols
        matches = [i for i, item in enumerate(self.items) if self.keep(item)]
        for card in self.built.values():
            card.grid_forget()
        for col, i in enumerate(matches[:cols]):
            if i not in self.built:
                self.built[i] = self.make_card(self, self.items[i])
            self.built[i].grid(row=0, column=col, sticky="nw", padx=(0, self.gap))
        counts = (min(cols, len(matches)), len(matches))
        if self.on_count:
            self.on_count(*counts)
        return counts


def fit_row(row: ctk.CTkFrame, cards: list, card_w: int, gap: int = CARD_GAP,
            on_count: Optional[Callable[[int], None]] = None) -> None:
    """Pack only as many cards as fit in the row's width (no card is cut off on the right)."""
    state = {"n": -1}

    def relayout(width: int) -> None:
        width = int(width / row._get_widget_scaling())
        n = max(1, (width + gap) // (card_w + gap))
        if n == state["n"]:
            return
        state["n"] = n
        for c in cards:
            c.pack_forget()
        for c in cards[:n]:
            c.pack(side="left", padx=(0, gap), anchor="n")
        if on_count:
            on_count(min(n, len(cards)))
    row.bind("<Configure>", lambda e: relayout(e.width), add="+")
    relayout(max(row.winfo_width(), 1000))


# =====================================================================
# 9c) MENU PAGES  (Home, Inbox, coming-soon tabs)
# =====================================================================
class MenuPage(Page):
    """Base for pages after sign-in. tab = which item of the left menu is green."""
    tab = "home"
    window_title = "Home"
    nav = ""

    @property
    def user(self) -> dict:
        return self.app.current_user

    def header(self, title: str) -> None:
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", pady=(0, 6))
        ctk.CTkLabel(top, text=title, font=font(24, bold=True), text_color=TEXT).pack(side="left")
        info = ROLES[self.user["role"]]
        for text, color in reversed(info["tags"]):
            tag_chip(top, text, color).pack(side="right", padx=(6, 0))
        ctk.CTkLabel(top, text=info["title"], font=font(13), text_color=MUTED).pack(side="right", padx=(10, 4))
        ctk.CTkLabel(top, text=self.user["full_name"], font=font(13, bold=True),
                     text_color=TEXT).pack(side="right")
        self.notice = MessageBox(self)

    def section(self, parent, title: str, more: Optional[tuple] = None) -> ctk.CTkFrame:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", pady=(2, 6))
        ctk.CTkLabel(row, text=title, font=font(15, bold=True), text_color=TEXT, height=22).pack(side="left")
        if more:
            link(row, more[0], more[1], size=12).pack(side="left", padx=12)
        return row

    def toast(self, message: str, kind: str = "success") -> None:
        self.notice.show(message, kind, after=self.winfo_children()[0])

    def go(self, tab: str, **kwargs) -> None:
        self.app.show_tab(tab, **kwargs)


class HomePage(MenuPage):
    """Home page: New card + recents row (+ one row of session cards for Undergraduate /
    Instructor). Design main-menu/v5: bigger cards, everything fits in the window."""

    def build(self, message: Optional[tuple] = None, **_):
        self.header("Home")
        if message:
            self.toast(*message)
        self.loading = ctk.CTkLabel(self, text="Loading your Home page…", font=font(13), text_color=MUTED)
        self.loading.pack(anchor="w", pady=20)
        self.favs = load_favourites(self.user["user_id"])
        self.app.run_task(lambda: self.app.home_service.home_data(self.user), self._loaded,
                          self._failed, owner=None)        # Home is kept, so it may finish later

    # ---- loading ---------------------------------------------------------
    def _failed(self, exc: Exception) -> None:
        if not self.winfo_exists():
            return
        self.loading.destroy()
        self.notice.show(str(exc), "error")
        link(self, "Try again", lambda: self.app.show_tab("home", refresh=True), size=13).pack(anchor="w", pady=8)

    def _loaded(self, data: dict) -> None:
        if not self.winfo_exists():
            return
        self.loading.destroy()
        self.data = data
        self.app.menu_rail.set_badges(data["badges"])
        role = self.user["role"]
        cfg = self._config(role)
        size = cfg["size"]
        card_w, card_h = CARD_SIZES[size]

        # ---- top row: New card + recents ------------------------------------
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x")
        new_col = ctk.CTkFrame(top, fg_color="transparent")
        new_col.pack(side="left", anchor="n", padx=(0, 20))
        self.section(new_col, "New")
        self._new_card(new_col, cfg["new"], cfg["new_tab"], NEW_CARD_W[size], card_h)

        rec_col = ctk.CTkFrame(top, fg_color="transparent")
        rec_col.pack(side="left", anchor="n", fill="x", expand=True)
        head = self.section(rec_col, cfg["recents_title"])
        more = link(head, "", lambda: self.go(cfg["recents_tab"]), size=13, underline=False)
        total = data["recents_total"]

        def recents_count(shown: int) -> None:
            if total > shown:
                more.configure(text=f"See all ({total}) ›")
                more.pack(side="left", padx=12)
            else:
                more.pack_forget()
        row = ctk.CTkFrame(rec_col, fg_color="transparent")
        row.pack(fill="x", anchor="w")
        if not data["recents"]:
            box = ctk.CTkFrame(row, fg_color=WHITE, corner_radius=10, border_width=2, border_color=BORDER,
                               width=card_w * 2 + CARD_GAP, height=card_h)
            box.pack(side="left", anchor="n")
            box.pack_propagate(False)
            ctk.CTkLabel(box, text=cfg["recents_empty"], font=font(13), text_color=MUTED,
                         wraplength=card_w * 2 - 30).place(relx=0.5, rely=0.5, anchor="center")
            recents_count(0)
        else:
            cards = [cfg["recent_card"](row, item) for item in data["recents"]]
            fit_row(row, cards, card_w, on_count=recents_count)

        # ---- lower row: search + chips + ONE row of cards (Undergraduate / Instructor) ----
        if not cfg.get("grid_card"):
            return
        self.grid_head = ctk.CTkFrame(self, fg_color="transparent")
        self.grid_head.pack(fill="x", pady=(56, 12))
        ctk.CTkLabel(self.grid_head, text=cfg["grid_title"], font=font(15, bold=True), text_color=TEXT,
                     height=22).pack(side="left")
        self.grid_tab = cfg["grid_tab"]          # None -> no "See all" link (no tab for it)
        self.grid_more = link(self.grid_head, "", lambda: self.go(cfg["grid_tab"]), size=13, underline=False)
        search = ctk.CTkFrame(self.grid_head, fg_color=WHITE, corner_radius=18, border_width=1,
                              border_color=BORDER, width=250, height=36)
        search.pack(side="left", padx=(16, 14))
        search.pack_propagate(False)
        ctk.CTkLabel(search, text="", image=icon("search", MUTED, 15)).pack(side="left", padx=(14, 4))
        self.search = ctk.CTkEntry(search, placeholder_text=cfg["search_hint"], border_width=0,
                                   fg_color=WHITE, text_color=TEXT, placeholder_text_color="#8A8A8A",
                                   font=font(13), height=28)
        self.search.pack(side="left", fill="x", expand=True, padx=(0, 14))
        self.search.bind("<KeyRelease>", lambda _e: self._schedule_filter())
        self._after_id = None

        self.chip_key = "all"
        self.filters = FilterBar(self.grid_head, cfg["chips"], self._chip_changed)
        self.filters.pack(side="left")
        self.filter_row = ctk.CTkFrame(self, fg_color="transparent")   # used when the window is narrow
        self.grid_head.bind("<Configure>", lambda e: self._fit_head(e.width), add="+")
        self._head_wrapped = False
        self.after(300, lambda: self.winfo_exists() and self._fit_head(self.grid_head.winfo_width()))

        self.grid_cards = CardGrid(self, cfg["grid_card"], data["grid"], on_count=self._grid_count)
        self.grid_cards.pack(fill="x")
        self.empty = ctk.CTkLabel(self, text=cfg["grid_empty"], font=font(13), text_color=MUTED)
        self.matchers = cfg["match"]
        self._apply_filter()

    def _fit_head(self, width: int) -> None:
        """Search + chips sit next to the title. If the window is too narrow, the chips move
        to their own line instead of being cut off."""
        if width < 300:                 # not laid out yet: look again a bit later
            self.after(150, lambda: self.winfo_exists() and self._fit_head(self.grid_head.winfo_width()))
            return
        heads = [w for w in self.grid_head.winfo_children() if w.winfo_manager() and w is not self.filters]
        need = sum(w.winfo_reqwidth() for w in heads) + self.filters.winfo_reqwidth() + 34
        if not self._head_wrapped and need > width:
            self._head_wrapped = True
            self.filters = self._move_filters(self.filter_row)
            self.filter_row.pack(fill="x", pady=(0, 8), after=self.grid_head)
        elif self._head_wrapped and need <= width:
            self._head_wrapped = False
            self.filter_row.pack_forget()
            self.filters = self._move_filters(self.grid_head)

    def _move_filters(self, parent) -> FilterBar:
        old = self.filters
        bar = FilterBar(parent, old.specs, self._chip_changed)
        bar.hidden, bar.active = set(old.hidden), old.active
        bar._paint()
        bar.pack(side="left")
        if old.winfo_exists():
            old.destroy()
        return bar

    def _grid_count(self, shown: int, total: int) -> None:
        if total > shown and self.grid_tab:
            self.grid_more.configure(text=f"See all ({total}) ›")
            self.grid_more.pack(side="left", padx=(10, 0), after=self.grid_head.winfo_children()[0])
        else:
            self.grid_more.pack_forget()
        if shown:
            self.empty.pack_forget()
        else:
            self.empty.pack(anchor="w", pady=10)

    # ---- search + chips ------------------------------------------------------
    def _schedule_filter(self) -> None:
        if self._after_id:
            self.after_cancel(self._after_id)
        self._after_id = self.after(250, self._apply_filter)

    def _chip_changed(self, key: str) -> None:
        self.chip_key = key
        self._apply_filter()

    def _apply_filter(self) -> None:
        self._after_id = None
        words = self.search.get().lower().split()
        match = self.matchers

        def keep(item: dict) -> bool:
            text = match["text"](item).lower()
            if any(w not in text for w in words):
                return False
            if self.chip_key == "all":
                return True
            if self.chip_key == "fav":
                return match["fav_key"](item) in self.favs
            return match[self.chip_key](item)

        self.grid_cards.show(keep)

    def _star(self, key: str) -> tuple[bool, Callable]:
        """(is favourite now, click handler) for the star in a card's bottom-right corner."""
        def toggle() -> bool:
            self.favs.symmetric_difference_update({key})
            save_favourites(self.user["user_id"], self.favs)
            if self.chip_key == "fav":             # "My Favourites" filter is on: refresh the grid
                self.after(10, self._apply_filter)
            return key in self.favs
        return key in self.favs, toggle

    # ---- the New card -----------------------------------------------------
    def _new_card(self, parent, text: str, tab: str, width: int, height: int) -> None:
        card = ctk.CTkFrame(parent, fg_color=WHITE, corner_radius=10, border_width=2, border_color=BORDER,
                            width=width, height=height, cursor="hand2")
        card.pack(anchor="w")
        card.pack_propagate(False)
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.place(relx=0.5, rely=0.46, anchor="center")
        ctk.CTkLabel(inner, text="", image=icon("plus_circle", TEXT, 44)).pack()
        ctk.CTkLabel(inner, text=text, font=font(14), text_color=MUTED).pack(pady=(8, 0))
        tag_chip(inner, "New", PINK).pack(pady=(6, 0))
        bind_all(card, "<Button-1>", lambda _e: self.go(tab))
        bind_all(card, "<Enter>", lambda _e: card.configure(border_color=MOSS))
        bind_all(card, "<Leave>", lambda _e: card.configure(border_color=BORDER))

    # ---- per-role settings ---------------------------------------------------
    def _config(self, role: str) -> dict:
        if role == "UNDERGRAD":
            week_end = datetime.now().astimezone().date() + timedelta(days=7 - datetime.now().weekday())
            return dict(
                size="small", new="Join a Lab Session", new_tab="sessions", recents_title="My reservations",
                recents_tab="sessions", recents_empty="No reservations yet. Join a lab session below.",
                recent_card=self._reservation_card,
                grid_title="Lab sessions you can join", grid_tab="sessions", search_hint="Search lab sessions",
                grid_card=self._session_card, grid_empty="No lab sessions match. Try another filter.",
                chips=[("fav", "My Favourites", None), ("week", "This week", SKY),
                       ("free", "Benches free", MOSS), ("joined", "Joined", PINK)],
                match={"text": lambda s: f"{s['experiment']} {s['instructor']} {s.get('room') or ''}",
                       "fav_key": lambda s: f"template:{s['template_id']}",
                       "week": lambda s: local(s["start_time"]).date() < week_end,
                       "free": lambda s: s["can_join"],
                       "joined": lambda s: s["my_status"] is not None})
        if role == "GRAD":
            # v6: short booking cards + one row of devices and lab benches (draft "Graduate Home", B)
            return dict(
                size="small", new="New Booking", new_tab="bookings", recents_title="My bookings",
                recents_tab="bookings", recents_empty="No bookings yet. Press New Booking to book a bench.",
                recent_card=self._reservation_card,
                grid_title="Book a device or bench", grid_tab="inventory", search_hint="Search device or bench",
                grid_card=self._device_card, grid_empty="No devices or benches match. Try another filter.",
                chips=[("fav", "My Favourites", None), ("free", "Free now", MOSS),
                       ("bench", "Lab benches", SKY), ("dev", "Devices", AMBER)],
                match={"text": lambda a: f"{a['name']} {a.get('brand') or ''} {a.get('serial_no') or ''}",
                       "fav_key": lambda a: f"asset:{a['asset_id']}",
                       "free": lambda a: a["free_now"],
                       "bench": lambda a: a["bench"], "dev": lambda a: not a["bench"]})
        if role == "INSTRUCTOR":
            now = datetime.now().astimezone()
            return dict(
                size="small", new="Create Lab Session", new_tab="sessions",
                recents_title="Waiting for your approval",
                recents_tab="approvals", recents_empty="No requests are waiting for you.",
                recent_card=self._approval_card,
                grid_title="My lab sessions", grid_tab="sessions", search_hint="Search experiment or room",
                grid_card=self._my_session_card, grid_empty="No lab sessions match. Try another filter.",
                chips=[("fav", "My Favourites", None), ("upcoming", "Upcoming", SKY),
                       ("progress", "In progress", PINK), ("checkout", "Needs Check-Out", CORAL)],
                match={"text": lambda s: f"{s['experiment']} {s.get('room') or ''} {s.get('target_group') or ''}",
                       "fav_key": lambda s: f"template:{s['template_id']}",
                       "upcoming": lambda s: s["status"] == "APPROVED",
                       "progress": lambda s: s["status"] == "CHECKED_IN",
                       "checkout": lambda s: s["status"] == "CHECKED_IN" and (
                           s["reported"] > 0 or s["end_time"] <= now)})
        # LAB_ADMIN — v6: short alert cards + this week's lab sessions (draft "Lab Admin Home", B)
        today = datetime.now().astimezone().date()
        return dict(
            size="small", new="Add New Asset", new_tab="assets", recents_title="Stock & breakage alerts",
            recents_tab="alerts", recents_empty="No alerts. Every stock level is fine.",
            recent_card=self._alert_card,
            grid_title="Lab sessions this week", grid_tab=None, search_hint="Search experiment or instructor",
            grid_card=self._week_session_card, grid_empty="No lab sessions this week.",
            chips=[("fav", "My Favourites", None), ("today", "Today", SKY),
                   ("progress", "In progress", PINK), ("full", "Full", CORAL)],
            match={"text": lambda s: f"{s['experiment']} {s['instructor']} {s.get('room') or ''}",
                   "fav_key": lambda s: f"template:{s['template_id']}",
                   "today": lambda s: local(s["start_time"]).date() == today,
                   "progress": lambda s: s["status"] == "CHECKED_IN",
                   "full": lambda s: s["total_benches"] > 0 and s["free_benches"] == 0})

    # ---- recents cards --------------------------------------------------------
    def _reservation_card(self, parent, r: dict) -> HomeCard:
        tall = False            # v6: short cards for every role (Graduate Home has a lower row now)
        when = fmt_when(r["start_time"], r["end_time"] if tall else None)
        sub = when + (f" · {r['bench'].replace('Lab ', '')}" if r["bench"] and not tall else "")
        card = HomeCard(parent, r["template"], sub, size="tall" if tall else "small")
        card.line(short(r["template"], card.chars), 10, bold=True)
        if r["session_id"]:
            what = r["bench"] or "Lab session"
        else:
            what = r["purpose"].title() + (" work" if not r["bench"] else "")
            what += f" · {r['bench'].replace('Lab ', '')}" if r["bench"] else ""
        card.line(short(f"{what} · {local(r['start_time']):%H:%M}", card.chars + 4), 10, color=MUTED)
        card.block()
        buttons = None
        if r["status"] == "APPROVED":
            buttons = [("Check in", lambda: self.go("checkin", reservation=r), False)]
        elif r["status"] == "CHECKED_IN":
            buttons = [("Check out", lambda: self.go("checkin", reservation=r), False)]
        if tall:
            limit = 4 if buttons else 6
        else:
            limit = 2 if buttons else 3
        card.materials(r["materials"], limit)
        card.finish(RES_STATUS.get(r["status"], (r["status"], MUTED)), buttons)
        return card

    def _approval_card(self, parent, p: dict) -> HomeCard:
        bench = (p.get("bench_devices") or "").split(",")[0].replace("Lab ", "")
        card = HomeCard(parent, p["student"], f"{fmt_day(p['start_time'])} · {bench}".strip(" ·"),
                        on_click=lambda: self.go("approvals", session_id=p["session_id"]))
        who = ctk.CTkFrame(card.body, fg_color="transparent")
        who.pack(fill="x")
        av = ctk.CTkFrame(who, fg_color=tint(SKY, 0.3, WHITE), corner_radius=14, width=28, height=28)
        av.pack(side="left")
        av.pack_propagate(False)
        ctk.CTkLabel(av, text=initials(p["student"]), font=font(10, bold=True), text_color="#1F6E96").place(
            relx=0.5, rely=0.5, anchor="center")
        names = ctk.CTkFrame(who, fg_color="transparent")
        names.pack(side="left", padx=6)
        ctk.CTkLabel(names, text=short(p["student"], 17), font=font(12, bold=True), text_color=TEXT,
                     height=16).pack(anchor="w")
        ctk.CTkLabel(names, text=p["school_no"], font=font(11), text_color=MUTED, height=14).pack(anchor="w")
        card.line(short(f"{p['template']} · {bench}", card.chars + 2), 9, color=MUTED)
        card.materials(p.get("materials", []), 2)
        card.finish(("Pending approval", AMBER),
                    [("Reject", lambda: self._decide(p, False), True),
                     ("Approve", lambda: self._decide(p, True), False)])
        return card

    def _alert_card(self, parent, al: dict) -> HomeCard:
        a = al["asset"]
        kind = al["alert_type"]
        unit = "ml" if a.get("unit") == "ML" else "pcs"
        if kind == "LOW_STOCK":
            color, label, big = CORAL, "Restock", f"{fmt_qty(a.get('current_stock'))} {unit}"
            small, pct = f"critical: {fmt_qty(a.get('critical_threshold'))} {unit}", \
                float(a.get("current_stock") or 0) / max(float(a.get("critical_threshold") or 1) * 2, 1)
            sub, button, why = f"{big} left", ("Restock", lambda: self._restock(a), False), "Low stock"
        elif kind == "BREAKAGE":
            color, label, big = AMBER, "Breakage", f"{a.get('breakage_count', 0)} broken"
            small = f"limit: {a.get('breakage_threshold', 0)} broken"
            pct = (a.get("breakage_count") or 0) / max(a.get("breakage_threshold") or 1, 1)
            sub, why = big, "Breakage limit"
            button = ("Open in Asset Mgmt", lambda: self.go("assets", asset=a), True)
        else:
            color, label = (AMBER, "Maintenance") if a.get("status") == "MAINTENANCE" else (CORAL, "Faulty")
            big, small, pct = label, "Out of service", 1.0
            sub, why = "Cannot be reserved", f"Status: {a.get('status', '')}"
            button = ("Set active", lambda: self._set_active(a), True)
        card = HomeCard(parent, al["name"], sub, size="small")      # v6: short (lower row below)
        ctk.CTkFrame(card.thumb, fg_color=color, height=5, width=card.w - 12, corner_radius=2).place(x=6, y=3)
        card.line(a.get("serial_no", ""), 9, color=MUTED)
        card.line(why, 9, color=MUTED)
        card.line(big, 18, bold=True)
        card.line(small, 9, color=MUTED)
        meter = ctk.CTkFrame(card.body, fg_color=FIELD, height=7, corner_radius=3, width=card.w - 26)
        meter.pack(anchor="w", pady=(6, 0))
        meter.pack_propagate(False)
        fill = max(4, int((card.w - 26) * min(pct, 1.0)))
        ctk.CTkFrame(meter, fg_color=color, height=7, width=fill, corner_radius=3).pack(side="left")
        card.finish((label, color), [button])
        return card

    # ---- grid cards ---------------------------------------------------------------
    def _session_card(self, parent, s: dict) -> HomeCard:
        """v5: a click on the card (or Join) opens the Lab Sessions tab with this session selected."""
        fav = f"template:{s['template_id']}"
        open_it = lambda: self.go("sessions", session=s)           # noqa: E731
        card = HomeCard(parent, s["experiment"], fmt_when(s["start_time"], s["end_time"]),
                        size="grid", star=self._star(fav), on_click=open_it)
        card.line(short(s["experiment"], card.chars), 10, bold=True)
        card.line(short(s["instructor"], card.chars + 4), 10, color=MUTED)
        taken = s["total_benches"] - s["free_benches"]
        card.benches(taken, s["total_benches"])
        card.materials(s.get("materials", []), 2 if s["can_join"] else 3)
        if s["my_status"]:
            label, color = RES_STATUS[s["my_status"]]
            tag = (f"You: {'Pending' if s['my_status'] == 'PENDING_APPROVAL' else label}", color)
        elif s["free_benches"] == 0:
            tag = ("Full", CORAL)
        else:
            n = s["free_benches"]
            tag = (f"{n} bench{'es' if n != 1 else ''} free", MOSS)
        buttons = [("Join", open_it, False)] if s["can_join"] else None
        card.finish(tag, buttons)
        return card

    def _my_session_card(self, parent, s: dict) -> HomeCard:
        fav = f"template:{s['template_id']}"
        card = HomeCard(parent, s["experiment"], fmt_when(s["start_time"], s["end_time"]),
                        size="grid", star=self._star(fav),
                        on_click=lambda: self.go("approvals", session_id=s["session_id"]))
        card.line(short(s["experiment"], card.chars), 10, bold=True)
        card.line(short(s.get("room") or fmt_when(s["start_time"], s["end_time"]), card.chars + 4), 10,
                  color=MUTED)
        card.benches(min(s["registered_students"], s["total_benches"]), s["total_benches"])
        buttons = None
        if s["status"] == "CHECKED_IN":
            tag = (f"Reports {s['reported']}/{s['registered_students']}", PINK)
            buttons = [("Check-Out", lambda: self.go("checkout", session=s), False)]
        elif s["status"] == "APPROVED":
            tag = (f"{s['pending']} pending", AMBER) if s["pending"] else ("Approved", MOSS)
            if local(s["start_time"]).date() <= datetime.now().astimezone().date():
                buttons = [("Open session", lambda: self.go("checkout", session=s), False)]
        else:
            tag = RES_STATUS.get(s["status"], (s["status"], MUTED))
        card.materials(s.get("materials", []), 2 if buttons else 3)
        card.finish(tag, buttons)
        return card

    def _device_card(self, parent, a: dict) -> HomeCard:
        """Graduate: a device or lab bench with its free times. Book -> New Booking with it."""
        book = lambda: self.go("bookings", asset={**a, **self._free_slot(a)})       # noqa: E731
        day = "tomorrow" if a["tomorrow"] else "today"
        kind = "Lab bench" if a["bench"] else "Device"
        card = HomeCard(parent, a["name"], f"{kind} · {day}", size="grid",
                        star=self._star(f"asset:{a['asset_id']}"), on_click=book if a["free_now"] else None)
        card.line(short(a["name"], card.chars), 10, bold=True)
        brand = f" · {a['brand']}" if a.get("brand") and not a["bench"] else ""
        card.line(short(kind + brand, card.chars + 4), 10, color=MUTED)
        status = a.get("status", "ACTIVE")
        if status != "ACTIVE":
            tag, lines, bar = ASSET_STATUS.get(status, (status, MUTED)), ["Cannot be booked"], AMBER
        elif a["free_now"]:
            tag = ("Free tomorrow" if a["tomorrow"] else "Free now", MOSS)
            bar = MOSS
            if a["free_all_day"]:
                lines = [f"Free all day{' tomorrow' if a['tomorrow'] else ''}"]
            elif a["until"]:
                lines = [f"Free until {local(a['until']):%H:%M}"]
            else:
                lines = [f"Free for the next {HomeService.LOOK_AHEAD} hours"]
        else:
            tag, bar = ("Booked now", CORAL), None
            lines = [f"Free from {local(a['from']):%H:%M}" if a["from"]
                     else f"Busy for the next {HomeService.LOOK_AHEAD} hours"]
        if a["my_next"]:
            lines.append(f"Next: you · {fmt_when(a['my_next'])}")
        meter = ctk.CTkFrame(card.body, fg_color=FIELD, height=7, corner_radius=3, width=card.w - 26)
        meter.pack(anchor="w", pady=(6, 6))
        meter.pack_propagate(False)
        if bar:
            ctk.CTkFrame(meter, fg_color=bar, height=7, width=card.w - 26, corner_radius=3).pack(side="left")
        for line in lines:
            card.line(short(line, card.chars + 4), 10)
        card.finish(tag, [("Book", book, False)] if a["free_now"] else None)
        return card

    @staticmethod
    def _free_slot(a: dict) -> dict:
        """Booking time for a device / bench card: the next free 2 whole hours (shorter if it is
        only free until a booking starts). Empty dict -> the booking form's usual time."""
        now = datetime.now().astimezone()
        if a["tomorrow"]:
            start = (now + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
        else:
            # devices and benches are booked by the hour: the next full hour
            start = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        end = start + timedelta(hours=2)
        if a.get("until"):
            end = min(end, a["until"])
        if end - start < timedelta(hours=1):
            return {}
        return {"start": start, "end": end}

    def _week_session_card(self, parent, s: dict) -> HomeCard:
        """Lab Admin: one lab session of this week. Click / Materials -> what it will use."""
        show = lambda: SessionMaterialsDialog(self.app, s)                # noqa: E731
        card = HomeCard(parent, s["experiment"], fmt_when(s["start_time"], s["end_time"]), size="grid",
                        star=self._star(f"template:{s['template_id']}"), on_click=show)
        card.line(short(s["experiment"], card.chars), 10, bold=True)
        card.line(short(s["instructor"], card.chars + 4), 10, color=MUTED)
        taken = s["total_benches"] - s["free_benches"]
        card.benches(taken, s["total_benches"])
        card.line(short(short_room(s.get("room")) or "Room not set", card.chars + 4), 10, color=MUTED)
        if s["status"] == "CHECKED_IN":
            tag = ("In progress", PINK)
        elif s["status"] == "COMPLETED":
            tag = ("Completed", MUTED)
        elif s["total_benches"] and s["free_benches"] == 0:
            tag = ("Full", CORAL)
        elif local(s["start_time"]).date() == datetime.now().astimezone().date():
            tag = ("Today", SKY)
        else:
            tag = ("Upcoming", SKY)
        card.finish(tag, [("Materials", show, True)])
        return card

    # ---- button actions ----------------------------------------------------
    def _done(self, message: str) -> Callable:
        return lambda _r=None: self.app.show_tab("home", message=(message, "success"))

    def _error(self, exc: Exception) -> None:
        self.notice.show(str(exc), "error", after=self.winfo_children()[0])
        self.app.content._parent_canvas.yview_moveto(0)

    def _decide(self, p: dict, approve: bool) -> None:
        logic = self.app.home_service
        work = (lambda: logic.approve(self.user, p["reservation_id"])) if approve else \
            (lambda: logic.reject(self.user, p["reservation_id"]))
        verb = "approved" if approve else "rejected"
        self.app.run_task(work, self._done(f"{p['student']}'s request was {verb}."), self._error, owner=self)

    def _open_session(self, s: dict) -> None:
        def go():
            self.app.run_task(lambda: self.app.home_service.open_session(s["session_id"]),
                              self._done(f"{s['experiment']} is open. Students can now check in with QR."),
                              self._error, owner=self)
        ConfirmDialog(self.app, "Open lab session?",
                      f"{s['experiment']}\n{fmt_when(s['start_time'], s['end_time'])}\n\n"
                      "After you open the session, your students can check in with QR.", "Open session", go)

    def _set_active(self, a: dict) -> None:
        def go():
            self.app.run_task(lambda: self.app.home_service.set_active(a["asset_id"]),
                              self._done(f"{a['name']} is active again."), self._error, owner=self)
        ConfirmDialog(self.app, "Set asset active?",
                      f"{a['name']} ({a['serial_no']})\n\nOnly do this after it was repaired or checked.",
                      "Set active", go)

    def _restock(self, a: dict) -> None:
        RestockDialog(self.app, a, on_done=self._done(f"{a['name']} was restocked."))


class ComingSoonPage(MenuPage):
    """Placeholder for tabs that other steps build (keeps the menu clickable for the demo)."""

    def build(self, tab: str = "", **kwargs):
        self.tab = tab
        title, text = TAB_INFO.get(tab, (tab.title(), ""))
        self.window_title = title
        self.header(title)
        box = ctk.CTkFrame(self, fg_color=WHITE, corner_radius=10, border_width=2, border_color=BORDER)
        box.pack(fill="x", pady=(10, 0))
        inner = ctk.CTkFrame(box, fg_color="transparent")
        inner.pack(padx=24, pady=28, anchor="w")
        tag_chip(inner, "Coming soon", PINK).pack(anchor="w")
        ctk.CTkLabel(inner, text=text, font=font(14), text_color=TEXT, wraplength=640,
                     justify="left").pack(anchor="w", pady=(10, 4))
        picked = (kwargs.get("asset") or kwargs.get("reservation") or kwargs.get("session")
                  or kwargs.get("template"))
        if picked:
            name = picked.get("name") or picked.get("template") or picked.get("experiment") or ""
            ctk.CTkLabel(inner, text=f"Selected on Home: {name}", font=font(13), text_color=MUTED).pack(anchor="w")
        link(inner, " Back to Home", lambda: self.go("home"), size=15, image=icon("chev_left", MOSS, 16),
             underline=False).pack(anchor="w", pady=(12, 0))


# Tabs built by Member 1 in their own files (inventory_screens.py, templates_screen.py,
# asset_management_screen.py). This page only adds the header and passes the app hooks.
MEMBER1_TABS = ("inventory", "templates", "assets")


class Member1Page(MenuPage):
    """Inventory (GRAD, INSTRUCTOR, LAB_ADMIN), Experiment Templates (all roles),
    Asset Management (LAB_ADMIN). kwargs from Home (e.g. asset=...) go to the screen."""

    def build(self, tab: str = "inventory", **kwargs):
        from asset_management_screen import AssetManagementPage     # Member 1's files
        from inventory_screens import InventoryPage
        from templates_screen import ExperimentTemplatesPage
        screens = {"inventory": ("Inventory", InventoryPage),
                   "templates": ("Experiment Templates", ExperimentTemplatesPage),
                   "assets": ("Asset Management", AssetManagementPage)}
        title, screen = screens[tab]
        self.tab, self.window_title = tab, title
        self.header(title)
        if tab == "templates":
            # "Use this template" -> Member 2's booking form (GRAD) / session form (INSTRUCTOR)
            target = {"GRAD": "bookings", "INSTRUCTOR": "sessions"}.get(self.user["role"])
            if target:
                kwargs["on_use_template"] = lambda t, start, end: self.go(
                    target, template={**t, "start": start, "end": end})
        screen(self, self.user, run_task=self.app.run_task, **kwargs).pack(fill="both", expand=True)


class Member3Page(MenuPage):
    """QR Check-In / Check-Out (UNDERGRAD, GRAD, INSTRUCTOR) and Stock Alerts (LAB_ADMIN).
    Member 3's file: member3_screens.py. kwargs from Home (reservation=..., session=...) go to the screen."""

    def build(self, tab: str = "checkin", **kwargs):
        from member3_screens import SCREENS                     # Member 3's file
        title, screen = SCREENS[(tab, self.user["role"])]
        self.tab, self.window_title = tab, title
        self.header(title)
        screen(self, self.user, run_task=self.app.run_task, **kwargs).pack(fill="both", expand=True)


# =====================================================================
# 9f) STEP 7 PAGES  (design main-menu/v5)
#     Lab Sessions (Undergraduate: join with a bench | Instructor: create from a template),
#     Bookings (Graduate), Approvals (Instructor), Inbox (Gmail style)
# =====================================================================
def panel(parent, **kwargs) -> ctk.CTkFrame:
    """Big white box with rounded corners (the two halves of a step-7 page)."""
    return ctk.CTkFrame(parent, fg_color=WHITE, corner_radius=16, border_width=1, border_color=BORDER, **kwargs)


def text(parent, value: str, size: int = 13, bold: bool = False, color: str = TEXT, **kwargs) -> ctk.CTkLabel:
    return ctk.CTkLabel(parent, text=value, font=font(size, bold=bold), text_color=color, anchor="w",
                        justify="left", **kwargs)


def field_title(parent, title: str, hint: str = "") -> ctk.CTkFrame:
    """'Lab bench · only benches free 14:00–16:00 are listed'"""
    row = ctk.CTkFrame(parent, fg_color="transparent")
    text(row, title, 14, bold=True, height=22).pack(side="left")
    if hint:
        text(row, f" · {hint}", 12, color=MUTED, height=22).pack(side="left")
    return row


def outline_button(parent, label: str, command: Callable, image=None, width: int = 110,
                   color: str = TEXT, height: int = 38) -> ctk.CTkButton:
    return ctk.CTkButton(parent, text=label, command=command, image=image, compound="left", width=width,
                         height=height, corner_radius=height // 2, fg_color=WHITE, hover_color=FIELD,
                         border_width=1, border_color=BORDER, text_color=color, font=font(13, bold=True))


def green_button(parent, label: str, command: Callable, width: int = 140, height: int = 38) -> ctk.CTkButton:
    return ctk.CTkButton(parent, text=label, command=command, width=width, height=height,
                         corner_radius=height // 2, fg_color=MOSS, hover_color=MOSS_HOVER, text_color=WHITE,
                         text_color_disabled="#EEF4EA", font=font(13, bold=True))


def icon_entry(parent, icon_name: str, value: str = "", placeholder: str = "",
               on_change: Optional[Callable] = None) -> PillEntry:
    """Gray pill input with a small icon on the left (date / time fields)."""
    entry = PillEntry(parent, placeholder)
    sym = ctk.CTkLabel(entry, text="", image=icon(icon_name, MUTED, 15), width=18)
    sym.pack(side="left", padx=(14, 0), before=entry.entry)
    if icon_name == "calendar":          # click the small calendar -> month picker (typing still works)
        sym.configure(cursor="hand2")
        sym.bind("<Button-1>", lambda _e: open_calendar(entry, on_change), add="+")
    entry.entry.pack_configure(padx=(6, 14))
    entry.set(value)
    if on_change:
        entry.entry.bind("<FocusOut>", lambda _e: on_change(), add="+")
        entry.entry.bind("<Return>", lambda _e: on_change(), add="+")
        # also check again while typing (0.5 s after the last key): clicking a button does not
        # take the focus away on Windows, so without this the screen could check an old time
        job = {"id": None}

        def typed(_e=None) -> None:
            if job["id"]:
                entry.after_cancel(job["id"])
            job["id"] = entry.after(500, lambda: entry.winfo_exists() and on_change())
        entry.entry.bind("<KeyRelease>", typed, add="+")
    return entry


MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]


def open_calendar(entry: "PillEntry", on_change: Optional[Callable] = None) -> None:
    """Month picker under a date field (same white rounded look as the dropdown lists).
    Today has a green ring, the chosen day is green; days before today cannot be picked.
    Picking a day writes DD/MM/YYYY into the field. Typing the date still works."""
    global _open_popup
    if _open_popup is not None and _open_popup.winfo_exists() and getattr(_open_popup, "owner", None) is entry:
        _close_popup()                   # clicking the calendar again closes it
        return
    _close_popup()
    top = entry.winfo_toplevel()
    if not getattr(top, "_pill_binds", False):
        top.bind("<Button-1>", _click_outside, add="+")
        top.bind("<Escape>", _close_popup, add="+")
        top.bind("<MouseWheel>", _click_outside, add="+")
        top.bind("<Configure>", lambda e: e.widget is top and _close_popup(), add="+")
        top._pill_binds = True
    today = datetime.now().astimezone().date()
    chosen = None
    for fmt in ("%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            chosen = datetime.strptime(entry.get().strip(), fmt).date()
            break
        except ValueError:
            pass
    shown = {"y": (chosen or today).year, "m": (chosen or today).month}

    k = entry._get_widget_scaling()
    width = 300
    pop = ctk.CTkFrame(top, fg_color=WHITE, bg_color=WHITE, corner_radius=18, border_width=1,
                       border_color=BORDER, width=width)
    pop.owner = entry
    head = ctk.CTkFrame(pop, fg_color="transparent")
    head.pack(fill="x", padx=12, pady=(10, 4))
    grid = ctk.CTkFrame(pop, fg_color="transparent")
    grid.pack(padx=12, pady=(0, 12))

    def pick(d) -> None:
        entry.set(f"{d:%d/%m/%Y}")
        _close_popup()
        if on_change:
            on_change()

    def turn(step: int) -> None:
        m = shown["m"] - 1 + step
        shown["y"], shown["m"] = shown["y"] + m // 12, m % 12 + 1
        draw()

    title = text(head, "", 14, bold=True)

    def arrow(label: str, step: int) -> ctk.CTkButton:
        return ctk.CTkButton(head, text=label, width=30, height=30, corner_radius=15, fg_color=WHITE,
                             hover_color=FIELD, text_color=TEXT, font=font(15, bold=True),
                             command=lambda: turn(step))
    arrow("‹", -1).pack(side="left")
    arrow("›", 1).pack(side="right")
    title.pack(side="left", expand=True)

    def draw() -> None:
        for w in grid.winfo_children():
            w.destroy()
        y, m = shown["y"], shown["m"]
        title.configure(text=f"{MONTHS[m - 1]} {y}")
        for c, name in enumerate(("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")):
            ctk.CTkLabel(grid, text=name, font=font(11, bold=True), text_color=MUTED, width=36,
                         height=22).grid(row=0, column=c, padx=1)
        first = datetime(y, m, 1).date()
        start = first - timedelta(days=first.weekday())          # Monday before the 1st
        for i in range(42):
            d = start + timedelta(days=i)
            r, c = 1 + i // 7, i % 7
            if d.month != m:
                ctk.CTkLabel(grid, text="", width=36, height=32).grid(row=r, column=c, padx=1, pady=1)
                continue
            past, sel, now = d < today, d == chosen, d == today
            b = ctk.CTkButton(grid, text=str(d.day), width=36, height=32, corner_radius=16,
                              fg_color=MOSS if sel else WHITE, hover_color=MOSS_HOVER if sel else LGREEN,
                              text_color=WHITE if sel else TEXT, text_color_disabled="#B8B8B8",
                              border_width=2 if now and not sel else 0, border_color=MOSS,
                              font=font(12, bold=sel or now), command=lambda d=d: pick(d),
                              state="disabled" if past else "normal")
            b.grid(row=r, column=c, padx=1, pady=1)
    draw()

    # under the field, left edges in line; above it if there is no room below
    pop.update_idletasks()
    h = pop.winfo_reqheight()
    x = entry.winfo_rootx() - top.winfo_rootx()
    below = entry.winfo_rooty() - top.winfo_rooty() + entry.winfo_height() + 6 * k
    above = entry.winfo_rooty() - top.winfo_rooty() - h - 6 * k
    y = below if below + h <= top.winfo_height() - 8 * k else above
    pop.place(x=x / k, y=max(8 * k, y) / k)
    pop.lift()
    _open_popup = pop


def short_person(full_name: str) -> str:
    """'Prof. Dr. Elif Kaya' -> 'Prof. Kaya',  'Dr. Ali Şahin' -> 'Dr. Şahin'"""
    words = (full_name or "").split()
    titles = [w for w in words if w.endswith(".")]
    return f"{titles[0]} {words[-1]}" if titles and len(words) > 1 else full_name


def short_room(room: Optional[str]) -> str:
    """'Chemistry Lab A (Z-12)' -> 'Lab A'"""
    found = re.search(r"Lab \w+", room or "")
    return found.group(0) if found else (room or "")


def when_range(s: dict) -> str:
    """'Today 14:00–16:00'"""
    return f"{fmt_day(s['start_time'])} {local(s['start_time']):%H:%M}–{local(s['end_time']):%H:%M}"


def count_badge(parent, n: int) -> ctk.CTkLabel:
    if n:
        return ctk.CTkLabel(parent, text=str(n), fg_color=CORAL, text_color=WHITE, corner_radius=10,
                            font=font(11, bold=True), width=22, height=20)
    return ctk.CTkLabel(parent, text="0", text_color=MUTED, font=font(12), width=22)


class ChipTabs(ctk.CTkFrame):
    """'This week | Next week | Joined' — one is selected (light green)."""

    def __init__(self, parent, values: list[tuple[str, str]], command: Callable[[str], None], active: str):
        super().__init__(parent, fg_color="transparent")
        self.command, self.active = command, active
        self.buttons: dict[str, ctk.CTkButton] = {}
        for key, label in values:
            b = ctk.CTkButton(self, text=label, height=32, corner_radius=16, border_width=1,
                              font=font(13), width=40, command=lambda k=key: self.select(k, True))
            b.pack(side="left", padx=(0, 8))
            self.buttons[key] = b
        self.select(active)

    def select(self, key: str, notify: bool = False) -> None:
        self.active = key
        for k, b in self.buttons.items():
            on = k == key
            b.configure(fg_color=LGREEN if on else WHITE, hover_color=LGREEN if on else FIELD,
                        border_color=MOSS if on else BORDER, text_color=DGREEN if on else TEXT)
        if notify:
            self.command(key)

    def rename(self, key: str, label: str) -> None:
        self.buttons[key].configure(text=label)


BENCH_LOOK = {   # state -> (background, border, text colour, second line)
    "free": (WHITE, BORDER, TEXT, "free"),
    "taken": ("#E4F3FB", SKY, "#1F6E96", "taken"),
    "busy": (FIELD, BORDER, "#9A9A9A", "busy"),
    "mine": (LGREEN, MOSS, DGREEN, "yours"),
    "chosen": (LGREEN, MOSS, DGREEN, "your choice"),
    "selected": (LGREEN, MOSS, DGREEN, "selected"),
}


def bench_tile(parent, name: str, state: str, command: Optional[Callable] = None,
               width: int = 76) -> ctk.CTkFrame:
    """Small bench box: icon + 'Bench 3' + 'free / taken / your choice'."""
    bg, border, color, word = BENCH_LOOK[state]
    tile = ctk.CTkFrame(parent, fg_color=bg, border_color=border, border_width=2, corner_radius=8,
                        width=width, height=64)
    tile.pack_propagate(False)
    ctk.CTkLabel(tile, text="", image=icon("bench", color, 18), height=20).pack(pady=(6, 0))
    ctk.CTkLabel(tile, text=name.replace("Lab ", ""), font=font(12, bold=True), text_color=color,
                 height=16).pack()
    ctk.CTkLabel(tile, text=word, font=font(10), text_color=color, height=14).pack()
    if command:
        tile.configure(cursor="hand2")
        bind_all(tile, "<Button-1>", lambda _e: command())
    return tile


def default_slot() -> tuple[datetime, datetime]:
    """Next full hour (or tomorrow 10:00 in the evening), 2 hours long."""
    now = datetime.now().astimezone()
    start = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    if start.hour >= 20 or start.hour < 8:
        start = (start + timedelta(days=1 if start.hour >= 20 else 0)).replace(hour=10)
    return start, start + timedelta(hours=2)


class StepPage(MenuPage):
    """Base of the step-7 pages: header + two white panels side by side."""

    def two_panels(self, left_width: int = 0, right_width: int = 0, min_height: int = 560):
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True)
        body.grid_rowconfigure(0, weight=1, minsize=min_height)
        if left_width:            # narrow list on the left, wide detail on the right
            body.grid_columnconfigure(1, weight=1)
            left = panel(body, width=left_width)
            left.grid(row=0, column=0, sticky="nsw", padx=(0, 16))
            left.grid_propagate(False)
            left.pack_propagate(False)
            right = panel(body)
            right.grid(row=0, column=1, sticky="nsew")
        else:                     # wide form on the left, narrow box on the right
            body.grid_columnconfigure(0, weight=1)
            left = panel(body)
            left.grid(row=0, column=0, sticky="nsew", padx=(0, 16))
            right = panel(body, width=right_width)
            right.grid(row=0, column=1, sticky="nse")
            right.grid_propagate(False)
            right.pack_propagate(False)
        return left, right

    def failed(self, exc: Exception) -> None:
        self.notice.show(str(exc), "error", after=self.winfo_children()[0])
        self.app.content._parent_canvas.yview_moveto(0)

    def cached_task(self, key: tuple, work: Callable, on_ok: Callable) -> None:
        """Speed: show the data kept from the last visit at once (no "Loading…"), then load
        fresh data in the background and redraw ONLY if something changed."""
        cache = self.app.page_cache
        had = key in cache
        if had:
            on_ok(cache[key])

        def fresh(data) -> None:
            changed = not had or cache.get(key) != data
            cache[key] = data
            if changed:
                on_ok(data)
        # with data already on screen, a failed refresh is not shown as an error
        self.app.run_task(work, fresh, (lambda _e: None) if had else self.failed, owner=self)


# ---------------------------------------------------------------------
# Lab Sessions — UNDERGRADUATE: pick a session, choose a bench, send the request (FR-06)
# ---------------------------------------------------------------------
class StudentSessionsPage(StepPage):
    tab = "sessions"
    window_title = "Lab Sessions"

    def build(self, session: Optional[dict] = None, session_id: Optional[int] = None,
              reservation_id: Optional[int] = None, message: Optional[tuple] = None, **_):
        self.header("Lab Sessions")
        if message:
            self.toast(*message)
        self.want = session["session_id"] if session else session_id
        self.want_reservation = reservation_id
        self.left, self.right = self.two_panels(left_width=360)
        self.chips = ChipTabs(self.left, [("0", "This week"), ("1", "Next week"), ("joined", "Joined")],
                              self._filter, "0")
        self.chips.pack(anchor="w", padx=18, pady=(16, 6))
        self.count = text(self.left, "Loading…", 12, color=MUTED)
        self.count.pack(anchor="w", padx=20, pady=(0, 6))
        self.rows = ctk.CTkFrame(self.left, fg_color="transparent")
        self.rows.pack(fill="both", expand=True, pady=(0, 10))
        self.detail = ctk.CTkFrame(self.right, fg_color="transparent")
        self.detail.pack(fill="both", expand=True, padx=26, pady=20)
        logic = self.app.reservations

        def load():
            return logic.week_sessions(self.user), {t["template_id"]: t for t in logic.templates()}
        self.cached_task(("sessions", self.user["user_id"]), load, self._loaded)

    def _loaded(self, data) -> None:
        if getattr(self, "selected", None):          # redraw with fresh data: keep the open session
            self.want = self.selected["session_id"]
        self.sessions, self.templates = data
        pick = None
        for s in self.sessions:
            if s["session_id"] == self.want or (self.want_reservation
                                                and s["my_reservation_id"] == self.want_reservation):
                pick = s
        if pick is None:            # first session the student can still join, else the first one
            pick = next((s for s in self.sessions if s["can_join"]), None) or \
                next(iter(self.sessions), None)
        self.selected = pick
        self.chips.select(str(pick["week"]) if pick else "0")
        self._filter(self.chips.active)
        if pick:
            self._select(pick)
        else:
            text(self.detail, "No lab sessions for you in these two weeks.", 14, color=MUTED).pack(anchor="w")

    def _filter(self, key: str) -> None:
        for w in self.rows.winfo_children():
            w.destroy()
        if key == "joined":
            shown = [s for s in self.sessions if s["my_status"]]
        else:
            shown = [s for s in self.sessions if str(s["week"]) == key]
        year = self.user.get("class_year")
        who = f"{ordinal(year)}-year students" if year else "you"
        n = len(shown)
        self.count.configure(text=f"{n} lab session{'s' if n != 1 else ''} for {who}")
        self.row_widgets = {}
        for s in shown:
            self._row(s)
        if not shown:
            text(self.rows, "Nothing here yet.", 13, color=MUTED).pack(anchor="w", padx=20, pady=10)
        self._paint_rows()

    def _row(self, s: dict) -> None:
        row = ctk.CTkFrame(self.rows, fg_color=WHITE, corner_radius=0, height=74, cursor="hand2")
        row.pack(fill="x", padx=1)
        row.pack_propagate(False)
        bar = ctk.CTkFrame(row, fg_color=MOSS, width=4, corner_radius=0)
        right = ctk.CTkFrame(row, fg_color="transparent")
        right.pack(side="right", padx=16)
        if s["my_status"]:
            label, color = RES_STATUS[s["my_status"]]
            tag_chip(right, f"You: {'Pending' if s['my_status'] == 'PENDING_APPROVAL' else label}",
                     color).pack()
        elif s["end_time"] <= datetime.now().astimezone():
            text(right, "Finished", 13, color=MUTED).pack()
        elif s["free_benches"] == 0:
            text(right, "Full", 13, bold=True, color=CORAL).pack()
        else:
            n = s["free_benches"]
            text(right, f"{n} bench{'es' if n != 1 else ''} free", 13, bold=True, color=MOSS).pack()
        names = ctk.CTkFrame(row, fg_color="transparent")
        names.pack(side="left", fill="x", padx=(18, 4), pady=12)
        tight = bool(s["my_status"])               # the "You: ..." chip takes more room
        text(names, short(s["experiment"], 22 if tight else 27), 14, bold=True, height=22).pack(anchor="w")
        text(names, short(f"{when_range(s)} · {short_person(s['instructor'])}", 26 if tight else 34), 12,
             color=MUTED, height=18).pack(anchor="w")
        ctk.CTkFrame(self.rows, fg_color=FIELD, height=1, corner_radius=0).pack(fill="x", padx=1)
        bind_all(row, "<Button-1>", lambda _e: self._select(s))
        self.row_widgets[s["session_id"]] = (row, bar, names)

    def _paint_rows(self) -> None:
        for sid, (row, bar, names) in self.row_widgets.items():
            on = self.selected is not None and sid == self.selected["session_id"]
            row.configure(fg_color=LGREEN if on else WHITE)
            if on:
                bar.pack(side="left", fill="y", before=names)
            else:
                bar.pack_forget()

    # ---- right side ------------------------------------------------------
    def _select(self, s: dict) -> None:
        self.selected = s
        self._paint_rows()
        for w in self.detail.winfo_children():
            w.destroy()
        text(self.detail, "Loading…", 13, color=MUTED).pack(anchor="w")
        self.cached_task(("session_detail", self.user["user_id"], s["session_id"]),
                         lambda: self.app.reservations.session_detail(self.user, s),
                         lambda d: self._show(s, d))

    def _show(self, s: dict, d: dict) -> None:
        if self.selected is not s:
            return
        for w in self.detail.winfo_children():
            w.destroy()
        self.choice: Optional[int] = None
        self.benches = d["benches"]
        top = ctk.CTkFrame(self.detail, fg_color="transparent")
        top.pack(fill="x")
        text(top, s["experiment"], 21, bold=True).pack(side="left")
        free = sum(1 for b in d["benches"] if b["state"] == "free")
        tag_chip(top, f"{free} of {len(d['benches'])} benches free", MOSS if free else CORAL).pack(side="right")
        category = self.templates.get(s["template_id"], {}).get("category", "")
        text(self.detail, f"Template: {category} · materials are added for you", 12, color=MUTED).pack(anchor="w")
        start = local(s["start_time"])
        day = fmt_day(start)
        day = f"{day}, {start:%a %d/%m}" if day in ("Today", "Tomorrow", "Yesterday") else f"{start:%a %d/%m/%Y}"
        info = (("clock", f"{day} · {start:%H:%M}–{local(s['end_time']):%H:%M}"),
                ("pin", s.get("room") or "Room to be announced"),
                ("users", s["instructor"]))
        for icon_name, value in info:
            line = ctk.CTkFrame(self.detail, fg_color="transparent")
            line.pack(anchor="w", pady=(4, 0))
            ctk.CTkLabel(line, text="", image=icon(icon_name, MUTED, 15), width=20).pack(side="left")
            text(line, value, 14).pack(side="left", padx=(6, 0))

        cols = ctk.CTkFrame(self.detail, fg_color="transparent")
        cols.pack(fill="x", pady=(16, 0))
        cols.grid_columnconfigure(0, weight=1)
        form = ctk.CTkFrame(cols, fg_color="transparent")
        form.grid(row=0, column=0, sticky="nw", padx=(0, 18))
        side = ctk.CTkFrame(cols, fg_color="transparent", width=250)
        side.grid(row=0, column=1, sticky="ne")
        self._materials(side, d)

        if s["can_join"]:
            field_title(form, "1. Choose your bench").pack(anchor="w")
            self.bench_row = ctk.CTkFrame(form, fg_color="transparent")
            self.bench_row.pack(anchor="w", pady=(6, 4))
            self._paint_benches()
            text(form, "Leave it as it is to get the first free bench.", 12, color=MUTED).pack(anchor="w")
            field_title(form, "2. Confirm who you are").pack(anchor="w", pady=(16, 6))
            two = ctk.CTkFrame(form, fg_color="transparent")
            two.pack(fill="x")
            two.grid_columnconfigure((0, 1), weight=1, uniform="who")
            self.name = PillEntry(two, "Full name, e.g. Ayşe Yılmaz")
            self.name.grid(row=0, column=0, sticky="ew", padx=(0, 10))
            self.email = PillEntry(two, "University e-mail", on_enter=lambda: self._send(s))
            self.email.grid(row=0, column=1, sticky="ew")
            self.enter_chain(self.name, self.email)
            text(form, "Must match your account. Your instructor approves the request; the answer "
                       "comes to your Inbox.", 12, color=MUTED, wraplength=390).pack(anchor="w", pady=(8, 0))
            self.msg = MessageBox(form)
            buttons = ctk.CTkFrame(form, fg_color="transparent")
            buttons.pack(fill="x", pady=(14, 0))
            self.send_btn = green_button(buttons, "Send request", lambda: self._send(s), width=130)
            self.send_btn.pack(side="right")
            outline_button(buttons, "Cancel", lambda: self._show(s, d), width=90).pack(side="right", padx=10)
        else:
            self.bench_row = ctk.CTkFrame(form, fg_color="transparent")
            field_title(form, "Benches").pack(anchor="w")
            self.bench_row.pack(anchor="w", pady=(6, 10))
            self._paint_benches(clickable=False)
            mine = next((b["name"] for b in d["benches"] if b["state"] == "mine"), "")
            if s["my_status"]:
                label, color = RES_STATUS[s["my_status"]]
                note = f"You asked to join this session{f' at {mine}' if mine else ''}. Status: {label}."
                if s["my_status"] == "PENDING_APPROVAL":
                    note += " Your instructor will answer soon; the answer comes to your Inbox."
            elif s["end_time"] <= datetime.now().astimezone():
                note, color = "This session is over.", MUTED
            elif s["free_benches"] == 0:
                note, color = "This session is full. Try another session.", CORAL
            else:
                note, color = "You cannot join this session.", MUTED
            box = ctk.CTkFrame(form, fg_color=tint(color, 0.14, WHITE), corner_radius=8)
            box.pack(fill="x")
            text(box, note, 13, wraplength=370).pack(anchor="w", padx=14, pady=10)

    def _materials(self, side, d: dict) -> None:
        # framed card: light-green title bar + one row per material
        box = ctk.CTkFrame(side, fg_color=WHITE, corner_radius=12, border_width=1, border_color=BORDER)
        box.pack(fill="x")
        head = ctk.CTkFrame(box, fg_color=LGREEN, corner_radius=10, height=40)
        head.pack(fill="x", padx=3, pady=(3, 4))
        head.pack_propagate(False)
        text(head, "Your materials", 14, bold=True).pack(side="left", padx=12)
        text(head, str(len(d["materials"])), 12, color=MUTED).pack(side="right", padx=12)
        for i, (name, _kind, qty) in enumerate(d["materials"]):
            if i:
                ctk.CTkFrame(box, fg_color=FIELD, height=1, corner_radius=0).pack(fill="x", padx=12)
            r = ctk.CTkFrame(box, fg_color="transparent", height=34, width=250)
            r.pack(fill="x", padx=6, pady=(0, 6 if i == len(d["materials"]) - 1 else 0))
            r.pack_propagate(False)
            text(r, short(name, 27), 12).pack(side="left", padx=8)
            text(r, qty, 12, bold=True).pack(side="right", padx=8)
        if d["devices"]:
            text(side, f"Devices ({', '.join(d['devices'])}) belong to the session.", 12, color=MUTED,
                 wraplength=240).pack(anchor="w", pady=(8, 0))

    def _paint_benches(self, clickable: bool = True) -> None:
        for w in self.bench_row.winfo_children():
            w.destroy()
        for i, b in enumerate(self.benches):
            state = b["state"]
            if clickable and state == "free" and b["asset_id"] == self.choice:
                state = "chosen"
            cmd = (lambda a=b["asset_id"]: self._choose(a)) if clickable and b["state"] == "free" else None
            bench_tile(self.bench_row, b["name"], state, cmd, width=60).grid(row=i // 6, column=i % 6,
                                                                              padx=(0, 6), pady=(0, 6))

    def _choose(self, asset_id: int) -> None:
        self.choice = None if self.choice == asset_id else asset_id
        self._paint_benches()

    def _send(self, s: dict) -> None:
        self.msg.hide()
        self.send_btn.configure(state="disabled", text="Sending…")

        def ok(result: dict) -> None:
            self.app.invalidate_home()
            self.app.refresh_badges()
            self.app.show_tab("sessions", session_id=s["session_id"], message=(
                f"Request sent for {s['experiment']} — your bench: {result['bench']}. "
                "Your instructor will approve it; you'll get a message in your Inbox.", "success"))

        def fail(exc: Exception) -> None:
            self.send_btn.configure(state="normal", text="Send request")
            self.msg.show(str(exc), "error")
        self.app.run_task(lambda: self.app.home_service.join_session(
            self.user, s["session_id"], self.name.get(), self.email.get(), bench_id=self.choice),
            ok, fail, owner=self)


# ---------------------------------------------------------------------
# Bookings — GRADUATE: research / thesis booking with template auto-fill (FR-03, FR-04, FR-05)
# ---------------------------------------------------------------------
class BookingPage(StepPage):
    tab = "bookings"
    window_title = "Bookings"
    NO_BENCH = "No bench needed"

    def build(self, template: Optional[dict] = None, asset: Optional[dict] = None,
              message: Optional[tuple] = None, **_):
        self.header("Bookings")
        if message:
            self.toast(*message)
        self.form, self.side = self.two_panels(right_width=300)
        self.rows: list[dict] = []
        self.avail: dict[int, float] = {}
        self.bench_ids: dict[str, int] = {}
        self.wanted_template, self.wanted_asset = template, asset
        text(self.form, "New booking", 20, bold=True).pack(anchor="w", padx=26, pady=(18, 6))
        self.body = ctk.CTkFrame(self.form, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=26, pady=(0, 18))
        text(self.body, "Loading…", 13, color=MUTED).pack(anchor="w")
        text(self.side, "My bookings", 17, bold=True).pack(anchor="w", padx=22, pady=(18, 6))
        self.list_box = ctk.CTkFrame(self.side, fg_color="transparent")
        self.list_box.pack(fill="x", padx=3)
        logic = self.app.reservations
        self.app.run_task(lambda: (logic.templates(), logic.assets(), logic.my_bookings(self.user)),
                          self._loaded, self.failed, owner=self)

    def _loaded(self, data) -> None:
        templates, assets, bookings = data
        self.templates = {t["name"]: t for t in templates}
        self.assets = assets
        self._fill_list(bookings)
        for w in self.body.winfo_children():
            w.destroy()
        b = self.body
        b.grid_columnconfigure((0, 1, 2), weight=1, uniform="bk")
        field_title(b, "Purpose").grid(row=0, column=0, sticky="w")
        field_title(b, "Experiment template", "fills the materials (FR-03)").grid(row=0, column=1, columnspan=2,
                                                                                  sticky="w", padx=(16, 0))
        self.purpose = Segment(b, ["Research", "Thesis"])
        self.purpose.grid(row=1, column=0, sticky="ew", pady=(4, 12))
        names = list(self.templates) or ["(no templates)"]
        self.template = pill_menu(b, names, command=lambda _v: self._template_changed())
        self.template.grid(row=1, column=1, columnspan=2, sticky="ew", padx=(16, 0), pady=(4, 12))
        start, end = default_slot()
        if self.wanted_template:
            start = self.wanted_template.get("start") or start
            end = self.wanted_template.get("end") or end
            if self.wanted_template.get("name") in self.templates:
                self.template.set(self.wanted_template["name"])
        if self.wanted_asset:                       # Home "Book a device or bench" card: its free time
            start = self.wanted_asset.get("start") or start
            end = self.wanted_asset.get("end") or end
        for col, title in enumerate(("Date", "Start", "End")):
            field_title(b, title).grid(row=2, column=col, sticky="w", padx=(16 if col else 0, 0))
        self.date = icon_entry(b, "calendar", f"{local(start):%d/%m/%Y}", "DD/MM/YYYY", self._time_changed)
        self.start = icon_entry(b, "clock", f"{local(start):%H:%M}", "14:00", self._time_changed)
        self.end = icon_entry(b, "clock", f"{local(end):%H:%M}", "16:00", self._time_changed)
        for col, e in enumerate((self.date, self.start, self.end)):
            e.grid(row=3, column=col, sticky="ew", padx=(16 if col else 0, 0), pady=(4, 12))
        self.bench_title = field_title(b, "Lab bench", "only free benches are listed")
        self.bench_title.grid(row=4, column=0, columnspan=3, sticky="w")
        self.bench = pill_menu(b, [self.NO_BENCH])
        self.bench.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(4, 14))

        head = ctk.CTkFrame(b, fg_color="transparent")
        head.grid(row=6, column=0, columnspan=3, sticky="ew")
        text(head, "Materials", 14, bold=True).pack(side="left")
        self.add_link = link(head, "+ Add item", lambda: None, size=13, underline=False)
        self.add_link.pack(side="right")
        self.add_link.bind("<Button-1>", self._add_menu)
        self.table = ctk.CTkFrame(b, fg_color="transparent")
        self.table.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        self.table.grid_columnconfigure(0, weight=1)
        bottom = ctk.CTkFrame(b, fg_color="transparent")
        bottom.grid(row=8, column=0, columnspan=3, sticky="ew", pady=(14, 0))
        self.book_btn = green_button(bottom, "Book", self._book, width=110)
        self.book_btn.pack(side="right")
        outline_button(bottom, "Cancel", lambda: self.go("bookings"), width=110).pack(side="right", padx=10)
        self.warning = text(bottom, "", 13, color=CORAL, wraplength=420)
        self.warning.pack(side="left")
        self.msg = MessageBox(b)

        self._template_changed(keep_asset=True)

    # ---- my bookings (right) -------------------------------------------------
    def _fill_list(self, bookings: list[dict]) -> None:
        for w in self.list_box.winfo_children():
            w.destroy()
        if not bookings:
            text(self.list_box, "No bookings yet.", 13, color=MUTED).pack(anchor="w", padx=22, pady=6)
        for r in bookings:
            row = ctk.CTkFrame(self.list_box, fg_color="transparent", height=62)
            row.pack(fill="x", padx=1)
            row.pack_propagate(False)
            label, color = RES_STATUS.get(r["status"], (r["status"], MUTED))
            tag_chip(row, label, color, small=True).pack(side="right", padx=(0, 14))
            names = ctk.CTkFrame(row, fg_color="transparent")
            names.pack(side="left", padx=(20, 4), pady=8)
            text(names, short(r["template"], 22), 14, bold=True, height=20).pack(anchor="w")
            bench = f" · {r['bench'].replace('Lab ', '')}" if r["bench"] else ""
            text(names, f"{fmt_day(r['start_time'])} {local(r['start_time']):%H:%M}{bench}", 12,
                 color=MUTED, height=16).pack(anchor="w")
            ctk.CTkFrame(self.list_box, fg_color=FIELD, height=1, corner_radius=0).pack(fill="x", padx=1)
        text(self.side, "Graduate bookings are approved at once (no instructor approval).", 12,
             color=MUTED, wraplength=250).pack(anchor="w", padx=22, pady=(14, 0))

    # ---- template -> materials table ---------------------------------------------
    def _template_changed(self, keep_asset: bool = False) -> None:
        t = self.templates.get(self.template.get())
        extra = self.wanted_asset if keep_asset else None

        def done(materials: list[dict]) -> None:
            self.rows = [{"asset_id": m["asset_id"], "name": m["name"], "category": m["category"],
                          "unit": m["unit"], "qty": fmt_qty(m["qty"]), "status": m.get("status", "ACTIVE")}
                         for m in materials if not is_bench(m["name"])]
            if extra and not is_bench(extra.get("name", "")) and \
                    all(r["asset_id"] != extra["asset_id"] for r in self.rows):
                self.rows.append({"asset_id": extra["asset_id"], "name": extra["name"],
                                  "category": extra["category"], "unit": extra["unit"], "qty": "1",
                                  "status": extra.get("status", "ACTIVE")})
            self._time_changed()
        if t is None:
            done([])
        else:
            self.app.run_task(lambda: self.app.reservations.template_materials(t["template_id"]),
                              done, self.failed, owner=self)

    def _period(self):
        try:
            return parse_period(self.date.get(), self.start.get(), self.end.get())
        except AppError:
            return None

    def _time_changed(self) -> None:
        """Date or time changed -> ask the database for free benches + available quantities."""
        period = self._period()
        self._draw_table()
        if period is None:
            self._check()
            return
        start, end = period
        self.bench_title.winfo_children()[1].configure(
            text=f" · only benches free {local(start):%H:%M}–{local(end):%H:%M} are listed")
        ids = [r["asset_id"] for r in self.rows]
        logic = self.app.reservations

        def done(result) -> None:
            if self._period() != period:            # the time was changed again meanwhile
                return
            benches, self.avail = result
            self.checked_period = period
            self.bench_ids = {b["name"]: b["asset_id"] for b in benches}
            values = list(self.bench_ids) + [self.NO_BENCH]
            current = self.bench.get()
            wanted = (self.wanted_asset or {}).get("name", "")
            if is_bench(wanted) and wanted in self.bench_ids and not getattr(self, "_bench_picked", False):
                current, self._bench_picked = wanted, True      # the bench chosen on Home, once
            self.bench.configure(values=values)
            self.bench.set(current if current in self.bench_ids else values[0])
            self._draw_table()
            self._load_device_plan(start)
        self.app.run_task(lambda: (logic.free_benches(start, end), logic.availability(ids, start, end)),
                          done, self.failed, owner=self)

    def _load_device_plan(self, start) -> None:
        """Real free times of the devices in the list on that day (not only the typed time)."""
        devices = sorted(r["asset_id"] for r in self.rows if r["category"] == "DEVICE")
        key = (local(start).date(), tuple(devices))
        if not devices or key == getattr(self, "plan_key", None):
            return
        self.plan_key = key

        def done(plan) -> None:
            if getattr(self, "plan_key", None) == key:
                self.plan = plan
                self._check()
        self.app.run_task(lambda: self.app.reservations.device_free_times(devices, start), done,
                          lambda _e: None, owner=self)

    def _units(self, asset_id: int) -> float:
        """How many of this device the lab has (e.g. 3 analytical balances)."""
        a = next((a for a in getattr(self, "assets", []) if a["asset_id"] == asset_id), None)
        try:
            return float(a["current_stock"]) if a else 1.0
        except (TypeError, ValueError):
            return 1.0

    def _free_text(self, asset_id: int, period) -> tuple[str, str]:
        """('free 08:00–20:00', 'free 08:00–18:00, 22:00–24:00') from the day plan:
        (the free time around the typed time, all free times of the day)."""
        spans = getattr(self, "plan", {}).get(asset_id)
        key = getattr(self, "plan_key", (None,))[0]
        if spans is None or key != local(period[0]).date():
            return "", ""
        hm = lambda t: "24:00" if local(t).date() > key else f"{local(t):%H:%M}"   # noqa: E731
        texts = [f"{hm(a)}–{hm(b)}" for a, b in spans]
        around = next((f"{hm(a)}–{hm(b)}" for a, b in spans if a <= period[0] < b), "")
        day = "free all day" if len(spans) == 1 and local(spans[0][0]).hour == ReservationService.DAY_FROM \
            and hm(spans[0][1]) == "24:00" else ("free " + ", ".join(texts[:3]) if texts else "booked all day")
        return (f"free {around}" if around else ""), day

    def _draw_table(self) -> None:
        for w in self.table.winfo_children():
            w.destroy()
        for col, title in enumerate(("Item", "Quantity", "Available then", "")):
            text(self.table, title, 13, bold=True, color=MUTED).grid(row=0, column=col, sticky="w",
                                                                    padx=(12 if col == 0 else 0, 10), pady=(0, 4))
        ctk.CTkFrame(self.table, fg_color=BORDER, height=1, corner_radius=0).grid(row=1, column=0, columnspan=4,
                                                                                 sticky="ew")
        self.status_labels = {}
        for i, r in enumerate(self.rows):
            base = 2 + i * 2
            names = ctk.CTkFrame(self.table, fg_color="transparent")
            names.grid(row=base, column=0, sticky="w", padx=12, pady=6)
            text(names, short(r["name"], 34), 14, bold=True, height=20).pack(anchor="w")
            text(names, r["category"].title(), 12, color=MUTED, height=16).pack(anchor="w")
            qty = ctk.CTkEntry(self.table, width=96, height=34, corner_radius=17, border_width=0, fg_color=FIELD,
                               text_color=TEXT, font=font(14), justify="center")
            qty.insert(0, r["qty"] + (" ml" if r["unit"] == "ML" else ""))
            qty.grid(row=base, column=1, sticky="w", padx=(0, 30))
            qty.bind("<KeyRelease>", lambda _e, r=r, q=qty: self._qty_changed(r, q), add="+")
            status = text(self.table, "…", 14, bold=True, color=MUTED, width=170)
            status.grid(row=base, column=2, sticky="w")
            self.status_labels[r["asset_id"]] = status
            ctk.CTkButton(self.table, text="", image=icon("trash", MUTED, 16), width=34, height=30,
                          fg_color="transparent", hover_color=FIELD, corner_radius=15,
                          command=lambda r=r: self._remove(r)).grid(row=base, column=3, padx=(10, 10))
            ctk.CTkFrame(self.table, fg_color=FIELD, height=1, corner_radius=0).grid(row=base + 1, column=0,
                                                                                    columnspan=4, sticky="ew")
        if not self.rows:
            text(self.table, "No materials. Choose a template or press + Add item.", 13,
                 color=MUTED).grid(row=2, column=0, columnspan=4, sticky="w", padx=12, pady=10)
        self._check()

    def _qty_changed(self, r: dict, entry) -> None:
        r["qty"] = entry.get().replace("ml", "").strip()
        self._check()

    def _remove(self, r: dict) -> None:
        self.rows.remove(r)
        self._draw_table()

    def _add_menu(self, _event=None) -> None:
        """'+ Add item' -> white rounded list (same look as the template list):
        kind chips on top (Devices / Glassware / Chemicals), the items of that kind below."""
        global _open_popup
        if _open_popup is not None and _open_popup.winfo_exists() and \
                getattr(_open_popup, "owner", None) is self.add_link:
            _close_popup()                       # clicking "+ Add item" again closes it
            return
        _close_popup()
        top = self.winfo_toplevel()
        if not getattr(top, "_pill_binds", False):   # same close handlers as the pill menus
            top.bind("<Button-1>", _click_outside, add="+")
            top.bind("<Escape>", _close_popup, add="+")
            top.bind("<MouseWheel>", _click_outside, add="+")
            top.bind("<Configure>", lambda e: e.widget is top and _close_popup(), add="+")
            top._pill_binds = True

        k = self._get_widget_scaling()
        row_h, rows, width = PillMenu.ROW, PillMenu.MAX_ROWS, 340
        pop = ctk.CTkFrame(top, fg_color=WHITE, bg_color=WHITE, corner_radius=18, border_width=1,
                           border_color=BORDER, width=width)
        pop.owner = self.add_link
        chips = ctk.CTkFrame(pop, fg_color="transparent")
        chips.pack(fill="x", padx=10, pady=(10, 4))
        body = ctk.CTkScrollableFrame(pop, fg_color=WHITE, corner_radius=0, height=rows * row_h,
                                      width=width - 30)
        body.pack(fill="both", expand=True, padx=6, pady=(0, 8))
        added = {r["asset_id"] for r in self.rows}
        kinds = (("DEVICE", "Devices"), ("GLASSWARE", "Glassware"), ("CHEMICAL", "Chemicals"))
        buttons: dict[str, ctk.CTkButton] = {}

        def pick(a: dict) -> None:
            _close_popup()
            self._add(a)

        def show(cat: str) -> None:
            for key, b in buttons.items():
                on = key == cat
                b.configure(fg_color=LGREEN if on else WHITE, border_color=MOSS if on else BORDER,
                            text_color=DGREEN if on else TEXT, hover_color=LGREEN if on else FIELD)
            for w in body.winfo_children():
                w.destroy()
            items = [a for a in self.assets if a["category"] == cat]
            if not items:
                text(body, "Nothing to add here.", 12, color=MUTED).pack(anchor="w", padx=10, pady=8)
            for a in items:
                done = a["asset_id"] in added
                st = a.get("status", "ACTIVE")
                if st != "ACTIVE" and not done:     # under maintenance / faulty: shown, but cannot be added
                    label, color = ASSET_STATUS.get(st, (st.title(), CORAL))
                    b = ctk.CTkButton(body, text=f"{short(a['name'], 24)}", anchor="w", height=row_h - 4,
                                      corner_radius=14, fg_color="transparent", text_color_disabled=MUTED,
                                      font=font(13), state="disabled")
                    b.pack(fill="x", pady=2)
                    ctk.CTkLabel(b, text=label, font=font(11, bold=True), text_color=color, fg_color=WHITE,
                                 height=18).place(relx=1.0, x=-12, rely=0.5, anchor="e")
                    continue
                b = ctk.CTkButton(body, text=f"{short(a['name'], 30)}", anchor="w", height=row_h - 4,
                                  corner_radius=14, fg_color=FIELD if done else "transparent",
                                  hover_color=FIELD_HOVER if done else FIELD, text_color=TEXT,
                                  font=font(13, bold=done), command=lambda a=a: pick(a))
                b.pack(fill="x", pady=2)
                if done:          # already in the list: green tick (like the chosen template)
                    b.configure(state="disabled", text_color_disabled=TEXT)
                    ctk.CTkLabel(b, text="", image=icon("check", MOSS, 16), fg_color=FIELD,
                                 width=20).place(relx=1.0, x=-14, rely=0.5, anchor="e")
            body._parent_canvas.yview_moveto(0)

        for cat, label in kinds:
            b = ctk.CTkButton(chips, text=label, height=30, corner_radius=15, border_width=1, width=40,
                              font=font(12, bold=True), command=lambda c=cat: show(c))
            b.pack(side="left", padx=(0, 6))
            buttons[cat] = b
        show("DEVICE")

        # under "+ Add item", right edges in line; above it if there is no room below
        pop.update_idletasks()
        h = pop.winfo_reqheight()
        right = self.add_link.winfo_rootx() - top.winfo_rootx() + self.add_link.winfo_width()
        x = max(8 * k, right - width * k)
        below = self.add_link.winfo_rooty() - top.winfo_rooty() + self.add_link.winfo_height() + 6 * k
        above = self.add_link.winfo_rooty() - top.winfo_rooty() - h - 6 * k
        y = below if below + h <= top.winfo_height() - 8 * k else above
        pop.place(x=x / k, y=max(8 * k, y) / k)
        pop.lift()
        _open_popup = pop

    def _add(self, a: dict) -> None:
        if any(r["asset_id"] == a["asset_id"] for r in self.rows):
            return
        self.rows.append({"asset_id": a["asset_id"], "name": a["name"], "category": a["category"],
                          "unit": a["unit"], "qty": "1", "status": a.get("status", "ACTIVE")})
        self._time_changed()

    def _check(self) -> None:
        """Green ✓ / red ✕ per row; Book is disabled while something is short."""
        period = self._period()
        short_items = []
        not_active = []          # items under maintenance / faulty: they cannot be booked at all
        for r in self.rows:
            label = self.status_labels.get(r["asset_id"])
            if label is None:
                continue
            st = r.get("status", "ACTIVE")
            if st != "ACTIVE":
                word = {"MAINTENANCE": "under maintenance", "FAULTY": "faulty"}.get(st, st.lower())
                label.configure(text=f"✕ {word}", text_color=CORAL)
                not_active.append((r, word))
                continue
            if period is None or r["asset_id"] not in self.avail:
                label.configure(text="…", text_color=MUTED)
                continue
            have = self.avail[r["asset_id"]]
            try:
                want = float(r["qty"].replace(",", "."))
            except ValueError:
                want = -1
            unit = "ml" if r["unit"] == "ML" else "pcs"
            if r["category"] == "DEVICE":
                # the device's own free times that day (from the database), not the typed time
                around, day = self._free_text(r["asset_id"], period)
                ok_text = ("free all day" if day == "free all day" else around) or "free at that time"
                units = self._units(r["asset_id"])
                if units > 1:        # e.g. 3 balances: how many of them are free at that time
                    ok_text += f" · {fmt_qty(max(have, 0))} of {fmt_qty(units)} free"
                bad_text = f"busy · {day}" if day else "busy at that time"
            else:
                ok_text = bad_text = f"{fmt_qty(max(have, 0))} {unit}"
            ok = 0 < want <= have
            label.configure(text=("✓ " + ok_text) if ok else ("✕ " + bad_text), text_color=MOSS if ok else CORAL)
            if not ok:
                short_items.append((r, have, unit, want))
        not_hourly = period is not None and (period[0].minute or period[1].minute)
        in_past = period is not None and period[0] < datetime.now().astimezone()
        if period is None:
            self.warning.configure(text="Enter a date (DD/MM/YYYY) and a start / end time (HH:MM).")
        elif in_past:
            self.warning.configure(text="This time is in the past. Please choose a later date or time.")
        elif not_active:
            r, word = not_active[0]
            self.warning.configure(text=f"{r['name']} is {word} and cannot be booked. "
                                        "Remove it from the list (trash icon).")
        elif not_hourly:
            self.warning.configure(text="Devices and lab benches are booked by the hour. "
                                        "Use whole hours, e.g. 14:00–16:00.")
        elif short_items:
            r, have, unit, want = short_items[0]
            if want <= 0:
                text_ = f"{r['name']}: enter a quantity."
            elif r["category"] == "DEVICE":          # a device is free or busy, never "0 pcs"
                day = self._free_text(r["asset_id"], period)[1]
                text_ = (f"{r['name']} is already booked at that time. "
                         + (f"That day it is {day}. " if day and day != "booked all day" else
                            "It is booked all day. " if day else "") + "Pick another time.")
            else:
                text_ = (f"{r['name']}: only {fmt_qty(max(have, 0))} {unit} available at that time. "
                         "Lower the quantity or pick another time.")
            self.warning.configure(text=text_)
        else:
            self.warning.configure(text="")
        problem = bool(short_items) or bool(not_active) or bool(in_past)
        bad = period is None or problem or bool(not_hourly)
        # busy / not enough / maintenance / past -> red until it is fixed; no valid time -> pale green
        color = CORAL if problem else ("#A9C29C" if bad else MOSS)
        self.book_btn.configure(state="disabled" if bad else "normal", fg_color=color,
                                text_color_disabled=WHITE if problem else "#E8EFE4")

    def _book(self) -> None:
        self.msg.hide()
        try:
            start, end = parse_period(self.date.get(), self.start.get(), self.end.get())
        except AppError as exc:
            self.msg.show(str(exc), "error")
            return
        if (start, end) != getattr(self, "checked_period", None):
            # the free benches / ✓ marks on the screen are for another time: check this time first
            # check the new time first; _check() then shows any problem next to the Book button
            self._time_changed()
            return
        t = self.templates.get(self.template.get())
        bench_id = self.bench_ids.get(self.bench.get())
        self.book_btn.configure(state="disabled", text="Booking…")

        def ok(_r) -> None:
            self.app.invalidate_home()
            self.app.show_tab("bookings", message=(
                f"Booked: {t['name']} · {fmt_when(start, end)}. Graduate bookings are approved at once.",
                "success"))

        def fail(exc: Exception) -> None:
            self.book_btn.configure(state="normal", text="Book")
            self.msg.show(str(exc), "error")
        self.app.run_task(lambda: self.app.reservations.create_booking(
            self.user, self.purpose.get(), t and t["template_id"], start, end, bench_id, self.rows),
            ok, fail, owner=self)


# ---------------------------------------------------------------------
# Lab Sessions — INSTRUCTOR: create a session from an experiment template (FR-03, FR-06)
# ---------------------------------------------------------------------
class InstructorSessionsPage(StepPage):
    tab = "sessions"
    window_title = "Lab Sessions"

    def build(self, template: Optional[dict] = None, message: Optional[tuple] = None, **_):
        self.header("Lab Sessions")
        if message:
            self.toast(*message)
        self.form, self.side = self.two_panels(right_width=330)
        self.wanted_template = template
        self.selected: set[int] = set()
        self.busy_ids: set[int] = set()
        text(self.form, "Create a lab session", 20, bold=True).pack(anchor="w", padx=26, pady=(18, 6))
        self.body = ctk.CTkFrame(self.form, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=26, pady=(0, 18))
        text(self.body, "Loading…", 13, color=MUTED).pack(anchor="w")
        logic = self.app.reservations
        self.rows: list[dict] = []          # v17: the editable materials list
        self.avail: dict[int, float] = {}
        self.app.run_task(lambda: (logic.templates(), logic.all_benches(), logic.instructor_sessions(self.user),
                                   logic.assets()),
                          self._loaded, self.failed, owner=self)

    def _loaded(self, data) -> None:
        templates, benches, sessions, self.assets = data
        self.templates = {t["name"]: t for t in templates}
        self.benches = benches
        for w in self.body.winfo_children():
            w.destroy()
        b = self.body
        b.grid_columnconfigure((0, 1, 2), weight=1, uniform="is")
        field_title(b, "Experiment template").grid(row=0, column=0, sticky="w")
        self.template = pill_menu(b, list(self.templates) or ["(no templates)"],
                                  command=lambda _v: self._template_changed())
        self.template.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 12))
        outline_button(b, "Browse templates ›", lambda: self.go("templates"), color=MOSS).grid(
            row=1, column=2, sticky="ew", padx=(16, 0), pady=(4, 12))
        start, end = default_slot()
        if self.wanted_template:
            start = self.wanted_template.get("start") or start
            end = self.wanted_template.get("end") or end
            if self.wanted_template.get("name") in self.templates:
                self.template.set(self.wanted_template["name"])
        for col, title in enumerate(("Date", "Start", "End")):
            field_title(b, title).grid(row=2, column=col, sticky="w", padx=(16 if col else 0, 0))
        self.date = icon_entry(b, "calendar", f"{local(start):%d/%m/%Y}", "DD/MM/YYYY", self._time_changed)
        self.start = icon_entry(b, "clock", f"{local(start):%H:%M}", "10:00", self._time_changed)
        self.end = icon_entry(b, "clock", f"{local(end):%H:%M}", "12:00", self._time_changed)
        for col, e in enumerate((self.date, self.start, self.end)):
            e.grid(row=3, column=col, sticky="ew", padx=(16 if col else 0, 0), pady=(4, 12))
        for col, title in enumerate(("Room", "Target group", "Class year")):
            field_title(b, title).grid(row=4, column=col, sticky="w", padx=(16 if col else 0, 0))
        self.room = pill_menu(b, ROOMS)
        self.room.grid(row=5, column=0, sticky="ew", pady=(4, 14))
        self.group = PillEntry(b, "e.g. Chemistry 2nd year, Fall")
        self.group.grid(row=5, column=1, sticky="ew", padx=(16, 0), pady=(4, 14))
        self.year = Segment(b, ["All", "1", "2", "3", "4"], command=lambda _v: self._update_note())
        last = len(self.year.buttons) - 1
        for i, button in enumerate(self.year.buttons.values()):
            button.configure(width=20)
            # keep the wider gap at both ends, otherwise the end buttons cover the rounded corners
            button.pack_configure(padx=(7 if i == 0 else 1, 7 if i == last else 1))
        self.year.grid(row=5, column=2, sticky="ew", padx=(16, 0), pady=(4, 14))

        lower = ctk.CTkFrame(b, fg_color="transparent")
        lower.grid(row=6, column=0, columnspan=3, sticky="ew")
        lower.grid_columnconfigure(0, minsize=430)
        lower.grid_columnconfigure(1, weight=1)
        left = ctk.CTkFrame(lower, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nw", padx=(0, 16))
        self.bench_title = field_title(left, "Lab benches for students", "0 selected")
        self.bench_title.pack(anchor="w")
        self.bench_row = ctk.CTkFrame(left, fg_color="transparent")
        self.bench_row.pack(anchor="w", pady=(6, 2))
        self.bench_note = text(left, "", 12, color=MUTED, wraplength=380)
        self.bench_note.pack(anchor="w")
        right = ctk.CTkFrame(lower, fg_color="transparent")
        right.grid(row=0, column=1, sticky="new")
        head = ctk.CTkFrame(right, fg_color="transparent")
        head.pack(fill="x")
        text(head, "Materials per student", 14, bold=True).pack(side="left")
        text(head, " · from the template, editable", 12, color=MUTED).pack(side="left")
        self.add_link = link(head, "+ Add item", lambda: None, size=13, underline=False)
        self.add_link.pack(side="right")
        self.add_link.bind("<Button-1>", self._add_menu)
        self.mat_box = ctk.CTkFrame(right, fg_color="transparent")
        self.mat_box.pack(fill="x", pady=(4, 0))
        self.mat_box.grid_columnconfigure(0, weight=1)

        bottom = ctk.CTkFrame(b, fg_color="transparent")
        bottom.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(16, 0))
        self.create_btn = green_button(bottom, "Create session", self._create, width=150)
        self.create_btn.pack(side="right")
        outline_button(bottom, "Cancel", lambda: self.go("home"), width=100).pack(side="right", padx=10)
        self.note = text(bottom, "", 12, color=MUTED, wraplength=430)
        self.note.pack(side="left")
        self.msg = MessageBox(b)

        # right panel: preview + my next sessions
        text(self.side, "Preview", 16, bold=True).pack(anchor="w", padx=22, pady=(18, 0))
        text(self.side, "How students will see the card", 12, color=MUTED).pack(anchor="w", padx=22)
        self.preview = ctk.CTkFrame(self.side, fg_color="transparent")
        self.preview.pack(anchor="w", padx=22, pady=(10, 0))
        text(self.side, "My next sessions", 16, bold=True).pack(anchor="w", padx=22, pady=(18, 4))
        now = datetime.now().astimezone()
        upcoming = [s for s in sessions if s["end_time"] > now][:4]
        for s in upcoming:
            text(self.side, f"{fmt_day(s['start_time'])} {local(s['start_time']):%H:%M} · {s['experiment']}",
                 12, color=MUTED, wraplength=290).pack(anchor="w", padx=22, pady=1)
        if not upcoming:
            text(self.side, "No sessions planned yet.", 12, color=MUTED).pack(anchor="w", padx=22)
        self.year.set("All")
        self._template_changed()
        self._time_changed()

    def _period(self):
        try:
            return parse_period(self.date.get(), self.start.get(), self.end.get())
        except AppError:
            return None

    def _template_changed(self) -> None:
        t = self.templates.get(self.template.get())
        if t is None:
            return

        def done(materials: list[dict]) -> None:
            # the template only fills the list; the instructor can change it below
            self.rows = [{"asset_id": m["asset_id"], "name": m["name"], "category": m["category"],
                          "unit": m["unit"], "qty": fmt_qty(m["qty"]), "status": m.get("status", "ACTIVE")}
                         for m in materials if not is_bench(m["name"])]
            self._load_avail()
        self.app.run_task(lambda: self.app.reservations.template_materials(t["template_id"]),
                          done, self.failed, owner=self)

    def _load_avail(self) -> None:
        """How much of every item is free at the chosen time (one query)."""
        self._draw_rows()
        period = self._period()
        ids = [r["asset_id"] for r in self.rows]
        if period is None or not ids:
            return

        def done(avail) -> None:
            if self._period() == period:
                self.avail = avail
                self._check_rows()
        self.app.run_task(lambda: self.app.reservations.availability(ids, *period), done,
                          lambda _e: None, owner=self)

    def _draw_rows(self) -> None:
        box = self.mat_box
        for w in box.winfo_children():
            w.destroy()
        for col, title in enumerate(("Item", "Per student", "Available then", "")):
            text(box, title, 12, bold=True, color=MUTED).grid(row=0, column=col, sticky="w",
                                                             padx=(10 if col == 0 else 0, 8), pady=(0, 2))
        ctk.CTkFrame(box, fg_color=BORDER, height=1, corner_radius=0).grid(row=1, column=0, columnspan=4,
                                                                          sticky="ew")
        self.status_labels = {}
        for i, r in enumerate(self.rows):
            base = 2 + i * 2
            names = ctk.CTkFrame(box, fg_color="transparent")
            names.grid(row=base, column=0, sticky="w", padx=10, pady=3)
            text(names, short(r["name"], 20), 13, bold=True, height=18).pack(anchor="w")
            kind = "Device · 1 per session" if r["category"] == "DEVICE" else r["category"].title()
            text(names, kind, 11, color=MUTED, height=14).pack(anchor="w")
            qty = ctk.CTkEntry(box, width=72, height=30, corner_radius=15, border_width=0, fg_color=FIELD,
                               text_color=TEXT, font=font(13), justify="center")
            qty.insert(0, r["qty"] + (" ml" if r["unit"] == "ML" else ""))
            qty.grid(row=base, column=1, sticky="w", padx=(0, 16))
            qty.bind("<KeyRelease>", lambda _e, r=r, q=qty: self._qty_changed(r, q), add="+")
            status = text(box, "…", 12, bold=True, color=MUTED, width=140)
            status.grid(row=base, column=2, sticky="w")
            self.status_labels[r["asset_id"]] = status
            ctk.CTkButton(box, text="", image=icon("trash", MUTED, 15), width=30, height=28,
                          fg_color="transparent", hover_color=FIELD, corner_radius=14,
                          command=lambda r=r: self._remove(r)).grid(row=base, column=3, padx=(6, 4))
            ctk.CTkFrame(box, fg_color=FIELD, height=1, corner_radius=0).grid(row=base + 1, column=0,
                                                                             columnspan=4, sticky="ew")
        if not self.rows:
            text(box, "No materials. Choose a template or press + Add item.", 12,
                 color=MUTED).grid(row=2, column=0, columnspan=4, sticky="w", padx=10, pady=8)
        self._check_rows()

    def _qty_changed(self, r: dict, entry) -> None:
        r["qty"] = entry.get().replace("ml", "").strip()
        self._check_rows()

    def _remove(self, r: dict) -> None:
        self.rows.remove(r)
        self._draw_rows()

    def _add_menu(self, event=None) -> None:
        BookingPage._add_menu(self, event)      # the same rounded "+ Add item" list as on Bookings

    def _add(self, a: dict) -> None:
        if any(r["asset_id"] == a["asset_id"] for r in self.rows):
            return
        self.rows.append({"asset_id": a["asset_id"], "name": a["name"], "category": a["category"],
                          "unit": a["unit"], "qty": "1", "status": a.get("status", "ACTIVE")})
        self._load_avail()

    def _check_rows(self) -> None:
        """✓ / ✕ per item: glassware + chemicals are needed once PER STUDENT (= per bench),
        a device once per session. Create stays red while something is missing."""
        self.problems = []
        n = max(len(self.selected), 1)
        period = self._period()
        for r in self.rows:
            label = self.status_labels.get(r["asset_id"])
            if label is None:
                continue
            st = r.get("status", "ACTIVE")
            if st != "ACTIVE":
                word = {"MAINTENANCE": "under maintenance", "FAULTY": "faulty"}.get(st, st.lower())
                label.configure(text=f"✕ {word}", text_color=CORAL)
                self.problems.append(f"{r['name']} is {word}. Remove it from the list.")
                continue
            try:
                want = float(r["qty"].replace(",", "."))
            except ValueError:
                want = -1
            if want <= 0 or (r["unit"] == "PIECE" and want != int(want)):
                label.configure(text="✕ enter a quantity", text_color=CORAL)
                self.problems.append(f"{r['name']}: enter a valid quantity.")
                continue
            if period is None or r["asset_id"] not in self.avail:
                label.configure(text="…", text_color=MUTED)
                continue
            have = max(self.avail[r["asset_id"]], 0)
            unit = "ml" if r["unit"] == "ML" else "pcs"
            if r["category"] == "DEVICE":
                ok = have >= want
                label.configure(text="✓ free at that time" if ok else "✕ busy at that time",
                                text_color=MOSS if ok else CORAL)
                if not ok:
                    self.problems.append(f"{r['name']} is already booked at that time.")
            else:
                need = want * n
                ok = have >= need
                label.configure(text=f"{'✓' if ok else '✕'} {fmt_qty(have)} {unit} (need {fmt_qty(need)})",
                                text_color=MOSS if ok else CORAL)
                if not ok:
                    self.problems.append(f"{r['name']}: {n} students need {fmt_qty(need)} {unit}, "
                                         f"only {fmt_qty(have)} {unit} available then.")
        self._update_preview()

    def _time_changed(self) -> None:
        period = self._period()
        if period is None:
            self.bench_note.configure(text="Enter a date (DD/MM/YYYY) and times (HH:MM) to see free benches.")
            return

        def done(free: list[dict]) -> None:
            free_ids = {f["asset_id"] for f in free}
            self.busy_ids = {b["asset_id"] for b in self.benches} - free_ids
            if not self.selected:                    # first time: select every free bench
                self.selected = set(free_ids)
            self.selected -= self.busy_ids
            self._paint_benches()
            self._load_avail()
        self.app.run_task(lambda: self.app.reservations.free_benches(*period), done, self.failed, owner=self)

    def _paint_benches(self) -> None:
        for w in self.bench_row.winfo_children():
            w.destroy()
        for i, b in enumerate(self.benches):
            aid = b["asset_id"]
            state = "busy" if aid in self.busy_ids else ("selected" if aid in self.selected else "free")
            cmd = None if state == "busy" else (lambda a=aid: self._toggle(a))
            bench_tile(self.bench_row, b["name"], state, cmd, width=64).grid(row=i // 6, column=i % 6,
                                                                              padx=(0, 6), pady=(0, 6))
        n = len(self.selected)
        self.bench_title.winfo_children()[1].configure(text=f" · {n} selected = {n} place{'s' if n != 1 else ''}")
        busy = [b["name"].replace("Lab ", "") for b in self.benches if b["asset_id"] in self.busy_ids]
        self.bench_note.configure(text=(f"{', '.join(busy)} {'is' if len(busy) == 1 else 'are'} booked by "
                                        "someone else at this time.") if busy else
                                  "Click a bench to add it to or remove it from the session.")
        self._update_preview()

    def _toggle(self, asset_id: int) -> None:
        self.selected.symmetric_difference_update({asset_id})
        self._paint_benches()
        self._check_rows()          # "need" = quantity x number of benches

    def _update_note(self) -> None:
        y = self.year.get()
        who = "Undergraduates of every class year" if y == "All" else f"Undergraduates of class year {y}"
        problems = getattr(self, "problems", [])
        period = self._period()
        if period is not None and period[0] < datetime.now().astimezone():
            problems = ["This time is in the past. Please choose a later date or time."] + problems
        if problems:
            self.note.configure(text=problems[0], text_color=CORAL)
        else:
            self.note.configure(text=f"{who} will see this session and can ask to join.", text_color=MUTED)
        self.create_btn.configure(state="disabled" if problems else "normal",
                                  fg_color=CORAL if problems else MOSS, text_color_disabled=WHITE)

    def _update_preview(self) -> None:
        self._update_note()
        for w in self.preview.winfo_children():
            w.destroy()
        name = self.template.get()
        period = self._period()
        sub = fmt_when(*period) if period else "Date / time"
        card = HomeCard(self.preview, name, sub, size="grid", star=(False, lambda: False))
        card.line(short(name, card.chars), 10, bold=True)
        card.line(short(self.user["full_name"], card.chars + 4), 10, color=MUTED)
        n = len(self.selected)
        card.benches(0, n)
        mats = [(r["name"], r["qty"] + (" ml" if r["unit"] == "ML" else "")) for r in self.rows
                if r["category"] != "DEVICE"]
        card.materials(mats, 2)
        card.finish((f"{n} bench{'es' if n != 1 else ''} free", MOSS if n else CORAL),
                    [("Join", lambda: None, False)])
        card.pack()

    def _create(self) -> None:
        self.msg.hide()
        try:
            start, end = parse_period(self.date.get(), self.start.get(), self.end.get())
        except AppError as exc:
            self.msg.show(str(exc), "error")
            return
        t = self.templates.get(self.template.get())
        year = None if self.year.get() == "All" else int(self.year.get())
        benches = sorted(self.selected)
        self.create_btn.configure(state="disabled", text="Creating…")

        def ok(_r) -> None:
            self.app.invalidate_home()
            self.app.show_tab("sessions", message=(
                f"Lab session created: {t['name']} · {fmt_when(start, end)} · {len(benches)} benches. "
                "Students can now see it and ask to join.", "success"))

        def fail(exc: Exception) -> None:
            self.create_btn.configure(state="normal", text="Create session")
            self.msg.show(str(exc), "error")
        self.app.run_task(lambda: self.app.reservations.create_session(
            self.user, t and t["template_id"], start, end, self.room.get(), self.group.get(), year, benches,
            materials=[dict(r) for r in self.rows]),
            ok, fail, owner=self)


# ---------------------------------------------------------------------
# Approvals — INSTRUCTOR: join requests per lab session, Approve all, attendance list (FR-06)
# ---------------------------------------------------------------------
class ApprovalsPage(StepPage):
    tab = "approvals"
    window_title = "Approvals"

    def build(self, session_id: Optional[int] = None, reservation_id: Optional[int] = None,
              message: Optional[tuple] = None, **_):
        self.header("Approvals")
        if message:
            self.toast(*message)
        self.want, self.want_reservation = session_id, reservation_id
        self.left, self.right = self.two_panels(left_width=340)
        self.chips = ChipTabs(self.left, [("waiting", "Waiting"), ("all", "All sessions")], self._filter, "waiting")
        self.chips.pack(anchor="w", padx=18, pady=(16, 10))
        self.rows = ctk.CTkFrame(self.left, fg_color="transparent")
        self.rows.pack(fill="both", expand=True)
        self.detail = ctk.CTkFrame(self.right, fg_color="transparent")
        self.detail.pack(fill="both", expand=True, padx=26, pady=20)
        text(self.detail, "Loading…", 13, color=MUTED).pack(anchor="w")
        self.selected: Optional[dict] = None
        self.cached_task(("approvals", self.user["user_id"]),
                         lambda: self.app.reservations.approvals_overview(self.user), self._loaded)

    def _loaded(self, sessions: list[dict]) -> None:
        if self.selected:                            # redraw with fresh data: keep the open session
            self.want = self.selected["session_id"]
        self.sessions = sessions
        pick = next((s for s in sessions if s["session_id"] == self.want
                     or (self.want_reservation and self.want_reservation in s["pending_ids"])), None)
        waiting = [s for s in sessions if s["pending"]]
        pick = pick or next(iter(waiting), None) or next(iter(sessions), None)
        self.chips.select("waiting" if pick is not None and pick["pending"] else "all")
        self.selected = pick
        self._filter(self.chips.active)
        if pick:
            self._select(pick)
        else:
            for w in self.detail.winfo_children():
                w.destroy()
            text(self.detail, "You have no lab sessions yet. Create one in Lab Sessions.", 14,
                 color=MUTED).pack(anchor="w")

    def _filter(self, key: str) -> None:
        for w in self.rows.winfo_children():
            w.destroy()
        shown = [s for s in self.sessions if s["pending"]] if key == "waiting" else self.sessions
        self.row_widgets = {}
        for s in shown:
            row = ctk.CTkFrame(self.rows, fg_color=WHITE, corner_radius=0, height=74, cursor="hand2")
            row.pack(fill="x", padx=1)
            row.pack_propagate(False)
            bar = ctk.CTkFrame(row, fg_color=MOSS, width=4, corner_radius=0)
            count_badge(row, s["pending"]).pack(side="right", padx=16)
            names = ctk.CTkFrame(row, fg_color="transparent")
            names.pack(side="left", padx=(18, 4), pady=12)
            text(names, short(s["experiment"], 30), 15, bold=True, height=22).pack(anchor="w")
            text(names, f"{when_range(s)} · {short_room(s.get('room'))}".strip(" ·"), 13, color=MUTED,
                 height=18).pack(anchor="w")
            ctk.CTkFrame(self.rows, fg_color=FIELD, height=1, corner_radius=0).pack(fill="x", padx=1)
            bind_all(row, "<Button-1>", lambda _e, s=s: self._select(s))
            self.row_widgets[s["session_id"]] = (row, bar, names)
        if not shown:
            text(self.rows, "No requests are waiting. 🎉" if key == "waiting" else "No sessions.", 13,
                 color=MUTED).pack(anchor="w", padx=20, pady=10)
        self._paint_rows()

    def _paint_rows(self) -> None:
        for sid, (row, bar, names) in self.row_widgets.items():
            on = self.selected is not None and sid == self.selected["session_id"]
            row.configure(fg_color=LGREEN if on else WHITE)
            if on:
                bar.pack(side="left", fill="y", before=names)
            else:
                bar.pack_forget()

    def _select(self, s: dict) -> None:
        self.selected = s
        self._paint_rows()
        for w in self.detail.winfo_children():
            w.destroy()
        text(self.detail, "Loading…", 13, color=MUTED).pack(anchor="w")
        self.cached_task(("roster", s["session_id"]),
                         lambda: self.app.reservations.session_roster(s["session_id"]),
                         lambda r: self._show(s, r))

    def _show(self, s: dict, roster: dict) -> None:
        if self.selected is not s:
            return
        for w in self.detail.winfo_children():
            w.destroy()
        self.roster = roster
        members = roster["members"]
        pending = [m for m in members if m["status"] == "PENDING_APPROVAL"]
        approved = [m for m in members if m["status"] != "PENDING_APPROVAL"]
        text(self.detail, s["experiment"], 21, bold=True).pack(anchor="w")
        info = " · ".join(x for x in (when_range(s), s.get("room"), s.get("target_group")) if x)
        text(self.detail, info, 13, color=MUTED).pack(anchor="w")

        bar = ctk.CTkFrame(self.detail, fg_color="transparent")
        bar.pack(fill="x", pady=(14, 10))
        free = roster["free_benches"]
        for label, color in ((f"{len(pending)} waiting", AMBER), (f"{len(approved)} approved", MOSS),
                             (f"{free} bench{'es' if free != 1 else ''} free", SKY)):
            tag_chip(bar, label, color).pack(side="left", padx=(0, 8))
        self.approve_btn = green_button(bar, "Approve all", self._approve_checked, width=150)
        self.approve_btn.pack(side="right")
        outline_button(bar, " Attendance list", lambda: self._attendance(s), image=icon("print", TEXT, 16),
                       width=160).pack(side="right", padx=10)

        table = ctk.CTkFrame(self.detail, fg_color="transparent")
        table.pack(fill="x")
        table.grid_columnconfigure(3, weight=1)
        for col, title in enumerate(("", "Student", "Student no", "E-mail", "Bench", "")):
            text(table, title, 13, bold=True, color=MUTED).grid(row=0, column=col, sticky="w", padx=(0, 14),
                                                               pady=(0, 6))
        ctk.CTkFrame(table, fg_color=BORDER, height=1, corner_radius=0).grid(row=1, column=0, columnspan=6,
                                                                            sticky="ew")
        self.checks: dict[int, ctk.CTkCheckBox] = {}
        for i, m in enumerate(members):
            r = 2 + i * 2
            if m["status"] == "PENDING_APPROVAL":
                cb = ctk.CTkCheckBox(table, text="", width=24, checkbox_width=20, checkbox_height=20,
                                     corner_radius=5, border_width=2, fg_color=SKY, hover_color=SKY,
                                     command=self._count)
                cb.select()
                self.checks[m["reservation_id"]] = cb
            else:
                cb = ctk.CTkCheckBox(table, text="", width=24, checkbox_width=20, checkbox_height=20,
                                     corner_radius=5, border_width=2, state="disabled")
            cb.grid(row=r, column=0, sticky="w", padx=(10, 6), pady=10)
            who = ctk.CTkFrame(table, fg_color="transparent")
            who.grid(row=r, column=1, sticky="w", padx=(0, 14))
            av = ctk.CTkFrame(who, fg_color=tint(SKY, 0.3, WHITE), corner_radius=15, width=30, height=30)
            av.pack(side="left")
            av.pack_propagate(False)
            ctk.CTkLabel(av, text=initials(m["full_name"]), font=font(10, bold=True), text_color="#1F6E96").place(
                relx=0.5, rely=0.5, anchor="center")
            text(who, short(m["full_name"], 20), 14, bold=True).pack(side="left", padx=(8, 0))
            text(table, m["school_no"] or "", 14).grid(row=r, column=2, sticky="w", padx=(0, 14))
            text(table, short(m["email"], 30), 12, color=MUTED).grid(row=r, column=3, sticky="w", padx=(0, 14))
            text(table, (m["bench"] or "—").replace("Lab ", ""), 14).grid(row=r, column=4, sticky="w",
                                                                         padx=(0, 14))
            act = ctk.CTkFrame(table, fg_color="transparent")
            act.grid(row=r, column=5, sticky="e", padx=(0, 6))
            if m["status"] == "PENDING_APPROVAL":
                small_button(act, "Reject", lambda m=m: self._decide([m], False), outline=True, width=80).pack(
                    side="left", padx=(0, 6))
                small_button(act, "Approve", lambda m=m: self._decide([m], True), width=90).pack(side="left")
                for b in act.winfo_children():
                    b.configure(height=32, corner_radius=16, font=font(13, bold=True))
            else:
                label, color = RES_STATUS.get(m["status"], (m["status"], MUTED))
                tag_chip(act, label, color).pack(side="left")
            ctk.CTkFrame(table, fg_color=FIELD, height=1, corner_radius=0).grid(row=r + 1, column=0, columnspan=6,
                                                                               sticky="ew")
        if not members:
            text(table, "No student has asked to join this session yet.", 13, color=MUTED).grid(
                row=2, column=0, columnspan=6, sticky="w", padx=10, pady=12)
        text(self.detail, "Approving checks the bench and the stock again (BR-06). The student gets an Inbox "
                          "message and a reminder 1 hour before.", 12, color=MUTED, wraplength=640).pack(
            anchor="w", pady=(12, 0))
        self._count()

    def _count(self) -> None:
        n = sum(1 for cb in self.checks.values() if cb.get())
        everyone = n == len(self.checks)
        self.approve_btn.configure(text=f"Approve {'all ' if everyone else ''}({n})" if n else "Approve all",
                                   state="normal" if n else "disabled", fg_color=MOSS if n else "#A9C29C")

    def _approve_checked(self) -> None:
        ids = [rid for rid, cb in self.checks.items() if cb.get()]
        members = [m for m in self.roster["members"] if m["reservation_id"] in ids]
        self._decide(members, True)

    def _decide(self, members: list[dict], approve: bool) -> None:
        s = self.selected
        ids = [m["reservation_id"] for m in members]
        logic = self.app.reservations
        work = (lambda: logic.approve_many(self.user, ids)) if approve else \
            (lambda: self.app.home_service.reject(self.user, ids[0]))
        if len(members) == 1:
            done_text = f"{members[0]['full_name']}'s request was {'approved' if approve else 'rejected'}."
        else:
            done_text = f"{len(members)} requests were approved for {s['experiment']}."
        self.approve_btn.configure(state="disabled")

        def ok(_r) -> None:
            self.app.invalidate_home()
            self.app.refresh_badges()
            self.app.show_tab("approvals", session_id=s["session_id"], message=(done_text, "success"))
        self.app.run_task(work, ok, lambda e: (self.failed(e), self._count()), owner=self)

    def _attendance(self, s: dict) -> None:
        """Printable attendance list (yoklama): opens in the browser -> Print / Save as PDF."""
        html = self.app.reservations.attendance_html(s, self.roster["members"])
        path = Path(tempfile.gettempdir()) / f"attendance_session_{s['session_id']}.html"
        try:
            path.write_text(html, encoding="utf-8")
            webbrowser.open(path.as_uri())
            self.toast(f"Attendance list opened in your browser ({path.name}). Use Print / Save as PDF.", "info")
        except OSError as exc:
            self.failed(exc)


# ---------------------------------------------------------------------
# Inbox — Gmail style: message list on the left, the open message on the right
# ---------------------------------------------------------------------
INBOX_TYPES = {   # type -> (pill text, colour, chip)
    "SESSION_REMINDER": ("Reminder", AMBER, "reminders"),
    "REGISTRATION_CONFIRMED": ("Approved", MOSS, "approvals"),
    "REQUEST_REJECTED": ("Rejected", CORAL, "approvals"),
    "REQUEST_RECEIVED": ("Request", SKY, "approvals"),
    "JOIN_REQUEST": ("New request", PINK, "approvals"),
}


INBOX_TEXT = {AMBER: "#8A6000", SKY: "#1C6FA0", PINK: "#A12C89", CORAL: "#B8402F"}  # darker text on the tint


class InboxPage(StepPage):
    """In-app e-mails (notifications from database.py v2.3)."""
    tab = "inbox"
    window_title = "Inbox"

    def build(self, **_):
        self.header("Inbox")
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", pady=(4, 12))
        search = ctk.CTkFrame(bar, fg_color=WHITE, corner_radius=18, border_width=1, border_color=BORDER,
                              width=340, height=36)
        search.pack(side="left", padx=(0, 14))
        search.pack_propagate(False)
        ctk.CTkLabel(search, text="", image=icon("search", MUTED, 15)).pack(side="left", padx=(14, 4))
        self.search = ctk.CTkEntry(search, placeholder_text="Search messages", border_width=0, fg_color=WHITE,
                                   text_color=TEXT, placeholder_text_color="#8A8A8A", font=font(13), height=28)
        self.search.pack(side="left", fill="x", expand=True, padx=(0, 14))
        self.search.bind("<KeyRelease>", lambda _e: self._fill())
        self.chips = ChipTabs(bar, [("all", "All"), ("unread", "Unread"), ("reminders", "Reminders"),
                                    ("approvals", "Approvals")], lambda _k: self._fill(), "all")
        self.chips.pack(side="left")
        link(bar, "Mark all as read", self._mark_all, size=13, underline=False).pack(side="right")

        box = panel(self)
        box.pack(fill="both", expand=True)
        box.grid_columnconfigure(2, weight=1)
        box.grid_rowconfigure(0, weight=1, minsize=520)
        self.list = ctk.CTkFrame(box, fg_color="transparent", width=390)
        self.list.grid(row=0, column=0, sticky="nsw", pady=12)
        self.list.pack_propagate(False)
        ctk.CTkFrame(box, fg_color=BORDER, width=2, corner_radius=0).grid(row=0, column=1, sticky="ns")
        self.reader = ctk.CTkFrame(box, fg_color="transparent")
        self.reader.grid(row=0, column=2, sticky="nsew", padx=30, pady=24)
        self.messages: list[dict] = []
        self.open_id: Optional[int] = None
        text(self.list, "Loading…", 13, color=MUTED).pack(anchor="w", padx=20)
        self.cached_task(("inbox", self.user["user_id"]),
                         lambda: self.app.home_service.inbox(self.user), self._loaded)

    def _loaded(self, messages: list[dict]) -> None:
        self.messages = messages
        for w in self.reader.winfo_children():       # a redraw with fresh data starts clean
            w.destroy()
        self._fill()
        # keep the open message when fresh data arrives, otherwise open the newest one
        first = next((m for m in messages if m["notification_id"] == self.open_id), None) \
            or next(iter(messages), None)
        if first:
            self._open(first)
        else:
            text(self.reader, "Your inbox is empty.", 14, color=MUTED).pack(anchor="w")
            if self.user["role"] == "GRAD":
                text(self.reader, "Messages are sent for lab-session requests. Graduate bookings are approved "
                                  "at once, so they do not send messages yet.", 12, color=MUTED,
                     wraplength=420).pack(anchor="w", pady=(6, 0))

    def _fill(self) -> None:
        for w in self.list.winfo_children():
            w.destroy()
        unread = sum(1 for m in self.messages if not m["is_read"])
        self.chips.rename("unread", f"Unread · {unread}" if unread else "Unread")
        words = self.search.get().lower().split()
        key = self.chips.active
        shown = []
        for m in self.messages:
            if any(w not in f"{m['title']} {m['body']}".lower() for w in words):
                continue
            if key == "unread" and m["is_read"]:
                continue
            if key in ("reminders", "approvals") and INBOX_TYPES.get(m["type"], ("", "", ""))[2] != key:
                continue
            shown.append(m)
        self.row_widgets = {}
        for m in shown[:40]:
            self._row(m)
        if not shown:
            text(self.list, "No messages here.", 13, color=MUTED).pack(anchor="w", padx=20, pady=8)

    def _row(self, m: dict) -> None:
        on = m["notification_id"] == self.open_id
        row = ctk.CTkFrame(self.list, fg_color=LGREEN if on else WHITE, corner_radius=0, height=96,
                           cursor="hand2")
        row.pack(fill="x")
        row.pack_propagate(False)
        if on:   # green bars on both sides: this is the mail shown on the right
            ctk.CTkFrame(row, fg_color=MOSS, width=4, corner_radius=0).pack(side="left", fill="y")
            ctk.CTkFrame(row, fg_color=MOSS, width=4, corner_radius=0).pack(side="right", fill="y")
        dot = ctk.CTkFrame(row, fg_color="transparent", width=22)
        dot.pack(side="left", fill="y", padx=(12, 0))
        label, color, _chip = INBOX_TYPES.get(m["type"], (m["type"].replace("_", " ").title(), MUTED, ""))
        if not m["is_read"]:   # unread dot, in the same colour as the type label
            ctk.CTkLabel(dot, text="", image=icon("dot", color, 10), width=14).pack(pady=(14, 0))
        inner = ctk.CTkFrame(row, fg_color="transparent")
        inner.pack(side="left", fill="both", expand=True, padx=(4, 18), pady=10)
        bold = not m["is_read"]
        top = ctk.CTkFrame(inner, fg_color="transparent")
        top.pack(fill="x")
        ctk.CTkLabel(top, text=label, font=font(11, bold=True), text_color=INBOX_TEXT.get(color, color), height=20,
                     fg_color=tint(color, 0.16, WHITE), corner_radius=10).pack(side="left", ipadx=8)
        text(top, "Smart Lab", 12, color=MUTED, height=20).pack(side="left", padx=(8, 0))
        when = local(m["deliver_at"])
        stamp = f"{when:%H:%M}" if fmt_day(when) == "Today" else when.strftime("%a %d/%m")
        text(top, stamp, 12, bold=bold, color=TEXT if bold else MUTED, height=20).pack(side="right")
        text(inner, short(m["title"], 44), 14, bold=True, height=22).pack(anchor="w", pady=(4, 0))
        preview = " ".join(line for line in m["body"].split("\n")[1:] if line.strip())
        text(inner, short(preview, 54), 12, color=MUTED, height=18).pack(anchor="w")
        ctk.CTkFrame(self.list, fg_color=FIELD, height=1, corner_radius=0).pack(fill="x")
        bind_all(row, "<Button-1>", lambda _e: self._open(m))

    def _open(self, m: dict) -> None:
        self.open_id = m["notification_id"]
        if not m["is_read"]:
            m["is_read"] = True
            self.app.run_task(lambda: self.app.home_service.mark_read(self.user, m["notification_id"]),
                              lambda _r: self.app.refresh_badges(), lambda _e: None)
        self._fill()
        for w in self.reader.winfo_children():
            w.destroy()
        r = self.reader
        # Gmail-like: big subject + type label next to it, sender line, body indented under the name
        top = ctk.CTkFrame(r, fg_color="transparent")
        top.pack(fill="x", padx=(52, 0))
        label, color, _chip = INBOX_TYPES.get(m["type"], (m["type"].title(), MUTED, ""))
        text(top, m["title"], 22, wraplength=520).pack(side="left")
        ctk.CTkLabel(top, text=label, font=font(11, bold=True), text_color=INBOX_TEXT.get(color, color),
                     height=22, fg_color=tint(color, 0.16, WHITE), corner_radius=6).pack(
            side="left", padx=(12, 0), ipadx=6)
        sender = ctk.CTkFrame(r, fg_color="transparent")
        sender.pack(fill="x", pady=(18, 0))
        av = ctk.CTkFrame(sender, fg_color=LGREEN, corner_radius=20, width=40, height=40)
        av.pack(side="left")
        av.pack_propagate(False)
        ctk.CTkLabel(av, text="", image=icon("flask", MOSS, 20)).place(relx=0.5, rely=0.5, anchor="center")
        names = ctk.CTkFrame(sender, fg_color="transparent")
        names.pack(side="left", padx=10)
        line = ctk.CTkFrame(names, fg_color="transparent")
        line.pack(anchor="w")
        text(line, "Smart Lab", 14, bold=True).pack(side="left")
        text(line, "  <no-reply@smartlab>", 12, color=MUTED).pack(side="left")
        text(names, f"to {m.get('recipient_email') or 'me'}", 12, color=MUTED).pack(anchor="w")
        when = local(m["deliver_at"])
        text(sender, f"{when:%a %d %b %Y, %H:%M}", 12, color=MUTED).pack(side="right", anchor="n")
        # body like an HTML e-mail: grey backdrop, white card, logo, grey intro box, detail list
        backdrop = ctk.CTkFrame(self.reader, fg_color="#F4F5F3", corner_radius=10)
        backdrop.pack(fill="x", padx=(52, 0), pady=(18, 0))
        r = ctk.CTkFrame(backdrop, fg_color=WHITE, corner_radius=10)
        r.pack(fill="x", padx=40, pady=22)
        brand = ctk.CTkFrame(r, fg_color="transparent")
        brand.pack(anchor="w", padx=30, pady=(26, 14))
        logo = ctk.CTkFrame(brand, fg_color=MOSS, corner_radius=8, width=44, height=44)
        logo.pack(side="left")
        logo.pack_propagate(False)
        ctk.CTkLabel(logo, text="", image=icon("flask", WHITE, 24)).place(relx=0.5, rely=0.5, anchor="center")
        text(brand, "Smart Lab", 20, bold=True).pack(side="left", padx=(12, 0))
        intro, details, outro = [], [], []
        for para in m["body"].split("\n"):
            if not para.strip():
                continue
            head, sep, rest = para.partition(": ")
            if sep and len(head) < 16 and head[:1].isupper():         # "Room: Chemistry Lab A"
                details.append((head, rest))
            else:
                (outro if details else intro).append(para)
        if intro:
            box = ctk.CTkFrame(r, fg_color="#F3F4F2", corner_radius=8)
            box.pack(fill="x", padx=30)
            text(box, intro[0], 15, bold=True, wraplength=470).pack(anchor="w", padx=20, pady=(16, 4))
            for para in intro[1:]:
                text(box, para, 14, color="#4A4A4A", wraplength=470).pack(anchor="w", padx=20, pady=(4, 0))
            ctk.CTkFrame(box, fg_color="transparent", height=14).pack()
        if details:
            lst = ctk.CTkFrame(r, fg_color="transparent")
            lst.pack(fill="x", padx=36, pady=(16, 0))
            for head, rest in details:
                p = ctk.CTkFrame(lst, fg_color="transparent")
                p.pack(anchor="w", pady=2)
                text(p, "•", 14).pack(side="left", padx=(0, 10))
                text(p, head + ":", 14, bold=True).pack(side="left")
                text(p, " " + rest, 14).pack(side="left")
        for para in outro:
            text(r, para, 14, color=MUTED, wraplength=470).pack(anchor="w", padx=30, pady=(14, 0))
        buttons = ctk.CTkFrame(r, fg_color="transparent")
        buttons.pack(anchor="w", padx=30, pady=(18, 26))
        role = self.user["role"]
        if m.get("reservation_id") and role == "UNDERGRAD":
            green_button(buttons, "Open in Lab Sessions",
                         lambda: self.go("sessions", reservation_id=m["reservation_id"]), width=180).pack(side="left")
        elif m.get("reservation_id") and role == "INSTRUCTOR":
            green_button(buttons, "Open in Approvals",
                         lambda: self.go("approvals", reservation_id=m["reservation_id"]), width=170).pack(side="left")

    def _mark_all(self) -> None:
        def done(_r) -> None:
            for m in self.messages:
                m["is_read"] = True
            self._fill()
            self.app.refresh_badges()
        self.app.run_task(lambda: self.app.home_service.mark_all_read(self.user), done, self.failed, owner=self)


# =====================================================================
# 9d) SMALL POP-UP WINDOWS  (restock, confirm)
# =====================================================================
class Dialog(ctk.CTkToplevel):
    """White pop-up in the middle of the app window. Fill self.body; buttons at the bottom."""

    def __init__(self, app: "SmartLabApp", title: str, width: int = 440):
        super().__init__(app, fg_color=WHITE)
        self.app = app
        self.title(title)
        self.resizable(False, False)
        self.transient(app)
        ctk.CTkLabel(self, text=title, font=font(17, bold=True), text_color=TEXT).pack(
            anchor="w", padx=22, pady=(18, 6))
        self.body = ctk.CTkFrame(self, fg_color="transparent", width=width - 44)
        self.body.pack(fill="x", padx=22)
        self.msg = MessageBox(self.body)
        self.buttons = ctk.CTkFrame(self, fg_color="transparent")
        self.buttons.pack(fill="x", padx=22, pady=(14, 18))
        self.after(10, lambda: self._center(width))
        self.after(150, self._grab)

    def _center(self, width: int) -> None:
        self.update_idletasks()
        h = self.winfo_reqheight()
        x = self.app.winfo_rootx() + (self.app.winfo_width() - width) // 2
        y = self.app.winfo_rooty() + max(40, (self.app.winfo_height() - h) // 3)
        self.geometry(f"{width}x{h}+{x}+{y}")

    def _grab(self) -> None:
        try:
            self.grab_set()
            self.focus_force()
        except tk.TclError:
            pass

    def add_buttons(self, ok_text: str, on_ok: Callable) -> ctk.CTkButton:
        ok = ctk.CTkButton(self.buttons, text=ok_text, command=on_ok, height=36, corner_radius=18,
                           fg_color=MOSS, hover_color=MOSS_HOVER, font=font(13, bold=True), width=130)
        ok.pack(side="right")
        ctk.CTkButton(self.buttons, text="Cancel", command=self.destroy, height=36, corner_radius=18,
                      fg_color=WHITE, hover_color=FIELD, border_width=1, border_color=BORDER,
                      text_color=TEXT, font=font(13, bold=True), width=100).pack(side="right", padx=8)
        return ok


class ConfirmDialog(Dialog):
    def __init__(self, app, title: str, text: str, ok_text: str, on_ok: Callable):
        super().__init__(app, title)
        ctk.CTkLabel(self.body, text=text, font=font(13), text_color=TEXT, justify="left",
                     wraplength=390, anchor="w").pack(fill="x")

        def ok():
            self.destroy()
            on_ok()
        self.add_buttons(ok_text, ok)


class RestockDialog(Dialog):
    """Lab Admin adds stock to a low-stock asset (database.py writes a RESTOCKED history row)."""

    def __init__(self, app, asset: dict, on_done: Callable):
        super().__init__(app, "Restock")
        self.asset, self.on_done = asset, on_done
        unit = "ml" if asset.get("unit") == "ML" else "pieces"
        ctk.CTkLabel(self.body, text=f"{asset['name']}  ·  {asset['serial_no']}", font=font(13, bold=True),
                     text_color=TEXT, anchor="w").pack(fill="x")
        ctk.CTkLabel(self.body, text=f"Now: {fmt_qty(asset['current_stock'])} {unit}   ·   critical: "
                                     f"{fmt_qty(asset['critical_threshold'])} {unit}",
                     font=font(12), text_color=MUTED, anchor="w").pack(fill="x", pady=(2, 10))
        self.amount = PillEntry(self.body, f"Amount to add ({unit})", on_enter=self.submit)
        self.amount.pack(fill="x")
        self.ok = self.add_buttons("Add to stock", self.submit)

    def submit(self) -> None:
        self.ok.configure(state="disabled")
        self.app.run_task(lambda: self.app.home_service.restock(self.asset, self.amount.get()),
                          self._ok, self._fail)

    def _ok(self, result) -> None:
        self.destroy()
        self.on_done(result)

    def _fail(self, exc: Exception) -> None:
        if self.winfo_exists():
            self.ok.configure(state="normal")
            self.msg.show(str(exc), "error")
            self._center(440)


class SessionMaterialsDialog(Dialog):
    """Lab Admin Home: what a lab session of this week will use (benches + template materials)."""

    def __init__(self, app, s: dict):
        super().__init__(app, s["experiment"], width=460)
        info = (f"{fmt_when(s['start_time'], s['end_time'])}  ·  {short_room(s.get('room')) or 'Room not set'}\n"
                f"{s['instructor']}  ·  {s['total_benches'] - s['free_benches']} / {s['total_benches']} "
                "benches taken")
        text(self.body, info, 12, color=MUTED).pack(anchor="w", pady=(0, 10))
        text(self.body, "Materials (per student, from the template)", 13, bold=True).pack(anchor="w")
        rows = s.get("materials") or []
        if not rows:
            text(self.body, "This template has no materials.", 12, color=MUTED).pack(anchor="w", pady=4)
        for name, qty in rows:
            r = ctk.CTkFrame(self.body, fg_color="transparent", height=26)
            r.pack(fill="x")
            text(r, name, 12).pack(side="left")
            text(r, qty, 12, bold=True).pack(side="right")
            ctk.CTkFrame(self.body, fg_color=FIELD, height=1, corner_radius=0).pack(fill="x")
        green_button(self.buttons, "Close", self.destroy, width=100, height=36).pack(side="right")
        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Return>", lambda _e: self.destroy())


# =====================================================================
# 9d) USERS  (Lab Admin: every account, add staff, edit, new temporary password)
#     Design: main-menu/users-draft. Students still sign up themselves; staff accounts
#     (instructors, lab admins) are created here. No delete: reservations point to the user.
# =====================================================================
MONO = "Consolas" if sys.platform == "win32" else "DejaVu Sans Mono"
ROLE_LOOK = {"UNDERGRAD": ("Undergrad", SKY), "GRAD": ("Graduate", PINK),
             "INSTRUCTOR": ("Instructor", AMBER), "LAB_ADMIN": ("Lab Admin", CORAL)}
ROLE_BY_LABEL = {label: role for role, (label, _c) in ROLE_LOOK.items()}
USERS_PER_PAGE = 8
LIGHT_MOSS = "#7DA86A"     # "+ Add staff", Prev / Next: a lighter tone of the main green
# selected role tab: (fill, hover, text). "All" stays green; dark text on the light colours.
ROLE_TAB_LOOK = {"all": (MOSS, MOSS_HOVER, WHITE), "UNDERGRAD": (SKY, "#4AA8DA", "#0E3A52"),
                 "GRAD": (PINK, "#CC45AF", WHITE), "INSTRUCTOR": (AMBER, "#DDA200", "#4A3500"),
                 "LAB_ADMIN": (CORAL, "#D03A3F", WHITE)}


def class_text(u: dict) -> str:
    """'3rd year · Fall' for undergraduates, '—' for everyone else."""
    if u.get("role") != "UNDERGRAD" or not u.get("class_year"):
        return "—"
    term = term_label(u.get("semester"))
    return f"{ordinal(u['class_year'])} year" + (f" · {term}" if term else "")


def role_pill(parent, label: str, color: str) -> ctk.CTkFrame:
    """Filled role tag (draft setting "Rol etiketi: Dolu"): light colour background + dot."""
    chip = ctk.CTkFrame(parent, fg_color=tint(color, 0.18, WHITE), corner_radius=11)
    ctk.CTkLabel(chip, text=f" {label}", image=icon("dot", color, 10), compound="left",
                 font=font(11, bold=True), text_color="#222222", height=20).pack(padx=(6, 9), pady=1)
    return chip


def pager_button(parent, label: str, command: Callable, width: int = 70) -> ctk.CTkButton:
    """Prev / Next: same green as the selected role tab (draft setting "Sekme rengi: Yeşil")."""
    return ctk.CTkButton(parent, text=label, command=command, width=width, height=30, corner_radius=15,
                         fg_color=LIGHT_MOSS, hover_color=MOSS, text_color=WHITE,
                         text_color_disabled="#E3EEDC", font=font(12, bold=True))


class UsersPage(StepPage):
    tab = "users"
    window_title = "Users"
    # (title, width in px, how many characters fit)
    COLUMNS = [("", 74, 0), ("Name", 0, 24), ("Role", 112, 0), ("Student / staff no", 0, 14),
               ("E-mail", 0, 26), ("Department", 0, 20), ("Class", 0, 16), ("Phone", 0, 16)]
    # small window (e.g. 1100 px wide): shorter texts so no column is cut off
    NARROW = {1: 20, 3: 10, 4: 19, 5: 11, 6: 10, 7: 11}
    NARROW_TITLES = {3: "Number"}

    def build(self, **_):
        self.header("Users")
        self.users: list[dict] = []
        self.role_filter, self.page_no = "all", 0
        box = panel(self)
        box.configure(corner_radius=24)                    # draft setting "Köşe: 24 px"
        box.pack(fill="both", expand=True, pady=(10, 0))
        inner = ctk.CTkFrame(box, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=22, pady=20)

        # ---- head: "12 users" + saved note + role tabs + Add staff ----------------
        head = ctk.CTkFrame(inner, fg_color="transparent")
        head.pack(fill="x")
        self.count_lbl = text(head, "Loading users…", 16, bold=True, height=26)
        self.count_lbl.pack(side="left")
        self.saved_lbl = ctk.CTkLabel(head, text="", font=font(12, bold=True), text_color=MOSS,
                                      image=None, compound="left")
        self.saved_lbl.pack(side="left", padx=12)
        add = green_button(head, "+ Add staff", self._add, width=120, height=34)
        add.configure(fg_color=LIGHT_MOSS, hover_color=MOSS)      # lighter green than the other buttons
        add.pack(side="right")
        self.tabs_box = ctk.CTkFrame(inner, fg_color="transparent")
        self.tabs_box.pack(fill="x", pady=(12, 0))
        self.tab_buttons: dict[str, ctk.CTkButton] = {}
        seg = ctk.CTkFrame(self.tabs_box, fg_color=FIELD, corner_radius=18, height=38)
        seg.pack(side="left")
        for key in ("all", *ROLE_LOOK):
            b = ctk.CTkButton(seg, text="", height=30, corner_radius=15, width=60, font=font(12, bold=True),
                              command=lambda k=key: self._pick_role(k))
            # 8 px at both ends keeps the pills inside the rounded corners (no square corner)
            b.pack(side="left", padx=(8 if key == "all" else 2, 8 if key == "LAB_ADMIN" else 2), pady=4)
            self.tab_buttons[key] = b

        # ---- filters: name / number / e-mail ---------------------------------------
        filters = ctk.CTkFrame(inner, fg_color="transparent")
        filters.pack(fill="x", pady=(12, 4))
        self.filters = []
        for hint in ("Filter by name", "Filter by number", "Filter by e-mail"):
            e = ctk.CTkEntry(filters, placeholder_text=hint, height=32, corner_radius=16, border_width=1,
                             border_color=BORDER, fg_color=WHITE, text_color=TEXT, font=font(12),
                             placeholder_text_color="#8A8A8A", width=200)
            e.pack(side="left", padx=(0, 8))
            e.bind("<KeyRelease>", lambda _e: self._filter_changed())
            self.filters.append(e)

        # ---- table ------------------------------------------------------------------
        self.table = ctk.CTkFrame(inner, fg_color="transparent")
        self.table.pack(fill="x", pady=(6, 0))
        self.narrow = False
        self.table.bind("<Configure>", lambda e: self._fit(e.width), add="+")
        for col, (_t, width, _n) in enumerate(self.COLUMNS):
            self.table.grid_columnconfigure(col, minsize=width, weight=0 if width else 1)

        # ---- pager ----------------------------------------------------------------------
        pager = ctk.CTkFrame(inner, fg_color="transparent")
        pager.pack(fill="x", pady=(10, 0))
        self.showing = text(pager, "", 12, color=MUTED)
        self.showing.pack(side="left")
        self.next_btn = pager_button(pager, "Next ›", lambda: self._turn(1))
        self.next_btn.pack(side="right")
        self.page_lbl = text(pager, "", 12, bold=True)
        self.page_lbl.pack(side="right", padx=10)
        self.prev_btn = pager_button(pager, "‹ Prev", lambda: self._turn(-1))
        self.prev_btn.pack(side="right")

        note = ctk.CTkFrame(inner, fg_color=LGREEN, corner_radius=10)
        note.pack(fill="x", pady=(16, 0))
        ctk.CTkLabel(note, text="  Students create their own accounts on the sign-up page. "
                                "Staff accounts (instructors, lab admins) are created here.",
                     image=icon("users", DGREEN, 16), compound="left", font=font(12), text_color=DGREEN,
                     anchor="w", justify="left", wraplength=760).pack(fill="x", padx=14, pady=9)
        self._paint_tabs()
        self._load()

    # ---- data -------------------------------------------------------------------------
    def _load(self) -> None:
        self.cached_task(("users",), lambda: self.app.users.users(self.user), self._loaded)

    def _loaded(self, users: list[dict]) -> None:
        if not self.winfo_exists():
            return
        self.users = users
        self._paint_tabs()
        self._draw_table()

    def _reload(self, saved: str) -> None:
        """After a save: load the list again and show a short green note."""
        self.saved_lbl.configure(text=f" {saved}", image=icon("check", MOSS, 15))
        self.after(6000, lambda: self.winfo_exists() and self.saved_lbl.configure(text="", image=None))
        self._load()

    def _matches(self) -> list[dict]:
        name, no, mail = (f.get().strip().lower() for f in self.filters)
        out = []
        for u in self.users:
            if self.role_filter != "all" and u["role"] != self.role_filter:
                continue
            if name and name not in u["full_name"].lower():
                continue
            if no and no not in (u["school_no"] or "").lower():
                continue
            if mail and mail not in (u["email"] or "").lower():
                continue
            out.append(u)
        return out

    # ---- tabs / filters / pages ----------------------------------------------------
    def _paint_tabs(self) -> None:
        counts = {k: sum(1 for u in self.users if u["role"] == k) for k in ROLE_LOOK}
        for key, b in self.tab_buttons.items():
            label = "All" if key == "all" else ROLE_LOOK[key][0]
            n = len(self.users) if key == "all" else counts[key]
            on = key == self.role_filter
            fill, hover, ink = ROLE_TAB_LOOK[key]           # selected tab = the role's own colour
            b.configure(text=f"{label} · {n}", fg_color=fill if on else "transparent",
                        hover_color=hover if on else FIELD_HOVER, text_color=ink if on else TEXT)

    def _pick_role(self, key: str) -> None:
        self.role_filter, self.page_no = key, 0
        self._paint_tabs()
        self._draw_table()

    def _filter_changed(self) -> None:
        self.page_no = 0
        self._draw_table()

    def _turn(self, step: int) -> None:
        self.page_no += step
        self._draw_table()

    # ---- the table -----------------------------------------------------------------
    def _fit(self, width: int) -> None:
        narrow = width / self.table._get_widget_scaling() < 1150
        if narrow != self.narrow:
            self.narrow = narrow
            self._draw_table()

    def _chars(self, col: int) -> int:
        return self.NARROW.get(col, self.COLUMNS[col][2]) if self.narrow else self.COLUMNS[col][2]

    def _draw_table(self) -> None:
        for w in self.table.winfo_children():
            w.destroy()
        rows = self._matches()
        pages = max(1, -(-len(rows) // USERS_PER_PAGE))
        self.page_no = max(0, min(self.page_no, pages - 1))
        first = self.page_no * USERS_PER_PAGE
        shown = rows[first:first + USERS_PER_PAGE]
        self.count_lbl.configure(text=f"{len(self.users)} user{'s' if len(self.users) != 1 else ''}")

        for col, (title, _w, _n) in enumerate(self.COLUMNS):
            title = self.NARROW_TITLES.get(col, title) if self.narrow else title
            text(self.table, title, 14, bold=True, color=TEXT, height=28).grid(
                row=0, column=col, sticky="w", padx=(0, 10))
        ctk.CTkFrame(self.table, fg_color=BORDER, height=1, corner_radius=0).grid(
            row=1, column=0, columnspan=len(self.COLUMNS), sticky="ew")
        if not shown:
            text(self.table, "No users match. Try another filter." if self.users else "Loading users…",
                 13, color=MUTED, height=40).grid(row=2, column=0, columnspan=len(self.COLUMNS), sticky="w")
        me = self.user["user_id"]
        for i, u in enumerate(shown):
            r = 2 + i * 2
            acts = ctk.CTkFrame(self.table, fg_color="transparent")
            acts.grid(row=r, column=0, sticky="w", pady=10)    # draft setting "Satır yüksekliği: 10 px"
            for name, tip, command in (("pencil", "Edit", lambda u=u: self._edit(u)),
                                       ("key", "Reset password", lambda u=u: self._reset(u))):
                ctk.CTkButton(acts, text="", image=icon(name, TEXT, 15), width=30, height=30, corner_radius=15,
                              fg_color=WHITE, hover_color=FIELD, border_width=1, border_color=BORDER,
                              command=command).pack(side="left", padx=(0, 6))
            you = u["user_id"] == me
            name = short(u["full_name"], self._chars(1) - (6 if you else 0)) + ("  (you)" if you else "")
            text(self.table, name, 13, bold=True).grid(row=r, column=1, sticky="w", padx=(0, 10))
            label, color = ROLE_LOOK.get(u["role"], (u["role"], MUTED))
            role_pill(self.table, label, color).grid(row=r, column=2, sticky="w", padx=(0, 10))
            ctk.CTkLabel(self.table, text=u["school_no"] or "", font=font(12, family=MONO), text_color=TEXT,
                         anchor="w").grid(row=r, column=3, sticky="w", padx=(0, 10))
            for col, value in ((4, u["email"]), (5, u["department"]), (6, class_text(u)), (7, u.get("phone"))):
                text(self.table, short(value or "—", self._chars(col)), 12).grid(
                    row=r, column=col, sticky="w", padx=(0, 10))
            ctk.CTkFrame(self.table, fg_color=FIELD, height=1, corner_radius=0).grid(
                row=r + 1, column=0, columnspan=len(self.COLUMNS), sticky="ew")

        if rows:
            self.showing.configure(text=f"Showing {first + 1}–{first + len(shown)} of {len(rows)} users")
        else:
            self.showing.configure(text="Showing 0 users")
        self.page_lbl.configure(text=f"Page {self.page_no + 1} / {pages}")
        self.prev_btn.configure(state="normal" if self.page_no > 0 else "disabled")
        self.next_btn.configure(state="normal" if self.page_no < pages - 1 else "disabled")

    # ---- dialogs -------------------------------------------------------------------------
    def _add(self) -> None:
        UserDialog(self.app, self.user, None, on_done=lambda u: self._reload(f"{u['full_name']} was added."))

    def _edit(self, u: dict) -> None:
        def done(new: dict) -> None:
            if new["user_id"] == self.user["user_id"]:       # the admin edited their own account
                self.app.current_user.update(new)
            self._reload(f"{new['full_name']} was saved.")
        UserDialog(self.app, self.user, u, on_done=done)

    def _reset(self, u: dict) -> None:
        ResetPasswordDialog(self.app, self.user, u,
                            on_done=lambda: self._reload(f"New password set for {u['full_name']}."))


def dialog_field(parent, title: str, hint: str = "") -> ctk.CTkFrame:
    """Bold field title (+ small gray hint below the input)."""
    box = ctk.CTkFrame(parent, fg_color="transparent")
    box.pack(fill="x", pady=(0, 10))
    text(box, title, 13, bold=True, height=22).pack(anchor="w")
    if hint:
        box.hint = text(box, hint, 11, color=MUTED, height=16)
    return box


def password_card(parent, title: str, email: str, password: str) -> None:
    """'Account created' card: e-mail + the temporary password (shown only once) + Copy."""
    card = ctk.CTkFrame(parent, fg_color=LGREEN, corner_radius=12)
    card.pack(fill="x", pady=(4, 0))
    ctk.CTkLabel(card, text=f" {title}", image=icon("check", MOSS, 18), compound="left",
                 font=font(14, bold=True), text_color=DGREEN).pack(anchor="w", padx=16, pady=(12, 4))
    text(card, f"E-mail: {email}", 12, color=DGREEN).pack(anchor="w", padx=16)
    pill = ctk.CTkFrame(card, fg_color=WHITE, corner_radius=17, height=38)
    pill.pack(fill="x", padx=16, pady=(8, 6))
    pill.pack_propagate(False)
    ctk.CTkLabel(pill, text=password, font=font(15, bold=True, family=MONO), text_color=TEXT).pack(
        side="left", padx=16)
    copy = link(pill, "Copy", lambda: None, size=13)
    copy.pack(side="right", padx=16)

    def do_copy(_e=None):
        pill.clipboard_clear()
        pill.clipboard_append(password)
        copy.configure(text="Copied!")
    copy.bind("<Button-1>", do_copy)
    text(card, "Give the password in person. It is not shown again.", 12, color=DGREEN).pack(
        anchor="w", padx=16, pady=(0, 12))


class UserDialog(Dialog):
    """user=None -> 'Add staff' (Instructor / Lab Admin + temporary password).
    user=dict -> 'Edit user' (all 4 roles, class year + semester only for Undergrad)."""

    def __init__(self, app, admin: dict, user: Optional[dict], on_done: Callable):
        self.WIDTH = 680 if user is None else 720
        super().__init__(app, "Add staff" if user is None else "Edit user", width=self.WIDTH)
        self.admin, self.user, self.on_done = admin, user, on_done
        self.adding = user is None
        u = user or {}
        cols = ctk.CTkFrame(self.body, fg_color="transparent")
        cols.pack(fill="x")
        cols.grid_columnconfigure((0, 1), weight=1, uniform="half")       # two equal columns
        left = ctk.CTkFrame(cols, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 16))
        right = ctk.CTkFrame(cols, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew")

        self.name = self._entry(left, "Full name *", u.get("full_name"), "e.g. Dr. Elif Kaya")
        no_title = "Staff ID *" if self.adding else "Student / staff no *"
        self.no = self._entry(left, no_title, u.get("school_no"), "e.g. IN0004")
        self.email = self._entry(left, "E-mail *", u.get("email"), "name@example.edu",
                                 hint="Staff sign in with this e-mail." if self.adding else "")
        self.phone = self._entry(left, "Phone", u.get("phone"), "optional")

        is_me = not self.adding and u["user_id"] == admin["user_id"]
        roles = ["Instructor", "Lab Admin"] if self.adding else [ROLE_LOOK[r][0] for r in ROLE_LOOK]
        # Edit: the 4 role pills get the whole width (top row); Add: 2 pills in the right column
        role_parent = right
        if not self.adding:
            role_parent = ctk.CTkFrame(self.body, fg_color="transparent")
            role_parent.pack(fill="x", before=cols)
        box = dialog_field(role_parent, "Role *", "You cannot change your own role." if is_me else "")
        self.role = Segment(box, roles, command=lambda _v: self._role_changed())
        self.role.pack(fill="x")
        if u.get("role"):
            self.role.set(ROLE_LOOK[u["role"]][0])
        if is_me:
            for b in self.role.buttons.values():
                b.configure(state="disabled")
            box.hint.pack(anchor="w", pady=(2, 0))

        box = dialog_field(right, "Department")
        self.department = pill_menu(box, DEPARTMENTS)
        self.department.pack(fill="x")
        self.department.set(u.get("department") or DEPARTMENTS[0])

        if self.adding:
            box = dialog_field(right, "Temporary password", "Shown once after the account is created.")
            row = ctk.CTkFrame(box, fg_color="transparent")
            row.pack(fill="x")
            self.password = PillEntry(row)
            self.password.entry.configure(font=font(14, family=MONO))
            self.password.pack(side="left", fill="x", expand=True)
            outline_button(row, "New", lambda: self.password.set(generate_password()), width=64,
                           height=40).pack(side="left", padx=(8, 0))
            self.password.set(generate_password())
            box.hint.pack(anchor="w", pady=(2, 0))
        else:
            box = dialog_field(right, "Class year", "Only for undergraduate students.")
            self.class_year = pill_menu(box, CLASS_YEARS)
            self.class_year.pack(fill="x")
            box.hint.pack(anchor="w", pady=(2, 0))
            box = dialog_field(right, "Semester")
            self.semester = Segment(box, TERMS)
            self.semester.pack(fill="x")
            if u.get("class_year"):
                self.class_year.set(CLASS_YEARS[u["class_year"] - 1])
            if u.get("semester"):
                self.semester.set(term_label(u["semester"]))
            self._role_changed()
            text(self.body, "The password is not changed here. Use the key button in the list "
                            "to give a new temporary password.", 12, color=MUTED, wraplength=660).pack(
                anchor="w", pady=(4, 0))

        self.ok = self.add_buttons("Create account" if self.adding else "Save changes", self.submit)
        self.bind("<Return>", lambda _e: self.submit())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.after(200, lambda: self.winfo_exists() and self.name.entry.focus_set())

    def _entry(self, parent, title: str, value, placeholder: str, hint: str = "") -> PillEntry:
        box = dialog_field(parent, title, hint)
        e = PillEntry(box, placeholder)
        e.pack(fill="x")
        e.set(value or "")
        if hint:
            box.hint.pack(anchor="w", pady=(2, 0))
        return e

    def _role_changed(self) -> None:
        if self.adding:
            return
        on = self.role.get() == "Undergrad"
        self.class_year.configure(state="normal" if on else "disabled")
        for b in self.semester.buttons.values():
            b.configure(state="normal" if on else "disabled")
        self.semester.set(self.semester.get())        # repaint
        if not on:
            for b in self.semester.buttons.values():
                b.configure(fg_color="transparent", text_color="#9A9A9A")

    def submit(self) -> None:
        if str(self.ok.cget("state")) == "disabled":
            return
        role = ROLE_BY_LABEL[self.role.get()]
        values = dict(full_name=self.name.get(), email=self.email.get(), role=role,
                      department=self.department.get(), phone=self.phone.get())
        users = self.app.users
        if self.adding:
            password = self.password.get().strip()
            work = lambda: users.add_staff(self.admin, staff_no=self.no.get(),       # noqa: E731
                                           password=password, **values)
        else:
            undergrad = role == "UNDERGRAD"
            year = CLASS_YEARS.index(self.class_year.get()) + 1 \
                if undergrad and self.class_year.get() in CLASS_YEARS else None
            semester = self.semester.get().upper() if undergrad else None
            work = lambda: users.update(self.admin, self.user, school_no=self.no.get(),  # noqa: E731
                                        class_year=year, semester=semester, **values)
        self.ok.configure(state="disabled")
        self.app.run_task(work, self._ok, self._fail)

    def _fail(self, exc: Exception) -> None:
        if self.winfo_exists():
            self.ok.configure(state="normal")
            self.msg.show(str(exc), "error")
            self._center(self.WIDTH)

    def _ok(self, user: dict) -> None:
        if not self.winfo_exists():
            self.on_done(user)
            return
        if not self.adding:
            self.destroy()
            self.on_done(user)
            return
        # show the new account's password once, then "Done" closes the window
        for w in (*self.body.winfo_children(), *self.buttons.winfo_children()):
            w.destroy()
        self.title("Account created")
        password_card(self.body, f"Account created for {user['full_name']}", user["email"], user["password"])
        green_button(self.buttons, "Done", self._close_done, width=110, height=36).pack(side="right")
        self.bind("<Return>", lambda _e: self._close_done())
        self.bind("<Escape>", lambda _e: self._close_done())
        self._center(self.WIDTH)
        self._created = user

    def _close_done(self) -> None:
        self.destroy()
        self.on_done(self._created)


class ResetPasswordDialog(Dialog):
    """Lab Admin gives a user a new temporary password (the old one is not needed)."""

    def __init__(self, app, admin: dict, user: dict, on_done: Callable):
        super().__init__(app, "Reset password", width=480)
        self.admin, self.user, self.on_done = admin, user, on_done
        text(self.body, user["full_name"], 14, bold=True).pack(anchor="w")
        text(self.body, f"{user['email']}  ·  {user['school_no']}", 12, color=MUTED).pack(anchor="w", pady=(0, 10))
        box = dialog_field(self.body, "New temporary password",
                           "The old password stops working. Give the new one in person.")
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x")
        self.password = PillEntry(row)
        self.password.entry.configure(font=font(14, family=MONO))
        self.password.pack(side="left", fill="x", expand=True)
        outline_button(row, "New", lambda: self.password.set(generate_password()), width=64,
                       height=40).pack(side="left", padx=(8, 0))
        self.password.set(generate_password())
        box.hint.pack(anchor="w", pady=(2, 0))
        self.ok = self.add_buttons("Set new password", self.submit)
        self.ok.configure(width=150)
        self.bind("<Return>", lambda _e: self.submit())
        self.bind("<Escape>", lambda _e: self.destroy())

    def submit(self) -> None:
        if str(self.ok.cget("state")) == "disabled":
            return
        password = self.password.get().strip()
        self.ok.configure(state="disabled")
        self.app.run_task(lambda: self.app.users.reset_password(self.admin, self.user, password),
                          self._ok, self._fail)

    def _fail(self, exc: Exception) -> None:
        if self.winfo_exists():
            self.ok.configure(state="normal")
            self.msg.show(str(exc), "error")
            self._center(480)

    def _ok(self, password: str) -> None:
        if not self.winfo_exists():
            self.on_done()
            return
        for w in (*self.body.winfo_children(), *self.buttons.winfo_children()):
            w.destroy()
        password_card(self.body, "New password set", self.user["email"], password)
        green_button(self.buttons, "Done", self._close_done, width=110, height=36).pack(side="right")
        self.bind("<Return>", lambda _e: self._close_done())
        self._center(480)

    def _close_done(self) -> None:
        self.destroy()
        self.on_done()


# =====================================================================
# 9e) LEFT MENU AFTER SIGN-IN  (role tabs with badges, avatar, sign out)
# =====================================================================

def rail_hover(item: ctk.CTkFrame, color: str = FIELD) -> None:
    """Left menu item: soft gray rounded background while the mouse is over it (like YouTube)."""
    def inside() -> bool:
        x, y = item.winfo_pointerxy()
        return (item.winfo_rootx() <= x < item.winfo_rootx() + item.winfo_width()
                and item.winfo_rooty() <= y < item.winfo_rooty() + item.winfo_height())

    def paint(on: bool) -> None:
        if item.winfo_exists():
            item.configure(fg_color=color if on else WHITE)
    bind_all(item, "<Enter>", lambda _e: paint(True))
    bind_all(item, "<Leave>", lambda _e: item.after(20, lambda: item.winfo_exists() and paint(inside())))


class MenuRail(ctk.CTkFrame):
    def __init__(self, app: "SmartLabApp", user: dict):
        super().__init__(app, fg_color=WHITE, corner_radius=0, width=92)
        self.app = app
        self.grid_propagate(False)
        self.pack_propagate(False)
        logo = ctk.CTkFrame(self, fg_color=MOSS, corner_radius=12, width=46, height=46)
        logo.pack(pady=(12, 12))
        logo.pack_propagate(False)
        ctk.CTkLabel(logo, text="", image=icon("flask", WHITE, 26)).place(relx=0.5, rely=0.5, anchor="center")
        self.items: dict[str, tuple] = {}
        entries = MENU_RAIL[user["role"]]
        # Sign out and the profile circle are packed FIRST at the bottom, so they always keep their full
        # size; on a short window the gaps between menu items shrink instead (circle stays round)
        out = ctk.CTkFrame(self, fg_color=WHITE, corner_radius=10, cursor="hand2")
        out.pack(side="bottom", fill="x", padx=6, pady=(0, 30))   # lifted up from the bottom edge
        ctk.CTkLabel(out, text="", image=icon("logout", TEXT, 20), height=22).pack(pady=(4, 0))
        ctk.CTkLabel(out, text="Sign out", font=font(12, bold=True), height=15).pack(pady=(0, 4))
        bind_all(out, "<Button-1>", lambda _e: app.sign_out())
        accent = ROLES[user["role"]]["accent"]
        av = ctk.CTkFrame(self, fg_color=tint(accent, 0.35, WHITE), corner_radius=16, width=32, height=32)
        av.pack(side="bottom", pady=(10, 14))   # gap between profile circle and Sign out
        av.pack_propagate(False)
        # short label (height 18): a taller label's square corners stuck out of the circle
        ctk.CTkLabel(av, text=initials(user["full_name"]), font=font(13, bold=True), text_color=TEXT,
                     height=18, width=0).place(relx=0.5, rely=0.5, anchor="center")
        # space between menu items, like the sign-in rail; less when the role has many items (Lab Admin: 9)
        gap = 18 if len(entries) <= 6 else 8
        for icon_name, label, key in entries:
            item = ctk.CTkFrame(self, fg_color=WHITE, corner_radius=10, cursor="hand2")
            item.pack(fill="x", padx=6, pady=(0, gap))
            holder = ctk.CTkFrame(item, fg_color="transparent", width=64, height=26)
            holder.pack(pady=(4, 0))
            holder.pack_propagate(False)
            img = ctk.CTkLabel(holder, text="", width=30, height=24)
            img.place(relx=0.5, rely=0.5, anchor="center")
            lbl = ctk.CTkLabel(item, text=label, font=font(12, bold=True), height=15 if "\n" not in label else 30,
                               justify="center")
            lbl.pack(pady=(0, 4))
            badge = ctk.CTkLabel(holder, text="", fg_color=CORAL, text_color=WHITE, corner_radius=8,
                                 font=font(10, bold=True), width=18, height=16)
            bind_all(item, "<Button-1>", lambda _e, k=key: app.show_tab(k))
            rail_hover(item)
            self.items[key] = (img, lbl, icon_name, badge)
        rail_hover(out)
    def set_active(self, key: str) -> None:
        for k, (img, lbl, icon_name, _b) in self.items.items():
            color = MOSS if k == key else TEXT
            img.configure(image=icon(icon_name, color, 24))
            lbl.configure(text_color=color)

    def set_badges(self, counts: dict[str, int]) -> None:
        for key, (_i, _l, _n, badge) in self.items.items():
            n = counts.get(key, 0)
            if n:
                badge.configure(text=str(n) if n < 100 else "99+")
                badge.place(relx=0.5, x=5, y=0)
            else:
                badge.place_forget()


# =====================================================================
# 8) APP WINDOW  (left icon rail + page area)
# =====================================================================
class SmartLabApp(ctk.CTk):
    PAGES = {"start": StartPage, "signin": SignInPage, "signup": SignUpPage,
             "reset": ResetPage, "help": HelpPage,
             "home": HomePage, "inbox": InboxPage, "tab": ComingSoonPage, "member1": Member1Page, "member3": Member3Page,
             "student_sessions": StudentSessionsPage, "instructor_sessions": InstructorSessionsPage,
             "bookings": BookingPage, "approvals": ApprovalsPage, "users": UsersPage}

    def __init__(self, auth: Optional[AuthService] = None):
        ctk.set_appearance_mode("light")
        super().__init__(fg_color=BG)
        self.auth = auth or AuthService()                  # business layer (models_patterns.py)
        self.home_service = HomeService(self.auth)
        self.reservations = ReservationService(self.auth)       # step 7 forms
        self.users = UserService(self.auth)                     # Lab Admin > Users
        self.page_cache: dict = {}            # last data of Lab Sessions / Approvals / Inbox (speed)
        self._busy = 0                        # database tasks running right now
        self._forget_cache_after_writes()
        self.menu_rail: Optional[MenuRail] = None
        self.home_cache: Optional[Page] = None
        self._badge_job = None
        self.last_role = "UNDERGRAD"
        self.current_user: Optional[dict] = None
        self.page: Optional[Page] = None
        self.geometry("1100x720")
        self.minsize(920, 600)
        self.grid_columnconfigure(2, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_rail()
        ctk.CTkFrame(self, width=1, fg_color=BORDER, corner_radius=0).grid(row=0, column=1, sticky="ns")
        self.content = ctk.CTkScrollableFrame(self, fg_color=BG, corner_radius=0)
        self.content.grid(row=0, column=2, sticky="nsew")
        self._setup_scrolling()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.show("start")
        # speed: connect to the database now, while the user is still choosing how to sign in
        # (the first connection takes about 1 s); it also loads the template list
        self.run_task(self.reservations.templates, lambda _r: None, lambda _e: None)

    def _forget_cache_after_writes(self) -> None:
        """After anything that changes data (join, approve, new booking...), the kept page data is
        old: forget it, so the next visit loads fresh data instead of showing the old one first."""
        writes = {self.home_service: ("join_session", "approve", "reject", "open_session",
                                      "restock", "set_active", "mark_all_read"),
                  self.reservations: ("create_booking", "create_session", "approve_many"),
                  self.users: ("add_staff", "update", "reset_password")}
        for service, names in writes.items():
            for name in names:
                func = getattr(service, name, None)
                if func is None:
                    continue

                def wrapped(*args, _func=func, **kwargs):
                    result = _func(*args, **kwargs)
                    self.page_cache.clear()
                    return result
                setattr(service, name, wrapped)

    def _build_rail(self) -> None:
        self.rail = ctk.CTkFrame(self, fg_color=WHITE, corner_radius=0, width=92)
        self.rail.grid(row=0, column=0, sticky="ns")
        self.rail.grid_propagate(False)
        self.rail.pack_propagate(False)
        logo = ctk.CTkFrame(self.rail, fg_color=MOSS, corner_radius=12, width=52, height=52)
        logo.pack(pady=(16, 22))
        logo.pack_propagate(False)
        ctk.CTkLabel(logo, text="", image=icon("flask", WHITE, 28)).place(relx=0.5, rely=0.5, anchor="center")
        self.nav_items: dict[str, tuple] = {}
        for key, text, icon_name, target in (("signin", "Sign In", "signin", "start"),
                                             ("signup", "Sign Up", "signup", "signup"),
                                             ("reset", "Reset", "key", "reset"),
                                             ("help", "Help", "help", "help")):
            item = ctk.CTkFrame(self.rail, fg_color=WHITE, corner_radius=10, cursor="hand2")
            item.pack(fill="x", padx=6, pady=(0, 18))
            img = ctk.CTkLabel(item, text="")
            img.pack(pady=(6, 0))
            lbl = ctk.CTkLabel(item, text=text, font=font(13, bold=True), height=18)
            lbl.pack(pady=(0, 6))
            bind_all(item, "<Button-1>", lambda _e, t=target: self.show(t, role=self.last_role))
            rail_hover(item)
            self.nav_items[key] = (img, lbl, icon_name)

    def _setup_scrolling(self) -> None:
        """Mouse wheel AND touchpad scroll whatever scrollable area is under the pointer
        (the page, the inbox list, a long dropdown list...).
        CustomTkinter's own handler drops the small steps a laptop touchpad sends and only knows one
        area at a time, so it is switched off and this one handler does all scrolling."""
        ctk.CTkScrollableFrame._mouse_wheel_all = lambda _self, _event: None
        self._wheel_rest = 0.0
        for seq in ("<MouseWheel>", "<Shift-MouseWheel>", "<Button-4>", "<Button-5>"):
            self.unbind_all(seq)
            self.bind_all(seq, self._on_wheel, add="+")

    def _scroll_target(self, widget):
        """Nearest scrollable area around the widget that has something to scroll."""
        w = widget
        while w is not None:
            if isinstance(w, ctk.CTkScrollableFrame):
                canvas = w._parent_canvas
                if canvas.yview() != (0.0, 1.0):
                    return canvas
            w = getattr(w, "master", None)
        return None

    def _on_wheel(self, event) -> None:
        try:
            widget = self.winfo_containing(event.x_root, event.y_root)
        except (KeyError, TypeError):
            return
        if widget is None:
            return
        canvas = self._scroll_target(widget)
        if canvas is None:                              # nothing under the pointer can scroll
            return
        canvas.configure(yscrollincrement=1)            # 1 unit = 1 pixel, smooth for touchpads
        if getattr(event, "num", None) == 4:            # Linux wheel up
            pixels = -60.0
        elif getattr(event, "num", None) == 5:          # Linux wheel down
            pixels = 60.0
        elif sys.platform == "darwin":                  # Mac: small numbers per step
            pixels = -event.delta * 15
        else:                                           # Windows: 120 per wheel notch, touchpad: small steps
            pixels = -event.delta * 0.5
        if getattr(self, "_wheel_canvas", None) is not canvas:   # new area: forget leftovers
            self._wheel_canvas, self._wheel_rest = canvas, 0.0
        self._wheel_rest += pixels
        step = int(self._wheel_rest)
        self._wheel_rest -= step
        if step:
            canvas.yview_scroll(step, "units")

    def _set_nav(self, active: str) -> None:
        for key, (img, lbl, icon_name) in self.nav_items.items():
            color = MOSS if key == active else TEXT
            img.configure(image=icon(icon_name, color, 26))
            lbl.configure(text_color=color)

    def show(self, name: str, **kwargs) -> None:
        """Open a page: start | signin | signup | reset | help | home | inbox | tab."""
        if self.page is not None:
            if self.page is self.home_cache:
                self.page.pack_forget()          # Home is kept: coming back is instant
            else:
                self.page.destroy()
        page_class = self.PAGES[name]
        if name == "home" and self.home_cache is not None and not kwargs:
            self.page = self.home_cache
        else:
            if name == "home" and self.home_cache is not None:   # refresh / message -> rebuild
                self.home_cache.destroy()
            kwargs.pop("refresh", None)
            self.page = page_class(self, **kwargs)
            if name == "home":
                self.home_cache = self.page
        self.page.pack(fill="both", expand=True, padx=26, pady=20)
        self.title(f"Smart Lab Asset Management — {self.page.window_title}")
        self._set_nav(page_class.nav)
        if self.menu_rail is not None and isinstance(self.page, MenuPage):
            self.menu_rail.set_active(self.page.tab)
        self.content._parent_canvas.yview_moveto(0)

    # ---- after sign-in (main menu, step 4) ----------------------------------
    def open_main_menu(self, user: dict) -> None:
        """FR-01: build the left menu with the tabs of this user's role, then open Home."""
        self.current_user = user
        self.rail.grid_remove()
        self.menu_rail = MenuRail(self, user)
        self.menu_rail.grid(row=0, column=0, sticky="ns")
        self.show("home")
        self._badge_job = self.after(30000, self.refresh_badges)

    def show_tab(self, key: str, **kwargs) -> None:
        """Open a tab of the left menu: home | inbox | sessions | bookings | approvals |
        Member 1 tabs | other keys -> coming-soon page."""
        role = self.current_user["role"] if self.current_user else ""
        if key in ("home", "inbox", "bookings", "approvals"):
            self.show(key, **kwargs)
        elif key == "users" and role == "LAB_ADMIN":
            self.show("users", **kwargs)
        elif key == "sessions" and role in ("UNDERGRAD", "INSTRUCTOR"):
            self.show("student_sessions" if role == "UNDERGRAD" else "instructor_sessions", **kwargs)
        elif key in MEMBER1_TABS:
            self.show("member1", tab=key, **kwargs)
        elif key in ("checkin", "checkout", "alerts", "feedback", "petitions", "reports"):          # Member 3
            self.show("member3", tab=key, **kwargs)
        else:
            self.show("tab", tab=key, **kwargs)

    def invalidate_home(self) -> None:
        """Something changed (new booking, session, approval): Home loads again next time."""
        if self.home_cache is not None and self.page is not self.home_cache:
            self.home_cache.destroy()
            self.home_cache = None

    def refresh_badges(self) -> None:
        """Red numbers on the menu (Inbox, Approvals, Stock Alerts, Petitions). Every 30 s."""
        if self.current_user is None or self.menu_rail is None:
            return
        user, rail = self.current_user, self.menu_rail
        if self._badge_job:
            self.after_cancel(self._badge_job)
        if self._busy:
            # a page is loading its data: don't make it wait for the badge queries, try again in 3 s
            self._badge_job = self.after(3000, self.refresh_badges)
            return

        def done(counts):
            if rail is self.menu_rail and rail.winfo_exists():
                rail.set_badges(counts)
        self.run_task(lambda: self.home_service.badges(user), done, lambda _e: None)
        self._badge_job = self.after(30000, self.refresh_badges)

    def sign_out(self) -> None:
        self.current_user = None
        self.page_cache.clear()               # the next user never sees this user's data
        if self._badge_job:
            self.after_cancel(self._badge_job)
            self._badge_job = None
        if self.menu_rail is not None:
            self.menu_rail.destroy()
            self.menu_rail = None
        if self.home_cache is not None:
            if self.page is self.home_cache:
                self.page = None
            self.home_cache.destroy()
            self.home_cache = None
        self.rail.grid()
        self.show("start")

    def run_task(self, work: Callable, on_ok: Callable, on_error: Callable, owner=None) -> None:
        """Run a database call in the background so the window does not freeze."""
        result: dict = {}

        def target():
            try:
                result["ok"] = work()
            except Exception as exc:          # shown on the screen by on_error
                result["error"] = exc

        thread = threading.Thread(target=target, daemon=True)
        self._busy += 1
        thread.start()

        def poll():
            if thread.is_alive():
                self.after(50, poll)
                return
            self._busy -= 1
            if owner is not None and (owner is not self.page or not owner.winfo_exists()):
                return                        # the user already left this page
            if "error" in result:
                on_error(result["error"])
            else:
                on_ok(result.get("ok"))
        self.after(50, poll)

    def _close(self) -> None:
        try:
            if self.auth._db is not None:
                self.auth._db.close()
        finally:
            self.destroy()
