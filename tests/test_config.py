from __future__ import annotations

import pytest

from config import (
    AppConfig,
    __version__,
    load_config,
    parse_and_validate_yaml,
    render_commented_yaml,
    save_config,
    validate_config_dict,
)


def test_version_constant():
    assert __version__ == "1.2.0"


def test_commented_yaml_roundtrip(tmp_path):
    cfg = AppConfig(
        theme="light",
        export_formats=["txt", "docx", "pdf", "html", "xlsx", "anki"],
        export_no_answer_edition=True,
        no_answer_append_answer_key=True,
        bulk_files=True,
        bulk_split_by="type",
        save_path="exports",
        allow_overwrite_files=False,
        save_timestamp_backup=True,
        auto_open_output=True,
        include_chapter_tag=False,
        include_analysis=False,
        deduplicate_questions=True,
        download_images=False,
        image_max_width_px=800,
        pdf_font_path="/tmp/font.ttf",
        default_range_mode="dirs",
        include_unclassified_extra=False,
        max_batch_size=300,
        request_timeout=30,
        poll_interval_sec=1.5,
        max_retries=3,
        scan_concurrency=8,
        image_download_concurrency=10,
        continue_on_batch_error=False,
        auto_clean_temp_tests=False,
        proxy="http://127.0.0.1:7890",
    )
    rendered = render_commented_yaml(cfg)
    assert "# ================= Chaoxing-QuizKit 配置文件 =================" in rendered
    parsed = parse_and_validate_yaml(rendered)
    assert parsed == cfg

    path = tmp_path / "custom.yml"
    save_config(cfg, str(path))
    loaded = load_config(str(path))
    assert loaded == cfg


def test_load_config_auto_creates_default(tmp_path):
    cfg_path = tmp_path / "sub" / "config.yml"
    assert not cfg_path.exists()
    loaded = load_config(str(cfg_path))
    assert cfg_path.exists()
    assert loaded == AppConfig()
    assert "Chaoxing-QuizKit" in cfg_path.read_text(encoding="utf8")


def test_validate_dedup_and_string_formats():
    cfg = validate_config_dict({"export_formats": "txt, md, txt"})
    assert cfg.export_formats == ["txt", "md"]


@pytest.mark.parametrize(
    "raw, err_match",
    [
        ({"theme": "solarized"}, "theme"),
        ({"export_formats": []}, "export_formats"),
        ({"export_formats": ["epub"]}, "epub"),
        ({"bulk_split_by": "difficulty"}, "bulk_split_by"),
        ({"default_range_mode": "random"}, "default_range_mode"),
        ({"max_batch_size": 0}, "不能小于 1"),
        ({"max_batch_size": 501}, "不能大于 500"),
        ({"max_batch_size": True}, "整数"),
        ({"download_images": "yes"}, "布尔值"),
        ({"poll_interval_sec": 0.1}, "不能小于 0.5"),
        ({"request_timeout": -1}, "不能小于 1"),
        ({"max_retries": 0}, "不能小于 1"),
        ({"image_max_width_px": -10}, "不能小于 0"),
        ({"scan_concurrency": 0}, "不能小于 1"),
        ({"scan_concurrency": 17}, "不能大于 16"),
        ({"scan_concurrency": True}, "整数"),
        ({"image_download_concurrency": 0}, "不能小于 1"),
        ({"image_download_concurrency": 17}, "不能大于 16"),
        ({"continue_on_batch_error": "true"}, "布尔值"),
        ({"no_answer_append_answer_key": "true"}, "布尔值"),
    ],
)
def test_validate_config_rejects_invalid_values(raw, err_match):
    with pytest.raises(ValueError, match=err_match):
        validate_config_dict(raw)


def test_validate_concurrency_boundaries():
    cfg = validate_config_dict({"scan_concurrency": 1, "image_download_concurrency": 16})
    assert cfg.scan_concurrency == 1
    assert cfg.image_download_concurrency == 16


def test_parse_yaml_syntax_and_root_errors():
    with pytest.raises(ValueError, match="YAML 语法错误"):
        parse_and_validate_yaml("export_formats: [txt, md\n")
    with pytest.raises(ValueError, match="映射"):
        parse_and_validate_yaml("- item1\n- item2\n")
    assert parse_and_validate_yaml("") == AppConfig()
