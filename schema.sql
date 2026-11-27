-- =====================================================================
--  SMART LAB ASSET MANAGEMENT — PostgreSQL schema (v2)
--  Aligned with "Smart Lab UML Guide & Report Draft" (decisions 2026-11-22):
--    * English names everywhere (code, DB, UML, report)
--    * checkout_details  -> reservation_items
--    * reservations.session_id  (undergraduates join instructor-led lab sessions)
--    * new statuses CHECKED_IN / REPORTED / COMPLETED / CANCELLED
--    * lab benches are DEVICE assets, assets.breakage_threshold (BR-05)
--  v2.5 (2026-11-27): Inbox messages also for research / thesis bookings (booking confirmed
--                     + 1 hour reminder) — trg_fn_reservation_notifications
--  v2.4 (2026-11-26): users.semester is now FALL / SPRING (enum semester_term) instead of 1-8
--  v2.3 (2026-11-25): users.phone/class_year/semester, reservations.room/target_group/
--                     target_class_year, reservation_items.reported_at, NEW tables
--                     notifications (in-app inbox) + asset_events (asset history log),
--                     view v_session_history, notification + asset-event triggers
--  v2.2 (2026-11-24): users.email added (UNIQUE, login with school_no OR email)
--  v2.1 (2026-11-23): seed data only — 18 experiment templates + 23 extra assets
--                     (no table / column / rule changes; ER diagram unchanged)
--  Target: PostgreSQL 14+ (Supabase / Neon.tech)        Owner: Member 1 (database.py)
--  Run:    psql "$DATABASE_URL" -f schema.sql     (re-runnable: drops and recreates)
--
--  Division of work between DB and Python:
--    DB   = last line of defence: types, units, stock >= 0, role / session rules,
--           status transitions, BR-01 conflict and BR-03 availability checks.
--    Python (models_patterns.py) = Strategy stock deduction at Check-Out and
--           Observer alerts; the DB only guarantees the result stays valid.
-- =====================================================================

BEGIN;

-- ---------------------------------------------------------------------
-- 0) CLEAN-UP
-- ---------------------------------------------------------------------
DROP VIEW  IF EXISTS v_stock_alerts, v_inventory_catalog, v_pending_approvals, v_session_history CASCADE;
DROP TABLE IF EXISTS asset_events, notifications, feedback_petitions, reservation_items, reservations,
                     experiment_templates, assets, users CASCADE;
DROP FUNCTION IF EXISTS fn_available_qty, fn_check_item_availability, fn_log_checkout_events CASCADE;
DROP TYPE  IF EXISTS role, asset_category, unit, asset_status, purpose,
                     reservation_status, feedback_type, feedback_status,
                     notification_type, asset_event_type, semester_term CASCADE;

-- ---------------------------------------------------------------------
-- 1) ENUMS (glossary values)
-- ---------------------------------------------------------------------
CREATE TYPE role               AS ENUM ('UNDERGRAD', 'GRAD', 'INSTRUCTOR', 'LAB_ADMIN');
CREATE TYPE asset_category     AS ENUM ('DEVICE', 'GLASSWARE', 'CHEMICAL');
CREATE TYPE unit               AS ENUM ('PIECE', 'ML');
CREATE TYPE asset_status       AS ENUM ('ACTIVE', 'MAINTENANCE', 'FAULTY');
CREATE TYPE purpose            AS ENUM ('COURSE', 'RESEARCH', 'THESIS');
CREATE TYPE reservation_status AS ENUM ('PENDING_APPROVAL', 'APPROVED', 'CHECKED_IN',
                                        'REPORTED', 'COMPLETED', 'REJECTED', 'CANCELLED');
CREATE TYPE feedback_type      AS ENUM ('FAULT_DAMAGE', 'MATERIAL_REQUEST',
                                        'SUGGESTION_COMPLAINT', 'PETITION');
CREATE TYPE feedback_status    AS ENUM ('OPEN', 'IN_REVIEW', 'RESOLVED');
CREATE TYPE semester_term      AS ENUM ('FALL', 'SPRING');          -- v2.4
CREATE TYPE notification_type  AS ENUM ('REQUEST_RECEIVED', 'JOIN_REQUEST', 'REGISTRATION_CONFIRMED',
                                        'REQUEST_REJECTED', 'SESSION_REMINDER');
CREATE TYPE asset_event_type   AS ENUM ('USED', 'CONSUMED', 'BROKEN', 'FAULT_REPORTED',
                                        'STATUS_CHANGED', 'RESTOCKED');

-- ---------------------------------------------------------------------
-- 2) USERS  (single User class with a role attribute, FR-01)
-- ---------------------------------------------------------------------
CREATE TABLE users (
    user_id        SERIAL       PRIMARY KEY,
    full_name      VARCHAR(100) NOT NULL,
    school_no      VARCHAR(20)  NOT NULL UNIQUE,          -- login name (student / staff no.)
    email          VARCHAR(120) NOT NULL UNIQUE,          -- v2.2: alternative login + contact
    role           role         NOT NULL,
    department     VARCHAR(100) NOT NULL DEFAULT 'Chemistry',
    password_hash  CHAR(64)     NOT NULL,                  -- SHA-256 hex, never plain text
    phone          VARCHAR(20),                            -- v2.3: contact (optional)
    class_year     SMALLINT,                               -- v2.3: undergrad class 1-4
    semester       semester_term,                          -- v2.4: current term FALL / SPRING
    CONSTRAINT chk_email_format CHECK (email ~* '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'),
    CONSTRAINT chk_class_year   CHECK (class_year IS NULL OR class_year BETWEEN 1 AND 4),
    -- class / semester only for undergraduates
    CONSTRAINT chk_class_only_undergrad CHECK (role = 'UNDERGRAD' OR (class_year IS NULL AND semester IS NULL))
);
CREATE UNIQUE INDEX uq_users_email_lower ON users (lower(email));   -- Ayse@X = ayse@x
COMMENT ON COLUMN users.password_hash IS 'Python: hashlib.sha256(pw.encode()).hexdigest()';

-- ---------------------------------------------------------------------
-- 3) ASSETS  (devices incl. lab benches, glassware, chemicals — FR-02, BR-04, BR-05)
-- ---------------------------------------------------------------------
CREATE TABLE assets (
    asset_id            SERIAL         PRIMARY KEY,
    name                VARCHAR(120)   NOT NULL,
    brand               VARCHAR(80),
    serial_no           VARCHAR(40)    NOT NULL UNIQUE,    -- encoded in the QR image (FR-07)
    category            asset_category NOT NULL,
    unit                unit           NOT NULL,
    current_stock       NUMERIC(10,2)  NOT NULL DEFAULT 0,
    critical_threshold  NUMERIC(10,2)  NOT NULL DEFAULT 0,
    breakage_count      INTEGER        NOT NULL DEFAULT 0,
    breakage_threshold  INTEGER        NOT NULL DEFAULT 5,
    photo_url           TEXT,                              -- NULL -> placeholder icon (NFR-04)
    status              asset_status   NOT NULL DEFAULT 'ACTIVE',

    CONSTRAINT chk_stock_non_negative CHECK (current_stock >= 0),           -- BR-03 / NFR-04
    CONSTRAINT chk_threshold_non_neg  CHECK (critical_threshold >= 0),
    CONSTRAINT chk_breakage_non_neg   CHECK (breakage_count >= 0 AND breakage_threshold > 0),
    CONSTRAINT chk_unit_by_category   CHECK (                                -- BR-04
        (category = 'CHEMICAL' AND unit = 'ML') OR
        (category IN ('DEVICE', 'GLASSWARE') AND unit = 'PIECE')),
    CONSTRAINT chk_piece_is_whole     CHECK (unit = 'ML' OR current_stock = trunc(current_stock)),
    CONSTRAINT chk_breakage_glassware CHECK (category = 'GLASSWARE' OR breakage_count = 0)
);
CREATE INDEX idx_assets_category ON assets (category);

