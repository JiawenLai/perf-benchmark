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
const storageKey = "perf-benchmark.monitor-targets.v1";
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
  const engineTargets = [
    "http://engine:8000/metrics",
    "http://worker-node:9100/metrics",
    "https://worker-node:9256/proc/metrics",
  ].join("\n");
  expect(screen.getByText(/node_exporter.*process-exporter/)).toBeVisible();
  expect(screen.getByText("未配置看板入口")).toBeVisible();
  expect(screen.getByText("不可达")).toBeVisible();
  fireEvent.change(screen.getByLabelText("推理引擎 Metrics 地址"), {
    target: { value: engineTargets },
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
  expect(screen.getByText(/node_exporter.*process-exporter/)).toBeVisible();
  const form = container.querySelector("form")!;
  expect(readPreset(form, fields)).toEqual({
    [engines]: engineTargets,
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

it("explains the host and worker exporters on the built-in method's advanced monitoring field", () => {
  const methodFields: PresetFieldsSchema = {
    [engines]: {
      ...fields[engines],
      advanced: true,
      label: "推理引擎监控地址",
    },
  };
  render(<PresetFields fields={methodFields} />);
  fireEvent.click(screen.getByText("高级参数"));
  expect(
    screen.getByRole("textbox", { name: "推理引擎监控地址" }),
  ).toHaveAccessibleDescription(/node_exporter.*process-exporter/);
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

it.each([
  "https://model/metrics/sk-example000",
  "https://model/Authorization/metrics",
  "https://model/ſk-example000",
  "https://model/authorızation/metrics",
  "https://model/metric\u0085path",
  "https://model/proxy/https://user:example@other/metrics",
])("rejects credential markers before persisting %s", (address) => {
  openSettings();
  fireEvent.change(screen.getByLabelText("推理引擎 Metrics 地址"), {
    target: { value: address },
  });
  fireEvent.click(screen.getByRole("button", { name: "保存默认采集地址" }));
  expect(screen.getByRole("alert")).toHaveTextContent("不含凭据");
  expect(localStorage.getItem(storageKey)).toBeNull();
});

it("removes invalid stored targets before autofill and asks for review in settings", () => {
  const legitimate = "http://model/内部authorization检查";
  localStorage.setItem(
    storageKey,
    JSON.stringify({
      [engines]: `${legitimate}\nhttps://model/sk-example000`,
      [gpu]: "https://node:9400",
    }),
  );
  const preset = render(
    <form>
      <PresetFields fields={fields} />
    </form>,
  );
  expect(readPreset(preset.container.querySelector("form")!, fields)).toEqual({
    [engines]: legitimate,
    [gpu]: ["https://node:9400"],
  });
  expect(localStorage.getItem(storageKey)).not.toContain("sk-example000");
  preset.unmount();
  openSettings();
  expect(screen.getByRole("alert")).toHaveTextContent("重新填写");
  expect(screen.getByLabelText("推理引擎 Metrics 地址")).toHaveValue(
    legitimate,
  );
  fireEvent.click(screen.getByRole("button", { name: "保存默认采集地址" }));
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});
