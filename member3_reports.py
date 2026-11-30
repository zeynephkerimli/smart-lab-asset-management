"""
member3_reports.py — Reports screen of the Lab Admin (Member 3)
===============================================================
Uses the menu tab that already exists in ui_screens.MENU_RAIL:

    tab       role       screen
    reports   LAB_ADMIN  ReportsScreen  (chemical consumption + breakage frequency (fragility)
                                         for a period, summary numbers, CSV export for the
                                         purchasing office)

Same look and the same base class as member3_screens.py. The calculations are in
report_service.py; every database call uses the existing database.py functions and runs
in the background. The database is not changed.

member3_screens.py adds this screen to its SCREENS table, so ui_screens.Member3Page opens it.

Test alone (signs in like the app):  python member3_reports.py mehmet.ozturk@example.edu 1234
"""
from __future__ import annotations

import math
import textwrap
import time
from datetime import date
from tkinter import filedialog

import customtkinter as ctk

from inventory_common import box
from member3_screens import (SEP, SMALL_SIZE, TEXT_SIZE, Member3Screen, card, card_title, font,
                             secondary_button)
from report_service import DEFAULT_PERIOD, PERIODS, ReportService
from ui_screens import AMBER, BORDER, CORAL, FIELD, FIELD_HOVER, MOSS, MOSS_HOVER, MUTED, TEXT, WHITE, icon

COLUMNS = 7                   # columns per chart; the CSV export has all of them
CHART_HEIGHT = 250            # px (before Windows display scaling)
CACHE_SECONDS = 120           # opening the tab again within 2 minutes does not read the database again
LEVELS = {"OVER": CORAL, "NEAR": AMBER, "OK": MOSS}   # fragility level -> column colour


def amount(value: float, unit: str = "ML") -> str:
    """1565.0 -> '1,565 ml'"""
    text = f"{value:,.0f}" if value == int(value) else f"{value:,.1f}"
    return f"{text} ml" if unit == "ML" else text


def nice_step(biggest: float) -> float:
    """Grid step so that 4 steps cover the biggest value with round numbers (1, 2, 2.5, 5 x 10^n)."""
    raw = max(biggest, 1e-9) * 1.08 / 4
    power = 10 ** math.floor(math.log10(raw))
    return next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw)


def short_lines(name: str, chars: int) -> str:
    """Column name in at most 3 lines (whole words), '…' if it is longer."""
    lines = textwrap.wrap(name, width=max(chars, 6), break_long_words=False) or [""]
    if len(lines) > 3:
        lines = lines[:2] + [lines[2][:max(chars - 1, 4)].rstrip() + "…"]
    return "\n".join(lines)


def legend(parent, entries: list[tuple[str, str]]) -> None:
    """Colour key under a chart: a small square + text for each colour."""
    row = box(parent)
    row.pack(fill="x", padx=18, pady=(2, 0))
    for color, text in entries:
        ctk.CTkFrame(row, fg_color=color, width=12, height=12, corner_radius=3).pack(side="left", padx=(0, 6))
        ctk.CTkLabel(row, text=text, font=font(SMALL_SIZE), text_color=MUTED).pack(side="left", padx=(0, 16))


