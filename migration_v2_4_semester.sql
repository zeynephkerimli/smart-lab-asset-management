-- =====================================================================
--  Migration v2.3 -> v2.4  —  users.semester: number (1-8) -> FALL / SPRING
--  Keeps ALL data: odd semesters (1,3,5,7) become FALL, even ones SPRING.
--  Use ONLY if the database has data you want to keep (shared Neon DB);
--  a database with only seed data can simply be rebuilt: py database.py --reset
--  Run it ONCE (Neon -> SQL Editor -> paste -> Run).
-- =====================================================================
BEGIN;

CREATE TYPE semester_term AS ENUM ('FALL', 'SPRING');

ALTER TABLE users DROP CONSTRAINT IF EXISTS chk_semester_matches_year;
ALTER TABLE users DROP CONSTRAINT IF EXISTS chk_semester;

ALTER TABLE users ALTER COLUMN semester TYPE semester_term
    USING CASE WHEN semester IS NULL     THEN NULL
               WHEN semester % 2 = 1     THEN 'FALL'::semester_term
               ELSE                           'SPRING'::semester_term END;

COMMENT ON COLUMN users.semester IS 'v2.4: current term FALL / SPRING (undergraduates only)';

COMMIT;
