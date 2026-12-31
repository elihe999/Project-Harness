#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""导出：把项目 / 工单渲染为 Markdown 文档，或可直接交给编码 Agent 的提示词。

工单按类型分组渲染：每一个有工单的类型各占一份清单和一段详情，标题、编号前缀、状态文案
都取自类型定义，所以以后加一个“技术支持”类型不用改这里。

本模块只负责生成文本，不接触界面与文件系统，便于单独测试。
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Tuple

from .models import (
    DEFAULT_STATUS_LABELS,
    ITEM_STATUSES,
    TEST_CASE_STATUSES,
    TEST_CASE_STATUS_LABELS,
    ItemType,
    Project,
    StatusDef,
    TestCase,
    TestPlan,
    TestRun,
    WorkItem,
)

_EMPTY = "（暂无）"

# 一份文档里的一组：类型定义、它下面的工单、这些工单的状态统计
Section = Tuple[ItemType, List[WorkItem], Dict[str, int]]


def _one_line(text: str) -> str:
    """压成单行并转义竖线，用作 Markdown 表格单元格。"""
    return " ".join(text.split()).replace("|", "\\|")


def _schedule(item: WorkItem) -> str:
    """起止日期那一行；两个日期都没填时返回空串（文档里不出现这一行）。"""
    if not item.start_at and not item.end_at:
        return ""
    return f"开始：{item.start_at or _EMPTY}　|　结束：{item.end_at or _EMPTY}"


def _default_statuses() -> List[StatusDef]:
    return [StatusDef(key=status, label=DEFAULT_STATUS_LABELS[status], role=status) for status in ITEM_STATUSES]


def _summary(statuses: List[StatusDef], stats: Dict[str, int]) -> str:
    return "　|　".join(f"{status.label} {stats.get(status.key, 0)}" for status in statuses)


def _list_table(items: List[WorkItem], heading: str, column: str) -> List[str]:
    """清单表格：heading 是小节标题，column 是第二列的名称（需求 / 缺陷 / 技术支持）。"""
    lines = [f"## {heading}", "", f"| 编号 | {column} | 状态 | 优先级 |", "| --- | --- | --- | --- |"]
    for item in items:
        lines.append(
            f"| {item.ref} | {_one_line(item.title)} | {item.status_label} | {item.priority_label} |"
        )
    return lines


def _detail_block(item: WorkItem) -> List[str]:
    """项目文档里一条工单的详情。"""
    detail_title, extra_title = item.detail_titles
    lines = [f"### {item.ref} {item.title}", ""]
    schedule = _schedule(item)
    if schedule:
        lines += [schedule, ""]
    lines += [
        f"**{detail_title}**",
        "",
        item.description or _EMPTY,
        "",
        f"**{extra_title}**",
        "",
        item.outcome or _EMPTY,
        "",
    ]
    return lines


def item_markdown(project: Project, item: WorkItem) -> str:
    """单条工单的 Markdown 文档。"""
    detail_title, extra_title = item.detail_titles
    lines = [
        f"# {item.ref} {item.title}",
        "",
        f"> 项目：{project.name}　|　类型：{item.type_name}　|　状态：{item.status_label}"
        f"　|　优先级：{item.priority_label}",
        ">",
    ]
    schedule = _schedule(item)
    if schedule:
        lines.append(f"> {schedule}")
    lines += [
        f"> 创建：{item.created_at}　|　更新：{item.updated_at}",
        "",
        f"## {detail_title}",
        "",
        item.description or _EMPTY,
        "",
        f"## {extra_title}",
        "",
        item.outcome or _EMPTY,
        "",
    ]
    return "\n".join(lines)


