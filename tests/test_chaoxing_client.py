from __future__ import annotations

import threading
from unittest.mock import MagicMock

import pytest
from lxml.etree import HTML

from chaoxing_client import (
    ChaoxingClient,
    SessionExpiredError,
    extract_elem_content,
    normalize_difficulty_label,
    normalize_image_url,
    normalize_question_type,
    sanitize_filename,
)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ('a/b\\c:d*e?f"g<h>i|j', "a_b_c_d_e_f_g_h_i_j"),
        ("CON", "_CON"),
        ("nul", "_nul"),
        ("COM1", "_COM1"),
        ("   ...  ", "unknown_course"),
        ("x" * 120, "x" * 80),
    ],
)
def test_sanitize_filename(raw, expected):
    assert sanitize_filename(raw) == expected


def test_normalize_image_url_and_lazy_extract():
    assert normalize_image_url("javascript:void(0)") == ""
    assert normalize_image_url("data:image/gif;base64,R0lGODlh") == ""
    assert normalize_image_url("/images/filetypeimages/doc.png") == ""
    assert normalize_image_url("//p.ananas.chaoxing.com/a.png") == "https://p.ananas.chaoxing.com/a.png"
    assert normalize_image_url("images/q1.png") == "https://mooc1.chaoxing.com/images/q1.png"

    node = HTML(
        """
        <div>
          题干文本
          <img src="data:image/gif;base64,AAAA" data-original="//p.ananas.chaoxing.com/real1.png" />
          <img src="https://p.ananas.chaoxing.com/real1.png" />
          <img src="" data-src="/attach/real2.jpg" />
        </div>
        """
    )
    text, imgs = extract_elem_content(node)
    assert text == "题干文本"
    assert imgs == [
        "https://p.ananas.chaoxing.com/real1.png",
        "https://mooc1.chaoxing.com/attach/real2.jpg",
    ]


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("难易度：\n0.3-0.7 (中)", "中"),
        ("难易度：0.8-1.0（简单）", "易"),
        ("难易度：0.1-0.2 (困难)", "难"),
        ("简单", "易"),
        ("中等", "中"),
        ("困难", "难"),
        ("难易度：", ""),
        ("未知等级", ""),
        ("", ""),
    ],
)
def test_normalize_difficulty_label(raw, expected):
    assert normalize_difficulty_label(raw) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("(单选)", "单选题"),
        ("（多选题）", "多选题"),
        ("判断", "判断题"),
        ("填空 ", "填空题"),
        ("简答", "简答题"),
        ("论述", "论述题"),
        ("计算", "计算题"),
        ("名词解释", "名词解释"),
    ],
)
def test_normalize_question_type(raw, expected):
    assert normalize_question_type(raw) == expected


def test_parse_mooc2_paper_questions_with_analysis_images():
    html = """
    <html><body>
      <div class="questionLi" data="1001">
        <h3 class="mark_name">
          1. <span class="colorShallow">(单选题)</span>
          <span class="qtContent">
            如图所示电路，电压是多少？
            <img src="data:image/gif;base64,XXX" data-original="https://img.example.com/stem.png" />
          </span>
        </h3>
        <ul class="qtDetail">
          <li>A. 选项A <img src="https://img.example.com/opt_a.png" /></li>
          <li>B. 选项B</li>
        </ul>
        <div class="rightAnswerContent">A <img src="https://img.example.com/ans.png" /></div>
        <div class="qtAnalysis">详细解析见图：<img src="https://img.example.com/ana1.png" /></div>
        <div class="analysis">难易度：0.3-0.7 (中等)<img src="https://img.example.com/ana2.png" /></div>
      </div>
    </body></html>
    """
    client = ChaoxingClient()
    qs = client.parse_mooc2_paper_questions(html, chapter_name="第1章")
    assert len(qs) == 1
    q = qs[0]
    assert q["id"] == "1001"
    assert q["chapter"] == "第1章"
    assert q["type"] == "单选题"
    assert q["difficulty"] == "中"
    assert q["question_images"] == ["https://img.example.com/stem.png"]
    assert q["option_images"] == [["https://img.example.com/opt_a.png"], []]
    assert q["answer_images"] == ["https://img.example.com/ans.png"]
    assert q["analysis_images"] == [
        "https://img.example.com/ana1.png",
        "https://img.example.com/ana2.png",
    ]


