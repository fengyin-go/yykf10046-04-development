#!/usr/bin/env python3
"""词表归因四条验收场景的端到端核对脚本（仅用标准库）。

用法：
    # 先启动后端（建议用独立临时库，避免污染开发数据）：
    WORKBENCH_DB=/tmp/attr-verify.sqlite3 \\
        .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8011 &
    # 再运行：
    python3 scripts/verify_attribution_flow.py http://127.0.0.1:8011

脚本对应任务给出的四组核对：
  1. 原词表 KW-V1 用「退货退款」核对重叠命中合计；
  2. 两个不相邻句子各输入「退货」，凭回执定位两次独立命中；
  3. 打分回包已生成、解释端离线时发新版 KW-V2，再交回旧打分，
     凭回执复算并说明采用哪版 / 缺哪项原证明，且可补取解释；
  4. 撤下旧词表后处理已领低分复核：已证实取数可核对分流；
     把解释换成新词表的申请被拒绝；跨版本回交被拒，同版整套依据回交通过。
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"


def _encode_path(path: str) -> str:
    """对查询串中的非 ASCII 字符做百分号编码，保留结构字符。"""
    if "?" not in path:
        return path
    base, query = path.split("?", 1)
    return base + "?" + urllib.parse.quote(query, safe="=&?/")


PASS = 0
FAIL = 0
FAILURES: list[str] = []


def call(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        BASE + _encode_path(path), data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        FAILURES.append(f"{name} :: {detail}")
        print(f"  ❌ {name} -- {detail}")


def step(title: str) -> None:
    print(f"\n=== {title} ===")


def main() -> int:
    print(f"目标服务：{BASE}")
    status, health = call("GET", "/api/health")
    check("健康检查 200", status == 200 and health.get("ok") is True, f"status={status} body={health}")

    # ------------------------------------------------------------------
    # 场景 1：原词表用「退货退款」核对重叠命中合计
    # ------------------------------------------------------------------
    step("场景1：原词表 KW-V1「退货退款」重叠命中合计")
    status, v1 = call("GET", "/api/keyword-releases/KW-V1")
    check("原词表 KW-V1 存在且可查", status == 200 and v1.get("code") == "KW-V1",
          f"status={status} {v1}")
    kw = {t["keyword"]: t for t in v1.get("terms", [])}
    check("原词表同时含「退货」与「退货退款」", {"退货", "退货退款"} <= set(kw),
          f"terms={list(kw)}")
    check("原词表发布自带重叠口径", v1.get("overlap_policy") in {"longest_span", "sum_all", "priority"},
          f"policy={v1.get('overlap_policy')}")

    overlap_text = "您好，我收到的商品不满意，想申请退货退款，请问多久处理？"
    status, matched = call("POST", "/api/keyword-releases/KW-V1/match", {"text": overlap_text})
    check("试算接口 200", status == 200, f"status={status} {matched}")
    hit_words = [(h["keyword"], h["start"], h["end"]) for h in matched.get("hits", [])]
    overlap_pair = [h for h in matched.get("hits", []) if h["keyword"] in ("退货", "退货退款")]
    check("「退货退款」文本同时命中两个重叠词条",
          len(overlap_pair) == 2 and any(h["keyword"] == "退货退款" for h in overlap_pair)
          and any(h["keyword"] == "退货" for h in overlap_pair),
          f"hits={hit_words}")
    long_hit = next((h for h in matched["hits"] if h["keyword"] == "退货退款"), None)
    short_hit = next((h for h in matched["hits"] if h["keyword"] == "退货"), None)
    check("两条命中区间重叠且起点一致",
          long_hit and short_hit and long_hit["start"] == short_hit["start"]
          and short_hit["end"] < long_hit["end"],
          f"long={long_hit} short={short_hit}")
    policy = matched.get("policy")
    if policy == "longest_span":
        check("按发布口径 longest_span：合计=最长词条 60，短词留痕不计分",
              matched.get("total_score") == 60
              and matched["selected_hit_ids"] == [long_hit["hit_id"]]
              and short_hit["selected"] is False and short_hit["contribution"] == 0,
              f"total={matched.get('total_score')} selected={matched.get('selected_hit_ids')}")
    elif policy == "sum_all":
        check("按发布口径 sum_all：合计=40+60=100", matched.get("total_score") == 100,
              f"total={matched.get('total_score')}")
    else:
        check("按 priority 口径给出唯一计分命中", matched.get("total_score") == 60,
              f"total={matched.get('total_score')}")
    print(f"  回执口径={policy}，重叠命中合计={matched.get('total_score')}，"
          f"命中明细={hit_words}")

    status, scored = call("POST", "/api/attribution/score", {
        "case_id": "CASE-RET-OVERLAP", "text": overlap_text,
    })
    check("正式打分出回执 200", status == 200 and scored.get("ok") is True, f"status={status} {scored}")
    r1 = scored.get("receipt", {})
    n1 = scored.get("notice", {})
    t1 = scored.get("review_task")
    check("回执合计与试算一致（随同一发布口径）", r1.get("total_score") == matched.get("total_score"),
          f"receipt={r1.get('total_score')} match={matched.get('total_score')}")
    check("低分结果写入人工复核待办", t1 is not None and t1.get("status") == "待领取"
          and t1.get("receipt_no") == r1.get("receipt_no"),
          f"task={t1}")
    status, recomputed = call("POST", f"/api/keyword-receipts/{r1.get('receipt_no')}/recompute")
    check("凭回执复算一致", status == 200 and recomputed.get("consistent") is True
          and recomputed.get("total_match") is True,
          f"status={status} recompute={recomputed.get('consistent')}")

    # ------------------------------------------------------------------
    # 场景 2：两个不相邻句子各输入「退货」，两次独立命中分别可查
    # ------------------------------------------------------------------
    step("场景2：两个不相邻句子中的两次独立「退货」命中")
    two_text = "我上周已经提交过一次退货。客服回复说需要三个工作日审核。" \
               "今天快件到了，我还要再办一次退货。"
    status, scored2 = call("POST", "/api/attribution/score", {
        "case_id": "CASE-TWO-INDEPENDENT", "text": two_text,
    })
    check("第二次打分 200", status == 200 and scored2.get("ok") is True, f"{scored2}")
    r2 = scored2["receipt"]
    return_hits = [h for h in r2["hits"] if h["keyword"] == "退货"]
    check("回执含两次「退货」独立命中", len(return_hits) == 2
          and r2.get("independent_hit_count") == 2,
          f"hits={[(h['hit_id'], h['sentence_index']) for h in return_hits]}")
    check("两次命中位于不同句子（不相邻：句0 与 句2）",
          sorted(h["sentence_index"] for h in return_hits) == [0, 2]
          and len({h["paragraph_index"] for h in return_hits}) >= 1,
          f"sentences={[h['sentence_index'] for h in return_hits]}")
    check("偏移可回查原文且定位片段正确",
          all(two_text[h["start"]:h["end"]] == "退货" for h in return_hits),
          "offset slice mismatch")
    check("两次命中的位置互不相同且各自带上下文",
          return_hits[0]["start"] != return_hits[1]["start"]
          and all(h.get("excerpt") for h in return_hits),
          f"positions={[(h['start'], h['end'], h['excerpt']) for h in return_hits]}")
    status, hits_resp = call("GET", f"/api/keyword-receipts/{r2['receipt_no']}/hits")
    check("回执命中明细接口可分别查到两条", status == 200 and len(hits_resp.get("hits", [])) == 2,
          f"status={status} n={len(hits_resp.get('hits', []))}")
    status, para_hits = call("GET", f"/api/attribution/receipts/{r2['receipt_no']}/hits?paragraph=0")
    check("可按段落过滤命中", status == 200 and len(para_hits.get("hits", [])) >= 1,
          f"status={status}")

    # ------------------------------------------------------------------
    # 场景 3：离线期间发新版，交回旧打分，凭回执复算/说明版本或缺证
    # ------------------------------------------------------------------
    step("场景3：发新版 KW-V2 后交回旧打分，对账与解释补取")
    v2_body = {
        "code": "KW-V2", "version": "v2", "name": "退货口径更正版",
        "overlap_policy": "sum_all", "low_threshold": 70,
        "published_by": "负责人",
        "note": "负责人更正口径：重叠命中按同次发布全部计权合计。",
        "terms": [
            {"keyword": "退货", "映射类别": "退货咨询", "权重系数": 40, "匹配模式": "contains"},
            {"keyword": "退货退款", "映射类别": "退货退款", "权重系数": 60, "匹配模式": "contains"},
        ],
    }
    status, pub2 = call("POST", "/api/keyword-releases", v2_body)
    if status == 409 or (isinstance(pub2, dict) and pub2.get("code") == "RELEASE_CODE_EXISTS"):
        status, pub2 = call("GET", "/api/keyword-releases/KW-V2")
        check("KW-V2 已存在（重复运行），直接复用", status == 200, f"{pub2}")
        v2 = pub2
    else:
        check("新版词表 KW-V2 发布成功", status == 200 and pub2.get("ok") is True
              and pub2["release"]["status"] == "active", f"status={status} {pub2}")
        v2 = pub2.get("release", pub2)
    status, v1_after = call("GET", "/api/keyword-releases/KW-V1")
    check("旧版 KW-V1 被新版替代为 superseded（仍可查）",
          status == 200 and v1_after.get("status") == "superseded",
          f"status={status} status={v1_after.get('status')}")

    # 新推理按实际生效口径 KW-V2 解释
    status, new_round = call("POST", "/api/attribution/score", {
        "case_id": "CASE-NEW-ROUND-V2", "text": "我要退货退款",
    })
    nr = new_round.get("receipt", {})
    check("新打分默认采用生效中的 KW-V2 口径",
          status == 200 and nr.get("release_code") == "KW-V2"
          and nr.get("overlap_policy") == "sum_all" and nr.get("total_score") == 100,
          f"status={status} release={nr.get('release_code')} total={nr.get('total_score')}")

    # 迟到的旧打分通知交回对账（N1 属于场景1 的 KW-V1 回执）
    status, rec = call("POST", "/api/attribution/reconcile", {"notice_no": n1["notice_no"]})
    check("旧通知凭回执复算成功", status == 200 and rec.get("verdict") == "CONSISTENT"
          and rec.get("decision") == "ADOPT_RECEIPT_BASIS", f"status={status} {rec.get('message')}")
    check("对账明确采用旧版 KW-V1 整套依据",
          rec.get("adopted_release", {}).get("code") == "KW-V1"
          and rec.get("version_match") is True
          and rec.get("recomputed_score") == r1.get("total_score"),
          f"adopted={rec.get('adopted_release')} recomputed={rec.get('recomputed_score')}")

    # 只有一份无回执的迟到旧打分包：必须指出仍缺哪项原证明
    status, ghost = call("POST", "/api/attribution/reconcile", {
        "score_report": {
            "notice_no": "NTF-LATE-UNKNOWN", "case_id": "CASE-LATE-GHOST",
            "release_code": "KW-V1", "score": 60, "category": "退货退款",
        },
    })
    missing_codes = {m["code"] for m in ghost.get("missing_evidence", [])}
    check("无回执旧打分被判定缺原证明",
          status == 200 and ghost.get("verdict") == "MISSING_PROOF"
          and ghost.get("decision") == "NEED_SUPPLEMENT", f"{ghost}")
    check("逐项点名缺失证明（回执/发布快照/命中位置/原文）",
          {"RECEIPT", "RELEASE_SNAPSHOT", "HIT_SPANS", "ORIGINAL_TEXT"} <= missing_codes,
          f"missing={missing_codes}")

    # 解释端补取解释：即使 KW-V2 已生效，旧通知仍能拿到 KW-V1 冻结解释
    status, expl = call("GET", f"/api/score-notices/{n1['notice_no']}/explanation")
    check("离线后可补取旧通知解释", status == 200 and expl.get("ok") is True, f"status={status} {expl}")
    check("补取的解释仍沿用 KW-V1 当时词与口径",
          expl.get("release", {}).get("code") == "KW-V1"
          and expl.get("release", {}).get("overlap_policy") == "longest_span"
          and any(line["kind"] == "overlap_evidence" for line in expl.get("explanation", {}).get("lines", [])),
          f"release={expl.get('release', {}).get('code')}")
    status, fetched = call("POST", f"/api/score-notices/{n1['notice_no']}/explanation/fetch")
    check("补取动作留痕成功", status == 200 and fetched.get("ok") is True, f"status={status}")

    # 跨版本拼接的对账裁决（旧回执 + 声称 KW-V2 的分数包）
    status, mixed_rec = call("POST", "/api/attribution/reconcile", {
        "receipt_no": r1["receipt_no"], "release_code": "KW-V2", "score": 100,
    })
    check("分数声称新版而回执是旧版时裁决 MIXED_VERSION/拒绝",
          mixed_rec.get("decision") == "REJECT_MIXED" and mixed_rec.get("version_match") is False,
          f"decision={mixed_rec.get('decision')} msg={mixed_rec.get('message')}")

    # ------------------------------------------------------------------
    # 场景 4：撤下旧词表后办理已领低分复核
    # ------------------------------------------------------------------
    step("场景4：撤下 KW-V1 后办理已领复核与换版申请")
    task_no = t1["task_no"]
    status, claim = call("POST", f"/api/review-tasks/{task_no}/claim",
                         {"reviewer": "分析员小林", "desk": "独立复核台"})
    check("分析员在独立复核台领取案件",
          status == 200 and claim.get("ok") is True and claim["task"]["status"] == "已领取",
          f"status={status} {claim}")

    status, wd = call("POST", "/api/keyword-releases/KW-V1/withdraw",
                      {"operator": "负责人", "reason": "新口径已上线，撤下旧词表"})
    check("撤下旧词表 KW-V1", status == 200 and (wd.get("release", {}).get("status") == "withdrawn"
          or wd.get("code") == "ALREADY_WITHDRAWN"), f"status={status} {wd}")
    status, r1_after = call("GET", f"/api/keyword-receipts/{r1['receipt_no']}")
    check("词表撤回后已办/在办回执仍可查且沿用当时词与得分",
          status == 200 and r1_after.get("release_code") == "KW-V1"
          and r1_after.get("total_score") == r1.get("total_score")
          and {t["keyword"] for t in r1_after["release"]["terms"]} == {"退货", "退货退款"},
          f"status={status} score={r1_after.get('total_score')}")

    status, routing = call("POST", f"/api/review-tasks/{task_no}/verify-routing")
    rc = routing.get("routing_check", {})
    check("原取数已证实，可核对实际分流",
          status == 200 and rc.get("evidence_verified") is True
          and rc.get("recompute_consistent") is True
          and rc.get("actual_routing") == "manual_review"
          and rc.get("frozen_score") == r1.get("total_score"),
          f"routing_check={rc}")

    status, rebase = call("POST", f"/api/review-tasks/{task_no}/rebase-request", {
        "target_release_code": "KW-V2", "applicant": "解释工作台",
        "reason": "离线重试只拿到旧通知，希望把解释换成新词表",
    })
    check("把解释换成新词表的申请被拒绝",
          status == 200 and rebase.get("ok") is False and rebase.get("code") == "REBASE_REJECTED"
          and rebase.get("request", {}).get("status") == "已拒绝",
          f"status={status} {rebase.get('code')} {rebase.get('message')}")
    status, task_now = call("GET", f"/api/review-tasks/{task_no}")
    check("拒绝换版后案件仍绑定旧回执、状态仍为已领取",
          task_now.get("status") == "已领取" and task_now.get("receipt_no") == r1["receipt_no"]
          and task_now.get("release_code") == "KW-V1", f"task={task_now.get('status')}")
    status, reqs = call("GET", "/api/review-rebase-requests")
    check("换版申请留痕可查", status == 200 and any(
        q.get("task_no") == task_no and q.get("decision") == "REJECTED"
        for q in reqs.get("items", [])), f"requests={reqs.get('total')}")

    status, mixed_submit = call("POST", f"/api/review-tasks/{task_no}/submit", {
        "reviewer": "分析员小林", "verdict": "试图用新口径解释回交",
        "basis": {"release_code": "KW-V2", "receipt_no": r1["receipt_no"]},
    })
    check("分数旧版+解释新版的回交被拒（不接受各来自一边）",
          status == 200 and mixed_submit.get("ok") is False
          and mixed_submit.get("code") == "MIXED_BASIS",
          f"status={status} code={mixed_submit.get('code')}")

    status, done = call("POST", f"/api/review-tasks/{task_no}/submit", {
        "reviewer": "分析员小林",
        "verdict": "原文确为退货退款重叠命中，按 KW-V1 当时口径合计 60 分，确认退货退款，转对应流程。",
        "final_category": "退货退款",
        "basis": {"release_code": "KW-V1", "receipt_no": r1["receipt_no"]},
    })
    check("同版同回执整套依据回交通过并办结",
          status == 200 and done.get("ok") is True and done["task"]["status"] == "已办结"
          and done.get("basis_verification", {}).get("checksum_match") is True
          and done.get("basis_verification", {}).get("routing_verified") is True,
          f"status={status} {done.get('code')} {done.get('message')}")
    check("办结记录可证实采用旧整套依据",
          done["task"].get("basis_verification", {}).get("adopted") == "same_release_full_basis"
          and done["task"]["basis"]["release_code"] == "KW-V1",
          f"basis={done['task'].get('basis_verification')}")

    # 别名路由与既有通用模块互不干扰
    status, alias_tasks = call("GET", "/api/review-tasks?status=已办结")
    check("别名 /api/review-tasks 可按状态查询", status == 200 and alias_tasks.get("total", 0) >= 1,
          f"status={status}")
    status, generic_keyword = call("GET", "/api/keyword?size=200")
    check("既有通用 /api/keyword 模块路由不受影响", status == 200 and generic_keyword.get("total") == 3,
          f"status={status} total={generic_keyword.get('total')}")
    status, missing = call("GET", "/api/keyword-receipts/RC-999999")
    check("不存在回执返回 404 结构化错误", status == 404 and missing.get("code") == "RECEIPT_NOT_FOUND",
          f"status={status} {missing}")

    print(f"\n================ 结果：{PASS} 通过 / {FAIL} 失败 ================")
    if FAILURES:
        print("失败项：")
        for item in FAILURES:
            print(" -", item)
        return 1
    print("四条场景全部核对通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
