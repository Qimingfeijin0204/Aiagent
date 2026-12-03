# -*- coding: utf-8 -*-
"""WDR 引擎 CLI —— DSH 插件与 WDR 之间的唯一 JSON 契约入口。

设计目标（与 ``python -m wdr`` 人类 CLI 并存，互不替代）：

* **stdout 只有一个 JSON 文档**：所有日志、第三方库的 print、错误原文全部走
  ``stderr``；插件按 ``json.loads(stdout)`` 解析即可，绝不混入日志行。
* **成功/失败统一信封**：成功 ``{"ok": true, "command": ..., ...}``；
  失败 ``{"ok": false, "command": ..., "error": {code, message, action}}``。
* **相对路径基准固定**：``--config/--content/--template/--output`` 里的相对路径
  一律相对 **WDR 项目根目录**（本脚本上级目录），与子进程的 cwd 无关。
* **两种渲染后端**：``build --mode wdr|gov|auto``
  - ``wdr``：旧模板链路（``wdr.pipeline.build_report``，md/txt/docx/xlsx 模板）；
  - ``gov``：转发给 ``python -m wdr gov-build --date --template --content --output --json``
    （生产管控日报，由 report-template 提供；未实现时返回 ``GOV_BUILD_UNAVAILABLE``）。

用法::

    .venv\\Scripts\\python.exe scripts\\wdr_engine.py doctor  --json
    .venv\\Scripts\\python.exe scripts\\wdr_engine.py groups  --json [--query 关键词]
    .venv\\Scripts\\python.exe scripts\\wdr_engine.py collect --date 2026-11-10 --groups 群A,群B --json
    .venv\\Scripts\\python.exe scripts\\wdr_engine.py build   --date 2026-11-10 --content data/collected-2026-11-10.json --template examples/sample-template.md --json
    .venv\\Scripts\\python.exe scripts\\wdr_engine.py build --mode gov --date 2026-11-10 --content content.json --template 生产管控日报.template.docx --output output/日报.docx --json

完整契约见 ``docs/engine-cli.md``。
"""
from __future__ import annotations

import argparse
import importlib
import json
import logging
import os
import re
import struct
import subprocess
import sys
import traceback
from datetime import date as _date
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

ENGINE_VERSION = "1.0.4"
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_CONFIG = 3

log = logging.getLogger("wdr.engine")


# ======================================================================
# 错误模型
# ======================================================================
class EngineError(Exception):
    """带错误码/可操作提示的引擎错误（会被翻译成 JSON error 对象）。"""

    def __init__(self, code: str, message: str, action: str = "",
                 exit_code: int = EXIT_ERROR):
        super().__init__(message)
        self.code = code
        self.message = message
        self.action = action
        self.exit_code = exit_code


class UsageError(Exception):
    """命令行参数不合法（argparse 的 error 被转成它，便于输出 JSON）。"""


def _error_payload(command: str | None, exc: EngineError) -> dict[str, Any]:
    return {
        "ok": False,
        "command": command,
        "error": {
            "code": exc.code,
            "message": exc.message,
            "action": exc.action,
        },
    }


def _wechat_action(code: str) -> str:
    if code == "WECHAT_NOT_RUNNING":
        return (
            "先打开并登录微信 4.x 并保持运行；然后在普通 PowerShell 里执行一次 "
            ".venv\\Scripts\\python.exe scripts\\warm_keys.py 缓存数据库密钥。"
        )
    if code == "WECHAT_KEY_UNAVAILABLE":
        return (
            "在普通 PowerShell（非受限/非沙箱终端）执行一次 "
            ".venv\\Scripts\\python.exe scripts\\warm_keys.py；若微信以管理员身份运行，"
            "请用管理员 PowerShell 执行。缓存成功后本命令即可用（微信关闭也能读）。"
        )
    return "运行 doctor 自检，或执行 python -m wechatauto.diagnose_keys 排查。"


def classify_error(exc: BaseException) -> EngineError:
    """把任意异常翻译成带错误码的 ``EngineError``。"""
    if isinstance(exc, EngineError):
        return exc
    from wdr.config import ConfigError
    from wdr.pipeline import PipelineError
    from wdr.report.base import ReportError
    from wdr.wechat.base import WeChatSourceError

    msg = str(exc) or exc.__class__.__name__
    low = msg.lower()

    if isinstance(exc, ConfigError):
        return EngineError(
            "CONFIG_INVALID", f"配置无效：{msg}",
            "修正 config.yaml（可参考 config.example.yaml），或用 -c 指定配置",
            EXIT_CONFIG,
        )
    if isinstance(exc, WeChatSourceError):
        if "密钥" in msg or "key" in low:
            code = "WECHAT_KEY_UNAVAILABLE"
        elif "未检测到 weixin.exe" in low or "微信未运行" in msg or "未登录" in msg:
            code = "WECHAT_NOT_RUNNING"
        else:
            code = "WECHAT_SOURCE_ERROR"
        return EngineError(code, msg, _wechat_action(code), EXIT_ERROR)
    if isinstance(exc, PipelineError):
        if "不存在或你不是成员" in msg or "找不到微信群" in msg:
            return EngineError(
                "GROUP_NOT_FOUND", msg,
                "先运行 groups 查看当前群名（注意支持部分匹配，但重名需写全名）",
                EXIT_ERROR,
            )
        if "没有配置要收集的群" in msg:
            return EngineError(
                "GROUPS_NOT_CONFIGURED", msg,
                "在 config.yaml 的 wechat.groups 填群名，或运行时传 --groups 群A,群B",
                EXIT_ERROR,
            )
        if "没有找到群" in msg or "群" in msg and "不存在" in msg:
            return EngineError("GROUP_NOT_FOUND", msg, "先运行 groups 查看群列表", EXIT_ERROR)
        return EngineError("PIPELINE_ERROR", msg, "检查配置与输入参数后重试", EXIT_ERROR)
    if isinstance(exc, ReportError):
        return EngineError(
            "TEMPLATE_ERROR", msg, "检查模板文件是否存在、格式是否受支持", EXIT_ERROR,
        )
    if isinstance(exc, FileNotFoundError):
        return EngineError(
            "FILE_NOT_FOUND", msg, "检查路径是否正确（相对路径以 WDR 项目根目录为准）",
            EXIT_ERROR,
        )
    if isinstance(exc, PermissionError):
        return EngineError(
            "PERMISSION_DENIED", msg,
            "换到普通用户终端/可写目录，或检查文件是否被占用", EXIT_ERROR,
        )
    if isinstance(exc, subprocess.TimeoutExpired):
        return EngineError(
            "TIMEOUT", f"子进程超时：{msg}", "检查微信/模板转换是否卡住，或稍后重试",
            EXIT_ERROR,
        )
    return EngineError(
        "INTERNAL", msg,
        "查看 stderr 里的详细堆栈，并运行 doctor 自检",
        EXIT_ERROR,
    )


