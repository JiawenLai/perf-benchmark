import { useEffect, useRef, useState, type ReactNode } from "react";
import type { ArticleHeading } from "./articles";

export default function PageContents({
  headings,
  children,
}: {
  headings: ArticleHeading[];
  children: ReactNode;
}) {
  const article = useRef<HTMLDivElement>(null);
  const [active, setActive] = useState("");

  useEffect(() => {
    function jumpToHash() {
      let id: string;
      try {
        id = decodeURIComponent(location.hash.slice(1));
      } catch {
        return;
      }
      setActive(id);
      const target = document.getElementById(id);
      if (target && article.current?.contains(target)) target.scrollIntoView();
    }
    jumpToHash();
    window.addEventListener("hashchange", jumpToHash);
    return () => window.removeEventListener("hashchange", jumpToHash);
  }, [headings]);

  const entries = headings.filter(({ level }) => level > 1);
  const links = (
    <ul>
      {entries.map(({ id, title, level }) => (
        <li key={id} className={`doc-toc-level-${level}`}>
          <a
            href={`#${encodeURIComponent(id)}`}
            aria-current={active === id ? "location" : undefined}
          >
            {title}
          </a>
        </li>
      ))}
    </ul>
  );

  return (
    <div
      className={`wide-container docs-content${entries.length ? " doc-page-grid" : ""}`}
    >
      <div ref={article} className="doc-page-body">
        {entries.length > 0 && (
          <details className="doc-toc-inline">
            <summary>本页目录</summary>
            <nav aria-label="本页目录">{links}</nav>
          </details>
        )}
        {children}
      </div>
      {entries.length > 0 && (
        <nav className="doc-page-toc" aria-label="本页目录">
          <strong>本页目录</strong>
          {links}
        </nav>
      )}
    </div>
  );
}
