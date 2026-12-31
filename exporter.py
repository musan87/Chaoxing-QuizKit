from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Callable, Dict, List, Optional
from xml.sax.saxutils import escape as xml_escape

import requests
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from PIL import Image as PILImage
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Image as RLImage,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
)
from requests.adapters import HTTPAdapter

from config import AppConfig
from chaoxing_client import ExportCancelledError, normalize_image_url, sanitize_filename
from exporters_extra import write_anki_tsv_file, write_html_quiz_file, write_xlsx_file

LogCallback = Optional[Callable[[str], None]]
ProgressCallback = Optional[Callable[[int, int, str], None]]

DEFAULT_CJK_FONT_CANDIDATES = [
    r'C:\Windows\Fonts\msyh.ttc',
    r'C:\Windows\Fonts\Deng.ttf',
    r'C:\Windows\Fonts\simhei.ttf',
    r'C:\Windows\Fonts\simsun.ttc',
    r'C:\Windows\Fonts\simkai.ttf',
    '/System/Library/Fonts/PingFang.ttc',
    '/System/Library/Fonts/STHeiti Medium.ttc',
    '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
    '/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc',
    '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
    '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc',
]

_XML_CTRL_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')


def _clean_xml_text(text: str) -> str:
    if not text:
        return ''
    return _XML_CTRL_RE.sub('', str(text))


def _log(log_cb: LogCallback, msg: str) -> None:
    if log_cb:
        log_cb(msg)


def _collect_image_urls(questions: List[dict]) -> List[str]:
    urls: List[str] = []
    seen = set()
    for q in questions:
        for u in q.get('question_images') or []:
            if u and normalize_image_url(u) and u not in seen:
                seen.add(u)
                urls.append(u)
        for opt_imgs in q.get('option_images') or []:
            for u in opt_imgs or []:
                if u and normalize_image_url(u) and u not in seen:
                    seen.add(u)
                    urls.append(u)
        for u in q.get('answer_images') or []:
            if u and normalize_image_url(u) and u not in seen:
                seen.add(u)
                urls.append(u)
        for u in q.get('analysis_images') or []:
            if u and normalize_image_url(u) and u not in seen:
                seen.add(u)
                urls.append(u)
    return urls


def _clone_image_session(source: requests.Session) -> requests.Session:
    sess = requests.Session()
    adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
    sess.mount('https://', adapter)
    sess.mount('http://', adapter)
    sess.cookies.update(source.cookies)
    sess.proxies = dict(getattr(source, 'proxies', {}) or {})
    return sess


