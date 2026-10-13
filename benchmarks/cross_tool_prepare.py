"""Create a tiny local tokenizer and fixed payload for real client comparisons."""

import argparse
import json
from pathlib import Path

from tokenizers import Tokenizer, decoders, models, pre_tokenizers
from transformers import PreTrainedTokenizerFast


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    tokenizer = Tokenizer(models.WordLevel({"[UNK]": 0, "A": 1, "user": 2, "assistant": 3}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    tokenizer.decoder = decoders.WordPiece(prefix="##", cleanup=False)
    fast = PreTrainedTokenizerFast(tokenizer_object=tokenizer, unk_token="[UNK]", model_max_length=4096)
    fast.chat_template = "{% for message in messages %}{{ message['content'] }}{% endfor %}"
    fast.save_pretrained(args.output / "tokenizer")
    prompt = " ".join(["A"] * 32)
    assert len(fast.encode(prompt, add_special_tokens=False)) == 32
    assert len(fast.encode(" A" * 8, add_special_tokens=False)) == 8
    rows = [{"messages": [{"role": "user", "content": prompt}], "input_tokens": 32, "max_tokens": 8} for _ in range(40)]
    (args.output / "requests.json").write_text(json.dumps(rows), encoding="utf-8")
    print(json.dumps({"tokenizer": str(args.output / "tokenizer"), "requests": str(args.output / "requests.json"), "input_tokens": 32, "output_tokens": 8}))


if __name__ == "__main__":
    main()
