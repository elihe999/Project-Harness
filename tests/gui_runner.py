#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""在真实的 pywebview 窗口里做端到端验证，把结果打印成一行 JSON。

pywebview 要求在主线程里启动事件循环，所以由 tests/test_gui.py 用子进程启动本文件：
    python tests/gui_runner.py                 走完 tests/gui_scenarios.js 里的全部场景
                                              （原生的文件对话框换成会记录调用的假对话框）
    python tests/gui_runner.py native          只验证真实的原生对话框：选目录、多选文件、添加资料文件夹、
                                              重新定位、取消、另存为
                                              （用 Win32 消息驱动弹出的系统对话框）
    python tests/gui_runner.py persist-write <目录>
    python tests/gui_runner.py persist-read <目录>
                                              “关掉再打开，数据还在”：write 用 <目录> 里的数据库新建项目、工单、
                                              改界面偏好；read 用另一个进程、另一个 WebView2 配置目录打开同一个库读回来
每种模式各打开一个窗口，十几秒后自行关闭。
"""
import json
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import webview  # noqa: E402

from project_harness import zentao  # noqa: E402
from project_harness.app import (  # noqa: E402
    BACKGROUND_COLOR,
    MIN_SIZE,
    WINDOW_SIZE,
    WINDOW_TITLE,
    WindowDialogs,
    window_handle,
)
from project_harness.bridge import Api  # noqa: E402
from project_harness.storage import Store  # noqa: E402
from project_harness.webapp import WebApp  # noqa: E402


def _install_fake_zentao(store: Store) -> None:
    """给端到端场景装一个假的禅道后端（本子进程内生效）。

    连接配置直接写成「已验证」，zentao 模块的五个函数换成内存实现：
    列表返回三条规范化需求，详情每条睡 0.4 秒（给「停止运行」留出点击窗口期）。
    """
    store.set_setting("zentao_url", "http://e2e-zentao.local")
    store.set_setting("zentao_account", "e2e")
    store.set_setting("zentao_password", "e2e")
    store.set_setting("zentao_connected", "1")
    zentao.login = lambda *args, **kwargs: "e2e-token"
    zentao.projects = lambda *args, **kwargs: [
        {"id": "12", "name": "禅道演示项目"}, {"id": "13", "name": "另一个禅道项目"}]

    def fake_stories(base, token, project_id, timeout=20):
        return [
            {"id": object_id, "title": f"禅道需求{object_id}", "description": "",
             "outcome": "", "priority": "1", "assigned_to": "", "status": "active",
             "module": "", "est_started": "2026-12-26", "deadline": ""}
            for object_id in ("100", "101", "102")
        ]

    zentao.stories = fake_stories
    zentao.tests = lambda *args, **kwargs: []

    def fake_detail(base, token, project_id, object_type, object_id, timeout=20):
        time.sleep(0.8)  # 执行期间留出「停止运行 / 运行中编辑只读」的操作窗口
        return {"id": object_id, "title": f"禅道需求{object_id}",
                "description": f"需求{object_id}的描述", "outcome": "验收标准",
                "priority": "1", "assigned_to": "", "status": "active",
                "module": "", "est_started": "2026-12-26", "deadline": ""}

    zentao.object_detail = fake_detail


SCENARIOS = Path(__file__).with_name("gui_scenarios.js").read_text(encoding="utf-8")
PICKED_FOLDER = r"D:\code\blog"
# 整套端到端场景串行执行；无障碍与错误重试场景加入后，给慢速环境留足余量。
TIMEOUT = 360

# “关掉再打开”的两步。和端到端场景一样，动作一律走真实的界面，只用 window.harness.state() 观察结果。
_PERSIST_HELPERS = """
  const $ = (selector) => document.querySelector(selector);
  const state = () => window.harness.state();
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  async function until(predicate, what) {
    const deadline = Date.now() + 8000;
    while (Date.now() < deadline) {
      if (predicate()) return;
      await wait(20);
    }
    throw new Error('等待超时：' + what);
  }
  function type(selector, value) {
    $(selector).value = value;
    $(selector).dispatchEvent(new Event('input', { bubbles: true }));
  }
  await window.harness.ready;