def download_images_for_questions(
    questions: List[dict],
    images_dir: str,
    session,
    max_width_px: int = 1200,
    timeout: int = 20,
    max_workers: int = 6,
    max_retries: int = 2,
    progress_cb: ProgressCallback = None,
    log_cb: LogCallback = None,
    stop_event: Optional[threading.Event] = None,
) -> Dict[str, str]:
    """并发下载题库中引用的图片到本地 images_dir，支持缓存复用、失败重试与进度回调。"""
    urls = _collect_image_urls(questions)
    if not urls:
        return {}

    os.makedirs(images_dir, exist_ok=True)
    url_map: Dict[str, str] = {}
    pending: List[tuple[int, str, str, str]] = []
    total = len(urls)

    for idx, url in enumerate(urls, 1):
        digest = hashlib.md5(url.encode('utf8')).hexdigest()
        existing_png = os.path.join(images_dir, f'{digest}.png')
        existing_jpg = os.path.join(images_dir, f'{digest}.jpg')
        if os.path.exists(existing_png):
            url_map[url] = existing_png
        elif os.path.exists(existing_jpg):
            url_map[url] = existing_jpg
        else:
            pending.append((idx, url, existing_png, existing_jpg))

    done = len(url_map)
    if progress_cb and total > 0:
        progress_cb(done, total, f'图片本地化准备中 ({done}/{total})...')
    if not pending:
        _log(log_cb, f'图片均已本地缓存：共 {len(url_map)}/{total} 张')
        return url_map

    _log(log_cb, f'检测到 {total} 张题目图片（已缓存 {done} 张，待下载 {len(pending)} 张），正在下载到 {images_dir} ...')

    is_real_session = isinstance(session, requests.Session)
    workers = max(1, min(int(max_workers or 1), len(pending)))
    attempts = max(1, int(max_retries or 1))
    tls = threading.local()
    created_sessions: List[requests.Session] = []
    sess_lock = threading.Lock()
    state_lock = threading.Lock()
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Referer': 'https://mooc1.chaoxing.com/',
    }

    def _get_sess():
        if not is_real_session:
            return session
        s = getattr(tls, 'session', None)
        if s is None:
            s = _clone_image_session(session)
            tls.session = s
            with sess_lock:
                created_sessions.append(s)
        return s

    def _download_one(task: tuple[int, str, str, str]) -> tuple[str, Optional[str], Optional[str], int]:
        idx, url, existing_png, existing_jpg = task
        if stop_event and stop_event.is_set():
            raise ExportCancelledError('用户已停止导出任务')
        fetch_url = normalize_image_url(url)
        if not fetch_url:
            return url, None, '无效图片地址', idx

        last_exc: Optional[Exception] = None
        sess = _get_sess()
        for attempt in range(1, attempts + 1):
            if stop_event and stop_event.is_set():
                raise ExportCancelledError('用户已停止导出任务')
            tmp_path = ''
            try:
                resp = sess.get(fetch_url, headers=headers, timeout=timeout)
                resp.raise_for_status()
                img = PILImage.open(io.BytesIO(resp.content))
                img.load()

                if max_width_px and max_width_px > 0 and img.width > max_width_px:
                    new_h = max(1, int(img.height * (max_width_px / img.width)))
                    img = img.resize((max_width_px, new_h), PILImage.Resampling.LANCZOS)

                has_alpha = img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info)
                if has_alpha:
                    out_path = existing_png
                    if img.mode != 'RGBA':
                        img = img.convert('RGBA')
                    tmp_path = f'{out_path}.{threading.get_ident()}.tmp'
                    img.save(tmp_path, format='PNG', optimize=True)
                else:
                    out_path = existing_jpg
                    if img.mode != 'RGB':
                        img = img.convert('RGB')
                    tmp_path = f'{out_path}.{threading.get_ident()}.tmp'
                    img.save(tmp_path, format='JPEG', quality=92)
                os.replace(tmp_path, out_path)
                return url, out_path, None, idx
            except Exception as exc:
                last_exc = exc
                if tmp_path and os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass
                if attempt < attempts:
                    if stop_event and stop_event.is_set():
                        raise ExportCancelledError('用户已停止导出任务')
                    time.sleep(0.5)

        return url, None, str(last_exc), idx

    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_download_one, task) for task in pending]
            for fut in as_completed(futures):
                url, out_path, err, idx = fut.result()
                if out_path:
                    with state_lock:
                        url_map[url] = out_path
                elif err:
                    _log(log_cb, f'图片下载失败 ({idx}/{total}): {url} -> {err}')
                with state_lock:
                    done += 1
                    cur_done = done
                if progress_cb:
                    progress_cb(cur_done, total, f'正在下载图片 ({cur_done}/{total})...')
    finally:
        for s in created_sessions:
            try:
                s.close()
            except Exception:
                pass

    _log(log_cb, f'图片本地化完成：成功 {len(url_map)}/{total} 张')
    return url_map


def _image_ref_text(url: str, image_map: Dict[str, str], base_dir: str) -> str:
    local = image_map.get(url)
    if local and os.path.exists(local):
        rel = os.path.relpath(local, base_dir).replace('\\', '/')
        return rel
    return url


def _format_answer_text(q: dict) -> str:
    ans = (q.get('answer') or '').strip()
    if ans:
        return ans
    if q.get('answer_images'):
        return '(见下方图片)'
    return '(题库未提供参考答案)'


def _format_answer_key_lines(questions: List[dict]) -> List[str]:
    """将参考答案排版为紧凑速查表（短答案每行最多 5 题，长答案单独成行）。"""
    lines: List[str] = []
    short_buf: List[str] = []
    for idx, q in enumerate(questions, 1):
        ans = _format_answer_text(q).replace('\n', ' / ').strip()
        if len(ans) <= 8:
            short_buf.append(f'{idx}. {ans}')
            if len(short_buf) >= 5:
                lines.append('    '.join(short_buf))
                short_buf = []
        else:
            if short_buf:
                lines.append('    '.join(short_buf))
                short_buf = []
            lines.append(f'{idx}. {ans}')
    if short_buf:
        lines.append('    '.join(short_buf))
    return lines


def _render_txt_content(
    questions: List[dict],
    cfg: AppConfig,
    image_map: Dict[str, str],
    base_dir: str,
    hide_answer: bool = False,
) -> str:
    lines: List[str] = []
    for idx, q in enumerate(questions, 1):
        q_type = q.get('type', '')
        header = f'{idx}.'
        if q_type:
            header += f' [{q_type}]'
        if cfg.include_chapter_tag and q.get('chapter'):
            header += f" ({q['chapter']})"
        lines.append(header)

        q_text = q.get('question', '')
        if q_text:
            lines.append(q_text)
        for img_u in q.get('question_images') or []:
            lines.append(f"[图片: {_image_ref_text(img_u, image_map, base_dir)}]")

        opt_imgs_list = q.get('option_images') or []
        for o_idx, opt in enumerate(q.get('options') or []):
            lines.append(f'  {opt}')
            if o_idx < len(opt_imgs_list):
                for img_u in opt_imgs_list[o_idx] or []:
                    lines.append(f"  [图片: {_image_ref_text(img_u, image_map, base_dir)}]")

        if not hide_answer:
            lines.append(f'正确答案: {_format_answer_text(q)}')
            for img_u in q.get('answer_images') or []:
                lines.append(f"[答案图片: {_image_ref_text(img_u, image_map, base_dir)}]")
            if cfg.include_analysis and q.get('analysis'):
                lines.append(f"信息: {q['analysis']}")
            if cfg.include_analysis:
                for img_u in q.get('analysis_images') or []:
                    lines.append(f"[解析图片: {_image_ref_text(img_u, image_map, base_dir)}]")
        else:
            lines.append('我的作答: __________')
        lines.append('')
    if hide_answer and cfg.no_answer_append_answer_key:
        lines.append('=' * 20 + ' 参考答案速查表 ' + '=' * 20)
        lines.extend(_format_answer_key_lines(questions))
        lines.append('')
    return '\n'.join(lines)