def test_question_fingerprint_preserves_image_only_questions():
    q1 = {
        "id": "1",
        "type": "单选题",
        "question": "如图所示，下列说法正确的是",
        "question_images": ["https://img.example.com/a.png"],
        "options": ["A", "B"],
        "option_images": [[], []],
        "answer": "A",
        "answer_images": [],
    }
    q2 = {
        **q1,
        "id": "2",
        "question_images": ["https://img.example.com/b.png"],
    }
    assert ChaoxingClient._question_fingerprint(q1) != ChaoxingClient._question_fingerprint(q2)

    q_empty1 = {"id": "10", "type": "单选题", "question": "", "question_images": [], "options": [], "option_images": [], "answer": "A"}
    q_empty2 = {"id": "11", "type": "单选题", "question": "", "question_images": [], "options": [], "option_images": [], "answer": "A"}
    assert ChaoxingClient._question_fingerprint(q_empty1) != ChaoxingClient._question_fingerprint(q_empty2)


def test_find_created_test_in_list_no_blind_fallback():
    html = """
    <html><body>
      <ul>
        <li onclick="goTest('123', 999, 888, 'abc')">我的原有自测卷</li>
        <li onclick="goTest('123', 111, 222, 'abc')">tmp_dir_12345_1</li>
      </ul>
    </body></html>
    """
    client = ChaoxingClient()
    fake_resp = MagicMock()
    fake_resp.text = html
    fake_resp.raise_for_status.return_value = None
    client.get = MagicMock(return_value=fake_resp)

    assert client._find_created_test_in_list("123", "456", "789", "op", "en", "t", "tmp_dir_12345_1") == ("111", "222")
    assert client._find_created_test_in_list("123", "456", "789", "op", "en", "t", "tmp_missing_999") == (None, None)


def test_export_difficulty_fallback_and_dedup_behavior():
    client = ChaoxingClient()
    preview = {
        "total": 600,
        "chapters": [{"name": "第1章", "count": 600, "dirs": []}],
        "dirs": [{"chapter": "第1章", "name": "1.1", "dirs": [1], "count": 600}],
        "types": [{"name": "单选题", "type": 0, "typeId": 0, "count": 600}],
        "easy": [{"name": "中等", "easy": 1, "count": 550}, {"name": "困难", "easy": 2, "count": 50}],
        "tokens": ("op", "enc", "t"),
    }

    batch_qs = [
        {"id": "1", "type": "单选", "difficulty": "中", "question": "Q1", "options": ["A"], "answer": "A"},
        {"id": "2", "type": "单选题", "difficulty": "难", "question": "Q2", "options": ["B"], "answer": "B"},
        {"id": "1", "type": "单选题", "difficulty": "中", "question": "Q1_dup_id", "options": ["A"], "answer": "A"},
    ]
    calls = []
    logs = []

    def fake_fetch(*args, **kwargs):
        calls.append(kwargs.get("title"))
        return list(batch_qs)

    client.fetch_mooc2_selftest_batch = fake_fetch

    # 按超过 500 题的「中等」难度过滤，测试归一化匹配 + 截断警告 + 补充批次
    res = client.export_mooc2_selftest(
        course_id="100",
        class_id="200",
        cpi="300",
        course_name="测试课",
        scope={"mode": "easy", "easy": [{"name": "中等", "easy": 1, "count": 550}]},
        preview_data=preview,
        max_batch_size=500,
        deduplicate=True,
        include_unclassified_extra=True,
        log_cb=logs.append,
    )
    assert [q["id"] for q in res] == ["1"]
    assert any("超过单批上限" in msg for msg in logs)
    assert any("对账摘要" in msg for msg in logs)
    assert client.last_export_stats is not None
    assert client.last_export_stats["expected_count"] == 550
    assert client.last_export_stats["actual_count"] == 1
    assert len(client.last_export_stats["truncated_dirs"]) == 1
    assert len(calls) == 2


