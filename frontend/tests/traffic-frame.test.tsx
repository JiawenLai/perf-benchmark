import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { Row } from "../src/api";
import type { SceneObservation } from "../src/Plot";
import TrafficFrameView from "../src/TrafficFrame";

const plot = vi.hoisted(() => vi.fn());
vi.mock("../src/Plot", () => ({
  default: (props: {
    rows: Row[];
    observation?: SceneObservation;
    title: string;
  }) => {
    plot(props);
    return (
      <div
        data-testid="trend"
        data-rows={JSON.stringify(props.rows)}
        data-observation={JSON.stringify(props.observation)}
      >
        {props.title}
      </div>
    );
  },
}));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const START = 1_000_000;
const frame = { key: "trial" };
const rampTrial = (target = 8): Row => ({
  trial_id: "trial",
  status: "succeeded",
  load_schedule: {
    profile: { target_concurrency: target },
    ramp_up_s: 10,
    hold_s: 20,
    start_ms: START,
    elapsed_s: 30,
    position_ms: START + 30000,
    planned_concurrency: target,
    stage: "finished",
  },
});
function view(
  trial: Row | undefined,
  elapsed: number,
  series?: Map<string, Row[]>,
) {
  return (
    <TrafficFrameView
      frame={frame}
      label="Trial 1"
      trial={trial}
      phaseError={false}
      series={series}
      observation={{
        at: START + elapsed * 1000,
        from: START,
        to: START + 30000,
      }}
    />
  );
}
const rows = () =>
  JSON.parse(screen.getByTestId("trend").getAttribute("data-rows")!) as Row[];
const plan = () => rows().filter((row) => row.series_kind === "planned");

it("keeps the full ramp/hold curve fixed while the shared observation advances", async () => {
  const trial = rampTrial();
  const rendered = render(view(trial, 0));
  await screen.findByTestId("trend");
  const shape = plan();
  const shapeReference = plot.mock.calls.at(-1)![0].rows;
  expect(shape[0]).toMatchObject({
    time: START,
    value: 1,
    series_kind: "planned",
  });
  expect(shape).toContainEqual(
    expect.objectContaining({ time: START + 10000, value: 8 }),
  );
  expect(shape.at(-1)).toMatchObject({ time: START + 30000, value: 8 });
  for (const elapsed of [5, 15, 35]) {
    rendered.rerender(view(trial, elapsed));
    expect(plan()).toEqual(shape);
    expect(plot.mock.calls.at(-1)![0].rows).toBe(shapeReference);
    expect(
      JSON.parse(screen.getByTestId("trend").getAttribute("data-observation")!),
    ).toMatchObject({ at: START + elapsed * 1000 });
  }
});

it("draws a flat target for C1 even when a ramp interval was configured", async () => {
  render(view(rampTrial(1), 5));
  await screen.findByTestId("trend");
  expect(plan().map((row) => row.value)).toEqual([1, 1]);
});

it("retains the nominal ramp and hold after a two-second cancellation with only one recorded bucket", async () => {
  const trial = rampTrial();
  Object.assign(trial, { status: "cancelled" });
  Object.assign(trial.load_schedule as Row, {
    stage: "stopped",
    elapsed_s: 2,
    position_ms: START + 2000,
    planned_concurrency: 2,
  });
  render(
    <TrafficFrameView
      frame={frame}
      label="Trial 1"
      trial={trial}
      phaseError={false}
      observation={{ at: START + 2000, from: START, to: START + 10000 }}
    />,
  );
  await screen.findByTestId("trend");
  expect(plan().at(-1)).toMatchObject({ time: START + 30000, value: 8 });
  expect(plan()).toContainEqual(
    expect.objectContaining({ time: START + 10000, value: 8 }),
  );
  expect(
    JSON.parse(screen.getByTestId("trend").getAttribute("data-observation")!),
  ).toMatchObject({ at: START + 2000 });
  expect(
    JSON.parse(screen.getByTestId("trend").getAttribute("data-observation")!),
  ).toMatchObject({ from: START, to: START + 10000 });
  fireEvent.click(screen.getByRole("button", { name: "查看完整计划" }));
  expect(
    JSON.parse(screen.getByTestId("trend").getAttribute("data-observation")!),
  ).toMatchObject({ from: START, to: START + 30000 });
});

