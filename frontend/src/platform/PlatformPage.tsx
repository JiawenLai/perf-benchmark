import { Fragment, useEffect } from "react";
import { MotionConfig } from "framer-motion";
import { ArrowUpRightIcon, ArrowRightIcon } from "@phosphor-icons/react";
import { Link } from "react-router-dom";
import DemoDashboard from "./DemoDashboard";
import PlatformHeader from "./PlatformHeader";
import InferenceField from "./InferenceField";
import StagePipeline from "./StagePipeline";
import content from "./homepage.config.json";
import "@fontsource-variable/familjen-grotesk";
import "@fontsource-variable/ibm-plex-sans";
import "./cobalt-home.css";

export default function PlatformPage() {
  useEffect(() => {
    const previous = document.title;
    document.title = content.pageTitle;
    return () => {
      document.title = previous;
    };
  }, []);
  return (
    <MotionConfig reducedMotion="user">
      <div className="platform-page cobalt-platform">
        <a
          className="skip-link"
          href="#platform-main"
          onClick={(event) => {
            event.preventDefault();
            document.getElementById("platform-main")?.focus();
          }}
        >
          跳到主要内容
        </a>
        <PlatformHeader />
        <main id="platform-main" tabIndex={-1} className="cobalt-main">
          <section className="cobalt-hero" aria-labelledby="hero-title">
            <InferenceField terms={content.terms} />
            <div className="platform-container cobalt-hero-content">
              <div className="cobalt-copy">
                <h1 id="hero-title">
                  {content.hero.titleLines.map((line, index) => (
                    <Fragment key={index}>
                      {index > 0 && <br />}
                      <span>{line}</span>
                    </Fragment>
                  ))}
                </h1>
                <p>{content.hero.description}</p>
                <div className="cobalt-hero-actions">
                  <Link
                    to={content.hero.primaryAction.to}
                    className="platform-cta"
                  >
                    {content.hero.primaryAction.label}
                    <ArrowUpRightIcon size={18} aria-hidden="true" />
                  </Link>
                  <Link
                    to={content.hero.secondaryAction.to}
                    className="cobalt-secondary"
                  >
                    {content.hero.secondaryAction.label}
                    <ArrowRightIcon size={17} aria-hidden="true" />
                  </Link>
                </div>
              </div>
            </div>
          </section>
          <section
            id="workflow"
            className="cobalt-workflow platform-container"
            aria-labelledby="workflow-title"
          >
            <header className="cobalt-workflow-heading">
              <h2 id="workflow-title">{content.workflow.title}</h2>
              <p>{content.workflow.description}</p>
            </header>
            <StagePipeline stages={content.workflow.stages} />
            <p className="cobalt-workflow-caption">
              {content.workflow.caption}
            </p>
          </section>
          <section className="cobalt-preview-section" aria-label="交互演示">
            <div className="platform-container">
              <section
                id="preview"
                tabIndex={-1}
                aria-label="实时性能图表预览"
                className="cobalt-demo-shell"
              >
                <DemoDashboard />
                <p className="cobalt-demo-note">{content.preview.note}</p>
              </section>
            </div>
          </section>
        </main>
        <footer className="platform-container cobalt-footer">
          <span>{content.footer.label}</span>
          <nav aria-label="页脚导航">
            <a
              className="cobalt-docs-link"
              href={content.documentation.url}
              target="_blank"
              rel="noreferrer"
            >
              {content.documentation.label}
              <ArrowUpRightIcon size={16} aria-hidden="true" />
            </a>
            {content.footer.links.map((link) => (
              <Link key={link.to} to={link.to}>
                {link.label}
              </Link>
            ))}
          </nav>
        </footer>
      </div>
    </MotionConfig>
  );
}
