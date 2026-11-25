export type PresetParameters = Record<
  string,
  string | string[] | number | number[] | boolean
>;
export type PresetFieldsSchema = Record<
  string,
  {
    kind: "STR" | "STR[]" | "INT" | "FLOAT" | "INT[]" | "BOOL";
    hint: string;
    required: boolean;
    concurrency?: string | number[];
    minimumFrom?: string | number[] | number;
  }
>;

const labels: Record<string, string> = {
  base_url: "服务地址",
  model: "模型名称",
  api_key: "API Key",
  data_files: "数据集路径",
  tokenizer_path: "Tokenizer 目录",
  max_concurrency: "请求并发数",
  max_active_sessions: "活跃会话上限",
  request_rate: "每秒请求数",
  session_rate: "每秒会话数",
  values: "并发档位",
  min: "最低并发",
  max: "最高并发",
  session_count: "每个并发档位测试的数据条数",
  "/generate_dataset/model/path": "Tokenizer 目录",
  sessions: "生成对话条数",
  input: "每条输入 token 数",
  output_tokens: "每条输出 token 数",
  shared_prefix_ratio: "共享输入比例",
  duration_s: "持续时间（秒）",
  gpu_count: "GPU 数量",
  stream: "流式响应",
};
const secretField = "/pipeline/executor/settings/api_key";
const monitorLabels: Record<string, string> = {
  "/observation/targets/engines": "推理引擎 Metrics 地址",
  "/observation/targets/gpu": "GPU/NPU Exporter 地址",
};
type PresetControl = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;
const leaf = (key: string) => key.substring(key.lastIndexOf("/") + 1);

const reservedMarker =
  /<\|(?:\s*(?:PAD|(?:STR|INT)(?:\[\])?|FLOAT|BOOL)\??\s*|\s+[A-Za-z_][A-Za-z0-9_]*(?:\[\])?\??\s+)\|>/;
const load = "/pipeline/scheduler/settings/";
const positiveFields = new Set([
  ...[
    "max_concurrency",
    "max_active_sessions",
    "request_rate",
    "session_rate",
    "stop/session_count",
    "stop/duration_s",
    "sweep/search/min",
    "sweep/search/max",
  ].map((path) => load + path),
  "/application/conditions/gpu_count",
  "/generate_dataset/sessions",
  "/generate_dataset/input",
  "/generate_dataset/output_tokens",
]);

