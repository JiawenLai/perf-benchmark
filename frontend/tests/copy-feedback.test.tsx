import { StrictMode } from "react";
import { afterEach, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { toast } from "sonner";
import CopyButton from "../src/CopyButton";
import { OperationToaster } from "../src/operation-feedback";

afterEach(() => {
  cleanup();
  toast.dismiss();
  vi.restoreAllMocks();
});

function clipboard(writeText: ReturnType<typeof vi.fn>) {
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText },
  });
}

it("copies once and updates the same notice when the clipboard settles under StrictMode", async () => {
  let complete!: () => void;
  const write = vi.fn(
    () =>
      new Promise<void>((resolve) => {
        complete = resolve;
      }),
  );
  clipboard(write);
  render(
    <StrictMode>
      <CopyButton value="private-request-id" label="复制请求 ID" />
      <OperationToaster />
    </StrictMode>,
  );
  const button = screen.getByRole("button", { name: "复制请求 ID" });
  button.focus();
  fireEvent.click(button);
  fireEvent.click(button);
  expect(write).toHaveBeenCalledTimes(1);
  const notice = await screen.findByTestId("operation-toast");
  expect(notice).toHaveAttribute("data-kind", "loading");
  expect(button).not.toBeDisabled();
  expect(button).toHaveAttribute("aria-disabled", "true");
  expect(button).toHaveAttribute("aria-busy", "true");
  expect(button).toHaveFocus();
  expect(notice).not.toHaveTextContent("private-request-id");
  const container = notice.closest("[data-sonner-toast]");
  await act(async () => complete());
  await waitFor(() =>
    expect(screen.getByTestId("operation-toast")).toHaveAttribute(
      "data-kind",
      "success",
    ),
  );
  expect(
    screen.getByTestId("operation-toast").closest("[data-sonner-toast]"),
  ).toBe(container);
  expect(screen.getAllByTestId("operation-toast")).toHaveLength(1);
  expect(button).toBeEnabled();
  expect(button).toHaveAttribute("aria-disabled", "false");
  expect(button).toHaveAttribute("aria-busy", "false");
});

it("keeps manual fallback on clipboard denial and lets a retry replace the error notice", async () => {
  const write = vi
    .fn()
    .mockRejectedValueOnce(new Error("private detail"))
    .mockResolvedValueOnce(undefined);
  clipboard(write);
  render(
    <>
      <CopyButton value="request-id" label="复制请求 ID" />
      <OperationToaster />
    </>,
  );
  const button = screen.getByRole("button", { name: "复制请求 ID" });
  fireEvent.click(button);
  await waitFor(() =>
    expect(screen.getByTestId("operation-toast")).toHaveAttribute(
      "data-kind",
      "error",
    ),
  );
  expect(screen.getByRole("alert")).toHaveTextContent("手动选择编号");
  expect(screen.getByTestId("operation-toast")).not.toHaveTextContent(
    "private detail",
  );
  fireEvent.click(button);
  await waitFor(() =>
    expect(screen.getByTestId("operation-toast")).toHaveAttribute(
      "data-kind",
      "success",
    ),
  );
  expect(write).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(screen.getAllByTestId("operation-toast")).toHaveLength(1);
});

it("does not report an old request as copied after the viewed identity changes", async () => {
  let complete!: () => void;
  const write = vi
    .fn()
    .mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          complete = resolve;
        }),
    )
    .mockResolvedValue(undefined);
  clipboard(write);
  const view = (value: string) => (
    <>
      <CopyButton value={value} label="复制请求 ID" />
      <OperationToaster />
    </>
  );
  const { rerender } = render(view("old-request"));
  fireEvent.click(screen.getByRole("button", { name: "复制请求 ID" }));
  await screen.findByTestId("operation-toast");
  rerender(view("new-request"));
  await act(async () => complete());
  await waitFor(() =>
    expect(screen.queryByTestId("operation-toast")).not.toBeInTheDocument(),
  );
  fireEvent.click(screen.getByRole("button", { name: "复制请求 ID" }));
  await waitFor(() =>
    expect(screen.getByTestId("operation-toast")).toHaveAttribute(
      "data-kind",
      "success",
    ),
  );
  expect(write).toHaveBeenLastCalledWith("new-request");
});

it("dismisses its pending notice on unmount and ignores the late clipboard completion", async () => {
  let complete!: () => void;
  clipboard(
    vi.fn(
      () =>
        new Promise<void>((resolve) => {
          complete = resolve;
        }),
    ),
  );
  const { rerender } = render(
    <>
      <CopyButton value="old-request" label="复制请求 ID" />
      <OperationToaster />
    </>,
  );
  fireEvent.click(screen.getByRole("button", { name: "复制请求 ID" }));
  await screen.findByTestId("operation-toast");
  rerender(<OperationToaster />);
  await act(async () => complete());
  await waitFor(() =>
    expect(screen.queryByTestId("operation-toast")).not.toBeInTheDocument(),
  );
});
