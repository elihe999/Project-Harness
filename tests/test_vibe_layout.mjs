// 用假 DOM 沙箱直接执行 app.js 里的模板卡片与工具列表函数，验证交互逻辑（不开浏览器/窗口）。
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const SRC = fs.readFileSync(path.join(ROOT, 'project_harness', 'web', 'app.js'), 'utf8');

class FakeClassList {
  constructor() { this.set = new Set(); }
  add(...items) { items.forEach((x) => this.set.add(x)); }
  remove(...items) { items.forEach((x) => this.set.delete(x)); }
  contains(x) { return this.set.has(x); }
  toggle(x, force) {
    const on = force === undefined ? !this.set.has(x) : Boolean(force);
    if (on) this.set.add(x); else this.set.delete(x);
    return on;
  }
}

function matchSelector(el, selector) {
  if (el.tagName === 'INPUT' && selector === 'input[name="vibe-template"]:checked') {
    return el.name === 'vibe-template' && el.checked;
  }
  if (selector === 'input') return el.tagName === 'INPUT';
  if (selector === 'input[type="radio"]') return el.tagName === 'INPUT' && el.type === 'radio';
  if (selector === 'li.vibe-tool-item') return el.tagName === 'LI' && el.classList.contains('vibe-tool-item');
  if (selector === '.vibe-template-card') return el.classList.contains('vibe-template-card');
  if (selector === '.button__label') return el.classList.contains('button__label');
  const m = selector.match(/^input\[value="([^"]+)"\]$/);
  if (m) return el.tagName === 'INPUT' && el.value === m[1];
  return false;
}

