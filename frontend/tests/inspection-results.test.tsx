import { afterEach, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import InspectionResults from "../src/InspectionResults";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("keeps the committed issue count and exposes a timed-out judge and unknown mirror coverage", async () => {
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
                    coverage: null,
                    source_coverage: { saved: 4 },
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
                    status: "issue",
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
  fireEvent.click(screen.getByText("查看已提交的判定"));
  expect(await screen.findByText("turn-retry")).toBeInTheDocument();
  expect(
    fetcher.mock.calls.every(([url]) => url.searchParams.get("trial") === "t"),
  ).toBe(true);
  client.clear();
});
