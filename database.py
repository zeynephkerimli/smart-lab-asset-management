"""
database.py — Data access layer (Member 1)
==========================================
Smart Lab Asset Management System

The ONLY module that talks to PostgreSQL (Report Section 7.3: entity classes in
models_patterns.py contain no SQL; they call this module).

* Matches schema.sql v2 (tables: users, assets, experiment_templates,
  reservations, reservation_items, feedback_petitions).
* Every public method returns plain dicts / lists of dicts, so the UI and the
  business layer never see cursors or SQL.
* Business-rule violations raised by the database triggers (time conflict,
  insufficient stock, missing approval ...) are re-raised as DatabaseError with
  a short, user-readable message that the UI can show directly.

Setup
-----
    pip install psycopg2-binary
    # Windows (PowerShell):  $env:DATABASE_URL="postgresql://user:pass@host/db?sslmode=require"
    # macOS / Linux:         export DATABASE_URL="postgresql://user:pass@host/db?sslmode=require"
    python database.py            # connection test + schema check

    from database import get_db
    db = get_db()
    user = db.authenticate("220101001", "1234")              # student: school number
    user = db.authenticate("elif.kaya@example.edu", "1234")  # instructor / admin: e-mail
"""

from __future__ import annotations

import hashlib
import os
import threading
from contextlib import contextmanager
import unicodedata
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

import psycopg2
from psycopg2.extras import RealDictCursor

SCHEMA_FILE = Path(__file__).with_name("schema.sql")

# Statuses in which a reservation still blocks a device / stock (BR-01, BR-03)
ACTIVE_STATUSES = ("APPROVED", "CHECKED_IN", "REPORTED")

# User columns that may be returned to the UI (never password_hash) / edited
USER_PUBLIC_COLUMNS = ("user_id, full_name, school_no, email, role, department, "
                       "phone, class_year, semester")
USER_EDITABLE_COLUMNS = ("full_name", "school_no", "email", "role", "department",
                         "phone", "class_year", "semester")

# Columns the Lab Admin may change through add_asset / update_asset
ASSET_COLUMNS = (
    "name", "brand", "serial_no", "category", "unit", "current_stock",
    "critical_threshold", "breakage_count", "breakage_threshold", "photo_url", "status",
)


class DatabaseError(Exception):
    """A database or business-rule error with a message safe to show in the UI."""


def _clean_message(exc: Exception) -> str:
    """Turn a psycopg2 error into one readable line (drops CONTEXT / DETAIL lines)."""
    diag = getattr(exc, "diag", None)
    msg = getattr(diag, "message_primary", None) or str(exc)
    msg = msg.strip().splitlines()[0] if msg.strip() else "Unknown database error"
    if msg.startswith("ERROR:"):
        msg = msg[len("ERROR:"):].strip()
    if "chk_stock_non_negative" in msg:
        return "Stock cannot go below 0: the entered amount is larger than the current stock."
    if "duplicate key" in msg:
        return ("This record already exists (a unique value such as school_no, email "
                "or serial_no is taken).")
    if "chk_email_format" in msg:
        return "E-mail address is not valid."
    if "chk_class_only_undergrad" in msg:
        return "Class year / semester can only be set for undergraduate students."
    if "chk_class_year" in msg or "chk_target_class" in msg:
        return "Class year must be between 1 and 4."
    if "semester_term" in msg:
        return "Semester must be FALL or SPRING."
    return msg


def _normalize_text(value: str) -> str:
    """For identity checks: ignore case, extra spaces and Turkish / accented letters
    ("AYŞE  YILMAZ" == "ayse yilmaz", "İ" / "ı" == "i")."""
    value = value.replace("ı", "i").replace("İ", "i")
    value = unicodedata.normalize("NFKD", value)
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return " ".join(value.casefold().split())


_SEMESTER_NAMES = {"FALL": "FALL", "AUTUMN": "FALL", "GUZ": "FALL", "GÜZ": "FALL",
                   "SPRING": "SPRING", "BAHAR": "SPRING"}


def normalize_semester(value: Any) -> Optional[str]:
    """'fall' / 'Güz' / 'FALL' -> 'FALL', 'spring' / 'Bahar' -> 'SPRING', None -> None.
    Old numeric semesters are still accepted: odd (1, 3, 5, 7) -> FALL, even -> SPRING."""
    if value is None or value == "":
        return None
    if isinstance(value, int):
        if not 1 <= value <= 8:
            raise DatabaseError("Semester must be FALL or SPRING.")
        return "FALL" if value % 2 == 1 else "SPRING"
    key = str(value).strip().upper()
    if key.isdigit():
        return normalize_semester(int(key))
    if key not in _SEMESTER_NAMES:
        raise DatabaseError("Semester must be FALL or SPRING.")
    return _SEMESTER_NAMES[key]


def hash_password(password: str) -> str:
    """SHA-256 hex digest, the format stored in users.password_hash."""
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


