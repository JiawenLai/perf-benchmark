"""Compare the exact frozen texts with installed tokenizer implementations, without inference."""

import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path

from transformers import AutoTokenizer


def sha(value):
    return hashlib.sha256(value.encode()).hexdigest()


def capture(tokenizer, prompts, *, template_owner=None):
    template_owner = template_owner if template_owner is not None else tokenizer
    rows = []
    for index, prompt in enumerate(prompts):
        messages = [{"role": "user", "content": prompt}]
        rendered = template_owner.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
        )
        ids = tokenizer.encode(rendered, add_special_tokens=False)
        rows.append({"index": index, "content_sha256": sha(prompt),
                     "template_sha256": sha(rendered), "content_chars": len(prompt),
                     "content_tokens": len(tokenizer.encode(prompt, add_special_tokens=False)),
                     "template_tokens": len(ids), "ids_sha256": sha(json.dumps(ids))})
    backend = tokenizer.backend_tokenizer.to_str()
    parsed = json.loads(backend)
    return {"class": type(tokenizer).__name__, "module": type(tokenizer).__module__,
            "backend_sha256": sha(backend), "chat_template_sha256": sha(str(template_owner.chat_template)),
            "normalizer": parsed.get('normalizer'), "pre_tokenizer": parsed.get('pre_tokenizer'),
            "post_processor": parsed.get('post_processor'),
            "total_template_tokens": sum(row['template_tokens'] for row in rows), "rows": rows}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', required=True)
    parser.add_argument('--prompts', required=True)
    parser.add_argument('--processor', action='store_true')
    parser.add_argument('--sglang-tokenizer', action='store_true')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    prompts = json.loads(Path(args.prompts).read_text(encoding='utf-8'))
    result = {"model": args.model, "versions": {name: importlib.metadata.version(name)
              for name in ('transformers', 'tokenizers')},
              "files": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in Path(args.model).glob('*') if p.is_file() and p.name in {
                            'tokenizer.json', 'tokenizer_config.json', 'chat_template.jinja', 'config.json', 'preprocessor_config.json'}},
              "auto_tokenizer": capture(AutoTokenizer.from_pretrained(args.model, local_files_only=True), prompts)}
    if args.processor:
        from transformers import AutoProcessor
        processor = AutoProcessor.from_pretrained(args.model, local_files_only=True)
        result['auto_processor_class'] = type(processor).__name__
        result['processor_tokenizer'] = capture(processor.tokenizer, prompts, template_owner=processor)
    if args.sglang_tokenizer:
        from sglang.srt.hf_transformers_utils import get_tokenizer
        tokenizer = get_tokenizer(args.model, tokenizer_mode='auto', trust_remote_code=False)
        result['sglang_tokenizer'] = capture(tokenizer, prompts)
    encoded = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(encoded)
        print(args.output)
    else:
        print(encoded)


if __name__ == '__main__':
    main()
