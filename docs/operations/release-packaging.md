# 双架构镜像与 Helm 发布

项目从 0.4.0 起不再发布 PyInstaller/onedir 可执行文件，只发布 64 位 x86 和
64 位 ARM 两套容器制品。

Docker 的标准平台名称与操作系统常见名称对应如下：

| Docker 平台 | 常见系统名称 | 适用服务器 |
|---|---|---|
| `linux/amd64` | `x86_64` | Intel/AMD 64 位 x86 |
| `linux/arm64` | `aarch64` | ARM 64 位 |

`amd64` 是 64 位 x86 指令集的 Docker 标准名称，不表示镜像只能运行在 AMD CPU。
项目不构建 32 位 `linux/386` 镜像。

## 构建全部制品

构建主机需要 Docker，并且 Docker daemon 必须支持目标平台模拟或原生构建。
执行：

```bash
./pack.sh
```

脚本会依次完成：

1. 构建并 smoke test `perf-benchmark:0.4.0-amd64`；
2. 构建并 smoke test `perf-benchmark:0.4.0-arm64`；
3. 将镜像保存为 gzip 压缩的 Docker image archive；
4. 为两个架构分别生成带默认镜像 tag 和 Kubernetes node selector 的 Helm 包；
5. 生成 SHA-256 校验文件。

输出目录：

```text
dist/
├── perf-benchmark-0.4.0-linux-amd64.tar.gz
├── perf-benchmark-0.4.0-linux-arm64.tar.gz
├── perf-benchmark-0.4.0-linux-amd64.tgz
├── perf-benchmark-0.4.0-linux-arm64.tgz
└── SHA256SUMS-0.4.0.txt
```

可以通过环境变量修改镜像仓库名称：

```bash
PERF_BENCHMARK_IMAGE_REPOSITORY=registry.example.com/tools/perf-benchmark ./pack.sh
```

网络环境访问 PyPI 较慢时，可以为 Docker 构建指定兼容的 Python 包镜像：

```bash
PERF_BENCHMARK_PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple ./pack.sh
```

## x86_64 部署

先把镜像加载到目标节点使用的 Docker daemon：

```bash
docker load -i dist/perf-benchmark-0.4.0-linux-amd64.tar.gz
docker image inspect perf-benchmark:0.4.0-amd64 --format '{{.Os}}/{{.Architecture}}'
```

预期平台是 `linux/amd64`。安装对应 Helm 包：

```bash
helm install perf-benchmark-amd64 \
  dist/perf-benchmark-0.4.0-linux-amd64.tgz
```

该包默认使用 `perf-benchmark:0.4.0-amd64`，并设置：

```yaml
nodeSelector:
  kubernetes.io/arch: amd64
```

## ARM64 部署

```bash
docker load -i dist/perf-benchmark-0.4.0-linux-arm64.tar.gz
docker image inspect perf-benchmark:0.4.0-arm64 --format '{{.Os}}/{{.Architecture}}'

helm install perf-benchmark-arm64 \
  dist/perf-benchmark-0.4.0-linux-arm64.tgz
```

该包默认使用 `perf-benchmark:0.4.0-arm64`，并把 Pod 调度到
`kubernetes.io/arch: arm64` 节点。

## 将镜像提供给 Kubernetes

`docker load` 只会导入当前 Docker daemon。若 Kubernetes 节点使用独立容器运行时，
还必须把镜像导入每个目标节点，或者推送到节点可访问的镜像仓库。

常见本地集群：

```bash
# kind
kind load docker-image perf-benchmark:0.4.0-amd64 --name my-cluster

# k3d
k3d image import perf-benchmark:0.4.0-amd64 -c my-cluster
```

使用远端仓库时：

```bash
docker tag perf-benchmark:0.4.0-amd64 \
  registry.example.com/tools/perf-benchmark:0.4.0-amd64
docker push registry.example.com/tools/perf-benchmark:0.4.0-amd64

helm install perf-benchmark-amd64 \
  dist/perf-benchmark-0.4.0-linux-amd64.tgz \
  --set image.repository=registry.example.com/tools/perf-benchmark
```

生产集群应同时确认目标节点标签、PVC storage class、镜像拉取凭据和资源限制。
