"""
inventory_common.py — shared helpers for Member 1's screens
===========================================================
Used by inventory_screens.py, templates_screen.py and asset_management_screen.py.

* Theme constants (match the colours of ui_screens.py: green primary, light grey
  background, white cards, coloured category dots).
* Asset photos: local file  ->  photo_url  ->  drawn placeholder icon.
* QR image + printable label for an asset's serial number (FR-07).
* Small widgets used on several screens (Chip, Badge).

Asset photos
------------
Put square photos in   images/assets/   next to this file and name each one after
the asset's serial number, e.g.

    images/assets/GLS-ERL-250.png
    images/assets/DEV-BAL-001.jpg
    images/assets/BNC-01.png

One photo can serve a whole group: BNC.png is used for BNC-01 ... BNC-06 (all
lab benches) unless one of them has its own file.
.png / .jpg / .jpeg / .webp are accepted. Assets without a local file use their
photo_url (downloaded in the background); assets with neither get an icon.
"""

from __future__ import annotations

import io
import os
import sys
import threading
import urllib.request
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Optional

import customtkinter as ctk
from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps

# ----------------------------------------------------------------------
# Theme
# ----------------------------------------------------------------------
FONT = "Segoe UI" if sys.platform == "win32" else "Inter"     # same as ui_screens.py
MONO = "Consolas" if sys.platform == "win32" else "DejaVu Sans Mono"

# Same design tokens as ui_screens.py (Member 2), so every screen looks alike
BG = "#F4F4F4"            # page background
CARD = "#FFFFFF"          # card / panel background
BORDER = "#D9D9D9"
IMAGE_BG = "#E9E9E9"      # FIELD: grey box behind photos / icons
TEXT = "#111111"
MUTED = "#5F5F5F"
PRIMARY = "#5D8B4B"       # MOSS
PRIMARY_HOVER = "#4E7740"
LGREEN = "#E2EDD5"        # selected chip background
TRACK = "#E4E4E4"         # empty part of progress bars

CATEGORY_COLORS = {
    "GLASSWARE": "#5BB8E8",   # SKY
    "CHEMICAL": "#E055C3",    # PINK
    "DEVICE": "#F2B100",      # AMBER
    "BENCH": "#5D8B4B",       # MOSS
}
# Details button of a card: (fill, hover, text). Dark text on the light colours keeps it readable.
CATEGORY_BUTTON = {
    "GLASSWARE": ("#5BB8E8", "#4AA8DA", "#0E3A52"),
    "CHEMICAL": ("#E055C3", "#CC45AF", "#4A0F3E"),
    "DEVICE": ("#F2B100", "#DDA200", "#4A3500"),
    "BENCH": ("#5D8B4B", "#4E7740", "#FFFFFF"),
}
CATEGORY_LABELS = {"GLASSWARE": "Glassware", "CHEMICAL": "Chemical",
                   "DEVICE": "Device", "BENCH": "Lab Bench"}

STATUS_COLORS = {"ACTIVE": "#5D8B4B", "MAINTENANCE": "#F2B100", "FAULTY": "#E5484D"}
STATUS_LABELS = {"ACTIVE": "Active", "MAINTENANCE": "Maintenance", "FAULTY": "Faulty"}

# badge colours: (background, text)
RED = ("#FBE9E7", "#9A2A22")
AMBER = ("#FFF1DB", "#7A4A00")
GREEN = ("#EEF3E9", "#3E5E31")
GREY = ("#EFEFEF", "#4A4A4A")

UNIT_SHORT = {"PIECE": "pcs", "ML": "ml"}

IMAGE_DIR = Path(__file__).resolve().with_name("images") / "assets"
LABEL_DIR = Path(__file__).resolve().with_name("labels")


def font(size: int = 14, weight: str = "normal") -> ctk.CTkFont:
    return ctk.CTkFont(family=FONT, size=size, weight=weight)


# ----------------------------------------------------------------------
# Asset helpers
# ----------------------------------------------------------------------
def is_bench(asset: dict) -> bool:
    return asset.get("category") == "DEVICE" and str(asset.get("name", "")).startswith("Lab Bench")


