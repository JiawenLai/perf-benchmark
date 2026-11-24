import { useEffect, type ReactNode } from "react";
import { useLocation, Link } from "react-router-dom";
import { ArrowLeftIcon } from "@phosphor-icons/react";
import "./workbench.css";
import "../menu-workspace.css";
import { isDemo } from "./DemoStatus";
export function pageNavigation(pathname: string) {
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
  return { name, back: "/dashboard" };
}
export default function WorkbenchShell({
  children,
  focused,
}: {
  children: ReactNode;
  focused: boolean;
}) {
  const { pathname } = useLocation();
  const pagePath = pathname.replace(/\/$/, "");
  const { name, back } = pageNavigation(pagePath);
  const settingsPage = pagePath === "/settings";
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
      <div
        className={
          settingsPage
            ? "function-heading settings-heading"
            : "function-heading"
        }
      >
        <Link className="page-back" to={back} aria-label="返回首页">
          <ArrowLeftIcon size={16} aria-hidden="true" />
          <span>返回</span>
        </Link>
        {settingsPage ? (
          <h1 className="function-name">{name}</h1>
        ) : (
          <p className="function-name">{name}</p>
        )}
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
