<template>
  <div class="pipeline-dashboard">
    <header class="view-header">
      <h2>工序推进看板</h2>
      <p>管理批次血缘链，推进制茶工序；每次推进都会写明用了哪份签收依据</p>
    </header>

    <div class="dashboard-grid">
      <!-- 左侧：批次操作面板 -->
      <div class="panel batch-operations">
        <h3>批次操作</h3>
        <div class="form-group">
          <label>批次号</label>
          <input v-model="batchNo" placeholder="输入批次号，如 BATCH-000001" />
        </div>
        <div class="form-group">
          <label>当前工序</label>
          <select v-model="currentModule">
            <option value="picking">鲜叶采摘</option>
            <option value="withering">萎凋</option>
            <option value="fixing">杀青</option>
            <option value="rolling">揉捻</option>
            <option value="fermentation">发酵</option>
            <option value="drying">干燥</option>
            <option value="grading">精制分级</option>
            <option value="blending">拼配</option>
            <option value="packing">包装</option>
            <option value="trace_code">溯源码段</option>
          </select>
        </div>
        <div class="form-group">
          <label>当前记录ID</label>
          <input v-model.number="currentEntryId" type="number" placeholder="输入记录ID" />
        </div>
        <div class="button-group">
          <button class="btn primary" data-testid="advance" @click="doAdvance" :disabled="advancing">
            {{ advancing ? '推进中…' : '推进工序' }}
          </button>
          <button class="btn" data-testid="check-gate" @click="doCheckGate">门禁检查</button>
          <button class="btn" data-testid="show-trace" @click="doTrace">查看追溯链</button>
          <button class="btn" data-testid="replay-request" @click="doReplayRequest" :disabled="!requestIdToReplay">
            回查在途请求
          </button>
        </div>
        <div class="form-group">
          <label>推进请求号（可留空自动生成；重提时填原请求号）</label>
          <input v-model="requestId" data-testid="request-id" placeholder="如 REQ-LOST-A" />
        </div>
        <div class="form-group">
          <label>签收依据回执（门禁检查后自动带入；恢复在途请求时保留原回执）</label>
          <input v-model="gateReceiptId" data-testid="gate-receipt-id" placeholder="如 GATE-000001" />
        </div>
        <div v-if="advanceMsg" class="result-msg" :class="advanceOk ? 'success' : 'error'"
          data-testid="advance-result">
          {{ advanceMsg }}
        </div>
      </div>

      <!-- 右侧：门禁状态 -->
      <div class="panel gate-status">
        <h3>门禁状态</h3>
        <div v-if="gateDetail" class="gate-cards">
          <div class="gate-card">
            <div class="gate-label">检测报告</div>
            <div class="gate-value">
              本批可用 {{ gateDetail.testing_checks.eligible }} / 已签收 {{ gateDetail.testing_checks.confirmed }}
              / 全部 {{ gateDetail.testing_checks.total }}
            </div>
            <div class="gate-icon" :class="gateDetail.testing_checks.eligible > 0 ? 'pass' : 'fail'">
              {{ gateDetail.testing_checks.eligible > 0 ? '✓' : '✗' }}
            </div>
          </div>
          <div class="gate-card">
            <div class="gate-label">认证资质</div>
            <div class="gate-value">
              已确认 {{ gateDetail.certification_checks.confirmed }} / {{ gateDetail.certification_checks.total }}
            </div>
            <div class="gate-icon" :class="gateDetail.certification_checks.confirmed > 0 ? 'pass' : 'fail'">
              {{ gateDetail.certification_checks.confirmed > 0 ? '✓' : '✗' }}
            </div>
          </div>
          <div class="gate-summary">
            门禁结论：<strong :class="gateDetail.passed ? 'pass' : 'fail'">
              {{ gateDetail.passed ? '通过' : '不通过' }}
            </strong>
            <div v-if="gateDetail.message" class="gate-reason">{{ gateDetail.message }}</div>
            <div v-if="gateDetail.receipt_id" class="gate-receipt" data-testid="gate-receipt">
              回执：{{ gateDetail.receipt_id }}
            </div>
          </div>

          <div class="evidence-block" data-testid="gate-evidence">
            <h4>本次签收依据</h4>
            <p v-if="!gateDetail.evidence.length" class="muted">
              没有明确归属本批的已签收报告，不能借其他批次的报告。
            </p>
            <table v-else class="evidence-table">
              <thead>
                <tr><th>报告编号</th><th>检测机构</th><th>签发日期</th><th>归属批次</th><th>状态</th></tr>
              </thead>
              <tbody>
                <tr v-for="item in gateDetail.evidence" :key="item.report_id"
                  :data-testid="`evidence-${item.报告编号}`">
                  <td>{{ item.报告编号 }}</td>
                  <td>{{ item.检测机构 }}</td>
                  <td>{{ item.签发日期 }}</td>
                  <td>{{ item.batch_no }}</td>
                  <td>{{ item.status }}</td>
                </tr>
              </tbody>
            </table>
          </div>

          <div v-if="gateDetail.pending_attribution.length" class="pending-block"
            data-testid="pending-attribution">
            <h4>待关联历史报告（{{ gateDetail.pending_attribution.length }}）</h4>
            <div v-for="item in gateDetail.pending_attribution" :key="item.report_id" class="pending-item">
              <div>
                <strong>{{ item.报告编号 }}</strong>
                <span class="muted"> · {{ item.检测机构 }} · 已签收（签收事实保留）</span>
              </div>
              <div class="muted">{{ item.原因 }}</div>
              <div class="pending-actions">
                <input v-model="reassignBatch[item.report_id]" placeholder="更正归属批次号" />
                <button class="btn" @click="doReassign(item)">更正归属</button>
              </div>
            </div>
          </div>

          <div v-if="gateDetail.excluded_reports.length" class="excluded-block">
            <h4>不提供本批资格的已签收报告</h4>
            <div v-for="item in gateDetail.excluded_reports" :key="item.report_id" class="muted">
              {{ item.报告编号 }} · 归属 {{ item.批次号 || '待关联' }}
            </div>
          </div>
        </div>
        <div v-else class="gate-empty">
          请先执行门禁检查
        </div>
      </div>

      <!-- 下方：重量守恒 -->
      <div class="panel weight-panel" v-if="weightData">
        <h3>重量守恒</h3>
        <div class="weight-stats">
          <div class="stat">
            <span class="stat-label">鲜叶重量</span>
            <span class="stat-value">{{ weightData.picking_weight }} kg</span>
          </div>
          <div class="stat">
            <span class="stat-label">最终产出</span>
            <span class="stat-value">{{ weightData.final_weight }} kg</span>
          </div>
          <div class="stat">
            <span class="stat-label">总损耗率</span>
            <span class="stat-value">{{ weightData.total_loss_pct }}%</span>
          </div>
          <div class="stat">
            <span class="stat-label">守恒状态</span>
            <span class="stat-value" :class="weightData.conservation_ok ? 'pass' : 'fail'">
              {{ weightData.conservation_ok ? '正常' : '异常' }}
            </span>
          </div>
        </div>
      </div>

      <!-- 推进请求回查 -->
      <div class="panel request-panel" v-if="requestRecord" data-testid="request-record">
        <h3>推进请求回查：{{ requestRecord.request_id }}</h3>
        <dl class="request-detail">
          <dt>请求状态</dt>
          <dd :class="requestRecord.status === 'succeeded' ? 'pass' : 'fail'">
            {{ requestStatusText(requestRecord.status) }}
          </dd>
          <dt>结论</dt>
          <dd>{{ requestRecord.message }}</dd>
          <dt>签收依据</dt>
          <dd>
            <span v-if="!requestRecord.evidence.length" class="muted">无</span>
            <span v-for="item in requestRecord.evidence_review || requestRecord.evidence" :key="item.report_id"
              class="evidence-chip" :class="{ stale: item.改批 }">
              {{ item.报告编号 }} → 归属 {{ item.batch_no }}
              <template v-if="item.改批">（现已改批为 {{ item.当前归属 || '待关联' }}）</template>
            </span>
          </dd>
          <dt>草稿</dt>
          <dd>
            <template v-if="requestEntry">
              {{ requestRecord.entry_module }}#{{ requestRecord.entry_id }} · {{ requestEntry['登记编号'] }} ·
              当时出处：{{ evidenceText(requestEntry['签收依据']) }}
            </template>
            <span v-else class="muted">尚未生成草稿</span>
          </dd>
        </dl>
      </div>

      <!-- 追溯链展示 -->
      <div class="panel trace-panel" v-if="traceData">
        <h3>批次 {{ traceData.batch_no }} 追溯链 ({{ traceData.chain_length }} 步)</h3>
        <div class="trace-chain">
          <div v-for="(node, idx) in traceData.chain" :key="idx" class="trace-node"
            :data-testid="`trace-node-${node.module}`">
            <div class="node-header">
              <span class="node-index">{{ idx + 1 }}</span>
              <span class="node-module">{{ getModuleName(node.module) }}</span>
              <span class="node-status" :class="node.data?.status">
                {{ node.data?.status || '-' }}
              </span>
            </div>
            <div class="node-detail" v-if="node.data">
              ID: {{ node.entry_id }} |
              编号: {{ node.data['登记编号'] }} |
              <span v-if="node.data['鲜叶重量']">重量: {{ node.data['鲜叶重量'] }}kg</span>
              <span v-if="node.data['产出重量']">产出: {{ node.data['产出重量'] }}kg</span>
              <span v-if="node.data['损耗率']">损耗: {{ node.data['损耗率'] }}%</span>
              <span v-if="node.data['签收依据']" class="node-evidence"
                data-testid="node-evidence">
                签收依据: {{ evidenceText(node.data['签收依据']) }}
              </span>
            </div>
          </div>
          <div v-if="traceData.frozen_count > 0" class="frozen-banner">
            该批次有 {{ traceData.frozen_count }} 条记录被冻结
          </div>
        </div>
      </div>
    </div>

    <!-- 工序流程图 -->
    <div class="process-flow">
      <h3>制茶工序流程</h3>
      <div class="flow-steps">
        <div v-for="(step, idx) in flowSteps" :key="idx" class="flow-step"
          :class="{ active: step.key === currentModule }">
          <div class="step-num">{{ idx + 1 }}</div>
          <div class="step-name">{{ step.name }}</div>
          <div class="step-arrow" v-if="idx < flowSteps.length - 1">→</div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import {
  advanceBatch,
  checkGate,
  checkWeightConservation,
  fetchAdvanceRequest,
  fetchTraceChain,
  reassignReportAttribution,
} from '@/api/pipeline-client'
import type { AdvanceRequestRecord, GateDetail } from '@/api/pipeline-client'

