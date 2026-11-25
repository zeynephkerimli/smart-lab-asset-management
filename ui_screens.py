"""
ui_screens.py — Login screens (Member 2)
========================================
Smart Lab Asset Management System

Screens (design v14-final, Form Hub style, green palette):
    0  Start page        -> choose sign-in type (4 role cards + "Create account")
    1  Sign In           -> one page per role (Undergraduate / Graduate / Instructor / Lab Admin)
    2  Sign Up           -> students only (Undergraduate / Graduate)
    3  Reset Password    -> "Generate one for me" or "I'll choose my own"
    4  Help              -> FAQ + quick links
    5  Main menu         -> placeholder for now (step 4 of the project)

Rules from the report:
    * UI only in this file. No SQL here: every database call goes through database.py.
    * LoginLogic (below) has no GUI code, so test_suite.py can test it with pytest,
      e.g. FR-01 "wrong password is rejected".

Login (database.py v2.3):
    * Students (UNDERGRAD, GRAD)       -> student number + password
    * Staff (INSTRUCTOR, LAB_ADMIN)    -> e-mail + password

Needs:  pip install customtkinter pillow python-dotenv psycopg2-binary
"""

from __future__ import annotations

import json
import secrets
import sys
import threading
from pathlib import Path
from typing import Callable, Optional

import customtkinter as ctk
from PIL import Image, ImageDraw

from database import DatabaseError, get_db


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

FONT_FAMILY = "Segoe UI" if sys.platform == "win32" else "Inter"


def font(size: int = 13, bold: bool = False, underline: bool = False,
         family: str = FONT_FAMILY) -> ctk.CTkFont:
    return ctk.CTkFont(family=family, size=size, weight="bold" if bold else "normal",
                       underline=underline)


# =====================================================================
# 2) ROLES  (texts for each sign-in type)
# =====================================================================
ROLES: dict[str, dict] = {
    "UNDERGRAD": {
        "title": "Undergraduate Student", "tag": "Student", "dot": SAGE, "icon": "user_check",
        "card_desc": "Join lab sessions led by your instructor",
        "is_student": True,
        "login_label": "Student number", "login_hint": "e.g. 220101001",
        "id_label": "Student number", "id_hint": "e.g. 220101001",
        "lead": "Use your student number and password.",
        "hello": "Welcome back!",
        "sub": "Join your instructor's lab session, pick a bench and check in with QR.",
        "features": [("calendar", "Lab Sessions"), ("doc", "Experiment Templates"),
                     ("qr", "QR Check-In"), ("chat", "Feedback & Petitions")],
    },
    "GRAD": {
        "title": "Graduate Student", "tag": "Student", "dot": SAGE, "icon": "cap",
        "card_desc": "Book equipment for research and thesis work",
        "is_student": True,
        "login_label": "Student number", "login_hint": "e.g. GR2401005",
        "id_label": "Student number", "id_hint": "e.g. GR2401005",
        "lead": "Use your student number and password.",
        "hello": "Welcome back, researcher!",
        "sub": "Book benches and devices for your research or thesis work, any time.",
        "features": [("calendar", "Bookings"), ("box", "Inventory"),
                     ("qr", "QR Check-In"), ("chat", "Feedback & Petitions")],
    },
    "INSTRUCTOR": {
        "title": "Instructor", "tag": "Staff", "dot": SAGE2, "icon": "staff",
        "card_desc": "Run lab sessions and approve requests",
        "is_student": False,
        "login_label": "E-mail", "login_hint": "e.g. elif.kaya@example.edu",
        "id_label": "Staff ID", "id_hint": "e.g. IN0001",
        "lead": "Use your university e-mail and password.",
        "hello": "Welcome back, instructor!",
        "sub": "Open lab sessions, approve student requests and confirm check-outs.",
        "features": [("calendar", "Lab Sessions"), ("approve", "Approvals"),
                     ("logout", "Check-Out"), ("box", "Inventory")],
        "account_note": "Staff accounts are created by the Lab Admin.",
    },
    "LAB_ADMIN": {
        "title": "Lab Admin", "tag": "Staff", "dot": MOSS, "icon": "box",
        "card_desc": "Manage inventory, alerts and reports",
        "is_student": False,
        "login_label": "E-mail", "login_hint": "e.g. mehmet.ozturk@example.edu",
        "id_label": "Admin ID", "id_hint": "e.g. LA0001",
        "lead": "Use your university e-mail and password.",
        "hello": "Lab control center",
        "sub": "Manage the inventory, watch stock and breakage alerts, and handle reports.",
        "features": [("box", "Inventory"), ("bell", "Stock Alerts"),
                     ("chart", "Reports"), ("users", "Users")],
        "account_note": "Admin accounts are set up by the department.",
    },
}
ROLE_ORDER = ["UNDERGRAD", "GRAD", "INSTRUCTOR", "LAB_ADMIN"]

