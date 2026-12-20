<script setup lang="ts">
import {ref, computed, watch} from "vue";
import {useRoute,useRouter} from "vue-router";
import {Setting,MagicStick,ArrowDown} from "@element-plus/icons-vue";
import CityBanner from './CityBanner.vue';
import ChatView from "./views/ChatView.vue";
import {desk,ask} from "./desk";
const route=useRoute(),router=useRouter();
const items=[["/","路网监测"],["/history","历史趋势"],["/workflow","治理推演"]];
const more=[["/events","交通事件"],["/replay","仿真回放"],["/knowledge","治理知识库"],["/memory","经验管理"],["/config","系统设置"]];
const title=computed(()=>[...items,...more].find(i=>i[0]===route.path)?.[1]||"路网监测");
const input=ref("");
function submit(){if(input.value.trim()){ask(input.value.trim(),true);input.value=""}else ask()}
function go(path:string){router.push(path)}
watch(()=>route.fullPath,()=>{
  desk.page=title.value;
  if(route.path==="/chat"){ask(String(route.query.prompt||""));router.replace("/")}
},{immediate:true});
</script>
<template>
<div class="studio" :class="{withAI:desk.open}">
<header class="mast">
 <router-link to="/" class="brand" aria-label="路脉 · 交通研判智能体，返回首页">
   <img src="/assets/lumai-road.svg" width="40" height="37" alt=""/>
   <b>路脉</b><span>交通研判智能体</span>
 </router-link>
 <nav><button v-for="[path,label] in items" :key="path" @click="go(path)" :class="{active:route.path===path}">{{label}}</button>
 <el-dropdown trigger="click" @command="go">
 <button :class="{active:more.some(m=>m[0]===route.path)}">更多应用 <el-icon><ArrowDown/></el-icon></button>
 <template #dropdown><el-dropdown-menu><el-dropdown-item v-for="[path,label] in more" :command="path" :key="path">{{label}}</el-dropdown-item></el-dropdown-menu></template>
 </el-dropdown></nav>
 <button class="bot" @click="desk.open?desk.open=false:ask()" :title="desk.stage"><i v-if="desk.sending" class="pulse"/><el-icon v-else><MagicStick/></el-icon>{{desk.sending?'正在研判':desk.unread?'查看回答':'AI 助手'}}</button>
</header>
<div class="shell">
<main class="main">
 <CityBanner v-if="route.path==='/'">
 <div class="intro"><div class="eyebrow"><span class="beacon"/>北京 <span class="divider"/> 交通运行分析</div>
 <h1>城市交通拥堵分析与治理</h1>
 <form @submit.prevent="submit"><el-icon><MagicStick/></el-icon><input v-model="input" aria-label="输入交通分析需求" placeholder="输入道路名称、时段及分析需求" /><button :disabled="desk.sending">{{desk.sending?'处理中':'开始分析 →'}}</button></form>
 <div class="examples"><button @click="ask('回看晚高峰最堵的时刻',true)">晚高峰回放</button><button @click="ask('查看过去24小时最堵的时段',true)">拥堵时段分析</button><button @click="ask('查看施工与管制事件',true)">施工管制核查</button></div>
 </div></CityBanner>
 <div v-else-if="route.path!=='/events'" class="subnav"><button @click="go('/')">路网监测</button> / {{title}} <span v-if="route.path==='/workflow'"><button @click="go('/replay')">查看仿真回放 →</button></span></div>
 <router-view v-slot="{Component}"><keep-alive include="WorkflowView"><component :is="Component"/></keep-alive></router-view>
</main>
<ChatView v-show="desk.open"/>
</div>

</div>
</template>
