"""
feedback_service.py — Feedback & Petitions rules (Member 3, step 11 / FR-10)
============================================================================
«control» class for the Feedback & Petitions screens (member3_feedback.py).
No GUI code and no SQL here, so test_suite.py can test it without a window
(a fake database object can be passed in).

Uses only the existing database.py functions (the database is not changed):
    submit_feedback(user_id, type_, title, description, asset_id=None)
    get_feedback(status=None, user_id=None)
    update_feedback_status(report_id, status)

Table feedback_petitions:  type   FAULT_DAMAGE | MATERIAL_REQUEST | SUGGESTION_COMPLAINT | PETITION
                           status OPEN -> IN_REVIEW -> RESOLVED
"""
from __future__ import annotations

from typing import Optional

from models_patterns import ValidationError

# type -> (label, hint shown under the label)
TYPES: dict[str, tuple[str, str]] = {
    "FAULT_DAMAGE": ("Fault / damage", "A device or glassware is broken or not working."),
    "MATERIAL_REQUEST": ("Material request", "Ask for a new chemical or more material."),
    "SUGGESTION_COMPLAINT": ("Suggestion / complaint", "An idea or a problem about the lab."),
    "PETITION": ("Petition", "An official written request to the lab."),
}
NEEDS_ASSET = {"FAULT_DAMAGE"}                       # same rule as chk_fault_needs_asset in schema.sql

STATUS_ORDER = ["OPEN", "IN_REVIEW", "RESOLVED"]
STATUS_LABELS = {"OPEN": "New", "IN_REVIEW": "In review", "RESOLVED": "Resolved"}

SENDER_ROLES = ("UNDERGRAD", "GRAD", "INSTRUCTOR")   # who can send (master plan: students + instructors)
ADMIN_ROLE = "LAB_ADMIN"                             # who reviews

MIN_TITLE, MAX_TITLE = 5, 150                        # VARCHAR(150) in schema.sql
MIN_DESCRIPTION, MAX_DESCRIPTION = 10, 2000


def type_label(type_: str) -> str:
    return TYPES.get(type_, (type_.replace("_", " ").title(), ""))[0]


def validate_feedback(type_: str, title: str, description: str,
                      asset_id: Optional[int] = None) -> tuple[str, str]:
    """Checks the form. Returns (title, description) without extra spaces.
    Raises ValidationError with a text that can be shown on the screen."""
    if type_ not in TYPES:
        raise ValidationError("Choose what you want to send (fault, material request, suggestion or petition).")
    title = " ".join((title or "").split())
    description = (description or "").strip()
    if not title:
        raise ValidationError("Write a short title.")
    if len(title) < MIN_TITLE:
        raise ValidationError(f"The title is too short (at least {MIN_TITLE} characters).")
    if len(title) > MAX_TITLE:
        raise ValidationError(f"The title is too long ({len(title)} / {MAX_TITLE} characters).")
    if not description:
        raise ValidationError("Write a description: what happened, or what do you need?")
    if len(description) < MIN_DESCRIPTION:
        raise ValidationError(f"The description is too short (at least {MIN_DESCRIPTION} characters).")
    if len(description) > MAX_DESCRIPTION:
        raise ValidationError(f"The description is too long ({len(description)} / {MAX_DESCRIPTION} characters).")
    if type_ in NEEDS_ASSET and not asset_id:
        raise ValidationError("For a fault / damage report, choose the broken item.")
    return title, description


def check_status_change(current: str, new: str) -> None:
    """Status only moves forward: OPEN -> IN_REVIEW -> RESOLVED (OPEN -> RESOLVED is allowed too)."""
    if new not in STATUS_ORDER:
        raise ValidationError(f"Unknown status: {new}.")
    if current == "RESOLVED":
        raise ValidationError("This record is already resolved.")
    if STATUS_ORDER.index(new) <= STATUS_ORDER.index(current):
        raise ValidationError(f"This record is already {STATUS_LABELS[current].lower()}; "
                              "the status can only move forward.")


class FeedbackService:
    """Send, list and review feedback / petition records."""

    def __init__(self, db):
        self.db = db

    # ---- sender (UNDERGRAD, GRAD, INSTRUCTOR)
    def submit(self, user: dict, type_: str, title: str, description: str,
               asset_id: Optional[int] = None) -> dict:
        if user["role"] not in SENDER_ROLES:
            raise ValidationError("Only students and instructors can send feedback or petitions.")
        title, description = validate_feedback(type_, title, description, asset_id)
        for r in self.my_records(user):              # the same record twice (double click, resend)
            if (r["status"] != "RESOLVED" and r["type"] == type_
                    and r["title"].strip().lower() == title.lower()):
                raise ValidationError(f"You already sent “{r['title']}” (#{r['report_id']}). "
                                      "It is still open; wait for the Lab Admin's review.")
        return self.db.submit_feedback(user["user_id"], type_, title, description,
                                       asset_id if asset_id else None)

    def my_records(self, user: dict) -> list[dict]:
        return self.db.get_feedback(user_id=user["user_id"])

    # ---- Lab Admin
    def records(self, status: Optional[str] = None) -> list[dict]:
        return self.db.get_feedback(status=status)

    @staticmethod
    def counts(rows: list[dict]) -> dict[str, int]:
        out = {s: 0 for s in STATUS_ORDER}
        for r in rows:
            out[r["status"]] = out.get(r["status"], 0) + 1
        return out

    def change_status(self, user: dict, report_id: int, new: str) -> dict:
        if user["role"] != ADMIN_ROLE:
            raise ValidationError("Only the Lab Admin can change the status of a record.")
        # read the status again: another Lab Admin may have changed it in the meantime
        current = next((r for r in self.db.get_feedback() if r["report_id"] == report_id), None)
        if current is None:
            raise ValidationError(f"Record #{report_id} was not found.")
        check_status_change(current["status"], new)
        return self.db.update_feedback_status(report_id, new)
