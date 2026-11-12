import { afterEach, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { QualitySummaryView, QualityTurnView } from "../src/ResponseQuality";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function show(element: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{element}</MemoryRouter>
    </QueryClientProvider>,
  );
}

it("shows disabled quality without requesting or implying a pass", () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  show(<QualitySummaryView id="run" enabled={false} />);
  expect(screen.getByLabelText("回答质量")).toHaveTextContent("已关闭");
  expect(fetch).not.toHaveBeenCalled();
});

it("shows pending, partial, missing and error counts separately", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(
      async () =>
        new Response(
          JSON.stringify({
            enabled: true,
            phase: "collecting",
            quality_state: { pending: 2, errors: 1 },
            items: [
              {
                checker_id: "rules",
                config_fingerprint: "a",
                expected_count: 3,
                recorded_count: 2,
                complete_count: 0,
                pass_count: 0,
                fail_count: 0,
                inconclusive_count: 1,
                not_applicable_count: 1,
                error_count: 0,
                missing_count: 1,
                unmatched_count: 0,
              },
            ],
          }),
        ),
    ),
  );
  show(<QualitySummaryView id="run" enabled />);
  expect(await screen.findByText(/已记录 2\/3/)).toHaveTextContent(
    "无法判定 1",
  );
  expect(screen.getByLabelText("回答质量")).toHaveTextContent("缺失 1");
  expect(screen.getByLabelText("回答质量")).toHaveTextContent("待检查 2");
  expect(screen.getByLabelText("回答质量")).toHaveTextContent("处理错误 1");
});

it("keeps no-text and judge error Attempt details visible without answer text", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(
      async () =>
        new Response(
          JSON.stringify({
            total: 2,
            items: [
              {
                attempt_no: 1,
                checker_id: "rules",
                status: "not_applicable",
                complete: false,
                reason_codes: ["no_text"],
                input_chars: 0,
                checked_chars: 0,
                matched: true,
              },
              {
                attempt_no: 2,
                checker_id: "judge",
                status: "error",
                complete: false,
                reason_codes: ["judge_timeout"],
                input_chars: 10,
                checked_chars: 0,
                matched: true,
              },
            ],
          }),
        ),
    ),
  );
  show(<QualityTurnView id="run" turn="turn" enabled />);
  const section = await screen.findByLabelText("本请求回答质量");
  await waitFor(() => expect(section).toHaveTextContent("no_text"));
  expect(section).toHaveTextContent("judge_timeout");
  expect(section).toHaveTextContent("不完整");
});
