import type { AndroidAgent } from '@midscene/android';

import { taskStepLogger } from '../step_logger.ts';

// App 端公共基础设施：设备级操作与 Agent 操作辅助（任务文件只做业务编排）。

// aiAssert 失败只抛出模型原始消息，无法定位是哪一项没通过；
// 统一包装成「标签 + 检查项 + 原因」，错误信息经桥回传后在报告中可见。
// 保留 assert 字样供 runner classifyError 归为 assert_failed（业务失败，不重试）。
export async function assertWithLabel(
  agent: AndroidAgent,
  label: string,
  check: string,
): Promise<void> {
  try {
    await agent.aiAssert(check);
  } catch (err) {
    const reason = err instanceof Error ? err.message : String(err);
    throw new Error(`${label}（assert failed）：检查项「${check}」；原因：${reason}`);
  }
}

// 应用首页特征：底部主导航栏 + 首页功能入口（按实际 App 在环境变量或此处定制）。
const AT_HOME_CHECK =
  process.env.MIDSCENE_APP_HOME_CHECK ||
  '当前是否为应用首页（底部有主导航 tab 栏，页面显示首页核心功能入口）';

import { execFileSync } from 'node:child_process';

function resolveAdbUdid(): string {
  const out = execFileSync('adb', ['devices'], { encoding: 'utf8' });
  const line = out.split('\n').find((l) => /\tdevice$/.test(l.trim()));
  if (!line) {
    throw new Error('未找到已连接的 Android 设备（adb devices 为空）');
  }
  return line.split('\t')[0];
}

function currentUdid(): string {
  return process.env.MIDSCENE_DEVICE_UDID || resolveAdbUdid();
}

// 屏幕物理分辨率：adb input 用物理像素，与截图/AI 看到的逻辑像素不同。
// 一次性缓存，任务运行期间设备不会变，跨进程重新执行时自然失效。
let cachedSize: { width: number; height: number } | null = null;

function deviceSize(): { width: number; height: number } {
  if (cachedSize) {
    return cachedSize;
  }
  const out = execFileSync('adb', ['-s', currentUdid(), 'shell', 'wm', 'size'], { encoding: 'utf8' });
  // wm size 可能同时输出 Physical size 与 Override size，后者才是当前生效值
  const override = out.match(/Override size:\s*(\d+)x(\d+)/);
  const physical = out.match(/Physical size:\s*(\d+)x(\d+)/);
  const matched = override ?? physical;
  if (!matched) {
    throw new Error(`无法从 wm size 解析设备分辨率：${out.trim()}`);
  }
  cachedSize = { width: Number(matched[1]), height: Number(matched[2]) };
  return cachedSize;
}

// 设备级下拉手势：触发列表下拉刷新（agent 无对应 API）。
// 坐标按屏幕高度比例换算而非写死像素，换分辨率/换设备同样能触发回弹；
// 比例取自 AGT 真机实测（1080x2400 下 500 -> 1600，即 20% -> 67% 高处，横向中点）。
export function adbSwipeDown(): void {
  taskStepLogger.log('下拉刷新', '当前页面');
  const { width, height } = deviceSize();
  const x = Math.round(width * 0.5);
  const y1 = Math.round(height * 0.2);
  const y2 = Math.round(height * 0.67);
  execFileSync(
    'adb',
    ['-s', currentUdid(), 'shell', 'input', 'swipe', String(x), String(y1), String(x), String(y2), '300'],
    { stdio: 'ignore' },
  );
}

// 设备级定向滑动（比例坐标）：用于「选择日期」滚轮等固定布局、AI 自由规划
// 不可靠的控件（实测会反复点偏直到规划上限），滑动距离为一格即选中相邻项。
export function adbSwipeAtRatio(
  xRatio: number,
  yRatio: number,
  dxRatio: number,
  dyRatio: number,
  durationMs = 300,
): void {
  const { width, height } = deviceSize();
  const x1 = Math.round(width * xRatio);
  const y1 = Math.round(height * yRatio);
  const x2 = Math.round(width * (xRatio + dxRatio));
  const y2 = Math.round(height * (yRatio + dyRatio));
  execFileSync(
    'adb',
    ['-s', currentUdid(), 'shell', 'input', 'swipe', String(x1), String(y1), String(x2), String(y2), String(durationMs)],
    { stdio: 'ignore' },
  );
}

// 读取真机当前时间（用于「开始时间 = 当前 + N 分钟」等相对时间配置）。
// 用 toybox date 单格式串解析；不能用本地时钟——真机时区/时间可能与本机不一致。
export interface DeviceDateTime {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
}

