# 词表发布与关键词归因回执（重叠命中规则）

本目录在通用 18 模块工作台之外，新增了一套**词表按次发布 → 预测打分出回执 →
低分入复核待办 → 领取/回交版本校验 → 回执永久可查可复算**的领域子系统，
代码在 `app/attribution/`：

| 文件 | 职责 |
| --- | --- |
| `engine.py` | 纯函数：段落/句子切分、多词条命中定位、重叠分组与三种命中口径、合计、校验和、解释文本、复算 |
| `repository.py` | SQLite 持久化（与通用模块同一个 `WORKBENCH_DB`，独立 `attr_*` 表），首次启动播种历史原词表 `KW-V1` |
| `service.py` | 领域规则与状态流转：发布/撤回/模型确认、打分、对账、解释补取、待办领取/核对分流/换版申请/回交校验 |
| `router.py` | HTTP 路由，canonical 前缀 `/api/attribution/*`，并注册领域别名 `/api/keyword-releases/*`、`/api/keyword-receipts/*`、`/api/keyword-scores`、`/api/score-notices/*`、`/api/review-tasks/*` |
| `tests/test_attribution.py` | 引擎与完整故事的离线单元测试（12 项） |
| `scripts/verify_attribution_flow.py` | 四条验收场景的 HTTP 端到端核对（43 项断言，仅标准库） |
| `scripts/run_scenario_checks.sh` | 临时库起服务并运行上述核对的一键脚本 |

前端页面：`frontend/src/views/AttributionView.vue`，路由 `/attribution`，
侧边栏「词表归因」；API 封装在 `frontend/src/api/attribution.ts`。

## 核心规则（与任务口径一一对应）

1. **重叠词条只能按同一次词表发布给出的命中口径计分。** 每次发布（Release）
   是不可变快照，内含每个词条的词、映射类别、权重、匹配模式、优先级，以及
   `overlap_policy`：
   - `longest_span`（默认，原词表 KW-V1 使用）：重叠区间只计最长词条；
     较短重叠命中仍作为 `overlapped_evidence` 留在回执里，但 `contribution=0`；
   - `sum_all`：重叠命中全部计分，合计为各选中命中贡献之和；
   - `priority`：重叠区间只计 `priority` 最高者（同级取最长、再比权重）。
2. **每次推理按实际生效口径解释。** 打分默认取当前 `active` 发布；也可显式传
   `release_code` 按历史发布复算。发布新版会把旧版置为 `superseded`；撤回置
   `withdrawn`，但**不删除、不改写**任何回执。
3. **归因回执（Receipt）是原证明。** 冻结：原文全文与 SHA-256、整份发布快照、
   每条命中的词快照/类别/权重/字符偏移/段落与句子序号/上下文片段、重叠组与
   选择结果、分项与合计、校验和、可读解释、证据清单。回执与通知一经写出不可变；
   词表撤回后 `GET /api/keyword-receipts/{no}` 仍返回当时词和得分。
4. **低分自动入人工复核待办。** 合计 `< release.low_threshold` 时
   `routing=manual_review`，自动创建 `RV-######` 待办（`待领取 → 已领取 → 已办结`），
   待办绑定唯一 `receipt_no` 与 `release_code`，供 `/attribution` 复核详情页办理。
5. **回交必须同版同据。** `submit` 校验：回交声明的 `basis.release_code` 与
   `basis.receipt_no` 必须等于待办绑定的版本与回执；并用冻结快照复算
   （总分、选中命中、校验和、原文偏移切片全部一致）。分数来自旧版、解释声明
   新版时返回 `ok:false, code:"MIXED_BASIS"`；同版另一张回执返回
   `BASIS_RECEIPT_MISMATCH`；复算不一致返回 `RECOMPUTE_MISMATCH`。
6. **已领案件申请把解释换成新词表一律拒绝并留痕**
   （`POST /api/review-tasks/{no}/rebase-request` →
   `code:"REBASE_REJECTED"`，申请记录写入 `attr_request` 与事件流）；
   若原证明不完整则对账/办理链路会点名缺失证据项（`NEED_SUPPLEMENT`）。