def kind(asset: dict) -> str:
    """GLASSWARE / CHEMICAL / DEVICE / BENCH (benches are DEVICE assets in the DB)."""
    return "BENCH" if is_bench(asset) else asset.get("category", "DEVICE")


def num(value: Any) -> float:
    if value is None:
        return 0.0
    return float(value) if isinstance(value, (Decimal, int, float)) else float(str(value))


def fmt_qty(value: Any, unit: Optional[str] = None) -> str:
    """Decimal('40.00'), 'PIECE' -> '40 pcs';  Decimal('2.50'), 'ML' -> '2.5 ml'."""
    v = num(value)
    text = str(int(v)) if v == int(v) else f"{v:g}"
    return f"{text} {UNIT_SHORT.get(unit, '')}".strip() if unit else text


def alerts_for(asset: dict) -> list[tuple[str, tuple[str, str]]]:
    """Warnings shown on cards / table rows: [(text, (bg, fg)), ...]."""
    out = []
    if asset.get("status") == "FAULTY":
        out.append(("Faulty", RED))
    elif asset.get("status") == "MAINTENANCE":
        out.append(("Maintenance", AMBER))
    if asset.get("is_low_stock"):
        out.append(("Low stock", RED))
    if asset.get("category") == "GLASSWARE" and num(asset.get("fragility_index")) >= 1:
        out.append(("Breakage limit", AMBER))
    return out


def stock_fraction(asset: dict) -> float:
    """Bar fill: 1/3 of the bar = critical threshold, full bar = 3x threshold."""
    thr = num(asset.get("critical_threshold"))
    stock = num(asset.get("current_stock"))
    if thr <= 0:
        return 1.0 if stock > 0 else 0.0
    return max(0.0, min(1.0, stock / (thr * 3)))


# ----------------------------------------------------------------------
# Images
# ----------------------------------------------------------------------
_pil_cache: dict[str, Optional[Image.Image]] = {}     # serial -> photo (None = no photo)
_url_loading: set[str] = set()
_ctk_cache: dict[tuple, ctk.CTkImage] = {}


def _local_photo(serial: str) -> Optional[Path]:
    """images/assets/<serial>.png, else a shared photo for a group of serials:
    BNC-01 -> BNC.png (all lab benches),  GLS-ERL-250 -> GLS-ERL.png -> GLS.png."""
    parts = serial.split("-")
    for n in range(len(parts), 0, -1):
        name = "-".join(parts[:n])
        for ext in (".png", ".jpg", ".jpeg", ".webp", ".PNG", ".JPG", ".JPEG"):
            p = IMAGE_DIR / f"{name}{ext}"
            if p.exists():
                return p
    return None


def _open_square(data: Any) -> Image.Image:
    img = Image.open(data)
    img = ImageOps.exif_transpose(img).convert("RGBA")
    side = min(img.size)
    return ImageOps.fit(img, (side, side), Image.LANCZOS)      # centre-crop to a square


def get_photo(asset: dict) -> Optional[Image.Image]:
    """Square PIL photo of the asset, or None if there is none (yet)."""
    serial = asset.get("serial_no", "")
    if serial in _pil_cache:
        return _pil_cache[serial]
    path = _local_photo(serial)
    if path is not None:
        try:
            _pil_cache[serial] = _open_square(path)
        except Exception:
            _pil_cache[serial] = None
        return _pil_cache[serial]
    url = asset.get("photo_url")
    if url and serial not in _url_loading:
        _url_loading.add(serial)
        threading.Thread(target=_download, args=(serial, url), daemon=True).start()
        return None
    if "photo_url" in asset and not url:       # only cache "no photo" when we really know it
        _pil_cache[serial] = None
    return None


def _download(serial: str, url: str) -> None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "SmartLab/1.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            _pil_cache[serial] = _open_square(io.BytesIO(resp.read()))
    except Exception:
        _pil_cache[serial] = None
    finally:
        _url_loading.discard(serial)


def photo_pending(asset: dict) -> bool:
    return asset.get("serial_no", "") in _url_loading


