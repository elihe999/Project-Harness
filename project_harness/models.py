#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据模型与枚举常量（工单类型、状态、优先级及其界面文案）。

“需求”和“缺陷”并不是写死的两种东西，而是两种**内置的工单类型**：所有工单共用一张表、
一套字段，类型本身存在数据库里（item_types 表），可以按需增加“技术支持”这类
自定义类型。每个类型自己决定编号前缀与两段正文的标题。

工单状态是**项目级配置**（project_statuses 表）：每个状态有 key、显示名与类别（role），
类别固定为 todo / in_progress / done / cancelled 四种，业务逻辑只看类别，不看具体 key。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

# 项目状态：进行中 / 已暂停 / 已归档
PROJECT_STATUSES = ("active", "paused", "archived")
PROJECT_STATUS_LABELS = {
    "active": "进行中",
    "paused": "已暂停",
    "archived": "已归档",
}

# 工单状态的四种“类别”（role）：业务逻辑只认这四类，具体状态由项目配置
ITEM_STATUS_ROLES = ("todo", "in_progress", "done", "cancelled")
# 兼容旧引用：未配置时默认状态的 key 也正好是这四个
ITEM_STATUSES = ITEM_STATUS_ROLES
DEFAULT_STATUS_LABELS = {
    "todo": "待开始",
    "in_progress": "进行中",
    "done": "已完成",
    "cancelled": "已取消",
}

# ── Spec 分阶段工作流 ──────────────────────────────────────
# 工单可选走四阶段 Spec 闭环：需求澄清 → 设计文档 → 实现计划 → 执行。
# 存量工单 spec_phase 默认 execution（跳过 Spec，直接执行）；新建工单默认 requirements。
# 阶段门禁：design/plan 未批准时不能开始执行。
SPEC_PHASES = ("requirements", "design", "plan", "execution", "done")
SPEC_PHASE_LABELS = {
    "requirements": "需求澄清",
    "design": "设计文档",
    "plan": "实现计划",
    "execution": "执行",
    "done": "已完成",
}
# 阶段顺序：用于进度条与门禁判断（done 是终态，不参与流转）
SPEC_PHASE_ORDER = ("requirements", "design", "plan", "execution")
# 新建工单默认走的阶段
DEFAULT_SPEC_PHASE = "requirements"


@dataclass
class StatusDef:
    """项目级的一个工单状态：key 存库，label 是界面文案，role 是语义类别。

    内置的四个默认状态 builtin=True（可改名，不能删）；自定义状态 builtin=False。
    position 决定看板列与状态菜单里的顺序。
    """
    key: str
    label: str = ""
    role: str = "todo"
    position: int = 0
    builtin: bool = False
    project_id: str = ""

    @property
    def role_label(self) -> str:
        return DEFAULT_STATUS_LABELS.get(self.role, self.role)

# 优先级：高 / 中 / 低
PRIORITIES = ("high", "medium", "low")
PRIORITY_LABELS = {"high": "高", "medium": "中", "low": "低"}

# 资料的“类型”：只按扩展名归类，用来在列表里分出图片 / 视频 / 音频 / 文档；
# 认不出来的（包括没有扩展名的）统一算“文件”。不落库，每次读取时按 path 现算。
FILE_KIND_EXTENSIONS = {
    "image": (
        "png", "jpg", "jpeg", "gif", "bmp", "webp", "svg", "ico", "tif", "tiff", "heic", "avif",
    ),
    "video": (
        "mp4", "mov", "avi", "mkv", "wmv", "flv", "webm", "m4v", "mpg", "mpeg", "ts", "3gp", "rmvb",
    ),
    "audio": (
        "mp3", "wav", "flac", "aac", "ogg", "m4a", "wma", "opus", "aiff", "aif", "amr", "mid", "midi",
    ),
    "document": (
        "pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "md", "markdown", "csv", "tsv",
        "rtf", "odt", "ods", "odp", "htm", "html", "json", "xml", "yaml", "yml", "log", "epub",
    ),
}
# 键的顺序就是界面上「类型」下拉的顺序（文档 / 图片 / 视频 / 音频 / 文件）
FILE_KIND_LABELS = {"document": "文档", "image": "图片", "video": "视频", "audio": "音频", "file": "文件"}


