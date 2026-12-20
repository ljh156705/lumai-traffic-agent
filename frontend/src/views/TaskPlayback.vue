<script setup lang="ts">
import {ref,computed,onBeforeUnmount} from 'vue';
import MarkdownIt from 'markdown-it';
const props=defineProps<{nodes:any[],feed:any[],goal:string,labels:Record<string,string>}>();
const emit=defineEmits(['close','compare','report']);
const md=new MarkdownIt({html:false});
const idx=ref(0),playing=ref(false),pace=ref(4);
const current=computed(()=>props.nodes[idx.value]);
const tools=computed(()=>props.feed.filter(e=>e.node===current.value.node_key&&e.type==='tool_result'));
let timer=0;
function pause(){clearInterval(timer);playing.value=false}
function select(i:number){pause();idx.value=i}
function play(){
 if(playing.value)return pause()
 if(idx.value>=props.nodes.length-1)idx.value=0
 playing.value=true
 timer=window.setInterval(()=>{if(idx.value<props.nodes.length-1)idx.value++;else pause()},pace.value*1000)
}
onBeforeUnmount(pause)
play()
</script>
<template>
<section class="player">
 <header><b>执行记录回放 · {{idx+1}} / {{nodes.length}}</b>
 <select aria-label="每步停留时间" v-model="pace" @change="pause"><option v-for="s in [2,4,6,10]" :key="s" :value="s">每步 {{s}} 秒</option></select>
 <button @click="play">{{playing?'暂停回放':idx===nodes.length-1?'重新播放':'继续播放'}}</button>
 <button @click="emit('close')">退出回放</button></header>
 <div class="objective">{{goal}}</div>
 <nav><button v-for="(n,i) in nodes" :key="n.node_key" :class="{sel:i===idx,past:i<idx}" @click="select(i)"><small>0{{i+1}}</small>{{n.title}}</button></nav>
 <article :key="idx">
 <aside><b>{{current.title}}</b><p>{{current.started_at?.slice(11)}} — {{current.finished_at?.slice(11)}}</p>
 <div v-for="(t,j) in tools" :key="j"><strong>{{labels[t.name]||t.name}}</strong><p>{{String(t.summary||'').slice(0,135)}}</p></div>
 <p v-if="!tools.length">{{idx?'使用上游节点结果':'任务输入'}}</p></aside>
 <main class="markdown">
 <template v-if="current.node_key==='plan' && current.output?.json?.schemes">
 <div v-for="s in current.output.json.schemes" :key="s.name"><strong>{{s.name}}</strong><p>{{s.rationale}}</p></div>
 </template>
 <template v-else-if="current.output?.json?.engine==='qualitative'">
 <b>定性评审</b><p>{{current.output.json.caveat}}</p><div v-html="md.render(current.output.json.reason || '')" />
 </template>
 <template v-else-if="current.node_key==='review' && current.output?.json?.comparison">
 <b>{{current.output.json.corridor?.name}} · {{current.output.json.engine}} 合成走廊</b>
 <p v-for="r in current.output.json.comparison" :key="r.scheme">{{r.scheme}}　{{r.speed_kmh}} km/h　延误 {{r.delay_min}} 分钟</p><div v-html="md.render(current.output.json.reason || '')" />
 </template>
 <div v-else v-html="md.render(String(current.output?.note||current.output?.content||'此节点没有可回放的输出'))"/>
 </main></article>
 <footer>按节点回放已保存的结果，不会重新发起查询。<button @click="emit('compare')">查看方案对比</button><button @click="emit('report')">打开治理报告</button></footer>
</section>
</template>
<style scoped>
.player{padding:18px;background:white;border-radius:15px;color:#173a5b}
header,footer{display:flex;gap:9px;align-items:center;flex-wrap:wrap}header b{margin-right:auto;font-size:18px}
button,select{padding:8px 12px;border:0;border-radius:8px;background:#edf4fb;color:#155488;cursor:pointer;font:inherit}
button:hover{background:#d4edff}.objective{margin:16px 0;line-height:1.65}
nav{display:grid;grid-template-columns:repeat(7,minmax(96px,1fr));gap:8px;overflow:auto}
nav button{padding:13px 3px;font-weight:bold;transition:all .35s}small{display:block;margin-bottom:5px;font-weight:400}
.past{background:#ddf6f3;color:#096864}.sel,footer button:last-child{background:linear-gradient(115deg,#113d76,#087ec0);color:white}
article{display:grid;grid-template-columns:27% 1fr;gap:18px;margin:16px 0;animation:appear .38s ease-out}
aside,main{height:clamp(245px,40vh,430px);overflow:auto;padding:18px;border-radius:12px;line-height:1.65;background:#f2f7fc;overflow-wrap:anywhere}
aside{background:#102e50;color:#e9f7ff;font-size:13px}aside b{font-size:17px}aside strong{color:#76e6fa}
main{font-size:15px}main :deep(p){margin:6px 0 14px}footer{font-size:13px;color:#526d87}footer button:first-child{margin-left:auto}
@keyframes appear{from{opacity:.45;transform:translateY(6px)}}
@media(max-width:670px){article{grid-template-columns:1fr}aside{height:auto;max-height:118px}}
</style>
