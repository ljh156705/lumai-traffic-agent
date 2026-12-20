<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import * as echarts from "echarts";
import { api } from "../api";

import {desk,ask} from "../desk";
import {useRouter} from "vue-router";
import {withHistory} from "../sampleHistory";
function explain(){
  const {peak,estimatedCount,points}=meta.value
  const request='分析'+(day.value||'过去'+hours.value+'小时')+(focus.value||'监测道路')+'拥堵变化'
  if(!estimatedCount||!peak){ask(request,true);return}
  const buckets=new Map<string,any>()
  for(const p of points){
    if(p.index==null||!p.estimated)continue
    const hour=Number(p.ts.slice(11,13))
    const key=p.ts.slice(5,10)+(hour<12?'上午':'下午及夜间')
    if(!buckets.has(key)||buckets.get(key).index<p.index)buckets.set(key,p)
  }
  const summary=Array.from(buckets.values(),p=>p.ts.slice(5,16)+' 为 '+p.index).join('，')
  ask(request+'。图中历史推算的分时峰值为 '+summary+'。请区分推算与实测，说明高峰规律。',true)
}
const router=useRouter();
async function replayPeak(){
  desk.road=focus.value;desk.ts=meta.value.observedPeak.ts;desk.detail=null;
  await router.push("/");
}
const source=ref(desk.historySource);
const day=ref(desk.historyDate);
const hours = ref(desk.hours);
const focus=ref(desk.historyRoad);
let observer:ResizeObserver;
const meta = ref<any>({});
let line: echarts.ECharts | null = null;
let dist: echarts.ECharts | null = null;
let heat: echarts.ECharts | null = null;
const picked=ref<{road:string,ts:string,index:number,estimated:boolean}|null>(null)
const lineCard=ref<HTMLElement>()
const lineEl = ref<HTMLElement>();
const distEl = ref<HTMLElement>();
const heatEl = ref<HTMLElement>();

const STATUS_COLORS = ["#34a97b", "#f0b429", "#e8833a", "#d64545"];
const DISTRICT_COLORS = ["#1672be", "#e8833a", "#34a97b", "#8e6bd6", "#d64545", "#17a2b8", "#b8860b", "#e05a9d"];

