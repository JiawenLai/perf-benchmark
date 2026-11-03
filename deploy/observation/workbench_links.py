"""Render fixed Grafana routes from immutable image templates on every start."""
from ipaddress import IPv6Address
import json
from pathlib import Path
import re
from urllib.parse import urlsplit


DEFAULT_INTERNAL_URL = "http://results:8088"


def _origin(value, name):
    error = f"{name} must be an HTTP(S) origin without credentials, path, query or fragment"
    if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError(error)
    try:
        parts = urlsplit(value)
        port = parts.port
        if (parts.scheme not in {"http", "https"} or not parts.hostname or port == 0
                or parts.username is not None or parts.password is not None
                or parts.path not in {"", "/"} or "?" in value or "#" in value):
            raise ValueError(error)
        if parts.netloc.startswith("["):
            if not re.fullmatch(r"\[[0-9A-Fa-f:.]+\](?::[0-9]+)?", parts.netloc):
                raise ValueError(error)
            IPv6Address(parts.hostname)
        elif not re.fullmatch(r"[A-Za-z0-9._-]+(?::[0-9]+)?", parts.netloc):
            raise ValueError(error)
    except ValueError:
        raise ValueError(error) from None
    return f"{parts.scheme}://{parts.netloc}"


def render(template_directory, grafana_directory, public_url, internal_url=DEFAULT_INTERNAL_URL,
           *, datasource_filename):
    """Validate both origins, then generate two dashboards and the selected datasource file."""
    _origin(public_url, "WORKBENCH_PUBLIC_URL")
    internal = _origin(internal_url, "WORKBENCH_INTERNAL_URL")
    templates = Path(template_directory)
    destination = Path(grafana_directory)

    def routes(value):
        if isinstance(value, dict):
            url = value.get("url")
            if isinstance(url, str):
                if url.startswith(DEFAULT_INTERNAL_URL + "/"):
                    value["url"] = internal + url[len(DEFAULT_INTERNAL_URL):]
                if "targetBlank" in value:
                    value["targetBlank"] = False
            for child in value.values():
                routes(child)
        elif isinstance(value, list):
            for child in value:
                routes(child)

    # Read and render everything before creating or changing a generated file.
    generated = {}
    for name in ("runs.json", "overview.json"):
        value = json.loads((templates / name).read_text(encoding="utf-8"))
        for link in value.get("links", []):
            if link["url"].startswith(("/d/", "/explore?")):
                link["url"] = "/grafana" + link["url"]
        routes(value)
        generated[destination / "dashboards" / name] = json.dumps(value, ensure_ascii=False, indent=2) + "\n"

    datasource = (templates / datasource_filename).read_text(encoding="utf-8")
    if datasource.count(DEFAULT_INTERNAL_URL) != 1:
        raise ValueError("datasource template must contain exactly one result origin")
    # JSON quoting is valid YAML and keeps the whitelist a single literal origin.
    generated[destination / "provisioning/datasources/perf.yaml"] = datasource.replace(
        DEFAULT_INTERNAL_URL, json.dumps(internal))

    for path, text in generated.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