def project_markdown(
    project: Project,
    sections: Iterable[Section],
    statuses: Optional[Iterable[StatusDef]] = None,
) -> str:
    """整个项目的文档：概览、每种类型的清单表格、逐条详情。

    sections 是按类型分好组的数据；没有工单的类型可以不放进来（只传了类型和空列表时，
    文档里会出现一张空表，用于“这个项目还没有工单”的场景）。
    statuses 是项目级状态配置（决定概览里的状态分布顺序与文案），不传就用默认四态。
    """
    sections = [(item_type, list(items), stats or {}) for item_type, items, stats in sections]
    status_defs = list(statuses) if statuses is not None else _default_statuses()
    lines = [
        f"# {project.name} · 工单文档",
        "",
        f"> 状态：{project.status_label}　|　创建：{project.created_at}　|　更新：{project.updated_at}",
        ">",
    ]
    if sections:
        for item_type, items, stats in sections:
            lines.append(f"> {item_type.name}共 {len(items)} 条　|　{_summary(status_defs, stats)}")
    else:
        lines.append("> 暂无工单")
    lines.append("")
    if project.description:
        lines += [project.description, ""]
    for index, (item_type, items, _stats) in enumerate(sections):
        if index:
            lines.append("")
        lines += _list_table(items, f"{item_type.name}清单", item_type.name)
    for item_type, items, _stats in sections:
        lines += ["", f"## {item_type.name}详情", ""]
        for item in items:
            lines += _detail_block(item)
    return "\n".join(lines)


def item_prompt(project: Project, item: WorkItem) -> str:
    """把单条工单包装成提示词，粘贴给编码 Agent 即可直接开工。"""
    detail_title, extra_title = item.detail_titles
    type_name = item.type_name
    if item.type == "bug":
        lead = f"请修复项目「{project.name}」的以下{type_name}。"
        steps = [
            f"1. 先简要说明你对{type_name}的理解和修复方案，再开始编码。",
            "2. 如果描述有歧义或缺少必要信息（复现步骤、环境等），先列出需要我确认的问题。",
            "3. 完成后说明问题的原因，并说明怎样验证已经修复。",
        ]
    elif item.type == "requirement":
        lead = f"请为项目「{project.name}」实现以下需求。"
        steps = [
            "1. 先简要说明你对需求的理解和实现方案，再开始编码。",
            "2. 如果需求有歧义或缺少必要信息，先列出需要我确认的问题。",
            f"3. 完成后逐条核对{extra_title}，说明每一条是如何满足的。",
        ]
    else:
        # 自定义类型（比如技术支持）没有专门的措辞，用一套通用的说法
        lead = f"请处理项目「{project.name}」的以下{type_name}。"
        steps = [
            f"1. 先简要说明你对这条{type_name}的理解和处理方案，再开始动手。",
            "2. 如果描述有歧义或缺少必要信息，先列出需要我确认的问题。",
            f"3. 完成后逐条对照{extra_title}，说明每一条是怎样满足的。",
        ]
    return "\n".join([
        lead,
        "",
        f"## {item.ref}：{item.title}",
        "",
        f"优先级：{item.priority_label}",
        "",
        f"### {detail_title}",
        "",
        item.description or _EMPTY,
        "",
        f"### {extra_title}",
        "",
        item.outcome or _EMPTY,
        "",
        "### 工作方式",
        "",
        *steps,
        "",
    ])


# ── 项目级提示词模板：{{变量}} 渲染 ─────────────────────────

# 默认模板：项目没自定义时用它。用 {{变量}} 占位，渲染时按工单字段替换。
# 两段正文的标题走 {{detail_title}} / {{extra_title}}，所以换工单类型也不用改模板。
# 自动生成的默认提示词不含「优先级」「状态」——它们对编码 Agent 没指导意义；
# {{priority}} / {{status}} 变量仍在，供自定义模板按需使用。
DEFAULT_PROMPT_TEMPLATE = """请为项目「{{project}}」处理以下{{type}}。

## {{ref}}：{{title}}

### {{detail_title}}

{{description}}

### {{extra_title}}

{{outcome}}

### 工作方式

1. 先阅读项目结构和相关代码，理解现有实现后再动手，不要凭空假设。
2. 先简要说明你对这条{{type}}的理解和处理方案，再开始动手。
3. 如果描述有歧义或缺少必要信息，先列出需要我确认的问题。
4. 只修改与本{{type}}直接相关的代码，不做无关重构或额外"顺手改"。
5. 完成后逐条对照{{extra_title}}，说明每一条是怎样满足的，并列出本次修改的文件清单。
"""

