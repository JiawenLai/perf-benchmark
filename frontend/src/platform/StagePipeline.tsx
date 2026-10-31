import { useRef, useState, type KeyboardEvent } from "react";
import StageDemo from "./StageDemo";
import "./stage-pipeline.css";

type Stage = { id: string; label: string; description: string };

export default function StagePipeline({
  stages,
}: {
  stages: readonly Stage[];
}) {
  const [selected, setSelected] = useState(0);
  const tabs = useRef<(HTMLButtonElement | null)[]>([]);
  function selectWithKeyboard(
    event: KeyboardEvent<HTMLButtonElement>,
    index: number,
  ) {
    let next: number;
    if (event.key === "ArrowRight") next = (index + 1) % stages.length;
    else if (event.key === "ArrowLeft")
      next = (index - 1 + stages.length) % stages.length;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = stages.length - 1;
    else if (/^[1-8]$/.test(event.key)) next = Number(event.key) - 1;
    else return;
    event.preventDefault();
    setSelected(next);
    tabs.current[next]?.focus();
  }
  return (
    <div className="workflow-switcher">
      <div className="workflow-tabs" role="tablist" aria-label="测试流水线环节">
        {stages.map((stage, index) => (
          <button
            key={stage.id}
            ref={(element) => {
              tabs.current[index] = element;
            }}
            type="button"
            role="tab"
            id={`workflow-tab-${stage.id}`}
            aria-label={`${stage.id} ${stage.label}`}
            aria-controls={`workflow-panel-${stage.id}`}
            aria-selected={selected === index}
            tabIndex={selected === index ? 0 : -1}
            onClick={() => setSelected(index)}
            onKeyDown={(event) => selectWithKeyboard(event, index)}
          >
            <code>{stage.id}</code>
            <span>{stage.label}</span>
          </button>
        ))}
      </div>
      {stages.map((stage, index) => (
        <div
          key={stage.id}
          className="workflow-panel"
          role="tabpanel"
          id={`workflow-panel-${stage.id}`}
          aria-labelledby={`workflow-tab-${stage.id}`}
          hidden={selected !== index}
          tabIndex={0}
        >
          <div className="workflow-stage-heading">
            <h3>
              <code>{stage.id}</code>
              <span>{stage.label}</span>
            </h3>
            <p>{stage.description}</p>
          </div>
          {selected === index && <StageDemo stage={stage.id} />}
        </div>
      ))}
    </div>
  );
}
