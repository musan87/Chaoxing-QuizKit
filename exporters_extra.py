from __future__ import annotations

import base64
import hashlib
import html as html_lib
import json
import os
import re
import zipfile
from typing import Dict, List
from xml.sax.saxutils import escape as xml_escape

from config import AppConfig

_XML_CTRL_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
_OPT_PREFIX_RE = re.compile(r'^\s*[A-Za-z]\s*[.、．:：)]\s*')


def _clean_xml_text(text: str) -> str:
    if not text:
        return ''
    return _XML_CTRL_RE.sub('', str(text))


def _format_answer_text(q: dict) -> str:
    ans = (q.get('answer') or '').strip()
    if ans:
        return ans
    if q.get('answer_images'):
        return '(见下方图片)'
    return '(题库未提供参考答案)'


def _to_html_image_src(url: str, image_map: Dict[str, str], b64_cache: Dict[str, str]) -> str:
    local = image_map.get(url)
    if local and os.path.isfile(local):
        if local in b64_cache:
            return b64_cache[local]
        ext = os.path.splitext(local)[1].lower()
        mime = 'image/png' if ext == '.png' else 'image/jpeg'
        try:
            with open(local, 'rb') as f:
                encoded = base64.b64encode(f.read()).decode('ascii')
            uri = f'data:{mime};base64,{encoded}'
            b64_cache[local] = uri
            return uri
        except OSError:
            pass
    return url


def _safe_json_for_script(obj) -> str:
    raw = json.dumps(obj, ensure_ascii=False)
    return (
        raw.replace('</', '<\\/')
        .replace('<!--', '<\\!--')
        .replace('\u2028', '\\u2028')
        .replace('\u2029', '\\u2029')
    )


