# 稳定性压测的 Response Inspector

在工作台选择「稳定性测试 · Response Inspector」，或使用 [命令行配置](response-inspector.yaml)。为 Judge 配置 Chat Completions URL、模型 ID、API Key 和置信度阈值。CLI 示例通过环境变量 `DEEPSEEK_API_KEY` 读取密钥。

在已有稳定性场景中，保留该场景的 Scheduler 和 Executor 设置，从示例复制 `pipeline.saver.settings.body_store`，并把 `response-inspector` 追加到 `pipeline.exporter.plugins`。普通场景默认关闭正文接收和评判。按 `traceparent` 关联时，同时启用 `observation.enabled: true` 与 `trace_mode: observe`。

网关把回答交给客户端的同时，从独立的有界队列向 `POST /mirror` 投递副本。首次接入先发一条短请求，在「任务诊断」的「回复检查与判定」核对「已保存正文」和「已关联判定」。直接连接尚未配置镜像的推理服务时，已保存数为 0。收尾后异常数显示「无自动判定」，覆盖率显示「未知」。

正常收尾时，接收器在负载结束后继续开放 `body_store.gateway_grace_seconds` 秒，默认 1 秒。按网关队列的实际投递延迟设置这个窗口。窗口结束后停止接纳新副本，在 Inspector 的 `drain_timeout_seconds` 内等待在途投递和已接纳判定。晚于窗口的投递由网关记录失败。若任务取消或执行失败，接收器立即停止接纳，保留已提交的判定、待处理正文和当前计数，主压测结果继续封存。短暂的旁路读取或提交确认错误最多尝试三次。

Judge 检查可见回答中的乱码、失控重复和不连贯内容。置信度严格大于阈值才累计到自动通过或异常，等于或低于阈值的回答留给人工复核。开启 `delete_after_inspection` 后，只有收到正式结果提交回执的自动判定才清理正文。评判错误和低置信度样本保留在旁路目录。Grafana 的「6 · 回答质量」可按 Run 或 Trial 查看已提交的累计数。

[完整运行配置](response-inspector.yaml) 中的 SQLite Saver 子进程在发压前开始接收。网关从同一次模型请求的转发链取得响应副本，通过自己的有界旁路队列投递。网关转发和关闭客户端响应都应独立于镜像投递。部署侧分别记录旁路队列溢出与投递失败，才能核对覆盖率。

## 定位 Run 与接收地址

```yaml
pipeline:
  saver:
    plugin: sqlite
    settings:
      path: results/run.sqlite
      body_store:
        enabled: true
        path: response-bodies
        gateway_host: 127.0.0.1
        gateway_port: 18082
```

相对路径以运行配置的基础目录为准。Run 活跃期间，`response-bodies/<run_id>/gateway.json` 公布本次 `run_id` 与完整的 `gateway_endpoint`。配置端口 0 由操作系统分配空闲端口，适合单机自动发现。不同 Run 并行时使用不同监听端口。网关在开始转发前从部署编排取得本次 Run 身份，写入每条镜像。配置固定端口时，接收方也检查 Run 身份。

远程网关可绑定 Saver 主机的地址，并设置 `gateway_token_env` 为共享密钥的环境变量名。投递请求使用 `Authorization: Bearer <密钥>`。对外提供 HTTPS 可在部署侧用现有 TLS 反代转发到该监听器。监听地址使用 `0.0.0.0` 或 `::` 时，远程调用方使用该主机的可达地址。

## 投递最终回答

每条响应副本发送一次 `POST /mirror`，使用 UTF-8 JSON、固定的 `Content-Length` 与未压缩的 HTTP 正文。以下示例假设 gateway 从请求取得了完整的 W3C `traceparent`。需要保留实际传播的 Attempt parent span ID。仅 Turn 级 trace ID 无法区分重试。

```json
{
  "run_id": "run-1",
  "source_request_id": "gateway-request-42",
  "traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
  "protocol": "openai-chat",
  "complete": true,
  "text": "这是网关返回给用户的最终回答。"
}
```

若网关已持有 `trial_id`、`turn_id` 和从 1 起的整数 `attempt_no`，可同时提供这三项。每次重试独立投递。当两种身份同时提供时，两者应指向同一个 Attempt。来源请求 ID 与 Run ID、完整性标志始终必填。缺少可用关联身份的正文直接保留，在诊断中记为未匹配。已提供关联身份、请求事实尚待提交的样本会继续尝试匹配。 单个 Trace ID、正文相似度和响应时间均不用于推断所属 Attempt。

最终文本只包含可见回答。对于工具或非文本结果，显式设置 `reason: tool_call` 或 `reason: non_text`。正常结束的空文本使用 `text: ""`、`complete: true`。镜像缺失、传输中断、生成长度截断分别使用 `missing_text`、`interrupted`、`truncated` 并设置 `complete: false`。保留能够恢复的局部正文。上述样本均排除在自动判定分母之外。

