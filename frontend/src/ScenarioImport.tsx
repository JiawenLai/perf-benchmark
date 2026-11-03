import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import {
  useMutation,
  useMutationState,
  useQueryClient,
} from "@tanstack/react-query";
import { api } from "./api";
import { notify } from "./operation-feedback";

const SCENARIO_UPLOAD_KEY = ["scenario-upload"] as const;

type ScenarioUpload = {
  name: string;
  operationId: string;
  notificationId: string;
};

type ScenarioUploadState = {
  request: ScenarioUpload | undefined;
  status: "idle" | "pending" | "success" | "error";
  result: { config: string } | undefined;
  error: Error | null;
};

export default function ScenarioImport({
  enabled,
  onImported,
}: {
  enabled: boolean;
  onImported?: (config: string) => void;
}) {
  const notificationId = useId();
  const helpId = useId();
  const client = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const pendingFile = useRef<File | null>(null);
  const nextOperation = useRef(0);
  const uploadInFlight = useRef(false);
  const [validationError, setValidationError] = useState<Error | null>(null);
  const [hiddenOperation, setHiddenOperation] = useState<string | null>(null);
  const upload = useMutation({
    mutationKey: SCENARIO_UPLOAD_KEY,
    retry: false,
    mutationFn: async (request: ScenarioUpload) => {
      const selected = pendingFile.current;
      pendingFile.current = null;
      if (!selected) throw new Error("请重新选择场景文件后上传。");
      try {
        return await api<{ config: string }>("/api/control/upload", undefined, {
          name: request.name,
          content: await selected.text(),
        });
      } catch (reason) {
        throw reason instanceof Error
          ? reason
          : new Error("上传失败，请重试。");
      }
    },
    onMutate: (request) => ({
      toastId: notify.loading("正在校验并上传场景…", {
        id: request.notificationId,
      }),
    }),
    onSuccess: (result, _request, context) => {
      notify.success("场景已导入", {
        id: context?.toastId,
        description: `${result.config} 已加入可用场景。`,
      });
      void client.invalidateQueries({
        queryKey: ["api", "/api/control/configs"],
      });
    },
    onError: (failure, _request, context) => {
      notify.error("场景上传失败", {
        id: context?.toastId,
        description: failure.message,
      });
    },
    onSettled: () => {
      pendingFile.current = null;
      uploadInFlight.current = false;
    },
  });
  const operations = useMutationState<ScenarioUploadState>({
    filters: { mutationKey: SCENARIO_UPLOAD_KEY },
    select: (mutation) => ({
      request: mutation.state.variables as ScenarioUpload | undefined,
      status: mutation.state.status,
      result: mutation.state.data as { config: string } | undefined,
      error: mutation.state.error,
    }),
  });
  const latestOperation = operations.at(-1);
  const currentOperation =
    latestOperation?.request?.operationId === hiddenOperation
      ? undefined
      : latestOperation;
  const busy = upload.isPending || latestOperation?.status === "pending";
  const error =
    validationError ??
    (currentOperation?.status === "error" ? currentOperation.error : null);
  const uploaded =
    currentOperation?.status === "success"
      ? (currentOperation.result?.config ?? "")
      : "";
  useEffect(() => {
    if (!uploaded) return;
    setFile(null);
    if (fileInput.current) fileInput.current.value = "";
  }, [uploaded]);
  function submitUpload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (
      !enabled ||
      !file ||
      uploadInFlight.current ||
      client.isMutating({ mutationKey: SCENARIO_UPLOAD_KEY }) > 0
    )
      return;
    setValidationError(null);
    if (!/\.ya?ml$/i.test(file.name) || file.size > 262144 || !file.size) {
      setValidationError(
        new Error("请选择非空的 .yaml 或 .yml 文件，最大 256 KB。"),
      );
      return;
    }
    uploadInFlight.current = true;
    pendingFile.current = file;
    upload.mutate(
      {
        name: file.name,
        operationId: `${notificationId}-${++nextOperation.current}`,
        notificationId:
          latestOperation?.request?.notificationId ?? notificationId,
      },
      { onSuccess: (result) => onImported?.(result.config) },
    );
  }
  return (
    <section className="settings-row scenario-upload-row">
      <div>
        <h2>上传场景</h2>
        <p>导入场景 YAML，校验通过后可在“开始测试”中选择。</p>
      </div>
      <div>
        <ol className="scenario-upload-steps" aria-label="场景导入步骤">
          <li data-current={!file && !busy && !uploaded}>选择文件</li>
          <li data-current={busy}>服务端校验</li>
          <li data-current={!!uploaded}>加入场景列表</li>
        </ol>
        {!enabled ? (
          <p role="status">
            当前服务为只读模式，未开放场景上传。已有结果仍可查看。
          </p>
        ) : (
          <form onSubmit={submitUpload}>
            <label>
              场景 YAML
              <input
                ref={fileInput}
                type="file"
                accept=".yaml,.yml"
                disabled={busy}
                onChange={(e) => {
                  setFile(e.target.files?.[0] ?? null);
                  setValidationError(null);
                  setHiddenOperation(
                    latestOperation?.request?.operationId ?? null,
                  );
                }}
                aria-describedby={helpId}
              />
            </label>
            {busy && (
              <p role="status">
                正在等待场景导入确认：
                {latestOperation?.request?.name ?? file?.name}
                。确认前暂不可再次上传。
              </p>
            )}
            <p id={helpId} className="scenario-upload-help">
              最大 256
              KB。相对路径以服务端场景目录为基准；数据文件需已存在于服务端。上传不会启动测试，也不会覆盖同名文件。
            </p>
            <div className="settings-save">
              <button className="primary" disabled={!file || busy}>
                {busy ? "正在校验并上传…" : "校验并上传"}
              </button>
            </div>
          </form>
        )}
        {error && (
          <div role="alert" className="notice error">
            <strong>场景导入遇到问题，请核对后重试。</strong>
            <p>{error.message}</p>
            {!file && currentOperation?.status === "error" && (
              <p>请重新选择该场景文件后重试上传。</p>
            )}
          </div>
        )}
        {uploaded && (
          <p>
            {uploaded} ·{" "}
            {onImported ? (
              <button type="button" onClick={() => onImported(uploaded)}>
                使用此场景
              </button>
            ) : (
              <Link to={`/control?config=${encodeURIComponent(uploaded)}`}>
                使用此场景开始测试
              </Link>
            )}
          </p>
        )}
      </div>
    </section>
  );
}
