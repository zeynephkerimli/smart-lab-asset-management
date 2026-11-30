"""
report_service.py — Lab Admin Reports: chemical consumption and breakage (Member 3)
==================================================================================
«control» class for the Reports screen (member3_reports.py). No GUI code and no SQL
here, so test_suite.py can test it without a window (a fake database object can be
passed in).

Why these reports (UML guide 3.3 Stakeholders): the department management and the
purchasing office plan the lab budget and the supply frequency from
    * chemical consumption reports   (how much of each chemical was used, when the
                                      stock reaches its threshold at this rate)
    * breakage-frequency reports     (which glassware breaks most: fragility index)

Uses only the existing database.py functions (the database is not changed):
    get_assets()                         stock, thresholds, breakage_count, fragility_index
    get_asset_history(asset_id, limit)   CONSUMED / BROKEN events (written at Check-Out)
    get_session_history(from_date)       lab sessions held
    get_feedback()                       petitions and fault reports
"""
from __future__ import annotations

import csv
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Any, Optional

PERIODS = ["Last 30 days", "This semester", "All time"]
DEFAULT_PERIOD = "This semester"
HISTORY_LIMIT = 500             # events read per asset
PARALLEL_READS = 6              # asset histories read at the same time (one connection each)
ORDER_SOON_DAYS = 21            # "Order soon" when the stock reaches its critical threshold within this
NEAR_LIMIT = 0.75               # fragility index from which glassware is "Near limit"


def semester_start(today: date) -> tuple[str, date]:
    """Fall: 1 September – January, Spring: 1 February – August."""
    if today.month >= 9:
        return f"Fall {today.year}", date(today.year, 9, 1)
    if today.month == 1:
        return f"Fall {today.year - 1}", date(today.year - 1, 9, 1)
    return f"Spring {today.year}", date(today.year, 2, 1)


def period_start(period: str, today: date) -> Optional[date]:
    """First day of the period (None = all time)."""
    if period == "Last 30 days":
        return today - timedelta(days=29)
    if period == "This semester":
        return semester_start(today)[1]
    if period == "All time":
        return None
    raise ValueError(f"Unknown period: {period}")


def period_label(period: str, today: date) -> str:
    start = period_start(period, today)
    if start is None:
        return "All records"
    name = semester_start(today)[0] + ", " if period == "This semester" else ""
    return f"{name}{start:%d.%m.%Y} – {today:%d.%m.%Y}"


