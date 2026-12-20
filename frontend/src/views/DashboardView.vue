<script setup lang="ts">
import {desk,ask} from "../desk";
import {nextTick,watch,computed,onMounted,onBeforeUnmount,ref} from "vue";
import {Refresh,Position,Right,Location,Search,ChatDotRound,Connection} from "@element-plus/icons-vue";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import {api} from "../api";
const colors=["#80a5c8","#12a085","#e9aa16","#f07530","#d72f4c"];
const levels=["暂无数据","畅通","缓行","拥堵","严重拥堵"];
const data=ref<any>({roads:[],timeline:[],districts:{},total:24,valid:0});
const selected=ref(""), query=ref(""), replay=ref(""), error=ref(""), loading=ref(false);
const tab=ref("alerts"), now=ref(Date.now()), geometryFailed=ref(false);
const stale=computed(()=>!replay.value && data.value.ts && now.value-new Date(data.value.ts.replace(" ","T")).getTime()>900000);
const roads=computed(()=>[...data.value.roads].sort((a,b)=>(b.index||0)-(a.index||0)));
const names=ref<string[]>([]), baseLines=new Map<string,L.Polyline>();
const current=computed(()=>roads.value.find(r=>r.name===selected.value)||(selected.value?{name:selected.value,desc:"该路段未纳入定时采样，可尝试即时查询。"}:null));
const moreRoads=computed(()=>names.value.filter(n=>!roads.value.some(r=>r.name===n)&&n.includes(query.value.trim())));
const live=computed(()=>!replay.value&&desk.detail?.road===selected.value?desk.detail:null);
const age=computed(()=>data.value.ts?Math.max(0,Math.floor((now.value-new Date(data.value.ts.replace(" ","T")).getTime())/60000)):0);
const lastAlert=computed(()=>[...data.value.timeline].reverse().find(t=>t.index!=null && t.congested>0 && t.ts!==data.value.ts));
const lastGood=computed(()=>[...data.value.timeline].reverse().find(t=>t.index!=null));
const coverage=computed(()=>Math.round(100*data.value.valid/data.value.total));
const signal=computed(()=>data.value.alerts?.find((a:any)=>a.name===selected.value));
const goal=computed(()=>`分析北京${selected.value||"主干道"}在${data.value.ts||"当前"}的拥堵情况，${replay.value?"历史记录仅供复盘，不用实时数据解释过去。治理推演仅用目标时段高德实测车速，暂无数据则说明无法仿真。":""}${data.value.provider} · ${data.value.scope||"主干道样本"} · 有效道路 ${data.value.valid} 条，${current.value ? current.value.name+"状态"+levels[current.value.index||0]+"。" : ""}${signal.value?"待核查："+signal.value.reasons.join("、")+"，同期可比样本 "+signal.value.days+" 天。":""}核查同期历史、事件时效与道路覆盖，列出证据和待核实项，比较可行的治理方案。`);
let map:L.Map, overlay:L.LayerGroup, timer:number, resize:ResizeObserver;
const index=new Map<string,number[][][]>();
const amap=computed(()=>data.value.provider==="高德");
const pieces:{line:L.Polyline,seg:any}[]=[];
const pickedSegment=ref<any>(null);
const lines=new Map<string,L.Polyline>();
const motion=ref(!matchMedia("(prefers-reduced-motion: reduce)").matches);
const rail=ref<HTMLElement>();
const focusText=ref("");
let flashTimer:number,fx:L.LayerGroup,renderer:L.Renderer;
function flash(text:string){
  clearTimeout(flashTimer);focusText.value=text;
  flashTimer=window.setTimeout(()=>focusText.value="",2700);
}
watch([selected,tab],async()=>{
  await nextTick();
  const row=rail.value?.querySelector<HTMLElement>(".picked");
  if(!row)return;
  const list=row.parentElement!, rect=row.getBoundingClientRect(), box=list.getBoundingClientRect();
  if(rect.top<box.top||rect.bottom>box.bottom)list.scrollTop+=rect.top-box.top-list.clientHeight/2+rect.height/2;
});
function trace(){
  fx.clearLayers();
  const name=selected.value;
  if(!name)return;
  const paths=pieces.filter(p=>pickedSegment.value?p.seg===pickedSegment.value:p.seg.name===name).map(p=>p.line);
  const fallback=lines.get(name)||baseLines.get(name);
  if(!paths.length&&fallback)paths.push(fallback);
  const bounds=L.latLngBounds([]);
  const parts:L.LatLng[][]=[];
  for(const path of paths){
    bounds.extend(path.getBounds());
    const coords=path.getLatLngs();
    if(Array.isArray(coords[0]))parts.push(...coords as L.LatLng[][]);
    else parts.push(coords as L.LatLng[]);
  }
  if(!parts.length)return;
  const opts={renderer,interactive:false};
  L.polyline(parts,{...opts,color:"#79edff",opacity:.22,weight:12}).addTo(fx);
  L.polyline(parts,{...opts,color:"white",weight:2,dashArray:"14 72",className:"tracer"}).addTo(fx);
  const mid=bounds.getCenter();
  const pt=parts.flat().reduce((a,b)=>mid.distanceTo(a)<mid.distanceTo(b)?a:b);
  L.circleMarker(pt,{...opts,radius:13,weight:2,color:"#7cfbff",fill:false,className:"sonar"}).addTo(fx);
  L.circleMarker(pt,{...opts,radius:5,weight:2,color:"#fff",fillColor:"#008acf",fillOpacity:1}).addTo(fx);
  return bounds;
}
function choose(name:string,seg:any=null){
  pickedSegment.value=seg;
  if(desk.detail?.road!==name)desk.detail=null;
  desk.road=selected.value=name;
  const bounds=highlight();
  if(!bounds){flash("暂无坐标 · "+name);return}
  map.stop();
  const opts:L.FitBoundsOptions={paddingTopLeft:[34,58],paddingBottomRight:[46,Math.min(148,map.getSize().y*.38)],maxZoom:seg?15:14};
  if(motion.value&&map.getSize().y>220)map.flyToBounds(bounds,{...opts,duration:.85});
  else map.fitBounds(bounds,{...opts,animate:false});
  flash("定位 · "+name);
  if(matchMedia("(max-width:950px)").matches){
    void nextTick(()=>map.getContainer()?.closest(".mapbox")?.scrollIntoView({block:"start",behavior:motion.value?"smooth":"instant"}));
  }
}
function highlight(){
  for(const {seg,line} of pieces){
    const active=pickedSegment.value?seg===pickedSegment.value:seg.name===selected.value;
    line.setStyle({weight:active?5:seg.index>=3?3.3:2.2,opacity:!selected.value||active ? .96 : .33});
    if(active)line.bringToFront();
  }
  baseLines.forEach((l,n)=>l.setStyle({weight:selected.value===n&&!amap.value?5:amap.value?1:1.7,color:selected.value===n?(live.value?.ok?colors[live.value.index]:"#fff5ba"):"#64b9eb",opacity:amap.value ? .24:selected.value===n?1:.6}));
  lines.forEach((l,n)=>l.setStyle({weight:selected.value===n?5:2.5,color:selected.value===n?(live.value?.ok?colors[live.value.index]:"#ffed9b"):colors[roads.value.find(r=>r.name===n)?.index||0],opacity:!selected.value||n===selected.value ? .98 : .54}));
  lines.get(selected.value)?.bringToFront();
  return trace();
}
function reset(){map.stop();focusText.value="";pickedSegment.value=null;desk.road=selected.value="";desk.detail=null;map.setView([39.91,116.40],11);highlight()}
function paint(){
  overlay.clearLayers();lines.clear();pieces.length=0;pickedSegment.value=null;
  if(amap.value){
    for(const seg of [...(data.value.segments||[])].sort((a,b)=>a.index-b.index)){
      const line=L.polyline(seg.coords.map(([x,y]:number[])=>[y,x]),{color:seg.index===3?"#ff554f":seg.index===1?"#23c49e":colors[seg.index],weight:2.2}).addTo(overlay);
      const label=document.createElement("span");
      label.textContent=[seg.name,seg.direction,levels[seg.index],seg.speed!=null?seg.speed+" km/h":""].filter(Boolean).join(" · ");
      line.bindTooltip(label,{sticky:true});line.on("click",()=>choose(seg.name,seg));pieces.push({line,seg});
    }
    highlight();return;
  }
  for(const r of [...roads.value].reverse()){
    const exact=index.get(r.name);
    const coords=exact || (r.geometry?[r.geometry.map(([x,y]:number[])=>[y,x])]:[]);
    if(!coords.length) continue;
    const l=L.polyline(coords as any,{color:colors[r.index||0],dashArray:exact?undefined:"6 6",weight:3.5}).addTo(overlay);
    l.bindTooltip(r.name+" · "+levels[r.index||0]+(exact?"":"（示意）"),{sticky:true});
    l.bringToFront();l.on("click",()=>choose(r.name));lines.set(r.name,l);
  }
  highlight();
}
let requestId=0;
const notice=ref("");
const archive=computed(()=>data.value.windows?.find((w:any)=>w.frames.some((f:any)=>f.ts===replay.value)));
const frameIdx=computed(()=>archive.value?.frames.findIndex((f:any)=>f.ts===replay.value)??-1);
async function load(ts=replay.value,active=false,hand?:number){
  const id=++requestId;
  loading.value=true;
  try{
    const result=active?await api("/dashboard/refresh",{method:"POST"}):await api("/dashboard/snapshot"+(ts?"?ts="+encodeURIComponent(ts):""));
    if(id!==requestId||(hand!==undefined&&hand!==desk.hand))return;
    if(active||ts||result.ts!==data.value.ts)notice.value=result.notice||"";
    if(result.historical)ts=result.ts;
    if(data.value.ts&&result.ts!==data.value.ts)desk.detail=null;
    const unchanged=data.value.ts&&data.value.ts===result.ts&&data.value.provider===result.provider;
    data.value=result;desk.ts=replay.value=ts;error.value="";now.value=Date.now();if(!unchanged)paint();
  }catch{if(id===requestId)error.value="快照读取失败，请重试。"}finally{if(id===requestId)loading.value=false}
}
async function follow(){
  if(!map)return;
  const id=desk.revision,hand=desk.hand;
  await load(desk.selectedTime,false,hand);
  if(hand!==desk.hand||id!==desk.revision||!map.getContainer()?.isConnected)return;
  if(error.value)return;
  if(desk.mapFocus)choose(desk.mapFocus);else {reset();flash(data.value.ts?"已载入 · "+data.value.ts:"暂无快照")}
  if(!desk.mapFocus||innerWidth>950)map.getContainer()?.closest(".mapbox")?.scrollIntoView({block:"nearest"});
}
watch(()=>desk.revision,follow);
watch(()=>desk.hand,()=>{map?.stop();focusText.value=""},{flush:"sync"});
function seeHistory(){desk.historyDate="";desk.historySource="amap";desk.historyRoad=selected.value;desk.hours=24}
onMounted(async()=>{
  map=L.map("cityMap",{zoomControl:false,zoomSnap:.5,preferCanvas:true}).setView([39.91,116.40],11);
  L.control.zoom({position:"bottomright"}).addTo(map);
  L.tileLayer("https://webrd0{s}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}",{
    subdomains:["1","2","3","4"],maxZoom:17,attribution:"高德地图 · © OpenStreetMap contributors"
  }).addTo(map);
  map.createPane("focus").style.cssText="z-index:450;pointer-events:none";
  renderer=L.svg({pane:"focus",padding:.4});
  fx=L.layerGroup().addTo(map);
  overlay=L.layerGroup().addTo(map);
  resize=new ResizeObserver(()=>map.invalidateSize());resize.observe(map.getContainer());
  selected.value=desk.road;
  void load(desk.ts);
  timer=window.setInterval(()=>{now.value=Date.now();if(!replay.value&&!loading.value)load()},60000);
  try{
    const geo=await (await fetch("/data/beijing_roads.json")).json();
    if(!map.getContainer().isConnected)return;
    const all:any[]=[];
    for(const r of geo.roads){
      const coords=r.coords.map(([x,y]:number[])=>[y,x]);
      if(!index.has(r.name))index.set(r.name,[]);
      index.get(r.name)!.push(coords);all.push(coords);
    }
    names.value=[...index.keys()].filter(Boolean).sort((a,b)=>a.localeCompare(b,"zh"));
    for(const n of names.value){
      const l=L.polyline(index.get(n) as any,{weight:1.7,color:"#64b9eb",opacity:.6}).addTo(map);
      const caption=document.createElement("span");caption.textContent=n+" · 点击查看";
      l.bindTooltip(caption,{sticky:true});l.on("click",()=>choose(n));baseLines.set(n,l);
    }
    paint();if(selected.value)choose(selected.value);
  }catch{geometryFailed.value=true}
});
onBeforeUnmount(()=>{requestId++;clearTimeout(flashTimer);clearInterval(timer);resize?.disconnect();map?.remove()});
</script>
<template>
<section class="desk" :class="{motion,docked:desk.open}">
  <header>
    <div><h1>{{replay?'历史路况':'路网监测'}}</h1><span class="city">{{replay?replay.slice(5,16):(data.scheduled?'每 '+data.interval+' 分钟采样':'按需查询')+' · '+(data.ts?age+' 分钟前':'未采集')}}</span></div>
    <div class="controls">
      <el-select :model-value="replay" :disabled="loading" placeholder="最新记录" @change="load" style="width:220px" filterable>
        <el-option value="" label="最新记录"/>
        <el-option v-for="w in (data.windows||[]).filter(w=>w.count&&!data.timeline.some(t=>t.ts===w.frames[0].ts))" :key="w.start" :value="w.frames[0].ts" :label="'高峰回放 · '+w.title"/>
        <el-option v-for="t in [...data.timeline].reverse()" :key="t.ts" :value="t.ts" :label="t.provider+' '+t.ts.slice(5,16)+' · '+t.valid+' 条'"/>
      </el-select>
      <el-button v-if="replay" @click="load('')">返回最新</el-button>
      <el-button title="查询 5 个区域，无缓存时使用 5 次高德圆形路况额度" :icon="Refresh" :loading="loading" type="primary" @click="load('',true)">查询实时路况</el-button>
      <el-button type="primary" :icon="ChatDotRound" @click="ask('分析当前页面的路况，列出最需核查的路段和依据',true)">路况分析</el-button>
    </div>
  </header>
  <div v-if="notice" class="notice">{{notice}}</div>
  <div class="archive" v-if="archive">
    <strong>高峰回放 · {{archive.title}}</strong><span>{{frameIdx+1}} / {{archive.count}} 条 · 已采集 {{archive.count}}/36 轮</span>
    <el-button size="small" :disabled="frameIdx<=0||loading" @click="load(archive.frames[frameIdx-1].ts)">上一条</el-button>
    <el-select size="small" style="width:145px" :model-value="replay" @change="t=>load(t)"><el-option v-for="f in archive.frames" :value="f.ts" :key="f.ts" :label="f.slot.slice(11,16)+' · '+'高德'"/></el-select>
    <el-button size="small" :disabled="frameIdx>=archive.count-1||loading" @click="load(archive.frames[frameIdx+1].ts)">下一条</el-button>
  </div>
  <div class="summary">
   <el-tooltip popper-class="road-hint" :trigger="['hover','focus']" placement="top" :show-arrow="false" :show-after="130" :hide-after="60"
     :content="amap?'同一条路按位置和方向分成多段。左边是有路况的段数，右边是返回的总段数。':'左边是有路况的道路数，右边是本次监测的道路总数。'">
    <span class="metric" tabindex="0">{{amap?'有路况的路段':'有路况的道路'}} <b>{{amap?(data.validSegments||0):data.valid}} / {{amap?(data.segmentCount||0):data.total}}</b></span>
   </el-tooltip>
   <el-tooltip popper-class="road-hint" :trigger="['hover','focus']" placement="top" :show-arrow="false" :show-after="130" :hide-after="60"
     content="一条路只要有一段拥堵，就计入一次。其他路段可能仍然畅通。">
    <span class="metric" tabindex="0">{{amap?"有拥堵的道路":"拥堵"}} <b>{{data.valid?data.congested:'—'}}</b> 条</span>
   </el-tooltip>
   <el-tooltip popper-class="road-hint" :trigger="['hover','focus']" placement="top" :show-arrow="false" :show-after="130" :hide-after="60">
    <template #content>1 畅通 · 2 缓行 · 3 拥堵 · 4 严重拥堵<br/>只对有路况的路段取平均，数值越高越堵。</template>
    <span class="metric" tabindex="0">平均拥堵等级 <b>{{data.index?.toFixed(2)??'—'}}</b></span>
   </el-tooltip>
   <small v-if="data.issue&&!replay">{{data.issue}}</small>
   <el-tooltip v-else-if="amap" popper-class="road-hint" :trigger="['hover','focus']" placement="top-end" :show-arrow="false" :show-after="130" :hide-after="60"
     content="监测北京中心城区的 5 个圆形区域。全部查询成功且至少 80% 的路段有路况时，才显示平均拥堵等级。">
    <small class="metric" tabindex="0">中心城区 · 已获取 {{data.zones||0}} / 5 个区域</small>
   </el-tooltip>
   <small v-else-if="!data.sufficient">覆盖 {{coverage}}%，不足 80% 暂不发布指数</small>
   <small v-else>采样覆盖 {{coverage}}% · 仅代表监测道路</small>
   <button v-if="!replay && lastGood && !data.sufficient" @click="load(lastGood.ts)">查看上次完整记录 →</button>

  </div>
  <div class="workspace">
    <div class="mapbox dusk-card">
      <div class="caption"><strong>{{amap?"高德路况 · "+data.valid+" 条道路":"北京路网 · "+names.length+" 个路名"}}</strong><span :class="{warn:stale||error}">{{error||(replay?'历史回放 · ':stale?'数据已过期 · ':'')+(data.ts?data.provider+' · '+data.ts:'等待首轮采集')}}</span></div>
      <div class="canvas">
        <div id="cityMap"></div>
        <div v-if="loading||focusText" :key="focusText||'request'" class="scan"></div>
        <div v-if="focusText||loading" role="status" class="focusLabel"><i/>{{loading?'读取路况…':focusText}}</div>
        <button class="effects" :aria-pressed="motion" @click="motion=!motion" title="切换地图动效">{{motion?'Ⅱ 暂停动效':'▷ 开启动效'}}</button>
        <div class="legend"><span v-for="n in (amap?[1,2,3,0]:[1,2,3,4,0])" :key="n"><i :style="{background:amap&&n===3?'#ff554f':colors[n]}"/>{{levels[n]}}</span></div>
        <button class="reset" title="回到北京全景" @click="reset"><el-icon><Position/></el-icon></button>
        <div v-if="current" :key="current.name" class="detail">
          <div class="caption"><strong>{{current.name}} · {{levels[pickedSegment?.index??((live?.ok?live.index:current.index)||0)]}}</strong><button @click="reset">关闭</button></div>
          <p v-if="pickedSegment">{{pickedSegment.direction}} · {{pickedSegment.speed!=null?pickedSegment.speed+' km/h':'无速度数据'}}</p>
          <p v-else-if="live">即时查询 · {{live.time}}<br>{{live.desc||'暂无结果'}}</p>
          <p v-else>{{current.desc||'该时段无有效观测，请先补充路况证据。'}}</p>
          <el-button v-if="!replay" size="small" :disabled="desk.sending" @click="ask('即时查询'+selected+'路况',true)">即时查询</el-button>
          <el-button size="small" @click="ask('分析'+selected+'的拥堵情况及可能原因',true)">智能分析</el-button>
          <el-button size="small" v-if="roads.some(r=>r.name===selected)" @click="seeHistory();$router.push('/history')">历史趋势</el-button>
          <el-button size="small" type="primary" @click="$router.push({path:'/workflow',query:{goal}})">治理推演</el-button>
        </div>
      </div>
      <div class="mapfoot"><span>{{geometryFailed?'路网加载异常 · ':''}}{{amap?"蓝色为底图 · 点彩线查看方向和速度":"蓝色底图 · 浅黄选中 · 虚线示意"}}</span>
        <button v-if="!replay && !data.sufficient && lastGood" @click="load(lastGood.ts)">回看上次完整记录 · {{lastGood.ts.slice(11,16)}} →</button>
        <router-link v-else @click="seeHistory" to="/history">历史趋势 →</router-link>
      </div>
    </div>
    <aside ref="rail" class="rail dusk-card">
      <nav><button :class="{active:tab==='alerts'}" @click="tab='alerts'">待核查 <sup>{{data.alerts?.length||0}}</sup></button><button :class="{active:tab==='roads'}" @click="tab='roads'">道路状态</button><button :class="{active:tab==='districts'}" @click="tab='districts'">各区路况</button></nav>
      <div v-if="tab==='alerts'" class="list risks">
        <p v-if="stale || error" class="warn">本轮数据未及时更新，请刷新或回看历史。</p>
        <p v-else-if="!data.sufficient">覆盖不足，仅列出有观测的道路。未采到的道路无法判断。</p>
        <p v-else>{{replay?'历史记录':'最近一次查询'}} · {{amap?"每条路显示最堵一段的状态":"按拥堵等级及触发条件排序"}}</p>
        <button v-for="a in data.alerts" :key="a.name" class="alert" :class="{picked:a.name===selected}" @click="choose(a.name)">
          <div><strong>{{a.name}}</strong><b :style="{color:colors[a.index]}">{{levels[a.index]}}</b></div>
          <div>{{a.reasons.join(' · ')}} <span>{{a.samples.map((v:number)=>levels[v]).join(' → ')}}</span></div>
          <small>{{a.normal!=null?'同期中位等级 '+a.normal:'同期不足 3 天，不判异常'}} · {{a.days}} 天</small>
        </button>
        <div v-if="!data.alerts?.length" class="quiet">
          <strong>{{data.valid?'有效样本中未发现拥堵':'暂无有效路况'}}</strong>
          <button @click="tab='roads'">查看道路状态 →</button>
          <button v-if="lastAlert" @click="load(lastAlert.ts)">回看最近拥堵 · {{lastAlert.ts.slice(5,16)}}</button>
        </div>
        <details><summary>如何识别异常？</summary>当前等级达到拥堵才列入。连续两次查询之间上升两级为突发，连续三次为持续拥堵，没有数据或间隔超过八分钟会中断判断。按近 28 天同类日（周一至五或周末）同一时段前后 15 分钟计算逐日中位数，再取中位数。至少三天且升高一级才标注高于同期。</details>
      </div>
      <template v-else-if="tab==='roads'">
        <div class="filter"><el-input v-model="query" clearable :prefix-icon="Search" placeholder="搜索路名，点击定位"/></div>
        <div class="row labels"><span>路段</span><span title="从左到右为由早到晚的最近 12 轮采集，灰色表示暂无数据">近 12 次</span><span>状态</span></div>
        <div class="list">
          <button class="row" v-for="r in roads.filter(r=>r.name.includes(query.trim()))" :key="r.name" :class="{picked:r.name===selected}" @click="choose(r.name)">
            <strong :title="r.name">{{r.name}}</strong><span class="spark"><i v-for="(v,j) in r.trend" :key="j" :style="{height:(v?4+v*4:4)+'px',background:v?colors[v]:'#d1dbe1'}"/></span>
            <span class="grade" :data-level="r.index||0">{{levels[r.index||0]}}</span>
          </button>
          <p v-if="moreRoads.length">其他路段 · 可按需查询</p>
          <button class="row" v-for="n in moreRoads" :key="n" :class="{picked:n===selected}" @click="choose(n)"><strong :title="n">{{n}}</strong><span></span><span>定位 ↗</span></button>
          <p v-if="!moreRoads.length&&!roads.some(r=>r.name.includes(query.trim()))">未匹配路网中的路名</p>
        </div>
      </template>
      <div v-else class="list">
        <p>{{amap?"按路段中点划分行政区。区内至少有 5 段路况时，显示平均拥堵等级。":"按区内主干道里程加权，仅表示样本道路。覆盖不足的区域不发布指数。"}}</p>
        <div class="caption" v-for="(v,n) in data.districts" :key="n"><strong>{{n}}</strong>{{Number(v).toFixed(2)}}</div>
        <p v-if="!Object.keys(data.districts).length">本次路况不足，暂时无法比较各区</p>
      </div>
      <router-link to="/events" class="events">查看事件与值守简报 <el-icon><Right/></el-icon></router-link>
    </aside>
  </div>