def test_export_short_circuits_extra_plans_when_total_reached():
    client = ChaoxingClient()
    preview = {
        "total": 2,
        "chapters": [{"name": "第1章", "count": 2, "dirs": []}],
        "dirs": [{"chapter": "第1章", "name": "1.1", "dirs": [1], "count": 2}],
        "types": [{"name": "单选题", "type": 0, "typeId": 0, "count": 2}],
        "easy": [{"name": "中等", "easy": 1, "count": 2}],
        "tokens": ("op", "enc", "t"),
    }
    calls = []

    def fake_fetch(*args, **kwargs):
        calls.append(kwargs.get("title"))
        return [
            {"id": "1", "type": "单选题", "difficulty": "中", "question": "Q1", "options": ["A"], "answer": "A"},
            {"id": "2", "type": "单选题", "difficulty": "中", "question": "Q2", "options": ["B"], "answer": "B"},
        ]

    client.fetch_mooc2_selftest_batch = fake_fetch
    res = client.export_mooc2_selftest(
        course_id="100",
        class_id="200",
        cpi="300",
        course_name="测试课",
        scope={"mode": "all"},
        preview_data=preview,
        include_unclassified_extra=True,
    )
    assert len(res) == 2
    assert len(calls) == 1
    assert client.last_export_stats == {
        "expected_count": 2,
        "actual_count": 2,
        "truncated_dirs": [],
        "failed_batches": [],
    }


def test_fetch_batch_only_cleans_tmp_titles():
    client = ChaoxingClient()
    client._delete_mooc2_selftest = MagicMock()
    client._find_created_test_in_list = MagicMock(return_value=("555", "666"))

    def fake_post(url, **kwargs):
        r = MagicMock()
        r.raise_for_status.return_value = None
        r.json.return_value = {"status": True, "taskId": "tk1"}
        return r

    def fake_get(url, **kwargs):
        r = MagicMock()
        r.raise_for_status.return_value = None
        if "status" in url:
            r.json.return_value = {"taskStatus": "ok"}
        else:
            r.text = "<html></html>"
        return r

    client.post = fake_post
    client.get = fake_get

    client.fetch_mooc2_selftest_batch(
        "1", "2", "3", "op", "en", "t",
        title="user_custom_title", select_type="0", question_num=1,
        poll_interval=0.5, auto_clean=True,
    )
    client._delete_mooc2_selftest.assert_not_called()

    client.fetch_mooc2_selftest_batch(
        "1", "2", "3", "op", "en", "t",
        title="tmp_dir_123_1", select_type="0", question_num=1,
        poll_interval=0.5, auto_clean=True,
    )
    client._delete_mooc2_selftest.assert_called_once_with("555", "2")


def test_session_expired_detection_and_login_exempt():
    client = ChaoxingClient()

    resp_401 = MagicMock(status_code=401, url="https://mooc1.chaoxing.com/x", text="")
    client.client.get = MagicMock(return_value=resp_401)
    with pytest.raises(SessionExpiredError):
        client.get("https://mooc1.chaoxing.com/x")

    resp_redir = MagicMock(status_code=200, url="https://passport2.chaoxing.com/login?refer=abc", text="")
    client.client.get = MagicMock(return_value=resp_redir)
    with pytest.raises(SessionExpiredError):
        client.get("https://mooc1.chaoxing.com/x")

    resp_html = MagicMock(status_code=200, url="https://mooc1.chaoxing.com/x", text='<form id="fanyalogin"></form>')
    client.client.get = MagicMock(return_value=resp_html)
    with pytest.raises(SessionExpiredError):
        client.get("https://mooc1.chaoxing.com/x")

    # login() 传入 check_session=False，不应被 401/登录页特征误拦截成 SessionExpiredError
    login_resp = MagicMock(status_code=200, url="https://passport2.chaoxing.com/login", text="")
    login_resp.raise_for_status.return_value = None
    login_resp.json.return_value = {"status": False, "msg2": "密码错误"}
    client.client.post = MagicMock(return_value=login_resp)
    with pytest.raises(RuntimeError, match="密码错误"):
        client.login("13800000000", "wrongpw")