def file_kind(path) -> str:
    """按扩展名判定资料类型；没有扩展名或认不出来时返回 "file"（“文件”）。"""
    name = str(path or "").replace("\\", "/").rsplit("/", 1)[-1]
    ext = name.rsplit(".", 1)[-1].lower() if "." in name.strip(".") else ""
    for kind, suffixes in FILE_KIND_EXTENSIONS.items():
        if ext in suffixes:
            return kind
    return "file"


# 新建工单时没有指定类型就用它
DEFAULT_TYPE_KEY = "requirement"

# ── 测试 ────────────────────────────────────────────────────
# 测试用例是长期资产，被反复执行；工单是一次性任务。所以两者不共用表：
# 用例库（test_cases + test_case_steps）、计划（test_plans）、执行记录（test_runs）。

# 用例编号前缀：按项目自增，显示成 TC-001
TEST_CASE_PREFIX = "TC"

# 用例状态：草稿（还没写完）/ 可执行（能拿去排计划）/ 已废弃（不再执行，但留着看历史）
TEST_CASE_STATUSES = ("draft", "ready", "deprecated")
TEST_CASE_STATUS_LABELS = {"draft": "草稿", "ready": "可执行", "deprecated": "已废弃"}

# 测试计划状态
TEST_PLAN_STATUSES = ("pending", "running", "done")
TEST_PLAN_STATUS_LABELS = {"pending": "未开始", "running": "进行中", "done": "已完成"}

# 一次执行的结果；untested 是加进计划但还没执行的默认值
TEST_RESULTS = ("untested", "passed", "failed", "blocked", "skipped")
TEST_RESULT_LABELS = {
    "untested": "未执行",
    "passed": "通过",
    "failed": "失败",
    "blocked": "阻塞",
    "skipped": "跳过",
}

# 新建用例必须落在某个计划里：项目里没有计划时自动建这个计划，并把新用例挂进去
DEFAULT_TEST_PLAN_NAME = "默认计划"
DEFAULT_TEST_PLAN_DESC = "新建用例自动归入的计划，可以改名，也可以把用例挪到别的计划"


@dataclass
class ItemType:
    """一种工单类型：需求、缺陷，或者用户自己加的“技术支持”。

    key 是存库的稳定标识（内置类型是 requirement / bug，自定义类型创建时自动生成），
    name 是界面上显示的名字。prefix 是编号前缀（REQ-001 / BUG-001 / SUP-001）。
    detail_title / extra_title 为空时回退到“{name}描述”“{name}结果”。
    """
    key: str
    name: str
    prefix: str
    detail_title: str = ""
    extra_title: str = ""
    color: str = ""
    builtin: bool = False
    position: int = 0

    @property
    def detail(self) -> str:
        """第一段正文的标题：需求描述 / 缺陷描述 / 技术支持描述。"""
        return self.detail_title or f"{self.name}描述"

    @property
    def extra(self) -> str:
        """第二段正文的标题：验收标准 / 期望结果 / 处理结果。"""
        return self.extra_title or f"{self.name}结果"


# 工单类型的预设调色板：一组经过对比度校验的协调色，作为类型在界面上的颜色标识。
# 新建类型时默认从“还没被别的类型用过”的颜色里挑一个；内置需求 / 缺陷分别用蓝、红。
# 每个颜色的亮度都刻意落在中等区间，保证在浅色（#fff / #f7f8f8）与深色（#0f1011 / #161719）
# 背景上都 ≥ 3:1（图形对比度），tests/test_design_tokens.py 会强制校验。
TYPE_COLORS = (
    "#2563eb",  # 蓝（需求默认）
    "#dc2626",  # 红（缺陷默认）
    "#8b5cf6",  # 紫
    "#db2777",  # 品红
    "#c2410c",  # 橙
    "#b45309",  # 琥珀
    "#2f9e62",  # 绿
    "#0e7490",  # 青
    "#0f766e",  # 蓝绿
    "#9a6b4f",  # 棕
)