# ======================================================================
# 路径与配置
# ======================================================================
def _resolve(path_str: str | None) -> str:
    """相对路径一律相对 WDR 项目根目录解析（与子进程 cwd 无关）。"""
    if not path_str:
        return ""
    p = Path(str(path_str))
    return str(p if p.is_absolute() else (PROJECT_ROOT / p))


def _default_config_path() -> str | None:
    for name in ("config.yaml", "config.example.yaml"):
        cand = PROJECT_ROOT / name
        if cand.exists():
            return str(cand)
    return None


def _load_cfg(args) -> Any:
    from wdr.config import ConfigError, load_config

    path = _resolve(getattr(args, "config", None)) or _default_config_path()
    try:
        cfg = load_config(path)
    except ConfigError as exc:
        raise EngineError(
            "CONFIG_INVALID", f"配置无效：{exc}",
            "修正 config.yaml（可参考 config.example.yaml），或用 -c 指定配置",
            EXIT_CONFIG,
        ) from exc
    source = getattr(args, "source", None)
    if source:
        cfg.wechat.source = str(source).strip().lower()
    if getattr(args, "db_storage", None):
        cfg.wechat.db_storage = _resolve(args.db_storage)
    if getattr(args, "wechat_exe", None):
        cfg.wechat.wechat_exe = _resolve(args.wechat_exe)
    if getattr(args, "timeout", None):
        cfg.wechat.replica_timeout = int(args.timeout)
    return cfg


def _setup_logging(cfg, args) -> None:
    """日志只走 stderr（stdout 留给 JSON）；同时避免重复 Handler。"""
    level = logging.INFO
    if getattr(args, "verbose", False):
        level = logging.DEBUG
    if getattr(args, "quiet", False):
        level = logging.WARNING
    if cfg is not None:
        level = getattr(logging, str(cfg.log_level).upper(), level)
    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)-5s %(name)s | %(message)s", "%Y-%m-%d %H:%M:%S",
    ))
    root.addHandler(handler)


# ======================================================================
# 参数解析
# ======================================================================
class _Parser(argparse.ArgumentParser):
    def error(self, message):  # noqa: D401 - argparse 约定
        raise UsageError(message)


def _add_global(parser: argparse.ArgumentParser, suppress: bool) -> None:
    default = argparse.SUPPRESS if suppress else None
    parser.add_argument("--config", "-c", default=default,
                        help="配置文件路径（默认 <项目根>/config.yaml）")
    parser.add_argument("--verbose", "-v", action="store_true",
                        default=argparse.SUPPRESS if suppress else False,
                        help="stderr 输出调试日志")
    parser.add_argument("--quiet", "-q", action="store_true",
                        default=argparse.SUPPRESS if suppress else False,
                        help="stderr 只输出警告和错误")
    # 机器模式下 --json 是默认行为，这里接受该参数以保持与 `python -m wdr` 用法一致
    parser.add_argument("--json", action="store_true",
                        default=argparse.SUPPRESS if suppress else False,
                        help="输出 JSON（本引擎始终输出 JSON，该参数为兼容保留）")


def _add_source_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--source", choices=["replica", "mock", "json"],
                        help="覆盖 config.yaml 的 wechat.source（冒烟测试可用 mock）")
    parser.add_argument("--db-storage", help="覆盖微信 db_storage 目录")
    parser.add_argument("--wechat-exe", help="覆盖 Weixin.exe 路径")
    parser.add_argument("--timeout", type=int, help="读库超时秒数（覆盖 wechat.replica_timeout）")


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="wdr_engine.py",
        description="WDR 引擎 JSON CLI（DSH 插件入口）：stdout 只输出一个 JSON。",
        epilog="示例：wdr_engine.py groups --json → wdr_engine.py collect --date today --groups 群A --json",
    )
    _add_global(p, suppress=False)
    p.add_argument("--version", action="store_true", help="输出引擎/引擎版本 JSON")

    common = argparse.ArgumentParser(add_help=False)
    _add_global(common, suppress=True)

    sub = p.add_subparsers(dest="command", metavar="<命令>")

    s = sub.add_parser("version", parents=[common], help="输出引擎/WDR/Python 版本")

    s = sub.add_parser("doctor", parents=[common], help="环境自检（依赖/微信/密钥/模板）")
    _add_source_args(s)

    s = sub.add_parser("groups", parents=[common], help="列出微信群")
    _add_source_args(s)
    s.add_argument("--query", default="", help="按群名/备注/username 过滤")
    s.add_argument("--limit", type=int, default=0, help="最多返回多少个（0=全部）")

    s = sub.add_parser("collect", parents=[common], help="采集某天群消息 → data/collected-<date>.json")
    _add_source_args(s)
    s.add_argument("--date", default="today", help="today | yesterday | YYYY-MM-DD")
    s.add_argument("--groups", default=None, help="群名，逗号分隔（覆盖配置 wechat.groups）")
    s.add_argument("--group", action="append", default=[], help="群名，可重复（与 --groups 合并）")
    s.add_argument("--limit", type=int, default=2000, help="每群最多取多少条（默认 2000）")
    s.add_argument("--data-dir", help="采集结果目录（覆盖 config.collected_dir）")
    s.add_argument("--no-save", action="store_true", help="只返回 JSON，不落盘 collected-*.json")

    s = sub.add_parser("build", parents=[common], help="渲染日报（wdr 旧模板 / gov 生产管控日报）")
    s.add_argument("--date", default=None,
                   help="today | yesterday | YYYY-MM-DD；省略时 wdr 用 today、gov 用 content.date")
    s.add_argument("--content", help="内容 JSON：wdr 模式=collected-*.json；gov 模式=日报内容 JSON")
    s.add_argument("--collected", help="--content 的别名（旧用法）")
    s.add_argument("--template", help="模板路径（.md/.txt/.docx/.xlsx 或生产管控日报 .docx）")
    s.add_argument("--output", "--out", dest="output", help="输出文件路径（默认按 config.report.output）")
    s.add_argument("--mode", choices=["auto", "wdr", "gov"], default="auto",
                   help="渲染后端：auto（默认，按 content 结构判断）/ wdr（旧模板）/ gov（生产管控日报）")

    s = sub.add_parser("attachments", parents=[common],
                       help="发现某天的微信群文件附件（作业计划 xlsx/生产管控日报等，只读）")
    s.add_argument("--date", default="today", help="today | yesterday | YYYY-MM-DD")
    s.add_argument("--dir", "--root", dest="dir",
                   help="微信 msg/file 根目录（也接受账号目录/xwechat_files 目录；默认自动定位）")
    s.add_argument("--kinds", help="按扩展名过滤，逗号分隔，如 xlsx,docx,doc,pdf,zip")

    s = sub.add_parser("gov-tables", parents=[common],
                       help="作业计划 xlsx → 生产管控日报表格（转发 wdr gov-tables）")
    s.add_argument("--xlsx", help="作业计划 .xlsx 路径（通常取 attachments 的 primary.work_plan）")
    s.add_argument("--date", default=None,
                   help="YYYY-MM-DD；省略时用文件名里的日期")
    s.add_argument("--output", help="可选：把归一化 JSON 结果写入该文件")
    s.add_argument("--switching-operations", type=int, default=None,
                   help="可选：已知「变电专业Ⅲ级及以上倒闸操作」处数时覆盖 risk.switching_operations"
                        "（不传=保持原 null；传 0 也会生成对应文字句）")
    s.add_argument("--switching-note", default=None,
                   help="可选：倒闸操作数值来源说明（写入 risk.switching_note；空串视为不传）")
    return p


