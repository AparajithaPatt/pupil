"""Load a student's Canvas course into Pupil from the web app.

This is what `python -m app.cli canvas-content --ingest` does, run as a background job so a
student can do it themselves: download the course's slides and notebooks from Canvas, ingest them
(chunks + embeddings), and build the course knowledge graph. Progress is stored in `course_loads`
so the app can poll it, and survives a server restart as "interrupted".

Jobs run one at a time: a free web service has a fraction of a CPU and 512 MB of memory, and two
students embedding slides at once would run it out of both. Re-running a load is cheap because
unchanged files are skipped by content hash, so an interrupted load resumes where it stopped.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from app.core.config import get_settings
from app.database.db import Database, get_db

log = logging.getLogger(__name__)

ACTIVE = ("queued", "running")
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="course-load")
_submit_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class CourseLoadRepository:
    COLS = ("user_id", "course_id", "status", "stage", "message", "files_total", "files_done",
            "error", "summary", "started_at", "finished_at")

    def __init__(self, db: Database | None = None):
        self.db = db or get_db()

    def get(self, user_id: str, course_id: str) -> dict | None:
        row = self.db.fetchone("SELECT * FROM course_loads WHERE user_id = ? AND course_id = ?",
                               (str(user_id), str(course_id)))
        return self._out(row) if row else None

    def list(self, user_id: str) -> dict[str, dict]:
        rows = self.db.fetchall("SELECT * FROM course_loads WHERE user_id = ?", (str(user_id),))
        return {str(r["course_id"]): self._out(r) for r in rows}

    def put(self, user_id: str, course_id: str, **fields) -> None:
        row = {"user_id": str(user_id), "course_id": str(course_id), "status": "queued", "stage": None,
               "message": None, "files_total": 0, "files_done": 0, "error": None, "summary": "{}",
               "started_at": None, "finished_at": None, **fields}
        if isinstance(row["summary"], dict):
            row["summary"] = json.dumps(row["summary"], default=str)
        cols = ", ".join(self.COLS)
        marks = ", ".join("?" * len(self.COLS))
        updates = ", ".join(f"{c} = excluded.{c}" for c in self.COLS[2:])
        self.db.execute(
            f"INSERT INTO course_loads ({cols}) VALUES ({marks}) "
            f"ON CONFLICT (user_id, course_id) DO UPDATE SET {updates}",
            [row[c] for c in self.COLS],
        )

    def update(self, user_id: str, course_id: str, **fields) -> None:
        if not fields:
            return
        if isinstance(fields.get("summary"), dict):
            fields["summary"] = json.dumps(fields["summary"], default=str)
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(f"UPDATE course_loads SET {sets} WHERE user_id = ? AND course_id = ?",
                        [*fields.values(), str(user_id), str(course_id)])

    def delete(self, user_id: str, course_id: str | None = None) -> None:
        if course_id is None:
            self.db.execute("DELETE FROM course_loads WHERE user_id = ?", (str(user_id),))
        else:
            self.db.execute("DELETE FROM course_loads WHERE user_id = ? AND course_id = ?",
                            (str(user_id), str(course_id)))

    def mark_interrupted(self) -> int:
        """Called at startup: a job that was running when the server stopped will never finish."""
        rows = self.db.fetchall("SELECT user_id, course_id FROM course_loads WHERE status IN ('queued', 'running')")
        for r in rows:
            self.update(r["user_id"], r["course_id"], status="interrupted",
                        message="The server restarted before this finished. Load it again to resume.",
                        finished_at=_now())
        return len(rows)

    @staticmethod
    def _out(r: dict) -> dict:
        out = {k: r.get(k) for k in CourseLoadRepository.COLS if k not in ("user_id",)}
        out["course_id"] = str(out["course_id"])
        out["summary"] = Database.load_json(r.get("summary"))
        return out


class CourseLoadService:
    def __init__(self, repo: CourseLoadRepository | None = None,
                 runner: Callable[[str, str, Callable[..., None]], dict] | None = None):
        self.repo = repo or CourseLoadRepository()
        self.runner = runner or run_course_load

    def status(self, user_id: str, course_id: str) -> dict:
        return self.repo.get(user_id, course_id) or {"course_id": str(course_id), "status": "not_loaded"}

    def start(self, user_id: str, course_id: str, wait: bool = False) -> dict:
        with _submit_lock:
            current = self.repo.get(user_id, course_id)
            if current and current["status"] in ACTIVE:
                return current
            queued_ahead = self.repo.db.fetchone(
                "SELECT COUNT(*) AS n FROM course_loads WHERE status IN ('queued', 'running')")["n"]
            self.repo.put(user_id, course_id, status="queued", stage="Waiting",
                          message="Waiting for another course to finish loading" if queued_ahead else "Starting",
                          started_at=_now())
            future = _executor.submit(self._run, str(user_id), str(course_id))
        if wait:
            future.result()
        return self.status(user_id, course_id)

    # ------------------------------------------------------------------ the job
    def _run(self, user_id: str, course_id: str) -> None:
        from app.services.canvas_service import CanvasAuthError

        last_write = [0.0]

        def progress(message: str | None = None, *, stage: str | None = None, force: bool = False, **counts):
            # writes are throttled: a progress line per slide would hammer a free database
            now = time.monotonic()
            if not force and not stage and not counts and now - last_write[0] < 1.5:
                return
            last_write[0] = now
            fields = {k: v for k, v in {"message": (message or "")[:300] or None, "stage": stage}.items() if v}
            fields.update(counts)
            try:
                self.repo.update(user_id, course_id, **fields)
            except Exception:  # progress is best effort
                log.warning("Could not record course-load progress", exc_info=True)

        self.repo.update(user_id, course_id, status="running", stage="Connecting to Canvas",
                         message="Reading your course on Canvas", error=None)
        try:
            summary = self.runner(user_id, course_id, progress)
        except CanvasAuthError:
            self.repo.update(user_id, course_id, status="failed", stage="Canvas", finished_at=_now(),
                             error="Canvas didn't accept your access token. Create a new one in Canvas "
                                   "(Account → Settings → New access token) and connect again.")
            return
        except Exception as e:
            log.exception("Course load failed for course %s", course_id)
            self.repo.update(user_id, course_id, status="failed", finished_at=_now(),
                             error=f"Loading stopped unexpectedly ({type(e).__name__}). Try again in a minute.")
            return
        self.repo.update(user_id, course_id, status="completed", stage="Done", finished_at=_now(),
                         message=summary.get("headline") or "Ready to teach", summary=summary)


def run_course_load(user_id: str, course_id: str, progress: Callable[..., None]) -> dict:
    """Download the course from Canvas, ingest every lecture file, then build the knowledge graph."""
    from app.services.canvas_content import lab_notebook_resources, sync_course_content
    from app.services.graph_extraction_service import build_course_graph
    from app.services.ingestion_service import IngestionService
    from app.services.providers import LocalFolderProvider

    settings = get_settings()
    progress("Reading modules, pages and files", stage="Reading Canvas", force=True)
    canvas = sync_course_content(user_id, course_id, progress=lambda m: progress(m))
    folder = Path(canvas["folder"])

    resources = LocalFolderProvider(folder / "lectures").discover(user_id, course_id)
    resources += lab_notebook_resources(user_id, course_id, folder)
    total = len(resources)
    progress(f"Found {total} files to read", stage="Reading your files", files_total=total, files_done=0)

    service = IngestionService(progress=lambda m: progress(m))
    processed, skipped, failed = [], [], {}
    # documents first so recordings (when transcribed) can be aligned against slides
    order = sorted(resources, key=lambda r: (r.resource_type.value == "video", r.week or 99, r.title))
    for i, res in enumerate(order, 1):
        progress(f"Reading {res.title}", files_done=i - 1)
        report = service.ingest([res], build_graph=False)
        processed += report.processed
        skipped += report.skipped
        failed.update(report.failed)
    progress("All files read", files_done=total)

    graph = None
    if processed or not _has_graph(user_id, course_id):
        progress("Finding the key ideas in each week", stage="Building the knowledge graph", force=True)
        graph = build_course_graph(user_id, course_id, use_llm=settings.graph_use_llm and settings.llm_enabled,
                                   embed=service.embedder.embed)

    by_status = canvas.get("files_by_status", {})
    ideas = graph.get("concepts") if isinstance(graph, dict) else None
    headline = f"Read {len(processed) or 'no new'} file{'s' if len(processed) != 1 else ''}"
    if failed:
        headline += f", {len(failed)} couldn't be read"
    return {
        "headline": headline,
        "files_found": total,
        "processed": len(processed),
        "unchanged": len(skipped),
        "failed": sorted(failed)[:20],
        "recordings_skipped": by_status.get("skipped_video", 0),
        "locked": canvas.get("locked", 0),
        "too_large": by_status.get("too_large", 0),
        "external_tools": canvas.get("external_tools", [])[:10],
        "concepts": ideas,
    }


def _has_graph(user_id: str, course_id: str) -> bool:
    from app.database.graph_repository import GraphRepository

    try:
        return bool(GraphRepository().stats(user_id, course_id).get("nodes"))
    except Exception:
        return False
