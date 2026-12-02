# AI 受控扫描（ai_scan）

`ai_scan` 用于探索目标 Web 系统页面并生成可评审 YAML，后续再统一从 YAML 生成 `pages/` 和
`tests/`。当前阶段只维护扫描架构，不直接生成或修改 Page Object 与业务用例。

命令中的 `python` 均指项目 venv：`d:\SRC\ossautoui\.venv\Scripts\python.exe`。

## 架构边界

| 路径 | 职责 |
| --- | --- |
| `core/simple_explorer.py` | 菜单、页面、Tab、默认视图编排和 CLI 实现 |
| `core/controls.py` | 控件、表头、可见表格行采集与敏感表头脱敏 |
| `core/policy.py` + `config/policy.yaml` | 动作分类、测试主机白名单、递归/动作/时间预算 |
| `core/runtime.py` | 唯一定位、隔离 Context、写请求拦截、视图观察和 UI 恢复 |
| `core/flows.py` | 弹窗/路由/popup 递归探索、显式业务场景、coverage 与续扫 |
| `core/inventory.py` | YAML IR、内容去重、原子写、coverage 门禁和平台投影 |
| `core/calibrate.py` | 扫描按钮与现有 `pages/` 定位器的只读 AST 对账 |
| `core/run_scan.py` | 多轮守护；只在完整覆盖且子进程成功时返回 0 |
| `config/` | 菜单映射、页面索引、动作策略和 `flows.example.yaml` |
| `state/manifest.yaml` | 平台树所需页面状态与汇总投影 |
| `primary/<section>/<module>/` | 每页 `inventory.yaml`、人工 `flows.yaml` 和 `calibration.yaml` |
| `runtime/` | 日志、错误、断点和写锁；已加入 `.gitignore`，不提交 |

依赖方向：`simple_explorer → flows → runtime → Playwright`。`inventory` 不依赖浏览器，
`runtime` 不写 YAML，自动探索和显式场景共用同一个受限动作执行器。

## 动作授权

自动探索把动作分为：

| mode | 含义 | 自动探索行为 |
| --- | --- | --- |
| `probe` | 新增/编辑/查看等打开视图或查询动作 | 在独立 Context 中点击并完整采集 |
| `scenario` | 保存、确定、删除、审核、支付、批量等 | 记录 `requires_flow`，不直接点击 |
| `manual` | 无法安全推断的动作 | 记录 `needs_review`，不点击 |
| `close/disabled` | 关闭辅助动作或禁用元素 | 不重复探索 |

所有 `probe` 点击都有两层保护：

1. 当前主机必须命中 `config/policy.yaml` 的 `allowed_hosts`；其他主机可额外通过
   `AI_SCAN_ALLOWED_HOSTS=host1,host2` 注入。
2. 点击前启用写请求守门，非 GET/HEAD/OPTIONS 默认中止并记录 `blocked_requests`；
   不记录请求体或输入值。

顶层动作使用独立 Browser Context，并复用登录 `storageState`。子动作在隔离分支内
递归，共享 `visited`、总时间预算和恢复状态。新弹窗、子路由、DOM 视图和新浏览器 Tab
都会完整采集按钮、下拉、控件和表格行，不再跳过行扫描。

### 调整策略

`config/policy.yaml` 的 `limits` 控制最大递归深度、单视图动作数、页面动作秒数和表格行数。
特殊动作可按下述形式覆盖，ID 从 inventory 复制：

```yaml
overrides:
  target:0123456789abcdef: probe   # probe / scenario / manual / close
```

定位目标必须在声明作用域内唯一。页面同名按钮、行按钮、下拉项均不允许用 `.first`
消歧；行按钮优先按 `row_key` 限定当前行，失败会记录 `blocked_target` 并进入 pending。

## inventory.yaml 契约

当前 `schema_version: 2`，保留平台所需的 `menu/views/actions/summary`，新增：

