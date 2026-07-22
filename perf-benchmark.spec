# -*- mode: python ; coding: utf-8 -*-

a = Analysis(
    ["perf_benchmark/__main__.py"],
    pathex=["."],
    binaries=[],
    datas=[],
    hiddenimports=["openpyxl", "pyarrow", "transformers", "datasets", "pymysql"],
    excludes=["tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="perf-benchmark",
    console=True,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    name="perf-benchmark",
)
