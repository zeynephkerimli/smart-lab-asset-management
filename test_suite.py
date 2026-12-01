"""
test_suite.py - Smart Lab pytest scenarios (collected and run by Member 3)
==========================================================================
Run from the project folder (VS Code terminal):

    py -m pytest -v test_suite.py              # UNIT tests only (no database needed)

INTEGRATION and SYSTEM tests also run when a SEPARATE test database is given:

    PowerShell:  $env:TEST_DATABASE_URL="postgresql://...TEST branch..."
                 py -m pytest -v test_suite.py

WARNING: before every integration test the test database is rebuilt from schema.sql
(init_schema: all tables are DROPPED and created again with the seed data). So
TEST_DATABASE_URL must NEVER be the shared DATABASE_URL in .env. The fixture `db`
below checks this and stops the tests if both point to the same database.

Test levels (Report Section 7)
------------------------------
UNIT         one class / function alone, no database (fake data or a fake database object)
INTEGRATION  our service classes + database.py + the real PostgreSQL rules (triggers)
SYSTEM       one complete user workflow (scenario 4.5, Ayşe) through the service layer,
             the same calls the screens make, from sign-in to the stock alert and the report

Test case table (ID -> test function)
-------------------------------------
ID   Level        Rule              Test function
T01  unit         FR-07             test_qr_code_is_generated_for_a_serial
T02  unit         FR-07 negative    test_qr_and_serial_input_are_checked
T03  unit         BR-02 boundary    test_checkin_window_open_from_15_min_before_until_end
T04  unit         BR-02 negative    test_checkin_window_closed_messages
T05  unit         FR-08 boundary    test_checkout_opens_30_min_before_the_end
T06  unit         safety            test_students_must_confirm_safety_rules
T07  unit         BR-04 (Strategy)  test_checkout_unit_deduction
T08  unit         BR-04 negative    test_checkout_invalid_input_rejected
T09  unit         limits boundary   test_quantity_limits
T10  unit         BR-05 (Observer)  test_breakage_and_critical_observer
T11  unit         Observer          test_observers_attach_detach_and_breakage_subject
T12  unit         FR-10             test_feedback_form_is_checked
T13  unit         FR-10 rule        test_feedback_status_only_moves_forward
T14  unit         FR-10             test_feedback_service_roles_and_duplicates
T15  unit         Reports           test_report_periods_and_fragility_levels
T16  unit         Reports           test_report_numbers_and_csv_export
T17  integration  FR-01             test_login_wrong_password_rejected
T18  integration  BR-01 / FR-11     test_time_conflict_blocked
T19  integration  BR-03 / FR-04     test_insufficient_stock_blocked
T20  integration  BR-03             test_overlapping_stock_overbooking
T21  integration  BR-06 / FR-06     test_undergrad_needs_session_and_approval
T22  integration  BR-02             test_checkin_requires_approval
T23  integration  BR-02 / FR-07     test_student_checkin_only_after_instructor_opens_session
T24  integration  BR-07 + BR-05     test_session_checkout_combined
T25  integration  BR-03 / NFR-04    test_checkout_never_below_zero
T26  integration  FR-08 (GRAD)      test_graduate_direct_checkout
T27  integration  exception 4.6     test_fault_at_checkin_cancels_and_marks_faulty
T28  integration  FR-10             test_feedback_full_flow_on_real_db
T29  system       scenario 4.5      test_system_scenario_ayse_titration
T30  unit         booking boundary  test_booking_whole_hours_rule
T31  integration  FR-05 / FR-11     test_booking_service_on_real_db
"""
import os
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse

import pytest

from feedback_service import MAX_TITLE, FeedbackService, check_status_change, validate_feedback
from lab_rules import (check_checkin_window, check_checkout_window, check_safety_confirmed,
                       parse_quantity, parse_serial, validate_used_quantity)
from models_patterns import (AlertLog, AppError, AuthService, BreakageSubject, ChemicalStrategy,
                             CheckInService, CheckOutService, DeviceStrategy, GlasswareStrategy,
                             LabAdminInbox, QRCodeGenerator, ReservationService, StockSubject,
                             ValidationError)
from report_service import ReportService, fragility_level, period_start, semester_start

# ------------------------------------------------------------------ shared test data
CHEM = {"asset_id": 17, "name": "Hydrochloric Acid 0.1 M", "category": "CHEMICAL", "unit": "ML",
        "requested_qty": Decimal("50"), "current_stock": Decimal("320")}
GLASS = {"asset_id": 13, "name": "Erlenmeyer Flask 250 ml", "category": "GLASSWARE", "unit": "PIECE",
         "requested_qty": Decimal("3"), "current_stock": Decimal("40")}
BENCH = {"asset_id": 2, "name": "Lab Bench 2", "category": "DEVICE", "unit": "PIECE",
         "requested_qty": Decimal("1"), "current_stock": Decimal("1")}
