import { StrictMode, Suspense, lazy, useEffect } from "react";
import { createRoot } from "react-dom/client";
import {
  HashRouter,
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
import { MotionConfig } from "framer-motion";
import WorkbenchShell from "./platform/WorkbenchShell";
import { OperationToaster } from "./operation-feedback";
import "./styles.css";
import "@fontsource-variable/familjen-grotesk";
import "@fontsource-variable/ibm-plex-sans";
import "@fontsource-variable/jetbrains-mono";
import "./platform/platform.css";
import "./platform/cobalt-tokens.css";
import "./platform/cobalt-workbench.css";
import "./workspace-flow.css";

const PlatformPage = lazy(() => import("./platform/PlatformPage"));
const Docs = lazy(() => import("./pages/Docs"));
const Runs = lazy(() => import("./pages/Runs"));
const Run = lazy(() => import("./pages/Run"));
const RunDetail = lazy(() => import("./pages/RunDetail"));
const Requests = lazy(() => import("./pages/Requests"));
const Compare = lazy(() => import("./pages/Compare"));
const Control = lazy(() => import("./pages/Control"));
const Preferences = lazy(() => import("./pages/Preferences"));
const settingsKey = ["api", "/api/workbench"];

function App() {
  const location = useLocation();
  const dashboard = location.pathname === "/dashboard";
  const settings = useQuery({
    queryKey: settingsKey,
    queryFn: ({ signal }) => api<Settings>("/api/workbench", signal),
    enabled: !dashboard && location.pathname !== "/",
    refetchOnWindowFocus: "always",
  });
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
    if (!dashboard && location.pathname !== "/")
      void client.refetchQueries(
        { queryKey: settingsKey, exact: true, type: "active" },
        { cancelRefetch: false },
      );
  }, [client, dashboard, location.pathname]);
  if (dashboard) {
    return (
      <Suspense fallback={<div role="status">正在加载平台概览…</div>}>
        <PlatformPage />
      </Suspense>
    );
  }
  return (
    <WorkbenchShell focused={focusedRun}>
      {settings.error && (
        <section className="service-recovery" aria-label="结果服务连接">
          <ErrorMessage error={settings.error} />
          <button
            disabled={settings.isFetching}
            onClick={() => void settings.refetch()}
          >
            {settings.isFetching ? "正在连接…" : "重新连接服务"}
          </button>
        </section>
      )}
      <Suspense
        fallback={
          <div className="panel empty" role="status">
            正在加载页面…
          </div>
        }
      >
        <Routes>
          <Route path="/" element={<Navigate to="/dashboard" replace />} />
          <Route
            path="/runs"
            element={<Runs controlEnabled={settings.data?.control_enabled} />}
          />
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
            path="/settings"
            element={<Preferences settings={settings.data} />}
          />
          <Route
            path="/control"
            element={<Control settings={settings.data} />}
          />
          <Route
            path="*"
            element={
              <div className="empty">
                页面不存在。请通过左上角“返回”回到首页。
              </div>
            }
          />
        </Routes>
      </Suspense>
    </WorkbenchShell>
  );
}
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {window.location.pathname.endsWith("/docs") ? (
      <Suspense fallback={<div role="status">正在加载文档…</div>}>
        <Docs />
      </Suspense>
    ) : (
      <MotionConfig reducedMotion="user">
        <QueryClientProvider client={queryClient}>
          <HashRouter>
            <App />
            <OperationToaster />
          </HashRouter>
        </QueryClientProvider>
      </MotionConfig>
    )}
  </StrictMode>,
);
