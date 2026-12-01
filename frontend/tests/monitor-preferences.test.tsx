import { afterEach, expect, it } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import Preferences from "../src/pages/Preferences";
import PresetFields, {
  readPreset,
  type PresetFieldsSchema,
} from "../src/PresetFields";

afterEach(() => {
  cleanup();
  localStorage.clear();
});

const engines = "/observation/targets/engines";
const gpu = "/observation/targets/gpu";
const fields: PresetFieldsSchema = {
  [engines]: { kind: "STR", required: false, hint: "" },
  [gpu]: { kind: "STR[]", required: false, hint: "" },
};
function openSettings() {
  return render(
    <MemoryRouter initialEntries={["/settings?tab=monitoring"]}>
      <Preferences
        settings={{
          control_enabled: true,
          grafana_url: null,
          tempo_available: false,
        }}
      />
    </MemoryRouter>,
  );
}

it("saves browser defaults, shows actual diagnostic states and lets one task clear or override a target", () => {
  const settings = openSettings();
  expect(screen.getByText("未配置看板入口")).toBeVisible();
  expect(screen.getByText("不可达")).toBeVisible();
  fireEvent.change(screen.getByLabelText("推理引擎 Metrics 地址"), {
    target: { value: "http://engine:8000/metrics" },
  });
  fireEvent.change(screen.getByLabelText("GPU/NPU Exporter 地址"), {
    target: { value: "https://node-a:9400,https://node-b:9400" },
  });
  fireEvent.click(screen.getByRole("button", { name: "保存默认采集地址" }));
  settings.unmount();
  const { container } = render(
    <form>
      <PresetFields fields={fields} />
    </form>,
  );
  expect(container.querySelector("details")).toHaveAttribute("open");
  const form = container.querySelector("form")!;
  expect(readPreset(form, fields)).toEqual({
    [engines]: "http://engine:8000/metrics",
    [gpu]: ["https://node-a:9400", "https://node-b:9400"],
  });
  fireEvent.change(screen.getByLabelText("推理引擎 Metrics 地址"), {
    target: { value: "" },
  });
  fireEvent.change(screen.getByLabelText("GPU/NPU Exporter 地址"), {
    target: { value: "https://other:9400" },
  });
  expect(readPreset(form, fields)).toEqual({ [gpu]: ["https://other:9400"] });
});

it("rejects credentials and leaves the default intact on an invalid edit", () => {
  const view = openSettings();
  const save = screen.getByRole("button", { name: "保存默认采集地址" });
  const input = screen.getByLabelText("推理引擎 Metrics 地址");
  fireEvent.change(input, { target: { value: "https://model/metrics" } });
  fireEvent.click(save);
  fireEvent.change(input, {
    target: { value: "https://user:secret@model/metrics" },
  });
  fireEvent.click(save);
  expect(screen.getByRole("alert")).toHaveTextContent("不含凭据");
  view.unmount();
  openSettings();
  expect(screen.getByLabelText("推理引擎 Metrics 地址")).toHaveValue(
    "https://model/metrics",
  );
});