class Database:
    """Thin wrapper around one psycopg2 connection to the shared cloud database."""

    def __init__(self, dsn: Optional[str] = None, connect_timeout: int = 10):
        self.dsn = dsn or os.getenv("DATABASE_URL")
        if not self.dsn:
            raise DatabaseError(
                "DATABASE_URL is not set. Copy the connection string from Supabase / Neon "
                "and set it as an environment variable."
            )
        self.connect_timeout = connect_timeout
        self._conn = None
        # One connection is shared by the UI thread and background tasks: only one
        # statement / transaction may use it at a time (RLock: transaction() may call _one).
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # Connection & transaction helpers
    #
    # Speed (v2.6): the connection stays in AUTOCOMMIT mode, so a single
    # statement (_all / _one) is ONE round trip to Neon instead of three
    # (BEGIN + statement + COMMIT). A single statement is still atomic on its
    # own. Several statements that must succeed or fail together use
    # transaction(), which switches autocommit off for the block.
    # ------------------------------------------------------------------
    def _connection(self):
        if self._conn is None or self._conn.closed:
            try:
                # UTF-8 always: Turkish names (ş, ı, ö) and symbols like "—" in schema.sql
                self._conn = psycopg2.connect(self.dsn, connect_timeout=self.connect_timeout,
                                              client_encoding="UTF8")
                self._conn.autocommit = True
            except psycopg2.Error as exc:
                raise DatabaseError(f"Cannot connect to the database: {_clean_message(exc)}") from exc
        return self._conn

    def connect(self) -> None:
        """Open the connection now (e.g. in the background while the login screen is shown)."""
        with self._lock:
            self._connection()

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        """All statements inside the block commit together or roll back together."""
        with self._lock:
            conn = self._connection()
            conn.autocommit = False
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                yield cur
                conn.commit()
            except psycopg2.Error as exc:
                conn.rollback()
                raise DatabaseError(_clean_message(exc)) from exc
            except Exception:
                conn.rollback()
                raise
            finally:
                cur.close()
                if not conn.closed:
                    conn.autocommit = True

    def _run(self, sql: str, params: Iterable, one: bool) -> Any:
        """One statement in autocommit mode = one round trip."""
        with self._lock:
            conn = self._connection()
            try:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute(sql, tuple(params))
                    if one:
                        row = cur.fetchone()
                        return dict(row) if row else None
                    return [dict(r) for r in cur.fetchall()]
            except psycopg2.Error as exc:
                raise DatabaseError(_clean_message(exc)) from exc

    def _all(self, sql: str, params: Iterable = ()) -> list[dict]:
        return self._run(sql, params, one=False)

    def _one(self, sql: str, params: Iterable = ()) -> Optional[dict]:
        return self._run(sql, params, one=True)

    def close(self) -> None:
        with self._lock:
            if self._conn is not None and not self._conn.closed:
                self._conn.close()

    def init_schema(self, path: Path | str = SCHEMA_FILE) -> None:
        """Drop and recreate all tables + seed data from schema.sql (development only!)."""
        sql = Path(path).read_text(encoding="utf-8")
        with self._lock:
            conn = self._connection()
            try:
                with conn.cursor() as cur:
                    cur.execute(sql)      # schema.sql has its own BEGIN / COMMIT
            except psycopg2.Error as exc:
                if not conn.closed:       # close schema.sql's own open BEGIN block
                    with conn.cursor() as cur:
                        cur.execute("ROLLBACK")
                raise DatabaseError(_clean_message(exc)) from exc

    # ------------------------------------------------------------------
    # Users — FR-01
    # ------------------------------------------------------------------
    def authenticate(self, login: str, password: str) -> Optional[dict]:
        """Role-based login (FR-01). Return the user (without password) or None.

        * UNDERGRAD / GRAD      -> login with SCHOOL NUMBER   (e.g. "220101001")
        * INSTRUCTOR / LAB_ADMIN -> login with E-MAIL ADDRESS (e.g. "elif.kaya@example.edu")
        Using the wrong kind of login, a wrong password or an unknown user all
        return None (the UI shows one generic message; it does not reveal which
        part was wrong)."""
        login = login.strip()
        return self._one(
            f"""SELECT {USER_PUBLIC_COLUMNS} FROM users
                WHERE password_hash = %s
                  AND (   (role IN ('UNDERGRAD', 'GRAD')         AND school_no = %s)
                       OR (role IN ('INSTRUCTOR', 'LAB_ADMIN')   AND lower(email) = lower(%s)))""",
            (hash_password(password), login, login),
        )

    def get_user(self, user_id: int) -> Optional[dict]:
        return self._one(f"SELECT {USER_PUBLIC_COLUMNS} FROM users WHERE user_id = %s", (user_id,))

    def get_users(self, role: Optional[str] = None) -> list[dict]:
        """User list (Lab Admin screen); optional role filter."""
        return self._all(
            f"""SELECT {USER_PUBLIC_COLUMNS} FROM users
                WHERE (%s IS NULL OR role = %s::role) ORDER BY role, full_name""",
            (role, role),
        )

    def add_user(self, full_name: str, school_no: str, email: str, role: str,
                 password: str, department: str = "Chemistry",
                 phone: Optional[str] = None, class_year: Optional[int] = None,
                 semester: Optional[str] = None) -> dict:
        """Create a user; the password is stored only as its SHA-256 hash.
        class_year (1-4) / semester ("FALL" or "SPRING") only for UNDERGRAD."""
        if len(password) < 4:
            raise DatabaseError("Password must be at least 4 characters.")
        return self._one(
            f"""INSERT INTO users (full_name, school_no, email, role, department, password_hash,
                                   phone, class_year, semester)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING {USER_PUBLIC_COLUMNS}""",
            (full_name.strip(), school_no.strip(), email.strip(), role, department,
             hash_password(password), phone, class_year, normalize_semester(semester)),
        )

    def update_user(self, user_id: int, **fields: Any) -> dict:
        """Change full_name / school_no / email / role / department (not the password)."""
        if "semester" in fields:
            fields["semester"] = normalize_semester(fields["semester"])
        unknown = set(fields) - set(USER_EDITABLE_COLUMNS)
        if unknown or not fields:
            raise DatabaseError(f"Invalid user update fields: {', '.join(sorted(unknown)) or 'none'}")
        sets = ", ".join(f"{c} = %s" for c in fields)
        row = self._one(
            f"UPDATE users SET {sets} WHERE user_id = %s RETURNING {USER_PUBLIC_COLUMNS}",
            [*fields.values(), user_id],
        )
        if row is None:
            raise DatabaseError(f"User #{user_id} not found")
        return row

    def set_user_email(self, user_id: int, email: str) -> dict:
        """Change a user's e-mail (shortcut for update_user(user_id, email=...))."""
        return self.update_user(user_id, email=email.strip())

    def change_password(self, email: str, old_password: str, new_password: str,
                        school_no: Optional[str] = None) -> None:
        """User changes their own password.

        * Students (UNDERGRAD / GRAD): e-mail + school number + current password
        * Staff (INSTRUCTOR / LAB_ADMIN): e-mail + current password (no number needed)
        Everything given must belong to the same user, otherwise DatabaseError
        (one generic message). Forgotten password -> reset_password (Lab Admin)."""
        if len(new_password) < 4:
            raise DatabaseError("Password must be at least 4 characters.")
        if new_password == old_password:
            raise DatabaseError("New password must be different from the current one.")
        row = self._one(
            """UPDATE users SET password_hash = %s
               WHERE lower(email) = lower(%s) AND password_hash = %s
                 AND (   (role IN ('UNDERGRAD', 'GRAD')       AND school_no = %s)
                      OR  role IN ('INSTRUCTOR', 'LAB_ADMIN'))
               RETURNING user_id""",
            (hash_password(new_password), email.strip(), hash_password(old_password),
             (school_no or "").strip()),
        )
        if row is None:
            raise DatabaseError("The information you entered is wrong "
                                "(students: school number + e-mail, staff: e-mail) "
                                "or the current password is wrong.")

    def reset_password(self, user_id: int, new_password: str) -> None:
        """Lab Admin sets a new password without knowing the old one."""
        if len(new_password) < 4:
            raise DatabaseError("Password must be at least 4 characters.")
        row = self._one("UPDATE users SET password_hash = %s WHERE user_id = %s RETURNING user_id",
                        (hash_password(new_password), user_id))
        if row is None:
            raise DatabaseError(f"User #{user_id} not found")

    # ------------------------------------------------------------------
    # Assets / inventory catalogue — FR-02, Lab Admin inventory management
    # ------------------------------------------------------------------
    def get_assets(self, category: Optional[str] = None) -> list[dict]:
        """Catalogue cards incl. is_low_stock and fragility_index (v_inventory_catalog)."""
        sql = "SELECT * FROM v_inventory_catalog"
        params: tuple = ()
        if category:
            sql += " WHERE category = %s"
            params = (category,)
        return self._all(sql + " ORDER BY category, name", params)

    def get_asset(self, asset_id: int) -> Optional[dict]:
        return self._one("SELECT * FROM v_inventory_catalog WHERE asset_id = %s", (asset_id,))

    def get_asset_by_serial(self, serial_no: str) -> Optional[dict]:
        """Used by the QR / serial-number Check-In verification (FR-07)."""
        return self._one("SELECT * FROM v_inventory_catalog WHERE serial_no = %s", (serial_no.strip(),))

    def get_assets_by_ids(self, asset_ids: Iterable[int]) -> list[dict]:
        ids = list(asset_ids)
        if not ids:
            return []
        return self._all("SELECT * FROM v_inventory_catalog WHERE asset_id = ANY(%s)", (ids,))

    def add_asset(self, **fields: Any) -> dict:
        cols = [c for c in ASSET_COLUMNS if c in fields]
        unknown = set(fields) - set(ASSET_COLUMNS)
        if unknown:
            raise DatabaseError(f"Unknown asset field(s): {', '.join(sorted(unknown))}")
        sql = (f"INSERT INTO assets ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
               "RETURNING *")
        return self._one(sql, [fields[c] for c in cols])

    def update_asset(self, asset_id: int, **fields: Any) -> dict:
        unknown = set(fields) - set(ASSET_COLUMNS)
        if unknown or not fields:
            raise DatabaseError(f"Invalid asset update fields: {', '.join(sorted(unknown)) or 'none'}")
        sets = ", ".join(f"{c} = %s" for c in fields)
        row = self._one(f"UPDATE assets SET {sets} WHERE asset_id = %s RETURNING *",
                        [*fields.values(), asset_id])
        if row is None:
            raise DatabaseError(f"Asset #{asset_id} not found")
        return row

    def set_asset_status(self, asset_id: int, status: str) -> dict:
        """ACTIVE / MAINTENANCE / FAULTY."""
        return self.update_asset(asset_id, status=status)

    def get_available_qty(self, asset_id: int, start: datetime, end: datetime,
                          reservation_id: Optional[int] = None,
                          session_id: Optional[int] = None) -> float:
        """BR-03: current stock minus quantities reserved in overlapping active reservations."""
        row = self._one("SELECT fn_available_qty(%s, %s, %s, %s, %s) AS qty",
                        (asset_id, start, end, reservation_id, session_id))
        return float(row["qty"]) if row and row["qty"] is not None else 0.0

    def get_available_qty_many(self, asset_ids: Iterable[int], start: datetime,
                               end: datetime) -> dict[int, float]:
        """get_available_qty for many assets in ONE query: {asset_id: available qty}."""
        ids = list(dict.fromkeys(int(i) for i in asset_ids))
        if not ids:
            return {}
        rows = self._all(
            """SELECT a.asset_id, fn_available_qty(a.asset_id, %s, %s, NULL, NULL) AS qty
               FROM unnest(%s::int[]) AS a(asset_id)""",
            (start, end, ids),
        )
        return {r["asset_id"]: float(r["qty"]) if r["qty"] is not None else 0.0 for r in rows}

    def get_free_benches(self, start: datetime, end: datetime,
                         session_id: Optional[int] = None) -> list[dict]:
        """FR-11: lab benches (DEVICE assets 'Lab Bench ...') free in [start, end).
        Inside a session, pass session_id: the session's own benches count as free,
        but benches already taken by other students of the session do not."""
        return self._all(
            """SELECT asset_id, name, serial_no FROM assets
               WHERE category = 'DEVICE' AND name LIKE 'Lab Bench%%' AND status = 'ACTIVE'
                 AND fn_available_qty(asset_id, %s, %s, NULL, %s) >= 1
               ORDER BY name""",
            (start, end, session_id),
        )

    # ------------------------------------------------------------------
    # Experiment templates — FR-03
    # ------------------------------------------------------------------
    def get_templates(self) -> list[dict]:
        return self._all("SELECT template_id, name, category FROM experiment_templates ORDER BY name")

    def get_template_materials(self, template_id: int) -> list[dict]:
        """Expand default_materials JSONB into asset rows + default qty for the form."""
        return self._all(
            """SELECT a.asset_id, a.name, a.serial_no, a.category, a.unit,
                      a.current_stock, a.status, m.qty::numeric AS qty
               FROM experiment_templates t
               CROSS JOIN LATERAL jsonb_to_recordset(t.default_materials)
                    AS m(serial_no text, qty numeric)
               JOIN assets a ON a.serial_no = m.serial_no
               WHERE t.template_id = %s
               ORDER BY a.category, a.name""",
            (template_id,),
        )

    def get_template_materials_many(self, template_ids: Iterable[int]) -> dict[int, list[dict]]:
        """get_template_materials for many templates in ONE query.
        Returns {template_id: [material rows]}; a template without materials gets []."""
        ids = list(dict.fromkeys(int(i) for i in template_ids))
        if not ids:
            return {}
        rows = self._all(
            """SELECT t.template_id, a.asset_id, a.name, a.serial_no, a.category, a.unit,
                      a.current_stock, a.status, m.qty::numeric AS qty
               FROM experiment_templates t
               CROSS JOIN LATERAL jsonb_to_recordset(t.default_materials)
                    AS m(serial_no text, qty numeric)
               JOIN assets a ON a.serial_no = m.serial_no
               WHERE t.template_id = ANY(%s)
               ORDER BY t.template_id, a.category, a.name""",
            (ids,),
        )
        out: dict[int, list[dict]] = {tid: [] for tid in ids}
        for r in rows:
            out[r.pop("template_id")].append(r)
        return out

    # ------------------------------------------------------------------
    # Reservations — FR-04, FR-05, FR-06, FR-11, BR-01, BR-03, BR-06
    # ------------------------------------------------------------------
    def get_open_sessions(self, from_time: Optional[datetime] = None) -> list[dict]:
        """Instructor-led lab sessions an undergraduate can join (APPROVED / CHECKED_IN)."""
        return self._all(
            """SELECT r.reservation_id AS session_id, r.start_time, r.end_time, r.status,
                      r.template_id, t.name AS template, u.user_id AS instructor_id,
                      u.full_name AS instructor
               FROM reservations r
               JOIN users u ON u.user_id = r.user_id
               JOIN experiment_templates t ON t.template_id = r.template_id
               WHERE r.purpose = 'COURSE' AND r.session_id IS NULL
                 AND r.status IN ('APPROVED', 'CHECKED_IN')
                 AND r.end_time > COALESCE(%s, now())
               ORDER BY r.start_time""",
            (from_time,),
        )

    def create_reservation(self, user_id: int, template_id: int, purpose: str,
                           start: datetime, end: datetime,
                           items: Iterable[tuple[int, float]],
                           session_id: Optional[int] = None,
                           room: Optional[str] = None,
                           target_group: Optional[str] = None,
                           target_class_year: Optional[int] = None) -> dict:
        """Create a reservation and its items in ONE transaction.

        items: [(asset_id, requested_qty), ...] — include the selected lab bench.
        room / target_group / target_class_year: for lab sessions (instructor), e.g.
        room="Chemistry Lab A (Z-12)", target_group="Chemistry 2nd year, Fall", target_class_year=2.
        The database decides the initial status (UNDERGRAD -> PENDING_APPROVAL,
        others -> APPROVED) and rejects conflicts / overbooking with DatabaseError.
        """
        items = list(items)
        if not items:
            raise DatabaseError("A reservation needs at least one item (e.g. a lab bench).")
        with self.transaction() as cur:
            cur.execute(
                """INSERT INTO reservations (user_id, template_id, session_id, purpose,
                                            start_time, end_time, room, target_group, target_class_year)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                   RETURNING reservation_id, status""",
                (user_id, template_id, session_id, purpose, start, end,
                 room, target_group, target_class_year),
            )
            res = dict(cur.fetchone())
            for asset_id, qty in items:
                cur.execute(
                    """INSERT INTO reservation_items (reservation_id, asset_id, requested_qty)
                       VALUES (%s, %s, %s)""",
                    (res["reservation_id"], asset_id, qty),
                )
        return res

    def get_reservation(self, reservation_id: int) -> Optional[dict]:
        return self._one(
            """SELECT r.*, u.full_name AS owner, u.role AS owner_role, t.name AS template
               FROM reservations r
               JOIN users u ON u.user_id = r.user_id
               JOIN experiment_templates t ON t.template_id = r.template_id
               WHERE r.reservation_id = %s""",
            (reservation_id,),
        )

    def get_reservation_items(self, reservation_id: int) -> list[dict]:
        return self._all(
            """SELECT i.*, a.name, a.serial_no, a.category, a.unit, a.current_stock
               FROM reservation_items i JOIN assets a ON a.asset_id = i.asset_id
               WHERE i.reservation_id = %s
               ORDER BY a.category, a.name""",
            (reservation_id,),
        )

    def get_reservation_items_many(self, reservation_ids: Iterable[int]) -> dict[int, list[dict]]:
        """get_reservation_items for many reservations in ONE query.
        Returns {reservation_id: [item rows]}; a reservation without items gets []."""
        ids = list(dict.fromkeys(int(i) for i in reservation_ids))
        if not ids:
            return {}
        rows = self._all(
            """SELECT i.*, a.name, a.serial_no, a.category, a.unit, a.current_stock
               FROM reservation_items i JOIN assets a ON a.asset_id = i.asset_id
               WHERE i.reservation_id = ANY(%s)
               ORDER BY i.reservation_id, a.category, a.name""",
            (ids,),
        )
        out: dict[int, list[dict]] = {rid: [] for rid in ids}
        for r in rows:
            out[r["reservation_id"]].append(r)
        return out

    def get_user_reservations(self, user_id: int) -> list[dict]:
        return self._all(
            """SELECT r.reservation_id, r.session_id, r.purpose, r.start_time, r.end_time,
                      r.status, t.name AS template
               FROM reservations r JOIN experiment_templates t ON t.template_id = r.template_id
               WHERE r.user_id = %s
               ORDER BY r.start_time DESC""",
            (user_id,),
        )

    def get_pending_approvals(self, instructor_id: int) -> list[dict]:
        """FR-06: join requests waiting for this instructor."""
        return self._all("SELECT * FROM v_pending_approvals WHERE instructor_id = %s", (instructor_id,))

    def get_session_members(self, session_id: int) -> list[dict]:
        return self._all(
            """SELECT r.reservation_id, r.status, u.user_id, u.full_name, u.school_no, u.email
               FROM reservations r JOIN users u ON u.user_id = r.user_id
               WHERE r.session_id = %s ORDER BY u.full_name""",
            (session_id,),
        )

    def _set_status(self, reservation_id: int, status: str,
                    approved_by: Optional[int] = None) -> dict:
        sql = "UPDATE reservations SET status = %s"
        params: list = [status]
        if approved_by is not None:
            sql += ", approved_by = %s"
            params.append(approved_by)
        row = self._one(sql + " WHERE reservation_id = %s RETURNING reservation_id, status",
                        [*params, reservation_id])
        if row is None:
            raise DatabaseError(f"Reservation #{reservation_id} not found")
        return row

    def approve_reservation(self, reservation_id: int, instructor_id: int) -> dict:
        """Conflict and stock checks run again inside the database (BR-06)."""
        return self._set_status(reservation_id, "APPROVED", approved_by=instructor_id)

    def reject_reservation(self, reservation_id: int, instructor_id: int) -> dict:
        return self._set_status(reservation_id, "REJECTED", approved_by=instructor_id)

    def cancel_reservation(self, reservation_id: int) -> dict:
        return self._set_status(reservation_id, "CANCELLED")

    # ------------------------------------------------------------------
    # Check-In — FR-07, BR-02
    # ------------------------------------------------------------------
    def check_in(self, reservation_id: int, serial_no: Optional[str] = None) -> dict:
        """APPROVED -> CHECKED_IN. If serial_no is given (typed or 'scanned' QR), it must
        belong to an asset of this reservation."""
        with self.transaction() as cur:
            if serial_no:
                cur.execute(
                    """SELECT 1 FROM reservation_items i JOIN assets a ON a.asset_id = i.asset_id
                       WHERE i.reservation_id = %s AND a.serial_no = %s""",
                    (reservation_id, serial_no.strip()),
                )
                if cur.fetchone() is None:
                    raise DatabaseError("Serial number / QR code does not match this reservation.")
            cur.execute(
                """UPDATE reservations SET status = 'CHECKED_IN'
                   WHERE reservation_id = %s RETURNING reservation_id, status""",
                (reservation_id,),
            )
            row = cur.fetchone()
            if row is None:
                raise DatabaseError(f"Reservation #{reservation_id} not found")
            return dict(row)

    def find_reservation_by_qr(self, user_id: int, serial_no: str) -> Optional[dict]:
        """QR scan without knowing the reservation: return this user's APPROVED
        reservation that contains the scanned asset (closest to the current time),
        or None. Works for students (their bench / device) and for instructors
        (scanning a bench of their own lab session finds the session)."""
        return self._one(
            """SELECT r.reservation_id, r.session_id, r.purpose, r.status,
                      r.start_time, r.end_time, t.name AS template,
                      a.asset_id, a.name AS asset_name, a.serial_no
               FROM reservations r
               JOIN reservation_items i    ON i.reservation_id = r.reservation_id
               JOIN assets a               ON a.asset_id = i.asset_id
               JOIN experiment_templates t ON t.template_id = r.template_id
               WHERE r.user_id = %s AND a.serial_no = %s AND r.status = 'APPROVED'
               ORDER BY abs(extract(epoch FROM (r.start_time - now())))
               LIMIT 1""",
            (user_id, serial_no.strip()),
        )

    def check_in_by_qr(self, user_id: int, serial_no: str) -> dict:
        """One-click QR Check-In (FR-07): find the reservation with
        find_reservation_by_qr, then run check_in on it.
        Returns {"reservation_id", "status"}; raises DatabaseError if no
        approved reservation of this user contains the scanned asset."""
        res = self.find_reservation_by_qr(user_id, serial_no)
        if res is None:
            raise DatabaseError(
                "No approved reservation of yours contains this QR code / serial number.")
        return self.check_in(res["reservation_id"], serial_no)

    def report_fault_at_checkin(self, reservation_id: int, user_id: int,
                                asset_id: int, description: str) -> dict:
        """Exception flow 4.6: faulty item -> petition + asset FAULTY + reservation CANCELLED."""
        with self.transaction() as cur:
            cur.execute(
                """INSERT INTO feedback_petitions (user_id, asset_id, type, title, description)
                   VALUES (%s, %s, 'FAULT_DAMAGE', 'Faulty item at Check-In', %s)
                   RETURNING report_id""",
                (user_id, asset_id, description),
            )
            report = dict(cur.fetchone())
            cur.execute(
                """INSERT INTO asset_events (asset_id, event_type, reservation_id, user_id, note)
                   VALUES (%s, 'FAULT_REPORTED', %s, %s, %s)""",
                (asset_id, reservation_id, user_id, description),
            )
            cur.execute("UPDATE assets SET status = 'FAULTY' WHERE asset_id = %s", (asset_id,))
            cur.execute("UPDATE reservations SET status = 'CANCELLED' WHERE reservation_id = %s",
                        (reservation_id,))
        return report

    # ------------------------------------------------------------------
    # Check-Out — FR-08, BR-03, BR-05, BR-07
    # The Strategy classes (models_patterns.py) compute the stock changes;
    # this layer only stores them atomically.
    # ------------------------------------------------------------------
    @staticmethod
    def _save_item_reports(cur, reservation_id: int, reports: Iterable[dict]) -> None:
        for rep in reports:
            cur.execute(
                """UPDATE reservation_items SET used_qty = %s, damaged_qty = %s, reported_at = now()
                   WHERE reservation_id = %s AND asset_id = %s RETURNING item_id""",
                (rep.get("used_qty", 0), rep.get("damaged_qty", 0), reservation_id, rep["asset_id"]),
            )
            if cur.fetchone() is None:
                raise DatabaseError(f"Asset #{rep['asset_id']} is not part of reservation #{reservation_id}")

    def report_consumption(self, reservation_id: int, reports: Iterable[dict]) -> dict:
        """Session member reports used / damaged quantities: CHECKED_IN -> REPORTED.
        Can be called again while REPORTED to correct the numbers (BR-07).
        reports: [{"asset_id": 17, "used_qty": 50, "damaged_qty": 0}, ...]"""
        with self.transaction() as cur:
            self._save_item_reports(cur, reservation_id, reports)
            cur.execute(
                """UPDATE reservations SET status = 'REPORTED'
                   WHERE reservation_id = %s RETURNING reservation_id, status""",
                (reservation_id,),
            )
            return dict(cur.fetchone())

    def get_session_reports(self, session_id: int) -> list[dict]:
        """Rows for the instructor's combined Check-Out form."""
        return self._all(
            """SELECT r.reservation_id, r.status, u.full_name, i.asset_id, a.name, a.category,
                      a.unit, i.requested_qty, i.used_qty, i.damaged_qty
               FROM reservations r
               JOIN users u ON u.user_id = r.user_id
               JOIN reservation_items i ON i.reservation_id = r.reservation_id
               JOIN assets a ON a.asset_id = i.asset_id
               WHERE r.session_id = %s AND r.status IN ('CHECKED_IN', 'REPORTED')
               ORDER BY u.full_name, a.category, a.name""",
            (session_id,),
        )

    def finalize_checkout(self, reservation_ids: Iterable[int],
                          stock_changes: Iterable[dict],
                          item_reports: Optional[dict[int, list[dict]]] = None) -> list[dict]:
        """Atomically apply a confirmed Check-Out.

        reservation_ids : reservations to move to COMPLETED
                          (direct: [res_id]; combined: [session_id, *member_ids])
        stock_changes   : [{"asset_id": 17, "stock_delta": -50, "breakage_delta": 0}, ...]
                          produced by the Strategy classes
        item_reports    : optional {res_id: [{"asset_id", "used_qty", "damaged_qty"}]}
                          for a direct Check-Out without the REPORTED step
        Returns the updated asset rows so CheckOutService can notify the Observers.
        If any value would push stock below 0, NOTHING is saved (BR-03, NFR-04).
        """
        ids = list(reservation_ids)
        changes = list(stock_changes)
        with self.transaction() as cur:
            for res_id, reports in (item_reports or {}).items():
                self._save_item_reports(cur, res_id, reports)

            touched: list[int] = []
            for ch in changes:
                cur.execute(
                    """UPDATE assets
                       SET current_stock  = current_stock  + %s,
                           breakage_count = breakage_count + %s
                       WHERE asset_id = %s RETURNING asset_id""",
                    (ch.get("stock_delta", 0), ch.get("breakage_delta", 0), ch["asset_id"]),
                )
                if cur.fetchone() is None:
                    raise DatabaseError(f"Asset #{ch['asset_id']} not found")
                touched.append(ch["asset_id"])

            # v2.3: history rows (USED / CONSUMED / BROKEN) for every reported item
            cur.execute("SELECT fn_log_checkout_events(%s)", (ids,))

            # members first (REPORTED -> COMPLETED), then the session / direct reservation
            cur.execute(
                """UPDATE reservations SET status = 'COMPLETED'
                   WHERE reservation_id = ANY(%s) AND session_id IS NOT NULL""",
                (ids,),
            )
            cur.execute(
                """UPDATE reservations SET status = 'COMPLETED'
                   WHERE reservation_id = ANY(%s) AND session_id IS NULL""",
                (ids,),
            )
            if not touched:
                return []
            cur.execute("SELECT * FROM v_inventory_catalog WHERE asset_id = ANY(%s)", (touched,))
            return [dict(r) for r in cur.fetchall()]

    # ------------------------------------------------------------------
    # Weekly lab-session cards + join with identity check — v2.3
    # ------------------------------------------------------------------
    def get_week_sessions(self, user_id: int, week_start: Optional[date] = None) -> list[dict]:
        """Lab sessions of one week (Monday-Sunday, Istanbul time) as card data.

        week_start: any day of the wanted week (default: this week).
        Undergraduates only see sessions for their class year (or for all classes).
        Each card: session_id, experiment, instructor, start_time, end_time, room,
        target_group, target_class_year, status, total_benches, free_benches,
        my_reservation_id, my_status (None / PENDING_APPROVAL / APPROVED / ...),
        can_join (bool)."""
        rows = self._all(
            """WITH me AS (SELECT user_id, role, class_year FROM users WHERE user_id = %s),
                    wk AS (SELECT (date_trunc('week', COALESCE(%s::date,
                                    (now() AT TIME ZONE 'Europe/Istanbul')::date)::timestamp)
                                   AT TIME ZONE 'Europe/Istanbul') AS ws)
               SELECT s.reservation_id AS session_id, t.template_id, t.name AS experiment,
                      i.full_name AS instructor, s.start_time, s.end_time, s.status,
                      s.room, s.target_group, s.target_class_year,
                      (SELECT count(*) FROM reservation_items b JOIN assets a ON a.asset_id = b.asset_id
                        WHERE b.reservation_id = s.reservation_id AND a.name LIKE 'Lab Bench%%') AS total_benches,
                      (SELECT count(*) FROM reservation_items b JOIN assets a ON a.asset_id = b.asset_id
                        WHERE b.reservation_id = s.reservation_id AND a.name LIKE 'Lab Bench%%'
                          AND NOT EXISTS (SELECT 1 FROM reservations m
                                          JOIN reservation_items mi ON mi.reservation_id = m.reservation_id
                                          WHERE m.session_id = s.reservation_id AND mi.asset_id = b.asset_id
                                            AND m.status IN ('PENDING_APPROVAL', 'APPROVED',
                                                             'CHECKED_IN', 'REPORTED'))) AS free_benches,
                      my.reservation_id AS my_reservation_id, my.status AS my_status,
                      me.role AS viewer_role, s.end_time > now() AS not_finished
               FROM reservations s
               CROSS JOIN me CROSS JOIN wk
               JOIN users i                ON i.user_id = s.user_id
               JOIN experiment_templates t ON t.template_id = s.template_id
               LEFT JOIN LATERAL (SELECT m.reservation_id, m.status FROM reservations m
                                   WHERE m.session_id = s.reservation_id AND m.user_id = me.user_id
                                     AND m.status NOT IN ('REJECTED', 'CANCELLED')
                                   ORDER BY m.created_at DESC LIMIT 1) my ON TRUE
               WHERE s.purpose = 'COURSE' AND s.session_id IS NULL
                 AND s.status IN ('APPROVED', 'CHECKED_IN', 'COMPLETED')
                 AND s.start_time >= wk.ws AND s.start_time < wk.ws + INTERVAL '7 days'
                 AND (me.role <> 'UNDERGRAD' OR me.class_year IS NULL
                      OR s.target_class_year IS NULL OR s.target_class_year = me.class_year)
               ORDER BY s.start_time""",
            (user_id, week_start),
        )
        for r in rows:
            r["can_join"] = bool(r["viewer_role"] == "UNDERGRAD" and r["not_finished"]
                                 and r["status"] in ("APPROVED", "CHECKED_IN")
                                 and r["my_status"] is None and r["free_benches"] > 0)
            del r["viewer_role"], r["not_finished"]
        return rows

    def join_session(self, user_id: int, session_id: int, full_name: str, email: str,
                     bench_id: Optional[int] = None) -> dict:
        """Student joins a lab session from its card (FR-06).

        1. full_name + email must match the logged-in student (case, extra spaces and
           Turkish letters are ignored), otherwise DatabaseError.
        2. bench_id = None -> the first free bench of the session is chosen.
        3. The template's glassware + chemicals are added (devices belong to the session).
        4. The request is saved as PENDING_APPROVAL; the database puts
           "request received" into the student's inbox and "new join request" into
           the instructor's inbox.
        Returns {"reservation_id", "status", "bench_id", "bench"}."""
        user = self._one("SELECT user_id, full_name, email, role FROM users WHERE user_id = %s",
                         (user_id,))
        if user is None:
            raise DatabaseError(f"User #{user_id} not found")
        if user["role"] != "UNDERGRAD":
            raise DatabaseError("Only undergraduate students join lab sessions.")
        if (_normalize_text(full_name) != _normalize_text(user["full_name"])
                or email.strip().lower() != user["email"].lower()):
            raise DatabaseError("Name or e-mail does not match your account.")

        session = self._one(
            """SELECT reservation_id, template_id, start_time, end_time, status FROM reservations
               WHERE reservation_id = %s AND purpose = 'COURSE' AND session_id IS NULL""",
            (session_id,),
        )
        if session is None:
            raise DatabaseError(f"Lab session #{session_id} not found")

        free = self._all(
            """SELECT a.asset_id, a.name FROM reservation_items b JOIN assets a ON a.asset_id = b.asset_id
               WHERE b.reservation_id = %s AND a.name LIKE 'Lab Bench%%'
                 AND NOT EXISTS (SELECT 1 FROM reservations m
                                 JOIN reservation_items mi ON mi.reservation_id = m.reservation_id
                                 WHERE m.session_id = %s AND mi.asset_id = b.asset_id
                                   AND m.status IN ('PENDING_APPROVAL', 'APPROVED', 'CHECKED_IN', 'REPORTED'))
               ORDER BY a.name""",
            (session_id, session_id),
        )
        if bench_id is None:
            if not free:
                raise DatabaseError("This lab session is full (no free bench).")
            bench = free[0]
        else:
            bench = next((b for b in free if b["asset_id"] == bench_id), None)
            if bench is None:
                raise DatabaseError("This bench is not part of the session or is already taken.")

        items = [(bench["asset_id"], 1)] + [
            (m["asset_id"], m["qty"]) for m in self.get_template_materials(session["template_id"])
            if m["category"] != "DEVICE"
        ]
        res = self.create_reservation(user_id, session["template_id"], "COURSE",
                                      session["start_time"], session["end_time"], items,
                                      session_id=session_id)
        return {**res, "bench_id": bench["asset_id"], "bench": bench["name"]}

    # ------------------------------------------------------------------
    # Inbox (in-app "e-mail" notifications) — v2.3
    # ------------------------------------------------------------------
    def get_inbox(self, user_id: int, unread_only: bool = False, limit: int = 50) -> list[dict]:
        """Notifications that are already due (deliver_at <= now), newest first.
        Fields: notification_id, type, recipient_email, title, body, deliver_at,
        read_at, is_read, reservation_id."""
        return self._all(
            """SELECT notification_id, reservation_id, type, recipient_email, title, body,
                      deliver_at, read_at, (read_at IS NOT NULL) AS is_read
               FROM notifications
               WHERE user_id = %s AND deliver_at <= now() AND (NOT %s OR read_at IS NULL)
               ORDER BY deliver_at DESC, notification_id DESC
               LIMIT %s""",
            (user_id, unread_only, limit),
        )

    def get_unread_count(self, user_id: int) -> int:
        """Number for the red badge on the inbox button."""
        row = self._one(
            """SELECT count(*) AS n FROM notifications
               WHERE user_id = %s AND deliver_at <= now() AND read_at IS NULL""",
            (user_id,),
        )
        return int(row["n"]) if row else 0

    def mark_notification_read(self, notification_id: int, user_id: int) -> None:
        """Mark one message as read (user_id makes sure users only touch their own inbox)."""
        self._one(
            """UPDATE notifications SET read_at = COALESCE(read_at, now())
               WHERE notification_id = %s AND user_id = %s RETURNING notification_id""",
            (notification_id, user_id),
        )

    def mark_all_notifications_read(self, user_id: int) -> None:
        self._one(
            """UPDATE notifications SET read_at = now()
               WHERE user_id = %s AND read_at IS NULL AND deliver_at <= now()
               RETURNING user_id""",
            (user_id,),
        )

    # ------------------------------------------------------------------
    # History — v2.3
    # ------------------------------------------------------------------
    def get_session_history(self, from_date: Optional[date] = None, to_date: Optional[date] = None,
                            instructor_id: Optional[int] = None) -> list[dict]:
        """Lab session records (v_session_history): date, time, room, instructor, experiment,
        target group, registered / completed students. Filters are optional; newest first."""
        return self._all(
            """SELECT * FROM v_session_history
               WHERE (%s::date IS NULL OR session_date >= %s::date)
                 AND (%s::date IS NULL OR session_date <= %s::date)
                 AND (%s::int  IS NULL OR instructor_id = %s::int)
               ORDER BY start_time DESC""",
            (from_date, from_date, to_date, to_date, instructor_id, instructor_id),
        )

    def get_asset_history(self, asset_id: int, limit: int = 100) -> list[dict]:
        """When and in which experiment an asset was used / consumed / broken, when it became
        faulty or was restocked. Fields: event_id, event_type, quantity, unit, created_at,
        experiment, user_name, reservation_id, note."""
        return self._all(
            """SELECT e.event_id, e.event_type, e.quantity, a.unit, e.created_at,
                      t.name AS experiment, u.full_name AS user_name, e.reservation_id, e.note
               FROM asset_events e
               JOIN assets a ON a.asset_id = e.asset_id
               LEFT JOIN reservations r         ON r.reservation_id = e.reservation_id
               LEFT JOIN experiment_templates t ON t.template_id = r.template_id
               LEFT JOIN users u                ON u.user_id = e.user_id
               WHERE e.asset_id = %s
               ORDER BY e.created_at DESC, e.event_id DESC
               LIMIT %s""",
            (asset_id, limit),
        )

    # ------------------------------------------------------------------
    # Alerts — FR-09 (data source for the Observer panel)
    # ------------------------------------------------------------------
    def get_stock_alerts(self) -> list[dict]:
        return self._all("SELECT * FROM v_stock_alerts ORDER BY alert_type, name")

    # ------------------------------------------------------------------
    # Feedback / petitions — FR-10
    # ------------------------------------------------------------------
    def submit_feedback(self, user_id: int, type_: str, title: str, description: str,
                        asset_id: Optional[int] = None) -> dict:
        return self._one(
            """INSERT INTO feedback_petitions (user_id, asset_id, type, title, description)
               VALUES (%s, %s, %s, %s, %s) RETURNING *""",
            (user_id, asset_id, type_, title, description),
        )

    def get_feedback(self, status: Optional[str] = None,
                     user_id: Optional[int] = None) -> list[dict]:
        sql = """SELECT f.*, u.full_name, a.name AS asset_name
                 FROM feedback_petitions f
                 JOIN users u ON u.user_id = f.user_id
                 LEFT JOIN assets a ON a.asset_id = f.asset_id
                 WHERE (%s IS NULL OR f.status = %s::feedback_status)
                   AND (%s IS NULL OR f.user_id = %s)
                 ORDER BY f.created_at DESC"""
        return self._all(sql, (status, status, user_id, user_id))

    def update_feedback_status(self, report_id: int, status: str) -> dict:
        """OPEN -> IN_REVIEW -> RESOLVED (Lab Admin)."""
        row = self._one(
            "UPDATE feedback_petitions SET status = %s WHERE report_id = %s RETURNING *",
            (status, report_id),
        )
        if row is None:
            raise DatabaseError(f"Petition #{report_id} not found")
        return row


# ----------------------------------------------------------------------
# Shared instance for the whole application
# ----------------------------------------------------------------------
_db: Optional[Database] = None


def get_db() -> Database:
    """Return one shared Database object (created on first use)."""
    global _db
    if _db is None:
        _db = Database()
    return _db


if __name__ == "__main__":
    # Quick connection test:  python database.py   (add --reset to rebuild the schema)
    import sys

    db = get_db()
    if "--reset" in sys.argv:
        db.init_schema()
        print("Schema recreated from schema.sql")
    print("Connected. Assets:", len(db.get_assets()), "| Templates:", len(db.get_templates()))
    for alert in db.get_stock_alerts():
        print(f"  [{alert['alert_type']}] {alert['name']}: {alert['message']}")
    db.close()