# ======================================================================
# JSON 工具
# ======================================================================
def _extract_json_object(text: str) -> Any:
    """从可能混有日志行的文本里抠出第一个合法 JSON 对象/数组。"""
    text = (text or "").strip()
    if not text:
        return None
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, (dict, list)) else None
    except (json.JSONDecodeError, ValueError):
        pass
    decoder = json.JSONDecoder()
    for idx, ch in enumerate(text):
        if ch not in "[{":
            continue
        try:
            obj, _end = decoder.raw_decode(text[idx:])
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(obj, (dict, list)):
            return obj
    return None


def _looks_like_gov_content(path: str) -> bool:
    """content JSON 是否像「生产管控日报」的内容结构。

    生产管控日报 schema（见 docs/gov-template-format.md）顶层固定含
    ``department``，并按栏目分 ``operation`` / ``risk`` / ``weather`` /
    ``major_event_protection``，两张表 ``stats_table`` / ``detail_table``。
    旧 WDR 采集结果则含 ``messages`` / ``groups`` / ``collected_at``。
    用「命中任一 gov 结构键 且 不含 WDR 采集特征键」判断，避免抢错后端。
    """
    if not path:
        return False
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return False
    if not isinstance(data, dict):
        return False
    gov_keys = {
        "sections", "tables", "department",
        "operation", "risk", "weather", "major_event_protection",
        "stats_table", "detail_table",
    }
    wdr_keys = {"messages", "groups", "collected_at"}
    return bool(gov_keys & set(data)) and not (wdr_keys & set(data))


