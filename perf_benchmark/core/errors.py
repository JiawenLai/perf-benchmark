class PipelineError(RuntimeError):
    pass


class PluginNotFound(PipelineError):
    pass


class HookNotFound(PipelineError):
    pass
