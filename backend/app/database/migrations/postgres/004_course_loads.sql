-- One row per (student, course): progress of loading that course's Canvas material from the web app.
CREATE TABLE IF NOT EXISTS course_loads (
    user_id     TEXT NOT NULL,
    course_id   TEXT NOT NULL,
    status      TEXT NOT NULL,          -- queued | running | completed | failed | interrupted
    stage       TEXT,
    message     TEXT,
    files_total INTEGER NOT NULL DEFAULT 0,
    files_done  INTEGER NOT NULL DEFAULT 0,
    error       TEXT,
    summary     TEXT NOT NULL DEFAULT '{}',
    started_at  TEXT,
    finished_at TEXT,
    PRIMARY KEY (user_id, course_id)
);
ALTER TABLE course_loads ENABLE ROW LEVEL SECURITY;