def test_scan_courses_metrics_distinguishes_errors_cancel_and_session_expired():
    client = ChaoxingClient()
    courses = [
        {"course_id": "1", "class_id": "11", "cpi": "1", "name": "C1"},
        {"course_id": "2", "class_id": "22", "cpi": "1", "name": "C2"},
        {"course_id": "3", "class_id": "33", "cpi": "1", "name": "C3"},
    ]
    progress = []

    def fake_scan(item, session=None):
        if item["course_id"] == "1":
            return 35, "35 题"
        if item["course_id"] == "2":
            return 0, "0 题"
        raise RuntimeError("网络超时")

    client.scan_course_metric = fake_scan
    stats = client.scan_courses_metrics(courses, max_workers=2, progress_cb=lambda d, t, m: progress.append((d, t)))
    assert stats == {"total": 3, "scanned": 3, "has_qbank": 1, "failed": 1, "cancelled": False}
    assert courses[0]["qbank_count"] == 35
    assert courses[1]["qbank_label"] == "0 题"
    assert courses[2]["qbank_count"] is None
    assert courses[2]["qbank_label"] == "扫描失败"
    assert "网络超时" in courses[2]["scan_error"]
    assert len(progress) == 3

    # 取消扫描
    stop = threading.Event()
    stop.set()
    cancel_stats = client.scan_courses_metrics(courses, max_workers=2, stop_event=stop)
    assert cancel_stats["cancelled"] is True
    assert cancel_stats["scanned"] == 0

    # 会话过期必须向上抛出
    def expired_scan(item, session=None):
        raise SessionExpiredError("登录已过期")

    client.scan_course_metric = expired_scan
    with pytest.raises(SessionExpiredError):
        client.scan_courses_metrics(courses, max_workers=2)


def test_export_batch_error_tolerance_and_all_failed():
    client = ChaoxingClient()
    preview = {
        "total": 3,
        "chapters": [
            {"name": "第1章", "count": 1, "dirs": []},
            {"name": "第2章", "count": 1, "dirs": []},
            {"name": "第3章", "count": 1, "dirs": []},
        ],
        "dirs": [
            {"chapter": "第1章", "name": "1.1", "dirs": [1], "count": 1},
            {"chapter": "第2章", "name": "2.1", "dirs": [2], "count": 1},
            {"chapter": "第3章", "name": "3.1", "dirs": [3], "count": 1},
        ],
        "types": [],
        "easy": [],
        "tokens": ("op", "enc", "t"),
    }

    def fake_fetch(*args, **kwargs):
        chap = kwargs.get("chapter_name")
        if chap == "第2章":
            raise RuntimeError("第2章接口超时")
        return [{"id": chap, "chapter": chap, "type": "单选题", "question": chap, "options": ["A"], "answer": "A"}]

    client.fetch_mooc2_selftest_batch = fake_fetch
    res = client.export_mooc2_selftest(
        course_id="100",
        class_id="200",
        cpi="300",
        course_name="测试课",
        scope={"mode": "all"},
        preview_data=preview,
        include_unclassified_extra=False,
        continue_on_batch_error=True,
    )
    assert [q["id"] for q in res] == ["第1章", "第3章"]
    assert len(client.last_export_stats["failed_batches"]) == 1
    assert client.last_export_stats["failed_batches"][0]["label"] == "第2章"

    # 全部批次失败时应抛出 RuntimeError
    client.fetch_mooc2_selftest_batch = MagicMock(side_effect=RuntimeError("全部失败"))
    with pytest.raises(RuntimeError, match="所有抓取批次均失败"):
        client.export_mooc2_selftest(
            course_id="100",
            class_id="200",
            cpi="300",
            course_name="测试课",
            scope={"mode": "all"},
            preview_data=preview,
            include_unclassified_extra=False,
            continue_on_batch_error=True,
        )

    # SessionExpiredError 绝不能被批次容错吞掉
    client.fetch_mooc2_selftest_batch = MagicMock(side_effect=SessionExpiredError("会话过期"))
    with pytest.raises(SessionExpiredError):
        client.export_mooc2_selftest(
            course_id="100",
            class_id="200",
            cpi="300",
            course_name="测试课",
            scope={"mode": "all"},
            preview_data=preview,
            include_unclassified_extra=False,
            continue_on_batch_error=True,
        )
