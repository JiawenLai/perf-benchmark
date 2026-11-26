import { useId, useState } from "react";
import { Link } from "react-router-dom";
import { SearchablePicker } from "./PresetFields";

type DatasetChoice = {
  id: string;
  revision: string;
  display_name: string;
  normalization: string;
  default_source: string;
  sources: { id: string; split: string; paths: string[]; recursive: boolean }[];
};

export type DatasetPreview = { fixed: boolean; items: DatasetChoice[] };
export type DatasetSelection = { id: string; revision: string; source: string };

export function readDataset(form: HTMLFormElement, preview: DatasetPreview) {
  const input = form.elements.namedItem(
    "managed_dataset",
  ) as HTMLInputElement | null;
  const item = preview.fixed
    ? preview.items[0]
    : preview.items.find(({ id }) => input?.dataset.choiceValue === id);
  if (!item) {
    input?.setCustomValidity("请从列表中选择已登记的数据集。");
    input?.reportValidity();
    return null;
  }
  const scope = form.elements.namedItem(
    "dataset_source",
  ) as HTMLSelectElement | null;
  return {
    id: item.id,
    revision: item.revision,
    source: scope?.value || item.default_source,
  };
}

export default function DatasetField({ preview }: { preview: DatasetPreview }) {
  const id = useId();
  const [value, setValue] = useState("");
  const [scope, setScope] = useState({ dataset: "", source: "" });
  const item = preview.fixed
    ? preview.items[0]
    : preview.items.find((choice) => choice.id === value);
  const source =
    item?.sources.find(
      (entry) =>
        entry.id ===
        (scope.dataset === item.id ? scope.source : item.default_source),
    ) ?? item?.sources.find((entry) => entry.id === item.default_source);

  if (!preview.items.length)
    return (
      <div className="dataset-selection">
        <strong>数据集</strong>
        <p className="muted">
          {preview.fixed
            ? "固定的数据集或读取范围不可用。"
            : "暂无与该场景兼容的登记数据集。"}
        </p>
        <Link to="/settings?tab=datasets">前往数据集管理</Link>
      </div>
    );

  return (
    <div className="dataset-selection">
      <div className="preset-field-label">
        {preview.fixed ? (
          <span>数据集</span>
        ) : (
          <label htmlFor={id}>数据集</label>
        )}
        <small id={id + "-requirement"}>
          {preview.fixed ? "场景固定" : "必填"}
        </small>
      </div>
      {preview.fixed ? (
        <strong>{item?.display_name}</strong>
      ) : (
        <SearchablePicker
          id={id}
          name="managed_dataset"
          choices={preview.items.map((choice) => ({
            value: choice.id,
            label: choice.display_name,
            description: choice.normalization,
          }))}
          required
          listLabel="已登记数据集"
          placeholder="搜索并选择数据集"
          value={value}
          onValueChange={(next) => {
            setValue(next);
            setScope({ dataset: "", source: "" });
          }}
          showChoiceLabel
          noMatches="没有匹配的数据集。"
        />
      )}
      {item && source && (
        <div className="dataset-selection-source" id={id + "-hint"}>
          {item.sources.length > 1 && (
            <label>
              读取范围
              <select
                name="dataset_source"
                value={source.id}
                onChange={(event) =>
                  setScope({ dataset: item.id, source: event.target.value })
                }
              >
                {item.sources.map(({ id }) => (
                  <option key={id} value={id}>
                    {id}
                  </option>
                ))}
              </select>
            </label>
          )}
          <small>
            {source.id} · split {source.split} · {item.normalization}
            {source.recursive && " · 递归读取"}
          </small>
          <small>
            {source.paths.map((path) => (
              <code key={path}>{path}</code>
            ))}
          </small>
        </div>
      )}
    </div>
  );
}
