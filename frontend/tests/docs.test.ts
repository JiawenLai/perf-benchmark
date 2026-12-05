import { expect, test } from "vitest";
import { parse } from "yaml";
import {
  loadArticle,
  renderMarkdown,
  resolveArticleLink,
} from "../src/pages/docs/articles";
import { datasets } from "../src/pages/docs/datasets";
import {
  documentLinks,
  groups,
  parseNavigation,
} from "../src/pages/docs/navigation";
import { loadDatasetScenarios } from "../src/pages/docs/dataset-scenario";
import profiles from "../src/pages/docs/profiles.json";

test("the metric and statistic formulas are linked and render in the Docs workspace", async () => {
  for (const filename of [
    "metric-formulas",
    "statistic-formulas",
    "metric-profiles",
  ]) {
    const path = `docs/site/${filename}.md`;
    expect(
      documentLinks.some((entry) => entry.path === path),
      path,
    ).toBe(true);
    expect((await loadArticle(path))?.html, path).toContain("<table>");
  }
  const metrics = await loadArticle("docs/site/metric-formulas.md");
  expect(metrics?.html).toContain("<code>workload_completion_per_gpu</code>");
  const statistics = await loadArticle("docs/site/statistic-formulas.md");
  expect(statistics?.html).toContain("quantile_disc");
  expect(statistics?.html).toContain("Token 加权平均值");
});