def write_html_quiz_file(
    path: str,
    title: str,
    questions: List[dict],
    cfg: AppConfig,
    image_map: Dict[str, str],
) -> None:
    """生成单文件、零外部依赖的离线交互式 HTML 刷题/背题网页。"""
    b64_cache: Dict[str, str] = {}
    items: List[dict] = []
    for idx, q in enumerate(questions, 1):
        opt_imgs_raw = q.get('option_images') or []
        opts: List[dict] = []
        for o_idx, opt_txt in enumerate(q.get('options') or []):
            o_imgs = []
            if o_idx < len(opt_imgs_raw):
                o_imgs = [_to_html_image_src(u, image_map, b64_cache) for u in (opt_imgs_raw[o_idx] or []) if u]
            opts.append({'text': str(opt_txt or ''), 'images': o_imgs})

        items.append({
            'num': idx,
            'id': str(q.get('id') or idx),
            'chapter': str(q.get('chapter') or ''),
            'type': str(q.get('type') or ''),
            'difficulty': str(q.get('difficulty') or ''),
            'question': str(q.get('question') or ''),
            'question_images': [_to_html_image_src(u, image_map, b64_cache) for u in (q.get('question_images') or []) if u],
            'options': opts,
            'answer': _format_answer_text(q),
            'answer_images': [_to_html_image_src(u, image_map, b64_cache) for u in (q.get('answer_images') or []) if u],
            'analysis': str(q.get('analysis') or '') if cfg.include_analysis else '',
            'analysis_images': (
                [_to_html_image_src(u, image_map, b64_cache) for u in (q.get('analysis_images') or []) if u]
                if cfg.include_analysis
                else []
            ),
        })

    storage_key = 'quizkit_' + hashlib.md5(f'{title}|{len(items)}'.encode('utf8')).hexdigest()[:12]
    data_json = _safe_json_for_script(items)
    initial_theme = 'dark' if cfg.theme == 'dark' else 'light'
    escaped_title = html_lib.escape(title)

    page = f"""<!DOCTYPE html>
<html lang="zh-CN" data-theme="{initial_theme}">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{escaped_title} - 离线刷题</title>
<style>
:root {{
  --bg: #f6f7fb;
  --surface: #ffffff;
  --text: #1f2937;
  --muted: #6b7280;
  --border: #e5e7eb;
  --primary: #2563eb;
  --primary-bg: #eff6ff;
  --ok: #059669;
  --ok-bg: #ecfdf5;
  --bad: #dc2626;
  --bad-bg: #fef2f2;
  --warn: #d97706;
  --shadow: 0 1px 3px rgba(0,0,0,0.06);
}}
html[data-theme="dark"] {{
  --bg: #0f172a;
  --surface: #1e293b;
  --text: #f1f5f9;
  --muted: #94a3b8;
  --border: #334155;
  --primary: #60a5fa;
  --primary-bg: #1e3a5f;
  --ok: #34d399;
  --ok-bg: #064e3b;
  --bad: #f87171;
  --bad-bg: #7f1d1d;
  --warn: #fbbf24;
  --shadow: 0 1px 4px rgba(0,0,0,0.35);
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", "PingFang SC", sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.6;
}}
.container {{ max-width: 960px; margin: 0 auto; padding: 16px; }}
header {{
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  position: sticky;
  top: 0;
  z-index: 20;
  box-shadow: var(--shadow);
}}
.header-inner {{
  max-width: 960px;
  margin: 0 auto;
  padding: 12px 16px;
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
}}
h1 {{ margin: 0; font-size: 1.15rem; }}
.stats {{ font-size: 0.88rem; color: var(--muted); }}
.stats strong {{ color: var(--text); }}
.controls {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 12px;
  margin-bottom: 16px;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  box-shadow: var(--shadow);
}}
select, input[type="search"], button {{
  font-size: 0.92rem;
  padding: 8px 12px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text);
}}
input[type="search"] {{ flex: 1; min-width: 180px; }}
button {{ cursor: pointer; transition: opacity 0.15s, background 0.15s; }}
button:hover {{ opacity: 0.9; }}
button.active, button.primary {{
  background: var(--primary);
  color: #ffffff;
  border-color: var(--primary);
}}
button.danger {{ color: var(--bad); border-color: var(--bad); }}
.card {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px;
  margin-bottom: 14px;
  box-shadow: var(--shadow);
}}
.card-meta {{
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}}
.badges {{ display: flex; flex-wrap: wrap; gap: 6px; }}
.badge {{
  font-size: 0.78rem;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--primary-bg);
  color: var(--primary);
}}
.badge.muted {{ background: transparent; border: 1px solid var(--border); color: var(--muted); }}
.stem {{ font-size: 1rem; font-weight: 500; white-space: pre-wrap; margin-bottom: 10px; }}
.q-img {{ max-width: 100%; height: auto; border-radius: 8px; margin: 6px 0; display: block; border: 1px solid var(--border); }}
.options {{ display: flex; flex-direction: column; gap: 8px; margin: 10px 0; }}
.opt {{
  text-align: left;
  width: 100%;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg);
  color: var(--text);
  font-size: 0.95rem;
  white-space: pre-wrap;
}}
.opt.selected {{ border-color: var(--primary); background: var(--primary-bg); }}
.opt.correct {{ border-color: var(--ok); background: var(--ok-bg); }}
.opt.wrong {{ border-color: var(--bad); background: var(--bad-bg); }}
.actions {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }}
.answer-box {{
  margin-top: 12px;
  padding: 10px 12px;
  border-left: 4px solid var(--ok);
  background: var(--ok-bg);
  border-radius: 6px;
  white-space: pre-wrap;
}}
.analysis-box {{
  margin-top: 6px;
  font-size: 0.9rem;
  color: var(--muted);
  white-space: pre-wrap;
}}
.fav-btn.is-fav {{ color: var(--warn); border-color: var(--warn); font-weight: 600; }}
.empty {{ text-align: center; color: var(--muted); padding: 48px 16px; }}
@media (max-width: 640px) {{
  .container {{ padding: 10px; }}
  .opt {{ padding: 12px; }}
}}
</style>
</head>
<body>
<header>
  <div class="header-inner">
    <div>
      <h1>{escaped_title}</h1>
      <div class="stats" id="stats-bar"></div>
    </div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;">
      <button id="mode-quiz" class="active">刷题模式</button>
      <button id="mode-study">背题模式</button>
      <button id="toggle-theme">亮/暗主题</button>
    </div>
  </div>
</header>
<div class="container">
  <div class="controls">
    <select id="filter-chapter"><option value="">全部章节</option></select>
    <select id="filter-type"><option value="">全部题型</option></select>
    <select id="filter-diff"><option value="">全部难度</option></select>
    <input type="search" id="search-input" placeholder="搜索题干 / 选项 / 答案...">
    <button id="filter-wrong">仅看错题/收藏</button>
    <button id="shuffle-btn">随机打乱</button>
    <button id="reset-btn" class="danger">重置进度</button>
  </div>
  <main id="quiz-list"></main>
</div>
<script id="quiz-data" type="application/json">{data_json}</script>
<script>
(function() {{
  const STORAGE_KEY = {json.dumps(storage_key)};
  const ALL_ITEMS = JSON.parse(document.getElementById('quiz-data').textContent || '[]');
  let state = {{ mode: 'quiz', onlyWrong: false, order: ALL_ITEMS.map((_, i) => i), answers: {{}}, wrongs: {{}}, favs: {{}} }};
  try {{
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null');
    if (saved && typeof saved === 'object') {{
      state.answers = saved.answers || {{}};
      state.wrongs = saved.wrongs || {{}};
      state.favs = saved.favs || {{}};
    }}
  }} catch (_) {{}}

  function saveState() {{
    try {{
      localStorage.setItem(STORAGE_KEY, JSON.stringify({{
        answers: state.answers,
        wrongs: state.wrongs,
        favs: state.favs,
      }}));
    }} catch (_) {{}}
  }}

  function isMultiChoice(item) {{
    return (item.type || '').includes('多选');
  }}
  function isJudge(item) {{
    return (item.type || '').includes('判断');
  }}
  function hasChoices(item) {{
    return item.options && item.options.length > 0;
  }}
  function optionLetter(optText, idx) {{
    const m = (optText || '').trim().match(/^([A-Za-z])\\s*[.、．:：)]/);
    if (m) return m[1].toUpperCase();
    return String.fromCharCode(65 + idx);
  }}
  function normAnswerLetters(ans) {{
    const s = (ans || '').toUpperCase().replace(/[^A-Z]/g, '');
    return s.split('').filter((v, i, a) => a.indexOf(v) === i).sort().join('');
  }}
  function normJudgeAns(ans) {{
    const s = (ans || '').trim();
    if (/^(对|正确|是|T|TRUE|√|A)$/i.test(s)) return 'T';
    if (/^(错|错误|否|F|FALSE|×|B)$/i.test(s)) return 'F';
    return s;
  }}
  function checkIsCorrect(item, chosen) {{
    if (isJudge(item)) return normJudgeAns(chosen) === normJudgeAns(item.answer);
    if (hasChoices(item)) return normAnswerLetters(chosen) === normAnswerLetters(item.answer);
    return chosen === 'CORRECT';
  }}

  function fillSelect(id, values, label) {{
    const el = document.getElementById(id);
    const uniq = Array.from(new Set(values.filter(Boolean)));
    uniq.forEach(v => {{
      const opt = document.createElement('option');
      opt.value = v;
      opt.textContent = v;
      el.appendChild(opt);
    }});
    if (uniq.length === 0) el.style.display = 'none';
  }}
  fillSelect('filter-chapter', ALL_ITEMS.map(x => x.chapter), '章节');
  fillSelect('filter-type', ALL_ITEMS.map(x => x.type), '题型');
  fillSelect('filter-diff', ALL_ITEMS.map(x => x.difficulty), '难度');

  function updateStats() {{
    const answeredKeys = Object.keys(state.answers);
    let ok = 0;
    answeredKeys.forEach(k => {{
      if (state.answers[k] && state.answers[k].correct) ok++;
    }});
    const wrongCount = Object.keys(state.wrongs).filter(k => state.wrongs[k]).length;
    const favCount = Object.keys(state.favs).filter(k => state.favs[k]).length;
    const acc = answeredKeys.length ? Math.round((ok / answeredKeys.length) * 100) : 0;
    document.getElementById('stats-bar').innerHTML =
      `共 <strong>${{ALL_ITEMS.length}}</strong> 题 · 已答 <strong>${{answeredKeys.length}}</strong> · 正确率 <strong>${{acc}}%</strong> · 错题 <strong>${{wrongCount}}</strong> · 收藏 <strong>${{favCount}}</strong>`;
  }}

  function appendImages(parent, urls) {{
    (urls || []).forEach(src => {{
      if (!src) return;
      const img = document.createElement('img');
      img.className = 'q-img';
      img.loading = 'lazy';
      img.src = src;
      parent.appendChild(img);
    }});
  }}

  function render() {{
    updateStats();
    const chap = document.getElementById('filter-chapter').value;
    const qtype = document.getElementById('filter-type').value;
    const diff = document.getElementById('filter-diff').value;
    const kw = (document.getElementById('search-input').value || '').trim().toLowerCase();
    const container = document.getElementById('quiz-list');
    container.innerHTML = '';

    const filtered = state.order.map(i => ALL_ITEMS[i]).filter(item => {{
      if (chap && item.chapter !== chap) return false;
      if (qtype && item.type !== qtype) return false;
      if (diff && item.difficulty !== diff) return false;
      if (state.onlyWrong && !state.wrongs[item.id] && !state.favs[item.id]) return false;
      if (kw) {{
        const hay = [item.question, item.answer, item.analysis, ...(item.options || []).map(o => o.text)].join(' ').toLowerCase();
        if (!hay.includes(kw)) return false;
      }}
      return true;
    }});

    if (!filtered.length) {{
      container.innerHTML = '<div class="empty">当前筛选条件下没有匹配的题目。</div>';
      return;
    }}

    filtered.forEach(item => {{
      const card = document.createElement('div');
      card.className = 'card';
      const meta = document.createElement('div');
      meta.className = 'card-meta';
      const badges = document.createElement('div');
      badges.className = 'badges';
      const bNum = document.createElement('span');
      bNum.className = 'badge';
      bNum.textContent = '#' + item.num;
      badges.appendChild(bNum);
      if (item.type) {{
        const b = document.createElement('span');
        b.className = 'badge';
        b.textContent = item.type;
        badges.appendChild(b);
      }}
      if (item.chapter) {{
        const b = document.createElement('span');
        b.className = 'badge muted';
        b.textContent = item.chapter;
        badges.appendChild(b);
      }}
      if (item.difficulty) {{
        const b = document.createElement('span');
        b.className = 'badge muted';
        b.textContent = '难度: ' + item.difficulty;
        badges.appendChild(b);
      }}
      meta.appendChild(badges);

      const favBtn = document.createElement('button');
      favBtn.className = 'fav-btn' + (state.favs[item.id] ? ' is-fav' : '');
      favBtn.textContent = state.favs[item.id] ? '★ 已收藏' : '☆ 收藏';
      favBtn.onclick = () => {{
        state.favs[item.id] = !state.favs[item.id];
        if (!state.favs[item.id]) delete state.favs[item.id];
        saveState();
        render();
      }};
      meta.appendChild(favBtn);
      card.appendChild(meta);

      const stem = document.createElement('div');
      stem.className = 'stem';
      stem.textContent = item.question;
      card.appendChild(stem);
      appendImages(card, item.question_images);

      const rec = state.answers[item.id];
      const showAns = state.mode === 'study' || Boolean(rec && rec.submitted);

      if (hasChoices(item)) {{
        const optsWrap = document.createElement('div');
        optsWrap.className = 'options';
        const multi = isMultiChoice(item);
        const curPicked = (rec && rec.picked) ? rec.picked : '';
        const rightLetters = normAnswerLetters(item.answer);

        item.options.forEach((opt, idx) => {{
          const letter = optionLetter(opt.text, idx);
          const btn = document.createElement('button');
          btn.className = 'opt';
          btn.textContent = opt.text;
          appendImages(btn, opt.images);

          if (showAns) {{
            if (isJudge(item)) {{
              if (checkIsCorrect(item, letter)) btn.classList.add('correct');
              else if (curPicked === letter) btn.classList.add('wrong');
            }} else {{
              if (rightLetters.includes(letter)) btn.classList.add('correct');
              else if (curPicked.includes(letter)) btn.classList.add('wrong');
            }}
          }} else if (curPicked.includes(letter)) {{
            btn.classList.add('selected');
          }}

          btn.onclick = () => {{
            if (state.mode === 'study') return;
            if (multi) {{
              const set = new Set((state.answers[item.id]?.picked || '').split('').filter(Boolean));
              if (set.has(letter)) set.delete(letter); else set.add(letter);
              state.answers[item.id] = {{ picked: Array.from(set).sort().join(''), submitted: false, correct: false }};
              render();
            }} else {{
              const ok = checkIsCorrect(item, letter);
              state.answers[item.id] = {{ picked: letter, submitted: true, correct: ok }};
              if (!ok) state.wrongs[item.id] = true; else delete state.wrongs[item.id];
              saveState();
              render();
            }}
          }};
          optsWrap.appendChild(btn);
        }});
        card.appendChild(optsWrap);

        if (multi && state.mode === 'quiz' && !showAns) {{
          const actions = document.createElement('div');
          actions.className = 'actions';
          const submitBtn = document.createElement('button');
          submitBtn.className = 'primary';
          submitBtn.textContent = '提交多选答案';
          submitBtn.onclick = () => {{
            const picked = state.answers[item.id]?.picked || '';
            if (!picked) return;
            const ok = checkIsCorrect(item, picked);
            state.answers[item.id] = {{ picked, submitted: true, correct: ok }};
            if (!ok) state.wrongs[item.id] = true; else delete state.wrongs[item.id];
            saveState();
            render();
          }};
          actions.appendChild(submitBtn);
          card.appendChild(actions);
        }}
      }} else if (state.mode === 'quiz' && !showAns) {{
        const actions = document.createElement('div');
        actions.className = 'actions';
        const showBtn = document.createElement('button');
        showBtn.className = 'primary';
        showBtn.textContent = '显示答案与解析';
        showBtn.onclick = () => {{
          state.answers[item.id] = {{ picked: 'VIEWED', submitted: true, correct: true }};
          saveState();
          render();
        }};
        actions.appendChild(showBtn);
        card.appendChild(actions);
      }}

      if (showAns) {{
        const ansBox = document.createElement('div');
        ansBox.className = 'answer-box';
        ansBox.textContent = '正确答案：' + item.answer;
        appendImages(ansBox, item.answer_images);
        card.appendChild(ansBox);

        if (item.analysis || (item.analysis_images && item.analysis_images.length)) {{
          const anaBox = document.createElement('div');
          anaBox.className = 'analysis-box';
          if (item.analysis) anaBox.textContent = '解析：' + item.analysis;
          appendImages(anaBox, item.analysis_images);
          card.appendChild(anaBox);
        }}

        if (!hasChoices(item) && state.mode === 'quiz') {{
          const actions = document.createElement('div');
          actions.className = 'actions';
          const okBtn = document.createElement('button');
          okBtn.textContent = '✓ 已掌握';
          okBtn.onclick = () => {{
            state.answers[item.id] = {{ picked: 'CORRECT', submitted: true, correct: true }};
            delete state.wrongs[item.id];
            saveState();
            render();
          }};
          const errBtn = document.createElement('button');
          errBtn.className = 'danger';
          errBtn.textContent = '✗ 加入错题';
          errBtn.onclick = () => {{
            state.answers[item.id] = {{ picked: 'WRONG', submitted: true, correct: false }};
            state.wrongs[item.id] = true;
            saveState();
            render();
          }};
          actions.appendChild(okBtn);
          actions.appendChild(errBtn);
          card.appendChild(actions);
        }}
      }}

      container.appendChild(card);
    }});
  }}

  document.getElementById('mode-quiz').onclick = () => {{
    state.mode = 'quiz';
    document.getElementById('mode-quiz').classList.add('active');
    document.getElementById('mode-study').classList.remove('active');
    render();
  }};
  document.getElementById('mode-study').onclick = () => {{
    state.mode = 'study';
    document.getElementById('mode-study').classList.add('active');
    document.getElementById('mode-quiz').classList.remove('active');
    render();
  }};
  document.getElementById('toggle-theme').onclick = () => {{
    const cur = document.documentElement.getAttribute('data-theme');
    document.documentElement.setAttribute('data-theme', cur === 'dark' ? 'light' : 'dark');
  }};
  ['filter-chapter', 'filter-type', 'filter-diff'].forEach(id => {{
    document.getElementById(id).onchange = render;
  }});
  document.getElementById('search-input').oninput = render;
  document.getElementById('filter-wrong').onclick = (e) => {{
    state.onlyWrong = !state.onlyWrong;
    e.currentTarget.classList.toggle('active', state.onlyWrong);
    render();
  }};
  document.getElementById('shuffle-btn').onclick = () => {{
    const arr = state.order.slice();
    for (let i = arr.length - 1; i > 0; i--) {{
      const j = Math.floor(Math.random() * (i + 1));
      [arr[i], arr[j]] = [arr[j], arr[i]];
    }}
    state.order = arr;
    render();
  }};
  document.getElementById('reset-btn').onclick = () => {{
    state.answers = {{}};
    state.wrongs = {{}};
    state.favs = {{}};
    state.order = ALL_ITEMS.map((_, i) => i);
    saveState();
    render();
  }};
  render();
}})();
</script>
</body>
</html>
"""
    with open(path, 'w', encoding='utf8') as f:
        f.write(page)


