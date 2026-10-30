import { Link, NavLink } from "react-router-dom";
import { ArrowUpRightIcon } from "@phosphor-icons/react";
import DemoStatus, { isDemo } from "./DemoStatus";
import brandMark from "./brand-mark.svg";

const destinations = [
  { to: "/dashboard", label: "平台概览" },
  { to: "/runs", label: "测试中心" },
  { to: "/compare", label: "结果对比" },
];

export default function PlatformHeader() {
  return (
    <>
      <header className="platform-header lp:sticky lp:top-0 lp:z-40">
        <div className="platform-container lp:flex lp:h-20 lp:items-center lp:justify-between lp:gap-6">
          <Link
            to="/dashboard"
            aria-label="perf-benchmark 平台概览"
            className="platform-brand lp:flex lp:items-center lp:gap-3"
          >
            <img
              className="platform-mark"
              src={brandMark}
              alt=""
              width={32}
              height={32}
            />
            <span className="lp:text-base lp:font-semibold lp:tracking-tight">
              perf-benchmark
              {isDemo() && <span className="platform-demo-badge">模拟</span>}
              <span className="platform-brand-description lp:ml-3 lp:text-xs lp:font-normal">
                AI 推理性能测试
              </span>
            </span>
          </Link>
          <nav aria-label="主导航" className="lp:flex lp:items-center lp:gap-8">
            {destinations.map(({ to, label }) => (
              <NavLink key={to} to={to} className="platform-route">
                <span className="platform-route-label">{label}</span>
              </NavLink>
            ))}
            <NavLink to="/control" className="platform-cta">
              开始性能测试 <ArrowUpRightIcon size={18} aria-hidden="true" />
            </NavLink>
          </nav>
        </div>
      </header>
      <DemoStatus />
    </>
  );
}
