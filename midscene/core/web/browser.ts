/**
 * Web 端公共机制：CDP 接管人工已登录浏览器 + PlaywrightAgent 工厂。
 *
 * 登录策略（docs/12 第十二章）：PC 后台登录含滑块，AI 拖拽不稳定，
 * 首日巡检采用人工登录一次 + CDP 接管（chrome.exe --remote-debugging-port=9222），
 * 脚本不再处理登录流程；模型四件套复用根 .env 的 MIDSCENE_MODEL_*。
 */
import { PlaywrightAgent } from '@midscene/web/playwright';
import { chromium, type Browser, type Page } from 'playwright';

export interface WebSession {
  browser: Browser;
  page: Page;
  agent: PlaywrightAgent;
}

/** CDP 接管已登录浏览器，返回 page 与 agent；失败时给出可操作提示 */
export async function connectWebSession(
  cdpUrl = process.env.MIDSCENE_WEB_CDP_URL || 'http://localhost:9222',
): Promise<WebSession> {
  let browser: Browser;
  try {
    browser = await chromium.connectOverCDP(cdpUrl);
  } catch (err) {
    throw new Error(
      `无法连接 CDP 浏览器(${cdpUrl})：请先以 chrome.exe --remote-debugging-port=9222 ` +
        `启动 Chrome 并登录目标后台。原始错误: ${err instanceof Error ? err.message : String(err)}`,
    );
  }
  const context = browser.contexts()[0];
  if (!context) {
    throw new Error('CDP 浏览器没有可用上下文，请确认浏览器已正常启动');
  }
  const page = context.pages()[0] ?? (await context.newPage());
  // SPA 巡检由 aiWaitFor 等待页面就绪，跳过 Midscene 每次动作后的 html 可用性检查，避免 5s 超时告警
  const navTimeout = Number(process.env.MIDSCENE_WEB_NAV_TIMEOUT ?? 0);
  const agent = new PlaywrightAgent(page, {
    waitForNavigationTimeout: Number.isFinite(navTimeout) && navTimeout >= 0 ? navTimeout : 0,
    aiContexts: {
      aiAct:
        '若出现定位/权限/用户协议等弹窗一律点同意；' +
        '若出现登录页说明登录态失效，停止操作并提示需要人工重新登录；' +
        '不要刷新页面、不要 reload、不要导航到其他菜单或页面；' +
        '找不到目标元素就直接报错结束，不要反复尝试、不要自行跳转',
    },
  });
  return { browser, page, agent };
}

/** 由根 .env 的 BASE_URL 推导页面完整地址（相对路径如 /#/example） */
export function resolveUrl(relative: string): string {
  const base = process.env.BASE_URL;
  if (!base) {
    throw new Error('根 .env 缺少 BASE_URL，无法推导页面地址');
  }
  return new URL(relative, `${new URL(base).origin}/`).toString();
}
