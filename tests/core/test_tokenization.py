import builtins
import hashlib
import json
import socket

import pytest

from perf_benchmark.core.tokenization import ModelTokenizer, tokenizer_assets


def test_local_text_counting_without_template(tokenizer_path, monkeypatch):
    from transformers import AutoTokenizer

    original = AutoTokenizer.from_pretrained
    calls = []
    def load(path, **kwargs):
        calls.append(kwargs)
        return original(path, **kwargs)
    def blocked(*args, **kwargs):
        raise AssertionError("local tokenization attempted network access")
    monkeypatch.setattr(AutoTokenizer, "from_pretrained", load)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    tokenizer = ModelTokenizer(tokenizer_path.name, base_dir=tokenizer_path.parent)
    assert calls == [{"local_files_only": True, "trust_remote_code": False, "use_fast": True}]
    texts = ["one two three", "", "four five"]
    assert tokenizer.count_batch(texts) == [3, 0, 2]
    assert tokenizer.count_batch(texts) == [len(tokenizer.encode(text)) for text in texts]
    assert tokenizer.count_batch([]) == []
    assert isinstance(tokenizer.decode(tokenizer.encode("one")), str)
    assert tokenizer.identity["template"] is None
    with pytest.raises(ValueError, match="chat template"):
        tokenizer.encode_chat([{"role": "user", "content": "one"}])


def test_invalid_tokenizer_configuration(tokenizer_path):
    # Missing remote IDs and plain files must both be rejected, never downloaded.
    for path in (None, "remote/model-name", tokenizer_path / "tokenizer.json"):
        with pytest.raises(ValueError, match="tokenizer path"):
            ModelTokenizer(path, base_dir=tokenizer_path.parent)
    for options in ({"enable_thinking": "false"}, {"unknown": True}):
        with pytest.raises(ValueError, match="template_options"):
            ModelTokenizer(tokenizer_path, template_options=options)


def test_chat_encoding_fingerprint_options_and_no_body_mutation(tokenizer_path):
    (tokenizer_path / "chat_template.jinja").write_text(
        "{% if tools %}{{ tools | tojson }} {% endif %}"
        "{% for message in messages %}{{ message.role }} {{ message.content }} {% endfor %}"
        "{% if add_generation_prompt %}assistant{% endif %}"
    )
    tokenizer = ModelTokenizer(tokenizer_path)
    messages = [{"role": "system", "content": "one two"}, {"role": "user", "content": "three"}]
    before = json.dumps(messages)
    assert len(tokenizer.encode_chat(messages)) == 6
    tools = [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]
    assert len(tokenizer.encode_chat(messages, tools=tools)) > 6
    assert json.dumps(messages) == before
    assert tokenizer.fingerprint == ModelTokenizer(tokenizer_path).fingerprint
    changed = ModelTokenizer(tokenizer_path, template_options={"add_generation_prompt": False})
    assert changed.fingerprint != tokenizer.fingerprint
    assert len(changed.encode_chat(messages)) == 5
    (tokenizer_path / "chat_template.jinja").write_text("another {{ messages[0].content }}")
    assert ModelTokenizer(tokenizer_path).fingerprint != tokenizer.fingerprint


def test_template_error_does_not_expose_private_content(tokenizer_path):
    (tokenizer_path / "chat_template.jinja").write_text("{{ raise_exception(messages[0].content) }}")
    tokenizer = ModelTokenizer(tokenizer_path)
    with pytest.raises(ValueError, match="template rejected") as error:
        tokenizer.encode_chat([{"role": "user", "content": "private-prompt-marker"}])
    assert "private-prompt-marker" not in str(error.value)
    with pytest.raises(ValueError, match="template rejected") as error:
        tokenizer.count_chat_batch([[{"role": "user", "content": "private-prompt-marker"}]])
    assert "private-prompt-marker" not in str(error.value)


def test_native_batch_equivalence(tokenizer_path):
    (tokenizer_path / "chat_template.jinja").write_text(
        "{% for message in messages %}{{ message.role }} {{ message.content }} {% endfor %}"
        "{% if add_generation_prompt %}assistant{% endif %}"
    )
    tokenizer = ModelTokenizer(tokenizer_path)
    sequences = [[], tokenizer.encode("one two three"), tokenizer._tokenizer.all_special_ids]
    assert tokenizer.decode_batch(sequences) == [tokenizer.decode(ids) for ids in sequences]
    assert tokenizer.decode_batch([]) == []
    conversations = [[{"role": "user", "content": text}] for text in ("", "one two", "中文 🙂\n")]
    assert tokenizer.count_chat_batch(conversations) == [len(tokenizer.encode_chat(messages)) for messages in conversations]
    assert tokenizer.count_chat_batch([]) == []


