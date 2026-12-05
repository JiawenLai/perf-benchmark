import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import { CaretRight, FileText, FolderOpen } from "@phosphor-icons/react";
import { api } from "./api";
import { ErrorMessage } from "./components";
import { SearchablePicker } from "./PresetFields";
import { datasetCatalogUrl, datasets, datasetUrl } from "./pages/docs/datasets";
import "./dataset-registration.css";

type Source = {
  dataset: string;
  split: string;
  data_files?: string | string[];
  recursive?: boolean;
  load_kwargs?: Record<string, unknown>;
};
export type DatasetRegistration = {
  id: string;
  revision: string;
  display_name: string;
  asset: string;
  default_source: string;
  sources: Record<string, Source>;
  normalization: { plugin: string; settings: Record<string, unknown> };
};
export type DatasetCatalog = {
  root: string;
  items: DatasetRegistration[];
  normalizations: string[];
};

const BUILDERS = {
  json: "JSON / JSONL",
  csv: "CSV / TSV",
  parquet: "Parquet",
  arrow: "Arrow",
  text: "纯文本",
  saved: "Hugging Face 已保存目录",
};

export type DatasetAsset = {
  name: string;
  file?: string;
  format?: keyof typeof BUILDERS;
  partitions?: string[];
};

type Scope = {
  key: number;
  id: string;
  format: keyof typeof BUILDERS;
  path: string;
  split: string;
  recursive: boolean;
  options: string;
};

function draftScope(
  key: number,
  id: string,
  asset?: DatasetAsset,
  source?: Source,
): Scope {
  const dataset = source?.dataset ?? asset?.format ?? "json";
  const format = Object.hasOwn(BUILDERS, dataset)
    ? (dataset as Scope["format"])
    : "saved";
  const files = source?.data_files;
  const fileName = asset?.file === "." ? asset.name : asset?.file;
  const options =
    source?.load_kwargs ??
    (!source && fileName?.toLowerCase().endsWith(".tsv")
      ? { delimiter: "\t" }
      : {});
  return {
    key,
    id,
    format,
    split: source?.split ?? "",
    path:
      (Array.isArray(files) ? files.join("\n") : files) ??
      (source && format === "saved" ? dataset : (asset?.file ?? ".")),
    recursive: source?.recursive ?? false,
    options: Object.keys(options).length
      ? JSON.stringify(options, null, 2)
      : "",
  };
}

function knownPartitions(scope: Scope, resource?: DatasetAsset) {
  const path = scope.path.trim();
  return scope.format === "saved" && (path === "." || !path)
    ? resource?.partitions
    : undefined;
}

function readingSplit(scope: Scope, resource?: DatasetAsset) {
  const partitions = knownPartitions(scope, resource);
  return (
    scope.split.trim() ||
    (partitions?.includes("train") ? "train" : partitions?.[0]) ||
    "train"
  );
}

function jsonSettings(raw: string, label: string): Record<string, unknown> {
  try {
    const value = JSON.parse(raw.trim() || "{}");
    if (value && typeof value === "object" && !Array.isArray(value))
      return value;
  } catch {
    // Report the field name below without echoing pasted configuration.
  }
  throw new Error(`${label}需要填写 JSON 对象。`);
}

