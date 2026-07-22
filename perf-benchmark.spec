# -*- mode: python ; coding: utf-8 -*-

a = Analysis(
    ["perf_benchmark/__main__.py"],
    pathex=["."],
    binaries=[],
    datas=[
        ("perf_benchmark/results/reporting/report_template.html", "perf_benchmark/results/reporting"),
        (
            "perf_benchmark/repository/tokenizer",
            "perf_benchmark/repository/tokenizer",
        ),
    ],
    hiddenimports=[
        "openpyxl",
        "pyarrow",
        "transformers",
        "datasets",
        "pymysql",
        "tiktoken",
        "tiktoken_ext.openai_public",
    ],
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
