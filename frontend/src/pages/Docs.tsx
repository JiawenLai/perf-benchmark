import { useEffect, useState } from "react";
import {
  loadArticle,
  type ArticleContent,
  type ArticleHeading,
} from "./docs/articles";
import DatasetScenario from "./docs/DatasetScenario";
import PageContents from "./docs/PageContents";
import UpstreamCard from "./docs/UpstreamCard";
import {
  datasets,
  datasetArticlePath,
  datasetArticleId,
  datasetCatalogUrl,
  datasetUrl,
  type Dataset,
} from "./docs/datasets";
import { documentLinks, groups } from "./docs/navigation";
import profileData from "./docs/profiles.json";
import "./docs/docs.css";

type Quantiles = {
  n: number;
  p50: number;
  p95: number;
  max: number;
};
type Distribution = Quantiles & { bins: number[][] };
type TurnInput = {
  turn: number;
  input: Quantiles | null;
  growth: Quantiles | null;
};

const metrics = [
  ["input", "输入 tokens", "每个归一化请求快照的完整输入长度"],
  ["output", "参考输出 tokens", "数据集声明或由参考回答估算的输出长度"],
  ["turns", "对话轮数", "每个 Session 产生的压测请求数"],
  ["context", "上下文中的用户轮数", "每个请求中 user 消息的数量，包含历史"],
  [
    "system",
    "System prompt tokens",
    "每个请求的 system 文本 token 总数，不含模板标记",
  ],
  ["tools", "工具定义数", "每个请求携带的 tools 数量"],
  ["calls", "历史工具调用数", "每个请求的 messages 中记录的 tool_calls 数量"],
] as const;

type Profile = {
  source: string;
  sourceUrl?: string;
  sourceRows: number;
  inputCounting: string;
  sessions: number;
  requests: number;
  outputSources: Record<string, number>;
  metrics: Partial<Record<(typeof metrics)[number][0], Distribution | null>>;
  inputByTurn?: TurnInput[];
};

const profiles: Partial<Record<string, Profile>> = profileData;
const number = new Intl.NumberFormat("zh-CN");

function SourceLinks({ dataset }: { dataset: Dataset }) {
  if (!(dataset.hf || dataset.modelscope || dataset.official)) return null;
  return (
    <dl className="doc-sources">
      <div>
        <dt>Hugging Face</dt>
        <dd>
          {dataset.hf ? (
            <a href={`https://huggingface.co/datasets/${dataset.hf}`}>
              {dataset.hf}
            </a>
          ) : (
            "未收录"
          )}
        </dd>
      </div>
      <div>
        <dt>ModelScope</dt>
        <dd>
          {dataset.modelscope ? (
            <a
              href={`https://www.modelscope.cn/datasets/${dataset.modelscope}`}
            >
              {dataset.modelscope}
            </a>
          ) : (
            "暂无已核实同源仓库"
          )}
        </dd>
      </div>
      {dataset.official && (
        <div>
          <dt>官方发布</dt>
          <dd>
            <a href={dataset.official}>下载与版本说明</a>
          </dd>
        </div>
      )}
    </dl>
  );
}

function binRange(bin: number) {
  if (bin <= 1) return String(bin);
  return `${number.format(2 ** (bin - 1))}–${number.format(2 ** bin - 1)}`;
}

