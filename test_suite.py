"""
test_suite.py - Smart Lab pytest scenarios (coordinated by Member 3)
====================================================================
Run from the project folder:

    python -m pytest -v test_suite.py                 # unit tests (no database needed)

Integration tests (the full QR Check-In / Check-Out flow on a REAL database):

    PowerShell:  $env:TEST_DATABASE_URL="postgresql://...TEST branch..."
                 python -m pytest -v test_suite.py

WARNING: the integration tests call init_schema(): it DROPS all tables and rebuilds them
from schema.sql. TEST_DATABASE_URL must be a separate test branch / database, NEVER the
shared DATABASE_URL in .env!

Members: add the tests of your own module below (e.g. Member 2: login, Member 1: inventory).
"""
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from lab_rules import (check_checkin_window, check_checkout_window, check_safety_confirmed,
                       parse_quantity, parse_serial, validate_used_quantity)
from models_patterns import (BreakageRecordWriter, BreakageSubject, ChemicalStrategy, CheckInService,
                             CheckOutService, DeviceStrategy, GlasswareStrategy, LabAdminInbox,
                             QRCodeGenerator, StockObserver, StockSubject, ValidationError,
                             get_broken_items)

# ------------------------------------------------------------ helpers
CHEM = {"asset_id": 17, "name": "Hydrochloric Acid 0.1 M", "category": "CHEMICAL",
        "unit": "ML", "requested_qty": Decimal("50"), "current_stock": Decimal("320")}
GLASS = {"asset_id": 13, "name": "Erlenmeyer Flask 250 ml", "category": "GLASSWARE",
         "unit": "PIECE", "requested_qty": Decimal("3"), "current_stock": Decimal("40")}
BENCH = {"asset_id": 2, "name": "Lab Bench 2", "category": "DEVICE",
         "unit": "PIECE", "requested_qty": Decimal("1"), "current_stock": Decimal("1")}
START = datetime(2026, 11, 27, 14, 0)          # Friday 14:00, session 14:00-16:00 (naive = local)
END = START + timedelta(hours=2)


class FakeObserver(StockObserver):
    def __init__(self):
        self.received = []

    def update(self, asset, message):
        self.received.append(message)


# ================================================= UNIT TESTS (no DB)
# ---- 8. QR
def test_qr_generates_image(tmp_path):                                  # T01
    path = QRCodeGenerator().save("bnc-02 ", tmp_path)
    assert path.exists() and path.name == "BNC-02.png"


def test_qr_rejects_empty_serial():                                     # T02 negative
    with pytest.raises(ValidationError):
        QRCodeGenerator().make_image("   ")


def test_serial_input_is_checked():
    assert parse_serial(" bnc-02 ") == "BNC-02"
    with pytest.raises(ValidationError, match="letters, digits"):
        parse_serial("BNC 02!")
    with pytest.raises(ValidationError, match="scan the QR"):
        parse_serial("")


# ---- 9. Check-In rules
@pytest.mark.parametrize("now", [START - timedelta(minutes=15), START, END])
def test_checkin_window_open_from_15_min_before_until_end(now):         # boundary
    check_checkin_window(START, END, now)


@pytest.mark.parametrize("now, message", [
    (START - timedelta(minutes=16), "opens 15 minutes before your session (Fri 14:00)"),
    (START - timedelta(days=1), "not today"),
    (END + timedelta(minutes=1), "ended at 16:00"),
])
def test_checkin_window_closed_messages(now, message):
    with pytest.raises(ValidationError, match=message.replace("(", r"\(").replace(")", r"\)")):
        check_checkin_window(START, END, now)


def test_checkin_window_with_database_times():                          # DB: TIMESTAMPTZ in UTC
    start = datetime(2026, 11, 26, 11, 0, tzinfo=timezone.utc)
    check_checkin_window(start, start + timedelta(hours=2), start + timedelta(minutes=5))
    with pytest.raises(ValidationError, match="not today"):
        check_checkin_window(start, start + timedelta(hours=2), start - timedelta(days=1))


