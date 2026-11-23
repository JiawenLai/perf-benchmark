
from perf_benchmark.core.validation import positive_int
from perf_benchmark.plugins import register_plugin
from perf_benchmark.runtime.http.rust_executor import RustHttpExecutorRuntime
from perf_benchmark.runtime.http.request import HttpRequestPlugin
from perf_benchmark.runtime.http.snapshot_http import http_settings, snapshot_request


def parameters(value):
    if "top_n" in value:
        positive_int(value["top_n"], "top_n")


def validate(settings):
    return http_settings(settings)


@register_plugin(stage="executor", name="rerank", description="Validated /v1/rerank rankings over Rust HTTP",
                 settings_parser=validate)
class RerankExecutor(HttpRequestPlugin):
    supports_start_notifications = True
    snapshot_kind = "rerank"
    snapshot_defaults = (("return_documents", False),)
    validate_request_parameters = staticmethod(parameters)

    async def create_runtime(self, trial, ctx):
        return RustHttpExecutorRuntime(self, self.settings_for_trial(trial, ctx), ctx.cancellation, 'rerank', ctx.quality_capture)

    def build_request(self, value, settings):
        count = value.turn.profile.input_items if value.turn.profile else None
        positive_int(count, "rerank input_items")
        assert isinstance(count, int)
        options = dict(model=settings["model"], **dict(self.snapshot_defaults))
        if salt := self.cache_salt(value, settings):
            options["cache_salt"] = salt
        top_n = settings["request_parameters"].get("top_n", count)
        if top_n > count:
            raise ValueError("top_n exceeds document count")
        return snapshot_request(value, settings, path="/v1/rerank", parameters=options, input_kind="rerank",
                                headers=self.request_headers(settings, value),
                                expectations={"count": count, "top_n": top_n})
