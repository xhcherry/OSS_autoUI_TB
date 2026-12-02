import { createRouter, createWebHashHistory } from 'vue-router';
import type { RouteRecordRaw } from 'vue-router';

/** 两条记录复用同一组件，避免 alias 与动态参数不一致的告警 */
const AiScanWorkspace = () => import('../ai-scan/AiScanWorkspace.vue');

/** Flask 只托管 SPA 首页，使用 hash 模式避免刷新 404 */
const routes: RouteRecordRaw[] = [
  { path: '/', redirect: '/cases' },
  {
    path: '/cases',
    name: 'cases',
    component: () => import('../workspaces/cases/CasesWorkspace.vue'),
  },
  { path: '/ai-scan', name: 'aiScan', component: AiScanWorkspace },
  {
    path: '/ai-scan/:menuPath(.*)',
    name: 'aiScanMenu',
    component: AiScanWorkspace,
  },
  { path: '/:pathMatch(.*)*', redirect: '/cases' },
];

/** 把旧版 #ai-scan=<menu>|<view> 分享链接迁移到新路由 */
export function migrateLegacyHash(): void {
  const legacy = window.location.hash;
  if (!legacy.startsWith('#ai-scan=')) return;
  const [rawMenu, rawView] = legacy.slice('#ai-scan='.length).split('|');
  const menuPath = decodeURIComponent(rawMenu || '');
  const view = decodeURIComponent(rawView || '');
  const query = view ? `?view=${encodeURIComponent(view)}` : '';
  window.location.replace(`#/ai-scan/${menuPath}${query}`);
}

export const router = createRouter({
  history: createWebHashHistory(),
  routes,
});
