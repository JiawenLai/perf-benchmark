# GPU 端：Docker / nerdctl

DCGM 与 Nsight 在 GPU 服务器执行，运行时显式选择 `docker` 或 `nerdctl`，不提供集群部署。
需要可工作的 NVIDIA 驱动、Container Toolkit；nerdctl 还需要 containerd、CNI，以及构建镜像时的 BuildKit。
nerdctl 2.3+ 的 GPU 路径需要可用的 CDI 设备声明，`--init` 需要主机上的 tini。
按照 [nerdctl 官方 GPU 文档](https://github.com/containerd/nerdctl/blob/main/docs/gpu.md) 配置；脚本不替换驱动或修改全局运行时配置。
使用具备 GPU/容器权限的账号；nerdctl 默认使用 `default` containerd namespace，可显式设 `NERDCTL_NAMESPACE`。

## 从本机通过 SSH 自动部署

复制模板，填写 GPU 的 SSH IP、port、username、password，以及兼容的镜像与本地 Nsight 安装包：

```bash
cp deploy/gpu/remote.example.yaml deploy/gpu/remote.local.yaml
chmod 600 deploy/gpu/remote.local.yaml
# 编辑 remote.local.yaml 后执行
uv run --group gpu-deploy python deploy/gpu/remote.py deploy/gpu/remote.local.yaml
```

`password` 可直接填写，也可留空后隐藏输入；密码配置已被 Git 忽略，不上传服务器。
首次连接显示服务器 SHA256 指纹，核实后输入 yes，保存至本机 `~/.ssh/known_hosts`；
后续自动校验，密钥变化立即拒绝。无人值守运行须提前完成主机身份确认。
SSH 使用 [Paramiko](https://docs.paramiko.org/en/stable/api/client.html) 的密码认证、主机密钥校验与 SFTP；
依赖只在 `gpu-deploy` 工具组和开发测试环境中安装，不进入 Benchmark 运行依赖。

入口依次检查驱动/容器权限，上传固定文件清单和 `.deb`，构建 Nsight 镜像，启动 DCGM，
等待实际 GPU 指标。完成后输出 DCGM 地址、诊断镜像和服务器脚本目录。
服务器需要 Bash、curl、SFTP 及上述 GPU 运行时；登录账号必须直接具备权限，脚本不自动 sudo。
Nsight 的基础镜像和 CLI 安装包由目标引擎、CPU 架构和驱动决定，单凭 SSH 信息无法选定。

每次使用独立 `remote_dir/deployment-<id>` 目录，保留供 DCGM bind mount 与后续诊断使用。
**DCGM 运行期间不要删除该目录**。构建失败时不会启动 DCGM；已有 `perf-dcgm` 时提前拒绝重复部署。
连接中断、超时或失败后保留远端状态，检查后再操作，不自动回滚或重试。
Nsight 部署完成表示诊断镜像已构建；实际采集使用下方 `nsight.sh ... run`，不会部署时启动推理负载。
远程部署不改本地 Observation/Run 配置；按下文将输出的 DCGM 地址加入 GPU targets。

## DCGM

确认 `nvidia-smi` 可见目标 GPU，选择与驱动兼容的固定镜像：

```bash
export DCGM_EXPORTER_IMAGE='nvcr.io/nvidia/k8s/dcgm-exporter:<固定兼容版本>'
export GPU_BIND_IP='<GPU服务器内网IP>'
bash deploy/gpu/dcgm.sh nerdctl up
# Docker 替换为：bash deploy/gpu/dcgm.sh docker up
bash deploy/gpu/dcgm.sh nerdctl status
bash deploy/gpu/dcgm.sh nerdctl logs
bash deploy/gpu/dcgm.sh nerdctl stop
```

脚本启动名为 `perf-dcgm` 的容器，等待 9400 `/metrics` 出现实际 GPU 利用率样本。
同名容器已存在时拒绝再次创建；重启可直接使用对应运行时的 `start perf-dcgm`。
更新镜像/参数需先停止并显式移除旧容器，再重新部署，脚本不会替换别人的容器。
只赋予 Exporter 所需的 `SYS_ADMIN`，不使用 privileged；基础遥测每 5 秒采集，不启用 `DCGM_FI_PROF_*`。
已有可用 Exporter 时直接复用，不重复安装。只向 Alloy 所在网络开放 9400。

Run YAML 中填写稳定、可从 Observation 容器访问的 GPU 节点地址：

```yaml
observation:
  enabled: true
  targets:
    gpu:
      - address: gpu-server.internal:9400
        service_name: dcgm
```

## Nsight Systems 诊断镜像与采集

使用与正式推理服务相同版本的 Debian/Ubuntu 基础镜像，其中须有 Python 3、apt-get 和推理程序。
从 NVIDIA 获取匹配 CPU 架构及驱动的固定版 standalone CLI `.deb`，校验后放入
`deploy/gpu/nsight-systems-cli.deb`（Git 忽略）。不自动猜测包管理器或安装最新版本。

```bash
export INFERENCE_IMAGE='<固定版本推理镜像>'
export NSIGHT_IMAGE='<你的registry>/inference-nsight:<固定版本>'
bash deploy/gpu/nsight.sh nerdctl build
# Docker 替换为：bash deploy/gpu/nsight.sh docker build

export BENCHMARK_RUN_ID='<被调查的Run ID>'
export GPU_BIND_IP='<GPU服务器内网IP>'
export GPU_DEVICES='<分配给诊断的GPU UUID>'
export MODEL_DIR='/absolute/models'
export REPORT_DIR='/absolute/nsight-reports'
export CAPTURE_DELAY_SECONDS=120
export CAPTURE_SECONDS=30
bash deploy/gpu/nsight.sh nerdctl run vllm serve /models/model --host 0.0.0.0 --port 8000
# Docker 替换为：bash deploy/gpu/nsight.sh docker run <相同推理命令>
```

模型目录只读，报告写入宿主 `REPORT_DIR/<diagnostic_id>/`，容器退出后仍保留。
默认诊断端口为 8001，可通过 `DIAGNOSTIC_PORT` 修改，不替换正式推理服务。
镜像显式执行传入命令，不继承基础镜像 entrypoint；必要的初始化须包含在诊断命令中。
默认关闭 CPU sampling/context-switch collection，只采 CUDA/NVTX，不授予 privileged 或宿主 PID namespace。
权限不足时按 NVIDIA 文档处理，不自动提权。

另一个终端等待诊断推理服务就绪，然后在 Benchmark 容器内对该诊断地址执行同配置负载。
采集延迟从进程启动计时，不代表模型已就绪；按加载时间设置 0–3600 秒，采集窗口为 1–300 秒。
到期后结束本次诊断进程组，再导出报告；命令在前台运行，失败不会自动重发诊断负载。
选择空闲 GPU，诊断负载不要与正式性能验收同时运行。多 GPU 可在 `GPU_DEVICES` 中用逗号列出分配的设备。

## 接入同一个 Grafana

采集输出包含 `capture.json`、`report.nsys-rep`、Nsight 自有 SQLite 导出和三个官方 stats CSV。
这些是独立诊断 artifact，不是正式 Run 结果。所有文件只保存在诊断卷，不写入 Benchmark SQLite。
CSV 来自 `cuda_gpu_kern_sum`、`cuda_gpu_mem_time_sum`、`cuda_api_sum`；不依赖 Nsight 内部 SQL schema。
Nsight 未生成某报告时明确记录 unavailable；缺失本应存在的文件或不识别的列/单位使导入失败。

将原始 `.nsys-rep` 放到已有内网 artifact 服务。把完整报告目录复制到 Benchmark 工具容器后导入：

```bash
docker exec perf-benchmark mkdir -p /work/diagnostics
docker cp /absolute/diagnostic-id perf-benchmark:/work/diagnostics/
docker exec -it perf-benchmark bash
python -m perf_benchmark.app.nsight /work/diagnostics/diagnostic-id \
  --nsys-version '<capture.json中完整的nsys_version，必须与选定版本一致>' \
  --artifact-url 'https://artifacts.internal/nsight/diagnostic-id/report.nsys-rep' \
  --loki-endpoint http://observation:3100/loki/api/v1/push \
  --dry-run
# 检查输出后去掉 --dry-run，即发送到 Observation 容器内的 Loki
```

默认 Loki 入口为 `http://127.0.0.1:3100/loki/api/v1/push`，可用 `--loki-endpoint` 指定。
导入器先校验所有报告，再发送一次有大小上限的请求；失败返回非零，不自动重试。
不要把带鉴权 query 的临时 URL 写进诊断记录，使用受控的稳定 artifact URL。
相同报告再次导入会生成新的导入事件，不提供 exactly-once；通过 diagnostic ID 和导入时间识别重复，
不要对重复导入的耗时求和。

更新平台后，原 Grafana 的 Performance 文件夹新增 **Nsight diagnostics**，Benchmark 看板也提供链接。Nsight 摘要写入 Loki，默认 `up` 的 minimal 档不启动 Loki，也不发布 3100。导入和看板筛选使用 full：

```bash
bash deploy/observation/deploy.sh up full
```

看板提供采集元数据和报告链接、Top 20 kernels、Top 20 memory operations、Top 20 CUDA API calls。
Run/diagnostic 文本框按 ID 前缀筛选。每项保留全部行计算的累计耗时分母，Top 20 不改变百分比口径。
默认查询最近7天的**导入时间**，不是捕获时间；这样旧报告也能在导入后查看。
Loki 中 ID、kernel 名都为 JSON 字段，不做高基数索引标签；沿用平台7天诊断保留期。
Grafana 查询最多显示 1000 条，先筛选一个 diagnostic ID，完整数据查看原报告。

## 关联与测量边界

- `BENCHMARK_RUN_ID` 是显式指定的被调查 Run 关联，不声明此次采集就是那个 Run 的原始现场。
  重跑的正式结果仍有自己的 Run ID。本入口不自动修改 Run YAML 或把运行标记写入其 SQLite。
- `diagnostic_id` 唯一标识采集，记录节点/宿主机、容器可见 GPU UUID、版本及请求的延迟/时长。
  UUID 列表是可见设备清单，不证明每个设备均被使用；MIG 精确实例及进程/kernel 归属在原始报告查看。
- `started_unix_ns` / `finished_unix_ns` 是包装命令边界，包括启动/导出；不是精确 CUDA 采集起止。
  看板不把它们伪装为 Trace 时间点；真正的 CUDA/NVTX 时间线保留在 Nsight 报告。
- 官方 summary 汇总所采集进程/设备。kernel 累计耗时可能跨 stream/GPU 重叠，百分比不是墙钟 GPU 利用率。
  CUDA API 耗时不是 kernel 耗时；内存操作耗时不自动等于带宽瓶颈。
- 客户端 Trace 到服务端需要真实传播与埋点；从请求到 batch/NVTX/kernel 需要引擎关联能力。
  这个看板只建立 Run/host/时间窗关联，不生成伪造的服务端 Span。
- 本目录 DCGM 默认不采 profiling counters。其他 DCGM/GPU Operator 实例若采集这些计数器，
  使用 Nsight 前由其所有者暂停、结束后恢复；不通过我们的脚本操作不归本部署所有的 DCGM。
- Nsight Compute 不在当前导入契约中，不接受 `.ncu-rep`；其 kernel replay 需要单独诊断设计。

## 验证

```bash
uv run pytest tests/observation/test_nsight.py tests/observation/test_examples.py
GRAFANA_ADMIN_PASSWORD=local-validation docker compose -f deploy/observation/compose.yaml config --quiet
```

本地测试验证 CSV 单位/分母、Top N、缺失/版本失败、HTTP 接收协议及部署模板。
真实 GPU 验收还需确认：镜像成功构建、服务可启动、报告含 CUDA 数据、容器/目录生命周期、Loki 导入后
Grafana 查询及链接可用。真实 GPU、驱动、容器运行时和平台未就绪时不能用 fixture 测试声称完成部署验证。

参考：[DCGM 容器](https://docs.nvidia.com/datacenter/dcgm/latest/installation/install-dcgm-exporter.html)、
[nerdctl GPU](https://github.com/containerd/nerdctl/blob/main/docs/gpu.md)、
[Nsight 安装](https://docs.nvidia.com/nsight-systems/InstallationGuide/)、
[Nsight CLI](https://docs.nvidia.com/nsight-systems/UserGuide/)、
[stats 语义](https://docs.nvidia.com/nsight-systems/AnalysisGuide/)、
[计数器并用限制](https://docs.nvidia.com/datacenter/dcgm/latest/learn/modules/profiling.html)。

采集摘要当前为 `nsight-systems-summary-v2`，旧摘要立即拒绝。
可在调用 `nsight.sh` 前设置 `DIAGNOSTIC_RUN_ID` 为这次独立诊断压测的 Run ID；不提供时记录 null。
`BENCHMARK_RUN_ID` 始终是被调查的来源 Run，`diagnostic_id` 始终是采集 ID，三者不得互相替代。
面板分别显示三种身份；Loki 摘要时间为导入时间，应同时核对摘要中的实际采集时间。
