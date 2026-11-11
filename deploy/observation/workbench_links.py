"""Render fixed Grafana routes from immutable image templates on every start."""
from contextlib import closing
from ipaddress import IPv6Address
import json
from pathlib import Path
import re
import sqlite3
import sys
from urllib.parse import urlsplit


DEFAULT_INTERNAL_URL = "http://results:8088"
FULL_ONLY_DATASOURCES = (
    ("Loki", "loki", "loki", "http://127.0.0.1:3100"),
    ("Pyroscope", "pyroscope", "grafana-pyroscope-datasource", "http://127.0.0.1:4040"),
)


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


def _full_datasource_deletions(database):
    # Grafana 11.6 provisioning deletes by name and organization. Check the
    # pinned SQLite registry first, before starting Grafana in this container.
    try:
        if not database.is_file():
            return []
        uri = database.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as connection:
            if not connection.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='data_source'").fetchone():
                raise sqlite3.DatabaseError("missing Grafana datasource table")
            return [
                {"name": identity[0], "orgId": 1}
                for identity in FULL_ONLY_DATASOURCES
                if connection.execute("""SELECT 1 FROM data_source
                    WHERE org_id=1 AND read_only=1 AND name=? AND uid=? AND type=? AND url=?
                """, identity).fetchone()
            ]
    except (OSError, sqlite3.Error) as error:
        print(f"Grafana datasource cleanup skipped: could not verify ownership ({type(error).__name__})",
              file=sys.stderr)
        return []


def render(template_directory, grafana_directory, public_url, internal_url=DEFAULT_INTERNAL_URL,
           *, datasource_filename, grafana_database=None):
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
    if datasource_filename == "datasources.minimal.yaml" and grafana_database is not None:
        if deletions := _full_datasource_deletions(Path(grafana_database)):
            datasource += "\ndeleteDatasources: " + json.dumps(deletions) + "\n"
    # JSON quoting is valid YAML and keeps the whitelist a single literal origin.
    generated[destination / "provisioning/datasources/perf.yaml"] = datasource.replace(
        DEFAULT_INTERNAL_URL, json.dumps(internal))

    for path, text in generated.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