def _col_letter(col_idx: int) -> str:
    """1-based 列号转 Excel 列名（1 -> A, 27 -> AA）。"""
    result = ''
    n = col_idx
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result


def _strip_opt_prefix(opt: str) -> str:
    return _OPT_PREFIX_RE.sub('', opt or '').strip()


def write_xlsx_file(
    path: str,
    title: str,
    questions: List[dict],
    cfg: AppConfig,
) -> None:
    """零依赖生成兼容主流刷题软件导入的标准 Excel (.xlsx) 文件。"""
    headers = [
        '题号', '章节', '题型', '难易度', '题干',
        '选项A', '选项B', '选项C', '选项D', '选项E', '选项F', '更多选项',
        '正确答案', '解析', '图片链接',
    ]
    rows: List[List[str]] = [headers]
    for idx, q in enumerate(questions, 1):
        raw_opts = [_strip_opt_prefix(str(o or '')) for o in (q.get('options') or [])]
        padded_opts = (raw_opts + ['', '', '', '', '', ''])[:6]
        extra_opts = ' | '.join(raw_opts[6:]) if len(raw_opts) > 6 else ''

        img_urls: List[str] = []
        for u in q.get('question_images') or []:
            if u:
                img_urls.append(str(u))
        for opt_imgs in q.get('option_images') or []:
            for u in opt_imgs or []:
                if u:
                    img_urls.append(str(u))
        for u in q.get('answer_images') or []:
            if u:
                img_urls.append(str(u))
        if cfg.include_analysis:
            for u in q.get('analysis_images') or []:
                if u:
                    img_urls.append(str(u))

        rows.append([
            str(idx),
            str(q.get('chapter') or ''),
            str(q.get('type') or ''),
            str(q.get('difficulty') or ''),
            str(q.get('question') or ''),
            *padded_opts,
            extra_opts,
            _format_answer_text(q),
            str(q.get('analysis') or '') if cfg.include_analysis else '',
            '\n'.join(img_urls),
        ])

    col_widths = [8, 16, 12, 10, 48, 22, 22, 22, 22, 18, 18, 20, 14, 36, 30]
    cols_xml = ''.join(
        f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>'
        for i, w in enumerate(col_widths, 1)
    )

    sheet_rows_xml: List[str] = []
    for r_idx, row in enumerate(rows, 1):
        cells_xml: List[str] = []
        style_attr = ' s="1"' if r_idx == 1 else ''
        for c_idx, val in enumerate(row, 1):
            ref = f'{_col_letter(c_idx)}{r_idx}'
            cleaned = xml_escape(_clean_xml_text(val))
            preserve = ' xml:space="preserve"' if (cleaned != cleaned.strip() or '\n' in cleaned) else ''
            cells_xml.append(f'<c r="{ref}" t="inlineStr"{style_attr}><is><t{preserve}>{cleaned}</t></is></c>')
        sheet_rows_xml.append(f'<row r="{r_idx}">{"".join(cells_xml)}</row>')

    last_col = _col_letter(len(headers))
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<cols>{cols_xml}</cols>'
        f'<sheetData>{"".join(sheet_rows_xml)}</sheetData>'
        f'<autoFilter ref="A1:{last_col}{len(rows)}"/>'
        '</worksheet>'
    )

    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '</Types>'
    )

    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )

    sheet_name = xml_escape(_clean_xml_text(re.sub(r'[:\\/?*\[\]]+', '_', title or '题库'))[:31] or '题库')
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{sheet_name}" sheetId="1" r:id="rId1"/></sheets>'
        '</workbook>'
    )

    wb_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>'
    )

    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2">'
        '<font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/></font>'
        '</fonts>'
        '<fills count="3">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFE5E7EB"/><bgColor indexed="64"/></patternFill></fill>'
        '</fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="2">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
        '</cellXfs>'
        '</styleSheet>'
    )

    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('[Content_Types].xml', content_types_xml)
        zf.writestr('_rels/.rels', rels_xml)
        zf.writestr('xl/workbook.xml', workbook_xml)
        zf.writestr('xl/_rels/workbook.xml.rels', wb_rels_xml)
        zf.writestr('xl/styles.xml', styles_xml)
        zf.writestr('xl/worksheets/sheet1.xml', sheet_xml)


