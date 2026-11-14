# 共用 Benchmark 总首页的开发与打包

`/benchmarks` 使用独立的 `benchmark-hub==0.1.0` 包。总首页的 Python 逻辑、HTML/CSS、动画和三份字体只在 `benchmark-hub` 源码项目维护；perf 仅在 `app/results/web.py` 注册 aiohttp 路由。运行期从已安装包读取资源，不需要共享源码目录，也不依赖 React 工作台的构建字体。

## 准备固定版本构建输入

本次锁定的共享源码提交是 `63819e1e3e170db3a4b1705e6031ab66a353bd76`。在共享源码项目使用该版本运行发布工具，向 perf 暂存 wheel 和记录版本、文件名、SHA-256 的 manifest：

```bash
python3 /path/to/benchmark-hub/tools/release.py --target /path/to/perf-benchmark-refactored
cd /path/to/perf-benchmark-refactored
uv lock --check
python3 scripts/check-benchmark-hub.py
uv sync --locked --extra observation
```

暂存目录固定为 `.build/benchmark-hub/`，包含 `benchmark_hub-0.1.0-py3-none-any.whl` 与 `manifest.json`，不提交到 Git。`pyproject.toml` 的正式依赖是 `benchmark-hub==0.1.0`；`tool.uv.sources` 只为源码开发和 Docker 指向这个相对 wheel 路径。`uv.lock` 记录该构建输入。wheel 的 Python 元数据保持普通名称和版本依赖，不携带开发机绝对路径。

更新共享源码后，显式重新执行 `release.py`，然后执行 `uv lock --upgrade-package benchmark-hub`，核对锁文件仅更新共享包相关项，并运行 `python3 scripts/check-benchmark-hub.py` 校验。对于同版本新 wheel，仅用 `--refresh-package` 可能保留旧哈希。构建与部署脚本不会自行猜测共享源码位置，也不会静默替换已暂存 wheel。拿到已有发布输入的使用者可把匹配的 wheel 和 manifest 放回上述目录，无需安装共享项目的构建工具。

## 共同开发

完成上述正常同步后，当前虚拟环境可以临时改用共享源码的 editable 安装：

```bash
uv pip install --no-deps --editable /path/to/benchmark-hub
uv run --no-sync pytest tests/app/test_workbench.py
uv run --no-sync perf-benchmark results serve --root results
```

开发期间用 `uv run --no-sync`，避免 uv 自动同步回锁定的 wheel。发布前重新生成构建输入、检查锁文件，并执行 `uv sync --locked` 恢复固定版本。不要把 editable 绝对路径写入本项目依赖或锁文件。

## 发布产物与 Docker

```bash
sh scripts/build-release.sh --out-dir dist
bash deploy/benchmark/deploy.sh build
```

`build-release.sh` 在构建前要求 wheel 和 manifest 已存在并检查锁文件，再构建 React 工作台与 perf wheel/sdist。`scripts/check-benchmark-hub.py` 同时核对声明版本、相对来源和 wheel 对 manifest、uv.lock 的 SHA-256；仅执行 `uv lock --check` 不会检测所有本地 wheel 字节变更。输出目录同时包含共享 wheel 和 `benchmark-hub-manifest.json`。maturin 的 sdist 也包含 `.build/benchmark-hub/` 的 wheel、manifest、`uv.lock` 和校验脚本，因此解包后可以校验同一份输入再重建。

部署镜像和 `benchmarks/Dockerfile` 的性能验证镜像使用相同的两个暂存文件。builder 将其复制到相同相对目录，通过 SHA-256 校验后再执行 `uv sync --locked`。运行镜像只依赖虚拟环境内的包和包资源。`deploy.sh build` 与 `up` 缺少暂存输入会在调用 Docker 前明确报错；它们不会自动下载或改用另一份总首页源码。

## 离线 wheelhouse

同一批交付必须携带 perf wheel、`benchmark_hub-0.1.0-py3-none-any.whl` 与 `benchmark-hub-manifest.json`；按 manifest 的 `sha256` 校验共享 wheel，两个项目使用同一份产物。可独立离线安装共享组件：

```bash
uv pip install --no-index --find-links /path/to/wheelhouse benchmark-hub==0.1.0
```

perf 还依赖原生扩展及其他 Python 包，发布脚本并不自动收集完整依赖 wheelhouse。目标环境须先按相同锁文件和目标 Python/平台准备所有其余依赖；其中现有 `datasets` Git 依赖也须预先构建、安装对应 commit 的 wheel。确认这些依赖已安装后，可以只安装同批次的两个项目 wheel：

```bash
uv pip install --no-index --no-deps --find-links /path/to/wheelhouse \
  benchmark-hub==0.1.0 perf-benchmark==0.8.0
```

这条命令的 `--no-deps` 不会补齐缺失依赖。原生 perf wheel 必须匹配目标平台；共享包是平台无关的纯 Python wheel。离线运行不需要共享源码、网络字体或 CDN。