def test_student_must_confirm_safety_rules():
    with pytest.raises(ValidationError, match="safety"):
        check_safety_confirmed({"role": "UNDERGRAD"}, False)
    check_safety_confirmed({"role": "UNDERGRAD"}, True)
    check_safety_confirmed({"role": "INSTRUCTOR"}, False)               # no checkbox for staff


# ---- 10. Check-Out rules + Strategy
def test_checkout_opens_30_min_before_the_end():                        # no fake breakage
    with pytest.raises(ValidationError, match="15:30"):
        check_checkout_window(START, END, START + timedelta(minutes=5))
    check_checkout_window(START, END, END - timedelta(minutes=30))
    check_checkout_window(START, END, END + timedelta(hours=1))         # late is fine


def test_checkout_unit_deduction():                                     # T03 BR-04
    assert ChemicalStrategy().apply(CHEM, 50, 0)["stock_delta"] == Decimal("-50")
    glass = GlasswareStrategy().apply(GLASS, 3, 1)
    assert (glass["stock_delta"], glass["breakage_delta"]) == (Decimal("-1"), 1)
    assert DeviceStrategy().apply(BENCH, 1, 0)["stock_delta"] == 0


@pytest.mark.parametrize("strategy, item, used, damaged", [
    (ChemicalStrategy(), CHEM, -5, 0),            # negative
    (ChemicalStrategy(), CHEM, 60, 0),            # more than requested
    (ChemicalStrategy(), CHEM, 10, 1),            # damaged chemical
    (GlasswareStrategy(), GLASS, 1, 2),           # damaged > used
    (GlasswareStrategy(), GLASS, Decimal("1.5"), 0),   # half a flask
    (DeviceStrategy(), BENCH, 1, 1),              # broken device -> fault report
])
def test_checkout_invalid_input_rejected(strategy, item, used, damaged):   # T04 negative
    with pytest.raises(ValidationError):
        strategy.apply(item, used, damaged)


def test_quantity_limits():
    with pytest.raises(ValidationError, match="500 ml"):
        validate_used_quantity(CHEM, Decimal("600"), Decimal("0"))
    with pytest.raises(ValidationError, match="number"):
        parse_quantity("ten", "HCl")
    assert parse_quantity("12,5", "HCl") == Decimal("12.5")


def test_breakage_and_critical_observer():                              # T05 boundary, BR-05
    obs, subject = FakeObserver(), StockSubject()
    subject.attach(obs)
    at_limit = {"asset_id": 14, "name": "Beaker 100 ml", "category": "GLASSWARE", "unit": "PIECE",
                "current_stock": Decimal("6"), "critical_threshold": Decimal("8"),
                "breakage_count": 8, "breakage_threshold": 8}
    fine = {**at_limit, "current_stock": Decimal("9"), "breakage_count": 7}
    assert subject.check_thresholds([fine]) == []
    msgs = subject.check_thresholds([at_limit])
    assert len(msgs) == 2 and obs.received == msgs
    subject.detach(obs)
    subject.check_thresholds([at_limit])
    assert len(obs.received) == 2


def test_breakage_subject_notifies_every_observer():
    class FakeDB:
        def __init__(self):
            self.rows = []

        def submit_feedback(self, user_id, type_, title, description, asset_id=None):
            self.rows.append((user_id, type_, asset_id, description))
            return {"report_id": len(self.rows)}

    db, inbox, subject = FakeDB(), LabAdminInbox(), BreakageSubject()
    subject.attach(BreakageRecordWriter(db))
    subject.attach(inbox)
    subject.notify({"asset_id": 13, "asset_name": "Erlenmeyer Flask 250 ml", "pieces": 2, "user_id": 1,
                    "full_name": "Ayse", "reservation_id": 2, "template": "Titration",
                    "breakage_count": 6, "breakage_threshold": 8})
    assert db.rows[0][:3] == (1, "FAULT_DAMAGE", 13)
    assert inbox.notifications[0]["report_id"] == 1                    # writer ran first


# ========================================= INTEGRATION (real test DB)
@pytest.fixture
def db():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set")
    from database import Database
    d = Database(url)            # NOT get_db(): that one uses the shared DATABASE_URL
    d.init_schema()              # schema.sql (tables + seed data)
    yield d
    d.close()


