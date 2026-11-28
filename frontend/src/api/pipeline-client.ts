/** 跨模块流水线 API 客户端：批次追溯、工序推进、门禁检查与签收依据回查。 */
import { fetchJson, request } from './client'

const API = '/api/pipeline'

export interface TraceNode {
  module: string
  entry_id: number
  data: Record<string, string | number>
}

export interface TraceChain {
  batch_no: string
  chain: TraceNode[]
  weight_chain: Record<string, any>[]
  chain_length: number
  complete: boolean
  frozen_count: number
}

/** 一份用到的签收依据：推进/回执里逐条说明看过哪份报告、归属哪批。 */
export interface GateEvidence {
  report_id: number
  报告编号: string
  检测机构: string
  签发日期: string
  batch_no: string
  status: string
  归属状态: string
}

export interface AttributionResult {
  report_id: number
  报告编号: string
  检测机构: string
  签发日期: string
  status: string
  已签收: boolean
  批次号: string
  归属状态: '已关联' | '待关联'
  归属明确: boolean
  原因: string
  证据: Record<string, any>[]
  建议归属: string | null
  建议来源: string
  归属变更历史: Record<string, any>[]
  门禁资格批次: string | null
}

export interface GateDetail {
  batch_no: string
  passed: boolean
  message: string
  testing_checks: {
    total: number
    confirmed: number
    eligible: number
    pending_attribution: number
    excluded: number
  }
  certification_checks: { total: number; confirmed: number }
  evidence: GateEvidence[]
  evidence_summary: string
  pending_attribution: AttributionResult[]
  excluded_reports: AttributionResult[]
  receipt_id?: string
}

export interface AdvanceResult {
  ok: boolean
  message: string
  entry: Record<string, any>
  gate_receipt_id?: string
  evidence?: GateEvidence[]
}

export interface AdvanceRequestRecord {
  request_id: string
  status: 'pending' | 'succeeded' | 'failed'
  payload: Record<string, any>
  message: string
  entry_id: number | null
  entry_module: string | null
  receipt_id: string | null
  evidence: GateEvidence[]
  error: string | null
  started_at: string
  finished_at: string | null
}

export interface WeightConservation {
  batch_no: string
  picking_weight: number
  final_weight: number
  total_loss_pct: number
  conservation_ok: boolean
}

export async function fetchTraceChain(batchNo: string): Promise<TraceChain> {
  return fetchJson<TraceChain>(`${API}/${batchNo}/trace`)
}

export async function advanceBatch(
  batchNo: string,
  currentModule: string,
  currentEntryId: number,
  requestId?: string,
  gateReceiptId?: string,
): Promise<AdvanceResult> {
  const params = new URLSearchParams({
    current_module: currentModule,
    current_entry_id: String(currentEntryId),
  })
  if (requestId) params.set('request_id', requestId)
  if (gateReceiptId) params.set('gate_receipt_id', gateReceiptId)
  return fetchJson(`${API}/${batchNo}/advance?${params.toString()}`)
}

export async function checkGate(
  batchNo: string,
  options: { currentModule?: string; currentEntryId?: number; requestId?: string } = {},
): Promise<{ ok: boolean; detail: GateDetail }> {
  const params = new URLSearchParams()
  if (options.currentModule) params.set('current_module', options.currentModule)
  if (options.currentEntryId !== undefined) params.set('current_entry_id', String(options.currentEntryId))
  if (options.requestId) params.set('request_id', options.requestId)
  const query = params.toString()
  return fetchJson(`${API}/${batchNo}/gate${query ? `?${query}` : ''}`)
}

export async function fetchAdvanceRequest(
  requestId: string,
): Promise<{
  ok: boolean
  request: AdvanceRequestRecord
  entry: Record<string, any> | null
  evidence_review: Record<string, any>[]
}> {
  return fetchJson(`${API}/requests/${requestId}`)
}

export async function fetchBatchRequests(
  batchNo: string,
  status?: string,
): Promise<{ ok: boolean; items: AdvanceRequestRecord[] }> {
  const query = status ? `?status=${status}` : ''
  return fetchJson(`${API}/${batchNo}/requests${query}`)
}

export async function fetchAttributionLedger(
  batchNo?: string,
): Promise<{ ok: boolean; items: AttributionResult[]; linked: number; pending: number }> {
  const query = batchNo ? `?batch_no=${encodeURIComponent(batchNo)}` : ''
  return fetchJson(`/api/testing/attribution${query}`)
}

export async function reassignReportAttribution(
  reportId: number,
  batchNo: string,
  operator = '品控',
  reason = '更正报告归属',
): Promise<{ ok: boolean; message: string; entry: Record<string, any>; attribution: AttributionResult }> {
  const params = new URLSearchParams({ batch_no: batchNo, operator, reason })
  const response = await request(
    `/api/testing/${reportId}/attribution?${params.toString()}`,
    { method: 'POST' },
  )
  return response.json()
}

export async function checkWeightConservation(batchNo: string): Promise<{
  ok: boolean; detail: WeightConservation
}> {
  return fetchJson(`${API}/${batchNo}/weight-conservation`)
}

export async function recalcMoisture(
  batchNo: string,
  processModule: string
): Promise<{ ok: boolean; detail: Record<string, any> }> {
  return fetchJson(`${API}/${batchNo}/moisture-recalc?process_module=${processModule}`)
}

export async function freezeDownstream(
  batchNo: string,
  defectEntryId: number,
  reason: string
): Promise<{ ok: boolean; frozen_count: number; frozen_keys: string[] }> {
  const params = new URLSearchParams({
    defect_entry_id: String(defectEntryId),
    reason,
  })
  return fetchJson(`${API}/${batchNo}/freeze-downstream?${params.toString()}`)
}

export async function linkSample(
  sampleEntryId: number,
  processModule: string,
  processEntryId: number
): Promise<{ ok: boolean; message: string }> {
  const params = new URLSearchParams({
    process_module: processModule,
    process_entry_id: String(processEntryId),
  })
  const response = await request(
    `${API}/sample/${sampleEntryId}/link?${params.toString()}`,
    { method: 'POST' }
  )
  if (!response.ok) {
    throw new Error('SAMPLE_LINK_FAILED')
  }
  return response.json()
}

export async function updateAuditReview(
  auditEntryId: number,
  reviewConclusion: string
): Promise<{ ok: boolean; message: string }> {
  const response = await request(
    `${API}/audit/${auditEntryId}/review?review_conclusion=${encodeURIComponent(reviewConclusion)}`,
    { method: 'POST' }
  )
  if (!response.ok) {
    throw new Error('AUDIT_REVIEW_FAILED')
  }
  return response.json()
}
