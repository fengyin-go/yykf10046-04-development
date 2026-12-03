"""词表发布与关键词归因回执子系统。

公开入口：``app.attribution.service.AttributionService`` 与
``app.attribution.router.router``（在 ``app.main`` 中先于通用资源路由注册）。

领域规则（随同一次词表发布冻结，不随后续撤换改变）：

1. 每次词表发布（Release）是不可变快照，自带重叠命中口径
   ``overlap_policy`` 与每个词条的词、类别、权重、匹配模式、优先级。
2. 打分（Score）对原文做段落/句子切分并定位每一次命中（含字符偏移），
   重叠区间按该次发布声明的口径决定哪些命中计分；未计分的重叠命中仍留痕。
3. 每次打分出具归因回执（Receipt），冻结当时词表、命中原文位置、分项得分、
   合计与校验和；词表撤回/换新后回执仍可查询、可复算。
4. 低分结果按发布阈值写入人工复核待办（ReviewTask）；领取、回交时校验
   分数与解释必须来自同一张回执/同一次发布，跨版本拼接一律拒绝。
"""

from app.attribution.engine import (
    POLICY_LABELS,
    POLICY_ALIASES,
    normalize_policy,
    normalize_term,
    score_text,
    recompute,
)
from app.attribution.repository import AttributionRepository
from app.attribution.service import AttributionService, DomainError

__all__ = [
    "POLICY_LABELS",
    "POLICY_ALIASES",
    "normalize_policy",
    "normalize_term",
    "score_text",
    "recompute",
    "AttributionRepository",
    "AttributionService",
    "DomainError",
]
