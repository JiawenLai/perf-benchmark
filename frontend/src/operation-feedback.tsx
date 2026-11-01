import { useEffect, useRef } from "react";
import { Toaster, toast } from "sonner";
import {
  CheckCircleIcon,
  CircleNotchIcon,
  InfoIcon,
  WarningCircleIcon,
  XIcon,
} from "@phosphor-icons/react";
import "./operation-feedback.css";

type NoticeKind = "loading" | "success" | "error" | "info";
type NoticeOptions = {
  id?: string | number;
  description?: string;
};

const noticeIcons = {
  loading: CircleNotchIcon,
  success: CheckCircleIcon,
  error: WarningCircleIcon,
  info: InfoIcon,
};

function showNotice(
  kind: NoticeKind,
  title: string,
  options: NoticeOptions = {},
) {
  const Icon = noticeIcons[kind];
  return toast.custom(
    (id) => (
      <div
        className={`operation-notice operation-notice-${kind}`}
        data-testid="operation-toast"
        data-kind={kind}
      >
        <Icon className="operation-notice-icon" size={21} aria-hidden="true" />
        <div className="operation-notice-content">
          <strong>{title}</strong>
          {options.description && <p>{options.description}</p>}
        </div>
        {kind !== "loading" && (
          <button
            className="operation-notice-close"
            type="button"
            aria-label="关闭通知"
            onClick={() => toast.dismiss(id)}
          >
            <XIcon size={16} aria-hidden="true" />
          </button>
        )}
      </div>
    ),
    {
      id: options.id,
      duration: kind === "loading" ? Infinity : kind === "error" ? 8000 : 4000,
      dismissible: kind !== "loading",
    },
  );
}

export const notify = {
  loading: (title: string, options?: NoticeOptions) =>
    showNotice("loading", title, options),
  success: (title: string, options?: NoticeOptions) =>
    showNotice("success", title, options),
  error: (title: string, options?: NoticeOptions) =>
    showNotice("error", title, options),
  info: (title: string, options?: NoticeOptions) =>
    showNotice("info", title, options),
  dismiss: (id?: string | number) => toast.dismiss(id),
};

export function OperationToaster() {
  const container = useRef<HTMLElement>(null);
  useEffect(() => {
    const section = container.current;
    if (!section) return;
    const syncNotices = () => {
      const notices = Array.from(
        section.querySelectorAll<HTMLElement>("[data-sonner-toast]"),
      );
      const available = notices.filter(
        (notice) =>
          notice.dataset.visible === "true" &&
          notice.dataset.removed !== "true",
      );
      const active = section.ownerDocument.activeElement;
      const focusedNotice = notices.find((notice) => notice.contains(active));
      if (
        focusedNotice &&
        !available.includes(focusedNotice) &&
        available.length
      )
        available[0].focus({ preventScroll: true });
      // The last toast keeps Sonner's focus restoration. Only overflow is inert.
      for (const notice of notices) {
        const hidden = notice.dataset.visible === "false";
        if (notice.inert !== hidden) notice.inert = hidden;
      }
    };
    syncNotices();
    const observer = new MutationObserver(syncNotices);
    observer.observe(section, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ["data-visible", "data-removed"],
    });
    return () => observer.disconnect();
  }, []);
  return (
    <Toaster
      ref={container}
      className="workbench-feedback"
      theme="light"
      position="top-center"
      visibleToasts={3}
      gap={12}
      offset={24}
      mobileOffset={16}
      customAriaLabel="操作反馈"
      containerAriaLabel="操作反馈"
    />
  );
}
