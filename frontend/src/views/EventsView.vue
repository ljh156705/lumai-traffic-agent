<script setup lang="ts">
import {desk,ask} from "../desk";
import { computed, watch, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { Search,Refresh,Document,Location,Clock,ArrowRight,ArrowDown,Back,MagicStick,Aim,Tools,Warning,Stopwatch,Flag,Remove,Link,Calendar } from "@element-plus/icons-vue";
import MarkdownIt from "markdown-it";
import { api } from "../api";

const md = new MarkdownIt({ breaks: true });

const events = ref<any[]>([]);
const briefings = ref<any[]>([]);
const filter = ref("全部");
const area = ref("");
const busy = ref("");
const showBrief=ref(false)
const collect=ref(false)
const expanded=ref<number|null>(null)
const list=ref<HTMLElement>()
const validity=ref("")
const loading=ref(true)
const error=ref(false)
const validities=computed(()=>Array.from(new Set(events.value.map(e=>e.validity).filter(Boolean))))
function viewReports(){showBrief.value=true}
const icons:Record<string,any>={施工:Tools,管制:Remove,大型活动:Flag,事故:Warning,突发事件:Stopwatch}
function analyse(){
  ask("核查"+keyword.value.trim()+(filter.value==="全部"?"交通":filter.value)+"事件的时效与依据",true)
}
function reset(){keyword.value="";filter.value="全部";validity.value=""}
function target(){area.value=keyword.value.trim();collect.value=true}
function time(e:any){
  const format=(s:string)=>s?.replace(/ 00:00$/,"")
  return [format(e.start_time),format(e.end_time)].filter(Boolean).join(" 至 ")
}

const TYPE_STYLE: Record<string, string> = {
  施工: "#b9770e", 管制: "#c0392b", 事故: "#d35400", 大型活动: "#2b5aa8", 突发事件: "#6c3483", 其他: "#5c6e92",
};
const typeStyle = (t: string) => TYPE_STYLE[t] || TYPE_STYLE["其他"];

const types = computed(() => {
  const count: Record<string, number> = {};
  for (const e of events.value) count[e.etype] = (count[e.etype] || 0) + 1;
  return ["全部", ...Object.keys(count)];
});
const keyword = ref(desk.eventArea);watch(()=>desk.revision,()=>{keyword.value=desk.eventArea;filter.value="全部";validity.value="";load()});
const matching = computed(() =>
  events.value.filter(e => (!validity.value||e.validity===validity.value) && [e.area,e.title,e.summary,e.start_time,e.end_time,e.created_at].join(" ").includes(keyword.value.trim())),
);
const shown=computed(()=>matching.value.filter(e=>filter.value==="全部"||e.etype===filter.value))
const byType = (t:string)=>matching.value.filter(e=>t==="全部"||e.etype===t).length
watch([filter,keyword,validity],()=>{expanded.value=null;if(list.value)list.value.scrollTop=0})
let ticket=0

async function load() {
  const id=++ticket
  try{
    const [items,reports]=await Promise.all([api("/events"),api("/briefings")])
    if(ticket!==id)return
    events.value=items;briefings.value=reports;error.value=false
  } catch {if(ticket===id)error.value=true}
  finally {if(ticket===id)loading.value=false}
}

async function run(kind: "patrol" | "collect") {
  if (busy.value) return;
  busy.value = kind;
  try {
    if(kind==="collect")collect.value=false
    if (kind === "patrol") {
      const r = await api("/patrol/run", { method: "POST" });
      ElMessage.success(`巡检完成：新增有效事件 ${r.valid_events ?? r.new_events} 条，待核实线索 ${r.clue_events ?? 0} 条，值守简报已生成`);
    } else {
      const r = await api("/events/collect", { method: "POST", body: JSON.stringify({ area: area.value.trim() }) });
      ElMessage.success(`采集完成：新增 ${r["新增事件"]} 条，有效期内 ${r["其中有效期内"] ?? 0} 条，时间待核实 ${r["其中时间待核实"] ?? 0} 条`);
    }
    await load();
  } catch (err: any) {
    ElMessage.error(`执行失败：${err.message}`);
  } finally {
    busy.value = "";
  }
}

onMounted(load);
</script>

<template>
 <div class="page watch">
  <header class="summary">
   <svg class="map" viewBox="0 0 520 100" aria-hidden="true">
    <defs><pattern id="blocks" width="74" height="43" patternTransform="rotate(-24)" patternUnits="userSpaceOnUse"><path d="M0 0H74V43H0Z M24 0V43M24 23H74" fill="none" stroke="#97d7ff" opacity=".25"/></pattern></defs>
    <rect width="520" height="100" fill="url(#blocks)"/>
    <path d="M22 108L252 6Q287 -7 311 17L430 120M119 -4L168 57Q193 85 245 66L408 0" fill="none" stroke="#75caff" stroke-width="4" opacity=".42"/>
    <path d="M48 94L157 48Q196 30 228 53T283 55L378 13" stroke="#60e3ff" fill="none" stroke-width="2.5"/>
    <circle cx="160" cy="47" r="4" fill="#b4f9ff"/><circle cx="281" cy="56" r="13" fill="#68eeff44"/><circle cx="281" cy="56" r="5" stroke="white" stroke-width="2" fill="#00dbee"/>
    <path d="M281 49Q259 28 281 23Q303 28 281 49" fill="#ffbd69"/><circle cx="281" cy="33" r="4" fill="#124772"/>
   </svg>
   <div class="lead">
    <div class="title"><router-link to="/" aria-label="返回路网监测"><el-icon><Back/></el-icon></router-link><h1>交通事件</h1><span>北京</span></div>
    <div class="counts"><b>{{events.length}}</b> 条事件 <span v-for="v in validities" :key="v">{{v}} <b>{{events.filter(e=>e.validity===v).length}}</b></span></div>
   </div>
   <button class="report" @click="viewReports"><el-icon><Document/></el-icon><span>值守简报<small>{{briefings[0]?.created_at?.slice(5,16)||'暂无简报'}}{{briefings.length?' · 新增 '+briefings[0].n_events+' 条':''}}</small></span><el-icon><ArrowRight/></el-icon></button>
  </header>
  <section class="board">
   <div class="controls">
    <el-input v-model="keyword" :prefix-icon="Search" clearable placeholder="搜索道路、区域、关键词或日期" aria-label="搜索已入库事件"/>
    <el-select v-model="validity" aria-label="事件时效" placeholder="全部时效" clearable><el-option label="全部时效" value=""/><el-option v-for="v in validities" :key="v" :value="v"/></el-select>
    <div class="actions">
     <el-button :icon="MagicStick" class="ai" :disabled="desk.sending" @click="analyse">助手核查</el-button>
     <el-button :icon="Aim" :loading="busy==='collect'" :disabled="!!busy" @click="target">定向采集</el-button>
     <el-button type="primary" :icon="Refresh" :loading="busy==='patrol'" :disabled="!!busy" @click="run('patrol')">立即巡检</el-button>
    </div>
   </div>
   <nav class="types" aria-label="事件类型"><button v-for="t in types" :key="t" :aria-pressed="filter===t" @click="filter=t">{{t}} <em>{{byType(t)}}</em></button></nav>
   <div ref="list" class="feed" v-loading="loading">
    <div v-if="error" class="empty">事件更新失败 <el-button link type="primary" @click="load">重试</el-button></div>
    <article v-for="e in shown" :key="e.id" :class="{selected:expanded===e.id}" :style="{'--tone':typeStyle(e.etype)}">
     <div class="symbol"><el-icon><component :is="icons[e.etype]||Flag"/></el-icon></div>
     <div class="body">
      <button class="subject" :aria-expanded="expanded===e.id" @click="expanded=expanded===e.id?null:e.id">
       <span class="kind">{{e.etype}}</span><b>{{e.title}}</b>
       <span class="valid" :class="{active:e.validity==='有效期内'}">{{e.validity}}</span>
       <el-icon><ArrowDown/></el-icon>
      </button>
      <div class="details"><span v-if="e.area"><el-icon><Location/></el-icon>{{e.area}}</span><span v-if="time(e)"><el-icon><Calendar/></el-icon>{{time(e)}}</span></div>
      <p v-if="e.summary" @click="expanded=expanded===e.id?null:e.id">{{e.summary}}</p>
      <div class="foot">
       <span v-if="expanded===e.id"><el-icon><Clock/></el-icon>入库 {{e.created_at}}</span>
       <span>置信度 {{Math.round((e.confidence||0)*100)}}%</span>
       <a v-if="e.source_url" :href="e.source_url" target="_blank" rel="noopener"><el-icon><Link/></el-icon>查看来源</a>
       <router-link class="impact" :to="{path:'/workflow',query:{goal:'核实事件对交通的影响并给出治理建议：'+e.title}}">研判影响 <el-icon><ArrowRight/></el-icon></router-link>
      </div>
     </div>
    </article>
    <div v-if="!loading&&!error&&!shown.length" class="empty">没有符合条件的事件 <el-button type="primary" link @click="reset">清空筛选</el-button></div>
   </div>
  </section>
  <el-dialog v-model="showBrief" title="值守简报" width="min(640px,92vw)" top="9vh" append-to-body>
   <div class="reports"><details v-for="(b,i) in briefings" :key="b.batch_id" :open="i===0"><summary>{{b.created_at?.slice(0,16)}}　新增 {{b.n_events}} 条</summary><div v-html="md.render(b.content_md||'')"/></details>
    <div v-if="!briefings.length">暂无简报，点击「立即巡检」生成</div>
   </div>
  </el-dialog>
  <el-dialog v-model="collect" title="定向采集" width="min(430px,92vw)" append-to-body>
   <el-input v-model="area" placeholder="输入区域或道路，如西城区" clearable @keydown.enter="run('collect')"/>
   <template #footer><el-button @click="collect=false">取消</el-button><el-button type="primary" :disabled="!!busy" @click="run('collect')">开始采集</el-button></template>
  </el-dialog>
 </div>
</template>
<style scoped>
:global(.main:has(.watch)){padding-bottom:14px}
.watch,.board{display:flex;flex-direction:column;min-height:0;overflow:hidden}
.watch{gap:10px}
.summary,.title,.counts,.report,.controls,.types,.actions,.subject,.foot,.details,.details span,.foot a,.foot span{display:flex;align-items:center;gap:10px}
.summary{position:relative;isolation:isolate;flex:none;justify-content:space-between;color:white;background:linear-gradient(115deg,#0c2849,#104f80 62%,#096c95);border-radius:13px;padding:14px 22px}
.map{position:absolute;z-index:-1;right:8%;height:100%;mask-image:linear-gradient(90deg,transparent,black 45%,black 70%,transparent)}
.title a,.symbol{display:grid;place-items:center;border-radius:9px}
.title a{color:white;width:27px;height:27px;background:#ffffff19}
.title h1{margin:0;font-size:21px;letter-spacing:1px}
.title span{font-size:12px;color:#9de8ff;border-left:1px solid #ffffff42;padding-left:11px}
.counts{font-size:12px;color:#c4ddf4;margin-top:5px;gap:4px}
.counts span{margin-left:14px}.counts b{color:white;font-size:14px}
.report{color:white;background:#092a4c66;border:1px solid #ffffff42;padding:8px 14px;border-radius:10px;text-align:left;gap:14px}
.report:hover,.title a:hover{background:#ffffff25}.report small{display:block;color:#cef3ff;margin-top:2px}.report>.el-icon:first-child{font-size:21px;color:#8debff}
.board{flex:1;background:white;border:1px solid #dce5ef;border-radius:13px}
.controls{padding:14px 18px 5px}.controls .el-input{flex:1;min-width:110px;max-width:490px}.controls .el-select{width:116px}
.actions{margin-left:auto;gap:7px}.actions button{margin:0;padding:0 12px;font-size:13px}.actions .ai{background:#f0f6ff;color:#165fae;border-color:#d3e5fb}
.types{gap:clamp(14px,2.3cqw,32px);padding:0 20px;overflow-x:auto;flex:none;border-bottom:1px solid #dfebf5}
.types button,.subject{border:0;background:none;padding:0;text-align:left;color:inherit}
.types button{border-bottom:3px solid transparent;padding:10px 0;color:#536a82;font-size:13px;white-space:nowrap}
.types em{font:12px 'Segoe UI',sans-serif;background:#f0f4f8;border-radius:6px;padding:1px 6px;margin-left:2px}
.types [aria-pressed=true]{font-weight:700;color:#0964bb;border-color:currentColor}
.types [aria-pressed=true] em{background:#e0f0ff}
.feed{overflow:auto;scrollbar-width:thin;flex:1}
article{display:flex;gap:14px;padding:16px 21px;border-bottom:1px solid #e6edf5;transition:background .18s}
article:hover,.selected{background:#f6faff}
.symbol,.kind{color:var(--tone);background:color-mix(in srgb,var(--tone) 10%,white)}
.symbol{width:38px;height:38px;font-size:19px;flex:none}
.kind{font-size:12px;font-weight:600;padding:2px 7px;border-radius:5px;flex:none}
.body{min-width:0;flex:1}
.subject{width:100%;font-size:15px;color:#142f4f}
.subject:hover,.types button:hover{color:#0a67bc}
.subject b{overflow-wrap:anywhere}
.subject .el-icon{font-size:13px;color:#527292;transition:transform .2s}.selected .subject .el-icon{transform:rotate(180deg)}
.valid{margin-left:auto;font-size:12px;color:#916115;white-space:nowrap}.valid.active{color:#078168}
.valid:before{content:'';display:inline-block;width:6px;height:6px;background:currentColor;border-radius:50%;margin-right:6px;vertical-align:2px}
.details,.foot{font-size:12px;color:#60768c;flex-wrap:wrap;gap:5px 18px;margin-top:7px}
.details span,.foot a,.foot span{gap:5px}.details .el-icon{flex:none}
.body p{margin:7px 0 0;font-size:13px;color:#415a73;line-height:1.65;cursor:pointer;overflow-wrap:anywhere}
article:not(.selected) p{white-space:nowrap;text-overflow:ellipsis;overflow:hidden}
.foot a{text-decoration:none}.foot a:hover{text-decoration:underline}
.impact{margin-left:auto;font-weight:600}
.reports{max-height:65vh;overflow:auto;line-height:1.75;overflow-wrap:anywhere}.reports summary{cursor:pointer;padding:12px;color:#134e82;font-weight:600;background:#eef6ff;border-radius:8px;margin:5px 0}.empty{padding:36px;text-align:center;color:#647991}
@container main (max-width:780px){
 .controls{flex-wrap:wrap;padding:10px 12px 0}.controls .el-input{max-width:none}.actions{width:100%}.actions button{flex:1;padding:0 6px}
 .symbol{display:none}article{padding:12px}.summary{padding:10px 14px}.types{padding:0 12px}.subject{font-size:14px}
}
@container main (max-width:520px){
 .report small,.report>.el-icon:last-child,.map{display:none}.report{gap:5px;padding:6px;font-size:12px}.counts span{margin-left:4px}.counts{font-size:11px}.counts b{font-size:12px}
 .title h1{font-size:17px}.subject{flex-wrap:wrap;gap:6px}.subject b{order:3;width:100%}.foot{gap:6px}.actions button{font-size:12px}
}
@media(max-height:620px),(max-width:950px){.watch{overflow:auto}.board,.feed{flex:none;overflow:visible}}
</style>
