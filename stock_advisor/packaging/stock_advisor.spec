# Build with: pyinstaller packaging/stock_advisor.spec
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files

root = Path(SPECPATH).parent
datas = [(str(root / "templates"), "templates"), (str(root / "static"), "static")] + collect_data_files("tzdata")
binaries, hidden = [], ["sklearn.ensemble"]
for pkg in ("curl_cffi", "yfinance"):
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hidden += h

a = Analysis([str(root / "main.py")], pathex=[str(root)], datas=datas, binaries=binaries, hiddenimports=hidden,
             excludes=["pytest", "matplotlib", "IPython", "tkinter"])
exe = EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name="StockAdvisor",
          console=sys.platform.startswith("linux"))
out = COLLECT(exe, a.binaries, a.datas, name="StockAdvisor")
if sys.platform == "darwin":
    BUNDLE(out, name="Stock Advisor.app", bundle_identifier="local.stockadvisor")
