"""
qr_scan_view.py - Member 3: visible QR scan SIMULATION (no real camera, scope frozen at M1).
Same colours and fonts as ui_screens.py (team theme).

The window shows step by step what a real scanner does:
  1. Camera on        dark camera picture with a green frame
  2. Label in view    the QR label moves into the frame (the user picks which label)
  3. QR detected      the 3 finder squares (corners) are marked
  4. Decoding         a scan line moves over the code, the modules are read
  5. Decoded text     the serial number is shown, e.g. BNC-02
"Use this code" gives the serial to the screen, which then checks it with the services.
If zxing-cpp is installed (pip install zxing-cpp) the picture is really decoded,
otherwise the encoded text is used (simulation).

Usage:
    QRScanDialog(master, choices=[("Your bench - Lab Bench 2", "BNC-02"), ...],
                 on_result=lambda serial: ...)
    choices[i][1] = None means an unreadable (dirty / scratched) label.
"""
from __future__ import annotations

import random
import tkinter as tk

import customtkinter as ctk
import qrcode
from PIL import Image, ImageDraw, ImageTk
from qrcode.constants import ERROR_CORRECT_M

from inventory_common import bring_to_front
from ui_screens import (CORAL, FIELD, FIELD_HOVER, MOSS, MOSS_HOVER, MUTED, TEXT, WHITE, font, icon,
                        pill_menu)

CARD, GREEN, GREEN_TEXT, TEXT_ERR, TEXT_MUTED = WHITE, MOSS, MOSS, CORAL, MUTED
ICON_CHECK, ICON_WARN, DASH = "\u2713", "\u26a0", "\u2014"
MONO = ("Consolas", 24, "bold")
PRIMARY_BTN = dict(fg_color=MOSS, hover_color=MOSS_HOVER, text_color=WHITE, corner_radius=20, height=40)
SECONDARY_BTN = dict(fg_color=FIELD, hover_color=FIELD_HOVER, text_color=TEXT, corner_radius=20)

VIEW = 320                 # camera picture size (px)
CAMERA_BG = "#1C1F1B"
STEP_TEXTS = ["Starting camera", "Looking for a QR code", "QR code detected (3 finder squares)",
              "Decoding the modules", "Reading the serial number"]
WAIT, RUN, DONE, FAIL = "○", "✱", ICON_CHECK, ICON_WARN


def qr_picture(text: str, size: int) -> tuple[Image.Image, int, int]:
    """QR image + module count + border (to find the finder squares)."""
    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_M, box_size=10, border=2)
    qr.add_data(text)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB").resize((size, size), Image.NEAREST)
    return img, qr.modules_count, 2


def decode(img: Image.Image, fallback: str | None) -> tuple[str | None, str]:
    """(text, decoder name). Tries a real decoder first."""
    try:
        import zxingcpp
        found = zxingcpp.read_barcodes(img)
        return (found[0].text if found else None), "zxing-cpp"
    except ImportError:
        return fallback, "simulated"


