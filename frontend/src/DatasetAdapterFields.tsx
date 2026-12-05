import { useId } from "react";
import { Plus, X } from "@phosphor-icons/react";
import { SettingsSection } from "./DatasetRegistrationOptions";
import {
  pairsFor,
  unsupportedValues,
  type AdapterDraft,
  type AdapterField,
  type AdapterFields,
  type FieldPair,
} from "./dataset-adapter-settings";

function displayValue(value: string | number | boolean) {
  if (typeof value === "boolean") return value ? "是" : "否";
  return String(value);
}

function FieldPairs({
  field,
  rows,
  change,
  hint,
}: {
  field: AdapterField;
  rows: FieldPair[];
  change: (rows: FieldPair[]) => void;
  hint: string;
}) {
  const mapping = field.kind === "mapping";
  const action = mapping ? "映射" : "条件";
  function update(id: number, value: Partial<FieldPair>) {
    change(rows.map((pair) => (pair.id === id ? { ...pair, ...value } : pair)));
  }
  function add() {
    const id = (rows.at(-1)?.id ?? -1) + 1;
    change([...rows, { id, key: "", value: "" }]);
    requestAnimationFrame(() =>
      document.getElementById(hint + "-" + id)?.focus(),
    );
  }
  return (
    <div className="adapter-pair-list">
      {rows.map((pair, index) => {
        const n = index + 1;
        const extra = pair.key.startsWith("extra.");
        return (
          <div className="adapter-pair" key={pair.id}>
            {mapping ? (
              <div className="adapter-target">
                <label>
                  目标字段
                  <select
                    id={hint + "-" + pair.id}
                    aria-label={"第 " + n + " 行目标字段"}
                    value={extra ? "extra." : pair.key}
                    onChange={(event) =>
                      update(pair.id, { key: event.target.value })
                    }
                  >
                    <option value="">选择目标字段</option>
                    {pair.key &&
                      !extra &&
                      !field.choices?.includes(pair.key) && (
                        <option value={pair.key}>{pair.key}（原登记值）</option>
                      )}
                    {field.choices?.map((target) => (
                      <option key={target}>{target}</option>
                    ))}
                    <option value="extra.">extra 下的自定义字段</option>
                  </select>
                </label>
                {extra && (
                  <label>
                    extra 的字段名
                    <input
                      aria-label={"第 " + n + " 行 extra 的字段名"}
                      value={pair.key.slice(6)}
                      placeholder="例如 project"
                      onChange={(event) =>
                        update(pair.id, { key: "extra." + event.target.value })
                      }
                    />
                  </label>
                )}
              </div>
            ) : (
              <label>
                原始字段路径
                <input
                  id={hint + "-" + pair.id}
                  aria-label={"第 " + n + " 行过滤字段路径"}
                  value={pair.key}
                  placeholder="例如 meta.task"
                  onChange={(event) =>
                    update(pair.id, { key: event.target.value })
                  }
                />
              </label>
            )}
            <label>
              {mapping ? "原始字段路径" : "匹配文本"}
              <input
                aria-label={
                  "第 " + n + " 行" + (mapping ? "映射来源" : "匹配文本")
                }
                value={pair.value}
                placeholder={mapping ? "例如 trace.messages" : "例如 chat"}
                onChange={(event) =>
                  update(pair.id, { value: event.target.value })
                }
              />
            </label>
            <button
              className="adapter-remove"
              type="button"
              aria-label={"移除第 " + n + " 行" + action}
              onClick={() => change(rows.filter((row) => row.id !== pair.id))}
            >
              <X size={16} aria-hidden="true" />
            </button>
          </div>
        );
      })}
      <button type="button" className="dataset-add-range" onClick={add}>
        <Plus size={16} aria-hidden="true" />
        {"添加" + action}
      </button>
    </div>
  );
}

