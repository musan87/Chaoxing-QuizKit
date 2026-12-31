from __future__ import annotations

import io
import json
import os
import zipfile
from unittest.mock import MagicMock
from xml.etree import ElementTree as ET

import pytest
from docx import Document
from PIL import Image as PILImage

from config import AppConfig
from exporter import (
    _ensure_pdf_cjk_font,
    clear_history,
    convert_json_file,
    delete_history_entry,
    download_images_for_questions,
    export_questions,
    load_history,
)


def _make_png_bytes() -> bytes:
    buf = io.BytesIO()
    PILImage.new("RGB", (60, 40), color=(40, 120, 200)).save(buf, format="PNG")
    return buf.getvalue()


def _make_fake_session():
    png = _make_png_bytes()
    sess = MagicMock()

    def fake_get(url, headers=None, timeout=20):
        resp = MagicMock()
        resp.content = png
        resp.raise_for_status.return_value = None
        return resp

    sess.get.side_effect = fake_get
    return sess


def _sample_questions():
    return [
        {
            "id": "1",
            "chapter": "第1章",
            "type": "单选题",
            "difficulty": "中",
            "question": "带\x00控制字符的题干",
            "question_images": ["https://img.example.com/q1.png"],
            "options": ["A. 选项一", "B. 选项二"],
            "option_images": [["https://img.example.com/o1.png"], []],
            "answer": "A",
            "answer_images": ["https://img.example.com/a1.png"],
            "analysis": "解析内容\x08说明",
            "analysis_images": ["https://img.example.com/ana1.png"],
        },
        {
            "id": "2",
            "chapter": "第2章",
            "type": "判断题",
            "difficulty": "易",
            "question": "第二章判断题",
            "question_images": [],
            "options": [],
            "option_images": [],
            "answer": "对",
            "answer_images": [],
            "analysis": "第二题解析",
            "analysis_images": [],
        },
    ]


def test_export_all_formats_with_analysis_images_and_no_answer(tmp_path):
    has_font = True
    try:
        _ensure_pdf_cjk_font()
    except RuntimeError:
        has_font = False

    formats = ["txt", "md", "docx", "json"] + (["pdf"] if has_font else [])
    cfg = AppConfig(
        save_path=str(tmp_path / "out"),
        export_formats=formats,
        export_no_answer_edition=True,
        download_images=True,
        include_analysis=True,
    )
    summary = export_questions(
        course_id="1001",
        course_name="高等数学",
        questions=_sample_questions(),
        cfg=cfg,
        session=_make_fake_session(),
    )
    assert summary["count"] == 2
    out_dir = summary["output_dir"]
    images_dir = os.path.join(out_dir, "images")
    assert len(os.listdir(images_dir)) == 4

    txt_ans = (tmp_path / "out" / "高等数学" / "高等数学.txt").read_text(encoding="utf8")
    txt_no = (tmp_path / "out" / "高等数学" / "高等数学-无答案刷题版.txt").read_text(encoding="utf8")
    assert "[解析图片:" in txt_ans
    assert "[解析图片:" not in txt_no
    assert "正确答案:" not in txt_no

    md_ans = (tmp_path / "out" / "高等数学" / "高等数学.md").read_text(encoding="utf8")
    md_no = (tmp_path / "out" / "高等数学" / "高等数学-无答案刷题版.md").read_text(encoding="utf8")
    assert "![解析图片]" in md_ans
    assert "![解析图片]" not in md_no

    docx_ans_path = tmp_path / "out" / "高等数学" / "高等数学.docx"
    docx_no_path = tmp_path / "out" / "高等数学" / "高等数学-无答案刷题版.docx"
    doc_ans = Document(str(docx_ans_path))
    doc_no = Document(str(docx_no_path))
    assert len(doc_ans.inline_shapes) == 4
    assert len(doc_no.inline_shapes) == 2

    json_data = json.loads((tmp_path / "out" / "高等数学" / "高等数学.json").read_text(encoding="utf8"))
    assert json_data[0]["analysis_images"] == ["https://img.example.com/ana1.png"]

    if has_font:
        pdf_ans = tmp_path / "out" / "高等数学" / "高等数学.pdf"
        assert pdf_ans.exists() and pdf_ans.stat().st_size > 1000
    else:
        pytest.skip("当前环境无可用中文字体，已跳过 PDF 断言")

    history = load_history(str(tmp_path / "out"))
    assert len(history) == 1
    assert history[0]["course_id"] == "1001"
    assert history[0]["output_dir"] == os.path.abspath(out_dir)


