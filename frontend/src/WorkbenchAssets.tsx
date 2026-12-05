import { useId, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, uploadForm } from "./api";
import AssetFilePicker from "./AssetFilePicker";
import {
  filesFromDrop,
  filesFromPicker,
  type UploadFile,
} from "./asset-upload-files";
import { ErrorMessage } from "./components";
import { notify } from "./operation-feedback";
import RegistrationDialog, {
  type DatasetAsset,
  type DatasetCatalog,
  type DatasetRegistration,
} from "./DatasetRegistration";
import "./workbench-assets.css";

type AssetCatalog = {
  root: string;
  writable: boolean;
  items: DatasetAsset[];
};
const INITIAL_TRANSFER = { loaded: 0, total: 0, rate: 0, sent: false };

function transferSize(bytes: number) {
  const units = ["B", "KiB", "MiB", "GiB"];
  const index = Math.min(3, Math.floor(Math.log2(Math.max(1, bytes)) / 10));
  return `${(bytes / 1024 ** index).toLocaleString("zh-CN", { maximumFractionDigits: 1 })} ${units[index]}`;
}

function remainingTime(seconds: number) {
  if (seconds >= 3600)
    return `${Math.floor(seconds / 3600)} 小时 ${Math.floor((seconds % 3600) / 60)} 分钟`;
  if (seconds >= 60)
    return `${Math.floor(seconds / 60)} 分钟 ${seconds % 60} 秒`;
  return `${seconds} 秒`;
}