def _render_markdown_content(
    title: str,
    questions: List[dict],
    cfg: AppConfig,
    image_map: Dict[str, str],
    base_dir: str,
    hide_answer: bool = False,
) -> str:
    suffix = '（无答案刷题版）' if hide_answer else ''
    lines: List[str] = [f'# {title}{suffix}', '', f'> 共 {len(questions)} 道题', '']
    last_chap = None
    for idx, q in enumerate(questions, 1):
        chap = q.get('chapter') or ''
        if cfg.include_chapter_tag and chap and chap != last_chap:
            lines.append(f'## {chap}')
            lines.append('')
            last_chap = chap

        q_type = q.get('type', '')
        prefix = f'**{idx}.' + (f' [{q_type}]** ' if q_type else '** ')
        q_text = q.get('question', '').replace('\n', '  \n')
        lines.append(f'{prefix}{q_text}')
        lines.append('')

        for img_u in q.get('question_images') or []:
            ref = _image_ref_text(img_u, image_map, base_dir)
            lines.append(f'![题目图片]({ref})')
            lines.append('')

        opt_imgs_list = q.get('option_images') or []
        if q.get('options'):
            for o_idx, opt in enumerate(q.get('options') or []):
                lines.append(f'- {opt}')
                if o_idx < len(opt_imgs_list):
                    for img_u in opt_imgs_list[o_idx] or []:
                        ref = _image_ref_text(img_u, image_map, base_dir)
                        lines.append(f'  ![选项图片]({ref})')
            lines.append('')

        if not hide_answer:
            ans = _format_answer_text(q).replace('\n', '  \n')
            lines.append(f'> **正确答案**：{ans}')
            for img_u in q.get('answer_images') or []:
                ref = _image_ref_text(img_u, image_map, base_dir)
                lines.append(f'> ![答案图片]({ref})')
            if cfg.include_analysis and q.get('analysis'):
                ana = q['analysis'].replace('\n', ' ')
                lines.append(f'> *信息*：{ana}')
            if cfg.include_analysis:
                for img_u in q.get('analysis_images') or []:
                    ref = _image_ref_text(img_u, image_map, base_dir)
                    lines.append(f'> ![解析图片]({ref})')
            lines.append('')
        lines.append('---')
        lines.append('')
    if hide_answer and cfg.no_answer_append_answer_key:
        lines.append('## 参考答案速查表')
        lines.append('')
        for kline in _format_answer_key_lines(questions):
            lines.append(f'- {kline}')
        lines.append('')
    return '\n'.join(lines)


def _set_paragraph_shading(paragraph, fill_hex: str) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    shd = OxmlElement('w:shd')
    shd.set(qn('w:val'), 'clear')
    shd.set(qn('w:color'), 'auto')
    shd.set(qn('w:fill'), fill_hex)
    p_pr.append(shd)


def _add_docx_image_or_link(doc: Document, url: str, image_map: Dict[str, str], max_inches: float = 5.5):
    local = image_map.get(url)
    if local and os.path.exists(local):
        try:
            with PILImage.open(local) as im:
                w_px = im.width
            width_in = min(max_inches, max(1.2, w_px / 110.0))
            p = doc.add_paragraph()
            p.add_run().add_picture(local, width=Inches(width_in))
            return
        except Exception:
            pass
    p = doc.add_paragraph(_clean_xml_text(f'[图片链接: {url}]'))
    if p.runs:
        p.runs[0].font.color.rgb = RGBColor(0x55, 0x77, 0xAA)