@pytest.mark.parametrize("split_by, expected_names", [
    ("chapter", ["01_第1章.txt", "02_第2章.txt"]),
    ("type", ["01_单选题.txt", "02_判断题.txt"]),
])
def test_export_bulk_split(tmp_path, split_by, expected_names):
    cfg = AppConfig(
        save_path=str(tmp_path / "out"),
        export_formats=["txt"],
        bulk_files=True,
        bulk_split_by=split_by,
        download_images=False,
    )
    summary = export_questions(
        course_id="1001",
        course_name="计网",
        questions=_sample_questions(),
        cfg=cfg,
    )
    basenames = sorted(os.path.basename(p) for p in summary["files"])
    assert basenames == expected_names


def test_same_name_courses_different_ids_do_not_overwrite(tmp_path):
    cfg = AppConfig(
        save_path=str(tmp_path / "out"),
        export_formats=["txt"],
        download_images=False,
    )
    res1 = export_questions("1001", "大学英语", _sample_questions(), cfg)
    res1_again = export_questions("1001", "大学英语", _sample_questions(), cfg)
    res2 = export_questions("2002", "大学英语", _sample_questions(), cfg)

    assert res1["output_dir"] == res1_again["output_dir"]
    assert os.path.basename(res1["output_dir"]) == "大学英语"
    assert res2["output_dir"] != res1["output_dir"]
    assert os.path.basename(res2["output_dir"]) == "大学英语_2002"
    assert os.path.exists(res1["files"][0])
    assert os.path.exists(res2["files"][0])


def test_download_images_concurrent_retry_and_cache(tmp_path):
    png = _make_png_bytes()
    attempts = {}

    def fake_get(url, headers=None, timeout=20):
        attempts[url] = attempts.get(url, 0) + 1
        if url.endswith("flaky.png") and attempts[url] == 1:
            raise RuntimeError("transient error")
        resp = MagicMock()
        resp.content = png
        resp.raise_for_status.return_value = None
        return resp

    sess = MagicMock()
    sess.get.side_effect = fake_get
    qs = [
        {"question_images": ["https://img.example.com/ok.png", "https://img.example.com/flaky.png"]},
    ]
    prog_events = []
    images_dir = str(tmp_path / "images")
    mapping = download_images_for_questions(
        qs,
        images_dir=images_dir,
        session=sess,
        max_workers=4,
        max_retries=2,
        progress_cb=lambda d, t, m: prog_events.append((d, t)),
    )
    assert len(mapping) == 2
    assert attempts["https://img.example.com/flaky.png"] == 2
    assert prog_events[-1] == (2, 2)

    # 二次调用应直接命中缓存，不再发起网络请求
    sess.get.reset_mock()
    cached = download_images_for_questions(qs, images_dir=images_dir, session=sess, max_workers=4)
    assert cached == mapping
    sess.get.assert_not_called()


def test_convert_json_file_offline_reuses_local_images(tmp_path):
    src_cfg = AppConfig(
        save_path=str(tmp_path / "src_out"),
        export_formats=["json"],
        download_images=True,
    )
    first = export_questions(
        course_id="3001",
        course_name="操作系统",
        questions=_sample_questions(),
        cfg=src_cfg,
        session=_make_fake_session(),
    )
    json_path = first["files"][0]

    dst_cfg = AppConfig(
        save_path=str(tmp_path / "dst_out"),
        export_formats=["txt", "md", "docx"],
        export_no_answer_edition=True,
        download_images=True,
    )
    conv = convert_json_file(json_path, dst_cfg, course_name="操作系统_离线", course_id="3001")
    assert conv["count"] == 2
    dst_images = os.path.join(conv["output_dir"], "images")
    assert len(os.listdir(dst_images)) == 4
    md_text = (tmp_path / "dst_out" / "操作系统_离线" / "操作系统_离线.md").read_text(encoding="utf8")
    assert "images/" in md_text
    assert "![解析图片](images/" in md_text
    doc_ans = Document(str(tmp_path / "dst_out" / "操作系统_离线" / "操作系统_离线.docx"))
    assert len(doc_ans.inline_shapes) == 4


def test_history_delete_and_clear_keep_files(tmp_path):
    cfg = AppConfig(
        save_path=str(tmp_path / "out"),
        export_formats=["txt"],
        download_images=False,
    )
    r1 = export_questions("1", "课程A", _sample_questions(), cfg)
    r2 = export_questions("2", "课程B", _sample_questions(), cfg)
    assert len(load_history(cfg.save_path)) == 2

    assert delete_history_entry(cfg.save_path, 0) is True
    hist = load_history(cfg.save_path)
    assert len(hist) == 1
    assert hist[0]["course_name"] == "课程A"
    assert os.path.exists(r1["files"][0])
    assert os.path.exists(r2["files"][0])

    clear_history(cfg.save_path)
    assert load_history(cfg.save_path) == []
    assert os.path.exists(r1["files"][0])