def placeholder_icon(k: str, size: int = 256) -> Image.Image:
    """Line icon on a grey square, coloured by category (like the Home screen cards)."""
    s = size
    img = Image.new("RGBA", (s, s), IMAGE_BG)
    d = ImageDraw.Draw(img)
    c = CATEGORY_COLORS.get(k, MUTED)
    w = max(3, s // 40)
    cx, cy = s / 2, s / 2
    u = s / 10                                              # drawing unit
    if k == "GLASSWARE":                                    # flask
        d.line([(cx - u, cy - 2.4 * u), (cx + u, cy - 2.4 * u)], fill=c, width=w)
        d.line([(cx - 0.7 * u, cy - 2.4 * u), (cx - 0.7 * u, cy - 0.6 * u),
                (cx - 2.2 * u, cy + 2 * u), (cx + 2.2 * u, cy + 2 * u),
                (cx + 0.7 * u, cy - 0.6 * u), (cx + 0.7 * u, cy - 2.4 * u)], fill=c, width=w, joint="curve")
    elif k == "CHEMICAL":                                   # drop
        d.ellipse([cx - 1.6 * u, cy - 0.4 * u, cx + 1.6 * u, cy + 2.4 * u], outline=c, width=w)
        d.line([(cx - 1.45 * u, cy + 0.4 * u), (cx, cy - 2.4 * u), (cx + 1.45 * u, cy + 0.4 * u)],
               fill=c, width=w, joint="curve")
        d.rectangle([cx - 1.3 * u, cy + 0.5 * u, cx + 1.3 * u, cy + 0.9 * u], fill=IMAGE_BG)
    elif k == "BENCH":                                      # table
        d.rectangle([cx - 2.4 * u, cy - 1.2 * u, cx + 2.4 * u, cy - 0.6 * u], outline=c, width=w)
        d.line([(cx - 2.4 * u, cy + 0.2 * u), (cx + 2.4 * u, cy + 0.2 * u)], fill=c, width=w)
        for x in (cx - 1.9 * u, cx + 1.9 * u):
            d.line([(x, cy - 0.6 * u), (x, cy + 1.8 * u)], fill=c, width=w)
        d.line([(cx - 0.8 * u, cy - 1.2 * u), (cx - 0.8 * u, cy - 2 * u), (cx + 0.8 * u, cy - 2 * u),
                (cx + 0.8 * u, cy - 1.2 * u)], fill=c, width=w)
    else:                                                   # device: monitor
        d.rounded_rectangle([cx - 2.2 * u, cy - 2 * u, cx + 2.2 * u, cy + 0.8 * u], radius=u / 3,
                            outline=c, width=w)
        d.line([(cx - 1.2 * u, cy - 1 * u), (cx + 1.2 * u, cy - 1 * u)], fill=c, width=w)
        d.line([(cx - 1.2 * u, cy - 0.2 * u), (cx + 0.4 * u, cy - 0.2 * u)], fill=c, width=w)
        d.line([(cx, cy + 0.8 * u), (cx, cy + 2 * u)], fill=c, width=w)
        d.line([(cx - 1.2 * u, cy + 2 * u), (cx + 1.2 * u, cy + 2 * u)], fill=c, width=w)
    return img


def rounded(img: Image.Image, radius_frac: float = 0.07) -> Image.Image:
    """Same picture with transparent rounded corners, so no square corner pokes out of a
    rounded card (CTk cannot clip a picture to a rounded frame)."""
    img = img.convert("RGBA")
    w, h = img.size
    r = max(2, int(min(w, h) * radius_frac))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=255)
    img.putalpha(ImageChops.multiply(img.getchannel("A"), mask))
    return img


_rounded_cache: dict[tuple, Image.Image] = {}


def asset_image(asset: dict, size: int) -> ctk.CTkImage:
    """Square CTkImage with rounded corners: the photo if available, else the category icon."""
    photo = get_photo(asset)
    key = (asset.get("serial_no"), size, photo is not None)
    if key not in _ctk_cache:
        src_key = (asset.get("serial_no"), photo is not None, kind(asset))
        if src_key not in _rounded_cache:
            src = photo if photo is not None else placeholder_icon(kind(asset))
            if max(src.size) > 640:                      # big photos: shrink once, round once
                src = src.resize((640, 640), Image.LANCZOS)
            _rounded_cache[src_key] = rounded(src)
        pil = _rounded_cache[src_key]
        _ctk_cache[key] = ctk.CTkImage(light_image=pil, dark_image=pil, size=(size, size))
    return _ctk_cache[key]


