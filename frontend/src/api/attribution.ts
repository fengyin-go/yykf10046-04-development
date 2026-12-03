/** 词表归因子系统接口封装：词表发布、归因回执、复核待办与版本对账。 */
import { request } from './client'

export type Hit = {
  hit_id: string
  term_id: string
  keyword: string
  category: string
  weight: number
  match_mode: string
  priority: number
  start: number
  end: number
  length: number
  matched_text: string
  paragraph_index: number
  sentence_index: number
  excerpt: string
  overlap_group: string | null
  selected: boolean
  hit_role: string
  contribution: number
  superseded_by: string | null
}

export type OverlapGroup = {
  group_id: string
  hit_ids: string[]
  keywords: string[]
  span: [number, number]
  overlap: boolean
  policy?: string
  winner_hit_id?: string
  resolution?: string
}

export type ReleaseTerm = {
  term_id?: string
  keyword: string
  category: string
  weight: number | string
  match_mode?: string
  priority?: number | string
  order?: number
}

export type Release = {
  code: string
  seq: number
  name: string
  version: string
  round?: number
  status: 'active' | 'superseded' | 'withdrawn' | 'draft' | string
  overlap_policy: string
  overlap_policy_label: string
  low_threshold: number | null
  published_by: string
  published_at: string
  note?: string
  model_ack: Record<string, unknown> | null
  terms: ReleaseTerm[]
  withdrawn_at?: string
  withdrawn_by?: string
  withdraw_reason?: string
}

export type ExplanationLine = {
  kind: 'scored_hit' | 'overlap_evidence' | string
  hit_id: string
  text: string
  hit_id_ref?: string
  superseded_by?: string
}

export type Receipt = {
  receipt_no: string
  status: string
  created_at: string
  case_id: string
  text: string
  text_sha256: string
  notice_no: string
  release: Release
  release_code: string
  release_version: string
  release_status_at_scoring?: string
  overlap_policy: string
  overlap_policy_label: string
  hits: Hit[]
  groups: OverlapGroup[]
  raw_hit_count: number
  independent_hit_count: number
  overlap_group_count: number
  selected_hit_ids: string[]
  overlapped_hit_ids: string[]
  total_score: number
  score: number
  category_scores: Record<string, number>
  primary_category: string | null
  routing: 'manual_review' | 'auto_classify' | string
  routing_reason: string
  threshold: number | null
  checksum: string
  explanation: {
    policy: string
    policy_label: string
    summary: string
    lines: ExplanationLine[]
    category_scores: Record<string, number>
    primary_category: string | null
    routing: string
    threshold: number | null
  }
}

export type ScoreNotice = {
  notice_no: string
  kind: string
  status: string
  created_at: string
  case_id: string
  receipt_no: string
  release_code: string
  release_version: string
  score: number
  category: string | null
  routing: string
  explanation_status: string
  explanation_fetched_at: string | null
}

export type ReviewTask = {
  task_no: string
  status: string
  created_at: string
  case_id: string
  notice_no: string
  receipt_no: string
  release_code: string
  release_version: string
  score: number
  threshold: number | null
  category: string | null
  routing: string
  reason: string
  reviewer: string | null
  claimed_by: string | null
  claimed_at: string | null
  submitted_at: string | null
  verdict: string | null
  final_category: string | null
  desk?: string
  basis?: { release_code: string; receipt_no: string; declared_by: string; declared_at: string } | null
  basis_verification?: BasisVerification | null
  history?: { ts: string; action: string; detail: string }[]
  receipt?: Receipt | null
  notice?: ScoreNotice | null
}

export type BasisVerification = {
  adopted: string
  release_code: string
  release_version?: string
  receipt_no: string
  score_notice_no?: string
  recorded_score: number
  recomputed_score: number
  score_match: boolean
  checksum_match: boolean
  span_evidence_ok: boolean
  routing_verified: boolean
  actual_routing: string
  verified_at: string
}

export type MatchResult = {
  ok: boolean
  release_code: string
  release_version?: string
  release_status?: string
  policy: string
  policy_label?: string
  hits: Hit[]
  groups?: OverlapGroup[]
  raw_hit_count: number
  independent_hit_count: number
  overlap_group_count: number
  selected_hit_ids: string[]
  overlapped_hit_ids?: string[]
  total_score: number
  category_scores?: Record<string, number>
  primary_category?: string | null
  routing?: string
  routing_reason?: string
  threshold?: number | null
}

export type RecomputeResult = {
  ok?: boolean
  receipt_no: string
  case_id?: string
  release_code: string
  release_version?: string
  recorded_score: number | null
  recomputed_score: number
  total_match: boolean
  selected_match?: boolean
  checksum_match: boolean
  span_evidence_ok: boolean
  consistent: boolean
}

export type ExplanationResult = {
  ok: boolean
  notice_no?: string
  receipt_no: string
  case_id?: string
  release: Pick<Release, 'code' | 'version' | 'overlap_policy' | 'overlap_policy_label' | 'terms' | 'low_threshold'> & { status_now?: string | null }
  explanation: Receipt['explanation']
  hits: Hit[]
  total_score: number
  routing: string
}

