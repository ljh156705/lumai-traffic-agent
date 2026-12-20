<script setup lang="ts">
import { onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api } from "../api";

interface Mem {
  id: number;
  level: string;
  kind: string;
  content: string;
  source: string | null;
  evidence: string | null;
  confidence: number;
  status: string;
  created_at: string;
}

const tab = ref<"pending" | "approved" | "rejected">("pending");
const items = ref<Mem[]>([]);
const loading = ref(false);

async function load() {
  loading.value = true;
  try {
    items.value = await api(`/memory?status=${tab.value}`);
  } finally {
    loading.value = false;
  }
}

async function review(m: Mem, approve: boolean) {
  await api(`/memory/${m.id}/review`, { method: "POST", body: JSON.stringify({ approve }) });
  await load();
}

async function reaudit() {
  const r = await api("/memory/reaudit", { method: "POST" });
  ElMessage.success(`预审完成：检查 ${r.checked} 条，批准 ${r.approved}，拒绝 ${r.rejected}`);
  await load();
}

async function removeMemory(m: Mem) {
  try { await ElMessageBox.confirm("确认删除这条记忆？删除后无法撤销。", "删除记忆", {type:"warning"}); }
  catch { return; }
  try { await api("/memory/" + m.id,{method:"DELETE"}); await load(); }
  catch { ElMessage.error("删除失败，请刷新后重试"); }
}

async function consolidateAll() {
  const sessions = await api("/sessions");
  let failed = 0;
  let total = 0;
  for (const s of sessions) {
    try {
      const r = await api(`/memory/consolidate/${s.id}`, { method: "POST" });
      total += r.approved + r.rejected;
    } catch { failed++; }
  }
  if (failed) ElMessage.warning(`共 ${sessions.length} 个会话，失败 ${failed} 个，产生 ${total} 条候选`);
  else ElMessage.success(`已处理 ${sessions.length} 个会话，产生 ${total} 条候选`);
  tab.value = "pending";
  await load();
}

const levelColor = (l: string) =>
  l === "L4" ? "#d97a2b" : l === "L2" ? "#2b5aa8" : "#5c6e92";

onMounted(load);
</script>

<template>
  <div class="page">
    <div class="page-title">
      记忆中心
      <span class="tag">分层记忆 · 持续学习 · 审核智能体防污染</span>
    </div>

    <div class="mem-toolbar">
      <el-radio-group v-model="tab" @change="load">
        <el-radio-button value="pending">待审核</el-radio-button>
        <el-radio-button value="approved">已入库</el-radio-button>
        <el-radio-button value="rejected">已拒绝</el-radio-button>
      </el-radio-group>
      <div class="spacer" />
      <el-button @click="reaudit">审核智能体预审</el-button>
      <el-button type="primary" plain @click="consolidateAll">整理全部会话记忆</el-button>
    </div>

    <div v-loading="loading" class="mem-list">
      <div v-if="items.length === 0" class="dusk-card mem-empty">
        暂无{{ tab === 'pending' ? '待审核' : tab === 'approved' ? '已入库' : '已拒绝' }}记忆。
        多聊几轮，智能体会自动沉淀候选知识进入这里。
      </div>
      <div v-for="m in items" :key="m.id" class="dusk-card mem-card">
        <div class="mem-head">
          <span class="mem-level" :style="{ background: levelColor(m.level) }">{{ m.level }}</span>
          <span class="mem-kind">{{ m.kind }}</span>
          <span class="mem-conf">置信度 {{ (m.confidence * 100).toFixed(0) }}%</span>
          <span class="mem-date">{{ m.created_at?.slice(0, 16) }}</span>
          <div class="spacer" />
          <template v-if="m.status === 'pending'">
            <el-button size="small" type="success" plain @click="review(m, true)">批准入库</el-button>
            <el-button size="small" type="danger" plain @click="review(m, false)">拒绝</el-button>
          </template>
          <el-button
            v-if="m.status !== 'pending'"
            size="small"
            text
            type="danger"
            @click="removeMemory(m)"
          >删除</el-button>
        </div>
        <div class="mem-content">{{ m.content }}</div>
        <div v-if="m.evidence && m.evidence !== '{}'" class="mem-evidence">
          <details>
            <summary>证据链</summary>
            <pre>{{ m.evidence }}</pre>
          </details>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mem-toolbar { display: flex; gap: 12px; align-items: center; margin-bottom: 14px; }
.mem-toolbar .spacer { flex: 1; }
.mem-list { display: flex; flex-direction: column; gap: 10px; min-height: 200px; }
.mem-empty { padding: 50px; text-align: center; color: var(--text-sub); }
.mem-card { padding: 14px 18px; }
.mem-head { display: flex; align-items: center; gap: 10px; }
.mem-level {
  color: #fff; font-size: 11px; font-weight: 700;
  border-radius: 6px; padding: 2px 8px;
}
.mem-kind { font-size: 12px; color: var(--text-sub); }
.mem-conf { font-size: 12px; color: var(--accent-deep); }
.mem-date { font-size: 12px; color: var(--text-sub); }
.mem-head .spacer { flex: 1; }
.mem-content { margin-top: 8px; font-size: 14px; line-height: 1.6; }
.mem-evidence { margin-top: 6px; font-size: 12px; color: var(--text-sub); }
.mem-evidence pre { white-space: pre-wrap; word-break: break-all; max-height: 150px; overflow: auto; }
</style>
