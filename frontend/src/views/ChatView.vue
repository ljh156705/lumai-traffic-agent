<script setup lang="ts">
import {ref,reactive,nextTick,watch,computed,onMounted,onBeforeUnmount} from "vue";
import {useRoute,useRouter} from "vue-router";
import {Close,MagicStick,Plus,Top} from "@element-plus/icons-vue";
import {ElMessage} from "element-plus";
import MarkdownIt from "markdown-it";
import {api,streamSse} from "../api";
import {desk,ask} from "../desk";
const md=new MarkdownIt({breaks:true,html:false});
md.renderer.rules.link_open=(t,i,o,e,self)=>{t[i].attrSet("target","_blank");t[i].attrSet("rel","noopener noreferrer");return self.renderToken(t,i,o)};
md.renderer.rules.image=(t,i)=>md.utils.escapeHtml(t[i].content);
const route=useRoute(),router=useRouter();
const sessions=ref<any[]>([]),sid=ref(""),messages=ref<any[]>([]),input=ref(""),list=ref<HTMLElement>(),box=ref<HTMLTextAreaElement>();
const seconds=ref(0),locked=ref(false),near=ref(true);
let timer:number,ctrl:AbortController|undefined;
const toolNames:Record<string,string>={scan_congestion:"扫描异常道路",get_city_traffic:"查询城市路况",get_district_traffic:"核实分区采样",get_road_traffic:"即时查询道路",query_local_history:"读取历史快照",history_summary:"计算历史基线",query_events:"核对事件有效期",collect_traffic_events:"搜索交通公告",search_knowledge:"查阅治理知识库",search_poi:"定位周边设施",get_weather:"查天气",web_search:"检索网页",batch_search:"检索多组资料",read_page:"阅读来源",run_corridor_simulation:"仿真比较",export_report:"导出报告"};
const viewNames:Record<string,string>={map:"路网监测",history:"历史趋势",events:"交通事件",workflow:"治理推演",replay:"仿真回放"};
const current=computed(()=>desk.page+(route.path==='/'&&desk.road?' · '+desk.road:route.path==='/history'?' · '+desk.hours+'小时':''));
const ideas=computed(()=>route.path==='/history'?['分析'+(desk.historyDate||'过去'+desk.hours+'小时')+desk.historyRoad+'拥堵变化','回看晚高峰最堵的快照']:route.path==='/workflow'?['解释当前治理方案的局限','打开仿真教学案例']:route.path==='/replay'?['解释当前仿真结果和局限','如何比较对向行程时间？']:['查看当前路况','西二环现在堵吗？','查看施工与管制事件']);
async function scroll(force=false){await nextTick();if(list.value&&(force||near.value))list.value.scrollTop=list.value.scrollHeight}
function onScroll(){const el=list.value;if(el)near.value=el.scrollHeight-el.scrollTop-el.clientHeight<70}
async function load(){try{sessions.value=await api('/sessions')}catch{ElMessage.warning("暂时无法加载历史对话")}}
function reset(){if(!desk.sending){sid.value="";messages.value=[];input.value="";desk.stage=""}}
async function history(id:string){
 if(desk.sending||locked.value)return;
 locked.value=true;
 try{
 const rows=await api('/sessions/'+id+'/messages');sid.value=id;const out:any[]=[];
 for(const r of rows){
   if(r.role==='user')out.push({user:true,text:r.content});
   if(r.role==='assistant'&&r.content)out.push({text:r.content});
   if(r.role==='tool'){let result:any={};try{result=JSON.parse(r.content)}catch{}
    out.push({runs:[{label:toolNames[r.name]||r.name,ok:result.ok??null,refs:r.refs||[],raw:r.content}]})}
 }
 messages.value=out;await scroll(true);
 }catch{ElMessage.error("读取会话失败")}finally{locked.value=false}
}
function stage(s:string){desk.stage=s;scroll()}
let latestAction:any=null
function toggleFollow(){
 desk.follow=!desk.follow
 if(!desk.follow){desk.hand++;return}
 if(latestAction)void navigate(latestAction)
 void scroll(true)
}
async function navigate(a:any,force=false){
 if(!a?.view)return
 if(!force)latestAction=a
 if(!desk.follow&&!force)return
 const path:Record<string,string>={map:"/",events:"/events",history:"/history",workflow:"/workflow",replay:"/replay"};
 const to=path[a.view];if(!to)return;
 if(a.view==='map'){desk.road=a.road||"";desk.ts=a.ts||"";desk.mapFocus=a.road||"";desk.selectedTime=a.ts||"";desk.detail=a.liveData||null}
 if(a.view==='history'){desk.hours=[6,24,168].includes(a.hours)?a.hours:24;desk.historyDate=a.date||'';desk.historySource='amap';desk.historyRoad=a.road||""}
 if(a.view==='events')desk.eventArea=a.road||"";
 await router.push({path:to,query:a.goal?{goal:a.goal}:a.replayId?{id:a.replayId}:{}});
 if(desk.follow||force)desk.revision++;
}
function toolAction(name:string,args:any){
 const view=({scan_congestion:"map",get_city_traffic:"map",get_road_traffic:"map",get_district_traffic:"map",query_local_history:"history",history_summary:"history",query_events:"events",collect_traffic_events:"events"} as Record<string,string>)[name];
 return {view,road:args.road_name||args.area||args.name||"",ts:args.ts,date:args.date,hours:args.hours||((args.days||1)*24)};
}
function continueFrom(m:any){
 const summary=m.runs.filter((r:any)=>r.ok===true||r.answer).map((r:any)=>({步骤:r.label,结果:r.answer,依据:r.refs})).slice(-6);
 void send("基于已收到的结果继续回答，不重新查询。",{question:m.query,partial:((m.resume?.partial||"")+m.text).slice(-1800),evidence:summary.length?summary:m.resume?.evidence});
}
async function send(q=input.value,resume?:any){
 const content=q.trim();if(!content||desk.sending||locked.value)return;
 const context={resume,date:route.path==='/history'?desk.historyDate:'',source:route.path==='/history'?desk.historySource:'',page:desk.page,ts:route.path==='/'?desk.ts:"",road:route.path==='/'?desk.road:route.path==='/history'?desk.historyRoad:"",hours:desk.hours,
   focus:route.path==='/workflow'?desk.workflow:route.path==='/replay'?desk.replayId:""};
 if(!resume){desk.follow=true;latestAction=null}
 desk.open=true;desk.sending=true;desk.unread=false;seconds.value=0;near.value=true;
 timer=window.setInterval(()=>seconds.value++,1000);ctrl=new AbortController();
 input.value="";messages.value.push({user:true,text:content});
 const m=reactive<any>({runs:[],text:"",error:"",query:resume?.question||content,resume});messages.value.push(m);
 stage("准备会话");
 try{
  if(!sid.value){const s=await api("/sessions",{method:"POST"});sid.value=s.id;sessions.value.unshift(s)}
  const done=await streamSse("/chat",{session_id:sid.value,content,context},{
    onStart(){stage("理解问题")},
    onEvent(ev){
     if(ev.type==="progress")stage(ev.text);
     if(ev.type==="round_end"&&m.text){m.runs.push({label:"阶段小结",answer:m.text,ok:true});m.text=""}
     if(ev.type==="action"){
       m.runs.push({label:ev.title,ok:true,answer:ev.answer,refs:ev.refs,action:ev});
       stage(ev.title);void navigate(ev);
     }
    },
    onDelta(c){m.text+=c;stage("整理回答")},
    onToolStart(name,args){
      const a=toolAction(name,args);const label=toolNames[name]||name;
      m.runs.push({name,label,action:a,args,what:args.road_name||args.area||args.query||args.name||""});stage(label);void navigate(a);
    },
    onToolResult(name,ok,result,ev){
      const r=[...m.runs].reverse().find((x:any)=>x.name===name&&x.ok===undefined);if(!r)return;
      r.ok=ok;r.raw=result;r.refs=ev?.refs||[];
      let d:any;try{d=JSON.parse(result).data}catch{}
      if(name==="get_road_traffic"){
        r.action.liveData={road:r.args.road_name,index:d?.["状态值"],desc:d?.["概览描述"]||d?.["整体状态"]||r.refs[0]?.text,time:ev?.ts||new Date().toLocaleTimeString(),ok};
        void navigate(r.action);
      }
      if(d?.replay_id){r.action={view:"replay",replayId:d.replay_id};void navigate(r.action)}
      if(name==="collect_traffic_events"&&ok&&desk.follow)desk.revision++;
      stage(ok?"核对查询结果":"检查缺失信息");
    },
    onDone(ev){if(ev.content)m.text=ev.content},
    onError(message){m.error=message}
  },{signal:ctrl.signal});
  if(!done&&!m.error)m.error="响应流提前结束，已保留收到的内容。";
 }catch(e:any){m.error=e.name==='AbortError'?"已停止本轮回答。":e.message?.startsWith("请求失败")?e.message:e.name==="TypeError"&&/fetch|network|load failed/i.test(e.message)?"与本机服务的连接中断。":"响应处理失败（"+e.name+"）。"}
 finally{
   for(const r of m.runs)if(r.ok===undefined)r.ok=null;
   clearInterval(timer);desk.sending=false;desk.unread=!desk.open;desk.stage="";m.elapsed=seconds.value;void load();scroll()
 }
}
watch(()=>desk.seq,()=>{input.value=desk.draft;if(desk.auto&&!desk.sending)void send();else box.value?.focus()});
watch(()=>desk.open,v=>{if(v){scroll(true);nextTick(()=>box.value?.focus())}});
onMounted(()=>{load();if(desk.draft)input.value=desk.draft});
onBeforeUnmount(()=>clearInterval(timer));
</script>
<template>
<aside class="copilot" :class="{thinking:desk.sending}">
 <div class="aihead"><el-icon><MagicStick/></el-icon><strong>交通助手</strong><span class="wave" aria-hidden="true"><i v-for="i in 15" :key="i" :style="{height:4+14*Math.sin(i*.7)**2+'px',animationDelay:-i*.13+'s'}"/></span><button @click="desk.open=false" title="收起，任务继续"><el-icon><Close/></el-icon></button></div>
 <div class="session"><el-select :model-value="sid" :disabled="desk.sending||locked" @change="history" placeholder="历史对话" size="small"><el-option v-for="s in sessions" :key="s.id" :label="s.title" :value="s.id"/></el-select>
 <el-button size="small" :disabled="desk.sending||locked" :icon="Plus" @click="reset">新对话</el-button></div>
 <div ref="list" class="log" @scroll="onScroll">
   <div v-if="!messages.length" class="welcome"><h2>想了解哪里的路况？</h2><p>我可以帮你定位道路、对照历史数据、查找施工公告。我会跟随分析步骤切换页面，你可以随时暂停跟随。</p>
   <button v-for="q in ideas" :key="q" @click="send(q)">{{q}}　↗</button></div>
   <article v-for="(m,i) in messages" :key="i">
     <div v-if="m.user" class="question">{{m.text}}</div>
     <template v-else>
       <section v-for="(r,j) in m.runs" :key="j" class="run">
        <div class="rtitle"><b>{{r.ok===undefined?'◌':r.ok===false?'!':r.ok===null?'·':'✓'}} {{r.label}}</b><button v-if="r.action?.view" @click="navigate(r.action,true)">{{viewNames[r.action.view]}} ↗</button></div>
        <small v-if="r.what">{{r.what}}</small>
        <p v-if="r.answer&&r.answer!==m.text">{{r.answer}}</p>
        <div v-if="r.ok===undefined">执行中…</div>
        <div v-if="r.ok===false" class="err">本次未取得有效结果</div>
        <details v-for="(ref,k) in r.refs" :key="k"><summary>[{{Number(k)+1}}] {{ref.title}}</summary><p>{{ref.text}}</p><a v-if="ref.url" :href="ref.url" target="_blank" rel="noopener noreferrer">查看原文 ↗</a></details>
        <details v-if="r.raw"><summary>查看原始数据</summary><pre>{{r.raw}}</pre></details>
       </section>
       <div v-if="m.text" class="reply" v-html="md.render(m.text)"/>
       <p v-if="m.error" class="err">{{m.error}} <template v-if="!desk.sending"><button v-if="m.resume||m.text||m.runs?.some((r:any)=>r.ok||r.answer)" @click="continueFrom(m)">用已有结果续答</button><button @click="send(m.query)" title="重新发送问题，可能再次调用工具">重新提问</button></template></p>
     </template>
   </article>
 </div>
 <div v-if="desk.sending" class="status" role="status"><i class="pulse"/>{{desk.follow?desk.stage:"手动浏览 · "+desk.stage}} · {{seconds}}s<button @click="toggleFollow">{{desk.follow?'暂停跟随':'恢复跟随'}}</button></div>
 <footer><div class="context">当前 · {{current}} <button v-if="!near" @click="scroll(true)">回到最新 ↓</button></div>
 <div class="compose"><textarea ref="box" v-model="input" placeholder="输入问题，Enter 发送" rows="2" @keydown.enter.exact="e=>{if(!e.isComposing){e.preventDefault();send()}}"/>
 <button v-if="desk.sending" @click="ctrl?.abort()">停止</button><button v-else :disabled="!input.trim()||locked" @click="send()" aria-label="发送"><el-icon><Top/></el-icon></button></div>
 <div class="context"><button @click="navigate({view:'workflow',goal:input||[...messages].reverse().find(m=>m.user)?.text},true)">转为治理任务 →</button><button @click="$router.push('/config')">设置</button></div>
 </footer>
