import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useLocation } from "react-router-dom";
import {
  CodeIcon,
  FileTextIcon,
  DownloadSimpleIcon,
  MagnifyingGlassIcon,
  PencilSimpleIcon,
  TrashIcon,
} from "@phosphor-icons/react";
import { api } from "./api";
import { ErrorMessage } from "./components";
import { notify } from "./operation-feedback";
import ScenarioImport from "./ScenarioImport";

interface Source {
  content: string;
  revision: string;
}
function SourceLines({ source }: { source: string }) {
  return (
    <pre className="yaml-preview" aria-label="YAML 源码">
      <code>
        {source.split("\n").map((line, i) => {
          const key = line.match(/^(\s*(?:-\s+)?)([\w.-]+:)(.*)$/);
          const parts = key?.[3].split(/(<\|[^|\n]+\|>)/);
          return (
            <span className="yaml-line" key={i}>
              <span aria-hidden="true" className="yaml-num">
                {i + 1}
              </span>
              <span
                className={
                  line.trimStart().startsWith("#") ? "yaml-comment" : undefined
                }
              >
                {key ? (
                  <>
                    {key[1]}
                    <b>{key[2]}</b>
                    {parts?.map((part, j) =>
                      part.startsWith("<|") ? (
                        <mark key={j} className="yaml-placeholder">
                          {part}
                        </mark>
                      ) : (
                        part
                      ),
                    )}
                  </>
                ) : (
                  line
                )}
              </span>
              {"\n"}
            </span>
          );
        })}
      </code>
    </pre>
  );
}

function Editor({
  name,
  title,
  dirty,
  setDirty,
  onRemove,
}: {
  name: string;
  title: string;
  dirty: boolean;
  setDirty: (v: boolean) => void;
  onRemove: () => void;
}) {
  const client = useQueryClient();
  const [source, setSource] = useState<Source | null>(null);
  const [draft, setDraft] = useState("");
  const [mode, setMode] = useState<"view" | "edit" | "delete">("view");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const [load, setLoad] = useState(0);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    setSource(null);
    setError(null);
    api<Source>("/api/control/scenario-source", controller.signal, { name })
      .then((data) => {
        if (
          typeof data.content !== "string" ||
          typeof data.revision !== "string"
        )
          throw new Error("未能读取场景源码。");
        if (!controller.signal.aborted) setSource(data);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(err);
      });
    return () => {
      mounted.current = false;
      controller.abort();
    };
  }, [name, load]);
  async function commit() {
    if (!source || busy) return;
    setBusy(true);
    setError(null);
    try {
      const deleting = mode === "delete";
      const result = await api<{ revision?: string }>(
        deleting
          ? "/api/control/remove-scenario"
          : "/api/control/update-scenario",
        undefined,
        deleting
          ? { name, revision: source.revision }
          : { name, revision: source.revision, content: draft },
      );
      if (mounted.current) {
        setDirty(false);
        setMode("view");
        if (deleting) onRemove();
        else setSource({ content: draft, revision: result.revision! });
      }
      await client.invalidateQueries({
        predicate: (q) =>
          q.queryKey[0] === "api" &&
          String(q.queryKey[1]).startsWith("/api/control/config"),
      });
      notify.success(deleting ? "场景已删除" : "场景已更新", {
        description: title,
      });
    } catch (err) {
      setError(err as Error);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="yaml-pane" aria-label="场景 YAML 编辑器">
      <header>
        <div className="yaml-filename">
          <CodeIcon size={18} />
          <span>
            {name.replace(/^preset:/, "")}
            {name.startsWith("preset:") ? ".yaml" : ""}
          </span>
        </div>
        {mode === "view" && source && (
          <div className="yaml-tools">
            <Link
              to={"/control?" + new URLSearchParams({ config: name })}
              state={{ scenarioReturn: name }}
            >
              查看启动表单
            </Link>
            <button
              onClick={() => {
                setDraft(source.content);
                setMode("edit");
                setError(null);
              }}
            >
              <PencilSimpleIcon />
              编辑
            </button>
            <button
              onClick={() => {
                setMode("delete");
                setError(null);
              }}
            >
              <TrashIcon />
              删除
            </button>
          </div>
        )}
      </header>
      {!source && !error && <p role="status">正在读取 YAML…</p>}
      {error && (
        <div className="yaml-error">
          <ErrorMessage error={error} />
          <button
            onClick={() => {
              if (!dirty || window.confirm("放弃未保存的修改并重新读取？")) {
                setDirty(false);
                setMode("view");
                setLoad((i) => i + 1);
              }
            }}
          >
            重新读取
          </button>
        </div>
      )}
      {mode === "delete" && (
        <div className="yaml-confirm">
          <strong>删除「{title}」？</strong>
          <p>场景将从启动页移除，已有任务和结果保留。</p>
          <button disabled={busy} onClick={() => setMode("view")}>
            取消
          </button>{" "}
          <button disabled={busy} onClick={commit}>
            确认删除
          </button>
        </div>
      )}
      {source &&
        (mode === "edit" ? (
          <textarea
            className="yaml-input"
            aria-label="编辑 YAML"
            autoFocus
            spellCheck={false}
            value={draft}
            disabled={busy}
            onChange={(e) => {
              setDraft(e.target.value);
              setDirty(e.target.value !== source.content);
            }}
          />
        ) : (
          <SourceLines source={source.content} />
        ))}
      {mode === "edit" && (
        <footer>
          <span>{dirty ? "有未保存的修改" : "编辑 YAML"}</span>
          <button
            disabled={busy}
            onClick={() => {
              setDirty(false);
              setMode("view");
              setError(null);
            }}
          >
            取消
          </button>
          <button
            className="primary"
            disabled={!dirty || busy || !draft.trim()}
            onClick={commit}
          >
            {busy ? "正在保存…" : "校验并保存"}
          </button>
        </footer>
      )}
    </section>
  );
}

