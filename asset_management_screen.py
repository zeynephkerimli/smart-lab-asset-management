"""
asset_management_screen.py — Asset Management table (Member 1, Lab Admin)
=========================================================================
Draft D (desktop table only, no mobile basket).

    AssetManagementPage(master, user, run_task=None, asset=None)
        the page behind "Asset Management" (asset=... opens its edit window right away;
        Home's "Edit" button passes it). No scrollbar of its own: put it inside an
        area that scrolls (SmartLabApp.content does).
    AssetEditDialog(master, db, asset=None, on_saved=None)
        asset=None -> "Add asset", otherwise edit that asset (also used by the
        Edit button of the Inventory detail window).

Tabs (one grey bar, selected part blue): Stock (glassware + chemicals) · Benches · All assets.
Per-column filters, 8 rows per page, info / edit buttons on every row.
Status changes and restocks are logged by the database automatically
(asset_events: STATUS_CHANGED / RESTOCKED).

Try it alone:   python asset_management_screen.py   (needs DATABASE_URL)
"""

from __future__ import annotations

from tkinter import messagebox
from typing import Any, Callable, Optional

import customtkinter as ctk
from PIL import Image, ImageDraw

from database import DatabaseError, get_db
from inventory_common import (BG, BORDER, CARD, CATEGORY_COLORS, CATEGORY_LABELS, GREEN, IMAGE_BG,
                              MONO, MUTED, PRIMARY, PRIMARY_HOVER, STATUS_LABELS, TEXT, alerts_for,
                              asset_image, badge, box, bring_to_front, demo, fmt_qty, font, is_bench, kind,
                              num, run_async, widget_scaling)

PAGE_SIZE = 8           # rows per page: Prev / Next stay on screen without scrolling
# (title, min width in px at 100 % scaling, weight). ONE grid holds header, filters and rows,
# so every column lines up; "Asset name" takes the extra width.
# "Asset name" is as wide as the longest name (see _fit_name_column), so Stock sits right
# next to it; the empty last column takes the spare width at the right end.
COLUMNS = [("Actions", 80, 0), ("Photo", 64, 0), ("Category", 112, 0), ("Active", 56, 0),
           ("Tags", 140, 0), ("Serial / QR", 130, 0), ("Asset name", 170, 0), ("Stock", 90, 0),
           ("", 0, 1)]
NAME_COL = 6
NAME_MIN, NAME_MAX = 170, 330          # px at 100 % (names longer than NAME_MAX wrap)
TABS = ("Stock", "Benches", "All assets")

# blue of the "Upcoming" chip on Home (SKY in ui_screens.py); dark text keeps it readable
SKY = "#5BB8E8"
SKY_HOVER = "#4AA8DA"
SKY_TEXT = "#0E3A52"
SKY_LIGHT = "#E3F3FB"
OK_TAG = ("OK", GREEN)


_PENCIL: dict[int, ctk.CTkImage] = {}


