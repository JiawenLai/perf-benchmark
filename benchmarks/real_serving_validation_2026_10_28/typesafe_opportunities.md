# TypeSafe：两个有界的离线判断机会

已阅读本地TypeSafe skill和当前官方文档索引、System One、Choice、预解析值选择及置信度说明。本轮只分析，未安装SDK、未调用模型、未向外部发送任何业务数据，也未改生产链路。下列边界来自本项目的测量责任，不是对TypeSafe普遍能力的限制。

现有normalize_clients.py中的normalize_guidellm/normalize_aiperf/normalize_vllm，已明确读取原生字段、单位、成功人口及窗口；sglang_native.py::normalize还核对原生completed与原请求事实，并将服务usage/本地模板/官方汇总分开。compare.py::assess_measurement确定性核对计数与缺失。已知版本不需要AI代替这些规则；真正有价值的是维护新报告版本时的语义选择，以及对失败证据的离线分诊。

## 1. 新工具报告的字段映射建议

新版本可能把latency、inter_token_latency或token总数放在不同结构里；字段名字相近并不说明测量端点、统计人口相同。让代码用现有JSON解析器列举候选JSON路径、原值、原生unit、schema/version与官方定义片段，然后用Choice选“哪个候选符合指定的E2E/TPOT/usage含义”，包括none。模型只选代码提供的candidate ID，不生成数值、JSON路径或代码。它可减少为新格式手写名字猜测和文本规则，但不能取代版本固定后的adapter。

概念输出由代码拼装，而非新增SDK接口：

```text
MappingProposal = {
  target_metric: supplied_by_code,
  candidate_id: one_of_supplied_ids_or_none,
  definition_evidence_id: one_of_supplied_document_spans_or_none,
  choice_probabilities: map[candidate_id, probability],
  confidence: float,
  disposition: human_review_required
}
```

人工确认后，只修改当前明确版本的确定性adapter并写行为测试；旧适配器过时则删除。未知schema继续拒绝或保留unavailable，不在线调用模型补映射，不保留旧字段fallback。单位转换、计数整数/非负校验、来源SHA、窗口、人口及公式仍由代码验证。选中了候选也不能证明官方说明真实对应该版本。

此形状沿用“代码先找候选、模型选其语义、代码复制原值”的成熟模式。[预解析值选择](https://docs.typesafe.ai/cookbooks/pre_parsed_value_extraction_cookbook)

## 2. 不可比较结果的证据分诊建议

assess_measurement已确定missing/failed/indeterminate，不能让AI重判PASS。后续人工需要理解“为什么不可比较”，例如SGLang原生输入汇总与服务usage不同，或两个工具都写ITL但分母不同。这里可把只读的原生报告引用、确定性检查结果、工具定义片段和相关变更说明作为state，让Choice选择下一步应审查的证据领域；不让模型直接断言根因或工具更快。

```text
ReviewSuggestion = {
  next_review: native_field_contract | population_window |
               tokenizer_template | protocol_capability | unknown,
  evidence_id: one_of_supplied_spans_or_none,
  choice_probabilities: map[review_area, probability],
  confidence: float,
  authoritative_measurement_status: unchanged_from_code
}
```

有明显缺文件、已知HTTP状态、计数不符的情况直接使用既有规则，不浪费模型判断。建议只对仍需阅读说明才能区分的案例展示“待人工核对”；不自动重跑、改服务、修数据或重写正式结果。候选证据没有覆盖问题时选择unknown；选出的证据ID不存在则由代码拒绝。

可使用本轮公开负载产生的裁剪fixtures评估：三种输入计数来源不能混称、事件ITL与TPOT不能混称、Chat冷缓存usage缺失不能借Responses的0替代、程序退出与原生测量完成不能混称。仅保留公开字段名、定义和已发布事实；实际接入前仍须单独确定允许发送的内容。

## 不确定性与验收

Choice返回封闭选项、概率分布和confidence；类型约束不保证判断真实，confidence反映选项分布集中程度，不能当成测量正确率或执行授权。[System One](https://docs.typesafe.ai/concepts/system-one)、[Choice](https://docs.typesafe.ai/primitives/choice)、[Confidence](https://docs.typesafe.ai/confidence)

先以人工标注的公开fixtures和单独留出的工具版本评估候选覆盖率、错误建议率、弃权率及人工阅读时间，再确定展示/分诊阈值。文档示例阈值不能直接作为本项目标准；高置信也不自动采纳字段映射。证据缺失、低置信或人工/模型意见不一致均进入人工审查，原确定性结果保持。尚未执行模型评测，因此没有准确率、成本或延迟改善结论。[置信度路由](https://docs.typesafe.ai/patterns/confidence-routing)

明确不引入：协议/SSE解析、raw clocks、token事实、数学公式、计数/状态/版本校验、ResultReader事实恢复、压测热路径或兼容fallback。最小起点是一个离线人工审查建议产物，复用已有解析器与正式导出边界，不增加Stage、Hook、生产依赖或通用配置层。
