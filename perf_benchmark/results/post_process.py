import json
from collections.abc import Mapping
from dataclasses import dataclass

from perf_benchmark.plugins.host.activation import PluginActivation


@dataclass(frozen=True, slots=True)
class PostProcessExecution:
    execution_id: str
    run_id: str
    kind: str
    plugin_name: str
    plugin_version: str
    config_json: str

    @property
    def config(self) -> dict[str, object]:
        return json.loads(self.config_json)


def deliver_result_sink(
    binding: PluginActivation,
    runtime_config: object,
    payload: Mapping[str, object],
    execution: PostProcessExecution,
) -> None:
    """Invoke one resolved result sink with the immutable execution identity."""
    binding.factory(runtime_config).deliver(payload, execution)
