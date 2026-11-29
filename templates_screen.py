"""
templates_screen.py — Experiment Templates (Member 1, FR-03)
============================================================
Draft F: template list on the left, the selected template's materials on the
right with live availability for a chosen date / time (BR-03).

    ExperimentTemplatesPage(master, user, run_task=None, on_use_template=None)

Shown to all four roles. UNDERGRAD only browses (their template comes from the
instructor's lab session). For the other roles a "Use this template" button
appears IF the caller passes `on_use_template(template, start, end)` — that is
the hook into Member 2's booking / session form (template = {"template_id",
"name", "category"}, start / end = timezone-aware datetimes).

Loading is quick on a slow connection: the template list is ONE query; the
selected template's materials are loaded next; the material counts / warnings of
the other templates fill in afterwards in the background.

The page has no scrollbar of its own: put it inside an area that scrolls
(SmartLabApp.content in ui_screens.py does).

Try it alone:   python templates_screen.py   (needs DATABASE_URL)
"""

from __future__ import annotations

import traceback
from datetime import datetime, timedelta
from typing import Any, Callable, Optional

import customtkinter as ctk

from database import DatabaseError, get_db
from inventory_common import (AMBER, BORDER, CARD, CATEGORY_COLORS, CATEGORY_LABELS, GREEN, IMAGE_BG,
                              MONO, MUTED, PRIMARY, PRIMARY_HOVER, RED, TEXT, Chip, asset_image, badge,
                              box, demo, fmt_qty, font, kind, num, run_async)

TEMPLATE_COLORS = {"Analytical": "#5BB8E8", "Organic": "#E055C3",
                   "Physical": "#F2B100", "Inorganic": "#5D8B4B"}
STATUS_TEXT = {"MAINTENANCE": "in maintenance", "FAULTY": "faulty"}

# (title, minsize, weight) — fits the default 1100 px window; category is shown under the name
COLS = (("MATERIAL", 0, 1), ("DEFAULT QTY", 90, 0), ("AVAILABLE", 100, 0), ("CHECK", 175, 0))
LIST_W = 290


def _grid_cols(frame: Any) -> None:
    for i, (_t, minsize, weight) in enumerate(COLS):
        frame.grid_columnconfigure(i, minsize=minsize, weight=weight)


