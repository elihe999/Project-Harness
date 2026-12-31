# AGENTS.md

> 本文件面向 AI Agent / 新接手开发者，提供快速理解和修改本项目所需的上下文。
> 人类可读的使用说明请看 [README.md](./README.md)。

---

## 1. 项目定位

**project-harness** —— 面向 vibecoding 的项目管理桌面 GUI 工具，独立运行。

两级结构：**项目 → 工单**。工单的类型是数据，不是代码里写死分支：内置「需求」「缺陷」，用户还可以在
「工单类型」对话框里加自己的类型（比如「技术支持」），加完就能照常建、筛、导出。每个类型自带
**编号前缀**（`REQ-001` / `BUG-001` / `SUP-001`）和**两段正文的标题**（需求是「需求描述 / 验收标准」，
缺陷是「缺陷描述 / 期望结果」）——参考 PingCode 的工作项类型，但只保留这两样随类型走。
工单的**状态按项目配置**：每个项目在「配置」页签里管理自己的状态（改名、排序、增删自定义状态），
每个状态固定归属四类之一 `todo / in_progress / done / cancelled`，不再按类型各写一套文案。
除了常规的增删改查，每条工单可以导出成 Markdown 或 AI 提示词，交给编码 Agent 去实现。

**关键设计原则**

- 界面是 `project_harness/web` 下的 HTML / CSS / JS（无框架、无构建；内嵌终端用本地打包的 `web/vendor/xterm.js`），
  通过 pywebview 装进原生窗口；除 pywebview（以及内嵌终端可选的 pywinpty）外没有其它第三方依赖
- 界面不直接碰数据：所有读写经由 `bridge.Api` → `storage.Store`
- **所有要落盘的东西都在同一个 SQLite 文件里**（项目、工单、工单类型、项目状态配置、界面偏好）。前端不用 `localStorage` /
  `sessionStorage` / cookie；窗口用 pywebview 的隐私模式打开，WebView2 的数据目录只在运行期间存在。
  唯一例外是自动 vibe coding 的任务输出日志：追加文本体积大，写在数据库旁的 `logs/<库名>/coding_tasks/<task_id>.log`，
  库里只存 `log_path`、`log_size`、`log_dropped`（超出上限裁掉的字节数）与字节游标；日志不进业务项目目录
- **原生会话追踪**（只追踪本应用 `CodingTaskManager._launch` 启动的 `atomcode` / `opencode` / `codex` 任务，外部手动会话不追踪）：
  `coding_tasks.agent_session_id` 存各工具原生会话 ID（AtomCode/Codex UUID、OpenCode `ses_...`，与内部 PTY 的 `session_id` 分开，旧库自动补列）。
  `_launch` 前快照该 `norm_path` 下已有会话 ID，在 `tick` / `_finalize` 里按「新会话 + 同工作目录 + 首条用户 prompt 匹配」
  认领并落库（终态后允许补写该字段，不改状态机；120s 超时放弃，不改启动参数，统一快照 + prompt 匹配）。三个纯只读适配模块
  `atomcode_sessions.py` / `opencode_sessions.py` / `codex_sessions.py` 经 `_AGENT_SESSION_READERS` 按 `tool_key` 分发；
  `get_coding_task_log` 在 `task` 外多带 `agent_progress`（phase / phase_label / 等待审批问题 / todos / usage / 最近工具与回复），
  不新增 bridge 公开方法，绝不往工具数据目录写文件。坑：OpenCode 2.6+ 用 `session_v2` / `session_message` / `session_part`
  新表（旧的 `session` / `message` / `part` 不再更新，须 v2 优先兼容 v1；`permission` 表是规则配置不是待审批队列）；
  Codex 读 `state_<N>.sqlite`（最大 N）的 `threads` 与 `sessions/**/rollout-*.jsonl`，`cwd` 常带 `\\?\` 前缀、
  rollout 的 user `response_item` 混有 `<INSTRUCTIONS>` 等系统包装段，匹配时优先用 `first_user_message` 并过滤包装段。
- 可预期的错误（输入不合法、名称重复、对象不存在、类型名下还有工单、状态名下还有工单）用返回值 `{ok: False, …}` 表达，不靠异常

---

## 2. 技术栈

| 项 | 说明 |
|---|---|
| 语言 | Python 3.9+（不依赖窗口的测试在 3.10、3.14 上跑过；窗口只在 3.14 的 Windows 上验证） |
| 窗口 | pywebview 6.x（Windows 下是 WinForms + WebView2），高分屏缩放由它自己处理 |
| 前端 | 原生 HTML / CSS / JS；`<dialog>`、容器查询、CSS 自定义属性 |
| 存储 | `sqlite3`，单文件库，autocommit，线程安全 |
| 依赖 | `pywebview`；内嵌终端可选 `pywinpty`（Windows ConPTY，未装则退回外部终端窗口），见 `requirements.txt` |
| 测试 | `unittest`（可直接用 pytest 跑） |

---

## 3. 目录结构

```
main.py                     启动入口：python main.py [--db 路径] [--serve] [--debug]
start.bat                   Windows 双击启动（用 pythonw.exe 启动窗口模式，不留控制台窗口）
requirements.txt
design-system/project-harness.md   设计系统（令牌 + 使用规则），和 app.css 的令牌保持同步
project_harness/
  bridge.py                 前端可调用的全部方法（窗口模式、浏览器模式共用）
  webapp.py                 WSGI 应用：静态文件（index.html 里注入令牌和已保存的主题）+ POST /api/<方法名>
  app.py                    窗口模式：创建 pywebview 窗口、系统的文件对话框
  automation.py             自动化：单守护线程调度器（Condition 等待最近到点任务）+ 全局单实例执行器
                            （daemon 线程、Event 协作停止）、纯函数组（next_fire / window_range /
                            match_filters / map_priority）；不 import storage，Store 由调用方注入
  native_dialog.py          自己实现的 Windows“选择文件夹”对话框（只用 ctypes）
  web/
    index.html              结构 + SVG 图标 sprite + 各对话框（项目 / 工单 / 工单类型 / 用例 / 计划 / 确认框）与项目配置页
    theme.js                根元素上没有主题时按系统偏好定下来（避免先闪一下另一种配色）
    app.css                 全部样式；设计令牌在 :root 和 :root[data-theme="dark"]
    app.js                  全部交互逻辑
    assets/audio/gongdan_xiao_ya.wav   自动化「语音播报提示」的提示音（语音：你有一个新的工单
                                       请注意查收）；必须放在 web/ 下才能被静态服务提供
    assets/vibe-terms.json    vibe 对话框右侧选词器的内置静态词库（12 一级 × 39 二级 ≈ 624 词 +
                              crossRefs 交叉引用索引）；同源 fetch 加载，导入词表只在内存生效、不落库
  cli.py                    参数解析、默认数据库位置、main()
  codetests.py              扫项目目录里已有的单元测试（pytest / PHPUnit）、映射回源文件、真跑一遍
  environment.py            本机开发工具监测：Git / npm / openspec / LeanSpec / Go / PHP / Java 是否安装（PATH 查找 + 版本命令），设置页「环境」用
  aicoder.py                自动 vibe coding：检测本机 AI 开发命令行工具、拼提示词、在项目目录代开终端启动
  coding_tasks.py           自动 vibe coding 的执行层：CodingTaskManager（PTY 会话监督、日志追加、
                            排队唤起、协作取消 / 超时、启动恢复）；不 import storage，Store 由调用方注入
                            （全局并发上限 = 设置项 settings.coding_max_running，1–8、默认 2；
                              `set_max_running()` 运行时可改，调小不打断在跑的任务，只影响新任务与排队唤起）
  atomcode_sessions.py      AtomCode 本地会话只读解析：按工作区与首条 prompt 匹配 session_id、汇总 .events/.todos 进度
  opencode_sessions.py      OpenCode opencode.db 只读解析：session_v2 优先兼容 v1，认领 ses_... 会话与进度/TODO/token
  codex_sessions.py         Codex state_*.sqlite + rollout jsonl 只读解析：认领 thread id、过滤系统包装段、汇总进度/计划
  terminal.py               内嵌终端：用 pywinpty 的 Windows ConPTY 起伪终端，后台线程读、bridge 轮询转发
  todoist.py                Todoist REST v2 客户端（标准库 urllib）：projects / create / update /
                            close / reopen，以及 task_payload 这份工单→任务的字段映射
  secrets.py                机密设置项的加解密（AES-256-GCM，密钥文件 / DPAPI 兜底），
                            SECRET_KEYS 决定哪些设置项要密文落库
  export.py                 纯函数：item_markdown / project_markdown / item_prompt /
                            test_cases_markdown / test_plan_markdown
  canvas.py                 纯函数：画布文档解析 / 变换、图遍历（walk_tree）与 XMind 生成（build_xmind）
  models.py                 Project / WorkItem / ItemType / StatusDef / TestCase / TestPlan / TestRun 数据类，
                            内置类型、状态类别与默认文案、优先级、测试各层状态的枚举常量
  storage.py                Store：项目 / 项目状态配置 / 工单类型 / 工单 / 测试用例 / 测试计划与执行 / 设置的
                            CRUD、校验、旧库迁移、异常体系