# 内置的两种类型：新建数据库时写进 item_types 表，之后的修改（改名、改前缀、改文案）
# 都按普通类型处理，只是不允许删除
BUILTIN_TYPES = (
    ItemType(
        key="requirement", name="需求", prefix="REQ",
        detail_title="需求描述", extra_title="验收标准",
        color=TYPE_COLORS[0], builtin=True, position=0,
    ),
    ItemType(
        key="bug", name="缺陷", prefix="BUG",
        detail_title="缺陷描述", extra_title="期望结果",
        color=TYPE_COLORS[1], builtin=True, position=1,
    ),
)


@dataclass
class Project:
    """一个 vibecoding 项目。

    total / done / cancelled 是列表查询时附带的工单统计（所有类型合计的总数 / 已完成数 /
    已取消数），不落库；未完成数 = total - done - cancelled。
    """
    id: str
    name: str
    description: str = ""
    status: str = "active"
    path: str = ""
    prompt_path: str = ""
    created_at: str = ""
    updated_at: str = ""
    archived_at: str = ""
    total: int = 0
    done: int = 0
    cancelled: int = 0
    # 项目配置的多个文件夹路径（有序，第一个为默认路径）。非数据库列，由存储层读取时填充。
    paths: List[str] = field(default_factory=list)

    @property
    def status_label(self) -> str:
        return PROJECT_STATUS_LABELS.get(self.status, self.status)


@dataclass
class WorkItem:
    """项目下的一条工单：需求、缺陷或自定义类型，用 type 区分。

    number 是项目内、同一个类型里的自增编号，配合类型的前缀展示与引用（REQ-001 / SUP-003）。
    outcome 是第二段正文，标题由类型决定（验收标准 / 期望结果 / 处理结果）。
    start_at / end_at 是用户填写的起止日期（YYYY-MM-DD），空串表示没填。
    item_type 是读取时一并带出来的类型定义（work_items 表的列之外），用于算编号前缀等；
    status_label / status_role 来自项目状态配置，由存储层联表带出。
    """
    id: str
    project_id: str
    number: int
    title: str
    description: str = ""
    outcome: str = ""
    status: str = "todo"
    priority: str = "medium"
    created_at: str = ""
    updated_at: str = ""
    type: str = DEFAULT_TYPE_KEY
    start_at: str = ""
    end_at: str = ""
    iteration_id: str = ""
    parent_id: str = ""
    prompt_template_id: str = ""
    spec_phase: str = DEFAULT_SPEC_PHASE
    deleted_at: str = ""
    status_label: str = ""
    status_role: str = ""
    item_type: Optional[ItemType] = None

    def __post_init__(self) -> None:
        # 单测或导出层手工构造 WorkItem 时可能没带状态定义，回退到默认文案与同名类别
        if not self.status_label:
            self.status_label = DEFAULT_STATUS_LABELS.get(self.status, self.status)
        if not self.status_role:
            self.status_role = self.status if self.status in ITEM_STATUS_ROLES else ""

    @property
    def ref(self) -> str:
        prefix = self.item_type.prefix if self.item_type else self.type.upper()
        return f"{prefix}-{self.number:03d}"

    @property
    def type_name(self) -> str:
        return self.item_type.name if self.item_type else self.type

    @property
    def priority_label(self) -> str:
        return PRIORITY_LABELS.get(self.priority, self.priority)

    @property
    def spec_phase_label(self) -> str:
        return SPEC_PHASE_LABELS.get(self.spec_phase, self.spec_phase)

    @property
    def spec_phase_index(self) -> int:
        """当前阶段在 SPEC_PHASE_ORDER 里的序号（0-3）；done 返回 4。"""
        if self.spec_phase == "done":
            return 4
        return SPEC_PHASE_ORDER.index(self.spec_phase) if self.spec_phase in SPEC_PHASE_ORDER else 3

    @property
    def detail_titles(self) -> Tuple[str, str]:
        """(第一段的标题, 第二段的标题)，随工单类型变化。"""
        if self.item_type is None:
            return ("描述", "结果")
        return (self.item_type.detail, self.item_type.extra)


