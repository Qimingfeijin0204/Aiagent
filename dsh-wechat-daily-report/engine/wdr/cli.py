"""WDR 命令行入口.

    wdr init                     生成 config.yaml
    wdr doctor                   环境自检（依赖 / 微信 / 模板 / 计划任务）
    wdr groups                   列出微信群（--json 输出机器可读）
    wdr collect                  只采集消息 → data/collected-<date>.json
    wdr build                    用已有采集结果渲染日报
    wdr run                      采集 + 渲染（定时任务调用的就是这条）
    wdr analyze-template          分析日报模板结构
    wdr schedule install|remove|status|run-now
    wdr serve                    前台常驻，每天定时跑 run
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from wdr import __version__
from wdr.config import ConfigError, dump_default_config, load_config

log = logging.getLogger("wdr")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2


# ------------------------------------------------------------------ 日志
def setup_logging(cfg=None, verbose: bool = False, quiet: bool = False) -> None:
    level = logging.INFO
    if verbose:
        level = logging.DEBUG
    if quiet:
        level = logging.WARNING
    if cfg is not None:
        level = getattr(logging, cfg.log_level, level)
    fmt = logging.Formatter("%(asctime)s %(levelname)-5s %(name)s | %(message)s", "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    root.addHandler(console)

    if cfg is not None:
        try:
            log_dir = cfg.resolve(cfg.log_dir)
            log_dir.mkdir(parents=True, exist_ok=True)
            fileh = logging.FileHandler(log_dir / "wdr.log", encoding="utf-8")
            fileh.setFormatter(fmt)
            root.addHandler(fileh)
        except OSError as exc:  # 只影响写日志，不影响主流程
            root.warning("无法写日志文件：%s", exc)


# ------------------------------------------------------------------ 解析器
def _global_flags(parser: argparse.ArgumentParser, suppress_default: bool) -> None:
    """在多个 parser 上注册同名全局参数。

    主 parser 用正常默认值；子 parser 用 SUPPRESS，避免把子命令后面解析到的
    默认值覆盖掉子命令前面已经解析到的真实值（这样 `wdr -c x run` 与
    `wdr run -c x` 都可用）。
    """
    default = argparse.SUPPRESS if suppress_default else None
    parser.add_argument("--config", "-c", default=default, help="配置文件路径（默认 ./config.yaml）")
    parser.add_argument("--verbose", "-v", action="store_true",
                        default=argparse.SUPPRESS if suppress_default else False, help="输出调试日志")
    parser.add_argument("--quiet", "-q", action="store_true",
                        default=argparse.SUPPRESS if suppress_default else False, help="只输出警告和错误")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="wdr",
        description="微信日报机器人：收集指定微信群消息，按模板生成/更新日报。",
        epilog="示例：wdr groups  →  wdr run --date today",
    )
    _global_flags(p, suppress_default=False)
    p.add_argument("--version", action="version", version=f"wdr {__version__}")

    common = argparse.ArgumentParser(add_help=False)
    _global_flags(common, suppress_default=True)

    sub = p.add_subparsers(dest="command", metavar="<命令>")

    s = sub.add_parser("init", parents=[common], help="生成 config.yaml")
    s.add_argument("--force", action="store_true", help="覆盖已存在的 config.yaml")

    sub.add_parser("doctor", parents=[common], help="环境自检")

    s = sub.add_parser("groups", parents=[common], help="列出微信群")
    s.add_argument("--query", default="", help="按群名/备注过滤")
    s.add_argument("--json", action="store_true", help="输出 JSON")

    s = sub.add_parser("collect", parents=[common], help="只采集消息")
    _add_common_run_args(s)
    s.add_argument("--json", action="store_true", help="输出 JSON")

    s = sub.add_parser("build", parents=[common], help="用已有采集结果渲染日报")
    s.add_argument("--date", default="today", help="日期：today/yesterday/YYYY-MM-DD")
    s.add_argument("--collected", help="直接指定 data/collected-*.json")
    s.add_argument("--out", help="输出文件路径（默认按 config.report.output）")

    s = sub.add_parser("run", parents=[common], help="采集 + 渲染（定时任务用）")
    _add_common_run_args(s)
    s.add_argument("--json", action="store_true", help="输出 JSON")

    s = sub.add_parser("analyze-template", parents=[common], help="分析日报模板结构")
    s.add_argument("path", nargs="?", help="模板路径（默认取配置里的 report.template）")
    s.add_argument("--json", action="store_true", help="输出 JSON")

    # 国网《生产管控日报》专用：内容 JSON + 占位符模板 -> 同版式 Word
    s = sub.add_parser(
        "gov-build",
        parents=[common],
        help="按《生产管控日报》模板渲染 Word（content JSON → .doc / .docx）",
        description="《生产管控日报》渲染：python -m wdr gov-build --date 2026-11-10 "
        "--template 模板.doc --content 内容.json --output 输出.doc --json",
    )
    s.add_argument("--date", default=None, help="报告日期：YYYY-MM-DD / today / yesterday（覆盖 content.date）")
    s.add_argument("--template", required=True, help="占位符模板 .doc / .docx 路径")
    s.add_argument("--content", required=True, help="日报内容 JSON 路径")
    s.add_argument(
        "--output",
        default=None,
        help="输出 .doc / .docx 路径（省略时写 <cwd>/output/生产管控日报-<date>.doc）",
    )
    s.add_argument("--json", action="store_true", help="stdout 只输出一个 JSON")

    # 国网《生产管控日报》专用：作业计划 xlsx -> 统计表/明细表/风险统计
    s = sub.add_parser(
        "gov-tables",
        parents=[common],
        help="解析作业计划 xlsx，输出日报统计表/明细表/风险统计 JSON",
        description="作业计划 xlsx → 生产管控日报表格：python -m wdr gov-tables "
        "--xlsx 作业计划.xlsx --date 2026-11-10 --json",
    )
    s.add_argument("--xlsx", required=True, help="作业计划 .xlsx 路径")
    s.add_argument("--date", default=None, help="报告日期 YYYY-MM-DD（覆盖文件名日期，影响明细表标题）")
    s.add_argument("--json", action="store_true", help="stdout 只输出一个 JSON")

    s = sub.add_parser("schedule", parents=[common], help="Windows 计划任务")
    sch = s.add_subparsers(dest="action", metavar="<动作>")
    sch.add_parser("install", parents=[common], help="注册每日计划任务").add_argument(
        "--at", help="HH:MM，覆盖配置")
    sch.add_parser("remove", parents=[common], help="删除计划任务")
    sch.add_parser("status", parents=[common], help="查看计划任务状态")
    sch.add_parser("run-now", parents=[common], help="立即执行一次 run（不注册任务）")

    s = sub.add_parser("serve", parents=[common], help="前台常驻，每天定时执行")
    s.add_argument("--at", help="HH:MM，覆盖配置")

    return p


def _add_common_run_args(s: argparse.ArgumentParser) -> None:
    s.add_argument("--date", default="today", help="日期：today/yesterday/YYYY-MM-DD")
    s.add_argument("--groups", default=None, help="覆盖配置里的群名，逗号分隔")
    s.add_argument("--limit", type=int, default=2000, help="每群最多取多少条（默认 2000）")


# ------------------------------------------------------------------ 各命令
def cmd_init(args, cfg) -> int:
    target = Path(args.config).resolve() if args.config else Path.cwd() / "config.yaml"
    if target.exists() and not args.force:
        print(f"配置文件已存在：{target}\n如需覆盖请加 --force")
        return EXIT_ERROR
    from wdr.config import AppConfig, ReportConfig, ScheduleConfig, LLMConfig, WeChatConfig

    base = AppConfig(root=target.parent, config_path=target,
                     wechat=WeChatConfig(), report=ReportConfig(), llm=LLMConfig(),
                     schedule=ScheduleConfig())
    target.write_text(dump_default_config(base), encoding="utf-8")
    print(f"已生成配置：{target}")
    print("下一步：wdr groups 查看群 → 把群名填进 wechat.groups → wdr run")
    return EXIT_OK


def cmd_doctor(args, cfg) -> int:
    ok = True
    print("== WDR 环境自检 ==")
    print(f"Python    : {sys.version.split()[0]}  ({sys.executable})")
    print(f"项目根目录: {cfg.root}")
    print(f"配置文件  : {cfg.config_path}")

    for name in ("yaml", "docx", "openpyxl"):
        try:
            __import__(name)
            print(f"依赖 {name:<8}: OK")
        except Exception as exc:
            ok = False
            print(f"依赖 {name:<8}: 缺失（{exc}）→ pip install -r requirements.txt")

    try:
        import wechatauto  # noqa: F401
        print("依赖 wechatauto: OK")
    except Exception as exc:
        ok = False
        print(f"依赖 wechatauto: 缺失（{exc}）→ pip install -r requirements.txt")

    print(f"消息源    : {cfg.wechat.source}")
    try:
        from wdr.wechat.base import create_source

        src = create_source(cfg.wechat)
        health = src.health()
        status = "OK" if health.get("ok") else "未就绪"
        print(f"微信自检  : {status}  {health.get('detail', '')}")
        for k, v in health.items():
            if k in {"ok", "detail"}:
                continue
            print(f"  - {k}: {v}")
        if not health.get("ok"):
            ok = False
    except Exception as exc:
        ok = False
        print(f"微信自检  : 失败 —— {exc}")

    print(f"日报模板  : {cfg.template_path}")
    if cfg.template_path.exists():
        try:
            from wdr.report import analyze_template

            info = analyze_template(cfg.template_path)
            print(f"  格式 {info.get('format')}，占位符 {info.get('placeholders') or '无'}，段落 {len(info.get('sections') or [])} 个")
        except Exception as exc:
            ok = False
            print(f"  解析失败：{exc}")
    else:
        ok = False
        print("  模板不存在：请放入模板或修改 report.template")

    print(f"LLM 总结  : {'开启' if cfg.llm.enabled else '关闭（占位，未接模型）'}")
    for w in cfg.warnings:
        print(f"配置告警  : {w}")

    try:
        from wdr.scheduler import status as sched_status

        st = sched_status(cfg)
        print(f"计划任务  : {'已注册' if st['installed'] else '未注册'}"
              + (f"（下次：{st['info'].get('下次运行时间', '?')}）" if st["installed"] else ""))
    except Exception as exc:
        print(f"计划任务  : 无法查询（{exc}）")

    print("\n结论：", "一切就绪，可以 wdr run" if ok else "有项目未就绪，见上方 ✗ 项")
    return EXIT_OK if ok else EXIT_ERROR


def cmd_groups(args, cfg) -> int:
    from wdr.wechat.base import create_source

    groups = create_source(cfg.wechat).list_groups(query=args.query)
    if args.json:
        print(json.dumps([g.to_dict() for g in groups], ensure_ascii=False, indent=2))
        return EXIT_OK
    if not groups:
        print("没有找到群（检查微信是否登录、群是否存在）")
        return EXIT_OK
    print(f"共 {len(groups)} 个群：")
    width = max((len(g.name) for g in groups), default=8)
    for g in groups:
        extra = f"  [{g.username}]" if g.username else ""
        members = f"  {g.member_count} 人" if g.member_count else ""
        print(f"  {g.name:<{width}}{members}{extra}")
    print("\n把要收集的群名填进 config.yaml 的 wechat.groups（支持部分匹配，但建议写全名）")
    return EXIT_OK


def cmd_collect(args, cfg) -> int:
    from wdr.pipeline import PipelineError, collect

    groups = [g for g in (args.groups or "").split(",") if g.strip()] or None
    result = collect(cfg, date_str=args.date, groups=groups, limit=args.limit)
    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        return EXIT_OK
    print(f"采集完成：{result.date}，{len(result.groups)} 个群，{len(result.messages)} 条消息")
    for w in result.warnings:
        print(f"  警告：{w}")
    print(f"已保存：{cfg.collected_path(result.date)}")
    return EXIT_OK


def cmd_build(args, cfg) -> int:
    from wdr.pipeline import PipelineError, build_report, load_collected, resolve_date

    if args.collected:
        result = load_collected(args.collected)
    else:
        date_str = resolve_date(args.date)
        path = cfg.collected_path(date_str)
        if not path.exists():
            raise PipelineError(f"没有 {date_str} 的采集结果：{path}\n请先执行 `wdr collect --date {date_str}`")
        result = load_collected(path)
    output = build_report(cfg, result, out_path=args.out)
    print(f"日报已生成：{output}")
    return EXIT_OK


def cmd_run(args, cfg) -> int:
    from wdr.pipeline import run

    groups = [g for g in (args.groups or "").split(",") if g.strip()] or None
    summary = run(cfg, date_str=args.date, groups=groups, limit=args.limit)
    if args.json:
        print(json.dumps(summary.to_dict(), ensure_ascii=False, indent=2))
        return EXIT_OK
    print(f"日报已生成：{summary.output}")
    print(f"  日期：{summary.date}  群数：{len(summary.groups)}  消息：{summary.message_count} 条")
    for w in summary.warnings:
        print(f"  警告：{w}")
    return EXIT_OK


def cmd_analyze_template(args, cfg) -> int:
    from wdr.report import analyze_template
    from wdr.report.base import ReportError

    path = Path(args.path) if args.path else cfg.template_path
    if not path.exists():
        raise ReportError(f"模板不存在：{path}")
    info = analyze_template(path)
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return EXIT_OK
    print(f"模板：{path}")
    print(f"格式：{info.get('format')}")
    print(f"占位符：{info.get('placeholders') or '（无）'}")
    print(f"标题/段落：{info.get('sections') or '（无）'}")
    preview = (info.get("preview") or "").strip()
    if preview:
        print("---- 预览 ----")
        print(preview[:400])
    return EXIT_OK


def cmd_gov_build(args, cfg) -> int:
    """《生产管控日报》：content JSON → 同版式 docx（stdout 单 JSON 契约）。"""
    from wdr.report.gov_report import GovReportError, render_gov_report

    try:
        result = render_gov_report(
            template_path=args.template,
            content=args.content,
            output_path=args.output,
            date=args.date,
        )
    except GovReportError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return EXIT_ERROR
    except FileNotFoundError as exc:
        print(json.dumps({"ok": False, "error": f"文件不存在：{exc}"}, ensure_ascii=False))
        return EXIT_ERROR
    except Exception as exc:  # noqa: BLE001 - 契约要求失败也给可读 JSON
        log.exception("gov-build 渲染失败")
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return EXIT_ERROR

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return EXIT_OK
    print(f"日报已生成：{result['output']}")
    print(f"  日期：{result['date']}  段落：{result['stats']['paragraphs']}  "
          f"表格：{result['stats']['tables']}")
    print(f"  统计表 {result['stats']['stats_rows']} 行，明细表 {result['stats']['detail_rows']} 行")
    for w in result["warnings"]:
        print(f"  警告：{w}")
    return EXIT_OK


def cmd_gov_tables(args, cfg) -> int:
    """作业计划 xlsx → 日报统计表/明细表/风险统计（stdout 单 JSON 契约）。"""
    from wdr.report.gov_tables import GovTablesError, parse_work_plan

    try:
        result = parse_work_plan(args.xlsx, date=args.date)
    except GovTablesError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return EXIT_ERROR
    except FileNotFoundError as exc:
        print(json.dumps({"ok": False, "error": f"文件不存在：{exc}"}, ensure_ascii=False))
        return EXIT_ERROR
    except Exception as exc:  # noqa: BLE001 - 契约要求失败也给可读 JSON
        log.exception("gov-tables 解析失败")
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return EXIT_ERROR

    if args.json:
        print(json.dumps(result, ensure_ascii=False))
        return EXIT_OK
    print(f"解析完成：{result['source_path']}")
    print(f"  日期：{result['date']}")
    print(f"  明细表 {len(result['detail_table']['rows'])} 行 / "
          f"统计表 {len(result['stats_table']['rows'])} 个单位行")
    risk = result["risk"]
    print(f"  风险：共 {risk['total_sites']} 处 / {risk['total_people']} 人，"
          f"Ⅱ级 {risk['level2_sites']} 处，Ⅲ级 {risk['level3_sites']} 处 / {risk['level3_people']} 人 "
          f"{risk['level3_by_major']}")
    for w in result["warnings"]:
        print(f"  警告：{w}")
    return EXIT_OK


def cmd_schedule(args, cfg) -> int:
    from wdr.scheduler import install, remove, status
    from wdr.pipeline import run

    action = args.action
    if action == "install":
        print(install(cfg, at=getattr(args, "at", None)))
        print(f"已注册：每天 {getattr(args, 'at', None) or cfg.schedule.time} 执行「{cfg.schedule.task_name}」")
        return EXIT_OK
    if action == "remove":
        print(remove(cfg) or "已删除（或本来就不存在）")
        return EXIT_OK
    if action == "status":
        st = status(cfg)
        print(json.dumps({k: v for k, v in st.items() if k != "raw"}, ensure_ascii=False, indent=2))
        if not st["installed"]:
            print("未注册计划任务；可执行 `wdr schedule install`")
        return EXIT_OK
    if action == "run-now":
        summary = run(cfg)
        print(f"已生成：{summary.output}（{summary.message_count} 条消息）")
        return EXIT_OK
    raise SystemExit(f"未知 schedule 动作：{action}")


def cmd_serve(args, cfg) -> int:
    from wdr.scheduler import run_loop

    run_loop(cfg, at=getattr(args, "at", None))
    return EXIT_OK


COMMANDS = {
    "init": cmd_init,
    "doctor": cmd_doctor,
    "groups": cmd_groups,
    "collect": cmd_collect,
    "build": cmd_build,
    "run": cmd_run,
    "analyze-template": cmd_analyze_template,
    "gov-build": cmd_gov_build,
    "gov-tables": cmd_gov_tables,
    "schedule": cmd_schedule,
    "serve": cmd_serve,
}


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return EXIT_USAGE

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        if args.command not in ("gov-build", "gov-tables"):
            print(f"配置错误：{exc}", file=sys.stderr)
            return EXIT_ERROR
        # gov-build / gov-tables 不依赖 config.yaml，允许在无配置目录直接调用
        cfg = None

    setup_logging(cfg if args.command != "init" else None, verbose=args.verbose, quiet=args.quiet)
    if args.command in ("gov-build", "gov-tables"):
        # 契约：stdout 只输出一个 JSON —— 日志全部改走 stderr
        for handler in logging.getLogger().handlers:
            if type(handler) is logging.StreamHandler:
                handler.stream = sys.stderr

    from wdr.pipeline import PipelineError
    from wdr.report.base import ReportError
    from wdr.scheduler import SchedulerError
    from wdr.wechat.base import WeChatSourceError

    handler = COMMANDS[args.command]
    try:
        return handler(args, cfg)
    except (ConfigError, PipelineError, ReportError, SchedulerError, WeChatSourceError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print("\n已取消", file=sys.stderr)
        return 130
    except Exception as exc:  # 未预期异常：留日志栈，给用户可读提示
        log.exception("未预期错误")
        print(f"未预期错误：{exc}（详细堆栈见日志）", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
