export type AdapterField = {
  label: string;
  help: string;
  kind: "integer" | "choice" | "text" | "boolean" | "mapping" | "filters";
  choices?: string[];
  example?: string | number;
  default?: string | number | boolean;
  required?: boolean;
  requiredWhen?: { key: string; values: string[] };
  sameAs?: string;
  nullable?: boolean;
  min?: number;
  max?: number;
};

export type AdapterFields = Record<string, AdapterField>;
export type FieldPair = { id: number; key: string; value: string };
export type AdapterDraft = {
  values: Record<string, unknown>;
  // Keep incomplete or duplicate rows editable until the user saves.
  pairs: Record<string, FieldPair[]>;
};

export function adapterDraft(
  values: Record<string, unknown> = {},
): AdapterDraft {
  return { values, pairs: {} };
}

function stringMap(value: unknown): value is Record<string, string> {
  return (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    Object.values(value).every((item) => typeof item === "string")
  );
}

export function pairsFor(draft: AdapterDraft, key: string): FieldPair[] {
  const value = draft.values[key];
  return (
    draft.pairs[key] ??
    (stringMap(value)
      ? Object.entries(value).map(([key, value], id) => ({ id, key, value }))
      : [])
  );
}

export function unsupportedValues(
  fields: AdapterFields,
  values: Record<string, unknown>,
) {
  return Object.keys(values).filter((key) => {
    if (!Object.hasOwn(fields, key)) return true;
    const field = fields[key],
      value = values[key];
    if (value === null && field.nullable) return false;
    switch (field.kind) {
      case "integer":
        return !Number.isSafeInteger(value);
      case "choice":
        return typeof value !== "string" || !field.choices?.includes(value);
      case "boolean":
        return typeof value !== "boolean";
      case "text":
        return typeof value !== "string";
      default:
        return value !== null && !stringMap(value);
    }
  });
}

export function adapterSettings(fields: AdapterFields, draft: AdapterDraft) {
  const settings = { ...draft.values };
  if (unsupportedValues(fields, settings).length) {
    throw new Error("请先修改或清除当前适配器不支持的已存参数。");
  }
  for (const [key, pairs] of Object.entries(draft.pairs)) {
    if (!pairs.length) {
      delete settings[key];
      continue;
    }
    const field = fields[key];
    const names = new Set<string>();
    for (const [index, pair] of pairs.entries()) {
      const label = field.label + "第 " + (index + 1) + " 行";
      if (field.kind === "mapping") {
        if (
          !field.choices?.includes(pair.key) &&
          !(pair.key.startsWith("extra.") && pair.key.length > 6)
        )
          throw new Error(label + "需要选择目标字段，或填写 extra 的字段名。");
      }
      const path = field.kind === "mapping" ? pair.value : pair.key;
      if (path.split(".").some((part) => !part))
        throw new Error(label + "需要填写完整的原始字段路径。");
      if (names.has(pair.key)) throw new Error(label + "的字段重复。");
      names.add(pair.key);
    }
    settings[key] = Object.fromEntries(
      pairs.map((pair) => [pair.key, pair.value]),
    );
  }
  return settings;
}
