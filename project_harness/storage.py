#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据层：基于 sqlite3 的项目 / 工单 / 工单类型 / 设置的增删改查。

“需求”“缺陷”只是两种内置的工单类型：所有工单共用 work_items 这一张表、同一套字段和同一套
状态，用 type 指向 item_types 里的类型定义。类型定义本身也是数据（不是写死的枚举），所以
“再加一种技术支持工单”只是往 item_types 里多一行，不需要改代码，也不需要改表。

约定：
- 连接为 autocommit 模式，每条写语句自身即原子操作；
- 输入不合法抛 ValidationError，目标行不存在抛 NotFoundError；
  两者均为 StoreError 子类，界面层统一捕获后提示用户；
- 线程安全：界面层（pywebview 的 js_api、浏览器模式的多线程 HTTP 服务）会从不同线程
  调用，所以每个公开方法整体持锁执行，内部的多步操作（先查后写）也因此是原子的。
"""
from __future__ import annotations

import base64
import binascii
import functools
import json
import os
import re
import sqlite3
import tempfile
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from . import canvas, export, secrets
from .models import (
    ACTIVITY_FIELDS,
    CODING_TASK_ACTIVE_STATUSES,
    CODING_TASK_STATUSES,
    CODING_TASK_STATUS_LABELS,
    CODING_TASK_TERMINAL_STATUSES,
    CODING_TASK_VIEW_LABELS,
    CODING_TASK_VIEW_MODES,
    AUTOMATION_RUN_STATUSES,
    AUTOMATION_SCHEDULE_KINDS,
    AUTOMATION_TASK_TYPES,
    AUTOMATION_WINDOW_DATE_FIELDS,
    BUILTIN_TYPES,
    DEFAULT_STATUS_LABELS,
    DEFAULT_TEST_PLAN_DESC,
    DEFAULT_TEST_PLAN_NAME,
    DEFAULT_TYPE_KEY,
    ITEM_RUN_KINDS,
    ITEM_RUN_TRIGGERS,
    ITEM_STATUS_ROLES,
    ITERATION_KINDS,
    LINK_RELATION_LABELS,
    LINK_RELATIONS,
    PRIORITIES,
    PROJECT_STATUSES,
    SPEC_PHASE_LABELS,
    SPEC_PHASES,
    TEST_CASE_STATUSES,
    TEST_PLAN_STATUSES,
    TEST_RESULTS,
    TYPE_COLORS,
    VERIFICATION_RESULTS,
    file_kind,
    Activity,
    CodingTask,
    AutomationRun,
    AutomationTask,
    ItemLink,
    ItemRun,
    ItemVerification,
    ItemType,
    Iteration,
    Project,
    ProjectFile,
    ProjectFolder,
    StatusDef,
    TestCase,
    TestPlan,
    TestRun,
    TestStep,
    WorkItem,
    WorkItemCase,
)

_UNSET = object()

_PROJECTS_TABLE = """CREATE TABLE IF NOT EXISTS projects (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'active',
    path        TEXT NOT NULL DEFAULT '',
    prompt_path TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    archived_at TEXT NOT NULL DEFAULT ''
)"""

# 项目可配置多个文件夹路径：path 是展示用的默认路径（= 列表里第一个），完整有序列表存这里。
# 需要文件夹路径的操作（执行 AI 开发、代码测试、打开目录、验收命令、提示词模板）在有多条时让用户选。
_PROJECT_PATHS_TABLE = """CREATE TABLE IF NOT EXISTS project_paths (
    id         TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    path       TEXT NOT NULL,
    position   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)"""

_PROJECT_PATHS_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_project_paths_project ON project_paths(project_id)"
)

# 工单类型：内置的需求、缺陷和用户自己加的类型都是这一张表里的一行
_ITEM_TYPES_TABLE = """CREATE TABLE IF NOT EXISTS item_types (
    key                 TEXT PRIMARY KEY,
    name                TEXT NOT NULL UNIQUE,
    prefix              TEXT NOT NULL UNIQUE,
    detail_title        TEXT NOT NULL DEFAULT '',
    extra_title         TEXT NOT NULL DEFAULT '',
    color               TEXT NOT NULL DEFAULT '',
    todo_label          TEXT NOT NULL DEFAULT '',
    in_progress_label   TEXT NOT NULL DEFAULT '',
    done_label          TEXT NOT NULL DEFAULT '',
    cancelled_label     TEXT NOT NULL DEFAULT '',
    builtin             INTEGER NOT NULL DEFAULT 0,
    position   INTEGER NOT NULL DEFAULT 0
)"""

# 项目级工单状态配置：每个项目一组，默认四个内置状态（key 与 role 同名）+
# 用户自定义状态。业务逻辑按 role（todo / in_progress / done / cancelled）判定。
_PROJECT_STATUSES_TABLE = """CREATE TABLE IF NOT EXISTS project_statuses (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    key        TEXT NOT NULL,
    label      TEXT NOT NULL DEFAULT '',
    role       TEXT NOT NULL DEFAULT 'todo',
    position   INTEGER NOT NULL DEFAULT 0,
    builtin    INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (project_id, key)
)"""

# 新建项目时灌进去的四个内置状态：(key, 默认文案)
_DEFAULT_STATUSES = (
    ("todo", DEFAULT_STATUS_LABELS["todo"]),
    ("in_progress", DEFAULT_STATUS_LABELS["in_progress"]),
    ("done", DEFAULT_STATUS_LABELS["done"]),
    ("cancelled", DEFAULT_STATUS_LABELS["cancelled"]),
)

# 所有工单共用的表：用 type 指向 item_types，编号在“项目 + 类型”内自增。
# 单独抽成常量：新建库时拼进 _SCHEMA，旧库迁移时也要按它建表（迁移在事务里进行，
# 而 executescript 会先提交事务，所以那里只能用 execute）
_WORK_ITEMS_TABLE = """CREATE TABLE IF NOT EXISTS work_items (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    type        TEXT NOT NULL REFERENCES item_types(key),
    number      INTEGER NOT NULL,
    title       TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    outcome     TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'todo',
    priority    TEXT NOT NULL DEFAULT 'medium',
    start_at    TEXT NOT NULL DEFAULT '',
    end_at      TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    deleted_at  TEXT NOT NULL DEFAULT '',
    prompt_template_id TEXT NOT NULL DEFAULT '',
    spec_phase  TEXT NOT NULL DEFAULT 'requirements',
    UNIQUE (project_id, type, number)
)"""

_WORK_ITEMS_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_work_items_project ON work_items(project_id)"
)

# 测试用例：编号在项目内自增（TC-001），步骤单独一张表，一行一步
_TEST_CASES_TABLE = """CREATE TABLE IF NOT EXISTS test_cases (
    id           TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    number       INTEGER NOT NULL,
    title        TEXT NOT NULL,
    precondition TEXT NOT NULL DEFAULT '',
    priority     TEXT NOT NULL DEFAULT 'medium',
    status       TEXT NOT NULL DEFAULT 'ready',
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    UNIQUE (project_id, number)
)"""

_TEST_STEPS_TABLE = """CREATE TABLE IF NOT EXISTS test_case_steps (
    id       TEXT PRIMARY KEY,
    case_id  TEXT NOT NULL REFERENCES test_cases(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    action   TEXT NOT NULL,
    expected TEXT NOT NULL DEFAULT '',
    UNIQUE (case_id, position)
)"""

# 测试计划：同一项目内计划名不重复
_TEST_PLANS_TABLE = """CREATE TABLE IF NOT EXISTS test_plans (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'pending',
    start_at    TEXT NOT NULL DEFAULT '',
    end_at      TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (project_id, name)
)"""

# 一次执行记录：某个用例在这次计划里的结果；失败提的缺陷用 bug_item_id 回指工单
_TEST_RUNS_TABLE = """CREATE TABLE IF NOT EXISTS test_runs (
    id          TEXT PRIMARY KEY,
    plan_id     TEXT NOT NULL REFERENCES test_plans(id) ON DELETE CASCADE,
    case_id     TEXT NOT NULL REFERENCES test_cases(id) ON DELETE CASCADE,
    result      TEXT NOT NULL DEFAULT 'untested',
    note        TEXT NOT NULL DEFAULT '',
    bug_item_id TEXT REFERENCES work_items(id) ON DELETE SET NULL,
    executed_at TEXT NOT NULL DEFAULT '',
    UNIQUE (plan_id, case_id)
)"""

_TEST_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_test_cases_project ON test_cases(project_id)",
    "CREATE INDEX IF NOT EXISTS idx_test_plans_project ON test_plans(project_id)",
    "CREATE INDEX IF NOT EXISTS idx_test_runs_plan ON test_runs(plan_id)",
)

# 工单 ↔ Todoist 任务的对应关系：推过才有这一行；工单删了跟着删（外键级联）
_TODOIST_LINKS_TABLE = """CREATE TABLE IF NOT EXISTS todoist_links (
    item_id       TEXT PRIMARY KEY REFERENCES work_items(id) ON DELETE CASCADE,
    task_id       TEXT NOT NULL,
    synced_at     TEXT NOT NULL,
    synced_status TEXT NOT NULL DEFAULT ''
)"""

# 工单的禅道来源：从禅道同步创建的工单才有这一行；工单删了跟着删（外键级联）
_ZENTAO_LINKS_TABLE = """CREATE TABLE IF NOT EXISTS zentao_links (
    item_id         TEXT PRIMARY KEY REFERENCES work_items(id) ON DELETE CASCADE,
    project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    zt_project_id   TEXT NOT NULL DEFAULT '',
    zt_project_name TEXT NOT NULL DEFAULT '',
    object_type     TEXT NOT NULL DEFAULT '',
    object_id       TEXT NOT NULL DEFAULT '',
    object_title    TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL
)"""

# 项目资料：只存本机路径引用，不复制文件内容。path 是绝对路径，vpath 是软件内的虚拟相对
# 路径（父目录段即“虚拟文件夹”，不单独落库）；两者在项目内各自唯一。
_PROJECT_FILES_TABLE = """CREATE TABLE IF NOT EXISTS project_files (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    path        TEXT NOT NULL,
    vpath       TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    size        INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (project_id, path),
    UNIQUE (project_id, vpath)
)"""

_PROJECT_FILES_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_project_files_project ON project_files(project_id)",
)

# 项目内的虚拟文件夹：允许空文件夹单独存在（与资料 vpath 的父目录段同源，但这里落库）。
# 删除文件夹时连同其子文件夹与资料登记记录一起移除；不碰本机原文件。
_PROJECT_FOLDERS_TABLE = """CREATE TABLE IF NOT EXISTS project_folders (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    path        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (project_id, path)
)"""

_PROJECT_FOLDERS_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_project_folders_project ON project_folders(project_id)",
)

# 工单 ↔ 测试用例的双向关联：一行一条关联，不复制用例内容；两端删除都级联清理
_WORK_ITEM_CASES_TABLE = """CREATE TABLE IF NOT EXISTS work_item_cases (
    item_id     TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    case_id     TEXT NOT NULL REFERENCES test_cases(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (item_id, case_id)
)"""

_WORK_ITEM_CASES_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_work_item_cases_case ON work_item_cases(case_id)",
)

# 工单 ↔ 参考资料的关联：文件本体登记在 project_files（项目级），这里只记关系；
# 两端删除都级联清理（删资料登记记录只解除关联，不碰本机原文件）
_WORK_ITEM_FILES_TABLE = """CREATE TABLE IF NOT EXISTS work_item_files (
    item_id     TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    file_id     TEXT NOT NULL REFERENCES project_files(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (item_id, file_id)
)"""

_WORK_ITEM_FILES_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_work_item_files_file ON work_item_files(file_id)",
)

# 工单上配置的一条验收命令：命令留空表示未配置；auto_run=1 时在编码任务成功后自动执行
_ITEM_VERIFICATIONS_TABLE = """CREATE TABLE IF NOT EXISTS item_verifications (
    item_id      TEXT PRIMARY KEY REFERENCES work_items(id) ON DELETE CASCADE,
    command      TEXT NOT NULL DEFAULT '',
    runner       TEXT NOT NULL DEFAULT '',
    last_result  TEXT NOT NULL DEFAULT '',
    last_run_at  TEXT NOT NULL DEFAULT '',
    auto_run     INTEGER NOT NULL DEFAULT 0
)"""

# 只追加的运行记录：交接包导出 / 验收执行；随工单删除一并清理，不提供编辑
_ITEM_RUNS_TABLE = """CREATE TABLE IF NOT EXISTS item_runs (
    id           TEXT PRIMARY KEY,
    item_id      TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    kind         TEXT NOT NULL,
    snapshot     TEXT NOT NULL DEFAULT '',
    result       TEXT NOT NULL DEFAULT '',
    elapsed_ms   INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL,
    trigger      TEXT NOT NULL DEFAULT 'manual'
)"""

_ITEM_RUNS_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_item_runs_item ON item_runs(item_id, created_at)",
)

# ── P1：迭代 / 依赖 / 活动流 ─────────────────────────────────

_ITERATIONS_TABLE = """CREATE TABLE IF NOT EXISTS iterations (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'iteration',
    start_at    TEXT NOT NULL DEFAULT '',
    end_at      TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (project_id, name)
)"""

_ITEM_LINKS_TABLE = """CREATE TABLE IF NOT EXISTS item_links (
    id           TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    from_item_id TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    to_item_id   TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    relation     TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    UNIQUE (project_id, from_item_id, to_item_id, relation)
)"""

_ITEM_LINKS_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_item_links_from ON item_links(from_item_id)",
    "CREATE INDEX IF NOT EXISTS idx_item_links_to ON item_links(to_item_id)",
)

_ACTIVITIES_TABLE = """CREATE TABLE IF NOT EXISTS activities (
    id         TEXT PRIMARY KEY,
    item_id    TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    field      TEXT NOT NULL,
    before     TEXT NOT NULL DEFAULT '',
    after      TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
)"""

_ACTIVITIES_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_activities_item ON activities(item_id, created_at DESC)",
)

_SETTINGS_TABLE = """CREATE TABLE IF NOT EXISTS settings (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL
)"""

# ── 自动化 ──────────────────────────────────────────────────

# 自动化任务定义：归属单个项目，名称项目内唯一；项目删除时级联删除。
# 定时与筛选以扁平列存储；voice_notify 是语音播报提示开关（1＝执行成功同步后播一次提示音）。
_AUTOMATION_TASKS_TABLE = """CREATE TABLE IF NOT EXISTS automation_tasks (
    id                    TEXT PRIMARY KEY,
    project_id            TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name                  TEXT NOT NULL,
    type                  TEXT NOT NULL,
    enabled               INTEGER NOT NULL DEFAULT 1,
    schedule_kind         TEXT NOT NULL,
    schedule_time         TEXT NOT NULL DEFAULT '',
    interval_hours        INTEGER NOT NULL DEFAULT 0,
    target_type           TEXT NOT NULL DEFAULT '',
    voice_notify          INTEGER NOT NULL DEFAULT 0,
    filter_zt_project     TEXT NOT NULL DEFAULT '',
    filter_zt_project_name TEXT NOT NULL DEFAULT '',
    filter_kind           TEXT NOT NULL DEFAULT '',
    filter_priority       TEXT NOT NULL DEFAULT '',
    filter_assignee       TEXT NOT NULL DEFAULT '',
    filter_status         TEXT NOT NULL DEFAULT '',
    filter_module         TEXT NOT NULL DEFAULT '',
    window_date_field     TEXT NOT NULL DEFAULT '',
    window_days           INTEGER NOT NULL DEFAULT 0,
    next_run_at           TEXT NOT NULL DEFAULT '',
    last_run_at           TEXT NOT NULL DEFAULT '',
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL,
    UNIQUE (project_id, name)
)"""

# 执行历史：任务删除后保留（task_id 不建外键，task_name 是快照）；项目删除时随项目清理。
# duplicate_count 是跨项目去重兜底（规则 A）的「重复跳过」计数；detail 是逐条明细 JSON（≤200 条）。
_AUTOMATION_RUNS_TABLE = """CREATE TABLE IF NOT EXISTS automation_runs (
    id            TEXT PRIMARY KEY,
    task_id       TEXT NOT NULL,
    project_id    TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    task_name     TEXT NOT NULL DEFAULT '',
    trigger_kind  TEXT NOT NULL,
    status        TEXT NOT NULL,
    created_count INTEGER NOT NULL DEFAULT 0,
    updated_count INTEGER NOT NULL DEFAULT 0,
    failed_count  INTEGER NOT NULL DEFAULT 0,
    skipped_count INTEGER NOT NULL DEFAULT 0,
    duplicate_count INTEGER NOT NULL DEFAULT 0,
    message       TEXT NOT NULL DEFAULT '',
    detail        TEXT NOT NULL DEFAULT '',
    started_at    TEXT NOT NULL,
    finished_at   TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL
)"""

_AUTOMATION_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_automation_tasks_project ON automation_tasks(project_id)",
    "CREATE INDEX IF NOT EXISTS idx_automation_runs_task ON automation_runs(task_id, started_at)",
    "CREATE INDEX IF NOT EXISTS idx_automation_runs_project ON automation_runs(project_id)",
    # 支撑「同一禅道对象全库反查去重」（规则 A）
    "CREATE INDEX IF NOT EXISTS idx_zentao_links_object "
    "ON zentao_links(zt_project_id, object_type, object_id)",
)

# 旧版「通用 + 按类型」模板表：保留 DDL 仅用于旧库迁移时读取旧内容，新逻辑不再读写它。
_PROJECT_PROMPTS_TABLE = """CREATE TABLE IF NOT EXISTS project_prompts (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    type_key   TEXT NOT NULL DEFAULT '',
    content    TEXT NOT NULL DEFAULT '',
    variables  TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (project_id, type_key)
)"""

# 项目提示词池：一个项目一份提示词列表。内置两条（需求默认 / 缺陷默认，builtin=1）不可删，
# 其余为用户自定义的具名提示词。工单可选用其中一条（work_items.prompt_template_id），
# 没选时按工单类型回退到对应的内置默认。
# 数据库这份是无本地路径时的兜底；项目有路径时每条提示词还会同步写到
# <path>/.pjm-harness/prompt-template/<名称>.md，让提示词跟着项目目录走。
_PROMPT_TEMPLATES_TABLE = """CREATE TABLE IF NOT EXISTS prompt_templates (
    id         TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    content    TEXT NOT NULL DEFAULT '',
    builtin    INTEGER NOT NULL DEFAULT 0,
    position   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    UNIQUE (project_id, name)
)"""

_PROMPT_TEMPLATES_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_prompt_templates_project ON prompt_templates(project_id)",
)

# 项目级自定义变量：整个项目共用一套，所有提示词渲染时都合并这一份。
# 行式存储：一个变量一行，含 变量名 / 值 / 备注；所有提示词都能看到并复用。
_PROJECT_PROMPT_VARIABLES_TABLE = """CREATE TABLE IF NOT EXISTS project_prompt_variables (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    var_key    TEXT NOT NULL,
    var_value  TEXT NOT NULL DEFAULT '',
    remark     TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (project_id, var_key)
)"""

# 全局默认提示词：与项目无关的一套“默认模板”，无项目时在侧栏管理，新建项目时套用。
# key 固定为内置类型（requirement / bug），只允许改内容，不允许删除或新增。
_GLOBAL_PROMPT_TEMPLATES_TABLE = """CREATE TABLE IF NOT EXISTS global_prompt_templates (
    key        TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    content    TEXT NOT NULL DEFAULT '',
    position   INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT ''
)"""

# 全局默认提示词的内置两条：(key, 显示名, 默认正文)。
_GLOBAL_PROMPT_DEFAULTS = (
    ("requirement", "需求默认", export.DEFAULT_REQUIREMENT_PROMPT),
    ("bug", "缺陷默认", export.DEFAULT_BUG_PROMPT),
)

# 新建项目时自动灌入的内置提示词：(显示名, 默认正文, 对应的工单类型 key)。
# 类型 key 只用于「工单没显式选用时按类型回退」，不是强绑定；正文优先取全局默认（可在侧栏改）。
# Spec 提示词不绑定工单类型，type_key 传空串。
_BUILTIN_PROMPT_TEMPLATES = (
    ("需求默认", export.DEFAULT_REQUIREMENT_PROMPT, "requirement"),
    ("缺陷默认", export.DEFAULT_BUG_PROMPT, "bug"),
    ("Spec需求澄清", export.SPEC_REQUIREMENTS_PROMPT, ""),
    ("Spec设计文档", export.SPEC_DESIGN_PROMPT, ""),
    ("Spec实现计划", export.SPEC_PLAN_PROMPT, ""),
    ("Spec任务执行", export.SPEC_EXECUTION_PROMPT, ""),
)


def _safe_prompt_filename(name: str) -> str:
    """把提示词名转成安全的文件名（保留中英文数字，其余字符与空白换成下划线）。

    字符规则只保留 canvas.sanitize_filename 一份；提示词不做 Windows 保留设备名处理（保持原行为）。
    """
    return canvas.sanitize_filename(name, "prompt")

_CANVASES_TABLE = """CREATE TABLE IF NOT EXISTS canvases (
    id           TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name         TEXT NOT NULL,
    storage_path TEXT NOT NULL DEFAULT '',
    filename     TEXT NOT NULL,
    created_at   TEXT NOT NULL DEFAULT '',
    updated_at   TEXT NOT NULL DEFAULT '',
    UNIQUE (project_id, name)
)"""

_CANVASES_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_canvases_project ON canvases(project_id)",
)

# 自动 vibe coding 的执行任务：一条工单可以有多条历史任务，但同时只允许一条活跃任务；
# 同一个工作区文件夹（norm_path）同时只允许一条 running。两条不变量都由下面的部分唯一索引兜底，
# 不依赖应用层「先查后写」的顺序，前端双击 / 多线程并发也漏不进来。
_CODING_TASKS_TABLE = """CREATE TABLE IF NOT EXISTS coding_tasks (
    id          TEXT PRIMARY KEY,
    item_id     TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    project_id  TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    tool_key    TEXT NOT NULL,
    prompt      TEXT NOT NULL DEFAULT '',
    norm_path   TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL,
    view_mode   TEXT NOT NULL DEFAULT 'embedded',
    session_id  TEXT NOT NULL DEFAULT '',
    agent_session_id TEXT NOT NULL DEFAULT '',
    pid         INTEGER NOT NULL DEFAULT 0,
    attempt     INTEGER NOT NULL DEFAULT 1,
    exit_code   INTEGER,
    log_path    TEXT NOT NULL DEFAULT '',
    log_size    INTEGER NOT NULL DEFAULT 0,
    log_dropped INTEGER NOT NULL DEFAULT 0,
    error       TEXT NOT NULL DEFAULT '',
    started_at  TEXT NOT NULL DEFAULT '',
    finished_at TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
)"""

_CODING_TASKS_INDEXES = (
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_coding_tasks_active_item "
    "ON coding_tasks(item_id) WHERE status IN ('queued', 'running')",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_coding_tasks_running_path "
    "ON coding_tasks(norm_path) WHERE status = 'running' AND norm_path != ''",
    "CREATE INDEX IF NOT EXISTS idx_coding_tasks_item ON coding_tasks(item_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_coding_tasks_project ON coding_tasks(project_id)",
    "CREATE INDEX IF NOT EXISTS idx_coding_tasks_status ON coding_tasks(status, created_at)",
)

# Spec 分阶段文档：一条工单最多三行（requirements / design / plan），content 存阶段文档正文。
# status 为 draft（待批准）或 approved（已批准）；approved_at 记录批准时间。
# work_items.spec_phase 是当前所处阶段，spec_phases 存各阶段文档正文与批准状态。
_SPEC_PHASES_TABLE = """CREATE TABLE IF NOT EXISTS spec_phases (
    id          TEXT PRIMARY KEY,
    item_id     TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    phase       TEXT NOT NULL,
    content     TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'draft',
    approved_at TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT '',
    updated_at  TEXT NOT NULL DEFAULT '',
    UNIQUE (item_id, phase)
)"""

_SPEC_PHASES_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_spec_phases_item ON spec_phases(item_id)"
)

# 任务输出的追加式日志写成数据库旁的文本文件：<库目录>/logs/<库名>/coding_tasks/<task_id>.log。
# 不放进业务项目目录（不污染 git、不依赖项目路径是否还在）；库里只存 log_path、log_size
# 与 log_dropped（超出上限时从开头裁掉的字节数）。读回放用字节游标做增量。
CODING_TASK_LOG_MAX_BYTES = 5 * 1024 * 1024
# 大上限时允许先多留一段缓冲，等真正超过「上限 + 缓冲」再裁剪一次，
# 避免每追加一段输出都重写整个 5MB 文件；小上限（如测试里 mock 的值）仍按硬上限精确裁剪。
CODING_TASK_LOG_TRIM_SLACK = 512 * 1024
_CODING_TASK_LOG_SLACK_MIN_CAP = 4 * 1024 * 1024

_SCHEMA = "\n".join(
    f"{statement};" for statement in (
        _PROJECTS_TABLE, _PROJECT_STATUSES_TABLE, _ITEM_TYPES_TABLE, _WORK_ITEMS_TABLE, _WORK_ITEMS_INDEX,
        _PROJECT_PATHS_TABLE, _PROJECT_PATHS_INDEX,
        _TEST_CASES_TABLE, _TEST_STEPS_TABLE, _TEST_PLANS_TABLE, _TEST_RUNS_TABLE,
        *_TEST_INDEXES,
        _TODOIST_LINKS_TABLE,
        _ZENTAO_LINKS_TABLE,
        _PROJECT_FILES_TABLE,
        *_PROJECT_FILES_INDEXES,
        _PROJECT_FOLDERS_TABLE,
        *_PROJECT_FOLDERS_INDEXES,
        _WORK_ITEM_CASES_TABLE,
        *_WORK_ITEM_CASES_INDEXES,
        _WORK_ITEM_FILES_TABLE,
        *_WORK_ITEM_FILES_INDEXES,
        _ITEM_VERIFICATIONS_TABLE,
        _ITEM_RUNS_TABLE,
        *_ITEM_RUNS_INDEXES,
        _ITERATIONS_TABLE,
        _ITEM_LINKS_TABLE,
        *_ITEM_LINKS_INDEXES,
        _ACTIVITIES_TABLE,
        *_ACTIVITIES_INDEXES,
        _SETTINGS_TABLE,
        _PROJECT_PROMPTS_TABLE,
        _PROJECT_PROMPT_VARIABLES_TABLE,
        _PROMPT_TEMPLATES_TABLE,
        *_PROMPT_TEMPLATES_INDEX,
        _GLOBAL_PROMPT_TEMPLATES_TABLE,
        _AUTOMATION_TASKS_TABLE,
        _AUTOMATION_RUNS_TABLE,
        *_AUTOMATION_INDEXES,
        _CANVASES_TABLE,
        *_CANVASES_INDEX,
        _CODING_TASKS_TABLE,
        *_CODING_TASKS_INDEXES,
        _SPEC_PHASES_TABLE,
        _SPEC_PHASES_INDEX,
    )
)

# 读一条工单时顺手把类型定义与它所属项目的状态定义带出来，省得界面层再去查一次；
# 类型字段别名统一加 type_ 前缀，状态联表带出 status_label / status_role
_ITEM_SELECT = (
    "SELECT w.*, t.name AS type_name, t.prefix AS type_prefix, "
    "t.detail_title AS type_detail_title, t.extra_title AS type_extra_title, "
    "t.builtin AS type_builtin, t.position AS type_position, "
    "COALESCE(ps.label, '') AS status_label, COALESCE(ps.role, '') AS status_role "
    "FROM work_items w JOIN item_types t ON t.key = w.type "
    "LEFT JOIN project_statuses ps ON ps.project_id = w.project_id AND ps.key = w.status"
)

_PROJECT_FIELDS = ("name", "description", "status", "path")
# 工单创建之后还能修改的字段。type 不在其中：一条工单属于哪种类型，创建时就定下了
_ITEM_FIELDS = ("title", "description", "outcome", "status", "priority", "start_at", "end_at", "iteration_id", "parent_id", "spec_phase")
# 工单类型能改的字段（key / builtin / position 由程序维护）
_TYPE_FIELDS = ("name", "prefix", "detail_title", "extra_title", "color")
# 项目状态能改的字段（key / project_id / builtin / position 由程序维护）
_STATUS_FIELDS = ("label", "role")
# 测试用例 / 测试计划创建之后还能修改的字段（number、project_id 由程序维护）
_CASE_FIELDS = ("title", "precondition", "priority", "status")
_PLAN_FIELDS = ("name", "description", "status", "start_at", "end_at")
# 资料创建后还能修改的字段（path、project_id 由程序维护；path 要改请删掉重加或重新定位）
_FILE_FIELDS = ("vpath", "note")
# 虚拟文件夹行只取这些列
_FOLDER_COLUMNS = ("id", "project_id", "path", "created_at", "updated_at")
# 资料行只取这些列，兼容开发期旧库里残留的多余列
_FILE_COLUMNS = ("id", "project_id", "path", "vpath", "note", "size", "created_at", "updated_at")
# 验收命令配置可改的字段；last_result / last_run_at 由执行层回填，界面不直接改
_VERIFICATION_FIELDS = ("command", "runner", "last_result", "last_run_at", "auto_run")
_VERIFICATION_COMMAND_MAX = 500
# 运行记录里的输出摘要截断上限，与 codetests 保持一致
_RUN_SNAPSHOT_MAX = 4000
# 活动流的 before / after 摘要截断上限
_ACTIVITY_SNAPSHOT_MAX = 200
# 迭代名称长度上限
_ITERATION_NAME_MAX = 100
# 迭代备注（描述）长度上限
_ITERATION_DESCRIPTION_MAX = 500
# 状态名称长度上限
_STATUS_NAME_MAX = 12
_VPATH_UNSAFE = '<>:"|?*'

# 设置项：键 → 允许的取值（None 表示任意文本）。只有偏离默认值的项才会存进数据库，
# 空值表示“清除这项设置”。应用里所有要落盘的东西（项目、工单、类型、界面偏好）都在这一个库里。
SETTINGS = {
    "theme": ("light", "dark"),  # 界面主题；没有这一项时跟随系统
    "last_project": None,  # 上次选中的项目 id
    "show_archived": ("0", "1"),  # 侧栏与设置页里的“显示已归档的项目”
    "density": ("compact",),  # 工单列表密度；没有这一项时是“舒适”
    "detail_width": None,  # 工单详情栏宽度（整数 px，360–720）；空＝默认 480
    "python_path": None,  # 代码测试用的 Python（空＝自己找 .venv / PATH）
    "phpunit_path": None,  # 代码测试用的 phpunit 命令（空＝自己找 vendor/bin / PATH）
    "todoist_token": None,  # Todoist 个人 API token；空＝没接
    "todoist_project": None,  # 推到 Todoist 的哪个项目；空＝收件箱
    "zentao_url": None,  # 禅道服务器地址；空＝本地未配置（回退环境变量 ZENTAO_URL）
    "zentao_account": None,  # 禅道账号
    "zentao_password": None,  # 禅道密码（密文落库）；空＝没填或已清除
    "zentao_connected": ("0", "1"),  # 最近一次禅道连接验证结果；空＝未连接
    "app_name": None,  # 侧栏与窗口标题显示的名称（空＝project-harness）
    "app_icon": None,  # 应用图标，data URL（空＝内置标记）
    "terminal_theme": None,  # 内嵌终端的字体与配色（JSON；空＝内置默认深色）
    "coding_max_running": None,  # 同时运行的编码任务数（整数 1–8；空＝默认 2）
}

_DETAIL_WIDTH_MIN = 360
_DETAIL_WIDTH_MAX = 720

# 同时运行的编码任务数：默认 2，最多 8（再多机器也跑不动，也没必要）
CODING_MAX_RUNNING_DEFAULT = 2
CODING_MAX_RUNNING_MIN = 1
CODING_MAX_RUNNING_MAX = 8

# 应用名称：只允许中英文、数字、空格与少量标点。白名单本身就把引号、分号、尖括号、
# 注释符等 SQL / HTML 注入会用到的字符挡在外面；SQL 仍全部走参数化查询，这是第二道保险。
_APP_NAME_MAX = 24
_APP_NAME_PATTERN = re.compile(r"^[\w .·-]+$")
_APP_NAME_ERROR = (
    "应用名称只能包含中英文、数字、空格以及 . _ - ·，不能包含引号、分号、尖括号或 -- 等字符"
)

# 应用图标：只收浏览器能直接显示、也适合做 favicon 的几种格式，按文件头核对真实类型
_APP_ICON_MAX_BYTES = 512 * 1024
_APP_ICON_MIMES = ("image/png", "image/jpeg", "image/webp", "image/gif", "image/svg+xml")
_SVG_EVENT_ATTR = re.compile(r"\son[a-z]+\s*=")

# 工单列表排序：按类别（进行中 → 待开始 → 已完成 → 已取消 → 自定义）再按状态配置顺序；
# 同状态按优先级，再按编号
_ITEM_ORDER = (
    "CASE ps.role WHEN 'in_progress' THEN 0 WHEN 'todo' THEN 1 "
    "WHEN 'done' THEN 2 WHEN 'cancelled' THEN 3 ELSE 4 END, "
    "COALESCE(ps.position, 99), "
    "CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, "
    "number"
)

_DATE_FORMAT = "%Y-%m-%d"
_DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")
# 工单类型的颜色：只接受 #rrggbb 形式（色板里的取值都是这种）
_COLOR_PATTERN = re.compile(r"#[0-9a-f]{6}")
_PREFIX_PATTERN = re.compile(r"[A-Z0-9]{1,6}")


class StoreError(Exception):
    """存储层可预期的错误基类。"""


class ValidationError(StoreError, ValueError):
    """输入不合法（如名称为空、状态取值未知）。field 指出出错的字段，没有对应字段时为 None。"""

    def __init__(self, message: str, field: Optional[str] = None) -> None:
        super().__init__(message)
        self.field = field


class DuplicateNameError(ValidationError):
    """名称重复（项目名称、工单类型名称）。"""


class ActiveCodingTaskError(ValidationError):
    """同一工单已有活跃任务（重复点击 vibe coding 时拒绝）。

    task_id 交给调用方，用来给前端一个「查看执行中任务」的入口。
    """

    def __init__(self, task_id: str) -> None:
        super().__init__("这条工单已有执行中的任务", field="item_id")
        self.task_id = task_id


class WorkspaceBusyError(ValidationError):
    """同一工作区文件夹已有 running 任务；调用方据此把新任务排进 queued。"""

    def __init__(self, task_id: str, norm_path: str) -> None:
        super().__init__("这个工作区文件夹已有任务在执行", field="norm_path")
        self.task_id = task_id
        self.norm_path = norm_path


class NotFoundError(StoreError, LookupError):
    """操作的对象不存在（可能已被删除）。"""


def _now() -> str:
    """本地时间戳，精确到秒，形如 2026-12-20 10:30:00。"""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _clean(value) -> str:
    return str(value or "").strip()


def normalize_workspace_path(value) -> str:
    """把启动目录规范化成互斥用的键：绝对化 + 去点段 + 统一斜杠与大小写。

    不碰文件系统（目录可能暂时不存在），也不跟随符号链接：规范化只用来判断
    「是不是同一个工作区文件夹」，不做存在性校验。
    """
    text = _clean(value).replace("/", os.sep).replace("\\", os.sep)
    if not text:
        return ""
    return os.path.normcase(os.path.normpath(os.path.abspath(text)))


def _check_choice(value, allowed: Iterable[str], label: str) -> None:
    if value not in allowed:
        raise ValidationError(f"无效的{label}：{value!r}")


def _check_date(fields: Dict[str, object], key: str, label: str) -> None:
    """就地规范化并校验一个日期字段：空串表示没填，否则必须是 YYYY-MM-DD 格式的真实日期。"""
    value = _clean(fields[key])
    # 不用 date.fromisoformat：它在 3.11+ 还接受 2026-1-5、20261220 这类写法
    try:
        valid = not value or (
            bool(_DATE_PATTERN.fullmatch(value))
            and bool(datetime.strptime(value, _DATE_FORMAT))
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValidationError(f"{label}请按 2026-12-20 这样的格式填写", field=key)
    fields[key] = value


def _check_date_order(start: str, end: str) -> None:
    """开始、结束都填了的时候，结束不能早于开始。"""
    if start and end and end < start:
        raise ValidationError("结束时间不能早于开始时间", field="end_at")


def _check_length(value: str, label: str, field: str, limit: int = 20) -> None:
    if len(value) > limit:
        raise ValidationError(f"{label}请控制在 {limit} 个字以内", field=field)


def _like_pattern(keyword: str) -> str:
    """把用户输入转义成安全的 LIKE 模式（% 与 _ 按字面匹配）。"""
    escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _validate_project(fields: Dict[str, object]) -> None:
    """就地规范化并校验项目字段。"""
    if "name" in fields:
        fields["name"] = _clean(fields["name"])
        if not fields["name"]:
            raise ValidationError("项目名称不能为空")
    if "status" in fields:
        _check_choice(fields["status"], PROJECT_STATUSES, "项目状态")
    for key in ("description", "path"):
        if key in fields:
            fields[key] = _clean(fields[key])


def _normalize_project_paths(paths) -> List[str]:
    """规范化一组项目文件夹路径：去空白、丢空项、按大小写不敏感去重、限制数量与长度。

    返回保留用户输入顺序与写法的路径列表（第一个即默认路径）。不在这里做 abspath，
    与单个 path 字段的既有习惯保持一致：用户填什么就存什么。
    """
    if paths is None:
        return []
    if not isinstance(paths, (list, tuple)):
        raise ValidationError("项目路径必须是一组文件夹", field="paths")
    result: List[str] = []
    seen = set()
    for raw in paths:
        if raw is None:
            continue
        if not isinstance(raw, str):
            raise ValidationError("项目路径必须是文本", field="paths")
        text = raw.strip()
        if not text:
            continue
        if len(text) > 1000:
            raise ValidationError("项目路径过长", field="paths")
        key = os.path.normcase(os.path.abspath(os.path.expanduser(text)))
        if key in seen:
            continue
        seen.add(key)
        result.append(text)
    if len(result) > 20:
        raise ValidationError("一个项目最多配置 20 个文件夹路径", field="paths")
    return result


def _validate_app_name(text: str) -> str:
    """应用名称：空串表示恢复默认；限制长度并只放行安全字符（中英文、数字、空格与 . _ - ·）。"""
    if not text:
        return ""
    if len(text) > _APP_NAME_MAX:
        raise ValidationError(f"应用名称请控制在 {_APP_NAME_MAX} 个字以内")
    if not _APP_NAME_PATTERN.fullmatch(text) or "--" in text:
        raise ValidationError(_APP_NAME_ERROR)
    return text


def _check_icon_bytes(mime: str, raw: bytes) -> None:
    """按文件头核对图标内容和声明的 MIME 一致，顺带挡住伪装成图片的脚本。"""
    if mime == "image/png":
        ok = raw.startswith(b"\x89PNG\r\n\x1a\n")
    elif mime == "image/jpeg":
        ok = raw.startswith(b"\xff\xd8\xff")
    elif mime == "image/gif":
        ok = raw.startswith((b"GIF87a", b"GIF89a"))
    elif mime == "image/webp":
        ok = len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    elif mime == "image/svg+xml":
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValidationError("SVG 图标不是有效的 UTF-8 文本，请重新选择图片") from exc
        lowered = text.lower()
        if "<svg" not in lowered:
            raise ValidationError("图标内容不是有效的 SVG，请重新选择图片")
        if "<script" in lowered or "javascript:" in lowered or _SVG_EVENT_ATTR.search(lowered):
            raise ValidationError("SVG 图标里不能包含脚本，请换一张图片")
        return
    else:
        ok = False
    if not ok:
        raise ValidationError("图标内容和声明的格式对不上，请重新选择图片")


def _validate_app_icon(text: str) -> str:
    """应用图标：只接受 base64 的 data URL，并校验格式、大小和文件头。"""
    if not text:
        return ""
    if not text.startswith("data:") or "," not in text:
        raise ValidationError("图标格式不正确，请重新选择图片")
    header, _, payload = text.partition(",")
    mime, _, encoding = header[len("data:"):].partition(";")
    mime = mime.strip().lower()
    if mime not in _APP_ICON_MIMES:
        raise ValidationError("图标只支持 PNG、JPEG、WebP、GIF、SVG 格式")
    if encoding.strip().lower() != "base64":
        raise ValidationError("图标格式不正确，请重新选择图片")
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValidationError("图标内容损坏，请重新选择图片") from exc
    if not raw:
        raise ValidationError("图标内容是空的，请重新选择图片")
    if len(raw) > _APP_ICON_MAX_BYTES:
        raise ValidationError(f"图标不能超过 {_APP_ICON_MAX_BYTES // 1024} KB，请换一张小一点的图片")
    _check_icon_bytes(mime, raw)
    return text


# 内嵌终端（xterm.js）可配置配色的字段白名单；每个值必须是 #rgb / #rrggbb 颜色。
_TERMINAL_COLOR_KEYS = (
    "background", "foreground", "cursor", "cursorAccent", "selectionBackground",
    "black", "red", "green", "yellow", "blue", "magenta", "cyan", "white",
    "brightBlack", "brightRed", "brightGreen", "brightYellow", "brightBlue",
    "brightMagenta", "brightCyan", "brightWhite",
)
_TERMINAL_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_TERMINAL_FONT_MAX = 200
_TERMINAL_FONT_SIZE_MIN = 8
_TERMINAL_FONT_SIZE_MAX = 32


def _validate_terminal_theme(text: str) -> str:
    """内嵌终端外观：字体、字号与配色，整体存成一段 JSON。

    空串表示恢复内置默认。只认已知的配色字段、合法的十六进制颜色与限定范围内的字号；
    多余字段直接丢弃，保证落库的每一项都能直接喂给 xterm.js。
    """
    if not text:
        return ""
    try:
        data = json.loads(text)
    except (ValueError, TypeError) as exc:
        raise ValidationError("终端配色格式不正确") from exc
    if not isinstance(data, dict):
        raise ValidationError("终端配色格式不正确")
    clean: Dict[str, object] = {}
    font = data.get("fontFamily")
    if font is not None:
        if not isinstance(font, str):
            raise ValidationError("终端字体格式不正确")
        font = font.strip()
        if len(font) > _TERMINAL_FONT_MAX:
            raise ValidationError(f"终端字体名称请控制在 {_TERMINAL_FONT_MAX} 个字符以内")
        clean["fontFamily"] = font
    size = data.get("fontSize")
    if size is not None:
        # bool 是 int 的子类，得单独挡掉，免得 True 被当成 1
        if isinstance(size, bool) or not isinstance(size, int):
            raise ValidationError("终端字号必须是整数")
        if not (_TERMINAL_FONT_SIZE_MIN <= size <= _TERMINAL_FONT_SIZE_MAX):
            raise ValidationError(
                f"终端字号请控制在 {_TERMINAL_FONT_SIZE_MIN}–{_TERMINAL_FONT_SIZE_MAX} 之间"
            )
        clean["fontSize"] = size
    theme = data.get("theme")
    if theme is not None:
        if not isinstance(theme, dict):
            raise ValidationError("终端配色格式不正确")
        colors: Dict[str, str] = {}
        for key, value in theme.items():
            if key not in _TERMINAL_COLOR_KEYS:
                continue
            if not isinstance(value, str) or not _TERMINAL_COLOR_RE.match(value):
                raise ValidationError(f"终端颜色 {key} 不是有效的十六进制颜色")
            colors[key] = value
        clean["theme"] = colors
    return json.dumps(clean, ensure_ascii=False, separators=(",", ":"))


def _validate_setting(key: str, value) -> str:
    """校验并规范化一项设置，返回规范化后的值（空串表示清除）。"""
    if key not in SETTINGS:
        raise ValidationError(f"未知的设置项：{key!r}")
    text = _clean(value)
    if key == "app_name":
        return _validate_app_name(text)
    if key == "app_icon":
        return _validate_app_icon(text)
    if key == "terminal_theme":
        return _validate_terminal_theme(text)
    if key == "detail_width":
        if not text:
            return ""
        if not re.fullmatch(r"[0-9]+", text):
            raise ValidationError("详情面板宽度必须是整数像素值", field="detail_width")
        width = int(text)
        if not (_DETAIL_WIDTH_MIN <= width <= _DETAIL_WIDTH_MAX):
            raise ValidationError(
                f"详情面板宽度需在 {_DETAIL_WIDTH_MIN}–{_DETAIL_WIDTH_MAX}px 之间",
                field="detail_width",
            )
        return str(width)
    if key == "coding_max_running":
        if not text:
            return ""
        if not re.fullmatch(r"[0-9]+", text):
            raise ValidationError("同时运行的任务数必须是整数", field="coding_max_running")
        count = int(text)
        if not (CODING_MAX_RUNNING_MIN <= count <= CODING_MAX_RUNNING_MAX):
            raise ValidationError(
                f"同时运行的任务数需在 {CODING_MAX_RUNNING_MIN}–{CODING_MAX_RUNNING_MAX} 之间",
                field="coding_max_running",
            )
        return str(count)
    allowed = SETTINGS[key]
    if allowed is not None and text and text not in allowed:
        raise ValidationError(f"设置项 {key} 的取值无效：{text!r}")
    return text


def _validate_item(fields: Dict[str, object]) -> None:
    """就地规范化并校验工单字段（type 由调用方单独校验：它必须真的存在于 item_types 里）。"""
    if "title" in fields:
        fields["title"] = _clean(fields["title"])
        if not fields["title"]:
            raise ValidationError("标题不能为空", field="title")
        _check_length(fields["title"], "标题", "title", 200)
    if "priority" in fields:
        _check_choice(fields["priority"], PRIORITIES, "优先级")
    for key in ("description", "outcome"):
        if key in fields:
            fields[key] = _clean(fields[key])
    if "start_at" in fields:
        _check_date(fields, "start_at", "开始时间")
    if "end_at" in fields:
        _check_date(fields, "end_at", "结束时间")


def _zentao_link_fields(source: Dict[str, object]) -> Dict[str, str]:
    """把 bridge 传来的 source dict 规范成 zentao_links 的字段（只取需要的键，缺失补空串）。"""
    if not isinstance(source, dict):
        raise ValidationError("禅道来源信息格式不正确", field="source")
    return {
        "zt_project_id": _clean(source.get("zt_project_id")),
        "zt_project_name": _clean(source.get("zt_project_name")),
        "object_type": _clean(source.get("object_type")),
        "object_id": _clean(source.get("object_id")),
        "object_title": _clean(source.get("object_title")),
    }


def _validate_item_type(fields: Dict[str, object]) -> None:
    """就地规范化并校验工单类型字段。"""
    if "name" in fields:
        fields["name"] = _clean(fields["name"])
        if not fields["name"]:
            raise ValidationError("类型名称不能为空", field="name")
        _check_length(fields["name"], "类型名称", "name")
    if "prefix" in fields:
        text = _clean(fields["prefix"]).upper()
        if text and not _PREFIX_PATTERN.fullmatch(text):
            raise ValidationError("编号前缀只能是 1–6 位英文字母或数字，例如 SUP", field="prefix")
        fields["prefix"] = text
    for key, label in (("detail_title", "第一段的标题"), ("extra_title", "第二段的标题")):
        if key in fields:
            fields[key] = _clean(fields[key])
            _check_length(fields[key], label, key)
    if "color" in fields:
        text = _clean(fields["color"]).lower()
        if text and not _COLOR_PATTERN.fullmatch(text):
            raise ValidationError("颜色格式不正确，应为 #rrggbb 形式", field="color")
        fields["color"] = text


def _validate_status(fields: Dict[str, object]) -> None:
    """就地规范化并校验项目状态字段（label 必填，role 取四个类别之一）。"""
    if "label" in fields:
        fields["label"] = _clean(fields["label"])
        if not fields["label"]:
            raise ValidationError("状态名称不能为空", field="label")
        _check_length(fields["label"], "状态名称", "label", _STATUS_NAME_MAX)
    if "role" in fields and fields["role"] not in ITEM_STATUS_ROLES:
        raise ValidationError("无效的状态类别", field="role")


def _validate_test_case(fields: Dict[str, object]) -> None:
    """就地规范化并校验用例字段（步骤由 _normalize_steps 单独处理）。"""
    if "title" in fields:
        fields["title"] = _clean(fields["title"])
        if not fields["title"]:
            raise ValidationError("用例标题不能为空", field="title")
        _check_length(fields["title"], "用例标题", "title", 200)
    if "status" in fields:
        _check_choice(fields["status"], TEST_CASE_STATUSES, "用例状态")
    if "priority" in fields:
        _check_choice(fields["priority"], PRIORITIES, "优先级")
    if "precondition" in fields:
        fields["precondition"] = _clean(fields["precondition"])


def _validate_test_plan(fields: Dict[str, object]) -> None:
    """就地规范化并校验计划字段。"""
    if "name" in fields:
        fields["name"] = _clean(fields["name"])
        if not fields["name"]:
            raise ValidationError("计划名称不能为空", field="name")
        _check_length(fields["name"], "计划名称", "name", 100)
    if "status" in fields:
        _check_choice(fields["status"], TEST_PLAN_STATUSES, "计划状态")
    if "description" in fields:
        fields["description"] = _clean(fields["description"])
    if "start_at" in fields:
        _check_date(fields, "start_at", "开始时间")
    if "end_at" in fields:
        _check_date(fields, "end_at", "结束时间")


def _normalize_file_path(value) -> str:
    """把本机路径归一成绝对路径；快照语义下不要求这个文件此刻还在磁盘上。"""
    text = _clean(value)
    if not text:
        raise ValidationError("文件路径不能为空", field="path")
    if len(text) > 1000:
        raise ValidationError("文件路径过长", field="path")
    return os.path.abspath(text)


def _normalize_vpath(value) -> str:
    """归一软件内的虚拟相对路径：统一用 / 分隔，拒绝 . / .. / 非法文件名字符。"""
    text = _clean(value).replace("\\", "/").strip("/")
    if not text:
        raise ValidationError("虚拟路径不能为空", field="vpath")
    if len(text) > 500:
        raise ValidationError("虚拟路径过长", field="vpath")
    parts = text.split("/")
    for part in parts:
        if part in ("", ".", ".."):
            raise ValidationError("虚拟路径不能包含 . 或 .. 以及空目录段", field="vpath")
        if any(char in part for char in _VPATH_UNSAFE):
            raise ValidationError(f"虚拟路径包含非法字符：{part}", field="vpath")
    return "/".join(parts)


def _validate_project_file(fields: Dict[str, object]) -> None:
    """就地规范化并校验资料字段。"""
    if "path" in fields:
        fields["path"] = _normalize_file_path(fields["path"])
    if "vpath" in fields:
        fields["vpath"] = _normalize_vpath(fields["vpath"])
    if "note" in fields:
        fields["note"] = _clean(fields["note"])
    if "size" in fields:
        size = fields["size"]
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise ValidationError("文件大小必须是非负整数", field="size")


def _validate_verification(fields: Dict[str, object]) -> None:
    """就地规范化验收命令配置；命令留空表示未配置，不允许超长。"""
    if "command" in fields:
        fields["command"] = _clean(fields["command"])
        _check_length(fields["command"], "验收命令", "command", _VERIFICATION_COMMAND_MAX)
    if "runner" in fields:
        fields["runner"] = _clean(fields["runner"])
        _check_length(fields["runner"], "运行器来源", "runner", 200)
    if "last_result" in fields:
        fields["last_result"] = _clean(fields["last_result"])
        if fields["last_result"] not in VERIFICATION_RESULTS:
            raise ValidationError("无效的验收结果", field="last_result")
    if "last_run_at" in fields:
        fields["last_run_at"] = _clean(fields["last_run_at"])
    if "auto_run" in fields:
        value = fields["auto_run"]
        if isinstance(value, str):
            value = value.strip().lower()
            if value in ("1", "true", "yes", "on"):
                value = True
            elif value in ("", "0", "false", "no", "off"):
                value = False
            else:
                raise ValidationError("自动执行的取值无效", field="auto_run")
        if not isinstance(value, bool):
            if isinstance(value, int) and value in (0, 1):
                value = bool(value)
            else:
                raise ValidationError("自动执行必须是开关值", field="auto_run")
        fields["auto_run"] = value


def _validate_iteration(fields: Dict[str, object]) -> None:
    """就地规范化迭代字段。"""
    if "name" in fields:
        fields["name"] = _clean(fields["name"])
        if not fields["name"]:
            raise ValidationError("迭代名称不能为空", field="name")
        _check_length(fields["name"], "迭代名称", "name", _ITERATION_NAME_MAX)
    if "kind" in fields and fields["kind"] not in ITERATION_KINDS:
        raise ValidationError("无效的时间盒类型", field="kind")
    if "description" in fields:
        fields["description"] = _clean(fields["description"])
        _check_length(fields["description"], "迭代备注", "description", _ITERATION_DESCRIPTION_MAX)
    for key, label in (("start_at", "开始时间"), ("end_at", "结束时间")):
        if key in fields:
            _check_date(fields, key, label)


def _validate_link(fields: Dict[str, object]) -> None:
    """就地规范化关系字段。"""
    if "relation" in fields:
        fields["relation"] = _clean(fields["relation"])
        if fields["relation"] not in LINK_RELATIONS:
            raise ValidationError("无效的关系类型", field="relation")


def _normalize_steps(steps) -> List[Tuple[int, str, str]]:
    """把前端交上来的一组步骤校验并重新编号，返回 [(position, action, expected), ...]。

    两头都空的行直接丢掉（表格里留了一行没填很常见）；只有“操作”或只有“预期”的也算一步。
    """
    if steps is None:
        return []
    if not isinstance(steps, (list, tuple)):
        raise ValidationError("步骤格式不正确", field="steps")
    prepared: List[Tuple[int, str, str]] = []
    for entry in steps:
        if not isinstance(entry, dict):
            raise ValidationError("步骤格式不正确", field="steps")
        action, expected = _clean(entry.get("action")), _clean(entry.get("expected"))
        if not action and not expected:
            continue
        action = action or expected  # 只写了预期的行，把预期顶到“操作”里，别丢内容
        prepared.append((len(prepared) + 1, action, expected))
    if len(prepared) > 100:
        raise ValidationError("步骤最多 100 步", field="steps")
    for position, action, _expected in prepared:
        _check_length(action, f"第 {position} 步的操作", "steps", 500)
    return prepared


def _type_from(row) -> ItemType:
    return ItemType(
        key=row["key"],
        name=row["name"],
        prefix=row["prefix"],
        detail_title=row["detail_title"],
        extra_title=row["extra_title"],
        color=row["color"],
        builtin=bool(row["builtin"]),
        position=row["position"],
    )


def _status_from(row) -> StatusDef:
    return StatusDef(
        key=row["key"],
        label=row["label"],
        role=row["role"],
        position=row["position"],
        builtin=bool(row["builtin"]),
        project_id=row["project_id"],
    )


def _item_from(row) -> WorkItem:
    """把 _ITEM_SELECT 的一行拆成工单 + 它所属的类型 + 状态文案。"""
    data = dict(row)
    item_type = ItemType(
        key=data["type"],
        name=data.pop("type_name"),
        prefix=data.pop("type_prefix"),
        detail_title=data.pop("type_detail_title"),
        extra_title=data.pop("type_extra_title"),
        builtin=bool(data.pop("type_builtin")),
        position=data.pop("type_position"),
    )
    return WorkItem(**data, item_type=item_type)


_RUN_SELECT = (
    "SELECT r.*, c.number AS case_number, c.title AS case_title, "
    "c.priority AS case_priority, c.status AS case_status, "
    "w.number AS bug_number, t.prefix AS bug_prefix "
    "FROM test_runs r "
    "JOIN test_cases c ON c.id = r.case_id "
    "LEFT JOIN work_items w ON w.id = r.bug_item_id "
    "LEFT JOIN item_types t ON t.key = w.type"
)

_PLAN_SELECT = (
    "SELECT p.*, COUNT(r.id) AS total, "
    "COALESCE(SUM(r.result = 'passed'), 0) AS passed, "
    "COALESCE(SUM(r.result = 'failed'), 0) AS failed, "
    "COALESCE(SUM(r.result = 'blocked'), 0) AS blocked, "
    "COALESCE(SUM(r.result = 'skipped'), 0) AS skipped, "
    "COALESCE(SUM(r.result = 'untested'), 0) AS untested "
    "FROM test_plans p LEFT JOIN test_runs r ON r.plan_id = p.id"
)


def _case_from(row, steps: List[TestStep]) -> TestCase:
    data = dict(row)
    return TestCase(**data, steps=steps)


def _plan_from(row) -> TestPlan:
    return TestPlan(**dict(row))


def _run_from(row) -> TestRun:
    data = dict(row)
    bug_number = data.pop("bug_number")
    bug_prefix = data.pop("bug_prefix")
    case_number = data.pop("case_number")
    return TestRun(
        **data,
        case_ref=f"TC-{case_number:03d}",
        bug_ref=f"{bug_prefix}-{bug_number:03d}" if bug_number and bug_prefix else "",
    )


def _file_from(row) -> ProjectFile:
    data = dict(row)
    return ProjectFile(**{key: data[key] for key in _FILE_COLUMNS})


def _folder_from(row) -> ProjectFolder:
    data = dict(row)
    return ProjectFolder(**{key: data[key] for key in _FOLDER_COLUMNS})


def _normalize_folder_path(value) -> str:
    """归一虚拟文件夹路径：与资料 vpath 同一套规则，只是报错字段与措辞换成文件夹。"""
    try:
        return _normalize_vpath(value)
    except ValidationError as exc:
        raise ValidationError(str(exc).replace("虚拟路径", "虚拟文件夹"), field="path") from exc


def _like_prefix_pattern(prefix: str) -> str:
    """LIKE 的前缀匹配模式（转义通配符后追加 /%），配合 ESCAPE '\\' 使用。"""
    escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"{escaped}/%"


def _verification_from(row) -> ItemVerification:
    return ItemVerification(
        item_id=row["item_id"],
        command=row["command"],
        runner=row["runner"],
        last_result=row["last_result"],
        last_run_at=row["last_run_at"],
        auto_run=bool(row["auto_run"]),
    )


def _run_from_row(row) -> ItemRun:
    return ItemRun(
        id=row["id"],
        item_id=row["item_id"],
        kind=row["kind"],
        snapshot=row["snapshot"],
        result=row["result"],
        elapsed_ms=row["elapsed_ms"],
        created_at=row["created_at"],
        trigger=row["trigger"],
    )

def _iteration_from(row) -> Iteration:
    return Iteration(**dict(row))


_LINK_SELECT = (
    "SELECT l.*, "
    "f.number AS from_number, ft.prefix AS from_prefix, f.title AS from_title, "
    "t.number AS to_number, tt.prefix AS to_prefix, t.title AS to_title "
    "FROM item_links l "
    "JOIN work_items f ON f.id = l.from_item_id AND f.deleted_at = '' "
    "JOIN item_types ft ON ft.key = f.type "
    "JOIN work_items t ON t.id = l.to_item_id AND t.deleted_at = '' "
    "JOIN item_types tt ON tt.key = t.type"
)


def _link_from(row) -> ItemLink:
    data = dict(row)
    return ItemLink(
        id=data["id"],
        project_id=data["project_id"],
        from_item_id=data["from_item_id"],
        to_item_id=data["to_item_id"],
        relation=data["relation"],
        created_at=data["created_at"],
        from_ref=f'{data["from_prefix"]}-{data["from_number"]:03d}',
        from_title=data["from_title"],
        to_ref=f'{data["to_prefix"]}-{data["to_number"]:03d}',
        to_title=data["to_title"],
    )


def _activity_from(row) -> Activity:
    return Activity(**dict(row))



def _synchronized(method):
    """让 Store 的公开方法整体持有 self._lock（可重入，方法之间可以互相调用）。"""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapper


class Store:
    """项目、工单、工单类型与设置的持久化存储。"""

    def __init__(self, db_path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_root: Optional[Path] = None
        self._lock = threading.RLock()
        # check_same_thread=False 允许跨线程使用连接，安全性由 _lock 保证
        self._conn = sqlite3.connect(str(self.db_path), isolation_level=None, check_same_thread=False)
        try:
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON")
            # 建表语句一次性放进事务：autocommit 下每条 DDL 都要单独落盘，
            # 六十来条 CREATE 要六十来次 fsync，Store 初始化会被拖到一秒以上
            #（测试里每个用例都新建一个库，这笔开销全落在用例耗时上）。
            try:
                self._conn.executescript("BEGIN;\n" + _SCHEMA + "\nCOMMIT;")
            except BaseException:
                self._conn.rollback()
                raise
            self._migrate_project_archived_at()
            self._migrate_work_item_planning()
            self._migrate_work_item_softdelete()
            self._migrate_iteration_description()
            self._migrate_project_prompts()
            self._migrate_prompt_templates_builtin()
            self._migrate_project_variables()
            self._migrate_work_item_prompt_template()
            self._migrate_work_item_spec_phase()
            self._migrate_project_prompt_path()
            self._migrate_item_type_color()
            self._migrate_automation_voice_notify()
            self._migrate_verification_auto_run()
            self._migrate_coding_task_log_files()
            self._migrate_coding_task_agent_session()
            self._purge_orphan_coding_logs()
            self._seed_item_types()
            self._migrate_requirements()
            self._seed_project_statuses()
            self._seed_project_paths()
            self._seed_global_prompt_templates()
            self._seed_prompt_templates()
        except BaseException:
            self._conn.close()  # 打开或升级失败时不留下占着数据库文件的连接
            raise

    @_synchronized
    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # ── 项目 ────────────────────────────────────────────────

    @_synchronized
    def create_project(self, name, description="", status="active", path="", paths=None) -> Project:
        """新建项目。path 是单个默认路径（兼容旧调用）；paths 是完整的多文件夹列表，优先使用它。"""
        if paths is None:
            paths_norm = _normalize_project_paths([path])
        else:
            paths_norm = _normalize_project_paths(paths)
        default_path = paths_norm[0] if paths_norm else ""
        fields: Dict[str, object] = {
            "name": name,
            "description": description,
            "status": status,
            "path": default_path,
        }
        _validate_project(fields)
        project_id = uuid.uuid4().hex
        now = _now()
        try:
            self._conn.execute(
                "INSERT INTO projects (id, name, description, status, path, created_at, updated_at, archived_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    project_id,
                    fields["name"],
                    fields["description"],
                    fields["status"],
                    fields["path"],
                    now,
                    now,
                    now if fields["status"] == "archived" else "",
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise DuplicateNameError(f"项目名称已存在：{fields['name']}") from exc
        self._seed_statuses_for(project_id)
        self._seed_prompt_templates_for(project_id)
        if paths_norm:
            self._write_project_paths(project_id, paths_norm, touch=False)
        return self.get_project(project_id)

    @_synchronized
    def get_project(self, project_id: str) -> Project:
        row = self._conn.execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("项目不存在或已被删除")
        project = Project(**dict(row))
        project.paths = self._project_paths(project_id)
        return project

    @_synchronized
    def list_projects(self, include_archived: bool = True) -> List[Project]:
        """按创建顺序返回项目，并附带工单统计（total / done / cancelled，所有类型合计）。

        done / cancelled 按项目状态配置里的类别（role）统计，不是按某个固定 key。
        """
        where = "" if include_archived else "WHERE p.status != 'archived' "
        rows = self._conn.execute(
            "SELECT p.*, COUNT(w.id) AS total, "
            "COALESCE(SUM(COALESCE(ps.role, '') = 'done'), 0) AS done, "
            "COALESCE(SUM(COALESCE(ps.role, '') = 'cancelled'), 0) AS cancelled "
            "FROM projects p LEFT JOIN work_items w ON w.project_id = p.id AND w.deleted_at = '' "
            "LEFT JOIN project_statuses ps ON ps.project_id = p.id AND ps.key = w.status "
            f"{where}GROUP BY p.id ORDER BY p.created_at, p.rowid"
        )
        projects = []
        for row in rows:
            project = Project(**dict(row))
            project.paths = self._project_paths(project.id)
            projects.append(project)
        return projects

    @_synchronized
    def update_project(self, project_id: str, **fields) -> Project:
        """修改项目；只传入要改的字段。内容没有变化时不会更新 updated_at。

        paths 是完整的多文件夹列表（有序）；只改 path（旧调用）时把列表收敛为单条。
        默认路径始终同步为列表里的第一个。
        """
        new_paths = fields.pop("paths", _UNSET)
        if new_paths is not _UNSET:
            normalized = _normalize_project_paths(new_paths)
            fields["path"] = normalized[0] if normalized else ""
        self._check_fields("项目", fields, _PROJECT_FIELDS)
        _validate_project(fields)
        current = self.get_project(project_id)
        paths_changed = new_paths is not _UNSET and normalized != current.paths
        changes = {
            key: value for key, value in fields.items() if value != getattr(current, key)
        }
        now = _now()
        if "status" in changes:
            changes["archived_at"] = now if changes["status"] == "archived" else ""
        self._apply("projects", project_id, "项目", changes)
        if new_paths is not _UNSET:
            self._write_project_paths(project_id, normalized, touch=bool(changes) or paths_changed)
        elif "path" in changes:
            # 只传了单个 path：把多路径列表收敛为这一条（备份默认路径的语义）
            self._write_project_paths(project_id, [changes["path"]] if changes["path"] else [], touch=False)
        return self.get_project(project_id)

    @_synchronized
    def delete_project(self, project_id: str) -> None:
        """删除项目；其下的工单随外键级联删除。"""
        self._delete("projects", project_id, "项目")

    def _project_paths(self, project_id: str) -> List[str]:
        """按显示顺序返回项目的全部文件夹路径。"""
        rows = self._conn.execute(
            "SELECT path FROM project_paths WHERE project_id = ? ORDER BY position, rowid",
            (project_id,),
        ).fetchall()
        return [row["path"] for row in rows]

    def _write_project_paths(self, project_id: str, paths: List[str], touch: bool = True) -> None:
        """整组替换项目的文件夹路径，并把默认 path 同步成第一条。touch=False 时不改 updated_at。"""
        now = _now()
        self._conn.execute("DELETE FROM project_paths WHERE project_id = ?", (project_id,))
        for position, path in enumerate(paths):
            self._conn.execute(
                "INSERT INTO project_paths (id, project_id, path, position, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (uuid.uuid4().hex, project_id, path, position, now, now),
            )
        default_path = paths[0] if paths else ""
        if touch:
            self._conn.execute(
                "UPDATE projects SET path = ?, updated_at = ? WHERE id = ?",
                (default_path, now, project_id),
            )
        else:
            self._conn.execute(
                "UPDATE projects SET path = ? WHERE id = ?", (default_path, project_id)
            )

    @_synchronized
    def list_project_paths(self, project_id: str) -> List[str]:
        """公开的读取接口：按顺序返回项目配置的文件夹路径。"""
        self.get_project(project_id)
        return self._project_paths(project_id)

    @_synchronized
    def set_project_paths(self, project_id: str, paths) -> List[str]:
        """整组设置项目的文件夹路径（有序，第一条为默认）；返回规范化后的列表。"""
        self.get_project(project_id)
        normalized = _normalize_project_paths(paths)
        self._write_project_paths(project_id, normalized, touch=True)
        return normalized

    @_synchronized
    def set_project_prompt_path(self, project_id: str, path: str = "") -> str:
        """设置提示词模板落盘所用的文件夹；只接受属于该项目的路径，空串表示回到默认（第一个）。"""
        project = self.get_project(project_id)
        text = (path or "").strip()
        if text:
            match = next(
                (p for p in project.paths if os.path.normcase(p) == os.path.normcase(text)), None
            )
            if match is None:
                if os.path.normcase(text) == os.path.normcase(project.path or "") and project.path:
                    match = project.path
                else:
                    raise ValidationError("选择的文件夹不属于这个项目", field="path")
            text = match
        self._conn.execute(
            "UPDATE projects SET prompt_path = ?, updated_at = ? WHERE id = ?",
            (text, _now(), project_id),
        )
        return text


    # ── 项目级提示词模板（通用 + 按工单类型） ─────────────────

    def _prompt_template_file(self, project: Project, name: str, path: str = "") -> Optional[Path]:
        """项目目录下某条提示词落盘文件的预期路径；项目没设路径时返回 None。

        每条提示词一个文件：<path>/.pjm-harness/prompt-template/<安全名称>.md。
        path 非空时用它（多文件夹时用户选定的落盘目录），否则用项目默认/prompt_path。
        """
        root = (path or "").strip() or self._project_prompt_root(project)
        if not root:
            return None
        filename = f"{_safe_prompt_filename(name)}.md"
        return Path(root).expanduser() / ".pjm-harness" / "prompt-template" / filename

    def _project_prompt_root(self, project: Project) -> str:
        """提示词模板落盘用的默认目录：优先 prompt_path，否则项目默认 path。"""
        prompt_path = (getattr(project, "prompt_path", "") or "").strip()
        if prompt_path:
            return prompt_path
        return (project.path or "").strip()

    def _project_has_dir(self, project: Project, path: str = "") -> bool:
        """目录确实存在，才认为可以往目录里写文件。"""
        root = (path or "").strip() or self._project_prompt_root(project)
        return bool(root) and Path(root).expanduser().is_dir()

    @staticmethod
    def _parse_prompt_vars(text) -> Dict[str, str]:
        """旧版本的变量存在一列 JSON 里；仅供迁移使用，解析失败当作没有。"""
        try:
            data = json.loads(text or "{}")
        except (ValueError, TypeError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {str(key): ("" if value is None else str(value)) for key, value in data.items()}

    # ── 项目级自定义变量（行式：每个变量一行，含备注） ─────────

    @_synchronized
    def list_project_variables(self, project_id: str) -> List[Dict[str, str]]:
        """项目级自定义变量（含备注），按录入顺序返回。"""
        self.get_project(project_id)
        rows = self._conn.execute(
            "SELECT var_key, var_value, remark FROM project_prompt_variables "
            "WHERE project_id = ? ORDER BY rowid",
            (project_id,),
        ).fetchall()
        return [
            {"key": row["var_key"], "value": row["var_value"], "remark": row["remark"]}
            for row in rows
        ]

    @_synchronized
    def get_project_variables(self, project_id: str) -> Dict[str, str]:
        """渲染用的变量映射（变量名 → 值）；备注不参与渲染。"""
        self.get_project(project_id)
        rows = self._conn.execute(
            "SELECT var_key, var_value FROM project_prompt_variables WHERE project_id = ?",
            (project_id,),
        ).fetchall()
        return {row["var_key"]: row["var_value"] for row in rows}

    @_synchronized
    def save_project_variables(
        self, project_id: str, variables: Optional[object] = None
    ) -> List[Dict[str, str]]:
        """整组保存项目级变量；接受 [{key,value,remark}] 或旧的 {key: value} 字典。

        变量名在项目内唯一；同名以第一次出现为准；空变量名忽略。返回保存后的行式列表。
        """
        self.get_project(project_id)
        rows: List[Dict[str, str]] = []
        if isinstance(variables, dict):
            for key, value in variables.items():
                rows.append({"key": str(key), "value": "" if value is None else str(value), "remark": ""})
        elif isinstance(variables, list):
            for entry in variables:
                if not isinstance(entry, dict):
                    continue
                key = str(entry.get("key") or "").strip()
                if not key:
                    continue
                value = entry.get("value")
                remark = entry.get("remark")
                rows.append({
                    "key": key,
                    "value": "" if value is None else str(value),
                    "remark": "" if remark is None else str(remark),
                })
        seen = set()
        unique: List[Dict[str, str]] = []
        for row in rows:
            if row["key"] in seen:
                continue
            seen.add(row["key"])
            unique.append(row)
        now = _now()
        self._conn.execute("DELETE FROM project_prompt_variables WHERE project_id = ?", (project_id,))
        for row in unique:
            self._conn.execute(
                "INSERT INTO project_prompt_variables "
                "(project_id, var_key, var_value, remark, updated_at) VALUES (?, ?, ?, ?, ?)",
                (project_id, row["key"], row["value"], row["remark"], now),
            )
        return self.list_project_variables(project_id)

    def _migrate_coding_task_log_files(self) -> None:
        """旧库升级：coding_tasks 补 log_dropped 列，把旧 coding_task_logs 表导出成日志文件。

        新库没有旧表，直接跳过；旧表导出后即删除，日志正文此后只存在文件里。
        """
        columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(coding_tasks)")}
        if "log_dropped" not in columns:
            self._conn.execute(
                "ALTER TABLE coding_tasks ADD COLUMN log_dropped INTEGER NOT NULL DEFAULT 0"
            )
        exists = self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'coding_task_logs'"
        ).fetchone()
        if exists is None:
            return
        rows = self._conn.execute(
            "SELECT task_id, chunk FROM coding_task_logs ORDER BY task_id, seq"
        ).fetchall()
        chunks: Dict[str, List[str]] = {}
        for row in rows:
            chunks.setdefault(row["task_id"], []).append(row["chunk"] or "")
        for task_id, parts in chunks.items():
            try:
                self.get_coding_task(task_id)
            except NotFoundError:
                continue
            text = "".join(parts)
            if text:
                self.append_coding_task_log(task_id, text)
        self._conn.execute("DROP TABLE coding_task_logs")

    def _migrate_coding_task_agent_session(self) -> None:
        """旧库升级：coding_tasks 补 agent_session_id（AtomCode 原生会话 UUID），只追加列不动数据。"""
        columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(coding_tasks)")}
        if "agent_session_id" not in columns:
            self._conn.execute(
                "ALTER TABLE coding_tasks ADD COLUMN agent_session_id TEXT NOT NULL DEFAULT ''"
            )

    def _purge_orphan_coding_logs(self) -> None:
        """删掉没有对应任务行的残留日志文件（工单 / 项目级联删除后留下的）。"""
        if self.db_path.name == ":memory:":
            return
        root = self._coding_log_root()
        try:
            entries = list(root.glob("*.log"))
        except OSError:
            return
        if not entries:
            return
        alive = {row["id"] for row in self._conn.execute("SELECT id FROM coding_tasks")}
        for path in entries:
            if path.stem not in alive:
                try:
                    path.unlink()
                except OSError:
                    pass

    def _migrate_project_prompts(self) -> None:
        """升级提示词模板表：阶段一单模板表 → 复合主键；阶段二表 → 补 variables 列。"""
        columns = {item["name"] for item in self._conn.execute("PRAGMA table_info(project_prompts)")}
        if not columns:
            return  # 表不存在（executescript 已建新结构）
        if "type_key" not in columns:
            # 阶段一：project_id 主键，重建为复合主键（新 DDL 已含 variables，默认 '{}'）
            self._conn.execute("ALTER TABLE project_prompts RENAME TO project_prompts_legacy")
            self._conn.execute(_PROJECT_PROMPTS_TABLE)
            self._conn.execute(
                "INSERT INTO project_prompts (project_id, type_key, content, updated_at) "
                "SELECT project_id, '', content, updated_at FROM project_prompts_legacy"
            )
            self._conn.execute("DROP TABLE project_prompts_legacy")
            return
        if "variables" not in columns:
            self._conn.execute(
                "ALTER TABLE project_prompts ADD COLUMN variables TEXT NOT NULL DEFAULT '{}'"
            )

    def _migrate_project_variables(self) -> None:
        """把旧版 JSON 形式的项目变量迁成行式表（每个变量一行，备注先留空）。

        旧变量可能分散存在 project_prompt_variables(JSON) / project_prompts / prompt_templates 的行里，
        首次升级时按 通用 → 类型 → 提示词 的顺序合并（同名先到先得），再重建为行式表。
        """
        columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(project_prompt_variables)")}
        if not columns:
            return
        if "var_key" in columns and "variables" not in columns:
            return  # 已经是行式表
        merged: Dict[str, Dict[str, str]] = {}
        if "variables" in columns:
            for row in self._conn.execute(
                "SELECT project_id, variables FROM project_prompt_variables"
            ).fetchall():
                bucket = merged.setdefault(row["project_id"], {})
                for key, value in self._parse_prompt_vars(row["variables"]).items():
                    bucket.setdefault(key, value)
        prompt_cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(project_prompts)")}
        if "variables" in prompt_cols:
            for row in self._conn.execute(
                "SELECT project_id, variables FROM project_prompts "
                "ORDER BY (type_key = '') DESC, type_key"
            ).fetchall():
                bucket = merged.setdefault(row["project_id"], {})
                for key, value in self._parse_prompt_vars(row["variables"]).items():
                    bucket.setdefault(key, value)
        tpl_cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(prompt_templates)")}
        if "variables" in tpl_cols:
            for row in self._conn.execute(
                "SELECT project_id, variables FROM prompt_templates ORDER BY name"
            ).fetchall():
                bucket = merged.setdefault(row["project_id"], {})
                for key, value in self._parse_prompt_vars(row["variables"]).items():
                    bucket.setdefault(key, value)
        # 重建为行式表
        self._conn.execute("ALTER TABLE project_prompt_variables RENAME TO project_prompt_variables_legacy")
        self._conn.execute(_PROJECT_PROMPT_VARIABLES_TABLE)
        now = _now()
        for project_id, variables in merged.items():
            for key, value in variables.items():
                self._conn.execute(
                    "INSERT INTO project_prompt_variables "
                    "(project_id, var_key, var_value, remark, updated_at) VALUES (?, ?, ?, '', ?)",
                    (project_id, key, value, now),
                )
        self._conn.execute("DROP TABLE project_prompt_variables_legacy")

    def _migrate_work_item_prompt_template(self) -> None:
        """给旧库补上 work_items.prompt_template_id（工单选用的命名模板）；已有列就跳过。"""
        columns = {item["name"] for item in self._conn.execute("PRAGMA table_info(work_items)")}
        if columns and "prompt_template_id" not in columns:
            self._conn.execute(
                "ALTER TABLE work_items ADD COLUMN prompt_template_id TEXT NOT NULL DEFAULT ''"
            )

    def _migrate_work_item_spec_phase(self) -> None:
        """给旧库补上 work_items.spec_phase（Spec 当前阶段）；已有列就跳过。

        存量工单设为 execution（跳过 Spec，直接执行），保持向后兼容；
        新建库时 _WORK_ITEMS_TABLE 默认 'requirements'，新建工单走完整 Spec 流程。
        """
        columns = {item["name"] for item in self._conn.execute("PRAGMA table_info(work_items)")}
        if columns and "spec_phase" not in columns:
            self._conn.execute(
                "ALTER TABLE work_items ADD COLUMN spec_phase TEXT NOT NULL DEFAULT 'requirements'"
            )
            # 存量工单跳过 Spec，直接进入执行阶段
            self._conn.execute("UPDATE work_items SET spec_phase = 'execution' WHERE spec_phase = 'requirements'")

    # ── 项目提示词池 ────────────────────────────────────────

    @staticmethod
    def _prompt_template_json(row) -> Dict[str, object]:
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "name": row["name"],
            "content": row["content"],
            "builtin": bool(row["builtin"]),
            "position": row["position"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _prompt_template_payload(self, project: Project, row) -> Dict[str, object]:
        """在库内容之上叠加文件优先：项目目录里有同名文件且非空时用文件内容。"""
        data = self._prompt_template_json(row)
        data["source"] = "db" if (row["content"] or "").strip() else "none"
        data["file_path"] = ""
        if self._project_has_dir(project):
            file_path = self._prompt_template_file(project, row["name"])
            data["file_path"] = str(file_path) if file_path else ""
            if file_path is not None:
                try:
                    text = file_path.read_text(encoding="utf-8")
                except OSError:
                    text = None
                if text is not None and text.strip():
                    data["content"] = text
                    data["source"] = "file"
        return data

    @_synchronized
    def list_prompt_templates(self, project_id: str) -> List[Dict[str, object]]:
        """项目提示词池：内置在前、按 position 排序；逐条叠加文件优先。"""
        project = self.get_project(project_id)
        rows = self._conn.execute(
            "SELECT * FROM prompt_templates WHERE project_id = ? "
            "ORDER BY builtin DESC, position, rowid",
            (project_id,),
        ).fetchall()
        return [self._prompt_template_payload(project, row) for row in rows]

    @_synchronized
    def get_prompt_template(self, template_id: str) -> Optional[Dict[str, object]]:
        row = self._conn.execute(
            "SELECT * FROM prompt_templates WHERE id = ?", (template_id,)
        ).fetchone()
        if row is None:
            return None
        project = self.get_project(row["project_id"])
        return self._prompt_template_payload(project, row)

    @_synchronized
    def save_prompt_template(
        self, project_id: str, template_id: str, name: str, content: str,
    ) -> Dict[str, object]:
        """新建或更新一条提示词；名称在项目内唯一。内置提示词不可改名、不可删，但内容可改。

        项目有有效路径时同步写入 <path>/.pjm-harness/prompt-template/<名称>.md；
        文件写失败不影响数据库那份，通过 file_error 告知调用方。
        """
        project = self.get_project(project_id)
        clean_name = _clean(name)
        if not clean_name:
            raise ValidationError("提示词名称不能为空", field="name")
        if len(clean_name) > 100:
            raise ValidationError("提示词名称最多 100 字", field="name")
        text = content if isinstance(content, str) else ""
        now = _now()
        template_id = _clean(template_id)
        old_name = ""
        if template_id:
            current = self.get_prompt_template(template_id)
            if current is None or current["project_id"] != project_id:
                raise NotFoundError("提示词不存在或已被删除")
            old_name = current["name"]
            if current["builtin"]:
                clean_name = current["name"]  # 内置提示词名称固定，保证按类型回退仍能命中
            clash = self._conn.execute(
                "SELECT 1 FROM prompt_templates WHERE project_id = ? AND name = ? AND id != ?",
                (project_id, clean_name, template_id),
            ).fetchone()
            if clash is not None:
                raise DuplicateNameError("已经有同名的提示词了", field="name")
            self._conn.execute(
                "UPDATE prompt_templates SET name = ?, content = ?, updated_at = ? WHERE id = ?",
                (clean_name, text, now, template_id),
            )
        else:
            clash = self._conn.execute(
                "SELECT 1 FROM prompt_templates WHERE project_id = ? AND name = ?",
                (project_id, clean_name),
            ).fetchone()
            if clash is not None:
                raise DuplicateNameError("已经有同名的提示词了", field="name")
            template_id = uuid.uuid4().hex
            position = self._conn.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 FROM prompt_templates WHERE project_id = ?",
                (project_id,),
            ).fetchone()[0]
            self._conn.execute(
                "INSERT INTO prompt_templates "
                "(id, project_id, name, content, builtin, position, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 0, ?, ?, ?)",
                (template_id, project_id, clean_name, text, position, now, now),
            )

        file_written = False
        file_error = ""
        if self._project_has_dir(project):
            if old_name and old_name != clean_name:
                old_file = self._prompt_template_file(project, old_name)
                if old_file is not None:
                    try:
                        old_file.unlink()
                    except OSError:
                        pass
            file_path = self._prompt_template_file(project, clean_name)
            if file_path is not None:
                try:
                    if text.strip():
                        file_path.parent.mkdir(parents=True, exist_ok=True)
                        file_path.write_text(text, encoding="utf-8")
                        file_written = True
                    else:
                        try:
                            file_path.unlink()
                        except FileNotFoundError:
                            pass
                except OSError as exc:
                    file_error = f"提示词文件没有写入：{exc}"

        data = self.get_prompt_template(template_id)
        data["file_written"] = file_written
        data["file_error"] = file_error
        return data

    @_synchronized
    def delete_prompt_template(self, template_id: str) -> None:
        """删掉一条自定义提示词；内置提示词不能删。引用它的工单回退到按类型默认。"""
        row = self._conn.execute(
            "SELECT * FROM prompt_templates WHERE id = ?", (template_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("提示词不存在或已被删除")
        if row["builtin"]:
            raise ValidationError("内置提示词不能删除", field="id")
        project = self.get_project(row["project_id"])
        self._conn.execute("DELETE FROM prompt_templates WHERE id = ?", (template_id,))
        self._conn.execute(
            "UPDATE work_items SET prompt_template_id = '' WHERE prompt_template_id = ?",
            (template_id,),
        )
        if self._project_has_dir(project):
            file_path = self._prompt_template_file(project, row["name"])
            if file_path is not None:
                try:
                    file_path.unlink()
                except FileNotFoundError:
                    pass

    @_synchronized
    def set_item_prompt_template(self, item_id: str, template_id: str) -> None:
        """设置某条工单选用的提示词；空即恢复“按类型默认”。"""
        item = self.get_work_item(item_id)
        template_id = _clean(template_id)
        if template_id:
            template = self.get_prompt_template(template_id)
            if template is None or template["project_id"] != item.project_id:
                raise NotFoundError("提示词不存在或不属于这个项目")
        self._conn.execute(
            "UPDATE work_items SET prompt_template_id = ?, updated_at = ? WHERE id = ?",
            (template_id, _now(), item_id),
        )

    # ── 提示词灌种与迁移 ────────────────────────────────────

    def _seed_prompt_templates_for(self, project_id: str, overrides: Optional[Dict[str, str]] = None) -> None:
        """给一个项目灌入两条内置提示词（需求默认 / 缺陷默认）；已存在同名则跳过。

        overrides 用于旧库迁移：把旧「按类型模板」的内容用作对应内置默认的初始正文。
        """
        overrides = overrides or {}
        now = _now()
        existing = {
            row["name"]
            for row in self._conn.execute(
                "SELECT name FROM prompt_templates WHERE project_id = ?", (project_id,)
            ).fetchall()
        }
        position = 0
        for name, default_content, type_key in _BUILTIN_PROMPT_TEMPLATES:
            if name not in existing:
                content = overrides.get(type_key) or self._global_default_content(type_key) or default_content
                self._conn.execute(
                    "INSERT INTO prompt_templates "
                    "(id, project_id, name, content, builtin, position, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, 1, ?, ?, ?)",
                    (uuid.uuid4().hex, project_id, name, content, position, now, now),
                )
                existing.add(name)
            position += 1
        general = overrides.get("", "")
        if general and "通用默认" not in existing:
            self._conn.execute(
                "INSERT INTO prompt_templates "
                "(id, project_id, name, content, builtin, position, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 0, ?, ?, ?)",
                (uuid.uuid4().hex, project_id, "通用默认", general, position, now, now),
            )

    def _seed_prompt_templates(self) -> None:
        """给存量项目补内置提示词；旧「按类型模板」的内容用作对应内置默认的初始正文。"""
        projects = [row["id"] for row in self._conn.execute("SELECT id FROM projects").fetchall()]
        prompt_cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(project_prompts)")}
        for project_id in projects:
            overrides: Dict[str, str] = {}
            if "content" in prompt_cols:
                for row in self._conn.execute(
                    "SELECT type_key, content FROM project_prompts WHERE project_id = ?",
                    (project_id,),
                ).fetchall():
                    if (row["content"] or "").strip():
                        overrides[row["type_key"]] = row["content"]
            self._seed_prompt_templates_for(project_id, overrides)

    def _global_default_content(self, type_key: str) -> str:
        """全局默认里某类型的正文；没有就回退到内置常量。"""
        row = self._conn.execute(
            "SELECT content FROM global_prompt_templates WHERE key = ?", (type_key,)
        ).fetchone()
        if row is not None and (row["content"] or "").strip():
            return row["content"]
        for key, _name, default in _GLOBAL_PROMPT_DEFAULTS:
            if key == type_key:
                return default
        return ""

    def _seed_global_prompt_templates(self) -> None:
        """灌入全局默认的两条提示词（需求默认 / 缺陷默认）；已存在则跳过。"""
        now = _now()
        for position, (key, name, default) in enumerate(_GLOBAL_PROMPT_DEFAULTS):
            exists = self._conn.execute(
                "SELECT 1 FROM global_prompt_templates WHERE key = ?", (key,)
            ).fetchone()
            if exists is None:
                self._conn.execute(
                    "INSERT INTO global_prompt_templates (key, name, content, position, updated_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (key, name, default, position, now),
                )

    @staticmethod
    def _global_prompt_json(row) -> Dict[str, object]:
        return {
            "id": row["key"],
            "key": row["key"],
            "name": row["name"],
            "content": row["content"],
            "builtin": True,
            "position": row["position"],
            "updated_at": row["updated_at"],
        }

    @_synchronized
    def list_global_prompt_templates(self) -> List[Dict[str, object]]:
        """全局默认提示词（需求默认 / 缺陷默认），无项目时在侧栏管理。"""
        rows = self._conn.execute(
            "SELECT * FROM global_prompt_templates ORDER BY position, rowid"
        ).fetchall()
        return [self._global_prompt_json(row) for row in rows]

    @_synchronized
    def get_global_prompt_template(self, key: str) -> Optional[Dict[str, object]]:
        row = self._conn.execute(
            "SELECT * FROM global_prompt_templates WHERE key = ?", (key,)
        ).fetchone()
        return self._global_prompt_json(row) if row is not None else None

    @_synchronized
    def save_global_prompt_template(self, key: str, content: str) -> Dict[str, object]:
        """改全局默认提示词的正文（只允许内置两条，不能新增 / 删除）。"""
        key = _clean(key)
        row = self._conn.execute(
            "SELECT 1 FROM global_prompt_templates WHERE key = ?", (key,)
        ).fetchone()
        if row is None:
            raise NotFoundError("全局提示词不存在")
        text = content if isinstance(content, str) else ""
        self._conn.execute(
            "UPDATE global_prompt_templates SET content = ?, updated_at = ? WHERE key = ?",
            (text, _now(), key),
        )
        return self.get_global_prompt_template(key)

    def _migrate_prompt_templates_builtin(self) -> None:
        """给旧库的 prompt_templates 补上 builtin / position 列。"""
        columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(prompt_templates)")}
        if not columns:
            return
        if "builtin" not in columns:
            self._conn.execute(
                "ALTER TABLE prompt_templates ADD COLUMN builtin INTEGER NOT NULL DEFAULT 0"
            )
        if "position" not in columns:
            self._conn.execute(
                "ALTER TABLE prompt_templates ADD COLUMN position INTEGER NOT NULL DEFAULT 0"
            )


    def _migrate_project_archived_at(self) -> None:
        """给旧库补上 projects.archived_at；已有列就跳过。"""
        columns = {item["name"] for item in self._conn.execute("PRAGMA table_info(projects)")}
        if "archived_at" not in columns:
            self._conn.execute(
                "ALTER TABLE projects ADD COLUMN archived_at TEXT NOT NULL DEFAULT ''"
            )

    def _migrate_work_item_planning(self) -> None:
        """给旧库补上 work_items.iteration_id / parent_id；已有列就跳过。"""
        columns = {item["name"] for item in self._conn.execute("PRAGMA table_info(work_items)")}
        for column in ("iteration_id", "parent_id"):
            if column not in columns:
                self._conn.execute(
                    f"ALTER TABLE work_items ADD COLUMN {column} TEXT NOT NULL DEFAULT ''"
                )

    def _migrate_work_item_softdelete(self) -> None:
        """给旧库补上 work_items.deleted_at（软删除标记，空串表示未删除）；已有列就跳过。"""
        columns = {item["name"] for item in self._conn.execute("PRAGMA table_info(work_items)")}
        if "deleted_at" not in columns:
            self._conn.execute(
                "ALTER TABLE work_items ADD COLUMN deleted_at TEXT NOT NULL DEFAULT ''"
            )

    def _migrate_iteration_description(self) -> None:
        """给旧库补上 iterations.description（备注）；已有列就跳过。"""
        columns = {item["name"] for item in self._conn.execute("PRAGMA table_info(iterations)")}
        if "description" not in columns:
            self._conn.execute(
                "ALTER TABLE iterations ADD COLUMN description TEXT NOT NULL DEFAULT ''"
            )

    # ── 工单类型 ────────────────────────────────────────────

    @_synchronized
    def list_item_types(self) -> List[ItemType]:
        """全部工单类型，按显示顺序。内置的需求、缺陷排在最前面。"""
        rows = self._conn.execute("SELECT * FROM item_types ORDER BY position, rowid")
        return [_type_from(row) for row in rows]

    @_synchronized
    def get_item_type(self, key: str) -> ItemType:
        row = self._conn.execute("SELECT * FROM item_types WHERE key = ?", (key,)).fetchone()
        if row is None:
            raise NotFoundError("工单类型不存在或已被删除")
        return _type_from(row)

    @_synchronized
    def create_item_type(
        self,
        name,
        prefix="",
        detail_title="",
        extra_title="",
        color="",
    ) -> ItemType:
        """新建一个工单类型。prefix 留空时按名称自动挑一个没被占用的前缀；
        color 留空时从色板里挑一个还没被别的类型用过的颜色。"""
        fields: Dict[str, object] = {
            "name": name,
            "prefix": prefix,
            "detail_title": detail_title,
            "extra_title": extra_title,
            "color": color,
        }
        _validate_item_type(fields)
        fields["prefix"] = fields["prefix"] or self._free_prefix(fields["name"])
        self._check_prefix_free(fields["prefix"])
        fields["color"] = fields["color"] or self._free_type_color()
        key = "c" + uuid.uuid4().hex[:10]
        position = self._conn.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM item_types"
        ).fetchone()[0]
        try:
            self._conn.execute(
                "INSERT INTO item_types (key, name, prefix, detail_title, extra_title, color, builtin, position) "
                "VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
                (
                    key,
                    fields["name"],
                    fields["prefix"],
                    fields["detail_title"],
                    fields["extra_title"],
                    fields["color"],
                    position,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise DuplicateNameError(f"工单类型「{fields['name']}」已经存在") from exc
        return self.get_item_type(key)

    @_synchronized
    def update_item_type(self, key: str, **fields) -> ItemType:
        """修改工单类型；只传入要改的字段。已经建好的工单会跟着用新名字和新前缀。"""
        self._check_fields("工单类型", fields, _TYPE_FIELDS)
        _validate_item_type(fields)
        current = self.get_item_type(key)
        if "prefix" in fields:
            if not fields["prefix"]:
                raise ValidationError("编号前缀不能为空", field="prefix")
            self._check_prefix_free(fields["prefix"], ignore=key)
        changes = {
            field: value for field, value in fields.items() if value != getattr(current, field)
        }
        self._apply("item_types", key, "工单类型", changes, touch=False, key="key")
        return self.get_item_type(key)

    @_synchronized
    def delete_item_type(self, key: str) -> None:
        """删除一个自定义类型。内置类型、还有工单的类型、最后一个类型都不能删。"""
        item_type = self.get_item_type(key)
        if item_type.builtin:
            raise ValidationError(f"「{item_type.name}」是内置类型，不能删除", field="key")
        count = self._conn.execute(
            "SELECT COUNT(*) FROM work_items WHERE type = ?", (key,)
        ).fetchone()[0]
        if count:
            raise ValidationError(
                f"「{item_type.name}」下还有 {count} 条工单，先处理掉它们再删除这个类型", field="key"
            )
        if len(self.list_item_types()) <= 1:
            raise ValidationError("至少要保留一个工单类型", field="key")
        self._delete("item_types", key, "工单类型", key="key")

    # ── 项目状态配置 ─────────────────────────────────────────

    @_synchronized
    def list_project_statuses(self, project_id: str) -> List[StatusDef]:
        """项目里的全部状态，按配置顺序；项目不存在时抛 NotFoundError。"""
        if not self._exists("projects", project_id):
            raise NotFoundError("项目不存在或已被删除")
        return self._statuses_of(project_id)

    def _statuses_of(self, project_id: str) -> List[StatusDef]:
        rows = self._conn.execute(
            "SELECT * FROM project_statuses WHERE project_id = ? ORDER BY position, rowid",
            (project_id,),
        )
        return [_status_from(row) for row in rows]

    @_synchronized
    def get_project_status(self, project_id: str, key: str) -> StatusDef:
        row = self._conn.execute(
            "SELECT * FROM project_statuses WHERE project_id = ? AND key = ?",
            (project_id, key),
        ).fetchone()
        if row is None:
            raise NotFoundError("状态不存在或已被删除")
        return _status_from(row)

    @_synchronized
    def create_project_status(self, project_id: str, label, role="todo") -> StatusDef:
        """给项目加一个自定义状态；名称不能与已有状态重复。"""
        if not self._exists("projects", project_id):
            raise NotFoundError("项目不存在或已被删除")
        fields: Dict[str, object] = {"label": label, "role": role}
        _validate_status(fields)
        self._check_status_name_free(project_id, fields["label"])
        key = "s" + uuid.uuid4().hex[:10]
        position = self._conn.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM project_statuses WHERE project_id = ?",
            (project_id,),
        ).fetchone()[0]
        now = _now()
        self._conn.execute(
            "INSERT INTO project_statuses "
            "(project_id, key, label, role, position, builtin, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
            (project_id, key, fields["label"], fields["role"], position, now, now),
        )
        return self.get_project_status(project_id, key)

    @_synchronized
    def update_project_status(self, project_id: str, key: str, **fields) -> StatusDef:
        """改名或改类别（内置状态只能改名）；内容没变不动 updated_at。"""
        self._check_fields("项目状态", fields, _STATUS_FIELDS)
        _validate_status(fields)
        current = self.get_project_status(project_id, key)
        if "label" in fields:
            self._check_status_name_free(project_id, fields["label"], ignore=key)
        if "role" in fields and fields["role"] != current.role:
            if current.builtin:
                raise ValidationError("内置状态的类别不能改", field="role")
            same = [s for s in self._statuses_of(project_id) if s.role == current.role]
            if len(same) <= 1:
                raise ValidationError(
                    f"「{current.role_label}」类别至少要保留一个状态",
                    field="role",
                )
        changes = {
            field: value for field, value in fields.items() if value != getattr(current, field)
        }
        if changes:
            sets = ", ".join(f"{field} = ?" for field in changes)
            self._conn.execute(
                f"UPDATE project_statuses SET {sets}, updated_at = ? "
                "WHERE project_id = ? AND key = ?",
                [*changes.values(), _now(), project_id, key],
            )
        return self.get_project_status(project_id, key)

    @_synchronized
    def delete_project_status(self, project_id: str, key: str) -> None:
        """删除一个自定义状态；内置状态、名下有工单的、同类最后一个都不能删。"""
        status = self.get_project_status(project_id, key)
        if status.builtin:
            raise ValidationError(f"「{status.label}」是内置状态，不能删除", field="key")
        count = self._conn.execute(
            "SELECT COUNT(*) FROM work_items WHERE project_id = ? AND status = ?",
            (project_id, key),
        ).fetchone()[0]
        if count:
            raise ValidationError(
                f"「{status.label}」下还有 {count} 条工单，先改掉它们的状态再删除", field="key"
            )
        same = [s for s in self._statuses_of(project_id) if s.role == status.role]
        if len(same) <= 1:
            raise ValidationError(
                f"「{status.role_label}」类别至少要保留一个状态", field="key"
            )
        self._conn.execute(
            "DELETE FROM project_statuses WHERE project_id = ? AND key = ?", (project_id, key)
        )

    @_synchronized
    def reorder_project_statuses(self, project_id: str, keys) -> List[StatusDef]:
        """按给定的 key 顺序重排全部状态；必须恰好是项目里现有的全部状态。"""
        if not self._exists("projects", project_id):
            raise NotFoundError("项目不存在或已被删除")
        existing = self._statuses_of(project_id)
        if not isinstance(keys, (list, tuple)):
            raise ValidationError("状态顺序格式不正确", field="keys")
        wanted = [_clean(key) for key in keys]
        current_keys = [status.key for status in existing]
        if len(wanted) != len(current_keys) or set(wanted) != set(current_keys):
            raise ValidationError("状态顺序必须包含全部现有状态", field="keys")
        for position, key in enumerate(wanted):
            self._conn.execute(
                "UPDATE project_statuses SET position = ?, updated_at = ? "
                "WHERE project_id = ? AND key = ?",
                (position, _now(), project_id, key),
            )
        return self._statuses_of(project_id)

    def _check_status_name_free(self, project_id: str, label: str, ignore: str = "") -> None:
        row = self._conn.execute(
            "SELECT 1 FROM project_statuses WHERE project_id = ? AND label = ? AND key != ?",
            (project_id, label, ignore),
        ).fetchone()
        if row is not None:
            raise DuplicateNameError(f"状态名称已存在：{label}", field="label")

    def _check_status(self, project_id: str, value, allow_empty: bool = False) -> str:
        """校验状态 key 必须存在于项目配置；空串取第一个“待开始”类别的状态。"""
        text = _clean(value)
        statuses = self._statuses_of(project_id)
        if not text:
            if allow_empty:
                return ""
            todo = [status for status in statuses if status.role == "todo"]
            if todo:
                return todo[0].key
            raise ValidationError("项目还没有配置工单状态", field="status")
        if text not in {status.key for status in statuses}:
            raise ValidationError(f"无效的工单状态：{text!r}", field="status")
        return text

    def _seed_statuses_for(self, project_id: str) -> None:
        """给一个项目灌入四个内置默认状态；已经有状态（比如改过名的旧项目）时跳过。"""
        exists = self._conn.execute(
            "SELECT 1 FROM project_statuses WHERE project_id = ? LIMIT 1", (project_id,)
        ).fetchone()
        if exists is not None:
            return
        now = _now()
        for position, (key, label) in enumerate(_DEFAULT_STATUSES):
            self._conn.execute(
                "INSERT OR IGNORE INTO project_statuses "
                "(project_id, key, label, role, position, builtin, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
                (project_id, key, label, key, position, now, now),
            )

    def _seed_project_statuses(self) -> None:
        """给存量项目（旧库）补上默认状态配置；新项目创建时已经灌过。"""
        rows = self._conn.execute("SELECT id FROM projects").fetchall()
        for row in rows:
            self._seed_statuses_for(row["id"])

    def _migrate_project_prompt_path(self) -> None:
        """旧库的 projects 表没有 prompt_path 列时补上；新库建表时已包含。"""
        columns = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(projects)").fetchall()
        }
        if "prompt_path" not in columns:
            self._conn.execute(
                "ALTER TABLE projects ADD COLUMN prompt_path TEXT NOT NULL DEFAULT ''"
            )

    def _seed_project_paths(self) -> None:
        """给存量项目补一条 project_paths：把旧的单 path 变成列表里的第一条，数据不丢。"""
        rows = self._conn.execute("SELECT id, path FROM projects").fetchall()
        for row in rows:
            path = (row["path"] or "").strip()
            if not path:
                continue
            exists = self._conn.execute(
                "SELECT 1 FROM project_paths WHERE project_id = ? LIMIT 1", (row["id"],)
            ).fetchone()
            if exists is not None:
                continue
            now = _now()
            self._conn.execute(
                "INSERT INTO project_paths (id, project_id, path, position, created_at, updated_at) "
                "VALUES (?, ?, ?, 0, ?, ?)",
                (uuid.uuid4().hex, row["id"], path, now, now),
            )

    # ── 工单 ────────────────────────────────────────────────

    @_synchronized
    def create_work_item(
        self,
        project_id: str,
        title,
        description="",
        outcome="",
        status="todo",
        priority="medium",
        start_at="",
        end_at="",
        type=DEFAULT_TYPE_KEY,
        iteration_id="",
        parent_id="",
        source: Optional[dict] = None,
        spec_phase: str = DEFAULT_SPEC_PHASE,
    ) -> WorkItem:
        """新建一条工单：type 是 item_types 里的键（需求 / 缺陷 / 自定义类型）。

        传入 source（来自 bridge 的禅道来源信息）时，工单与来源记录在同一个显式事务里
        写入，任一失败整体回滚，保证不会留下没有来源的半成品同步工单。
        spec_phase 是 Spec 当前阶段，默认 requirements（新建工单走完整 Spec 流程）。
        """
        fields: Dict[str, object] = {
            "title": title,
            "description": description,
            "outcome": outcome,
            "status": status,
            "priority": priority,
            "start_at": start_at,
            "end_at": end_at,
        }
        _validate_item(fields)
        _check_date_order(fields["start_at"], fields["end_at"])
        type_key = _clean(type) or DEFAULT_TYPE_KEY
        self._check_type(type_key)
        if not self._exists("projects", project_id):
            raise NotFoundError("项目不存在或已被删除")
        fields["status"] = self._check_status(project_id, fields["status"])
        iteration_value = _clean(iteration_id)
        parent_value = _clean(parent_id)
        self._check_planning_refs(project_id, iteration_value, parent_value)
        spec_phase_value = _clean(spec_phase) or DEFAULT_SPEC_PHASE
        if spec_phase_value not in SPEC_PHASES:
            raise ValidationError("Spec 阶段不合法", field="spec_phase")
        item_id = uuid.uuid4().hex
        now = _now()
        # 编号在“项目 + 类型”内取 MAX(number) + 1，由单条语句完成，天然原子
        insert_item = (
            "INSERT INTO work_items "
            "(id, project_id, type, number, title, description, outcome, status, priority, "
            "start_at, end_at, created_at, updated_at, iteration_id, parent_id, spec_phase) "
            "VALUES (?, ?, ?, (SELECT COALESCE(MAX(number), 0) + 1 FROM work_items "
            "WHERE project_id = ? AND type = ?), ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        )
        item_params = (
            item_id,
            project_id,
            type_key,
            project_id,
            type_key,
            fields["title"],
            fields["description"],
            fields["outcome"],
            fields["status"],
            fields["priority"],
            fields["start_at"],
            fields["end_at"],
            now,
            now,
            iteration_value,
            parent_value,
            spec_phase_value,
        )
        if source is None:
            self._conn.execute(insert_item, item_params)
            return self.get_work_item(item_id)

        # 带禅道来源：插工单 + 插来源放进同一个显式事务，任一失败整体回滚
        link = _zentao_link_fields(source)
        try:
            self._conn.execute("BEGIN IMMEDIATE")
            self._conn.execute(insert_item, item_params)
            self._conn.execute(
                "INSERT OR REPLACE INTO zentao_links "
                "(item_id, project_id, zt_project_id, zt_project_name, object_type, "
                "object_id, object_title, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    item_id,
                    project_id,
                    link["zt_project_id"],
                    link["zt_project_name"],
                    link["object_type"],
                    link["object_id"],
                    link["object_title"],
                    now,
                ),
            )
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        return self.get_work_item(item_id)

    def _check_planning_refs(self, project_id: str, iteration_id: str, parent_id: str, item_id: str = "") -> None:
        """校验迭代归属与父工单：都必须在同一项目里；父工单不能是自己或自己的后代。"""
        if iteration_id:
            row = self._conn.execute(
                "SELECT project_id FROM iterations WHERE id = ?", (iteration_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError("迭代不存在或已被删除")
            if row["project_id"] != project_id:
                raise ValidationError("迭代不在同一个项目里", field="iteration_id")
        if parent_id:
            row = self._conn.execute(
                "SELECT project_id FROM work_items WHERE id = ?", (parent_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError("父工单不存在或已被删除")
            if row["project_id"] != project_id:
                raise ValidationError("父工单不在同一个项目里", field="parent_id")
            if item_id and parent_id == item_id:
                raise ValidationError("工单不能作为自己的父级", field="parent_id")
            if item_id:
                seen = {parent_id}
                cursor = parent_id
                while cursor:
                    nxt = self._conn.execute(
                        "SELECT parent_id FROM work_items WHERE id = ?", (cursor,)
                    ).fetchone()
                    cursor = nxt["parent_id"] if nxt else ""
                    if cursor and cursor in seen:
                        break
                    if cursor:
                        seen.add(cursor)
                    if cursor == item_id:
                        raise ValidationError("父子层级不能形成环", field="parent_id")

    @_synchronized
    def get_work_item(self, item_id: str) -> WorkItem:
        row = self._conn.execute(_ITEM_SELECT + " WHERE w.id = ?", (item_id,)).fetchone()
        if row is None:
            raise NotFoundError("工单不存在或已被删除")
        return _item_from(row)

    @_synchronized
    def list_work_items(
        self,
        project_id: str,
        status: Optional[str] = None,
        priority: Optional[str] = None,
        keyword: Optional[str] = None,
        type: Optional[str] = None,
        iteration_id: Optional[str] = None,
    ) -> List[WorkItem]:
        """按默认顺序（状态 → 优先级 → 编号）列出工单，可按状态、优先级、关键字、类型与迭代过滤。

        status / priority / type 为 None 或 "all" 表示不过滤；keyword 匹配标题 / 描述 / 第二段正文；
        iteration_id 为 None 表示不过滤，空串表示只要没有归属迭代的工单。
        """
        clauses = ["w.project_id = ?", "w.deleted_at = ''"]
        params: List[object] = [project_id]
        if iteration_id is not None:
            if iteration_id == "":
                clauses.append("w.iteration_id = ''")
            else:
                clauses.append("w.iteration_id = ?")
                params.append(iteration_id)
        if status and status != "all":
            status = self._check_status(project_id, status)
            clauses.append("w.status = ?")
            params.append(status)
        if priority and priority != "all":
            _check_choice(priority, PRIORITIES, "优先级")
            clauses.append("w.priority = ?")
            params.append(priority)
        if type and type != "all":
            self._check_type(type)
            clauses.append("w.type = ?")
            params.append(type)
        text = _clean(keyword)
        if text:
            pattern = _like_pattern(text)
            clauses.append(
                r"(w.title LIKE ? ESCAPE '\' OR w.description LIKE ? ESCAPE '\' "
                r"OR w.outcome LIKE ? ESCAPE '\')"
            )
            params += [pattern, pattern, pattern]
        rows = self._conn.execute(
            _ITEM_SELECT + " WHERE " + " AND ".join(clauses) + " ORDER BY " + _ITEM_ORDER,
            params,
        )
        return [_item_from(row) for row in rows]

    @_synchronized
    def update_work_item(self, item_id: str, **fields) -> WorkItem:
        """修改工单；只传入要改的字段（不含 type）。内容没有变化时不会更新 updated_at。

        状态 / 优先级 / 两段正文的变更会追加进活动流（只追加，不提供编辑删除）。
        """
        self._check_fields("工单", fields, _ITEM_FIELDS)
        _validate_item(fields)
        if "spec_phase" in fields:
            phase = _clean(fields["spec_phase"])
            if phase not in SPEC_PHASES:
                raise ValidationError("Spec 阶段不合法", field="spec_phase")
            fields["spec_phase"] = phase
        current = self.get_work_item(item_id)
        if "status" in fields:
            fields["status"] = self._check_status(current.project_id, fields["status"])
        if "iteration_id" in fields or "parent_id" in fields:
            self._check_planning_refs(
                current.project_id,
                _clean(fields.get("iteration_id", current.iteration_id)),
                _clean(fields.get("parent_id", current.parent_id)),
                item_id,
            )
        changes = {
            key: value for key, value in fields.items() if value != getattr(current, key)
        }
        # 先后关系要按改完之后的两个日期来比：这次可能只改了其中一个
        _check_date_order(
            changes.get("start_at", current.start_at), changes.get("end_at", current.end_at)
        )
        self._apply("work_items", item_id, "工单", changes)
        self._record_activities(item_id, changes, current)
        return self.get_work_item(item_id)

    @_synchronized
    def delete_work_item(self, item_id: str) -> None:
        """把工单移入回收站（软删除）：只打 deleted_at 标记，不动关联数据，之后可恢复。"""
        item = self.get_work_item(item_id)
        if item.deleted_at:
            raise NotFoundError("工单不存在或已被删除")
        now = _now()
        self._conn.execute(
            "UPDATE work_items SET deleted_at = ?, updated_at = ? WHERE id = ?",
            (now, now, item_id),
        )

    # ── Spec 分阶段 ──────────────────────────────────────────

    @staticmethod
    def _spec_phase_json(row) -> Dict[str, object]:
        return {
            "id": row["id"],
            "item_id": row["item_id"],
            "phase": row["phase"],
            "content": row["content"],
            "status": row["status"],
            "approved_at": row["approved_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @_synchronized
    def get_spec_phases(self, item_id: str) -> List[Dict[str, object]]:
        """取一条工单的所有 Spec 阶段文档（requirements / design / plan），按阶段顺序。"""
        rows = self._conn.execute(
            "SELECT * FROM spec_phases WHERE item_id = ? "
            "ORDER BY CASE phase WHEN 'requirements' THEN 0 WHEN 'design' THEN 1 "
            "WHEN 'plan' THEN 2 ELSE 3 END",
            (item_id,),
        ).fetchall()
        return [self._spec_phase_json(row) for row in rows]

    @_synchronized
    def save_spec_phase(self, item_id: str, phase: str, content: str) -> Dict[str, object]:
        """保存或更新一条阶段文档正文；phase 必须是 requirements / design / plan 之一。"""
        if phase not in ("requirements", "design", "plan"):
            raise ValidationError("阶段只能是 requirements / design / plan", field="phase")
        item = self.get_work_item(item_id)  # 校验工单存在
        now = _now()
        existing = self._conn.execute(
            "SELECT id FROM spec_phases WHERE item_id = ? AND phase = ?", (item_id, phase)
        ).fetchone()
        if existing:
            self._conn.execute(
                "UPDATE spec_phases SET content = ?, updated_at = ? WHERE id = ?",
                (content, now, existing["id"]),
            )
            row_id = existing["id"]
        else:
            row_id = uuid.uuid4().hex
            self._conn.execute(
                "INSERT INTO spec_phases (id, item_id, phase, content, status, approved_at, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, 'draft', '', ?, ?)",
                (row_id, item_id, phase, content, now, now),
            )
        row = self._conn.execute(
            "SELECT * FROM spec_phases WHERE id = ?", (row_id,)
        ).fetchone()
        return self._spec_phase_json(row)

    @_synchronized
    def approve_spec_phase(self, item_id: str, phase: str) -> WorkItem:
        """批准一个阶段并自动推进 spec_phase 到下一阶段。

        批准 requirements → 推进到 design；批准 design → 推进到 plan；
        批准 plan → 推进到 execution（解锁开始开发）。
        """
        if phase not in ("requirements", "design", "plan"):
            raise ValidationError("只能批准 requirements / design / plan 阶段", field="phase")
        item = self.get_work_item(item_id)
        now = _now()
        row = self._conn.execute(
            "SELECT * FROM spec_phases WHERE item_id = ? AND phase = ?", (item_id, phase)
        ).fetchone()
        if row is None:
            raise NotFoundError("该阶段文档还不存在，请先保存")
        if row["status"] == "approved":
            raise ValidationError("该阶段已批准")
        self._conn.execute(
            "UPDATE spec_phases SET status = 'approved', approved_at = ?, updated_at = ? WHERE id = ?",
            (now, now, row["id"]),
        )
        next_phase = {"requirements": "design", "design": "plan", "plan": "execution"}[phase]
        self._conn.execute(
            "UPDATE work_items SET spec_phase = ?, updated_at = ? WHERE id = ?",
            (next_phase, now, item_id),
        )
        return self.get_work_item(item_id)

    @_synchronized
    def set_spec_phase(self, item_id: str, phase: str) -> WorkItem:
        """直接设置工单的 Spec 阶段（用于切换 Spec 模式 / 快速模式）。"""
        if phase not in SPEC_PHASES:
            raise ValidationError("Spec 阶段不合法", field="spec_phase")
        self._conn.execute(
            "UPDATE work_items SET spec_phase = ?, updated_at = ? WHERE id = ?",
            (phase, _now(), item_id),
        )
        return self.get_work_item(item_id)

    @_synchronized
    def list_deleted_work_items(self, project_id: str) -> List[WorkItem]:
        """项目回收站里的工单，按删除时间倒序（同一时刻再按编号）。"""
        rows = self._conn.execute(
            _ITEM_SELECT + " WHERE w.project_id = ? AND w.deleted_at != '' "
            "ORDER BY w.deleted_at DESC, w.number",
            (project_id,),
        )
        return [_item_from(row) for row in rows]

    @_synchronized
    def restore_work_item(self, item_id: str) -> WorkItem:
        """从回收站恢复一条工单：清掉 deleted_at 标记，让它重新出现在工单列表里。"""
        item = self.get_work_item(item_id)
        if not item.deleted_at:
            raise ValidationError("这条工单不在回收站里")
        self._conn.execute(
            "UPDATE work_items SET deleted_at = '', updated_at = ? WHERE id = ?",
            (_now(), item_id),
        )
        return self.get_work_item(item_id)

    @_synchronized
    def purge_work_item(self, item_id: str) -> None:
        """彻底删除工单（物理删除）：子工单保留、父级引用清空，外键级联清掉关系与运行记录。"""
        self._conn.execute(
            "UPDATE work_items SET parent_id = '' WHERE parent_id = ?", (item_id,)
        )
        self._delete("work_items", item_id, "工单")

    @_synchronized
    def item_stats(self, project_id: str, type: Optional[str] = None) -> Dict[str, int]:
        """项目里各状态的工单数量（没有的状态计 0）；type 用来只统计某一种类型。"""
        where = "project_id = ? AND deleted_at = ''"
        params: List[object] = [project_id]
        if type and type != "all":
            self._check_type(type)
            where += " AND type = ?"
            params.append(type)
        counts = dict.fromkeys([status.key for status in self._statuses_of(project_id)], 0)
        rows = self._conn.execute(
            f"SELECT status, COUNT(*) AS n FROM work_items WHERE {where} GROUP BY status",
            params,
        )
        for row in rows:
            counts[row["status"]] = row["n"]
        return counts

    @_synchronized
    def type_counts(self, project_id: str) -> Dict[str, int]:
        """项目里每种类型各有多少条工单（不按状态筛选），没有的类型计 0。"""
        counts = {item_type.key: 0 for item_type in self.list_item_types()}
        rows = self._conn.execute(
            "SELECT type, COUNT(*) AS n FROM work_items WHERE project_id = ? AND deleted_at = '' GROUP BY type",
            (project_id,),
        )
        for row in rows:
            counts[row["type"]] = row["n"]
        return counts

    # ── 迭代（P1-R01） ──────────────────────────────────────

    @_synchronized
    def create_iteration(self, project_id, name, kind="iteration", start_at="", end_at="", description="") -> Iteration:
        """在项目下新建一个时间盒；名称在项目内唯一。"""
        fields: Dict[str, object] = {
            "name": name, "kind": kind, "start_at": start_at, "end_at": end_at, "description": description,
        }
        _validate_iteration(fields)
        _check_date_order(fields["start_at"], fields["end_at"])
        if not self._exists("projects", project_id):
            raise NotFoundError("项目不存在或已被删除")
        row = self._conn.execute(
            "SELECT 1 FROM iterations WHERE project_id = ? AND name = ?", (project_id, fields["name"])
        ).fetchone()
        if row is not None:
            raise DuplicateNameError(f"迭代名称已存在：{fields['name']}")
        iteration_id = uuid.uuid4().hex
        now = _now()
        self._conn.execute(
            "INSERT INTO iterations (id, project_id, name, kind, start_at, end_at, description, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (iteration_id, project_id, fields["name"], fields["kind"], fields["start_at"], fields["end_at"],
             fields["description"], now, now),
        )
        return self.get_iteration(iteration_id)

    @_synchronized
    def get_iteration(self, iteration_id: str) -> Iteration:
        row = self._conn.execute("SELECT * FROM iterations WHERE id = ?", (iteration_id,)).fetchone()
        if row is None:
            raise NotFoundError("迭代不存在或已被删除")
        return _iteration_from(row)

    @_synchronized
    def list_iterations(self, project_id: str) -> List[Iteration]:
        rows = self._conn.execute(
            "SELECT * FROM iterations WHERE project_id = ? ORDER BY start_at, name", (project_id,)
        )
        return [_iteration_from(row) for row in rows]

    @_synchronized
    def update_iteration(self, iteration_id: str, **fields) -> Iteration:
        self._check_fields("迭代", fields, ("name", "kind", "start_at", "end_at", "description"))
        _validate_iteration(fields)
        current = self.get_iteration(iteration_id)
        changes = {key: value for key, value in fields.items() if value != getattr(current, key)}
        _check_date_order(
            changes.get("start_at", current.start_at), changes.get("end_at", current.end_at)
        )
        if "name" in changes:
            row = self._conn.execute(
                "SELECT 1 FROM iterations WHERE project_id = ? AND name = ? AND id != ?",
                (current.project_id, changes["name"], iteration_id),
            ).fetchone()
            if row is not None:
                raise DuplicateNameError(f"迭代名称已存在：{changes['name']}")
        self._apply("iterations", iteration_id, "迭代", changes)
        return self.get_iteration(iteration_id)

    @_synchronized
    def delete_iteration(self, iteration_id: str) -> None:
        """删除时间盒；所属工单保留，只把归属清空。"""
        iteration = self.get_iteration(iteration_id)
        self._conn.execute(
            "UPDATE work_items SET iteration_id = '' WHERE iteration_id = ?", (iteration.id,)
        )
        self._delete("iterations", iteration_id, "迭代")

    # ── 工单关系（P1-R03） ──────────────────────────────────

    @_synchronized
    def create_item_link(self, project_id, from_item_id, to_item_id, relation="blocks") -> ItemLink:
        """在同项目两条工单之间建立关系；写入前做环检测。"""
        fields: Dict[str, object] = {"relation": relation}
        _validate_link(fields)
        for label, item_id in (("起始工单", from_item_id), ("目标工单", to_item_id)):
            row = self._conn.execute(
                "SELECT project_id FROM work_items WHERE id = ?", (item_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"{label}不存在或已被删除")
            if row["project_id"] != project_id:
                raise ValidationError(f"{label}不在同一个项目里", field="from_item_id")
        if from_item_id == to_item_id:
            raise ValidationError("工单不能依赖自己", field="to_item_id")
        existing = self._conn.execute(
            "SELECT 1 FROM item_links WHERE project_id = ? AND from_item_id = ? AND to_item_id = ? AND relation = ?",
            (project_id, from_item_id, to_item_id, fields["relation"]),
        ).fetchone()
        if existing is not None:
            return _link_from(
                self._conn.execute(
                    _LINK_SELECT + " WHERE l.from_item_id = ? AND l.to_item_id = ? AND l.relation = ?",
                    (from_item_id, to_item_id, fields["relation"]),
                ).fetchone()
            )
        cycle = self._find_link_cycle(project_id, from_item_id, to_item_id)
        if cycle:
            raise ValidationError(
                "该依赖会形成环：" + " → ".join(cycle), field="to_item_id"
            )
        link_id = uuid.uuid4().hex
        self._conn.execute(
            "INSERT INTO item_links (id, project_id, from_item_id, to_item_id, relation, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (link_id, project_id, from_item_id, to_item_id, fields["relation"], _now()),
        )
        return _link_from(
            self._conn.execute(_LINK_SELECT + " WHERE l.id = ?", (link_id,)).fetchone()
        )

    def _find_link_cycle(self, project_id: str, from_item_id: str, to_item_id: str) -> List[str]:
        """若加上 from→to 后会出现环，返回环上的工单编号列表（含首尾）；否则返回空。

        图是「relation 边」的有向图；只在 blocks / relates / duplicates 全部边上做可达性检查，
        避免 A 阻塞 B、B 关联 C、C 阻塞 A 这类混合环。
        """
        # BFS：从 to 出发沿已有边走，若能回到 from 就成环
        edges: Dict[str, List[str]] = {}
        for row in self._conn.execute(
            "SELECT from_item_id, to_item_id FROM item_links WHERE project_id = ?", (project_id,)
        ):
            edges.setdefault(row["from_item_id"], []).append(row["to_item_id"])
        # 临时把待写入的边也算上
        edges.setdefault(from_item_id, []).append(to_item_id)
        # 反向找路径 to → ... → from
        prev: Dict[str, Optional[str]] = {to_item_id: None}
        queue = [to_item_id]
        while queue:
            node = queue.pop(0)
            if node == from_item_id:
                break
            for nxt in edges.get(node, ()):
                if nxt not in prev:
                    prev[nxt] = node
                    queue.append(nxt)
        if from_item_id not in prev:
            return []
        # 回溯路径 from → ... → to，再接上 from 成环
        path = [from_item_id]
        node = from_item_id
        while node != to_item_id:
            node = prev[node]
            path.append(node)
        path.append(from_item_id)
        # 转成工单编号
        refs = []
        for item_id in path:
            row = self._conn.execute(
                "SELECT w.number, t.prefix FROM work_items w JOIN item_types t ON t.key = w.type "
                "WHERE w.id = ?",
                (item_id,),
            ).fetchone()
            refs.append(f"{row['prefix']}-{row['number']:03d}" if row else item_id)
        return refs

    @_synchronized
    def list_item_links(self, item_id: str) -> Dict[str, List[ItemLink]]:
        """返回工单的出向（outgoing）与入向（incoming）关系。"""
        out_rows = self._conn.execute(
            _LINK_SELECT + " WHERE l.from_item_id = ? ORDER BY l.created_at", (item_id,)
        )
        in_rows = self._conn.execute(
            _LINK_SELECT + " WHERE l.to_item_id = ? ORDER BY l.created_at", (item_id,)
        )
        return {
            "outgoing": [_link_from(row) for row in out_rows],
            "incoming": [_link_from(row) for row in in_rows],
        }

    @_synchronized
    def delete_item_link(self, link_id: str) -> None:
        self._delete("item_links", link_id, "工单关系")

    # ── 活动流（P1-R04） ────────────────────────────────────

    def _record_activities(self, item_id: str, changes: Dict[str, object], current) -> None:
        """把字段变更写进活动流（只追加）。before/after 取摘要。"""
        now = _now()
        for field_name in ACTIVITY_FIELDS:
            if field_name not in changes:
                continue
            before = str(getattr(current, field_name, "") or "")
            after = str(changes[field_name] or "")
            self._conn.execute(
                "INSERT INTO activities (id, item_id, field, before, after, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (uuid.uuid4().hex, item_id, field_name,
                 before[:_ACTIVITY_SNAPSHOT_MAX], after[:_ACTIVITY_SNAPSHOT_MAX], now),
            )

    @_synchronized
    def list_activities(self, item_id: str) -> List[Activity]:
        rows = self._conn.execute(
            "SELECT * FROM activities WHERE item_id = ? ORDER BY created_at DESC, rowid DESC",
            (item_id,),
        )
        return [_activity_from(row) for row in rows]

    # ── 测试用例 ────────────────────────────────────────────

    @_synchronized
    def create_test_case(
        self,
        project_id: str,
        title,
        precondition="",
        priority="medium",
        status="ready",
        steps=None,
    ) -> TestCase:
        """新建一条用例：编号在项目内自增，步骤整组写进去。

        用例必须落在某个计划里：写入后自动归入项目的「默认计划」（没有就创建一个），
        这样刚建好的用例就能直接在计划里执行。
        """
        fields: Dict[str, object] = {
            "title": title,
            "precondition": precondition,
            "priority": priority,
            "status": status,
        }
        _validate_test_case(fields)
        prepared = _normalize_steps(steps)
        if not self._exists("projects", project_id):
            raise NotFoundError("项目不存在或已被删除")
        case_id = uuid.uuid4().hex
        now = _now()
        self._conn.execute(
            "INSERT INTO test_cases (id, project_id, number, title, precondition, priority, status, "
            "created_at, updated_at) "
            "VALUES (?, ?, (SELECT COALESCE(MAX(number), 0) + 1 FROM test_cases WHERE project_id = ?), "
            "?, ?, ?, ?, ?, ?)",
            (
                case_id,
                project_id,
                project_id,
                fields["title"],
                fields["precondition"],
                fields["priority"],
                fields["status"],
                now,
                now,
            ),
        )
        self._write_steps(case_id, prepared)
        self._join_default_plan(project_id, case_id)
        return self.get_test_case(case_id)

    @_synchronized
    def get_test_case(self, case_id: str) -> TestCase:
        row = self._conn.execute("SELECT * FROM test_cases WHERE id = ?", (case_id,)).fetchone()
        if row is None:
            raise NotFoundError("测试用例不存在或已被删除")
        return _case_from(row, self._steps_of(case_id))

    @_synchronized
    def list_test_cases(
        self, project_id: str, status: Optional[str] = None, keyword: Optional[str] = None
    ) -> List[TestCase]:
        """按编号列出用例，可按状态过滤、按标题 / 前置条件 / 步骤文字搜索。"""
        clauses = ["c.project_id = ?"]
        params: List[object] = [project_id]
        if status and status != "all":
            _check_choice(status, TEST_CASE_STATUSES, "用例状态")
            clauses.append("c.status = ?")
            params.append(status)
        text = _clean(keyword)
        if text:
            pattern = _like_pattern(text)
            clauses.append(
                r"(c.title LIKE ? ESCAPE '\' OR c.precondition LIKE ? ESCAPE '\' "
                r"OR EXISTS (SELECT 1 FROM test_case_steps s WHERE s.case_id = c.id "
                r"AND (s.action LIKE ? ESCAPE '\' OR s.expected LIKE ? ESCAPE '\')))"
            )
            params += [pattern, pattern, pattern, pattern]
        rows = self._conn.execute(
            "SELECT c.* FROM test_cases c WHERE " + " AND ".join(clauses) + " ORDER BY c.number",
            params,
        ).fetchall()
        steps = self._steps_for([row["id"] for row in rows])
        return [_case_from(row, steps.get(row["id"], [])) for row in rows]

    @_synchronized
    def update_test_case(self, case_id: str, steps=None, **fields) -> TestCase:
        """修改用例；只传要改的字段。传了 steps（哪怕是空列表）就整组替换步骤。"""
        self._check_fields("测试用例", fields, _CASE_FIELDS)
        _validate_test_case(fields)
        prepared = None if steps is None else _normalize_steps(steps)
        current = self.get_test_case(case_id)
        changes = {
            key: value for key, value in fields.items() if value != getattr(current, key)
        }
        self._apply("test_cases", case_id, "测试用例", changes)
        if prepared is not None:
            self._write_steps(case_id, prepared)  # 内部会顺手更新 updated_at
        return self.get_test_case(case_id)

    @_synchronized
    def delete_test_case(self, case_id: str) -> None:
        """删除用例；步骤与它在各计划里的执行记录随外键级联删除。"""
        self._delete("test_cases", case_id, "测试用例")

    @_synchronized
    def test_case_counts(self, project_id: str) -> Dict[str, int]:
        """项目里各状态各有多少条用例（没有的状态计 0）。"""
        counts = dict.fromkeys(TEST_CASE_STATUSES, 0)
        rows = self._conn.execute(
            "SELECT status, COUNT(*) AS n FROM test_cases WHERE project_id = ? GROUP BY status",
            (project_id,),
        )
        for row in rows:
            counts[row["status"]] = row["n"]
        return counts

    # ── 测试计划与执行 ──────────────────────────────────────

    @_synchronized
    def create_test_plan(
        self,
        project_id: str,
        name,
        description="",
        status="pending",
        start_at="",
        end_at="",
        case_ids=None,
    ) -> TestPlan:
        """新建计划；case_ids 是这次要执行的用例（同一个项目里的），顺序即执行顺序。"""
        fields: Dict[str, object] = {
            "name": name,
            "description": description,
            "status": status,
            "start_at": start_at,
            "end_at": end_at,
        }
        _validate_test_plan(fields)
        _check_date_order(fields["start_at"], fields["end_at"])
        if not self._exists("projects", project_id):
            raise NotFoundError("项目不存在或已被删除")
        # 先校验用例，再插计划行：不然校验失败会留下一条没有用例的空计划
        wanted = self._check_plan_cases(project_id, case_ids)
        plan_id = uuid.uuid4().hex
        now = _now()
        try:
            self._conn.execute(
                "INSERT INTO test_plans (id, project_id, name, description, status, start_at, end_at, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    plan_id,
                    project_id,
                    fields["name"],
                    fields["description"],
                    fields["status"],
                    fields["start_at"],
                    fields["end_at"],
                    now,
                    now,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise DuplicateNameError(f"测试计划「{fields['name']}」已经存在") from exc
        if wanted:
            self._sync_plan_cases(plan_id, project_id, wanted)
        return self.get_test_plan(plan_id)

    @_synchronized
    def get_test_plan(self, plan_id: str) -> TestPlan:
        row = self._conn.execute(
            _PLAN_SELECT + " WHERE p.id = ? GROUP BY p.id", (plan_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("测试计划不存在或已被删除")
        return _plan_from(row)

    @_synchronized
    def list_test_plans(self, project_id: str) -> List[TestPlan]:
        """项目里的计划，新的排在前面，每条带执行统计。"""
        rows = self._conn.execute(
            _PLAN_SELECT + " WHERE p.project_id = ? GROUP BY p.id ORDER BY p.created_at DESC, p.rowid DESC",
            (project_id,),
        ).fetchall()
        return [_plan_from(row) for row in rows]

    @_synchronized
    def update_test_plan(self, plan_id: str, **fields) -> TestPlan:
        """修改计划；只传要改的字段。"""
        self._check_fields("测试计划", fields, _PLAN_FIELDS)
        _validate_test_plan(fields)
        current = self.get_test_plan(plan_id)
        changes = {
            key: value for key, value in fields.items() if value != getattr(current, key)
        }
        _check_date_order(
            changes.get("start_at", current.start_at), changes.get("end_at", current.end_at)
        )
        self._apply("test_plans", plan_id, "测试计划", changes)
        return self.get_test_plan(plan_id)

    @_synchronized
    def delete_test_plan(self, plan_id: str) -> None:
        """删除计划；它的执行记录随外键级联删除，用例本身不动。"""
        self._delete("test_plans", plan_id, "测试计划")

    @_synchronized
    def set_plan_cases(self, plan_id: str, case_ids) -> List[TestRun]:
        """整体替换计划里的用例；留下的用例保留原有执行结果。"""
        plan = self.get_test_plan(plan_id)
        self._sync_plan_cases(plan_id, plan.project_id, case_ids)
        return self.list_test_runs(plan_id)

    @_synchronized
    def list_test_runs(self, plan_id: str) -> List[TestRun]:
        """计划里的执行清单，按用例编号排序。"""
        if not self._exists("test_plans", plan_id):
            raise NotFoundError("测试计划不存在或已被删除")
        rows = self._conn.execute(
            _RUN_SELECT + " WHERE r.plan_id = ? ORDER BY c.number", (plan_id,)
        ).fetchall()
        return [_run_from(row) for row in rows]

    @_synchronized
    def get_test_run(self, plan_id: str, case_id: str) -> TestRun:
        row = self._conn.execute(
            _RUN_SELECT + " WHERE r.plan_id = ? AND r.case_id = ?", (plan_id, case_id)
        ).fetchone()
        if row is None:
            raise NotFoundError("这条用例不在当前计划里")
        return _run_from(row)

    @_synchronized
    def set_test_run(self, plan_id: str, case_id: str, result: str, note=None) -> TestRun:
        """记一次执行结果；note 传 None 表示保留原来的备注。"""
        _check_choice(result, TEST_RESULTS, "执行结果")
        current = self.get_test_run(plan_id, case_id)
        text = current.note if note is None else _clean(note)
        # 退回“未执行”时把执行时间一并清掉，免得界面上出现“未执行、但三分钟前执行的”这种矛盾
        executed_at = "" if result == "untested" else _now()
        self._conn.execute(
            "UPDATE test_runs SET result = ?, note = ?, executed_at = ? WHERE id = ?",
            (result, text, executed_at, current.id),
        )
        # 一有人开始执行，“未开始”的计划就该变成“进行中”；“已完成”交给人自己定
        if result != "untested":
            self._conn.execute(
                "UPDATE test_plans SET status = 'running', updated_at = ? "
                "WHERE id = ? AND status = 'pending'",
                (_now(), plan_id),
            )
        return self.get_test_run(plan_id, case_id)

    @_synchronized
    def link_run_bug(self, plan_id: str, case_id: str, item_id: str) -> TestRun:
        """把执行失败提的缺陷挂到这条执行记录上。"""
        if not self._exists("work_items", item_id):
            raise NotFoundError("工单不存在或已被删除")
        current = self.get_test_run(plan_id, case_id)
        self._conn.execute(
            "UPDATE test_runs SET bug_item_id = ? WHERE id = ?", (item_id, current.id)
        )
        return self.get_test_run(plan_id, case_id)

    @_synchronized
    def plan_progress(self, plan_id: str) -> Dict[str, int]:
        """计划的执行进度：各结果的数量，未执行的也计进去。"""
        plan = self.get_test_plan(plan_id)
        return {
            "total": plan.total,
            "passed": plan.passed,
            "failed": plan.failed,
            "blocked": plan.blocked,
            "skipped": plan.skipped,
            "untested": plan.untested,
            "executed": plan.executed,
        }

    # ── 项目资料 ────────────────────────────────────────────

    @_synchronized
    def create_project_file(self, project_id: str, path, vpath, note="", size=0) -> ProjectFile:
        """登记一份本机资料：一次性快照，只存路径引用，不复制文件内容。"""
        fields: Dict[str, object] = {
            "path": path, "vpath": vpath, "note": note, "size": size,
        }
        _validate_project_file(fields)
        if not self._exists("projects", project_id):
            raise NotFoundError("项目不存在或已被删除")
        self._check_file_unique(project_id, fields["path"], fields["vpath"])
        file_id = uuid.uuid4().hex
        now = _now()
        try:
            self._conn.execute(
                "INSERT INTO project_files (id, project_id, path, vpath, note, size, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    file_id, project_id, fields["path"], fields["vpath"],
                    fields["note"], fields["size"], now, now,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ValidationError("虚拟路径已被占用，请换个位置或名称", field="vpath") from exc
        self._ensure_folders(project_id, fields["vpath"])
        return self.get_project_file(file_id)

    @_synchronized
    def get_project_file(self, file_id: str) -> ProjectFile:
        row = self._conn.execute(
            "SELECT * FROM project_files WHERE id = ?", (file_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("项目资料不存在或已被删除")
        return _file_from(row)

    @_synchronized
    def list_project_files(
        self, project_id: str, keyword: Optional[str] = None
    ) -> List[ProjectFile]:
        """按虚拟路径排序列出资料，可按虚拟路径或备注筛选。"""
        clauses = ["project_id = ?"]
        params: List[object] = [project_id]
        text = _clean(keyword)
        if text:
            pattern = _like_pattern(text)
            clauses.append(
                r"(vpath LIKE ? ESCAPE '\' OR note LIKE ? ESCAPE '\')"
            )
            params += [pattern, pattern]
        rows = self._conn.execute(
            "SELECT * FROM project_files WHERE " + " AND ".join(clauses) + " ORDER BY vpath",
            params,
        ).fetchall()
        return [_file_from(row) for row in rows]

    @_synchronized
    def update_project_file(self, file_id: str, **fields) -> ProjectFile:
        """修改资料的虚拟路径或备注；真实 path 不可改（要换文件请删除后重加）。"""
        self._check_fields("项目资料", fields, _FILE_FIELDS)
        _validate_project_file(fields)
        current = self.get_project_file(file_id)
        if "vpath" in fields:
            self._check_file_unique(
                current.project_id, current.path, fields["vpath"], ignore_id=file_id
            )
        changes = {
            key: value for key, value in fields.items() if value != getattr(current, key)
        }
        if not changes:
            return current
        assignments = ", ".join(f"{key} = ?" for key in changes)
        params = list(changes.values()) + [_now(), file_id]
        try:
            cursor = self._conn.execute(
                f"UPDATE project_files SET {assignments}, updated_at = ? WHERE id = ?", params
            )
        except sqlite3.IntegrityError as exc:
            raise ValidationError("虚拟路径已被占用，请换个位置或名称", field="vpath") from exc
        if cursor.rowcount == 0:
            raise NotFoundError("项目资料不存在或已被删除")
        if "vpath" in changes:
            self._ensure_folders(current.project_id, changes["vpath"])
        return self.get_project_file(file_id)

    @_synchronized
    def relocate_project_file(self, file_id: str, path) -> ProjectFile:
        """原文件被移动后重新定位：只改真实 path，虚拟路径和其他信息不动。"""
        current = self.get_project_file(file_id)
        fields: Dict[str, object] = {"path": path}
        _validate_project_file(fields)
        if os.path.normcase(fields["path"]) != os.path.normcase(current.path):
            self._check_file_unique(
                current.project_id, fields["path"], current.vpath, ignore_id=file_id
            )
        try:
            cursor = self._conn.execute(
                "UPDATE project_files SET path = ?, updated_at = ? WHERE id = ?",
                (fields["path"], _now(), file_id),
            )
        except sqlite3.IntegrityError as exc:
            raise ValidationError("这份文件已经登记过了", field="path") from exc
        if cursor.rowcount == 0:
            raise NotFoundError("项目资料不存在或已被删除")
        return self.get_project_file(file_id)

    @_synchronized
    def delete_project_file(self, file_id: str) -> None:
        """移除一条登记记录，不碰本机原文件。"""
        self._delete("project_files", file_id, "项目资料")

    # ── 项目虚拟文件夹 ────────────────────────────────────────

    def _ensure_folders(self, project_id: str, vpath: str) -> None:
        """把资料 vpath 的父目录段补成虚拟文件夹行（大小写不敏感判重，已存在则跳过）。"""
        parts = vpath.split("/")[:-1]
        if not parts:
            return
        existing = {
            row["path"].casefold()
            for row in self._conn.execute(
                "SELECT path FROM project_folders WHERE project_id = ?", (project_id,)
            )
        }
        now = _now()
        prefix = ""
        for part in parts:
            prefix = f"{prefix}/{part}" if prefix else part
            if prefix.casefold() in existing:
                continue
            self._conn.execute(
                "INSERT INTO project_folders (id, project_id, path, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (uuid.uuid4().hex, project_id, prefix, now, now),
            )
            existing.add(prefix.casefold())

    @_synchronized
    def create_project_folder(self, project_id: str, path) -> ProjectFolder:
        """新建虚拟文件夹（可以是空文件夹）；祖先层级自动补齐。"""
        if not self._exists("projects", project_id):
            raise NotFoundError("项目不存在或已被删除")
        cleaned = _normalize_folder_path(path)
        rows = self._conn.execute(
            "SELECT path FROM project_folders WHERE project_id = ?", (project_id,)
        ).fetchall()
        for row in rows:
            if row["path"].casefold() == cleaned.casefold():
                raise ValidationError("虚拟文件夹已存在", field="path")
        self._ensure_folders(project_id, f"{cleaned}/_")
        row = self._conn.execute(
            "SELECT * FROM project_folders WHERE project_id = ? AND path = ?",
            (project_id, cleaned),
        ).fetchone()
        return _folder_from(row)

    @_synchronized
    def list_project_folders(
        self, project_id: str, keyword: Optional[str] = None
    ) -> List[ProjectFolder]:
        """按路径排序列出虚拟文件夹，可按路径筛选。"""
        clauses = ["project_id = ?"]
        params: List[object] = [project_id]
        text = _clean(keyword) if keyword is not None else ""
        if text:
            clauses.append("(path LIKE ? ESCAPE '\\')")
            params.append(_like_pattern(text))
        rows = self._conn.execute(
            "SELECT * FROM project_folders WHERE " + " AND ".join(clauses) + " ORDER BY path",
            params,
        ).fetchall()
        return [_folder_from(row) for row in rows]

    @_synchronized
    def delete_project_folder(self, folder_id: str) -> Dict[str, int]:
        """删除虚拟文件夹：连同子文件夹与其下的资料登记记录一起移除，不碰本机原文件。"""
        row = self._conn.execute(
            "SELECT * FROM project_folders WHERE id = ?", (folder_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("虚拟文件夹不存在或已被删除")
        project_id, path = row["project_id"], row["path"]
        pattern = _like_prefix_pattern(path)
        files = self._conn.execute(
            "DELETE FROM project_files WHERE project_id = ? AND vpath LIKE ? ESCAPE '\\'",
            (project_id, pattern),
        ).rowcount
        folders = self._conn.execute(
            "DELETE FROM project_folders WHERE project_id = ? AND (path = ? OR path LIKE ? ESCAPE '\\')",
            (project_id, path, pattern),
        ).rowcount
        return {"folders": folders, "files": files}

    @_synchronized
    def _check_file_unique(
        self, project_id: str, path: str, vpath: str, ignore_id: str = ""
    ) -> None:
        """Windows 路径大小写不敏感，判重在写入层按 normcase / casefold 做一遍。"""
        rows = self._conn.execute(
            "SELECT id, path, vpath FROM project_files WHERE project_id = ?", (project_id,)
        ).fetchall()
        for row in rows:
            if row["id"] == ignore_id:
                continue
            if os.path.normcase(row["path"]) == os.path.normcase(path):
                raise ValidationError("这份文件已经登记过了", field="path")
            if row["vpath"].casefold() == vpath.casefold():
                raise ValidationError("虚拟路径已被占用，请换个位置或名称", field="vpath")

    # ── 闭环：工单 ↔ 用例关联、验收命令、运行记录 ────────────

    @_synchronized
    def link_work_item_case(self, item_id: str, case_id: str) -> WorkItemCase:
        """把一条测试用例挂到工单上（双向可见）；重复关联幂等返回。"""
        if not case_id:
            raise ValidationError("请选择要关联的测试用例", field="case_id")
        item = self.get_work_item(item_id)
        row = self._conn.execute(
            "SELECT c.number, c.title, c.status, c.priority, c.project_id "
            "FROM test_cases c WHERE c.id = ?",
            (case_id,),
        ).fetchone()
        if row is None:
            raise NotFoundError("测试用例不存在或已被删除")
        if row["project_id"] != item.project_id:
            raise ValidationError("不能关联到其他项目的测试用例", field="case_id")
        self._conn.execute(
            "INSERT OR IGNORE INTO work_item_cases (item_id, case_id, created_at) VALUES (?, ?, ?)",
            (item_id, case_id, _now()),
        )
        return WorkItemCase(
            item_id=item_id,
            case_id=case_id,
            case_ref=f"TC-{row['number']:03d}",
            case_title=row["title"],
            case_status=row["status"],
            case_priority=row["priority"],
        )

    @_synchronized
    def unlink_work_item_case(self, item_id: str, case_id: str) -> None:
        """解除一条工单 ↔ 用例关联；不存在时静默返回（幂等）。"""
        self._conn.execute(
            "DELETE FROM work_item_cases WHERE item_id = ? AND case_id = ?",
            (item_id, case_id),
        )

    @_synchronized
    def list_work_item_cases(self, item_id: str) -> List[WorkItemCase]:
        """列出工单覆盖的用例摘要，按用例编号排序。"""
        rows = self._conn.execute(
            "SELECT l.item_id, l.case_id, l.created_at, "
            "c.number, c.title, c.status, c.priority "
            "FROM work_item_cases l JOIN test_cases c ON c.id = l.case_id "
            "WHERE l.item_id = ? ORDER BY c.number",
            (item_id,),
        ).fetchall()
        return [
            WorkItemCase(
                item_id=row["item_id"],
                case_id=row["case_id"],
                case_ref=f"TC-{row['number']:03d}",
                case_title=row["title"],
                case_status=row["status"],
                case_priority=row["priority"],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    @_synchronized
    def list_case_work_items(self, case_id: str) -> List[WorkItem]:
        """用例侧反向展示：哪些工单把它当作覆盖用例，按编号排序。"""
        rows = self._conn.execute(
            "SELECT l.item_id FROM work_item_cases l JOIN work_items w ON w.id = l.item_id "
            "WHERE l.case_id = ? AND w.deleted_at = '' ORDER BY l.created_at",
            (case_id,),
        ).fetchall()
        return [self.get_work_item(row["item_id"]) for row in rows]

    @_synchronized
    def link_work_item_file(self, item_id: str, file_id: str) -> None:
        """把一份项目资料挂到工单上作为参考文档；重复关联幂等。"""
        if not file_id:
            raise ValidationError("请选择要关联的参考文档", field="file_id")
        item = self.get_work_item(item_id)
        file = self.get_project_file(file_id)
        if file.project_id != item.project_id:
            raise ValidationError("不能关联到其他项目的资料", field="file_id")
        self._conn.execute(
            "INSERT OR IGNORE INTO work_item_files (item_id, file_id, created_at) VALUES (?, ?, ?)",
            (item_id, file_id, _now()),
        )

    @_synchronized
    def unlink_work_item_file(self, item_id: str, file_id: str) -> None:
        """解除一条工单 ↔ 参考文档关联；只解除关系，不动资料登记与本机文件。"""
        self._conn.execute(
            "DELETE FROM work_item_files WHERE item_id = ? AND file_id = ?",
            (item_id, file_id),
        )

    @_synchronized
    def list_work_item_files(self, item_id: str) -> List[ProjectFile]:
        """列出工单关联的参考文档（资料本体在项目级），按虚拟路径排序。"""
        rows = self._conn.execute(
            "SELECT f.* FROM work_item_files l JOIN project_files f ON f.id = l.file_id "
            "WHERE l.item_id = ? ORDER BY f.vpath",
            (item_id,),
        ).fetchall()
        return [_file_from(row) for row in rows]

    @_synchronized
    def find_project_file_by_path(self, project_id: str, path) -> Optional[ProjectFile]:
        """按本机路径找已登记的资料（大小写不敏感）；没登记过返回 None。"""
        cleaned = os.path.normcase(os.path.normpath(str(path)))
        rows = self._conn.execute(
            "SELECT * FROM project_files WHERE project_id = ?", (project_id,)
        ).fetchall()
        for row in rows:
            if os.path.normcase(os.path.normpath(row["path"])) == cleaned:
                return _file_from(row)
        return None

    @_synchronized
    def latest_case_run(self, case_id: str) -> Optional[TestRun]:
        """一条用例最近一次的执行结果（跨全部测试计划）；从没跑过返回 None。"""
        row = self._conn.execute(
            _RUN_SELECT + " WHERE r.case_id = ? ORDER BY r.executed_at DESC, r.rowid DESC LIMIT 1",
            (case_id,),
        ).fetchone()
        return _run_from(row) if row is not None else None

    @_synchronized
    def save_item_verification(self, item_id: str, **fields) -> ItemVerification:
        """保存工单的验收命令配置；命令留空即未配置。last_result / last_run_at 只由执行层回填。"""
        self._check_fields("验收命令", fields, _VERIFICATION_FIELDS)
        _validate_verification(fields)
        self.get_work_item(item_id)  # 不存在会抛 NotFoundError
        current = self._conn.execute(
            "SELECT * FROM item_verifications WHERE item_id = ?", (item_id,)
        ).fetchone()
        data = {
            "command": fields.get("command", current["command"] if current else ""),
            "runner": fields.get("runner", current["runner"] if current else ""),
            "last_result": fields.get("last_result", current["last_result"] if current else ""),
            "last_run_at": fields.get("last_run_at", current["last_run_at"] if current else ""),
            "auto_run": int(fields.get("auto_run", bool(current["auto_run"]) if current else False)),
        }
        if current is None:
            self._conn.execute(
                "INSERT INTO item_verifications (item_id, command, runner, last_result, last_run_at, auto_run) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    item_id, data["command"], data["runner"], data["last_result"],
                    data["last_run_at"], data["auto_run"],
                ),
            )
        else:
            self._conn.execute(
                "UPDATE item_verifications SET command = ?, runner = ?, last_result = ?, "
                "last_run_at = ?, auto_run = ? WHERE item_id = ?",
                (
                    data["command"], data["runner"], data["last_result"],
                    data["last_run_at"], data["auto_run"], item_id,
                ),
            )
        return self.get_item_verification(item_id)

    @_synchronized
    def get_item_verification(self, item_id: str) -> ItemVerification:
        """读工单的验收命令配置；没配置过时返回空记录（命令为空）。"""
        if not self._exists("work_items", item_id):
            raise NotFoundError("工单不存在或已被删除")
        row = self._conn.execute(
            "SELECT * FROM item_verifications WHERE item_id = ?", (item_id,)
        ).fetchone()
        if row is None:
            return ItemVerification(item_id=item_id)
        return _verification_from(row)

    @_synchronized
    def append_item_run(
        self, item_id: str, kind: str, snapshot: str = "", result: str = "",
        elapsed_ms: int = 0, trigger: str = "manual",
    ) -> ItemRun:
        """追加一条只读运行记录（交接包导出 / 验收执行）；记录只能增加，不能改。"""
        kind = _clean(kind)
        if kind not in ITEM_RUN_KINDS:
            raise ValidationError("未知的运行记录类型", field="kind")
        if not self._exists("work_items", item_id):
            raise NotFoundError("工单不存在或已被删除")
        result = _clean(result)
        if result not in VERIFICATION_RESULTS:
            raise ValidationError("未知的验收结果", field="result")
        if isinstance(elapsed_ms, bool) or not isinstance(elapsed_ms, int) or elapsed_ms < 0:
            raise ValidationError("耗时必须是非负整数", field="elapsed_ms")
        trigger = _clean(trigger) or "manual"
        if trigger not in ITEM_RUN_TRIGGERS:
            raise ValidationError("未知的运行触发方式", field="trigger")
        text = _clean(snapshot)
        if len(text) > _RUN_SNAPSHOT_MAX:
            text = text[:_RUN_SNAPSHOT_MAX]
        run_id = uuid.uuid4().hex
        now = _now()
        self._conn.execute(
            "INSERT INTO item_runs (id, item_id, kind, snapshot, result, elapsed_ms, created_at, trigger) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, item_id, kind, text, result, elapsed_ms, now, trigger),
        )
        return ItemRun(
            id=run_id,
            item_id=item_id,
            kind=kind,
            snapshot=text,
            result=result,
            elapsed_ms=elapsed_ms,
            created_at=now,
            trigger=trigger,
        )

    @_synchronized
    def list_item_runs(self, item_id: str, limit: int = 50) -> List[ItemRun]:
        """按时间倒序列出工单的运行记录，只读，不可编辑。"""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            limit = 50
        rows = self._conn.execute(
            "SELECT * FROM item_runs WHERE item_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (item_id, limit),
        ).fetchall()
        return [_run_from_row(row) for row in rows]

    # ── Todoist 链接 ────────────────────────────────────────

    @_synchronized
    def todoist_link(self, item_id: str) -> Optional[Dict[str, str]]:
        """这条工单推过 Todoist 没有；推过就带回任务 id 和当时的工单状态。"""
        row = self._conn.execute(
            "SELECT item_id, task_id, synced_at, synced_status FROM todoist_links WHERE item_id = ?",
            (item_id,),
        ).fetchone()
        return dict(row) if row else None

    @_synchronized
    def todoist_links(self, project_id: Optional[str] = None) -> Dict[str, Dict[str, str]]:
        """item_id → 链接信息。给了 project_id 就只取这个项目的（前端按项目显示标记用）。"""
        if project_id:
            rows = self._conn.execute(
                "SELECT l.item_id, l.task_id, l.synced_at, l.synced_status "
                "FROM todoist_links l JOIN work_items w ON w.id = l.item_id "
                "WHERE w.project_id = ? ORDER BY l.synced_at DESC",
                (project_id,),
            )
        else:
            rows = self._conn.execute(
                "SELECT item_id, task_id, synced_at, synced_status FROM todoist_links "
                "ORDER BY synced_at DESC"
            )
        return {row["item_id"]: dict(row) for row in rows}

    @_synchronized
    def save_todoist_link(self, item_id: str, task_id: str, status: str) -> None:
        """记下“这条工单就是那个 Todoist 任务”，顺带记推送时的工单状态。"""
        self._conn.execute(
            "INSERT OR REPLACE INTO todoist_links (item_id, task_id, synced_at, synced_status) "
            "VALUES (?, ?, ?, ?)",
            (item_id, str(task_id), _now(), status),
        )

    @_synchronized
    def drop_todoist_link(self, item_id: str) -> None:
        """Todoist 那边任务没了（404）时丢掉对应关系，下次推送会重新建。"""
        self._conn.execute("DELETE FROM todoist_links WHERE item_id = ?", (item_id,))

    # ── 禅道来源 ────────────────────────────────────────────

    @_synchronized
    def save_zentao_link(
        self,
        item_id: str,
        project_id: str,
        zt_project_id: str = "",
        zt_project_name: str = "",
        object_type: str = "",
        object_id: str = "",
        object_title: str = "",
    ) -> None:
        """记下“这条工单来自哪条禅道对象”；同一工单重复写覆盖旧值。"""
        self._conn.execute(
            "INSERT OR REPLACE INTO zentao_links "
            "(item_id, project_id, zt_project_id, zt_project_name, object_type, "
            "object_id, object_title, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                item_id,
                project_id,
                _clean(zt_project_id),
                _clean(zt_project_name),
                _clean(object_type),
                _clean(object_id),
                _clean(object_title),
                _now(),
            ),
        )

    @_synchronized
    def zentao_link(self, item_id: str) -> Optional[Dict[str, str]]:
        """这条工单的禅道来源；不是同步工单就返回 None。"""
        row = self._conn.execute(
            "SELECT item_id, project_id, zt_project_id, zt_project_name, object_type, "
            "object_id, object_title, created_at FROM zentao_links WHERE item_id = ?",
            (item_id,),
        ).fetchone()
        return dict(row) if row else None

    @_synchronized
    def zentao_links(self, project_id: Optional[str] = None) -> Dict[str, Dict[str, str]]:
        """item_id → 来源信息；给了 project_id 就只取这个项目的。"""
        if project_id:
            rows = self._conn.execute(
                "SELECT l.item_id, l.project_id, l.zt_project_id, l.zt_project_name, "
                "l.object_type, l.object_id, l.object_title, l.created_at "
                "FROM zentao_links l JOIN work_items w ON w.id = l.item_id "
                "WHERE w.project_id = ? AND w.deleted_at = '' ORDER BY l.created_at DESC",
                (project_id,),
            )
        else:
            rows = self._conn.execute(
                "SELECT item_id, project_id, zt_project_id, zt_project_name, object_type, "
                "object_id, object_title, created_at FROM zentao_links "
                "ORDER BY created_at DESC"
            )
        return {row["item_id"]: dict(row) for row in rows}

    # ── 自动化任务 ───────────────────────────────────────────

    @_synchronized
    def save_automation_task(self, project_id: str, data: Dict[str, object]) -> AutomationTask:
        """创建 / 更新一条自动化任务（data["id"] 存在即更新）；返回最新任务定义。

        校验：名称必填 ≤50 字且项目内唯一；项目存在且未归档；type 合法；daily 的
        schedule_time 必须是合法 HH:MM，interval 的 interval_hours 必须是 1-23；
        window_date_field 与 window_days（1-365）必须同时给或同时空；zentao_sync
        类型时 filter_zt_project 必填；target_type 非空时必须存在；voice_notify 只接受
        0/1（缺省 0）。updated_at 只在内容真实变化时更新（next_run_at 是调度派生状态，
        它的变化不算内容变化）。启用中的任务保存后重算 next_run_at。
        """
        project = self.get_project(project_id)
        if project.status == "archived":
            raise ValidationError("项目已归档，不能修改自动化任务", field="project")
        fields = self._validate_automation_task(data)
        task_id = _clean(data.get("id"))
        current: Optional[AutomationTask] = None
        if task_id:
            current = self.get_automation_task(task_id)
            if current.project_id != project_id:
                raise ValidationError("任务不属于这个项目", field="id")
            row = self._conn.execute(
                "SELECT 1 FROM automation_tasks WHERE project_id = ? AND name = ? AND id != ?",
                (project_id, fields["name"], task_id),
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT 1 FROM automation_tasks WHERE project_id = ? AND name = ?",
                (project_id, fields["name"]),
            ).fetchone()
        if row is not None:
            raise DuplicateNameError(f"任务名称已存在：{fields['name']}", field="name")
        now = _now()
        if current is None:
            task_id = uuid.uuid4().hex
            enabled = 1
            created_at = now
            self._conn.execute(
                "INSERT INTO automation_tasks "
                "(id, project_id, name, type, enabled, schedule_kind, schedule_time, "
                "interval_hours, target_type, voice_notify, filter_zt_project, "
                "filter_zt_project_name, filter_kind, filter_priority, filter_assignee, "
                "filter_status, filter_module, window_date_field, window_days, "
                "next_run_at, last_run_at, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    task_id, project_id, fields["name"], fields["type"], enabled,
                    fields["schedule_kind"], fields["schedule_time"], fields["interval_hours"],
                    fields["target_type"], fields["voice_notify"], fields["filter_zt_project"],
                    fields["filter_zt_project_name"], fields["filter_kind"],
                    fields["filter_priority"], fields["filter_assignee"], fields["filter_status"],
                    fields["filter_module"], fields["window_date_field"], fields["window_days"],
                    "", "", created_at, now,
                ),
            )
            # 新建即启用：落库后按完整定义算下一次触发时刻
            self._refresh_next_run_at(self.get_automation_task(task_id))
            return self.get_automation_task(task_id)
        changes = {key: value for key, value in fields.items() if value != getattr(current, key)}
        content_changed = bool(changes)
        if changes:
            self._apply("automation_tasks", task_id, "自动化任务", changes)
        if current.enabled:
            # 调度派生状态：重算但不因此触碰 updated_at（内容与上次相同则结果也相同）
            before = current.next_run_at
            self._refresh_next_run_at(self.get_automation_task(task_id), touch=False)
            if not content_changed:
                after = self.get_automation_task(task_id).next_run_at
                if before != after:
                    pass  # 仅 next_run_at 推进，不视为内容变化
        return self.get_automation_task(task_id)

    def _refresh_next_run_at(self, task: AutomationTask, touch: bool = True) -> None:
        """按任务当前定义重算 next_run_at；停用的任务清空。不触碰 updated_at。"""
        if not task.enabled:
            if task.next_run_at:
                self._conn.execute(
                    "UPDATE automation_tasks SET next_run_at = '' WHERE id = ?", (task.id,)
                )
            return
        from . import automation  # 延迟导入：automation 在上层，storage 被它注入使用
        next_at = automation.next_fire(task, datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
        if next_at != task.next_run_at:
            self._conn.execute(
                "UPDATE automation_tasks SET next_run_at = ? WHERE id = ?", (next_at, task.id)
            )

    def _validate_automation_task(self, data: Dict[str, object]) -> Dict[str, object]:
        """就地规范化并校验任务字段，返回可落库的字段集合。"""
        if not isinstance(data, dict):
            raise ValidationError("任务数据格式不正确")
        name = _clean(data.get("name"))
        if not name:
            raise ValidationError("任务名称不能为空", field="name")
        _check_length(name, "任务名称", "name", 50)
        task_type = _clean(data.get("type")) or "zentao_sync"
        if task_type not in AUTOMATION_TASK_TYPES:
            raise ValidationError(f"无效的任务类型:{task_type!r}", field="type")
        schedule_kind = _clean(data.get("schedule_kind"))
        if schedule_kind not in AUTOMATION_SCHEDULE_KINDS:
            raise ValidationError("请选择定时方式", field="schedule")
        schedule_time = _clean(data.get("schedule_time"))
        try:
            interval_hours = int(data.get("interval_hours") or 0)
        except (TypeError, ValueError):
            interval_hours = -1
        if schedule_kind == "daily":
            valid_time = bool(re.fullmatch(r"\d{2}:\d{2}", schedule_time))
            if valid_time:
                hour, minute = (int(part) for part in schedule_time.split(":"))
                valid_time = 0 <= hour <= 23 and 0 <= minute <= 59
            if not valid_time:
                raise ValidationError("请填写合法的执行时间（如 09:30）", field="schedule")
            interval_hours = 0
        else:
            if not 1 <= interval_hours <= 23:
                raise ValidationError("间隔小时数须在 1-23 之间", field="schedule")
            schedule_time = ""
        target_type = _clean(data.get("target_type"))
        if target_type:
            self._check_type(target_type)
        voice_raw = data.get("voice_notify", 0)
        if voice_raw in (True, 1, "1"):
            voice_notify = 1
        elif voice_raw in (False, 0, "0", "", None):
            voice_notify = 0
        else:
            raise ValidationError("语音播报开关取值不合法", field="voice_notify")
        filter_zt_project = _clean(data.get("filter_zt_project"))
        if task_type == "zentao_sync" and not filter_zt_project:
            raise ValidationError("请选择禅道项目", field="filter_zt_project")
        filter_kind = _clean(data.get("filter_kind"))
        if filter_kind not in ("", "story", "test"):
            raise ValidationError(f"无效的任务类型筛选:{filter_kind!r}", field="filter_kind")
        window_date_field = _clean(data.get("window_date_field"))
        try:
            window_days = int(data.get("window_days") or 0)
        except (TypeError, ValueError):
            window_days = -1
        if window_date_field or window_days:
            if window_date_field not in AUTOMATION_WINDOW_DATE_FIELDS:
                raise ValidationError("请选择日程窗口的日期字段", field="window_date_field")
            if not 1 <= window_days <= 365:
                raise ValidationError("日程窗口天数须在 1-365 之间", field="window_days")
        else:
            window_date_field, window_days = "", 0
        return {
            "name": name,
            "type": task_type,
            "schedule_kind": schedule_kind,
            "schedule_time": schedule_time,
            "interval_hours": interval_hours,
            "target_type": target_type,
            "voice_notify": voice_notify,
            "filter_zt_project": filter_zt_project,
            "filter_zt_project_name": _clean(data.get("filter_zt_project_name")),
            "filter_kind": filter_kind,
            "filter_priority": _clean(data.get("filter_priority")),
            "filter_assignee": _clean(data.get("filter_assignee")),
            "filter_status": _clean(data.get("filter_status")),
            "filter_module": _clean(data.get("filter_module")),
            "window_date_field": window_date_field,
            "window_days": window_days,
        }

    @_synchronized
    def get_automation_task(self, task_id: str) -> AutomationTask:
        row = self._conn.execute(
            "SELECT * FROM automation_tasks WHERE id = ?", (task_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("自动化任务不存在或已被删除")
        return AutomationTask(**dict(row))

    @_synchronized
    def list_automation_tasks(self, project_id: str) -> List[AutomationTask]:
        """项目内的自动化任务，按创建顺序；项目不存在时抛 NotFoundError。"""
        if not self._exists("projects", project_id):
            raise NotFoundError("项目不存在或已被删除")
        rows = self._conn.execute(
            "SELECT * FROM automation_tasks WHERE project_id = ? ORDER BY created_at, rowid",
            (project_id,),
        )
        return [AutomationTask(**dict(row)) for row in rows]

    @_synchronized
    def list_enabled_automation_tasks(self) -> List[AutomationTask]:
        """全库所有启用中的任务（调度器用，跨项目）。"""
        rows = self._conn.execute(
            "SELECT * FROM automation_tasks WHERE enabled = 1 ORDER BY created_at, rowid"
        )
        return [AutomationTask(**dict(row)) for row in rows]

    @_synchronized
    def delete_automation_task(self, task_id: str) -> None:
        """删除任务定义；执行历史（automation_runs）与已同步的工单、来源记录保留。"""
        self._delete("automation_tasks", task_id, "自动化任务")

    @_synchronized
    def set_automation_task_enabled(self, task_id: str, enabled: bool) -> AutomationTask:
        """启用 / 停用任务：启用时重算 next_run_at，停用时清空。"""
        task = self.get_automation_task(task_id)
        value = 1 if enabled else 0
        if value != task.enabled:
            self._conn.execute(
                "UPDATE automation_tasks SET enabled = ? WHERE id = ?", (value, task_id)
            )
        task = self.get_automation_task(task_id)
        self._refresh_next_run_at(task)
        return self.get_automation_task(task_id)

    @_synchronized
    def set_automation_task_next_run(self, task_id: str, next_run_at: str) -> None:
        """调度器推进下次触发时刻（不触碰 updated_at）。"""
        self._conn.execute(
            "UPDATE automation_tasks SET next_run_at = ? WHERE id = ?",
            (_clean(next_run_at), task_id),
        )

    @_synchronized
    def touch_automation_task_run(self, task_id: str, last_run_at: str) -> None:
        """执行结束回填 last_run_at（不触碰 updated_at）。"""
        self._conn.execute(
            "UPDATE automation_tasks SET last_run_at = ? WHERE id = ?",
            (_clean(last_run_at), task_id),
        )

    @_synchronized
    def find_enabled_tasks_by_zt_project(
        self, zt_project_id: str, exclude_task_id: str = "", exclude_project_id: str = ""
    ) -> List[Dict[str, str]]:
        """引用了同一禅道项目的、其他项目的启用中任务（规则 B 的同禅道项目引用警告）。

        排除本任务与本项目（同项目内多任务引用同一禅道项目是合法用法，不触发警告）。
        任务表行数为项目级个位数，顺序扫描足够，不建索引。
        """
        rows = self._conn.execute(
            "SELECT t.id AS task_id, t.name AS task_name, t.project_id, p.name AS project_name "
            "FROM automation_tasks t JOIN projects p ON p.id = t.project_id "
            "WHERE t.enabled = 1 AND t.filter_zt_project = ? AND t.id != ? AND t.project_id != ? "
            "ORDER BY t.created_at",
            (_clean(zt_project_id), exclude_task_id, exclude_project_id),
        )
        return [dict(row) for row in rows]

    # ── 自动化执行历史 ────────────────────────────────────────

    @_synchronized
    def create_automation_run(
        self,
        task_id: str,
        project_id: str,
        task_name: str,
        trigger_kind: str,
        started_at: str = "",
    ) -> AutomationRun:
        """插入一条 running 执行记录（统计清零、finished_at 空）。"""
        if trigger_kind not in ("schedule", "manual"):
            raise ValidationError(f"无效的触发方式：{trigger_kind!r}")
        run_id = uuid.uuid4().hex
        now = _now()
        self._conn.execute(
            "INSERT INTO automation_runs "
            "(id, task_id, project_id, task_name, trigger_kind, status, started_at, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'running', ?, ?)",
            (run_id, task_id, project_id, _clean(task_name), trigger_kind,
             _clean(started_at) or now, now),
        )
        row = self._conn.execute(
            "SELECT * FROM automation_runs WHERE id = ?", (run_id,)
        ).fetchone()
        return AutomationRun(**dict(row))

    @_synchronized
    def record_automation_skip(self, task: AutomationTask, when: str, message: str) -> AutomationRun:
        """撞车跳过的终态记录：统计全 0、started_at=finished_at=触发时刻。"""
        run_id = uuid.uuid4().hex
        now = _now()
        stamp = _clean(when) or now
        self._conn.execute(
            "INSERT INTO automation_runs "
            "(id, task_id, project_id, task_name, trigger_kind, status, message, "
            "started_at, finished_at, created_at) "
            "VALUES (?, ?, ?, ?, 'schedule', 'skipped', ?, ?, ?, ?)",
            (run_id, task.id, task.project_id, task.name, _clean(message), stamp, stamp, now),
        )
        row = self._conn.execute(
            "SELECT * FROM automation_runs WHERE id = ?", (run_id,)
        ).fetchone()
        return AutomationRun(**dict(row))

    @_synchronized
    def finish_automation_run(
        self,
        run_id: str,
        status: str,
        counts: Optional[Dict[str, int]] = None,
        message: str = "",
        detail: str = "",
        finished_at: str = "",
    ) -> AutomationRun:
        """回写终态、五项统计（含 duplicate_count）、message 与 detail；此后只读。"""
        if status not in AUTOMATION_RUN_STATUSES or status == "running":
            raise ValidationError(f"无效的执行结果：{status!r}")
        counts = counts or {}
        self._conn.execute(
            "UPDATE automation_runs SET status = ?, created_count = ?, updated_count = ?, "
            "failed_count = ?, skipped_count = ?, duplicate_count = ?, message = ?, "
            "detail = ?, finished_at = ? WHERE id = ?",
            (
                status,
                int(counts.get("created", 0)),
                int(counts.get("updated", 0)),
                int(counts.get("failed", 0)),
                int(counts.get("skipped", 0)),
                int(counts.get("duplicate", 0)),
                _clean(message),
                detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False),
                _clean(finished_at) or _now(),
                run_id,
            ),
        )
        row = self._conn.execute(
            "SELECT * FROM automation_runs WHERE id = ?", (run_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("执行记录不存在或已被删除")
        return AutomationRun(**dict(row))

    @_synchronized
    def list_automation_runs(self, task_id: str, limit: int = 50) -> List[AutomationRun]:
        """执行历史，按开始时间倒序；任务删除后仍可凭 task_id 查（task_name 是快照）。"""
        rows = self._conn.execute(
            "SELECT * FROM automation_runs WHERE task_id = ? "
            "ORDER BY started_at DESC, rowid DESC LIMIT ?",
            (task_id, max(1, int(limit or 50))),
        )
        return [AutomationRun(**dict(row)) for row in rows]

    @_synchronized
    def interrupt_running_automation_runs(self) -> int:
        """启动恢复：把遗留的 running 记录改写为 stopped（应用退出，执行中断）。返回修复条数。"""
        now = _now()
        cursor = self._conn.execute(
            "UPDATE automation_runs SET status = 'stopped', message = '应用退出，执行中断', "
            "finished_at = ? WHERE status = 'running'",
            (now,),
        )
        return cursor.rowcount

    @_synchronized
    def find_zentao_link(
        self, zt_project_id: str, object_type: str, object_id: str
    ) -> Optional[Dict[str, str]]:
        """按「禅道项目 + 对象类型 + 对象 ID」**全库**反查来源记录（规则 A 的去重兜底）。

        联表 work_items 排除软删行（回收站对象允许重新同步），联出项目名与工单 REF；
        命中返回 {item_id, project_id, project_name, item_ref, item_title, ...}，未命中返回 None。
        执行器与手动端点 zentao_create_item 共用本方法，保证「同一禅道对象全库最多一条
        本地工单」的不变量不被任何入口绕过。
        """
        row = self._conn.execute(
            "SELECT l.item_id, l.project_id, l.zt_project_id, l.zt_project_name, "
            "l.object_type, l.object_id, l.object_title, l.created_at, "
            "p.name AS project_name, w.title AS item_title, w.number AS item_number, "
            "t.prefix AS item_prefix "
            "FROM zentao_links l "
            "JOIN work_items w ON w.id = l.item_id AND w.deleted_at = '' "
            "JOIN projects p ON p.id = l.project_id "
            "JOIN item_types t ON t.key = w.type "
            "WHERE l.zt_project_id = ? AND l.object_type = ? AND l.object_id = ? "
            "ORDER BY l.created_at LIMIT 1",
            (_clean(zt_project_id), _clean(object_type), _clean(object_id)),
        ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["item_ref"] = f"{result['item_prefix']}-{result['item_number']:03d}"
        return result

    # ── 设置 ────────────────────────────────────────────────

    @_synchronized
    def get_settings(self) -> Dict[str, str]:
        """全部已保存的设置项。

        机密项（``secrets.SECRET_KEYS``）在库里是密文，这里解密成明文给调用方；
        解不开（换过密钥、密文被改过）就当作没设过——宁可让用户重填一次 token，
        也不能让整个应用因为一项设置打不开。原因留在 ``secrets.last_error()``。
        """
        result: Dict[str, str] = {}
        for row in self._conn.execute("SELECT key, value FROM settings"):
            key, value = row["key"], row["value"]
            if key in secrets.SECRET_KEYS and secrets.is_sealed(value):
                try:
                    value = secrets.open_secret(value, self.db_path)
                except secrets.SecretError:
                    continue
            result[key] = value
        return result

    @_synchronized
    def set_setting(self, key: str, value: str) -> None:
        """保存一项设置；空值表示清除（恢复默认）。"""
        text = _validate_setting(key, value)
        if text and key in secrets.SECRET_KEYS:
            text = secrets.seal(text, self.db_path)
        if text:
            self._conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, text)
            )
        else:
            self._conn.execute("DELETE FROM settings WHERE key = ?", (key,))

    # ── 内部工具 ────────────────────────────────────────────

    def _seed_item_types(self) -> None:
        """把内置的需求、缺陷写进 item_types；已经存在（哪怕是改过名的）就不动它。"""
        for item_type in BUILTIN_TYPES:
            self._conn.execute(
                "INSERT OR IGNORE INTO item_types (key, name, prefix, detail_title, extra_title, "
                "color, builtin, position) VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
                (
                    item_type.key,
                    item_type.name,
                    item_type.prefix,
                    item_type.detail_title,
                    item_type.extra_title,
                    item_type.color,
                    item_type.position,
                ),
            )

    def _migrate_item_type_color(self) -> None:
        """给旧库的 item_types 补上 color 列，并给空颜色的行按显示顺序填色板色。

        新库由 _SCHEMA 直接建成带 color 列，这里检测到有列就跳过 ALTER；旧库里已有的
        需求 / 缺陷 / 自定义类型在加列后颜色为空，按 (position, rowid) 顺序依次填色，
        正好让排在最前的需求拿到蓝色、缺陷拿到红色。
        """
        columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(item_types)")}
        if "color" not in columns:
            self._conn.execute("ALTER TABLE item_types ADD COLUMN color TEXT NOT NULL DEFAULT ''")
        rows = self._conn.execute(
            "SELECT key, color FROM item_types ORDER BY position, rowid"
        ).fetchall()
        for index, row in enumerate(rows):
            if not row["color"]:
                self._conn.execute(
                    "UPDATE item_types SET color = ? WHERE key = ?",
                    (TYPE_COLORS[index % len(TYPE_COLORS)], row["key"]),
                )

    def _migrate_verification_auto_run(self) -> None:
        """给旧库补 item_verifications.auto_run 与 item_runs.trigger 两列（存量按关闭 / 手动处理）。"""
        columns = {
            "item_verifications": "auto_run",
            "item_runs": "trigger",
        }
        for table, column in columns.items():
            exists = self._conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
            ).fetchone()
            if exists is None:
                continue
            names = {row["name"] for row in self._conn.execute(f"PRAGMA table_info({table})")}
            if column not in names:
                ddl = (
                    "ALTER TABLE item_verifications ADD COLUMN auto_run INTEGER NOT NULL DEFAULT 0"
                    if column == "auto_run" else
                    "ALTER TABLE item_runs ADD COLUMN trigger TEXT NOT NULL DEFAULT 'manual'"
                )
                self._conn.execute(ddl)

    def _migrate_automation_voice_notify(self) -> None:
        """给开发期已建过的旧版 automation_tasks 补上 voice_notify 列（存量行自动取 0）。

        本特性尚未发布、用户库中不存在该表（由 _SCHEMA 直接建成带列的新表），
        这里只为开发库兜底；表不存在或已有该列时什么都不做。
        """
        exists = self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'automation_tasks'"
        ).fetchone()
        if exists is None:
            return
        columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(automation_tasks)")}
        if "voice_notify" not in columns:
            self._conn.execute(
                "ALTER TABLE automation_tasks ADD COLUMN voice_notify INTEGER NOT NULL DEFAULT 0"
            )

    def _migrate_requirements(self) -> None:
        """把旧版本的 requirements 表换成 work_items；没有这张表时什么都不做。

        旧库里“需求 / 缺陷”是 kind 列的取值，现在换成 type 指向 item_types 里的一行；
        kind 之前的更老的库没有这一列，全部按需求处理。表结构变了（多一个外键、唯一约束
        从“项目 + 类型”变成带类型），SQLite 改不了约束，只能重建：旧表改名 → 建新表 →
        搬数据 → 删旧表，整体在一个事务里。
        """
        row = self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'requirements'"
        ).fetchone()
        if row is None:
            return
        columns = {item["name"] for item in self._conn.execute("PRAGMA table_info(requirements)")}
        type_expr = "kind" if "kind" in columns else "'requirement'"
        start_expr = "start_at" if "start_at" in columns else "''"
        end_expr = "end_at" if "end_at" in columns else "''"
        # PRAGMA foreign_keys 在事务里不生效，必须在 BEGIN 之前关掉、COMMIT 之后再打开
        self._conn.execute("PRAGMA foreign_keys = OFF")
        try:
            self._conn.execute("BEGIN")
            self._conn.execute("ALTER TABLE requirements RENAME TO requirements_legacy")
            self._conn.execute(
                "INSERT INTO work_items (id, project_id, type, number, title, description, "
                "outcome, status, priority, start_at, end_at, created_at, updated_at) "
                f"SELECT id, project_id, {type_expr}, number, title, description, acceptance, "
                f"status, priority, {start_expr}, {end_expr}, created_at, updated_at "
                "FROM requirements_legacy"
            )
            self._conn.execute("DROP TABLE requirements_legacy")  # 旧索引随旧表一起删掉
            self._conn.execute("COMMIT")
        except BaseException:
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
            raise
        finally:
            self._conn.execute("PRAGMA foreign_keys = ON")

    def _steps_of(self, case_id: str) -> List[TestStep]:
        rows = self._conn.execute(
            "SELECT position, action, expected FROM test_case_steps WHERE case_id = ? ORDER BY position",
            (case_id,),
        )
        return [TestStep(**dict(row)) for row in rows]

    def _steps_for(self, case_ids: List[str]) -> Dict[str, List[TestStep]]:
        """一次把多条用例的步骤取回来，避免列表页 N+1 查询。"""
        grouped: Dict[str, List[TestStep]] = {case_id: [] for case_id in case_ids}
        if not case_ids:
            return grouped
        placeholders = ", ".join("?" for _ in case_ids)
        rows = self._conn.execute(
            "SELECT case_id, position, action, expected FROM test_case_steps "
            f"WHERE case_id IN ({placeholders}) ORDER BY case_id, position",
            case_ids,
        )
        for row in rows:
            grouped[row["case_id"]].append(
                TestStep(position=row["position"], action=row["action"], expected=row["expected"])
            )
        return grouped

    def _write_steps(self, case_id: str, steps: List[Tuple[int, str, str]]) -> None:
        """整组替换一个用例的步骤。"""
        self._conn.execute("DELETE FROM test_case_steps WHERE case_id = ?", (case_id,))
        for position, action, expected in steps:
            self._conn.execute(
                "INSERT INTO test_case_steps (id, case_id, position, action, expected) "
                "VALUES (?, ?, ?, ?, ?)",
                (uuid.uuid4().hex, case_id, position, action, expected),
            )
        self._conn.execute(
            "UPDATE test_cases SET updated_at = ? WHERE id = ?", (_now(), case_id)
        )

    def _default_plan_id(self, project_id: str) -> str:
        """取项目里的「默认计划」；没有就建一个。创建用例时用它兜底。"""
        row = self._conn.execute(
            "SELECT id FROM test_plans WHERE project_id = ? AND name = ?",
            (project_id, DEFAULT_TEST_PLAN_NAME),
        ).fetchone()
        if row is not None:
            return row["id"]
        plan_id = uuid.uuid4().hex
        now = _now()
        try:
            self._conn.execute(
                "INSERT INTO test_plans (id, project_id, name, description, status, start_at, end_at, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, 'pending', '', '', ?, ?)",
                (plan_id, project_id, DEFAULT_TEST_PLAN_NAME, DEFAULT_TEST_PLAN_DESC, now, now),
            )
        except sqlite3.IntegrityError:
            # 同名计划在别的连接里刚被建出来：用那一条就行
            row = self._conn.execute(
                "SELECT id FROM test_plans WHERE project_id = ? AND name = ?",
                (project_id, DEFAULT_TEST_PLAN_NAME),
            ).fetchone()
            if row is None:
                raise
            return row["id"]
        return plan_id

    def _join_default_plan(self, project_id: str, case_id: str) -> None:
        """把新用例挂进默认计划；已经有这条记录就不动，免得覆盖历史执行结果。"""
        plan_id = self._default_plan_id(project_id)
        self._conn.execute(
            "INSERT OR IGNORE INTO test_runs (id, plan_id, case_id, result, note, executed_at) "
            "VALUES (?, ?, ?, 'untested', '', '')",
            (uuid.uuid4().hex, plan_id, case_id),
        )

    def _check_plan_cases(self, project_id: str, case_ids) -> List[str]:
        """校验并去重一组用例 id，返回按给定顺序排好的清单（都必须在同一个项目里）。"""
        if case_ids is None:
            return []
        if not isinstance(case_ids, (list, tuple)):
            raise ValidationError("用例清单格式不正确", field="case_ids")
        wanted: List[str] = []
        for case_id in case_ids:
            value = _clean(case_id)
            if value and value not in wanted:
                wanted.append(value)
        for case_id in wanted:
            row = self._conn.execute(
                "SELECT project_id FROM test_cases WHERE id = ?", (case_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError("有用例不存在或已被删除")
            if row["project_id"] != project_id:
                raise ValidationError("只能挑同一个项目里的用例", field="case_ids")
        return wanted

    def _sync_plan_cases(self, plan_id: str, project_id: str, case_ids) -> None:
        """把计划里的用例对齐到给定的这一组：多的删掉、少的补进来，留下的保留结果。"""
        wanted = self._check_plan_cases(project_id, case_ids)
        existing = {
            row["case_id"]
            for row in self._conn.execute(
                "SELECT case_id FROM test_runs WHERE plan_id = ?", (plan_id,)
            )
        }
        keep = set(wanted)
        for case_id in existing - keep:
            self._conn.execute(
                "DELETE FROM test_runs WHERE plan_id = ? AND case_id = ?", (plan_id, case_id)
            )
        for case_id in wanted:
            if case_id in existing:
                continue
            self._conn.execute(
                "INSERT INTO test_runs (id, plan_id, case_id, result, note, executed_at) "
                "VALUES (?, ?, ?, 'untested', '', '')",
                (uuid.uuid4().hex, plan_id, case_id),
            )

    def _check_type(self, key: str) -> None:
        if not self._exists("item_types", key, key="key"):
            raise ValidationError(f"未知的工单类型：{key!r}", field="type")

    def _prefix_taken(self, prefix: str, ignore: str = "") -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM item_types WHERE prefix = ? AND key != ?", (prefix, ignore)
        ).fetchone()
        return row is not None

    def _check_prefix_free(self, prefix: str, ignore: str = "") -> None:
        if self._prefix_taken(prefix, ignore):
            raise ValidationError(f"编号前缀 {prefix} 已经被别的类型用了", field="prefix")

    def _free_prefix(self, name: str) -> str:
        """按名称挑一个没被占用的编号前缀：英文名取前几个字母，中文名用 T1、T2……"""
        letters = "".join(char for char in name.upper() if char.isascii() and char.isalnum())[:4]
        candidates = ([letters] if letters else []) + [f"T{n}" for n in range(1, 100)]
        for candidate in candidates:
            if not self._prefix_taken(candidate):
                return candidate
        raise ValidationError("没有可用的编号前缀了，请自己指定一个", field="prefix")

    def _free_type_color(self) -> str:
        """从色板里挑一个还没被任何类型用过的颜色；全用过了就按现有数量循环取一个。"""
        used = {
            row["color"]
            for row in self._conn.execute("SELECT color FROM item_types")
            if row["color"]
        }
        for color in TYPE_COLORS:
            if color not in used:
                return color
        return TYPE_COLORS[len(used) % len(TYPE_COLORS)]

    @staticmethod
    def _check_fields(label: str, fields: Dict[str, object], allowed: tuple) -> None:
        unknown = sorted(set(fields) - set(allowed))
        if unknown:
            # 传错字段名是程序 bug，而不是用户输入问题，所以抛普通 ValueError
            raise ValueError(f"{label}不支持修改的字段：{', '.join(unknown)}")

    def _exists(self, table: str, row_id: str, key: str = "id") -> bool:
        return (
            self._conn.execute(
                f"SELECT 1 FROM {table} WHERE {key} = ?", (row_id,)
            ).fetchone()
            is not None
        )

    def _apply(
        self,
        table: str,
        row_id: str,
        label: str,
        changes: Dict[str, object],
        *,
        touch: bool = True,
        key: str = "id",
    ) -> None:
        if not changes:
            return
        assignments = ", ".join(f"{field} = ?" for field in changes)
        params = list(changes.values())
        if touch:  # item_types 没有 updated_at，改它的时候不碰时间戳
            assignments += ", updated_at = ?"
            params.append(_now())
        params.append(row_id)
        try:
            cursor = self._conn.execute(
                f"UPDATE {table} SET {assignments} WHERE {key} = ?", params
            )
        except sqlite3.IntegrityError as exc:
            raise DuplicateNameError(f"名称已存在：{changes.get('name')}") from exc
        if cursor.rowcount == 0:
            raise NotFoundError(f"{label}不存在或已被删除")

    def _delete(self, table: str, row_id: str, label: str, key: str = "id") -> None:
        cursor = self._conn.execute(f"DELETE FROM {table} WHERE {key} = ?", (row_id,))
        if cursor.rowcount == 0:
            raise NotFoundError(f"{label}不存在或已被删除")

    # ── 自动 vibe coding 的执行任务 ────────────────────────────

    _CODING_TASK_FIELDS = (
        "status", "view_mode", "session_id", "agent_session_id", "pid", "exit_code", "log_path",
        "log_size", "log_dropped", "error", "started_at", "finished_at",
    )
    # 状态机：活跃态往前走或进终态，终态不再变化（防乱序事件把 running 覆盖回 queued）
    _CODING_TASK_TRANSITIONS = {
        "queued": ("running", *CODING_TASK_TERMINAL_STATUSES),
        "running": CODING_TASK_TERMINAL_STATUSES,
    }

    @_synchronized
    def active_coding_task(self, item_id: str) -> Optional[CodingTask]:
        """同一工单当前那条活跃任务（排队中或执行中），没有返回 None。"""
        row = self._conn.execute(
            "SELECT * FROM coding_tasks WHERE item_id = ? "
            "AND status IN ('queued', 'running') LIMIT 1",
            (item_id,),
        ).fetchone()
        return CodingTask(**dict(row)) if row else None

    @_synchronized
    def running_task_in_workspace(self, norm_path: str) -> Optional[CodingTask]:
        """某个工作区文件夹里正在执行的任务；路径先规范化。"""
        key = normalize_workspace_path(norm_path)
        if not key:
            return None
        row = self._conn.execute(
            "SELECT * FROM coding_tasks WHERE norm_path = ? AND status = 'running' LIMIT 1",
            (key,),
        ).fetchone()
        return CodingTask(**dict(row)) if row else None

    @_synchronized
    def get_coding_task(self, task_id: str) -> CodingTask:
        row = self._conn.execute("SELECT * FROM coding_tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise NotFoundError("执行任务不存在或已被删除")
        return CodingTask(**dict(row))

    @_synchronized
    def create_coding_task(
        self,
        item_id: str,
        project_id: str,
        tool_key: str,
        prompt: str = "",
        workspace_path: str = "",
        status: str = "queued",
        view_mode: str = "embedded",
        session_id: str = "",
        pid: int = 0,
        attempt: Optional[int] = None,
    ) -> CodingTask:
        """登记一条执行任务。活跃态只允许 queued / running；终态由 update / finish 回写。

        同一工单已有活跃任务时抛 ActiveCodingTaskError；要用 running 启动而同一
        工作区已有 running 时抛 WorkspaceBusyError（调用方据此排进 queued）。
        两条不变量另有部分唯一索引兜底，并发下也不会漏。
        """
        _check_choice(status, CODING_TASK_ACTIVE_STATUSES, "任务初始状态")
        _check_choice(view_mode, CODING_TASK_VIEW_MODES, "任务展示态")
        item = self.get_work_item(item_id)
        if item.deleted_at:
            raise NotFoundError("工单不存在或已被删除")
        if _clean(project_id) != item.project_id:
            raise ValidationError("执行任务与工单不属于同一个项目", field="project_id")
        tool = _clean(tool_key)
        if not tool:
            raise ValidationError("没有指定 AI 开发工具", field="tool_key")

        active = self.active_coding_task(item_id)
        if active is not None:
            raise ActiveCodingTaskError(active.id)
        key = normalize_workspace_path(workspace_path)
        if status == "running" and key:
            busy = self.running_task_in_workspace(key)
            if busy is not None:
                raise WorkspaceBusyError(busy.id, key)

        if attempt is None:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(attempt), 0) + 1 FROM coding_tasks WHERE item_id = ?",
                (item_id,),
            ).fetchone()
            attempt = int(row[0])
        task_id = uuid.uuid4().hex
        now = _now()
        try:
            self._conn.execute(
                "INSERT INTO coding_tasks "
                "(id, item_id, project_id, tool_key, prompt, norm_path, status, view_mode, "
                "session_id, pid, attempt, started_at, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    task_id, item_id, item.project_id, tool, _clean(prompt), key, status,
                    view_mode, _clean(session_id), int(pid or 0), int(attempt),
                    now if status == "running" else "", now, now,
                ),
            )
        except sqlite3.IntegrityError:
            # 应用层检查与插入之间被别的线程抢先时，按原因给出同样的可预期异常
            active = self.active_coding_task(item_id)
            if active is not None:
                raise ActiveCodingTaskError(active.id)
            busy = self.running_task_in_workspace(key)
            if busy is not None:
                raise WorkspaceBusyError(busy.id, key)
            raise
        return self.get_coding_task(task_id)

    @_synchronized
    def list_coding_tasks(
        self,
        item_id: Optional[str] = None,
        project_id: Optional[str] = None,
        status: Optional[str] = None,
        active_only: bool = False,
        limit: int = 50,
    ) -> List[CodingTask]:
        """执行任务历史，按创建时间倒序；可按工单 / 项目 / 状态过滤，active_only 只看活跃。"""
        clauses: List[str] = []
        params: List[object] = []
        if item_id:
            clauses.append("item_id = ?")
            params.append(item_id)
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id)
        if active_only:
            clauses.append("status IN ('queued', 'running')")
        elif status:
            _check_choice(status, CODING_TASK_STATUSES, "任务状态")
            clauses.append("status = ?")
            params.append(status)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            limit = 50
        params.append(limit)
        rows = self._conn.execute(
            f"SELECT * FROM coding_tasks{where} ORDER BY created_at DESC, rowid DESC LIMIT ?",
            params,
        )
        return [CodingTask(**dict(row)) for row in rows]

    @_synchronized
    def queued_coding_tasks(self) -> List[CodingTask]:
        """排队中的任务，按 FIFO 顺序（M2 唤起下一个时用）。"""
        rows = self._conn.execute(
            "SELECT * FROM coding_tasks WHERE status = 'queued' "
            "ORDER BY created_at ASC, rowid ASC"
        )
        return [CodingTask(**dict(row)) for row in rows]

    @_synchronized
    def update_coding_task(self, task_id: str, **fields) -> CodingTask:
        """更新执行态 / 展示态 / 会话与日志信息；状态转换受状态机约束。"""
        self._check_fields("执行任务", fields, self._CODING_TASK_FIELDS)
        for key in ("status", "view_mode", "session_id", "agent_session_id", "log_path", "error",
                    "started_at", "finished_at"):
            if key in fields:
                fields[key] = _clean(fields[key])
        for key in ("pid", "log_size", "log_dropped"):
            if key in fields and fields[key] is not None:
                try:
                    fields[key] = int(fields[key])
                except (TypeError, ValueError) as exc:
                    raise ValidationError(f"无效的{key}：{fields[key]!r}", field=key) from exc
        if fields.get("exit_code") is not None:
            try:
                fields["exit_code"] = int(fields["exit_code"])
            except (TypeError, ValueError) as exc:
                raise ValidationError("无效的退出码", field="exit_code") from exc
        if "error" in fields:
            fields["error"] = fields["error"][:4000]
        if "view_mode" in fields:
            _check_choice(fields["view_mode"], CODING_TASK_VIEW_MODES, "任务展示态")

        current = self.get_coding_task(task_id)
        changes = {key: value for key, value in fields.items() if value != getattr(current, key)}
        if "status" in changes:
            if changes["status"] not in CODING_TASK_STATUSES:
                raise ValidationError(f"无效的任务状态：{changes['status']!r}", field="status")
            allowed = self._CODING_TASK_TRANSITIONS.get(current.status, ())
            if changes["status"] not in allowed:
                raise ValidationError(
                    f"任务状态不能从 {current.status_label} 变成 "
                    f"{CODING_TASK_STATUS_LABELS.get(changes['status'], changes['status'])}",
                    field="status",
                )
        if changes.get("status") in CODING_TASK_TERMINAL_STATUSES and "finished_at" not in changes:
            changes["finished_at"] = _now()
        # 排队唤起（queued → running）时补开始时间，和创建时直接 running 保持一致
        if changes.get("status") == "running" and not current.started_at and "started_at" not in changes:
            changes["started_at"] = _now()
        if changes:
            assignments = ", ".join(f"{field} = ?" for field in changes)
            params = list(changes.values())
            assignments += ", updated_at = ?"
            params.append(_now())
            params.append(task_id)
            try:
                self._conn.execute(
                    f"UPDATE coding_tasks SET {assignments} WHERE id = ?", params
                )
            except sqlite3.IntegrityError:
                # 唯一索引兜底：按真实原因给可预期异常，别变成“名称已存在”
                other = self._conn.execute(
                    "SELECT id FROM coding_tasks WHERE item_id = ? AND id != ? "
                    "AND status IN ('queued', 'running') LIMIT 1",
                    (current.item_id, task_id),
                ).fetchone()
                if other is not None:
                    raise ActiveCodingTaskError(other["id"])
                busy = (
                    self._conn.execute(
                        "SELECT id FROM coding_tasks WHERE norm_path = ? AND status = 'running' "
                        "AND id != ? LIMIT 1",
                        (current.norm_path, task_id),
                    ).fetchone()
                    if current.norm_path
                    else None
                )
                if busy is not None:
                    raise WorkspaceBusyError(busy["id"], current.norm_path)
                raise
        return self.get_coding_task(task_id)

    @_synchronized
    def finish_coding_task(
        self, task_id: str, status: str, exit_code: Optional[int] = None,
        error: str = "", finished_at: str = "",
    ) -> CodingTask:
        """回写终态；此后 status 不再变化。"""
        if status not in CODING_TASK_TERMINAL_STATUSES:
            raise ValidationError(f"无效的执行结果：{status!r}", field="status")
        fields: Dict[str, object] = {
            "status": status,
            "error": error,
            "finished_at": _clean(finished_at) or _now(),
        }
        if exit_code is not None:
            fields["exit_code"] = exit_code
        return self.update_coding_task(task_id, **fields)

    @_synchronized
    def interrupt_running_coding_tasks(self) -> int:
        """启动恢复：应用退出时 PTY 子进程随之结束，把残留活跃任务统一标成 lost。返回条数。"""
        now = _now()
        cursor = self._conn.execute(
            "UPDATE coding_tasks SET status = 'lost', error = '应用退出，执行中断', "
            "finished_at = ?, updated_at = ? WHERE status IN ('queued', 'running')",
            (now, now),
        )
        return cursor.rowcount

    def _coding_log_root(self) -> Path:
        """任务日志文件所在目录：默认在数据库旁的 logs/<库名>/coding_tasks/，不进业务项目目录。"""
        if self._log_root is None:
            if self.db_path.name == ":memory:":
                self._log_root = Path(tempfile.mkdtemp(prefix="project-harness-logs-")) / "coding_tasks"
            else:
                base = self.db_path.expanduser().resolve()
                self._log_root = base.parent / "logs" / base.stem / "coding_tasks"
        return self._log_root

    def _coding_log_path(self, task_id: str) -> Path:
        return self._coding_log_root() / f"{task_id}.log"

    @_synchronized
    def append_coding_task_log(self, task_id: str, chunk: str) -> Dict[str, object]:
        """把一段任务输出追加到日志文件；总量超过上限时只保留末尾。

        返回 {cursor, log_size, truncated}：cursor 是整个输出流的绝对字节偏移（只增不减），
        把上次返回的 cursor 传给 read_coding_task_log 即可只取新增部分。空 chunk 不写文件。
        """
        task = self.get_coding_task(task_id)
        text = "" if chunk is None else str(chunk)
        if not text:
            return {
                "cursor": int(task.log_dropped or 0) + int(task.log_size or 0),
                "log_size": int(task.log_size or 0),
                "truncated": int(task.log_dropped or 0) > 0,
            }
        path = self._coding_log_path(task_id)
        cap = max(0, int(CODING_TASK_LOG_MAX_BYTES))
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "ab") as handle:
                handle.write(text.encode("utf-8", "replace"))
            size = path.stat().st_size
            dropped = int(task.log_dropped or 0)
            slack = (
                CODING_TASK_LOG_TRIM_SLACK
                if cap >= _CODING_TASK_LOG_SLACK_MIN_CAP
                else 0
            )
            if size > cap + slack:
                drop = size - cap
                if cap:
                    # 只读末尾要保留的那一段，不再把整个文件读进内存
                    with open(path, "rb") as handle:
                        handle.seek(drop)
                        tail = handle.read(cap)
                else:
                    tail = b""
                # 不把多字节字符从中劈开：跳过开头被截断的 UTF-8 续字节
                while tail and (tail[0] & 0xC0) == 0x80:
                    drop += 1
                    tail = tail[1:]
                path.write_bytes(tail)
                dropped += drop
                size = len(tail)
            self._conn.execute(
                "UPDATE coding_tasks SET log_path = ?, log_size = ?, log_dropped = ?, "
                "updated_at = ? WHERE id = ?",
                (str(path), size, dropped, _now(), task_id),
            )
            return {"cursor": dropped + size, "log_size": size, "truncated": dropped > 0}
        except OSError as exc:
            raise StoreError(f"写入任务日志失败：{exc}") from exc

    @_synchronized
    def read_coding_task_log(self, task_id: str, cursor: int = 0) -> Dict[str, object]:
        """按字节游标增量读取任务日志：cursor 是上次返回的 cursor，0 表示从头读。"""
        task = self.get_coding_task(task_id)
        path = Path(task.log_path) if task.log_path else self._coding_log_path(task_id)
        dropped = max(0, int(task.log_dropped or 0))
        try:
            size = path.stat().st_size
        except OSError:
            return {"data": "", "cursor": dropped, "truncated": dropped > 0, "log_size": 0}
        try:
            after = max(0, int(cursor or 0))
        except (TypeError, ValueError):
            after = 0
        offset = after - dropped
        if offset < 0:
            offset = 0  # 客户端错过了被裁掉的开头，把当前保留的末尾整段给它
        elif offset > size:
            offset = size
        try:
            with open(path, "rb") as handle:
                handle.seek(offset)
                raw = handle.read()
        except OSError as exc:
            raise StoreError(f"读取任务日志失败：{exc}") from exc
        return {
            "data": raw.decode("utf-8", "replace"),
            "cursor": dropped + size,
            "truncated": dropped > 0,
            "log_size": size,
        }

    @_synchronized
    def delete_coding_task(self, task_id: str) -> None:
        """清理一条历史任务及其日志文件；活跃任务不允许删（先取消或等它结束）。"""
        task = self.get_coding_task(task_id)
        if task.active:
            raise ValidationError("执行中的任务不能删除，先取消它", field="status")
        self._delete("coding_tasks", task_id, "执行任务")
        path = Path(task.log_path) if task.log_path else self._coding_log_path(task_id)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    # ── 画布（索引在库，内容在项目文件夹的 JSON 文件里） ──────────

    def _canvas_row(self, canvas_id: str) -> sqlite3.Row:
        row = self._conn.execute("SELECT * FROM canvases WHERE id = ?", (canvas_id,)).fetchone()
        if row is None:
            raise NotFoundError("画布不存在或已被删除")
        return row

    def _canvas_inside(self, storage_path: str, paths: List[str]) -> bool:
        """存储文件夹是否仍是当前项目的路径之一。"""
        target = os.path.normcase((storage_path or "").strip())
        return bool(target) and any(os.path.normcase(path) == target for path in paths)

    def _canvas_file_path(self, row: sqlite3.Row, paths: Optional[List[str]] = None) -> Optional[Path]:
        """画布文件的预期路径；存储文件夹已不在项目路径列表里时返回 None（按缺失处理）。"""
        paths = self._project_paths(row["project_id"]) if paths is None else paths
        storage = (row["storage_path"] or "").strip()
        if not storage or not self._canvas_inside(storage, paths):
            return None
        return Path(storage).expanduser() / ".pjm-harness" / "canvas" / row["filename"]

    def _canvas_entry(self, row: sqlite3.Row, paths: Optional[List[str]] = None) -> Dict[str, Any]:
        """索引行 + 实时状态（missing / folder_removed 不落库）。"""
        paths = self._project_paths(row["project_id"]) if paths is None else paths
        file_path = self._canvas_file_path(row, paths)
        inside = file_path is not None
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "name": row["name"],
            "storage_path": row["storage_path"],
            "filename": row["filename"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "missing": (not inside) or (not file_path.is_file()),
            "folder_removed": not inside,
        }

    @_synchronized
    def list_canvases(self, project_id: str) -> List[Dict[str, Any]]:
        self.get_project(project_id)
        paths = self._project_paths(project_id)
        rows = self._conn.execute(
            "SELECT * FROM canvases WHERE project_id = ? ORDER BY created_at, rowid", (project_id,)
        ).fetchall()
        return [self._canvas_entry(row, paths) for row in rows]

    @_synchronized
    def get_canvas(self, canvas_id: str) -> Dict[str, Any]:
        return self._canvas_entry(self._canvas_row(canvas_id))

    @_synchronized
    def read_canvas_doc(self, canvas_id: str) -> Dict[str, Any]:
        """读画布文件并解析；任何情况下都不改写文件。"""
        row = self._canvas_row(canvas_id)
        path = self._canvas_file_path(row)
        if path is None:
            return {"status": "missing", "doc": None, "path": "", "reason": "folder_removed"}
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {"status": "missing", "doc": None, "path": str(path), "reason": "文件不存在"}
        except OSError:
            return {"status": "corrupt", "doc": None, "path": str(path), "reason": "读取失败"}
        try:
            doc = canvas.parse_doc(text)
        except canvas.CanvasCorruptError as exc:
            return {"status": "corrupt", "doc": None, "path": str(path),
                    "reason": exc.reason or exc.message}
        return {"status": "ok", "doc": doc, "path": str(path), "reason": ""}

    @_synchronized
    def write_canvas_doc(self, canvas_id: str, doc: Dict[str, Any]) -> bool:
        """内容未变则不写；否则临时文件 + os.replace 原子覆盖。返回是否真的写了。"""
        row = self._canvas_row(canvas_id)
        path = self._canvas_file_path(row)
        if path is None:
            raise canvas.CanvasError("存储文件夹已不在项目的文件夹列表里", kind="missing")
        text = canvas.dump_doc(doc)
        try:
            if path.is_file() and path.read_text(encoding="utf-8") == text:
                return False
        except OSError:
            pass
        tmp = path.with_name(path.name + ".tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(text, encoding="utf-8")
            os.replace(str(tmp), str(path))
        except OSError:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            raise canvas.CanvasIOError()
        return True

    def _check_canvas_name(self, name: str, project_id: str, canvas_id: str = "") -> str:
        text = (name or "").strip()
        if not text:
            raise ValidationError("画布名称不能为空", field="name")
        if len(text) > canvas.CANVAS_NAME_MAX:
            raise ValidationError("画布名称最多 %d 字" % canvas.CANVAS_NAME_MAX, field="name")
        rows = self._conn.execute(
            "SELECT id, name FROM canvases WHERE project_id = ?", (project_id,)
        ).fetchall()
        for row in rows:
            if row["id"] != canvas_id and row["name"].casefold() == text.casefold():
                raise DuplicateNameError("画布名称已存在", field="name")
        return text

    def _canvas_filename_free(self, storage_path: str, filename: str, canvas_id: str) -> str:
        """目标文件被别的画布或磁盘上的文件占用时，追加 id 前缀避让（4 / 8 / 12 位逐步加长）。"""
        rows = self._conn.execute("SELECT storage_path, filename FROM canvases").fetchall()
        taken = {
            (os.path.normcase(row["storage_path"]), os.path.normcase(row["filename"]))
            for row in rows
        }
        stem = filename[:-5] if filename.endswith(".json") else filename
        candidate = filename
        for length in (0, 4, 8, 12):
            if length:
                candidate = "%s_%s.json" % (stem, canvas_id[:length])
            key = (os.path.normcase(storage_path), os.path.normcase(candidate))
            target = Path(storage_path).expanduser() / ".pjm-harness" / "canvas" / candidate
            if key not in taken and not target.exists():
                return candidate
        return "%s_%s.json" % (stem, canvas_id)

    def _default_canvas_name(self, project_id: str) -> str:
        """没填名称时自动起名：默认画布 / 默认画布 2 / 默认画布 3……"""
        rows = self._conn.execute(
            "SELECT name FROM canvases WHERE project_id = ?", (project_id,)
        ).fetchall()
        taken = {row["name"].casefold() for row in rows}
        base = "默认画布"
        if base.casefold() not in taken:
            return base
        index = 2
        while ("%s %d" % (base, index)).casefold() in taken:
            index += 1
        return "%s %d" % (base, index)

    @_synchronized
    def create_canvas(self, project_id: str, name: str = "", storage_path: str = "") -> Dict[str, Any]:
        """先写文件、再插索引；文件写失败不插索引。名称留空时用「默认画布」并按序编号。"""
        self.get_project(project_id)
        paths = self._project_paths(project_id)
        if not paths:
            raise ValidationError("请先为项目设置文件夹，画布需要保存在项目文件夹里", field="storage_path")
        chosen = (storage_path or "").strip()
        if chosen:
            match = next((path for path in paths if os.path.normcase(path) == os.path.normcase(chosen)), None)
            if match is None:
                raise ValidationError("选择的文件夹不属于这个项目", field="storage_path")
            chosen = match
        else:
            chosen = paths[0]
        total = self._conn.execute(
            "SELECT COUNT(*) FROM canvases WHERE project_id = ?", (project_id,)
        ).fetchone()[0]
        if total >= canvas.MAX_CANVASES:
            raise canvas.CanvasLimitError("画布数量已达上限（%d）" % canvas.MAX_CANVASES)
        text = (name or "").strip() or self._default_canvas_name(project_id)
        text = self._check_canvas_name(text, project_id)
        canvas_id = uuid.uuid4().hex
        filename = self._canvas_filename_free(
            chosen, canvas.safe_canvas_filename(text) + ".json", canvas_id
        )
        path = Path(chosen).expanduser() / ".pjm-harness" / "canvas" / filename
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(str(path), "x", encoding="utf-8") as handle:
                handle.write(canvas.dump_doc(canvas.empty_doc()))
        except OSError:
            raise canvas.CanvasIOError("画布文件创建失败，请检查项目文件夹是否可写")
        stamp = _now()
        self._conn.execute(
            "INSERT INTO canvases (id, project_id, name, storage_path, filename, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (canvas_id, project_id, text, chosen, filename, stamp, stamp),
        )
        return self._canvas_entry(self._canvas_row(canvas_id), paths)

    @_synchronized
    def rename_canvas(self, canvas_id: str, name: str) -> Dict[str, Any]:
        row = self._canvas_row(canvas_id)
        text = (name or "").strip()
        if text.casefold() == row["name"].casefold():
            return {"canvas": self._canvas_entry(row), "file_error": ""}
        text = self._check_canvas_name(text, row["project_id"], canvas_id)
        old_path = self._canvas_file_path(row)
        filename = row["filename"]
        file_error = ""
        if old_path is not None and old_path.is_file():
            filename = self._canvas_filename_free(
                row["storage_path"], canvas.safe_canvas_filename(text) + ".json", canvas_id
            )
            if filename != row["filename"]:
                try:
                    os.replace(str(old_path), str(old_path.with_name(filename)))
                except OSError:
                    filename = row["filename"]
                    file_error = "画布已重命名，但画布文件改名失败"
        # 文件本来就缺失（含存储文件夹已移出项目）时不改文件名：换了名，「重新指定存储文件夹」就找不回它
        self._conn.execute(
            "UPDATE canvases SET name = ?, filename = ?, updated_at = ? WHERE id = ?",
            (text, filename, _now(), canvas_id),
        )
        return {"canvas": self._canvas_entry(self._canvas_row(canvas_id)), "file_error": file_error}

    @_synchronized
    def relocate_canvas(self, canvas_id: str, storage_path: str) -> Dict[str, Any]:
        """缺失画布的恢复入口：只改索引的 storage_path，不动文件。"""
        row = self._canvas_row(canvas_id)
        paths = self._project_paths(row["project_id"])
        chosen = (storage_path or "").strip()
        if not chosen:
            raise ValidationError("请选择存储文件夹", field="storage_path")
        match = next((path for path in paths if os.path.normcase(path) == os.path.normcase(chosen)), None)
        if match is None:
            raise ValidationError("选择的文件夹不属于这个项目", field="storage_path")
        target = Path(match).expanduser() / ".pjm-harness" / "canvas" / row["filename"]
        if not target.is_file():
            raise ValidationError("所选文件夹里没有找到画布文件 %s" % row["filename"], field="storage_path")
        others = self._conn.execute(
            "SELECT name, storage_path, filename FROM canvases WHERE id != ?", (canvas_id,)
        ).fetchall()
        for other in others:
            if (os.path.normcase(other["storage_path"]) == os.path.normcase(match)
                    and os.path.normcase(other["filename"]) == os.path.normcase(row["filename"])):
                raise ValidationError("该画布文件已被「%s」占用" % other["name"], field="storage_path")
        self._conn.execute(
            "UPDATE canvases SET storage_path = ?, updated_at = ? WHERE id = ?",
            (match, _now(), canvas_id),
        )
        return self._canvas_entry(self._canvas_row(canvas_id), paths)

    @_synchronized
    def delete_canvas(self, canvas_id: str) -> Dict[str, Any]:
        row = self._canvas_row(canvas_id)
        path = self._canvas_file_path(row)
        file_removed = True
        if path is not None:
            if path.exists():
                try:
                    path.unlink()
                except OSError:
                    file_removed = False
            tmp = path.with_name(path.name + ".tmp")
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
        self._conn.execute("DELETE FROM canvases WHERE id = ?", (canvas_id,))
        return {"deleted": True, "file_removed": file_removed, "path": str(path) if path else ""}

    def _canvas_doc_for_write(self, canvas_id: str) -> Dict[str, Any]:
        result = self.read_canvas_doc(canvas_id)
        if result["status"] == "missing":
            raise canvas.CanvasError("画布文件已缺失", kind="missing")
        if result["status"] == "corrupt":
            raise canvas.CanvasError("画布文件已损坏，请检查或移除该画布", kind="corrupt")
        return result["doc"]

    def _check_canvas_ref(self, project_id: str, kind: str, ref_id: str) -> None:
        ref = (ref_id or "").strip()
        if not ref:
            raise ValidationError("请选择要添加的对象", field="ref_id")
        if kind == "item":
            row = self._conn.execute(
                "SELECT 1 FROM work_items WHERE id = ? AND project_id = ? AND deleted_at = ''",
                (ref, project_id),
            ).fetchone()
        elif kind == "case":
            row = self._conn.execute(
                "SELECT 1 FROM test_cases WHERE id = ? AND project_id = ?", (ref, project_id)
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT 1 FROM project_files WHERE id = ? AND project_id = ?", (ref, project_id)
            ).fetchone()
        if row is None:
            raise ValidationError("该对象已不存在或不属于当前项目", field="ref_id")

    @_synchronized
    def add_canvas_node(self, canvas_id: str, kind: str, ref_id: str = "", x: float = 0.0,
                        y: float = 0.0, text: str = "", color: str = "") -> Dict[str, Any]:
        row = self._canvas_row(canvas_id)
        doc = self._canvas_doc_for_write(canvas_id)
        if kind in canvas.REF_KINDS:
            self._check_canvas_ref(row["project_id"], kind, ref_id)
        node_id = "n_%s" % uuid.uuid4().hex
        updated = canvas.add_node(
            doc, kind, ref_id=ref_id, x=x, y=y, text=text, color=color, node_id=node_id
        )
        self.write_canvas_doc(canvas_id, updated)
        return next(node for node in updated["nodes"] if node["id"] == node_id)

    @_synchronized
    def update_canvas_node(self, canvas_id: str, node_id: str, fields: Dict[str, Any]) -> Dict[str, Any]:
        doc = self._canvas_doc_for_write(canvas_id)
        updated = canvas.update_node(doc, node_id, fields)
        self.write_canvas_doc(canvas_id, updated)
        return next(node for node in updated["nodes"] if node["id"] == node_id)

    @_synchronized
    def delete_canvas_node(self, canvas_id: str, node_id: str) -> Dict[str, Any]:
        doc = self._canvas_doc_for_write(canvas_id)
        updated, removed = canvas.remove_node(doc, node_id)
        self.write_canvas_doc(canvas_id, updated)
        return {"deleted": True, "edges_removed": len(removed)}

    @_synchronized
    def add_canvas_edge(self, canvas_id: str, from_id: str, to_id: str) -> Dict[str, Any]:
        doc = self._canvas_doc_for_write(canvas_id)
        edge_id = "e_%s" % uuid.uuid4().hex
        updated = canvas.add_edge(doc, from_id, to_id, edge_id=edge_id)
        self.write_canvas_doc(canvas_id, updated)
        return next(edge for edge in updated["edges"] if edge["id"] == edge_id)

    @_synchronized
    def autodraw_canvas(self, canvas_id: str) -> Dict[str, Any]:
        """自动画图：缺的工单节点补上，工单关系画成带标签的连线；已有的节点与连线不动。"""
        row = self._canvas_row(canvas_id)
        doc = self._canvas_doc_for_write(canvas_id)
        project_id = row["project_id"]
        item_rows = self._conn.execute(
            "SELECT w.id, w.type AS type_key, w.parent_id "
            "FROM work_items w JOIN item_types t ON t.key = w.type "
            "WHERE w.project_id = ? AND COALESCE(w.deleted_at, '') = '' "
            "ORDER BY t.position, t.rowid, w.number",
            (project_id,),
        ).fetchall()
        items = [{"id": item["id"], "type": item["type_key"]} for item in item_rows]
        links = [{
            "from_item_id": item["parent_id"],
            "to_item_id": item["id"],
            "relation_label": canvas.AUTODRAW_PARENT_LABEL,
        } for item in item_rows if (item["parent_id"] or "").strip()]
        for link in self._conn.execute(
            "SELECT from_item_id, to_item_id, relation FROM item_links "
            "WHERE project_id = ? ORDER BY created_at, rowid",
            (project_id,),
        ).fetchall():
            links.append({
                "from_item_id": link["from_item_id"],
                "to_item_id": link["to_item_id"],
                "relation_label": LINK_RELATION_LABELS.get(link["relation"], link["relation"]),
            })
        # 用例只取「至少挂在本项目一条未删工单上」的那些，否则整个用例库都会堆到画布上
        case_rows = self._conn.execute(
            "SELECT c.id, c.number FROM test_cases c "
            "WHERE c.project_id = ? AND EXISTS ("
            "SELECT 1 FROM work_item_cases l JOIN work_items w ON w.id = l.item_id "
            "WHERE l.case_id = c.id AND w.project_id = ? AND COALESCE(w.deleted_at, '') = '') "
            "ORDER BY c.number",
            (project_id, project_id),
        ).fetchall()
        cases = [{"id": case["id"], "number": case["number"]} for case in case_rows]
        case_links = [{"item_id": link["item_id"], "case_id": link["case_id"]}
                      for link in self._conn.execute(
                          "SELECT l.item_id, l.case_id FROM work_item_cases l "
                          "JOIN work_items w ON w.id = l.item_id "
                          "WHERE w.project_id = ? AND COALESCE(w.deleted_at, '') = '' "
                          "ORDER BY l.created_at, l.rowid",
                          (project_id,),
                      ).fetchall()]
        result = canvas.plan_autodraw(doc, items, links, cases=cases, case_links=case_links)
        self.write_canvas_doc(canvas_id, result["doc"])
        return result

    @_synchronized
    def delete_canvas_edge(self, canvas_id: str, edge_id: str) -> Dict[str, Any]:
        doc = self._canvas_doc_for_write(canvas_id)
        updated = canvas.remove_edge(doc, edge_id)
        self.write_canvas_doc(canvas_id, updated)
        return {"deleted": True}

    @_synchronized
    def set_canvas_edge_label(self, canvas_id: str, edge_id: str, label: str = "") -> Dict[str, Any]:
        doc = self._canvas_doc_for_write(canvas_id)
        updated = canvas.set_edge_label(doc, edge_id, label)
        self.write_canvas_doc(canvas_id, updated)
        return next(edge for edge in updated["edges"] if edge["id"] == edge_id)

    @_synchronized
    def save_canvas_view(self, canvas_id: str, zoom: float, pan_x: float, pan_y: float) -> Dict[str, Any]:
        doc = self._canvas_doc_for_write(canvas_id)
        updated = canvas.set_view(doc, zoom, pan_x, pan_y)
        self.write_canvas_doc(canvas_id, updated)
        return {"saved": True}

    @_synchronized
    def canvas_ref_summaries(self, project_id: str,
                             ids_by_kind: Dict[str, Iterable[str]]) -> Dict[str, Dict[str, Dict[str, Any]]]:
        """按 id 批量取三类实体的摘要（工单不过滤软删，带 deleted 标记）。"""
        def ids_of(kind: str) -> List[str]:
            return [str(value) for value in (ids_by_kind.get(kind) or []) if str(value).strip()]

        result: Dict[str, Dict[str, Dict[str, Any]]] = {"item": {}, "case": {}, "file": {}}
        item_ids = ids_of("item")
        if item_ids:
            rows = self._conn.execute(
                "SELECT w.id, w.number, w.title, w.deleted_at, t.prefix AS type_prefix, "
                "t.color AS type_color "
                "FROM work_items w JOIN item_types t ON t.key = w.type "
                "WHERE w.project_id = ? AND w.id IN (%s)" % ",".join("?" * len(item_ids)),
                (project_id, *item_ids),
            ).fetchall()
            for row in rows:
                label = "%s-%03d" % (row["type_prefix"] or "", row["number"])
                result["item"][row["id"]] = {
                    "label": label,
                    "title": row["title"],
                    "summary": "%s %s" % (label, row["title"]),
                    "deleted": bool((row["deleted_at"] or "").strip()),
                    "color": (row["type_color"] or ""),
                }
        case_ids = ids_of("case")
        if case_ids:
            rows = self._conn.execute(
                "SELECT id, number, title FROM test_cases WHERE project_id = ? AND id IN (%s)"
                % ",".join("?" * len(case_ids)),
                (project_id, *case_ids),
            ).fetchall()
            for row in rows:
                label = "TC-%03d" % row["number"]
                result["case"][row["id"]] = {
                    "label": label,
                    "title": row["title"],
                    "summary": "%s %s" % (label, row["title"]),
                    "deleted": False,
                }
        file_ids = ids_of("file")
        if file_ids:
            rows = self._conn.execute(
                "SELECT id, vpath FROM project_files WHERE project_id = ? AND id IN (%s)"
                % ",".join("?" * len(file_ids)),
                (project_id, *file_ids),
            ).fetchall()
            for row in rows:
                name = (row["vpath"] or "").rsplit("/", 1)[-1]
                result["file"][row["id"]] = {
                    "label": name,
                    "title": name,
                    "summary": name,
                    "deleted": False,
                    # 资料类型按扩展名现算（不落库）：画布上的图片节点据此显示缩略图
                    "kind": file_kind(row["vpath"]),
                }
        return result

