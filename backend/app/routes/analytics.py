from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import uuid
import io
import re
from datetime import datetime, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.analysis_service import AnalysisFailure, ask, get_conversation, list_conversations, serialize_conversation
from app.db import SessionLocal, get_db
from app.dependencies import require_csrf, require_session
from app.models import ManagedPostgresSource, UserSession, QueryTurn, utc_now
from app.managed_postgres import ManagedSourceError, source_profile as managed_source_profile, source_url as managed_source_url, validate_readonly_relation
from app.content_service import create_report, delete_report, list_favorites, list_reports, set_favorite, svg_bytes, workbook_bytes, _owned_report
from app.sql_query_service import SQLQueryError, dashboard_data as sql_dashboard_data


router = APIRouter(prefix="/analytics", tags=["analytics"])
logger = logging.getLogger(__name__)
_ASK_STREAM_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="chatbi-ask-stream")


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    conversation_id: uuid.UUID | None = None
    clarification_turn_id: uuid.UUID | None = None
    data_source_id: str | None = Field(default=None, max_length=80)


class DashboardRequest(BaseModel):
    range: str = "last_n_days"
    start: str | None = None
    end: str | None = None
    filters: dict[str, str] = Field(default_factory=dict, max_length=8)
    data_source_id: str | None = Field(default=None, max_length=80)


class ReportRequest(BaseModel):
    turn_id: uuid.UUID
    title: str | None = Field(default=None, max_length=240)


