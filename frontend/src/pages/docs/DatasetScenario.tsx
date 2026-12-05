import { useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api, ApiError, type Settings } from "../../api";
import { uploadScenario } from "../../scenario-upload";
import { loadDatasetScenarios } from "./dataset-scenario";
import type { Dataset } from "./datasets";

const controlUrl = (name: string) =>
  `./#/control?${new URLSearchParams({ config: name })}`;

export default function DatasetScenario({
  id,
  dataset,
}: {
  id: string;
  dataset: Dataset;
}) {
  const example = useQuery({
    queryKey: ["docs-example", id],
    queryFn: () => loadDatasetScenarios(id, dataset),
    retry: false,
  });
  const control = useQuery({
    queryKey: ["api", "/api/workbench"],
    queryFn: ({ signal }) => api<Settings>("/api/workbench", signal),
    refetchOnWindowFocus: "always",
  });
  const inFlight = useRef(false);
  const upload = useMutation({
    mutationFn: ({ filename, yaml }: { filename: string; yaml: string }) =>
      uploadScenario(filename, yaml),
    retry: false,
    onSettled: () => {
      inFlight.current = false;
    },
  });
  const [filename, setFilename] = useState("");
  const scenarios = example.data ?? [];
  const scenario =
    scenarios.find((item) => item.filename === filename) ?? scenarios[0];
  const preset = scenario?.preset;
  const writable = control.data?.control_enabled === true && !control.error;
  const catalog = useQuery({
    queryKey: ["api", "/api/control/configs"],
    queryFn: ({ signal }) =>
      api<{ configs: string[] }>("/api/control/configs", signal),
    enabled: writable && !!preset,
    retry: false,
    refetchOnWindowFocus: "always",
  });
  const installed =
    writable &&
    preset &&
    !catalog.error &&
    catalog.data?.configs.includes(preset)
      ? preset
      : undefined;
  const uploadName = scenario?.preset
    ? `dataset-${scenario.filename}`
    : scenario?.filename;
  const readOnly = control.data?.control_enabled === false;
  const existing =
    upload.error instanceof ApiError && upload.error.status === 409;
  const savedName = upload.data?.config ?? (existing ? uploadName : undefined);
  const importClass = installed ? "button" : "button primary";

  return (
    <section className="doc-article" aria-labelledby="dataset-run">
      <div className="doc-example-heading">
        <h2 id="dataset-run">可运行场景 YAML</h2>
        {scenario && (
          <div className="doc-example-actions">
            <a
              href={`data:application/yaml;charset=utf-8,${encodeURIComponent(scenario.yaml)}`}
              download={scenario.filename}
            >
              下载 YAML
            </a>
            {installed && (
              <a className="button primary" href={controlUrl(installed)}>
                打开工作台场景
              </a>
            )}
            {savedName && writable ? (
              <a className={importClass} href={controlUrl(savedName)}>
                {existing ? "打开同名场景" : "使用此场景"}
              </a>
            ) : (
              uploadName && (
                <button
                  className={importClass}
                  type="button"
                  disabled={!writable || upload.isPending}
                  onClick={() => {
                    if (inFlight.current) return;
                    inFlight.current = true;
                    upload.mutate({
                      filename: uploadName,
                      yaml: scenario.yaml,
                    });
                  }}
                >
                  {upload.isPending ? "正在导入…" : "导入场景"}
                </button>
              )
            )}
          </div>
        )}
      </div>
      <p>
        {preset ? (
          <>
            在数据集管理中用 <code>{id}</code> 登记资源，启动时选择这份数据。
          </>
        ) : (
          <>
            示例使用 <code>{id}</code> 适配器，导入后在启动页填写标记字段。
          </>
        )}
      </p>
      {scenarios.length > 1 && (
        <label className="doc-scenario-select">
          内置场景
          <select
            value={scenario.filename}
            disabled={upload.isPending}
            onChange={(event) => {
              setFilename(event.target.value);
              upload.reset();
            }}
          >
            {scenarios.map((item) => (
              <option key={item.filename} value={item.filename}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
      )}
      {example.isPending && <p role="status">正在加载示例…</p>}
      {example.error && <p role="alert">暂时无法读取示例 YAML。</p>}
      {readOnly && <p role="status">当前工作台为只读模式，可下载 YAML。</p>}
      {control.error && (
        <p role="status">
          暂时无法检查场景上传权限。{" "}
          <button type="button" onClick={() => void control.refetch()}>
            重新检查
          </button>
        </p>
      )}
      {preset && writable && catalog.isPending && (
        <p role="status">正在检查工作台场景…</p>
      )}
      {preset && writable && catalog.error && (
        <p role="status">
          暂时无法读取工作台场景。{" "}
          <button type="button" onClick={() => void catalog.refetch()}>
            重新检查
          </button>
        </p>
      )}
      {upload.error && <p role="alert">{upload.error.message}</p>}
      {upload.data && (
        <p role="status">
          已导入 <code>{upload.data.config}</code>。
        </p>
      )}
      {scenario && (
        <pre
          className="doc-example-yaml"
          role="region"
          aria-label="场景 YAML"
          tabIndex={0}
        >
          <code>{scenario.yaml}</code>
        </pre>
      )}
    </section>
  );
}
