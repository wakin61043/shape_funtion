"""打包成 exe 的進入點：雙擊就開看盤視窗；發生未預期錯誤時停住視窗讓使用者看到訊息。"""

import sys
import traceback

from txchart.cli import main

if __name__ == "__main__":
    try:
        code = main()
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        code = 1
    if code and getattr(sys, "frozen", False):
        input("\n程式發生錯誤，按 Enter 關閉視窗…")
    sys.exit(code or 0)
