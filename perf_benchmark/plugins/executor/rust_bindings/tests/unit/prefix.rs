#[path = "../../../../../runtime/http/rusthttp/tests/support/mod.rs"]
mod support;
use pyo3::{prelude::*, types::PyDict};
use std::ffi::CString;

#[test]
fn prefix_binding_validates_buffers_and_releases_exports_on_success_and_error() {
    support::initialize_python();
    Python::attach(|py| {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .ancestors()
            .nth(4)
            .unwrap();
        py.import("sys")
            .unwrap()
            .getattr("path")
            .unwrap()
            .call_method1("insert", (0, root.to_str().unwrap()))
            .unwrap();
        let scope = PyDict::new(py);
        scope
            .set_item(
                "locate",
                wrap_pyfunction!(super::first_turn_prefix_offset, py).unwrap(),
            )
            .unwrap();
        let code = CString::new(
            r#"
import mmap
import tempfile
import json
from perf_benchmark.pipeline.preparation.payloads import BlobStore

def rejected(operation, expected=ValueError):
    try:
        operation()
    except expected:
        return
    raise AssertionError('invalid prefix lookup was accepted')

payload = b'{"prompt":"original"}'
assert locate('openai-completions', payload) == 11
view = memoryview(b'pad' + payload + b'end')[3:-3]
assert locate('openai-completions', view) == 11
view.release()
assert locate('openai-chat', b'{"messages":[]}') is None
assert locate('openai-chat', b'{"role":"assistant"}', message_only=True) is None
assert locate('openai-chat', b'{"role":"user","content":"text"}', message_only=True) == 26
assert locate('openai-responses', b'{"input":"text"}') == 10
rejected(lambda: locate('openai-responses', b'{"input":"text"}', message_only=True))
rejected(lambda: locate('openai-embeddings', payload))
rejected(lambda: locate('openai-chat', b'{"role":"user"}', message_only=True))
rejected(lambda: locate('openai-chat', b'{}', True), TypeError)

sentinel = 'BODY_CONTENT_SHOULD_NOT_ESCAPE'
for protocol, value, message_only in (
    ('openai-chat', {'messages': sentinel}, False),
    ('openai-chat', {'messages': [sentinel]}, False),
    ('openai-chat', {'messages': [{'role': 'user', 'content': [sentinel]}]}, False),
    ('openai-chat', {'role': 'user', 'content': [sentinel]}, True),
    ('openai-chat', {'role': [sentinel], 'content': 'text'}, True),
    ('openai-completions', sentinel, False),
    ('openai-completions', {'prompt': [sentinel]}, False),
    ('openai-responses', {'input': {'text': sentinel}}, False),
    ('openai-responses', {'input': [sentinel]}, False),
    ('openai-responses', {'input': [{'role': 'user', 'content': [sentinel]}]}, False),
    ('openai-responses', {'input': [{'role': 'user', 'content': [{'type': [sentinel]}]}]}, False),
):
    try:
        locate(protocol, json.dumps(value).encode(), message_only=message_only)
    except ValueError as error:
        assert sentinel not in str(error)
        assert sentinel not in repr(error)
    else:
        raise AssertionError('invalid prefix lookup was accepted')

for invalid in (bytearray(payload), memoryview(bytearray(payload)).toreadonly(),
                memoryview(payload)[::2], memoryview(b'abcd').cast('B', (2, 2))):
    rejected(lambda: locate('openai-completions', invalid))
    if isinstance(invalid, memoryview):
        invalid.release()

for payload, valid in ((b'{"prompt":"sealed"}', True), (b'{"prompt":', False)):
    store = BlobStore()
    ref = store.append(payload)
    store.seal()
    view = store.view(ref)
    if valid:
        assert locate('openai-completions', view) == 11
    else:
        rejected(lambda: locate('openai-completions', view))
    view.release()
    store.close()

with tempfile.TemporaryFile() as file:
    file.write(b'{"prompt":"unregistered"}')
    file.flush()
    with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as mapping:
        view = memoryview(mapping)
        rejected(lambda: locate('openai-completions', view))
        view.release()
"#,
        )
        .unwrap();
        py.run(&code, Some(&scope), None).unwrap();
    });
}