"""
PERSIST_WRITE = (
    "(async () => {\n" + _PERSIST_HELPERS + """
  await until(() => !state().loading, '界面加载完成');

  $('#new-project').click();
  await until(() => state().dialogs.includes('project-dialog'), '新建项目对话框打开');
  type('#project-name', '关掉再打开');
  $('#project-form').requestSubmit();
  await until(() => state().projects.length === 1, '项目出现在侧栏');

  $('#new-item').click();
  await until(() => state().dialogs.includes('item-dialog'), '新增工单对话框打开');
  type('#item-title', '这条工单要一直在');
  $('#item-form').requestSubmit();
  await until(() => state().refs.includes('REQ-001'), '工单出现在列表里');

  // 主题切到另一个：重开之后如果页面没有按数据库里的设置上色，一眼就能看出来
  const initial = state().theme;
  $('#theme-toggle').click();
  await until(() => Boolean(state().settings.theme), '主题写进数据库');
  // 三态循环（跟随系统 → 浅 → 深）下第一下可能只是从跟随系统切到同色系显式，
  // 再点一下直到与系统相反——重开窗口后才能一眼看出页面是按数据库里的设置上色的
  if (state().theme === initial) {
    $('#theme-toggle').click();
    await until(() => state().theme !== initial && state().settings.theme === state().theme, '主题切到与系统相反');
  }

  // 侧栏的勾选框已经收进设置页的「常规」分类，从这里点
  $('#open-settings').click();
  await until(() => state().page === 'settings', '进入设置页');
  $('#settings-show-archived').click();
  await until(() => state().showArchived === true && state().settings.show_archived === '1', '“显示已归档”写进数据库');

  // 列表密度也在设置页里改：重开之后行高应该还是紧凑的
  $('#density-choice [data-value="compact"]').click();
  await until(() => state().density === 'compact' && state().settings.density === 'compact', '“紧凑”写进数据库');
  $('#settings-back').click();
  await until(() => state().page === 'items', '回到工单页');

  await until(() => state().settings.last_project === state().projectId, '选中的项目写进数据库');
  // 这里的 settings 都是从后端那份设置回来的，等到这一步就说明库里已经有了；
  // 再给渲染收个尾，别在请求还没回来时就把窗口关掉
  await wait(300);

  return {
    initialTheme: initial,
    theme: state().theme,
    density: state().density,
    projectId: state().projectId,
    projects: state().projects.map((entry) => entry[1]),
    refs: state().refs,
    settings: state().settings,
    browserStorage: localStorage.length,
  };
})()
"""
)
PERSIST_READ = (
    "(async () => {\n" + _PERSIST_HELPERS + """
  await until(() => !state().loading, '界面加载完成');
  // 页面本身由本地服务按数据库里的设置生成：拿到手时主题就已经填在根元素上了
  const html = await (await fetch(location.href)).text();
  const served = /<html[^>]*data-theme="([^"]*)"/.exec(html);
  const servedDensity = /<html[^>]*data-density="([^"]*)"/.exec(html);
  const snapshot = state();
  return {
    servedTheme: served ? served[1] : null,
    servedDensity: servedDensity ? servedDensity[1] : null,
    theme: snapshot.theme,
    density: snapshot.density,
    showArchived: snapshot.showArchived,
    selectedRef: snapshot.selectedRef,
    projects: snapshot.projects.map((entry) => entry[1]),
    refs: snapshot.refs,
    settings: snapshot.settings,
    browserStorage: localStorage.length,
  };
})()
"""
)


class FakeDialogs:
    """替代原生文件对话框：记下调用并返回固定的目录；“另存为”直接写进临时目录。"""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.saved = {}
        self.picked_with = None

    def pick_folder(self, initial: str = "") -> str:
        self.picked_with = initial
        return PICKED_FOLDER

    def save_text(self, filename: str, content: str) -> str:
        path = self.folder / filename
        path.write_text(content, encoding="utf-8")
        self.saved[filename] = content
        return str(path)

    def save_bytes(self, filename: str, data: bytes, file_types=()) -> str:
        path = self.folder / filename
        path.write_bytes(data)
        self.saved[filename] = data
        return str(path)


def evaluate(window, code: str):
    """执行一段返回 Promise 的脚本并等它的结果（不带回调时 pywebview 不会等 Promise）。"""
    done = threading.Event()
    box = {}

    def callback(value):
        box["value"] = value
        done.set()

    window.evaluate_js(code, callback)
    if not done.wait(TIMEOUT):
        raise TimeoutError("场景脚本没有在限定时间内结束")
    return box.get("value")


def open_window(store: Store):
    """按 app.run_window 的方式开一个窗口；原生对话框由调用方随后挂上。"""
    api = Api(store, mode="window")
    window = webview.create_window(
        WINDOW_TITLE,
        url=WebApp(api),
        js_api=api,
        width=WINDOW_SIZE[0],
        height=WINDOW_SIZE[1],
        min_size=MIN_SIZE,
        background_color=BACKGROUND_COLOR,
        text_select=True,
    )
    return window, api


def run_scenarios(window, report, dialogs):
    def worker():
        try:
            window.events.loaded.wait(30)
            report["scenarios"] = evaluate(
                window, f"(async () => {{\n{SCENARIOS}\nreturn await window.runScenarios(); }})()"
            )
        except Exception as exc:  # noqa: BLE001 - 任何失败都交回给测试去报告
            report["error"] = repr(exc)
        finally:
            report["saved"] = dialogs.saved
            report["picked_with"] = dialogs.picked_with
            window.destroy()

    return worker


def run_native(window, report, work: Path):
    """真实的原生对话框：从页面点“浏览…”/添加资料/导出，再用系统消息驱动弹出的对话框。"""
    import dialog_driver as driver

    target = work / "项目目录"
    target.mkdir()
    # 资料管理的测试素材：两个同目录文件用于多选，一个目录用于一次性快照，一个文件用于重新定位
    source = work / "资料源"
    (source / "设计稿" / "v1").mkdir(parents=True)
    doc_a = source / "需求说明.md"
    doc_b = source / "接口说明.md"
    doc_c = source / "设计稿" / "readme.md"
    doc_d = source / "设计稿" / "v1" / "logo.png"
    doc_a.write_text("需求", encoding="utf-8")
    doc_b.write_text("接口", encoding="utf-8")
    doc_c.write_text("说明", encoding="utf-8")
    doc_d.write_bytes(b"png")
    relocated = work / "归档" / "需求说明.md"
    relocated.parent.mkdir()

    def wait_value(expected, what, selector="project-path"):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if window.evaluate_js(f"document.getElementById('{selector}').value") == expected:
                return True
            time.sleep(0.1)
        report.setdefault("problems", []).append(f"{what}：输入框里的值不对")
        return False

    def wait_files(predicate, what):
        """等资料列表满足断言，返回列表；超时记进 problems 并返回空列表。"""
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            files = window.evaluate_js("window.harness.state().files")
            if predicate(files):
                return files
            time.sleep(0.1)
        report.setdefault("problems", []).append(f"{what}：资料列表不符合预期")
        return window.evaluate_js("window.harness.state().files")

    def pick_dialog(what):
        dialog = driver.system_dialog()
        if dialog is None:
            raise RuntimeError(f"{what}没有出现")
        return dialog

    def worker():
        try:
            window.events.loaded.wait(30)
            evaluate(window, "(window.harness.ready.then(() => 1))")
            main_handle = window_handle(window)

            # 1) 选目录：对话框应是主窗口的模态对话框，选中的目录填进“项目路径”
            window.evaluate_js(
                "(window.harness.openProjectDialog(),"
                " document.getElementById('project-browse').click(), 1)"
            )
            dialog = pick_dialog("“选择文件夹”对话框")
            report["folder_title"] = driver.text_of(dialog)
            report["folder_owner_is_main_window"] = driver.owner_of(dialog) == main_handle
            report["folder_closed"] = driver.confirm(dialog, target)
            wait_value(str(target), "选目录")

            # 2) 取消：输入框保持原值
            window.evaluate_js("document.getElementById('project-browse').click(), 1")
            dialog = pick_dialog("再次点击“浏览…”后的对话框")
            report["cancel_closed"] = driver.cancel(dialog)
            time.sleep(1.0)
            report["cancel_keeps_value"] = wait_value(str(target), "取消选目录")

            # 3) 另存为：默认文件名已填好；填入完整路径并保存
            window.evaluate_js("document.querySelector('#project-dialog [data-close]').click(), 1")
            window.evaluate_js(
                "(setTimeout(() => { window.harness.selectItemByRef('REQ-001');"
                " document.getElementById('export-button').click();"
                " setTimeout(() => document.querySelector('#menu [role=\"menuitem\"]').click(), 200);"
                " }, 0), 1)"
            )
            dialog = pick_dialog("“另存为”对话框")
            default_name = "REQ-001-用户登录.md"
            name_box = [handle for handle in driver.edit_boxes(dialog) if driver.text_of(handle) == default_name]
            report["save_dialog_has_default_name"] = bool(name_box)
            saved_to = work / "导出" / default_name
            saved_to.parent.mkdir()
            report["save_closed"] = driver.confirm(dialog, saved_to, name_box[0] if name_box else None)
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and not saved_to.exists():
                time.sleep(0.1)
            report["saved"] = saved_to.read_text(encoding="utf-8") if saved_to.exists() else None
            report["toast"] = window.evaluate_js("window.harness.state().toast")

            # 4) 资料：切到「资料」分区，点“添加文件”打开标准多选文件对话框
            window.evaluate_js("document.getElementById('section-tab-files').click(), 1")
            report["files_section_ready"] = driver.wait_until(
                lambda: window.evaluate_js("window.harness.state().section === 'files'"),
                8, "资料分区",
            )
            window.evaluate_js("document.getElementById('files-add').click(), 1")
            dialog = pick_dialog("“添加文件”对话框")
            report["file_picker_title"] = driver.text_of(dialog)
            report["file_picker_owner_is_main_window"] = driver.owner_of(dialog) == main_handle
            report["file_picker_closed"] = driver.confirm_files(dialog, [str(doc_b), str(doc_a)])
            report["file_add_dialog_open"] = driver.wait_until(
                lambda: window.evaluate_js("window.harness.state().fileAddDialog"),
                8, "登记资料对话框",
            )
            window.evaluate_js(
                "(document.getElementById('file-add-prefix').value = '产品资料',"
                " document.getElementById('file-add-form').requestSubmit(), 1)"
            )
            files = wait_files(lambda rows: len(rows) == 2, "多选文件登记")
            report["file_add_vpaths"] = sorted(row["vpath"] for row in files)

            # 5) 取消多选文件对话框：不该弹出登记对话框，也不该新增记录
            window.evaluate_js("document.getElementById('files-add').click(), 1")
            dialog = pick_dialog("再次点击“添加文件”后的对话框")
            report["file_picker_cancel_closed"] = driver.cancel(dialog)
            time.sleep(1.0)
            report["file_picker_cancel_no_add_dialog"] = not window.evaluate_js(
                "window.harness.state().fileAddDialog"
            )
            report["file_picker_cancel_keeps_count"] = len(
                window.evaluate_js("window.harness.state().files")
            ) == 2

            # 6) 添加文件夹：走自研的“选择资料文件夹”对话框，一次性快照递归展开
            window.evaluate_js("document.getElementById('files-add-folder').click(), 1")
            dialog = pick_dialog("“添加资料文件夹”对话框")
            report["material_folder_title"] = driver.text_of(dialog)
            report["material_folder_owner_is_main_window"] = driver.owner_of(dialog) == main_handle
            report["material_folder_closed"] = driver.confirm(dialog, source / "设计稿")
            report["folder_add_dialog_open"] = driver.wait_until(
                lambda: window.evaluate_js("window.harness.state().fileAddDialog"),
                8, "登记资料对话框",
            )
            window.evaluate_js(
                "(document.getElementById('file-add-prefix').value = '资料库',"
                " document.getElementById('file-add-form').requestSubmit(), 1)"
            )
            files = wait_files(lambda rows: len(rows) == 4, "文件夹快照登记")
            report["folder_add_vpaths"] = sorted(row["vpath"] for row in files)

            # 7) 重新定位：把原文件挪走 → 刷新列表 → 编辑资料 → 浏览… 用多选文件对话框选新路径
            doc_a.rename(relocated)
            evaluate(window, "(window.harness.refreshFiles().then(() => 1))")
            report["missing_detected"] = driver.wait_until(
                lambda: any(
                    row["vpath"] == "产品资料/需求说明.md" and row["missing"]
                    for row in window.evaluate_js("window.harness.state().files")
                ),
                8, "文件缺失检测",
            )
            window.evaluate_js(
                "(() => { const row = [...document.querySelectorAll('#files-rows tr')]"
                ".find((r) => r.textContent.includes('需求说明.md'));"
                " row.querySelector('[data-file-action=\"edit\"]').click(); return 1; })()"
            )
            report["relocate_dialog_open"] = driver.wait_until(
                lambda: window.evaluate_js("window.harness.state().fileDialog"),
                8, "编辑资料对话框",
            )
            report["relocate_browse_visible"] = not window.evaluate_js(
                "document.getElementById('file-browse').hidden"
            )
            window.evaluate_js("document.getElementById('file-browse').click(), 1")
            dialog = pick_dialog("“重新定位”对话框")
            report["relocate_picker_closed"] = driver.confirm_files(dialog, [str(relocated)])
            report["relocate_path_filled"] = wait_value(
                str(relocated), "重新定位的路径", "file-path"
            )
            window.evaluate_js("document.getElementById('file-form').requestSubmit(), 1")
            report["relocate_saved"] = driver.wait_until(
                lambda: any(
                    row["vpath"] == "产品资料/需求说明.md"
                    and row["path"] == str(relocated)
                    and not row["missing"]
                    for row in window.evaluate_js("window.harness.state().files")
                ),
                8, "重新定位后保存",
            )
        except Exception as exc:  # noqa: BLE001 - 任何失败都交回给测试去报告
            report["error"] = repr(exc)
        finally:
            window.destroy()

    return worker


def run_persist(window, report, step: str):
    """“关掉再打开”的一步：write 用界面建数据、改偏好；read 把同一个库里的内容读回来。"""

    def worker():
        try:
            window.events.loaded.wait(30)
            script = PERSIST_WRITE if step == "write" else PERSIST_READ
            report.update(evaluate(window, script) or {})
        except Exception as exc:  # noqa: BLE001 - 任何失败都交回给测试去报告
            report["error"] = repr(exc)
        finally:
            # 结果已经拿到；给 pywebview 一拍收尾注入/回调，免得 destroy 撞上残留的 evaluate_js
            time.sleep(0.4)
            try:
                window.destroy()
            except Exception:  # noqa: BLE001 - 关闭竞态不影响结果
                pass

    return worker


def main(mode: str, shared: Path = None) -> int:
    step = mode[len("persist-"):] if mode.startswith("persist-") else ""
    # “关掉再打开”的两种模式共用调用方给的目录（同一个数据库）；其余模式各用一个临时目录
    work = Path(shared) if step else Path(tempfile.mkdtemp(prefix=f"project-harness-{mode}-"))
    report = {"mode": mode, "scenarios": [], "saved": {}}
    store = Store(work / "e2e.db")
    if mode == "native":
        project = store.create_project("导出测试", description="用于验证真实的系统对话框")
        store.create_work_item(project.id, "用户登录", outcome="输入正确的邮箱和密码能进入首页")
    elif not step:
        _install_fake_zentao(store)  # 场景模式：禅道连接预置为已验证，后端换内存实现
    window, api = open_window(store)

    if step:
        worker = run_persist(window, report, step)
    elif mode == "native":
        api._attach_dialogs(WindowDialogs(window))
        worker = run_native(window, report, work)
    else:
        dialogs = FakeDialogs(work)
        api._attach_dialogs(dialogs)
        worker = run_scenarios(window, report, dialogs)

    try:
        # 和 app.run_window 一样用隐私模式：每步各有一个只在运行期间存在的 WebView2 数据目录，
        # read 那一步不可能从浏览器存储里“顺便”拿到数据
        webview.start(worker, storage_path=str(work / f"webview-{mode}"))
    finally:
        store.close()
    print(json.dumps(report, ensure_ascii=False), flush=True)
    if not step:
        remove_tree(work)
    return 0 if "error" not in report else 1


def remove_tree(folder: Path) -> None:
    """删除运行时目录。WebView2 的进程要在窗口关闭后一会儿才放开用户数据文件，所以重试几次。"""
    for _ in range(20):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        time.sleep(0.25)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "scenarios",
                         sys.argv[2] if len(sys.argv) > 2 else None))