START = datetime(2026, 11, 27, 14, 0)          # a Friday session 14:00-16:00 (naive = local time)
END = START + timedelta(hours=2)

# Seed data of schema.sql (Report 4.5): users and the Thursday titration session #1
TR = timezone(timedelta(hours=3))              # the seed times are written with +03 (Istanbul)
SESSION_START = datetime(2026, 11, 26, 14, 0, tzinfo=TR)
SESSION_END = datetime(2026, 11, 26, 16, 0, tzinfo=TR)
AYSE = {"user_id": 1, "role": "UNDERGRAD"}     # res #2, APPROVED, Lab Bench 2 (BNC-02)
CAN = {"user_id": 2, "role": "UNDERGRAD"}      # res #3, still PENDING_APPROVAL, Lab Bench 3
ZEYNEP = {"user_id": 3, "role": "GRAD"}
KAYA = {"user_id": 4, "role": "INSTRUCTOR"}    # owner of session #1
SAHIN = {"user_id": 5, "role": "INSTRUCTOR"}
ADMIN = {"user_id": 6, "role": "LAB_ADMIN"}
DENIZ = {"user_id": 7, "role": "UNDERGRAD"}    # class year 2
DESC = "The tap of the burette at bench 3 leaks."


def at(hour: int, minute: int = 0):
    """Clock for the services: 'now' is 26.11.2026 hour:minute (+03), inside the seed session."""
    return lambda: datetime(2026, 11, 26, hour, minute, tzinfo=TR)


# =====================================================================
# UNIT TESTS (no database)
# =====================================================================
# ---- QR code (FR-07) ------------------------------------------------- models_patterns.QRCodeGenerator
def test_qr_code_is_generated_for_a_serial(tmp_path):                                   # T01 normal
    """QRCodeGenerator.save writes a PNG named after the serial (spaces removed, upper case)."""
    path = QRCodeGenerator().save("bnc-02 ", tmp_path)
    assert path.exists() and path.name == "BNC-02.png"
    image, modules = QRCodeGenerator().make("BNC-02")
    assert image.size[0] > 0 and modules >= 21                     # 21 x 21 = smallest QR code


def test_qr_and_serial_input_are_checked():                                             # T02 negative
    """An empty serial cannot become a QR code; a typed serial is cleaned or rejected."""
    with pytest.raises(ValidationError):
        QRCodeGenerator().make_image("   ")
    assert parse_serial(" bnc-02 ") == "BNC-02"
    with pytest.raises(ValidationError, match="letters, digits"):
        parse_serial("BNC 02!")
    with pytest.raises(ValidationError, match="scan the QR"):
        parse_serial("")


# ---- Check-In / Check-Out time windows (lab_rules.py) -------------------------------------------
@pytest.mark.parametrize("now", [START - timedelta(minutes=15), START, END])
def test_checkin_window_open_from_15_min_before_until_end(now):                         # T03 boundary
    """Check-In is open exactly from 13:45 (15 min before) until 16:00 (the end)."""
    check_checkin_window(START, END, now)                          # no error = open


@pytest.mark.parametrize("now, message", [
    (START - timedelta(minutes=16), "opens 15 minutes before your session (Fri 14:00)"),
    (START - timedelta(days=1), "not today"),
    (END + timedelta(minutes=1), "ended at 16:00"),
])
def test_checkin_window_closed_messages(now, message):                                 # T04 negative
    """One minute outside the window -> refused with a clear message."""
    with pytest.raises(ValidationError, match=re.escape(message)):
        check_checkin_window(START, END, now)


def test_checkout_opens_30_min_before_the_end():                                       # T05 boundary
    """No fake breakage report right after Check-In: Check-Out opens at 15:30, not earlier."""
    with pytest.raises(ValidationError, match="opens 30 minutes before the end"):
        check_checkout_window(START, END, END - timedelta(minutes=31))
    check_checkout_window(START, END, END - timedelta(minutes=30))
    check_checkout_window(START, END, END + timedelta(hours=1))   # late Check-Out is allowed


def test_students_must_confirm_safety_rules():                                         # T06
    """Students tick the safety box (coat, goggles, gloves) before Check-In; staff do not have to."""
    with pytest.raises(ValidationError, match="safety rules"):
        check_safety_confirmed({"role": "UNDERGRAD"}, False)
    check_safety_confirmed({"role": "UNDERGRAD"}, True)
    check_safety_confirmed({"role": "INSTRUCTOR"}, False)


# ---- Strategy: Check-Out deduction per category (BR-04) ----------- models_patterns section 4
def test_checkout_unit_deduction():                                                    # T07 BR-04
    """Chemical: the used ml is deducted. Glassware: only the broken pieces are deducted and
    the breakage counter goes up. Device / bench: nothing is deducted."""
    assert ChemicalStrategy().apply(CHEM, "50", 0) == \
        {"asset_id": 17, "stock_delta": Decimal("-50"), "breakage_delta": 0}
    assert GlasswareStrategy().apply(GLASS, 3, 1) == \
        {"asset_id": 13, "stock_delta": Decimal("-1"), "breakage_delta": 1}
    assert DeviceStrategy().apply(BENCH, 1, 0) == \
        {"asset_id": 2, "stock_delta": Decimal("0"), "breakage_delta": 0}
    assert CheckOutService.select_strategy("CHEMICAL").__class__ is ChemicalStrategy