7. **旧打分可交回对账。** `POST /api/attribution/reconcile` 接受
   `notice_no` / `receipt_no` / `score_report`（裸分数包）：
   - 找到回执 → 复算并裁决 `ADOPT_RECEIPT_BASIS`（采用回执冻结的那版整套依据）、
     `REJECT_MIXED`（版本拼接）或 `RECOMPUTE_MISMATCH`；
   - 找不到回执/快照 → `MISSING_PROOF` + `missing_evidence`
     （`RECEIPT`、`RELEASE_SNAPSHOT`、`TERM_SNAPSHOT`、`HIT_SPANS`、
     `ORIGINAL_TEXT`、`SCORE_BREAKDOWN`）。
8. **解释缺失可补取。** `GET /api/score-notices/{no}/explanation` 只读组装；
   `POST .../explanation/fetch` 标记已补取并记事件。解释永远从冻结回执生成，
   不受后续发版/撤回影响。
9. **不同段落的独立命中分别可查。** 每条命中带 `paragraph_index`、
   `sentence_index`、全局 `[start,end)` 与 `matched_text`；
   `GET /api/keyword-receipts/{no}/hits?paragraph=0` 可按段过滤。

## 播种数据

服务首次启动且 `attr_release` 为空时写入历史原词表：

- `code=KW-V1`，`version=v1`，状态 `active`，口径 `longest_span`，
  `low_threshold=70`，负责人发布，模型侧 `model-kg-2026-08` 已确认；
- 词条：`退货 → 退货咨询，权重 40，contains，priority 10`；
  `退货退款 → 退货退款，权重 60，contains，priority 20`。

因此原文「我想申请退货退款」中两条命中区间同为 `[7,11)` 一类重叠：
按 KW-V1 口径合计 **60**（只计「退货退款」），低于 70 → 生成低分复核待办；
而两个不相邻句子各出现一次「退货」时为两条独立命中，合计 40+40=80。

## 主要接口

所有写接口接受 JSON；中文字段名（`关键词/映射类别/权重系数/命中口径/原文/案例编号`
等）与英文字段名等价。业务规则拒绝沿用工作台约定：HTTP 200 +
`{"ok": false, "code": "...", "message": "..."}`；请求/资源错误返回 4xx +
`{"ok": false, "code": "...", "message": "..."}`。

### 词表发布

| 方法与路径 | 说明 |
| --- | --- |
| `POST /api/keyword-releases`（= `/api/attribution/releases`） | 发布新词表。body：`{code?, version?, name?, overlap_policy, low_threshold?, published_by?, note?, terms:[{keyword, category, weight, match_mode?, priority?}]}` |
| `GET /api/keyword-releases` | 发布列表（含已撤回，快照完整） |
| `GET /api/keyword-releases/{code}` | 发布快照（撤回后仍可查） |
| `POST /api/keyword-releases/{code}/withdraw` | 撤下旧词表 `{operator?, reason?}` |
| `POST /api/keyword-releases/{code}/acknowledge` | 模型侧领取并确认分数 `{model_version, confirmed_by, score_confirmed?}` |
| `POST /api/keyword-releases/{code}/match` | 只读试算重叠合计 `{text}`，不落回执 |
| `POST /api/attribution/match`（`/inspect`） | 按 `release_code?`（缺省生效版）试算 |

### 打分与回执

| 方法与路径 | 说明 |
| --- | --- |
| `POST /api/attribution/score`（= `/api/keyword-scores`、`/api/keyword/score`） | 打分并出回执；body `{case_id?, text, release_code?, idempotency_key?}`；返回 `{ok,message,receipt,notice,review_task}`，低分自动建待办 |
| `GET /api/keyword-receipts` | 回执列表，可按 `case_id/release_code/routing/notice_no` 过滤 |
| `GET /api/keyword-receipts/{no}` | 回执详情（冻结词表、全部命中、解释、校验和） |
| `GET /api/keyword-receipts/{no}/hits?paragraph=` | 命中明细（可按段落） |
| `POST|GET /api/keyword-receipts/{no}/recompute` | 凭冻结原文+快照复算，返回一致性与明细 |
| `GET /api/score-notices` / `GET /api/score-notices/{no}` | 打分通知 |
| `GET /api/score-notices/{no}/explanation` | 补取/组装解释（只读） |
| `POST /api/score-notices/{no}/explanation/fetch` | 标记补取并审计 |
| `POST /api/attribution/reconcile`（= `/api/keyword-reconcile`、`/api/score-notices/reconcile`） | 旧打分交回对账，见上 |