# 内置的两条默认提示词：新建项目时自动灌入提示词池，分别面向「需求」「缺陷」，不可删除。
# 它们和自定义提示词一样用 {{变量}} 占位、渲染时替换；工单没显式选用某条时按类型回退到这里。
DEFAULT_REQUIREMENT_PROMPT = """请为项目「{{project}}」实现以下需求。

## {{ref}}：{{title}}

### {{detail_title}}

{{description}}

### {{extra_title}}

{{outcome}}

### 工作方式

1. 先阅读项目结构和相关代码，理解现有实现后再动手，不要凭空假设。
2. 先简要说明你对需求的理解和实现方案，再开始编码。
3. 如果需求有歧义或缺少必要信息，先列出需要我确认的问题。
4. 只修改与本需求直接相关的代码，不做无关重构或额外"顺手改"。
5. 完成后逐条核对{{extra_title}}，说明每一条是如何满足的，并列出本次修改的文件清单。
"""

DEFAULT_BUG_PROMPT = """请修复项目「{{project}}」的以下缺陷。

## {{ref}}：{{title}}

### {{detail_title}}

{{description}}

### {{extra_title}}

{{outcome}}

### 工作方式

1. 先阅读项目结构和相关代码，定位问题根源后再动手，不要只改表象。
2. 如果描述中缺少复现步骤、期望行为与实际行为的差异、或运行环境信息，先列出需要我确认的问题。
3. 先简要说明你对缺陷的理解和修复方案，再开始编码。
4. 只修改与本缺陷直接相关的代码，不做无关重构或额外"顺手改"。
5. 完成后说明问题的根本原因、修复方式，并列出本次修改的文件清单，以及如何验证已经修复。
"""

# ── Spec 分阶段内置提示词 ────────────────────────────────────
# 四条内置 Spec 提示词，对应需求澄清 / 设计文档 / 实现计划 / 任务执行四个阶段。
# 用户可在「管理 AI 提示词」里编辑内容，但不可删除；新建项目时自动灌入提示词池。

# 阶段一：需求澄清 — 把工单的两段正文整理成 EARS 格式的需求文档
SPEC_REQUIREMENTS_PROMPT = """请为项目「{{project}}」整理以下{{type}}的需求。

## {{ref}}：{{title}}

### {{detail_title}}

{{description}}

### {{extra_title}}

{{outcome}}

### 工作方式

1. 把上面的内容整理成结构化的需求文档，用 EARS 格式（Easy Approach to Requirements Syntax）写出每条需求。
2. 每条需求包含一个用户故事（As a [角色], I want [功能], so that [价值]）和一组可观察的验收标准。
3. 先直接产出初稿，不要逐条追问；初稿完成后列出你认为需要确认的问题。
4. 考虑边界情况、用户体验、技术约束和成功标准。
5. 产出后我会审阅，请根据反馈迭代直到我明确批准，再进入设计阶段。
"""

# 阶段二：设计文档 — 基于已批准的需求，产出技术设计文档
SPEC_DESIGN_PROMPT = """请为项目「{{project}}」的以下{{type}}设计技术方案。

## {{ref}}：{{title}}

### 已批准的需求

{{description}}

{{outcome}}

### 工作方式

1. 基于已批准的需求文档，产出详细的设计文档，必须包含以下章节：
   - Overview（概述）
   - Architecture（架构）
   - Components and Interfaces（组件与接口）
   - Data Models（数据模型）
   - Error Handling（错误处理）
   - Testing Strategy（测试策略）
2. 需要调研的地方直接在对话里调研，不要单独建调研文件，把调研结论融入设计。
3. 适当使用 Mermaid 图表表达架构和流程。
4. 设计决策要说明理由。
5. 产出后我会审阅，请根据反馈迭代直到我明确批准，再进入实现计划阶段。
"""