test("catalogue links each dataset and preserves its chart denominators", () => {
  const ids = groups.flatMap((group) =>
    group.sections.flatMap((section) => section.datasets),
  );
  expect(ids.sort()).toEqual(Object.keys(datasets).sort());
  expect(profiles.ifeval).toMatchObject({ sourceRows: 541, requests: 541 });
  expect(profiles.gsm8k).toMatchObject({ sourceRows: 8792, requests: 8792 });
  expect(profiles.sharegpt).toMatchObject({
    sourceRows: 44009,
    requests: 135695,
  });

  for (const [id, profile] of Object.entries(profiles)) {
    expect(datasets).toHaveProperty(id);
    expect(profile.coverage).toBe("full");
    expect(profile.sourceRows).toBeGreaterThan(1);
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

test("all dataset adapters have a dedicated bundled Markdown article", async () => {
  expect(Object.keys(datasets)).toHaveLength(57);
  for (const id of Object.keys(datasets)) {
    const path = `docs/datasets/${id}.md`;
    expect((await loadArticle(path))?.html, path).toContain("输入与适配");
  }
});

test("every workbench example keeps the dataset adapter and declares its launch fields", async () => {
  for (const [id, dataset] of Object.entries(datasets)) {
    const scenarios = await loadDatasetScenarios(id, dataset);
    expect(scenarios.length, id).toBeGreaterThan(0);
    for (const example of scenarios) {
      const config = parse(example.yaml);
      expect(config.generate_dataset).toBeUndefined();
      expect(config.pipeline.executor.settings.base_url).toBe("<| STR |>");
      expect(config.pipeline.executor.settings.model).toBe("<| STR? |>");
      expect(config.seed.$field ?? config.seed).toMatch(
        /^<\| INT\?(?:=2026)? \|>$/,
      );
      if (example.preset) {
        expect(config.workbench.group).toBe("dataset");
        expect(config.workbench.dataset.accepts).toContain(id);
        expect(config.pipeline.normalization.plugin).toBeUndefined();
      } else {
        expect(config.pipeline.normalization.plugin).toBe(id);
        expect(example.yaml).toMatch(/data_files: "<\| STR \|>"\s+#/);
        expect(config.pipeline.executor.settings.api_key).toBe("<| STR? |>");
        expect(example.filename).toBe(`dataset-${id}.yaml`);
        expect(example.yaml.includes('tokenizer_path: "<| STR')).toBe(
          !dataset.prepareTrace,
        );
      }
      if (id === "mooncake_hf") expect(example.yaml).not.toContain("keep:");
    }
  }
});

test("dataset pages reuse every installed scenario that targets their adapter", async () => {
  const presets = import.meta.glob<string>(
    "../../perf_benchmark/app/scenario_templates/*.yaml",
    { eager: true, import: "default", query: "?raw" },
  );
  expect(Object.keys(presets).length).toBeGreaterThan(0);
  for (const [path, yaml] of Object.entries(presets)) {
    const filename = path.split("/").at(-1)!;
    const config = parse(yaml);
    if (config.workbench.group === "generated") continue;
    for (const id of config.workbench.dataset.accepts) {
      expect(datasets).toHaveProperty(id);
      expect(await loadDatasetScenarios(id, datasets[id])).toContainEqual(
        expect.objectContaining({
          preset: `preset:${filename.slice(0, -5)}`,
          yaml,
        }),
      );
    }
  }
});

test("Markdown links open bundled docs and example YAML on the current service", async () => {
  expect((await loadArticle("README.md"))?.headings.length).toBeGreaterThan(0);
  expect(
    resolveArticleLink("docs/workbench.md", "user-guide.md#对内分发"),
  ).toBe(
    "./docs?page=docs%2Fuser-guide.md#%E5%AF%B9%E5%86%85%E5%88%86%E5%8F%91",
  );
  expect(
    resolveArticleLink("docs/workbench.md", "javascript:alert(1)"),
  ).toBeUndefined();
  const article = await loadArticle("docs/production-traces.md");
  expect(article?.html).toContain(
    'href="./docs?page=examples%2Fagentx-prepare.yaml"',
  );
  expect((await loadArticle("examples/agentx-prepare.yaml"))?.html).toContain(
    "<code>",
  );
  expect(await loadArticle("examples/not-registered.yaml")).toBeNull();
  expect(
    resolveArticleLink(
      "docs/datasets/swebench_verified.md",
      "openai-messages.md",
    ),
  ).toBe("./docs?dataset=openai-messages");
});

test("the Markdown renderer escapes upstream HTML and omits unsafe link targets", () => {
  const rendered = renderMarkdown(
    "<script>alert(1)</script>\n\n[link](javascript:alert(1))",
    () => undefined,
  );
  expect(rendered.html).toContain("&lt;script&gt;");
  expect(rendered.html).not.toContain("href=");
});

test("the published directory preserves the ordering and nesting of Markdown links", async () => {
  const [section] = parseNavigation(
    "# 总目录\n\n## 开始使用\n\n- [工作台](workbench.md)\n- 数据集\n  - [ShareGPT](datasets/sharegpt.md)\n",
  );
  expect(section.children.map(({ title }) => title)).toEqual([
    "工作台",
    "数据集",
  ]);
  expect(section.children[1].children[0]).toMatchObject({
    path: "docs/datasets/sharegpt.md",
    href: "./docs?dataset=sharegpt",
  });
  await Promise.all(
    documentLinks.flatMap(({ path, href }) =>
      path
        ? [
            loadArticle(path).then((article) => {
              expect(href, path).toMatch(/^\.\/docs\?/);
              expect(article?.headings.length, path).toBeGreaterThan(0);
            }),
          ]
        : [],
    ),
  );
});

test("Markdown titles produce matching, unique anchors for the page directory", () => {
  const rendered = renderMarkdown(
    "# 使用手册\n\n## 安装 `uv`\n\n### 检查进度\n\n## 安装 uv-1\n\n## 安装 uv\n\n```md\n## 代码示例中的文字\n```",
    () => undefined,
  );
  expect(rendered.headings).toEqual([
    { id: "使用手册", title: "使用手册", level: 1 },
    { id: "安装-uv", title: "安装 uv", level: 2 },
    { id: "检查进度", title: "检查进度", level: 3 },
    { id: "安装-uv-1", title: "安装 uv-1", level: 2 },
    { id: "安装-uv-2", title: "安装 uv", level: 2 },
  ]);
  expect(rendered.html).toContain('<h3 id="检查进度">检查进度</h3>');
});
