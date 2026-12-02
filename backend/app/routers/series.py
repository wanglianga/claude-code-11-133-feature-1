"""有限周期系列 API：创建/查询、单次改期/取消/撤销、全系列修订预览与确认、偏移变更预览。

所有写操作复用 operation_id 幂等机制（同号同载荷回放首次结果）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .. import series_service as ssvc
from ..database import get_db
from ..deps import get_current_user
from ..models import User
from ..operations import finish_operation, prepare_operation
from ..schemas import (
    InstanceCancel,
    InstanceReschedule,
    OffsetChangePreviewRequest,
    SeriesCreate,
    SeriesRevisionCreate,
    SeriesRevisionPreviewRequest,
)
from ..security import new_operation_id

router = APIRouter(prefix="/api/series", tags=["recurrence-series"])


def _op_id(body_op: str | None, request: Request) -> str:
    return body_op or request.headers.get("x-operation-id") or new_operation_id()


def _begin(db: Session, user: User, op_id: str, kind: str, payload: dict):
    try:
        return prepare_operation(db, op_id, user.id, kind, payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "OPERATION_ID_REUSED_WITH_DIFFERENT_PAYLOAD",
                "message": "同一 operation_id 携带了不同请求体，拒绝执行以避免歧义",
                "operation_id": op_id,
            },
        ) from exc
    except KeyError as exc:
        raise HTTPException(
            status_code=404, detail={"error": "OPERATION_NOT_FOUND", "message": "操作号不存在"}
        ) from exc


def _fail(exc: ssvc.ApiError, db: Session, rec) -> None:
    finish_operation(db, rec, exc.status_code, {"detail": exc.to_http().detail})
    raise exc.to_http() from exc


@router.get("")
def list_series(
    calendar_id: int | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return ssvc.list_series(db, user, calendar_id)


@router.post("", status_code=201)
def create_series(
    body: SeriesCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    op_id = _op_id(body.operation_id, request)
    payload = {"path": "POST /api/series", "body": body.model_dump(mode="json")}
    cached, rec = _begin(db, user, op_id, "series.create", payload)
    if cached is not None:
        return cached
    try:
        result = ssvc.create_series(db, user, body)
    except ssvc.ApiError as exc:
        _fail(exc, db, rec)
    result["operation_id"] = op_id
    finish_operation(db, rec, 201, result)
    return result


@router.get("/{uid}")
def get_series(
    uid: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return ssvc.get_series_detail(db, user, uid)


@router.post("/{uid}/revision-preview")
def revision_preview(
    uid: str,
    body: SeriesRevisionPreviewRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return ssvc.preview_series_revision(db, user, uid, body.rule.model_dump())


@router.post("/{uid}/revision")
def commit_revision(
    uid: str,
    body: SeriesRevisionCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    op_id = _op_id(body.operation_id, request)
    payload = {"path": f"POST /api/series/{uid}/revision", "body": body.model_dump(mode="json")}
    cached, rec = _begin(db, user, op_id, "series.revision", payload)
    if cached is not None:
        return cached
    try:
        result = ssvc.commit_series_revision(db, user, uid, body)
    except ssvc.ApiError as exc:
        _fail(exc, db, rec)
    result["operation_id"] = op_id
    finish_operation(db, rec, 200, result)
    return result


@router.post("/{uid}/instances/{instance_key}/reschedule")
def reschedule_instance(
    uid: str,
    instance_key: str,
    body: InstanceReschedule,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    op_id = _op_id(body.operation_id, request)
    payload = {
        "path": f"POST /api/series/{uid}/instances/{instance_key}/reschedule",
        "body": body.model_dump(mode="json"),
    }
    cached, rec = _begin(db, user, op_id, "series.instance.reschedule", payload)
    if cached is not None:
        return cached
    try:
        result = ssvc.reschedule_instance(db, user, uid, instance_key, body)
    except ssvc.ApiError as exc:
        _fail(exc, db, rec)
    result["operation_id"] = op_id
    finish_operation(db, rec, 200, result)
    return result


@router.post("/{uid}/instances/{instance_key}/cancel")
def cancel_instance(
    uid: str,
    instance_key: str,
    body: InstanceCancel,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    op_id = _op_id(body.operation_id, request)
    payload = {
        "path": f"POST /api/series/{uid}/instances/{instance_key}/cancel",
        "body": body.model_dump(mode="json"),
    }
    cached, rec = _begin(db, user, op_id, "series.instance.cancel", payload)
    if cached is not None:
        return cached
    try:
        result = ssvc.cancel_instance(db, user, uid, instance_key, body)
    except ssvc.ApiError as exc:
        _fail(exc, db, rec)
    result["operation_id"] = op_id
    finish_operation(db, rec, 200, result)
    return result


@router.delete("/{uid}/instances/{instance_key}/exception")
def restore_instance(
    uid: str,
    instance_key: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return ssvc.restore_instance(db, user, uid, instance_key)


@router.post("/{uid}/offset-preview")
def offset_change_preview(
    uid: str,
    body: OffsetChangePreviewRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return ssvc.preview_offset_change(db, user, uid, body.segments, body.from_local_min)
