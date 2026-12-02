/** AI 扫描预览：菜单树节点（平台 / 板块 / 菜单） */
export interface AiScanTreeNode {
  id: string;
  label: string;
  type: 'platform' | 'section' | 'menu';
  path?: string;
  buttonCount?: number;
  status?: string;
  calibration?: Record<string, number>;
  page_object?: string | null;
  children?: AiScanTreeNode[];
}

export interface AiScanTreeData {
  tree: AiScanTreeNode[];
  summary: Record<string, number>;
}

/** 预览按钮元数据，不含任何业务数据 */
export interface AiScanButton {
  text: string;
  kind: string;
  scope: string;
  locator: string;
  risk: string;
  status: string;
  code_side?: string | null;
  opens_view?: string | null;
}

/** 输入框 / 搜索框 / 下拉等控件，不含实际输入值 */
export interface AiScanControl {
  text: string;
  kind: string;
  scope: string;
  placeholder: string | null;
  locator: string | null;
  disabled: boolean;
  status: string;
}

/** 数据列表占位：只有说明与悬浮操作名，数据留空 */
export interface AiScanTable {
  note: string;
  row_actions: string[];
}

export interface AiScanView {
  key: string;
  label: string;
  buttons: AiScanButton[];
  controls?: AiScanControl[];
  table?: AiScanTable | null;
}

export interface AiScanCopilotStep {
  action: string;
  text: string;
  target_id: string | null;
  effect?: string;
  ambiguous_text?: boolean;
}

export interface AiScanCopilotRecording {
  case_id: string;
  title: string;
  source: string;
  assertion_pom: string;
  status: string;
  steps: AiScanCopilotStep[];
}

export interface AiScanMenu {
  path: string;
  cn_path: string[];
  url: string;
  title: string;
  status: string;
  scan_status: string;
  page_object?: string | null;
  summary: Record<string, number>;
  calibration: Record<string, number>;
  copilot_recordings?: AiScanCopilotRecording[];
  views: AiScanView[];
}
