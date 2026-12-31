# Chaoxing-QuizKit

[![Latest Release](https://img.shields.io/github/v/release/musan87/Chaoxing-QuizKit?label=Release&color=blue)](https://github.com/musan87/Chaoxing-QuizKit/releases/latest)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg)](#运行方式)

超星学习通个人课程自测题库导出工具箱，提供终端可视化交互界面（TUI）、中文注释外部配置与图文多格式导出。

## 核心特性

- **个人课表精准识别**：仅加载当前账号真实加入的学习通课程，精准扫描每门课程是否由任课老师开通自测题库及具体题量。
- **突破单卷 500 题限制**：按章节目录自动分批组卷、直接读取答案解析页并自动清理临时自测卷（不留残留记录），支持补充抓取未归类散题。
- **导出前概览与范围勾选**：导出前预览总题数、章节、题型与难度分布，支持按全部 / 章节 / 小节文件夹 / 题型 / 难度灵活筛选导出。
- **多格式导出与目录整理**：支持 `TXT`、`Markdown (.md)`、`Word (.docx)`、`PDF (.pdf)`、`JSON (.json)`、**交互式刷题网页 (`.html`)**、**Excel (`.xlsx`)** 与 **Anki 记忆卡片 (`.tsv`)**，默认按纯课程名归档到 `out/<课程名>/`，每种格式默认输出 1 份文件，可选同时生成**无答案刷题版**（支持文末附参考答案速查表）及按章节/题型拆分文件。
- **批量队列与离线二次转换**：支持课程多选排队导出与并发题量扫描/并发图片下载；支持基于本地 `.json` 零网络二次转换为任意格式（TUI 历史页或 CLI `convert` 子命令）。
- **图片本地化与内嵌**：默认并发下载题目/答案/解析中的图片到 `out/<课程名>/images/`，并直接内嵌到 Markdown / Word / PDF 文档及单文件交互式 HTML（base64 离线可读），也可在导出前或配置中心按需开关。
- **可视化配置中心**：支持在 TUI 中通过「快捷配置 / 完整配置 / YAML 编辑」实时修改并保存 [config.yml](config.yml)，支持亮/暗主题切换（`Ctrl+T`）。
- **账号安全**：不保存手机号、密码或 Cookie，每次启动均需手动登录，登录请求全程采用 HTTPS 加密传输。

---

## 界面预览

| 课程列表与题量扫描 | 导出前预览与范围配置 |
| :---: | :---: |
| ![课程列表](docs/images/tui-courses.svg) | ![题库预览与导出配置](docs/images/tui-export-modal.svg) |

---

## 运行方式

### 方式 1：通过单文件 EXE 运行（推荐，Windows 无需 Python 环境）

1. 前往 [Releases 最新版本页面](https://github.com/musan87/Chaoxing-QuizKit/releases/latest) 下载 `Chaoxing-QuizKit.exe`。
2. 放到任意目录后双击运行即可：
   - 首次启动会自动在 `.exe` 同级目录生成带中文注释的 `config.yml`。
   - 导出结果默认保存在同级 `out/<课程名>/` 目录中。

### 方式 2：通过源码运行（支持 Windows / macOS / Linux）

1. 安装依赖（推荐 Python 3.10+）：

```shell
pip install -r requirements.txt
# 或以可编辑包方式安装，安装后可直接使用 chaoxing-quizkit 命令
pip install -e .
```

2. 启动程序（进入 TUI 终端交互界面，或查看版本号）：

```shell
python main.py
python main.py --version
```

3. 离线转换本地 JSON 题库（CLI 无头模式，零网络请求）：

```shell
python main.py convert out/课程名/课程名.json -f html,xlsx,anki,pdf --no-answer --append-answer-key
```

---

## 配置文件说明

首次运行后会在程序同级目录自动生成 `config.yml`（内含完整中文注释），也可以在程序内的 **「配置中心」** 直接修改并热生效：
- `export_formats`: 导出格式列表，可选 `[txt, md, docx, pdf, json, html, xlsx, anki]`
- `export_no_answer_edition`: 是否同时生成无答案刷题版
- `no_answer_append_answer_key`: 无答案刷题版是否在文末附「参考答案速查表」
- `bulk_files` / `bulk_split_by`: 是否按章节或题型拆分为多个文件保存
- `default_range_mode`: 默认导出范围模式，可选 `[all, chapters, dirs, types, easy]`
- `allow_overwrite_files` / `save_timestamp_backup`: 控制是否覆盖同名文件或额外保留时间戳备份
- `download_images`: 默认 `true`，并发下载题目/答案/解析图片到本地并内嵌到 Word/PDF/Markdown/HTML
- `scan_concurrency` / `image_download_concurrency`: 课程题量并发扫描线程数（默认 `5`）与图片并发下载线程数（默认 `6`），范围均为 `1-16`
- `continue_on_batch_error`: 默认 `true`，单批次连续失败时跳过该批并保留其余已抓题目

---

## 本地打包 EXE（Windows）

在安装了项目依赖与 `PyInstaller`（`pip install pyinstaller`）后，运行打包脚本即可生成单文件 `dist/Chaoxing-QuizKit.exe`：

```powershell
powershell -ExecutionPolicy Bypass -File build_exe.ps1
```

---

## 常见问题（FAQ）

1. **Windows 提示「Windows 已保护你的电脑」或杀毒软件误报**
   - 由于独立打包的 `PyInstaller` 单文件 EXE 未购买商业代码签名证书，Windows SmartScreen 或部分杀软可能出现拦截提示，属常见误报。
   - 请仅从本仓库 [Releases 页面](https://github.com/musan87/Chaoxing-QuizKit/releases/latest) 下载并核对页面展示的 `SHA256` 校验值；若仍不放心，可直接采用「源码运行」或本地执行 `build_exe.ps1` 自行编译。
2. **部分课程的自测题量显示为 0**
   - 本工具仅导出课程内由任课教师开通的「自测」题库；未开通自测功能或题库为空的课程会显示 `0`。
3. **登录信息与账号是否安全？**
   - 本程序不会将手机号、密码或 Cookie 写入磁盘，登录与数据请求全程采用 HTTPS 加密传输（不经过任何第三方中转服务器），退出程序即销毁内存中的会话状态。
   - 运行时仅在本地写入脱敏后的滚动日志 `logs/quizkit.log`（自动遮蔽手机号、密码、Cookie 及鉴权令牌）；若使用期间登录态过期，界面会提示并支持原地重新登录恢复。

---

## 开源协议与免责声明

- 本项目基于 [GNU General Public License v3.0](LICENSE) 开源。
- **免责声明**：本项目仅供个人对本人合法选修课程进行学习、复习与资料整理使用，严禁用于考试作弊、未经授权传播题库或任何商业用途；因违反平台规则或不当使用所产生的一切后果由使用者自行承担。
