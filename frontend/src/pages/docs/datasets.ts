export type Dataset = {
  description: string;
  page: string;
  hf?: string;
  modelscope?: string;
  official?: string;
};

export const groups = [
  {
    id: "qa",
    title: "简单问答与指令",
    sections: [
      {
        id: "knowledge",
        title: "通用知识与指令",
        datasets: [
          "openqa",
          "ifeval",
          "arena_hard",
          "wildbench",
          "mmlu_pro",
          "global_mmlu",
          "belebele",
          "aya",
        ],
      },
      {
        id: "reasoning",
        title: "数学与推理",
        datasets: [
          "gsm8k",
          "math_500",
          "numinamath_cot",
          "aimo_validation_aime",
          "openr1_math",
          "openthoughts",
          "chinese_r1",
        ],
      },
      {
        id: "preference",
        title: "偏好数据",
        datasets: ["helpsteer3"],
      },
    ],
  },
  {
    id: "dialogue",
    title: "多轮对话",
    sections: [
      {
        id: "recorded",
        title: "历史回复续接",
        datasets: ["sharegpt"],
      },
    ],
  },
  {
    id: "agent",
    title: "Agent 与工具调用",
    sections: [
      {
        id: "tools",
        title: "函数调用与工具定义",
        datasets: [
          "bfcl",
          "toucan",
          "nemotron_agentic",
          "toolace",
          "hermes_fc",
        ],
      },
      {
        id: "trajectories",
        title: "Agent 轨迹与回放",
        datasets: [
          "agentx",
          "agenttrove",
          "terminalbench_traj",
          "tracelab",
          "mooncake_hf",
        ],
      },
    ],
  },
  {
    id: "coding",
    title: "Coding",
    sections: [
      {
        id: "repository",
        title: "仓库问题修复",
        datasets: ["swebench_verified"],
      },
      {
        id: "code-generation",
        title: "代码生成与指令",
        datasets: [
          "livecodebench",
          "instructcoder",
          "mbpp",
          "bigcodebench",
          "ds1000",
          "opencode_instruct",
          "codefeedback",
        ],
      },
      {
        id: "code-reasoning",
        title: "代码推理与竞赛题",
        datasets: ["cruxeval", "codeforces", "opencodereasoning"],
      },
    ],
  },
  {
    id: "retrieval",
    title: "检索与长上下文",
    sections: [
      {
        id: "rag",
        title: "检索问答与长文档",
        datasets: [
          "hotpot_qa",
          "multihop_rag",
          "frames",
          "pubmedqa",
          "qasper",
          "longbench_v1",
          "longbench_v2",
          "longalpaca",
        ],
      },
      {
        id: "long-output",
        title: "长输出",
        datasets: ["longwriter"],
      },
    ],
  },
  {
    id: "traces",
    title: "生产工作负载",
    sections: [
      {
        id: "timeline",
        title: "请求时间线与匿名 Trace",
        datasets: [
          "qwen-bailian",
          "mooncake",
          "burstgpt",
          "azure-2024",
          "servegen",
        ],
      },
    ],
  },
];

