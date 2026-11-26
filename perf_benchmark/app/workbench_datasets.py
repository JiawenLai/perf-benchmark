"""List local datasets by workspace folder without opening dataset rows."""

from pathlib import Path
import re

from perf_benchmark.plugins.loader.hf_datasets import resolve_local_files


_SPLIT_FILE = re.compile(r"^(train|test|validation|valid|dev)(?:$|[-_.])", re.IGNORECASE)


def _entries(directory: Path) -> list[Path]:
    try:
        return sorted(directory.iterdir())
    except OSError:
        return []


def _visible(path: Path) -> bool:
    return not path.name.startswith(".") and not path.is_symlink()


def _file_choices(root, directory, label, suffixes, *, split_folder=False, allow_directory=True):
    candidates = [path for path in _entries(directory)
                  if path.suffix.lower() in suffixes and (path.is_symlink() or path.is_file())]
    files = [path for path in candidates if _visible(path)]
    if not files:
        return []
    if len(files) == 1:
        return [{"value": files[0].relative_to(root).as_posix(), "label": label}]
    if (allow_directory and len(files) == len(candidates)
            and (split_folder or not any(_SPLIT_FILE.match(path.stem) for path in files))):
        return [{"value": directory.relative_to(root).as_posix(), "label": label}]
    return [{"value": path.relative_to(root).as_posix(), "label": f"{label} / {path.stem}"} for path in files]


def _recursive_choices(root, directory, label, suffixes):
    try:
        files = resolve_local_files(str(directory), base_dir=root, suffixes=suffixes, recursive=True)
    except (OSError, ValueError):
        return []
    selected = files[0] if len(files) == 1 and files[0].parent == directory else directory
    return [{"value": selected.relative_to(root).as_posix(), "label": label}]


def file_choices(root: Path, suffixes: frozenset[str], *, recursive: bool = False) -> list[dict[str, str]]:
    choices = []
    for group in _entries(root):
        if not _visible(group) or not group.is_dir():
            continue
        subsets = [path for path in _entries(group) if _visible(path) and path.is_dir()]
        splits = [path for path in subsets if _SPLIT_FILE.fullmatch(path.name)] if recursive else []
        direct = _file_choices(root, group, group.name, suffixes, allow_directory=not splits)
        if recursive:
            if not splits and len(direct) <= 1:
                choices.extend(_recursive_choices(root, group, group.name, suffixes))
                continue
            choices.extend(direct)
            for subset in splits or subsets:
                choices.extend(_recursive_choices(root, subset, f"{group.name} / {subset.name}", suffixes))
        else:
            choices.extend(direct)
            for subset in subsets:
                choices.extend(_file_choices(root, subset, f"{group.name} / {subset.name}",
                                             suffixes, split_folder=True))
    return choices


def saved_choices(root: Path, split: str | None) -> list[dict[str, str]]:
    choices = []
    for group in _entries(root):
        if not _visible(group) or not group.is_dir():
            continue
        markers = [group / "state.json", group / "dataset_dict.json"]
        if not any(_visible(path) and path.is_file() for path in markers):
            continue
        if split and (group / "dataset_dict.json").is_file():
            state = group / split / "state.json"
            if state.parent.parent != group or not _visible(state.parent) or not _visible(state) or not state.is_file():
                continue
        choices.append({"value": str(group), "label": group.name})
    return choices