tests/
  test_storage.py test_export.py test_cli.py test_bridge.py test_webapp.py test_codetests.py
  test_environment.py       Git / npm / openspec / LeanSpec / Go / PHP / Java 探测、Windows .cmd 启动与版本输出；不依赖本机真的装了
  test_automation.py        自动化引擎：纯函数、执行器状态机（假禅道客户端）、调度器（假时钟 + 同步模式）
  test_secrets.py           密文落库、密钥文件 / 环境变量、坏密文、明文不出后端
  test_design_tokens.py     对比度门槛；设计系统文件与样式表一致
  test_native_dialog.py
  test_gui.py               端到端、关掉重开后的持久化、真实原生对话框、启动验证（都在子进程里跑）
  gui_runner.py             子进程入口：开真实窗口，执行场景、做重启验证或驱动原生对话框
  gui_scenarios.js          端到端场景（用真实的点击 / 输入 / 提交 / 按键）
  dialog_driver.py          用 Win32 消息驱动系统文件对话框
```

---

## 4. 一次调用怎么走

```
前端 app.js 的 call(method, ...args)
  ├─ 窗口模式：window.pywebview.api[method](...args) → Promise        （pywebview 的原生桥）
  └─ 浏览器模式：fetch POST /api/<method>，请求体是参数的 JSON 数组     （需要 Harness-Token）
        ↓
bridge.Api 的公开方法 → Store → {ok: True, ...数据} 或 {ok: False, error, kind, field}
```

- 两种模式下页面本身都由 `webapp.WebApp` 提供：窗口模式下交给 pywebview 的内置服务，地址是
  `http://127.0.0.1:<随机端口>/`；`--serve` 时由 `serve()` 用 wsgiref 起多线程服务。
- `app.js` 里 `call()` 的选择是动态的：有 `window.pywebview.api` 就走原生桥，否则走 HTTP。
- `call()` 内部还有一个**串行队列**：一次只发一个请求。并发压给原生桥时偶尔会有调用回不来，
  串起来发就没有这个问题；代价是每次多等一拍，毫秒级。
- `--serve` 没有 pywebview 也能跑（`cli.py` 因此把界面模块放在需要时才导入）。
- `index.html` 是带着三样东西发出去的（`WebApp._render`）：每次启动随机生成的令牌，和数据库里保存的
  主题、列表密度（分别填进 `<html data-theme="…" data-density="…">`）。这两项都必须赶在首次绘制前
  定下来，而页面脚本要到绘制之后才读得到数据库，所以只能这样随页面发给浏览器；没保存过时留空，
  主题交给 `theme.js` 按系统偏好补上，密度就是默认的「舒适」。两个值都只认白名单里的取值。

**数据模型**

```
projects      id, name(唯一), description, status, path, created_at, updated_at
project_statuses project_id(→ projects.id, 级联删除), key, label, role, position, builtin,
              created_at, updated_at                    PRIMARY KEY(project_id, key)
item_types    key(主键), name(唯一), prefix(唯一), detail_title, extra_title,
              builtin, position      （旧的 *_label 四列只留在 DDL 里兼容旧库，不再读写）
work_items    id, project_id(外键, 级联删除), type(→ item_types.key), number, title,
              description, outcome, status, priority, start_at, end_at,
              created_at, updated_at, iteration_id(→ iterations.id, 删迭代置空),
              parent_id(→ work_items.id, 删父置空), deleted_at（软删除标记，空＝未删除）
settings      key(主键), value          界面偏好：theme / last_project / show_archived / density，
                                        coding_max_running（编码任务全局并发上限，1–8，空＝默认 2），
                                        以及 todoist_token / todoist_project
todoist_links item_id(主键, → work_items.id, 级联删除), task_id, synced_at, synced_status
zentao_links item_id(主键, → work_items.id, 级联删除), project_id(→ projects.id, 级联删除),
              zt_project_id, zt_project_name, object_type, object_id, object_title,
              created_at                          （工单的禅道来源；索引 (zt_project_id, object_type, object_id)
                                                  支撑「同一禅道对象全库反查去重」）
automation_tasks id, project_id(外键, 级联删除), name, type, enabled, schedule_kind,
              schedule_time, interval_hours, target_type, voice_notify,
              filter_zt_project, filter_zt_project_name, filter_kind, filter_priority,
              filter_assignee, filter_status, filter_module, window_date_field,
              window_days, next_run_at, last_run_at, created_at, updated_at
                                                  UNIQUE(project_id, name)
automation_runs id, task_id(弱引用，不建外键：任务删除后历史保留，task_name 是快照),
              project_id(外键, 级联删除), task_name, trigger_kind(schedule/manual),
              status(running/success/partial/failed/stopped/skipped),
              created_count, updated_count, failed_count, skipped_count,
              duplicate_count, message, detail(JSON 明细 ≤200 条),
              started_at, finished_at, created_at
test_cases    id, project_id(外键, 级联删除), number, title, precondition, priority, status,
              created_at, updated_at                          UNIQUE(project_id, number)
test_case_steps  id, case_id(外键, 级联删除), position, action, expected
                                                              UNIQUE(case_id, position)
test_plans    id, project_id(外键, 级联删除), name, description, status, start_at, end_at,
              created_at, updated_at                          UNIQUE(project_id, name)
test_runs     id, plan_id(外键, 级联删除), case_id(外键, 级联删除), result, note,
              bug_item_id(→ work_items.id, 删了置空), executed_at  UNIQUE(plan_id, case_id)
project_files id, project_id(外键, 级联删除), path, vpath, note, size,
              created_at, updated_at        UNIQUE(project_id, path), UNIQUE(project_id, vpath)
project_folders id, project_id(外键, 级联删除), path, created_at, updated_at
                                                  UNIQUE(project_id, path)
work_item_cases  item_id(→ work_items.id, 级联删除), case_id(→ test_cases.id, 级联删除),
                 created_at                              PRIMARY KEY(item_id, case_id)
item_verifications item_id(主键, → work_items.id, 级联删除), command, runner,
                   last_result, last_run_at
item_runs     id, item_id(→ work_items.id, 级联删除), kind(handoff/verify), snapshot,
              result, elapsed_ms, created_at
iterations    id, project_id(外键, 级联删除), name, kind(iteration/milestone),
              start_at, end_at, created_at, updated_at    UNIQUE(project_id, name)
item_links    id, project_id(外键, 级联删除), from_item_id(→ work_items.id, 级联删除),
              to_item_id(→ work_items.id, 级联删除), relation(blocks/relates/duplicates),
              created_at                          UNIQUE(project_id, from_item_id, to_item_id, relation)
activities    id, item_id(→ work_items.id, 级联删除), field, before, after, created_at
canvases      id, project_id(外键, 级联删除), name, storage_path, filename,
              created_at, updated_at            UNIQUE(project_id, name)
              （画布内容在项目文件夹的 .pjm-harness/canvas/<filename> 里，这张表只存索引）
```

