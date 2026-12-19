"""Versioned e-commerce vocabulary and metric semantics for query planning.

This catalog helps translate business language into stable semantic IDs. It never
selects physical dataset fields; confirmed dataset mappings remain authoritative.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from app.metric_catalog import METRICS

CATALOG_VERSION = "2026-12-13.1"

# Canonical public labels are keyed by semantic IDs. Physical database names
# belong to a source profile below and must never become QueryPlan IDs.
METRIC_LABELS: dict[str, str] = {
    "sales_amount": "销售额",
    "net_sales_amount": "净销售额",
    "order_count": "有效订单数",
    "average_order_value": "客单价",
    "profit": "利润",
    "refund_amount": "退款金额",
    "visitor_count": "访客数 / 访问量",
    "conversion_rate": "转化率",
}

DIMENSION_LABELS: dict[str, str] = {
    "region": "区域（大区）",
    "province": "省份",
    "city": "城市",
    "channel": "销售渠道",
    "category": "商品品类",
    "product": "商品名称",
    "product_code": "商品编码",
    "store": "门店 / 店铺",
    "store_type": "门店类型",
    "customer_type": "客户类型",
    "order_status": "订单状态",
    "date": "日期",
}

# Source-specific capability and physical-schema binding for the fixed SQL
# demo database. Metric/dimension IDs remain the same across data sources;
# availability and SQL columns are deliberately source-scoped.
SQL_DEMO_PROFILE: dict[str, Any] = {
    "id": "business_demo_postgresql",
    "name": "电商 SQL 演示库",
    "simulated": True,
    "metrics": {
        "sales_amount": {
            "unit": "CNY",
            "order_expression": "SUM(sales_amount)",
            "item_expression": "SUM(line_amount)",
            "formula": "有效订单商品成交金额合计（退款前，人民币）",
        },
        "net_sales_amount": {
            "unit": "CNY",
            "order_expression": "SUM(net_sales_amount)",
            "item_expression": "SUM(net_sales_amount)",
            "formula": "有效订单商品成交金额 − 已确认成功退款金额（人民币）",
        },
        "order_count": {
            "unit": "count",
            "order_expression": "COUNT(DISTINCT order_id)",
            "item_expression": "COUNT(DISTINCT order_id)",
            "formula": "按唯一订单编号去重；仅纳入已支付、已发货、已完成、部分退款、已退款订单",
        },
        "average_order_value": {
            "unit": "CNY",
            "order_expression": "SUM(net_sales_amount) / NULLIF(COUNT(DISTINCT order_id), 0)",
            "item_expression": "SUM(net_sales_amount) / NULLIF(COUNT(DISTINCT order_id), 0)",
            "formula": "净销售额 ÷ 有效订单数（唯一订单编号去重）",
        },
        "profit": {
            "unit": "CNY",
            "order_expression": "SUM(contribution_profit)",
            "item_expression": "SUM(contribution_profit)",
            "formula": "演示库贡献利润 = 净销售额 − 销售成本 − 平台费用 − 履约成本 − 营销成本；模拟账本口径",
        },
        "refund_amount": {
            "unit": "CNY",
            "order_expression": "SUM(refund_amount)",
            "item_expression": "SUM(confirmed_refund_amount)",
            "formula": "已确认成功退款金额合计（人民币）",
        },
    },
    "dimensions": {
        "date": {"column": "order_date", "operations": ["time_filter", "trend", "comparison", "group"]},
        "region": {"column": "sales_region", "operations": ["filter", "group", "drill"]},
        "channel": {"column": "sales_channel", "operations": ["filter", "group", "drill"]},
        "category": {"column": "category", "operations": ["filter", "group", "drill"], "grain": "item"},
        "product": {"column": "product_name", "operations": ["filter", "group", "detail"], "grain": "item"},
    },
    "unavailable_metrics": {
        "visitor_count": "演示库没有访客/流量表。",
        "conversion_rate": "演示库没有与订单统计范围可可靠关联的访客/流量分母，不提供转化率。",
    },
    "valid_order_statuses": ["paid", "shipped", "completed", "partially_refunded", "refunded"],
    "excluded_order_statuses": ["pending_payment", "cancelled", "closed"],
    "refund_order_policy": "退款订单仍属于有效订单；只汇总 refund_status='succeeded' 的退款。",
}

# Extra conversational terms supplement the canonical field-mapping aliases in
# Metric catalog aliases. Keep ambiguous terms separate so they can never silently map.
EXTRA_ALIASES: dict[str, tuple[str, ...]] = {
    "sales_amount": ("GMV", "成交总额", "销售总额", "销售总金额", "gross merchandise value", "gross sales"),
    "net_sales_amount": ("净销额", "净成交额", "实收", "实付", "到账金额", "回款金额", "回款", "net sales", "paid amount"),
    "order_count": ("有效订单量", "订单量", "成交单量", "成交笔数", "有效单量", "order volume", "number of orders"),
    "average_order_value": ("AOV", "平均订单金额", "平均每单金额", "每单金额", "单均金额", "平均客单"),
    "profit": ("盈利", "利润额", "profit amount"),
    "refund_amount": ("退货退款", "售后退款", "退款额", "refund value"),
    "visitor_count": ("UV", "独立访客", "访客量", "访问人数", "visitor volume"),
    "conversion_rate": ("转化率", "成交转化率", "购买转化率", "conversion rate", "conversion_rate"),
    "goods_cost": ("货品成本", "采购成本", "进货成本", "product cost"),
    "shipping_cost": ("运费成本", "配送成本", "物流费用", "freight cost"),
    "platform_fee": ("平台佣金", "平台服务费", "交易佣金", "commission fee"),
    "marketing_cost": ("广告费", "推广费", "投放费用", "广告消耗", "ad spend"),
    "date": ("交易日期", "成交时间", "支付时间", "下单时间", "业务日", "trade date"),
    "region": ("大区", "地区", "区域名称", "area", "sales region"),
    "channel": ("渠道", "销售平台", "订单来源", "平台渠道", "source channel"),
    "category": ("类目", "商品类别", "产品类别", "item category"),
    "product": ("SKU", "货号", "商品标题", "产品名称", "item name"),
    "store": ("店铺", "网店", "店铺名称", "shop"),
    "store_type": ("店铺类型", "门店类别", "shop type"),
    "customer_type": ("客群", "会员类型", "客户分层", "customer segment"),
    "order_status": ("交易状态", "支付状态", "trade status"),
}

AMBIGUOUS_TERMS: dict[str, dict[str, Any]] = {
    "成交额": {
        "concept_ids": ["sales_amount", "net_sales_amount"],
        "clarifying_question": "你说的“成交额”是指销售额（退款前），还是净销售额（按净销售额口径）？",
        "disambiguators": ("成交总额", "销售总额", "净成交额", "净销售额", "净销额"),
    },
    "成交金额": {
        "concept_ids": ["sales_amount", "net_sales_amount"],
        "clarifying_question": "你说的“成交金额”是指销售额（退款前），还是净销售额（按净销售额口径）？",
        "disambiguators": ("净成交金额", "净销售额", "净销额", "销售额"),
    },
    "业绩": {
        "concept_ids": ["sales_amount", "net_sales_amount", "profit"],
        "clarifying_question": "你想查看销售额、净销售额，还是利润？",
        "disambiguators": ("销售额", "净销售额", "净销额", "利润", "毛利"),
    },
}

UNSUPPORTED_TERMS: dict[str, str] = {
    "销量": "“销量”可能指商品件数或订单数；当前语义模型没有独立的商品件数指标。你可以改问销售额或有效订单数。",
    "销售件数": "当前数据集的语义模型没有已确认的商品件数字段，暂时不能回答销售件数。可以改问销售额或有效订单数。",
    "商品件数": "当前数据集的语义模型没有已确认的商品件数字段，暂时不能回答商品件数。可以改问销售额或有效订单数。",
}

METRIC_SEMANTICS: dict[str, dict[str, Any]] = {
    "sales_amount": {"kind": "metric", "unit": "CNY", "aggregation": "sum", "grain": "金额字段所在的记录粒度；商品明细表通常一行一商品明细。", "definition": "销售金额字段的合计，退款前口径。", "dependencies": ["sales_amount"], "caveat": "与净销售额分开统计，不自动扣除退款。"},
    "net_sales_amount": {"kind": "metric", "unit": "CNY", "aggregation": "sum", "grain": "金额字段所在的记录粒度；跨订单时按已确认净销售额字段汇总。", "definition": "净销售额字段合计；演示数据按销售额减退款金额。", "dependencies": ["net_sales_amount"], "caveat": "不与销售额字段互相替代。"},
    "order_count": {"kind": "metric", "unit": "count", "aggregation": "distinct_count", "grain": "唯一订单粒度；商品明细行不能直接计行数。", "definition": "按唯一订单编号去重；有已确认状态字段时排除可识别的取消或作废订单。", "dependencies": ["order_id"], "optional_dependencies": ["order_status"], "caveat": "不同商品/区域分组的去重订单数可能重叠，不能默认相加。"},
    "average_order_value": {"kind": "metric", "unit": "CNY", "aggregation": "ratio", "grain": "当前查询范围内整体净销售额除以唯一有效订单数，不平均行级客单价。", "definition": "净销售额 ÷ 有效订单数。", "dependencies": ["net_sales_amount", "order_id"], "caveat": "缺任一依赖时不可计算。"},
    "profit": {"kind": "metric", "unit": "CNY", "aggregation": "sum_or_formula", "grain": "当前数据记录粒度；直接利润字段优先，否则组件成本应与收入处于可加总的同一粒度。", "definition": "优先汇总已确认利润字段；否则净销售额减商品、物流、平台及营销成本。", "dependencies": ["profit"], "fallback_dependencies": ["net_sales_amount", "goods_cost", "shipping_cost", "platform_fee", "marketing_cost"], "caveat": "成本字段不完整或粒度不匹配时不估算利润。"},
    "refund_amount": {"kind": "metric", "unit": "CNY", "aggregation": "sum", "grain": "退款金额字段所在的记录粒度。", "definition": "已确认退款金额字段合计。", "dependencies": ["refund_amount"], "caveat": "退款状态或退款明细不完整时，结果受数据源口径限制。"},
    "visitor_count": {"kind": "metric", "unit": "count", "aggregation": "source_defined", "grain": "访客去重与日期/渠道等维度必须由数据源明确提供；不可把订单明细重复的访客值直接求和。", "definition": "数据源已确认的访客数或访问量。", "dependencies": ["visitor_count"], "caveat": "当前 SQL 演示库不提供该指标。"},
    "conversion_rate": {"kind": "metric", "unit": "percent", "aggregation": "ratio", "grain": "订单数与访客数必须处于相同日期/渠道等统计范围且分母不得因明细行重复累计。", "definition": "有效订单数 ÷ 访客数/访问量。", "dependencies": ["order_id", "visitor_count"], "caveat": "访客口径或粒度未确认时不可计算。"},
}

DIMENSION_SEMANTICS: dict[str, dict[str, Any]] = {
    "date": {"kind": "dimension", "definition": "用于时间筛选、趋势和周期对比的已确认业务日期。", "operations": ["time_filter", "trend", "comparison"]},
    "region": {"kind": "dimension", "definition": "数据集中已确认的区域/大区字段。", "operations": ["filter", "group", "drill"]},
    "province": {"kind": "dimension", "definition": "已确认的省份字段。", "operations": ["filter", "group", "drill"]},
    "city": {"kind": "dimension", "definition": "已确认的城市字段。", "operations": ["filter", "group", "drill"]},
    "channel": {"kind": "dimension", "definition": "已确认的销售渠道或来源平台字段。", "operations": ["filter", "group", "drill"]},
    "category": {"kind": "dimension", "definition": "已确认的商品品类字段。", "operations": ["filter", "group", "drill"]},
    "product": {"kind": "dimension", "definition": "已确认的商品名称或商品编码字段。", "operations": ["group", "detail"]},
    "product_code": {"kind": "dimension", "definition": "已确认的商品编码字段。", "operations": ["group", "detail"]},
    "store": {"kind": "dimension", "definition": "已确认的门店或店铺名称字段。", "operations": ["filter", "group", "drill"]},
    "store_type": {"kind": "dimension", "definition": "已确认的门店类型字段。", "operations": ["filter", "group", "drill"]},
    "customer_type": {"kind": "dimension", "definition": "已确认的客户类型或客群字段。", "operations": ["filter", "group", "drill"]},
    "order_status": {"kind": "dimension", "definition": "订单状态字段，仅按已配置的有效订单状态规则过滤。", "operations": ["status_filter"]},
}


def normalize_term(value: str) -> str:
    return re.sub(r"[^\w\u3400-\u9fff]+", "", value.casefold())


def _question_mentions(question: str, aliases: list[str]) -> list[str]:
    normalized_question = normalize_term(question)
    candidates = {normalize_term(alias): alias for alias in aliases if len(normalize_term(alias)) >= 2}
    found = [alias for normalized, alias in candidates.items() if normalized and normalized in normalized_question]
    # Prefer longer forms: “净销售额” should not also be interpreted as “销售额”.
    found.sort(key=lambda item: (-len(normalize_term(item)), normalize_term(item)))
    selected: list[str] = []
    occupied: list[tuple[int, int]] = []
    for alias in found:
        needle = normalize_term(alias)
        cursor = 0
        while (start := normalized_question.find(needle, cursor)) >= 0:
            end = start + len(needle)
            cursor = start + 1
            if any(start < prior_end and end > prior_start for prior_start, prior_end in occupied):
                continue
            selected.append(alias)
            occupied.append((start, end))
            break
    return selected


def retrieve_business_context(
    question: str,
    *,
    account_aliases: dict[str, list[str]] | None = None,
    account_ambiguities: list[dict[str, Any]] | None = None,
    resolved_terms: dict[str, str] | None = None,
    custom_metrics: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Retrieve only vocabulary relevant to one question, with auditable sources."""
    account_aliases = account_aliases or {}
    resolved_terms = {normalize_term(term): concept_id for term, concept_id in (resolved_terms or {}).items()}
    matched: list[dict[str, str]] = []
    concepts: set[str] = set()
    matched_alias_ids: dict[str, set[str]] = defaultdict(set)
    # An explicit account alias is authoritative within that account. If a
    # custom term overlaps a built-in alias for another metric (for example,
    # the user maps "GP" to sales_amount), do not also apply the built-in
    # interpretation. Collisions between multiple account mappings remain
    # visible and are handled by the planner's clarification guard.
    account_alias_targets: dict[str, set[str]] = defaultdict(set)
    for semantic_id, aliases in account_aliases.items():
        for alias in aliases:
            normalized = normalize_term(alias)
            if len(normalized) >= 2:
                account_alias_targets[normalized].add(semantic_id)
    metric_by_key = {metric["key"]: metric for metric in METRICS}
    custom_metric_by_key = {str(item.get("id")): item for item in (custom_metrics or []) if item.get("id")}
    metric_by_key.update({key: {"key": key, "aliases": []} for key in custom_metric_by_key})
    normalized_question = normalize_term(question)
    for key in dict.fromkeys([*metric_by_key, *EXTRA_ALIASES]):
        metric = metric_by_key.get(key, {})
        aliases = [*metric.get("aliases", []), *EXTRA_ALIASES.get(key, ())]
        for alias in _question_mentions(question, aliases):
            normalized_alias = normalize_term(alias)
            # Prefer the user's complete custom alias over a shorter built-in
            # term embedded inside it (e.g. "验收销售额" contains "销售额").
            # Otherwise both concepts reach the planner and it can select the
            # standard sales metric instead of the custom one.
            covered_by_longer_account_alias = any(
                len(account_term) > len(normalized_alias)
                and normalized_alias in account_term
                and account_term in normalized_question
                for account_term in account_alias_targets
            )
            if covered_by_longer_account_alias:
                continue
            if normalized_alias in resolved_terms and resolved_terms[normalized_alias] != key:
                continue
            if normalized_alias in account_alias_targets and normalized_alias not in resolved_terms:
                continue
            matched.append({"term": alias, "concept_id": key, "source": "clarification" if normalized_alias in resolved_terms else "built_in"})
            concepts.add(key)
            matched_alias_ids[normalized_alias].add(key)
        for alias in _question_mentions(question, account_aliases.get(key, [])):
            normalized_alias = normalize_term(alias)
            if normalized_alias in resolved_terms and resolved_terms[normalized_alias] != key:
                continue
            matched.append({"term": alias, "concept_id": key, "source": "clarification" if normalized_alias in resolved_terms else "account_alias"})
            concepts.add(key)
            matched_alias_ids[normalized_alias].add(key)

    for normalized_term, concept_id in resolved_terms.items():
        if normalized_term not in normalize_term(question):
            continue
        if concept_id not in metric_by_key and concept_id not in DIMENSION_SEMANTICS:
            continue
        if not any(normalize_term(item["term"]) == normalized_term and item["concept_id"] == concept_id for item in matched):
            matched.append({"term": normalized_term, "concept_id": concept_id, "source": "clarification"})
            concepts.add(concept_id)
            matched_alias_ids[normalized_term].add(concept_id)

    # Relative time language semantically refers to the confirmed date dimension.
    if re.search(r"(?:最近|近|过去|前)\s*\d+\s*(?:天|日|周|个月|月|年)|(?:本|上|去年|今年)(?:周|月|季度|年)|趋势|按日|按天|按周|按月", question):
        concepts.add("date")
        matched.append({"term": "时间范围/趋势", "concept_id": "date", "source": "built_in"})

    ambiguous: list[dict[str, Any]] = []
    norm_question = normalize_term(question)
    for term, item in AMBIGUOUS_TERMS.items():
        norm_term = normalize_term(term)
        if norm_term not in norm_question:
            continue
        if norm_term in resolved_terms:
            continue
        starts: list[int] = []
        cursor = 0
        while (index := norm_question.find(norm_term, cursor)) >= 0:
            starts.append(index)
            cursor = index + len(norm_term)
        # A modifier only resolves this occurrence when it forms one compound
        # phrase (e.g. 净成交金额). A different metric elsewhere in the sentence
        # must not silently disambiguate the ambiguous phrase.
        resolved_spans = [
            (norm_question.find(normalize_term(word)), norm_question.find(normalize_term(word)) + len(normalize_term(word)))
            for word in item["disambiguators"]
            if normalize_term(word) and normalize_term(word) in norm_question
        ]
        all_occurrences_resolved = bool(starts) and all(
            any(start >= left and start + len(norm_term) <= right for left, right in resolved_spans)
            for start in starts
        )
        if all_occurrences_resolved:
            continue
        ambiguous.append({"term": term, "candidate_ids": item["concept_ids"], "clarifying_question": item["clarifying_question"]})
        matched.append({"term": term, "concept_id": "ambiguous", "source": "built_in"})

    for item in account_ambiguities or []:
        term = str(item.get("term", "")).strip()
        normalized_term = normalize_term(term)
        if not normalized_term or normalized_term not in norm_question:
            continue
        if normalized_term in resolved_terms:
            continue
        candidate_ids = [key for key in item.get("concept_ids", []) if key in metric_by_key]
        if not candidate_ids:
            continue
        if any(entry.get("term") == term for entry in ambiguous):
            continue
        candidate_labels = [custom_metric_by_key.get(key, {}).get("label") or METRIC_LABELS.get(key, key) for key in candidate_ids]
        options = "、".join(dict.fromkeys(candidate_labels))
        ambiguous.append({
            "term": term,
            "candidate_ids": candidate_ids,
            "clarifying_question": f"你提到的“{term}”可能指{options}。你想按哪个指标查询？请回复指标名称。",
        })
        matched.append({"term": term, "concept_id": "ambiguous", "source": "account_semantic"})

    unsupported = next((message for term, message in UNSUPPORTED_TERMS.items() if normalize_term(term) in norm_question), None)
    definitions = {key: value for key, value in METRIC_SEMANTICS.items() if key in concepts}
    definitions.update({key: {"kind": "metric", "definition": item.get("definition", ""), "custom": True} for key, item in custom_metric_by_key.items() if key in concepts})
    definitions.update({key: value for key, value in DIMENSION_SEMANTICS.items() if key in concepts})
    collisions = [
        {"term": term, "concept_ids": sorted(ids)}
        for term, ids in matched_alias_ids.items() if len(ids) > 1
    ]
    # Include standard field-header aliases only when they were actually mentioned.
    return {
        "catalog_version": CATALOG_VERSION,
        "matched_terms": matched[:24],
        "matched_concept_ids": sorted(concepts),
        "matched_definitions": definitions,
        "ambiguities": ambiguous,
        "alias_collisions": collisions,
        "unsupported_term_reason": unsupported,
    }