- `target_id`：按钮、下拉项和控件的稳定身份；行号不参与动作身份，视图和触发器参与。
- `coverage.status`：`complete / partial / failed`。
- `coverage.pending_targets`：超时、截断、歧义、缺少 flow、恢复失败等待办。
- `coverage.errors`：局部 DOM 采集错误。
- `flow_results`：显式业务场景步骤、断言与业务清理结果。
- `actions[].source_view/view_key`：明确的源视图和目标视图关系，不再只依赖同名文本。
- `table.headers/rows`：当前可见表格内容；手机号、电话、身份证、密码、账号、邮箱
  等敏感表头对应单元格写为 `***`。

`click_status=succeeded` 只代表 Playwright 点击执行，`outcome=no_change` 只代表未观察到
视图变化，都不等于业务成功。`ui_recovery` 和 `business_cleanup` 分别描述 UI 恢复与
业务数据清理，返回原页面不会被当作数据已回滚。

空页面只要没有采集错误和 pending 也可以是 `complete`；按钮数量不再决定扫描成功。
部分扫描合并不将旧元素标记为 `stale`，只有完整重扫才允许清理历史事实。

## 显式业务场景 flows.yaml

保存、删除等场景放在对应菜单目录，例如
`ai_scan/primary/<section>/<module>/flows.yaml`。完整示例见 `config/flows.example.yaml`，
该示例不会被自动执行。

写场景必须同时满足：

1. 当前主机在测试环境白名单；
2. 进程显式设置 `AI_SCAN_ALLOW_MUTATIONS=1`；
3. flow 声明 `mutating: true` 和非空 `covers/steps/cleanup/allow_writes`；
4. 写接口 URL 正则只放行该场景必要接口，其余写请求仍被拦截；
5. 行级编辑/删除通过变量覆盖 `row_key`，只操作场景自己创建的数据。

支持的最小操作集为 `click/fill/select_option/wait_text/wait_hidden`。变量使用
`${ENV_NAME}` 并从进程环境读取；执行结果不记录填写值。`entry_view` 支持 `default` 或
`tab:<名称>`，其他入口会明确报配置错误。`validate` 只允许 `wait_text/wait_hidden`，
其中 `wait_hidden` 要求所有同名文本消失。

`cleanup_after` 是从 1 开始的步骤号，默认等于 steps 数量。只有完成到该步骤后才执行
`cleanup`，因此创建前失败不会误删已有数据；达到步骤后即使后续断言失败也会清理。
清理失败则页面保持 `partial`，不能通过 `covers` 清除待办。非写场景禁止声明
`allow_writes`。

## 运行

```bash
# 扫描全部或指定板块；只自动执行 probe，写场景默认无授权
python -m ai_scan.core.simple_explorer --only 教务
python -m ai_scan.core.simple_explorer --menus
python -m ai_scan.core.simple_explorer --tabs --only 教务

# 多轮续扫：pending 目标优先，避免每轮都卡在前 25 个动作
python -m ai_scan.core.run_scan --only 销售,教务,教学 --rounds 20

# 只有人工审核 flows 后才显式允许写场景
$env:AI_SCAN_ALLOW_MUTATIONS = "1"
python -m ai_scan.core.simple_explorer --only 教务
```

退出码：`0` 完整成功；`1` 扫描/写盘失败或仍有 partial；`2` CLI/配置错误；
`130` 人工中断。登录失败、空菜单结果、无进展和达到最大轮次均不能返回成功。

## 维护与离线验证

改动 `ai_scan/**/*.py` 或 `inventory.yaml` 后按顺序执行：

```bash
python -m ai_scan.core.inventory dedup
python -m ai_scan.core.calibrate
python -m ai_scan.core.inventory verify
python -m unittest discover -s ai_scan\tests -v
```

`verify` 检查：必填字段、逻辑内容重复、指纹冲突、`#N` 残留、同源下拉分组、
coverage 与 scan_status 一致性、flows 写场景授权/清理结构及残留 JSON。旧 inventory
没有 coverage 时仍可读；新扫描一律写完整 coverage。

`ai_scan/tests/` 是不访问浏览器的架构单元测试，不是业务 UI 用例，也不会写入根目录
`tests/`、`pages/` 或真实业务环境。
