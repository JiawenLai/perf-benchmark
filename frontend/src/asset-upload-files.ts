export type UploadFile = { file: File; path: string };

// Match the workbench upload limit while traversing a directory.
const MAX_FILES = 10_000;
const FILE_LIMIT_MESSAGE = "每次最多上传 10,000 个文件。";

function relativeFiles(
  files: UploadFile[],
  stripCommonRoot: boolean,
): UploadFile[] {
  const first = files[0]?.path ?? "";
  const root = first.slice(0, first.indexOf("/") + 1);
  const prefix =
    stripCommonRoot && files.every(({ path }) => path.startsWith(root))
      ? root
      : "";
  const visible = files.flatMap(({ file, path }) => {
    const relative = path.slice(prefix.length);
    return relative.split("/").some((part) => part.startsWith("."))
      ? []
      : [{ file, path: relative }];
  });
  if (!visible.length) throw new Error("请选择至少一个非隐藏文件。");
  if (visible.length > MAX_FILES) throw new Error(FILE_LIMIT_MESSAGE);
  return visible;
}

export function filesFromPicker(files: File[]) {
  return relativeFiles(
    files.map((file) => ({ file, path: file.webkitRelativePath || file.name })),
    true,
  );
}

export async function filesFromDrop(transfer: DataTransfer) {
  // The drag data store is readable only during the drop event. Capture all
  // top-level entries before the first asynchronous directory read.
  const roots = Array.from(transfer.items ?? [])
    .filter((item) => item.kind === "file")
    .map((item) => item.webkitGetAsEntry?.() ?? item.getAsFile());
  if (!roots.length) return filesFromPicker(Array.from(transfer.files));

  const files: UploadFile[] = [];
  async function visit(
    entry: FileSystemEntry | File,
    parent: string,
  ): Promise<void> {
    if ((parent || roots.length > 1) && entry.name.startsWith(".")) return;
    const path =
      "isDirectory" in entry
        ? parent + entry.name
        : entry.webkitRelativePath || entry.name;
    if ("isDirectory" in entry && entry.isDirectory) {
      const reader = (entry as FileSystemDirectoryEntry).createReader();
      for (;;) {
        const children = await new Promise<FileSystemEntry[]>(
          (resolve, reject) => reader.readEntries(resolve, reject),
        );
        if (!children.length) return;
        for (const child of children) await visit(child, path + "/");
      }
    }
    const file =
      "isFile" in entry
        ? await new Promise<File>((resolve, reject) =>
            (entry as FileSystemFileEntry).file(resolve, reject),
          )
        : entry;
    files.push({ file, path });
    if (files.length > MAX_FILES) throw new Error(FILE_LIMIT_MESSAGE);
  }
  for (const root of roots) {
    if (!root) throw new Error("无法读取拖入的内容，请使用选择按钮重试。");
    await visit(root, "");
  }
  return relativeFiles(files, roots.length === 1);
}
