"""配置加载与校验.

配置文件默认放在项目根目录 ``config.yaml``（可从 ``config.example.yaml`` 复制）。
所有相对路径都相对「配置文件所在目录」解析，便于整个目录搬走。

配置为纯 YAML，未提供的键用 :class:`AppConfig` 里的默认值补全；
未知键只告警、不报错（方便后续版本加字段）。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:  # PyYAML 是运行时依赖，但允许 --help 在没装时也能跑个大概
    import yaml
except Exception:  # pragma: no cover
    yaml = None  # type: ignore[assignment]

DEFAULT_CONFIG_NAME = "config.yaml"
DEFAULT_TEMPLATE = "examples/sample-template.md"


class ConfigError(RuntimeError):
    """配置文件缺失、格式错误或取值非法。"""


@dataclass
class WeChatConfig:
    """微信消息源配置。"""

    source: str = "replica"          # replica | mock | json
    groups: list[str] = field(default_factory=list)   # 群显示名列表
    lookback_hours: int = 24         # 预留：按小时窗口取数时使用
    timezone: str = "Asia/Shanghai"
    # replica 源参数
    db_storage: str = ""             # 微信 db_storage 目录，留空自动探测
    wechat_exe: str = ""             # Weixin.exe 路径，留空自动探测
    replica_timeout: int = 120       # 单次读库超时（秒）
    # json 源参数
    json_file: str = ""              # data/collected-*.json 路径


@dataclass
class ReportConfig:
    """日报输出配置。"""

    template: str = DEFAULT_TEMPLATE
    output: str = "output/日报-{date}.md"   # 支持 {date} {title} 占位
    title: str = "工作日报"
    encoding: str = "utf-8"
    # 其它模板变量（模板里用 {{var:key}} 取）
    variables: dict[str, str] = field(default_factory=dict)


@dataclass
class LLMConfig:
    """LLM 占位配置：默认关闭，不联网。

    打开后由 ``wdr/report/llm.py`` 调用 OpenAI 兼容接口润色/总结 digest。
    """

    enabled: bool = False
    base_url: str = "https://api.deepseek.com/v1"
    model: str = "deepseek-chat"
    api_key_env: str = "DEEPSEEK_API_KEY"   # 从环境变量读 key，不落配置文件
    temperature: float = 0.3
    max_tokens: int = 2000
    prompt: str = ""                        # 自定义提示词文件路径，留空用内置


@dataclass
class ScheduleConfig:
    """定时任务配置。"""

    enabled: bool = False
    time: str = "18:30"            # 每天执行时间 HH:MM
    task_name: str = "WDR微信日报"
    days: str = "MON,TUE,WED,THU,FRI,SAT,SUN"   # schtasks /D 的取值


@dataclass
class AppConfig:
    """完整应用配置。"""

    root: Path                       # 项目根目录（配置文件所在目录）
    config_path: Path
    wechat: WeChatConfig = field(default_factory=WeChatConfig)
    report: ReportConfig = field(default_factory=ReportConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)
    schedule: ScheduleConfig = field(default_factory=ScheduleConfig)
    log_level: str = "INFO"
    collected_dir: str = "data"
    log_dir: str = "logs"
    warnings: list[str] = field(default_factory=list)

    # ---- 路径工具 ----
    def resolve(self, value: str | Path) -> Path:
        """把配置里的相对路径解析成绝对路径。"""
        p = Path(value)
        return p if p.is_absolute() else (self.root / p)

    @property
    def template_path(self) -> Path:
        return self.resolve(self.report.template)

    def output_path(self, date: str, title: str | None = None) -> Path:
        name = self.report.output.format(date=date, title=title or self.report.title)
        return self.resolve(name)

    def collected_path(self, date: str) -> Path:
        return self.resolve(self.collected_dir) / f"collected-{date}.json"


_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand_env(value: Any) -> Any:
    """把字符串里的 ${ENV} 替换成环境变量值（未定义则保留原样）。"""
    if isinstance(value, str):
        def repl(m: re.Match[str]) -> str:
            return os.environ.get(m.group(1), m.group(0))
        return _ENV_RE.sub(repl, value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on", "是", "开启"}
    return bool(value)


def _build_dataclass(cls, raw: dict[str, Any], path: str, warnings: list[str]):
    """把 dict 填进 dataclass；未知键告警，缺失键用默认值。"""
    import dataclasses

    fields = {f.name: f for f in dataclasses.fields(cls)}
    kwargs: dict[str, Any] = {}
    for key, value in raw.items():
        if key not in fields:
            warnings.append(f"未知配置项 {path}.{key}，已忽略")
            continue
        kwargs[key] = value
    try:
        return cls(**kwargs)
    except TypeError as exc:
        raise ConfigError(f"配置 {path} 字段不合法：{exc}") from exc


def load_config(path: str | Path | None = None) -> AppConfig:
    """加载并校验配置。

    未指定 path 时依次找 ``./config.yaml``、``./config.example.yaml``；
    都找不到就用全默认值（并给出告警），让 ``wdr --help`` 之类仍可用。
    """
    if yaml is None:
        raise ConfigError("缺少 PyYAML：请先执行 pip install -r requirements.txt")

    if path is None:
        candidate: Path | None = None
        for cand in (Path.cwd() / DEFAULT_CONFIG_NAME, Path.cwd() / "config.example.yaml"):
            if cand.exists():
                candidate = cand
                break
    else:
        candidate = Path(path)

    warnings: list[str] = []
    raw: dict[str, Any] = {}

    if candidate is not None:
        candidate = candidate.resolve()
        if not candidate.exists():
            raise ConfigError(f"配置文件不存在：{candidate}")
        try:
            raw = yaml.safe_load(candidate.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise ConfigError(f"配置文件 YAML 解析失败：{exc}") from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"配置文件顶层必须是映射（key: value），实际是 {type(raw).__name__}")
        root = candidate.parent
    else:
        candidate = Path.cwd() / DEFAULT_CONFIG_NAME
        root = Path.cwd()
        warnings.append(f"未找到 {DEFAULT_CONFIG_NAME}，使用默认配置；可先执行 `wdr init` 生成")

    raw = _expand_env(raw)

    cfg = AppConfig(
        root=root,
        config_path=candidate,
        wechat=_build_dataclass(WeChatConfig, raw.get("wechat") or {}, "wechat", warnings),
        report=_build_dataclass(ReportConfig, raw.get("report") or {}, "report", warnings),
        llm=_build_dataclass(LLMConfig, raw.get("llm") or {}, "llm", warnings),
        schedule=_build_dataclass(ScheduleConfig, raw.get("schedule") or {}, "schedule", warnings),
        log_level=str(raw.get("log_level", "INFO")).upper(),
        collected_dir=str(raw.get("collected_dir", "data")),
        log_dir=str(raw.get("log_dir", "logs")),
    )
    # 几个布尔值兼容字符串写法
    cfg.schedule.enabled = _as_bool(cfg.schedule.enabled)
    cfg.llm.enabled = _as_bool(cfg.llm.enabled)

    if cfg.wechat.source not in {"replica", "mock", "json"}:
        raise ConfigError(f"wechat.source 只能是 replica / mock / json，实际是 {cfg.wechat.source!r}")
    if not (0 <= int(cfg.wechat.lookback_hours) <= 24 * 31):
        raise ConfigError("wechat.lookback_hours 需在 0~744 之间")
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", cfg.schedule.time):
        raise ConfigError(f"schedule.time 需要 HH:MM 格式，实际是 {cfg.schedule.time!r}")

    cfg.warnings = warnings
    return cfg


def dump_default_config(cfg: AppConfig) -> str:
    """生成一份带注释的示例配置（供 `wdr init` 使用）。"""
    data = {
        "wechat": {
            "source": cfg.wechat.source,
            "groups": cfg.wechat.groups or ["示例群A", "示例群B"],
            "lookback_hours": cfg.wechat.lookback_hours,
            "timezone": cfg.wechat.timezone,
            "db_storage": cfg.wechat.db_storage,
            "wechat_exe": cfg.wechat.wechat_exe,
            "replica_timeout": cfg.wechat.replica_timeout,
        },
        "report": {
            "template": cfg.report.template,
            "output": cfg.report.output,
            "title": cfg.report.title,
            "variables": cfg.report.variables,
        },
        "llm": {
            "enabled": cfg.llm.enabled,
            "base_url": cfg.llm.base_url,
            "model": cfg.llm.model,
            "api_key_env": cfg.llm.api_key_env,
            "temperature": cfg.llm.temperature,
            "max_tokens": cfg.llm.max_tokens,
        },
        "schedule": {
            "enabled": cfg.schedule.enabled,
            "time": cfg.schedule.time,
            "task_name": cfg.schedule.task_name,
            "days": cfg.schedule.days,
        },
        "log_level": cfg.log_level,
    }
    header = (
        "# WDR 微信日报机器人配置\n"
        "# 由 `wdr init` 生成；相对路径以本文件所在目录为基准。\n"
        "# groups：要收集的微信群显示名（先跑 `wdr groups` 看群列表）。\n"
        "# llm：默认关闭；打开后需设置环境变量（默认 DEEPSEEK_API_KEY）。\n"
    )
    assert yaml is not None
    return header + yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=120)
