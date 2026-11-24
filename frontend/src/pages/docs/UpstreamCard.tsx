import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { renderMarkdown } from "./articles";
import type { Dataset } from "./datasets";

const maxCardBytes = 1024 * 1024;

async function readCardBody(response: Response) {
  const reader = response.body?.getReader();
  if (!reader) return "";
  const decoder = new TextDecoder();
  let size = 0;
  let markdown = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return markdown + decoder.decode();
    size += value.length;
    if (size > maxCardBytes) {
      await reader.cancel();
      return "";
    }
    markdown += decoder.decode(value, { stream: true });
  }
}

function cardUrls(dataset: Dataset) {
  return [
    dataset.readme,
    dataset.hf &&
      `https://huggingface.co/datasets/${dataset.hf}/raw/main/README.md`,
    dataset.modelscope &&
      `https://www.modelscope.cn/datasets/${dataset.modelscope}/resolve/master/README.md`,
  ].filter((url): url is string => Boolean(url));
}

async function loadCard(urls: string[], signal: AbortSignal) {
  for (const url of urls) {
    try {
      const response = await fetch(url, {
        credentials: "omit",
        referrerPolicy: "no-referrer",
        signal: AbortSignal.any([signal, AbortSignal.timeout(6000)]),
      });
      if (
        !response.ok ||
        Number(response.headers.get("content-length")) > maxCardBytes ||
        response.headers.get("content-type")?.includes("text/html")
      )
        continue;
      const source = (await readCardBody(response))
        .replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n/, "")
        .replace(/<!--[\s\S]*?-->/g, "");
      if (!source.trim() || source.length > maxCardBytes) continue;
      const { html } = renderMarkdown(
        source,
        (href) => {
          if (!URL.canParse(href, url)) return undefined;
          const link = new URL(href, url);
          return ["https:", "http:", "mailto:"].includes(link.protocol)
            ? link.href
            : undefined;
        },
        { headingPrefix: "upstream-" },
      );
      return { html, url };
    } catch (error) {
      if (signal.aborted) throw error;
    }
  }
  throw new Error("上游 Markdown 暂时无法读取");
}

export default function UpstreamCard({ dataset }: { dataset: Dataset }) {
  const [open, setOpen] = useState(false);
  const urls = cardUrls(dataset);
  const card = useQuery({
    queryKey: ["upstream-dataset-card", ...urls],
    queryFn: ({ signal }) => loadCard(urls, signal),
    enabled: open && urls.length > 0,
    staleTime: Infinity,
    retry: false,
  });
  if (urls.length === 0) return null;
  return (
    <details
      className="doc-article doc-upstream"
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>在本页查看上游 Markdown</summary>
      {open && card.isPending && <p role="status">正在读取上游数据卡…</p>}
      {card.isError && (
        <p role="status">上游 Markdown 暂时无法读取。可打开发布页查看原文。</p>
      )}
      {card.data && (
        <>
          <p>
            <a href={card.data.url}>查看原始 Markdown 文件</a>
          </p>
          <div dangerouslySetInnerHTML={{ __html: card.data.html }} />
        </>
      )}
    </details>
  );
}
