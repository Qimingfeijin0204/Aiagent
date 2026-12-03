"""本地 JSON 消息源：从 ``data/collected-*.json`` 读回已采集的消息.

用途：离线重渲染（没有微信 / 不想重复读库时），把上一次
``wdr collect`` 落盘的 :class:`wdr.models.CollectResult` 当作消息源，
继续走「采集 → 汇总 → 渲染」全流程。

配置::

    wechat:
      source: json
      json_file: data/collected-2026-11-09.json   # 留空则自动取 data/ 下最新一份

``json_file`` 也接受目录或通配符（如 ``data/collected-*.json``），
此时取按文件名排序最新的一份。
"""
from __future__ import annotations

import glob
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from wdr.models import CollectResult, GroupInfo, Message
from wdr.wechat.base import WeChatSource, WeChatSourceError

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _cfg_get(config: Any, key: str, default: Any = None) -> Any:
    if config is None:
        return default
    if isinstance(config, dict):
        return config.get(key, default)
    return getattr(config, key, default)


def _local_tz():
    return datetime.now(timezone.utc).astimezone().tzinfo


def _parse_ts(value: str) -> datetime | None:
    """解析 ISO8601；解析失败返回 None（容错，不让一条坏数据毁掉整次采集）。"""
    raw = (value or "").strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_local_tz())
    return dt


def _ts_key(dt: datetime) -> float:
    return dt.timestamp()


class JsonWeChatSource(WeChatSource):
    """从采集结果 JSON 读回消息的只读消息源。"""

    name = "json"

    def __init__(self, config: Any = None):
        self.config = config
        self._path: Path | None = None
        self._stamp: float | None = None
        self._result: CollectResult | None = None

    # ------------------------------------------------------------------ 文件
    def _candidates(self, raw: str) -> list[Path]:
        """把配置值展开成候选文件列表（最新在前）。"""
        roots = [Path.cwd(), _PROJECT_ROOT]
        if raw:
            p = Path(raw)
            if p.is_absolute():
                return self._expand(p)
            out: list[Path] = []
            for root in roots:
                out.extend(self._expand(root / p))
            return out
        out = []
        for root in roots:
            out.extend(self._expand(root / "data" / "collected-*.json"))
        return out

    @staticmethod
    def _expand(path: Path) -> list[Path]:
        if path.is_dir():
            files = sorted(path.glob("collected-*.json"))
        elif any(ch in str(path) for ch in "*?["):
            files = [Path(x) for x in glob.glob(str(path))]
        else:
            files = [path] if path.exists() else []
        # 文件名里带日期，字典序即时间序；mtime 兜底
        files = [f for f in files if f.is_file()]
        files.sort(key=lambda p: p.name, reverse=True)
        return files

    def _resolve_path(self) -> Path:
        raw = str(_cfg_get(self.config, "json_file", "") or "").strip()
        candidates = self._candidates(raw)
        if not candidates:
            hint = (
                f"指定的采集文件不存在：{raw!r}"
                if raw
                else "未找到采集文件（data/collected-*.json）"
            )
            raise WeChatSourceError(
                f"{hint}。请先运行 `wdr collect` 生成采集结果，"
                "或在 config.yaml 的 wechat.json_file 指定文件路径。"
            )
        return candidates[0]

    def _load(self) -> CollectResult:
        path = self._resolve_path()
        try:
            stamp = path.stat().st_mtime
        except OSError as exc:
            raise WeChatSourceError(f"读取采集文件失败：{path}（{exc}）") from exc
        if self._result is not None and self._path == path and self._stamp == stamp:
            return self._result
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise WeChatSourceError(
                f"采集文件不是合法 JSON：{path}（{exc}）；"
                "可重新运行 `wdr collect` 覆盖生成。"
            ) from exc
        except OSError as exc:
            raise WeChatSourceError(f"读取采集文件失败：{path}（{exc}）") from exc
        if not isinstance(data, dict):
            raise WeChatSourceError(
                f"采集文件格式不对：{path}（顶层应为对象，实际是 {type(data).__name__}）"
            )
        self._path, self._stamp, self._result = path, stamp, CollectResult.from_dict(data)
        return self._result

    # ------------------------------------------------------------------ 契约
    def health(self) -> dict:
        try:
            result = self._load()
        except WeChatSourceError as exc:
            return {"ok": False, "detail": str(exc), "source": "json"}
        return {
            "ok": True,
            "detail": "本地采集文件可用",
            "source": "json",
            "file": str(self._path),
            "date": result.date,
            "groups": len(result.groups),
            "messages": len(result.messages),
        }

    def list_groups(self, query: str = "") -> list[GroupInfo]:
        result = self._load()
        groups = list(result.groups)
        if not groups:  # 采集文件没写 groups 时从消息里反推
            seen: dict[str, GroupInfo] = {}
            for m in result.messages:
                key = m.group_username or m.group
                if key and key not in seen:
                    seen[key] = GroupInfo(
                        name=m.group or m.group_username,
                        username=m.group_username,
                    )
            groups = list(seen.values())
        q = (query or "").strip().casefold()
        if q:
            groups = [
                g
                for g in groups
                if q in g.name.casefold()
                or q in g.remark.casefold()
                or q in g.username.casefold()
            ]
        return groups

    def fetch_messages(
        self,
        group: GroupInfo,
        since: datetime,
        until: datetime,
        limit: int = 2000,
    ) -> list[Message]:
        if limit <= 0 or until <= since:
            return []
        result = self._load()
        since_k, until_k = _ts_key(since), _ts_key(until)

        matched: list[Message] = []
        for m in result.messages:
            if not self._same_group(m, group):
                continue
            ts = _parse_ts(m.timestamp)
            if ts is None or not (since_k <= _ts_key(ts) < until_k):
                continue
            matched.append(m)
        matched.sort(key=lambda m: _parse_ts(m.timestamp) or since)
        return matched[:limit]

    @staticmethod
    def _same_group(m: Message, g: GroupInfo) -> bool:
        # 有 username 就按 username 精确匹配（采集文件里两者都有），
        # 否则退回显示名；避免同名群/改名造成串群。
        if g.username and m.group_username:
            return m.group_username == g.username
        return bool(g.name) and m.group == g.name


__all__ = ["JsonWeChatSource"]
