<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import catalog from "../knowledgeCatalog.json";
import {Reading,Search,Upload,Link,Document,Delete} from "@element-plus/icons-vue";
import { api } from "../api";

const groups=["国家标准","行业标准","北京地标","政策法规","研究文献","技术指南","北京案例"]
const kind=ref("全部")
const topic=ref("")
const filter=ref("")
const selected=ref<any>(null)
const resultBox=ref<HTMLElement>()
const questions=["北京占道施工交通组织","绿波协调信号配时","公交专用道设置条件","潮汐车道适用什么条件","仿真模型校准"]
const docs = ref<any[]>([]);
const fileInput = ref<HTMLInputElement>();
const hits = ref<any[]>([]);
const query = ref("北京占道施工交通组织");
const uploading = ref(false);
const searching = ref(false);
const totalChunks = computed(() => docs.value.reduce((s, d) => s + (d.n_chunks || 0), 0));

const records=computed(()=>docs.value.map(d=>{
 const seeded=/(^|[\\/])knowledge_seed[\\/]/.test(d.source_path||"")
 const r=seeded?catalog.find(row=>row.stem===d.title):undefined
 return {...d,...r,kind:r?.kind||"其他资料",label:r?.title||d.title.replace(/^0[123]_/,""),seeded}
}))
const counts=(k:string)=>records.value.filter(d=>d.kind===k).length
const standardCount=computed(()=>groups.slice(0,3).reduce((n,g)=>n+counts(g),0))
const topics=computed(()=>Array.from(new Set<string>(records.value.map(d=>d.topic).filter(Boolean))))
const shown=computed(()=>records.value.filter(d=>(kind.value==="全部"||d.kind===kind.value)&&(!topic.value||d.topic===topic.value)&&[d.title,d.code,d.org,d.label].join(' ').toLowerCase().includes(filter.value.trim().toLowerCase())).sort((a,b)=>groups.concat("其他资料").indexOf(a.kind)-groups.concat("其他资料").indexOf(b.kind)||a.label.localeCompare(b.label,'zh')))
const cards=computed(()=>selected.value?[selected.value]:hits.value.map(h=>({...records.value.find(d=>d.id===h.doc_id),fragment:h.content})))
let seq=0
function inspect(d:any){
 if(!d.url){query.value=d.label;void search();return}
 seq++;searching.value=false;selected.value=d
 resultBox.value?.scrollTo(0,0)
}
function choose(k:string){kind.value=k;topic.value="";filter.value=""}
// 命中片段是 Markdown 切片，直接显示会满屏星号井号；这里只去掉标记、按纯文本展示
function plain(text: string) {
  return (text || "")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/^\s{0,3}#{1,6}\s*/gm, "")
    .replace(/^\s*[-*]\s+/gm, "• ")
    .replace(/\s*\n\s*/g, " ")
    .trim();
}

async function load() {
  selected.value=null;hits.value = [];
  docs.value = await api("/knowledge/documents");
}

async function onFile(e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  uploading.value = true;
  try {
    const fd = new FormData();
    fd.append("file", file);
    const resp = await fetch("/api/knowledge/upload", { method: "POST", body: fd });
    if (!resp.ok) {
      const body = await resp.json().catch(() => ({}));
      throw new Error(body.detail || `HTTP ${resp.status}`);
    }
    const r = await resp.json();
    ElMessage.success(`已入库：${r.title}，${r["分块数"]} 个分块`);
    choose("全部");await load();
  } catch (err: any) {
    ElMessage.error(`上传失败：${err.message}`);
  } finally {
    uploading.value = false;
    input.value = "";
  }
}

async function search() {
  if (!query.value.trim()) return;
  selected.value=null;const id=++seq;hits.value = [];resultBox.value?.scrollTo(0,0)
  searching.value = true;
  try {
    const r = await api("/knowledge/search", { method: "POST", body: JSON.stringify({ query: query.value, top_k: 5 }) });
    if(id===seq)hits.value = r["片段"] || [];
  } catch (err: any) {
    ElMessage.error(`检索失败：${err.message}`);
  } finally {
    if(id===seq)searching.value = false;
  }
}

