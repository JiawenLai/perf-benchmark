import { useEffect, useRef, useState } from "react";
import { ApiError, api } from "./api";
import type { DatasetSelection } from "./DatasetField";
import {
  engineMetricsField,
  engineMetricsHint,
  monitorLabels,
  readMonitorTargets,
  validMonitorUrl,
  validServiceUrl,
} from "./monitor-targets";

type Choice = { value: string; label: string; description?: string };
type ModelDiscovery = { baseUrl?: string; apiKey?: string };
type MethodContext = {
  options?: Record<string, string>;
  dataset?: DatasetSelection;
};
export type MethodControls = Record<
  string,
  {
    label: string;
    value: string;
    options: readonly Choice[];
    advanced?: boolean;
  }
>;

export type PresetParameters = Record<
  string,
  string | string[] | number | number[] | boolean
>;
export type PresetFieldsSchema = Record<
  string,
  {
    kind: "STR" | "STR[]" | "INT" | "FLOAT" | "INT[]" | "FLOAT[]" | "BOOL";
    hint: string;
    required: boolean;
    advanced?: boolean;
    inspector?: boolean;
    secret?: boolean;
    default?: number | string | boolean;
    label?: string;
    options?: readonly { value: boolean; label: string }[];
    pattern?: string;
    choices?: readonly Choice[];
    picker?: "dataset";
    modelDiscovery?: ModelDiscovery;
    pairedWith?: string | readonly number[];
    allowScalar?: boolean;
    sweepAxis?: "max_concurrency" | "request_rate";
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
  session_count: "正式会话数",
  "/seed": "随机种子",
  "/generate_dataset/seed": "前缀生成种子",
  "/generate_dataset/model/path": "Tokenizer",
  "/generate_dataset/model/context_tokens": "服务最大上下文长度",
  prefix_groups: "前缀组数",
  "/generate_dataset/sessions": "生成对话条数",
  input: "每条输入 token 数",
  output_tokens: "每条输出 token 数",
  shared_prefix_ratio: "共享输入比例",
  duration_s: "持续时间（秒）",
  gpu_count: "GPU 数量",
  stream: "流式响应",
};
const inspectorLabels: Record<string, string> = {
  confidence: "自动判定置信度阈值",
  concurrency: "评判并发数",
  url: "评判模型 URL",
  modelid: "评判模型 ID",
  apikey: "评判模型 API Key",
  delete_after_inspection: "自动判定后删除正文",
};
const secretField = "/pipeline/executor/settings/api_key";
const warmupPath = "/application/preparation/cache_warmup/";
const warmupLabels: Record<string, string> = {
  sessions: "预热会话数",
  repeats: "每个输入的预热次数",
  concurrency: "预热并发上限",
  max_requests: "不同前缀请求上限",
  request_limit: "预热总请求上限",
  tokens: "每个预热前缀的 token 数",
  max_tokens: "预热输出 token 上限",
};
type PresetControl = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;
const leaf = (key: string) => key.substring(key.lastIndexOf("/") + 1);

function fieldLabel(key: string, fields: PresetFieldsSchema) {
  const field = fields[key];
  if (field.label) return field.label;
  const name = leaf(key);
  if (field.inspector) return inspectorLabels[name] ?? name;
  if (field.pairedWith !== undefined && name === "session_count")
    return field.sweepAxis === "request_rate"
      ? "每个速率档位测试的数据条数"
      : "每个并发档位测试的数据条数";
  if (field.sweepAxis === "request_rate" && field.pairedWith === undefined)
    return "请求速率档位（req/s）";
  if (key.startsWith(warmupPath)) return warmupLabels[name] ?? name;
  return (
    monitorLabels[key] ??
    labels[key] ??
    (Object.keys(fields).some((other) => other !== key && leaf(other) === name)
      ? key.slice(1)
      : (labels[name] ?? name))
  );
}

const fieldGroups = [
  "服务与数据",
  "生成数据",
  "场景参数",
  "预热",
  "服务监控",
  "Response Inspector",
];