const batchNo = ref('')
const currentModule = ref('picking')
const currentEntryId = ref(0)
const advancing = ref(false)
const advanceMsg = ref('')
const advanceOk = ref(false)
const gateDetail = ref<GateDetail | null>(null)
const weightData = ref<any>(null)
const traceData = ref<any>(null)
const requestId = ref('')
const gateReceiptId = ref('')
const requestIdToReplay = ref('')
const requestRecord = ref<(AdvanceRequestRecord & { evidence_review?: any[] }) | null>(null)
const requestEntry = ref<any>(null)
const reassignBatch = ref<Record<number, string>>({})

const flowSteps = [
  { key: 'picking', name: '鲜叶采摘' },
  { key: 'withering', name: '萎凋' },
  { key: 'fixing', name: '杀青' },
  { key: 'rolling', name: '揉捻' },
  { key: 'fermentation', name: '发酵' },
  { key: 'drying', name: '干燥' },
  { key: 'grading', name: '精制分级' },
  { key: 'blending', name: '拼配' },
  { key: 'packing', name: '包装' },
  { key: 'trace_code', name: '溯源码' },
  { key: 'shipment', name: '发运' },
]

const moduleNames: Record<string, string> = {
  picking: '鲜叶采摘', withering: '萎凋', fixing: '杀青',
  rolling: '揉捻', fermentation: '发酵', drying: '干燥',
  grading: '精制分级', blending: '拼配', packing: '包装',
  trace_code: '溯源码段', shipment: '发运交接',
  tea_garden: '茶园地块', testing: '检测报告', certification: '认证资质',
  storage: '仓储养护', sample: '样品留样', defect: '不合格处置', audit: '内审巡查',
}

