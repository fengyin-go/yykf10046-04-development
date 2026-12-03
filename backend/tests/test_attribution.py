"""归因引擎与服务规则的离线单元测试：python -m unittest discover -s tests"""
from __future__ import annotations

import os
import tempfile
import unittest

from app.attribution.engine import (
    normalize_policy,
    normalize_terms,
    score_text,
)
from app.attribution.repository import AttributionRepository
from app.attribution.service import AttributionService, DomainError


def release(policy="longest_span", threshold=70, terms=None):
    return {
        "code": "KW-TEST",
        "version": "v1",
        "overlap_policy": policy,
        "low_threshold": threshold,
        "terms": terms or [
            {"term_id": "T1", "keyword": "退货", "category": "退货咨询",
             "weight": 40, "match_mode": "contains", "priority": 10, "order": 0},
            {"term_id": "T2", "keyword": "退货退款", "category": "退货退款",
             "weight": 60, "match_mode": "contains", "priority": 20, "order": 1},
        ],
    }


class EngineTests(unittest.TestCase):
    def test_policy_aliases(self):
        self.assertEqual(normalize_policy("最长匹配"), "longest_span")
        self.assertEqual(normalize_policy("全部计权"), "sum_all")
        self.assertEqual(normalize_policy("priority"), "priority")
        self.assertEqual(normalize_policy(None), "longest_span")
        with self.assertRaises(ValueError):
            normalize_policy("随便口径")

    def test_chinese_term_fields_normalized(self):
        terms = normalize_terms([{"关键词": "退货", "映射类别": "售后", "权重系数": "30"}])
        self.assertEqual(terms[0]["keyword"], "退货")
        self.assertEqual(terms[0]["category"], "售后")
        self.assertEqual(terms[0]["weight"], 30)
        with self.assertRaises(ValueError):
            normalize_terms([{"关键词": "a"}, {"关键词": "a"}])
        with self.assertRaises(ValueError):
            normalize_terms([{"关键词": "x", "匹配模式": "regex", "keyword": "["}])

    def test_overlap_longest_counts_only_long(self):
        result = score_text("我要退货退款", release())
        self.assertEqual(result["total_score"], 60)
        self.assertEqual(result["selected_hit_ids"], ["H001"])  # 长词排序在前获 H001
        keywords_selected = [h["keyword"] for h in result["hits"] if h["selected"]]
        self.assertEqual(keywords_selected, ["退货退款"])
        short = next(h for h in result["hits"] if h["keyword"] == "退货")
        self.assertFalse(short["selected"])
        self.assertEqual(short["contribution"], 0)
        self.assertEqual(short["hit_role"], "overlapped_evidence")
        self.assertEqual(result["overlap_group_count"], 1)

    def test_overlap_sum_all_counts_both(self):
        result = score_text("我要退货退款", release(policy="sum_all"))
        self.assertEqual(result["total_score"], 100)
        self.assertEqual(len(result["selected_hit_ids"]), 2)
        self.assertEqual(result["routing"], "auto_classify")  # 100 >= 70

    def test_priority_policy_prefers_high_priority(self):
        rel = release(policy="priority")
        # 长词优先级更低时，priority 口径应选「退货」(priority 10 vs 20? 退货=10 退货退款=20)
        # 默认数据长词优先级更高，仍选长词；调换优先级验证口径生效
        rel["terms"][0]["priority"] = 99
        result = score_text("退货退款", rel)
        selected = [h for h in result["hits"] if h["selected"]]
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["keyword"], "退货")
        self.assertEqual(result["total_score"], 40)

    def test_two_non_adjacent_sentences_locatable(self):
        text = "我申请了退货。中间一句无关的话。我又申请退货。"
        result = score_text(text, release())
        hits = [h for h in result["hits"] if h["keyword"] == "退货"]
        self.assertEqual(len(hits), 2)
        self.assertEqual([h["sentence_index"] for h in hits], [0, 2])
        self.assertEqual(result["independent_hit_count"], 2)
        for h in hits:
            self.assertEqual(text[h["start"]:h["end"]], "退货")

    def test_paragraphs_separated_by_newlines(self):
        text = "第一段提到退货\n\n第二段也提到退货"
        result = score_text(text, release(threshold=None))
        hits = [h for h in result["hits"] if h["keyword"] == "退货"]
        self.assertEqual([h["paragraph_index"] for h in hits], [0, 1])
        self.assertEqual(len({h["start"] for h in hits}), 2)

    def test_low_score_routing(self):
        result = score_text("退货", release(threshold=70))
        self.assertEqual(result["total_score"], 40)
        self.assertEqual(result["routing"], "manual_review")

    def test_recompute_checksum_stable(self):
        rel = release()
        text = "退货退款"
        first = score_text(text, rel)
        second = score_text(text, rel)
        self.assertEqual(first["checksum"], second["checksum"])
        self.assertEqual(first["total_score"], second["total_score"])


class ServiceWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.repo = AttributionRepository(os.path.join(self.tmp, "test.sqlite3"))
        self.svc = AttributionService(self.repo)

    def test_seed_v1_and_full_story(self):
        v1 = self.svc.get_release("KW-V1")
        self.assertEqual({t["keyword"] for t in v1["terms"]}, {"退货", "退货退款"})

        scored = self.svc.score_case({"case_id": "C1", "text": "想退货退款"})
        receipt = scored["receipt"]
        task = scored["review_task"]
        self.assertIsNotNone(task)
        self.assertEqual(task["status"], "待领取")

        self.svc.claim_task(task["task_no"], {"reviewer": "甲"})
        self.svc.publish_release({
            "code": "KW-V2", "overlap_policy": "sum_all",
            "terms": [{"keyword": "退货", "weight": 40}, {"keyword": "退货退款", "weight": 60}],
        })
        self.assertEqual(self.svc.get_release("KW-V1")["status"], "superseded")

        rec = self.svc.reconcile({"notice_no": scored["notice"]["notice_no"]})
        self.assertEqual(rec["decision"], "ADOPT_RECEIPT_BASIS")

        self.svc.withdraw_release("KW-V1")
        check = self.svc.verify_routing(task["task_no"])["routing_check"]
        self.assertTrue(check["evidence_verified"])
        self.assertEqual(check["actual_routing"], "manual_review")

        reb = self.svc.request_rebase(task["task_no"], {"target_release_code": "KW-V2"})
        self.assertFalse(reb["ok"])
        self.assertEqual(reb["code"], "REBASE_REJECTED")

        mixed = self.svc.submit_task(task["task_no"], {
            "reviewer": "甲", "verdict": "x",
            "basis": {"release_code": "KW-V2", "receipt_no": receipt["receipt_no"]},
        })
        self.assertEqual(mixed["code"], "MIXED_BASIS")

        done = self.svc.submit_task(task["task_no"], {
            "reviewer": "甲", "verdict": "核对无误",
            "basis": {"release_code": "KW-V1", "receipt_no": receipt["receipt_no"]},
        })
        self.assertTrue(done["ok"])
        self.assertEqual(done["task"]["status"], "已办结")

        # 回执在撤回后仍可查且内容不变
        again = self.svc.get_receipt(receipt["receipt_no"])
        self.assertEqual(again["total_score"], receipt["total_score"])

    def test_missing_proof_reconcile(self):
        rec = self.svc.reconcile({"score_report": {
            "notice_no": "X", "case_id": "C", "release_code": "KW-V1", "score": 60}})
        self.assertEqual(rec["verdict"], "MISSING_PROOF")
        self.assertTrue(any(m["code"] == "RECEIPT" for m in rec["missing_evidence"]))

    def test_claim_guard_and_validation(self):
        scored = self.svc.score_case({"case_id": "C2", "text": "退货退款"})
        no = scored["review_task"]["task_no"]
        with self.assertRaises(DomainError):
            self.svc.claim_task(no, {})
        self.svc.claim_task(no, {"reviewer": "乙"})
        again = self.svc.claim_task(no, {"reviewer": "乙"})
        self.assertFalse(again["ok"])
        with self.assertRaises(DomainError):
            self.svc.score_case({"text": ""})
        with self.assertRaises(DomainError):
            self.svc.publish_release({"terms": []})


if __name__ == "__main__":
    unittest.main(verbosity=2)
