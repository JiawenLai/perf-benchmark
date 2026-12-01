import { loadBundledSource } from "./articles";
import type { Dataset } from "./datasets";

const loader = ["pipeline", "loader", "settings"];
const normalization = ["pipeline", "normalization", "settings"];
const executor = ["pipeline", "executor", "settings"];

const presets = import.meta.glob<string>(
  "../../../../perf_benchmark/app/scenario_templates/*.yaml",
  { query: "?raw", import: "default", eager: true },
);

type Scenario = {
  name: string;
  filename: string;
  yaml: string;
  preset?: string;
};

export async function loadDatasetScenarios(
  id: string,
  dataset: Dataset,
): Promise<Scenario[]> {
  const { isMap, parseDocument, Scalar } = await import("yaml");
  const builtIn = Object.entries(presets).flatMap(([path, yaml]) => {
    const document = parseDocument(yaml);
    if (document.getIn(["pipeline", "normalization", "plugin"]) !== id)
      return [];
    const filename = path.slice(path.lastIndexOf("/") + 1);
    return [
      {
        filename,
        name: String(document.get("name")),
        preset: `preset:${filename.slice(0, -5)}`,
        yaml,
      },
    ];
  });
  if (builtIn.length) return builtIn;

  const source = await loadBundledSource(dataset.example);
  if (source === null) throw new Error(`缺少示例 ${dataset.example}`);
  const document = parseDocument(source);
  if (document.errors.length) throw document.errors[0];

  function field(
    path: readonly string[],
    key: string,
    hint: string,
    kind = "STR",
  ) {
    const settings = document.getIn(path, true);
    if (!isMap(settings)) throw new Error(`示例缺少 ${path.join(".")}`);
    const marker = new Scalar(`<| ${kind} |>`);
    marker.type = Scalar.QUOTE_DOUBLE;
    marker.comment = " " + hint;
    settings.set(key, marker);
  }

  const dataFile =
    document.getIn([...loader, "dataset"]) === "parquet"
      ? "data.parquet"
      : `${id}.jsonl`;
  field(loader, "data_files", `数据挂载目录内的文件，例如 ${dataFile}`);
  if (!dataset.prepareTrace) {
    field(
      normalization,
      "tokenizer_path",
      "数据已含所需 token 数时可留空；在离线目录选择与模型匹配的 Tokenizer",
      "STR?",
    );
  }
  if (document.hasIn([...normalization, "max_rows"])) {
    field(
      normalization,
      "max_rows",
      "读取的源行数上限，完整读取时填 split 行数",
      "INT",
    );
  }
  if (id === "mooncake_hf") {
    // The fixture filters on a synthetic column absent from upstream trajectories.
    document.deleteIn([...normalization, "filters"]);
  }
  document.deleteIn([...executor, "api_keys"]);
  field(executor, "base_url", "推理服务地址，例如 http://model-server:8000");
  field(executor, "model", "留空时从 /v1/models 获取", "STR?");
  field(executor, "api_key", "服务无需鉴权时留空", "STR?");
  const name = `${id} · ${dataset.prepareTrace ? "轨迹回放" : "数据集压测"}`;
  document.set("name", name);
  const seed = document.get("seed");
  field(
    [],
    "seed",
    "用于本工具的随机调度与抽样",
    Number.isSafeInteger(seed) ? `INT?=${seed}` : "INT?",
  );
  document.commentBefore = null;
  if (document.contents) document.contents.commentBefore = null;
  const settings = ["pipeline", "scheduler", "settings"];
  for (const [path, key, hint] of [
    [settings, "max_concurrency", "最大并发请求数，例如 4"],
    [settings, "max_active_sessions", "同时活跃的会话数，例如 4"],
    [[...settings, "stop"], "session_count", "本次测试会话数，例如 100"],
  ] as const) {
    if (document.hasIn([...path, key])) field(path, key, hint, "INT");
  }
  return [
    {
      name,
      filename: `dataset-${id}.yaml`,
      // Block formatting keeps the field hints on the declaration lines.
      yaml: document.toString({ collectionStyle: "block" }),
    },
  ];
}