export default function WorkbenchAssets({
  kind,
  enabled,
}: {
  kind: "tokenizers" | "datasets";
  enabled: boolean;
}) {
  const isDataset = kind === "datasets";
  const label = isDataset ? "数据集" : "Tokenizer";
  const endpoint = "/api/control/assets/" + kind;
  const query = useQuery({
    queryKey: ["api", endpoint],
    queryFn: ({ signal }) => api<AssetCatalog>(endpoint, signal),
    enabled,
  });
  const catalogEndpoint = "/api/control/datasets";
  const catalog = useQuery({
    queryKey: ["api", catalogEndpoint],
    queryFn: ({ signal }) => api<DatasetCatalog>(catalogEndpoint, signal),
    enabled: enabled && isDataset,
  });
  const [editing, setEditing] = useState<{
    asset: string;
    record?: DatasetRegistration;
  }>();
  const client = useQueryClient();
  const [name, setName] = useState("");
  const [selection, setSelection] = useState<UploadFile[]>([]);
  const [reading, setReading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [selectionError, setSelectionError] = useState("");
  const [transfer, setTransfer] = useState(INITIAL_TRANSFER);
  const [target, setTarget] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();

  function refresh() {
    void client.invalidateQueries({
      predicate: ({ queryKey: [group, path] }) =>
        group === "api" &&
        (path === endpoint ||
          path === catalogEndpoint ||
          String(path).startsWith("/api/control/config?")),
    });
  }
  const upload = useMutation({
    retry: false,
    mutationFn: (body: FormData) => {
      const started = performance.now();
      return uploadForm<{ name: string }>(
        endpoint + "/upload",
        body,
        ({ loaded, total, lengthComputable }) => {
          const elapsed = (performance.now() - started) / 1000;
          setTransfer({
            loaded,
            total: lengthComputable ? total : 0,
            rate: elapsed >= 0.5 ? loaded / elapsed : 0,
            sent: false,
          });
        },
        () => setTransfer((current) => ({ ...current, sent: true })),
      );
    },
    onSuccess: ({ name }) => {
      setName("");
      setSelection([]);
      refresh();
      notify.success(`已上传 ${name}`);
    },
  });
  const deletion = useMutation({
    retry: false,
    mutationFn: (name: string) =>
      api<{ removed: boolean }>(endpoint + "/delete", undefined, { name }),
    onSuccess: () => {
      dialog.current?.close();
      refresh();
      notify.success(`已删除 ${target}`);
    },
  });
  const busy = reading || upload.isPending || deletion.isPending;
  const writable = query.data?.writable === true;
  const registrations = isDataset ? (catalog.data?.items ?? []) : [];
  const local = query.data?.items ?? [];
  const registeredAssets = new Map(
    registrations.map((record) => [record.asset, record]),
  );
  const rows = [
    ...local.map(({ name }) => ({
      key: name,
      asset: name,
      available: true,
      record: registeredAssets.get(name),
    })),
    ...registrations
      .filter(({ asset }) => !local.some(({ name }) => name === asset))
      .map((record) => ({
        key: record.id,
        asset: record.asset,
        available: false,
        record,
      })),
  ];
  const listReady = !!query.data && (!isDataset || !!catalog.data);
  const selectionBytes = useMemo(
    () => selection.reduce((size, { file }) => size + file.size, 0),
    [selection],
  );
  const nameTaken =
    !!name.trim() && local.some((asset) => asset.name === name.trim());
  const canUpload = !busy && !!name.trim() && !!selection.length && !nameTaken;
  const { loaded, total, rate, sent } = transfer;
  const percent = sent
    ? 100
    : total
      ? Math.min(100, Math.floor((100 * loaded) / total))
      : undefined;

  async function choose(source: File[] | DataTransfer) {
    if (busy) return;
    setSelection([]);
    setSelectionError("");
    upload.reset();
    try {
      if (Array.isArray(source)) {
        setSelection(filesFromPicker(source));
      } else {
        setReading(true);
        setSelection(await filesFromDrop(source));
      }
    } catch (error) {
      setSelectionError(
        error instanceof Error && !(error instanceof DOMException)
          ? error.message
          : "无法读取所选内容，请重新选择。",
      );
    } finally {
      setReading(false);
    }
  }

  if (!enabled) return <p>当前服务仅开放查看，无法管理本地资源。</p>;
  return (
    <section className="asset-workspace">
      <header>
        <h2>{isDataset ? "数据集管理" : "Tokenizer 管理"}</h2>
        {query.data && (
          <p>
            目录 <code>{query.data.root}</code>
          </p>
        )}
      </header>
      <ErrorMessage error={query.error} />
      {isDataset && <ErrorMessage error={catalog.error} />}
      {(query.isPending || (isDataset && catalog.isPending)) && (
        <p role="status">正在读取资源…</p>
      )}
      {query.data && !writable && (
        <p role="status">此资源目录只读。请检查部署挂载和目录权限。</p>
      )}
      {writable && (
        <form
          className={dragging ? "asset-upload asset-dragging" : "asset-upload"}
          onDragOver={(event) => {
            if (!event.dataTransfer.types.includes("Files")) return;
            event.preventDefault();
            event.dataTransfer.dropEffect = busy ? "none" : "copy";
            setDragging(!busy);
          }}
          onDragLeave={(event) => {
            if (!(
              event.relatedTarget instanceof Node &&
              event.currentTarget.contains(event.relatedTarget)
            ))
              setDragging(false);
          }}
          onDrop={(event) => {
            if (!event.dataTransfer.types.includes("Files")) return;
            event.preventDefault();
            setDragging(false);
            void choose(event.dataTransfer);
          }}
          onSubmit={(event) => {
            event.preventDefault();
            if (!canUpload) return;
            const body = new FormData();
            body.append(
              "manifest",
              JSON.stringify({
                name: name.trim(),
                files: selection.map(({ path }) => path),
              }),
            );
            for (const { file } of selection) body.append("files", file);
            setTransfer(INITIAL_TRANSFER);
            upload.mutate(body);
          }}
        >
          <label>
            {isDataset ? "显示名称" : "显示名称 / 模型 ID"}
            <input
              required
              placeholder={isDataset ? "例如 openqa" : "例如 Qwen/Qwen3.5-4B"}
              value={name}
              disabled={busy}
              onChange={(event) => setName(event.target.value)}
            />
          </label>
          <small className="asset-guidance">
            可直接拖入文件或文件夹。
            {isDataset
              ? "上传后选择数据适配器，即可在兼容的压测场景中选用。"
              : "选择包含 tokenizer.json、tokenizer.model、spiece.model、vocab.txt 或 vocab.json 和 merges.txt 的目录。无需模型权重。"}
          </small>
          <div className="toolbar">
            <AssetFilePicker
              label={isDataset ? "选择数据" : "选择资源"}
              disabled={busy}
              onChoose={choose}
            />
            <button type="submit" className="primary" disabled={!canUpload}>
              {upload.isPending
                ? "正在上传…"
                : isDataset
                  ? "上传数据集"
                  : "上传 Tokenizer"}
            </button>
          </div>
          {reading && <small role="status">正在读取文件…</small>}
          {selectionError && <p role="alert">{selectionError}</p>}
          {!!selection.length && (
            <small role="status">
              已选择 {selection.length} 个文件 · {transferSize(selectionBytes)}
            </small>
          )}
          {nameTaken && <p role="status">已有同名{label}，请更换名称。</p>}
          {upload.isPending && (
            <div className="asset-upload-progress">
              <progress aria-label="上传进度" max={100} value={percent} />
              <p role="status">
                {sent
                  ? "已传输 100%，服务端正在校验并保存…"
                  : [
                      percent === undefined
                        ? transferSize(loaded)
                        : `${percent}% · ${transferSize(loaded)} / ${transferSize(total)}`,
                      rate ? `${transferSize(rate)}/s` : "测速中",
                      rate && total
                        ? `预计还需 ${remainingTime(Math.max(0, Math.ceil((total - loaded) / rate)))}`
                        : "剩余时间估算中",
                    ].join(" · ")}
              </p>
            </div>
          )}
          <ErrorMessage error={upload.error} />
        </form>
      )}
      {query.data &&
        (rows.length > 0 ? (
          <div className="table-scroll">
            <table aria-label={`${label}列表`}>
              <thead>
                <tr>
                  <th scope="col">名称</th>
                  {isDataset && <th scope="col">数据适配</th>}
                  <th scope="col">操作</th>
                </tr>
              </thead>
              <tbody>
                {rows.map(({ key, asset, available, record }) => (
                  <tr key={key}>
                    <td>
                      {record?.display_name ?? asset}
                      {record &&
                        (record.display_name !== asset || !available) && (
                          <small className="asset-row-detail muted">
                            {available ? asset : `${asset} · 资源缺失`}
                          </small>
                        )}
                    </td>
                    {isDataset && (
                      <td>
                        {record ? (
                          <>
                            {record.normalization.plugin}
                            {Object.keys(record.sources).length > 1 && (
                              <small className="asset-row-detail muted">
                                {Object.keys(record.sources).length} 个读取范围
                              </small>
                            )}
                          </>
                        ) : catalog.data ? (
                          "未登记"
                        ) : (
                          "登记状态未知"
                        )}
                      </td>
                    )}
                    <td>
                      <div className="asset-row-actions">
                        {isDataset && catalog.data && (
                          <button
                            type="button"
                            disabled={busy}
                            aria-label={`${record ? "编辑登记" : "登记"} ${record?.display_name ?? asset}`}
                            onClick={() => setEditing({ asset, record })}
                          >
                            {record ? "编辑登记" : "登记"}
                          </button>
                        )}
                        {available && (
                          <button
                            type="button"
                            className="task-delete-trigger"
                            aria-label={`删除 ${asset}`}
                            disabled={!writable || busy}
                            onClick={() => {
                              setTarget(asset);
                              deletion.reset();
                              dialog.current?.showModal();
                            }}
                          >
                            删除
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : listReady ? (
          <p>还没有{label}。</p>
        ) : null)}
      {editing && catalog.data && (
        <RegistrationDialog
          {...editing}
          resource={local.find(({ name }) => name === editing.asset)}
          catalog={catalog.data}
          close={() => setEditing(undefined)}
          finish={(message) => {
            setEditing(undefined);
            refresh();
            notify.success(message);
          }}
        />
      )}
      <dialog
        className="task-action-dialog"
        ref={dialog}
        aria-labelledby={titleId}
        onCancel={(event) => {
          if (deletion.isPending) event.preventDefault();
        }}
      >
        <h2 id={titleId}>永久删除{label}？</h2>
        <p>将删除整个资源及其中的文件。删除后无法恢复。</p>
        {isDataset && (!catalog.data || registeredAssets.has(target)) && (
          <p>如有关联的数据集登记，也会一并删除。</p>
        )}
        <p>
          <code>
            {query.data?.root}/{target}
          </code>
        </p>
        <ErrorMessage error={deletion.error} />
        <div className="toolbar">
          <button
            type="button"
            autoFocus
            disabled={deletion.isPending}
            onClick={() => dialog.current?.close()}
          >
            取消
          </button>
          <button
            type="button"
            className="task-delete-submit"
            disabled={deletion.isPending}
            onClick={() => {
              if (target && !deletion.isPending) deletion.mutate(target);
            }}
          >
            {deletion.isPending ? "正在删除…" : "确认删除"}
          </button>
        </div>
      </dialog>
    </section>
  );
}
