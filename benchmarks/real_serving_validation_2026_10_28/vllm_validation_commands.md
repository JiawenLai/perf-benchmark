# vLLM 后续独占窗口命令

本文仅准备命令，当前不发送推理。冷启动容器1ee21e7fa6b3及VLLM_WSL2_ENABLE_PIN_MEMORY=1由root管理；cache-on重启后必须记录新的实际deployment ID，不能沿用冷启动ID。版本使用实际镜像/服务报告值，不猜测。

以下源路径应来自完成后的正式vLLM成功C1 case；文件不存在或版本/部署身份未提供时先停止该步骤，不换SGLang结果冒充vLLM成功配置。

```bash
validation_root='/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored'
cd "$validation_root"
source_config="$validation_root/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-random-c1-ours/Run.yaml"
test -f "$source_config"
: "${VLLM_VERSION:?use the actual image/service version}"
```

## Observation45s

正式七工具窗口释放后执行唯一一次；此步骤可在cache-off部署完成后、cache-on重启前进行。默认不带--run只prepare，不发送HTTP；独占窗口执行时才加--run。输出目录须为新目录。

```bash
.venv/bin/python benchmarks/real_serving_validation_2026_10_28/observation.py \
  --config "$source_config" --engine vllm --engine-version "$VLLM_VERSION" \
  --metrics-address 100.113.93.11:30000 --gpu-address 100.113.93.11:9400 \
  --prometheus http://127.0.0.1:19090 \
  --discovery-dir "$validation_root/.scratch/real-serving-2026-10-28/observation-targets" \
  --advertise-host host.lima.internal --duration 45 \
  --output "$validation_root/.scratch/real-serving-2026-10-28/observation-vllm" --run
```

前置只读检查必须看到vllm:num_requests_running、vllm:num_requests_waiting及三个真实GPU基础字段。完整通过条件仍是产品monitor API三组实时available至少3次、原生服务/GPU query实际可见、正式Run成功与discovery清理；不能用curl替代Observation。

## Cache-on后的两个明确协议矩阵

先由root核实cache-on、/health200、独占、POST /reset_prefix_cache及实际成功状态200；如果该版本实际状态不同，按真实结果调整明确参数，不能探测fallback。每个case reset前后两个原生running/waiting gauge必须齐全且为0。两套矩阵分别prepare/执行，不能在一套运行中改helper。

实际vLLM0.29镜像18份源码已与固定commit核验一致：cache-on除--enable-prefix-caching外，需要--enable-prompt-tokens-details报告Chat缓存用量，以及VLLM_SERVER_DEV_MODE=1注册reset接口；已有WSL2 pinned-memory设置保持。mamba模式自动align，不额外强制all或block size。root管理部署，详见vllm_cache_source_review.md。200还必须实际JSON success=true，helper会拒绝false。

```bash
: "${VLLM_CACHE_DEPLOYMENT_ID:?use the actual cache-on deployment identity}"
.venv/bin/python benchmarks/real_serving_validation_2026_10_28/cache_validation.py prepare \
  --config "$source_config" --protocol chat --engine vllm --engine-version "$VLLM_VERSION" \
  --deployment-id "$VLLM_CACHE_DEPLOYMENT_ID" \
  --reset-method POST --reset-path /reset_prefix_cache --reset-success-status 200 \
  --output "$validation_root/.scratch/real-serving-2026-10-28/cache-vllm-v13"
.venv/bin/python benchmarks/real_serving_validation_2026_10_28/cache_validation.py run \
  --prepared "$validation_root/.scratch/real-serving-2026-10-28/cache-vllm-v13"
```

```bash
.venv/bin/python benchmarks/real_serving_validation_2026_10_28/cache_validation.py prepare \
  --config "$source_config" --protocol responses --engine vllm --engine-version "$VLLM_VERSION" \
  --deployment-id "$VLLM_CACHE_DEPLOYMENT_ID" \
  --reset-method POST --reset-path /reset_prefix_cache --reset-success-status 200 \
  --output "$validation_root/.scratch/real-serving-2026-10-28/cache-vllm-responses-v13"
.venv/bin/python benchmarks/real_serving_validation_2026_10_28/cache_validation.py run \
  --prepared "$validation_root/.scratch/real-serving-2026-10-28/cache-vllm-responses-v13"
```

每协议为3mode×2scope×2Trial×4请求，即48请求。缺cached usage、none无正命中或不支持salt如实单列，不补0、不自动换协议、不重跑到通过。Responses实际wire store=false，预算max_output_tokens16；实际输出数量以服务usage为准。

## 既有真实E2E gate

Chat缓存prepare后，从其cross_cycle-salt配置生成唯一gate配置。这里只准备YAML，不发HTTP。该gate一个warmup加一个正式请求，不能记为缓存生效证据。

```bash
export VLLM_VERSION VLLM_CACHE_DEPLOYMENT_ID
.venv/bin/python - <<'PY'
import hashlib, json, os, pathlib, yaml
root = pathlib.Path.cwd()
source = root / '.scratch/real-serving-2026-10-28/cache-vllm-v13/cross_cycle-salt/Run.yaml'
folder = root / '.scratch/real-serving-2026-10-28/vllm-real-e2e-gate-v13'
folder.mkdir(exist_ok=False)
config = yaml.safe_load(source.read_text())
config['name'] = 'vllm-existing-real-e2e-gate-v13'
config['pipeline']['scheduler']['settings'].update(repetitions=1, stop={'session_count': 1})
config['pipeline']['saver']['settings']['path'] = str(folder / 'overridden-by-gate.sqlite')
config['application'] = {
  'preparation': {'adapter': 'vllm', 'exclusive': True, 'warmup_requests': 1, 'timeout_seconds': 180},
  'conditions': {'deployment': os.environ['VLLM_CACHE_DEPLOYMENT_ID'],
                 'server_version': os.environ['VLLM_VERSION'], 'cache': 'salt-requested-backend-unverified'},
}
path = folder / 'Run.yaml'
path.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False))
(folder / 'prepared.json').write_text(json.dumps({
  'load_sent': False, 'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
  'config_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
  'warmup_requests': 1, 'formal_requests': 1,
}, indent=2) + '\n')
PY
```

root确认/health200和独占后，恰好执行一次，不重试；--basetemp为本次独立新目录，保留正式SQLite/Parquet、JUnit和日志。

```bash
PERF_BENCHMARK_REAL_E2E=1 \
PERF_BENCHMARK_SERVING_E2E_CONFIG="$validation_root/.scratch/real-serving-2026-10-28/vllm-real-e2e-gate-v13/Run.yaml" \
uv run --no-sync pytest -q tests/e2e/test_real_serving.py \
  --basetemp .scratch/real-serving-2026-10-28/vllm-real-e2e-gate-v13/pytest-tmp \
  --junitxml=.scratch/real-serving-2026-10-28/vllm-real-e2e-gate-v13/gate.xml \
  > .scratch/real-serving-2026-10-28/vllm-real-e2e-gate-v13/gate.log 2>&1
```
