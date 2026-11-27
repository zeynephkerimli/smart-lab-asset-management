-- =====================================================================
--  Migration v2.4 -> v2.5  —  Inbox messages for research / thesis bookings
--  (graduate students and instructors booking WITHOUT a lab session)
--
--  Before v2.5 the notification trigger only wrote messages for members of an
--  instructor-led lab session. Now a RESEARCH / THESIS booking also gets:
--    * "Your booking is confirmed"                 (type REGISTRATION_CONFIRMED, right away)
--    * "Reminder: your booking starts in 1 hour"   (type SESSION_REMINDER, 1 hour before)
--    * cancelling the booking removes the reminder that is not visible yet
--  The existing notification types are reused, so no enum change and the Inbox
--  filters (Reminders, ...) in ui_screens.py work without any code change.
--
--  Keeps ALL data. Safe to run more than once (CREATE OR REPLACE + NOT EXISTS).
--  Run it ONCE on the shared Neon database (Neon SQL Editor or DBeaver -> paste -> run).
--  schema.sql contains the same function, so a fresh install gets it too.
-- =====================================================================
BEGIN;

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

-- The trigger itself is unchanged (AFTER INSERT OR UPDATE OF status ON reservations);
-- re-created here only so this file also works on a database where it is missing.
DROP TRIGGER IF EXISTS trg_reservation_notifications ON reservations;
CREATE TRIGGER trg_reservation_notifications
AFTER INSERT OR UPDATE OF status ON reservations
FOR EACH ROW EXECUTE FUNCTION trg_fn_reservation_notifications();

-- ---------------------------------------------------------------------
-- Back-fill: bookings that already exist and have not finished get their
-- messages now (only if they do not have any message yet).
-- ---------------------------------------------------------------------
INSERT INTO notifications (user_id, reservation_id, type, recipient_email, title, body)
SELECT r.user_id, r.reservation_id, 'REGISTRATION_CONFIRMED', u.email, 'Your booking is confirmed',
       format(E'Dear %s,\n\nYour booking below is confirmed.\n\nExperiment: %s\nPurpose: %s\nDate / time: %s\nBooking no: #%s' ||
              E'\n\nPlease check in with the QR code of your device or bench when it starts.\n\nSmart Lab',
              u.full_name, t.name, initcap(r.purpose::text),
              to_char(r.start_time AT TIME ZONE 'Europe/Istanbul', 'DD.MM.YYYY HH24:MI') || '-' ||
              to_char(r.end_time   AT TIME ZONE 'Europe/Istanbul', 'HH24:MI'), r.reservation_id)
FROM reservations r
JOIN users u                ON u.user_id = r.user_id
JOIN experiment_templates t ON t.template_id = r.template_id
WHERE r.session_id IS NULL AND r.purpose IN ('RESEARCH', 'THESIS')
  AND r.status = 'APPROVED' AND r.end_time > now()
  AND NOT EXISTS (SELECT 1 FROM notifications n WHERE n.reservation_id = r.reservation_id);

INSERT INTO notifications (user_id, reservation_id, type, recipient_email, title, body, deliver_at)
SELECT r.user_id, r.reservation_id, 'SESSION_REMINDER', u.email, 'Reminder: your booking starts in 1 hour',
       format(E'Dear %s,\n\nThis is a reminder that your booking starts in 1 hour.\n\nExperiment: %s\nPurpose: %s\nDate / time: %s\nBooking no: #%s\n\nSmart Lab',
              u.full_name, t.name, initcap(r.purpose::text),
              to_char(r.start_time AT TIME ZONE 'Europe/Istanbul', 'DD.MM.YYYY HH24:MI') || '-' ||
              to_char(r.end_time   AT TIME ZONE 'Europe/Istanbul', 'HH24:MI'), r.reservation_id),
       GREATEST(now(), r.start_time - INTERVAL '1 hour')
FROM reservations r
JOIN users u                ON u.user_id = r.user_id
JOIN experiment_templates t ON t.template_id = r.template_id
WHERE r.session_id IS NULL AND r.purpose IN ('RESEARCH', 'THESIS')
  AND r.status = 'APPROVED' AND r.start_time > now()
  AND NOT EXISTS (SELECT 1 FROM notifications n
                  WHERE n.reservation_id = r.reservation_id AND n.type = 'SESSION_REMINDER');

COMMIT;

-- Check (optional): the newest messages
-- SELECT notification_id, user_id, type, title, deliver_at FROM notifications ORDER BY notification_id DESC LIMIT 10;