# 阶段三：实现计划 — 基于已批准的设计，产出编码任务清单
SPEC_PLAN_PROMPT = """请为项目「{{project}}」的以下{{type}}制定实现计划。

## {{ref}}：{{title}}

### 已批准的设计

{{description}}

{{outcome}}

### 工作方式

1. 基于已批准的设计文档，把功能拆成一系列离散的、可管理的编码任务。
2. 任务格式为编号 checkbox 列表，最多两层层级（如 1.1、1.2、2.1）。
3. 每个任务必须包含：清晰的编码目标、补充说明、引用需求文档里的具体需求编号。
4. 只包含编码任务（写代码、改代码、写测试），排除部署、用户测试、文档编写等非编码活动。
5. 优先测试驱动开发（TDD），先验证核心功能再逐步集成。
6. 每个任务要足够具体，编码 Agent 拿到就能执行，不需要额外澄清。
7. 产出后我会审阅，请根据反馈迭代直到我明确批准，再开始执行。
"""

# 阶段四：任务执行 — 一次只做一件事，做完停下
SPEC_EXECUTION_PROMPT = """请为项目「{{project}}」实现以下{{type}}。

## {{ref}}：{{title}}

### {{detail_title}}

{{description}}

### {{extra_title}}

{{outcome}}

### 工作方式

1. 先阅读项目结构和相关代码，理解现有实现后再动手，不要凭空假设。
2. 先简要说明你对这条{{type}}的理解和实现方案，再开始编码。
3. 如果描述有歧义或缺少必要信息，先列出需要我确认的问题。
4. 只修改与本{{type}}直接相关的代码，不做无关重构或额外"顺手改"。
5. 一次只做一个任务，完成后停下等我 review，不要自动继续下一个。
6. 完成后逐条核对{{extra_title}}，说明每一条是如何满足的，并列出本次修改的文件清单。
"""

# 模板里可用的变量：名字 → 说明。界面「提示词配置」里按这个顺序列出，点一下插入。
PROMPT_VARIABLES = (
    ("ref", "工单编号，如 REQ-001"),
    ("title", "工单标题"),
    ("type", "工单类型名，如 需求 / 缺陷 / 技术支持"),
    ("description", "第一段正文（需求描述 / 缺陷描述…）"),
    ("outcome", "第二段正文（验收标准 / 期望结果…）"),
    ("detail_title", "第一段正文的标题（随类型）"),
    ("extra_title", "第二段正文的标题（随类型）"),
    ("priority", "优先级文案，如 高 / 中 / 低"),
    ("status", "当前状态名"),
    ("project", "项目名称"),
    ("path", "项目本地路径"),
    ("number", "工单在项目内的序号（如 1）"),
    ("start_at", "计划开始日期"),
    ("end_at", "计划结束日期"),
    ("created_at", "创建时间"),
    ("updated_at", "更新时间"),
    ("project_description", "项目描述"),
)

_TEMPLATE_VAR_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


def _prompt_values(project: Project, item: WorkItem) -> Dict[str, str]:
    """把一条工单摊成模板可用的变量字典；缺的字段一律给空串。"""
    detail_title, extra_title = item.detail_titles
    return {
        "ref": item.ref or "",
        "title": item.title or "",
        "type": item.type_name or "",
        "description": item.description or "",
        "outcome": item.outcome or "",
        "detail_title": detail_title or "",
        "extra_title": extra_title or "",
        "priority": item.priority_label or "",
        "status": item.status_label or "",
        "project": project.name or "",
        "path": project.path or "",
        "number": str(item.number),
        "start_at": item.start_at or "",
        "end_at": item.end_at or "",
        "created_at": item.created_at or "",
        "updated_at": item.updated_at or "",
        "project_description": project.description or "",
    }


def render_prompt(
    template: str, project: Project, item: WorkItem, extra: Optional[Dict[str, str]] = None
) -> str:
    """用一条工单渲染提示词模板：替换 {{变量}}，未知变量替换成空串。

    extra 是每份模板的自定义变量（名称→值），合并进内置字段变量，可覆盖同名项。
    """
    values = _prompt_values(project, item)
    if extra:
        for name, value in extra.items():
            values[str(name)] = "" if value is None else str(value)
    return _TEMPLATE_VAR_RE.sub(lambda match: values.get(match.group(1), ""), template or "")


# ── 测试 ────────────────────────────────────────────────────



