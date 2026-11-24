import {
  datasets,
  datasetCatalogUrl,
  datasetUrl,
  datasetArticleId,
} from "../pages/docs/datasets";

import { articleUrl, loadBundledSource } from "../pages/docs/articles";
import { navigation, documentLinks } from "../pages/docs/navigation";

const overviewUrl = "./docs";
const guide = (name) => articleUrl(`docs/site/${name}.md`);
const parameters = new URLSearchParams(location.search);
const articlePage = parameters.has("page") || parameters.has("dataset");

const main = document.querySelector("#main");
const sidebar = document.querySelector("#sidebar");
const dialog = document.querySelector(".search-dialog");
const searchInput = document.querySelector("#search-input");
const searchResults = document.querySelector("#search-results");
const screenshotDialog = document.querySelector(".screenshot-dialog");
const mobileNavigation = window.matchMedia("(max-width:760px)");
let searchSelection = 0;
let toastTimer;

const escapeHTML = (value) =>
  String(value).replace(
    /[&<>"']/g,
    (char) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        char
      ],
  );
const footer = () =>
  `<footer class="page-footer"><span>perf-benchmark · 工具高性能，结果准确，扩展性好。</span><a href="${guide("sources")}">内容来源</a></footer>`;
const breadcrumb = (title) =>
  `<div class="breadcrumb"><a href="${overviewUrl}">文档</a><span class="slash">/</span><span>${escapeHTML(title)}</span></div>`;

function overviewHTML() {
  const cards = [
    ["configuration", "≡", "读懂 Run YAML、网页占位符和请求参数的作用范围。"],
    ["architecture", "▦", "八个 Stage 如何组成执行链。"],
    ["metrics", "∿", "计时点、公式、统计窗口和不可用原因。"],
    ["workloads", "▤", "选择适配器，检查样本与长度，并准备可复现的负载。"],
  ]
    .map(([id, icon, description]) => {
      const href = guide(id);
      const page = documentLinks.find((item) => item.href === href);
      return page
        ? `<a class="doc-link" href="${href}"><span class="doc-icon" aria-hidden="true">${icon}</span><div><h3>${escapeHTML(page.title)}</h3><p>${description}</p></div><span class="doc-arrow" aria-hidden="true">↗</span></a>`
        : "";
    })
    .join("");
  return `<div class="overview-container">${breadcrumb("概览")}
    <section class="hero" aria-labelledby="overview-title">
      <div><p class="eyebrow">PERF-BENCHMARK / DOCUMENTATION</p><h1 id="overview-title">工具高性能，<br><span>测试结果准确。</span></h1><p class="intro">面向 LLM 服务的性能测试工具。<br>以工具性能、结果准确性和 Stage Plugin + Hook 扩展能力为核心目标。</p><div class="hero-actions"><a class="button primary" href="${guide("quickstart")}">开始第一次测试 <span aria-hidden="true">→</span></a><a class="text-link" href="${guide("product")}">了解项目目标 <span aria-hidden="true">↗</span></a></div></div>
      <div class="truth-visual" role="img" aria-label="正式结果链路：请求事实由 Metrics 聚合，写入 SQLite 并封存 Parquet，供 ResultReader 读取"><div class="visual-top"><span>正式结果链路</span><span>FACTS → RESULTS</span></div><div class="flow-node"><span class="node-index">01</span><span class="node-title">请求事实</span><span class="node-caption">Attempt / Turn</span></div><div class="flow-connector"></div><div class="flow-node"><span class="node-index">02</span><span class="node-title">Metrics</span><span class="node-caption">统计与聚合</span></div><div class="flow-connector"></div><div class="flow-node highlight"><span class="node-index">03</span><span class="node-title">SQLite / Parquet</span><span class="node-caption">提交与封存</span></div><div class="visual-foot">ResultReader → 报告 / Web / TUI</div></div>
    </section>
    <div class="principles"><span><b aria-hidden="true">↗</b> 工具本身高性能</span><span><b aria-hidden="true">✓</b> 测试结果准确</span><span><b aria-hidden="true">⊞</b> Stage Plugin + Hook</span></div>
    <div class="overview-note">固定实验条件、可复现的负载和可追溯的事实，帮助实现这些目标。<a href="${guide("product")}#可复现的定位">了解可复现的定位 →</a></div>
    <section aria-labelledby="first-run"><div class="section-header"><h2 id="first-run">从一个跑通的测试开始</h2><p>先确认本地链路，再接入真实模型服务。</p></div><div class="quick-start-panel"><div class="quick-start-description"><span class="small-tag">QUICK START</span><h3>准备环境，运行第一个基准</h3><p>用本地 Mock 验证安装、数据准备与结果落盘。然后使用最小 OpenAI-compatible 配置连接你的服务。</p><a class="text-link" href="${guide("quickstart")}">阅读完整指南 <span aria-hidden="true">→</span></a></div><div class="terminal"><div class="terminal-header"><span>Terminal · 本地 Mock 自检</span><span aria-hidden="true">● ● ●</span></div><code><span class="comment"># 安装运行与诊断依赖</span>
<span class="prompt">$</span> uv sync --extra observation

<span class="comment"># 验证最小端到端链路</span>
<span class="prompt">$</span> bash scripts/smoke-first-run.sh</code></div></div></section>
    <section class="scenario-entry" aria-labelledby="scenario-entry-title"><div class="section-header"><h2 id="scenario-entry-title">把场景变成一次具体的测试</h2><p>选择负载模型，修改完整 YAML，运行命令，再核对结果。</p></div><div class="entry-row"><a href="${guide("scenarios")}"><span class="entry-number">01</span><div><h3>选择测试场景</h3><p>闭环、开环、多轮、SLO 与长时稳定性</p></div><span aria-hidden="true">↗</span></a><a href="${guide("recipes")}"><span class="entry-number">02</span><div><h3>使用完整配置</h3><p>下载模板，按步骤准备数据与启动</p></div><span aria-hidden="true">↗</span></a><a href="${guide("observation")}"><span class="entry-number">03</span><div><h3>观察与排查</h3><p>工作台、Trace、Grafana 与实际界面</p></div><span aria-hidden="true">↗</span></a></div></section>
    <section aria-labelledby="doc-map"><div class="section-header"><h2 id="doc-map">找到你需要的答案</h2><p>按任务阅读，或顺着架构理解每一层的职责。</p></div><div class="doc-map">${cards}</div></section>
    ${footer()}</div>`;
}