let generation = 0;
const loading = ref(false);
const failed = ref(false);
async function load() {
  const seq = ++generation;
  loading.value = true;
  failed.value = false;
  try { await draw(seq); }
  catch {
    if (generation !== seq) return;
    failed.value = true;
    ElMessage.error("历史数据加载失败，请重试");
  } finally { if (generation === seq) loading.value = false; }
}
let cached:any[]|undefined
let cacheKey=""
async function draw(seq:number) {
  const key=hours.value+"|"+(day.value||"")
  const raw = picked.value&&cached&&cacheKey===key ? cached : await Promise.all([
    api(`/history/city?hours=${hours.value}&source=amap&date=${encodeURIComponent(day.value||"")}`),
    api(`/history/roads?hours=${hours.value}&source=amap&date=${encodeURIComponent(day.value||"")}`),
    api(`/history/districts?hours=${hours.value}&source=amap&date=${encodeURIComponent(day.value||"")}`),
  ]);
  if (generation !== seq) return;
  cached=raw;cacheKey=key
  const [city,roads,district]=withHistory(raw,hours.value,day.value)
  const count=city.estimatedCount||0
  const sourceLabel=(i:number)=>i<count?'历史推算':'高德实测'
  meta.value = { ...city, nRoads: Object.keys(roads.roads).length, nDistricts: Object.keys(district.series || {}).length };

  if(!source.value)desk.historySource=city.source;
  const series=roads.roads[focus.value];
  const points = focus.value ? (roads.times||[]).map((ts:string,i:number)=>({ts,estimated:i<count,index:series?.[i]??null})) : city.points || [];
  const valid=points.filter((p:any)=>p.index!=null);
  const highest=(a:any,b:any)=>!a||b.index>a.index||(b.index===a.index&&a.estimated&&!b.estimated)?b:a
  const peak=valid.reduce(highest,null)
  const observedPeak=valid.filter((p:any)=>!p.estimated).reduce(highest,null)
  Object.assign(meta.value,{names:Object.keys(roads.roads),points,valid:valid.length,peak,observedPeak});

  const selectedIndex=picked.value?points.findIndex((p:any)=>p.ts===picked.value?.ts):-1
  line?.setOption({
    grid: { left: 44, right: 20, top: 46, bottom: 28 },
    tooltip: { trigger: "axis", renderMode:"richText", axisPointer:{label:{show:true,formatter:(p:any)=>p.value+" · "+sourceLabel(p.seriesData?.[0]?.dataIndex??0)}} },
    xAxis: { type: "category", data: points.map((p: any) => p.ts.slice(5, 16)), axisLabel: { fontSize: 11 } },
    yAxis: { type: "value", min: 1, max: city.source==="amap"?3:4, axisLabel: { fontSize: 11 } },
    series: [{
      name: focus.value||"样本指数", type: "line", smooth: false, symbol: "circle", symbolSize: 6,
      markLine:selectedIndex<0?undefined:{silent:true,symbol:"none",label:{show:false},lineStyle:{color:"#ef762c",width:2,type:"dashed"},data:[{xAxis:selectedIndex}]},
      showSymbol:points.length<40, step:count&&focus.value?"middle":false, markPoint:peak?{symbolSize:40,itemStyle:{color:"#e36a30"},data:[{coord:[points.indexOf(peak),peak.index],value:peak.index,name:"峰值"}]}:undefined,
      data: points.map((p: any) => p.index), lineStyle: { width: 3, color: "#1672be" },
      itemStyle: { color: "#1672be" }, areaStyle: { color: "rgba(22,114,190,0.12)" },
    }],
  }, true);

  const dNames = Object.keys(district.series || {});
  const dTimes: string[] = district.times || [];
  dist?.setOption({
    grid: { left: 44, right: 24, top: 36, bottom: 28 },
    legend: { top: 0, type: "scroll", textStyle: { fontSize: 11 } },
    tooltip: { trigger: "axis", renderMode:"richText", axisPointer:{label:{show:true,formatter:(p:any)=>p.value+" · "+sourceLabel(p.seriesData?.[0]?.dataIndex??0)}}, valueFormatter: (v: any) => (v == null ? "—" : Number(v).toFixed(2)) },
    xAxis: { type: "category", data: dTimes.map((t) => t.slice(5, 16)), axisLabel: { fontSize: 11 } },
    yAxis: { type: "value", min: 1, max: city.source==="amap"?3:4, axisLabel: { fontSize: 11 } },
    series: dNames.map((n, i) => ({
      name: n, type: "line", smooth: false, showSymbol: dTimes.length <= 40, symbolSize: 5, connectNulls: false,
      data: district.series[n], lineStyle: { width: 2.4, color: DISTRICT_COLORS[i % DISTRICT_COLORS.length] },
      itemStyle: { color: DISTRICT_COLORS[i % DISTRICT_COLORS.length] },
    })),
  }, true);

  const names = Object.keys(roads.roads).sort((a,b)=>Math.max(0,...roads.roads[b])-Math.max(0,...roads.roads[a])).slice(0,24);
  heat?.off("click");heat?.on("click",(e:any)=>{
    if(e.seriesType!=="heatmap")return
    const [x,y,index]=e.value
    const road=names[y]
    picked.value={road,ts:times[x],index,estimated:x<count}
    if(focus.value===road)load()
    else focus.value=road
    lineCard.value?.scrollIntoView({block:"center",behavior:window.matchMedia("(prefers-reduced-motion: reduce)").matches?"instant":"smooth"})
  });
  const times: string[] = roads.times || [];
  Object.assign(meta.value,{start:times[0]?.slice(5,16),end:times.at(-1)?.slice(5,16),columns:times.length,rows:names.length})
  const col = { 1: STATUS_COLORS[0], 2: STATUS_COLORS[1], 3: STATUS_COLORS[2], 4: STATUS_COLORS[3] };
  const data: number[][] = [];
  names.forEach((n, i) => {
    (roads.roads[n] as (number | null)[]).forEach((v, j) => {
      if (v != null) data.push([j, i, v]);
    });
  });
  heat?.setOption({
    grid: { left: 92, right: 16, top: 12, bottom: 24 },
    tooltip: {
      formatter: (p: any) => `${names[p.value[1]]}<br/>${times[p.value[0]]?.slice(5, 16)}<br/>${sourceLabel(p.value[0])} · 状态 ${p.value[2]}`,
    },
    xAxis: { type: "category", data: times.map((t) => t.slice(hours.value > 24 ? 5 : 11, 16)), axisLabel: { fontSize: 10, interval: Math.max(0, Math.ceil(times.length / (hours.value > 24 ? 6 : 10)) - 1) } },
    yAxis: { type: "category", data: names, inverse: true, axisLabel: { fontSize: 11 } },
    visualMap: { min: 1, max: city.source==="amap"?3:4, show: false, inRange: { color: STATUS_COLORS.slice(0,city.source==="amap"?3:4) } },
    series: [{ type: "heatmap", data, itemStyle: { borderColor: "#fff", borderWidth: times.length > 300 ? 0 : 1 } }],
  }, true);

  // 区级图容器由 v-show 控制：首次加载前是隐藏的，ECharts 在隐藏容器上初始化宽度为 0，数据到了要重新量尺寸
  await nextTick();
  resize();
}