export type ReconcileResult = {
  ok: boolean
  verdict: string
  decision: string
  message: string
  receipt_no?: string
  notice_no?: string
  case_id?: string
  adopted_release?: { code: string; version?: string; status_now?: string | null; overlap_policy?: string }
  submitted_release?: string
  version_match?: boolean
  submitted_score?: number | null
  recorded_score?: number
  recomputed_score?: number
  score_match?: boolean
  recompute_consistent?: boolean
  missing_evidence?: { code: string; label: string }[]
}

export type ActionEnvelope<T = unknown> = {
  ok: boolean
  code?: string
  message: string
  [key: string]: unknown
  release?: Release
  task?: ReviewTask
  request?: Record<string, unknown>
}

async function jsonOrThrow<T>(response: Response): Promise<T> {
  const data = (await response.json()) as T & { detail?: string; message?: string }
  if (!response.ok) {
    const message = (data as { message?: string; detail?: string }).message
      ?? (data as { detail?: string }).detail
      ?? `接口返回 ${response.status}`
    throw new Error(message)
  }
  return data
}

async function getJson<T>(path: string): Promise<T> {
  return jsonOrThrow<T>(await request(path))
}

async function postJson<T>(path: string, body: Record<string, unknown>): Promise<T> {
  return jsonOrThrow<T>(await request(path, { method: 'POST', body: JSON.stringify(body) }))
}

export const attributionApi = {
  stats: () => getJson<Record<string, number>>('/api/attribution/stats'),

  listReleases: () => getJson<{ items: Release[]; total: number }>('/api/keyword-releases'),
  publishRelease: (body: Record<string, unknown>) =>
    postJson<ActionEnvelope<{ release: Release }>>('/api/keyword-releases', body),
  withdrawRelease: (code: string, body: Record<string, unknown> = {}) =>
    postJson<ActionEnvelope<{ release: Release }>>(`/api/keyword-releases/${encodeURIComponent(code)}/withdraw`, body),
  acknowledgeRelease: (code: string, body: Record<string, unknown> = {}) =>
    postJson<ActionEnvelope<{ release: Release }>>(`/api/keyword-releases/${encodeURIComponent(code)}/acknowledge`, body),
  matchRelease: (code: string, text: string) =>
    postJson<MatchResult>(
      `/api/keyword-releases/${encodeURIComponent(code)}/match`, { text },
    ),

  listReceipts: () => getJson<{ items: Receipt[]; total: number }>('/api/keyword-receipts'),
  getReceipt: (no: string) => getJson<Receipt>(`/api/keyword-receipts/${encodeURIComponent(no)}`),
  recomputeReceipt: (no: string) =>
    postJson<RecomputeResult>(
      `/api/keyword-receipts/${encodeURIComponent(no)}/recompute`, {},
    ),
  getExplanation: (noticeNo: string) =>
    getJson<ExplanationResult>(
      `/api/score-notices/${encodeURIComponent(noticeNo)}/explanation`,
    ),

  score: (body: { case_id?: string; text: string; release_code?: string }) =>
    postJson<{ ok: boolean; message: string; receipt: Receipt; notice: ScoreNotice; review_task: ReviewTask | null }>(
      '/api/attribution/score', body,
    ),
  reconcile: (body: Record<string, unknown>) =>
    postJson<ReconcileResult>('/api/attribution/reconcile', body),

  listTasks: (status?: string) =>
    getJson<{ items: ReviewTask[]; total: number }>(
      `/api/review-tasks${status ? `?status=${encodeURIComponent(status)}` : ''}`,
    ),
  getTask: (no: string) => getJson<ReviewTask>(`/api/review-tasks/${encodeURIComponent(no)}`),
  claimTask: (no: string, reviewer: string) =>
    postJson<ActionEnvelope<{ task: ReviewTask }>>(`/api/review-tasks/${encodeURIComponent(no)}/claim`, { reviewer }),
  verifyRouting: (no: string) =>
    postJson<{ routing_check: Record<string, unknown>; message: string }>(
      `/api/review-tasks/${encodeURIComponent(no)}/verify-routing`, {},
    ),
  requestRebase: (no: string, targetReleaseCode: string, applicant: string, reason: string) =>
    postJson<ActionEnvelope<{ request: Record<string, unknown>; task: ReviewTask }>>(
      `/api/review-tasks/${encodeURIComponent(no)}/rebase-request`,
      { target_release_code: targetReleaseCode, applicant, reason },
    ),
  submitTask: (no: string, body: {
    reviewer: string; verdict: string; final_category?: string;
    basis: { release_code: string; receipt_no: string };
  }) => postJson<ActionEnvelope<{ task: ReviewTask; basis_verification?: BasisVerification }>>(
    `/api/review-tasks/${encodeURIComponent(no)}/submit`, body,
  ),
  listRequests: () => getJson<{ items: Record<string, unknown>[]; total: number }>('/api/review-rebase-requests'),
  listEvents: () => getJson<{ items: { ts: string; kind: string; ref: string | null; payload: Record<string, unknown> }[] }>(
    '/api/attribution/events',
  ),
}
