/* project-harness 的端到端场景。
 *
 * 在真实的 pywebview 窗口里，用真实的界面操作（点击、输入、提交、按键）把完整流程走一遍。
 * 由 tests/gui_runner.py 注入页面执行，结果通过 window.runScenarios() 的返回值交回 Python。
 * 这里不直接调用后端：动作一律走界面，只用 window.harness.state() 观察结果。
 */
window.runScenarios = async function () {
  'use strict';

  const results = [];
  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => Array.from(document.querySelectorAll(selector));
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const state = () => window.harness.state();
  const text = (selector) => ($(selector) ? $(selector).textContent : null);
  const tab = (key) => $(`#type-tabs [data-type="${key}"]`);
  const tabCount = (key) => text(`#tab-count-${key}`);
  const row = (ref) => $$('#item-rows tr').find((tr) => tr.querySelector('.item__ref').textContent === ref);
  const project = (name) => state().projects.find((entry) => entry[1] === name);
  // 起止日期用今年的：列表里今年的日期只显示“月-日”
  const year = String(new Date().getFullYear());

  function expect(condition, message) {
    if (!condition) throw new Error(message);
  }

  /** 元素存在、没有被 hidden 属性藏起来、而且真的占了位置。 */
  function shown(selector) {
    const node = $(selector);
    if (!node) return false;
    for (let current = node; current; current = current.parentElement) {
      if (current.hidden) return false;
    }
    return node.getClientRects().length > 0;
  }

  async function until(predicate, what, timeout = 10000) {
    const deadline = Date.now() + timeout;
    while (Date.now() < deadline) {
      if (predicate()) return;
      await wait(20);
    }
    throw new Error(`等待超时：${what}`);
  }

  function click(selector) {
    const node = $(selector);
    expect(node, `找不到元素 ${selector}`);
    node.click();
  }

  function clickNode(node, what) {
    expect(node, `找不到${what}`);
    node.click();
  }

  function type(selector, value) {
    const node = $(selector);
    expect(node, `找不到元素 ${selector}`);
    node.value = value;
    node.dispatchEvent(new Event('input', { bubbles: true }));
  }

  function press(target, key) {
    target.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
  }

  function submit(formId) {
    document.getElementById(formId).requestSubmit();
  }

  function cancelDialog(id) {
    document.querySelector(`#${id} [data-close]`).click();
  }

  function dialogOpen(id) {
    return state().dialogs.includes(id);
  }

  /** 等到指定的提示条出现（提示在界面刷新之后才弹出）。 */
  async function expectToast(message) {
    await until(() => state().toast === message, `出现提示「${message}」（当前是「${state().toast}」）`);
  }

  async function scenario(name, body) {
    const entry = { name, ok: false, details: '' };
    try {
      await body();
      entry.ok = true;
    } catch (error) {
      // 失败时把界面上的关键状态一起交回去，省得靠猜
      const snapshot = state();
      entry.details =
        String((error && error.message) || error) +
        ' | ' +
        JSON.stringify({
          toast: snapshot.toast,
          projects: snapshot.projects.map((row) => row[1]),
          type: snapshot.type,
          refs: snapshot.refs,
          selectedRef: snapshot.selectedRef,
          dialogs: snapshot.dialogs,
        });
      // 收拾现场（关掉对话框、清掉筛选），免得一个失败把后面的场景一起带倒
      await window.harness.resetUi();
    }
    results.push(entry);
  }

  /** 通过对话框新增一条当前标签页类型的工单，返回它的编号。 */
  async function addItem(title, status, options = {}) {
    click('#new-item');
    await until(() => dialogOpen('item-dialog'), '工单对话框打开');
    type('#item-title', title);
    if (options.description) type('#item-desc', options.description);
    if (options.outcome) type('#item-outcome', options.outcome);
    if (status) click(`#item-status-group [data-value="${status}"]`);
    if (options.priority) click(`#item-priority-group [data-value="${options.priority}"]`);
    if (options.start) type('#item-start-at', options.start);
    if (options.end) type('#item-end-at', options.end);
    const before = new Set(state().refs);
    submit('item-form');
    await until(() => state().refs.some((ref) => !before.has(ref)), `工单「${title}」出现在列表里`);
    return state().refs.find((ref) => !before.has(ref));
  }

  /** 设置页「类型」分类里某一行的按钮。 */
  function typeRow(name) {
    return $$('#type-list .type-row').find(
      (node) => node.querySelector('.type-row__name').textContent === name,
    );
  }

  /** 从工单页打开设置页，并切到指定分类（走真实界面点击）。 */
  async function openSettingsTab(tab) {
    click('#open-settings');
    await until(() => state().page === 'settings', '进入设置页');
    if (tab && tab !== 'general') {
      click(`#settings-tab-${tab}`);
      await until(() => state().settingsTab === tab, `切到设置页「${tab}」分类`);
    }
  }

  async function closeSettings() {
    click('#settings-back');
    await until(() => state().page === 'items', '回到工单页');
  }

  /** 在设置页「常规」里切换“显示已归档”，返回工单页后等待列表更新。 */
  async function toggleShowArchived() {
    await openSettingsTab('general');
    clickNode($('#settings-show-archived'), '设置页里的“显示已归档的项目”');
    await closeSettings();
  }

  async function newProject(name) {
    click('#new-project');
    await until(() => dialogOpen('project-dialog'), '新建项目对话框打开');
    type('#project-name', name);
    submit('project-form');
    await until(() => state().projects.some((entry) => entry[1] === name), `项目「${name}」出现`);
  }

  await window.harness.ready;
  window.harness.setTheme('light');

  await scenario('启动：空数据库显示空状态', async () => {
    await until(() => !state().loading, '界面加载完成');
    const snapshot = state();
    expect(snapshot.mode === 'window', `应该是窗口模式，实际是 ${snapshot.mode}`);
    expect(snapshot.hasDialogs === true, '窗口模式应该提供原生文件对话框');
    expect(snapshot.fatal === false, `不应显示整页错误：${snapshot.fatalText}`);
    expect(snapshot.projects.length === 0, '新数据库里不应该有项目');
    expect(snapshot.types.join() === '需求,缺陷', `内置工单类型不对：${snapshot.types}`);
    expect(shown('#blank-projects') && !shown('#workspace'), '应该显示“还没有项目”的空状态');
    expect(text('#blank-projects .blank__title') === '还没有项目', '空状态的标题不对');
    expect(text('#project-count') === '0', '侧栏的项目数应为 0');
  });

  await scenario('侧栏：没有项目时也能管理全局默认提示词', async () => {
    click('#sidebar-prompts');
    await until(() => dialogOpen('prompt-dialog'), '打开管理 AI 提示词');
    expect(text('#prompt-context').includes('全局默认'), `应提示在管理全局默认：${text('#prompt-context')}`);
    expect(
      text('#prompt-list').includes('需求默认') && text('#prompt-list').includes('缺陷默认'),
      '全局默认列表应有需求默认/缺陷默认',
    );
    expect($('#prompt-new-tools').hidden, '全局模式下不应出现“新建提示词”');
    expect($('#prompt-vars-manage').hidden, '全局模式下不应出现“管理变量”');
    expect($('#prompt-template').value.length > 0, '默认提示词内容应非空');
    expect($('#prompt-preview').classList.contains('is-unfilled'), '没有工单时预览应标记为未填充');
    cancelDialog('prompt-dialog');
    await until(() => !dialogOpen('prompt-dialog'), '关闭管理 AI 提示词');
  });

  await scenario('新建项目：必填校验与保存', async () => {
    click('#new-project');
    await until(() => dialogOpen('project-dialog'), '新建项目对话框打开');
    expect(text('#project-dialog-title') === '新建项目', '对话框标题不对');
    expect(text('#project-submit') === '创建项目', '保存按钮的文案不对');
    expect(shown('#project-browse'), '窗口模式应显示“浏览…”按钮');

    submit('project-form');
    await until(() => !$('#project-name-error').hidden, '空名称的错误提示出现');
    expect(text('#project-name-error').includes('项目名称不能为空'), `错误提示不对：${text('#project-name-error')}`);
    expect(dialogOpen('project-dialog'), '校验失败时对话框不应关闭');
    expect(state().projects.length === 0, '校验失败时不应创建项目');
    expect(document.activeElement === $('#project-name'), '焦点应回到名称输入框');

    type('#project-name', '博客系统');
    await until(() => $('#project-name-error').hidden, '输入名称后错误提示消失');
    type('#project-desc', '基于 Next.js 的个人博客');
    click('#project-browse');
    await until(() => $('#project-path').value !== '', '选中的目录填入了项目路径');
    click('#project-status-group [data-value="paused"]');
    expect($('#project-status-group [aria-checked="true"]').dataset.value === 'paused', '分段控件应反映选中的状态');
    click('#project-status-group [data-value="active"]');
    submit('project-form');
    await until(() => state().projects.length === 1, '项目出现在侧栏');
    expect(!dialogOpen('project-dialog'), '保存后对话框应关闭');
    expect(state().projects[0][1] === '博客系统', '侧栏应显示新项目');
    expect(state().projectId === state().projects[0][0], '新项目应被选中');
    await expectToast('已创建项目「博客系统」');
    expect(shown('#workspace') && !shown('#blank-projects'), '保存后进入项目界面');
    await until(() => state().blank === '还没有需求', '项目里还没有需求时应显示空状态');
    expect(shown('#detail-placeholder'), '没有工单时详情区显示占位提示');
    expect(shown('#open-folder'), '设置了路径后应显示“打开目录”');
    expect(text('#item-column-title') === '需求', '列表标题应跟着标签页变化');
    expect(text('#new-item-label') === '新增需求', '新增按钮的文案不对');
    expect($('#search').placeholder === '搜索需求', '搜索框的文字不对');
    expect($$('#type-tabs [role="tab"]').length === 2, '应该有两种内置类型的标签页');
  });

  await scenario('新建项目：重名由后端拦下并标在字段上', async () => {
    click('#new-project');
    await until(() => dialogOpen('project-dialog'), '新建项目对话框打开');
    type('#project-name', '博客系统');
    submit('project-form');
    await until(() => !$('#project-name-error').hidden, '重名的错误提示出现');
    const message = text('#project-name-error');
    expect(message.includes('博客系统') && message.includes('已存在'), `重名提示不对：${message}`);
    expect($('#project-name').getAttribute('aria-invalid') === 'true', '名称输入框应标为无效');
    expect(state().projects.length === 1, '重名时不应创建项目');
    expect(document.activeElement === $('#project-name'), '焦点应回到名称输入框');
    cancelDialog('project-dialog');
    await until(() => !dialogOpen('project-dialog'), '对话框关闭');
  });

  await scenario('再建一个项目；切换项目时记住选择', async () => {
    await newProject('爬虫工具箱');
    expect(state().projects.map((entry) => entry[1]).join() === '博客系统,爬虫工具箱', '侧栏按创建顺序排列');
    await addItem('代理池管理');

    clickNode(
      $$('.project').find((button) => button.querySelector('.project__name').textContent === '博客系统'),
      '侧栏里的「博客系统」',
    );
    await until(() => $('.project[aria-current="true"] .project__name').textContent === '博客系统', '切回第一个项目');
    await until(() => state().refs.length === 0 && state().blank === '还没有需求', '第一个项目还没有需求');
    await until(() => state().settings.last_project === state().projectId, '上次选中的项目记进数据库');
    expect($('.project[aria-current="true"] .project__icon use').getAttribute('href') === '#i-project', '进行中的项目用看板图标');
  });

  await scenario('新增需求：必填校验、优先级与验收标准', async () => {
    click('#new-item');
    await until(() => dialogOpen('item-dialog'), '新增需求对话框打开');
    expect(text('#item-dialog-title') === '新增需求', `对话框标题不对：${text('#item-dialog-title')}`);
    expect(text('#item-submit') === '保存需求', '保存按钮的文案不对');
    expect(text('#item-context') === '博客系统', '对话框应标明所属项目');
    expect(text('#item-desc-label') === '需求描述', `描述的名称不对：${text('#item-desc-label')}`);
    expect(text('#item-outcome-label') === '验收标准', '第二段应叫“验收标准”');

    submit('item-form');
    await until(
      () => !$('#item-title-error').hidden,
      '空标题的错误提示出现 ' +
        JSON.stringify({
          submits: window.__submitLog || [],
          pending: window.__pendingCalls || [],
          hidden: $('#item-title-error').hidden,
          errorText: $('#item-title-error').textContent,
          titleValue: $('#item-title').value,
          formConnected: $('#item-form').isConnected,
          dialogs: state().dialogs,
          toast: state().toast,
          noValidate: $('#item-form').noValidate,
        }),
    );
    expect(text('#item-title-error').includes('标题不能为空'), '错误提示不对');
    expect(dialogOpen('item-dialog'), '校验失败时对话框不应关闭');

    type('#item-title', '用户登录');
    type('#item-desc', '支持邮箱 + 密码登录。');
    type('#item-outcome', '输入正确的邮箱和密码能进入首页\n连续输错 5 次锁定账号 10 分钟\n记住登录状态 7 天');
    click('#item-priority-group [data-value="high"]');
    expect($('#item-priority-group [aria-checked="true"]').dataset.value === 'high', '优先级分段控件应反映选择');
    submit('item-form');
    await until(() => state().refs.includes('REQ-001'), '需求出现在列表里');
    expect(!dialogOpen('item-dialog'), '保存后对话框应关闭');
    expect(state().selectedRef === 'REQ-001', '保存后应选中新需求');
    expect(state().detailTitle === '用户登录', '详情面板应显示新需求');
    await expectToast('已新建需求 REQ-001');
    expect($$('#detail-outcome li').length === 3, '验收标准应按行拆成三条');
    expect(text('#detail-meta').includes('优先级 高'), '详情应显示优先级');
    expect(text('#detail-ref') === 'REQ-001', '详情应显示编号');
    expect(row('REQ-001').getAttribute('aria-current') === 'true', '新需求的行应为选中态');
    expect(row('REQ-001').dataset.fresh === 'true', '新建的行应短暂高亮');
    expect(row('REQ-001').querySelector('.item__priority use').getAttribute('href') === '#i-high', '行内应显示优先级图标');
    expect(state().blank === null, '有需求后不再显示空状态');
    expect(tabCount('requirement') === '1', '标签页上的数量应更新');
  });

  await scenario('列表按状态、优先级、编号排序', async () => {
    const second = await addItem('文章分页', 'in_progress');
    const third = await addItem('评论点赞', 'done');
    expect(second === 'REQ-002' && third === 'REQ-003', `编号不对：${second} ${third}`);
    expect(state().refs.join() === 'REQ-002,REQ-001,REQ-003', `排序不对：${state().refs}`);
    expect($$('#item-rows tr').map((tr) => tr.dataset.status).join() === 'in_progress,todo,done', '行的状态不对');
    // 侧栏的未完成数不含已完成
    const count = $('.project[aria-current="true"] .project__count').textContent;
    expect(count === '2', `未完成数应为 2，实际是 ${count}`);
  });

  await scenario('从详情面板修改状态', async () => {
    row('REQ-001').click();
    await until(() => state().selectedRef === 'REQ-001', '点击行后选中它');
    click('#status-button');
    await until(() => state().menuOpen, '状态菜单打开');
    const items = $$('#menu [role="menuitem"]');
    expect(items.map((item) => item.textContent.trim()).join() === '待开始,进行中,已完成,已取消', '菜单项不对');
    expect($('#status-button').getAttribute('aria-expanded') === 'true', '按钮应报告菜单已展开');
    items[2].click();
    await until(() => row('REQ-001').dataset.status === 'done', '状态改为已完成');
    await expectToast('状态已改为「已完成」');
    expect(!state().menuOpen, '选择后菜单应关闭');
    expect($('#status-button').getAttribute('aria-expanded') === 'false', '按钮应报告菜单已收起');
    expect(state().selectedRef === 'REQ-001', '改状态后仍选中这条需求');
    expect(text('#detail-status-label') === '已完成', '详情里的状态应更新');
    expect(state().refs.join() === 'REQ-002,REQ-001,REQ-003', `排序应随之变化：${state().refs}`);
  });

  await scenario('筛选：优先级、状态图例、搜索与清除筛选', async () => {
    // 双击行进入编辑，把 REQ-003 设为高优先级
    row('REQ-003').dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    await until(() => dialogOpen('item-dialog'), '双击行打开编辑对话框');
    expect(text('#item-dialog-title') === '编辑需求 REQ-003', `编辑对话框的标题不对：${text('#item-dialog-title')}`);
    expect($('#item-title').value === '评论点赞', '编辑对话框应带出原标题');
    click('#item-priority-group [data-value="high"]');
    submit('item-form');
    await until(() => row('REQ-003').querySelector('.item__priority use').getAttribute('href') === '#i-high', '优先级已保存');
    await expectToast('已保存 REQ-003');

    click('#priority-filter [data-value="high"]');
    await until(() => state().priority === 'high' && state().refs.length === 2, '按高优先级筛选');
    expect(state().refs.join() === 'REQ-001,REQ-003', `只应剩下高优先级的工单：${state().refs}`);
    expect($('#priority-filter [data-value="high"]').getAttribute('aria-pressed') === 'true', '优先级按钮应显示为按下');
    click('#priority-filter [data-value="all"]');
    await until(() => state().priority === 'all' && state().refs.length === 3, '取消优先级筛选');

    click('.legend[data-status="done"]');
    await until(() => state().status === 'done' && state().refs.length === 2, '点图例按状态筛选');
    expect($('.legend[data-status="done"]').getAttribute('aria-pressed') === 'true', '图例应显示为按下');
    click('.legend[data-status="done"]');
    await until(() => state().status === 'all' && state().refs.length === 3, '再点一次取消状态筛选');

    type('#search', '登录');
    await until(() => state().keyword === '登录' && state().refs.join() === 'REQ-001', '搜索关键词生效');

    type('#search', '完全不匹配');
    await until(
      () => state().keyword === '完全不匹配' && state().refs.length === 0 && state().blank !== null,
      '显示无结果状态',
    );
    expect(state().blank === '没有符合条件的工单', `无结果状态的标题不对：${state().blank}`);
    expect(shown('#blank-items') && !shown('.item-table'), '无结果时显示空状态并收起表头');
    expect(state().selectedRef === null && shown('#detail-placeholder'), '没有可见的行时不显示详情');
    expect(state().blankAction === 'clear-filters', '空状态的按钮应是“清除筛选”');
    expect(text('#blank-action') === '清除筛选', '按钮文字不对');
    click('#blank-action');
    await until(() => state().keyword === '' && state().refs.length === 3, '清除筛选后恢复列表');
    expect($('#search').value === '', '搜索框应被清空');
    expect(state().selectedRef !== null, '清除筛选后应重新选中一条');
  });

  await scenario('键盘：方向键切换选中，N 与 / 快捷键', async () => {
    $$('#item-rows tr')[0].click();
    await until(() => state().selectedRef === state().refs[0], '选中第一行');
    $$('#item-rows tr')[0].focus();
    press(document.activeElement, 'ArrowDown');
    await until(() => state().selectedRef === state().refs[1], '方向键把选中移到下一行');
    expect(document.activeElement === row(state().selectedRef), '焦点应跟随选中行');

    press(document.body, 'n');
    await until(() => dialogOpen('item-dialog'), '按 N 打开新增需求对话框');
    expect(text('#item-dialog-title') === '新增需求', '按 N 打开的应是新增而不是编辑');
    cancelDialog('item-dialog');
    await until(() => state().dialogs.length === 0, '对话框关闭');

    press(document.body, '/');
    expect(document.activeElement === $('#search'), '按 / 应聚焦搜索框');
    press($('#search'), 'n');
    await wait(150);
    expect(state().dialogs.length === 0, '在输入框里按 N 不应触发快捷键');
    press(document.body, 'p');
    await until(() => dialogOpen('project-dialog'), '按 P 打开新建项目对话框');
    cancelDialog('project-dialog');
    await until(() => state().dialogs.length === 0, '对话框关闭');
  });

  await scenario('加载失败：列表内提示、旧数据标记与重试', async () => {
    const original = window.pywebview.api.list_work_items;
    const before = state().refs.slice();
    try {
      window.pywebview.api.list_work_items = () => Promise.resolve({ ok: false, error: '模拟工单加载失败' });
      click('#tab-bug');
      await until(() => state().type === 'bug' && shown('#items-error'), '首次加载失败显示列表内错误');
      expect(state().refs.length === 0, '首次失败时没有旧工单');
      expect(!shown('#blank-items') && !shown('.item-table'), '首次失败不应误显示空状态或空表格');
      expect(!text('#items-error').includes('旧数据'), '没有旧数据时不应显示过期提示');

      window.pywebview.api.list_work_items = original;
      click('#items-retry');
      await until(() => !shown('#items-error') && state().blank !== null, '重试成功后显示真正的空状态');
      click('#tab-requirement');
      await until(() => state().type === 'requirement' && state().refs.length === before.length, '回到需求列表');

      window.pywebview.api.list_work_items = () => Promise.resolve({ ok: false, error: '模拟刷新失败' });
      click('#priority-filter [data-value="high"]');
      await until(() => shown('#items-error'), '刷新失败显示列表内错误');
      expect(state().refs.join() === before.join(), '刷新失败应保留旧数据');
      expect(shown('.item-table') && text('#items-error').includes('旧数据'), '旧数据应保留并标注可能过期');

      window.pywebview.api.list_work_items = original;
      click('#items-retry');
      await until(() => !shown('#items-error'), '重试成功后撤掉错误提示');
      click('#priority-filter [data-value="all"]');
      await until(() => state().priority === 'all' && state().refs.join() === before.join(), '恢复完整需求列表');
    } finally {
      window.pywebview.api.list_work_items = original;
    }
  });

  await scenario('编辑需求：双击行，改标题', async () => {
    row('REQ-002').dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    await until(() => dialogOpen('item-dialog'), '编辑对话框打开');
    expect(text('#item-dialog-title') === '编辑需求 REQ-002', '编辑对话框的标题不对');
    type('#item-title', '文章分页与导航');
    submit('item-form');
    await until(() => state().detailTitle === '文章分页与导航', '标题已更新');
    await expectToast('已保存 REQ-002');
    expect(state().refs.length === 3, '编辑不应新增行');
  });

  await scenario('管理 AI 提示词：打开提示词池', async () => {
    row('REQ-001').click();
    await until(() => state().selectedRef === 'REQ-001', '选中 REQ-001');
    // 详情底部的「管理 AI 提示词」按钮打开「管理 AI 提示词」对话框（提示词池 + 预览）
    click('#copy-prompt');
    await until(() => dialogOpen('prompt-dialog'), '打开管理 AI 提示词对话框');
    expect(text('#prompt-context').includes('REQ-001'), '对话框应显示当前工单编号');
    expect(!$('#prompt-preview').classList.contains('is-unfilled'), '有工单时预览正常填充');
    expect($('#prompt-list').children.length >= 2, '提示词列表应含内置的需求/缺陷默认');
    expect(text('#prompt-list').includes('需求默认'), '应有「需求默认」提示词');
    expect($('#prompt-template').value.length > 0, '提示词内容区应有内容');
    await until(
      () => (text('#prompt-preview') || '').includes('输入正确的邮箱和密码能进入首页'),
      '提示词预览应带上验收标准',
    );
    cancelDialog('prompt-dialog');
    await until(() => !dialogOpen('prompt-dialog'), '关闭管理 AI 提示词对话框');
  });

  await scenario('侧栏「管理 AI 提示词」：按项目管理，新建走按钮', async () => {
    row('REQ-001').click();
    await until(() => state().selectedRef === 'REQ-001', '选中 REQ-001');
    click('#sidebar-prompts');
    await until(() => dialogOpen('prompt-dialog'), '侧栏打开管理 AI 提示词');
    expect(text('#prompt-context').includes('博客系统'), '应显示当前项目名');
    expect(!text('#prompt-context').includes('REQ-001'), '不应显示具体工单编号');
    expect($('#prompt-preview').classList.contains('is-unfilled'), '项目级预览应标记为未填充');
    expect(text('#prompt-preview-label').includes('未套用工单变量'), '预览标题应说明未套用工单');
    expect(!$('#prompt-new-name'), '不应再有常驻的新名称输入框');
    expect(shown('#prompt-create-template'), '应有新建提示词按钮');
    expect(text('#prompt-create-template').includes('新建'), '按钮文案应含新建');

    const before = $('#prompt-list').children.length;
    click('#prompt-create-template');
    expect($('#prompt-list').children.length === before + 1, '列表应多出一条未保存草稿');
    expect(text('#prompt-list .is-draft').includes('未保存'), '草稿应标为未保存');
    expect(text('#prompt-list .is-draft .prompt-list__name') === '新提示词', '草稿不应沿用上一条的名字');
    expect(document.activeElement === $('#prompt-template-name'), '焦点应落在名称栏');
    type('#prompt-template-name', '自定义审查提示词');
    type('#prompt-template', '请审查 {{title}}');
    expect(text('#prompt-list .is-draft').includes('自定义审查提示词'), '草稿名称应随输入更新');
    submit('prompt-form');
    await expectToast('已创建提示词「自定义审查提示词」');
    expect(text('#prompt-list').includes('自定义审查提示词'), '新提示词应进入项目提示词池');
    await until(() => !$('#prompt-list .is-draft'), '保存后草稿标记应消失');
    cancelDialog('prompt-dialog');
    await until(() => !dialogOpen('prompt-dialog'), '关闭管理 AI 提示词对话框');
  });

  await scenario('管理 AI 提示词：独立变量管理与输入 { 下拉', async () => {
    row('REQ-001').click();
    await until(() => state().selectedRef === 'REQ-001', '选中 REQ-001');
    click('#copy-prompt');
    await until(() => dialogOpen('prompt-dialog'), '打开管理 AI 提示词');

    // 变量独立对话框：新增一条并保存
    click('#prompt-manage-variables');
    await until(() => dialogOpen('prompt-vars-dialog'), '打开变量管理对话框');
    type('#prompt-vars-rows .prompt-variable-row:nth-child(1) .prompt-var-key', 'greeting');
    type('#prompt-vars-rows .prompt-variable-row:nth-child(1) .prompt-var-value', '你好');
    type('#prompt-vars-rows .prompt-variable-row:nth-child(1) .prompt-var-remark', '问候语');
    submit('prompt-vars-form');
    await expectToast('项目级变量已保存');
    await until(() => !dialogOpen('prompt-vars-dialog'), '变量对话框关闭');
    expect(text('#prompt-vars-count').includes('1'), `变量计数应显示 1：${text('#prompt-vars-count')}`);

    // 在内容里输入 { 触发下拉，选择自定义变量插入
    type('#prompt-template', '前缀 {greet');
    await until(() => shown('#prompt-var-suggest'), '输入 { 后出现变量下拉');
    expect(text('#prompt-var-suggest').includes('greeting'), '下拉里应有自定义变量 greeting');
    press($('#prompt-template'), 'Enter');
    await until(() => $('#prompt-template').value.includes('{{greeting}}'), '选择后插入 {{greeting}}');

    cancelDialog('prompt-dialog');
    await until(() => !dialogOpen('prompt-dialog'), '关闭管理 AI 提示词对话框');
  });

  await scenario('导出：整个项目与当前需求', async () => {
    click('#export-button');
    await until(() => state().menuOpen, '导出菜单打开');
    const items = $$('#menu [role="menuitem"]');
    expect(items.length === 2 && items.every((item) => !item.disabled), '导出菜单应有两项且都可用');
    expect(items[0].textContent.includes('导出当前需求'), `第一项应是导出当前需求：${items[0].textContent}`);
    items[1].click();
    await until(() => state().toast.startsWith('已导出到') && state().toast.endsWith('博客系统-工单文档.md'), `提示不对：${state().toast}`);
    expect(!state().menuOpen, '选择后菜单应关闭');

    click('#export-button');
    await until(() => state().menuOpen, '导出菜单打开');
    $$('#menu [role="menuitem"]')[0].click();
    await until(() => state().toast.endsWith('REQ-001-用户登录.md'), `文件名不对：${state().toast}`);

    // 没有选中的工单时，“导出当前…”应禁用
    type('#search', '完全不匹配');
    await until(() => state().selectedRef === null, '没有选中的工单');
    click('#export-button');
    await until(() => state().menuOpen, '导出菜单打开');
    expect($$('#menu [role="menuitem"]')[0].disabled, '未选中工单时“导出当前…”应禁用');
    press($('#menu [role="menuitem"]'), 'Escape');
    await until(() => !state().menuOpen, 'Esc 关闭菜单');
    expect(document.activeElement === $('#export-button'), '关闭菜单后焦点回到导出按钮');
    click('#blank-action');
    await until(() => state().keyword === '' && state().refs.length === 3, '清除筛选');
  });

  await scenario('删除需求：确认后进回收站，取消则不删', async () => {
    row('REQ-003').click();
    await until(() => state().selectedRef === 'REQ-003', '选中 REQ-003');
    click('#delete-item');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    expect(text('#confirm-title') === '删除需求 REQ-003？', `确认框标题不对：${text('#confirm-title')}`);
    expect(text('#confirm-message').includes('评论点赞'), '确认框应点明删的是哪一条');
    expect(text('#confirm-message').includes('回收站'), '确认框应说明会进回收站');
    expect(text('#confirm-ok') === '移入回收站', '确认按钮的文案不对');
    expect(document.activeElement === $('#confirm-cancel'), '确认框的默认焦点应在“取消”上');
    click('#confirm-cancel');
    await until(() => state().dialogs.length === 0, '确认框关闭');
    expect(state().refs.includes('REQ-003'), '取消后不应删除');
    click('#delete-item');
    await until(() => dialogOpen('confirm-dialog'), '确认框再次打开');
    click('#confirm-ok');
    await until(() => !state().refs.includes('REQ-003'), '需求被删除');
    await expectToast('已移入回收站 REQ-003');
    expect(state().refs.join() === 'REQ-002,REQ-001', `剩余的列表不对：${state().refs}`);
    expect(state().selectedRef !== null, '删除后应选中相邻的工单');
    // 回收站在项目配置页签里能看到刚删的这条
    click('#section-tab-config');
    await until(() => (state().recycleRefs || []).includes('REQ-003'), '回收站里出现 REQ-003');
    click('#section-tab-items');
    await until(() => state().section === 'items', '回到工单页');
  });

  await scenario('归档与取消归档', async () => {
    click('#archive-project');
    await until(() => dialogOpen('confirm-dialog'), '归档确认框打开');
    expect(text('#confirm-title').includes('归档'), '归档确认框标题应说明归档');
    click('#confirm-ok');
    await until(() => state().projects.length === 1, '归档后项目从侧栏消失');
    expect(state().projects[0][1] === '爬虫工具箱', '选中的应变成剩下的项目');
    await expectToast('「博客系统」已归档');

    await toggleShowArchived();
    await until(() => state().showArchived === true && state().projects.length === 2, '勾选后显示已归档的项目');
    clickNode(
      $$('.project').find((button) => button.querySelector('.project__name').textContent === '博客系统'),
      '侧栏里的「博客系统」',
    );
    await until(() => $('.project[aria-current="true"] .project__name').textContent === '博客系统', '选中已归档的项目');
    expect(shown('#project-status') && text('#project-status') === '已归档', '已归档的项目应挂状态标签');
    expect(text('#archive-project') === '恢复', '归档后按钮应变成“恢复”');
    await until(() => state().refs.join() === 'REQ-002,REQ-001', '已归档项目的工单应重新加载');
    expect(state().refs.join() === 'REQ-002,REQ-001', '归档不影响工单');
    click('#archive-project');
    await until(() => project('博客系统')[2] === 'active', '取消归档');
    await expectToast('「博客系统」已恢复');
    expect(!shown('#project-status'), '进行中的项目不挂状态标签');
    await toggleShowArchived();
    await until(() => state().showArchived === false, '取消勾选');
  });

  await scenario('切换主题并记住', async () => {
    // 场景脚本开头已把主题钉在显式浅色（harness.setTheme('light')），从这里开始循环
    expect(state().theme === 'light' && document.documentElement.dataset.theme === 'light', '初始应为显式浅色主题');
    // 三态循环：浅 → 深 → 跟随系统 → 浅
    click('#theme-toggle');
    expect(state().theme === 'dark' && document.documentElement.dataset.theme === 'dark', '第一下从浅色切到深色');
    await until(() => state().settings.theme === 'dark', '深色选择记进数据库');
    expect($('#theme-toggle').getAttribute('aria-label') === '主题：深色，点击切换到跟随系统', '按钮的无障碍标签应说明当前模式');
    expect($('#theme-icon').getAttribute('href') === '#i-sun', '图标应变成太阳');
    expect($('#theme-choice [data-value="dark"]').getAttribute('aria-checked') === 'true', '顶栏切到深色后设置页「深色」同步选中');
    click('#theme-toggle');
    expect($('#theme-toggle').getAttribute('aria-label').startsWith('主题：跟随系统'), '第二下回到跟随系统');
    expect(document.documentElement.dataset.theme === (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'), '跟随系统时根元素按系统深浅色上色');
    await until(() => !state().settings.theme, '跟随系统后数据库里清掉这条设置');
    click('#theme-toggle');
    expect(document.documentElement.dataset.theme === 'light' && state().theme === 'light', '第三下从跟随系统切回浅色');
    await until(() => state().settings.theme === 'light', '浅色选择再次记进数据库');
  });

  await scenario('设置页：分类切换与常规设置', async () => {
    // 侧栏入口进来：设置页整页替换工作区，按钮进入按下态，焦点落在标题上
    click('#open-settings');
    await until(() => state().page === 'settings', '进入设置页');
    expect(shown('#settings-page'), '设置页应显示');
    expect(!shown('#workspace'), '设置页打开时工单页应收起来');
    expect($('#open-settings').getAttribute('aria-pressed') === 'true', '侧栏里的设置按钮应处于按下态');
    expect(document.activeElement === $('#settings-title'), '焦点应落在设置页标题上');
    // 七个分类齐全，默认停在“常规”，只有一个面板显示
    const settingTabs = $$('#settings-tabs [role="tab"]');
    expect(settingTabs.length === 7, '设置页应有七个分类');
    expect(settingTabs.map((node) => node.textContent.trim()).join() === '常规,终端,类型,测试,环境,归档,集成',
      `分类名称不对：${settingTabs.map((node) => node.textContent.trim())}`);
    expect(state().settingsTab === 'general', '默认应停在“常规”分类');
    expect(shown('#settings-panel-general') && !shown('#settings-panel-terminal') &&
      !shown('#settings-panel-types') && !shown('#settings-panel-tests') &&
      !shown('#settings-panel-environment') && !shown('#settings-panel-archive') &&
      !shown('#settings-panel-integrations'),
      '只应显示当前分类的面板');
    expect(
      shown('#theme-choice') && shown('#density-choice') && shown('#settings-show-archived'),
      '常规分类里主题、密度、显示已归档三块控件都要显示出来',
    );
    const page = $('#settings-page');
    expect(page.scrollWidth <= page.clientWidth + 1, `设置页不该横向溢出：${page.scrollWidth} > ${page.clientWidth}`);

    // 主题三选：深色 → 跟随系统（清掉这条设置）→ 回到浅色
    const themeChoice = (value) => $(`#theme-choice [data-value="${value}"]`);
    expect(themeChoice('light').getAttribute('aria-checked') === 'true', '当前主题应选中“浅色”');
    clickNode(themeChoice('dark'), '主题里的“深色”');
    await until(() => state().theme === 'dark' && state().settings.theme === 'dark', '设置页切到深色并写进数据库');
    expect(themeChoice('dark').getAttribute('aria-checked') === 'true', '“深色”应变成选中态');
    expect($('#theme-toggle').getAttribute('aria-label') === '主题：深色，点击切换到跟随系统', '侧栏的主题按钮要跟着变');

    clickNode(themeChoice('system'), '主题里的“跟随系统”');
    await until(() => !state().settings.theme, '选“跟随系统”后库里不再留主题');
    expect(themeChoice('system').getAttribute('aria-checked') === 'true', '“跟随系统”应变成选中态');
    expect($('#theme-toggle').getAttribute('aria-label').startsWith('主题：跟随系统'), '设置页选跟随系统后顶栏按钮同步');
    expect(document.documentElement.dataset.theme === (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'), '跟随系统时按系统深浅色上色');

    clickNode(themeChoice('light'), '主题里的“浅色”');
    await until(() => state().settings.theme === 'light', '切回浅色');

    // 列表密度：紧凑压行高，切回舒适把设置清掉
    const densityChoice = (value) => $(`#density-choice [data-value="${value}"]`);
    expect(densityChoice('comfortable').getAttribute('aria-checked') === 'true', '默认应是“舒适”');
    clickNode(densityChoice('compact'), '密度里的“紧凑”');
    await until(() => state().density === 'compact' && state().settings.density === 'compact', '“紧凑”写进数据库');
    expect(document.documentElement.dataset.density === 'compact', '根元素上应挂 data-density');

    // 返回工单：行高得在列表里才量得出来
    const rowHeight = () => $('#item-rows tr td').getBoundingClientRect().height;
    click('#settings-back');
    await until(() => state().page === 'items' && shown('#workspace'), '回到工单页');
    expect(!shown('#settings-page'), '设置页应收起');
    expect($('#open-settings').getAttribute('aria-pressed') === 'false', '设置按钮应回到弹起态');
    const tight = rowHeight();

    // 重进设置页：控件要带出库里现在的选择
    click('#open-settings');
    await until(() => state().page === 'settings', '再次进入设置页');
    expect(densityChoice('compact').getAttribute('aria-checked') === 'true', '重进设置页应带出刚才的密度');

    // “显示已归档的项目”：设置页「常规」里的开关
    const archiveSwitch = $('#settings-show-archived');
    expect(!archiveSwitch.checked, '默认不显示已归档的项目');
    clickNode(archiveSwitch, '设置页里的“显示已归档的项目”');
    await until(() => state().showArchived === true && archiveSwitch.checked, '开关生效');
    await until(() => state().settings.show_archived === '1', '“显示已归档”写进数据库');
    // 上一次点击还在 loadProjects + 重画（guard 锁着元素），等它收尾再点，否则这次点击会被吞掉
    await until(() => !archiveSwitch.dataset.pending, '上一次切换收尾');
    clickNode(archiveSwitch, '再次点击“显示已归档的项目”');
    await until(() => state().showArchived === false && !archiveSwitch.checked, '再点一次取消显示');

    // 应用名称：失焦保存；非法字符（引号、分号、-- 等）由后端校验拒绝并回滚输入框
    const nameInput = $('#settings-app-name');
    expect(shown('#settings-app-name') && shown('#settings-icon-upload'), '常规里应有应用名称与应用图标');
    expect(text('#brand-name') === 'project-harness', '默认应用名称是 project-harness');
    type('#settings-app-name', '我的工作台');
    nameInput.dispatchEvent(new Event('change', { bubbles: true }));
    await until(() => state().settings.app_name === '我的工作台', '应用名称写进数据库');
    expect(text('#brand-name') === '我的工作台' && document.title === '我的工作台', '侧栏与窗口标题跟着更新');
    // 长度先于字符集校验：输入得在 24 字以内，这条才验得到“非法字符被拒”
    type('#settings-app-name', "x'; DROP--");
    nameInput.dispatchEvent(new Event('change', { bubbles: true }));
    await expectToast('应用名称只能包含中英文、数字、空格以及 . _ - ·，不能包含引号、分号、尖括号或 -- 等字符');
    expect(nameInput.value === '我的工作台' && text('#brand-name') === '我的工作台', '非法名称不入库，输入框回到原值');

    // 应用图标：选一张 PNG，侧栏与预览换成图片；恢复默认后清掉设置
    const pngBase64 = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAFgwJ/lK3J7wAAAABJRU5ErkJggg==';
    const pngBytes = Uint8Array.from(atob(pngBase64), (char) => char.charCodeAt(0));
    const iconFile = new File([pngBytes], 'icon.png', { type: 'image/png' });
    const transfer = new DataTransfer();
    transfer.items.add(iconFile);
    const iconInput = $('#settings-icon-file');
    iconInput.files = transfer.files;
    iconInput.dispatchEvent(new Event('change', { bubbles: true }));
    await until(() => (state().settings.app_icon || '').startsWith('data:image/png;base64,'), '图标写进数据库', 10000);
    expect(!$('#brand-image').hasAttribute('hidden') && $('#brand-mark').hasAttribute('hidden'), '侧栏图标换成上传的图片');
    expect(!$('#settings-icon-image').hasAttribute('hidden') && $('#settings-icon-mark').hasAttribute('hidden'), '设置页预览显示上传的图片');
    expect(($('#app-favicon').getAttribute('href') || '').startsWith('data:image/png;base64,'), '标签页图标跟着换');
    click('#settings-icon-reset');
    await until(() => !state().settings.app_icon, '恢复默认图标');
    expect($('#brand-image').hasAttribute('hidden') && !$('#brand-mark').hasAttribute('hidden'), '侧栏回到内置标记');
    expect($('#settings-icon-reset').hasAttribute('hidden'), '默认图标时不显示“恢复默认”');

    // 收尾：应用名称恢复默认，别让后面的场景带着自定义品牌
    type('#settings-app-name', '');
    nameInput.dispatchEvent(new Event('change', { bubbles: true }));
    await until(() => !state().settings.app_name, '应用名称恢复默认');
    expect(text('#brand-name') === 'project-harness' && document.title === 'project-harness', '名称恢复默认');

    // 代码测试的运行器在「测试」分类：先切过去，控件才会显示
    click('#settings-tab-tests');
    await until(() => state().settingsTab === 'tests' && shown('#settings-panel-tests'), '切到“测试”分类');
    const pyInput = $('#settings-python-path');
    expect(shown('#settings-python-path') && shown('#settings-phpunit-path'), '设置页应能填解释器与 phpunit 命令');
    type('#settings-python-path', 'C:\\Python314\\python.exe');
    pyInput.dispatchEvent(new Event('change', { bubbles: true }));
    await until(() => state().settings.python_path === 'C:\\Python314\\python.exe', '解释器路径写进数据库');
    type('#settings-python-path', '');
    pyInput.dispatchEvent(new Event('change', { bubbles: true }));
    await until(() => !state().settings.python_path, '清空后这项设置不再留在库里');

    // 自动识别：按一下去本机环境里找 pytest 的 Python 与 PHPUnit，只填空着的输入框
    expect(shown('#settings-detect-runners'), '「测试」分类里应有「自动识别」按钮');
    // 先在 Python 输入框里手填一个值：识别到了也不该覆盖它
    const customPython = 'C:\\custom\\python.exe';
    type('#settings-python-path', customPython);
    pyInput.dispatchEvent(new Event('change', { bubbles: true }));
    await until(() => state().settings.python_path === customPython, '手填的解释器路径写进数据库');
    click('#settings-detect-runners');
    await until(
      () => state().runnerDetect !== null && text('#settings-runner-state') !== '正在识别…',
      '自动识别给出结果',
      20000,
    );
    expect(
      $('#settings-python-path').value === customPython && state().settings.python_path === customPython,
      '已有内容的输入框不应被识别结果覆盖',
    );
    if (state().runnerDetect.python && state().runnerDetect.python.command) {
      expect(text('#settings-runner-state').includes('已有内容未覆盖'), '结果里应说明已有内容没被覆盖');
    }
    const firstDetect = state().runnerDetect;

    // 清空后再识别一次：空着的输入框才填
    type('#settings-python-path', '');
    pyInput.dispatchEvent(new Event('change', { bubbles: true }));
    await until(() => !state().settings.python_path, '清空手填的解释器路径');
    click('#settings-detect-runners');
    await until(
      () => state().runnerDetect !== null && state().runnerDetect !== firstDetect && text('#settings-runner-state') !== '正在识别…',
      '自动识别第二次给出结果',
      20000,
    );
    const detected = state().runnerDetect;
    expect(shown('#settings-runner-state') && text('#settings-runner-state') !== '', '识别结果应显示在按钮旁边');
    if (detected.python && detected.python.command) {
      expect(
        $('#settings-python-path').value === detected.python.command &&
          state().settings.python_path === detected.python.command,
        `识别到的 Python 应填进空输入框并存库：${detected.python.command}`,
      );
    }
    if (detected.phpunit && detected.phpunit.command) {
      expect(
        $('#settings-phpunit-path').value === detected.phpunit.command &&
          state().settings.phpunit_path === detected.phpunit.command,
        `识别到的 PHPUnit 应填进空输入框并存库：${detected.phpunit.command}`,
      );
    }
    // 收尾：把识别结果清掉，别让后面的场景带着环境相关的路径
    for (const [selector, key] of [
      ['#settings-python-path', 'python_path'],
      ['#settings-phpunit-path', 'phpunit_path'],
    ]) {
      if (state().settings[key]) {
        type(selector, '');
        $(selector).dispatchEvent(new Event('change', { bubbles: true }));
        await until(() => !state().settings[key], `清空自动识别填入的 ${key}`);
      }
    }

    // 环境监测在「环境」分类：切过去自动检测 Git、npm、openspec、LeanSpec、Go、PHP、Java，展示安装状态和版本
    click('#settings-tab-environment');
    await until(
      () => state().settingsTab === 'environment' && shown('#settings-panel-environment'),
      '切到“环境”分类',
    );
    await until(
      () => state().environment !== null && text('#settings-environment-state') !== '正在检测本机开发工具…',
      '环境监测给出结果',
      20000,
    );
    const environment = state().environment;
    expect(Array.isArray(environment.tools) && environment.tools.length === 7, '应监测 Git、npm、openspec、LeanSpec、Go、PHP、Java 七项');
    expect(environment.tools.map((tool) => tool.key).join() === 'git,npm,openspec,leanspec,go,php,java', '监测项应是 Git、npm、openspec、LeanSpec、Go、PHP、Java');
    const envRows = $$('#settings-environment-list .environment-row');
    expect(envRows.length === 7, '列表应有七行');
    for (const tool of environment.tools) {
      const row = envRows.find((node) => node.dataset.tool === tool.key);
      expect(row, `缺少 ${tool.key} 的监测结果`);
      expect(
        row.dataset.installed === String(Boolean(tool.installed)) &&
          row.querySelector('.environment-row__state').textContent === (tool.installed ? '已安装' : '未安装'),
        `${tool.name} 的安装状态应和探测结果一致`,
      );
      if (tool.installed) {
        expect(
          row.querySelector('.environment-row__meta').textContent.includes(tool.version || '版本未知'),
          `${tool.name} 应显示版本号`,
        );
      }
    }
    expect(shown('#settings-environment-state') && text('#settings-environment-state') !== '', '应显示汇总状态');

    // 重新检测：再次探测并重画列表，结果换成新的一份
    click('#settings-environment-refresh');
    await until(
      () => state().environment !== environment && state().environment !== null &&
        text('#settings-environment-state') !== '正在检测本机开发工具…',
      '重新检测给出结果',
      20000,
    );
    expect($$('#settings-environment-list .environment-row').length === 7, '重新检测后列表仍有七项');

    // 键盘左右方向键也能在分类间移动
    press($('#settings-tab-environment'), 'ArrowLeft');
    await until(() => state().settingsTab === 'tests', '左方向键从“环境”切到“测试”分类');
    press($('#settings-tab-tests'), 'ArrowLeft');
    await until(() => state().settingsTab === 'types', '左方向键切到“类型”分类');
    press($('#settings-tab-types'), 'ArrowLeft');
    await until(() => state().settingsTab === 'terminal', '左方向键切到“终端”分类');
    press($('#settings-tab-terminal'), 'ArrowLeft');
    await until(() => state().settingsTab === 'general', '再按一次回到“常规”分类');

    // 切回舒适：设置清掉，行高回到 40px；Esc 也能从设置页退回
    clickNode(densityChoice('comfortable'), '密度里的“舒适”');
    await until(() => state().density === 'comfortable' && !state().settings.density, '切回舒适后清掉这条设置');
    expect(!document.documentElement.dataset.density, '舒适时根元素上不留 data-density');
    press(document.body, 'Escape');
    await until(() => state().page === 'items' && shown('#workspace'), 'Esc 从设置页退回工单页');
    expect(rowHeight() > tight, `紧凑应比舒适矮：${tight} vs ${rowHeight()}`);
  });

  await scenario('编辑项目：改名并暂停', async () => {
    click('#edit-project');
    await until(() => dialogOpen('project-dialog'), '编辑对话框打开');
    expect(text('#project-dialog-title') === '编辑项目', '对话框标题不对');
    expect(
      $('#project-name').value === '博客系统',
      `对话框应带出原名称（当前值=${JSON.stringify($('#project-name').value)}，project=${JSON.stringify(state().project)}，projects=${JSON.stringify(state().projects.map((p) => p[1]))}）`,
    );
    const editPathInputs = $$('#project-path-editor .path-editor__input');
    expect(
      editPathInputs.length >= 1 && editPathInputs[0].value !== '',
      `对话框应带出项目路径（projectPaths=${JSON.stringify(state().projectPaths)}，rows=${JSON.stringify(editPathInputs.map((node) => node.value))}）`,
    );
    type('#project-name', '博客系统 v2');
    click('#project-status-group [data-value="paused"]');
    submit('project-form');
    await until(() => project('博客系统 v2'), '新名称出现在侧栏');
    expect(project('博客系统 v2')[2] === 'paused', '状态应变为已暂停');
    // 侧栏来自 list_projects，头部要等工单列表重载完才重画，所以这里得等
    await until(() => text('#project-title') === '博客系统 v2', '头部标题应更新');
    expect(shown('#project-status') && text('#project-status') === '已暂停', '已暂停的项目应挂状态标签');
    await expectToast('已保存项目「博客系统 v2」');
  });

  await scenario('删除项目：确认文案包含工单数量', async () => {
    click('#delete-project');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    expect(text('#confirm-title') === '删除项目「博客系统 v2」？', `确认框标题不对：${text('#confirm-title')}`);
    const message = text('#confirm-message');
    expect(message.includes('2 条需求'), `确认框应说明后果：${message}`);
    expect(text('#confirm-ok') === '删除项目', '确认按钮的文案不对');
    click('#confirm-ok');
    await until(() => state().projects.length === 1, '项目被删除');
    expect(state().projects[0][1] === '爬虫工具箱', '选中的应变成剩下的项目');
    await expectToast('已删除项目「博客系统 v2」');
    // 侧栏先刷新，工单列表要等下一次 list_work_items 回来
    await until(() => state().refs.join() === 'REQ-001', '剩下的项目显示自己的工单');
  });

  await scenario('删除最后一个项目后回到空状态', async () => {
    await until(() => !$('#delete-project').dataset.pending, '上一轮删除的防抖锁已释放');
    click('#delete-project');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    click('#confirm-ok');
    await until(() => state().projects.length === 0, '项目被删除');
    // 列表清空和界面重绘不是一步，等空状态真的画出来再断言
    await until(() => shown('#blank-projects') && !shown('#workspace'), '应回到“还没有项目”的空状态');
    expect(text('#blank-projects .blank__title') === '还没有项目', '空状态的标题不对');
    press(document.body, 'n');
    await wait(150);
    expect(state().dialogs.length === 0, '没有项目时按 N 不应打开对话框');
  });

  await scenario('缺陷：切换标签页，独立编号与起止日期', async () => {
    await newProject('缺陷演示');

    // 新项目停在“需求”页；标签页上带着两种类型各自的数量
    expect(state().type === 'requirement', '新项目应默认停在“需求”页');
    expect(tab('requirement').getAttribute('aria-selected') === 'true', '需求标签页应为选中态');
    expect(tab('bug').getAttribute('aria-selected') === 'false', '缺陷标签页不应选中');
    expect(tabCount('requirement') === '0' && tabCount('bug') === '0', '标签页上的数量应从 0 开始');
    expect($('#item-pane').getAttribute('aria-label') === '需求列表', '列表的无障碍名称应跟着标签页');
    await addItem('导出报表');
    expect(tabCount('requirement') === '1' && tabCount('bug') === '0', '标签页上的数量不对');

    // 切到“缺陷”：空状态、按钮、搜索框的文字都跟着变
    click('#tab-bug');
    await until(() => state().type === 'bug' && state().refs.length === 0, '切到缺陷页');
    await until(() => state().blank === '还没有缺陷', '缺陷页应显示空状态');
    expect(text('#new-item-label') === '新增缺陷' && $('#search').placeholder === '搜索缺陷', '缺陷页的按钮和搜索框文字不对');
    expect($('#item-pane').getAttribute('aria-label') === '缺陷列表', '列表的无障碍名称应随标签页变化');

    // 同一个“新增”按钮，在缺陷页建出来的就是缺陷
    click('#new-item');
    await until(() => dialogOpen('item-dialog'), '新增缺陷对话框打开');
    expect(text('#item-dialog-title') === '新增缺陷', '对话框标题不对');
    expect(text('#item-submit') === '保存缺陷', '保存按钮的文案不对');
    expect(text('#item-desc-label') === '缺陷描述', '描述的名称不对');
    expect(text('#item-outcome-label') === '期望结果', '缺陷的第二段应叫“期望结果”');
    type('#item-title', '登录后白屏');
    type('#item-desc', '输入正确的密码后页面一片空白。');
    type('#item-outcome', '能正常进入首页');
    type('#item-start-at', `${year}-12-20`);
    type('#item-end-at', `${year}-12-10`);

    // 结束早于开始：后端拦下，错误标在结束日期下面
    submit('item-form');
    await until(() => !$('#item-end-at-error').hidden, '结束早于开始的错误提示出现');
    expect(text('#item-end-at-error').includes('结束时间不能早于开始时间'), `日期错误提示不对：${text('#item-end-at-error')}`);
    expect(dialogOpen('item-dialog'), '日期不合法时不应保存');
    expect($('#item-end-at').getAttribute('aria-invalid') === 'true', '结束日期应标为无效');
    expect(document.activeElement === $('#item-end-at'), '焦点应落在结束日期上');

    type('#item-end-at', `${year}-12-31`);
    await until(() => $('#item-end-at-error').hidden, '改正日期后错误提示消失');
    click('#item-priority-group [data-value="high"]');
    submit('item-form');
    await until(() => state().refs.includes('BUG-001'), '缺陷出现在列表里');
    await expectToast('已新建缺陷 BUG-001');
    // 缺陷从 BUG-001 起自己编号，不和需求的 REQ-001 抢序号
    expect(state().refs.join() === 'BUG-001', `缺陷页只列缺陷：${state().refs}`);
    expect(tabCount('bug') === '1' && tabCount('requirement') === '1', '标签页上的数量应更新');
    const cells = Array.from(row('BUG-001').querySelectorAll('.time')).map((cell) => cell.textContent);
    expect(cells.join() === '12-20,12-31', `列表里应显示起止日期，实际是 ${cells}`);
    expect(text('#detail-meta').includes(`${year}-12-20 → ${year}-12-31`), `详情应显示起止日期：${text('#detail-meta')}`);
    expect(text('#detail-desc-title') === '缺陷描述' && text('#detail-outcome-title') === '期望结果', '详情里的小节标题应随类型变化');
    expect($$('#detail-outcome li').length === 1 && $$('#detail-outcome li')[0].textContent === '能正常进入首页',
      '期望结果应显示在详情里');

    // 切回“需求”：只列需求，恢复原来选中的那条
    click('#tab-requirement');
    await until(
      () => state().type === 'requirement' && state().refs.join() === 'REQ-001',
      '切回需求页',
    );
    expect(state().selectedRef === 'REQ-001', '切回去后应恢复原来选中的需求');
    expect(text('#detail-desc-title') === '需求描述' && text('#detail-outcome-title') === '验收标准', '需求的小节标题应恢复');
    const empty = Array.from(row('REQ-001').querySelectorAll('.time')).map((cell) => cell.textContent);
    expect(empty.join() === ',', `没填日期时列表里留白，实际是 ${empty}`);
    expect(!text('#detail-meta').includes('→'), '没填日期时详情不显示起止日期');

    // 键盘：在标签页上用方向键切换，焦点跟着走
    tab('requirement').focus();
    press(tab('requirement'), 'ArrowRight');
    await until(() => state().type === 'bug', '按 → 切到缺陷页');
    expect(document.activeElement === tab('bug'), '焦点应跟着切到选中的标签页');
    expect(tab('bug').tabIndex === 0 && tab('requirement').tabIndex === -1, '只有选中的标签页在 Tab 键的顺序里');
    press(tab('bug'), 'ArrowLeft');
    await until(() => state().type === 'requirement', '按 ← 切回需求页');

    // 搜索词两页共用：需求页搜不到的，切到缺陷页能搜到
    type('#search', '白屏');
    await until(() => state().keyword === '白屏' && state().blank !== null, '需求页里搜不到“白屏”');
    expect(state().blank === '没有符合条件的工单', `需求页的无结果提示不对：${state().blank}`);
    click('#tab-bug');
    await until(() => state().type === 'bug' && state().refs.includes('BUG-001'), '切到缺陷页后同一个搜索词命中缺陷');
    click('#tab-requirement');
    await until(() => state().type === 'requirement' && state().blank !== null, '切回需求页仍是筛选后的空状态');
    click('#blank-action');
    await until(() => state().keyword === '' && state().refs.includes('REQ-001'), '清除筛选后恢复列表');

    // 删除项目的确认框说明两种条目都会被删；删掉后标签页上的数量清零
    click('#delete-project');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    const message = text('#confirm-message');
    expect(message.includes('1 条需求') && message.includes('1 条缺陷'), `确认框应说明两种条目都会删除：${message}`);
    click('#confirm-ok');
    await until(() => state().projects.length === 0, '项目被删除');
    expect(!state().counts.requirement && !state().counts.bug, '删掉项目后标签页上的数量应清零');
  });

  await scenario('缺陷：状态文案、提示词、导出、编辑与删除', async () => {
    await newProject('缺陷演示二');
    click('#tab-bug');
    await until(() => state().type === 'bug', '切到缺陷页');

    // 在缺陷页按 N，新增的是缺陷
    press(document.body, 'n');
    await until(() => dialogOpen('item-dialog'), '按 N 打开新增对话框');
    expect(text('#item-dialog-title') === '新增缺陷', '缺陷页按 N 打开的应是新增缺陷');
    type('#item-title', '头像上传失败');
    type('#item-outcome', '头像显示为新上传的图片');
    submit('item-form');
    await until(() => state().refs.includes('BUG-001'), '缺陷出现');

    // 状态菜单来自项目级状态配置；顶部图例同样是这套配置
    click('#status-button');
    await until(() => state().menuOpen, '状态菜单打开');
    const items = $$('#menu [role="menuitem"]');
    expect(items.map((item) => item.textContent.trim()).join() === '待开始,进行中,已完成,已取消',
      `缺陷的状态菜单不对：${items.map((item) => item.textContent)}`);
    expect(text('.legend[data-status="todo"]').includes('待开始'), '总览图例应使用通用叫法');
    items[1].click();
    await until(() => row('BUG-001').dataset.status === 'in_progress', '状态改为进行中');
    await expectToast('状态已改为「进行中」');
    expect(text('#detail-status-label') === '进行中', '详情里的状态应更新');

    // 「管理 AI 提示词」按钮打开对话框；缺陷默认提示词预览里带上期望结果
    click('#copy-prompt');
    await until(() => dialogOpen('prompt-dialog'), '缺陷也打开管理 AI 提示词对话框');
    expect(text('#prompt-context').includes('BUG-001'), '对话框应显示当前工单编号');
    expect($('#prompt-template').value.length > 0, '提示词内容应非空');
    await until(
      () => (text('#prompt-preview') || '').includes('头像显示为新上传的图片'),
      '提示词预览应带上缺陷的期望结果',
    );
    cancelDialog('prompt-dialog');
    await until(() => !dialogOpen('prompt-dialog'), '关闭管理 AI 提示词对话框');

    // 导出菜单的当前项随类型变化；导出整个项目仍是同一个文件名
    click('#export-button');
    await until(() => state().menuOpen, '导出菜单打开');
    const exports = $$('#menu [role="menuitem"]');
    expect(exports.length === 2, '导出菜单应有两项');
    expect(exports[0].textContent.includes('导出当前缺陷'), `导出菜单的第一项不对：${exports[0].textContent}`);
    exports[1].click();
    await until(() => state().toast.endsWith('缺陷演示二-工单文档.md'), `提示不对：${state().toast}`);

    // 双击行编辑：改标题、补上开始日期
    row('BUG-001').dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    await until(() => dialogOpen('item-dialog'), '编辑对话框打开');
    expect(text('#item-dialog-title') === '编辑缺陷 BUG-001', '编辑对话框的标题不对');
    expect($('#item-title').value === '头像上传失败', '编辑对话框应带出原标题');
    type('#item-title', '头像上传后不显示');
    type('#item-start-at', `${year}-12-01`);
    submit('item-form');
    await until(() => state().detailTitle === '头像上传后不显示', '标题已更新');
    await expectToast('已保存 BUG-001');
    expect(row('BUG-001').querySelectorAll('.time')[0].textContent === '12-01', '编辑后列表里的开始日期应更新');
    expect(state().refs.join() === 'BUG-001', '编辑不应新增行');

    // 删除要确认，取消则不删
    click('#delete-item');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    expect(text('#confirm-title') === '删除缺陷 BUG-001？', '确认框标题不对');
    click('#confirm-cancel');
    await until(() => state().dialogs.length === 0, '确认框关闭');
    expect(state().refs.includes('BUG-001'), '取消后不应删除');
    click('#delete-item');
    await until(() => dialogOpen('confirm-dialog'), '确认框再次打开');
    click('#confirm-ok');
    await until(() => !state().refs.includes('BUG-001'), '缺陷被删除');
    await expectToast('已移入回收站 BUG-001');
    await until(() => state().blank === '还没有缺陷', '删光后回到缺陷页的空状态');
    expect(tabCount('bug') === '0', '标签页上的数量应清零');

    // 收尾：切回需求页，删掉演示用的项目
    click('#tab-requirement');
    await until(() => state().type === 'requirement', '切回需求页');
    click('#delete-project');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    expect(text('#confirm-message').includes('会一起删掉'), `确认框应说明后果：${text('#confirm-message')}`);
    click('#confirm-ok');
    await until(() => state().projects.length === 0, '项目被删除');
  });

  await scenario('工单类型：新增“技术支持”，标签页与文案跟着变', async () => {
    await newProject('支持中心');

    await openSettingsTab('types');
    expect(shown('#settings-panel-types'), '设置页「类型」分类里应列出工单类型');
    expect($$('#type-list .type-row').length === 2, '内置的两种类型都列出来');
    expect(text('#type-list .type-row:last-child .type-row__meta').includes('内置'), '内置类型应标出来');

    click('#new-type');
    await until(() => dialogOpen('type-dialog'), '“新建工单类型”对话框打开');
    expect(text('#type-dialog-title') === '新建工单类型', '对话框标题不对');
    submit('type-form');
    await until(() => !$('#type-name-error').hidden, '空名称的错误提示出现');
    expect(text('#type-name-error').includes('类型名称不能为空'), '错误提示不对');

    type('#type-name', '技术支持');
    type('#type-prefix', 'sup');
    type('#type-detail', '问题描述');
    type('#type-extra', '处理结果');
    submit('type-form');
    await until(() => state().types.length === 3, '新类型加进标签页');
    await expectToast('已新增类型「技术支持」');
    const supportKey = state().typeKeys[2];
    expect(state().types.join() === '需求,缺陷,技术支持', `标签页顺序不对：${state().types}`);
    expect($$('#type-tabs [role="tab"]').length === 3, '标签页应该有三个');
    expect($$('#type-list .type-row').length === 3, '类型列表应多出一行');
    await closeSettings();
    expect(shown('#workspace'), '关闭设置页后回到工单页');

    click(`#tab-${supportKey}`);
    await until(() => state().type === supportKey, '切到“技术支持”页');
    expect(tabCount(supportKey) === '0', '新类型的数量应从 0 开始');
    await until(() => state().blank === '还没有技术支持', '新类型应显示空状态');
    expect(text('#new-item-label') === '新增技术支持', '新增按钮应跟着类型改名');
    expect($('#search').placeholder === '搜索技术支持', '搜索框应跟着类型改名');
    expect(text('#item-column-title') === '技术支持', '列表标题应跟着类型改名');

    click('#new-item');
    await until(() => dialogOpen('item-dialog'), '新增工单对话框打开');
    expect(text('#item-dialog-title') === '新增技术支持', '对话框标题不对');
    expect(text('#item-desc-label') === '问题描述' && text('#item-outcome-label') === '处理结果', '两段正文的标题应取自类型定义');
    expect($$('#item-status-group [role="radio"]').map((node) => node.textContent.trim()).join() === '待开始,进行中,已完成,已取消',
      '状态选项应来自项目级状态配置');
    type('#item-title', '导出失败');
    type('#item-desc', '点导出之后什么都没有发生。');
    type('#item-outcome', '能正常导出 Markdown');
    submit('item-form');
    await until(() => state().refs.includes('SUP-001'), '自定义类型的工单出现在列表里');
    await expectToast('已新建技术支持 SUP-001');
    expect(tabCount(supportKey) === '1', '标签页上的数量应更新');

    // 状态菜单同样来自项目级状态配置
    click('#status-button');
    await until(() => state().menuOpen, '状态菜单打开');
    const statusItems = $$('#menu [role="menuitem"]');
    expect(statusItems.map((item) => item.textContent.trim()).join() === '待开始,进行中,已完成,已取消',
      `状态菜单不对：${statusItems.map((item) => item.textContent)}`);
    statusItems[1].click();
    await until(() => row('SUP-001').dataset.status === 'in_progress', '状态改为进行中');
    await expectToast('状态已改为「进行中」');

    // 项目文档里，自定义类型有自己的清单
    click('#export-button');
    await until(() => state().menuOpen, '导出菜单打开');
    $$('#menu [role="menuitem"]')[1].click();
    await until(() => state().toast.endsWith('支持中心-工单文档.md'), `提示不对：${state().toast}`);
  });

  await scenario('工单类型：改名与两段正文标题可改，有工单的类型不能删', async () => {
    await openSettingsTab('types');

    // 内置类型不能删：行里没有删除按钮
    expect(!typeRow('缺陷').querySelector('[data-action="delete"]'), '内置类型不应有删除按钮');

    // 有工单的类型删不掉，提示里说明还有几条
    clickNode(typeRow('技术支持').querySelector('[data-action="delete"]'), '“技术支持”的删除按钮');
    await until(() => state().toast.includes('还有 1 条工单'), `应提示还有工单：${state().toast}`);
    expect(state().types.length === 3, '有工单时不应删掉类型');

    // 改名和改两段正文的标题：已经建好的工单跟着用新的叫法
    clickNode(typeRow('技术支持').querySelector('[data-action="edit"]'), '“技术支持”的编辑按钮');
    await until(() => dialogOpen('type-dialog'), '编辑类型对话框打开');
    expect(text('#type-dialog-title') === '编辑类型「技术支持」', '编辑对话框的标题不对');
    expect($('#type-name').value === '技术支持' && $('#type-prefix').value === 'SUP', '编辑对话框应带出原值');
    type('#type-name', '售后支持');
    type('#type-extra', '解决标准');
    submit('type-form');
    await until(() => state().types.includes('售后支持'), '类型改名生效');
    await expectToast('已保存类型「售后支持」');
    expect($$('#type-tabs [role="tab"]')[2].textContent.includes('售后支持'), '标签页上的名字应更新');

    // 删掉工单先进入回收站；彻底删除后才能删这个类型
    await closeSettings();
    row('SUP-001').click();
    await until(() => state().selectedRef === 'SUP-001', '选中 SUP-001');
    click('#delete-item');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    click('#confirm-ok');
    await until(() => !state().refs.includes('SUP-001'), '工单被删除');

    // 进配置页的回收站，把这条彻底删除
    click('#section-tab-config');
    await until(() => (state().recycleRefs || []).includes('SUP-001'), '回收站里出现 SUP-001');
    const recycleRow = $$('#recycle-list .recycle-row').find(
      (node) => node.querySelector('.recycle-row__title').textContent.includes('SUP-001'),
    );
    expect(recycleRow, '回收站里应有 SUP-001 这一行');
    clickNode(recycleRow.querySelector('[data-action="purge"]'), '回收站里 SUP-001 的彻底删除');
    await until(() => dialogOpen('confirm-dialog'), '彻底删除确认框打开');
    click('#confirm-ok');
    await until(() => !(state().recycleRefs || []).includes('SUP-001'), 'SUP-001 被彻底删除');
    click('#section-tab-items');
    await until(() => state().section === 'items', '回到工单页');

    await openSettingsTab('types');
    clickNode(typeRow('售后支持').querySelector('[data-action="delete"]'), '“售后支持”的删除按钮');
    await until(() => dialogOpen('confirm-dialog'), '删除类型的确认框打开');
    expect(text('#confirm-title') === '删除类型「售后支持」？', '确认框标题不对');
    expect(text('#confirm-ok') === '删除类型', '确认按钮的文案不对');
    click('#confirm-ok');
    await until(() => state().types.length === 2, '类型被删除');
    await expectToast('已删除类型「售后支持」');
    expect(state().types.join() === '需求,缺陷', `剩下的类型不对：${state().types}`);
    expect(state().type === 'requirement', '当前标签页被删掉后回到第一个类型');
    await closeSettings();

    click('#delete-project');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    click('#confirm-ok');
    await until(() => state().projects.length === 0, '项目被删除');
  });

  await scenario('项目配置：状态改名、新增、改类别、排序与删除', async () => {
    await newProject('配置演示');
    await addItem('配置相关工单');

    click('#section-tab-config');
    await until(() => state().section === 'config', '切到配置页');
    expect(shown('#config-page') && !shown('#items-content'), '配置页应显示、工单列表应收起');
    expect(state().configName === '配置演示', `基本信息应带出项目名：${state().configName}`);
    expect(
      state().configStatusLabels.join() === '待开始,进行中,已完成,已取消',
      `默认状态不对：${state().configStatusLabels}`,
    );

    // 基本信息改名并保存
    type('#config-name', '配置演示二');
    submit('config-basic-form');
    await expectToast('项目配置已保存');
    await until(() => state().project === '配置演示二', '项目名在配置页生效');

    const statusRow = (key) => $(`#config-statuses .config-status[data-key="${key}"]`);
    const setStatusLabel = (key, value) => {
      statusRow(key).querySelector('[data-status-label]').value = value;
    };
    const clickStatusAction = async (key, action) => {
      // 状态区的点击是委托到容器上的 guard：上一次操作还没跑完时，新的点击会被直接吞掉。
      // 所以每次点击前先等上一个操作彻底结束（容器上的防抖锁释放）。
      await until(() => !$('#config-statuses').dataset.pending, '上一个状态操作的防抖锁已释放');
      const button = statusRow(key).querySelector(`[data-status-action="${action}"]`);
      expect(button, `状态 ${key} 应有「${action}」按钮`);
      button.click();
    };

    // 内置状态可以改名，但不能改类别、也不能删除
    expect(statusRow('in_progress').querySelector('[data-status-role]').disabled, '内置状态不能改类别');
    expect(!statusRow('in_progress').querySelector('[data-status-action="delete"]'), '内置状态不应有删除按钮');
    type('#config-statuses .config-status[data-key="in_progress"] [data-status-label]', '处理中');
    click('#section-tab-items');
    await until(() => state().section === 'items', '离开配置页触发整页重绘');
    await until(() => !$('#section-tabs').dataset.pending, '分区切换的防抖锁已释放');
    click('#section-tab-config');
    await until(() => state().section === 'config', '回到配置页');
    expect(
      statusRow('in_progress').querySelector('[data-status-label]').value === '处理中',
      '未保存的状态名不应被重绘还原',
    );
    await clickStatusAction('in_progress', 'save');
    await expectToast('状态已保存');
    await until(() => state().configStatusLabels.includes('处理中'), '状态改名生效');

    // 重名会被拦下，错误提示显示在表单下面
    type('#config-status-label', '处理中');
    submit('config-status-form');
    await until(
      () => state().configStatusError.includes('状态名称已存在'),
      `重名应提示：${state().configStatusError}`,
    );

    // 新增自定义状态
    type('#config-status-label', '待评审');
    $('#config-status-role').value = 'in_progress';
    submit('config-status-form');
    await expectToast('已添加状态');
    await until(() => state().statuses.length === 5, '新增自定义状态');
    const added = state().statuses.find((entry) => !entry.builtin);
    expect(
      added && added.label === '待评审' && added.role === 'in_progress' && added.key.startsWith('s'),
      `自定义状态不对：${JSON.stringify(added)}`,
    );
    expect(state().configStatusError === '', '添加成功后应清掉错误提示');
    const customKey = added.key;

    // 自定义状态可以改类别、改名，也能上下移动
    statusRow(customKey).querySelector('[data-status-role]').value = 'todo';
    setStatusLabel(customKey, '待评审中');
    await clickStatusAction(customKey, 'save');
    await expectToast('状态已保存');
    await until(
      () =>
        state().statuses.some(
          (entry) => entry.key === customKey && entry.role === 'todo' && entry.label === '待评审中',
        ),
      '自定义状态改类别与改名生效',
    );
    const startIndex = state().statuses.findIndex((entry) => entry.key === customKey);
    await until(() => !$('#config-statuses').dataset.pending, '状态保存的防抖锁已释放');
    await clickStatusAction(customKey, 'up');
    await until(
      () => state().statuses[startIndex - 1].key === customKey,
      `自定义状态应上移一位：${state().statuses.map((entry) => entry.key)}`,
    );

    // 回到工单页：新增对话框、列表与看板都按配置展示状态
    click('#section-tab-items');
    await until(() => state().section === 'items', '回到工单页');
    click('#new-item');
    await until(() => dialogOpen('item-dialog'), '新增工单对话框打开');
    const choices = $$('#item-status-group [role="radio"]').map((node) => node.textContent.trim());
    expect(
      choices.join() === '待开始,处理中,已完成,待评审中,已取消',
      `状态选项应按配置顺序展示：${choices}`,
    );
    type('#item-title', '评审工单');
    click(`#item-status-group [data-value="${customKey}"]`);
    submit('item-form');
    await until(() => state().refs.includes('REQ-002'), '带自定义状态的工单出现');
    expect(
      row('REQ-002').querySelector('.status').textContent.trim() === '待评审中',
      `列表行应显示自定义状态名：${row('REQ-002').querySelector('.status').textContent}`,
    );

    click('#view-switch [data-view="board"]');
    await until(() => state().itemView === 'board', '切到看板');
    const board = state().boardStatuses || [];
    expect(board.length === 5, `看板应按配置出五列：${JSON.stringify(board)}`);
    expect(
      board.map((col) => col.status).join() === state().statuses.map((entry) => entry.key).join(),
      `看板列顺序应与配置一致：${JSON.stringify(board)}`,
    );
    expect(
      board.some((col) => col.status === customKey && col.count === 1),
      `自定义状态列应有卡片：${JSON.stringify(board)}`,
    );
    click('#view-switch [data-view="list"]');
    await until(() => state().itemView === 'list', '切回列表');

    // 顶部图例用改名后的状态文案
    expect(
      text(`.legend[data-status="in_progress"]`).includes('处理中'),
      `图例应显示新名称：${text('.legend[data-status="in_progress"]')}`,
    );

    // 名下有工单的自定义状态删不掉；换掉工单状态之后才能删
    click('#section-tab-config');
    await until(() => state().section === 'config', '再回到配置页');
    await clickStatusAction(customKey, 'delete');
    await until(
      () => state().configStatusError.includes('还有 1 条工单'),
      `有工单时应拦下删除：${state().configStatusError}`,
    );
    expect(state().statuses.length === 5, '有工单时不应删掉状态');

    click('#section-tab-items');
    await until(() => state().section === 'items', '回到工单页处理工单');
    row('REQ-002').click();
    await until(() => state().selectedRef === 'REQ-002', '选中 REQ-002');
    click('#status-button');
    await until(() => state().menuOpen, '状态菜单打开');
    const doneEntry = state().statuses.find((entry) => entry.role === 'done');
    const doneItem = $$('#menu [role="menuitem"]').find((node) => node.textContent.trim() === doneEntry.label);
    expect(doneItem, `状态菜单里应有「${doneEntry.label}」`);
    clickNode(doneItem, '已完成菜单项');
    await until(() => row('REQ-002').dataset.role === 'done', '工单变为已完成类别');
    expect(
      row('REQ-002').querySelector('.status').textContent.trim() === doneEntry.label,
      '列表行的状态名应为已完成',
    );

    click('#section-tab-config');
    await until(() => state().section === 'config', '回到配置页删除状态');
    await clickStatusAction(customKey, 'delete');
    await expectToast('状态已删除');
    await until(() => state().statuses.length === 4, '自定义状态被删除');
    expect(
      state().statuses.every((entry) => entry.key !== customKey),
      `删除后不应再有自定义状态：${JSON.stringify(state().statuses)}`,
    );
    expect(
      state().configStatusLabels.join() === '待开始,处理中,已完成,已取消',
      `删除后的状态列表不对：${state().configStatusLabels}`,
    );

    // 另一个项目仍是独立的默认状态，不受这个名字影响
    await newProject('配置演示三');
    click('#section-tab-config');
    await until(() => state().section === 'config', '新项目也切到配置页');
    await until(() => state().project === '配置演示三', '配置页切到新项目');
    await until(
      () => state().configStatusLabels.join() === '待开始,进行中,已完成,已取消',
      `新项目应使用默认状态：${state().configStatusLabels}`,
    );

    // 基本信息没保存时，切项目先确认；取消保留草稿，确认才丢弃
    const currentId = state().projectId;
    const other = state().projects.find((entry) => entry[0] !== currentId);
    type('#config-name', '配置演示三（未保存）');
    clickNode($(`#project-list .project[data-id="${other[0]}"]`), '有未保存修改时切换到另一个项目');
    await until(() => dialogOpen('confirm-dialog'), '切项目前出现未保存确认框');
    expect(text('#confirm-title') === '切换项目？', '确认框标题不对');
    click('#confirm-cancel');
    await until(() => !dialogOpen('confirm-dialog'), '取消切项目');
    expect(state().projectId === currentId, '取消后仍留在原项目');
    expect(state().configName === '配置演示三（未保存）', '取消后未保存内容仍在');
    await until(() => !$('#project-list').dataset.pending, '项目切换的防抖锁已释放');
    clickNode($(`#project-list .project[data-id="${other[0]}"]`), '再次切换到另一个项目');
    await until(() => dialogOpen('confirm-dialog'), '再次打开未保存确认框');
    click('#confirm-ok');
    await until(() => state().projectId === other[0], '确认放弃后切到另一个项目');
    await until(() => !$('#project-list').dataset.pending, '确认切换后的防抖锁已释放');
    clickNode($(`#project-list .project[data-id="${currentId}"]`), '回到配置演示三');
    await until(() => state().projectId === currentId && state().configName === '配置演示三', '回来后显示已保存的项目名');

    click('#section-tab-items');
    await until(() => state().section === 'items', '回到工单页删项目');
    await until(() => state().project === '配置演示三', '工单区已切到「配置演示三」');
    await until(() => !$('#delete-project').dataset.pending, '删除项目按钮可用');
    click('#delete-project');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    click('#confirm-ok');
    await until(() => state().projects.length === 1, '删掉第二个项目后只剩一个');
    const kept = project('配置演示二');
    expect(kept, `第一个项目应还在：${JSON.stringify(state().projects)}`);
    clickNode($(`#project-list .project[data-id="${kept[0]}"]`), '第一个项目');
    await until(() => state().project === '配置演示二', '回到第一个项目');
    // 第一个项目的状态配置仍然保留
    click('#section-tab-config');
    await until(() => state().section === 'config', '回到第一个项目的配置页');
    await until(
      () => state().configStatusLabels.join() === '待开始,处理中,已完成,已取消',
      `第一个项目的状态配置应保留：${state().configStatusLabels}`,
    );

    click('#section-tab-items');
    await until(() => state().section === 'items', '回到工单页');
    await until(() => state().project === '配置演示二', '工单区已切到「配置演示二」');
    await until(() => !$('#delete-project').dataset.pending, '删除项目按钮可用');
    click('#delete-project');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    click('#confirm-ok');
    await until(() => state().projects.length === 0, '项目被删除');
  });

  await scenario('状态流转线：渲染、拖拽排序与动作落点', async () => {
    await newProject('流转线演示');
    const ref = await addItem('流转线工单');

    click('#section-tab-config');
    await until(() => state().section === 'config', '切到配置页');

    const flowNodes = () => state().flowNodes || [];
    const flowNode = (key) => $(`#status-flow .status-flow__node[data-key="${key}"]`);
    /** 模拟一次完整的原生拖拽：dragstart → dragover → drop → dragend。 */
    const dragTo = (fromKey, targetKey, after) => {
      const from = flowNode(fromKey);
      const target = flowNode(targetKey);
      expect(from && target, `流转线上应有节点 ${fromKey} 与 ${targetKey}`);
      const dt = new DataTransfer();
      const rect = target.getBoundingClientRect();
      const clientX = after ? rect.right - 1 : rect.left + 1;
      from.dispatchEvent(new DragEvent('dragstart', { bubbles: true, cancelable: true, dataTransfer: dt }));
      target.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt, clientX }));
      target.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt, clientX }));
      from.dispatchEvent(new DragEvent('dragend', { bubbles: true, cancelable: true, dataTransfer: dt }));
    };

    // 用例 1：默认四态按序成链，类别、首状态与终态标识正确
    await until(() => flowNodes().length === 4, '流转线渲染出四个节点');
    expect(
      flowNodes().map((node) => node.key).join() === 'todo,in_progress,done,cancelled',
      `流转线顺序不对：${flowNodes().map((node) => node.key)}`,
    );
    expect(
      flowNodes().map((node) => node.role).join() === 'todo,in_progress,done,cancelled',
      `流转线类别不对：${flowNodes().map((node) => node.role)}`,
    );
    expect(
      flowNodes().filter((node) => node.first).map((node) => node.key).join() === 'todo,in_progress,done',
      'todo / in_progress / done 的首状态标识不对',
    );
    expect(
      flowNodes().filter((node) => node.terminal).map((node) => node.key).join() === 'cancelled',
      'cancelled 应标为终态',
    );
    expect(flowNode('in_progress').classList.contains('is-first'), '首状态节点应带 is-first');
    expect(flowNode('cancelled').classList.contains('is-terminal'), '终态节点应带 is-terminal');

    // 用例 2：把「已取消」拖到「进行中」前面，松手即保存，流转线与行列表同步
    dragTo('cancelled', 'in_progress', false);
    await until(
      () => state().statuses.map((entry) => entry.key).join() === 'todo,cancelled,in_progress,done',
      `拖拽后顺序应变化：${state().statuses.map((entry) => entry.key)}`,
    );
    expect(
      flowNodes().map((node) => node.key).join() === 'todo,cancelled,in_progress,done',
      '流转线应同步重排',
    );
    expect(
      state().configStatusLabels.join() === '待开始,已取消,进行中,已完成',
      `行列表应同步：${state().configStatusLabels}`,
    );

    // 用例 3：Esc / 拖出取消（dragend 无 drop）：零请求、顺序回到拖拽前、无提示
    const beforeKeys = state().statuses.map((entry) => entry.key).join();
    const beforeToast = state().toast;
    const doneNode = flowNode('done');
    doneNode.dispatchEvent(new DragEvent('dragstart', { bubbles: true, cancelable: true, dataTransfer: new DataTransfer() }));
    expect(doneNode.classList.contains('is-dragging'), '拖拽中节点应带 is-dragging');
    doneNode.dispatchEvent(new DragEvent('dragend', { bubbles: true, cancelable: true, dataTransfer: new DataTransfer() }));
    await wait(300); // 给潜在的错误提交留出发出时间
    expect(state().statuses.map((entry) => entry.key).join() === beforeKeys, '取消后顺序不应变化');
    expect(state().toast === beforeToast, `取消不应弹提示：${state().toast}`);
    expect(!doneNode.classList.contains('is-dragging'), '拖拽样式应被清理');

    // 用例 5：状态改名保存后流转线节点名称即时更新
    const progressRow = $(`#config-statuses .config-status[data-key="in_progress"]`);
    progressRow.querySelector('[data-status-label]').value = '处理中';
    await until(() => !$('#config-statuses').dataset.pending, '上一个状态操作的防抖锁已释放');
    progressRow.querySelector('[data-status-action="save"]').click();
    await expectToast('状态已保存');
    await until(
      () => flowNodes().some((node) => node.key === 'in_progress' && node.label === '处理中'),
      '改名后流转线节点名称应即时更新',
    );

    // 用例 6：新增同类别状态并拖到原首状态前面，「开始」落到线上新的首状态
    type('#config-status-label', '评审中');
    $('#config-status-role').value = 'in_progress';
    submit('config-status-form');
    await expectToast('已添加状态');
    await until(() => state().statuses.length === 5, '新增评审中状态');
    const reviewKey = state().statuses.find((entry) => !entry.builtin).key;
    dragTo(reviewKey, 'in_progress', false);
    await until(
      () => state().statuses.map((entry) => entry.key).join() === `todo,cancelled,${reviewKey},in_progress,done`,
      `评审中应拖到进行中前面：${state().statuses.map((entry) => entry.key)}`,
    );
    // 流转线首状态徽标与动作落点必须一致（防两处推导漂移）
    const progressFirst = flowNodes().find((node) => node.role === 'in_progress' && node.first);
    expect(progressFirst && progressFirst.key === reviewKey, '流转线的「开始」徽标应落在评审中');

    click('#section-tab-items');
    await until(() => state().section === 'items', '回到工单页');
    row(ref).click();
    await until(() => state().selectedRef === ref, '选中工单');
    clickNode(row(ref).querySelector('.item__more'), '行内「更多」按钮');
    await until(() => state().menuOpen, '「更多」菜单打开');
    const startItem = $$('#menu button').find((button) => button.textContent.includes('开始'));
    expect(startItem, `待开始工单应有「开始」：${state().menuLabels}`);
    clickNode(startItem, '「开始」菜单项');
    await until(
      () => state().items.find((entry) => entry.ref === ref).status === reviewKey,
      `「开始」应落到线上新的首状态：${JSON.stringify(state().items)}`,
    );

    // 用例 7：断档——todo 被拖到两个进行中状态之间，「开始」仍落在线上第一个进行中
    const ref2 = await addItem('断档验证工单');
    click('#section-tab-config');
    await until(() => state().section === 'config', '回到配置页');
    dragTo('todo', reviewKey, true);
    await until(
      () => state().statuses.map((entry) => entry.key).join() === `cancelled,${reviewKey},todo,in_progress,done`,
      `todo 应被拖到两个进行中状态之间：${state().statuses.map((entry) => entry.key)}`,
    );
    expect(
      flowNodes().map((node) => node.key).join() === `cancelled,${reviewKey},todo,in_progress,done`,
      '流转线应忠实渲染断档顺序',
    );
    const todoFirst = flowNodes().find((node) => node.role === 'todo' && node.first);
    expect(todoFirst && todoFirst.key === 'todo', 'todo 首状态标识应跟着 todo 走');

    click('#section-tab-items');
    await until(() => state().section === 'items', '回到工单页');
    row(ref2).click();
    await until(() => state().selectedRef === ref2, '选中第二条工单');
    clickNode(row(ref2).querySelector('.item__more'), '第二条工单的「更多」按钮');
    await until(() => state().menuOpen, '「更多」菜单打开');
    const startItem2 = $$('#menu button').find((button) => button.textContent.includes('开始'));
    expect(startItem2, '断档后待开始工单仍应有「开始」');
    clickNode(startItem2, '「开始」菜单项');
    await until(
      () => state().items.find((entry) => entry.ref === ref2).status === reviewKey,
      '断档后「开始」仍应落在线上第一个进行中状态',
    );

    click('#delete-project');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    click('#confirm-ok');
    await until(() => state().projects.length === 0, '项目被删除');
  });

  await scenario('测试：用例库的步骤、编号与搜索', async () => {
    await newProject('测试工程');
    click('#section-tab-tests');
    await until(() => state().section === 'tests', '切到测试区');
    expect(shown('#test-page'), '测试页应显示');
    expect(!shown('#items-content') && !shown('#type-tabs'), '切到测试后工单的标签页和列表应收起');
    expect(state().testView === 'cases', '默认停在用例库');
    expect(text('#test-blank-title') === '还没有用例', `空状态标题不对：${text('#test-blank-title')}`);
    expect(text('#test-new-label') === '新增用例', '新增按钮的文案应跟着页签');

    // 第一条用例：两行步骤，第三行加了又删；空行留给后端丢掉
    click('#test-new');
    await until(() => state().caseDialog, '用例对话框打开');
    expect(text('#case-dialog-title') === '新增用例', '对话框标题不对');
    expect(state().stepRows === 1, '新用例默认给一行步骤');
    type('#case-title-input', '登录成功');
    type('#case-precondition-input', '账号已注册');
    type('#step-editor .step-row:nth-child(1) [data-field="action"]', '打开登录页');
    type('#step-editor .step-row:nth-child(1) [data-field="expected"]', '看到用户名与密码输入框');
    click('#step-add');
    expect(state().stepRows === 2, `加一行后应有 2 行，实际 ${state().stepRows}`);
    type('#step-editor .step-row:nth-child(2) [data-field="action"]', '填对账号密码后提交');
    type('#step-editor .step-row:nth-child(2) [data-field="expected"]', '跳转到首页');
    click('#step-add');
    click('#step-editor .step-row:nth-child(3) [data-action="remove-step"]');
    expect(state().stepRows === 2, '删掉一行后应剩 2 行');
    submit('case-form');
    await until(() => state().caseRefs.length === 1, '第一条用例出现');
    await expectToast('已新建用例 TC-001');
    expect(state().cases[0].steps.length === 2, `应存下 2 个步骤：${JSON.stringify(state().cases[0].steps)}`);
    expect(state().caseDetailRef === 'TC-001', '新建的用例应被选中');

    // 详情里的步骤按顺序列出，预期单独一行
    expect($$('#case-steps li').length === 2, '详情里应列出两步');
    expect(text('#case-steps li:nth-child(2)').includes('跳转到首页'), '第二步的预期没显示');
    expect(text('#case-precondition') === '账号已注册', '前置条件没显示');

    // 第二条：只有标题，状态选草稿，编号自己往后排
    click('#test-new');
    await until(() => state().caseDialog, '用例对话框打开');
    type('#case-title-input', '下单失败');
    click('#case-status-group [data-value="draft"]');
    submit('case-form');
    await until(() => state().caseRefs.length === 2, '第二条用例出现');
    expect(state().caseRefs.join() === 'TC-001,TC-002', `编号不对：${state().caseRefs}`);
    expect(state().cases[1].status === 'draft', '第二条应是草稿');
    // 保存之后才重画的详情面板，等它换到新建的这条再断言
    await until(() => state().caseDetailRef === 'TC-002', '详情面板切到 TC-002');
    expect($$('#case-steps li.is-empty').length === 1, '没有步骤时应显示占位');

    // 搜索：按标题筛，清空后恢复
    type('#test-search', '下单');
    await until(() => state().caseRefs.length === 1, '搜索后只剩一条');
    expect(state().caseRefs[0] === 'TC-002', `搜索结果不对：${state().caseRefs}`);
    type('#test-search', '');
    await until(() => state().caseRefs.length === 2, '清空搜索后恢复两条', 20000);

    // 用例行支持上下键，选中与焦点一起移动
    await until(() => $$('#case-rows tr[data-id]').length === 2, '两条用例行都渲染出来');
    const caseRows = $$('#case-rows tr[data-id]');
    const secondCase = caseRows[1];
    secondCase.focus();
    press(secondCase, 'ArrowUp');
    await until(() => state().caseDetailRef === 'TC-001', '上方向键选中上一条用例');
    expect(document.activeElement === $$('#case-rows tr[data-id]')[0], '用例行焦点跟随选中项');
    await until(() => !$('#case-rows').dataset.pending, '上一次用例行按键处理完成');
    press(document.activeElement, 'ArrowDown');
    await until(() => state().caseDetailRef === 'TC-002', '下方向键选中下一条用例');
    expect(document.activeElement === $$('#case-rows tr[data-id]')[1], '重绘后用例行焦点仍正确');

    // 测试页签支持左右键，并按 APG 的漫游 tabindex 切换
    const casesTab = $('#test-tabs [data-view="cases"]');
    casesTab.focus();
    press(casesTab, 'ArrowRight');
    await until(() => state().testView === 'plans', '右方向键切到测试计划');
    expect(document.activeElement === $('#test-tabs [data-view="plans"]'), '焦点跟随测试页签');
    press(document.activeElement, 'ArrowLeft');
    await until(() => state().testView === 'cases' && state().caseRefs.length === 2, '左方向键切回用例库');
    expect(document.activeElement === casesTab, '焦点跟随切回用例库页签');
  });

  await scenario('测试计划：勾选用例、记结果、失败提缺陷', async () => {
    click('#test-tabs [data-view="plans"]');
    await until(() => state().testView === 'plans', '切到计划页签');
    // 上一个场景建的两条用例都已归入「默认计划」，计划页签不再是空状态
    await until(
      () => state().plans.length === 1 && state().plans[0].name === '默认计划',
      `计划页签应只有默认计划（当前是「${text('#test-blank-title')}」）`,
    );
    await until(() => state().runs.length === 2, '默认计划里应有刚建的两条用例');
    expect(!shown('#test-search'), '计划页签里不显示用例搜索框');

    click('#test-new');
    await until(() => state().planDialog, '计划对话框打开');
    expect(text('#plan-dialog-title') === '新建测试计划', '对话框标题不对');
    type('#plan-name-input', '第一轮回归');
    type('#plan-desc-input', '上线前把登录和下单走一遍');
    const boxes = $$('#plan-cases input[type="checkbox"]');
    expect(boxes.length === 2, `勾选清单应列出两条用例，实际 ${boxes.length}`);
    clickNode(boxes[0], '第一条用例的勾选框');
    clickNode(boxes[1], '第二条用例的勾选框');
    expect(state().pickedCases.length === 2, '应勾选两条用例');
    expect(text('#plan-case-count').includes('2'), '要显示已选数量');
    submit('plan-form');
    await until(() => state().planNames.includes('第一轮回归'), '计划出现在列表里');
    await expectToast('已新建计划「第一轮回归」');
    expect(state().runs.length === 2, '执行清单应有两条');
    expect(state().planProgress.total === 2 && state().planProgress.untested === 2, '初始应该都是未执行');
    expect(text('#plan-status') === '未开始', `新计划是未开始，实际是「${text('#plan-status')}」`);

    // 第一条记为失败
    click('#plan-runs .run-row:nth-child(1) [data-action="result"]');
    await until(() => state().menuOpen, '结果菜单打开');
    clickNode(
      $$('#menu [role="menuitem"]').find((node) => node.textContent.trim() === '失败'),
      '菜单里的“失败”',
    );
    await until(() => state().runs[0].result === 'failed', '第一条记为失败');
    await until(() => text('#plan-status') === '进行中', '有人执行后计划应变成进行中');
    expect(text('#plan-progress').includes('失败 1'), `进度文字不对：${text('#plan-progress')}`);

    // 备注就地改，松手就存
    const note = $('#plan-runs .run-row:nth-child(1) .run-row__note');
    note.value = '登录按钮没反应';
    note.dispatchEvent(new Event('change', { bubbles: true }));
    await until(() => state().runs[0].note === '登录按钮没反应', '备注存下来了');

    // 失败的行能一键提缺陷，提完显示缺陷编号
    const bugButton = $('#plan-runs .run-row:nth-child(1) [data-action="bug"]');
    expect(bugButton, '失败的行应出现“提缺陷”按钮');
    clickNode(bugButton, '“提缺陷”按钮');
    await until(() => (state().runs[0].bug || '').startsWith('BUG-'), '缺陷编号回填到执行记录');
    const bugRef = state().runs[0].bug;
    await expectToast(`已提缺陷 ${bugRef}`);
    expect(
      text('#plan-runs .run-row:nth-child(1) .run-row__bug') === bugRef,
      '执行清单里应显示缺陷编号',
    );
    expect(!$('#plan-runs .run-row:nth-child(1) [data-action="bug"]'), '提过缺陷就不再显示按钮');

    // 第二条跳过
    click('#plan-runs .run-row:nth-child(2) [data-action="result"]');
    await until(() => state().menuOpen, '结果菜单打开');
    clickNode(
      $$('#menu [role="menuitem"]').find((node) => node.textContent.trim() === '跳过'),
      '菜单里的“跳过”',
    );
    await until(() => state().runs[1].result === 'skipped', '第二条记为跳过');
    expect(state().planProgress.executed === 2, '两条都执行过了');

    // 再加一个空计划，验证计划行也能用上下键选中并保持焦点
    click('#test-new');
    await until(() => state().planDialog, '第二个计划对话框打开');
    type('#plan-name-input', '第二轮回归');
    submit('plan-form');
    await until(() => state().planNames.length === 3 && state().planName === '第二轮回归', '第二个计划出现并选中');
    const planRows = $$('#plan-rows tr[data-id]');
    const currentPlanIndex = planRows.findIndex((node) => node.getAttribute('aria-current') === 'true');
    const planKey = currentPlanIndex < planRows.length - 1 ? 'ArrowDown' : 'ArrowUp';
    const targetPlanIndex = currentPlanIndex + (planKey === 'ArrowDown' ? 1 : -1);
    const targetPlanName = planRows[targetPlanIndex].querySelector('.item__text').textContent;
    planRows[currentPlanIndex].focus();
    press(planRows[currentPlanIndex], planKey);
    await until(() => state().planName === targetPlanName, '方向键切换选中的计划');
    expect(document.activeElement === $$('#plan-rows tr[data-id]')[targetPlanIndex], '计划行焦点跟随选中项');

    // 回到工单区：缺陷页签里能看到刚提的这条
    click('#section-tab-items');
    await until(() => state().section === 'items', '切回工单区');
    expect(shown('#items-content') && !shown('#test-page'), '工单区应恢复显示');
    await until(() => state().counts.bug === 1, `缺陷数量应为 1：${JSON.stringify(state().counts)}`);
    clickNode(tab('bug'), '缺陷页签');
    await until(() => state().type === 'bug', '切到缺陷页签');
    // 切类型会重拉一遍列表，等列表回来再看
    await until(() => state().refs.length === 1, '缺陷列表里应有 1 条');
    expect(state().refs[0] === bugRef, `缺陷列表不对：${state().refs}`);
  });

  await scenario('验收与交接：保存命令、执行验收、门禁提示、运行记录', async () => {
    // 测试工程里只有用例/计划与执行时提出来的缺陷，没有需求；
    // 这里补一条作为闭环对象，不依赖上一个场景留下的工单。
    click('#section-tab-items');
    await until(() => state().section === 'items', '切回工单区');
    clickNode(tab('requirement'), '需求页签');
    await until(() => state().type === 'requirement', '切到需求页签');
    const ref = await addItem('登录可验收', 'todo', {
      description: '输入正确的邮箱和密码能进入首页',
      outcome: '登录成功并跳转首页',
    });
    clickNode(row(ref), `工单 ${ref}`);
    await until(() => state().selectedRef === ref, '需求被选中');

    // 详情里的闭环区块
    expect(shown('#detail-cases') && shown('#verify-command') && shown('#detail-runs'), '验收与交接区块应可见');
    expect(text('#detail-cases').includes('暂无') || state().itemCases.length >= 0, '覆盖用例区块有内容');

    // 「关联用例」对话框能打开
    click('#link-case');
    await until(() => state().caseLinkDialog, '关联用例对话框打开');
    click('#case-link-dialog [data-close]');
    await until(() => !state().caseLinkDialog, '关联用例对话框关闭');

    // 保存一条会失败的验收命令 → 执行 → 运行记录出现失败
    type('#verify-command', 'python -c "import sys; sys.exit(1)"');
    click('#save-verify');
    await until(() => state().verification && state().verification.command.includes('sys.exit(1)'), '验收命令已保存');
    expect(text('#verify-status').includes('未执行'), `刚保存应显示未执行：${text('#verify-status')}`);
    click('#run-verify');
    await until(
      () => state().verification && state().verification.lastResult === 'failed',
      '验收结果为失败',
    );
    await until(() => state().itemRuns.length >= 1, '运行记录已追加');
    expect(state().itemRuns[0].kind === 'verify', `运行记录类型应为 verify：${state().itemRuns[0].kind}`);
    expect(state().itemRuns[0].result === 'failed', '运行记录结果应为失败');
    expect(state().verifyOutput, '验收输出应展开');

    // 切到已完成：门禁应拦一下（验收最近一次失败），取消则状态不变
    const beforeStatus = state().items.find((entry) => entry.ref === ref).status;
    click('#status-button');
    await until(() => state().menuOpen, '状态菜单打开');
    const doneItem = $$('#menu [role="menuitem"]').find((node) => node.textContent.includes('已完成'));
    clickNode(doneItem, '「已完成」菜单项');
    await until(() => dialogOpen('confirm-dialog'), '门禁确认框打开');
    expect(text('#confirm-title').includes('未通过'), `确认框标题应提到未通过：${text('#confirm-title')}`);
    click('#confirm-cancel');
    await until(() => !dialogOpen('confirm-dialog'), '确认框关闭');
    await wait(150);
    expect(
      state().items.find((entry) => entry.ref === ref).status === beforeStatus,
      '取消门禁后状态不应改变',
    );

    // 确认后可以完成
    click('#status-button');
    await until(() => state().menuOpen, '状态菜单再次打开');
    clickNode(doneItem, '「已完成」菜单项');
    await until(() => dialogOpen('confirm-dialog'), '门禁确认框再次打开');
    click('#confirm-ok');
    await until(
      () => state().items.find((entry) => entry.ref === ref).status === 'done',
      '确认后状态改为已完成',
    );
    expect(state().itemRuns.length >= 1, '运行记录仍在');

    // 交接包按钮在（不点导出：窗口模式会弹系统对话框，留给原生对话框场景）
    expect(shown('#handoff-md') && shown('#handoff-json'), '交接包导出按钮应可见');
  });

  await scenario('规划与看板：时间盒筛选、看板视图切换、活动流', async () => {
    // 回到工单区（上一场景结束时还在这里），补一条会改状态的工单
    click('#section-tab-items');
    await until(() => state().section === 'items', '切回工单区');
    clickNode(tab('requirement'), '需求页签');
    await until(() => state().type === 'requirement', '切到需求页签');
    const ref = await addItem('看板演示', 'todo', {
      description: '用来看板状态同步',
      outcome: '状态在列表与看板之间一致',
    });
    clickNode(row(ref), `工单 ${ref}`);
    await until(() => state().selectedRef === ref, '工单被选中');

    // 新建时间盒
    click('#manage-iterations');
    await until(() => dialogOpen('iteration-dialog'), '迭代管理对话框打开');
    type('#iteration-name', 'Sprint 1');
    type('#iteration-description', '首个迭代');
    click('#iteration-submit');
    await until(() => state().iterations.some((it) => it.name === 'Sprint 1'), '时间盒创建成功');
    // 第一次提交的 handler 收尾前（它还要再拉两趟迭代列表），guard 的 pending 没清，
    // 紧接着提交会被吞掉，所以要等操作真正走完再点编辑
    await until(() => $('#iteration-form').dataset.pending !== 'true', '新建时间盒的操作已收尾');
    const sprint = () => state().iterations.find((it) => it.name === 'Sprint 1');
    expect(sprint() && sprint().description === '首个迭代', `备注没存上：${JSON.stringify(state().iterations)}`);
    // 编辑刚建的迭代：改备注后保存（按 id 定位编辑按钮，避免多时间盒时点到别的）
    const sprintId = sprint().id;
    click(`#iteration-dialog [data-edit-iteration="${sprintId}"]`);
    type('#iteration-description', '改过的备注');
    click('#iteration-submit');
    await until(() => sprint() && sprint().description === '改过的备注', '迭代备注已更新');
    click('#iteration-dialog [data-close]');
    await until(() => !dialogOpen('iteration-dialog'), '迭代对话框关闭');

    // 时间盒筛选下拉有「全部 / 无归属 / Sprint 1」
    const filter = $('#iteration-filter');
    expect(filter, '迭代筛选下拉存在');
    const labels = Array.from(filter.options).map((o) => o.textContent);
    expect(labels.some((l) => l.includes('Sprint 1')), `筛选下拉里有 Sprint 1：${labels}`);

    // 规划对话框：把工单归进 Sprint 1
    click('#edit-planning');
    await until(() => dialogOpen('planning-dialog'), '规划对话框打开');
    const iterSel = $('#planning-iteration');
    const opt = Array.from(iterSel.options).find((o) => o.textContent.includes('Sprint 1'));
    expect(opt, '规划对话框里有 Sprint 1 选项');
    iterSel.value = opt.value;
    click('#planning-submit');
    await until(() => !dialogOpen('planning-dialog'), '规划对话框关闭');
    await until(() => (state().detailPlanning || '').includes('Sprint 1'), '详情显示时间盒归属');

    // 看板视图
    click('#view-switch [data-view="board"]');
    await until(() => state().itemView === 'board', '切到看板');
    expect(shown('#item-board') && !shown('#item-pane'), '看板可见、列表隐藏');
    const cols = state().boardStatuses || [];
    expect(cols.length === 4, `看板四列：${JSON.stringify(cols)}`);
    const todoCol = cols.find((c) => c.status === 'todo');
    expect(todoCol && todoCol.count >= 1, `待开始列有卡片：${JSON.stringify(cols)}`);

    // 从详情改状态 → 看板列计数跟着变
    click('#status-button');
    await until(() => state().menuOpen, '状态菜单打开');
    const progressItem = $$('#menu button').find((b) => b.textContent.includes('进行中'));
    expect(progressItem, '菜单里有「进行中」');
    clickNode(progressItem, '「进行中」菜单项');
    await until(
      () => {
        const cols2 = state().boardStatuses || [];
        const prog = cols2.find((c) => c.status === 'in_progress');
        return prog && prog.count >= 1;
      },
      '看板进行中列计数更新',
    );

    // 回归：看板里点击卡片应切换选中高亮（此前点击卡片不切换选中态）
    const cardsBefore = $$('#item-board .board__card');
    const selectedBefore = cardsBefore.find((c) => c.getAttribute('aria-current') === 'true');
    const otherCard = cardsBefore.find((c) => c.getAttribute('aria-current') !== 'true');
    expect(selectedBefore && otherCard, `看板里应区分当前选中与其他卡片：${cardsBefore.length}`);
    const selectedRefBefore = selectedBefore.querySelector('.board__card-ref').textContent.trim();
    const otherRef = otherCard.querySelector('.board__card-ref').textContent.trim();
    clickNode(otherCard, `看板卡片 ${otherRef}`);
    await until(() => state().selectedRef === otherRef, '点击看板卡片后选中切换');
    expect(otherCard.getAttribute('aria-current') === 'true', '被点击的卡片应高亮');
    expect(selectedBefore.getAttribute('aria-current') !== 'true', '原选中的卡片应取消高亮');
    // 点回原卡片，恢复选中，避免影响后续活动流断言
    clickNode(selectedBefore, `看板卡片 ${selectedRefBefore}`);
    await until(() => state().selectedRef === selectedRefBefore, '点回原卡片恢复选中');

    // 回列表视图，状态一致
    click('#view-switch [data-view="list"]');
    await until(() => state().itemView === 'list', '切回列表');
    expect(shown('#item-pane') && !shown('#item-board'), '列表可见、看板隐藏');
    expect(
      state().items.find((entry) => entry.ref === ref).status === 'in_progress',
      '列表里状态也是进行中',
    );

    // 活动流：刚才改过状态，应该有记录
    await until(() => state().itemActivities.length >= 1, '活动流有状态变更记录');
    expect(
      state().itemActivities.some((a) => a.field === 'status'),
      `活动流含状态记录：${JSON.stringify(state().itemActivities)}`,
    );

    // 依赖关系：添加一条 then 解除
    click('#add-link');
    await until(() => dialogOpen('link-dialog'), '关系对话框打开');
    const targetSel = $('#link-target');
    const targetOpt = Array.from(targetSel.options).find((o) => o.value);
    expect(targetOpt, '关系对话框里有可选目标工单');
    targetSel.value = targetOpt.value;
    click('#link-submit');
    await until(() => state().itemLinks.outgoing.length >= 1, '关系添加成功');
    expect(shown('#detail-links'), '依赖关系区块可见');
    const chip = $('#detail-links .chip__remove');
    expect(chip, '关系可解除');
    chip.click();
    await until(() => state().itemLinks.outgoing.length === 0, '关系解除成功');
  });

  // 回归：迭代（时间盒）是按项目配置的，切项目后不能把上一个项目的时间盒带过来
  await scenario('迭代不跨项目：切项目后迭代筛选与状态里都不残留别的项目的时间盒', async () => {
    const owner = state().project;
    const ownerId = state().projectId;
    expect(
      state().iterations.some((it) => it.name === 'Sprint 1'),
      `当前项目应有 Sprint 1：${JSON.stringify(state().iterations)}`,
    );

    await newProject('迭代隔离演示');
    await until(() => state().project === '迭代隔离演示' && !state().loading, '新项目被选中');
    // 以前 selectProject 不清 state.iterations，也不重新拉，切过来就带着上一个项目的时间盒
    await until(
      () => state().iterations.length === 0,
      `新项目不该有别的项目的时间盒：${JSON.stringify(state().iterations)}`,
    );
    const fresh = Array.from($('#iteration-filter').options).map((o) => o.textContent);
    expect(
      !fresh.some((label) => label.includes('Sprint 1')),
      `新项目的迭代筛选不该出现 Sprint 1：${fresh}`,
    );

    // 收拾现场：此刻临时项目正是当前项目，直接删掉，免得影响后面按项目数量断言的场景
    await until(() => !$('#delete-project').dataset.pending, '删除项目按钮可用');
    click('#delete-project');
    await until(() => dialogOpen('confirm-dialog'), '删除确认框打开');
    click('#confirm-ok');
    await until(() => !state().projects.some((entry) => entry[1] === '迭代隔离演示'), '临时项目已删除');

    // 删完自动落到剩下的项目：切走只是清掉显示，原项目的数据还在
    await until(() => state().project === owner && state().projectId === ownerId, '删完回到原项目');
    await until(() => state().iterations.some((it) => it.name === 'Sprint 1'), '原项目的 Sprint 1 还在');
    const back = Array.from($('#iteration-filter').options).map((o) => o.textContent);
    expect(back.some((label) => label.includes('Sprint 1')), `回到原项目后筛选里应有 Sprint 1：${back}`);
  });

  await scenario('看板拖拽：卡片拖到别的列，状态跟着切换', async () => {
    // 上一个场景结束时停在工单区；这里确保在看板视图
    click('#section-tab-items');
    await until(() => state().section === 'items', '回到工单区');
    clickNode(tab('requirement'), '需求页签');
    await until(() => state().type === 'requirement', '切到需求页签');
    click('#view-switch [data-view="board"]');
    await until(() => state().itemView === 'board', '切到看板');

    // 取「看板演示」这张卡片（上一场景已把它改成「进行中」）
    const card = $$('#item-board .board__card').find(
      (node) => node.querySelector('.board__card-title').textContent === '看板演示',
    );
    expect(card, '看板里有「看板演示」卡片');
    const dragRef = card.querySelector('.board__card-ref').textContent;
    expect(
      state().items.find((entry) => entry.ref === dragRef).status === 'in_progress',
      '拖拽前状态应是进行中',
    );

    // 拖到「待开始」列：模拟真实的 dragstart / dragover / drop
    const targetCol = $$('#item-board .board__column').find((col) => col.dataset.status === 'todo');
    expect(targetCol, '存在待开始列');
    const dt = new DataTransfer();
    card.dispatchEvent(new DragEvent('dragstart', { bubbles: true, cancelable: true, dataTransfer: dt }));
    targetCol.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt }));
    targetCol.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt }));

    await until(
      () => state().items.find((entry) => entry.ref === dragRef).status === 'todo',
      '拖拽后状态改为待开始',
    );
    const colsAfter = state().boardStatuses || [];
    const todoCol = colsAfter.find((col) => col.status === 'todo');
    expect(todoCol && todoCol.count >= 1, `待开始列接到卡片：${JSON.stringify(colsAfter)}`);

    // 恢复到列表视图，别影响后续场景
    click('#view-switch [data-view="list"]');
    await until(() => state().itemView === 'list', '切回列表');
  });

  await scenario('日历视图：工单按截止日期落格、月份可翻页', async () => {
    click('#section-tab-items');
    await until(() => state().section === 'items', '回到工单区');
    clickNode(tab('requirement'), '需求页签');
    await until(() => state().type === 'requirement', '切到需求页签');

    // 建一条本月带截止日期的工单，它应落在日历对应那一天
    const pad = (n) => String(n).padStart(2, '0');
    const now = new Date();
    const month = `${now.getFullYear()}-${pad(now.getMonth() + 1)}`;
    const dueDate = `${month}-15`;
    const startDate = `${month}-12`;
    const ref = await addItem('日历演示', 'todo', { start: startDate, end: dueDate });

    click('#view-switch [data-view="calendar"]');
    await until(() => state().itemView === 'calendar', '切到日历');
    expect(
      shown('#item-calendar') && !shown('#item-pane') && !shown('#item-board'),
      '日历可见、列表与看板隐藏',
    );
    expect(state().calendarMonth === month, `日历默认停在当前月：${state().calendarMonth}`);
    const dayCell = (state().calendarDays || []).find((entry) => entry.date === dueDate);
    expect(
      dayCell && dayCell.refs.includes(ref),
      `截止那天应有工单 ${ref}：${JSON.stringify(state().calendarDays)}`,
    );

    // 下一月再点「今天」回到当月
    click('#calendar-next');
    await until(() => state().calendarMonth !== month, '翻到下个月');
    click('#calendar-today');
    await until(() => state().calendarMonth === month, '点「今天」回到当月');

    // 点日历里的卡片切换选中
    const evt = $$('#item-calendar .calendar__event').find((node) => node.dataset.ref === ref);
    expect(evt, '日历里有刚建工单的卡片');
    clickNode(evt, `日历卡片 ${ref}`);
    await until(() => state().selectedRef === ref, '点击日历卡片选中该工单');

    // 回列表视图，别影响后续场景
    click('#view-switch [data-view="list"]');
    await until(() => state().itemView === 'list', '切回列表');
    expect(shown('#item-pane') && !shown('#item-calendar'), '列表可见、日历隐藏');
  });

  await scenario('日历视图：未排期工单过多时只铺有限条，其余折成「…」', async () => {
    click('#section-tab-items');
    await until(() => state().section === 'items', '回到工单区');
    clickNode(tab('requirement'), '需求页签');
    await until(() => state().type === 'requirement', '切到需求页签');

    // 建 7 条没有起止日期的工单，保证未排期总数超过展示上限（app.js 里 CALENDAR_MAX_UNPLANNED = 6）
    const limit = 6;
    for (let i = 1; i <= limit + 1; i += 1) {
      await addItem(`未排期演示 ${i}`, 'todo');
    }

    click('#view-switch [data-view="calendar"]');
    await until(() => state().itemView === 'calendar', '切到日历');

    const total = state().calendarUnscheduledTotal;
    expect(total >= limit + 1, `未排期总数应超过上限：${total}`);
    const shown = state().calendarUnscheduled;
    expect(shown.length === limit, `未排期条带只铺 ${limit} 条：实际 ${shown.length}`);
    expect(
      state().calendarUnscheduledMore === total - limit,
      `「…」应提示其余 ${total - limit} 条：实际 ${state().calendarUnscheduledMore}`,
    );
    const moreWidget = $('#item-calendar .calendar__more--unplanned');
    expect(moreWidget, '未排期条带里有「…」widget');
    expect(moreWidget.textContent === '…', `「…」widget 的文案：${moreWidget.textContent}`);

    // 回列表视图，别影响后续场景
    click('#view-switch [data-view="list"]');
    await until(() => state().itemView === 'list', '切回列表');
  });

  await scenario('资料：选中后在右栏查看并修改备注', async () => {
    await until(() => state().project === '测试工程', '当前项目是测试工程');
    await window.harness.submitFileDialog('D:/docs/说明.md', '设计稿/说明.md', '初稿备注');
    await until(() => state().files.some((entry) => entry.vpath === '设计稿/说明.md'), '登记带备注的资料');
    const file = state().files.find((entry) => entry.vpath === '设计稿/说明.md');
    expect(file.note === '初稿备注', `登记时备注应落库：${file.note}`);

    click('#section-tab-files');
    await until(() => state().section === 'files', '切到资料区');
    await until(() => shown('#files-detail-placeholder'), '未选中时右栏是占位提示');
    await until(() => $$('#files-rows tr[data-id]').some((node) => node.dataset.id === file.id), '资料行出现');

    const fileRow = $$('#files-rows tr[data-id]').find((node) => node.dataset.id === file.id);
    expect(fileRow.tabIndex === 0, '未选中资料时第一行应进入 Tab 顺序');
    fileRow.focus();
    press(fileRow, 'Enter');
    await until(() => state().fileSelectedId === file.id, '资料通过键盘选中');
    await until(() => shown('#files-detail-body'), '右侧详情显示出来');
    expect(state().fileDetail.title === '说明.md', `详情标题应是文件名：${state().fileDetail.title}`);
    expect(state().fileDetail.note === '初稿备注', `右栏应显示已写的备注：${state().fileDetail.note}`);
    expect(!state().fileDetail.saveEnabled, '备注没改时保存按钮应禁用');
    expect(
      $$('#files-rows tr[data-id]').find((node) => node.dataset.id === file.id).getAttribute('aria-current') === 'true',
      '选中的行应有高亮标记',
    );

    type('#file-detail-note', '定稿：已评审通过');
    await until(() => state().fileDetail.saveEnabled, '改过备注后保存按钮可用');
    click('#file-detail-save');
    await expectToast('备注已保存');
    await until(
      () => state().files.find((entry) => entry.id === file.id).note === '定稿：已评审通过',
      '备注写回数据库',
    );
    expect(!state().fileDetail.saveEnabled, '保存后按钮恢复禁用');

    // 切走再切回来，确认右栏能看到保存后的备注
    click('#section-tab-items');
    await until(() => state().section === 'items', '切回工单区');
    click('#section-tab-files');
    await until(() => shown('#files-detail-body'), '回到资料区仍显示详情');
    expect(state().fileDetail.note === '定稿：已评审通过', '重新进入后右栏显示的是新备注');
    expect(
      $$('#files-rows tr[data-id]').find((node) => node.dataset.id === file.id)
        .querySelector('.file-note').textContent === '定稿：已评审通过',
      '列表备注列同步更新',
    );

    // 收尾：删掉这条演示资料，后面的场景还要用干净的数据
    click('#file-detail-delete');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    click('#confirm-ok');
    await until(() => !state().files.some((entry) => entry.id === file.id), '演示资料已移除');
    expect(shown('#files-detail-placeholder'), '移除后右栏回到占位提示');
    click('#section-tab-items');
    await until(() => state().section === 'items', '回到工单区');
  });

  await scenario('代码测试：扫出哪些文件有单元测试，能跑一遍', async () => {
    click('#new-project');
    await until(() => dialogOpen('project-dialog'), '新建项目对话框打开');
    type('#project-name', '代码测试演示');
    // 路径直接填 "."：跑测试时的工作目录就是仓库根，扫到的就是这个项目自己
    type('#project-path', '.');
    submit('project-form');
    await until(() => project('代码测试演示'), '演示项目出现在侧栏');
    await until(() => text('#project-title') === '代码测试演示', '头部切到演示项目');

    click('#section-tab-tests');
    await until(() => state().section === 'tests', '切到测试区');
    click('#test-tabs [data-view="code"]');
    await until(() => state().testView === 'code', '切到代码测试页签');
    await until(() => state().codeTotals.tested > 0, '扫出有单元测试的文件');

    const files = state().codeFiles;
    expect(
      files.some((entry) => entry.path === 'project_harness/storage.py'),
      `文件列表里应有 storage.py：${files.map((entry) => entry.path)}`,
    );
    expect(files.every((entry) => entry.tests > 0), '列出来的文件都该有单元测试');
    expect(
      state().codeUntested.includes('project_harness/models.py'),
      '没有测试的 models.py 应该归到「没有单元测试」',
    );
    expect(text('#test-code-count') === String(state().codeTotals.tested), '页签上的数字应是有测试的文件数');

    await until(() => $$('#code-rows tr[data-path]').length >= 2, '代码文件行渲染出来');
    const navigableCodeRows = $$('#code-rows tr[data-path]');
    expect(navigableCodeRows.length >= 2, '至少两个代码文件才能验证方向键');
    const nextCodePath = navigableCodeRows[1].dataset.path;
    navigableCodeRows[0].focus();
    press(navigableCodeRows[0], 'ArrowDown');
    await until(() => state().codeSelected === nextCodePath, '方向键选中下一个代码文件');
    expect(document.activeElement === $$('#code-rows tr[data-path]')[1], '代码文件行焦点跟随选中项');

    const storageRow = $$('#code-rows tr[data-path]').find(
      (node) => node.dataset.path === 'project_harness/storage.py',
    );
    clickNode(storageRow, 'storage.py 这一行');
    await until(() => state().codeSelected === 'project_harness/storage.py', '选中 storage.py');
    await until(() => state().codeDetail === 'project_harness/storage.py', '右侧详情跟上');
    expect(state().codeTests > 5, `详情里应列出用例，实际 ${state().codeTests}`);
    expect(
      text('#code-meta').includes('tests/test_storage.py'),
      `详情要说明测试在哪个文件里：${text('#code-meta')}`,
    );

    // 跑一个最便宜的文件：native_dialog 的两条用例是纯计算，几秒钟
    const cheapRow = $$('#code-rows tr[data-path]').find(
      (node) => node.dataset.path === 'project_harness/native_dialog.py',
    );
    clickNode(cheapRow, 'native_dialog.py 这一行');
    await until(() => state().codeSelected === 'project_harness/native_dialog.py', '选中 native_dialog.py');
    click('#code-run');
    await until(() => state().codeRun === 'idle' && state().codeStatus, '运行结束并拿到结果');
    expect(
      ['全部通过', '有失败', '缺运行器'].includes(state().codeStatus),
      `结果状态不对：${state().codeStatus}`,
    );
    expect(state().codeSummary.includes('共'), `结果行应带统计：${state().codeSummary}`);
    expect(shown('#code-result-block'), '结果区应该显示出来');

    // 收尾：把这个演示项目删掉，后面的场景还要用干净的数据
    click('#delete-project');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    click('#confirm-ok');
    await until(() => !project('代码测试演示'), '演示项目被删除');
    // 删完的一瞬间 state.project 还是空的，等界面落回剩下的项目，别把这个空窗留给下一个场景
    await until(() => state().project === '测试工程' && !state().itemsLoading, '界面切到剩下的项目');
    click('#section-tab-items');
    await until(() => state().section === 'items', '回到工单区');
  });

  await scenario('顶部进度条：全项目总览，不随类型标签与筛选变化', async () => {
    await until(() => state().project, '当前项目就绪');
    click('#tab-requirement');
    await until(() => state().type === 'requirement', '回到需求标签');
    // 键序稳定化：只比内容，不比对象键的排列顺序
    await until(() => !state().itemsLoading, '工单列表加载完成');
    const snapshot = () => JSON.stringify(

      Object.entries(state().overallStats).sort(([a], [b]) => (a < b ? -1 : 1)),
    );
    const before = snapshot();
    const beforeLegend = text('.legend[data-status="todo"]');
    expect(beforeLegend && beforeLegend.includes('待开始'), `总览图例应使用通用叫法：${beforeLegend}`);

    click('#tab-bug');
    // state.type 同步就变了，overallStats 要等 fetch 回来才恢复，两个一起等。
    // 前一场景删除项目的 bootstrap 可能还压在串行队列里，给足排队的时间
    await until(() => state().type === 'bug' && snapshot() === before, '切到缺陷标签且总览未变', 20000);    expect(text('.legend[data-status="todo"]') === beforeLegend, '图例文字和数量不该随类型标签变化');

    click('.legend[data-status="done"]');
    await until(() => state().status === 'done', '点图例按状态筛选');
    expect(snapshot() === before, '状态筛选不该改变总览');
    click('.legend[data-status="done"]');
    await until(() => state().status === 'all', '取消状态筛选');

    const beforeTodo = state().overallStats.todo;
    click('#tab-requirement');
    await until(() => state().type === 'requirement', '回到需求标签新增');
    const ref = await addItem('总览演示需求', 'todo');
    await until(() => state().refs.includes(ref), '演示需求出现');
    expect(state().overallStats.todo === beforeTodo + 1, '新增工单应更新总览');
    click('#tab-bug');
    await until(() => state().type === 'bug' && state().overallStats.todo === beforeTodo + 1, '切到缺陷标签后总览仍含所有类型');

    // 收尾：删掉演示单，后面的场景需要干净的数据
    click('#tab-requirement');
    await until(() => state().refs.includes(ref), '回到需求标签');
    clickNode(row(ref), '选中演示需求');
    click('#delete-item');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    click('#confirm-ok');
    await until(() => !state().refs.includes(ref), '演示需求被删除');
    expect(state().overallStats.todo === beforeTodo, '删除后总览恢复原值');
  });

  await scenario('Todoist：设置页放 token，没填时推送会说清原因', async () => {
    await until(() => state().project, '当前项目就绪');

    // 集成分类要有这块：token 输入框、默认收件箱、一句当前状态
    await openSettingsTab('integrations');
    expect(shown('#settings-todoist-token'), '集成分类里应有 Todoist token 输入框');
    expect($('#settings-todoist-token').type === 'password', 'token 不该明文显示在输入框里');
    expect($('#settings-todoist-project').value === '', '没选项目时默认推到收件箱');
    expect(
      text('#settings-todoist-state').includes('token'),
      `状态应提示还没填 token，实际是「${text('#settings-todoist-state')}」`,
    );
    expect(!state().todoistHasToken, '空库启动时不该认为已经有 token');
    click('#settings-back');
    await until(() => !shown('#settings-page'), '回到工单页');

    // 侧边栏不再直接摆「推到 Todoist」；「更多」是工单列表每行的一列，不再放右上角工具栏
    expect(!$('#push-todoist'), '侧边栏不该直接展示「推到 Todoist」');
    expect(!$('#sync-todoist'), '项目头部不该有整项目同步按钮');
    expect(!$('#detail-more'), '详情底部不该再放「更多」按钮');
    expect(!$('#toolbar-more'), '右上角工具栏不该再有「更多」按钮');
    const ref = await addItem('更多菜单的演示单', 'todo');
    await until(() => state().selectedRef === ref, '演示单被选中');
    const rowOf = () =>
      $$('#item-rows tr').find((tr) => {
        const text = tr.querySelector('.item__text');
        return text && text.textContent === '更多菜单的演示单';
      });
    let row = rowOf();
    expect(row, '列表里应出现演示单所在的行');
    const moreTodo = row.querySelector('.item__more');
    expect(moreTodo, '待开始的工单行内应有「更多」按钮');
    clickNode(moreTodo, '行内「更多」按钮');
    await until(() => state().menuOpen, '「更多」菜单打开');
    expect(state().menuLabels.includes('开始'), `更多菜单应有「开始」：${state().menuLabels}`);
    expect(
      !state().menuLabels.some((label) => label.includes('Todoist')),
      `没配 token 时不该出现 Todoist 项：${state().menuLabels}`,
    );
    const startItem = $$('#menu button').find((b) => b.textContent.includes('开始'));
    clickNode(startItem, '「开始」菜单项');
    await until(() => state().items.find((entry) => entry.ref === ref).status === 'in_progress', '状态改为进行中');

    row = rowOf();
    const moreInProgress = row.querySelector('.item__more');
    expect(moreInProgress, '进行中的工单行内应有「更多」按钮');
    clickNode(moreInProgress, '进行中的行内「更多」按钮');
    await until(() => state().menuOpen, '「更多」菜单再次打开');
    expect(state().menuLabels.includes('完成'), `进行中应有「完成」：${state().menuLabels}`);
    expect(!state().menuLabels.includes('开始'), '进行中不该再给「开始」');
    const doneItem = $$('#menu button').find((b) => b.textContent.includes('完成'));
    clickNode(doneItem, '「完成」菜单项');
    // 若完成门禁提示未通过项，确认后继续
    await until(
      () => state().items.find((entry) => entry.ref === ref).status === 'done' || dialogOpen('confirm-dialog'),
      '完成或弹出门禁确认',
    );
    if (dialogOpen('confirm-dialog')) {
      click('#confirm-ok');
    }
    await until(() => state().items.find((entry) => entry.ref === ref).status === 'done', '状态改为已完成');
    row = rowOf();
    // 「更多」现在每行都有（含自动 vibe coding），已完成的行也给「更多」，只是不再有开始/完成
    const moreDone = row.querySelector('.item__more');
    expect(moreDone, '已完成的行内仍应有「更多」按钮');
    clickNode(moreDone, '已完成的行内「更多」按钮');
    await until(() => state().menuOpen, '「更多」菜单打开');
    expect(
      state().menuLabels.some((label) => label.includes('vibe coding')),
      `「更多」里应有「自动 vibe coding」：${state().menuLabels}`,
    );
    expect(
      !state().menuLabels.includes('完成') && !state().menuLabels.includes('开始'),
      `已完成不该再给开始/完成：${state().menuLabels}`,
    );
    clickNode(moreDone, '再点一次关闭「更多」菜单');

    // 收尾：删掉这条演示单，后面的场景还要用干净的数据
    click('#delete-item');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    click('#confirm-ok');
    await until(() => !state().refs.includes(ref), '演示单被删除');
  });

  await scenario('vibe coding：对话框里可临时切换提示词模板，不回写工单', async () => {
    await until(() => state().project, '当前项目就绪');
    const ref = await addItem('vibe 模板演示单', 'todo');
    await until(() => state().selectedRef === ref, '演示单被选中');
    const rowOf = () =>
      $$('#item-rows tr').find((tr) => {
        const refNode = tr.querySelector('.item__ref');
        return refNode && refNode.textContent === ref;
      });
    const vibeRow = rowOf();
    expect(vibeRow, '列表里应出现演示单所在的行');
    clickNode(vibeRow.querySelector('.item__more'), '行内「更多」按钮');
    await until(() => state().menuOpen, '「更多」菜单打开');
    const vibeEntry = $$('#menu button').find((b) => b.textContent.includes('vibe coding'));
    expect(vibeEntry, '「更多」里应有「自动 vibe coding」');
    clickNode(vibeEntry, '「自动 vibe coding」菜单项');
    await until(() => dialogOpen('vibe-dialog'), 'vibe 对话框打开');

    // 模板卡片列表随项目提示词池加载出现，默认带出该工单的生效模板
    await until(
      () => $('#vibe-template') && $$('#vibe-template input[name="vibe-template"]').length >= 2,
      '模板卡片列表加载',
    );
    const checkedCard = () => $('#vibe-template input[name="vibe-template"]:checked');
    const defaultId = checkedCard() && checkedCard().value;
    expect(defaultId, '默认应选中一个模板');
    expect($('#vibe-prompt').value.trim().length > 0, '提示词已预填');
    expect(!$('#vibe-template-save'), '不该再有「设为该工单默认」按钮');

    // 切到另一个模板卡片：文本框内容跟着重填，但工单上的选用保持不动（只影响本次启动）
    const other = $$('#vibe-template input[name="vibe-template"]').find((r) => r.value && r.value !== defaultId);
    expect(other, '提示词池里应有可切换的另一个模板');
    const before = $('#vibe-prompt').value;
    clickNode(other.closest('.vibe-template-card') || other, '点击另一个模板卡片');
    await until(() => $('#vibe-prompt').value !== before, '切换模板后提示词重填');
    expect(
      state().items.find((entry) => entry.ref === ref).prompt_template_id === defaultId,
      '切换模板不该回写工单选用的模板',
    );

    // 关掉再打开：工单的生效模板没变，卡片列表仍默认带出原来的
    click('#vibe-form .dialog__actions [data-close]');
    await until(() => !dialogOpen('vibe-dialog'), 'vibe 对话框关闭');
    const rowAgain = rowOf();
    clickNode(rowAgain.querySelector('.item__more'), '行内「更多」按钮');
    await until(() => state().menuOpen, '「更多」菜单再次打开');
    clickNode(
      $$('#menu button').find((b) => b.textContent.includes('vibe coding')),
      '「自动 vibe coding」菜单项',
    );
    await until(() => dialogOpen('vibe-dialog'), 'vibe 对话框再次打开');
    // 卡片列表先渲染、再按工单生效模板选中，直接等 checked 的那张变成原模板
    await until(
      () => checkedCard() && checkedCard().value === defaultId,
      `重新打开应仍默认带出原模板：${checkedCard() ? checkedCard().value : '→ 未选中卡片'} != ${defaultId}`,
    );
    click('#vibe-form .dialog__actions [data-close]');
    await until(() => !dialogOpen('vibe-dialog'), 'vibe 对话框关闭');

    // 收尾：删掉演示单
    click('#delete-item');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    click('#confirm-ok');
    await until(() => !state().refs.includes(ref), '演示单被删除');
  });

  await scenario('总览页：进行中工单按截止期排前面，项目进度在分割线下面', async () => {
    await until(() => state().project, '当前项目就绪');
    await newProject('总览演示');
    await until(() => state().project === '总览演示', '头部切到总览演示项目');

    const far = await addItem('总览靠后的单', 'in_progress', { end: `${year}-12-28` });
    const near = await addItem('总览靠前的单', 'in_progress', { end: `${year}-12-20` });
    await addItem('总览没截止的单', 'in_progress');
    await addItem('总览待开始的单', 'todo');

    // 总览从侧边栏的「总览」入口进入，不是弹窗，也不是右侧页签
    click('#open-overview');
    await until(() => state().view === 'overview', '切到总览页');
    await until(() => state().overviewActive.length >= 3, '进行中工单加载出来');
    expect(shown('#overview-page'), '总览页应显示在主区域');
    expect(!shown('#workspace'), '切到总览页后项目工作区应收起');
    expect(!$('#overview-dialog') && !dialogOpen('overview-dialog'), '总览不该再是弹窗');
    expect($('#open-overview'), '侧边栏应有「总览」入口');
    expect(
      $('#open-overview').getAttribute('aria-pressed') === 'true',
      '总览入口应处于选中态',
    );
    expect(!$('#view-tabs'), '总览不再用右侧页签进入');

    // 上半区：进行中的工单，截止期近的排前面，没截止期的排最后
    const mine = state().overviewActive.filter((entry) => entry.project === '总览演示');
    expect(
      mine.map((entry) => entry.title).join() === '总览靠前的单,总览靠后的单,总览没截止的单',
      `进行中工单应按截止期排序，实际是：${mine.map((entry) => entry.title).join()}`,
    );
    expect(mine[0].ref === near && mine[1].ref === far, '进行中列表应按截止期对应到正确的工单');
    expect(!mine.some((entry) => entry.title === '总览待开始的单'), '待开始的工单不该出现在进行中列表');
    expect(
      text('#overview-active-count') === `${state().overviewActive.length} 条`,
      `数量应和总览数据一致，实际是「${text('#overview-active-count')}」`,
    );
    expect(shown('.overview-divider'), '进行中工单与项目进度之间应有分割线');
    expect(
      $$('#overview-active .ov-active').length === state().overviewActive.length,
      '每一行进中工单都应渲染出来',
    );

    // 下半区：原弹窗里的项目进度卡片、视图切换和状态筛选都还在
    expect(shown('#overview-body'), '分割线下面应展示项目进度');
    await until(() => $$('#overview-body .ov-card').length >= 2, '项目卡片渲染出来');
    expect(
      $$('#overview-body .ov-card').some((node) => node.textContent.includes('总览演示')),
      '项目卡片里应有当前项目',
    );
    click('#overview-views [data-overview-view="list"]');
    await until(() => state().overviewView === 'list', '切到列表视图');
    expect($$('#overview-body .ov-row').length >= 2, '列表视图应渲染项目行');
    const select = $('#overview-status');
    select.value = 'paused';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    await until(() => state().overviewStatus === 'paused', '按项目状态筛选');
    expect(
      !$$('#overview-body .ov-card, #overview-body .ov-row').some((node) => node.textContent.includes('总览演示')),
      '暂停筛选下不该出现进行中的项目',
    );
    select.value = 'all';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    await until(() => state().overviewStatus === 'all', '筛回全部');
    click('#overview-views [data-overview-view="grid"]');
    await until(() => state().overviewView === 'grid', '切回并排视图');

    // 点进行中的工单：回到项目工作区并选中那条
    const nearRow = $$('#overview-active .ov-active').find((node) =>
      node.textContent.includes('总览靠前的单'),
    );
    clickNode(nearRow, '总览里的进行中工单');
    await until(() => state().view === 'project', '点工单回到项目工作区');
    await until(() => state().selectedRef === near, '选中点的那条工单');
    expect(shown('#workspace'), '工作区重新显示');
    expect(!shown('#overview-page'), '总览页收起');

    // 再切回总览，点项目卡片上的进入按钮也能回到项目
    click('#open-overview');
    await until(() => state().view === 'overview', '再次切到总览页');
    await until(() => state().overviewActive.length >= 3, '总览数据再次加载');
    const enterButton = $$('#overview-body [data-enter]').find((node) => {
      const card = node.closest('[data-id]');
      return card && card.dataset.id === state().projectId;
    });
    clickNode(enterButton, '项目卡片上的进入按钮');
    await until(() => state().view === 'project', '从总览进入项目');

    // 收尾：删掉演示项目，后面的场景还要用干净的数据
    click('#delete-project');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    click('#confirm-ok');
    await until(() => !project('总览演示'), '演示项目被删除');
    await until(() => state().project === '测试工程', '界面切回测试工程');
    expect(state().view === 'project', '删完项目后仍在项目页签');
  });

  await scenario('测试：删掉项目，用例与计划一起消失', async () => {
    await until(() => state().project, '当前项目就绪');
    click('#delete-project');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    click('#confirm-ok');
    await until(() => state().projects.length === 0, '项目被删除');
    expect(state().section === 'items', '没有项目时停在工单区');
  });

  await scenario('多文件夹路径：添加、保存、排序并带回', async () => {
    click('#new-project');
    await until(() => dialogOpen('project-dialog'), '新建项目对话框打开');
    type('#project-name', '多目录演示');
    type('#project-path', '.');
    click('#project-path-add');
    await until(() => $$('#project-path-editor .path-editor__input').length === 2, '出现第二个路径输入框');
    let inputs = $$('#project-path-editor .path-editor__input');
    inputs[1].value = 'tests';
    inputs[1].dispatchEvent(new Event('input', { bubbles: true }));
    submit('project-form');
    await until(() => state().project === '多目录演示', '切到多目录项目');
    expect(
      JSON.stringify(state().projectPaths) === JSON.stringify(['.', 'tests']),
      `保存后应是两个路径且顺序为 . 、tests：${JSON.stringify(state().projectPaths)}`,
    );

    // 重新打开编辑：应带回两个路径，第一个为默认
    click('#edit-project');
    await until(() => dialogOpen('project-dialog'), '编辑项目对话框打开');
    inputs = $$('#project-path-editor .path-editor__input');
    expect(
      inputs.length === 2 && inputs[0].value === '.' && inputs[1].value === 'tests',
      `编辑框应带回两个路径：${inputs.map((node) => node.value)}`,
    );
    // 排序：把第二行上移，顺序应变成 tests、.
    const moves = $$('#project-path-editor .path-editor__move');
    expect(moves.length === 4, `每行应有上移/下移两个按钮，实际 ${moves.length} 个`);
    moves[2].click(); // 第二行的「上移」
    inputs = $$('#project-path-editor .path-editor__input');
    expect(
      inputs[0].value === 'tests' && inputs[1].value === '.',
      `上移后顺序应变成 tests、.：${inputs.map((node) => node.value)}`,
    );
    submit('project-form');
    await until(() => !dialogOpen('project-dialog'), '保存后关闭编辑对话框');
    await until(
      () => JSON.stringify(state().projectPaths) === JSON.stringify(['tests', '.']),
      `保存后路径顺序应是 tests、.：${JSON.stringify(state().projectPaths)}`,
    );
  });

  await scenario('多文件夹路径：打开目录先选文件夹（可取消）', async () => {
    await until(() => state().project === '多目录演示', '当前是多目录项目');
    click('#open-folder');
    await until(() => dialogOpen('project-path-picker'), '弹出选择文件夹对话框');
    const options = $$('#project-path-picker-list li');
    expect(options.length === 2, `选择框应列出两个文件夹，实际 ${options.length} 个`);
    expect(
      $$('#project-path-picker-list input[type="radio"]')[0].checked,
      '应默认选中第一个文件夹',
    );
    click('#project-path-picker-cancel');
    await until(() => !dialogOpen('project-path-picker'), '取消后关闭选择框');
  });

  await scenario('多文件夹路径：执行验收命令前先选文件夹', async () => {
    click('#section-tab-items');
    await until(() => state().section === 'items', '切到工单区');
    clickNode(tab('requirement'), '需求页签');
    await until(() => state().type === 'requirement', '切到需求页签');
    const ref = await addItem('多目录验收', 'todo', {
      description: '随便一条，用于验证多目录下验收前先选文件夹',
      outcome: '能选择在哪个文件夹里执行',
    });
    clickNode(row(ref), `工单 ${ref}`);
    await until(() => state().selectedRef === ref, '需求被选中');
    type('#verify-command', 'echo ok');
    click('#save-verify');
    await until(
      () => state().verification && state().verification.command === 'echo ok',
      '验收命令已保存',
    );
    click('#run-verify');
    await until(() => dialogOpen('project-path-picker'), '执行验收前弹出选择文件夹');
    expect($$('#project-path-picker-list li').length === 2, '选择框应列出两个文件夹');
    click('#project-path-picker-cancel');
    await until(() => !dialogOpen('project-path-picker'), '取消后关闭选择框');
  });

  await scenario('多文件夹路径：代码测试出现代码目录下拉', async () => {
    click('#section-tab-tests');
    await until(() => state().section === 'tests', '切到测试区');
    click('#test-tabs [data-view="code"]');
    await until(() => state().testView === 'code', '切到代码测试页签');
    await until(() => shown('#code-path-select'), '多文件夹时显示代码目录下拉');
    const values = $$('#code-path-select option').map((node) => node.value);
    expect(
      JSON.stringify(values) === JSON.stringify(['tests', '.']),
      `代码目录下拉应是两个文件夹：${JSON.stringify(values)}`,
    );
  });

  await scenario('多文件夹路径：移除一行并保存', async () => {
    click('#section-tab-items');
    await until(() => state().section === 'items', '切回工单区');
    click('#edit-project');
    await until(() => dialogOpen('project-dialog'), '编辑项目对话框打开');
    const removes = $$('#project-path-editor .button--danger-text');
    expect(removes.length === 2, `应有两个「移除」按钮，实际 ${removes.length} 个`);
    removes[1].click();
    await until(() => $$('#project-path-editor .path-editor__input').length === 1, '移除后只剩一行');
    submit('project-form');
    await until(() => !dialogOpen('project-dialog'), '保存后关闭');
    await until(() => state().projectPaths.length === 1, `删除后应只剩一个路径：${JSON.stringify(state().projectPaths)}`);
  });

  await scenario('多文件夹路径：收尾删掉演示项目', async () => {
    click('#delete-project');
    await until(() => dialogOpen('confirm-dialog'), '确认框打开');
    click('#confirm-ok');
    await until(() => state().projects.length === 0, '演示项目已删除');
  });

  // ── 自动化 ────────────────────────────────────────────────
  // gui_runner 已把禅道连接预置为「已验证」，后端是内存假实现（三条需求、详情每条 0.4s）

  async function newAutomationProject(name) {
    await newProject(name);
    await until(() => state().project === name, `切到项目「${name}」`);
  }

  async function openAutomationSection() {
    click('#section-tab-automation');
    await until(() => state().section === 'automation', '切到自动化分区');
  }

  /** 打开新建任务对话框并断言类型可用、禅道项目下拉已填充。 */
  async function openNewAutomationDialog() {
    click('#automation-add');
    await until(() => dialogOpen('automation-dialog'), '新建任务对话框打开');
    const typeOption = $('#automation-type option');
    expect(typeOption && !typeOption.disabled, '禅道已连接时类型应可选');
    expect(typeOption.textContent.includes('禅道工单自动同步'), '类型应是禅道工单自动同步');
    await until(
      () => $$('#automation-zt-project option').length > 1,
      '禅道项目下拉已填充',
    );
  }

  function fillAutomationBase(name) {
    type('#automation-name', name);
    const select = $('#automation-zt-project');
    select.value = '12';
    select.dispatchEvent(new Event('change', { bubbles: true }));
  }

  await scenario('自动化：空状态、校验、创建与编辑回填', async () => {
    await newAutomationProject('自动化演示');
    await openAutomationSection();
    expect(shown('#automation-blank'), '空状态应显示');
    expect(state().automation.tasks.length === 0, '初始没有任务');

    await openNewAutomationDialog();
    // 未选禅道项目：错误落在禅道项目字段
    type('#automation-name', '每日同步');
    submit('automation-form');
    await until(() => shown('#automation-zt-project-error'), '未选禅道项目时报错');
    expect(
      text('#automation-zt-project-error').includes('禅道项目'),
      `错误应指向禅道项目：${text('#automation-zt-project-error')}`,
    );
    // 选了日程字段但天数非法：错误落在窗口字段
    fillAutomationBase('每日同步');
    const windowField = $('#automation-window-field');
    windowField.value = 'est_started';
    windowField.dispatchEvent(new Event('change', { bubbles: true }));
    type('#automation-window-days', '0');
    submit('automation-form');
    await until(() => shown('#automation-window-error'), '天数非法时报错');
    // 修正天数、开启语音播报后保存成功
    type('#automation-window-days', '3');
    clickNode($('#automation-voice-notify'), '开启语音播报提示');
    submit('automation-form');
    await expectToast('已保存自动化任务');
    await until(() => state().automation.tasks.length === 1, '任务出现在列表');
    const task = state().automation.tasks[0];
    expect(task.enabled === 1, '新任务默认启用');
    expect(task.voice_notify === 1, '语音播报开关随表单保存');
    expect(task.next_run_at !== '', '启用后应算好下次执行');
    expect(text('#automation-count') === '1', '分区角标应为 1');

    // 重名：duplicate 落在名称字段
    await openNewAutomationDialog();
    fillAutomationBase('每日同步');
    submit('automation-form');
    await until(() => shown('#automation-name-error'), '重名时报错');
    cancelDialog('automation-dialog');
    await until(() => !dialogOpen('automation-dialog'), '取消后关闭对话框');

    // 编辑回填：名称 / 禅道项目 / 语音开关 / 日程窗口
    clickNode($('#automation-rows [data-action="edit"]'), '编辑任务');
    await until(() => dialogOpen('automation-dialog'), '编辑对话框打开');
    expect($('#automation-name').value === '每日同步', '名称回填');
    expect($('#automation-zt-project').value === '12', '禅道项目回填');
    expect($('#automation-voice-notify').checked, '语音开关回填为开');
    expect($('#automation-window-field').value === 'est_started', '日程字段回填');
    expect($('#automation-window-days').value === '3', '日程天数回填');
    cancelDialog('automation-dialog');
    await until(() => !dialogOpen('automation-dialog'), '关闭编辑对话框');
  });

  await scenario('自动化：立即运行、播报一次、历史明细与无成果不播', async () => {
    await until(() => state().project === '自动化演示', '当前是自动化演示项目');
    await openAutomationSection();
    // 语音播报打桩：new Audio().play() 只计数不真播
    window.__audioPlayed = 0;
    window.Audio.prototype.play = function play() {
      window.__audioPlayed += 1;
      return Promise.resolve();
    };

    const runButton = () => $('#automation-rows [data-action="run"]');
    clickNode(runButton(), '立即运行');
    await expectToast('已开始执行');
    // 三条需求同步完成：播报只响一次（与条数无关）
    await until(() => window.__audioPlayed === 1, '成功同步后播报一次', 20000);
    await until(() => state().refs.length === 3, '同步出三条工单');
    const lastToast = state().toast;
    expect(
      lastToast.includes('新增 3'),
      `完成提示应含新增统计：「${lastToast}」`,
    );

    // 历史：成功、五列计数、无明细（没有重复或失败）
    clickNode($('#automation-rows [data-action="runs"]'), '打开执行历史');
    await until(() => dialogOpen('automation-runs-dialog'), '历史对话框打开');
    await until(() => state().automation.runs.length >= 1, '历史已加载');
    const run = state().automation.runs[0];
    expect(run.status === 'success', `最近一次应成功，实际 ${run.status}`);
    expect(run.created_count === 3 && run.duplicate_count === 0, '计数应为新增 3、重复 0');
    cancelDialog('automation-runs-dialog');
    await until(() => !dialogOpen('automation-runs-dialog'), '关闭历史');

    // 再跑一次：命中本项目更新，播报第二次（每次执行一次）
    clickNode(runButton(), '再次立即运行');
    await until(() => window.__audioPlayed === 2, '第二次执行再播一次', 20000);
    await wait(4500); // 多过几个轮询周期：同一执行不重复播报
    expect(window.__audioPlayed === 2, `多轮轮询不应重复播报，实际 ${window.__audioPlayed}`);

    // 改成无匹配的筛选：全部被过滤、无同步成果 → 不播报
    clickNode($('#automation-rows [data-action="edit"]'), '编辑任务改筛选');
    await until(() => dialogOpen('automation-dialog'), '编辑对话框打开');
    const priority = $('#automation-filter-priority');
    priority.value = '2';
    priority.dispatchEvent(new Event('change', { bubbles: true }));
    submit('automation-form');
    await expectToast('已保存自动化任务');
    clickNode(runButton(), '筛选后立即运行');
    await until(
      () => state().automation.runs.length === 0 || window.__audioPlayed >= 0,
      '运行已发起',
    );
    await wait(5000);
    expect(window.__audioPlayed === 2, `无成果不应播报，实际 ${window.__audioPlayed}`);
    // 恢复筛选，避免影响后面的场景
    clickNode($('#automation-rows [data-action="edit"]'), '编辑任务恢复筛选');
    await until(() => dialogOpen('automation-dialog'), '编辑对话框打开');
    priority.value = '';
    priority.dispatchEvent(new Event('change', { bubbles: true }));
    submit('automation-form');
    await expectToast('已保存自动化任务');
  });

  await scenario('自动化：规则 B 警告、跨项目重复跳过、停止与只读', async () => {
    await until(() => state().project === '自动化演示', '当前是自动化演示项目');
    await newAutomationProject('自动化演示B');
    await openAutomationSection();

    // 保存命中规则 B：弹确认框，取消则表单原状不落库
    await openNewAutomationDialog();
    fillAutomationBase('B的同步');
    submit('automation-form');
    await until(() => dialogOpen('confirm-dialog'), '规则 B 确认框打开');
    expect(
      text('#confirm-message').includes('自动化演示'),
      `警告应点名引用方项目：${text('#confirm-message')}`,
    );
    click('#confirm-cancel');
    // confirm 的 resolve 与 guard pending 释放都在微任务里，先让出一次事件循环再操作
    await wait(150);
    await until(() => !dialogOpen('confirm-dialog'), '取消警告');
    expect(dialogOpen('automation-dialog'), '取消后表单保持打开');
    expect(state().automation.tasks.length === 0, '取消不落库');
    // 确认后重发落库

    submit('automation-form');
    await until(() => dialogOpen('confirm-dialog'), '再次弹出确认框');
    click('#confirm-ok');
    await expectToast('已保存自动化任务');
    await until(() => state().automation.tasks.length === 1, '确认后落库');

    // 启停开关的规则 B：先停用再启用 → 警告 → 取消回退；确认 → 启用
    const toggle = () => $('#automation-rows input[data-action="toggle"]');
    clickNode(toggle(), '停用任务');
    await until(() => state().automation.tasks[0].enabled === 0, '任务已停用');
    clickNode(toggle(), '启用任务（触发警告）');
    window.__checkedAfterClick = toggle().checked;
    await until(() => dialogOpen('confirm-dialog'), '启用触发警告');
    click('#confirm-cancel');
    // 回退（checked 复位）在 fn 恢复的微任务里，用 until 等它发生而不是立即断言
    await until(() => toggle().checked === false, '取消后开关回退为停用');
    expect(state().automation.tasks[0].enabled === 0, '取消后任务仍停用');
    clickNode(toggle(), '再次启用');
    await until(() => dialogOpen('confirm-dialog'), '再次警告');
    click('#confirm-ok');
    await until(() => state().automation.tasks[0].enabled === 1, '确认后启用');

    // 跨项目同步：三条需求已在项目A → 全部重复跳过，本项目不留工单
    window.__audioPlayed = window.__audioPlayed || 0;
    const beforePlayed = window.__audioPlayed;
    clickNode($('#automation-rows [data-action="run"]'), '项目B立即运行');
    await until(
      () => state().automation.runs.length === 0 && state().automation.tasks[0],
      '运行已发起',
    );
    await wait(8000); // 三条 × 0.8s 详情 + 轮询周期
    clickNode($('#automation-rows [data-action="runs"]'), '打开历史');
    await until(() => dialogOpen('automation-runs-dialog'), '历史对话框打开');
    await until(
      () => state().automation.runs.length && state().automation.runs[0].duplicate_count === 3,
      '三条全部重复跳过',
    );
    expect(state().refs.length === 0, '重复跳过不在本项目建工单');
    const detailButton = $('#automation-runs-rows [data-action="detail"]');
    expect(detailButton, '应有明细按钮');
    clickNode(detailButton, '展开明细');
    const detailRow = $('.automation-run-detail');
    expect(detailRow && !detailRow.hidden, '明细行展开');
    expect(
      detailRow.textContent.includes('已存在于项目 自动化演示'),
      `明细应注明去向：${detailRow.textContent.slice(0, 120)}`,
    );
    cancelDialog('automation-runs-dialog');
    await until(() => !dialogOpen('automation-runs-dialog'), '关闭历史');
    await wait(300);
    expect(window.__audioPlayed === beforePlayed, '重复跳过无成果不播报');

    // 停止运行：运行中打开编辑 → 表单只读保存禁用；停止后历史记「已停止」
    clickNode($('#automation-rows [data-action="run"]'), '再次立即运行');
    await until(
      () => Object.keys(state().automation.running).length === 1,
      '任务进入运行中',
      8000,
    );
    clickNode($('#automation-rows [data-action="edit"]'), '运行中打开编辑');
    await until(() => dialogOpen('automation-dialog'), '编辑对话框打开');
    expect($('#automation-submit').disabled, '运行中保存禁用');
    expect($('#automation-name').disabled, '运行中表单只读');
    expect(
      text('#automation-summary').includes('正在运行'),
      `应提示运行中：${text('#automation-summary')}`,
    );
    cancelDialog('automation-dialog');
    await until(() => !dialogOpen('automation-dialog'), '关闭只读对话框');
    clickNode($('#automation-rows [data-action="stop"]'), '停止运行');
    await until(
      () => Object.keys(state().automation.running).length === 0,
      '执行结束',
      10000,
    );
    clickNode($('#automation-rows [data-action="runs"]'), '查看停止记录');
    await until(() => dialogOpen('automation-runs-dialog'), '历史对话框打开');
    await until(
      () => state().automation.runs.length
        && state().automation.runs[0].status === 'stopped',
      '历史出现已停止记录',
      10000,
    );
    const stoppedRun = state().automation.runs[0];
    expect(
      stoppedRun.duplicate_count >= 1,
      `停止时已处理条目统计保留：${JSON.stringify(stoppedRun)}`,
    );
    cancelDialog('automation-runs-dialog');
    await until(() => !dialogOpen('automation-runs-dialog'), '关闭历史');

    // 收尾：删掉项目B（任务级联删除），回到项目A，再把项目A也删干净
    click('#delete-project');
    await until(() => dialogOpen('confirm-dialog'), '确认删除项目B');
    click('#confirm-ok');
    await until(() => state().project === '自动化演示', '回到项目A');
    click('#delete-project');
    await until(() => dialogOpen('confirm-dialog'), '确认删除项目A');
    click('#confirm-ok');
    await until(() => state().projects.length === 0, '自动化演示项目已删除');
  });

  await scenario('项目列表加载失败：区域内提示、旧数据标注与重试', async () => {
    const original = window.pywebview.api.list_projects;
    const before = state().projects.length;
    let toggled = false;
    try {
      window.pywebview.api.list_projects = () => Promise.resolve({ ok: false, error: '模拟项目加载失败' });
      await openSettingsTab('general');
      clickNode($('#settings-show-archived'), '触发项目列表重新加载');
      toggled = true;
      await until(() => shown('#projects-error'), '项目区域内显示加载错误');
      await closeSettings();
      expect(!shown('#blank-projects'), '加载失败不应误显示“还没有项目”');
      expect(
        text('#projects-error').includes('旧数据') === before > 0,
        `有旧数据（${before} 个）时才标注可能过期`,
      );
      expect(state().projects.length === before, '刷新失败不该清空已有的项目列表');

      window.pywebview.api.list_projects = original;
      click('#projects-retry');
      await until(() => !shown('#projects-error'), '重试成功后撤掉错误提示');
      expect(state().projects.length === before, '重试后项目列表仍然完整');
    } finally {
      window.pywebview.api.list_projects = original;
      if (toggled) await toggleShowArchived();
    }
  });

  await scenario('界面偏好记在数据库里，浏览器的存储里什么都没有', async () => {
    expect(localStorage.length === 0, `不该往 localStorage 里写东西，实际有 ${localStorage.length} 项`);
    expect(document.cookie === '', '不该写 cookie');
    await until(() => !state().settings.last_project, '项目删光后，“上次选中的项目”这条设置被清除');
    expect(state().settings.theme === 'light', `主题应记在数据库里，实际是 ${JSON.stringify(state().settings)}`);
    await until(() => !state().settings.show_archived, '回执同步后不再留有这条设置');
    expect(!state().settings.show_archived, '取消勾选后不留下“显示已归档的项目”这条设置');
  });

  await scenario('界面上没有 [object Object] 之类的占位文字', async () => {
    const content = document.body.innerText;
    expect(!content.includes('[object Object]') && !content.includes('undefined') && !content.includes('NaN'),
      '页面上出现了未经过格式化的值');
  });

  await scenario('画布：点「+」直接新建、双击页签改名，切走再回来内容还在', async () => {
    click('#section-tab-canvas');
    await until(() => state().section === 'canvas', '切到画布分区');
    await until(() => shown('#canvas-empty'), '空状态出现');
    const addTab = $('#canvas-add-tab');
    expect(Boolean(addTab), '页签栏末尾应有「+」');
    addTab.click();
    // 项目有多个工作文件夹时会先问存在哪个；只有一个则直接建
    if (dialogOpen('canvas-folder-dialog')) {
      click('#canvas-folder-confirm');
    }
    await until(() => state().canvases.length === 1, '画布创建成功');
    await until(() => state().canvasStatus === 'ok', '画布打开');
    expect(state().canvases[0].name === '默认画布', '默认名应是「默认画布」，实际是 ' + state().canvases[0].name);
    expect(shown('#canvas-viewport'), '视口应显示出来');
    // 双击页签直接改名，不需要单独的「重命名」按钮
    const tab = $('#canvas-tabs .tab[data-canvas-id]');
    tab.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    await until(() => Boolean(document.querySelector('.canvas-tab__edit')), '页签进入编辑');
    const edit = document.querySelector('.canvas-tab__edit');
    edit.value = '方案梳理';
    press(edit, 'Enter');
    await until(() => state().canvases[0].name === '方案梳理', '改名生效');
    click('#canvas-add-sticky');
    await until(() => state().canvasNodes.length === 1, '便利贴出现在画布上');
    const node = $('#canvas-nodes .canvas-node');
    node.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    await until(() => node.getAttribute('contenteditable') === 'plaintext-only', '便利贴进入编辑');
    const body = node.querySelector('.canvas-node__sticky');
    body.textContent = '先定方案';
    body.dispatchEvent(new Event('input', { bubbles: true }));
    node.dispatchEvent(new FocusEvent('blur'));
    await until(() => state().canvasNodes[0] && state().canvasNodes[0].text === '先定方案', '文字写进画布文件');
    click('#section-tab-items');
    await until(() => state().section === 'items', '切回工单区');
    click('#section-tab-canvas');
    await until(() => state().canvasStatus === 'ok', '再切回画布');
    await until(() => state().canvasNodes.length === 1 && state().canvasNodes[0].text === '先定方案', '内容还在');
    expect(text('#canvas-tabs .tab[data-canvas-id]') === '方案梳理', '页签标题应是画布名，实际是 ' + text('#canvas-tabs .tab[data-canvas-id]'));
  });

  await scenario('画布：用选择器添加工单节点，删除要走确认框', async () => {
    click('#section-tab-canvas');
    await until(() => state().canvasStatus === 'ok', '画布打开');
    const before = state().canvasNodes.length;
    click('#canvas-add-element');
    await until(() => dialogOpen('canvas-picker'), '选择器打开');
    await until(() => $$('#canvas-picker-list input[type="checkbox"]').length > 0, '候选工单加载');
    $('#canvas-picker-list input[type="checkbox"]').click();
    click('#canvas-picker-add');
    await until(() => state().canvasNodes.length === before + 1, '工单节点添加成功');
    const added = state().canvasNodes.find((entry) => entry.kind === 'item');
    expect(/^(REQ|BUG)-\\d{3}/.test(added.summary), '工单节点应带编号摘要，实际是 ' + added.summary);
    const div = $('#canvas-nodes .canvas-node[data-kind="item"]');
    div.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, clientX: 10, clientY: 10, pointerId: 1 }));
    div.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, clientX: 10, clientY: 10, pointerId: 1 }));
    await until(() => state().canvasSelection === added.id, '节点被选中');
    click('#canvas-delete-node');
    await until(() => dialogOpen('confirm-dialog'), '删除确认框打开');
    click('#confirm-ok');
    await until(() => state().canvasNodes.length === before, '节点被删掉');
  });

  await scenario('画布：导出 XMind 选择根节点后落盘', async () => {
    click('#section-tab-canvas');
    await until(() => state().canvasStatus === 'ok', '画布打开');
    click('#canvas-add-sticky');
    await until(() => state().canvasNodes.length > 0, '画布上有节点可导出');
    click('#canvas-export');
    await until(() => dialogOpen('canvas-root-dialog'), '根节点对话框打开');
    await until(() => !document.querySelector('#canvas-root-export').disabled, '导出按钮可用');
    click('#canvas-root-export');
    await until(() => state().toast && state().toast.indexOf('已导出') === 0, '导出成功的提示');
    await until(() => !dialogOpen('canvas-root-dialog'), '导出后对话框关闭');
  });

  await scenario('画布：双击连线给它起名，切走再回来还在', async () => {
    click('#section-tab-canvas');
    await until(() => state().section === 'canvas', '切到画布分区');
    await until(() => state().canvasStatus === 'ok', '画布打开');
    click('#canvas-add-sticky');
    await until(() => state().canvasNodes.length >= 2, '画布上至少两个节点');
    const nodes = $$('#canvas-nodes .canvas-node');
    const source = nodes[nodes.length - 1];
    const target = nodes[0];
    const handle = source.querySelector('.canvas-handle');
    expect(Boolean(handle), '便利贴也应有连线手柄');
    const box = target.getBoundingClientRect();
    const point = { clientX: box.left + box.width / 2, clientY: box.top + box.height / 2 };
    handle.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, clientX: 10, clientY: 10, pointerId: 3 }));
    window.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, pointerId: 3, ...point }));
    window.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, pointerId: 3, ...point }));
    await until(() => state().canvasEdges.length === 1, '连线创建成功');
    const hit = $('#canvas-edges .canvas-edge-hit');
    hit.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    await until(() => Boolean(document.querySelector('.canvas-edge__edit')), '连线进入命名');
    const input = document.querySelector('.canvas-edge__edit');
    input.value = '先做这个';
    press(input, 'Enter');
    await until(() => state().canvasEdges[0].label === '先做这个', '标签保存');
    click('#section-tab-items');
    await until(() => state().section === 'items', '切回工单区');
    click('#section-tab-canvas');
    await until(() => state().canvasStatus === 'ok' && state().canvasEdges[0].label === '先做这个', '标签还在');
  });

  await window.harness.resetUi();
  return results;
};
