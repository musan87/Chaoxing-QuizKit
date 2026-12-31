from __future__ import annotations

import asyncio
import json
import os

from loguru import logger
from textual.widgets import Button, Checkbox, DataTable, Input, Select, TabbedContent, TextArea

from config import AppConfig, __version__, save_config
from exporter import append_history, load_history
from main import resolve_config_path, run_convert_cli
from tui_app import QuizKitApp, _sanitize_log_message, setup_file_logging


def test_resolve_config_path(tmp_path):
    app_dir = str(tmp_path / "app")
    cwd = str(tmp_path / "caller")

    assert resolve_config_path(None, app_dir, cwd=cwd) == os.path.join(app_dir, "config.yml")
    assert resolve_config_path("", app_dir, cwd=cwd) == os.path.join(app_dir, "config.yml")
    assert resolve_config_path("my/cfg.yml", app_dir, cwd=cwd) == os.path.abspath(
        os.path.join(cwd, "my/cfg.yml")
    )
    abs_path = os.path.abspath(str(tmp_path / "abs.yml"))
    assert resolve_config_path(abs_path, app_dir, cwd=cwd) == abs_path


def test_sanitize_log_message_and_file_logging(tmp_path):
    raw = "login phone=13812345678 password=mysecret Cookie: UID=123; sid=abc openc=xyz123&enc=tok456"
    sanitized = _sanitize_log_message(raw)
    assert "13812345678" not in sanitized
    assert "138****5678" in sanitized
    assert "mysecret" not in sanitized
    assert "sid=abc" not in sanitized
    assert "xyz123" not in sanitized
    assert "tok456" not in sanitized

    log_dir = tmp_path / "logs"
    setup_file_logging(str(log_dir))
    try:
        logger.info("user 13900001111 failed with {curly} and password=secret_pw")
        logger.complete()
    finally:
        logger.remove()

    log_text = (log_dir / "quizkit.log").read_text(encoding="utf8")
    assert "139****1111" in log_text
    assert "13900001111" not in log_text
    assert "secret_pw" not in log_text
    assert "{curly}" in log_text


def test_tui_smoke_filter_theme_and_invalid_yaml(tmp_path):
    cfg_path = tmp_path / "config.yml"
    save_config(AppConfig(theme="dark", save_path=str(tmp_path / "out")), str(cfg_path))
    courses = [
        {"course_id": "101", "class_id": "11", "cpi": "1", "name": "计算机网络", "qbank_count": 20, "qbank_label": "20 题"},
        {"course_id": "102", "class_id": "22", "cpi": "2", "name": "高等数学", "qbank_count": 0, "qbank_label": "0 题"},
    ]

    async def _run():
        app = QuizKitApp(config_path=str(cfg_path), initial_courses=courses, skip_login=True)
        async with app.run_test() as pilot:
            await pilot.pause()
            assert f"v{__version__}" in app.SUB_TITLE

            table = app.query_one("#courses-table", DataTable)
            assert table.row_count == 2

            search = app.query_one("#course-search", Input)
            search.value = "网络"
            await pilot.pause()
            assert table.row_count == 1

            await pilot.press("ctrl+t")
            await pilot.pause()
            assert app.cfg.theme == "light"
            assert "theme: light" in cfg_path.read_text(encoding="utf8")

            # 非法 YAML 校验失败不应覆盖已保存配置
            editor = app.query_one("#yaml-editor", TextArea)
            editor.load_text("theme: invalid_theme\n")
            app._on_yaml_save()
            await pilot.pause()
            assert app.cfg.theme == "light"
            assert "theme: light" in cfg_path.read_text(encoding="utf8")

    asyncio.run(_run())


