<script setup lang="ts">
import {desk,ask} from "../desk";
import {computed,onBeforeUnmount,ref,watch} from "vue";
import {useRoute,useRouter} from "vue-router";
import {VideoPlay,VideoPause,RefreshLeft} from "@element-plus/icons-vue";
const route=useRoute(), router=useRouter();
const data=ref<any>(null),error=ref(""),idx=ref(1),pos=ref(60),playing=ref(false),pace=ref(320);
const demo=computed(()=>!route.query.id);
const chosen=computed(()=>data.value.scenarios[idx.value]);
const pair=computed(()=>[data.value.scenarios[0],chosen.value]);
const limit=computed(()=>data.value.scenarios[0].frames.length-1);
let timer:number, controller:AbortController;
function stop(){clearInterval(timer);playing.value=false}
function play(){
  stop();if(pos.value>=limit.value)pos.value=0;
  playing.value=true;timer=window.setInterval(()=>{if(pos.value<limit.value)pos.value++;else stop()},pace.value);
}
watch([data,idx,pos],()=>{desk.replayId=data.value?JSON.stringify({demo:demo.value,frame:pos.value,scenarios:pair.value.map(({frames,...rest}:any)=>rest)}).slice(0,2000):""});
watch(pace,()=>{if(playing.value)play()});
watch(()=>route.query.id,async id=>{
  stop();controller?.abort();controller=new AbortController();error.value="";data.value=null;idx.value=1;
  try{
    const res=await fetch(id?"/api/replays/"+encodeURIComponent(String(id)):"/data/example.json",{signal:controller.signal});
    if(!res.ok)throw Error();
    const d=await res.json();
    if(!(d.scenarios?.length>1 && d.scenarios[0].frames.length))throw Error();
    const firstChange=d.scenarios.findIndex((s:any,i:number)=>i>0&&!/维持现状|不干预/.test(s.name))
    idx.value=firstChange>0?firstChange:1
    pos.value=Math.floor(d.scenarios[0].frames.length/2);data.value=d;
  }catch(e:any){if(e.name!=="AbortError")error.value="未找到该任务的回放数据。请确认对应的仿真文件仍在本机。"}
},{immediate:true});
onBeforeUnmount(()=>{stop();controller.abort()});
const legend=["#dce6eb","#b72942","#ed7542","#efbc49","#1bac95","#126964"];
const labels=["无车","< 5","5–15","15–30","30–45","≥ 45"];
function color(v:any){if(!v)return legend[0];const s=v[1];return legend[s<5?1:s<15?2:s<30?3:s<45?4:5]}
function summary(f:any){
  const count=f.cells.reduce((s:number,v:any)=>s+(v?.[0]||0),0);
  const stopped=f.cells.reduce((s:number,v:any)=>s+(v?.[2]||0),0);
  return count+" 辆在途　"+stopped+" 辆低速";
}
function time(t:number){return String(Math.floor(t/60)).padStart(2,"0")+":"+String(t%60).padStart(2,"0")}
function inspect(e:MouseEvent){
 const r=(e.currentTarget as HTMLElement).getBoundingClientRect();
 stop();pos.value=Math.min(limit.value,Math.max(0,Math.floor((e.clientY-r.top)/r.height*(limit.value+1))));
}
function delta(a:number,b:number){return a!=null && b!=null?(a>b?"+":"")+(a-b).toFixed(1)+" 分":"—"}
</script>
<template>
<div class="page replay">
 <header><div><h1>仿真回放</h1><span>{{demo?'教学案例 · 假设参数':'任务数据 · 合成走廊'}}</span></div>
 <el-button @click="router.push({path:'/workflow',query:{task:route.query.task}})">治理推演</el-button></header>
 <div v-if="!data" class="dusk-card">{{error||'正在读取轨迹…'}} <router-link v-if="error" to="/replay">查看教学案例</router-link></div>
 <template v-else>
 <div class="dusk-card panel">
   <div class="line"><strong>{{data.road}}　{{data.length/1000}} km · {{data.junctions}} 个路口</strong>
    <el-radio-group v-model="idx"><el-radio-button v-for="(s,i) in data.scenarios.slice(1)" :key="i" :value="Number(i)+1">{{s.name}}</el-radio-button></el-radio-group></div>
   <div class="sub">SUMO 微观仿真　{{demo?'设定':'标定目标'}}车速 {{data.target}} km/h　·　{{chosen.settings.join('，')||'无直接建模措施'}}。结果仅用于情景比较。</div>
   <div class="legend"><el-button size="small" @click="ask('解释当前仿真结果和局限',true)">助手解读</el-button><b>高峰方向车速 · km/h</b><span v-for="(l,i) in labels" :key="l"><i :style="{background:legend[i]}"/>{{l}}</span></div>
   <div class="twins">
    <section v-for="s in pair" :key="s.name">
      <div class="line"><strong>{{s.name}}</strong><small>{{summary(s.frames[pos])}}</small></div>
      <div class="strip">
        <span v-for="(v,i) in s.frames[pos].cells" :key="i" :style="{background:color(v)}" :title="(Number(i)*100)+'–'+((Number(i)+1)*100)+' m · '+(v?v[0]+' 辆 / '+v[1]+' km/h':'无车')">{{v?.[0]||''}}</span>
      </div>
      <div class="markers"><span v-for="j in data.junctions" :key="j">路口 {{j}}</span></div>
      <div class="matrix" @click="inspect" title="纵轴为时间，点击任一时刻查看断面">
        <div v-for="f in s.frames" :key="f.t" class="band"><i v-for="(v,i) in f.cells" :key="i" :style="{background:color(v)}"/></div>
        <div class="cursor" :style="{top:100*(pos+.5)/(limit+1)+'%'}"></div>
        <small>00:00</small><small class="end">{{time(s.frames[limit].t)}}</small>
      </div>
    </section>
   </div>
   <div class="player">
     <el-button type="primary" :icon="playing?VideoPause:VideoPlay" @click="playing?stop():play()">{{playing?'暂停':'播放'}}</el-button>
     <el-button :icon="RefreshLeft" title="回到开头" @click="stop();pos=0"/>
     <b>{{time(pair[0].frames[pos].t)}}</b>
     <input aria-label="仿真时间" type="range" min="0" :max="limit" v-model.number="pos" @pointerdown="stop" />
     <el-select v-model="pace" style="width:90px"><el-option v-for="(p,i) in [640,320,160,80]" :key="p" :value="p" :label="['0.5×','1×','2×','4×'][i]"/></el-select>
   </div>
   <div class="sub">横向从入口到出口，每格 {{data.cell}} 米，数字为车辆数。纵向每 {{data.step}} 秒一帧，点击色图跳转。低速指车速低于 3.6 km/h。</div>
 </div>
 <div class="dusk-card results"><strong>整场表现 · 60 分钟</strong>
  <div class="metrics">
   <article v-for="m in [{k:'travel',text:'高峰方向行程',unit:'分'},{k:'opposite',text:'对向行程',unit:'分'},{k:'completed',text:'高峰方向通过量',unit:'辆'},{k:'waiting',text:'全网未入场',unit:'辆'}]" :key="m.k">
     {{m.text}}<div><b>{{pair[0][m.k]??'—'}} → {{chosen[m.k]??'—'}}</b> {{m.unit}}</div>
     <small v-if="m.unit==='分'">变化 {{delta(chosen[m.k],pair[0][m.k])}}</small>
   </article>
  </div>
  <div class="sub">行程均值仅统计完成行程的车辆。需求分流会减少输入车辆，不能仅凭均速判断方案优劣。</div>
 </div>
 </template>