def _case_summary(cases: List[TestCase]) -> str:
    return "　|　".join(
        f"{TEST_CASE_STATUS_LABELS[status]} {sum(1 for case in cases if case.status == status)}"
        for status in TEST_CASE_STATUSES
    )


def _steps_table(case: TestCase) -> List[str]:
    if not case.steps:
        return [_EMPTY, ""]
    lines = ["| # | 操作 | 预期结果 |", "| --- | --- | --- |"]
    for step in case.steps:
        lines.append(
            f"| {step.position} | {_one_line(step.action) or _EMPTY} | {_one_line(step.expected) or _EMPTY} |"
        )
    return lines


def test_case_markdown(project: Project, case: TestCase) -> str:
    """单条用例的 Markdown（也可以直接拿去当手工执行的脚本）。"""
    lines = [
        f"# {case.ref} {case.title}",
        "",
        f"> 项目：{project.name}　|　优先级：{case.priority_label}　|　状态：{case.status_label}",
        f"> 创建：{case.created_at}　|　更新：{case.updated_at}",
        "",
        "## 前置条件",
        "",
        case.precondition or _EMPTY,
        "",
        "## 步骤",
        "",
        *_steps_table(case),
        "",
    ]
    return "\n".join(lines)


def test_cases_markdown(project: Project, cases: List[TestCase]) -> str:
    """整个用例库的文档：概览、清单、逐条的前置条件与步骤。"""
    cases = list(cases)
    lines = [
        f"# {project.name} · 测试用例",
        "",
        f"> 用例共 {len(cases)} 条",
    ]
    if cases:
        lines.append(f"> {_case_summary(cases)}")
    lines.append("")
    if project.description:
        lines += [project.description, ""]
    lines += ["## 用例清单", "", "| 编号 | 用例 | 优先级 | 状态 | 步骤 |", "| --- | --- | --- | --- | --- |"]
    for case in cases:
        lines.append(
            f"| {case.ref} | {_one_line(case.title)} | {case.priority_label} | "
            f"{case.status_label} | {len(case.steps)} |"
        )
    lines += ["", "## 用例详情", ""]
    for case in cases:
        lines += [
            f"### {case.ref} {case.title}",
            "",
            f"> 优先级：{case.priority_label}　|　状态：{case.status_label}",
            "",
            "**前置条件**",
            "",
            case.precondition or _EMPTY,
            "",
            "**步骤**",
            "",
            *_steps_table(case),
            "",
        ]
    return "\n".join(lines)


