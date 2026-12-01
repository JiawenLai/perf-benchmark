const storageKey = "perf-benchmark.monitor-targets.v1";

export const monitorLabels: Record<string, string> = {
  "/observation/targets/engines": "推理引擎 Metrics 地址",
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
    validServiceUrl(value) &&
    new URL(value).port !== "0"
  );
}

function normalizeTargets(raw: string, field: string) {
  const urls = raw
    .split(/[\n,]/)
    .map((item) => item.trim())
    .filter(Boolean);
  if (raw.includes("，") || !urls.every(validMonitorUrl))
    throw new Error(
      `${monitorLabels[field]}请填写完整的 HTTP(S) 地址，每行一个，不含凭据、查询参数或片段。`,
    );
  return [...new Set(urls)].join("\n");
}

export function readMonitorTargets(): Record<string, string> {
  try {
    const stored = JSON.parse(localStorage.getItem(storageKey) ?? "{}");
    return Object.fromEntries(
      Object.keys(monitorLabels).map((field) => [
        field,
        normalizeTargets(
          typeof stored?.[field] === "string" ? stored[field] : "",
          field,
        ),
      ]),
    );
  } catch {
    return {};
  }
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