@dataclass
class TestStep:
    """用例里的一步：做什么（action），应该看到什么（expected）。position 从 1 开始。"""
    position: int
    action: str = ""
    expected: str = ""


@dataclass
class TestCase:
    """一条测试用例：前置条件 + 若干结构化的步骤。

    number 是项目内的自增编号，显示成 TC-001。steps 只在读取时带出来，写入时整组替换。
    """
    id: str
    project_id: str
    number: int
    title: str
    precondition: str = ""
    priority: str = "medium"
    status: str = "ready"
    created_at: str = ""
    updated_at: str = ""
    steps: List[TestStep] = field(default_factory=list)

    @property
    def ref(self) -> str:
        return f"{TEST_CASE_PREFIX}-{self.number:03d}"

    @property
    def status_label(self) -> str:
        return TEST_CASE_STATUS_LABELS.get(self.status, self.status)

    @property
    def priority_label(self) -> str:
        return PRIORITY_LABELS.get(self.priority, self.priority)


@dataclass
class TestPlan:
    """一次测试计划：挑一批用例来执行。

    total / passed / failed / blocked / skipped / untested 是列表查询时附带的执行统计，
    不落库。
    """
    id: str
    project_id: str
    name: str
    description: str = ""
    status: str = "pending"
    start_at: str = ""
    end_at: str = ""
    created_at: str = ""
    updated_at: str = ""
    total: int = 0
    passed: int = 0
    failed: int = 0
    blocked: int = 0
    skipped: int = 0
    untested: int = 0

    @property
    def status_label(self) -> str:
        return TEST_PLAN_STATUS_LABELS.get(self.status, self.status)

    @property
    def executed(self) -> int:
        """已经给过结果的数量：通过 + 失败 + 阻塞 + 跳过。"""
        return self.passed + self.failed + self.blocked + self.skipped


@dataclass
class TestRun:
    """计划里的一条执行记录：某个用例在这次计划里的结果。

    case_ref / case_title / case_priority / case_status 与 bug_ref 都是读取时带出来的
    （不是 test_runs 表的列），省得界面层再查一次；bug_item_id 指向执行失败时提的缺陷。
    """
    id: str
    plan_id: str
    case_id: str
    result: str = "untested"
    note: str = ""
    bug_item_id: str = ""
    executed_at: str = ""
    case_ref: str = ""
    case_title: str = ""
    case_priority: str = "medium"
    case_status: str = "ready"
    bug_ref: str = ""

    @property
    def result_label(self) -> str:
        return TEST_RESULT_LABELS.get(self.result, self.result)

    @property
    def case_priority_label(self) -> str:
        return PRIORITY_LABELS.get(self.case_priority, self.case_priority)


@dataclass
class ProjectFile:
    """项目关联的一份本机资料（一次性快照，只存路径引用，不复制文件内容）。

    path 是本机绝对路径，用于打开与存在性检测；vpath 是软件内的虚拟相对路径，
    形如「设计稿/v1/Logo.png」，父目录段即虚拟文件夹（不单独落库），最后一段即显示名。
    资料只挂在项目下，不关联单条工单；size 是添加时的字节快照，
    missing 等实时状态由桥接层计算，不落库。
    """
    id: str
    project_id: str
    path: str
    vpath: str
    note: str = ""
    size: int = 0
    created_at: str = ""
    updated_at: str = ""


@dataclass
class ProjectFolder:
    """项目内的虚拟文件夹：可以空着单独存在（落库），path 形如「设计稿/v1」。

    与 ProjectFile.vpath 的父目录段同源：登记资料时会自动补齐祖先文件夹行；
    删除文件夹会连同其下所有子文件夹与资料登记记录一起移除（不碰本机原文件）。
    """
    id: str
    project_id: str
    path: str
    created_at: str = ""
    updated_at: str = ""


# ── 闭环：验收与交接 ────────────────────────────────────────