def test_plan_markdown(project: Project, plan: TestPlan, runs: List[TestRun]) -> str:
    """一次测试计划的执行报告：进度、结果表、失败记录（备注与提的缺陷）。"""
    runs = list(runs)
    lines = [
        f"# {project.name} · 测试计划「{plan.name}」",
        "",
        f"> 状态：{plan.status_label}　|　创建：{plan.created_at}　|　更新：{plan.updated_at}",
    ]
    if plan.start_at or plan.end_at:
        lines.append(f"> 起止：{plan.start_at or _EMPTY} ~ {plan.end_at or _EMPTY}")
    lines += [
        f"> 共 {len(runs)} 条　|　通过 {sum(1 for run in runs if run.result == 'passed')}"
        f"　|　失败 {sum(1 for run in runs if run.result == 'failed')}"
        f"　|　阻塞 {sum(1 for run in runs if run.result == 'blocked')}"
        f"　|　跳过 {sum(1 for run in runs if run.result == 'skipped')}"
        f"　|　未执行 {sum(1 for run in runs if run.result == 'untested')}",
        "",
    ]
    if plan.description:
        lines += [plan.description, ""]
    lines += [
        "## 执行结果",
        "",
        "| 编号 | 用例 | 结果 | 缺陷 | 备注 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for run in runs:
        lines.append(
            f"| {run.case_ref} | {_one_line(run.case_title)} | {run.result_label} | "
            f"{run.bug_ref or '—'} | {_one_line(run.note) or '—'} |"
        )
    failed = [run for run in runs if run.result == "failed"]
    if failed:
        lines += ["", "## 失败记录", ""]
        for run in failed:
            lines.append(f"- **{run.case_ref} {run.case_title}**：{_one_line(run.note) or _EMPTY}"
                         + (f"（已提缺陷 {run.bug_ref}）" if run.bug_ref else ""))
        lines.append("")
    return "\n".join(lines)


# ── 交接包：把一条工单连同关联用例、资料、验收命令打包给编码 Agent ──

# 回填清单：Agent 做完后该回来补什么
HANDOFF_CHECKLIST = (
    "逐条核对第二段正文（验收标准 / 期望结果），写明每条是怎样满足的",
    "让覆盖用例全部通过，并在测试计划里记录结果",
    "执行验收命令，确认最近一次结果为通过",
    "把工单状态改为「已完成」",
    "补上关键决策、未决问题与后续可改进点",
)


def _case_block(case: Dict) -> List[str]:
    lines = [f"### {case['ref']} {case['title']}", ""]
    lines.append(f"> 状态：{case['status_label']}　|　优先级：{case['priority_label']}")
    lines.append("")
    steps = case.get("steps") or []
    if steps:
        lines += ["| # | 操作 | 预期结果 |", "| --- | --- | --- |"]
        for step in steps:
            lines.append(
                f"| {step['position']} | {_one_line(step['action']) or _EMPTY} | "
                f"{_one_line(step['expected']) or _EMPTY} |"
            )
    else:
        lines.append(_EMPTY)
    return lines


def handoff_markdown(project: Project, item: WorkItem, payload: Dict) -> str:
    """结构化交接包的 Markdown 形态；payload 由桥接层组装（用例 / 资料 / 验收命令）。"""
    detail_title, extra_title = item.detail_titles
    lines = [
        f"# {item.ref} {item.title}",
        "",
        f"> 项目：{project.name}　|　类型：{item.type_name}　|　状态：{item.status_label}"
        f"　|　优先级：{item.priority_label}",
        f"> 项目路径：{payload.get('project_path') or _EMPTY}",
        f"> 创建：{item.created_at}　|　更新：{item.updated_at}",
        "",
        f"## {detail_title}",
        "",
        item.description or _EMPTY,
        "",
        f"## {extra_title}",
        "",
        item.outcome or _EMPTY,
        "",
        "## 覆盖用例",
        "",
    ]
    cases = payload.get("cases") or []
    if cases:
        for case in cases:
            lines += _case_block(case) + [""]
    else:
        lines += [_EMPTY, ""]
    lines += ["## 关联资料", ""]
    files = payload.get("files") or []
    if files:
        for entry in files:
            flag = "（文件已移动）" if entry.get("missing") else ""
            lines.append(f"- `{entry['vpath']}`{flag}　→　{entry['path']}")
    else:
        lines.append(_EMPTY)
    lines += ["", "## 验收命令", ""]
    command = (payload.get("verification") or {}).get("command") or ""
    if command:
        last = (payload.get("verification") or {}).get("last_result_label") or "未执行"
        lines += [f"```", command, "```", f"最近结果：{last}", ""]
    else:
        lines += [_EMPTY, ""]
    lines += ["## 回填清单", ""]
    for index, text in enumerate(HANDOFF_CHECKLIST, 1):
        lines.append(f"{index}. {text}")
    lines.append("")
    return "\n".join(lines)


def handoff_json(project: Project, item: WorkItem, payload: Dict) -> Dict:
    """结构化交接包的机器可读形态，与 handoff_markdown 同源同义。"""
    detail_title, extra_title = item.detail_titles
    return {
        "ref": item.ref,
        "title": item.title,
        "type": item.type,
        "type_name": item.type_name,
        "status": item.status,
        "status_label": item.status_label,
        "priority": item.priority,
        "priority_label": item.priority_label,
        "detail_title": detail_title,
        "description": item.description,
        "extra_title": extra_title,
        "outcome": item.outcome,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
        "project": {
            "id": project.id,
            "name": project.name,
            "path": payload.get("project_path") or "",
        },
        "cases": payload.get("cases") or [],
        "files": payload.get("files") or [],
        "verification": payload.get("verification") or {},
        "checklist": list(HANDOFF_CHECKLIST),
    }