function getModuleName(key: string): string {
  return moduleNames[key] || key
}

function evidenceText(evidence: any): string {
  const items = Array.isArray(evidence) ? evidence : []
  if (!items.length) return '无'
  return items.map((item: any) => `${item.报告编号 || item.report_id}（归属 ${item.batch_no || '—'}）`).join('、')
}

function requestStatusText(status: string): string {
  if (status === 'succeeded') return '已办成'
  if (status === 'failed') return '未办成'
  return '在途'
}

async function doAdvance() {
  advancing.value = true
  advanceMsg.value = ''
  try {
    const reqId = requestId.value.trim() || `advance-${Date.now()}`
    requestId.value = reqId
    const result = await advanceBatch(
      batchNo.value,
      currentModule.value,
      currentEntryId.value,
      reqId,
      gateReceiptId.value.trim() || undefined,
    )
    advanceOk.value = result.ok
    advanceMsg.value = result.message
    if (result.ok && result.entry) {
      advanceMsg.value += ` (新记录ID: ${result.entry.id})`
      if (result.gate_receipt_id) gateReceiptId.value = result.gate_receipt_id
      requestIdToReplay.value = reqId
    }
  } catch (err: any) {
    advanceOk.value = false
    advanceMsg.value = err.message || '推进失败'
    requestIdToReplay.value = requestId.value.trim()
  } finally {
    advancing.value = false
  }
}