@pytest.mark.parametrize("strategy, item, used, damaged, message", [
    (ChemicalStrategy(), CHEM, -5, 0, "negative"),
    (ChemicalStrategy(), CHEM, 60, 0, "cannot exceed the requested"),     # requested only 50 ml
    (ChemicalStrategy(), CHEM, 10, 1, "damaged pieces cannot be entered"),
    (GlasswareStrategy(), GLASS, Decimal("1.5"), 0, "whole number"),
    (GlasswareStrategy(), GLASS, 1, 2, "cannot exceed used"),
    (DeviceStrategy(), BENCH, 1, 1, "fault report"),
])
def test_checkout_invalid_input_rejected(strategy, item, used, damaged, message):       # T08 negative
    with pytest.raises(ValidationError, match=message):
        strategy.apply(item, used, damaged)


def test_quantity_limits():                                                            # T09 boundary
    """'12,5' is read as 12.5; 500 ml is the safety limit (500 ok, 500.5 refused)."""
    assert parse_quantity("12,5", "HCl") == Decimal("12.5")
    with pytest.raises(ValidationError, match="must be a number"):
        parse_quantity("abc", "HCl")
    chem = {**CHEM, "requested_qty": Decimal("600")}
    validate_used_quantity(chem, Decimal("500"), Decimal("0"))
    with pytest.raises(ValidationError, match="safety limit"):
        validate_used_quantity(chem, Decimal("500.5"), Decimal("0"))


# ---- Observer: stock and breakage alerts (BR-05) ---------------------------------------------
def test_breakage_and_critical_observer():                                             # T10 BR-05
    """US-04: HCl falls to 270 ml (threshold 300) -> 'Order / Restock Required'.
    Stock equal to the threshold also alerts; 301 ml does not (boundary).
    Breakage count reaching its limit -> 'Breakage alert'."""
    subject, log = StockSubject(), AlertLog()
    subject.attach(log)
    hcl = {"asset_id": 17, "name": "Hydrochloric Acid 0.1 M", "category": "CHEMICAL", "unit": "ML",
           "current_stock": Decimal("270"), "critical_threshold": Decimal("300"),
           "breakage_count": 0, "breakage_threshold": 5}
    beaker = {"asset_id": 14, "name": "Beaker 100 ml", "category": "GLASSWARE", "unit": "PIECE",
              "current_stock": Decimal("20"), "critical_threshold": Decimal("8"),
              "breakage_count": 8, "breakage_threshold": 8}
    messages = subject.check_thresholds([hcl, beaker])
    assert messages == ["Order / Restock Required: Hydrochloric Acid 0.1 M (stock 270 ml)",
                        "Breakage alert: Beaker 100 ml (8 broken / limit 8)"]
    assert log.messages == messages                                  # the observer got both
    assert subject.check_thresholds([{**hcl, "current_stock": Decimal("300")}])      # equal -> alert
    assert subject.check_thresholds([{**hcl, "current_stock": Decimal("301")}]) == []


def test_observers_attach_detach_and_breakage_subject():                               # T11
    """Every attached observer is notified, a detached one is not, nobody is added twice."""
    subject, a, b = StockSubject(), AlertLog(), AlertLog()
    subject.attach(a), subject.attach(a), subject.attach(b)
    subject.detach(b)
    subject.notify_observers({}, "test")
    assert a.messages == ["test"] and b.messages == []

    breakage, inbox1, inbox2 = BreakageSubject(), LabAdminInbox(), LabAdminInbox()
    breakage.attach(inbox1), breakage.attach(inbox2)
    breakage.notify({"asset_name": "Beaker 100 ml", "pieces": 1})
    assert inbox1.notifications == inbox2.notifications == [{"asset_name": "Beaker 100 ml", "pieces": 1}]


# ---- Feedback & Petitions (FR-10) --------------------------------------------- feedback_service.py
class FakeFeedbackDB:
    """Only the 3 database.py functions FeedbackService uses (same names and return shape)."""

    def __init__(self):
        self.rows: list[dict] = []

    def submit_feedback(self, user_id, type_, title, description, asset_id=None):
        row = {"report_id": len(self.rows) + 1, "user_id": user_id, "asset_id": asset_id, "type": type_,
               "title": title, "description": description, "status": "OPEN",
               "created_at": datetime.now(timezone.utc)}
        self.rows.append(row)
        return dict(row)

    def get_feedback(self, status=None, user_id=None):
        return [dict(r) for r in reversed(self.rows)
                if (status is None or r["status"] == status) and (user_id is None or r["user_id"] == user_id)]

    def update_feedback_status(self, report_id, status):
        row = next(r for r in self.rows if r["report_id"] == report_id)
        row["status"] = status
        return dict(row)


