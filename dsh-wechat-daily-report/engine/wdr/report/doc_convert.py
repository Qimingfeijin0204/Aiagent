"""DOCX <-> DOC 转换（WPS Office / Microsoft Word COM）。

微信日报允许用户直接提供旧版 ``.doc`` 模板，也允许把日报保存为 ``.doc``。
python-docx 只能读写 ``.docx``，所以这里在渲染前后做一次格式转换：

* 渲染前：``.doc`` 模板 → 临时 ``.docx``，交给 python-docx 处理；
* 渲染后：临时 ``.docx`` → 目标 ``.doc``。

优先使用 WPS（``KWPS.Application``，国内机器常见），其次 Microsoft Word
（``Word.Application``）。转换失败时抛出 :class:`DocConvertError`，由上层转成
可读的中文错误。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

#: SaveAs2 的文件格式常量
FORMAT_DOC = 0        # wdFormatDocument（Word 97-2003 .doc）
FORMAT_DOCX = 16      # wdFormatXMLDocument（.docx）


class DocConvertError(RuntimeError):
    """DOC/DOCX 转换失败（缺少 WPS/Word、COM 不可用、文件损坏等）。"""


#: 生成的 COM 类型库缓存目录候选（按顺序选第一个可写的）。
def _cache_candidates():
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    yield local / "WDR" / "gen_py"
    yield Path(__file__).resolve().parents[2] / "tmp" / "gen_py"
    yield Path.cwd() / "tmp" / "gen_py"


def _client():
    """延迟导入 pywin32，并把 gencache 指到可写目录。"""
    try:
        import win32com  # type: ignore
    except ImportError as exc:  # pragma: no cover - 运行环境缺 pywin32
        raise DocConvertError(
            "未安装 pywin32，无法在 .doc 与 .docx 之间转换；请执行 "
            "`pip install pywin32`（或安装 WPS/Word 后重试）"
        ) from exc

    for candidate in _cache_candidates():
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / f".probe-{os.getpid()}"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            win32com.__gen_path__ = str(candidate)  # type: ignore[attr-defined]
            # WPS/Word 打开文档时也要用 TEMP：指到同一个可写目录，避免
            # 受限进程（沙箱/服务账号）因 TEMP 不可写而报「文档打开失败」。
            os.environ["TMP"] = str(candidate.parent)
            os.environ["TEMP"] = str(candidate.parent)
            break
        except OSError:
            continue

    import win32com.client as client  # type: ignore
    return client


def _dispatch():
    client = _client()
    errors: list[str] = []
    for progid in ("KWPS.Application", "Word.Application"):
        try:
            return client.DispatchEx(progid)
        except Exception as exc:  # noqa: BLE001 - 逐个尝试可用的办公软件
            errors.append(f"{progid}: {exc}")
    raise DocConvertError(
        "无法启动 WPS/Word 进行 .doc 转换；请确认本机已安装 WPS Office 或 Microsoft Word。"
        + ("；" + "；".join(errors) if errors else "")
    )


def convert_document(src: str | Path, dst: str | Path, target_format: str | None = None) -> Path:
    """把 ``src`` 转换成 ``dst``。

    Parameters
    ----------
    src, dst : 文件路径
    target_format : ``"doc"`` / ``"docx"``；省略时按 ``dst`` 后缀判断。
    """
    source = Path(src)
    target = Path(dst)
    if not source.exists():
        raise DocConvertError(f"待转换文件不存在：{source}")
    fmt = (target_format or target.suffix.lstrip(".")).lower()
    if fmt not in ("doc", "docx"):
        raise DocConvertError(f"不支持的目标格式：.{fmt}（只支持 .doc / .docx）")

    target.parent.mkdir(parents=True, exist_ok=True)
    app = _dispatch()
    preexisting = 0
    try:
        try:
            preexisting = int(app.Documents.Count)
        except Exception:
            preexisting = 0
        try:
            app.Visible = False
        except Exception:
            pass
        try:
            app.DisplayAlerts = 0
        except Exception:
            pass

        document = app.Documents.Open(str(source.resolve()))
        try:
            document.SaveAs2(
                str(target.resolve()),
                FileFormat=FORMAT_DOCX if fmt == "docx" else FORMAT_DOC,
            )
        finally:
            try:
                document.Close(False)
            except Exception:
                pass
    except DocConvertError:
        raise
    except Exception as exc:  # noqa: BLE001 - COM 错误统一转中文
        raise DocConvertError(f"文档转换失败（{source.name} → {target.name}）：{exc}") from exc
    finally:
        # 只在没有打开用户文档时退出实例，避免关掉用户正在编辑的文件
        try:
            if preexisting == 0:
                app.Quit()
        except Exception:
            pass

    if not target.exists() or target.stat().st_size == 0:
        raise DocConvertError(f"文档转换后没有生成有效文件：{target}")
    return target


def main(argv: list[str] | None = None) -> int:
    """命令行：``python -m wdr.report.doc_convert <src> <dst>``"""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        print("用法：python -m wdr.report.doc_convert <源文件> <目标文件>", file=sys.stderr)
        return 2
    try:
        out = convert_document(args[0], args[1])
    except DocConvertError as exc:
        print(f"转换失败：{exc}", file=sys.stderr)
        return 1
    print(out)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
