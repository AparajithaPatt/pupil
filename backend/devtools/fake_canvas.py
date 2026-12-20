"""A tiny stand-in for the Canvas API, for developing and testing Pupil without a real Canvas account.

It serves one sample course ("Introduction to Machine Learning", DEMO101) with three weeks of
generated lecture slides, one recording (to show how recordings are handled) and an assignment.

    python -m devtools.fake_canvas            # from backend/, listens on http://localhost:9000
    CANVAS_BASE_URL=http://localhost:9000     # point the backend at it
    Canvas access token to paste in the app:  demo-token-pupil-123

Only the endpoints the backend uses are implemented.
"""

from __future__ import annotations

import os
from functools import lru_cache

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import Response

TOKEN = os.getenv("FAKE_CANVAS_TOKEN", "demo-token-pupil-123")
COURSE_ID = "424242"

WEEKS = {
    1: ("Linear Regression", [
        ("Linear Regression", "Introduction to Machine Learning - Week 1"),
        ("What is Linear Regression?", "Linear regression predicts a numeric target as a weighted sum of the input "
         "features plus a bias term. The weights are learned from the training data."),
        ("Loss Function", "The loss function measures how far the model's predictions are from the true targets. "
         "Linear regression usually uses the mean squared error, the average of the squared differences."),
        ("Gradient Descent", "Gradient descent is an optimisation algorithm that repeatedly updates the weights in "
         "the direction of the negative gradient of the loss function, so the loss gets smaller each step."),
        ("Learning Rate", "The learning rate controls the size of each gradient descent step. If the learning rate "
         "is too large gradient descent can overshoot the minimum; if it is too small training is very slow."),
    ]),
    2: ("Classification", [
        ("Classification", "Introduction to Machine Learning - Week 2"),
        ("Logistic Regression", "Logistic regression is a classification model. It computes a weighted sum like "
         "linear regression, then passes it through the sigmoid function to get a probability."),
        ("Sigmoid Function", "The sigmoid function squashes any real number into a value between zero and one, so "
         "logistic regression can output the probability of the positive class."),
        ("Decision Boundary", "The decision boundary is where the predicted probability equals 0.5. Points on one "
         "side are classified as positive and points on the other side as negative."),
        ("Log Loss", "Logistic regression is trained with gradient descent on the log loss, also called cross "
         "entropy, which heavily penalises confident wrong predictions."),
    ]),
    3: ("Overfitting and Regularisation", [
        ("Overfitting and Regularisation", "Introduction to Machine Learning - Week 3"),
        ("Overfitting", "Overfitting happens when a model learns the noise in the training data instead of the "
         "underlying pattern. It performs well on training data but badly on new data."),
        ("Training and Validation Sets", "A validation set is data held out from training. Comparing training and "
         "validation error shows whether the model is overfitting or underfitting."),
        ("Regularisation", "Regularisation adds a penalty on large weights to the loss function. It discourages "
         "complex models and reduces overfitting."),
        ("L1 and L2 Regularisation", "L2 regularisation penalises the squared size of the weights and shrinks them "
         "smoothly. L1 regularisation penalises their absolute size and can push some weights to exactly zero."),
    ]),
}

app = FastAPI(title="Fake Canvas")


def _auth(authorization: str) -> None:
    if authorization != f"Bearer {TOKEN}":
        raise HTTPException(401, "Invalid access token", headers={"WWW-Authenticate": 'Bearer realm="canvas-lms"'})


@lru_cache
def _pdf(week: int) -> bytes:
    import fitz

    doc = fitz.open()
    for heading, body in WEEKS[week][1]:
        page = doc.new_page(width=960, height=540)  # landscape, like a slide deck
        page.insert_text((40, 70), heading, fontsize=30)
        page.insert_textbox(fitz.Rect(40, 130, 920, 500), body, fontsize=18)
    data = doc.tobytes()
    doc.close()
    return data