-- ---------------------------------------------------------------------
-- 4) EXPERIMENT_TEMPLATES  (FR-03)
-- ---------------------------------------------------------------------
CREATE TABLE experiment_templates (
    template_id        SERIAL       PRIMARY KEY,
    name               VARCHAR(120) NOT NULL UNIQUE,
    category           VARCHAR(60)  NOT NULL,             -- Analytical, Organic, Physical ...
    default_materials  JSONB        NOT NULL DEFAULT '[]'::jsonb,
    CONSTRAINT chk_materials_array CHECK (jsonb_typeof(default_materials) = 'array')
);
COMMENT ON COLUMN experiment_templates.default_materials IS
  'Format: [{"serial_no": "GLS-BUR-50", "qty": 1}, ...]  qty unit comes from assets.unit';

-- ---------------------------------------------------------------------
-- 5) RESERVATIONS  (lab sessions + individual reservations — FR-04..FR-08, BR-01..BR-07)
--    Lab session = COURSE reservation created by an INSTRUCTOR with session_id NULL.
--    Undergraduate reservation = row whose session_id points to such a session.
-- ---------------------------------------------------------------------
CREATE TABLE reservations (
    reservation_id  SERIAL             PRIMARY KEY,
    user_id         INTEGER            NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    approved_by     INTEGER            REFERENCES users(user_id) ON DELETE SET NULL,
    template_id     INTEGER            NOT NULL REFERENCES experiment_templates(template_id) ON DELETE RESTRICT,
    session_id      INTEGER            REFERENCES reservations(reservation_id) ON DELETE CASCADE,
    purpose         purpose            NOT NULL,
    start_time      TIMESTAMPTZ        NOT NULL,
    end_time        TIMESTAMPTZ        NOT NULL,
    status          reservation_status NOT NULL DEFAULT 'PENDING_APPROVAL',
    created_at      TIMESTAMPTZ        NOT NULL DEFAULT now(),
    room            VARCHAR(40),        -- v2.3: e.g. 'Chemistry Lab A (Z-12)'
    target_group    VARCHAR(80),        -- v2.3: e.g. 'Chemistry 2nd year, Fall'
    target_class_year SMALLINT,         -- v2.3: only students of this class may join (NULL = all)

    CONSTRAINT chk_time_order   CHECK (end_time > start_time),
    CONSTRAINT chk_target_class CHECK (target_class_year IS NULL OR target_class_year BETWEEN 1 AND 4),
    CONSTRAINT chk_not_own_sess CHECK (session_id IS NULL OR session_id <> reservation_id)
);
CREATE INDEX idx_res_user    ON reservations (user_id);
CREATE INDEX idx_res_session ON reservations (session_id);
CREATE INDEX idx_res_status  ON reservations (status);
CREATE INDEX idx_res_time    ON reservations (start_time, end_time);

-- ---------------------------------------------------------------------
-- 6) RESERVATION_ITEMS  (composition of Reservation; filled at Check-Out — FR-08, BR-07)
-- ---------------------------------------------------------------------
CREATE TABLE reservation_items (
    item_id         SERIAL        PRIMARY KEY,
    reservation_id  INTEGER       NOT NULL REFERENCES reservations(reservation_id) ON DELETE CASCADE,
    asset_id        INTEGER       NOT NULL REFERENCES assets(asset_id) ON DELETE RESTRICT,
    requested_qty   NUMERIC(10,2) NOT NULL CHECK (requested_qty > 0),
    used_qty        NUMERIC(10,2)          CHECK (used_qty >= 0),     -- NULL until reported
    damaged_qty     INTEGER       NOT NULL DEFAULT 0 CHECK (damaged_qty >= 0),
    reported_at     TIMESTAMPTZ,                                       -- v2.3: when used/damaged was reported

    CONSTRAINT uq_item_per_asset UNIQUE (reservation_id, asset_id)
);
CREATE INDEX idx_items_asset ON reservation_items (asset_id);

-- ---------------------------------------------------------------------
-- 7) FEEDBACK_PETITIONS  (FR-10)
-- ---------------------------------------------------------------------
CREATE TABLE feedback_petitions (
    report_id    SERIAL          PRIMARY KEY,
    user_id      INTEGER         NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    asset_id     INTEGER         REFERENCES assets(asset_id) ON DELETE SET NULL,
    type         feedback_type   NOT NULL,
    title        VARCHAR(150)    NOT NULL,
    description  TEXT            NOT NULL,
    status       feedback_status NOT NULL DEFAULT 'OPEN',
    created_at   TIMESTAMPTZ     NOT NULL DEFAULT now(),
    CONSTRAINT chk_fault_needs_asset CHECK (type <> 'FAULT_DAMAGE' OR asset_id IS NOT NULL)
);
CREATE INDEX idx_feedback_status ON feedback_petitions (status);

-- ---------------------------------------------------------------------
-- 8) NOTIFICATIONS  (v2.3 — in-app inbox; "e-mail" is simulated, real SMTP is out of scope)
--    Rows are created automatically by trg_reservation_notifications.
--    A row becomes visible in the inbox when deliver_at <= now()
--    (this is how the "1 hour before" reminder works without any scheduler).
-- ---------------------------------------------------------------------
CREATE TABLE notifications (
    notification_id  SERIAL            PRIMARY KEY,
    user_id          INTEGER           NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    reservation_id   INTEGER           REFERENCES reservations(reservation_id) ON DELETE CASCADE,
    type             notification_type NOT NULL,
    recipient_email  VARCHAR(120)      NOT NULL,       -- "To:" address shown in the inbox
    title            VARCHAR(150)      NOT NULL,
    body             TEXT              NOT NULL,
    created_at       TIMESTAMPTZ       NOT NULL DEFAULT now(),
    deliver_at       TIMESTAMPTZ       NOT NULL DEFAULT now(),
    read_at          TIMESTAMPTZ
);
CREATE INDEX idx_notif_inbox ON notifications (user_id, deliver_at DESC);

-- ---------------------------------------------------------------------
-- 9) ASSET_EVENTS  (v2.3 — history log: which asset, when, in which experiment,
--    used / consumed / broken / faulty / restocked). Append-only.
-- ---------------------------------------------------------------------
CREATE TABLE asset_events (
    event_id        SERIAL           PRIMARY KEY,
    asset_id        INTEGER          NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE,
    event_type      asset_event_type NOT NULL,
    quantity        NUMERIC(10,2),                    -- ml or pieces (NULL for status changes)
    reservation_id  INTEGER          REFERENCES reservations(reservation_id) ON DELETE SET NULL,
    user_id         INTEGER          REFERENCES users(user_id) ON DELETE SET NULL,
    note            TEXT,
    created_at      TIMESTAMPTZ      NOT NULL DEFAULT now()
);
CREATE INDEX idx_events_asset ON asset_events (asset_id, created_at DESC);
CREATE INDEX idx_events_res   ON asset_events (reservation_id);

-- =====================================================================
-- BUSINESS-RULE FUNCTIONS & TRIGGERS
-- =====================================================================

-- BR-03: available = current_stock − qty requested in other overlapping
--        APPROVED / CHECKED_IN / REPORTED reservations.
--        A session and its own student reservations are not counted against each other (BR-06).
--        Python's Asset.is_available() can call:  SELECT fn_available_qty(asset, start, end, res, session)
CREATE OR REPLACE FUNCTION fn_available_qty(p_asset_id INT, p_start TIMESTAMPTZ, p_end TIMESTAMPTZ,
                                 p_res_id INT DEFAULT NULL, p_session_id INT DEFAULT NULL)
