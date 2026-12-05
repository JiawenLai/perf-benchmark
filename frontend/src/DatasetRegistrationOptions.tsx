import { useId, useState, type ReactNode } from "react";
import { CaretRight } from "@phosphor-icons/react";

export function SettingsSection({
  title,
  value,
  open,
  outer = false,
  children,
}: {
  title: string;
  value?: string;
  open?: boolean;
  outer?: boolean;
  children: ReactNode;
}) {
  const [initiallyOpen] = useState(open);
  return (
    <details
      className={outer ? "dataset-more" : "dataset-option"}
      open={initiallyOpen || undefined}
    >
      <summary>
        <span>{title}</span>
        {value && <small>{value}</small>}
        <CaretRight aria-hidden="true" size={16} />
      </summary>
      <div
        className={outer ? "dataset-more-content" : "dataset-option-content"}
      >
        {children}
      </div>
    </details>
  );
}

export type ReadOptions = {
  field?: string;
  encoding?: string;
  delimiter?: string;
  column_names?: string[];
};

const separators = new Map([
  [",", "逗号"],
  ["\t", "制表符"],
  [";", "分号"],
  ["|", "竖线"],
]);

export function FileReadOptions({
  format,
  jsonLines,
  options,
  change,
}: {
  format: string;
  jsonLines: boolean;
  options: ReadOptions;
  change: (options: ReadOptions) => void;
}) {
  const hint = useId();
  const [editingSeparator, setEditingSeparator] = useState(false);
  if (!["json", "csv", "text"].includes(format)) return null;
  const { field, delimiter, encoding, column_names } = options;
  const separator = delimiter ?? ",";
  const customSeparator = editingSeparator || !separators.has(separator);
  let mode = jsonLines ? "每行一条记录" : "直接读取";
  if (format === "json" && field) mode = "读取 " + field;
  if (format === "csv") {
    mode =
      editingSeparator && !delimiter
        ? "待填分隔符"
        : (separators.get(separator) ?? separator) + "分隔";
  }
  return (
    <SettingsSection
      title="文件读取方式"
      value={encoding ? mode + " · " + encoding : mode}
    >
      {format === "json" && (
        <div className="dataset-option-field">
          <label>
            记录数组所在字段
            <input
              value={field ?? ""}
              placeholder="例如 data"
              aria-describedby={hint + "-field"}
              onChange={(event) =>
                change({ ...options, field: event.target.value || undefined })
              }
            />
          </label>
          <small id={hint + "-field"}>
            JSONL 每行就是一条记录，留空即可。若 JSON 把记录放在{" "}
            <code>{'{"data": […]}'}</code> 里，填 <code>data</code>。
          </small>
        </div>
      )}
      {format === "csv" && (
        <>
          <label>
            列分隔符
            <select
              value={customSeparator ? "custom" : separator}
              onChange={(event) => {
                const value = event.target.value;
                setEditingSeparator(value === "custom");
                change({
                  ...options,
                  delimiter: value === "custom" ? undefined : value,
                });
              }}
            >
              {Array.from(separators, ([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
              <option value="custom">其他字符</option>
            </select>
          </label>
          {customSeparator && (
            <label>
              自定义分隔符
              <input
                required
                pattern="."
                placeholder="填一个字符"
                value={delimiter ?? ""}
                onChange={(event) =>
                  change({
                    ...options,
                    delimiter: event.target.value || undefined,
                  })
                }
              />
            </label>
          )}
          <div className="dataset-option-field">
            <label>
              列名
              <textarea
                rows={2}
                placeholder="每行一个列名"
                value={column_names?.join("\n") ?? ""}
                aria-describedby={hint + "-columns"}
                onChange={(event) =>
                  change({
                    ...options,
                    column_names: event.target.value.split("\n"),
                  })
                }
              />
            </label>
            <small id={hint + "-columns"}>
              首行已经有列名时留空。手动填写时，首行会作为数据读取。
            </small>
          </div>
        </>
      )}
      <label>
        文件编码
        <input
          value={encoding ?? ""}
          placeholder="默认 UTF-8"
          onChange={(event) =>
            change({ ...options, encoding: event.target.value || undefined })
          }
        />
      </label>
    </SettingsSection>
  );
}
