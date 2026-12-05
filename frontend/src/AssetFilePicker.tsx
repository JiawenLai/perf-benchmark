import { useEffect, useId, useRef, useState } from "react";
import { CaretDownIcon, FileIcon, FolderOpenIcon } from "@phosphor-icons/react";

export default function AssetFilePicker({
  label,
  disabled,
  onChoose,
}: {
  label: string;
  disabled: boolean;
  onChoose: (files: File[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const wrapper = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!open) return;
    const form = wrapper.current?.closest("form");
    const close = () => setOpen(false);
    const outside = (event: PointerEvent) => {
      if (!wrapper.current?.contains(event.target as Node)) close();
    };
    document.addEventListener("pointerdown", outside);
    form?.addEventListener("drop", close);
    return () => {
      document.removeEventListener("pointerdown", outside);
      form?.removeEventListener("drop", close);
    };
  }, [open]);

  function browse(directory: boolean) {
    if (disabled || !input.current) return;
    input.current.toggleAttribute("webkitdirectory", directory);
    setOpen(false);
    trigger.current?.focus();
    input.current.click();
  }

  return (
    <div
      className="asset-picker"
      ref={wrapper}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
      onKeyDown={(event) => {
        if (event.key === "Escape" && open) {
          event.preventDefault();
          setOpen(false);
          trigger.current?.focus();
        }
      }}
    >
      <input
        hidden
        type="file"
        multiple
        ref={input}
        aria-label="本地资源"
        disabled={disabled}
        onChange={(event) => {
          const files = Array.from(event.currentTarget.files ?? []);
          event.currentTarget.value = "";
          if (files.length) onChoose(files);
        }}
      />
      <button
        type="button"
        ref={trigger}
        disabled={disabled}
        aria-expanded={open && !disabled}
        aria-controls={open && !disabled ? id : undefined}
        onClick={() => setOpen(!open)}
      >
        {label} <CaretDownIcon size={14} aria-hidden="true" />
      </button>
      {open && !disabled && (
        <div
          className="asset-picker-options"
          id={id}
          role="group"
          aria-label="浏览本机"
        >
          <button type="button" onClick={() => browse(false)}>
            <FileIcon size={16} aria-hidden="true" />
            浏览文件…
          </button>
          <button type="button" onClick={() => browse(true)}>
            <FolderOpenIcon size={16} aria-hidden="true" />
            浏览文件夹…
          </button>
        </div>
      )}
    </div>
  );
}