def write_docx_file(
    path: str,
    title: str,
    questions: List[dict],
    cfg: AppConfig,
    image_map: Dict[str, str],
    hide_answer: bool = False,
) -> None:
    doc = Document()
    normal_style = doc.styles['Normal']
    normal_style.font.name = 'Calibri'
    normal_style.font.size = Pt(10.5)
    normal_style._element.rPr.rFonts.set(qn('w:eastAsia'), '微软雅黑')

    suffix = '（无答案刷题版）' if hide_answer else ''
    doc.add_heading(_clean_xml_text(f'{title}{suffix}'), level=1)
    doc.add_paragraph(f'共 {len(questions)} 道题')

    last_chap = None
    for idx, q in enumerate(questions, 1):
        chap = q.get('chapter') or ''
        if cfg.include_chapter_tag and chap and chap != last_chap:
            doc.add_heading(_clean_xml_text(chap), level=2)
            last_chap = chap

        q_type = q.get('type', '')
        p_q = doc.add_paragraph()
        p_q.paragraph_format.space_before = Pt(6)
        p_q.paragraph_format.space_after = Pt(2)
        p_q.paragraph_format.keep_with_next = True
        run_num = p_q.add_run(_clean_xml_text(f'{idx}. ' + (f'[{q_type}] ' if q_type else '')))
        run_num.bold = True
        p_q.add_run(_clean_xml_text(q.get('question', '')))

        for img_u in q.get('question_images') or []:
            _add_docx_image_or_link(doc, img_u, image_map)

        opt_imgs_list = q.get('option_images') or []
        for o_idx, opt in enumerate(q.get('options') or []):
            p_opt = doc.add_paragraph(_clean_xml_text(opt))
            p_opt.paragraph_format.left_indent = Inches(0.25)
            p_opt.paragraph_format.space_after = Pt(1)
            if o_idx < len(opt_imgs_list):
                for img_u in opt_imgs_list[o_idx] or []:
                    _add_docx_image_or_link(doc, img_u, image_map, max_inches=4.5)

        if not hide_answer:
            p_ans = doc.add_paragraph()
            p_ans.paragraph_format.space_before = Pt(2)
            p_ans.paragraph_format.space_after = Pt(2)
            _set_paragraph_shading(p_ans, 'EEF7F1')
            r_lbl = p_ans.add_run('正确答案: ')
            r_lbl.bold = True
            r_lbl.font.color.rgb = RGBColor(0x0B, 0x7A, 0x3E)
            r_val = p_ans.add_run(_clean_xml_text(_format_answer_text(q)))
            r_val.font.color.rgb = RGBColor(0x0B, 0x7A, 0x3E)

            for img_u in q.get('answer_images') or []:
                _add_docx_image_or_link(doc, img_u, image_map)

            if cfg.include_analysis and q.get('analysis'):
                p_ana = doc.add_paragraph(_clean_xml_text(f"信息: {q['analysis']}"))
                if p_ana.runs:
                    p_ana.runs[0].font.size = Pt(9.5)
                    p_ana.runs[0].font.color.rgb = RGBColor(0x66, 0x66, 0x66)
            if cfg.include_analysis:
                for img_u in q.get('analysis_images') or []:
                    _add_docx_image_or_link(doc, img_u, image_map)

    if hide_answer and cfg.no_answer_append_answer_key:
        doc.add_page_break()
        doc.add_heading('参考答案速查表', level=2)
        for kline in _format_answer_key_lines(questions):
            p_key = doc.add_paragraph(_clean_xml_text(kline))
            p_key.paragraph_format.space_after = Pt(2)

    doc.save(path)


_REGISTERED_PDF_FONTS: Dict[str, str] = {}


