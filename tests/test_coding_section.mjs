import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const appJs = fs.readFileSync(
  path.join(__dirname, '..', 'project_harness', 'web', 'app.js'),
  'utf8',
);
const startMark = '// ── 编码任务分区：纯函数开始';
const endMark = '// ── 编码任务分区：纯函数结束';
const start = appJs.indexOf(startMark);
const end = appJs.indexOf(endMark);
assert.ok(start !== -1 && end > start, 'pure helper markers must exist in app.js');

const code = appJs.slice(start, end) + `
;({ codingTaskBucket, filterCodingTasks, formatCodingDuration, formatTokenCount, trimCodingLog, codingTaskTone });
`;
const helpers = vm.runInNewContext(code, {}, { timeout: 2000 });

test('codingTaskBucket maps every terminal and active status', () => {
  const b = helpers.codingTaskBucket;
  assert.equal(b({ status: 'queued' }), 'active');
  assert.equal(b({ status: 'running' }), 'active');
  assert.equal(b({ status: 'running', active: true }), 'active');
  assert.equal(b({ status: 'succeeded' }), 'succeeded');
  assert.equal(b({ status: 'failed' }), 'failed');
  assert.equal(b({ status: 'timeout' }), 'failed');
  assert.equal(b({ status: 'lost' }), 'failed');
  assert.equal(b({ status: 'cancelled' }), 'cancelled');
  assert.equal(b({}), 'cancelled');
});

test('filterCodingTasks prioritizes active rows without mutating input or breaking stability', () => {
  const input = [
    { id: 'd1', status: 'succeeded', tool_key: 'atomcode' },
    { id: 'r1', status: 'running', tool_key: 'atomcode' },
    { id: 'c1', status: 'cancelled', tool_key: 'claude' },
    { id: 'q1', status: 'queued', tool_key: 'claude' },
    { id: 'f1', status: 'timeout', tool_key: 'atomcode' },
  ];
  const snapshot = input.map((t) => t.id).join(',');
  assert.deepEqual(Array.from(helpers.filterCodingTasks(input, 'all', ''), (t) => t.id),
    ['r1', 'q1', 'd1', 'c1', 'f1']);
  assert.equal(input.map((t) => t.id).join(','), snapshot);
  assert.deepEqual(Array.from(helpers.filterCodingTasks(input, 'active', ''), (t) => t.id), ['r1', 'q1']);
  assert.deepEqual(Array.from(helpers.filterCodingTasks(input, 'failed', ''), (t) => t.id), ['f1']);
  assert.deepEqual(Array.from(helpers.filterCodingTasks(input, 'active', 'claude'), (t) => t.id), ['q1']);
  assert.deepEqual(Array.from(helpers.filterCodingTasks(input, 'active', 'codex'), (t) => t.id), []);
  assert.deepEqual(Array.from(helpers.filterCodingTasks(null, 'all', '')), []);
});

test('formatCodingDuration formats Chinese compact durations', () => {
  const fmt = helpers.formatCodingDuration;
  assert.equal(fmt('2026-12-30 10:00:00', '2026-12-30 10:00:45'), '45秒');
  assert.equal(fmt('2026-12-30 10:00:00', '2026-12-30 10:03:21'), '3分21秒');
  assert.equal(fmt('2026-12-30 10:00:00', '2026-12-30 11:01:09'), '1时01分');
  assert.equal(fmt('2026-12-30 10:00:00', '2026-12-30 09:59:00'), '0秒');
  assert.equal(fmt('', '2026-12-30 10:00:00'), '—');
  const now = new Date('2026-12-30T10:02:05').getTime();
  assert.equal(fmt('2026-12-30 10:00:00', '', now), '2分05秒');
});

test('formatTokenCount and trimCodingLog', () => {
  const f = helpers.formatTokenCount;
  assert.equal(f(0), '0');
  assert.equal(f(999), '999');
  assert.equal(f(1500), '1.5k');
  assert.equal(f(2000), '2k');
  assert.equal(f(4744533), '4.7M');
  assert.equal(helpers.trimCodingLog('abcdef', 3), 'def');
  assert.equal(helpers.trimCodingLog('ab', 3), 'ab');
});

test('codingTaskTone reuses existing pill tones only', () => {
  const tone = helpers.codingTaskTone;
  assert.equal(tone({ status: 'running' }), 'busy');
  assert.equal(tone({ status: 'queued' }), '');
  assert.equal(tone({ status: 'failed' }), 'urgent');
  assert.equal(tone({ status: 'lost' }), 'urgent');
  assert.equal(tone({ status: 'succeeded' }), '');
  assert.equal(tone({ status: 'cancelled' }), '');
});

class FakeEl {
  constructor(tag = 'div') {
    this.tagName = tag;
    this.textContent = '';
    this.hidden = false;
    this.className = '';
    this.dataset = {};
    this.attrs = {};
    this.children = [];
    this.type = '';
    this.value = '';
    this.title = '';
    this.disabled = false;
    this.scrollHeight = 100;
    this.scrollTop = 0;
    this.clientHeight = 50;
    this.replaceCalls = 0;
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; this.replaceCalls += 1; }
  setAttribute(name, val) { this.attrs[name] = String(val); }
  querySelectorAll() { return this._qsa || []; }
}

function buildFilterButtons() {
  return ['all', 'active', 'succeeded', 'failed', 'cancelled'].map((key) => {
    const btn = new FakeEl('button');
    btn.dataset.codingFilter = key;
    return btn;
  });
}

