'use strict';

/* 工单界面：需求、缺陷和自定义类型（比如“技术支持”）共用一套列表和详情，
 * 标签页、编号前缀与两段正文的标题取自数据库里的类型定义，状态文案取自项目级状态配置。
 *
 * 数据都经 call() 走后端（窗口模式是 pywebview 的桥，浏览器模式是 POST /api/<方法>），
 * 前端不持有自己的持久状态：界面偏好一律写回 settings 表。
 * 页面在很严的 CSP 下运行：不能有内联脚本 / 内联样式 / on* 属性，动态样式只能由脚本设置
 * element.style。
 */

// ── 常量 ──────────────────────────────────────────────────

// 工单状态由每个项目自己配置（state.statuses）；业务逻辑只看类别 role
const STATUS_ROLES = ['todo', 'in_progress', 'done', 'cancelled'];
// 顶部进度条是跨类型总览，用中立的通用文案，不跟着当前类型标签变
const DEFAULT_STATUS_LABELS = {
  todo: '待开始',
  in_progress: '进行中',
  done: '已完成',
  cancelled: '已取消',
};
const STATUS_ICON = {
  todo: 'i-todo',
  in_progress: 'i-progress',
  done: 'i-done',
  cancelled: 'i-cancelled',
};

const PRIORITIES = ['high', 'medium', 'low'];
const PRIORITY_LABELS = { high: '高', medium: '中', low: '低' };
const PRIORITY_ICON = { high: 'i-high', medium: 'i-medium', low: 'i-low' };

const PROJECT_STATUSES = ['active', 'paused', 'archived'];
const PROJECT_STATUS_LABELS = { active: '进行中', paused: '已暂停', archived: '已归档' };
const PROJECT_STATUS_ICON = { active: 'i-project', paused: 'i-paused', archived: 'i-archived' };

// 内置类型有专门的空状态和输入提示；自定义类型按通用说法生成（见 typeText）
// 测试：用例是长期资产（草稿 / 可执行 / 已废弃），执行结果属于某一次计划执行
const TEST_CASE_STATUSES = ['draft', 'ready', 'deprecated'];
const TEST_CASE_STATUS_LABELS = { draft: '草稿', ready: '可执行', deprecated: '已废弃' };
const TEST_PLAN_STATUSES = ['pending', 'running', 'done'];
const TEST_PLAN_STATUS_LABELS = { pending: '未开始', running: '进行中', done: '已完成' };
const TEST_RESULTS = ['untested', 'passed', 'failed', 'blocked', 'skipped'];
const TEST_RESULT_LABELS = {
  untested: '未执行',
  passed: '通过',
  failed: '失败',
  blocked: '阻塞',
  skipped: '跳过',
};
const TEST_RESULT_ICON = {
  untested: 'i-todo',
  passed: 'i-done',
  failed: 'i-warning',
  blocked: 'i-paused',
  skipped: 'i-progress',
};

// 代码测试（跑项目里已有的 pytest / PHPUnit）：status 到文案与配色
const CODE_STATUS_LABELS = {
  passed: '全部通过',
  failed: '有失败',
  error: '没跑起来',
  unavailable: '缺运行器',
  timeout: '超时',
};
const CODE_STATUS_TONE = {
  passed: 'passed',
  failed: 'failed',
  error: 'blocked',
  unavailable: 'blocked',
  timeout: 'blocked',
};

// 自动化任务：类型 / 触发方式 / 执行状态 / 定时方式的文案（与 models.py 的 LABELS 一致）
const AUTOMATION_TYPE_LABELS = { zentao_sync: '禅道工单自动同步' };
const AUTOMATION_TRIGGER_LABELS = { schedule: '定时', manual: '手动' };
const AUTOMATION_RUN_LABELS = {
  running: '运行中',
  success: '成功',
  partial: '部分失败',
  failed: '失败',
  stopped: '已停止',
  skipped: '已跳过',
};
const AUTOMATION_RUN_TONE = {
  running: 'blocked',
  success: 'passed',
  partial: 'blocked',
  failed: 'failed',
  stopped: 'skipped',
  skipped: 'untested',
};
const AUTOMATION_RUN_TERMINAL = ['success', 'partial', 'failed', 'stopped', 'skipped'];
const AUTOMATION_WINDOW_FIELD_LABELS = { est_started: '开始时间', deadline: '截止时间' };
// 提示音：同源静态文件（web/assets/audio/），播放失败一律静默
const AUTOMATION_AUDIO_URL = '/assets/audio/gongdan_xiao_ya.wav';
const AUTOMATION_POLL_MS = 2000;

const TYPE_TEXT = {
  requirement: {
    detailHint: '写清楚要做什么、给谁用、有哪些边界情况。',
    extraHint: '每行一条。实现完成后，编码 Agent 会逐条核对。',
    extraEmpty: '还没有写验收标准。建议每行写一条可以核对的结果。',
    blank: '写下第一条需求：要做什么、给谁用、怎样才算完成。',
  },
  bug: {
    detailHint: '复现步骤、环境、报错信息，能写多具体就写多具体。',
    extraHint: '每行一条。修好之后按这几条验证。',
    extraEmpty: '还没有写期望结果。建议写清楚怎样才算修好了。',
    blank: '记下第一个缺陷：怎么复现、出现了什么、本来应该怎样。',
  },
};

// 类型调色板的兜底值：正常情况下用后端 app_info 带回的 type_colors，这里只在拿不到时兜底
const TYPE_PALETTE_FALLBACK = [
  '#2563eb', '#dc2626', '#8b5cf6', '#db2777', '#c2410c',
  '#b45309', '#2f9e62', '#0e7490', '#0f766e', '#9a6b4f',
];

// 应用标识（常规设置里的 app_name / app_icon）：默认名称与图标上传限制
const APP_NAME_DEFAULT = 'project-harness';
const APP_ICON_TYPES = ['image/png', 'image/jpeg', 'image/webp', 'image/gif', 'image/svg+xml'];
const APP_ICON_EXTENSIONS = {
  png: 'image/png',
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
  webp: 'image/webp',
  gif: 'image/gif',
  svg: 'image/svg+xml',
};
const APP_ICON_MAX_BYTES = 512 * 1024;
const APP_ICON_DATA_URL = /^data:image\/(?:png|jpeg|webp|gif|svg\+xml);base64,/i;

const SVG_NS = 'http://www.w3.org/2000/svg';

// ── 状态 ──────────────────────────────────────────────────

const PROMPT_DRAFT_ID = '__new__'; // 提示词列表里尚未落库的新建草稿

const state = {
  mode: 'browser', // window / browser：窗口模式多出系统对话框
  hasDialogs: false,
  projectId: null,
  project: null,
  projects: [],
  projectsError: '', // 侧栏项目列表最近一次加载失败的原因；有旧数据时保留旧列表
  view: 'project', // project / overview：主视图（项目工作区 / 总览页）
  overviewProjects: [], // 总览页用的全项目状态摘要
  overviewActive: [], // 总览页上半部分：所有项目里进行中的工单（按截止期升序）
  overviewView: 'grid', // grid / list：总览的两种视图
  overviewStatus: 'all', // all / active / paused / archived：按项目状态筛选
  types: [], // 全部工单类型（内置的 + 自定义的）
  typeColors: [], // 类型预设调色板（后端 app_info 带回，用于新建类型时挑未用色 / 选色器）
  type: 'requirement', // 当前标签页
  counts: {}, // 项目里每种类型各有多少条工单
  items: [], // 当前标签页下的工单（已按筛选条件过滤）
  itemsError: '', // 工单列表最近一次加载失败的原因；有旧数据时明确标注可能过期
  testError: '', // 用例 / 计划 / 代码列表最近一次加载失败的原因
  filesError: '', // 资料列表最近一次加载失败的原因
  overviewError: '', // 总览最近一次加载失败的原因
  stats: {}, // 当前标签页下各状态的数量
  overallStats: {}, // 项目内所有工单的状态分布，顶部进度条专用
  statuses: [], // 当前项目的工单状态配置（顺序即展示顺序）
  flowNodes: [], // 流转线最近一次渲染的节点（key/label/role/first/terminal），随 renderStatusFlow 重建
  canvas: {
    canvases: [], // 当前项目的画布清单（含 missing / folder_removed 实时状态）
    id: '', // 当前画布 id
    doc: null, // 当前画布文档（后端返回的那一份，节点已补 summary / broken）
    status: '', // ok / missing / corrupt / ''
    seq: 0, // 挡竞态序号
    unsaved: false, // 写失败标记
    viewTimer: null, // 视图保存的防抖定时器
    selectedKind: '', // node / edge
    selectedId: '',
    editing: '', // 正在编辑的便利贴节点 id
    editingTab: '', // 正在双击改名的画布页签 id
    pendingPath: '', // 多文件夹时，文件夹选择框里当前选中的那一项
    editingEdge: '', // 正在双击改名的连线 id
    connect: null, // 连线拖拽状态 {from, x1, y1}
    preview: null, // 拖拽预览 {id, x, y}
    formMode: 'create', // canvas-dialog 是新建还是重命名
    picker: { kind: 'item', lists: {}, selected: new Set(), keyword: '', timer: null, seq: 0 },
    rootId: '',
  },
  configProjectId: '', // 项目配置页基本信息当前填的是哪个项目
  configStatusDrafts: {}, // 状态行里还没保存的名称 / 类别，重绘时按状态 key 回填
  selectedId: null,
  selectedByType: {}, // 记住每个标签页刚才选中的那条
  keyword: '',
  status: 'all',
  priority: 'all',
  showArchived: false,
  settings: {},
  page: 'items', // items / settings：设置页整页替换工作区
  settingsTab: 'general', // general / types / tests / environment / archive / integrations：设置页里的分类
  density: 'comfortable', // comfortable / compact：工单列表的行高
  detailWidth: 480, // 工单详情栏宽度（px）：360–720，拖拽后存进 settings.detail_width
  section: 'items', // items / tests / files / config：工作区分成工单、测试、资料、配置四块
  recycleItems: [], // 当前项目回收站里的工单（软删除）
  vibeItemId: null, // 「自动 vibe coding」对话框当前针对的工单
  vibeTools: [], // 检测到的 AI 开发工具（含是否安装）
  vibeToolsLoading: false, // 工具检测请求进行中
  vibeToolsSeq: 0, // 工具检测请求序号，丢弃过期响应
  vibeToolsExpanded: false, // false 为收起态：只展示已选工具；true 展开全部工具
  vibeTemplateSeq: 0, // 模板切换渲染序号，丢弃过期 preview_item_prompt 响应
  vibeTemplateId: '', // vibe 对话框当前选中的模板卡片 id
  vibeActiveTask: null, // 该工单已有活跃执行任务时的任务对象（按钮改为「查看执行中任务」）
  vibeTermsIndex: null, // 选词器词库索引（assets/vibe-terms.json，只缓存在内存里）
  vibeTermsLoading: null, // 词库加载中的 Promise，避免重复 fetch
  termSessionId: null, // 内嵌终端会话 id（旧 start_terminal 通道）
  termTerminal: null, // xterm.js 实例
  termPollTimer: null, // 轮询输出用的定时器
  terminalItemId: null, // 内嵌终端当前对应的工单 id（回填面板用）
  codingTaskId: null, // 执行弹窗当前绑定的 coding task id（null 表示旧会话模式）
  codingTaskCursor: 0, // 已读到的日志字节偏移
  codingTaskActive: false, // 当前弹窗里的任务是否仍活跃（决定是否显示取消按钮）
  codingTaskTruncated: false, // 日志是否超出上限被裁过头
  itemCodingTasks: [], // 当前工单的执行任务（活跃 + 历史）
  overviewCodingTasks: [], // 总览页全局活跃任务
  files: [], // 项目资料（本机路径引用 + 虚拟路径）
  folders: [], // 项目虚拟文件夹（落库，允许空文件夹）
  fileKeyword: '',
  fileKind: '', // 资料的类型筛选：'' 全部 / document / image / video / audio / file
  fileSelectedId: null, // 资料详情右栏当前选中的资料 id
  fileDetailNote: '', // 右栏备注输入框的内容（可能有未保存的修改）
  fileAddPaths: [], // 刚从系统对话框选中的文件或文件夹
  fileEditingId: null, // 正在编辑的资料 id（null = 手工登记新资料）
  itemCases: [], // 当前工单覆盖的用例
  itemFiles: [], // 当前工单关联的参考文档（资料本体在项目级资料管理里）
  itemRuns: [], // 当前工单的运行记录（只读时间线）
  promptItemId: null, // 「管理 AI 提示词」对话框当前用于预览的工单（侧栏入口为空＝项目级管理）
  promptDraft: false, // 正在新建一条尚未保存的提示词
  promptSelectedId: '', // 当前选中的提示词模板 id
  promptGlobal: false, // true＝正在管理「全局默认提示词」（没有项目时）
  promptProjectId: '', // 当前管理的项目 id（全局模式为空串）
  promptTemplates: [], // 当前项目的提示词池（内置 + 自定义）
  promptBuiltinVariables: [], // 内置变量清单（渲染变量按钮用）
  promptCustomVariables: [], // 项目级自定义变量（行式：{key,value,remark}）
  verification: null, // 当前工单的验收命令配置
  iterations: [], // 项目下的时间盒
  iterationFilter: '', // '' = 全部；'none' = 无归属；其余是迭代 id
  iterationEditingId: null, // 正在编辑的时间盒 id（null = 新建）
  itemView: 'list', // list / board / calendar：工单区的三种视图
  calendarCursor: { y: new Date().getFullYear(), m: new Date().getMonth() + 1 }, // 日历当前显示的年 / 月（m 为 1-12）
  itemLinks: { outgoing: [], incoming: [] }, // 当前工单的依赖关系
  itemActivities: [], // 当前工单的活动流（只读）
  caseLinkPool: [], // 「关联用例」对话框里的可选用例
  caseLinkPicked: new Set(), // 对话框里已勾选的用例 id
  testView: 'cases', // cases / plans：测试页里的两个页签
  cases: [], // 用例库（已按关键字过滤）
  caseCounts: {}, // 各状态的用例数量
  plans: [], // 测试计划
  plan: null, // 当前选中的计划（详情面板用）
  runs: [], // 这个计划的执行清单
  progress: null, // 计划进度
  testSelectedId: null,
  testSelectedPlanId: null,
  testKeyword: '',
  // 代码测试：扫出来的文件、选中项、每个目标上次的运行结果
  codeFiles: [], // 有单元测试的源文件
  codeUntested: [], // 没有单元测试的源文件（展开才显示）
  codeOrphans: [], // 有测试、但对不上源文件的测试文件
  codeTotals: {},
  codeError: '',
  codeHasPath: true,
  codeKeyword: '',
  codeSelected: null,
  codePath: '', // 代码测试在当前项目下的哪个文件夹里扫描/运行（多文件夹时选）
  codeScanned: null, // 这份扫描结果是哪个项目的（切项目要重扫）
  codeShowUntested: false,
  codeScanning: false,
  codeRunning: false,
  codeRuns: {}, // 目标路径（'' = 全项目）→ 执行结果
  runnerDetect: null, // 最近一次「自动识别」的结果（给端到端测试观察用）
  environment: null, // 最近一次「环境监测」结果：{ok, tools: [...]}（给端到端测试观察用）
  environmentLoading: false,
  // Todoist：只有「token 有没有」「推到哪个项目」「哪些工单推过」，都是本机账
  todoist: {
    hasToken: false, project: '', links: {}, projects: [], note: '', tone: '',
    encryption: '', encryptionError: '',
  },
  // 禅道：连接配置 + 同步向导的临时状态（向导里选的项目、分类、条目都在这里）
  zentao: {
    hasUrl: false, url: '', envUrl: '', effectiveUrl: '', urlSource: '', account: '',
    hasPassword: false, connected: false, encryption: '', encryptionError: '',
    projects: [], stories: [], tests: [], kind: 'story', projectId: '', projectName: '',
    selected: null, note: '', tone: '',
  },
  // 自动化：任务列表 / 当前任务的历史 / 运行中进度；轮询定时器与播报集合是页面内存态
  // 编码任务分区：只追踪与展示本项目的执行任务，列表与轮询都按项目隔离
  coding: {
    tasks: [],
    selectedId: '',
    visibleIds: [],
    filter: 'all', // all / active / succeeded / failed / cancelled
    tool: '', // '' 表示全部工具
    limit: 200,
    error: '',
    loadedProjectId: '',
    progress: null, // 选中任务的 agent_progress
    logCursor: 0,
    logText: '',
    logTruncated: false,
    renderedSignature: '',
    renderedTodoSignature: '',
  },
  automation: {
    tasks: [],
    runs: [], // 历史对话框当前任务的执行记录
    runsTaskId: '', // 历史对话框打开的是哪个任务
    lastRuns: {}, // task_id -> 最近一次执行记录（列表「最近执行」列）
    running: {}, // task_id -> {run_id, processed, total, started_at}
    loadedProjectId: '', // 当前这份任务列表是哪个项目的
    editingId: null, // 正在编辑的任务 id（null = 新建）
    ztProjects: [], // 对话框里的禅道项目下拉
    zentaoConnected: false, // 打开对话框时禅道连接是否已验证
    pollTimer: null, // 运行中轮询定时器
    polling: false,
    knownRunIds: new Set(), // 已见过的执行 id（首次拉取整批登记为基线，不回放）
    playedRunIds: new Set(), // 已播过提示音的执行 id
    baselineDone: false, // 首次执行历史拉取是否已登记基线
  },
  automationError: '', // 自动化任务列表最近一次加载失败的原因
  // 详情侧栏的纯内存 UI 态：不落盘、不进 settings
  ui: { activityExpanded: false, runsExpanded: false },
  freshId: null, // 刚保存的那条，列表里闪一下
  busy: false,
  lastToast: '',
};

// ── 小工具 ────────────────────────────────────────────────

function $(id) {
  return document.getElementById(id);
}

const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ESCAPES[char]);
}

/** 标记“这串已经处理过转义，可以直接插进模板”。只能交给 html`` 插值，不能拿去做字符串拼接。 */
class RawText {
  constructor(text) {
    this.text = text;
  }

  toString() {
    return this.text;
  }
}

function raw(text) {
  return new RawText(String(text));
}

function renderValue(value) {
  if (value instanceof RawText) return value.text;
  if (value instanceof Element) return value.outerHTML; // icon() 造好的 <svg> 直接插进去
  if (Array.isArray(value)) return value.map(renderValue).join('');
  return escapeHtml(value);
}

/** 转义插值的模板标签：html`<b>${来自数据库的文本}</b>`。 */
function html(strings, ...values) {
  let out = strings[0];
  values.forEach((value, index) => {
    out += renderValue(value) + strings[index + 1];
  });
  return new RawText(out);
}

function icon(name, className = 'icon') {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('class', className);
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(SVG_NS, 'use');
  use.setAttribute('href', `#${name}`);
  svg.append(use);
  return svg;
}

const el = {
  app: $('app'),
  loading: $('loading'),
  fatal: $('fatal'),
  fatalText: $('fatal-text'),
  fatalRetry: $('fatal-retry'),
  themeToggle: $('theme-toggle'),
  themeIcon: $('theme-icon'),
  brandMark: $('brand-mark'),
  brandImage: $('brand-image'),
  brandName: $('brand-name'),
  appFavicon: $('app-favicon'),
  newProject: $('new-project'),
  openOverview: $('open-overview'),
  overviewPage: $('overview-page'),
  overviewViews: $('overview-views'),
  overviewStatus: $('overview-status'),
  overviewCount: $('overview-count'),
  overviewBody: $('overview-body'),
  overviewActiveList: $('overview-active'),
  overviewCodingTasks: $('overview-coding-tasks'),
  overviewCodingCount: $('overview-coding-count'),
  overviewActiveCount: $('overview-active-count'),
  overviewError: $('overview-error'),
  overviewErrorText: $('overview-error-text'),
  overviewRetry: $('overview-retry'),
  projectCount: $('project-count'),
  projectList: $('project-list'),
  projectsError: $('projects-error'),
  projectsErrorText: $('projects-error-text'),
  projectsRetry: $('projects-retry'),
  openSettings: $('open-settings'),
  settingsPage: $('settings-page'),
  settingsBack: $('settings-back'),
  settingsTitle: $('settings-title'),
  settingsTabs: $('settings-tabs'),
  themeChoice: $('theme-choice'),
  densityChoice: $('density-choice'),
  settingsShowArchived: $('settings-show-archived'),
  archiveList: $('archive-list'),
  archiveEmpty: $('archive-empty'),
  settingsPythonPath: $('settings-python-path'),
  settingsPhpunitPath: $('settings-phpunit-path'),
  settingsDetectRunners: $('settings-detect-runners'),
  settingsRunnerState: $('settings-runner-state'),
  settingsEnvironmentList: $('settings-environment-list'),
  settingsEnvironmentRefresh: $('settings-environment-refresh'),
  settingsEnvironmentState: $('settings-environment-state'),
  settingsAppName: $('settings-app-name'),
  settingsCodingMaxRunning: $('settings-coding-max-running'),
  vibeHint: $('vibe-hint'),
  settingsTerminalFont: $('settings-terminal-font'),
  settingsTerminalSize: $('settings-terminal-size'),
  settingsTerminalColors: $('settings-terminal-colors'),
  settingsTerminalPreview: $('settings-terminal-preview'),
  settingsTerminalPreviewText: $('settings-terminal-preview-text'),
  settingsTerminalPreviewPalette: $('settings-terminal-preview-palette'),
  settingsTerminalReset: $('settings-terminal-reset'),
  settingsTerminalState: $('settings-terminal-state'),
  settingsIconUpload: $('settings-icon-upload'),
  settingsIconReset: $('settings-icon-reset'),
  settingsIconFile: $('settings-icon-file'),
  settingsIconMark: $('settings-icon-mark'),
  settingsIconImage: $('settings-icon-image'),
  settingsIconState: $('settings-icon-state'),
  settingsTodoistToken: $('settings-todoist-token'),
  settingsTodoistTest: $('settings-todoist-test'),
  settingsTodoistClear: $('settings-todoist-clear'),
  settingsTodoistCrypto: $('settings-todoist-crypto'),
  settingsTodoistState: $('settings-todoist-state'),
  settingsTodoistProject: $('settings-todoist-project'),
  settingsZentaoUrl: $('settings-zentao-url'),
  settingsZentaoAccount: $('settings-zentao-account'),
  settingsZentaoPassword: $('settings-zentao-password'),
  settingsZentaoSave: $('settings-zentao-save'),
  settingsZentaoClear: $('settings-zentao-clear'),
  settingsZentaoState: $('settings-zentao-state'),
  settingsZentaoCrypto: $('settings-zentao-crypto'),
  itemZentaoSync: $('item-zentao-sync'),
  zentaoSyncDialog: $('zentao-sync-dialog'),
  zentaoSyncSummary: $('zentao-sync-summary'),
  zentaoProjectSelect: $('zentao-project-select'),
  zentaoKindTabs: $('zentao-kind-tabs'),
  zentaoObjectList: $('zentao-object-list'),
  zentaoObjectEmpty: $('zentao-object-empty'),
  zentaoLocalType: $('zentao-local-type'),
  zentaoLocalPriority: $('zentao-local-priority'),
  zentaoSyncCreate: $('zentao-sync-create'),
  zentaoSyncContext: $('zentao-sync-context'),
  blankProjects: $('blank-projects'),
  blankNewProject: $('blank-new-project'),
  workspace: $('workspace'),
  projectTitle: $('project-title'),
  projectStatus: $('project-status'),
  projectOverview: $('project-overview'),
  openFolder: $('open-folder'),
  editProject: $('edit-project'),
  archiveProject: $('archive-project'),
  archiveLabel: $('archive-label'),
  deleteProject: $('delete-project'),
  distributionTrack: $('distribution-track'),
  distributionLegend: $('distribution-legend'),
  typeTabs: $('type-tabs'),
  search: $('search'),
  priorityFilter: $('priority-filter'),

  exportButton: $('export-button'),
  newItem: $('new-item'),
  newItemLabel: $('new-item-label'),
  itemPane: $('item-pane'),
  itemTable: document.querySelector('.item-table'),
  itemColumnTitle: $('item-column-title'),
  itemRows: $('item-rows'),
  itemsError: $('items-error'),
  itemsErrorText: $('items-error-text'),
  itemsRetry: $('items-retry'),
  blankItems: $('blank-items'),
  blankTitle: $('blank-title'),
  blankText: $('blank-text'),
  blankAction: $('blank-action'),
  detailPane: $('detail-pane'),
  detailResizer: $('detail-resizer'),
  detailPlaceholder: $('detail-placeholder'),
  detailBody: $('detail-body'),
  detailRef: $('detail-ref'),
  statusDropdown: $('status-dropdown'),
  statusButton: $('status-button'),
  detailStatusIcon: $('detail-status-icon'),
  detailStatusLabel: $('detail-status-label'),
  detailTitle: $('detail-title'),
  detailMeta: $('detail-meta'),
  detailDescTitle: $('detail-desc-title'),
  detailDesc: $('detail-desc'),
  detailOutcomeTitle: $('detail-outcome-title'),
  detailOutcome: $('detail-outcome'),
  copyPrompt: $('copy-prompt'),
  copyIcon: $('copy-icon'),
  copyLabel: $('copy-label'),
  promptDialog: $('prompt-dialog'),
  promptForm: $('prompt-form'),
  promptContext: $('prompt-context'),
  promptTemplateName: $('prompt-template-name'),
  promptTemplate: $('prompt-template'),
  promptVars: $('prompt-vars'),
  promptPreview: $('prompt-preview'),
  promptError: $('prompt-error'),
  promptList: $('prompt-list'),
  promptPathField: $('prompt-path-field'),
  promptPathSelect: $('prompt-path-select'),
  promptCreateTemplate: $('prompt-create-template'),
  promptDeleteTemplate: $('prompt-delete-template'),
  promptNewTools: $('prompt-new-tools'),
  promptVarsManage: $('prompt-vars-manage'),
  promptPreviewLabel: $('prompt-preview-label'),
  sidebarPrompts: $('sidebar-prompts'),
  promptSource: $('prompt-source'),
  promptSave: $('prompt-save'),
  promptVarSuggest: $('prompt-var-suggest'),
  promptVarsCount: $('prompt-vars-count'),
  promptManageVariables: $('prompt-manage-variables'),
  promptVarsDialog: $('prompt-vars-dialog'),
  promptVarsForm: $('prompt-vars-form'),
  promptVarsRows: $('prompt-vars-rows'),
  promptVarsAdd: $('prompt-vars-add'),
  promptVarsSave: $('prompt-vars-save'),
  promptVarsError: $('prompt-vars-error'),
  editItem: $('edit-item'),
  deleteItem: $('delete-item'),
  menu: $('menu'),
  projectDialog: $('project-dialog'),
  projectForm: $('project-form'),
  projectDialogTitle: $('project-dialog-title'),
  projectSummary: $('project-summary'),
  projectName: $('project-name'),
  projectNameError: $('project-name-error'),
  projectStatusGroup: $('project-status-group'),
  projectPathEditor: $('project-path-editor'),
  projectPathAdd: $('project-path-add'),
  projectDesc: $('project-desc'),
  projectSubmit: $('project-submit'),
  projectPathPicker: $('project-path-picker'),
  projectPathPickerList: $('project-path-picker-list'),
  projectPathPickerOk: $('project-path-picker-ok'),
  projectPathPickerCancel: $('project-path-picker-cancel'),
  itemDialog: $('item-dialog'),
  itemForm: $('item-form'),
  itemDialogTitle: $('item-dialog-title'),
  itemSummary: $('item-summary'),
  itemTitle: $('item-title'),
  itemTitleError: $('item-title-error'),
  itemStatusGroup: $('item-status-group'),
  itemPriorityGroup: $('item-priority-group'),
  itemStartAt: $('item-start-at'),
  itemEndAt: $('item-end-at'),
  itemEndAtError: $('item-end-at-error'),
  itemPromptTemplate: $('item-prompt-template'),
  itemDesc: $('item-desc'),
  itemDescLabel: $('item-desc-label'),
  itemDescHint: $('item-desc-hint'),
  itemOutcome: $('item-outcome'),
  itemOutcomeLabel: $('item-outcome-label'),
  itemOutcomeHint: $('item-outcome-hint'),
  itemFiles: $('item-files'),
  itemFilesPick: $('item-files-pick'),
  itemContext: $('item-context'),
  itemSubmit: $('item-submit'),
  typeList: $('type-list'),
  newType: $('new-type'),
  typeDialog: $('type-dialog'),
  typeForm: $('type-form'),
  typeDialogTitle: $('type-dialog-title'),
  typeSummary: $('type-summary'),
  typeName: $('type-name'),
  typeNameError: $('type-name-error'),
  typePrefix: $('type-prefix'),
  typePrefixError: $('type-prefix-error'),
  typeDetail: $('type-detail'),
  typeExtra: $('type-extra'),
  typeColorPalette: $('type-color-palette'),
  typeSubmit: $('type-submit'),
  confirmDialog: $('confirm-dialog'),
  confirmTitle: $('confirm-title'),
  confirmMessage: $('confirm-message'),
  confirmCancel: $('confirm-cancel'),
  confirmOk: $('confirm-ok'),
  sectionTabs: $('section-tabs'),
  canvasPage: $('canvas-page'),
  canvasTabs: $('canvas-tabs'),
  canvasToolbar: $('canvas-toolbar'),
  canvasAddElement: $('canvas-add-element'),
  canvasAddSticky: $('canvas-add-sticky'),
  canvasAutodraw: $('canvas-autodraw'),
  canvasMenu: $('canvas-menu'),
  canvasDeleteNode: $('canvas-delete-node'),
  canvasZoomOut: $('canvas-zoom-out'),
  canvasZoomIn: $('canvas-zoom-in'),
  canvasZoom: $('canvas-zoom'),
  canvasFit: $('canvas-fit'),
  canvasDelete: $('canvas-delete'),
  canvasExport: $('canvas-export'),
  canvasViewport: $('canvas-viewport'),
  canvasWorld: $('canvas-world'),
  canvasEdges: $('canvas-edges'),
  canvasNodes: $('canvas-nodes'),
  canvasEmpty: $('canvas-empty'),
  canvasEmptyTitle: $('canvas-empty-title'),
  canvasEmptyHint: $('canvas-empty-hint'),
  canvasPlaceholder: $('canvas-placeholder'),
  canvasPlaceholderTitle: $('canvas-placeholder-title'),
  canvasPlaceholderHint: $('canvas-placeholder-hint'),
  canvasRetry: $('canvas-retry'),
  canvasRelocatePath: $('canvas-relocate-path'),
  canvasRelocate: $('canvas-relocate'),
  canvasRemove: $('canvas-remove'),
  canvasPicker: $('canvas-picker'),
  canvasPickerTabs: $('canvas-picker-tabs'),
  canvasPickerSearch: $('canvas-picker-search'),
  canvasPickerList: $('canvas-picker-list'),
  canvasPickerEmpty: $('canvas-picker-empty'),
  canvasPickerCount: $('canvas-picker-count'),
  canvasPickerAdd: $('canvas-picker-add'),
  canvasRootDialog: $('canvas-root-dialog'),
  canvasRootSearch: $('canvas-root-search'),
  canvasRootList: $('canvas-root-list'),
  canvasRootEmpty: $('canvas-root-empty'),
  canvasRootContext: $('canvas-root-context'),
  canvasRootExport: $('canvas-root-export'),
  canvasVideoDialog: $('canvas-video-dialog'),
  canvasVideoTitle: $('canvas-video-title'),
  canvasVideoPlayer: $('canvas-video-player'),
  canvasFolderDialog: $('canvas-folder-dialog'),
  canvasFolderList: $('canvas-folder-list'),
  canvasFolderConfirm: $('canvas-folder-confirm'),
  canvasFolderContext: $('canvas-folder-context'),
  itemsCount: $('items-count'),
  testCount: $('test-count'),
  itemsToolbar: $('items-toolbar'),
  itemsContent: $('items-content'),
  testPage: $('test-page'),
  testTabs: $('test-tabs'),
  testCaseCount: $('test-case-count'),
  testPlanCount: $('test-plan-count'),
  testSearch: $('test-search'),
  testExport: $('test-export'),
  testNew: $('test-new'),
  testNewLabel: $('test-new-label'),
  testPane: $('test-pane'),
  testsError: $('tests-error'),
  testsErrorText: $('tests-error-text'),
  testsRetry: $('tests-retry'),
  testColumnTitle: $('test-column-title'),
  caseTable: $('case-table'),
  caseRows: $('case-rows'),
  planTable: $('plan-table'),
  planRows: $('plan-rows'),
  testBlank: $('test-blank'),
  testBlankTitle: $('test-blank-title'),
  testBlankText: $('test-blank-text'),
  testBlankAction: $('test-blank-action'),
  testCodeCount: $('test-code-count'),
  codeTable: $('code-table'),
  codeRows: $('code-rows'),
  codePathSelect: $('code-path-select'),
  codeRescan: $('code-rescan'),
  codeRunAll: $('code-run-all'),
  codeBody: $('code-body'),
  codeLang: $('code-lang'),
  codeStatus: $('code-status'),
  codeHint: $('code-hint'),
  codeTitle: $('code-title'),
  codeMeta: $('code-meta'),
  codeTests: $('code-tests'),
  codeResultBlock: $('code-result-block'),
  codeResultLine: $('code-result-line'),
  codeCases: $('code-cases'),
  codeOutputBox: $('code-output-box'),
  codeOutput: $('code-output'),
  codeRun: $('code-run'),
  testPlaceholder: $('test-placeholder'),
  caseBody: $('case-body'),
  caseRef: $('case-ref'),
  caseStatus: $('case-status'),
  caseTitle: $('case-title'),
  caseMeta: $('case-meta'),
  casePrecondition: $('case-precondition'),
  caseSteps: $('case-steps'),
  caseEdit: $('case-edit'),
  casePlan: $('case-plan'),
  caseDelete: $('case-delete'),
  planBody: $('plan-body'),
  planStatus: $('plan-status'),
  planHint: $('plan-hint'),
  planTitle: $('plan-title'),
  planMeta: $('plan-meta'),
  planDesc: $('plan-desc'),
  planProgress: $('plan-progress'),
  planRuns: $('plan-runs'),
  planExport: $('plan-export'),
  planEdit: $('plan-edit'),
  planDelete: $('plan-delete'),
  caseDialog: $('case-dialog'),
  caseForm: $('case-form'),
  caseDialogTitle: $('case-dialog-title'),
  caseSummary: $('case-summary'),
  caseTitleInput: $('case-title-input'),
  caseTitleError: $('case-title-error'),
  casePriorityGroup: $('case-priority-group'),
  caseStatusGroup: $('case-status-group'),
  casePreconditionInput: $('case-precondition-input'),
  stepEditor: $('step-editor'),
  stepAdd: $('step-add'),
  caseContext: $('case-context'),
  caseSubmit: $('case-submit'),
  planDialog: $('plan-dialog'),
  planForm: $('plan-form'),
  planDialogTitle: $('plan-dialog-title'),
  planSummary: $('plan-summary'),
  planNameInput: $('plan-name-input'),
  planNameError: $('plan-name-error'),
  planStatusGroup: $('plan-status-group'),
  planStart: $('plan-start'),
  planEnd: $('plan-end'),
  planEndError: $('plan-end-error'),
  planDescInput: $('plan-desc-input'),
  planCases: $('plan-cases'),
  planCaseCount: $('plan-case-count'),
  planContext: $('plan-context'),
  planSubmit: $('plan-submit'),
  filesCount: $('files-count'),
  filesPage: $('files-page'),
  automationCount: $('automation-count'),
  automationPage: $('automation-page'),
  codingCount: $('coding-count'),
  codingPage: $('coding-page'),
  codingFilter: $('coding-filter'),
  codingToolFilter: $('coding-tool-filter'),
  codingToolbarHint: $('coding-toolbar-hint'),
  codingRefresh: $('coding-refresh'),
  codingError: $('coding-error'),
  codingErrorText: $('coding-error-text'),
  codingRows: $('coding-rows'),
  codingBlank: $('coding-blank'),
  codingBlankTitle: $('coding-blank-title'),
  codingBlankText: $('coding-blank-text'),
  codingDetailEmpty: $('coding-detail-empty'),
  codingDetailBody: $('coding-detail-body'),
  codingDetailTitle: $('coding-detail-title'),
  codingDetailStatus: $('coding-detail-status'),
  codingOpenTerminal: $('coding-open-terminal'),
  codingOpenItem: $('coding-open-item'),
  codingCancel: $('coding-cancel'),
  codingDelete: $('coding-delete'),
  codingDetailMeta: $('coding-detail-meta'),
  codingDetailPath: $('coding-detail-path'),
  codingDetailError: $('coding-detail-error'),
  codingAgent: $('coding-agent'),
  codingAgentTitle: $('coding-agent-title'),
  codingAgentPhase: $('coding-agent-phase'),
  codingAgentAsk: $('coding-agent-ask'),
  codingAgentTodos: $('coding-agent-todos'),
  codingAgentTool: $('coding-agent-tool'),
  codingAgentUsage: $('coding-agent-usage'),
  codingAgentReply: $('coding-agent-reply'),
  codingLogHint: $('coding-log-hint'),
  codingSessionId: $('coding-session-id'),
  codingLogPre: $('coding-log-pre'),
  automationRows: $('automation-rows'),
  automationError: $('automation-error'),
  automationErrorText: $('automation-error-text'),
  automationRetry: $('automation-retry'),
  automationBlank: $('automation-blank'),
  automationBlankAction: $('automation-blank-action'),
  automationAdd: $('automation-add'),
  automationRunningHint: $('automation-running-hint'),
  automationDialog: $('automation-dialog'),
  automationForm: $('automation-form'),
  automationDialogTitle: $('automation-dialog-title'),
  automationSummary: $('automation-summary'),
  automationName: $('automation-name'),
  automationNameError: $('automation-name-error'),
  automationType: $('automation-type'),
  automationTypeError: $('automation-type-error'),
  automationScheduleTime: $('automation-schedule-time'),
  automationIntervalHours: $('automation-interval-hours'),
  automationScheduleError: $('automation-schedule-error'),
  automationZtProject: $('automation-zt-project'),
  automationZtProjectError: $('automation-zt-project-error'),
  automationFilterKind: $('automation-filter-kind'),
  automationFilterPriority: $('automation-filter-priority'),
  automationFilterAssignee: $('automation-filter-assignee'),
  automationFilterStatus: $('automation-filter-status'),
  automationFilterModule: $('automation-filter-module'),
  automationWindowField: $('automation-window-field'),
  automationWindowDays: $('automation-window-days'),
  automationWindowError: $('automation-window-error'),
  automationTargetType: $('automation-target-type'),
  automationVoiceNotify: $('automation-voice-notify'),
  automationSubmit: $('automation-submit'),
  automationRunsDialog: $('automation-runs-dialog'),
  automationRunsTitle: $('automation-runs-title'),
  automationRunsRows: $('automation-runs-rows'),
  automationRunsBlank: $('automation-runs-blank'),
  filesSearch: $('files-search'),
  filesKind: $('files-kind-filter'),
  filesTable: $('files-table'),
  filesRows: $('files-rows'),
  filesError: $('files-error'),
  filesErrorText: $('files-error-text'),
  filesRetry: $('files-retry'),
  filesBlank: $('files-blank'),
  filesBlankAction: $('files-blank-action'),
  filesAdd: $('files-add'),
  filesAddFolder: $('files-add-folder'),
  filesNewFolder: $('files-new-folder'),
  filesAddManual: $('files-add-manual'),
  filesDetail: $('files-detail'),
  filesDetailPlaceholder: $('files-detail-placeholder'),
  filesDetailBody: $('files-detail-body'),
  fileDetailKind: $('file-detail-kind'),
  fileDetailStatus: $('file-detail-status'),
  fileDetailSize: $('file-detail-size'),
  fileDetailTitle: $('file-detail-title'),
  fileDetailPath: $('file-detail-path'),
  fileDetailNote: $('file-detail-note'),
  fileDetailNoteError: $('file-detail-note-error'),
  fileDetailSave: $('file-detail-save'),
  fileDetailOpen: $('file-detail-open'),
  fileDetailEdit: $('file-detail-edit'),
  fileDetailDelete: $('file-detail-delete'),
  fileAddDialog: $('file-add-dialog'),
  folderDialog: $('folder-dialog'),
  folderForm: $('folder-form'),
  folderPath: $('folder-path'),
  folderPathError: $('folder-path-error'),
  fileAddForm: $('file-add-form'),
  fileAddSummary: $('file-add-summary'),
  fileAddPrefix: $('file-add-prefix'),
  fileAddPrefixError: $('file-add-prefix-error'),
  fileAddContext: $('file-add-context'),
  fileAddSubmit: $('file-add-submit'),
  fileDialog: $('file-dialog'),
  fileDialogTitle: $('file-dialog-title'),
  fileForm: $('file-form'),
  fileSummary: $('file-summary'),
  filePath: $('file-path'),
  filePathError: $('file-path-error'),
  fileBrowse: $('file-browse'),
  fileVpath: $('file-vpath'),
  fileVpathError: $('file-vpath-error'),
  detailCases: $('detail-cases'),
  detailFiles: $('detail-files'),
  itemFilesAdd: $('item-files-add'),
  detailRuns: $('detail-runs'),
  detailCodingTasks: $('detail-coding-tasks'),
  detailCodingRefresh: $('detail-coding-refresh'),
  detailRunsToggle: null, // 超过 3 条运行记录时动态插入的兄弟按钮
  detailPlanning: $('detail-planning'),
  detailLinks: $('detail-links'),
  detailActivities: $('detail-activities'),
  detailActivityToggle: $('detail-activity-toggle'),
  detailActivityCount: $('detail-activity-toggle').querySelector('.spec__count'),
  detailActivityCountSr: $('detail-activity-count-sr'),
  editPlanning: $('edit-planning'),
  addLink: $('add-link'),
  iterationFilter: $('iteration-filter'),
  manageIterations: $('manage-iterations'),
  viewSwitch: $('view-switch'),
  itemBoard: $('item-board'),
  itemCalendar: $('item-calendar'),
  calendarTitle: $('calendar-title'),
  calendarWeekhead: $('calendar-weekhead'),
  calendarGrid: $('calendar-grid'),
  calendarAgenda: $('calendar-agenda'),
  calendarUnplanned: $('calendar-unplanned'),
  calendarPrev: $('calendar-prev'),
  calendarNext: $('calendar-next'),
  calendarToday: $('calendar-today'),
  iterationDialog: $('iteration-dialog'),
  iterationForm: $('iteration-form'),
  iterationRows: $('iteration-rows'),
  iterationName: $('iteration-name'),
  iterationKind: $('iteration-kind'),
  iterationStart: $('iteration-start'),
  iterationEnd: $('iteration-end'),
  iterationDescription: $('iteration-description'),
  iterationCancelEdit: $('iteration-cancel-edit'),
  iterationSubmit: $('iteration-submit'),
  vibeDialog: $('vibe-dialog'),
  vibeForm: $('vibe-form'),
  vibeTools: $('vibe-tools'),
  vibeToolsToggle: $('vibe-tools-toggle'),
  vibeRefreshTools: $('vibe-refresh-tools'),
  vibeTemplate: $('vibe-template'),

  vibePrompt: $('vibe-prompt'),
  vibeActive: $('vibe-active'),
  vibeError: $('vibe-error'),
  vibeContext: $('vibe-context'),
  vibeStart: $('vibe-start'),
  vibeTerms: $('vibe-terms'),
  vibeTermsCount: $('vibe-terms-count'),
  vibeTermsSearch: $('vibe-terms-search'),
  vibeTermsCategory: $('vibe-terms-category'),
  vibeTermsList: $('vibe-terms-list'),
  terminalDialog: $('terminal-dialog'),
  terminalDialogTitle: $('terminal-dialog-title'),
  terminalHost: $('terminal-host'),
  terminalContext: $('terminal-context'),
  terminalStatus: $('terminal-status'),
  terminalMinimize: $('terminal-minimize'),
  terminalCancel: $('terminal-cancel'),
  terminalClose: $('terminal-close'),
  terminalItemStatus: $('terminal-item-status'),
  terminalStatusSelect: $('terminal-status-select'),
  terminalSide: $('terminal-side'),
  terminalBugTitle: $('terminal-bug-title'),
  terminalBugDesc: $('terminal-bug-desc'),
  terminalBugSubmit: $('terminal-bug-submit'),
  terminalBugResult: $('terminal-bug-result'),
  planningDialog: $('planning-dialog'),
  planningForm: $('planning-form'),
  planningIteration: $('planning-iteration'),
  planningParent: $('planning-parent'),
  planningSubmit: $('planning-submit'),
  linkDialog: $('link-dialog'),
  linkForm: $('link-form'),
  linkRelation: $('link-relation'),
  linkTarget: $('link-target'),
  linkHint: $('link-hint'),
  linkSubmit: $('link-submit'),
  linkCase: $('link-case'),
  caseLinkDialog: $('case-link-dialog'),
  caseLinkForm: $('case-link-form'),
  caseLinkRows: $('case-link-rows'),
  caseLinkSubmit: $('case-link-submit'),
  verifyCommand: $('verify-command'),
  verifyAuto: $('verify-auto'),
  saveVerify: $('save-verify'),
  runVerify: $('run-verify'),
  verifyStatus: $('verify-status'),
  verifyOutput: $('verify-output'),
  handoffMd: $('handoff-md'),
  handoffJson: $('handoff-json'),
  fileNote: $('file-note'),
  fileContext: $('file-context'),
  fileSubmit: $('file-submit'),
  configPage: $('config-page'),
  configBasicForm: $('config-basic-form'),
  configName: $('config-name'),
  configNameError: $('config-name-error'),
  configDesc: $('config-desc'),
  configPathEditor: $('config-path-editor'),
  configPathAdd: $('config-path-add'),
  configProjectStatus: $('config-project-status'),
  configSave: $('config-save'),
  configStatuses: $('config-statuses'),
  statusFlow: $('status-flow'),
  configStatusForm: $('config-status-form'),
  configStatusLabel: $('config-status-label'),
  configStatusRole: $('config-status-role'),
  configStatusError: $('config-status-error'),
  recycleList: $('recycle-list'),
  recycleEmpty: $('recycle-empty'),
  toasts: $('toasts'),
};

// 内置的 data: 图标：清除自定义图标时用它还原标签页图标
const DEFAULT_FAVICON = el.appFavicon ? el.appFavicon.getAttribute('href') : '';

// ── 类型相关的读取辅助 ────────────────────────────────────

function typeDef(key) {
  return state.types.find((entry) => entry.key === key) || null;
}

function typeName(key) {
  const type = typeDef(key);
  return type ? type.name : key;
}

/** 类型颜色（#rrggbb）；类型不存在或没配色时返回空串。 */
function typeColor(key) {
  const type = typeDef(key);
  return (type && type.color) || '';
}

/** 造一个带颜色的类型小圆点；颜色只能通过 style.background 设置（CSP 不允许内联 style 属性）。 */
function typeDot(key) {
  const dot = document.createElement('span');
  dot.className = 'type-dot';
  const color = typeColor(key);
  if (color) dot.style.background = color;
  else dot.classList.add('type-dot--empty');
  dot.setAttribute('aria-hidden', 'true');
  return dot;
}

/** 新建类型时默认选色：调色板里第一个还没被现有类型用过的颜色。 */
function nextFreeTypeColor() {
  const palette = state.typeColors.length ? state.typeColors : TYPE_PALETTE_FALLBACK;
  const used = new Set(state.types.map((type) => type.color).filter(Boolean));
  return palette.find((color) => !used.has(color)) || palette[0] || '';
}

function statusDef(key) {
  return (state.statuses || []).find((entry) => entry.key === key) || null;
}

function statusLabel(key) {
  const def = statusDef(key);
  return def ? def.label : (DEFAULT_STATUS_LABELS[key] || key);
}

function statusRole(key) {
  const def = statusDef(key);
  return def ? def.role : (STATUS_ICON[key] ? key : 'todo');
}

function statusIcon(key) {
  return STATUS_ICON[statusRole(key)] || 'i-todo';
}

/** 某个类别下第一个状态的 key（「开始」「完成」与新建默认状态用）。 */
function statusTarget(role) {
  const def = (state.statuses || []).find((entry) => entry.role === role);
  return def ? def.key : '';
}

function defaultStatusKey() {
  return statusTarget('todo') || ((state.statuses[0] && state.statuses[0].key) || 'todo');
}

/** 一个类型的界面文案：两段正文的标题取自类型定义，提示语优先用内置类型的专用说法。 */
function typeText(key) {
  const type = typeDef(key);
  const name = type ? type.name : key;
  const preset = TYPE_TEXT[key] || {};
  const detail = (type && type.detail) || `${name}描述`;
  const extra = (type && type.extra) || `${name}结果`;
  return {
    detail,
    extra,
    detailHint: preset.detailHint || `写清楚这条${name}要做什么、涉及哪些边界情况。`,
    extraHint: preset.extraHint || '每行一条。完成之后逐条对照。',
    extraEmpty: preset.extraEmpty || `还没有写${extra}。建议每行写一条可以核对的结果。`,
    blank: preset.blank || `写下第一条${name}：要做什么、怎样才算完成。`,
  };
}

/** 把后端给的类型列表装进 state；当前标签页被删掉时退到第一个类型。 */
function applyTypes(list) {
  if (!Array.isArray(list) || !list.length) return;
  state.types = list;
  if (!state.types.some((type) => type.key === state.type)) {
    state.type = state.types[0].key;
    state.selectedId = null;
    state.items = [];
    state.counts = {};
  }
}

/** 当前项目：完整信息还没加载回来时，先用侧栏里那份概要顶着。 */
function currentProject() {
  return state.project || state.projects.find((project) => project.id === state.projectId) || null;
}

function currentItem() {
  return state.items.find((item) => item.id === state.selectedId) || null;
}

function findItem(key) {
  return state.items.find((item) => item.id === key || item.ref === key) || null;
}

function hasFilters() {
  return state.status !== 'all' || state.priority !== 'all' || Boolean(state.keyword.trim());
}

/** “3 条需求、1 条缺陷”这样的概括：没有工单的类型不出现，全空时只留第一个。 */
function countText() {
  const shown = state.types.filter((type) => state.counts[type.key]);
  const list = shown.length ? shown : state.types.slice(0, 1);
  return list.map((type) => `${state.counts[type.key] || 0} 条${type.name}`).join('、');
}

// ── 后端调用 ──────────────────────────────────────────────

function hasBridge() {
  return Boolean(window.pywebview && window.pywebview.api);
}

function send(method, args) {
  if (hasBridge() && typeof window.pywebview.api[method] === 'function') {
    return window.pywebview.api[method](...args);
  }
  const token = document.querySelector('meta[name="harness-token"]');
  return fetch(`/api/${method}`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Harness-Token': token ? token.content : '',
    },
    body: JSON.stringify(args),
  }).then(async (response) => {
    const text = await response.text();
    let payload;
    try {
      payload = JSON.parse(text);
    } catch (error) {
      throw new Error(`服务返回了非 JSON 响应（HTTP ${response.status}）：${text.slice(0, 120) || '空响应'}`);
    }
    if (!response.ok && (!payload || payload.ok === undefined)) {
      throw new Error(payload && payload.error ? payload.error : `请求失败（HTTP ${response.status}）`);
    }
    return payload;
  });
}

// 一次只发一个请求：后端的每条操作本来就是毫秒级，排队不会有感觉。
// 并发地压给 pywebview 的原生桥时，偶尔会有一个调用回不来（Promise 永远不结算），
// 界面就卡在那儿了；串起来发就没有这个问题。
let callQueue = Promise.resolve();

function call(method, ...args) {
  const run = () => send(method, args);
  const result = callQueue.then(run, run);
  callQueue = result.then(
    () => undefined,
    () => undefined,
  );
  return result;
}

/** 兜底报错：异步操作出错时给一条提示，别让控制台里的异常变成“点了没反应”。 */
function reportError(error) {
  console.error(error);
  toast(error && error.message ? error.message : '操作没有完成，请再试一次', 'error');
}

/**
 * 把异步操作包起来：统一兜底报错，同一个元素上没走完的操作直接丢掉（防连点）。
 * 只锁触发它的那个元素——用一把全局的锁会把同时进行的别的操作一起吞掉。
 */
function guard(fn) {
  return async (...args) => {
    const event = args[0];
    const target = event && event.currentTarget instanceof Element ? event.currentTarget : null;
    if (target && target.dataset.pending === 'true') return undefined;
    const previousBusy = target ? target.getAttribute('aria-busy') : null;
    if (target) {
      target.dataset.pending = 'true';
      target.setAttribute('aria-busy', 'true');
    }
    try {
      return await fn(...args);
    } catch (error) {
      reportError(error);
      return undefined;
    } finally {
      if (target) {
        delete target.dataset.pending;
        if (previousBusy === null) target.removeAttribute('aria-busy');
        else target.setAttribute('aria-busy', previousBusy);
      }
    }
  };
}

/** 表格行使用 roving tabindex：上下键换行，回车 / 空格选中，重绘后焦点仍留在该行。 */
function bindRowKeyboard(container, selector, selectRow) {
  container.addEventListener('keydown', guard(async (event) => {
    const row = event.target.closest(selector);
    if (!row || event.target !== row) return;
    const isNext = event.key === 'ArrowDown';
    const isPrevious = event.key === 'ArrowUp';
    const isActivate = event.key === 'Enter' || event.key === ' ';
    if (!isNext && !isPrevious && !isActivate) return;
    event.preventDefault();

    const rows = Array.from(container.querySelectorAll(selector));
    const index = rows.indexOf(row);
    const targetIndex = isActivate ? index : index + (isNext ? 1 : -1);
    const target = rows[targetIndex];
    if (!target) return;
    await selectRow(target);
    const rendered = Array.from(container.querySelectorAll(selector))[targetIndex];
    if (rendered) rendered.focus();
  }));
}

async function busy(button, label, task) {
  const original = button.textContent;
  const width = button.offsetWidth;
  // 锁住宽度：按钮文字从「保存」变成「保存中…」时不会把整行撑开再弹回
  if (width) button.style.minWidth = `${width}px`;
  button.disabled = true;
  button.setAttribute('aria-busy', 'true');
  button.textContent = label;
  try {
    return await task();
  } finally {
    button.disabled = false;
    button.removeAttribute('aria-busy');
    button.textContent = original;
    button.style.minWidth = '';
  }
}

// ── 提示条与确认框 ────────────────────────────────────────

function toast(message, tone = 'info') {
  state.lastToast = message;
  const node = document.createElement('div');
  node.className = 'toast';
  node.dataset.tone = tone;
  node.append(icon(tone === 'error' ? 'i-warning' : 'i-check'), document.createTextNode(message));
  el.toasts.append(node);
  window.setTimeout(() => {
    node.dataset.leaving = 'true';
    window.setTimeout(() => node.remove(), 260);
  }, tone === 'error' ? 5200 : 2600);
}

let confirmSettle = null;

/** 破坏性操作的确认框。结果由按钮同步结算，不依赖 dialog 的 close 事件。 */
function confirmDialog({ title, message, okLabel = '删除', cancelLabel = '取消', danger = true }) {
  el.confirmTitle.textContent = title;
  el.confirmMessage.textContent = message;
  el.confirmOk.textContent = okLabel;
  el.confirmOk.classList.toggle('button--danger', danger);
  el.confirmOk.classList.toggle('button--primary', !danger);
  el.confirmCancel.textContent = cancelLabel || '取消';
  el.confirmCancel.hidden = !cancelLabel;
  el.confirmDialog.showModal();
  (el.confirmCancel.hidden ? el.confirmOk : el.confirmCancel).focus();
  return new Promise((resolve) => {
    confirmSettle = resolve;
  });
}

/** 有活跃编码任务时阻止删除的提示框：只给一个「知道了」，让用户先去后台任务列表停止任务。 */
function showDeleteBlocked(message) {
  return confirmDialog({
    title: '无法删除',
    message: message || '还有执行中或排队中的编码任务，请先在后台任务列表停止它们。',
    okLabel: '知道了',
    cancelLabel: '',
    danger: false,
  });
}

function settleConfirm(value) {

  if (!confirmSettle) return;
  const resolve = confirmSettle;
  confirmSettle = null;
  el.confirmDialog.close();
  resolve(value);
}

// ── 对话框辅助 ────────────────────────────────────────────

function openDialog(dialog) {
  if (!dialog.open) dialog.showModal();
}

function closeDialog(dialog) {
  if (dialog.open) dialog.close();
}

function showFieldError(input, errorEl, message) {
  if (errorEl) {
    errorEl.replaceChildren(icon('i-warning'), document.createTextNode(message));
    errorEl.hidden = false;
  }
  input.setAttribute('aria-invalid', 'true');
  input.focus();
  input.addEventListener(
    'input',
    () => {
      if (errorEl) errorEl.hidden = true;
      input.removeAttribute('aria-invalid');
    },
    { once: true },
  );
}

function clearFieldError(input, errorEl) {
  if (errorEl) {
    errorEl.replaceChildren();
    errorEl.hidden = true;
  }
  input.removeAttribute('aria-invalid');
}

/** 把后端的失败结果显示到对应的输入框下面；没有对应字段时落到表单顶部的汇总里。 */
function applyFailure(form, result) {
  const message = result.error || '保存失败';
  if (result.field) {
    const input = form.querySelector(`[name="${result.field}"]`);
    if (input) {
      showFieldError(input, $(`${input.id}-error`), message);
      return;
    }
  }
  const summary = form.querySelector('.form__summary');
  if (summary) {
    summary.replaceChildren(icon('i-warning'), document.createTextNode(message));
    summary.hidden = false;
    summary.focus();
  } else {
    toast(message, 'error');
  }
}

// ── 主题与设置 ────────────────────────────────────────────

function systemTheme() {
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

function currentTheme() {
  return document.documentElement.dataset.theme || systemTheme();
}

/* 主题三态（跟随系统 / 浅 / 深）的权威记录是 themeMode。
   data-theme 只存「当前实际生效的配色」（light/dark）：app.css 的深色令牌
   只挂在 :root[data-theme="dark"] 下、没有 prefers-color-scheme 媒体查询兜底，
   所以「跟随系统」时也必须把 data-theme 钉成系统当前深浅色，否则会出现
   按钮写着当前深色、页面却是浅色的脱节。显式选择还是跟随系统由 themeMode 区分，
   数据库里跟随系统则不存 theme 这一项（空串清除）。 */
let themeMode = 'system';

function applyTheme(theme) {
  themeMode = theme === 'light' || theme === 'dark' ? theme : 'system';
  const effective = themeMode === 'system' ? systemTheme() : themeMode;
  document.documentElement.dataset.theme = effective;
  const dark = effective === 'dark';
  el.themeIcon.setAttribute('href', dark ? '#i-sun' : '#i-moon');
  // 三态循环：跟随系统 → 浅 → 深；aria-label 说明当前模式和下一步动作
  const label = themeMode === 'system'
    ? `主题：跟随系统（当前${dark ? '深色' : '浅色'}），点击切换到浅色`
    : themeMode === 'light'
      ? '主题：浅色，点击切换到深色'
      : '主题：深色，点击切换到跟随系统';
  el.themeToggle.setAttribute('aria-label', label);
  // 顶栏按钮与设置页「主题三选」共用这个同步入口，谁改都让另一边立刻跟上
  if (el.themeChoice) markChoice(el.themeChoice, themeMode);
}

/** 当前生效的应用名称：没设置时用默认的 project-harness。 */
function brandingName() {
  return (state.settings.app_name || '').trim() || APP_NAME_DEFAULT;
}

/** 当前生效的图标 data URL：只认后端允许的图片类型，别的（比如被直接改库塞进来的）当没有。 */
function brandingIcon() {
  const value = state.settings.app_icon || '';
  return APP_ICON_DATA_URL.test(value) ? value : '';
}

/** 切换节点的 hidden 属性：SVG 元素没有 .hidden 这个 IDL 属性，只能改特性才能让 CSS 生效。 */
function setHidden(node, hidden) {
  if (!node) return;
  if (hidden) node.setAttribute('hidden', '');
  else node.removeAttribute('hidden');
}

/** 把应用名称与图标应用到侧栏、窗口标题、标签页图标与设置页预览。 */
function applyBranding() {
  const name = brandingName();
  el.brandName.textContent = name;
  document.title = name;
  const icon = brandingIcon();

  setHidden(el.brandImage, !icon);
  setHidden(el.brandMark, Boolean(icon));
  setHidden(el.settingsIconImage, !icon);
  setHidden(el.settingsIconMark, Boolean(icon));
  setHidden(el.settingsIconReset, !icon);
  if (icon) {
    el.brandImage.src = icon;
    el.settingsIconImage.src = icon;
    el.appFavicon.setAttribute('href', icon);
  } else {
    el.brandImage.removeAttribute('src');
    el.settingsIconImage.removeAttribute('src');
    el.appFavicon.setAttribute('href', DEFAULT_FAVICON);
  }
  el.settingsIconState.textContent = icon ? '正在使用自定义图标' : '当前是默认图标';
  delete el.settingsIconState.dataset.tone;
}

/** 保存一项界面偏好：不阻塞当前操作，state.settings 以数据库返回的为准。 */
function saveSetting(key, value) {
  // 只采信后端回来的那份设置：先改本地再等回执的话，一旦保存失败或被后一个请求覆盖，
  // 界面上看着像存好了，其实库里没有（“关掉再打开”这类验证会被骗过去）。
  return call('save_setting', key, value)
    .then((result) => {
      if (result.ok) {
        state.settings = result.settings || state.settings;
      } else {
        toast(result.error || '设置没有保存成功', 'error');
      }
    })
    .catch((error) => console.error(error));
}

// ── 设置页 ────────────────────────────────────────────────

// 主题三选：'system' 表示跟随系统，库里不留这一项，交给 theme.js 跟着操作系统走
const THEME_CHOICES = [
  { value: 'system', label: '跟随系统' },
  { value: 'light', label: '浅色' },
  { value: 'dark', label: '深色' },
];

const DENSITY_CHOICES = [
  { value: 'comfortable', label: '舒适' },
  { value: 'compact', label: '紧凑' },
];

// 内嵌终端（xterm.js）的配色字段，与后端 storage._TERMINAL_COLOR_KEYS 一一对应；label 给设置页用
const TERMINAL_COLOR_FIELDS = [
  { key: 'background', label: '背景' },
  { key: 'foreground', label: '前景' },
  { key: 'cursor', label: '光标' },
  { key: 'cursorAccent', label: '光标文字' },
  { key: 'selectionBackground', label: '选区背景' },
  { key: 'black', label: '黑' },
  { key: 'red', label: '红' },
  { key: 'green', label: '绿' },
  { key: 'yellow', label: '黄' },
  { key: 'blue', label: '蓝' },
  { key: 'magenta', label: '品红' },
  { key: 'cyan', label: '青' },
  { key: 'white', label: '白' },
  { key: 'brightBlack', label: '亮黑' },
  { key: 'brightRed', label: '亮红' },
  { key: 'brightGreen', label: '亮绿' },
  { key: 'brightYellow', label: '亮黄' },
  { key: 'brightBlue', label: '亮蓝' },
  { key: 'brightMagenta', label: '亮品红' },
  { key: 'brightCyan', label: '亮青' },
  { key: 'brightWhite', label: '亮白' },
];

// 内置默认外观：一套高对比的深色主题，命令行的灰色提示文字也看得清。
// 等宽只带拉丁字形，后面的雅黑接住中文输出，免得终端里的汉字掉到别的字族。
const DEFAULT_TERMINAL = {
  fontFamily: '"JetBrains Mono", Consolas, "Microsoft YaHei UI", monospace',
  fontSize: 13,
  theme: {
    background: '#1e1e1e',
    foreground: '#e6e6e6',
    cursor: '#e6e6e6',
    cursorAccent: '#1e1e1e',
    selectionBackground: '#3a5f8a',
    black: '#3b3b3b',
    red: '#f48771',
    green: '#8fd68a',
    yellow: '#e6c07b',
    blue: '#6cb6ff',
    magenta: '#d7a0e0',
    cyan: '#5fc9d6',
    white: '#d4d4d4',
    brightBlack: '#9c9c9c',
    brightRed: '#ff8f7a',
    brightGreen: '#a6e3a1',
    brightYellow: '#f2d27b',
    brightBlue: '#82bbff',
    brightMagenta: '#e0b0ea',
    brightCyan: '#6fd9d9',
    brightWhite: '#ffffff',
  },
};

/** 把库里保存的终端外观（JSON）与内置默认合并，得到可直接喂给 xterm 的选项。 */
function terminalSettings() {
  let saved = {};
  if (state.settings.terminal_theme) {
    try {
      saved = JSON.parse(state.settings.terminal_theme) || {};
    } catch (error) {
      saved = {}; // 坏数据当没设过，直接用默认
    }
  }
  const fontFamily = typeof saved.fontFamily === 'string' && saved.fontFamily.trim()
    ? saved.fontFamily.trim()
    : DEFAULT_TERMINAL.fontFamily;
  const fontSize = Number.isFinite(saved.fontSize) ? saved.fontSize : DEFAULT_TERMINAL.fontSize;
  const theme = { ...DEFAULT_TERMINAL.theme, ...(saved.theme || {}) };
  return { fontFamily, fontSize, theme };
}

/** 读当前颜色控件里的值，拼成一个 theme 对象。 */
function readTerminalColors() {
  const colors = {};
  TERMINAL_COLOR_FIELDS.forEach((field) => {
    const input = $(`settings-terminal-color-${field.key}`);
    if (input) colors[field.key] = input.value;
  });
  return colors;
}

/** 用当前控件即时画一块终端预览：背景 / 前景 + 16 色小方块。 */
function updateTerminalPreview() {
  const fontFamily = el.settingsTerminalFont.value.trim() || DEFAULT_TERMINAL.fontFamily;
  let fontSize = parseInt(el.settingsTerminalSize.value, 10);
  if (!Number.isFinite(fontSize)) fontSize = DEFAULT_TERMINAL.fontSize;
  fontSize = Math.min(32, Math.max(8, fontSize));
  const theme = readTerminalColors();
  el.settingsTerminalPreview.style.background = theme.background || DEFAULT_TERMINAL.theme.background;
  el.settingsTerminalPreviewText.style.color = theme.foreground || DEFAULT_TERMINAL.theme.foreground;
  el.settingsTerminalPreviewText.style.fontFamily = fontFamily;
  el.settingsTerminalPreviewText.style.fontSize = `${fontSize}px`;
  const palette = el.settingsTerminalPreviewPalette;
  const ansi = TERMINAL_COLOR_FIELDS.filter((field) => field.key !== 'background'
    && field.key !== 'foreground' && field.key !== 'cursor'
    && field.key !== 'cursorAccent' && field.key !== 'selectionBackground');
  if (!palette.childElementCount) {
    palette.replaceChildren(...ansi.map((field) => {
      const swatch = document.createElement('span');
      swatch.className = 'terminal-preview__swatch';
      swatch.dataset.colorKey = field.key;
      swatch.title = field.label;
      return swatch;
    }));
  }
  ansi.forEach((field) => {
    const swatch = palette.querySelector(`[data-color-key="${field.key}"]`);
    if (swatch) swatch.style.background = theme[field.key] || DEFAULT_TERMINAL.theme[field.key];
  });
}

function setTerminalState(message, tone) {
  el.settingsTerminalState.textContent = message;
  if (tone) el.settingsTerminalState.dataset.tone = tone;
  else delete el.settingsTerminalState.dataset.tone;
}

/** 画终端设置：字体、字号与颜色网格（颜色格子只建一次，之后只改值）。 */
function renderTerminalSettings() {
  const current = terminalSettings();
  el.settingsTerminalFont.value = current.fontFamily;
  el.settingsTerminalSize.value = String(current.fontSize);
  if (!el.settingsTerminalColors.childElementCount) {
    el.settingsTerminalColors.replaceChildren(
      ...TERMINAL_COLOR_FIELDS.map((field) => {
        const wrap = document.createElement('label');
        wrap.className = 'terminal-color';
        const input = document.createElement('input');
        input.type = 'color';
        input.className = 'terminal-color__input';
        input.id = `settings-terminal-color-${field.key}`;
        input.dataset.colorKey = field.key;
        const name = document.createElement('span');
        name.className = 'terminal-color__label';
        name.textContent = field.label;
        const value = document.createElement('span');
        value.className = 'terminal-color__value';
        value.dataset.colorValue = field.key;
        wrap.append(input, name, value);
        return wrap;
      }),
    );
  }
  TERMINAL_COLOR_FIELDS.forEach((field) => {
    const input = $(`settings-terminal-color-${field.key}`);
    const value = el.settingsTerminalColors.querySelector(`[data-color-value="${field.key}"]`);
    const color = current.theme[field.key] || DEFAULT_TERMINAL.theme[field.key];
    if (input) input.value = color;
    if (value) value.textContent = color;
  });
  setTerminalState('', null);
  updateTerminalPreview();
}

/** 汇总字体 / 字号 / 配色并保存；全部等于内置默认时清空这一项（只存偏离默认的值）。 */
async function saveTerminalTheme() {
  const fontFamily = el.settingsTerminalFont.value.trim() || DEFAULT_TERMINAL.fontFamily;
  let fontSize = parseInt(el.settingsTerminalSize.value, 10);
  if (!Number.isFinite(fontSize)) fontSize = DEFAULT_TERMINAL.fontSize;
  fontSize = Math.min(32, Math.max(8, fontSize));
  const theme = readTerminalColors();
  const isDefault = fontFamily === DEFAULT_TERMINAL.fontFamily
    && fontSize === DEFAULT_TERMINAL.fontSize
    && TERMINAL_COLOR_FIELDS.every((field) => (theme[field.key] || '').toLowerCase()
      === DEFAULT_TERMINAL.theme[field.key]);
  const payload = isDefault ? '' : JSON.stringify({ fontFamily, fontSize, theme });
  const result = await call('save_setting', 'terminal_theme', payload);
  if (!result.ok) {
    setTerminalState(result.error || '终端外观没有保存成功', 'error');
    return;
  }
  state.settings = result.settings || state.settings;
  setTerminalState('已保存', 'ok');
}

/** 恢复内置默认外观：清掉设置项再重画。 */
async function resetTerminalTheme() {
  const result = await call('save_setting', 'terminal_theme', '');
  if (!result.ok) {
    setTerminalState(result.error || '恢复默认没有成功', 'error');
    return;
  }
  state.settings = result.settings || state.settings;
  renderTerminalSettings();
  setTerminalState('已恢复默认', 'ok');
}

function themeSetting() {
  return state.settings.theme === 'dark' || state.settings.theme === 'light'
    ? state.settings.theme
    : 'system';
}

/** 列表密度：只有“紧凑”往根元素上挂标记，默认的“舒适”什么都不留。 */
function applyDensity(density) {
  state.density = density === 'compact' ? 'compact' : 'comfortable';
  if (state.density === 'compact') {
    document.documentElement.dataset.density = 'compact';
  } else {
    delete document.documentElement.dataset.density;
  }
}

// ── 工单详情宽度拖拽 ──────────────────────────────────────

const DETAIL_WIDTH_DEFAULT = 480;
const DETAIL_WIDTH_MIN = 360;
const DETAIL_WIDTH_MAX = 720;
// 编码任务的全局并发上限（与后端 storage.CODING_MAX_RUNNING_* 保持一致）
const CODING_MAX_RUNNING_DEFAULT = 2;
const CODING_MAX_RUNNING_MIN = 1;
const CODING_MAX_RUNNING_MAX = 8;
const DETAIL_LIST_MIN_WIDTH = 400; // 左右并排时给左侧列表 / 看板至少留出 400px
const DETAIL_RESIZE_STEP = 16; // 键盘方向键每次调整的像素数

/** 固定 360–720 上限之外，再按当前内容区宽度收窄，保证左侧列表不被挤没。 */
function detailWidthBounds() {
  const rect = el.itemsContent.getBoundingClientRect();
  const maxByContainer = rect.width > 0
    ? Math.floor(rect.width) - DETAIL_LIST_MIN_WIDTH
    : DETAIL_WIDTH_MAX;
  return {
    min: DETAIL_WIDTH_MIN,
    max: Math.max(DETAIL_WIDTH_MIN, Math.min(DETAIL_WIDTH_MAX, maxByContainer)),
  };
}

function clampDetailWidth(value) {
  const parsed = Number.parseInt(value, 10);
  const width = Number.isFinite(parsed) ? parsed : DETAIL_WIDTH_DEFAULT;
  const { min, max } = detailWidthBounds();
  return Math.min(max, Math.max(min, width));
}

/** 只改 CSSOM 自定义属性（CSP 允许），同步 aria 值并返回实际生效宽度。 */
function applyDetailWidth(value) {
  const width = clampDetailWidth(value);
  const { min, max } = detailWidthBounds();
  state.detailWidth = width;
  el.itemsContent.style.setProperty('--item-detail-width', `${width}px`);
  if (el.detailResizer) {
    el.detailResizer.setAttribute('aria-valuemin', String(min));
    el.detailResizer.setAttribute('aria-valuemax', String(max));
    el.detailResizer.setAttribute('aria-valuenow', String(width));
  }
  return width;
}

/** 持久化：等于默认宽度时写空串清掉设置项（库里只存偏离默认值的项）。 */
function saveDetailWidth(width) {
  return saveSetting('detail_width', width === DETAIL_WIDTH_DEFAULT ? '' : String(width));
}

function resetDetailWidth() {
  const width = applyDetailWidth(DETAIL_WIDTH_DEFAULT);
  return saveDetailWidth(width);
}

function beginDetailResize(event) {
  if (event.button !== 0 || !el.detailResizer) return;
  // 窄窗口上下布局时手柄 display:none，这里再兜一层不启动横向拖拽
  if (window.getComputedStyle(el.detailResizer).display === 'none') return;
  event.preventDefault();
  const startX = event.clientX;
  const startWidth = el.detailPane.getBoundingClientRect().width || state.detailWidth;
  let currentWidth = state.detailWidth;
  let moved = false;
  const move = (moveEvent) => {
    moved = true;
    // 详情在右侧：分隔条往左拖（clientX 变小）详情变宽
    currentWidth = applyDetailWidth(startWidth + (startX - moveEvent.clientX));
  };
  const up = () => {
    window.removeEventListener('pointermove', move);
    window.removeEventListener('pointerup', up);
    window.removeEventListener('pointercancel', up);
    el.detailResizer.classList.remove('is-dragging');
    document.body.classList.remove('detail-resizing');
    // 拖拽过程中只改界面，松手才写一次库，避免占满 bridge 串行队列
    if (moved) saveDetailWidth(currentWidth);
  };
  el.detailResizer.classList.add('is-dragging');
  document.body.classList.add('detail-resizing');
  window.addEventListener('pointermove', move);
  window.addEventListener('pointerup', up);
  window.addEventListener('pointercancel', up);
}

function bindDetailResizer() {
  if (!el.detailResizer) return;
  applyDetailWidth(state.settings.detail_width || DETAIL_WIDTH_DEFAULT);
  el.detailResizer.addEventListener('pointerdown', beginDetailResize);
  el.detailResizer.addEventListener('dblclick', (event) => {
    event.preventDefault();
    resetDetailWidth();
  });
  el.detailResizer.addEventListener('keydown', (event) => {
    // 手柄在详情左缘：往左（ArrowLeft / Home）详情变宽，往右变窄
    const { min, max } = detailWidthBounds();
    let next = null;
    if (event.key === 'ArrowLeft') next = state.detailWidth + DETAIL_RESIZE_STEP;
    else if (event.key === 'ArrowRight') next = state.detailWidth - DETAIL_RESIZE_STEP;
    else if (event.key === 'Home') next = min;
    else if (event.key === 'End') next = max;
    else if (event.key === 'Enter') {
      event.preventDefault();
      resetDetailWidth();
      return;
    }
    if (next === null) return;
    event.preventDefault();
    saveDetailWidth(applyDetailWidth(next));
  });
  // 窗口缩放后把已设宽度重新按当前容器上限收敛（视觉收敛，不改用户存的偏好值）
  if (typeof ResizeObserver === 'function') {
    const observer = new ResizeObserver(() => {
      applyDetailWidth(state.detailWidth);
    });
    observer.observe(el.itemsContent);
  }
}

/** 分段按钮的选中态：buildChoices 只在点击时切换，设置从别处变了（重开窗口、快捷键）得自己同步。 */
function markChoice(container, value) {
  Array.from(container.querySelectorAll('[role="radio"]')).forEach((node) => {
    node.setAttribute('aria-checked', String(node.dataset.value === value));
  });
}

function syncSettingsControls() {
  markChoice(el.themeChoice, themeSetting());
  markChoice(el.densityChoice, state.density);
  el.settingsShowArchived.checked = state.showArchived;
  el.settingsPythonPath.value = state.settings.python_path || '';
  el.settingsPhpunitPath.value = state.settings.phpunit_path || '';
  el.settingsAppName.value = state.settings.app_name || '';
  el.settingsCodingMaxRunning.value = codingMaxRunning();
  renderTerminalSettings();
  el.settingsRunnerState.textContent = '';
  delete el.settingsRunnerState.dataset.tone;
  // token 不回填：库里存的是密文，后端也只回空串，输入框一律从空开始（留空＝不改）
  if (el.settingsTodoistToken) el.settingsTodoistToken.value = '';
  renderTodoistSettings();
  applyBranding();
}

async function setThemePreference(theme) {
  const saved = theme === 'light' || theme === 'dark' ? theme : '';
  applyTheme(saved || null);
  markChoice(el.themeChoice, saved || 'system');
  await saveSetting('theme', saved);
}

async function setDensity(density) {
  applyDensity(density);
  markChoice(el.densityChoice, state.density);
  await saveSetting('density', state.density === 'compact' ? 'compact' : '');
}

/** 应用名称：失焦或回车保存；校验不过就提示并退回库里原来的值。 */
async function setAppName(input) {
  const value = input.value.trim();
  const result = await call('save_setting', 'app_name', value);
  if (!result.ok) {
    toast(result.error || '应用名称没有保存成功', 'error');
    input.value = state.settings.app_name || '';
    return;
  }
  state.settings = result.settings || state.settings;
  input.value = state.settings.app_name || '';
  applyBranding();
}

/** 当前生效的编码任务并发上限（库里没存就是默认 2）。 */
function codingMaxRunning() {
  const value = parseInt(state.settings.coding_max_running, 10);
  return Number.isFinite(value) && value >= 1 ? value : CODING_MAX_RUNNING_DEFAULT;
}

/** 并发上限：失焦或回车保存；越界就退回库里原来的值。填默认值的存空串（等于恢复默认）。 */
async function setCodingMaxRunning(input) {
  const raw = input.value.trim();
  const count = parseInt(raw, 10);
  if (!raw || !Number.isFinite(count) || count < CODING_MAX_RUNNING_MIN || count > CODING_MAX_RUNNING_MAX) {
    toast(`同时运行的任务数需在 ${CODING_MAX_RUNNING_MIN}–${CODING_MAX_RUNNING_MAX} 之间`, 'error');
    input.value = codingMaxRunning();
    return;
  }
  const value = count === CODING_MAX_RUNNING_DEFAULT ? '' : String(count);
  const result = await call('save_setting', 'coding_max_running', value);
  if (!result.ok) {
    toast(result.error || '并发上限没有保存成功', 'error');
    input.value = codingMaxRunning();
    return;
  }
  state.settings = result.settings || state.settings;
  input.value = codingMaxRunning();
  toast(`同时运行的任务数：${codingMaxRunning()}`);
}

function setIconStatus(message, tone) {
  el.settingsIconState.textContent = message;
  if (tone) el.settingsIconState.dataset.tone = tone;
  else delete el.settingsIconState.dataset.tone;
}

/** 保存或清除应用图标；空串表示恢复默认。 */
async function saveAppIcon(dataUrl) {
  const result = await call('save_setting', 'app_icon', dataUrl);
  if (!result.ok) {
    const message = result.error || '图标没有保存成功';
    setIconStatus(message, 'error');
    toast(message, 'error');
    return;
  }
  state.settings = result.settings || state.settings;
  applyBranding();
  setIconStatus(dataUrl ? '已保存自定义图标' : '已恢复默认图标', 'ok');
}

function iconMimeForFile(file) {
  if (APP_ICON_TYPES.includes(file.type)) return file.type;
  const extension = (file.name.split('.').pop() || '').toLowerCase();
  return APP_ICON_EXTENSIONS[extension] || '';
}

function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ''));
    reader.onerror = () => reject(reader.error || new Error('读取文件失败'));
    reader.readAsDataURL(file);
  });
}

/** 选中图片后：前端先挡掉类型/大小不对的，再读成 data URL 交给后端校验并保存。 */
async function handleAppIconFile() {
  const file = el.settingsIconFile.files && el.settingsIconFile.files[0];
  el.settingsIconFile.value = ''; // 清掉，下次选同一个文件也能触发 change
  if (!file) return;
  const mime = iconMimeForFile(file);
  if (!mime) {
    const message = '只支持 PNG、JPEG、WebP、GIF、SVG 图片';
    setIconStatus(message, 'error');
    toast(message, 'error');
    return;
  }
  if (file.size > APP_ICON_MAX_BYTES) {
    const message = '图标不能超过 512 KB，请换一张小一点的图片';
    setIconStatus(message, 'error');
    toast(message, 'error');
    return;
  }
  let dataUrl;
  try {
    const raw = await readFileAsDataUrl(file);
    // 有些系统不认识文件类型时 FileReader 会给 application/octet-stream，按扩展名改正
    const comma = raw.indexOf(',');
    const payload = comma >= 0 ? raw.slice(comma + 1) : raw;
    dataUrl = raw.startsWith(`data:${mime};base64,`) ? raw : `data:${mime};base64,${payload}`;
  } catch (error) {
    const message = '读取图片失败，请重试';
    setIconStatus(message, 'error');
    toast(message, 'error');
    return;
  }
  await saveAppIcon(dataUrl);
}

/** 手填的运行器（Python 解释器 / phpunit 命令）：存库后作废上一份扫描结论。
 *
 * 扫描结果是内存里的，里面没有「运行器」本身，但「能不能跑」是点运行时才判断的，
 * 所以这里只要让用户回到页签时重扫一次，别让他对着旧数据怀疑设置没生效。
 */
async function setRunnerPath(key, input) {
  const value = input.value.trim();
  await saveSetting(key, value);
  input.value = state.settings[key] || '';
  state.codeScanned = null;
  if (state.section === 'tests') await refreshTests();
}

/** 自动识别：让后端去本机找一遍装了 pytest 的 Python 和 PHPUnit，找到的填进设置并保存。
 *
 * 只填空着的输入框：手填过的（或之前识别留下的）一律不覆盖，避免把用户特意指定的解释器改掉。
 */
async function detectRunners() {
  const status = el.settingsRunnerState;
  status.textContent = '正在识别…';
  delete status.dataset.tone;
  state.runnerDetect = null;
  el.settingsDetectRunners.disabled = true;
  let result;
  try {
    result = await call('detect_runners', state.projectId || '');
  } finally {
    el.settingsDetectRunners.disabled = false;
  }
  if (!result || !result.ok) {
    state.runnerDetect = { ok: false, error: (result && result.error) || '' };
    status.textContent = (result && result.error) || '识别没有成功，请再试一次';
    status.dataset.tone = 'error';
    return;
  }
  state.runnerDetect = result;
  const python = result.python || null;
  const phpunit = result.phpunit || null;
  const filled = [];
  const kept = [];
  const missing = [];

  if (python && python.command) {
    if (el.settingsPythonPath.value.trim()) {
      kept.push('Python');
    } else {
      el.settingsPythonPath.value = python.command;
      await saveSetting('python_path', python.command);
      el.settingsPythonPath.value = state.settings.python_path || '';
      filled.push(`${python.version || 'Python'}${python.pytest ? `（${python.pytest}）` : ''}`);
    }
  } else {
    missing.push('装了 pytest 的 Python');
  }
  if (phpunit && phpunit.command) {
    if (el.settingsPhpunitPath.value.trim()) {
      kept.push('PHPUnit');
    } else {
      el.settingsPhpunitPath.value = phpunit.command;
      await saveSetting('phpunit_path', phpunit.command);
      el.settingsPhpunitPath.value = state.settings.phpunit_path || '';
      filled.push(phpunit.version || 'PHPUnit');
    }
  } else {
    missing.push('PHPUnit');
  }

  if (filled.length) {
    state.codeScanned = null;
    if (state.section === 'tests') await refreshTests();
  }

  const parts = [];
  if (filled.length) parts.push(`已找到并填入：${filled.join('、')}`);
  if (kept.length) parts.push(`已有内容未覆盖：${kept.join('、')}`);
  if (missing.length) parts.push(`没找到：${missing.join('、')}`);
  if (!filled.length && !kept.length) {
    status.textContent = `${parts.join('；')}，可以先手动填写或先安装`;
    status.dataset.tone = 'error';
  } else {
    status.textContent = parts.join('；');
    if (filled.length && !missing.length && !kept.length) status.dataset.tone = 'ok';
  }
}

// ── Todoist：工单推过去，链接只存在本机 ────────────────────

/** 读本地账：有没有 token、推到哪个项目、哪些工单推过。不联网，进应用时也能直接跑。 */
async function refreshTodoist() {
  const result = await call('todoist_status');
  if (!result.ok) return;
  state.todoist.hasToken = Boolean(result.has_token);
  state.todoist.project = result.project || '';
  state.todoist.links = result.links || {};
  state.todoist.encryption = result.encryption || '';
  state.todoist.encryptionError = result.encryption_error || '';
  renderTodoistSettings();
  renderDetail();
}

/** 这条工单在 Todoist 那边有没有副本；有的话按钮就该说「更新」而不是「推到」。 */
function todoistLinked(item) {
  return Boolean(item && state.todoist.links[item.id]);
}

function renderTodoistSettings() {
  if (!el.settingsTodoistProject) return;
  const current = state.todoist.project || '';
  const options = [{ id: '', name: '收件箱' }].concat(state.todoist.projects || []);
  // 项目列表还没拉回来时，已存的目标 id 不能凭空显示成「收件箱」
  if (current && !options.some((project) => project.id === current)) {
    options.push({ id: current, name: `（未识别的项目 ${current}）` });
  }
  // 这个函数每次重画界面都会走一遍：选项没变就别重建（重建会拖慢整个 renderAll）
  const signature = options.map((project) => `${project.id}\u0000${project.name}`).join('\u0001');
  if (signature !== todoistOptionsSignature) {
    todoistOptionsSignature = signature;
    el.settingsTodoistProject.replaceChildren(
      ...options.map((project) => {
        const node = document.createElement('option');
        node.value = project.id;
        node.textContent = project.name;
        return node;
      }),
    );
  }
  el.settingsTodoistProject.value = current;
  const tone = state.todoist.tone;
  if (tone) {
    el.settingsTodoistState.textContent = state.todoist.note;
    el.settingsTodoistState.dataset.tone = tone;
  } else {
    const broken = state.todoist.encryptionError;
    el.settingsTodoistState.textContent = broken
      ? '之前存的 token 解不开了，重填一次'
      : state.todoist.hasToken
        ? '已保存 token'
        : '还没填 token';
    if (broken) el.settingsTodoistState.dataset.tone = 'error';
    else delete el.settingsTodoistState.dataset.tone;
  }
  el.settingsTodoistClear.hidden = !state.todoist.hasToken;
  el.settingsTodoistCrypto.textContent = cryptoNote();
}

let todoistOptionsSignature = null; // 下拉里现在是哪批项目

/** 一句话说清 token 是怎么存的；没有加密后端时直接告诉用户存不进去。 */
function cryptoNote() {
  const kind = state.todoist.encryption;
  if (kind === 'aes') return 'token 加密后写入数据库：AES-256-GCM，密钥是数据库旁边的 secret.key（换机器时一起拷走即可）';
  if (kind === 'dpapi') return 'token 加密后写入数据库：Windows DPAPI，密钥由当前 Windows 账户托管';
  return '当前环境没有加密后端，token 存不进去：先 pip install cryptography';
}

function todoistNote(text, tone) {
  state.todoist.note = text;
  state.todoist.tone = tone || '';
  renderTodoistSettings();
}

/** 后端的 kind 是 todoist_ + token/network/limit/api，翻成人话；原文留着当兜底。 */
function todoistMessage(result) {
  const kind = String((result && result.kind) || '');
  if (kind === 'todoist_token') return result.error || '还没填 Todoist token';
  if (kind === 'todoist_network') return '连不上 Todoist，检查下网络';
  if (kind === 'todoist_limit') return 'Todoist 限流了，等一会儿再试';
  return (result && result.error) || 'Todoist 返回了错误';
}

/** 存 token 顺手连一次：填完就知道能不能用，不用再点第二下。 */
/** 存 token 顺手连一次：填完就知道能不能用。输入框留空表示“不改”，只验证已存的那份。 */
async function setTodoistToken() {
  const value = el.settingsTodoistToken.value.trim();
  if (!value) {
    if (!state.todoist.hasToken) {
      todoistNote('还没填 token', '');
      return;
    }
    await loadTodoistProjects();
    return;
  }
  await saveSetting('todoist_token', value);
  el.settingsTodoistToken.value = '';
  state.todoist.hasToken = true;
  state.todoist.projects = [];
  await loadTodoistProjects();
}

/** 清掉库里的 token（密文也一起删）。界面上不保留任何可还原的副本。 */
async function clearTodoistToken() {
  await saveSetting('todoist_token', '');
  state.todoist.hasToken = false;
  state.todoist.projects = [];
  state.todoist.project = '';
  todoistNote('token 已清除', '');
  renderDetail();
}

async function loadTodoistProjects() {
  todoistNote('正在连接…', '');
  const result = await call('todoist_projects');
  if (!result.ok) {
    todoistNote(todoistMessage(result), 'error');
    return false;
  }
  state.todoist.projects = result.projects || [];
  state.todoist.hasToken = true;
  todoistNote(`已连接，${state.todoist.projects.length} 个项目`, 'ok');
  return true;
}

/** 推一条。返回里的 links 是整份账，直接覆盖本地缓存，省得自己算。 */
async function pushTodoistItem(item) {
  if (!item) return;
  const result = await call('push_to_todoist', state.projectId, item.id);
  if (!result.ok) {
    if (result.kind === 'todoist_token') state.todoist.hasToken = false;
    toast(todoistMessage(result), 'error');
    renderTodoistSettings();
    return;
  }
  state.todoist.links = result.links || state.todoist.links;
  const failed = (result.failed || [])[0];
  if (failed) {
    toast(todoistMessage(failed), 'error');
    return;
  }
  toast(result.summary && result.summary.created ? '已新建 Todoist 任务' : '已更新 Todoist 任务', 'ok');
  renderDetail();
}

// ── 禅道：连接配置 + 从禅道同步向导 ────────────────────────

/** 读禅道连接状态（纯本地、不联网），刷新设置页与入口显隐。 */
async function refreshZentao() {
  const result = await call('zentao_status');
  if (!result.ok) return;
  applyZentaoStatus(result);
}

function applyZentaoStatus(result) {
  const z = state.zentao;
  z.hasUrl = Boolean(result.has_url);
  z.url = result.url || '';
  z.envUrl = result.env_url || '';
  z.effectiveUrl = result.effective_url || '';
  z.urlSource = result.url_source || '';
  z.account = result.account || '';
  z.hasPassword = Boolean(result.has_password);
  z.connected = Boolean(result.connected);
  z.encryption = result.encryption || '';
  z.encryptionError = result.encryption_error || '';
  renderZentaoSettings();
}

function renderZentaoSettings() {
  if (!el.settingsZentaoUrl) return;
  const z = state.zentao;
  // 地址与账号回填已存的值；密码永不回填（输入框始终从空开始，留空＝不改）
  if (document.activeElement !== el.settingsZentaoUrl) el.settingsZentaoUrl.value = z.url || '';
  if (document.activeElement !== el.settingsZentaoAccount) el.settingsZentaoAccount.value = z.account || '';
  if (z.tone) {
    el.settingsZentaoState.textContent = z.note;
    el.settingsZentaoState.dataset.tone = z.tone;
  } else if (z.encryptionError) {
    el.settingsZentaoState.textContent = '之前保存的密码解不开了，请重新填写';
    el.settingsZentaoState.dataset.tone = 'error';
  } else if (z.connected) {
    el.settingsZentaoState.textContent = `已连接${z.urlSource === 'env' ? '（使用环境变量地址）' : ''}`;
    el.settingsZentaoState.dataset.tone = 'ok';
  } else if (z.hasUrl && !z.hasPassword) {
    el.settingsZentaoState.textContent = '已保存地址，还缺账号或密码';
    delete el.settingsZentaoState.dataset.tone;
  } else if (z.hasUrl) {
    el.settingsZentaoState.textContent = '已保存配置，尚未验证连接';
    delete el.settingsZentaoState.dataset.tone;
  } else {
    el.settingsZentaoState.textContent = '还没配置禅道';
    delete el.settingsZentaoState.dataset.tone;
  }
  el.settingsZentaoClear.hidden = !(z.hasUrl || z.hasPassword);
  el.settingsZentaoCrypto.textContent = zentaoCryptoNote();
}

function zentaoCryptoNote() {
  const kind = state.zentao.encryption;
  if (kind === 'aes') return '密码加密后写入数据库：AES-256-GCM，密钥是数据库旁边的 secret.key（换机器时一起拷走即可）';
  if (kind === 'dpapi') return '密码加密后写入数据库：Windows DPAPI，密钥由当前 Windows 账户托管';
  return '当前环境没有加密后端，密码存不进去：先 pip install cryptography';
}

function zentaoNote(text, tone) {
  state.zentao.note = text;
  state.zentao.tone = tone || '';
  renderZentaoSettings();
}

function zentaoMessage(result) {
  const kind = String((result && result.kind) || '');
  if (kind === 'zentao_config') return result.error || '请先在设置里配置禅道地址与账号密码';
  if (kind === 'zentao_invalid_url') return result.error || '禅道服务器地址格式不正确';
  if (kind === 'zentao_auth') return result.error || '账号或密码错误，或禅道登录已失效';
  if (kind === 'zentao_network') return '连不上禅道，请检查服务器地址或网络';
  if (kind === 'zentao_not_found') return result.error || '该项目或条目不可访问（可能已删除或无权限）';
  return (result && result.error) || '禅道返回了错误';
}

/** 保存并验证：地址可空（用环境变量兜底），密码留空沿用已存。 */
async function setZentaoConfig() {
  const url = el.settingsZentaoUrl.value.trim();
  const account = el.settingsZentaoAccount.value.trim();
  const password = el.settingsZentaoPassword.value;
  zentaoNote('正在连接禅道…', '');
  const result = await call('zentao_save_config', url, account, password);
  if (!result.ok) {
    zentaoNote(zentaoMessage(result), 'error');
    const status = await call('zentao_status');
    if (status.ok) applyZentaoStatus(status);
    return;
  }
  el.settingsZentaoPassword.value = '';
  applyZentaoStatus(result.status || {});
  zentaoNote('已连接禅道', 'ok');
}

async function clearZentaoConfig() {
  const result = await call('zentao_clear_config');
  if (result.ok) {
    el.settingsZentaoPassword.value = '';
    applyZentaoStatus(result.status || {});
    zentaoNote('已清除禅道配置', '');
  } else {
    zentaoNote(zentaoMessage(result), 'error');
  }
}

// —— 从禅道同步向导 ——

function openZentaoSync() {
  const z = state.zentao;
  z.projects = [];
  z.stories = [];
  z.tests = [];
  z.kind = 'story';
  z.projectId = '';
  z.projectName = '';
  z.selected = null;
  el.zentaoSyncSummary.hidden = true;
  el.zentaoSyncCreate.disabled = true;
  el.zentaoSyncContext.textContent = state.project ? `创建到：${state.project.name}` : '';
  el.zentaoProjectSelect.replaceChildren(new Option('正在加载禅道项目…', ''));
  fillZentaoLocalTypes();
  renderZentaoKindTabs();
  renderZentaoObjects();
  openDialog(el.zentaoSyncDialog);
  loadZentaoProjects();
}

function fillZentaoLocalTypes() {
  const options = (state.types || []).map((type) => new Option(type.name, type.key));
  if (!options.length) options.push(new Option('需求', 'requirement'));
  el.zentaoLocalType.replaceChildren(...options);
  el.zentaoLocalType.value = state.type || options[0].value;
  el.zentaoLocalPriority.value = 'medium';
}

async function loadZentaoProjects() {
  const result = await call('zentao_projects');
  if (!result.ok) {
    el.zentaoProjectSelect.replaceChildren(new Option('加载失败', ''));
    showZentaoSummary(zentaoMessage(result));
    return;
  }
  state.zentao.projects = result.projects || [];
  const options = [new Option('请选择一个禅道项目', '')].concat(
    state.zentao.projects.map((project) => new Option(project.name || project.id, project.id)),
  );
  el.zentaoProjectSelect.replaceChildren(...options);
  if (!state.zentao.projects.length) showZentaoSummary('这个账号下没有可访问的禅道项目');
}

async function onZentaoProjectChange() {
  const projectId = el.zentaoProjectSelect.value;
  state.zentao.projectId = projectId;
  const project = state.zentao.projects.find((entry) => entry.id === projectId);
  state.zentao.projectName = project ? project.name : '';
  state.zentao.stories = [];
  state.zentao.tests = [];
  state.zentao.selected = null;
  updateZentaoCreateState();
  if (!projectId) {
    renderZentaoObjects();
    return;
  }
  await loadZentaoObjects();
}

async function loadZentaoObjects() {
  const projectId = state.zentao.projectId;
  el.zentaoObjectEmpty.hidden = false;
  el.zentaoObjectEmpty.textContent = '正在加载…';
  const method = state.zentao.kind === 'test' ? 'zentao_tests' : 'zentao_stories';
  const result = await call(method, projectId);
  if (projectId !== state.zentao.projectId) return;
  if (!result.ok) {
    el.zentaoObjectEmpty.textContent = zentaoMessage(result);
    renderZentaoObjects();
    return;
  }
  if (state.zentao.kind === 'test') state.zentao.tests = result.tests || [];
  else state.zentao.stories = result.stories || [];
  renderZentaoObjects();
}

function currentZentaoObjects() {
  return state.zentao.kind === 'test' ? state.zentao.tests : state.zentao.stories;
}

function renderZentaoKindTabs() {
  Array.from(el.zentaoKindTabs.querySelectorAll('[role="tab"]')).forEach((node) => {
    const active = node.dataset.zentaoKind === state.zentao.kind;
    node.setAttribute('aria-selected', active ? 'true' : 'false');
    node.dataset.active = active ? 'true' : 'false';
  });
}

function setZentaoKind(kind) {
  if (kind !== 'story' && kind !== 'test') return;
  if (state.zentao.kind === kind) return;
  state.zentao.kind = kind;
  state.zentao.selected = null;
  updateZentaoCreateState();
  renderZentaoKindTabs();
  renderZentaoObjects();
  if (state.zentao.projectId) loadZentaoObjects();
}

function renderZentaoObjects() {
  const objects = currentZentaoObjects();
  const empty = el.zentaoObjectEmpty;
  if (!state.zentao.projectId) {
    el.zentaoObjectList.replaceChildren();
    empty.hidden = false;
    empty.textContent = '先选择一个禅道项目';
    return;
  }
  if (!objects.length) {
    el.zentaoObjectList.replaceChildren();
    empty.hidden = false;
    empty.textContent = state.zentao.kind === 'test' ? '这个项目下没有测试' : '这个项目下没有需求';
    return;
  }
  empty.hidden = true;
  el.zentaoObjectList.replaceChildren(
    ...objects.map((obj) => {
      const row = document.createElement('button');
      row.type = 'button';
      row.className = 'zentao-object';
      row.dataset.objectId = obj.id;
      row.setAttribute('role', 'option');
      const chosen = state.zentao.selected && state.zentao.selected.id === obj.id;
      row.setAttribute('aria-selected', chosen ? 'true' : 'false');
      const ref = document.createElement('span');
      ref.className = 'zentao-object__ref';
      ref.textContent = obj.ref || obj.id;
      const title = document.createElement('span');
      title.className = 'zentao-object__title';
      title.textContent = obj.title || '(无标题)';
      row.append(ref, title);
      return row;
    }),
  );
}

async function selectZentaoObject(objectId) {
  const objects = currentZentaoObjects();
  const obj = objects.find((entry) => entry.id === objectId);
  if (!obj) return;
  if (state.zentao.selected && state.zentao.selected.id === objectId) return;
  const result = await call('zentao_object_detail', state.zentao.projectId, state.zentao.kind, objectId);
  if (!result.ok) {
    toast(zentaoMessage(result), 'error');
    return;
  }
  const detail = result.object || {};
  state.zentao.selected = {
    id: obj.id,
    type: state.zentao.kind,
    title: detail.title || obj.title || '',
    description: detail.description || '',
    outcome: detail.outcome || '',
  };
  renderZentaoObjects();
  updateZentaoCreateState();
}

function updateZentaoCreateState() {
  el.zentaoSyncCreate.disabled = !(state.zentao.projectId && state.zentao.selected);
  if (state.zentao.selected) {
    el.zentaoSyncContext.textContent = `已选：${state.zentao.selected.title || state.zentao.selected.id}`;
  } else {
    el.zentaoSyncContext.textContent = state.project ? `创建到：${state.project.name}` : '';
  }
}

function showZentaoSummary(text) {
  el.zentaoSyncSummary.textContent = text;
  el.zentaoSyncSummary.hidden = !text;
}

async function confirmZentaoCreate() {
  const z = state.zentao;
  if (!z.selected || !z.projectId || !state.projectId) return;
  const title = (z.selected.title || '').trim();
  if (!title) {
    showZentaoSummary('该条目没有标题，无法创建工单');
    return;
  }
  const data = {
    type: el.zentaoLocalType.value || state.type || 'requirement',
    title,
    description: z.selected.description || '',
    outcome: z.selected.outcome || '',
    status: 'todo',
    priority: el.zentaoLocalPriority.value || 'medium',
    source: {
      zt_project_id: z.projectId,
      zt_project_name: z.projectName || '',
      object_type: z.selected.type,
      object_id: z.selected.id,
      object_title: title,
    },
  };
  const result = await call('zentao_create_item', state.projectId, data);
  if (!result.ok) {
    showZentaoSummary(zentaoMessage(result));
    return;
  }
  closeDialog(el.zentaoSyncDialog);
  toast(`已从禅道创建工单 ${result.item.ref}`, 'ok');
  await reloadAndRender();
  if (result.item && result.item.id) flashFresh(result.item.id);
}

/** 工单详情里异步补一条「禅道来源」元信息；非同步工单没有就不显示。 */
async function refreshItemZentaoSource(itemId) {
  try {
    const result = await call('zentao_item_source', itemId);
    if (!result.ok || !result.source) return;
    const item = currentItem();
    if (!item || item.id !== itemId) return;
    const typeLabel = result.source.object_type === 'test' ? '测试' : '需求';
    const span = document.createElement('span');
    const name = result.source.zt_project_name || '禅道项目';
    const objTitle = result.source.object_title || result.source.object_id;
    span.textContent = `禅道来源：${name} / ${typeLabel} ${objTitle}`;
    el.detailMeta.append(span);
  } catch (error) {
    // 来源展示失败不影响详情本身
  }
}

/** “显示已归档”的唯一入口：设置页「常规」里的开关，存库、重载列表、控件一起同步。 */
async function setShowArchived(value) {
  state.showArchived = Boolean(value);
  el.settingsShowArchived.checked = state.showArchived;
  saveSetting('show_archived', state.showArchived ? '1' : '');
  await loadProjects();
  const exists = state.projects.some((project) => project.id === state.projectId);
  if (!exists) {
    state.projectId = state.projects.length ? state.projects[0].id : null;
    state.selectedId = null;
    resetIterationState();
    saveSetting('last_project', state.projectId || '');
  }
  await reloadAndRender();
  await refreshIterations().catch(() => {});
}

/** 归档列表：设置页「归档」分类里展示名称、创建时间、归档时间和恢复按钮。 */
async function renderArchivedProjects() {
  const result = await call('list_projects', true);
  if (!result.ok) {
    toast(result.error || '已归档项目没有加载出来', 'error');
    return;
  }
  const archived = (result.projects || []).filter((project) => project.status === 'archived');
  el.archiveList.replaceChildren(
    ...archived.map((project) => {
      const row = document.createElement('li');
      row.className = 'archive-row';
      row.dataset.projectId = project.id;

      const info = document.createElement('div');
      info.className = 'archive-row__info';
      const name = document.createElement('span');
      name.className = 'archive-row__name';
      name.textContent = project.name;
      const meta = document.createElement('span');
      meta.className = 'archive-row__meta';
      meta.textContent = `创建于 ${project.created_at || '—'}，归档于 ${project.archived_at || '—'}`;
      info.append(name, meta);

      const action = document.createElement('button');
      action.type = 'button';
      action.className = 'button button--ghost archive-row__restore';
      action.dataset.projectId = project.id;
      action.dataset.projectName = project.name;
      action.textContent = '恢复';
      row.append(info, action);
      return row;
    }),
  );
  el.archiveEmpty.hidden = archived.length > 0;
}

const SETTINGS_TABS = ['general', 'terminal', 'types', 'tests', 'environment', 'archive', 'integrations'];

/** 设置页的分类切换：只动选中态和面板显隐，焦点留在被点的 tab 上。 */
function setSettingsTab(tab) {
  if (!SETTINGS_TABS.includes(tab)) return;
  state.settingsTab = tab;
  Array.from(el.settingsTabs.querySelectorAll('[role="tab"]')).forEach((node) => {
    const active = node.dataset.settingsTab === tab;
    node.setAttribute('aria-selected', String(active));
    node.tabIndex = active ? 0 : -1;
  });
  SETTINGS_TABS.forEach((key) => {
    const panel = $(`settings-panel-${key}`);
    if (panel) panel.hidden = key !== tab;
  });
  // 类型列表会在别处（新建/编辑/删除）重画，切进来时重画一次带出最新状态
  if (tab === 'terminal') renderTerminalSettings();
  if (tab === 'types' && el.typeList) renderTypeList();
  if (tab === 'archive') renderArchivedProjects();
  if (tab === 'integrations') {
    renderTodoistSettings();
    renderZentaoSettings();
  }
  // 环境监测：切到这个分类就自动检测一次，按钮可以手动重测
  if (tab === 'environment') refreshEnvironment();
}

// ── 环境监测：本机开发工具是否安装 ─────────────────────────────

/** 画「环境监测」列表：每个工具一行，标出已安装 / 未安装、版本与路径。 */
function renderEnvironment() {
  const tools = (state.environment && state.environment.tools) || [];
  el.settingsEnvironmentList.replaceChildren(
    ...tools.map((tool) => {
      const installed = Boolean(tool.installed);
      const row = document.createElement('li');
      row.className = 'environment-row';
      row.dataset.tool = tool.key;
      row.dataset.installed = String(installed);

      const head = document.createElement('span');
      head.className = 'environment-row__head';
      const name = document.createElement('span');
      name.className = 'environment-row__name';
      name.textContent = tool.name || tool.key;
      const badge = document.createElement('span');
      badge.className = 'environment-row__state';
      badge.dataset.installed = String(installed);
      badge.textContent = installed ? '已安装' : '未安装';
      head.append(name, badge);

      const meta = document.createElement('span');
      meta.className = 'environment-row__meta';
      if (installed) {
        const version = tool.version || '版本未知';
        meta.textContent = tool.path ? `${version} · ${tool.path}` : version;
      } else {
        meta.textContent = `未在 PATH 中找到命令${tool.hint ? `；${tool.hint}` : ''}`;
      }
      meta.title = meta.textContent;
      row.append(head, meta);
      return row;
    }),
  );
}

/** 环境监测：让后端找一遍本机开发工具是否安装，并更新列表和汇总状态。 */
async function refreshEnvironment() {
  if (state.environmentLoading) return;
  state.environmentLoading = true;
  const status = el.settingsEnvironmentState;
  status.textContent = '正在检测本机开发工具…';
  delete status.dataset.tone;
  el.settingsEnvironmentRefresh.disabled = true;
  let result;
  let failure = '';
  try {
    result = await call('check_environment');
  } catch (error) {
    failure = error && error.message ? error.message : '';
  } finally {
    state.environmentLoading = false;
    el.settingsEnvironmentRefresh.disabled = false;
  }
  if (!result || !result.ok) {
    const message = failure || (result && result.error) || '请稍后再试';
    state.environment = { ok: false, tools: [], error: message };
    renderEnvironment();
    status.textContent = `检测失败：${message}`;
    status.dataset.tone = 'error';
    return;
  }
  state.environment = result;
  renderEnvironment();
  const tools = result.tools || [];
  const missing = tools.filter((tool) => !tool.installed).map((tool) => tool.name || tool.key);
  if (!tools.length) {
    status.textContent = '没有可监测的环境项';
    status.dataset.tone = 'error';
  } else if (!missing.length) {
    status.textContent = `全部可用：${tools.map((tool) => tool.name || tool.key).join('、')} 已安装`;
    status.dataset.tone = 'ok';
  } else {
    status.textContent = `已安装 ${tools.length - missing.length} / ${tools.length} 项，缺少：${missing.join('、')}`;
    status.dataset.tone = 'error';
  }
}

function openSettingsPage(tab) {
  if (state.page !== 'settings') {
    state.page = 'settings';
    syncSettingsControls();
    renderPage();
  }
  setSettingsTab(tab && SETTINGS_TABS.includes(tab) ? tab : state.settingsTab);
  el.settingsTitle.focus();
}

function closeSettingsPage() {
  if (state.page !== 'settings') return;
  state.page = 'items';
  renderPage();
  if (state.view === 'overview') refreshOverview();
}


// ── 菜单 ──────────────────────────────────────────────────

let menuAnchor = null;

function closeMenu() {
  if (el.menu.hidden) return;
  el.menu.hidden = true;
  el.menu.replaceChildren();
  const anchor = menuAnchor;
  menuAnchor = null;
  if (anchor && anchor.isConnected) {
    anchor.setAttribute('aria-expanded', 'false');
    anchor.focus();
  }
}

function openMenu(anchor, items) {
  closeMenu();
  menuAnchor = anchor;
  el.menu.replaceChildren(
    ...items.map((entry) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.setAttribute('role', 'menuitem');
      if (entry.role) button.dataset.role = entry.role;
      button.disabled = Boolean(entry.disabled);
      button.innerHTML = String(
        html`${icon(entry.icon || 'i-download')}<span>${entry.label}</span>`,
      );
      button.addEventListener('click', () => {
        closeMenu();
        entry.onSelect();
      });
      return button;
    }),
  );
  const rect = anchor.getBoundingClientRect();
  el.menu.style.left = `${Math.max(8, rect.right - 208)}px`;
  el.menu.style.top = `${rect.bottom + 6}px`;
  el.menu.hidden = false;
  anchor.setAttribute('aria-expanded', 'true');
  const first = el.menu.querySelector('[role="menuitem"]:not(:disabled)');
  if (first) first.focus();
}

// 画布右键菜单：和工具栏菜单同款，按光标位置弹出

function closeCanvasMenu() {
  if (!el.canvasMenu || el.canvasMenu.hidden) return;
  el.canvasMenu.hidden = true;
  el.canvasMenu.replaceChildren();
}

function openCanvasMenu(x, y, items) {
  closeMenu();
  closeCanvasMenu();
  el.canvasMenu.replaceChildren(
    ...items.map((entry) => {
      if (entry.separator) {
        const line = document.createElement('div');
        line.setAttribute('role', 'separator');
        return line;
      }
      const button = document.createElement('button');
      button.type = 'button';
      button.setAttribute('role', 'menuitem');
      button.disabled = Boolean(entry.disabled);
      button.innerHTML = String(
        html`${icon(entry.icon || 'i-more')}<span>${entry.label}</span>`,
      );
      button.addEventListener('click', () => {
        closeCanvasMenu();
        entry.onSelect();
      });
      return button;
    }),
  );
  el.canvasMenu.hidden = false;
  const width = el.canvasMenu.offsetWidth || 192;
  const height = el.canvasMenu.offsetHeight || 40;
  el.canvasMenu.style.left = Math.max(8, Math.min(x, window.innerWidth - width - 12)) + 'px';
  el.canvasMenu.style.top = Math.max(8, Math.min(y, window.innerHeight - height - 12)) + 'px';
  const first = el.canvasMenu.querySelector('[role="menuitem"]:not(:disabled)');
  if (first) first.focus();
}

// ── 渲染：侧栏 ────────────────────────────────────────────

function renderSidebar() {
  el.projectCount.textContent = String(state.projects.length);
  el.projectsError.hidden = !state.projectsError;
  el.projectsErrorText.textContent = state.projectsError
    ? `${state.projectsError}${state.projects.length ? '；当前显示的是旧数据，可能已过期。' : ''}`
    : '';
  el.projectList.replaceChildren(
    ...state.projects.map((project) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'project';
      button.dataset.id = project.id;
      button.dataset.status = project.status;
      const open = Math.max(0, project.total - project.done - project.cancelled);
      button.innerHTML = String(
        html`${icon(
          PROJECT_STATUS_ICON[project.status] || 'i-project',
          'icon project__icon',
        )}<span class="project__name">${project.name}</span><span class="project__count">${open}</span>`,
      );
      button.setAttribute(
        'aria-label',
        `${project.name}，${PROJECT_STATUS_LABELS[project.status] || project.status}，${open} 条未完成`,
      );
      if (project.id === state.projectId && state.view === 'project') button.setAttribute('aria-current', 'true');
      return button;
    }),
  );
}

// ── 渲染：多项目总览 ────────────────────────────────────────

// 项目色只按「项目状态」取语义色，不随列表序号轮换配色；
// 轮换调色盘会让红色/琥珀色被误读成「项目出事/延期」。
const OVERVIEW_STATUS_COLORS = { active: '--ok', paused: '--busy', archived: '--idle' };

function overviewColor(project) {
  return OVERVIEW_STATUS_COLORS[project.status] || '--accent';
}

function overviewPhase(project) {
  const iteration = project.iteration;
  if (iteration) {
    return iteration.kind === 'milestone' ? `里程碑 · ${iteration.name}` : iteration.name;
  }
  return PROJECT_STATUS_LABELS[project.status] || '未设阶段';
}

function overviewNext(project) {
  const next = project.next_item;
  if (!next) return project.total ? '全部工单已完成' : '还没有工单';
  const label = next.status_label || DEFAULT_STATUS_LABELS[next.status] || next.status;
  return `${label} · ${next.ref} ${next.title}`;
}

function overviewBar(project) {
  const percent = Math.max(0, Math.min(100, Number(project.percent) || 0));
  const bar = document.createElement('div');
  bar.className = 'ov-bar';
  bar.setAttribute('role', 'progressbar');
  bar.setAttribute('aria-valuemin', '0');
  bar.setAttribute('aria-valuemax', '100');
  bar.setAttribute('aria-valuenow', String(percent));
  const fill = document.createElement('span');
  fill.className = 'ov-bar__fill';
  fill.style.width = `${percent}%`;
  bar.append(fill);
  return bar;
}

function overviewMeta(project) {
  return `已交付 ${project.done}/${project.total} · ${
    project.deadline ? `${project.deadline} 截止` : '未设截止'
  } · ${overviewNext(project)}`;
}

function overviewEnterButton(project, className) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = className;
  button.dataset.enter = project.id;
  button.setAttribute('aria-label', `进入项目 ${project.name}`);
  button.append(icon('i-arrow-up-right'));
  return button;
}

function overviewCard(project, index) {
  const card = document.createElement('article');
  card.className = 'ov-card';
  card.dataset.id = project.id;
  card.style.setProperty('--ov-color', `var(${overviewColor(project, index)})`);
  card.innerHTML = String(html`
    <div class="ov-card__head">
      <div class="ov-card__title">
        <span class="ov-card__dot"></span><span class="ov-card__name">${project.name}</span>
      </div>
    </div>
    <div class="ov-card__sub">
      <span class="ov-card__phase">${overviewPhase(project)}</span>
      <span class="ov-card__percent">${project.percent}%</span>
    </div>
  `);
  card.querySelector('.ov-card__head').append(
    overviewEnterButton(project, 'icon-button ov-card__open'),
  );
  card.append(overviewBar(project));
  const meta = document.createElement('div');
  meta.className = 'ov-card__meta';
  meta.innerHTML = String(html`
    <span>已交付 ${project.done}/${project.total}</span>
    <span>${project.deadline ? `${project.deadline} 截止` : '未设截止'}</span>
  `);
  const next = document.createElement('p');
  next.className = 'ov-card__next';
  next.textContent = overviewNext(project);
  const foot = document.createElement('button');
  foot.type = 'button';
  foot.className = 'button button--tiny button--ghost ov-card__enter';
  foot.dataset.enter = project.id;
  foot.append(icon('i-layers'), document.createTextNode('查看工单'));
  card.append(meta, next, foot);
  return card;
}

function overviewRow(project, index) {
  const row = document.createElement('div');
  row.className = 'ov-row';
  row.dataset.id = project.id;
  row.style.setProperty('--ov-color', `var(${overviewColor(project, index)})`);
  row.innerHTML = String(html`
    <div class="ov-row__title">
      <span class="ov-row__dot"></span><span class="ov-row__name">${project.name}</span>
    </div>
    <span class="ov-row__phase">${overviewPhase(project)}</span>
    <span class="ov-row__percent">${project.percent}%</span>
    <div class="ov-row__meta">${overviewMeta(project)}</div>
  `);
  const bar = overviewBar(project);
  bar.className = 'ov-bar ov-row__bar';
  row.append(bar, overviewEnterButton(project, 'icon-button ov-row__enter'));
  return row;
}

function renderOverview() {
  el.overviewError.hidden = !state.overviewError;
  el.overviewErrorText.textContent = state.overviewError
    ? `${state.overviewError}${state.overviewProjects.length ? '；当前显示的是旧数据，可能已过期。' : ''}`
    : '';
  const projects = state.overviewProjects.filter((project) => (
    state.overviewStatus === 'all' || project.status === state.overviewStatus
  ));
  el.overviewCount.textContent = `${projects.length} 个项目`;
  el.overviewBody.replaceChildren();
  if (!projects.length) {
    const empty = document.createElement('p');
    empty.className = 'overview__empty';
    empty.textContent = state.overviewProjects.length ? '没有符合状态的项目' : '还没有项目，先新建一个吧。';
    el.overviewBody.append(empty);
    return;
  }
  const list = document.createElement('div');
  const isGrid = state.overviewView === 'grid';
  list.className = isGrid ? 'overview__grid' : 'overview__list';
  list.append(...projects.map(isGrid ? overviewCard : overviewRow));
  el.overviewBody.append(list);
}

function overviewDueText(value) {
  return value ? `${String(value).slice(0, 10)} 截止` : '无截止期';
}

function todayStamp() {
  const now = new Date();
  const pad = (number) => String(number).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

function overviewActiveRow(item) {
  const row = document.createElement('button');
  row.type = 'button';
  row.className = 'ov-active';
  row.dataset.id = item.id;
  row.dataset.project = item.project_id;
  row.dataset.type = item.type || '';
  const due = overviewDueText(item.end_at);
  if (item.end_at && String(item.end_at).slice(0, 10) < todayStamp()) row.dataset.overdue = 'true';
  row.innerHTML = String(html`
    <span class="ov-active__ref">${item.ref}</span>
    <span class="ov-active__body">
      <span class="ov-active__title">${item.title}</span>
      <span class="ov-active__meta">
        <span class="ov-active__project">${item.project_name}</span>
        <span class="ov-active__status">${icon('i-progress')}${item.status_label || '进行中'}</span>
      </span>
    </span>
    <span class="ov-active__due">${due}</span>
  `);
  row.setAttribute('aria-label', `${item.ref} ${item.title}，${item.project_name}，${due}`);
  return row;
}

function renderOverviewActive() {
  const items = state.overviewActive || [];
  el.overviewActiveCount.textContent = `${items.length} 条`;
  el.overviewActiveList.replaceChildren();
  if (!items.length) {
    const empty = document.createElement('p');
    empty.className = 'overview__empty';
    empty.textContent = '没有进行中的工单';
    el.overviewActiveList.append(empty);
    return;
  }
  el.overviewActiveList.append(...items.map(overviewActiveRow));
}

async function refreshOverview() {
  const result = await call('projects_overview', state.showArchived)
    .catch((error) => ({ ok: false, error: error.message || '总览加载失败' }));
  if (!result.ok) {
    // 失败留在总览页里：提示 + 重试，toast 只做回执
    state.overviewError = result.error || '总览加载失败';
    renderOverview();
    return;
  }
  state.overviewError = '';
  state.overviewProjects = result.projects || [];
  state.overviewActive = result.active_items || [];
  renderOverviewActive();
  renderOverview();
  refreshOverviewCodingTasks();
}

async function setView(view) {
  const next = view === 'overview' ? 'overview' : 'project';
  if (state.page !== 'settings' && state.view === next) return;
  state.page = 'items';
  state.view = next;
  closeMenu();
  renderPage();
  if (next === 'overview') await refreshOverview();
}

function enterFromOverview(projectId) {
  if (state.projects.some((project) => project.id === projectId)) selectProject(projectId);
}

async function enterOverviewItem(projectId, itemId, typeKey) {
  if (!state.projects.some((project) => project.id === projectId)) return;
  await selectProject(projectId);
  if (!itemId) return;
  if (typeKey && typeKey !== state.type && state.types.some((type) => type.key === typeKey)) {
    await setType(typeKey);
  }
  if (!state.items.some((item) => item.id === itemId)) {
    state.keyword = '';
    state.status = 'all';
    state.priority = 'all';
    state.iterationFilter = '';
    el.search.value = '';
    await reloadAndRender();
  }
  selectItem(itemId);
}

// ── 渲染：项目头部 ────────────────────────────────────────

function renderDistribution() {
  const statuses = state.statuses || [];
  el.distributionTrack.replaceChildren(
    ...statuses.map((entry) => {
      const count = state.overallStats[entry.key] || 0;
      const segment = document.createElement('span');
      segment.className = 'segment';
      segment.dataset.status = entry.key;
      segment.dataset.role = entry.role;
      segment.style.flexGrow = String(count);
      segment.hidden = count === 0;
      return segment;
    }),
  );
  el.distributionLegend.replaceChildren(
    ...statuses.map((entry) => {
      const count = state.overallStats[entry.key] || 0;
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'legend';
      button.dataset.status = entry.key;
      button.setAttribute('aria-pressed', String(state.status === entry.key));
      button.setAttribute('aria-label', `全部工单：${entry.label} ${count} 条，点击筛选`);
      button.innerHTML = String(
        html`<span class="legend__dot" data-role="${entry.role}"></span>${entry.label} <b>${count}</b>`,
      );
      button.addEventListener('click', guard(() => setStatusFilter(entry.key)));
      return button;
    }),
  );
}

/** 更新侧栏「总览」入口的选中态，并让项目列表的高亮只在项目视图下出现。 */
function renderViewNav() {
  const inOverview = state.page !== 'settings' && state.view === 'overview';
  if (el.openOverview) el.openOverview.setAttribute('aria-pressed', String(inOverview));
  const highlightProject = state.page !== 'settings' && state.view === 'project';
  Array.from(el.projectList.querySelectorAll('.project')).forEach((button) => {
    if (highlightProject && button.dataset.id === state.projectId) {
      button.setAttribute('aria-current', 'true');
    } else {
      button.removeAttribute('aria-current');
    }
  });
}

/** 项目工作区 / 总览页 / 设置页三选一。 */
function renderPage() {
  const inSettings = state.page === 'settings';
  const inOverview = !inSettings && state.view === 'overview';
  el.settingsPage.hidden = !inSettings;
  el.overviewPage.hidden = !inOverview;
  el.workspace.hidden = inSettings || inOverview || !state.projectId;
  el.blankProjects.hidden = inSettings || inOverview || Boolean(state.projects.length) || Boolean(state.projectsError);
  el.openSettings.setAttribute('aria-pressed', String(inSettings));
  renderViewNav();
  renderSection();
}

function renderHeader() {
  const project = currentProject();
  if (!project) return;
  el.projectTitle.textContent = project.name;
  el.projectStatus.textContent = PROJECT_STATUS_LABELS[project.status] || project.status;
  el.projectStatus.dataset.status = project.status;
  el.projectStatus.hidden = project.status === 'active'; // 进行中的项目不挂状态标签
  el.projectOverview.textContent = project.description || '';
  el.projectOverview.hidden = !project.description;
  el.openFolder.hidden = !project.path;
  const archived = project.status === 'archived';
  el.archiveLabel.textContent = archived ? '恢复' : '归档';
  el.archiveProject.setAttribute('aria-label', archived ? '恢复项目' : '归档项目');
  el.archiveProject.title = archived ? '把项目恢复为进行中' : '把项目收进“已归档”';
  renderDistribution();
}

// ── 渲染：类型标签页 ──────────────────────────────────────

let tabSignature = '';

function renderTabs() {
  const signature = state.types.map((type) => `${type.key}:${type.name}:${type.color || ''}`).join('|');
  if (signature !== tabSignature) {
    tabSignature = signature;
    el.typeTabs.replaceChildren(
      ...state.types.map((type) => {
        const tab = document.createElement('button');
        tab.type = 'button';
        tab.className = 'tab';
        tab.id = `tab-${type.key}`;
        tab.dataset.type = type.key;
        tab.setAttribute('role', 'tab');
        tab.setAttribute('aria-controls', 'item-pane');
        const count = document.createElement('span');
        count.className = 'tab__count';
        count.id = `tab-count-${type.key}`;
        tab.append(typeDot(type.key), document.createTextNode(type.name), count);
        return tab;
      }),
    );
  }
  Array.from(el.typeTabs.children).forEach((tab) => {
    const active = tab.dataset.type === state.type;
    tab.setAttribute('aria-selected', String(active));
    tab.tabIndex = active ? 0 : -1;
  });
  state.types.forEach((type) => {
    const count = $(`tab-count-${type.key}`);
    if (count) count.textContent = String(state.counts[type.key] || 0);
  });
}

/** 标签页上跟类型有关的文案：按钮、搜索框、列表与详情的无障碍标签。 */
function renderTypeText() {
  const name = typeName(state.type);
  el.newItemLabel.textContent = `新增${name}`;
  el.search.placeholder = `搜索${name}`;
  el.search.setAttribute('aria-label', `搜索${name}`);
  el.itemPane.setAttribute('aria-label', `${name}列表`);
  el.itemColumnTitle.textContent = name;
  el.detailPane.setAttribute('aria-label', `${name}详情`);
  el.deleteItem.setAttribute('aria-label', `删除这条${name}`);
  el.newItem.setAttribute('aria-label', `新增${name}`);
}

function renderPriorityFilter() {
  const entries = [{ value: 'all', label: '全部' }].concat(
    PRIORITIES.map((priority) => ({
      value: priority,
      label: PRIORITY_LABELS[priority],
      icon: PRIORITY_ICON[priority],
    })),
  );
  el.priorityFilter.querySelectorAll('button').forEach((button) => button.remove());
  entries.forEach((entry) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.value = entry.value;
    button.setAttribute('aria-pressed', String(state.priority === entry.value));
    if (entry.icon) button.append(icon(entry.icon));
    button.append(document.createTextNode(entry.label));
    button.addEventListener('click', guard(() => setPriorityFilter(entry.value)));
    el.priorityFilter.append(button);
  });
}

function renderIterationFilter() {
  const select = el.iterationFilter;
  const current = state.iterationFilter;
  select.replaceChildren();
  const all = document.createElement('option');
  all.value = '';
  all.textContent = '全部迭代';
  select.append(all);
  const none = document.createElement('option');
  none.value = 'none';
  none.textContent = '无归属';
  select.append(none);
  iterationList().forEach((it) => {
    const option = document.createElement('option');
    option.value = it.id;
    option.textContent = `${it.kind_label}｜${it.name}`;
    select.append(option);
  });
  select.value = current;
}

/** 列表 / 看板 / 日历切换：同一份筛选数据，三种视图。 */
function renderViewSwitch() {
  Array.from(el.viewSwitch.querySelectorAll('button')).forEach((button) => {
    button.setAttribute('aria-pressed', String(button.dataset.view === state.itemView));
  });
  el.itemPane.hidden = state.itemView !== 'list';
  el.itemBoard.hidden = state.itemView !== 'board';
  el.itemCalendar.hidden = state.itemView !== 'calendar';
}

// ── 渲染：日历 ────────────────────────────────────────────

// 一周从周一开始（中文习惯），展示顺序与 Date#getDay（周日=0）的换算见 firstWeekdayOffset
const CALENDAR_WEEKDAYS = ['一', '二', '三', '四', '五', '六', '日'];
const CALENDAR_MAX_EVENTS = 4; // 单个格子最多平铺的卡片数，超出折成「+N」
const CALENDAR_MAX_UNPLANNED = 6; // 未排期条带最多平铺的卡片数，其余折算成「…」提示
const CALENDAR_SPARSE_MAX = 5; // 当月排期工单不超过这个数时，月历收成紧凑网格并在下方补排期清单

function pad2(n) {
  return String(n).padStart(2, '0');
}

/** 某月第一天相对周一的位置：Date#getDay 里周日是 0，这里挪到下一位（周一=0 … 周日=6）。 */
function firstWeekdayOffset(year, month) {
  const day = new Date(year, month - 1, 1).getDay();
  return (day + 6) % 7;
}

function daysInMonth(year, month) {
  return new Date(year, month, 0).getDate();
}


/** 工单按「落点日期」分组：优先结束时间，没填就用开始时间；都没有的进「未排期」。 */
function calendarBuckets() {
  const byDay = new Map();
  const unscheduled = [];
  (state.items || []).forEach((item) => {
    const day = String(item.end_at || item.start_at || '').slice(0, 10);
    if (!day) {
      unscheduled.push(item);
      return;
    }
    if (!byDay.has(day)) byDay.set(day, []);
    byDay.get(day).push(item);
  });
  return { byDay, unscheduled };
}

function calendarEventButton(item) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'calendar__event';
  button.dataset.id = item.id;
  button.dataset.ref = item.ref;
  button.dataset.role = item.status_role || statusRole(item.status);
  button.setAttribute('aria-current', String(String(item.id) === String(state.selectedId)));
  button.title = `${item.ref} ${item.title}`;
  button.textContent = `${item.ref} ${item.title}`;
  button.addEventListener('click', () => selectItem(item.id));
  return button;
}

function renderCalendar() {
  renderViewSwitch();
  if (state.itemView !== 'calendar') return;

  // 星期表头（周一起）
  if (!el.calendarWeekhead.childElementCount) {
    el.calendarWeekhead.replaceChildren(
      ...CALENDAR_WEEKDAYS.map((label) => {
        const cell = document.createElement('span');
        cell.textContent = label;
        return cell;
      }),
    );
  }

  const { y, m } = state.calendarCursor;
  el.calendarTitle.textContent = `${y} 年 ${m} 月`;

  const { byDay, unscheduled } = calendarBuckets();
  const offset = firstWeekdayOffset(y, m);
  const total = daysInMonth(y, m);
  const today = todayStamp();
  const cells = [];
  const monthEvents = [];

  // 前导空格：属于上个月，用淡格子占位（不显示日期，只维持 7 列对齐）
  for (let i = 0; i < offset; i += 1) {
    const lead = document.createElement('div');
    lead.className = 'calendar__cell calendar__cell--muted';
    lead.setAttribute('aria-hidden', 'true');
    cells.push(lead);
  }

  for (let day = 1; day <= total; day += 1) {
    const date = `${y}-${pad2(m)}-${pad2(day)}`;
    const cell = document.createElement('div');
    cell.className = 'calendar__cell';
    cell.dataset.date = date;
    cell.setAttribute('role', 'gridcell');
    if (date === today) cell.dataset.today = 'true';

    const label = document.createElement('span');
    label.className = 'calendar__date';
    label.textContent = String(day);
    cell.append(label);

    const events = byDay.get(date) || [];
    if (events.length) {
      monthEvents.push({ date, events });
      // 有工单的日期抬起一层底色，空格子只留网格线
      cell.classList.add('calendar__cell--filled');
      const wrap = document.createElement('div');
      wrap.className = 'calendar__events';
      events.slice(0, CALENDAR_MAX_EVENTS).forEach((item) => wrap.append(calendarEventButton(item)));
      if (events.length > CALENDAR_MAX_EVENTS) {
        const more = document.createElement('span');
        more.className = 'calendar__more';
        more.textContent = `+${events.length - CALENDAR_MAX_EVENTS}`;
        wrap.append(more);
      }
      cell.append(wrap);
    }
    cells.push(cell);
  }

  // 尾部补齐到整周，让最后一行的边框对齐
  while (cells.length % 7 !== 0) {
    const tail = document.createElement('div');
    tail.className = 'calendar__cell calendar__cell--muted';
    tail.setAttribute('aria-hidden', 'true');
    cells.push(tail);
  }
  el.calendarGrid.replaceChildren(...cells);

  // 工单少的月份：月历收成紧凑网格，下方用排期清单补足可读性，避免整屏空网格
  const scheduledCount = monthEvents.reduce((sum, entry) => sum + entry.events.length, 0);
  const sparse = scheduledCount <= CALENDAR_SPARSE_MAX;
  el.calendarGrid.classList.toggle('calendar__grid--sparse', sparse);
  renderCalendarAgenda(sparse ? monthEvents : null, scheduledCount);

  // 未排期：既没有开始也没有结束时间的工单，单独列一条；数量多时只铺前几条，余下用「…」提示
  if (unscheduled.length) {
    el.calendarUnplanned.hidden = false;
    el.calendarUnplanned.dataset.total = String(unscheduled.length);
    const label = document.createElement('span');
    label.className = 'calendar__unplanned-label';
    label.textContent = `未排期 ${unscheduled.length}`;
    const shown = unscheduled.slice(0, CALENDAR_MAX_UNPLANNED);
    const nodes = [label, ...shown.map((item) => calendarEventButton(item))];
    const remain = unscheduled.length - shown.length;
    if (remain > 0) {
      const more = document.createElement('span');
      more.className = 'calendar__more calendar__more--unplanned';
      more.textContent = '…';
      more.title = `还有 ${remain} 条未排期`;
      more.setAttribute('role', 'note');
      more.dataset.remain = String(remain);
      nodes.push(more);
    }
    el.calendarUnplanned.replaceChildren(...nodes);
  } else {
    el.calendarUnplanned.hidden = true;
    el.calendarUnplanned.removeAttribute('data-total');
    el.calendarUnplanned.replaceChildren();
  }
}

function calendarAgendaRow(entry) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'calendar__agenda-item';
  button.dataset.id = entry.item.id;
  button.dataset.ref = entry.item.ref;
  button.dataset.role = entry.item.status_role || statusRole(entry.item.status);
  button.setAttribute('aria-current', String(String(entry.item.id) === String(state.selectedId)));
  button.title = `${entry.item.ref} ${entry.item.title}`;
  const date = document.createElement('span');
  date.className = 'calendar__agenda-date';
  date.textContent = entry.date.slice(5).replace('-', '/');
  const ref = document.createElement('span');
  ref.className = 'calendar__agenda-ref';
  ref.textContent = entry.item.ref;
  const title = document.createElement('span');
  title.className = 'calendar__agenda-name';
  title.textContent = entry.item.title;
  button.append(date, ref, title);
  button.addEventListener('click', () => selectItem(entry.item.id));
  return button;
}

/** 稀疏月份的排期清单：monthEvents 为 null 时收起（当月工单足够多，月历本身已经铺满）。 */
function renderCalendarAgenda(monthEvents, count) {
  if (!monthEvents) {
    el.calendarAgenda.hidden = true;
    el.calendarAgenda.replaceChildren();
    return;
  }
  el.calendarAgenda.hidden = false;
  const head = document.createElement('div');
  head.className = 'calendar__agenda-head';
  const heading = document.createElement('span');
  heading.className = 'calendar__agenda-heading';
  heading.textContent = '本月排期';
  const total = document.createElement('span');
  total.className = 'calendar__agenda-count';
  total.textContent = `${count} 条`;
  head.append(heading, total);

  if (!count) {
    const empty = document.createElement('div');
    empty.className = 'calendar__agenda-empty';
    empty.append(icon('i-calendar'));
    const copy = document.createElement('span');
    copy.className = 'calendar__agenda-empty-copy';
    const text = document.createElement('span');
    text.textContent = '这个月没有排期工单';
    const hint = document.createElement('span');
    hint.className = 'calendar__agenda-hint';
    hint.textContent = '工单按结束日期落格，翻到其它月份看看';
    copy.append(text, hint);
    empty.append(copy);
    el.calendarAgenda.replaceChildren(head, empty);
    return;
  }

  const list = document.createElement('div');
  list.className = 'calendar__agenda-list';
  monthEvents.forEach((entry) => {
    entry.events.forEach((item) => list.append(calendarAgendaRow({ date: entry.date, item })));
  });
  el.calendarAgenda.replaceChildren(head, list);
}

/** 只同步日历卡片的选中高亮，不重建 DOM：保留滚动位置。 */
function syncCalendarSelection() {
  if (state.itemView !== 'calendar') return;
  el.itemCalendar.querySelectorAll('.calendar__event, .calendar__agenda-item').forEach((button) => {
    button.setAttribute('aria-current', String(String(state.selectedId) === String(button.dataset.id)));
  });
}

function shiftCalendarMonth(delta) {
  const { y, m } = state.calendarCursor;
  const next = new Date(y, m - 1 + delta, 1);
  state.calendarCursor = { y: next.getFullYear(), m: next.getMonth() + 1 };
  renderCalendar();
}

function resetCalendarToday() {
  const now = new Date();
  state.calendarCursor = { y: now.getFullYear(), m: now.getMonth() + 1 };
  renderCalendar();
}

// 看板内正在拖拽的工单 id（同页面拖拽，dragend / drop 后清空）
let boardDragId = null;

function renderBoard() {
  renderViewSwitch();
  if (state.itemView !== 'board') return;
  el.itemBoard.replaceChildren(
    ...(state.statuses || []).map((entry) => {
      const status = entry.key;
      const column = document.createElement('div');
      column.className = 'board__column';
      column.dataset.status = status;
      column.dataset.role = entry.role;
      const head = document.createElement('h3');
      head.className = 'board__head';
      const label = document.createElement('span');
      label.textContent = entry.label;
      const count = document.createElement('span');
      count.className = 'board__count';
      const cards = state.items.filter((item) => item.status === status);
      count.textContent = String(cards.length);
      head.append(label, count);
      const body = document.createElement('div');
      body.className = 'board__cards';
      if (!cards.length) {
        const empty = document.createElement('p');
        empty.className = 'board__empty';
        empty.textContent = '（空）';
        body.append(empty);
      } else {
        cards.forEach((item) => {
          const card = document.createElement('button');
          card.type = 'button';
          card.className = 'board__card';
          card.dataset.id = item.id;
          card.draggable = true;
          card.title = `${item.ref} ${item.title}`;
          card.setAttribute('aria-current', String(String(item.id) === String(state.selectedId)));
          const ref = document.createElement('span');
          ref.className = 'board__card-ref';
          ref.append(typeDot(item.type), document.createTextNode(item.ref));
          const title = document.createElement('span');
          title.className = 'board__card-title';
          title.textContent = item.title;
          card.append(ref, title);
          card.addEventListener('click', () => selectItem(item.id));
          // 键盘移列：Alt+←/→ 把卡片移到前一列 / 后一列（拖拽的键盘等价操作）
          card.addEventListener('keydown', (event) => {
            if (!event.altKey || (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight')) return;
            event.preventDefault();
            const statuses = state.statuses || [];
            const index = statuses.findIndex((entry) => entry.key === item.status);
            const target = statuses[index + (event.key === 'ArrowLeft' ? -1 : 1)];
            if (!target) return;
            changeStatus(item.id, target.key).then(() => {
              const moved = el.itemBoard.querySelector(`.board__card[data-id="${item.id}"]`);
              if (moved) moved.focus();
            });
          });
          card.addEventListener('dragstart', (event) => {
            boardDragId = item.id;
            card.classList.add('board__card--dragging');
            if (event.dataTransfer) {
              event.dataTransfer.effectAllowed = 'move';
              event.dataTransfer.setData('text/plain', item.id);
            }
          });
          card.addEventListener('dragend', () => {
            boardDragId = null;
            card.classList.remove('board__card--dragging');
            el.itemBoard
              .querySelectorAll('.board__column--drop')
              .forEach((column) => column.classList.remove('board__column--drop'));
          });
          body.append(card);
        });
      }
      column.addEventListener('dragover', (event) => {
        event.preventDefault();
        column.classList.add('board__column--drop');
        if (event.dataTransfer) event.dataTransfer.dropEffect = 'move';
      });
      column.addEventListener('dragleave', (event) => {
        if (!column.contains(event.relatedTarget)) column.classList.remove('board__column--drop');
      });
      column.addEventListener('drop', (event) => {
        event.preventDefault();
        column.classList.remove('board__column--drop');
        const itemId = boardDragId
          || (event.dataTransfer ? event.dataTransfer.getData('text/plain') : '');
        boardDragId = null;
        if (itemId) changeStatus(itemId, status);
      });
      column.append(head, body);
      return column;
    }),
  );
}

/** 只同步看板卡片的选中高亮，不重建 DOM：保留滚动位置与焦点。 */
function syncBoardSelection() {
  if (state.itemView !== 'board') return;
  el.itemBoard.querySelectorAll('.board__card').forEach((card) => {
    card.setAttribute('aria-current', String(String(state.selectedId) === card.dataset.id));
  });
}

// ── 渲染：列表 ────────────────────────────────────────────

function renderList() {
  const hasItems = state.items.length > 0;
  // 结果计数直接挂在「工单」列表头：「需求 · 12」，不占工具栏宽度
  const typeLabel = typeName(state.type);
  el.itemColumnTitle.textContent = hasItems ? `${typeLabel} · ${state.items.length}` : typeLabel;
  const showSkeleton = state.itemsLoading && !hasItems && Boolean(state.projectId) && !state.itemsError;
  el.itemTable.hidden = !hasItems && !showSkeleton;
  el.itemsError.hidden = !state.itemsError;
  el.itemsErrorText.textContent = state.itemsError
    ? `${state.itemsError}${hasItems ? '；当前显示的是旧数据，可能已过期。' : ''}`
    : '';
  el.blankItems.hidden = hasItems || showSkeleton || !state.projectId || Boolean(state.itemsError);
  if (!state.projectId) return;
  if (showSkeleton) {
    // 骨架行：形状和行高与真实行一致，纯装饰，读屏软件跳过
    el.itemRows.replaceChildren(
      ...[88, 74, 82, 66].map((width) => {
        const row = document.createElement('tr');
        row.className = 'skeleton-row';
        row.setAttribute('aria-hidden', 'true');
        const cell = document.createElement('td');
        cell.colSpan = 6;
        const bar = document.createElement('span');
        bar.className = 'skeleton-bar';
        bar.style.width = `${width}%`;
        cell.append(bar);
        row.append(cell);
        return row;
      }),
    );
    return;
  }

  const filtered = hasFilters();
  const text = typeText(state.type);
  el.blankTitle.textContent = filtered ? '没有符合条件的工单' : `还没有${typeName(state.type)}`;
  el.blankText.textContent = filtered ? '换个状态、优先级或关键字再试试。' : text.blank;
  el.blankAction.textContent = filtered ? '清除筛选' : `新建${typeName(state.type)}`;
  el.blankAction.hidden = filtered ? false : !state.project;

  el.itemRows.replaceChildren(
    ...state.items.map((item) => {
      const row = document.createElement('tr');
      row.className = 'item';
      row.dataset.id = item.id;
      row.dataset.status = item.status;
      row.dataset.role = statusRole(item.status);
      row.setAttribute('aria-current', String(item.id === state.selectedId));
      row.tabIndex = item.id === state.selectedId ? 0 : -1;
      const moreActions = toolbarMoreItems(item);
      const moreCell = moreActions.length
        ? html`<button type="button" class="button button--tiny button--ghost item__more"
            aria-haspopup="menu" aria-expanded="false" aria-label="更多" title="更多"
            ><svg class="icon" aria-hidden="true"><use href="#i-more"></use></svg></button>`
        : '';
      row.innerHTML = String(
        html`<td class="item__ref">${item.ref}</td>
          <td>
            <span class="item__title"
              >${icon(PRIORITY_ICON[item.priority] || 'i-medium', 'icon item__priority')}<span class="item__text">${item.title}</span></span
            >
          </td>
          <td>
            <span class="status" data-status="${item.status}" data-role="${statusRole(item.status)}"
              >${icon(statusIcon(item.status))}${statusLabel(item.status)}</span
            >
          </td>
          <td class="time">${formatDate(item.start_at)}</td>
          <td class="time">${formatDate(item.end_at)}</td>
          <td class="item__more-cell">${moreCell}</td>`,
      );
      const refCell = row.querySelector('.item__ref');
      if (refCell) refCell.insertBefore(typeDot(item.type), refCell.firstChild);
      return row;
    }),
  );

  if (state.freshId) {
    const row = el.itemRows.querySelector(`tr[data-id="${state.freshId}"]`);
    if (row) row.dataset.fresh = 'true';
  }
}

/** 今年的日期只显示“12-20”，其它年份显示完整日期；空值留白。 */
function formatDate(value) {
  if (!value) return '';
  const year = String(new Date().getFullYear());
  return value.startsWith(`${year}-`) ? value.slice(5) : value;
}

// ── 渲染：详情 ────────────────────────────────────────────

let copiedRef = null;

/** 工单列表每行「更多」菜单里的动作，按该行工单的状态和 Todoist 配置决定。 */
function toolbarMoreItems(item) {
  if (!item) return [];
  const items = [];
  const role = statusRole(item.status);
  if (role === 'todo') {
    const target = statusTarget('in_progress');
    if (target) {
      items.push({
        label: '开始',
        icon: 'i-progress',
        onSelect: () => guard(changeStatus)(item.id, target),
      });
    }
  } else if (role === 'in_progress') {
    const target = statusTarget('done');
    if (target) {
      items.push({
        label: '完成',
        icon: 'i-done',
        onSelect: () => guard(changeStatus)(item.id, target),
      });
    }
  }
  if (state.todoist.hasToken) {
    items.push({
      label: todoistLinked(item) ? '更新 Todoist' : '推到 Todoist',
      icon: 'i-layers',
      onSelect: () => guard(pushTodoistItem)(item),
    });
  }
  items.push({
    label: '自动 vibe coding',
    icon: 'i-spark',
    onSelect: () => guard(openVibeDialog)(item.id),
  });
  return items;
}


function renderDetail() {
  const item = currentItem();
  el.detailPlaceholder.hidden = Boolean(item);
  el.detailBody.hidden = !item;
  if (!item) {
    closeMenu();
    return;
  }
  const text = typeText(item.type);
  el.detailRef.textContent = item.ref;
  el.detailTitle.textContent = item.title;
  el.detailDescTitle.textContent = text.detail;
  el.detailDesc.textContent = item.description || '未填写';
  el.detailDesc.dataset.empty = item.description ? 'false' : 'true';
  el.detailOutcomeTitle.textContent = text.extra;

  const lines = String(item.outcome || '')
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);
  if (lines.length) {
    el.detailOutcome.replaceChildren(
      ...lines.map((line) => {
        const node = document.createElement('li');
        node.textContent = line;
        return node;
      }),
    );
  } else {
    const node = document.createElement('li');
    node.className = 'is-empty';
    node.textContent = text.extraEmpty;
    el.detailOutcome.replaceChildren(node);
  }

  el.detailMeta.replaceChildren();
  const addMeta = (content) => {
    const span = document.createElement('span');
    span.textContent = content;
    el.detailMeta.append(span);
  };
  const typeMeta = document.createElement('span');
  typeMeta.className = 'detail__type';
  typeMeta.append(typeDot(item.type), document.createTextNode(item.type_name || typeName(item.type)));
  el.detailMeta.append(typeMeta);
  addMeta(`优先级 ${item.priority_label || PRIORITY_LABELS[item.priority] || item.priority}`);
  if (item.start_at || item.end_at) {
    addMeta(`${item.start_at || '未定'} → ${item.end_at || '未定'}`);
  }
  addMeta(`更新于 ${item.updated_at}`);
  if (todoistLinked(item)) addMeta('Todoist 已同步');

  el.detailStatusIcon.setAttribute('href', `#${statusIcon(item.status)}`);
  el.detailStatusLabel.textContent = statusLabel(item.status);
  el.statusButton.dataset.status = item.status;
  el.statusButton.dataset.role = statusRole(item.status);
  el.statusButton.setAttribute('aria-label', `状态：${statusLabel(item.status)}，点击修改`);


  if (copiedRef !== item.id) {
    el.copyLabel.textContent = '管理 AI 提示词';
    el.copyIcon.setAttribute('href', '#i-spark');
  }
  refreshClosure();
  refreshPlanning();
  refreshLinks();
  refreshActivities();
  refreshItemCodingTasks();
  refreshItemZentaoSource(item.id);
}

// ── 渲染：规划与关系 / 活动流（P1） ─────────────────────────

/** 当前项目名下的迭代。state.iterations 里可能还留着上一个项目的那份，项目对不上就当空。 */
function iterationList() {
  return state.iterationsProjectId === state.projectId ? state.iterations : [];
}

/** 项目变了：迭代列表、迭代归属标记与迭代筛选一起作废（重新加载交给 refreshIterations）。 */
function resetIterationState() {
  state.iterations = [];
  state.iterationsProjectId = '';
  state.iterationFilter = '';
}

/** 迭代（时间盒）列表按项目隔离：切项目、进出详情、打开管理对话框都走这里。
 *  用 projectId 认领结果，慢请求回来时项目已经切走就丢弃，
 *  免得把上一个项目的迭代写回 state（下拉里就会出现别的项目的迭代）。 */
async function refreshIterations() {
  const projectId = state.projectId;
  const result = await call('list_iterations', projectId);
  if (state.projectId !== projectId) return false;
  state.iterations = result.ok ? result.iterations : [];
  state.iterationsProjectId = projectId;
  if (
    state.iterationFilter &&
    state.iterationFilter !== 'none' &&
    !state.iterations.some((it) => it.id === state.iterationFilter)
  ) {
    state.iterationFilter = '';
  }
  renderIterationFilter();
  return true;
}

async function refreshPlanning() {
  const item = currentItem();
  if (!item) return;
  await refreshIterations();
  renderPlanning();
}

function renderPlanning() {
  const item = currentItem();
  if (!item) return;
  const iteration = iterationList().find((it) => it.id === item.iteration_id) || null;
  const parent = item.parent_id ? findItem(item.parent_id) : null;
  const parts = [];
  parts.push(`时间盒：${iteration ? `${iteration.kind_label}｜${iteration.name}` : '无'}`);
  parts.push(`父级：${parent ? `${parent.ref} ${parent.title}` : '无'}`);
  el.detailPlanning.textContent = parts.join(' · ');
}

async function refreshLinks() {
  const item = currentItem();
  if (!item) {
    state.itemLinks = { outgoing: [], incoming: [] };
    renderLinks();
    return;
  }
  const result = await call('list_item_links', item.id);
  state.itemLinks = result.ok
    ? { outgoing: result.outgoing, incoming: result.incoming }
    : { outgoing: [], incoming: [] };
  renderLinks();
}

function renderLinks() {
  const entries = [];
  state.itemLinks.outgoing.forEach((link) => {
    entries.push({ id: link.id, text: `${link.relation_label} → ${link.to_ref} ${link.to_title}` });
  });
  state.itemLinks.incoming.forEach((link) => {
    entries.push({ id: link.id, text: `${link.from_ref} ${link.from_title} → ${link.relation_label}` });
  });
  if (!entries.length) {
    const li = document.createElement('li');
    li.className = 'chip chip--empty';
    li.textContent = '暂无关系';
    el.detailLinks.replaceChildren(li);
    return;
  }
  el.detailLinks.replaceChildren(
    ...entries.map((entry) => {
      const li = document.createElement('li');
      li.className = 'chip';
      const text = document.createElement('span');
      text.textContent = entry.text;
      li.append(text);
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'chip__remove';
      remove.setAttribute('aria-label', '解除关系');
      remove.textContent = '×';
      remove.addEventListener('click', () => guard(deleteLink)(entry.id));
      li.append(remove);
      return li;
    }),
  );
}

async function refreshActivities() {
  const item = currentItem();
  if (!item) {
    state.itemActivities = [];
    renderActivities();
    return;
  }
  const result = await call('list_activities', item.id);
  state.itemActivities = result.ok ? result.activities : [];
  renderActivities();
}

function renderActivities() {
  const count = state.itemActivities.length;
  el.detailActivityCount.textContent = String(count);
  el.detailActivityCountSr.textContent = count ? `，共 ${count} 条变更记录` : '，暂无变更记录';
  if (!count) {
    const li = document.createElement('li');
    li.className = 'chip chip--empty';
    li.textContent = '暂无变更';
    el.detailActivities.replaceChildren(li);
    return;
  }
  el.detailActivities.replaceChildren(
    ...state.itemActivities.map((entry) => {
      const li = document.createElement('li');
      const time = document.createElement('span');
      time.className = 'run-time';
      time.textContent = entry.created_at;
      const field = document.createElement('span');
      field.className = 'activity-field';
      field.textContent = entry.field_label;
      const diff = document.createElement('span');
      diff.className = 'activity-diff';
      diff.textContent = `${entry.before || '空'} → ${entry.after || '空'}`;
      li.append(time, field, diff);
      return li;
    }),
  );
}

// ── 交互：迭代 / 规划 / 依赖关系（P1） ──────────────────────

async function openIterationDialog() {
  await refreshIterations();
  cancelIterationEdit();
  renderIterationRows();
  openDialog(el.iterationDialog);
  el.iterationName.focus();
}

function startEditIteration(iterationId) {
  const it = iterationList().find((entry) => entry.id === iterationId);
  if (!it) return;
  state.iterationEditingId = iterationId;
  el.iterationName.value = it.name;
  el.iterationKind.value = it.kind;
  el.iterationStart.value = it.start_at || '';
  el.iterationEnd.value = it.end_at || '';
  el.iterationDescription.value = it.description || '';
  el.iterationSubmit.textContent = '保存修改';
  el.iterationCancelEdit.hidden = false;
  el.iterationName.focus();
}

function cancelIterationEdit() {
  state.iterationEditingId = null;
  el.iterationForm.reset();
  el.iterationSubmit.textContent = '新建时间盒';
  el.iterationCancelEdit.hidden = true;
}

function renderIterationRows() {
  if (!iterationList().length) {
    const li = document.createElement('li');
    li.className = 'pick-empty';
    li.textContent = '还没有时间盒，下面新建一个。';
    el.iterationRows.replaceChildren(li);
    return;
  }
  el.iterationRows.replaceChildren(
    ...iterationList().map((it) => {
      const li = document.createElement('li');
      const text = document.createElement('span');
      const head = `${it.kind_label}｜${it.name}` + (it.start_at ? `（${it.start_at} → ${it.end_at || '未定'}）` : '');
      text.textContent = it.description ? `${head} · ${it.description}` : head;
      const edit = document.createElement('button');
      edit.type = 'button';
      edit.className = 'button button--tiny button--ghost';
      edit.setAttribute('data-edit-iteration', it.id);
      edit.textContent = '编辑';
      edit.addEventListener('click', () => guard(startEditIteration)(it.id));
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'chip__remove';
      remove.setAttribute('aria-label', `删除 ${it.name}`);
      remove.textContent = '×';
      remove.addEventListener('click', () => guard(deleteIteration)(it.id, it.name));
      li.append(text, edit, remove);
      return li;
    }),
  );
}

async function deleteIteration(iterationId, name) {
  const ok = await confirmDialog({
    title: '删除时间盒',
    message: `确定删除「${name}」吗？里面的工单会保留，只是不再归属任何时间盒。`,
    okLabel: '删除',
  });
  if (!ok) return;
  const result = await call('delete_iteration', iterationId);
  if (!result.ok) {
    toast(result.error || '删除失败', 'error');
    return;
  }
  toast('已删除时间盒');
  await openIterationDialog();
  renderPlanning();
  await reloadAndRender();
}

// ── 自动 vibe coding ──────────────────────────────────────

/** 打开「自动 vibe coding」对话框：检测本机工具、预填提示词，并前置检查该工单是否有活跃任务。 */
async function openVibeDialog(itemId) {
  const item = findItem(itemId) || currentItem();
  if (!item) return;
  state.vibeItemId = item.id;
  el.vibeContext.textContent = `${item.ref} ${item.title}`;
  // 顺带把当前的全局并发上限写在提示里（用户改过设置后这里会跟着变）
  el.vibeHint.textContent =
    '选一个本机已安装的 AI 开发工具，确认后在后台启动开发；可打开执行弹窗交互，'
    + `最小化后到后台任务列表随时查看。同一个工单同时只允许一个执行中的任务；`
    + `当前全局并发上限 ${codingMaxRunning()} 个（设置页可改）。`;
  el.vibePrompt.value = '';
  state.vibeToolsExpanded = false;
  state.vibeTemplateId = '';
  state.vibeTemplateSeq = (state.vibeTemplateSeq || 0) + 1;
  el.vibeToolsToggle.hidden = true;
  el.vibeTermsSearch.value = '';
  el.vibeTermsCategory.value = 'all';
  showVibeError('');
  renderVibeActiveTask(null);
  loadVibeTermsAndRender();
  const loading = document.createElement('li');
  loading.className = 'pick-empty';
  loading.textContent = '正在检测本机的 AI 开发工具…';
  el.vibeTools.replaceChildren(loading);
  const seq = (state.vibeToolsSeq += 1);
  state.vibeToolsLoading = true;
  el.vibeRefreshTools.disabled = true;
  openDialog(el.vibeDialog);
  const [toolsResult, promptResult, , tasksResult] = await Promise.all([
    call('list_coding_tools'),
    call('preview_item_prompt', item.id),
    loadPromptTemplates(item.project_id),
    call('list_coding_tasks', item.id, '', true, 5),
  ]);
  if (state.vibeToolsSeq !== seq) return;
  state.vibeToolsLoading = false;
  el.vibeRefreshTools.disabled = false;
  if (state.vibeItemId !== item.id || !el.vibeDialog.open) return;
  state.vibeTools = toolsResult.ok ? toolsResult.tools : [];
  el.vibePrompt.value = promptResult.ok ? promptResult.content : '';
  buildVibeTemplateOptions(item);
  renderVibeTools(state.vibeTools);
  const active = tasksResult.ok
    ? (tasksResult.tasks || []).find((task) => task.active)
    : null;
  renderVibeActiveTask(active);
}

/** 工单已有活跃任务时，把提交按钮换成「查看执行中任务」并禁用本次启动参数。 */
function renderVibeActiveTask(task) {
  state.vibeActiveTask = task && task.active ? task : null;
  const active = state.vibeActiveTask;
  el.vibeActive.hidden = !active;
  el.vibeStart.textContent = active ? '查看执行中任务' : '开始开发';
  for (const container of [el.vibeTools, el.vibeTemplate]) {
    container.querySelectorAll('input, select, textarea').forEach((field) => {
      field.disabled = Boolean(active);
    });
  }
  el.vibePrompt.disabled = Boolean(active);
  el.vibeTemplate.querySelectorAll('.vibe-template-card').forEach((card) => {
    card.classList.toggle('is-disabled', Boolean(active));
  });
  syncVibeTermsDisabled();
  if (active) {
    const where = active.status === 'queued' && active.queue_position
      ? `（排队第 ${active.queue_position} 位）`
      : '';
    el.vibeActive.textContent =
      `该工单已有执行中的任务${where}，同一工单不允许并行；点「查看执行中任务」直接打开执行弹窗。`;
  } else {
    el.vibeActive.textContent = '';
  }
}

/** vibe 对话框的模板卡片列表：列出项目提示词池；选中工单已选的，否则按类型默认。 */
function buildVibeTemplateOptions(item) {
  const templates = state.promptTemplates || [];
  if (!templates.length) {
    state.vibeTemplateId = '';
    el.vibeTemplate.dataset.value = '';
    const empty = document.createElement('p');
    empty.className = 'vibe-templates__empty';
    empty.textContent = '（没有可用提示词）';
    el.vibeTemplate.replaceChildren(empty);
    return;
  }
  const preferred = item.prompt_template_id || defaultPromptTemplateId(item.type);
  const activeId = templates.some((t) => t.id === preferred) ? preferred : templates[0].id;
  state.vibeTemplateId = activeId;
  el.vibeTemplate.dataset.value = activeId;
  el.vibeTemplate.replaceChildren(...templates.map((template) => {
    const label = document.createElement('label');
    label.className = 'vibe-template-card' + (template.id === activeId ? ' is-selected' : '');
    label.dataset.templateId = template.id;
    const radio = document.createElement('input');
    radio.type = 'radio';
    radio.name = 'vibe-template';
    radio.value = template.id;
    radio.checked = template.id === activeId;
    const body = document.createElement('span');
    body.className = 'vibe-template-card__body';
    const name = document.createElement('span');
    name.className = 'vibe-template-card__name';
    name.textContent = template.name;
    const meta = document.createElement('span');
    meta.className = 'vibe-template-card__meta';
    meta.textContent = template.builtin ? '内置模板' : '自定义模板';
    body.append(name, meta);
    label.append(radio, body);
    return label;
  }));
}

function selectedVibeTemplateId() {
  const radio = el.vibeTemplate.querySelector('input[name="vibe-template"]:checked');
  return radio ? radio.value : '';
}

function syncVibeTemplateSelectionState() {
  const activeId = selectedVibeTemplateId();
  state.vibeTemplateId = activeId;
  el.vibeTemplate.dataset.value = activeId;
  el.vibeTemplate.querySelectorAll('.vibe-template-card').forEach((card) => {
    card.classList.toggle('is-selected', card.dataset.templateId === activeId);
  });
}

/** 切换模板卡片：用该模板正文重新渲染提示词填进中间编辑框（不回写模板、不回写工单）。 */
async function onVibeTemplateChange() {
  const itemId = state.vibeItemId;
  if (!itemId) return;
  const templateId = selectedVibeTemplateId();
  syncVibeTemplateSelectionState();
  const template = (state.promptTemplates || []).find((t) => t.id === templateId);
  if (!template) return;
  const seq = (state.vibeTemplateSeq = (state.vibeTemplateSeq || 0) + 1);
  const result = await call('preview_item_prompt', itemId, template.content);
  if (seq !== state.vibeTemplateSeq || itemId !== state.vibeItemId) return;
  if (result.ok) el.vibePrompt.value = result.content;
  else showVibeError(result.error || '提示词渲染失败');
}


// ── vibe 对话框右侧：术语选词器 ─────────────────────────────
// 词库来自同源静态文件 assets/vibe-terms.json；只在内存里缓存，不写数据库。

function buildVibeTermsIndex(data) {
  const categories = [];
  const subcats = new Map();
  const crossRefs = {};
  let total = 0;
  for (const category of (data && data.categories) || []) {
    const children = [];
    for (const child of category.children || []) {
      const terms = (child.terms || [])
        .map((entry) => ({ term: String(entry.term || '').trim(), zh: String(entry.zh || '').trim() }))
        .filter((entry) => entry.term);
      const sub = { id: child.id, name: child.name, terms };
      children.push(sub);
      subcats.set(sub.id, sub);
      total += terms.length;
    }
    categories.push({ id: category.id, name: category.name, children });
  }
  for (const [key, ids] of Object.entries((data && data.crossRefs) || {})) {
    const valid = (Array.isArray(ids) ? ids : []).filter((id) => subcats.has(id));
    if (valid.length) crossRefs[key.toLowerCase()] = valid;
  }
  return { categories, subcats, crossRefs, total };
}

function ensureVibeTerms() {
  if (state.vibeTermsIndex) return Promise.resolve(state.vibeTermsIndex);
  if (state.vibeTermsLoading) return state.vibeTermsLoading;
  state.vibeTermsLoading = fetch('assets/vibe-terms.json')
    .then((response) => {
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      return response.json();
    })
    .then((data) => {
      const index = buildVibeTermsIndex(data);
      state.vibeTermsIndex = index;
      state.vibeTermsLoading = null;
      populateVibeTermCategories(index);
      if (el.vibeDialog.open) renderVibeTerms();
      return index;
    })
    .catch((error) => {
      state.vibeTermsLoading = null;
      if (el.vibeDialog.open) renderVibeTermsError();
      throw error;
    });
  return state.vibeTermsLoading;
}

function loadVibeTermsAndRender() {
  if (state.vibeTermsIndex) {
    renderVibeTerms();
    return;
  }
  ensureVibeTerms().catch(() => {});
}

function populateVibeTermCategories(index) {
  const current = el.vibeTermsCategory.value || 'all';
  const options = [new Option(`全部领域（${index.total}）`, 'all')];
  for (const category of index.categories) {
    const count = category.children.reduce((sum, sub) => sum + sub.terms.length, 0);
    options.push(new Option(`${category.id} ${category.name}（${count}）`, category.id));
  }
  el.vibeTermsCategory.replaceChildren(...options);
  el.vibeTermsCategory.value = options.some((option) => option.value === current) ? current : 'all';
}

function vibeTermButton(entry) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'vibe-term';
  button.dataset.term = entry.term;
  button.title = `${entry.term}：${entry.zh}`;
  const en = document.createElement('span');
  en.className = 'vibe-term__en';
  en.textContent = entry.term;
  const zh = document.createElement('span');
  zh.className = 'vibe-term__zh';
  zh.textContent = entry.zh;
  button.append(en, zh);
  return button;
}

function vibeTermsGroup(group) {
  const wrap = document.createElement('div');
  wrap.className = 'vibe-terms__group';
  if (group.related) wrap.classList.add('vibe-terms__group--related');
  const title = document.createElement('div');
  title.className = 'vibe-terms__group-title';
  title.textContent = group.title;
  wrap.append(title);
  for (const entry of group.terms) wrap.append(vibeTermButton(entry));
  return wrap;
}

function renderVibeTerms() {
  const index = state.vibeTermsIndex;
  if (!index) return;
  const query = (el.vibeTermsSearch.value || '').trim().toLowerCase();
  const categoryId = el.vibeTermsCategory.value || 'all';
  const category = index.categories.find((item) => item.id === categoryId);
  const subcats = category ? category.children : index.categories.flatMap((item) => item.children);
  const groups = [];
  let matchCount = 0;
  for (const sub of subcats) {
    const terms = query
      ? sub.terms.filter((entry) => entry.term.toLowerCase().includes(query) || entry.zh.toLowerCase().includes(query))
      : sub.terms;
    if (!terms.length) continue;
    groups.push({ title: `${sub.id} ${sub.name}`, terms });
    matchCount += terms.length;
  }

  // 交叉引用：搜索命中的术语在 crossRefs 里有相关领域时，把这些领域的词附在末尾
  const related = [];
  if (query) {
    const seen = new Set(groups.map((group) => group.title));
    const targets = new Set();
    for (const group of groups) {
      for (const entry of group.terms) {
        for (const id of index.crossRefs[entry.term.toLowerCase()] || []) targets.add(id);
      }
    }
    for (const [key, ids] of Object.entries(index.crossRefs)) {
      if (key.includes(query) || query.includes(key)) ids.forEach((id) => targets.add(id));
    }
    for (const id of targets) {
      const sub = index.subcats.get(id);
      if (!sub) continue;
      const title = `${sub.id} ${sub.name}`;
      if (seen.has(title)) continue;
      seen.add(title);
      related.push({ title: `相关领域 · ${title}`, terms: sub.terms, related: true });
    }
  }

  el.vibeTermsCount.textContent = query || categoryId !== 'all'
    ? `匹配 ${matchCount} 词`
    : `共 ${index.total} 词`;
  if (!groups.length && !related.length) {
    const empty = document.createElement('p');
    empty.className = 'vibe-terms__empty';
    empty.textContent = query
      ? `没有找到包含「${el.vibeTermsSearch.value.trim()}」的术语。`
      : '这个领域下没有术语。';
    el.vibeTermsList.replaceChildren(empty);
    return;
  }
  el.vibeTermsList.replaceChildren(...[...groups, ...related].map(vibeTermsGroup));
  syncVibeTermsDisabled();
}

function renderVibeTermsError() {
  el.vibeTermsCount.textContent = '';
  const box = document.createElement('div');
  box.className = 'vibe-terms__empty';
  const text = document.createElement('span');
  text.textContent = '词库加载失败。';
  const retry = document.createElement('button');
  retry.type = 'button';
  retry.className = 'button button--tiny';
  retry.textContent = '重试';
  retry.addEventListener('click', loadVibeTermsAndRender);
  box.append(text, retry);
  el.vibeTermsList.replaceChildren(box);
}

function syncVibeTermsDisabled() {
  const disabled = Boolean(state.vibeActiveTask);
  if (el.vibeTermsSearch) el.vibeTermsSearch.disabled = disabled;
  if (el.vibeTermsCategory) el.vibeTermsCategory.disabled = disabled;
  el.vibeTermsList.querySelectorAll('.vibe-term').forEach((button) => {
    button.disabled = disabled;
  });
}

/** 把选中的术语插到提示词光标处，按前后文自动补空格。 */
function insertVibeTerm(term) {
  const area = el.vibePrompt;
  if (!term || area.disabled) return;
  const start = area.selectionStart == null ? area.value.length : area.selectionStart;
  const end = area.selectionEnd == null ? area.value.length : area.selectionEnd;
  const before = area.value.slice(0, start);
  const after = area.value.slice(end);
  const lead = before && !/[\s(（\[`]$/.test(before) ? ' ' : '';
  const trail = after && !/^[\s),.。，；;:：\]]/.test(after) ? ' ' : '';
  const inserted = `${lead}${term}${trail}`;
  area.value = before + inserted + after;
  const caret = start + inserted.length;
  area.focus();
  area.setSelectionRange(caret, caret);
}

function renderVibeTools(tools, preferredKey = '') {
  // 只列出本机已安装的工具，没装的直接不显示，免得列表里一堆点不动的「未安装」
  const list = (tools || []).filter((tool) => tool.installed);
  if (!list.length) {
    const empty = document.createElement('li');
    empty.className = 'pick-empty';
    empty.textContent = '没有检测到可用的 AI 开发工具，先安装一个（如 opencode）再试。';
    el.vibeTools.replaceChildren(empty);
    syncVibeToolSelectionState();
    return;
  }
  el.vibeTools.replaceChildren(
    ...list.map((tool) => {
      const li = document.createElement('li');
      li.className = 'vibe-tool-item';
      const label = document.createElement('label');
      label.className = 'vibe-tool';
      const radio = document.createElement('input');
      radio.type = 'radio';
      radio.name = 'vibe-tool';
      radio.value = tool.key;
      radio.disabled = !tool.installed;
      const name = document.createElement('span');
      name.className = 'vibe-tool__name';
      name.textContent = tool.name;
      const meta = document.createElement('span');
      meta.className = 'pick-meta';
      meta.textContent = tool.version || tool.path || '已安装';
      label.append(radio, name, meta);
      li.append(label);
      return li;
    }),
  );
  const target = preferredKey
    ? list.find((tool) => tool.key === preferredKey)
    : null;
  const selected = target || list.find((tool) => tool.installed);
  if (selected) {
    const radio = el.vibeTools.querySelector(`input[value="${selected.key}"]`);
    if (radio) radio.checked = true;
  }
  syncVibeToolSelectionState();
}

/** 同步工具行选中态与收起/展开（收起态隐藏未选项），以及底部箭头按钮的文案和方向。 */
function syncVibeToolSelectionState() {
  const items = Array.from(el.vibeTools.querySelectorAll('li.vibe-tool-item'));
  const hasSelected = items.some((li) => {
    const radio = li.querySelector('input[type="radio"]');
    return Boolean(radio && radio.checked);
  });
  for (const li of items) {
    const radio = li.querySelector('input[type="radio"]');
    const checked = Boolean(radio && radio.checked);
    li.classList.toggle('is-selected', checked);
    li.classList.toggle('is-hidden', !state.vibeToolsExpanded && hasSelected && !checked);
  }
  const toggle = el.vibeToolsToggle;
  toggle.hidden = items.length < 2;
  toggle.classList.toggle('is-expanded', Boolean(state.vibeToolsExpanded));
  toggle.setAttribute('aria-expanded', state.vibeToolsExpanded ? 'true' : 'false');
  const label = toggle.querySelector('.button__label');
  if (label) label.textContent = state.vibeToolsExpanded ? '收起其他工具' : '展开全部工具';
}

function toggleVibeToolsExpanded() {
  state.vibeToolsExpanded = !state.vibeToolsExpanded;
  syncVibeToolSelectionState();
}

/** 用户点「刷新」时强制后端重新扫描本机 AI 工具，并保留当前选中的工具（如果仍然可用）。 */
async function refreshVibeTools() {
  if (state.vibeToolsLoading || !state.vibeItemId) return;
  const itemId = state.vibeItemId;
  const previousTools = state.vibeTools || [];
  const previousKey = selectedVibeTool();
  const seq = (state.vibeToolsSeq += 1);
  state.vibeToolsLoading = true;
  el.vibeRefreshTools.disabled = true;
  showVibeError('');
  const loading = document.createElement('li');
  loading.className = 'pick-empty';
  loading.textContent = '正在重新检测本机的 AI 开发工具…';
  el.vibeTools.replaceChildren(loading);
  el.vibeToolsToggle.hidden = true;
  let result;
  try {
    result = await call('list_coding_tools', true);
  } catch (error) {
    result = { ok: false, error: error && error.message ? error.message : '' };
  }
  if (state.vibeToolsSeq !== seq) return;
  state.vibeToolsLoading = false;
  el.vibeRefreshTools.disabled = false;
  if (state.vibeItemId !== itemId || !el.vibeDialog.open) return;
  if (!result || !result.ok) {
    state.vibeTools = previousTools;
    renderVibeTools(state.vibeTools, previousKey);
    if (state.vibeActiveTask) renderVibeActiveTask(state.vibeActiveTask);
    showVibeError((result && result.error) || '检测 AI 开发工具失败，请稍后再试');
    return;
  }
  state.vibeTools = result.tools || [];
  renderVibeTools(state.vibeTools, previousKey);
  if (state.vibeActiveTask) renderVibeActiveTask(state.vibeActiveTask);
}

function selectedVibeTool() {
  const radio = el.vibeTools.querySelector('input[name="vibe-tool"]:checked');
  return radio ? radio.value : '';
}

function showVibeError(message) {
  if (!el.vibeError) return;
  el.vibeError.textContent = message || '';
  el.vibeError.hidden = !message;
}

async function startVibeCoding(event) {
  event.preventDefault();
  const itemId = state.vibeItemId;
  if (!itemId) return;
  if (state.vibeActiveTask) {
    const taskId = state.vibeActiveTask.id;
    closeDialog(el.vibeDialog);
    await openCodingTaskDialog(taskId);
    return;
  }
  const toolKey = selectedVibeTool();
  if (!toolKey) {
    showVibeError('请选择一个已安装的工具');
    return;
  }
  const prompt = el.vibePrompt.value.trim();
  const toolName = (state.vibeTools.find((tool) => tool.key === toolKey) || {}).name || toolKey;
  const chosenPath = await chooseProjectPath('选择启动开发的文件夹');
  if (chosenPath === null) return;
  const result = await busy(el.vibeStart, '启动中…', () =>
    call('start_coding_task', itemId, toolKey, prompt, chosenPath, 'window'),
  );
  if (result.ok && result.task) {
    closeDialog(el.vibeDialog);
    await openCodingTaskDialog(result.task.id, result.task, toolName);
    await notifyCodingTasksChanged();
    return;
  }
  if (result.kind === 'active') {
    // 前端状态过期时后端硬校验兜底：给出直接查看已有任务的入口
    renderVibeActiveTask(result.task_id ? { id: result.task_id, active: true } : null);
    showVibeError(result.error || '这条工单已有执行中的任务');
    return;
  }
  showVibeError(result.error || '启动失败');
}

// ── 内嵌终端（ConPTY + xterm.js） ─────────────────────────

function measureTerminal() {
  const host = el.terminalHost;
  const width = (host && host.clientWidth) || 800;
  const height = (host && host.clientHeight) || 400;
  const cols = Math.max(20, Math.floor((width - 16) / 8));
  const rows = Math.max(6, Math.floor((height - 16) / 17));
  return { cols, rows };
}

/** 执行任务的状态文案：排队位次、退出码、失败原因拼成一行。 */
function formatCodingTaskStatus(task) {
  if (!task) return '';
  const parts = [task.status_label || task.status || ''];
  if (task.status === 'queued' && task.queue_position) parts.push(`第 ${task.queue_position} 位`);
  if (task.exit_code !== null && task.exit_code !== undefined) parts.push(`退出码 ${task.exit_code}`);
  if (task.error) parts.push(task.error);
  return parts.filter(Boolean).join(' · ');
}

/** 挂载 xterm 实例：旧会话与新执行任务共用同一套外观和输入回调。 */
function mountTerminalHost(onData) {
  stopTerminalPolling();
  if (state.termTerminal) {
    try {
      state.termTerminal.dispose();
    } catch (error) {
      /* 已经销毁也无所谓 */
    }
    state.termTerminal = null;
  }
  el.terminalHost.replaceChildren();
  if (!window.Terminal) {
    el.terminalStatus.textContent = '终端组件没有加载出来';
    return null;
  }
  const termSettings = terminalSettings();
  const term = new window.Terminal({
    fontFamily: termSettings.fontFamily,
    fontSize: termSettings.fontSize,
    cursorBlink: true,
    theme: termSettings.theme,
  });
  term.open(el.terminalHost);
  state.termTerminal = term;
  const { cols, rows } = measureTerminal();
  try {
    term.resize(cols, rows);
  } catch (error) {
    /* 忽略尺寸计算的抖动 */
  }
  if (onData) term.onData(onData);
  return { cols, rows };
}

/** 旧版内嵌终端会话（start_terminal）：保留给尚未迁移的调用方。 */
function openTerminal(sessionId, title, toolName, itemId) {
  state.codingTaskId = null;
  state.codingTaskActive = false;
  state.termSessionId = sessionId;
  state.terminalItemId = itemId || null;
  el.terminalDialogTitle.textContent = '终端';
  el.terminalContext.textContent = [title, toolName].filter(Boolean).join(' · ');
  el.terminalStatus.textContent = '运行中…';
  el.terminalMinimize.hidden = true;
  el.terminalCancel.hidden = true;
  el.terminalClose.hidden = false;
  el.terminalClose.textContent = '关闭';
  el.terminalBugTitle.value = '';
  el.terminalBugDesc.value = '';
  el.terminalBugResult.hidden = true;
  el.terminalBugResult.textContent = '';
  renderTerminalPanel();
  openDialog(el.terminalDialog);
  const mounted = mountTerminalHost((data) => {
    call('write_terminal', sessionId, data);
  });
  if (!mounted) return;
  call('resize_terminal', sessionId, mounted.cols, mounted.rows);
  pollTerminal(sessionId);
  state.termTerminal.focus();
}

/** 打开执行任务弹窗：切 view=window、按字节游标回放历史日志，再增量轮询。 */
async function openCodingTaskDialog(taskId, initialTask = null, toolName = '') {
  // 弹窗里若还开着别的任务/会话，先收起它，等 close 事件跑完再挂载新会话
  if (el.terminalDialog.open && (state.codingTaskId !== taskId || state.termSessionId)) {
    closeDialog(el.terminalDialog);
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
  const attached = await call('attach_coding_task', taskId, 'window');
  if (!attached.ok) {
    toast(attached.error || '执行任务不存在或已被删除', 'error');
    return;
  }
  const task = attached.task || initialTask || {};
  const item = findItem(task.item_id);
  const context = [
    item ? `${item.ref} ${item.title}` : '',
    toolName || task.tool_key || '',
  ].filter(Boolean).join(' · ');
  state.termSessionId = null;
  state.codingTaskId = taskId;
  state.codingTaskCursor = 0;
  state.codingTaskTruncated = false;
  state.terminalItemId = task.item_id || state.vibeItemId || null;
  el.terminalContext.textContent = context || `执行任务 ${String(taskId).slice(0, 8)}`;
  el.terminalStatus.textContent = '正在回放日志…';
  el.terminalMinimize.hidden = true;
  el.terminalCancel.hidden = true;
  el.terminalClose.hidden = true;
  el.terminalBugTitle.value = '';
  el.terminalBugDesc.value = '';
  el.terminalBugResult.hidden = true;
  el.terminalBugResult.textContent = '';
  renderTerminalPanel();
  openDialog(el.terminalDialog);
  const mounted = mountTerminalHost((data) => {
    if (state.codingTaskId === taskId && state.codingTaskActive) {
      call('write_coding_task', taskId, data);
    }
  });
  if (!mounted) return;
  if (task.status === 'running') call('resize_coding_task', taskId, mounted.cols, mounted.rows);
  const log = await call('get_coding_task_log', taskId, 0);
  if (state.codingTaskId !== taskId || !el.terminalDialog.open) return;
  if (!log.ok) {
    el.terminalStatus.textContent = log.error || '任务不存在或已被删除';
    return;
  }
  if (log.data && state.termTerminal) state.termTerminal.write(log.data);
  state.codingTaskCursor = log.cursor || 0;
  state.codingTaskTruncated = Boolean(log.truncated);
  renderCodingTaskChrome(log.task || task);
  pollCodingTask(taskId);
  if (state.termTerminal) state.termTerminal.focus();
}

/** 弹窗顶部按钮与状态栏：执行中显示「最小化到后台」「取消任务」，终态显示「关闭」。 */
function renderCodingTaskChrome(task) {
  const active = Boolean(task && task.active);
  state.codingTaskActive = active;
  let text = formatCodingTaskStatus(task);
  if (state.codingTaskTruncated) text = [text, '日志超出上限，仅保留末尾'].filter(Boolean).join(' · ');
  el.terminalStatus.textContent = text || '执行任务';
  el.terminalDialogTitle.textContent = task && task.tool_key ? `执行任务 · ${task.tool_key}` : '执行任务';
  el.terminalMinimize.hidden = !active;
  el.terminalCancel.hidden = !active;
  el.terminalClose.hidden = active;
}

function pollCodingTask(taskId) {
  state.termPollTimer = setTimeout(async () => {
    if (state.codingTaskId !== taskId || !el.terminalDialog.open) return;
    const result = await call('get_coding_task_log', taskId, state.codingTaskCursor);
    if (state.codingTaskId !== taskId || !el.terminalDialog.open) return;
    if (!result.ok) {
      el.terminalStatus.textContent = result.error || '任务不存在或已被删除';
      return;
    }
    if (result.data && state.termTerminal) state.termTerminal.write(result.data);
    state.codingTaskCursor = result.cursor || state.codingTaskCursor;
    state.codingTaskTruncated = Boolean(result.truncated);
    renderCodingTaskChrome(result.task);
    if (result.task && result.task.active) pollCodingTask(taskId);
  }, 80);
}

function stopTerminalPolling() {
  if (state.termPollTimer) {
    clearTimeout(state.termPollTimer);
    state.termPollTimer = null;
  }
}

/** 关闭弹窗只收起到后台，任务照常执行（view 与 status 正交）。 */
function closeTerminalSession() {
  stopTerminalPolling();
  const taskId = state.codingTaskId;
  const sessionId = state.termSessionId;
  state.termSessionId = null;
  state.codingTaskId = null;
  state.codingTaskActive = false;
  if (taskId) {
    call('minimize_coding_task', taskId);
    notifyCodingTasksChanged();
  } else if (sessionId) call('close_terminal', sessionId);
  if (state.termTerminal) {
    try {
      state.termTerminal.dispose();
    } catch (error) {
      /* 忽略 */
    }
    state.termTerminal = null;
  }
  el.terminalHost.replaceChildren();
  el.terminalDialogTitle.textContent = '终端';
  el.terminalMinimize.hidden = true;
  el.terminalCancel.hidden = true;
  el.terminalClose.hidden = false;
  el.terminalClose.textContent = '关闭';
}

function minimizeCodingTaskDialog() {
  closeDialog(el.terminalDialog);
  toast('已最小化到后台任务列表，任务仍在运行');
}

async function cancelCodingTaskDialog() {
  const taskId = state.codingTaskId;
  if (!taskId) return;
  const ok = await confirmDialog({
    title: '取消执行任务',
    message: '会先给任务发送 Ctrl-C，若未及时退出将强制结束；已产生的文件改动不会自动回滚。',
    okLabel: '取消任务',
  });
  if (!ok) return;
  const result = await busy(el.terminalCancel, '取消中…', () =>
    call('cancel_coding_task', taskId),
  );
  if (!result.ok) {
    toast(result.error || '取消失败', 'error');
    return;
  }
  if (state.codingTaskId === taskId) {
    renderCodingTaskChrome(result.task);
    toast('任务已取消');
  }
  await notifyCodingTasksChanged();
}

function resizeTerminal() {
  if (!el.terminalDialog.open || !state.termTerminal) return;
  const { cols, rows } = measureTerminal();
  try {
    state.termTerminal.resize(cols, rows);
  } catch (error) {
    /* 忽略 */
  }
  if (state.codingTaskId) call('resize_coding_task', state.codingTaskId, cols, rows);
  else if (state.termSessionId) call('resize_terminal', state.termSessionId, cols, rows);
}

// ── 后台任务列表（工单详情 / 总览页） ─────────────────────

let codingPollTimer = null;
let codingRefreshing = false;

/** 列表行：显示状态、归属/工具与时间，按执行态给查看 / 最小化 / 取消 / 删除。 */
function codingTaskRow(task, scope) {
  const li = document.createElement('li');
  li.className = 'coding-task';
  li.dataset.status = task.status || '';
  li.dataset.taskId = task.id;

  const status = document.createElement('span');
  status.className = 'coding-task__status';
  status.textContent = formatCodingTaskStatus(task);

  const main = document.createElement('span');
  main.className = 'coding-task__main';
  const title = document.createElement('span');
  title.className = 'coding-task__title';
  if (scope === 'overview') {
    title.textContent = [task.item_label, task.tool_key].filter(Boolean).join(' · ') || task.prompt || task.id;
  } else {
    title.textContent = `${task.tool_key || '编码任务'} · 第 ${task.attempt || 1} 次`;
  }
  const meta = document.createElement('span');
  meta.className = 'coding-task__meta';
  meta.textContent = [
    task.started_at || task.created_at,
    task.finished_at ? `结束于 ${task.finished_at}` : '',
  ].filter(Boolean).join(' · ');
  main.append(title, meta);

  const actions = document.createElement('span');
  actions.className = 'coding-task__actions';
  const addAction = (action, label, danger = false) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = danger
      ? 'button button--tiny button--danger-text'
      : 'button button--tiny button--ghost';
    button.dataset.codingAction = action;
    button.dataset.taskId = task.id;
    button.textContent = label;
    actions.append(button);
  };
  if (task.active) {
    addAction('attach', '查看');
    if (task.view_mode !== 'minimized') addAction('minimize', '最小化');
    addAction('cancel', '取消', true);
  } else {
    addAction('attach', '查看日志');
    addAction('delete', '删除', true);
  }
  li.append(status, main, actions);
  return li;
}

function renderItemCodingTasks() {
  el.detailCodingTasks.replaceChildren(
    ...(state.itemCodingTasks || []).map((task) => codingTaskRow(task, 'item')),
  );
}

function renderOverviewCodingTasks() {
  const tasks = state.overviewCodingTasks || [];
  el.overviewCodingCount.textContent = `${tasks.length} 个`;
  el.overviewCodingTasks.replaceChildren(...tasks.map((task) => codingTaskRow(task, 'overview')));
}

async function refreshItemCodingTasks() {
  const item = currentItem();
  if (!item) {
    state.itemCodingTasks = [];
    renderItemCodingTasks();
    return;
  }
  const itemId = item.id;
  const result = await call('list_coding_tasks', itemId, '', false, 50);
  if ((currentItem() || {}).id !== itemId) return;
  state.itemCodingTasks = result.ok ? (result.tasks || []) : [];
  renderItemCodingTasks();
  scheduleCodingTasksPoll();
}

async function refreshOverviewCodingTasks() {
  const result = await call('list_coding_tasks', '', '', true, 50);
  if (state.view !== 'overview' || state.page === 'settings') return;
  state.overviewCodingTasks = result.ok ? (result.tasks || []) : [];
  renderOverviewCodingTasks();
  scheduleCodingTasksPoll();
}

/** 有活跃任务时每 1.5 秒刷一次列表；全进终态后自动停止空轮询。 */
function scheduleCodingTasksPoll() {
  if (codingPollTimer) return;
  const hasActive = () => (state.overviewCodingTasks || []).some((task) => task.active)
    || (state.itemCodingTasks || []).some((task) => task.active);
  if (!hasActive()) return;
  codingPollTimer = setTimeout(async () => {
    codingPollTimer = null;
    if (codingRefreshing) {
      scheduleCodingTasksPoll();
      return;
    }
    codingRefreshing = true;
    try {
      if (state.page !== 'settings' && state.view === 'overview') {
        await refreshOverviewCodingTasks();
      } else if (currentItem()) {
        await refreshItemCodingTasks();
      }
    } finally {
      codingRefreshing = false;
    }
    scheduleCodingTasksPoll();
  }, 1500);
}

/** 启动 / 取消 / 最小化后主动刷一次当前可见列表。 */
async function notifyCodingTasksChanged() {
  if (codingRefreshing) return;
  codingRefreshing = true;
  try {
    if (state.page !== 'settings' && state.view === 'overview') {
      await refreshOverviewCodingTasks();
    } else if (currentItem()) {
      await refreshItemCodingTasks();
    }
    if (state.section === 'coding' && state.projectId) {
      await refreshCodingSection(false);
    }
  } finally {
    codingRefreshing = false;
  }
}

/** 列表按钮的事件委托：查看 / 最小化 / 取消 / 删除。 */
async function onCodingTaskListClick(event) {
  const button = event.target.closest('[data-coding-action]');
  if (!button) return;
  const taskId = button.dataset.taskId;
  const action = button.dataset.codingAction;
  if (!taskId || !action) return;
  if (action === 'attach') {
    await openCodingTaskDialog(taskId);
    await notifyCodingTasksChanged();
    return;
  }
  if (action === 'minimize') {
    const result = await call('minimize_coding_task', taskId);
    if (!result.ok) {
      toast(result.error || '最小化失败', 'error');
      return;
    }
    await notifyCodingTasksChanged();
    return;
  }
  if (action === 'cancel') {
    const ok = await confirmDialog({
      title: '取消执行任务',
      message: '会先给任务发送 Ctrl-C，若未及时退出将强制结束；已产生的文件改动不会自动回滚。',
      okLabel: '取消任务',
    });
    if (!ok) return;
    const result = await call('cancel_coding_task', taskId);
    if (!result.ok) {
      toast(result.error || '取消失败', 'error');
      return;
    }
    toast('任务已取消');
    await notifyCodingTasksChanged();
    return;
  }
  if (action === 'delete') {
    const ok = await confirmDialog({
      title: '删除执行记录',
      message: '会同时删除该任务的日志文件，删除后无法恢复。',
      okLabel: '删除',
    });
    if (!ok) return;
    const result = await call('delete_coding_task', taskId);
    if (!result.ok) {
      toast(result.error || '删除失败', 'error');
      return;
    }
    toast('已删除执行记录');
    await notifyCodingTasksChanged();
  }
}

/** 终端侧栏：显示当前工单状态 pill，并把工单的改状态 / 提缺陷回填到侧栏。 */
function renderTerminalPanel() {
  const item = state.terminalItemId ? findItem(state.terminalItemId) : null;
  if (item) {
    el.terminalItemStatus.innerHTML = String(
      html`<span class="status" data-status="${item.status}" data-role="${statusRole(item.status)}"
        >${icon(statusIcon(item.status))}${statusLabel(item.status)}</span
      >`,
    );
    el.terminalItemStatus.hidden = false;
  } else {
    el.terminalItemStatus.textContent = '';
    el.terminalItemStatus.hidden = true;
  }
  // 没有具体工单时不显示回填面板
  el.terminalSide.hidden = !item;
  if (!item) return;
  el.terminalStatusSelect.replaceChildren(
    ...(state.statuses || []).map(
      (entry) => new Option(entry.label, entry.key, false, entry.key === item.status),
    ),
  );
}

/** 终端侧栏改状态：复用列表同一套逻辑（含完成前门禁），改完刷新 pill 与下拉。 */
async function onTerminalStatusChange() {
  const item = state.terminalItemId ? findItem(state.terminalItemId) : null;
  if (!item) return;
  const next = el.terminalStatusSelect.value;
  if (!next || next === item.status) return;
  await changeStatus(item.id, next);
  renderTerminalPanel();
}

/** 终端侧栏提缺陷：在项目里建一条缺陷工单，并关联到当前工单。 */
async function submitTerminalBug() {
  const item = state.terminalItemId ? findItem(state.terminalItemId) : null;
  if (!item) return;
  const title = el.terminalBugTitle.value.trim();
  if (!title) {
    el.terminalBugTitle.focus();
    toast('缺陷标题不能为空', 'error');
    return;
  }
  const description = el.terminalBugDesc.value.trim();
  const created = await busy(el.terminalBugSubmit, '提交中…', () =>
    call('save_work_item', item.project_id, {
      type: 'bug',
      title,
      description,
      priority: 'medium',
    }),
  );
  if (!created.ok) {
    toast(created.error || '缺陷没有提成功', 'error');
    return;
  }
  const bug = created.item;
  const linked = await call('save_item_link', item.project_id, item.id, bug.id, 'relates');
  el.terminalBugTitle.value = '';
  el.terminalBugDesc.value = '';
  el.terminalBugResult.hidden = false;
  el.terminalBugResult.textContent = linked.ok
    ? `已提缺陷 ${bug.ref}，并关联到 ${item.ref}`
    : `已提缺陷 ${bug.ref}（关联到 ${item.ref} 失败，可在工单详情里手动关联）`;
  toast(`已提缺陷 ${bug.ref}`);
  await loadProjects();
  await reloadAndRender();
  renderTerminalPanel();
}

async function openPlanningDialog() {
  const item = currentItem();
  if (!item) return;
  const [, items] = await Promise.all([
    refreshIterations(),
    call('list_work_items', state.projectId, 'all', 'all', '', state.type),
  ]);

  el.planningIteration.replaceChildren();
  const none = document.createElement('option');
  none.value = '';
  none.textContent = '（不归属时间盒）';
  el.planningIteration.append(none);
  state.iterations.forEach((it) => {
    const option = document.createElement('option');
    option.value = it.id;
    option.textContent = `${it.kind_label}｜${it.name}`;
    el.planningIteration.append(option);
  });
  el.planningIteration.value = item.iteration_id || '';

  el.planningParent.replaceChildren();
  const top = document.createElement('option');
  top.value = '';
  top.textContent = '（顶级工单）';
  el.planningParent.append(top);
  if (items.ok) {
    items.items
      .filter((entry) => entry.id !== item.id)
      .forEach((entry) => {
        const option = document.createElement('option');
        option.value = entry.id;
        option.textContent = `${entry.ref} ${entry.title}`;
        el.planningParent.append(option);
      });
  }
  el.planningParent.value = item.parent_id || '';
  openDialog(el.planningDialog);
}

async function savePlanning(event) {
  event.preventDefault();
  const item = currentItem();
  if (!item) return;
  const data = {
    id: item.id,
    title: item.title,
    iteration_id: el.planningIteration.value,
    parent_id: el.planningParent.value,
  };
  const result = await busy(el.planningSubmit, '保存中…', () =>
    call('save_work_item', state.projectId, data),
  );
  if (!result.ok) {
    toast(result.error || '保存失败', 'error');
    return;
  }
  closeDialog(el.planningDialog);
  toast('已更新规划信息');
  await reloadAndRender();
}

async function openLinkDialog() {
  const item = currentItem();
  if (!item) return;
  const result = await call('list_work_items', state.projectId, 'all', 'all', '', state.type);
  el.linkTarget.replaceChildren();
  const placeholder = document.createElement('option');
  placeholder.value = '';
  placeholder.textContent = '（选择目标工单）';
  el.linkTarget.append(placeholder);
  if (result.ok) {
    const linked = new Set([
      ...state.itemLinks.outgoing.map((link) => link.to_item_id),
      ...state.itemLinks.incoming.map((link) => link.from_item_id),
    ]);
    result.items
      .filter((entry) => entry.id !== item.id && !linked.has(entry.id))
      .forEach((entry) => {
        const option = document.createElement('option');
        option.value = entry.id;
        option.textContent = `${entry.ref} ${entry.title}`;
        el.linkTarget.append(option);
      });
  }
  el.linkRelation.value = 'blocks';
  openDialog(el.linkDialog);
  el.linkTarget.focus();
}

async function saveLink(event) {
  event.preventDefault();
  const item = currentItem();
  if (!item) return;
  const target = el.linkTarget.value;
  if (!target) {
    toast('先选一条目标工单', 'error');
    return;
  }
  const result = await busy(el.linkSubmit, '添加中…', () =>
    call('save_item_link', state.projectId, item.id, target, el.linkRelation.value),
  );
  if (!result.ok) {
    toast(result.error || '添加失败', 'error');
    return;
  }
  closeDialog(el.linkDialog);
  toast('已添加关系');
  await refreshLinks();
}

async function deleteLink(linkId) {
  const result = await call('delete_item_link', linkId);
  if (!result.ok) {
    toast(result.error || '解除失败', 'error');
    return;
  }
  toast('已解除关系');
  await refreshLinks();
}

async function setIterationFilter(value) {
  state.iterationFilter = value;
  await reloadAndRender();
}

function setItemView(view) {
  state.itemView = view === 'board' ? 'board' : view === 'calendar' ? 'calendar' : 'list';
  renderBoard();
  renderCalendar();
  renderList();
}

// ── 渲染：验收与交接（工单详情的闭环区块） ────────────────────

/** 拉当前工单的覆盖用例、验收命令与运行记录，随后渲染闭环区块。 */
async function refreshClosure() {
  const item = currentItem();
  if (!item) {
    state.itemCases = [];
    state.itemFiles = [];
    state.itemRuns = [];
    state.verification = null;
    renderClosure();
    return;
  }
  const [cases, runs, verification, files] = await Promise.all([
    call('list_work_item_cases', item.id),
    call('list_item_runs', item.id),
    call('get_item_verification', item.id),
    call('list_item_files', item.id),
  ]);
  state.itemCases = cases.ok ? cases.cases : [];
  state.itemRuns = runs.ok ? runs.runs : [];
  state.verification = verification.ok ? verification.verification : null;
  state.itemFiles = files.ok ? files.files : [];
  renderClosure();
}

function renderClosure() {
  const item = currentItem();
  if (!item) return;

  // 覆盖用例：一条 chip 一个，点 × 解绑
  if (state.itemCases.length) {
    el.detailCases.replaceChildren(
      ...state.itemCases.map((entry) => {
        const li = document.createElement('li');
        li.className = 'chip';
        const text = document.createElement('span');
        text.textContent = `${entry.ref} ${entry.title}`;
        li.append(text);
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'chip__remove';
        remove.setAttribute('aria-label', `解除关联 ${entry.ref}`);
        remove.textContent = '×';
        remove.addEventListener('click', () => guard(unlinkCase)(item.id, entry.case_id));
        li.append(remove);
        return li;
      }),
    );
  } else {
    const li = document.createElement('li');
    li.className = 'chip chip--empty';
    li.textContent = '暂无覆盖用例';
    el.detailCases.replaceChildren(li);
  }

  // 参考文档：一条 chip 一个，点文件名打开，点 × 解除关联（不动资料登记与本机文件）
  if (state.itemFiles.length) {
    el.detailFiles.replaceChildren(
      ...state.itemFiles.map((file) => {
        const li = document.createElement('li');
        li.className = 'chip';
        const text = document.createElement('span');
        text.textContent = file.missing ? `${file.name}（已移动）` : file.name;
        text.title = file.path;
        text.className = 'chip__link';
        text.setAttribute('role', 'button');
        text.tabIndex = 0;
        const open = () => guard(openItemFile)(file.id);
        text.addEventListener('click', open);
        text.addEventListener('keydown', (event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            open();
          }
        });
        li.append(text);
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'chip__remove';
        remove.setAttribute('aria-label', `解除关联 ${file.name}`);
        remove.textContent = '×';
        remove.addEventListener('click', () => guard(detachItemFile)(file.id));
        li.append(remove);
        return li;
      }),
    );
  } else {
    const li = document.createElement('li');
    li.className = 'chip chip--empty';
    li.textContent = '暂无参考文档';
    el.detailFiles.replaceChildren(li);
  }

  // 验收命令：输入框回显，状态行显示最近结果
  const verification = state.verification || {};
  if (el.verifyCommand !== document.activeElement) {
    el.verifyCommand.value = verification.command || '';
  }
  el.verifyAuto.checked = Boolean(verification.auto_run);
  el.verifyStatus.textContent = verification.command
    ? `最近结果：${verification.last_result_label || '未执行'}` +
      (verification.last_run_at ? ` · ${verification.last_run_at}` : '') +
      (verification.auto_run ? ' · 编码任务成功后自动执行' : '')
    : '未配置验收命令；配置后可一键执行并把结果记入运行记录。';
  if (!verification.command) {
    el.verifyOutput.hidden = true;
  }

  renderDetailRuns();
}

const RUNS_PREVIEW = 3;

/** 运行记录：#detail-runs 始终可见；超过 3 条默认只显示最新 3 条，并给出展开按钮。 */
function renderDetailRuns() {
  const total = state.itemRuns.length;
  const expanded = state.ui.runsExpanded;
  const rows = total > RUNS_PREVIEW && !expanded
    ? state.itemRuns.slice(0, RUNS_PREVIEW)
    : state.itemRuns;

  if (!rows.length) {
    const li = document.createElement('li');
    li.textContent = '暂无运行记录';
    el.detailRuns.replaceChildren(li);
  } else {
    el.detailRuns.replaceChildren(
      ...rows.map((run) => {
        const li = document.createElement('li');
        const time = document.createElement('span');
        time.className = 'run-time';
        time.textContent = run.created_at;
        const kind = document.createElement('span');
        kind.textContent = run.trigger === 'auto' && run.kind === 'verify'
          ? '自动验收'
          : run.kind_label;
        const result = document.createElement('span');
        result.className = `run-result run-result--${run.result || 'none'}`;
        result.textContent = run.result_label || '—';
        const meta = document.createElement('span');
        meta.textContent = run.kind === 'verify' ? `${run.elapsed_ms} ms` : '已生成';
        li.append(time, kind, result, meta);
        return li;
      }),
    );
  }

  if (total > RUNS_PREVIEW) {
    if (!el.detailRunsToggle) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'button button--tiny button--ghost runs-toggle';
      button.id = 'detail-runs-toggle';
      button.setAttribute('aria-expanded', 'false');
      button.setAttribute('aria-controls', 'detail-runs');
      button.addEventListener('click', () => {
        state.ui.runsExpanded = !state.ui.runsExpanded;
        renderDetailRuns();
      });
      el.detailRuns.after(button);
      el.detailRunsToggle = button;
    }
    el.detailRunsToggle.textContent = expanded ? '收起' : `查看全部 ${total} 条`;
    el.detailRunsToggle.setAttribute('aria-expanded', String(expanded));
  } else if (el.detailRunsToggle) {
    el.detailRunsToggle.remove();
    el.detailRunsToggle = null;
  }
}

/** 详情面板点参考文档文件名：用系统默认程序打开本机文件。 */
async function openItemFile(fileId) {
  const result = await call('open_project_file', fileId);
  if (!result.ok) toast(result.error || '文件打不开', 'error');
}

/** 详情面板 × 掉一条参考文档：只解除关联，不动资料登记与本机文件。 */
async function detachItemFile(fileId) {
  const item = currentItem();
  if (!item) return;
  const result = await call('detach_item_file', item.id, fileId);
  if (!result.ok) {
    toast(result.error || '解除关联失败', 'error');
    return;
  }
  state.itemFiles = result.files;
  renderClosure();
  toast('已解除关联');
}

/** 详情面板「添加文件」：多选后立即登记并关联当前工单。 */
async function addItemFilesFromPicker() {
  const item = currentItem();
  if (!item) return;
  const picked = await call('pick_files', '');
  if (!picked.ok || !picked.paths || !picked.paths.length) return;
  const result = await call('attach_item_files', state.projectId, item.id, picked.paths);
  if (!result.ok) {
    toast(result.error || '参考文档没有登记成功', 'error');
    return;
  }
  state.itemFiles = result.files;
  renderClosure();
  if (result.skipped && result.skipped.length) {
    toast(`已关联 ${result.added} 个文件，${result.skipped.length} 个被跳过`, 'error');
  } else {
    toast(`已关联 ${result.added} 个参考文档`);
  }
}

async function unlinkCase(itemId, caseId) {
  const result = await call('unlink_work_item_case', itemId, caseId);
  if (!result.ok) {
    toast(result.error || '解除关联失败', 'error');
    return;
  }
  state.itemCases = result.cases;
  renderClosure();
  toast('已解除关联');
}

async function openCaseLinkDialog() {
  const item = currentItem();
  if (!item) return;
  // 用例库：按项目拉全部用例（关键字留空），已关联的默认勾上
  const listed = await call('list_test_cases', state.projectId, 'all', '');
  if (!listed.ok) {
    toast(listed.error || '用例没有读出来', 'error');
    return;
  }
  state.caseLinkPool = listed.cases;
  state.caseLinkPicked = new Set(state.itemCases.map((entry) => entry.case_id));
  renderCaseLinkRows();
  openDialog(el.caseLinkDialog);
}

function renderCaseLinkRows() {
  const pool = state.caseLinkPool;
  if (!pool.length) {
    const li = document.createElement('li');
    li.className = 'pick-empty';
    li.textContent = '这个项目还没有测试用例；先到「测试 → 用例库」建几条。';
    el.caseLinkRows.replaceChildren(li);
    return;
  }
  el.caseLinkRows.replaceChildren(
    ...pool.map((entry) => {
      const li = document.createElement('li');
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.checked = state.caseLinkPicked.has(entry.id);
      box.addEventListener('change', () => {
        if (box.checked) state.caseLinkPicked.add(entry.id);
        else state.caseLinkPicked.delete(entry.id);
      });
      const title = document.createElement('span');
      title.textContent = `${entry.ref} ${entry.title}`;
      const meta = document.createElement('span');
      meta.className = 'pick-meta';
      meta.textContent = entry.status_label || entry.status;
      li.append(box, title, meta);
      return li;
    }),
  );
}

async function saveCaseLinks() {
  const item = currentItem();
  if (!item) return;
  const wanted = new Set(state.caseLinkPicked);
  const current = new Set(state.itemCases.map((entry) => entry.case_id));
  for (const caseId of wanted) {
    if (current.has(caseId)) continue;
    const result = await call('link_work_item_case', item.id, caseId);
    if (!result.ok) {
      toast(result.error || '关联失败', 'error');
      return;
    }
    state.itemCases = result.cases;
  }
  for (const caseId of current) {
    if (wanted.has(caseId)) continue;
    const result = await call('unlink_work_item_case', item.id, caseId);
    if (!result.ok) {
      toast(result.error || '解除关联失败', 'error');
      return;
    }
    state.itemCases = result.cases;
  }
  closeDialog(el.caseLinkDialog);
  renderClosure();
  toast('关联已保存');
}

async function saveVerification() {
  const item = currentItem();
  if (!item) return;
  const result = await call('save_item_verification', item.id, {
    command: el.verifyCommand.value,
    auto_run: el.verifyAuto.checked,
  });
  if (!result.ok) {
    toast(result.error || '验收命令没有保存', 'error');
    return;
  }
  state.verification = result.verification;
  renderClosure();
  toast(result.verification.command ? '验收命令已保存' : '验收命令已清除');
  if (result.verification.auto_run && !result.verification.command) {
    toast('未配置命令，自动执行不会触发', 'error');
  }
}

async function runVerification() {
  const item = currentItem();
  if (!item) return;
  if (!(state.verification && state.verification.command)) {
    toast('先保存一条验收命令', 'error');
    return;
  }
  const chosenPath = await chooseProjectPath('选择执行验收命令的文件夹');
  if (chosenPath === null) return;
  const originalLabel = el.runVerify.textContent;
  el.runVerify.disabled = true;
  el.runVerify.setAttribute('aria-busy', 'true');
  el.runVerify.textContent = '执行验收…';
  try {
    const result = await call('verify_item', item.id, chosenPath);
    if (!result.ok) {
      toast(result.error || '验收没有跑起来', 'error');
      return;
    }
    state.verification = result.verification;
    state.itemRuns = (await call('list_item_runs', item.id)).runs || [];
    el.verifyOutput.hidden = false;
    el.verifyOutput.textContent = result.output || '无输出';
    renderClosure();
    toast(
      result.result === 'passed'
        ? `验收通过（${result.elapsed_ms} ms）`
        : `验收${result.result_label}（${result.elapsed_ms} ms）`,
      result.result === 'passed' ? 'success' : 'error',
    );
  } finally {
    el.runVerify.disabled = false;
    el.runVerify.removeAttribute('aria-busy');
    el.runVerify.textContent = originalLabel;
  }
}

async function exportHandoff(format) {
  const item = currentItem();
  if (!item) return;
  const result = await call('build_handoff', item.id, format);
  if (!result.ok) {
    toast(result.error || '交接包没有生成', 'error');
    return;
  }
  const content =
    typeof result.content === 'string'
      ? result.content
      : JSON.stringify(result.content, null, 2);
  await saveExport(result.filename, content);
  const runs = await call('list_item_runs', item.id);
  if (runs.ok) {
    state.itemRuns = runs.runs;
    renderClosure();
  }
}

/** 三个分区页签上的数量角标：工单总数 / 测试（用例 + 计划）总数。资料数量由 renderFiles 维护。 */
function renderSectionCounts() {
  const itemTotal = Object.values(state.overallStats || {}).reduce(
    (sum, n) => sum + (Number(n) || 0),
    0,
  );
  const caseTotal = TEST_CASE_STATUSES.reduce(
    (sum, status) => sum + (state.caseCounts[status] || 0),
    0,
  );
  el.itemsCount.textContent = String(itemTotal);
  el.testCount.textContent = String(caseTotal + state.plans.length);
  el.automationCount.textContent = String(state.automation.tasks.length);
}

function renderAll() {
  renderSidebar();
  renderPage();
  renderHeader();
  renderTabs();
  renderTypeText();
  renderPriorityFilter();
  renderIterationFilter();
  renderList();
  renderBoard();
  renderCalendar();
  renderDetail();
  renderTests();
  renderFiles();
  renderAutomation();
  renderConfig();
  renderSectionCounts();
}

// ── 编码任务分区：纯函数开始（tests/test_coding_section.mjs 抽取测试） ──
function codingTaskBucket(task) {
  const status = String((task && task.status) || '');
  if (status === 'queued' || status === 'running' || (task && task.active)) return 'active';
  if (status === 'succeeded') return 'succeeded';
  if (status === 'failed' || status === 'timeout' || status === 'lost') return 'failed';
  return 'cancelled';
}

function codingTaskMatchesFilter(task, filter, tool) {
  if (tool && task.tool_key !== tool) return false;
  if (!filter || filter === 'all') return true;
  return codingTaskBucket(task) === filter;
}

function filterCodingTasks(tasks, filter, tool) {
  const matched = (Array.isArray(tasks) ? tasks : []).filter(
    (task) => codingTaskMatchesFilter(task, filter, tool),
  );
  // 「全部」时进行中的排前面，组内保持后端给的创建时间倒序（Array.sort 稳定）
  return matched.sort((a, b) => {
    const score = (t) => (codingTaskBucket(t) === 'active' ? 0 : 1);
    return score(a) - score(b);
  });
}

function parseCodingStamp(stamp) {
  if (!stamp) return NaN;
  return new Date(String(stamp).slice(0, 19).replace(' ', 'T')).getTime();
}

function formatCodingDuration(startStamp, endStamp, nowMs = Date.now()) {
  const start = parseCodingStamp(startStamp);
  if (Number.isNaN(start)) return '—';
  const end = endStamp ? parseCodingStamp(endStamp) : nowMs;
  const seconds = Math.max(0, Math.floor(((Number.isNaN(end) ? nowMs : end) - start) / 1000));
  if (seconds < 60) return `${seconds}秒`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}分${String(seconds % 60).padStart(2, '0')}秒`;
  const hours = Math.floor(minutes / 60);
  return `${hours}时${String(minutes % 60).padStart(2, '0')}分`;
}

function formatTokenCount(value) {
  const n = Number(value) || 0;
  if (n < 1000) return String(n);
  if (n < 1000000) return `${(n / 1000).toFixed(1).replace(/\.0$/, '')}k`;
  return `${(n / 1000000).toFixed(1).replace(/\.0$/, '')}M`;
}

function trimCodingLog(text, maxChars = 60000) {
  const value = String(text || '');
  return value.length > maxChars ? value.slice(value.length - maxChars) : value;
}

function codingTaskTone(task) {
  const bucket = codingTaskBucket(task);
  if (bucket === 'active') return task && task.status === 'running' ? 'busy' : '';
  if (bucket === 'failed') return 'urgent';
  return '';
}
// ── 编码任务分区：纯函数结束 ──

let codingSectionTimer = null;
let codingSectionSeq = 0;
const CODING_LOG_TEXT_MAX = 60000;

function codingEl(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function resetSelectedCodingLog() {
  state.coding.progress = null;
  state.coding.logCursor = 0;
  state.coding.logText = '';
  state.coding.logTruncated = false;
}

/** 把 selectedId 收敛到当前筛选可见的列表里；变了时重置日志游标与进度。返回 selectedId 是否变化。 */
function reconcileCodingSelection() {
  const visible = filterCodingTasks(state.coding.tasks, state.coding.filter, state.coding.tool);
  state.coding.visibleIds = visible.map((task) => task.id);
  const before = state.coding.selectedId;
  if (!visible.some((task) => task.id === state.coding.selectedId)) {
    state.coding.selectedId = visible.length ? visible[0].id : '';
  }
  if (state.coding.selectedId !== before) resetSelectedCodingLog();
  return state.coding.selectedId !== before;
}

function selectedCodingTask() {
  return state.coding.tasks.find((task) => task.id === state.coding.selectedId) || null;
}

function resetCodingSectionState() {
  stopCodingSectionPoll();
  codingSectionSeq += 1;
  Object.assign(state.coding, {
    tasks: [],
    selectedId: '',
    visibleIds: [],
    error: '',
    loadedProjectId: '',
    progress: null,
    logCursor: 0,
    logText: '',
    logTruncated: false,
    renderedSignature: '',
    renderedTodoSignature: '',
  });
  if (el.codingCount) el.codingCount.textContent = '0';
  if (el.codingToolFilter) {
    el.codingToolFilter.replaceChildren();
    el.codingToolFilter.dataset.signature = '';
  }
  if (state.section === 'coding' && state.projectId) {
    setTimeout(() => {
      if (state.section === 'coding') refreshCodingSection(true).catch(reportError);
    }, 0);
  }
}

function stopCodingSectionPoll() {
  if (codingSectionTimer) {
    clearTimeout(codingSectionTimer);
    codingSectionTimer = null;
  }
}

function scheduleCodingSectionPoll() {
  if (codingSectionTimer || state.section !== 'coding') return;
  codingSectionTimer = setTimeout(async () => {
    codingSectionTimer = null;
    if (state.section !== 'coding') return;
    // 设置页 / 总览页开着时暂停拉日志；完整终端弹窗开着时日志由弹窗自己拉，不抢串行队列
    if (state.page === 'items' && state.view === 'project' && state.projectId) {
      try {
        await refreshCodingSection(false);
      } catch (error) {
        /* 下一轮再试 */
      }
    }
    scheduleCodingSectionPoll();
  }, 2000);
}

async function refreshCodingSection(resetSelection = false) {
  const projectId = state.projectId;
  if (!projectId) return;
  const seq = ++codingSectionSeq;
  const result = await call('list_coding_tasks', '', projectId, false, state.coding.limit);
  if (seq !== codingSectionSeq || projectId !== state.projectId) return;
  state.coding.loadedProjectId = projectId;
  if (!result.ok) {
    state.coding.error = result.error || '加载编码任务失败';
    renderCodingSection();
    return;
  }
  state.coding.error = '';
  state.coding.tasks = result.tasks || [];
  el.codingCount.textContent = String(state.coding.tasks.filter((task) => task.active).length);
  if (resetSelection) state.coding.selectedId = '';
  reconcileCodingSelection();
  renderCodingSection();
  if (!el.terminalDialog.open) {
    await refreshSelectedCodingLog(state.coding.logCursor === 0);
  }
}

async function refreshSelectedCodingLog(forceFull = false) {
  const taskId = state.coding.selectedId;
  const projectId = state.projectId;
  const seq = codingSectionSeq;
  if (!taskId || !projectId) return;
  const cursor = forceFull ? 0 : state.coding.logCursor;
  const result = await call('get_coding_task_log', taskId, cursor);
  if (
    seq !== codingSectionSeq
    || projectId !== state.projectId
    || taskId !== state.coding.selectedId
    || state.section !== 'coding'
  ) {
    return;
  }
  if (!result.ok) {
    state.coding.logText = result.error || '任务日志读取失败';
    renderCodingDetail();
    return;
  }
  const entry = state.coding.tasks.find((task) => task.id === taskId);
  if (entry && result.task) Object.assign(entry, result.task);
  const base = forceFull ? '' : state.coding.logText;
  state.coding.logText = trimCodingLog(base + (result.data || ''), CODING_LOG_TEXT_MAX);
  state.coding.logCursor = result.cursor || 0;
  state.coding.logTruncated = Boolean(result.truncated);
  state.coding.progress = result.agent_progress || null;
  renderCodingList();
  renderCodingDetail();
}

function renderCodingSection() {
  renderCodingToolbar();
  renderCodingList();
  renderCodingDetail();
}

function renderCodingToolbar() {
  const labels = {
    all: '全部',
    active: '进行中',
    succeeded: '已完成',
    failed: '失败',
    cancelled: '已取消',
  };
  Array.from(el.codingFilter.querySelectorAll('[data-coding-filter]')).forEach((button) => {
    const key = button.dataset.codingFilter || 'all';
    const count = state.coding.tasks.filter((task) => key === 'all' || codingTaskBucket(task) === key).length;
    button.textContent = `${labels[key] || key} ${count}`;
    button.setAttribute('aria-pressed', String(state.coding.filter === key));
  });

  const tools = Array.from(new Set(state.coding.tasks.map((task) => task.tool_key).filter(Boolean))).sort();
  const signature = tools.join('|');
  if (el.codingToolFilter.dataset.signature !== signature) {
    el.codingToolFilter.dataset.signature = signature;
    const options = [codingEl('option', '', '全部工具')];
    options[0].value = '';
    for (const tool of tools) {
      const option = codingEl('option', '', tool);
      option.value = tool;
      options.push(option);
    }
    el.codingToolFilter.replaceChildren(...options);
  }
  if (state.coding.tool && !tools.includes(state.coding.tool)) state.coding.tool = '';
  el.codingToolFilter.value = state.coding.tool;

  el.codingError.hidden = !state.coding.error;
  el.codingErrorText.textContent = state.coding.error;
  el.codingToolbarHint.textContent = state.coding.tasks.some((task) => task.active)
    ? '有任务正在执行，每 2 秒自动刷新'
    : '';
}

function renderCodingList() {
  reconcileCodingSelection();
  const visible = filterCodingTasks(state.coding.tasks, state.coding.filter, state.coding.tool);
  el.codingBlank.hidden = visible.length > 0;
  el.codingRows.hidden = visible.length === 0;
  if (!visible.length) {
    const hasTasks = state.coding.tasks.length > 0;
    el.codingBlankTitle.textContent = hasTasks ? '没有符合筛选条件的任务' : '还没有编码任务';
    el.codingBlankText.textContent = hasTasks
      ? '换个状态或工具筛选试试。'
      : '在工单详情里发起一次「自动 vibe coding」，执行记录与进度会出现在这里。';
  }

  const signature = JSON.stringify([
    visible.map((task) => [
      task.id, task.status, task.queue_position, task.attempt, task.item_label,
      task.tool_key, task.started_at, task.finished_at, task.agent_session_id, task.active,
    ]),
    state.coding.selectedId,
  ]);
  if (signature === state.coding.renderedSignature) return;
  state.coding.renderedSignature = signature;

  const cards = visible.map((task) => {
    const card = codingEl('button', 'coding-card');
    card.type = 'button';
    card.dataset.taskId = task.id;
    card.setAttribute('aria-pressed', String(task.id === state.coding.selectedId));

    const top = codingEl('div', 'coding-card__top');
    const status = codingEl('span', 'pill', task.status_label || task.status || '');
    const tone = codingTaskTone(task);
    if (tone) status.dataset.tone = tone;
    const tool = codingEl('span', 'coding-card__tool', task.tool_key || '');
    const stamp = String(task.started_at || task.created_at || '').slice(5, 16);
    const time = codingEl('span', 'coding-card__time', stamp);
    top.append(status, tool, time);

    const title = codingEl('div', 'coding-card__title', task.item_label || '原工单已删除');
    title.title = task.item_label || task.prompt || '';
    const metaParts = [];
    if (task.status === 'queued' && task.queue_position) metaParts.push(`排队第 ${task.queue_position} 位`);
    else if (['atomcode', 'opencode', 'codex'].includes(task.tool_key)) {
      metaParts.push(task.agent_session_id ? '已关联会话' : '等待关联会话');
    }
    metaParts.push(`第 ${task.attempt || 1} 次`);
    if (task.started_at) {
      metaParts.push(`耗时 ${formatCodingDuration(task.started_at, task.finished_at)}`);
    }
    const meta = codingEl('div', 'coding-card__meta', metaParts.join(' · '));
    card.append(top, title, meta);
    return card;
  });
  el.codingRows.replaceChildren(...cards);
}

function renderCodingDetail() {
  const task = selectedCodingTask();
  el.codingDetailEmpty.hidden = Boolean(task);
  el.codingDetailBody.hidden = !task;
  if (!task) return;

  el.codingDetailTitle.textContent = task.item_label || task.prompt || `任务 ${task.id.slice(0, 8)}`;
  let statusText = task.status_label || task.status || '';
  if (task.status === 'queued' && task.queue_position) statusText += ` · 第 ${task.queue_position} 位`;
  el.codingDetailStatus.textContent = statusText;
  const tone = codingTaskTone(task);
  if (tone) el.codingDetailStatus.dataset.tone = tone;
  else delete el.codingDetailStatus.dataset.tone;

  el.codingCancel.hidden = !task.active;
  el.codingDelete.hidden = Boolean(task.active);
  el.codingOpenItem.disabled = !task.item_id;
  el.codingOpenTerminal.textContent = task.active ? '打开终端' : '查看终端日志';

  el.codingDetailMeta.textContent = [
    `工具 ${task.tool_key || '—'}`,
    `第 ${task.attempt || 1} 次`,
    `开始 ${task.started_at || '—'}`,
    task.finished_at ? `结束 ${task.finished_at}` : '',
    `耗时 ${formatCodingDuration(task.started_at, task.finished_at)}`,
    task.exit_code !== null && task.exit_code !== undefined ? `退出码 ${task.exit_code}` : '',
  ].filter(Boolean).join(' · ');
  el.codingDetailPath.textContent = `工作目录：${task.norm_path || '—'}`;
  el.codingDetailError.hidden = !task.error;
  el.codingDetailError.textContent = task.error || '';

  const progress = state.coding.progress;
  el.codingAgent.hidden = !progress;
  if (progress) {
    const toolNames = { atomcode: 'AtomCode', opencode: 'OpenCode', codex: 'Codex' };
    el.codingAgentTitle.textContent = `${toolNames[task.tool_key] || task.tool_key || 'AI'} 会话进度`;
    el.codingAgentPhase.textContent = progress.phase_label || progress.phase || '';
    if (progress.phase === 'waiting_approval') el.codingAgentPhase.dataset.tone = 'busy';
    else delete el.codingAgentPhase.dataset.tone;

    el.codingAgentAsk.hidden = !progress.pending_question;
    el.codingAgentAsk.textContent = progress.pending_question
      ? `等待人工确认：${progress.pending_question}（点上方「打开终端」处理后继续）`
      : '';

    const todos = Array.isArray(progress.todos) ? progress.todos : [];
    const todoSig = JSON.stringify(todos);
    if (todoSig !== state.coding.renderedTodoSignature) {
      state.coding.renderedTodoSignature = todoSig;
      if (!todos.length) {
        el.codingAgentTodos.replaceChildren(codingEl('p', 'coding-todos__empty', '该会话还没有 TODO 清单。'));
      } else {
        const rows = todos.map((todo) => {
          const row = codingEl('div', 'coding-todo');
          row.dataset.status = todo.status || '';
          const mark = todo.status === 'completed' ? '✓' : todo.status === 'in_progress' ? '●' : '○';
          row.append(
            codingEl('span', 'coding-todo__mark', mark),
            codingEl('span', 'coding-todo__content', todo.content || ''),
          );
          return row;
        });
        el.codingAgentTodos.replaceChildren(...rows);
      }
    }

    const lastTool = progress.last_tool;
    el.codingAgentTool.textContent = lastTool
      ? `最近工具：${lastTool.name || '—'}${lastTool.summary ? ` · ${lastTool.summary}` : ''}`
      : '最近工具：—';
    const usage = progress.usage || {};
    el.codingAgentUsage.textContent = [
      `轮次 ${progress.turn || 0}`,
      `Token：输入 ${formatTokenCount(usage.prompt)} · 输出 ${formatTokenCount(usage.completion)} · 缓存 ${formatTokenCount(usage.cached)}`,
    ].join('　');
    el.codingAgentReply.hidden = !progress.last_assistant;
    el.codingAgentReply.textContent = progress.last_assistant || '';
  } else {
    state.coding.renderedTodoSignature = '';
  }

  el.codingLogHint.textContent = state.coding.logTruncated
    ? '终端输出（超出上限，仅保留末尾；完整交互点「打开终端」）'
    : '终端输出预览（点「打开终端」可进行交互与审批）';
  el.codingSessionId.textContent = task.agent_session_id ? `会话 ${task.agent_session_id.slice(0, 8)}` : '';
  const pre = el.codingLogPre;
  const nextText = state.coding.logText || '（暂无终端输出）';
  if (pre.textContent !== nextText) {
    const atBottom = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 40;
    pre.textContent = nextText;
    if (atBottom) pre.scrollTop = pre.scrollHeight;
  }
}

function selectCodingRow(taskId) {
  if (!taskId || taskId === state.coding.selectedId) return;
  if (!state.coding.tasks.some((task) => task.id === taskId)) return;
  state.coding.selectedId = taskId;
  resetSelectedCodingLog();
  renderCodingSection();
  refreshSelectedCodingLog(true).catch(reportError);
}

async function cancelCodingSectionTask() {
  const task = selectedCodingTask();
  if (!task || !task.active) return;
  const ok = await confirmDialog({
    title: '取消执行任务',
    message: '会先给任务发送 Ctrl-C，若未及时退出将强制结束；已产生的文件改动不会自动回滚。',
    okLabel: '取消任务',
  });
  if (!ok) return;
  const result = await call('cancel_coding_task', task.id);
  if (!result.ok) {
    toast(result.error || '取消失败', 'error');
    return;
  }
  toast('任务已取消');
  await refreshCodingSection(false);
}

async function deleteCodingSectionTask() {
  const task = selectedCodingTask();
  if (!task || task.active) return;
  const ok = await confirmDialog({
    title: '删除执行记录',
    message: '会同时删除该任务的日志文件，删除后无法恢复（不会删除已改动的代码）。',
    okLabel: '删除',
  });
  if (!ok) return;
  const result = await call('delete_coding_task', task.id);
  if (!result.ok) {
    toast(result.error || '删除失败', 'error');
    return;
  }
  resetSelectedCodingLog();
  await refreshCodingSection(false);
}

/** 跳到这条任务对应的工单：跨类型页签、带筛选遮挡时都能定位到。 */
async function openCodingSectionItem() {
  const task = selectedCodingTask();
  if (!task || !task.item_id) return;
  const projectId = state.projectId;
  const found = await call('list_work_items', projectId, 'all', 'all', '', 'all', '');
  if (state.projectId !== projectId) return;
  const target = found.ok ? (found.items || []).find((entry) => entry.id === task.item_id) : null;
  if (!target) {
    toast('原工单不存在或已被删除', 'error');
    return;
  }
  await setSection('items');
  state.keyword = '';
  state.status = 'all';
  state.priority = 'all';
  state.iterationFilter = '';
  el.search.value = '';
  if (target.type !== state.type && state.types.some((type) => type.key === target.type)) {
    await setType(target.type);
  } else {
    await reloadAndRender();
  }
  state.selectedId = null;
  selectItem(target.id);
}

// ── 渲染：测试 ────────────────────────────────────────────

/** “2026-12-20 17:42:25” → “12-20”；只用来挤在窄列里，完整时间留在 data 里。 */
function shortDate(value) {
  return value ? String(value).slice(5, 10) : '';
}

function currentCase() {
  return state.cases.find((entry) => entry.id === state.testSelectedId) || null;
}

function planRange(plan) {
  if (!plan.start_at && !plan.end_at) return '—';
  return `${shortDate(plan.start_at) || '未定'} ~ ${shortDate(plan.end_at) || '未定'}`;
}

/** 工单 / 测试 / 资料 / 自动化 / 配置互斥：切走时把本区的工具栏、列表整块收起来。 */
function renderSection() {
  const section = ['tests', 'files', 'canvas', 'coding', 'automation', 'config'].includes(state.section) ? state.section : 'items';
  el.workspace.dataset.section = section;
  Array.from(el.sectionTabs.querySelectorAll('[role="tab"]')).forEach((tab) => {
    const active = tab.dataset.section === section;
    tab.setAttribute('aria-selected', String(active));
    tab.tabIndex = active ? 0 : -1;
  });
  el.typeTabs.hidden = section !== 'items';
  el.itemsToolbar.hidden = section !== 'items';
  el.itemsContent.hidden = section !== 'items';
  el.testPage.hidden = section !== 'tests';
  el.filesPage.hidden = section !== 'files';
  el.canvasPage.hidden = section !== 'canvas';
  el.codingPage.hidden = section !== 'coding';
  if (section === 'coding') scheduleCodingSectionPoll();
  else stopCodingSectionPoll();
  el.automationPage.hidden = section !== 'automation';
  el.configPage.hidden = section !== 'config';
}

// ── 渲染：自动化 ──────────────────────────────────────────

/** 定时摘要：「每天 09:30」/「每隔 6 小时」。 */
function automationScheduleSummary(task) {
  if (task.schedule_kind === 'interval') return `每隔 ${task.interval_hours} 小时`;
  return `每天 ${task.schedule_time || '--:--'}`;
}

function automationTaskById(taskId) {
  return state.automation.tasks.find((task) => task.id === taskId) || null;
}

/** 自动化状态整体作废：切项目 / 项目身份变化时调用（任务列表、播报基线、轮询都按项目隔离）。 */
function resetAutomationState() {
  if (state.automation.pollTimer) {
    clearInterval(state.automation.pollTimer);
    state.automation.pollTimer = null;
  }
  state.automation.tasks = [];
  state.automation.runs = [];
  state.automation.runsTaskId = '';
  state.automation.lastRuns = {};
  state.automation.running = {};
  state.automation.loadedProjectId = '';
  state.automationError = '';
  state.automation.baselineDone = false;
  state.automation.knownRunIds = new Set();
  state.automation.playedRunIds = new Set();
}

/** 拉任务列表与每任务最近一条执行记录；失败时保留旧列表并标出错误。 */
async function refreshAutomation() {
  if (!state.projectId) return;
  const result = await call('list_automation_tasks', state.projectId);
  if (!result.ok) {
    state.automationError = result.error || '加载失败';
    renderAutomation();
    return;
  }
  state.automationError = '';
  state.automation.loadedProjectId = state.projectId;
  state.automation.tasks = result.tasks || [];
  state.automation.running = result.running || {};
  state.automation.lastRuns = {};
  // 每任务补一条最近执行（任务数量个位数，串行拉取）
  for (const task of state.automation.tasks) {
    const runs = await call('list_automation_runs', task.id, 1);
    if (runs.ok && runs.runs.length) state.automation.lastRuns[task.id] = runs.runs[0];
  }
  renderAutomation();
  ensureAutomationPolling();
  await registerAutomationBaseline();
}

/** 只拉任务定义（保存 / 启停 / 删除后），不动基线与轮询。 */
async function refreshAutomationTasks() {
  if (!state.projectId) return;
  const result = await call('list_automation_tasks', state.projectId);
  if (!result.ok) return;
  state.automation.tasks = result.tasks || [];
  state.automation.running = result.running || state.automation.running;
  renderAutomation();
}

/**
 * 刷新不回放的基线：首次进入分区时把各任务已有的执行 id 整批登记为「已知」，
 * 之后只播报基线之后新完成的执行。
 */
async function registerAutomationBaseline() {
  if (state.automation.baselineDone) return;
  state.automation.baselineDone = true;
  for (const task of state.automation.tasks) {
    const result = await call('list_automation_runs', task.id, 50);
    if (!result.ok) continue;
    result.runs.forEach((run) => state.automation.knownRunIds.add(run.id));
  }
}

function renderAutomation() {
  const { tasks, running } = state.automation;
  el.automationCount.textContent = String(tasks.length);
  el.automationError.hidden = !state.automationError;
  if (state.automationError) el.automationErrorText.textContent = state.automationError;
  el.automationBlank.hidden = tasks.length > 0 || Boolean(state.automationError);
  el.automationRunningHint.hidden = !Object.keys(running || {}).length;
  el.automationRows.replaceChildren(...tasks.map(renderAutomationRow));
}

/** 一行任务：名称 / 类型 / 定时摘要 / 启停 / 下次执行 / 最近执行 / 操作。 */
function renderAutomationRow(task) {
  const progress = state.automation.running[task.id];
  const lastRun = (state.automation.lastRuns || {})[task.id];
  const row = document.createElement('tr');
  row.className = 'item';
  row.dataset.id = task.id;
  row.innerHTML = html`
    <td>
      <span class="item__title">${task.name}</span>
      ${task.voice_notify ? html`<span class="automation-voice-flag" title="语音播报提示已开启">${icon('i-bell')}</span>` : ''}
    </td>
    <td>${AUTOMATION_TYPE_LABELS[task.type] || task.type}</td>
    <td>${automationScheduleSummary(task)}</td>
    <td class="col-status">
      <label class="automation-toggle" title="${task.enabled ? '启用' : '停用'}">
        <input type="checkbox" data-action="toggle" ${task.enabled ? 'checked' : ''}
          ${progress ? 'disabled' : ''} aria-label="启用或停用任务">
      </label>
    </td>
    <td class="col-date">${task.enabled && task.next_run_at ? task.next_run_at.slice(5, 16) : '—'}</td>
    <td class="col-status">
      ${progress
        ? html`<span class="pill" data-result="blocked">已处理 ${progress.processed}/${progress.total}</span>`
        : lastRun
          ? html`<span class="pill" data-result="${AUTOMATION_RUN_TONE[lastRun.status] || 'untested'}"
              title="${lastRun.finished_at || lastRun.started_at}">${AUTOMATION_RUN_LABELS[lastRun.status] || lastRun.status}</span>`
          : '—'}
    </td>
    <td class="col-files-actions">
      <div class="row-actions">
        ${progress
          ? html`<button type="button" class="icon-button" data-action="stop" title="停止运行">${icon('i-stop')}</button>`
          : html`<button type="button" class="icon-button" data-action="run" title="立即运行"
              ${task.enabled ? '' : 'disabled'}>${icon('i-play')}</button>`}
        <button type="button" class="icon-button" data-action="runs" title="执行历史">${icon('i-history')}</button>
        <button type="button" class="icon-button" data-action="edit" title="编辑">${icon('i-edit')}</button>
        <button type="button" class="icon-button button--danger-text" data-action="delete" title="删除">${icon('i-trash')}</button>
      </div>
    </td>`;
  return row;
}

/** 轮询管理：当前项目存在启用中任务时每 2 秒拉一次运行状态，否则停掉。 */
function ensureAutomationPolling() {
  const should = Boolean(state.projectId)
    && state.automation.tasks.some((task) => task.enabled);
  if (should && !state.automation.pollTimer) {
    state.automation.pollTimer = setInterval(() => {
      pollAutomationStatus().catch(reportError);
    }, AUTOMATION_POLL_MS);
    pollAutomationStatus().catch(reportError);
  } else if (!should && state.automation.pollTimer) {
    clearInterval(state.automation.pollTimer);
    state.automation.pollTimer = null;
  }
}

async function pollAutomationStatus() {
  if (!state.projectId || state.automation.polling) return;
  state.automation.polling = true;
  try {
    const result = await call('automation_status', state.projectId);
    if (result.ok) {
      state.automation.running = result.running || {};
      if (state.section === 'automation') renderAutomation();
    }
    // 完成感知不依赖「看到过 running」：执行可能比轮询间隔还短。每次轮询都对每个
    // 启用任务拉最近历史，新出现的终态 run 就是新完成（本地调用、毫秒级成本）。
    for (const task of state.automation.tasks) {
      if (task.enabled) await settleTaskRuns(task.id);
    }
  } finally {
    state.automation.polling = false;
  }
}

/**
 * 一次执行落定：拉该任务的最新历史，对「没见过的新终态 run」做语音播报判定
 * （终态 + 有同步成果 + 开了开关）并 toast 汇总；没有新 run 时什么都不做。
 * 非终态的 run 不登记——等它终态后下一轮再判定。
 */
async function settleTaskRuns(taskId) {
  const result = await call('list_automation_runs', taskId, 10);
  if (!result.ok) return;
  const runs = result.runs || [];
  const task = automationTaskById(taskId);
  const fresh = runs
    .filter((run) => !state.automation.knownRunIds.has(run.id))
    .sort((a, b) => (a.started_at < b.started_at ? -1 : 1));
  let settled = false;
  let needReload = false;
  fresh.forEach((run) => {
    if (!AUTOMATION_RUN_TERMINAL.includes(run.status)) return; // 非终态等下一轮
    state.automation.knownRunIds.add(run.id);
    settled = true;
    if (run.created_count + run.updated_count > 0) needReload = true;
    toastAutomationRun(task, run);
    if (
      run.created_count + run.updated_count > 0
      && task && task.voice_notify
      && !state.automation.playedRunIds.has(run.id)
    ) {
      state.automation.playedRunIds.add(run.id);
      playAutomationAudio();
    }
  });
  if (!settled) return;
  await refreshAutomationTasks();
  if (el.automationRunsDialog.open && state.automation.runsTaskId === taskId) {
    state.automation.runs = runs;
    renderAutomationRuns();
  }
  // 同步动了工单：刷新工单区（后台执行创建的工单不会自己出现在列表里）
  if (needReload) await reloadAndRender();
}

/** 执行完成的 toast：「新增 x · 更新 y · 失败 z · 重复跳过 w」，为 0 的项不显示。 */
function toastAutomationRun(task, run) {
  const parts = [];
  if (run.created_count) parts.push(`新增 ${run.created_count}`);
  if (run.updated_count) parts.push(`更新 ${run.updated_count}`);
  if (run.failed_count) parts.push(`失败 ${run.failed_count}`);
  if (run.duplicate_count) parts.push(`重复跳过 ${run.duplicate_count}`);
  const label = AUTOMATION_RUN_LABELS[run.status] || run.status;
  const summary = parts.length ? `：${parts.join(' · ')}` : '';
  const tone = run.status === 'failed' ? 'error' : 'info';
  toast(`自动化「${task ? task.name : run.task_name}」${label}${summary}`, tone);
}

/** 语音播报：一次执行最多播一次；文件缺失 / 无声卡 / 自动播放被拒都静默忽略。 */
function playAutomationAudio() {
  try {
    const audio = new Audio(AUTOMATION_AUDIO_URL);
    audio.onerror = () => {};
    const played = audio.play();
    if (played && typeof played.catch === 'function') played.catch(() => {});
  } catch (error) { /* 静默：播放失败不影响界面与执行结果 */ }
}

/** 启停开关：规则 B 命中时弹确认；取消则开关回退原状态且不落库（乐观 UI 回退）。 */
async function toggleAutomationEnabled(task, checkbox) {
  const enabled = checkbox.checked;
  const result = await call('set_automation_task_enabled', task.id, enabled);
  if (result.ok && result.warning) {
    const confirmed = await confirmAutomationWarning(result.warning);
    if (!confirmed) {
      checkbox.checked = !enabled; // 回退到原状态，不整页重绘
      return;
    }
    const retried = await call('set_automation_task_enabled', task.id, enabled, true);
    if (!retried.ok) {
      checkbox.checked = !enabled;
      toast(retried.error || '操作失败', 'error');
      return;
    }
    applyAutomationTask(retried.task);
    return;
  }
  if (!result.ok) {
    checkbox.checked = !enabled;
    toast(result.error || '操作失败', 'error');
    return;
  }
  applyAutomationTask(result.task);
}

function applyAutomationTask(task) {
  const index = state.automation.tasks.findIndex((entry) => entry.id === task.id);
  if (index >= 0) state.automation.tasks[index] = task;
  renderAutomation();
  ensureAutomationPolling();
}

/** 规则 B 确认框：列出引用同一禅道项目的其他项目名与任务名；保存与启停共用。 */
async function confirmAutomationWarning(warning) {
  return confirmDialog({
    title: '禅道项目已被引用',
    message: warning.message || '该禅道项目已被其他项目的自动化任务引用，确认继续？',
    okLabel: '继续',
  });
}

/** 打开任务对话框；taskId 为空是新建。运行中打开时表单只读、保存禁用。 */
async function openAutomationDialog(taskId) {
  const dialog = el.automationDialog;
  const task = taskId ? automationTaskById(taskId) : null;
  state.automation.editingId = task ? task.id : null;
  const running = task ? Boolean(state.automation.running[task.id]) : false;
  el.automationForm.reset();
  el.automationSummary.hidden = true;
  [el.automationNameError, el.automationTypeError, el.automationScheduleError,
    el.automationZtProjectError, el.automationWindowError].forEach((node) => { node.hidden = true; });
  el.automationDialogTitle.textContent = task ? '编辑自动化任务' : '新建自动化任务';
  // 类型下拉：只有一个类型，禅道未连接时置灰并提示
  const status = await call('zentao_status');
  state.automation.zentaoConnected = Boolean(status.ok && status.connected);
  el.automationType.replaceChildren();
  Object.entries(AUTOMATION_TYPE_LABELS).forEach(([value, label]) => {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = state.automation.zentaoConnected
      ? label : `${label}（请先在设置页完成禅道配置）`;
    option.disabled = !state.automation.zentaoConnected;
    el.automationType.append(option);
  });
  // 禅道项目下拉（仅已连接时拉取）
  el.automationZtProject.replaceChildren(new Option('请选择禅道项目', ''));
  state.automation.ztProjects = [];
  if (state.automation.zentaoConnected) {
    const projects = await call('zentao_projects');

    if (projects.ok) {
      state.automation.ztProjects = projects.projects || [];
      state.automation.ztProjects.forEach((ztProject) => {
        el.automationZtProject.append(new Option(ztProject.name, ztProject.id));
      });
    }
  }
  // 目标本地类型下拉：留空＝默认类型
  el.automationTargetType.replaceChildren(new Option('默认类型', ''));
  state.types.forEach((type) => {
    el.automationTargetType.append(new Option(type.name, type.key));
  });

  // 回填
  el.automationName.value = task ? task.name : '';
  const scheduleKind = task ? task.schedule_kind : 'daily';
  el.automationForm.querySelectorAll('[name="automation-schedule-kind"]').forEach((radio) => {
    radio.checked = radio.value === scheduleKind;
  });
  el.automationScheduleTime.value = task && task.schedule_time ? task.schedule_time : '09:30';
  el.automationIntervalHours.value = task && task.interval_hours ? task.interval_hours : 6;
  el.automationZtProject.value = task ? task.filter_zt_project : '';
  el.automationFilterKind.value = task ? task.filter_kind : '';
  el.automationFilterPriority.value = task ? task.filter_priority : '';
  el.automationFilterAssignee.value = task ? task.filter_assignee : '';
  el.automationFilterStatus.value = task ? task.filter_status : '';
  el.automationFilterModule.value = task ? task.filter_module : '';
  el.automationWindowField.value = task ? task.window_date_field : '';
  el.automationWindowDays.value = task && task.window_days ? task.window_days : 3;
  el.automationTargetType.value = task ? task.target_type : '';
  el.automationVoiceNotify.checked = task ? Boolean(task.voice_notify) : false;
  // 运行中打开：表单整体只读、保存禁用
  el.automationForm.querySelectorAll('input, select').forEach((input) => {
    input.disabled = running;
  });
  el.automationSubmit.disabled = running;
  if (running) {
    el.automationSummary.textContent = '任务正在运行，请先停止';
    el.automationSummary.hidden = false;
  }
  openDialog(dialog);
}

async function submitAutomationForm(event) {
  event.preventDefault();
  [el.automationNameError, el.automationTypeError, el.automationScheduleError,
    el.automationZtProjectError, el.automationWindowError].forEach((node) => { node.hidden = true; });
  el.automationSummary.hidden = true;
  const name = el.automationName.value.trim();
  if (!name) {
    showFieldError(el.automationName, el.automationNameError, '任务名称不能为空');
    return;
  }
  const scheduleKind = el.automationForm.querySelector(
    '[name="automation-schedule-kind"]:checked').value;
  const windowField = el.automationWindowField.value;
  const windowDays = Number(el.automationWindowDays.value) || 0;
  // 日期字段与天数同时设置或同时留空（天数有默认值，只看字段选择与天数合法性）
  if (windowField && !(windowDays >= 1 && windowDays <= 365)) {
    showFieldError(el.automationWindowDays, el.automationWindowError, '日程窗口天数须在 1-365 之间');
    return;
  }
  const ztOption = el.automationZtProject.selectedOptions[0];
  const data = {
    id: state.automation.editingId || '',
    name,
    type: 'zentao_sync',
    schedule_kind: scheduleKind,
    schedule_time: scheduleKind === 'daily' ? el.automationScheduleTime.value : '',
    interval_hours: scheduleKind === 'interval' ? Number(el.automationIntervalHours.value) || 0 : 0,
    filter_zt_project: el.automationZtProject.value,
    filter_zt_project_name: ztOption && ztOption.value ? ztOption.textContent : '',
    filter_kind: el.automationFilterKind.value,
    filter_priority: el.automationFilterPriority.value,
    filter_assignee: el.automationFilterAssignee.value.trim(),
    filter_status: el.automationFilterStatus.value.trim(),
    filter_module: el.automationFilterModule.value.trim(),
    window_date_field: windowField,
    window_days: windowField ? windowDays : 0,
    target_type: el.automationTargetType.value,
    voice_notify: el.automationVoiceNotify.checked ? 1 : 0,
  };
  const result = await busy(
    el.automationSubmit, '保存中…', () => call('save_automation_task', state.projectId, data));
  if (result.ok && result.warning) {
    // 规则 B：确认后带 confirmed 重发，取消则表单保持原状、不落库
    const confirmed = await confirmAutomationWarning(result.warning);
    if (!confirmed) return;
    const retried = await busy(el.automationSubmit, '保存中…', () => call(
      'save_automation_task', state.projectId, { ...data, confirmed: true }));
    if (!retried.ok) {
      applyFailure(el.automationForm, retried);
      return;
    }
    closeDialog(el.automationDialog);
    state.automation.tasks = retried.tasks;
    renderAutomation();
    ensureAutomationPolling();
    toast('已保存自动化任务');
    return;
  }
  if (!result.ok) {
    applyFailure(el.automationForm, result);
    return;
  }
  closeDialog(el.automationDialog);
  state.automation.tasks = result.tasks;
  renderAutomation();
  ensureAutomationPolling();
  toast('已保存自动化任务');
}

async function runAutomationTask(taskId) {
  const result = await call('run_automation_task', taskId);
  if (!result.ok) {
    toast(result.error || '启动失败', result.kind === 'busy' ? 'info' : 'error');
    return;
  }
  toast('已开始执行');
  ensureAutomationPolling();
  await pollAutomationStatus();
}

async function stopAutomationRun(taskId) {
  await call('stop_automation_run', taskId);
  toast('已请求停止，当前条目处理完后终止');
}

/** 任务行操作按钮分发（guard 锁行容器防连点；toggle 不经过这里）。 */
const handleAutomationRowClick = guard(async (event) => {
  const button = event.target.closest('[data-action]');
  if (!button) return;
  const row = button.closest('tr[data-id]');
  if (!row) return;
  const task = automationTaskById(row.dataset.id);
  if (!task) return;
  const action = button.dataset.action;
  if (action === 'run') await runAutomationTask(task.id);
  else if (action === 'stop') await stopAutomationRun(task.id);
  else if (action === 'runs') openAutomationRuns(task.id);
  else if (action === 'edit') await openAutomationDialog(task.id);
  else if (action === 'delete') await deleteAutomationTask(task);
});

async function deleteAutomationTask(task) {
  const confirmed = await confirmDialog({
    title: '删除自动化任务',
    message: `删除「${task.name}」？已同步的工单和执行历史会保留。`,
    okLabel: '删除',
  });
  if (!confirmed) return;
  const result = await call('delete_automation_task', task.id);
  if (!result.ok) {
    toast(result.error || '删除失败', 'error');
    return;
  }
  state.automation.tasks = state.automation.tasks.filter((entry) => entry.id !== task.id);
  renderAutomation();
  ensureAutomationPolling();
  toast('已删除任务');
}

/** 执行历史对话框：触发 / 起止 / 状态 / 五项统计 / 结果说明；带明细的行内可展开。 */
function openAutomationRuns(taskId) {
  const task = automationTaskById(taskId);
  state.automation.runsTaskId = taskId;
  state.automation.runs = [];
  el.automationRunsTitle.textContent = `执行历史 · ${task ? task.name : ''}`;
  renderAutomationRuns();
  openDialog(el.automationRunsDialog);
  call('list_automation_runs', taskId, 50).then((result) => {
    if (!result.ok) return;
    state.automation.runs = result.runs || [];
    // 历史对话框里的拉取同样登记基线（这些 run 不触发播报）
    state.automation.runs.forEach((run) => {
      if (!AUTOMATION_RUN_TERMINAL.includes(run.status)) return;
      state.automation.knownRunIds.add(run.id);
    });
    renderAutomationRuns();
  }).catch(reportError);
}

function renderAutomationRuns() {
  const runs = state.automation.runs || [];
  el.automationRunsBlank.hidden = runs.length > 0;
  el.automationRunsRows.replaceChildren(...runs.map(renderAutomationRunRow));
}

function renderAutomationRunRow(run) {
  const fragment = document.createDocumentFragment();
  const row = document.createElement('tr');
  row.className = 'item';
  let detail = [];
  if (run.detail) {
    try { detail = JSON.parse(run.detail); } catch (error) { detail = []; }
  }
  row.innerHTML = html`
    <td>${AUTOMATION_TRIGGER_LABELS[run.trigger_kind] || run.trigger_kind}</td>
    <td class="col-date">${(run.started_at || '').slice(5, 16)}</td>
    <td class="col-date">${run.finished_at ? run.finished_at.slice(5, 16) : '—'}</td>
    <td class="col-status"><span class="pill" data-result="${AUTOMATION_RUN_TONE[run.status] || 'untested'}">${AUTOMATION_RUN_LABELS[run.status] || run.status}</span></td>
    <td class="col-status">${run.created_count}</td>
    <td class="col-status">${run.updated_count}</td>
    <td class="col-status">${run.failed_count}</td>
    <td class="col-status">${run.skipped_count}</td>
    <td class="col-status">${run.duplicate_count}</td>
    <td>${run.message || ''}
      ${detail.length ? html`<button type="button" class="button button--tiny button--ghost" data-action="detail">明细 ${detail.length}</button>` : ''}
    </td>`;
  fragment.append(row);
  if (detail.length) {
    const detailRow = document.createElement('tr');
    detailRow.className = 'automation-run-detail';
    detailRow.hidden = true;
    const cell = document.createElement('td');
    cell.colSpan = 10;
    cell.replaceChildren(...detail.map((entry) => {
      const line = document.createElement('p');
      line.textContent = entry.kind === 'duplicate'
        ? `重复跳过 ${entry.object || ''} ${entry.title || ''}：${entry.reason || ''}`
        : `失败 ${entry.object || ''} ${entry.title || ''}：${entry.reason || ''}`;
      return line;
    }));
    detailRow.append(cell);
    fragment.append(detailRow);
    row.querySelector('[data-action="detail"]').addEventListener('click', () => {
      detailRow.hidden = !detailRow.hidden;
    });
  }
  return fragment;
}

function renderTestTabs() {
  Array.from(el.testTabs.querySelectorAll('[role="tab"]')).forEach((tab) => {
    const active = tab.dataset.view === state.testView;
    tab.setAttribute('aria-selected', String(active));
    tab.tabIndex = active ? 0 : -1;
  });
  const total = TEST_CASE_STATUSES.reduce(
    (sum, status) => sum + (state.caseCounts[status] || 0),
    0,
  );
  el.testCaseCount.textContent = String(total);
  el.testPlanCount.textContent = String(state.plans.length);
  el.testCodeCount.textContent = String((state.codeTotals && state.codeTotals.tested) || 0);
}

function renderCaseRows() {
  el.caseRows.replaceChildren(
    ...state.cases.map((entry) => {
      const row = document.createElement('tr');
      row.className = 'item';
      row.dataset.id = entry.id;
      row.dataset.status = entry.status;
      row.setAttribute('aria-current', String(entry.id === state.testSelectedId));
      row.tabIndex = entry.id === state.testSelectedId ? 0 : -1;
      row.innerHTML = String(
        html`<td class="item__ref">${entry.ref}</td>
          <td>
            <span class="item__title"
              >${icon(PRIORITY_ICON[entry.priority] || 'i-medium', 'icon item__priority')}<span class="item__text">${entry.title}</span></span
            >
          </td>
          <td><span class="pill" data-case-status="${entry.status}">${entry.status_label}</span></td>
          <td class="time">${entry.steps.length}</td>
          <td class="time">${shortDate(entry.updated_at)}</td>`,
      );
      return row;
    }),
  );
}

function renderPlanRows() {
  el.planRows.replaceChildren(
    ...state.plans.map((plan) => {
      const row = document.createElement('tr');
      row.className = 'item';
      row.dataset.id = plan.id;
      row.setAttribute('aria-current', String(plan.id === state.testSelectedPlanId));
      row.tabIndex = plan.id === state.testSelectedPlanId ? 0 : -1;
      row.innerHTML = String(
        html`<td><span class="item__title"><span class="item__text">${plan.name}</span></span></td>
          <td><span class="pill" data-plan-status="${plan.status}">${plan.status_label}</span></td>
          <td class="time">${plan.executed}/${plan.total}</td>
          <td class="time">${planRange(plan)}</td>`,
      );
      return row;
    }),
  );
}

function renderCaseDetail(entry) {
  if (!entry) return;
  el.caseRef.textContent = entry.ref;
  el.caseStatus.textContent = entry.status_label;
  el.caseStatus.dataset.caseStatus = entry.status;
  el.caseTitle.textContent = entry.title;
  el.casePrecondition.textContent = entry.precondition || '（没有填写）';
  el.casePrecondition.dataset.empty = String(!entry.precondition);

  el.caseMeta.replaceChildren();
  const addMeta = (content) => {
    const span = document.createElement('span');
    span.textContent = content;
    el.caseMeta.append(span);
  };
  addMeta(`优先级 ${entry.priority_label}`);
  addMeta(`${entry.steps.length} 步`);
  addMeta(`创建于 ${shortDate(entry.created_at)}`);
  addMeta(`更新于 ${entry.updated_at}`);

  if (!entry.steps.length) {
    const node = document.createElement('li');
    node.className = 'is-empty';
    node.textContent = '还没有写步骤。';
    el.caseSteps.replaceChildren(node);
    return;
  }
  el.caseSteps.replaceChildren(
    ...entry.steps.map((step) => {
      const node = document.createElement('li');
      const main = document.createElement('span');
      main.textContent = step.action;
      const expected = document.createElement('span');
      expected.className = 'steps__expected';
      expected.textContent = `预期：${step.expected || '（没写）'}`;
      main.append(expected);
      node.append(main);
      return node;
    }),
  );
}

/** 一条执行记录：编号 + 标题 + 备注（就地编辑）+ 缺陷 + 结果按钮。 */
function buildRunRow(run) {
  const row = document.createElement('div');
  row.className = 'run-row';
  row.dataset.caseId = run.case_id;
  row.dataset.result = run.result;
  row.innerHTML = String(
    html`<span class="run-row__ref">${run.case_ref}</span>
      <span class="run-row__main">
        <span class="run-row__title">${run.case_title}</span>
        <input
          class="run-row__note"
          type="text"
          maxlength="500"
          placeholder="备注"
          aria-label="${run.case_ref} 的执行备注"
          value="${run.note}"
        >
      </span>`,
  );
  const note = row.querySelector('.run-row__note');
  note.addEventListener('change', () => {
    const value = note.value.trim();
    if (value === run.note) return;
    note.dataset.pending = 'true';
    call('set_test_run', state.testSelectedPlanId, run.case_id, run.result, value)
      .then((result) => {
        delete note.dataset.pending;
        if (!result.ok) {
          note.value = run.note;
          toast(result.error || '备注没保存上', 'error');
          return;
        }
        state.runs = state.runs.map((entry) => (entry.case_id === run.case_id ? result.run : entry));
        state.progress = result.progress;
        renderTests();
      })
      .catch(reportError);
  });

  if (run.bug_ref) {
    const bug = document.createElement('span');
    bug.className = 'run-row__bug';
    bug.textContent = run.bug_ref;
    bug.title = '这条执行已经提了缺陷';
    row.append(bug);
  } else if (run.result === 'failed') {
    const bugButton = document.createElement('button');
    bugButton.type = 'button';
    bugButton.className = 'button button--ghost';
    bugButton.dataset.action = 'bug';
    bugButton.textContent = '提缺陷';
    bugButton.addEventListener('click', guard(() => createBugFromRun(run)));
    row.append(bugButton);
  }

  const result = document.createElement('button');
  result.type = 'button';
  result.className = 'pill pill--button';
  result.dataset.result = run.result;
  result.dataset.action = 'result';
  result.setAttribute('aria-haspopup', 'menu');
  result.setAttribute('aria-expanded', 'false');
  result.setAttribute(
    'aria-label',
    `${run.case_ref} 当前${run.result_label}，点击修改执行结果`,
  );
  result.innerHTML = String(
    html`${icon(TEST_RESULT_ICON[run.result] || 'i-todo')}<span>${run.result_label}</span
      >${icon('i-chevron-down', 'icon icon--end')}`,
  );
  result.addEventListener('click', () => {
    openMenu(
      result,
      TEST_RESULTS.map((value) => ({
        label: value === run.result ? `${TEST_RESULT_LABELS[value]}（当前）` : TEST_RESULT_LABELS[value],
        icon: TEST_RESULT_ICON[value],
        onSelect: () => {
          setRunResult(run.case_id, value);
        },
      })),
    );
  });
  row.append(result);
  return row;
}

function renderPlanDetail(plan) {
  if (!plan) return;
  el.planStatus.textContent = plan.status_label;
  el.planStatus.dataset.planStatus = plan.status;
  el.planTitle.textContent = plan.name;
  el.planHint.textContent = `${plan.executed}/${plan.total} 已执行`;
  el.planDesc.textContent = plan.description || '（没有填写）';
  el.planDesc.dataset.empty = String(!plan.description);

  el.planMeta.replaceChildren();
  const addMeta = (content) => {
    const span = document.createElement('span');
    span.textContent = content;
    el.planMeta.append(span);
  };
  addMeta(planRange(plan));
  addMeta(`创建于 ${shortDate(plan.created_at)}`);
  addMeta(`更新于 ${plan.updated_at}`);

  el.planProgress.textContent = `共 ${plan.total} 条　|　通过 ${plan.passed}　|　失败 ${plan.failed}　|　阻塞 ${plan.blocked}　|　跳过 ${plan.skipped}　|　未执行 ${plan.untested}`;

  if (!state.runs.length) {
    const empty = document.createElement('p');
    empty.className = 'spec__text';
    empty.dataset.empty = 'true';
    empty.textContent = '这个计划还没有挑用例。点“编辑”勾几条进来。';
    el.planRuns.replaceChildren(empty);
    return;
  }
  el.planRuns.replaceChildren(...state.runs.map((run) => buildRunRow(run)));
}

function renderTestDetail() {
  const view = state.testView;
  const cases = view === 'cases';
  const plans = view === 'plans';
  const entry = cases ? currentCase() : plans ? state.plan : currentCodeEntry();
  el.testPlaceholder.hidden = Boolean(entry);
  el.caseBody.hidden = !entry || !cases;
  el.planBody.hidden = !entry || !plans;
  el.codeBody.hidden = !entry || cases || plans;
  const hint = el.testPlaceholder.querySelector('p');
  if (hint) {
    hint.innerHTML = cases || plans
      ? '在左侧选择一条用例或计划，<br>查看步骤与执行情况'
      : '在左侧选一个文件，<br>看它有哪些单元测试';
  }
  if (!entry) return;
  if (cases) renderCaseDetail(entry);
  else if (plans) renderPlanDetail(entry);
  else renderCodeDetail(entry);
}

function renderTests() {
  renderTestTabs();
  const view = state.testView;
  const cases = view === 'cases';
  const plans = view === 'plans';
  const code = view === 'code';

  const hasOldData = Boolean(
    state.cases.length || state.plans.length || state.codeFiles.length || state.codeOrphans.length,
  );
  el.testsError.hidden = !state.testError;
  el.testsErrorText.textContent = state.testError
    ? `${state.testError}${hasOldData ? '；当前显示的是旧数据，可能已过期。' : ''}`
    : '';

  const placeholder = cases ? '搜索用例' : plans ? '搜索计划' : '搜索文件';
  el.testSearch.placeholder = placeholder;
  el.testSearch.setAttribute('aria-label', placeholder);
  el.testSearch.hidden = plans; // 计划列表暂时不按关键字筛
  el.testNew.hidden = code;
  el.testExport.hidden = code;
  el.codeRescan.hidden = !code;
  el.codeRunAll.hidden = !code;
  if (el.codePathSelect) {
    syncCodePathSelect();
    if (!code) el.codePathSelect.hidden = true;
  }
  el.testNewLabel.textContent = cases ? '新增用例' : '新建计划';
  el.testNew.setAttribute('aria-label', cases ? '新增用例' : '新建计划');
  el.testColumnTitle.textContent = cases ? '用例' : '计划';
  el.testPane.setAttribute(
    'aria-label',
    cases ? '用例列表' : plans ? '测试计划列表' : '代码文件列表',
  );

  el.caseTable.hidden = !cases || !state.cases.length;
  el.planTable.hidden = !plans || !state.plans.length;
  const codeEmpty = !state.codeFiles.length && !state.codeOrphans.length && !state.codeUntested.length;
  el.codeTable.hidden = !code || codeEmpty;
  const empty = cases ? !state.cases.length : plans ? !state.plans.length : codeEmpty;
  el.testBlank.hidden = !empty || !state.projectId;
  if (empty) {
    if (cases) {
      el.testBlankTitle.textContent = state.testKeyword ? '没有符合条件的用例' : '还没有用例';
      el.testBlankText.textContent = state.testKeyword
        ? '换个关键字再试试。'
        : '用例是长期资产：写一次，之后每轮计划都能反复执行。';
      el.testBlankAction.textContent = state.testKeyword ? '清除搜索' : '新建用例';
    } else if (plans) {
      el.testBlankTitle.textContent = '还没有测试计划';
      el.testBlankText.textContent = '计划挑一批用例来执行、记录结果，失败的可以直接提缺陷。';
      el.testBlankAction.textContent = '新建计划';
    } else {
      renderCodeBlank();
    }
  }
  if (cases) {
    renderCaseRows();
  } else if (plans) {
    renderPlanRows();
  } else {
    renderCodeRows();
  }
  renderTestDetail();
}

// ── 渲染：资料（本机路径引用 + 软件内虚拟相对路径） ──────────

/** 资料类型的兜底文案：正常取后端给的 kind_label，这里只防旧数据 / 缓存里的记录缺字段。 */
const FILE_KIND_LABELS = { document: '文档', image: '图片', video: '视频', audio: '音频', file: '文件' };

function fileKindOf(file) {
  const kind = file.kind || 'file';
  return { kind, label: file.kind_label || FILE_KIND_LABELS[kind] || '文件' };
}

function formatFileSize(size) {
  const bytes = Number(size) || 0;
  if (bytes < 1024) return bytes ? `${bytes} B` : '—';
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function renderFiles() {
  // 类型筛选是前端过滤：后端一次返回这个项目的全部资料，切类型不用再请求
  const files = state.fileKind
    ? state.files.filter((entry) => (entry.kind || 'file') === state.fileKind)
    : state.files;
  // 文件夹没有类型，选了类型就一起收起来
  const folders = state.fileKind ? [] : state.folders;
  el.filesError.hidden = !state.filesError;
  el.filesErrorText.textContent = state.filesError
    ? `${state.filesError}${files.length || folders.length ? '；当前显示的是旧数据，可能已过期。' : ''}`
    : '';
  if (!files.some((entry) => entry.id === state.fileSelectedId)) {
    state.fileSelectedId = null;
    state.fileDetailNote = '';
  }
  // 页签角标是全部资料数，不跟着类型筛选缩水
  el.filesCount.textContent = String(state.files.length + state.folders.length);
  el.filesAddManual.hidden = state.hasDialogs;
  el.filesAdd.hidden = !state.hasDialogs;
  el.filesAddFolder.hidden = !state.hasDialogs;
  const empty = !files.length && !folders.length;
  el.filesTable.hidden = empty;
  el.filesBlank.hidden = !empty || !state.projectId;
  const filtered = Boolean(state.fileKeyword) || Boolean(state.fileKind);
  el.filesBlank.querySelector('.blank__title').textContent = filtered ? '没有符合条件的资料' : '还没有关联资料';
  el.filesBlank.querySelector('.blank__text').textContent = filtered
    ? '换个类型或关键字再试试。'
    : '批量导入电脑本地的文件或文件夹（只记录路径引用，不复制文件内容），或新建只存在于软件内的虚拟文件夹。';
  el.filesBlankAction.hidden = filtered;
  el.filesBlankAction.textContent = state.hasDialogs ? '添加文件' : '手工登记';
  el.filesRows.replaceChildren(
    ...folders.map((folder) => {
      const row = document.createElement('tr');
      row.className = 'item file-row--folder';
      row.dataset.folderId = folder.id;
      const parent = folder.folder ? `${folder.folder}/` : '';
      row.innerHTML = String(
        html`<td>
            <div class="file-vpath">
              ${icon('i-folder', 'icon')}
              <div>
                <div class="file-vpath__text">${folder.name}/</div>
                <div class="file-sub">${parent ? `${parent} · ` : ''}虚拟文件夹</div>
              </div>
            </div>
          </td>
          <td class="file-kind">—</td>
          <td class="time">—</td>
          <td><span class="pill" data-file-status="folder">文件夹</span></td>
          <td class="file-note" data-has-note="false">—</td>
          <td>
            <div class="file-actions">
              <button type="button" class="icon-button button--danger-text" data-folder-action="delete" aria-label="删除文件夹" title="删除文件夹">${icon('i-trash', 'icon')}</button>
            </div>
          </td>`,
      );
      return row;
    }),
    ...files.map((file, index) => {
      const row = document.createElement('tr');
      row.className = file.missing ? 'item file-row--missing' : 'item';
      row.dataset.id = file.id;
      row.tabIndex = file.id === state.fileSelectedId || (!state.fileSelectedId && index === 0) ? 0 : -1;
      if (file.id === state.fileSelectedId) row.setAttribute('aria-current', 'true');
      const folder = file.folder ? `${file.folder}/` : '';
      const kind = fileKindOf(file);
      row.innerHTML = String(
        html`<td>
            <div class="file-vpath">
              ${icon('i-file', 'icon')}
              <div>
                <div class="file-vpath__text">${file.name}</div>
                <div class="file-sub">${folder ? `${folder} · ` : ''}${file.path}</div>
              </div>
            </div>
          </td>
          <td class="file-kind"><span class="pill" data-file-kind="${kind.kind}">${kind.label}</span></td>
          <td class="time">${formatFileSize(file.size)}</td>
          <td><span class="pill" data-file-status="${file.missing ? 'missing' : 'ok'}">${file.missing ? '文件已移动' : '正常'}</span></td>
          <td class="file-note" data-has-note="${file.note ? 'true' : 'false'}" title="${file.note || ''}">${file.note || '—'}</td>
          <td>
            <div class="file-actions">
              <button type="button" class="icon-button" data-file-action="open" aria-label="打开" title="打开">${icon('i-select', 'icon')}</button>
              <button type="button" class="icon-button" data-file-action="folder" aria-label="打开所在目录" title="打开所在目录">${icon('i-folder', 'icon')}</button>
              <button type="button" class="icon-button" data-file-action="edit" aria-label="编辑资料" title="编辑">${icon('i-edit', 'icon')}</button>
              <button type="button" class="icon-button button--danger-text" data-file-action="delete" aria-label="移除记录" title="移除记录">${icon('i-trash', 'icon')}</button>
            </div>
          </td>`,
      );
      return row;
    }),
  );
  renderFileDetail();
}

/** 右侧资料详情：显示选中资料的备注，并允许原地修改保存。 */
function renderFileDetail() {
  const file = state.files.find((entry) => entry.id === state.fileSelectedId);
  el.filesDetailPlaceholder.hidden = Boolean(file);
  el.filesDetailBody.hidden = !file;
  if (!file) return;
  const kind = fileKindOf(file);
  el.fileDetailKind.textContent = kind.label;
  el.fileDetailKind.dataset.fileKind = kind.kind;
  el.fileDetailStatus.textContent = file.missing ? '文件已移动' : '正常';
  el.fileDetailStatus.dataset.fileStatus = file.missing ? 'missing' : 'ok';
  el.fileDetailSize.textContent = formatFileSize(file.size);
  el.fileDetailTitle.textContent = file.name;
  el.fileDetailPath.textContent = file.path;
  if (el.fileDetailNote.value !== state.fileDetailNote) {
    el.fileDetailNote.value = state.fileDetailNote;
  }
  clearFieldError(el.fileDetailNote, el.fileDetailNoteError);
  el.fileDetailSave.disabled = state.fileDetailNote.trim() === (file.note || '').trim();
}

function selectFile(fileId) {
  const file = state.files.find((entry) => entry.id === fileId);
  if (!file) return;
  if (state.fileSelectedId === fileId) return; // 已经选中就不冲掉未保存的输入
  state.fileSelectedId = file.id;
  state.fileDetailNote = file.note || '';
  renderFiles();
}

async function saveFileDetailNote() {
  const file = state.files.find((entry) => entry.id === state.fileSelectedId);
  if (!file) return;
  const note = state.fileDetailNote.trim();
  if (note === (file.note || '').trim()) return;
  el.fileDetailSave.disabled = true;
  const result = await call('update_project_file', file.id, { note });
  if (!result.ok) {
    el.fileDetailSave.disabled = false;
    showFieldError(el.fileDetailNote, el.fileDetailNoteError, result.error || '备注没保存成功');
    return;
  }
  clearFieldError(el.fileDetailNote, el.fileDetailNoteError);
  // await 期间列表可能已被刷新（整个数组换掉），按 id 重新找当前数组里的那一条
  const saved = state.files.find((entry) => entry.id === file.id);
  if (saved) saved.note = result.file.note;
  state.fileDetailNote = result.file.note;
  toast('备注已保存');
  renderFiles();
}

let filesSeq = 0;

async function refreshFiles() {
  filesSeq += 1;
  const mine = filesSeq;
  if (!state.projectId) {
    state.files = [];
    state.folders = [];
    renderFiles();
    return;
  }
  const result = await call('list_project_files', state.projectId, state.fileKeyword.trim())
    .catch((error) => ({ ok: false, error: error.message || '资料没有加载出来' }));
  if (mine !== filesSeq) return;
  if (result.ok) {
    state.filesError = '';

    state.files = result.files;
    state.folders = result.folders || [];
  } else {
    state.filesError = result.error || '资料没有加载出来';
    toast(state.filesError, 'error');
  }
  renderFiles();
}

// ── 交互：资料 ────────────────────────────────────────────

async function askPickFiles() {
  const initial = state.project ? state.project.path : '';
  const picked = await call('pick_files', initial);
  if (!picked.ok) {
    toast('当前模式不支持选择本机文件，请用「手工登记」填写路径', 'error');
    return null;
  }
  return picked.paths || [];
}

function openFileAddDialog(paths, summaryText) {
  state.fileAddPaths = paths;
  el.fileAddSummary.replaceChildren(
    document.createTextNode(`${summaryText}。一次性登记当时存在的文件，只保存路径引用。`),
  );
  el.fileAddSummary.hidden = false;
  el.fileAddPrefix.value = '';
  el.fileAddContext.textContent = '';
  clearFieldError(el.fileAddPrefix, el.fileAddPrefixError);
  openDialog(el.fileAddDialog);
  el.fileAddPrefix.focus();
}

async function startAddFiles() {
  const paths = await askPickFiles();
  if (!paths || !paths.length) return;
  openFileAddDialog(
    paths,
    paths.length === 1 ? `已选择 1 个文件` : `已选择 ${paths.length} 个文件`,
  );
}

async function startAddFolder() {
  const initial = state.project ? state.project.path : '';
  const picked = await call('pick_material_folder', initial);
  if (!picked.ok) {
    toast('当前模式不支持选择本机文件夹，请用「手工登记」填写路径', 'error');
    return;
  }
  if (!picked.path) return;
  openFileAddDialog([picked.path], `已选择文件夹：${picked.path}`);
}

async function submitFileAdd(event) {
  event.preventDefault();
  clearFieldError(el.fileAddPrefix, el.fileAddPrefixError);
  const result = await call(
    'save_project_files', state.projectId, state.fileAddPaths, el.fileAddPrefix.value.trim(),
  );
  if (!result.ok) {
    if (result.field === 'vpath' || result.field === 'paths') {
      showFieldError(el.fileAddPrefix, el.fileAddPrefixError, result.error);
    } else {
      applyFailure(el.fileAddForm, result);
    }
    return;
  }
  closeDialog(el.fileAddDialog);
  state.fileAddPaths = [];
  const added = (result.added || []).length;
  const skipped = result.skipped || [];
  toast(skipped.length ? `已登记 ${added} 份资料，跳过 ${skipped.length} 份` : `已登记 ${added} 份资料`);
  if (skipped.length) toast(skipped[0].reason || '部分文件未登记', 'error');
  await refreshFiles();
}

function openFileDialog(file = null) {
  state.fileEditingId = file ? file.id : null;
  el.fileDialogTitle.textContent = file ? '编辑资料' : '手工登记资料';
  el.fileSubmit.textContent = file ? '保存' : '登记';
  el.filePath.value = file ? file.path : '';
  el.fileVpath.value = file ? file.vpath : '';
  el.fileNote.value = file ? file.note : '';
  el.fileSummary.hidden = true;
  el.fileContext.textContent = file && file.missing ? '原文件已移动，可用「浏览…」重新定位。' : '';
  el.fileBrowse.hidden = !state.hasDialogs;
  clearFieldError(el.filePath, el.filePathError);
  clearFieldError(el.fileVpath, el.fileVpathError);
  openDialog(el.fileDialog);
  (file ? el.fileVpath : el.filePath).focus();
}

async function browseFileForDialog() {
  const paths = await askPickFiles();
  if (paths && paths.length) el.filePath.value = paths[0];
}

async function submitFileDialog(event) {
  event.preventDefault();
  clearFieldError(el.filePath, el.filePathError);
  clearFieldError(el.fileVpath, el.fileVpathError);
  const path = el.filePath.value.trim();
  const vpath = el.fileVpath.value.trim();
  const note = el.fileNote.value.trim();
  const editing = Boolean(state.fileEditingId);
  const current = editing ? state.files.find((entry) => entry.id === state.fileEditingId) : null;
  if (current && path && path !== current.path) {
    const relocated = await call('relocate_project_file', state.fileEditingId, path);
    if (!relocated.ok) {
      if (relocated.field === 'path') showFieldError(el.filePath, el.filePathError, relocated.error);
      else applyFailure(el.fileForm, relocated);
      return;
    }
  }
  const result = editing
    ? await call('update_project_file', state.fileEditingId, { vpath, note })
    : await call('save_project_file', state.projectId, path, vpath, note);
  if (!result.ok) {
    if (result.field === 'path') showFieldError(el.filePath, el.filePathError, result.error);
    else if (result.field === 'vpath') showFieldError(el.fileVpath, el.fileVpathError, result.error);
    else applyFailure(el.fileForm, result);
    return;
  }
  const editedId = state.fileEditingId;
  closeDialog(el.fileDialog);
  state.fileEditingId = null;
  toast(editing ? '资料已更新' : '资料已登记');
  await refreshFiles();
  if (editedId && editedId === state.fileSelectedId) {
    const selected = state.files.find((entry) => entry.id === editedId);
    state.fileDetailNote = selected ? selected.note || '' : '';
    renderFileDetail();
  }
}

/** 打开「新建文件夹」对话框：只建软件内的虚拟文件夹，不在电脑上创建目录。 */
function openFolderDialog() {
  el.folderPath.value = '';
  clearFieldError(el.folderPath, el.folderPathError);
  openDialog(el.folderDialog);
  el.folderPath.focus();
}

async function submitFolderForm(event) {
  event.preventDefault();
  clearFieldError(el.folderPath, el.folderPathError);
  const result = await call('save_project_folder', state.projectId, el.folderPath.value.trim());
  if (!result.ok) {
    if (result.field === 'path') showFieldError(el.folderPath, el.folderPathError, result.error);
    else applyFailure(el.folderForm, result);
    return;
  }
  closeDialog(el.folderDialog);
  toast(`已新建文件夹「${result.folder.path}」`);
  await refreshFiles();
}

/** 虚拟文件夹的行内操作：删除会连同子文件夹与其下的资料登记一起移除。 */
async function handleFolderAction(folderId, action) {
  const folder = state.folders.find((entry) => entry.id === folderId);
  if (!folder || action !== 'delete') return;
  const yes = await confirmDialog({
    title: '删除这个文件夹？',
    message: `「${folder.path}」与其中的子文件夹、资料登记记录都会被移除，电脑上的原文件不会删除。`,
    okLabel: '删除',
  });
  if (!yes) return;
  const result = await call('delete_project_folder', folderId);
  if (!result.ok) {
    toast(result.error || '删除失败', 'error');
    return;
  }
  const removed = result.removed || { folders: 0, files: 0 };
  toast(removed.files ? `已删除文件夹，并移除其中 ${removed.files} 份资料登记` : '已删除文件夹');
  await refreshFiles();
}

async function handleFileAction(fileId, action) {
  const file = state.files.find((entry) => entry.id === fileId);
  if (!file) return;
  if (action === 'open') {
    const result = await call('open_project_file', fileId);
    if (!result.ok) toast(result.error || '没法打开这份资料', 'error');
  } else if (action === 'folder') {
    const result = await call('open_project_file_folder', fileId);
    if (!result.ok) toast(result.error || '没法打开所在目录', 'error');
  } else if (action === 'edit') {
    openFileDialog(file);
  } else if (action === 'delete') {
    const yes = await confirmDialog({
      title: '移除这条资料？',
      message: `「${file.vpath}」的登记记录会被移除，电脑上的原文件不会删除。`,
      okLabel: '移除',
    });
    if (!yes) return;
    const result = await call('delete_project_file', fileId);
    if (!result.ok) {
      toast(result.error || '移除失败', 'error');
      return;
    }
    toast('已移除资料记录');
    await refreshFiles();
  }
}

/** 代码页签的空状态：没填路径 / 路径不对 / 扫不出测试，三种说法。 */
function renderCodeBlank() {
  if (!state.codeHasPath) {
    el.testBlankTitle.textContent = '项目还没有填路径';
    el.testBlankText.textContent = '填上代码目录，这里会列出哪些文件有单元测试、哪些还没有。';
    el.testBlankAction.textContent = '编辑项目';
    return;
  }
  if (state.codeError) {
    el.testBlankTitle.textContent = '没能扫描这个目录';
    el.testBlankText.textContent = state.codeError;
    el.testBlankAction.textContent = '重新扫描';
    return;
  }
  el.testBlankTitle.textContent = state.codeKeyword ? '没有匹配的文件' : '没有找到单元测试';
  el.testBlankText.textContent = state.codeKeyword
    ? '换个关键字再试试。'
    : '支持 pytest（test_*.py / *_test.py）和 PHPUnit（*Test.php）。文件名对得上才算有测试。';
  el.testBlankAction.textContent = state.codeKeyword ? '清除搜索' : '重新扫描';
}

// ── 代码测试：文件列表与详情 ──────────────────────────────

function codeLangOf(path) {
  if (/\.php$/i.test(path)) return 'PHP';
  if (/\.py$/i.test(path)) return 'Python';
  return '';
}

function codeEntryFor(path) {
  const found =
    state.codeFiles.find((entry) => entry.path === path) ||
    state.codeOrphans.find((entry) => entry.path === path);
  if (found) return found;
  if (state.codeUntested.includes(path)) {
    return { path, lang_label: codeLangOf(path), tests: [], test_files: [], tested: false };
  }
  return null;
}

function currentCodeEntry() {
  return state.codeSelected ? codeEntryFor(state.codeSelected) : null;
}

/** 按搜索词过滤后的三组：有测试的源文件、对不上源的测试文件、没测试的源文件。 */
function visibleCodeLists() {
  const keyword = state.codeKeyword.trim().toLowerCase();
  const match = (path) => !keyword || path.toLowerCase().includes(keyword);
  return {
    tested: state.codeFiles.filter((entry) => match(entry.path)),
    orphans: state.codeOrphans.filter((entry) => match(entry.path)),
    untested: state.codeUntested.filter(match),
  };
}

function reconcileCodeSelection() {
  const lists = visibleCodeLists();
  const pool = [...lists.tested, ...lists.orphans].map((entry) => entry.path);
  const alive = pool.includes(state.codeSelected) || state.codeUntested.includes(state.codeSelected);
  if (state.codeSelected && alive) return;
  state.codeSelected = pool.length ? pool[0] : state.codeUntested[0] || null;
}

function buildCodeRow(entry, tested) {
  const row = document.createElement('tr');
  row.className = 'item';
  row.dataset.path = entry.path;
  row.dataset.tested = String(tested);
  row.setAttribute('aria-current', String(entry.path === state.codeSelected));
  row.tabIndex = entry.path === state.codeSelected ? 0 : -1;
  const count = entry.is_test_file
    ? `${entry.tests.length} 条（测试文件）`
    : tested
      ? String(entry.tests.length)
      : '—';
  row.innerHTML = String(
    html`<td><span class="item__title"><span class="item__text">${entry.path}</span></span></td>
      <td class="time">${entry.lang_label || codeLangOf(entry.path)}</td>
      <td class="time">${count}</td>`,
  );
  return row;
}

function renderCodeRows() {
  const lists = visibleCodeLists();
  const rows = [
    ...lists.tested.map((entry) => buildCodeRow(entry, true)),
    ...lists.orphans.map((entry) => buildCodeRow(entry, true)),
  ];
  if (state.codeShowUntested) {
    rows.push(
      ...lists.untested.map((path) =>
        buildCodeRow({ path, tests: [], lang_label: codeLangOf(path) }, false),
      ),
    );
  }
  if (lists.untested.length) {
    const row = document.createElement('tr');
    row.className = 'item item--more';
    row.innerHTML = String(
      html`<td colspan="3"
        ><button type="button" class="button button--ghost" data-action="toggle-untested">
          ${state.codeShowUntested
            ? '收起没有单元测试的文件'
            : `还有 ${lists.untested.length} 个文件没有单元测试`}
        </button></td
      >`,
    );
    rows.push(row);
  }
  el.codeRows.replaceChildren(...rows);
}

function buildCodeCase(item) {
  const row = document.createElement('div');
  row.className = 'code-case';
  row.dataset.status = item.status;
  row.innerHTML = String(
    html`<span class="code-case__name">${item.name}</span>
      <span class="code-case__time">${item.duration}s</span>`,
  );
  if (item.message) {
    const message = document.createElement('p');
    message.className = 'code-case__msg';
    message.textContent = item.message;
    row.append(message);
  }
  return row;
}

function renderCodeResult(entry) {
  const run = state.codeRuns[entry.path];
  el.codeResultBlock.hidden = !run;
  if (!run) {
    el.codeStatus.hidden = true;
    return;
  }
  el.codeStatus.hidden = false;
  el.codeStatus.textContent = CODE_STATUS_LABELS[run.status] || run.status;
  el.codeStatus.dataset.result = CODE_STATUS_TONE[run.status] || 'untested';

  const summary = run.summary || {};
  el.codeResultLine.textContent = [
    run.message,
    `共 ${summary.total || 0} 条`,
    `通过 ${summary.passed || 0}`,
    `失败 ${summary.failed || 0}`,
    summary.skipped ? `跳过 ${summary.skipped}` : '',
    `耗时 ${run.duration || 0}s`,
  ]
    .filter(Boolean)
    .join('　|　');

  const cases = run.cases || [];
  if (cases.length) {
    el.codeCases.replaceChildren(...cases.map((item) => buildCodeCase(item)));
  } else {
    const empty = document.createElement('p');
    empty.className = 'spec__text';
    empty.dataset.empty = 'true';
    empty.textContent = '没有用例结果，看下面的命令与输出。';
    el.codeCases.replaceChildren(empty);
  }

  const output = [run.command, run.output].filter(Boolean).join('\n\n');
  el.codeOutputBox.hidden = !output;
  el.codeOutput.textContent = output;
}

function renderCodeDetail(entry) {
  const tested = Boolean(entry.tests && entry.tests.length);
  el.codeLang.textContent = entry.is_test_file ? '测试文件' : codeLangOf(entry.path) || '文件';
  el.codeTitle.textContent = entry.path;
  el.codeHint.textContent = tested ? `${entry.tests.length} 条单元测试` : '没有单元测试';

  el.codeMeta.replaceChildren();
  const addMeta = (content) => {
    const span = document.createElement('span');
    span.textContent = content;
    el.codeMeta.append(span);
  };
  if (entry.is_test_file) {
    addMeta('这个测试文件没对上具体源文件');
  } else if (entry.test_files && entry.test_files.length) {
    addMeta(`测试在：${entry.test_files.join('、')}`);
  } else {
    addMeta('按约定找测试：test_x.py / x_test.py / XTest.php');
  }
  if (entry.lang_label) addMeta(entry.lang_label);

  if (tested) {
    el.codeTests.replaceChildren(
      ...entry.tests.map((test) => {
        const node = document.createElement('li');
        node.innerHTML = String(
          html`<span class="code-tests__name">${test.name}</span>
            <span class="code-tests__where">${test.file}:${test.line}</span>`,
        );
        return node;
      }),
    );
  } else {
    const node = document.createElement('li');
    node.className = 'is-empty';
    node.textContent = entry.is_test_file ? '这个文件里解析不出用例。' : '没有找到对应的单元测试。';
    el.codeTests.replaceChildren(node);
  }

  el.codeRun.hidden = !tested && !entry.is_test_file;
  el.codeRun.disabled = Boolean(state.codeRunning);
  el.codeRun.textContent = state.codeRunning ? '运行中…' : '运行这个文件';
  renderCodeResult(entry);
}

// ── 渲染 / 交互：项目配置页 ────────────────────────────────

function showConfigStatusError(message) {
  el.configStatusError.textContent = message || '';
  el.configStatusError.hidden = !message;
}

function renderConfigStatuses() {
  const statuses = state.statuses || [];
  el.configStatuses.replaceChildren(
    ...statuses.map((entry, index) => {
      const row = document.createElement('div');
      row.className = 'config-status';
      row.dataset.key = entry.key;

      const dot = document.createElement('span');
      dot.className = 'config-status__dot';
      dot.dataset.role = entry.role;

      const draft = state.configStatusDrafts[entry.key] || null;
      const labelInput = document.createElement('input');
      labelInput.className = 'field__input field__input--sm config-status__label';
      labelInput.type = 'text';
      labelInput.maxLength = 12;
      labelInput.value = draft ? draft.label : entry.label;
      labelInput.dataset.statusLabel = entry.key;
      labelInput.setAttribute('aria-label', '状态名称');

      // 内置状态的类别固定不可改，这里禁用下拉并用样式渲染成只读文字（见 CSS），
      // 避免被当成可选项；自定义状态则用这个下拉选择它归属的业务类别。
      const roleControl = document.createElement('select');
      roleControl.className = 'field__input field__input--sm config-status__role';
      roleControl.dataset.statusRole = entry.key;
      roleControl.setAttribute('aria-label', '状态类别');
      STATUS_ROLES.forEach((role) => {
        const option = document.createElement('option');
        option.value = role;
        option.textContent = DEFAULT_STATUS_LABELS[role] || role;
        option.selected = role === (draft ? draft.role : entry.role);
        roleControl.append(option);
      });
      if (entry.builtin) {
        roleControl.disabled = true;
        roleControl.classList.add('config-status__role--static');
        roleControl.title = '内置状态的类别固定，不能修改';
      }

      const kind = document.createElement('span');
      kind.className = 'config-status__kind';
      kind.textContent = entry.builtin ? '内置' : '自定义';

      const makeButton = (action, text, disabled, extraClass) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'button button--tiny button--ghost' + (extraClass ? ' ' + extraClass : '');
        button.dataset.statusAction = action;
        button.dataset.key = entry.key;
        button.textContent = text;
        button.disabled = Boolean(disabled);
        return button;
      };

      row.append(
        dot,
        labelInput,
        roleControl,
        kind,
        makeButton('up', '上移', index === 0),
        makeButton('down', '下移', index === statuses.length - 1),
        makeButton('save', '保存', false),
      );
      if (!entry.builtin) {
        row.append(makeButton('delete', '删除', false, 'button--danger-text'));
      }
      return row;
    }),
  );
}

// ── 流转线：状态按 position 顺序单线排列、可拖拽改序 ────────

/** 各类别在线上的首状态 key（cancelled 不参与动作落点）；判定规则与 statusTarget 严格同源：数组序第一个 role 命中。 */
function statusFlowFirsts(statuses) {
  const firsts = {};
  (statuses || []).forEach((entry) => {
    if (entry.role !== 'cancelled' && !(entry.role in firsts)) {
      firsts[entry.role] = entry.key;
    }
  });
  return firsts;
}

// 首状态徽标：todo 首是新建默认状态，in_progress / done 首分别是「开始」「完成」的落点
const STATUS_FLOW_FIRST_BADGES = { todo: '默认', in_progress: '开始', done: '完成' };
const STATUS_FLOW_FIRST_HINTS = { todo: '新建默认状态', in_progress: '「开始」落点', done: '「完成」落点' };

function renderStatusFlow() {
  if (!el.statusFlow) return;
  const statuses = state.statuses || [];
  state.flowNodes = [];
  if (!statuses.length) {
    const empty = document.createElement('p');
    empty.className = 'status-flow__empty';
    empty.textContent = '状态配置不可用，请检查项目配置';
    el.statusFlow.replaceChildren(empty);
    return;
  }
  const firsts = statusFlowFirsts(statuses);
  const nodes = [];
  statuses.forEach((entry, index) => {
    const first = firsts[entry.role] === entry.key;
    const terminal = entry.role === 'cancelled';
    const node = document.createElement('div');
    node.className = 'status-flow__node';
    if (first) node.classList.add('is-first');
    if (terminal) node.classList.add('is-terminal');
    node.dataset.key = entry.key;
    node.dataset.role = entry.role;
    node.draggable = true;
    const hints = [];
    if (first) hints.push(STATUS_FLOW_FIRST_HINTS[entry.role]);
    if (terminal) hints.push('终态');
    node.setAttribute('aria-label', hints.length ? `${entry.label}（${hints.join('，')}）` : entry.label);
    node.append(icon(statusIcon(entry.key)));
    const label = document.createElement('span');
    label.className = 'status-flow__label';
    label.textContent = entry.label;
    node.append(label);
    if (first) {
      const badge = document.createElement('span');
      badge.className = 'status-flow__badge';
      badge.dataset.role = entry.role;
      badge.textContent = STATUS_FLOW_FIRST_BADGES[entry.role];
      node.append(badge);
    }
    state.flowNodes.push({ key: entry.key, label: entry.label, role: entry.role, first, terminal });
    nodes.push(node);
    if (index < statuses.length - 1) {
      const link = document.createElement('span');
      link.className = 'status-flow__link';
      link.setAttribute('aria-hidden', 'true');
      nodes.push(link);
    }
  });
  el.statusFlow.replaceChildren(...nodes);
  bindStatusFlowDnd(el.statusFlow);
}

/**
 * 拖拽与「上移 / 下移」共用的排序提交：乐观更新 → 全量 keys 提交 → 成功刷新 / 失败回滚。
 * 载荷只含 keys（顺序），绝不触碰 label / role。
 */
async function commitStatusOrder(newKeys, rollbackKeys) {
  const projectId = state.projectId;
  if (!projectId) return false;
  const byKey = {};
  (state.statuses || []).forEach((entry) => {
    byKey[entry.key] = entry;
  });
  const optimistic = newKeys.map((key) => byKey[key]).filter(Boolean);
  if (optimistic.length !== newKeys.length) return false;
  const rollback = rollbackKeys.map((key) => byKey[key]).filter(Boolean);
  state.statuses = optimistic;
  renderStatusFlow();
  renderConfigStatuses();
  const result = await call('reorder_project_statuses', projectId, newKeys);
  if (result.ok) {
    showConfigStatusError('');
    state.statuses = result.statuses || state.statuses;
    renderStatusFlow();
    renderConfigStatuses();
    await reloadAndRender();
    return true;
  }
  // 失败：恢复拖拽前顺序，冲突时提示并收敛到服务端最新配置
  if (rollback.length === rollbackKeys.length) {
    state.statuses = rollback;
    renderStatusFlow();
    renderConfigStatuses();
  }
  showConfigStatusError(
    result.field === 'keys' ? '状态配置已变化，请重新调整顺序' : (result.error || '顺序没有保存成功'),
  );
  await reloadAndRender();
  return false;
}

/** 为流转线节点挂原生 HTML5 DnD：半区判定移动插入指示，drop 重排提交；Esc / 拖出由浏览器原生触发 dragend（无 drop），零请求取消。 */
function bindStatusFlowDnd(container) {
  let dragKey = '';
  const clearIndicators = () => {
    container.querySelectorAll('.is-drop-before, .is-drop-after').forEach((node) => {
      node.classList.remove('is-drop-before', 'is-drop-after');
    });
  };
  container.querySelectorAll('.status-flow__node').forEach((node) => {
    node.addEventListener('dragstart', (event) => {
      dragKey = node.dataset.key;
      node.classList.add('is-dragging');
      if (event.dataTransfer) {
        event.dataTransfer.effectAllowed = 'move';
        try {
          event.dataTransfer.setData('text/plain', dragKey);
        } catch (err) {
          // 个别 WebView2 版本对合成事件限制较多，drop 只读闭包里的 dragKey
        }
      }
    });
    node.addEventListener('dragover', (event) => {
      if (!dragKey || node.dataset.key === dragKey) return;
      event.preventDefault(); // 必须 preventDefault 才允许 drop
      if (event.dataTransfer) event.dataTransfer.dropEffect = 'move';
      const rect = node.getBoundingClientRect();
      const after = event.clientX > rect.left + rect.width / 2;
      clearIndicators();
      node.classList.add(after ? 'is-drop-after' : 'is-drop-before');
    });
    node.addEventListener('dragleave', () => {
      node.classList.remove('is-drop-before', 'is-drop-after');
    });
    node.addEventListener('drop', (event) => {
      event.preventDefault();
      if (!dragKey) return;
      const targetKey = node.dataset.key;
      if (targetKey === dragKey) return;
      const rect = node.getBoundingClientRect();
      const after = event.clientX > rect.left + rect.width / 2;
      const keys = (state.statuses || []).map((item) => item.key);
      const from = keys.indexOf(dragKey);
      if (from < 0 || !keys.includes(targetKey)) return;
      const next = keys.slice();
      next.splice(from, 1);
      const to = next.indexOf(targetKey);
      next.splice(after ? to + 1 : to, 0, dragKey);
      if (next.join(',') === keys.join(',')) return;
      commitStatusOrder(next, keys);
    });
    node.addEventListener('dragend', () => {
      dragKey = '';
      node.classList.remove('is-dragging');
      clearIndicators();
    });
  });
}

function configHasUnsavedChanges() {
  if (Object.keys(state.configStatusDrafts).length) return true;
  if (state.section !== 'config') return false;
  const project = currentProject();
  if (!project || state.configProjectId !== project.id) return false;
  const paths = project.paths && project.paths.length ? project.paths : project.path ? [project.path] : [];
  return el.configName.value !== (project.name || '') ||
    el.configDesc.value !== (project.description || '') ||
    el.configProjectStatus.value !== (project.status || 'active') ||
    collectPathEditor(el.configPathEditor).join('\n') !== paths.join('\n');
}

function renderConfig() {
  if (state.section !== 'config') return;
  const project = currentProject();
  if (!project) return;
  if (!el.configProjectStatus.options.length) {
    PROJECT_STATUSES.forEach((status) => {
      const option = document.createElement('option');
      option.value = status;
      option.textContent = PROJECT_STATUS_LABELS[status] || status;
      el.configProjectStatus.append(option);
    });
  }
  if (!el.configStatusRole.options.length) {
    STATUS_ROLES.forEach((role) => {
      const option = document.createElement('option');
      option.value = role;
      option.textContent = DEFAULT_STATUS_LABELS[role] || role;
      el.configStatusRole.append(option);
    });
  }
  if (state.configProjectId !== project.id) {
    state.configProjectId = project.id;
    el.configName.value = project.name || '';
    el.configDesc.value = project.description || '';
    const configPaths = project.paths && project.paths.length ? project.paths : project.path ? [project.path] : [];
    renderPathEditor(el.configPathEditor, configPaths, { inputId: 'config-path' });
    el.configProjectStatus.value = project.status || 'active';
    el.configNameError.hidden = true;
    showConfigStatusError('');
  }
  renderStatusFlow();
  renderConfigStatuses();
  refreshRecycleBin().catch(() => {});
}

/** 拉取当前项目回收站里的工单并渲染；项目切走时丢弃过期结果。 */
async function refreshRecycleBin() {
  const projectId = state.projectId;
  if (!projectId) {
    state.recycleItems = [];
    renderRecycleBin([]);
    return;
  }
  const result = await call('list_deleted_work_items', projectId);
  if (state.projectId !== projectId) return;
  state.recycleItems = result.ok ? result.items || [] : [];
  renderRecycleBin(state.recycleItems);
}

function renderRecycleBin(items) {
  if (!el.recycleList) return;
  el.recycleEmpty.hidden = items.length > 0;
  el.recycleList.replaceChildren(
    ...items.map((item) => {
      const row = document.createElement('div');
      row.className = 'recycle-row';
      row.dataset.id = item.id;
      const info = document.createElement('div');
      info.className = 'recycle-row__info';
      const title = document.createElement('span');
      title.className = 'recycle-row__title';
      title.textContent = `${item.ref} ${item.title}`;
      const meta = document.createElement('span');
      meta.className = 'recycle-row__meta';
      meta.textContent = `${item.type_name} · 删除于 ${item.deleted_at || '—'}`;
      info.append(title, meta);
      const actions = document.createElement('div');
      actions.className = 'recycle-row__actions';
      const restore = document.createElement('button');
      restore.type = 'button';
      restore.className = 'button button--tiny button--ghost';
      restore.dataset.action = 'restore';
      restore.dataset.id = item.id;
      restore.textContent = '恢复';
      const purge = document.createElement('button');
      purge.type = 'button';
      purge.className = 'button button--tiny button--danger-text';
      purge.dataset.action = 'purge';
      purge.dataset.id = item.id;
      purge.textContent = '彻底删除';
      actions.append(restore, purge);
      row.append(info, actions);
      return row;
    }),
  );
}

async function restoreRecycledItem(itemId) {
  const result = await call('restore_work_item', itemId);
  if (!result.ok) {
    toast(result.error || '恢复失败', 'error');
    return;
  }
  toast(`已恢复 ${result.item.ref}`);
  await loadProjects();
  await refreshRecycleBin();
}

async function purgeRecycledItem(itemId) {
  const item = (state.recycleItems || []).find((entry) => entry.id === itemId);
  const label = item ? `${item.ref} ${item.title}` : '这条工单';
  const confirmed = await confirmDialog({
    title: '彻底删除工单？',
    message: `「${label}」会被永久删除，无法恢复。`,
    okLabel: '彻底删除',
  });
  if (!confirmed) return;
  const result = await call('purge_work_item', itemId);
  if (!result.ok) {
    if (result.kind === 'coding_active') await showDeleteBlocked(result.error);
    else toast(result.error || '彻底删除失败', 'error');
    return;
  }
  toast('已彻底删除');
  await loadProjects();
  await refreshRecycleBin();
}

async function saveConfigBasic(event) {
  event.preventDefault();
  const project = currentProject();
  if (!project) return;
  const name = el.configName.value.trim();
  if (!name) {
    showFieldError(el.configName, el.configNameError, '项目名称不能为空');
    return;
  }
  el.configNameError.hidden = true;
  const result = await busy(el.configSave, '保存中…', () => call('save_project', {
    id: project.id,
    name,
    description: el.configDesc.value,
    paths: collectPathEditor(el.configPathEditor),
    status: el.configProjectStatus.value,
  }));
  if (!result.ok) {
    if (result.field === 'name') showFieldError(el.configName, el.configNameError, result.error);
    else toast(result.error || '项目配置没有保存成功', 'error');
    return;
  }
  state.project = result.project;
  toast('项目配置已保存');
  await loadProjects();
  await reloadAndRender();
  renderConfig();
}

async function addConfigStatus(event) {
  event.preventDefault();
  const projectId = state.projectId;
  if (!projectId) return;
  const label = el.configStatusLabel.value.trim();
  if (!label) {
    showConfigStatusError('状态名称不能为空');
    el.configStatusLabel.focus();
    return;
  }
  const role = el.configStatusRole.value || 'todo';
  const result = await call('save_project_status', projectId, { label, role });
  if (!result.ok) {
    showConfigStatusError(result.error || '添加状态失败');
    return;
  }
  showConfigStatusError('');
  el.configStatusLabel.value = '';
  state.statuses = result.statuses || state.statuses;
  renderConfigStatuses();
  toast('已添加状态');
  await reloadAndRender();
}

async function handleConfigStatusClick(event) {
  const button = event.target.closest('[data-status-action]');
  if (!button || button.disabled) return;
  const projectId = state.projectId;
  const key = button.dataset.key;
  const action = button.dataset.statusAction;
  const entry = (state.statuses || []).find((item) => item.key === key);
  if (!entry) return;
  if (action === 'save') {
    const row = button.closest('.config-status');
    const label = row.querySelector('[data-status-label]').value.trim();
    const roleSelect = row.querySelector('[data-status-role]');
    const role = roleSelect ? roleSelect.value : entry.role;
    const result = await call('save_project_status', projectId, { key, label, role });
    if (!result.ok) {
      showConfigStatusError(result.error || '状态没有保存成功');
      return;
    }
    showConfigStatusError('');
    delete state.configStatusDrafts[key];
    state.statuses = result.statuses || state.statuses;
    toast('状态已保存');
    await reloadAndRender();
    return;
  }
  if (action === 'delete') {
    const result = await call('delete_project_status', projectId, key);
    if (!result.ok) {
      showConfigStatusError(result.error || '状态没有删除成功');
      return;
    }
    showConfigStatusError('');
    delete state.configStatusDrafts[key];
    state.statuses = result.statuses || state.statuses;
    toast('状态已删除');
    await reloadAndRender();
    return;
  }
  if (action === 'up' || action === 'down') {
    const keys = (state.statuses || []).map((item) => item.key);
    const index = keys.indexOf(key);
    const swap = action === 'up' ? index - 1 : index + 1;
    if (index < 0 || swap < 0 || swap >= keys.length) return;
    const next = keys.slice();
    next[index] = keys[swap];
    next[swap] = keys[index];
    await commitStatusOrder(next, keys);
  }
}


// ── 数据加载 ──────────────────────────────────────────────

let requestSeq = 0;

async function loadProjects() {
  const result = await call('list_projects', state.showArchived);
  if (!result.ok) {
    state.projectsError = result.error || '项目列表没有加载出来';
    toast(state.projectsError, 'error');
    renderSidebar();
    return false;
  }
  state.projectsError = '';
  state.projects = result.projects;
  renderSidebar();
  return true;
}

async function fetchItems(mine) {
  if (mine !== requestSeq) return;
  if (!state.projectId) {
    Object.assign(state, {
      project: null, items: [], itemsError: '', itemsLoading: false, stats: {}, overallStats: {}, counts: {}, selectedId: null,
      statuses: [],
    });
    return;
  }
  const result = await call(
    'list_work_items',
    state.projectId,
    state.status,
    state.priority,
    state.keyword.trim(),
    state.type,
    state.iterationFilter || '',
  );
  if (mine !== requestSeq) return;
  if (!result.ok) {
    state.itemsError = result.error || '工单列表没有加载出来';
    state.itemsLoading = false;
    toast(state.itemsError, 'error');
    return false;
  }
  state.itemsError = '';
  state.itemsLoading = false;
  state.project = result.project;
  state.stats = result.stats || {};
  state.overallStats = result.overall_stats || result.stats || {};
  state.statuses = result.statuses || [];
  applyTypes(result.types);
  state.counts = result.counts || {};
  state.items = result.items;
  reconcileSelection();
  state.selectedByType[state.type] = state.selectedId;
  return true;
}

let freshTimer = 0;

/** 让某一行闪一下：列表在这期间重画也继续标着，到点再撤掉。 */
function flashFresh(itemId) {
  state.freshId = itemId;
  window.clearTimeout(freshTimer);
  freshTimer = window.setTimeout(() => {
    state.freshId = null;
    el.itemRows.querySelectorAll('tr[data-fresh]').forEach((row) => {
      delete row.dataset.fresh;
    });
  }, 1600);
}

function reconcileSelection() {
  if (state.selectedId && state.items.some((item) => item.id === state.selectedId)) return;
  state.selectedId = state.items.length ? state.items[0].id : null;
}

async function reloadAndRender() {
  // 自动化状态属于上一个项目时整体作废（任务列表、播报基线、轮询都按项目隔离）
  if (state.automation.loadedProjectId && state.automation.loadedProjectId !== state.projectId) {
    resetAutomationState();
  }
  if (state.coding.loadedProjectId && state.coding.loadedProjectId !== state.projectId) {
    resetCodingSectionState();
  }
  requestSeq += 1;
  const mine = requestSeq;
  state.itemsLoading = true;
  renderAll();
  await fetchItems(mine);
  if (mine !== requestSeq) return;
  renderAll();
}

// ── 交互：测试 ────────────────────────────────────────────

let testSeq = 0;

function reconcileTestSelection() {
  if (state.testView === 'cases') {
    if (state.testSelectedId && state.cases.some((entry) => entry.id === state.testSelectedId)) {
      return;
    }
    state.testSelectedId = state.cases.length ? state.cases[0].id : null;
    return;
  }
  if (state.testSelectedPlanId && state.plans.some((entry) => entry.id === state.testSelectedPlanId)) {
    return;
  }
  state.testSelectedPlanId = state.plans.length ? state.plans[0].id : null;
}

/** 选中计划的执行清单；切到用例页签时顺手清空，免得详情面板串味。 */
async function loadSelectedPlan(mine) {
  if (state.testView !== 'plans' || !state.testSelectedPlanId) {
    state.plan = null;
    state.runs = [];
    state.progress = null;
    return;
  }
  const result = await call('list_test_runs', state.testSelectedPlanId);
  if (mine !== testSeq) return;
  if (!result.ok) {
    state.plan = null;
    state.runs = [];
    state.progress = null;
    toast(result.error || '执行清单没有加载出来', 'error');
    return;
  }
  state.plan = result.plan;
  state.runs = result.runs;
  state.progress = result.progress;
}

async function refreshTests() {
  if (state.testView === 'code') {
    await refreshCodeTests();
    return;
  }
  testSeq += 1;
  const mine = testSeq;
  if (!state.projectId) {
    Object.assign(state, {
      cases: [],
      caseCounts: {},
      plans: [],
      plan: null,
      runs: [],
      progress: null,
      testSelectedId: null,
      testSelectedPlanId: null,
    });
    renderAll();
    return;
  }
  // 请求本身失败（断网 / 服务没起来）也要落成一条可重试的区域错误，不能只弹 toast
  const cases = await call('list_test_cases', state.projectId, 'all', state.testKeyword.trim())
    .catch((error) => ({ ok: false, error: error.message || '用例列表没有加载出来' }));
  if (mine !== testSeq) return;
  state.testError = '';
  if (cases.ok) {
    state.cases = cases.cases;
    state.caseCounts = cases.counts || {};
  } else {
    state.testError = cases.error || '用例列表没有加载出来';
    toast(state.testError, 'error');
  }

  const plans = await call('list_test_plans', state.projectId)
    .catch((error) => ({ ok: false, error: error.message || '测试计划没有加载出来' }));
  if (mine !== testSeq) return;
  if (plans.ok) state.plans = plans.plans;
  else {
    state.testError = plans.error || '测试计划没有加载出来';
    toast(state.testError, 'error');
  }

  reconcileTestSelection();
  await loadSelectedPlan(mine);
  if (mine !== testSeq) return;
  renderAll();
}

/** 改完一条执行结果：清单、计划统计、左侧进度列一起刷新。 */
async function reloadPlan() {
  await loadSelectedPlan(testSeq);
  if (!state.projectId) return;
  const plans = await call('list_test_plans', state.projectId);
  if (plans.ok) state.plans = plans.plans;
  renderAll();
}

async function setSection(section) {
  const next = ['tests', 'files', 'canvas', 'coding', 'automation', 'config'].includes(section) ? section : 'items';
  if (state.section === next) return;
  state.section = next;
  closeMenu();
  renderSection();
  if (next === 'canvas') {
    await refreshCanvases();
  } else if (next === 'tests') {
    await refreshTests();
  } else if (next === 'files') {
    await refreshFiles();
  } else if (next === 'coding') {
    await refreshCodingSection(true);
  } else if (next === 'automation') {
    await refreshAutomation();
  } else if (next === 'config') {
    renderConfig();
  } else {
    // 切回工单区要重拉：在测试里提的缺陷、改过的工单都得看得见
    await reloadAndRender();
  }
}

async function setTestView(view) {
  const next = view === 'plans' ? 'plans' : view === 'code' ? 'code' : 'cases';
  if (state.testView === next) return;
  state.testView = next;
  closeMenu();
  if (next === 'code') {
    state.codeShowUntested = false;
    renderTests();
    await refreshCodeTests();
    return;
  }
  reconcileTestSelection();
  await refreshTests();
}

function selectTestCase(caseId) {
  if (state.testSelectedId === caseId) return;
  state.testSelectedId = caseId;
  state.testView = 'cases';
  closeMenu();
  renderTests();
}

async function selectTestPlan(planId) {
  if (state.testSelectedPlanId === planId && state.testView === 'plans') return;
  state.testSelectedPlanId = planId;
  state.testView = 'plans';
  closeMenu();
  await loadSelectedPlan(testSeq);
  renderTests();
}

/** 扫一遍项目目录。同一项目只扫一次，切项目或点「重新扫描」才重来。 */
async function refreshCodeTests(force = false) {
  if (!state.projectId) {
    Object.assign(state, {
      codeFiles: [],
      codeUntested: [],
      codeOrphans: [],
      codeTotals: {},
      codeError: '',
      codeSelected: null,
      codePath: '',
      codeScanned: null,
      codeRuns: {},
      codeShowUntested: false,
    });
    renderTests();
    return;
  }
  if (!force && state.codeScanned === state.projectId) {
    reconcileCodeSelection();
    renderTests();
    return;
  }
  const projectId = state.projectId;
  syncCodePathSelect();
  const scanPath = currentCodePath();
  state.codeScanning = true;
  renderTests();
  const result = await call('scan_code_tests', projectId, scanPath)
    .catch((error) => ({ ok: false, error: error.message || '扫描没有成功' }));
  if (projectId !== state.projectId) return; // 扫的时候换了项目
  state.codeScanning = false;
  if (!result.ok) {
    state.testError = result.error || '扫描没有成功';
    toast(state.testError, 'error');
    renderTests();
    return;
  }
  state.testError = '';
  state.codeHasPath = result.has_path !== false;
  state.codeError = result.error || '';
  state.codeFiles = result.files || [];
  state.codeUntested = result.untested || [];
  state.codeOrphans = result.orphans || [];
  state.codeTotals = result.totals || {};
  state.codeScanned = projectId;
  reconcileCodeSelection();
  renderTests();
}

/** 当前项目的文件夹列表（有序）。 */
function projectPathList() {
  const project = state.project || {};
  if (project.paths && project.paths.length) return project.paths.slice();
  return project.path ? [project.path] : [];
}

/** 代码测试当前选用的文件夹：记着的那个若还在列表里就用它，否则用第一个。 */
function currentCodePath() {
  const list = projectPathList();
  if (state.codePath && list.includes(state.codePath)) return state.codePath;
  return list[0] || '';
}

/** 项目有多个文件夹时，代码测试工具栏上显示「选择代码目录」下拉。 */
function syncCodePathSelect() {
  if (!el.codePathSelect) return;
  const list = projectPathList();
  const current = currentCodePath();
  state.codePath = current;
  el.codePathSelect.replaceChildren(...list.map((path) => new Option(path, path, false, path === current)));
  el.codePathSelect.hidden = list.length <= 1;
}

function selectCodeFile(path) {
  if (state.codeSelected === path) return;
  state.codeSelected = path;
  closeMenu();
  renderTests();
}

/** 跑一个源文件的测试；target 为空就是全项目。 */
async function runCode(target) {
  if (!state.projectId || state.codeRunning) return;
  state.codeRunning = true;
  renderTests();
  const result = await call('run_code_tests', state.projectId, target || '', currentCodePath());
  state.codeRunning = false;
  if (!result.ok) {
    toast(result.error || '跑不起来', 'error');
    renderTests();
    return;
  }
  state.codeRuns = { ...state.codeRuns, [target || '']: result.run };
  renderTests();
  toast(result.run.message || '跑完了');
}

async function setRunResult(caseId, result) {
  if (!state.testSelectedPlanId) return;
  const done = await call('set_test_run', state.testSelectedPlanId, caseId, result);
  if (!done.ok) {
    toast(done.error || '执行结果没保存上', 'error');
    return;
  }
  state.runs = state.runs.map((entry) => (entry.case_id === caseId ? done.run : entry));
  state.progress = done.progress;
  await reloadPlan();
  toast(`${done.run.case_ref} 记为${done.run.result_label}`);
}

async function createBugFromRun(run) {
  if (!state.testSelectedPlanId) return;
  const done = await call('create_bug_from_run', state.testSelectedPlanId, run.case_id);
  if (!done.ok) {
    toast(done.error || '缺陷没有提成功', 'error');
    return;
  }
  state.runs = state.runs.map((entry) => (entry.case_id === run.case_id ? done.run : entry));
  await reloadPlan();
  await loadProjects(); // 侧栏的项目未完成条数会变
  toast(`已提缺陷 ${done.item.ref}`);
}

async function askDeleteCase(caseId) {
  const entry = state.cases.find((row) => row.id === caseId);
  if (!entry) return;
  const confirmed = await confirmDialog({
    title: `删除用例 ${entry.ref}？`,
    message: '用例和它的步骤都会删掉；已经记在各计划里的执行结果也会一起消失。',
    okLabel: '删除用例',
  });
  if (!confirmed) return;
  const done = await call('delete_test_case', caseId);
  if (!done.ok) {
    toast(done.error || '删除失败', 'error');
    return;
  }
  state.testSelectedId = null;
  await refreshTests();
  toast(`已删除用例 ${entry.ref}`);
}

async function askDeletePlan(planId) {
  const plan = state.plans.find((row) => row.id === planId);
  if (!plan) return;
  const confirmed = await confirmDialog({
    title: `删除计划「${plan.name}」？`,
    message: '这次执行的结果会一起删掉；用例本身不受影响。',
    okLabel: '删除计划',
  });
  if (!confirmed) return;
  const done = await call('delete_test_plan', planId);
  if (!done.ok) {
    toast(done.error || '删除失败', 'error');
    return;
  }
  state.testSelectedPlanId = null;
  await refreshTests();
  toast(`已删除计划「${plan.name}」`);
}

async function exportTestCases() {
  if (!state.projectId) return;
  const result = await call('export_test_cases', state.projectId);
  if (!result.ok) {
    toast(result.error || '导出失败', 'error');
    return;
  }
  await saveExport(result.filename, result.content);
}

async function exportTestPlan() {
  if (!state.testSelectedPlanId) return;
  const result = await call('export_test_plan', state.testSelectedPlanId);
  if (!result.ok) {
    toast(result.error || '导出失败', 'error');
    return;
  }
  await saveExport(result.filename, result.content);
}

// ── 交互：项目 ────────────────────────────────────────────

async function selectProject(projectId) {
  const same = projectId === state.projectId;
  const leaving = state.page === 'settings' || state.view === 'overview';
  if (same && !leaving) return;
  if (!same && configHasUnsavedChanges()) {
    const confirmed = await confirmDialog({
      title: '切换项目？',
      message: '项目配置还有未保存的修改，切换项目会丢失这些修改。',
      okLabel: '放弃修改',
    });
    if (!confirmed) return;
  }
  state.page = 'items';
  state.view = 'project';
  if (same) {
    renderPage();
    return;
  }
  state.projectId = projectId;
  state.project = state.projects.find((project) => project.id === projectId) || null;
  state.type = state.types.length ? state.types[0].key : 'requirement';
  state.selectedId = null;
  state.selectedByType = {};
  state.items = [];
  state.itemsError = '';
  state.stats = {};
  state.overallStats = {};
  state.statuses = [];
  state.configProjectId = '';
  state.configStatusDrafts = {};
  state.counts = {};
  state.keyword = '';
  state.status = 'all';
  state.priority = 'all';
  resetIterationState(); // 迭代与迭代筛选都是项目内的，切项目后旧值必须作废  el.search.value = '';
  state.testSelectedId = null;
  state.testSelectedPlanId = null;
  state.cases = [];
  state.caseCounts = {};
  state.plans = [];
  state.plan = null;
  state.runs = [];
  state.progress = null;
  state.testView = 'cases';
  state.testKeyword = '';
  resetAutomationState(); // 自动化：切项目后任务列表与播报基线都作废
  resetCanvasState(); // 画布：页签、文档、选区、防抖计时器都按项目隔离
  state.codeFiles = [];
  state.codeUntested = [];
  state.codeOrphans = [];
  state.codeTotals = {};
  state.codeError = '';
  state.codeSelected = null;
  state.codeScanned = null;
  state.codeRuns = {};
  state.codeShowUntested = false;
  state.codeKeyword = '';
  el.testSearch.value = '';
  state.files = [];
  state.fileKeyword = '';
  state.fileKind = '';
  el.filesSearch.value = '';
  el.filesKind.value = '';
  saveSetting('last_project', projectId);
  await reloadAndRender();
  // 上面的 reloadAndRender 用的是刚清空的列表，这里补当前项目的迭代，迭代下拉才和项目对得上
  await refreshIterations().catch(() => {});
  // 三个分区页签的角标要反映当前项目：不管停留在哪个分区，都把资料和测试的数量拉一遍
  // 只为了角标，失败不应挡住切项目，单独兜住异常
  await refreshFiles().catch(() => {});
  await refreshTests().catch(() => {});
}

async function toggleArchive() {
  const project = currentProject();
  if (!project) return;
  const next = project.status === 'archived' ? 'active' : 'archived';
  if (next === 'archived') {
    const confirmed = await confirmDialog({
      title: `归档项目「${project.name}」？`,
      message: '归档后项目会收进「已归档」，可以随时在设置页里恢复。',
      okLabel: '归档',
    });
    if (!confirmed) return;
  }
  const result = await call('save_project', { id: project.id, status: next });
  if (!result.ok) {
    toast(result.error || '状态没有改成', 'error');
    return;
  }
  await loadProjects();
  const exists = state.projects.some((entry) => entry.id === state.projectId);
  if (!exists) {
    state.projectId = state.projects.length ? state.projects[0].id : null;
    state.project = state.projects.find((entry) => entry.id === state.projectId) || null;
    state.selectedId = null;
    state.selectedByType = {};
    state.items = [];
    state.stats = {};
    state.overallStats = {};
    state.counts = {};
    resetIterationState();
    saveSetting('last_project', state.projectId || '');
  }
  await reloadAndRender();
  await refreshIterations().catch(() => {});
  toast(next === 'archived' ? `「${project.name}」已归档` : `「${project.name}」已恢复`);
}

async function restoreArchivedProject(projectId, projectName) {
  const result = await call('save_project', { id: projectId, status: 'active' });
  if (!result.ok) {
    toast(result.error || '恢复项目失败', 'error');
    return;
  }
  await loadProjects();
  const project = state.projects.find((entry) => entry.id === projectId) || null;
  if (project) {
    state.projectId = project.id;
    state.project = project;
    resetIterationState();
    saveSetting('last_project', project.id);
  }
  await reloadAndRender();
  await refreshIterations().catch(() => {});
  toast(`「${projectName || '项目'}」已恢复`);
  await renderArchivedProjects();
}

async function askDeleteProject() {
  const project = currentProject();
  if (!project) return false;
  const confirmed = await confirmDialog({
    title: `删除项目「${project.name}」？`,
    message: `${countText() || '这个项目下的工单'}会一起删掉，之后无法恢复。文件夹里的代码不受影响。`,
    okLabel: '删除项目',
  });
  if (!confirmed) return false;
  const result = await call('delete_project', project.id);
  if (!result.ok) {
    if (result.kind === 'coding_active') await showDeleteBlocked(result.error);
    else toast(result.error || '删除失败', 'error');
    return false;
  }
  toast(`已删除项目「${project.name}」`);
  state.projectId = null;
  state.project = null;
  state.selectedId = null;
  state.items = [];
  state.counts = {};
  saveSetting('last_project', '');
  await loadProjects();
  await bootstrap();
  return true;
}

async function openFolder() {
  const project = currentProject();
  if (!project) return;
  const chosenPath = await chooseProjectPath('选择要打开的文件夹');
  if (chosenPath === null) return;
  const result = await call('open_folder', project.id, chosenPath);
  if (!result.ok) toast(result.error || '目录打不开', 'info');
}

// ── 交互：工单 ────────────────────────────────────────────

function selectItem(itemId) {
  if (state.selectedId === itemId) return;
  state.selectedId = itemId;
  state.selectedByType[state.type] = itemId;
  renderList();
  renderDetail();
  syncBoardSelection();
  syncCalendarSelection();
  const row = el.itemRows.querySelector(`tr[data-id="${itemId}"]`);
  if (row) row.focus();
}

async function setStatusFilter(status) {
  state.status = state.status === status ? 'all' : status;
  await reloadAndRender();
}

async function setPriorityFilter(priority) {
  state.priority = state.priority === priority ? 'all' : priority;
  await reloadAndRender();
}

async function setType(key) {
  if (key === state.type) return;
  if (state.selectedId) state.selectedByType[state.type] = state.selectedId;
  state.type = key;
  state.selectedId = state.selectedByType[key] || null;
  state.items = [];
  state.stats = {};
  state.overallStats = {};
  renderTabs();
  renderTypeText();
  await reloadAndRender();
}

/** 完成前的验收门禁：未通过项与仍在运行的编码任务列出来，确认后才切换（只提示，不强制拦截）。 */
async function confirmItemGate(item, status) {
  if (statusRole(status) !== 'done') return true;
  const gate = await call('check_item_gate', item.id);
  if (!gate.ok || !gate.blocked) return true;
  const lines = gate.blockers.map((entry) => (
    entry.kind === 'coding_task'
      ? `· 编码任务 ${entry.title}（${entry.state_label}），可在后台任务列表查看或取消`
      : `· ${entry.ref} ${entry.title}（${entry.state_label}）`
  ));
  return confirmDialog({
    title: `还有 ${gate.blockers.length} 项未通过，仍然完成 ${item.ref}？`,
    message: lines.join('\n'),
    okLabel: '仍然完成',
  });
}

async function changeStatus(itemId, status) {
  const item = findItem(itemId);
  if (!item || item.status === status) return;
  if (!(await confirmItemGate(item, status))) return;
  const result = await call('set_work_item_status', itemId, status);
  if (!result.ok) {
    // 目标状态被删（并发）给专属文案；其余失败（含工单状态已变化）刷新列表收敛
    const message = result.field === 'status'
      ? '目标状态不存在，请刷新后重试'
      : (result.error || '工单状态已变化');
    toast(message, 'error');
    await reloadAndRender();
    return;
  }
  state.selectedId = result.item.id;
  state.selectedByType[state.type] = result.item.id;
  await loadProjects();
  await reloadAndRender();
  toast(`状态已改为「${statusLabel(result.item.status)}」`);
}

async function askDeleteItem(itemId) {
  const item = findItem(itemId);
  if (!item) return false;
  const name = typeName(item.type);
  const confirmed = await confirmDialog({
    title: `删除${name} ${item.ref}？`,
    message: `「${item.title}」会被移到本项目的回收站，可以在「配置 → 回收站」里恢复。`,
    okLabel: '移入回收站',
  });
  if (!confirmed) return false;
  const index = state.items.findIndex((entry) => entry.id === itemId);
  const result = await call('delete_work_item', itemId);
  if (!result.ok) {
    if (result.kind === 'coding_active') await showDeleteBlocked(result.error);
    else toast(result.error || '删除失败', 'error');
    return false;
  }
  const next = state.items[index + 1] || state.items[index - 1] || null;
  state.selectedId = next ? next.id : null;
  if (state.selectedByType[state.type] === itemId) {
    state.selectedByType[state.type] = state.selectedId;
  }
  await loadProjects();
  await reloadAndRender();
  toast(`已移入回收站 ${item.ref}`);
  return true;
}

/** 详情底部按钮：针对当前工单打开提示词管理（预览用这条工单）。 */
async function openPromptConfigDialog() {
  const item = currentItem();
  if (!item) return;
  await openPromptManager(item.project_id, item.id, item.prompt_template_id || '');
}

/** 侧栏按钮：只按当前项目管理提示词，不绑定任何工单；没有项目时管理全局默认提示词。 */
async function openPromptFromSidebar() {
  const project = currentProject();
  await openPromptManager(project ? project.id : '', '', '');
}

/**
 * 打开提示词管理。projectId 为空＝管理全局默认提示词（没有项目时）。
 * itemId 只用于工单详情入口的预览；侧栏入口传空＝纯项目级管理。
 */
async function openPromptManager(projectId, itemId, preferId) {
  state.promptGlobal = !projectId;
  state.promptProjectId = projectId || '';
  state.promptItemId = itemId || '';
  state.promptDraft = false;
  state.promptCustomVariables = [];
  state.promptBuiltinVariables = [];
  el.promptError.hidden = true;
  let listResult;
  if (state.promptGlobal) {
    listResult = await call('list_global_prompts');
  } else {
    listResult = await call('list_prompt_templates', projectId);
  }
  if (!listResult.ok) {
    toast(listResult.error || '提示词没有读出来', 'error');
    return;
  }
  state.promptTemplates = listResult.templates || [];
  state.promptBuiltinVariables = listResult.variables || [];
  if (state.promptGlobal) {
    syncPromptPathSelect({ paths: [] });
  } else {
    syncPromptPathSelect(listResult);
    const varsResult = await call('get_project_variables', projectId);
    state.promptCustomVariables = varsResult.ok ? (varsResult.variables || []) : [];
  }
  applyPromptMode();
  updatePromptVarsCount();
  renderPromptVars(promptVariableOptions());
  const previewItem = state.promptItemId ? findItem(state.promptItemId) : null;
  const promptProject = state.projects.find((project) => project.id === state.promptProjectId);
  // 从工单打开时显示编号 + 标题；只管理项目提示词时也别留一行空白
  el.promptContext.textContent = state.promptGlobal
    ? '全局默认提示词（新建项目时套用）'
    : previewItem
      ? `${previewItem.ref} ${previewItem.title}`
      : `${promptProject ? `${promptProject.name} · ` : ''}项目提示词`;
  let selected = preferId || '';
  if (!selected && !state.promptGlobal && state.promptItemId) {
    const preview = findItem(state.promptItemId);
    if (preview) selected = defaultPromptTemplateId(preview.type);
  }
  if (!state.promptTemplates.some((t) => t.id === selected)) {
    selected = state.promptTemplates.length ? state.promptTemplates[0].id : '';
  }
  renderPromptList(selected);
  selectPromptTemplate(selected);
  openDialog(el.promptDialog);
}

/** 按是否全局模式，切换对话框里“新建 / 变量管理 / 预览标题”的显示。 */
function applyPromptMode() {
  const global = state.promptGlobal;
  if (el.promptNewTools) el.promptNewTools.hidden = global;
  if (el.promptVarsManage) el.promptVarsManage.hidden = global;
  updatePromptPreviewChrome();
}

/** 按工单类型找默认提示词（需求→需求默认，缺陷→缺陷默认），找不到就取第一条。 */
function defaultPromptTemplateId(typeKey) {
  const nameMap = { requirement: '需求默认', bug: '缺陷默认' };
  const want = nameMap[typeKey];
  if (want) {
    const found = (state.promptTemplates || []).find((template) => template.name === want);
    if (found) return found.id;
  }
  return state.promptTemplates && state.promptTemplates.length ? state.promptTemplates[0].id : '';
}

/** 渲染左侧提示词列表；点击切到对应提示词，新建草稿排在末尾。 */
function renderPromptList(selectedId) {
  const items = (state.promptTemplates || []).map((template) => {
    const li = document.createElement('li');
    li.className = 'prompt-list__item' + (template.id === selectedId ? ' is-active' : '');
    li.dataset.id = template.id;
    const name = document.createElement('span');
    name.className = 'prompt-list__name';
    name.textContent = template.name;
    li.append(name);
    if (template.builtin) {
      const badge = document.createElement('span');
      badge.className = 'prompt-list__badge';
      badge.textContent = '内置';
      li.append(badge);
    }
    li.addEventListener('click', () => selectPromptTemplate(template.id));
    return li;
  });
  if (state.promptDraft) {
    const li = document.createElement('li');
    li.className = 'prompt-list__item is-active is-draft';
    li.dataset.id = PROMPT_DRAFT_ID;
    const name = document.createElement('span');
    name.className = 'prompt-list__name';
    name.textContent = el.promptTemplateName.value.trim() || '新提示词';
    const badge = document.createElement('span');
    badge.className = 'prompt-list__badge';
    badge.textContent = '未保存';
    li.append(name, badge);
    items.push(li);
  }
  el.promptList.replaceChildren(...items);
}

function currentPromptTemplate() {
  return (state.promptTemplates || []).find((template) => template.id === state.promptSelectedId) || null;
}

/** 选中一条提示词：填到编辑区，内置提示词名称只读、不可删除；草稿走新建编辑态。 */
function selectPromptTemplate(id) {
  state.promptDraft = id === PROMPT_DRAFT_ID;
  state.promptSelectedId = state.promptDraft ? PROMPT_DRAFT_ID : (id || '');
  Array.from(el.promptList.children).forEach((li) => {
    li.classList.toggle('is-active', li.dataset.id === state.promptSelectedId);
  });
  const template = state.promptDraft ? null : currentPromptTemplate();
  const builtin = !!(template && template.builtin);
  el.promptTemplateName.value = template ? template.name : '';
  el.promptTemplateName.disabled = builtin;
  el.promptTemplate.value = template ? (template.content || '') : '';
  el.promptDeleteTemplate.disabled = builtin || !template;
  if (state.promptDraft) {
    el.promptSource.textContent = '新建提示词（尚未保存）';
  } else if (!template) {
    el.promptSource.textContent = '这个项目还没有提示词';
  } else if (template.source === 'file' && template.file_path) {
    el.promptSource.textContent = `来自项目文件：${template.file_path}`;
  } else if (builtin) {
    el.promptSource.textContent = '内置默认提示词';
  } else {
    el.promptSource.textContent = '自定义提示词';
  }
  renderPromptPreview();
}

/** 项目有多个文件夹时，显示「提示词文件目录」下拉，决定 .pjm-harness 落在哪个目录。 */
function syncPromptPathSelect(data) {
  if (!el.promptPathField || !el.promptPathSelect) return;
  const paths = (data && data.paths) || [];
  if (paths.length <= 1) {
    el.promptPathField.hidden = true;
    el.promptPathSelect.replaceChildren();
    return;
  }
  el.promptPathField.hidden = false;
  const selected = (data && data.prompt_path) || paths[0] || '';
  el.promptPathSelect.replaceChildren(
    ...paths.map((path) => new Option(path, path, false, path === selected)),
  );
}

/** 可插入的变量：内置字段变量 + 项目级自定义变量（名称去重，内置优先）。 */
function promptVariableOptions() {
  const options = [];
  const seen = new Set();
  (state.promptBuiltinVariables || []).forEach((entry) => {
    if (seen.has(entry.name)) return;
    seen.add(entry.name);
    options.push({ name: entry.name, hint: entry.hint || '', kind: '内置' });
  });
  (state.promptCustomVariables || []).forEach((entry) => {
    const name = (entry.key || '').trim();
    if (!name || seen.has(name)) return;
    seen.add(name);
    options.push({ name, hint: entry.remark || entry.value || '项目变量', kind: '项目' });
  });
  return options;
}

/** 可用变量做成一排可点的小按钮，点一下把 {{name}} 插到光标处。 */
function renderPromptVars(variables) {
  el.promptVars.replaceChildren(
    ...variables.map((entry) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'prompt-var';
      button.textContent = `{{${entry.name}}}`;
      button.title = entry.hint || '';
      button.addEventListener('click', () => insertPromptVar(entry.name));
      return button;
    }),
  );
}

function insertPromptVar(name) {
  const area = el.promptTemplate;
  const token = `{{${name}}}`;
  const start = area.selectionStart == null ? area.value.length : area.selectionStart;
  const end = area.selectionEnd == null ? area.value.length : area.selectionEnd;
  area.value = area.value.slice(0, start) + token + area.value.slice(end);
  const caret = start + token.length;
  area.focus();
  area.setSelectionRange(caret, caret);
  renderPromptPreview();
}

/** 项目级变量映射（变量名 → 值），渲染预览用。 */
function promptVariablesMap() {
  const map = {};
  (state.promptCustomVariables || []).forEach((row) => {
    if (row.key) map[row.key] = row.value;
  });
  return map;
}

// ── 输入 {{ 触发的变量下拉 ──────────────────────────────

let promptSuggest = { open: false, items: [], index: 0, start: 0 };

/** 计算 textarea 光标所在的视口坐标，用于定位下拉（用复刻 textarea 样式的镜像 div 测量）。 */
function textareaCaretPoint(area) {
  const div = document.createElement('div');
  const style = window.getComputedStyle(area);
  const copied = [
    'boxSizing', 'borderTopWidth', 'borderRightWidth', 'borderBottomWidth', 'borderLeftWidth',
    'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft', 'fontStyle', 'fontVariant',
    'fontWeight', 'fontSize', 'fontFamily', 'lineHeight', 'letterSpacing', 'textTransform',
    'textIndent', 'wordSpacing', 'tabSize', 'wordWrap', 'overflowWrap',
  ];
  copied.forEach((prop) => { div.style[prop] = style[prop]; });
  div.style.position = 'absolute';
  div.style.visibility = 'hidden';
  div.style.top = '0';
  div.style.left = '0';
  div.style.overflow = 'hidden';
  div.style.whiteSpace = 'pre-wrap';
  div.style.width = `${area.offsetWidth}px`;
  div.textContent = area.value.slice(0, area.selectionStart);
  const marker = document.createElement('span');
  marker.textContent = area.value.slice(area.selectionStart) || '.';
  div.appendChild(marker);
  document.body.appendChild(div);
  const rect = area.getBoundingClientRect();
  const point = {
    top: rect.top + marker.offsetTop - area.scrollTop,
    left: rect.left + marker.offsetLeft - area.scrollLeft,
    lineHeight: parseFloat(style.lineHeight) || 18,
  };
  document.body.removeChild(div);
  return point;
}

/** 光标前若正在输入 {{名称，就按已输入前缀过滤变量并弹出下拉。 */
function updatePromptSuggest() {
  const area = el.promptTemplate;
  if (!el.promptDialog.open) { hidePromptSuggest(); return; }
  const caret = area.selectionStart == null ? area.value.length : area.selectionStart;
  const before = area.value.slice(0, caret);
  const match = /\{+([A-Za-z0-9_]*)$/.exec(before);
  if (!match) { hidePromptSuggest(); return; }
  const prefix = match[1].toLowerCase();
  const items = promptVariableOptions().filter(
    (entry) => !prefix || entry.name.toLowerCase().startsWith(prefix),
  );
  if (!items.length) { hidePromptSuggest(); return; }
  promptSuggest = { open: true, items, index: 0, start: caret - match[0].length };
  renderPromptSuggest();
}

function renderPromptSuggest() {
  const list = el.promptVarSuggest;
  if (!promptSuggest.open) { list.hidden = true; list.replaceChildren(); return; }
  list.replaceChildren(
    ...promptSuggest.items.map((entry, index) => {
      const li = document.createElement('li');
      li.className = 'prompt-var-suggest__item' + (index === promptSuggest.index ? ' is-active' : '');
      const name = document.createElement('code');
      name.textContent = `{{${entry.name}}}`;
      const hint = document.createElement('span');
      hint.className = 'prompt-var-suggest__hint';
      hint.textContent = entry.kind === '项目' ? `项目 · ${entry.hint}` : entry.hint;
      li.append(name, hint);
      li.addEventListener('mousedown', (event) => {
        event.preventDefault();
        applyPromptSuggest(index);
      });
      return li;
    }),
  );
  list.hidden = false;
  const point = textareaCaretPoint(el.promptTemplate);
  list.style.top = `${Math.min(point.top + point.lineHeight + 4, window.innerHeight - 240)}px`;
  list.style.left = `${Math.min(point.left, window.innerWidth - 280)}px`;
}

function hidePromptSuggest() {
  promptSuggest.open = false;
  promptSuggest.items = [];
  if (el.promptVarSuggest) {
    el.promptVarSuggest.hidden = true;
    el.promptVarSuggest.replaceChildren();
  }
}

function movePromptSuggest(delta) {
  if (!promptSuggest.open) return;
  const count = promptSuggest.items.length;
  if (!count) return;
  promptSuggest.index = (promptSuggest.index + delta + count) % count;
  renderPromptSuggest();
}

/** 选中候选项：把光标前的 {{前缀 替换成 {{名称}}。 */
function applyPromptSuggest(index) {
  const entry = promptSuggest.items[index];
  if (!entry) return;
  const area = el.promptTemplate;
  const caret = area.selectionStart == null ? area.value.length : area.selectionStart;
  const token = `{{${entry.name}}}`;
  const text = area.value;
  area.value = text.slice(0, promptSuggest.start) + token + text.slice(caret);
  const next = promptSuggest.start + token.length;
  hidePromptSuggest();
  area.focus();
  area.setSelectionRange(next, next);
  renderPromptPreview();
}

function onPromptTemplateKeydown(event) {
  if (!promptSuggest.open) return;
  if (event.key === 'ArrowDown') {
    event.preventDefault();
    movePromptSuggest(1);
  } else if (event.key === 'ArrowUp') {
    event.preventDefault();
    movePromptSuggest(-1);
  } else if (event.key === 'Enter' || event.key === 'Tab') {
    event.preventDefault();
    applyPromptSuggest(promptSuggest.index);
  } else if (event.key === 'Escape') {
    event.preventDefault();
    hidePromptSuggest();
  }
}

// ── 项目级变量对话框 ────────────────────────────────────

function updatePromptVarsCount() {
  if (!el.promptVarsCount) return;
  const count = (state.promptCustomVariables || []).filter((row) => row.key).length;
  el.promptVarsCount.textContent = `项目级变量：${count} 个`;
}

function openPromptVarsDialog() {
  const projectId = state.promptProjectId;
  if (state.promptGlobal || !projectId) return;
  el.promptVarsError.hidden = true;
  renderPromptVarsRows(state.promptCustomVariables || []);
  openDialog(el.promptVarsDialog);
}

function renderPromptVarsRows(rows) {
  const list = (rows && rows.length) ? rows : [{ key: '', value: '', remark: '' }];
  el.promptVarsRows.replaceChildren(...list.map(buildPromptVarsRow));
}

function buildPromptVarsRow(entry) {
  const row = document.createElement('div');
  row.className = 'prompt-variable-row';
  const key = document.createElement('input');
  key.className = 'field__input prompt-var-key';
  key.placeholder = '变量名（英文/数字/下划线）';
  key.autocomplete = 'off';
  key.value = entry.key || '';
  const value = document.createElement('input');
  value.className = 'field__input prompt-var-value';
  value.placeholder = '值';
  value.value = entry.value || '';
  const remark = document.createElement('input');
  remark.className = 'field__input prompt-var-remark';
  remark.placeholder = '备注';
  remark.value = entry.remark || '';
  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'button button--ghost button--danger-text';
  remove.textContent = '删除';
  remove.addEventListener('click', () => row.remove());
  row.append(key, value, remark, remove);
  return row;
}

function addPromptVarRow() {
  el.promptVarsRows.append(buildPromptVarsRow({ key: '', value: '', remark: '' }));
}

function collectPromptVarsRows() {
  const rows = [];
  el.promptVarsRows.querySelectorAll('.prompt-variable-row').forEach((row) => {
    const key = row.querySelector('.prompt-var-key').value.trim();
    if (!key) return;
    rows.push({
      key,
      value: row.querySelector('.prompt-var-value').value,
      remark: row.querySelector('.prompt-var-remark').value,
    });
  });
  return rows;
}

async function savePromptVars(event) {
  event.preventDefault();
  const projectId = state.promptProjectId;
  if (state.promptGlobal || !projectId) return;
  const rows = collectPromptVarsRows();
  const invalid = rows.find((row) => !/^[A-Za-z_][A-Za-z0-9_]*$/.test(row.key));
  if (invalid) {
    el.promptVarsError.textContent = `变量名只能含英文、数字、下划线，且不能以数字开头：${invalid.key}`;
    el.promptVarsError.hidden = false;
    return;
  }
  el.promptVarsError.hidden = true;
  const result = await busy(el.promptVarsSave, '保存中…', () =>
    call('save_project_variables', projectId, rows),
  );
  if (!result.ok) {
    el.promptVarsError.textContent = result.error || '变量保存失败';
    el.promptVarsError.hidden = false;
    return;
  }
  state.promptCustomVariables = result.variables || [];
  updatePromptVarsCount();
  renderPromptVars(promptVariableOptions());
  closeDialog(el.promptVarsDialog);
  toast('项目级变量已保存');
}

let promptPreviewTimer = null;

/** 防抖后用当前草稿提示词渲染预览；没工单（或全局模式）时直接显示原文。 */
/** 预览区外观：仅工单详情入口有工单可填充；项目级/全局/草稿都显示原始文本。 */
function updatePromptPreviewChrome() {
  const unfilled = state.promptGlobal || state.promptDraft || !state.promptItemId;
  if (el.promptPreview) el.promptPreview.classList.toggle('is-unfilled', unfilled);
  if (el.promptPreviewLabel) {
    el.promptPreviewLabel.textContent = unfilled
      ? '原始文本，未套用工单变量'
      : '已套用当前工单';
  }
}

/** 防抖后用当前草稿提示词渲染预览；没工单（或全局模式/草稿）时直接显示原文（变量名保留）。 */
function renderPromptPreview() {
  updatePromptPreviewChrome();
  if (promptPreviewTimer) clearTimeout(promptPreviewTimer);
  promptPreviewTimer = setTimeout(async () => {
    if (!el.promptDialog.open) return;
    const content = el.promptTemplate.value;
    const itemId = state.promptItemId;
    if (state.promptGlobal || state.promptDraft || !itemId) {
      el.promptPreview.textContent = content || '（提示词为空）';
      return;
    }
    const result = await call('preview_item_prompt', itemId, content, promptVariablesMap());
    if (!result.ok) {
      el.promptPreview.textContent = result.error || '预览失败';
      return;
    }
    el.promptPreview.textContent = result.content || '（提示词为空）';
  }, 150);
}

function showPromptError(message) {
  el.promptError.textContent = message || '';
  el.promptError.hidden = !message;
}

/** 重新拉取提示词池并选中指定条（找不到就选第一条）。 */
async function reloadPromptTemplates(projectId, selectId) {
  state.promptDraft = false;
  const listResult = await call('list_prompt_templates', projectId);
  state.promptTemplates = listResult.ok ? (listResult.templates || []) : [];
  if (listResult.ok) syncPromptPathSelect(listResult);
  let target = selectId || '';
  if (!state.promptTemplates.some((template) => template.id === target)) {
    target = state.promptTemplates.length ? state.promptTemplates[0].id : '';
  }
  renderPromptList(target);
  selectPromptTemplate(target);
}

async function reloadPromptGlobal(selectId) {
  state.promptDraft = false;
  const listResult = await call('list_global_prompts');
  state.promptTemplates = listResult.ok ? (listResult.templates || []) : [];
  state.promptBuiltinVariables = listResult.ok ? (listResult.variables || []) : [];
  let target = selectId || '';
  if (!state.promptTemplates.some((t) => t.id === target)) {
    target = state.promptTemplates.length ? state.promptTemplates[0].id : '';
  }
  renderPromptList(target);
  selectPromptTemplate(target);
}

async function savePromptConfig(event) {
  event.preventDefault();
  const name = el.promptTemplateName.value.trim();
  if (!name) {
    showPromptError('请填写提示词名称');
    el.promptTemplateName.focus();
    return;
  }
  el.promptError.hidden = true;
  const content = el.promptTemplate.value;
  if (state.promptGlobal) {
    const globalResult = await busy(el.promptSave, '保存中…', () =>
      call('save_global_prompt', state.promptSelectedId || '', content),
    );
    if (!globalResult.ok) {
      showPromptError(globalResult.error || '保存失败');
      return;
    }
    toast('全局默认提示词已保存');
    await reloadPromptGlobal(state.promptSelectedId);
    return;
  }
  const projectId = state.promptProjectId;
  if (!projectId) return;
  const creating = state.promptDraft;
  const result = await busy(el.promptSave, '保存中…', () =>
    call('save_prompt_template', projectId, creating ? '' : state.promptSelectedId, name, content),
  );
  if (!result.ok) {
    showPromptError(result.error || '保存失败');
    return;
  }
  if (result.template && result.template.file_error) toast(result.template.file_error, 'error');
  toast(creating ? `已创建提示词「${name}」` : '提示词已保存');
  await reloadPromptTemplates(projectId, result.template ? result.template.id : '');
}

/** 点「新建提示词」：进入空白草稿编辑态，点保存时才真正落库。 */
function createPromptTemplate() {
  if (state.promptGlobal || !state.promptProjectId) return;
  state.promptDraft = true;
  el.promptTemplateName.value = '';
  renderPromptList(PROMPT_DRAFT_ID);
  selectPromptTemplate(PROMPT_DRAFT_ID);
  el.promptTemplateName.focus();
}

/** 删除当前选中项（内置不可删）；引用它的工单会回退到按类型默认。 */
async function deletePromptTemplate() {
  if (state.promptGlobal) return;
  const projectId = state.promptProjectId;
  const template = currentPromptTemplate();
  if (!projectId || !template) return;
  if (template.builtin) {
    toast('内置提示词不能删除', 'error');
    return;
  }
  const confirmed = await confirmDialog({
    title: `删除提示词「${template.name}」？`,
    message: '引用它的工单会回退到按类型默认的提示词。',
  });
  if (!confirmed) return;
  const result = await call('delete_prompt_template', template.id);
  if (!result.ok) {
    toast(result.error || '删除失败', 'error');
    return;
  }
  toast('已删除该提示词');
  await reloadPromptTemplates(projectId, '');
}

async function writeClipboard(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (error) {
    console.error(error);
  }
  // 兜底：pywebview 里 navigator.clipboard 有时不可用
  const area = document.createElement('textarea');
  area.value = text;
  area.setAttribute('readonly', 'true');
  area.style.position = 'fixed';
  area.style.opacity = '0';
  document.body.append(area);
  area.select();
  let ok = false;
  try {
    ok = document.execCommand('copy');
  } catch (error) {
    console.error(error);
  }
  area.remove();
  return ok;
}

// ── 导出 ──────────────────────────────────────────────────

function downloadText(filename, content) {
  const url = URL.createObjectURL(new Blob([content], { type: 'text/markdown' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function saveExport(filename, content) {
  const saved = await call('save_text', filename, content);
  if (!saved.ok) {
    if (saved.unsupported) {
      downloadText(filename, content);
      toast(`已下载 ${filename}`);
      return;
    }
    toast(saved.error || '文件没有写出去', 'error');
    return;
  }
  if (saved.saved) toast(`已导出到 ${saved.path}`);
}

async function exportWorkItem(item) {
  if (!item) return;
  const result = await call('export_work_item', item.id);
  if (!result.ok) {
    toast(result.error || '导出失败', 'error');
    return;
  }
  await saveExport(result.filename, result.content);
}

async function exportProject() {
  if (!state.projectId) return;
  const result = await call('export_project', state.projectId);
  if (!result.ok) {
    toast(result.error || '导出失败', 'error');
    return;
  }
  await saveExport(result.filename, result.content);
}

// ── 对话框：项目 ──────────────────────────────────────────

const projectDialog = { editingId: null };

function buildChoices(container, choices, onSelect) {
  container.replaceChildren(
    ...choices.map((choice) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.dataset.value = choice.value;
      button.setAttribute('role', 'radio');
      button.setAttribute('aria-checked', String(Boolean(choice.selected)));
      if (choice.icon) button.append(icon(choice.icon));
      button.append(document.createTextNode(choice.label));
      button.addEventListener('click', () => {
        container
          .querySelectorAll('[role="radio"]')
          .forEach((node) => node.setAttribute('aria-checked', String(node === button)));
        onSelect(choice.value);
      });
      return button;
    }),
  );
}

function choiceValue(container, fallback) {
  const active = container.querySelector('[role="radio"][aria-checked="true"]');
  return active ? active.dataset.value : fallback;
}

function relabelPathEditor(container) {
  const rows = [...container.querySelectorAll('.path-editor__row')];
  rows.forEach((row, index) => {
    const tag = row.querySelector('.path-editor__default');
    if (tag) tag.textContent = index === 0 ? '默认' : '';
    // 只剩一行时禁用「移除」：删掉它也只是清空并补回一个空行，禁用更不让人困惑
    const remove = row.querySelector('.path-editor__remove');
    if (remove) {
      const onlyOne = rows.length === 1;
      remove.disabled = onlyOne;
      remove.title = onlyOne ? '至少保留一行；清空输入框即可取消这个路径' : '移除这个文件夹';
    }
  });
}

function buildPathRow(container, value, ids = null) {
  const row = document.createElement('div');
  row.className = 'path-editor__row';
  const input = document.createElement('input');
  input.className = 'field__input path-editor__input';
  input.type = 'text';
  input.value = value || '';
  input.placeholder = 'D:\\code\\my-project';
  input.autocomplete = 'off';
  input.spellcheck = false;
  if (ids && ids.inputId) input.id = ids.inputId;
  const tag = document.createElement('span');
  tag.className = 'path-editor__default';
  row.append(input, tag);
  const moveUp = document.createElement('button');
  moveUp.type = 'button';
  moveUp.className = 'button button--ghost path-editor__move';
  moveUp.textContent = '↑';
  moveUp.title = '上移';
  moveUp.setAttribute('aria-label', '上移这个文件夹');
  moveUp.addEventListener('click', guard(() => movePathRow(container, row, -1)));
  const moveDown = document.createElement('button');
  moveDown.type = 'button';
  moveDown.className = 'button button--ghost path-editor__move';
  moveDown.textContent = '↓';
  moveDown.title = '下移';
  moveDown.setAttribute('aria-label', '下移这个文件夹');
  moveDown.addEventListener('click', guard(() => movePathRow(container, row, 1)));
  row.append(moveUp, moveDown);
  if (state.hasDialogs) {
    const browse = document.createElement('button');
    browse.type = 'button';
    browse.className = 'button button--ghost';
    browse.textContent = '浏览…';
    if (ids && ids.browseId) browse.id = ids.browseId;
    browse.addEventListener(
      'click',
      guard(async () => {
        const result = await call('pick_folder', input.value.trim());
        if (result && result.ok && result.path) input.value = result.path;
      }),
    );
    row.append(browse);
  }
  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'button button--ghost button--danger-text';
  remove.textContent = '移除';
  remove.addEventListener(
    'click',
    guard(() => {
      row.remove();
      if (!container.querySelector('.path-editor__row')) addPathRow(container);
      relabelPathEditor(container);
    }),
  );
  row.append(remove);
  return row;
}

/** 把某个路径行上移（dir=-1）或下移（dir=1）；越界时不动。移动后第一个行即默认路径。 */
function movePathRow(container, row, dir) {
  const rows = [...container.querySelectorAll('.path-editor__row')];
  const index = rows.indexOf(row);
  const target = index + dir;
  if (target < 0 || target >= rows.length) return;
  if (dir < 0) container.insertBefore(row, rows[target]);
  else container.insertBefore(rows[target], row);
  relabelPathEditor(container);
}

function addPathRow(container) {
  const row = buildPathRow(container, '');
  container.append(row);
  relabelPathEditor(container);
  return row;
}

function renderPathEditor(container, paths, ids = null) {
  const list = Array.isArray(paths) && paths.length ? paths.slice() : [''];
  container.replaceChildren(...list.map((value, index) => buildPathRow(container, value, index === 0 ? ids : null)));
  relabelPathEditor(container);
}

function collectPathEditor(container) {
  return [...container.querySelectorAll('.path-editor__input')]
    .map((input) => input.value.trim())
    .filter((value) => value);
}

/** 需要文件夹路径的操作在项目有多个路径时，先弹一个选择框；只有一个就直接用它，没有就返回空串。
 *  返回 Promise<string|null>：选了返回路径，取消返回 null。 */
function chooseProjectPath(title = '') {
  const project = state.project || {};
  const list = project.paths && project.paths.length
    ? project.paths.slice()
    : project.path ? [project.path] : [];
  if (list.length <= 1) return Promise.resolve(list[0] || '');
  return new Promise((resolve) => {
    el.projectPathPickerList.replaceChildren(
      ...list.map((path, index) => {
        const li = document.createElement('li');
        const label = document.createElement('label');
        label.className = 'vibe-tool';
        const radio = document.createElement('input');
        radio.type = 'radio';
        radio.name = 'project-path-pick';
        radio.value = path;
        if (index === 0) radio.checked = true;
        const name = document.createElement('span');
        name.className = 'vibe-tool__name';
        name.textContent = path;
        label.append(radio, name);
        if (index === 0) {
          const meta = document.createElement('span');
          meta.className = 'pick-meta';
          meta.textContent = '默认';
          label.append(meta);
        }
        li.append(label);
        return li;
      }),
    );
    el.projectPathPicker.querySelector('.dialog__title').textContent = title || '选择文件夹';
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      el.projectPathPickerOk.removeEventListener('click', onOk);
      el.projectPathPickerCancel.removeEventListener('click', onCancel);
      el.projectPathPicker.removeEventListener('close', onClose);
      if (el.projectPathPicker.open) el.projectPathPicker.close();
      resolve(value);
    };
    const onOk = () => {
      const checked = el.projectPathPickerList.querySelector('input:checked');
      finish(checked ? checked.value : '');
    };
    const onCancel = () => finish(null);
    const onClose = () => finish(null);
    el.projectPathPickerOk.addEventListener('click', onOk);
    el.projectPathPickerCancel.addEventListener('click', onCancel);
    el.projectPathPicker.addEventListener('close', onClose);
    openDialog(el.projectPathPicker);
  });
}

function openProjectDialog(project) {
  projectDialog.editingId = project ? project.id : null;
  el.projectForm.reset();
  el.projectNameError.hidden = true;
  el.projectSummary.hidden = true;
  el.projectDialogTitle.textContent = project ? '编辑项目' : '新建项目';
  el.projectSubmit.textContent = project ? '保存项目' : '创建项目';
  el.projectName.value = project ? project.name : '';
  const projectPaths = project
    ? (project.paths && project.paths.length ? project.paths : project.path ? [project.path] : [])
    : [];
  renderPathEditor(el.projectPathEditor, projectPaths, { inputId: 'project-path', browseId: 'project-browse' });
  el.projectDesc.value = project ? project.description : '';
  buildChoices(
    el.projectStatusGroup,
    PROJECT_STATUSES.map((status) => ({
      value: status,
      label: PROJECT_STATUS_LABELS[status],
      icon: PROJECT_STATUS_ICON[status],
      selected: (project ? project.status : 'active') === status,
    })),
    () => {},
  );
  openDialog(el.projectDialog);
  el.projectName.focus();
  if (project) el.projectName.select();
}

// ── 对话框：工单 ──────────────────────────────────────────

const itemDialog = {
  editingId: null,
  typeKey: 'requirement',
  refFiles: [], // 已关联的参考文档（后端返回的 file 对象，带 id）
  newPaths: [], // 对话框里新选、尚未登记的本地路径
  removedIds: new Set(), // 编辑模式下被 × 掉、待保存时解除关联的 file_id
};

/** 工单对话框里的参考文档 chips：已关联的和新选的混排，× 仅做本地移除，保存时才落库。 */
function renderItemFiles() {
  const chips = [];
  for (const file of itemDialog.refFiles) {
    const li = document.createElement('li');
    li.className = 'chip';
    const text = document.createElement('span');
    text.textContent = file.name || file.vpath;
    li.append(text);
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'chip__remove';
    remove.setAttribute('aria-label', `移除参考文档 ${text.textContent}`);
    remove.textContent = '×';
    remove.addEventListener('click', () => {
      itemDialog.removedIds.add(file.id);
      itemDialog.refFiles = itemDialog.refFiles.filter((entry) => entry.id !== file.id);
      renderItemFiles();
    });
    li.append(remove);
    chips.push(li);
  }
  for (const path of itemDialog.newPaths) {
    const li = document.createElement('li');
    li.className = 'chip';
    const text = document.createElement('span');
    text.textContent = path.split(/[\\/]/).pop() || path;
    text.title = path;
    li.append(text);
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'chip__remove';
    remove.setAttribute('aria-label', `移除 ${text.textContent}`);
    remove.textContent = '×';
    remove.addEventListener('click', () => {
      itemDialog.newPaths = itemDialog.newPaths.filter((entry) => entry !== path);
      renderItemFiles();
    });
    li.append(remove);
    chips.push(li);
  }
  if (!chips.length) {
    const li = document.createElement('li');
    li.className = 'chip chip--empty';
    li.textContent = '暂无参考文档';
    chips.push(li);
  }
  el.itemFiles.replaceChildren(...chips);
}

/** 多选文件后并入待登记列表（按路径去重，已关联同路径的不再重复）。 */
function addItemFilePaths(paths) {
  const known = new Set([
    ...itemDialog.newPaths,
    ...itemDialog.refFiles.map((file) => file.path),
  ]);
  for (const path of paths || []) {
    if (path && !known.has(path)) {
      itemDialog.newPaths.push(path);
      known.add(path);
    }
  }
  renderItemFiles();
}

/** 拉取当前项目的提示词池，缓存到 state.promptTemplates。 */
async function loadPromptTemplates(projectId) {
  if (!projectId) {
    state.promptTemplates = [];
    return state.promptTemplates;
  }
  const result = await call('list_prompt_templates', projectId);
  state.promptTemplates = result.ok ? (result.templates || []) : [];
  return state.promptTemplates;
}

/** 工单对话框里「提示词」下拉：列出项目提示词池；选中项默认由调用方决定。 */
function buildItemPromptTemplateOptions(selectedId) {
  const options = (state.promptTemplates || []).map((template) =>
    new Option(template.builtin ? `${template.name}（内置）` : template.name, template.id, false,
      template.id === selectedId));
  if (!options.length) options.push(new Option('（没有可用提示词）', '', false, true));
  el.itemPromptTemplate.replaceChildren(...options);
}

async function openItemDialog(itemId) {
  const item = itemId ? findItem(itemId) : null;
  if (itemId && !item) return;
  itemDialog.editingId = item ? item.id : null;
  itemDialog.typeKey = item ? item.type : state.type;
  const name = typeName(itemDialog.typeKey);
  const text = typeText(itemDialog.typeKey);

  el.itemForm.reset();
  clearFieldError(el.itemTitle, el.itemTitleError);
  clearFieldError(el.itemEndAt, el.itemEndAtError);
  el.itemSummary.hidden = true;
  el.itemDialogTitle.textContent = item ? `编辑${name} ${item.ref}` : `新增${name}`;
  el.itemSubmit.textContent = item ? '保存' : `保存${name}`;
  el.itemContext.textContent = item
    ? `创建于 ${item.created_at}`
    : state.project
      ? state.project.name
      : '';
  el.itemTitle.value = item ? item.title : '';
  el.itemStartAt.value = item ? item.start_at : '';
  el.itemEndAt.value = item ? item.end_at : '';
  el.itemDesc.value = item ? item.description : '';
  el.itemOutcome.value = item ? item.outcome : '';
  el.itemDescLabel.textContent = text.detail;
  el.itemDescHint.textContent = text.detailHint;
  el.itemOutcomeLabel.textContent = text.extra;
  el.itemOutcomeHint.textContent = text.extraHint;

  itemDialog.refFiles = [];
  itemDialog.newPaths = [];
  itemDialog.removedIds = new Set();
  renderItemFiles();
  if (item) {
    call('list_item_files', item.id).then((listed) => {
      if (listed.ok && itemDialog.editingId === item.id) {
        itemDialog.refFiles = listed.files || [];
        renderItemFiles();
      }
    });
  }

  buildChoices(
    el.itemStatusGroup,
    (state.statuses || []).map((entry) => ({
      value: entry.key,
      label: entry.label,
      icon: STATUS_ICON[entry.role] || 'i-todo',
      selected: (item ? item.status : defaultStatusKey()) === entry.key,
    })),
    () => {},
  );
  buildChoices(
    el.itemPriorityGroup,
    PRIORITIES.map((priority) => ({
      value: priority,
      label: PRIORITY_LABELS[priority],
      icon: PRIORITY_ICON[priority],
      selected: (item ? item.priority : 'medium') === priority,
    })),
    () => {},
  );

  await loadPromptTemplates(state.projectId);
  const selectedTemplate = item
    ? (item.prompt_template_id || '')
    : defaultPromptTemplateId(itemDialog.typeKey);
  buildItemPromptTemplateOptions(selectedTemplate);

  // 仅“新建”且禅道已连接时才显示“从禅道同步”入口
  el.itemZentaoSync.hidden = !(state.zentao.connected && !item);
  openDialog(el.itemDialog);
  el.itemTitle.focus();
  if (item) el.itemTitle.select();
}

// ── 对话框：工单类型 ──────────────────────────────────────

const typeDialog = { editingKey: null, selectedColor: '' };

function renderTypeList() {
  el.typeList.replaceChildren(
    ...state.types.map((type) => {
      const row = document.createElement('li');
      row.className = 'type-row';
      row.dataset.key = type.key;
      row.innerHTML = String(
        html`<span class="type-row__main"
          ><span class="type-row__name">${type.name}</span
          ><span class="type-row__meta"
            >${type.prefix}-001${type.builtin ? '　·　内置' : ''}</span
          ></span
        >`,
      );
      row.insertBefore(typeDot(type.key), row.firstChild);
      const actions = document.createElement('span');
      actions.className = 'type-row__actions';

      const edit = document.createElement('button');
      edit.type = 'button';
      edit.className = 'button button--ghost';
      edit.dataset.action = 'edit';
      edit.textContent = '编辑';
      edit.setAttribute('aria-label', `编辑类型 ${type.name}`);
      edit.addEventListener('click', () => openTypeDialog(type.key));
      actions.append(edit);

      if (!type.builtin) {
        const remove = document.createElement('button');
        remove.type = 'button';
  remove.className = 'button button--ghost button--danger-text path-editor__remove';
        remove.dataset.action = 'delete';
        remove.textContent = '删除';
        remove.setAttribute('aria-label', `删除类型 ${type.name}`);
        remove.addEventListener('click', guard(() => askDeleteType(type.key)));
        actions.append(remove);
      }

      row.append(actions);
      return row;
    }),
  );
}

/** 从工单类型入口进来：打开设置页并切到「类型」分类。 */
function openTypesDialog() {
  openSettingsPage('types');
}

function openTypeDialog(key) {
  const type = key ? typeDef(key) : null;
  typeDialog.editingKey = type ? type.key : null;
  typeDialog.selectedColor = (type && type.color) || nextFreeTypeColor();
  el.typeForm.reset();
  el.typeNameError.hidden = true;
  el.typePrefixError.hidden = true;
  el.typeSummary.hidden = true;
  el.typeDialogTitle.textContent = type ? `编辑类型「${type.name}」` : '新建工单类型';
  el.typeName.value = type ? type.name : '';
  el.typePrefix.value = type ? type.prefix : '';
  el.typeDetail.value = type ? type.detail_title : '';
  el.typeExtra.value = type ? type.extra_title : '';
  renderColorPalette();
  openDialog(el.typeDialog);
  el.typeName.focus();
  if (type) el.typeName.select();
}

/** 把类型调色板画进对话框，选中当前 selectedColor；色块颜色用 style.background 设置。 */
function renderColorPalette() {
  if (!el.typeColorPalette) return;
  const palette = state.typeColors.length ? state.typeColors : TYPE_PALETTE_FALLBACK;
  el.typeColorPalette.replaceChildren(
    ...palette.map((color) => {
      const swatch = document.createElement('button');
      swatch.type = 'button';
      swatch.className = 'color-swatch';
      swatch.style.background = color;
      swatch.dataset.color = color;
      swatch.setAttribute('role', 'radio');
      swatch.setAttribute('aria-checked', String(color === typeDialog.selectedColor));
      swatch.setAttribute('aria-label', `类型颜色 ${color}`);
      swatch.addEventListener('click', () => {
        typeDialog.selectedColor = color;
        renderColorPalette();
      });
      return swatch;
    }),
  );
}

async function askDeleteType(key) {
  const type = typeDef(key);
  if (!type) return false;
  const count = state.counts[key] || 0;
  if (count) {
    toast(`「${type.name}」下还有 ${count} 条工单，先处理掉它们再删这个类型`, 'error');
    return false;
  }
  const confirmed = await confirmDialog({
    title: `删除类型「${type.name}」？`,
    message: '标签页里就不会再有它了。已经建好的工单不受影响。',
    okLabel: '删除类型',
  });
  if (!confirmed) return false;
  const result = await call('delete_item_type', key);
  if (!result.ok) {
    toast(result.error || '删除失败', 'error');
    return false;
  }
  applyTypes(result.types);
  renderTypeList();
  await reloadAndRender();
  toast(`已删除类型「${type.name}」`);
  return true;
}

// ── 对话框：测试用例 ──────────────────────────────────────

const caseDialog = { editingId: null };

function renumberSteps() {
  Array.from(el.stepEditor.children).forEach((row, index) => {
    row.querySelector('.step-row__no').textContent = String(index + 1);
    const remove = row.querySelector('[data-action="remove-step"]');
    if (remove) remove.setAttribute('aria-label', `删除第 ${index + 1} 步`);
  });
}

/** 加一行步骤，返回“操作”那个输入框，方便接着聚焦。 */
function addStepRow(step) {
  const row = document.createElement('div');
  row.className = 'step-row';

  const no = document.createElement('span');
  no.className = 'step-row__no';

  const action = document.createElement('input');
  action.className = 'field__input';
  action.type = 'text';
  action.maxLength = 500;
  action.placeholder = '操作';
  action.dataset.field = 'action';
  action.setAttribute('aria-label', '这一步做什么');
  action.value = step && step.action ? step.action : '';

  const expected = document.createElement('input');
  expected.className = 'field__input';
  expected.type = 'text';
  expected.maxLength = 500;
  expected.placeholder = '预期结果';
  expected.dataset.field = 'expected';
  expected.setAttribute('aria-label', '预期看到什么');
  expected.value = step && step.expected ? step.expected : '';

  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'icon-button button--danger-text';
  remove.dataset.action = 'remove-step';
  remove.append(icon('i-trash'));
  remove.addEventListener('click', () => {
    row.remove();
    renumberSteps();
  });

  row.append(no, action, expected, remove);
  el.stepEditor.append(row);
  renumberSteps();
  return action;
}

/** 把编辑框里的步骤按顺序读出来；空行交给后端丢掉。 */
function readSteps() {
  return Array.from(el.stepEditor.children).map((row) => ({
    action: row.querySelector('[data-field="action"]').value,
    expected: row.querySelector('[data-field="expected"]').value,
  }));
}

function openCaseDialog(caseId) {
  const entry = caseId ? state.cases.find((row) => row.id === caseId) : null;
  if (caseId && !entry) return;
  caseDialog.editingId = entry ? entry.id : null;

  el.caseForm.reset();
  el.stepEditor.replaceChildren();
  clearFieldError(el.caseTitleInput, el.caseTitleError);
  el.caseSummary.hidden = true;
  el.caseDialogTitle.textContent = entry ? `编辑用例 ${entry.ref}` : '新增用例';
  el.caseSubmit.textContent = entry ? '保存' : '保存用例';
  el.caseContext.textContent = entry
    ? `创建于 ${entry.created_at}`
    : state.project
      ? state.project.name
      : '';
  el.caseTitleInput.value = entry ? entry.title : '';
  el.casePreconditionInput.value = entry ? entry.precondition : '';

  buildChoices(
    el.casePriorityGroup,
    PRIORITIES.map((priority) => ({
      value: priority,
      label: PRIORITY_LABELS[priority],
      icon: PRIORITY_ICON[priority],
      selected: (entry ? entry.priority : 'medium') === priority,
    })),
    () => {},
  );
  buildChoices(
    el.caseStatusGroup,
    TEST_CASE_STATUSES.map((status) => ({
      value: status,
      label: TEST_CASE_STATUS_LABELS[status],
      icon: status === 'ready' ? 'i-done' : status === 'draft' ? 'i-todo' : 'i-cancelled',
      selected: (entry ? entry.status : 'ready') === status,
    })),
    () => {},
  );

  const steps = entry && entry.steps.length ? entry.steps : [null];
  steps.forEach((step) => addStepRow(step));

  openDialog(el.caseDialog);
  el.caseTitleInput.focus();
  if (entry) el.caseTitleInput.select();
}

// ── 对话框：测试计划 ──────────────────────────────────────

const planDialog = { editingId: null };

function updatePlanCaseCount() {
  const checked = el.planCases.querySelectorAll('input:checked').length;
  el.planCaseCount.textContent = checked ? `已选 ${checked} 条` : '还没选';
}

function renderPlanCasePicker(selectedIds) {
  const chosen = new Set(selectedIds || []);
  el.planCases.replaceChildren();
  if (!state.cases.length) {
    const empty = document.createElement('p');
    empty.className = 'pick pick--empty';
    empty.textContent = '先到用例库建几条用例，计划才有得挑。';
    el.planCases.append(empty);
    el.planCaseCount.textContent = '';
    return;
  }
  state.cases.forEach((entry) => {
    const label = document.createElement('label');
    label.className = 'pick';
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.value = entry.id;
    box.checked = chosen.has(entry.id);
    box.dataset.ref = entry.ref;
    box.addEventListener('change', updatePlanCaseCount);
    label.append(box);
    label.insertAdjacentHTML(
      'beforeend',
      String(
        html`<span class="pick__ref">${entry.ref}</span
          ><span class="pick__title">${entry.title}</span
          ><span class="pick__state">${entry.status_label}</span>`,
      ),
    );
    el.planCases.append(label);
  });
  updatePlanCaseCount();
}

function pickedCaseIds() {
  return Array.from(el.planCases.querySelectorAll('input:checked')).map((box) => box.value);
}

function openPlanDialog(planId) {
  const plan = planId ? state.plans.find((row) => row.id === planId) : null;
  if (planId && !plan) return;
  planDialog.editingId = plan ? plan.id : null;

  el.planForm.reset();
  clearFieldError(el.planNameInput, el.planNameError);
  clearFieldError(el.planEnd, el.planEndError);
  el.planSummary.hidden = true;
  el.planDialogTitle.textContent = plan ? `编辑计划「${plan.name}」` : '新建测试计划';
  el.planSubmit.textContent = plan ? '保存' : '保存计划';
  el.planContext.textContent = plan
    ? `创建于 ${plan.created_at}`
    : state.project
      ? state.project.name
      : '';
  el.planNameInput.value = plan ? plan.name : '';
  el.planStart.value = plan ? plan.start_at : '';
  el.planEnd.value = plan ? plan.end_at : '';
  el.planDescInput.value = plan ? plan.description : '';

  buildChoices(
    el.planStatusGroup,
    TEST_PLAN_STATUSES.map((status) => ({
      value: status,
      label: TEST_PLAN_STATUS_LABELS[status],
      icon: status === 'done' ? 'i-done' : status === 'running' ? 'i-progress' : 'i-todo',
      selected: (plan ? plan.status : 'pending') === status,
    })),
    () => {},
  );

  // 只有在详情面板里编辑时手上才有这份执行清单，其余情况按空集开始勾
  const selected = plan && state.plan && state.plan.id === plan.id ? state.runs.map((run) => run.case_id) : [];
  renderPlanCasePicker(selected);

  openDialog(el.planDialog);
  el.planNameInput.focus();
  if (plan) el.planNameInput.select();
}

/** 用例详情里的“加入计划”：挑一个已有计划，把这条用例追加进去。 */
function addCaseToPlan() {
  const entry = currentCase();
  if (!entry) return;
  if (!state.plans.length) {
    toast('还没有测试计划，先建一个');
    openPlanDialog(null);
    return;
  }
  openMenu(
    el.casePlan,
    state.plans.map((plan) => ({
      label: plan.name,
      icon: 'i-layers',
      onSelect: () => {
        appendCaseToPlan(entry, plan);
      },
    })),
  );
}

async function appendCaseToPlan(entry, plan) {
  const runs = await call('list_test_runs', plan.id);
  if (!runs.ok) {
    toast(runs.error || '计划没有读到', 'error');
    return;
  }
  const ids = runs.runs.map((run) => run.case_id);
  if (ids.includes(entry.id)) {
    toast(`${entry.ref} 已经在这个计划里了`);
    return;
  }
  ids.push(entry.id);
  const done = await call('set_plan_cases', plan.id, ids);
  if (!done.ok) {
    toast(done.error || '加不进这个计划', 'error');
    return;
  }
  await refreshTests();
  toast(`${entry.ref} 已加入「${plan.name}」`);
}

// ── 事件绑定 ──────────────────────────────────────────────

function isTypingTarget(target) {
  if (!target) return false;
  const tag = target.tagName;
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable;
}

function anyDialogOpen() {
  return Array.from(document.querySelectorAll('dialog')).some((dialog) => dialog.open);
}

function bind() {
  bindDetailResizer();

  // 主题与设置
  el.themeToggle.addEventListener('click', () => {
    const next = themeMode === 'system' ? 'light' : themeMode === 'light' ? 'dark' : 'system';
    applyTheme(next === 'system' ? null : next);
    saveSetting('theme', next === 'system' ? '' : next);
  });
  // 跟随系统期间，操作系统深浅色一变就实时重算根元素上的 data-theme
  const themeMedia = window.matchMedia('(prefers-color-scheme: dark)');
  const onSystemThemeChange = () => {
    if (themeMode === 'system') applyTheme(null);
  };
  if (themeMedia.addEventListener) themeMedia.addEventListener('change', onSystemThemeChange);
  else if (themeMedia.addListener) themeMedia.addListener(onSystemThemeChange);

  // 关窗前拦住未保存的配置修改（浏览器模式；窗口模式由应用自己的确认框覆盖切换路径）
  window.addEventListener('beforeunload', (event) => {
    if (!configHasUnsavedChanges()) return;
    event.preventDefault();
    event.returnValue = '';
  });

  el.openSettings.addEventListener('click', () => openSettingsPage());
  el.settingsBack.addEventListener('click', () => closeSettingsPage());
  el.openOverview.addEventListener('click', () => guard(setView)('overview'));
  el.overviewViews.addEventListener('click', (event) => {
    const button = event.target.closest('[data-overview-view]');
    if (!button) return;
    state.overviewView = button.dataset.overviewView;
    for (const item of el.overviewViews.querySelectorAll('[data-overview-view]')) {
      item.setAttribute('aria-pressed', String(item === button));
    }
    renderOverview();
  });
  el.overviewStatus.addEventListener('change', () => {
    state.overviewStatus = el.overviewStatus.value;
    renderOverview();
  });
  el.overviewBody.addEventListener('click', (event) => {
    const button = event.target.closest('[data-enter]');
    if (button) enterFromOverview(button.dataset.enter);
  });
  el.overviewActiveList.addEventListener('click', (event) => {
    const row = event.target.closest('.ov-active');
    if (row) guard(enterOverviewItem)(row.dataset.project, row.dataset.id, row.dataset.type);
  });
  el.overviewCodingTasks.addEventListener('click', guard(onCodingTaskListClick));
  el.detailCodingTasks.addEventListener('click', guard(onCodingTaskListClick));
  el.detailCodingRefresh.addEventListener('click', guard(refreshItemCodingTasks));
  // 设置页分类：点选 + 左右方向键在分类间移动
  el.settingsTabs.addEventListener(
    'click',
    guard((event) => {
      const tab = event.target.closest('[role="tab"]');
      if (tab) setSettingsTab(tab.dataset.settingsTab);
    }),
  );
  el.settingsTabs.addEventListener('keydown', (event) => {
    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
    event.preventDefault();
    const index = SETTINGS_TABS.indexOf(state.settingsTab);
    const step = event.key === 'ArrowRight' ? 1 : -1;
    const next = SETTINGS_TABS[(index + step + SETTINGS_TABS.length) % SETTINGS_TABS.length];
    const tab = el.settingsTabs.querySelector(`[data-settings-tab="${next}"]`);
    if (tab) tab.focus();
    setSettingsTab(next);
  });
  buildChoices(
    el.themeChoice,
    THEME_CHOICES.map((choice) => ({ ...choice, selected: choice.value === themeSetting() })),
    (value) => {
      guard(() => setThemePreference(value))();
    },
  );
  buildChoices(
    el.densityChoice,
    DENSITY_CHOICES.map((choice) => ({ ...choice, selected: choice.value === state.density })),
    (value) => {
      guard(() => setDensity(value))();
    },
  );

  el.settingsShowArchived.addEventListener(
    'change',
    guard(() => {
      setShowArchived(el.settingsShowArchived.checked).catch(reportError);
    }),
  );
  el.archiveList.addEventListener('click', (event) => {
    const button = event.target.closest('.archive-row__restore');
    if (!button) return;
    restoreArchivedProject(button.dataset.projectId, button.dataset.projectName).catch(reportError);
  });

  // 应用名称：失焦或回车才存，校验交给后端
  el.settingsAppName.addEventListener('change', guard(() => setAppName(el.settingsAppName)));
  el.settingsAppName.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      el.settingsAppName.blur();
    }
  });
  // 应用图标：按钮打开文件选择，选中后由 handleAppIconFile 读取并保存
  el.settingsIconUpload.addEventListener('click', () => el.settingsIconFile.click());
  el.settingsIconReset.addEventListener('click', guard(() => saveAppIcon('')));
  el.settingsIconFile.addEventListener('change', guard(handleAppIconFile));

  // 并发上限：失焦或回车才存，边打字边存会把半截数字写进库
  el.settingsCodingMaxRunning.addEventListener(
    'change', guard(() => setCodingMaxRunning(el.settingsCodingMaxRunning)),
  );
  el.settingsCodingMaxRunning.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      el.settingsCodingMaxRunning.blur();
    }
  });

  // 运行器路径：失焦或回车才存，边打字边存会把半截路径写进库
  el.settingsPythonPath.addEventListener(
    'change',
    guard(() => setRunnerPath('python_path', el.settingsPythonPath)),
  );
  el.settingsPhpunitPath.addEventListener(
    'change',
    guard(() => setRunnerPath('phpunit_path', el.settingsPhpunitPath)),
  );
  [el.settingsPythonPath, el.settingsPhpunitPath].forEach((input) => {
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') input.blur();
    });
  });
  el.settingsDetectRunners.addEventListener('click', guard(detectRunners));
  el.settingsEnvironmentRefresh.addEventListener('click', guard(() => refreshEnvironment()));

  // 终端外观：字体 / 字号边打边预览、离开才存；颜色改了就预览，失焦保存
  el.settingsTerminalFont.addEventListener('input', updateTerminalPreview);
  el.settingsTerminalFont.addEventListener('change', guard(saveTerminalTheme));
  el.settingsTerminalSize.addEventListener('input', updateTerminalPreview);
  el.settingsTerminalSize.addEventListener('change', guard(saveTerminalTheme));
  el.settingsTerminalColors.addEventListener('input', (event) => {
    const input = event.target.closest('.terminal-color__input');
    if (!input) return;
    const value = el.settingsTerminalColors.querySelector(
      `[data-color-value="${input.dataset.colorKey}"]`,
    );
    if (value) value.textContent = input.value;
    updateTerminalPreview();
  });
  el.settingsTerminalColors.addEventListener('change', guard(() => saveTerminalTheme()));
  el.settingsTerminalReset.addEventListener('click', guard(resetTerminalTheme));

  // Todoist：token 失焦/回车才存，存完自动连一次；项目下拉改了就立刻生效
  el.settingsTodoistToken.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    guard(setTodoistToken)();
  });
  el.settingsTodoistTest.addEventListener('click', guard(setTodoistToken));
  el.settingsTodoistClear.addEventListener('click', guard(clearTodoistToken));
  el.settingsTodoistProject.addEventListener(
    'change',
    guard(async () => {
      await saveSetting('todoist_project', el.settingsTodoistProject.value);
      await refreshTodoist();
    }),
  );
  // 禅道：保存并连接、清除配置
  el.settingsZentaoSave.addEventListener('click', guard(setZentaoConfig));
  el.settingsZentaoClear.addEventListener('click', guard(clearZentaoConfig));
  el.settingsZentaoPassword.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    guard(setZentaoConfig)();
  });
  // 从禅道同步向导
  el.itemZentaoSync.addEventListener('click', () => openZentaoSync());
  el.zentaoProjectSelect.addEventListener('change', guard(onZentaoProjectChange));
  el.zentaoKindTabs.addEventListener('click', (event) => {
    const tab = event.target.closest('[data-zentao-kind]');
    if (tab) setZentaoKind(tab.dataset.zentaoKind);
  });
  el.zentaoObjectList.addEventListener('click', (event) => {
    const row = event.target.closest('[data-object-id]');
    if (row) guard(() => selectZentaoObject(row.dataset.objectId))();
  });
  el.zentaoSyncCreate.addEventListener('click', guard(confirmZentaoCreate));
  // 工单 / 测试 / 资料：三个分区页签互相切换。
  // guard 只锁同步段：setSection 的等待（拉数据）交给 requestSeq / filesSeq 挡过期结果，
  // 否则快速点另一个页签会被 pending 吞掉，表现成「点了没反应」。
  el.sectionTabs.addEventListener(
    'click',
    guard((event) => {
      const tab = event.target.closest('[role="tab"]');
      if (tab) setSection(tab.dataset.section).catch(reportError);
    }),
  );
  el.sectionTabs.addEventListener('keydown', (event) => {
    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
    event.preventDefault();
    const tabs = Array.from(el.sectionTabs.querySelectorAll('[role="tab"]'));
    if (!tabs.length) return;
    const current = tabs.findIndex((tab) => tab.dataset.section === state.section);
    const step = event.key === 'ArrowRight' ? 1 : -1;
    const target = tabs[(current + step + tabs.length) % tabs.length];
    if (target) target.focus();
    setSection(target.dataset.section).catch(reportError);
  });

  // 编码任务分区：筛选、选中、轮询与操作
  el.codingFilter.addEventListener('click', (event) => {
    const button = event.target.closest('[data-coding-filter]');
    if (!button) return;
    state.coding.filter = button.dataset.codingFilter || 'all';
    const changed = reconcileCodingSelection();
    renderCodingSection();
    if (changed) refreshSelectedCodingLog(true).catch(reportError);
  });
  el.codingToolFilter.addEventListener('change', () => {
    state.coding.tool = el.codingToolFilter.value || '';
    const changed = reconcileCodingSelection();
    renderCodingSection();
    if (changed) refreshSelectedCodingLog(true).catch(reportError);
  });
  el.codingRows.addEventListener('click', (event) => {
    const card = event.target.closest('[data-task-id]');
    if (card) selectCodingRow(card.dataset.taskId);
  });
  el.codingRefresh.addEventListener('click', guard(() => refreshCodingSection(false)));
  el.codingOpenTerminal.addEventListener(
    'click',
    guard(async () => {
      if (state.coding.selectedId) await openCodingTaskDialog(state.coding.selectedId);
    }),
  );
  el.codingOpenItem.addEventListener('click', guard(() => openCodingSectionItem()));
  el.codingCancel.addEventListener('click', guard(() => cancelCodingSectionTask()));
  el.codingDelete.addEventListener('click', guard(() => deleteCodingSectionTask()));

  // 资料：一次性快照登记、手工登记、打开与移除
  el.filesAdd.addEventListener('click', guard(startAddFiles));
  el.filesAddFolder.addEventListener('click', guard(startAddFolder));
  el.filesNewFolder.addEventListener('click', guard(openFolderDialog));
  el.folderForm.addEventListener('submit', guard(submitFolderForm));
  el.filesAddManual.addEventListener('click', guard(() => openFileDialog()));
  el.filesBlankAction.addEventListener('click', guard(() => (state.hasDialogs ? startAddFiles() : openFileDialog())));
  el.fileAddForm.addEventListener('submit', guard(submitFileAdd));
  el.fileForm.addEventListener('submit', guard(submitFileDialog));
  el.fileBrowse.addEventListener('click', guard(browseFileForDialog));
  el.filesRows.addEventListener(
    'click',
    guard(async (event) => {
      const folderButton = event.target.closest('[data-folder-action]');
      if (folderButton) {
        const folderRow = folderButton.closest('tr[data-folder-id]');
        if (folderRow) await handleFolderAction(folderRow.dataset.folderId, folderButton.dataset.folderAction);
        return;
      }
      const button = event.target.closest('[data-file-action]');
      if (button) {
        const row = button.closest('tr[data-id]');
        if (row) await handleFileAction(row.dataset.id, button.dataset.fileAction);
        return;
      }
      const row = event.target.closest('tr[data-id]');
      if (row) selectFile(row.dataset.id);
    }),
  );
  el.fileDetailNote.addEventListener('input', () => {
    state.fileDetailNote = el.fileDetailNote.value;
    const file = state.files.find((entry) => entry.id === state.fileSelectedId);
    if (file) el.fileDetailSave.disabled = state.fileDetailNote.trim() === (file.note || '').trim();
    clearFieldError(el.fileDetailNote, el.fileDetailNoteError);
  });
  el.fileDetailSave.addEventListener('click', guard(saveFileDetailNote));
  el.fileDetailOpen.addEventListener('click', guard(() => handleFileAction(state.fileSelectedId, 'open')));
  el.fileDetailEdit.addEventListener('click', guard(() => {
    const file = state.files.find((entry) => entry.id === state.fileSelectedId);
    if (file) openFileDialog(file);
  }));
  el.fileDetailDelete.addEventListener('click', guard(() => handleFileAction(state.fileSelectedId, 'delete')));

  // 自动化：新建 / 编辑 / 启停 / 立即运行 / 停止 / 历史 / 删除
  el.automationAdd.addEventListener('click', guard(() => openAutomationDialog(null)));
  el.automationBlankAction.addEventListener('click', guard(() => openAutomationDialog(null)));
  el.automationRetry.addEventListener('click', guard(refreshAutomation));
  el.automationForm.addEventListener('submit', guard(submitAutomationForm));
  // toggle 的 click 不进 guard：它的 change 事件紧随 click 同步触发，
  // 若 click 在 guard 里占锁，change 会被同一把锁（pending 窗口）吞掉
  el.automationRows.addEventListener('click', (event) => {
    const button = event.target.closest('[data-action]');
    if (!button || button.dataset.action === 'toggle') return;
    handleAutomationRowClick(event);
  });
  el.automationRows.addEventListener('change', guard(async (event) => {
    const checkbox = event.target.closest('input[data-action="toggle"]');
    if (!checkbox) return;
    const row = checkbox.closest('tr[data-id]');
    const task = row && automationTaskById(row.dataset.id);
    if (task) await toggleAutomationEnabled(task, checkbox);
  }));
  let fileSearchTimer = 0;
  el.filesSearch.addEventListener('input', () => {
    window.clearTimeout(fileSearchTimer);
    fileSearchTimer = window.setTimeout(() => {
      state.fileKeyword = el.filesSearch.value;
      refreshFiles().catch(reportError);
    }, 150);
  });
  // 类型筛选只重画列表，数据已经在 state.files 里
  el.filesKind.addEventListener('change', () => {
    state.fileKind = el.filesKind.value;
    renderFiles();
  });

  // 测试：用例库 / 测试计划
  el.testTabs.addEventListener(
    'click',
    guard((event) => {
      const tab = event.target.closest('[role="tab"]');
      if (tab) setTestView(tab.dataset.view).catch(reportError);
    }),
  );
  el.testTabs.addEventListener('keydown', (event) => {
    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
    event.preventDefault();
    const tabs = Array.from(el.testTabs.querySelectorAll('[role="tab"]'));
    const current = tabs.findIndex((tab) => tab.dataset.view === state.testView);
    const step = event.key === 'ArrowRight' ? 1 : -1;
    const target = tabs[(current + step + tabs.length) % tabs.length];
    if (!target) return;
    target.focus();
    setTestView(target.dataset.view).catch(reportError);
  });
  // 搜索框不套 guard：guard 锁的是元素，连续输入时第二次及以后的输入会被直接吞掉，
  // 表现成「框里是新词，列表还是旧词的结果」。并发请求交给 refreshTests 的 testSeq 丢弃旧的，
  // 再加 150ms 防抖，避免每敲一个字都发一次请求。
  let testSearchTimer = 0;
  el.testSearch.addEventListener('input', () => {
    if (state.testView === 'code') {
      state.codeKeyword = el.testSearch.value;
      reconcileCodeSelection();
      renderTests();
      return;
    }
    state.testKeyword = el.testSearch.value;
    clearTimeout(testSearchTimer);
    testSearchTimer = setTimeout(() => {
      refreshTests().catch(() => {});
    }, 150);
  });
  el.testSearch.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    el.testSearch.value = '';
    if (state.testView === 'code') {
      state.codeKeyword = '';
      reconcileCodeSelection();
      renderTests();
      return;
    }
    state.testKeyword = '';
    refreshTests().catch(reportError);
  });
  el.testNew.addEventListener('click', () => {
    if (state.testView === 'cases') openCaseDialog(null);
    else if (state.testView === 'plans') openPlanDialog(null);
  });
  el.testBlankAction.addEventListener('click', () => {
    if (state.testView === 'code') {
      if (state.codeKeyword) {
        el.testSearch.value = '';
        state.codeKeyword = '';
        reconcileCodeSelection();
        renderTests();
        return;
      }
      if (!state.codeHasPath) {
        openProjectDialog(state.projectId);
        return;
      }
      refreshCodeTests(true).catch(reportError);
      return;
    }
    if (state.testView === 'cases' && state.testKeyword) {
      el.testSearch.value = '';
      state.testKeyword = '';
      refreshTests().catch(reportError);
      return;
    }
    if (state.testView === 'cases') openCaseDialog(null);
    else openPlanDialog(null);
  });
  el.testExport.addEventListener(
    'click',
    guard(async () => {
      if (state.testView === 'cases') await exportTestCases();
      else await exportTestPlan();
    }),
  );

  el.codeRescan.addEventListener(
    'click',
    guard(async () => {
      await refreshCodeTests(true);
    }),
  );
  if (el.codePathSelect) {
    el.codePathSelect.addEventListener(
      'change',
      guard(async () => {
        state.codePath = el.codePathSelect.value;
        await refreshCodeTests(true);
      }),
    );
  }
  el.codeRunAll.addEventListener(
    'click',
    guard(async () => {
      await runCode('');
    }),
  );
  el.codeRun.addEventListener(
    'click',
    guard(async () => {
      await runCode(state.codeSelected || '');
    }),
  );
  el.codeRows.addEventListener('click', (event) => {
    const toggle = event.target.closest('[data-action="toggle-untested"]');
    if (toggle) {
      state.codeShowUntested = !state.codeShowUntested;
      renderTests();
      return;
    }
    const row = event.target.closest('tr[data-path]');
    if (row) selectCodeFile(row.dataset.path);
  });

  el.caseRows.addEventListener('click', (event) => {
    const row = event.target.closest('tr[data-id]');
    if (row) selectTestCase(row.dataset.id);
  });
  el.planRows.addEventListener(
    'click',
    guard(async (event) => {
      const row = event.target.closest('tr[data-id]');
      if (row) await selectTestPlan(row.dataset.id);
    }),
  );
  bindRowKeyboard(el.caseRows, 'tr[data-id]', (row) => selectTestCase(row.dataset.id));
  bindRowKeyboard(el.planRows, 'tr[data-id]', (row) => selectTestPlan(row.dataset.id));
  bindRowKeyboard(el.codeRows, 'tr[data-path]', (row) => selectCodeFile(row.dataset.path));
  bindRowKeyboard(el.filesRows, 'tr[data-id]', (row) => selectFile(row.dataset.id));
  el.caseEdit.addEventListener('click', () => {
    if (state.testSelectedId) openCaseDialog(state.testSelectedId);
  });
  el.casePlan.addEventListener('click', () => addCaseToPlan());
  el.caseDelete.addEventListener(
    'click',
    guard(async () => {
      if (state.testSelectedId) await askDeleteCase(state.testSelectedId);
    }),
  );
  el.planEdit.addEventListener('click', () => {
    if (state.testSelectedPlanId) openPlanDialog(state.testSelectedPlanId);
  });
  el.planDelete.addEventListener(
    'click',
    guard(async () => {
      if (state.testSelectedPlanId) await askDeletePlan(state.testSelectedPlanId);
    }),
  );
  el.planExport.addEventListener('click', guard(exportTestPlan));

  el.stepAdd.addEventListener('click', () => {
    addStepRow(null).focus();
  });

  el.caseForm.addEventListener(
    'submit',
    guard(async (event) => {
      event.preventDefault();
      const data = {
        title: el.caseTitleInput.value.trim(),
        precondition: el.casePreconditionInput.value,
        priority: choiceValue(el.casePriorityGroup, 'medium'),
        status: choiceValue(el.caseStatusGroup, 'ready'),
        steps: readSteps(),
      };
      if (!data.title) {
        showFieldError(el.caseTitleInput, el.caseTitleError, '用例标题不能为空');
        el.caseTitleInput.focus();
        return;
      }
      if (caseDialog.editingId) data.id = caseDialog.editingId;
      const result = await call('save_test_case', state.projectId, data);
      if (!result.ok) {
        if (result.kind === 'validation') {
          showFieldError(el.caseTitleInput, el.caseTitleError, result.error);
          el.caseTitleInput.focus();
        } else {
          el.caseSummary.textContent = result.error || '保存失败';
          el.caseSummary.hidden = false;
        }
        return;
      }
      closeDialog(el.caseDialog);
      state.testView = 'cases';
      state.testSelectedId = result.case.id;
      await refreshTests();
      toast(result.created ? `已新建用例 ${result.case.ref}` : '用例已保存');
    }),
  );

  el.planForm.addEventListener(
    'submit',
    guard(async (event) => {
      event.preventDefault();
      const data = {
        name: el.planNameInput.value.trim(),
        description: el.planDescInput.value,
        status: choiceValue(el.planStatusGroup, 'pending'),
        start_at: el.planStart.value,
        end_at: el.planEnd.value,
        case_ids: pickedCaseIds(),
      };
      if (!data.name) {
        showFieldError(el.planNameInput, el.planNameError, '计划名称不能为空');
        el.planNameInput.focus();
        return;
      }
      if (planDialog.editingId) data.id = planDialog.editingId;
      const result = await call('save_test_plan', state.projectId, data);
      if (!result.ok) {
        if (result.field === 'end_at') {
          showFieldError(el.planEnd, el.planEndError, result.error);
          el.planEnd.focus();
        } else if (result.kind === 'validation' || result.kind === 'duplicate') {
          showFieldError(el.planNameInput, el.planNameError, result.error);
          el.planNameInput.focus();
        } else {
          el.planSummary.textContent = result.error || '保存失败';
          el.planSummary.hidden = false;
        }
        return;
      }
      closeDialog(el.planDialog);
      state.testView = 'plans';
      state.testSelectedPlanId = result.plan.id;
      await refreshTests();
      toast(result.created ? `已新建计划「${result.plan.name}」` : '计划已保存');
    }),
  );

  // 侧栏
  el.newProject.addEventListener('click', () => openProjectDialog(null));
  el.blankNewProject.addEventListener('click', () => openProjectDialog(null));
  el.projectList.addEventListener(
    'click',
    guard(async (event) => {
      const button = event.target.closest('.project');
      if (button) await selectProject(button.dataset.id);
    }),
  );
  el.projectsRetry.addEventListener('click', guard(bootstrap));
  el.itemsRetry.addEventListener('click', guard(reloadAndRender));
  el.testsRetry.addEventListener('click', guard(() => refreshTests()));
  el.filesRetry.addEventListener('click', guard(() => refreshFiles()));
  el.overviewRetry.addEventListener('click', guard(() => refreshOverview()));

  // 项目头部
  el.editProject.addEventListener('click', () => openProjectDialog(state.project));
  el.archiveProject.addEventListener('click', guard(toggleArchive));
  // guard 只锁同步段：确认框打开期间真实点击被 modal 挡住，尾部的数据刷新不该吞掉下一次点击
  el.deleteProject.addEventListener('click', guard(() => {
    if (el.confirmDialog.open) return;
    askDeleteProject().catch(reportError);
  }));
  el.openFolder.addEventListener('click', guard(openFolder));

  // 标签页：点击 + 左右方向键
  el.typeTabs.addEventListener(
    'click',
    guard((event) => {
      const tab = event.target.closest('[role="tab"]');
      if (tab) setType(tab.dataset.type).catch(reportError);
    }),
  );
  el.typeTabs.addEventListener('keydown', (event) => {
    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
    event.preventDefault();
    const index = state.types.findIndex((type) => type.key === state.type);
    if (index < 0) return;
    const step = event.key === 'ArrowRight' ? 1 : -1;
    const next = (index + step + state.types.length) % state.types.length;
    // 先把焦点挪到新的标签页，再等它的内容加载回来
    const loading = setType(state.types[next].key);
    const tab = $(`tab-${state.type}`);
    if (tab) tab.focus();
    loading.catch(reportError);
  });

  // 工具栏
  el.search.addEventListener(
    'input',
    guard(async () => {
      state.keyword = el.search.value;
      await reloadAndRender();
    }),
  );
  el.search.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    el.search.value = '';
    state.keyword = '';
    guard(reloadAndRender)();
  });
  el.newItem.addEventListener('click', () => openItemDialog(null));
  el.blankAction.addEventListener(
    'click',
    guard(async () => {
      if (hasFilters()) {
        state.keyword = '';
        state.status = 'all';
        state.priority = 'all';
        el.search.value = '';
        await reloadAndRender();
        return;
      }
      openItemDialog(null);
    }),
  );
  el.exportButton.addEventListener(
    'click',
    guard(async () => {
      if (!state.projectId) return;
      const item = currentItem();
      const name = typeName(state.type);
      openMenu(el.exportButton, [
        {
          label: `导出当前${name}（Markdown）`,
          icon: 'i-download',
          disabled: !item,
          onSelect: () => guard(exportWorkItem)(item),
        },
        {
          label: '导出整个项目（Markdown）',
          icon: 'i-download',
          onSelect: () => guard(exportProject)(),
        },
      ]);
    }),
  );

  // 列表
  el.itemRows.addEventListener('click', (event) => {
    const more = event.target.closest('.item__more');
    if (more) {
      event.stopPropagation();
      const row = more.closest('tr[data-id]');
      const item = row ? state.items.find((entry) => String(entry.id) === row.dataset.id) : null;
      if (!item) return;
      if (!el.menu.hidden && menuAnchor === more) {
        closeMenu();
        return;
      }
      const entries = toolbarMoreItems(item);
      if (entries.length) openMenu(more, entries);
      return;
    }
    const row = event.target.closest('tr[data-id]');
    if (row) selectItem(row.dataset.id);
  });
  el.itemRows.addEventListener('dblclick', (event) => {
    if (event.target.closest('.item__more')) return;
    const row = event.target.closest('tr[data-id]');
    if (row) openItemDialog(row.dataset.id);
  });
  el.itemRows.addEventListener('keydown', (event) => {
    const row = event.target.closest('tr[data-id]');
    if (!row) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const index = state.items.findIndex((item) => item.id === row.dataset.id);
      const next = state.items[index + (event.key === 'ArrowDown' ? 1 : -1)];
      if (next) selectItem(next.id);
      return;
    }
    if (event.key === 'Enter') {
      event.preventDefault();
      openItemDialog(row.dataset.id);
      return;
    }
    if (event.key === 'Delete') {
      event.preventDefault();
      guard(askDeleteItem)(row.dataset.id);
    }
  });

  // 详情
  el.detailActivityToggle.addEventListener('click', () => {
    state.ui.activityExpanded = !state.ui.activityExpanded;
    el.detailActivities.hidden = !state.ui.activityExpanded;
    el.detailActivityToggle.setAttribute('aria-expanded', String(state.ui.activityExpanded));
  });
  el.copyPrompt.addEventListener('click', guard(openPromptConfigDialog));
  el.sidebarPrompts.addEventListener('click', guard(openPromptFromSidebar));
  el.promptForm.addEventListener('submit', guard(savePromptConfig));
  el.promptTemplate.addEventListener('input', () => {
    renderPromptPreview();
    updatePromptSuggest();
  });
  el.promptTemplate.addEventListener('keydown', onPromptTemplateKeydown);
  el.promptTemplate.addEventListener('blur', () => window.setTimeout(hidePromptSuggest, 120));
  el.promptTemplateName.addEventListener('input', () => {
    if (!state.promptDraft) return;
    const draft = el.promptList.querySelector(`[data-id="${PROMPT_DRAFT_ID}"] .prompt-list__name`);
    if (draft) draft.textContent = el.promptTemplateName.value.trim() || '新提示词';
  });
  if (el.promptPathSelect) {
    el.promptPathSelect.addEventListener(
      'change',
      guard(async () => {
        const projectId = state.promptProjectId;
        if (!projectId) return;
        const result = await call('save_project_prompt_path', projectId, el.promptPathSelect.value);
        if (!result.ok) {
          toast(result.error || '提示词目录没有切换成功', 'error');
          return;
        }
        if (state.project && state.project.id === projectId) state.project.prompt_path = result.prompt_path;
        await reloadPromptTemplates(projectId, state.promptSelectedId);
      }),
    );
  }
  el.promptCreateTemplate.addEventListener('click', guard(createPromptTemplate));
  el.promptDeleteTemplate.addEventListener('click', guard(deletePromptTemplate));
  el.promptManageVariables.addEventListener('click', guard(openPromptVarsDialog));
  el.promptVarsForm.addEventListener('submit', guard(savePromptVars));
  el.promptVarsAdd.addEventListener('click', () => addPromptVarRow());
  el.editItem.addEventListener('click', () => {
    if (state.selectedId) openItemDialog(state.selectedId);
  });
  el.deleteItem.addEventListener('click', () => {
    if (state.selectedId) guard(askDeleteItem)(state.selectedId);
  });
  // 验收与交接
  el.linkCase.addEventListener('click', guard(openCaseLinkDialog));
  el.itemFilesAdd.addEventListener('click', guard(addItemFilesFromPicker));
  el.itemFilesPick.addEventListener('click', guard(async () => {
    const picked = await call('pick_files', '');
    if (picked.ok && picked.paths && picked.paths.length) addItemFilePaths(picked.paths);
  }));
  el.caseLinkForm.addEventListener(
    'submit',
    guard(async (event) => {
      event.preventDefault();
      await saveCaseLinks();
    }),
  );
  el.saveVerify.addEventListener('click', guard(saveVerification));
  el.runVerify.addEventListener('click', guard(runVerification));
  el.handoffMd.addEventListener('click', guard(() => exportHandoff('markdown')));
  el.handoffJson.addEventListener('click', guard(() => exportHandoff('json')));
  // P1：规划 / 依赖 / 看板 / 迭代
  el.editPlanning.addEventListener('click', guard(openPlanningDialog));
  el.planningForm.addEventListener('submit', guard(savePlanning));
  el.vibeForm.addEventListener('submit', guard(startVibeCoding));
  el.vibeRefreshTools.addEventListener('click', guard(() => refreshVibeTools()));
  el.vibeTemplate.addEventListener('change', onVibeTemplateChange);
  el.vibeTools.addEventListener('change', (event) => {
    if (event.target && event.target.name === 'vibe-tool') syncVibeToolSelectionState();
  });
  el.vibeToolsToggle.addEventListener('click', toggleVibeToolsExpanded);
  el.vibeTermsSearch.addEventListener('input', renderVibeTerms);
  el.vibeTermsSearch.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') event.preventDefault();
  });
  el.vibeTermsCategory.addEventListener('change', renderVibeTerms);
  el.vibeTermsList.addEventListener('click', (event) => {
    const button = event.target.closest('.vibe-term');
    if (!button || button.disabled) return;
    insertVibeTerm(button.dataset.term || '');
  });

  el.terminalDialog.addEventListener('close', closeTerminalSession);
  el.terminalMinimize.addEventListener('click', guard(minimizeCodingTaskDialog));
  el.terminalCancel.addEventListener('click', guard(cancelCodingTaskDialog));
  el.terminalStatusSelect.addEventListener('change', guard(onTerminalStatusChange));
  el.terminalBugSubmit.addEventListener('click', guard(submitTerminalBug));
  window.addEventListener('resize', resizeTerminal);
  el.addLink.addEventListener('click', guard(openLinkDialog));
  el.linkForm.addEventListener('submit', guard(saveLink));
  el.manageIterations.addEventListener('click', guard(openIterationDialog));
  el.iterationForm.addEventListener(
    'submit',
    guard(async (event) => {
      event.preventDefault();
      const name = el.iterationName.value.trim();
      if (!name) {
        toast('时间盒名称不能为空', 'error');
        return;
      }
      const editingId = state.iterationEditingId;
      const payload = {
        name,
        kind: el.iterationKind.value,
        start_at: el.iterationStart.value,
        end_at: el.iterationEnd.value,
        description: el.iterationDescription.value,
      };
      if (editingId) payload.id = editingId;
      const result = await busy(el.iterationSubmit, '保存中…', () =>
        call('save_iteration', state.projectId, payload),
      );
      if (!result.ok) {
        toast(result.error || (editingId ? '保存失败' : '新建失败'), 'error');
        return;
      }
      toast(editingId ? '已保存修改' : '已新建时间盒');
      await openIterationDialog();
      await refreshPlanning();
    }),
  );
  el.iterationCancelEdit.addEventListener('click', guard(cancelIterationEdit));
  el.iterationFilter.addEventListener('change', () => {
    guard(setIterationFilter)(el.iterationFilter.value);
  });
  el.viewSwitch.addEventListener('click', (event) => {
    const button = event.target.closest('button[data-view]');
    if (button) setItemView(button.dataset.view);
  });
  el.calendarPrev.addEventListener('click', () => shiftCalendarMonth(-1));
  el.calendarNext.addEventListener('click', () => shiftCalendarMonth(1));
  el.calendarToday.addEventListener('click', () => resetCalendarToday());
  el.statusButton.addEventListener('click', () => {
    const item = currentItem();
    if (!item) return;
    if (!el.menu.hidden && menuAnchor === el.statusButton) {
      closeMenu();
      return;
    }
    openMenu(
      el.statusButton,
      (state.statuses || []).map((entry) => ({
        label: entry.label,
        icon: STATUS_ICON[entry.role] || 'i-todo',
        role: entry.role,
        onSelect: () => guard(changeStatus)(item.id, entry.key),
      })),
    );
  });


  // 项目配置页
  el.configBasicForm.addEventListener('submit', guard(saveConfigBasic));
  el.configPathAdd.addEventListener('click', guard(() => addPathRow(el.configPathEditor)));
  el.configStatusForm.addEventListener('submit', guard(addConfigStatus));
  el.configStatuses.addEventListener('click', guard(handleConfigStatusClick));
  const rememberConfigStatusDraft = (event) => {
    const row = event.target.closest('.config-status[data-key]');
    if (!row || (!event.target.matches('[data-status-label]') && !event.target.matches('[data-status-role]'))) return;
    const key = row.dataset.key;
    const entry = (state.statuses || []).find((item) => item.key === key);
    if (!entry) return;
    const label = row.querySelector('[data-status-label]').value;
    const roleControl = row.querySelector('[data-status-role]');
    const role = roleControl ? roleControl.value : entry.role;
    if (label === entry.label && role === entry.role) delete state.configStatusDrafts[key];
    else state.configStatusDrafts[key] = { label, role };
  };
  el.configStatuses.addEventListener('input', rememberConfigStatusDraft);
  el.configStatuses.addEventListener('change', rememberConfigStatusDraft);
  el.recycleList.addEventListener('click', (event) => {
    const button = event.target.closest('[data-action]');
    if (!button) return;
    const itemId = button.dataset.id;
    if (button.dataset.action === 'restore') guard(restoreRecycledItem)(itemId);
    else if (button.dataset.action === 'purge') guard(purgeRecycledItem)(itemId);
  });

  // 项目对话框
  el.projectForm.addEventListener(
    'submit',
    guard(async (event) => {
      event.preventDefault();
      el.projectNameError.hidden = true;
      el.projectSummary.hidden = true;
      const name = el.projectName.value.trim();
      if (!name) {
        showFieldError(el.projectName, el.projectNameError, '项目名称不能为空');
        return;
      }
      const data = {
        id: projectDialog.editingId || '',
        name,
        status: choiceValue(el.projectStatusGroup, 'active'),
        paths: collectPathEditor(el.projectPathEditor),
        description: el.projectDesc.value,
      };
      const result = await busy(el.projectSubmit, '保存中…', () => call('save_project', data));
      if (!result.ok) {
        applyFailure(el.projectForm, result);
        return;
      }
      closeDialog(el.projectDialog);
      const created = result.created;
      if (created) {
        state.page = 'items';
        state.view = 'project';
        state.projectId = result.project.id;
        state.selectedId = null;
        state.selectedByType = {};
        state.type = state.types.length ? state.types[0].key : 'requirement';
        resetIterationState();
        saveSetting('last_project', result.project.id);
      }
      await loadProjects();
      await reloadAndRender();
      await refreshIterations().catch(() => {});
      toast(created ? `已创建项目「${result.project.name}」` : `已保存项目「${result.project.name}」`);
    }),
  );

  el.projectPathAdd.addEventListener('click', guard(() => addPathRow(el.projectPathEditor)));

  // 工单对话框
  el.itemForm.addEventListener(
    'submit',
    guard(async (event) => {
      event.preventDefault();
      clearFieldError(el.itemTitle, el.itemTitleError);
      clearFieldError(el.itemEndAt, el.itemEndAtError);
      el.itemSummary.hidden = true;
      const title = el.itemTitle.value.trim();
      if (!title) {
        showFieldError(el.itemTitle, el.itemTitleError, '标题不能为空');
        return;
      }
      const data = {
        id: itemDialog.editingId || '',
        type: itemDialog.typeKey,
        title,
        description: el.itemDesc.value,
        outcome: el.itemOutcome.value,
        status: choiceValue(el.itemStatusGroup, 'todo'),
        priority: choiceValue(el.itemPriorityGroup, 'medium'),
        start_at: el.itemStartAt.value,
        end_at: el.itemEndAt.value,
      };
      if (data.id && !(await confirmItemGate(findItem(data.id) || { id: data.id, ref: '' }, data.status))) {
        return;
      }
      const result = await busy(el.itemSubmit, '保存中…', () =>
        call('save_work_item', state.projectId, data),
      );
      if (!result.ok) {
        applyFailure(el.itemForm, result);
        return;
      }
      const tplResult = await call('set_item_prompt_template', result.item.id, el.itemPromptTemplate.value || '');
      if (!tplResult.ok) toast(tplResult.error || '提示词模板没有设置成功', 'error');
      // 参考文档：先解除编辑时 × 掉的关联，再把新选的文件登记并挂上来
      for (const fileId of itemDialog.removedIds) {
        await call('detach_item_file', result.item.id, fileId);
      }
      if (itemDialog.newPaths.length) {
        const attachResult = await call(
          'attach_item_files', state.projectId, result.item.id, itemDialog.newPaths,
        );
        if (!attachResult.ok) {
          toast(attachResult.error || '参考文档没有登记成功', 'error');
        } else if (attachResult.skipped && attachResult.skipped.length) {
          toast(`有 ${attachResult.skipped.length} 个文件没有登记成功`, 'error');
        }
      }
      closeDialog(el.itemDialog);
      flashFresh(result.item.id);
      state.selectedId = result.item.id;
      if (result.item.type === state.type) {
        state.selectedByType[state.type] = result.item.id;
      } else {
        state.type = result.item.type;
        state.items = [];
      }
      await loadProjects();
      await reloadAndRender();
      toast(
        result.created
          ? `已新建${typeName(result.item.type)} ${result.item.ref}`
          : `已保存 ${result.item.ref}`,
      );
    }),
  );

  // 类型对话框
  el.newType.addEventListener('click', () => openTypeDialog(null));
  el.typeForm.addEventListener(
    'submit',
    guard(async (event) => {
      event.preventDefault();
      el.typeNameError.hidden = true;
      el.typePrefixError.hidden = true;
      el.typeSummary.hidden = true;
      const name = el.typeName.value.trim();
      if (!name) {
        showFieldError(el.typeName, el.typeNameError, '类型名称不能为空');
        return;
      }
      const data = {
        key: typeDialog.editingKey || '',
        name,
        prefix: el.typePrefix.value.trim(),
        detail_title: el.typeDetail.value.trim(),
        extra_title: el.typeExtra.value.trim(),
        color: typeDialog.selectedColor || '',
      };
      const result = await busy(el.typeSubmit, '保存中…', () => call('save_item_type', data));
      if (!result.ok) {
        applyFailure(el.typeForm, result);
        return;
      }
      closeDialog(el.typeDialog);
      applyTypes(result.types);
      renderTypeList();
      await reloadAndRender();
      toast(result.created ? `已新增类型「${result.type.name}」` : `已保存类型「${result.type.name}」`);
    }),
  );

  // 确认框与通用关闭
  el.confirmOk.addEventListener('click', () => settleConfirm(true));
  el.confirmCancel.addEventListener('click', () => settleConfirm(false));
  el.confirmDialog.addEventListener('cancel', (event) => {
    event.preventDefault();
    settleConfirm(false);
  });
  document.addEventListener('click', (event) => {
    const closer = event.target.closest('[data-close]');
    if (closer) {
      const dialog = closer.closest('dialog');
      if (dialog) closeDialog(dialog);
      return;
    }
    const anchor = menuAnchor;
    if (!el.menu.hidden && !el.menu.contains(event.target) && !(anchor && anchor.contains(event.target))) {
      closeMenu();
    }
  });
  el.fatalRetry.addEventListener('click', () => window.location.reload());

  // 菜单方向键：↑↓ 循环移动，Home/End 到两端（Esc 在全局快捷键里处理）
  el.menu.addEventListener('keydown', (event) => {
    const items = Array.from(el.menu.querySelectorAll('[role="menuitem"]:not(:disabled)'));
    if (!items.length) return;
    const current = items.indexOf(document.activeElement);
    let next = -1;
    if (event.key === 'ArrowDown') next = (current + 1) % items.length;
    else if (event.key === 'ArrowUp') next = (current - 1 + items.length) % items.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = items.length - 1;
    else return;
    event.preventDefault();
    items[next].focus();
  });

  el.canvasMenu.addEventListener('keydown', (event) => {
    const items = Array.from(el.canvasMenu.querySelectorAll('[role="menuitem"]:not(:disabled)'));
    if (!items.length) return;
    const current = items.indexOf(document.activeElement);
    let next = -1;
    if (event.key === 'ArrowDown') next = (current + 1) % items.length;
    else if (event.key === 'ArrowUp') next = (current - 1 + items.length) % items.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = items.length - 1;
    else return;
    event.preventDefault();
    items[next].focus();
  });

  // 快捷键
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !el.menu.hidden) {
      closeMenu();
      return;
    }
    if (event.key === 'Escape' && state.page === 'settings') {
      closeSettingsPage();
      return;
    }
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (isTypingTarget(event.target) || anyDialogOpen()) return;
    // 设置页里没有列表和搜索框，N 与 / 不该在背后弹出东西
    if (state.page === 'settings') return;
    // 总览页没有列表和搜索框，/ 与 N 同样不该在背后动工作区
    if (event.key === '/' && state.view !== 'overview' && state.section !== 'canvas' && state.section !== 'coding') {
      event.preventDefault();
      const target = state.section === 'tests' ? el.testSearch : el.search;
      target.focus();
      target.select();
      return;
    }
    if ((event.key === 'n' || event.key === 'N') && state.projectId && state.view !== 'overview'
        && state.section !== 'canvas') {
      event.preventDefault();
      if (state.section === 'tests') {
        if (state.testView === 'cases') openCaseDialog(null);
        else if (state.testView === 'plans') openPlanDialog(null);
      } else {
        openItemDialog(null);
      }
      return;
    }
    if (event.key === 'p' || event.key === 'P') {
      event.preventDefault();
      openProjectDialog(null);
    }
  });
}

// ── 画布：分区页、页签、视口与交互 ─────────────────────────

const CANVAS_COLORS = ['default', 'yellow', 'green', 'blue', 'pink'];
const CANVAS_NODE_WIDTH = 190;

// 图片缩略图 / 音频播放源都走本机服务的 /media/<资料 id>；
// <img>、<audio> 带不了请求头，令牌放查询串
function canvasMediaUrl(path) {
  const meta = document.querySelector('meta[name="harness-token"]');
  return path + '?t=' + encodeURIComponent(meta ? meta.content : '');
}

// 画布上的音频节点：一个 ▶ 按钮 + 「当前时间/总时长」。播放进度记在这个内存对象里，
// 节点被重画（选中、拖动落定）之后接着播，不至于每点一下都从头开始
const canvasAudio = { nodeId: '', time: 0, playing: false };

function formatClock(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return '--:--';
  const total = Math.floor(seconds);
  const ss = String(total % 60).padStart(2, '0');
  const mm = String(Math.floor(total / 60) % 60).padStart(2, '0');
  const hh = Math.floor(total / 3600);
  return hh ? hh + ':' + mm + ':' + ss : mm + ':' + ss;
}

function canvasAudioPlayer(div, node) {
  div.classList.add('has-audio');
  const row = document.createElement('div');
  row.className = 'canvas-node__player';
  const play = document.createElement('button');
  play.type = 'button';
  play.className = 'canvas-node__play';
  play.setAttribute('aria-label', '播放');
  const glyph = icon('i-play', 'icon canvas-node__glyph');
  const use = glyph.querySelector('use');
  play.appendChild(glyph);
  const clock = document.createElement('span');
  clock.className = 'canvas-node__clock';
  clock.textContent = '00:00/--:--';
  row.appendChild(play);
  row.appendChild(clock);
  div.appendChild(row);

  const audio = document.createElement('audio');
  audio.className = 'canvas-node__audio';
  audio.preload = 'metadata';
  audio.src = canvasMediaUrl(node.audio);
  div.appendChild(audio);

  let total = NaN; // 记住拿到过的总时长：seek / 缓冲时 duration 会短暂变 NaN
  const paint = () => {
    if (Number.isFinite(audio.duration)) total = audio.duration;
    clock.textContent = formatClock(audio.currentTime) + '/' + formatClock(total);
  };
  const mark = (playing) => {
    use.setAttribute('href', playing ? '#i-pause' : '#i-play');
    play.setAttribute('aria-label', playing ? '暂停' : '播放');
    play.dataset.playing = playing ? '1' : '0';
  };
  audio.addEventListener('loadedmetadata', () => {
    if (canvasAudio.nodeId === node.id && canvasAudio.time > 0) audio.currentTime = canvasAudio.time;
    paint();
  });
  audio.addEventListener('durationchange', paint);
  audio.addEventListener('seeked', paint);
  audio.addEventListener('timeupdate', () => {
    paint();
    if (canvasAudio.nodeId === node.id) canvasAudio.time = audio.currentTime;
  });
  audio.addEventListener('play', () => {
    // 同一张画布上只让一段声音响着
    el.canvasNodes.querySelectorAll('audio').forEach((other) => {
      if (other !== audio) other.pause();
    });
    canvasAudio.nodeId = node.id;
    canvasAudio.playing = true;
    mark(true);
  });
  audio.addEventListener('pause', () => {
    if (canvasAudio.nodeId === node.id) canvasAudio.playing = false;
    mark(false);
  });
  audio.addEventListener('ended', () => {
    audio.currentTime = 0;
    if (canvasAudio.nodeId === node.id) {
      canvasAudio.time = 0;
      canvasAudio.playing = false;
    }
    mark(false);
  });
  // 浏览器放不了的格式（wma / amr 之类）或文件已被移走：收回成普通节点
  audio.addEventListener('error', () => {
    row.remove();
    audio.remove();
    div.classList.remove('has-audio');
  });
  play.addEventListener('click', (event) => {
    event.preventDefault();
    event.stopPropagation();
    if (audio.paused) audio.play().catch(() => mark(false));
    else audio.pause();
  });
  if (canvasAudio.nodeId === node.id && canvasAudio.playing) {
    audio.play().catch(() => mark(false));
  }
}

// 视频节点只取首帧当封面，真正的播放放进 90% 视口的模态框，避免在画布里铺开大播放器
let canvasVideoReturnFocus = null;

function canvasVideoPreview(div, node) {
  div.classList.add('has-video');
  const frame = document.createElement('video');
  frame.className = 'canvas-node__video';
  frame.muted = true;
  frame.preload = 'metadata';
  frame.playsInline = true;
  frame.tabIndex = -1;
  frame.setAttribute('aria-hidden', 'true');
  frame.src = canvasMediaUrl(node.video) + '#t=0.1';
  const play = document.createElement('button');
  play.type = 'button';
  play.className = 'canvas-node__play canvas-node__video-play';
  play.setAttribute('aria-label', '播放视频：' + (node.summary || ''));
  play.appendChild(icon('i-play', 'icon canvas-node__glyph'));
  play.addEventListener('click', (event) => {
    event.preventDefault();
    event.stopPropagation();
    openCanvasVideo(node, play);
  });
  // 文件被移走或浏览器解不了这个格式：收回成普通资料节点
  frame.addEventListener('error', () => {
    frame.remove();
    play.remove();
    div.classList.remove('has-video');
  });
  div.appendChild(frame);
  div.appendChild(play);
}

function openCanvasVideo(node, trigger) {
  canvasVideoReturnFocus = trigger || document.activeElement;
  // 视频响起来之前先停掉画布上的音频，不叠着放
  el.canvasNodes.querySelectorAll('audio').forEach((audio) => audio.pause());
  el.canvasVideoTitle.textContent = node.summary || '视频预览';
  el.canvasVideoPlayer.src = canvasMediaUrl(node.video);
  openDialog(el.canvasVideoDialog);
  // 点击按钮属于用户手势，一般能直接播；被浏览器拦住时原生控件仍可手动播放
  el.canvasVideoPlayer.play().catch(() => {});
}

function settleCanvasVideo() {
  const player = el.canvasVideoPlayer;
  player.pause();
  player.removeAttribute('src');
  player.load();  // 关掉就停止下载与播放；画布本身没跳转，缩放和位置都保持原样
  if (canvasVideoReturnFocus && canvasVideoReturnFocus.isConnected) {
    canvasVideoReturnFocus.focus({ preventScroll: true });
  }
  canvasVideoReturnFocus = null;
}

function canvasRow() {
  return state.canvas.canvases.find((entry) => entry.id === state.canvas.id) || null;
}

function canvasReady() {
  return state.canvas.status === 'ok' && Boolean(state.canvas.doc);
}

function resetCanvasState() {
  const box = state.canvas;
  canvasAudio.nodeId = '';
  canvasAudio.time = 0;
  canvasAudio.playing = false;
  if (box.viewTimer) clearTimeout(box.viewTimer);
  if (box.picker.timer) clearTimeout(box.picker.timer);
  box.viewTimer = null;
  box.canvases = [];
  box.id = '';
  box.doc = null;
  box.status = '';
  box.unsaved = false;
  box.selectedKind = '';
  box.selectedId = '';
  box.editing = '';
  box.editingEdge = '';
  box.connect = null;
  box.preview = null;
  box.rootId = '';
  box.seq += 1;
  renderCanvasTabs();
  renderCanvasView();
}

async function refreshCanvases() {
  if (!state.projectId) {
    resetCanvasState();
    return;
  }
  const token = ++state.canvas.seq;
  const result = await call('list_canvases', state.projectId);
  if (token !== state.canvas.seq) return;
  if (!result.ok) {
    toast(result.error || '画布列表加载失败', 'error');
    return;
  }
  state.canvas.canvases = result.canvases || [];
  const stillThere = state.canvas.canvases.some((entry) => entry.id === state.canvas.id);
  if (!stillThere) {
    state.canvas.id = '';
    state.canvas.doc = null;
    state.canvas.status = '';
    state.canvas.selectedId = '';
  }
  renderCanvasTabs();
  if (state.canvas.id) await openCanvas(state.canvas.id);
  else if (state.canvas.canvases.length) await openCanvas(state.canvas.canvases[0].id);
  else renderCanvasView();
}

function renderCanvasTabs() {
  if (!el.canvasTabs) return;
  el.canvasTabs.textContent = '';
  state.canvas.canvases.forEach((entry) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = entry.missing ? 'tab is-missing' : 'tab';
    button.setAttribute('role', 'tab');
    button.dataset.canvasId = entry.id;
    button.setAttribute('aria-selected', String(entry.id === state.canvas.id));
    button.setAttribute('aria-label', entry.name + '（双击改名）');
    button.textContent = entry.missing ? entry.name + '（缺失）' : entry.name;
    button.addEventListener('click', () => {
      if (entry.id !== state.canvas.id) openCanvas(entry.id);
    });
    button.addEventListener('dblclick', (event) => {
      event.preventDefault();
      startCanvasTabRename(entry, button);
    });
    el.canvasTabs.appendChild(button);
  });
  const add = document.createElement('button');
  add.type = 'button';
  add.className = 'tab tab--add';
  add.id = 'canvas-add-tab';
  add.textContent = '+';
  add.title = '新建画布';
  add.setAttribute('aria-label', '新建画布');
  add.addEventListener('click', () => createCanvasQuick());
  el.canvasTabs.appendChild(add);
}

async function openCanvas(canvasId) {
  const token = ++state.canvas.seq;
  state.canvas.id = canvasId || '';
  state.canvas.selectedKind = '';
  state.canvas.selectedId = '';
  state.canvas.editing = '';
  state.canvas.connect = null;
  state.canvas.preview = null;
  if (!state.canvas.id) {
    state.canvas.doc = null;
    state.canvas.status = '';
    renderCanvasView();
    return;
  }
  const result = await call('open_canvas', state.canvas.id);
  if (token !== state.canvas.seq) return;
  if (!result.ok) {
    state.canvas.doc = null;
    state.canvas.status = result.kind === 'corrupt' ? 'corrupt' : 'missing';
    const row = canvasRow();
    if (row) row.missing = true;
    renderCanvasTabs();
    renderCanvasView();
    return;
  }
  state.canvas.doc = result.doc;
  state.canvas.status = 'ok';
  state.canvas.canvases = state.canvas.canvases.map((entry) => (
    entry.id === result.canvas.id ? result.canvas : entry
  ));
  renderCanvasTabs();
  renderCanvasView();
}

function renderCanvasView() {
  if (!el.canvasViewport) return;
  const hasProject = Boolean(state.projectId);
  const hasCanvas = state.canvas.canvases.length > 0;
  const ready = canvasReady();
  const row = canvasRow();
  el.canvasEmpty.hidden = !(hasProject && !hasCanvas);
  el.canvasPlaceholder.hidden = !(hasProject && hasCanvas && !ready && state.canvas.status !== '');
  el.canvasViewport.hidden = !ready;
  el.canvasToolbar.hidden = !hasCanvas;
  if (!hasCanvas && el.canvasEmptyTitle) {
    const paths = (state.project && state.project.paths) || [];
    el.canvasEmptyTitle.textContent = paths.length ? '这个项目还没有画布' : '先给项目设置文件夹';
    el.canvasEmptyHint.textContent = paths.length
      ? '点页签栏最后的「+」新建一张画布，把工单、用例、资料摆上去，用连线理清关系；也可以先写一张便利贴。'
      : '画布文件保存在项目文件夹里，请先到「配置」页签设置至少一个文件夹。';
  }
  const controls = [el.canvasAddElement, el.canvasAddSticky, el.canvasAutodraw,
    el.canvasZoomIn, el.canvasZoomOut, el.canvasFit, el.canvasDelete, el.canvasExport];
  controls.forEach((button) => { if (button) button.disabled = !ready; });
  el.canvasDeleteNode.disabled = !(ready && state.canvas.selectedKind === 'node');
  if (state.canvas.status === 'missing' || state.canvas.status === 'corrupt') renderCanvasPlaceholder(row);
  if (!ready) return;
  applyCanvasTransform();
  renderCanvasNodes();
}

function renderCanvasPlaceholder(row) {
  const removed = row ? row.folder_removed : false;
  const path = row ? row.storage_path + '\\.pjm-harness\\canvas\\' + row.filename : '';
  el.canvasPlaceholderTitle.textContent = state.canvas.status === 'corrupt'
    ? '画布文件已损坏'
    : removed ? '存储文件夹已不在项目的文件夹列表里' : '画布文件已缺失';
  el.canvasPlaceholderHint.textContent = state.canvas.status === 'corrupt'
    ? '请检查或移除该画布；原文件不会被覆盖。' + (path ? '路径：' + path : '')
    : (removed ? '把文件夹加回项目，或重新指定存储文件夹。' : '预期路径：' + path);
  el.canvasRelocatePath.textContent = '';
  ((state.project && state.project.paths) || []).forEach((option) => {
    const item = document.createElement('option');
    item.value = option;
    item.textContent = option;
    el.canvasRelocatePath.appendChild(item);
  });
  el.canvasRelocatePath.hidden = state.canvas.status === 'corrupt';
  el.canvasRelocate.hidden = state.canvas.status === 'corrupt';
}

function applyCanvasTransform() {
  const view = (state.canvas.doc && state.canvas.doc.view) || { zoom: 1, pan_x: 0, pan_y: 0 };
  el.canvasWorld.style.transform =
    'translate(' + view.pan_x + 'px, ' + view.pan_y + 'px) scale(' + view.zoom + ')';
  el.canvasZoom.textContent = Math.round(view.zoom * 100) + '%';
}

function nodeElement(node) {
  const div = document.createElement('div');
  div.className = 'canvas-node' + (node.broken ? ' is-broken' : '')
    + (state.canvas.selectedKind === 'node' && state.canvas.selectedId === node.id ? ' is-selected' : '');
  div.dataset.kind = node.kind;
  div.dataset.nodeId = node.id;
  div.style.transform = 'translate(' + node.x + 'px, ' + node.y + 'px)';
  div.tabIndex = -1;
  div.setAttribute('role', 'button');
  div.setAttribute('aria-label', node.kind === 'sticky'
    ? '便利贴：' + (node.text || '空')
    : (node.summary || '引用节点') + (node.broken ? '（已删除）' : ''));
  if (node.kind === 'sticky') {
    div.dataset.color = node.color || 'default';
    const body = document.createElement('div');
    body.className = 'canvas-node__sticky';
    body.textContent = node.text || '';
    div.appendChild(body);
  } else {
    // 工单节点用类型的配置色：只设自定义属性（CSP 不允许内联 style 属性），颜色不落画布文件
    if (node.kind === 'item' && node.color) div.style.setProperty('--canvas-node-color', node.color);
    if (node.kind === 'file' && node.thumb) {
      // 图片资料直接给一张缩略图：节点只比常规节点大一点，原图多大都按容器裁切
      div.classList.add('has-thumb');
      const thumb = document.createElement('img');
      thumb.className = 'canvas-node__thumb';
      thumb.alt = '';
      thumb.draggable = false;
      thumb.loading = 'lazy';
      thumb.decoding = 'async';
      thumb.src = canvasMediaUrl(node.thumb);
      // 图片被移走 / 格式认不出来时收回成普通节点，别留一块空白
      thumb.addEventListener('error', () => {
        div.classList.remove('has-thumb');
        thumb.remove();
      });
      div.appendChild(thumb);
    }
    if (node.kind === 'file' && node.audio) canvasAudioPlayer(div, node);
    if (node.kind === 'file' && node.video) canvasVideoPreview(div, node);
    const summary = document.createElement('div');
    summary.className = 'canvas-node__summary';
    summary.textContent = node.summary || '';
    div.appendChild(summary);
    if (node.broken) {
      const badge = document.createElement('span');
      badge.className = 'canvas-node__broken';
      badge.textContent = '已删除';
      div.appendChild(badge);
    }
  }
  // 便利贴也能当连线起点 / 终点
  const handle = document.createElement('button');
  handle.type = 'button';
  handle.className = 'canvas-handle';
  handle.dataset.canvasHandle = node.id;
  handle.setAttribute('aria-label', '从这里拖出连线');
  div.appendChild(handle);
  return div;
}

function renderCanvasNodes() {
  const doc = state.canvas.doc;
  el.canvasNodes.textContent = '';
  (doc.nodes || []).forEach((node) => {
    const preview = state.canvas.preview && state.canvas.preview.id === node.id ? state.canvas.preview : null;
    const shown = preview ? { ...node, x: preview.x, y: preview.y } : node;
    el.canvasNodes.appendChild(nodeElement(shown));
  });
  if (state.canvas.selectedKind === 'node') {
    const div = el.canvasNodes.querySelector('[data-node-id="' + CSS.escape(state.canvas.selectedId) + '"]');
    const node = (doc.nodes || []).find((entry) => entry.id === state.canvas.selectedId);
    if (div && node && node.kind === 'sticky') {
      const palette = document.createElement('div');
      palette.className = 'canvas-palette';
      CANVAS_COLORS.forEach((color) => {
        const dot = document.createElement('button');
        dot.type = 'button';
        dot.className = 'canvas-palette__dot';
        dot.dataset.color = color;
        dot.setAttribute('aria-label', '便利贴颜色：' + color);
        palette.appendChild(dot);
      });
      div.appendChild(palette);
    }
  }
  renderCanvasEdges();
}

function renderCanvasEdges() {
  const doc = state.canvas.doc;
  const svg = el.canvasEdges;
  if (!doc || !svg) return;
  svg.textContent = '';
  const defs = document.createElementNS(SVG_NS, 'defs');
  const marker = document.createElementNS(SVG_NS, 'marker');
  marker.setAttribute('id', 'canvas-arrow');
  marker.setAttribute('viewBox', '0 0 10 10');
  marker.setAttribute('refX', '9');
  marker.setAttribute('refY', '5');
  marker.setAttribute('markerWidth', '6');
  marker.setAttribute('markerHeight', '6');
  marker.setAttribute('orient', 'auto-start-reverse');
  const tip = document.createElementNS(SVG_NS, 'path');
  tip.setAttribute('d', 'M 0 0 L 10 5 L 0 10 z');
  tip.setAttribute('fill', 'currentColor');
  tip.setAttribute('class', 'canvas-arrow');
  marker.appendChild(tip);
  defs.appendChild(marker);
  svg.appendChild(defs);

  const nodes = doc.nodes || [];
  const positions = new Map();
  nodes.forEach((node) => {
    const preview = state.canvas.preview && state.canvas.preview.id === node.id ? state.canvas.preview : null;
    const div = el.canvasNodes.querySelector('[data-node-id="' + CSS.escape(node.id) + '"]');
    positions.set(node.id, {
      x: preview ? preview.x : node.x,
      y: preview ? preview.y : node.y,
      width: div ? div.offsetWidth : CANVAS_NODE_WIDTH,
      height: div ? div.offsetHeight : 44,
    });
  });
  (doc.edges || []).forEach((edge) => {
    const from = positions.get(edge.from_id);
    const to = positions.get(edge.to_id);
    if (!from || !to) return;
    const x1 = from.x + from.width;
    const y1 = from.y + from.height / 2;
    const x2 = to.x;
    const y2 = to.y + to.height / 2;
    const d = 'M ' + x1 + ' ' + y1 + ' L ' + x2 + ' ' + y2;
    const path = document.createElementNS(SVG_NS, 'path');
    path.setAttribute('d', d);
    path.setAttribute('class', 'canvas-edge'
      + (state.canvas.selectedKind === 'edge' && state.canvas.selectedId === edge.id ? ' is-selected' : ''));
    path.dataset.edgeId = edge.id;
    const hit = document.createElementNS(SVG_NS, 'path');
    hit.setAttribute('d', d);
    hit.setAttribute('class', 'canvas-edge-hit');
    hit.dataset.edgeId = edge.id;
    svg.appendChild(path);
    svg.appendChild(hit);
    const label = (edge.label || '').trim();
    if (label) {
      const text = document.createElementNS(SVG_NS, 'text');
      text.setAttribute('x', (x1 + x2) / 2);
      text.setAttribute('y', (y1 + y2) / 2 - 4);
      text.setAttribute('class', 'canvas-edge-label');
      text.setAttribute('text-anchor', 'middle');
      text.dataset.edgeId = edge.id;
      text.textContent = label.length > 14 ? label.slice(0, 14) + '…' : label;
      const title = document.createElementNS(SVG_NS, 'title');
      title.textContent = label;
      text.appendChild(title);
      svg.appendChild(text);
    }
  });
}

function canvasCenter() {
  const rect = el.canvasViewport.getBoundingClientRect();
  const view = (state.canvas.doc && state.canvas.doc.view) || { zoom: 1, pan_x: 0, pan_y: 0 };
  return {
    x: (rect.width / 2 - view.pan_x) / view.zoom - CANVAS_NODE_WIDTH / 2,
    y: (rect.height / 2 - view.pan_y) / view.zoom - 22,
  };
}

async function setCanvasView(zoom, panX, panY) {
  if (!canvasReady()) return;
  state.canvas.doc.view = { zoom, pan_x: panX, pan_y: panY };
  applyCanvasTransform();
  saveCanvasViewSoon();
}

function saveCanvasViewSoon() {
  if (state.canvas.viewTimer) clearTimeout(state.canvas.viewTimer);
  state.canvas.viewTimer = setTimeout(() => {
    state.canvas.viewTimer = null;
    sendCanvasView();
  }, 300);
}

async function sendCanvasView() {
  if (!canvasReady()) return;
  const view = state.canvas.doc.view;
  const result = await call('save_canvas_view', state.canvas.id, view.zoom, view.pan_x, view.pan_y);
  if (!result.ok) {
    state.canvas.unsaved = true;
    toast(result.error || '本次修改未能保存，请检查项目文件夹', 'error');
  } else {
    state.canvas.unsaved = false;
  }
}

async function flushCanvasView() {
  if (!canvasReady()) return;
  if (state.canvas.viewTimer) {
    clearTimeout(state.canvas.viewTimer);
    state.canvas.viewTimer = null;
  }
  await sendCanvasView();
}

function zoomCanvasAt(factor, clientX, clientY) {
  if (!canvasReady()) return;
  const view = state.canvas.doc.view;
  const rect = el.canvasViewport.getBoundingClientRect();
  const px = clientX - rect.left;
  const py = clientY - rect.top;
  const worldX = (px - view.pan_x) / view.zoom;
  const worldY = (py - view.pan_y) / view.zoom;
  const zoom = Math.min(2, Math.max(0.25, Math.round(view.zoom * factor * 100) / 100));
  setCanvasView(zoom, px - worldX * zoom, py - worldY * zoom);
}

async function fitCanvas() {
  if (!canvasReady()) return;
  const nodes = state.canvas.doc.nodes || [];
  const rect = el.canvasViewport.getBoundingClientRect();
  if (!nodes.length) {
    setCanvasView(1, 0, 0);
    return;
  }
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  nodes.forEach((node) => {
    const div = el.canvasNodes.querySelector('[data-node-id="' + CSS.escape(node.id) + '"]');
    const width = div ? div.offsetWidth : CANVAS_NODE_WIDTH;
    const height = div ? div.offsetHeight : 44;
    minX = Math.min(minX, node.x);
    minY = Math.min(minY, node.y);
    maxX = Math.max(maxX, node.x + width);
    maxY = Math.max(maxY, node.y + height);
  });
  const margin = 40;
  const zoom = Math.min(2, Math.max(0.25,
    Math.min((rect.width - margin * 2) / Math.max(1, maxX - minX),
      (rect.height - margin * 2) / Math.max(1, maxY - minY))));
  const rounded = Math.round(zoom * 100) / 100;
  setCanvasView(rounded, (rect.width - (maxX - minX) * rounded) / 2 - minX * rounded,
    (rect.height - (maxY - minY) * rounded) / 2 - minY * rounded);
}

function selectCanvasNode(nodeId) {
  state.canvas.selectedKind = 'node';
  state.canvas.selectedId = nodeId;
  renderCanvasNodes();
  renderCanvasView();
}

function selectCanvasEdge(edgeId) {
  state.canvas.selectedKind = 'edge';
  state.canvas.selectedId = edgeId;
  renderCanvasNodes();
  renderCanvasView();
}

function clearCanvasSelection() {
  if (!state.canvas.selectedId) return;
  state.canvas.selectedKind = '';
  state.canvas.selectedId = '';
  renderCanvasNodes();
  renderCanvasView();
}

async function deleteCanvasNode(nodeId) {
  const node = (state.canvas.doc.nodes || []).find((entry) => entry.id === nodeId);
  if (!node || !canvasReady()) return;
  const edges = (state.canvas.doc.edges || []).filter((edge) => (
    edge.from_id === nodeId || edge.to_id === nodeId)).length;
  const message = node.kind === 'sticky'
    ? '便利贴的文字删除后不可恢复。' + (edges ? '同时删除 ' + edges + ' 条连线。' : '')
    : '只从画布移除，不会删除工单 / 用例 / 资料本身。' + (edges ? '同时删除 ' + edges + ' 条连线。' : '');
  const confirmed = await confirmDialog({ title: '删除这个节点？', message, okLabel: '删除' });
  if (!confirmed) return;
  const result = await call('delete_canvas_node', state.canvas.id, nodeId);
  if (!result.ok) {
    toast(result.error || '删除失败', 'error');
    return;
  }
  state.canvas.selectedKind = '';
  state.canvas.selectedId = '';
  await openCanvas(state.canvas.id);
}

async function deleteCanvasEdge(edgeId) {
  if (!canvasReady()) return;
  const result = await call('delete_canvas_edge', state.canvas.id, edgeId);
  if (!result.ok) {
    toast(result.error || '删除失败', 'error');
    return;
  }
  state.canvas.selectedKind = '';
  state.canvas.selectedId = '';
  await openCanvas(state.canvas.id);
}

function canvasSelectionKind() {
  return state.canvas.selectedKind;
}

async function removeCanvasSelection() {
  if (!state.canvas.selectedId) return;
  if (state.canvas.selectedKind === 'node') await deleteCanvasNode(state.canvas.selectedId);
  else if (state.canvas.selectedKind === 'edge') await deleteCanvasEdge(state.canvas.selectedId);
}

async function commitStickyText(nodeId, text) {
  const node = (state.canvas.doc.nodes || []).find((entry) => entry.id === nodeId);
  const value = (text || '').slice(0, 500);
  if (!node || value === (node.text || '')) return;
  const result = await call('update_canvas_node', state.canvas.id, nodeId, { text: value });
  if (!result.ok) {
    toast(result.error || '保存失败', 'error');
    await openCanvas(state.canvas.id);
    return;
  }
  node.text = value;
  node.updated_at = result.node.updated_at || node.updated_at;
  renderCanvasNodes();
}

function startEdgeLabelEdit(edge) {
  if (state.canvas.editingEdge || !canvasReady()) return;
  const from = (state.canvas.doc.nodes || []).find((entry) => entry.id === edge.from_id);
  const to = (state.canvas.doc.nodes || []).find((entry) => entry.id === edge.to_id);
  if (!from || !to) return;
  const fromDiv = el.canvasNodes.querySelector('[data-node-id="' + CSS.escape(from.id) + '"]');
  const toDiv = el.canvasNodes.querySelector('[data-node-id="' + CSS.escape(to.id) + '"]');
  const x1 = from.x + (fromDiv ? fromDiv.offsetWidth : CANVAS_NODE_WIDTH);
  const y1 = from.y + (fromDiv ? fromDiv.offsetHeight : 44) / 2;
  const x2 = to.x;
  const y2 = to.y + (toDiv ? toDiv.offsetHeight : 44) / 2;
  const input = document.createElement('input');
  input.type = 'text';
  input.className = 'canvas-edge__edit';
  input.maxLength = 30;
  input.value = edge.label || '';
  input.style.left = (x1 + x2) / 2 + 'px';
  input.style.top = (y1 + y2) / 2 + 'px';
  input.setAttribute('aria-label', '连线名称');
  el.canvasNodes.appendChild(input);
  state.canvas.editingEdge = edge.id;
  input.focus();
  input.select();
  let settled = false;
  const finish = async (commit) => {
    if (settled) return;
    settled = true;
    state.canvas.editingEdge = '';
    const value = input.value.trim();
    input.remove();
    if (!commit || value === (edge.label || '')) {
      renderCanvasEdges();
      return;
    }
    const result = await call('set_canvas_edge_label', state.canvas.id, edge.id, value);
    if (!result.ok) {
      toast(result.error || '连线名称没保存成功', 'error');
      await openCanvas(state.canvas.id);
      return;
    }
    edge.label = result.edge.label;
    renderCanvasEdges();
  };
  input.addEventListener('keydown', (event) => {
    event.stopPropagation();
    if (event.key === 'Enter') {
      event.preventDefault();
      input.blur();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      finish(false);
    }
  });
  input.addEventListener('blur', () => finish(true), { once: true });
}

function beginStickyEdit(nodeId) {
  const div = el.canvasNodes.querySelector('[data-node-id="' + CSS.escape(nodeId) + '"]');
  const node = (state.canvas.doc.nodes || []).find((entry) => entry.id === nodeId);
  if (!div || !node || node.kind !== 'sticky') return;
  state.canvas.editing = nodeId;
  div.setAttribute('contenteditable', 'plaintext-only');
  let body = div.querySelector('.canvas-node__sticky');
  if (!body) {
    body = document.createElement('div');
    body.className = 'canvas-node__sticky';
    div.appendChild(body);
  }
  body.textContent = node.text || '';
  body.focus();
  const finish = () => {
    if (state.canvas.editing !== nodeId) return;
    state.canvas.editing = '';
    div.removeAttribute('contenteditable');
    commitStickyText(nodeId, body.textContent || '');
  };
  div.addEventListener('blur', finish, { once: true });
  div.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      div.blur();
    }
    event.stopPropagation();
  });
  div.addEventListener('input', () => {
    if ((body.textContent || '').length > 500) body.textContent = body.textContent.slice(0, 500);
  });
}

async function openCanvasReference(node) {
  if (node.broken) {
    toast('该对象已被删除', 'error');
    return;
  }
  if (node.kind === 'item') {
    state.keyword = '';
    state.status = 'all';
    state.priority = 'all';
    el.search.value = '';
    await setSection('items');
    state.selectedId = node.ref_id;
    await openItemDialog(node.ref_id);
  } else if (node.kind === 'case') {
    await setSection('tests');
    state.testView = 'cases';
    state.testKeyword = '';
    el.testSearch.value = '';
    await refreshTests();
    selectTestCase(node.ref_id);
  } else if (node.kind === 'file') {
    await setSection('files');
    await refreshFiles();
    selectFile(node.ref_id);
  }
}

async function addCanvasEntries(kind, entries, offset) {
  if (!canvasReady() || !entries.length) return;
  const center = canvasCenter();
  const columns = Math.max(1, Math.ceil(Math.sqrt(entries.length)));
  for (let index = 0; index < entries.length; index += 1) {
    const x = Math.round(center.x + (index % columns) * 210 + (offset || 0));
    const y = Math.round(center.y + Math.floor(index / columns) * 90);
    const entry = entries[index];
    const result = await call('add_canvas_node', state.canvas.id, kind,
      kind === 'sticky' ? '' : entry.ref_id, x, y, entry.text || '', entry.color || '');
    if (!result.ok) toast(result.error || '添加失败', 'error');
  }
  await openCanvas(state.canvas.id);
}

async function addCanvasSticky(point) {
  if (!canvasReady()) return;
  const center = canvasCenter();
  const x = Math.round(point ? point.x : center.x);
  const y = Math.round(point ? point.y : center.y);
  const result = await call('add_canvas_node', state.canvas.id, 'sticky', '', x, y, '', 'default');
  if (!result.ok) {
    toast(result.error || '添加失败', 'error');
    return;
  }
  await openCanvas(state.canvas.id);
  beginStickyEdit(result.node.id);
}

/** 光标位置换回画布坐标（右键菜单里“在这里加便利贴”用）。 */
function canvasPointAt(event) {
  const rect = el.canvasViewport.getBoundingClientRect();
  const view = (state.canvas.doc && state.canvas.doc.view) || { zoom: 1, pan_x: 0, pan_y: 0 };
  return {
    x: (event.clientX - rect.left - view.pan_x) / view.zoom,
    y: (event.clientY - rect.top - view.pan_y) / view.zoom,
  };
}

async function autodrawCanvas() {
  if (!canvasReady()) return;
  if ((state.canvas.doc.nodes || []).length) {
    const confirmed = await confirmDialog({
      title: '按工单关系自动画图？',
      message: '把还没上画布的工单和它们关联的用例补上，并把工单之间、工单与用例之间的关联画成连线。'
        + '已经摆好的节点和连线保留不动。',
      okLabel: '自动画图',
    });
    if (!confirmed) return;
  }
  const result = await call('autodraw_canvas', state.canvas.id);
  if (!result.ok) {
    toast(result.error || '自动画图失败', 'error');
    return;
  }
  await openCanvas(state.canvas.id);
  await fitCanvas();
  const skipped = result.skipped_edges
    ? '，' + result.skipped_edges + ' 条连线会成环已跳过' : '';
  toast(result.added_nodes || result.added_edges
    ? '新增 ' + result.added_nodes + ' 个节点、' + result.added_edges + ' 条连线' + skipped
    : '所有工单都已在画布上' + skipped);
}

function canvasNodeMenuItems(node) {
  const items = node.kind === 'sticky'
    ? [{ label: '编辑文字', icon: 'i-edit', onSelect: () => beginStickyEdit(node.id) }]
    : [{ label: '打开详情', icon: 'i-arrow-up-right', onSelect: () => openCanvasReference(node) }];
  items.push({ separator: true });
  items.push({ label: '删除节点', icon: 'i-trash', onSelect: () => deleteCanvasNode(node.id) });
  return items;
}

function canvasEdgeMenuItems(edge) {
  return [
    { label: '重命名连线', icon: 'i-edit', onSelect: () => startEdgeLabelEdit(edge) },
    { label: '删除连线', icon: 'i-trash', onSelect: () => deleteCanvasEdge(edge.id) },
  ];
}

function canvasBlankMenuItems(event) {
  const point = canvasPointAt(event);
  return [
    { label: '添加便利贴', icon: 'i-plus', onSelect: () => addCanvasSticky(point) },
    { label: '添加元素…', icon: 'i-layers', onSelect: () => openCanvasPicker() },
    { separator: true },
    { label: '自动画图', icon: 'i-spark', onSelect: () => autodrawCanvas() },
    { label: '适应画布', icon: 'i-grid', onSelect: () => fitCanvas() },
  ];
}

async function updateStickyColor(nodeId, color) {
  const result = await call('update_canvas_node', state.canvas.id, nodeId, { color });
  if (!result.ok) {
    toast(result.error || '保存失败', 'error');
    return;
  }
  const node = (state.canvas.doc.nodes || []).find((entry) => entry.id === nodeId);
  if (node) node.color = color;
  renderCanvasNodes();
}

async function createCanvasQuick() {
  if (!state.projectId) return;
  const paths = (state.project && state.project.paths) || [];
  if (!paths.length) {
    toast('请先为项目设置文件夹，画布需要保存在项目文件夹里', 'error');
    return;
  }
  if (state.canvas.canvases.length >= 20) {
    toast('画布数量已达上限（20）', 'error');
    return;
  }
  // 只有一个工作文件夹就直接建；有多个才问存在哪个 .pjm-harness 下
  if (paths.length > 1) {
    openCanvasFolderPick();
    return;
  }
  await createCanvasIn(paths[0]);
}

async function createCanvasIn(storagePath) {
  const result = await call('create_canvas', state.projectId, '', storagePath || '');
  if (!result.ok) {
    toast(result.error || '画布创建失败', 'error');
    return;
  }
  await refreshCanvases();
  await openCanvas(result.canvas.id);
}

function openCanvasFolderPick() {
  const paths = (state.project && state.project.paths) || [];
  state.canvas.pendingPath = paths[0] || '';
  el.canvasFolderList.textContent = '';
  paths.forEach((path) => {
    const row = document.createElement('label');
    row.className = 'canvas-picker-item';
    const box = document.createElement('input');
    box.type = 'radio';
    box.name = 'canvas-folder';
    box.value = path;
    box.checked = path === state.canvas.pendingPath;
    box.addEventListener('change', () => { state.canvas.pendingPath = path; });
    const label = document.createElement('span');
    label.textContent = path;
    row.appendChild(box);
    row.appendChild(label);
    el.canvasFolderList.appendChild(row);
  });
  el.canvasFolderContext.textContent = '共 ' + paths.length + ' 个文件夹';
  el.canvasFolderDialog.showModal();
}

async function confirmCanvasFolderPick() {
  const path = state.canvas.pendingPath;
  if (!path) return;
  closeDialog(el.canvasFolderDialog);
  await createCanvasIn(path);
}

function startCanvasTabRename(entry, button) {
  if (state.canvas.editingTab) return;
  state.canvas.editingTab = entry.id;
  const input = document.createElement('input');
  input.type = 'text';
  input.className = 'canvas-tab__edit';
  input.maxLength = 30;
  input.value = entry.name;
  input.setAttribute('aria-label', '画布名称');
  button.textContent = '';
  button.appendChild(input);
  input.focus();
  input.select();
  let settled = false;
  const finish = async (commit) => {
    if (settled) return;
    settled = true;
    state.canvas.editingTab = '';
    const value = input.value.trim();
    if (!commit || !value || value === entry.name) {
      renderCanvasTabs();
      return;
    }
    const result = await call('rename_canvas', entry.id, value);
    if (!result.ok) {
      toast(result.error || '重命名失败', 'error');
      renderCanvasTabs();
      return;
    }
    if (result.file_error) toast(result.file_error, 'error');
    await refreshCanvases();
  };
  input.addEventListener('keydown', (event) => {
    event.stopPropagation();
    if (event.key === 'Enter') {
      event.preventDefault();
      input.blur();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      finish(false);
    }
  });
  input.addEventListener('blur', () => finish(true), { once: true });
}

async function deleteCurrentCanvas() {
  const row = canvasRow();
  if (!row) return;
  const confirmed = await confirmDialog({
    title: '删除画布？',
    message: '画布文件会一并删除，不可恢复。',
    okLabel: '删除',
  });
  if (!confirmed) return;
  const result = await call('delete_canvas', state.canvas.id);
  if (!result.ok) {
    toast(result.error || '删除失败', 'error');
    return;
  }
  if (result.file_removed === false) {
    toast('画布已删除，但画布文件未能移除，请手动清理：' + result.path, 'error');
  }
  state.canvas.id = '';
  await refreshCanvases();
}

async function relocateCurrentCanvas() {
  const path = el.canvasRelocatePath.value;
  if (!path) return;
  const result = await call('relocate_canvas', state.canvas.id, path);
  if (!result.ok) {
    toast(result.error || '重新指定失败', 'error');
    return;
  }
  await refreshCanvases();
}

// 添加元素选择器
function pickerKind() {
  return state.canvas.picker.kind;
}

async function openCanvasPicker() {
  state.canvas.picker.selected = new Set();
  state.canvas.picker.keyword = '';
  el.canvasPickerSearch.value = '';
  state.canvas.picker.kind = 'item';
  el.canvasPicker.querySelectorAll('[data-picker-kind]').forEach((button) => {
    button.setAttribute('aria-selected', String(button.dataset.pickerKind === 'item'));
  });
  el.canvasPicker.showModal();
  await loadPickerList('item');
}

async function loadPickerList(kind) {
  const token = ++state.canvas.picker.seq;
  if (!state.canvas.picker.lists[kind]) {
    let entries = [];
    if (kind === 'item') {
      const result = await call('list_work_items', state.projectId, 'all', 'all', '', '');
      entries = (result.items || []).map((item) => ({
        ref_id: item.id, label: item.ref + ' ' + item.title, meta: item.status_label || '',
      }));
    } else if (kind === 'case') {
      const result = await call('list_test_cases', state.projectId, '', '');
      entries = (result.cases || []).map((entry) => ({
        ref_id: entry.id, label: entry.ref + ' ' + entry.title, meta: '',
      }));
    } else {
      const result = await call('list_project_files', state.projectId, '');
      entries = (result.files || []).filter((file) => !file.missing).map((file) => ({
        ref_id: file.id, label: file.name, meta: file.vpath,
      }));
    }
    state.canvas.picker.lists[kind] = entries;
  }
  if (token !== state.canvas.picker.seq) return;
  renderPickerList();
}

function renderPickerList() {
  const kind = pickerKind();
  const entries = state.canvas.picker.lists[kind] || [];
  const keyword = state.canvas.picker.keyword.trim().toLowerCase();
  const shown = keyword
    ? entries.filter((entry) => (entry.label + ' ' + entry.meta).toLowerCase().includes(keyword))
    : entries;
  el.canvasPickerList.textContent = '';
  shown.slice(0, 300).forEach((entry) => {
    const row = document.createElement('label');
    row.className = 'canvas-picker-item';
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.value = entry.ref_id;
    box.checked = state.canvas.picker.selected.has(entry.ref_id);
    box.addEventListener('change', () => {
      if (box.checked) state.canvas.picker.selected.add(entry.ref_id);
      else state.canvas.picker.selected.delete(entry.ref_id);
      el.canvasPickerAdd.disabled = state.canvas.picker.selected.size === 0;
      el.canvasPickerCount.textContent = state.canvas.picker.selected.size
        ? '已选 ' + state.canvas.picker.selected.size + ' 项' : '';
    });
    const label = document.createElement('span');
    label.textContent = entry.label;
    row.appendChild(box);
    row.appendChild(label);
    if (entry.meta) {
      const meta = document.createElement('span');
      meta.className = 'canvas-picker-item__meta';
      meta.textContent = entry.meta;
      row.appendChild(meta);
    }
    el.canvasPickerList.appendChild(row);
  });
  el.canvasPickerEmpty.hidden = shown.length > 0;
  if (!shown.length) el.canvasPickerEmpty.textContent = '没有可添加的' + ({ item: '工单', case: '用例', file: '资料' })[kind];
  el.canvasPickerAdd.disabled = state.canvas.picker.selected.size === 0;
}

async function addPickedEntries() {
  const kind = pickerKind();
  const entries = (state.canvas.picker.lists[kind] || []).filter((entry) => (
    state.canvas.picker.selected.has(entry.ref_id)));
  closeDialog(el.canvasPicker);
  await addCanvasEntries(kind, entries, 0);
}

// 导出
async function openRootDialog() {
  if (!canvasReady()) return;
  state.canvas.rootId = (state.canvas.doc.nodes || []).length ? state.canvas.doc.nodes[0].id : '';
  el.canvasRootSearch.value = '';
  renderRootList('');
  el.canvasRootDialog.showModal();
}

function nodeTitleForRoot(node) {
  if (node.kind === 'sticky') return (node.text || '（空便利贴）').slice(0, 40);
  return node.summary || '引用节点';
}

function renderRootList(keyword) {
  const nodes = state.canvas.doc.nodes || [];
  const text = keyword.trim().toLowerCase();
  const shown = text ? nodes.filter((node) => nodeTitleForRoot(node).toLowerCase().includes(text)) : nodes;
  el.canvasRootList.textContent = '';
  shown.forEach((node) => {
    const row = document.createElement('label');
    row.className = 'canvas-picker-item';
    const box = document.createElement('input');
    box.type = 'radio';
    box.name = 'canvas-root';
    box.value = node.id;
    box.checked = node.id === state.canvas.rootId;
    box.addEventListener('change', () => { state.canvas.rootId = node.id; });
    const label = document.createElement('span');
    label.textContent = nodeTitleForRoot(node) + (node.broken ? '（已删除）' : '');
    row.appendChild(box);
    row.appendChild(label);
    el.canvasRootList.appendChild(row);
  });
  el.canvasRootEmpty.hidden = shown.length > 0;
  if (!shown.length) el.canvasRootEmpty.textContent = '没有匹配的节点';
  el.canvasRootExport.disabled = !state.canvas.rootId;
  el.canvasRootContext.textContent = '共 ' + nodes.length + ' 个节点';
}

function downloadBytes(filename, base64) {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  const blob = new Blob([bytes], { type: 'application/vnd.xmind.workbook' });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function runCanvasExport() {
  if (!canvasReady() || !state.canvas.rootId) return;
  const result = await call('export_canvas', state.canvas.id, state.canvas.rootId);
  if (!result.ok) {
    toast(result.error || '导出失败', 'error');
    return;
  }
  const saved = await call('save_bytes', result.filename, result.content_base64, 'xmind');
  if (!saved.ok && saved.unsupported) {
    downloadBytes(result.filename, result.content_base64);
  } else if (!saved.ok) {
    toast(saved.error || '导出失败', 'error');
    return;
  } else if (!saved.saved) {
    closeDialog(el.canvasRootDialog);
    return;
  }
  closeDialog(el.canvasRootDialog);
  const skipped = result.skipped ? '，' + result.skipped + ' 个未连线的节点未包含' : '';
  toast('已导出 ' + result.exported + ' 个节点' + skipped);
}

// 视口手势
function beginCanvasDrag(event) {
  if (event.button) return; // 右键留给右键菜单，不拖动节点
  const nodeDiv = event.target.closest ? event.target.closest('.canvas-node') : null;
  if (!nodeDiv || state.canvas.editing) return;
  if (event.target.closest('.canvas-handle') || event.target.closest('.canvas-palette')
    || event.target.closest('.canvas-node__play')) return; // 播放按钮归它自己，别当成拖动节点
  const node = (state.canvas.doc.nodes || []).find((entry) => entry.id === nodeDiv.dataset.nodeId);
  if (!node || !canvasReady()) return;
  event.preventDefault();
  const startX = event.clientX;
  const startY = event.clientY;
  const originX = node.x;
  const originY = node.y;
  const zoom = state.canvas.doc.view.zoom || 1;
  let moved = false;
  nodeDiv.classList.add('is-dragging');
  const move = (moveEvent) => {
    const dx = (moveEvent.clientX - startX) / zoom;
    const dy = (moveEvent.clientY - startY) / zoom;
    if (!moved && Math.abs(moveEvent.clientX - startX) + Math.abs(moveEvent.clientY - startY) < 3) return;
    moved = true;
    state.canvas.preview = { id: node.id, x: Math.round((originX + dx) * 10) / 10,
      y: Math.round((originY + dy) * 10) / 10 };
    nodeDiv.style.transform = 'translate(' + state.canvas.preview.x + 'px, ' + state.canvas.preview.y + 'px)';
    renderCanvasEdges();
  };
  const up = async () => {
    window.removeEventListener('pointermove', move);
    window.removeEventListener('pointerup', up);
    nodeDiv.classList.remove('is-dragging');
    const preview = state.canvas.preview;
    state.canvas.preview = null;
    if (!moved) {
      selectCanvasNode(node.id);
      return;
    }
    const result = await call('update_canvas_node', state.canvas.id, node.id,
      { x: preview.x, y: preview.y });
    if (!result.ok) {
      toast(result.error || '本次修改未能保存，请检查项目文件夹', 'error');
      state.canvas.unsaved = true;
      await openCanvas(state.canvas.id);
      return;
    }
    node.x = preview.x;
    node.y = preview.y;
    renderCanvasNodes();
  };
  window.addEventListener('pointermove', move);
  window.addEventListener('pointerup', up, { once: true });
}

function beginCanvasConnect(event, handle) {
  event.preventDefault();
  event.stopPropagation();
  if (!canvasReady()) return;
  const nodeId = handle.dataset.canvasHandle;
  const rect = el.canvasViewport.getBoundingClientRect();
  const temp = document.createElementNS(SVG_NS, 'path');
  temp.setAttribute('class', 'canvas-temp-edge');
  el.canvasEdges.appendChild(temp);
  const move = (moveEvent) => {
    const from = (state.canvas.doc.nodes || []).find((entry) => entry.id === nodeId);
    if (!from) return;
    const fromDiv = el.canvasNodes.querySelector('[data-node-id="' + CSS.escape(nodeId) + '"]');
    const x1 = from.x + (fromDiv ? fromDiv.offsetWidth : CANVAS_NODE_WIDTH);
    const y1 = from.y + (fromDiv ? fromDiv.offsetHeight : 44) / 2;
    const view = state.canvas.doc.view;
    const x2 = (moveEvent.clientX - rect.left - view.pan_x) / view.zoom;
    const y2 = (moveEvent.clientY - rect.top - view.pan_y) / view.zoom;
    temp.setAttribute('d', 'M ' + x1 + ' ' + y1 + ' L ' + x2 + ' ' + y2);
  };
  const up = async (upEvent) => {
    window.removeEventListener('pointermove', move);
    window.removeEventListener('pointerup', up);
    temp.remove();
    const target = document.elementFromPoint(upEvent.clientX, upEvent.clientY);
    const targetDiv = target && target.closest ? target.closest('.canvas-node') : null;
    if (!targetDiv || targetDiv.dataset.nodeId === nodeId) return;
    const result = await call('add_canvas_edge', state.canvas.id, nodeId, targetDiv.dataset.nodeId);
    if (!result.ok) {
      toast(result.error || '连线失败', 'error');
      return;
    }
    await openCanvas(state.canvas.id);
  };
  window.addEventListener('pointermove', move);
  window.addEventListener('pointerup', up, { once: true });
}

function beginCanvasPan(event) {
  if (!canvasReady() || event.button) return;
  if (event.target.closest('.canvas-node') || event.target.closest('.canvas-edge-hit')) return;
  const startX = event.clientX;
  const startY = event.clientY;
  const view = state.canvas.doc.view;
  const originPanX = view.pan_x;
  const originPanY = view.pan_y;
  let moved = false;
  el.canvasViewport.setPointerCapture(event.pointerId);
  const move = (moveEvent) => {
    const dx = moveEvent.clientX - startX;
    const dy = moveEvent.clientY - startY;
    if (!moved && Math.abs(dx) + Math.abs(dy) < 3) return;
    moved = true;
    view.pan_x = originPanX + dx;
    view.pan_y = originPanY + dy;
    applyCanvasTransform();
  };
  const up = () => {
    el.canvasViewport.removeEventListener('pointermove', move);
    el.canvasViewport.removeEventListener('pointerup', up);
    if (moved) saveCanvasViewSoon();
    else clearCanvasSelection();
  };
  el.canvasViewport.addEventListener('pointermove', move);
  el.canvasViewport.addEventListener('pointerup', up, { once: true });
}

function bindCanvasEvents() {
  if (!el.canvasPage) return;
  el.canvasVideoDialog.addEventListener('close', settleCanvasVideo);
  el.canvasVideoDialog.addEventListener('click', (event) => {
    if (event.target !== el.canvasVideoDialog) return;
    const rect = el.canvasVideoDialog.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right
      || event.clientY < rect.top || event.clientY > rect.bottom) {
      closeDialog(el.canvasVideoDialog);
    }
  });
  el.canvasVideoPlayer.addEventListener('error', () => {
    if (el.canvasVideoDialog.open && el.canvasVideoPlayer.getAttribute('src')) {
      toast('这个视频格式或编码当前无法播放');
    }
  });
  el.canvasDelete.addEventListener('click', () => deleteCurrentCanvas());
  el.canvasAddElement.addEventListener('click', () => openCanvasPicker());
  el.canvasAddSticky.addEventListener('click', () => addCanvasSticky());
  el.canvasAutodraw.addEventListener('click', () => autodrawCanvas());
  el.canvasViewport.addEventListener('contextmenu', (event) => {
    if (!canvasReady()) return;
    event.preventDefault();
    const nodeDiv = event.target.closest ? event.target.closest('.canvas-node') : null;
    if (nodeDiv) {
      const node = (state.canvas.doc.nodes || []).find((entry) => entry.id === nodeDiv.dataset.nodeId);
      if (node) openCanvasMenu(event.clientX, event.clientY, canvasNodeMenuItems(node));
      return;
    }
    const edgeHit = event.target.closest
      ? event.target.closest('.canvas-edge-hit, .canvas-edge-label') : null;
    if (edgeHit) {
      const edge = (state.canvas.doc.edges || []).find((entry) => entry.id === edgeHit.dataset.edgeId);
      if (edge) openCanvasMenu(event.clientX, event.clientY, canvasEdgeMenuItems(edge));
      return;
    }
    openCanvasMenu(event.clientX, event.clientY, canvasBlankMenuItems(event));
  });
  document.addEventListener('pointerdown', (event) => {
    if (!el.canvasMenu.hidden && !el.canvasMenu.contains(event.target)) closeCanvasMenu();
  }, true);

  el.canvasDeleteNode.addEventListener('click', () => removeCanvasSelection());
  el.canvasZoomIn.addEventListener('click', () => {
    const rect = el.canvasViewport.getBoundingClientRect();
    zoomCanvasAt(1.2, rect.left + rect.width / 2, rect.top + rect.height / 2);
  });
  el.canvasZoomOut.addEventListener('click', () => {
    const rect = el.canvasViewport.getBoundingClientRect();
    zoomCanvasAt(0.8, rect.left + rect.width / 2, rect.top + rect.height / 2);
  });
  el.canvasFit.addEventListener('click', () => fitCanvas());
  el.canvasExport.addEventListener('click', () => openRootDialog());
  el.canvasFolderConfirm.addEventListener('click', () => confirmCanvasFolderPick());
  el.canvasRetry.addEventListener('click', () => openCanvas(state.canvas.id));
  el.canvasRelocate.addEventListener('click', () => relocateCurrentCanvas());
  el.canvasRemove.addEventListener('click', () => deleteCurrentCanvas());
  el.canvasRootExport.addEventListener('click', () => runCanvasExport());
  el.canvasRootSearch.addEventListener('input', () => renderRootList(el.canvasRootSearch.value));
  el.canvasPickerTabs.addEventListener('click', async (event) => {
    const button = event.target.closest('[data-picker-kind]');
    if (!button) return;
    state.canvas.picker.kind = button.dataset.pickerKind;
    el.canvasPickerTabs.querySelectorAll('[data-picker-kind]').forEach((tab) => {
      tab.setAttribute('aria-selected', String(tab.dataset.pickerKind === state.canvas.picker.kind));
    });
    await loadPickerList(state.canvas.picker.kind);
  });
  el.canvasPickerSearch.addEventListener('input', () => {
    state.canvas.picker.keyword = el.canvasPickerSearch.value;
    if (state.canvas.picker.timer) clearTimeout(state.canvas.picker.timer);
    state.canvas.picker.timer = setTimeout(renderPickerList, 150);
  });
  el.canvasPickerAdd.addEventListener('click', () => addPickedEntries());

  el.canvasNodes.addEventListener('pointerdown', (event) => {
    const handle = event.target.closest ? event.target.closest('.canvas-handle') : null;
    if (handle) {
      beginCanvasConnect(event, handle);
      return;
    }
    beginCanvasDrag(event);
  });
  el.canvasNodes.addEventListener('click', (event) => {
    const dot = event.target.closest ? event.target.closest('.canvas-palette__dot') : null;
    if (dot && state.canvas.selectedId) {
      updateStickyColor(state.canvas.selectedId, dot.dataset.color);
    }
  });
  el.canvasNodes.addEventListener('dblclick', (event) => {
    const div = event.target.closest ? event.target.closest('.canvas-node') : null;
    if (!div) return;
    const node = (state.canvas.doc.nodes || []).find((entry) => entry.id === div.dataset.nodeId);
    if (!node) return;
    if (node.kind === 'sticky') beginStickyEdit(node.id);
    else openCanvasReference(node);
  });
  el.canvasEdges.addEventListener('click', (event) => {
    const hit = event.target.closest
      ? event.target.closest('.canvas-edge-hit, .canvas-edge-label') : null;
    if (!hit) return;
    selectCanvasEdge(hit.dataset.edgeId);
  });
  el.canvasEdges.addEventListener('dblclick', (event) => {
    const hit = event.target.closest
      ? event.target.closest('.canvas-edge-hit, .canvas-edge-label') : null;
    if (!hit) return;
    const edge = (state.canvas.doc.edges || []).find((entry) => entry.id === hit.dataset.edgeId);
    if (!edge) return;
    event.preventDefault();
    startEdgeLabelEdit(edge);
  });
  el.canvasViewport.addEventListener('pointerdown', beginCanvasPan);
  el.canvasViewport.addEventListener('wheel', (event) => {
    if (!canvasReady()) return;
    event.preventDefault();
    zoomCanvasAt(event.deltaY < 0 ? 1.1 : 0.9, event.clientX, event.clientY);
  }, { passive: false });
  window.addEventListener('keydown', (event) => {
    if (state.section !== 'canvas' || state.page !== 'items' || state.view !== 'project') return;
    if (isTypingTarget(event.target) || anyDialogOpen()) return;
    if (event.key === 'n' || event.key === 'N') {
      event.preventDefault();
      createCanvasQuick();
      return;
    }
    if (event.key === 'Delete' || event.key === 'Backspace') {
      event.preventDefault();
      removeCanvasSelection();
      return;
    }
    if (event.key === 'Escape') {
      state.canvas.connect = null;
      closeCanvasMenu();
      clearCanvasSelection();
    }
  });
}

// ── 启动 ──────────────────────────────────────────────────

async function bootstrap() {
  await loadProjects();
  resetIterationState();
  if (!state.projects.length) {
    state.projectId = null;
    state.project = null;
    state.items = [];
    state.counts = {};
    state.selectedId = null;
    renderAll();
    return;
  }
  const exists = state.projects.some((project) => project.id === state.projectId);
  state.projectId = exists ? state.projectId : state.projects[0].id;
  state.project = state.projects.find((project) => project.id === state.projectId) || null;
  if (!exists) state.selectedId = null;
  await reloadAndRender();
  await refreshIterations().catch(() => {});
  // 首屏就把资料和测试的数量拉回来，三个分区页签的角标一开始就是准的；失败不挡启动
  await refreshFiles().catch(() => {});
  await refreshTests().catch(() => {});
}

let booted = false;

// 端到端测试靠它等首屏渲染完；正常交互不看它
let readyResolve = null;
const ready = new Promise((resolve) => {
  readyResolve = resolve;
});

async function boot() {
  if (booted) return;
  booted = true;
  try {
    const info = await call('app_info');
    if (!info.ok) throw new Error(info.error || '后端没有返回应用信息');
    state.mode = info.mode === 'window' ? 'window' : 'browser';
    state.hasDialogs = Boolean(info.has_dialogs);
    state.settings = info.settings || {};
    applyTypes(info.types);
    state.typeColors = Array.isArray(info.type_colors) && info.type_colors.length
      ? info.type_colors
      : TYPE_PALETTE_FALLBACK.slice();
    applyTheme(state.settings.theme || null);
    applyBranding();
    state.showArchived = state.settings.show_archived === '1';
    el.settingsShowArchived.checked = state.showArchived;
    el.settingsAppName.value = state.settings.app_name || '';
    el.settingsCodingMaxRunning.value = codingMaxRunning();
    applyDensity(state.settings.density);
    state.projectId = state.settings.last_project || null;

    el.loading.hidden = true;
    bind();
    bindCanvasEvents();
    setSettingsTab('general');
    await bootstrap();
    await refreshTodoist();
    await refreshZentao();
    renderAll();
  } catch (error) {
    console.error(error);
    el.loading.hidden = true;
    el.fatal.hidden = false;
    el.fatalText.textContent = `请确认后端已经启动。${error && error.message ? error.message : ''}`;
    el.fatal.focus();
  } finally {
    if (readyResolve) readyResolve();
  }
}

// 给端到端测试和截图脚本用的观察入口；正常的交互逻辑不依赖它
window.harness = {
  ready,
  flushCanvasView: () => flushCanvasView(),
  state: () => ({
    mode: state.mode,
    hasDialogs: state.hasDialogs,
    loading: !el.loading.hidden,
    itemsLoading: state.itemsLoading,

    fatal: !el.fatal.hidden,
    fatalText: el.fatalText.textContent,
    theme: currentTheme(),
    showArchived: state.showArchived,
    page: state.page,
    view: state.view,
    density: state.density,
    detailWidth: state.detailWidth,
    projects: state.projects.map((project) => [project.id, project.name, project.status]),
    projectId: state.projectId,
    project: state.project ? state.project.name : null,
    projectPaths: state.project && state.project.paths ? state.project.paths.slice() : [],
    promptPath: state.project ? (state.project.prompt_path || '') : '',
    codePath: state.codePath,
    type: state.type,
    types: state.types.map((type) => type.name),
    typeKeys: state.types.map((type) => type.key),
    counts: { ...state.counts },
    refs: state.items.map((item) => item.ref),
    items: state.items.map((item) => ({
      ref: item.ref,
      title: item.title,
      type: item.type,
      type_name: item.type_name,
      status: item.status,
      priority: item.priority,
      start_at: item.start_at,
      end_at: item.end_at,
      prompt_template_id: item.prompt_template_id || '',
    })),
    selectedId: state.selectedId,
    selectedRef: currentItem() ? currentItem().ref : null,
    recycleRefs: (state.recycleItems || []).map((item) => item.ref),
    vibeTools: (state.vibeTools || []).map((tool) => [tool.key, tool.installed]),
    todoistHasToken: state.todoist.hasToken,
    todoistLinks: Object.keys(state.todoist.links),
    todoistProjects: state.todoist.projects.map((project) => project.name),
    detailTitle: el.detailBody.hidden ? null : el.detailTitle.textContent,
    status: state.status,
    priority: state.priority,
    keyword: state.keyword,
    stats: { ...state.stats },
    overallStats: { ...state.overallStats },
    settings: { ...state.settings },
    toast: state.lastToast,
    lastToast: state.lastToast,
    blank: el.blankItems.hidden ? null : el.blankTitle.textContent,
    blankAction: hasFilters() ? 'clear-filters' : 'new',
    dialogs: Array.from(document.querySelectorAll('dialog'))
      .filter((dialog) => dialog.open)
      .map((dialog) => dialog.id),
    focus: document.activeElement && document.activeElement.id ? document.activeElement.id : null,
    menuOpen: !el.menu.hidden,
    itemDialog: el.itemDialog.open,
    settingsTab: state.settingsTab,
    section: state.section,
    canvases: state.canvas.canvases.map((entry) => ({
      id: entry.id, name: entry.name, missing: entry.missing, folder_removed: entry.folder_removed,
    })),
    canvasId: state.canvas.id,
    canvasStatus: state.canvas.status,
    canvasNodes: ((state.canvas.doc && state.canvas.doc.nodes) || []).map((node) => ({
      id: node.id, kind: node.kind, ref_id: node.ref_id, text: node.text, color: node.color,
      x: node.x, y: node.y, summary: node.summary || '', broken: Boolean(node.broken),
    })),
    canvasEdges: ((state.canvas.doc && state.canvas.doc.edges) || []).map((edge) => ({
      id: edge.id, from_id: edge.from_id, to_id: edge.to_id, label: edge.label || '',
    })),
    canvasView: state.canvas.doc ? { ...state.canvas.doc.view } : null,
    canvasUnsaved: state.canvas.unsaved,
    canvasMenuOpen: !el.canvasMenu.hidden,
    canvasMenuLabels: el.canvasMenu.hidden
      ? []
      : Array.from(el.canvasMenu.querySelectorAll('[role="menuitem"]'))
        .map((item) => item.textContent.trim()),
    canvasSelection: state.canvas.selectedId || null,
    testView: state.testView,
    automation: {
      tasks: state.automation.tasks.map((task) => ({
        id: task.id,
        name: task.name,
        enabled: task.enabled,
        voice_notify: task.voice_notify,
        schedule: automationScheduleSummary(task),
        next_run_at: task.next_run_at,
      })),
      running: { ...state.automation.running },
      runs: (state.automation.runs || []).map((run) => ({
        id: run.id, status: run.status, created_count: run.created_count,
        updated_count: run.updated_count, duplicate_count: run.duplicate_count,
      })),
      playedRunIds: Array.from(state.automation.playedRunIds),
      knownRunIds: Array.from(state.automation.knownRunIds),
      dialog: el.automationDialog.open,
      runsDialog: el.automationRunsDialog.open,
      blank: !el.automationBlank.hidden,
    },
    caseRefs: state.cases.map((entry) => entry.ref),
    cases: state.cases.map((entry) => ({
      ref: entry.ref,
      title: entry.title,
      status: entry.status,
      priority: entry.priority,
      steps: entry.steps.map((step) => [step.action, step.expected]),
    })),
    caseCounts: { ...state.caseCounts },
    caseDetailRef: el.caseBody.hidden ? null : el.caseRef.textContent,
    caseDialog: el.caseDialog.open,
    planNames: state.plans.map((plan) => plan.name),
    plans: state.plans.map((plan) => ({
      name: plan.name,
      status: plan.status,
      total: plan.total,
      executed: plan.executed,
    })),
    planName: state.plan ? state.plan.name : null,
    planProgress: state.progress ? { ...state.progress } : null,
    runs: state.runs.map((run) => ({
      ref: run.case_ref,
      result: run.result,
      note: run.note,
      bug: run.bug_ref,
    })),
    planDialog: el.planDialog.open,
    stepRows: el.stepEditor.children.length,
    pickedCases: pickedCaseIds(),
    codeFiles: state.codeFiles.map((entry) => ({
      path: entry.path,
      tests: entry.tests.length,
      testFiles: entry.test_files,
    })),
    codeOrphans: state.codeOrphans.map((entry) => entry.path),
    codeUntested: state.codeUntested.slice(0, 50),
    codeTotals: { ...state.codeTotals },
    codeSelected: state.codeSelected,
    codeDetail: el.codeBody.hidden ? null : el.codeTitle.textContent,
    codeTests: el.codeTests.querySelectorAll('li:not(.is-empty)').length,
    codeStatus: el.codeStatus.hidden ? null : el.codeStatus.textContent,
    codeSummary: el.codeResultLine.textContent,
    codeRun: state.codeRunning ? 'running' : 'idle',
    runnerDetect: state.runnerDetect,
    environment: state.environment,
    environmentLoading: state.environmentLoading,
    files: state.files.map((entry) => ({
      id: entry.id,
      path: entry.path,
      vpath: entry.vpath,
      name: entry.name,
      folder: entry.folder,
      note: entry.note,
      size: entry.size,
      kind: entry.kind,
      kindLabel: entry.kind_label,
      missing: entry.missing,
    })),
    folders: state.folders.map((entry) => ({
      id: entry.id,
      path: entry.path,
      name: entry.name,
      folder: entry.folder,
    })),
    folderDialog: el.folderDialog.open,
    fileAddDialog: el.fileAddDialog.open,
    fileDialog: el.fileDialog.open,
    fileKind: state.fileKind,
    fileSelectedId: state.fileSelectedId,
    fileDetail: el.filesDetailBody.hidden
      ? null
      : {
          title: el.fileDetailTitle.textContent,
          path: el.fileDetailPath.textContent,
          note: el.fileDetailNote.value,
          savedNote: (state.files.find((entry) => entry.id === state.fileSelectedId) || {}).note || '',
          saveEnabled: !el.fileDetailSave.disabled,
        },
    itemCases: state.itemCases.map((entry) => entry.ref),
    itemRuns: state.itemRuns.map((run) => ({
      kind: run.kind,
      kindLabel: run.kind_label,
      result: run.result,
      resultLabel: run.result_label,
      elapsedMs: run.elapsed_ms,
    })),
    verification: state.verification
      ? {
          command: state.verification.command,
          lastResult: state.verification.last_result,
          lastResultLabel: state.verification.last_result_label,
        }
      : null,
    caseLinkDialog: el.caseLinkDialog.open,
    verifyStatus: el.verifyStatus.textContent,
    verifyOutput: el.verifyOutput.hidden ? null : el.verifyOutput.textContent,
    itemView: state.itemView,
    iterationFilter: state.iterationFilter,
    iterations: iterationList().map((it) => ({ id: it.id, name: it.name, kind: it.kind, description: it.description })),
    itemLinks: {
      outgoing: state.itemLinks.outgoing.map((link) => link.to_ref),
      incoming: state.itemLinks.incoming.map((link) => link.from_ref),
    },
    itemActivities: state.itemActivities.map((entry) => ({
      field: entry.field,
      before: entry.before,
      after: entry.after,
    })),
    detailPlanning: el.detailPlanning ? el.detailPlanning.textContent : null,
    activityExpanded: state.ui.activityExpanded,
    runsExpanded: state.ui.runsExpanded,
    menuLabels: !el.menu.hidden
      ? Array.from(el.menu.querySelectorAll('[role="menuitem"]')).map((button) => button.textContent.trim())
      : [],
    boardStatuses: state.itemView === 'board'
      ? Array.from(el.itemBoard.querySelectorAll('.board__column')).map((col) => ({
          status: col.dataset.status,
          count: col.querySelectorAll('.board__card').length,
        }))
      : [],
    calendarMonth: state.itemView === 'calendar'
      ? `${state.calendarCursor.y}-${pad2(state.calendarCursor.m)}`
      : '',
    calendarDays: state.itemView === 'calendar'
      ? Array.from(el.calendarGrid.querySelectorAll('.calendar__cell[data-date]'))
          .filter((cell) => cell.querySelector('.calendar__event'))
          .map((cell) => ({
            date: cell.dataset.date,
            refs: Array.from(cell.querySelectorAll('.calendar__event')).map((btn) => btn.dataset.ref),
          }))
      : [],
    calendarUnscheduled: state.itemView === 'calendar'
      ? Array.from(el.calendarUnplanned.querySelectorAll('.calendar__event')).map((btn) => btn.dataset.ref)
      : [],
    calendarUnscheduledTotal: state.itemView === 'calendar' && el.calendarUnplanned.dataset.total
      ? Number(el.calendarUnplanned.dataset.total)
      : 0,
    calendarUnscheduledMore: state.itemView === 'calendar' && el.calendarUnplanned.querySelector('.calendar__more--unplanned')
      ? Number(el.calendarUnplanned.querySelector('.calendar__more--unplanned').dataset.remain)
      : 0,
    planningDialog: el.planningDialog.open,
    linkDialog: el.linkDialog.open,
    iterationDialog: el.iterationDialog.open,
    section: state.section,
    codingSection: {
      filter: state.coding.filter,
      tool: state.coding.tool,
      selectedId: state.coding.selectedId,
      taskIds: state.coding.visibleIds.slice(),
      taskCount: state.coding.tasks.length,
      loadedProjectId: state.coding.loadedProjectId,
      phase: state.coding.progress ? state.coding.progress.phase : '',
      todoTotal: state.coding.progress ? state.coding.progress.todo_total : 0,
      todoDone: state.coding.progress ? state.coding.progress.todo_done : 0,
    },
    statuses: (state.statuses || []).map((entry) => ({
      key: entry.key,
      label: entry.label,
      role: entry.role,
      builtin: entry.builtin,
    })),
    flowNodes: (state.flowNodes || []).map((node) => ({ ...node })),
    configName: el.configName ? el.configName.value : null,
    configStatusLabels: Array.from(el.configStatuses.querySelectorAll('[data-status-label]')).map(
      (input) => input.value,
    ),
    configStatusError: el.configStatusError.hidden ? '' : el.configStatusError.textContent,
    overviewActive: state.overviewActive.map((item) => ({
      ref: item.ref,
      title: item.title,
      project: item.project_name,
      end_at: item.end_at,
    })),
    overviewProjects: state.overviewProjects.map((project) => project.name),
    overviewView: state.overviewView,
    overviewStatus: state.overviewStatus,
    viewTab: state.page === 'settings' ? null : state.view,
  }),
  selectItemByRef(refKey) {
    const item = findItem(refKey);
    if (!item) return false;
    state.selectedId = item.id;
    state.selectedByType[state.type] = item.id;
    renderAll();
    return true;
  },
  openItemDialog: (itemId) => openItemDialog(itemId),
  openProjectDialog: () => openProjectDialog(null),
  openTypesDialog: () => openTypesDialog(),
  askDeleteItem: (itemId) => askDeleteItem(itemId),
  askDeleteProject: () => askDeleteProject(),
  setType: (key) => setType(key),
  setSection: (section) => setSection(section),
  setTestView: (view) => setTestView(view),
  selectTestCase: (caseId) => selectTestCase(caseId),
  selectTestPlan: (planId) => selectTestPlan(planId),
  openCaseDialog: (caseId) => openCaseDialog(caseId),
  openPlanDialog: (planId) => openPlanDialog(planId),
  addStepRow: (action, expected) => addStepRow({ action, expected }),
  readSteps: () => readSteps(),
  setRunResult: (caseId, result) => setRunResult(caseId, result),
  askDeleteCase: (caseId) => askDeleteCase(caseId),
  askDeletePlan: (planId) => askDeletePlan(planId),
  selectCodeFile: (path) => selectCodeFile(path),
  runCode: (target) => runCode(target || ''),
  rescanCode: (force = true) => refreshCodeTests(Boolean(force)),
  setTheme: (theme) => setThemePreference(theme),
  openSettings: () => openSettingsPage(),
  openFileDialog: (fileId) => {
    const file = fileId ? state.files.find((entry) => entry.id === fileId) : null;
    openFileDialog(file || null);
  },
  submitFileAdd: (prefix) => {
    el.fileAddPrefix.value = prefix || '';
    return submitFileAdd(new Event('submit'));
  },
  submitFolderDialog: (path) => {
    el.folderPath.value = path || '';
    return submitFolderForm(new Event('submit'));
  },
  submitFileDialog: (path, vpath, note) => {
    el.filePath.value = path || '';
    el.fileVpath.value = vpath || '';
    el.fileNote.value = note || '';
    return submitFileDialog(new Event('submit'));
  },
  refreshFiles: () => refreshFiles(),
  selectFile: (fileId) => selectFile(fileId),
  saveFileDetailNote: () => saveFileDetailNote(),
  /** 把一个场景留下的现场收拾干净：关菜单、关对话框、清掉筛选。 */
  async resetUi() {
    closeSettingsPage();
    state.page = 'items';
    state.view = 'project';
    setSettingsTab('general');
    closeMenu();
    settleConfirm(false);
    Array.from(document.querySelectorAll('dialog')).forEach((dialog) => closeDialog(dialog));
    state.keyword = '';
    state.status = 'all';
    state.priority = 'all';
    state.testKeyword = '';
    state.files = [];
    state.fileKeyword = '';
    state.fileKind = '';
    state.fileSelectedId = null;
    state.fileDetailNote = '';
    el.filesSearch.value = '';
    el.filesKind.value = '';
    resetCodingSectionState();
    state.section = 'items';
    state.itemView = 'list';
    state.testView = 'cases';
    state.testSelectedId = null;
    state.testSelectedPlanId = null;
    state.codeKeyword = '';
    state.codeSelected = null;
    state.codeShowUntested = false;
    state.codeRuns = {};
    el.search.value = '';
    el.testSearch.value = '';
    await reloadAndRender();
  },
};

if (hasBridge()) {
  boot();
} else {
  document.addEventListener('pywebviewready', boot, { once: true });
  window.setTimeout(boot, 800);
}