- 内置的两个类型写在 `models.BUILTIN_TYPES`，第一次打开数据库时灌进 `item_types`（`builtin=1`）：
  需求（`requirement` / `REQ`）、缺陷（`bug` / `BUG`）。自定义类型的 key 是 `c` 开头的随机串。
- `prefix` 留空时按名称自动挑一个没被占用的前缀；编号是「项目 + 类型」内的自增（`MAX(number) + 1`，
  单条 INSERT 完成），界面显示成 `<prefix>-001`：`REQ-001`、`BUG-001`、`SUP-001`
- 两段正文在库里的字段名是固定的 `description` / `outcome`，但标题（「需求描述」「期望结果」）由类型决定；
  前端、导出、提示词都按类型取文案，代码里不要写死某一种类型的说法
- **工单状态是项目级配置**（`project_statuses`）：内置四个状态 key 与 role 同名
  （`todo / in_progress / done / cancelled`，`builtin=1`，可改名与排序，不能改类别、不能删除）；
  自定义状态 key 是 `s` 开头的随机串，可改类别、可删除。状态名在项目内唯一
  （`DuplicateNameError(field="label")`）、最多 12 字；同一 role 至少保留 1 个状态；名下有工单的自定义状态不能删
- **业务逻辑只看 `role`，不要判断具体状态 key**：完成门禁、工具栏「开始 / 完成」、Todoist 关闭判定、
  `done` / `cancelled` 统计、列表排序、进度条分段都按 `role`。`_ITEM_ORDER` 先按 role
  （in_progress → todo → done → cancelled → 其它）再按 `position`
- 状态 key 不存在时 `_check_status()` 校验并抛 `ValidationError(field="status")`；新建工单 `status` 传空串时
  取第一个 `role=todo` 的状态
- 新项目在 `create_project` 末尾调 `_seed_statuses_for()` 灌默认四态；旧库在 `Store.__init__` 末尾
  `_seed_project_statuses()` 给存量项目补默认状态（项目已有任意状态就跳过，不覆盖改名后的配置）
- `WorkItem.status_label` / `status_role` 由存储层联表 `project_statuses` 带出，不在库里冗余存
- 优先级 `priority`：`high` / `medium` / `low`
- 项目状态 `status`：`active` / `paused` / `archived`
- 枚举值与中文文案的对应关系在 `models.py` 和 `app.js` 开头的对照表里，数据库里只存英文值
- 时间戳是**本地时间**字符串 `YYYY-MM-DD HH:MM:SS`；`update_*` 只在内容真的变化时才更新 `updated_at`
- `list_projects` 顺手带回 `total / done / cancelled`（所有类型合计），界面上的未完成数 = `total - done - cancelled`
- `list_work_items` 带回五样额外的东西：`stats`（当前类型下的状态分布）、`overall_stats`（项目所有工单的
  状态分布，忽略类型与筛选，给顶部总览进度条用）、`counts`（项目里每种类型各多少条）、`types`（全部类型定义）、
  `statuses`（项目状态配置，按显示顺序）。各统计项里的 key 都是状态 key，调用方按 `statuses` 遍历；
  顶部进度条只看 `overall_stats` 与 `statuses`，不随类型标签或筛选变化
- 类型的删除有门槛：内置类型不能删、名下还有工单的不能删、最后一个类型不能删
- `settings` 表只存偏离默认值的项：允许的键和取值在 `storage.SETTINGS`，空值表示清除这一项。
  表用 `CREATE TABLE IF NOT EXISTS` 建，旧版本的数据库打开时自动补上
- 旧库（`requirements` 表、`kind` 列那一版）由 `Store` 打开时原地迁移成 `work_items` + `item_types`，数据不丢
- **测试**是独立的三层（用例 / 计划 / 执行），四张表都挂在项目下（删项目一起删），和 `work_items` 只有一个弱连接：
  `test_runs.bug_item_id`，删掉那条工单时置空、行还留着。测试不参与工单类型那套编号和文案
- 用例编号 `TC-001` 同样是「项目内自增」（`MAX(number) + 1`）；计划不编号，用 `UNIQUE(project_id, name)` 区分
- 用例状态 `draft` / `ready` / `deprecated`；计划状态 `pending` / `running` / `done`；
  执行结果 `untested` / `passed` / `failed` / `blocked` / `skipped`
- 计划的六项统计（总 / 通 / 失 / 阻 / 跳 / 未）由 `_PLAN_SELECT` 的 `LEFT JOIN test_runs` 现算，不落冗余列
- 记结果时顺手推进计划：结果不是 `untested` 而计划还是 `pending` 就改成 `running`；退回 `untested` 会清掉 `executed_at`
- 步骤整组替换（`_write_steps`）：`update_test_case` 不传 `steps` 就不动它，传 `[]` 才清空。
  存之前过 `_normalize_steps`——两头都空的行丢掉、只写预期的顶到「操作」里、最多 100 步
- `create_test_plan` 先用 `_check_plan_cases` 校验用例（存在、同项目），通过之后才插计划行；
  顺序反了会把校验失败的半条计划留在库里
- **新建用例必须落在计划里**：`create_test_case` 写完用例就把它挂进项目的「默认计划」
  （`DEFAULT_TEST_PLAN_NAME`，按名称查找；没有就由 `_default_plan_id` 自动创建，描述见
  `DEFAULT_TEST_PLAN_DESC`），再写一条 `untested` 执行记录，这样用例建完就能直接执行。
  默认计划已存在时复用、不重复建；手工建的计划照旧，不受影响
