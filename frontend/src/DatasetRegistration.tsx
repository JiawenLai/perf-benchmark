import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import { FileText, FolderOpen, Plus } from "@phosphor-icons/react";
import { api } from "./api";
import { SearchablePicker } from "./PresetFields";
import DatasetAdapterFields from "./DatasetAdapterFields";
import {
  adapterDraft,
  adapterSettings,
  type AdapterFields,
} from "./dataset-adapter-settings";
import {
  FileReadOptions,
  SettingsSection,
  type ReadOptions,
} from "./DatasetRegistrationOptions";
import { datasetCatalogUrl, datasets, datasetUrl } from "./pages/docs/datasets";
import "./dataset-registration.css";

type Source = {
  dataset: string;
  split: string;
  data_files?: string | string[];
  recursive?: boolean;
  load_kwargs?: ReadOptions;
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
  normalization_fields: Record<string, AdapterFields>;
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
  options: ReadOptions;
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
    options,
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

function readingPaths(path: string) {
  return (path.trim() || ".")
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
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
  const [adapterDrafts, setAdapterDrafts] = useState(
    () =>
      new Map(
        record
          ? [
              [
                record.normalization.plugin,
                adapterDraft(record.normalization.settings),
              ],
            ]
          : [],
      ),
  );
  const settings = adapterDrafts.get(plugin) ?? adapterDraft();
  const knownAdapter = catalog.normalizations.includes(plugin);
  const fields = knownAdapter ? catalog.normalization_fields[plugin] : {};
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
      if (!knownAdapter) throw new Error("请从列表中选择数据适配器。");
      const sources = Object.fromEntries(
        scopes.map((scope) => {
          const scopeName = scope.id.trim() || "main";
          const path = scope.path.trim() || ".";
          const source: Source = {
            dataset: scope.format === "saved" ? path : scope.format,
            split: readingSplit(scope, resource),
          };
          if (scope.format !== "saved") {
            const files = readingPaths(path);
            source.data_files = files.length === 1 ? files[0] : files;
            if (scope.recursive) source.recursive = true;
          }
          const options = { ...scope.options };
          if (options.column_names) {
            options.column_names = options.column_names.filter(Boolean);
            if (!options.column_names.length) delete options.column_names;
          }
          if (Object.values(options).some((value) => value !== undefined))
            source.load_kwargs = options;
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
            settings: adapterSettings(fields, settings),
          },
        },
      );
      return `已登记 ${result.display_name}`;
    },
    onSuccess: finish,
  });

  const clearError = operation.isError ? operation.reset : undefined;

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
              options: {},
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

  const addRangeButton = (
    <button className="dataset-add-range" type="button" onClick={addScope}>
      <Plus aria-hidden="true" size={16} /> 添加读取范围
    </button>
  );

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!operation.isPending) operation.mutate(removing ? "delete" : "save");
  }

  const hasSavedOptions =
    record &&
    (Object.keys(record.sources).length > 1 ||
      record.default_source !== "main" ||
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
      <form
        className="dataset-registration-form"
        onSubmit={submit}
        onChange={clearError}
      >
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
                  onValueChange={(value) => {
                    clearError?.();
                    setPlugin(value);
                  }}
                  noMatches="没有匹配的数据适配器。"
                />
                <small id={pluginField + "-hint"}>
                  {plugin === "openqa" ? (
                    <>
                      用 <code>question</code> 作为问题，
                      <code>chatgpt_answers</code> 提供参考答案。
                    </>
                  ) : (
                    !knownAdapter && "选择能识别这份数据字段的适配器。"
                  )}
                  {knownAdapter &&
                    !Object.keys(fields).length &&
                    "登记时无需填写适配器参数。"}{" "}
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
              {knownAdapter && (
                <DatasetAdapterFields
                  key={plugin}
                  fields={fields}
                  draft={settings}
                  change={(next) => {
                    clearError?.();
                    setAdapterDrafts((current) =>
                      new Map(current).set(plugin, next),
                    );
                  }}
                />
              )}
              {!resource?.file && !multiple && formatField(first)}
              {!multiple &&
                knownPartitions(first, resource) &&
                partitionField(first)}
              <SettingsSection
                title={moreLabel}
                open={Boolean(hasSavedOptions)}
                outer
              >
                {multiple && (
                  <small className="dataset-ranges-help">
                    场景可以按名称选择一组文件，未指定时使用默认范围。
                  </small>
                )}
                {scopes.map((scope, index) => {
                  const saved = scope.format === "saved";
                  const file = resource?.file === "." ? asset : resource?.file;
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
                        (resource?.file && resource.format !== scope.format)) &&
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
                      <FileReadOptions
                        key={scope.format}
                        format={scope.format}
                        jsonLines={
                          scope.format === "json" &&
                          readingPaths(scope.path).every((path) =>
                            (path === "." ? file : path)
                              ?.toLowerCase()
                              .endsWith(".jsonl"),
                          )
                        }
                        options={scope.options}
                        change={(options) =>
                          changeScope(scope.key, { options })
                        }
                      />
                    </fieldset>
                  );
                })}
                {multiple ? (
                  addRangeButton
                ) : (
                  <SettingsSection
                    title="场景读取范围"
                    value={first.id || "main"}
                    open={Boolean(record && record.default_source !== "main")}
                  >
                    <small>
                      场景用这个名字选一组文件。只读一组时，保留{" "}
                      <code>main</code> 即可。
                    </small>
                    {scopeNameField(first)}
                    {addRangeButton}
                  </SettingsSection>
                )}
                <div className="dataset-resource-meta">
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
              </SettingsSection>
            </>
          )}
          {operation.error && (
            <div role="alert" className="notice error">
              {operation.error.message}
            </div>
          )}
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