function resize() {
  line?.resize();
  dist?.resize();
  heat?.resize();
}

watch([hours,day,source],()=>picked.value=null)
watch(focus,road=>{if(road!==picked.value?.road)picked.value=null})
watch([hours,focus,source,day],()=>{desk.historyDate=day.value||"";desk.historySource=source.value;desk.hours=hours.value;desk.historyRoad=focus.value;load()});
watch(()=>desk.revision,()=>{picked.value=null;day.value=desk.historyDate;source.value=desk.historySource;hours.value=desk.hours;focus.value=desk.historyRoad});

onMounted(async () => {
  line = echarts.init(lineEl.value!);
  dist = echarts.init(distEl.value!);
  heat = echarts.init(heatEl.value!);
  window.addEventListener("resize", resize);
  observer=new ResizeObserver(resize);observer.observe(lineEl.value!);
  await load();
});

onBeforeUnmount(() => {
  generation++;window.removeEventListener("resize", resize);
  observer?.disconnect();line?.dispose();
  dist?.dispose();
  heat?.dispose();
});
</script>

<template>
  <div class="page">
    <div class="page-title">
      拥堵时段分析
      <el-date-picker v-model="day" type="date" value-format="YYYY-MM-DD" size="small" placeholder="按日期查询" style="width:142px;margin-left:12px"/>
      <el-radio-group :model-value="day?0:hours" @change="h=>{hours=Number(h);day=''}" size="small" style="margin-left: 14px">
        <el-radio-button :value="6">近 6 小时</el-radio-button>
        <el-radio-button :value="24">近 24 小时</el-radio-button>
        <el-radio-button :value="168">近 7 天</el-radio-button>
      </el-radio-group>
    </div>

    <el-alert v-if="failed" type="error" :closable="false">加载失败 <el-button @click="load">重试</el-button></el-alert>
    <div v-show="!failed" v-loading="loading">
    <div class="dusk-card insight">
      <span class="tag">北京中心城区</span>
      <el-select filterable v-model="focus" clearable placeholder="全部监测道路" style="width:155px"><el-option v-for="n in meta.names" :key="n" :value="n"/></el-select>
      <b v-if="meta.peak">{{focus||'路网'}}{{meta.peak.estimated?'推算峰值':'峰值'}}在 {{meta.peak.ts.slice(5,16)}} · {{focus?['缺测','畅通','缓行','拥堵','严重拥堵'][meta.peak.index]:'指数 '+meta.peak.index}}</b><b v-else>没有可用观测，无法比较高峰</b>
      <span v-if="meta.estimatedCount" class="origin" :title="'历史推算 '+meta.estimatedCount+' 个时间点，实测 '+meta.snapshots+' 轮'">含历史推算</span>
      <span v-else>有效 {{meta.valid||0}} / {{meta.points?.length||0}} 轮</span>
      <el-button v-if="meta.observedPeak&&hours<=24" @click="replayPeak">回看实测峰值</el-button>
      <el-button @click="explain" type="primary" :disabled="desk.sending">趋势解读</el-button>
    </div><div class="stats">
      <div class="dusk-card stat"><div class="l">趋势时间点</div><div class="v">{{ meta.points?.length ?? "—" }}</div></div>
      <div class="dusk-card stat"><div class="l">样本道路</div><div class="v">{{ meta.nRoads ?? "—" }}</div></div>
      <div class="dusk-card stat"><div class="l">最近指数</div><div class="v">{{ meta.points?.at(-1)?.index ?? "—" }}</div></div>
      <div class="dusk-card stat"><div class="l">趋势截至</div><div class="v small">{{ meta.points?.at(-1)?.ts?.slice(5, 16) ?? "—" }}</div></div>
    </div>

    <div ref="lineCard" v-show="meta.points?.length" class="dusk-card chart-card">
      <div class="card-title">{{focus||"路网指数"}} · {{day||(hours===168?"近 7 天":"近 "+hours+" 小时")}}变化 <span class="sub">1 畅通 · 2 缓行 · 3 拥堵 {{meta.source==="amap"?"":"· 4 严重拥堵"}}</span></div>
      <div v-if="picked" class="picked" role="status">{{picked.road}}　{{picked.ts.slice(5,16)}} · {{['缺测','畅通','缓行','拥堵','严重拥堵'][picked.index]}}　{{picked.estimated?'历史推算':'高德实测'}}<el-button link type="primary" @click="picked=null;load()">清除标记</el-button></div>
      <div ref="lineEl" class="chart" />
    </div>

    <div class="dusk-card chart-card">
      <div class="card-title">各区样本变化 <span class="sub">{{meta.source==="amap"?"按区内分段中点归属，取路况等级均值":"按区内里程加权"}}</span></div>
      <div v-show="meta.nDistricts" ref="distEl" class="chart" />
      <div v-if="!meta.nDistricts" class="empty slim">所选时段暂无满足覆盖要求的高德分区样本。</div>
    </div>

    <div v-show="meta.nRoads" class="dusk-card chart-card">
      <div class="card-title">道路状态 · {{meta.rows}} 条道路 <span class="sub">{{meta.start}} 至 {{meta.end}}　共 {{meta.columns}} 格，每格一个时间点，间隔不等</span></div>
      <div class="legend">
        <small>点击色块定位到单路趋势</small>
        <span v-for="(c, i) in STATUS_COLORS.slice(0,meta.source==='amap'?3:4)" :key="c" :style="{ background: c }">{{ ["畅通", "缓行", "拥堵", "严重拥堵"][i] }}</span>
      </div>
      <div ref="heatEl" class="chart heat" />
    </div>

    <div v-if="!loading && !(meta.points?.length)" class="dusk-card empty">
      所选时段尚无全市采样，请检查采集配置或扩大时段。
    </div>
  </div>
    </div>