# FR-01: tabs each role may see in the main menu (main menu = step 4)
MENU_TABS: dict[str, list[str]] = {
    role: ["Home"] + [name for _, name in info["features"]] + ["Inbox"]
    for role, info in ROLES.items()
}

DEPARTMENTS = ["Chemistry", "Chemical Engineering", "Biology", "Physics"]
MIN_PASSWORD = 6   # database.py accepts 4, the sign-up design asks for 6

CONNECTION_MESSAGE = "Cannot connect to the database. Check your internet connection and try again."
NO_URL_MESSAGE = "DATABASE_URL is missing. Check the .env file in the project folder."


# =====================================================================
# 3) LOGIN LOGIC  (no GUI code here -> easy to test with pytest)
# =====================================================================
class LoginError(Exception):
    """A message that can be shown on the screen.
    kind: "empty" | "wrong" | "wrong_role" | "connection" | "error" """

    def __init__(self, message: str, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


def _friendly(exc: Exception) -> LoginError:
    text = str(exc)
    print(f"[database] {text}")           # the full reason, for the terminal (not shown on screen)
    if "DATABASE_URL" in text:
        return LoginError(NO_URL_MESSAGE, "connection")
    if text.startswith("Cannot connect") or "server closed" in text or "connection already closed" in text:
        return LoginError(CONNECTION_MESSAGE, "connection")
    if "already exists" in text:
        return LoginError("This student number or e-mail is already registered. "
                          "Try signing in, or use \u201cForgot password?\u201d.", "error")
    return LoginError(text, "error")


def _lc(label: str) -> str:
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


class LoginLogic:
    """Sign in / sign up / forgotten password. Talks only to database.py."""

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
        info = ROLES[role]
        login = login.strip()
        if not login or not password:
            raise LoginError(f"Please enter your {_lc(info['login_label'])} and password.", "empty")
        if info["is_student"] and "@" in login:
            raise LoginError("Students sign in with their student number, not their e-mail.", "wrong")
        if not info["is_student"] and "@" not in login:
            raise LoginError("Instructors and the Lab Admin sign in with their e-mail address.", "wrong")

        user = self._call(lambda: self.db.authenticate(login, password))
        if user is None:
            raise LoginError(f"That {_lc(info['login_label'])} or password is not correct. "
                             "Please try again.", "wrong")
        if user["role"] != role:          # e.g. a Graduate number on the Undergraduate page
            raise LoginError(f"This account is not {_a(info['title'])} account. "
                             "Go back and choose the right sign-in type.", "wrong_role")
        return user

    # ---- Sign Up (students only) ---------------------------------------
    def sign_up(self, role: str, full_name: str, school_no: str, email: str,
                password: str, confirm: str, department: str,
                phone: str = "", class_year: Optional[int] = None,
                semester: Optional[int] = None) -> dict:
        if role not in ("UNDERGRAD", "GRAD"):
            raise LoginError("Only students can create an account here.")
        full_name, school_no, email, phone = (full_name.strip(), school_no.strip(),
                                              email.strip(), phone.strip())
        if not (full_name and school_no and email and password):
            raise LoginError("Please fill in full name, student number, e-mail and password.", "empty")
        if "@" not in email or "." not in email.split("@")[-1]:
            raise LoginError("E-mail address is not valid.")
        if len(password) < MIN_PASSWORD:
            raise LoginError(f"Password must be at least {MIN_PASSWORD} characters.")
        if password != confirm:
            raise LoginError("The two passwords are not the same.")
        if role == "UNDERGRAD":
            if not class_year or not semester:
                raise LoginError("Please choose your class year and semester.", "empty")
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
        info = ROLES[role]
        id_no, email = id_no.strip(), email.strip()
        if not id_no or not email:
            raise LoginError(f"Please enter your {_lc(info['id_label'])} and e-mail.", "empty")
        if len(new_password) < MIN_PASSWORD:
            raise LoginError(f"Password must be at least {MIN_PASSWORD} characters.")
        users = self._call(lambda: self.db.get_users(role))
        match = next((u for u in users
                      if u["school_no"] == id_no and (u["email"] or "").lower() == email.lower()),
                     None)
        if match is None:
            raise LoginError(f"No {info['title']} account has that {_lc(info['id_label'])} "
                             "and e-mail. Check both and try again.", "wrong")
        self._call(lambda: self.db.reset_password(match["user_id"], new_password))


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

    def add(self, widget, **pack):
        widget.pack(fill="x", padx=12, pady=(0, 12), **pack)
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
        self.bar.configure(fg_color=SAGE if kind in ("success", "info") else MOSS)
        name = {"success": "check", "info": "key"}.get(kind, "alert")
        self.icon_lbl.configure(image=icon(name, MOSS if kind == "success" else TEXT, 20))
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

    def side_section(self, parent, title: str, subtitle: str = "") -> ctk.CTkFrame:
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
        if subtitle:
            ctk.CTkLabel(rows, text=subtitle, font=font(13), text_color=MUTED).pack(anchor="w", pady=(0, 4))
        return rows

    def side_row(self, parent, icon_name: str, text: str, command: Optional[Callable] = None,
                 is_link: bool = False) -> None:
        row = ctk.CTkFrame(parent, fg_color=FIELD, corner_radius=6, height=40, width=226)
        row.pack(fill="x", pady=4)
        row.pack_propagate(False)
        ctk.CTkLabel(row, text="", image=icon(icon_name, MOSS, 18)).pack(side="left", padx=(12, 8))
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

    def form_header(self, form, title: str, hello: str, sub: str) -> ctk.CTkFrame:
        ctk.CTkLabel(form, text=title, font=font(15, bold=True), text_color=TEXT,
                     anchor="w").pack(fill="x", padx=14, pady=(10, 8))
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

    def set_busy(self, button: ctk.CTkButton, busy: bool, text: str) -> None:
        self.busy = busy
        button.configure(state="disabled" if busy else "normal", text=text)

    def show_error(self, box: MessageBox, exc: Exception) -> None:
        if isinstance(exc, LoginError):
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
            card = self._card(info["title"], info["card_desc"], info["icon"], info["tag"], info["dot"],
                              lambda r=role: self.app.show("signin", role=r))
            self.cards.append(("staff" if role in ("INSTRUCTOR", "LAB_ADMIN") else "student", card))
        new = self._card("Create account", "Students only", None, None, None,
                         lambda: self.app.show("signup"))
        self.cards.append(("student", new))
        self._layout_cards("all")

        ctk.CTkLabel(self, text="Need help?", font=font(16, bold=True),
                     text_color=TEXT).pack(anchor="w", pady=(22, 10))
        chips = ctk.CTkFrame(self, fg_color="transparent")
        chips.pack(anchor="w")
        self.chips: dict[str, ctk.CTkButton] = {}
        for key, text, img in (("all", "All", None),
                               ("forgot", "Forgot password", icon("key", MOSS, 16)),
                               ("student", "Students", icon("dot", SAGE, 14)),
                               ("staff", "Staff", icon("dot", MOSS, 14))):
            b = ctk.CTkButton(chips, text=text, image=img, compound="left", height=36, corner_radius=18,
                              border_width=1, font=font(14), width=60,
                              command=lambda k=key: self._chip(k))
            b.pack(side="left", padx=(0, 10))
            self.chips[key] = b
        self._chip("all")
        ctk.CTkLabel(self, text="Instructor and Lab Admin accounts are created by the Lab Admin.",
                     font=font(13), text_color=MUTED).pack(anchor="w", pady=(14, 0))

    def _card(self, title, desc, icon_name, tag, dot, command) -> ctk.CTkFrame:
        card = ctk.CTkFrame(self.card_row, fg_color="transparent")
        thumb = ctk.CTkFrame(card, fg_color=WHITE, corner_radius=10, border_width=2,
                             border_color=BORDER, height=150)
        thumb.pack(fill="x")
        thumb.pack_propagate(False)
        if icon_name:
            box = ctk.CTkFrame(thumb, fg_color=FIELD, corner_radius=8, height=68)
            box.pack(fill="x", padx=14, pady=(14, 8))
            box.pack_propagate(False)
            ctk.CTkLabel(box, text="", image=icon(icon_name, MOSS, 30)).place(relx=0.5, rely=0.5, anchor="center")
            for width in (88, 56):
                ctk.CTkFrame(thumb, fg_color=FIELD, height=6, width=width, corner_radius=3).pack(
                    anchor="w", padx=14, pady=(0, 6))
            chip = ctk.CTkFrame(thumb, fg_color=WHITE, corner_radius=12, border_width=1, border_color=BORDER)
            chip.pack(anchor="w", padx=10)
            ctk.CTkLabel(chip, text=f" {tag}", image=icon("dot", dot, 12), compound="left",
                         font=font(12), text_color=TEXT, height=22).pack(padx=(8, 10), pady=1)
        else:
            inner = ctk.CTkFrame(thumb, fg_color="transparent")
            inner.place(relx=0.5, rely=0.47, anchor="center")
            ctk.CTkLabel(inner, text="", image=icon("plus_circle", TEXT, 40)).pack()
            ctk.CTkLabel(inner, text="New Account", font=font(13), text_color=MUTED).pack(pady=(4, 0))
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

        rows = self.side_section(side, "What you can do", info["title"])
        for icon_name, text in info["features"]:
            self.side_row(rows, icon_name, text)
        if info["is_student"]:
            rows = self.side_section(side, "New here?")
            self.side_row(rows, "signup", "Create an account", lambda: self.app.show("signup"), is_link=True)
        else:
            rows = self.side_section(side, "Account")
            self.side_note(rows, info["account_note"])

        fields = self.form_header(form, f"{info['title']} — Sign In", info["hello"], info["sub"])
        card = FieldCard(fields, info["login_label"])
        card.pack(fill="x", pady=(0, 10))
        self.login = card.add(PillEntry(card, info["login_hint"], on_enter=self.submit))
        card = FieldCard(fields, "Password")
        card.pack(fill="x")
        self.password = card.add(PillEntry(card, "Your password", secret=True, on_enter=self.submit))

        row = ctk.CTkFrame(fields, fg_color="transparent")
        row.pack(fill="x", pady=(12, 10))
        self.remember = ctk.CTkCheckBox(row, text="Remember me", font=font(13), text_color=TEXT,
                                        fg_color=MOSS, hover_color=MOSS_HOVER, border_color="#9A9A9A",
                                        corner_radius=4, border_width=2, checkbox_width=18, checkbox_height=18)
        self.remember.pack(side="left")
        link(row, "Forgot password?", lambda: self.app.show("reset", role=role)).pack(side="right")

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
        self.app.run_task(lambda: self.app.logic.sign_in(self.role, login, password),
                          self._ok, self._fail, owner=self)

    def _ok(self, user: dict) -> None:
        save_remembered(self.role, self.login.get().strip() if self.remember.get() else None)
        self.app.open_main_menu(user)

    def _fail(self, exc: Exception) -> None:
        self.set_busy(self.button, False, "Sign In")
        self.show_error(self.message, exc)
        if isinstance(exc, LoginError) and exc.kind == "wrong":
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
        self.side_row(rows, "user_check", "Undergraduate Student")
        self.side_row(rows, "cap", "Graduate Student")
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
        self.class_year = c1.add(pill_menu(c1, ["1", "2", "3", "4"], command=self._year_changed))
        self.semester = c2.add(pill_menu(c2, ["1", "2"]))

        self.pw_row = self.grid_pair(f)
        c1, c2 = FieldCard(self.pw_row, "Password"), FieldCard(self.pw_row, "Confirm password")
        c1.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        c2.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        self.password = c1.add(PillEntry(c1, f"At least {MIN_PASSWORD} characters", secret=True))
        self.confirm = c2.add(PillEntry(c2, "Repeat password", secret=True, on_enter=self.submit))

        self.button = primary_button(f, "Create Account", self.submit)
        self.button.pack(fill="x")
        self.message = MessageBox(f)

    def _kind_changed(self, value: str) -> None:
        if value == "Undergraduate":
            self.year_row.pack(fill="x", pady=(0, 10), before=self.pw_row)
        else:
            self.year_row.pack_forget()

    def _year_changed(self, value: str) -> None:
        year = int(value)                         # class 3 -> semester 5 or 6
        options = [str(2 * year - 1), str(2 * year)]
        self.semester.configure(values=options)
        self.semester.set(options[0])

    def submit(self) -> None:
        if self.busy:
            return
        self.message.hide()
        role = "UNDERGRAD" if self.kind.get() == "Undergraduate" else "GRAD"
        data = dict(role=role, full_name=self.full_name.get(), school_no=self.school_no.get(),
                    email=self.email.get(), password=self.password.get(), confirm=self.confirm.get(),
                    department=self.department.get(), phone=self.phone.get(),
                    class_year=int(self.class_year.get()), semester=int(self.semester.get()))
        self.set_busy(self.button, True, "Creating account…")
        self.app.run_task(lambda: self.app.logic.sign_up(**data), self._ok, self._fail, owner=self)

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
            rows.append(("Class / Semester", f"{user['class_year']} / {user['semester']}"))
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
        titles = [ROLES[r]["title"] for r in ROLE_ORDER]
        menu = pill_menu(rows, titles, command=lambda t: self.app.show(
            "reset", role=ROLE_ORDER[titles.index(t)]))
        menu.set(info["title"])
        menu.pack(fill="x", pady=(2, 6))
        self.side_row(rows, "user_check", "1. Confirm who you are")
        self.side_row(rows, "key", "2. Pick a new password")
        self.side_row(rows, "signin", "3. Sign in again")
        rows = self.side_section(side, "Remembered it?")
        self.side_row(rows, "signin", "Back to sign in", lambda: self.app.show("signin", role=role), is_link=True)

        f = self.form_header(form, f"{info['title']} — Reset Password", "Forgot your password?",
                             f"Enter your {_lc(info['id_label'])} and e-mail exactly as registered, "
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
        self.repeat_pw = c2.add(PillEntry(c2, "Repeat password", secret=True, on_enter=self.submit))

        self.button = primary_button(f, "Generate New Password", self.submit)
        self.button.pack(fill="x")
        self.message = MessageBox(f)
        self._mode_changed(self.GENERATE)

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
            lambda: self.app.logic.reset_forgotten_password(self.role, id_no, email, new_password),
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


class MainMenuPage(Page):
    """Placeholder after a successful sign-in. The real main menu is step 4."""
    window_title = "Main Menu"
    nav = ""

    def build(self, user: dict, **_):
        info = ROLES[user["role"]]
        first = user["full_name"].split()[-2] if user["full_name"].startswith(("Prof.", "Dr.")) \
            else user["full_name"].split()[0]
        self.heading(f"Hello, {first}!", f"Signed in as {info['title']}.")
        panel = ctk.CTkFrame(self, fg_color=WHITE, corner_radius=4, border_width=1, border_color=BORDER)
        panel.pack(fill="x")
        f = self.form_header(panel, "Main menu (coming in step 4)", user["full_name"],
                             f"{user.get('email') or ''}  ·  {user.get('department') or ''}")
        ctk.CTkLabel(f, text="Tabs for this role (FR-01):", font=font(13, bold=True),
                     text_color=TEXT).pack(anchor="w", pady=(0, 6))
        tabs = ctk.CTkFrame(f, fg_color="transparent")
        tabs.pack(anchor="w")
        for name in MENU_TABS[user["role"]]:
            ctk.CTkLabel(tabs, text=name, font=font(13), fg_color=FIELD, corner_radius=14,
                         text_color=TEXT, height=30).pack(side="left", padx=(0, 6), ipadx=10)
        btn = ctk.CTkButton(f, text="Sign out", image=icon("logout", MOSS, 16), compound="left",
                            command=self.app.sign_out, height=36, corner_radius=18, fg_color=WHITE,
                            hover_color=FIELD, border_width=1, border_color=MOSS, text_color=MOSS,
                            font=font(13, bold=True), width=130)
        btn.pack(anchor="w", pady=(16, 0))


# =====================================================================
# 8) APP WINDOW  (left icon rail + page area)
# =====================================================================
class SmartLabApp(ctk.CTk):
    PAGES = {"start": StartPage, "signin": SignInPage, "signup": SignUpPage,
             "reset": ResetPage, "help": HelpPage, "menu": MainMenuPage}

    def __init__(self, logic: Optional[LoginLogic] = None):
        ctk.set_appearance_mode("light")
        super().__init__(fg_color=BG)
        self.logic = logic or LoginLogic()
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

    def _set_nav(self, active: str) -> None:
        for key, (img, lbl, icon_name) in self.nav_items.items():
            color = MOSS if key == active else TEXT
            img.configure(image=icon(icon_name, color, 26))
            lbl.configure(text_color=color)

    def show(self, name: str, **kwargs) -> None:
        """Open a page: start | signin | signup | reset | help | menu."""
        if self.page is not None:
            self.page.destroy()
        page_class = self.PAGES[name]
        self.page = page_class(self, **kwargs)
        self.page.pack(fill="both", expand=True, padx=26, pady=20)
        self.title(f"Smart Lab Asset Management — {page_class.window_title}")
        self._set_nav(page_class.nav)
        self.content._parent_canvas.yview_moveto(0)

    def open_main_menu(self, user: dict) -> None:
        self.current_user = user
        self.rail.grid_remove()
        self.show("menu", user=user)

    def sign_out(self) -> None:
        self.current_user = None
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
            if self.logic._db is not None:
                self.logic._db.close()
        finally:
            self.destroy()
