# Bundled dataset assets

This directory contains the text corpora bundled with the benchmark distribution. They are
used as optional sources by the `synthetic-token` reader; a manifest must opt in with a
`corpus.path` field. When `corpus` is omitted, synthetic-token generates text from the selected
tokenizer vocabulary instead.

| File | Origin | Typical use |
| --- | --- | --- |
| `pg1184.txt` | Project Gutenberg, PG 1184 | Long-context and multi-turn synthetic prompts |
| `shakespeare.txt` | Shakespeare corpus from the legacy benchmark | Corpus-based synthetic prompts and compatibility examples |

This is the single authoritative location for bundled corpus files. It is included as Python
package data, so source checkouts, pip installations, and Docker images all resolve the same
`repository/datasets/<file>` layout. User datasets do not belong here; configure
them with `dataset.path` instead.

Example manifest fragment:

```json
{
  "corpus": {
    "path": "../../../repository/datasets/pg1184.txt",
    "chunk_chars": 65536
  }
}
```
