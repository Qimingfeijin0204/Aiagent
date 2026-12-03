"""真实微信消息源：封装 ``wechatauto-replica`` 的 SQLCipher 本地库读取路线.

只读微信数据库（``db_storage`` 下的 SQLCipher 加密库），**不驱动窗口、不发消息、
不修改微信数据**。微信 4.1 的数据库密钥只存在于 ``Weixin.exe`` 进程内存中，因此
微信必须正在运行并保持登录；首次读取时 wechatauto 会从进程内存扫描
``com.Tencent.WCDB.Config.Cipher`` 并缓存派生密钥（DPAPI 加密），之后离线也可读。

对外契约见 :class:`wdr.wechat.base.WeChatSource`。
所有失败都会转成 :class:`WeChatSourceError`，并附上用户可以照着做的下一步。
"""
from __future__ import annotations

import ctypes
import logging
import os
import re
import struct
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from wdr.models import GroupInfo, Message
from wdr.wechat.base import WeChatSource, WeChatSourceError

log = logging.getLogger(__name__)

# ======================================================================
# 配置与通用工具
# ======================================================================


def _cfg_get(config: Any, key: str, default: Any = None) -> Any:
    if config is None:
        return default
    if isinstance(config, dict):
        return config.get(key, default)
    return getattr(config, key, default)


def _local_timezone(config: Any = None):
    """优先用配置里的 ``wechat.timezone``，没有 tzdata 时回退系统本地时区。"""
    name = str(_cfg_get(config, "timezone", "") or "").strip()
    if name:
        try:
            from zoneinfo import ZoneInfo

            return ZoneInfo(name)
        except Exception:  # 缺 tzdata / 非法时区名
            log.debug("时区 %r 不可用，回退系统本地时区", name)
    return datetime.now(timezone.utc).astimezone().tzinfo


def _iso_local(epoch: Any, tz) -> str:
    """微信 ``create_time``（秒级 epoch）→ 带时区的 ISO8601 本地时间。"""
    try:
        ts = int(epoch)
    except (TypeError, ValueError):
        return ""
    if ts <= 0:
        return ""
    return datetime.fromtimestamp(ts, tz=tz).isoformat(timespec="seconds")


def _row_get(row: Any, key: str, index: int = 0, default: Any = None) -> Any:
    """sqlite3.Row / dict / tuple 统一取值。"""
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        pass
    try:
        return row[index]
    except (KeyError, IndexError, TypeError):
        return default


# ======================================================================
# 微信进程 / 版本探测（只读，不驱动 UI）
# ======================================================================


def detect_wechat_exe(explicit: str = "") -> str:
    """定位 ``Weixin.exe``：配置 > 注册表 InstallPath > 常见目录。"""
    p = (explicit or "").strip()
    if p:
        cand = Path(p)
        if cand.is_dir():
            cand = cand / "Weixin.exe"
        if cand.is_file():
            return str(cand)
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Tencent\Weixin") as key:
            install, _ = winreg.QueryValueEx(key, "InstallPath")
        cand = Path(str(install)) / "Weixin.exe"
        if cand.is_file():
            return str(cand)
    except (OSError, ImportError):
        pass
    for cand in (
        Path.home() / "AppData/Roaming/Tencent/Weixin/Weixin.exe",
        Path("C:/Program Files/Tencent/Weixin/Weixin.exe"),
        Path("C:/Program Files (x86)/Tencent/Weixin/Weixin.exe"),
    ):
        if cand.is_file():
            return str(cand)
    return ""


def _file_version(path: str) -> str:
    """读 Windows PE 文件版本（version.dll），失败返回空串。"""
    if not path:
        return ""
    try:
        from ctypes import wintypes

        ver = ctypes.WinDLL("version", use_last_error=True)
        ver.GetFileVersionInfoSizeW.argtypes = [
            wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)
        ]
        ver.GetFileVersionInfoSizeW.restype = wintypes.DWORD
        ver.GetFileVersionInfoW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p
        ]
        ver.GetFileVersionInfoW.restype = wintypes.BOOL
        ver.VerQueryValueW.argtypes = [
            ctypes.c_void_p, wintypes.LPCWSTR,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT),
        ]
        ver.VerQueryValueW.restype = wintypes.BOOL

        handle = wintypes.DWORD(0)
        size = ver.GetFileVersionInfoSizeW(path, ctypes.byref(handle))
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(path, 0, size, buf):
            return ""
        ptr = ctypes.c_void_p()
        length = wintypes.UINT(0)
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return ""
        if not ptr.value or length.value < 16:
            return ""
        data = ctypes.string_at(ptr, length.value)
        sig, _struc, ms, ls = struct.unpack_from("<IIII", data, 0)
        if sig != 0xFEEF04BD:  # VS_FFI_SIGNATURE
            return ""
        return "%d.%d.%d.%d" % (
            (ms >> 16) & 0xFFFF, ms & 0xFFFF,
            (ls >> 16) & 0xFFFF, ls & 0xFFFF,
        )
    except Exception:  # pragma: no cover - 仅 Windows 分支
        return ""


