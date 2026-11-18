import json

import orjson
import pytest
from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace
from tokenizers.processors import TemplateProcessing
from transformers import PreTrainedTokenizerFast

from perf_benchmark.plugins.executor.openai_chat.reference_tokens import ReferenceTokenizer


@pytest.fixture
def assets(tmp_path):
    path = tmp_path / "model"
    vocab = {"[UNK]": 0, "<s>": 1, "</s>": 2, "</think>": 3}
    backend = Tokenizer(WordLevel(vocab, unk_token="[UNK]"))
    backend.pre_tokenizer = Whitespace()
    backend.add_special_tokens(["</think>"])
    backend.post_processor = TemplateProcessing(
        single="<s> $A </s>", special_tokens=[("<s>", 1), ("</s>", 2)],
    )
    tokenizer = PreTrainedTokenizerFast(
        tokenizer_object=backend, unk_token="[UNK]", bos_token="<s>", eos_token="</s>",
    )
    tokenizer.chat_template = (
        "{% for m in messages %}{{m.role}} {{m.content}} {% endfor %}"
        "{% if add_generation_prompt %}assistant{% endif %}"
    )
    tokenizer.save_pretrained(path)
    return path


def body(messages):
    data = orjson.dumps({"messages": messages, "model": "local"})
    return (data[:12], memoryview(data)[12:])


def test_reference_counts_sent_messages_then_special_tokens_and_full_prediction(assets):
    counter = ReferenceTokenizer(assets)
    result = counter.count(body([{"role": "user", "content": "one two"}]), ("why", "yes"),
                           need_input=True, need_output=True)
    # user, one, two, assistant, plus BOS/EOS; reasoning, </think>, content, plus BOS/EOS.
    assert result == {"prompt_tokens": 6, "completion_tokens": 5}


@pytest.mark.parametrize(("prediction", "expected"), [
    (("", "yes"), 3), (("why", ""), 3), (("", ""), 0), (("", " "), 2),
])
def test_output_only_skips_request_and_empty_prediction_skips_even_special_tokens(assets, prediction, expected):
    counter = ReferenceTokenizer(assets)
    released = memoryview(b"invalid")
    released.release()
    assert counter.count((released,), prediction, need_input=False, need_output=True) == {
        "completion_tokens": expected,
    }
    assert counter.count((released,), prediction, need_input=False, need_output=False) == {}


def test_recursive_update_preserves_nested_falsy_fields_inside_nonempty_message_lists(assets):
    (assets / "chat_template.jinja").write_text(
        "{% if messages[0].metadata.n == 0 and messages[0].metadata.enabled is sameas false "
        "and messages[0].content == '' %}ok{% else %}unexpected nested nulls{% endif %}"
    )
    counter = ReferenceTokenizer(assets)
    message = {"role": "user", "content": "", "metadata": {"n": 0, "enabled": False}}
    assert counter.count(body([message]), ("", ""), need_input=True, need_output=False) == {"prompt_tokens": 3}
    assert counter.count(body([]), ("", ""), need_input=True, need_output=False) == {"prompt_tokens": 0}


def test_multimodal_input_matches_native_message_order_and_short_circuit(assets):
    (assets / "chat_template.jinja").write_text("two words")
    counter = ReferenceTokenizer(assets)
    text = {"role": "system", "content": "prefix"}
    for kind in ["text", "image_url", "audio_url", "video_url"]:
        media = {"role": "user", "content": [{"type": kind}]}
        assert counter.count(body([media, text]), ("", ""), need_input=True, need_output=True) == {
            "prompt_tokens": 0, "completion_tokens": 0,
        }
        assert counter.count(body([text, media]), ("", ""), need_input=True, need_output=False) == {
            "prompt_tokens": 4,
        }


def test_rejected_template_concatenates_plain_content_and_preserves_other_direction(assets, caplog):
    (assets / "chat_template.jinja").write_text("{{raise_exception(messages[0].content|string)}}")
    counter = ReferenceTokenizer(assets)
    messages = [{"role": "system", "content": "private first"}, {"role": "user", "content": "second"}]
    assert counter.count(body(messages), ("", "ok"), need_input=True, need_output=True) == {
        "prompt_tokens": 4, "completion_tokens": 3,
    }
    # The plain-content fallback also rejects nested parts of an unknown type.
    messages[0]["content"] = [{"type": "other", "private": "secret-body-marker"}]
    assert counter.count(body(messages), ("", "ok"), need_input=True, need_output=True) == {
        "completion_tokens": 3,
    }
    assert "secret-body-marker" not in caplog.text
    for malformed in [(b"private invalid JSON",), (b'{"model":"missing-messages"}',), body([1])]:
        assert counter.count(malformed, ("", "ok"), need_input=True, need_output=True) == {"completion_tokens": 3}
    for unsupported_prediction in (None, (None, "ok"), ("", None)):
        assert counter.count(body([{"content": "hello"}]), unsupported_prediction, need_input=True,
                             need_output=True) == {"prompt_tokens": 3}


def test_native_generic_local_loader_fallback_and_unusable_assets(assets, tmp_path):
    config = assets / "tokenizer_config.json"
    content = json.loads(config.read_text())
    content["tokenizer_class"] = "MissingModelSpecificTokenizer"
    config.write_text(json.dumps(content))
    counter = ReferenceTokenizer(assets)
    assert counter.count((), ("", "ok"), need_input=False, need_output=True) == {"completion_tokens": 3}
    with pytest.raises(ValueError, match="local tokenizer"):
        ReferenceTokenizer(tmp_path / "missing-local-model")
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "tokenizer.json").write_text("private-invalid-tokenizer-marker")
    with pytest.raises(ValueError, match="local tokenizer") as error:
        ReferenceTokenizer(broken)
    assert "private-invalid-tokenizer-marker" not in str(error.value)