export const datasets: Record<string, Dataset> = {
  openqa: {
    description: "自备问答文件，使用 question 和 chatgpt_answers 字段",
    page: "docs/user-guide.md",
  },
  ifeval: {
    description: "instruction-following",
    hf: "google/IFEval",
    modelscope: "opencompass/ifeval",
    page: "docs/dataset-plugins.md#ifeval",
  },
  arena_hard: {
    description: "chat-hard",
    hf: "lmarena-ai/arena-hard-auto-v0.1",
    page: "docs/dataset-plugins.md#arena_hard",
  },
  wildbench: {
    description: "chat-wild",
    hf: "allenai/WildBench",
    page: "docs/dataset-plugins.md#wildbench",
  },
  mmlu_pro: {
    description: "knowledge-mcq",
    hf: "TIGER-Lab/MMLU-Pro",
    modelscope: "TIGER-Lab/MMLU-Pro",
    page: "docs/dataset-plugins.md#mmlu_pro",
  },
  global_mmlu: {
    description: "knowledge-mcq / 多语",
    hf: "CohereLabs/Global-MMLU",
    page: "docs/dataset-plugins.md#global_mmlu",
  },
  belebele: {
    description: "reading-mcq / 多语",
    hf: "facebook/belebele",
    page: "docs/dataset-plugins.md#belebele",
  },
  aya: {
    description: "multilingual open instruct",
    hf: "CohereForAI/aya_dataset",
    page: "docs/dataset-plugins.md#aya",
  },
  gsm8k: {
    description: "小学数学应用题与参考解答",
    hf: "openai/gsm8k",
    modelscope: "AI-ModelScope/gsm8k",
    page: "docs/user-guide.md",
  },
  math_500: {
    description: "math-hard",
    hf: "HuggingFaceH4/MATH-500",
    modelscope: "AI-ModelScope/MATH-500",
    page: "docs/dataset-plugins.md#math_500",
  },
  numinamath_cot: {
    description: "math-hard CoT",
    hf: "AI-MO/NuminaMath-CoT",
    page: "docs/dataset-plugins.md#numinamath_cot",
  },
  aimo_validation_aime: {
    description: "contest AIME",
    hf: "AI-MO/aimo-validation-aime",
    page: "docs/dataset-plugins.md#aimo_validation_aime",
  },
  openr1_math: {
    description: "verified R1 math",
    hf: "open-r1/OpenR1-Math-220k",
    modelscope: "open-r1/OpenR1-Math-220k",
    page: "docs/dataset-plugins.md#openr1_math",
  },
  openthoughts: {
    description: "multi-domain reasoning CoT",
    hf: "open-thoughts/OpenThoughts-114k",
    page: "docs/dataset-plugins.md#openthoughts",
  },
  chinese_r1: {
    description: "中文 R1 traces",
    hf: "Congliu/Chinese-DeepSeek-R1-Distill-data-110k",
    modelscope: "liucong/Chinese-DeepSeek-R1-Distill-data-110k",
    page: "docs/dataset-plugins.md#chinese_r1",
  },
  helpsteer3: {
    description: "preference / helpfulness",
    hf: "nvidia/HelpSteer3",
    page: "docs/dataset-plugins.md#helpsteer3",
  },
  sharegpt: {
    description: "多轮对话，使用原始 assistant 回复续接",
    hf: "Aeala/ShareGPT_Vicuna_unfiltered",
    page: "docs/user-guide.md",
  },
  bfcl: {
    description: "agent / tools",
    hf: "gorilla-llm/Berkeley-Function-Calling-Leaderboard",
    page: "docs/dataset-plugins.md#bfcl",
  },
  toucan: {
    description: "agent / MCP 多工具",
    hf: "Agent-Ark/Toucan-1.5M",
    page: "docs/dataset-plugins.md#toucan",
  },
  nemotron_agentic: {
    description: "agent / 多轮 tool-use",
    hf: "nvidia/Nemotron-Agentic-v1",
    page: "docs/dataset-plugins.md#nemotron_agentic",
  },
  toolace: {
    description: "agent / tool-use",
    hf: "Team-ACE/ToolACE",
    page: "docs/dataset-plugins.md#toolace",
  },
  hermes_fc: {
    description: "agent / tools",
    hf: "NousResearch/hermes-function-calling-v1",
    page: "docs/dataset-plugins.md#hermes_fc",
  },
  agentx: {
    description: "匿名 Claude Code 会话，包含主代理和子代理",
    hf: "semianalysisai/cc-traces-weka-062126-256k",
    official: "https://inferencex.semianalysis.com/datasets",
    page: "docs/production-traces.md#agentx-正文与-chat-快照",
  },
  agenttrove: {
    description: "agent traces at scale",
    hf: "open-thoughts/AgentTrove",
    modelscope: "open-thoughts/AgentTrove",
    page: "docs/dataset-plugins.md#agenttrove",
  },
  terminalbench_traj: {
    description: "agent / terminal 轨迹",
    hf: "yoonholee/terminalbench-trajectories",
    page: "docs/dataset-plugins.md#terminalbench_traj",
  },
  tracelab: {
    description: "agent / 长度与时间线近似回放",
    official: "https://github.com/uw-syfi/TraceLab",
    page: "docs/dataset-plugins.md#tracelab",
  },
  mooncake_hf: {
    description: "在每个 assistant 步骤前重放聊天前缀",
    hf: "trace-commons/agent-traces",
    page: "docs/production-traces.md#hf-mooncake-轨迹",
  },
  swebench_verified: {
    description: "agent / aicoding",
    hf: "SWE-bench/SWE-bench_Verified",
    modelscope: "AI-ModelScope/SWE-bench_Verified",
    page: "docs/dataset-plugins.md#swebench_verified",
  },
  livecodebench: {
    description: "coding",
    hf: "livecodebench/code_generation_lite",
    modelscope: "evalscope/livecodebench_code_generation_lite_parquet",
    page: "docs/dataset-plugins.md#livecodebench",
  },
  instructcoder: {
    description: "aicoding / 投机解码",
    hf: "likaixin/InstructCoder",
    page: "docs/dataset-plugins.md#instructcoder",
  },
  mbpp: {
    description: "coding-synth",
    hf: "google-research-datasets/mbpp",
    modelscope: "google-research-datasets/mbpp",
    page: "docs/dataset-plugins.md#mbpp",
  },
  bigcodebench: {
    description: "coding-lib",
    hf: "bigcode/bigcodebench",
    modelscope: "evalscope/bigcodebench",
    page: "docs/dataset-plugins.md#bigcodebench",
  },
  ds1000: {
    description: "coding / 数据科学库",
    hf: "xlangai/DS-1000",
    page: "docs/dataset-plugins.md#ds1000",
  },
  opencode_instruct: {
    description: "coding-instruct at scale",
    hf: "nvidia/OpenCodeInstruct",
    modelscope: "nv-community/OpenCodeInstruct",
    page: "docs/dataset-plugins.md#opencode_instruct",
  },
  codefeedback: {
    description: "coding-instruct mid scale",
    hf: "m-a-p/CodeFeedback-Filtered-Instruction",
    modelscope: "m-a-p/CodeFeedback-Filtered-Instruction",
    page: "docs/dataset-plugins.md#codefeedback",
  },
  cruxeval: {
    description: "code reasoning",
    hf: "cruxeval-org/cruxeval",
    page: "docs/dataset-plugins.md#cruxeval",
  },
  codeforces: {
    description: "contest statements",
    hf: "open-r1/codeforces",
    page: "docs/dataset-plugins.md#codeforces",
  },
  opencodereasoning: {
    description: "competitive-coding reasoning",
    hf: "nvidia/OpenCodeReasoning",
    modelscope: "nv-community/OpenCodeReasoning",
    page: "docs/dataset-plugins.md#opencodereasoning",
  },
  hotpot_qa: {
    description: "rag-multihop",
    hf: "hotpotqa/hotpot_qa",
    page: "docs/dataset-plugins.md#hotpot_qa",
  },
  multihop_rag: {
    description: "rag / 新闻跨文档",
    hf: "yixuantt/MultiHopRAG",
    page: "docs/dataset-plugins.md#multihop_rag",
  },
  frames: {
    description: "rag-multihop / factuality",
    hf: "google/frames-benchmark",
    page: "docs/dataset-plugins.md#frames",
  },
  pubmedqa: {
    description: "biomedical grounded QA / light RAG",
    hf: "qiaojin/PubMedQA",
    page: "docs/dataset-plugins.md#pubmedqa",
  },
  qasper: {
    description: "long-document paper QA",
    hf: "allenai/qasper",
    modelscope: "allenai/qasper",
    page: "docs/dataset-plugins.md#qasper",
  },
  longbench_v1: {
    description: "长文本理解与问答",
    hf: "THUDM/LongBench",
    page: "docs/user-guide.md",
  },
  longbench_v2: {
    description: "rag / long-context",
    hf: "THUDM/LongBench-v2",
    modelscope: "ZhipuAI/LongBench-v2",
    page: "docs/dataset-plugins.md#longbench_v2",
  },
  longalpaca: {
    description: "长上下文指令与问答",
    hf: "Yukang/LongAlpaca-12k",
    page: "docs/user-guide.md",
  },
  longwriter: {
    description: "long-output SFT",
    hf: "zai-org/LongWriter-6k",
    page: "docs/dataset-plugins.md#longwriter",
  },
  "qwen-bailian": {
    description: "Qwen 百炼匿名使用轨迹",
    official: "https://github.com/alibaba-edu/qwen-bailian-usagetraces-anon",
    page: "docs/production-traces.md",
  },
  mooncake: {
    description: "FAST ’25 请求轨迹（对话、工具代理、合成）",
    official:
      "https://github.com/kvcache-ai/Mooncake/tree/7faef38bc5e62460d7a6ece2711864c45c18043c/FAST25-release/traces",
    page: "docs/production-traces.md",
  },
  burstgpt: {
    description: "到达时间与请求长度分布",
    official: "https://github.com/HPMLL/BurstGPT/releases/tag/v2.0",
    page: "docs/production-traces.md",
  },
  "azure-2024": {
    description: "Azure 一周对话与代码轨迹",
    official:
      "https://github.com/Azure/AzurePublicDataset/blob/207bed67dd10090b28ad4f745b2cfd41a11aace4/AzureLLMInferenceDataset2024.md",
    page: "docs/production-traces.md",
  },
  servegen: {
    description: "服务负载生成参数与匿名会话",
    official:
      "https://github.com/alibaba/ServeGen/tree/d70c8b2d5bc45f4b60a146fbc43dc5523f871c8b/data",
    page: "docs/production-traces.md",
  },
};
