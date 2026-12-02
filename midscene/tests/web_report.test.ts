import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import test from 'node:test';

import { buildReport, writeReports } from '../core/web/report.ts';

test('Web 步骤同时写入 JSON 与 Markdown 报告', () => {
  const steps = [
    '[步骤] 09:00:00 打开页面 https://example.test/#/reportCard',
    '[步骤] 09:00:01 执行 点击「创建考试」',
  ];
  const report = buildReport(
    '成绩单-按钮巡检',
    [{ name: '创建考试按钮', status: 'pass', durationMs: 1000 }],
    null,
    steps,
  );
  const dir = mkdtempSync(path.join(tmpdir(), 'midscene-report-'));
  try {
    const out = path.join(dir, 'result.json');
    const mdPath = writeReports(out, report);
    const saved = JSON.parse(readFileSync(out, 'utf-8')) as { steps: string[] };
    assert.deepEqual(saved.steps, steps);
    const markdown = readFileSync(mdPath, 'utf-8');
    assert.match(markdown, /## 操作步骤\n- \[步骤\] 09:00:00/);
    assert.ok(markdown.includes('- [步骤] 09:00:01 执行 点击「创建考试」'));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
