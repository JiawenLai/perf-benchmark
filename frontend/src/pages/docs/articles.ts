import { Marked, Renderer } from "marked";
import { datasetArticleId, datasets, datasetUrl } from "./datasets";
import schema from "../../../../perf_benchmark/plugins/saver/sqlite/schema.py?raw";

const files = import.meta.glob<string>(
  [
    "../../../../README.md",
    "../../../../docs/*.md",
    "!../../../../docs/index.md",
    "../../../../docs/research/*.md",
    "../../../../docs/datasets/*.md",
    "../../../../docs/site/**/*.md",
    "../../../../examples/{README.md,scenarios/README.md,dataset-headers.yaml,gateway-api-keys.yaml,sharegpt-recorded-openai.yaml}",
    "../../../../examples/{agentx-prepare,trace-causal,trace-timeline,mooncake-hf-trajectory,tracelab}.yaml",
    "../../../../examples/{openai-embeddings,openai-responses,rerank,swe-openai-messages}.yaml",
    "../../../../examples/{trace-mooncake,trace-burstgpt,trace-azure-2024,trace-servegen}.yaml",
    "../../../../examples/{gsm8k-sample,longbench-v1-sample,longalpaca-sample}.yaml",
    "../../../../examples/{arena-hard,bfcl-simple,bigcodebench,hotpot-qa,ifeval,instructcoder,livecodebench,longbench-v2,math-500,mbpp,mmlu-pro,swebench-verified,wildbench}.yaml",
    "../../../../examples/{agenttrove,aimo_validation_aime,aya,belebele,chinese_r1,codefeedback,codeforces,cruxeval,ds1000,frames,global-mmlu,helpsteer3,hermes-fc,longwriter,multihop-rag,nemotron-agentic,numinamath-cot,opencode_instruct,opencodereasoning,openr1_math,openthoughts,pubmedqa,qasper,terminalbench-traj,toolace,toucan}.yaml",
    "../../../../examples/corpus/{cache-warmup-dataset,cache-warmup-first-turns,cache-warmup-token-prefix,embedding,prefix-hit-rate-blocks,prefix-hit-rate,prefix-ratio,rerank,run-prefix,run-tokenize-prompt,string,tokenid-tokenize-prompt,tokenid}.yaml",
  ],
  { query: "?raw", import: "default" },
);

const eagerSources = import.meta.glob<string>(
  [
    "../../../../docs/index.md",
    "../../../../examples/workbench/*.yaml",
    "../../../../examples/{agentx-replay,config-reference,openqa-sample,quickstart-openai,ramp-hold,sharegpt-sample}.yaml",
    "../../../../examples/observation/{observe,ollama}.yaml",
  ],
  { query: "?raw", import: "default", eager: true },
);
const screenshots = import.meta.glob<string>("../../docs-site/assets/*.png", {
  query: "?url",
  import: "default",
  eager: true,
});
const repoPrefix = "../../../../";

export type ArticleHeading = { id: string; title: string; level: number };
export type ArticleContent = { html: string; headings: ArticleHeading[] };

export function headingId(title: string) {
  return (
    title
      .toLowerCase()
      .replace(/[^\p{L}\p{N}\p{M}_ -]/gu, "")
      .trim()
      .replaceAll(" ", "-") || "section"
  );
}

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

export function resolveArticlePath(path: string, href: string) {
  const base = `https://docs.invalid/${path}`;
  if (!URL.canParse(href, base)) return;
  const url = new URL(href, base);
  if (url.origin !== "https://docs.invalid") return;
  try {
    return { path: decodeURIComponent(url.pathname.slice(1)), url };
  } catch (error) {
    if (error instanceof URIError) return undefined;
    throw error;
  }
}