@pytest.mark.parametrize("decoder_name", ["WordPiece", "WordPieceCleanup", "ByteFallback", "ByteLevel", "Metaspace"])
def test_standard_fast_decode_and_counts_at_token_boundaries(tmp_path, decoder_name):
    import random

    from tokenizers import Tokenizer, decoders
    from tokenizers.models import WordLevel
    from transformers import PreTrainedTokenizerFast

    vocabulary = {token: index for index, token in enumerate([
        "[UNK]", "[SPECIAL]", "hello", "##world", "▁word", "▁中文",
        "<0xE4>", "<0xB8>", "<0xAD>", "ä", "¸", "Ń", ".", "!", "🙂",
    ])}
    backend = Tokenizer(WordLevel(vocabulary, unk_token="[UNK]"))
    backend.decoder = (decoders.WordPiece(cleanup=decoder_name.endswith("Cleanup"))
                       if decoder_name.startswith("WordPiece") else getattr(decoders, decoder_name)())
    reference = PreTrainedTokenizerFast(tokenizer_object=backend, unk_token="[UNK]")
    reference.add_special_tokens({"additional_special_tokens": ["[SPECIAL]"]})
    reference.save_pretrained(tmp_path)
    tokenizer = ModelTokenizer(tmp_path)
    sequences = [[], [2], [2, 3], [2, 12], [2, 4], [6], [6, 7], [6, 7, 8],
                 [9], [9, 10], [9, 10, 11], [1, 2, 1], [14], list(vocabulary.values())]
    rng = random.Random(42)
    sequences.extend(rng.choices(list(vocabulary.values()), k=24) for _ in range(100))
    expected = [reference.decode(ids, skip_special_tokens=False, clean_up_tokenization_spaces=False) for ids in sequences]
    assert [tokenizer.decode(ids) for ids in sequences] == expected
    assert tokenizer.decode_batch(sequences) == expected
    assert tokenizer.count_batch(expected) == [len(tokenizer.encode(text)) for text in expected]


def test_decode_preserves_model_postprocessing(tokenizer_path, monkeypatch):
    from tokenizers import Tokenizer
    from tokenizers.models import WordLevel
    from tokenizers.pre_tokenizers import Whitespace
    from transformers import AutoTokenizer, PreTrainedTokenizerFast

    class ModelSpecificTokenizer(PreTrainedTokenizerFast):
        def _decode(self, *args, **kwargs):
            # Model subclasses such as CPM perform this after backend decoding.
            return super()._decode(*args, **kwargs).replace(" ", "")

    backend = Tokenizer(WordLevel({"[UNK]": 0, "a": 1, "b": 2, "ab": 3}, unk_token="[UNK]"))
    backend.pre_tokenizer = Whitespace()
    reference = ModelSpecificTokenizer(tokenizer_object=backend, unk_token="[UNK]")
    monkeypatch.setattr(AutoTokenizer, "from_pretrained", lambda *args, **kwargs: reference)
    tokenizer = ModelTokenizer(tokenizer_path)
    assert reference.backend_tokenizer.decode([1, 2], skip_special_tokens=False) == "a b"
    assert tokenizer.decode([1, 2]) == "ab"
    assert tokenizer.encode(tokenizer.decode([1, 2])) == [3]


def test_tokenizer_assets_resolves_relative_paths_and_hashes_supported_files(tmp_path):
    path = tmp_path / "tokenizer"
    (path / "nested").mkdir(parents=True)
    contents = {
        "tokenizer.json": b"{}",
        "chat_template.jinja": b"template",
        "nested/vocab.model": b"model",
        "nested/vocab.txt": b"vocabulary",
    }
    for name, content in contents.items():
        (path / name).write_bytes(content)
    (path / "ignored.bin").write_bytes(b"ignored")

    assets = tokenizer_assets("tokenizer", base_dir=tmp_path)
    assert assets == {
        "path": str(path.resolve()),
        "files": {name: hashlib.sha256(content).hexdigest() for name, content in contents.items()},
    }
    assert tokenizer_assets(path) == assets
    (path / "tokenizer.json").write_bytes(b'{"changed":true}')
    assert tokenizer_assets(path)["files"] != assets["files"]


def test_tokenizer_assets_does_not_load_transformers_or_instantiate_tokenizer(
    tmp_path, monkeypatch
):
    original_import = builtins.__import__

    def blocked_import(name, *args, **kwargs):
        if name == "transformers" or name.startswith("transformers."):
            raise AssertionError("asset identity must not import transformers")
        return original_import(name, *args, **kwargs)

    def blocked_init(*args, **kwargs):
        raise AssertionError("asset identity must not instantiate ModelTokenizer")

    monkeypatch.setattr(builtins, "__import__", blocked_import)
    monkeypatch.setattr(ModelTokenizer, "__init__", blocked_init)
    assert tokenizer_assets(tmp_path) == {"path": str(tmp_path.resolve()), "files": {}}


def test_tokenizer_assets_rejects_missing_remote_or_file_paths(tmp_path):
    file = tmp_path / "tokenizer.json"
    file.write_text("{}")
    for path in (None, "remote/model-name", file):
        with pytest.raises(ValueError, match="tokenizer path"):
            tokenizer_assets(path, base_dir=tmp_path)


def test_tokenizer_assets_preserves_model_identity_and_fingerprint(tokenizer_path):
    tokenizer = ModelTokenizer(tokenizer_path)
    expected_identity = {
        "files": tokenizer_assets(tokenizer_path)["files"],
        "template": None,
        "template_options": {"add_generation_prompt": True},
    }
    assert tokenizer.identity == expected_identity
    encoded = json.dumps(
        expected_identity, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode()
    assert tokenizer.fingerprint == hashlib.sha256(encoded).hexdigest()
