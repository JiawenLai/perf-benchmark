from . import loader as _loader, models as _models


def __getattr__(name: str):
    return getattr(_loader if hasattr(_loader, name) else _models, name)
