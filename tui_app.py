from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from dataclasses import replace
from typing import Dict, List, Optional, Set

from loguru import logger
from textual import events, on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, VerticalScroll
from textual.widgets import (
    Button,
    Checkbox,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    ProgressBar,
    RichLog,
    Select,
    SelectionList,
    Static,
    TabbedContent,
    TabPane,
    TextArea,
)

from chaoxing_client import ChaoxingClient, ExportCancelledError, SessionExpiredError
from config import (
    __version__,
    AppConfig,
    load_config,
    parse_and_validate_yaml,
    render_commented_yaml,
    save_config,
)
from exporter import (
    clear_history,
    convert_json_file,
    delete_history_entry,
    export_questions,
    load_history,
)
from tui_modals import (
    FORMAT_LABELS,
    BatchExportModal,
    ExportScopeModal,
    JsonConvertModal,
    LoginModal,
)

__all__ = [
    "FORMAT_LABELS",
    "LoginModal",
    "ExportScopeModal",
    "BatchExportModal",
    "JsonConvertModal",
    "QuizKitApp",
    "run_tui",
    "setup_file_logging",
    "_sanitize_log_message",
]

_PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
_KV_SECRET_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|openc|enc)\s*=\s*([^\s&;,\"']+)"
)
_COOKIE_HEADER_RE = re.compile(r"(?i)\b(cookie)\s*:\s*([^\r\n]+)")


def _sanitize_log_message(message: str) -> str:
    """对日志文本中的手机号、密码、Cookie 和鉴权令牌做防御性脱敏。"""
    text = str(message or "")
    text = _COOKIE_HEADER_RE.sub(r"\1: ***", text)
    text = _KV_SECRET_RE.sub(r"\1=***", text)
    text = _PHONE_RE.sub(r"\1****\2", text)
    return text


def setup_file_logging(log_dir: str = "logs") -> None:
    """配置脱敏滚动日志文件；若目录只读则静默降级为无日志落盘。"""
    logger.remove()
    try:
        os.makedirs(log_dir, exist_ok=True)
        log_file = os.path.join(log_dir, "quizkit.log")

        def _fmt(record: dict) -> str:
            safe_msg = (
                _sanitize_log_message(record.get("message", ""))
                .replace("{", "{{")
                .replace("}", "}}")
            )
            return (
                "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <7} | "
                "{name}:{function}:{line} - "
                + safe_msg
                + "\n{exception}"
            )

        logger.add(
            log_file,
            level="INFO",
            rotation="2 MB",
            retention=3,
            encoding="utf-8",
            enqueue=True,
            format=_fmt,
        )
    except OSError:
        pass


def _open_local_path(path: str) -> None:
    if not path or not os.path.exists(path):
        raise FileNotFoundError(f"路径不存在: {path}")
    abs_path = os.path.abspath(path)
    if hasattr(os, "startfile"):
        os.startfile(abs_path)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", abs_path])
    else:
        subprocess.Popen(["xdg-open", abs_path])


class QuizKitApp(App):
    """学习通自测题库导出助手 TUI 主应用。"""

    TITLE = "Chaoxing-QuizKit"
    SUB_TITLE = f"学习通题库导出工具箱 v{__version__} · TUI 配置版"

    BINDINGS = [
        Binding("ctrl+t", "toggle_theme", "切换主题"),
        Binding("ctrl+r", "refresh_all", "刷新数据"),
        Binding("ctrl+q", "quit", "退出"),
    ]

    CSS = """
    Screen {
        background: $background;
    }
    .toolbar {
        height: auto;
        margin: 0 0 1 0;
        align-vertical: middle;
    }
    .toolbar Input {
        width: 32;
        margin-right: 1;
    }
    .toolbar Select {
        width: 20;
        margin-right: 1;
    }
    .toolbar Checkbox {
        margin-right: 1;
    }
    .toolbar Button {
        margin-right: 1;
    }
    #courses-status {
        color: $text-muted;
        height: auto;
        margin-bottom: 1;
    }
    #courses-table, #history-table {
        height: 1fr;
        border: round $panel;
    }
    #task-summary-box {
        border: round $panel;
        padding: 1;
        margin-bottom: 1;
        height: auto;
    }
    #task-progress {
        margin: 1 0;
    }
    #task-log {
        height: 1fr;
        border: round $panel;
    }
    .cfg-section-title {
        text-style: bold;
        color: $accent;
        margin-top: 1;
        margin-bottom: 0;
    }
    .cfg-row {
        height: auto;
        margin-top: 1;
        align-vertical: middle;
    }
    .cfg-label {
        width: 30;
    }
    .cfg-input {
        width: 44;
    }
    #quick-formats, #full-formats {
        height: 9;
        width: 44;
        border: round $panel;
    }
    #yaml-editor {
        height: 1fr;
        border: round $panel;
    }
    .cfg-actions {
        height: auto;
        margin-top: 1;
    }
    .cfg-actions Button {
        margin-right: 1;
    }
    """

    def __init__(
        self,
        config_path: str = "config.yml",
        initial_client: Optional[ChaoxingClient] = None,
        initial_courses: Optional[List[dict]] = None,
        skip_login: bool = False,
    ):
        super().__init__()
        self.config_path = config_path
        self.cfg: AppConfig = load_config(config_path)
        self.client: Optional[ChaoxingClient] = initial_client
        self.courses: List[dict] = initial_courses or []
        self.skip_login = skip_login
        self._course_map: Dict[str, dict] = {}
        self._selected_course_keys: Set[str] = set()
        self._history_records: List[dict] = []
        self._stop_event: Optional[threading.Event] = None
        self._scan_stop_event: Optional[threading.Event] = None
        self._task_running = False
        self._courses_busy = False
        self._relogin_open = False
        self._last_scan_summary = ""
        self._last_output_dir = os.path.abspath(self.cfg.save_path)
        self.theme = "textual-light" if self.cfg.theme == "light" else "textual-dark"

    def compose(self) -> ComposeResult:
        yield Header()
        with TabbedContent(id="main-tabs"):
            with TabPane("课程列表", id="tab-courses"):
                with Horizontal(classes="toolbar"):
                    yield Input(placeholder="搜索课程名称或ID...", id="course-search")
                    yield Checkbox("仅看有题课程", value=False, id="only-nonempty-check")
                    yield Checkbox("按题量降序", value=False, id="sort-by-count-check")
                with Horizontal(classes="toolbar"):
                    yield Button("扫描自测题量", id="btn-scan-counts")
                    yield Button("停止扫描", variant="warning", id="btn-stop-scan", disabled=True)
                    yield Button("预览并导出", variant="primary", id="btn-open-preview")
                    yield Button("刷新课程", id="btn-refresh-courses")
                with Horizontal(classes="toolbar"):
                    yield Button("勾选/取消", id="btn-toggle-select", compact=True)
                    yield Button("全选当前", id="btn-select-all-courses", compact=True)
                    yield Button("清空已选", id="btn-clear-selected-courses", compact=True)
                    yield Button("批量导出已选", variant="success", id="btn-batch-export", compact=True)
                yield Static("提示：在表格中按空格键或点击「勾选/取消」可多选课程批量导出。", id="courses-status")
                yield DataTable(id="courses-table", cursor_type="row")

            with TabPane("导出任务", id="tab-tasks"):
                with Container(id="task-summary-box"):
                    yield Static("当前任务：暂无运行中的导出任务", id="task-course-label")
                    yield Static("进度状态：等待操作", id="task-status-label")
                    yield ProgressBar(total=100, show_eta=False, id="task-progress")
                    yield Static("", id="task-output-label")
                    with Horizontal(classes="toolbar"):
                        yield Button("停止当前任务", variant="error", id="btn-stop-task", disabled=True)
                        yield Button("打开输出目录", id="btn-task-open-dir")
                yield RichLog(id="task-log", highlight=True, markup=True)

            with TabPane("导出历史", id="tab-history"):
                with Horizontal(classes="toolbar"):
                    yield Button("打开选中文件/目录", variant="primary", id="btn-hist-open-file")
                    yield Button("从 JSON 离线转换", id="btn-hist-convert-json")
                    yield Button("打开输出目录", id="btn-hist-open-dir")
                    yield Button("删除选中记录", variant="warning", id="btn-hist-delete")
                    yield Button("清空历史", variant="error", id="btn-hist-clear")
                    yield Button("刷新历史", id="btn-hist-refresh")
                yield DataTable(id="history-table", cursor_type="row")

            with TabPane("配置中心", id="tab-config"):
                with TabbedContent(id="config-subtabs"):
                    with TabPane("快捷配置", id="cfg-quick"):
                        with VerticalScroll():
                            yield Static("常用导出设置（保存后立即写入 config.yml）", classes="cfg-section-title")
                            with Horizontal(classes="cfg-row"):
                                yield Label("默认导出格式（多选）", classes="cfg-label")
                                yield SelectionList(
                                    *[(lbl, val, val in self.cfg.export_formats) for lbl, val in FORMAT_LABELS],
                                    id="quick-formats",
                                )
                            yield Checkbox("同时生成无答案刷题版", value=self.cfg.export_no_answer_edition, id="quick-no-answer")
                            yield Checkbox("无答案版文末附参考答案速查表", value=self.cfg.no_answer_append_answer_key, id="quick-append-key")
                            yield Checkbox("按分组拆分为多个文件 (bulk_files)", value=self.cfg.bulk_files, id="quick-bulk")
                            yield Checkbox("下载题目图片到本地 images/ 目录", value=self.cfg.download_images, id="quick-download-img")
                            yield Checkbox("导出完成后自动打开文件/目录", value=self.cfg.auto_open_output, id="quick-auto-open")
                            with Horizontal(classes="cfg-row"):
                                yield Label("导出保存目录", classes="cfg-label")
                                yield Input(value=self.cfg.save_path, id="quick-save-path", classes="cfg-input")
                            with Horizontal(classes="cfg-actions"):
                                yield Button("保存快捷配置", variant="primary", id="btn-save-quick")

                    with TabPane("完整配置", id="cfg-full"):
                        with VerticalScroll(id="full-cfg-scroll"):
                            yield Static("基础与界面", classes="cfg-section-title")
                            with Horizontal(classes="cfg-row"):
                                yield Label("界面主题 (theme)", classes="cfg-label")
                                yield Select([("暗色模式 (dark)", "dark"), ("亮色模式 (light)", "light")], value=self.cfg.theme, id="full-theme")

                            yield Static("导出格式与文件组织", classes="cfg-section-title")
                            with Horizontal(classes="cfg-row"):
                                yield Label("导出格式 (export_formats)", classes="cfg-label")
                                yield SelectionList(
                                    *[(lbl, val, val in self.cfg.export_formats) for lbl, val in FORMAT_LABELS],
                                    id="full-formats",
                                )
                            yield Checkbox("生成无答案刷题版", value=self.cfg.export_no_answer_edition, id="full-no-answer")
                            yield Checkbox("无答案版文末附参考答案速查表", value=self.cfg.no_answer_append_answer_key, id="full-append-key")
                            yield Checkbox("按分组拆分文件 (bulk_files)", value=self.cfg.bulk_files, id="full-bulk")
                            with Horizontal(classes="cfg-row"):
                                yield Label("分文件依据 (bulk_split_by)", classes="cfg-label")
                                yield Select([("按章节 (chapter)", "chapter"), ("按题型 (type)", "type")], value=self.cfg.bulk_split_by, id="full-split-by")
                            with Horizontal(classes="cfg-row"):
                                yield Label("保存目录 (save_path)", classes="cfg-label")
                                yield Input(value=self.cfg.save_path, id="full-save-path", classes="cfg-input")
                            yield Checkbox("允许覆盖同名文件", value=self.cfg.allow_overwrite_files, id="full-overwrite")
                            yield Checkbox("同时保存时间戳备份", value=self.cfg.save_timestamp_backup, id="full-ts-backup")
                            yield Checkbox("导出完成后自动打开", value=self.cfg.auto_open_output, id="full-auto-open")

                            yield Static("内容与图片处理", classes="cfg-section-title")
                            yield Checkbox("保留章节标签", value=self.cfg.include_chapter_tag, id="full-chap-tag")
                            yield Checkbox("包含难易度与解析", value=self.cfg.include_analysis, id="full-analysis")
                            yield Checkbox("全局去重完全相同的题目", value=self.cfg.deduplicate_questions, id="full-dedup")
                            yield Checkbox("下载图片到本地 images/", value=self.cfg.download_images, id="full-download-img")
                            with Horizontal(classes="cfg-row"):
                                yield Label("图片最大宽度像素 (0不缩放)", classes="cfg-label")
                                yield Input(value=str(self.cfg.image_max_width_px), id="full-img-max-w", classes="cfg-input")
                            with Horizontal(classes="cfg-row"):
                                yield Label("PDF 中文字体路径 (可留空)", classes="cfg-label")
                                yield Input(value=self.cfg.pdf_font_path, id="full-pdf-font", classes="cfg-input")

                            yield Static("导出范围默认设置", classes="cfg-section-title")
                            with Horizontal(classes="cfg-row"):
                                yield Label("默认范围模式", classes="cfg-label")
                                yield Select(
                                    [
                                        ("全部题目 (all)", "all"),
                                        ("按章节 (chapters)", "chapters"),
                                        ("按小节/文件夹 (dirs)", "dirs"),
                                        ("按题型 (types)", "types"),
                                        ("按难度 (easy)", "easy"),
                                    ],
                                    value=self.cfg.default_range_mode,
                                    id="full-range-mode",
                                )
                            yield Checkbox("全量导出时补充未归类散题", value=self.cfg.include_unclassified_extra, id="full-extra")

                            yield Static("网络与稳定性", classes="cfg-section-title")
                            with Horizontal(classes="cfg-row"):
                                yield Label("单批最大组卷数 (1-500)", classes="cfg-label")
                                yield Input(value=str(self.cfg.max_batch_size), id="full-max-batch", classes="cfg-input")
                            with Horizontal(classes="cfg-row"):
                                yield Label("请求超时秒数", classes="cfg-label")
                                yield Input(value=str(self.cfg.request_timeout), id="full-timeout", classes="cfg-input")
                            with Horizontal(classes="cfg-row"):
                                yield Label("任务轮询间隔秒数", classes="cfg-label")
                                yield Input(value=str(self.cfg.poll_interval_sec), id="full-poll", classes="cfg-input")
                            with Horizontal(classes="cfg-row"):
                                yield Label("失败最大重试次数", classes="cfg-label")
                                yield Input(value=str(self.cfg.max_retries), id="full-retries", classes="cfg-input")
                            with Horizontal(classes="cfg-row"):
                                yield Label("题量并发扫描线程数 (1-16)", classes="cfg-label")
                                yield Input(value=str(self.cfg.scan_concurrency), id="full-scan-conc", classes="cfg-input")
                            with Horizontal(classes="cfg-row"):
                                yield Label("图片并发下载线程数 (1-16)", classes="cfg-label")
                                yield Input(value=str(self.cfg.image_download_concurrency), id="full-img-conc", classes="cfg-input")
                            yield Checkbox("单批失败时跳过并保留其余进度", value=self.cfg.continue_on_batch_error, id="full-continue-err")
                            yield Checkbox("导出后自动清理临时自测卷", value=self.cfg.auto_clean_temp_tests, id="full-auto-clean")
                            with Horizontal(classes="cfg-row"):
                                yield Label("代理地址 (如 http://127.0.0.1:7890)", classes="cfg-label")
                                yield Input(value=self.cfg.proxy, id="full-proxy", classes="cfg-input")

                            with Horizontal(classes="cfg-actions"):
                                yield Button("保存完整配置", variant="primary", id="btn-save-full")
                                yield Button("恢复默认配置", id="btn-reset-default")

                    with TabPane("YAML 编辑", id="cfg-yaml"):
                        try:
                            yield TextArea(
                                render_commented_yaml(self.cfg),
                                language="yaml",
                                show_line_numbers=True,
                                id="yaml-editor",
                            )
                        except Exception:
                            yield TextArea(
                                render_commented_yaml(self.cfg),
                                show_line_numbers=True,
                                id="yaml-editor",
                            )
                        with Horizontal(classes="cfg-actions"):
                            yield Button("重新加载", id="btn-yaml-reload")
                            yield Button("校验并保存 YAML", variant="primary", id="btn-yaml-save")

        yield Footer()

    def on_mount(self) -> None:
        courses_table = self.query_one("#courses-table", DataTable)
        courses_table.add_columns("选择", "课程名称", "课程 ID", "班级 ID", "自测题量")

        hist_table = self.query_one("#history-table", DataTable)
        hist_table.add_columns("导出时间", "课程名称", "导出范围", "题数", "格式", "主输出路径")

        self._refresh_history_table()
        self._sync_ui_from_config()

        if self.skip_login:
            self._refresh_courses_table()
        else:
            self.push_screen(LoginModal(self.cfg), self._on_login_done)

    def _on_login_done(self, result: Optional[tuple]) -> None:
        if result is None:
            self.exit()
            return
        self.client, self.courses = result
        self._selected_course_keys.clear()
        self._refresh_courses_table()
        self.notify(f"登录成功，共加载 {len(self.courses)} 门课程")

    def _handle_session_expired(self, reason: str = "") -> None:
        if self._relogin_open:
            return
        self._relogin_open = True
        msg = reason or "登录会话已失效，请重新登录"
        self.notify(msg, severity="warning")

        def _after_relogin(result: Optional[tuple]) -> None:
            self._relogin_open = False
            if result is None:
                return
            self.client, new_courses = result
            if new_courses:
                self.courses = new_courses
                self._refresh_courses_table()
            self.notify("重新登录成功，已恢复会话")

        self.push_screen(LoginModal(self.cfg, relogin=True), _after_relogin)

    def action_toggle_theme(self) -> None:
        new_theme = "light" if self.cfg.theme == "dark" else "dark"
        self.cfg.theme = new_theme
        self.theme = "textual-light" if new_theme == "light" else "textual-dark"
        save_config(self.cfg, self.config_path)
        self._sync_ui_from_config()
        self.notify(f"已切换为{'亮色' if new_theme == 'light' else '暗色'}主题")

    def _set_courses_busy(self, busy: bool, scanning: bool = False) -> None:
        self._courses_busy = busy
        self.query_one("#btn-scan-counts", Button).disabled = busy
        self.query_one("#btn-refresh-courses", Button).disabled = busy
        self.query_one("#btn-stop-scan", Button).disabled = not scanning

    def action_refresh_all(self) -> None:
        self._refresh_history_table()
        if self.client and not self._courses_busy and not self._task_running:
            self._set_courses_busy(True, scanning=False)
            self._reload_courses_worker()

    # -------------------- 课程列表与多选逻辑 --------------------

    @staticmethod
    def _course_key(item: dict) -> str:
        return f"{item['course_id']}|{item['class_id']}"

    def _update_courses_status(self, extra: str = "") -> None:
        sel_cnt = len(self._selected_course_keys)
        parts = [f"已显示 {len(self._course_map)}/{len(self.courses)} 门", f"已勾选 {sel_cnt} 门"]
        if extra:
            parts.append(extra)
        elif self._last_scan_summary:
            parts.append(self._last_scan_summary)
        self.query_one("#courses-status", Static).update(" | ".join(parts))

    def _refresh_courses_table(self) -> None:
        keyword = self.query_one("#course-search", Input).value.strip().lower()
        only_nonempty = self.query_one("#only-nonempty-check", Checkbox).value
        sort_by_count = self.query_one("#sort-by-count-check", Checkbox).value

        table = self.query_one("#courses-table", DataTable)
        prev_key: Optional[str] = None
        if table.row_count > 0 and table.cursor_row is not None:
            try:
                rk, _ = table.coordinate_to_cell_key((table.cursor_row, 0))
                prev_key = str(rk.value)
            except Exception:
                prev_key = None

        filtered: List[dict] = []
        for item in self.courses:
            if keyword and keyword not in item["name"].lower() and keyword not in item["course_id"]:
                continue
            qcnt = item.get("qbank_count")
            if only_nonempty and (qcnt is None or qcnt <= 0):
                continue
            filtered.append(item)

        if sort_by_count:
            def _sort_key(c: dict):
                q = c.get("qbank_count")
                if isinstance(q, int):
                    return (0 if q > 0 else 1, -q, c.get("name", ""))
                if c.get("qbank_label") == "扫描失败":
                    return (2, 0, c.get("name", ""))
                return (3, 0, c.get("name", ""))

            filtered.sort(key=_sort_key)

        table.clear()
        self._course_map = {}
        new_cursor_row: Optional[int] = None

        for row_idx, item in enumerate(filtered):
            key = self._course_key(item)
            checked = "☑" if key in self._selected_course_keys else "☐"
            qcnt = item.get("qbank_count")
            cnt_text = item.get("qbank_label") or ("待扫描" if qcnt is None else str(qcnt))
            table.add_row(
                checked,
                item["name"],
                item["course_id"],
                item["class_id"] or "-",
                cnt_text,
                key=key,
            )
            self._course_map[key] = item
            if prev_key and key == prev_key:
                new_cursor_row = row_idx

        if new_cursor_row is not None:
            try:
                table.move_cursor(row=new_cursor_row)
            except Exception:
                pass
        self._update_courses_status()

    def on_key(self, event: events.Key) -> None:
        if event.key == "space":
            focused = self.focused
            if isinstance(focused, DataTable) and focused.id == "courses-table":
                self._toggle_current_course_selection()
                event.stop()

    def _toggle_current_course_selection(self) -> None:
        course = self._get_selected_course()
        if not course:
            return
        key = self._course_key(course)
        if key in self._selected_course_keys:
            self._selected_course_keys.remove(key)
        else:
            self._selected_course_keys.add(key)
        self._refresh_courses_table()

    @on(Button.Pressed, "#btn-toggle-select")
    def _on_toggle_select_btn(self) -> None:
        self._toggle_current_course_selection()

    @on(Button.Pressed, "#btn-select-all-courses")
    def _on_select_all_btn(self) -> None:
        self._selected_course_keys.update(self._course_map.keys())
        self._refresh_courses_table()

    @on(Button.Pressed, "#btn-clear-selected-courses")
    def _on_clear_selected_btn(self) -> None:
        self._selected_course_keys.clear()
        self._refresh_courses_table()

    @on(Input.Changed, "#course-search")
    def _on_search_changed(self) -> None:
        self._refresh_courses_table()

    @on(Checkbox.Changed, "#only-nonempty-check")
    def _on_only_nonempty_changed(self) -> None:
        self._refresh_courses_table()

    @on(Checkbox.Changed, "#sort-by-count-check")
    def _on_sort_changed(self) -> None:
        self._refresh_courses_table()

    @on(Button.Pressed, "#btn-refresh-courses")
    def _on_refresh_courses_btn(self) -> None:
        if not self.client:
            return
        if self._courses_busy or self._task_running:
            self.notify("当前有扫描或导出任务正在运行，请稍候", severity="warning")
            return
        self._set_courses_busy(True, scanning=False)
        self._reload_courses_worker()

    @work(thread=True)
    def _reload_courses_worker(self) -> None:
        try:
            courses = self.client.get_all_courses()

            def _done():
                self.courses = courses
                valid_keys = {self._course_key(c) for c in courses}
                self._selected_course_keys &= valid_keys
                self._last_scan_summary = ""
                self._refresh_courses_table()
                self.notify(f"已刷新课程列表，共 {len(courses)} 门")

            self.call_from_thread(_done)
        except SessionExpiredError as exc:
            self.call_from_thread(self._handle_session_expired, str(exc))
        except Exception as exc:
            self.call_from_thread(self.notify, f"刷新课程失败: {exc}", severity="error")
        finally:
            self.call_from_thread(self._set_courses_busy, False, False)

    @on(Button.Pressed, "#btn-scan-counts")
    def _on_scan_counts_btn(self) -> None:
        if not self.client:
            return
        if self._courses_busy or self._task_running:
            self.notify("当前有扫描或导出任务正在运行，请稍候", severity="warning")
            return
        self._scan_stop_event = threading.Event()
        self._set_courses_busy(True, scanning=True)
        self._update_courses_status(f"正在并发扫描（线程数 {self.cfg.scan_concurrency}）...")
        self.notify(f"开始并发扫描自测题量（{self.cfg.scan_concurrency} 并发）...")
        self._scan_counts_worker()

    @on(Button.Pressed, "#btn-stop-scan")
    def _on_stop_scan_btn(self) -> None:
        if self._scan_stop_event:
            self._scan_stop_event.set()
            self.query_one("#btn-stop-scan", Button).disabled = True
            self._update_courses_status("正在停止扫描...")

    @work(thread=True)
    def _scan_counts_worker(self) -> None:
        try:
            def _on_progress(done: int, total: int, msg: str) -> None:
                if done % 3 == 0 or done == total:
                    def _u(m: str = msg):
                        self._refresh_courses_table()
                        self._update_courses_status(m)

                    self.call_from_thread(_u)

            stats = self.client.scan_courses_metrics(
                self.courses,
                max_workers=self.cfg.scan_concurrency,
                progress_cb=_on_progress,
                stop_event=self._scan_stop_event,
            )

            def _finish():
                if stats["cancelled"]:
                    self._last_scan_summary = (
                        f"扫描已取消（已完成 {stats['scanned']}/{stats['total']}，失败 {stats['failed']}）"
                    )
                    self.notify(self._last_scan_summary, severity="warning")
                else:
                    fail_note = f"，失败 {stats['failed']} 门" if stats["failed"] else ""
                    self._last_scan_summary = (
                        f"扫描完成：{stats['has_qbank']}/{stats['total']} 门有题{fail_note}"
                    )
                    self.notify(self._last_scan_summary)
                self._refresh_courses_table()

            self.call_from_thread(_finish)
        except SessionExpiredError as exc:
            self.call_from_thread(self._handle_session_expired, str(exc))
        except Exception as exc:
            self.call_from_thread(self.notify, f"扫描课程题量失败: {exc}", severity="error")
        finally:
            self.call_from_thread(self._set_courses_busy, False, False)

    def _get_selected_course(self) -> Optional[dict]:
        table = self.query_one("#courses-table", DataTable)
        if table.row_count == 0 or table.cursor_row is None:
            return None
        row_key, _ = table.coordinate_to_cell_key((table.cursor_row, 0))
        return self._course_map.get(str(row_key.value))

    @on(Button.Pressed, "#btn-open-preview")
    def _on_preview_btn(self) -> None:
        course = self._get_selected_course()
        if not course:
            self.notify("请先在课程列表中选择一门课程", severity="warning")
            return
        self._open_export_modal(course)

    @on(DataTable.RowSelected, "#courses-table")
    def _on_course_row_selected(self, event: DataTable.RowSelected) -> None:
        course = self._course_map.get(str(event.row_key.value))
        if course:
            self._open_export_modal(course)

    def _open_export_modal(self, course: dict) -> None:
        if self._task_running:
            self.notify("当前有导出任务正在执行，请等待完成或先停止任务", severity="warning")
            return
        if not self.client:
            return
        self.push_screen(ExportScopeModal(self.client, course, self.cfg), lambda res: self._on_scope_confirmed(course, res))

    def _save_modal_defaults(self, run_cfg: AppConfig) -> None:
        merged = replace(
            self.cfg,
            export_formats=list(run_cfg.export_formats),
            export_no_answer_edition=run_cfg.export_no_answer_edition,
            no_answer_append_answer_key=run_cfg.no_answer_append_answer_key,
            download_images=run_cfg.download_images,
            bulk_files=run_cfg.bulk_files,
        )
        self._apply_new_config(merged, "已同步保存为默认导出配置")

    def _on_scope_confirmed(self, course: dict, res: Optional[dict]) -> None:
        if not res:
            return
        if res.get("session_expired"):
            self._handle_session_expired(res.get("error", ""))
            return
        if res.get("save_as_default"):
            self._save_modal_defaults(res["run_cfg"])
        self.query_one("#main-tabs", TabbedContent).active = "tab-tasks"
        self._start_export_task(course, res["scope"], res["scope_summary"], res["run_cfg"], res.get("preview_data"))

    @on(Button.Pressed, "#btn-batch-export")
    def _on_batch_export_btn(self) -> None:
        if self._task_running:
            self.notify("当前有导出任务正在执行，请等待完成或先停止任务", severity="warning")
            return
        if not self.client:
            return
        picked = [c for c in self.courses if self._course_key(c) in self._selected_course_keys]
        if not picked:
            self.notify("请先勾选至少一门课程（按空格键或点「勾选/取消」）", severity="warning")
            return
        self.push_screen(BatchExportModal(picked, self.cfg), lambda res: self._on_batch_confirmed(picked, res))

    def _on_batch_confirmed(self, courses: List[dict], res: Optional[dict]) -> None:
        if not res:
            return
        if res.get("save_as_default"):
            self._save_modal_defaults(res["run_cfg"])
        self.query_one("#main-tabs", TabbedContent).active = "tab-tasks"
        self._start_batch_export_task(courses, res["run_cfg"])

    # -------------------- 单课与批量导出任务执行逻辑 --------------------

    def _prepare_task_view(self, title_text: str, status_text: str) -> None:
        self._task_running = True
        self._stop_event = threading.Event()
        self.query_one("#btn-stop-task", Button).disabled = False
        self.query_one("#task-course-label", Static).update(title_text)
        self.query_one("#task-status-label", Static).update(status_text)
        self.query_one("#task-output-label", Static).update("")
        self.query_one("#task-progress", ProgressBar).update(total=100, progress=0)
        self.query_one("#task-log", RichLog).clear()

    def _start_export_task(
        self,
        course: dict,
        scope: dict,
        scope_summary: str,
        run_cfg: AppConfig,
        preview_data: Optional[dict],
    ) -> None:
        self._prepare_task_view(
            f"当前任务：{course['name']} (ID: {course['course_id']}) | 范围：{scope_summary}",
            "进度状态：正在准备导出...",
        )
        self._run_export_worker(course, scope, scope_summary, run_cfg, preview_data)

    def _start_batch_export_task(self, courses: List[dict], run_cfg: AppConfig) -> None:
        self._prepare_task_view(
            f"批量任务：共 {len(courses)} 门课程（顺序队列导出全部题库）",
            "进度状态：正在启动批量队列...",
        )
        self._run_batch_export_worker(courses, run_cfg)

    @on(Button.Pressed, "#btn-stop-task")
    def _on_stop_task(self) -> None:
        if self._stop_event:
            self._stop_event.set()
            self.query_one("#task-status-label", Static).update("进度状态：正在安全中止并清理临时试卷...")
            self.query_one("#btn-stop-task", Button).disabled = True

    @on(Button.Pressed, "#btn-task-open-dir")
    def _on_task_open_dir(self) -> None:
        target = self._last_output_dir or self.cfg.save_path
        os.makedirs(target, exist_ok=True)
        try:
            _open_local_path(target)
        except Exception as exc:
            self.notify(f"打开目录失败: {exc}", severity="error")

    @work(thread=True)
    def _run_export_worker(
        self,
        course: dict,
        scope: dict,
        scope_summary: str,
        run_cfg: AppConfig,
        preview_data: Optional[dict],
    ) -> None:
        def _log(msg: str) -> None:
            self.call_from_thread(self.query_one("#task-log", RichLog).write, msg)

        def _prog(done: int, total: int, msg: str) -> None:
            def _u():
                self.query_one("#task-progress", ProgressBar).update(total=max(total, 1), progress=done)
                self.query_one("#task-status-label", Static).update(f"进度状态：{msg}")

            self.call_from_thread(_u)

        try:
            questions = self.client.export_course_selftest(
                course,
                scope=scope,
                preview_data=preview_data,
                max_batch_size=run_cfg.max_batch_size,
                poll_interval=run_cfg.poll_interval_sec,
                max_retries=run_cfg.max_retries,
                include_unclassified_extra=run_cfg.include_unclassified_extra,
                deduplicate=run_cfg.deduplicate_questions,
                auto_clean=run_cfg.auto_clean_temp_tests,
                continue_on_batch_error=run_cfg.continue_on_batch_error,
                progress_cb=_prog,
                log_cb=_log,
                stop_event=self._stop_event,
            )

            if not questions:
                def _empty():
                    self.query_one("#task-status-label", Static).update("进度状态：未抓取到有效题目，已结束")
                    self.notify("未抓取到题目，未生成文件", severity="warning")

                self.call_from_thread(_empty)
                return

            _log(f"抓取完成（共 {len(questions)} 题），正在生成导出文件...")
            summary = export_questions(
                course_id=course["course_id"],
                course_name=course["name"],
                questions=questions,
                cfg=run_cfg,
                session=self.client.client,
                scope_summary=scope_summary,
                log_cb=_log,
                progress_cb=_prog,
                stop_event=self._stop_event,
            )
            self._last_output_dir = summary["output_dir"]

            stats = getattr(self.client, "last_export_stats", None) or {}
            expected_cnt = stats.get("expected_count")
            actual_cnt = stats.get("actual_count")
            failed_batches = stats.get("failed_batches") or []
            has_gap = (
                isinstance(expected_cnt, int)
                and isinstance(actual_cnt, int)
                and actual_cnt < expected_cnt
            )
            fail_note = f"，跳过 {len(failed_batches)} 个失败批次" if failed_batches else ""

            def _done():
                self.query_one("#task-progress", ProgressBar).update(total=100, progress=100)
                if has_gap or failed_batches:
                    status_text = (
                        f"进度状态：导出完成：实际 {actual_cnt} / 目标 {expected_cnt} 题"
                        f"{fail_note}（生成 {len(summary['files'])} 个文件，详情见日志）"
                    )
                    notify_text = f"导出完成：实际 {actual_cnt} / 目标 {expected_cnt} 题{fail_note}"
                    notify_severity = "warning"
                else:
                    status_text = f"进度状态：导出成功！共 {summary['count']} 题，生成 {len(summary['files'])} 个文件"
                    notify_text = f"导出成功！共 {summary['count']} 题"
                    notify_severity = "information"
                self.query_one("#task-status-label", Static).update(status_text)
                self.query_one("#task-output-label", Static).update(f"主输出路径：{summary['primary_path']}")
                self._refresh_history_table()
                self.notify(notify_text, severity=notify_severity)
                if run_cfg.auto_open_output:
                    try:
                        _open_local_path(summary["primary_path"])
                    except Exception:
                        pass

            self.call_from_thread(_done)

        except ExportCancelledError:
            _log("[yellow]任务已被用户安全中止，临时自测卷已清理。[/yellow]")
            self.call_from_thread(
                lambda: self.query_one("#task-status-label", Static).update("进度状态：已中止（临时自测卷已清理）")
            )
        except SessionExpiredError as exc:
            err_msg = str(exc)
            _log(f"[yellow]{err_msg}[/yellow]")
            self.call_from_thread(self._handle_session_expired, err_msg)
            self.call_from_thread(
                lambda: self.query_one("#task-status-label", Static).update(f"进度状态：{err_msg}")
            )
        except Exception as exc:
            err_msg = str(exc)
            _log(f"[red]导出失败: {err_msg}[/red]")

            def _on_err(msg: str = err_msg) -> None:
                self.query_one("#task-status-label", Static).update(f"进度状态：导出失败 - {msg}")
                self.notify(f"导出失败: {msg}", severity="error")

            self.call_from_thread(_on_err)
        finally:
            def _cleanup():
                self._task_running = False
                self.query_one("#btn-stop-task", Button).disabled = True

            self.call_from_thread(_cleanup)

    @work(thread=True)
    def _run_batch_export_worker(self, courses: List[dict], run_cfg: AppConfig) -> None:
        total_courses = len(courses)
        ok_count = 0
        skip_count = 0
        fail_count = 0
        total_questions = 0

        def _log(msg: str) -> None:
            self.call_from_thread(self.query_one("#task-log", RichLog).write, msg)

        try:
            for idx, course in enumerate(courses, 1):
                if self._stop_event and self._stop_event.is_set():
                    raise ExportCancelledError("用户已停止批量导出任务")

                self.call_from_thread(
                    self.query_one("#task-course-label", Static).update,
                    f"批量任务 ({idx}/{total_courses})：{course['name']} (ID: {course['course_id']})",
                )
                _log(f"\n[bold]===== ({idx}/{total_courses}) 开始导出：{course['name']} =====[/bold]")

                def _prog(done: int, total: int, msg: str, cur_idx: int = idx) -> None:
                    def _u():
                        self.query_one("#task-progress", ProgressBar).update(total=max(total, 1), progress=done)
                        self.query_one("#task-status-label", Static).update(
                            f"进度状态：[{cur_idx}/{total_courses}] {msg}"
                        )

                    self.call_from_thread(_u)

                try:
                    questions = self.client.export_course_selftest(
                        course,
                        scope={"mode": "all"},
                        max_batch_size=run_cfg.max_batch_size,
                        poll_interval=run_cfg.poll_interval_sec,
                        max_retries=run_cfg.max_retries,
                        include_unclassified_extra=run_cfg.include_unclassified_extra,
                        deduplicate=run_cfg.deduplicate_questions,
                        auto_clean=run_cfg.auto_clean_temp_tests,
                        continue_on_batch_error=run_cfg.continue_on_batch_error,
                        progress_cb=_prog,
                        log_cb=_log,
                        stop_event=self._stop_event,
                    )
                    if not questions:
                        skip_count += 1
                        _log(f"[yellow]课程 [{course['name']}] 未抓到题目（可能未开通自测），已跳过。[/yellow]")
                        continue
                    summary = export_questions(
                        course_id=course["course_id"],
                        course_name=course["name"],
                        questions=questions,
                        cfg=run_cfg,
                        session=self.client.client,
                        scope_summary="全部题目（批量队列）",
                        log_cb=_log,
                        progress_cb=_prog,
                        stop_event=self._stop_event,
                    )
                    ok_count += 1
                    total_questions += summary["count"]
                    self._last_output_dir = summary["output_dir"]
                    self.call_from_thread(self._refresh_history_table)
                except (ExportCancelledError, SessionExpiredError):
                    raise
                except Exception as exc:
                    fail_count += 1
                    _log(f"[red]课程 [{course['name']}] 导出失败（继续下一门）: {exc}[/red]")

            def _batch_done():
                self.query_one("#task-progress", ProgressBar).update(total=100, progress=100)
                summary_msg = (
                    f"批量队列完成：成功 {ok_count} 门，跳过 {skip_count} 门，"
                    f"失败 {fail_count} 门，累计 {total_questions} 题"
                )
                self.query_one("#task-status-label", Static).update(f"进度状态：{summary_msg}")
                self.query_one("#task-output-label", Static).update(f"最近输出目录：{self._last_output_dir}")
                self._refresh_history_table()
                self.notify(summary_msg, severity="warning" if fail_count else "information")

            self.call_from_thread(_batch_done)

        except ExportCancelledError:
            _log("[yellow]批量任务已被用户安全中止，临时自测卷已清理。[/yellow]")
            self.call_from_thread(
                lambda: self.query_one("#task-status-label", Static).update(
                    f"进度状态：批量任务已中止（已完成 {ok_count} 门）"
                )
            )
        except SessionExpiredError as exc:
            err_msg = str(exc)
            _log(f"[yellow]{err_msg}[/yellow]")
            self.call_from_thread(self._handle_session_expired, err_msg)
            self.call_from_thread(
                lambda: self.query_one("#task-status-label", Static).update(f"进度状态：{err_msg}")
            )
        finally:
            def _cleanup():
                self._task_running = False
                self.query_one("#btn-stop-task", Button).disabled = True

            self.call_from_thread(_cleanup)

    @work(thread=True)
    def _run_json_convert_worker(
        self,
        json_path: str,
        course_name: Optional[str],
        course_id: str,
        run_cfg: AppConfig,
    ) -> None:
        def _log(msg: str) -> None:
            self.call_from_thread(self.query_one("#task-log", RichLog).write, msg)

        def _prog(done: int, total: int, msg: str) -> None:
            def _u():
                self.query_one("#task-progress", ProgressBar).update(total=max(total, 1), progress=done)
                self.query_one("#task-status-label", Static).update(f"进度状态：{msg}")

            self.call_from_thread(_u)

        try:
            summary = convert_json_file(
                json_path=json_path,
                cfg=run_cfg,
                course_name=course_name,
                course_id=course_id,
                log_cb=_log,
                progress_cb=_prog,
            )
            self._last_output_dir = summary["output_dir"]

            def _done():
                self.query_one("#task-progress", ProgressBar).update(total=100, progress=100)
                self.query_one("#task-status-label", Static).update(
                    f"进度状态：离线转换成功！共 {summary['count']} 题，生成 {len(summary['files'])} 个文件"
                )
                self.query_one("#task-output-label", Static).update(f"主输出路径：{summary['primary_path']}")
                self._refresh_history_table()
                self.notify(f"离线转换成功！共 {summary['count']} 题")

            self.call_from_thread(_done)
        except Exception as exc:
            err_msg = str(exc)
            _log(f"[red]离线转换失败: {err_msg}[/red]")

            def _on_err(msg: str = err_msg) -> None:
                self.query_one("#task-status-label", Static).update(f"进度状态：离线转换失败 - {msg}")
                self.notify(f"离线转换失败: {msg}", severity="error")

            self.call_from_thread(_on_err)
        finally:
            def _cleanup():
                self._task_running = False
                self.query_one("#btn-stop-task", Button).disabled = True

            self.call_from_thread(_cleanup)

    # -------------------- 导出历史逻辑 --------------------

    def _refresh_history_table(self) -> None:
        table = self.query_one("#history-table", DataTable)
        table.clear()
        self._history_records = load_history(self.cfg.save_path)
        for idx, rec in enumerate(self._history_records):
            fmts = ", ".join(rec.get("formats", []))
            table.add_row(
                rec.get("time", ""),
                rec.get("course_name", ""),
                rec.get("scope", ""),
                str(rec.get("count", 0)),
                fmts,
                rec.get("primary_path", ""),
                key=str(idx),
            )

    def _get_selected_history_index(self) -> Optional[int]:
        table = self.query_one("#history-table", DataTable)
        if table.row_count == 0 or table.cursor_row is None:
            return None
        row_key, _ = table.coordinate_to_cell_key((table.cursor_row, 0))
        return int(row_key.value)

    @on(Button.Pressed, "#btn-hist-refresh")
    def _on_hist_refresh(self) -> None:
        self._refresh_history_table()

    @on(Button.Pressed, "#btn-hist-open-dir")
    def _on_hist_open_dir(self) -> None:
        target = self.cfg.save_path or "out"
        os.makedirs(target, exist_ok=True)
        try:
            _open_local_path(target)
        except Exception as exc:
            self.notify(f"打开目录失败: {exc}", severity="error")

    @on(Button.Pressed, "#btn-hist-open-file")
    def _on_hist_open_file(self) -> None:
        idx = self._get_selected_history_index()
        if idx is None:
            self.notify("请先选择一条历史记录", severity="warning")
            return
        path = self._history_records[idx].get("primary_path", "")
        try:
            _open_local_path(path)
        except Exception as exc:
            self.notify(f"打开文件失败: {exc}", severity="error")

    @on(Button.Pressed, "#btn-hist-delete")
    def _on_hist_delete(self) -> None:
        idx = self._get_selected_history_index()
        if idx is None:
            self.notify("请先选择一条要删除的历史记录", severity="warning")
            return
        if delete_history_entry(self.cfg.save_path, idx):
            self._refresh_history_table()
            self.notify("已删除选中历史记录（磁盘导出文件已保留）")

    @on(Button.Pressed, "#btn-hist-clear")
    def _on_hist_clear(self) -> None:
        clear_history(self.cfg.save_path)
        self._refresh_history_table()
        self.notify("已清空历史记录（磁盘导出文件已保留）")

    @on(Button.Pressed, "#btn-hist-convert-json")
    def _on_hist_convert_json(self) -> None:
        if self._task_running:
            self.notify("当前有导出任务正在执行，请稍候", severity="warning")
            return
        initial_json = ""
        initial_name = ""
        initial_id = "local"
        idx = self._get_selected_history_index()
        if idx is not None and 0 <= idx < len(self._history_records):
            rec = self._history_records[idx]
            initial_name = rec.get("course_name", "")
            initial_id = str(rec.get("course_id") or "local")
            for f in rec.get("files") or []:
                if str(f).lower().endswith(".json") and os.path.isfile(f):
                    initial_json = f
                    break
            if not initial_json:
                out_dir = rec.get("output_dir") or ""
                if out_dir and os.path.isdir(out_dir):
                    for fn in os.listdir(out_dir):
                        cand = os.path.join(out_dir, fn)
                        if fn.lower().endswith(".json") and os.path.isfile(cand):
                            initial_json = cand
                            break
        self.push_screen(
            JsonConvertModal(self.cfg, initial_json, initial_name, initial_id),
            self._on_json_convert_confirmed,
        )

    def _on_json_convert_confirmed(self, res: Optional[dict]) -> None:
        if not res:
            return
        self.query_one("#main-tabs", TabbedContent).active = "tab-tasks"
        self._prepare_task_view(
            f"离线转换：{os.path.basename(res['json_path'])}",
            "进度状态：正在离线转换...",
        )
        self.query_one("#btn-stop-task", Button).disabled = True
        self._run_json_convert_worker(
            res["json_path"],
            res["course_name"],
            res["course_id"],
            res["run_cfg"],
        )

    # -------------------- 配置中心同步与保存 --------------------

    def _sync_ui_from_config(self) -> None:
        # 快捷配置
        q_fmts = self.query_one("#quick-formats", SelectionList)
        q_fmts.clear_options()
        q_fmts.add_options([(lbl, val, val in self.cfg.export_formats) for lbl, val in FORMAT_LABELS])
        self.query_one("#quick-no-answer", Checkbox).value = self.cfg.export_no_answer_edition
        self.query_one("#quick-append-key", Checkbox).value = self.cfg.no_answer_append_answer_key
        self.query_one("#quick-bulk", Checkbox).value = self.cfg.bulk_files
        self.query_one("#quick-download-img", Checkbox).value = self.cfg.download_images
        self.query_one("#quick-auto-open", Checkbox).value = self.cfg.auto_open_output
        self.query_one("#quick-save-path", Input).value = self.cfg.save_path

        # 完整配置
        self.query_one("#full-theme", Select).value = self.cfg.theme
        f_fmts = self.query_one("#full-formats", SelectionList)
        f_fmts.clear_options()
        f_fmts.add_options([(lbl, val, val in self.cfg.export_formats) for lbl, val in FORMAT_LABELS])
        self.query_one("#full-no-answer", Checkbox).value = self.cfg.export_no_answer_edition
        self.query_one("#full-append-key", Checkbox).value = self.cfg.no_answer_append_answer_key
        self.query_one("#full-bulk", Checkbox).value = self.cfg.bulk_files
        self.query_one("#full-split-by", Select).value = self.cfg.bulk_split_by
        self.query_one("#full-save-path", Input).value = self.cfg.save_path
        self.query_one("#full-overwrite", Checkbox).value = self.cfg.allow_overwrite_files
        self.query_one("#full-ts-backup", Checkbox).value = self.cfg.save_timestamp_backup
        self.query_one("#full-auto-open", Checkbox).value = self.cfg.auto_open_output
        self.query_one("#full-chap-tag", Checkbox).value = self.cfg.include_chapter_tag
        self.query_one("#full-analysis", Checkbox).value = self.cfg.include_analysis
        self.query_one("#full-dedup", Checkbox).value = self.cfg.deduplicate_questions
        self.query_one("#full-download-img", Checkbox).value = self.cfg.download_images
        self.query_one("#full-img-max-w", Input).value = str(self.cfg.image_max_width_px)
        self.query_one("#full-pdf-font", Input).value = self.cfg.pdf_font_path
        self.query_one("#full-range-mode", Select).value = self.cfg.default_range_mode
        self.query_one("#full-extra", Checkbox).value = self.cfg.include_unclassified_extra
        self.query_one("#full-max-batch", Input).value = str(self.cfg.max_batch_size)
        self.query_one("#full-timeout", Input).value = str(self.cfg.request_timeout)
        self.query_one("#full-poll", Input).value = str(self.cfg.poll_interval_sec)
        self.query_one("#full-retries", Input).value = str(self.cfg.max_retries)
        self.query_one("#full-scan-conc", Input).value = str(self.cfg.scan_concurrency)
        self.query_one("#full-img-conc", Input).value = str(self.cfg.image_download_concurrency)
        self.query_one("#full-continue-err", Checkbox).value = self.cfg.continue_on_batch_error
        self.query_one("#full-auto-clean", Checkbox).value = self.cfg.auto_clean_temp_tests
        self.query_one("#full-proxy", Input).value = self.cfg.proxy

        # YAML 编辑器
        self.query_one("#yaml-editor", TextArea).load_text(render_commented_yaml(self.cfg))

    def _apply_new_config(self, new_cfg: AppConfig, tip: str) -> None:
        self.cfg = new_cfg
        save_config(self.cfg, self.config_path)
        self.theme = "textual-light" if self.cfg.theme == "light" else "textual-dark"
        if self.client:
            self.client.timeout = self.cfg.request_timeout
            self.client.set_proxy(self.cfg.proxy)
        self._sync_ui_from_config()
        self._refresh_history_table()
        self.notify(tip)

    @on(Button.Pressed, "#btn-save-quick")
    def _on_save_quick(self) -> None:
        fmts = list(self.query_one("#quick-formats", SelectionList).selected)
        if not fmts:
            self.notify("请至少选择一种默认导出格式", severity="warning")
            return
        save_path = self.query_one("#quick-save-path", Input).value.strip() or "out"
        new_cfg = replace(
            self.cfg,
            export_formats=fmts,
            export_no_answer_edition=self.query_one("#quick-no-answer", Checkbox).value,
            no_answer_append_answer_key=self.query_one("#quick-append-key", Checkbox).value,
            bulk_files=self.query_one("#quick-bulk", Checkbox).value,
            download_images=self.query_one("#quick-download-img", Checkbox).value,
            auto_open_output=self.query_one("#quick-auto-open", Checkbox).value,
            save_path=save_path,
        )
        self._apply_new_config(new_cfg, "快捷配置已保存到 config.yml")

    @on(Button.Pressed, "#btn-save-full")
    def _on_save_full(self) -> None:
        fmts = list(self.query_one("#full-formats", SelectionList).selected)
        if not fmts:
            self.notify("请至少选择一种默认导出格式", severity="warning")
            return
        try:
            img_max_w = int(self.query_one("#full-img-max-w", Input).value.strip() or "1200")
            max_batch = int(self.query_one("#full-max-batch", Input).value.strip() or "500")
            timeout = int(self.query_one("#full-timeout", Input).value.strip() or "20")
            poll = float(self.query_one("#full-poll", Input).value.strip() or "2.0")
            retries = int(self.query_one("#full-retries", Input).value.strip() or "2")
            scan_conc = int(self.query_one("#full-scan-conc", Input).value.strip() or "5")
            img_conc = int(self.query_one("#full-img-conc", Input).value.strip() or "6")
            if max_batch < 1 or max_batch > 500:
                raise ValueError("单批最大组卷数必须在 1-500 之间")
            if scan_conc < 1 or scan_conc > 16:
                raise ValueError("题量并发扫描线程数必须在 1-16 之间")
            if img_conc < 1 or img_conc > 16:
                raise ValueError("图片并发下载线程数必须在 1-16 之间")
            if timeout < 1 or poll < 0.5 or retries < 1 or img_max_w < 0:
                raise ValueError("数值参数超出合法范围")
        except ValueError as exc:
            self.notify(f"参数校验失败: {exc}", severity="error")
            return

        new_cfg = AppConfig(
            theme=str(self.query_one("#full-theme", Select).value),
            export_formats=fmts,
            export_no_answer_edition=self.query_one("#full-no-answer", Checkbox).value,
            no_answer_append_answer_key=self.query_one("#full-append-key", Checkbox).value,
            bulk_files=self.query_one("#full-bulk", Checkbox).value,
            bulk_split_by=str(self.query_one("#full-split-by", Select).value),
            save_path=self.query_one("#full-save-path", Input).value.strip() or "out",
            allow_overwrite_files=self.query_one("#full-overwrite", Checkbox).value,
            save_timestamp_backup=self.query_one("#full-ts-backup", Checkbox).value,
            auto_open_output=self.query_one("#full-auto-open", Checkbox).value,
            include_chapter_tag=self.query_one("#full-chap-tag", Checkbox).value,
            include_analysis=self.query_one("#full-analysis", Checkbox).value,
            deduplicate_questions=self.query_one("#full-dedup", Checkbox).value,
            download_images=self.query_one("#full-download-img", Checkbox).value,
            image_max_width_px=img_max_w,
            pdf_font_path=self.query_one("#full-pdf-font", Input).value.strip(),
            default_range_mode=str(self.query_one("#full-range-mode", Select).value),
            include_unclassified_extra=self.query_one("#full-extra", Checkbox).value,
            max_batch_size=max_batch,
            request_timeout=timeout,
            poll_interval_sec=poll,
            max_retries=retries,
            scan_concurrency=scan_conc,
            image_download_concurrency=img_conc,
            continue_on_batch_error=self.query_one("#full-continue-err", Checkbox).value,
            auto_clean_temp_tests=self.query_one("#full-auto-clean", Checkbox).value,
            proxy=self.query_one("#full-proxy", Input).value.strip(),
        )
        self._apply_new_config(new_cfg, "完整配置已保存到 config.yml")

    @on(Button.Pressed, "#btn-reset-default")
    def _on_reset_default(self) -> None:
        self._apply_new_config(AppConfig(), "已恢复为默认配置并写入 config.yml")

    @on(Button.Pressed, "#btn-yaml-reload")
    def _on_yaml_reload(self) -> None:
        try:
            loaded = load_config(self.config_path)
            self.cfg = loaded
            self.theme = "textual-light" if self.cfg.theme == "light" else "textual-dark"
            if self.client:
                self.client.timeout = self.cfg.request_timeout
                self.client.set_proxy(self.cfg.proxy)
            self._sync_ui_from_config()
            self._refresh_history_table()
            self.notify("已从磁盘重新加载 config.yml")
        except Exception as exc:
            self.notify(f"加载 YAML 失败: {exc}", severity="error")

    @on(Button.Pressed, "#btn-yaml-save")
    def _on_yaml_save(self) -> None:
        raw = self.query_one("#yaml-editor", TextArea).text
        try:
            parsed = parse_and_validate_yaml(raw)
        except ValueError as exc:
            self.notify(f"校验失败，未保存: {exc}", severity="error")
            return
        self._apply_new_config(parsed, "YAML 配置校验通过并已保存生效")


def run_tui(config_path: str = "config.yml") -> None:
    setup_file_logging()
    app = QuizKitApp(config_path=config_path)
    app.run()
