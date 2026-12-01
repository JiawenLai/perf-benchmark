import { useEffect, useRef, type ReactNode } from "react";
import { useLocation, Link } from "react-router-dom";
import { ArrowLeftIcon } from "@phosphor-icons/react";
import { taskReturnHref } from "../task-routes";
import "./workbench.css";
import "../menu-workspace.css";
import { isDemo } from "./DemoStatus";

const TASK_LIST_SEARCH = "workbench.task-list-search";

function readTaskListSearch() {
  try {
    return new URLSearchParams(
      sessionStorage.getItem(TASK_LIST_SEARCH) ?? "",
    ).toString();
  } catch {
    return "";
  }
}

export function pageNavigation(href: string) {
  const [pathname, search] = href.split("?", 2);
  const detail = pathname.match(
    /^\/runs\/([^/]+)(?:\/(requests|results|trace|diagnostics))?$/,
  );
  const names: Record<string, string> = {
    "/control": "开始测试",
    "/compare": "结果对比",
    "/runs": "任务中心",
    "/settings": "设置",
  };
  const detailNames: Record<string, string> = {
    requests: "请求明细",
    results: "测试结果",
    trace: "请求 Trace",
    diagnostics: "监控与诊断",
  };
  const panel = new URLSearchParams(search).get("panel");
  const name = detail
    ? (detailNames[detail[2]] ??
      (panel === "scene"
        ? "压测现场"
        : panel === "results"
          ? "测试结果"
          : "测试详情"))
    : (names[pathname] ?? "页面");
  return { name, back: detail ? "/runs" : "/dashboard" };
}
export default function WorkbenchShell({
  children,
  focused,
}: {
  children: ReactNode;
  focused: boolean;
}) {
  const { pathname, search, state } = useLocation();
  const pagePath = pathname.replace(/\/$/, "");
  const { name, back } = pageNavigation(pagePath + search);
  const contextBack = taskReturnHref(pagePath, search, state?.taskReturn);
  const scenarioReturn =
    pagePath === "/control" && typeof state?.scenarioReturn === "string"
      ? state.scenarioReturn
      : undefined;
  const monitorBack =
    pagePath === "/settings" &&
    typeof state?.monitorReturn === "string" &&
    /^\/runs\/[^/?#\\]+(?:\/(?:results|diagnostics))?(?:\?[^#]*)?$/.test(
      state.monitorReturn,
    )
      ? (state.monitorReturn as string)
      : undefined;
  const backLabel = scenarioReturn
    ? "返回场景管理"
    : monitorBack
      ? "返回任务监控"
      : contextBack
        ? `返回${pageNavigation(contextBack).name}`
        : back === "/runs"
          ? "返回任务中心"
          : "返回首页";
  const taskListSearch = useRef(readTaskListSearch());
  useEffect(() => {
    if (pagePath !== "/runs") return;
    taskListSearch.current = new URLSearchParams(search).toString();
    try {
      sessionStorage.setItem(TASK_LIST_SEARCH, taskListSearch.current);
    } catch {
      // Keep the last list view for this mounted workbench.
    }
  }, [pagePath, search]);
  useEffect(() => {
    document.title = `${name} · perf-benchmark`;
  }, [name]);
  return (
    <div
      className={`workbench-page menu-workspace ${focused ? "workbench-detail" : ""}`}
    >
      <a
        className="skip-link"
        href="#main-content"
        onClick={(event) => {
          event.preventDefault();
          document.getElementById("main-content")?.focus();
        }}
      >
        跳到主要内容
      </a>
      <header className="workbench-masthead">
        <div className="workbench-masthead-inner">
          <Link
            className="workbench-brand"
            to="/dashboard"
            aria-label="perf-benchmark 主页"
          >
            <span className="workbench-brand-mark" aria-hidden="true">
              p<span>/</span>
            </span>
            <strong>perf-benchmark</strong>
          </Link>
          <span className="function-brand">
            {isDemo() ? "模拟环境 · 仅供界面体验" : "AI 推理性能测试"}
          </span>
        </div>
      </header>
      <div className="function-heading">
        <Link
          className="page-back"
          to={
            (scenarioReturn ? "/settings?tab=scenarios" : undefined) ??
            monitorBack ??
            contextBack ?? {
              pathname: back,
              search: back === "/runs" ? taskListSearch.current : "",
            }
          }
          state={
            scenarioReturn
              ? { selectedScenario: scenarioReturn }
              : monitorBack
                ? { taskReturn: state?.taskReturn, showDiagnostics: true }
                : undefined
          }
        >
          <ArrowLeftIcon size={16} aria-hidden="true" />
          <span>{backLabel}</span>
        </Link>
        <h1 className="function-name">{name}</h1>
      </div>
      <main
        key={pathname}
        id="main-content"
        tabIndex={-1}
        className="workbench-main"
      >
        {children}
      </main>
    </div>
  );
}