# 运行记录的两种类型：交接包导出 / 验收命令执行；只追加、不修改
ITEM_RUN_KINDS = ("handoff", "verify")
ITEM_RUN_KIND_LABELS = {"handoff": "交接包导出", "verify": "验收执行"}
ITEM_RUN_TRIGGERS = ("manual", "auto")

# 验收命令最近一次结果；空串表示还没跑过
VERIFICATION_RESULTS = ("", "passed", "failed", "timeout")
VERIFICATION_RESULT_LABELS = {
    "": "未执行",
    "passed": "通过",
    "failed": "失败",
    "timeout": "超时",
}


@dataclass
class ItemVerification:
    """工单上配置的一条验收命令及其最近一次执行结果。

    command 为空表示未配置；runner 是运行器来源说明（如 .venv、PATH），由执行层探测后回填。
    last_result 取 VERIFICATION_RESULTS，last_run_at 为最近一次执行时间。
    """
    item_id: str
    command: str = ""
    runner: str = ""
    last_result: str = ""
    last_run_at: str = ""
    auto_run: bool = False

    @property
    def last_result_label(self) -> str:
        return VERIFICATION_RESULT_LABELS.get(self.last_result, self.last_result)


@dataclass
class ItemRun:
    """工单的一条只读运行记录：交接包导出或验收执行，append-only。

    snapshot 是交接包摘要或命令输出摘要（已截断），result 对 verify 是
    passed/failed/timeout，对 handoff 固定为空串。
    """
    id: str
    item_id: str
    kind: str
    snapshot: str = ""
    result: str = ""
    elapsed_ms: int = 0
    created_at: str = ""
    trigger: str = "manual"

    @property
    def kind_label(self) -> str:
        return ITEM_RUN_KIND_LABELS.get(self.kind, self.kind)

    @property
    def result_label(self) -> str:
        return VERIFICATION_RESULT_LABELS.get(self.result, self.result)


@dataclass
class WorkItemCase:
    """工单与测试用例的关联摘要：只带展示用字段，不复制用例内容。"""
    item_id: str
    case_id: str
    case_ref: str = ""
    case_title: str = ""
    case_status: str = "ready"
    case_priority: str = "medium"
    created_at: str = ""

    @property
    def case_status_label(self) -> str:
        return TEST_CASE_STATUS_LABELS.get(self.case_status, self.case_status)

    @property
    def case_priority_label(self) -> str:
        return PRIORITY_LABELS.get(self.case_priority, self.case_priority)



# ── P1：迭代 / 依赖 / 活动流 ─────────────────────────────────

# 时间盒类型：迭代（固定节奏）/ 里程碑（达成节点）
ITERATION_KINDS = ("iteration", "milestone")
ITERATION_KIND_LABELS = {"iteration": "迭代", "milestone": "里程碑"}

# 工单关系：A 阻塞 B 表示 B 要等 A；关联 / 重复是弱关系
LINK_RELATIONS = ("blocks", "relates", "duplicates")
LINK_RELATION_LABELS = {"blocks": "阻塞", "relates": "关联", "duplicates": "重复"}

# 活动流跟踪的字段（状态 / 优先级 / 两段正文）
ACTIVITY_FIELDS = ("status", "priority", "description", "outcome")
ACTIVITY_FIELD_LABELS = {
    "status": "状态",
    "priority": "优先级",
    "description": "描述",
    "outcome": "结果",
}


@dataclass
class Iteration:
    """项目下的时间盒：迭代或里程碑。删除时工单保留、归属清空。"""
    id: str
    project_id: str
    name: str
    kind: str = "iteration"
    start_at: str = ""
    end_at: str = ""
    description: str = ""
    created_at: str = ""
    updated_at: str = ""

    @property
    def kind_label(self) -> str:
        return ITERATION_KIND_LABELS.get(self.kind, self.kind)


@dataclass
class ItemLink:
    """工单间关系摘要；from/to 侧的 ref 与 title 是联表带出的展示字段。"""
    id: str
    project_id: str
    from_item_id: str
    to_item_id: str
    relation: str = "blocks"
    created_at: str = ""
    from_ref: str = ""
    from_title: str = ""
    to_ref: str = ""
    to_title: str = ""

    @property
    def relation_label(self) -> str:
        return LINK_RELATION_LABELS.get(self.relation, self.relation)


