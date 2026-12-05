import { useId } from "react";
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

export default function DatasetField({
  preview,
  selection,
  onChange,
}: {
  preview: DatasetPreview;
  selection?: DatasetSelection;
  onChange: (selection?: DatasetSelection) => void;
}) {
  const id = useId();
  const item = preview.items.find((choice) => choice.id === selection?.id);
  const source = item?.sources.find((entry) => entry.id === selection?.source);

  if (!preview.items.length)
    return (
      <div className="dataset-selection">
        <strong>数据集</strong>
        <p className="muted">
          {preview.fixed
            ? "固定的数据集或读取范围不可用。"
            : "暂无适用于此测试方法的已登记数据集。"}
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
          value={selection?.id ?? ""}
          onValueChange={(next, fromList) => {
            const choice =
              fromList && preview.items.find((entry) => entry.id === next);
            if (choice) {
              onChange({
                id: choice.id,
                revision: choice.revision,
                source: choice.default_source,
              });
            } else if (selection) {
              onChange(undefined);
            }
          }}
          showChoiceLabel
          noMatches="没有匹配的数据集。"
        />
      )}
      {!item && (
        <p className="dataset-selection-help" id={id + "-hint"}>
          选择已登记的数据集后填写参数。
          <Link to="/settings?tab=datasets">前往数据集管理</Link>
        </p>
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
                  onChange({
                    id: item.id,
                    revision: item.revision,
                    source: event.target.value,
                  })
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
