"""支援 ``python -m pipeline.desktop`` 直接啟動桌面工作台啟動器。"""

from __future__ import annotations

from pipeline.desktop.launcher import main

if __name__ == "__main__":
    raise SystemExit(main())
