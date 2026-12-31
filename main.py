from __future__ import annotations

import argparse
import os
import sys
import traceback
from dataclasses import replace

from config import VALID_FORMATS, __version__, load_config


def _get_app_dir() -> str:
    """返回脚本或打包后可执行文件所在目录。"""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def resolve_config_path(raw_config: str | None, app_dir: str, cwd: str | None = None) -> str:
    """解析配置文件路径：未指定时落在程序目录；显式相对路径基于调用方 cwd 解析。"""
    if not raw_config:
        return os.path.join(app_dir, 'config.yml')
    if os.path.isabs(raw_config):
        return raw_config
    base_cwd = cwd if cwd is not None else os.getcwd()
    return os.path.abspath(os.path.join(base_cwd, raw_config))


def run_convert_cli(argv: list[str]) -> int:
    """无头 CLI 子命令：基于本地 JSON 文件离线转换为多种格式（零网络请求）。"""
    parser = argparse.ArgumentParser(
        prog='chaoxing-quizkit convert',
        description='将已导出的本地题库 JSON 离线转换为其他格式（零网络请求，自动复用同级 images/）',
    )
    parser.add_argument('json_path', help='源题库 JSON 文件路径')
    parser.add_argument('--config', default=None, help='可选配置文件路径（默认读取程序目录 config.yml）')
    parser.add_argument(
        '-f', '--formats',
        default=None,
        help=f'目标格式列表，逗号分隔，可选: {",".join(VALID_FORMATS)}',
    )
    parser.add_argument('-o', '--output', default=None, help='输出根目录（默认沿用配置文件 save_path）')
    parser.add_argument('--name', default=None, help='自定义导出课程名称（默认取 JSON 文件名）')
    parser.add_argument('--course-id', default='local', help='课程标识（默认 local）')
    parser.add_argument('--no-answer', action='store_true', help='同时生成无答案刷题版')
    parser.add_argument('--append-answer-key', action='store_true', help='无答案刷题版文末附参考答案速查表')
    parser.add_argument('--bulk', choices=['chapter', 'type'], default=None, help='按章节或题型拆分为多个文件')
    parser.add_argument('--no-images', action='store_true', help='不复用/内嵌本地图片')
    args = parser.parse_args(argv)

    orig_cwd = os.getcwd()
    app_dir = _get_app_dir()
    json_path = os.path.abspath(args.json_path) if not os.path.isabs(args.json_path) else args.json_path
    cfg_path = resolve_config_path(args.config, app_dir, cwd=orig_cwd)
    cfg = load_config(cfg_path)

    overrides: dict = {}
    if args.formats:
        parsed_fmts: list[str] = []
        for raw in args.formats.split(','):
            fmt = raw.strip().lower()
            if not fmt:
                continue
            if fmt not in VALID_FORMATS:
                print(f'不支持的格式: {fmt}，可选值: {list(VALID_FORMATS)}', file=sys.stderr)
                return 2
            if fmt not in parsed_fmts:
                parsed_fmts.append(fmt)
        if not parsed_fmts:
            print('格式列表不能为空', file=sys.stderr)
            return 2
        overrides['export_formats'] = parsed_fmts
    if args.output:
        overrides['save_path'] = os.path.abspath(args.output)
    if args.no_answer:
        overrides['export_no_answer_edition'] = True
    if args.append_answer_key:
        overrides['no_answer_append_answer_key'] = True
    if args.bulk:
        overrides['bulk_files'] = True
        overrides['bulk_split_by'] = args.bulk
    if args.no_images:
        overrides['download_images'] = False

    run_cfg = replace(cfg, **overrides) if overrides else cfg
    from exporter import convert_json_file

    summary = convert_json_file(
        json_path=json_path,
        cfg=run_cfg,
        course_name=args.name,
        course_id=args.course_id,
        log_cb=print,
    )
    for fp in summary.get('files') or []:
        print(f'已生成: {fp}')
    return 0


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == 'convert':
        code = run_convert_cli(sys.argv[2:])
        sys.exit(code)

    parser = argparse.ArgumentParser(description='Chaoxing-QuizKit - 学习通题库导出工具箱')
    parser.add_argument('--config', default=None, help='指定配置文件路径（默认程序目录下 config.yml）')
    parser.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    args = parser.parse_args()

    # 右键/双击打开时工作目录可能为 C:\Windows\System32，先解析显式路径再切回程序所在目录
    orig_cwd = os.getcwd()
    app_dir = _get_app_dir()
    config_path = resolve_config_path(args.config, app_dir, cwd=orig_cwd)
    if app_dir and os.path.isdir(app_dir):
        os.chdir(app_dir)

    load_config(config_path)
    from tui_app import run_tui
    run_tui(config_path=config_path)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception:
        traceback.print_exc()
        try:
            input('\n程序异常退出，按回车键关闭窗口...')
        except EOFError:
            pass
