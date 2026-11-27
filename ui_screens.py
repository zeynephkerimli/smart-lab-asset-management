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
    5  Main menu (step 4) -> Home page per role (design main-menu/v3), role menu with badges,
                            Inbox, small pop-ups (join a session, restock, confirm).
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
import sys
import threading
import tkinter as tk
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

import customtkinter as ctk
from PIL import Image, ImageDraw

from models_patterns import (MIN_PASSWORD, ROLE_RULES, AppError, AuthService, HomeService,
                             fmt_qty, generate_password, is_bench, label_lower)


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
        super().__init__(parent, fg_color=FIELD, corner_radius=17, height=36,
                         border_width=1, border_color=FIELD)
        self.secret = secret
        self.entry = ctk.CTkEntry(self, placeholder_text=placeholder, fg_color=FIELD, border_width=0,
                                  text_color=TEXT, placeholder_text_color="#8A8A8A", height=30,
                                  font=font(13), show="•" if secret else "")
        self.entry.pack(side="left", fill="x", expand=True, padx=(14, 4 if secret else 14), pady=3)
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
        self.configure(fg_color=color, border_color=MOSS if on else FIELD)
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

    def __init__(self, parent, values: list[str], command: Optional[Callable] = None):
        super().__init__(parent, fg_color=FIELD, corner_radius=17, height=36)
        self.command = command
        self.value = values[0]
        self.buttons: dict[str, ctk.CTkButton] = {}
        for v in values:
            b = ctk.CTkButton(self, text=v, height=30, corner_radius=15, font=font(13, bold=True),
                              command=lambda v=v: self.set(v, notify=True))
            b.pack(side="left", fill="x", expand=True, padx=4, pady=3)
            self.buttons[v] = b
        self.set(self.value)

    def set(self, value: str, notify: bool = False) -> None:
        self.value = value
        for v, b in self.buttons.items():
            on = v == value
            b.configure(fg_color=MOSS if on else FIELD, hover_color=MOSS_HOVER if on else FIELD_HOVER,
                        text_color=WHITE if on else TEXT)
        if notify and self.command:
            self.command(value)

    def get(self) -> str:
        return self.value


def pill_menu(parent, values: list[str], command: Optional[Callable] = None) -> ctk.CTkOptionMenu:
    return ctk.CTkOptionMenu(parent, values=values, command=command, height=36, corner_radius=17,
                             fg_color=FIELD, button_color=FIELD, button_hover_color=FIELD_HOVER,
                             text_color=TEXT, font=font(13), dropdown_font=font(13),
                             dropdown_fg_color=WHITE, dropdown_hover_color=FIELD,
                             dropdown_text_color=TEXT)


class FieldCard(ctk.CTkFrame):
    """White card with a grip icon and a bold label. Put the input inside with .add()."""

    def __init__(self, parent, label: str, label_icon: str = "grip"):
        super().__init__(parent, fg_color=WHITE, corner_radius=6, border_width=1, border_color=BORDER)
        ctk.CTkLabel(self, text="", image=icon(label_icon, MOSS if label_icon != "grip" else TEXT, 14),
                     height=16).pack(anchor="w", padx=12, pady=(10, 0))
        self.title = ctk.CTkLabel(self, text=label, font=font(13, bold=True), text_color=TEXT, height=20)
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