class ExperimentTemplatesPage(ctk.CTkFrame):
    def __init__(self, master: Any, user: dict, db: Any = None, run_task: Optional[Callable] = None,
                 on_use_template: Optional[Callable[[dict, datetime, datetime], None]] = None,
                 **_ignored: Any):
        super().__init__(master, fg_color="transparent")
        self.user = user
        self.db = db or get_db()
        self.run_task = run_task
        self.on_use_template = on_use_template
        self.templates: list[dict] = []
        self.materials: dict[int, list[dict]] = {}       # template_id -> materials (filled lazily)
        self.thresholds: dict[int, float] = {}            # asset_id -> critical threshold
        self.cards: dict[int, ctk.CTkFrame] = {}
        self.chips: dict[Optional[str], Chip] = {}
        self.selected: Optional[int] = None
        self.category: Optional[str] = None
        self._search_job = None

        # --- toolbar ------------------------------------------------------
        bar = box(self)
        bar.pack(fill="x", pady=(4, 14))
        self.chip_row = box(bar)
        self.chip_row.pack(side="left")
        self.search = ctk.CTkEntry(bar, placeholder_text="Search templates", width=260, height=36,
                                   corner_radius=18, border_width=1, border_color=BORDER, fg_color=CARD,
                                   text_color=TEXT, font=font(13))
        self.search.pack(side="right")
        self.search.bind("<KeyRelease>", self._on_search)

        # --- body: list | detail -----------------------------------------
        body = box(self)
        body.pack(fill="x")
        self.list_area = box(body, width=LIST_W)
        self.list_area.pack(side="left", anchor="n", padx=(0, 18))
        self.detail = ctk.CTkFrame(body, fg_color=CARD, corner_radius=16, border_width=1,
                                   border_color=BORDER, height=1)
        self.detail.pack(side="left", anchor="n", fill="x", expand=True)
        self.status = ctk.CTkLabel(self.list_area, text="Loading templates…", font=font(13),
                                   text_color=MUTED, anchor="w", justify="left", wraplength=LIST_W)
        self.status.pack(anchor="w")

        self.reload()

    # ------------------------------------------------------------------ helpers
    def _safe(self, fn: Callable, *args: Any) -> None:
        """Run a UI step; if it fails, show the error on the page instead of freezing on 'Loading…'."""
        try:
            fn(*args)
        except Exception as exc:                               # pragma: no cover - shown to the user
            traceback.print_exc()
            self._show_error(f"Something went wrong while drawing the templates:\n{exc}")

    def _show_error(self, text: str) -> None:
        for w in self.list_area.winfo_children():
            w.destroy()
        ctk.CTkLabel(self.list_area, text=text, font=font(13), text_color=RED[1], anchor="w",
                     justify="left", wraplength=LIST_W).pack(anchor="w")

    # ------------------------------------------------------------------ data
    def reload(self) -> None:
        run_async(self, self.run_task, self.db.get_templates,
                  lambda rows: self._safe(self._templates_loaded, rows),
                  lambda exc: self._show_error(f"Cannot load templates:\n{exc}"))

    def _templates_loaded(self, templates: list[dict]) -> None:
        self.templates = templates
        self._build_chips()
        self._build_cards()
        if not templates:
            self._show_error("No experiment templates in the database yet.")
            return
        self.select(self.selected or templates[0]["template_id"])
        self._load_all_materials()

    def _load_all_materials(self) -> None:
        """Background: thresholds + every template's materials -> counts and warnings on the cards."""
        ids = [t["template_id"] for t in self.templates]

        def work() -> tuple:
            thresholds = {a["asset_id"]: num(a["critical_threshold"]) for a in self.db.get_assets()}
            return thresholds, self.db.get_template_materials_many(ids)     # 1 query, not one per template

        def done(data: tuple) -> None:
            self.thresholds, mats = data
            self.materials.update(mats)
            self._build_cards()
            if self.selected is not None:
                self._mark_selected()
                self._check_slot()                    # thresholds are known now

        run_async(self, self.run_task, work, lambda d: self._safe(done, d), lambda _e: None)

    # ------------------------------------------------------------------ list
    def _build_chips(self) -> None:
        for w in self.chip_row.winfo_children():
            w.destroy()
        self.chips = {}
        cats = sorted({t["category"] for t in self.templates})
        for cat in [None, *cats]:
            n = len(self.templates) if cat is None else sum(t["category"] == cat for t in self.templates)
            chip = Chip(self.chip_row, f"{cat or 'All'} · {n}", dot=TEMPLATE_COLORS.get(cat) if cat else None,
                        command=lambda c=cat: self.set_category(c), active=cat == self.category)
            chip.pack(side="left", padx=(0, 8))
            self.chips[cat] = chip

    def _warning(self, tid: int) -> Optional[str]:
        bad = [m for m in self.materials.get(tid, []) if m["status"] != "ACTIVE"]
        if not bad:
            return None
        first = f"{bad[0]['name']} {STATUS_TEXT.get(bad[0]['status'], bad[0]['status'].lower())}"
        return (f"1 material unavailable · {first}" if len(bad) == 1
                else f"{len(bad)} materials unavailable · {first} …")

    def _build_cards(self) -> None:
        for w in self.list_area.winfo_children():
            w.destroy()
        self.cards = {}
        for t in self.templates:
            tid = t["template_id"]
            card = ctk.CTkFrame(self.list_area, fg_color=CARD, corner_radius=14, border_width=1,
                                border_color=BORDER, width=LIST_W, height=1, cursor="hand2")
            head = box(card)
            head.pack(fill="x", padx=14, pady=(12, 2))
            dot = ctk.CTkFrame(head, width=9, height=9, corner_radius=5,
                               fg_color=TEMPLATE_COLORS.get(t["category"], MUTED))
            dot.pack(side="left", padx=(0, 6))
            cat = ctk.CTkLabel(head, text=t["category"], font=font(12, "bold"), text_color=MUTED, height=18)
            cat.pack(side="left")
            n = len(self.materials[tid]) if tid in self.materials else None
            cnt = ctk.CTkLabel(head, text="" if n is None else f"{n} materials", font=font(12),
                               text_color=MUTED, height=18)
            cnt.pack(side="right")
            name = ctk.CTkLabel(card, text=t["name"], font=font(15, "bold"), text_color=TEXT,
                                anchor="w", justify="left", wraplength=LIST_W - 40)
            name.pack(fill="x", padx=14, pady=(0, 12))
            clickables = [card, head, dot, cat, cnt, name]
            warn = self._warning(tid)
            if warn:
                b = badge(card, warn, AMBER, size=11, wraplength=LIST_W - 50, justify="left")
                b.pack(anchor="w", padx=14, pady=(0, 12))
                name.pack_configure(pady=(0, 6))
                clickables.append(b)
            for w in clickables:
                w.bind("<Button-1>", lambda _e, i=tid: self.select(i))
            self.cards[tid] = card
        self._filter_cards()

    def _filter_cards(self) -> None:
        words = self.search.get().lower().split()
        for t in self.templates:
            card = self.cards[t["template_id"]]
            card.pack_forget()
            if (self.category is None or t["category"] == self.category) and \
                    all(w in t["name"].lower() for w in words):
                card.pack(fill="x", pady=(0, 10))

    def _mark_selected(self) -> None:
        for i, card in self.cards.items():
            card.configure(border_color=PRIMARY if i == self.selected else BORDER,
                           border_width=2 if i == self.selected else 1)

    # ---------------------------------------------------------------- events
    def set_category(self, cat: Optional[str]) -> None:
        self.category = cat
        for c, chip in self.chips.items():
            chip.set_active(c == cat)
        self._filter_cards()

    def _on_search(self, _e: Any = None) -> None:
        if self._search_job:
            self.after_cancel(self._search_job)
        self._search_job = self.after(250, self._filter_cards)

    def select(self, tid: int) -> None:
        self.selected = tid
        self._mark_selected()
        if tid in self.materials:
            self._safe(self._render_detail)
            return
        for w in self.detail.winfo_children():
            w.destroy()
        ctk.CTkLabel(self.detail, text="Loading materials…", font=font(13),
                     text_color=MUTED).pack(anchor="w", padx=24, pady=20)

        def done(mats: list[dict]) -> None:
            self.materials[tid] = mats
            if self.selected == tid:
                self._render_detail()

        def failed(exc: Exception) -> None:
            for w in self.detail.winfo_children():
                w.destroy()
            ctk.CTkLabel(self.detail, text=f"Cannot load the materials: {exc}", font=font(13),
                         text_color=RED[1]).pack(anchor="w", padx=24, pady=20)

        run_async(self, self.run_task, lambda: self.db.get_template_materials(tid),
                  lambda m: self._safe(done, m), failed)

    # ---------------------------------------------------------------- detail
    def _render_detail(self) -> None:
        for w in self.detail.winfo_children():
            w.destroy()
        t = next(x for x in self.templates if x["template_id"] == self.selected)
        mats = self.materials.get(t["template_id"], [])

        head = box(self.detail)
        head.pack(fill="x", padx=24, pady=(20, 12))
        Chip(head, f"{t['category']} · Template #{t['template_id']}",
             dot=TEMPLATE_COLORS.get(t["category"], MUTED), size=12).pack(anchor="w")
        ctk.CTkLabel(head, text=t["name"], font=font(22, "bold"), text_color=TEXT, anchor="w",
                     justify="left", wraplength=540).pack(fill="x", pady=(6, 0))
        counts = {k: sum(1 for m in mats if (kind(m) in ("DEVICE", "BENCH") if k == "DEVICE" else kind(m) == k))
                  for k in ("GLASSWARE", "CHEMICAL", "DEVICE")}
        dev = counts["DEVICE"]
        summary = (f"{len(mats)} materials · {counts['GLASSWARE']} glassware · {counts['CHEMICAL']} chemicals"
                   f" · {dev or 'no'} device{'s' if dev > 1 else ''}")
        ctk.CTkLabel(head, text=summary, font=font(13), text_color=MUTED, anchor="w").pack(fill="x")

        when = box(head)                               # date / time for the availability check
        when.pack(anchor="w", pady=(12, 0))
        start, end = self._default_slot()
        self.date_e = self._field(when, "Date", start.strftime("%d.%m.%Y"), 110)
        self.start_e = self._field(when, "Start", start.strftime("%H:%M"), 70)
        self.end_e = self._field(when, "End", end.strftime("%H:%M"), 70)
        ctk.CTkButton(when, text="Check", width=80, height=34, corner_radius=17, fg_color=PRIMARY,
                      hover_color=PRIMARY_HOVER, font=font(13, "bold"),
                      command=self._check_slot).pack(side="left", anchor="s")

        ctk.CTkFrame(self.detail, height=1, fg_color=BORDER, corner_radius=0).pack(fill="x", padx=24)

        header = ctk.CTkFrame(self.detail, fg_color="#F5F5F5", corner_radius=0, height=1)
        header.pack(fill="x", padx=24, pady=(12, 0))
        _grid_cols(header)
        for i, (title, _m, _w) in enumerate(COLS):
            ctk.CTkLabel(header, text=title, font=font(11, "bold"), text_color=MUTED,
                         anchor="w").grid(row=0, column=i, sticky="w", padx=10, pady=8)
        self.table = box(self.detail)
        self.table.pack(fill="x", padx=24)
        _grid_cols(self.table)

        self.note = ctk.CTkLabel(self.detail, text="", font=font(13), text_color=TEXT, anchor="w",
                                 justify="left", fg_color="#F5F5F5", corner_radius=10, wraplength=600)
        self.note.pack(fill="x", padx=24, pady=(12, 0), ipady=8, ipadx=10)

        foot = box(self.detail)
        foot.pack(fill="x", padx=24, pady=16)
        if self.user.get("role") == "UNDERGRAD":
            ctk.CTkLabel(foot, text="You use this template by joining an instructor's lab session "
                                    "(Lab Sessions).", font=font(13), text_color=MUTED).pack(side="left")
        elif self.on_use_template:
            ctk.CTkButton(foot, text="Use this template  →", height=42, corner_radius=21,
                          fg_color=PRIMARY, hover_color=PRIMARY_HOVER, font=font(14, "bold"),
                          command=self._use).pack(side="right")

        self._check_slot()

    @staticmethod
    def _default_slot() -> tuple[datetime, datetime]:
        now = datetime.now().replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        return now, now + timedelta(hours=2)

    @staticmethod
    def _field(master: Any, label: str, value: str, width: int) -> ctk.CTkEntry:
        cell = box(master)
        cell.pack(side="left", padx=(0, 8))
        ctk.CTkLabel(cell, text=label, font=font(11, "bold"), text_color=MUTED, anchor="w",
                     height=18).pack(fill="x")
        e = ctk.CTkEntry(cell, width=width, height=34, corner_radius=8, border_color=BORDER, font=font(13))
        e.insert(0, value)
        e.pack()
        return e

    def _slot(self) -> Optional[tuple[datetime, datetime]]:
        """Read date + start / end. Times are local (Istanbul) and made timezone-aware."""
        try:
            d = self.date_e.get().strip()
            start = datetime.strptime(f"{d} {self.start_e.get().strip()}", "%d.%m.%Y %H:%M").astimezone()
            end = datetime.strptime(f"{d} {self.end_e.get().strip()}", "%d.%m.%Y %H:%M").astimezone()
        except (ValueError, AttributeError):
            return None
        return (start, end) if end > start else None

    def _check(self, m: dict, avail: Optional[float]) -> tuple[str, tuple[str, str]]:
        if m["status"] != "ACTIVE":
            return f"Unavailable · {m['status'].title()}", RED
        if avail is None:
            return "—", ("#F5F5F5", MUTED)
        qty = num(m["qty"])
        if avail < qty:
            return ("Not enough in this slot" if m["category"] != "DEVICE" else "Booked in this slot"), RED
        if m["category"] != "DEVICE" and avail - qty <= self.thresholds.get(m["asset_id"], 0):
            return "Below critical after use", AMBER
        return "OK", GREEN

    def _check_slot(self) -> None:
        """Ask the database how much of each material is free in the chosen slot (BR-03)."""
        if not hasattr(self, "table") or not self.table.winfo_exists():
            return
        tid, slot = self.selected, self._slot()
        mats = self.materials.get(tid, [])
        if slot is None:
            self._fill_table(tid, None, [None] * len(mats))
            return
        self.note.configure(text="Checking availability…")

        def work() -> list[Optional[float]]:
            try:                                       # 1 query for all materials
                avail = self.db.get_available_qty_many([m["asset_id"] for m in mats], *slot)
            except DatabaseError:
                return [None] * len(mats)
            return [avail.get(m["asset_id"]) for m in mats]

        run_async(self, self.run_task, work, lambda avail: self._safe(self._fill_table, tid, slot, avail),
                  lambda exc: self.note.configure(text=f"Cannot check availability: {exc}"))

    def _fill_table(self, tid: int, slot: Optional[tuple], avails: list) -> None:
        if tid != self.selected or not self.table.winfo_exists():
            return                                  # the user already picked another template
        for w in self.table.winfo_children():
            w.destroy()
        mats = self.materials.get(tid, [])
        problems = 0
        for r, (m, avail) in enumerate(zip(mats, avails)):
            text, colors = self._check(m, avail)
            problems += colors in (RED, AMBER)

            cell = box(self.table)
            cell.grid(row=r * 2, column=0, sticky="w", padx=10, pady=8)
            thumb = box(cell, width=40, height=40)
            thumb.pack(side="left")
            thumb.pack_propagate(False)
            ctk.CTkLabel(thumb, text="", image=asset_image(m, 40)).place(relx=0.5, rely=0.5, anchor="center")
            names = box(cell)
            names.pack(side="left", padx=(10, 0))
            ctk.CTkLabel(names, text=m["name"], font=font(14, "bold"), text_color=TEXT, anchor="w",
                         justify="left", wraplength=230, height=20).pack(fill="x")
            k = kind(m)
            sub = box(names)
            sub.pack(fill="x")
            ctk.CTkFrame(sub, width=8, height=8, corner_radius=4, fg_color=CATEGORY_COLORS[k]).pack(side="left", padx=(0, 5))
            ctk.CTkLabel(sub, text=f"{CATEGORY_LABELS[k]} · ", font=font(11), text_color=MUTED,
                         height=16).pack(side="left")
            ctk.CTkLabel(sub, text=m["serial_no"], font=ctk.CTkFont(family=MONO, size=11),
                         text_color=MUTED, height=16).pack(side="left")

            ctk.CTkLabel(self.table, text=fmt_qty(m["qty"], m["unit"]), font=font(14, "bold"),
                         text_color=TEXT).grid(row=r * 2, column=1, sticky="w", padx=10)
            ctk.CTkLabel(self.table, text="—" if avail is None else fmt_qty(avail, m["unit"]),
                         font=font(13), text_color=TEXT).grid(row=r * 2, column=2, sticky="w", padx=10)
            badge(self.table, text, colors, size=11).grid(row=r * 2, column=3, sticky="w", padx=10)
            ctk.CTkFrame(self.table, height=1, fg_color="#ECECEC", corner_radius=0).grid(
                row=r * 2 + 1, column=0, columnspan=len(COLS), sticky="ew")

        if not mats:
            ctk.CTkLabel(self.table, text="This template has no materials.", font=font(13),
                         text_color=MUTED).grid(row=0, column=0, sticky="w", padx=10, pady=10)
        if slot is None:
            self.note.configure(text="Enter the date as DD.MM.YYYY and times as HH:MM "
                                     "(end after start) to see availability.")
        else:
            s, e = slot
            self.note.configure(
                text=f"ⓘ  Quantities are the template's defaults; they can be changed in the reservation "
                     f"form. Availability is for {s:%d.%m.%Y}, {s:%H:%M}–{e:%H:%M}."
                     + (f"  {problems} material(s) need attention." if problems else ""))

    def _use(self) -> None:
        slot = self._slot()
        if slot is None:
            self.note.configure(text="Please enter a valid date and time first.")
            return
        template = next(t for t in self.templates if t["template_id"] == self.selected)
        self.on_use_template(template, *slot)


# ----------------------------------------------------------------------
if __name__ == "__main__":
    # needs DATABASE_URL; opens as the graduate student of the seed data
    demo("Experiment Templates — test", lambda area: ExperimentTemplatesPage(
        area, {"user_id": 3, "full_name": "Zeynep Demir", "role": "GRAD"},
        on_use_template=lambda t, s, e: print("use template", t["name"], s, e)))