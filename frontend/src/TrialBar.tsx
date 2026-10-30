import { text, type Row } from "./api";
import { stateLabel, trialLabel } from "./labels";

export default function TrialBar({
  trials,
  selected,
  onSelect,
}: {
  trials: Row[];
  selected: string;
  onSelect: (id: string) => void;
}) {
  const running = trials.find((trial) =>
    ["preparing", "starting", "started", "running"].includes(
      text(trial.status),
    ),
  );
  return (
    <nav className="scene-trial-bar" aria-label="现场轮次">
      <div className="scene-trial-options">
        {trials.map((trial) => (
          <button
            key={text(trial.trial_id)}
            aria-pressed={selected === trial.trial_id}
            onClick={() => onSelect(text(trial.trial_id))}
            title={text(trial.trial_id)}
          >
            <strong>{trialLabel(trial)}</strong>
            <span>
              {trial.status === "pending" ? "待运行" : stateLabel(trial.status)}
            </span>
          </button>
        ))}
      </div>
      {running && running.trial_id !== selected && (
        <button
          className="scene-trial-return"
          onClick={() => onSelect(text(running.trial_id))}
        >
          返回运行中轮次
        </button>
      )}
    </nav>
  );
}