function AdapterInput({
  field,
  fieldKey,
  fields,
  draft,
  change,
}: {
  field: AdapterField;
  fieldKey: string;
  fields: AdapterFields;
  draft: AdapterDraft;
  change: (draft: AdapterDraft) => void;
}) {
  const id = useId();
  const helperId = id + "-hint";
  const raw = draft.values[fieldKey];
  const when = field.requiredWhen;
  const required =
    field.required ||
    (when &&
      when.values.includes(
        String(draft.values[when.key] ?? fields[when.key]?.default),
      ));
  const pairs = field.kind === "mapping" || field.kind === "filters";
  const savedEmpty =
    raw === null ||
    (pairs &&
      typeof raw === "object" &&
      !Array.isArray(raw) &&
      Object.keys(raw).length === 0);
  function set(value: unknown) {
    const values = { ...draft.values };
    if (value === undefined) delete values[fieldKey];
    else values[fieldKey] = value;
    change({ ...draft, values });
  }
  let inherited = "沿用场景设置";
  if (field.default !== undefined)
    inherited = "自动（默认 " + displayValue(field.default) + "）";
  if (field.sameAs)
    inherited = "自动（跟随" + fields[field.sameAs].label + "）";
  const value =
    typeof raw === "boolean" ||
    typeof raw === "number" ||
    typeof raw === "string"
      ? String(raw)
      : "";
  return (
    <div
      className="adapter-field"
      role={pairs ? "group" : undefined}
      aria-labelledby={pairs ? id + "-title" : undefined}
      aria-describedby={pairs ? helperId : undefined}
    >
      <div className="adapter-field-heading">
        {pairs ? (
          <span id={id + "-title"}>{field.label}</span>
        ) : (
          <label htmlFor={id}>{field.label}</label>
        )}
        <code>{fieldKey}</code>
      </div>
      {pairs ? (
        <FieldPairs
          field={field}
          rows={pairsFor(draft, fieldKey)}
          hint={id}
          change={(rows) => {
            const values = { ...draft.values };
            delete values[fieldKey];
            change({ values, pairs: { ...draft.pairs, [fieldKey]: rows } });
          }}
        />
      ) : field.kind === "choice" || field.kind === "boolean" ? (
        <select
          id={id}
          aria-describedby={helperId}
          value={value}
          onChange={(event) => {
            const next = event.target.value;
            set(
              next === ""
                ? undefined
                : field.kind === "boolean"
                  ? next === "true"
                  : next,
            );
          }}
        >
          <option value="">{inherited}</option>
          {field.kind === "boolean" ? (
            <>
              <option value="true">是</option>
              <option value="false">否</option>
            </>
          ) : (
            field.choices?.map((choice) => (
              <option key={choice}>{choice}</option>
            ))
          )}
        </select>
      ) : (
        <input
          id={id}
          aria-describedby={helperId}
          type={field.kind === "integer" ? "number" : "text"}
          min={field.min}
          max={field.max}
          step={field.kind === "integer" ? 1 : undefined}
          placeholder={
            savedEmpty
              ? "已登记为空值"
              : field.example === undefined
                ? inherited
                : "例如 " + field.example
          }
          value={value}
          onChange={(event) =>
            set(
              event.target.value === ""
                ? undefined
                : field.kind === "integer"
                  ? event.target.valueAsNumber
                  : event.target.value,
            )
          }
        />
      )}
      <small id={helperId}>
        {required && <strong>运行时必填。 </strong>}
        {field.help}
        {field.kind === "integer" && field.min === 1 && " 填正整数。"}
        {field.kind === "integer" &&
          field.default !== undefined &&
          " 默认 " + field.default + "。"}
      </small>
      {savedEmpty && (
        <button
          type="button"
          className="adapter-inline-action"
          onClick={() => set(undefined)}
        >
          清除已存空值，改由场景提供
        </button>
      )}
    </div>
  );
}

export default function DatasetAdapterFields({
  fields,
  draft,
  change,
}: {
  fields: AdapterFields;
  draft: AdapterDraft;
  change: (draft: AdapterDraft) => void;
}) {
  const unknown = unsupportedValues(fields, draft.values);
  if (!Object.keys(fields).length && !unknown.length) return null;
  return (
    <SettingsSection title="适配器设置" outer open>
      <div className="adapter-field-list">
        {Object.keys(fields).length > 0 && (
          <small>留空使用场景设置或插件默认值。同一参数只在一处填写。</small>
        )}
        {Object.entries(fields).map(([key, field]) => (
          <AdapterInput
            key={key}
            field={field}
            fieldKey={key}
            fields={fields}
            draft={draft}
            change={change}
          />
        ))}
        {unknown.length > 0 && (
          <div className="adapter-unsupported">
            <small>
              原登记中有当前适配器不支持的参数或取值：{unknown.join("、")}。
            </small>
            <button
              type="button"
              onClick={() => {
                const values = { ...draft.values };
                for (const key of unknown) delete values[key];
                change({ ...draft, values });
              }}
            >
              清除不支持的参数
            </button>
          </div>
        )}
      </div>
    </SettingsSection>
  );
}
