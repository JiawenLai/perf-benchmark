import { expect, test } from "vitest";
import { loadArticle, resolveArticleLink } from "../src/pages/docs/articles";
import { datasets, groups } from "../src/pages/docs/datasets";
import profiles from "../src/pages/docs/profiles.json";

test("catalogue links each dataset and preserves its chart denominators", () => {
  const ids = groups.flatMap((group) =>
    group.sections.flatMap((section) => section.datasets),
  );
  expect(ids.sort()).toEqual(Object.keys(datasets).sort());

  for (const [id, profile] of Object.entries(profiles)) {
    expect(datasets).toHaveProperty(id);
    for (const [metric, distribution] of Object.entries(profile.metrics)) {
      if (!distribution) continue;
      expect(distribution.bins.reduce((sum, [, count]) => sum + count, 0)).toBe(
        distribution.n,
      );
      expect(distribution.n).toBeLessThanOrEqual(
        metric === "turns" ? profile.sessions : profile.requests,
      );
    }
  }
});

test("Markdown links open bundled docs and example YAML on the current service", async () => {
  expect(
    resolveArticleLink("docs/workbench.md", "user-guide.md#对内分发"),
  ).toBe(
    "./docs?page=docs%2Fuser-guide.md#%E5%AF%B9%E5%86%85%E5%88%86%E5%8F%91",
  );
  expect(
    resolveArticleLink("docs/workbench.md", "javascript:alert(1)"),
  ).toBeUndefined();
  const article = await loadArticle("docs/production-traces.md");
  expect(article).toContain(
    'href="./docs?page=examples%2Fagentx-prepare.yaml"',
  );
  expect(await loadArticle("examples/agentx-prepare.yaml")).toContain(
    "<pre><code>",
  );
  expect(await loadArticle("examples/not-registered.yaml")).toBeNull();
});
