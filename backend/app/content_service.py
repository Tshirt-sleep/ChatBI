from __future__ import annotations

import io
import json
import uuid
from typing import Any

from fastapi import HTTPException
from openpyxl import Workbook
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.analysis_service import (
    get_conversation, serialize_conversation,
)
from app.models import Conversation, QueryTurn, SavedReport, UserSession, utc_now


def _scope_query(session: UserSession):
    if session.mode == "demo":
        return select(SavedReport).where(SavedReport.mode == "demo", SavedReport.session_id == session.id)
    return select(SavedReport).where(SavedReport.mode == "user", SavedReport.owner_user_id == session.user_id)


def _serialize_report(report: SavedReport) -> dict[str, Any]:
    return {
        "id": str(report.id), "title": report.title, "dataset_id": str(report.dataset_id) if report.dataset_id else None,
        "dataset_name": report.dataset_name_snapshot, "source_turn_id": str(report.source_turn_id) if report.source_turn_id else None,
        "mode": report.mode, "content": report.content, "created_at": report.created_at.isoformat(), "updated_at": report.updated_at.isoformat(),
    }


def list_reports(db: Session, session: UserSession, query: str = "") -> list[dict[str, Any]]:
    statement = _scope_query(session)
    if query.strip():
        term = f"%{query.strip()}%"
        statement = statement.where(or_(SavedReport.title.ilike(term), SavedReport.dataset_name_snapshot.ilike(term)))
    rows = db.scalars(statement.order_by(SavedReport.updated_at.desc()).limit(100)).all()
    return [_serialize_report(row) for row in rows]


def _owned_report(db: Session, session: UserSession, report_id: uuid.UUID) -> SavedReport | None:
    return db.scalar(_scope_query(session).where(SavedReport.id == report_id))


