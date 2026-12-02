/**
 * App 任务注册表（Android 端的 "pages 层"）：任务名 -> 执行函数。
 * 一个文件对应一个页面/功能（粒度对齐 pages/），在此汇总注册。
 *
 * ../demo.ts（system.open_settings_bluetooth）：环境自检 demo，调试用。
 */
import type { AndroidAgent } from '@midscene/android';

import { demoTask } from '../demo.ts';

export interface TaskContext {
  agent: AndroidAgent;
  params: Record<string, unknown>;
}

export type TaskFn = (ctx: TaskContext) => Promise<Record<string, unknown>>;

export type TaskMap = Record<string, TaskFn>;

export const tasks: TaskMap = {
  ...demoTask,
  // 按业务模块在此追加：...myModuleTasks,
};

/**
 * 禁用缓存的写状态任务：执行路径依赖实时页面状态时加入此集合。
 */
export const noCacheTasks: ReadonlySet<string> = new Set([
  // 'my_module.create_and_delete',
]);
