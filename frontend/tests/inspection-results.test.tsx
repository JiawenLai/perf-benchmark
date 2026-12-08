import { afterEach, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import InspectionResults from "../src/InspectionResults";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows official coverage and the reason a retry went uninspected after a timeout", async () => {
  const fetcher = vi.fn(
    async (url: URL) =>
      new Response(
        JSON.stringify(
          url.pathname.endsWith("inspection-summary")
            ? {
                items: [
                  {
                    availability: "available",
                    worker_state: "drain_timeout",
                    issue_count: 1,
                    auto_count: 2,
                    issue_rate: 0.5,
                    review_count: 1,
                    incomplete_count: 1,
                    recorded_attempts: 4,
                    expected_attempts: 4,
                    matched_count: 4,
                    coverage: 0.75,
                    source_coverage: {},
                  },
                ],
              }
            : {
                total: 1,
                items: [
                  {
                    id: "s",
                    turn_id: "turn-retry",
                    attempt_no: 2,
                    status: "incomplete",
                    reason: "drain_timeout",
                  },
                ],
              },
        ),
      ),
  );
  vi.stubGlobal("fetch", fetcher);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <InspectionResults id="run" trial="t" />
    </QueryClientProvider>,
  );
  expect(await screen.findByText("检查排空超时")).toBeInTheDocument();
  expect(screen.getByText("50%")).toBeInTheDocument();
  expect(screen.getByText("75%")).toBeInTheDocument();
  expect(screen.getByText("未检查").nextElementSibling).toHaveTextContent("1");
  expect(screen.queryByText(/网关/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByText("查看已提交的判定"));
  expect(await screen.findByText("turn-retry")).toBeInTheDocument();
  expect(screen.getByText("drain_timeout")).toBeInTheDocument();
  expect(
    fetcher.mock.calls.every(([url]) => url.searchParams.get("trial") === "t"),
  ).toBe(true);
  client.clear();
});

it("separates unsaved answers from queued and pending inspections", async () => {
  vi.stubGlobal("fetch", async () =>
    Response.json({
      items: [
        {
          availability: "no_auto_decisions",
          worker_state: "finished",
          source_coverage: {
            saved: 4,
            queue_full: 3,
            rejected_capacity: 2,
            send_error: 1,
            send_interrupted: 5,
            pending: 4,
          },
        },
      ],
    }),
  );
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <InspectionResults id="run" />
    </QueryClientProvider>,
  );
  expect(
    (await screen.findByText("队列已满")).nextElementSibling,
  ).toHaveTextContent("3");
  expect(screen.getByText("磁盘容量拒收").nextElementSibling).toHaveTextContent(
    "2",
  );
  expect(screen.getByText("正文发送失败").nextElementSibling).toHaveTextContent(
    "1",
  );
  expect(screen.getByText("正文发送中断").nextElementSibling).toHaveTextContent(
    "5",
  );
  client.clear();
});
