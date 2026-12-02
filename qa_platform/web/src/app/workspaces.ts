/** 一级工作区注册表：新增 Workspace 只在这里加一项 */
export type WorkspaceIcon = 'list' | 'graph';

export interface WorkspaceMeta {
  key: string;
  label: string;
  icon: WorkspaceIcon;
  route: string;
  apiPrefix: string;
}

export const WORKSPACES: WorkspaceMeta[] = [
  {
    key: 'cases', label: '用例库', icon: 'list',
    route: '/cases', apiPrefix: '/api/cases',
  },
  {
    key: 'aiScan', label: 'AI 扫描', icon: 'graph',
    route: '/ai-scan', apiPrefix: '/api/ai-scan',
  },
];

export function workspaceOf(path: string): WorkspaceMeta {
  return WORKSPACES.find((item) => path.startsWith(item.route)) || WORKSPACES[0];
}