async function doCheckGate() {
  try {
    const reqId = requestId.value.trim()
    const result = await checkGate(batchNo.value, {
      currentModule: currentModule.value,
      currentEntryId: currentEntryId.value,
      requestId: reqId || undefined,
    })
    gateDetail.value = result.detail
    if (result.detail.receipt_id) gateReceiptId.value = result.detail.receipt_id
    if (reqId) requestIdToReplay.value = reqId
  } catch (err: any) {
    gateDetail.value = null
    advanceMsg.value = err.message || '门禁检查失败'
  }
}

async function doReplayRequest() {
  const reqId = requestId.value.trim() || requestIdToReplay.value
  if (!reqId) return
  try {
    const result = await fetchAdvanceRequest(reqId)
    requestRecord.value = { ...result.request, evidence_review: result.evidence_review }
    requestEntry.value = result.entry
  } catch (err: any) {
    requestRecord.value = null
    requestEntry.value = null
    advanceMsg.value = err.message || '请求回查失败'
  }
}

async function doReassign(item: any) {
  const target = (reassignBatch.value[item.report_id] || item.建议归属 || '').trim()
  if (!target) {
    advanceMsg.value = '请填写更正后的批次号'
    advanceOk.value = false
    return
  }
  try {
    const result = await reassignReportAttribution(item.report_id, target)
    advanceMsg.value = result.message
    advanceOk.value = result.ok
    await doCheckGate()
  } catch (err: any) {
    advanceMsg.value = err.message || '更正归属失败'
    advanceOk.value = false
  }
}

async function doTrace() {
  try {
    const result = await fetchTraceChain(batchNo.value)
    traceData.value = result
    // 同时获取重量守恒
    try {
      const wc = await checkWeightConservation(batchNo.value)
      weightData.value = wc.detail
    } catch {
      weightData.value = null
    }
  } catch (err: any) {
    traceData.value = null
    advanceMsg.value = err.message || '追溯链查询失败'
  }
}
</script>

