def request_parameters(config, **parameters):
    """Attach the built-in request parameter Hook to a test Run config."""
    bindings = config.setdefault("hooks", {}).setdefault("events", {}).setdefault("trial.before_start", [])
    bindings.insert(0, {"hook": "request-parameters", "settings": {"parameters": parameters}})
    return config
