import { useEffect, type ReactNode } from "react";
import { useLocation, Link, NavLink } from "react-router-dom";
import { ArrowLeftIcon } from "@phosphor-icons/react";
import "./workbench.css";
import "../menu-workspace.css";
import { isDemo } from "./DemoStatus";
import { runListReturn } from "../workspace-navigation";
export function pageNavigation(pathname: string, search: string) {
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
  const name = detail
    ? (detailNames[detail[2]] ?? "测试详情")
    : (names[pathname] ?? "页面");
  let back = detail
    ? detail[2]
      ? `/runs/${detail[1]}`
      : runListReturn(new URLSearchParams(search))
    : "/dashboard";
  if (detail?.[2]) {
    const scope = new URLSearchParams(search);
    for (const key of [
      "section",
      "source",
      "timeline_page",
      "offset",
      "page_size",
      "attempt_offset",
    ])
      scope.delete(key);
    if (scope.size) back += `?${scope}`;
  }
  return { name, back };
}
export default function WorkbenchShell({
  children,
  focused,
}: {
  children: ReactNode;
  focused: boolean;
}) {
  const { pathname, search } = useLocation();
  const { name, back } = pageNavigation(pathname, search);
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
          to={back}
          aria-label={back === "/dashboard" ? "返回主页" : "返回上一级"}
        >
          <ArrowLeftIcon size={16} aria-hidden="true" />
          <span>
            {back === "/dashboard"
              ? "返回主页"
              : back === "/runs" || back.startsWith("/runs?")
                ? "返回任务中心"
                : "返回测试详情"}
          </span>
        </Link>
        <p className="function-name">{name}</p>
        <nav className="workspace-shortcuts" aria-label="工作区">
          {[
            ["/runs", "任务中心", "任务"],
            ["/control", "开始测试", "启动"],
            ["/compare", "结果对比", "对比"],
            ["/settings", "设置", "设置"],
          ].map(([to, label, compact]) => (
            <NavLink key={to} to={to} aria-label={label}>
              <span className="workspace-link-full" aria-hidden="true">
                {label}
              </span>
              <span className="workspace-link-compact" aria-hidden="true">
                {compact}
              </span>
            </NavLink>
          ))}
        </nav>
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