function fieldGroup(key: string, field: PresetFieldsSchema[string]) {
  if (field.inspector) return "Response Inspector";
  if (key in monitorLabels) return "服务监控";
  if (key.startsWith("/application/preparation/")) return "预热";
  if (key.startsWith("/generate_dataset/")) return "生成数据";
  if (/^\/pipeline\/(loader|executor|normalization)\//.test(key))
    return "服务与数据";
  return "场景参数";
}

const reservedMarker =
  /<\|(?:\s*(?:PAD|(?:STR|FLOAT|INT)(?:\[\])?|BOOL)\??(?:=[^|\n]*)?\s*|\s+[A-Za-z_][A-Za-z0-9_]*(?:\[\])?\??(?:=[^|\n]*)?\s+)\|>/;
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
    if (
      (key === "/pipeline/executor/settings/base_url" ||
        (fields[key].inspector && leaf(key) === "url")) &&
      !validServiceUrl(raw)
    )
      return reject(
        control,
        "请填写 HTTP 或 HTTPS 服务地址，地址中不能含凭据、查询参数或片段。",
      );
    switch (kind) {
      case "STR":
        values[key] =
          fields[key].secret || key === secretField ? control.value : raw;
        break;
      case "BOOL":
        if (raw !== "true" && raw !== "false")
          return reject(control, "请选择是或否。");
        values[key] = raw === "true";
        break;
      case "INT[]":
      case "FLOAT[]": {
        const parts = raw.split(/[,，]/).map((part) => part.trim());
        const numbers = parts.map(Number);
        if (
          kind === "INT[]" &&
          parts.some(
            (part, i) =>
              !/^[+-]?[0-9]+$/.test(part) || !Number.isSafeInteger(numbers[i]),
          )
        )
          return reject(control, "请填写用逗号分隔的整数。");
        if (
          kind === "FLOAT[]" &&
          parts.some(
            (part, i) =>
              !/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(part) ||
              !Number.isFinite(numbers[i]),
          )
        )
          return reject(control, "请填写用逗号分隔的有限数值。");
        if (
          (key === load + "sweep/values" ||
            (fields[key].sweepAxis && !fields[key].pairedWith)) &&
          (numbers.some((n) => n <= 0) ||
            new Set(numbers).size !== numbers.length)
        )
          return reject(control, "档位必须大于零且互不重复。");
        if (
          (key === load + "stop/session_count" || fields[key].pairedWith) &&
          numbers.some((n) => n <= 0)
        )
          return reject(control, "每个档位都需要填写正整数。");
        values[key] =
          fields[key].allowScalar && numbers.length === 1
            ? numbers[0]
            : numbers;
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
        if (
          (positiveFields.has(key) ||
            (key.startsWith(warmupPath) && leaf(key) in warmupLabels)) &&
          number <= 0
        )
          return reject(control, "数值必须大于零。");
        if (
          key === "/generate_dataset/shared_prefix_ratio" &&
          (number < 0 || number > 1)
        )
          return reject(control, "共享输入比例必须在 0 到 1 之间。");
        if (
          fields[key].inspector &&
          leaf(key) === "confidence" &&
          (number < 0 || number > 1)
        )
          return reject(control, "置信度阈值必须在 0 到 1 之间。");
        if (
          fields[key].inspector &&
          leaf(key) === "concurrency" &&
          (number < 1 || number > 128)
        )
          return reject(control, "评判并发数必须在 1 到 128 之间。");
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
      const cap = values[key];
      if (Array.isArray(cap) && Array.isArray(bound)) {
        const index = cap.findIndex(
          (value, i) => Number(value) < Number(bound[i]),
        );
        if (index >= 0)
          return reject(
            control,
            `第 ${index + 1} 档的活跃会话上限至少应为 ${bound[index]}。`,
          );
      } else {
        const maximum = Array.isArray(bound)
          ? bound.reduce<number>(
              (max, value) => Math.max(max, Number(value)),
              0,
            )
          : Number(bound);
        if (Number(cap) < maximum)
          return reject(control, `活跃会话上限至少应为 ${maximum}。`);
      }
    }
    const points =
      typeof field.pairedWith === "string"
        ? values[field.pairedWith]
        : field.pairedWith;
    const counts = values[key];
    if (
      Array.isArray(counts) &&
      Array.isArray(points) &&
      counts.length !== points.length
    )
      return reject(
        control,
        `有 ${points.length} 个档位，请按顺序填写 ${points.length} 个值。`,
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
        value={query ?? displayedChoice?.label ?? value}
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

function SweepPreview({
  paired,
  inputs,
  fields,
}: {
  paired: [string, PresetFieldsSchema[string]][];
  inputs: Record<string, string>;
  fields: PresetFieldsSchema;
}) {
  const parts = (key: string) => {
    const value = inputs[key] ?? String(fields[key]?.default ?? "");
    return value.trim() ? value.split(/[,，]/).map((part) => part.trim()) : [];
  };
  const { pairedWith, sweepAxis } = paired[0][1];
  const points =
    typeof pairedWith === "string" ? parts(pairedWith) : (pairedWith ?? []);
  if (!points.length) return null;
  const columns = paired.map(([key]) => parts(key));
  return (
    <div className="sweep-preview">
      <table>
        <caption>扫描档位预览</caption>
        <thead>
          <tr>
            <th scope="col">
              {sweepAxis === "request_rate" ? "请求速率（req/s）" : "并发数"}
            </th>
            {paired.map(([key]) => (
              <th key={key} scope="col">
                {leaf(key) === "session_count"
                  ? "会话数"
                  : fieldLabel(key, fields)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {points.slice(0, 10).map((point, i) => (
            <tr key={i}>
              <td>{point || "待填写"}</td>
              {columns.map((items, column) => (
                <td key={paired[column][0]}>
                  {(paired[column][1].allowScalar && items.length === 1
                    ? items[0]
                    : items[i]) || "待填写"}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {points.length > 10 && (
        <small>共 {points.length} 档，预览前 10 档。</small>
      )}
      {columns.some((column) => column.length > points.length) && (
        <small>有参数找不到对应档位，请核对列表长度。</small>
      )}
    </div>
  );
}

export default function PresetFields({
  fields,
  config,
  controls,
  onOptionChange,
  pendingOptions,
  context,
  ready = true,
}: {
  fields: PresetFieldsSchema;
  config?: string;
  controls?: MethodControls;
  onOptionChange?: (key: string, value: string) => void;
  pendingOptions?: Record<string, string>;
  context?: MethodContext;
  ready?: boolean;
}) {
  const entries = Object.entries(fields);
  const [monitorTargets] = useState(readMonitorTargets);
  const modelField = entries.find(([, field]) => field.modelDiscovery);
  const discovery = modelField?.[1].modelDiscovery;
  const baseField = discovery?.baseUrl;
  const keyField = discovery?.apiKey;
  const keyRequired = keyField ? fields[keyField]?.required : false;
  const [connection, setConnection] = useState<Record<string, string>>({});
  const base = baseField ? (connection[baseField] ?? "") : "";
  const key = keyField ? (connection[keyField] ?? "") : "";
  const [catalog, setCatalog] = useState<{
    context?: MethodContext;
    models: string[];
    message: string;
  }>();
  const [model, setModel] = useState<{
    field: string;
    value: string;
    fromList: boolean;
  }>();
  const [tokenizers, setTokenizers] = useState<
    Record<string, { modelId: string; value: string }>
  >({});
  const [datasetPaths, setDatasetPaths] = useState<Record<string, string>>({});
  const [scanInputs, setScanInputs] = useState<Record<string, string>>({});
  const paired = entries.filter(([, field]) => field.pairedWith !== undefined);
  const activeCatalog = catalog?.context === context ? catalog : undefined;
  const models = activeCatalog?.models ?? [];
  const modelValue =
    model && model.field === modelField?.[0]
      ? model.value
      : models.length === 1
        ? models[0]
        : "";
  const modelId = modelValue.trim();

  useEffect(() => {
    if (
      !ready ||
      !config ||
      !discovery ||
      (baseField && !validServiceUrl(base)) ||
      (keyRequired && !key.trim())
    )
      return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      setCatalog({ models: [], message: "正在获取模型…", context });
      const parameters: Record<string, string> = {};
      if (baseField) parameters[baseField] = base;
      if (keyField) parameters[keyField] = key;
      void api<{ models: string[] }>("/api/control/models", controller.signal, {
        config,
        parameters,
        ...context,
      })
        .then(({ models }) => {
          if (!controller.signal.aborted)
            setCatalog({
              context,
              models,
              message: models.length
                ? `找到 ${models.length} 个模型`
                : "服务未返回可用模型，可以手动填写。",
            });
        })
        .catch((error: unknown) => {
          if (!controller.signal.aborted)
            setCatalog({
              context,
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
  }, [
    ready,
    config,
    context,
    discovery,
    baseField,
    keyField,
    keyRequired,
    base,
    key,
  ]);

  function handleChange(e: React.FormEvent<HTMLDivElement>) {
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
  }

  const renderGroups = (advanced: boolean) =>
    fieldGroups.map((title) => {
      const group = entries.filter(
        ([key, field]) =>
          fieldGroup(key, field) === title &&
          Boolean(field.advanced && !field.required) === advanced,
      );
      if (!group.length) return null;
      const monitoring = title === "服务监控";
      const fieldset = (
        <fieldset key={title} aria-label={monitoring ? title : undefined}>
          {(!monitoring || advanced) && <legend>{title}</legend>}
          {group.map(
            ([
              key,
              {
                kind,
                hint,
                required,
                choices,
                options,
                pattern,
                picker,
                modelDiscovery,
                default: defaultValue,
              },
            ]) => {
              const field = leaf(key);
              const label = fieldLabel(key, fields);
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
                <div key={key + ":" + kind}>
                  <div className="preset-field-label">
                    <label htmlFor={id}>{label}</label>
                    <small
                      id={id + "-requirement"}
                      hidden={
                        !required && defaultValue !== undefined && !advanced
                      }
                    >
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
                          setModel({ field: key, value, fromList })
                        }
                      />
                      <small id={id + "-hint"} role="status">
                        {activeCatalog?.message}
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
                              ? "搜索并选择 Tokenizer"
                              : "暂无可用的 Tokenizer"
                        }
                      />
                      <small id={id + "-hint"}>{hint}</small>
                      {choices.length === 0 && (
                        <a
                          href={
                            dataset
                              ? "#/settings?tab=datasets"
                              : "#/settings?tab=tokenizers"
                          }
                          target="_blank"
                          rel="noreferrer"
                        >
                          {dataset ? "打开数据集管理" : "打开 Tokenizer 管理"}
                          （新标签页）
                        </a>
                      )}
                      {!dataset && modelId && manualTokenizer === undefined && (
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
                      defaultValue={
                        monitoring
                          ? monitorTargets[key] || undefined
                          : undefined
                      }
                      rows={2}
                      placeholder={hint}
                      required={required}
                      aria-describedby={
                        key === engineMetricsField
                          ? id + "-requirement " + id + "-hint"
                          : id + "-requirement"
                      }
                      spellCheck={false}
                    />
                  ) : kind === "BOOL" ? (
                    <select
                      id={id}
                      name={key}
                      defaultValue={String(defaultValue ?? "")}
                      required={required}
                      aria-describedby={
                        id +
                        "-requirement" +
                        (options && hint ? " " + id + "-hint" : "")
                      }
                    >
                      {defaultValue === undefined && (
                        <option value="" disabled={required}>
                          {options
                            ? required
                              ? "请选择"
                              : "沿用原设置"
                            : hint || "请选择"}
                        </option>
                      )}
                      {(
                        options ?? [
                          { value: true, label: "是" },
                          { value: false, label: "否" },
                        ]
                      ).map((option) => (
                        <option
                          key={String(option.value)}
                          value={String(option.value)}
                        >
                          {option.label}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input
                      id={id}
                      name={key}
                      {...(kind === "INT[]" || kind === "FLOAT[]"
                        ? {
                            value:
                              scanInputs[key] ?? String(defaultValue ?? ""),
                            onChange: (event) => {
                              const value = event.currentTarget.value;
                              setScanInputs((previous) => ({
                                ...previous,
                                [key]: value,
                              }));
                            },
                          }
                        : {
                            defaultValue:
                              defaultValue === undefined
                                ? undefined
                                : String(defaultValue),
                          })}
                      placeholder={context ? undefined : hint}
                      required={required}
                      aria-describedby={
                        id + "-requirement" + (hint ? " " + id + "-hint" : "")
                      }
                      type={
                        fields[key].secret || key === secretField
                          ? "password"
                          : kind === "INT" || kind === "FLOAT"
                            ? "number"
                            : field === "base_url" ||
                                (fields[key].inspector && field === "url")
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
                      autoComplete={
                        fields[key].secret || key === secretField
                          ? "off"
                          : undefined
                      }
                      pattern={
                        pattern ??
                        (kind === "INT[]"
                          ? "\\s*(?:\\+|-)?[0-9]+(\\s*[,，]\\s*(?:\\+|-)?[0-9]+)*\\s*"
                          : undefined)
                      }
                    />
                  )}
                  {key === engineMetricsField && (
                    <small id={id + "-hint"}>{engineMetricsHint}</small>
                  )}
                  {!modelDiscovery &&
                    !choices &&
                    !monitoring &&
                    kind !== "STR[]" &&
                    (kind !== "BOOL" || options) &&
                    hint && <small id={id + "-hint"}>{hint}</small>}
                </div>
              );
            },
          )}
          {title === "场景参数" &&
            group.some(([, field]) => field.pairedWith !== undefined) && (
              <SweepPreview
                paired={paired}
                inputs={scanInputs}
                fields={fields}
              />
            )}
        </fieldset>
      );
      if (!monitoring || advanced) return fieldset;
      const required = group.some(([, field]) => field.required);
      return (
        <details
          key={title}
          open={
            required || group.some(([key]) => monitorTargets[key]) || undefined
          }
          onInvalidCapture={(event) => {
            event.currentTarget.open = true;
          }}
        >
          <summary>{required ? title : "服务监控（选填）"}</summary>
          {fieldset}
        </details>
      );
    });

  const choices = Object.entries(controls ?? {}).filter(
    ([, control]) => control.options.length > 1,
  );
  function renderControls(advanced: boolean) {
    const visible = choices.filter(
      ([, control]) => Boolean(control.advanced) === advanced,
    );
    if (!visible.length) return null;
    return (
      <fieldset
        className="method-controls"
        aria-label={advanced ? "高级选项" : "测试选项"}
      >
        {visible.map(([key, control]) => (
          <label key={key}>
            {control.label}
            <select
              value={pendingOptions?.[key] ?? control.value}
              onChange={(event) => onOptionChange?.(key, event.target.value)}
            >
              {control.options.map(({ value, label }) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
        ))}
      </fieldset>
    );
  }
  const hasAdvanced =
    entries.some(([, field]) => field.advanced && !field.required) ||
    choices.some(([, control]) => control.advanced);
  return (
    <div className="preset-fields" onChange={handleChange} aria-busy={!ready}>
      {renderControls(false)}
      <div className="preset-field-groups" hidden={!ready}>
        {renderGroups(false)}
      </div>
      {hasAdvanced && (
        <details
          className="method-advanced"
          onInvalidCapture={(event) => {
            event.currentTarget.open = true;
          }}
        >
          <summary>高级参数</summary>
          {renderControls(true)}
          <div className="preset-field-groups" hidden={!ready}>
            {renderGroups(true)}
          </div>
        </details>
      )}
    </div>
  );
}