RETURNS NUMERIC AS $$
    SELECT a.current_stock - COALESCE((
        SELECT SUM(oi.requested_qty)
        FROM reservation_items oi
        JOIN reservations o ON o.reservation_id = oi.reservation_id
        WHERE oi.asset_id = p_asset_id
          AND o.reservation_id IS DISTINCT FROM p_res_id
          AND o.status IN ('APPROVED', 'CHECKED_IN', 'REPORTED')
          AND o.start_time < p_end AND o.end_time > p_start          -- BR-01 half-open overlap
          AND o.reservation_id IS DISTINCT FROM p_session_id         -- my session's benches
          AND (p_res_id IS NULL OR o.session_id IS DISTINCT FROM p_res_id)  -- my students
    ), 0)
    FROM assets a WHERE a.asset_id = p_asset_id;
$$ LANGUAGE sql STABLE;

-- One item check used at item insert AND again at approval time (BR-06).
CREATE OR REPLACE FUNCTION fn_check_item_availability(p_res_id INT, p_asset_id INT, p_qty NUMERIC,
                                           p_start TIMESTAMPTZ, p_end TIMESTAMPTZ, p_session_id INT)
RETURNS void AS $$
DECLARE
    a assets%ROWTYPE;
    v_avail NUMERIC;
BEGIN
    SELECT * INTO a FROM assets WHERE asset_id = p_asset_id;

    IF a.status <> 'ACTIVE' THEN                                       -- FR-04 / BR-03
        RAISE EXCEPTION 'Asset "%" cannot be reserved (status %)', a.name, a.status;
    END IF;
    IF a.unit = 'PIECE' AND p_qty <> trunc(p_qty) THEN                  -- BR-04
        RAISE EXCEPTION 'Asset "%" is counted in whole pieces', a.name;
    END IF;

    v_avail := fn_available_qty(p_asset_id, p_start, p_end, p_res_id, p_session_id);
    IF p_qty > v_avail THEN
        IF a.category = 'DEVICE' THEN                                   -- BR-01 / FR-05 / FR-11
            RAISE EXCEPTION 'Time conflict: "%" is already reserved in this time range', a.name;
        ELSE                                                            -- BR-03 overbooking
            RAISE EXCEPTION 'Insufficient stock for "%": requested %, available % %',
                            a.name, p_qty, v_avail, a.unit;
        END IF;
    END IF;
END;
$$ LANGUAGE plpgsql;

-- Item trigger: availability check while the reservation is still being planned.
CREATE OR REPLACE FUNCTION trg_fn_item_rules() RETURNS trigger AS $$
DECLARE r reservations%ROWTYPE;
BEGIN
    SELECT * INTO r FROM reservations WHERE reservation_id = NEW.reservation_id;

    IF TG_OP = 'INSERT' OR NEW.requested_qty <> OLD.requested_qty OR NEW.asset_id <> OLD.asset_id THEN
        IF r.status NOT IN ('PENDING_APPROVAL', 'APPROVED') THEN
            RAISE EXCEPTION 'Items can only be changed before Check-In (status %)', r.status;
        END IF;
        PERFORM fn_check_item_availability(r.reservation_id, NEW.asset_id, NEW.requested_qty,
                                           r.start_time, r.end_time, r.session_id);
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_item_rules
BEFORE INSERT OR UPDATE ON reservation_items
FOR EACH ROW EXECUTE FUNCTION trg_fn_item_rules();

-- Reservation trigger: roles, sessions, approval and status transitions.
CREATE OR REPLACE FUNCTION trg_fn_reservation_rules() RETURNS trigger AS $$
DECLARE
    v_role      role;
    v_appr_role role;
    v_class     SMALLINT;
    s           reservations%ROWTYPE;   -- the lab session (if any)
    it          RECORD;
BEGIN
    SELECT u.role INTO v_role FROM users u WHERE u.user_id = NEW.user_id;

    IF NEW.session_id IS NOT NULL THEN
        SELECT * INTO s FROM reservations WHERE reservation_id = NEW.session_id;
    END IF;

    -- ---- FR-06 / BR-06: who may create what ----------------------------------
    IF NEW.session_id IS NULL AND NEW.purpose = 'COURSE' AND v_role <> 'INSTRUCTOR' THEN
        RAISE EXCEPTION 'Only instructors can create lab sessions (COURSE)';
    END IF;
    IF v_role = 'UNDERGRAD' THEN
        IF NEW.session_id IS NULL THEN
            RAISE EXCEPTION 'Undergraduates can only reserve inside an instructor-led lab session';
        END IF;
        NEW.purpose := 'COURSE';
    END IF;
    IF NEW.session_id IS NOT NULL THEN
        IF s.session_id IS NOT NULL OR s.purpose <> 'COURSE' THEN
            RAISE EXCEPTION 'session_id must point to a lab session (COURSE reservation)';
        END IF;
        IF TG_OP = 'INSERT' AND s.status NOT IN ('APPROVED', 'CHECKED_IN') THEN
            RAISE EXCEPTION 'Lab session #% is not open for joining (status %)', s.reservation_id, s.status;
        END IF;
        IF NEW.start_time < s.start_time OR NEW.end_time > s.end_time THEN
            RAISE EXCEPTION 'Reservation must lie within the session time range';
        END IF;
        -- v2.3: a session for "2nd year" accepts only 2nd-year undergraduates
        IF TG_OP = 'INSERT' AND v_role = 'UNDERGRAD' AND s.target_class_year IS NOT NULL THEN
            SELECT u.class_year INTO v_class FROM users u WHERE u.user_id = NEW.user_id;
            IF v_class IS NOT NULL AND v_class <> s.target_class_year THEN
                RAISE EXCEPTION 'This lab session is for class year % students (you are class year %)',
                                s.target_class_year, v_class;
            END IF;
        END IF;
    END IF;

    -- ---- Initial status --------------------------------------------------------
    IF TG_OP = 'INSERT' THEN
        IF v_role = 'UNDERGRAD' THEN
            NEW.status := 'PENDING_APPROVAL';
            NEW.approved_by := NULL;
        ELSIF NEW.status = 'PENDING_APPROVAL' THEN
            NEW.status := 'APPROVED';                   -- GRAD / INSTRUCTOR: direct
        END IF;
        RETURN NEW;
    END IF;

    -- ---- UPDATE: approver ------------------------------------------------------
    IF NEW.approved_by IS NOT NULL THEN
        SELECT u.role INTO v_appr_role FROM users u WHERE u.user_id = NEW.approved_by;
        IF v_appr_role <> 'INSTRUCTOR' THEN
            RAISE EXCEPTION 'approved_by must be an INSTRUCTOR (got %)', v_appr_role;
        END IF;
        IF NEW.session_id IS NOT NULL AND NEW.approved_by <> s.user_id THEN
            RAISE EXCEPTION 'Only the session''s instructor can approve this request';
        END IF;
    END IF;

    IF NEW.status = OLD.status THEN
        RETURN NEW;
    END IF;

    -- ---- UPDATE: allowed status transitions (BR-02, BR-07) --------------------
    IF NOT (
        (OLD.status = 'PENDING_APPROVAL' AND NEW.status IN ('APPROVED', 'REJECTED', 'CANCELLED')) OR
        (OLD.status = 'APPROVED'         AND NEW.status IN ('CHECKED_IN', 'CANCELLED'))           OR
        (OLD.status = 'CHECKED_IN'       AND NEW.status IN ('REPORTED', 'COMPLETED', 'CANCELLED')) OR
        (OLD.status = 'REPORTED'         AND NEW.status = 'COMPLETED')
    ) THEN
        RAISE EXCEPTION 'Invalid status transition % -> %', OLD.status, NEW.status;
    END IF;

    IF OLD.status = 'PENDING_APPROVAL' AND NEW.status IN ('APPROVED', 'REJECTED')
       AND NEW.approved_by IS NULL THEN
        RAISE EXCEPTION 'Approve / reject needs approved_by (the session instructor)';
    END IF;

    -- BR-06: conflict and stock checks run again at approval time
    IF NEW.status = 'APPROVED' THEN
        FOR it IN SELECT asset_id, requested_qty FROM reservation_items
                  WHERE reservation_id = NEW.reservation_id LOOP
            PERFORM fn_check_item_availability(NEW.reservation_id, it.asset_id, it.requested_qty,
                                               NEW.start_time, NEW.end_time, NEW.session_id);
        END LOOP;
    END IF;

    -- BR-02 / FR-07: a student can check in only after the instructor opened the session
    IF NEW.status = 'CHECKED_IN' AND NEW.session_id IS NOT NULL AND s.status <> 'CHECKED_IN' THEN
        RAISE EXCEPTION 'The instructor has not opened (checked in) the session yet';
    END IF;

    -- BR-07: REPORTED only for session members; their COMPLETED comes from the
    --        instructor's combined confirmation, which completes the session itself.
    IF NEW.status = 'REPORTED' AND NEW.session_id IS NULL THEN
        RAISE EXCEPTION 'Reservations without a session are checked out directly (COMPLETED)';
    END IF;
    IF NEW.status = 'COMPLETED' AND NEW.session_id IS NOT NULL
       AND OLD.status <> 'REPORTED' THEN
        RAISE EXCEPTION 'A session member must report before the combined Check-Out';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_reservation_rules
