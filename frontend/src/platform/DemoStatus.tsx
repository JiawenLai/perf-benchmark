import { useState } from "react";
import { Link } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { CaretDownIcon } from "@phosphor-icons/react";

export const isDemo = () =>
  document.documentElement.dataset.workbenchDemo === "true";

export default function DemoStatus() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const client = useQueryClient();
  const [scenario, setScenario] = useState(
    () =>
      document.cookie.match(/(?:^|; )workbench_demo=([^;]+)/)?.[1] || "full",
  );
  if (!isDemo()) return null;
  return (
    <aside className="demo-status" aria-label="模拟环境">
      <details className="demo-menu">
        <summary>
          <span className="demo-notice">
            <strong>模拟环境</strong>
            <span>数据仅用于界面体验</span>
          </span>
          <span className="demo-menu-label">
            演示菜单
            <CaretDownIcon
              size={14}
              className="demo-menu-chevron"
              aria-hidden="true"
            />
          </span>
        </summary>
        <div className="demo-status-row">
          <label>
            查看状态
            <select
              value={scenario}
              disabled={busy}
              onChange={async (event) => {
                const next = event.target.value;
                setBusy(true);
                setError("");
                try {
                  const response = await fetch("api/demo/scenario", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ scenario: next }),
                  });
                  if (!response.ok) throw new Error("无法切换模拟状态");
                  setScenario(next);
                  await client.resetQueries();
                } catch {
                  setError("切换失败，请重试。");
                } finally {
                  setBusy(false);
                }
              }}
            >
              <option value="full">完整数据</option>
              <option value="gaps">监控缺口</option>
              <option value="empty">空列表</option>
              <option value="error">服务异常</option>
            </select>
          </label>
          <nav aria-label="模拟场景">
            <Link to="/runs/demo-baseline">基准测试</Link>
            <Link to="/runs/demo-errors/requests">失败与重试</Link>
            <Link to="/runs/demo-baseline/trace">请求时间线</Link>
            <Link to="/runs/demo-expired/requests">过期明细</Link>
            <Link to="/compare?baseline=demo-baseline&candidate=demo-candidate">
              结果对比
            </Link>
            <Link to="/control">启动 / 取消模拟测试</Link>
          </nav>
        </div>
        {error && <p role="alert">{error}</p>}
      </details>
    </aside>
  );
}
