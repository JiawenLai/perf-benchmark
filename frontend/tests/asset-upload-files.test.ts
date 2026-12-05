import { expect, it, vi } from "vitest";
import { filesFromDrop, filesFromPicker } from "../src/asset-upload-files";

function file(name: string): FileSystemEntry {
  return {
    name,
    isFile: true,
    isDirectory: false,
    file: (done: (f: File) => void) => done(new File([name], name)),
  } as FileSystemFileEntry;
}

function directory(
  name: string,
  ...batches: FileSystemEntry[][]
): FileSystemEntry {
  return {
    name,
    isFile: false,
    isDirectory: true,
    createReader: () => {
      const pages = [...batches];
      return {
        readEntries: (done: (entries: FileSystemEntry[]) => void) =>
          done(pages.shift() ?? []),
      };
    },
  } as FileSystemDirectoryEntry;
}

function drop(...roots: FileSystemEntry[]) {
  const items = roots.map((entry) => ({
    kind: "file",
    webkitGetAsEntry: vi.fn(() => entry),
  }));
  return { transfer: { items, files: [] } as unknown as DataTransfer, items };
}

it("reads every directory batch and uploads paths relative to a single selected folder", async () => {
  const rows = file("rows.jsonl");
  const root = directory(
    "dataset",
    [file(".DS_Store"), directory("train", [rows])],
    [directory(".cache", [rows]), directory("test", [rows])],
  );
  const result = await filesFromDrop(drop(root).transfer);
  expect(result.map(({ path }) => path)).toEqual([
    "train/rows.jsonl",
    "test/rows.jsonl",
  ]);
});

it("captures all roots during drop and keeps names when folders and loose files are mixed", async () => {
  const { transfer, items } = drop(
    directory("one", [file("rows.jsonl")]),
    directory("two", [file("rows.jsonl")]),
    file("notes.txt"),
  );
  const pending = filesFromDrop(transfer);
  items.forEach((item) => expect(item.webkitGetAsEntry).toHaveBeenCalledOnce());
  expect((await pending).map(({ path }) => path)).toEqual([
    "one/rows.jsonl",
    "two/rows.jsonl",
    "notes.txt",
  ]);
  const withEmpty = drop(
    directory("one", [file("rows.jsonl")]),
    directory("empty"),
  );
  expect(
    (await filesFromDrop(withEmpty.transfer)).map(({ path }) => path),
  ).toEqual(["one/rows.jsonl"]);
});

it("handles file-only drag data and reports an empty folder", async () => {
  const loose = new File(["{}"], "rows.jsonl");
  const transfer = { files: [loose] } as unknown as DataTransfer;
  expect(await filesFromDrop(transfer)).toEqual(filesFromPicker([loose]));
  await expect(
    filesFromDrop(drop(directory("empty")).transfer),
  ).rejects.toThrow("非隐藏文件");
});