export function resolveArticleLink(path: string, href: string) {
  if (/^\/docs(?:[?#]|$)|^\/#\//.test(href)) return "." + href;
  if (
    href.startsWith("#") ||
    /^https?:\/\//i.test(href) ||
    href.startsWith("mailto:")
  )
    return href;
  if (/^[a-z][a-z0-9+.-]*:|^[\\/]{2}/i.test(href)) return;
  const resolved = resolveArticlePath(path, href);
  if (!resolved) return;
  const { path: target, url } = resolved;
  const anchor = url.hash;
  const id = datasetArticleId(target);
  if (id && Object.hasOwn(datasets, id)) return datasetUrl(id) + anchor;
  if (
    Object.hasOwn(files, repoPrefix + target) ||
    Object.hasOwn(eagerSources, repoPrefix + target)
  )
    return articleUrl(target + anchor);
  // The published docs include Markdown and example YAML. Source files and
  // attachments retain their repository destinations.
  return `https://github.com/Loading-Universe/perf-benchmark/blob/master${url.pathname}${anchor}`;
}

export async function loadBundledSource(path: string) {
  const key = repoPrefix + path;
  if (Object.hasOwn(eagerSources, key)) return eagerSources[key];
  const read = files[key];
  return read ? await read() : null;
}

function codeBlock(code: string) {
  return `<div class="code-wrap"><pre tabindex="0" role="region" aria-label="代码示例，可以横向滚动"><code>${escapeHtml(code)}</code></pre><button class="copy-button" type="button" aria-label="复制代码">复制</button></div>`;
}

function examplePanel(path: string, yaml: string) {
  const filename = escapeHtml(path.split("/").at(-1)!);
  return `<p><a class="download-link" href="data:application/yaml;charset=utf-8,${encodeURIComponent(yaml)}" download="${filename}">下载 ${filename}</a></p><details><summary>预览 ${filename}</summary>${codeBlock(yaml)}</details>`;
}

export async function loadArticle(
  path: string,
): Promise<ArticleContent | null> {
  const source = await loadBundledSource(path);
  if (source === null) return null;
  if (path.endsWith(".yaml"))
    return {
      html: `<h1>${escapeHtml(path)}</h1>${codeBlock(source)}`,
      headings: [],
    };
  const body =
    path === "docs/site/metrics.md"
      ? source
          .replaceAll(
            "{{measurement-contract}}",
            schema.match(/^MEASUREMENT_CONTRACT = "([\w-]+)"$/m)![1],
          )
          .replaceAll(
            "{{schema-version}}",
            schema.match(/^ARTIFACT_SCHEMA_VERSION = (\d+)$/m)![1],
          )
      : source;
  return renderMarkdown(body, (href) => resolveArticleLink(path, href), {
    image(href) {
      const target = resolveArticlePath(path, href)?.path;
      const prefix = "frontend/src/docs-site/assets/";
      return target?.startsWith(prefix)
        ? screenshots["../../docs-site/assets/" + target.slice(prefix.length)]
        : undefined;
    },
    example(href) {
      const target = resolveArticlePath(path, href)?.path;
      if (!target?.endsWith(".yaml")) return;
      const yaml = eagerSources[repoPrefix + target];
      return yaml ? examplePanel(target, yaml) : undefined;
    },
  });
}

type MarkdownResources = {
  image?: (href: string) => string | undefined;
  example?: (href: string) => string | undefined;
  headingPrefix?: string;
};

export function renderMarkdown(
  source: string,
  resolveLink: (href: string) => string | undefined,
  resources: MarkdownResources = {},
): ArticleContent {
  const ids = new Set<string>();
  const headings: ArticleHeading[] = [];
  const markdown = new Marked({
    renderer: {
      html({ text }) {
        return escapeHtml(text);
      },
      heading({ depth, tokens }) {
        const title = this.parser.parseInline(tokens, this.parser.textRenderer);
        const base = (resources.headingPrefix ?? "") + headingId(title);
        let id = base;
        for (let i = 1; ids.has(id); i++) id = `${base}-${i}`;
        ids.add(id);
        headings.push({ id, title, level: depth });
        return `<h${depth} id="${id}">${this.parser.parseInline(tokens)}</h${depth}>`;
      },
      paragraph({ tokens }) {
        const token = tokens[0];
        if (
          tokens.length === 1 &&
          token.type === "link" &&
          token.title === "预览 YAML"
        )
          return resources.example?.(token.href) ?? false;
        if (
          tokens.length === 1 &&
          token.type === "image" &&
          resources.image?.(token.href)
        )
          return `<figure>${this.parser.parseInline(tokens)}</figure>`;
        return false;
      },
      code({ text }) {
        return codeBlock(text);
      },
      table(token) {
        return `<div class="table-wrap" tabindex="0" role="region" aria-label="数据表格，可以横向滚动">${Renderer.prototype.table.call(this, token)}</div>`;
      },
      link({ href, tokens }) {
        const label = this.parser.parseInline(tokens);
        const url = resolveLink(href);
        return url ? `<a href="${escapeHtml(url)}">${label}</a>` : label;
      },
      image({ href, text, title }) {
        const image = resources.image?.(href);
        if (image) {
          const url = escapeHtml(image);
          const label = escapeHtml(text);
          return `<a href="${url}" data-screenshot data-title="${escapeHtml(title ?? text)}" aria-label="放大${label}"><img src="${url}" alt="${label}" loading="lazy" width="1440" height="960"></a>`;
        }
        const url = resolveLink(href);
        return url?.startsWith("https://")
          ? `<a href="${escapeHtml(url)}">${escapeHtml(text || "查看图片")}</a>`
          : escapeHtml(text);
      },
    },
  });
  return { html: markdown.parse(source, { async: false }), headings };
}
