from types import SimpleNamespace

import pytest

from perf_benchmark.pipeline.hooks import create_registry


async def test_configured_parameters_do_not_leak_between_requests():
    settings = {"parameters": {"stream": False, "stream_options": {"include_usage": False}}}
    hook = create_registry().create("request-parameters", settings)
    settings["parameters"]["stream_options"]["include_usage"] = True
    event = SimpleNamespace(name="request.before_send")
    original = {"url": "http://example.test", "headers": {}, "parameters": {"model": "test"}}
    first = await hook.handle(event, original, None)
    assert original["parameters"] == {"model": "test"}
    first["parameters"]["stream_options"]["include_usage"] = True
    second = await hook.handle(event, original, None)
    assert second["parameters"] == {
        "model": "test",
        "stream": False,
        "stream_options": {"include_usage": False},
    }


@pytest.mark.parametrize("settings", [{}, {"parameters": []}, {"parameters": {"messages": []}}])
def test_invalid_configuration_is_rejected_by_registry(settings):
    with pytest.raises(ValueError, match="request-parameters"):
        create_registry().create("request-parameters", settings)


async def test_request_parameters_cannot_modify_domain_events():
    hook = create_registry().create("request-parameters", {"parameters": {"stream": False}})
    with pytest.raises(ValueError, match="request.before_send"):
        await hook.handle(SimpleNamespace(name="turn.before_execute"), {"metadata": {}}, None)
