import { defineStore } from 'pinia';
import { apiRequest } from '../api/client';
import type { EnvItem, CaseItem } from '../types';

const ENV_STORAGE_KEY = 'qa_platform_env';
const THEME_STORAGE_KEY = 'qa_platform_theme';
const RUN_OPTIONS_STORAGE_KEY = 'qa_platform_run_options';

/** 用例库工作区内部的二级 Tab（一级导航见 app/workspaces.ts） */
export type TabKey = 'console' | 'report' | 'history' | 'caseDetail';
export type Theme = 'dark' | 'light';

/** 直调调试运行开关（仅影响 DIRECT 模式：运行选中用例 / 用例树单文件运行） */
export interface RunOptions {
  /** 无头运行：不弹浏览器窗口，服务器无人值守时开启 */
  headless: boolean;
  /** 运行结束推送企业微信群机器人测试摘要 */
  wecomNotify: boolean;
  /** 并发进程数（pytest-xdist），1 表示不并发 */
  workers: number;
  /** 失败自动重跑次数（pytest-rerunfailures），0 表示不重跑 */
  reruns: number;
}

/** 直调并发进程数上限：受账号池大小与本机浏览器数量约束 */
export const MAX_RUN_WORKERS = 4;

/** 失败重跑次数上限：重跑过多会掩盖真实失败并拉长运行时间 */
export const MAX_RUN_RERUNS = 3;

/** 全局应用状态：环境切换、当前 Tab、选中的用例详情、明暗主题、直调运行开关 */
export const useAppStore = defineStore('app', {
  state: () => ({
    envs: [] as EnvItem[],
    currentEnv: '',
    activeTab: 'console' as TabKey,
    activeCase: null as CaseItem | null,
    theme: 'light' as Theme,
    // 直调调试开关默认全关、不并发，与本地直接 pytest 的行为一致
    runOptions: { headless: false, wecomNotify: false, workers: 1, reruns: 0 } as RunOptions,
  }),
  actions: {
    /** 初始化主题：读取 localStorage，默认亮色（仅当用户显式选择过暗色时才变暗） */
    initTheme() {
      const saved = localStorage.getItem(THEME_STORAGE_KEY);
      this.theme = saved === 'dark' ? 'dark' : 'light';
      this._applyTheme();
    },
    toggleTheme() {
      this.theme = this.theme === 'dark' ? 'light' : 'dark';
      localStorage.setItem(THEME_STORAGE_KEY, this.theme);
      this._applyTheme();
    },
    _applyTheme() {
      document.documentElement.classList.toggle('dark', this.theme === 'dark');
    },
    async     initEnvs() {
      try {
        const res = await apiRequest<{ envs: EnvItem[]; default: string }>('/api/envs');
        const { envs, default: defaultEnv } = res.data;
        this.envs = envs;
        const saved = localStorage.getItem(ENV_STORAGE_KEY);
        this.currentEnv = envs.some((e) => e.key === saved) ? (saved as string) : defaultEnv;
      } catch {
        // 环境加载失败时保持空，提交任务由后端使用默认环境
      }
    },
    /** 初始化直调运行开关：读取 localStorage，存储损坏时保持默认全关 */
    initRunOptions() {
      try {
        const saved = JSON.parse(localStorage.getItem(RUN_OPTIONS_STORAGE_KEY) || 'null');
        if (saved && typeof saved === 'object') {
          const workers = Number(saved.workers);
          const reruns = Number(saved.reruns);
          this.runOptions = {
            headless: !!saved.headless,
            wecomNotify: !!saved.wecomNotify,
            workers: Number.isInteger(workers) ? Math.min(Math.max(workers, 1), MAX_RUN_WORKERS) : 1,
            reruns: Number.isInteger(reruns) ? Math.min(Math.max(reruns, 0), MAX_RUN_RERUNS) : 0,
          };
        }
      } catch {
        // 存储内容非法时忽略，保持默认全关
      }
    },
    saveRunOptions() {
      localStorage.setItem(
        RUN_OPTIONS_STORAGE_KEY,
        JSON.stringify(this.runOptions),
      );
    },
    setEnv(env: string) {
      this.currentEnv = env;
      localStorage.setItem(ENV_STORAGE_KEY, env);
    },
    showCaseDetail(item: CaseItem) {
      this.activeCase = item;
      this.activeTab = 'caseDetail';
    },
  },
});
