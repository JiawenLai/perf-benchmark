import credentialPatterns from "../../perf_benchmark/app/credential_patterns.json";

const storageKey = "perf-benchmark.monitor-targets.v1";
// Python's \b treats all Unicode letters and numbers as word characters.
const word = String.raw`[\p{L}\p{N}_]`;
const boundary = `(?:(?<=${word})(?!${word})|(?<!${word})(?=${word}))`;
const credential = new RegExp(
  credentialPatterns.join("|").replaceAll("\\b", boundary),
  "iu",
);

export const engineMetricsField = "/observation/targets/engines";
export const engineMetricsHint =
  "每行一个地址。可填写推理引擎、宿主机 node_exporter 和按 worker 分组的 process-exporter。";

export const monitorLabels: Record<string, string> = {
  [engineMetricsField]: "推理引擎 Metrics 地址",
  "/observation/targets/gpu": "GPU/NPU Exporter 地址",
};

export function validServiceUrl(raw: string) {
  try {
    const url = new URL(raw);
    return (
      /^https?:\/\//i.test(raw) &&
      !/[?#\s\\]/.test(raw) &&
      !url.username &&
      !url.password
    );
  } catch {
    return false;
  }
}

export function validMonitorUrl(value: string) {
  const authority = /^https?:\/\/([^/]+)/i.exec(value)?.[1];
  return (
    !!authority &&
    !authority.includes("@") &&
    !authority.endsWith(":") &&
    !/[\x00-\x1f\x7f\u0085，]/.test(value) &&
    // Python's case-insensitive ASCII ranges also match dotted and dotless I.
    !credential.test(value.replace(/[İı]/g, "i")) &&
    validServiceUrl(value) &&
    new URL(value).port !== "0"
  );
}

function splitTargets(raw: string) {
  return raw
    .split(/[\n,]/)
    .map((item) => item.trim())
    .filter(Boolean);
}

function normalizeTargets(raw: string, field: string) {
  const urls = splitTargets(raw);
  if (!urls.every(validMonitorUrl))
    throw new Error(
      `${monitorLabels[field]}请填写完整的 HTTP(S) 地址，每行一个，不含凭据、查询参数或片段。`,
    );
  return [...new Set(urls)].join("\n");
}

export function readMonitorPreferences() {
  const targets: Record<string, string> = {};
  let raw: string | null;
  try {
    raw = localStorage.getItem(storageKey);
  } catch {
    return { targets, needsReview: false };
  }
  if (raw === null) return { targets, needsReview: false };

  let discarded = false;
  let needsReview = false;
  try {
    const stored = JSON.parse(raw);
    needsReview = stored.needsReview === true;
    for (const field of Object.keys(monitorLabels)) {
      if (stored[field] === undefined) continue;
      if (typeof stored[field] !== "string") {
        discarded = true;
        continue;
      }
      const urls = splitTargets(stored[field]);
      const safe = urls.filter(validMonitorUrl);
      if (urls.length !== safe.length) discarded = true;
      targets[field] = [...new Set(safe)].join("\n");
    }
  } catch {
    discarded = true;
  }
  if (discarded) {
    try {
      localStorage.setItem(
        storageKey,
        JSON.stringify({ ...targets, needsReview: true }),
      );
    } catch {
      // Autofill still uses only the validated addresses if storage is read-only.
    }
  }
  return { targets, needsReview: discarded || needsReview };
}

export function readMonitorTargets() {
  return readMonitorPreferences().targets;
}

export function saveMonitorTargets(targets: Record<string, string>) {
  const normalized = Object.fromEntries(
    Object.keys(monitorLabels).map((field) => [
      field,
      normalizeTargets(targets[field] ?? "", field),
    ]),
  );
  try {
    if (Object.values(normalized).some(Boolean))
      localStorage.setItem(storageKey, JSON.stringify(normalized));
    else localStorage.removeItem(storageKey);
  } catch {
    throw new Error("浏览器未能保存监控配置，请检查站点存储权限。");
  }
  return normalized;
}