- **资料管理**（`project_files`）：只挂在项目下，不关联单条工单；只存本机路径引用，不复制文件内容。`path` 是绝对路径，
  `vpath` 是软件内虚拟相对路径（如 `设计稿/v1/a.png`，父目录段即「虚拟文件夹」，最后一段即显示名）。
  两者在项目内各自唯一，写入层用 `normcase` / `casefold` 判重
- **虚拟文件夹落库**（`project_folders`）：允许空文件夹单独存在（界面「新建文件夹」→ `save_project_folder`），
  与资料 `vpath` 的父目录段同源；登记/改路径资料时由 `_ensure_folders` 自动补齐祖先文件夹行，
  所以删光文件夹里的资料后空文件夹仍然保留。删除文件夹（`delete_project_folder`）连同子文件夹与其下的
  资料登记记录一起移除（不碰本机原文件），返回 `{folders, files}` 计数供前端提示
- 「批量导入」（原「添加文件夹」）是**一次性快照**：`bridge.Api.save_project_files` 递归扫描当时存在的
  文件逐条落库，跳过 `.` 开头的隐藏项和 `.git` / `node_modules` / `__pycache__` / `.venv` / `venv`，
  单次最多 500 个；之后磁盘上的增删不会自动同步
- 文件是否存在不落库：读取时由 `_file_json` 实时 `Path(path).is_file()` 得出 `missing`，
  前端据此显示「文件已移动」；可用 `relocate_project_file` 只改 `path` 重新定位，虚拟路径不变
- `note` 是资料备注，既可在资料列表行上的「编辑资料」对话框里改，也可选中一行后在右侧
  `files-detail` 面板原地编辑并点「保存备注」（走 `update_project_file` 只提交 `note`）；
  资料列表按虚拟路径或备注搜索
- 资料的**类型**按扩展名现算（`models.file_kind`，不落库）：`image` / `video` / `audio` /
  `document`（常见文档：pdf、Office、纯文本、Markdown、CSV 等）/ `file`（认不出来的都算「文件」，
  没有扩展名同理）。`_file_json` 带出 `kind` 与 `kind_label`，列表的「类型」列与工具栏的类型筛选都读它；
  筛选是前端过滤（`state.fileKind`），不给 `list_project_files` 加参数
- **闭环**（工单 ↔ 用例 ↔ 验收 ↔ 交接）：`work_item_cases` 是双向关联（同项目校验，删任一端级联清理）；
  `item_verifications` 保存验收命令（`command` 留空即未配置）与可选开关 `auto_run`（默认 0）；
  手动触发与「编码任务成功后自动触发」共用 `Api._execute_verification`，超时 180 秒、输出截断 4000 字符，
  自动触发只在 `succeeded` 终态且命令非空时由 `CodingTaskManager.on_task_succeeded` 回调在后台线程执行，
  工作目录取任务的 `norm_path`；`item_runs` 只追加不修改，`kind=handoff` 记交接包导出、`kind=verify` 记验收执行，
  `trigger=manual/auto` 区分触发来源。
  `build_handoff` 组装交接包（Markdown / JSON），`check_item_gate` 在状态切为完成前列出未通过的
  覆盖用例、最近一次失败 / 未执行的验收命令，以及该工单活跃（queued / running）的 coding 任务，
  由用户确认后才切换；前端 `changeStatus` 与工单编辑保存两处入口共用 `confirmItemGate`，门禁只提示不强制拦截
- 既有入口 `build_prompt` / `export_work_item` 保持不变，交接包是新增能力
- **规划与节奏**（P1）：`iterations` 是项目下的时间盒（迭代 / 里程碑），删除时间盒时工单保留、
  `iteration_id` 置空；`work_items.parent_id` 表示父子层级，删父工单时子工单保留、`parent_id` 置空。
  `item_links` 是工单间关系（`blocks` 阻塞 / `relates` 关联 / `duplicates` 重复），写入前做可达性
  环检测，成环时拒绝并列出环上的工单编号；跨项目关系拒绝。`activities` 只追加地记录工单的状态 /
  优先级 / 两段正文变更（before/after 各截 200 字符），随工单级联删除，不提供编辑或删除方法
- **迭代列表在前端也按项目隔离**：`state.iterations` 配 `state.iterationsProjectId` 标明这份属于哪个项目，
  渲染（工具栏「迭代」筛选、详情「时间盒」行、管理对话框）一律走 `iterationList()`，项目对不上就当空；
  换项目的每个入口（`selectProject`、新建项目、归档 / 恢复、删项目后的 `bootstrap`）都先 `resetIterationState()`
  再 `refreshIterations()`。**别只清 `state.iterations` 不重新拉**：切到没有时间盒的项目后下拉会留着上一个项目的迭代
  （出过这个 bug，`tests/gui_scenarios.js` 里「迭代不跨项目」那一条盯着它）
- **「编码任务」分区标签页**（`state.section = 'coding'`，在「画布」与「自动化」之间）：项目内全部
  AI vibe coding 执行记录左列表右详情，只读 `list_coding_tasks` 与 `get_coding_task_log`（带
  `agent_progress`）渲染 AtomCode / OpenCode / Codex 阶段 / TODO / token / 最近工具与终端预览；不另起 PTY，「打开终端」
  复用 `openCodingTaskDialog`。2s 自续轮询挂在 `renderSection`，离开分区即停、切项目由 `reloadAndRender`
  统一 `resetCodingSectionState` 作废；终端弹窗打开时页内不拉日志以免抢串行队列。
- **自动化**（`automation_tasks` / `automation_runs`）：任务归属单个项目、名称项目内唯一，目前只有
  「禅道工单自动同步」（`zentao_sync`，仅在 `zentao_connected=1` 时可选）。调度是**单守护线程**
  （`Scheduler`，Condition 等待最近 `next_run_at`，错过不补跑、撞车记 `skipped`），执行是
  **全局单实例**（`Runner`，每次执行一个 daemon 线程、同一时间最多 1 个，停止用 `Event` 协作、
  当前条目处理完后终止，连续失败 5 条熔断、总耗时 10 分钟超时）。**HTTP 全部在 Store 锁外**，
  Store 调用都是短临界区，UI / 调度 / 执行三线程共享一个 Store 不互饿。
  `automation_runs.task_id` **不建外键**（任务删除后历史保留，`task_name` 是快照）、`project_id`
  级联清理；统计含 `duplicate_count`（跨项目去重跳过的计数）与 `detail`（JSON 明细 ≤200 条）。
- **禅道去重不变量**（规则 A）：同一禅道对象（`zt_project_id + object_type + object_id`）在全库
  所有项目内**最多对应一条未删除的本地工单**。自动同步与手动「从禅道同步」共用
  `Store.find_zentao_link` 全库反查（联表排除软删工单）：命中本项目 → 只更新标题与两段正文；
  命中其他项目 → 自动路径记 `duplicate_count` 跳过、手动路径 `kind="duplicate"` 拒绝创建。
- **同禅道项目跨项目引用警告**（规则 B）：保存 / 启用任务时若所配禅道项目已被**另一个项目**的
  启用中任务引用（`find_enabled_tasks_by_zt_project`，排除本任务与本项目），返回
  `{ok: True, warning}` 不落库，前端确认后带 `confirmed: true` 重发；同项目内引用不触发。
