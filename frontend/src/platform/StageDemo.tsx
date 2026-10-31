import {
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from "react";
import "./stage-demo.css";

function phase(step: number): CSSProperties {
  return { "--stage-step": step } as CSSProperties;
}

function Flow({
  reverse = false,
  step = 0,
}: {
  reverse?: boolean;
  step?: number;
}) {
  return (
    <span
      className={`stage-flow${reverse ? " stage-flow--reverse" : ""}`}
      style={phase(step)}
      aria-hidden="true"
    >
      <i className="stage-flow-signal" />
    </span>
  );
}

function Loader() {
  return (
    <div className="stage-loader stage-layout">
      <div className="stage-source">
        <span className="stage-label">数据源</span>
        <div className="stage-source-sheet stage-phase" aria-hidden="true">
          <i />
          <i />
          <i />
          <i />
        </div>
        <span className="stage-detail">文件 / 数据集</span>
      </div>
      <div className="stage-bridge">
        <span>分批读取</span>
        <Flow />
        <span className="stage-mono">batch_rows</span>
      </div>
      <div className="stage-batches">
        <span className="stage-label">Raw RecordBatch</span>
        {[0, 1, 2].map((index) => (
          <div
            className="stage-batch stage-phase"
            key={index}
            style={phase(index)}
          >
            <span aria-hidden="true" className="stage-batch-cells">
              <i />
              <i />
              <i />
            </span>
            <span>source_order</span>
          </div>
        ))}
        <span className="stage-detail">追加稳定源顺序</span>
      </div>
    </div>
  );
}

function Normalization() {
  return (
    <div className="stage-normalization stage-layout">
      <div className="stage-normal-record">
        <span className="stage-label">Raw batch</span>
        <div className="stage-raw-record stage-phase" aria-hidden="true">
          <span>{"{…}"}</span>
          <span>{"{…}"}</span>
        </div>
      </div>
      <Flow />
      <div className="stage-typed-record">
        <span className="stage-label">类型化 metadata</span>
        <div className="stage-field-list stage-phase" style={phase(1)}>
          <span>session_id</span>
          <span>turn_order_key</span>
          <span>created_at</span>
          <strong>PayloadRef</strong>
        </div>
      </div>
      <div className="stage-reference-link">
        <span>引用</span>
        <Flow step={1} />
      </div>
      <div className="stage-blob">
        <span className="stage-label">BlobStore</span>
        <div
          className="stage-blob-body stage-phase"
          style={phase(2)}
          aria-hidden="true"
        >
          <i />
          <i />
          <i />
        </div>
        <span className="stage-detail">正文单独存放</span>
      </div>
    </div>
  );
}

function Selector() {
  return (
    <div className="stage-selector stage-layout">
      <div className="stage-selection-input">
        <span className="stage-label">Normalized metadata</span>
        <div className="stage-selection-rows">
          {["B / 2", "A / 2", "A / 1", "B / 1"].map((item, index) => (
            <span
              className={index === 0 ? "stage-row-excluded" : ""}
              key={item}
            >
              <i aria-hidden="true" />
              {item}
            </span>
          ))}
        </div>
      </div>
      <div className="stage-selection-pass">
        <span>排序 / 过滤</span>
        <Flow />
        <span className="stage-mono">limit</span>
      </div>
      <div className="stage-selection-output">
        <span className="stage-label">Selected metadata</span>
        <div className="stage-session-plan stage-phase" style={phase(1)}>
          <strong>A</strong>
          <span>1</span>
          <i aria-hidden="true" />
          <span>2</span>
        </div>
        <div className="stage-session-plan stage-phase" style={phase(2)}>
          <strong>B</strong>
          <span>1</span>
        </div>
        <span className="stage-plan-note">PreparedCorpus 组装 plans</span>
      </div>
    </div>
  );
}

function Executor() {
  return (
    <div className="stage-executor stage-layout">
      <div className="stage-protocol-endpoint stage-protocol-client">
        <span className="stage-label">Executor</span>
        <div className="stage-protocol-symbol stage-phase" aria-hidden="true">
          {"{ / }"}
        </div>
        <span className="stage-detail">协议构造 / 响应解析</span>
      </div>
      <div className="stage-exchange">
        <div className="stage-exchange-request">
          <span>请求正文</span>
          <Flow />
        </div>
        <div className="stage-exchange-response">
          <Flow reverse step={1} />
          <span>响应 / 输出事件</span>
        </div>
      </div>
      <div className="stage-protocol-endpoint">
        <span className="stage-label">模型服务</span>
        <div
          className="stage-service-rack stage-phase"
          style={phase(1)}
          aria-hidden="true"
        >
          <i />
          <i />
          <i />
        </div>
        <span className="stage-detail">协议端点</span>
      </div>
      <div className="stage-executor-result">
        <span className="stage-result-bracket" aria-hidden="true" />
        <span>返回执行事实</span>
        <strong>AttemptResult</strong>
      </div>
    </div>
  );
}

function Scheduler() {
  return (
    <div className="stage-scheduler stage-layout">
      <div className="stage-schedule-node">
        <span className="stage-label">RateClock</span>
        <div className="stage-clock stage-phase" aria-hidden="true">
          <i />
        </div>
        <span className="stage-detail">绝对时间 / 速率</span>
      </div>
      <Flow />
      <div className="stage-schedule-node">
        <span className="stage-label">Admission</span>
        <div
          className="stage-admission stage-phase"
          style={phase(1)}
          aria-hidden="true"
        >
          <i />
          <i />
          <i />
        </div>
        <span className="stage-detail">有界准入 / 并发</span>
      </div>
      <Flow step={1} />
      <div className="stage-schedule-node">
        <span className="stage-label">SessionRunner</span>
        <div
          className="stage-runner stage-phase"
          style={phase(2)}
          aria-hidden="true"
        >
          <span />
          <span />
          <span />
        </div>
        <span className="stage-detail">驱动 Executor</span>
      </div>
      <div className="stage-retry-path">
        <span aria-hidden="true" />
        <span>策略允许时重试，保留每次 Attempt</span>
      </div>
    </div>
  );
}

function Metrics() {
  return (
    <div className="stage-metrics stage-layout">
      <div className="stage-facts">
        <span className="stage-label">测量事实</span>
        <div className="stage-fact-stack" aria-hidden="true">
          {[0, 1, 2].map((index) => (
            <span className="stage-phase" style={phase(index)} key={index}>
              <i />
              <i />
            </span>
          ))}
        </div>
        <span className="stage-detail stage-mono">MeasurementFact</span>
      </div>
      <Flow />
      <div className="stage-compute">
        <span className="stage-label">公式 / 窗口</span>
        <div className="stage-distribution" aria-hidden="true">
          {[1, 3, 5, 4, 2].map((height, index) => (
            <i
              className="stage-phase"
              style={{ ...phase(index / 3 + 1), height: `${height * 9}px` }}
              key={index}
            />
          ))}
        </div>
        <span className="stage-detail">分布形状示意</span>
      </div>
      <Flow step={1} />
      <div className="stage-computed">
        <span className="stage-label">结果批次</span>
        <div className="stage-computed-fields stage-phase" style={phase(2)}>
          <span>值 / 单位</span>
          <span>窗口 / 分组</span>
          <strong>不可用原因</strong>
        </div>
        <span className="stage-detail stage-mono">ComputedResultBatch</span>
      </div>
    </div>
  );
}

function Saver() {
  return (
    <div className="stage-saver stage-layout">
      <div className="stage-save-batch">
        <span className="stage-label">结果批次</span>
        <div className="stage-save-records stage-phase" aria-hidden="true">
          <i />
          <i />
          <i />
        </div>
        <span className="stage-detail">不可变记录</span>
      </div>
      <div className="stage-bridge">
        <span>事务提交</span>
        <Flow />
      </div>
      <div className="stage-sqlite">
        <span className="stage-label">SQLite</span>
        <div
          className="stage-database stage-phase"
          style={phase(1)}
          aria-hidden="true"
        >
          <i />
          <i />
        </div>
        <span className="stage-detail">单 writer 可靠提交</span>
      </div>
      <div className="stage-bridge stage-seal-bridge">
        <span>writer 关闭后</span>
        <Flow step={1} />
        <span>同源校验</span>
      </div>
      <div className="stage-parquet">
        <span className="stage-label">Parquet</span>
        <div
          className="stage-column-file stage-phase"
          style={phase(2)}
          aria-hidden="true"
        >
          <i />
          <i />
          <i />
        </div>
        <span className="stage-detail">完成收尾后封存</span>
      </div>
    </div>
  );
}

function Exporter() {
  return (
    <div className="stage-exporter stage-layout">
      <div className="stage-reader-sources">
        <span className="stage-label">正式结果</span>
        <div className="stage-reader-source stage-phase">SQLite</div>
        <div className="stage-reader-source stage-phase" style={phase(1)}>
          Parquet
        </div>
      </div>
      <div className="stage-reader-merge" aria-hidden="true">
        <svg viewBox="0 0 100 100" preserveAspectRatio="none">
          <path d="M0 20H30V50H100M0 80H30V50" />
        </svg>
        <Flow />
      </div>
      <div className="stage-reader">
        <span className="stage-label">ResultReader</span>
        <div
          className="stage-reader-aperture stage-phase"
          style={phase(1)}
          aria-hidden="true"
        >
          <span />
          <i />
          <i />
          <i />
        </div>
        <span className="stage-detail">统一结果视图</span>
      </div>
      <div className="stage-bridge">
        <span>派生</span>
        <Flow step={1} />
      </div>
      <div className="stage-report">
        <span className="stage-label">报告 / 导出文件</span>
        <div
          className="stage-report-page stage-phase"
          style={phase(2)}
          aria-hidden="true"
        >
          <i />
          <i />
          <span>
            <b />
            <b />
            <b />
            <b />
          </span>
        </div>
        <span className="stage-detail">复用已有事实与指标</span>
      </div>
    </div>
  );
}

const illustrations: Record<
  string,
  { component: () => ReactNode; label: string }
> = {
  loader: {
    component: Loader,
    label: "数据源分批读取为原始 Arrow batch，并追加稳定 source_order",
  },
  normalization: {
    component: Normalization,
    label: "规范类型化字段，metadata 通过 PayloadRef 引用 BlobStore 中的正文",
  },
  selector: {
    component: Selector,
    label: "排序过滤 metadata，再由 PreparedCorpus 组装不可变 Session plans",
  },
  executor: {
    component: Executor,
    label: "构造协议请求、解析模型响应并返回 AttemptResult 执行事实",
  },
  scheduler: {
    component: Scheduler,
    label:
      "按速率、准入与并发上限，通过 SessionRunner 驱动执行，重试保留每次尝试",
  },
  metrics: {
    component: Metrics,
    label:
      "从 MeasurementFact 按公式与窗口生成 ComputedResultBatch，并保留不可用原因",
  },
  saver: {
    component: Saver,
    label:
      "结果由单 writer 提交 SQLite，全部收尾与 writer 关闭后校验封存 Parquet",
  },
  exporter: {
    component: Exporter,
    label: "通过统一 ResultReader 读取正式结果，派生报告与导出文件",
  },
};

export default function StageDemo({ stage }: { stage: string }) {
  const host = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  const [pageVisible, setPageVisible] = useState(
    () => typeof document === "undefined" || !document.hidden,
  );
  useEffect(() => {
    const updatePageVisibility = () => setPageVisible(!document.hidden);
    document.addEventListener("visibilitychange", updatePageVisibility);
    const element = host.current;
    const observer =
      typeof IntersectionObserver === "undefined"
        ? undefined
        : new IntersectionObserver(
            ([entry]) =>
              setVisible(
                entry.isIntersecting && entry.intersectionRatio >= 0.2,
              ),
            { threshold: 0.2 },
          );
    if (element && observer) observer.observe(element);
    else setVisible(true);
    return () => {
      observer?.disconnect();
      document.removeEventListener("visibilitychange", updatePageVisibility);
    };
  }, []);

  const illustration = illustrations[stage];
  if (!illustration) throw new Error(`Unknown pipeline stage: ${stage}`);
  const Illustration = illustration.component;
  return (
    <div
      className="stage-demo"
      ref={host}
      data-demo={stage}
      data-playing={visible && pageVisible}
      role="img"
      aria-label={illustration.label}
    >
      <div className="stage-demo-content" key={stage} aria-hidden="true">
        <Illustration />
      </div>
    </div>
  );
}