</div>
</template>
<style scoped>
.replay{display:flex;flex-direction:column;gap:14px}
header,header div,.line,.player,.legend,.legend span{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header,.line{justify-content:space-between}h1{font-size:22px;margin:0}header span{color:var(--accent);background:#e2f3ee;padding:4px 10px;border-radius:6px;font-size:12px}
.dusk-card{padding:18px 22px}.sub,small,.legend{font-size:12px;color:#526977}.sub{margin-top:9px}
.legend{margin:20px 0 12px;gap:18px}.legend span{gap:5px}.legend i{width:14px;height:9px;border-radius:2px}
.twins,.metrics{display:grid;grid-template-columns:1fr 1fr;gap:24px}.strip,.band,.markers{display:flex}.strip{gap:1px;margin-top:10px}.strip span{flex:1;min-width:0;text-align:center;color:white;line-height:26px;font-size:10px;overflow:hidden;text-shadow:0 1px 2px #1238}
.markers{justify-content:space-around;font-size:11px;color:#657782;padding:5px 0}
.matrix{position:relative;cursor:crosshair;height:clamp(130px,21vh,260px);display:flex;flex-direction:column}
.band,.band i{flex:1}.cursor{position:absolute;width:100%;height:2px;background:white;box-shadow:0 0 0 1px #0e253b}
.matrix small{position:absolute;top:0;left:0;background:#102835bc;color:white;padding:0 5px;font-size:10px}
.matrix .end{bottom:0;top:auto}
.player{margin-top:16px}.player input{flex:1;accent-color:var(--accent)}.player .el-button{margin:0}
.metrics{grid-template-columns:repeat(4,1fr);margin-top:14px}article{font-size:12px;color:#586e7b}article b{font-size:20px;color:#102835}
@media(max-width:1150px){.twins{grid-template-columns:1fr}.metrics{grid-template-columns:1fr 1fr}.strip span{font-size:9px}}
</style>