def _day(value: Any) -> Optional[date]:
    """created_at (timestamp, local time) -> date."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone().date() if value.tzinfo else value.date()
    return value


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def fragility_level(index: float) -> str:
    """OK / NEAR / OVER (breakage_count ÷ breakage_threshold, 1.0 = limit reached, BR-05)."""
    if index >= 1:
        return "OVER"
    return "NEAR" if index >= NEAR_LIMIT else "OK"


class ReportService:
    def __init__(self, db: Any):
        self.db = db

    # ------------------------------------------------------------------ read
    def load(self) -> dict:
        """Everything the page needs, read once. Changing the period does not read again."""
        assets = self.db.get_assets()
        chemicals = [a for a in assets if a["category"] == "CHEMICAL"]
        # glassware that never broke has no BROKEN events: no need to read its history
        glass = [a for a in assets if a["category"] == "GLASSWARE"]
        watched = chemicals + [a for a in glass if _num(a.get("breakage_count")) > 0]
        return {"assets": assets, "chemicals": chemicals, "glassware": glass,
                "events": self._histories([a["asset_id"] for a in watched]),
                "sessions": self.db.get_session_history(),
                "feedback": self.db.get_feedback()}

    def _histories(self, asset_ids: list[int]) -> dict[int, list[dict]]:
        """get_asset_history for many assets. The cloud database answers each call in
        ~0.1 s, so they are read in parallel, each worker with its own connection."""
        dsn = getattr(self.db, "dsn", None)
        if not dsn or len(asset_ids) < 4:
            return {i: self.db.get_asset_history(i, HISTORY_LIMIT) for i in asset_ids}
        from database import Database
        groups = [asset_ids[k::PARALLEL_READS] for k in range(PARALLEL_READS)]

        def read(group: list[int]) -> dict[int, list[dict]]:
            db = Database(dsn)
            try:
                return {i: db.get_asset_history(i, HISTORY_LIMIT) for i in group}
            finally:
                db.close()

        out: dict[int, list[dict]] = {}
        with ThreadPoolExecutor(max_workers=PARALLEL_READS) as pool:
            for part in pool.map(read, [g for g in groups if g]):
                out.update(part)
        return out

    # ------------------------------------------------------------------ build
    def build(self, raw: dict, period: str, today: Optional[date] = None) -> dict:
        """The report for one period: summary numbers, chemical rows, glassware rows."""
        today = today or date.today()
        start = period_start(period, today)

        def inside(row: dict, field: str = "created_at") -> bool:
            d = _day(row.get(field))
            return d is not None and d <= today and (start is None or d >= start)

        def total(asset_id: int, kind: str) -> tuple[float, int, Optional[date]]:
            rows = [e for e in raw["events"].get(asset_id, []) if e["event_type"] == kind]
            first = min((_day(e["created_at"]) for e in rows), default=None)
            rows = [e for e in rows if inside(e)]
            return sum(_num(e["quantity"]) for e in rows), len(rows), first

        # days the rate is counted over: from the start of the period (or the first record) to today
        all_events = [_day(e["created_at"]) for ev in raw["events"].values() for e in ev]
        first_day = start or min((d for d in all_events if d), default=today)
        days = max((today - first_day).days + 1, 1)

        chemicals = []
        for a in raw["chemicals"]:
            used, times, _ = total(a["asset_id"], "CONSUMED")
            stock = _num(a["current_stock"])
            per_day = used / days
            # days until the stock falls to the critical threshold (when to order), at this rate
            above = max(stock - _num(a["critical_threshold"]), 0)
            days_left = int(above / per_day) if per_day > 0 else None
            chemicals.append({
                "asset_id": a["asset_id"], "name": a["name"], "unit": a["unit"], "used": used,
                "times": times, "stock": stock, "threshold": _num(a["critical_threshold"]),
                "low_stock": bool(a.get("is_low_stock")), "days_left": days_left,
                "order_soon": bool(a.get("is_low_stock")) or (days_left is not None and days_left < ORDER_SOON_DAYS),
            })
        chemicals.sort(key=lambda c: (-c["used"], c["name"]))

        glassware = []
        for a in raw["glassware"]:
            broken, times, _ = total(a["asset_id"], "BROKEN")
            limit = _num(a["breakage_threshold"]) or 1
            index = round(_num(a["breakage_count"]) / limit, 2)
            glassware.append({
                "asset_id": a["asset_id"], "name": a["name"], "broken": int(broken), "times": times,
                "broken_total": int(_num(a["breakage_count"])), "limit": int(limit),
                "fragility": index, "level": fragility_level(index),
            })
        glassware.sort(key=lambda g: (-g["fragility"], -g["broken"], g["name"]))

        sessions = [s for s in raw["sessions"] if inside(s, "session_date")
                    and s.get("status") not in ("CANCELLED", "REJECTED")]
        feedback = [f for f in raw["feedback"] if inside(f)]
        experiments: dict[str, int] = {}
        for s in sessions:
            experiments[s["experiment"]] = experiments.get(s["experiment"], 0) + 1
        top = max(experiments.items(), key=lambda kv: (kv[1], kv[0]), default=None)

        return {
            "period": period, "label": period_label(period, today), "days": days,
            "chemicals": chemicals, "glassware": glassware,
            "summary": {
                "sessions": len(sessions),
                "students": sum(int(s.get("completed_students") or 0) for s in sessions),
                "top_experiment": top,
                "ml_used": sum(c["used"] for c in chemicals),
                "chemicals_used": sum(1 for c in chemicals if c["used"] > 0),
                "order_soon": sum(1 for c in chemicals if c["order_soon"]),
                "broken": sum(g["broken"] for g in glassware),
                "over_limit": sum(1 for g in glassware if g["level"] == "OVER"),
                "feedback": len(feedback),
                "faults": sum(1 for f in feedback if f["type"] == "FAULT_DAMAGE"),
                "open": sum(1 for f in feedback if f["status"] != "RESOLVED"),
            },
        }

    # ------------------------------------------------------------------ export
    @staticmethod
    def to_csv(report: dict, path: str) -> None:
        """For the purchasing office. ';' and UTF-8 with BOM, so Excel (Turkish too) opens it
        in columns and shows ş / ı / ö correctly."""
        s = report["summary"]
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["Smart Lab report", report["period"], report["label"]])
            w.writerow([])
            w.writerow(["Summary"])
            w.writerow(["Lab sessions", s["sessions"]])
            w.writerow(["Students checked out", s["students"]])
            w.writerow(["Chemicals used (ml)", f"{s['ml_used']:g}"])
            w.writerow(["Glassware broken (pieces)", s["broken"]])
            w.writerow(["Petitions and fault reports", s["feedback"]])
            w.writerow([])
            w.writerow(["Chemical consumption"])
            w.writerow(["Chemical", "Used (ml)", "Times used", "Stock left (ml)", "Critical threshold (ml)",
                        "Days until threshold at this rate", "Order soon"])
            for c in report["chemicals"]:
                w.writerow([c["name"], f"{c['used']:g}", c["times"], f"{c['stock']:g}", f"{c['threshold']:g}",
                            "" if c["days_left"] is None else c["days_left"], "yes" if c["order_soon"] else ""])
            w.writerow([])
            w.writerow(["Breakage frequency (glassware)"])
            w.writerow(["Glassware", "Broken in period", "Broken in total", "Breakage limit",
                        "Fragility index", "Level"])
            for g in report["glassware"]:
                w.writerow([g["name"], g["broken"], g["broken_total"], g["limit"], f"{g['fragility']:.2f}",
                            g["level"]])
