import { StrictMode, useEffect } from "react";
import { createRoot } from "react-dom/client";
import {
  HashRouter,
  Link,
  NavLink,
  Navigate,
  Route,
  Routes,
  useLocation,
} from "react-router-dom";
import {
  QueryClientProvider,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { api, queryClient, type Settings } from "./api";
import { ErrorMessage } from "./components";
import Runs from "./pages/Runs";
import Run from "./pages/Run";
import RunDetail from "./pages/RunDetail";
import Requests from "./pages/Requests";
import Compare from "./pages/Compare";
import Control from "./pages/Control";
import "./styles.css";

function App() {
  const settings = useQuery({
    queryKey: ["settings"],
    queryFn: ({ signal }) => api<Settings>("/api/workbench", signal),
  });
  const location = useLocation();
  const focusedRun =
    /^\/runs\/[^/]+(?:\/(?:requests|results|trace|diagnostics))?$/.test(
      location.pathname,
    );
  const client = useQueryClient();
  useEffect(() => {
    const run = location.pathname.match(/^\/runs\/([^/]+)/)?.[1];
    void client.cancelQueries({
      predicate: (q) => q.queryKey[0] === "api" && !q.isActive(),
    });
    client.removeQueries({
      predicate: (q) =>
        q.queryKey[0] === "api" &&
        !q.isActive() &&
        /\/(requests|turn|attempts)\?/.test(String(q.queryKey[1])) &&
        (!run || !String(q.queryKey[1]).startsWith("/api/runs/" + run + "/")),
    });
  }, [client, location.pathname]);
  return (
    <div className={focusedRun ? "shell shell-run" : "shell"}>
      <aside className="sidebar">
        <Link className="brand" to="/runs" title="perf-benchmark 压测工作台">
          <span className="brand-mark">p/</span>
          <span>
            perf-benchmark<small>压测工作台</small>
          </span>
        </Link>
        <div className="nav-label">测试工作台</div>
        <nav aria-label="主导航">
          <NavLink to="/runs" title="测试中心">
            <svg className="nav-icon" aria-hidden="true" viewBox="0 0 24 24">
              <path d="M5 5h14v14H5zM8 9h8M8 13h8M8 16h4" />
            </svg>
            <span className="nav-text">测试中心</span>
            <span className="nav-index">01</span>
          </NavLink>
          <NavLink to="/compare" title="结果对比">
            <svg className="nav-icon" aria-hidden="true" viewBox="0 0 24 24">
              <path d="M7 4v16M17 4v16M4 8l3-3 3 3M14 16l3 3 3-3" />
            </svg>
            <span className="nav-text">结果对比</span>
            <span className="nav-index">02</span>
          </NavLink>
          <NavLink to="/control" title="启动测试">
            <svg className="nav-icon" aria-hidden="true" viewBox="0 0 24 24">
              <path d="m8 5 11 7-11 7z" />
            </svg>
            <span className="nav-text">启动测试</span>
            <span className="nav-index">03</span>
          </NavLink>
        </nav>
        <div className="sidebar-foot">
          <span className="dot" /> 结果自动保存
          <p>测试结果与运行监控</p>
          <small>
            汇总结果长期保留
            <br />
            请求明细保留七天
          </small>
        </div>
      </aside>
      <main>
        <div className="topbar">
          <span>压测工作台</span>
          <span>查看测试结果，比较性能，定位问题</span>
        </div>
        <ErrorMessage error={settings.error} />
        <Routes>
          <Route path="/" element={<Navigate to="/runs" replace />} />
          <Route path="/runs" element={<Runs />} />
          <Route
            path="/runs/:runId"
            element={<Run key={location.pathname} settings={settings.data} />}
          />
          <Route
            path="/runs/:runId/requests"
            element={
              <Requests key={location.pathname} settings={settings.data} />
            }
          />
          <Route
            path="/runs/:runId/results"
            element={
              <Run
                key={location.pathname}
                fullResults
                settings={settings.data}
              />
            }
          />
          <Route
            path="/runs/:runId/trace"
            element={
              <RunDetail
                key={location.pathname}
                kind="trace"
                settings={settings.data}
              />
            }
          />
          <Route
            path="/runs/:runId/diagnostics"
            element={
              <RunDetail
                key={location.pathname}
                kind="diagnostics"
                settings={settings.data}
              />
            }
          />
          <Route path="/compare" element={<Compare />} />
          <Route
            path="/control"
            element={<Control settings={settings.data} />}
          />
          <Route
            path="*"
            element={
              <div className="empty">
                页面不存在 · <Link to="/runs">返回测试列表</Link>
              </div>
            }
          />
        </Routes>
      </main>
    </div>
  );
}
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <HashRouter>
        <App />
      </HashRouter>
    </QueryClientProvider>
  </StrictMode>,
);