def detect_alias_collisions(question: str, account_aliases: dict[str, list[str]] | None = None) -> list[dict[str, Any]]:
    """Find account aliases or built-in aliases that point to multiple concepts."""
    by_term: dict[str, set[str]] = defaultdict(set)
    display: dict[str, str] = {}
    account_aliases = account_aliases or {}
    for metric in METRICS:
        key = metric["key"]
        for term in [*metric.get("aliases", []), *EXTRA_ALIASES.get(key, ()), *account_aliases.get(key, [])]:
            normalized = normalize_term(term)
            if len(normalized) < 2 or normalized not in normalize_term(question):
                continue
            by_term[normalized].add(key)
            display[normalized] = term
    return [{"term": display[term], "concept_ids": sorted(keys)} for term, keys in by_term.items() if len(keys) > 1]


def resolve_business_clarification(
    ambiguities: list[dict[str, Any]],
    collisions: list[dict[str, Any]],
    reply: str,
    *,
    account_aliases: dict[str, list[str]] | None = None,
) -> dict[str, str]:
    """Resolve only ambiguity terms whose clarification names one candidate clearly."""
    normalized_reply = normalize_term(reply)
    if not normalized_reply:
        return {}
    account_aliases = account_aliases or {}
    metric_by_key = {metric["key"]: metric for metric in METRICS}
    records = [*ambiguities, *collisions]
    resolved: dict[str, str] = {}
    for item in records:
        term = str(item.get("term", "")).strip()
        normalized_term = normalize_term(term)
        candidates = item.get("candidate_ids") or item.get("concept_ids") or []
        if not term or not normalized_term or len(candidates) < 2:
            continue
        candidate_matches: list[tuple[int, str]] = []
        for concept_id in candidates:
            aliases = [METRIC_LABELS.get(concept_id, ""), DIMENSION_LABELS.get(concept_id, "")]
            metric = metric_by_key.get(concept_id)
            if metric:
                aliases.extend(metric.get("aliases", []))
            aliases.extend(EXTRA_ALIASES.get(concept_id, ()))
            aliases.extend(account_aliases.get(concept_id, []))
            lengths = [
                len(normalized_alias)
                for alias in aliases
                if (normalized_alias := normalize_term(str(alias)))
                and normalized_alias != normalized_term
                and normalized_alias in normalized_reply
            ]
            if lengths:
                candidate_matches.append((max(lengths), concept_id))
        if not candidate_matches:
            continue
        longest = max(length for length, _ in candidate_matches)
        selected = {concept_id for length, concept_id in candidate_matches if length == longest}
        if len(selected) == 1:
            resolved[term] = next(iter(selected))
    return resolved