@dataclass
class ZentaoLink:
    """一条本地工单的禅道来源（同步创建时才有这一行）。

    item_id 是本地工单 id，也是本表主键；一条工单最多一条来源，随工单级联删除。
    object_type 取 story / test；zt_project_* 与 object_* 记录来源禅道项目与对象，用于追溯。
    """
    item_id: str
    project_id: str
    zt_project_id: str = ""
    zt_project_name: str = ""
    object_type: str = ""
    object_id: str = ""
    object_title: str = ""
    created_at: str = ""


# ── 自动化 ──────────────────────────────────────────────────
# 自动化任务归属单个项目，调度与执行历史见 automation.py；
# 枚举只存英文值，中文文案只在对照表里

# 任务类型：目前只有禅道工单自动同步；前端按 zentao_status 决定它是否可选
AUTOMATION_TASK_TYPES = ("zentao_sync",)
AUTOMATION_TASK_TYPE_LABELS = {"zentao_sync": "禅道工单自动同步"}

# 触发方式：定时调度 / 手动「立即运行」
AUTOMATION_TRIGGER_KINDS = ("schedule", "manual")
AUTOMATION_TRIGGER_KIND_LABELS = {"schedule": "定时", "manual": "手动"}

# 一次执行的状态：running 是进行中，其余为终态（skipped 是撞车跳过，不产生 running）
AUTOMATION_RUN_STATUSES = ("running", "success", "partial", "failed", "stopped", "skipped")
AUTOMATION_RUN_STATUS_LABELS = {
    "running": "运行中",
    "success": "成功",
    "partial": "部分失败",
    "failed": "失败",
    "stopped": "已停止",
    "skipped": "已跳过",
}

# 定时配置的两种形式：每天固定时间 / 每隔 N 小时
AUTOMATION_SCHEDULE_KINDS = ("daily", "interval")
AUTOMATION_SCHEDULE_KIND_LABELS = {"daily": "每天", "interval": "每隔"}

# 动态日程窗口按哪个日期字段算：开始时间 / 截止时间
AUTOMATION_WINDOW_DATE_FIELDS = ("est_started", "deadline")
AUTOMATION_WINDOW_DATE_FIELD_LABELS = {"est_started": "开始时间", "deadline": "截止时间"}


@dataclass
class AutomationTask:
    """一条自动化任务定义：归属单个项目，名称项目内唯一。

    定时与筛选以扁平列存储：schedule_kind 为 daily 时用 schedule_time（HH:MM），
    为 interval 时用 interval_hours（1-23）；window_date_field / window_days 是
    动态日程窗口（每次执行以当日为基准算未来 N 天），两者同时给或同时空。
    voice_notify 是语音播报提示开关（0/1）：开启后每次执行成功同步到工单播一次提示音。
    """
    id: str
    project_id: str
    name: str
    type: str = "zentao_sync"
    enabled: int = 1
    schedule_kind: str = "daily"
    schedule_time: str = ""
    interval_hours: int = 0
    target_type: str = ""
    voice_notify: int = 0
    filter_zt_project: str = ""
    filter_zt_project_name: str = ""
    filter_kind: str = ""
    filter_priority: str = ""
    filter_assignee: str = ""
    filter_status: str = ""
    filter_module: str = ""
    window_date_field: str = ""
    window_days: int = 0
    next_run_at: str = ""
    last_run_at: str = ""
    created_at: str = ""
    updated_at: str = ""

    @property
    def type_label(self) -> str:
        return AUTOMATION_TASK_TYPE_LABELS.get(self.type, self.type)


