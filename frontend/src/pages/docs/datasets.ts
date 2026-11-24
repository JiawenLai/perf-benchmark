export const datasetCatalogUrl = "./docs?page=datasets";
export const datasetUrl = (id: string) =>
  `./docs?dataset=${encodeURIComponent(id)}`;
export const datasetArticlePath = (id: string) => `docs/datasets/${id}.md`;
export const datasetArticleId = (path: string) =>
  /^docs\/datasets\/([\w-]+)\.md$/.exec(path)?.[1];

export type Dataset = {
  description: string;
  example: string;
  prepareTrace?: true;
  hf?: string;
  modelscope?: string;
  official?: string;
  readme?: string;
};

export const datasets: Record<string, Dataset> = {
  openqa: {
    description: "自备问答文件，使用 question 和 chatgpt_answers 字段",
    example: "examples/openqa-sample.yaml",
  },
  ifeval: {
    description: "instruction-following",
    example: "examples/ifeval.yaml",
    hf: "google/IFEval",
    modelscope: "opencompass/ifeval",
  },
  arena_hard: {
    description: "chat-hard",
    example: "examples/arena-hard.yaml",
    hf: "lmarena-ai/arena-hard-auto-v0.1",
    modelscope: "lmarena-ai/arena-hard-auto-v0.1",
  },
  wildbench: {
    description: "chat-wild",
    example: "examples/wildbench.yaml",
    hf: "allenai/WildBench",
    modelscope: "allenai/WildBench",
  },
  mmlu_pro: {
    description: "knowledge-mcq",
    example: "examples/mmlu-pro.yaml",
    hf: "TIGER-Lab/MMLU-Pro",
    modelscope: "TIGER-Lab/MMLU-Pro",
  },
  global_mmlu: {
    description: "knowledge-mcq / 多语",
    example: "examples/global-mmlu.yaml",
    hf: "CohereLabs/Global-MMLU",
    modelscope: "CohereLabs/Global-MMLU",
  },
  belebele: {
    description: "reading-mcq / 多语",
    example: "examples/belebele.yaml",
    hf: "facebook/belebele",
    modelscope: "facebook/belebele",
  },
  aya: {
    description: "multilingual open instruct",
    example: "examples/aya.yaml",
    hf: "CohereForAI/aya_dataset",
    modelscope: "CohereForAI/aya_dataset",
  },
  gsm8k: {
    description: "小学数学应用题与参考解答",
    example: "examples/gsm8k-sample.yaml",
    hf: "openai/gsm8k",
    modelscope: "AI-ModelScope/gsm8k",
  },
  math_500: {
    description: "math-hard",
    example: "examples/math-500.yaml",
    hf: "HuggingFaceH4/MATH-500",
    modelscope: "AI-ModelScope/MATH-500",
  },
  numinamath_cot: {
    description: "math-hard CoT",
    example: "examples/numinamath-cot.yaml",
    hf: "AI-MO/NuminaMath-CoT",
    modelscope: "AI-MO/NuminaMath-CoT",
  },
  aimo_validation_aime: {
    description: "contest AIME",
    example: "examples/aimo_validation_aime.yaml",
    hf: "AI-MO/aimo-validation-aime",
    modelscope: "AI-MO/aimo-validation-aime",
  },
  openr1_math: {
    description: "verified R1 math",
    example: "examples/openr1_math.yaml",
    hf: "open-r1/OpenR1-Math-220k",
    modelscope: "open-r1/OpenR1-Math-220k",
  },
  openthoughts: {
    description: "multi-domain reasoning CoT",
    example: "examples/openthoughts.yaml",
    hf: "open-thoughts/OpenThoughts-114k",
    modelscope: "open-thoughts/OpenThoughts-114k",
  },
  chinese_r1: {
    description: "中文 R1 traces",
    example: "examples/chinese_r1.yaml",
    hf: "Congliu/Chinese-DeepSeek-R1-Distill-data-110k",
    modelscope: "liucong/Chinese-DeepSeek-R1-Distill-data-110k",
  },
  helpsteer3: {
    description: "preference / helpfulness",
    example: "examples/helpsteer3.yaml",
    hf: "nvidia/HelpSteer3",
    modelscope: "AI-ModelScope/HelpSteer3",
  },
  sharegpt: {
    description: "多轮对话，使用原始 assistant 回复续接",
    example: "examples/sharegpt-sample.yaml",
    hf: "Aeala/ShareGPT_Vicuna_unfiltered",
  },
  bfcl: {
    description: "agent / tools",
    example: "examples/bfcl-simple.yaml",
    hf: "gorilla-llm/Berkeley-Function-Calling-Leaderboard",
  },
  toucan: {
    description: "agent / MCP 多工具",
    example: "examples/toucan.yaml",
    hf: "Agent-Ark/Toucan-1.5M",
  },
  nemotron_agentic: {
    description: "agent / 多轮 tool-use",
    example: "examples/nemotron-agentic.yaml",
    hf: "nvidia/Nemotron-Agentic-v1",
  },
  toolace: {
    description: "agent / tool-use",
    example: "examples/toolace.yaml",
    hf: "Team-ACE/ToolACE",
  },
  hermes_fc: {
    description: "agent / tools",
    example: "examples/hermes-fc.yaml",
    hf: "NousResearch/hermes-function-calling-v1",
    modelscope: "NousResearch/hermes-function-calling-v1",
  },
  agentx: {
    description: "匿名 Claude Code 会话，包含主代理和子代理",
    example: "examples/agentx-replay.yaml",
    prepareTrace: true,
    hf: "semianalysisai/cc-traces-weka-062126-256k",
    official: "https://inferencex.semianalysis.com/datasets",
  },
  agenttrove: {
    description: "agent traces at scale",
    example: "examples/agenttrove.yaml",
    hf: "open-thoughts/AgentTrove",
    modelscope: "open-thoughts/AgentTrove",
  },
  terminalbench_traj: {
    description: "agent / terminal 轨迹",
    example: "examples/terminalbench-traj.yaml",
    hf: "yoonholee/terminalbench-trajectories",
  },
  tracelab: {
    description: "agent / 长度与时间线近似回放",
    example: "examples/tracelab.yaml",
    official: "https://github.com/uw-syfi/TraceLab",
    readme:
      "https://raw.githubusercontent.com/uw-syfi/TraceLab/v0.0.2/README.md",
  },
  mooncake_hf: {
    description: "在每个 assistant 步骤前重放聊天前缀",
    example: "examples/mooncake-hf-trajectory.yaml",
    hf: "trace-commons/agent-traces",
  },
  swebench_verified: {
    description: "agent / aicoding",
    example: "examples/swebench-verified.yaml",
    hf: "SWE-bench/SWE-bench_Verified",
    modelscope: "AI-ModelScope/SWE-bench_Verified",
  },
  livecodebench: {
    description: "coding",
    example: "examples/livecodebench.yaml",
    hf: "livecodebench/code_generation_lite",
    modelscope: "evalscope/livecodebench_code_generation_lite_parquet",
  },
  instructcoder: {
    description: "aicoding / 投机解码",
    example: "examples/instructcoder.yaml",
    hf: "likaixin/InstructCoder",
  },
  mbpp: {
    description: "coding-synth",
    example: "examples/mbpp.yaml",
    hf: "google-research-datasets/mbpp",
    modelscope: "google-research-datasets/mbpp",
  },
  bigcodebench: {
    description: "coding-lib",
    example: "examples/bigcodebench.yaml",
    hf: "bigcode/bigcodebench",
    modelscope: "evalscope/bigcodebench",
  },
  ds1000: {
    description: "coding / 数据科学库",
    example: "examples/ds1000.yaml",
    hf: "xlangai/DS-1000",
    modelscope: "xlangai/DS-1000",
  },
  opencode_instruct: {
    description: "coding-instruct at scale",
    example: "examples/opencode_instruct.yaml",
    hf: "nvidia/OpenCodeInstruct",
    modelscope: "nv-community/OpenCodeInstruct",
  },
  codefeedback: {
    description: "coding-instruct mid scale",
    example: "examples/codefeedback.yaml",
    hf: "m-a-p/CodeFeedback-Filtered-Instruction",
    modelscope: "m-a-p/CodeFeedback-Filtered-Instruction",
  },
  cruxeval: {
    description: "code reasoning",
    example: "examples/cruxeval.yaml",
    hf: "cruxeval-org/cruxeval",
  },
  codeforces: {
    description: "contest statements",
    example: "examples/codeforces.yaml",
    hf: "open-r1/codeforces",
    modelscope: "open-r1/codeforces",
  },
  opencodereasoning: {
    description: "competitive-coding reasoning",
    example: "examples/opencodereasoning.yaml",
    hf: "nvidia/OpenCodeReasoning",
    modelscope: "nv-community/OpenCodeReasoning",
  },
  hotpot_qa: {
    description: "rag-multihop",
    example: "examples/hotpot-qa.yaml",
    hf: "hotpotqa/hotpot_qa",
  },
  multihop_rag: {
    description: "rag / 新闻跨文档",
    example: "examples/multihop-rag.yaml",
    hf: "yixuantt/MultiHopRAG",
  },
  frames: {
    description: "rag-multihop / factuality",
    example: "examples/frames.yaml",
    hf: "google/frames-benchmark",
    modelscope: "google/frames-benchmark",
  },
  pubmedqa: {
    description: "biomedical grounded QA / light RAG",
    example: "examples/pubmedqa.yaml",
    hf: "qiaojin/PubMedQA",
  },
  qasper: {
    description: "long-document paper QA",
    example: "examples/qasper.yaml",
    hf: "allenai/qasper",
    modelscope: "allenai/qasper",
  },
  longbench_v1: {
    description: "长文本理解与问答",
    example: "examples/longbench-v1-sample.yaml",
    hf: "THUDM/LongBench",
  },
  longbench_v2: {
    description: "rag / long-context",
    example: "examples/longbench-v2.yaml",
    hf: "THUDM/LongBench-v2",
    modelscope: "ZhipuAI/LongBench-v2",
  },
  longalpaca: {
    description: "长上下文指令与问答",
    example: "examples/longalpaca-sample.yaml",
    hf: "Yukang/LongAlpaca-12k",
    modelscope: "AI-ModelScope/LongAlpaca-12k",
  },
  longwriter: {
    description: "long-output SFT",
    example: "examples/longwriter.yaml",
    hf: "zai-org/LongWriter-6k",
    modelscope: "AI-ModelScope/LongWriter-6k",
  },
  "qwen-bailian": {
    description: "Qwen 百炼匿名使用轨迹",
    example: "examples/trace-timeline.yaml",
    prepareTrace: true,
    official: "https://github.com/alibaba-edu/qwen-bailian-usagetraces-anon",
    readme:
      "https://raw.githubusercontent.com/alibaba-edu/qwen-bailian-usagetraces-anon/5f7439c51ec248a0c585f7d90a41a6f57773b912/README.md",
  },
  mooncake: {
    description: "FAST ’25 请求轨迹（对话、工具代理、合成）",
    example: "examples/trace-mooncake.yaml",
    prepareTrace: true,
    official:
      "https://github.com/kvcache-ai/Mooncake/tree/7faef38bc5e62460d7a6ece2711864c45c18043c/FAST25-release/traces",
    readme:
      "https://raw.githubusercontent.com/kvcache-ai/Mooncake/7faef38bc5e62460d7a6ece2711864c45c18043c/FAST25-release/README.md",
  },
  burstgpt: {
    description: "到达时间与请求长度分布",
    example: "examples/trace-burstgpt.yaml",
    prepareTrace: true,
    official: "https://github.com/HPMLL/BurstGPT/releases/tag/v2.0",
    readme: "https://raw.githubusercontent.com/HPMLL/BurstGPT/v2.0/README.md",
  },
  "azure-2024": {
    description: "Azure 一周对话与代码轨迹",
    example: "examples/trace-azure-2024.yaml",
    prepareTrace: true,
    official:
      "https://github.com/Azure/AzurePublicDataset/blob/207bed67dd10090b28ad4f745b2cfd41a11aace4/AzureLLMInferenceDataset2024.md",
    readme:
      "https://raw.githubusercontent.com/Azure/AzurePublicDataset/207bed67dd10090b28ad4f745b2cfd41a11aace4/AzureLLMInferenceDataset2024.md",
  },
  servegen: {
    description: "服务负载生成参数与匿名会话",
    example: "examples/trace-servegen.yaml",
    prepareTrace: true,
    official:
      "https://github.com/alibaba/ServeGen/tree/d70c8b2d5bc45f4b60a146fbc43dc5523f871c8b/data",
    readme:
      "https://raw.githubusercontent.com/alibaba/ServeGen/d70c8b2d5bc45f4b60a146fbc43dc5523f871c8b/README.md",
  },
  "openai-messages": {
    description: "自备 OpenAI Chat messages 请求记录",
    example: "examples/swe-openai-messages.yaml",
  },
  "openai-responses": {
    description: "自备 OpenAI Responses input 与工具记录",
    example: "examples/openai-responses.yaml",
  },
  "tokenize-prompt": {
    description: "自备或离线生成的精确 Token ID 序列",
    example: "examples/corpus/run-tokenize-prompt.yaml",
  },
  embedding: {
    description: "自备向量化文本或文本列表",
    example: "examples/openai-embeddings.yaml",
  },
  rerank: {
    description: "自备 query 和 documents 重排输入",
    example: "examples/rerank.yaml",
  },
};
