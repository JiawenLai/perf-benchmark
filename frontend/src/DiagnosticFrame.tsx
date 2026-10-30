import { useEffect, useState } from "react";
import { isDemo } from "./platform/DemoStatus";

function Frame({ url, title }: { url: string; title: string }) {
  const [state, setState] = useState<"loading" | "slow" | "loaded">("loading");
  useEffect(() => {
    if (state !== "loading") return;
    const timer = setTimeout(() => setState("slow"), 15_000);
    return () => clearTimeout(timer);
  }, [state]);
  return (
    <>
      {state !== "loaded" && (
        <p role="status" className="diagnostic-status muted">
          {state === "slow"
            ? "监控页面仍在加载，可稍候或重新加载。"
            : "正在加载运行监控…"}
        </p>
      )}
      <iframe
        className="diagnostic-frame"
        src={url}
        title={title}
        onLoad={() => setState("loaded")}
      />
    </>
  );
}

export function DiagnosticScopeNote({ sessionId }: { sessionId?: string }) {
  return (
    <p
      className="diagnostic-scope muted"
      data-diagnostic-scope="run-trial-time"
    >
      Grafana 诊断按 Run、Trial 和时段跳转。Session 不是 Grafana
      变量，会话身份只在工作台请求记录中。
      {sessionId ? `当前会话：${sessionId}。` : null}
    </p>
  );
}

export default function DiagnosticFrame({
  url,
  title,
  unavailable,
}: {
  url?: string;
  title: string;
  unavailable: string;
}) {
  const [revision, setRevision] = useState(0);
  const [visible, setVisible] = useState(!document.hidden);
  useEffect(() => {
    const changed = () => setVisible(!document.hidden);
    document.addEventListener("visibilitychange", changed);
    return () => document.removeEventListener("visibilitychange", changed);
  }, []);
  if (!url)
    return (
      <p className="diagnostic-empty empty" role="status">
        {unavailable}
      </p>
    );
  const embedded = new URL(url, window.location.href);
  embedded.searchParams.set("kiosk", "1");
  embedded.searchParams.set("theme", "light");
  return (
    <div className="diagnostic-view" data-demo={isDemo()}>
      <div className="diagnostic-toolbar toolbar">
        <span className="diagnostic-login-note muted">
          {isDemo()
            ? "当前为模拟监控，无需登录；未连接真实监控服务。"
            : "首次打开请使用管理员提供的 Grafana 账号在下方登录。"}
        </span>
        <button onClick={() => setRevision((value) => value + 1)}>
          重新加载监控页面
        </button>
      </div>
      {visible ? (
        <Frame
          key={`${embedded.href}-${revision}`}
          url={embedded.href}
          title={title}
        />
      ) : (
        <p role="status" className="diagnostic-status muted">
          页面暂未显示，已暂停加载监控。
        </p>
      )}
    </div>
  );
}
