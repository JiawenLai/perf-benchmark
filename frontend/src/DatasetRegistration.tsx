import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import { api } from "./api";
import { ErrorMessage } from "./components";
import { SearchablePicker } from "./PresetFields";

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
  asset: string | null;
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

type Scope = {
  key: number;
  id: string;
  format: keyof typeof BUILDERS;
  path: string;
  split: string;
  recursive: boolean;
  options: string;
};

function draftScope(key: number, id: string, source?: Source): Scope {
  const dataset = source?.dataset ?? "json";
  const format = Object.hasOwn(BUILDERS, dataset)
    ? (dataset as Scope["format"])
    : "saved";
  const files = source?.data_files;
  return {
    key,
    id,
    format,
    split: source?.split ?? "train",
    path:
      (Array.isArray(files) ? files.join("\n") : files) ??
      (format === "saved" ? dataset : "."),
    recursive: source?.recursive ?? false,
    options: source?.load_kwargs
      ? JSON.stringify(source.load_kwargs, null, 2)
      : "",
  };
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
  record,
  catalog,
  finish,
  close,
}: {
  asset: string | null;
  record?: DatasetRegistration;
  catalog: DatasetCatalog;
  finish: (message: string) => void;
  close: () => void;
}) {
  const hub = asset === null;
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();
  const pluginField = useId();
  const defaultScopeId = useId();
  const [name, setName] = useState(record?.display_name ?? asset ?? "");
  const [plugin, setPlugin] = useState(record?.normalization.plugin ?? "");
  const [settings, setSettings] = useState(
    record && Object.keys(record.normalization.settings).length
      ? JSON.stringify(record.normalization.settings, null, 2)
      : "",
  );
  const [scopes, setScopes] = useState(() =>
    record
      ? Object.entries(record.sources).map(([id, source], key) =>
          draftScope(key, id, source),
        )
      : [hub ? { ...draftScope(0, "main"), path: "" } : draftScope(0, "main")],
  );
  const nextKey = useRef(scopes.length);
  const [defaultKey, setDefaultKey] = useState(
    () =>
      scopes.find((scope) => scope.id === record?.default_source)?.key ??
      scopes[0].key,
  );
  const [removing, setRemoving] = useState(false);

  useEffect(() => {
    dialog.current?.showModal();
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
        throw new Error("请从列表中选择 Normalization 插件。");
      const sources = Object.fromEntries(
        scopes.map((scope) => {
          const scopeName = scope.id.trim();
          const path = scope.path.trim();
          const source: Source = {
            dataset: hub || scope.format === "saved" ? path : scope.format,
            split: scope.split.trim(),
          };
          if (!hub && scope.format !== "saved") {
            const files = path
              .split("\n")
              .map((line) => line.trim())
              .filter(Boolean);
            source.data_files = files.length === 1 ? files[0] : files;
            if (scope.recursive) source.recursive = true;
          }
          if (scope.options.trim())
            source.load_kwargs = jsonSettings(
              scope.options,
              `${scopeName} 的读取参数`,
            );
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
          display_name: name.trim(),
          sources,
          default_source: (
            scopes.find(({ key }) => key === defaultKey) ?? scopes[0]
          ).id.trim(),
          normalization: {
            plugin,
            settings: jsonSettings(settings, "Normalization 参数"),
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

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!operation.isPending) operation.mutate(removing ? "delete" : "save");
  }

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
      <h2 id={title}>
        {record
          ? "编辑数据集登记"
          : hub
            ? "登记 Hugging Face 数据集"
            : "登记数据集"}
      </h2>
      {asset && (
        <p className="muted">
          <code>
            {catalog.root}/{asset}
          </code>
        </p>
      )}
      <form className="dataset-registration-form" onSubmit={submit}>
        {removing ? (
          <p>
            注销「{record?.display_name}
            」后，它将从场景的数据集列表移除。已上传的文件会保留。
          </p>
        ) : (
          <>
            <div className="dataset-registration-row">
              <label>
                显示名称
                <input
                  required
                  maxLength={160}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              </label>
              <div>
                <label htmlFor={pluginField}>Normalization 插件</label>
                <SearchablePicker
                  id={pluginField}
                  name="normalization"
                  required
                  choices={catalog.normalizations.map((name) => ({
                    value: name,
                    label: name,
                  }))}
                  listLabel="已安装的 Normalization 插件"
                  placeholder="搜索插件 ID"
                  value={plugin}
                  onValueChange={setPlugin}
                  noMatches="没有匹配的 Normalization 插件。"
                />
              </div>
            </div>
            {record && (
              <small className="muted">
                登记 ID <code>{record.id}</code>
              </small>
            )}
            <div className="dataset-registration-heading">
              <h3>读取范围</h3>
              <button
                type="button"
                onClick={() => {
                  const key = nextKey.current++;
                  const next = draftScope(key, "");
                  setScopes([
                    ...scopes,
                    hub ? { ...next, path: scopes[0].path } : next,
                  ]);
                }}
              >
                添加范围
              </button>
            </div>
            {scopes.map((scope, index) => {
              const saved = !hub && scope.format === "saved";
              return (
                <fieldset className="dataset-scope" key={scope.key}>
                  <legend>范围 {index + 1}</legend>
                  <div className="dataset-registration-row">
                    <label>
                      范围名称
                      <input
                        required
                        maxLength={48}
                        pattern="[A-Za-z0-9][A-Za-z0-9_\-]*"
                        value={scope.id}
                        onChange={(e) =>
                          changeScope(scope.key, { id: e.target.value })
                        }
                        placeholder="例如 train"
                      />
                    </label>
                    <label>
                      Loader split
                      <input
                        required
                        value={scope.split}
                        onChange={(e) =>
                          changeScope(scope.key, { split: e.target.value })
                        }
                      />
                    </label>
                  </div>
                  {!hub && (
                    <label>
                      数据格式
                      <select
                        value={scope.format}
                        onChange={(e) =>
                          changeScope(scope.key, {
                            format: e.target.value as Scope["format"],
                            options: "",
                            recursive: false,
                          })
                        }
                      >
                        {Object.entries(BUILDERS).map(([key, label]) => (
                          <option key={key} value={key}>
                            {label}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                  <label>
                    {hub
                      ? "Hugging Face 仓库 ID"
                      : saved
                        ? "保存目录"
                        : "文件或目录"}
                    {hub || saved ? (
                      <input
                        required
                        value={scope.path}
                        placeholder={hub ? "owner/name" : "."}
                        onChange={(e) =>
                          changeScope(scope.key, { path: e.target.value })
                        }
                      />
                    ) : (
                      <textarea
                        required
                        rows={2}
                        value={scope.path}
                        placeholder="例如 train/rows.jsonl"
                        onChange={(e) =>
                          changeScope(scope.key, { path: e.target.value })
                        }
                      />
                    )}
                  </label>
                  {!hub && (
                    <small className="muted">
                      相对于资源目录，`.` 表示整个资源。
                      {!saved && "多条路径每行一条。"}
                    </small>
                  )}
                  <div className="dataset-scope-actions">
                    <label className="dataset-check">
                      <input
                        type="radio"
                        name={defaultScopeId}
                        checked={
                          scope.key ===
                          (scopes.some(({ key }) => key === defaultKey)
                            ? defaultKey
                            : scopes[0].key)
                        }
                        onChange={() => setDefaultKey(scope.key)}
                      />
                      默认范围
                    </label>
                    {!hub && !saved && (
                      <label className="dataset-check">
                        <input
                          type="checkbox"
                          checked={scope.recursive}
                          onChange={(e) =>
                            changeScope(scope.key, {
                              recursive: e.target.checked,
                            })
                          }
                        />
                        递归读取子目录
                      </label>
                    )}
                    {scopes.length > 1 && (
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
                    )}
                  </div>
                  {!saved && (
                    <details open={scope.options ? true : undefined}>
                      <summary>高级读取参数</summary>
                      <label>
                        load_kwargs
                        <textarea
                          rows={3}
                          value={scope.options}
                          placeholder={
                            hub
                              ? '{"name":"default","revision":"提交 ID"}'
                              : scope.format === "json"
                                ? '{"field":"data"}'
                                : "{}"
                          }
                          onChange={(e) =>
                            changeScope(scope.key, { options: e.target.value })
                          }
                        />
                      </label>
                    </details>
                  )}
                </fieldset>
              );
            })}
            <details open={settings ? true : undefined}>
              <summary>Normalization 参数</summary>
              <label>
                settings
                <textarea
                  rows={3}
                  value={settings}
                  placeholder='{"language":"en"}'
                  onChange={(e) => setSettings(e.target.value)}
                />
              </label>
            </details>
          </>
        )}
        <ErrorMessage error={operation.error} />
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
              ? "正在保存…"
              : removing
                ? "确认注销"
                : "保存登记"}
          </button>
        </div>
      </form>
    </dialog>
  );
}
