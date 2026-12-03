"""归因台 HTTP 路由。

 canonical 路径统一在 ``/api/attribution/*``；同时为领域常用资源名注册等价
 别名（``/api/keyword-releases/*``、``/api/keyword-scores``、
 ``/api/keyword-receipts/*``、``/api/score-notices/*``、``/api/review-tasks/*``），
 方便不同调用方按业务词汇接入。本路由在 ``app.main`` 中先于通用资源路由注册，
 因此单段别名不会被 ``GET /api/{module}`` 抢先匹配。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Query

from app.attribution.service import AttributionService

router = APIRouter(prefix="/api", tags=["词表归因"])
service = AttributionService()


def _body(payload: dict[str, Any] | None) -> dict[str, Any]:
    return payload or {}


# ---------------------------------------------------------------------------
# 词表发布
# ---------------------------------------------------------------------------

@router.post("/attribution/releases")
@router.post("/keyword-releases")
def publish_release(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return service.publish_release(_body(payload))


@router.get("/attribution/releases")
@router.get("/keyword-releases")
def list_releases() -> dict[str, Any]:
    releases = service.list_releases()
    return {"items": releases, "total": len(releases)}


@router.get("/attribution/releases/{code}")
@router.get("/keyword-releases/{code}")
def get_release(code: str) -> dict[str, Any]:
    return service.get_release(code)


@router.post("/attribution/releases/{code}/withdraw")
@router.post("/keyword-releases/{code}/withdraw")
def withdraw_release(code: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return service.withdraw_release(code, _body(payload))


@router.post("/attribution/releases/{code}/acknowledge")
@router.post("/keyword-releases/{code}/acknowledge")
def acknowledge_release(code: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return service.acknowledge_release(code, _body(payload))


@router.post("/attribution/releases/{code}/match")
@router.post("/keyword-releases/{code}/match")
def match_against_release(code: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    payload = _body(payload)
    payload["release_code"] = code
    return service.match_text(payload)


# ---------------------------------------------------------------------------
# 打分（只读试算 / 正式打分出回执）
# ---------------------------------------------------------------------------

@router.post("/attribution/match")
@router.post("/attribution/inspect")
def match_text(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return service.match_text(_body(payload))


@router.post("/attribution/score")
@router.post("/keyword-scores")
@router.post("/keyword/score")
def score_case(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return service.score_case(_body(payload))


# ---------------------------------------------------------------------------
# 归因回执
# ---------------------------------------------------------------------------

@router.get("/attribution/receipts")
@router.get("/keyword-receipts")
def list_receipts(
    case_id: str | None = Query(default=None),
    release_code: str | None = Query(default=None),
    routing: str | None = Query(default=None),
    notice_no: str | None = Query(default=None),
) -> dict[str, Any]:
    filters = {k: v for k, v in {
        "case_id": case_id, "release_code": release_code,
        "routing": routing, "notice_no": notice_no,
    }.items() if v}
    items = service.list_receipts(filters)
    return {"items": items, "total": len(items)}


@router.get("/attribution/receipts/{receipt_no}")
@router.get("/keyword-receipts/{receipt_no}")
def get_receipt(receipt_no: str) -> dict[str, Any]:
    return service.get_receipt(receipt_no)


@router.get("/attribution/receipts/{receipt_no}/hits")
@router.get("/keyword-receipts/{receipt_no}/hits")
def receipt_hits(receipt_no: str, paragraph: int | None = Query(default=None)) -> dict[str, Any]:
    return service.receipt_hits(receipt_no, paragraph)


@router.post("/attribution/receipts/{receipt_no}/recompute")
@router.get("/attribution/receipts/{receipt_no}/recompute")
@router.post("/keyword-receipts/{receipt_no}/recompute")
@router.get("/keyword-receipts/{receipt_no}/recompute")
def recompute_receipt(receipt_no: str) -> dict[str, Any]:
    return service.recompute_receipt(receipt_no)


# ---------------------------------------------------------------------------
# 打分通知与解释补取
# ---------------------------------------------------------------------------

@router.get("/attribution/notices")
@router.get("/score-notices")
def list_notices() -> dict[str, Any]:
    items = service.list_notices()
    return {"items": items, "total": len(items)}


@router.get("/attribution/notices/{notice_no}")
@router.get("/score-notices/{notice_no}")
def get_notice(notice_no: str) -> dict[str, Any]:
    return service.get_notice(notice_no)


@router.get("/attribution/notices/{notice_no}/explanation")
@router.get("/score-notices/{notice_no}/explanation")
def get_notice_explanation(notice_no: str) -> dict[str, Any]:
    return service.get_explanation(notice_no=notice_no, mark_fetched=False)


@router.post("/attribution/notices/{notice_no}/explanation/fetch")
@router.post("/score-notices/{notice_no}/explanation/fetch")
def fetch_notice_explanation(notice_no: str) -> dict[str, Any]:
    return service.get_explanation(notice_no=notice_no, mark_fetched=True)


@router.post("/attribution/explanations/fetch")
def fetch_explanation_by_receipt(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    payload = _body(payload)
    return service.get_explanation(
        notice_no=payload.get("notice_no"),
        receipt_no=payload.get("receipt_no"),
        mark_fetched=bool(payload.get("mark_fetched", True)),
    )


# ---------------------------------------------------------------------------
# 旧打分交回 / 版本对账
# ---------------------------------------------------------------------------

@router.post("/attribution/reconcile")
@router.post("/keyword-reconcile")
@router.post("/score-notices/reconcile")
def reconcile(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return service.reconcile(_body(payload))


# ---------------------------------------------------------------------------
# 人工复核待办（独立复核台）
# ---------------------------------------------------------------------------

@router.get("/attribution/tasks")
@router.get("/review-tasks")
def list_tasks(
    status: str | None = Query(default=None),
    claimed_by: str | None = Query(default=None),
    case_id: str | None = Query(default=None),
) -> dict[str, Any]:
    filters = {k: v for k, v in {
        "status": status, "claimed_by": claimed_by, "case_id": case_id,
    }.items() if v}
    items = service.list_tasks(filters)
    return {"items": items, "total": len(items)}


@router.get("/attribution/tasks/{task_no}")
@router.get("/review-tasks/{task_no}")
def get_task(task_no: str) -> dict[str, Any]:
    return service.get_task(task_no)


@router.post("/attribution/tasks/{task_no}/claim")
@router.post("/review-tasks/{task_no}/claim")
def claim_task(task_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return service.claim_task(task_no, _body(payload))


@router.post("/attribution/tasks/{task_no}/verify-routing")
@router.post("/review-tasks/{task_no}/verify-routing")
def verify_routing(task_no: str) -> dict[str, Any]:
    return service.verify_routing(task_no)


@router.post("/attribution/tasks/{task_no}/rebase-request")
@router.post("/review-tasks/{task_no}/rebase-request")
def rebase_request(task_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return service.request_rebase(task_no, _body(payload))


@router.post("/attribution/tasks/{task_no}/submit")
@router.post("/review-tasks/{task_no}/submit")
def submit_task(task_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return service.submit_task(task_no, _body(payload))


@router.get("/attribution/requests")
@router.get("/review-rebase-requests")
def list_requests() -> dict[str, Any]:
    items = service.list_requests()
    return {"items": items, "total": len(items)}


# ---------------------------------------------------------------------------
# 审计与统计
# ---------------------------------------------------------------------------

@router.get("/attribution/events")
def list_events(limit: int = Query(default=200, ge=1, le=1000)) -> dict[str, Any]:
    items = service.events(limit)
    return {"items": items, "total": len(items)}


@router.get("/attribution/stats")
def stats() -> dict[str, Any]:
    return service.stats()


# ---------------------------------------------------------------------------
# 与通用 keyword 模块同前缀的嵌套别名（/api/keyword/...），
# 同样在通用资源路由之前注册，显式子路径优先于 /api/keyword/{entry_id}。
# ---------------------------------------------------------------------------
_KEYWORD_NESTED_ALIASES: list[tuple[str, list[str], Any]] = [
    ("/keyword/releases", ["POST"], publish_release),
    ("/keyword/releases", ["GET"], list_releases),
    ("/keyword/releases/{code}", ["GET"], get_release),
    ("/keyword/releases/{code}/withdraw", ["POST"], withdraw_release),
    ("/keyword/releases/{code}/acknowledge", ["POST"], acknowledge_release),
    ("/keyword/releases/{code}/match", ["POST"], match_against_release),
    # /keyword/score 已通过 score_case 上的堆叠装饰器注册
    ("/keyword/receipts", ["GET"], list_receipts),
    ("/keyword/receipts/{receipt_no}", ["GET"], get_receipt),
    ("/keyword/receipts/{receipt_no}/hits", ["GET"], receipt_hits),
    ("/keyword/receipts/{receipt_no}/recompute", ["POST", "GET"], recompute_receipt),
    ("/keyword/notices", ["GET"], list_notices),
    ("/keyword/notices/{notice_no}", ["GET"], get_notice),
    ("/keyword/notices/{notice_no}/explanation", ["GET"], get_notice_explanation),
    ("/keyword/notices/{notice_no}/explanation/fetch", ["POST"], fetch_notice_explanation),
    ("/keyword/reconcile", ["POST"], reconcile),
    ("/keyword/tasks", ["GET"], list_tasks),
    ("/keyword/tasks/{task_no}", ["GET"], get_task),
    ("/keyword/tasks/{task_no}/claim", ["POST"], claim_task),
    ("/keyword/tasks/{task_no}/verify-routing", ["POST"], verify_routing),
    ("/keyword/tasks/{task_no}/rebase-request", ["POST"], rebase_request),
    ("/keyword/tasks/{task_no}/submit", ["POST"], submit_task),
    ("/keyword/requests", ["GET"], list_requests),
    ("/keyword/events", ["GET"], list_events),
]
for _alias_path, _methods, _endpoint in _KEYWORD_NESTED_ALIASES:
    router.add_api_route(_alias_path, _endpoint, methods=_methods)