@pytest.mark.parametrize("type_, title, description, asset_id, message", [
    ("", "Burette leaks", DESC, 7, "Choose what"),
    ("FAULT_DAMAGE", "Leak", DESC, 7, "too short"),                         # 4 < 5 characters
    ("FAULT_DAMAGE", "x" * (MAX_TITLE + 1), DESC, 7, "too long"),           # 151 > 150
    ("FAULT_DAMAGE", "Burette leaks", "leaks", 7, "too short"),
    ("FAULT_DAMAGE", "Burette leaks", DESC, None, "choose the broken item"),   # chk_fault_needs_asset
])
def test_feedback_form_is_checked(type_, title, description, asset_id, message):        # T12 negative
    with pytest.raises(ValidationError, match=message):
        validate_feedback(type_, title, description, asset_id)
    # boundary: exactly 5 and exactly 150 characters are accepted, extra spaces are removed
    assert validate_feedback("PETITION", "x" * MAX_TITLE, DESC)[0] == "x" * MAX_TITLE
    assert validate_feedback("PETITION", "  Extra   lab hours ", DESC)[0] == "Extra lab hours"


def test_feedback_status_only_moves_forward():                                          # T13 rule
    """OPEN -> IN_REVIEW -> RESOLVED; never backwards, nothing after RESOLVED."""
    check_status_change("OPEN", "IN_REVIEW")
    check_status_change("IN_REVIEW", "RESOLVED")
    for current, new, message in [("IN_REVIEW", "OPEN", "only move forward"),
                                  ("RESOLVED", "IN_REVIEW", "already resolved"),
                                  ("OPEN", "DELETED", "Unknown status")]:
        with pytest.raises(ValidationError, match=message):
            check_status_change(current, new)


def test_feedback_service_roles_and_duplicates():                                       # T14
    """Students / instructors send, only the Lab Admin changes the status, the same open record
    cannot be sent twice (double click) and the status is read again before a change."""
    db = FakeFeedbackDB()
    svc = FeedbackService(db)
    row = svc.submit(AYSE, "FAULT_DAMAGE", "Burette leaks", DESC, 12)
    with pytest.raises(ValidationError, match="already sent"):
        svc.submit(AYSE, "FAULT_DAMAGE", "  burette LEAKS ", DESC, 12)
    with pytest.raises(ValidationError, match="Only students and instructors"):
        svc.submit(ADMIN, "PETITION", "Something", DESC)
    with pytest.raises(ValidationError, match="Only the Lab Admin"):
        svc.change_status(KAYA, row["report_id"], "RESOLVED")
    db.update_feedback_status(row["report_id"], "RESOLVED")             # another Lab Admin PC
    with pytest.raises(ValidationError, match="already resolved"):
        svc.change_status(ADMIN, row["report_id"], "IN_REVIEW")


# ---- Reports (Lab Admin) ----------------------------------------------------- report_service.py
def test_report_periods_and_fragility_levels():                                        # T15 boundary
    """Fall starts on 1 September, Spring on 1 February. Fragility 0.75 = Near limit, 1.00 = Over."""
    assert semester_start(date(2026, 9, 1)) == ("Fall 2026", date(2026, 9, 1))
    assert semester_start(date(2027, 1, 31)) == ("Fall 2026", date(2026, 9, 1))
    assert semester_start(date(2027, 2, 1)) == ("Spring 2027", date(2027, 2, 1))
    assert period_start("Last 30 days", date(2026, 11, 30)) == date(2026, 11, 1)
    assert period_start("All time", date(2026, 11, 30)) is None
    assert [fragility_level(x) for x in (0.74, 0.75, 0.99, 1.0)] == ["OK", "NEAR", "NEAR", "OVER"]


def test_report_numbers_and_csv_export(tmp_path):                                      # T16
    """Only events inside the period are counted; 'days until threshold' uses the rate of the
    period; the CSV file has all chemicals and glassware."""
    def ev(kind, qty, day):
        return {"event_type": kind, "quantity": Decimal(qty), "created_at": datetime(2026, 11, day, 12)}
    raw = {
        "chemicals": [{"asset_id": 17, "name": "Hydrochloric Acid 0.1 M", "unit": "ML",
                       "current_stock": Decimal("320"), "critical_threshold": Decimal("300"),
                       "is_low_stock": False}],
        "glassware": [{"asset_id": 14, "name": "Beaker 100 ml", "breakage_count": 8, "breakage_threshold": 8}],
        "events": {17: [ev("CONSUMED", "100", 20), ev("CONSUMED", "50", 25), ev("CONSUMED", "999", 1)],
                   14: [ev("BROKEN", "2", 21)]},
        "sessions": [], "feedback": [],
    }
    r = ReportService(None).build(raw, "Last 30 days", date(2026, 11, 30))     # 01.11 -> 30.11
    hcl = r["chemicals"][0]
    assert hcl["used"] == 1149                    # 100 + 50 + 999 (1 November is inside)
    r = ReportService(None).build(raw, "Last 30 days", date(2026, 12, 5))      # 06.11 -> 05.12
    hcl, beaker = r["chemicals"][0], r["glassware"][0]
    assert hcl["used"] == 150 and hcl["times"] == 2                 # 1 November is outside now
    assert hcl["days_left"] == 4 and hcl["order_soon"]               # 20 ml above / 5 ml a day
    assert beaker["broken"] == 2 and beaker["level"] == "OVER" and r["summary"]["over_limit"] == 1
    path = tmp_path / "report.csv"
    ReportService.to_csv(r, str(path))
    text = path.read_text(encoding="utf-8-sig")
    assert "Hydrochloric Acid 0.1 M;150;2;320;300;4;yes" in text and "Beaker 100 ml;2;8;8;1.00;OVER" in text