class FakeEl {
  constructor(tag = 'div') {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.classList = new FakeClassList();
    this.dataset = {};
    this.attributes = {};
    this.textContent = '';
    this.value = '';
    this.name = '';
    this.type = '';
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
  }
  get className() { return Array.from(this.classList.set).join(' '); }
  set className(value) {
    this.classList.set = new Set(String(value || '').split(/\s+/).filter(Boolean));
  }
  append(...nodes) { for (const n of nodes) { this.children.push(n); n.parentNode = this; } }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k]; }
  _walk() {
    const out = [];
    for (const c of this.children) out.push(c, ...c._walk());
    return out;
  }
  querySelectorAll(sel) { return this._walk().filter((n) => matchSelector(n, sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

function makeSandbox(promptTemplates) {
  const tplStart = SRC.indexOf('/** vibe 对话框的模板卡片列表');
  const tplEnd = SRC.indexOf('// ── vibe 对话框右侧');
  const toolStart = SRC.indexOf('function renderVibeTools(');
  const toolEnd = SRC.indexOf('/** 用户点「刷新」');
  assert.ok(tplStart > 0 && tplEnd > tplStart, '模板函数切片存在');
  assert.ok(toolStart > 0 && toolEnd > toolStart, '工具函数切片存在');

  const el = {
    vibeTemplate: new FakeEl('div'),
    vibePrompt: new FakeEl('textarea'),
    vibeTools: new FakeEl('ul'),
    vibeToolsToggle: new FakeEl('button'),
  };
  const toggleLabel = new FakeEl('span');
  toggleLabel.classList.add('button__label');
  el.vibeToolsToggle.append(toggleLabel);

  const state = {
    vibeTemplateSeq: 0,
    vibeTemplateId: '',
    vibeToolsExpanded: false,
    vibeItemId: 'item-1',
    vibeActiveTask: null,
    promptTemplates,
  };
  const pendingCalls = [];
  const sandbox = {
    document: { createElement: (tag) => new FakeEl(tag) },
    el,
    state,
    defaultPromptTemplateId: () => (promptTemplates[0] ? promptTemplates[0].id : ''),
    call: (method, ...args) => new Promise((resolve) => pendingCalls.push({ method, args, resolve })),
    showVibeError: () => {},
  };
  sandbox.globalThis = sandbox;
  vm.runInNewContext(
    `${SRC.slice(tplStart, tplEnd)}\n${SRC.slice(toolStart, toolEnd)}\n` +
      'globalThis.__fns = { buildVibeTemplateOptions, selectedVibeTemplateId, syncVibeTemplateSelectionState, ' +
      'onVibeTemplateChange, renderVibeTools, syncVibeToolSelectionState, toggleVibeToolsExpanded };',
    sandbox,
  );
  return { el, state, pendingCalls, fns: sandbox.__fns };
}

test('模板卡片列表渲染、选中态同步与乱序响应保护', async () => {
  const templates = [
    { id: 't1', name: '需求默认', builtin: true, content: '默认正文' },
    { id: 't2', name: '精简执行', builtin: false, content: '精简正文' },
  ];
  const { el, state, pendingCalls, fns } = makeSandbox(templates);

  fns.buildVibeTemplateOptions({ type: 'requirement', prompt_template_id: 't1' });
  const cards = el.vibeTemplate.querySelectorAll('.vibe-template-card');
  assert.equal(cards.length, 2);
  assert.equal(el.vibeTemplate.querySelectorAll('select').length, 0);
  assert.equal(fns.selectedVibeTemplateId(), 't1');
  assert.equal(state.vibeTemplateId, 't1');
  assert.equal(cards[0].classList.contains('is-selected'), true);
  assert.equal(cards[1].classList.contains('is-selected'), false);

  // 快速连点 t2、再点回 t1：先发后到的响应不能覆盖后发先到的结果
  const radios = el.vibeTemplate.querySelectorAll('input[name="vibe-template"]:checked');
  assert.equal(radios.length, 1);

  const allRadios = cards.map((c) => c.querySelector('input[type="radio"]'));
  allRadios[0].checked = false;
  allRadios[1].checked = true;
  const p2 = fns.onVibeTemplateChange();
  allRadios[1].checked = false;
  allRadios[0].checked = true;
  const p1 = fns.onVibeTemplateChange();

  assert.equal(pendingCalls.length, 2);
  pendingCalls[1].resolve({ ok: true, content: 't1 渲染结果' });
  await p1;
  pendingCalls[0].resolve({ ok: true, content: 't2 过期渲染结果' });
  await p2;

  assert.equal(el.vibePrompt.value, 't1 渲染结果');
  assert.equal(fns.selectedVibeTemplateId(), 't1');
  assert.equal(cards[0].classList.contains('is-selected'), true);
  assert.equal(cards[1].classList.contains('is-selected'), false);
});

test('工具选中后未选项在收起态隐藏，底部箭头控制展开全部与收起', () => {
  const { el, state, fns } = makeSandbox([]);
  const tools = [
    { key: 'opencode', name: 'opencode', installed: true, version: 'v2.6.7' },
    { key: 'atomcode', name: 'AtomCode', installed: true, version: '5.3' },
    { key: 'cursor', name: 'Cursor CLI', installed: false },
    { key: 'codex', name: 'Codex', installed: true, version: '0.1' },
  ];
  fns.renderVibeTools(tools, 'atomcode');

  const items = el.vibeTools.querySelectorAll('li.vibe-tool-item');
  assert.equal(items.length, 3); // 未安装的 cursor 不显示
  const hidden = () => items.filter((li) => li.classList.contains('is-hidden'));
  const selected = () => items.filter((li) => li.classList.contains('is-selected'));

  assert.equal(selected().length, 1);
  assert.equal(selected()[0].querySelector('input').value, 'atomcode');
  assert.equal(hidden().length, 2); // 其余 2 个已安装未选工具收起隐藏
  assert.equal(el.vibeToolsToggle.hidden, false);
  assert.equal(el.vibeToolsToggle.getAttribute('aria-expanded'), 'false');
  assert.equal(el.vibeToolsToggle.querySelector('.button__label').textContent, '展开全部工具');

  fns.toggleVibeToolsExpanded();
  assert.equal(state.vibeToolsExpanded, true);
  assert.equal(hidden().length, 0);
  assert.equal(el.vibeToolsToggle.getAttribute('aria-expanded'), 'true');
  assert.equal(el.vibeToolsToggle.querySelector('.button__label').textContent, '收起其他工具');

  // 展开态切换选中新工具（都可见）-> 再点收起，只留新选中的工具可见，其余含旧选中项都隐藏
  const radios = el.vibeTools.querySelectorAll('input[type="radio"]');
  radios.forEach((r) => { r.checked = r.value === 'codex'; });
  fns.syncVibeToolSelectionState();
  assert.equal(hidden().length, 0);
  fns.toggleVibeToolsExpanded();
  assert.equal(selected().length, 1);
  assert.equal(hidden().length, 2);
  assert.equal(selected()[0].classList.contains('is-hidden'), false);
  assert.equal(items.find((li) => li.querySelector('input').value === 'atomcode').classList.contains('is-hidden'), true);

  // 只剩 1 个已安装工具时没有未选项，展开/收起按钮隐藏
  fns.renderVibeTools([tools[0]], 'opencode');
  assert.equal(el.vibeToolsToggle.hidden, true);
  assert.equal(el.vibeTools.querySelectorAll('li.vibe-tool-item.is-hidden').length, 0);
});