function Histogram({
  label,
  description,
  distribution,
  total,
}: {
  label: string;
  description: string;
  distribution?: Distribution | null;
  total: number;
}) {
  return (
    <figure className="doc-chart">
      <figcaption>
        <h3>{label}</h3>
        <p>{description}</p>
      </figcaption>
      {distribution ? (
        <>
          <dl className="doc-quantiles">
            {(
              [
                [
                  "有效样本",
                  `${number.format(distribution.n)} / ${number.format(total)}`,
                ],
                ["P50", distribution.p50],
                ["P95", distribution.p95],
                ["最大", distribution.max],
              ] as const
            ).map(([key, value]) => (
              <div key={key}>
                <dt>{key}</dt>
                <dd>
                  {typeof value === "number" ? number.format(value) : value}
                </dd>
              </div>
            ))}
          </dl>
          <ul aria-label={`${label}分布`} className="doc-histogram">
            {distribution.bins.map(([bin, count]) => (
              <li key={bin}>
                <span>{binRange(bin)}</span>
                <span className="doc-bar" aria-hidden="true">
                  <span
                    style={{ width: `${(count / distribution.n) * 100}%` }}
                  />
                </span>
                <span>{number.format(count)}</span>
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="doc-unavailable">当前样本无可用记录。</p>
      )}
    </figure>
  );
}

function InputByTurn({ rows }: { rows: TurnInput[] }) {
  const inputScale = Math.max(1, ...rows.map(({ input }) => input?.p50 ?? 0));
  const growthScale = Math.max(
    1,
    ...rows.map(({ growth }) => Math.abs(growth?.p50 ?? 0)),
  );
  const signed = new Intl.NumberFormat("zh-CN", { signDisplay: "exceptZero" });

  function cell(summary: Quantiles | null, scale: number, isGrowth = false) {
    if (!summary) return <td>—</td>;
    const format = isGrowth ? signed : number;
    return (
      <td>
        <span>{format.format(summary.p50)}</span>
        <div
          className={`doc-turn-bar${isGrowth ? " is-signed" : ""}`}
          aria-hidden="true"
        >
          <i
            className={summary.p50 < 0 ? "is-negative" : undefined}
            style={{
              width: `${(Math.abs(summary.p50) / scale) * (isGrowth ? 50 : 100)}%`,
            }}
          />
        </div>
        <small>
          P95 {format.format(summary.p95)} · {number.format(summary.n)} 个会话
        </small>
      </td>
    );
  }

  return (
    <section
      className="doc-chart doc-turn-chart"
      aria-labelledby="doc-input-by-turn"
    >
      <h3 id="doc-input-by-turn">逐轮输入与增长</h3>
      <p>
        增长为同一会话本轮输入减去上一轮输入，保留负值。首轮没有差值，后续轮次只统计到达该轮的会话。
      </p>
      <div
        className="doc-turn-scroll"
        role="region"
        aria-labelledby="doc-input-by-turn"
        tabIndex={0}
      >
        <table aria-labelledby="doc-input-by-turn">
          <thead>
            <tr>
              <th scope="col">轮次</th>
              <th scope="col">输入 tokens（P50）</th>
              <th scope="col">增长 tokens（P50）</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ turn, input, growth }) => (
              <tr key={turn}>
                <th scope="row">{number.format(turn)}</th>
                {cell(input, inputScale)}
                {cell(growth, growthScale, true)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function DatasetDetail({
  id,
  dataset,
  article,
}: {
  id: string;
  dataset: Dataset;
  article?: ArticleContent | null;
}) {
  const profile = profiles[id];
  const group = groups.find((item) =>
    item.sections.some((section) => section.datasets.includes(id)),
  );
  return (
    <>
      <p className="doc-breadcrumb">
        <a
          href={group ? `${datasetCatalogUrl}#${group.id}` : datasetCatalogUrl}
        >
          数据集目录
        </a>
        {group && ` / ${group.title}`}
      </p>
      <h1>{id}</h1>
      <p>{dataset.description}</p>
      <SourceLinks dataset={dataset} />
      <DatasetScenario key={id} id={id} dataset={dataset} />
      <Article article={article} />
      <UpstreamCard key={id} dataset={dataset} />
      <h2 id="dataset-stats">数据集统计</h2>
      {profile ? (
        <>
          <div className="doc-provenance">
            <p>
              <strong>全量范围</strong> {profile.source}{" "}
              {profile.sourceUrl && <a href={profile.sourceUrl}>查看来源</a>}
            </p>
            <p>
              <strong>统计规模</strong> {number.format(profile.sourceRows)}{" "}
              条适配输入 → {number.format(profile.sessions)} 个 Session ·{" "}
              {number.format(profile.requests)} 个请求
            </p>
            <p>
              <strong>输入口径</strong> {profile.inputCounting}
            </p>
            {Object.keys(profile.outputSources).length > 0 && (
              <p>
                <strong>参考输出来源</strong>{" "}
                {Object.entries(profile.outputSources)
                  .map(([source, count]) => {
                    const labels: Record<string, string> = {
                      trace: "轨迹声明",
                      tokenized_reference: "参考回答分词",
                      dataset_count: "数据集声明",
                      normalization: "Normalization 提供",
                      usage: "数据集 usage",
                    };
                    return `${labels[source] ?? source} ${number.format(count)}`;
                  })
                  .join(" · ")}
              </p>
            )}
            {id === "agentx" && (
              <p>上游匿名化移除了原始 system prompt 和工具调用正文。</p>
            )}
          </div>
          {profile.inputByTurn && <InputByTurn rows={profile.inputByTurn} />}
          <div className="doc-charts">
            {metrics.map(([key, label, description]) => (
              <Histogram
                key={key}
                label={label}
                description={description}
                distribution={profile.metrics[key]}
                total={key === "turns" ? profile.sessions : profile.requests}
              />
            ))}
          </div>
        </>
      ) : (
        <p className="doc-unavailable">该适配入口暂无已核实的全量统计。</p>
      )}
    </>
  );
}

function Directory() {
  return (
    <>
      <h1>兼容数据集</h1>
      <p className="doc-intro">
        {Object.keys(datasets).length} 个数据适配入口 ·{" "}
        {Object.keys(profiles).length} 个已有全量统计
      </p>
      {groups.map((group) => (
        <section
          className="doc-group"
          key={group.id}
          aria-labelledby={group.id}
        >
          <h2 id={group.id}>{group.title}</h2>
          {group.sections.map((section) => (
            <section key={section.id} aria-labelledby={section.id}>
              <h3 id={section.id}>{section.title}</h3>
              <ul className="doc-dataset-list">
                {section.datasets.map((id) => {
                  const dataset = datasets[id];
                  const profile = profiles[id];
                  return (
                    <li key={id}>
                      <a href={datasetUrl(id)}>
                        <strong>{id}</strong>
                        <span>{dataset.description}</span>
                      </a>
                      {profile && (
                        <small>
                          {number.format(profile.requests)} 个全量统计请求
                        </small>
                      )}
                    </li>
                  );
                })}
              </ul>
            </section>
          ))}
        </section>
      ))}
    </>
  );
}

function Article({ article }: { article?: ArticleContent | null }) {
  if (article === undefined) return <p role="status">正在加载文档…</p>;
  if (article === null) return <p role="alert">文档不存在或暂时无法加载</p>;
  return (
    <article
      className="doc-article article-body"
      dangerouslySetInnerHTML={{ __html: article.html }}
    />
  );
}

function AdjacentPages({ path }: { path: string }) {
  const index = documentLinks.findIndex((page) => page.path === path);
  if (index < 0) return null;
  return (
    <nav className="doc-pagination" aria-label="相邻文档">
      {[documentLinks[index - 1], documentLinks[index + 1]].map(
        (page, offset) =>
          page ? (
            <a key={page.href} href={page.href}>
              <small>{offset === 0 ? "← 上一篇" : "下一篇 →"}</small>
              <span>{page.title}</span>
            </a>
          ) : null,
      )}
    </nav>
  );
}

export default function Docs() {
  const params = new URLSearchParams(location.search);
  const page = params.get("page");
  const id =
    params.get("dataset") ?? (page ? datasetArticleId(page) : undefined);
  const dataset = id && Object.hasOwn(datasets, id) ? datasets[id] : null;
  const directory = !id && page === "datasets";
  const path = id
    ? dataset
      ? datasetArticlePath(id)
      : null
    : directory
      ? null
      : page;
  const [article, setArticle] = useState<ArticleContent | null>();
  useEffect(() => {
    if (!path) return;
    let current = true;
    void loadArticle(path).then(
      (result) => {
        if (current) setArticle(result);
      },
      () => {
        if (current) setArticle(null);
      },
    );
    return () => {
      current = false;
    };
  }, [path]);
  const title =
    dataset && id
      ? id
      : directory
        ? "兼容数据集"
        : article?.headings.find((heading) => heading.level === 1)?.title;
  useEffect(() => {
    document.title = title
      ? `${title} · perf-benchmark 文档`
      : "perf-benchmark · 使用文档";
  }, [title]);
  let headings: ArticleHeading[] = article?.headings ?? [];
  if (dataset)
    headings = [
      { id: "dataset-run", title: "可运行场景 YAML", level: 2 },
      ...headings,
      { id: "dataset-stats", title: "数据集统计", level: 2 },
      ...(id && profiles[id]?.inputByTurn
        ? [{ id: "doc-input-by-turn", title: "逐轮输入与增长", level: 3 }]
        : []),
    ];
  return (
    <PageContents headings={headings}>
      {id ? (
        dataset ? (
          <DatasetDetail id={id} dataset={dataset} article={article} />
        ) : (
          <h1>数据集不存在</h1>
        )
      ) : directory ? (
        <Directory />
      ) : (
        <Article article={article} />
      )}
      {path && article && <AdjacentPages path={path} />}
    </PageContents>
  );
}
