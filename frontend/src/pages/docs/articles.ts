import { Marked } from "marked";

const files = import.meta.glob<string>(
  [
    "../../../../README.md",
    "../../../../docs/*.md",
    "../../../../docs/research/*.md",
    "../../../../examples/{README.md,scenarios/README.md,config-reference.yaml,quickstart-openai.yaml,dataset-headers.yaml,gateway-api-keys.yaml,sharegpt-recorded-openai.yaml}",
    "../../../../examples/{agentx-prepare,agentx-replay,trace-causal,trace-timeline,mooncake-hf-trajectory,tracelab}.yaml",
    "../../../../examples/{agenttrove,aimo_validation_aime,aya,belebele,chinese_r1,codefeedback,codeforces,cruxeval,ds1000,frames,global-mmlu,helpsteer3,hermes-fc,longwriter,multihop-rag,nemotron-agentic,numinamath-cot,opencode_instruct,opencodereasoning,openr1_math,openthoughts,pubmedqa,qasper,terminalbench-traj,toolace,toucan}.yaml",
    "../../../../examples/corpus/{cache-warmup-dataset,cache-warmup-first-turns,cache-warmup-token-prefix,embedding,prefix-hit-rate-blocks,prefix-hit-rate,prefix-ratio,rerank,run-prefix,run-tokenize-prompt,string,tokenid-tokenize-prompt,tokenid}.yaml",
  ],
  { query: "?raw", import: "default" },
);

export const articles = [
  ["README.md", "项目概览"],
  ["docs/user-guide.md", "使用手册"],
  ["docs/workbench.md", "Web 工作台"],
  ["docs/offline-workloads.md", "离线数据准备"],
  ["docs/dataset-plugins.md", "Normalization 插件"],
  ["docs/production-traces.md", "生产 Trace 回放"],
  ["docs/architecture.md", "架构与测量口径"],
] as const;

export function articleUrl(target: string) {
  const [path, anchor] = target.split("#", 2);
  return `./docs?page=${encodeURIComponent(path)}${anchor ? "#" + anchor : ""}`;
}

function escapeHtml(value: string) {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

export function resolveArticleLink(path: string, href: string) {
  if (/^\/docs(?:[?#]|$)/.test(href)) return "." + href;
  if (
    href.startsWith("#") ||
    /^https?:\/\//i.test(href) ||
    href.startsWith("mailto:")
  )
    return href;
  if (/^[a-z][a-z0-9+.-]*:|^[\\/]{2}/i.test(href)) return undefined;
  const resolved = new URL(href, `https://docs.invalid/${path}`);
  if (resolved.origin !== "https://docs.invalid") return undefined;
  let target: string;
  try {
    target = decodeURIComponent(resolved.pathname.slice(1));
  } catch (error) {
    if (error instanceof URIError) return undefined;
    throw error;
  }
  const anchor = resolved.hash;
  if (Object.hasOwn(files, "../../../../" + target))
    return articleUrl(target + anchor);
  // The published docs include Markdown and example YAML. Source files and
  // attachments retain their repository destinations.
  return `https://github.com/Loading-Universe/perf-benchmark/blob/master${resolved.pathname}${anchor}`;
}

export async function loadArticle(path: string) {
  const read = files["../../../../" + path];
  if (!read) return null;
  const source = await read();
  if (path.endsWith(".yaml"))
    return `<h1>${escapeHtml(path)}</h1><pre><code>${escapeHtml(source)}</code></pre>`;
  const ids = new Map<string, number>();
  const markdown = new Marked({
    renderer: {
      html({ text }) {
        return escapeHtml(text);
      },
      heading({ depth, tokens }) {
        const plain = this.parser.parseInline(tokens, this.parser.textRenderer);
        const base = plain
          .toLowerCase()
          .replace(/[^\p{L}\p{N}\p{M}_ -]/gu, "")
          .replaceAll(" ", "-");
        const seen = ids.get(base) ?? 0;
        ids.set(base, seen + 1);
        const id = seen ? `${base}-${seen}` : base;
        return `<h${depth} id="${id}">${this.parser.parseInline(tokens)}</h${depth}>`;
      },
      link({ href, tokens }) {
        const label = this.parser.parseInline(tokens);
        const url = resolveArticleLink(path, href);
        return url ? `<a href="${escapeHtml(url)}">${label}</a>` : label;
      },
      image({ href, text }) {
        const url = resolveArticleLink(path, href);
        return url?.startsWith("https://")
          ? `<a href="${escapeHtml(url)}">${escapeHtml(text || "查看图片")}</a>`
          : escapeHtml(text);
      },
    },
  });
  return markdown.parse(source, { async: false });
}