export function getDeviceDateTime(): DeviceDateTime {
  const out = execFileSync('adb', ['-s', currentUdid(), 'shell', 'date', '+%Y-%m-%d_%H:%M'], {
    encoding: 'utf8',
  }).trim();
  const m = out.match(/^(\d{4})-(\d{2})-(\d{2})_(\d{2}):(\d{2})$/);
  if (!m) {
    throw new Error(`无法解析真机时间：${out}`);
  }
  return {
    year: Number(m[1]),
    month: Number(m[2]),
    day: Number(m[3]),
    hour: Number(m[4]),
    minute: Number(m[5]),
  };
}

// 「选择日期」弹窗 5 滚轮（年/月/日/时/分）的设备级定向滑动。
// 各列 x 比例按 1080 宽真机标定，五列等距排布（间隔约 0.2）：日轮 x≈540=0.5、分轮 x≈970≈0.9。
// 比例坐标经 adbSwipeAtRatio 按当前分辨率换算，跨机型不变（满足多重定位中的比例坐标兜底）。
// 向上滑（y 减小）一格 = 值 +1，向下 = 值 -1；一次滑动 y 0.8625→0.80625（约 135px）换一格，45px 无效。
const DATE_WHEEL_X_RATIO: Record<'day' | 'hour' | 'minute', number> = {
  day: 0.5,
  hour: 0.7,
  minute: 0.9,
};

export async function swipeDateWheel(wheel: 'day' | 'hour' | 'minute', delta: number): Promise<void> {
  const xRatio = DATE_WHEEL_X_RATIO[wheel];
  const up = delta > 0;
  const steps = Math.abs(delta);
  for (let i = 0; i < steps; i += 1) {
    taskStepLogger.log('滚轮滑动', `${wheel} ${delta > 0 ? '+' : '-'}1`);
    adbSwipeAtRatio(xRatio, up ? 0.8625 : 0.80625, 0, up ? -0.05625 : 0.05625, 200);
    await new Promise<void>((resolve) => setTimeout(resolve, 200));
  }
}

// 设备级按键（keycode）：66 回车触发搜索、111 收起输入法等场景直接发按键码
export function adbKeyevent(keycode: string): void {
  execFileSync('adb', ['-s', currentUdid(), 'shell', 'input', 'keyevent', keycode], { stdio: 'ignore' });
}

// 设备级返回键：AI 规划按返回键偶尔点不到，收起调试选层等场景直接用按键码
export function adbBack(): void {
  taskStepLogger.log('按键', '系统返回');
  execFileSync('adb', ['-s', currentUdid(), 'shell', 'input', 'keyevent', '4'], { stdio: 'ignore' });
}

// App debug 构建自带右下角齿轮调试悬浮球（不可关闭），它会浮在底部 tab 栏上方，
// 点「管理」「创建赛事」等底部控件时极易误触并弹出 vConsole 调试面板遮挡页面。
// 这里做遮挡检测与收起：优先点面板自带收起按钮，无效再按返回键
// （返回可能连带退一级页面，调用方需自行归位或重试）。
const DEBUG_PANEL_CHECK =
  '页面是否被调试工具面板遮挡（底部有 Console / Elements / Network 等调试工具栏）';

export async function dismissDebugPanel(agent: AndroidAgent): Promise<boolean> {
  if (!(await agent.aiBoolean(DEBUG_PANEL_CHECK))) {
    return false;
  }
  await agent.aiTap('调试面板中的收起或关闭按钮');
  await new Promise<void>((resolve) => setTimeout(resolve, 1500));
  if (await agent.aiBoolean(DEBUG_PANEL_CHECK)) {
    adbBack();
    await new Promise<void>((resolve) => setTimeout(resolve, 1500));
  }
  return true;
}

// 点击底部/右下角控件并校验结果：失败时先收起误触弹出的调试面板再重试，
// 避免 aiAct 式自由规划在这个区域反复点偏（实测 20 次 planning 循环仍点不中）。
export async function tapUntilVisible(
  agent: AndroidAgent,
  tapPrompt: string,
  visibleCheck: string,
  maxRetry = 3,
): Promise<boolean> {
  for (let i = 0; i < maxRetry; i += 1) {
    await dismissDebugPanel(agent);
    await agent.aiTap(tapPrompt);
    const ok = await agent
      .aiWaitFor(visibleCheck, { timeoutMs: 15000 })
      .then(() => true)
      .catch(() => false);
    if (ok) {
      return true;
    }
  }
  return false;
}

