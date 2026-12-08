# GPU / NPU 设备监控部署

DCGM Exporter 在 GPU 服务器上运行，脚本支持 Docker 和 nerdctl。
GPU 服务器需要 NVIDIA 驱动和 Container Toolkit。nerdctl 还需要 containerd、CNI，nerdctl 2.3+ 需要可用的 CDI 设备声明。
按照 [nerdctl 官方 GPU 文档](https://github.com/containerd/nerdctl/blob/main/docs/gpu.md) 配置；脚本不替换驱动或修改全局运行时配置。
使用具备 GPU/容器权限的账号；nerdctl 默认使用 `default` containerd namespace，可显式设 `NERDCTL_NAMESPACE`。

## 从本机通过 SSH 自动部署

复制模板，填写 GPU 服务器的 SSH IP、端口、用户名、密码和与驱动兼容的 DCGM 镜像。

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

入口检查驱动和容器权限，通过 SFTP 上传 DCGM 脚本及计数器清单，启动 DCGM 并等待实际 GPU 指标。
完成后输出 DCGM 地址和服务器脚本目录。服务器需要 Bash、curl、SFTP 及上述 GPU 运行时，登录账号必须直接具备所需权限。

每次部署使用独立目录 `remote_dir/deployment-<id>`，供 DCGM 绑定挂载。**DCGM 运行期间需保留该目录**。
已有 `perf-dcgm` 时会拒绝重复部署。连接中断、超时或失败后保留远端状态，供进一步检查。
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

## 昇腾 NPU Exporter

昇腾节点使用与驱动兼容的官方 NPU Exporter。对支持 HBM 的节点，在节点上用实际的 `metricConfiguration.json` 执行下列命令。脚本只把 `hbm` 组的 `state` 设为 `ON`，保留采样周期和其他指标组，并在原目录备份旧配置。重复执行会复用已开启的配置。

```bash
python3 deploy/gpu/ascend-hbm.py /usr/local/metricConfiguration.json
```

26.0 及更早版本通常使用 `/usr/local/metricConfiguration.json`，修改后需重启对应的 NPU Exporter 服务。26.1 及以后版本的默认路径是 `/user/mind-cluster/npu-exporter-config/metricConfiguration.json`，支持动态加载。部署时用真实服务配置确认路径和服务名。[昇腾 NPU Exporter 部署文档](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/05_developer_guide/00_installation_deployment/00_manual_installation/03_npu_exporter.md)

把同一端点填入 Run YAML 的 `observation.targets.gpu` 和部署环境的 `OBSERVATION_ASCEND_HBM_URLS`。部署从 Observation 容器验证 Exporter 报告的每张卡都有可用的 AI Core 利用率和 `npu_chip_info_hbm_used_memory`。[Observation 部署验收](../observation/README.md#昇腾-hbm-部署验收)

## 验证

本地部署测试覆盖 Docker 和 nerdctl 的启动参数、SSH 密钥验证、脚本上传和启动失败路径。

```bash
uv run pytest tests/observation/test_gpu_remote.py tests/observation/test_deployment.py
```

真实 GPU 部署以目标服务器的 `/metrics` 返回实际 GPU 利用率样本为准。 [NVIDIA DCGM Exporter 安装文档](https://docs.nvidia.com/datacenter/dcgm/latest/installation/install-dcgm-exporter.html)