def _files(base: str) -> dict[str, dict]:
    out = {}
    for w, (topic, _) in WEEKS.items():
        fid = str(1000 + w)
        name = f"Lecture {w:02d} {topic}.pdf"
        out[fid] = {"id": int(fid), "display_name": name, "filename": name, "content-type": "application/pdf",
                    "size": len(_pdf(w)), "url": f"{base}/files/{fid}/download", "updated_at": "2026-07-20T00:00:00Z",
                    "locked_for_user": False}
    rec = "Week 1 lecture recording.mp4"
    out["2001"] = {"id": 2001, "display_name": rec, "filename": rec,
                   "content-type": "video/mp4", "size": 52_000_000, "url": f"{base}/files/2001/download",
                   "updated_at": "2026-07-20T00:00:00Z", "locked_for_user": False}
    return out


def _base(request: Request) -> str:
    return str(request.base_url).rstrip("/")


@app.get("/api/v1/users/self")
def me(authorization: str = Header(default="")):
    _auth(authorization)
    return {"id": 77, "name": "Demo Student", "short_name": "Demo Student", "sortable_name": "Student, Demo"}


@app.get("/api/v1/courses")
def courses(authorization: str = Header(default="")):
    _auth(authorization)
    return [{"id": int(COURSE_ID), "name": "Introduction to Machine Learning", "course_code": "DEMO101",
             "start_at": "2026-07-14T00:00:00Z", "end_at": "2026-11-20T00:00:00Z",
             "created_at": "2026-06-01T00:00:00Z"}]


@app.get("/api/v1/courses/{course_id}/assignments")
def assignments(course_id: str, authorization: str = Header(default="")):
    _auth(authorization)
    return [{"id": 501, "name": "Assignment 1: Regression", "due_at": "2026-08-15T13:59:00Z",
             "created_at": "2026-07-14T00:00:00Z", "points_possible": 20, "submission_types": ["online_upload"],
             "html_url": f"https://canvas.example/courses/{course_id}/assignments/501",
             "description": "<p>Use gradient descent to fit a linear regression model.</p>"}]


@app.get("/api/v1/courses/{course_id}/modules")
def modules(course_id: str, authorization: str = Header(default="")):
    _auth(authorization)
    mods = []
    for w, (topic, _) in WEEKS.items():
        items = [{"id": 100 + w, "title": f"Lecture {w:02d} {topic}", "type": "File", "content_id": 1000 + w,
                  "html_url": f"https://canvas.example/courses/{course_id}/files/{1000 + w}"}]
        if w == 1:
            items.append({"id": 201, "title": "Week 1 lecture recording", "type": "File", "content_id": 2001})
        mods.append({"id": w, "name": f"Week {w}: {topic}", "items": items})
    return mods


@app.get("/api/v1/courses/{course_id}/files/{file_id}")
def file_meta(course_id: str, file_id: str, request: Request, authorization: str = Header(default="")):
    _auth(authorization)
    meta = _files(_base(request)).get(file_id)
    if not meta:
        raise HTTPException(404)
    return meta


@app.get("/api/v1/courses/{course_id}/tabs")
def tabs(course_id: str, authorization: str = Header(default="")):
    _auth(authorization)
    return [{"id": "context_external_tool_9", "label": "Echo360 Lecture Recordings", "type": "external",
             "hidden": False, "html_url": f"https://canvas.example/courses/{course_id}/external_tools/9"}]


@app.get("/api/v1/courses/{course_id}/pages/{page_url}")
def page(course_id: str, page_url: str, authorization: str = Header(default="")):
    _auth(authorization)
    raise HTTPException(404)


@app.get("/files/{file_id}/download")
def download(file_id: str, authorization: str = Header(default="")):
    _auth(authorization)
    if file_id.startswith("10"):
        return Response(_pdf(int(file_id) - 1000), media_type="application/pdf")
    return Response(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64, media_type="video/mp4")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("PORT", "9000")))