# ---- Booking: whole hours (Bookings / Lab Sessions forms) ------------------- models_patterns 3b
def test_booking_whole_hours_rule():                                                   # T30 boundary
    """Devices and lab benches are booked by the hour: 14:00-16:00 is accepted, 14:30 or 15:59 is
    refused. The booking form checks this BEFORE it asks the database anything."""
    ReservationService.check_whole_hours(datetime(2027, 1, 12, 14, 0), datetime(2027, 1, 12, 16, 0))
    for start, end in [((14, 30), (16, 0)), ((14, 0), (15, 59))]:
        with pytest.raises(AppError, match="booked by the hour"):
            ReservationService.check_whole_hours(datetime(2027, 1, 12, *start), datetime(2027, 1, 12, *end))
    svc = ReservationService(AuthService(db=object()))          # a database that cannot answer
    with pytest.raises(AppError, match="booked by the hour"):
        svc.create_booking(ZEYNEP, "RESEARCH", 4, datetime(2027, 1, 12, 14, 30, tzinfo=TR),
                           datetime(2027, 1, 12, 16, 30, tzinfo=TR), 5, [])
    with pytest.raises(AppError, match="in the past"):
        svc.create_booking(ZEYNEP, "RESEARCH", 4, datetime(2020, 1, 1, 10, tzinfo=TR),
                           datetime(2020, 1, 1, 12, tzinfo=TR), 5, [])


# =====================================================================
# INTEGRATION + SYSTEM TESTS (real PostgreSQL test database)
# =====================================================================
def _endpoint(url: str) -> tuple[str, str]:
    """(server, database) of a connection URL. Neon gives every branch two addresses for the SAME
    database: ep-xxx.region... and ep-xxx-pooler.region...; both must count as the same server."""
    p = urlparse(url)
    host = (p.hostname or "").lower()
    first, _, rest = host.partition(".")
    first = first.removesuffix("-pooler")
    return f"{first}.{rest}" if rest else first, p.path.strip("/") or "postgres"


def _same_database(a: str, b: str) -> bool:
    return _endpoint(a) == _endpoint(b)