it("clips the nominal curve only to an explicit user time range", async () => {
  render(
    <TrafficFrameView
      frame={frame}
      label="Trial 1"
      trial={rampTrial()}
      phaseError={false}
      range={{ from: START + 5000, to: START + 15000 }}
      observation={{ at: START + 7000, from: START + 5000, to: START + 10000 }}
    />,
  );
  await screen.findByTestId("trend");
  expect(plan()[0]).toMatchObject({ time: START + 5000, value: 4 });
  expect(plan().at(-1)).toMatchObject({ time: START + 15000, value: 8 });
  expect(
    plan().every(
      (row) =>
        Number(row.time) >= START + 5000 && Number(row.time) <= START + 15000,
    ),
  ).toBe(true);
});

it("draws a constant target across the observed range without inventing a segmented plan", async () => {
  const rendered = render(
    view({ load_profile: { target_concurrency: 8, load: null } }, 5),
  );
  await screen.findByTestId("trend");
  expect(plan()).toEqual([
    expect.objectContaining({ time: START, value: 8 }),
    expect.objectContaining({ time: START + 30000, value: 8 }),
  ]);
  expect(rendered.container.textContent).toContain("固定负载");
});

it("keeps an unknown profile without an invented target curve", async () => {
  const rendered = render(view(undefined, 5));
  await screen.findByTestId("trend");
  expect(plan()).toEqual([]);
  expect(rendered.container.textContent).toContain("未设置分段计划");
  expect(rendered.container.textContent).toContain("计划值未知");
});

it("preserves bucket intervals, observed zero, unknown values and gaps in the actual curve", async () => {
  const series = new Map([
    [
      "actual_in_flight_concurrency",
      [
        {
          time: START,
          end_time: START + 10000,
          value: 0,
          availability: "available",
        },
        {
          time: START + 10000,
          end_time: START + 20000,
          value: null,
          availability: "unavailable",
        },
        {
          time: START + 30000,
          end_time: START + 40000,
          value: 2,
          availability: "available",
        },
      ],
    ],
  ]);
  render(view(rampTrial(), 5, series));
  await screen.findByTestId("trend");
  const actual = rows().filter((row) => row.series_kind !== "planned");
  expect(actual.map((row) => [row.time, row.value])).toEqual([
    [START, 0],
    [START + 10000, 0],
    [START + 10000, null],
    [START + 20000, null],
    [START + 20000, null],
    [START + 30000, 2],
    [START + 40000, 2],
  ]);
  expect(actual.every((row) => row.series === "实际负载 · 10 秒均值")).toBe(
    true,
  );
  expect(screen.getByText("请求阶段明细").closest("details")?.open).toBe(false);
});

it("compares request-rate targets with offered rate and keeps Session units separate", async () => {
  const series = new Map([
    [
      "offered_rps",
      [
        {
          time: START,
          end_time: START + 10000,
          value: 3,
          availability: "available",
        },
      ],
    ],
    [
      "actual_in_flight_concurrency",
      [
        {
          time: START,
          end_time: START + 10000,
          value: 7,
          availability: "available",
        },
      ],
    ],
    [
      "actual_session_rate",
      [
        {
          time: START,
          end_time: START + 10000,
          value: 2,
          availability: "available",
        },
      ],
    ],
  ]);
  const rendered = render(
    view({ load_profile: { target_request_rate: 10 } }, 5, series),
  );
  await screen.findByTestId("trend");
  expect(
    rows()
      .filter((row) => row.series_kind !== "planned")
      .map((row) => row.value),
  ).toEqual([3, 3]);
  expect(
    plan().every((row) => row.metric === "offered_rps" && row.unit === "req/s"),
  ).toBe(true);
  rendered.rerender(
    view({ load_profile: { target_session_rate: 10 } }, 5, series),
  );
  expect(plan().map((row) => row.value)).toEqual([10, 10]);
  expect(
    plan().every(
      (row) =>
        row.metric === "actual_session_rate" && row.unit === "sessions/s",
    ),
  ).toBe(true);
  expect(
    rows()
      .filter((row) => row.series_kind !== "planned")
      .map((row) => row.value),
  ).toEqual([2, 2]);
});