BEFORE INSERT OR UPDATE ON reservations
FOR EACH ROW EXECUTE FUNCTION trg_fn_reservation_rules();

-- v2.3: inbox notifications for lab-session members
--   join request  -> REQUEST_RECEIVED (student) + JOIN_REQUEST (instructor)
--   approved      -> REGISTRATION_CONFIRMED + SESSION_REMINDER (visible 1 hour before start)
--   rejected      -> REQUEST_REJECTED
--   cancelled     -> the not-yet-visible reminder is removed
-- v2.5: also research / thesis bookings (no lab session, GRAD or INSTRUCTOR)
--   booked (APPROVED) -> REGISTRATION_CONFIRMED "Your booking is confirmed"
--                        + SESSION_REMINDER (visible 1 hour before start)
--   cancelled         -> the not-yet-visible reminder is removed
CREATE OR REPLACE FUNCTION trg_fn_reservation_notifications() RETURNS trigger AS $$
DECLARE
    u      users%ROWTYPE;          -- student / booking owner
    ins    users%ROWTYPE;          -- session instructor
    s      reservations%ROWTYPE;   -- lab session
    v_exp  TEXT;
    v_when TEXT;
    v_room TEXT;
    v_info TEXT;
    v_new  BOOLEAN;                -- v2.5: booking has just become APPROVED
BEGIN
    -- -----------------------------------------------------------------
    -- v2.5: research / thesis booking without a lab session
    -- -----------------------------------------------------------------
    IF NEW.session_id IS NULL THEN
        IF NEW.purpose NOT IN ('RESEARCH', 'THESIS') THEN
            RETURN NULL;           -- the instructor's own lab session: no message
        END IF;
        SELECT * INTO u FROM users WHERE user_id = NEW.user_id;
        SELECT name INTO v_exp FROM experiment_templates WHERE template_id = NEW.template_id;
        v_when := to_char(NEW.start_time AT TIME ZONE 'Europe/Istanbul', 'DD.MM.YYYY HH24:MI') || '-'
               || to_char(NEW.end_time   AT TIME ZONE 'Europe/Istanbul', 'HH24:MI');
        v_info := format(E'Experiment: %s\nPurpose: %s\nDate / time: %s\nBooking no: #%s',
                         v_exp, initcap(NEW.purpose::text), v_when, NEW.reservation_id);

        IF TG_OP = 'INSERT' THEN
            v_new := NEW.status = 'APPROVED';
        ELSE
            v_new := NEW.status = 'APPROVED' AND OLD.status IS DISTINCT FROM 'APPROVED';
        END IF;

        IF v_new AND NEW.end_time > now() THEN
            INSERT INTO notifications (user_id, reservation_id, type, recipient_email, title, body)
            VALUES (u.user_id, NEW.reservation_id, 'REGISTRATION_CONFIRMED', u.email,
                    'Your booking is confirmed',
                    format(E'Dear %s,\n\nYour booking below is confirmed.\n\n%s' ||
                           E'\n\nPlease check in with the QR code of your device or bench when it starts.\n\nSmart Lab',
                           u.full_name, v_info));
            IF NEW.start_time > now() THEN
                INSERT INTO notifications (user_id, reservation_id, type, recipient_email, title, body, deliver_at)
                VALUES (u.user_id, NEW.reservation_id, 'SESSION_REMINDER', u.email,
                        'Reminder: your booking starts in 1 hour',
                        format(E'Dear %s,\n\nThis is a reminder that your booking starts in 1 hour.\n\n%s\n\nSmart Lab',
                               u.full_name, v_info),
                        GREATEST(now(), NEW.start_time - INTERVAL '1 hour'));
            END IF;
        ELSIF TG_OP = 'UPDATE' AND NEW.status = 'CANCELLED' AND OLD.status IS DISTINCT FROM 'CANCELLED' THEN
            DELETE FROM notifications
            WHERE reservation_id = NEW.reservation_id AND type = 'SESSION_REMINDER' AND deliver_at > now();
        END IF;
        RETURN NULL;
    END IF;

    -- -----------------------------------------------------------------
    -- lab-session members (unchanged since v2.3)
    -- -----------------------------------------------------------------
    SELECT * INTO u   FROM users WHERE user_id = NEW.user_id;
    SELECT * INTO s   FROM reservations WHERE reservation_id = NEW.session_id;
    SELECT * INTO ins FROM users WHERE user_id = s.user_id;
    SELECT name INTO v_exp FROM experiment_templates WHERE template_id = s.template_id;
    v_when := to_char(NEW.start_time AT TIME ZONE 'Europe/Istanbul', 'DD.MM.YYYY HH24:MI') || '-'
           || to_char(NEW.end_time   AT TIME ZONE 'Europe/Istanbul', 'HH24:MI');
    v_room := COALESCE(s.room, 'room to be announced');
    v_info := format(E'Experiment: %s\nDate / time: %s\nRoom: %s\nInstructor: %s',
                     v_exp, v_when, v_room, ins.full_name);

    IF TG_OP = 'INSERT' AND NEW.status = 'PENDING_APPROVAL' THEN
        INSERT INTO notifications (user_id, reservation_id, type, recipient_email, title, body)
        VALUES (u.user_id, NEW.reservation_id, 'REQUEST_RECEIVED', u.email,
                'Your lab session request has been received',
                format(E'Dear %s,\n\nYour request to join the lab session below has been received ' ||
                       E'and is waiting for the instructor''s approval.\n\n%s\n\nSmart Lab',
                       u.full_name, v_info));
        INSERT INTO notifications (user_id, reservation_id, type, recipient_email, title, body)
        VALUES (ins.user_id, NEW.reservation_id, 'JOIN_REQUEST', ins.email,
                format('New join request: %s', u.full_name),
                format(E'Dear %s,\n\n%s (%s) asked to join your lab session.\n\n%s\n\n' ||
                       E'Please approve or reject it in the approval panel.\n\nSmart Lab',
                       ins.full_name, u.full_name, u.school_no, v_info));

    ELSIF TG_OP = 'UPDATE' AND NEW.status IS DISTINCT FROM OLD.status THEN
        IF NEW.status = 'APPROVED' THEN
            INSERT INTO notifications (user_id, reservation_id, type, recipient_email, title, body)
            VALUES (u.user_id, NEW.reservation_id, 'REGISTRATION_CONFIRMED', u.email,
                    'Your registration was successful',
                    format(E'Dear %s,\n\nYour registration for the lab session below was approved.\n\n%s' ||
                           E'\n\nPlease check in with the QR code of your bench when the session starts.\n\nSmart Lab',
                           u.full_name, v_info));
            INSERT INTO notifications (user_id, reservation_id, type, recipient_email, title, body, deliver_at)
            VALUES (u.user_id, NEW.reservation_id, 'SESSION_REMINDER', u.email,
                    'Reminder: your lab session starts in 1 hour',
                    format(E'Dear %s,\n\nThis is a reminder that your lab session starts in 1 hour.\n\n%s\n\nSmart Lab',
                           u.full_name, v_info),
                    GREATEST(now(), NEW.start_time - INTERVAL '1 hour'));
        ELSIF NEW.status = 'REJECTED' THEN
            INSERT INTO notifications (user_id, reservation_id, type, recipient_email, title, body)
            VALUES (u.user_id, NEW.reservation_id, 'REQUEST_REJECTED', u.email,
                    'Your lab session request was not approved',
                    format(E'Dear %s,\n\nUnfortunately your request for the lab session below was not approved.' ||
                           E'\n\n%s\n\nSmart Lab', u.full_name, v_info));
        ELSIF NEW.status = 'CANCELLED' THEN
            DELETE FROM notifications
            WHERE reservation_id = NEW.reservation_id AND type = 'SESSION_REMINDER' AND deliver_at > now();
        END IF;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_reservation_notifications
