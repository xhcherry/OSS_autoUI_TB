/**
 * 巡检结果落盘：result.json（机器可读）+ Markdown 汇总（人工提单用）。
 * ok 语义 = 任务执行完成（无致命错误），按钮级失败计入 summary.fail，不影响 ok。
 */
import { writeFileSync } from 'node:fs';
import path from 'node:path';

import type { ItemResult } from './survey_runner.ts';

export interface SurveyReport {
  ok: boolean;
  task: string;
  summary: { total: number; pass: number; fail: number; blocked: number };
  results: ItemResult[];
  report_path: string | null;
  steps: string[];
}

export function buildReport(
  task: string,
  results: ItemResult[],
  reportPath: string | null,
  steps: string[],
): SurveyReport {
  return {
    ok: true,
    task,
    summary: {
      total: results.length,
      pass: results.filter((r) => r.status === 'pass').length,
      fail: results.filter((r) => r.status === 'fail').length,
      blocked: results.filter((r) => r.status === 'blocked').length,
    },
    results,
    report_path: reportPath,
    steps,
  };
}

const STATUS_ICON: Record<ItemResult['status'], string> = {
  pass: 'PASS',
  fail: 'FAIL',
  blocked: 'BLOCKED',
};

export function writeReports(out: string, report: SurveyReport): string {
  writeFileSync(out, JSON.stringify(report, null, 2), 'utf-8');

  const lines: string[] = [
    `# ${report.task} · 按钮巡检汇总`,
    '',
    `- 总计 ${report.summary.total}：通过 ${report.summary.pass} / 失败 ${report.summary.fail} / 跳过 ${report.summary.blocked}`,
    `- midscene 可视化报告：${report.report_path ?? '未生成'}`,
    '',
    '| 入口 | 结果 | 耗时(s) | 说明 |',
    '|---|---|---|---|',
    ...report.results.map(
      (r) =>
        `| ${r.name} | ${STATUS_ICON[r.status]} | ${(r.durationMs / 1000).toFixed(1)} | ${(r.error ?? '-').replace(/\|/g, '\\|')} |`,
    ),
    '',
    '## 操作步骤',
    ...report.steps.map((step) => `- ${step}`),
    '',
  ];
  const mdPath = path.join(path.dirname(out), `${report.task}_summary.md`);
  writeFileSync(mdPath, lines.join('\n'), 'utf-8');
  return mdPath;
}
