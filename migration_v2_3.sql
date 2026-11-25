-- =====================================================================
--  Migration v2.2 -> v2.3  —  keeps ALL existing data
--  Use ONLY if the database already has data you want to keep (shared Neon DB).
--  Run it ONCE (Neon -> SQL Editor -> paste -> Run).
--  A database with only seed data can simply be rebuilt:  py database.py --reset
-- =====================================================================
BEGIN;

-- 1) users: phone, class_year, semester
ALTER TABLE users ADD COLUMN phone      VARCHAR(20);
ALTER TABLE users ADD COLUMN class_year SMALLINT;
ALTER TABLE users ADD COLUMN semester   SMALLINT;
ALTER TABLE users ADD CONSTRAINT chk_class_year CHECK (class_year IS NULL OR class_year BETWEEN 1 AND 4);
ALTER TABLE users ADD CONSTRAINT chk_semester   CHECK (semester IS NULL OR semester BETWEEN 1 AND 8);
ALTER TABLE users ADD CONSTRAINT chk_semester_matches_year CHECK (class_year IS NULL OR semester IS NULL
                                                OR semester IN (2 * class_year - 1, 2 * class_year));
ALTER TABLE users ADD CONSTRAINT chk_class_only_undergrad CHECK (role = 'UNDERGRAD' OR (class_year IS NULL AND semester IS NULL));
UPDATE users SET class_year = 3, semester = 5 WHERE school_no IN ('220101001', '220101002');

-- 2) reservations: room, target_group, target_class_year
ALTER TABLE reservations ADD COLUMN room              VARCHAR(40);
ALTER TABLE reservations ADD COLUMN target_group      VARCHAR(80);
ALTER TABLE reservations ADD COLUMN target_class_year SMALLINT;
ALTER TABLE reservations ADD CONSTRAINT chk_target_class CHECK (target_class_year IS NULL OR target_class_year BETWEEN 1 AND 4);

-- 3) reservation_items: reported_at (old reports get the reservation end time)
ALTER TABLE reservation_items ADD COLUMN reported_at TIMESTAMPTZ;
UPDATE reservation_items i SET reported_at = r.end_time
FROM reservations r WHERE r.reservation_id = i.reservation_id AND i.used_qty IS NOT NULL;

-- 4) new types and tables
CREATE TYPE notification_type  AS ENUM ('REQUEST_RECEIVED', 'JOIN_REQUEST', 'REGISTRATION_CONFIRMED',
                                        'REQUEST_REJECTED', 'SESSION_REMINDER');
CREATE TYPE asset_event_type   AS ENUM ('USED', 'CONSUMED', 'BROKEN', 'FAULT_REPORTED',
                                        'STATUS_CHANGED', 'RESTOCKED');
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

-- 5) functions and triggers (class-year rule, notifications, asset history)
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

CREATE OR REPLACE FUNCTION trg_fn_reservation_notifications() RETURNS trigger AS $$
DECLARE
    u      users%ROWTYPE;          -- student
    ins    users%ROWTYPE;          -- session instructor
    s      reservations%ROWTYPE;   -- lab session
    v_exp  TEXT;
    v_when TEXT;
    v_room TEXT;
    v_info TEXT;
BEGIN
    IF NEW.session_id IS NULL THEN
        RETURN NULL;               -- only members of instructor-led lab sessions
    END IF;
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

-- 6) view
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

-- 7) history for already completed reservations
SELECT fn_log_checkout_events(COALESCE(array_agg(reservation_id), '{}'))
FROM reservations WHERE status = 'COMPLETED';

COMMIT;