def _anki_cell(text: str) -> str:
    return (text or '').replace('\t', ' ').replace('\r\n', '<br>').replace('\r', '<br>').replace('\n', '<br>')


def _anki_tag(raw: str) -> str:
    return re.sub(r'\s+', '_', (raw or '').strip())


def write_anki_tsv_file(
    path: str,
    title: str,
    questions: List[dict],
    cfg: AppConfig,
) -> None:
    """导出 Anki 2.1.54+ 标准 UTF-8 TSV 记忆卡片文件。"""
    lines: List[str] = [
        '#separator:tab',
        '#html:true',
        '#notetype:Basic',
        '#tags column:3',
    ]
    course_tag = _anki_tag(title)

    for q in questions:
        q_type = str(q.get('type') or '').strip()
        prefix = f'[{html_lib.escape(q_type)}] ' if q_type else ''
        front_parts = [f'{prefix}{html_lib.escape(str(q.get("question") or ""))}']
        for img_u in q.get('question_images') or []:
            if img_u:
                front_parts.append(f'<img src="{html_lib.escape(str(img_u), quote=True)}">')

        opt_imgs_list = q.get('option_images') or []
        for o_idx, opt in enumerate(q.get('options') or []):
            front_parts.append(html_lib.escape(str(opt or '')))
            if o_idx < len(opt_imgs_list):
                for img_u in opt_imgs_list[o_idx] or []:
                    if img_u:
                        front_parts.append(f'<img src="{html_lib.escape(str(img_u), quote=True)}">')

        front = _anki_cell('\n'.join(front_parts))

        back_parts = [f'<b>正确答案：</b>{html_lib.escape(_format_answer_text(q))}']
        for img_u in q.get('answer_images') or []:
            if img_u:
                back_parts.append(f'<img src="{html_lib.escape(str(img_u), quote=True)}">')
        if cfg.include_analysis and q.get('analysis'):
            back_parts.append(f'<b>解析：</b>{html_lib.escape(str(q["analysis"]))}')
        if cfg.include_analysis:
            for img_u in q.get('analysis_images') or []:
                if img_u:
                    back_parts.append(f'<img src="{html_lib.escape(str(img_u), quote=True)}">')

        back = _anki_cell('\n'.join(back_parts))

        tags = [t for t in (course_tag, _anki_tag(q.get('chapter', '')), _anki_tag(q_type), _anki_tag(q.get('difficulty', ''))) if t]
        tag_str = ' '.join(dict.fromkeys(tags))
        lines.append(f'{front}\t{back}\t{tag_str}')

    with open(path, 'w', encoding='utf8') as f:
        f.write('\n'.join(lines) + '\n')
