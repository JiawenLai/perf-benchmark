from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.executor.openai_chat.request import build_chat_request
from perf_benchmark.plugins.executor.openai_chat.response import ChatDecoder
from perf_benchmark.runtime.http_executor import HttpExecutorPlugin


@register_plugin(
    stage="executor", name="openai-chat", description="OpenAI-compatible chat protocol"
)
class OpenAIChatExecutor(HttpExecutorPlugin):
    def build_request(self, turn, history, options, ctx):
        return build_chat_request(turn, history, options, ctx)

    def create_decoder(self, request):
        return ChatDecoder(request.mode, request.retain_output)


__all__ = ["OpenAIChatExecutor"]
