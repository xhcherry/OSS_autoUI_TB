/**
 * App 任务唯一约定入口（CLI 契约见《Midscene移动端落地方案.md》5.1/5.2）：
 *   npx tsx runner/run_app_task.ts --task <任务名> --params '<JSON>' --out <result.json路径>
 *
 * 职责：解析参数 -> 连接设备 -> 按任务名分发到 tasks/ 注册表 -> 错误分类 -> 落盘 result.json。
 * Python 桥回读 result.json，并将 stdout 步骤日志实时透传到测试平台。
 */
import { existsSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { AndroidAgent, AndroidDevice, getConnectedDevices } from '@midscene/android';
import { config } from 'dotenv';

import { taskStepLogger } from '../core/step_logger.ts';
import { noCacheTasks, tasks } from '../tasks/app/index.ts';

// 模型四件套配置在仓库根 .env（与账号等配置同源），子项目不单独维护 .env；
// dotenv 不覆盖已存在的环境变量，Python 桥传入的环境变量优先
config({ path: fileURLToPath(new URL('../../.env', import.meta.url)) });

const PROJECT_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const BOOT_TIME = Date.now();

type ErrorKind = 'model_not_found' | 'assert_failed' | 'device_error' | 'unknown';

interface BridgeResult {
  ok: boolean;
  task: string;
  data: Record<string, unknown> | null;
  error: string | null;
  error_kind: ErrorKind | null;
  retried: number;
  cached: number;
  report_path: string | null;
  screenshots: string[];
  steps: string[];
  usage: unknown | null;
}

function newResult(task: string): BridgeResult {
  return {
    ok: false,
    task,
    data: null,
    error: null,
    error_kind: null,
    retried: 0,
    // cached 与 usage：官方无公开的运行时计数 API，M1 真机实测后从报告/DEBUG 日志接入（方案红线 7/9）
    cached: 0,
    usage: null,
    report_path: null,
    screenshots: [],
    steps: [],
  };
}

function parseArgs(): { task: string; params: Record<string, unknown>; out: string } {
  const argv = process.argv.slice(2);
  const get = (name: string): string | undefined => {
    const i = argv.indexOf(`--${name}`);
    return i >= 0 ? argv[i + 1] : undefined;
  };
  const task = get('task');
  if (!task) {
    throw new Error("缺少 --task 参数，用法: tsx runner/run_app_task.ts --task <任务名> --params '<JSON>' --out <路径>");
  }
  let params: Record<string, unknown> = {};
  const rawParams = get('params');
  if (rawParams) {
    params = JSON.parse(rawParams) as Record<string, unknown>;
  }
  const out = get('out') ?? path.join(PROJECT_ROOT, 'result.json');
  return { task, params, out };
}

// 错误分类启发式：assert_failed 按 aiAssert 失败消息中的 assert 字样识别；
// 按错误消息关键词识别，M1 真机实测后按真实报错样本校准关键词
function classifyError(err: unknown): ErrorKind {
  const msg = (err instanceof Error ? err.message : String(err)).toLowerCase();
  // aiAssert 失败优先归类（含 assert 字样，避免被其他关键词抢先误判）
  if (/assert/.test(msg)) return 'assert_failed';
  if (/(device|adb|udid|no connected|disconnect)/.test(msg)) return 'device_error';
  if (/(locate|not find|not found|no match|element|widget|unable to find|ai response error)/.test(msg)) {
    return 'model_not_found';
  }
  return 'unknown';
}

// 从 midscene_run/report/ 找本次运行（晚于进程启动时间）生成的最新可视化报告
function findLatestReport(): string | null {
  const dir = path.join(PROJECT_ROOT, 'midscene_run', 'report');
  if (!existsSync(dir)) return null;
  let best: { file: string; mtime: number } | null = null;
  for (const name of readdirSync(dir)) {
    if (!name.endsWith('.html')) continue;
    const full = path.join(dir, name);
    const mtime = statSync(full).mtimeMs;
    if (mtime >= BOOT_TIME && (!best || mtime > best.mtime)) best = { file: full, mtime };
  }
  return best?.file ?? null;
}

async function main(): Promise<number> {
  const { task, params, out } = parseArgs();
  const result = newResult(task);
  const logger = taskStepLogger;

  try {
    if (!(task in tasks)) {
      throw new Error(`未知任务名: ${task}（可用任务: ${Object.keys(tasks).join(', ')}）`);
    }
    const devices = await getConnectedDevices();
    if (devices.length === 0) {
      throw new Error('no connected android device（adb devices 为空，请检查真机连接）');
    }
    const udid = process.env.MIDSCENE_DEVICE_UDID || devices[0].udid;
    const device = new AndroidDevice(udid);
    const agent = logger.wrapAgent(new AndroidAgent(device, {
      // 任务级缓存读写模式（方案红线 9），cache 为 Agent 级通用选项；
      // noCacheTasks 中的写状态任务依赖实时页面状态，缓存重放会误点，强制禁用
      cache: noCacheTasks.has(task) ? false : { id: task },
      // 全局兜底上下文：吞掉权限/协议等偶现弹窗，防打断规划（方案 5.4）
      aiContexts: {
        aiAct: '若出现定位/权限/用户协议等弹窗一律点同意；出现登录页则关闭',
      },
    }));
    await device.connect();
    const data = await tasks[task]({ agent, params });
    result.ok = true;
    result.data = data ?? {};
  } catch (err) {
    result.error_kind = classifyError(err);
    result.error = err instanceof Error ? `${err.name}: ${err.message}` : String(err);
  } finally {
    result.report_path = findLatestReport();
    result.steps = logger.getSteps();
    writeFileSync(out, JSON.stringify(result, null, 2), 'utf-8');
    console.log(`result written: ${out} (ok=${result.ok}, error_kind=${result.error_kind})`);
  }

  return result.ok ? 0 : 1;
}

main()
  .then((code) => process.exit(code))
  .catch((err) => {
    console.error(err);
    process.exit(2);
  });
