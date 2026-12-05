import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import PresetFields, {
  readPreset,
  type PresetFieldsSchema,
} from "../src/PresetFields";

it("masks the judge credential and validates its threshold at any exporter position", () => {
  const prefix = "/pipeline/exporter/plugins/3/settings/";
  const fields: PresetFieldsSchema = {
    [prefix + "apikey"]: {
      kind: "STR",
      required: true,
      hint: "",
      inspector: true,
      secret: true,
    },
    [prefix + "confidence"]: {
      kind: "FLOAT",
      required: true,
      hint: "",
      inspector: true,
    },
  };
  const { container } = render(
    <form>
      <PresetFields fields={fields} />
    </form>,
  );
  const key = screen.getByLabelText("评判模型 API Key") as HTMLInputElement;
  const threshold = screen.getByLabelText(
    "自动判定置信度阈值",
  ) as HTMLInputElement;
  expect(key.type).toBe("password");
  key.value = "judge-key";
  const form = container.querySelector("form")!;
  threshold.value = "0.8";
  expect(readPreset(form, fields)).toEqual({
    [prefix + "apikey"]: "judge-key",
    [prefix + "confidence"]: 0.8,
  });
  threshold.value = "1.1";
  expect(readPreset(form, fields)).toBeNull();
});