@pytest.fixture
def db():
    """A fresh test database for every test (schema.sql + seed data of Report 4.5)."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set (integration tests need a separate test database)")
    try:
        from dotenv import dotenv_values
        shared = os.environ.get("DATABASE_URL") or dotenv_values(Path(__file__).with_name(".env")).get(
            "DATABASE_URL")
    except ImportError:
        shared = os.environ.get("DATABASE_URL")
    if shared and _same_database(url, shared):
        pytest.exit("STOP: TEST_DATABASE_URL is the shared DATABASE_URL. The tests would delete "
                    "everyone's data. Use a separate test branch.", returncode=2)
    from database import Database
    d = Database(url)            # NOT get_db(): that one uses the shared DATABASE_URL
    d.init_schema()
    yield d
    d.close()


def booking(db, user, purpose, day, start_h, end_h, items, template_id=4, session_id=None):
    """create_reservation with the times of one day (+03)."""
    start = datetime(2026, 12, day, start_h, tzinfo=TR)
    end = datetime(2026, 12, day, end_h, tzinfo=TR)
    return db.create_reservation(user["user_id"], template_id, purpose, start, end, items, session_id=session_id)


def test_login_wrong_password_rejected(db):                                            # T17 FR-01
    auth = AuthService(db)
    assert auth.sign_in("UNDERGRAD", "220101001", "1234")["full_name"] == "Ayşe Yılmaz"
    with pytest.raises(AppError, match="not correct"):
        auth.sign_in("UNDERGRAD", "220101001", "wrong-password")
    with pytest.raises(AppError, match="student number, not their e-mail"):
        auth.sign_in("UNDERGRAD", "ayse.yilmaz@example.edu", "1234")


def test_time_conflict_blocked(db):                                                    # T18 BR-01
    """US-02: the UV-Vis is booked 14:00-16:00 -> a 15:00-17:00 request is rejected.
    FR-11: the same bench at an overlapping time is rejected, another bench is accepted."""
    from database import DatabaseError
    booking(db, ZEYNEP, "THESIS", 10, 14, 16, [(9, 1)])                          # UV-Vis
    with pytest.raises(DatabaseError, match="Time conflict"):
        booking(db, SAHIN, "RESEARCH", 10, 15, 17, [(9, 1)])
    booking(db, ZEYNEP, "RESEARCH", 11, 10, 12, [(5, 1)])                         # Lab Bench 5
    with pytest.raises(DatabaseError, match="Time conflict"):
        booking(db, SAHIN, "RESEARCH", 11, 11, 13, [(5, 1)])
    assert booking(db, SAHIN, "RESEARCH", 11, 11, 13, [(6, 1)])["status"] == "APPROVED"   # Lab Bench 6
    assert booking(db, SAHIN, "RESEARCH", 11, 12, 14, [(5, 1)])["status"] == "APPROVED"   # 12:00 = free again


def test_insufficient_stock_blocked(db):                                               # T19 BR-03
    """A 250 ml request is blocked when 100 ml is in stock; an asset in MAINTENANCE cannot be booked."""
    from database import DatabaseError
    db.update_asset(19, current_stock=100)                       # Phenolphthalein -> 100 ml
    with pytest.raises(DatabaseError, match="Insufficient stock"):
        booking(db, ZEYNEP, "RESEARCH", 12, 10, 12, [(19, 250)])
    with pytest.raises(DatabaseError, match="cannot be reserved"):
        booking(db, ZEYNEP, "RESEARCH", 12, 10, 12, [(11, 1)])   # Rotary Evaporator (MAINTENANCE)


def test_overlapping_stock_overbooking(db):                                            # T20 BR-03
    """80 of 100 ml is already reserved at that time -> a second overlapping 80 ml request is
    blocked; the same request at another time is accepted."""
    from database import DatabaseError
    db.update_asset(19, current_stock=100)
    booking(db, ZEYNEP, "RESEARCH", 12, 10, 12, [(19, 80)])
    with pytest.raises(DatabaseError, match="Insufficient stock"):
        booking(db, SAHIN, "RESEARCH", 12, 11, 13, [(19, 80)])
    assert booking(db, SAHIN, "RESEARCH", 12, 13, 15, [(19, 80)])["status"] == "APPROVED"


def test_undergrad_needs_session_and_approval(db):                                     # T21 BR-06
    """Undergraduate without a session -> refused; inside a session -> PENDING_APPROVAL until the
    session's instructor approves; Graduate -> APPROVED directly."""
    from database import DatabaseError
    with pytest.raises(DatabaseError, match="only reserve inside an instructor-led lab session"):
        booking(db, DENIZ, "RESEARCH", 12, 10, 12, [(4, 1)])
    s6 = db.get_reservation(6)                                   # Dr. Şahin, 2nd-year Chemistry
    res = db.create_reservation(DENIZ["user_id"], 11, "COURSE", s6["start_time"], s6["end_time"],
                                [(1, 1)], session_id=6)
    assert res["status"] == "PENDING_APPROVAL"
    with pytest.raises(DatabaseError, match="Only the session's instructor"):
        db.approve_reservation(res["reservation_id"], KAYA["user_id"])      # not her session
    assert db.approve_reservation(res["reservation_id"], SAHIN["user_id"])["status"] == "APPROVED"
    assert booking(db, ZEYNEP, "RESEARCH", 12, 10, 12, [(4, 1)])["status"] == "APPROVED"


def test_checkin_requires_approval(db):                                                # T22 BR-02
    """Can's request (#3) is still PENDING_APPROVAL -> he cannot check in, even in the time window."""
    checkin = CheckInService(db, clock=at(14, 5))
    checkin.open_session(1, KAYA, "BNC-01")
    with pytest.raises(ValidationError, match="only possible for an APPROVED reservation"):
        checkin.check_in(3, CAN, "BNC-03")
    assert checkin.student_state(3)[0] == "PENDING"
    assert db.get_reservation(3)["status"] == "PENDING_APPROVAL"


def test_student_checkin_only_after_instructor_opens_session(db):                      # T23 BR-02
    """Before the instructor opens the session Ayşe must wait; after it she checks in with HER bench
    QR (another bench's QR is refused). Outside the time window nobody can check in."""
    early = CheckInService(db, clock=at(13, 30))
    with pytest.raises(ValidationError, match="opens 15 minutes before"):
        early.open_session(1, KAYA, "BNC-01")
    checkin = CheckInService(db, clock=at(14, 5))
    with pytest.raises(ValidationError, match="has not opened the session yet"):
        checkin.check_in(2, AYSE, "BNC-02")
    assert checkin.student_state(2)[0] == "WAITING_SESSION"
    with pytest.raises(ValidationError, match="Only the session's instructor"):
        checkin.open_session(1, SAHIN, "BNC-01")
    assert checkin.open_session(1, KAYA, "BNC-01")["status"] == "CHECKED_IN"
    with pytest.raises(ValidationError, match="not part of your reservation"):
        checkin.check_in(2, AYSE, "BNC-03")                     # Can's bench
    with pytest.raises(ValidationError, match="safety rules"):
        checkin.check_in(2, AYSE, "BNC-02", safety_confirmed=False)
    assert checkin.check_in(2, AYSE, "bnc-02")["status"] == "CHECKED_IN"
    assert [m["status"] for m in checkin.attendance(1, KAYA) if m["reservation_id"] == 2] == ["CHECKED_IN"]


