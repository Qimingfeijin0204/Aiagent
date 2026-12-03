"""采集 → 汇总 → 渲染 流水线.

调用关系::

    daemon/CLI
        └── pipeline.run()
              ├── pipeline.collect()   ← wdr.wechat（真实微信 / mock / json）
              └── pipeline.build_report() ← wdr.report（模板渲染）

流水线只做编排，不做具体读库/渲染细节，方便单测与替换实现。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date as _date
from datetime import datetime, time, timedelta
from pathlib import Path

from wdr.config import AppConfig
from wdr.models import CollectResult, GroupInfo
from wdr.report import analyze_template, build_context, render_report
from wdr.wechat.base import WeChatSource, WeChatSourceError, create_source

log = logging.getLogger(__name__)


class PipelineError(RuntimeError):
    """流水线无法继续（配置/消息源/模板问题）。"""


@dataclass
class RunSummary:
    """一次 `run` 的结果摘要，便于 CLI 输出与日志。"""

    date: str
    groups: list[str] = field(default_factory=list)
    message_count: int = 0
    collected_json: Path | None = None
    output: Path | None = None
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "date": self.date,
            "groups": self.groups,
            "message_count": self.message_count,
            "collected_json": str(self.collected_json) if self.collected_json else None,
            "output": str(self.output) if self.output else None,
            "warnings": self.warnings,
        }


# ---------------------------------------------------------------- 日期与窗口
def resolve_date(value: str | None = None) -> str:
    """把 'today' / 'yesterday' / 'YYYY-MM-DD' 解析成 YYYY-MM-DD。"""
    if not value or str(value).lower() in {"today", "今天"}:
        return _date.today().isoformat()
    if str(value).lower() in {"yesterday", "昨天"}:
        return (_date.today() - timedelta(days=1)).isoformat()
    try:
        return _date.fromisoformat(str(value)).isoformat()
    except ValueError as exc:
        raise PipelineError(f"日期格式不对：{value!r}，应为 YYYY-MM-DD / today / yesterday") from exc


def window_for(date_str: str, now: datetime | None = None) -> tuple[datetime, datetime]:
    """返回 [since, until) 本地时间窗口。

    * 当天：00:00 → now（不取未来）
    * 历史日期：00:00 → 次日 00:00
    """
    day = _date.fromisoformat(date_str)
    tz = (now or datetime.now().astimezone()).tzinfo
    since = datetime.combine(day, time(0, 0, 0), tzinfo=tz)
    until = datetime.combine(day + timedelta(days=1), time(0, 0, 0), tzinfo=tz)
    current = now or datetime.now().astimezone()
    if current < until:
        until = current
    if until <= since:  # 防御：时钟异常
        until = since + timedelta(seconds=1)
    return since, until


# ---------------------------------------------------------------- 群解析
def resolve_groups(source: WeChatSource, names: list[str]) -> list[GroupInfo]:
    """把配置里的群名解析成 GroupInfo。

    匹配优先级：显示名完全相等 → 备注相等 → 显示名包含 → 备注包含。
    找不到时抛 PipelineError，并附上候选群名方便用户改正。
    """
    if not names:
        raise PipelineError("没有配置要收集的群：请在 config.yaml 的 wechat.groups 里填群名（或先跑 `wdr groups` 查看）")

    available = source.list_groups()
    by_name = {g.name: g for g in available}
    by_remark = {g.remark: g for g in available if g.remark}

    resolved: list[GroupInfo] = []
    missing: list[str] = []
    for raw in names:
        key = raw.strip()
        if not key:
            continue
        hit = by_name.get(key) or by_remark.get(key)
        if hit is None:
            partial = [g for g in available if key in g.name or (g.remark and key in g.remark)]
            if len(partial) == 1:
                hit = partial[0]
            elif len(partial) > 1:
                names_preview = "、".join(g.name for g in partial[:8])
                raise PipelineError(
                    f"群名 {key!r} 匹配到多个群：{names_preview}；请写完整群名"
                )
        if hit is None:
            missing.append(key)
        elif hit not in resolved:
            resolved.append(hit)

    if missing:
        preview = "、".join(g.name for g in available[:15]) or "（无）"
        raise PipelineError(
            f"以下群不存在或你不是成员：{'、'.join(missing)}。当前可用的群（前 15 个）：{preview}"
        )
    return resolved


# ---------------------------------------------------------------- 采集
def collect(
    cfg: AppConfig,
    date_str: str | None = None,
    groups: list[str] | None = None,
    source: WeChatSource | None = None,
    limit: int = 2000,
    save: bool = True,
) -> CollectResult:
    """采集指定日期内的群消息，返回 CollectResult（默认同时落盘 JSON）。"""
    date_str = resolve_date(date_str)
    names = groups if groups is not None else cfg.wechat.groups
    src = source or create_source(cfg.wechat)
    since, until = window_for(date_str)
    log.info("采集 %s ~ %s，群：%s", since.isoformat(), until.isoformat(), names)

    try:
        resolved = resolve_groups(src, names)
    except WeChatSourceError as exc:
        raise PipelineError(str(exc)) from exc

    result = CollectResult(
        date=date_str,
        collected_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        groups=resolved,
    )
    for group in resolved:
        try:
            msgs = src.fetch_messages(group, since, until, limit=limit)
        except WeChatSourceError as exc:
            result.warnings.append(f"[{group.name}] 读取失败：{exc}")
            log.warning("群 %s 读取失败：%s", group.name, exc)
            continue
        except Exception as exc:  # 单个群失败不拖垮整次采集
            result.warnings.append(f"[{group.name}] 未知错误：{exc}")
            log.exception("群 %s 读取异常", group.name)
            continue
        result.messages.extend(msgs)
        log.info("群 %s：%d 条消息", group.name, len(msgs))

    result.messages.sort(key=lambda m: m.timestamp)

    if save:
        path = cfg.collected_path(date_str)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(result.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        log.info("已保存采集结果：%s", path)

    return result


def load_collected(path: str | Path) -> CollectResult:
    """从 data/collected-*.json 读回采集结果（离线重渲染）。"""
    p = Path(path)
    if not p.exists():
        raise PipelineError(f"采集文件不存在：{p}")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise PipelineError(f"采集文件不是合法 JSON：{p}（{exc}）") from exc
    return CollectResult.from_dict(data)


# ---------------------------------------------------------------- 渲染
def build_report(cfg: AppConfig, result: CollectResult, out_path: str | Path | None = None) -> Path:
    """用采集结果渲染日报，返回输出文件路径。"""
    template = cfg.template_path
    if not template.exists():
        raise PipelineError(
            f"日报模板不存在：{template}\n"
            "请把模板文件放进项目（或改 config.yaml 的 report.template），"
            "也可以先跑 `wdr analyze-template <模板>` 检查。"
        )

    ctx = build_context(
        messages=result.messages,
        groups=result.groups,
        date=result.date,
        warnings=result.warnings,
    )
    for w in ctx.warn:
        log.warning("模板告警：%s", w)

    target = Path(out_path) if out_path else cfg.output_path(result.date, cfg.report.title)
    # 渲染器由模板扩展名决定、不做跨格式转换；输出后缀不一致时自动对齐，避免
    # 把 docx 内容写进 .md 文件名。
    if target.suffix.lower() != template.suffix.lower():
        aligned = target.with_suffix(template.suffix)
        log.info("输出后缀 %r 与模板 %r 不一致，已改为 %s", target.suffix, template.suffix, aligned.name)
        target = aligned
    target.parent.mkdir(parents=True, exist_ok=True)
    return render_report(template, ctx, target)


def run(
    cfg: AppConfig,
    date_str: str | None = None,
    groups: list[str] | None = None,
    out_path: str | Path | None = None,
    limit: int = 2000,
) -> RunSummary:
    """完整跑一次：采集 + 渲染。"""
    result = collect(cfg, date_str=date_str, groups=groups, limit=limit)
    output = build_report(cfg, result, out_path=out_path)
    return RunSummary(
        date=result.date,
        groups=[g.name for g in result.groups],
        message_count=len(result.messages),
        collected_json=cfg.collected_path(result.date),
        output=output,
        warnings=list(result.warnings),
    )


__all__ = [
    "PipelineError",
    "RunSummary",
    "analyze_template",
    "build_report",
    "collect",
    "load_collected",
    "resolve_date",
    "resolve_groups",
    "run",
    "window_for",
]