AFTER INSERT OR UPDATE OF status ON reservations
FOR EACH ROW EXECUTE FUNCTION trg_fn_reservation_notifications();

-- v2.3: asset history — Lab Admin status changes and restocks are logged automatically.
--       (Stock DEcreases come from Check-Out and are logged by fn_log_checkout_events.)
CREATE OR REPLACE FUNCTION trg_fn_asset_events() RETURNS trigger AS $$
BEGIN
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        INSERT INTO asset_events (asset_id, event_type, note)
        VALUES (NEW.asset_id, 'STATUS_CHANGED', format('%s -> %s', OLD.status, NEW.status));
    END IF;
    IF NEW.current_stock > OLD.current_stock THEN
        INSERT INTO asset_events (asset_id, event_type, quantity, note)
        VALUES (NEW.asset_id, 'RESTOCKED', NEW.current_stock - OLD.current_stock,
                format('Stock %s -> %s %s', OLD.current_stock, NEW.current_stock, NEW.unit));
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_asset_events
AFTER UPDATE OF status, current_stock ON assets
FOR EACH ROW EXECUTE FUNCTION trg_fn_asset_events();

-- v2.3: write USED / CONSUMED / BROKEN history rows for the reported items of the
--       given reservations (called by database.finalize_checkout, also used by the seed).
CREATE OR REPLACE FUNCTION fn_log_checkout_events(p_reservation_ids INT[]) RETURNS INTEGER AS $$
DECLARE n INTEGER;
BEGIN
    INSERT INTO asset_events (asset_id, event_type, quantity, reservation_id, user_id, note, created_at)
    SELECT i.asset_id,
           CASE WHEN a.category = 'CHEMICAL' THEN 'CONSUMED' ELSE 'USED' END::asset_event_type,
           i.used_qty, r.reservation_id, r.user_id, t.name, COALESCE(i.reported_at, now())
    FROM reservation_items i
    JOIN reservations r         ON r.reservation_id = i.reservation_id
    JOIN assets a               ON a.asset_id = i.asset_id
    JOIN experiment_templates t ON t.template_id = r.template_id
    WHERE i.reservation_id = ANY(p_reservation_ids) AND i.used_qty > 0
    UNION ALL
    SELECT i.asset_id, 'BROKEN', i.damaged_qty, r.reservation_id, r.user_id, t.name,
           COALESCE(i.reported_at, now())
    FROM reservation_items i
    JOIN reservations r         ON r.reservation_id = i.reservation_id
    JOIN experiment_templates t ON t.template_id = r.template_id
    WHERE i.reservation_id = ANY(p_reservation_ids) AND i.damaged_qty > 0;
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n;
END;
$$ LANGUAGE plpgsql;

-- =====================================================================
-- VIEWS
-- =====================================================================

-- FR-09 / BR-05: data behind the Observer "Order / Restock Required" panel
CREATE VIEW v_stock_alerts AS
SELECT asset_id, name, category, 'LOW_STOCK' AS alert_type,
       format('Stock %s %s (threshold %s)', current_stock, unit, critical_threshold) AS message
FROM assets
WHERE category IN ('GLASSWARE', 'CHEMICAL') AND current_stock <= critical_threshold
UNION ALL
SELECT asset_id, name, category, 'BREAKAGE',
       format('%s broken (threshold %s)', breakage_count, breakage_threshold)
FROM assets
WHERE category = 'GLASSWARE' AND breakage_count >= breakage_threshold
UNION ALL
SELECT asset_id, name, category, 'OUT_OF_SERVICE', format('Status: %s', status)
FROM assets
WHERE status <> 'ACTIVE';

-- FR-02: visual inventory cards
CREATE VIEW v_inventory_catalog AS
SELECT a.*,
       (a.category <> 'DEVICE' AND a.current_stock <= a.critical_threshold) AS is_low_stock,
       ROUND(a.breakage_count::numeric / a.breakage_threshold, 2)            AS fragility_index
FROM assets a;

-- FR-06: instructor approval list (filter by instructor_id in the UI)
-- v2.3: lab session history — when, where, which instructor, which experiment, for which class
CREATE VIEW v_session_history AS
SELECT s.reservation_id                                               AS session_id,
       (s.start_time AT TIME ZONE 'Europe/Istanbul')::date            AS session_date,
       to_char(s.start_time AT TIME ZONE 'Europe/Istanbul', 'HH24:MI') AS start_hhmm,
       to_char(s.end_time   AT TIME ZONE 'Europe/Istanbul', 'HH24:MI') AS end_hhmm,
       s.start_time, s.end_time, s.status, s.room, s.target_group, s.target_class_year,
       s.user_id   AS instructor_id, i.full_name AS instructor,
       s.template_id, t.name AS experiment, t.category AS experiment_category,
       (SELECT count(*) FROM reservations m
         WHERE m.session_id = s.reservation_id
           AND m.status NOT IN ('REJECTED', 'CANCELLED'))              AS registered_students,
       (SELECT count(*) FROM reservations m
         WHERE m.session_id = s.reservation_id AND m.status = 'COMPLETED') AS completed_students
FROM reservations s
JOIN users i                ON i.user_id = s.user_id
JOIN experiment_templates t ON t.template_id = s.template_id
WHERE s.purpose = 'COURSE' AND s.session_id IS NULL;

CREATE VIEW v_pending_approvals AS
SELECT r.reservation_id, s.user_id AS instructor_id, s.reservation_id AS session_id,
       u.full_name AS student, u.school_no, t.name AS template,
       r.start_time, r.end_time,
       (SELECT string_agg(a.name, ', ') FROM reservation_items i JOIN assets a USING (asset_id)
         WHERE i.reservation_id = r.reservation_id AND a.category = 'DEVICE') AS bench_devices