def test_tui_multiselect_sort_cursor_history_and_json_convert(tmp_path):
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    sample_json = tmp_path / "sample.json"
    sample_json.write_text(
        json.dumps([{"id": "1", "chapter": "第1章", "type": "单选题", "question": "离线题", "options": ["A. 1"], "answer": "A"}], ensure_ascii=False),
        encoding="utf8",
    )
    append_history(
        str(out_dir),
        {"time": "2026-12-31 12:00:00", "course_id": "1", "course_name": "旧课1", "scope": "全部", "count": 5, "formats": ["txt"], "primary_path": str(sample_json), "files": [str(sample_json)]},
    )
    append_history(
        str(out_dir),
        {"time": "2026-12-31 12:05:00", "course_id": "2", "course_name": "旧课2", "scope": "全部", "count": 8, "formats": ["json"], "primary_path": str(sample_json), "files": [str(sample_json)]},
    )

    cfg_path = tmp_path / "config.yml"
    save_config(AppConfig(save_path=str(out_dir), default_range_mode="dirs", export_formats=["txt"]), str(cfg_path))
    courses = [
        {"course_id": "101", "class_id": "11", "cpi": "1", "name": "零题课", "qbank_count": 0, "qbank_label": "0 题"},
        {"course_id": "102", "class_id": "22", "cpi": "2", "name": "失败课", "qbank_count": None, "qbank_label": "扫描失败"},
        {"course_id": "103", "class_id": "33", "cpi": "3", "name": "大题库", "qbank_count": 120, "qbank_label": "120 题"},
    ]

    async def _run():
        app = QuizKitApp(config_path=str(cfg_path), initial_courses=courses, skip_login=True)
        async with app.run_test() as pilot:
            await pilot.pause()

            # 完整配置中 dirs 模式正确回显
            assert app.query_one("#full-range-mode", Select).value == "dirs"

            table = app.query_one("#courses-table", DataTable)
            # 移动光标到第 2 行（102|22），刷新后光标应保留在 102|22
            table.move_cursor(row=1)
            app._refresh_courses_table()
            await pilot.pause()
            rk, _ = table.coordinate_to_cell_key((table.cursor_row, 0))
            assert str(rk.value) == "102|22"

            # 勾选/全选/清空
            app._toggle_current_course_selection()
            assert "102|22" in app._selected_course_keys
            app._on_select_all_btn()
            assert len(app._selected_course_keys) == 3
            app._on_clear_selected_btn()
            assert len(app._selected_course_keys) == 0

            # 按题量降序：大题库置顶、零题课其次、失败课靠后
            app.query_one("#sort-by-count-check").value = True
            await pilot.pause()
            first_key, _ = table.coordinate_to_cell_key((0, 0))
            second_key, _ = table.coordinate_to_cell_key((1, 0))
            third_key, _ = table.coordinate_to_cell_key((2, 0))
            assert [str(first_key.value), str(second_key.value), str(third_key.value)] == [
                "103|33",
                "101|11",
                "102|22",
            ]

            # 历史删除与清空
            app.query_one("#main-tabs", TabbedContent).active = "tab-history"
            await pilot.pause()
            assert len(load_history(str(out_dir))) == 2
            app._on_hist_delete()
            await pilot.pause()
            assert len(load_history(str(out_dir))) == 1

            # 离线 JSON 转换弹窗预填与执行
            app._on_hist_convert_json()
            await pilot.pause()
            assert app.screen.query_one("#json-path-input", Input).value == str(sample_json)
            app.screen.query_one("#json-name-input", Input).value = "离线测试导出"
            app.screen.query_one("#btn-json-start", Button).press()
            await pilot.pause(0.5)
            for _ in range(20):
                if (out_dir / "离线测试导出" / "离线测试导出.txt").exists():
                    break
                await pilot.pause(0.1)
            assert (out_dir / "离线测试导出" / "离线测试导出.txt").exists()

            app._on_hist_clear()
            await pilot.pause()
            assert load_history(str(out_dir)) == []
            assert sample_json.exists()

    asyncio.run(_run())


def test_cli_convert_and_tui_v120_controls(tmp_path):
    sample_json = tmp_path / "net.json"
    sample_json.write_text(
        json.dumps(
            [{"id": "1", "chapter": "第1章", "type": "单选题", "question": "CLI 转换题", "options": ["A. 正确", "B. 错误"], "answer": "A"}],
            ensure_ascii=False,
        ),
        encoding="utf8",
    )
    out_dir = tmp_path / "cli_out"
    orig_cwd = os.getcwd()
    code = run_convert_cli([
        str(sample_json),
        "--formats", "html,xlsx,anki,txt",
        "--output", str(out_dir),
        "--no-answer",
        "--append-answer-key",
        "--no-images",
    ])
    assert code == 0
    assert os.getcwd() == orig_cwd
    course_dir = out_dir / "net"
    assert (course_dir / "net.html").exists()
    assert (course_dir / "net.xlsx").exists()
    assert (course_dir / "net-anki.tsv").exists()
    assert (course_dir / "net-无答案刷题版.txt").exists()
    assert "参考答案速查表" in (course_dir / "net-无答案刷题版.txt").read_text(encoding="utf8")

    cfg_path = tmp_path / "config.yml"
    save_config(
        AppConfig(
            save_path=str(out_dir),
            export_formats=["html", "xlsx", "anki"],
            no_answer_append_answer_key=True,
        ),
        str(cfg_path),
    )

    async def _run():
        app = QuizKitApp(config_path=str(cfg_path), initial_courses=[], skip_login=True)
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.query_one("#quick-append-key", Checkbox).value is True
            assert app.query_one("#full-append-key", Checkbox).value is True
            assert f"v{__version__}" in app.SUB_TITLE

    asyncio.run(_run())