@dataclass
class AutomationRun:
    """一次自动化执行的历史记录：开始时插入 running，结束时回写终态与统计。

    task_id 是弱引用（无外键），task_name 是快照——任务删除后历史仍可读。
    duplicate_count 是「已存在于其他项目而跳过」的计数（跨项目去重兜底）；
    detail 是逐条明细 JSON（重复跳过 / 失败原因，单次执行最多 200 条）。
    """
    id: str
    task_id: str
    project_id: str
    task_name: str = ""
    trigger_kind: str = "schedule"
    status: str = "running"
    created_count: int = 0
    updated_count: int = 0
    failed_count: int = 0
    skipped_count: int = 0
    duplicate_count: int = 0
    message: str = ""
    detail: str = ""
    started_at: str = ""
    finished_at: str = ""
    created_at: str = ""

    @property
    def status_label(self) -> str:
        return AUTOMATION_RUN_STATUS_LABELS.get(self.status, self.status)

    @property
    def trigger_kind_label(self) -> str:
        return AUTOMATION_TRIGGER_KIND_LABELS.get(self.trigger_kind, self.trigger_kind)


@dataclass
class Activity:
    """工单变更记录：只追加，不提供编辑或删除。"""
    id: str
    item_id: str
    field: str
    before: str = ""
    after: str = ""
    created_at: str = ""

    @property
    def field_label(self) -> str:
        return ACTIVITY_FIELD_LABELS.get(self.field, self.field)


# ── 自动 vibe coding 的执行任务 ────────────────────────────
# 一条 coding_tasks 行是「把某条工单交给编码 Agent 跑一次」的记录：工单是需求本身，
# 任务是这一次执行，所以一个工单可以有多条历史任务，但同时最多只有一条活跃任务。

# 执行态：两个活跃态 + 五种终态。lost 是应用退出时的中断态（启动恢复时回填）。
CODING_TASK_STATUSES = (
    "queued", "running", "succeeded", "failed", "cancelled", "timeout", "lost",
)
CODING_TASK_STATUS_LABELS = {
    "queued": "排队中",
    "running": "执行中",
    "succeeded": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
    "timeout": "已超时",
    "lost": "已中断",
}
CODING_TASK_ACTIVE_STATUSES = ("queued", "running")
CODING_TASK_TERMINAL_STATUSES = tuple(
    status for status in CODING_TASK_STATUSES if status not in CODING_TASK_ACTIVE_STATUSES
)

# 展示态与执行态正交：最小化只是换一种展示方式，任务仍在 running。
# 列名用 view_mode，避开 SQLite 的 VIEW 关键字。
CODING_TASK_VIEW_MODES = ("embedded", "window", "minimized")
CODING_TASK_VIEW_LABELS = {
    "embedded": "内嵌面板",
    "window": "独立弹窗",
    "minimized": "后台列表",
}


@dataclass
class CodingTask:
    """一次 vibe coding 执行任务，挂在单条工单下。

    item_id / project_id 都带外键级联；norm_path 是启动目录规范化后的绝对路径，
    用来保证「同一个工作区文件夹不允许同时执行」。session_id 指向内存里的 PTY
    会话，log_path 是输出日志文件的路径（库里不存日志正文，只存路径与摘要）。
    agent_session_id 是 AtomCode 原生的会话 UUID（仅 tool_key=atomcode 且由本应用启动时回填），
    用来只读关联它落盘的 .events / .todos 进度。
    exit_code 为 None 表示进程还没结束。
    """
    id: str
    item_id: str
    project_id: str
    tool_key: str
    prompt: str = ""
    norm_path: str = ""
    status: str = "queued"
    view_mode: str = "embedded"
    session_id: str = ""
    agent_session_id: str = ""
    pid: int = 0
    attempt: int = 1
    exit_code: Optional[int] = None
    log_path: str = ""
    log_size: int = 0
    log_dropped: int = 0
    error: str = ""
    started_at: str = ""
    finished_at: str = ""
    created_at: str = ""
    updated_at: str = ""

    @property
    def status_label(self) -> str:
        return CODING_TASK_STATUS_LABELS.get(self.status, self.status)

    @property
    def view_mode_label(self) -> str:
        return CODING_TASK_VIEW_LABELS.get(self.view_mode, self.view_mode)

    @property
    def active(self) -> bool:
        return self.status in CODING_TASK_ACTIVE_STATUSES
