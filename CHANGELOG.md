# 更新日志（Changelog）

本文件记录 **Chaoxing-QuizKit** 各版本相对于上一版本的新增、优化与修复内容。

## [1.2.0] - 2026-12-31

### ✨ 新增功能
- **单文件离线交互式 HTML 刷题页（`.html`）**：零外部 CDN 依赖，自动将本地图片 base64 内嵌；支持刷题 / 背题模式切换、章节 / 题型 / 难度 / 关键词筛选、随机打乱、仅看错题与收藏、主观题自评、`localStorage` 进度持久化及亮 / 暗主题切换。
- **零依赖 Excel 与 Anki 导出（`.xlsx` / `-anki.tsv`）**：基于标准库 OOXML 生成兼容主流刷题软件导入的标准 15 列 `.xlsx`；Anki 导出遵循 2.1.54+ UTF-8 TSV 规范（含 `#separator:tab`、`#html:true` 与去重标签列）。
- **无答案刷题版文末答案速查表**：新增 `no_answer_append_answer_key` 配置开关与 TUI 选项，开启后在 TXT / Markdown / Word / PDF 无答案版文末附紧凑参考答案速查表（Word / PDF 另起新页）。
- **多课程批量队列导出与小节精细筛选**：课程列表支持多选（空格键或按钮勾选 / 全选 / 清空）按队列顺序批量导出；导出预览新增 `dirs`（按小节 / 文件夹）精细筛选模式。
- **本地 JSON 离线二次转换（TUI & CLI）**：导出历史页支持零网络基于已有 `.json` 复用本地 `images/` 转换为任意格式；新增无头子命令 `python main.py convert <json_path>` 与 `--version` 参数。
- **脱敏滚动日志与包元数据**：新增 `logs/quizkit.log`（自动遮蔽手机号、密码、Cookie 及鉴权令牌）；新增 `pyproject.toml`（支持 `pip install -e .` 与 `chaoxing-quizkit` 命令）。

### ⚡ 性能与体验优化
- **多线程并发扫描课程题量**：新增 `scan_concurrency`（默认 `5`，1–16）并发扫描，支持中途取消、实时进度显示，并明确区分 `0 题` 与 `扫描失败`。
- **多线程并发图片下载**：新增 `image_download_concurrency`（默认 `6`，1–16）并发下载，支持缓存复用、失败重试、原子落盘与进度回调。
- **大题库批次容错与会话过期平滑重登**：新增 `continue_on_batch_error`（默认 `true`），单批次失败时跳过并保留其余已抓题目；统一拦截 401/403 与登录重定向并弹窗原地重登恢复。
- **PDF / Word 排版与跨平台增强**：PDF 新增章节书签（`/Outlines`）、页眉标题分割线、居中页码、`KeepTogether` 单题防跨页及 Linux `fc-match` 中文字体兜底；Word 优化 `Calibri` / `微软雅黑` 混排、题干 `keep_with_next`、选项缩进与答案淡绿底纹。
- **TUI 交互细节**：支持按题量降序（有题置顶 / 失败靠后）、刷新保留光标位置、导出弹窗一键「保存为默认配置」，以及历史记录单条删除与清空（保留磁盘导出文件）。

### 🐛 问题修复
- **超 500 题回退筛选失配**：新增 `normalize_difficulty_label` 与 `normalize_question_type`，修复难度/题型文案差异导致过滤为 0 题的问题。
- **纯图题误去重**：去重指纹纳入题目 / 选项 / 答案图片链接及题目 `id` 兜底，避免“如图所示”类题目被误合并丢弃。
- **临时自测卷防误删**：移除 `_find_created_test_in_list` 盲删 fallback，放宽 `goTest(...)` 参数间空白容错，并限定仅自动清理 `tmp_` 前缀的临时卷。
- **解析区图片与懒加载兜底**：补齐 `analysis_images` 提取与全格式渲染，支持 `data-original` / `data-src` / `original` 懒加载图片属性并跳过 `data:` 占位图。
- **单目录超上限告警与对账**：导出时输出单目录超 `max_batch_size` 截断警告与「目标题数 vs 实际导出题数」对账摘要，优化未归类散题贪心装箱与达标提前短路。
- **同名不同课程防覆盖与 `--config` 路径修复**：不同 `course_id` 的同名课程自动追加 `_<course_id>` 分目录保存；`--config` 相对路径改为在 `os.chdir(app_dir)` 前基于调用方原始工作目录解析。

### 🔧 工程与测试
- 拆分弹窗模块 [tui_modals.py](tui_modals.py) 与扩展导出模块 [exporters_extra.py](exporters_extra.py)，精简 [tui_app.py](tui_app.py) 与 [exporter.py](exporter.py)。
- 新增 73 个离线 `pytest` 单元测试与 Ubuntu（Python 3.10 / 3.13）+ Windows（Python 3.13）双平台 CI（`.github/workflows/ci.yml`）。
- Release 工作流新增 `pytest` 门禁、自动生成并上传 `SHA256SUMS.txt`，以及从 `CHANGELOG.md` 自动提取增量更新说明。

## [1.0.0] - 2026-11-27

### 🎉 首个正式版本
- 提供超星学习通个人课程自测题库导出 TUI 交互界面（课程列表、导出任务、导出历史、可视化配置中心与亮/暗主题切换）。
- 支持突破单卷 500 题限制分批组卷与自动清理临时自测卷。
- 支持 `TXT`、`Markdown (.md)`、`Word (.docx)`、`PDF (.pdf)`、`JSON (.json)` 多格式导出、图片本地化内嵌与无答案刷题版。
- 提供 GitHub Actions 自动构建 Windows 单文件 EXE 并发布 GitHub Release。

[1.2.0]: https://github.com/musan87/Chaoxing-QuizKit/compare/v1.0.0...v1.2.0
[1.0.0]: https://github.com/musan87/Chaoxing-QuizKit/releases/tag/v1.0.0
