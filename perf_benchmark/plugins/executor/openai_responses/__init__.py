
from perf_benchmark import _native
from perf_benchmark.core.validation import positive_int, positive_number
from perf_benchmark.plugins import register_plugin
from perf_benchmark.runtime.http.rust_executor import RustHttpExecutorRuntime
from perf_benchmark.runtime.http.request import HttpRequestPlugin
from perf_benchmark.runtime.http.snapshot_http import http_settings, snapshot_request


def parameters(value):
    positive_int(value.get("max_output_tokens"), "max_output_tokens", optional=True)
    for key in ("temperature", "top_p"):
        if key in value:
            positive_number(value[key], key, allow_zero=True)
    if "parallel_tool_calls" in value and not isinstance(value["parallel_tool_calls"], bool):
        raise ValueError("parallel_tool_calls must be boolean")
    if value.get("tool_choice", "auto") not in ("auto", "none", "required"):
        raise ValueError("tool_choice must be auto, none or required")


def validate(settings):
    return http_settings(settings, stream=True, prefix=True)


@register_plugin(stage="executor", name="openai-responses", description="Stateless Responses text and tool events over Rust HTTP",
                 settings_parser=validate)
class ResponsesExecutor(HttpRequestPlugin):
    supports_start_notifications = True
    snapshot_kind = "responses"
    snapshot_defaults = (("store", False),)
    validate_request_parameters = staticmethod(parameters)

    async def create_runtime(self, trial, ctx):
        return RustHttpExecutorRuntime(self, self.settings_for_trial(trial, ctx), ctx.cancellation, 'openai-responses', ctx.quality_capture)

    def build_request(self, value, settings):
        options = dict(model=settings["model"], stream=settings["stream"], **dict(self.snapshot_defaults))
        output_limit = value.turn.requested_output_tokens
        if (output_limit is not None and value.turn.metadata.get("dataset_output_policy") == "natural"
                and "max_output_tokens" not in settings.get("request_parameters", {})):
            options["max_output_tokens"] = output_limit
        if salt := self.cache_salt(value, settings):
            options["cache_salt"] = salt
        return snapshot_request(value, settings, path="/v1/responses", parameters=options, input_kind="responses",
                                headers=self.request_headers(settings, value), marker=self.cache_marker(value, settings),
                                locate_prefix=lambda payload: _native.first_turn_prefix_offset("openai-responses", payload))