## 投递 OpenAI Chat Completions SSE

`protocol: openai-chat-sse` 可接收有序的完整 SSE 文本字段 `sse`，或字段 `sse_chunks`。两个字段与最终回答的 `text` 互斥。分片数组保存该次转发的 UTF-8 文本，每项有从 0 起的 `seq`，允许乱序或相同副本重发。网关应进行增量 UTF-8 解码以处理跨字节流分片的多字节字符。以下记录只展示协议相关字段，投递时还需提供 Run 与来源身份。

```json
{
  "protocol": "openai-chat-sse",
  "complete": true,
  "sse_chunks": [
    {"seq": 1, "data": "data: [DONE]\n\n"},
    {"seq": 0, "data": "data: {\"choices\":[{\"index\":0,\"delta\":{\"content\":\"你好\"},\"finish_reason\":\"stop\"}]}\n\n"}
  ]
}
```

Saver 取第一个 choice 的可见 `delta.content`，检查 `finish_reason` 和 `[DONE]`，同时遵守网关报告的 `complete`。工具调用、推理字段和 usage 不进入评判文本。片段缺口或冲突只保留可恢复的连续前缀，标为 `stream_gap` 或 `malformed_stream`。Responses、Completions 或其他网关协议可使用上节的最终可见文本接口。

## 接纳、重投与空间

| HTTP | status | 网关处理 |
| --- | --- | --- |
| 200 | saved | 正文已发布，索引事务已提交 |
| 200 | duplicate | 近期同身份相同正文，完成本次投递 |
| 409 | conflict | 同身份响应副本冲突，记录诊断 |
| 409 | intake_stopped | 本轮已停止接纳 |
| 429 | capacity | 接收队列、正文大小、文件数、存储预算或索引预算受限，记录覆盖损失 |
| 400 / 401 / 411 / 415 | invalid / unauthorized / content_length_required / unsupported_encoding | 核对字段、凭据及请求格式 |
| 408 / 503 | read_timeout / storage_error | 记录旁路故障，按网关自身有界重试策略处理 |

| 可选参数 | 默认值 | 计量口径 |
| --- | ---: | --- |
| `gateway_grace_seconds` | 1 秒 | 正常收尾时给外部队列留出的投递时间，可设为 0 至 86,400 秒 |
| `max_bytes` | 1 GiB | 每 Run 正文、索引及回滚日志的空间预算。最小 512 KiB |
| `max_files` | 100,000 | 暂存、长期保留、待人工复核的正文文件总数 |
| `max_body_bytes` | 2 MiB | 一条可见正文 UTF-8 字节数 |
| `queue_bytes` | 32 MiB | 接收中及等待入库镜像的 HTTP 正文字节总数。单个 JSON 信封另有上限，为单条正文上限 × 8 + 64 KiB |
| `queue_records` | 32 | 同时读取或等待入库的镜像数 |
| `review_max_bytes` | 256 MiB | 人工复核区配额，包含在总空间预算内 |

正文存入 `<path>/<run_id>/.spool/bodies/<id>.txt`；复核路径为同层的 `review/<id>.txt`。UTF-8 正文和私有索引均由子进程写入。接纳按文件系统块取整计费，且为 SQLite 索引（总预算的八分之一，至少 128 KiB）、回滚日志和目录留出空间。达到容量上限优先保留已接纳的正文。复核区空间不足时，原位置保留正文及待移交状态。复核正文可通过同目录的 `index.sqlite` 按样本 ID、来源请求 ID 和 Attempt 关联，索引在进程退出后可只读打开。

已正式提交且启用删除的自动判定释放文件配额。旁路索引保留近期已删除样本的身份和摘要，空间紧张时按最老条目回收，因此释放的空间可以在长 Run 中持续使用。确实晚于本地去重窗口的重投可能再次调用 Judge；同一 Run 和身份产生相同条目 ID，正式结果使用身份、正文摘要和已有判定确认重复或标记冲突。文件删除只在收到正式 writer 的提交确认后执行。旁路的 `saved` 是累计接纳次数，正式已关联 Attempt 数按身份去重。运行诊断记录检查与提交前的最大积压条数 `peak_pending`、网关在途条数及信封字节峰值 `peak_queue_records` / `peak_queue_bytes`，以及按文件系统块计费的正文峰值 `peak_body_allocated_bytes`。实际磁盘峰值需在目标文件系统上同时测量索引、日志与目录开销。

重新打开同一 Run 的私有索引时，子进程清理未发布的临时文件，重试已确认的移交/删除，过期租约可重新领取。达到排空期限时保留待处理材料。对已经封存的 Run，人工复核记录应另存并关联正式身份。侧录的分配、缓冲及实际网关的转发延迟需要在目标部署验证。