def _emit(stream, payload: dict[str, Any]) -> None:
    """把唯一 JSON 写到真正的 stdout（UTF-8、带换行、立即 flush）。"""
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - 非 TextIOWrapper（如重定向到管道）时忽略
        pass
    stream.write(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    stream.write("\n")
    stream.flush()


# ======================================================================
# doctor 检查项
# ======================================================================
def _check_python() -> dict[str, Any]:
    bits = struct.calcsize("P") * 8
    return {
        "ok": bits == 64 and sys.version_info >= (3, 9),
        "version": sys.version.split()[0],
        "executable": sys.executable,
        "bits": bits,
        "detail": "Python 3.9+ 且 64 位（微信 4.x 为 64 位进程）",
    }


def _check_dependencies() -> dict[str, Any]:
    versions: dict[str, str] = {}
    missing: list[str] = []
    for mod in ("yaml", "docx", "openpyxl", "cryptography"):
        try:
            importlib.import_module(mod)
        except Exception as exc:  # noqa: BLE001 - 只报告缺失
            missing.append(f"{mod}（{type(exc).__name__}）")
    try:
        import wechatauto  # noqa: F401

        versions["wechatauto"] = str(getattr(wechatauto, "__version__", "") or "")
    except Exception as exc:  # noqa: BLE001
        missing.append(f"wechatauto（{type(exc).__name__}）")
    try:
        from importlib.metadata import version as _pkg_version

        versions["wechatauto-replica"] = _pkg_version("wechatauto-replica")
    except Exception:  # noqa: BLE001 - 元数据缺失不影响功能
        pass
    return {
        "ok": not missing,
        "missing": missing,
        "versions": versions,
        "detail": "依赖齐全" if not missing else "缺失依赖：" + "、".join(missing),
    }


def _check_wechat(cfg) -> dict[str, Any]:
    from wdr.wechat.base import WeChatSourceError, create_source

    try:
        src = create_source(cfg.wechat)
        health = src.health()
    except WeChatSourceError as exc:
        return {"ok": False, "detail": str(exc)}
    except Exception as exc:  # noqa: BLE001 - doctor 不允许抛
        return {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
    check = dict(health or {})
    check["ok"] = bool(check.get("ok"))
    check.setdefault("detail", "")
    return check


def _check_template(cfg) -> dict[str, Any]:
    path = cfg.template_path
    if not path.exists():
        return {"ok": False, "path": str(path), "detail": f"模板不存在：{path}"}
    try:
        from wdr.report import analyze_template

        info = analyze_template(path) or {}
    except Exception as exc:  # noqa: BLE001 - doctor 不允许抛
        return {"ok": False, "path": str(path), "detail": f"模板解析失败：{exc}"}
    return {
        "ok": True,
        "path": str(path),
        "format": info.get("format"),
        "placeholders": list(info.get("placeholders") or []),
        "sections": len(info.get("sections") or []),
        "detail": "模板可解析",
    }


def cmd_doctor(args, cfg) -> dict[str, Any]:
    checks = {
        "python": _check_python(),
        "dependencies": _check_dependencies(),
        "wechat": _check_wechat(cfg),
        "template": _check_template(cfg),
    }
    ok = all(checks[k]["ok"] for k in ("python", "dependencies", "wechat", "template"))
    payload: dict[str, Any] = {
        "ok": ok,
        "command": "doctor",
        "source": cfg.wechat.source,
        "config_path": str(cfg.config_path),
        "project_root": str(cfg.root),
        "checks": checks,
        "warnings": list(cfg.warnings),
    }
    if not ok:
        if not checks["wechat"]["ok"]:
            code, message = "WECHAT_NOT_READY", checks["wechat"]["detail"]
            action = checks["wechat"].get("detail") or _wechat_action("WECHAT_KEY_UNAVAILABLE")
        elif not checks["dependencies"]["ok"]:
            code, message = "DEPENDENCIES_MISSING", checks["dependencies"]["detail"]
            action = (
                "安装依赖：uv pip install --python .venv\\Scripts\\python.exe "
                "-r requirements.txt"
            )
        elif not checks["template"]["ok"]:
            code, message = "TEMPLATE_ERROR", checks["template"]["detail"]
            action = "把模板放到项目里，或修改 config.yaml 的 report.template"
        else:
            code, message = "ENV_NOT_READY", "环境未就绪"
            action = "检查 Python 版本与配置"
        payload["error"] = {"code": code, "message": message, "action": action}
    return payload


# ======================================================================
# 各命令
# ======================================================================
def cmd_version(args, cfg) -> dict[str, Any]:
    from wdr import __version__ as wdr_version

    return {
        "ok": True,
        "command": "version",
        "engine_version": ENGINE_VERSION,
        "wdr_version": wdr_version,
        "python": sys.version.split()[0],
        "project_root": str(PROJECT_ROOT),
    }


def cmd_groups(args, cfg) -> dict[str, Any]:
    from wdr.wechat.base import create_source

    groups = create_source(cfg.wechat).list_groups(query=getattr(args, "query", "") or "")
    limit = int(getattr(args, "limit", 0) or 0)
    if limit > 0:
        groups = groups[:limit]
    data = [g.to_dict() for g in groups]
    return {
        "ok": True,
        "command": "groups",
        "source": cfg.wechat.source,
        "count": len(data),
        "groups": data,
    }


def _group_names(args) -> list[str]:
    names: list[str] = []
    raw = getattr(args, "groups", None) or ""
    for part in str(raw).split(","):
        name = part.strip()
        if name:
            names.append(name)
    for name in getattr(args, "group", None) or []:
        name = str(name).strip()
        if name:
            names.append(name)
    return list(dict.fromkeys(names))


def cmd_collect(args, cfg) -> dict[str, Any]:
    from wdr.pipeline import collect, resolve_date

    if getattr(args, "data_dir", None):
        cfg.collected_dir = _resolve(args.data_dir)
    date_str = resolve_date(getattr(args, "date", None) or "today")
    names = _group_names(args) or None
    result = collect(
        cfg,
        date_str=date_str,
        groups=names,
        limit=int(getattr(args, "limit", 2000) or 2000),
        save=not getattr(args, "no_save", False),
    )
    data_path = ""
    if not getattr(args, "no_save", False):
        data_path = str(cfg.collected_path(result.date))
    return {
        "ok": True,
        "command": "collect",
        "date": result.date,
        "collected_at": result.collected_at,
        "groups": [g.to_dict() for g in result.groups],
        "messages": [m.to_dict() for m in result.messages],
        "warnings": list(result.warnings),
        "data_path": data_path,
        "group_count": len(result.groups),
        "message_count": len(result.messages),
        "partial": any(result.warnings),
        "source": cfg.wechat.source,
    }


def _build_wdr(args, cfg, date_str: str, content: str, template: str,
               output: str) -> dict[str, Any]:
    from wdr.pipeline import build_report, load_collected

    if content:
        collected = load_collected(content)
        collected_from = content
    else:
        path = cfg.collected_path(date_str)
        if not path.exists():
            raise EngineError(
                "COLLECT_FILE_NOT_FOUND",
                f"没有 {date_str} 的采集结果：{path}",
                f"先运行 collect --date {date_str}，或用 --content 指定 collected JSON",
                EXIT_ERROR,
            )
        collected = load_collected(path)
        collected_from = str(path)
    if template:
        cfg.report.template = template
    tpl_path = cfg.template_path
    if not tpl_path.exists():
        raise EngineError(
            "TEMPLATE_NOT_FOUND", f"日报模板不存在：{tpl_path}",
            "检查 --template 或 config.yaml 的 report.template", EXIT_ERROR,
        )
    out = build_report(cfg, collected, out_path=output or None)
    return {
        "ok": True,
        "command": "build",
        "mode": "wdr",
        "date": collected.date,
        "output": str(out),
        "template": str(tpl_path),
        "collected": collected_from,
        "message_count": len(collected.messages),
        "warnings": list(collected.warnings),
    }


def _build_gov(args, cfg, date_str: str | None, content: str, template: str,
               output: str) -> dict[str, Any]:
    if not template:
        raise EngineError(
            "USAGE", "gov 模式需要 --template <生产管控日报 .doc / .docx 模板>",
            "示例：build --mode gov --date 2026-11-10 --template examples/生产管控日报.template.doc "
            "--content content.json --output output/日报.doc", EXIT_USAGE,
        )
    if not content:
        raise EngineError(
            "USAGE", "gov 模式需要 --content <日报内容 JSON>",
            "内容 JSON 的 schema 见 docs/gov-template-format.md", EXIT_USAGE,
        )
    if Path(template).suffix.lower() not in (".doc", ".docx"):
        raise EngineError(
            "USAGE",
            f"生产管控日报模板必须是 .doc 或 .docx（当前是 {Path(template).suffix or '无后缀'}）：{template}",
            "用 WPS/Word 另存为 .doc 或 .docx，或使用 examples/生产管控日报.template.doc", EXIT_USAGE,
        )

    cmd = [
        sys.executable, "-m", "wdr", "gov-build",
        "--template", template,
        "--content", content,
        "--json",
    ]
    # --date 传了才覆盖；不传时 gov-build 用 content.date（避免误改成 today）
    if date_str:
        cmd += ["--date", date_str]
    if output:
        cmd += ["--output", output]
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    try:
        proc = subprocess.run(
            cmd, cwd=str(PROJECT_ROOT), env=env, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=600,
        )
    except subprocess.TimeoutExpired as exc:
        raise EngineError(
            "TIMEOUT", f"gov-build 执行超过 600 秒：{exc}",
            "检查模板/内容是否过大，或 LibreOffice/Word 转换是否卡住", EXIT_ERROR,
        ) from exc

    stdout_text = proc.stdout or ""
    stderr_text = proc.stderr or ""
    if getattr(args, "verbose", False) and stderr_text:
        print(stderr_text, file=sys.stderr)
    if proc.returncode != 0:
        low = (stdout_text + stderr_text).lower()
        if proc.returncode == 2 and (
            "invalid choice" in low or "unrecognized arguments" in low
            or "gov-build" in low
        ):
            raise EngineError(
                "GOV_BUILD_UNAVAILABLE",
                "当前引擎还没有 gov-build 子命令（report-template 尚未完成实现）",
                "等 report-template 完成 python -m wdr gov-build 后重试；"
                "或改用 --mode wdr 走旧模板渲染",
                EXIT_ERROR,
            )
        detail = _extract_json_object(stdout_text)
        message = ""
        if isinstance(detail, dict):
            err = detail.get("error")
            if isinstance(err, dict):
                message = str(err.get("message") or "")
            elif isinstance(err, str):
                message = err
        message = message or stderr_text.strip() or stdout_text.strip() or (
            f"gov-build 退出码 {proc.returncode}"
        )
        raise EngineError(
            "GOV_BUILD_FAILED", message[:2000],
            "检查模板占位符与 content JSON 是否符合 docs/gov-template-format.md",
            EXIT_ERROR,
        )

    parsed = _extract_json_object(stdout_text)
    if not isinstance(parsed, dict):
        raise EngineError(
            "GOV_BUILD_FAILED", "gov-build 没有在 stdout 输出 JSON",
            "确认 report-template 已按契约实现 gov-build --json（stdout 只输出 JSON）",
            EXIT_ERROR,
        )
    return {
        "ok": True,
        "command": "build",
        "mode": "gov",
        "date": str(parsed.get("date") or date_str or ""),
        "output": str(parsed.get("output") or output or ""),
        "template": template,
        "content": content,
        "warnings": list(parsed.get("warnings") or []),
        "result": parsed,
    }


def cmd_build(args, cfg) -> dict[str, Any]:
    from wdr.pipeline import resolve_date

    raw_date = getattr(args, "date", None)
    date_str = resolve_date(raw_date) if raw_date else None
    content = _resolve(getattr(args, "content", None) or getattr(args, "collected", None))
    template = _resolve(getattr(args, "template", None))
    output = _resolve(getattr(args, "output", None))
    mode = str(getattr(args, "mode", "auto") or "auto").lower()
    if mode == "auto":
        mode = "gov" if _looks_like_gov_content(content) else "wdr"
    if mode == "gov":
        return _build_gov(args, cfg, date_str, content, template, output)
    if mode == "wdr":
        return _build_wdr(args, cfg, date_str or resolve_date(None), content,
                          template, output)
    raise EngineError(
        "USAGE", f"--mode 只能是 auto/wdr/gov，实际 {mode!r}",
        "重新指定 --mode", EXIT_USAGE,
    )


# ======================================================================
# gov-tables：作业计划 xlsx → 生产管控日报统计表/明细表/风险（转发 wdr gov-tables）
# ======================================================================
def _run_gov_tables_subprocess(xlsx: str, date_str: str | None) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-m", "wdr", "gov-tables", "--xlsx", xlsx, "--json"]
    if date_str:
        cmd += ["--date", date_str]
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    try:
        return subprocess.run(
            cmd, cwd=str(PROJECT_ROOT), env=env, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=300,
        )
    except subprocess.TimeoutExpired as exc:
        raise EngineError(
            "TIMEOUT", f"gov-tables 执行超过 300 秒：{exc}",
            "检查 xlsx 是否过大或文件是否被占用", EXIT_ERROR,
        ) from exc


def cmd_gov_tables(args, cfg) -> dict[str, Any]:
    from wdr.pipeline import resolve_date

    xlsx = _resolve(getattr(args, "xlsx", None))
    date_arg = getattr(args, "date", None)
    date_str = resolve_date(date_arg) if date_arg else None
    output = _resolve(getattr(args, "output", None))
    switching_operations = getattr(args, "switching_operations", None)
    # 空串/纯空白按「不传」处理，避免把来源写成空
    switching_note = str(getattr(args, "switching_note", "") or "").strip()
    if switching_operations is not None and (
        isinstance(switching_operations, bool) or switching_operations < 0
    ):
        raise EngineError(
            "USAGE", f"--switching-operations 必须是非负整数，实际 {switching_operations!r}",
            "请传 0/1/2… 这样的整数；未知就不传该参数（保持 null 语义）", EXIT_USAGE,
        )
    if not xlsx:
        raise EngineError(
            "USAGE", "gov-tables 需要 --xlsx <作业计划 .xlsx 路径>",
            "先用 attachments --date <date> --json 取 primary.work_plan，再传给 --xlsx",
            EXIT_USAGE,
        )
    if not Path(xlsx).is_file():
        raise EngineError(
            "XLSX_NOT_FOUND", f"作业计划 xlsx 不存在：{xlsx}",
            "检查路径；或用 attachments --date <date> --json 找到当天作业计划 xlsx", EXIT_ERROR,
        )

    proc = _run_gov_tables_subprocess(xlsx, date_str)
    stdout_text = proc.stdout or ""
    stderr_text = proc.stderr or ""
    if getattr(args, "verbose", False) and stderr_text:
        print(stderr_text, file=sys.stderr)

    parsed = _extract_json_object(stdout_text)
    if proc.returncode != 0:
        low = (stdout_text + stderr_text).lower()
        if proc.returncode == 2 and (
            "invalid choice" in low or "unrecognized arguments" in low
            or "gov-tables" in low
        ):
            raise EngineError(
                "GOV_TABLES_UNAVAILABLE",
                "当前引擎还没有 gov-tables 子命令（report-template 尚未合入）",
                "等 report-template 合入 python -m wdr gov-tables 后重试；"
                "或直接用 attachments 拿 xlsx 路径自行解析", EXIT_ERROR,
            )
        message = ""
        if isinstance(parsed, dict):
            err = parsed.get("error")
            message = str(err) if not isinstance(err, dict) else str(err.get("message") or "")
        message = message or stderr_text.strip() or stdout_text.strip() or (
            f"gov-tables 退出码 {proc.returncode}"
        )
        raise EngineError(
            "GOV_TABLES_FAILED", message[:2000],
            "确认 xlsx 是「国网黑龙江省电力有限公司作业计划」格式；"
            "或检查表头/合并单元格是否被改动", EXIT_ERROR,
        )
    if not isinstance(parsed, dict):
        raise EngineError(
            "GOV_TABLES_FAILED", "gov-tables 没有在 stdout 输出 JSON",
            "确认 python -m wdr gov-tables --json 已按契约实现（stdout 只输出 JSON）",
            EXIT_ERROR,
        )
    if parsed.get("ok") is False:
        error = parsed.get("error")
        message = str(error) if not isinstance(error, dict) else str(error.get("message") or error)
        raise EngineError(
            "GOV_TABLES_FAILED", message or "gov-tables 返回 ok=false",
            "确认 xlsx 是作业计划格式，或查看 -v 的 stderr 详情", EXIT_ERROR,
        )

    detail_table = parsed.get("detail_table") or {}
    stats_table = parsed.get("stats_table") or {}
    detail_rows = len(detail_table.get("rows") or [])
    stats_rows = len(stats_table.get("rows") or [])
    risk = dict(parsed.get("risk") or {})
    warnings = list(parsed.get("warnings") or [])
    # 可选覆盖：上游（插件/LLM 从《生产管控日报》正文或群消息抽取）已知倒闸数时传进来；
    # 不传则完全保持 gov-tables 的原始 null 行为。
    if switching_operations is not None:
        risk["switching_operations"] = int(switching_operations)
        if switching_note:
            risk["switching_note"] = switching_note
        # 覆盖后「无法从 xlsx 判定倒闸数」这条警告不再成立，剔除以避免误导
        warnings = [w for w in warnings if "倒闸操作" not in str(w)]
    elif switching_note:
        risk["switching_note"] = switching_note
    payload: dict[str, Any] = {
        "ok": True,
        "command": "gov-tables",
        "date": str(parsed.get("date") or date_str or ""),
        "source_path": str(parsed.get("source_path") or xlsx),
        "detail_table": detail_table,
        "stats_table": stats_table,
        "risk": risk,
        "warnings": warnings,
        "stats_check": parsed.get("stats_check"),
        "detail_rows": detail_rows,
        "stats_rows": stats_rows,
        "risk_total_sites": risk.get("total_sites"),
        "risk_total_people": risk.get("total_people"),
        "level3_sites": risk.get("level3_sites"),
        "output": "",
    }
    # 确定性句式（与真实日报对齐），只在传了数值时出现；N=0 也要出现该句
    if switching_operations is not None:
        payload["switching_operations_text"] = (
            "变电专业Ⅲ级及以上倒闸操作%d处。" % int(switching_operations)
        )
    if output:
        try:
            Path(output).parent.mkdir(parents=True, exist_ok=True)
            Path(output).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            raise EngineError(
                "WRITE_FAILED", f"写 gov-tables 结果失败：{output}（{exc}）",
                "换可写路径或检查磁盘空间", EXIT_ERROR,
            ) from exc
        payload["output"] = output
    return payload


# ======================================================================
# attachments：按日期发现微信群文件（只读文件系统，不需要数据库密钥）
# ======================================================================
ATTACH_KINDS = ("work_plan", "gov_report", "city_report", "issues", "other", "archive")
_KIND_RANK = {kind: idx for idx, kind in enumerate(ATTACH_KINDS)}

_ATTACH_ARCHIVE_EXTS = {"zip", "rar", "7z", "tar", "gz", "bz2"}
_ATTACH_XLSX_EXTS = {"xlsx", "xls", "xlsm", "csv"}

_CN_FULL_DATE_RE = re.compile(
    r"(?P<y>20\d{2})\s*年\s*(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*日")
_ISOISH_DATE_RE = re.compile(
    r"(?<!\d)(?P<y>20\d{2})[-/．.](?P<m>\d{1,2})[-/．.](?P<d>\d{1,2})(?!\d)")
_COMPACT_DATE_RE = re.compile(
    r"(?<!\d)(?P<y>20\d{2})(?P<m>0[1-9]|1[0-2])(?P<d>0[1-9]|[12]\d|3[01])(?!\d)")
_CN_MD_DATE_RE = re.compile(r"(?<!\d)(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*日")
_DOT_MD_DATE_RE = re.compile(r"(?<![\d.])(?P<m>\d{1,2})[.．](?P<d>\d{1,2})(?![\d.])")


def _normalize_ext(name: str) -> str:
    return Path(name).suffix.lower().lstrip(".")


def _valid_date(year: int, month: int, day: int) -> bool:
    try:
        _date(year, month, day)
    except ValueError:
        return False
    return True


def explicit_dates_in_name(name: str) -> list[tuple[int | None, int, int]]:
    """从附件文件名里提取所有显式日期，返回 ``[(year|None, month, day), ...]``。

    支持：``2026年11月10日``、``2026-11-10`` / ``2026.11.10`` / ``2026/11/10``、
    ``20261110``、``11月10日``、``11.10``（月.日）。年份缺省为 ``None``。

    带年份的写法优先：``11月10日`` / ``11.10`` 这类无年份匹配如果落在带年份
    匹配的区间内会被跳过（否则 ``2025年11月10日`` 会被误当成“今年 11月10日”）。
    """
    text = name or ""
    found: list[tuple[int | None, int, int]] = []
    spans: list[tuple[int, int]] = []

    def _add(year: str | None, month: str | None, day: str | None) -> None:
        try:
            m, d = int(month or 0), int(day or 0)
            y = int(year) if year else None
        except (TypeError, ValueError):
            return
        if not _valid_date(y or 2024, m, d):  # 2024 允许 2/29 这种写法
            return
        item = (y, m, d)
        if item not in found:
            found.append(item)

    def _inside(position: int) -> bool:
        return any(start <= position < end for start, end in spans)

    for regex in (_CN_FULL_DATE_RE, _ISOISH_DATE_RE, _COMPACT_DATE_RE):
        for match in regex.finditer(text):
            _add(match.group("y"), match.group("m"), match.group("d"))
            spans.append(match.span())
    for regex in (_CN_MD_DATE_RE, _DOT_MD_DATE_RE):
        for match in regex.finditer(text):
            if _inside(match.start()):
                continue
            _add(None, match.group("m"), match.group("d"))
    return found


def name_date_match(name: str, day: _date) -> str:
    """文件名与目标日期关系：``match`` / ``mismatch`` / ``none``（无显式日期）。"""
    dates = explicit_dates_in_name(name)
    if not dates:
        return "none"
    for year, month, day_in_name in dates:
        if year is not None and year != day.year:
            continue
        if month == day.month and day_in_name == day.day:
            return "match"
    return "mismatch"


def classify_attachment(name: str, ext: str) -> str:
    """附件归类：work_plan / gov_report / city_report / issues / other / archive。"""
    low = (name or "").casefold()
    if ext in _ATTACH_XLSX_EXTS and ("作业计划" in low or "作业表" in low or "作业" in low):
        return "work_plan"
    if "生产管控日报" in low:
        return "gov_report"
    if "地市日报" in low:
        return "city_report"
    if ext in _ATTACH_ARCHIVE_EXTS and "日报" in low:
        return "city_report"
    if "问题汇总" in low:
        return "issues"
    if ext in _ATTACH_ARCHIVE_EXTS:
        return "archive"
    return "other"


def _natural_key(text: str) -> list[tuple[int, Any]]:
    """自然排序键（数字按数值比较，中英文按 casefold 比较）。"""
    key: list[tuple[int, Any]] = []
    for token in re.split(r"(\d+)", text or ""):
        if not token:
            continue
        key.append((0, int(token)) if token.isdigit() else (1, token.casefold()))
    return key


def _variant_penalty(name: str) -> int:
    """同名副本 ``(1)``/``(2)`` 排在正本后（选 primary 时优先正本）。"""
    return 1 if re.search(r"\(\d+\)$", Path(name).stem) else 0


def _normalize_msg_file_root(path: Path) -> Path | None:
    """把各种入口目录归一成 ``.../msg/file`` 根。"""
    try:
        if not path.is_dir():
            return None
    except OSError:
        return None
    if (path / "msg" / "file").is_dir():
        return path / "msg" / "file"
    if path.name.casefold() == "file" and path.parent.name.casefold() == "msg":
        return path
    if path.name.casefold() == "msg" and (path / "file").is_dir():
        return path / "file"
    try:
        for child in path.iterdir():
            if child.is_dir() and re.fullmatch(r"\d{4}-\d{2}", child.name):
                return path
    except OSError:
        return None
    return None


def _root_recent_mtime(root: Path) -> float:
    try:
        return max((p.stat().st_mtime for p in root.iterdir() if p.is_dir()), default=0.0)
    except OSError:
        return 0.0


def find_msg_file_root(cfg, explicit: str = "") -> tuple[Path, str]:
    """定位微信 ``msg/file`` 根目录，返回 ``(root, root_source)``。

    探测顺序：``--dir`` 显式指定 > config ``wechat.db_storage`` 推导 >
    wechatauto 数据目录自动探测 > 常见默认目录。**不读数据库、不需要密钥**。
    """
    if explicit:
        raw = _resolve(explicit)
        got = _normalize_msg_file_root(Path(raw))
        if got is None:
            raise EngineError(
                "MSG_FILE_ROOT_NOT_FOUND",
                f"附件目录不存在或不是微信 msg/file 目录：{raw}",
                "传 --dir <账号目录>（含 msg/file）或 <数据目录>/msg/file", EXIT_ERROR,
            )
        return got, "explicit"

    db_storage = str(getattr(cfg.wechat, "db_storage", "") or "").strip()
    if db_storage:
        dbp = Path(_resolve(db_storage))
        account_dir = dbp.parent if dbp.name.casefold() == "db_storage" else dbp
        got = _normalize_msg_file_root(account_dir)
        if got is not None:
            return got, "config"

    bases: list[Path] = []
    try:
        from wechatauto.db import auto_detect_db_dir

        detected = auto_detect_db_dir()
    except Exception:  # noqa: BLE001 - 文件系统探测失败就退回常见目录
        detected = None
    if detected:
        bases.append(Path(detected))
    for base in (Path("D:/weixin/xwechat_files"),
                 Path.home() / "Documents" / "xwechat_files",
                 Path.home() / "xwechat_files"):
        bases.append(base)

    roots: list[Path] = []
    for base in bases:
        candidates = [base]
        try:
            if base.is_dir():
                candidates += [p for p in base.iterdir() if p.is_dir()]
        except OSError:
            continue
        for cand in candidates:
            got = _normalize_msg_file_root(cand)
            if got is not None and got not in roots:
                roots.append(got)
    if not roots:
        raise EngineError(
            "MSG_FILE_ROOT_NOT_FOUND",
            "没有找到微信文件目录（msg/file）：微信可能未安装/未登录，或数据目录被自定义。",
            "用 --dir 指定 <账号目录>（含 msg/file），或在 config.yaml "
            "的 wechat.db_storage 指定 db_storage 路径", EXIT_ERROR,
        )
    roots.sort(key=_root_recent_mtime, reverse=True)
    return roots[0], "auto"


def _attachment_month_dirs(root: Path, day: _date) -> list[Path]:
    """目标月份目录 + 上一个月目录（处理跨月文件）。"""
    months = [day.strftime("%Y-%m")]
    previous = (day.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    if previous not in months:
        months.append(previous)
    return [root / name for name in months if (root / name).is_dir()]


def cmd_attachments(args, cfg) -> dict[str, Any]:
    from wdr.pipeline import resolve_date

    day = _date.fromisoformat(resolve_date(getattr(args, "date", None) or "today"))
    root, root_source = find_msg_file_root(cfg, getattr(args, "dir", None))
    ext_filter = {
        part.strip().lower().lstrip(".")
        for part in str(getattr(args, "kinds", "") or "").split(",")
        if part.strip()
    }
    month_dirs = _attachment_month_dirs(root, day)
    warnings: list[str] = []
    if not month_dirs:
        warnings.append(
            f"未找到 {day:%Y-%m}（及上一个月）附件目录：{root}"
        )

    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    for month_dir in month_dirs:
        try:
            entries = sorted(month_dir.iterdir(), key=lambda p: p.name)
        except OSError as exc:
            warnings.append(f"读取目录失败：{month_dir}（{exc}）")
            continue
        for path in entries:
            try:
                if not path.is_file():
                    continue
                stat = path.stat()
            except OSError:
                continue
            ext = _normalize_ext(path.name)
            if ext_filter and ext not in ext_filter:
                continue
            abs_path = str(path.resolve())
            if abs_path in seen:
                continue
            name_state = name_date_match(path.name, day)
            if name_state == "mismatch":
                # 文件名里有明确日期但不等于目标日期 → 不参与 mtime 兜底，
                # 否则「11月7日…」这类旧文件会因为批量下载的 mtime 被算到当天
                continue
            matched_by = "name"
            if name_state == "none":
                try:
                    mtime = datetime.fromtimestamp(stat.st_mtime).astimezone()
                except (OSError, OverflowError, ValueError):
                    continue
                if mtime.date() != day:
                    continue
                matched_by = "mtime"
            else:
                mtime = datetime.fromtimestamp(stat.st_mtime).astimezone()
            seen.add(abs_path)
            items.append({
                "name": path.name,
                "path": abs_path,
                "ext": ext,
                "kind": classify_attachment(path.name, ext),
                "size": stat.st_size,
                "mtime": mtime.isoformat(timespec="seconds"),
                "matched_by": matched_by,
            })

    items.sort(key=lambda item: (
        0 if item["matched_by"] == "name" else 1,
        _KIND_RANK.get(item["kind"], 99),
        _variant_penalty(item["name"]),
        _natural_key(item["name"]),
    ))
    by_kind: dict[str, int] = {}
    for item in items:
        by_kind[item["kind"]] = by_kind.get(item["kind"], 0) + 1
    xlsx_paths = [item["path"] for item in items if item["ext"] in _ATTACH_XLSX_EXTS]
    primary: dict[str, str] = {}
    for item in items:
        primary.setdefault(item["kind"], item["path"])
    if not items:
        warnings.append(
            f"{day.isoformat()} 没有匹配到附件（已扫描 {len(month_dirs)} 个月份目录）"
        )
    return {
        "ok": True,
        "command": "attachments",
        "date": day.isoformat(),
        "root": str(root),
        "root_source": root_source,
        "month_dirs": [str(p) for p in month_dirs],
        "count": len(items),
        "by_kind": by_kind,
        "xlsx_paths": xlsx_paths,
        "primary": primary,
        "attachments": items,
        "warnings": warnings,
    }


HANDLERS = {
    "doctor": cmd_doctor,
    "groups": cmd_groups,
    "collect": cmd_collect,
    "build": cmd_build,
    "attachments": cmd_attachments,
    "gov-tables": cmd_gov_tables,
    "version": cmd_version,
}


# ======================================================================
# 入口
# ======================================================================
def main(argv: list[str] | None = None) -> int:
    real_stdout = sys.stdout
    try:
        args = build_parser().parse_args(argv)
    except UsageError as exc:
        _emit(real_stdout, _error_payload(None, EngineError(
            "USAGE", str(exc), "运行 --help 查看用法", EXIT_USAGE,
        )))
        return EXIT_USAGE
    except SystemExit as exc:  # --help 等 argparse 主动退出
        return int(exc.code or 0)

    command = getattr(args, "command", None)
    if getattr(args, "version", False) or command == "version":
        command = "version"
    if not command or command == "help":
        _emit(real_stdout, _error_payload(None, EngineError(
            "USAGE", "缺少子命令", "支持：doctor / groups / collect / build / version",
            EXIT_USAGE,
        )))
        return EXIT_USAGE

    payload: dict[str, Any]
    code = EXIT_OK
    # 执行阶段把 stdout 整体改道 stderr：库里的 print 绝不能污染 JSON 输出
    sys.stdout = sys.stderr
    try:
        cfg = None
        if command != "version":
            cfg = _load_cfg(args)
        _setup_logging(cfg, args)
        payload = HANDLERS[command](args, cfg)
        code = EXIT_OK if payload.get("ok", False) else EXIT_ERROR
    except EngineError as exc:
        payload = _error_payload(command, exc)
        code = exc.exit_code
        print(f"[wdr-engine] {exc.code}: {exc.message}", file=sys.stderr)
    except KeyboardInterrupt:
        payload = _error_payload(command, EngineError("CANCELLED", "已取消", "", EXIT_ERROR))
        code = 130
    except BaseException as exc:  # noqa: BLE001 - 兜底：保证 stdout 仍是合法 JSON
        traceback.print_exc(file=sys.stderr)
        payload = _error_payload(command, classify_error(exc))
        code = EXIT_ERROR
    finally:
        sys.stdout = real_stdout

    _emit(real_stdout, payload)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
