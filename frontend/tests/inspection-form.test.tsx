import { fireEvent, render, screen } from "@testing-library/react";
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
    [prefix + "concurrency"]: {
      kind: "INT",
      required: false,
      hint: "",
      inspector: true,
      default: 1,
    },
    [prefix + "delete_after_inspection"]: {
      kind: "BOOL",
      required: false,
      hint: "",
      inspector: true,
      default: true,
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
  const concurrency = screen.getByLabelText("评判并发数") as HTMLInputElement;
  expect(key.type).toBe("password");
  key.value = "judge-key";
  const form = container.querySelector("form")!;
  threshold.value = "0.8";
  expect(readPreset(form, fields)).toEqual({
    [prefix + "apikey"]: "judge-key",
    [prefix + "confidence"]: 0.8,
    [prefix + "concurrency"]: 1,
    [prefix + "delete_after_inspection"]: true,
  });
  for (const value of ["0", "129"]) {
    fireEvent.change(concurrency, { target: { value } });
    expect(readPreset(form, fields)).toBeNull();
  }
  fireEvent.change(concurrency, { target: { value: "128" } });
  expect(readPreset(form, fields)?.[prefix + "concurrency"]).toBe(128);
  threshold.value = "1.1";
  expect(readPreset(form, fields)).toBeNull();
});
