
from perf_benchmark.core.validation import positive_int
from perf_benchmark.plugins import register_plugin
from perf_benchmark.runtime.http.rust_executor import RustHttpExecutorRuntime
from perf_benchmark.runtime.http.request import HttpRequestPlugin
from perf_benchmark.runtime.http.snapshot_http import http_settings, snapshot_request, trial_settings


def parameters(value):
    if unknown := set(value) - {"top_n"}:
        raise ValueError(f"unknown rerank parameters: {sorted(unknown)}")
    if "top_n" in value:
        positive_int(value["top_n"], "top_n")


def validate(settings):
    parsed = http_settings(settings)
    parameters(parsed["request_defaults"])
    return parsed


@register_plugin(stage="executor", name="rerank", description="Validated /v1/rerank rankings over Rust HTTP",
                 settings_parser=validate)
class RerankExecutor(HttpRequestPlugin):
    supports_start_notifications = True

    async def create_runtime(self, trial, ctx):
        return RustHttpExecutorRuntime(self, self.settings_for_trial(trial), ctx.cancellation, 'rerank')

    def settings_for_trial(self, trial):
        return trial_settings(self.settings, trial, parameters)

    def build_request(self, value, settings):
        count = value.turn.profile.input_items if value.turn.profile else None
        positive_int(count, "rerank input_items")
        assert isinstance(count, int)
        options = dict(settings["request_defaults"], model=settings["model"], return_documents=False)
        if salt := self.cache_salt(value, settings):
            options["cache_salt"] = salt
        top_n = options.get("top_n", count)
        if top_n > count:
            raise ValueError("top_n exceeds document count")
        return snapshot_request(value, settings, path="/v1/rerank", parameters=options, input_kind="rerank",
                                expectations={"count": count, "top_n": top_n})