export default function RegistrationDialog({
  asset,
  resource,
  record,
  catalog,
  finish,
  close,
}: {
  asset: string;
  resource?: DatasetAsset;
  record?: DatasetRegistration;
  catalog: DatasetCatalog;
  finish: (message: string) => void;
  close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const title = useId();
  const pluginField = useId();
  const defaultScopeId = useId();
  const [name, setName] = useState(record?.display_name ?? asset);
  const [plugin, setPlugin] = useState(record?.normalization.plugin ?? "");
  const [settings, setSettings] = useState(
    record && Object.keys(record.normalization.settings).length
      ? JSON.stringify(record.normalization.settings, null, 2)
      : "",
  );
  const [scopes, setScopes] = useState(() =>
    record
      ? Object.entries(record.sources).map(([id, source], key) =>
          draftScope(key, id, resource, source),
        )
      : [draftScope(0, "main", resource)],
  );
  const nextKey = useRef(scopes.length);
  const [defaultKey, setDefaultKey] = useState(
    () =>
      scopes.find((scope) => scope.id === record?.default_source)?.key ??
      scopes[0].key,
  );
  const [removing, setRemoving] = useState(false);
  const multiple = scopes.length > 1;
  const first = scopes[0];
  const defaultScope = scopes.find(({ key }) => key === defaultKey) ?? first;

  useEffect(() => {
    dialog.current?.showModal();
    heading.current?.focus({ preventScroll: true });
  }, []);

  const operation = useMutation({
    retry: false,
    mutationFn: async (mode: "save" | "delete") => {
      const identity = record && { id: record.id, revision: record.revision };
      if (mode === "delete") {
        await api("/api/control/datasets/delete", undefined, identity);
        return "已注销登记";
      }
      if (!catalog.normalizations.includes(plugin))
        throw new Error("请从列表中选择数据适配器。");
      const sources = Object.fromEntries(
        scopes.map((scope) => {
          const scopeName = scope.id.trim() || "main";
          const path = scope.path.trim() || ".";
          const source: Source = {
            dataset: scope.format === "saved" ? path : scope.format,
            split: readingSplit(scope, resource),
          };
          if (scope.format !== "saved") {
            const files = path
              .split("\n")
              .map((line) => line.trim())
              .filter(Boolean);
            source.data_files = files.length === 1 ? files[0] : files;
            if (scope.recursive) source.recursive = true;
          }
          if (scope.options.trim()) {
            source.load_kwargs = jsonSettings(
              scope.options,
              `${scopeName} 的文件读取参数`,
            );
          }
          return [scopeName, source];
        }),
      );
      if (Object.keys(sources).length !== scopes.length)
        throw new Error("读取范围名称不能重复。");
      const result = await api<DatasetRegistration>(
        "/api/control/datasets/save",
        undefined,
        {
          ...identity,
          asset,
          display_name: name.trim() || asset,
          sources,
          default_source: defaultScope.id.trim() || "main",
          normalization: {
            plugin,
            settings: jsonSettings(settings, "适配器参数"),
          },
        },
      );
      return `已登记 ${result.display_name}`;
    },
    onSuccess: finish,
  });

  function changeScope(key: number, change: Partial<Scope>) {
    setScopes((current) =>
      current.map((scope) =>
        scope.key === key ? { ...scope, ...change } : scope,
      ),
    );
  }

  function addScope() {
    let key = nextKey.current++;
    while (scopes.some(({ id }) => id === "range-" + (key + 1)))
      key = nextKey.current++;
    setScopes([
      ...scopes,
      {
        ...first,
        key,
        id: "range-" + (key + 1),
        path: first.format === "saved" ? first.path : (resource?.file ?? "."),
        split: "",
      },
    ]);
  }

  function formatField(scope: Scope) {
    return (
      <label>
        数据格式
        <select
          value={scope.format}
          onChange={(event) => {
            const format = event.target.value as Scope["format"];
            const resetPath = format === "saved" || scope.format === "saved";
            changeScope(scope.key, {
              format,
              options: "",
              recursive: false,
              ...(resetPath && { path: ".", split: "" }),
            });
          }}
        >
          {Object.entries(BUILDERS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
    );
  }

  function scopeNameField(scope: Scope) {
    return (
      <label>
        范围名称
        <input
          required={multiple}
          maxLength={48}
          pattern="[A-Za-z0-9][A-Za-z0-9_\-]*"
          value={scope.id}
          placeholder="main"
          onChange={(event) =>
            changeScope(scope.key, { id: event.target.value })
          }
        />
      </label>
    );
  }

  function partitionField(scope: Scope) {
    const partitions = knownPartitions(scope, resource);
    if (!partitions)
      return (
        <label>
          数据分区
          <input
            value={scope.split}
            placeholder="默认 train，可填 test 等"
            onChange={(event) =>
              changeScope(scope.key, { split: event.target.value })
            }
          />
        </label>
      );
    const split = readingSplit(scope, resource);
    if (
      !partitions.length ||
      (partitions.length === 1 && partitions[0] === split)
    )
      return null;
    return (
      <label>
        数据分区
        <select
          value={split}
          onChange={(event) =>
            changeScope(scope.key, { split: event.target.value })
          }
        >
          {!partitions.includes(split) && (
            <option value={split}>{split}（已不在目录中）</option>
          )}
          {partitions.map((value) => (
            <option key={value} value={value}>
              {value}
            </option>
          ))}
        </select>
      </label>
    );
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!operation.isPending) operation.mutate(removing ? "delete" : "save");
  }

  const hasSavedOptions =
    record &&
    (Object.keys(record.sources).length > 1 ||
      record.default_source !== "main" ||
      Object.keys(record.normalization.settings).length > 0 ||
      Object.values(record.sources).some(
        (source) =>
          source.split !== "train" ||
          source.recursive ||
          (source.load_kwargs && Object.keys(source.load_kwargs).length) ||
          (source.data_files && source.data_files !== ".") ||
          (!source.data_files && source.dataset !== "."),
      ));
  const AssetIcon = resource?.file ? FileText : FolderOpen;
  const moreLabel = resource?.file
    ? "更多设置"
    : first.format === "saved" && !knownPartitions(first, resource)
      ? "目录、分区与更多设置"
      : "文件选择与更多设置";
  return (
    <dialog
      className="task-action-dialog dataset-registration-dialog"
      ref={dialog}
      aria-labelledby={title}
      onCancel={(event) => {
        event.preventDefault();
        if (!operation.isPending) close();
      }}
    >
      <header className="dataset-dialog-header">
        <h2 id={title} ref={heading} tabIndex={-1}>
          {removing
            ? "注销数据集登记"
            : record
              ? "编辑数据集登记"
              : "登记数据集"}
        </h2>
        {!removing && (
          <div className="dataset-origin">
            <AssetIcon aria-hidden="true" size={18} />
            <span title={catalog.root + "/" + asset}>
              {resource?.file && resource.file !== "." ? resource.file : asset}
            </span>
            {resource?.file && resource.format && (
              <span className="dataset-origin-format">
                {BUILDERS[resource.format]}
              </span>
            )}
          </div>
        )}
      </header>
      <form className="dataset-registration-form" onSubmit={submit}>
        <div className="dataset-dialog-body">
          {removing ? (
            <p>
              注销「{record?.display_name}
              」后，它将从场景的数据集列表移除。已上传的文件会保留。
            </p>
          ) : (
            <>
              <label>
                显示名称
                <input
                  maxLength={160}
                  value={name}
                  placeholder={asset}
                  onChange={(event) => setName(event.target.value)}
                />
              </label>
              <div className="dataset-adapter-field">
                <label htmlFor={pluginField}>数据适配器</label>
                <SearchablePicker
                  id={pluginField}
                  name="normalization"
                  required
                  choices={catalog.normalizations.map((name) => ({
                    value: name,
                    label: name,
                    description: datasets[name]?.description,
                  }))}
                  listLabel="已安装的数据适配器"
                  placeholder="搜索或选择适配器"
                  value={plugin}
                  onValueChange={setPlugin}
                  noMatches="没有匹配的数据适配器。"
                />
                <small id={pluginField + "-hint"}>
                  按数据里的字段选择，让工作台知道哪一列是问题。{" "}
                  <a
                    href={
                      datasets[plugin] ? datasetUrl(plugin) : datasetCatalogUrl
                    }
                    target="_blank"
                    rel="noreferrer"
                  >
                    查看格式示例
                  </a>
                </small>
              </div>
              {!resource?.file && !multiple && formatField(first)}
              {!multiple &&
                knownPartitions(first, resource) &&
                partitionField(first)}
              <details
                className="dataset-more"
                open={hasSavedOptions || undefined}
              >
                <summary>
                  <CaretRight aria-hidden="true" size={16} />
                  {moreLabel}
                </summary>
                <div className="dataset-more-content">
                  {scopes.map((scope, index) => {
                    const saved = scope.format === "saved";
                    const canSelectPath =
                      !resource?.file ||
                      saved ||
                      (scope.path !== resource.file &&
                        scope.path !== "." &&
                        scope.path !== "") ||
                      scope.recursive;
                    return (
                      <fieldset className="dataset-scope" key={scope.key}>
                        {multiple && <legend>读取范围 {index + 1}</legend>}
                        {multiple && (
                          <div className="dataset-range-heading">
                            {scopeNameField(scope)}
                            <label className="dataset-check">
                              <input
                                type="radio"
                                name={defaultScopeId}
                                checked={scope.key === defaultScope.key}
                                onChange={() => setDefaultKey(scope.key)}
                              />
                              默认范围
                            </label>
                            <button
                              type="button"
                              onClick={() =>
                                setScopes(
                                  scopes.filter(({ key }) => key !== scope.key),
                                )
                              }
                            >
                              移除范围
                            </button>
                          </div>
                        )}
                        {((multiple && !resource?.file) ||
                          (resource?.file &&
                            resource.format !== scope.format)) &&
                          formatField(scope)}
                        {canSelectPath && (
                          <>
                            <label>
                              {saved ? "保存目录" : "文件或目录"}
                              <textarea
                                rows={saved ? 1 : 2}
                                value={scope.path === "." ? "" : scope.path}
                                placeholder={
                                  saved
                                    ? "默认使用整个目录"
                                    : "默认读取整个目录，可每行指定一个相对路径"
                                }
                                onChange={(event) =>
                                  changeScope(scope.key, {
                                    path: event.target.value,
                                  })
                                }
                              />
                            </label>
                            {!saved && (
                              <label className="dataset-check">
                                <input
                                  type="checkbox"
                                  checked={scope.recursive}
                                  onChange={(event) =>
                                    changeScope(scope.key, {
                                      recursive: event.target.checked,
                                    })
                                  }
                                />
                                递归读取子目录
                              </label>
                            )}
                          </>
                        )}
                        {saved &&
                          (multiple || !knownPartitions(scope, resource)) &&
                          partitionField(scope)}
                        {!saved &&
                          (["json", "csv", "text"].includes(scope.format) ||
                            scope.options) && (
                            <label>
                              文件读取参数（JSON）
                              <textarea
                                rows={2}
                                value={scope.options}
                                placeholder={
                                  scope.format === "json"
                                    ? '{"field":"data"}'
                                    : "{}"
                                }
                                onChange={(event) =>
                                  changeScope(scope.key, {
                                    options: event.target.value,
                                  })
                                }
                              />
                            </label>
                          )}
                        {!multiple && (
                          <details
                            className="dataset-range-name"
                            open={
                              (record && record.default_source !== "main") ||
                              undefined
                            }
                          >
                            <summary>自定义范围名称</summary>
                            {scopeNameField(scope)}
                          </details>
                        )}
                      </fieldset>
                    );
                  })}
                  <button
                    className="dataset-add-range"
                    type="button"
                    onClick={addScope}
                  >
                    添加读取范围
                  </button>
                  <label>
                    适配器参数（JSON）
                    <textarea
                      rows={2}
                      value={settings}
                      placeholder="{}"
                      onChange={(event) => setSettings(event.target.value)}
                    />
                  </label>
                  <small>
                    资源位置{" "}
                    <code>
                      {catalog.root}/{asset}
                    </code>
                  </small>
                  {record && (
                    <small>
                      登记 ID <code>{record.id}</code>
                    </small>
                  )}
                </div>
              </details>
            </>
          )}
          <ErrorMessage error={operation.error} />
        </div>
        <div className="dataset-registration-footer toolbar">
          {record && !removing && (
            <button
              type="button"
              className="task-delete-trigger"
              disabled={operation.isPending}
              onClick={() => {
                operation.reset();
                setRemoving(true);
              }}
            >
              注销登记
            </button>
          )}
          <button
            type="button"
            disabled={operation.isPending}
            onClick={() => {
              if (removing) {
                operation.reset();
                setRemoving(false);
              } else close();
            }}
          >
            取消
          </button>
          <button
            type="submit"
            className={removing ? "task-delete-submit" : "primary"}
            disabled={operation.isPending}
          >
            {operation.isPending
              ? removing
                ? "正在注销…"
                : "正在保存…"
              : removing
                ? "确认注销"
                : "保存登记"}
          </button>
        </div>
      </form>
    </dialog>
  );
}
