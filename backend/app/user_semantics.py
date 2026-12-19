from __future__ import annotations

from datetime import datetime, timezone
import re
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.business_semantics import DIMENSION_LABELS, METRIC_LABELS
from app.models import UserMetricAlias, UserSemanticOverride, UserSession
from app.custom_metrics import validate_custom_metric


def user_metric_aliases(db: Session, user_id) -> dict[str, list[str]]:
    if user_id is None:
        return {}
    entries = db.scalars(
        select(UserMetricAlias)
        .where(UserMetricAlias.owner_user_id == user_id)
        .order_by(UserMetricAlias.created_at)
    ).all()
    aliases: dict[str, list[str]] = {}
    for entry in entries:
        aliases.setdefault(entry.metric_key, []).append(entry.alias)
    return aliases


def principal_semantic_scope(session: UserSession) -> tuple[str, dict]:
    if session.mode == "user" and session.user_id:
        return f"user:{session.user_id}", {"owner_user_id": session.user_id, "session_id": None}
    return f"session:{session.id}", {"owner_user_id": None, "session_id": session.id}


def get_semantic_override(db: Session, session: UserSession, source_id: str) -> dict:
    scope_key, _ = principal_semantic_scope(session)
    row = db.scalar(select(UserSemanticOverride).where(
        UserSemanticOverride.scope_key == scope_key,
        UserSemanticOverride.source_id == source_id,
    ))
    return {"source_id": source_id, "version": row.version if row else 1, "config": row.config if row else {"metrics": {}, "dimensions": {}, "custom_metrics": []}}


def save_semantic_override(db: Session, session: UserSession, source_id: str, payload: dict, available_views: dict | None = None) -> dict:
    allowed = {"metrics": set(METRIC_LABELS), "dimensions": set(DIMENSION_LABELS)}
    cleaned: dict[str, dict] = {"metrics": {}, "dimensions": {}}
    if set(payload) - {*cleaned, "custom_metrics"}:
        raise HTTPException(status_code=422, detail="仅允许维护指标和维度的业务语义字段。")
    custom_metrics = payload.get("custom_metrics", [])
    if not isinstance(custom_metrics, list) or len(custom_metrics) > 20:
        raise HTTPException(status_code=422, detail="每个账户在当前数据源最多维护 20 个自定义指标。")
    # A previous UI version accidentally placed custom IDs in `metrics` as
    # well as `custom_metrics`. Drop only those exact duplicated IDs; unknown
    # IDs still fail validation below.
    submitted_custom_ids = {
        item.get("id") for item in custom_metrics
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    for kind in cleaned:
        values = payload.get(kind, {})
        if not isinstance(values, dict):
            raise HTTPException(status_code=422, detail=f"{kind} 配置格式无效。")
        if kind == "metrics":
            values = {key: value for key, value in values.items() if key not in submitted_custom_ids}
        if set(values) - allowed[kind]:
            raise HTTPException(status_code=422, detail=f"{kind} 包含未登记的语义 ID。")
        for semantic_id, item in values.items():
            if not isinstance(item, dict):
                raise HTTPException(status_code=422, detail="语义配置格式无效。")
            if set(item) - {"label", "english_name", "definition", "english_definition", "aliases", "ambiguity_terms"}:
                raise HTTPException(status_code=422, detail="只能维护中英文名称、定义、常用说法和歧义词。")
            label = str(item.get("label", "")).strip()
            english_name = str(item.get("english_name", "")).strip()
            definition = str(item.get("definition", "")).strip()
            english_definition = str(item.get("english_definition", "")).strip()
            aliases = item.get("aliases", [])
            ambiguity_terms = item.get("ambiguity_terms", [])
            if not label or len(label) > 120 or len(english_name) > 120 or len(definition) > 1000 or len(english_definition) > 1000:
                raise HTTPException(status_code=422, detail="名称需填写；名称最多 120 字，中英文定义各最多 1,000 字。")
            if not isinstance(aliases, list) or not isinstance(ambiguity_terms, list) or len(aliases) > 40 or len(ambiguity_terms) > 20:
                raise HTTPException(status_code=422, detail="别名或歧义词数量超出限制。")
            def clean_terms(terms):
                output, seen = [], set()
                for term in terms:
                    text = str(term).strip()
                    normalized = re.sub(r"[\W_]+", "", text.casefold())
                    if not text or len(text) > 80 or len(normalized) < 2:
                        raise HTTPException(status_code=422, detail="每个常用说法至少 2 个有效字符且不超过 80 字。")
                    if normalized not in seen:
                        output.append(text)
                        seen.add(normalized)
                return output
            cleaned[kind][semantic_id] = {
                "label": label, "english_name": english_name, "definition": definition,
                "english_definition": english_definition,
                "aliases": clean_terms(aliases), "ambiguity_terms": clean_terms(ambiguity_terms),
            }
    cleaned_custom = [validate_custom_metric(item, available_views or {}) for item in custom_metrics]
    ids = [item["id"] for item in cleaned_custom]
    if len(ids) != len(set(ids)):
        raise HTTPException(status_code=422, detail="自定义指标 ID 不能重复。")
    cleaned["custom_metrics"] = cleaned_custom
    scope_key, principal = principal_semantic_scope(session)
    row = db.scalar(select(UserSemanticOverride).where(
        UserSemanticOverride.scope_key == scope_key,
        UserSemanticOverride.source_id == source_id,
    ))
    if row is None:
        row = UserSemanticOverride(id=uuid4(), scope_key=scope_key, source_id=source_id, config=cleaned, version=1, **principal)
        db.add(row)
    else:
        row.config = cleaned
        row.version += 1
        row.updated_at = datetime.now(timezone.utc)
    db.commit()
    return {"source_id": source_id, "version": row.version, "config": row.config}


def semantic_aliases(config: dict) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for kind in ("metrics", "dimensions"):
        for semantic_id, item in (config or {}).get(kind, {}).items():
            result.setdefault(semantic_id, []).extend(item.get("aliases", []))
    for item in (config or {}).get("custom_metrics", []):
        result.setdefault(item["id"], []).extend([
            item.get("label", ""), item.get("english_name", ""), *item.get("aliases", []),
        ])
    return result


def semantic_ambiguities(config: dict) -> list[dict]:
    by_term: dict[str, dict] = {}
    for kind in ("metrics", "dimensions"):
        for semantic_id, item in (config or {}).get(kind, {}).items():
            for term in item.get("ambiguity_terms", []):
                key = re.sub(r"[\W_]+", "", term.casefold())
                if not key:
                    continue
                entry = by_term.setdefault(key, {"term": term, "concept_ids": []})
                if semantic_id not in entry["concept_ids"]:
                    entry["concept_ids"].append(semantic_id)
    for item in (config or {}).get("custom_metrics", []):
        for term in item.get("ambiguity_terms", []):
            key = re.sub(r"[\W_]+", "", term.casefold())
            if key:
                entry = by_term.setdefault(key, {"term": term, "concept_ids": []})
                if item["id"] not in entry["concept_ids"]:
                    entry["concept_ids"].append(item["id"])
    return list(by_term.values())


def semantic_labels(config: dict) -> dict[str, dict]:
    custom = {item["id"]: item for item in (config or {}).get("custom_metrics", [])}
    return {**(config or {}).get("metrics", {}), **(config or {}).get("dimensions", {}), **custom}