function validServiceUrl(raw: string) {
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

function validMonitorUrl(value: string) {
  const authority = /^https?:\/\/([^/]+)/i.exec(value)?.[1];
  return (
    !!authority &&
    !authority.includes("@") &&
    !authority.endsWith(":") &&
    validServiceUrl(value) &&
    new URL(value).port !== "0"
  );
}

export function readPreset(
  form: HTMLFormElement,
  fields: PresetFieldsSchema,
): PresetParameters | null {
  const values: PresetParameters = {};
  function reject(control: PresetControl, message: string) {
    control.setCustomValidity(message);
    control.reportValidity();
    return null;
  }
  for (const [key, { kind, required }] of Object.entries(fields)) {
    const control = form.elements.namedItem(key) as PresetControl;
    const raw = control.value.trim();
    if (!control.reportValidity()) return null;
    if (!raw) {
      if (required) return reject(control, "请填写此必填项。");
      continue;
    }
    if (reservedMarker.test(raw))
      return reject(control, "请将占位符替换为实际值。");
    if (kind === "STR[]" || key in monitorLabels) {
      const parts = raw
        .split(kind === "STR[]" ? /[,\n]/ : /\n/)
        .map((part) => part.trim())
        .filter(Boolean);
      if (!parts.length) return reject(control, "请至少填写一项。");
      if (key in monitorLabels && kind === "STR[]" && raw.includes("，"))
        return reject(control, "请用英文逗号或换行分隔监控地址。");
      if (key in monitorLabels && parts.some((part) => !validMonitorUrl(part)))
        return reject(
          control,
          "每个监控地址都需要是完整的 HTTP(S) URL，不含凭据、查询参数或片段。",
        );
      if (kind === "STR[]") {
        values[key] = parts;
        continue;
      }
    }
    if (key === "/pipeline/executor/settings/base_url" && !validServiceUrl(raw))
      return reject(
        control,
        "请填写 HTTP 或 HTTPS 服务地址，地址中不能含凭据、查询参数或片段。",
      );
    switch (kind) {
      case "STR":
        values[key] = key === secretField ? control.value : raw;
        break;
      case "BOOL":
        if (raw !== "true" && raw !== "false")
          return reject(control, "请选择是或否。");
        values[key] = raw === "true";
        break;
      case "INT[]": {
        const parts = raw.split(/[,，]/).map((part) => part.trim());
        const numbers = parts.map(Number);
        if (
          parts.some(
            (part, i) =>
              !/^[+-]?[0-9]+$/.test(part) || !Number.isSafeInteger(numbers[i]),
          )
        )
          return reject(control, "请填写用逗号分隔的整数。");
        if (
          key === load + "sweep/values" &&
          (numbers.some((n) => n <= 0) ||
            new Set(numbers).size !== numbers.length)
        )
          return reject(control, "档位必须为大于零且互不重复的整数。");
        if (key === load + "stop/session_count" && numbers.some((n) => n <= 0))
          return reject(control, "每个档位的数据条数必须是正整数。");
        values[key] = numbers;
        break;
      }
      default: {
        const number = Number(raw);
        if (
          !Number.isFinite(number) ||
          (kind === "INT" &&
            (!Number.isSafeInteger(number) || !/^[+-]?[0-9]+$/.test(raw)))
        )
          return reject(
            control,
            kind === "INT" ? "请填写有效的整数。" : "请填写有限数值。",
          );
        if (positiveFields.has(key) && number <= 0)
          return reject(control, "数值必须大于零。");
        if (
          key === "/generate_dataset/shared_prefix_ratio" &&
          (number < 0 || number > 1)
        )
          return reject(control, "共享输入比例必须在 0 到 1 之间。");
        values[key] = number;
      }
    }
  }
  for (const [key, field] of Object.entries(fields)) {
    const control = form.elements.namedItem(key) as HTMLInputElement;
    if (field.minimumFrom !== undefined) {
      const bound =
        typeof field.minimumFrom === "string"
          ? values[field.minimumFrom]
          : field.minimumFrom;
      const maximum = Array.isArray(bound)
        ? bound.reduce<number>((max, n) => Math.max(max, Number(n)), 0)
        : Number(bound);
      if (Number(values[key]) < maximum)
        return reject(control, `活跃会话上限至少应为 ${maximum}。`);
    }
    const points =
      typeof field.concurrency === "string"
        ? values[field.concurrency]
        : field.concurrency;
    const counts = values[key];
    if (
      Array.isArray(counts) &&
      Array.isArray(points) &&
      counts.length !== points.length
    )
      return reject(
        control,
        `有 ${points.length} 个并发档位，请按顺序填写 ${points.length} 个数据条数。`,
      );
  }
  const min = values[load + "sweep/search/min"],
    max = values[load + "sweep/search/max"];
  if (typeof min === "number" && typeof max === "number" && min > max)
    return reject(
      form.elements.namedItem(load + "sweep/search/max") as HTMLInputElement,
      "最高值不能小于最低值。",
    );
  return values;
}

export default function PresetFields({
  fields,
}: {
  fields: PresetFieldsSchema;
}) {
  const entries = Object.entries(fields);
  return (
    <div
      className="preset-fields"
      onChange={(e) => {
        for (const input of e.currentTarget.querySelectorAll<PresetControl>(
          "input:invalid, select:invalid, textarea:invalid",
        ))
          input.setCustomValidity("");
      }}
    >
      {["服务与数据", "场景参数", "服务监控"].map((title) => {
        const group = entries.filter(([key]) => {
          if (key in monitorLabels) return title === "服务监控";
          return (
            title ===
            (/^\/pipeline\/(loader|executor|normalization)\//.test(key) ||
            key.startsWith("/generate_dataset/")
              ? "服务与数据"
              : "场景参数")
          );
        });
        if (!group.length) return null;
        const monitoring = title === "服务监控";
        const fieldset = (
          <fieldset key={title} aria-label={monitoring ? title : undefined}>
            {!monitoring && <legend>{title}</legend>}
            {group.map(([key, { kind, hint, required }]) => {
              const field = leaf(key);
              const label =
                monitorLabels[key] ??
                labels[key] ??
                (entries.filter(([k]) => leaf(k) === field).length > 1
                  ? key.slice(1)
                  : (labels[field] ?? field));
              const id = "preset-" + key;
              return (
                <div key={key}>
                  <div className="preset-field-label">
                    <label htmlFor={id}>{label}</label>
                    <small id={id + "-requirement"}>
                      {required ? "必填" : "选填"}
                    </small>
                  </div>
                  {monitoring || kind === "STR[]" ? (
                    <textarea
                      id={id}
                      name={key}
                      rows={2}
                      placeholder={hint}
                      required={required}
                      aria-describedby={id + "-requirement"}
                      spellCheck={false}
                    />
                  ) : kind === "BOOL" ? (
                    <select
                      id={id}
                      name={key}
                      defaultValue=""
                      required={required}
                      aria-describedby={id + "-requirement"}
                    >
                      <option value="" disabled={required}>
                        {hint || "请选择"}
                      </option>
                      <option value="true">是</option>
                      <option value="false">否</option>
                    </select>
                  ) : (
                    <input
                      id={id}
                      name={key}
                      placeholder={hint}
                      required={required}
                      aria-describedby={id + "-requirement"}
                      type={
                        key === secretField
                          ? "password"
                          : kind === "INT" || kind === "FLOAT"
                            ? "number"
                            : field === "base_url"
                              ? "url"
                              : "text"
                      }
                      step={
                        kind === "INT"
                          ? "1"
                          : kind === "FLOAT"
                            ? "any"
                            : undefined
                      }
                      autoComplete={key === secretField ? "off" : undefined}
                      pattern={
                        kind === "INT[]"
                          ? "\\s*(?:\\+|-)?[0-9]+(\\s*[,，]\\s*(?:\\+|-)?[0-9]+)*\\s*"
                          : undefined
                      }
                    />
                  )}
                </div>
              );
            })}
          </fieldset>
        );
        if (!monitoring) return fieldset;
        const required = group.some(([, field]) => field.required);
        return (
          <details
            key={title}
            open={required || undefined}
            onInvalidCapture={(event) => {
              event.currentTarget.open = true;
            }}
          >
            <summary>{required ? title : "服务监控（选填）"}</summary>
            {fieldset}
          </details>
        );
      })}
    </div>
  );
}
