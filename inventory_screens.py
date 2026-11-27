"""
inventory_screens.py — Inventory catalogue (Member 1, FR-02)
============================================================
Draft A (grid of photo cards) + Draft C (asset detail window with QR, stock,
fragility index and history).

    InventoryPage(master, user, run_task=None, asset=None)
                                      the page behind the "Inventory" menu button
                                      (asset=... opens that asset's details right away)
    AssetCard(master, asset, ...)     one card of the grid
    AssetDetailDialog(master, asset_id, user)
    QrDialog(master, asset, user)

Shown to GRAD, INSTRUCTOR and LAB_ADMIN. Lab Admin also gets "Edit" and
"Print label" in the detail window.

Try it alone:   python inventory_screens.py   (needs DATABASE_URL, opens as Lab Admin)
"""

from __future__ import annotations

from datetime import datetime
from tkinter import messagebox
from typing import Any, Callable, Optional

import customtkinter as ctk

from database import DatabaseError, get_db
from inventory_common import (AMBER, BG, BORDER, CARD, CATEGORY_BUTTON, CATEGORY_COLORS, CATEGORY_LABELS, GREEN,
                              GREY, IMAGE_BG, MONO, MUTED, PRIMARY, PRIMARY_HOVER, RED, TEXT, TRACK,
                              Chip, alerts_for, asset_image, badge, box, bring_to_front, fmt_qty, font,
                              kind, num, print_label, qr_ctk_image, refresh_when_downloaded,
                              demo, run_async, status_chip, stock_fraction,
                              widget_scaling)

CARD_W = 236          # card width (px)
IMG = CARD_W - 24     # square image inside the card
GAP = 18


# ======================================================================
# One card (Draft A)
# ======================================================================
class AssetCard(ctk.CTkFrame):
    def __init__(self, master: Any, asset: dict, on_details: Callable[[dict], None],
                 on_qr: Callable[[dict], None], **kw: Any):
        super().__init__(master, width=CARD_W, fg_color=CARD, border_color=BORDER, border_width=1,
                         corner_radius=14, **kw)
        self.asset = asset
        a = asset
        k = kind(a)

        top = box(self)                                   # serial no.  ·  status chip
        top.pack(fill="x", padx=12, pady=(10, 6))
        ctk.CTkLabel(top, text=a["serial_no"], font=ctk.CTkFont(family=MONO, size=12),
                     text_color=MUTED, anchor="w").pack(side="left")
        status_chip(top, a["status"]).pack(side="right")

        # square photo / icon (the picture itself has rounded corners)
        pic = box(self, width=IMG, height=IMG)
        pic.pack(padx=12)
        pic.pack_propagate(False)
        self.image_label = ctk.CTkLabel(pic, text="", image=asset_image(a, IMG))
        self.image_label.place(relx=0.5, rely=0.5, anchor="center")
        refresh_when_downloaded(self.image_label, a, IMG)
        for w in (pic, self.image_label):
            w.bind("<Button-1>", lambda _e: on_details(self.asset))
            w.configure(cursor="hand2")

        ctk.CTkLabel(self, text=a["name"], font=font(15, "bold"), text_color=TEXT, anchor="w",
                     justify="left", wraplength=IMG).pack(fill="x", padx=12, pady=(10, 0))
        sub = a.get("brand") or ("Lab bench" if k == "BENCH" else "")
        cat = CATEGORY_LABELS[k]
        ctk.CTkLabel(self, text=f"{cat} · {sub}" if sub else cat, font=font(12),
                     text_color=MUTED, anchor="w").pack(fill="x", padx=12)

        alerts = alerts_for(a)
        if alerts:
            row = ctk.CTkFrame(self, fg_color="transparent", width=1, height=1)
            row.pack(fill="x", padx=12, pady=(6, 0))
            for text, colors in alerts[:2]:
                badge(row, text, colors).pack(side="left", padx=(0, 6))

        if a["category"] != "DEVICE":                               # stock bar
            low = bool(a.get("is_low_stock"))
            row = ctk.CTkFrame(self, fg_color="transparent", width=1, height=1)
            row.pack(fill="x", padx=12, pady=(8, 2))
            ctk.CTkLabel(row, text=fmt_qty(a["current_stock"], a["unit"]), font=font(18, "bold"),
                         text_color="#9A2A22" if low else TEXT).pack(side="left")
            ctk.CTkLabel(row, text=f"critical ≤ {fmt_qty(a['critical_threshold'])}", font=font(12),
                         text_color=MUTED).pack(side="right")
            bar = ctk.CTkProgressBar(self, height=6, corner_radius=3, fg_color=TRACK,
                                     progress_color="#E5484D" if low else PRIMARY)
            bar.set(stock_fraction(a))
            bar.pack(fill="x", padx=12, pady=(0, 4))
        else:
            ctk.CTkLabel(self, text="Lab bench · 1 place" if k == "BENCH" else "1 device",
                         font=font(13), text_color=MUTED, anchor="w").pack(fill="x", padx=12, pady=(8, 4))

        if a["category"] == "GLASSWARE":                            # breakage counter
            limit = num(a["breakage_count"]) >= num(a["breakage_threshold"])
            row = ctk.CTkFrame(self, fg_color="transparent", width=1, height=1)
            row.pack(fill="x", padx=12, pady=(2, 0))
            ctk.CTkLabel(row, text="Broken", font=font(12), text_color=MUTED).pack(side="left")
            ctk.CTkLabel(row, text=f"{a['breakage_count']} / {a['breakage_threshold']}",
                         font=font(12, "bold"), text_color=AMBER[1] if limit else TEXT).pack(side="right")

        btns = ctk.CTkFrame(self, fg_color="transparent", width=1, height=1)
        btns.pack(fill="x", padx=12, pady=(10, 12))
        fill, hover, label = CATEGORY_BUTTON[k]          # same colour as the category chip
        ctk.CTkButton(btns, text="Details", height=34, corner_radius=17, fg_color=fill,
                      hover_color=hover, text_color=label, font=font(13, "bold"),
                      command=lambda: on_details(self.asset)).pack(side="left", fill="x", expand=True)
        ctk.CTkButton(btns, text="QR", width=44, height=34, corner_radius=17, fg_color=CARD,
                      border_width=1, border_color=BORDER, text_color=TEXT, hover_color="#EEEEEE",
                      font=font(12, "bold"), command=lambda: on_qr(self.asset)).pack(side="left", padx=(8, 0))


