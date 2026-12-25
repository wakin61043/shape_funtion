# PyInstaller 設定：pyinstaller packaging/txreplay.spec
# 產出單一檔案 dist/TXReplay.exe（歷史模擬交易，在 Windows 上打包）
#
# 內建資料版（不需要金鑰與網路）：先 python -m txreplay --pack data.xz，再設定環境變數 TXREPLAY_BUNDLE=data.xz 打包，
# 產出 dist/TXReplay-offline.exe。行情資料不能公開散布，所以這個版本只在自己電腦上打包，不放進 repo 或 Releases。
import os
from pathlib import Path

root = Path(SPECPATH).parent
bundle = os.environ.get("TXREPLAY_BUNDLE")

a = Analysis(
    [str(root / "packaging" / "replay_launcher.py")],
    pathex=[str(root)],
    datas=[(str(root / "txreplay" / "web"), "txreplay/web"), (str(root / "txchart" / "web"), "txchart/web")]
    + ([(str(Path(bundle).resolve()), "txreplay/bundle")] if bundle else []),
    hiddenimports=["txchart.app.launch", "txchart.demo", "txchart.fugle_api"],
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="TXReplay-offline" if bundle else "TXReplay",
    console=True,  # 保留主控台：第一次執行在這裡貼金鑰；關掉它程式就結束
    icon=str(root / "packaging" / "txchart.ico") if (root / "packaging" / "txchart.ico").exists() else None,
    upx=False,
)
