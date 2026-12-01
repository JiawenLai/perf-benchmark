import type { ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import {
  WaveformIcon,
  ChartBarIcon,
  ListBulletsIcon,
  PulseIcon,
} from "@phosphor-icons/react";
import { taskHref, taskScope, type TaskDestination } from "./task-routes";
import "./task-navigation.css";

const destinations = [
  ["scene", "压测现场", WaveformIcon],
  ["results", "测试结果", ChartBarIcon],
  ["requests", "请求", ListBulletsIcon],
  ["diagnostics", "资源诊断", PulseIcon],
] as const;

export default function TaskNavigation({
  id,
  active,
  params,
  children,
  requestActions,
}: {
  id: string;
  active: TaskDestination;
  params: URLSearchParams;
  children: ReactNode;
  requestActions?: ReactNode;
}) {
  const location = useLocation();
  const inRequests = active === "requests" || active === "trace";
  const current = inRequests ? "requests" : active;
  const scope = taskScope(params);
  return (
    <div className="task-workspace">
      <nav className="task-sidebar workbench-rail" aria-label="任务页面">
        {destinations.map(([key, label, Icon]) => (
          <Link
            key={key}
            to={
              key === current
                ? taskHref(id, active, params)
                : taskHref(id, key, scope)
            }
            aria-current={current === key ? "page" : undefined}
          >
            <Icon size={17} aria-hidden="true" />
            {label}
          </Link>
        ))}
      </nav>
      <div className="task-workspace-content">
        {inRequests && (
          <div className="task-view-toolbar">
            <nav className="task-section-tabs" aria-label="请求视图">
              {(
                [
                  ["requests", "请求明细"],
                  ["trace", "请求 Trace"],
                ] as const
              ).map(([key, label]) => (
                <Link
                  key={key}
                  className="task-section-tab"
                  aria-current={active === key ? "page" : undefined}
                  to={taskHref(id, key, params)}
                  state={location.state}
                >
                  {label}
                </Link>
              ))}
            </nav>
            {requestActions && (
              <div className="task-view-actions">{requestActions}</div>
            )}
          </div>
        )}
        {children}
      </div>
    </div>
  );
}