<style scoped>
.pipeline-dashboard {
  padding: 24px;
  max-width: 1200px;
  margin: 0 auto;
}

.view-header {
  margin-bottom: 24px;
}

.view-header h2 {
  font-size: 24px;
  color: #2c3e50;
  margin-bottom: 8px;
}

.view-header p {
  color: #7f8c8d;
  font-size: 14px;
}

.dashboard-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 20px;
}

.panel {
  background: white;
  border-radius: 8px;
  padding: 20px;
  box-shadow: 0 1px 3px rgba(0,0,0,0.1);
}

.panel h3 {
  font-size: 16px;
  color: #2c3e50;
  margin-bottom: 16px;
  padding-bottom: 8px;
  border-bottom: 1px solid #eee;
}

.panel h4 {
  font-size: 13px;
  color: #2c3e50;
  margin: 12px 0 6px;
}

.form-group {
  margin-bottom: 12px;
}

.form-group label {
  display: block;
  font-size: 13px;
  color: #7f8c8d;
  margin-bottom: 4px;
}

.form-group input,
.form-group select {
  width: 100%;
  padding: 8px 12px;
  border: 1px solid #ddd;
  border-radius: 4px;
  font-size: 14px;
  box-sizing: border-box;
}

.button-group {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 16px;
}

.btn {
  padding: 8px 16px;
  border: 1px solid #ddd;
  border-radius: 4px;
  background: white;
  font-size: 13px;
  cursor: pointer;
  transition: all 0.2s;
}

.btn:hover {
  background: #f5f5f5;
}

.btn.primary {
  background: #3498db;
  color: white;
  border-color: #3498db;
}

.btn.primary:hover {
  background: #2980b9;
}

.btn.primary:disabled {
  background: #bdc3c7;
  border-color: #bdc3c7;
  cursor: not-allowed;
}

.result-msg {
  margin-top: 12px;
  padding: 8px 12px;
  border-radius: 4px;
  font-size: 13px;
}

.result-msg.success {
  background: #d4edda;
  color: #155724;
  border: 1px solid #c3e6cb;
}

.result-msg.error {
  background: #f8d7da;
  color: #721c24;
  border: 1px solid #f5c6cb;
}

.gate-cards {
  display: grid;
  gap: 12px;
}

.gate-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px;
  background: #f8f9fa;
  border-radius: 6px;
}

.gate-label {
  font-size: 14px;
  color: #2c3e50;
  font-weight: 500;
}

.gate-value {
  font-size: 13px;
  color: #7f8c8d;
}

.gate-icon {
  font-size: 18px;
  font-weight: bold;
}

.gate-icon.pass {
  color: #27ae60;
}

.gate-icon.fail {
  color: #e74c3c;
}

.gate-summary {
  margin-top: 12px;
  padding: 12px;
  border-radius: 6px;
  font-size: 14px;
}

.gate-summary .pass {
  color: #27ae60;
}

.gate-summary .fail {
  color: #e74c3c;
}

.gate-reason {
  margin-top: 4px;
  font-size: 12px;
  color: #7f8c8d;
}

.gate-receipt {
  margin-top: 6px;
  font-size: 12px;
  color: #1f6feb;
}

.gate-empty {
  text-align: center;
  color: #bdc3c7;
  padding: 24px;
}

.evidence-block,
.pending-block,
.excluded-block {
  margin-top: 12px;
  padding: 10px 12px;
  background: #f8fafc;
  border-radius: 6px;
  border-left: 3px solid #3498db;
}

.evidence-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.evidence-table th,
.evidence-table td {
  border: 1px solid #e5e7eb;
  padding: 4px 6px;
  text-align: left;
}

.muted {
  color: #7f8c8d;
  font-size: 12px;
}

.pending-item {
  font-size: 12px;
  padding: 6px 0;
  border-bottom: 1px dashed #e5e7eb;
}

