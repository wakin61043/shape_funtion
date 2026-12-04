# PyInstaller 設定：pyinstaller packaging/txchart.spec
# 產出單一檔案 dist/TXChart.exe（在 Windows 上打包）
from pathlib import Path

root = Path(SPECPATH).parent

a = Analysis(
    [str(root / "packaging" / "launcher.py")],
    pathex=[str(root)],
    datas=[(str(root / "txchart" / "web"), "txchart/web")],
    hiddenimports=["txchart.app.server", "txchart.app.launch", "txchart.demo"],
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="TXChart",
    console=True,  # 保留主控台：顯示連線狀態，第一次執行在這裡貼金鑰；關掉它程式就結束
    icon=str(root / "packaging" / "txchart.ico") if (root / "packaging" / "txchart.ico").exists() else None,
    upx=False,
)
