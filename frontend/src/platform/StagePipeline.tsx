import { ArrowRightIcon } from "@phosphor-icons/react";

type Stage = { id: string; label: string; description: string };

export default function StagePipeline({ stages }: { stages: Stage[] }) {
  return (
    <ol className="stage-pipeline" aria-label="八个 Stage 插件流水线">
      {stages.map((stage, index) => (
        <li className="stage-node" key={stage.id}>
          <span className="stage-number" aria-hidden="true">
            {String(index + 1).padStart(2, "0")}
          </span>
          <div className="stage-heading">
            <code>{stage.id}</code>
            <h3>{stage.label}</h3>
          </div>
          <p>{stage.description}</p>
          {index < stages.length - 1 && (
            <ArrowRightIcon
              className="stage-connector"
              size={20}
              aria-hidden="true"
            />
          )}
        </li>
      ))}
    </ol>
  );
}