def pencil_icon(size: int = 18) -> ctk.CTkImage:
    """Pencil drawn with Pillow (the ✎ character is drawn tiny / as an arrow by Segoe UI)."""
    if size not in _PENCIL:
        img = Image.new("RGBA", (96, 96), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        k = 0.7071                                         # pencil lies at 45°
        tip, end, half = (14.0, 82.0), (80.0, 16.0), 11.0

        def at(p: tuple, along: float, side: float) -> tuple:
            return (p[0] + along * k + side * k, p[1] - along * k + side * k)

        cone = at(tip, 20, 0)
        outline = [tip, at(cone, 0, half), at(end, 0, half), at(end, 0, -half), at(cone, 0, -half), tip]
        d.line(outline, fill=TEXT, width=7, joint="curve")
        d.line([at(end, -16, half), at(end, -16, -half)], fill=TEXT, width=7)        # eraser band
        _PENCIL[size] = ctk.CTkImage(light_image=img, dark_image=img, size=(size, size))
    return _PENCIL[size]


def tags_for(asset: dict) -> list[tuple[str, tuple[str, str]]]:
    """Problems first (Faulty / Maintenance / Low stock / Breakage limit); 'OK' if there are none."""
    return alerts_for(asset) or [OK_TAG]


def sky_button(master: Any, text: str, command: Callable, width: int = 110, height: int = 38,
               selected: bool = True) -> ctk.CTkButton:
    """Rounded blue button (tabs, Prev / Next)."""
    b = ctk.CTkButton(master, text=text, command=command, width=width, height=height,
                      corner_radius=height // 2, font=font(14, "bold"), border_width=1)
    paint_sky(b, selected)
    return b


def paint_sky(button: ctk.CTkButton, selected: bool) -> None:
    if selected:
        button.configure(fg_color=SKY, hover_color=SKY_HOVER, text_color=SKY_TEXT, border_color=SKY)
    else:
        button.configure(fg_color=CARD, hover_color=SKY_LIGHT, text_color=TEXT, border_color=BORDER)


class AssetManagementPage(ctk.CTkFrame):
    def __init__(self, master: Any, user: dict, db: Any = None, run_task: Optional[Callable] = None,
                 asset: Optional[dict] = None, **_ignored: Any):
        super().__init__(master, fg_color="transparent")
        self.user = user
        self.db = db or get_db()
        self.run_task = run_task
        self.open_asset = asset
        self.assets: list[dict] = []
        self.rows: list[dict] = []
        self.row_widgets: list[Any] = []
        self.page = 0
        self.tab = "All assets"
        self.sort_dir: Optional[str] = None      # None = database order, "asc" = A→Z, "desc" = Z→A
        self._job = None

        panel = ctk.CTkFrame(self, fg_color=CARD, corner_radius=16, border_width=1, border_color=BORDER)
        panel.pack(fill="x", pady=(10, 0))

        # --- head: count  |  tabs (blue pills) + add ------------------------
        head = box(panel)
        head.pack(fill="x", padx=22, pady=(18, 12))
        self.count = ctk.CTkLabel(head, text="Loading…", font=font(15, "bold"), text_color=TEXT)
        self.count.pack(side="left")
        self.saved_note = ctk.CTkLabel(head, text="", font=font(13, "bold"), text_color="#3E5E31")
        self.saved_note.pack(side="left", padx=14)
        ctk.CTkButton(head, text="+ Add asset", height=38, corner_radius=19, fg_color=PRIMARY,
                      hover_color=PRIMARY_HOVER, font=font(14, "bold"),
                      command=self.add_asset).pack(side="right", padx=(12, 0))
        # one grey bar, the selected part is blue (like the Segment switch in ui_screens.py).
        # CTkSegmentedButton draws the rounded ends itself, so no square corners stick out.
        self.tabs = ctk.CTkSegmentedButton(
            head, values=list(TABS), command=self.set_tab, width=372, height=40, corner_radius=20,
            border_width=4, dynamic_resizing=False, font=font(13, "bold"), fg_color=IMAGE_BG,
            selected_color=SKY, selected_hover_color=SKY_HOVER, unselected_color=IMAGE_BG,
            unselected_hover_color="#DEDEDE", text_color=TEXT)
        self.tabs.set(self.tab)
        self.tabs.pack(side="right")

        # --- one grid: header, filters, rows --------------------------------
        self.grid_tbl = ctk.CTkFrame(panel, fg_color=CARD, corner_radius=0, height=1)
        self.grid_tbl.pack(fill="x", padx=22)
        scale = widget_scaling(self)
        for i, (_t, minsize, weight) in enumerate(COLUMNS):
            self.grid_tbl.grid_columnconfigure(i, minsize=int(minsize * scale), weight=weight)

        for i, (title, _m, _w) in enumerate(COLUMNS):
            if not title:
                continue
            lbl = ctk.CTkLabel(self.grid_tbl, text=title, font=font(13, "bold"), text_color="#3A3A3A",
                               anchor="e" if title == "Stock" else "w")
            lbl.grid(row=0, column=i, sticky="e" if title == "Stock" else "w", padx=10, pady=(4, 8))
            if i == NAME_COL:                  # click the header to sort by name
                self.name_header = lbl
                lbl.configure(cursor="hand2")
                lbl.bind("<Button-1>", lambda _e: self.toggle_sort())
        self._paint_sort_header()
        self._line(1, color=BORDER)
        self.filters: dict[int, ctk.CTkEntry] = {}
        for i, hint in ((2, "Category"), (4, "Tag"), (5, "Serial"), (6, "Search name…")):
            e = ctk.CTkEntry(self.grid_tbl, width=40, height=30, corner_radius=8, border_color=BORDER,
                             fg_color=CARD, placeholder_text=hint, font=font(12))
            e.grid(row=2, column=i, sticky="ew", padx=6, pady=8)
            e.bind("<KeyRelease>", self._on_filter)
            self.filters[i] = e
        self._line(3, color=BORDER)

        # --- footer: "Showing ..." on the left, Prev / Page / Next in the middle --------
        foot = box(panel)
        foot.pack(fill="x", padx=22, pady=14)
        foot.grid_columnconfigure((0, 2), weight=1, uniform="foot_side")   # equal sides = true centre
        self.showing = ctk.CTkLabel(foot, text="", font=font(13), text_color=MUTED, anchor="w")
        self.showing.grid(row=0, column=0, sticky="w")
        pager = box(foot)
        pager.grid(row=0, column=1)
        self.prev_btn = sky_button(pager, "‹  Prev", lambda: self.go(-1))
        self.prev_btn.pack(side="left")
        self.page_label = ctk.CTkLabel(pager, text="", font=font(14, "bold"), text_color=TEXT)
        self.page_label.pack(side="left", padx=14)
        self.next_btn = sky_button(pager, "Next  ›", lambda: self.go(1))
        self.next_btn.pack(side="left")

        self.reload()

    def _line(self, row: int, color: str = "#ECECEC") -> ctk.CTkFrame:
        line = ctk.CTkFrame(self.grid_tbl, height=1, fg_color=color, corner_radius=0)
        line.grid(row=row, column=0, columnspan=len(COLUMNS), sticky="ew")
        return line

    # ------------------------------------------------------------------ data
    def reload(self, keep_page: bool = False) -> None:
        def failed(exc: Exception) -> None:
            self._clear()
            self.row_widgets.append(ctk.CTkLabel(self.grid_tbl, text=f"Cannot load assets: {exc}",
                                                 font=font(13), text_color=MUTED))
            self.row_widgets[-1].grid(row=4, column=0, columnspan=len(COLUMNS), sticky="w", padx=10, pady=12)

        run_async(self, self.run_task, self.db.get_assets,
                  lambda assets: self._loaded(assets, keep_page), failed)

    def _loaded(self, assets: list[dict], keep_page: bool) -> None:
        self.assets = assets
        self.count.configure(text=f"{len(assets)} assets")
        self._fit_name_column()
        self._apply(keep_page=keep_page)
        if self.open_asset and self.open_asset.get("asset_id"):
            target, self.open_asset = self.open_asset, None
            full = next((a for a in assets if a["asset_id"] == target["asset_id"]), None)
            if full is not None:
                self.after(100, lambda: self.edit(full))

    def _in_tab(self, a: dict) -> bool:
        if self.tab == "Stock":
            return a["category"] in ("GLASSWARE", "CHEMICAL")
        if self.tab == "Benches":
            return is_bench(a)
        return True

    def _matches(self, a: dict) -> bool:
        checks = {
            2: CATEGORY_LABELS[kind(a)],
            4: " ".join(t for t, _c in tags_for(a)),
            5: a["serial_no"],
            6: f"{a['name']} {a.get('brand') or ''}",
        }
        for col, entry in self.filters.items():
            q = entry.get().strip().lower()
            if q and q not in checks[col].lower():
                return False
        return True

    @staticmethod
    def _name_text(a: dict) -> str:
        return a["name"] + (f" · {a['brand']}" if a.get("brand") else "")

    def _fit_name_column(self) -> None:
        """Asset name column = width of the longest name (all assets, so it does not jump
        when paging), between NAME_MIN and NAME_MAX."""
        f = font(13)
        longest = max((f.measure(self._name_text(a)) for a in self.assets), default=0)
        width = max(NAME_MIN, min(NAME_MAX, longest + 24))          # + padx of the cell
        self.grid_tbl.grid_columnconfigure(NAME_COL, minsize=int(width * widget_scaling(self)))

    def _apply(self, keep_page: bool = False) -> None:
        self.rows = [a for a in self.assets if self._in_tab(a) and self._matches(a)]
        if self.sort_dir:
            self.rows.sort(key=lambda a: self._name_text(a).casefold(), reverse=self.sort_dir == "desc")
        pages = max(1, -(-len(self.rows) // PAGE_SIZE))
        self.page = min(self.page, pages - 1) if keep_page else 0
        self._render()

    # ---------------------------------------------------------------- render
    def _clear(self) -> None:
        for w in self.row_widgets:
            w.destroy()
        self.row_widgets = []

    def _render(self) -> None:
        self._clear()
        n = len(self.rows)
        pages = max(1, -(-n // PAGE_SIZE))
        start = self.page * PAGE_SIZE
        chunk = self.rows[start:start + PAGE_SIZE]
        if not chunk:
            msg = ctk.CTkLabel(self.grid_tbl, text="No assets match these filters.", font=font(13),
                               text_color=MUTED)
            msg.grid(row=4, column=0, columnspan=len(COLUMNS), sticky="w", padx=10, pady=12)
            self.row_widgets.append(msg)
        for i, a in enumerate(chunk):
            self._row(a, 4 + 2 * i)
        self.showing.configure(text=f"Showing {start + 1 if n else 0}–{start + len(chunk)} of {n} assets")
        self.page_label.configure(text=f"Page {self.page + 1} / {pages}")
        for btn, enabled in ((self.prev_btn, self.page > 0), (self.next_btn, self.page < pages - 1)):
            btn.configure(state="normal" if enabled else "disabled",
                          fg_color=SKY if enabled else SKY_LIGHT,
                          border_color=SKY if enabled else SKY_LIGHT,
                          text_color_disabled="#7FA6BA")

    def _row(self, a: dict, r: int) -> None:
        t = self.grid_tbl
        cells: list[Any] = []

        acts = box(t)
        ctk.CTkButton(acts, text="ⓘ", width=32, height=32, corner_radius=16, fg_color="transparent",
                      hover_color="#EEEEEE", text_color=TEXT, font=font(15),
                      command=lambda: self.details(a)).pack(side="left")
        ctk.CTkButton(acts, text="", image=pencil_icon(17), width=32, height=32, corner_radius=16,
                      fg_color="transparent", hover_color="#EEEEEE",
                      command=lambda: self.edit(a)).pack(side="left")
        cells.append((acts, 0, "w"))

        thumb = box(t, width=42, height=42)
        thumb.pack_propagate(False)
        ctk.CTkLabel(thumb, text="", image=asset_image(a, 42)).place(relx=0.5, rely=0.5, anchor="center")
        cells.append((thumb, 1, "w"))

        k = kind(a)
        cat = box(t)
        ctk.CTkFrame(cat, width=8, height=8, corner_radius=4, fg_color=CATEGORY_COLORS[k]).pack(side="left", padx=(0, 6))
        ctk.CTkLabel(cat, text=CATEGORY_LABELS[k], font=font(13), text_color=TEXT).pack(side="left")
        cells.append((cat, 2, "w"))

        active = a["status"] == "ACTIVE"
        cells.append((ctk.CTkLabel(t, text="✓" if active else "—", font=font(15, "bold"),
                                   text_color="#3E5E31" if active else "#9A2A22"), 3, "w"))

        tags = box(t)
        all_tags = tags_for(a)
        badge(tags, all_tags[0][0], all_tags[0][1], size=11).pack(side="left")
        if len(all_tags) > 1:                          # one tag fits the column; "+1" for the rest
            ctk.CTkLabel(tags, text=f"+{len(all_tags) - 1}", font=font(11, "bold"),
                         text_color=MUTED).pack(side="left", padx=(4, 0))
        cells.append((tags, 4, "w"))

        cells.append((ctk.CTkLabel(t, text=a["serial_no"], font=ctk.CTkFont(family=MONO, size=12),
                                   text_color="#3F3F3F", anchor="w"), 5, "w"))
        cells.append((ctk.CTkLabel(t, text=self._name_text(a), font=font(13), text_color=TEXT, anchor="w",
                                   justify="left", wraplength=NAME_MAX - 20), NAME_COL, "w"))
        cells.append((ctk.CTkLabel(t, text=fmt_qty(a["current_stock"], a["unit"]), font=font(13, "bold"),
                                   text_color="#9A2A22" if a.get("is_low_stock") else TEXT,
                                   anchor="e"), 7, "e"))

        for widget, col, sticky in cells:
            widget.grid(row=r, column=col, sticky=sticky, padx=10, pady=8)
            self.row_widgets.append(widget)
        self.row_widgets.append(self._line(r + 1))

    # ---------------------------------------------------------------- events
    def toggle_sort(self) -> None:
        """Name header: first click A→Z, then Z→A, A→Z, ..."""
        self.sort_dir = "desc" if self.sort_dir == "asc" else "asc"
        self._paint_sort_header()
        self._apply()

    def _paint_sort_header(self) -> None:
        arrow = {"asc": "  ▲", "desc": "  ▼"}.get(self.sort_dir or "", "  ↕")
        self.name_header.configure(text="Asset name" + arrow,
                                   text_color=TEXT if self.sort_dir else "#3A3A3A")

    def set_tab(self, value: str) -> None:
        self.tab = value
        self._apply()

    def _on_filter(self, _e: Any = None) -> None:
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(250, self._apply)

    def go(self, step: int) -> None:
        self.page += step
        self._render()

    def details(self, a: dict) -> None:
        from inventory_screens import AssetDetailDialog         # lazy: avoids a circular import
        AssetDetailDialog(self, a["asset_id"], self.user, db=self.db, on_changed=self._after_save)

    def edit(self, a: dict) -> None:
        AssetEditDialog(self, self.db, asset=a, on_saved=self._after_save)

    def add_asset(self) -> None:
        AssetEditDialog(self, self.db, asset=None, on_saved=self._after_save)

    def _after_save(self, row: Optional[dict] = None) -> None:
        self.reload(keep_page=True)
        if row:
            self.saved_note.configure(text=f"✓ Saved: {row['name']} · {fmt_qty(row['current_stock'], row['unit'])}")
            self.after(6000, lambda: self.saved_note.winfo_exists() and self.saved_note.configure(text=""))


# ======================================================================
# Add / edit dialog (Lab Admin)
# ======================================================================
CATEGORIES = ("DEVICE", "GLASSWARE", "CHEMICAL")
UNIT_OF = {"DEVICE": "PIECE", "GLASSWARE": "PIECE", "CHEMICAL": "ML"}   # BR-04
STATUSES = ("ACTIVE", "MAINTENANCE", "FAULTY")

# Edit dialog colours: a lighter green than PRIMARY, and one colour per status
# (fill, hover, text). Maintenance uses the DEVICE yellow of the cards.
LIGHT_GREEN = "#7DAE68"
LIGHT_GREEN_HOVER = "#6E9E5A"
STATUS_PILL = {"ACTIVE": (LIGHT_GREEN, LIGHT_GREEN_HOVER, "#FFFFFF"),
               "MAINTENANCE": ("#F2B100", "#DDA200", "#4A3500"),
               "FAULTY": ("#E5484D", "#CF3B40", "#FFFFFF")}
FIELD_HOVER = "#DEDEDE"


class StatusPills(ctk.CTkFrame):
    """Grey rounded bar with three fully rounded buttons; the selected one takes its status colour.
    .get() returns the database value (ACTIVE / MAINTENANCE / FAULTY)."""

    def __init__(self, master: Any, value: str = "ACTIVE"):
        super().__init__(master, fg_color=IMAGE_BG, corner_radius=23, height=46)
        self.grid_columnconfigure((0, 1, 2), weight=1, uniform="pill")
        self.buttons: dict[str, ctk.CTkButton] = {}
        for i, s in enumerate(STATUSES):
            b = ctk.CTkButton(self, text=STATUS_LABELS[s], height=36, corner_radius=18, border_width=0,
                              font=font(13, "bold"), bg_color=IMAGE_BG, command=lambda s=s: self.set(s))
            # Ends: 11 px in from the bar's round ends. A button is a square canvas with a rounded
            # shape on it; with less room its square corners would poke out of the bar's curve.
            b.grid(row=0, column=i, sticky="ew", pady=5, padx=(11 if i == 0 else 2, 11 if i == 2 else 2))
            self.buttons[s] = b
        self._value = "ACTIVE"
        self.set(value if value in STATUSES else "ACTIVE")

    def set(self, value: str) -> None:
        self._value = value
        for s, b in self.buttons.items():
            if s == value:
                fill, hover, text = STATUS_PILL[s]
                b.configure(fg_color=fill, hover_color=hover, text_color=text)
            else:
                b.configure(fg_color=IMAGE_BG, hover_color=FIELD_HOVER, text_color="#3A3A3A")

    def get(self) -> str:
        return self._value


class PillSelect(ctk.CTkFrame):
    """Grey rounded box + our own drop-down list (white, rounded, dark text, ✓ on the chosen row,
    coloured category dot). Drawn with CTk instead of the Windows menu, so it looks the same
    everywhere. The list is placed inside the same window, just under the box."""

    ROW_H = 36

    def __init__(self, master: Any, window: Any, values: list[str], value: str,
                 command: Optional[Callable[[str], None]] = None,
                 dots: Optional[dict[str, str]] = None):
        super().__init__(master, fg_color=IMAGE_BG, corner_radius=18, height=38)
        self.window = window                       # the toplevel the list is drawn in
        self.values = values
        self.command = command
        self.dots = dots or {}
        self.popup: Optional[ctk.CTkFrame] = None
        self.pack_propagate(False)
        self._dot = ctk.CTkFrame(self, width=10, height=10, corner_radius=5, fg_color=IMAGE_BG,
                                 bg_color=IMAGE_BG)
        self._dot.pack(side="left", padx=(16, 8))
        self._label = ctk.CTkLabel(self, text="", font=font(13), text_color=TEXT, anchor="w")
        self._label.pack(side="left", fill="x", expand=True)
        self._arrow = ctk.CTkLabel(self, text="▾", font=font(16), text_color=TEXT, width=20)
        self._arrow.pack(side="right", padx=(0, 14))
        for w in (self, self._dot, self._label, self._arrow):
            w.configure(cursor="hand2")
            w.bind("<Button-1>", lambda _e: self.toggle(), add="+")
            w.bind("<Enter>", lambda _e: self.configure(fg_color="#DEDEDE"), add="+")
            w.bind("<Leave>", lambda _e: self.configure(fg_color=IMAGE_BG), add="+")
        # a click anywhere else in the window closes the list
        window.bind("<Button-1>", self._click_outside, add="+")
        self._value = ""
        self.set(value)

    def get(self) -> str:
        return self._value

    def set(self, value: str) -> None:
        self._value = value
        self._label.configure(text=value)
        self._dot.configure(fg_color=self.dots.get(value, IMAGE_BG))

    @property
    def is_open(self) -> bool:
        return self.popup is not None

    def toggle(self) -> None:
        self.close() if self.is_open else self.open()

    def open(self) -> None:
        self.close()
        pop = ctk.CTkFrame(self.window, fg_color="#FFFFFF", bg_color=CARD, corner_radius=14,
                           border_width=1, border_color=BORDER)
        for v in self.values:
            chosen = v == self._value
            row = ctk.CTkFrame(pop, fg_color=IMAGE_BG if chosen else "#FFFFFF", corner_radius=10,
                               height=self.ROW_H)
            row.pack(fill="x", padx=6, pady=(6 if v == self.values[0] else 0, 6 if v == self.values[-1] else 2))
            row.pack_propagate(False)
            parts = [row]
            if v in self.dots:
                dot = ctk.CTkFrame(row, width=10, height=10, corner_radius=5, fg_color=self.dots[v])
                dot.pack(side="left", padx=(12, 8))
                parts.append(dot)
            lbl = ctk.CTkLabel(row, text=v, font=font(13, "bold" if chosen else "normal"),
                               text_color=TEXT, anchor="w")
            lbl.pack(side="left", fill="x", expand=True, padx=(0 if v in self.dots else 12, 0))
            parts.append(lbl)
            if chosen:
                tick = ctk.CTkLabel(row, text="✓", font=font(15, "bold"), text_color=LIGHT_GREEN, width=20)
                tick.pack(side="right", padx=(0, 12))
                parts.append(tick)
            base = IMAGE_BG if chosen else "#FFFFFF"
            for w in parts:
                w.configure(cursor="hand2")
                w.bind("<Button-1>", lambda _e, v=v: self._pick(v), add="+")
                w.bind("<Enter>", lambda _e, r=row: r.configure(fg_color=IMAGE_BG), add="+")
                w.bind("<Leave>", lambda _e, r=row, b=base: r.configure(fg_color=b), add="+")
        # right under the box, same width, on top of the fields below it
        pop.place(in_=self, relx=0, rely=1, y=6, relwidth=1, anchor="nw")
        pop.lift()
        self.popup = pop

    def close(self) -> None:
        if self.popup is not None:
            pop, self.popup = self.popup, None
            pop.destroy()

    def _pick(self, value: str) -> None:
        self.close()
        if value != self._value:
            self.set(value)
            if self.command:
                self.command(value)

    def _click_outside(self, event: Any) -> None:
        if not self.is_open:
            return
        path = str(event.widget)
        if path.startswith(str(self.popup)) or path.startswith(str(self)):
            return                                  # the list / the box handle their own clicks
        self.close()


class AssetEditDialog(ctk.CTkToplevel):
    """Wide two-column form (fits a laptop screen, Save always visible).
    Enter = Save, Esc = Cancel. After saving, the row is read back from the database
    to make sure the change was really stored; on_saved(row) is then called."""

    NUMERIC = ("current_stock", "critical_threshold", "breakage_count", "breakage_threshold")

    def __init__(self, master: Any, db: Any, asset: Optional[dict] = None,
                 on_saved: Optional[Callable[..., None]] = None):
        super().__init__(master)
        self.db = db
        self.asset = asset
        self.on_saved = on_saved
        self.title("Edit asset" if asset else "Add asset")
        self.geometry("900x560")
        self.minsize(820, 520)
        self.configure(fg_color=BG)

        form = ctk.CTkFrame(self, fg_color=CARD, corner_radius=16, border_width=1, border_color=BORDER)
        form.pack(fill="both", expand=True, padx=18, pady=(18, 0))
        head = box(form)
        head.pack(fill="x", padx=22, pady=(16, 6))
        ctk.CTkLabel(head, text=f"{'Edit' if asset else 'Add'} asset", font=font(20, "bold"),
                     text_color=TEXT).pack(side="left")
        if asset:
            ctk.CTkLabel(head, text=f"#{asset['asset_id']} · {asset['serial_no']}",
                         font=ctk.CTkFont(family=MONO, size=13), text_color=MUTED).pack(side="left", padx=12)

        cols = box(form)
        cols.pack(fill="both", expand=True, padx=22, pady=(4, 10))
        cols.grid_columnconfigure((0, 1), weight=1, uniform="cols")
        left, right = box(cols), box(cols)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        right.grid(row=0, column=1, sticky="nsew", padx=(14, 0))

        a = asset or {}
        self.vars: dict[str, Any] = {}
        # left column: what the asset is
        self._entry(left, "name", "Name *", a.get("name") or "")
        self._entry(left, "brand", "Brand", a.get("brand") or "")
        self._entry(left, "serial_no", "Serial no / QR *", a.get("serial_no") or "", mono=True)
        cell = self._label(left, "Category *")
        # grey pill like the Department field of the sign-up form, with our own rounded list
        self.category = PillSelect(cell, self, list(CATEGORIES), a.get("category", "GLASSWARE"),
                                   command=self._on_category, dots=CATEGORY_COLORS)
        self.category.pack(fill="x")
        self.unit_label = ctk.CTkLabel(cell, text="", font=font(11), text_color=MUTED, anchor="w", height=16)
        self.unit_label.pack(fill="x")
        self._entry(left, "photo_url", "Photo URL", a.get("photo_url") or "",
                    hint="A file images/assets/<serial>.png is used before the URL.")

        # right column: numbers and status
        defaults = {"current_stock": "0", "critical_threshold": "0", "breakage_count": "0",
                    "breakage_threshold": "5"}
        pair = box(right)
        pair.pack(fill="x")
        pair.grid_columnconfigure((0, 1), weight=1, uniform="pair")
        for i, (key, label) in enumerate((("current_stock", "Current stock *"),
                                          ("critical_threshold", "Critical threshold"),
                                          ("breakage_count", "Broken so far"),
                                          ("breakage_threshold", "Breakage limit"))):
            value = a.get(key)
            sub = box(pair)
            sub.grid(row=i // 2, column=i % 2, sticky="ew", padx=(0, 8) if i % 2 == 0 else (8, 0))
            self._entry(sub, key, label, fmt_qty(value) if value is not None else defaults[key])
        self.glass_note = ctk.CTkLabel(right, text="", font=font(11), text_color=MUTED, anchor="w",
                                       justify="left", wraplength=360, height=16)
        self.glass_note.pack(fill="x")

        cell = self._label(right, "Status")
        self.status = StatusPills(cell, a.get("status", "ACTIVE"))
        self.status.pack(fill="x")
        self.status_note = ctk.CTkLabel(cell, text="Maintenance / Faulty assets cannot be reserved.",
                                        font=font(11), text_color=MUTED, anchor="w", height=16)
        self.status_note.pack(fill="x")

        self.message = ctk.CTkLabel(form, text="", font=font(13), text_color="#9A2A22", anchor="w",
                                    justify="left", wraplength=780)
        self.message.pack(fill="x", padx=22, pady=(0, 10))

        foot = box(self)
        foot.pack(fill="x", padx=18, pady=14)
        self.save_btn = ctk.CTkButton(foot, text="Save", height=40, width=130, corner_radius=20, fg_color=LIGHT_GREEN,
                                      hover_color=LIGHT_GREEN_HOVER, font=font(14, "bold"), command=self.save)
        self.save_btn.pack(side="right")
        ctk.CTkButton(foot, text="Cancel", height=40, width=110, corner_radius=20, fg_color=CARD,
                      border_width=1, border_color=BORDER, text_color=TEXT, hover_color="#EEEEEE",
                      font=font(14), command=self.destroy).pack(side="right", padx=10)
        ctk.CTkLabel(foot, text="Enter = Save  ·  Esc = Cancel", font=font(12),
                     text_color=MUTED).pack(side="left")
        self.bind("<Return>", lambda _e: self.save())
        self.bind("<Escape>", self._escape)

        self._on_category(self.category.get())
        bring_to_front(self, master)
        self.after(200, self.grab_set)                        # modal

    def _escape(self, _e: Any = None) -> None:
        """Esc closes the open Category list first, then the window."""
        if self.category.is_open:
            self.category.close()
        else:
            self.destroy()

    # --- form pieces -------------------------------------------------------
    @staticmethod
    def _label(parent: Any, text: str) -> ctk.CTkFrame:
        cell = box(parent)
        cell.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(cell, text=text, font=font(13, "bold"), text_color=TEXT, anchor="w",
                     height=20).pack(fill="x", pady=(0, 3))
        return cell

    def _entry(self, parent: Any, key: str, label: str, value: str, mono: bool = False,
               hint: str = "") -> None:
        cell = self._label(parent, label)
        e = ctk.CTkEntry(cell, height=34, corner_radius=8, border_color=BORDER, fg_color="#FAFAFA",
                         text_color=TEXT, font=ctk.CTkFont(family=MONO, size=13) if mono else font(13))
        e.insert(0, str(value))
        e.pack(fill="x")
        if hint:
            ctk.CTkLabel(cell, text=hint, font=font(11), text_color=MUTED, anchor="w", height=16).pack(fill="x")
        self.vars[key] = e

    def _on_category(self, cat: str) -> None:
        unit = UNIT_OF[cat]
        self.unit_label.configure(text=f"Unit: {unit} ({'whole pieces' if unit == 'PIECE' else 'millilitres'})")
        glass = cat == "GLASSWARE"
        for key in ("breakage_count", "breakage_threshold"):
            self.vars[key].configure(state="normal" if glass else "disabled",
                                     text_color=TEXT if glass else "#9A9A9A")
        self.glass_note.configure(text="" if glass else "Breakage is only counted for glassware.")

    # --- saving -----------------------------------------------------------
    def _collect(self) -> dict:
        cat = self.category.get()
        data: dict[str, Any] = {"name": self.vars["name"].get().strip(),
                                "brand": self.vars["brand"].get().strip() or None,
                                "serial_no": self.vars["serial_no"].get().strip(),
                                "category": cat, "unit": UNIT_OF[cat],
                                "photo_url": self.vars["photo_url"].get().strip() or None,
                                "status": self.status.get()}
        if not data["name"] or not data["serial_no"]:
            raise ValueError("Name and serial number are required.")
        for key in self.NUMERIC:
            if cat != "GLASSWARE" and key == "breakage_count":
                data[key] = 0                                   # only glassware can break (schema rule)
                continue
            if cat != "GLASSWARE" and key == "breakage_threshold":
                continue
            raw = self.vars[key].get().strip().replace(",", ".") or "0"
            try:
                value = float(raw)
            except ValueError:
                raise ValueError(f"'{raw}' is not a number.") from None
            if value < 0:
                raise ValueError("Numbers cannot be negative.")
            if UNIT_OF[cat] == "PIECE" and key in ("current_stock", "critical_threshold") and value != int(value):
                raise ValueError("Devices and glassware are counted in whole pieces.")
            data[key] = int(value) if key in ("breakage_count", "breakage_threshold") else value
        if data.get("breakage_threshold", 1) <= 0:
            raise ValueError("Breakage limit must be at least 1.")
        return data

    def save(self) -> None:
        self.message.configure(text="")
        try:
            data = self._collect()
        except ValueError as exc:
            self.message.configure(text=str(exc))
            return
        try:
            if self.asset is None:
                row = self.db.add_asset(**data)
            else:
                changed = {k: v for k, v in data.items() if self._differs(self.asset.get(k), v)}
                if not changed:
                    self.destroy()
                    return
                self.db.update_asset(self.asset["asset_id"], **changed)
                # read it back: proves the database really stored the new values
                row = self.db.get_asset(self.asset["asset_id"])
                wrong = [k for k, v in changed.items() if row is None or self._differs(row.get(k), v)]
                if wrong:
                    self.message.configure(text="The database did not keep: " + ", ".join(wrong)
                                           + ". Please try again.")
                    return
        except DatabaseError as exc:
            self.message.configure(text=str(exc))
            return
        self.destroy()
        if self.on_saved:
            try:
                self.on_saved(row)
            except TypeError:                                  # callback without a parameter
                self.on_saved()

    @staticmethod
    def _differs(old: Any, new: Any) -> bool:
        if isinstance(new, (int, float)) and old is not None:
            return num(old) != float(new)
        return (old or None) != (new or None)


# ----------------------------------------------------------------------
if __name__ == "__main__":
    # needs DATABASE_URL; opens as the Lab Admin of the seed data
    demo("Asset Management — test", lambda area: AssetManagementPage(
        area, {"user_id": 6, "full_name": "Mehmet Öztürk", "role": "LAB_ADMIN"}))