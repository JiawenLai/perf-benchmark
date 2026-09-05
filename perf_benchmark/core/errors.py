class PipelineError(RuntimeError):
    pass


class PluginNotFound(PipelineError):
    pass


class HookNotFound(PipelineError):
    pass


class ProtocolError(RuntimeError):
    """An observed protocol failure, distinct from a plugin implementation error."""