def create_report(db: Session, session: UserSession, turn_id: uuid.UUID, title: str | None = None) -> dict[str, Any]:
    turn = db.get(QueryTurn, turn_id)
    if turn is None:
        raise HTTPException(status_code=404, detail="找不到这条分析记录。")
    conversation = get_conversation(db, session, turn.conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="找不到这条分析记录或当前账户无权访问。")
    if turn.status != "query" or not turn.result_snapshot:
        raise HTTPException(status_code=422, detail="只有已完成实际数据计算的分析可以整理为报表。")
    answer = json.loads(turn.answer) if turn.answer.startswith("{") else {"conclusion": turn.answer}
    content = {
        "question": turn.question, "answer": answer, "result": turn.result_snapshot,
        "context": turn.context_snapshot, "created_at": turn.created_at.isoformat(),
    }
    report = SavedReport(
        owner_user_id=session.user_id if session.mode == "user" else None,
        session_id=session.id if session.mode == "demo" else None,
        mode=session.mode, dataset_id=conversation.dataset_id,
        dataset_name_snapshot=conversation.dataset_name_snapshot, source_turn_id=turn.id,
        title=(title or turn.question[:240] or "经营分析报告").strip()[:240], content=content,
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    return _serialize_report(report)


def delete_report(db: Session, session: UserSession, report_id: uuid.UUID) -> None:
    report = _owned_report(db, session, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="找不到此报表或当前账户无权访问。")
    db.delete(report)
    db.commit()


def set_favorite(db: Session, session: UserSession, turn_id: uuid.UUID, favorite: bool) -> dict[str, Any]:
    turn = db.get(QueryTurn, turn_id)
    if turn is None or get_conversation(db, session, turn.conversation_id) is None:
        raise HTTPException(status_code=404, detail="找不到这条分析记录或当前账户无权访问。")
    turn.is_favorite = favorite
    db.commit()
    return {"ok": True, "is_favorite": turn.is_favorite}


def list_favorites(db: Session, session: UserSession, search: str = "") -> list[dict[str, Any]]:
    from app.analysis_service import _conversation_query
    conversations = db.scalars(_conversation_query(session).options(selectinload(Conversation.turns)).order_by(Conversation.updated_at.desc()).limit(200)).all()
    needle = search.strip().casefold()
    rows = []
    for conversation in conversations:
        for turn in conversation.turns:
            if not turn.is_favorite or (needle and needle not in turn.question.casefold()):
                continue
            rows.append({
                "turn_id": str(turn.id), "conversation_id": str(conversation.id), "question": turn.question,
                "status": turn.status, "dataset_id": str(conversation.dataset_id) if conversation.dataset_id else None,
                "dataset_name": conversation.dataset_name_snapshot, "mode": conversation.mode,
                "created_at": turn.created_at.isoformat(), "result": turn.result_snapshot,
                "answer": json.loads(turn.answer) if turn.answer.startswith("{") else turn.answer,
            })
    rows.sort(key=lambda item: item["created_at"], reverse=True)
    return rows[:200]


def workbook_bytes(report: SavedReport) -> bytes:
    result = report.content.get("result", {})
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "经营分析"
    sheet.append([report.title])
    sheet.append(["数据集", report.dataset_name_snapshot])
    sheet.append(["问题", report.content.get("question", "")])
    period = result.get("period", {})
    sheet.append(["统计周期", f"{period.get('start') or '全部'} 至 {period.get('end') or '全部'}"])
    sheet.append([])
    sheet.append(["指标", "结果", "单位", "计算口径"])
    for key, item in result.get("metrics", {}).items():
        sheet.append([item.get("label", key), item.get("value"), item.get("unit"), item.get("formula")])
    if result.get("groups"):
        group_sheet = workbook.create_sheet("分组分析")
        dimensions = list(result["groups"][0].get("dimensions", {}).keys())
        metric_keys = list(result["groups"][0].get("metrics", {}).keys())
        group_sheet.append([*dimensions, *[result.get("metrics", {}).get(key, {}).get("label", key) for key in metric_keys]])
        for group in result["groups"]:
            group_sheet.append([*group.get("dimensions", {}).values(), *[group.get("metrics", {}).get(key) for key in metric_keys]])
    chart = result.get("chart") or {}
    if chart.get("data"):
        chart_sheet = workbook.create_sheet("图表数据")
        series = chart.get("series") or []
        chart_sheet.append([chart.get("x_label") or "分组", *[item.get("label") for item in series]])
        for item in chart["data"]:
            chart_sheet.append([item.get("label"), *[item.get(series_item.get("metric_id")) for series_item in series]])
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def svg_bytes(report: SavedReport) -> bytes:
    result = report.content.get("result", {})
    rows = [f"<text x='40' y='55' class='title'>{_xml(report.title)}</text>", f"<text x='40' y='88'>数据集：{_xml(report.dataset_name_snapshot)}</text>"]
    y = 125
    for key, item in result.get("metrics", {}).items():
        rows.append(f"<text x='40' y='{y}'>{_xml(item.get('label', key))}：{_xml(str(item.get('value') if item.get('value') is not None else '不可用'))} {_xml(item.get('unit', ''))}</text>")
        y += 30
    y += 12
    rows.append(f"<text x='40' y='{y}'>分析结论：{_xml(report.content.get('answer', {}).get('conclusion', ''))}</text>")
    y += 38
    chart = result.get("chart") or {}
    series = chart.get("series") or []
    chart_points = chart.get("data") or []
    if series and chart_points:
        key = series[0].get("metric_id")
        maximum = max([float(point.get(key) or 0) for point in chart_points] + [1.0])
        for point in chart_points[:14]:
            label = _xml(str(point.get("label", "")))[:52]
            value = float(point.get(key) or 0)
            rows.append(f"<text x='50' y='{y}'>{label}</text><rect x='350' y='{y-15}' width='{max(1, 520*value/maximum):.2f}' height='13' rx='6' fill='#8a70c4'/><text x='890' y='{y}'>{value:,.2f}</text>")
            y += 27
    else:
        for group in result.get("groups", [])[:12]:
            label = " / ".join(group.get("dimensions", {}).values())
            metric_value = next(iter(group.get("metrics", {}).values()), None)
            rows.append(f"<text x='50' y='{y}'>{_xml(label)}　{_xml(str(metric_value if metric_value is not None else ''))}</text>")
            y += 27
    height = max(220, y + 35)
    svg = f"<svg xmlns='http://www.w3.org/2000/svg' width='1100' height='{height}' viewBox='0 0 1100 {height}'><style>text{{font:18px 'Microsoft YaHei',sans-serif;fill:#463e52}}.title{{font-size:28px;font-weight:700;fill:#563b98}}</style><rect width='100%' height='100%' rx='20' fill='#fff'/>{''.join(rows)}</svg>"
    return svg.encode("utf-8")


def _xml(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("'", "&apos;").replace('"', "&quot;")
