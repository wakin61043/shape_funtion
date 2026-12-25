# PyInstaller 設定：pyinstaller packaging/txreplay.spec
# 產出單一檔案 dist/TXReplay.exe（歷史模擬交易，在 Windows 上打包）
from pathlib import Path

root = Path(SPECPATH).parent

a = Analysis(
    [str(root / "packaging" / "replay_launcher.py")],
    pathex=[str(root)],
    datas=[(str(root / "txreplay" / "web"), "txreplay/web"), (str(root / "txchart" / "web"), "txchart/web")],
    hiddenimports=["txchart.app.launch", "txchart.demo", "txchart.fugle_api"],
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="TXReplay",
    console=True,  # 保留主控台：第一次執行在這裡貼金鑰；關掉它程式就結束
    icon=str(root / "packaging" / "txchart.ico") if (root / "packaging" / "txchart.ico").exists() else None,
    upx=False,
)
