"""
lab_rules.py - Member 3: input validation limits, Check-In / Check-Out time windows
and lab safety texts in one place.

All limits are constants here, so no database change is needed. To change a
limit (for example the 500 ml chemical limit), change it only in this file.
Every function raises ValidationError with a clear English message that the
screens show to the user as it is.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from models_patterns import ValidationError

# ------------------------------------------------------------------ limits
MAX_CHEMICAL_ML_PER_REPORT = Decimal("500")    # one chemical on one Check-Out report
MAX_GLASSWARE_PIECES_PER_REPORT = 50
MIN_FAULT_DESCRIPTION = 10                     # characters
MAX_FAULT_DESCRIPTION = 500
SERIAL_RE = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)*")   # e.g. BNC-02, CHM-HCL-01
STUDENT_ROLES = ("UNDERGRAD", "GRAD")
CHECKIN_OPENS_BEFORE_MIN = 15                  # Check-In opens 15 minutes before the start
CHECKOUT_OPENS_BEFORE_END_MIN = 30             # Check-Out opens 30 minutes before the end
DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")   # not locale dependent

# ------------------------------------------------------------------ safety texts (students only)
SAFETY_TITLE = "Lab Safety Rules"
SAFETY_RULES = [
    "Arrive on time and leave when the session ends. Late arrivals may not be admitted.",
    "Wear a lab coat, safety goggles and gloves at all times in the lab.",
    "Never smell, taste or touch chemicals directly. Use the fume hood when told to.",
    "No food or drink in the lab, including water.",
    "Tie back long hair and wear closed-toe shoes.",
    "Report any spill, broken glassware or injury to the instructor immediately.",
]
SAFETY_CONFIRM_TEXT = "I am wearing a lab coat, goggles and gloves, and I will follow the safety rules."
CHECKOUT_REMINDER = [
    "Put chemical waste and broken glass only in the labelled containers.",
    "Clean your bench and return the glassware.",
    "Wash your hands before you leave the lab.",
]


# ------------------------------------------------------------------ parsing
def parse_quantity(text: str, name: str) -> Decimal:
    """Text from an entry box -> Decimal. Accepts '12,5' and '12.5'."""
    value = (text or "").strip().replace(",", ".")
    if not value:
        raise ValidationError(f"Please enter a quantity for {name}.")
    try:
        qty = Decimal(value)
    except InvalidOperation:
        raise ValidationError(f"Quantity for {name} must be a number.") from None
    if not qty.is_finite():
        raise ValidationError(f"Quantity for {name} must be a number.")
    return qty


def parse_serial(text: str) -> str:
    """Typed / scanned serial number -> DB format, with a clear message if it is wrong."""
    serial = (text or "").strip().upper()
    if not serial:
        raise ValidationError("Please scan the QR code or enter the serial number.")
    if len(serial) > 40 or not SERIAL_RE.fullmatch(serial):
        raise ValidationError("A serial number has only letters, digits and dashes (e.g. BNC-02).")
    return serial


# ------------------------------------------------------------------ Check-In time window
def _local(*times: datetime) -> list[datetime]:
    """The DB returns aware datetimes (TIMESTAMPTZ, usually in UTC). Show and compare
    everything in the local time of this PC, so '14:00' on the screen is 14:00 here.
    Naive datetimes (tests) are treated as local time already."""
    if all(t.tzinfo is None for t in times):
        return list(times)
    return [t.astimezone() for t in times]       # naive -> local aware, aware -> local aware


def day_time(t: datetime) -> str:
    """datetime -> 'Fri 14:00'."""
    return f"{DAY_NAMES[t.weekday()]} {t:%H:%M}"


def check_checkin_window(start: datetime, end: datetime, now: datetime) -> None:
    """Check-In is open from 15 minutes before the start until the end of the session.
    Raises ValidationError with a message the screens show as it is."""
    start, end, now = _local(start, end, now)
    opens = start - timedelta(minutes=CHECKIN_OPENS_BEFORE_MIN)
    if opens <= now <= end:
        return
    if now > end:
        when = f"{end:%H:%M}" if end.date() == now.date() else f"{DAY_NAMES[end.weekday()]} {end:%d.%m} at {end:%H:%M}"
        raise ValidationError(f"Your session ended at {when}. Check-In is closed.")
    if now.date() != start.date():
        raise ValidationError(f"Your session is not today. It is on "
                              f"{DAY_NAMES[start.weekday()]} {start:%d.%m} at {start:%H:%M}.")
    if now < opens:
        raise ValidationError(f"Check-In opens {CHECKIN_OPENS_BEFORE_MIN} minutes before your session "
                              f"({day_time(start)}). Please come back at {opens:%H:%M}.")


def checkin_window_text(start: datetime, end: datetime, now: datetime) -> tuple[bool, str]:
    """(is_open, short text) for the screens, e.g. (True, 'Check-In is open until 16:00.')."""
    try:
        check_checkin_window(start, end, now)
    except ValidationError as err:
        return False, str(err)
    return True, f"Check-In is open until {_local(end)[0]:%H:%M}."


# ------------------------------------------------------------------ Check-Out time window
def checkout_opens_at(start: datetime, end: datetime) -> datetime:
    """Check-Out (the consumption / breakage report) opens 30 minutes before the end.
    So nobody can check in and send a (fake) breakage report a minute later."""
    start, end = _local(start, end)
    return max(start, end - timedelta(minutes=CHECKOUT_OPENS_BEFORE_END_MIN))


def check_checkout_window(start: datetime, end: datetime, now: datetime) -> None:
    """Check-Out is possible from 30 minutes before the end (also after the end)."""
    start, end, now = _local(start, end, now)
    opens = checkout_opens_at(start, end)
    if now < opens:
        raise ValidationError(f"Check-Out opens {CHECKOUT_OPENS_BEFORE_END_MIN} minutes before the end of "
                              f"your session, at {opens:%H:%M}. You can report what you used then.")


def checkout_window_text(start: datetime, end: datetime, now: datetime) -> tuple[bool, str]:
    try:
        check_checkout_window(start, end, now)
    except ValidationError as err:
        return False, str(err)
    return True, "Check-Out is open."


# ------------------------------------------------------------------ validation
def check_safety_confirmed(user: dict, confirmed: bool) -> None:
    """Students must confirm the safety equipment before Check-In."""
    if user.get("role") in STUDENT_ROLES and not confirmed:
        raise ValidationError("Please confirm the lab safety rules before Check-In.")


def validate_fault_description(text: str) -> str:
    text = " ".join((text or "").split())
    if len(text) < MIN_FAULT_DESCRIPTION:
        raise ValidationError(f"Please describe the fault in at least {MIN_FAULT_DESCRIPTION} characters.")
    if len(text) > MAX_FAULT_DESCRIPTION:
        raise ValidationError(f"The fault description can be at most {MAX_FAULT_DESCRIPTION} characters.")
    return text


def validate_used_quantity(item: dict, used: Decimal, damaged: Decimal) -> None:
    """One line of a Check-Out report (the Strategy classes check the category rules)."""
    name = item["name"]
    if used < 0 or damaged < 0:
        raise ValidationError(f"{name}: quantity cannot be negative.")
    if item["category"] == "CHEMICAL" and used > MAX_CHEMICAL_ML_PER_REPORT:
        raise ValidationError(f"{name}: {used} ml is above the safety limit of {MAX_CHEMICAL_ML_PER_REPORT} ml. "
                              "Check the value or report it to the Lab Admin.")
    if item["category"] == "GLASSWARE" and used > MAX_GLASSWARE_PIECES_PER_REPORT:
        raise ValidationError(f"{name}: at most {MAX_GLASSWARE_PIECES_PER_REPORT} pieces per report.")
    if item["category"] == "GLASSWARE" and damaged > used:
        raise ValidationError(f"{name}: damaged pieces ({damaged}) cannot be more than used pieces ({used}).")
