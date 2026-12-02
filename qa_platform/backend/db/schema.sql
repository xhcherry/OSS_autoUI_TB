-- 1. 测试用例元数据表
CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nodeid TEXT UNIQUE NOT NULL,
    module TEXT NOT NULL,
    file_path TEXT NOT NULL,
    func_name TEXT NOT NULL,
    title TEXT,
    description TEXT,
    markers TEXT,
    source_type INTEGER DEFAULT 1, -- 1: 手写 Pytest
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 2. 运行任务历史表
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    exec_type TEXT NOT NULL,      -- 执行模式，当前仅 DIRECT 直调 pytest（历史任务可能为已下线的 RUNNER）
    env TEXT DEFAULT 'default',   -- 目标测试环境标识（对应 env_profiles.py）
    status TEXT NOT NULL,         -- PENDING, RUNNING, FINISHED, FAILED, ERROR, CANCELLED, INTERRUPTED
    targets TEXT,                 -- JSON 字符串, 选中的 nodeids 或模块
    total_count INTEGER DEFAULT 0,
    passed_count INTEGER DEFAULT 0,
    failed_count INTEGER DEFAULT 0,
    skipped_count INTEGER DEFAULT 0,
    duration REAL DEFAULT 0.0,
    log_file TEXT,
    report_dir TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    finished_at TIMESTAMP
);

-- 3. 用例最近一次执行结果表（nodeid 级，用例树展示执行状态）
CREATE TABLE IF NOT EXISTS case_results (
    nodeid TEXT PRIMARY KEY,
    status TEXT NOT NULL,        -- passed / failed / skipped
    task_id TEXT,
    finished_at TEXT
);