function closeMenu() {
  sidebar.classList.remove("open");
  sidebar.inert = mobileNavigation.matches;
  main.inert = false;
  document.querySelector(".sidebar-backdrop").hidden = true;
  document.querySelector(".menu-toggle").setAttribute("aria-expanded", "false");
}

function renderNavigation(items) {
  return items
    .map(({ title, href, children }) => {
      const label = escapeHTML(title);
      const descendants = children.length
        ? `<div class="nav-children">${renderNavigation(children)}</div>`
        : "";
      if (href)
        return `<a href="${escapeHTML(href)}" data-page>${label}</a>${descendants}`;
      return `<details class="nav-branch"><summary>${label}</summary>${descendants}</details>`;
    })
    .join("");
}

sidebar.querySelector(".sidebar-content").innerHTML = navigation
  .map(
    ({ title, children }) =>
      `<section class="nav-section"><h2 class="nav-caption">${escapeHTML(title)}</h2>${renderNavigation(children)}</section>`,
  )
  .join("");

function selectNavigation(href) {
  let active;
  sidebar.querySelectorAll("[data-page]").forEach((link) => {
    const selected = link.getAttribute("href") === href;
    link.classList.toggle("active", selected);
    if (selected) {
      link.setAttribute("aria-current", "page");
      active = link;
    } else link.removeAttribute("aria-current");
  });
  for (
    let branch = active?.closest("details");
    branch;
    branch = branch.parentElement.closest("details")
  ) {
    branch.open = true;
  }
  if (active) {
    const scroller = sidebar.querySelector(".sidebar-content");
    const box = active.getBoundingClientRect();
    const viewport = scroller.getBoundingClientRect();
    if (box.top < viewport.top) scroller.scrollTop += box.top - viewport.top;
    else if (box.bottom > viewport.bottom)
      scroller.scrollTop += box.bottom - viewport.bottom;
  }
}

const searchIndex = documentLinks.map(({ title, href, path }) => {
  const id = path && datasetArticleId(path);
  const dataset = id && datasets[id];
  return {
    title,
    href,
    path: dataset ? undefined : path,
    description: dataset?.description ?? "",
    text: [title, dataset?.description, dataset?.hf, dataset?.modelscope].join(
      " ",
    ),
  };
});
let searchContent;
function loadSearchContent() {
  searchContent ??= Promise.allSettled(
    searchIndex
      .filter((item) => item.path && item.path !== "docs/index.md")
      .map(async (item) => {
        item.text += " " + ((await loadBundledSource(item.path)) ?? "");
      }),
  ).then(() => {
    if (dialog.open && searchInput.value) updateSearch();
  });
}

function updateSearch() {
  const terms = searchInput.value
    .trim()
    .toLocaleLowerCase()
    .split(/\s+/)
    .filter(Boolean);
  const results = terms.length
    ? searchIndex
        .filter((item) =>
          terms.every((term) => item.text.toLocaleLowerCase().includes(term)),
        )
        .slice(0, 12)
    : searchIndex.slice(0, 7);
  searchSelection = 0;
  searchResults.innerHTML = results.length
    ? results
        .map(
          (item, index) =>
            `<a class="search-result${index === 0 ? " selected" : ""}" href="${escapeHTML(item.href)}"><strong>${escapeHTML(item.title)}</strong><small>${escapeHTML(item.description)}</small></a>`,
        )
        .join("")
    : '<p class="search-empty">没有找到相关内容。试试“TTFT”“配置”或“负载”。</p>';
}

