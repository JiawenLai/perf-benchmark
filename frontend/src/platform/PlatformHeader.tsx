import { useEffect, useId, useRef, useState } from "react";
import { Link, NavLink } from "react-router-dom";
import DemoStatus, { isDemo } from "./DemoStatus";
import brandMark from "./brand-mark.svg";
import {
  ArrowUpRightIcon,
  ListIcon,
  XIcon,
  SquaresFourIcon,
  StackIcon,
  ChartBarIcon,
  CaretRightIcon,
} from "@phosphor-icons/react";

const destinations = [
  { to: "/dashboard", label: "平台概览", icon: SquaresFourIcon },
  { to: "/runs", label: "测试中心", icon: StackIcon },
  { to: "/compare", label: "结果对比", icon: ChartBarIcon },
];

export default function PlatformHeader() {
  const menu = useRef<HTMLDialogElement>(null);
  const menuId = useId();
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const desktop = window.matchMedia("(min-width: 768px)");
    const close = () => {
      if (desktop.matches) menu.current?.close();
    };
    desktop.addEventListener("change", close);
    return () => desktop.removeEventListener("change", close);
  }, []);
  const links = destinations.map(({ to, label, icon: Icon }) => (
    <NavLink
      key={to}
      to={to}
      className="platform-route"
      onClick={() => menu.current?.close()}
    >
      <Icon size={20} className="platform-route-icon" aria-hidden="true" />
      <span className="platform-route-label">{label}</span>
      <CaretRightIcon
        size={16}
        className="platform-route-chevron"
        aria-hidden="true"
      />
    </NavLink>
  ));
  const start = (
    <NavLink
      to="/control"
      className="platform-cta"
      onClick={() => menu.current?.close()}
    >
      开始性能测试 <ArrowUpRightIcon size={18} aria-hidden="true" />
    </NavLink>
  );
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
              <span className="platform-brand-description lp:ml-3 lp:hidden lp:text-xs lp:font-normal lp:lg:inline">
                AI 推理性能测试
              </span>
            </span>
          </Link>
          <nav
            aria-label="主导航"
            className="lp:hidden lp:items-center lp:gap-8 lp:md:flex"
          >
            {links}
            {start}
          </nav>
          <button
            className="platform-icon-button lp:md:hidden"
            aria-label="打开导航"
            aria-haspopup="dialog"
            aria-expanded={open}
            aria-controls={menuId}
            onClick={() => {
              menu.current?.showModal();
              setOpen(true);
            }}
          >
            <ListIcon size={24} />
          </button>
        </div>
      </header>
      <DemoStatus />
      <dialog
        ref={menu}
        id={menuId}
        className="platform-menu"
        aria-label="平台导航"
        onClose={() => setOpen(false)}
        onClick={(event) => {
          if (
            event.target === event.currentTarget &&
            event.clientX < event.currentTarget.getBoundingClientRect().left
          )
            menu.current?.close();
        }}
      >
        <div className="platform-menu-head">
          <Link
            className="platform-menu-brand"
            to="/dashboard"
            onClick={() => menu.current?.close()}
          >
            <img
              className="platform-mark"
              src={brandMark}
              alt=""
              width={32}
              height={32}
            />
            <span>perf-benchmark</span>
          </Link>
          <button
            className="platform-menu-close"
            aria-label="关闭导航"
            onClick={() => menu.current?.close()}
          >
            <XIcon size={20} />
          </button>
        </div>
        <nav aria-label="移动端平台导航" className="platform-menu-navigation">
          <div className="platform-menu-links">{links}</div>
          <div className="platform-menu-footer">{start}</div>
        </nav>
      </dialog>
    </>
  );
}
