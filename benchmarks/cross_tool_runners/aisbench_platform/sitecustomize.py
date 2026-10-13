"""Apply disclosed progress IPC adaptation only to the AISBench experiment.

AISBench LocalRunner starts the native task in another Python interpreter even
with --debug. PYTHONPATH and this explicit marker propagate the same narrow
platform adaptation; other benchmark tools do not receive this environment.
"""

import os

if os.environ.get("PERF_BENCHMARK_AIS_PLATFORM") == "1":
    from evalscope_aisbench import install_aisbench_platform

    install_aisbench_platform()