FROM reservations r
JOIN reservations s          ON s.reservation_id = r.session_id
JOIN users u                 ON u.user_id = r.user_id
JOIN experiment_templates t  ON t.template_id = r.template_id
WHERE r.status = 'PENDING_APPROVAL'
ORDER BY r.start_time;

-- =====================================================================
-- SEED DATA  (persona & scenario from Report Section 4.5)
-- Every seed user's password is: 1234  (stored as its SHA-256 hash, never as plain text)
-- =====================================================================
INSERT INTO users (full_name, school_no, email, role, department, password_hash, phone, class_year, semester) VALUES
 ('Ayşe Yılmaz',        '220101001', 'ayse.yilmaz@example.edu',  'UNDERGRAD',  'Chemical Engineering', encode(sha256('1234'), 'hex'), '0555 000 0001', 3, 'FALL'),
 ('Can Arslan',         '220101002', 'can.arslan@example.edu',   'UNDERGRAD',  'Chemical Engineering', encode(sha256('1234'), 'hex'), NULL,            3, 'FALL'),
 ('Zeynep Demir',       'GR2401005', 'zeynep.demir@example.edu', 'GRAD',       'Chemistry',            encode(sha256('1234'), 'hex'), NULL,            NULL, NULL),
 ('Prof. Dr. Elif Kaya','IN0001',    'elif.kaya@example.edu',    'INSTRUCTOR', 'Chemistry',            encode(sha256('1234'), 'hex'), NULL,            NULL, NULL),
 ('Dr. Ali Şahin',      'IN0002',    'ali.sahin@example.edu',    'INSTRUCTOR', 'Chemistry',            encode(sha256('1234'), 'hex'), NULL,            NULL, NULL),
 ('Mehmet Öztürk',      'LA0001',    'mehmet.ozturk@example.edu','LAB_ADMIN',  'Chemistry',            encode(sha256('1234'), 'hex'), NULL,            NULL, NULL),
 ('Deniz Kara',         '230101007', 'deniz.kara@example.edu',   'UNDERGRAD',  'Chemistry',            encode(sha256('1234'), 'hex'), NULL,            2, 'FALL');

INSERT INTO assets (name, brand, serial_no, category, unit, current_stock, critical_threshold,
                    breakage_count, breakage_threshold, status) VALUES
 -- lab benches (DEVICE)                                                       ids 1-6
 ('Lab Bench 1', NULL, 'BNC-01', 'DEVICE', 'PIECE', 1, 0, 0, 5, 'ACTIVE'),
 ('Lab Bench 2', NULL, 'BNC-02', 'DEVICE', 'PIECE', 1, 0, 0, 5, 'ACTIVE'),
 ('Lab Bench 3', NULL, 'BNC-03', 'DEVICE', 'PIECE', 1, 0, 0, 5, 'ACTIVE'),
 ('Lab Bench 4', NULL, 'BNC-04', 'DEVICE', 'PIECE', 1, 0, 0, 5, 'ACTIVE'),
 ('Lab Bench 5', NULL, 'BNC-05', 'DEVICE', 'PIECE', 1, 0, 0, 5, 'ACTIVE'),
 ('Lab Bench 6', NULL, 'BNC-06', 'DEVICE', 'PIECE', 1, 0, 0, 5, 'ACTIVE'),
 -- devices                                                                    ids 7-11
 ('Analytical Balance',      'Sartorius',      'DEV-BAL-001', 'DEVICE', 'PIECE', 1, 0, 0, 5, 'ACTIVE'),
 ('pH Meter',                'Mettler Toledo', 'DEV-PHM-001', 'DEVICE', 'PIECE', 1, 0, 0, 5, 'ACTIVE'),
 ('UV-Vis Spectrophotometer','Shimadzu',       'DEV-UVV-001', 'DEVICE', 'PIECE', 1, 0, 0, 5, 'ACTIVE'),
 ('Magnetic Stirrer',        'IKA',            'DEV-MST-001', 'DEVICE', 'PIECE', 1, 0, 0, 5, 'ACTIVE'),
 ('Rotary Evaporator',       'Heidolph',       'DEV-ROT-001', 'DEVICE', 'PIECE', 1, 0, 0, 5, 'MAINTENANCE'),
 -- glassware                                                                  ids 12-16
 ('Burette 50 ml',           'Isolab', 'GLS-BUR-50',  'GLASSWARE', 'PIECE', 20,  5, 2, 6, 'ACTIVE'),
 ('Erlenmeyer Flask 250 ml', 'Duran',  'GLS-ERL-250', 'GLASSWARE', 'PIECE', 40, 10, 4, 8, 'ACTIVE'),
 ('Beaker 100 ml',           'Duran',  'GLS-BKR-100', 'GLASSWARE', 'PIECE',  6,  8, 7, 8, 'ACTIVE'),
 ('Volumetric Flask 100 ml', 'Isolab', 'GLS-VOL-100', 'GLASSWARE', 'PIECE', 15,  5, 1, 5, 'ACTIVE'),
 ('Reflux Condenser',        'Duran',  'GLS-CND-001', 'GLASSWARE', 'PIECE',  8,  3, 5, 5, 'ACTIVE'),
 -- chemicals (HCl matches US-04: threshold 300 ml, stock 320 ml)              ids 17-22
 ('Hydrochloric Acid 0.1 M', 'Merck',         'CHM-HCL-01',  'CHEMICAL', 'ML', 320,  300, 0, 5, 'ACTIVE'),
 ('Sodium Hydroxide 0.1 M',  'Sigma-Aldrich', 'CHM-NAOH-01', 'CHEMICAL', 'ML', 1500, 500, 0, 5, 'ACTIVE'),
 ('Phenolphthalein Solution','Merck',         'CHM-PHP-01',  'CHEMICAL', 'ML', 250,   50, 0, 5, 'ACTIVE'),
 ('Salicylic Acid Solution', 'Sigma-Aldrich', 'CHM-SAL-01',  'CHEMICAL', 'ML', 1000, 200, 0, 5, 'ACTIVE'),
 ('Acetic Anhydride',        'Merck',         'CHM-ACA-01',  'CHEMICAL', 'ML', 800,  150, 0, 5, 'ACTIVE'),
 ('Ethyl Acetate',           'Merck',         'CHM-ETA-01',  'CHEMICAL', 'ML', 2000, 300, 0, 5, 'ACTIVE');