.pending-actions {
  display: flex;
  gap: 6px;
  margin-top: 4px;
}

.pending-actions input {
  flex: 1;
  padding: 4px 8px;
  border: 1px solid #ddd;
  border-radius: 4px;
  font-size: 12px;
}

.weight-stats {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 12px;
}

.stat {
  text-align: center;
  padding: 12px;
  background: #f8f9fa;
  border-radius: 6px;
}

.stat-label {
  display: block;
  font-size: 12px;
  color: #7f8c8d;
  margin-bottom: 4px;
}

.stat-value {
  display: block;
  font-size: 18px;
  font-weight: bold;
  color: #2c3e50;
}

.stat-value.pass { color: #27ae60; }
.stat-value.fail { color: #e74c3c; }

.request-panel {
  grid-column: 1 / -1;
}

.request-detail {
  display: grid;
  grid-template-columns: 120px 1fr;
  gap: 6px 12px;
  font-size: 13px;
}

.request-detail dt {
  color: #7f8c8d;
}

.request-detail dd {
  margin: 0;
}

.request-detail dd.pass { color: #27ae60; }
.request-detail dd.fail { color: #e74c3c; }

.evidence-chip {
  display: inline-block;
  margin: 0 6px 4px 0;
  padding: 2px 8px;
  border-radius: 10px;
  background: #e8f5e9;
  color: #1b5e20;
  font-size: 12px;
}

.evidence-chip.stale {
  background: #fdecea;
  color: #b71c1c;
}

.trace-panel {
  grid-column: 1 / -1;
}

.trace-chain {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.trace-node {
  flex: 0 0 calc(33.33% - 8px);
  min-width: 200px;
  padding: 12px;
  background: #f8f9fa;
  border-radius: 6px;
  border-left: 3px solid #3498db;
}

.node-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}

.node-index {
  width: 24px;
  height: 24px;
  background: #3498db;
  color: white;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: bold;
}

.node-module {
  font-size: 14px;
  font-weight: 500;
  color: #2c3e50;
}

.node-status {
  font-size: 12px;
  padding: 2px 6px;
  border-radius: 3px;
  margin-left: auto;
}

.node-status.已确认 { background: #d4edda; color: #155724; }
.node-status.草稿 { background: #fff3cd; color: #856404; }
.node-status.待确认 { background: #cce5ff; color: #004085; }
.node-status.已撤回 { background: #f8d7da; color: #721c24; }

.node-detail {
  font-size: 12px;
  color: #7f8c8d;
}

.node-evidence {
  display: block;
  margin-top: 4px;
  color: #1b5e20;
}

.frozen-banner {
  width: 100%;
  padding: 8px 12px;
  background: #fce4ec;
  color: #c62828;
  border-radius: 4px;
  font-size: 13px;
  font-weight: 500;
  margin-top: 8px;
}

.process-flow {
  margin-top: 24px;
  background: white;
  border-radius: 8px;
  padding: 20px;
  box-shadow: 0 1px 3px rgba(0,0,0,0.1);
}

.process-flow h3 {
  font-size: 16px;
  color: #2c3e50;
  margin-bottom: 16px;
}

.flow-steps {
  display: flex;
  align-items: center;
  overflow-x: auto;
  gap: 0;
  padding: 8px 0;
}

.flow-step {
  display: flex;
  align-items: center;
  padding: 8px 12px;
  border-radius: 6px;
  background: #f8f9fa;
  margin-right: 4px;
  font-size: 12px;
  white-space: nowrap;
}

.flow-step.active {
  background: #3498db;
  color: white;
}

.step-num {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: #bdc3c7;
  color: white;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  margin-right: 6px;
}

.flow-step.active .step-num {
  background: white;
  color: #3498db;
}

.step-name {
  font-weight: 500;
}

.step-arrow {
  margin: 0 4px;
  color: #bdc3c7;
  font-size: 14px;
}
</style>
