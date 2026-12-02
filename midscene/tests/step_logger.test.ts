import assert from 'node:assert/strict';
import test from 'node:test';

import { createStepLogger } from '../core/step_logger.ts';

test('步骤日志沿用 POM 格式并按执行顺序保存', () => {
  const logger = createStepLogger();
  const output: string[] = [];
  const originalLog = console.log;
  console.log = (line: string) => output.push(line);
  try {
    logger.log('打开页面', 'https://example.test/#/reportCard');
    assert.match(
      output[0],
      /^\[步骤\] \d{2}:\d{2}:\d{2} 打开页面 https:\/\/example\.test\/#\/reportCard$/,
    );
    assert.deepEqual(logger.getSteps(), output);
  } finally {
    console.log = originalLog;
  }
});

test('Agent 包装器记录操作且保留原返回值和输入内容', async () => {
  const logger = createStepLogger();
  const calls: string[] = [];
  const agent = {
    async aiAct(instruction: string): Promise<string> {
      calls.push(instruction);
      return 'done';
    },
    async aiInput(instruction: string, options: { value: string }): Promise<void> {
      calls.push(`${instruction}:${options.value}`);
    },
  };

  const wrapped = logger.wrapAgent(agent);
  assert.equal(await wrapped.aiAct('点击「创建考试」'), 'done');
  await wrapped.aiInput('满分输入框', { value: '100' });

  assert.deepEqual(calls, ['点击「创建考试」', '满分输入框:100']);
  assert.equal(logger.getSteps().length, 2);
  assert.match(logger.getSteps()[0], / 执行 点击「创建考试」$/);
  assert.match(logger.getSteps()[1], / 输入 「100」→ 满分输入框$/);
});