</template>

<style scoped>
.insight .origin{font-size:12px;color:#526884;border-bottom:1px dotted #8da4b7;cursor:help}
.stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 12px; }
.stat { padding: 12px 16px; }
.stat .l { font-size: 12px; color: var(--text-sub); }
.stat .v { font-size: 24px; font-weight: 800; color: var(--navy); font-family: Consolas, monospace; margin-top: 2px; }
.stat .v.small { font-size: 15px; }
.chart-card { padding: 14px 16px; margin-bottom: 12px; }
.card-title { font-size: 14px; font-weight: 700; color: var(--navy); }
.card-title .sub { font-size: 12px; font-weight: 400; color: var(--text-sub); margin-left: 8px; }
.chart { height: 260px; width: 100%; }
.chart.heat { height: 520px; }
.picked{display:flex;align-items:center;flex-wrap:wrap;gap:8px;padding:6px 10px;margin-top:6px;color:#0d588d;background:#edf7ff;border-radius:6px;font-size:13px}.picked button{margin-left:auto}
.legend{display:flex;align-items:center;gap:8px;margin:8px 0 0;flex-wrap:wrap}.legend small{color:#657991;margin-right:auto}
.legend span { font-size: 11px; color: #fff; border-radius: 6px; padding: 1px 9px; }
.empty { padding: 30px; text-align: center; color: var(--text-sub); }
.empty.slim { padding: 90px 20px; font-size: 13px; }
.page-title {display:flex; flex-wrap:wrap; gap:10px;align-items:center}
@media(max-width:940px){.stats{grid-template-columns:repeat(2,1fr)}.legend{margin-left:0;flex-wrap:wrap}}
.insight{padding:15px;display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:12px}.insight span{font-size:12px;color:#456385}.insight button{margin-left:auto}</style>