// 长表单滚动到目标分组：不用单条 aiAct「边滑边找」，自由规划会误点途经的开关/输入框；
// 改为「探测可见 -> 单次滚动」循环，返回最终是否可见，兜底策略交给调用方。
export async function scrollUntilVisible(
  agent: AndroidAgent,
  visibleCheck: string,
  maxScroll = 6,
): Promise<boolean> {
  for (let i = 0; i < maxScroll; i += 1) {
    if (await agent.aiBoolean(visibleCheck)) {
      return true;
    }
    // agent.aiScroll 在 Flutter 长表单上不可靠（实测「家长电话」滚 6 次都到不了位），
    // 改用设备级 adb 定点上滑（手指从下往上 = 内容向下滚动），滚后稍等 UI 稳定再探测。
    taskStepLogger.log('滚动', '向下（adb swipe）');
    adbSwipeAtRatio(0.5, 0.7, 0, -0.3, 300);
    await new Promise<void>((resolve) => setTimeout(resolve, 500));
  }
  return agent.aiBoolean(visibleCheck);
}

// 被测 App 包名（通过环境变量 MIDSCENE_APP_PACKAGE 配置）。
// 分享跳微信后没有系统返回路径，用 monkey 拉起 LAUNCHER 把应用唤回前台（恢复原任务栈，调用方仍需自行归位页面）
const APP_PACKAGE = process.env.MIDSCENE_APP_PACKAGE || '';

export const WECHAT_PACKAGE = 'com.tencent.mm';

export function bringAppToFront(): void {
  if (!APP_PACKAGE) {
    throw new Error('缺少 MIDSCENE_APP_PACKAGE 环境变量，无法拉起被测 App');
  }
  taskStepLogger.log('拉起应用', APP_PACKAGE);
  execFileSync(
    'adb',
    ['-s', currentUdid(), 'shell', 'monkey', '-p', APP_PACKAGE, '-c', 'android.intent.category.LAUNCHER', '1'],
    { stdio: 'ignore' },
  );
}

// 当前前台应用包名：跨 App 跳转（分享到微信）用 AI 截图判断不可靠——微信没起来时
// 截图仍是本 App，模型只会给出「未进入微信」的模糊结论；这里直接读窗口焦点决定性判断
export function currentForegroundPackage(): string {
  const out = execFileSync('adb', ['-s', currentUdid(), 'shell', 'dumpsys', 'window'], { encoding: 'utf8' });
  const line = out.split('\n').find((l) => l.includes('mCurrentFocus='));
  const matched = line?.match(/([A-Za-z0-9_.]+)\/[A-Za-z0-9_.$]+/);
  return matched ? matched[1] : '';
}

// 抓当前界面的 uiautomator 层级（App 内 Flutter platform view 的原生控件带 content-desc）。
// 注意：微信自绘界面 dump 只有空节点，微信内的操作只能交给 AI。
function dumpUiHierarchy(): string {
  execFileSync('adb', ['-s', currentUdid(), 'shell', 'uiautomator', 'dump', '/sdcard/ui_dump.xml'], {
    stdio: 'ignore',
  });
  return execFileSync('adb', ['-s', currentUdid(), 'shell', 'cat', '/sdcard/ui_dump.xml'], { encoding: 'utf8' });
}

// 按 content-desc 取控件边界中心（物理像素）；找不到返回 null
export function findCenterByContentDesc(desc: string): [number, number] | null {
  for (const seg of dumpUiHierarchy().split('<node ').slice(1)) {
    const tag = seg.slice(0, seg.indexOf('>'));
    if (tag.match(/content-desc="([^"]*)"/)?.[1] !== desc) {
      continue;
    }
    const bounds = tag.match(/bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"/);
    if (!bounds) {
      continue;
    }
    return [
      Math.round((Number(bounds[1]) + Number(bounds[3])) / 2),
      Math.round((Number(bounds[2]) + Number(bounds[4])) / 2),
    ];
  }
  return null;
}

// 按 content-desc 精确点击：分享面板这类 Flutter platform view 上 AI 估坐标会点偏
// （真机实测 3 次都未拉起微信，而同坐标 adb tap 一次命中）
export function tapByContentDesc(desc: string): boolean {
  const center = findCenterByContentDesc(desc);
  if (!center) {
    return false;
  }
  taskStepLogger.log('点击', `content-desc=${desc} (${center[0]}, ${center[1]})`);
  execFileSync('adb', ['-s', currentUdid(), 'shell', 'input', 'tap', String(center[0]), String(center[1])], {
    stdio: 'ignore',
  });
  return true;
}

// 幂等回首页：上一条用例失败可能把 App 留在业务子页（底部是该页自己的 tab），
// 先判断是否在应用首页，不在则连续返回直到底部出现应用 tab 栏。
// 用系统返回键而非点页面左上角返回箭头：箭头小且靠边，模型坐标估算易点空。
export async function ensureAppHome(agent: AndroidAgent): Promise<void> {
  const atHome = await agent.aiBoolean(AT_HOME_CHECK);
  if (!atHome) {
    await agent.aiAct(`连续按系统返回键，直到满足条件：${AT_HOME_CHECK}`);
  }
}