def detect_wechat_version(explicit_exe: str = "") -> str:
    """微信客户端版本号，例如 ``4.1.15.56``；取不到返回空串。"""
    exe = detect_wechat_exe(explicit_exe)
    return _file_version(exe)


# 微信 4.x 主进程名；WeChatAppEx.exe 只是插件进程，不含数据库密钥
_WEIXIN_EXE = "weixin.exe"
_WECHAT_WINDOW_TITLES = {"微信", "Weixin", "WeChat"}


def _verify_weixin_pid(pid: int) -> bool | None:
    """用 psutil 校验 PID 的进程名是否真是 ``Weixin.exe``。

    返回 ``True``/``False`` 表示能确认；``None`` 表示环境里没有 psutil
    （无法确认），调用方应保守保留候选而不是误杀。
    """
    try:
        import psutil
    except Exception:  # pragma: no cover - psutil 缺失
        return None
    try:
        name = str(psutil.Process(pid).name() or "").lower()
    except Exception:
        return None
    return name == _WEIXIN_EXE


def _psutil_weixin_pids() -> list[int]:
    """psutil 全量枚举（普通终端准确；受限终端可能看不到受保护进程）。"""
    try:
        import psutil
    except Exception:  # pragma: no cover - psutil 缺失
        return []
    try:
        candidates = list(psutil.pids())
    except Exception:  # pragma: no cover - 快照被拒
        return []
    pids: list[int] = []
    for pid in candidates:
        try:
            if str(psutil.Process(pid).name() or "").lower() == _WEIXIN_EXE:
                pids.append(int(pid))
        except Exception:
            continue
    return pids


def _tasklist_weixin_pids() -> list[int]:
    """``tasklist`` 兜底（普通终端准确；受限终端 Access denied → 返回空）。"""
    try:
        import subprocess

        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Weixin.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, encoding="gbk", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=10,
        )
    except Exception:  # pragma: no cover - tasklist 被策略拒绝/超时
        return []
    pids: list[int] = []
    for line in (proc.stdout or "").strip().splitlines():
        parts = line.strip().strip('"').split('","')
        if len(parts) >= 2 and parts[1].isdigit():
            pids.append(int(parts[1]))
    return pids


def _enum_window_pids() -> list[int]:
    """按顶层窗口标题反查 PID（标题必须**精确等于**「微信/Weixin/WeChat」）。

    精确匹配很关键：以前用「标题包含 微信」会把 Harness 自己的窗口
    （标题里带「微信日报」）也当成微信进程，导致 doctor 报假 ``wechat_running``。
    """
    pids: list[int] = []
    try:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        WNDENUMPROC = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
        )

        def _cb(hwnd, _lparam):
            n = user32.GetWindowTextLengthW(hwnd)
            if not n:
                return True
            title = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, title, n + 1)
            if title.value.strip() in _WECHAT_WINDOW_TITLES:
                pid = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value:
                    pids.append(int(pid.value))
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:  # pragma: no cover - 非 Windows / 受限环境
        pass
    return pids


def find_weixin_pids() -> list[int]:
    """探测 ``Weixin.exe`` 主进程 PID（只读，不驱动 UI）。

    多路合并去重，任一路可用即可：

    1. ``psutil`` 全量枚举——进程名精确匹配，最可靠（普通终端）；
    2. ``tasklist``——普通终端同样准确；
    3. 顶层窗口标题（精确「微信/Weixin/WeChat」）反查 PID——受限终端里
       ``tasklist`` 被拒、``psutil`` 枚举看不到受保护进程时仍可用；再用
       psutil 逐个校验进程名，避免把标题里带「微信」的其它程序误判成微信。

    注意：这个结果只用于 ``health()`` 的 ``wechat_running`` 提示、以及给
    wechatauto 补 PID；真正能否读库取决于密钥提取/缓存。
    """
    pids: set[int] = set()
    pids.update(_psutil_weixin_pids())
    pids.update(_tasklist_weixin_pids())
    if not pids:
        # 受限环境兜底：窗口反查 + 进程名校验（无 psutil 时保守保留）
        for pid in _enum_window_pids():
            if _verify_weixin_pid(pid) is not False:
                pids.add(pid)
    return sorted(pids)


def _install_weixin_pid_shim(WeChatDB: Any) -> None:
    """让 wechatauto 的密钥提取复用本模块的 PID 探测。

    wechatauto 内部用 ``tasklist`` 找 Weixin.exe；受限终端里 tasklist 被策略
    拒绝（``ERROR: Access denied``）→ 空列表 → 直接报「未检测到 Weixin.exe」，
    把「权限不足」伪装成「微信没开」。这里覆盖它的私有探测方法：优先用我们的
    多路探测，探测不到时再退回原实现，不改变其它行为。
    """
    if getattr(WeChatDB, "_wdr_pid_shim", False):
        return
    original = getattr(WeChatDB, "_find_weixin_pids", None)
    if not callable(original):
        return

    def _find(self):  # noqa: ANN001 - 保持与原方法同签名
        try:
            ours = find_weixin_pids()
        except Exception:
            ours = []
        return ours or original(self)

    _find.__wrapped__ = original  # type: ignore[attr-defined]
    WeChatDB._find_weixin_pids = _find  # type: ignore[method-assign]
    WeChatDB._wdr_pid_shim = True  # type: ignore[attr-defined]