def refresh_when_downloaded(widget: Any, asset: dict, size: int, tries: int = 40) -> None:
    """If the photo is still downloading, swap it into `widget` (a CTkLabel) when ready."""
    if not photo_pending(asset):
        return

    def poll(n: int) -> None:
        try:
            if not widget.winfo_exists():
                return
        except Exception:
            return
        if photo_pending(asset) and n > 0:
            widget.after(250, poll, n - 1)
        elif get_photo(asset) is not None:
            widget.configure(image=asset_image(asset, size))

    widget.after(250, poll, tries)


# ----------------------------------------------------------------------
# QR code and printable label (FR-07)
# ----------------------------------------------------------------------
def make_qr_image(serial: str, box: int = 10) -> Image.Image:
    """QR code that encodes the serial number. (Member 3's QR engine can replace this.)"""
    try:
        import qrcode
    except ImportError:                       # pip install qrcode
        img = Image.new("RGB", (300, 300), "white")
        d = ImageDraw.Draw(img)
        d.rectangle([4, 4, 295, 295], outline="black", width=4)
        d.text((20, 140), f"pip install qrcode\n{serial}", fill="black")
        return img
    qr = qrcode.QRCode(border=2, box_size=box)
    qr.add_data(serial)
    qr.make(fit=True)
    return qr.make_image(fill_color="black", back_color="white").convert("RGB")


def qr_ctk_image(serial: str, size: int) -> ctk.CTkImage:
    key = ("QR", serial, size)
    if key not in _ctk_cache:
        pil = make_qr_image(serial)
        _ctk_cache[key] = ctk.CTkImage(light_image=pil, dark_image=pil, size=(size, size))
    return _ctk_cache[key]


def _ttf(size: int, bold: bool = False) -> ImageFont.ImageFont:
    names = (["segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"] if bold
             else ["segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"])
    for n in names:
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            continue
    return ImageFont.load_default()


def make_label_image(asset: dict, lab: str = "SmartLab · Chemistry Lab A") -> Image.Image:
    """Sticker for the physical item: QR on the left, name / serial / category on the right."""
    W, H = 760, 300
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([3, 3, W - 4, H - 4], radius=18, outline="#BBBBBB", width=3)
    qr = make_qr_image(asset["serial_no"]).resize((250, 250), Image.NEAREST)
    img.paste(qr, (25, 25))
    x = 300
    d.text((x, 36), str(asset.get("name", "")), font=_ttf(32, True), fill="black")
    d.text((x, 92), str(asset["serial_no"]), font=_ttf(34, True), fill="#222222")
    sub = CATEGORY_LABELS.get(kind(asset), "")
    if asset.get("brand"):
        sub += f" · {asset['brand']}"
    d.text((x, 150), sub, font=_ttf(26), fill="#444444")
    d.text((x, 232), lab, font=_ttf(22), fill="#777777")
    return img


def print_label(asset: dict, parent: Any = None) -> Path:
    """Save labels/<serial>.png and send it to the default printer (Windows)."""
    from tkinter import messagebox

    LABEL_DIR.mkdir(parents=True, exist_ok=True)
    path = LABEL_DIR / f"{asset['serial_no']}.png"
    make_label_image(asset).save(path)
    if sys.platform.startswith("win"):
        if messagebox.askyesno("Print label", f"Label saved:\n{path}\n\nSend it to the printer now?",
                               parent=parent):
            try:
                os.startfile(str(path), "print")          # type: ignore[attr-defined]
            except OSError as exc:
                messagebox.showerror("Print label", f"Could not print: {exc}", parent=parent)
    else:
        messagebox.showinfo("Print label", f"Label saved:\n{path}", parent=parent)
    return path


