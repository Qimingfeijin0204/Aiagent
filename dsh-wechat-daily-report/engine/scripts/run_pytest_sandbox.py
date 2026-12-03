# -*- coding: utf-8 -*-
"""在 DSH 沙箱里跑 pytest 的包装脚本（临时工具，仅沙箱内需要）.

两个沙箱限制在这里处理：

1. 沙箱给每条命令不同的受限令牌，跨命令的临时目录可能互相不可访问；
2. Python 在本沙箱里用 ``mode=0o700`` 建的目录，受限令牌无法在其中再建子目录
   （pytest 的 basetemp / tmp_path 正是这么建的）→ 这里把 ``os.mkdir`` 的
   mode 统一降级成 0o777，仅影响本沙箱测试运行，不改变项目代码。

普通终端里直接跑 ``.venv\\Scripts\\python.exe -m pytest tests -q`` 即可，不需要本脚本。
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_orig_mkdir = os.mkdir


def _mkdir_777(path, mode=0o777, *args, **kwargs):  # noqa: ARG001
    return _orig_mkdir(path, 0o777, *args, **kwargs)


def main(argv: list[str]) -> int:
    tmp = ROOT / (".pytest-run-%d" % os.getpid())
    if not tmp.exists():
        _orig_mkdir(tmp, 0o777)
    os.environ["TMP"] = str(tmp)
    os.environ["TEMP"] = str(tmp)
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    base = tmp / "base"
    args = argv[1:] or ["tests/test_wechat_source.py"]
    args = args + ["-p", "no:cacheprovider", "--basetemp", str(base)]
    os.mkdir = _mkdir_777  # type: ignore[assignment]
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    try:
        import pytest

        return int(pytest.main(args))
    finally:
        os.mkdir = _orig_mkdir  # type: ignore[assignment]
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