# ======================================================================
# 消息内容归一化
# ======================================================================

# 库返回的中文类型名（wechatauto.db.MSG_TYPE_NAMES）→ 本项目的归一化类型
_TYPE_BY_NAME = {
    "文本": "text",
    "图片": "image",
    "语音": "voice",
    "视频": "video",
    "文件/链接/卡片": "link",   # 再由 appmsg 子类型细分 file/link/quote/redpacket
    "动画表情": "other",
    "位置": "link",
    "音视频通话": "system",
    "系统消息": "system",
    "红包": "redpacket",
}

# 原始 local_type（含 4.x 复合码低 32 位）→ 归一化类型
_TYPE_BY_CODE = {
    1: "text",
    3: "image",
    34: "voice",
    43: "video",
    47: "other",       # 动画表情
    48: "link",        # 位置卡片
    49: "link",        # appmsg：文件/链接/引用/小程序等，再细分
    50: "system",      # 音视频通话提示
    10000: "system",
    11000: "other",    # 新版动画表情
    8594229559345: "redpacket",
}

# appmsg(<type>) → 归一化类型；未列出的按 link（卡片）处理
_APPMSG_TYPE_MAP = {
    5: "link",        # 链接
    6: "file",        # 文件
    33: "link",       # 小程序
    36: "link",       # 小程序（旧）
    51: "link",       # 视频号
    57: "quote",      # 引用/回复
    63: "link",       # 视频号直播
    2000: "redpacket",  # 转账
    2001: "redpacket",  # 红包
    2003: "link",     # 群接龙
}

_APPMSG_TYPE_RE = re.compile(r"<type>\s*(\d+)\s*</type>")
_TAG_RE = re.compile(r"<[^>]+>")
_TITLE_RE = re.compile(
    r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", re.S | re.I
)
_URL_RE = re.compile(r"<url>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</url>", re.S | re.I)
_DES_RE = re.compile(r"<des>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</des>", re.S | re.I)
_FILENAME_RE = re.compile(
    r"<appattach>.*?<filename>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</filename>",
    re.S | re.I,
)
_REPLACEMSG_RE = re.compile(
    r"<replacemsg>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</replacemsg>", re.S | re.I
)
_PLAIN_RE = re.compile(r"<plain>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</plain>", re.S | re.I)


def _first(regex: re.Pattern[str], text: str) -> str:
    m = regex.search(text or "")
    if not m:
        return ""
    return _collapse(m.group(1))


def _collapse(text: str) -> str:
    return " ".join((text or "").replace("\r", " ").replace("\n", " ").split())


def _looks_like_xml(content: str) -> bool:
    head = (content or "").lstrip()[:80].lower()
    return head.startswith("<") and ("<msg" in head or "<?xml" in head or "appmsg" in head)


def _appmsg_subtype(content: str) -> int | None:
    m = _APPMSG_TYPE_RE.search(content or "")
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def normalize_message(
    raw_type: Any,
    content: Any,
    *,
    is_group: bool = True,
) -> tuple[str, str, dict[str, Any]]:
    """把库里的 ``(type, content)`` 归一化成 ``(type, text, extra)``。

    * ``type`` 为 ``wdr.models.MESSAGE_TYPES`` 之一；
    * ``text`` 是可读文本（图片/语音/视频按契约留空）；
    * ``extra`` 放少量便于审计的元信息（``wx_type`` / ``url`` 等）。
    """
    content_text = content if isinstance(content, str) else (
        "" if content is None else str(content)
    )
    extra: dict[str, Any] = {}

    mtype = ""
    code: int | None = None
    if isinstance(raw_type, int):
        code = raw_type
        mtype = _TYPE_BY_CODE.get(raw_type, "")
        if not mtype and raw_type > 0xFFFF:
            base = raw_type & 0xFFFFFFFF
            mtype = _TYPE_BY_CODE.get(base, "")
            if not mtype:
                mtype = _TYPE_BY_CODE.get(base & 0xFF, "")
    elif isinstance(raw_type, str):
        mtype = _TYPE_BY_NAME.get(raw_type.strip(), "")

    # appmsg（文件/链接/引用/红包/小程序…）再按内部 <type> 细分
    if mtype == "link" and _looks_like_xml(content_text):
        sub = _appmsg_subtype(content_text)
        if sub is not None:
            mtype = _APPMSG_TYPE_MAP.get(sub, "link")
            extra["appmsg_type"] = sub
    if not mtype:
        mtype = "other"

    if isinstance(raw_type, str) and raw_type.strip():
        extra["wx_type"] = raw_type.strip()
    elif code is not None:
        extra["wx_type"] = code

    text = _readable_text(mtype, content_text, extra)
    return mtype, text, extra


