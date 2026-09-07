# GPU 服务器组件

推理引擎和 GPU 遥测在实际 GPU 服务器运行，不能在压测跳板机运行 DCGM 代替远端 GPU 数据。

1. 验证 NVIDIA 驱动和 GPU 可见性，安装 NVIDIA Container Toolkit。
2. 用实际模型和引擎版本部署推理服务，开放内网 API 及原生 `/metrics`。模型文件留在服务端；跳板机需要数据集和对应 tokenizer。
3. 根据 NVIDIA 的驱动/DCGM 兼容要求选定 Exporter 镜像，再在 GPU 服务器执行以下命令。命令要求显式给出镜像和 GPU 服务器绑定地址，避免假定某个驱动组合可用：

```bash
export DCGM_EXPORTER_IMAGE='nvcr.io/nvidia/k8s/dcgm-exporter:<与驱动兼容的固定版本>'
export GPU_BIND_IP='<GPU服务器内网IP>'
docker run -d --name perf-dcgm-exporter --restart unless-stopped \
  --gpus all --cap-add SYS_ADMIN \
  -p "${GPU_BIND_IP}:9400:9400" "$DCGM_EXPORTER_IMAGE"
```

4. 防火墙仅允许跳板机的采集流量访问 9400。在 Run YAML 的 `observation.targets.gpu` 填入该服务器地址。
5. Profile 仅对已提供 pprof 的服务配置 targets；Python/vLLM 的 `/metrics` 不是 pprof。GPU kernel 分析使用独立诊断运行的 Nsight/PyTorch Profiler；本部署不会自动启用它们。

参考：[NVIDIA DCGM Exporter](https://docs.nvidia.com/datacenter/dcgm/latest/gpu-telemetry/dcgm-exporter.html)、[vLLM metrics](https://docs.vllm.ai/en/latest/design/metrics/)、[SGLang production metrics](https://docs.sglang.io/docs/references/production_metrics)。按固定引擎版本核对参数和权限。
