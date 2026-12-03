"""重叠命中打分引擎：纯函数，不依赖存储与 Web 框架，便于单测与复算。

核心约定
--------
* 原文按换行切段落，按中文/英文句末标点切句子；每个命中带全局字符偏移、
  段落序号、句子序号与上下文片段，保证不同段落的独立命中可分别定位。
* 同一词条在原文中的每一次出现都是一条独立命中；不同词条区间相交时形成
  重叠组，组内按「同一次词表发布给出的命中口径」选择计分命中：

  - ``longest_span``：重叠区间只计最长词条（短词留痕但不计分）；
  - ``sum_all``：重叠命中全部计分，权重逐项合计；
  - ``priority``：重叠区间只计优先级最高的词条（同级取最长）。

* 所有结果都可凭冻结的发布快照 + 原文重新计算，``recompute`` 用于回执复算。
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

#: 支持的重叠命中口径及其人类可读说明。
POLICY_LABELS: dict[str, str] = {
    "longest_span": "重叠取最长：重叠区间只计最长命中词条，短词保留命中痕迹但不计分",
    "sum_all": "重叠全计：重叠命中全部按权重计分，合计为各命中贡献之和",
    "priority": "优先级制胜：重叠区间只计词条优先级最高者，同优先级取最长",
}

#: 接口入参里可能出现的中英文口径别名，统一归一到内部 code。
POLICY_ALIASES: dict[str, str] = {
    "longest_span": "longest_span",
    "longest": "longest_span",
    "longest_match": "longest_span",
    "longest_wins": "longest_span",
    "longest_coverage": "longest_span",
    "max_span": "longest_span",
    "最长": "longest_span",
    "最长匹配": "longest_span",
    "最长覆盖": "longest_span",
    "最长优先": "longest_span",
    "取最长": "longest_span",
    "重叠取最长": "longest_span",
    "longest_span_policy": "longest_span",
    "sum_all": "sum_all",
    "sum": "sum_all",
    "all": "sum_all",
    "all_hits": "sum_all",
    "overlap_sum": "sum_all",
    "累计": "sum_all",
    "累加": "sum_all",
    "全部计分": "sum_all",
    "全部计权": "sum_all",
    "重叠全部计权": "sum_all",
    "重叠合计": "sum_all",
    "priority": "priority",
    "priority_first": "priority",
    "by_priority": "priority",
    "优先级": "priority",
    "优先级制胜": "priority",
    "按优先级": "priority",
}

_TERM_KEY_ALIASES = {
    "keyword": "keyword",
    "term": "keyword",
    "word": "keyword",
    "关键词": "keyword",
    "词条": "keyword",
    "词": "keyword",
    "keyword_text": "keyword",
    "category": "category",
    "mapping_category": "category",
    "映射类别": "category",
    "类别": "category",
    "分类": "category",
    "weight": "weight",
    "weight_coefficient": "weight",
    "权重系数": "weight",
    "权重": "weight",
    "分值": "weight",
    "score": "weight",
    "points": "weight",
    "match_mode": "match_mode",
    "matching_mode": "match_mode",
    "匹配模式": "match_mode",
    "匹配方式": "match_mode",
    "priority": "priority",
    "优先级": "priority",
    "term_id": "term_id",
    "id": "term_id",
    "编号": "term_id",
}

_MATCH_MODES = {"contains", "exact", "regex"}
_SENTENCE_SPLIT_RE = re.compile(r"[^。！？!?；;…\n]+[。！？!?；;…]*")
_WORD_CHAR_RE = re.compile(r"[\w一-鿿]")


def normalize_policy(value: Any, default: str = "longest_span") -> str:
    """把任意口径写法归一为内部 policy code；无法识别时抛出 ValueError。"""
    if value is None or str(value).strip() == "":
        return default
    key = str(value).strip().lower()
    if key in POLICY_LABELS:
        return key
    if key in POLICY_ALIASES:
        return POLICY_ALIASES[key]
    # 中文别名大小写无关后再试一次原样
    raw = str(value).strip()
    if raw in POLICY_ALIASES:
        return POLICY_ALIASES[raw]
    raise ValueError(
        f"未知重叠命中口径：{value!r}，支持：{', '.join(POLICY_LABELS)}"
    )


def _number(value: Any, default: float = 0.0) -> float:
    if value is None or str(value).strip() == "":
        return default
    try:
        num = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return default
    return int(num) if num == int(num) else num


def _weight_number(value: Any) -> float:
    num = _number(value, 0.0)
    if num < 0:
        raise ValueError(f"词条权重不能为负数：{value!r}")
    return num


def normalize_term(raw: dict[str, Any], index: int) -> dict[str, Any]:
    """把外部入参的词条（支持中文字段名）归一为发布快照内的标准结构。"""
    mapped: dict[str, Any] = {}
    for key, value in raw.items():
        target = _TERM_KEY_ALIASES.get(str(key).strip().lower())
        if target is None:
            # 中文字段名不做 lower 映射时直接按原 key 再查一次
            target = _TERM_KEY_ALIASES.get(str(key).strip())
        if target is not None:
            mapped[target] = value
    keyword = str(mapped.get("keyword") or "").strip()
    if not keyword:
        raise ValueError(f"第 {index + 1} 个词条缺少关键词")
    mode = str(mapped.get("match_mode") or "contains").strip().lower()
    if mode not in _MATCH_MODES:
        raise ValueError(
            f"词条「{keyword}」匹配模式非法：{mode!r}，支持 contains/exact/regex"
        )
    if mode == "regex":
        try:
            re.compile(keyword)
        except re.error as exc:
            raise ValueError(f"词条「{keyword}」的正则表达式无效：{exc}") from exc
    term_id = str(mapped.get("term_id") or f"KW-{index + 1:03d}").strip()
    return {
        "term_id": term_id,
        "keyword": keyword,
        "category": str(mapped.get("category") or "未分类").strip(),
        "weight": _weight_number(mapped.get("weight", 0)),
        "match_mode": mode,
        "priority": _number(mapped.get("priority", 0), 0.0),
        "order": index,
    }


def normalize_terms(raw_terms: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_terms, list) or not raw_terms:
        raise ValueError("词表至少需要包含一个词条")
    terms = [normalize_term(item, i) for i, item in enumerate(raw_terms)]
    seen: dict[str, str] = {}
    for term in terms:
        if term["keyword"] in seen:
            raise ValueError(f"同一次发布内关键词重复：「{term['keyword']}」")
        seen[term["keyword"]] = term["term_id"]
    return terms


def normalize_threshold(value: Any) -> float | None:
    if value is None or str(value).strip() == "":
        return None
    return _number(value, 0.0)


def split_segments(text: str) -> list[dict[str, Any]]:
    """切分段落与句子，返回带全局偏移的段落结构。

    段落以一个或多个换行分隔；句子按句末标点切分。偏移均相对于原始全文。
    """
    paragraphs: list[dict[str, Any]] = []
    for para_index, match in enumerate(re.finditer(r"[^\n]+", text)):
        para_text = match.group(0)
        para_start = match.start()
        sentences: list[dict[str, Any]] = []
        for sent_index, sm in enumerate(_SENTENCE_SPLIT_RE.finditer(para_text)):
            sent_text = sm.group(0)
            if not sent_text.strip():
                continue
            sentences.append(
                {
                    "sentence_index": sent_index,
                    "start": para_start + sm.start(),
                    "end": para_start + sm.end(),
                    "text": sent_text,
                }
            )
        paragraphs.append(
            {
                "paragraph_index": para_index,
                "start": para_start,
                "end": para_start + len(para_text),
                "text": para_text,
                "sentences": sentences,
            }
        )
    return paragraphs


def _locate(segments: list[dict[str, Any]], pos: int) -> tuple[int, int]:
    """根据全局偏移反查 (段落序号, 句子序号)；找不到时回退到最近段落。"""
    for para in segments:
        if para["start"] <= pos < para["end"] or (
            pos == para["end"] and para is segments[-1]
        ):
            for sent in para["sentences"]:
                if sent["start"] <= pos < sent["end"]:
                    return para["paragraph_index"], sent["sentence_index"]
            return para["paragraph_index"], -1
    return 0, -1


def _is_word_boundary(text: str, pos: int) -> bool:
    if pos <= 0 or pos >= len(text):
        return True
    return not _WORD_CHAR_RE.match(text[pos])


def _find_occurrences(text: str, term: dict[str, Any]) -> list[tuple[int, int]]:
    """返回单个词条在原文中的全部出现区间（同词条内互不重叠）。"""
    keyword = term["keyword"]
    mode = term["match_mode"]
    spans: list[tuple[int, int]] = []
    if mode == "regex":
        for m in re.finditer(keyword, text):
            spans.append((m.start(), m.end()))
        return spans
    if mode == "exact":
        start = text.find(keyword)
        while start != -1:
            end = start + len(keyword)
            if _is_word_boundary(text, start) and _is_word_boundary(text, end):
                spans.append((start, end))
            start = text.find(keyword, start + 1)
        return spans
    # contains：默认子串包含，逐次前进避免死循环
    start = text.find(keyword)
    while start != -1:
        spans.append((start, start + len(keyword)))
        start = text.find(keyword, start + len(keyword))
    return spans


def _excerpt(text: str, start: int, end: int, radius: int = 12) -> str:
    left = max(0, start - radius)
    right = min(len(text), end + radius)
    snippet = text[left:right]
    return ("…" if left > 0 else "") + snippet + ("…" if right < len(text) else "")


def find_hits(text: str, terms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """找出全部原始命中并分配稳定 hit_id，按位置排序。"""
    segments = split_segments(text)
    raw: list[dict[str, Any]] = []
    for term in terms:
        for start, end in _find_occurrences(text, term):
            para_index, sent_index = _locate(segments, start)
            raw.append(
                {
                    "term_id": term["term_id"],
                    "keyword": term["keyword"],
                    "category": term["category"],
                    "weight": term["weight"],
                    "priority": term["priority"],
                    "match_mode": term["match_mode"],
                    "term_order": term["order"],
                    "start": start,
                    "end": end,
                    "length": end - start,
                    "matched_text": text[start:end],
                    "paragraph_index": para_index,
                    "sentence_index": sent_index,
                    "excerpt": _excerpt(text, start, end),
                }
            )
    raw.sort(key=lambda h: (h["start"], -h["length"], h["term_order"]))
    for seq, hit in enumerate(raw, start=1):
        hit["hit_id"] = f"H{seq:03d}"
    return raw


def _build_groups(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把区间相交的命中聚成重叠组（端点相接不算重叠）。"""
    groups: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    group_end = -1
    for hit in hits:
        if current and hit["start"] < group_end:
            current.append(hit)
            group_end = max(group_end, hit["end"])
        else:
            if current:
                groups.append(current)
            current = [hit]
            group_end = hit["end"]
    if current:
        groups.append(current)

    result: list[dict[str, Any]] = []
    for group_seq, members in enumerate(groups, start=1):
        group_id = f"G{group_seq:03d}"
        for hit in members:
            hit["overlap_group"] = group_id if len(members) > 1 else None
        result.append(
            {
                "group_id": group_id,
                "hit_ids": [h["hit_id"] for h in members],
                "keywords": [h["keyword"] for h in members],
                "span": [min(h["start"] for h in members), max(h["end"] for h in members)],
                "overlap": len(members) > 1,
            }
        )
    return result