</section>
</template>
<style scoped>
.archive,.notice{display:flex;gap:9px;align-items:center;flex-wrap:wrap;background:#e8f5ff;padding:9px 14px;border-radius:10px;font-size:13px}.notice{color:#6e450e;background:#fff5db}

.desk{height:100%;display:flex;flex-direction:column;gap:16px;overflow:auto}
header,header>div,.city,.caption,.mapfoot,.legend,.legend span,.events{display:flex;align-items:center}
header,.caption,.mapfoot,.events{justify-content:space-between}
h1{font-size:23px;margin:0}
.city{gap:4px;color:#526977;margin-left:18px;border-left:1px solid #cdd9de;padding-left:16px}
.controls{gap:10px}.controls .el-button{margin:0}
.stats{display:grid;grid-template-columns:repeat(4,1fr);padding:17px 0}
article{padding:0 24px;border-right:1px solid #e4eaef;color:#5c7181;font-size:13px}
article:last-child{border:0}
b{font-size:28px;color:#102c3d;font-weight:600;margin-right:3px;line-height:1.4}
small,.mapfoot,.caption span,.labels,.legend,.events{font-size:12px}
.warn{color:#ac5810}
.segments{display:flex;gap:2px;margin-top:8px;max-width:170px}
.segments i{height:8px;flex:1;background:#e1eaee;border-radius:1px}.segments i.filled{background:#0b9485}
.workspace{display:grid;grid-template-columns:minmax(0,1fr) clamp(304px,26vw,380px);gap:16px;flex:1;min-height:410px}
.mapbox,.rail{display:flex;flex-direction:column;min-height:0;overflow:hidden}
.caption,.mapfoot{padding:0 18px;min-height:48px;color:var(--text-sub)}
.caption strong{font-size:15px;color:var(--text-main)}
.canvas{position:relative;flex:1;background:#e8eef1;isolation:isolate}
#cityMap{position:absolute;inset:0;background:#e8eef1;z-index:0}
#cityMap :deep(.leaflet-tile-pane){filter:saturate(.32) brightness(1.01);opacity:.82}
.legend,.reset,.detail{position:absolute;background:white;border-radius:7px;box-shadow:0 2px 12px #17344821}
.legend{top:14px;left:14px;gap:12px;padding:9px 13px;flex-wrap:wrap;max-width:95%}
.legend i{width:14px;height:4px;margin-right:5px;border-radius:3px}
:where(button:not(.el-button)),a{text-decoration:none;border:none;background:transparent;color:var(--accent);padding:0}
button.reset:not(.el-button){background:white;right:11px;bottom:98px;width:32px;height:32px;font-size:18px}
.detail{bottom:22px;left:16px;padding:14px;width:min(350px,78%)}
.detail .caption{padding:0;min-height:20px}.detail p{margin:9px 0 15px;font-size:13px}
.mapfoot{min-height:39px}
nav{display:flex;border-bottom:1px solid #e3e9ed;gap:24px;padding:0 18px}
nav button{padding:13px 0;color:#647887;border-bottom:2px solid transparent}
nav button.active{border-color:var(--accent);color:var(--accent);font-weight:600}
.filter{padding:14px 16px 8px}
.row{width:100%;display:grid;grid-template-columns:1fr 74px 66px;align-items:center;text-align:left;padding:0 16px;color:#31495a;height:46px;border-bottom:1px solid #eff3f6;font-size:13px}
.row strong{font-weight:500}
.row.labels{height:32px;color:#728393;font-size:12px}
.row span:last-child{text-align:right}
.list{flex:1;overflow:auto}.list p{margin:18px;color:#617687;font-size:13px}
.list button:hover,.picked{background:#e9f7f4}
.spark{display:flex;align-items:end;gap:2px;height:20px}.spark i{width:3px;border-radius:1px}
em{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:6px}
.events{border-top:1px solid #e3e9ed;padding:13px 17px}
@media(max-width:900px){.workspace{grid-template-columns:1fr;grid-template-rows:430px 400px;min-height:850px}article{padding:0 10px}header{flex-wrap:wrap;gap:10px}}
@media(max-width:620px){.stats{grid-template-columns:1fr 1fr;row-gap:16px}.controls{flex-wrap:wrap}.caption{flex-wrap:wrap}.mapfoot{padding:0 6px}}
.risks .alert{width:100%;text-align:left;padding:14px 16px;border-bottom:1px solid #e5edef;color:#253e50}
.alert div{display:flex;justify-content:space-between;align-items:center;gap:6px}
.alert b,.alert div+div{font-size:12px;margin:5px 0}.alert small,.alert span,details{color:#607486;font-size:12px}
.quiet{padding:22px 17px;background:#f4f8fa;margin:14px;border-radius:9px;display:grid;gap:14px;text-align:center}
details{padding:16px;line-height:1.8}summary{cursor:pointer;color:#087d73}
nav{gap:16px}nav button:not(.el-button){color:#627887}nav button.active:not(.el-button){color:#08796e;border-bottom:2px solid #08796e}
.desk{flex:1 0 auto;min-height:0;height:auto;overflow:visible;gap:10px}
header{flex-wrap:wrap;gap:10px;padding:0 3px} header .city{color:#173e61}.mapbox>.caption .warn{color:#ffce8a}.rail nav{padding:10px 0}
h1{font-size:19px;color:#0b3154}.controls{flex-wrap:wrap;gap:7px}.city{color:#315e7a;border-color:#6d92af}
.summary{display:flex;flex-wrap:wrap;gap:10px 24px;align-items:center;background:#092e51e8;color:#c5e8ff;padding:12px 18px;border-radius:11px;font-size:13px}
.summary b{color:white;font-size:17px;margin-left:6px}.summary small{color:#ffdb9e;margin-left:auto}.summary button:not(.el-button){color:#96e7ff}
.workspace{grid-template-columns:minmax(0,1fr) clamp(316px,30%,380px);grid-template-rows:minmax(0,1fr);min-height:380px;height:0;flex:1 0 380px;gap:14px}
#cityMap{background:#0b2b49}
#cityMap :deep(.leaflet-tile-pane){filter:grayscale(1) invert(1) sepia(.42) hue-rotate(156deg) saturate(2.4) brightness(1.5);opacity:.65}
.mapbox .caption,.mapfoot{min-height:42px}.mapbox>.caption{background:#0a2946;color:#bcdff8}.mapbox>.caption strong{color:white}
.legend{background:#061f3bea;color:white;border:1px solid #6188aa77;gap:10px}
.detail{width:min(372px,91%);z-index:2}.detail .el-button{margin:2px;padding:6px}
.row{grid-template-columns:1fr 64px 69px}
.rail .list{min-height:0}.mapfoot{gap:5px}
.rail nav button.active:not(.el-button){color:var(--accent);border-color:var(--accent)}
@container main (max-width:815px){.workspace{grid-template-columns:1fr;grid-template-rows:390px 340px;height:auto;flex:1 0 744px}.summary small{margin-left:0}.mapbox>.caption{flex-wrap:wrap}.legend{font-size:10px}}

</style>
<style scoped>
@media(min-width:901px){.workspace{min-height:370px}}
.workspace>*{box-shadow:0 8px 24px #0b49741a}
.rail nav{margin:12px 12px 0;padding:4px;gap:2px;background:#edf4fb;border:0;border-radius:10px;display:grid;grid-template-columns:1.2fr 1fr 1fr}
.rail nav button:not(.el-button){border:0;padding:7px 0;border-radius:7px;font-size:13px;white-space:nowrap;color:#476581}
.rail nav button.active:not(.el-button){background:white;box-shadow:0 2px 7px #184b7e20;color:#0865bd}
sup{vertical-align:1px;border-radius:8px;padding:1px 4px;background:#dceafd;color:#1567af;font-size:10px}
.rail .filter{padding:13px 14px 6px}
.list{scrollbar-gutter:stable;overscroll-behavior:contain}
.rail .row{grid-template-columns:minmax(0,1fr) 60px 66px;gap:9px;padding:0 12px 0 16px;height:49px;color:#163e63}
.rail .row.labels{padding-right:18px;height:33px;background:#f8fbff;color:#668096}
.row.labels span:not(:first-child){text-align:center}
.row strong{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.spark{justify-content:center}.spark i{border-radius:3px}
.grade{font-size:12px;border-radius:6px;padding:3px 0;background:#edf2f8;color:#546780}
.row span.grade{text-align:center}
.grade[data-level="1"]{background:#dcf7f1;color:#057566}
.grade[data-level="2"]{background:#fff4cf;color:#855500}
.grade[data-level="3"]{background:#ffebde;color:#ad450a}
.grade[data-level="4"]{background:#ffe6ed;color:#be1740}
.list button:is(.alert,.row):hover{background:#f2f8ff}
.list button.picked,.list button.picked:hover{background:linear-gradient(90deg,#d9f2ff,#f5fbff);box-shadow:inset 3px 0 #078ae7;color:#005ea8}
.risks .alert{padding:13px 16px;line-height:1.55}
.rail .events{background:#f7fbff;padding:0 16px;height:42px;flex:none}
.summary{background:linear-gradient(105deg,#112940,#153854 69%,#154354)}
.summary small{color:#cce3ed}.summary span+span{border-left:1px solid #ffffff31;padding-left:21px}.summary b{font-variant-numeric:tabular-nums}.mapbox>.caption{background:#102940}.controls .el-button:last-child{color:#14538e;background:#f9fcff;border-color:#c7daef}.controls .el-button:last-child:hover{background:#deefff}.desk header .city{color:#51657f;border-color:#b8c8da}@container main (max-width:840px){.summary span+span{padding-left:0;border:0}}
.mapbox>.caption{font-size:12px;gap:4px}
.canvas{overflow:hidden;container:map / inline-size}
.canvas .detail{background:linear-gradient(115deg,#061e37fa,#08345bea);border:1px solid #87dfff70;color:#c9ebff;border-radius:12px;bottom:14px;left:14px;padding:11px 14px;width:min(342px,calc(100% - 76px));box-shadow:0 10px 30px #00132ba8;backdrop-filter:blur(12px)}
.detail .caption strong{color:white}
.detail .caption button{color:#8edcff;font-size:12px}
.detail p{margin:6px 0 9px;max-height:60px;overflow:auto;line-height:1.55}
.detail .el-button{background:#183e61;border:1px solid #98dcff55;color:#cdeeff;padding:6px 10px}
.detail .el-button--primary,.detail .el-button:hover{background:#1379c3;color:white}
.legend,.effects,.reset,.focusLabel{z-index:2}
.effects,.focusLabel{position:absolute;background:#041f3aeb;border:1px solid #66cfff55;color:#cdf3ff;padding:6px 10px;font-size:11px;border-radius:8px;top:14px;right:12px}
.focusLabel{top:62px;max-width:90%;display:flex;gap:8px;align-items:center;box-shadow:0 0 22px #00aeff33}
.focusLabel i{background:#5fffe3;border-radius:50%;width:7px;height:7px;box-shadow:0 0 10px #3cfff7}
.motion .scan{pointer-events:none;position:absolute;inset:0;z-index:1;background:linear-gradient(90deg,transparent 70%,#00cbff22 95%,#9dffff88 99.8%,transparent);animation:sweep 1.35s ease-out both}
.motion .detail,.motion .focusLabel{animation:reveal .4s ease-out both}
.motion #cityMap :deep(.tracer){animation:dash 1.5s linear infinite;filter:drop-shadow(0 0 3px #00deff)}
.motion #cityMap :deep(.sonar){transform-box:fill-box;transform-origin:center;animation:ripple 1.8s ease-out infinite}
@keyframes dash{to{stroke-dashoffset:-86}}
@keyframes ripple{0%{transform:scale(.4);opacity:1}100%{transform:scale(2.5);opacity:0}}
@keyframes sweep{0%{transform:translateX(-100%)}100%{transform:translateX(30%);opacity:0}}
@keyframes reveal{from{opacity:0;transform:translateY(9px)}}
@media(max-width:950px){
  .docked .workspace{grid-template-columns:1fr;grid-template-rows:clamp(310px,calc(57dvh - 71px),420px) 340px;flex:1 0 auto;height:auto}
  .docked .mapbox>.caption,.docked .mapfoot{min-height:32px}
  .docked .canvas .detail{bottom:8px;padding:8px 12px}
  .docked .detail p{margin:3px 0 4px;max-height:38px}
  .docked .legend{top:8px}
  .docked .effects{top:8px}
  .docked .focusLabel{top:45px}
}
@container map (max-width:430px){.canvas .effects{top:auto;bottom:140px;font-size:10px;padding:4px}.legend{padding:6px;gap:6px;left:6px;font-size:10px}.detail .el-button{padding:4px}.canvas .detail{left:6px;padding:8px}}
@container main (min-width:816px) and (max-width:930px){header .city{display:none}.controls{gap:4px}.controls .el-button{padding:6px 9px}.summary{gap:8px}.mapfoot{padding:0 9px}}

</style>

<style>
.summary .metric{cursor:help}
.summary .metric:focus-visible{outline:1px solid #a9edff;outline-offset:3px;border-radius:3px}
.el-popper.road-hint.is-dark{
  max-width:min(252px,calc(100vw - 24px));padding:8px 12px;
  color:#f8faff;background:rgba(5,8,13,.84);backdrop-filter:blur(8px);
  border:0;border-radius:7px;font-size:12px;line-height:1.65;font-weight:400;
  box-shadow:0 4px 14px #0002;overflow-wrap:anywhere
}
</style>