class ColumnChart(ctk.CTkFrame):
    """Simple column (bar) chart drawn on a Canvas, in the app's colours.
    One column per item; the value is written above it and the name below it.
    Hover = details in the grey line under the chart, click = on_click(item)."""

    def __init__(self, parent, items: list[dict], value, text, color, detail, on_click,
                 unit: str = "", limit: float | None = None):
        super().__init__(parent, fg_color="transparent")
        self.pack(fill="x", padx=12, pady=(8, 0))
        self.items, self.value, self.text, self.color = items, value, text, color
        self.detail, self.on_click, self.unit, self.limit = detail, on_click, unit, limit
        self.k = ctk.ScalingTracker.get_widget_scaling(self)          # Windows 125 % / 150 % display
        self.family = font(TEXT_SIZE).cget("family")
        self.canvas = ctk.CTkCanvas(self, height=int(CHART_HEIGHT * self.k), bg=WHITE, highlightthickness=0)
        self.canvas.pack(fill="x")
        self.hint = ctk.CTkLabel(self, text="Point at a column to see the details.", font=font(SMALL_SIZE),
                                 text_color=MUTED, anchor="w", justify="left", fg_color=FIELD, corner_radius=8,
                                 height=30, wraplength=520)
        self.hint.pack(fill="x", padx=6, pady=(4, 6))
        self.bars: dict[int, dict] = {}
        self.canvas.bind("<Configure>", lambda _e: self.draw())
        self.canvas.bind("<Motion>", self.hover)
        self.canvas.bind("<Leave>", lambda _e: self.hover(None))
        self.canvas.bind("<Button-1>", self.click)

    def f(self, size: int, bold: bool = False) -> tuple:
        return (self.family, -int(size * self.k), "bold" if bold else "normal")

    def draw(self) -> None:
        cv, k = self.canvas, self.k
        cv.delete("all")
        self.bars.clear()
        w, h = cv.winfo_width(), int(CHART_HEIGHT * k)
        if w < 50:
            return
        left, right, top, bottom = 44 * k, 10 * k, 24 * k, 56 * k        # room for numbers and names
        plot_h, plot_w = h - top - bottom, w - left - right
        step = nice_step(max([self.value(i) for i in self.items] + [self.limit or 0]))
        top_value = step * 4
        y = lambda v: top + plot_h * (1 - v / top_value)                  # noqa: E731
        # light grid lines with round numbers on the left
        for n in range(5):
            v = step * n
            cv.create_line(left, y(v), w - right, y(v), fill=BORDER if n else MUTED, width=1)
            label = f"{v:,.0f}" if step >= 1 else f"{v:.2f}".rstrip("0").rstrip(".")
            cv.create_text(left - 6 * k, y(v), text=label, anchor="e", fill=MUTED, font=self.f(11))
        if self.unit:
            cv.create_text(left - 6 * k, top - 14 * k, text=self.unit, anchor="e", fill=MUTED, font=self.f(11))
        if self.limit:
            cv.create_line(left, y(self.limit), w - right, y(self.limit), fill=CORAL, width=2, dash=(6, 4))
            cv.create_text(w - right, y(self.limit) - 9 * k, text="limit", anchor="e", fill=CORAL,
                           font=self.f(11, True))
        slot = plot_w / len(self.items)
        col_w = min(46 * k, slot * 0.56)
        for n, item in enumerate(self.items):
            cx = left + slot * (n + 0.5)
            v = self.value(item)
            x0, x1, y0, y1 = cx - col_w / 2, cx + col_w / 2, y(v), y(0)
            bar = cv.create_rectangle(x0, min(y0, y1 - 2), x1, y1, fill=self.color(item), outline="")
            self.bars[bar] = item
            cv.create_text(cx, y0 - 9 * k, text=self.text(item), fill=TEXT, font=self.f(12, True))
            cv.create_text(cx, y1 + 6 * k, text=short_lines(item["name"], int(slot / (6.2 * k))), anchor="n",
                           fill=TEXT, font=self.f(11), justify="center")
            # an invisible wider box, so the mouse does not have to be exactly on a thin column
            hit = cv.create_rectangle(cx - slot / 2, top, cx + slot / 2, h, outline="", fill="")
            self.bars[hit] = item

    def item_at(self, event) -> dict | None:
        if event is None:
            return None
        for obj in reversed(self.canvas.find_overlapping(event.x, event.y, event.x, event.y)):
            if obj in self.bars:
                return self.bars[obj]
        return None

    def hover(self, event) -> None:
        item = self.item_at(event)
        self.canvas.configure(cursor="hand2" if item else "")
        self.hint.configure(text=f"  {self.detail(item)}" if item else "  Point at a column to see the details.",
                            text_color=TEXT if item else MUTED)

    def click(self, event) -> None:
        item = self.item_at(event)
        if item:
            self.on_click(item)