# ----------------------------------------------------------------------
# Small widgets
# ----------------------------------------------------------------------
class Chip(ctk.CTkFrame):
    """Pill with a coloured dot, e.g.  ● Glassware  — clickable when `command` is given."""

    def __init__(self, master: Any, text: str, dot: Optional[str] = None,
                 command: Optional[Callable[[], None]] = None, active: bool = False,
                 size: int = 14, **kw: Any):
        super().__init__(master, corner_radius=999, border_width=1, **kw)
        self._command = command
        self._dot = None
        if dot:
            self._dot = ctk.CTkFrame(self, width=10, height=10, corner_radius=5, fg_color=dot)
            self._dot.pack(side="left", padx=(12, 6), pady=8)
        self._label = ctk.CTkLabel(self, text=text, font=font(size), text_color=TEXT, height=20)
        self._label.pack(side="left", padx=(0 if dot else 14, 14), pady=6)
        self.set_active(active)
        if command:
            for w in (self, self._label, *( [self._dot] if self._dot else [])):
                w.bind("<Button-1>", lambda _e: self._command())
                w.configure(cursor="hand2")

    def set_active(self, active: bool) -> None:
        """Selected = light green with a green border (like the FilterBar chips on Home)."""
        self.configure(fg_color=LGREEN if active else CARD,
                       border_color=PRIMARY if active else BORDER)

    def set_text(self, text: str) -> None:
        self._label.configure(text=text)


def badge(master: Any, text: str, colors: tuple[str, str], size: int = 12, **kw: Any) -> ctk.CTkLabel:
    """Filled tag such as  Low stock  /  Breakage limit."""
    return ctk.CTkLabel(master, text=f"  {text}  ", fg_color=colors[0], text_color=colors[1],
                        corner_radius=6, font=font(size, "bold"), height=22, **kw)


def box(master: Any, **kw: Any) -> ctk.CTkFrame:
    """Invisible container. width/height 1: an EMPTY CTkFrame would otherwise ask for
    200 x 200 px and leave big gaps (it grows to fit its children anyway)."""
    kw.setdefault("fg_color", "transparent")
    kw.setdefault("width", 1)
    kw.setdefault("height", 1)
    return ctk.CTkFrame(master, **kw)


def widget_scaling(widget: Any) -> float:
    """Windows display scaling (e.g. 1.25 at 125 %). CTk makes widgets that much bigger,
    so pixel widths from events must be divided by it before comparing with our sizes."""
    try:
        return float(widget._get_widget_scaling())
    except Exception:
        try:
            return float(ctk.ScalingTracker.get_widget_scaling(widget))
        except Exception:
            return 1.0


def status_chip(master: Any, status: str) -> Chip:
    return Chip(master, STATUS_LABELS.get(status, status), dot=STATUS_COLORS.get(status, MUTED), size=13)


def run_async(widget: Any, run_task: Optional[Callable], work: Callable[[], Any],
              on_ok: Callable[[Any], None], on_error: Callable[[Exception], None]) -> None:
    """Database work off the UI thread when the app gives us its run_task
    (SmartLabApp.run_task in ui_screens.py); otherwise run it right away."""
    def ok(result: Any) -> None:
        if widget.winfo_exists():
            on_ok(result)

    def err(exc: Exception) -> None:
        if widget.winfo_exists():
            on_error(exc)

    if run_task is not None:
        run_task(work, ok, err)
        return
    try:
        result = work()
    except Exception as exc:                       # shown on the screen by on_error
        err(exc)
        return
    ok(result)


def bring_to_front(win: ctk.CTkToplevel, master: Any) -> None:
    """CTkToplevel opens behind the main window on Windows unless we lift it."""
    try:
        win.transient(master.winfo_toplevel())
    except Exception:
        pass
    win.after(150, win.lift)
    win.after(160, win.focus_force)


def demo(title: str, make_page: Callable[[Any], Any], size: str = "1300x820") -> None:
    """Open one screen alone for testing (python inventory_screens.py, ...).
    Like SmartLabApp, the page sits inside an area that scrolls."""
    ctk.set_appearance_mode("light")
    app = ctk.CTk(fg_color=BG)
    app.title(title)
    app.geometry(size)
    area = ctk.CTkScrollableFrame(app, fg_color=BG, corner_radius=0)
    area.pack(fill="both", expand=True)
    make_page(area).pack(fill="both", expand=True, padx=26, pady=20)
    app.mainloop()