"""Reproduce tokenizer-file rule overrides offline, with one-field causal probes.

This is a diagnostic only: model files, project dependencies, serving containers,
and formal benchmark outputs are never changed.
"""

from __future__ import annotations

import argparse
import ast
import copy
import hashlib
import importlib.metadata
import inspect
import json
import unicodedata
from pathlib import Path

from tokenizers import Tokenizer
from transformers import AutoTokenizer


def sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def observations(backend, rendered: list[str]) -> dict:
    ids = [backend.encode(text, add_special_tokens=False).ids for text in rendered]
    return {"counts": [len(row) for row in ids], "total": sum(map(len, ids)),
            "ids_sha256": [sha(json.dumps(row)) for row in ids]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--prompts", type=Path, required=True)
    parser.add_argument("--remote-diagnostic", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--check-file-contract", action="store_true")
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError("use a fresh diagnostic output path")
    prompts = json.loads(args.prompts.read_text())
    remote_record = json.loads(args.remote_diagnostic.read_text())
    remote = json.loads(remote_record["stdout"])
    tokenizer_file = args.model / "tokenizer.json"
    original_state = json.loads(tokenizer_file.read_text())
    file_hashes_before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                          for path in args.model.iterdir() if path.is_file()}
    auto = AutoTokenizer.from_pretrained(str(args.model), local_files_only=True)
    native = Tokenizer.from_file(str(tokenizer_file))
    auto_state = json.loads(auto.backend_tokenizer.to_str())
    rendered = [auto.apply_chat_template([{"role": "user", "content": prompt}],
                                         tokenize=False, add_generation_prompt=True,
                                         enable_thinking=False) for prompt in prompts]
    original = observations(native, rendered)
    actual = observations(auto.backend_tokenizer, rendered)
    public_ids = [auto.encode(text, add_special_tokens=False) for text in rendered]
    assert [sha(json.dumps(row)) for row in public_ids] == actual["ids_sha256"]
    regex_path = ("pre_tokenizer", "pretokenizers", 0, "pattern", "Regex")
    trim_path = ("pre_tokenizer", "pretokenizers", 1, "trim_offsets")

    def replace_field(state, path, value):
        destination = state
        for key in path[:-1]:
            destination = destination[key]
        destination[path[-1]] = value

    variants = {}
    for label, fields in (("restore_regex_only", [regex_path]),
                          ("restore_trim_offsets_only", [trim_path]),
                          ("restore_both", [regex_path, trim_path])):
        state = copy.deepcopy(auto_state)
        for path in fields:
            source = original_state
            for key in path:
                source = source[key]
            replace_field(state, path, source)
        variants[label] = observations(Tokenizer.from_str(json.dumps(state)), rendered)
    minimal = None
    candidates = []
    for prompt in prompts:
        for index, char in enumerate(prompt):
            if unicodedata.category(char).startswith("M"):
                candidates.append(prompt[max(0, index - 1):index + 1])
                candidates.append(prompt[max(0, index - 2):index + 2])

    def wrong_count(text):
        return len(native.encode(text, add_special_tokens=False).ids) != len(auto.encode(text, add_special_tokens=False))

    for candidate in dict.fromkeys(candidates):
        if not wrong_count(candidate):
            continue
        changed = True
        while changed:
            changed = False
            for index in range(len(candidate)):
                reduced = candidate[:index] + candidate[index + 1:]
                if wrong_count(reduced):
                    candidate, changed = reduced, True
                    break
        minimal = {"text": candidate, "codepoints": [f"U+{ord(char):04X}" for char in candidate],
                   "file_ids": native.encode(candidate, add_special_tokens=False).ids,
                   "auto_ids": auto.encode(candidate, add_special_tokens=False),
                   "single_deletion_checks": [{"remove_index": index,
                       "count_mismatch_remains": wrong_count(candidate[:index] + candidate[index + 1:])}
                      for index in range(len(candidate))]}
        break
    source_file = Path(inspect.getfile(type(auto)))
    source = source_file.read_text()
    source_tree = ast.parse(source)
    locations = []
    for node in ast.walk(source_tree):
        if isinstance(node, ast.Assign):
            if any(isinstance(target, ast.Name) and target.id == "PRETOKENIZE_REGEX" for target in node.targets):
                locations.append({"symbol": "PRETOKENIZE_REGEX", "line": node.lineno, "end_line": node.end_lineno})
            if any(isinstance(target, ast.Attribute) and target.attr in {"_tokenizer", "pre_tokenizer"} for target in node.targets):
                locations.append({"symbol": ast.unparse(node.targets[0]), "line": node.lineno, "end_line": node.end_lineno})
    file_hashes_after = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                         for path in args.model.iterdir() if path.is_file()}
    assert file_hashes_before == file_hashes_after
    remote_rows = remote["auto_tokenizer"]["rows"]
    versions = {name: importlib.metadata.version(name) for name in ("transformers", "tokenizers")}
    result = {
        "versions": versions, "class": type(auto).__name__, "module": type(auto).__module__,
        "model_files": file_hashes_before, "model_files_unchanged": True,
        "formal_prompts_sha256": hashlib.sha256(args.prompts.read_bytes()).hexdigest(),
        "remote_evidence_path": str(args.remote_diagnostic.resolve()),
        "same_rendered_chat_as_remote": [sha(text) for text in rendered] == [row["template_sha256"] for row in remote_rows],
        "same_ids_as_remote": actual["ids_sha256"] == [row["ids_sha256"] for row in remote_rows],
        "same_counts_as_remote": actual["counts"] == [row["template_tokens"] for row in remote_rows],
        "original_file_backend": original, "auto_tokenizer": actual,
        "file_contract_preserved": original["ids_sha256"] == actual["ids_sha256"],
        "file_pre_tokenizer": original_state["pre_tokenizer"], "auto_pre_tokenizer": auto_state["pre_tokenizer"],
        "causal_one_field_changes": variants,
        "causal_checks": {"regex_only_restores_file_ids": variants["restore_regex_only"]["ids_sha256"] == original["ids_sha256"],
                          "trim_only_restores_file_ids": variants["restore_trim_offsets_only"]["ids_sha256"] == original["ids_sha256"],
                          "both_restore_file_ids": variants["restore_both"]["ids_sha256"] == original["ids_sha256"]},
        "minimal_count_reproducer": minimal,
        "installed_source": {"path": str(source_file), "sha256": sha(source), "locations": locations,
                             "official_url": "https://github.com/huggingface/transformers/blob/v" + versions["transformers"] + "/src/" + type(auto).__module__.replace(".", "/") + ".py"},
        "related_primary_sources": ["https://github.com/huggingface/transformers/issues/49066",
                                    "https://github.com/huggingface/transformers/pull/49116"],
        "scope": "Offline diagnostic; no inference HTTP; causal mutations apply only to in-memory backend copies; formal results and production dependencies unchanged.",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as stream:
        json.dump(result, stream, indent=2, ensure_ascii=False)
    print(json.dumps({"output": str(args.output), "versions": versions,
                      "file_total": original["total"], "auto_total": actual["total"],
                      "same_ids_as_remote": result["same_ids_as_remote"],
                      "file_contract_preserved": result["file_contract_preserved"],
                      "causal_checks": result["causal_checks"], "minimal": minimal}))
    if args.check_file_contract and not result["file_contract_preserved"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
