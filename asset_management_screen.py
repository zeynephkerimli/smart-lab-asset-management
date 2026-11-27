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

Tabs: Stock (glassware + chemicals) · Benches · All assets.
Per-column filters, 10 rows per page, info / edit buttons on every row.
Status changes and restocks are logged by the database automatically
(asset_events: STATUS_CHANGED / RESTOCKED).

Try it alone:   python asset_management_screen.py   (needs DATABASE_URL)
"""

from __future__ import annotations

from tkinter import messagebox
from typing import Any, Callable, Optional

import customtkinter as ctk

from database import DatabaseError, get_db
from inventory_common import (BG, BORDER, CARD, CATEGORY_COLORS, CATEGORY_LABELS, GREEN, IMAGE_BG,
                              MONO, MUTED, PRIMARY, PRIMARY_HOVER, STATUS_LABELS, TEXT, alerts_for,
                              asset_image, badge, bring_to_front, demo, fmt_qty, font, is_bench, kind, num,
                              run_async)

PAGE_SIZE = 10
# (title, minsize px, weight) — the same config is applied to header, filter row and every row
# fits the default 1100 px window of SmartLabApp; "Asset name" takes the extra width
COLUMNS = [("Actions", 80, 0), ("Photo", 64, 0), ("Category", 110, 0), ("Active", 56, 0),
           ("Tags", 150, 0), ("Serial / QR", 130, 0), ("Asset name", 170, 1), ("Stock", 90, 0)]
TABS = ("Stock", "Benches", "All assets")


def _columns(frame: Any) -> None:
    for i, (_t, minsize, weight) in enumerate(COLUMNS):
        frame.grid_columnconfigure(i, minsize=minsize, weight=weight)


def tags_for(asset: dict) -> list[tuple[str, tuple[str, str]]]:
    tags = alerts_for(asset)
    if is_bench(asset):
        tags.append(("Bench", GREEN))
    return tags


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
        self.page = 0
        self.tab = "All assets"
        self._job = None

        panel = ctk.CTkFrame(self, fg_color=CARD, corner_radius=16, border_width=1, border_color=BORDER)
        panel.pack(fill="x", pady=(10, 0))

        # --- head: title · count  |  tabs  + add -----------------------------
        head = ctk.CTkFrame(panel, fg_color="transparent", width=1, height=1)
        head.pack(fill="x", padx=22, pady=(18, 12))
        self.count = ctk.CTkLabel(head, text="Loading…", font=font(15, "bold"), text_color=TEXT)
        self.count.pack(side="left")
        ctk.CTkButton(head, text="+ Add asset", height=36, corner_radius=18, fg_color=PRIMARY,
                      hover_color=PRIMARY_HOVER, font=font(13, "bold"),
                      command=self.add_asset).pack(side="right", padx=(10, 0))
        self.tabs = ctk.CTkSegmentedButton(head, values=list(TABS), command=self.set_tab, height=36,
                                           font=font(13), selected_color=PRIMARY,
                                           selected_hover_color=PRIMARY_HOVER, unselected_color=CARD,
                                           unselected_hover_color="#EEEEEE", text_color=TEXT,
                                           fg_color=BORDER)
        self.tabs.set(self.tab)
        self.tabs.pack(side="right")

        # --- table ------------------------------------------------------------
        table = ctk.CTkFrame(panel, fg_color=CARD, corner_radius=10, border_width=1, border_color=BORDER)
        table.pack(fill="x", padx=22)

        header = ctk.CTkFrame(table, fg_color="#F5F5F5", corner_radius=0)
        header.pack(fill="x", padx=1, pady=(1, 0))
        _columns(header)
        for i, (title, _m, _w) in enumerate(COLUMNS):
            ctk.CTkLabel(header, text=title, font=font(12, "bold"), text_color="#4A4A4A",
                         anchor="e" if title == "Stock" else "w").grid(
                row=0, column=i, sticky="ew", padx=10, pady=8)

        filters = ctk.CTkFrame(table, fg_color="#FAFAFA", corner_radius=0)
        filters.pack(fill="x", padx=1)
        _columns(filters)
        self.filters: dict[int, ctk.CTkEntry] = {}
        for i, hint in ((2, "Category"), (4, "Tag"), (5, "Serial"), (6, "Search name…")):
            e = ctk.CTkEntry(filters, width=40, height=28, corner_radius=6, border_color=BORDER,
                             fg_color=CARD, placeholder_text=hint, font=font(12))     # sticky="ew" widens it
            e.grid(row=0, column=i, sticky="ew", padx=6, pady=6)
            e.bind("<KeyRelease>", self._on_filter)
            self.filters[i] = e

        self.body = ctk.CTkFrame(table, fg_color=CARD, corner_radius=0, height=1)
        self.body.pack(fill="x", padx=1, pady=(0, 1))

        # --- footer -------------------------------------------------------------
        foot = ctk.CTkFrame(panel, fg_color="transparent", width=1, height=1)
        foot.pack(fill="x", padx=22, pady=12)
        self.showing = ctk.CTkLabel(foot, text="", font=font(13), text_color=MUTED)
        self.showing.pack(side="left")
        self.next_btn = ctk.CTkButton(foot, text="Next ›", width=80, height=30, corner_radius=15,
                                      fg_color=CARD, border_width=1, border_color=BORDER,
                                      text_color=TEXT, hover_color="#EEEEEE", font=font(12),
                                      command=lambda: self.go(1))
        self.next_btn.pack(side="right")
        self.page_label = ctk.CTkLabel(foot, text="", font=font(13), text_color=MUTED)
        self.page_label.pack(side="right", padx=10)
        self.prev_btn = ctk.CTkButton(foot, text="‹ Prev", width=80, height=30, corner_radius=15,
                                      fg_color=CARD, border_width=1, border_color=BORDER,
                                      text_color=TEXT, hover_color="#EEEEEE", font=font(12),
                                      command=lambda: self.go(-1))
        self.prev_btn.pack(side="right")

        self.reload()

    # ------------------------------------------------------------------ data
    def reload(self, keep_page: bool = False) -> None:
        def failed(exc: Exception) -> None:
            self._clear()
            ctk.CTkLabel(self.body, text=f"Cannot load assets: {exc}", font=font(13),
                         text_color=MUTED).pack(anchor="w", padx=12, pady=12)

        run_async(self, self.run_task, self.db.get_assets,
                  lambda assets: self._loaded(assets, keep_page), failed)

    def _loaded(self, assets: list[dict], keep_page: bool) -> None:
        self.assets = assets
        self.count.configure(text=f"{len(assets)} assets")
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

    def _apply(self, keep_page: bool = False) -> None:
        self.rows = [a for a in self.assets if self._in_tab(a) and self._matches(a)]
        pages = max(1, -(-len(self.rows) // PAGE_SIZE))
        self.page = min(self.page, pages - 1) if keep_page else 0
        self._render()

    # ---------------------------------------------------------------- render
    def _clear(self) -> None:
        for w in self.body.winfo_children():
            w.destroy()

    def _render(self) -> None:
        self._clear()
        n = len(self.rows)
        pages = max(1, -(-n // PAGE_SIZE))
        start = self.page * PAGE_SIZE
        chunk = self.rows[start:start + PAGE_SIZE]
        if not chunk:
            ctk.CTkLabel(self.body, text="No assets match these filters.", font=font(13),
                         text_color=MUTED).pack(anchor="w", padx=12, pady=12)
        for i, a in enumerate(chunk):
            self._row(a, odd=i % 2 == 1)
        self.showing.configure(text=f"Showing {start + 1 if n else 0}–{start + len(chunk)} of {n} assets")
        self.page_label.configure(text=f"Page {self.page + 1} / {pages}")
        self.prev_btn.configure(state="normal" if self.page > 0 else "disabled")
        self.next_btn.configure(state="normal" if self.page < pages - 1 else "disabled")

    def _row(self, a: dict, odd: bool) -> None:
        row = ctk.CTkFrame(self.body, fg_color="#FCFCFC" if odd else CARD, corner_radius=0, height=56)
        row.pack(fill="x")
        _columns(row)

        acts = ctk.CTkFrame(row, fg_color="transparent", width=1, height=1)
        acts.grid(row=0, column=0, sticky="w", padx=6, pady=8)
        for text, cmd in (("ⓘ", lambda: self.details(a)), ("✎", lambda: self.edit(a))):
            ctk.CTkButton(acts, text=text, width=32, height=32, corner_radius=16, fg_color="transparent",
                          hover_color="#EEEEEE", text_color=TEXT, font=font(15), command=cmd).pack(side="left")

        thumb = ctk.CTkFrame(row, width=40, height=40, fg_color=IMAGE_BG, corner_radius=8)
        thumb.grid(row=0, column=1, sticky="w", padx=10)
        thumb.grid_propagate(False)
        ctk.CTkLabel(thumb, text="", image=asset_image(a, 40)).place(relx=0.5, rely=0.5, anchor="center")

        k = kind(a)
        cat = ctk.CTkFrame(row, fg_color="transparent", width=1, height=1)
        cat.grid(row=0, column=2, sticky="w", padx=10)
        ctk.CTkFrame(cat, width=8, height=8, corner_radius=4, fg_color=CATEGORY_COLORS[k]).pack(side="left", padx=(0, 6))
        ctk.CTkLabel(cat, text=CATEGORY_LABELS[k], font=font(13), text_color=TEXT).pack(side="left")

        active = a["status"] == "ACTIVE"
        ctk.CTkLabel(row, text="✓" if active else "—", font=font(15, "bold"),
                     text_color="#3E5E31" if active else "#9A2A22").grid(row=0, column=3, sticky="w", padx=14)

        tags = ctk.CTkFrame(row, fg_color="transparent", width=1, height=1)
        tags.grid(row=0, column=4, sticky="w", padx=10)
        all_tags = tags_for(a)
        if all_tags:                                   # one tag fits the column; "+1" for the rest
            badge(tags, all_tags[0][0], all_tags[0][1], size=11).pack(side="left")
        if len(all_tags) > 1:
            ctk.CTkLabel(tags, text=f"+{len(all_tags) - 1}", font=font(11, "bold"),
                         text_color=MUTED).pack(side="left", padx=(4, 0))

        ctk.CTkLabel(row, text=a["serial_no"], font=ctk.CTkFont(family=MONO, size=12),
                     text_color="#3F3F3F").grid(row=0, column=5, sticky="w", padx=10)
        name = a["name"] + (f" · {a['brand']}" if a.get("brand") else "")
        ctk.CTkLabel(row, text=name, font=font(13), text_color=TEXT, anchor="w", justify="left",
                     wraplength=260).grid(row=0, column=6, sticky="ew", padx=10)
        ctk.CTkLabel(row, text=fmt_qty(a["current_stock"], a["unit"]), font=font(13, "bold"),
                     text_color="#9A2A22" if a.get("is_low_stock") else TEXT,
                     anchor="e").grid(row=0, column=7, sticky="e", padx=12)
        ctk.CTkFrame(self.body, height=1, fg_color="#ECECEC", corner_radius=0).pack(fill="x")

    # ---------------------------------------------------------------- events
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

    def _after_save(self) -> None:
        self.reload(keep_page=True)


# ======================================================================
# Add / edit dialog (Lab Admin)
# ======================================================================
CATEGORIES = ("DEVICE", "GLASSWARE", "CHEMICAL")
UNIT_OF = {"DEVICE": "PIECE", "GLASSWARE": "PIECE", "CHEMICAL": "ML"}   # BR-04
STATUSES = ("ACTIVE", "MAINTENANCE", "FAULTY")


class AssetEditDialog(ctk.CTkToplevel):
    NUMERIC = ("current_stock", "critical_threshold", "breakage_count", "breakage_threshold")

    def __init__(self, master: Any, db: Any, asset: Optional[dict] = None,
                 on_saved: Optional[Callable[[], None]] = None):
        super().__init__(master)
        self.db = db
        self.asset = asset
        self.on_saved = on_saved
        self.title("Edit asset" if asset else "Add asset")
        self.geometry("580x760")
        self.resizable(False, False)
        self.configure(fg_color=BG)

        box = ctk.CTkFrame(self, fg_color=CARD, corner_radius=16, border_width=1, border_color=BORDER)
        box.pack(fill="both", expand=True, padx=18, pady=(18, 0))
        box.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(box, text=f"{'Edit' if asset else 'Add'} asset", font=font(20, "bold"),
                     text_color=TEXT).grid(row=0, column=0, columnspan=2, sticky="w", padx=16, pady=(14, 10))

        a = asset or {}
        self.vars: dict[str, Any] = {}
        r = 1
        for key, label in (("name", "Name *"), ("brand", "Brand"), ("serial_no", "Serial no / QR *")):
            self._entry(box, r, key, label, a.get(key) or "")
            r += 1

        ctk.CTkLabel(box, text="Category *", font=font(13), text_color=TEXT).grid(row=r, column=0, sticky="w", padx=16, pady=6)
        self.category = ctk.CTkOptionMenu(box, values=list(CATEGORIES), command=self._on_category,
                                          fg_color=PRIMARY, button_color=PRIMARY_HOVER, font=font(13))
        self.category.set(a.get("category", "GLASSWARE"))
        self.category.grid(row=r, column=1, sticky="ew", padx=16, pady=6)
        r += 1
        self.unit_label = ctk.CTkLabel(box, text="", font=font(12), text_color=MUTED)
        self.unit_label.grid(row=r, column=1, sticky="w", padx=16)
        r += 1

        for key, label in (("current_stock", "Current stock *"), ("critical_threshold", "Critical threshold"),
                           ("breakage_count", "Broken so far"), ("breakage_threshold", "Breakage limit")):
            value = a.get(key)
            default = {"current_stock": "0", "critical_threshold": "0", "breakage_count": "0",
                       "breakage_threshold": "5"}[key]
            self._entry(box, r, key, label, fmt_qty(value) if value is not None else default)
            r += 1

        self._entry(box, r, "photo_url", "Photo URL", a.get("photo_url") or "")
        r += 1
        ctk.CTkLabel(box, text="Tip: a file images/assets/<serial>.png is used before the URL.",
                     font=font(11), text_color=MUTED).grid(row=r, column=1, sticky="w", padx=16)
        r += 1

        ctk.CTkLabel(box, text="Status", font=font(13), text_color=TEXT).grid(row=r, column=0, sticky="w", padx=16, pady=6)
        self.status = ctk.CTkSegmentedButton(box, values=[STATUS_LABELS[s] for s in STATUSES],
                                             selected_color=PRIMARY, selected_hover_color=PRIMARY_HOVER,
                                             font=font(12))
        self.status.set(STATUS_LABELS[a.get("status", "ACTIVE")])
        self.status.grid(row=r, column=1, sticky="ew", padx=16, pady=(6, 16))

        foot = ctk.CTkFrame(self, fg_color="transparent", width=1, height=1)
        foot.pack(fill="x", padx=18, pady=14)
        ctk.CTkButton(foot, text="Save", height=40, width=120, corner_radius=20, fg_color=PRIMARY,
                      hover_color=PRIMARY_HOVER, font=font(14, "bold"), command=self.save).pack(side="right")
        ctk.CTkButton(foot, text="Cancel", height=40, width=100, corner_radius=20, fg_color=CARD,
                      border_width=1, border_color=BORDER, text_color=TEXT, hover_color="#EEEEEE",
                      font=font(14), command=self.destroy).pack(side="right", padx=10)

        self._on_category(self.category.get())
        bring_to_front(self, master)
        self.after(200, self.grab_set)                        # modal

    def _entry(self, box: Any, row: int, key: str, label: str, value: str) -> None:
        ctk.CTkLabel(box, text=label, font=font(13), text_color=TEXT).grid(row=row, column=0, sticky="w", padx=16, pady=6)
        e = ctk.CTkEntry(box, height=34, corner_radius=8, border_color=BORDER, font=font(13))
        if key == "serial_no":
            e.configure(font=ctk.CTkFont(family=MONO, size=13))
        e.insert(0, str(value))
        e.grid(row=row, column=1, sticky="ew", padx=16, pady=6)
        self.vars[key] = e

    def _on_category(self, cat: str) -> None:
        unit = UNIT_OF[cat]
        self.unit_label.configure(text=f"Unit: {unit} ({'whole pieces' if unit == 'PIECE' else 'millilitres'})")
        glass = cat == "GLASSWARE"
        for key in ("breakage_count", "breakage_threshold"):
            self.vars[key].configure(state="normal" if glass else "disabled")

    def _collect(self) -> dict:
        cat = self.category.get()
        data: dict[str, Any] = {"name": self.vars["name"].get().strip(),
                                "brand": self.vars["brand"].get().strip() or None,
                                "serial_no": self.vars["serial_no"].get().strip(),
                                "category": cat, "unit": UNIT_OF[cat],
                                "photo_url": self.vars["photo_url"].get().strip() or None,
                                "status": STATUSES[[STATUS_LABELS[s] for s in STATUSES].index(self.status.get())]}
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
        try:
            data = self._collect()
        except ValueError as exc:
            messagebox.showerror("Asset", str(exc), parent=self)
            return
        try:
            if self.asset is None:
                self.db.add_asset(**data)
            else:
                changed = {k: v for k, v in data.items() if self._differs(self.asset.get(k), v)}
                if changed:
                    self.db.update_asset(self.asset["asset_id"], **changed)
        except DatabaseError as exc:
            messagebox.showerror("Asset", str(exc), parent=self)
            return
        self.destroy()
        if self.on_saved:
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