- **语音播报提示**（`voice_notify`，随任务定义走、不进 settings）：执行结束且有同步成果
  （新增+更新>0）时播放一次 `web/assets/audio/gongdan_xiao_ya.wav`，每次执行最多一次、与条数无关。
  **纯前端机制**：音频经 WebApp 静态服务提供（`_MIME` 登记 `.wav`、CSP 加 `media-src 'self'`），
  播报判定挂在轮询落定环节（`knownRunIds` / `playedRunIds` 是页面内存态，刷新后不回放历史 run）；
  播放失败一律静默。完成感知不依赖「看到过 running」：每次轮询直接比较各任务最新终态 run，
  极短的执行也不会漏

---

## 5. 常用命令

```bash
# 运行
python main.py
python main.py --db D:\tmp\dev.db          # 不影响正式数据
python main.py --serve --port 8765         # 浏览器模式，不需要 pywebview

# 全部测试（窗口相关的用例会真实弹出窗口，半分钟左右自行关闭）
python -m unittest discover -s tests -v

# 不跑窗口相关用例
PROJECT_HARNESS_SKIP_GUI=1 python -m unittest discover -s tests -v

# pytest（用 python -m 确保是同一个解释器；PATH 里裸的 pytest 可能属于另一个 Python）
python -m pytest

# 界面的设计检查（design 插件的工具，需要 Node；先把应用用 --serve 起起来）
node <design 插件>/scripts/design-lint.mjs <把 app.css 包进 <style> 的临时 html> design-system/project-harness.md --spacing
node <design 插件>/scripts/audit.mjs http://127.0.0.1:8765/ 1440,1180,900 --surface operate
```

双击启动不留黑框：`start.bat` 取解释器旁边的 `pythonw.exe` 启动后立刻退出。pythonw 下 `sys.stdout` /
`sys.stderr` 都是 `None`，所以 `main.py` 在进 `cli.main` 之前先把它们接到
`%APPDATA%\project-harness\launcher.log`（追加，每次启动一段）。排错要在终端跑 `python main.py`；
别把 start.bat 改回 python.exe——那会重新留下一个命令行窗口。

没装 pywebview 或设置了 `PROJECT_HARNESS_SKIP_GUI=1` 时，窗口相关的用例自动跳过，其余照常运行。
**跑窗口用例要用装了 pywebview 的那个解释器**，不一定是 PATH 里的 `python`。

---

## 6. 约定与踩过的坑

**bridge.Api 与 pywebview**

- pywebview 用 `inspect.getfullargspec(method).args[1:]` 生成 JS 端的包装函数，所以**公开方法必须是具名参数**
  （不能是 `*args`），套装饰器时必须保留 `__signature__`（`bridge._endpoint` 已经处理）。
  `tests/test_bridge.py` 锁定了这两点。
- Api 对象上**所有不以 `_` 开头的属性都会暴露给页面**（对象还会被递归展开），所以内部状态一律 `_` 开头，
  公开方法只保留前端真正要用的那些（`test_only_the_intended_methods_are_public`）。
- Python 方法抛异常会变成 JS 端的 reject，并往 stderr 打一屏 traceback。可预期的错误一律用
  `{ok: False, error, kind, field}` 返回；`_endpoint` 装饰器把 `StoreError` 的几个子类转成这种返回值。
- **js_api 是在工作线程里被调用的**，不是 UI 线程。sqlite 连接因此要 `check_same_thread=False` 并整体持锁
  （`Store` 的每个公开方法都被 `_synchronized` 包着；`--serve` 的多线程服务同样依赖这一点）。
- **代码测试会起子进程**（`codetests.run`）：cwd 是项目路径，`creationflags=CREATE_NO_WINDOW`
  免得弹黑框，超时 `DEFAULT_TIMEOUT=180` 秒，输出只留尾部 4000 字符。它是唯一会执行外部命令的
  读取类功能，路径一律来自项目的 `path` 字段，不接收前端传的任意路径。
- `pytest` / `phpunit` 的探测结果按项目缓存在 `codetests._PROBED` 里（探测一次要起进程），
  缓存键是 `(项目根, "pytest", 手填的解释器)`：设置页里改了路径，键就变了，自然重探；
  同环境换了 PATH 则要 `detect_runners(..., refresh=True)` 才重新找。
- 设置页手填的 `python_path` / `phpunit_path` 由 `bridge.run_code_tests` 读出来传给
  `codetests.run`：**先按填的试，失败再回落到自动探测**，别写成「填了就只认填的」——
  填错一个路径不该让本来能跑的项目变成跑不了。
- `window.evaluate_js()`：脚本返回 Promise 时不会等待，要用 `callback=` 形式拿结果；脚本返回 `undefined`
  时回调根本不会被调用，所以注入的脚本要以一个有值的表达式结尾。
- `window.native.Handle` 是 .NET 的 `IntPtr`，pythonnet 3 下不能直接 `int()`，用 `app.window_handle(window)`。
- **pywebview 自带的文件夹对话框在本项目验证的环境里（pywebview 6.2.1 + pythonnet 3.1.0）是坏的**：
  对话框一关闭就抛 `TypeError`，选中的路径丢失。所以 Windows 上用 `native_dialog.py` 自己通过 ctypes 调
  `IFileOpenDialog`（新开的 STA 线程、以主窗口为所有者），不要改回 `create_file_dialog(FOLDER)`。
  「另存为」仍然用 pywebview 的 `create_file_dialog(SAVE)`，它是正常的。
- `webview.start()` 保持默认的隐私模式，只传 `storage_path`：关闭窗口时 pywebview 会删掉这个目录，
  数据目录里只剩数据库文件。不要改成 `private_mode=False`——那是为了跨启动保留浏览器的存储，
  而这个应用没有任何需要保留的浏览器数据。
- 页面地址是 WSGI 应用，pywebview 会**为每个窗口单独起一个本地服务、端口随机**
  （`webview/window.py` 的 `_initialize`），所以多个实例同时运行互不影响。
  `webview.start()` 里那段“非隐私模式用固定端口 42001”的逻辑只针对本地文件 / 远程网址，不走这条路。

**webapp.py 与安全**

- 页面由监听在 `127.0.0.1` 的本地 HTTP 服务提供，`/api` 有三道防线，防止别的网页借用户的浏览器调用：
  校验 `Host` 必须是回环地址（挡 DNS 重绑定）；只接受 `Content-Type: application/json`（跨站的“简单请求”带不上）；
  要求带上每次启动随机生成、只注入到同源 `index.html` 里的 `Harness-Token`。
- CSP 很严（`default-src 'none'`）：**不能有内联脚本、内联样式、`on*=` 事件处理器**。动态样式只能由脚本设置
  `element.style.x`，不能往 `innerHTML` 里塞 `style="…"` 属性（会被拦掉，而且不报错）。
- 新增静态文件类型要登记到 `webapp._MIME`。静态文件允许子目录（如 `web/vendor/xterm.js`），但仍禁止越出 `web/`。

**前端**

