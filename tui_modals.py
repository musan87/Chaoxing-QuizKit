from __future__ import annotations

import os
from dataclasses import replace
from typing import List, Optional

from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    Checkbox,
    Input,
    Label,
    Select,
    SelectionList,
    Static,
)

from chaoxing_client import ChaoxingClient, SessionExpiredError
from config import AppConfig

FORMAT_LABELS = [
    ("TXT 文本 (.txt)", "txt"),
    ("Markdown (.md)", "md"),
    ("Word 文档 (.docx)", "docx"),
    ("PDF 文档 (.pdf)", "pdf"),
    ("JSON 数据 (.json)", "json"),
    ("交互式刷题网页 (.html)", "html"),
    ("Excel 表格 (.xlsx)", "xlsx"),
    ("Anki 记忆卡片 (.tsv)", "anki"),
]


class LoginModal(ModalScreen[Optional[tuple]]):
    """登录弹窗：每次启动手动输入手机号和密码，不在本地保存任何凭证。"""

    BINDINGS = [Binding("escape", "cancel_modal", "退出/取消")]

    CSS = """
    LoginModal {
        align: center middle;
    }
    #login-box {
        width: 62;
        max-width: 92%;
        height: auto;
        max-height: 95%;
        overflow-y: auto;
        border: thick $primary;
        background: $surface;
        padding: 1 2;
    }
    #login-title {
        text-style: bold;
        color: $accent;
        margin-bottom: 1;
    }
    #login-tip {
        color: $text-muted;
        margin-bottom: 1;
    }
    .login-label {
        margin-top: 1;
    }
    #login-status {
        margin-top: 1;
        color: $warning;
        min-height: 1;
    }
    #login-buttons {
        margin-top: 1;
        height: auto;
        align-horizontal: right;
    }
    #login-buttons Button {
        margin-left: 1;
    }
    """

    def __init__(self, cfg: AppConfig, relogin: bool = False):
        super().__init__()
        self.cfg = cfg
        self.relogin = relogin

    def compose(self) -> ComposeResult:
        title = "Chaoxing-QuizKit · 重新登录（会话已过期）" if self.relogin else "Chaoxing-QuizKit · 登录"
        tip = (
            "检测到当前登录态已失效，请重新输入手机号和密码以恢复会话。"
            if self.relogin
            else "出于安全考虑，程序不会保存密码或 Cookie，每次启动需手动登录。"
        )
        cancel_label = "取消" if self.relogin else "退出"
        submit_label = "重新登录" if self.relogin else "登录并加载课程"
        with Container(id="login-box"):
            yield Static(title, id="login-title")
            yield Static(tip, id="login-tip")
            yield Label("手机号", classes="login-label")
            yield Input(placeholder="请输入学习通绑定的手机号", id="login-user")
            yield Label("密码", classes="login-label")
            yield Input(placeholder="请输入登录密码", password=True, id="login-pass")
            yield Static("", id="login-status")
            with Horizontal(id="login-buttons"):
                yield Button(cancel_label, id="btn-login-exit")
                yield Button(submit_label, variant="primary", id="btn-login-submit")

    def on_mount(self) -> None:
        self.query_one("#login-user", Input).focus()

    @on(Input.Submitted, "#login-user")
    def _focus_password(self) -> None:
        self.query_one("#login-pass", Input).focus()

    @on(Input.Submitted, "#login-pass")
    def _submit_from_pass(self) -> None:
        self._trigger_login()

    @on(Button.Pressed, "#btn-login-exit")
    def action_cancel_modal(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#btn-login-submit")
    def _on_submit_click(self) -> None:
        self._trigger_login()

    def _trigger_login(self) -> None:
        username = self.query_one("#login-user", Input).value.strip()
        password = self.query_one("#login-pass", Input).value
        status = self.query_one("#login-status", Static)
        if not username or not password:
            status.update("请输入手机号和密码")
            return
        btn = self.query_one("#btn-login-submit", Button)
        btn.disabled = True
        status.update("正在登录并获取课程列表，请稍候...")
        self._do_login(username, password)

    @work(thread=True)
    def _do_login(self, username: str, password: str) -> None:
        try:
            client = ChaoxingClient(timeout=self.cfg.request_timeout, proxy=self.cfg.proxy)
            client.login(username, password)
            courses = client.get_all_courses()

            def _on_ok():
                if not self.is_mounted:
                    return
                self.dismiss((client, courses))

            self.app.call_from_thread(_on_ok)
        except Exception as exc:
            err_msg = str(exc)

            def _on_err(msg: str = err_msg):
                if not self.is_mounted:
                    return
                self.query_one("#btn-login-submit", Button).disabled = False
                self.query_one("#login-status", Static).update(f"登录失败: {msg}")

            self.app.call_from_thread(_on_err)


class ExportScopeModal(ModalScreen[Optional[dict]]):
    """导出前题库预览与范围/格式设置弹窗。"""

    BINDINGS = [
        Binding("escape", "cancel_modal", "取消"),
        Binding("ctrl+s", "confirm_export", "确认导出"),
    ]

    CSS = """
    ExportScopeModal {
        align: center middle;
    }
    #scope-box {
        width: 92%;
        max-width: 96;
        height: 92%;
        layout: vertical;
        border: thick $primary;
        background: $surface;
        padding: 1 2;
    }
    #scope-title {
        text-style: bold;
        color: $accent;
        height: auto;
        margin-bottom: 1;
    }
    #scope-summary {
        border: round $panel;
        padding: 0 1;
        height: auto;
        margin-bottom: 1;
        min-height: 3;
    }
    #scope-scroll {
        height: 1fr;
    }
    .sec-title {
        text-style: bold;
        margin-top: 1;
        color: $primary;
    }
    #modal-range-list {
        height: 8;
        border: round $panel;
        margin-top: 1;
    }
    #modal-range-actions {
        height: auto;
        margin-top: 1;
    }
    #modal-range-actions Button {
        margin-right: 1;
    }
    #modal-formats {
        height: 9;
        border: round $panel;
        margin-top: 1;
    }
    #modal-toggles {
        height: auto;
        margin-top: 1;
    }
    #modal-img-hint {
        color: $text-muted;
        height: auto;
        margin-bottom: 1;
    }
    #modal-buttons {
        margin-top: 1;
        height: auto;
        align-horizontal: right;
    }
    #modal-buttons Button {
        margin-left: 1;
    }
    """

    def __init__(self, client: ChaoxingClient, course: dict, cfg: AppConfig):
        super().__init__()
        self.client = client
        self.course = course
        self.cfg = cfg
        self.preview_data: Optional[dict] = None

    def compose(self) -> ComposeResult:
        with Container(id="scope-box"):
            yield Static(
                f"题库预览与导出配置 · {self.course['name']} (ID: {self.course['course_id']})",
                id="scope-title",
            )
            yield Static("正在加载自测题库统计与章节目录...", id="scope-summary")
            with VerticalScroll(id="scope-scroll"):
                yield Label("导出范围模式", classes="sec-title")
                yield Select(
                    [
                        ("全部题目（推荐）", "all"),
                        ("按章节勾选", "chapters"),
                        ("按小节/文件夹勾选", "dirs"),
                        ("按题型勾选", "types"),
                        ("按难度勾选", "easy"),
                    ],
                    value=self.cfg.default_range_mode,
                    id="modal-range-mode",
                )
                with Horizontal(id="modal-range-actions"):
                    yield Button("全选当前列表", id="btn-range-all", compact=True)
                    yield Button("清空当前列表", id="btn-range-none", compact=True)
                yield SelectionList(id="modal-range-list")
                yield Label("本次导出格式（已预填全局配置）", classes="sec-title")
                yield SelectionList(
                    *[(label, val, val in self.cfg.export_formats) for label, val in FORMAT_LABELS],
                    id="modal-formats",
                )
                with Vertical(id="modal-toggles"):
                    yield Checkbox("同时生成无答案刷题版", value=self.cfg.export_no_answer_edition, id="modal-no-answer")
                    yield Checkbox("无答案版文末附参考答案速查表", value=self.cfg.no_answer_append_answer_key, id="modal-append-key")
                    yield Checkbox("下载图片到本地并内嵌文档", value=self.cfg.download_images, id="modal-download-img")
                    yield Static(
                        "  · 勾选：下载图片到课程目录 images/，Word/PDF 直接显示图片、Markdown 离线可读\n"
                        "  · 不勾选：跳过下载、导出更快，但 Word/PDF 仅显示图片链接，Markdown 需联网加载图片",
                        id="modal-img-hint",
                    )
                    yield Checkbox("按分组拆分文件", value=self.cfg.bulk_files, id="modal-bulk-files")
                    yield Checkbox("将以上格式与开关保存为默认配置", value=False, id="modal-save-default")
            with Horizontal(id="modal-buttons"):
                yield Button("取消 (Esc)", id="btn-scope-cancel")
                yield Button("确认开始导出 (Ctrl+S)", variant="primary", id="btn-scope-start", disabled=True)

    def on_mount(self) -> None:
        self._refresh_range_list()
        self._load_preview()

    @work(thread=True)
    def _load_preview(self) -> None:
        try:
            data = self.client.preview_course(self.course)
            self.app.call_from_thread(self._apply_preview, data, None, False)
        except SessionExpiredError as exc:
            self.app.call_from_thread(self._apply_preview, None, str(exc), True)
        except Exception as exc:
            self.app.call_from_thread(self._apply_preview, None, str(exc), False)

    def _apply_preview(self, data: Optional[dict], err: Optional[str], session_expired: bool) -> None:
        if not self.is_mounted:
            return
        if session_expired:
            self.dismiss({"session_expired": True, "error": err or "登录会话已失效"})
            return
        summary = self.query_one("#scope-summary", Static)
        start_btn = self.query_one("#btn-scope-start", Button)
        if err:
            summary.update(f"[red]加载题库预览失败: {err}[/red]")
            return
        self.preview_data = data
        caps = data.get("capabilities") or {}
        total = data.get("total") or 0
        if total <= 0:
            summary.update("[yellow]该课程未开通自测或自测题库为 0 题，无法导出。[/yellow]")
            start_btn.disabled = True
            return

        types_desc = "、".join(f"{it['name']}:{it['count']}" for it in data["types"]) or "无"
        easy_desc = "、".join(f"{it['name']}:{it['count']}" for it in data["easy"]) or "无"
        summary.update(
            f"自测题库总题量：[bold green]{total}[/bold green] 题 | 章节数：{len(data['chapters'])} | 文件夹数：{len(data['dirs'])}\n"
            f"题型分布：{types_desc}\n"
            f"难度分布：{easy_desc}"
        )
        mode_opts = [("全部题目（推荐）", "all")]
        if caps.get("chapters", bool(data.get("chapters"))):
            mode_opts.append(("按章节勾选", "chapters"))
        if data.get("dirs"):
            mode_opts.append(("按小节/文件夹勾选", "dirs"))
        if caps.get("types", bool(data.get("types"))):
            mode_opts.append(("按题型勾选", "types"))
        if caps.get("easy", bool(data.get("easy"))):
            mode_opts.append(("按难度勾选", "easy"))

        mode_sel = self.query_one("#modal-range-mode", Select)
        mode_sel.set_options(mode_opts)
        valid_modes = {val for _, val in mode_opts}
        mode_sel.value = self.cfg.default_range_mode if self.cfg.default_range_mode in valid_modes else "all"

        start_btn.disabled = False
        self._refresh_range_list()

    @on(Select.Changed, "#modal-range-mode")
    def _on_mode_changed(self) -> None:
        self._refresh_range_list()

    def _refresh_range_list(self) -> None:
        mode = str(self.query_one("#modal-range-mode", Select).value)
        sel_list = self.query_one("#modal-range-list", SelectionList)
        actions = self.query_one("#modal-range-actions", Horizontal)
        sel_list.clear_options()

        if mode == "all" or not self.preview_data:
            sel_list.display = False
            actions.display = False
            return

        sel_list.display = True
        actions.display = True
        if mode == "chapters":
            opts = [(f"{c['name']} ({c['count']} 题)", c["name"], True) for c in self.preview_data["chapters"]]
            sel_list.add_options(opts)
        elif mode == "dirs":
            opts = [
                (f"{d['chapter']} / {d['name']} ({d['count']} 题)", idx, True)
                for idx, d in enumerate(self.preview_data.get("dirs") or [])
            ]
            sel_list.add_options(opts)
        elif mode == "types":
            opts = [(f"{t['name']} ({t['count']} 题)", t["name"], True) for t in self.preview_data["types"]]
            sel_list.add_options(opts)
        elif mode == "easy":
            opts = [(f"{e['name']} ({e['count']} 题)", e["name"], True) for e in self.preview_data["easy"]]
            sel_list.add_options(opts)

    @on(Button.Pressed, "#btn-range-all")
    def _select_all_range(self) -> None:
        self.query_one("#modal-range-list", SelectionList).select_all()

    @on(Button.Pressed, "#btn-range-none")
    def _deselect_all_range(self) -> None:
        self.query_one("#modal-range-list", SelectionList).deselect_all()

    @on(Button.Pressed, "#btn-scope-cancel")
    def action_cancel_modal(self) -> None:
        self.dismiss(None)

    def action_confirm_export(self) -> None:
        btn = self.query_one("#btn-scope-start", Button)
        if not btn.disabled:
            self._confirm_export()

    @on(Button.Pressed, "#btn-scope-start")
    def _confirm_export(self) -> None:
        formats = list(self.query_one("#modal-formats", SelectionList).selected)
        if not formats:
            self.app.notify("请至少选择一种导出格式", severity="warning")
            return

        mode = str(self.query_one("#modal-range-mode", Select).value)
        scope: dict = {"mode": mode}
        scope_summary = "全部题目"

        if self.preview_data and mode != "all":
            chosen = list(self.query_one("#modal-range-list", SelectionList).selected)
            if not chosen:
                self.app.notify("当前范围列表未勾选任何项，请至少勾选一项", severity="warning")
                return
            if mode == "chapters":
                scope["chapters"] = chosen
                scope_summary = f"章节({len(chosen)}个): " + ", ".join(chosen[:3]) + ("..." if len(chosen) > 3 else "")
            elif mode == "dirs":
                dirs = self.preview_data.get("dirs") or []
                picked = [dirs[i] for i in chosen if isinstance(i, int) and 0 <= i < len(dirs)]
                if not picked:
                    self.app.notify("未能解析所选小节，请重试", severity="warning")
                    return
                scope["dir_ids"] = [d["dirs"] for d in picked]
                labels = [f"{d['chapter']}/{d['name']}" for d in picked[:2]]
                scope_summary = f"小节({len(picked)}个): " + ", ".join(labels) + ("..." if len(picked) > 2 else "")
            elif mode == "types":
                type_map = {it["name"]: it for it in self.preview_data["types"]}
                scope["types"] = [type_map[name] for name in chosen if name in type_map]
                scope_summary = "题型: " + ", ".join(chosen)
            elif mode == "easy":
                easy_map = {it["name"]: it for it in self.preview_data["easy"]}
                scope["easy"] = [easy_map[name] for name in chosen if name in easy_map]
                scope_summary = "难度: " + ", ".join(chosen)

        save_as_default = self.query_one("#modal-save-default", Checkbox).value
        run_cfg = replace(
            self.cfg,
            export_formats=formats,
            export_no_answer_edition=self.query_one("#modal-no-answer", Checkbox).value,
            no_answer_append_answer_key=self.query_one("#modal-append-key", Checkbox).value,
            download_images=self.query_one("#modal-download-img", Checkbox).value,
            bulk_files=self.query_one("#modal-bulk-files", Checkbox).value,
        )
        self.dismiss({
            "scope": scope,
            "scope_summary": scope_summary,
            "run_cfg": run_cfg,
            "preview_data": self.preview_data,
            "save_as_default": save_as_default,
        })


class BatchExportModal(ModalScreen[Optional[dict]]):
    """多课程批量队列导出设置弹窗。"""

    BINDINGS = [
        Binding("escape", "cancel_modal", "取消"),
        Binding("ctrl+s", "confirm_batch", "开始批量导出"),
    ]

    CSS = """
    BatchExportModal {
        align: center middle;
    }
    #batch-box {
        width: 84;
        max-width: 92%;
        height: auto;
        max-height: 92%;
        layout: vertical;
        border: thick $primary;
        background: $surface;
        padding: 1 2;
    }
    #batch-title {
        text-style: bold;
        color: $accent;
        margin-bottom: 1;
    }
    #batch-summary {
        border: round $panel;
        padding: 0 1;
        margin-bottom: 1;
    }
    #batch-formats {
        height: 9;
        border: round $panel;
        margin-top: 1;
    }
    #batch-buttons {
        margin-top: 1;
        height: auto;
        align-horizontal: right;
    }
    #batch-buttons Button {
        margin-left: 1;
    }
    """

    def __init__(self, courses: List[dict], cfg: AppConfig):
        super().__init__()
        self.courses = courses
        self.cfg = cfg

    def compose(self) -> ComposeResult:
        preview_names = "、".join(c["name"] for c in self.courses[:5])
        if len(self.courses) > 5:
            preview_names += f" 等 {len(self.courses)} 门"
        with Container(id="batch-box"):
            yield Static(f"批量队列导出 · 已选 {len(self.courses)} 门课程", id="batch-title")
            yield Static(f"队列课程：{preview_names}\n说明：将按顺序逐门导出全部自测题库。", id="batch-summary")
            yield Label("导出格式（已预填全局配置）")
            yield SelectionList(
                *[(label, val, val in self.cfg.export_formats) for label, val in FORMAT_LABELS],
                id="batch-formats",
            )
            yield Checkbox("同时生成无答案刷题版", value=self.cfg.export_no_answer_edition, id="batch-no-answer")
            yield Checkbox("无答案版文末附参考答案速查表", value=self.cfg.no_answer_append_answer_key, id="batch-append-key")
            yield Checkbox("下载图片到本地并内嵌文档", value=self.cfg.download_images, id="batch-download-img")
            yield Checkbox("按分组拆分文件", value=self.cfg.bulk_files, id="batch-bulk-files")
            yield Checkbox("将以上设置保存为默认配置", value=False, id="batch-save-default")
            with Horizontal(id="batch-buttons"):
                yield Button("取消 (Esc)", id="btn-batch-cancel")
                yield Button("开始批量导出 (Ctrl+S)", variant="primary", id="btn-batch-start")

    @on(Button.Pressed, "#btn-batch-cancel")
    def action_cancel_modal(self) -> None:
        self.dismiss(None)

    def action_confirm_batch(self) -> None:
        self._confirm_batch()

    @on(Button.Pressed, "#btn-batch-start")
    def _confirm_batch(self) -> None:
        formats = list(self.query_one("#batch-formats", SelectionList).selected)
        if not formats:
            self.app.notify("请至少选择一种导出格式", severity="warning")
            return
        run_cfg = replace(
            self.cfg,
            export_formats=formats,
            export_no_answer_edition=self.query_one("#batch-no-answer", Checkbox).value,
            no_answer_append_answer_key=self.query_one("#batch-append-key", Checkbox).value,
            download_images=self.query_one("#batch-download-img", Checkbox).value,
            bulk_files=self.query_one("#batch-bulk-files", Checkbox).value,
        )
        self.dismiss({
            "run_cfg": run_cfg,
            "save_as_default": self.query_one("#batch-save-default", Checkbox).value,
        })


class JsonConvertModal(ModalScreen[Optional[dict]]):
    """本地 JSON 离线二次转换弹窗。"""

    BINDINGS = [
        Binding("escape", "cancel_modal", "取消"),
        Binding("ctrl+s", "confirm_convert", "开始离线转换"),
    ]

    CSS = """
    JsonConvertModal {
        align: center middle;
    }
    #json-box {
        width: 84;
        max-width: 92%;
        height: auto;
        max-height: 92%;
        layout: vertical;
        border: thick $primary;
        background: $surface;
        padding: 1 2;
    }
    #json-title {
        text-style: bold;
        color: $accent;
        margin-bottom: 1;
    }
    #json-tip {
        color: $text-muted;
        margin-bottom: 1;
    }
    #json-formats {
        height: 9;
        border: round $panel;
        margin-top: 1;
    }
    .json-row {
        height: auto;
        margin-top: 1;
        align-vertical: middle;
    }
    .json-label {
        width: 22;
    }
    .json-input {
        width: 1fr;
    }
    #json-buttons {
        margin-top: 1;
        height: auto;
        align-horizontal: right;
    }
    #json-buttons Button {
        margin-left: 1;
    }
    """

    def __init__(
        self,
        cfg: AppConfig,
        initial_json_path: str = "",
        initial_course_name: str = "",
        initial_course_id: str = "local",
    ):
        super().__init__()
        self.cfg = cfg
        self.initial_json_path = initial_json_path
        self.initial_course_name = initial_course_name
        self.initial_course_id = initial_course_id or "local"

    def compose(self) -> ComposeResult:
        with Container(id="json-box"):
            yield Static("从本地 JSON 离线二次转换", id="json-title")
            yield Static("无需登录或联网，自动复用 JSON 同级 images/ 目录中的本地图片。", id="json-tip")
            with VerticalScroll():
                with Horizontal(classes="json-row"):
                    yield Label("JSON 文件路径", classes="json-label")
                    yield Input(value=self.initial_json_path, placeholder="例如 out/计算机网络/计算机网络.json", id="json-path-input", classes="json-input")
                with Horizontal(classes="json-row"):
                    yield Label("导出课程名称", classes="json-label")
                    yield Input(value=self.initial_course_name, placeholder="留空默认使用 JSON 文件名", id="json-name-input", classes="json-input")
                yield Label("目标导出格式")
                yield SelectionList(
                    *[(label, val, val in self.cfg.export_formats) for label, val in FORMAT_LABELS],
                    id="json-formats",
                )
                yield Checkbox("同时生成无答案刷题版", value=self.cfg.export_no_answer_edition, id="json-no-answer")
                yield Checkbox("无答案版文末附参考答案速查表", value=self.cfg.no_answer_append_answer_key, id="json-append-key")
                yield Checkbox("复用本地 images/ 图片内嵌到文档", value=self.cfg.download_images, id="json-use-img")
                yield Checkbox("按分组拆分文件 (bulk_files)", value=self.cfg.bulk_files, id="json-bulk-files")
                with Horizontal(classes="json-row"):
                    yield Label("拆分依据", classes="json-label")
                    yield Select(
                        [("按章节 (chapter)", "chapter"), ("按题型 (type)", "type")],
                        value=self.cfg.bulk_split_by,
                        id="json-split-by",
                    )
            with Horizontal(id="json-buttons"):
                yield Button("取消 (Esc)", id="btn-json-cancel")
                yield Button("开始离线转换 (Ctrl+S)", variant="primary", id="btn-json-start")

    @on(Button.Pressed, "#btn-json-cancel")
    def action_cancel_modal(self) -> None:
        self.dismiss(None)

    def action_confirm_convert(self) -> None:
        self._confirm_convert()

    @on(Button.Pressed, "#btn-json-start")
    def _confirm_convert(self) -> None:
        json_path = self.query_one("#json-path-input", Input).value.strip().strip('"').strip("'")
        if not json_path:
            self.app.notify("请输入 JSON 文件路径", severity="warning")
            return
        if not os.path.isfile(json_path):
            self.app.notify(f"JSON 文件不存在: {json_path}", severity="error")
            return
        formats = list(self.query_one("#json-formats", SelectionList).selected)
        if not formats:
            self.app.notify("请至少选择一种目标导出格式", severity="warning")
            return
        course_name = self.query_one("#json-name-input", Input).value.strip()
        run_cfg = replace(
            self.cfg,
            export_formats=formats,
            export_no_answer_edition=self.query_one("#json-no-answer", Checkbox).value,
            no_answer_append_answer_key=self.query_one("#json-append-key", Checkbox).value,
            download_images=self.query_one("#json-use-img", Checkbox).value,
            bulk_files=self.query_one("#json-bulk-files", Checkbox).value,
            bulk_split_by=str(self.query_one("#json-split-by", Select).value),
        )
        self.dismiss({
            "json_path": json_path,
            "course_name": course_name or None,
            "course_id": self.initial_course_id,
            "run_cfg": run_cfg,
        })