# schema.sql seed: 1 Ayse, 2 Can (UNDERGRAD), 3 Zeynep (GRAD), 4 Prof. Kaya
# #1 Kaya's session 26.11.2026 14:00-16:00 (+03), #2 Ayse (APPROVED, BNC-02),
# #3 Can (PENDING_APPROVAL, BNC-03), #4 Zeynep UV-Vis (APPROVED, no session)
AYSE = {"user_id": 1, "role": "UNDERGRAD"}
CAN = {"user_id": 2, "role": "UNDERGRAD"}
ZEYNEP = {"user_id": 3, "role": "GRAD"}
KAYA = {"user_id": 4, "role": "INSTRUCTOR"}
TR = timezone(timedelta(hours=3))
IN_CLASS = datetime(2026, 11, 26, 14, 5, tzinfo=TR)        # Check-In open
END_OF_CLASS = datetime(2026, 11, 26, 15, 40, tzinfo=TR)   # Check-Out open (from 15:30)
KIT = {12: (1, 0), 13: (3, 1), 17: (50, 0), 18: (60, 0), 19: (2, 0)}   # 1 Erlenmeyer broken


def services(db, subject=None, breakage=None):
    return (CheckInService(db, clock=lambda: IN_CLASS),
            CheckOutService(db, subject, breakage, clock=lambda: END_OF_CLASS))


def test_checkin_requires_approval(db):                                # T06 BR-02
    checkin, _ = services(db)
    checkin.open_session(1, KAYA, "BNC-01")
    with pytest.raises(ValidationError, match="APPROVED"):
        checkin.check_in(3, CAN, "BNC-03", safety_confirmed=True)        # join not accepted yet
    assert db.get_reservation(3)["status"] == "PENDING_APPROVAL"


def test_student_needs_open_session_and_own_bench(db):                 # T07 BR-02 + QR
    checkin, _ = services(db)
    assert checkin.student_state(2)[0] == "WAITING_SESSION"
    with pytest.raises(ValidationError, match="not opened"):
        checkin.check_in(2, AYSE, "BNC-02", safety_confirmed=True)       # instructor first
    with pytest.raises(ValidationError, match="instructor"):
        checkin.open_session(1, AYSE, "BNC-01")                          # a student cannot open it
    checkin.open_session(1, KAYA, "bnc-01 ")
    with pytest.raises(ValidationError, match="not part of your reservation"):
        checkin.check_in(2, AYSE, "BNC-05", safety_confirmed=True)       # wrong bench
    with pytest.raises(ValidationError, match="safety"):
        checkin.check_in(2, AYSE, "BNC-02", safety_confirmed=False)
    checkin.check_in(2, AYSE, "BNC-02", safety_confirmed=True)
    assert db.get_reservation(2)["status"] == "CHECKED_IN"
    assert checkin.student_state(2)[0] == "IN"


def test_checkin_seen_from_another_computer(db):                       # T08 two lab PCs
    from database import Database
    instructor_pc = Database(os.environ["TEST_DATABASE_URL"])            # own connection = other PC
    try:
        student_side = CheckInService(db, clock=lambda: IN_CLASS)
        teacher_side = CheckInService(instructor_pc, clock=lambda: IN_CLASS)
        teacher_side.open_session(1, KAYA, "BNC-01")
        assert student_side.student_state(2)[0] == "READY"               # student PC sees it open
        student_side.check_in(2, AYSE, "BNC-02", safety_confirmed=True)
        seen = {m["full_name"]: m["status"] for m in teacher_side.attendance(1, KAYA)}
        assert seen["Ayşe Yılmaz"] == "CHECKED_IN"                       # instructor PC sees her in
        teacher_side.approve_join_request(3, KAYA)                       # Can's join request
        assert student_side.student_state(3)[0] == "READY"
        student_side.check_in_by_qr(CAN, "BNC-03", safety_confirmed=True)   # scan without picking
        teacher_side.remove_from_session(3, KAYA)                        # e.g. not really in the lab
        assert db.get_reservation(3)["status"] == "CANCELLED"
        assert student_side.student_state(3)[0] == "CANCELLED"
        with pytest.raises(ValidationError, match="instructor"):
            student_side.remove_from_session(2, AYSE)                    # only the instructor
    finally:
        instructor_pc.close()


