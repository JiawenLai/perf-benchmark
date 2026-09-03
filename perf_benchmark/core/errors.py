class PipelineError(RuntimeError):
    pass


class PluginNotFound(PipelineError):
    pass


class HookNotFound(PipelineError):
    pass


class StageError(PipelineError):
    def __init__(self, stage: str, message: str) -> None:
        super().__init__(f"{stage}: {message}")
        self.stage = stage


class HookExecutionError(PipelineError):
    def __init__(self, hook: str, event: str, message: str) -> None:
        super().__init__(f"hook {hook} failed on {event}: {message}")
        self.hook = hook
        self.event = event


class ProtocolError(RuntimeError):
    """An observed protocol failure, distinct from a plugin implementation error."""