test('renderCodingSection renders cards, AtomCode progress and empty state in a DOM sandbox', () => {
  const filterButtons = buildFilterButtons();
  const ids = [
    'codingCount', 'codingFilter', 'codingToolFilter', 'codingToolbarHint', 'codingError',
    'codingErrorText', 'codingRows', 'codingBlank', 'codingBlankTitle', 'codingBlankText',
    'codingDetailEmpty', 'codingDetailBody', 'codingDetailTitle', 'codingDetailStatus',
    'codingOpenTerminal', 'codingOpenItem', 'codingCancel', 'codingDelete', 'codingDetailMeta',
    'codingDetailPath', 'codingDetailError', 'codingAgent', 'codingAgentTitle', 'codingAgentPhase', 'codingAgentAsk',
    'codingAgentTodos', 'codingAgentTool', 'codingAgentUsage', 'codingAgentReply', 'codingLogHint',
    'codingSessionId', 'codingLogPre', 'terminalDialog',
  ];
  const el = {};
  for (const id of ids) el[id] = new FakeEl();
  el.codingFilter._qsa = filterButtons;
  el.terminalDialog.open = false;

  const timers = [];
  const sandbox = {
    state: {
      projectId: 'p1',
      section: 'coding',
      page: 'items',
      view: 'project',
      coding: {
        tasks: [], selectedId: '', visibleIds: [], filter: 'all', tool: '', limit: 200,
        error: '', loadedProjectId: '', progress: null, logCursor: 0, logText: '',
        logTruncated: false, renderedSignature: '', renderedTodoSignature: '',
      },
    },
    el,
    document: { createElement: (tag) => new FakeEl(tag) },
    setTimeout: (fn) => { timers.push(fn); return timers.length; },
    clearTimeout: () => {},
    reportError: () => {},
    toast: () => {},
    confirmDialog: async () => false,
    openCodingTaskDialog: async () => {},
  };
  vm.createContext(sandbox);
  vm.runInContext(
    appJs.slice(start, appJs.indexOf('// ── 渲染：测试')),
    sandbox,
    { timeout: 2000 },
  );

  sandbox.state.coding.tasks = [
    {
      id: 't2', status: 'succeeded', status_label: '已完成', tool_key: 'claude', attempt: 1,
      item_label: 'BUG-002 登录报错', started_at: '2026-12-30 09:00:00',
      finished_at: '2026-12-30 09:01:00', active: false,
    },
    {
      id: 't1', status: 'running', status_label: '运行中', tool_key: 'atomcode', attempt: 1,
      item_label: 'REQ-001 登录接口', started_at: '2026-12-30 10:00:00',
      agent_session_id: 'f916c5fb-1735-4f85-bde1-95c3f62b98e4', active: true, norm_path: 'D:/p',
    },
  ];
  sandbox.reconcileCodingSelection();
  sandbox.state.coding.progress = {
    phase: 'waiting_approval', phase_label: '等待审批', pending_question: '允许写文件吗？',
    todos: [
      { content: '读代码', status: 'completed' },
      { content: '改接口', status: 'in_progress' },
      { content: '跑测试', status: 'pending' },
    ],
    turn: 3,
    usage: { prompt: 1500, completion: 200, cached: 0 },
    last_tool: { name: 'edit_file', summary: 'a.py' },
    last_assistant: '需要确认后再继续',
  };
  sandbox.state.coding.logText = 'line1\nline2';

  sandbox.renderCodingSection();
  assert.equal(sandbox.state.coding.selectedId, 't1', 'active task selected first');
  assert.equal(el.codingDetailBody.hidden, false);
  assert.equal(el.codingDetailEmpty.hidden, true);
  assert.equal(el.codingDetailTitle.textContent, 'REQ-001 登录接口');
  assert.equal(el.codingCancel.hidden, false);
  assert.equal(el.codingDelete.hidden, true);
  assert.equal(el.codingAgent.hidden, false);
  assert.equal(el.codingAgentTitle.textContent, 'AtomCode 会话进度');
  assert.equal(el.codingAgentPhase.dataset.tone, 'busy');
  assert.equal(el.codingAgentTodos.children.length, 3);
  assert.match(el.codingAgentAsk.textContent, /允许写文件吗？/);
  assert.match(el.codingAgentUsage.textContent, /1\.5k/);
  assert.equal(el.codingLogPre.textContent, 'line1\nline2');
  assert.equal(el.codingRows.children.length, 2);

  // 签名不变时不重建列表 DOM，保住滚动位置
  const callsBefore = el.codingRows.replaceCalls;
  sandbox.renderCodingList();
  assert.equal(el.codingRows.replaceCalls, callsBefore);

  // 切到没有任务的筛选：收敛 selectedId，展示空态
  sandbox.state.coding.filter = 'failed';
  sandbox.reconcileCodingSelection();
  sandbox.renderCodingSection();
  assert.equal(sandbox.state.coding.selectedId, '');
  assert.equal(el.codingBlank.hidden, false);
  assert.equal(el.codingDetailBody.hidden, true);
  assert.equal(el.codingDetailEmpty.hidden, false);

  // 非 AtomCode 任务不展示进度卡
  sandbox.state.coding.filter = 'all';
  sandbox.state.coding.selectedId = 't2';
  sandbox.reconcileCodingSelection();
  sandbox.state.coding.progress = null;
  sandbox.renderCodingSection();
  assert.equal(el.codingAgent.hidden, true);
  assert.equal(el.codingCancel.hidden, true);
  assert.equal(el.codingDelete.hidden, false);

  sandbox.resetCodingSectionState();
  assert.equal(sandbox.state.coding.tasks.length, 0);
});
