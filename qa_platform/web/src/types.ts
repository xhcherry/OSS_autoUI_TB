/** 后端统一响应结构 */
export interface ApiResp<T = unknown> {
  code?: number;
  msg: string;
  data: T;
}

/** 用例树节点（dir / file / case） */
export interface TreeNode {
  id: string;
  label: string;
  type: 'dir' | 'file' | 'case';
  /** 文件节点的原始文件名（如 test_main_operations.py），用于灰色副标题与搜索 */
  fileName?: string;
  nodeid?: string;
  markers?: string;
  description?: string;
  /** 所属业务组（如 "A组"），未命中业务组前缀时缺省 */
  group?: string;
  /** 能否在线上(生产)环境执行：可执行 / 不可执行（online 允许，no_online 一票否决） */
  online?: string;
  /** 子树内用例总数（dir / file 节点聚合；case 节点为 1） */
  caseCount?: number;
  /** 最近一次执行状态（dir / file 为该次运行整体聚合；未执行过则缺省） */
  lastStatus?: 'passed' | 'failed' | 'skipped';
  /** 最近一次执行完成时间（YYYY-MM-DD HH:MM:SS） */
  lastRunAt?: string;
  children?: TreeNode[];
}

/** 扁平化后的用例项（补充所属目录/文件信息） */
export interface CaseItem extends TreeNode {
  nodeid: string;
  dirPath: string;
  fileLabel: string;
  fileId: string;
}

export interface EnvItem {
  key: string;
  label: string;
}

export interface TaskRecord {
  task_id: string;
  exec_type: string;
  env: string;
  status: string;
  passed_count: number;
  total_count: number;
  duration: number | string;
  created_at: string;
}

export interface ReportItem {
  label: string;
  dir_name: string;
}

export interface TaskLogChunk {
  content: string;
  next_offset: number;
  finished: boolean;
  status: string;
}

export type ExecType = 'DIRECT';
