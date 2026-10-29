export type DemoMetric = "throughput" | "ttft" | "e2e";
export type DemoScenario = "steady" | "ramp" | "burst";

export const metrics: Record<
  DemoMetric,
  { label: string; unit: string; description: string }
> = {
  throughput: {
    label: "吞吐量",
    unit: "req/s",
    description: "每秒完成的示例请求数",
  },
  ttft: {
    label: "首字延迟",
    unit: "ms",
    description: "从发送请求到首个文本输出的示例时长",
  },
  e2e: {
    label: "端到端延迟",
    unit: "ms",
    description: "一次示例请求从发送到完成的时长",
  },
};

export const scenarios: Record<DemoScenario, string> = {
  steady: "稳定负载",
  ramp: "逐步爬坡",
  burst: "突发请求",
};

// Deliberately synthetic. This preview never reads or creates formal Run results.
export function demoSample(index: number, scenario: DemoScenario) {
  const wave = Math.sin(index * 0.72) * 1.7 + Math.cos(index * 0.31) * 1.1;
  const load =
    scenario === "ramp"
      ? (index % 40) / 40
      : scenario === "burst" && index % 30 > 19
        ? 1.5
        : 0.35;
  return {
    second: index * 2,
    throughput: Math.round((19 + load * 10 + wave) * 10) / 10,
    ttft: Math.round(112 + load * 68 + wave * 7),
    e2e: Math.round(682 + load * 192 + wave * 19),
    concurrency: Math.round(12 + load * 16),
  };
}

export function demoWindow(tick: number, scenario: DemoScenario) {
  return Array.from({ length: 30 }, (_, offset) =>
    demoSample(tick + offset, scenario),
  );
}
