<template>
  <section class="attr-page" data-testid="attribution-page">
    <header class="page-head">
      <div>
        <h2>词表归因台</h2>
        <p class="page-desc">
          词表按次发布并冻结重叠命中口径；预测打分出具归因回执，分析员可核对命中原文与分项得分；
          低分结果写入复核待办，回交时校验分数与解释同一次发布，词表撤回后回执仍可查、可复算。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-publish" type="button" @click="openPublish">
          发布新词表
        </button>
        <button class="btn" type="button" @click="reloadAll">刷新</button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card"><span class="stat-label">词表发布</span><strong class="stat-value">{{ stats.releases ?? '—' }}</strong></article>
      <article class="stat-card"><span class="stat-label">归因回执</span><strong class="stat-value">{{ stats.receipts ?? '—' }}</strong></article>
      <article class="stat-card"><span class="stat-label">待领取复核</span><strong class="stat-value warn">{{ stats.tasks_pending ?? '—' }}</strong></article>
      <article class="stat-card"><span class="stat-label">已领取办理中</span><strong class="stat-value">{{ stats.tasks_claimed ?? '—' }}</strong></article>
      <article class="stat-card"><span class="stat-label">已办结</span><strong class="stat-value ok">{{ stats.tasks_done ?? '—' }}</strong></article>
    </div>

    <nav class="tab-bar" role="tablist">
      <button v-for="tab in tabs" :key="tab.key" class="tab" :class="{ active: activeTab === tab.key }"
              :data-testid="`tab-${tab.key}`" type="button" role="tab"
              :aria-selected="activeTab === tab.key" @click="switchTab(tab.key)">
        {{ tab.label }}
        <span v-if="tab.key === 'tasks' && stats.tasks_pending" class="tab-badge">{{ stats.tasks_pending }}</span>
      </button>
    </nav>

    <p v-if="pageError" class="error-banner" role="alert" data-testid="page-error">{{ pageError }}</p>
    <p v-if="actionMessage" class="notice-banner" :class="{ bad: !actionOk }" role="status" data-testid="action-message">
      {{ actionMessage }}
      <button class="link" type="button" @click="actionMessage = ''">关闭</button>
    </p>

    <!-- ================= 词表发布 ================= -->
    <div v-if="activeTab === 'releases'" class="tab-panel" data-testid="panel-releases">
      <div class="table-scroll"><table class="data-table">
        <thead><tr>
          <th>发布编号</th><th>版本</th><th>词表名称</th><th>重叠命中口径</th><th>词条</th>
          <th>低分阈值</th><th>状态</th><th>模型确认</th><th>发布时间</th><th>操作</th>
        </tr></thead>
        <tbody>
          <tr v-for="rel in releases" :key="rel.code" :data-testid="`release-${rel.code}`">
            <td class="mono">{{ rel.code }}</td>
            <td>{{ rel.version }}</td>
            <td>{{ rel.name }}</td>
            <td><span class="policy-chip" :title="rel.overlap_policy_label">{{ policyShort(rel.overlap_policy) }}</span></td>
            <td>{{ rel.terms.length }} 条</td>
            <td>{{ rel.low_threshold ?? '—' }}</td>
            <td><span class="status-pill" :class="`st-${rel.status}`">{{ statusLabel(rel.status) }}</span></td>
            <td>{{ rel.model_ack ? (rel.model_ack.model_version || '已确认') : '未领取' }}</td>
            <td class="nowrap">{{ fmtTime(rel.published_at) }}</td>
            <td class="row-actions">
              <button class="link" :data-testid="`release-match-${rel.code}`" type="button" @click="openMatch(rel)">试算核对</button>
              <button v-if="!rel.model_ack" class="link" type="button" @click="acknowledge(rel)">模型确认领取</button>
              <button v-if="rel.status !== 'withdrawn'" class="link danger" type="button" @click="withdraw(rel)">撤下</button>
              <button class="link" type="button" @click="viewRelease(rel)">快照</button>
            </td>
          </tr>
          <tr v-if="!releases.length"><td colspan="10" class="empty-state">暂无词表发布</td></tr>
        </tbody>
      </table></div>
    </div>

    <!-- ================= 归因回执 ================= -->
    <div v-if="activeTab === 'receipts'" class="tab-panel" data-testid="panel-receipts">
      <form class="score-form" data-testid="score-form" @submit.prevent="submitScore">
        <label class="score-field"><span>案例编号</span><input v-model="scoreForm.caseId" placeholder="CASE-xxx" /></label>
        <label class="score-field grow"><span>案例原文（用于打分与回执定位）</span>
          <textarea v-model="scoreForm.text" rows="2" placeholder="例如：我想申请退货退款，请问多久到账？"></textarea>
        </label>
        <label class="score-field"><span>指定词表（留空用生效版）</span>
          <select v-model="scoreForm.releaseCode">
            <option value="">当前生效词表</option>
            <option v-for="rel in releases" :key="rel.code" :value="rel.code">{{ rel.code }}（{{ statusLabel(rel.status) }}）</option>
          </select>
        </label>
        <button class="btn primary" type="submit" :disabled="busy">打分并出具回执</button>
      </form>

      <div class="reconcile-box">
        <strong>旧打分交回对账：</strong>
        <input v-model="reconcileNotice" class="reconcile-input" placeholder="输入打分通知编号，如 NTF-000001" />
        <button class="btn" data-testid="reconcile-by-notice" type="button" :disabled="busy" @click="reconcileByNotice">凭回执复算</button>
        <button class="btn ghost" type="button" @click="runReconcile({ score_report: { notice_no: reconcileNotice || 'NTF-UNKNOWN', release_code: 'KW-V1', score: 60 } })">
          模拟无回执旧通知（缺证）
        </button>
      </div>
      <div v-if="reconcileResult" class="reconcile-result" :class="reconcileResult.decision === 'ADOPT_RECEIPT_BASIS' ? 'ok' : 'warn'"
           data-testid="reconcile-result">
        <p><strong>{{ reconcileResult.verdict }} / {{ reconcileResult.decision }}</strong>：{{ reconcileResult.message }}</p>
        <p v-if="reconcileResult.adopted_release">
          采用版本：<code>{{ reconcileResult.adopted_release.code }} {{ reconcileResult.adopted_release.version }}</code>
          （当前状态：{{ reconcileResult.adopted_release.status_now ?? '—' }}）；
          记录分 {{ reconcileResult.recorded_score ?? '—' }}，复算分 {{ reconcileResult.recomputed_score ?? '—' }}
        </p>
        <ul v-if="reconcileResult.missing_evidence?.length" class="missing-list">
          <li v-for="m in reconcileResult.missing_evidence" :key="m.code">缺原证明：{{ m.label }}（{{ m.code }}）</li>
        </ul>
      </div>

      <div class="table-scroll"><table class="data-table">
        <thead><tr>
          <th>回执编号</th><th>案例</th><th>词表版本</th><th>口径</th><th>重叠合计</th>
          <th>命中（独立/重叠组）</th><th>分流</th><th>出具时间</th><th>操作</th>
        </tr></thead>
        <tbody>
          <tr v-for="rc in receipts" :key="rc.receipt_no" :data-testid="`receipt-${rc.receipt_no}`">
            <td class="mono">{{ rc.receipt_no }}</td>
            <td>{{ rc.case_id }}</td>
            <td>{{ rc.release_code }} {{ rc.release_version }}</td>
            <td>{{ policyShort(rc.overlap_policy) }}</td>
            <td><strong>{{ fmtScore(rc.total_score) }}</strong></td>
            <td>{{ rc.raw_hit_count }}（{{ rc.independent_hit_count }} / {{ rc.overlap_group_count }}）</td>
            <td><span class="routing-pill" :class="rc.routing === 'manual_review' ? 'low' : 'auto'">
              {{ rc.routing === 'manual_review' ? '人工复核' : '自动分类' }}</span></td>
            <td class="nowrap">{{ fmtTime(rc.created_at) }}</td>
            <td class="row-actions">
              <button class="link" :data-testid="`receipt-detail-${rc.receipt_no}`" type="button" @click="openReceipt(rc.receipt_no)">核对原文</button>
              <button class="link" type="button" @click="recompute(rc.receipt_no)">复算</button>
              <button class="link" type="button" @click="fetchExplanation(rc.notice_no)">补取解释</button>
            </td>
          </tr>
          <tr v-if="!receipts.length"><td colspan="9" class="empty-state">暂无归因回执，可在上方打分</td></tr>
        </tbody>
      </table></div>
    </div>

    <!-- ================= 复核待办 ================= -->
    <div v-if="activeTab === 'tasks'" class="tab-panel" data-testid="panel-tasks">
      <div class="filter-bar task-filters">
        <button v-for="f in taskFilters" :key="f.value" class="btn"
                :class="{ primary: taskStatusFilter === f.value }" type="button"
                :data-testid="`task-filter-${f.value || 'all'}`" @click="loadTasks(f.value)">
          {{ f.label }}
        </button>
      </div>
      <div class="table-scroll"><table class="data-table">
        <thead><tr>
          <th>待办编号</th><th>案例</th><th>绑定回执</th><th>打分依据</th><th>分数/阈值</th>
          <th>预测类别</th><th>状态</th><th>复核人</th><th>操作</th>
        </tr></thead>
        <tbody>
          <tr v-for="task in tasks" :key="task.task_no" :data-testid="`task-${task.task_no}`" :data-status="task.status">
            <td class="mono">{{ task.task_no }}</td>
            <td>{{ task.case_id }}</td>
            <td class="mono">{{ task.receipt_no }}</td>
            <td>{{ task.release_code }} {{ task.release_version }}</td>
            <td>{{ fmtScore(task.score) }} / {{ task.threshold ?? '—' }}</td>
            <td>{{ task.category ?? '—' }}</td>
            <td><span class="status-pill" :class="`st-${taskStatusClass(task.status)}`">{{ task.status }}</span></td>
            <td>{{ task.claimed_by || '—' }}</td>
            <td class="row-actions">
              <button class="link" :data-testid="`task-detail-${task.task_no}`" type="button" @click="openTask(task.task_no)">办理详情</button>
              <button v-if="task.status === '待领取'" class="link primary-link" type="button" @click="openClaim(task)">领取</button>
            </td>
          </tr>
          <tr v-if="!tasks.length"><td colspan="9" class="empty-state">暂无复核待办</td></tr>
        </tbody>
      </table></div>
    </div>

    <!-- ================= 审计轨迹 ================= -->
    <div v-if="activeTab === 'events'" class="tab-panel" data-testid="panel-events">
      <div class="table-scroll"><table class="data-table">
        <thead><tr><th>时间</th><th>事件</th><th>对象</th><th>内容</th></tr></thead>
        <tbody>
          <tr v-for="(ev, i) in events" :key="i">
            <td class="nowrap">{{ fmtTime(ev.ts) }}</td>
            <td class="mono">{{ ev.kind }}</td>
            <td class="mono">{{ ev.ref ?? '—' }}</td>
            <td class="event-payload">{{ JSON.stringify(ev.payload) }}</td>
          </tr>
          <tr v-if="!events.length"><td colspan="4" class="empty-state">暂无事件</td></tr>
        </tbody>
      </table></div>
    </div>

    <!-- ================= 发布新词表弹窗 ================= -->
    <div v-if="showPublish" class="modal-backdrop" data-testid="publish-modal" @click.self="showPublish = false">
      <form class="modal wide" @submit.prevent="submitPublish">
        <h3>发布词表（冻结本次命中口径）</h3>
        <div class="form-grid">
          <label class="create-field"><span>发布编号（留空自动生成）</span><input v-model="publishForm.code" placeholder="KW-V3" /></label>
          <label class="create-field"><span>版本</span><input v-model="publishForm.version" placeholder="v3" /></label>
          <label class="create-field"><span>词表名称</span><input v-model="publishForm.name" placeholder="退货口径更正版" /></label>
          <label class="create-field"><span>负责人</span><input v-model="publishForm.published_by" /></label>
          <label class="create-field"><span>重叠命中口径</span>
            <select v-model="publishForm.overlap_policy" data-testid="publish-policy">
              <option value="longest_span">longest_span 重叠取最长（短词留痕不计分）</option>
              <option value="sum_all">sum_all 重叠全计（权重逐项合计）</option>
              <option value="priority">priority 优先级制胜</option>
            </select>
          </label>
          <label class="create-field"><span>低分阈值（合计低于此值转人工）</span>
            <input v-model="publishForm.low_threshold" type="number" step="0.1" placeholder="70" />
          </label>
        </div>
        <div class="terms-editor">
          <div class="terms-head"><span>词条（同一次发布内不可重复）</span>
            <button class="btn" type="button" @click="addTermRow">+ 添加词条</button>
          </div>
          <table class="data-table term-table">
            <thead><tr><th>关键词</th><th>映射类别</th><th>权重/分值</th><th>匹配模式</th><th>优先级</th><th></th></tr></thead>
            <tbody>
              <tr v-for="(term, idx) in publishForm.terms" :key="idx">
                <td><input v-model="term.keyword" data-testid="term-keyword" placeholder="退货" /></td>
                <td><input v-model="term.category" placeholder="退货咨询" /></td>
                <td><input v-model="term.weight" type="number" step="0.1" /></td>
                <td><select v-model="term.match_mode"><option value="contains">contains 包含</option><option value="exact">exact 边界精确</option><option value="regex">regex 正则</option></select></td>
                <td><input v-model="term.priority" type="number" step="1" /></td>
                <td><button class="link danger" type="button" @click="publishForm.terms.splice(idx, 1)">删除</button></td>
              </tr>
            </tbody>
          </table>
        </div>
        <label class="create-field"><span>附注</span><input v-model="publishForm.note" /></label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showPublish = false">取消</button>
          <button class="btn primary" data-testid="submit-publish" type="submit" :disabled="busy">{{ busy ? '提交中…' : '确认发布并生效' }}</button>
        </div>
      </form>
    </div>

    <!-- ================= 试算核对弹窗 ================= -->
    <div v-if="showMatch" class="modal-backdrop" @click.self="showMatch = false">
      <div class="modal wide">
        <h3>按 {{ matchRelease?.code }}（{{ policyShort(matchRelease?.overlap_policy || '') }}）试算重叠合计</h3>
        <textarea v-model="matchText" class="match-text" rows="3" placeholder="输入待核对原文，如：我想申请退货退款"></textarea>
        <div class="page-actions">
          <button class="btn" type="button" @click="showMatch = false">关闭</button>
          <button class="btn primary" type="button" :disabled="busy" @click="runMatch">试算</button>
        </div>
        <div v-if="matchResult" class="match-result">
          <p class="match-total">重叠命中合计：<strong>{{ fmtScore(matchResult.total_score) }}</strong>
            <span class="muted">（口径 {{ matchResult.policy }}，原始命中 {{ matchResult.raw_hit_count }} 条）</span></p>
          <table class="data-table">
            <thead><tr><th>命中</th><th>位置</th><th>原文</th><th>权重</th><th>是否计分</th><th>角色</th></tr></thead>
            <tbody>
              <tr v-for="h in matchResult.hits" :key="h.hit_id">
                <td>{{ h.keyword }} → {{ h.category }}</td>
                <td class="mono">{{ h.paragraph_index + 1 }}段/{{ h.sentence_index + 1 }}句 [{{ h.start }},{{ h.end }})</td>
                <td>{{ h.matched_text }}</td>
                <td>{{ h.weight }}</td>
                <td>{{ h.selected ? `计 ${h.contribution}` : '留痕不计分' }}</td>
                <td>{{ roleLabel(h.hit_role) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- ================= 领取弹窗 ================= -->
    <div v-if="showClaim" class="modal-backdrop" data-testid="claim-modal" @click.self="showClaim = false">
      <form class="modal" @submit.prevent="doClaim">
        <h3>领取复核案件 {{ claimTask?.task_no }}</h3>
        <p class="muted">领取后办理须沿用绑定回执 {{ claimTask?.receipt_no }} 与词表 {{ claimTask?.release_code }} 的整套依据。</p>
        <label class="create-field"><span>复核人员</span><input v-model="claimReviewer" data-testid="claim-reviewer" required placeholder="分析员姓名" /></label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showClaim = false">取消</button>
          <button class="btn primary" data-testid="submit-claim" type="submit" :disabled="busy">确认领取</button>
        </div>
      </form>
    </div>

    <!-- ================= 回执详情（复核详情页） ================= -->
    <div v-if="detailReceipt" class="modal-backdrop detail-backdrop" data-testid="receipt-detail-modal" @click.self="closeDetail">
      <div class="modal detail-modal">
        <div class="detail-head">
          <h3>归因回执 {{ detailReceipt.receipt_no }}</h3>
          <button class="btn ghost" type="button" @click="closeDetail">关闭</button>
        </div>
        <div class="detail-meta">
          <span>案例：<b>{{ detailReceipt.case_id }}</b></span>
          <span>词表：<code>{{ detailReceipt.release_code }} {{ detailReceipt.release_version }}</code></span>
          <span>口径：{{ detailReceipt.overlap_policy_label }}</span>
          <span>合计：<b>{{ fmtScore(detailReceipt.total_score) }}</b> / 阈值 {{ detailReceipt.threshold ?? '—' }}</span>
          <span>分流：<span class="routing-pill" :class="detailReceipt.routing === 'manual_review' ? 'low' : 'auto'">
            {{ detailReceipt.routing === 'manual_review' ? '人工复核' : '自动分类' }}</span></span>
        </div>

        <h4>命中原文（高亮实际命中区间）</h4>
        <div class="original-text" data-testid="original-text">
          <template v-for="(seg, i) in highlightedSegments" :key="i">
            <mark v-if="seg.cls" :class="seg.cls" :title="seg.titles.join('\n')">{{ seg.text }}</mark>
            <span v-else>{{ seg.text }}</span>
          </template>
        </div>

        <h4>命中定位与计分（不同段落的独立命中分别可查）</h4>
        <div class="table-scroll"><table class="data-table">
          <thead><tr><th>编号</th><th>词条/类别</th><th>段落/句子</th><th>偏移</th><th>原文片段</th><th>权重</th><th>计分</th><th>角色</th></tr></thead>
          <tbody>
            <tr v-for="h in detailReceipt.hits" :key="h.hit_id" :data-testid="`hit-${h.hit_id}`">
              <td class="mono">{{ h.hit_id }}</td>
              <td>{{ h.keyword }}<div class="muted">{{ h.category }}</div></td>
              <td>{{ h.paragraph_index + 1 }} / {{ h.sentence_index + 1 }}</td>
              <td class="mono">[{{ h.start }},{{ h.end }})</td>
              <td><code>{{ h.matched_text }}</code><div class="muted">{{ h.excerpt }}</div></td>
              <td>{{ h.weight }}</td>
              <td :class="h.selected ? 'score-yes' : 'score-no'">{{ h.selected ? `+${fmtScore(h.contribution)}` : '0（留痕）' }}</td>
              <td>{{ roleLabel(h.hit_role) }}<div v-if="h.superseded_by" class="muted">被 {{ h.superseded_by }} 覆盖</div></td>
            </tr>
          </tbody>
        </table></div>

        <h4>预测端解释（按本次生效口径）</h4>
        <p class="explain-summary">{{ detailReceipt.explanation.summary }}</p>
        <ul class="explain-lines">
          <li v-for="line in detailReceipt.explanation.lines" :key="line.hit_id" :class="line.kind">
            {{ line.text }}
          </li>
        </ul>

        <div v-if="recomputeInfo" class="recompute-box" :class="recomputeInfo.consistent ? 'ok' : 'bad'" data-testid="recompute-info">
          复算：记录 {{ recomputeInfo.recorded_score }} / 复算 {{ recomputeInfo.recomputed_score }}；
          合计一致 {{ recomputeInfo.total_match ? '是' : '否' }}，校验和一致 {{ recomputeInfo.checksum_match ? '是' : '否' }}，
          原文位置证据 {{ recomputeInfo.span_evidence_ok ? '成立' : '不成立' }}
        </div>

        <!-- 复核办理区：仅当详情来自复核待办 -->
        <div v-if="detailTask" class="review-handle" data-testid="review-handle">
          <h4>复核详情办理（待办 {{ detailTask.task_no }} · {{ detailTask.status }}）</h4>
          <div class="handle-actions">
            <button class="btn" type="button" :disabled="busy" @click="doVerifyRouting">核对实际分流</button>
            <button v-if="detailTask.status === '已领取'" class="btn" type="button" :disabled="busy" @click="openRebase">
              申请把解释换成新词表
            </button>
          </div>
          <div v-if="routingInfo" class="recompute-box" :class="routingInfo.evidence_verified ? 'ok' : 'bad'">
            实际分流：<b>{{ routingInfo.actual_routing }}</b>（分数 {{ routingInfo.recomputed_score }} / 阈值 {{ routingInfo.threshold ?? '—' }}）；
            原取数证据{{ routingInfo.evidence_verified ? '已证实，可核对分流' : '未通过' }}；
            词表 {{ routingInfo.release_code }} 当前状态：{{ routingInfo.release_status_now ?? '记录缺失' }}
          </div>

          <form v-if="detailTask.status === '已领取'" class="submit-review" data-testid="submit-review-form" @submit.prevent="doSubmitReview">
            <div class="form-grid">
              <label class="create-field"><span>复核人员</span><input v-model="submitForm.reviewer" data-testid="submit-reviewer" required /></label>
              <label class="create-field"><span>最终类别</span><input v-model="submitForm.finalCategory" /></label>
            </div>
            <label class="create-field"><span>复核意见（回交必须说明采用哪套依据）</span>
              <textarea v-model="submitForm.verdict" rows="3" data-testid="submit-verdict" required
                placeholder="例如：核对原文命中与回执，确认采用 KW-V1 旧整套依据，复算 60 分……"></textarea>
            </label>
            <p class="muted">
              回交依据固定为任务绑定的回执 <code>{{ detailTask.receipt_no }}</code> 与词表
              <code>{{ detailTask.release_code }}</code>；分数与解释跨版本拼接将被拒绝。
            </p>
            <div class="page-actions">
              <button class="btn primary" data-testid="submit-review" type="submit" :disabled="busy">回交办结（校验同版依据）</button>
            </div>
          </form>
          <div v-if="detailTask.basis_verification" class="basis-done ok-box" data-testid="basis-done">
            已办结：采用 {{ detailTask.basis_verification.release_code }}（{{ detailTask.basis_verification.release_version }}）
            整套依据，回执 {{ detailTask.basis_verification.receipt_no }} 复算 {{ detailTask.basis_verification.recomputed_score }} 一致；
            {{ detailTask.verdict }}
          </div>

          <div v-if="showRebase" class="rebase-form">
            <h5>更换解释词表申请</h5>
            <label class="create-field"><span>目标新词表</span>
              <select v-model="rebaseForm.target">
                <option value="">请选择</option>
                <option v-for="rel in releases.filter(r => r.code !== detailTask?.release_code)" :key="rel.code" :value="rel.code">
                  {{ rel.code }}（{{ statusLabel(rel.status) }}）
                </option>
              </select>
            </label>
            <label class="create-field"><span>申请原因</span><input v-model="rebaseForm.reason" /></label>
            <div class="page-actions">
              <button class="btn" type="button" @click="showRebase = false">取消</button>
              <button class="btn danger-btn" data-testid="submit-rebase" type="button" :disabled="busy" @click="doRebase">提交申请</button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- ================= 词表快照弹窗 ================= -->
    <div v-if="showReleaseSnapshot && releaseSnapshot" class="modal-backdrop" data-testid="release-snapshot-modal" @click.self="showReleaseSnapshot = false">
      <div class="modal wide">
        <div class="detail-head">
          <h3>词表发布快照 {{ releaseSnapshot.code }}（{{ releaseSnapshot.version }}）</h3>
          <button class="btn ghost" type="button" @click="showReleaseSnapshot = false">关闭</button>
        </div>
        <p class="muted">状态：{{ statusLabel(releaseSnapshot.status) }}；口径：{{ releaseSnapshot.overlap_policy_label }}</p>
        <pre class="snapshot-pre">{{ JSON.stringify(releaseSnapshot, null, 2) }}</pre>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  attributionApi,
  type Hit,
  type MatchResult,
  type Receipt,
  type RecomputeResult,
  type ReconcileResult,
  type Release,
  type ReviewTask,
} from '@/api/attribution'

type TabKey = 'releases' | 'receipts' | 'tasks' | 'events'
const tabs: { key: TabKey; label: string }[] = [
  { key: 'releases', label: '词表发布' },
  { key: 'receipts', label: '归因回执' },
  { key: 'tasks', label: '复核待办' },
  { key: 'events', label: '审计轨迹' },
]
const activeTab = ref<TabKey>('releases')
const busy = ref(false)
const pageError = ref('')
const actionMessage = ref('')
const actionOk = ref(true)
const stats = ref<Record<string, number>>({})
const releases = ref<Release[]>([])
const receipts = ref<Receipt[]>([])
const tasks = ref<ReviewTask[]>([])
const events = ref<{ ts: string; kind: string; ref: string | null; payload: Record<string, unknown> }[]>([])

const taskFilters = [
  { value: '', label: '全部' },
  { value: '待领取', label: '待领取' },
  { value: '已领取', label: '已领取' },
  { value: '已办结', label: '已办结' },
]
const taskStatusFilter = ref('')

function notify(message: string, ok = true) {
  actionMessage.value = message
  actionOk.value = ok
}
function fail(error: unknown) {
  const message = error instanceof Error ? error.message : '操作失败'
  pageError.value = message
  notify(message, false)
}

async function loadStats() {
  stats.value = await attributionApi.stats()
}
async function loadReleases() {
  const res = await attributionApi.listReleases()
  releases.value = res.items
}
async function loadReceipts() {
  const res = await attributionApi.listReceipts()
  receipts.value = res.items
}
async function loadTasks(status = taskStatusFilter.value) {
  taskStatusFilter.value = status
  const res = await attributionApi.listTasks(status || undefined)
  tasks.value = res.items
}
async function loadEvents() {
  const res = await attributionApi.listEvents()
  events.value = res.items
}
async function reloadAll() {
  pageError.value = ''
  busy.value = true
  try {
    await Promise.all([loadStats(), loadReleases(), loadReceipts(), loadTasks(), loadEvents()])
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}
function switchTab(key: TabKey) {
  activeTab.value = key
  pageError.value = ''
  if (key === 'tasks') void loadTasks()
  if (key === 'events') void loadEvents()
}

onMounted(reloadAll)

// ---------- 展示辅助 ----------
function policyShort(policy: string | undefined): string {
  return ({ longest_span: '重叠取最长', sum_all: '重叠全计', priority: '优先级制胜' } as Record<string, string>)[policy || ''] || policy || '—'
}
function statusLabel(status: string): string {
  return ({ active: '生效中', superseded: '已被新版替代', withdrawn: '已撤回', draft: '草稿' } as Record<string, string>)[status] || status
}
function taskStatusClass(status: string): string {
  return ({ 待领取: 'pending', 已领取: 'claimed', 已办结: 'done', 待补全: 'incomplete', 已撤回: 'withdrawn' } as Record<string, string>)[status] || 'pending'
}
function roleLabel(role: string): string {
  return ({
    independent: '独立命中',
    overlap_selected: '重叠组计分（最长/优先）',
    overlap_counted: '重叠组计分（全计）',
    overlapped_evidence: '重叠留痕不计分',
  } as Record<string, string>)[role] || role
}
function fmtScore(value: number | string | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—'
  const num = Number(value)
  return Number.isInteger(num) ? String(num) : String(num)
}
function fmtTime(ts: string): string {
  if (!ts) return '—'
  return ts.replace('T', ' ').slice(0, 19)
}

// ---------- 发布 ----------
const showPublish = ref(false)
const publishForm = reactive({
  code: '', version: '', name: '', published_by: '负责人',
  overlap_policy: 'longest_span', low_threshold: '70', note: '',
  terms: [
    { keyword: '退货', category: '退货咨询', weight: '40', match_mode: 'contains', priority: '10' },
    { keyword: '退货退款', category: '退货退款', weight: '60', match_mode: 'contains', priority: '20' },
  ],
})
function openPublish() {
  showPublish.value = true
}
function addTermRow() {
  publishForm.terms.push({ keyword: '', category: '', weight: '10', match_mode: 'contains', priority: '0' })
}
async function submitPublish() {
  busy.value = true
  pageError.value = ''
  try {
    const body = {
      code: publishForm.code || undefined,
      version: publishForm.version || undefined,
      name: publishForm.name || undefined,
      published_by: publishForm.published_by,
      overlap_policy: publishForm.overlap_policy,
      low_threshold: publishForm.low_threshold === '' ? null : Number(publishForm.low_threshold),
      note: publishForm.note,
      terms: publishForm.terms
        .filter((t) => t.keyword.trim())
        .map((t) => ({
          keyword: t.keyword.trim(), category: t.category.trim() || '未分类',
          weight: Number(t.weight) || 0, match_mode: t.match_mode, priority: Number(t.priority) || 0,
        })),
    }
    const res = await attributionApi.publishRelease(body)
    if (!res.ok) throw new Error(res.message)
    showPublish.value = false
    notify(res.message)
    await Promise.all([loadReleases(), loadStats()])
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}
async function withdraw(rel: Release) {
  if (!window.confirm(`确认撤下词表 ${rel.code}？已出具回执与已领复核仍可按当时快照查询办理。`)) return
  busy.value = true
  try {
    const res = await attributionApi.withdrawRelease(rel.code, { operator: '负责人' })
    notify(res.message, res.ok)
    await Promise.all([loadReleases(), loadStats()])
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}
async function acknowledge(rel: Release) {
  busy.value = true
  try {
    const res = await attributionApi.acknowledgeRelease(rel.code, { model_version: 'model-kg-current', confirmed_by: '模型侧' })
    notify(res.message, res.ok)
    await loadReleases()
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}
function viewRelease(rel: Release) {
  detailReceipt.value = null
  detailTask.value = null
  releaseSnapshot.value = rel
  showReleaseSnapshot.value = true
}
const showReleaseSnapshot = ref(false)
const releaseSnapshot = ref<Release | null>(null)

// ---------- 试算 ----------
const showMatch = ref(false)
const matchRelease = ref<Release | null>(null)
const matchText = ref('')
const matchResult = ref<MatchResult | null>(null)
function openMatch(rel: Release) {
  matchRelease.value = rel
  matchText.value = '我想申请退货退款，请问多久到账？'
  matchResult.value = null
  showMatch.value = true
}
async function runMatch() {
  if (!matchRelease.value || !matchText.value.trim()) return
  busy.value = true
  try {
    matchResult.value = await attributionApi.matchRelease(matchRelease.value.code, matchText.value)
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}

// ---------- 打分 ----------
const scoreForm = reactive({ caseId: '', text: '', releaseCode: '' })
async function submitScore() {
  if (!scoreForm.text.trim()) {
    notify('请输入案例原文', false)
    return
  }
  busy.value = true
  try {
    const res = await attributionApi.score({
      case_id: scoreForm.caseId.trim() || `CASE-UI-${Date.now()}`,
      text: scoreForm.text,
      release_code: scoreForm.releaseCode || undefined,
    })
    notify(res.message, res.ok)
    await Promise.all([loadReceipts(), loadTasks(), loadStats()])
    openReceipt(res.receipt.receipt_no)
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}

// ---------- 对账 ----------
const reconcileNotice = ref('')
const reconcileResult = ref<ReconcileResult | null>(null)
async function reconcileByNotice() {
  if (!reconcileNotice.value.trim()) {
    notify('请输入打分通知编号', false)
    return
  }
  await runReconcile({ notice_no: reconcileNotice.value.trim() })
}
async function runReconcile(body: Record<string, unknown>) {
  busy.value = true
  pageError.value = ''
  try {
    reconcileResult.value = await attributionApi.reconcile(body)
    notify(reconcileResult.value.message, reconcileResult.value.decision === 'ADOPT_RECEIPT_BASIS')
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}

// ---------- 回执详情 ----------
const detailReceipt = ref<Receipt | null>(null)
const detailTask = ref<ReviewTask | null>(null)
const recomputeInfo = ref<RecomputeResult | null>(null)
const routingInfo = ref<Record<string, any> | null>(null)

const highlightedSegments = computed(() => {
  const receipt = detailReceipt.value
  if (!receipt) return []
  return buildHighlightSegments(receipt.text, receipt.hits)
})
function buildHighlightSegments(text: string, hits: Hit[]) {
  const boundaries = new Set<number>([0, text.length])
  hits.forEach((h) => { boundaries.add(h.start); boundaries.add(h.end) })
  const points = [...boundaries].sort((a, b) => a - b)
  const segments: { text: string; cls: string; titles: string[] }[] = []
  for (let i = 0; i < points.length - 1; i += 1) {
    const start = points[i]
    const end = points[i + 1]
    const covering = hits.filter((h) => h.start <= start && end <= h.end)
    if (!covering.length) {
      segments.push({ text: text.slice(start, end), cls: '', titles: [] })
    } else {
      const scored = covering.find((h) => h.selected)
      segments.push({
        text: text.slice(start, end),
        cls: scored ? 'hl-scored' : 'hl-overlap',
        titles: covering.map((h) => `${h.keyword} [${h.start},${h.end}) ${h.selected ? `计分+${h.contribution}` : '重叠留痕'}`),
      })
    }
  }
  return segments
}
function closeDetail() {
  detailReceipt.value = null
  detailTask.value = null
  recomputeInfo.value = null
  routingInfo.value = null
  showRebase.value = false
}
async function openReceipt(no: string) {
  busy.value = true
  try {
    detailTask.value = null
    recomputeInfo.value = null
    routingInfo.value = null
    detailReceipt.value = await attributionApi.getReceipt(no)
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}
async function recompute(no: string) {
  busy.value = true
  try {
    const info = await attributionApi.recomputeReceipt(no)
    if (detailReceipt.value?.receipt_no !== no) {
      await openReceipt(no)
    }
    recomputeInfo.value = info
    notify(info.consistent ? `回执 ${no} 复算一致（${info.recomputed_score} 分）` : '复算不一致', info.consistent)
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}
async function fetchExplanation(noticeNo: string) {
  busy.value = true
  try {
    const expl = await attributionApi.getExplanation(noticeNo)
    notify(`已补取通知 ${noticeNo} 的解释，依据回执 ${expl.receipt_no}（${expl.release.code}）`)
    await openReceipt(expl.receipt_no)
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}

// ---------- 复核领取/办理 ----------
const showClaim = ref(false)
const claimTask = ref<ReviewTask | null>(null)
const claimReviewer = ref('分析员小林')
function openClaim(task: ReviewTask) {
  claimTask.value = task
  claimReviewer.value = '分析员小林'
  showClaim.value = true
}
async function doClaim() {
  if (!claimTask.value || !claimReviewer.value.trim()) return
  busy.value = true
  try {
    const res = await attributionApi.claimTask(claimTask.value.task_no, claimReviewer.value.trim())
    if (!res.ok) throw new Error(res.message)
    showClaim.value = false
    notify(res.message)
    await loadTasks()
    await openTask(claimTask.value.task_no)
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}
async function openTask(no: string) {
  busy.value = true
  try {
    const task = await attributionApi.getTask(no)
    detailTask.value = task
    detailReceipt.value = task.receipt ?? null
    recomputeInfo.value = null
    routingInfo.value = null
    submitForm.reviewer = task.claimed_by || '分析员小林'
    submitForm.finalCategory = task.final_category || task.category || ''
    submitForm.verdict = task.verdict || ''
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}
async function doVerifyRouting() {
  if (!detailTask.value) return
  busy.value = true
  try {
    const res = await attributionApi.verifyRouting(detailTask.value.task_no)
    routingInfo.value = res.routing_check
    notify(res.message, Boolean(res.routing_check.evidence_verified))
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}
const showRebase = ref(false)
const rebaseForm = reactive({ target: '', reason: '解释端离线重试后，希望改用新词表解释' })
function openRebase() {
  rebaseForm.target = ''
  showRebase.value = true
}
async function doRebase() {
  if (!detailTask.value || !rebaseForm.target) {
    notify('请选择目标新词表', false)
    return
  }
  busy.value = true
  try {
    const res = await attributionApi.requestRebase(
      detailTask.value.task_no, rebaseForm.target, '解释工作台', rebaseForm.reason,
    )
    // 业务拒绝是 HTTP 200 + ok:false，同样展示并刷新详情
    notify(res.message, res.ok)
    showRebase.value = false
    await loadTasks()
    await openTask(detailTask.value.task_no)
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}
const submitForm = reactive({ reviewer: '分析员小林', verdict: '', finalCategory: '' })
async function doSubmitReview() {
  if (!detailTask.value) return
  if (!submitForm.reviewer.trim() || !submitForm.verdict.trim()) {
    notify('请填写复核人员与复核意见', false)
    return
  }
  busy.value = true
  try {
    const res = await attributionApi.submitTask(detailTask.value.task_no, {
      reviewer: submitForm.reviewer.trim(),
      verdict: submitForm.verdict.trim(),
      final_category: submitForm.finalCategory.trim(),
      basis: { release_code: detailTask.value.release_code, receipt_no: detailTask.value.receipt_no },
    })
    if (!res.ok) {
      notify(res.message, false)
      await openTask(detailTask.value.task_no)
      return
    }
    notify(res.message)
    await Promise.all([loadTasks(), loadStats()])
    await openTask(detailTask.value.task_no)
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.attr-page { max-width: 1400px; }
.tab-bar { display: flex; gap: 4px; border-bottom: 1px solid var(--border, #cfdbd5); margin: 6px 0 14px; flex-wrap: wrap; }
.tab { border: none; background: transparent; padding: 10px 16px; font-size: 14px; cursor: pointer; color: #50665e; border-bottom: 3px solid transparent; display: inline-flex; align-items: center; gap: 6px; }
.tab.active { color: #163e32; font-weight: 700; border-bottom-color: #175849; }
.tab-badge { background: #b42318; color: #fff; border-radius: 999px; font-size: 11px; padding: 1px 7px; }
.error-banner { background: #fef3f2; border: 1px solid #fecdca; color: #b42318; padding: 10px 12px; border-radius: 8px; font-size: 13px; }
.notice-banner { display: flex; justify-content: space-between; gap: 12px; align-items: center; background: #ecfdf3; border: 1px solid #abefc6; color: #067647; padding: 10px 12px; border-radius: 8px; font-size: 13px; }
.notice-banner.bad { background: #fef3f2; border-color: #fecdca; color: #b42318; }
.mono { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 12px; white-space: nowrap; }
.nowrap { white-space: nowrap; }
.muted { color: var(--muted, #50665e); font-size: 12px; }
.warn { color: #b54708; }
.ok { color: #067647; }
.danger { color: #b42318; }
.primary-link { font-weight: 700; }
.policy-chip { background: #e6ede7; color: #344e40; border-radius: 999px; padding: 2px 10px; font-size: 12px; white-space: nowrap; }
.status-pill { border-radius: 999px; padding: 2px 10px; font-size: 12px; white-space: nowrap; }
.st-active, .st-done { background: #ecfdf3; color: #067647; }
.st-superseded, .st-claimed, .st-pending { background: #fffaeb; color: #b54708; }
.st-withdrawn, .st-incomplete { background: #f2f4f7; color: #475467; }
.st-draft { background: #eff8ff; color: #175cd3; }
.routing-pill { border-radius: 999px; padding: 2px 10px; font-size: 12px; }
.routing-pill.low { background: #fef3f2; color: #b42318; }
.routing-pill.auto { background: #ecfdf3; color: #067647; }
.score-yes { color: #067647; font-weight: 700; }
.score-no { color: #98a2b3; }
.event-payload { max-width: 420px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; color: #50665e; }
.score-form { display: flex; gap: 12px; align-items: flex-end; background: #fff; border: 1px solid var(--border, #cfdbd5); border-radius: 10px; padding: 14px; margin-bottom: 12px; flex-wrap: wrap; }
.score-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted, #50665e); }
.score-field.grow { flex: 1; min-width: 280px; }
.score-field input, .score-field textarea, .score-field select,
.create-field input, .create-field textarea, .create-field select,
.terms-editor input, .terms-editor select, .reconcile-input, .match-text {
  font: inherit; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; background: #fff; color: #192e27;
}
.score-field textarea { resize: vertical; }
.reconcile-box { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; background: #fff; border: 1px dashed #9eafa4; border-radius: 10px; padding: 12px; margin-bottom: 12px; font-size: 13px; }
.reconcile-input { min-width: 240px; flex: 1; max-width: 360px; }
.reconcile-result { border-radius: 10px; padding: 12px 14px; margin-bottom: 12px; font-size: 13px; border: 1px solid; }
.reconcile-result.ok { background: #ecfdf3; border-color: #abefc6; color: #067647; }
.reconcile-result.warn { background: #fffaeb; border-color: #fede88; color: #b54708; }
.missing-list { margin: 6px 0 0; padding-left: 18px; }
.task-filters { background: transparent; border: none; padding: 0; margin: 0 0 12px; }
.modal.wide, .detail-modal { width: min(980px, 100%); }
.detail-backdrop { z-index: 30; }
.detail-modal { width: min(1080px, 100%); padding: 22px; }
.detail-head { display: flex; justify-content: space-between; align-items: center; }
.detail-meta { display: flex; flex-wrap: wrap; gap: 8px 18px; font-size: 13px; color: #344e40; background: #f2f5f0; border-radius: 8px; padding: 10px 12px; margin: 8px 0 14px; }
.detail-modal h4 { margin: 16px 0 8px; font-size: 14px; }
.original-text { background: #fff; border: 1px solid var(--border, #cfdbd5); border-radius: 8px; padding: 12px; font-size: 14px; line-height: 2; max-height: 220px; overflow: auto; }
.original-text mark { border-radius: 3px; padding: 0 1px; }
.hl-scored { background: #d1fadf; color: #05603a; box-shadow: 0 0 0 1px #6ce9a6; }
.hl-overlap { background: #fef0c7; color: #b54708; box-shadow: 0 0 0 1px #fec84b; }
.explain-summary { background: #e6ede7; border-radius: 8px; padding: 10px 12px; font-size: 13px; line-height: 1.7; }
.explain-lines { margin: 8px 0; padding-left: 20px; font-size: 13px; line-height: 1.8; }
.explain-lines li.overlap_evidence { color: #b54708; }
.recompute-box { border-radius: 8px; padding: 10px 12px; font-size: 13px; margin: 10px 0; border: 1px solid; }
.recompute-box.ok { background: #ecfdf3; border-color: #abefc6; color: #067647; }
.recompute-box.bad { background: #fef3f2; border-color: #fecdca; color: #b42318; }
.review-handle { margin-top: 18px; border-top: 2px solid #cfdbd5; padding-top: 12px; }
.handle-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
.form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 0 12px; }
.submit-review { margin-top: 10px; border: 1px solid var(--border, #cfdbd5); border-radius: 10px; padding: 12px; background: #fafcf9; }
.basis-done { border-radius: 8px; padding: 10px 12px; font-size: 13px; line-height: 1.7; margin-top: 10px; background: #ecfdf3; border: 1px solid #abefc6; color: #067647; }
.rebase-form { margin-top: 12px; border: 1px dashed #f0a988; border-radius: 10px; padding: 12px; background: #fffaeb; }
.danger-btn { background: #b42318; border-color: #b42318; color: #fff; }
.form-grid .create-field textarea { width: 100%; }
.terms-editor { margin: 8px 0 12px; }
.terms-head { display: flex; justify-content: space-between; align-items: center; font-size: 13px; color: #344e40; margin-bottom: 6px; }
.term-table input, .term-table select { width: 100%; min-width: 90px; padding: 6px 8px; font-size: 12px; }
.match-text { width: 100%; resize: vertical; margin: 8px 0; }
.match-result { margin-top: 12px; }
.match-total { font-size: 14px; }
.snapshot-pre { white-space: pre-wrap; font-size: 12px; background: #1e293b; color: #e2e8f0; border-radius: 8px; padding: 12px; max-height: 50vh; overflow: auto; }
@media (max-width: 720px) {
  .form-grid { grid-template-columns: 1fr; }
  .detail-modal { padding: 14px; }
}
</style>
