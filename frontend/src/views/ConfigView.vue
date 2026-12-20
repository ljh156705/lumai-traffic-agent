<script setup lang="ts">
import { onBeforeUnmount, onMounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api } from "../api";

const stats=ref<any>({usage:[],enabled:false});
const busy=ref(false);
let job:number;
async function readStats(){stats.value=await api("/collection")}
async function toggle(enabled:boolean){
  if(enabled){
    try{
      await ElMessageBox.confirm("每轮查询 5 个区域。全天约需 640 次圆形路况请求，超过当前账号每天 100 次的额度，可能导致当天无法再查询实时路况。","确认开启定时采集？",{confirmButtonText:"仍要开启",cancelButtonText:"保持关闭",type:"warning"})
    }catch{return}
  }
  busy.value=true;
  try{
    await api("/config",{method:"PUT",body:JSON.stringify({update:{collector:{enabled}}})});
    await readStats();
    ElMessage.success(enabled?"已开启分时采集，到下个采样点自动执行":"已关闭定时采集");
  }catch{ElMessage.error("设置失败，请刷新确认")}finally{busy.value=false}
}
function circleUsage(){
  return stats.value.usage.find((u:any)=>u.provider==='amap'&&u.service==='/v3/traffic/status/circle')?.today||0
}
function usage(name:string,key:string){
  return stats.value.usage.filter((u:any)=>u.provider===name).reduce((n:number,u:any)=>n+u[key],0)
}
onBeforeUnmount(()=>clearInterval(job));

const loading = ref(true);
const saving = ref(false);
import KeyField from "../KeyField.vue";

const form = reactive({
  llm: { base_url: "", api_key: "", model: "", temperature: 0.7, max_tokens: 4096 },
  embedding: { base_url: "", api_key: "", model: "" },
  amap: { key: "", sig_private_key: "" } as Record<string,string>,
  traffic: { provider: "amap" },
  anysearch: { endpoint: "", api_key: "" },
  memory: { cross_session_enabled: true },
  collector: { city_adcode: "110000", city_name: "北京", interval_minutes: 5 },
  patrol: { enabled: true, times: ["07:30", "17:00"] },
  sim: { engine: "auto", sumo_home: "" },
});



const slots=ref<number[]>([])
const options=Array.from({length:9},(_,i)=>i+2)
function addKey(){
 const n=options.find(i=>!slots.value.includes(i))
 if(n){slots.value.push(n);slots.value.sort((a,b)=>a-b)}
}
function removeKey(n:number){
 form.amap['key_'+n]=''
 form.amap['sig_private_key_'+n]=''
 slots.value=slots.value.filter(i=>i!==n)
}
onMounted(async () => {
  await readStats();job=window.setInterval(()=>{if(!busy.value)void readStats()},30000);
  const cfg = await api("/config");
  Object.assign(form.llm, cfg.llm);
  Object.assign(form.embedding, cfg.embedding);
  Object.assign(form.amap, cfg.amap);slots.value=options.filter(i=>cfg.amap["key_"+i]);
  Object.assign(form.traffic, cfg.traffic);
  Object.assign(form.anysearch, cfg.anysearch);
  Object.assign(form.memory, cfg.memory);
  
  Object.assign(form.patrol, cfg.patrol);
  Object.assign(form.sim, cfg.sim);
  loading.value = false;
});

async function save() {
  saving.value = true;
  try {
    const saved=await api("/config", { method: "PUT", body: JSON.stringify({ update: JSON.parse(JSON.stringify(form)) }) });
    for(const k of ["llm","amap","embedding","anysearch"] as const)Object.assign(form[k],saved.config[k]);
    slots.value=options.filter(i=>form.amap["key_"+i]);ElMessage.success("配置已保存");
  } catch (e: any) {
    ElMessage.error(`保存失败：${e.message}`);
  } finally {
    saving.value = false;
  }
}

async function testLlm() {
  try {
    const resp = await api("/config/test_llm", { method: "POST", body: JSON.stringify(form) });
    if (resp.ok) ElMessage.success(`连通成功：${resp.reply}`);
    else ElMessage.error(`失败：${resp.error}`);
  } catch (e: any) {
    ElMessage.error(`测试失败：${e.message}`);
  }
}
</script>