class ReportsScreen(Member3Screen):
    _cache: dict = {}                                    # shared by every ReportsScreen: {"raw", "time"}

    def __init__(self, *args, **kwargs):
        self.period = DEFAULT_PERIOD
        self.raw: dict | None = None
        self.force = False
        super().__init__(*args, **kwargs)

    @property
    def reports(self) -> ReportService:
        return ReportService(self.db)

    # ---- data
    def fetch(self) -> dict:
        cache = ReportsScreen._cache
        if not self.force and cache and time.time() - cache["time"] < CACHE_SECONDS:
            return cache["raw"]
        raw = self.reports.load()
        ReportsScreen._cache = {"raw": raw, "time": time.time()}
        self.force = False
        return raw

    def refresh(self) -> None:
        self.force = True
        self.message.hide()
        self.reload()

    def set_period(self, name: str) -> None:
        """Only the period changes: draw again from the data already read (no database call)."""
        self.period = name
        self.message.hide()
        if self.raw is not None:
            self._show_data(self.raw)

    # ---- page
    def render(self, raw: dict) -> None:
        self.raw = raw
        self.report = r = self.reports.build(raw, self.period, date.today())
        self.render_bar(r)
        self.render_summary(r["summary"])
        row = box(self.body)
        row.pack(fill="both", expand=True)
        row.grid_columnconfigure((0, 1), weight=1, uniform="half")
        left, right = box(row), box(row)
        left.grid(row=0, column=0, sticky="nwe", padx=(0, 8))
        right.grid(row=0, column=1, sticky="nwe", padx=(8, 0))
        self.render_chemicals(left, r)
        self.render_glassware(right, r)

    def render_bar(self, r: dict) -> None:
        bar_row = box(self.body)
        bar_row.pack(fill="x", pady=(6, 12))
        capsule = ctk.CTkFrame(bar_row, fg_color=FIELD, corner_radius=24, height=48)
        capsule.pack(side="left")
        for i, name in enumerate(PERIODS):
            on = name == self.period
            first, last = i == 0, i == len(PERIODS) - 1
            ctk.CTkButton(capsule, text=name, height=40, width=150, corner_radius=20,
                          font=font(TEXT_SIZE + 1, bold=True), text_color=WHITE if on else TEXT,
                          fg_color=MOSS if on else FIELD, hover_color=MOSS_HOVER if on else FIELD_HOVER,
                          command=lambda n=name: self.set_period(n)).pack(
                side="left", pady=4, padx=(14 if first else 4, 14 if last else 0))
        ctk.CTkButton(bar_row, text="Export CSV", command=self.export, height=40, width=130, corner_radius=20,
                      fg_color=MOSS, hover_color=MOSS_HOVER, text_color=WHITE,
                      font=font(TEXT_SIZE, bold=True)).pack(side="right")
        secondary_button(bar_row, "Refresh", self.refresh, width=110).pack(side="right", padx=(0, 8))
        ctk.CTkLabel(bar_row, text=r["label"], font=font(SMALL_SIZE), text_color=MUTED).pack(side="right", padx=14)

    def render_summary(self, s: dict) -> None:
        row = box(self.body)
        row.pack(fill="x", pady=(0, 12))
        row.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="tile")
        top = s["top_experiment"]
        tiles = [
            ("calendar", "Lab sessions", str(s["sessions"]),
             f"Most run: {top[0]}" if top else "No session in this period"),
            ("bottle", "Chemicals used", amount(s["ml_used"]),
             f"{s['chemicals_used']} chemicals{SEP}{s['order_soon']} to order soon"),
            ("erlen", "Glassware broken", f"{s['broken']} pieces",
             f"{s['over_limit']} items over the breakage limit"),
            ("petition", "Petitions & faults", str(s["feedback"]),
             f"{s['faults']} fault reports{SEP}{s['open']} still open"),
        ]
        for i, (icon_name, title, value, sub) in enumerate(tiles):
            tile = ctk.CTkFrame(row, fg_color=WHITE, corner_radius=10, border_width=2, border_color=BORDER)
            tile.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 6, 0 if i == 3 else 6))
            ctk.CTkLabel(tile, text=f"  {title}", image=icon(icon_name, MOSS, 18), compound="left",
                         font=font(SMALL_SIZE, bold=True), text_color=MUTED, anchor="w").pack(
                fill="x", padx=16, pady=(12, 0))
            ctk.CTkLabel(tile, text=value, font=font(24, bold=True), text_color=TEXT, anchor="w").pack(
                fill="x", padx=16)
            ctk.CTkLabel(tile, text=sub, font=font(SMALL_SIZE), text_color=MUTED, anchor="w",
                         wraplength=250, justify="left").pack(fill="x", padx=16, pady=(0, 12))

    def render_chemicals(self, parent, r: dict) -> None:
        c = card(parent, fill="both", expand=True)
        card_title(c, "Chemical consumption", "ml used in this period, most used first.", "bottle")
        rows = [x for x in r["chemicals"] if x["used"] > 0][:COLUMNS]
        if not rows:
            self.empty(c, "No chemical was used in this period.")
            return

        def detail(x: dict) -> str:
            when = f"threshold in ~{x['days_left']} days" if x["days_left"] else "at its threshold"
            return (f"{x['name']}{SEP}{amount(x['used'], x['unit'])} used{SEP}"
                    f"{amount(x['stock'], x['unit'])} left{SEP}{when}")

        ColumnChart(c, rows, value=lambda x: x["used"], text=lambda x: f"{x['used']:,.0f}",
                    color=lambda x: AMBER if x["order_soon"] else MOSS, detail=detail,
                    on_click=self.open_item, unit="ml")
        legend(c, [(MOSS, "Enough stock"), (AMBER, "Order soon")])
        self.more(c, len([x for x in r["chemicals"] if x["used"] > 0]), "chemicals")

    def render_glassware(self, parent, r: dict) -> None:
        c = card(parent, fill="both", expand=True)
        card_title(c, "Breakage frequency",
                   "Fragility = broken ÷ breakage limit. Dashed line = limit (1.00).", "erlen")
        rows = [g for g in r["glassware"] if g["broken_total"] > 0]
        if not rows:
            self.empty(c, "No glassware has been broken.")
            return

        def detail(g: dict) -> str:
            return (f"{g['name']}{SEP}{g['broken_total']} / {g['limit']} broken{SEP}"
                    f"{g['broken']} in this period{SEP}fragility {g['fragility']:.2f}")

        ColumnChart(c, rows[:COLUMNS], value=lambda g: g["fragility"], text=lambda g: f"{g['fragility']:.2f}",
                    color=lambda g: LEVELS[g["level"]], detail=detail, on_click=self.open_item,
                    limit=1.0)
        legend(c, [(MOSS, "OK"), (AMBER, "Near limit (0.75+)"), (CORAL, "Over limit")])
        self.more(c, len(rows), "items")

    def open_item(self, item: dict) -> None:
        self.go("inventory", asset={"asset_id": item["asset_id"]})

    def more(self, parent, count: int, what: str) -> None:
        text = (f"+ {count - COLUMNS} more {what} in the CSV export.  " if count > COLUMNS else "") + \
               "Click a column to open it in Inventory."
        ctk.CTkLabel(parent, text=text, font=font(SMALL_SIZE), text_color=MUTED, anchor="w").pack(
            fill="x", padx=18, pady=(4, 12))

    def empty(self, parent, text: str) -> None:
        ctk.CTkLabel(parent, text=text, font=font(TEXT_SIZE), text_color=MUTED, anchor="w").pack(
            fill="x", padx=18, pady=(6, 16))

    # ---- export
    def export(self) -> None:
        name = f"lab_report_{self.period.lower().replace(' ', '_')}_{date.today():%Y-%m-%d}.csv"
        path = filedialog.asksaveasfilename(title="Save report", initialfile=name, defaultextension=".csv",
                                            filetypes=[("CSV (Excel)", "*.csv")])
        if not path:
            return
        try:
            self.reports.to_csv(self.report, path)
        except OSError as exc:
            self.show(f"Could not save the file: {exc.strerror or exc}", "error")
            return
        self.show(f"Report saved: {path}")


REPORT_SCREENS = {("reports", "LAB_ADMIN"): ("Reports", ReportsScreen)}


if __name__ == "__main__":
    # python member3_reports.py mehmet.ozturk@example.edu 1234
    import sys
    from pathlib import Path

    from dotenv import load_dotenv

    from inventory_common import demo
    from models_patterns import AuthService
    load_dotenv(Path(__file__).with_name(".env"))
    if len(sys.argv) < 3:
        raise SystemExit("Usage: python member3_reports.py <lab admin e-mail> <password>")
    user = AuthService().sign_in("LAB_ADMIN", sys.argv[1], sys.argv[2])
    demo(f"Reports — {user['full_name']}", lambda area: ReportsScreen(area, user))