- 来自数据库的文本写入 DOM 前都要转义：`html\`\`` 模板的插值默认转义，确实要插入标记时用 `raw()`。
  **`raw()` 返回的是只供模板插值使用的包装对象**，拿去做字符串拼接会得到 `[object Object]`（出过这个 bug，
  端到端场景里有一项专门检查）。别处的元素（图标 `icon()`、插进模板的 DOM 节点）同理，`html\`\`` 里插节点要
  让模板把它当标记渲染，不要指望字符串化。
- 颜色、字体、间距只用 `app.css` 里的令牌。新增或修改令牌时要同步 `design-system/project-harness.md`
  （`tests/test_design_tokens.py` 会检查两边一致），并且浅色、深色两套都要过对比度门槛：
  文字 ≥ 4.5:1，图标与控件边界 ≥ 3:1。
- 破坏性操作走 `confirmDialog()`（`role="alertdialog"`，默认焦点在「取消」上）。它的结果由按钮**同步**结算，
  不要改回依赖 `dialog` 的 `close` 事件：`close` 事件是异步派发的，确认框连续开关时结果会交给错误的调用方。
- 表单（`#project-form` / `#item-form` / `#type-form` / `#config-basic-form` / `#config-status-form`）都带
  `novalidate`：校验和错误文案由前端自己做，交给浏览器的原生校验会把 `requestSubmit()` 拦下，自定义提示永远不显示。
- 事件监听器过 `guard()`：它只锁**触发这次操作的那个元素**（`dataset.pending`），别改回一把全局锁——
- **连续输入的输入框（用例/代码搜索）不套 `guard()`**：guard 锁的是元素，第二次及以后的输入会被直接
  吞掉，表现成「框里是新词、列表还是旧词的结果」。改动搜索词之后由 `refreshTests()` 的 `testSeq` 丢弃
  过期结果，再加 150ms 防抖（`testSearchTimer`）避免每敲一个字发一次请求。
  全局锁会把同时进行的其它操作一起吞掉，表现成“点了没反应”。
- **全局设置页**是侧栏底部「设置」那一栏（`#open-settings`），整页替换工作区（`state.page` 为 `items` /
  `settings`，显隐由 `renderPage()` 统一管，`renderHeader()` 不再自己改 `hidden`）。里面三块：主题三选
  （「跟随系统」= 清掉 `theme` 这一项）、列表密度（`comfortable` / `compact`）、显示已归档的项目。
  新增设置项时加在 `storage.SETTINGS` 白名单里、`app.js` 里给个 `set*` 函数、控件放进设置页即可；
  **只把偏离默认值的那一档写进库**（比如密度只存 `compact`，切回舒适写字空串清掉）。
  **主题同理**：库里 `theme` 只存 `light`/`dark`（跟随系统写空串清除）；根元素 `data-theme` 则始终等于当前生效的
  `light`/`dark`（深色 CSS 只有 `:root[data-theme="dark"]` 没有媒体查询兜底，删掉会强制浅色），三态由 `themeMode` 区分，
  顶栏按钮与设置页三选统一由 `applyTheme` 同步，跟随系统时监听 `matchMedia` 变化。
- 「显示已归档的项目」有两个控件（侧栏勾选框、设置页开关），统一走 `setShowArchived()`：改状态、存库、
  重载项目列表、同步两处控件都在这一处，别在事件里各写一遍。
- **编码任务的并发上限是设置项**（`settings.coding_max_running`，1–8，空＝默认 2）：
  设置页「常规」里的数字输入 `#settings-coding-max-running` → `setCodingMaxRunning()` → `save_setting`；
  后端 `bridge.save_setting` 存完立刻调 `_sync_coding_limits()` 把值交给 `CodingTaskManager.set_max_running()`，
  `Api.__init__` 与 `start_coding_task` 也会各同步一次（库里可能被别处改过）。
  `bridge._public_settings` 用 `setdefault` 补默认值，所以页面永远拿得到当前生效的那个数。
- 列表密度只在根元素上挂 `data-density="compact"`（`applyDensity()`），CSS 用
  `:root[data-density="compact"] .item-table td { height: 30px }` 收紧行高；默认「舒适」不挂属性。
  设置页里量行高要先回到工单页——设置页打开时列表是 `hidden` 的，量出来是 0。
- **主视图页签（项目 / 总览）**在右侧面板顶部（`#view-tabs`，`state.view` 为 `project` / `overview`）：
  `renderPage()` 统一管 `#view-tabs` / `#workspace` / `#blank-projects` / `#settings-page` / `#overview-page` 的显隐；
  设置页整页替换时视图页签一起收起来。总览不再是弹窗：上半部分是 `#overview-active`（`projects_overview` 返回的
  `active_items`，只有 `role=in_progress` 的工单，按 `end_at` 升序、空值最后），一条 `hr.overview-divider` 下面是
  原弹窗内容（`#overview-body` 的项目进度卡片/列表、`#overview-views` 视图切换、`#overview-status` 筛选）。
  左侧点项目、总览点工单（`enterOverviewItem`）或卡片（`enterFromOverview`）都会切回 `project` 视图；
  总览页下 `/`、`N` 快捷键不作用于隐藏的工作区。
- **测试管理是项目内的分区页签**，不跨项目：`state.section`（`items` / `tests` / `files` / `config`）由 `renderSection()` 统一切显隐
  （顺手收掉工单区的标签页、工具栏和搜索框），`state.testView`（`cases` / `plans`）管「用例库」和「测试计划」两层。
  三层数据都在 `state` 里（`cases` / `plans` / `plan` / `runs` / `progress`），`refreshTests()` 一次拉齐当前层并用
  `testSeq` 挡竞态；切页签、切项目之后走 `reconcileTestSelection()` 把选中收敛到还存在的那一条。
- **代码测试**（第三个页签）与用例库/计划是两套东西：数据全部来自扫目录，不落库。`state.codeFiles`
  （有测试的源文件）、`codeUntested`、`codeOrphans`（对不上源的测试文件）、`codeRuns`（目标 → 上次运行结果）
  都在内存里，切项目或点「重新扫描」才重来（`codeScanned` 记着这份扫描属于哪个项目）。
- 映射**只认文件名**（`test_x.py` / `x_test.py` / `XTest.php`）。别改回按 `import` 猜：那会把
  「引用过」当成「测过」，满屏都是绿的但没有意义。PHP 命名对不上时才用 `use` 里的类名兜一次。
- 运行结果统一走 JUnit XML，两个 runner 用同一个 `parse_junit`。状态只有
  `passed / failed / error / unavailable / timeout` 五种，`unavailable` 是「没装 pytest/phpunit」，不是失败。
- 测试的编号、状态、结果文案各有各的枚举（`TEST_CASE_STATUSES` / `TEST_PLAN_STATUSES` / `TEST_RESULTS`），
  别复用工单那套 `state.types` 的文案；计划里的行是 `test_runs`，不是工单
- 行内的小操作不整页重画：`setRunResult` 只改那一行的 pill 和进度文字，备注也是失焦即存。
  「提缺陷」成功后把 `BUG-xxx` 回填进这一行并撤掉按钮，不重新拉整张表
- 切分区/页签之后紧接着断言 DOM 的测试用例要等渲染跟上（`await until(() => state().testView === …)` 只等到状态，
  列表和空状态是 `refreshTests()` 之后才画的），`tests/gui_scenarios.js` 里踩过一次