-- v2.1: extra assets used by experiment templates 7–18 (ids 23-45; ids 1-22 unchanged)
INSERT INTO assets (name, brand, serial_no, category, unit, current_stock, critical_threshold,
                    breakage_count, breakage_threshold, status) VALUES
 -- devices                                                                    ids 23-26
 ('Hot Plate',                    'IKA',           'DEV-HPL-001', 'DEVICE',    'PIECE', 1, 0, 0, 5, 'ACTIVE'),
 ('Melting Point Apparatus',      'Stuart',        'DEV-MPA-001', 'DEVICE',    'PIECE', 1, 0, 0, 5, 'ACTIVE'),
 ('Conductivity Meter',           'Hanna',         'DEV-CON-001', 'DEVICE',    'PIECE', 1, 0, 0, 5, 'ACTIVE'),
 ('Centrifuge',                   'Hettich',       'DEV-CEN-001', 'DEVICE',    'PIECE', 1, 0, 0, 5, 'ACTIVE'),
 -- glassware                                                                  ids 27-34
 ('Thermometer (-10 to 110 °C)',  'Isolab',        'GLS-THM-001', 'GLASSWARE', 'PIECE', 12, 4, 1, 4, 'ACTIVE'),
 ('Glass Funnel 75 mm',           'Isolab',        'GLS-FUN-75',  'GLASSWARE', 'PIECE', 15, 4, 0, 5, 'ACTIVE'),
 ('Büchner Funnel',               'Duran',         'GLS-BUC-001', 'GLASSWARE', 'PIECE',  6, 2, 0, 3, 'ACTIVE'),
 ('Test Tube',                    'Isolab',        'GLS-TTB-001', 'GLASSWARE', 'PIECE', 100, 20, 3, 15, 'ACTIVE'),
 ('Watch Glass',                  'Isolab',        'GLS-WGL-001', 'GLASSWARE', 'PIECE', 20, 5, 0, 5, 'ACTIVE'),
 ('Graduated Cylinder 100 ml',    'Duran',         'GLS-CYL-100', 'GLASSWARE', 'PIECE', 15, 4, 1, 5, 'ACTIVE'),
 ('Volumetric Pipette 10 ml',     'Isolab',        'GLS-PIP-10',  'GLASSWARE', 'PIECE', 25, 6, 2, 6, 'ACTIVE'),
 ('Round-Bottom Flask 250 ml',    'Duran',         'GLS-RBF-250', 'GLASSWARE', 'PIECE', 10, 3, 0, 4, 'ACTIVE'),
 -- chemicals                                                                  ids 35-45
 ('Potassium Permanganate 0.02 M','Merck',         'CHM-KMN-01',  'CHEMICAL',  'ML', 1000, 200, 0, 5, 'ACTIVE'),
 ('Oxalic Acid 0.05 M',           'Sigma-Aldrich', 'CHM-OXA-01',  'CHEMICAL',  'ML', 800,  150, 0, 5, 'ACTIVE'),
 ('Sulfuric Acid 1 M',            'Merck',         'CHM-H2SO4-01','CHEMICAL',  'ML', 1000, 200, 0, 5, 'ACTIVE'),
 ('Ethanol 96%',                  'Merck',         'CHM-ETH-01',  'CHEMICAL',  'ML', 2500, 400, 0, 5, 'ACTIVE'),
 ('n-Hexane',                     'Sigma-Aldrich', 'CHM-HEX-01',  'CHEMICAL',  'ML', 1000, 150, 0, 5, 'ACTIVE'),
 ('Potassium Chloride 0.1 M',     'Merck',         'CHM-KCL-01',  'CHEMICAL',  'ML', 1500, 300, 0, 5, 'ACTIVE'),
 ('Silver Nitrate 0.1 M',         'Sigma-Aldrich', 'CHM-AGN-01',  'CHEMICAL',  'ML', 300,  100, 0, 5, 'ACTIVE'),
 ('Sodium Chloride 0.1 M',        'Merck',         'CHM-NACL-01', 'CHEMICAL',  'ML', 1500, 300, 0, 5, 'ACTIVE'),
 ('Sodium Thiosulfate 0.1 M',     'Merck',         'CHM-THI-01',  'CHEMICAL',  'ML', 1000, 200, 0, 5, 'ACTIVE'),
 ('Starch Indicator 1%',          'Merck',         'CHM-STA-01',  'CHEMICAL',  'ML', 200,  40,  0, 5, 'ACTIVE'),
 ('Copper(II) Sulfate 0.5 M',     'Sigma-Aldrich', 'CHM-CUS-01',  'CHEMICAL',  'ML', 1200, 200, 0, 5, 'ACTIVE');

INSERT INTO experiment_templates (name, category, default_materials) VALUES
 ('Acid–Base Titration', 'Analytical', '[
    {"serial_no":"GLS-BUR-50","qty":1},{"serial_no":"GLS-ERL-250","qty":3},
    {"serial_no":"CHM-HCL-01","qty":50},{"serial_no":"CHM-NAOH-01","qty":60},
    {"serial_no":"CHM-PHP-01","qty":2}]'),
 ('Organic Synthesis (Aspirin)', 'Organic', '[
    {"serial_no":"GLS-VOL-100","qty":1},{"serial_no":"GLS-CND-001","qty":1},
    {"serial_no":"CHM-SAL-01","qty":40},{"serial_no":"CHM-ACA-01","qty":10},
    {"serial_no":"DEV-BAL-001","qty":1}]'),
 ('pH Measurement and Buffer Preparation', 'Physical', '[
    {"serial_no":"GLS-BKR-100","qty":4},{"serial_no":"CHM-HCL-01","qty":20},
    {"serial_no":"CHM-NAOH-01","qty":20},{"serial_no":"DEV-PHM-001","qty":1}]'),
 ('UV-Vis Spectrophotometric Analysis', 'Analytical', '[
    {"serial_no":"GLS-VOL-100","qty":5},{"serial_no":"DEV-UVV-001","qty":1}]'),
 ('Liquid–Liquid Extraction', 'Organic', '[
    {"serial_no":"GLS-ERL-250","qty":2},{"serial_no":"CHM-ETA-01","qty":100},
    {"serial_no":"DEV-ROT-001","qty":1}]'),
 ('Gravimetric Analysis', 'Analytical', '[
    {"serial_no":"GLS-BKR-100","qty":2},{"serial_no":"DEV-BAL-001","qty":1}]'),
 -- v2.1: templates 7–18 (Master Plan asks for 15–20 experiment types)
 ('Redox Titration (Permanganometry)', 'Analytical', '[
    {"serial_no":"GLS-BUR-50","qty":1},{"serial_no":"GLS-ERL-250","qty":3},
    {"serial_no":"GLS-THM-001","qty":1},{"serial_no":"CHM-KMN-01","qty":40},
    {"serial_no":"CHM-OXA-01","qty":30},{"serial_no":"CHM-H2SO4-01","qty":20},
    {"serial_no":"DEV-HPL-001","qty":1}]'),
 ('Precipitation Titration (Mohr Method)', 'Analytical', '[
    {"serial_no":"GLS-BUR-50","qty":1},{"serial_no":"GLS-ERL-250","qty":3},
    {"serial_no":"GLS-PIP-10","qty":1},{"serial_no":"CHM-AGN-01","qty":30},
    {"serial_no":"CHM-NACL-01","qty":30}]'),
 ('Iodometric Titration', 'Analytical', '[
    {"serial_no":"GLS-BUR-50","qty":1},{"serial_no":"GLS-ERL-250","qty":3},
    {"serial_no":"GLS-PIP-10","qty":1},{"serial_no":"CHM-THI-01","qty":40},
    {"serial_no":"CHM-STA-01","qty":2},{"serial_no":"CHM-H2SO4-01","qty":10}]'),
 ('Centrifugation and Precipitate Separation', 'Analytical', '[
    {"serial_no":"GLS-TTB-001","qty":4},{"serial_no":"CHM-CUS-01","qty":10},
    {"serial_no":"CHM-NAOH-01","qty":10},{"serial_no":"DEV-CEN-001","qty":1}]'),
 ('Recrystallization', 'Organic', '[
    {"serial_no":"GLS-BKR-100","qty":2},{"serial_no":"GLS-BUC-001","qty":1},
    {"serial_no":"GLS-WGL-001","qty":1},{"serial_no":"CHM-ETH-01","qty":50},
    {"serial_no":"DEV-HPL-001","qty":1}]'),
 ('Thin-Layer Chromatography (TLC)', 'Organic', '[
    {"serial_no":"GLS-TTB-001","qty":4},{"serial_no":"GLS-WGL-001","qty":1},
    {"serial_no":"CHM-HEX-01","qty":20},{"serial_no":"CHM-ETA-01","qty":10}]'),
 ('Simple Distillation', 'Organic', '[
    {"serial_no":"GLS-RBF-250","qty":1},{"serial_no":"GLS-CND-001","qty":1},
    {"serial_no":"GLS-THM-001","qty":1},{"serial_no":"GLS-CYL-100","qty":1},
    {"serial_no":"CHM-ETH-01","qty":100},{"serial_no":"DEV-HPL-001","qty":1}]'),
 ('Melting Point Determination', 'Organic', '[
    {"serial_no":"GLS-TTB-001","qty":2},{"serial_no":"GLS-WGL-001","qty":1},
    {"serial_no":"DEV-MPA-001","qty":1}]'),
 ('Conductivity Measurement of Electrolytes', 'Physical', '[
    {"serial_no":"GLS-BKR-100","qty":3},{"serial_no":"GLS-CYL-100","qty":1},
    {"serial_no":"CHM-KCL-01","qty":100},{"serial_no":"DEV-CON-001","qty":1}]'),
 ('Heat of Neutralization (Calorimetry)', 'Physical', '[
    {"serial_no":"GLS-BKR-100","qty":2},{"serial_no":"GLS-THM-001","qty":1},
    {"serial_no":"GLS-CYL-100","qty":1},{"serial_no":"CHM-HCL-01","qty":50},
    {"serial_no":"CHM-NAOH-01","qty":50}]'),
 ('Density Determination of Solutions', 'Physical', '[
    {"serial_no":"GLS-PIP-10","qty":1},{"serial_no":"GLS-BKR-100","qty":2},
    {"serial_no":"CHM-NACL-01","qty":50},{"serial_no":"DEV-BAL-001","qty":1}]'),
 ('Crystallization of Copper(II) Sulfate', 'Inorganic', '[
    {"serial_no":"GLS-BKR-100","qty":2},{"serial_no":"GLS-FUN-75","qty":1},
    {"serial_no":"GLS-WGL-001","qty":1},{"serial_no":"CHM-CUS-01","qty":100},
    {"serial_no":"DEV-HPL-001","qty":1}]');