def test_export_html_xlsx_anki_and_script_escape(tmp_path):
    qs = [
        {
            "id": "q1",
            "chapter": "第1章",
            "type": "单选题",
            "difficulty": "中",
            "question": "HTML 中 </script><!-- test 控制\x00字符",
            "question_images": ["https://img.example.com/h1.png"],
            "options": ["A. 选项一", "B. 选项二"],
            "option_images": [[], []],
            "answer": "A",
            "answer_images": [],
            "analysis": "第一行\n第二行\t含制表符",
            "analysis_images": [],
        },
        {
            "id": "q2",
            "chapter": "第2章",
            "type": "判断题",
            "difficulty": "易",
            "question": "TCP 是面向连接的协议。",
            "question_images": [],
            "options": [],
            "option_images": [],
            "answer": "对",
            "answer_images": [],
            "analysis": "",
            "analysis_images": [],
        },
    ]
    cfg = AppConfig(
        save_path=str(tmp_path / "out"),
        export_formats=["html", "xlsx", "anki"],
        download_images=True,
        include_analysis=True,
    )
    summary = export_questions(
        course_id="5001",
        course_name="Web 技术",
        questions=qs,
        cfg=cfg,
        session=_make_fake_session(),
    )
    out_dir = tmp_path / "out" / "Web 技术"
    assert len(summary["files"]) == 3

    # 1. HTML 校验：base64 内嵌、</script> 转义、核心交互逻辑存在
    html_text = (out_dir / "Web 技术.html").read_text(encoding="utf8")
    assert "data:image/jpeg;base64," in html_text or "data:image/png;base64," in html_text
    assert "<\\/script>" in html_text
    assert "<\\!--" in html_text
    assert "刷题模式" in html_text and "背题模式" in html_text and "localStorage" in html_text

    # 2. XLSX 校验：合法 ZIP 与 sheet1.xml 内容
    xlsx_path = out_dir / "Web 技术.xlsx"
    assert zipfile.is_zipfile(str(xlsx_path))
    with zipfile.ZipFile(str(xlsx_path), "r") as zf:
        assert "xl/worksheets/sheet1.xml" in zf.namelist()
        sheet_root = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    all_texts = [el.text or "" for el in sheet_root.findall(".//s:t", ns)]
    assert "题干" in all_texts and "选项A" in all_texts and "正确答案" in all_texts
    assert "选项一" in all_texts
    assert "TCP 是面向连接的协议。" in all_texts

    # 3. Anki TSV 校验：标准头部 + 每题严格单行 3 列（2 个 tab）
    anki_lines = (out_dir / "Web 技术-anki.tsv").read_text(encoding="utf8").splitlines()
    assert anki_lines[:4] == [
        "#separator:tab",
        "#html:true",
        "#notetype:Basic",
        "#tags column:3",
    ]
    data_lines = anki_lines[4:]
    assert len(data_lines) == 2
    assert all(line.count("\t") == 2 for line in data_lines)
    assert "Web_技术 第1章 单选题 中" in data_lines[0]
    assert "第一行<br>第二行 含制表符" in data_lines[0]


def test_no_answer_edition_appends_answer_key_and_pdf_bookmarks(tmp_path):
    has_font = True
    try:
        _ensure_pdf_cjk_font()
    except RuntimeError:
        has_font = False

    formats = ["txt", "md", "docx"] + (["pdf"] if has_font else [])
    cfg = AppConfig(
        save_path=str(tmp_path / "out"),
        export_formats=formats,
        export_no_answer_edition=True,
        no_answer_append_answer_key=True,
        download_images=False,
    )
    export_questions("6001", "速查测试", _sample_questions(), cfg)
    out_dir = tmp_path / "out" / "速查测试"

    txt_no = (out_dir / "速查测试-无答案刷题版.txt").read_text(encoding="utf8")
    body, sep, key_part = txt_no.partition("参考答案速查表")
    assert sep == "参考答案速查表"
    assert "正确答案:" not in body
    assert "1. A" in key_part and "2. 对" in key_part

    md_no = (out_dir / "速查测试-无答案刷题版.md").read_text(encoding="utf8")
    assert "## 参考答案速查表" in md_no
    assert "> **正确答案**" not in md_no

    doc_no = Document(str(out_dir / "速查测试-无答案刷题版.docx"))
    doc_texts = "\n".join(p.text for p in doc_no.paragraphs)
    assert "参考答案速查表" in doc_texts
    assert "正确答案:" not in doc_texts

    if has_font:
        pdf_bytes = (out_dir / "速查测试-无答案刷题版.pdf").read_bytes()
        assert len(pdf_bytes) > 1000
        assert b"/Outlines" in pdf_bytes
    else:
        pytest.skip("当前环境无可用中文字体，已跳过 PDF 书签断言")