- 「工单类型」对话框只改类型定义（名称、前缀、两段正文标题）：增删改之后后端回一整份 `types`，前端
  `applyTypes()` 重建标签页和各处文案。**类型名、前缀、两段正文标题都不要写死在前端逻辑里**
  （`state.types` 为空时才用兜底文案）。状态文案不归类型管，见下一条。
- **工单状态配置**存在 `state.statuses`（来自 `list_work_items` 的 `statuses`），改状态走「配置」页签，
  对应端点 `list_project_statuses` / `save_project_status` / `delete_project_status` / `reorder_project_statuses`。
  前端一律用 `statusLabel()` / `statusRole()` / `statusIcon()` / `statusTarget(role)` 取信息；CSS 与 DOM 用
  `data-role` 选颜色和图标，`data-status` 仍是具体状态 key（筛选、列标识、看板计数），两套别混用。
  删掉或改掉状态后编辑对话框/看板/图例都要跟着重画（`save_project_status` 等会返回最新 `statuses`）。
- **画布是项目内的分区页签**（`state.section` 多一个 `canvas`，放在「资料」之后、「自动化」之前）：
  每张画布一个 JSON 文件，位于项目文件夹的 `.pjm-harness/canvas/` 下，**文件是内容的权威存储**，
  `canvases` 表只存索引（名称、存储文件夹、文件名）；文件里不存画布名，名称以索引为唯一来源。
  索引里的 `storage_path` 是创建时的绝对路径：项目路径变了画布按「缺失」占位，用「重新指定存储文件夹」
  （`relocate_canvas`）从项目现有文件夹里找回，**不做自动改指**；`missing / corrupt` 时只占位，不重建、不覆盖文件。
  节点 / 连线 / 视图的每次变更都在 `Store` 锁内完成「读 → 纯函数变换 → 写」，不接收前端传来的整份文档。
  文件名由 `canvas.safe_canvas_filename` 生成（非法字符转下划线、处理 Windows 保留设备名），导出 XMind 由
  `canvas.build_xmind` 生成（mimetype 为第一个 ZIP 条目，菱形依赖只挂最先发现的父节点）。
- **画布上的工单节点按工单类型的配置色着色**：颜色不写进画布文件（`canvas._normalize_nodes`
  对引用节点恒把 `color` 清空），由 `storage.canvas_ref_summaries` 联表带出 `item_types.color`、
  `bridge._canvas_nodes_meta` 塞进 `node["color"]`；前端 `nodeElement` 只设 `--canvas-node-color`
  自定义属性（CSP 不允许内联 style 属性），CSS 用左侧 3px 色条 + 8% 同色底，失效节点退回中性灰。
  改了类型颜色重开画布即生效。
- **画布上的图片 / 音频 / 视频资料节点自带预览**：`storage.canvas_ref_summaries` 为 file 节点多带一个 `kind`
  （`models.file_kind` 按扩展名算，不落库），`bridge._canvas_nodes_meta` 据此给 `file_kind`，图片加 `thumb`、音频加
  `audio`、视频加 `video`（都是 `/media/<资料 id>`）。文件由 `webapp` 的 `GET /media/<id>?t=<令牌>` 现读本机文件返回，
  **只认库里登记过的资料 id、不接受路径**，页面因此拿不到读本机任意文件的能力。`<img>` / `<audio>` / `<video>`
  带不了请求头，令牌走查询串（同源 + 回环 Host 校验 + `Referrer-Policy: no-referrer` 兜住）；这是唯一允许缓存的响应
  （`Cache-Control: private, max-age=300`，其余仍 `no-store`）。**不做服务端缩放 / 转码**：整份响应走流式、Range
  每次只读一段，不能为了预览把视频整个读进内存。图片与视频封面按容器裁切（210×104）；音频是小播放器
  （`▶` + `00:00/03:21`，`canvasAudio` 记着进度让重画之后接着播）；视频点播放键打开 `#canvas-video-dialog`
  （90vw × 90vh，原生 controls），关闭 / Esc 后暂停并清掉 `src`、焦点还给节点，画布不跳转。同一张画布只响一段。
  文件读不到或浏览器不支持这个格式 / 编码时，收回成普通节点或提示无法播放。
- **画布自动画图**（`bridge.autodraw_canvas` → `Store.autodraw_canvas` → `canvas.plan_autodraw`）：
  把项目里未删除的工单全部铺到画布上（按类型分列、一列 8 个后换列，新节点排在已有内容右侧），
  并把 `item_links`（阻塞 / 关联 / 重复，标签取 `models.LINK_RELATION_LABELS`）与 `work_items.parent_id`
  （标签「父级」）画成连线；`work_item_cases` 里挂在未删工单上的用例也一起上画布（单独成块排在工单列右侧），
  `工单 → 用例` 画成标签「用例」的连线——**只取有工单挂着的用例**，否则整个用例库都会堆上去。
  **只补不改**：已经在画布上的工单 / 用例不重复添加、不挪位置，已有同向连线跳过；
  会成环的连线（`canvas.would_cycle`）计入 `skipped_edges` 跳过，不报错。
  前端入口是工具栏「自动画图」和画布空白处右键菜单；画布已有内容时先 `confirmDialog()` 确认。
- **画布右键菜单**（`openCanvasMenu` / `closeCanvasMenu`，元素是 `#canvas-menu`，样式复用 `.menu`）：
  节点上是「打开详情 / 编辑文字」「删除节点」，连线上是「重命名连线 / 删除连线」，空白处是
  「添加便利贴（落在光标位置）/ 添加元素… / 自动画图 / 适应画布」。右键不吃 `pointerdown` 的拖动与平移
  （`beginCanvasDrag` / `beginCanvasPan` 里 `event.button` 直接返回），捕获阶段 `pointerdown` 关菜单，
  Esc 也关。连线标签 `text` 带 `data-edge-id` 且可点：点标签等于点线（选中），双击标签或线都能改名。
- 连线（`.canvas-edge` / `.canvas-edge-hit`）带 `vector-effect: non-scaling-stroke`：缩到 60% 时线仍 1.5px、命中区仍按屏幕像素 14px，否则自动画图排出来的关系在缩小后几乎看不见也不好点。
- 界面偏好一律用 `saveSetting(key, value)`（`app.js`）经 `save_setting` 写进数据库，启动时从 `app_info`
  返回的 `settings` 里读。**前端不要用 `localStorage` / `sessionStorage` / cookie**（有测试盯着）。
  `saveSetting` 不阻塞当前操作（返回回执的 promise，可以 `await`），而且**不做乐观更新**：
  `state.settings` 只放后端回来的那份，所以 `harness.state().settings` 可以用来等一项设置真正写进去
  （`''` 表示这一项被清掉了）。
- `window.harness` 是给端到端测试和截图脚本用的操作入口，正常的交互逻辑不要依赖它。
  `harness.state()` 里带 `page`（`items` / `settings`）、`view`（`project` / `overview`）、`overviewActive` 和 `density`，
  `harness.openSettings()` 直接进设置页。