async function remove(d: any) {
  try {
    await ElMessageBox.confirm(`确定删除「${d.title}」及其 ${d.n_chunks} 个分块？`, "删除文档", { type: "warning" });
  } catch {
    return;
  }
  await api(`/knowledge/documents/${d.id}`, { method: "DELETE" });
  await load();await search();
}

onMounted(async () => {
  await load();
  await search();
});
</script>

<template>
 <div class="page kb">
  <header class="mastkb">
   <div><h1><el-icon><Reading/></el-icon>交通治理知识库</h1><p>{{docs.length}} 份资料　·　{{totalChunks}} 个检索片段　·　{{topics.length}} 个主题</p></div>
   <div class="numbers">
    <div><b>{{standardCount}}</b> 项标准</div>
    <button v-for="k in groups.slice(0,3)" :key="k" @click="choose(k)"><b>{{counts(k)}}</b>{{k==='北京地标'?'北京地方标准':k}}</button>
   </div>
  </header>
  <section class="library">
   <div class="dusk-card pane">
    <div class="line">
      <h2>资料目录</h2><span>{{shown.length}} 份</span>
      <input ref="fileInput" type="file" accept=".md,.txt,.docx" hidden @change="onFile"/>
      <el-button link type="primary" :icon="Upload" :loading="uploading" @click="fileInput?.click()" title="支持 Markdown、TXT 和 Word 文档">上传文档</el-button>
    </div>
    <div class="filters">
     <el-select v-model="kind" aria-label="资料类型"><el-option v-for="k in ['全部',...groups,'其他资料']" :key="k" :label="k==='全部'?'全部类型':k==='北京地标'?'北京地方标准':k" :value="k"/></el-select>
     <el-select v-model="topic" clearable placeholder="全部主题" aria-label="主题"><el-option v-for="t in topics" :key="t" :value="t"/></el-select>
    </div>
    <el-input v-model="filter" clearable :prefix-icon="Search" placeholder="按标准编号、名称或机构筛选"/>
    <div class="scroll">
     <div v-for="d in shown" :key="d.id" class="doc" :class="{picked:selected?.id===d.id}">
      <button class="entry" @click="inspect(d)">
       <small><span :class="{local:d.kind==='北京地标'}">{{d.kind==='北京地标'?'北京地方标准':d.kind}}</span>{{d.code||d.n_chunks+' 个片段'}}</small>
       <strong>{{d.label}}</strong>
      </button>
      <el-button v-if="!d.seeded" link :icon="Delete" aria-label="删除上传文档" @click="remove(d)"/>
     </div>
     <p v-if="!shown.length" class="empty">未找到匹配资料 <el-button link type="primary" @click="choose('全部')">清空筛选</el-button></p>
    </div>
   </div>
   <div class="dusk-card pane">
    <div class="line"><h2>专业检索</h2><span>全库查询</span>
     <el-button v-if="selected" link type="primary" @click="selected=null">返回检索结果</el-button>
    </div>
    <form class="search" @submit.prevent="search">
     <el-input v-model="query" clearable :prefix-icon="Search" placeholder="输入道路治理问题或标准编号"/>
     <el-button native-type="submit" type="primary" :loading="searching">检索</el-button>
    </form>
    <div class="ideas"><button v-for="q in questions" :key="q" :class="{current:q===query&&!selected}" @click="query=q;search()">{{q}}</button></div>
    <div ref="resultBox" class="scroll results" v-loading="searching">
     <article v-for="(h,i) in cards" :key="i">
      <small><span>{{h.kind==='北京地标'?'北京地方标准':h.kind}}</span>{{h.code}}<em>{{h.topic}}</em></small>
      <h3>{{h.label}}</h3>
      <template v-if="h.url">
       <div class="meta">{{h.org}}　{{h.date}} 发布 <template v-if="h.start"> · {{h.start}} 实施</template></div>
       <p>{{h.scope}}</p>
       <div class="note"><b>路脉研判提示</b>{{h.advice}}</div>
       <div class="refs"><a :href="h.url" target="_blank" rel="noopener noreferrer"><el-icon><Link/></el-icon>{{h.start?'标准信息':'查看出处'}} ↗</a>
       <a v-if="h.doc" :href="h.doc" target="_blank" rel="noopener noreferrer"><el-icon><Document/></el-icon>原文 PDF ↗</a>
       <span v-if="h.start">条文以正式文本为准</span></div>
      </template>
      <p v-else>{{plain(h.fragment||'')}}</p>
     </article>
     <p v-if="!cards.length&&!searching" class="empty">没有检索到相关内容，请更换关键词。</p>
    </div>
   </div>
  </section>
 </div>
