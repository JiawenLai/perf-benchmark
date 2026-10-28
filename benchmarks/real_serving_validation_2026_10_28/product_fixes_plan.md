# 两项测量修复与验证

root 释放冻结窗口后，已完成两项最小纵向修复及红→绿验证。原 SGLang 56 组比较、失败事实与外部协议探针均保留原结果，不用新合同覆盖。完整结果在 .scratch/real-serving-2026-10-28/product-fix-validation.json。

## 平均 token 数

标准 Metrics 的 request-start 成功 cohort 为空时，两项 mean 返回 None、unavailable/no_samples、source=None。非空成功 cohort 缺 usage 保持 usage_not_reported；明确报告零的真实成功 usage 仍 available0。成功完成 cohort 的 token 总和、工作量吞吐等空和保持零；失败 Attempt/Turn 已观察 usage 和原始时钟保持。

归属为 distribution_calculations.py 的 _add_token_scalars，不改 _usage_totals 的空和定义。tests/metrics/test_token_means.py 覆盖全失败缺 usage、全失败已观测 usage、混合成功/失败、成功 usage 缺失及成功明确为零；目标红2失败/6通过，修复后8通过。

## Responses 语义终态

finish_reason 保留原生 status。只在 status=incomplete、incomplete_details.reason=max_output_tokens、error 字段明确为 null 时接受预算终态为成功。error 非 null 或 status=failed 为 ResponseFailed/service；其他 incomplete 为 ResponseIncomplete/service，均不可重试。缺终态 EOF 仍为 IncompleteResponse/protocol；事件/status 矛盾仍 ProtocolError。非文本 output_kind 与计时契约不改，不能因此产生文本 TPOT。

RequestMeasurements 增加三个标量：incomplete_reason 可空字符串、response_error 可空布尔（未报告/明确 null/非 null）、response_error_code 可空字符串。原因是受限协议枚举；错误只读取结构化 code，接受不超过128字节的 ASCII 字母数字及下划线、连字符、点、冒号，不保存 message、正文或完整错误对象。新增字段经 Rust Content/Outcome/NativeResult、Python RequestMeasurements、冻结 TurnFact 传递，Saver 使用现有 extension_json 和 ResultReader，不加物理列、旁路事实或兼容层。

回归已进入 owning tests/executor/test_responses_reasoning_smoke.py 与 Responses Rust tests/protocol.rs：显式预算成功、content_filter/未知原因/缺原因严格、缺 error 不猜 null、非 null error 保持失败、failed/null 保持失败、completed 现有合法状态、结构化错误安全与 usage 保留。tests/saver/test_responses_terminal_facts.py 的4场景验证 MetricsRuntime→SQLite→封存 Parquet，旧 v12 合同立即拒绝也已覆盖。准备期的重复测试片段已删除。

## 合同与留档

以 schema.py 为唯一 owner，物理 artifact schema 保持22，measurement contract 与 standard formula version 统一为 standard-window-v13。旧 v12 文件立即拒绝；不加 migration 或 fallback。同步 architecture/plugin-runtime/storage 文档与测试中当前版本值，明确预算终态进入成功人口，影响成功率、成功 cohort 均值及吞吐人口；原始 usage、状态和时钟不重写。

实施前复制指定旧正式 JSON exports，记录源 JSON、相关生产源码和旧扩展的 SHA256；原 SQLite/Parquet 不改。新真实补验写独立目录。

## 已完成验证

1. Responses 目标红13失败，预算终态原错误为 IncompleteResponse；修复后 owning smoke16通过。Metrics完整181通过。另有一次最初fixture缺session_id的无效红，单独保存且不作为目标证据。
2. 已重建 Python3.12 原生扩展，NativeResult 明确20字段，无旧 ABI wrapper。artifact22、measurement v13；464份生产/测试源码 SHA 冻结核对未变化，四份旧正式 JSON exports SHA 未变化。
3. uv lock --check 通过；最终全量2954通过、50跳过、2取消选择，无warning。executor语句/分支综合95.42%，原 coverage.ini 未改、未新增排除。曾因测试空行/等价Rust断言修改按严格冻结要求中断一轮，旧mean源先于该轮启动，不是功能回归；仅下一轮冻结结果计最终验收。
4. Cargo debug/release 各70测试通过，fmt及clippy -D warnings通过。原clippy11个旧测试写法警告保留原日志，只作等价 contains_key 清理。core12211行、vs HEAD +22，超出11000软限制；按现合同提示，不阻断。
5. 唯一真实 Responses 补验 run-ad11394042b4 通过：HTTP200、原生incomplete、原因max_output_tokens、error明确null、usage75/30/105、cached0；Attempt/Turn成功，output_kind=non_text、TPOT仍unavailable/non_text_output。源旧结果未改。
6. 独立Chat缓存6Run/12Trial/48请求均成功；none有2048正命中，同cycle salt后续2048、prefix2112。但冷请求缓存usage缺失，六场景均indeterminate，缺失不补0。另一次明确独立的Responses48请求均成功且缓存usage完整：none正命中，跨cycle salt/prefix均明确0，同cycle后续复用且跨Trial首请求重新0。两协议结果分开展示，见cache_sglang_results.md；这是缓存效果/覆盖验证，不是性能排名。
7. 既有SGLang真实E2E gate唯一一次通过，health200后1warmup+1正式请求，1 passed/4.62s；正式结果独立保存，不把它作为缓存生效证据。
