# vLLM cache阶段：新native6741的冻结执行清单

执行已结束，以下命令保留为当时的冻结执行方案，不应再次运行覆盖现有结果。实际Chat48成功、Responses48严格ProtocolError、gate一次通过；完整结果与Chat未按计划绑定provenance的流程错误见cache_vllm_results.md。原pending及正式产物保留，不能把下面“必须先绑定”的计划误认为Chat实际已经做到。

计划使用明确存在的原成功配置vllm-seven-tools-v13/r01-random-c1-ours/Run.yaml；SHA45d481abcae59098a5a21135c967d907f1f8ddd83c7be841976c22b58e712b90，无未来配置fallback。执行native固定为6741f0714a689aaf9d468211cad64055b9cb9d2887291fff7e99da08724ebb72，artifact22/measurement v13，来源为已通过2961全量/95.42%覆盖及Rust四项检查的冻结版本。

准备阶段通过实际离线build_request作用域核对：

- .scratch/real-serving-2026-10-28/cache-vllm-chat-6741-v13/：6Run、12Trial、48正式请求。
- .scratch/real-serving-2026-10-28/cache-vllm-responses-6741-v13/：独立6Run、12Trial、48正式请求，wire store=false。
- .scratch/real-serving-2026-10-28/vllm-real-e2e-gate-6741-v13/Run.yaml：既有gate一次，1warmup+1正式请求；静态ServicePreparation合同已检查。

每目录有prepared-provenance.json。准备时cache-on容器尚未产生，因此两个manifest最初的deployment_id明确为PENDING_ROOT_CACHE_ON_GO，不代表任何旧部署；原计划要求root实际cache-on GO后绑定真实身份，不能直接执行带pending的矩阵。Chat未做到此要求的真实偏差已在结果报告单列。

## GO前置

原计划要求root完成实际cache-on部署与健康/独占确认，原native源码18文件已与固定官方版本核验。所需实际配置：enable_prefix_caching、enable_prompt_tokens_details、VLLM_SERVER_DEV_MODE=1，保持WSL2 pinned-memory原设置；mamba默认align，不额外强开all或改block size。POST /reset_prefix_cache必须HTTP200且JSON success=true，两个原生running/waiting gauge必须齐全为0；helper会在每case强制检查。准备阶段不提前探测这些接口。

以下只在root明确GO之后执行。实际container/deployment ID由root提供，不从旧cache-off容器推测。

```bash
validation_root='/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored'
cd "$validation_root"
export VLLM_CACHE_DEPLOYMENT_ID='ROOT_SUPPLIED_ACTUAL_CACHE_ON_ID'
```

将纯provenance字段绑定到实际新部署，并记录绑定前后hash；不改变任何请求配置、EOS、预算或正文，也不修改已有正式结果。

```bash
.venv/bin/python - <<'PY'
from datetime import datetime, timezone
import hashlib, json, os, pathlib, yaml
root = pathlib.Path.cwd()
base = root / '.scratch/real-serving-2026-10-28'
deployment = os.environ['VLLM_CACHE_DEPLOYMENT_ID']
assert deployment and deployment not in {'ROOT_SUPPLIED_ACTUAL_CACHE_ON_ID', 'PENDING_ROOT_CACHE_ON_GO'}
native_sha = hashlib.sha256((root / 'perf_benchmark/_native.cpython-312-darwin.so').read_bytes()).hexdigest()
assert native_sha == '6741f0714a689aaf9d468211cad64055b9cb9d2887291fff7e99da08724ebb72'
for name in ('cache-vllm-chat-6741-v13', 'cache-vllm-responses-6741-v13'):
    folder = base / name
    path = folder / 'manifest.json'
    manifest = json.loads(path.read_text())
    assert manifest['status'] == 'prepared_only' and not manifest['load_sent']
    assert manifest['deployment_id'] == 'PENDING_ROOT_CACHE_ON_GO'
    assert not (folder / 'real-cache-results.json').exists()
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest['deployment_id'] = deployment
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
    binding = {'bound_at': datetime.now(timezone.utc).isoformat(), 'deployment_id': deployment,
               'native_sha256': native_sha, 'manifest_before_sha256': before,
               'manifest_after_sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'load_sent': False}
    with (folder / 'deployment-binding.json').open('x') as stream:
        json.dump(binding, stream, indent=2)
gate = base / 'vllm-real-e2e-gate-6741-v13'
path = gate / 'Run.yaml'
config = yaml.safe_load(path.read_text())
before = hashlib.sha256(path.read_bytes()).hexdigest()
assert 'deployment' not in config['application']['conditions']
config['application']['conditions']['deployment'] = deployment
path.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False))
with (gate / 'deployment-binding.json').open('x') as stream:
    json.dump({'deployment_id': deployment, 'native_sha256': native_sha, 'load_sent': False,
               'config_before_sha256': before, 'config_after_sha256': hashlib.sha256(path.read_bytes()).hexdigest()},
              stream, indent=2)
PY
```

## 每协议恰好一轮，分开保留

```bash
.venv/bin/python benchmarks/real_serving_validation_2026_10_28/cache_validation.py run \
  --prepared .scratch/real-serving-2026-10-28/cache-vllm-chat-6741-v13 \
  > .scratch/real-serving-2026-10-28/cache-vllm-chat-6741-v13/execution-driver.log 2>&1
```

```bash
.venv/bin/python benchmarks/real_serving_validation_2026_10_28/cache_validation.py run \
  --prepared .scratch/real-serving-2026-10-28/cache-vllm-responses-6741-v13 \
  > .scratch/real-serving-2026-10-28/cache-vllm-responses-6741-v13/execution-driver.log 2>&1
```

Chat缓存证明为主要目标：none必须真实正命中；salt跨scope检查实际0；prefix只比较相对none减少，允许system/template残留16/32等真实命中。同cycle后续请求必须超过首请求，跨Trial只要求首请求相对已暖none减少。缺usage不补0。

Responses仍严格处理已知预算终态矛盾：event completed/status incomplete必须ProtocolError，缺席error为None；新native只保留有效usage和标量，不把失败变成功。预算16、EOS、thinking设置和输入不为通过而改。若模型自然EOS产生合法completed则按原合同记录；不能预先把所有请求强制归类。即使失败请求cached usage可观测，也不等于transport通过或完整缓存功能验收；两种协议分别展示。

## 既有真实E2E gate恰好一次

root确认同一服务仍健康且独占后执行；失败保留，不重跑。数据目录是新目录，pytest临时正式SQLite/Parquet会保留。

```bash
PERF_BENCHMARK_REAL_E2E=1 \
PERF_BENCHMARK_SERVING_E2E_CONFIG="$validation_root/.scratch/real-serving-2026-10-28/vllm-real-e2e-gate-6741-v13/Run.yaml" \
uv run --no-sync pytest -q tests/e2e/test_real_serving.py \
  --basetemp .scratch/real-serving-2026-10-28/vllm-real-e2e-gate-6741-v13/pytest-tmp \
  --junitxml=.scratch/real-serving-2026-10-28/vllm-real-e2e-gate-6741-v13/gate.xml \
  > .scratch/real-serving-2026-10-28/vllm-real-e2e-gate-6741-v13/gate.log 2>&1
```

全部结束先用已有原生gauge确认空闲并立即通知root释放，离线整理随后进行。最终正常服务重启由root的launch_vllm_final.ps1管理，DEV0，不由本清单发起。
