"""定时任务：注册到 Windows 计划任务，或前台循环运行.

Windows 下推荐用 ``schtasks`` 注册每天固定时间执行一次，脚本本身不常驻：

    wdr schedule install          # 按 config.yaml 的 schedule.time 注册
    wdr schedule status
    wdr schedule remove

没有管理员权限也能注册「当前用户」的每日任务；如果公司策略禁止，
可用 ``wdr serve --loop`` 让程序常驻循环，或手动 ``wdr run``。
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import sys
import time as _time
from datetime import datetime, timedelta
from pathlib import Path

from wdr.config import AppConfig

log = logging.getLogger(__name__)

LAUNCHER_NAME = "run-daily.bat"


class SchedulerError(RuntimeError):
    """计划任务注册/删除失败。"""


def python_exe() -> str:
    """返回当前解释器路径（venv 里的 python.exe）。"""
    return sys.executable


def launcher_path(cfg: AppConfig) -> Path:
    return cfg.root / LAUNCHER_NAME


def write_launcher(cfg: AppConfig) -> Path:
    """生成计划任务要调用的 .bat 启动器（固定项目目录、带日志重定向）。"""
    path = launcher_path(cfg)
    log_dir = cfg.resolve(cfg.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    content = (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        f'cd /d "{cfg.root}"\r\n'
        f'"{python_exe()}" -m wdr run >> "{log_dir / "scheduled.log"}" 2>&1\r\n'
    )
    # 用二进制写，避免文本模式的换行转换把 CRLF 再放大一次
    path.write_bytes(content.encode("utf-8"))
    return path


def _run_schtasks(args: list[str]) -> subprocess.CompletedProcess:
    if shutil.which("schtasks") is None:
        raise SchedulerError("找不到 schtasks（非 Windows 或 PATH 异常）")
    try:
        return subprocess.run(
            ["schtasks", *args],
            capture_output=True,
            text=True,
            encoding="gbk",
            errors="replace",
            timeout=60,
        )
    except subprocess.TimeoutExpired as exc:
        raise SchedulerError("schtasks 执行超时") from exc


_WEEKDAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")


def install(cfg: AppConfig, at: str | None = None) -> str:
    """注册（或覆盖）计划任务，返回 schtasks 输出。

    ``schedule.days`` 为全部 7 天时用 ``/SC DAILY``（不带 ``/D``，否则 schtasks
    报 “/D option is not applicable”）；只勾选部分天时用 ``/SC WEEKLY /D``。
    """
    when = at or cfg.schedule.time
    bat = write_launcher(cfg)
    raw_days = {d.strip().upper() for d in (cfg.schedule.days or "").split(",") if d.strip()}
    days = [d for d in _WEEKDAYS if d in raw_days] or list(_WEEKDAYS)
    args = ["/Create", "/TN", cfg.schedule.task_name, "/TR", f'"{bat}"']
    if set(days) == set(_WEEKDAYS):
        args += ["/SC", "DAILY"]
    else:
        args += ["/SC", "WEEKLY", "/D", ",".join(days)]
    args += ["/ST", when, "/F"]              # /F：已存在则覆盖
    result = _run_schtasks(args)
    out = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0:
        raise SchedulerError(f"注册计划任务失败（exit={result.returncode}）：{out.strip()}")
    log.info("已注册计划任务 %r，%s %s 执行：%s", cfg.schedule.task_name,
             "每天" if set(days) == set(_WEEKDAYS) else "每周 " + ",".join(days), when, bat)
    return out.strip()


def remove(cfg: AppConfig) -> str:
    result = _run_schtasks(["/Delete", "/TN", cfg.schedule.task_name, "/F"])
    out = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0 and "找不到" not in out and "cannot find" not in out.lower():
        raise SchedulerError(f"删除计划任务失败（exit={result.returncode}）：{out.strip()}")
    return out.strip()


def status(cfg: AppConfig) -> dict:
    """查询计划任务状态，返回 {installed, info, next_run?}。"""
    result = _run_schtasks(["/Query", "/TN", cfg.schedule.task_name, "/V", "/FO", "LIST"])
    out = ((result.stdout or "") + (result.stderr or "")).strip()
    installed = result.returncode == 0
    info: dict[str, str] = {}
    if installed:
        for line in out.splitlines():
            if ":" in line:
                k, _, v = line.partition(":")
                info[k.strip()] = v.strip()
    return {"installed": installed, "raw": out, "info": info, "launcher": str(launcher_path(cfg))}


def run_loop(cfg: AppConfig, at: str | None = None) -> None:
    """前台常驻：每天 `schedule.time` 跑一次 run。Ctrl+C 退出。"""
    from wdr.pipeline import run as run_once

    when = at or cfg.schedule.time
    hh, mm = (int(x) for x in when.split(":"))
    log.info("进入循环模式，每天 %02d:%02d 生成日报（Ctrl+C 退出）", hh, mm)
    while True:
        now = datetime.now()
        nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        wait = (nxt - now).total_seconds()
        log.info("下次执行：%s（%.1f 分钟后）", nxt.isoformat(timespec="seconds"), wait / 60)
        try:
            _time.sleep(wait)
        except KeyboardInterrupt:
            log.info("收到中断，退出循环")
            return
        try:
            summary = run_once(cfg)
            log.info("已生成：%s（%d 条消息）", summary.output, summary.message_count)
        except Exception:
            log.exception("定时任务执行失败（下一轮继续）")
