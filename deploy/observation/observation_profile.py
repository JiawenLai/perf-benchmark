"""Select supervisord programs for each Observation profile."""


def parse(value):
    profile = value or "minimal"
    if profile not in ("minimal", "full", "direct"):
        raise ValueError("OBSERVATION_PROFILE must be minimal, full or direct")
    return profile


def alloy_filename(profile):
    return "config.alloy" if parse(profile) == "full" else "config.minimal.alloy"


def datasource_filename(profile):
    return "datasources.yaml" if parse(profile) == "full" else "datasources.minimal.yaml"


def render_supervisor(template, profile, *, grafana=True):
    """Select programs; full also gives only Alloy a soft Go memory budget."""
    selected = parse(profile)
    if "[program:loki]" not in template or "[program:pyroscope]" not in template:
        raise ValueError("full profile requires loki and pyroscope programs")
    if selected == "direct":
        prometheus_only = _without_programs(template, ("alloy", "tempo", "grafana", "loki", "pyroscope"))
        direct_config = prometheus_only.replace("/etc/observation/prometheus.yaml",
                                                "/etc/observation/prometheus.direct.yaml")
        return direct_config.replace(" --web.enable-remote-write-receiver", "")
    if not grafana:
        template = _without_programs(template, ("grafana",))
    if selected == "full":
        return template.replace("[program:alloy]\n", '[program:alloy]\nenvironment=GOMEMLIMIT="768MiB"\n', 1)
    return _without_programs(template, ("loki", "pyroscope"))


def _without_programs(template, names):
    skip = {f"[program:{name}]" for name in names}
    kept = []
    dropping = False
    for line in template.splitlines(keepends=True):
        header = line.strip()
        if header.startswith("[") and header.endswith("]"):
            dropping = header in skip
        if not dropping:
            kept.append(line)
    text = "".join(kept)
    for name in names:
        if f"[program:{name}]" in text:
            raise ValueError(f"failed to remove {name}")
    return text
