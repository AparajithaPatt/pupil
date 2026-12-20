"""Connecting Canvas and loading courses from the web app (no server commands needed).

  POST   /api/canvas/connect          check a Canvas access token, store it encrypted, sync courses
  GET    /api/canvas/status           connected?, plus each course with its load status
  DELETE /api/canvas                  forget the Canvas token (loaded material is kept)
  POST   /api/courses/{id}/load       start (or resume) loading a course's material in the background
  GET    /api/courses/{id}/load       progress of that load
  DELETE /api/courses/{id}/content    remove a course's loaded material and knowledge graph
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from app.core.auth import CurrentUser, authorised_courses
from app.core.config import get_settings
from app.core.ratelimit import check
from app.core.security import encrypt_secret
from app.database.academic_repository import get_academic_repo
from app.database.resource_repository import ResourceRepository
from app.models.schemas import CanvasTokenUpdate
from app.services import canvas_service
from app.services.canvas_service import CanvasAuthError, CanvasClient, CanvasError
from app.services.course_load_service import CourseLoadRepository, CourseLoadService

router = APIRouter(prefix="/api", tags=["courses"])


def _limit(user_id: str, bucket: str, per_minute: int) -> None:
    check(f"{bucket}:user:{user_id}", per_minute)


@router.post("/canvas/connect")
def connect_canvas(body: CanvasTokenUpdate, user_id: str = CurrentUser):
    _limit(user_id, "canvas-connect", 6)
    token = body.api_token.strip()
    client = CanvasClient(token)
    try:
        profile = client.profile()
    except CanvasAuthError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Canvas didn't accept that token. Check you copied all of it, or create a new one.")
    except CanvasError:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Couldn't reach Canvas just now. Try again in a minute.")
    get_academic_repo().update_user(user_id, {"api_token": encrypt_secret(token)})
    try:
        synced = canvas_service.sync_courses_and_assignments(user_id, client=client)
    except CanvasError:
        synced = {"courses": 0, "assignments": 0}
    return {"connected": True, "canvas_name": profile.get("short_name") or profile.get("name"),
            "synced": synced, **_status(user_id)}


@router.delete("/canvas")
def disconnect_canvas(user_id: str = CurrentUser):
    get_academic_repo().update_user(user_id, {"api_token": None})
    return {"connected": False}


@router.get("/canvas/status")
def canvas_status(user_id: str = CurrentUser):
    return _status(user_id)


def _status(user_id: str) -> dict:
    user = get_academic_repo().get_user(user_id) or {}
    loads = CourseLoadRepository().list(user_id)
    resources = ResourceRepository().list(user_id)
    counts: dict[str, int] = {}
    for r in resources:
        if r.status.value == "completed":
            counts[str(r.canvas_course_id)] = counts.get(str(r.canvas_course_id), 0) + 1
    courses = []
    for c in get_academic_repo().list_courses(user_id):
        cid = str(c["course_id"])
        courses.append({
            "course_id": cid,
            "name": c.get("course_name"),
            "code": c.get("course_code"),
            "start_at": c.get("start_at"),
            "end_at": c.get("end_at"),
            "materials": counts.get(cid, 0),
            "load": loads.get(cid) or {"course_id": cid, "status": "not_loaded"},
        })
    # loaded courses first, then the most recent ones (Canvas also lists old, finished courses)
    courses.sort(key=lambda c: (c["materials"] > 0, c.get("end_at") or c.get("start_at") or ""), reverse=True)
    s = get_settings()
    return {
        "connected": bool(user.get("api_token")),
        "courses": courses,
        "server": {"transcribes_recordings": s.transcribe_recordings, "canvas_url": s.canvas_base_url},
    }


@router.post("/courses/{course_id}/load", status_code=202)
def load_course(course_id: str, user_id: str = CurrentUser):
    authorised_courses(user_id, course_id)
    _limit(user_id, "course-load", 6)
    user = get_academic_repo().get_user(user_id) or {}
    if not user.get("api_token"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Connect your Canvas account first")
    return CourseLoadService().start(user_id, course_id)


@router.get("/courses/{course_id}/load")
def load_status(course_id: str, user_id: str = CurrentUser):
    authorised_courses(user_id, course_id)
    return CourseLoadService().status(user_id, course_id)


@router.delete("/courses/{course_id}/content")
def remove_course_content(course_id: str, user_id: str = CurrentUser):
    from app.database.graph_repository import GraphRepository

    authorised_courses(user_id, course_id)
    current = CourseLoadRepository().get(user_id, course_id)
    if current and current["status"] in ("queued", "running"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Wait for the course to finish loading first")
    GraphRepository().clear_course(user_id, course_id)
    n = ResourceRepository().delete_course(user_id, course_id)
    CourseLoadRepository().delete(user_id, course_id)
    return {"removed_files": n}