def _detect_fc_match_cjk_font() -> str:
    if not shutil.which('fc-match'):
        return ''
    try:
        res = subprocess.run(
            ['fc-match', '-f', '%{file}', ':lang=zh'],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode == 0:
            path = (res.stdout or '').strip().splitlines()[0].strip() if (res.stdout or '').strip() else ''
            if path and os.path.exists(path):
                return path
    except Exception:
        pass
    return ''


def _ensure_pdf_cjk_font(preferred_path: str = '') -> str:
    candidates = []
    if preferred_path and os.path.exists(preferred_path):
        candidates.append(preferred_path)
    candidates.extend(DEFAULT_CJK_FONT_CANDIDATES)
    fc_font = _detect_fc_match_cjk_font()
    if fc_font:
        candidates.append(fc_font)

    for path in candidates:
        if not os.path.exists(path):
            continue
        abs_path = os.path.abspath(path)
        if abs_path in _REGISTERED_PDF_FONTS:
            return _REGISTERED_PDF_FONTS[abs_path]
        try:
            font_name = f"QuizKit_CJK_{hashlib.md5(abs_path.encode('utf8')).hexdigest()[:8]}"
            if abs_path.lower().endswith('.ttc'):
                pdfmetrics.registerFont(TTFont(font_name, abs_path, subfontIndex=0))
            else:
                pdfmetrics.registerFont(TTFont(font_name, abs_path))
            _REGISTERED_PDF_FONTS[abs_path] = font_name
            return font_name
        except Exception:
            continue
    raise RuntimeError('未找到可用的系统中文字体文件（请在 config.yml 中指定 pdf_font_path）')


def _rl_safe_text(text: str) -> str:
    return xml_escape(_clean_xml_text(text)).replace('\n', '<br/>')


def _append_pdf_image_or_link(story: list, url: str, image_map: Dict[str, str], style_link: ParagraphStyle, max_w: float, max_h: float = 280):
    local = image_map.get(url)
    if local and os.path.exists(local):
        try:
            with PILImage.open(local) as im:
                iw, ih = im.size
            if iw > 0 and ih > 0:
                scale = min(max_w / iw, max_h / ih, 0.85)
                w_pt = max(24, iw * scale)
                h_pt = max(24, ih * scale)
                story.append(RLImage(local, width=w_pt, height=h_pt))
                story.append(Spacer(1, 3))
                return
        except Exception:
            pass
    story.append(Paragraph(f'[图片: {_rl_safe_text(url)}]', style_link))


class _QuizDocTemplate(SimpleDocTemplate):
    """支持章节书签目录的 PDF 文档模板。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._bookmark_seq = 0

    def afterFlowable(self, flowable):
        bm_title = getattr(flowable, '_quiz_bookmark_title', None)
        if bm_title:
            self._bookmark_seq += 1
            key = f'chap_{self._bookmark_seq}'
            self.canv.bookmarkPage(key)
            self.canv.addOutlineEntry(str(bm_title), key, level=0, closed=False)


def write_pdf_file(
    path: str,
    title: str,
    questions: List[dict],
    cfg: AppConfig,
    image_map: Dict[str, str],
    hide_answer: bool = False,
) -> None:
    font_name = _ensure_pdf_cjk_font(cfg.pdf_font_path)

    margin = 16 * mm
    usable_w = A4[0] - 2 * margin
    suffix = '（无答案刷题版）' if hide_answer else ''
    header_title = f'{title}{suffix}'
    if len(header_title) > 48:
        header_title = header_title[:45] + '...'

    def _draw_page_chrome(canvas, doc_obj):
        canvas.saveState()
        page_w, page_h = A4
        canvas.setFont(font_name, 8)
        canvas.setFillColor(HexColor('#6B7280'))
        canvas.drawString(margin, page_h - 10 * mm, header_title)
        canvas.setStrokeColor(HexColor('#E5E7EB'))
        canvas.setLineWidth(0.5)
        canvas.line(margin, page_h - 12 * mm, page_w - margin, page_h - 12 * mm)
        canvas.drawCentredString(page_w / 2.0, 9 * mm, f'第 {canvas.getPageNumber()} 页')
        canvas.restoreState()

    doc = _QuizDocTemplate(
        path,
        pagesize=A4,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=18 * mm,
        bottomMargin=16 * mm,
        title=title,
    )

    s_title = ParagraphStyle('QuizKitTitle', fontName=font_name, fontSize=16, leading=22, spaceAfter=8, wordWrap='CJK')
    s_chap = ParagraphStyle('QuizKitChap', fontName=font_name, fontSize=13, leading=18, spaceBefore=10, spaceAfter=6, textColor=HexColor('#1D4ED8'), wordWrap='CJK')
    s_q = ParagraphStyle('QuizKitQ', fontName=font_name, fontSize=10.5, leading=15, spaceBefore=6, spaceAfter=2, wordWrap='CJK')
    s_opt = ParagraphStyle('QuizKitOpt', fontName=font_name, fontSize=10, leading=14, leftIndent=14, spaceAfter=1, wordWrap='CJK')
    s_ans = ParagraphStyle('QuizKitAns', fontName=font_name, fontSize=10, leading=14, textColor=HexColor('#0B7A3E'), spaceAfter=2, wordWrap='CJK')
    s_ana = ParagraphStyle('QuizKitAna', fontName=font_name, fontSize=9, leading=13, textColor=HexColor('#666666'), spaceAfter=4, wordWrap='CJK')
    s_link = ParagraphStyle('QuizKitLink', fontName=font_name, fontSize=9, leading=13, textColor=HexColor('#3B82F6'), spaceAfter=2, wordWrap='CJK')

    story = [
        Paragraph(_rl_safe_text(f'{title}{suffix}'), s_title),
        Paragraph(_rl_safe_text(f'共 {len(questions)} 道题'), s_ana),
    ]

    last_chap = None
    for idx, q in enumerate(questions, 1):
        chap = q.get('chapter') or ''
        if cfg.include_chapter_tag and chap and chap != last_chap:
            p_chap = Paragraph(_rl_safe_text(chap), s_chap)
            p_chap._quiz_bookmark_title = chap
            story.append(p_chap)
            last_chap = chap

        q_block: list = []
        q_type = q.get('type', '')
        q_head = f'{idx}. ' + (f'[{q_type}] ' if q_type else '')
        q_block.append(Paragraph(_rl_safe_text(q_head + q.get('question', '')), s_q))

        for img_u in q.get('question_images') or []:
            _append_pdf_image_or_link(q_block, img_u, image_map, s_link, usable_w)

        opt_imgs_list = q.get('option_images') or []
        for o_idx, opt in enumerate(q.get('options') or []):
            q_block.append(Paragraph(_rl_safe_text(opt), s_opt))
            if o_idx < len(opt_imgs_list):
                for img_u in opt_imgs_list[o_idx] or []:
                    _append_pdf_image_or_link(q_block, img_u, image_map, s_link, usable_w - 20)

        if not hide_answer:
            ans = _format_answer_text(q)
            q_block.append(Paragraph(f'正确答案: {_rl_safe_text(ans)}', s_ans))
            for img_u in q.get('answer_images') or []:
                _append_pdf_image_or_link(q_block, img_u, image_map, s_link, usable_w)
            if cfg.include_analysis and q.get('analysis'):
                q_block.append(Paragraph(f"信息: {_rl_safe_text(q['analysis'])}", s_ana))
            if cfg.include_analysis:
                for img_u in q.get('analysis_images') or []:
                    _append_pdf_image_or_link(q_block, img_u, image_map, s_link, usable_w)
        q_block.append(Spacer(1, 4))

        if len(q_block) <= 12:
            story.append(KeepTogether(q_block))
        else:
            story.extend(q_block)

    if hide_answer and cfg.no_answer_append_answer_key:
        story.append(PageBreak())
        p_key_title = Paragraph(_rl_safe_text('参考答案速查表'), s_chap)
        p_key_title._quiz_bookmark_title = '参考答案速查表'
        story.append(p_key_title)
        for kline in _format_answer_key_lines(questions):
            story.append(Paragraph(_rl_safe_text(kline), s_opt))

    doc.build(story, onFirstPage=_draw_page_chrome, onLaterPages=_draw_page_chrome)


def _write_single_dataset(
    base_dir: str,
    stem: str,
    title: str,
    questions: List[dict],
    cfg: AppConfig,
    image_map: Dict[str, str],
    now_str: str,
) -> List[str]:
    generated: List[str] = []
    os.makedirs(base_dir, exist_ok=True)

    def _target_paths(ext: str, extra_tag: str = '') -> List[str]:
        primary_file = os.path.join(base_dir, f'{stem}{extra_tag}.{ext}')
        ts_file = os.path.join(base_dir, f'{stem}-{now_str}{extra_tag}.{ext}')
        if not cfg.allow_overwrite_files:
            return [ts_file]
        paths = [primary_file]
        if cfg.save_timestamp_backup and ts_file not in paths:
            paths.append(ts_file)
        return paths

    for fmt in cfg.export_formats:
        if fmt == 'json':
            payload = json.dumps(questions, indent=4, ensure_ascii=False)
            for p in _target_paths('json'):
                with open(p, 'w', encoding='utf8') as f:
                    f.write(payload)
                generated.append(p)

        elif fmt == 'txt':
            txt_ans = _render_txt_content(questions, cfg, image_map, base_dir, hide_answer=False)
            for p in _target_paths('txt'):
                with open(p, 'w', encoding='utf8') as f:
                    f.write(txt_ans)
                generated.append(p)
            if cfg.export_no_answer_edition:
                txt_no = _render_txt_content(questions, cfg, image_map, base_dir, hide_answer=True)
                for p in _target_paths('txt', '-无答案刷题版'):
                    with open(p, 'w', encoding='utf8') as f:
                        f.write(txt_no)
                    generated.append(p)

        elif fmt == 'md':
            md_ans = _render_markdown_content(title, questions, cfg, image_map, base_dir, hide_answer=False)
            for p in _target_paths('md'):
                with open(p, 'w', encoding='utf8') as f:
                    f.write(md_ans)
                generated.append(p)
            if cfg.export_no_answer_edition:
                md_no = _render_markdown_content(title, questions, cfg, image_map, base_dir, hide_answer=True)
                for p in _target_paths('md', '-无答案刷题版'):
                    with open(p, 'w', encoding='utf8') as f:
                        f.write(md_no)
                    generated.append(p)

        elif fmt == 'docx':
            for p in _target_paths('docx'):
                write_docx_file(p, title, questions, cfg, image_map, hide_answer=False)
                generated.append(p)
            if cfg.export_no_answer_edition:
                for p in _target_paths('docx', '-无答案刷题版'):
                    write_docx_file(p, title, questions, cfg, image_map, hide_answer=True)
                    generated.append(p)

        elif fmt == 'pdf':
            for p in _target_paths('pdf'):
                write_pdf_file(p, title, questions, cfg, image_map, hide_answer=False)
                generated.append(p)
            if cfg.export_no_answer_edition:
                for p in _target_paths('pdf', '-无答案刷题版'):
                    write_pdf_file(p, title, questions, cfg, image_map, hide_answer=True)
                    generated.append(p)

        elif fmt == 'html':
            for p in _target_paths('html'):
                write_html_quiz_file(p, title, questions, cfg, image_map)
                generated.append(p)

        elif fmt == 'xlsx':
            for p in _target_paths('xlsx'):
                write_xlsx_file(p, title, questions, cfg)
                generated.append(p)

        elif fmt == 'anki':
            for p in _target_paths('tsv', '-anki'):
                write_anki_tsv_file(p, title, questions, cfg)
                generated.append(p)

    return generated


def _resolve_course_output_dir(root_out: str, safe_name: str, course_id: str) -> tuple[str, str, bool]:
    """检测同名但不同 course_id 的输出目录冲突，冲突时自动追加课程 ID 后缀防覆盖。"""
    base_dir = os.path.join(root_out, safe_name)
    if not os.path.exists(base_dir):
        return base_dir, safe_name, False

    target_norm = os.path.normcase(os.path.abspath(base_dir))
    cur_cid = str(course_id or '').strip()
    for rec in load_history(root_out):
        rec_cid = str(rec.get('course_id') or '').strip()
        if not rec_cid or rec_cid == cur_cid:
            continue
        rec_dir = rec.get('output_dir')
        if not rec_dir:
            primary = rec.get('primary_path') or ''
            if primary:
                rec_dir = primary if os.path.isdir(primary) else os.path.dirname(primary)
        if rec_dir and os.path.normcase(os.path.abspath(rec_dir)) == target_norm:
            suffix = sanitize_filename(cur_cid, max_len=32)
            resolved_stem = f'{safe_name}_{suffix}'
            return os.path.join(root_out, resolved_stem), resolved_stem, True

    return base_dir, safe_name, False


def export_questions(
    course_id: str,
    course_name: str,
    questions: List[dict],
    cfg: AppConfig,
    session=None,
    scope_summary: str = '全部题目',
    log_cb: LogCallback = None,
    progress_cb: ProgressCallback = None,
    preloaded_image_map: Optional[Dict[str, str]] = None,
    stop_event: Optional[threading.Event] = None,
) -> dict:
    """根据配置将题目导出为多种格式并写入历史记录，返回导出摘要。"""
    if not questions:
        return {'files': [], 'output_dir': os.path.abspath(cfg.save_path), 'count': 0}

    safe_name = sanitize_filename(course_name)
    now_dt = datetime.now()
    now_str = now_dt.strftime('%Y-%m-%d_%H-%M-%S')

    root_out = cfg.save_path or 'out'
    os.makedirs(root_out, exist_ok=True)

    target_dir, resolved_stem, has_conflict = _resolve_course_output_dir(root_out, safe_name, str(course_id))
    if has_conflict:
        _log(log_cb, f'检测到同名课程目录冲突，已自动分目录保存以防覆盖 -> {target_dir}')
    os.makedirs(target_dir, exist_ok=True)

    image_map: Dict[str, str] = dict(preloaded_image_map or {})
    if cfg.download_images and session is not None:
        images_dir = os.path.join(target_dir, 'images')
        downloaded_map = download_images_for_questions(
            questions,
            images_dir=images_dir,
            session=session,
            max_width_px=cfg.image_max_width_px,
            timeout=cfg.request_timeout,
            max_workers=cfg.image_download_concurrency,
            max_retries=cfg.max_retries,
            progress_cb=progress_cb,
            log_cb=log_cb,
            stop_event=stop_event,
        )
        image_map.update(downloaded_map)

    generated_files: List[str] = []
    if not cfg.bulk_files:
        stem = resolved_stem
        generated_files.extend(
            _write_single_dataset(target_dir, stem, course_name, questions, cfg, image_map, now_str)
        )
    else:
        groups: OrderedDict[str, List[dict]] = OrderedDict()
        split_key = 'chapter' if cfg.bulk_split_by == 'chapter' else 'type'
        for q in questions:
            g_name = (q.get(split_key) or '未分类').strip() or '未分类'
            groups.setdefault(g_name, []).append(q)
        for idx, (g_name, g_questions) in enumerate(groups.items(), 1):
            safe_group = sanitize_filename(g_name)
            stem = f'{idx:02d}_{safe_group}'
            generated_files.extend(
                _write_single_dataset(target_dir, stem, f'{course_name} - {g_name}', g_questions, cfg, image_map, now_str)
            )

    abs_files = [os.path.abspath(p) for p in generated_files]
    primary_path = abs_files[0] if len(abs_files) == 1 else os.path.abspath(target_dir)

    record = {
        'time': now_dt.strftime('%Y-%m-%d %H:%M:%S'),
        'course_id': str(course_id),
        'course_name': course_name,
        'scope': scope_summary,
        'count': len(questions),
        'formats': list(cfg.export_formats),
        'bulk_files': bool(cfg.bulk_files),
        'output_dir': os.path.abspath(target_dir),
        'primary_path': primary_path,
        'files': abs_files,
    }
    append_history(root_out, record)
    _log(log_cb, f'所有格式导出完成，共生成 {len(abs_files)} 个文件 -> {primary_path}')

    return {
        'files': abs_files,
        'primary_path': primary_path,
        'output_dir': os.path.abspath(target_dir),
        'count': len(questions),
        'record': record,
    }


def load_questions_from_json(json_path: str) -> List[dict]:
    """读取并校验本地导出的题目 JSON 文件。"""
    if not json_path or not os.path.exists(json_path):
        raise FileNotFoundError(f'JSON 文件不存在: {json_path}')
    with open(json_path, 'r', encoding='utf8') as f:
        try:
            data = json.load(f)
        except json.JSONDecodeError as exc:
            raise ValueError(f'JSON 解析失败: {exc}') from exc
    if not isinstance(data, list) or not data or not all(isinstance(q, dict) for q in data):
        raise ValueError('JSON 内容必须是非空的题目对象列表')
    return data


def _discover_local_image_map(
    questions: List[dict],
    source_images_dir: str,
    target_images_dir: Optional[str] = None,
) -> Dict[str, str]:
    """从本地 images/ 目录按 URL MD5 恢复图片映射；若输出目录不同则复制到目标 images/。"""
    if not source_images_dir or not os.path.isdir(source_images_dir):
        return {}
    urls = _collect_image_urls(questions)
    if not urls:
        return {}

    same_dir = False
    if target_images_dir:
        same_dir = os.path.normcase(os.path.abspath(source_images_dir)) == os.path.normcase(os.path.abspath(target_images_dir))

    image_map: Dict[str, str] = {}
    for url in urls:
        digest = hashlib.md5(url.encode('utf8')).hexdigest()
        src_path = None
        for ext in ('png', 'jpg'):
            cand = os.path.join(source_images_dir, f'{digest}.{ext}')
            if os.path.exists(cand):
                src_path = cand
                break
        if not src_path:
            continue
        if target_images_dir and not same_dir:
            os.makedirs(target_images_dir, exist_ok=True)
            dst_path = os.path.join(target_images_dir, os.path.basename(src_path))
            if not os.path.exists(dst_path):
                shutil.copy2(src_path, dst_path)
            image_map[url] = dst_path
        else:
            image_map[url] = src_path
    return image_map


def convert_json_file(
    json_path: str,
    cfg: AppConfig,
    course_name: Optional[str] = None,
    course_id: str = 'local',
    log_cb: LogCallback = None,
    progress_cb: ProgressCallback = None,
) -> dict:
    """基于本地 JSON 文件离线二次转换为其他格式（零网络请求，自动复用同级 images/）。"""
    questions = load_questions_from_json(json_path)
    base_name = os.path.splitext(os.path.basename(json_path))[0]
    resolved_name = (course_name or base_name).strip() or base_name
    safe_name = sanitize_filename(resolved_name)
    root_out = cfg.save_path or 'out'
    target_dir, _, _ = _resolve_course_output_dir(root_out, safe_name, str(course_id))

    local_image_map: Dict[str, str] = {}
    if cfg.download_images:
        src_images_dir = os.path.join(os.path.dirname(os.path.abspath(json_path)), 'images')
        dst_images_dir = os.path.join(target_dir, 'images')
        local_image_map = _discover_local_image_map(questions, src_images_dir, dst_images_dir)
        if local_image_map:
            _log(log_cb, f'已离线复用本地图片 {len(local_image_map)} 张')

    if progress_cb:
        progress_cb(50, 100, f'正在将 {len(questions)} 道题离线转换...')
    res = export_questions(
        course_id=course_id,
        course_name=resolved_name,
        questions=questions,
        cfg=cfg,
        session=None,
        scope_summary=f'本地JSON转换 ({os.path.basename(json_path)})',
        log_cb=log_cb,
        progress_cb=progress_cb,
        preloaded_image_map=local_image_map,
    )
    if progress_cb:
        progress_cb(100, 100, f'离线转换完成，共 {len(questions)} 题')
    return res


def history_file_path(save_path: str) -> str:
    return os.path.join(save_path or 'out', 'history.json')


def load_history(save_path: str) -> List[dict]:
    path = history_file_path(save_path)
    if not os.path.exists(path):
        return []
    try:
        with open(path, 'r', encoding='utf8') as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_history(save_path: str, history: List[dict]) -> None:
    os.makedirs(save_path or 'out', exist_ok=True)
    path = history_file_path(save_path)
    tmp_path = path + '.tmp'
    with open(tmp_path, 'w', encoding='utf8') as f:
        json.dump(history[:200], f, indent=2, ensure_ascii=False)
    os.replace(tmp_path, path)


def append_history(save_path: str, record: dict) -> None:
    history = load_history(save_path)
    history.insert(0, record)
    save_history(save_path, history)


def delete_history_entry(save_path: str, index: int) -> bool:
    """仅删除 history.json 中的指定索引记录（不删除磁盘上的导出文件）。"""
    history = load_history(save_path)
    if 0 <= index < len(history):
        history.pop(index)
        save_history(save_path, history)
        return True
    return False


def clear_history(save_path: str) -> None:
    """仅清空 history.json 历史记录（不删除磁盘上的导出文件）。"""
    save_history(save_path, [])
