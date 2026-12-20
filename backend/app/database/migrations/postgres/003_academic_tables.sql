-- Academic tables (users, courses, assignments, timetable) for a Postgres-only deployment.
-- Mirrors migrations/sqlite/schema.sql. Before this migration these tables only existed in
-- SQLite or the legacy Supabase REST project, so a hosted DATABASE_URL deployment had nowhere
-- to store sign-ups.

CREATE TABLE IF NOT EXISTS "User" (
    user_id     TEXT PRIMARY KEY,
    full_name   TEXT,
    email       TEXT UNIQUE NOT NULL,
    api_token   TEXT,            -- Fernet-encrypted Canvas token ("enc:v1:...")
    password    TEXT             -- bcrypt hash
);

CREATE TABLE IF NOT EXISTS "Courses" (
    course_id   TEXT NOT NULL,
    user_id     TEXT NOT NULL,
    course_name TEXT,
    course_code TEXT,
    created_at  TEXT,
    start_at    TEXT,
    end_at      TEXT,
    email       TEXT,
    apply_assignment_group_weights INTEGER,
    PRIMARY KEY (user_id, course_id)
);

CREATE TABLE IF NOT EXISTS "Assignments" (
    assignment_id    TEXT NOT NULL,
    course_id        TEXT NOT NULL,
    user_id          TEXT NOT NULL,
    assignment_name  TEXT,
    description      TEXT,
    due_at           TEXT,
    created_at       TEXT,
    points_possible  DOUBLE PRECISION,
    submission_types TEXT,
    html_url         TEXT,
    PRIMARY KEY (user_id, assignment_id)
);

CREATE TABLE IF NOT EXISTS "Course_timetable" (
    user_id        TEXT NOT NULL,
    course_id      TEXT NOT NULL,
    day_of_course  TEXT,
    time_of_day    TEXT,
    room_of_course TEXT,
    course_name    TEXT,
    is_theory      INTEGER
);

-- The app connects as the database owner from the server only. Row level security stays on so
-- that Supabase's public (anon) API cannot read these tables even if its key leaks.
ALTER TABLE "User" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "Courses" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "Assignments" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "Course_timetable" ENABLE ROW LEVEL SECURITY;
