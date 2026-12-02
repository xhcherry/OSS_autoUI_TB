/**
 * 环境自检 demo：新同事配置好环境后的首次调试入口（长期保留，勿当废稿清理）。
 *
 * 验证链路：tests/midscene/web_app/test_mids_bridge.py -> pytest 桥 -> run_app_task.ts -> 真机 AI 操作，
 * 只依赖系统设置（蓝牙项），不依赖业务 App 与后端环境，模型四件套配错会在此立刻暴露。
 * 任务名保持 system.open_settings_bluetooth 不变，桥冒烟用例依赖该名字分发。
 */
import type { TaskMap } from './app/index.ts';

export const demoTask: TaskMap = {
  'system.open_settings_bluetooth': async ({ agent }) => {
    // 入口状态收敛：手机可能停留在任意界面（游戏/其他App），先回桌面再进设置
    await agent.aiAct('按 Home 键回到手机桌面');
    await agent.aiAct('打开系统设置应用');
    await agent.aiWaitFor('设置页面已加载');
    await agent.aiAssert('页面中可以看到蓝牙设置项');
    const pageTitle = await agent.aiQuery<string>('当前设置页面的标题文本是什么');
    return { page_title: pageTitle };
  },
};