</template>
<style scoped>
.kb,.pane{display:flex;flex-direction:column;min-height:0;overflow:hidden}
.kb{gap:12px;color:#143352}
.mastkb,.numbers,.numbers>*,.line,.filters,.search,.ideas,.refs,.refs a,.doc,small,h1{display:flex;align-items:center;gap:9px}
.mastkb{justify-content:space-between;padding:16px 23px;border-radius:12px;color:white;background:radial-gradient(ellipse at 70% 0,#067cac66,transparent 65%),linear-gradient(106deg,#0b2443,#0b4d7c)}
h1,h2,h3,p{margin:0}h1{font-size:21px;letter-spacing:1px}h1 i{color:#8deaff}
.mastkb p{font-size:12px;color:#c4e4f7;margin-top:6px}
button{color:inherit;border:none;background:none;padding:0}
.numbers{gap:0}.numbers>*{flex-direction:column;gap:0;color:#c5e2fa;padding:0 clamp(10px,1.7cqw,28px);font-size:12px;border-left:1px solid #ffffff2b}
.numbers b{color:white;font:600 26px/1.25 "Segoe UI",sans-serif}.numbers>div b,.numbers button:hover b{color:#7aeaff}
.library{display:grid;grid-template-columns:minmax(306px,35fr) minmax(0,65fr);gap:12px;min-height:0;flex:1}
.pane{padding:15px 17px 0;gap:11px}
.line{font-size:12px;color:#677f99}.line button{margin-left:auto;font-size:13px}
h2{font-size:16px;color:#142e49}
.scroll{overflow:auto;scrollbar-width:thin;min-height:0;flex:1}
.doc{border-top:1px solid #e5edf5;padding:0 6px}.doc:hover,.picked{background:#f1f8ff}
.entry{text-align:left;flex:1;padding:12px 1px;overflow-wrap:anywhere}
small{font-size:12px;color:#536f8e;flex-wrap:wrap;gap:6px}
small span{border-radius:5px;padding:2px 6px;font-size:11px;color:#1167aa;background:#eaf4ff}
small .local{color:#0b756d;background:#e3f7f5}
em{font-style:normal;margin-left:auto}
.entry strong{display:block;font-size:13px;margin-top:6px}
.ideas,.refs{flex-wrap:wrap;gap:6px}
.ideas button{font-size:12px;background:#f3f6fa;border-radius:6px;padding:4px 8px;color:#4c6886}
.ideas .current,.ideas button:hover{color:#075fa5;background:#e2f2ff}
article{padding:15px 3px;border-top:1px solid #deebf5;overflow-wrap:anywhere}
h3{font-size:16px;margin:6px 0}.meta,.refs{font-size:12px;color:#617892}
article p,.note,.empty{font-size:13px;line-height:1.75;color:#3b546c;margin-top:8px}
.note{background:#f1f7ff;border-left:3px solid #4f98dc;padding:8px 12px;border-radius:0 7px 7px 0}
.note b{color:#075eab;margin-right:9px}.refs{margin-top:10px;gap:14px}.refs a{gap:4px;text-decoration:none}.refs a:hover{text-decoration:underline}.refs span{margin-left:auto}
@container main (max-width:760px){.kb{overflow:auto}.mastkb{flex-direction:column;align-items:flex-start;padding:14px}.numbers{width:100%;justify-content:space-around}.numbers>*{padding:0 6px;border:0}.library{display:flex;flex-direction:column-reverse;flex:none}.pane{height:480px;padding:12px}.mastkb h1{font-size:18px}}
@media(max-height:630px){.kb{overflow:auto}.library{min-height:440px}}
</style>
