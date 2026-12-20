<script setup lang="ts">
import TaskPlayback from "./TaskPlayback.vue"
import {onDeactivated} from "vue"
import {desk,ask} from "../desk";
import { computed, watch, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { ElMessage } from "element-plus";
import MarkdownIt from "markdown-it";
import { api, streamSse } from "../api";

const md = new MarkdownIt({ breaks: true });

const NODE_META: Record<string, { desc: string }> = {
  data: { desc: "按目标时段选取路况、历史样本和事件证据" },
  analysis: { desc: "筛选重点拥堵区域与道路，排出 TOP 榜" },
  attribution: { desc: "联网采集事件情报，按证据强度归因" },
  plan: { desc: "检索治理措施知识库，生成 3 个方案" },
  review: { desc: "走廊前后效果评估，方案横向对比" },
  report: { desc: "撰写治理建议报告并导出 Word" },
  audit: { desc: "审核智能体校验后，沉淀可复用知识" },
};
const ORDER = ["data", "analysis", "attribution", "plan", "review", "report", "audit"];
const EXAMPLES = [
  "分析当前北京西城区和二环路的拥堵情况，分析拥堵原因，并给出治理方案对比和治理建议报告",
  "分析朝阳区当前拥堵情况，给出治理方案对比",
  "分析东二环早高峰拥堵原因并给出治理建议",
];
const STATUS_LABEL: Record<string, string> = {
  paused:"已暂停",pausing:"暂停中",cancelled:"已停止",pending: "待命", running: "运行中", done: "已完成", failed: "失败",
};
const STATUS_TEXT: Record<string, string> = {
  running: "开始执行", done: "完成", failed: "失败",
};
const FEED_TYPES = new Set(["node_status", "tool_start", "tool_result", "intel", "report", "retry"]);

const routeState=useRoute();const initial = routeState.query.goal;
const requested=useRoute().query.task;
const goal = ref(typeof initial === "string" ? initial : "");
const activeGoal = ref("");
const serverWarning=ref("");
const warning=computed(()=>{
 if(serverWarning.value)return serverWarning.value;
 const target=activeGoal.value.match(/分析北京([^，。]{2,25})在20\d\d-/)?.[1];
 const road=reviewJson.value?.corridor?.name;
 return target&&road&&target!=="主干道"&&target!==road&&target.replace(/环路$/,"环")!==road.replace(/环路$/,"环")
 ? "目标为"+target+"，仿真采用"+road+"。改善率和推荐方案不能直接作为目标道路的治理依据。" : "";
});
const disconnected = ref(false);
const tasks = ref<any[]>([]);
const taskId = ref("");
const taskStatus = ref("");
const taskResult = ref<any>(null);
const nodes = ref<any[]>([]);
const feed = ref<any[]>([]);
const liveText = ref<Record<string, string>>({});
const reportMd = ref("");
const selected = ref("");
const handoffs:Record<string,string[]>={data:[],analysis:["data"],attribution:["analysis","data"],plan:["attribution","analysis"],review:["plan"],report:["data","analysis","attribution","plan","review"],audit:["report"]};
const actionNames:Record<string,string>={scan_congestion:"异常扫描",get_city_traffic:"城市快照",get_road_traffic:"道路采样",get_district_traffic:"分区采样",query_local_history:"历史检索",history_summary:"历史基线",collect_traffic_events:"事件调查",query_events:"事件库",get_weather:"天气",search_knowledge:"知识检索",run_corridor_simulation:"走廊仿真",export_report:"报告导出",search_poi:"周边设施"};
const focusLog=ref(false);
const visibleFeed=computed(()=>focusLog.value?feed.value.filter(f=>f.node===selected.value):feed.value);
const activity=computed(()=>Object.fromEntries(ORDER.map(k=>{
 const entries=feed.value.filter(f=>f.node===k);
 const results=entries.filter(f=>f.type==="tool_result");
 return [k,{calls:results.length,errors:results.filter(f=>!f.ok).length,retries:entries.filter(f=>f.type==="retry").length,results}];
})));
function focusNode(k:string){selected.value=k;rightTab.value="node";focusLog.value=true}
const rightTab = ref<"node" | "compare" | "report">("node");
const starting = ref(false);
const feedEl = ref<HTMLElement>();
const liveEl = ref<HTMLElement>();
let controller: AbortController | null = null;

let feedSeq = 0;

const active=(s:string)=>["running","paused","pausing"].includes(s);
const running = computed(() => active(taskStatus.value));
const nodeMap = computed(() => Object.fromEntries(nodes.value.map((n) => [n.node_key, n])));
const ordered = computed(() => ORDER.map((k) => nodeMap.value[k]).filter(Boolean));
const currentNode = computed(() => ordered.value.find((n) => n.status === "running"));
const selectedNode = computed(
  () => nodeMap.value[selected.value] || currentNode.value || ordered.value[ordered.value.length - 1],
);
const reviewJson = computed(() => nodeMap.value.review?.output?.json ?? null);
const planJson = computed(() => nodeMap.value.plan?.output?.json ?? null);
/** 评审同时给了微观仿真和解析模型的结果时，对比表多一列「解析模型对照」 */
const hasAnalytic = computed(() =>
  (reviewJson.value?.comparison || []).some((c: any) => c.analytic_improvement_pct != null),
);
function engineLabel(engine?: string) {
  if (engine === "sumo") return "SUMO 微观仿真（主干道走廊 + 信号路口）";
  if (engine === "analytic_bpr") return "解析模型（BPR 路阻 + 过饱和排队）";
  return engine || "—";
}
/** 当前选中节点最近一次工具调用：节点还没吐出正文时，让人看到它在做什么 */
const lastAction = computed(() => {
  for (let i = feed.value.length - 1; i >= 0; i--) {
    const f = feed.value[i];
    if (f.node === selectedNode.value?.node_key && f.type === "tool_start") {
      return `${f.name}  ${brief(f.arguments)}`;
    }
  }
  return "";
});

function pushFeed(item: any) {
  if (item.type === "report" && item.markdown) reportMd.value = item.markdown;
  feed.value.push({ ...item, seq: feedSeq++ });

  if(!feedEl.value||feedEl.value.scrollHeight-feedEl.value.scrollTop-feedEl.value.clientHeight<80)nextTick(() => feedEl.value?.scrollTo({ top: feedEl.value.scrollHeight }));
}

function applySnapshot(snap: any) {
  serverWarning.value=snap.task.warning||"";
  lastError.value=snap.task.status==="failed"?snap.task.result?.error||"任务未完成":""
  if(snap.task.status==="done"&&!goal.value)showGoal.value=false
  if(snap.task.status==="failed")showGoal.value=true
  if(snap.task.status==="failed"&&!goal.value)goal.value=snap.task.goal
  activeGoal.value = snap.task.goal;
  taskStatus.value = snap.task.status;
  taskResult.value = snap.task.result;
  nodes.value = snap.nodes;
  feed.value = [];
  reportMd.value = "";
  liveText.value = {};
  for (const n of snap.nodes) {
    if(n.output)liveText.value[n.node_key]=n.output.note||n.output.content||'';
  }
  for (const ev of snap.events) if (FEED_TYPES.has(ev.type)) pushFeed(ev);
  const failed = snap.nodes.find((n) => n.status === "failed");
  selected.value = currentNode.value?.node_key || failed?.node_key || "report";
  if (snap.task.status === "done") rightTab.value = reviewJson.value?.comparison?.length ? "compare" : "report";
}

async function refreshOutputs() {
  const id = taskId.value;
  try {
    const snap = await api("/workflow/" + id);
    if (id !== taskId.value) return;
    for (const incoming of snap.nodes) {
      const node = nodeMap.value[incoming.node_key];
      if (node && incoming.output) node.output = incoming.output;
    }
    if (taskStatus.value === "done" && reviewJson.value?.comparison?.length) rightTab.value = "compare";
  } catch { disconnected.value = true; }
}

function handleEvent(ev: any) {
  switch (ev.type) {
    case "snapshot":
      applySnapshot(ev);
      break;
    case "node_status": {
      const n = nodeMap.value[ev.node];
      if (n) {
        n.status = ev.status;
        if (ev.status === "running") n.started_at = ev.at||nowStamp();
        if (ev.status !== "running") n.finished_at = ev.at||nowStamp();
        if (ev.output && !liveText.value[ev.node]) liveText.value[ev.node] = ev.output;
      }
      if (ev.status === "done") void refreshOutputs();
      if (ev.status === "running" && !focusLog.value) selected.value = ev.node;
      pushFeed(ev);
      break;
    }
    case "delta":
      liveText.value[ev.node] = (liveText.value[ev.node] || "") + ev.content;
      nextTick(() => liveEl.value?.scrollTo({ top: liveEl.value.scrollHeight }));
      break;
    case "tool_start":
    case "tool_result":
    case "retry":
    case "intel":
    case "report":
      pushFeed(ev);
      break;
    case "control":taskStatus.value=ev.status;break;
    case "task_cancelled":
      taskStatus.value="cancelled";
      if(currentNode.value)currentNode.value.status="cancelled";
      void loadTasks();break;
    case "task_done":
      taskStatus.value = "done";
      taskResult.value = ev.result;
      void refreshOutputs();
      rightTab.value = "report";
      loadTasks();
      break;
    case "task_failed":
      taskStatus.value = "failed";
      lastError.value=ev.error||"任务未完成";showGoal.value=true;
      ElMessage.error(`工作流失败：${ev.error || "未知错误"}`);
      loadTasks();
      break;
  }
}

function nowStamp() {
  return new Date().toTimeString().slice(0, 8);
}

function duration(n: any): string {
  if (!n?.started_at) return "";
  const toSec = (s: string) => {
    const p = (s.split(" ")[1] || s).split(":").map(Number);
    return p[0] * 3600 + p[1] * 60 + p[2];
  };
  if (!n.finished_at) {
    const seconds=Math.max(0,Math.floor((tick.value-new Date(n.started_at.includes(" ")?n.started_at.replace(" ","T"):new Date().toLocaleDateString("sv-SE")+"T"+n.started_at).getTime())/1000));
    return Math.floor(seconds/60)+"分 "+seconds%60+"秒";
  }
  return `${Math.max(0, toSec(n.finished_at) - toSec(n.started_at))} 秒`;
}

function brief(args: any): string {
  if (!args) return "";
  return JSON.stringify(args).slice(0, 110);
}

async function loadTasks() {
  tasks.value = await api("/workflow/tasks");
}

const playing=ref(false)
const gaps=computed(()=>[...new Set<string>([...(taskResult.value?.gaps||[]),...feed.value.filter(f=>f.type==='intel'&&f.etype==='数据提示').map(f=>f.title)])])
const lastError=ref("")
const ready=computed(()=>taskStatus.value==='done' && !warning.value && ordered.value.length && (reviewJson.value?.replay_id || reviewJson.value?.engine==='qualitative'))
const showGoal=ref(true)
onDeactivated(()=>{playing.value=false})
function jump(tab:"report"|"compare"){
 playing.value=false;rightTab.value=tab;focusLog.value=false
}
async function open(id: string) {
  playing.value=false;lastError.value=""
  controller?.abort();
  serverWarning.value="";
  taskId.value = id;
  focusLog.value=false;
  activeGoal.value = tasks.value.find(t => t.id === id)?.goal || goal.value;
  disconnected.value = false;
  taskStatus.value = "running";
  taskResult.value = null;
  nodes.value = [];
  feed.value = [];
  reportMd.value = "";
  liveText.value = {};
  rightTab.value = "node";
  const current = controller = new AbortController();
  try {
    await streamSse(
      `/workflow/${id}/events`, {},
      { onEvent: ev=>{if(!current.signal.aborted)handleEvent(ev)} },
      { method: "GET", signal: controller.signal },
    );
  } catch (e: any) {
    if (e?.name !== "AbortError") ElMessage.error(`事件流中断：${e.message}`);
  } finally {
    if (!current.signal.aborted && running.value) disconnected.value = true;
  }
}

async function start() {
  if (running.value || starting.value) return;
  const text = goal.value.trim();
  if (text.length < 4) return ElMessage.warning("请先描述任务目标");
  check.value=null;
  starting.value = true;
  try {
    const r = await api("/workflow/start", { method: "POST", body: JSON.stringify({ goal: text }) });
    void open(r.task_id);
    void loadTasks();
  } catch (e: any) {
    ElMessage.error(`启动失败：${e.message}`);
  } finally {
    starting.value = false;
  }
}

const controlBusy=ref(false),checking=ref(false),check=ref<any>(null);
const tick=ref(Date.now());
const clockId=window.setInterval(()=>{tick.value=Date.now()},1000);
onBeforeUnmount(()=>clearInterval(clockId));
const retries=computed(()=>feed.value.filter(x=>x.type==="retry"));
function reason(f:any){
 const s=String(f.reason||"");
 if(s.includes("未匹配实测车速"))return "道路名或车速与实测记录不符，需要重新核对";
 if(s==="length")return "达到模型输出上限，重新请求精简结果";
 if(s==="empty"||s==="stop")return "模型没有返回正文，重新请求结果";
 return s.split("。")[0].slice(0,100)||"结果校验未通过";
}
const details=ref<any>();
function inspect(f:any){details.value=f}
async function changeState(action:string){
 if(controlBusy.value)return;
 controlBusy.value=true;
 try{
   const r=await api("/workflow/"+taskId.value+"/"+action,{method:"POST"});
   if(action==="cancel"||disconnected.value)void open(taskId.value);
   else if(r.status!=="pausing"||taskStatus.value==="running")taskStatus.value=r.status;
 }catch{ElMessage.warning("未能确认操作，正在重新读取任务状态");void open(taskId.value)}
 finally{controlBusy.value=false}
}
watch(goal,()=>{check.value=null;if(goal.value)showGoal.value=true});
async function assess(){
 const text=goal.value.trim();checking.value=true;
 try{
   const r=await api("/workflow/triage",{method:"POST",body:JSON.stringify({goal:text})});
   if(goal.value.trim()===text)check.value=r;
 }catch{ElMessage.error("读取本地快照失败，请核对目标日期")}
 finally{checking.value=false}
}

watch(()=>routeState.fullPath,()=>{
  if(routeState.path!=="/workflow"||running.value)return;
  if(routeState.query.goal)goal.value=String(routeState.query.goal);
  if(routeState.query.task)void open(String(routeState.query.task));
});
watch([activeGoal,reviewJson,taskStatus,goal],()=>{desk.workflow=JSON.stringify({draft:goal.value,task:activeGoal.value,status:taskStatus.value,result:reviewJson.value}).slice(0,2200)});
onMounted(async () => {
  await loadTasks();
  // 刷新后接回正在运行的任务；没有在跑的就回放最近一次的结果，不让页面空着
  const recent = tasks.value.find(t=>t.id===requested) ?? tasks.value.find(t=>active(t.status)) ?? tasks.value[0];
  if (recent && (!initial || active(recent.status))) await open(recent.id);
});

onBeforeUnmount(() => controller?.abort());
</script>

<template>
  <div class="wf page">
    <TaskPlayback v-if="playing" :nodes="ordered" :labels="actionNames" :feed="feed" :goal="activeGoal" @close="playing=false" @compare="jump('compare')" @report="jump('report')" />
    <template v-else>
    <div class="wf-top dusk-card">
      <div class="wf-title">
        <div class="t1">治理工作流</div>
        <div class="t2">选择历史任务复盘，或输入新的道路与时段开展研判</div>
      </div>
      <el-button v-if="ready" type="primary" @click="playing=true">播放执行记录</el-button>
      <el-button v-if="!running&&taskId" @click="showGoal=!showGoal">{{showGoal?'收起输入':'新建任务'}}</el-button>
      <el-select
        :model-value="taskId"
        :disabled="running" placeholder="历史任务"
        style="width: 260px"
        @change="(id: string) => id && open(id)"
      >
        <el-option v-for="t in tasks" :key="t.id" :value="t.id" :label="`${t.created_at.slice(5, 16)} · ${t.goal.slice(0, 14)}`">
          <span class="hist">{{ t.created_at.slice(5, 16) }} · {{ t.goal.slice(0, 16) }}</span>
          <span class="hist-status" :class="t.status">{{ STATUS_LABEL[t.status] || t.status }}</span>
        </el-option>
      </el-select>
    </div>

    <div v-if="running&&taskId" class="controlbar">
      <div><b>{{taskStatus==='paused'?'已暂停':taskStatus==='pausing'?'正在等待本次调用结束':currentNode?.title||'正在连接'}}</b>
        <span> 已完成 {{ordered.filter(n=>n.status==='done').length}} / {{ordered.length}} 步 · {{duration(currentNode)}} · {{feed.filter(f=>f.type==='tool_result').length}} 次工具调用</span>
        <small>{{taskStatus==='paused'?'进度已保留，继续后从下一次调用开始':taskStatus==='pausing'?'不会发起下一次模型或工具调用':NODE_META[currentNode?.node_key]?.desc}}</small>
      </div>
      <el-button :disabled="controlBusy" @click="changeState(taskStatus==='running'?'pause':'resume')">{{taskStatus==='running'?'暂停':taskStatus==='pausing'?'取消暂停':'继续'}}</el-button>
      <el-button type="danger" plain :disabled="controlBusy" @click="changeState('cancel')">停止任务</el-button>
    </div>
    <div v-else-if="showGoal" class="wf-goal dusk-card">
      <div class="goal-row">
        <el-input
          v-model="goal"
          type="textarea"
          :rows="2"
          resize="none"
          placeholder="描述你要研究的拥堵问题，例如：分析当前北京西城区的拥堵情况并给出治理方案对比"
          @keydown.ctrl.enter.prevent="start"
        />
        <div class="goal-actions">
          <el-button size="large" :loading="checking" @click="assess">快速初判</el-button>
          <el-button type="primary" size="large" :loading="starting" :disabled="running" @click="start">
            完整推演与报告
          </el-button>

        </div>
      </div>
      <div class="modeHelp">快速初判只读本地快照，留空查看城区样本。完整推演会调用模型、比较方案并导出报告，通常需要多分钟。</div>
      <section v-if="check" class="assessment">
        <b>{{check.title}}</b> <span>{{check.scope}} {{check.ts}}</span>
        <div v-if="check.evidence">{{check.evidence}}</div>
        <div>{{check.note}}</div>
      </section>
      <div v-if="!running" class="chips">
        <span class="chips-label">示例</span>
        <span v-for="e in EXAMPLES" :key="e" class="chip" @click="goal = e">{{ e }}</span>
      </div>
    </div>

    <el-alert v-if="gaps.length" :title="gaps.join(' ')" type="warning" :closable="false" show-icon />
    <section v-if="lastError" class="assessment">
      <b>任务已停止</b> {{lastError}}
      <div v-if="tasks.some(t=>t.status==='done')"><el-button size="small" @click="goal='';open(tasks.find(t=>t.status==='done').id)">查看最近完成的任务</el-button></div>
    </section>
    <div v-if="retries.length && !check&&!lastError" class="retryline">
      <button v-for="(r,i) in retries" :key="i" @click="inspect(r)">{{nodeMap[r.node]?.title}} · 第 {{i+1}} 次重试 · {{reason(r)}}　查看详情 ↗</button>
    </div>
    <el-dialog :model-value="!!details" @close="details=null" title="重试记录" width="min(580px,92vw)" append-to-body>
      <div v-if="details">{{nodeMap[details.node]?.title}}　{{details.at||''}}<p>{{reason(details)}}</p>
      <p>只重新执行本阶段的校验或生成。已完成的阶段保留。</p>
      <pre style="white-space:pre-wrap;overflow-wrap:anywhere;max-height:38vh;overflow:auto">{{details.reason}}</pre></div>
    </el-dialog>
    <el-alert v-if="warning" :title="warning" type="error" show-icon :closable="false"/>
    <div v-if="taskId" class="task-caption"><b>{{ running ? '当前任务' : '任务回放 · '+(STATUS_LABEL[taskStatus]||'') }}</b> {{ activeGoal }} <el-tag v-if="taskStatus === 'done' && !taskResult?.reports?.length" type="warning">未记录导出文件</el-tag>
      <el-button v-if="disconnected" @click="open(taskId)" size="small">重新连接</el-button>
    </div>
    <div v-if="taskId" class="wf-dag">
      <template v-for="(n, i) in ordered" :key="n.node_key">
        <div
          class="dag-node"
          :class="[n.status, { picked: selected === n.node_key }]"
          :style="{ animationDelay: `${i * 70}ms` }"
          @click="focusNode(n.node_key)" role="button" tabindex="0" @keydown.enter="focusNode(n.node_key)"
        >
          <div class="dag-icon">0{{ i+1 }} · {{['取证','诊断','调查','设计','验证','交付','学习'][i]}}</div>
          <div class="dag-title">{{ n.title }}</div>
          <div class="dag-status">
            <span v-if="n.status === 'running'" class="spin" />
            {{ STATUS_LABEL[n.status] || n.status }}
            <em v-if="n.status !== 'pending'">{{ duration(n)==="0 秒"?"<1 秒":duration(n) }}</em>
          </div>
          <div class="counts" :class="{bad:activity[n.node_key].errors}">
            {{activity[n.node_key].calls?activity[n.node_key].calls+' 次调用':n.node_key==='audit'?'记忆审核':'—'}}
            <span v-if="activity[n.node_key].errors"> · {{activity[n.node_key].errors}} 失败</span>
          </div>
        </div>
        <div v-if="i < ordered.length - 1" class="dag-edge" :class="{ flowing: running && ordered[i+1]?.status === 'running' }">
          <i v-for="k in 3" :key="k" :style="{ animationDelay: `${k * 0.45}s` }" />
        </div>
      </template>
    </div>

    <div v-if="!taskId" class="wf-empty dusk-card">

      <div class="empty-text">
        <div class="e1">准备开始研判</div>
        <div class="e2">选择一个示例或填写目标，启动后可查看采集证据、归因、方案对比和治理报告。</div>
      </div>
    </div>

    <div v-else class="wf-body">
      <section class="wf-feed dusk-card">
        <div class="pane-title">
          <button class="scope" @click="focusLog=!focusLog">{{focusLog?'当前节点 · 查看全部':'全部记录 · 筛选节点'}}</button>
          <span class="hint">{{ currentNode ? `当前：${currentNode.title}` : taskStatus === "done" ? "流程结束" : STATUS_LABEL[taskStatus] || "" }}</span>
        </div>
        <div ref="liveEl" class="live" v-show="running">
          <div v-if="liveText[selectedNode?.node_key]" class="markdown" v-html="md.render(liveText[selectedNode.node_key])" />
          <div v-else-if="running" class="typing">
            {{ selectedNode?.title }} 正在思考…
            <span v-if="lastAction" class="last-action">最近动作：{{ lastAction }}</span>
          </div>
        </div>
        <div ref="feedEl" class="feed">
          <div v-for="f in visibleFeed" :key="f.seq" class="feed-row" :class="'t-' + f.type">
            <template v-if="f.type === 'node_status'">
              <span class="tag node">{{ nodeMap[f.node]?.title || f.node }}</span>
              <span class="txt">{{ STATUS_TEXT[f.status] || f.status }}</span>
              <span v-if="f.error" class="txt err">{{ f.error }}</span>
            </template>
            <template v-else-if="f.type === 'tool_start'">
              <span class="tag tool">{{ actionNames[f.name]||f.name }}</span>
              <code class="args">{{ brief(f.arguments) }}</code>
            </template>
            <template v-else-if="f.type === 'tool_result'">
              <span class="tag" :class="f.ok ? 'ok' : 'fail'">{{ f.ok ? "成功" : "失败" }} {{ actionNames[f.name]||f.name }}</span>
              <span v-if="f.elapsed_ms!=null" class="meta">{{ f.elapsed_ms }} ms</span>
              <span class="summary">{{ f.summary }}</span>
            </template>
            <template v-else-if="f.type === 'intel'">
              <span class="tag intel">{{ f.etype }}</span>
              <span class="txt">{{ f.title }}</span>
              <span v-if="f.area" class="meta">{{ f.area }}</span>
            </template>
            <template v-else-if="f.type === 'report'">
              <span class="tag report">报告已导出</span>
              <a v-for="file in f.files" :key="file.name" class="dl" :href="'/api/reports/' + encodeURIComponent(file.name)" target="_blank">
                {{ file.label }}
              </a>
            </template>
            <template v-else-if="f.type === 'retry'">
              <button class="tag retry" @click="inspect(f)">重试详情 ↗</button>
              <span class="meta">{{ reason(f) }}</span>
            </template>
          </div>
          <div v-if="feed.length === 0 && running" class="typing">等待第一个节点开始…</div>
        </div>
      </section>

      <section class="wf-out dusk-card">
        <div class="tabs">
          <span class="tab" :class="{ on: rightTab === 'node' }" @click="rightTab = 'node'">节点输出</span>
          <span class="tab" :class="{ on: rightTab === 'compare' }" @click="rightTab = 'compare'">方案对比</span>
          <span class="tab" :class="{ on: rightTab === 'report' }" @click="rightTab = 'report'">治理报告</span>
        </div>

        <div v-show="rightTab === 'node'" class="tab-body">
          <div v-if="selectedNode" class="node-head">
            <span class="node-name">{{ selectedNode.title }}</span>
            <span class="node-state" :class="selectedNode.status">{{ STATUS_LABEL[selectedNode.status] || selectedNode.status }}</span>
          </div>
          <section v-if="selectedNode" class="handoff">
            <div>输入
             <button v-for="k in handoffs[selectedNode.node_key]" :key="k" @click="focusNode(k)">{{nodeMap[k]?.title}}</button>
             <span v-if="!handoffs[selectedNode.node_key].length">研判目标与监测数据</span>
             → <b>{{selectedNode.title}}</b>
            </div>
            <div v-if="activity[selectedNode.node_key].results.length">工具
              <span v-for="r in activity[selectedNode.node_key].results" :key="r.seq" :class="{bad:!r.ok}" :title="r.summary">{{actionNames[r.name]||r.name}} {{r.ok?'✓':'失败'}}</span>
            </div>
            <div v-if="activity[selectedNode.node_key].retries">本节点已重试 {{activity[selectedNode.node_key].retries}} 次</div>
          </section>
          <div v-if="selectedNode" class="node-desc">{{ NODE_META[selectedNode.node_key]?.desc }}</div>
          <div class="node-body markdown" v-html="md.render(liveText[selectedNode?.node_key] || '')" />
          <div v-if="!liveText[selectedNode?.node_key]" class="typing">该节点还没有输出</div>
        </div>

        <div v-show="rightTab === 'compare'" class="tab-body">
          <template v-if="reviewJson?.comparison?.length">
            <div v-if="reviewJson?.engine==='qualitative'" class="note">本次仅提供定性建议，未形成仿真排名。</div><div v-else style="font-size:12px;color:#996019;margin-bottom:9px">合成走廊情景推演，改善率不代表实际治理收益。历史任务请核实数据来源与实验条件。</div><div class="compare-head">
              <el-button size="small" @click="ask('解释当前治理方案的局限',true)">助手解读</el-button> <b v-if="warning" class="bad">{{warning}}</b><span v-else>推荐方案：<b>{{ reviewJson.recommended }}</b></span>
              <div style="margin-top:10px"><el-button v-if="reviewJson.replay_id" type="primary" size="small" @click="$router.push({path:'/replay',query:{id:reviewJson.replay_id,task:taskId}})">回放本次仿真</el-button>
              <span v-else>此任务没有逐帧数据。<router-link to="/replay">查看独立教学案例</router-link></span></div>
            </div>
            <div class="cmp-wrap">
            <table class="cmp" :class="{ wide: hasAnalytic }">
              <thead>
                <tr>
                  <th>方案</th><th>行程时间<br>(分)</th><th>车速<br>(km/h)</th><th>延误<br>(分)</th><th>改善</th>
                  <th v-if="hasAnalytic" class="sub-col">解析模型<br>对照</th><th>成本</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="reviewJson.baseline" class="base">
                  <td>现状</td>
                  <td>{{ reviewJson.baseline.travel_time_min ?? reviewJson.baseline['行程时间min'] ?? "—" }}</td>
                  <td>{{ reviewJson.baseline.speed_kmh ?? reviewJson.baseline['平均车速km/h'] ?? "—" }}</td>
                  <td>{{ reviewJson.baseline.delay_min ?? reviewJson.baseline['延误min/车'] ?? "—" }}</td>
                  <td>—</td><td v-if="hasAnalytic">—</td><td>—</td>
                </tr>
                <tr v-for="c in reviewJson.comparison" :key="c.scheme" :class="{ pick: !warning && c.scheme === reviewJson.recommended }">
                  <td>
                    {{ c.scheme }}
                    <div v-if="c.unmapped?.length" class="unmodeled">未建模：{{ c.unmapped.join("、") }}</div>
                  </td>
                  <td>{{ c.travel_time_min ?? "—" }}</td>
                  <td>{{ c.speed_kmh ?? "—" }}</td>
                  <td>{{ c.delay_min ?? "—" }}</td>
                  <td :class="{ good: c.improvement_pct > 0, err: c.improvement_pct < 0 }">{{ c.improvement_pct != null ? `${c.improvement_pct}%` : "—" }}</td>
                  <td v-if="hasAnalytic" class="sub-col">{{ c.analytic_improvement_pct != null ? `${c.analytic_improvement_pct}%` : "—" }}</td>
                  <td>{{ c.cost ?? "—" }}</td>
                </tr>
              </tbody>
            </table>
            </div>
            <div class="note"><b>评估走廊：</b>{{ reviewJson.corridor?.name }}，{{ reviewJson.corridor?.length_km ?? "—" }} 公里，基准车速 {{ reviewJson.corridor?.observed_speed_kmh ?? "—" }} km/h</div>
            <div v-if="reviewJson.engine || reviewJson.calibration" class="note">
              <b>评估引擎：</b>
              <span class="engine" :class="reviewJson.engine">{{ engineLabel(reviewJson.engine) }}</span>
              <template v-if="reviewJson.calibration"> · 标定：{{ reviewJson.calibration }}</template>
            </div>
            <div class="note"><b>推荐理由：</b>{{ reviewJson.reason }}</div>
            <div class="note warn"><b>口径与局限：</b>{{ reviewJson.caveat }}</div>
          </template>
          <div v-else-if="reviewJson?.engine==='qualitative'" class="scheme">
            <div class="scheme-name">定性评审 · 未进行定量对比</div>
            <p>{{reviewJson.caveat}}</p><div class="markdown" v-html="md.render(reviewJson.reason || '')" />
          </div>
          <div v-else class="typing">方案评审节点完成后，这里显示前后对比</div>
          <template v-if="planJson?.schemes?.length">
            <div class="sub-title">方案构成</div>
            <div v-for="s in planJson.schemes" :key="s.name" class="scheme">
              <div class="scheme-name">{{ s.name }} <em>{{ s.target }}</em></div>
              <div v-for="(m, k) in s.measures" :key="k" class="measure">
                {{ m.type }} · 成本 {{ m.cost }} · {{ m.period }}
                <span v-if="m.capacity_gain_pct">· 通行能力 +{{ m.capacity_gain_pct }}%</span>
                <span v-if="m.demand_shift_pct">· 需求转移 {{ m.demand_shift_pct }}%</span>
              </div>
            </div>
          </template>
        </div>

        <div v-show="rightTab === 'report'" class="tab-body">
          <template v-if="taskResult">
            <div v-if="reviewJson?.engine==='qualitative'" class="note">本次仅提供定性建议，未形成仿真排名。</div><div v-else style="font-size:12px;color:#996019;margin-bottom:9px">合成走廊情景推演，改善率不代表实际治理收益。历史任务请核实数据来源与实验条件。</div><div class="compare-head"><el-button size="small" @click="ask('解释当前治理方案的局限',true)">助手解读</el-button> <span v-if="taskResult.recommended">推荐方案：<b>{{ taskResult.recommended }}</b></span></div>
            <div v-if="taskResult.reports?.length" class="dl-row">
              <a v-for="file in taskResult.reports" :key="file.name" class="dl-btn" :href="'/api/reports/' + encodeURIComponent(file.name)" target="_blank">
                下载 {{ file.label }}
              </a>
            </div>
            <div v-if="reportMd" class="markdown report-body" v-html="md.render(reportMd)" />
            <template v-else>
              <div class="note" style="margin-top:10px">报告全文请通过上方按钮下载；报告节点的回复：</div>
              <div class="markdown report-body" v-html="md.render(liveText.report || '')" />
            </template>
          </template>
          <div v-else class="typing">报告生成后，这里提供 Word / Markdown 下载</div>
        </div>
      </section>
    </div>
  </template>
  </div>
</template>

<style scoped>
/* 作为可滚动页面：子元素保持各自高度，超出时整页滚动 */
.wf { display: flex; flex-direction: column; gap: 12px; padding-bottom: 8px; }
.wf > * { flex-shrink: 0; }

.wf-top { display: flex; align-items: center; gap: 16px; padding: 14px 20px; }
.wf-title { flex: 1; min-width: 0; }
.wf-title .t1 { font-size: 17px; font-weight: 700; color: var(--navy); }
.wf-title .t2 { font-size: 12px; color: var(--text-sub); margin-top: 4px; }
.hist { float: left; font-size: 13px; }
.hist-status { float: right; font-size: 11px; color: var(--text-sub); }
.hist-status.running { color: var(--accent-deep); }
.hist-status.done { color: var(--c-smooth); }
.hist-status.failed { color: var(--c-serious); }

.wf-goal { display: flex; flex-direction:column; gap: 2px; align-items: stretch; padding: 12px; }
.goal-row { display: flex; gap: 14px; align-items: stretch; }
.goal-actions { flex-shrink: 0; display: flex; gap: 10px; align-items: center; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-top: 8px; }
.chips-label { font-size: 12px; color: var(--text-sub); }
.chip {
  font-size: 11px; color: var(--navy-soft); cursor: pointer;
  border: 1px solid rgba(22, 64, 124, 0.2); border-radius: 999px; padding: 2px 9px;
}
.chip:hover { border-color: var(--accent); color: var(--accent-deep); }

.wf-dag {
  display: flex; align-items: center; gap: 0; padding: 18px 16px; overflow-x: auto;
  background: #fff;
  border-radius: var(--radius-lg); box-shadow: var(--card-shadow);
}
.dag-node {
  flex: 1 0 96px; min-width: 96px; padding: 10px 6px; text-align: center; cursor: pointer;
  border-radius: 14px; border: 1px solid rgba(138, 170, 220, 0.25);
  background: rgba(255, 255, 255, 0.05); color: var(--navy);
  transition: all 0.25s ease; animation: rise 0.5s ease both;
}
@keyframes rise { from { opacity: 0; transform: translateY(10px); } }
.dag-node:hover { background: rgba(255, 255, 255, 0.1); }
.dag-node.picked { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent) inset; }
.dag-icon { font-size: 12px; color: #08796e; font-weight: 700; line-height: 1.2; filter: grayscale(0.2); }
.dag-node.pending { opacity: 0.55; }
.dag-node.pending .dag-icon { filter: grayscale(1); }
.dag-node.running {
  border-color: rgba(240, 145, 58, 0.9);
  background: rgba(240, 145, 58, 0.14);
  box-shadow: 0 0 18px rgba(240, 145, 58, 0.45);
  animation: rise 0.5s ease both, breathe 1.6s ease-in-out infinite;
}
@keyframes breathe { 50% { box-shadow: 0 0 30px rgba(240, 145, 58, 0.75); } }
.dag-node.done { border-color: rgba(52, 169, 123, 0.7); background: rgba(52, 169, 123, 0.12); }
.dag-node.failed { border-color: #d64545; background: rgba(214, 69, 69, 0.18); }
.dag-title { font-size: 13px; font-weight: 700; margin-top: 4px; }
.dag-status { font-size: 11px; opacity: 0.85; margin-top: 2px; display: flex; justify-content: center; align-items: center; gap: 5px; }
.dag-status em { font-style: normal; opacity: 0.75; }
.spin {
  width: 10px; height: 10px; border-radius: 50%;
  border: 2px solid rgba(240, 145, 58, 0.3); border-top-color: var(--accent);
  animation: rot 0.8s linear infinite;
}
@keyframes rot { to { transform: rotate(360deg); } }

.dag-edge { position: relative; flex: 0 0 12px; height: 2px; margin: 0 4px; background: rgba(138, 170, 220, 0.3); }
.dag-edge i {
  position: absolute; top: -2px; left: 0; width: 6px; height: 6px; border-radius: 50%;
  background: var(--accent); opacity: 0; box-shadow: 0 0 8px var(--accent);
}
.dag-edge.flowing i { animation: flow 1.35s linear infinite; }
@keyframes flow { 0% { left: 0; opacity: 0; } 20% { opacity: 1; } 100% { left: 18px; opacity: 0; } }

.wf-empty { padding: 56px 24px; text-align: center; }
.empty-text .e2 {margin: 8px auto; color: var(--text-sub);}
.task-caption {font-size:14px; line-height:1.6; overflow-wrap:anywhere}
.task-caption b {color:#08796e; margin-right:12px}
.wf-out {order:-1}
.empty-text .e1 { font-size: 18px; font-weight: 700; }
.empty-text .e2 { font-size: 13px; line-height: 1.7; max-width: 720px; opacity: 0.85; }

.wf-body { display: grid; grid-template-columns: minmax(0, 1.9fr) minmax(280px, 1fr); gap: 12px; min-height: 440px; }
.wf-body > * { min-width: 0; } /* 栅格子项不被宽内容撑开 */
.wf-feed, .wf-out { display: flex; flex-direction: column; height: clamp(440px, 55vh, 850px); padding: 14px 16px; }
.pane-title { display: flex; justify-content: space-between; align-items: center; font-size: 13px; font-weight: 700; color: var(--navy); }
.pane-title .hint { font-weight: 400; font-size: 12px; color: var(--text-sub); }

.live {
  flex: 0 0 150px; overflow-y: auto; margin-top: 8px; padding: 10px 12px;
  background: rgba(255, 255, 255, 0.6); border-radius: 12px; font-size: 13px;
}
.feed { flex: 1; min-height: 120px; overflow-y: auto; margin-top: 8px; }
.feed-row {
  display: flex; align-items: center; gap: 8px; padding: 5px 0; font-size: 12.5px;
  border-bottom: 1px dashed rgba(22, 64, 124, 0.1); animation: rise 0.3s ease both;
}
.tag {
  flex-shrink: 0; font-size: 11px; font-weight: 600; border-radius: 6px; padding: 2px 8px;
  background: rgba(22, 64, 124, 0.08); color: var(--navy);
}
.tag.tool { background: rgba(43, 90, 168, 0.12); }
.tag.ok { background: rgba(52, 169, 123, 0.14); color: var(--c-smooth); }
.tag.fail { background: rgba(214, 69, 69, 0.14); color: var(--c-serious); }
.tag.intel { background: rgba(240, 145, 58, 0.16); color: var(--accent-deep); }
.tag.report { background: rgba(43, 90, 168, 0.16); }
.tag.retry { background: rgba(240, 180, 41, 0.2); color: #9a6a00; }
.txt { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.txt.err { color: var(--c-serious); white-space: normal; }
.args { flex: 1; min-width: 0; font-size: 11px; color: var(--text-sub); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.meta, .summary { font-size: 11px; color: var(--text-sub); white-space: nowrap; }
.summary { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.dl { font-size: 12px; color: var(--navy-soft); }
.typing { color: var(--text-sub); font-size: 12.5px; padding: 10px 4px; animation: pulse 1.2s infinite; }
.last-action { display: block; margin-top: 6px; font-size: 11.5px; animation: none; opacity: 0.85; word-break: break-all; }
@keyframes pulse { 50% { opacity: 0.45; } }

.tabs { display: flex; gap: 4px; border-bottom: 1px solid rgba(22, 64, 124, 0.12); }
.tab {
  padding: 7px 14px; font-size: 13px; cursor: pointer; color: var(--text-sub);
  border-bottom: 2px solid transparent; margin-bottom: -1px;
}
.tab.on { color: var(--navy); font-weight: 700; border-bottom-color: var(--accent); }
.tab-body { flex: 1; min-height: 0; min-width: 0; overflow-y: auto; overflow-x: auto; padding-top: 10px; }
.node-head { display: flex; justify-content: space-between; align-items: center; }
.node-name { font-size: 15px; font-weight: 700; color: var(--navy); }
.node-state { font-size: 11px; border-radius: 999px; padding: 2px 10px; background: rgba(22, 64, 124, 0.08); }
.node-state.running { background: rgba(240, 145, 58, 0.16); color: var(--accent-deep); }
.node-state.done { background: rgba(52, 169, 123, 0.14); color: var(--c-smooth); }
.node-state.failed { background: rgba(214, 69, 69, 0.14); color: var(--c-serious); }
.node-desc { font-size: 12px; color: var(--text-sub); margin: 2px 0 8px; }
.node-body { font-size: 13px; }

.compare-head { font-size: 14px; color: var(--text-main); margin-bottom: 10px; }
.compare-head b { color: var(--accent-deep); }
/* 窄栏里的对比表：数字列不折行，放不下时整表横向滚动，方案名在首列内换行 */
.cmp-wrap { overflow-x: auto; }
.cmp { width: 100%; border-collapse: collapse; font-size: 12px; }
.cmp th, .cmp td { border: 1px solid rgba(22, 64, 124, 0.15); padding: 6px 5px; text-align: center; vertical-align: top; }
.cmp th:first-child { width: 32%; }
.cmp th,.cmp td:not(:first-child):not(:last-child) { white-space: nowrap; }
.cmp td:last-child {min-width:60px;max-width:125px;overflow-wrap:anywhere}
.cmp td:first-child { word-break: break-word; }
.cmp th { background: rgba(22, 64, 124, 0.06); color: var(--navy); font-size: 11.5px; line-height: 1.4; }
.cmp tr.base td { color: var(--text-sub); }
.cmp tr.pick td { background: #e9f7f4; font-weight: 600; }
.good { color: var(--c-smooth); }
.sub-col { color: var(--text-sub); font-size: 11.5px; }
.unmodeled { font-size: 11px; font-weight: 400; color: var(--text-sub); margin-top: 2px; }
.engine { display: inline-block; font-size: 11.5px; font-weight: 600; padding: 1px 8px; border-radius: 10px; background: rgba(43, 90, 168, 0.1); color: var(--navy); }
.engine.sumo { background: rgba(52, 169, 123, 0.14); color: var(--c-smooth); }
.note { font-size: 12.5px; line-height: 1.7; margin-top: 8px; }
.note.warn { color: var(--accent-deep); }
.sub-title { font-size: 13px; font-weight: 700; color: var(--navy); margin: 14px 0 6px; }
.scheme { padding: 8px 12px; border-left: 3px solid var(--navy-soft); background: rgba(255, 255, 255, 0.55); border-radius: 0 10px 10px 0; margin-bottom: 6px; }
.scheme-name { font-size: 13px; font-weight: 600; }
.scheme-name em { font-style: normal; font-size: 11px; color: var(--text-sub); margin-left: 6px; }
.measure { font-size: 12px; color: var(--text-sub); line-height: 1.7; }
.dl-row { display: flex; gap: 10px; flex-wrap: wrap; }
.dl-btn {
  font-size: 13px; font-weight: 600; color: #fff; text-decoration: none; border-radius: 10px; padding: 8px 16px;
  background: linear-gradient(135deg, var(--accent), var(--accent-deep));
}
.dl-btn:hover { filter: brightness(1.08); }
.report-body { font-size: 13px; }

.markdown :deep(p) { margin: 6px 0; }
.markdown :deep(h1), .markdown :deep(h2), .markdown :deep(h3) { font-size: 15px; margin: 12px 0 6px; }
.markdown :deep(table) { border-collapse: collapse; margin: 8px 0; font-size: 12.5px; }
.markdown :deep(th), .markdown :deep(td) { border: 1px solid rgba(22, 64, 124, 0.18); padding: 4px 8px; }
.markdown :deep(code) { background: rgba(22, 64, 124, 0.07); padding: 1px 5px; border-radius: 5px; font-size: 12px; }
.markdown :deep(pre) { background: var(--navy-deep); color: #d8e6f9; padding: 10px; border-radius: 10px; overflow-x: auto; }
.markdown :deep(pre code) { background: transparent; color: inherit; }
.markdown :deep(ul), .markdown :deep(ol) { padding-left: 20px; }
@media (max-width:1050px){.wf-body {grid-template-columns:100%}.wf-top,.goal-row{flex-wrap:wrap}.wf-feed{height:280px}}
.counts{font-size:11px;margin-top:5px;color:#4d716e}
.bad{color:#b4422e!important}
.handoff{padding:12px 15px;background:#f0f7f7;font-size:12px;line-height:2.2;margin:8px 0;border-radius:8px}
.handoff button,.handoff span,.scope{border:0;border-radius:4px;background:white;color:#08695f;padding:4px 7px;margin:2px}
.scope{font-size:12px;background:#ecf5f4}.dag-edge:after{content:"";position:absolute;right:0;top:-3px;width:6px;height:6px;transform:rotate(45deg);border-top:1.5px solid #648e93;border-right:1.5px solid #648e93}
</style>
<style scoped>
.controlbar{position:sticky;top:0;z-index:6;display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:14px 18px;background:linear-gradient(110deg,#082847,#105586);color:#fff;border-radius:12px;box-shadow:0 5px 18px #06274e33}
.controlbar>div{flex:1;min-width:230px}.controlbar b{font-size:16px;margin-right:10px}.controlbar span,.controlbar small{color:#caecff;font-size:13px}.controlbar small{display:block;margin-top:4px}.controlbar .el-button{margin:0}
.retryline{display:grid;gap:4px}.retryline button,.tag.retry{color:#794309;background:#fff3d7;border:1px solid #f0d899;padding:9px 13px;border-radius:9px;text-align:left}
.modeHelp{font-size:13px;margin:8px 2px 0;color:#536c87}.assessment{border-left:4px solid #09888e;background:#ecf9fb;padding:12px 16px;line-height:1.85;margin-top:9px;border-radius:8px}.assessment b{font-size:16px;color:#075961}.assessment span{font-size:12px;color:#4d6977}
.goal-actions{flex-wrap:wrap;gap:8px}.goal-actions button{margin:0}.wf .feed-row{white-space:normal;overflow-wrap:anywhere}.wf .feed-row .summary,.wf .feed-row .meta{white-space:pre-wrap;max-height:none;overflow:visible}
@container main (max-width:950px){.wf .wf-body{grid-template-columns:1fr}.wf .goal-row,.wf .wf-top{flex-wrap:wrap}.wf .wf-feed{height:430px}.wf .wf-dag{overflow-x:auto}.wf .goal-actions button{font-size:13px;padding:8px 12px}}
</style>