</aside>
</template>
<style scoped>
.copilot{width:clamp(342px,29vw,460px);display:flex;flex-direction:column;min-height:0;overflow:hidden;background:#f4f9ff;border:1px solid #fff;border-radius:16px;box-shadow:0 12px 42px #062d5925;flex:none;color:#173b5a}
button{border:none;background:none;color:#1161a3;padding:0}
.aihead,.session,.compose,.status,.rtitle,.context{display:flex;align-items:center;gap:9px}
.aihead{background:linear-gradient(110deg,#082844,#095f9c);color:white;font-size:16px;padding:16px 18px}
.aihead button{margin-left:auto;color:white;font-size:18px}
.session,footer{padding:12px 14px;background:white}
.log{flex:1;overflow:auto;padding:12px 16px;min-height:0;overflow-wrap:anywhere}
.welcome{padding:18px 4px}.welcome h2{font-size:18px}.welcome p{color:#526e84}
.welcome button{display:block;margin:9px 0;background:white;border:1px solid #d8e8f4;padding:11px 15px;border-radius:10px}
.question{background:#125c9b;color:white;margin:10px 0 16px auto;width:fit-content;max-width:94%;border-radius:15px 15px 3px 15px;padding:11px 14px;white-space:pre-wrap}
.run{background:white;border:1px solid #d7e6f2;border-radius:10px;margin-bottom:7px;font-size:12px;padding:10px 12px;line-height:1.7}
.run p{margin:6px 0}.rtitle,.context{justify-content:space-between}.rtitle b{color:#126591}
summary{cursor:pointer;color:#396882;padding:3px 0}
pre,.reply :deep(pre){max-height:170px;overflow:auto;white-space:pre-wrap;word-break:break-all;background:#edf4fb;padding:7px}
.reply{line-height:1.72;font-size:13px;overflow:auto;overflow-wrap:anywhere}.reply :deep(h1),.reply :deep(h2),.reply :deep(h3),.reply :deep(h4){font-size:14px;line-height:1.55;margin:12px 0 5px}.reply :deep(p),.reply :deep(ul),.reply :deep(ol){margin:6px 0}.reply :deep(> :first-child){margin-top:0}.reply :deep(ul),.reply :deep(ol){padding-left:21px}
.status{font-size:12px;padding:10px;color:#1260a0}.status button{margin-left:auto}
.compose{align-items:flex-end;border:1px solid #aacce4;background:#f8fcff;border-radius:12px;padding:9px;margin:7px 0}
textarea{resize:none;flex:1;min-width:0;border:0;outline:0;background:none;color:#173b5a}
.compose button{background:#1167ac;color:white;border-radius:9px;padding:7px 10px}
button:disabled{opacity:.45}.context{font-size:12px;color:#5e7287}.err{color:#b34423}
</style>
