/**
 * 巡检执行器：逐条「基线复位 → Tab 切换 → before → act → 断言 → cleanup」，失败不中断。
 *
 * 条目级基线复位（2026-11-11 加固）：
 * 早期版本只在条目末尾用 AI 自然语言 cleanup，一旦 cleanup 失败，下一条就在残留弹窗/
 * 错误 Tab 上继续点，AI 会迷路导航到其他菜单并自行 reload，最终整页白屏、后半段全废。
 * 现在每条开始都用 Playwright 确定性复位（已在实机验证 reload 能清弹窗、回默认 Tab、
 * 不掉登录态），Tab 切换也改为精确点击，不再交给 AI 猜。
 *
 * 安全边界由任务清单表达（docs/12 第十二章）：
 * - act 缺省 = 只验证按钮存在，不点击（如批量发送提醒）
 * - selector 存在 = 用 Playwright 做确定性 DOM 断言，跳过易误判的 aiAssert（纯图标等）
 * - 删除类条目 expect 到确认弹窗，cleanup 点取消/再想想
 */
import type { Page } from 'playwright';
import type { PlaywrightAgent } from '@midscene/web/playwright';

export interface SurveyItem {
  /** 入口名称（报告展示） */
  name: string;
  /** 点击/操作指令；缺省表示只验证存在不点击（危险按钮） */
  act?: string;
  /** aiAssert 预期反馈（弹窗出现/面板展开/状态变化/无报错） */
  expect: string;
  /** 恢复指令（关弹窗/取消/切回），在条目结束后总会尝试执行 */
  cleanup?: string;
  /** 前置指令（打开弹窗/切换 Tab/导航），在 act 之前执行 */
  before?: string;
  /** 确定性打开容器的选择器（如打开新建考试抽屉）；优先于 before，避免 AI 规划循环 */
  openSelector?: string;
  /** 确定性点击选择器；优先于 act，用于"点击后校验弹窗/下拉"这类 AI 易失手的动作 */
  clickSelector?: string;
  /** 复位后要切换到的 Tab 名，由 Playwright 精确点击，不交给 AI */
  tab?: string;
  /** 确定性 DOM 断言选择器；存在时跳过 aiAssert，用于纯图标/无文字控件 */
  selector?: string;
  /** 依赖列表数据：dataProbe 判定无数据时整组标 blocked */
  needData?: boolean;
}

export interface SurveyTask {
  /** 任务中文名（报告标题） */
  name: string;
  /** 页面相对路径（由 BASE_URL 推导完整地址） */
  url: string;
  /** 页面就绪的 aiWaitFor 描述 */
  ready: string;
  /** 无 Tab 页面的确定性就绪锚点；提供时替代默认 role=tab 等待 */
  readySelector?: string;
  /** needData 组的数据探测描述（aiQuery 返回 true/false） */
  dataProbe?: string;
  items: SurveyItem[];
}

export interface ItemResult {
  name: string;
  status: 'pass' | 'fail' | 'blocked';
  error?: string;
  durationMs: number;
}

function errMsg(err: unknown): string {
  return err instanceof Error ? `${err.name}: ${err.message}` : String(err);
}

/**
 * 把页面恢复到任务基准状态。
 * 同一 SPA URL 的 goto 不会重新加载文档（弹窗仍在），必须 reload；
 * 若 AI 已导航到别的菜单，则 goto 回目标地址。
 */
async function resetPage(page: Page, url: string, task: SurveyTask): Promise<void> {
  const expectedHash = new URL(url).hash;
  if (expectedHash && !page.url().includes(expectedHash)) {
    await page.goto(url, { waitUntil: 'domcontentloaded' });
  } else {
    await page.reload({ waitUntil: 'domcontentloaded' });
  }
  if (task.readySelector) {
    await page.locator(task.readySelector).first().waitFor({ state: 'visible', timeout: 20000 });
    return;
  }
  await page.waitForFunction(
    () => document.querySelectorAll('[role="tab"]').length > 0,
    undefined,
    { timeout: 20000 },
  );
}

export async function runSurvey(
  agent: PlaywrightAgent,
  page: Page,
  task: SurveyTask,
  url: string,
): Promise<ItemResult[]> {
  const results: ItemResult[] = [];

  // needData 组统一探测一次：无数据则整组 blocked（区别于"按钮不存在"的真实缺陷）
  let hasData = true;
  if (task.dataProbe && task.items.some((i) => i.needData)) {
    try {
      hasData = await agent.aiQuery<boolean>(
        `${task.dataProbe}。有数据返回 true，无数据返回 false`,
      );
    } catch {
      hasData = true; // 探测失败不阻塞，按有数据尝试，失败条目照常记录
    }
  }

  for (const item of task.items) {
    if (item.needData && !hasData) {
      results.push({ name: item.name, status: 'blocked', error: '列表无数据，跳过', durationMs: 0 });
      continue;
    }
    const started = Date.now();
    try {
      // 每条都从干净状态开始，避免上一条的残留弹窗/错误 Tab 造成连锁失败
      await resetPage(page, url, task);
      if (item.tab) {
        await page.getByRole('tab', { name: item.tab, exact: true }).click({ timeout: 10000 });
      }
      if (item.openSelector) {
        await page.locator(item.openSelector).first().click({ timeout: 10000 });
      } else if (item.before) {
        await agent.aiAct(item.before);
      }
      if (item.clickSelector) {
        await page.locator(item.clickSelector).first().click({ timeout: 10000 });
      } else if (item.act) {
        await agent.aiAct(item.act);
      }

      if (item.selector) {
        // 纯图标/无文字控件用确定性校验，AI 截图识别这类元素极不稳定
        await page.locator(item.selector).first().waitFor({ state: 'visible', timeout: 10000 });
      } else {
        await agent.aiAssert(item.expect);
      }
      results.push({ name: item.name, status: 'pass', durationMs: Date.now() - started });
      console.log(`[pass] ${item.name}`);
    } catch (err) {
      results.push({
        name: item.name,
        status: 'fail',
        error: errMsg(err),
        durationMs: Date.now() - started,
      });
      console.log(`[fail] ${item.name}: ${errMsg(err)}`);
    } finally {
      if (item.cleanup) {
        try {
          await agent.aiAct(item.cleanup);
        } catch (cleanupErr) {
          // cleanup 失败不再影响后续条目：下一条会强制复位
          console.log(`[cleanup-warn] ${item.name}: ${errMsg(cleanupErr)}`);
        }
      }
    }
  }
  return results;
}
