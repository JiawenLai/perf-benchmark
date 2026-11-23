
from perf_benchmark.core.validation import positive_int
from perf_benchmark.plugins import register_plugin
from perf_benchmark.runtime.http.rust_executor import RustHttpExecutorRuntime
from perf_benchmark.runtime.http.request import HttpRequestPlugin
from perf_benchmark.runtime.http.snapshot_http import http_settings, snapshot_request


def parameters(value):
    if "dimensions" in value:
        positive_int(value["dimensions"], "dimensions")


def validate(settings):
    return http_settings(settings)


@register_plugin(stage="executor", name="openai-embeddings", description="Float embedding vectors over Rust HTTP",
                 settings_parser=validate)
class EmbeddingsExecutor(HttpRequestPlugin):
    supports_start_notifications = True
    snapshot_kind = "embedding"
    snapshot_defaults = (("encoding_format", "float"),)
    validate_request_parameters = staticmethod(parameters)

    async def create_runtime(self, trial, ctx):
        return RustHttpExecutorRuntime(self, self.settings_for_trial(trial, ctx), ctx.cancellation, 'openai-embeddings', ctx.quality_capture)

    def build_request(self, value, settings):
        count = value.turn.profile.input_items if value.turn.profile else None
        positive_int(count, "embedding input_items")
        assert isinstance(count, int)
        options = dict(model=settings["model"], **dict(self.snapshot_defaults))
        if salt := self.cache_salt(value, settings):
            options["cache_salt"] = salt
        return snapshot_request(value, settings, path="/v1/embeddings", parameters=options, input_kind="embedding",
                                headers=self.request_headers(settings, value),
                                expectations={"count": count, "dimensions": settings["request_parameters"].get("dimensions", 0)})
