"""归因台领域服务：词表发布、打分回执、解释补取、版本对账与复核流转。

所有跨实体的一致性规则集中在这里，路由层只做参数搬运：

* 发布（publish）固化词与重叠命中口径；新版生效时旧版转为 superseded，
  撤回只改发布状态，不影响已出具回执与已领取复核。
* 打分（score）始终按「指定发布或当前生效发布」的快照计算，并落一张不可变
  回执 + 一份打分通知；低分自动建复核待办。
* 对账（reconcile）凭回执复算，明确给出采用哪一版，或列出仍缺的原证明项。
* 复核领取/回交（claim/submit）强制分数与解释同一张回执、同一次发布；
  把已领案件的解释换成新词表的申请一律拒绝（留痕），跨版本拼接回交拒绝。
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

from app.attribution.engine import (
    POLICY_LABELS,
    normalize_policy,
    normalize_terms,
    normalize_threshold,
    recompute as engine_recompute,
    score_text,
)
from app.attribution.repository import AttributionRepository


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class DomainError(Exception):
    """可预期的领域错误；路由层统一转成带 code 的 JSON 响应。"""

    def __init__(self, message: str, code: str = "DOMAIN_ERROR", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


#: 一张完整原证明应具备的证据项；对账缺项时逐项点名。
PROOF_ITEMS = [
    ("RELEASE_SNAPSHOT", "同一次词表发布快照（词条、权重与重叠命中口径）"),
    ("TERM_SNAPSHOT", "命中词条当时的词与得分快照"),
    ("HIT_SPANS", "命中原文与段落/句子/字符位置"),
    ("ORIGINAL_TEXT", "案例原始文本"),
    ("SCORE_BREAKDOWN", "分项计分与重叠合计"),
    ("RECEIPT", "词表归因回执编号"),
]

_TASK_TRANSITIONS = {
    "claim": {"待领取": "已领取"},
    "submit": {"已领取": "已办结", "待补全": "已办结"},
}


class AttributionService:
    def __init__(self, repo: AttributionRepository | None = None):
        self.repo = repo or AttributionRepository()

    # ------------------------------------------------------------------
    # 词表发布
    # ------------------------------------------------------------------

    @staticmethod
    def _pick(payload: dict[str, Any], *keys: str, default: Any = None) -> Any:
        for key in keys:
            if key in payload and payload[key] is not None and str(payload[key]).strip() != "":
                return payload[key]
        return default

    def publish_release(self, payload: dict[str, Any]) -> dict[str, Any]:
        code = self._pick(payload, "code", "release_code", "发布编号", "词表编号")
        name = str(self._pick(payload, "name", "release_name", "词表名称", default="") or "").strip()
        version = str(self._pick(payload, "version", "版本", "version_no", default="") or "").strip()
        publisher = str(self._pick(payload, "published_by", "owner", "负责人", default="负责人") or "负责人")
        note = str(self._pick(payload, "note", "remarks", "附注", default="") or "")
        try:
            terms = normalize_terms(payload.get("terms") or payload.get("keywords") or payload.get("词条"))
            policy = normalize_policy(payload.get("overlap_policy") or payload.get("hit_policy")
                                     or payload.get("overlap_mode") or payload.get("命中口径")
                                     or payload.get("重叠口径"))
            threshold = normalize_threshold(
                payload.get("low_threshold") or payload.get("threshold")
                or payload.get("低分阈值")
            )
        except ValueError as exc:
            raise DomainError(str(exc), code="INVALID_RELEASE", status_code=422) from exc

        with self.repo.transaction() as db:
            seq = self.repo.next_seq("attr_release")
            if code:
                code = str(code).strip()
                if self.repo.get_by_code(code) is not None:
                    raise DomainError(f"词表发布编号已存在：{code}", code="RELEASE_CODE_EXISTS", status_code=409)
            else:
                code = f"KW-REL-{seq:04d}"
            round_no = int(self._pick(payload, "round", "round_no", "轮次", default=seq) or seq)
            if not version:
                version = f"v{round_no}"
            ts = now_iso()
            release = {
                "code": code,
                "seq": seq,
                "name": name or f"词表发布 {code}",
                "version": version,
                "round": round_no,
                "status": "active",
                "overlap_policy": policy,
                "overlap_policy_label": POLICY_LABELS[policy],
                "low_threshold": threshold,
                "published_by": publisher,
                "published_at": ts,
                "note": note,
                "model_ack": None,
                "terms": terms,
            }
            self.repo.supersede_active(db, except_code=code)
            self.repo.put("attr_release", code, seq, release, ts, conn=db)
            self.repo.add_event(
                "release.publish", code,
                {"code": code, "version": version, "policy": policy,
                 "term_count": len(terms), "low_threshold": threshold,
                 "published_by": publisher},
                ts=ts, conn=db,
            )
        return {"ok": True, "message": f"词表 {code}（{version}）已按口径「{POLICY_LABELS[policy].split('：')[0]}」发布并生效",
                "release": release}

    def list_releases(self) -> list[dict[str, Any]]:
        return self.repo.list_releases()

    def get_release(self, code: str) -> dict[str, Any]:
        release = self.repo.get_by_code(code)
        if release is None:
            raise DomainError(f"词表发布不存在：{code}", code="RELEASE_NOT_FOUND", status_code=404)
        return release

    def withdraw_release(self, code: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        release = self.get_release(code)
        if release.get("status") == "withdrawn":
            return {"ok": False, "code": "ALREADY_WITHDRAWN",
                    "message": f"词表 {code} 已撤回，回执仍按当时快照可查", "release": release}
        ts = now_iso()
        release["status"] = "withdrawn"
        release["withdrawn_at"] = ts
        release["withdrawn_by"] = str(self._pick(payload, "operator", "withdrawn_by", "操作人",
                                                  default="负责人") or "负责人")
        release["withdraw_reason"] = str(self._pick(payload, "reason", "撤回原因", default="") or "")
        with self.repo.transaction() as db:
            self.repo.update_payload("attr_release", code, release, conn=db)
            self.repo.add_event("release.withdraw", code,
                                {"code": code, "reason": release["withdraw_reason"],
                                 "operator": release["withdrawn_by"]}, ts=ts, conn=db)
        return {"ok": True, "message": f"旧词表 {code} 已撤下；已出具回执与已领复核不受影响，仍可按当时词和得分查询",
                "release": release}

    def acknowledge_release(self, code: str, payload: dict[str, Any]) -> dict[str, Any]:
        release = self.get_release(code)
        ts = now_iso()
        release["model_ack"] = {
            "model_version": str(self._pick(payload, "model_version", "model", "模型版本",
                                            default="model-unknown") or "model-unknown"),
            "confirmed_by": str(self._pick(payload, "confirmed_by", "operator", "确认人",
                                          default="模型侧") or "模型侧"),
            "confirmed_at": ts,
            "score_confirmed": bool(payload.get("score_confirmed", True)),
            "message": str(self._pick(payload, "message", "note", default="已领取该词表并确认分数口径") or ""),
        }
        with self.repo.transaction() as db:
            self.repo.update_payload("attr_release", code, release, conn=db)
            self.repo.add_event("release.model_ack", code, release["model_ack"], ts=ts, conn=db)
        return {"ok": True, "message": f"模型侧已领取词表 {code} 并确认分数", "release": release}

    def match_text(self, payload: dict[str, Any]) -> dict[str, Any]:
        """只读试算：不写回执/待办，供「用某词核对重叠命中合计」。"""
        text = self._require_text(payload)
        release = self._resolve_release(payload)
        result = score_text(text, release)
        return {"ok": True, "release_code": release["code"], "release_version": release.get("version"),
                "release_status": release.get("status"), **result}

    # ------------------------------------------------------------------
    # 打分与归因回执
    # ------------------------------------------------------------------

    @staticmethod
    def _require_text(payload: dict[str, Any]) -> str:
        text = AttributionService._pick(
            payload, "text", "content", "原文", "文本", "案例描述", "description", "内容",
            default=None,
        )
        if text is None or not str(text).strip():
            raise DomainError("缺少待打分原文（text/content/原文）", code="MISSING_TEXT", status_code=422)
        return str(text)

    def _resolve_release(self, payload: dict[str, Any]) -> dict[str, Any]:
        code = self._pick(payload, "release_code", "release", "release_id", "词表编号", "发布编号")
        if code:
            return self.get_release(str(code))
        release = self.repo.active_release()
        if release is None:
            raise DomainError(
                "当前没有生效中的词表发布；可显式传 release_code 按历史发布口径复算",
                code="NO_ACTIVE_RELEASE", status_code=409,
            )
        return release

    def score_case(self, payload: dict[str, Any]) -> dict[str, Any]:
        text = self._require_text(payload)
        case_id = str(self._pick(payload, "case_id", "case_no", "caseId", "案例编号", "案例ID",
                                 default=f"CASE-{now_iso()}") or "").strip()
        release = self._resolve_release(payload)

        idem_key = self._pick(payload, "idempotency_key", "idem_key", "幂等键")
        if idem_key:
            existing = self.repo.find_receipt_by_idempotency(str(idem_key))
            if existing is not None:
                notice = self.repo.get("attr_notice", existing["notice_no"])
                task = self._find_task_by_receipt(existing["receipt_no"])
                return {"ok": True, "message": "幂等命中：返回已出具的归因回执",
                        "receipt": existing, "notice": notice, "review_task": task, "idempotent": True}

        result = score_text(text, release)
        ts = now_iso()
        text_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()

        with self.repo.transaction() as db:
            receipt_seq = self.repo.next_seq("attr_receipt")
            notice_seq = self.repo.next_seq("attr_notice")
            receipt_no = f"RC-{receipt_seq:06d}"
            notice_no = str(self._pick(payload, "notice_no", "notification_no", "通知编号",
                                       default=f"NTF-{notice_seq:06d}"))
            if self.repo.get("attr_notice", notice_no) is not None:
                notice_no = f"NTF-{notice_seq:06d}"

            receipt = {
                "receipt_no": receipt_no,
                "status": "已出具",
                "created_at": ts,
                "case_id": case_id,
                "text": text,
                "text_sha256": text_sha,
                "source": str(self._pick(payload, "source", "来源", default="prediction") or "prediction"),
                "idempotency_key": str(idem_key) if idem_key else None,
                "notice_no": notice_no,
                "release": release,  # 完整冻结快照：词、权重、口径、阈值
                "release_code": release["code"],
                "release_version": release.get("version"),
                "release_status_at_scoring": release.get("status"),
                "overlap_policy": result["policy"],
                "overlap_policy_label": result["policy_label"],
                "hits": result["hits"],
                "groups": result["groups"],
                "raw_hit_count": result["raw_hit_count"],
                "independent_hit_count": result["independent_hit_count"],
                "overlap_group_count": result["overlap_group_count"],
                "selected_hit_ids": result["selected_hit_ids"],
                "overlapped_hit_ids": result["overlapped_hit_ids"],
                "total_score": result["total_score"],
                "score": result["total_score"],
                "category_scores": result["category_scores"],
                "primary_category": result["primary_category"],
                "routing": result["routing"],
                "routing_reason": result["routing_reason"],
                "threshold": result["threshold"],
                "checksum": result["checksum"],
                "explanation": result["explanation"],
                "proof_items": [{"code": code, "label": label, "present": True} for code, label in PROOF_ITEMS],
            }
            notice = {
                "notice_no": notice_no,
                "kind": "score_notification",
                "status": "已生成",
                "created_at": ts,
                "case_id": case_id,
                "receipt_no": receipt_no,
                "release_code": release["code"],
                "release_version": release.get("version"),
                "score": result["total_score"],
                "category": result["primary_category"],
                "routing": result["routing"],
                "delivered_to": str(self._pick(payload, "delivered_to", "target", "接收方",
                                              default="explanation-workbench") or "explanation-workbench"),
                "delivery_state": str(self._pick(payload, "delivery_state", "投递状态",
                                                 default="delivered") or "delivered"),
                "explanation_status": "available",
                "explanation_fetched_at": None,
            }
            self.repo.put("attr_receipt", receipt_no, receipt_seq, receipt, ts, conn=db)
            self.repo.put("attr_notice", notice_no, notice_seq, notice, ts, conn=db)
            self.repo.add_event("score.issued", receipt_no,
                                {"case_id": case_id, "notice_no": notice_no,
                                 "release_code": release["code"], "score": result["total_score"],
                                 "routing": result["routing"]}, ts=ts, conn=db)

            task = None
            if result["routing"] == "manual_review":
                task_seq = self.repo.next_seq("attr_task")
                task_no = f"RV-{task_seq:06d}"
                task = {
                    "task_no": task_no,
                    "status": "待领取",
                    "created_at": ts,
                    "case_id": case_id,
                    "notice_no": notice_no,
                    "receipt_no": receipt_no,
                    "release_code": release["code"],
                    "release_version": release.get("version"),
                    "score": result["total_score"],
                    "threshold": result["threshold"],
                    "category": result["primary_category"],
                    "routing": "manual_review",
                    "reason": result["routing_reason"],
                    "reviewer": None,
                    "claimed_by": None,
                    "claimed_at": None,
                    "submitted_at": None,
                    "verdict": None,
                    "final_category": None,
                    "basis": None,
                    "basis_verification": None,
                    "history": [{"ts": ts, "action": "auto_create",
                                 "detail": result["routing_reason"]}],
                }
                self.repo.put("attr_task", task_no, task_seq, task, ts, conn=db)
                self.repo.add_event("review_task.created", task_no,
                                    {"case_id": case_id, "receipt_no": receipt_no,
                                     "release_code": release["code"], "score": result["total_score"]},
                                    ts=ts, conn=db)

        message = f"打分完成：合计 {result['total_score']} 分（口径 {result['policy']}），回执 {receipt_no}"
        if task is not None:
            message += f"；低分结果已写入人工复核待办 {task['task_no']}"
        return {"ok": True, "message": message, "receipt": receipt, "notice": notice,
                "review_task": task}

    def list_receipts(self, filters: dict[str, str] | None = None) -> list[dict[str, Any]]:
        filters = filters or {}
        where = []
        params: list[Any] = []
        for field, column in [("case_id", "case_id"), ("release_code", "release_code"),
                              ("routing", "routing"), ("notice_no", "notice_no")]:
            value = filters.get(field)
            if value:
                where.append(f"json_extract(payload, '$.{column}') = ?")
                params.append(value)
        sql_where = ("WHERE " + " AND ".join(where)) if where else ""
        return self.repo.list_table("attr_receipt", where=sql_where, params=tuple(params),
                                    order="seq DESC")

    def get_receipt(self, receipt_no: str) -> dict[str, Any]:
        receipt = self.repo.get("attr_receipt", receipt_no)
        if receipt is None:
            raise DomainError(f"归因回执不存在：{receipt_no}", code="RECEIPT_NOT_FOUND", status_code=404)
        return receipt

    def receipt_hits(self, receipt_no: str, paragraph: int | None = None) -> dict[str, Any]:
        receipt = self.get_receipt(receipt_no)
        hits = receipt.get("hits", [])
        if paragraph is not None:
            hits = [h for h in hits if h.get("paragraph_index") == paragraph]
        return {"receipt_no": receipt_no, "release_code": receipt["release_code"],
                "total_score": receipt["total_score"], "hits": hits,
                "groups": receipt.get("groups", [])}

    def recompute_receipt(self, receipt_no: str) -> dict[str, Any]:
        receipt = self.get_receipt(receipt_no)
        check = engine_recompute(receipt["text"], receipt["release"], receipt)
        return {"ok": True, "receipt_no": receipt_no, "case_id": receipt.get("case_id"),
                "release_code": receipt["release_code"], "release_version": receipt.get("release_version"),
                **check}

    # ------------------------------------------------------------------
    # 通知与解释补取
    # ------------------------------------------------------------------

    def list_notices(self) -> list[dict[str, Any]]:
        return self.repo.list_table("attr_notice", order="seq DESC")

    def get_notice(self, notice_no: str) -> dict[str, Any]:
        notice = self.repo.get("attr_notice", notice_no)
        if notice is None:
            raise DomainError(f"打分通知不存在：{notice_no}", code="NOTICE_NOT_FOUND", status_code=404)
        return notice

    def get_explanation(self, notice_no: str | None = None, receipt_no: str | None = None,
                         mark_fetched: bool = False) -> dict[str, Any]:
        receipt: dict[str, Any] | None = None
        notice: dict[str, Any] | None = None
        if receipt_no:
            receipt = self.get_receipt(receipt_no)
        elif notice_no:
            notice = self.get_notice(notice_no)
            if notice.get("receipt_no"):
                receipt = self.repo.get("attr_receipt", notice["receipt_no"])
        if receipt is None:
            raise DomainError(
                "解释所依据的归因回执缺失，无法组装解释；请补取回执或同次词表发布快照",
                code="EXPLANATION_PROOF_MISSING", status_code=409,
            )
        if mark_fetched and notice is not None:
            notice["explanation_status"] = "已补取"
            notice["explanation_fetched_at"] = now_iso()
            with self.repo.transaction() as db:
                self.repo.update_payload("attr_notice", notice["notice_no"], notice, conn=db)
                self.repo.add_event("explanation.fetch", notice["notice_no"],
                                    {"receipt_no": receipt["receipt_no"],
                                     "release_code": receipt["release_code"]}, conn=db)
        return {
            "ok": True,
            "notice_no": notice.get("notice_no") if notice else receipt.get("notice_no"),
            "receipt_no": receipt["receipt_no"],
            "case_id": receipt.get("case_id"),
            "release": {
                "code": receipt["release"]["code"],
                "version": receipt["release"].get("version"),
                "status_now": self._release_status_now(receipt["release"]["code"]),
                "overlap_policy": receipt["release"].get("overlap_policy"),
                "overlap_policy_label": receipt["release"].get("overlap_policy_label"),
                "terms": receipt["release"].get("terms"),
                "low_threshold": receipt["release"].get("low_threshold"),
            },
            "explanation": receipt["explanation"],
            "hits": receipt["hits"],
            "total_score": receipt["total_score"],
            "routing": receipt["routing"],
        }

    def _release_status_now(self, code: str) -> str | None:
        release = self.repo.get_by_code(code)
        return release.get("status") if release else None

    # ------------------------------------------------------------------
    # 旧打分交回 / 版本对账
    # ------------------------------------------------------------------

    def reconcile(self, payload: dict[str, Any]) -> dict[str, Any]:
        """交回旧打分（通知/回执/裸分数包），凭回执复算并裁决采用哪一版。"""
        ts = now_iso()
        receipt, notice, submitted = self._locate_reconcile_subject(payload)

        if receipt is None:
            missing = [{"code": code, "label": label} for code, label in PROOF_ITEMS
                       if code in ("RECEIPT", "RELEASE_SNAPSHOT", "HIT_SPANS", "ORIGINAL_TEXT")]
            target_release = self._pick(payload, "release_code", "release", "词表编号") \
                or (payload.get("score_report") or {}).get("release_code")
            self.repo.add_event("reconcile.missing_proof", str(target_release),
                                {"submitted": submitted, "missing": missing}, ts=ts)
            return {
                "ok": True,
                "verdict": "MISSING_PROOF",
                "decision": "NEED_SUPPLEMENT",
                "message": "交回的旧打分找不到对应归因回执与同次词表快照，暂时无法复算；"
                           "仍缺原证明：" + "、".join(m["label"] for m in missing) + "。请补取后再对账。",
                "adopted_release": {"code": target_release} if target_release else None,
                "missing_evidence": missing,
                "submitted_score": submitted.get("score"),
            }

        check = engine_recompute(receipt["text"], receipt["release"], receipt)
        submitted_release = submitted.get("release_code") or receipt["release_code"]
        submitted_score = submitted.get("score")
        version_match = submitted_release == receipt["release_code"]
        score_match = True
        if submitted_score is not None:
            try:
                score_match = abs(float(submitted_score) - check["recomputed_score"]) < 1e-9
            except (TypeError, ValueError):
                score_match = False

        missing_evidence = [
            {"code": code, "label": label}
            for code, label in PROOF_ITEMS
            if not self._proof_present(code, receipt)
        ]

        if missing_evidence:
            verdict, decision = "MISSING_PROOF", "NEED_SUPPLEMENT"
            message = "回执存在但原证明不完整，仍缺：" + "、".join(m["label"] for m in missing_evidence)
        elif not version_match:
            verdict, decision = "MIXED_VERSION", "REJECT_MIXED"
            message = (
                f"交回分数声称采用词表 {submitted_release}，但回执 {receipt['receipt_no']} "
                f"冻结的是 {receipt['release_code']}（{receipt.get('release_version')}）；"
                "分数与解释各来自一边，不予接受。"
            )
        elif not score_match or not check["consistent"]:
            verdict, decision = "SCORE_MISMATCH", "RECOMPUTE_MISMATCH"
            message = (
                f"凭回执复算得分 {check['recomputed_score']} 与交回得分 "
                f"{submitted_score if submitted_score is not None else receipt['total_score']} 不一致，"
                "不能确认该旧打分。"
            )
        else:
            verdict, decision = "CONSISTENT", "ADOPT_RECEIPT_BASIS"
            status_now = self._release_status_now(receipt["release_code"])
            message = (
                f"凭回执 {receipt['receipt_no']} 复算一致（{check['recomputed_score']} 分）；"
                f"采用同一次词表发布 {receipt['release_code']}（{receipt.get('release_version')}）"
                "的整套依据——当时词、命中位置与得分均按回执冻结内容，"
                f"该词表当前状态：{status_now or '记录缺失'}，撤回不影响本次采用。"
            )

        result = {
            "ok": True,
            "verdict": verdict,
            "decision": decision,
            "message": message,
            "receipt_no": receipt["receipt_no"],
            "notice_no": receipt.get("notice_no"),
            "case_id": receipt.get("case_id"),
            "adopted_release": {
                "code": receipt["release_code"],
                "version": receipt.get("release_version"),
                "status_now": self._release_status_now(receipt["release_code"]),
                "overlap_policy": receipt.get("overlap_policy"),
            },
            "submitted_release": submitted_release,
            "version_match": version_match,
            "submitted_score": submitted_score,
            "recorded_score": receipt["total_score"],
            "recomputed_score": check["recomputed_score"],
            "score_match": score_match,
            "recompute_consistent": check["consistent"],
            "missing_evidence": missing_evidence,
            "recompute": {
                "total_score": check["result"]["total_score"],
                "selected_hit_ids": check["result"]["selected_hit_ids"],
                "hits": check["result"]["hits"],
                "groups": check["result"]["groups"],
                "routing": check["result"]["routing"],
                "checksum_match": check["checksum_match"],
                "span_evidence_ok": check["span_evidence_ok"],
            },
        }
        self.repo.add_event("reconcile." + verdict.lower(), receipt["receipt_no"],
                            {"decision": decision, "version_match": version_match,
                             "score_match": score_match}, ts=ts)
        return result

    def _locate_reconcile_subject(self, payload: dict[str, Any]):
        """返回 (receipt|None, notice|None, submitted_info)。"""
        score_report = payload.get("score_report") if isinstance(payload.get("score_report"), dict) else {}
        submitted: dict[str, Any] = {}
        for key in ("release_code", "notice_no", "receipt_no", "case_id", "score", "category"):
            if payload.get(key) is not None:
                submitted[key] = payload[key]
            if score_report.get(key) is not None:
                submitted.setdefault(key, score_report[key])

        receipt_no = payload.get("receipt_no") or score_report.get("receipt_no")
        notice_no = payload.get("notice_no") or score_report.get("notice_no")
        receipt: dict[str, Any] | None = None
        notice: dict[str, Any] | None = None

        if receipt_no:
            receipt = self.repo.get("attr_receipt", str(receipt_no))
        if receipt is None and notice_no:
            notice = self.repo.get("attr_notice", str(notice_no))
            if notice is None:
                notice = self.repo.find_notice_by_external_no(str(notice_no))
            if notice and notice.get("receipt_no"):
                receipt = self.repo.get("attr_receipt", notice["receipt_no"])
        if receipt is None:
            case_id = submitted.get("case_id")
            release_code = submitted.get("release_code")
            text = payload.get("text") or score_report.get("text")
            if text and release_code:
                # 用原文指纹兜底匹配
                sha = hashlib.sha256(str(text).encode("utf-8")).hexdigest()
                for candidate in self.repo.list_table("attr_receipt", order="seq DESC"):
                    if candidate.get("release_code") == release_code and candidate.get("text_sha256") == sha:
                        receipt = candidate
                        break
            if receipt is None and case_id and release_code:
                receipt = self.repo.latest_receipt_for_case_release(str(case_id), str(release_code))
        if receipt is not None and notice is None and receipt.get("notice_no"):
            notice = self.repo.get("attr_notice", receipt["notice_no"])
        if submitted.get("score") is None and notice is not None:
            submitted["score"] = notice.get("score")
        if not submitted.get("release_code") and receipt is not None:
            submitted["release_code"] = receipt["release_code"]
        return receipt, notice, submitted

    @staticmethod
    def _proof_present(code: str, receipt: dict[str, Any]) -> bool:
        if code == "RECEIPT":
            return bool(receipt.get("receipt_no"))
        if code == "RELEASE_SNAPSHOT":
            rel = receipt.get("release") or {}
            return bool(rel.get("code") and rel.get("terms") and rel.get("overlap_policy"))
        if code == "TERM_SNAPSHOT":
            return bool((receipt.get("release") or {}).get("terms")) and bool(receipt.get("hits"))
        if code == "HIT_SPANS":
            return all(
                h.get("start") is not None and h.get("end") is not None and h.get("matched_text")
                for h in receipt.get("hits", [])
            )
        if code == "ORIGINAL_TEXT":
            return bool(receipt.get("text"))
        if code == "SCORE_BREAKDOWN":
            return receipt.get("total_score") is not None and bool(receipt.get("selected_hit_ids") is not None)
        return True

    # ------------------------------------------------------------------
    # 人工复核待办（独立复核台）
    # ------------------------------------------------------------------

    def list_tasks(self, filters: dict[str, str] | None = None) -> list[dict[str, Any]]:
        filters = filters or {}
        rows = self.repo.list_table("attr_task", order="seq DESC")
        status = filters.get("status")
        claimed_by = filters.get("claimed_by") or filters.get("reviewer")
        case_id = filters.get("case_id")
        if status:
            rows = [t for t in rows if t.get("status") == status]
        if claimed_by:
            rows = [t for t in rows if str(t.get("claimed_by") or t.get("reviewer") or "") == claimed_by]
        if case_id:
            rows = [t for t in rows if t.get("case_id") == case_id]
        return rows

    def get_task(self, task_no: str, with_receipt: bool = True) -> dict[str, Any]:
        task = self.repo.get("attr_task", task_no)
        if task is None:
            raise DomainError(f"复核待办不存在：{task_no}", code="TASK_NOT_FOUND", status_code=404)
        if with_receipt:
            task = dict(task)
            task["receipt"] = self.repo.get("attr_receipt", task["receipt_no"])
            task["notice"] = self.repo.get("attr_notice", task.get("notice_no")) if task.get("notice_no") else None
        return task

    def _find_task_by_receipt(self, receipt_no: str) -> dict[str, Any] | None:
        for task in self.repo.list_table("attr_task"):
            if task.get("receipt_no") == receipt_no:
                return task
        return None

    def _append_history(self, task: dict[str, Any], action: str, detail: str, ts: str) -> None:
        task.setdefault("history", []).append({"ts": ts, "action": action, "detail": detail})

    def claim_task(self, task_no: str, payload: dict[str, Any]) -> dict[str, Any]:
        task = self.repo.get("attr_task", task_no)
        if task is None:
            raise DomainError(f"复核待办不存在：{task_no}", code="TASK_NOT_FOUND", status_code=404)
        if task["status"] != "待领取":
            return {"ok": False, "code": "TASK_NOT_CLAIMABLE",
                    "message": f"复核待办 {task_no} 当前状态为「{task['status']}」，仅「待领取」案件可领取",
                    "task": task}
        reviewer = str(self._pick(payload, "reviewer", "claimed_by", "复核人员", "analyst",
                                  default="") or "").strip()
        if not reviewer:
            raise DomainError("领取复核需要提供复核人员（reviewer）", code="MISSING_REVIEWER", status_code=422)
        ts = now_iso()
        task["status"] = "已领取"
        task["claimed_by"] = reviewer
        task["reviewer"] = reviewer
        task["claimed_at"] = ts
        task["desk"] = str(self._pick(payload, "desk", "复核台", default="独立复核台") or "独立复核台")
        self._append_history(task, "claim", f"{reviewer} 在{task['desk']}领取案件", ts)
        with self.repo.transaction() as db:
            self.repo.update_payload("attr_task", task_no, task, conn=db)
            self.repo.add_event("review_task.claim", task_no,
                                {"reviewer": reviewer, "release_code": task["release_code"]}, ts=ts, conn=db)
        return {"ok": True, "message": f"复核案件 {task_no} 已由 {reviewer} 领取；办理时须沿用回执 {task['receipt_no']} 的整套依据",
                "task": self.get_task(task_no)}

    def verify_routing(self, task_no: str) -> dict[str, Any]:
        """撤词表后核对实际分流：原取数已证实即可复算分流，与发布当前状态无关。"""
        task = self.repo.get("attr_task", task_no)
        if task is None:
            raise DomainError(f"复核待办不存在：{task_no}", code="TASK_NOT_FOUND", status_code=404)
        receipt = self.get_receipt(task["receipt_no"])
        check = engine_recompute(receipt["text"], receipt["release"], receipt)
        routing_check = {
            "task_no": task_no,
            "receipt_no": receipt["receipt_no"],
            "case_id": receipt.get("case_id"),
            "release_code": receipt["release_code"],
            "release_version": receipt.get("release_version"),
            "release_status_now": self._release_status_now(receipt["release_code"]),
            "frozen_score": receipt["total_score"],
            "recomputed_score": check["recomputed_score"],
            "score_match": check["total_match"],
            "recompute_consistent": check["consistent"],
            "span_evidence_ok": check["span_evidence_ok"],
            "evidence_verified": check["consistent"] and check["span_evidence_ok"],
            "threshold": receipt.get("threshold"),
            "actual_routing": check["result"]["routing"],
            "routing_reason": check["result"]["routing_reason"],
            "hit_count": len(receipt["hits"]),
            "independent_hit_count": receipt.get("independent_hit_count"),
            "overlap_group_count": receipt.get("overlap_group_count"),
            "hits": check["result"]["hits"],
            "groups": check["result"]["groups"],
        }
        return {"ok": True, "message": "原取数（原文+回执快照）已证实，可核对实际分流",
                "routing_check": routing_check}

    def request_rebase(self, task_no: str, payload: dict[str, Any]) -> dict[str, Any]:
        """申请把已领案件的解释换成新词表：跨版本一律拒绝并留痕。"""
        task = self.repo.get("attr_task", task_no)
        if task is None:
            raise DomainError(f"复核待办不存在：{task_no}", code="TASK_NOT_FOUND", status_code=404)
        target = str(self._pick(payload, "target_release_code", "release_code", "new_release_code",
                                "解释词表", "目标词表", default="") or "").strip()
        applicant = str(self._pick(payload, "applicant", "reviewer", "申请人", default="解释工作台") or "解释工作台")
        reason = str(self._pick(payload, "reason", "note", "申请原因", default="") or "")
        if not target:
            raise DomainError("更换解释申请必须指定目标词表发布编号（target_release_code）",
                              code="MISSING_TARGET_RELEASE", status_code=422)
        target_release = self.repo.get_by_code(target)
        ts = now_iso()
        seq = self.repo.next_seq("attr_request")
        request_no = f"RB-{seq:06d}"

        if target_release is None:
            decision, status = "REJECTED", "已拒绝"
            message = f"目标新词表 {target} 不存在，换解释申请不予受理"
            allowed = False
        elif target == task["release_code"]:
            decision, status = "SAME_VERSION", "无需更换"
            message = f"申请目标 {target} 与案件打分依据 {task['release_code']} 是同一次发布，无需更换解释"
            allowed = True
        elif task["status"] == "已办结":
            decision, status = "REJECTED", "已拒绝"
            message = "案件已回交办结，归因回执沿用当时词与得分，不能再更换解释词表"
            allowed = False
        else:
            decision, status = "REJECTED", "已拒绝"
            message = (
                f"案件 {task_no} 已按旧词表 {task['release_code']} 的回执 {task['receipt_no']} "
                "领取且原取数可复算证实；重叠词条只能按同一次词表发布的命中口径计分，"
                f"把解释换成新词表 {target} 会造成分数与解释各来自一边，申请不予受理。"
                "如确需新口径，请用新词表重新打分，生成新的预测与复核待办。"
            )
            allowed = False

        request = {
            "request_no": request_no,
            "kind": "rebase_explanation",
            "created_at": ts,
            "task_no": task_no,
            "case_id": task.get("case_id"),
            "applicant": applicant,
            "reason": reason,
            "source_release_code": task["release_code"],
            "source_receipt_no": task["receipt_no"],
            "target_release_code": target,
            "target_status": target_release.get("status") if target_release else None,
            "decision": decision,
            "status": status,
            "allowed": allowed,
            "message": message,
        }
        with self.repo.transaction() as db:
            self.repo.put("attr_request", request_no, seq, request, ts,
                          extra={"kind": "rebase_explanation"}, conn=db)
            self._append_history(task, "rebase_request",
                                 f"申请更换解释到 {target}：{status}", ts)
            self.repo.update_payload("attr_task", task_no, task, conn=db)
            self.repo.add_event("review_task.rebase_request", task_no,
                                {"request_no": request_no, "target": target, "decision": decision},
                                ts=ts, conn=db)
        return {"ok": allowed, "code": "REBASE_ALLOWED_SAME_VERSION" if allowed else "REBASE_REJECTED",
                "message": message, "request": request, "task": self.get_task(task_no)}

    def submit_task(self, task_no: str, payload: dict[str, Any]) -> dict[str, Any]:
        """复核回交：校验分数/解释/回执同版同据，复算通过后办结。"""
        task = self.repo.get("attr_task", task_no)
        if task is None:
            raise DomainError(f"复核待办不存在：{task_no}", code="TASK_NOT_FOUND", status_code=404)
        if task["status"] not in ("已领取", "待补全"):
            return {"ok": False, "code": "TASK_NOT_SUBMITTABLE",
                    "message": f"复核待办 {task_no} 当前状态为「{task['status']}」，不能回交", "task": task}

        reviewer = str(self._pick(payload, "reviewer", "复核人员", "claimed_by", default="") or "").strip()
        verdict = str(self._pick(payload, "verdict", "复核意见", "opinion", "意见", default="") or "").strip()
        if not reviewer:
            raise DomainError("回交需要复核人员（reviewer）", code="MISSING_REVIEWER", status_code=422)
        if not verdict:
            raise DomainError("回交需要复核意见（verdict）", code="MISSING_VERDICT", status_code=422)
        final_category = str(self._pick(payload, "final_category", "最终类别", default="") or "").strip() \
            or task.get("category") or ""

        basis = payload.get("basis") if isinstance(payload.get("basis"), dict) else {}
        basis_release = str(
            self._pick(basis, "release_code", "release", "词表编号", default=None)
            or self._pick(payload, "basis_release_code", "explanation_release_code",
                          "release_code", "词表版本", default=None)
            or task["release_code"]
        ).strip()
        basis_receipt = str(
            self._pick(basis, "receipt_no", "回执编号", default=None)
            or self._pick(payload, "receipt_no", "回执编号", default=None)
            or task["receipt_no"]
        ).strip()

        receipt = self.repo.get("attr_receipt", basis_receipt)
        if receipt is None:
            raise DomainError(f"回交依据的归因回执不存在：{basis_receipt}",
                              code="BASIS_RECEIPT_NOT_FOUND", status_code=404)

        # 闸门 1：解释声明的词表版本必须与任务分数所依据的发布一致。
        if basis_release != task["release_code"] or receipt["release_code"] != task["release_code"]:
            detail = {
                "score_release_code": task["release_code"],
                "score_receipt_no": task["receipt_no"],
                "explanation_release_code": basis_release,
                "basis_receipt_release_code": receipt["release_code"],
            }
            self.repo.add_event("review_task.submit_rejected", task_no,
                                {"reason": "mixed_basis", **detail})
            return {
                "ok": False,
                "code": "MIXED_BASIS",
                "message": (
                    f"不接受分数和解释各来自一边：案件低分结果取自词表 {task['release_code']} "
                    f"回执 {task['receipt_no']}，而回交解释声明采用 {basis_release} "
                    f"（回执 {basis_receipt} 属于 {receipt['release_code']}）。"
                    "请按领取时绑定的旧整套依据回交，或改用新词表重新打分产生的新待办。"
                ),
                "basis_check": detail,
                "task": task,
            }

        # 闸门 2：必须是任务绑定的那一张回执（同一整套依据，而非同版另一张）。
        if basis_receipt != task["receipt_no"]:
            return {
                "ok": False,
                "code": "BASIS_RECEIPT_MISMATCH",
                "message": f"回交回执 {basis_receipt} 与案件绑定回执 {task['receipt_no']} 不一致；"
                           "同版其他回执不能替代该案件的原取数证明。",
                "task": task,
            }

        # 闸门 3：凭冻结快照复算必须一致、原文位置证据必须成立。
        check = engine_recompute(receipt["text"], receipt["release"], receipt)
        if not check["consistent"]:
            self.repo.add_event("review_task.submit_rejected", task_no,
                                {"reason": "recompute_mismatch",
                                 "recorded": receipt["total_score"],
                                 "recomputed": check["recomputed_score"]})
            return {"ok": False, "code": "RECOMPUTE_MISMATCH",
                    "message": f"回执复算不一致（记录 {receipt['total_score']} / 复算 {check['recomputed_score']}），"
                               "不能证实采用的依据。", "task": task}

        ts = now_iso()
        basis_verification = {
            "adopted": "same_release_full_basis",
            "release_code": task["release_code"],
            "release_version": receipt.get("release_version"),
            "receipt_no": task["receipt_no"],
            "score_notice_no": task.get("notice_no"),
            "recorded_score": receipt["total_score"],
            "recomputed_score": check["recomputed_score"],
            "score_match": check["total_match"],
            "checksum_match": check["checksum_match"],
            "span_evidence_ok": check["span_evidence_ok"],
            "routing_verified": check["result"]["routing"] == task.get("routing"),
            "actual_routing": check["result"]["routing"],
            "verified_at": ts,
        }
        task["status"] = "已办结"
        task["reviewer"] = reviewer
        task["verdict"] = verdict
        task["final_category"] = final_category
        task["submitted_at"] = ts
        task["basis"] = {"release_code": basis_release, "receipt_no": basis_receipt,
                         "declared_by": reviewer, "declared_at": ts}
        task["basis_verification"] = basis_verification
        self._append_history(task, "submit",
                             f"{reviewer} 回交：{verdict}；证实采用 {task['release_code']} 整套依据，复算 {check['recomputed_score']} 分",
                             ts)
        with self.repo.transaction() as db:
            self.repo.update_payload("attr_task", task_no, task, conn=db)
            self.repo.add_event("review_task.submit", task_no, basis_verification, ts=ts, conn=db)
        return {"ok": True,
                "message": f"复核回交已受理：{task_no} 证实采用 {task['release_code']}（{receipt.get('release_version')}）"
                           f"旧整套依据，分数与解释同回执且复算一致，实际分流为 {check['result']['routing']}",
                "task": self.get_task(task_no), "basis_verification": basis_verification,
                "routing_check": {"actual_routing": check["result"]["routing"],
                                  "threshold": receipt.get("threshold"),
                                  "score": check["recomputed_score"]}}

    def list_requests(self) -> list[dict[str, Any]]:
        return self.repo.list_table("attr_request", order="seq DESC")

    def events(self, limit: int = 200) -> list[dict[str, Any]]:
        return self.repo.list_events(limit)

    def stats(self) -> dict[str, Any]:
        return self.repo.stats()
