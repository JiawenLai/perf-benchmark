import { Link } from "react-router-dom";
import "./task-detail.css";

type Destination = "scene" | "results" | "requests" | "trace" | "diagnostics";
type Props = {
  hrefs: Record<Destination, string>;
  active: Destination;
};
const groups: { name: string; destinations: [Destination, string][] }[] = [
  {
    name: "概览",
    destinations: [
      ["scene", "压测现场"],
      ["results", "测试结果"],
    ],
  },
  {
    name: "请求",
    destinations: [
      ["requests", "请求明细"],
      ["trace", "请求 Trace"],
    ],
  },
  { name: "诊断", destinations: [["diagnostics", "资源诊断"]] },
];

export default function TaskNavigation({ hrefs, active }: Props) {
  return (
    <nav className="task-page-nav" aria-label="任务页面">
      {groups.map(({ name, destinations }) => (
        <div
          className="task-nav-group"
          role="group"
          aria-label={name}
          key={name}
        >
          <span className="task-nav-group-label">{name}</span>
          <div className="task-nav-destinations">
            {destinations.map(([key, label]) => (
              <Link
                key={key}
                to={hrefs[key]}
                aria-current={active === key ? "page" : undefined}
              >
                {label}
              </Link>
            ))}
          </div>
        </div>
      ))}
    </nav>
  );
}
