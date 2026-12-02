/**
 * Web 端任务唯一约定入口（与 App 桥 run_app_task.ts 同构）：
 *   npx tsx runner/run_web_task.ts --task <任务名> --out <result.json路径>
 *
 * 职责：解析参数 -> CDP 接管已登录浏览器 -> 按任务名分发 -> 巡检执行 -> 落盘报告。
 * 使用前提：chrome.exe --remote-debugging-port=9222 启动并登录目标后台，或由 web_mids_bridge 自动登录。
 */
import { existsSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { config } from 'dotenv';

import { taskStepLogger } from '../core/step_logger.ts';
import { connectWebSession, resolveUrl } from '../core/web/browser.ts';
import { buildReport, writeReports, type SurveyReport } from '../core/web/report.ts';
import { runSurvey } from '../core/web/survey_runner.ts';
import { webTasks } from '../tasks/web/index.ts';

// 模型四件套与 BASE_URL 配置在仓库根 .env，dotenv 不覆盖已有环境变量
config({ path: fileURLToPath(new URL('../../.env', import.meta.url)) });

const PROJECT_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const BOOT_TIME = Date.now();

function parseArgs(): { task: string; out: string } {
  const argv = process.argv.slice(2);
  const get = (name: string): string | undefined => {
    const i = argv.indexOf(`--${name}`);
    return i >= 0 ? argv[i + 1] : undefined;
  };
  const task = get('task');
  if (!task) {
    throw new Error(`缺少 --task 参数，可用任务: ${Object.keys(webTasks).join(', ')}`);
  }
  const out = get('out') ?? path.join(PROJECT_ROOT, 'result_web.json');
  return { task, out };
}

// 从 midscene_run/report/ 找本次运行生成的最新可视化报告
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
  const { task, out } = parseArgs();
  const logger = taskStepLogger;
  let report: SurveyReport;
  try {
    if (!(task in webTasks)) {
      throw new Error(`未知任务名: ${task}（可用任务: ${Object.keys(webTasks).join(', ')}）`);
    }
    const surveyTask = webTasks[task];
    const session = await connectWebSession();
    const agent = logger.wrapAgent(session.agent);
    const url = resolveUrl(surveyTask.url);

    logger.log('打开页面', url);
    await session.page.goto(url);
    await agent.aiWaitFor(surveyTask.ready);

    const results = await runSurvey(agent, session.page, surveyTask, url);
    report = buildReport(surveyTask.name, results, findLatestReport(), logger.getSteps());
  } catch (err) {
    report = {
      ok: false,
      task,
      summary: { total: 0, pass: 0, fail: 0, blocked: 0 },
      results: [],
      report_path: findLatestReport(),
      steps: logger.getSteps(),
    };
    report.results.push({
      name: '任务级错误',
      status: 'fail',
      error: err instanceof Error ? `${err.name}: ${err.message}` : String(err),
      durationMs: 0,
    });
  } finally {
    writeFileSync(out, JSON.stringify(report!, null, 2), 'utf-8');
  }
  const mdPath = writeReports(out, report);
  console.log(`result written: ${out} (ok=${report.ok}, fail=${report.summary.fail})`);
  console.log(`summary written: ${mdPath}`);
  return report.ok ? 0 : 1;
}

main()
  .then((code) => process.exit(code))
  .catch((err) => {
    console.error(err);
    process.exit(2);
  });