def _strip_sender_prefix(content: Any, sender_uid: str) -> Any:
    """剥掉 wechatauto 4.x 群消息 ``content`` 开头的「<发送者>:\\n」前缀。

    实测微信 4.1.15.56：群消息 ``message_content`` 解码后常以发送者的
    wxid/alias + ``":\\n"`` 开头（文本、图片 XML、appmsg XML 都一样），
    这不是正文，而是容器里带的发送者标识。只在前缀**确认等于本行
    ``sender_username``** 时剥离，避免误伤正文里本来就有「xxx: 」的文本；
    不剥的话文本消息会把「wxid_xxx:」带进日报/LLM，appmsg 也会因为
    XML 不在开头而识别不出子类型（file/link/quote）。
    """
    if not isinstance(content, str) or not content or not sender_uid:
        return content
    for sep in (":\r\n", ":\n", ":"):
        prefix = sender_uid + sep
        if content.startswith(prefix):
            return content[len(prefix):].lstrip("\r\n")
    return content


def _readable_text(mtype: str, content: str, extra: dict[str, Any]) -> str:
    """从原始正文里提取给人看的一段文本。"""
    if mtype in {"image", "voice", "video"}:
        return ""  # 契约：媒体消息 text 通常为空
    if not content:
        return ""

    if mtype == "system":
        for regex in (_REPLACEMSG_RE, _PLAIN_RE):
            hit = _first(regex, content)
            if hit:
                return hit[:500]
        return _collapse(_TAG_RE.sub(" ", content))[:500]

    if mtype in {"link", "file", "quote", "redpacket"}:
        title = _first(_TITLE_RE, content)
        url = _first(_URL_RE, content)
        if mtype == "link" and url:
            extra["url"] = url
        if mtype == "quote" and title:
            return title[:1000]
        if title:
            return title[:1000]
        des = _first(_DES_RE, content)
        if des:
            return des[:500]
        if mtype == "redpacket":
            return "红包"
        if mtype == "file":
            fname = _first(_FILENAME_RE, content)
            if fname:
                return fname[:500]
        # 卡片类正文是 XML；剥标签后通常只剩零碎属性，保持简短
        stripped = _collapse(_TAG_RE.sub(" ", content))
        return stripped[:300] if stripped else ""

    # 文本 / other：文本原样返回；other 若是 XML（未知卡片）就剥标签
    if mtype == "text":
        return content.strip()[:2000]
    if _looks_like_xml(content):
        stripped = _collapse(_TAG_RE.sub(" ", content))
        return stripped[:1000]
    return content.strip()[:2000]


# ======================================================================
# 适配器实现
# ======================================================================


def _import_wechatauto_db():
    """延迟导入 ``wechatauto`` 的 DB 读取类.

    ``import wechatauto`` 会连带导入 UIA/OCR 那一整套（winsdk/opencv…），
    本项目只走数据库路线；因此先尝试只加载 ``wechatauto.db``。若包 ``__init__``
    因界面依赖缺失而失败，退化为「空包 + 只加载 db 子模块」。
    """
    try:
        from wechatauto.db import WeChatDB, auto_detect_db_dir  # type: ignore

        return WeChatDB, auto_detect_db_dir
    except Exception as first_exc:  # pragma: no cover - 依赖安装/版本差异
        try:
            import importlib
            import importlib.util
            import sys
            import types

            spec = importlib.util.find_spec("wechatauto")
            if spec is None or not spec.submodule_search_locations:
                raise first_exc
            pkg = types.ModuleType("wechatauto")
            pkg.__path__ = list(spec.submodule_search_locations)  # type: ignore[attr-defined]
            pkg.__spec__ = spec
            sys.modules["wechatauto"] = pkg
            module = importlib.import_module("wechatauto.db")
            return module.WeChatDB, module.auto_detect_db_dir
        except Exception:
            raise WeChatSourceError(
                "缺少微信读库依赖 wechatauto-replica。请在项目根目录执行：\n"
                "  .venv\\Scripts\\python.exe -m pip install -r requirements.txt\n"
                "（或 uv pip install wechatauto-replica）后重试"
            ) from first_exc


