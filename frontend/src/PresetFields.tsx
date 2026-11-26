import { useEffect, useRef, useState } from "react";
import { ApiError, api } from "./api";

type Choice = { value: string; label: string; description?: string };
type ModelDiscovery = { baseUrl?: string; apiKey?: string };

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
    default?: number;
    choices?: readonly Choice[];
    picker?: "dataset";
    modelDiscovery?: ModelDiscovery;
    concurrency?: string | number[];
    minimumFrom?: string | number[] | number;
  }
>;

const labels: Record<string, string> = {
  base_url: "服务地址",
  model: "模型名称",
  api_key: "API Key",
  data_files: "数据集路径",
  "/pipeline/loader/settings/dataset": "数据集路径",
  "/pipeline/loader/settings/split": "数据集分片（split）",
  tokenizer_path: "Tokenizer",
  max_concurrency: "请求并发数",
  max_active_sessions: "活跃会话上限",
  request_rate: "每秒请求数",
  session_rate: "每秒会话数",
  values: "并发档位",
  min: "最低并发",
  max: "最高并发",
  session_count: "每个并发档位测试的数据条数",
  "/seed": "随机种子",
  "/generate_dataset/seed": "前缀生成种子",
  "/generate_dataset/model/path": "Tokenizer",
  "/generate_dataset/model/context_tokens": "服务最大上下文长度",
  prefix_groups: "前缀组数",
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
  "/generate_dataset/model/context_tokens",
  "/generate_dataset/prefix_groups",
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
  for (const [key, { kind, required, choices, picker }] of Object.entries(
    fields,
  )) {
    const control = form.elements.namedItem(key) as PresetControl;
    const raw = (control.dataset.choiceValue ?? control.value).trim();
    if (!control.reportValidity()) return null;
    if (!raw) {
      if (required) return reject(control, "请填写此必填项。");
      continue;
    }
    if (reservedMarker.test(raw))
      return reject(control, "请将占位符替换为实际值。");
    if (
      choices &&
      picker !== "dataset" &&
      !choices.some((choice) => choice.value === raw)
    )
      return reject(control, "请在列表中选择一个 Tokenizer。");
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

export function SearchablePicker({
  id,
  name,
  choices,
  required,
  listLabel,
  placeholder,
  value,
  onValueChange,
  allowCustom = false,
  showChoiceLabel = false,
  noMatches = "没有匹配的模型。",
}: {
  id: string;
  name: string;
  choices: readonly Choice[];
  required: boolean;
  listLabel: string;
  placeholder: string;
  value: string;
  onValueChange: (value: string, fromList: boolean) => void;
  allowCustom?: boolean;
  showChoiceLabel?: boolean;
  noMatches?: string;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const canOpen = !allowCustom || choices.length > 0;
  const expanded = open && canOpen;
  const [active, setActive] = useState(-1);
  const [query, setQuery] = useState<string>();
  const selected = choices.find((choice) => choice.value === value);
  const displayedChoice =
    showChoiceLabel && query === undefined ? selected : undefined;
  const term = (query ?? (selected ? "" : value)).trim().toLowerCase();
  const matches = choices.filter(({ value: id, label, description }) =>
    [id, label, description ?? ""].some((text) =>
      text.toLowerCase().includes(term),
    ),
  );
  const list = id + "-options";
  const activeId =
    expanded && matches[active] ? `${list}-${active}` : undefined;
  useEffect(() => {
    if (activeId)
      document.getElementById(activeId)?.scrollIntoView?.({ block: "nearest" });
  }, [activeId]);

  function close() {
    setOpen(false);
    setActive(-1);
    setQuery(undefined);
  }

  function choose(choice: Choice) {
    onValueChange(choice.value, true);
    input.current?.setCustomValidity("");
    close();
  }

  return (
    <div className="searchable-picker">
      <input
        ref={input}
        id={id}
        name={name}
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={expanded}
        aria-controls={expanded ? list : undefined}
        aria-activedescendant={activeId}
        aria-describedby={id + "-requirement " + id + "-hint"}
        placeholder={placeholder}
        autoComplete="off"
        spellCheck={false}
        required={required}
        value={displayedChoice?.label ?? value}
        data-choice-value={displayedChoice?.value}
        onFocus={(event) => {
          event.currentTarget.select();
          setOpen(true);
        }}
        onClick={() => setOpen(true)}
        onBlur={close}
        onChange={(event) => {
          onValueChange(event.target.value, false);
          setQuery(event.target.value);
          event.target.setCustomValidity("");
          setOpen(true);
          setActive(-1);
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape" && expanded) {
            event.preventDefault();
            close();
          }
          if (
            canOpen &&
            (event.key === "ArrowDown" || event.key === "ArrowUp")
          ) {
            event.preventDefault();
            setOpen(true);
            if (matches.length) {
              const step = event.key === "ArrowDown" ? 1 : -1;
              setActive(
                active < 0
                  ? step === 1
                    ? 0
                    : matches.length - 1
                  : (active + step + matches.length) % matches.length,
              );
            }
          }
          if (event.key === "Enter" && expanded) {
            event.preventDefault();
            const choice =
              matches[active] ??
              (!allowCustom && matches.length === 1 ? matches[0] : undefined);
            if (choice) choose(choice);
            else if (allowCustom || selected) close();
          }
        }}
      />
      {expanded && (
        <div className="searchable-picker-options">
          <ul id={list} role="listbox" aria-label={listLabel}>
            {matches.map((choice, index) => (
              <li
                id={`${list}-${index}`}
                key={choice.value}
                role="option"
                aria-selected={choice.value === value}
                data-active={index === active}
                className="cobalt-list-row"
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => choose(choice)}
              >
                {choice.label}
                {(choice.description ||
                  (showChoiceLabel && choice.label !== choice.value)) && (
                  <small className="searchable-picker-path">
                    {choice.description ?? choice.value}
                  </small>
                )}
              </li>
            ))}
          </ul>
          {!matches.length && <p role="status">{noMatches}</p>}
        </div>
      )}
    </div>
  );
}

export default function PresetFields({
  fields,
  config,
  dataset,
}: {
  fields: PresetFieldsSchema;
  config?: string;
  dataset?: React.ReactNode;
}) {
  const entries = Object.entries(fields);
  const discovery = entries.find(([, field]) => field.modelDiscovery)?.[1]
    .modelDiscovery;
  const baseField = discovery?.baseUrl;
  const keyField = discovery?.apiKey;
  const keyRequired = keyField ? fields[keyField].required : false;
  const [connection, setConnection] = useState<Record<string, string>>({});
  const base = baseField ? (connection[baseField] ?? "") : "";
  const key = keyField ? (connection[keyField] ?? "") : "";
  const [catalog, setCatalog] = useState<{
    models: string[];
    message: string;
  }>();
  const [model, setModel] = useState<{ value: string; fromList: boolean }>();
  const [tokenizers, setTokenizers] = useState<
    Record<string, { modelId: string; value: string }>
  >({});
  const [datasetPaths, setDatasetPaths] = useState<Record<string, string>>({});
  const models = catalog?.models ?? [];
  const modelValue = model?.value ?? (models.length === 1 ? models[0] : "");
  const modelId = modelValue.trim();

  useEffect(() => {
    if (
      !config ||
      !discovery ||
      (baseField && !validServiceUrl(base)) ||
      (keyRequired && !key.trim())
    )
      return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      setCatalog({ models: [], message: "正在获取模型…" });
      const parameters: Record<string, string> = {};
      if (baseField) parameters[baseField] = base;
      if (keyField) parameters[keyField] = key;
      void api<{ models: string[] }>("/api/control/models", controller.signal, {
        config,
        parameters,
      })
        .then(({ models }) => {
          if (!controller.signal.aborted)
            setCatalog({
              models,
              message: models.length
                ? `找到 ${models.length} 个模型`
                : "服务未返回可用模型，可以手动填写。",
            });
        })
        .catch((error: unknown) => {
          if (!controller.signal.aborted)
            setCatalog({
              models: [],
              message:
                error instanceof ApiError
                  ? error.message
                  : "无法获取模型列表，可以手动填写。",
            });
        });
    }, 450);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [config, discovery, baseField, keyField, keyRequired, base, key]);

  return (
    <div
      className="preset-fields"
      onChange={(e) => {
        const target = e.target;
        if (
          target instanceof HTMLInputElement &&
          (target.name === baseField || target.name === keyField)
        ) {
          const value =
            target.name === baseField ? target.value.trim() : target.value;
          if ((connection[target.name] ?? "") !== value) {
            setConnection({ ...connection, [target.name]: value });
            setCatalog(undefined);
            setModel((previous) => (previous?.fromList ? undefined : previous));
          }
        }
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
        const datasetGroup = title === "服务与数据" ? dataset : undefined;
        if (!group.length && !datasetGroup) return null;
        const monitoring = title === "服务监控";
        const fieldset = (
          <fieldset key={title} aria-label={monitoring ? title : undefined}>
            {!monitoring && <legend>{title}</legend>}
            {datasetGroup}
            {group.map(
              ([
                key,
                {
                  kind,
                  hint,
                  required,
                  choices,
                  picker,
                  modelDiscovery,
                  default: defaultValue,
                },
              ]) => {
                const field = leaf(key);
                const label =
                  monitorLabels[key] ??
                  labels[key] ??
                  (entries.filter(([k]) => leaf(k) === field).length > 1
                    ? key.slice(1)
                    : (labels[field] ?? field));
                const id = "preset-" + key;
                const override = tokenizers[key];
                const manualTokenizer =
                  override?.modelId === modelId ? override.value : undefined;
                const dataset = picker === "dataset";
                const matchingTokenizer = dataset
                  ? undefined
                  : choices?.find(
                      (choice) =>
                        choice.value !== "." && choice.value === modelId,
                    );
                return (
                  <div key={key}>
                    <div className="preset-field-label">
                      <label htmlFor={id}>{label}</label>
                      <small id={id + "-requirement"}>
                        {required ? "必填" : "选填"}
                      </small>
                    </div>
                    {modelDiscovery && config ? (
                      <>
                        <SearchablePicker
                          id={id}
                          name={key}
                          required={required}
                          choices={models.map((model) => ({
                            value: model,
                            label: model,
                          }))}
                          listLabel="可用模型"
                          placeholder={hint}
                          value={modelValue}
                          allowCustom
                          onValueChange={(value, fromList) =>
                            setModel({ value, fromList })
                          }
                        />
                        <small id={id + "-hint"} role="status">
                          {catalog?.message}
                        </small>
                      </>
                    ) : choices ? (
                      <>
                        <SearchablePicker
                          id={id}
                          name={key}
                          required={required}
                          choices={choices}
                          value={
                            dataset
                              ? (datasetPaths[key] ?? "")
                              : (manualTokenizer ??
                                matchingTokenizer?.value ??
                                "")
                          }
                          onValueChange={(value) =>
                            dataset
                              ? setDatasetPaths((previous) => ({
                                  ...previous,
                                  [key]: value,
                                }))
                              : setTokenizers((previous) => ({
                                  ...previous,
                                  [key]: { modelId, value },
                                }))
                          }
                          listLabel={dataset ? "可用数据集" : "可用 Tokenizer"}
                          allowCustom={dataset}
                          showChoiceLabel={dataset}
                          noMatches={
                            dataset
                              ? "没有匹配的数据集，可手动填写路径。"
                              : undefined
                          }
                          placeholder={
                            dataset
                              ? "搜索数据集或手动填写路径"
                              : choices.length
                                ? "搜索并选择模型"
                                : "暂无可用的 Tokenizer"
                          }
                        />
                        <small id={id + "-hint"}>{hint}</small>
                        {!dataset &&
                          modelId &&
                          manualTokenizer === undefined && (
                            <small role="status">
                              {matchingTokenizer
                                ? "已按模型 ID 自动选择，可以更改。"
                                : required
                                  ? "没有与该模型 ID 匹配的 Tokenizer，请手动选择。"
                                  : "没有与该模型 ID 匹配的 Tokenizer，需要分词时请手动选择。"}
                            </small>
                          )}
                      </>
                    ) : monitoring || kind === "STR[]" ? (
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
                        defaultValue={defaultValue}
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
              },
            )}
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
