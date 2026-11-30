"""Keeper exception (0.10.0, CLAUDE.md rule 3): enrol, switch on/off and delete the one keeper.

GET    /api/keeper            {enrolled, name, photos, enrolled_at, exception_enabled, available}
                              — never the embeddings
POST   /api/keeper            multipart: name, consent=true, photos (3 to 5 images) -> 201.
                              Photos are decoded in memory, one embedding per photo is stored,
                              the photos are dropped. 409 when a keeper is already enrolled.
PUT    /api/keeper/exception  {"enabled": bool} — off by default; off = everyone is blurred
DELETE /api/keeper            removes the keeper, every embedding, and every stored frame that
                              shows the keeper's face unblurred (objects and rows)

Like every endpoint these need the token only when API_TOKEN is set (decided by Jason, Nov 30).
Known limit: without a token, anyone on the same network can enrol or delete the keeper.

Error codes (`detail.code`): consent_required, name_required, photo_count, photo_too_large,
bad_image, no_single_face, not_same_person, keeper_exists, no_keeper, recognizer_unavailable.
"""

import asyncio
from datetime import UTC, datetime
from typing import Annotated, Any

import cv2
import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from starlette.datastructures import UploadFile

from app.core.config import Settings, get_settings
from app.database.repositories import frames as frames_repo
from app.database.repositories import keeper as keeper_repo
from app.processing.keeper import (
    EnrolmentError,
    Keeper,
    KeeperGate,
    enrolment_embeddings,
)
from app.workers.retention import run_retention_once

router = APIRouter(tags=["keeper"])

CONSENT_VALUES = {"true", "1", "yes", "on"}
KEEPER_DELETE_SECOND_PASS_S = 2.0


class KeeperOut(BaseModel):
    enrolled: bool
    name: str | None = None
    photos: int = 0
    enrolled_at: datetime | None = None
    exception_enabled: bool = False
    available: bool  # SFace loaded: without it everyone is blurred and enrolment is refused


class ExceptionRequest(BaseModel):
    enabled: bool


def _gate(request: Request) -> KeeperGate:
    return request.app.state.keeper


def _error(status: int, code: str, message: str, photo: int | None = None) -> HTTPException:
    detail: dict[str, Any] = {"code": code, "message": message}
    if photo is not None:
        detail["photo"] = photo
    return HTTPException(status, detail)


async def _state(request: Request) -> KeeperOut:
    gate = _gate(request)
    async with request.app.state.session_factory() as db:
        loaded = await keeper_repo.load(db)
    if loaded is None:
        return KeeperOut(enrolled=False, available=gate.recognizer is not None)
    row, vectors = loaded
    return KeeperOut(
        enrolled=True,
        name=row.name,
        photos=len(vectors),
        enrolled_at=row.created_at,
        exception_enabled=row.exception_enabled,
        available=gate.recognizer is not None,
    )


def _publish(request: Request, state: KeeperOut) -> None:
    request.app.state.bus.publish(
        "keeper.changed",
        enrolled=state.enrolled,
        name=state.name,
        exception_enabled=state.exception_enabled,
    )


@router.get("/api/keeper", response_model=KeeperOut)
async def get_keeper(request: Request) -> KeeperOut:
    return await _state(request)


@router.post("/api/keeper", response_model=KeeperOut, status_code=201)
async def enrol_keeper(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> KeeperOut:
    gate = _gate(request)
    recognizer = gate.recognizer
    detectors = request.app.state.detectors
    if recognizer is None or detectors is None or detectors.faces is None:
        raise _error(503, "recognizer_unavailable", "face models are not loaded")
    form = await request.form()
    if str(form.get("consent", "")).strip().lower() not in CONSENT_VALUES:
        raise _error(422, "consent_required", "the keeper's consent is required")
    name = str(form.get("name", "")).strip()
    if not name or len(name) > 60:
        raise _error(422, "name_required", "a name of 1 to 60 characters is required")
    uploads = [item for item in form.getlist("photos") if isinstance(item, UploadFile)]
    if not settings.keeper_min_photos <= len(uploads) <= settings.keeper_max_photos:
        raise _error(
            422,
            "photo_count",
            f"send {settings.keeper_min_photos} to {settings.keeper_max_photos} photos",
        )
    images: list[np.ndarray] = []
    for index, upload in enumerate(uploads, start=1):
        data = await upload.read(settings.keeper_photo_max_bytes + 1)
        if len(data) > settings.keeper_photo_max_bytes:
            raise _error(413, "photo_too_large", f"photo {index} is too large", index)
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        del data
        if image is None:
            raise _error(422, "bad_image", f"photo {index} is not an image", index)
        images.append(image)
    try:
        embeddings = await asyncio.to_thread(
            enrolment_embeddings, recognizer, detectors.faces.detect, images, gate.rule
        )
    except EnrolmentError as exc:
        raise _error(422, exc.code, str(exc), exc.photo) from exc
    finally:
        images.clear()  # the photos are never kept
    async with request.app.state.session_factory() as db, db.begin():
        try:
            await keeper_repo.create(
                db, name, datetime.now(UTC), embeddings, getattr(recognizer, "name", "sface")
            )
        except keeper_repo.KeeperExistsError as exc:
            raise _error(409, "keeper_exists", "delete the current keeper first") from exc
    # Enrolled with the exception OFF: switching it on is a separate, deliberate step.
    gate.set_keeper(Keeper(name, embeddings, enabled=False))
    state = await _state(request)
    _publish(request, state)
    return state


@router.put("/api/keeper/exception", response_model=KeeperOut)
async def set_exception(body: ExceptionRequest, request: Request) -> KeeperOut:
    async with request.app.state.session_factory() as db, db.begin():
        found = await keeper_repo.set_exception(db, body.enabled)
    if not found:
        raise _error(409, "no_keeper", "no keeper is enrolled")
    _gate(request).set_enabled(body.enabled)
    state = await _state(request)
    _publish(request, state)
    return state


@router.delete("/api/keeper")
async def delete_keeper(request: Request) -> dict[str, Any]:
    gate = _gate(request)
    gate.set_keeper(None)  # first: from now on every face is blurred
    async with request.app.state.session_factory() as db, db.begin():
        existed = await keeper_repo.delete_all(db)
        marked = await frames_repo.mark_keeper_frames_deleted(db)
    # Objects first, then rows (the retention job's own order; idempotent).
    await run_retention_once(
        request.app.state.session_factory, request.app.state.storage, request.app.state.bus
    )
    # A frame already being analysed when the keeper was removed may still be stored with
    # the keeper unblurred: one more pass once the analysis queue has had time to finish.
    await asyncio.sleep(KEEPER_DELETE_SECOND_PASS_S)
    async with request.app.state.session_factory() as db, db.begin():
        marked += await frames_repo.mark_keeper_frames_deleted(db)
    await run_retention_once(
        request.app.state.session_factory, request.app.state.storage, request.app.state.bus
    )
    state = await _state(request)
    _publish(request, state)
    return {"deleted": existed, "frames_deleted": marked}
