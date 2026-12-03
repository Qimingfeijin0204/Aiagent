"""支持 `python -m wdr ...` 调用（计划任务启动器用它）。"""
from wdr.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