@router.get("/conversations")
def conversations(q: str = "", favorites: bool = False, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    return {"conversations": list_conversations(db, session, q, favorites)}


@router.get("/favorites")
def favorites(q: str = "", session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    return {"favorites": list_favorites(db, session, q)}


@router.delete("/conversations/{conversation_id}")
def delete_conversation(conversation_id: uuid.UUID, request: Request, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    require_csrf(request, session)
    conversation = get_conversation(db, session, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="找不到此对话或当前账户无权访问。")
    db.delete(conversation)
    db.commit()
    return {"ok": True}


@router.post("/dashboard")
def dashboard(body: DashboardRequest, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    try:
        if body.range not in {"last_n_days", "all", "custom"}:
            raise AnalysisFailure("invalid_date_range", "日期范围选项无效。")
        profile = None
        if body.data_source_id and body.data_source_id != "ecommerce-sql-demo-v1":
            if session.mode != "user" or not session.user_id:
                raise AnalysisFailure("data_source_forbidden", "真实 PostgreSQL 数据源仅对已登录用户开放，演示身份只能查询演示库。")
            source = db.get(ManagedPostgresSource, body.data_source_id)
            if source is None or source.owner_user_id != session.user_id:
                raise AnalysisFailure("data_source_forbidden", "数据源不存在或当前账户无权访问。")
            try:
                profile = managed_source_profile(source)
                validate_readonly_relation(managed_source_url(source), source.schema_name, source.approved_relation)
            except ManagedSourceError as error:
                raise AnalysisFailure(error.code, error.message) from error
        return sql_dashboard_data(body.range, body.start, body.end, body.filters, profile)
    except SQLQueryError as error:
        raise HTTPException(status_code=422 if error.code.startswith("invalid") else 503, detail={"code": error.code, "message": error.message}) from error
    except AnalysisFailure as error:
        raise HTTPException(status_code=422, detail={"code": error.code, "message": error.message}) from error


@router.post("/turns/{turn_id}/favorite")
def favorite_turn(turn_id: uuid.UUID, body: dict, request: Request, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    require_csrf(request, session)
    if not isinstance(body.get("favorite"), bool):
        raise HTTPException(status_code=422, detail="favorite 必须是布尔值。")
    return set_favorite(db, session, turn_id, body["favorite"])


@router.get("/reports")
def reports(q: str = "", session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    return {"reports": list_reports(db, session, q)}


@router.post("/reports")
def save_report(body: ReportRequest, request: Request, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    require_csrf(request, session)
    return create_report(db, session, body.turn_id, body.title)


@router.get("/reports/{report_id}")
def report_detail(report_id: uuid.UUID, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    report = _owned_report(db, session, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="找不到此报表或当前账户无权访问。")
    from app.content_service import _serialize_report
    return _serialize_report(report)


@router.delete("/reports/{report_id}")
def remove_report(report_id: uuid.UUID, request: Request, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    require_csrf(request, session)
    delete_report(db, session, report_id)
    return {"ok": True}


@router.get("/reports/{report_id}/export/{file_format}")
def export_report(report_id: uuid.UUID, file_format: str, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    report = _owned_report(db, session, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="找不到此报表或当前账户无权访问。")
    base = re.sub(r"[^\w\-]+", "-", report.title, flags=re.UNICODE).strip("-")[:48] or "经营分析报告"
    if file_format == "xlsx":
        data, mime, suffix = workbook_bytes(report), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"
    elif file_format == "svg":
        data, mime, suffix = svg_bytes(report), "image/svg+xml", "svg"
    else:
        raise HTTPException(status_code=404, detail="目前支持 Excel 和 SVG 图片导出；PDF 可在报表预览中使用打印/另存为 PDF。")
    # RFC 5987 filename* values must percent encode non-ASCII characters.
    return StreamingResponse(io.BytesIO(data), media_type=mime, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(base)}.{suffix}"})


@router.get("/conversations/{conversation_id}")
def conversation_detail(conversation_id: uuid.UUID, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    conversation = get_conversation(db, session, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="找不到此对话或当前账户无权访问。")
    return serialize_conversation(conversation, include_turns=True)


@router.post("/ask")
def ask_question(body: AskRequest, request: Request, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    require_csrf(request, session)
    try:
        return ask(db, session, body.question, body.conversation_id, body.clarification_turn_id, body.data_source_id)
    except AnalysisFailure as error:
        raise HTTPException(status_code=422, detail={"code": error.code, "message": error.message}) from error


@router.post("/ask/stream")
async def ask_question_stream(body: AskRequest, request: Request, session: UserSession = Depends(require_session)):
    """Stream real LangGraph node progress, followed by the unchanged ask response."""
    require_csrf(request, session)

    async def event_stream():
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, dict]] = asyncio.Queue()
        session_id = session.id

        def publish(event: str, payload: dict) -> None:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, (event, payload))
            except RuntimeError:
                # The client may have disconnected and closed the stream.
                pass

        queue.put_nowait(("progress", {"node": "request_received", "status": "completed"}))

        def run_question() -> None:
            try:
                with SessionLocal() as worker_db:
                    worker_session = worker_db.get(UserSession, session_id)
                    if worker_session is None or worker_session.revoked_at is not None:
                        publish("error", {"code": "session_expired", "message": "登录状态已失效，请刷新页面后重新登录。"})
                        return
                    response = ask(
                        worker_db,
                        worker_session,
                        body.question,
                        body.conversation_id,
                        body.clarification_turn_id,
                        body.data_source_id,
                        progress_callback=lambda item: publish("progress", item),
                    )
                    publish("result", response)
            except AnalysisFailure as error:
                publish("error", {"code": error.code, "message": error.message})
            except Exception:
                logger.exception("Streaming ask request failed")
                publish("error", {"code": "ask_failed", "message": "本轮问数未完成，请稍后重试。"})

        loop.run_in_executor(_ASK_STREAM_EXECUTOR, run_question)

        while True:
            try:
                event, payload = await asyncio.wait_for(queue.get(), timeout=15)
            except asyncio.TimeoutError:
                yield ": keep-alive\n\n"
                continue
            encoded = json.dumps(jsonable_encoder(payload), ensure_ascii=False, separators=(",", ":"))
            yield f"event: {event}\ndata: {encoded}\n\n"
            if event in {"result", "error"}:
                break

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@router.post("/turns/{turn_id}/clarification/cancel")
def cancel_clarification(turn_id: uuid.UUID, request: Request, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    require_csrf(request, session)
    turn = db.get(QueryTurn, turn_id)
    conversation = get_conversation(db, session, turn.conversation_id) if turn else None
    if turn is None or conversation is None or turn.status != "clarify" or not conversation.turns or conversation.turns[-1].id != turn.id:
        raise HTTPException(status_code=404, detail="找不到待处理的澄清。")
    workflow = (turn.context_snapshot or {}).get("workflow") or {}
    clarification = workflow.get("clarification")
    if not clarification or clarification.get("status") != "pending":
        raise HTTPException(status_code=409, detail="这条澄清已处理或已过期。")
    try:
        expires = datetime.fromisoformat(clarification["expires_at"])
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=utc_now().tzinfo)
    except (KeyError, TypeError, ValueError):
        expires = utc_now() - timedelta(seconds=1)
    if expires <= utc_now():
        turn.context_snapshot = {**(turn.context_snapshot or {}), "workflow": {**workflow, "clarification": {**clarification, "status": "expired"}}}
        db.commit()
        raise HTTPException(status_code=409, detail="这条澄清已过期，请重新提问。")
    turn.context_snapshot = {**(turn.context_snapshot or {}), "workflow": {**workflow, "clarification": {**clarification, "status": "cancelled", "cancelled_at": utc_now().isoformat()}}}
    db.commit()
    return {"ok": True, "status": "cancelled"}