def test_session_checkout_combined(db):                                                # T24 BR-07 + BR-05
    """Ayşe's report only makes her REPORTED (stock unchanged). The instructor's ONE confirmation
    deducts the stock once, counts the broken flask, writes a FAULT_DAMAGE record for the Lab Admin
    and fires the restock alert (HCl 320 -> 270 ml < 300 ml)."""
    CheckInService(db, clock=at(14, 5)).open_session(1, KAYA, "BNC-01")
    CheckInService(db, clock=at(14, 5)).check_in(2, AYSE, "BNC-02")
    log = AlertLog()
    subject = StockSubject()
    subject.attach(log)
    checkout = CheckOutService(db, subject=subject, clock=at(15, 45))
    with pytest.raises(ValidationError, match="opens 30 minutes before the end"):
        CheckOutService(db, clock=at(14, 30)).submit_report(2, AYSE, {17: (50, 0)})
    report = {12: (1, 0), 13: (3, 1), 17: (50, 0), 18: (60, 0), 19: (2, 0)}
    assert checkout.submit_report(2, AYSE, report) == []
    assert db.get_reservation(2)["status"] == "REPORTED"
    assert db.get_asset(17)["current_stock"] == Decimal("320")          # not deducted yet
    with pytest.raises(ValidationError, match="Only the session's instructor"):
        checkout.confirm_session(1, SAHIN)

    alerts = checkout.confirm_session(1, KAYA)
    assert db.get_asset(17)["current_stock"] == Decimal("270")          # deducted once
    assert db.get_asset(13)["current_stock"] == 39 and db.get_asset(13)["breakage_count"] == 5
    assert "Order / Restock Required: Hydrochloric Acid 0.1 M (stock 270 ml)" in alerts
    assert log.messages == alerts
    assert db.get_reservation(1)["status"] == db.get_reservation(2)["status"] == "COMPLETED"
    broken = [f for f in db.get_feedback() if f["type"] == "FAULT_DAMAGE" and f["asset_id"] == 13]
    assert broken and "Erlenmeyer" in broken[0]["title"]


def test_checkout_never_below_zero(db):                                                # T25 BR-03 / NFR-04
    """If the stock was used up in the meantime, the report is refused and NOTHING is saved."""
    CheckInService(db, clock=at(14, 5)).open_session(1, KAYA, "BNC-01")
    CheckInService(db, clock=at(14, 5)).check_in(2, AYSE, "BNC-02")
    db.update_asset(17, current_stock=30)                       # only 30 ml HCl left
    checkout = CheckOutService(db, clock=at(15, 45))
    with pytest.raises(ValidationError, match="insufficient stock"):
        checkout.submit_report(2, AYSE, {12: (1, 0), 13: (3, 0), 17: (50, 0), 18: (60, 0), 19: (2, 0)})
    assert db.get_reservation(2)["status"] == "CHECKED_IN"
    assert db.get_asset(17)["current_stock"] == Decimal("30")


def test_graduate_direct_checkout(db):                                                 # T26 FR-08
    """A graduate's booking has no session: she checks in and out herself, the stock is updated at once.
    Devices are booked by whole hours (booking page): 14.12.2026 10:00-12:00."""
    res = booking(db, ZEYNEP, "RESEARCH", 14, 10, 12, [(8, 1), (20, 40), (14, 2)], template_id=2)
    rid = res["reservation_id"]
    assert res["status"] == "APPROVED"                                  # GRAD: no approval needed
    clock_in = lambda: datetime(2026, 12, 14, 10, 5, tzinfo=TR)         # noqa: E731
    clock_out = lambda: datetime(2026, 12, 14, 11, 40, tzinfo=TR)       # noqa: E731
    CheckInService(db, clock=clock_in).check_in(rid, ZEYNEP, "DEV-PHM-001")      # pH Meter
    before = db.get_asset(20)["current_stock"]
    CheckOutService(db, clock=clock_out).submit_report(rid, ZEYNEP, {20: (38, 0), 14: (2, 1)})
    assert db.get_reservation(rid)["status"] == "COMPLETED"
    assert db.get_asset(20)["current_stock"] == before - 38
    assert db.get_asset(14)["breakage_count"] == 8                      # Beaker: 7 + 1


