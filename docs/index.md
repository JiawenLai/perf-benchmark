# 文档总目录

## 开始使用

- [概览](/docs)
- [文档总目录](index.md)
- [项目目标与定位](site/product.md)
- [快速开始](site/quickstart.md)
- [本地与 Docker 部署](site/deployment.md)
- [使用手册](user-guide.md)
- [工作台文档](workbench.md)

## 理解核心

- [架构与扩展](site/architecture.md)
- [指标与测量](site/metrics.md)
  - [指标计算公式](site/metric-formulas.md)
  - [统计值计算公式](site/statistic-formulas.md)
  - [AISBench 与 AgentX 指标公式](site/metric-profiles.md)
- [Plugin 契约](plugin-runtime.md)
- [完整指标说明](serving-benchmark-metrics.md)

## 场景与配置

- [测试场景说明](site/scenarios.md)
- [完整配置与命令](site/recipes.md)
- [配置参考](site/configuration.md)
- [数据集与负载](site/workloads.md)

## 数据集

- [兼容数据集](/docs?page=datasets)
  - 简单问答与指令
    - 通用知识与指令
      - [openqa](datasets/openqa.md)
      - [ifeval](datasets/ifeval.md)
      - [arena_hard](datasets/arena_hard.md)
      - [wildbench](datasets/wildbench.md)
      - [mmlu_pro](datasets/mmlu_pro.md)
      - [global_mmlu](datasets/global_mmlu.md)
      - [belebele](datasets/belebele.md)
      - [aya](datasets/aya.md)
    - 数学与推理
      - [gsm8k](datasets/gsm8k.md)
      - [math_500](datasets/math_500.md)
      - [numinamath_cot](datasets/numinamath_cot.md)
      - [aimo_validation_aime](datasets/aimo_validation_aime.md)
      - [openr1_math](datasets/openr1_math.md)
      - [openthoughts](datasets/openthoughts.md)
      - [chinese_r1](datasets/chinese_r1.md)
    - 偏好数据
      - [helpsteer3](datasets/helpsteer3.md)
  - 多轮对话
    - 历史回复续接
      - [sharegpt](datasets/sharegpt.md)
  - Agent 与工具调用
    - 函数调用与工具定义
      - [bfcl](datasets/bfcl.md)
      - [toucan](datasets/toucan.md)
      - [nemotron_agentic](datasets/nemotron_agentic.md)
      - [toolace](datasets/toolace.md)
      - [hermes_fc](datasets/hermes_fc.md)
    - Agent 轨迹与回放
      - [agentx](datasets/agentx.md)
      - [agenttrove](datasets/agenttrove.md)
      - [terminalbench_traj](datasets/terminalbench_traj.md)
      - [tracelab](datasets/tracelab.md)
      - [mooncake_hf](datasets/mooncake_hf.md)
  - Coding
    - 仓库问题修复
      - [swebench_verified](datasets/swebench_verified.md)
    - 代码生成与指令
      - [livecodebench](datasets/livecodebench.md)
      - [instructcoder](datasets/instructcoder.md)
      - [mbpp](datasets/mbpp.md)
      - [bigcodebench](datasets/bigcodebench.md)
      - [ds1000](datasets/ds1000.md)
      - [opencode_instruct](datasets/opencode_instruct.md)
      - [codefeedback](datasets/codefeedback.md)
    - 代码推理与竞赛题
      - [cruxeval](datasets/cruxeval.md)
      - [codeforces](datasets/codeforces.md)
      - [opencodereasoning](datasets/opencodereasoning.md)
  - 检索与长上下文
    - 检索问答与长文档
      - [hotpot_qa](datasets/hotpot_qa.md)
      - [multihop_rag](datasets/multihop_rag.md)
      - [frames](datasets/frames.md)
      - [pubmedqa](datasets/pubmedqa.md)
      - [qasper](datasets/qasper.md)
      - [longbench_v1](datasets/longbench_v1.md)
      - [longbench_v2](datasets/longbench_v2.md)
      - [longalpaca](datasets/longalpaca.md)
    - 长输出
      - [longwriter](datasets/longwriter.md)
  - 生产工作负载
    - 请求时间线与匿名 Trace
      - [qwen-bailian](datasets/qwen-bailian.md)
      - [mooncake](datasets/mooncake.md)
      - [burstgpt](datasets/burstgpt.md)
      - [azure-2024](datasets/azure-2024.md)
      - [servegen](datasets/servegen.md)
  - 自有数据与通用格式
    - 对话、响应与 Token ID
      - [openai-messages](datasets/openai-messages.md)
      - [openai-responses](datasets/openai-responses.md)
      - [tokenize-prompt](datasets/tokenize-prompt.md)
    - 向量与重排
      - [embedding](datasets/embedding.md)
      - [rerank](datasets/rerank.md)
- [离线数据准备](offline-workloads.md)
- [生产 Trace 回放](production-traces.md)

## 观察与分析

- [可观测性指南](site/observation.md)
- [Observation 参考](observation.md)
- [请求分析](request-analysis.md)

## 参考资料

- [内容与来源](site/sources.md)
