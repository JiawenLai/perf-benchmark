import { Children, useState, type CSSProperties, type ReactNode } from "react";
import type { DisplayPreference } from "./display-preferences";
import "./menu-workspace.css";
export default function ChartPages({
  children,
  preference,
  label,
}: {
  children: ReactNode;
  preference: DisplayPreference;
  label: string;
}) {
  const items = Children.toArray(children);
  const [requested, setPage] = useState(0);
  const columns = preference.columns;
  const capacity = preference.rows * columns;
  const pages = Math.max(1, Math.ceil(items.length / capacity));
  const page = Math.min(requested, pages - 1);
  return (
    <section aria-label={label}>
      {pages > 1 && (
        <p className="chart-page-summary" role="status">
          共 {items.length} 张图表，第 {page + 1} / {pages} 页
        </p>
      )}
      <div
        className="configured-chart-grid"
        data-columns={columns}
        style={{ "--chart-columns": columns } as CSSProperties}
      >
        {items.slice(page * capacity, (page + 1) * capacity)}
      </div>
      {!items.length && (
        <p className="empty">此视图未选择图表或指标，可在设置中调整。</p>
      )}
      {pages > 1 && (
        <div className="chart-pagination">
          <button disabled={!page} onClick={() => setPage(page - 1)}>
            上一页图表
          </button>
          <span>
            {page + 1} / {pages}
          </span>
          <button
            disabled={page === pages - 1}
            onClick={() => setPage(page + 1)}
          >
            下一页图表
          </button>
        </div>
      )}
    </section>
  );
}