-- #1  Prof. Kaya's lab session, Thursday 14:00–16:00, Lab Benches 1–6 (-> APPROVED)
INSERT INTO reservations (user_id, template_id, purpose, start_time, end_time, room, target_group, target_class_year)
VALUES (4, 1, 'COURSE', '2026-11-26 14:00+03', '2026-11-26 16:00+03',
        'Chemistry Lab A (Z-12)', 'Chemical Engineering 3rd year, Fall', 3);
INSERT INTO reservation_items (reservation_id, asset_id, requested_qty)
SELECT 1, asset_id, 1 FROM assets WHERE serial_no LIKE 'BNC-%';

-- #2  Ayşe joins the session at Lab Bench 2 (-> PENDING_APPROVAL), then Prof. Kaya approves
INSERT INTO reservations (user_id, template_id, session_id, purpose, start_time, end_time)
VALUES (1, 1, 1, 'COURSE', '2026-11-26 14:00+03', '2026-11-26 16:00+03');
INSERT INTO reservation_items (reservation_id, asset_id, requested_qty) VALUES
 (2, 2, 1), (2, 12, 1), (2, 13, 3), (2, 17, 50), (2, 18, 60), (2, 19, 2);
UPDATE reservations SET status = 'APPROVED', approved_by = 4 WHERE reservation_id = 2;

-- #3  Can joins the same session at Lab Bench 3 (still waiting for approval)
INSERT INTO reservations (user_id, template_id, session_id, purpose, start_time, end_time)
VALUES (2, 1, 1, 'COURSE', '2026-11-26 14:00+03', '2026-11-26 16:00+03');
INSERT INTO reservation_items (reservation_id, asset_id, requested_qty) VALUES
 (3, 3, 1), (3, 12, 1), (3, 13, 3), (3, 17, 50), (3, 18, 60), (3, 19, 2);

-- #4  Zeynep (GRAD) books the UV-Vis for her thesis 14:00–16:00 (US-02 baseline)
INSERT INTO reservations (user_id, template_id, purpose, start_time, end_time)
VALUES (3, 4, 'THESIS', '2026-11-26 14:00+03', '2026-11-26 16:00+03');
INSERT INTO reservation_items (reservation_id, asset_id, requested_qty) VALUES (4, 9, 1), (4, 15, 5);

-- #5  Zeynep's finished research run last week (direct Check-Out, no session)
INSERT INTO reservations (user_id, template_id, purpose, start_time, end_time)
VALUES (3, 2, 'RESEARCH', '2026-11-20 13:00+03', '2026-11-20 15:00+03');
INSERT INTO reservation_items (reservation_id, asset_id, requested_qty) VALUES
 (5, 15, 1), (5, 16, 1), (5, 20, 40), (5, 21, 10), (5, 7, 1);
UPDATE reservations SET status = 'CHECKED_IN' WHERE reservation_id = 5;
UPDATE reservation_items SET used_qty = requested_qty, reported_at = '2026-11-20 15:00+03' WHERE reservation_id = 5;
UPDATE reservation_items SET used_qty = 38 WHERE reservation_id = 5 AND asset_id = 20;
UPDATE reservation_items SET damaged_qty = 1 WHERE reservation_id = 5 AND asset_id = 16;
UPDATE reservations SET status = 'COMPLETED' WHERE reservation_id = 5;
SELECT fn_log_checkout_events(ARRAY[5]);          -- v2.3: history rows for the finished run

-- v2.3: two more lab sessions this week, so the student's weekly cards are not empty
-- #6  Dr. Şahin, Friday 10:00–12:00, Recrystallization, 2nd-year Chemistry, Lab Benches 1–4
INSERT INTO reservations (user_id, template_id, purpose, start_time, end_time, room, target_group, target_class_year)
VALUES (5, 11, 'COURSE', '2026-11-27 10:00+03', '2026-11-27 12:00+03',
        'Chemistry Lab B (Z-14)', 'Chemistry 2nd year, Fall', 2);
INSERT INTO reservation_items (reservation_id, asset_id, requested_qty)
SELECT 6, asset_id, 1 FROM assets WHERE serial_no IN ('BNC-01', 'BNC-02', 'BNC-03', 'BNC-04');
-- #7  Prof. Kaya, Friday 14:00–16:00, Redox Titration, 3rd-year Chemical Eng., Benches 1–6 + Hot Plate
INSERT INTO reservations (user_id, template_id, purpose, start_time, end_time, room, target_group, target_class_year)
VALUES (4, 7, 'COURSE', '2026-11-27 14:00+03', '2026-11-27 16:00+03',
        'Chemistry Lab A (Z-12)', 'Chemical Engineering 3rd year, Fall', 3);
INSERT INTO reservation_items (reservation_id, asset_id, requested_qty)
SELECT 7, asset_id, 1 FROM assets WHERE serial_no LIKE 'BNC-%' OR serial_no = 'DEV-HPL-001';

INSERT INTO feedback_petitions (user_id, asset_id, type, title, description, status) VALUES
 (3, 11,   'FAULT_DAMAGE',         'Rotary evaporator vacuum leak', 'Vacuum does not go below 200 mbar; the seal should be checked.', 'IN_REVIEW'),
 (4, NULL, 'MATERIAL_REQUEST',     'New chemical: KMnO4',           '500 g potassium permanganate for next term''s redox experiments.', 'OPEN'),
 (1, NULL, 'SUGGESTION_COMPLAINT', 'Broken burettes at bench 4',    'Burettes at bench 4 are often cracked when the session starts.', 'OPEN');

COMMIT;