function openSearch() {
  if (dialog.open) return;
  searchInput.value = "";
  updateSearch();
  dialog.showModal();
  searchInput.focus();
  loadSearchContent();
}
function toast(message) {
  clearTimeout(toastTimer);
  const node = document.querySelector(".toast");
  node.textContent = message;
  node.classList.add("visible");
  toastTimer = setTimeout(() => node.classList.remove("visible"), 2200);
}

document.querySelector(".skip-link").addEventListener("click", (event) => {
  event.preventDefault();
  main.focus();
  main.scrollIntoView();
});
document.querySelector(".search-trigger").addEventListener("click", openSearch);
document
  .querySelector(".search-close")
  .addEventListener("click", () => dialog.close());
document
  .querySelector(".screenshot-close")
  .addEventListener("click", () => screenshotDialog.close());
screenshotDialog.addEventListener("click", (event) => {
  if (event.target === screenshotDialog) screenshotDialog.close();
});
dialog.addEventListener("click", (event) => {
  if (event.target === dialog) dialog.close();
});
searchInput.addEventListener("input", updateSearch);
searchResults.addEventListener("click", (event) => {
  if (event.target.closest("a")) dialog.close();
});
document.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    openSearch();
  }
  if (event.key === "Escape") closeMenu();
  if (!dialog.open) return;
  const links = [...searchResults.querySelectorAll("a")];
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    if (!links.length) return;
    event.preventDefault();
    searchSelection =
      (searchSelection + (event.key === "ArrowDown" ? 1 : -1) + links.length) %
      links.length;
    links.forEach((link, index) =>
      link.classList.toggle("selected", index === searchSelection),
    );
    links[searchSelection].scrollIntoView({ block: "nearest" });
  } else if (
    event.key === "Enter" &&
    document.activeElement === searchInput &&
    links[searchSelection]
  ) {
    event.preventDefault();
    links[searchSelection].click();
  }
});

document.querySelector(".menu-toggle").addEventListener("click", () => {
  const open = sidebar.classList.toggle("open");
  sidebar.inert = mobileNavigation.matches && !open;
  main.inert = mobileNavigation.matches && open;
  document.querySelector(".sidebar-backdrop").hidden = !open;
  document.querySelector(".menu-toggle").setAttribute("aria-expanded", open);
  if (open) sidebar.querySelector("a").focus();
});
mobileNavigation.addEventListener("change", closeMenu);
document
  .querySelector(".sidebar-backdrop")
  .addEventListener("click", closeMenu);
sidebar.addEventListener("click", (event) => {
  if (event.target.closest("a")) closeMenu();
});

const themeButton = document.querySelector(".theme-toggle");
const savedTheme = localStorage.getItem("perf-docs-theme");
if (savedTheme === "dark") document.documentElement.dataset.theme = "dark";
function updateThemeLabel() {
  const dark = document.documentElement.dataset.theme === "dark";
  themeButton.setAttribute(
    "aria-label",
    dark ? "切换浅色模式" : "切换深色模式",
  );
}
updateThemeLabel();
themeButton.addEventListener("click", () => {
  const dark = document.documentElement.dataset.theme === "dark";
  document.documentElement.dataset.theme = dark ? "light" : "dark";
  localStorage.setItem("perf-docs-theme", dark ? "light" : "dark");
  updateThemeLabel();
});

main.addEventListener("click", async (event) => {
  const screenshot = event.target.closest("[data-screenshot]");
  if (screenshot) {
    event.preventDefault();
    const source = screenshot.querySelector("img");
    const image = screenshotDialog.querySelector("img");
    image.src = screenshot.href;
    image.alt = source.alt;
    document.querySelector("#screenshot-title").textContent =
      screenshot.dataset.title || source.alt;
    const caption = screenshot.closest("figure")?.nextElementSibling;
    screenshotDialog.querySelector(".screenshot-caption").textContent =
      caption?.matches("p") ? caption.textContent : "";
    screenshotDialog.showModal();
  }
  const copy = event.target.closest(".copy-button");
  if (copy) {
    try {
      await navigator.clipboard.writeText(
        copy.parentElement.querySelector("code")?.textContent ||
          copy.parentElement.querySelector("pre").textContent,
      );
      toast("代码已复制");
    } catch {
      toast("复制未成功，请选择代码后手动复制。");
    }
  }
});
closeMenu();
if (articlePage) {
  const id = parameters.get("dataset");
  const path = parameters.get("page");
  const dataset = id ?? (path && datasetArticleId(path));
  selectNavigation(
    dataset
      ? datasetUrl(dataset)
      : path === "datasets"
        ? datasetCatalogUrl
        : articleUrl(path ?? ""),
  );
  main.innerHTML =
    '<div class="wide-container" role="status">正在加载文档…</div>';
  void import("./embedded")
    .then(({ mountDocs }) => mountDocs(main))
    .catch(() => {
      main.innerHTML =
        '<div class="wide-container" role="alert">暂时无法加载文档。</div>';
    });
} else {
  main.innerHTML = overviewHTML();
  document.title = "概览 · perf-benchmark";
  selectNavigation(overviewUrl);
}