def test_fault_at_checkin_cancels_and_marks_faulty(db):                               # T27 exception 4.6
    """The device is faulty at Check-In: one fault report -> asset FAULTY, reservation CANCELLED."""
    checkin = CheckInService(db, clock=at(14, 5))
    with pytest.raises(ValidationError, match="at least 10 characters"):
        checkin.report_fault(2, AYSE, 12, "broken")
    checkin.report_fault(2, AYSE, 12, "The burette tap is cracked and leaks.")
    assert db.get_asset(12)["status"] == "FAULTY"
    assert db.get_reservation(2)["status"] == "CANCELLED"
    assert any(f["type"] == "FAULT_DAMAGE" and f["asset_id"] == 12 for f in db.get_feedback(user_id=1))


def test_feedback_full_flow_on_real_db(db):                                            # T28 FR-10
    svc = FeedbackService(db)
    row = svc.submit(AYSE, "FAULT_DAMAGE", "Burette tap is leaking", DESC, 12)
    assert row["report_id"] in {r["report_id"] for r in svc.records("OPEN")}       # Lab Admin sees it
    svc.change_status(ADMIN, row["report_id"], "IN_REVIEW")
    svc.change_status(ADMIN, row["report_id"], "RESOLVED")
    assert svc.my_records(AYSE)[0]["status"] == "RESOLVED"                       # Ayşe sees it
    with pytest.raises(ValidationError):
        svc.change_status(ADMIN, row["report_id"], "OPEN")


def test_system_scenario_ayse_titration(db):                                           # T29 SYSTEM
    """Report scenario 4.5 from start to end, with the same service calls the screens use:
    sign-in -> instructor approves Can -> instructor opens the session -> both students scan their
    bench QR -> both report -> one combined Check-Out -> restock alert -> the Lab Admin's report."""
    auth = AuthService(db)
    ayse = auth.sign_in("UNDERGRAD", "220101001", "1234")
    can = auth.sign_in("UNDERGRAD", "220101002", "1234")
    kaya = auth.sign_in("INSTRUCTOR", "elif.kaya@example.edu", "1234")
    checkin = CheckInService(db, clock=at(14, 0))
    checkin.approve_join_request(3, kaya)                                # Can is accepted
    checkin.open_session(1, kaya, "BNC-01")
    checkin.check_in_by_qr(ayse, "BNC-02")
    checkin.check_in_by_qr(can, "BNC-03")
    assert {m["full_name"]: m["status"] for m in checkin.attendance(1, kaya)} == \
        {"Ayşe Yılmaz": "CHECKED_IN", "Can Arslan": "CHECKED_IN"}

    checkout = CheckOutService(db, clock=at(15, 50))
    checkout.submit_report(2, ayse, {12: (1, 0), 13: (3, 1), 17: (50, 0), 18: (50, 0), 19: (2, 0)})
    with pytest.raises(ValidationError, match="Students without a report: Can Arslan"):
        checkout.confirm_session(1, kaya)
    checkout.submit_report(3, can, {12: (1, 0), 13: (3, 0), 17: (20, 0), 18: (40, 0), 19: (1, 0)})
    alerts = checkout.confirm_session(1, kaya)

    assert db.get_asset(17)["current_stock"] == Decimal("250")          # 320 - 50 - 20
    assert any("Hydrochloric Acid" in a for a in alerts)                # Lab Admin is alerted
    assert {db.get_reservation(i)["status"] for i in (1, 2, 3)} == {"COMPLETED"}
    report = ReportService(db).build(ReportService(db).load(), "All time")
    hcl = next(c for c in report["chemicals"] if c["asset_id"] == 17)
    assert hcl["used"] == 70 and hcl["low_stock"]                       # shows up in Reports
    assert report["summary"]["broken"] >= 1


def test_booking_service_on_real_db(db):                                               # T31 FR-05 / FR-11
    """The graduate's Bookings form (ReservationService) on the real database: a booking at whole
    hours is APPROVED; the same UV-Vis one hour later overlaps and is refused with a clear message;
    the day plan shows the UV-Vis busy exactly 10:00-12:00 and free before and after."""
    svc = ReservationService(AuthService(db))
    day = datetime(2027, 1, 12, tzinfo=TR)
    t = lambda h: day.replace(hour=h)                                          # noqa: E731
    uvvis = [{"asset_id": 9, "name": "UV-Vis Spectrophotometer", "unit": "PIECE", "qty": "1"}]
    res = svc.create_booking(ZEYNEP, "Research", 4, t(10), t(12), 5, uvvis)     # Lab Bench 5 + UV-Vis
    assert res["status"] == "APPROVED"
    with pytest.raises(AppError, match="Not enough available at that time: UV-Vis"):
        svc.create_booking(ZEYNEP, "THESIS", 4, t(11), t(13), 6, uvvis)
    free = svc.device_free_times([9], day)[9]
    assert [(a.hour, b.hour) for a, b in free] == [(8, 10), (12, 0)]           # 08-10 and 12-24
