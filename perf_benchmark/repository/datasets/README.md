# Bundled dataset assets

This directory contains the text corpora bundled with the benchmark distribution. They are
used as optional sources by the `synthetic-token` reader; a manifest must opt in with a
`corpus.path` field. When `corpus` is omitted, synthetic-token generates text from the selected
tokenizer vocabulary instead.

| File | Origin | Typical use |
| --- | --- | --- |
| `pg1184.txt` | Project Gutenberg, PG 1184 | Long-context and multi-turn synthetic prompts |
| `shakespeare.txt` | Shakespeare corpus from the legacy benchmark | Corpus-based synthetic prompts and compatibility examples |

The files are copied into both the Python package repository and the top-level `repository/`
directory of the onedir release. Paths in a source checkout normally use
`perf_benchmark/repository/datasets/<file>`; paths in a compiled release use
`repository/datasets/<file>`.

Example manifest fragment:

```json
{
  "corpus": {
    "path": "../../repository/datasets/pg1184.txt",
    "chunk_chars": 65536
  }
}
```