- 改了界面后的检查顺序：`test_design_tokens.py` → 截图逐屏看（浅色 / 深色、空状态、对话框、窄窗口）→
  design 插件的 `audit.mjs`。audit 里有两类是已知且刻意保留的：`consoleError` 是审计工具自己往页面注入样式
  被 CSP 拦下；`edge` 是侧栏 / 工具栏 12–20px 的边距，桌面应用外壳不需要按页面排版留 24px。

**Todoist**

- **单向同步**。本应用是源头，Todoist 是副本：只往下推，不拉 Todoist 的改动回来（连「在手机上打勾
  回写本地状态」也没做）。要做双向得先解决「谁赢」的冲突规则，别顺手加个轮询就当成同步。
- 链接表 `todoist_links` 是唯一的状态：有链接就 update，没链接就 create。**不要**靠标题或时间戳去猜
  某条工单推过没有——改了标题就会重复建任务。
- 状态机在 `bridge._push_one` 里：工单状态的 `role` 属于 `todoist.CLOSED_STATUSES`（done / cancelled）→ `close`
  （已经关过就不再关）；从关闭态回到未完成 → `reopen` 再 `update`；Todoist 侧 404 → `drop_todoist_link` 后重建。改这条链路之前先看
  `test_done_item_gets_closed_and_reopened` 与 `test_task_deleted_in_todoist_is_recreated`。
- 错误统一是 `TodoistError(message, kind, status)`，`kind` 取 `token`(401/403) / `network`(URLError、超时) /
  `limit`(429) / `api`(其它，含 404)。`bridge` 往上包成 `kind="todoist_<kind>"`，前端 `todoistMessage()`
  翻成人话；**别把原始异常字符串直接怼给用户**，也别把 404 当成致命错误。
- `_rows()` 同时吃裸数组和 `{"results": [...]}`：v2 返回裸数组，但 Todoist 已经在推 api/v1 的分页形状，
  换个路径就能用，别在两处各写一份解析。
- 一条失败不影响其余：`push_to_todoist` 按条收集 `failed[{ref, title, error, kind}]`，返回值里
  `summary` 是 `{total, pushed, created, updated, closed, failed}`。前端只弹一句汇总，别逐条弹。
- 界面上不摆项目头「同步」按钮，侧边栏也不直接摆「推到 Todoist」：推单入口收在工单列表工具栏
  「更多」下拉里（`toolbarMoreItems()`），且只在 `state.todoist.hasToken` 为真时出现；同一菜单按
  当前选中工单的状态类别给「开始」（role=todo → 第一个 in_progress 类别的状态）或「完成」
  （role=in_progress → 第一个 done 类别的状态），没有选中工单或没有可用动作时「更多」按钮隐藏。
- token 在库里是密文（`secrets.SECRET_KEYS` 里的项由 `Store.set_setting` 自动加密、
  `get_settings` 自动解密）。**不要**绕过这两处直接读写 `settings` 表，也不要把明文写进日志、
  导出文件或 `harness.state()`——那里只暴露 `todoistHasToken`。
- 密钥默认是数据库同目录的 `secret.key`（32 字节，首次保存时生成，可被 `PROJECT_HARNESS_KEY`
  顶掉，`PROJECT_HARNESS_KEY_FILE` 换位置）；没有 `cryptography` 时 Windows 走 DPAPI。
  三种状态用 `secrets.method()` 报给前端，设置页照它显示“token 是怎么存的”。
- 解密失败**不能抛到界面上**：`Store.get_settings` 把解不开的项当作没设过（原因在
  `secrets.last_error()`，前端显示“重填一次”）。一项设置坏掉不该让应用打不开。
- token 也**不随 `app_info` / `get_settings` / `save_setting` 回传给页面**（`bridge._public_settings`
  抹成空串）；密码框永远从空开始，留空＝不改。要清掉走「忘记 token」→ `save_setting(key, "")`。

**导出**

- `export.py` 是纯函数，文件名也在这里定：整个项目是 `<项目名>-工单文档.md`，单条是 `<REF>-<标题>.md`。
- `bridge.export_project` **只输出有工单的类型**：项目里如果只有缺陷，文档里就没有「需求清单」这一节。
  每种类型一节清单 + 一节详情，小标题和表头文案都取自类型定义；状态统计与表格里的状态名取项目状态配置
  （`export_project` 把 `list_project_statuses()` 传给 `project_markdown(..., statuses=...)`）。

**测试**

- pywebview 要求在主线程里启动事件循环，所以窗口相关的测试都用子进程跑 `tests/gui_runner.py`。
- 端到端场景在 `gui_scenarios.js`：动作一律走真实界面，只用 `window.harness.state()` 观察结果；
  每个场景失败后会自动复位界面，免得连带后面一起失败。界面刷新和弹出提示之间隔着一次后端调用，
  断言提示文字要用 `expectToast()`（等待它出现），不要在刷新后立刻断言。
- 不要动用户真实的数据和剪贴板：测试一律用临时数据库；端到端场景里的文件对话框换成 `FakeDialogs`，
  剪贴板写入被打桩。真实的系统对话框由 `gui_runner.py native` 单独验证，`dialog_driver.py` 用 Win32 消息驱动，
  不依赖按钮文字（系统语言不同文字会变）。
- `dialog_driver.py`、`native_dialog.py` 直接 `ctypes.windll`，只能在 Windows 上导入；其它平台要跳过。
- “关掉再打开数据还在”由 `gui_runner.py persist-write / persist-read` 验证：两个子进程共用一个数据库目录、
  各用各的 WebView2 配置目录，`PersistenceTestCase` 再直接读数据库文件核对。写那一步要等
  `harness.state().settings` 里真的出现这一项再关窗口——`saveSetting` 不阻塞，关早了这次写入就没发出去。
- `LaunchTestCase` 找窗口是**按标题找启动后新出现的那个窗口**，不按进程号：虚拟环境里的 `python.exe` 是
  转发用的启动器，真正跑解释器的是它拉起的子进程，窗口不在我们拿到的 pid 名下。
- 已知环境故障（2026-12-29 实测）：WebView2 Runtime 159.0.4402.78 + pywebview 6.2.1 下，
  `on_navigation_completed` 之后 `ExecuteScriptAsync` 的 ContinueWith 回调迟迟不回，
  `inject_pywebview()` 起的 `generate_js_object` 线程卡在 `semaphore.acquire()`，
  `loaded` 事件要等 `destroy()` 才触发，于是窗口里的 API 调用统一抛
  `WebViewException('Main window failed to start')`（E_ABORT 类症状），窗口页面也是白屏。
  最小 `html='<h1>hi</h1>'` 窗口同样复现，与本项目代码无关；禁用 GPU、关后台节流、
  换 `TaskScheduler.Default`、`env -u PYTHONPATH`（WorkBuddy 的 safe-delete 守卫会拦
  WebView2 临时目录清理）都不解决。窗口 E2E 因此不能用来验勾选交互，
  改用 `tests/test_frontend_auto_run.py`：`--serve` + Playwright Chromium，
  页面、点击、轮询、Bridge `/api`、SQLite 和真实 PTY 编码任务都是真的，只把承载窗口换成浏览器；
  `test_gui.py` 的 `LaunchTestCase` 仍可单独验证窗口启动与退出。
