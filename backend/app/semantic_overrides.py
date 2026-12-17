"""Validated per-principal semantic presentation overrides."""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.business_semantics import DIMENSION_LABELS, METRIC_LABELS
from app.models import UserSemanticOverride, UserSession, utc_now

DEMO_SOURCE_ID = "ecommerce-sql-demo-v1"
SECTIONS = {"metrics", "dimensions", "tables", "fields"}
TEXT_FIELDS = {"label_zh", "label_en", "description_zh", "description_en", "definition_zh", "definition_en"}


def scope_key(session: UserSession) -> str:
    if session.mode == "user" and session.user_id:
        return f"user:{session.user_id}"
    return f"session:{session.id}"


def get_override(db: Session, session: UserSession, source_id: str) -> UserSemanticOverride | None:
    return db.scalar(select(UserSemanticOverride).where(
        UserSemanticOverride.scope_key == scope_key(session),
        UserSemanticOverride.source_id == source_id,
    ))


def serialize_override(entry: UserSemanticOverride | None) -> dict[str, Any]:
    return {"config": entry.config if entry else {}, "version": entry.version if entry else 1,
            "updated_at": entry.updated_at.isoformat() if entry else None}


def save_override(db: Session, session: UserSession, source_id: str, config: dict[str, Any], *, allowed_metrics: set[str], allowed_dimensions: set[str], allowed_tables: set[str], allowed_fields: set[str]) -> UserSemanticOverride:
    if set(config) - SECTIONS:
        raise ValueError("只允许维护指标、维度、表和字段的展示语义。")
    clean: dict[str, Any] = {section: {} for section in SECTIONS}
    allowed = {"metrics": allowed_metrics, "dimensions": allowed_dimensions, "tables": allowed_tables, "fields": allowed_fields}
    for section, items in config.items():
        if not isinstance(items, dict) or len(items) > 150:
            raise ValueError("语义配置格式不正确或条目过多。")
        for key, item in items.items():
            if key not in allowed[section] or not isinstance(item, dict):
                raise ValueError(f"{section} 中包含当前数据源未授权的条目。")
            row: dict[str, Any] = {}
            for field in TEXT_FIELDS:
                value = item.get(field, "")
                if not isinstance(value, str) or len(value) > 500:
                    raise ValueError("名称和说明必须是 500 字以内的文本。")
                row[field] = value.strip()
            if section in {"metrics", "dimensions"}:
                for field in ("aliases_zh", "aliases_en"):
                    values = item.get(field, [])
                    if not isinstance(values, list) or len(values) > 30 or any(not isinstance(value, str) or len(value.strip()) > 80 for value in values):
                        raise ValueError("常用说法最多 30 项，每项不超过 80 个字符。")
                    row[field] = list(dict.fromkeys(value.strip() for value in values if value.strip()))
            clean[section][key] = row
    key = scope_key(session)
    entry = db.scalar(select(UserSemanticOverride).where(UserSemanticOverride.scope_key == key, UserSemanticOverride.source_id == source_id))
    if entry is None:
        entry = UserSemanticOverride(scope_key=key, owner_user_id=session.user_id if session.mode == "user" else None,
                                     session_id=session.id if session.mode == "demo" else None,
                                     source_id=source_id, config=clean, version=2, updated_at=utc_now())
        db.add(entry)
    else:
        entry.config = clean
        entry.version += 1
        entry.updated_at = utc_now()
    db.commit()
    db.refresh(entry)
    return entry


def aliases_from_override(config: dict[str, Any]) -> dict[str, list[str]]:
    aliases: dict[str, list[str]] = {}
    for section in ("metrics", "dimensions"):
        for semantic_id, item in (config.get(section) or {}).items():
            aliases[semantic_id] = [*(item.get("aliases_zh") or []), *(item.get("aliases_en") or [])]
    return aliases


def labels_from_override(config: dict[str, Any]) -> dict[str, dict[str, str]]:
    result = {"metrics": {}, "dimensions": {}}
    for section, defaults in (("metrics", METRIC_LABELS), ("dimensions", DIMENSION_LABELS)):
        for semantic_id, item in (config.get(section) or {}).items():
            label = item.get("label_zh") or defaults.get(semantic_id, semantic_id)
            result[section][semantic_id] = label
    return result


def descriptions_from_override(config: dict[str, Any]) -> dict[str, dict[str, dict[str, str]]]:
    result: dict[str, dict[str, dict[str, str]]] = {"metrics": {}, "dimensions": {}}
    for section in result:
        for semantic_id, item in (config.get(section) or {}).items():
            result[section][semantic_id] = {key: item.get(key, "") for key in ("label_en", "description_zh", "description_en", "definition_zh", "definition_en")}
    return result


def default_catalog() -> dict[str, Any]:
    return {
        "metrics": {key: {"label_zh": label, "label_en": "", "description_zh": "", "description_en": "", "definition_zh": "", "definition_en": "", "aliases_zh": [], "aliases_en": []} for key, label in METRIC_LABELS.items()},
        "dimensions": {key: {"label_zh": label, "label_en": "", "description_zh": "", "description_en": "", "aliases_zh": [], "aliases_en": []} for key, label in DIMENSION_LABELS.items()},
    }