def _choose_winner(members: list[dict[str, Any]], policy: str) -> dict[str, Any]:
    def sort_key(h: dict[str, Any]):
        if policy == "priority":
            return (h["priority"], h["length"], h["weight"], -h["term_order"], -h["start"])
        # longest_span
        return (h["length"], h["weight"], h["priority"], -h["term_order"], -h["start"])

    return sorted(members, key=sort_key, reverse=True)[0]


def resolve_overlaps(
    hits: list[dict[str, Any]], policy: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """按口径标注每条命中是否计分，返回 (hits, groups)。

    会就地给 hit 增加 ``selected`` / ``hit_role`` / ``superseded_by`` 字段。
    """
    groups = _build_groups(hits)
    group_by_id = {g["group_id"]: g for g in groups}
    for hit in hits:
        hit["selected"] = True
        hit["hit_role"] = "independent"
        hit["superseded_by"] = None
        hit["contribution"] = hit["weight"]
    for group in groups:
        members = [h for h in hits if h["hit_id"] in group["hit_ids"]]
        if not group["overlap"]:
            continue
        group["policy"] = policy
        if policy == "sum_all":
            for hit in members:
                hit["hit_role"] = "overlap_counted"
                hit["selected"] = True
                hit["contribution"] = hit["weight"]
            group["resolution"] = "all_selected"
        else:
            winner = _choose_winner(members, policy)
            group["winner_hit_id"] = winner["hit_id"]
            group["resolution"] = (
                "longest_selected" if policy == "longest_span" else "priority_selected"
            )
            for hit in members:
                if hit["hit_id"] == winner["hit_id"]:
                    hit["hit_role"] = "overlap_selected"
                    hit["selected"] = True
                    hit["contribution"] = hit["weight"]
                else:
                    hit["hit_role"] = "overlapped_evidence"
                    hit["selected"] = False
                    hit["contribution"] = 0
                    hit["superseded_by"] = winner["hit_id"]
    return hits, groups


def _canonical_checksum(
    release_code: str, policy: str, terms: list[dict[str, Any]], text: str,
    hits: list[dict[str, Any]], total: float,
) -> str:
    payload = {
        "release_code": release_code,
        "policy": policy,
        "terms": [
            {k: t.get(k) for k in ("term_id", "keyword", "category", "weight", "match_mode", "priority", "order")}
            for t in terms
        ],
        "text": text,
        "hits": [
            {
                "hit_id": h["hit_id"],
                "term_id": h["term_id"],
                "start": h["start"],
                "end": h["end"],
                "selected": h["selected"],
                "contribution": h["contribution"],
            }
            for h in hits
        ],
        "total_score": total,
    }
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def build_explanation(
    *, text: str, release: dict[str, Any], hits: list[dict[str, Any]],
    groups: list[dict[str, Any]], total: float, category_scores: dict[str, float],
    primary_category: str | None, routing: str, threshold: float | None,
) -> dict[str, Any]:
    """把命中与计分整理成分析员可核对的解释结构（回执的一部分）。"""
    policy = release["overlap_policy"]
    lines: list[dict[str, Any]] = []
    for hit in hits:
        location = f"第{hit['paragraph_index'] + 1}段/第{hit['sentence_index'] + 1}句" if hit["sentence_index"] >= 0 else f"第{hit['paragraph_index'] + 1}段"
        if hit["selected"]:
            lines.append(
                {
                    "kind": "scored_hit",
                    "hit_id": hit["hit_id"],
                    "text": (
                        f"{location}命中「{hit['keyword']}」→ 类别「{hit['category']}」，"
                        f"权重 {_fmt(hit['weight'])}，区间 [{hit['start']},{hit['end']})，"
                        f"原文「{hit['matched_text']}」，计入合计 {_fmt(hit['contribution'])}"
                    ),
                    "hit_id_ref": hit["hit_id"],
                }
            )
        else:
            winner = next((h for h in hits if h["hit_id"] == hit.get("superseded_by")), None)
            lines.append(
                {
                    "kind": "overlap_evidence",
                    "hit_id": hit["hit_id"],
                    "text": (
                        f"{location}重叠命中「{hit['keyword']}」（区间 [{hit['start']},{hit['end']})）"
                        f"与「{winner['keyword'] if winner else ''}」重叠；按口径"
                        f"「{POLICY_LABELS[policy].split('：')[0]}」该短词留痕但不计分"
                    ),
                    "hit_id_ref": hit["hit_id"],
                    "superseded_by": hit.get("superseded_by"),
                }
            )
    overlap_groups = [g for g in groups if g.get("overlap")]
    independent = [h for h in hits if h["hit_role"] == "independent"]
    summary = (
        f"本次推理依据词表发布 {release.get('code')}（{release.get('version') or '未命名版本'}）"
        f"的命中口径「{POLICY_LABELS[policy].split('：')[0]}」："
        f"共 {len(hits)} 条原始命中，其中独立命中 {len(independent)} 条、"
        f"重叠组 {len(overlap_groups)} 个；计分命中 {sum(1 for h in hits if h['selected'])} 条，"
        f"重叠命中合计 {_fmt(total)} 分；"
        + (
            f"低于低分阈值 {_fmt(threshold)}，路由人工复核。"
            if routing == "manual_review"
            else f"达到低分阈值 {_fmt(threshold) if threshold is not None else '—'}，自动分类。"
        )
    )
    return {
        "policy": policy,
        "policy_label": POLICY_LABELS[policy],
        "summary": summary,
        "lines": lines,
        "category_scores": category_scores,
        "primary_category": primary_category,
        "routing": routing,
        "threshold": threshold,
    }


def _fmt(num: float) -> str:
    return str(int(num)) if float(num).is_integer() else f"{num:g}"


def score_text(text: str, release: dict[str, Any]) -> dict[str, Any]:
    """按发布快照对原文打分，返回完整、可复算的打分结果（不落库）。"""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("待打分原文不能为空")
    terms = release.get("terms") or []
    policy = normalize_policy(release.get("overlap_policy"), default="longest_span")
    threshold = normalize_threshold(release.get("low_threshold"))
    hits = find_hits(text, terms)
    hits, groups = resolve_overlaps(hits, policy)

    total = round(sum(float(h["contribution"]) for h in hits if h["selected"]), 4)
    category_scores: dict[str, float] = {}
    category_order: list[str] = []
    for hit in hits:
        if not hit["selected"]:
            continue
        cat = hit["category"]
        if cat not in category_scores:
            category_scores[cat] = 0.0
            category_order.append(cat)
        category_scores[cat] = round(category_scores[cat] + float(hit["contribution"]), 4)
    primary_category: str | None = None
    if category_scores:
        primary_category = max(
            category_order,
            key=lambda c: (category_scores[c], -category_order.index(c)),
        )

    if threshold is not None and total < threshold:
        routing = "manual_review"
        routing_reason = f"重叠命中合计 {_fmt(total)} 低于低分阈值 {_fmt(threshold)}，写入人工复核待办"
    else:
        routing = "auto_classify"
        routing_reason = (
            f"重叠命中合计 {_fmt(total)} 达到低分阈值 {_fmt(threshold)}，自动分流"
            if threshold is not None
            else "未配置低分阈值，按自动分类分流"
        )

    checksum = _canonical_checksum(
        str(release.get("code") or ""), policy, terms, text, hits, total,
    )
    explanation = build_explanation(
        text=text, release={**release, "overlap_policy": policy},
        hits=hits, groups=groups, total=total,
        category_scores=category_scores, primary_category=primary_category,
        routing=routing, threshold=threshold,
    )
    return {
        "policy": policy,
        "policy_label": POLICY_LABELS[policy],
        "hits": hits,
        "groups": groups,
        "raw_hit_count": len(hits),
        "independent_hit_count": sum(1 for h in hits if h["hit_role"] == "independent"),
        "overlap_group_count": sum(1 for g in groups if g.get("overlap")),
        "selected_hit_ids": [h["hit_id"] for h in hits if h["selected"]],
        "overlapped_hit_ids": [h["hit_id"] for h in hits if not h["selected"]],
        "total_score": total,
        "category_scores": category_scores,
        "primary_category": primary_category,
        "routing": routing,
        "routing_reason": routing_reason,
        "threshold": threshold,
        "checksum": checksum,
        "explanation": explanation,
    }


def recompute(text: str, release_snapshot: dict[str, Any], recorded: dict[str, Any]) -> dict[str, Any]:
    """用冻结的原文与发布快照重新计算，并与回执记录比对。"""
    fresh = score_text(text, release_snapshot)
    recorded_total = recorded.get("total_score")
    try:
        recorded_total_num = float(recorded_total) if recorded_total is not None else None
    except (TypeError, ValueError):
        recorded_total_num = None
    total_match = recorded_total_num is not None and abs(recorded_total_num - fresh["total_score"]) < 1e-9
    recorded_selected = list(recorded.get("selected_hit_ids") or [])
    selected_match = recorded_selected == fresh["selected_hit_ids"]
    checksum_match = recorded.get("checksum") == fresh["checksum"]
    span_evidence_ok = all(
        text[h["start"]:h["end"]] == h["matched_text"] for h in fresh["hits"]
    )
    return {
        "recorded_score": recorded_total_num,
        "recomputed_score": fresh["total_score"],
        "total_match": total_match,
        "selected_match": selected_match,
        "checksum_match": checksum_match,
        "span_evidence_ok": span_evidence_ok,
        "consistent": total_match and selected_match and checksum_match and span_evidence_ok,
        "result": fresh,
    }
