/**
 * Midscene 步骤日志：与 Python POM 一样输出 [步骤] HH:mm:ss 描述。
 * 在 Agent 调用边界统一记录，业务任务无需逐步手工添加日志。
 */
const AI_STEP_VERBS: Record<string, string> = {
  aiAct: '执行',
  aiWaitFor: '等待',
  aiAssert: '断言',
  aiQuery: '查询',
  aiBoolean: '检查',
  aiTap: '点击',
  aiInput: '输入',
  aiScroll: '滚动',
};

function stepDetail(method: string, args: unknown[]): string {
  const instruction = typeof args[0] === 'string' ? args[0] : '';
  if (method === 'aiInput') {
    const options = args[1];
    if (options && typeof options === 'object' && 'value' in options) {
      return `「${String((options as { value: unknown }).value)}」→ ${instruction}`;
    }
  }
  if (method === 'aiScroll') {
    const options = args[1];
    if (options && typeof options === 'object' && 'direction' in options) {
      const direction = String((options as { direction: unknown }).direction);
      return instruction ? `${instruction}，方向 ${direction}` : `方向 ${direction}`;
    }
  }
  return instruction;
}

export function createStepLogger() {
  const steps: string[] = [];

  function log(verb: string, detail: string): void {
    const line = `[步骤] ${new Date().toTimeString().slice(0, 8)} ${verb} ${detail.trim()}`.trimEnd();
    steps.push(line);
    console.log(line);
  }

  function wrapAgent<T extends object>(agent: T): T {
    const target = agent as unknown as Record<string, unknown>;
    for (const [method, verb] of Object.entries(AI_STEP_VERBS)) {
      const original = target[method];
      if (typeof original !== 'function') continue;
      target[method] = (...args: unknown[]) => {
        log(verb, stepDetail(method, args));
        return Reflect.apply(original, agent, args);
      };
    }
    return agent;
  }

  return {
    log,
    wrapAgent,
    getSteps: () => [...steps],
  };
}

// 每个 CLI 进程只执行一个任务，设备级辅助操作也写入当前任务的同一份步骤。
export const taskStepLogger = createStepLogger();
