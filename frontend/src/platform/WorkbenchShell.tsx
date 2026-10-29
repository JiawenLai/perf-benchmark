import { useEffect, type ReactNode } from "react";
import { useLocation, Link } from "react-router-dom";
import { motion } from "framer-motion";
import { HouseIcon, CaretRightIcon } from "@phosphor-icons/react";
import PlatformHeader from "./PlatformHeader";
import "./workbench.css";

export default function WorkbenchShell({
  children,
  focused,
}: {
  children: ReactNode;
  focused: boolean;
}) {
  const { pathname } = useLocation();
  const section =
    pathname === "/control"
      ? "启动测试"
      : pathname === "/compare"
        ? "结果对比"
        : pathname === "/runs"
          ? "测试中心"
          : pathname.endsWith("/requests")
            ? "请求明细"
            : pathname.endsWith("/trace")
              ? "请求 Trace"
              : pathname.endsWith("/diagnostics")
                ? "监控与诊断"
                : pathname.endsWith("/results")
                  ? "完整结果"
                  : "测试详情";
  useEffect(() => {
    document.title = `${section} · perf-benchmark`;
  }, [section]);
  return (
    <div
      className={`workbench-page lp:min-h-screen lp:bg-black lp:text-white ${focused ? "workbench-detail" : ""}`}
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
      <PlatformHeader />
      <motion.main
        key={pathname}
        id="main-content"
        tabIndex={-1}
        className="workbench-main"
        initial={false}
        animate={{ opacity: 1 }}
        transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
      >
        <div className="workspace-context lp:mb-8 lp:flex lp:items-center lp:justify-between lp:gap-4 lp:text-xs lp:text-muted">
          <div className="lp:flex lp:items-center lp:gap-3">
            <Link to="/dashboard" aria-label="返回平台概览">
              <HouseIcon size={16} />
            </Link>
            <CaretRightIcon size={12} aria-hidden="true" />
            <span>{section}</span>
          </div>
          <span className="lp:hidden lp:sm:inline">
            汇总长期保留 · 请求明细保留七天
          </span>
        </div>
        {children}
      </motion.main>
      <footer className="workspace-footer">
        <span>perf-benchmark / AI 推理性能测试</span>
        <Link to="/dashboard">返回平台概览</Link>
      </footer>
    </div>
  );
}