def test_checkin_time_window_on_real_db(db):                           # T09
    late = CheckInService(db, clock=lambda: IN_CLASS + timedelta(hours=3))
    with pytest.raises(ValidationError, match="ended"):
        late.check_in(4, ZEYNEP, "DEV-UVV-001")
    early = CheckInService(db, clock=lambda: IN_CLASS - timedelta(days=1))
    with pytest.raises(ValidationError, match="not today"):
        early.open_session(1, KAYA, "BNC-01")
    assert db.get_reservation(1)["status"] == "APPROVED"


def checked_in_ayse(db):
    checkin, _ = services(db)
    checkin.open_session(1, KAYA, "BNC-01")
    checkin.check_in(2, AYSE, "BNC-02", safety_confirmed=True)


def test_session_checkout_combined_and_broken_item_record(db):         # T10 BR-07 + BR-05
    obs, subject = FakeObserver(), StockSubject()
    subject.attach(obs)
    _, checkout = services(db, subject)
    checked_in_ayse(db)
    too_early = CheckOutService(db, clock=lambda: IN_CLASS)
    with pytest.raises(ValidationError, match="Check-Out opens"):
        too_early.submit_report(2, AYSE, KIT)                           # right after Check-In
    checkout.submit_report(2, AYSE, KIT)
    assert db.get_reservation(2)["status"] == "REPORTED"
    assert db.get_asset(17)["current_stock"] == 320                      # not deducted yet
    alerts = checkout.confirm_session(1, KAYA)
    assert db.get_asset(17)["current_stock"] == 270                      # US-04
    assert db.get_asset(13)["breakage_count"] == 5
    assert db.get_reservation(2)["status"] == "COMPLETED"
    assert any("Hydrochloric" in a for a in alerts) and obs.received
    broken = get_broken_items(db, status="OPEN")[0]                      # Lab Admin: Stock Alerts page
    assert broken["asset_id"] == 13 and "Ay" in broken["description"]
    assert len(get_broken_items(db, status="OPEN")) == 1
    history = db.get_asset_history(13)                                  # Inventory -> item history
    assert any(e["event_type"] == "BROKEN" for e in history)


def test_session_checkout_waits_for_every_report(db):                  # T11 BR-07
    _, checkout = services(db)
    checked_in_ayse(db)
    with pytest.raises(ValidationError, match="Ay"):
        checkout.confirm_session(1, KAYA)                               # Ayşe has not reported
    assert db.get_reservation(1)["status"] == "CHECKED_IN"


def test_graduate_direct_checkout(db):                                 # T12 GRAD: no session
    checkin, checkout = services(db)
    with pytest.raises(ValidationError):
        checkin.check_in(4, ZEYNEP, "BNC-02")                            # someone else's bench
    checkin.check_in(4, ZEYNEP, checkin.simulate_scan(4))                # UV-Vis serial no
    checkout.submit_report(4, ZEYNEP, {15: (5, 1)})                      # 1 volumetric flask broken
    flask = db.get_asset(15)
    assert (flask["current_stock"], flask["breakage_count"]) == (14, 2)
    assert db.get_reservation(4)["status"] == "COMPLETED"
    assert len(get_broken_items(db, status="OPEN")) == 1


def test_checkout_never_below_zero(db):                                # T13 BR-03 / NFR-04
    db.update_asset(17, current_stock=10)
    _, checkout = services(db)
    checked_in_ayse(db)
    with pytest.raises(ValidationError, match="BR-03"):
        checkout.submit_report(2, AYSE, KIT)
    assert db.get_asset(17)["current_stock"] == 10
    assert db.get_reservation(2)["status"] == "CHECKED_IN"


def test_faulty_item_at_checkin(db):                                   # T14 exception flow 4.6
    checkin, _ = services(db)
    checkin.report_fault(4, ZEYNEP, 9, "The lamp of the UV-Vis does not turn on.")
    assert db.get_asset(9)["status"] == "FAULTY"
    assert db.get_reservation(4)["status"] == "CANCELLED"
    assert any(b["asset_id"] == 9 for b in get_broken_items(db))