def primary_button(parent, text: str, command: Callable) -> ctk.CTkButton:
    return ctk.CTkButton(parent, text=text, command=command, height=40, corner_radius=20,
                         fg_color=MOSS, hover_color=MOSS_HOVER, text_color=WHITE,
                         text_color_disabled="#E8EFE4", font=font(14, bold=True))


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
        link(self, f" {text}", command, size=14,
             image=icon("chev_left", MOSS, 14), underline=False).pack(anchor="w", pady=(0, 2))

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
                            border_color=BORDER, width=250)
        side.grid(row=0, column=0, sticky="n", padx=(0, 18))
        side_inner = ctk.CTkFrame(side, fg_color="transparent", width=226)
        side_inner.pack(padx=14, pady=(12, 16))
        form = ctk.CTkFrame(body, fg_color=WHITE, corner_radius=4, border_width=1, border_color=BORDER)
        form.grid(row=0, column=1, sticky="new")
        return side_inner, form

    def side_section(self, parent, title: str, subtitle: str = "",
                     tag: Optional[tuple] = None) -> ctk.CTkFrame:
        """Section title with a ^ button that folds the rows below it."""
        head = ctk.CTkFrame(parent, fg_color="transparent")
        head.pack(fill="x", pady=(6, 0))
        ctk.CTkLabel(head, text=title, font=font(14, bold=True), text_color=TEXT).pack(side="left")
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
        row = ctk.CTkFrame(parent, fg_color=FIELD, corner_radius=6, height=40, width=226)
        row.pack(fill="x", pady=4)
        row.pack_propagate(False)
        if color:
            box = ctk.CTkFrame(row, fg_color=tint(color), corner_radius=6, width=26, height=26)
            box.pack(side="left", padx=(8, 8))
            box.pack_propagate(False)
            ctk.CTkLabel(box, text="", image=icon(icon_name, color, 16)).place(relx=0.5, rely=0.5, anchor="center")
        else:
            ctk.CTkLabel(row, text="", image=icon(icon_name, MOSS, 18)).pack(side="left", padx=(12, 8))
        if badge:
            tag_chip(row, *badge, small=True).pack(side="right", padx=6)
        if dot:
            ctk.CTkLabel(row, text="", image=icon("dot", dot, 10)).pack(side="right", padx=12)
        if is_link and command:
            link(row, text, command, size=13).pack(side="left")
        else:
            ctk.CTkLabel(row, text=text, font=font(13, bold=True), text_color=TEXT).pack(side="left")
            if command:
                row.configure(cursor="hand2")
                bind_all(row, "<Button-1>", lambda _e: command())

    def side_note(self, parent, text: str) -> None:
        box = ctk.CTkFrame(parent, fg_color=FIELD, corner_radius=6)
        box.pack(fill="x", pady=4)
        ctk.CTkLabel(box, text=text, font=font(13), text_color=MUTED, wraplength=200,
                     justify="left").pack(anchor="w", padx=12, pady=10)

    def form_header(self, form, title: str, hello: str, sub: str,
                    tag: Optional[tuple] = None) -> ctk.CTkFrame:
        top = ctk.CTkFrame(form, fg_color="transparent")
        top.pack(fill="x", padx=14, pady=(10, 8))
        ctk.CTkLabel(top, text=title, font=font(15, bold=True), text_color=TEXT).pack(side="left")
        if tag:
            tag_chip(top, *tag).pack(side="left", padx=10)
        ctk.CTkFrame(form, fg_color=BORDER, height=1, corner_radius=0).pack(fill="x", padx=1)
        ctk.CTkLabel(form, text=hello, font=font(16), text_color=TEXT,
                     anchor="w").pack(fill="x", padx=14, pady=(10, 0))
        ctk.CTkLabel(form, text=sub, font=font(12), text_color=MUTED, anchor="w",
                     justify="left", wraplength=620).pack(fill="x", padx=14, pady=(0, 10))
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
        ctk.CTkLabel(self, text="Choose your sign-in type", font=font(16, bold=True),
                     text_color=TEXT).pack(anchor="w", pady=(10, 10))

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

        ctk.CTkLabel(self, text="Need help?", font=font(16, bold=True),
                     text_color=TEXT).pack(anchor="w", pady=(22, 10))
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
                             border_color=BORDER, height=150)
        thumb.pack(fill="x")
        thumb.pack_propagate(False)
        if icon_name:
            box = ctk.CTkFrame(thumb, fg_color=FIELD, corner_radius=8, height=68)
            box.pack(fill="x", padx=14, pady=(14, 8))
            box.pack_propagate(False)
            ctk.CTkLabel(box, text="", image=icon(icon_name, accent, 30)).place(relx=0.5, rely=0.5, anchor="center")
            ctk.CTkFrame(thumb, fg_color=FIELD, height=6, width=88, corner_radius=3).pack(
                anchor="w", padx=14, pady=(0, 8))
            chips = ctk.CTkFrame(thumb, fg_color="transparent")
            chips.pack(anchor="w", padx=10)
            for text, color in tags:
                tag_chip(chips, text, color, small=True).pack(side="left", padx=(0, 3))
        else:
            inner = ctk.CTkFrame(thumb, fg_color="transparent")
            inner.place(relx=0.5, rely=0.47, anchor="center")
            ctk.CTkLabel(inner, text="", image=icon("plus_circle", TEXT, 40)).pack()
            ctk.CTkLabel(inner, text="New Account", font=font(13), text_color=MUTED).pack(pady=(4, 0))
            for text, color in tags:
                tag_chip(inner, text, color).pack(pady=(6, 0))
        top = ctk.CTkFrame(card, fg_color="transparent")
        top.pack(fill="x", pady=(8, 0))
        ctk.CTkLabel(top, text=title, font=font(14, bold=True), text_color=TEXT).pack(side="left")
        if icon_name:
            ctk.CTkLabel(top, text="", image=icon("dots_v", TEXT, 14)).pack(side="right")
        ctk.CTkLabel(card, text=desc, font=font(12), text_color=MUTED, wraplength=165,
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
        self._layout_cards(key)
        for k, b in self.chips.items():
            on = k == key
            b.configure(fg_color=MOSS if on else WHITE, hover_color=MOSS_HOVER if on else FIELD,
                        text_color=WHITE if on else TEXT, border_color=MOSS if on else BORDER)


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

        self.button = primary_button(fields, "Sign In", self.submit)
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
        self.kind = card.add(Segment(card, ["Undergraduate", "Graduate"], command=self._kind_changed))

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

        self.button = primary_button(f, "Create Account", self.submit)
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
        primary_button(f, "Go to Sign In", lambda: self.app.show(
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
        self.mode = card.add(Segment(card, [self.GENERATE, self.OWN], command=self._mode_changed))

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

        self.button = primary_button(f, "Generate New Password", self.submit)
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
            card = FieldCard(f, question, label_icon="question")
            card.pack(fill="x", pady=(0, 10))
            ctk.CTkLabel(card, text=answer, font=font(13), text_color=MUTED, wraplength=600,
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
    "sessions": ("Lab Sessions", "Lab session list and the reservation form come in step 7 (Member 2)."),
    "bookings": ("Bookings", "The booking form with template auto-fill comes in step 7 (Member 2)."),
    "templates": ("Experiment Templates", "Experiment templates come in step 6 (Member 1). "
                                          "Students can only view them; instructors and the "
                                          "lab admin can add and edit them."),
    "inventory": ("Inventory", "Inventory cards come in step 5 (Member 1)."),
    "assets": ("Asset Management", "The asset table (add, edit, delete) comes in step 5 (Member 1). "
                                   "Only the lab admin sees this tab."),
    "checkin": ("QR Check-In", "QR Check-In and Check-Out come in steps 8–10 (Member 3)."),
    "checkout": ("Check-Out", "The combined Check-Out form comes in step 10 (Member 3)."),
    "approvals": ("Approvals", "The full approval list comes in step 7 (Member 2). "
                               "You can already approve requests on the Home page."),
    "feedback": ("Feedback & Petitions", "The petition / complaint form comes in step 11 (Member 2)."),
    "petitions": ("Petitions", "Resolving petitions comes in step 11 (Member 2)."),
    "alerts": ("Stock Alerts", "The alert panel comes with the Observer step (Member 1 + Member 3)."),
    "reports": ("Reports", "Consumption and breakage reports come later (Lab Admin screens)."),
    "users": ("Users", "User management comes later (Lab Admin screens)."),
}

RES_STATUS = {"PENDING_APPROVAL": ("Pending approval", AMBER), "APPROVED": ("Approved", MOSS),
              "CHECKED_IN": ("Checked in", SKY), "REPORTED": ("Reported", PINK),
              "COMPLETED": ("Completed", MUTED), "CANCELLED": ("Cancelled", CORAL),
              "REJECTED": ("Rejected", CORAL)}
ASSET_STATUS = {"ACTIVE": ("Active", MOSS), "MAINTENANCE": ("Maintenance", AMBER), "FAULTY": ("Faulty", CORAL)}
# kind -> (chip label, colour, icon)
ASSET_KIND = {"GLASSWARE": ("Glassware", SKY, "erlen"), "CHEMICAL": ("Chemicals", PINK, "bottle"),
              "DEVICE": ("Devices", AMBER, "device"), "BENCH": ("Lab Benches", MOSS, "bench")}

CARD_W = 150            # width of the small cards in the top row (New + recents)
THUMB_H = 172           # height of their white picture
GRID_W = 190            # bigger cards in the lower grid (easier to read, design v4)
GRID_H = 214
GRID_LIMIT = 12         # cards shown at first in the lower grid ("Show all" builds the rest)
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
    big=True -> the larger grid card (bigger text). star=(is_favourite, on_click) puts a
    favourite star in the bottom-right corner. Fill self.thumb, then call .finish(tag, buttons)."""

    def __init__(self, parent, title: str, subtitle: str, big: bool = False,
                 star: Optional[tuple[bool, Callable]] = None):
        width, height = (GRID_W, GRID_H) if big else (CARD_W, THUMB_H)
        super().__init__(parent, fg_color="transparent", width=width)
        self.w, self.big, self.star = width, big, star
        self.fs = 2 if big else 0              # extra font size inside the picture
        self.thumb = ctk.CTkFrame(self, fg_color=WHITE, corner_radius=10, border_width=2,
                                  border_color=BORDER, width=width, height=height)
        self.thumb.pack()
        self.thumb.pack_propagate(False)
        self.body = ctk.CTkFrame(self.thumb, fg_color="transparent")
        self.body.pack(fill="x", padx=10, pady=(9, 0))
        top = ctk.CTkFrame(self, fg_color="transparent", width=width, height=22)
        top.pack(pady=(7, 0))
        top.pack_propagate(False)
        ctk.CTkLabel(top, text=short(title, 22 if big else 18), font=font(14 if big else 13, bold=True),
                     text_color=TEXT, height=20).pack(side="left")
        ctk.CTkLabel(self, text=short(subtitle, 28 if big else 26), font=font(13 if big else 12),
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
                     height=14 if size <= 10 else (18 if size <= 13 else 22), anchor="w").pack(fill="x")

    def block(self, height: int = 12) -> None:
        ctk.CTkFrame(self.body, fg_color=FIELD, height=height, corner_radius=3).pack(fill="x", pady=(5, 4))

    def materials(self, rows: list[tuple[str, str]], limit: int = 3) -> None:
        f, h = font(9 + self.fs), 14 + self.fs * 2
        for name, qty in rows[:limit]:
            r = ctk.CTkFrame(self.body, fg_color="transparent", height=h + 1)
            r.pack(fill="x")
            ctk.CTkLabel(r, text=short(name, 22 if self.big else 18), font=f, text_color=MUTED, height=h).pack(side="left")
            ctk.CTkLabel(r, text=qty, font=f, text_color=MUTED, height=h).pack(side="right")
            ctk.CTkFrame(self.body, fg_color=FIELD, height=1, corner_radius=0).pack(fill="x")
        if len(rows) > limit:
            ctk.CTkLabel(self.body, text=f"+{len(rows) - limit} more", font=f, text_color=MUTED,
                         height=13, anchor="w").pack(fill="x")

    def benches(self, taken: int, total: int) -> None:
        if not total:
            return
        self.line(f"Lab benches · {taken}/{total} taken", 9, color=MUTED)
        strip = ctk.CTkFrame(self.body, fg_color="transparent")
        strip.pack(fill="x", pady=(2, 4))
        gap = 3
        w = max(6, (self.w - 24 - gap * (total - 1)) // total)
        for k in range(total):
            ctk.CTkFrame(strip, fg_color=SKY if k < taken else FIELD, width=w, height=10 if self.big else 8,
                         corner_radius=2).pack(side="left", padx=(0, gap))

    def finish(self, tag: Optional[tuple] = None, buttons: Optional[list] = None) -> None:
        """tag=('Approved', MOSS) bottom-left;  buttons=[(text, command, outline), ...] above it."""
        if tag:
            tag_chip(self.thumb, tag[0], tag[1], small=not self.big).place(x=8, rely=1.0, y=-8, anchor="sw")
        if self.star:
            self.star_btn = ctk.CTkButton(self.thumb, text="", width=30, height=30, corner_radius=15, border_spacing=0,
                                          hover_color="#FFF6D6", command=self._star_click)
            self._paint_star(self.star[0])
            self.star_btn.place(relx=1.0, rely=1.0, x=-7, y=-6, anchor="se")
        if buttons:
            row = ctk.CTkFrame(self.thumb, fg_color="transparent", width=self.w - 20, height=28 if self.big else 26)
            row.place(x=10, rely=1.0, y=-44 if self.big else -38, anchor="sw")
            row.pack_propagate(False)
            bw = (self.w - 20 - 5 * (len(buttons) - 1)) // len(buttons)
            for i, (text, command, outline) in enumerate(buttons):
                b = small_button(row, text, command, outline, width=bw)
                if self.big:
                    b.configure(height=28, font=font(12, bold=True))
                if len(buttons) > 1:
                    b.configure(font=font(10, bold=True), corner_radius=8)
                b.pack(side="left", padx=(0 if i == 0 else 5, 0))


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
    """Cards that wrap to the next row when the window is narrow. show(keep) filters them.
    Speed: a card is only built the first time it must be shown, and only the first
    `limit` matches are shown until the user presses "Show all"."""

    def __init__(self, parent, make_card: Callable, items: list[dict], limit: int = GRID_LIMIT,
                 gap: int = 16):
        super().__init__(parent, fg_color="transparent")
        self.gap, self.limit, self.make_card = gap, limit, make_card
        self.items = items
        self.built: dict[int, ctk.CTkFrame] = {}          # index in items -> card
        self.visible: list[ctk.CTkFrame] = []
        self.cols = 0
        self.bind("<Configure>", lambda e: self._relayout(e.width))

    def show(self, keep: Callable[[dict], bool], show_all: bool = False) -> tuple[int, int]:
        """Returns (shown, total matches)."""
        matches = [i for i, item in enumerate(self.items) if keep(item)]
        wanted = matches if show_all else matches[:self.limit]
        for i in wanted:
            if i not in self.built:
                self.built[i] = self.make_card(self, self.items[i])
        self.visible = [self.built[i] for i in wanted]
        self._relayout(self.winfo_width(), force=True)
        return len(wanted), len(matches)

    def _relayout(self, width: int, force: bool = False) -> None:
        width = int(width / self._get_widget_scaling())     # Windows ekran ölçeği (ör. %125)
        cols = max(1, (max(width, GRID_W) + self.gap) // (GRID_W + self.gap))
        if cols == self.cols and not force:
            return
        self.cols = cols
        for card in self.built.values():
            card.grid_forget()
        for i, card in enumerate(self.visible):
            card.grid(row=i // cols, column=i % cols, sticky="nw",
                      padx=(0, self.gap), pady=(0, 16))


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

    def section(self, parent, title: str, more: Optional[tuple] = None) -> None:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", pady=(4, 8))
        ctk.CTkLabel(row, text=title, font=font(15, bold=True), text_color=TEXT, height=22).pack(side="left")
        if more:
            link(row, more[0], more[1], size=12).pack(side="left", padx=12)

    def toast(self, message: str, kind: str = "success") -> None:
        self.notice.show(message, kind, after=self.winfo_children()[0])

    def go(self, tab: str, **kwargs) -> None:
        self.app.show_tab(tab, **kwargs)


class HomePage(MenuPage):
    """Home page: New card + recents row + search / chips / card grid. Content depends on the role."""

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

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x")
        new_col = ctk.CTkFrame(top, fg_color="transparent")
        new_col.pack(side="left", anchor="n", padx=(0, 18))
        self.section(new_col, "New")
        self._new_card(new_col, cfg["new"], cfg["new_tab"])

        rec_col = ctk.CTkFrame(top, fg_color="transparent")
        rec_col.pack(side="left", anchor="n", fill="x", expand=True)
        more = None
        if data["recents_total"] > len(data["recents"]):
            more = (f"See all ({data['recents_total']})", lambda: self.go(cfg["recents_tab"]))
        self.section(rec_col, cfg["recents_title"], more)
        row = ctk.CTkFrame(rec_col, fg_color="transparent")
        row.pack(anchor="w")
        if not data["recents"]:
            box = ctk.CTkFrame(row, fg_color=WHITE, corner_radius=10, border_width=2, border_color=BORDER,
                               width=CARD_W * 2 + 14, height=THUMB_H)
            box.pack(side="left")
            box.pack_propagate(False)
            ctk.CTkLabel(box, text=cfg["recents_empty"], font=font(12), text_color=MUTED,
                         wraplength=CARD_W * 2 - 20).place(relx=0.5, rely=0.5, anchor="center")
        for item in data["recents"]:
            cfg["recent_card"](row, item).pack(side="left", padx=(0, 12), anchor="n")

        ctk.CTkFrame(self, fg_color="transparent", height=10).pack()
        self.section(self, cfg["grid_title"])
        search = ctk.CTkFrame(self, fg_color=WHITE, corner_radius=18, border_width=1, border_color=BORDER,
                              width=420, height=36)
        search.pack(anchor="w")
        search.pack_propagate(False)
        ctk.CTkLabel(search, text="", image=icon("search", MUTED, 15)).pack(side="left", padx=(14, 4))
        self.search = ctk.CTkEntry(search, placeholder_text=cfg["search_hint"], border_width=0,
                                   fg_color=WHITE, text_color=TEXT, placeholder_text_color="#8A8A8A",
                                   font=font(13), height=28)
        self.search.pack(side="left", fill="x", expand=True, padx=(0, 14))
        self.search.bind("<KeyRelease>", lambda _e: self._schedule_filter())
        self._after_id = None

        self.chip_key = "all"
        self.filters = FilterBar(self, cfg["chips"], self._chip_changed)
        self.filters.pack(anchor="w", pady=(10, 12))
        self.grid_cards = CardGrid(self, cfg["grid_card"], data["grid"])
        self.grid_cards.pack(fill="x")
        self.show_all = False
        self.more = link(self, "Show all", self._show_all, size=13)
        self.empty = ctk.CTkLabel(self, text=cfg["grid_empty"], font=font(13), text_color=MUTED)
        self.matchers = cfg["match"]
        self._apply_filter()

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

        shown, total = self.grid_cards.show(keep, self.show_all)
        if shown:
            self.empty.pack_forget()
        else:
            self.empty.pack(anchor="w", pady=10)
        if shown < total:
            self.more.configure(text=f"Show all ({total})")
            self.more.pack(anchor="w", pady=(0, 10))
        else:
            self.more.pack_forget()

    def _show_all(self) -> None:
        self.show_all = True
        self.more.configure(text="Loading…")
        self.after(10, self._apply_filter)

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
    def _new_card(self, parent, text: str, tab: str) -> None:
        card = ctk.CTkFrame(parent, fg_color=WHITE, corner_radius=10, border_width=2, border_color=BORDER,
                            width=CARD_W + 26, height=THUMB_H, cursor="hand2")
        card.pack(anchor="w")
        card.pack_propagate(False)
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.place(relx=0.5, rely=0.46, anchor="center")
        ctk.CTkLabel(inner, text="", image=icon("plus_circle", TEXT, 40)).pack()
        ctk.CTkLabel(inner, text=text, font=font(13), text_color=MUTED).pack(pady=(6, 0))
        tag_chip(inner, "New", PINK, small=True).pack(pady=(6, 0))
        bind_all(card, "<Button-1>", lambda _e: self.go(tab))
        bind_all(card, "<Enter>", lambda _e: card.configure(border_color=MOSS))
        bind_all(card, "<Leave>", lambda _e: card.configure(border_color=BORDER))

    # ---- per-role settings ---------------------------------------------------
    def _config(self, role: str) -> dict:
        asset_match = {
            "text": lambda a: f"{a['name']} {a.get('brand') or ''} {a['serial_no']}",
            "fav_key": lambda a: f"asset:{a['asset_id']}",
            "GLASSWARE": lambda a: asset_kind(a) == "GLASSWARE",
            "CHEMICAL": lambda a: asset_kind(a) == "CHEMICAL",
            "DEVICE": lambda a: asset_kind(a) == "DEVICE",
            "BENCH": lambda a: asset_kind(a) == "BENCH",
            "MAINTENANCE": lambda a: a["status"] == "MAINTENANCE",
            "FAULTY": lambda a: a["status"] == "FAULTY",
        }
        asset_chips = [("fav", "My Favourites", None), ("GLASSWARE", "Glassware", SKY),
                       ("CHEMICAL", "Chemicals", PINK), ("DEVICE", "Devices", AMBER)]
        if role == "UNDERGRAD":
            week_end = datetime.now().astimezone().date() + timedelta(days=7 - datetime.now().weekday())
            return dict(
                new="Join a Lab Session", new_tab="sessions", recents_title="My reservations",
                recents_tab="sessions", recents_empty="No reservations yet. Join a lab session below.",
                recent_card=self._reservation_card,
                grid_title="Open lab sessions", search_hint="Search sessions by experiment or instructor",
                grid_card=self._session_card, grid_empty="No lab sessions match. Try another filter.",
                chips=[("fav", "My Favourites", None), ("week", "This week", SKY),
                       ("free", "Benches free", MOSS), ("joined", "Joined", PINK)],
                match={"text": lambda s: f"{s['experiment']} {s['instructor']} {s.get('room') or ''}",
                       "fav_key": lambda s: f"template:{s['template_id']}",
                       "week": lambda s: local(s["start_time"]).date() < week_end,
                       "free": lambda s: s["can_join"],
                       "joined": lambda s: s["my_status"] is not None})
        if role == "GRAD":
            return dict(
                new="New Booking", new_tab="bookings", recents_title="My bookings", recents_tab="bookings",
                recents_empty="No bookings yet. Pick a device below and press Book.",
                recent_card=self._reservation_card,
                grid_title="Inventory", search_hint="Search devices, glassware, chemicals and benches",
                grid_card=self._asset_card, grid_empty="Nothing matches. Try another filter.",
                chips=asset_chips + [("BENCH", "Lab Benches", MOSS)], match=asset_match)
        if role == "INSTRUCTOR":
            now = datetime.now().astimezone()
            return dict(
                new="Create Lab Session", new_tab="sessions", recents_title="Waiting for your approval",
                recents_tab="approvals", recents_empty="No requests are waiting for you.",
                recent_card=self._approval_card,
                grid_title="My lab sessions", search_hint="Search my sessions by experiment or room",
                grid_card=self._my_session_card, grid_empty="No lab sessions match. Try another filter.",
                chips=[("fav", "My Favourites", None), ("upcoming", "Upcoming", SKY),
                       ("progress", "In progress", PINK), ("checkout", "Needs Check-Out", CORAL),
                       ("done", "Completed", MUTED)],
                match={"text": lambda s: f"{s['experiment']} {s.get('room') or ''} {s.get('target_group') or ''}",
                       "fav_key": lambda s: f"template:{s['template_id']}",
                       "upcoming": lambda s: s["status"] == "APPROVED",
                       "progress": lambda s: s["status"] == "CHECKED_IN",
                       "checkout": lambda s: s["status"] == "CHECKED_IN" and (
                           s["reported"] > 0 or s["end_time"] <= now),
                       "done": lambda s: s["status"] == "COMPLETED"})
        return dict(
            new="Add New Asset", new_tab="assets", recents_title="Stock & breakage alerts",
            recents_tab="alerts", recents_empty="No alerts. Every stock level is fine.",
            recent_card=self._alert_card,
            grid_title="Inventory", search_hint="Search inventory by name, serial or QR",
            grid_card=self._asset_card, grid_empty="Nothing matches. Try another filter.",
            chips=asset_chips + [("MAINTENANCE", "Maintenance", AMBER), ("FAULTY", "Faulty", CORAL)],
            match=asset_match)

    # ---- recents cards --------------------------------------------------------
    def _reservation_card(self, parent, r: dict) -> HomeCard:
        sub = fmt_when(r["start_time"]) + (f" · {r['bench'].replace('Lab ', '')}" if r["bench"] else "")
        card = HomeCard(parent, r["template"], sub)
        card.line(short(r["template"], 22), 10, bold=True)
        purpose = "Lab session" if r["session_id"] else r["purpose"].title() + " work"
        card.line(short(f"{r['bench'] or purpose} · {local(r['start_time']):%H:%M}", 26), 9, color=MUTED)
        card.block()
        card.materials(r["materials"], 2 if r["status"] in ("APPROVED", "CHECKED_IN") else 4)
        buttons = None
        if r["status"] == "APPROVED":
            buttons = [("Check in", lambda: self.go("checkin", reservation=r), False)]
        elif r["status"] == "CHECKED_IN":
            buttons = [("Check out", lambda: self.go("checkin", reservation=r), False)]
        card.finish(RES_STATUS.get(r["status"], (r["status"], MUTED)), buttons)
        return card

    def _approval_card(self, parent, p: dict) -> HomeCard:
        bench = (p.get("bench_devices") or "").replace("Lab ", "")
        card = HomeCard(parent, p["student"], f"{fmt_day(p['start_time'])} · {bench}".strip(" ·"))
        who = ctk.CTkFrame(card.body, fg_color="transparent")
        who.pack(fill="x")
        av = ctk.CTkFrame(who, fg_color=tint(SKY, 0.3, WHITE), corner_radius=11, width=22, height=22)
        av.pack(side="left")
        av.pack_propagate(False)
        ctk.CTkLabel(av, text=initials(p["student"]), font=font(8, bold=True), text_color="#1F6E96").place(
            relx=0.5, rely=0.5, anchor="center")
        names = ctk.CTkFrame(who, fg_color="transparent")
        names.pack(side="left", padx=5)
        ctk.CTkLabel(names, text=short(p["student"], 16), font=font(9, bold=True), text_color=TEXT,
                     height=12).pack(anchor="w")
        ctk.CTkLabel(names, text=p["school_no"], font=font(8), text_color=MUTED, height=11).pack(anchor="w")
        card.line(short(f"{p['template']} · {bench}", 26), 9, color=MUTED)
        card.block(8)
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
            sub, button = f"{big} left", ("Restock", lambda: self._restock(a), False)
        elif kind == "BREAKAGE":
            color, label, big = AMBER, "Breakage", f"{a.get('breakage_count', 0)} broken"
            small = f"limit: {a.get('breakage_threshold', 0)} broken"
            pct = (a.get("breakage_count") or 0) / max(a.get("breakage_threshold") or 1, 1)
            sub, button = big, ("Inventory", lambda: self.go("inventory", asset=a), True)
        else:
            color, label = (AMBER, "Maintenance") if a.get("status") == "MAINTENANCE" else (CORAL, "Faulty")
            big, small, pct = label, "Out of service", 1.0
            sub, button = "Cannot be reserved", ("Set active", lambda: self._set_active(a), True)
        card = HomeCard(parent, al["name"], sub)
        ctk.CTkFrame(card.thumb, fg_color=color, height=4, width=CARD_W - 10, corner_radius=2).place(x=5, y=3)
        card.line(a.get("serial_no", ""), 9, color=MUTED)
        card.line(short(al["message"], 26) if kind == "OUT_OF_SERVICE" else
                  ("Low stock" if kind == "LOW_STOCK" else "Breakage limit"), 9, color=MUTED)
        card.line(big, 16, bold=True)
        card.line(small, 9, color=MUTED)
        meter = ctk.CTkFrame(card.body, fg_color=FIELD, height=6, corner_radius=3, width=CARD_W - 24)
        meter.pack(anchor="w", pady=(3, 0))
        meter.pack_propagate(False)
        fill = max(4, int((CARD_W - 24) * min(pct, 1.0)))
        ctk.CTkFrame(meter, fg_color=color, height=6, width=fill, corner_radius=3).pack(side="left")
        card.finish((label, color), [button])
        return card

    # ---- grid cards ---------------------------------------------------------------
    def _session_card(self, parent, s: dict) -> HomeCard:
        fav = f"template:{s['template_id']}"
        card = HomeCard(parent, s["experiment"], fmt_when(s["start_time"], s["end_time"]),
                        big=True, star=self._star(fav))
        card.line(short(s["experiment"], 22), 10, bold=True)
        card.line(short(s["instructor"], 26), 9, color=MUTED)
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
        buttons = [("Join", lambda: self._join(s), False)] if s["can_join"] else None
        card.finish(tag, buttons)
        return card

    def _my_session_card(self, parent, s: dict) -> HomeCard:
        fav = f"template:{s['template_id']}"
        card = HomeCard(parent, s["experiment"], fmt_when(s["start_time"], s["end_time"]),
                        big=True, star=self._star(fav))
        card.line(short(s["experiment"], 22), 10, bold=True)
        card.line(short(s.get("room") or fmt_when(s["start_time"], s["end_time"]), 26), 9, color=MUTED)
        card.benches(min(s["registered_students"], s["total_benches"]), s["total_benches"])
        buttons = None
        if s["status"] == "CHECKED_IN":
            tag = (f"Reports {s['reported']}/{s['registered_students']}", PINK)
            buttons = [("Check-Out", lambda: self.go("checkout", session=s), False)]
        elif s["status"] == "APPROVED":
            tag = (f"{s['pending']} pending", AMBER) if s["pending"] else ("Approved", MOSS)
            if local(s["start_time"]).date() <= datetime.now().astimezone().date():
                buttons = [("Open session", lambda: self._open_session(s), False)]
        else:
            tag = RES_STATUS.get(s["status"], (s["status"], MUTED))
        card.materials(s.get("materials", []), 2 if buttons else 3)
        card.finish(tag, buttons)
        return card

    def _asset_card(self, parent, a: dict) -> HomeCard:
        kind = asset_kind(a)
        label, color, icon_name = ASSET_KIND[kind]
        fav = f"asset:{a['asset_id']}"
        card = HomeCard(parent, a["name"], stock_text(a), big=True, star=self._star(fav))
        top = ctk.CTkFrame(card.body, fg_color="transparent", height=14)
        top.pack(fill="x")
        ctk.CTkLabel(top, text=a["serial_no"], font=font(11), text_color=MUTED, height=16).pack(side="left")
        if a.get("is_low_stock"):
            ctk.CTkLabel(top, text=" Low ", font=font(11, bold=True), text_color=CORAL, height=16,
                         fg_color=tint(CORAL, 0.2, WHITE), corner_radius=6).pack(side="right")
        box = ctk.CTkFrame(card.body, fg_color=FIELD, corner_radius=8, height=92)
        box.pack(fill="x", pady=(4, 0))
        ctk.CTkLabel(box, text="", image=icon(icon_name, color, 44)).place(relx=0.5, rely=0.5, anchor="center")
        if self.user["role"] == "LAB_ADMIN":
            buttons = [("Edit", lambda: self.go("assets", asset=a), True)]
        elif a["status"] == "ACTIVE":
            buttons = [("Book", lambda: self.go("bookings", asset=a), False)]
        else:
            buttons = None
        card.finish(ASSET_STATUS.get(a["status"], (a["status"], MUTED)), buttons)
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

    def _join(self, s: dict) -> None:
        JoinDialog(self.app, s, on_done=lambda r: self.app.show_tab("home", message=(
            f"Request sent for {s['experiment']} — your bench: {r['bench']}. "
            "Your instructor will approve it; you'll get a message in your Inbox.", "success")))


class InboxPage(MenuPage):
    """In-app e-mails (notifications) from database.py v2.3. Click a message to read it."""
    tab = "inbox"
    window_title = "Inbox"

    def build(self, **_):
        self.header("Inbox")
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", pady=(4, 10))
        ctk.CTkLabel(bar, text="Messages about your requests, approvals and reminders.",
                     font=font(13), text_color=MUTED).pack(side="left")
        link(bar, "Mark all as read", self._mark_all, size=13).pack(side="right")
        self.listbox = ctk.CTkFrame(self, fg_color="transparent")
        self.listbox.pack(fill="x")
        ctk.CTkLabel(self.listbox, text="Loading…", font=font(13), text_color=MUTED).pack(anchor="w")
        self.app.run_task(lambda: self.app.home_service.inbox(self.user), self._loaded,
                          lambda e: self.notice.show(str(e), "error"), owner=self)

    def _loaded(self, messages: list[dict]) -> None:
        for w in self.listbox.winfo_children():
            w.destroy()
        if not messages:
            ctk.CTkLabel(self.listbox, text="Your inbox is empty.", font=font(13),
                         text_color=MUTED).pack(anchor="w")
        for m in messages:
            self._row(m)

    def _row(self, m: dict) -> None:
        card = ctk.CTkFrame(self.listbox, fg_color=WHITE, corner_radius=8, border_width=1,
                            border_color=BORDER, cursor="hand2")
        card.pack(fill="x", pady=(0, 8))
        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x", padx=14, pady=10)
        dot = ctk.CTkLabel(head, text="", image=icon("dot", CORAL if not m["is_read"] else BORDER, 9), width=14)
        dot.pack(side="left")
        title = ctk.CTkLabel(head, text=m["title"], font=font(13, bold=not m["is_read"]), text_color=TEXT)
        title.pack(side="left", padx=(6, 0))
        when = local(m["deliver_at"])
        ctk.CTkLabel(head, text=f"{fmt_day(when)} {when:%H:%M}", font=font(12),
                     text_color=MUTED).pack(side="right")
        body = ctk.CTkFrame(card, fg_color="transparent")
        ctk.CTkLabel(body, text=f"To: {m.get('recipient_email') or ''}", font=font(12),
                     text_color=MUTED, anchor="w").pack(fill="x")
        ctk.CTkLabel(body, text=m["body"], font=font(13), text_color=TEXT, justify="left", anchor="w",
                     wraplength=700).pack(fill="x", pady=(6, 0))

        def toggle(_e=None):
            if body.winfo_ismapped():
                body.pack_forget()
                return
            body.pack(fill="x", padx=36, pady=(0, 12))
            if not m["is_read"]:
                m["is_read"] = True
                title.configure(font=font(13))
                dot.configure(image=icon("dot", BORDER, 9))
                self.app.run_task(lambda: self.app.home_service.mark_read(self.user, m["notification_id"]),
                                  lambda _r: self.app.refresh_badges(), lambda _e: None)
        bind_all(head, "<Button-1>", toggle)

    def _mark_all(self) -> None:
        self.app.run_task(lambda: self.app.home_service.mark_all_read(self.user),
                          lambda _r: self.app.show_tab("inbox"), lambda e: self.notice.show(str(e), "error"),
                          owner=self)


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
        link(inner, " Back to Home", lambda: self.go("home"), image=icon("chev_left", MOSS, 12),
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


# =====================================================================
# 9d) SMALL POP-UP WINDOWS  (join a session, restock, confirm)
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


class JoinDialog(Dialog):
    """FR-06: the student confirms name + e-mail, gets the first free bench, request -> PENDING_APPROVAL."""

    def __init__(self, app, session: dict, on_done: Callable):
        super().__init__(app, "Join lab session")
        self.session, self.on_done = session, on_done
        s = session
        info = ctk.CTkFrame(self.body, fg_color=FIELD, corner_radius=8)
        info.pack(fill="x", pady=(0, 10))
        for text, bold in ((s["experiment"], True), (fmt_when(s["start_time"], s["end_time"]), False),
                           (f"{s['instructor']} · {s.get('room') or ''}".strip(" ·"), False),
                           (s.get("target_group") or "", False)):
            if text:
                ctk.CTkLabel(info, text=text, font=font(13, bold=bold), text_color=TEXT if bold else MUTED,
                             anchor="w").pack(fill="x", padx=12, pady=(6 if bold else 0, 0))
        ctk.CTkLabel(info, text=f"{s['free_benches']} of {s['total_benches']} benches free",
                     font=font(12), text_color=MOSS, anchor="w").pack(fill="x", padx=12, pady=(0, 8))
        ctk.CTkLabel(self.body, text="Confirm who you are", font=font(13, bold=True),
                     text_color=TEXT).pack(anchor="w")
        self.name = PillEntry(self.body, "Full name, e.g. Ayşe Yılmaz")
        self.name.pack(fill="x", pady=(6, 8))
        self.email = PillEntry(self.body, "University e-mail", on_enter=self.submit)
        self.email.pack(fill="x")
        ctk.CTkLabel(self.body, text="You get the first free bench. Your instructor approves the request.",
                     font=font(12), text_color=MUTED, wraplength=390, justify="left").pack(anchor="w", pady=(8, 0))
        self.ok = self.add_buttons("Send request", self.submit)

    def submit(self) -> None:
        self.ok.configure(state="disabled", text="Sending…")
        self.app.run_task(lambda: self.app.home_service.join_session(
            self.app.current_user, self.session["session_id"], self.name.get(), self.email.get()),
            self._ok, self._fail)

    def _ok(self, result: dict) -> None:
        self.destroy()
        self.on_done(result)

    def _fail(self, exc: Exception) -> None:
        if self.winfo_exists():
            self.ok.configure(state="normal", text="Send request")
            self.msg.show(str(exc), "error")
            self._center(440)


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


# =====================================================================
# 9e) LEFT MENU AFTER SIGN-IN  (role tabs with badges, avatar, sign out)
# =====================================================================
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
        for icon_name, label, key in MENU_RAIL[user["role"]]:
            item = ctk.CTkFrame(self, fg_color="transparent", cursor="hand2")
            item.pack(pady=(0, 6))
            holder = ctk.CTkFrame(item, fg_color="transparent", width=64, height=26)
            holder.pack()
            holder.pack_propagate(False)
            img = ctk.CTkLabel(holder, text="", width=30, height=24)
            img.place(relx=0.5, rely=0.5, anchor="center")
            lbl = ctk.CTkLabel(item, text=label, font=font(12, bold=True), height=15 if "\n" not in label else 30,
                               justify="center")
            lbl.pack()
            badge = ctk.CTkLabel(holder, text="", fg_color=CORAL, text_color=WHITE, corner_radius=8,
                                 font=font(10, bold=True), width=18, height=16)
            bind_all(item, "<Button-1>", lambda _e, k=key: app.show_tab(k))
            self.items[key] = (img, lbl, icon_name, badge)
        # spacer: height=1, otherwise CTkFrame asks for 200 px and pushes Sign out off small screens
        ctk.CTkFrame(self, fg_color="transparent", height=1).pack(fill="both", expand=True)
        accent = ROLES[user["role"]]["accent"]
        av = ctk.CTkFrame(self, fg_color=tint(accent, 0.35, WHITE), corner_radius=16, width=32, height=32)
        av.pack(pady=(0, 6))
        av.pack_propagate(False)
        ctk.CTkLabel(av, text=initials(user["full_name"]), font=font(13, bold=True), text_color=TEXT).place(
            relx=0.5, rely=0.5, anchor="center")
        out = ctk.CTkFrame(self, fg_color="transparent", cursor="hand2")
        out.pack(pady=(0, 10))
        ctk.CTkLabel(out, text="", image=icon("logout", TEXT, 20), height=22).pack()
        ctk.CTkLabel(out, text="Sign out", font=font(12, bold=True), height=15).pack()
        bind_all(out, "<Button-1>", lambda _e: app.sign_out())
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
             "home": HomePage, "inbox": InboxPage, "tab": ComingSoonPage, "member1": Member1Page}

    def __init__(self, auth: Optional[AuthService] = None):
        ctk.set_appearance_mode("light")
        super().__init__(fg_color=BG)
        self.auth = auth or AuthService()                  # business layer (models_patterns.py)
        self.home_service = HomeService(self.auth)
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
            item = ctk.CTkFrame(self.rail, fg_color="transparent", cursor="hand2")
            item.pack(pady=(0, 14))
            img = ctk.CTkLabel(item, text="")
            img.pack()
            lbl = ctk.CTkLabel(item, text=text, font=font(13, bold=True), height=18)
            lbl.pack()
            bind_all(item, "<Button-1>", lambda _e, t=target: self.show(t, role=self.last_role))
            self.nav_items[key] = (img, lbl, icon_name)

    def _setup_scrolling(self) -> None:
        """Mouse wheel AND touchpad scroll the page from anywhere on it.
        (CustomTkinter ignores the small steps a laptop touchpad sends, so we handle it here.)"""
        self.content._parent_canvas.configure(yscrollincrement=1)     # 1 unit = 1 pixel
        self._wheel_rest = 0.0
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.unbind_all(seq)
            self.bind_all(seq, self._on_wheel, add="+")

    def _on_wheel(self, event) -> None:
        canvas = self.content._parent_canvas
        try:
            widget = self.winfo_containing(event.x_root, event.y_root)
        except (KeyError, TypeError):
            return
        if widget is None or not self.content._check_if_valid_scroll(widget):
            return
        if canvas.yview() == (0.0, 1.0):              # page fits, nothing to scroll
            return
        if getattr(event, "num", None) == 4:            # Linux wheel up
            pixels = -60.0
        elif getattr(event, "num", None) == 5:          # Linux wheel down
            pixels = 60.0
        else:                                           # Windows: 120 per notch, touchpad: small steps
            pixels = -event.delta * (0.5 if sys.platform == "win32" else 15)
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
        """Open a tab of the left menu: home | inbox | Member 1 tabs | other keys -> coming-soon page."""
        if key in ("home", "inbox"):
            self.show(key, **kwargs)
        elif key in MEMBER1_TABS:
            self.show("member1", tab=key, **kwargs)
        else:
            self.show("tab", tab=key, **kwargs)

    def refresh_badges(self) -> None:
        """Red numbers on the menu (Inbox, Approvals, Stock Alerts, Petitions). Every 30 s."""
        if self.current_user is None or self.menu_rail is None:
            return
        user, rail = self.current_user, self.menu_rail

        def done(counts):
            if rail is self.menu_rail and rail.winfo_exists():
                rail.set_badges(counts)
        self.run_task(lambda: self.home_service.badges(user), done, lambda _e: None)
        if self._badge_job:
            self.after_cancel(self._badge_job)
        self._badge_job = self.after(30000, self.refresh_badges)

    def sign_out(self) -> None:
        self.current_user = None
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
        thread.start()

        def poll():
            if thread.is_alive():
                self.after(50, poll)
                return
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