class ReplicaWeChatSource(WeChatSource):
    """真实微信（wechatauto-replica SQLCipher 读库）消息源。"""

    name = "replica"

    PAGE_SIZE = 500          # 每次从库读取的条数（跨分片合并后的窗口）
    _SENDER_CACHE_LIMIT = 64

    def __init__(
        self,
        config: Any = None,
        db_factory: Callable[[], Any] | None = None,
    ):
        self.config = config
        self._db_factory = db_factory
        self._db: Any = None
        self._lock = threading.RLock()
        self._tz = _local_timezone(config)
        self._sender_name_cache: dict[str, dict[str, str]] = {}
        self._group_meta_cache: list[dict[str, Any]] | None = None

    # ------------------------------------------------------------------ 连接
    def _create_db(self) -> Any:
        """构造 WeChatDB（带超时），不做「必须有关键密钥」的强校验。"""
        with self._lock:
            if self._db is not None:
                return self._db

            db_dir = str(_cfg_get(self.config, "db_storage", "") or "").strip() or None
            timeout = int(_cfg_get(self.config, "replica_timeout", 120) or 120)

            outcome: dict[str, Any] = {}

            def _build() -> None:
                try:
                    if self._db_factory is not None:
                        outcome["db"] = self._db_factory()
                        return
                    WeChatDB, _auto = _import_wechatauto_db()
                    # 受限终端里 tasklist 被拒 → wechatauto 找不到 Weixin.exe；
                    # 用本模块的多路 PID 探测覆盖它的私有方法（只读，不改数据）。
                    _install_weixin_pid_shim(WeChatDB)
                    kwargs: dict[str, Any] = {}
                    if db_dir:
                        kwargs["db_dir"] = db_dir
                    # 可选覆盖：受限环境（如沙箱）里 TEMP 可能不可写，
                    # 用 WDR_WECHAT_WORKDIR 指向可写的解密缓存目录；
                    # WDR_WECHAT_KEYS_FILE 用于指定已有的密钥缓存文件。
                    workdir = (os.environ.get("WDR_WECHAT_WORKDIR") or "").strip()
                    if workdir:
                        kwargs["workdir"] = workdir
                    keys_file = (os.environ.get("WDR_WECHAT_KEYS_FILE") or "").strip()
                    if keys_file:
                        kwargs["keys_file"] = keys_file
                    outcome["db"] = WeChatDB(**kwargs)
                except BaseException as exc:  # noqa: BLE001 - 交给主线程翻译
                    outcome["exc"] = exc

            thread = threading.Thread(target=_build, name="wdr-wechat-db", daemon=True)
            thread.start()
            thread.join(timeout if timeout > 0 else None)
            if thread.is_alive():
                raise WeChatSourceError(
                    f"读取微信数据库超时（>{timeout} 秒）。微信库较大或首次解密较慢，"
                    "可在 config.yaml 调大 wechat.replica_timeout 后重试；"
                    "也请确认微信没有卡死。"
                )
            if "exc" in outcome:
                raise self._translate_error(outcome["exc"])
            db = outcome.get("db")
            if db is None:
                raise WeChatSourceError(
                    "初始化微信数据库读取器失败（未返回对象）；"
                    "请运行 `wechatauto 体检` 排查，或确认已安装 wechatauto-replica。"
                )
            self._db = db
            return db

    def _get_db(self) -> Any:
        """返回可用（至少部分库密钥可用）的 WeChatDB，否则抛可操作错误。"""
        db = self._create_db()
        unkeyed = list(getattr(db, "unkeyed", None) or [])
        total = len(getattr(db, "_db_files", None) or [])
        if total == 0:
            raise WeChatSourceError(
                "微信数据库目录里没有找到 .db 文件：请确认微信 4.x 已登录并产生过聊天记录；"
                "若数据目录自定义过，请在 config.yaml 的 wechat.db_storage 指定 db_storage 路径。"
            )
        if len(unkeyed) >= total:
            raise WeChatSourceError(self._key_error_message())
        return db

    def _key_error_message(self) -> str:
        """密钥不可用时的可操作提示：区分「微信没开」与「在跑但读不到内存」。"""
        try:
            running = bool(find_weixin_pids())
        except Exception:  # noqa: BLE001 - 诊断提示不允许抛
            running = False
        if running:
            return (
                "取不到数据库密钥：微信 4.x 主进程在运行，但当前进程读不到它的内存"
                "（需要与微信同等的普通用户权限；低完整性/受限终端或沙箱里会被 Windows 拒绝）。\n"
                "  1) 在普通 PowerShell 里执行一次：.venv\\Scripts\\python.exe scripts\\warm_keys.py\n"
                "     （从登录态内存取密钥并用当前 Windows 用户的 DPAPI 加密缓存，只需一次）；\n"
                "  2) 若微信以管理员身份运行，请改用管理员 PowerShell 执行；\n"
                "  3) 缓存成功后重跑本命令即可（微信关闭时也能读）。"
            )
        return (
            "取不到数据库密钥：未检测到 Weixin.exe 主进程。\n"
            "  1) 请先打开并登录微信 4.x，保持运行（数据库密钥只在登录态内存里）；\n"
            "  2) 再在普通 PowerShell 里执行一次：.venv\\Scripts\\python.exe scripts\\warm_keys.py\n"
            "  3) 之后重跑本命令（有缓存后微信关闭也能读）。"
        )

    @staticmethod
    def _translate_error(exc: BaseException) -> WeChatSourceError:
        text = str(exc) or exc.__class__.__name__
        low = text.lower()
        if "未找到微信数据库目录" in text:
            return WeChatSourceError(
                f"{text}。请确认已安装微信 4.x 并登录；若数据目录不在默认位置，"
                "在 config.yaml 的 wechat.db_storage 指定 db_storage 路径。"
            )
        if "未找到任何已登录账号" in text:
            return WeChatSourceError(
                "未找到已登录的微信账号数据库：请先打开微信并登录，保持运行后重试；"
                "若数据目录自定义过，请设置 wechat.db_storage。"
            )
        if "未检测到 weixin.exe" in low or ("weixin.exe" in low and "未检测" in text):
            return WeChatSourceError(
                "未检测到 Weixin.exe：微信未运行，或当前进程读不到微信进程。\n"
                "  1) 请先打开微信并登录，保持运行后再试（数据库密钥只在登录态内存里）；\n"
                "  2) 若在受限终端/沙箱中运行，请改到普通终端；\n"
                "  3) 若微信以管理员身份运行，本程序也需同等权限。"
            )
        if (
            "file is not a database" in low
            or "hmac" in low
            or "no usable key" in low
            or "无可用密钥" in text
        ):
            return WeChatSourceError(
                "取不到数据库密钥（密钥不正确或库已更新）：请确认微信已登录并保持运行，"
                "然后运行 `wechatauto 体检` 检查。"
            )
        return WeChatSourceError(
            f"读取微信数据库失败：{text}。\n"
            "建议先运行 `wechatauto 体检`（或 `python -m wechatauto.diagnose_keys`）排查。"
        )

    def close(self) -> None:
        """丢弃连接缓存（主要给测试/长驻进程用；库对象自身按需开关连接）。"""
        with self._lock:
            self._db = None
            self._group_meta_cache = None
            self._sender_name_cache.clear()

    # ------------------------------------------------------------------ health
    def health(self) -> dict:
        info: dict[str, Any] = {"ok": False, "source": "replica", "detail": ""}
        exe = detect_wechat_exe(str(_cfg_get(self.config, "wechat_exe", "") or ""))
        version = _file_version(exe)
        if version:
            info["wechat_version"] = version
        if exe:
            info["wechat_exe"] = exe
        pids = find_weixin_pids()
        info["wechat_running"] = bool(pids)
        if pids:
            info["wechat_pids"] = pids

        db_dir_cfg = str(_cfg_get(self.config, "db_storage", "") or "").strip()
        if db_dir_cfg:
            info["db_path"] = db_dir_cfg

        try:
            db = self._create_db()
        except WeChatSourceError as exc:
            info["detail"] = str(exc)
            return info
        except Exception as exc:  # noqa: BLE001 - health 不允许抛
            info["detail"] = str(exc)
            return info

        try:
            info["account"] = getattr(db, "account", "")
            wxid = getattr(db, "wxid", "") or ""
            if wxid:
                info["wxid"] = wxid
            if not info.get("db_path"):
                info["db_path"] = getattr(db, "db_dir", "") or ""
            # 已缓存的密钥文件（DPAPI 加密）；存在即说明「微信关掉也能离线读」
            try:
                stable = getattr(db, "_stable_key_file", None)
                cache_path = stable() if callable(stable) else ""
                if cache_path:
                    info["key_cache"] = cache_path if Path(cache_path).exists() else ""
            except Exception:  # noqa: BLE001 - 仅提示信息
                pass
            if not version:
                # 极端情况下注册表读不到安装路径：用库定位到的账号目录推断
                detected = detect_wechat_version(str(_cfg_get(self.config, "wechat_exe", "") or ""))
                if detected:
                    info["wechat_version"] = detected
            db_files = list(getattr(db, "_db_files", None) or [])
            unkeyed = list(getattr(db, "unkeyed", None) or [])
            total = len(db_files)
            bad = len(unkeyed)
            info["db_files"] = total
            info["keys_ok"] = f"{total - bad}/{total}"
            info["key_ok"] = bad == 0
            if total == 0:
                info["detail"] = "微信数据库目录里没有找到 .db 文件，请确认微信已登录并产生过聊天记录。"
                return info
            if bad >= total:
                info["detail"] = self._key_error_message()
                return info
            if bad:
                info["ok"] = True
                info["detail"] = (
                    f"部分数据库无密钥（{bad}/{total} 个无法解密）：{', '.join(unkeyed[:5])}；"
                    "群列表/消息读取可能不完整，建议重开微信后重新体检。"
                )
                return info
            info["ok"] = True
            info["detail"] = (
                f"微信数据库可读（{total} 个库全部解密）"
                + (f"，客户端 {version}" if version else "")
            )
            return info
        except Exception as exc:  # noqa: BLE001 - health 不允许抛
            info["detail"] = f"自检时出错：{exc}"
            return info

    # ------------------------------------------------------------------ 群列表
    def _group_meta(self, db: Any) -> list[dict[str, Any]]:
        """读群元信息，并补上 contact 表里的「群备注」（显示名优先备注）。"""
        if self._group_meta_cache is not None:
            return self._group_meta_cache
        raw = list(db.get_groups() or [])
        remarks: dict[str, tuple[str, str]] = {}
        conn = None
        try:
            get_conn = getattr(db, "_contact_conn", None)
            if callable(get_conn):
                conn = get_conn()
                if conn is not None:
                    for r in conn.execute(
                        "SELECT username, nick_name, remark FROM contact "
                        "WHERE username LIKE '%@chatroom'"
                    ):
                        username = _row_get(r, "username", 0, "") or ""
                        nick = _row_get(r, "nick_name", 1, "") or ""
                        remark = _row_get(r, "remark", 2, "") or ""
                        remarks[username] = (remark, nick)
        except Exception:  # noqa: BLE001 - 备注是增强项，读不到不影响主流程
            log.debug("读取群备注失败（忽略）", exc_info=True)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        out = []
        for item in raw:
            username = str(item.get("username") or "")
            remark, nick = remarks.get(username, ("", ""))
            name = remark or nick or str(item.get("name") or "") or username
            out.append(
                {
                    "username": username,
                    "name": name,
                    "remark": remark,
                    "member_count": item.get("member_count"),
                }
            )
        self._group_meta_cache = out
        return out

    def list_groups(self, query: str = "") -> list[GroupInfo]:
        db = self._get_db()
        try:
            meta = self._group_meta(db)
        except WeChatSourceError:
            raise
        except Exception as exc:  # noqa: BLE001
            if (
                "file is not a database" in str(exc).lower()
                or "hmac" in str(exc).lower()
            ):
                raise self._translate_error(exc) from exc
            raise WeChatSourceError(f"读取群列表失败：{exc}") from exc
        groups = [
            GroupInfo(
                name=m["name"],
                username=m["username"],
                member_count=m["member_count"],
                remark=m["remark"],
            )
            for m in meta
        ]
        q = (query or "").strip().casefold()
        if q:
            groups = [
                g
                for g in groups
                if q in g.name.casefold()
                or q in g.remark.casefold()
                or q in g.username.casefold()
            ]
        groups.sort(key=lambda g: (g.name.casefold(), g.username))
        return groups

    # ------------------------------------------------------------------ 发送者显示名
    def _sender_names(self, db: Any, group_username: str) -> dict[str, str]:
        """``username -> 显示名``：群昵称 > 备注 > 昵称，读不到就回退 username。"""
        cached = self._sender_name_cache.get(group_username)
        if cached is not None:
            return cached
        mapping: dict[str, str] = {}
        try:
            members = db.get_group_members(group_username) or []
        except Exception:  # noqa: BLE001
            members = []
        for member in members:
            username = str(member.get("username") or "")
            if not username:
                continue
            display = (
                str(member.get("remark") or "").strip()
                or str(member.get("nick_name") or "").strip()
            )
            if display:
                mapping[username] = display
        # 群昵称（微信里每个群单独设置）优先；库表结构随版本变化，做动态列探测
        try:
            mapping.update(self._group_nick_names(db, group_username))
        except Exception:  # noqa: BLE001 - 探测失败就用上面的备注/昵称
            log.debug("群昵称探测失败（忽略）", exc_info=True)
        try:
            for username, nick in (db.nickname_map() or {}).items():
                mapping.setdefault(str(username), str(nick or ""))
        except Exception:  # noqa: BLE001
            pass
        if len(self._sender_name_cache) < self._SENDER_CACHE_LIMIT:
            self._sender_name_cache[group_username] = mapping
        return mapping

    @staticmethod
    def _group_nick_names(db: Any, group_username: str) -> dict[str, str]:
        """尝试从 ``chatroom_member`` 里读每人群昵称（best-effort，动态探测列名）.

        微信 4.x 不同小版本的表结构会变；这里先用 ``PRAGMA table_info`` 找可能的
        群昵称列（白名单），找不到就返回空 dict，不影响备注/昵称回退。
        """
        get_conn = getattr(db, "_contact_conn", None)
        if not callable(get_conn):
            return {}
        conn = get_conn()
        if conn is None:
            return {}
        try:
            columns = []
            for row in conn.execute("PRAGMA table_info(chatroom_member)"):
                columns.append(str(_row_get(row, "name", 1, "") or ""))
            candidates = [
                c
                for c in ("nick_name", "nickname", "display_name",
                          "group_nickname", "alias")
                if c in columns
            ]
            if not candidates:
                return {}
            room = conn.execute(
                "SELECT id FROM chat_room WHERE username=? LIMIT 1",
                (group_username,),
            ).fetchone()
            if room is None:
                return {}
            room_id = _row_get(room, "id", 0)
            for column in candidates:
                # 列名来自 PRAGMA 白名单，不存在注入面
                sql = (
                    "SELECT c.username AS username, m.%s AS nick "
                    "FROM chatroom_member m "
                    "JOIN contact c ON c.id = m.member_id "
                    "WHERE m.room_id=?" % column
                )
                found = {
                    str(_row_get(r, "username", 0, "") or ""):
                        str(_row_get(r, "nick", 1, "") or "")
                    for r in conn.execute(sql, (room_id,))
                }
                found = {k: v for k, v in found.items() if k and v}
                if found:
                    log.debug("群昵称列命中：%s", column)
                    return found
            return {}
        finally:
            try:
                conn.close()
            except Exception:
                pass

    # ------------------------------------------------------------------ 消息
    def _resolve_group_username(self, db: Any, group: GroupInfo) -> str:
        username = (group.username or "").strip()
        if username.endswith("@chatroom"):
            return username
        candidates = []
        for name in (group.name, group.remark):
            if not name:
                continue
            try:
                hit = db.group_name_to_id(name)
            except Exception:  # noqa: BLE001
                hit = None
            if hit:
                candidates.append(hit)
                break
        if not candidates:
            try:
                hit = db.username_by_nickname(group.name) if group.name else None
                if hit:
                    candidates.append(hit)
            except Exception:  # noqa: BLE001
                pass
        if not candidates:
            # 群备注（contact.remark）不在 group_name_to_id / username_by_nickname
            # 的匹配面里：显示名优先备注后可能只剩备注，这里用群元信息按
            # name / remark 再兜一次，避免「备注优先显示」的群解析不到 wxid。
            wanted = {n for n in (group.name, group.remark) if n}
            try:
                for meta in self._group_meta(db):
                    if wanted & {meta.get("name") or "", meta.get("remark") or ""}:
                        candidates.append(meta["username"])
                        break
            except Exception:  # noqa: BLE001
                pass
        if not candidates:
            raise WeChatSourceError(
                f"找不到微信群 {group.name!r}（wxid={group.username!r}）。"
                "它可能不是群聊、你已退群，或群名变了；先运行 `wdr groups` 看当前群列表。"
            )
        return candidates[0]

    def fetch_messages(
        self,
        group: GroupInfo,
        since: datetime,
        until: datetime,
        limit: int = 2000,
    ) -> list[Message]:
        if limit <= 0 or until <= since:
            return []
        db = self._get_db()
        username = self._resolve_group_username(db, group)
        since_ts = int(since.timestamp())
        until_ts = int(until.timestamp())

        try:
            rows = self._collect_rows(db, username, since_ts, until_ts, limit)
        except WeChatSourceError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise self._translate_error(exc) from exc

        sender_names = self._sender_names(db, username)
        try:
            self_info = db.get_self_info() or {}
        except Exception:  # noqa: BLE001
            self_info = {}
        self_wxid = str(getattr(db, "wxid", "") or "")
        self_nick = (
            str(self_info.get("remark") or "").strip()
            or str(self_info.get("nick_name") or "").strip()
            or "我"
        )

        messages: list[Message] = []
        seen: set[tuple[Any, ...]] = set()
        for row in rows:
            ct = _row_get(row, "create_time", 4, 0)
            sender_uid = str(_row_get(row, "sender_username", 3, "") or "")
            dedupe = (ct, sender_uid, _row_get(row, "type", 1, ""),
                      str(_row_get(row, "content", 5, ""))[:200])
            if dedupe in seen:
                continue
            seen.add(dedupe)

            if sender_uid and sender_uid == self_wxid:
                sender = self_nick
            else:
                sender = (
                    sender_names.get(sender_uid)
                    or sender_uid
                    or "[未知发送者]"
                )
            raw_type = _row_get(row, "type", 1, "")
            content = _strip_sender_prefix(_row_get(row, "content", 5, ""), sender_uid)
            mtype, text, extra = normalize_message(raw_type, content)
            local_id = _row_get(row, "local_id", 0)
            if local_id is not None:
                extra.setdefault("local_id", local_id)
            shard = _row_get(row, "shard", 9, "")
            if shard:
                extra.setdefault("shard", shard)
            messages.append(
                Message(
                    group=group.name,
                    sender=sender,
                    timestamp=_iso_local(ct, self._tz),
                    type=mtype,
                    text=text,
                    group_username=username,
                    sender_username=sender_uid,
                    extra=extra,
                )
            )
        messages.sort(key=lambda m: m.timestamp)
        return messages

    def _collect_rows(
        self,
        db: Any,
        username: str,
        since_ts: int,
        until_ts: int,
        limit: int,
    ) -> list[dict[str, Any]]:
        """按 ``create_time`` 取 ``[since, until)`` 内最新 ``limit`` 条（升序返回前保持降序）.

        ``get_messages`` 按 ``sort_seq`` 降序分页；微信的 ``sort_seq`` 与
        ``create_time`` 基本同向，因此一旦某页出现早于 ``since`` 的行就停止翻页，
        不必把整个群的几万条历史都读回 Python（微信库分片、local_id 跨片重复，
        按 create_time 过滤最稳）。
        """
        page = max(1, min(self.PAGE_SIZE, int(limit)))
        offset = 0
        picked: list[dict[str, Any]] = []
        while len(picked) < limit:
            batch = list(db.get_messages(username, page, offset) or [])
            if not batch:
                break
            reached_older = False
            for row in batch:
                try:
                    ct = int(_row_get(row, "create_time", 4, 0) or 0)
                except (TypeError, ValueError):
                    continue
                if since_ts <= ct < until_ts:
                    picked.append(row)
                elif ct <= 0:
                    # create_time 缺失/为 0 的行不能当作「已经翻到更早」的证据，
                    # 否则会提前停止翻页、漏掉窗口内的新消息
                    continue
                elif ct < since_ts:
                    reached_older = True
            if reached_older or len(batch) < page:
                break
            offset += len(batch)
        picked = picked[:limit]
        picked.reverse()  # 降序 → 时间升序
        return picked


__all__ = [
    "ReplicaWeChatSource",
    "detect_wechat_exe",
    "detect_wechat_version",
    "find_weixin_pids",
    "normalize_message",
]
