import { createApp } from "vue";
import { createRouter, createWebHashHistory } from "vue-router";
import ElementPlus from "element-plus";
import "element-plus/dist/index.css";
import App from "./App.vue";
import "./theme.css";


import DashboardView from "./views/DashboardView.vue";
import WorkflowView from "./views/WorkflowView.vue";
import KnowledgeView from "./views/KnowledgeView.vue";
import MemoryView from "./views/MemoryView.vue";
import HistoryView from "./views/HistoryView.vue";
import EventsView from "./views/EventsView.vue";
import ConfigView from "./views/ConfigView.vue";

const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: "/", component: DashboardView, meta: { title: "运行监测大屏", icon: "🌆" } },
    { path: "/replay", component: () => import("./views/ReplayView.vue") },
    { path: "/chat", component: DashboardView, meta: { title: "智能对话", icon: "💬" } },
    { path: "/workflow", component: WorkflowView, meta: { title: "治理工作流", icon: "🛣️" } },
    { path: "/knowledge", component: KnowledgeView, meta: { title: "知识库", icon: "📚" } },
    { path: "/memory", component: MemoryView, meta: { title: "记忆中心", icon: "🧠" } },
    { path: "/history", component: HistoryView, meta: { title: "历史数据", icon: "📈" } },
    { path: "/events", component: EventsView, meta: { title: "事件情报·值守", icon: "🚨" } },
    { path: "/config", component: ConfigView, meta: { title: "系统配置", icon: "⚙️" } },
  ],
});

createApp(App).use(router).use(ElementPlus).mount("#app");