# ======================================================================
# Inventory page (Draft A)
# ======================================================================
class InventoryPage(ctk.CTkFrame):
    """Search + filter chips + a grid of AssetCards that wraps with the window width.

    Put it inside an area that already scrolls (SmartLabApp.content does), it has no
    scrollbar of its own. Cards are built only when they are first shown, and only
    the first SHOW_LIMIT matches are shown until "Show all" is pressed (speed)."""

    FILTERS = [("All", None), ("Glassware", "GLASSWARE"), ("Chemicals", "CHEMICAL"),
               ("Devices", "DEVICE"), ("Lab Benches", "BENCH")]
    SHOW_LIMIT = 16

    def __init__(self, master: Any, user: dict, db: Any = None, run_task: Optional[Callable] = None,
                 asset: Optional[dict] = None, **_ignored: Any):
        super().__init__(master, fg_color="transparent")
        self.user = user
        self.db = db or get_db()
        self.run_task = run_task
        self.open_asset = asset                 # Home -> "Inventory" button on an alert card
        self.assets: list[dict] = []
        self.cards: dict[int, AssetCard] = {}
        self.visible: list[AssetCard] = []
        self.filter: Optional[str] = None
        self.attention_only = False
        self.show_all = False
        self._cols = 0
        self._search_job = None

        # --- toolbar: search + chips ------------------------------------
        top = ctk.CTkFrame(self, fg_color="transparent", width=1, height=1)
        top.pack(fill="x", pady=(4, 10))
        self.search = ctk.CTkEntry(top, placeholder_text="Search by name, serial or brand", height=36,
                                   width=420, corner_radius=18, border_width=1, border_color=BORDER,
                                   fg_color=CARD, text_color=TEXT, font=font(13))
        self.search.pack(side="left")
        self.search.bind("<KeyRelease>", self._on_search)
        self.count_label = ctk.CTkLabel(top, text="", font=font(13), text_color=MUTED)
        self.count_label.pack(side="right")

        chips = ctk.CTkFrame(self, fg_color="transparent", width=1, height=1)
        chips.pack(fill="x", pady=(0, 14))
        self.chips: dict[Optional[str], Chip] = {}
        for text, key in self.FILTERS:
            chip = Chip(chips, text, dot=CATEGORY_COLORS.get(key) if key else None,
                        command=lambda k=key: self.set_filter(k), active=key is None)
            chip.pack(side="left", padx=(0, 8))
            self.chips[key] = chip
        self.attention_chip = Chip(chips, "Needs attention", dot="#E5484D",
                                   command=self.toggle_attention)
        self.attention_chip.pack(side="left", padx=(8, 0))

        # --- grid (no own scrollbar: the app's page area scrolls) ---------
        self.grid_area = ctk.CTkFrame(self, fg_color="transparent", width=1, height=1)
        self.grid_area.pack(fill="x")
        self.grid_area.bind("<Configure>", lambda e: self._layout(e.width), add="+")
        self.message = ctk.CTkLabel(self.grid_area, text="Loading inventory…", font=font(13),
                                    text_color=MUTED)
        self.message.grid(row=0, column=0, sticky="w", pady=4)
        self.more = ctk.CTkButton(self, text="Show all", height=32, corner_radius=16, fg_color=CARD,
                                  border_width=1, border_color=BORDER, text_color=PRIMARY,
                                  hover_color="#EEEEEE", font=font(13, "bold"), command=self._show_all)

        self.reload()

    # --- data -------------------------------------------------------------
    def reload(self) -> None:
        run_async(self, self.run_task, self.db.get_assets, self._loaded,
                  lambda exc: self.message.configure(text=f"Cannot load the inventory: {exc}"))

    def _loaded(self, assets: list[dict]) -> None:
        self.assets = assets
        for card in self.cards.values():
            card.destroy()
        self.cards = {}
        self._apply()
        if self.open_asset and self.open_asset.get("asset_id"):
            target, self.open_asset = self.open_asset, None
            self.after(100, lambda: self.open_details(target))

    def _card(self, a: dict) -> AssetCard:
        if a["asset_id"] not in self.cards:
            self.cards[a["asset_id"]] = AssetCard(self.grid_area, a, self.open_details, self.open_qr)
        return self.cards[a["asset_id"]]

    def _matches(self, a: dict) -> bool:
        if self.filter and kind(a) != self.filter:
            return False
        if self.attention_only and not alerts_for(a):
            return False
        words = self.search.get().lower().split()
        hay = f"{a['name']} {a['serial_no']} {a.get('brand') or ''}".lower()
        return all(w in hay for w in words)

    def _apply(self) -> None:
        matches = [a for a in self.assets if self._matches(a)]
        shown = matches if self.show_all else matches[:self.SHOW_LIMIT]
        self.visible = [self._card(a) for a in shown]
        n_attention = sum(1 for a in self.assets if alerts_for(a))
        self.attention_chip.set_text(f"Needs attention · {n_attention}")
        names = {k: t for t, k in self.FILTERS}
        for key, chip in self.chips.items():
            n = len(self.assets) if key is None else sum(1 for a in self.assets if kind(a) == key)
            chip.set_text(f"{names[key]} · {n}")
        self.count_label.configure(text=f"{len(matches)} of {len(self.assets)} assets")
        if len(shown) < len(matches):
            self.more.configure(text=f"Show all ({len(matches)})")
            self.more.pack(anchor="w", pady=(0, 10))
        else:
            self.more.pack_forget()
        self._cols = 0                                    # force a re-layout
        self._layout(self.grid_area.winfo_width())

    def _layout(self, width: int) -> None:
        # width is in screen pixels; CTk draws CARD_W x display scaling (e.g. 125 %)
        usable = max(width, 1) / widget_scaling(self)
        cols = max(1, int((usable + GAP) // (CARD_W + GAP)))
        if cols == self._cols:
            return
        self._cols = cols
        for card in self.cards.values():
            card.grid_forget()
        if not self.visible:
            self.message.configure(text="No assets match this filter." if self.assets else
                                   self.message.cget("text"))
            self.message.grid(row=0, column=0, sticky="w", pady=4)
            return
        self.message.grid_forget()
        for i, card in enumerate(self.visible):
            card.grid(row=i // cols, column=i % cols, padx=(0, GAP), pady=(0, GAP), sticky="n")

    # --- events -----------------------------------------------------------
    def set_filter(self, key: Optional[str]) -> None:
        self.filter = key
        for k, chip in self.chips.items():
            chip.set_active(k == key)
        self.show_all = False
        self._apply()

    def toggle_attention(self) -> None:
        self.attention_only = not self.attention_only
        self.attention_chip.set_active(self.attention_only)
        self._apply()

    def _show_all(self) -> None:
        self.show_all = True
        self.more.configure(text="Loading…")
        self.after(10, self._apply)

    def _on_search(self, _e: Any = None) -> None:
        if self._search_job:
            self.after_cancel(self._search_job)
        self._search_job = self.after(250, self._apply)

    def open_details(self, asset: dict) -> None:
        AssetDetailDialog(self, asset["asset_id"], self.user, db=self.db, on_changed=self.reload)

    def open_qr(self, asset: dict) -> None:
        QrDialog(self, asset, self.user)


# ======================================================================
# QR window
# ======================================================================
class QrDialog(ctk.CTkToplevel):
    def __init__(self, master: Any, asset: dict, user: dict):
        super().__init__(master)
        self.title(f"QR — {asset['serial_no']}")
        self.geometry("380x470")
        self.resizable(False, False)
        self.configure(fg_color=CARD)
        ctk.CTkLabel(self, text=asset["name"], font=font(18, "bold"), text_color=TEXT).pack(pady=(20, 2))
        ctk.CTkLabel(self, text=asset["serial_no"], font=ctk.CTkFont(family=MONO, size=15),
                     text_color=MUTED).pack()
        ctk.CTkLabel(self, text="", image=qr_ctk_image(asset["serial_no"], 260)).pack(pady=14)
        ctk.CTkLabel(self, text="This code is scanned at Check-In (FR-07).", font=font(12),
                     text_color=MUTED).pack()
        if user.get("role") == "LAB_ADMIN":
            ctk.CTkButton(self, text="Print label", fg_color=PRIMARY, hover_color=PRIMARY_HOVER,
                          corner_radius=18, height=36, font=font(13, "bold"),
                          command=lambda: print_label(asset, self)).pack(pady=(12, 0))
        bring_to_front(self, master)


# ======================================================================
# Detail window (Draft C)
# ======================================================================
EVENT_COLORS = {"USED": GREEN, "CONSUMED": GREEN, "BROKEN": AMBER, "FAULT_REPORTED": RED,
                "STATUS_CHANGED": GREY, "RESTOCKED": ("#E6EEF6", "#1F4A78")}


class AssetDetailDialog(ctk.CTkToplevel):
    def __init__(self, master: Any, asset_id: int, user: dict, db: Any = None,
                 on_changed: Optional[Callable[[], None]] = None):
        super().__init__(master)
        self.db = db or get_db()
        self.user = user
        self.on_changed = on_changed
        self.asset_id = asset_id
        self.title("Asset details")
        self.geometry("1000x720")
        self.minsize(900, 640)
        self.configure(fg_color=BG)
        self.body = ctk.CTkFrame(self, fg_color=CARD, corner_radius=18, border_width=1,
                                 border_color=BORDER)
        self.body.pack(fill="both", expand=True, padx=20, pady=20)
        self.render()
        bring_to_front(self, master)

    def render(self) -> None:
        for w in self.body.winfo_children():
            w.destroy()
        try:
            a = self.db.get_asset(self.asset_id)
            history = self.db.get_asset_history(self.asset_id, limit=6)
        except DatabaseError as exc:
            ctk.CTkLabel(self.body, text=f"Cannot load the asset: {exc}", font=font(14)).pack(pady=40)
            return
        if a is None:
            ctk.CTkLabel(self.body, text="Asset not found.", font=font(14)).pack(pady=40)
            return
        self.asset = a
        k = kind(a)
        is_admin = self.user.get("role") == "LAB_ADMIN"
        self.title(f"{a['name']} — {a['serial_no']}")

        # ---------- left column: photo + QR ----------
        left = ctk.CTkFrame(self.body, fg_color="transparent", width=320)
        left.pack(side="left", fill="y", padx=(22, 10), pady=22)
        img_box = box(left, width=300, height=300)
        img_box.pack()
        img_box.pack_propagate(False)
        photo = ctk.CTkLabel(img_box, text="", image=asset_image(a, 300))
        photo.place(relx=0.5, rely=0.5, anchor="center")
        refresh_when_downloaded(photo, a, 300)

        qr_box = ctk.CTkFrame(left, fg_color=CARD, border_width=1, border_color=BORDER, corner_radius=14)
        qr_box.pack(fill="x", pady=(16, 0))
        ctk.CTkLabel(qr_box, text="", image=qr_ctk_image(a["serial_no"], 130)).pack(side="left", padx=12, pady=12)
        info = ctk.CTkFrame(qr_box, fg_color="transparent", width=1, height=1)
        info.pack(side="left", fill="both", expand=True, pady=12)
        ctk.CTkLabel(info, text="SERIAL / QR", font=font(11, "bold"), text_color=MUTED, anchor="w").pack(fill="x")
        ctk.CTkLabel(info, text=a["serial_no"], font=ctk.CTkFont(family=MONO, size=15),
                     text_color=TEXT, anchor="w").pack(fill="x", pady=(2, 8))
        if is_admin:
            ctk.CTkButton(info, text="Print label", height=32, corner_radius=16, fg_color=CARD,
                          border_width=1, border_color=BORDER, text_color=TEXT, hover_color="#EEEEEE",
                          font=font(12, "bold"), command=lambda: print_label(a, self)).pack(anchor="w")

        # ---------- right column ----------
        right = ctk.CTkFrame(self.body, fg_color="transparent", width=1, height=1)
        right.pack(side="left", fill="both", expand=True, padx=(10, 14), pady=14)

        chips = ctk.CTkFrame(right, fg_color="transparent", width=1, height=1)
        chips.pack(fill="x")
        Chip(chips, CATEGORY_LABELS[k], dot=CATEGORY_COLORS[k], size=13).pack(side="left", padx=(0, 8))
        status_chip(chips, a["status"]).pack(side="left", padx=(0, 8))
        for text, colors in alerts_for(a):
            if text not in ("Maintenance", "Faulty"):
                badge(chips, text, colors).pack(side="left", padx=(0, 6))
        ctk.CTkLabel(right, text=a["name"], font=font(24, "bold"), text_color=TEXT,
                     anchor="w").pack(fill="x", pady=(10, 0))
        unit_txt = "counted in whole pieces" if a["unit"] == "PIECE" else "measured in ml"
        ctk.CTkLabel(right, text=f"{a.get('brand') or '—'} · {unit_txt}", font=font(14),
                     text_color=MUTED, anchor="w").pack(fill="x")

        grid = ctk.CTkFrame(right, fg_color="transparent", width=1, height=1)
        grid.pack(fill="x", pady=(14, 0))
        facts = [("Brand", a.get("brand") or "—"), ("Unit", a["unit"]),
                 ("Current stock", fmt_qty(a["current_stock"], a["unit"])),
                 ("Critical threshold", fmt_qty(a["critical_threshold"], a["unit"]) if a["category"] != "DEVICE" else "—")]
        for i, (label, value) in enumerate(facts):
            cell = ctk.CTkFrame(grid, fg_color=BG, corner_radius=10)
            cell.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 8, 0))
            grid.grid_columnconfigure(i, weight=1, uniform="facts")
            ctk.CTkLabel(cell, text=label, font=font(11), text_color=MUTED, anchor="w").pack(fill="x", padx=12, pady=(8, 0))
            ctk.CTkLabel(cell, text=value, font=font(15, "bold"), text_color=TEXT, anchor="w").pack(fill="x", padx=12, pady=(0, 8))

        meters = ctk.CTkFrame(right, fg_color="transparent", width=1, height=1)
        meters.pack(fill="x", pady=(14, 0))
        if a["category"] != "DEVICE":
            low = bool(a.get("is_low_stock"))
            self._meter(meters, "Current stock", fmt_qty(a["current_stock"], a["unit"]),
                        stock_fraction(a), "#E5484D" if low else PRIMARY,
                        f"Critical threshold: {fmt_qty(a['critical_threshold'], a['unit'])}. "
                        "Below it the Lab Admin gets an order alert.")
        if a["category"] == "GLASSWARE":
            fi = num(a.get("fragility_index"))
            self._meter(meters, "Fragility index", f"{fi:.2f}", min(fi, 1.0),
                        "#F2B01E" if fi >= 0.75 else "#9DB88F",
                        f"{a['breakage_count']} broken of limit {a['breakage_threshold']}. "
                        "At 1.00 a breakage alert is raised.")
        if a["category"] == "DEVICE":
            self._meter(meters, "Availability", "Bookable" if a["status"] == "ACTIVE" else "Not bookable",
                        1.0 if a["status"] == "ACTIVE" else 0.0, PRIMARY,
                        "Devices and lab benches are booked by the hour; their stock does not decrease.")

        ctk.CTkLabel(right, text="Recent history", font=font(15, "bold"), text_color=TEXT,
                     anchor="w").pack(fill="x", pady=(16, 4))
        if not history:
            ctk.CTkLabel(right, text="No history yet.", font=font(13), text_color=MUTED,
                         anchor="w").pack(fill="x")
        for e in history:
            row = ctk.CTkFrame(right, fg_color="transparent", width=1, height=1)
            row.pack(fill="x", pady=2)
            when = e["created_at"]
            when_txt = when.astimezone().strftime("%d.%m.%Y %H:%M") if isinstance(when, datetime) else str(when)
            ctk.CTkLabel(row, text=when_txt, width=120, anchor="w", font=font(12),
                         text_color=MUTED).pack(side="left")
            badge(row, e["event_type"].replace("_", " ").title(),
                  EVENT_COLORS.get(e["event_type"], GREY), size=11).pack(side="left", padx=(0, 10))
            what = " · ".join(x for x in (e.get("experiment"), e.get("user_name"), e.get("note")) if x)
            ctk.CTkLabel(row, text=what or "—", anchor="w", font=font(13), text_color=TEXT).pack(side="left", fill="x", expand=True)
            if e.get("quantity") is not None:
                ctk.CTkLabel(row, text=fmt_qty(e["quantity"], e.get("unit")), font=font(13, "bold"),
                             text_color=TEXT).pack(side="right")

        btns = ctk.CTkFrame(right, fg_color="transparent", width=1, height=1)
        btns.pack(fill="x", pady=(18, 4))
        ctk.CTkButton(btns, text="Report fault", height=40, corner_radius=20, fg_color=CARD,
                      border_width=1, border_color=BORDER, text_color=TEXT, hover_color="#EEEEEE",
                      font=font(14, "bold"), command=self.report_fault).pack(side="left")
        if is_admin:
            ctk.CTkButton(btns, text="Edit asset", height=40, corner_radius=20, fg_color=PRIMARY,
                          hover_color=PRIMARY_HOVER, font=font(14, "bold"),
                          command=self.edit).pack(side="left", padx=(10, 0))
        ctk.CTkButton(btns, text="Close", height=40, width=90, corner_radius=20, fg_color=BG,
                      text_color=TEXT, hover_color="#E4E4E4", font=font(14),
                      command=self.destroy).pack(side="right")

    @staticmethod
    def _meter(master: Any, title: str, value: str, frac: float, color: str, note: str) -> None:
        box = ctk.CTkFrame(master, fg_color=CARD, border_width=1, border_color=BORDER, corner_radius=12)
        box.pack(side="left", fill="both", expand=True, padx=(0, 10))
        head = ctk.CTkFrame(box, fg_color="transparent", width=1, height=1)
        head.pack(fill="x", padx=14, pady=(12, 6))
        ctk.CTkLabel(head, text=title, font=font(13, "bold"), text_color=TEXT).pack(side="left")
        ctk.CTkLabel(head, text=value, font=font(20, "bold"), text_color=TEXT).pack(side="right")
        bar = ctk.CTkProgressBar(box, height=10, corner_radius=5, fg_color=TRACK, progress_color=color)
        bar.set(frac)
        bar.pack(fill="x", padx=14)
        ctk.CTkLabel(box, text=note, font=font(11), text_color=MUTED, anchor="w", justify="left",
                     wraplength=260).pack(fill="x", padx=14, pady=(6, 12))

    # --- actions ------------------------------------------------------------
    def report_fault(self) -> None:
        dlg = ctk.CTkInputDialog(text=f"Describe the problem with {self.asset['name']}:",
                                 title="Report fault")
        text = dlg.get_input()
        if not text or not text.strip():
            return
        try:
            self.db.submit_feedback(self.user["user_id"], "FAULT_DAMAGE",
                                    f"Fault: {self.asset['name']}", text.strip(),
                                    asset_id=self.asset_id)
        except DatabaseError as exc:
            messagebox.showerror("Report fault", str(exc), parent=self)
            return
        messagebox.showinfo("Report fault", "Thank you. The Lab Admin will review your report.",
                            parent=self)

    def edit(self) -> None:
        from asset_management_screen import AssetEditDialog     # lazy: avoids a circular import

        def saved(_row: Any = None) -> None:
            self.render()
            if self.on_changed:
                self.on_changed()

        AssetEditDialog(self, self.db, asset=self.asset, on_saved=saved)


# ----------------------------------------------------------------------
if __name__ == "__main__":
    # needs DATABASE_URL; opens as the Lab Admin of the seed data
    demo("Inventory — test", lambda area: InventoryPage(
        area, {"user_id": 6, "full_name": "Mehmet Öztürk", "role": "LAB_ADMIN"}))