"""Deleting a student's account and everything stored for it."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from app.core.config import get_settings
from app.database.db import get_db

log = logging.getLogger(__name__)

# Children before parents, so foreign keys never block a delete.
_USER_TABLES = (
    "kg_edge_evidence", "kg_edges", "kg_node_aliases", "kg_nodes",
    "teach_turns", "teach_sessions",
    "content_chunks", "lecture_segments", "ingestion_jobs", "lecture_resources",
    "course_loads", '"Assignments"', '"Course_timetable"', '"Courses"', '"User"',
)


def delete_user_data(user_id: str) -> int:
    """Remove every row and downloaded file that belongs to user_id. Returns rows removed."""
    db = get_db()
    uid = str(user_id)
    removed = 0
    for table in _USER_TABLES:
        try:
            n = db.fetchone(f"SELECT COUNT(*) AS n FROM {table} WHERE user_id = ?", (uid,))["n"]
            db.execute(f"DELETE FROM {table} WHERE user_id = ?", (uid,))
            removed += int(n)
        except Exception:
            log.warning("Could not clear %s for a deleted account", table, exc_info=True)
            raise

    if get_settings().use_supabase_rest:  # legacy deployment keeps the academic tables in Supabase REST
        from app.database.academic_repository import get_academic_repo

        client = getattr(get_academic_repo(), "client", None)
        if client is not None:
            for table in ("Assignments", "Course_timetable", "Courses", "User"):
                key = int(uid) if uid.isdigit() else uid
                client.table(table).delete().eq("user_id", key).execute()

    folder = Path(get_settings().media_cache_dir).parent / "canvas" / uid
    shutil.rmtree(folder, ignore_errors=True)
    return removed
