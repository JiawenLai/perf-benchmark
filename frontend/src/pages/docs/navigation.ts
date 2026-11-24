import { Lexer, type Tokens } from "marked";
import index from "../../../../docs/index.md?raw";
import { headingId, resolveArticleLink, resolveArticlePath } from "./articles";
import { datasetArticleId, datasetCatalogUrl } from "./datasets";

export type NavigationItem = {
  title: string;
  href?: string;
  path?: string;
  children: NavigationItem[];
};

const indexPath = "docs/index.md";

function readList(list: Tokens.List): NavigationItem[] {
  return list.items.map((item) => {
    const label = item.tokens.find(
      (token) => token.type === "text" || token.type === "paragraph",
    ) as Tokens.Text | Tokens.Paragraph | undefined;
    if (!label) throw new Error("文档总目录缺少条目名称");
    const link = label.tokens?.[0] as Tokens.Link | undefined;
    const children = item.tokens.flatMap((token) =>
      token.type === "list" ? readList(token as Tokens.List) : [],
    );
    if (link?.type !== "link") return { title: label.text, children };
    const target = resolveArticlePath(indexPath, link.href)?.path;
    return {
      title: link.text,
      href: resolveArticleLink(indexPath, link.href),
      path: target?.endsWith(".md") ? target : undefined,
      children,
    };
  });
}

export function parseNavigation(markdown: string): NavigationItem[] {
  const sections: NavigationItem[] = [];
  for (const token of Lexer.lex(markdown)) {
    if (token.type === "heading" && token.depth === 2)
      sections.push({ title: token.text, children: [] });
    else if (token.type === "list")
      sections.at(-1)?.children.push(...readList(token as Tokens.List));
  }
  return sections;
}

function navigationLinks(nodes: NavigationItem[]): NavigationItem[] {
  return nodes.flatMap((node) => [
    ...(node.href ? [node] : []),
    ...navigationLinks(node.children),
  ]);
}

export const navigation = parseNavigation(index);
export const documentLinks = navigationLinks(navigation);

const catalog = documentLinks.find((node) => node.href === datasetCatalogUrl);
export const groups = (catalog?.children ?? []).map((group) => ({
  id: headingId(group.title),
  title: group.title,
  sections: group.children.map((section) => ({
    id: headingId(section.title),
    title: section.title,
    datasets: section.children.map((node) => {
      const id = node.path && datasetArticleId(node.path);
      if (!id)
        throw new Error(
          `总目录中的数据集 ${node.title} 缺少 Markdown 文件路径`,
        );
      return id;
    }),
  })),
}));