export default function ScenarioManager({
  enabled,
  dirty,
  setDirty,
}: {
  enabled: boolean;
  dirty: boolean;
  setDirty: (v: boolean) => void;
}) {
  const [search, setSearch] = useState("");
  const { state } = useLocation();
  const [selected, setSelected] = useState<string>(
    typeof state?.selectedScenario === "string" ? state.selectedScenario : "",
  );
  const catalog = useQuery({
    queryKey: ["api", "/api/control/configs"],
    queryFn: ({ signal }) =>
      api<{ configs: string[]; titles?: Record<string, string> }>(
        "/api/control/configs",
        signal,
      ),
    enabled,
  });
  const names = catalog.data?.configs ?? [];
  const title = (name: string) => catalog.data?.titles?.[name] ?? name;
  const visible = names.filter((name) =>
    (name + " " + title(name))
      .toLowerCase()
      .includes(search.trim().toLowerCase()),
  );
  const current = (dirty ? names : visible).includes(selected)
    ? selected
    : visible[0];
  if (!enabled) return <ScenarioImport enabled={false} />;
  return (
    <div className="scenario-workspace">
      <div className="scenario-bar">
        <h2>场景管理</h2>
        <ScenarioImport enabled={enabled} />
      </div>
      <label className="scenario-search cobalt-search">
        <MagnifyingGlassIcon size={16} aria-hidden="true" />
        <input
          type="search"
          aria-label="搜索场景"
          placeholder="搜索场景名称或文件名"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </label>
      <ErrorMessage error={catalog.error} />
      {catalog.isPending && <p role="status">正在读取场景…</p>}
      <div className="scenario-split">
        <section className="scenario-ledger" aria-label="可用场景">
          <div className="ledger-head">
            <span>场景名称{catalog.data && ` · ${visible.length}`}</span>
            <span>来源</span>
          </div>
          <ul className="scenario-list">
            {visible.map((name) => (
              <li key={name}>
                <button
                  className="cobalt-list-row"
                  aria-pressed={current === name}
                  onClick={() => {
                    if (
                      current !== name &&
                      (!dirty || window.confirm("放弃当前 YAML 的未保存修改？"))
                    ) {
                      setDirty(false);
                      setSelected(name);
                    }
                  }}
                >
                  <FileTextIcon size={16} />
                  <span>{title(name)}</span>
                  <small>
                    {name.startsWith("preset:") ? "内置" : "自定义"}
                  </small>
                </button>
                <a
                  className="scenario-download"
                  href={"api/control/template?" + new URLSearchParams({ name })}
                  aria-label={`下载「${title(name)}」场景模板`}
                  download
                >
                  <DownloadSimpleIcon size={16} aria-hidden="true" />
                  下载
                </a>
              </li>
            ))}
          </ul>
          {catalog.data && !visible.length && (
            <p>
              {search ? "没有匹配的场景。" : "还没有场景，上传一个 YAML 开始。"}
            </p>
          )}
        </section>
        {current && (
          <Editor
            key={current}
            name={current}
            title={title(current)}
            dirty={dirty}
            setDirty={(v) => {
              if (v) setSelected(current);
              setDirty(v);
            }}
            onRemove={() => setSelected("")}
          />
        )}
      </div>
    </div>
  );
}