<template>
  <div class="page" v-loading="loading">
    <div class="page-title">系统配置 <span class="tag">密钥由 Windows 加密保存。点击「查看」后在本机确认，15 秒后自动隐藏。</span></div>

    <section class="dusk-card control">
      <div class="switchline"><div><b>定时采集路况</b><p>{{stats.enabled?'按北京时间自动采集 · 当前每 '+stats.interval+' 分钟一次':'按需查询 · 通过首页「查询实时路况」或交通助手发起'}}</p></div>
        <el-switch aria-label="定时采集路况" :model-value="stats.enabled" :disabled="busy||loading" inline-prompt active-text="已开启" inactive-text="已关闭" size="large" @change="toggle"/>
      </div>
      <div class="periods"><div>07–10 · 17–20 <strong>每 5 分钟</strong></div><div>其余日间时段 <strong>每 15 分钟</strong></div><div>22–次日 06 <strong>每 30 分钟</strong></div></div>
      <p>每轮查询 5 个区域，全天约需 640 次圆形路况请求。当前账号每日限额为 100 次，建议保持按需查询。</p>
      <div class="switchline"><b>本机调用记录</b><el-button link @click="readStats">刷新统计</el-button></div>
      <div class="periods"><div>圆形区域路况 <strong>今日 {{circleUsage()}} 次</strong></div><div>所有高德接口合计 <strong>今日 {{usage('amap','today')}} 次</strong></div></div>
      <details><summary>查看明细 · 本机仅统计启用计数后的请求，包含失败请求。账号用量以高德控制台为准。</summary>
        <p v-for="u in stats.usage" :key="u.provider+u.service">{{u.provider}} {{u.service}} · 今日 {{u.today}} / 本月 {{u.month}}</p>
      </details>
    </section>
    <div class="cfg-grid">
      <!-- 模型 -->
      <div class="dusk-card cfg-card">
        <div class="cfg-title">大模型 API <el-button size="small" link type="primary" @click="testLlm">测试连通</el-button></div>
        <el-form label-width="86px" label-position="left">
          <el-form-item label="接口地址">
            <el-input v-model="form.llm.base_url" placeholder="https://api.modelverse.cn/v1" />
          </el-form-item>
          <el-form-item label="模型名">
            <el-input v-model="form.llm.model" placeholder="deepseek-v4.1-flash-1214 / deepseek-chat / qwen-plus" />
          </el-form-item>
          <el-form-item label="API Key">
            <KeyField field="llm.api_key" v-model="form.llm.api_key" placeholder="输入大模型 API Key" />
          </el-form-item>
          <el-form-item label="回答随机性">
            <el-slider v-model="form.llm.temperature" :min="0" :max="1" :step="0.1" style="width: 100%" />
          </el-form-item>
        </el-form>
      </div>

      <!-- Embedding -->
      <div class="dusk-card cfg-card">
        <div class="cfg-title">文档检索模型 <span class="cfg-note">用于查找相关资料</span></div>
        <el-form label-width="86px" label-position="left">
          <el-form-item label="接口地址">
            <el-input v-model="form.embedding.base_url" placeholder="https://open.bigmodel.cn/api/paas/v4" />
          </el-form-item>
          <el-form-item label="模型名">
            <el-input v-model="form.embedding.model" placeholder="embedding-3" />
          </el-form-item>
          <el-form-item label="API Key">
            <KeyField field="embedding.api_key" v-model="form.embedding.api_key" placeholder="选填，预置资料支持本地检索" />
          </el-form-item>
        </el-form>
      </div>

      <!-- 数据源 -->
      <div class="dusk-card cfg-card">
        <div class="cfg-title">数据源密钥</div>
        <el-form label-width="120px" label-position="left">
          <el-form-item label="高德 Key">
            <KeyField field="amap.key" v-model="form.amap.key" placeholder="高德 Web 服务密钥" />
          </el-form-item>
          <el-form-item label="高德签名私钥">
            <KeyField field="amap.sig_private_key" v-model="form.amap.sig_private_key" placeholder="仅启用数字签名时填写" />
          </el-form-item>
          <div style="padding:12px 14px;background:#f2f8fd;border-radius:10px;margin-bottom:18px">
            <div style="display:flex;align-items:center;justify-content:space-between">
              <b>路况请求轮询</b>
              <el-button size="small" :disabled="slots.length>=9" @click="addKey">＋ 添加 Key</el-button>
            </div>
            <p style="color:#456680;font-size:13px;line-height:1.65">每次路况查询轮换一个 Key，同一轮的多个区域共用它。全部命中缓存时不切换，天气和搜索仅用主 Key。请仅填写获准用于本应用的密钥。</p>
            <section v-for="n in slots" :key="n" style="border-top:1px solid #ceddea;padding-top:10px">
              <div style="display:flex;justify-content:space-between;margin-bottom:8px">高德 Key {{n}}<el-button link type="danger" @click="removeKey(n)">移除</el-button></div>
              <el-form-item label="Web 服务 Key"><KeyField :field="'amap.key_'+n" v-model="form.amap['key_'+n]" placeholder="输入高德 Web 服务 Key"/></el-form-item>
              <el-form-item label="签名私钥"><KeyField :field="'amap.sig_private_key_'+n" v-model="form.amap['sig_private_key_'+n]" placeholder="仅启用数字签名时填写"/></el-form-item>
            </section>
          </div>
          <el-form-item label="anysearch Key">
            <KeyField field="anysearch.api_key" v-model="form.anysearch.api_key" placeholder="留空使用本机搜索工具（如已安装）" />
          </el-form-item>
          <el-form-item label="anysearch 端点">
            <el-input v-model="form.anysearch.endpoint" />
          </el-form-item>
        </el-form>
      </div>

      <!-- 记忆与采集 -->
      <div class="dusk-card cfg-card">
        <div class="cfg-title">记忆 · 采集 · 值守 · 仿真</div>
        <el-form label-width="150px" label-position="left">
          <el-form-item label="跨会话记忆">
            <el-switch v-model="form.memory.cross_session_enabled" />
            <span class="cfg-note">默认开启，助手可记住其他会话的关键结论</span>
          </el-form-item>
          <el-form-item label="监测城市">
            北京 · 110000　仅支持北京监测路网
          </el-form-item>

          <el-form-item label="事件定时巡检">
            <el-switch v-model="form.patrol.enabled" />
            <el-tag v-for="t in form.patrol.times" :key="t" size="small" style="margin-left: 8px">{{ t }}</el-tag>
          </el-form-item>
          <el-form-item label="仿真引擎">
            <el-radio-group v-model="form.sim.engine">
              <el-radio-button value="auto">自动</el-radio-button>
              <el-radio-button value="analytic">仅公式估算</el-radio-button>
            </el-radio-group>
            <span class="cfg-note">自动：装了 SUMO 逐车模拟（约 1 分钟），并与公式估算对比</span>
          </el-form-item>
          <el-form-item label="SUMO 目录">
            <el-input v-model="form.sim.sumo_home" placeholder="留空则用 pip 安装的 eclipse-sumo" />
          </el-form-item>
        </el-form>
      </div>
    </div>

    <div class="save-bar">
      <el-button type="primary" size="large" :loading="saving" @click="save">保存全部配置</el-button>
    </div>
  </div>
</template>

<style scoped>
.control{padding:18px 22px;margin-bottom:16px}.control b{font-size:16px;color:#0c3f70}.control p,.control details{font-size:13px;color:#536c82;margin:6px 0 12px}.switchline,.periods{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}.periods{margin:9px 0}.periods div,.window{background:#ebf5ff;border-radius:9px;padding:10px 14px;font-size:13px}.periods div{flex:auto}.periods strong{float:right;margin-left:12px;color:#1166a7}.window{margin:8px 0 12px}.window .switchline{margin-bottom:7px}.control summary{cursor:pointer}.control>.switchline:not(:first-child){padding-top:14px;border-top:1px solid #dfebf4}

.cfg-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.cfg-card { padding: 20px 22px; }
.cfg-title { font-size: 15px; font-weight: 700; margin-bottom: 16px; color: var(--navy); }
.cfg-note { font-size: 12px; color: var(--text-sub); margin-left: 8px; font-weight: 400; }
.save-bar { margin-top: 18px; text-align: center; }
@media(max-width:1150px){.cfg-grid{grid-template-columns:100%}}
</style>
