import { useEffect, type KeyboardEvent } from "react";
import { Link } from "react-router-dom";
import {
  ArrowRightIcon,
  ArrowUpRightIcon,
  PlayIcon,
} from "@phosphor-icons/react";
import "../menu-workspace.css";
import { isDemo } from "./DemoStatus";
import InferenceField from "./InferenceField";
import StagePipeline from "./StagePipeline";
import content from "./homepage.config.json";
import "./cobalt-home.css";
import "./home-refinement.css";

function moveMenuFocus(event: KeyboardEvent<HTMLDivElement>) {
  if (
    ![
      "ArrowUp",
      "ArrowDown",
      "ArrowLeft",
      "ArrowRight",
      "Home",
      "End",
    ].includes(event.key)
  )
    return;
  const links = [
    ...event.currentTarget.querySelectorAll<HTMLAnchorElement>("a"),
  ];
  const current = links.indexOf(document.activeElement as HTMLAnchorElement);
  if (current < 0) return;
  event.preventDefault();
  const next =
    event.key === "Home"
      ? 0
      : event.key === "End"
        ? links.length - 1
        : (current +
            (["ArrowUp", "ArrowLeft"].includes(event.key) ? -1 : 1) +
            links.length) %
          links.length;
  links[next]?.focus();
}

export default function PlatformPage() {
  useEffect(() => {
    document.title = content.pageTitle;
  }, []);
  return (
    <main className="cobalt-platform restored-home" id="main-content">
      <header className="launch-masthead">
        <Link
          className="launch-brand"
          to="/dashboard"
          aria-label="perf-benchmark 主页"
        >
          <span className="launch-mark" aria-hidden="true">
            p<span>/</span>
          </span>
          <div>
            <strong>perf-benchmark</strong>
            <p>AI 推理性能测试</p>
          </div>
        </Link>
      </header>
      <section className="cobalt-hero launch-stage" aria-label="性能测试主页">
        <InferenceField terms={content.terms} />
        <div className="launch-home">
          <section className="launch-menu" aria-label="功能入口">
            <div className="launch-intro">
              <h1>
                {content.hero.titleLines.map((line, index) => (
                  <span key={line}>
                    {index > 0 && <br />}
                    {line}
                  </span>
                ))}
              </h1>
              <p>{content.hero.description}</p>
            </div>
            <div className="launch-actions" onKeyDown={moveMenuFocus}>
              <Link className="launch-start" to="/control">
                开始测试
                <PlayIcon size={18} aria-hidden="true" />
              </Link>
              <div className="launch-pair">
                <Link to="/runs">任务中心</Link>
                <Link to="/compare">结果对比</Link>
              </div>
              <div className="launch-pair">
                <a
                  href={content.documentation.url}
                  target="_blank"
                  rel="noreferrer"
                >
                  Docs
                  <ArrowUpRightIcon size={16} aria-hidden="true" />
                </a>
                <Link to="/settings">设置</Link>
              </div>
            </div>
            <p className="launch-footnote">
              {isDemo()
                ? "模拟环境 · 数据仅用于界面体验"
                : "从一次请求，到一组可信的结果。"}
            </p>
          </section>
        </div>
      </section>
      <section
        className="cobalt-workflow platform-container"
        aria-labelledby="workflow-title"
      >
        <div className="cobalt-workflow-heading">
          <h2 id="workflow-title">{content.workflow.title}</h2>
          <p>{content.workflow.description}</p>
        </div>
        <StagePipeline stages={content.workflow.stages} />
        <p className="cobalt-workflow-caption">{content.workflow.caption}</p>
      </section>
      <footer className="cobalt-footer platform-container">
        <span>{content.footer.label}</span>
        <a
          className="cobalt-docs-link"
          href={content.documentation.url}
          target="_blank"
          rel="noreferrer"
        >
          {content.documentation.label}
          <ArrowRightIcon size={16} />
        </a>
      </footer>
    </main>
  );
}