class QRScanDialog(ctk.CTkToplevel):
    def __init__(self, master, choices, on_result, title="Scan QR code", hint=None):
        super().__init__(master)
        self.title(f"{title} {DASH} simulation")
        self.geometry("760x470")
        self.resizable(False, False)
        self.configure(fg_color=CARD)
        self.choices, self.on_result = choices, on_result
        self.result, self.job, self.photo = None, None, None
        bring_to_front(self, master)
        self.after(200, self._grab)

        left = ctk.CTkFrame(self, fg_color="transparent")
        left.pack(side="left", padx=(20, 10), pady=20, anchor="n")
        self.canvas = tk.Canvas(left, width=VIEW, height=VIEW, bg=CAMERA_BG, highlightthickness=0)
        self.canvas.pack()
        self.cam_note = ctk.CTkLabel(left, text="Camera (simulated)", text_color=TEXT_MUTED, font=font(12))
        self.cam_note.pack(pady=(6, 0))

        right = ctk.CTkFrame(self, fg_color="transparent")
        right.pack(side="left", fill="both", expand=True, padx=(10, 20), pady=20)
        ctk.CTkLabel(right, text=f"  {title}", image=icon("qr", MOSS, 22), compound="left",
                     font=font(18, bold=True), text_color=TEXT, anchor="w").pack(fill="x")
        ctk.CTkLabel(right, text=hint or "Hold the QR label in front of the camera.", text_color=TEXT_MUTED,
                     anchor="w", wraplength=360, justify="left").pack(fill="x", pady=(2, 10))
        ctk.CTkLabel(right, text="Label in front of the camera (simulation):", font=font(13, bold=True),
                     text_color=TEXT, anchor="w").pack(fill="x")
        self.pick = pill_menu(right, [c[0] for c in choices])
        self.pick.configure(width=360)
        self.pick.pack(anchor="w", pady=(4, 10))

        self.step_labels = []
        for text in STEP_TEXTS:
            lb = ctk.CTkLabel(right, text=f"{WAIT}  {text}", anchor="w", text_color=TEXT_MUTED, font=font(13))
            lb.pack(fill="x", pady=1)
            self.step_labels.append(lb)
        self.decoded = ctk.CTkLabel(right, text=" ", font=MONO, anchor="w")
        self.decoded.pack(fill="x", pady=(10, 0))
        self.detail = ctk.CTkLabel(right, text=" ", text_color=TEXT_MUTED, anchor="w", font=font(12))
        self.detail.pack(fill="x")

        row = ctk.CTkFrame(right, fg_color="transparent")
        row.pack(fill="x", side="bottom")
        self.use_btn = ctk.CTkButton(row, text="Use this code", command=self.use, font=font(14, bold=True),
                                     **PRIMARY_BTN)
        self.enable_use(False)
        self.use_btn.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.again_btn = ctk.CTkButton(row, text="Scan", height=40, command=self.start, font=font(14, bold=True),
                                       **SECONDARY_BTN)
        self.again_btn.pack(side="left", fill="x", expand=True, padx=(6, 0))
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.draw_idle()
        self.after(300, self.start)

    # ------------------------------------------------------------ drawing
    def brackets(self, color=GREEN, pad=40):
        c, a, b = self.canvas, pad, VIEW - pad
        for x, y, dx, dy in ((a, a, 1, 1), (b, a, -1, 1), (a, b, 1, -1), (b, b, -1, -1)):
            c.create_line(x, y, x + 34 * dx, y, fill=color, width=4, tags="ui")
            c.create_line(x, y, x, y + 34 * dy, fill=color, width=4, tags="ui")

    def draw_idle(self):
        self.canvas.delete("all")
        self.canvas.create_text(VIEW / 2, VIEW / 2, text="camera off", fill="#6C7368")

    def noise(self):
        c = self.canvas
        c.delete("noise")
        for _ in range(70):
            x, y = random.randrange(VIEW), random.randrange(VIEW)
            g = random.choice(("#2A2E28", "#343931", "#262A24"))
            c.create_rectangle(x, y, x + 3, y + 3, fill=g, outline="", tags="noise")

    def set_step(self, n, state, text=None):
        lb = self.step_labels[n]
        color = {WAIT: TEXT_MUTED, RUN: TEXT, DONE: GREEN_TEXT, FAIL: TEXT_ERR}[state]
        lb.configure(text=f"{state}  {text or STEP_TEXTS[n]}", text_color=color,
                     font=font(13, bold=state in (RUN, FAIL)))

    def schedule(self, ms, fn):
        self.job = self.after(ms, fn)

    # ------------------------------------------------------------ animation
    def start(self):
        if self.job:
            self.after_cancel(self.job)
        self.result = None
        self.enable_use(False)
        self.again_btn.configure(state="disabled", text="Scan again")
        self.pick.configure(state="disabled")
        self.decoded.configure(text=" ", text_color=TEXT)
        self.detail.configure(text=" ")
        for i in range(len(STEP_TEXTS)):
            self.set_step(i, WAIT)
        label, self.serial = next(c for c in self.choices if c[0] == self.pick.get())
        size = 200
        self.img, self.modules, self.border = qr_picture(self.serial or "SMUDGED", size)
        if self.serial is None:                           # unreadable label: draw dirt on it
            d = ImageDraw.Draw(self.img)
            for _ in range(9):
                x, y = random.randrange(20, size - 40), random.randrange(20, size - 40)
                d.ellipse((x, y, x + random.randrange(30, 60), y + random.randrange(20, 45)), fill="#8E8A7E")
        self.qr_size = size
        self.canvas.delete("all")
        self.set_step(0, RUN)
        self.camera_frames(0)

    def camera_frames(self, n):
        self.noise()
        if n == 0:
            self.brackets()
        if n < 6:
            return self.schedule(90, lambda: self.camera_frames(n + 1))
        self.set_step(0, DONE, "Camera on")
        self.set_step(1, RUN)
        self.slide(0)

    def slide(self, n, frames=14):
        """The label moves into the frame and gets a little smaller (coming closer)."""
        self.noise()
        t = n / frames
        size = int(self.qr_size * (1.35 - 0.35 * t))
        x = VIEW / 2 + (1 - t) * 150
        y = VIEW / 2 + (1 - t) * 40
        self.photo = ImageTk.PhotoImage(self.img.resize((size, size), Image.NEAREST).rotate(8 * (1 - t), fillcolor=CAMERA_BG))
        self.canvas.delete("qr")
        self.canvas.create_image(x, y, image=self.photo, tags="qr")
        self.canvas.tag_raise("ui")
        if n < frames:
            return self.schedule(45, lambda: self.slide(n + 1))
        self.set_step(1, DONE, "QR label in view")
        self.set_step(2, RUN)
        self.schedule(350, self.finders)

    def finders(self):
        """Mark the 3 finder squares (top-left, top-right, bottom-left)."""
        mod = self.qr_size / (self.modules + 2 * self.border)
        x0 = y0 = VIEW / 2 - self.qr_size / 2
        k = self.modules + 2 * self.border - 7 - self.border
        for i, (mx, my) in enumerate(((self.border, self.border), (k, self.border), (self.border, k))):
            ax, ay = x0 + mx * mod, y0 + my * mod
            self.after(180 * i, lambda ax=ax, ay=ay: self.winfo_exists() and self.canvas.create_rectangle(
                ax - 3, ay - 3, ax + 7 * mod + 3, ay + 7 * mod + 3, outline="#7CFC5A", width=3, tags="mark"))
        if self.serial is None:
            return self.schedule(700, lambda: self.fail(2, "Only part of the code is visible"))
        self.schedule(700, lambda: (self.set_step(2, DONE), self.set_step(3, RUN), self.scan_line(0)))

    def scan_line(self, n, frames=22):
        top = VIEW / 2 - self.qr_size / 2
        y = top + self.qr_size * n / frames
        self.canvas.delete("line")
        self.canvas.create_rectangle(top, top, VIEW - top, y, fill="#7CFC5A", stipple="gray25", outline="", tags="line")
        self.canvas.create_line(top - 10, y, VIEW - top + 10, y, fill="#7CFC5A", width=3, tags="line")
        read = int(self.modules ** 2 * n / frames)
        self.set_step(3, RUN, f"Decoding the modules  {read}/{self.modules ** 2}")
        if n < frames:
            return self.schedule(45, lambda: self.scan_line(n + 1))
        self.canvas.delete("line")
        text, decoder = decode(self.img, self.serial)
        if not text:
            return self.fail(3, "The code could not be decoded")
        self.set_step(3, DONE, f"Decoded {self.modules}x{self.modules} modules")
        self.set_step(4, DONE, "Serial number read")
        self.result = text
        self.canvas.delete("ui")
        self.brackets("#7CFC5A")
        self.decoded.configure(text=f"{ICON_CHECK} {text}", text_color=GREEN_TEXT)
        self.detail.configure(text=f"QR content = serial number of the asset   (decoder: {decoder})")
        self.enable_use(True)
        self.done_controls()

    def fail(self, step, text):
        self.set_step(step, FAIL, text)
        self.canvas.delete("ui")
        self.brackets(TEXT_ERR)
        self.decoded.configure(text=f"{ICON_WARN} Not readable", text_color=TEXT_ERR)
        self.detail.configure(text="Clean the label and scan again, or type the serial number.")
        self.done_controls()

    def done_controls(self):
        self.again_btn.configure(state="normal")
        self.pick.configure(state="normal")

    def _grab(self):
        try:
            self.grab_set()
        except Exception:          # window not visible yet / already closed
            pass

    def enable_use(self, on):
        self.use_btn.configure(state="normal" if on else "disabled", fg_color=GREEN if on else FIELD,
                               text_color_disabled=TEXT_MUTED)

    # ------------------------------------------------------------ result
    def use(self):
        serial = self.result
        self.close()
        if serial:
            self.on_result(serial)

    def close(self):
        if self.job:
            self.after_cancel(self.job)
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()
