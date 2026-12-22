"""支援 ``python -m pipeline.cli ...`` 直接執行傘型命令列工具。"""

from __future__ import annotations

from pipeline.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
