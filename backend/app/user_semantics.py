from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import UserMetricAlias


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