### 复核待办（独立复核台）

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/review-tasks?status=&claimed_by=&case_id=` | 待办列表 |
| `GET /api/review-tasks/{no}` | 待办详情（内嵌 `receipt` 与 `notice`） |
| `POST /api/review-tasks/{no}/claim` | 领取 `{reviewer}` → `已领取` |
| `POST /api/review-tasks/{no}/verify-routing` | 撤回词表后核对实际分流与原取数证据 |
| `POST /api/review-tasks/{no}/rebase-request` | 申请更换解释词表 `{target_release_code, applicant?, reason?}`；跨版拒绝并留痕 |
| `POST /api/review-tasks/{no}/submit` | 回交办结 `{reviewer, verdict, final_category?, basis:{release_code, receipt_no}}`；三重一致性闸门 |
| `GET /api/review-rebase-requests` | 换版申请记录 |
| `GET /api/attribution/events` / `GET /api/attribution/stats` | 审计事件流 / 计数 |

完整机器可读契约见启动后的 `/openapi.json` 与 `/docs`。

## 四条验收场景的自动化核对

```bash
cd backend
# 单元测试（不依赖服务与第三方包）
PYTHONPATH=. .venv/bin/python -m unittest discover -s tests -v

# 端到端四场景（自动用临时库起 8011 并在结束后关闭）
./scripts/run_scenario_checks.sh 8011
# 或对已运行的服务：
.venv/bin/python scripts/verify_attribution_flow.py http://127.0.0.1:8000
```

脚本断言与任务末段四句话一一对应：

1. **原词表重叠合计**：`KW-V1` 含 `退货`/`退货退款`；对「…退货退款…」试算与正式打分都得到
   两条重叠命中、按 `longest_span` 合计 60、短词留痕不计分，复算一致并产生低分待办。
2. **两个不相邻独立命中**：含「退货。…无关句…。…退货。」的文本产出两条命中，
   分属句子 0 与句子 2，偏移切片均可回原文核对，`/hits` 与段落过滤分别可查。
3. **新版/旧打分/缺证**：发布 `KW-V2`（`sum_all`）后旧版转替代；新打分默认走 V2
   （「退货退款」合计 100）；交回旧通知 `NTF-…` 对账裁决 `ADOPT_RECEIPT_BASIS`、
   采用 KW-V1、复算 60；无回执的迟到裸分数包裁决 `MISSING_PROOF` 并逐项列出缺失证明；
   旧通知解释在 V2 生效后仍可补取且内容为 KW-V1；旧回执配 V2 分数裁决 `REJECT_MIXED`。
4. **撤旧表后办理**：领取待办 → 撤回 KW-V1 → 回执仍可查且词/分不变 →
   `verify-routing` 证实证据并核对实际分流 `manual_review` → 换 V2 解释申请被
   `REBASE_REJECTED` 且留痕 → V2 口径回交被 `MIXED_BASIS` 拒绝 → 以
   KW-V1+原回执同版回交通过并办结，`basis_verification` 证明采用旧整套依据。

## 存储与运行

- 默认数据库 `backend/runtime/workbench.sqlite3`（已在 `.gitignore` 的 `/backend/runtime/`）；
  可用环境变量 `WORKBENCH_DB` 指向独立库做隔离验证。
- 启动方式不变：`cd backend && ./run.sh`（uvicorn `127.0.0.1:8000`）；
  前端 `cd frontend && npm run dev`（5173，`/api` 代理到 8000）或 `npm run build` 产物。
- 新增路由在 `app/main.py` 中先于通用资源路由注册，`/api/keyword` 等 18 个通用模块
  的既有行为与种子数据保持不变（核对脚本断言 `/api/keyword` 仍为 3 条种子）。
