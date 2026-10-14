# Observation 运行示例

标准部署已统一到 [deploy/README.md](../../deploy/README.md)，包含跳板机安装、远端推理/GPU 服务接入、网络和平台启停。

- `ollama.yaml`：本地已有 Ollama/OpenQA/tokenizer 时的小规模功能验证，使用动态 Observer 端口和自动发现。先检查文件路径；正式压测将 sample_rate 恢复为 0.01。
- `observe.yaml`：重放已保存 SQLite 的独立 Observer 配置；只注册客户端结果，不采集历史 Run 的远端服务。

在仓库根目录运行：

```bash
uv run --extra observation perf-benchmark run examples/observation/ollama.yaml \
  2> deploy/observation/logs/ollama.log
# 交互式运行时使用以下命令替代上一条：
uv run --extra observation perf-benchmark run examples/observation/ollama.yaml --tui
uv run --extra observation perf-benchmark observe examples/observation/results/ollama.db \
  --config examples/observation/observe.yaml
```

并发配置使用同一个 discovery_dir 和不同的 saver.settings.path；端口保留为 0，由系统分配。监控目标配置示例见 [deploy/run.yaml](../../deploy/run.yaml)。

请求 Trace 默认使用 `observation.trace_mode: benchmark`。日常采样使用 `observe`；完整请求诊断使用 `debug`。基础指标和 SQLite 查询不依赖 Trace 模式。`trace_export: false` 用于禁用 OTLP 导出的开销校准。
