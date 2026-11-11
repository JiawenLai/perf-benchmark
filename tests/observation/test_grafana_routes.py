"""Render fresh, same-origin result routes without changing diagnostic queries."""

import importlib.util
import json
from pathlib import Path
import sqlite3

import pytest
import yaml


DEPLOY = Path(__file__).resolve().parents[2] / "deploy" / "observation"
DEFAULT = "http://results:8088"


@pytest.fixture
def renderer():
    spec = importlib.util.spec_from_file_location("grafana_routes", DEPLOY / "workbench_links.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _result_urls(value):
    if isinstance(value, dict):
        if isinstance(value.get("url"), str) and value["url"].startswith(("http://", "https://")):
            yield value["url"]
        for child in value.values():
            yield from _result_urls(child)
    elif isinstance(value, list):
        for child in value:
            yield from _result_urls(child)


@pytest.mark.parametrize("profile,filename,uids", [
    ("minimal", "datasources.minimal.yaml", {"benchmark-results", "prometheus", "tempo"}),
    ("full", "datasources.yaml", {"benchmark-results", "prometheus", "tempo", "loki", "pyroscope"}),
])
@pytest.mark.parametrize("internal", [None, "https://results.internal:18443/", "http://[::1]:18189"])
def test_routes_and_allowlist_share_one_origin_without_changing_queries(renderer, tmp_path, profile, filename, uids, internal):
    kwargs = {} if internal is None else {"internal_url": internal}
    renderer.render(DEPLOY, tmp_path, "https://public.example.test:9443/",
                    datasource_filename=filename, **kwargs)
    expected_origin = DEFAULT if internal is None else internal.rstrip("/")
    sources = yaml.safe_load((tmp_path / "provisioning/datasources/perf.yaml").read_text())
    original_sources = yaml.safe_load((DEPLOY / filename).read_text())
    assert {item["uid"] for item in sources["datasources"]} == uids
    actual = {item["uid"]: item for item in sources["datasources"]}
    assert actual["benchmark-results"]["jsonData"]["allowedHosts"] == [expected_origin]
    actual["benchmark-results"]["jsonData"]["allowedHosts"] = [DEFAULT]
    assert sources == original_sources  # Native DS definitions and profile selection are unchanged.

    changed = []

    def compare(before, after, location=()):
        if isinstance(before, dict):
            assert before.keys() == after.keys()
            for key, value in before.items():
                if key == "url" and isinstance(value, str) and value.startswith(DEFAULT + "/"):
                    assert after[key] == expected_origin + value[len(DEFAULT):]
                    changed.append(value)
                elif (key == "url" and len(location) == 2 and location[0] == "links"
                      and value.startswith(("/d/", "/explore?"))):
                    assert after[key] == "/grafana" + value
                elif key == "targetBlank" and isinstance(before.get("url"), str):
                    assert after[key] is False
                else:
                    compare(value, after[key], (*location, key))
        elif isinstance(before, list):
            assert len(before) == len(after)
            for index, (left, right) in enumerate(zip(before, after)):
                compare(left, right, (*location, index))
        else:
            assert before == after

    for name in ("runs.json", "overview.json"):
        before = json.loads((DEPLOY / name).read_text())
        after = json.loads((tmp_path / "dashboards" / name).read_text())
        compare(before, after)
        assert list(_result_urls(after))
        assert all(url.startswith(expected_origin + "/api/") for url in _result_urls(after))
    assert len(changed) > 20  # Includes annotations and templating, not just panel targets.


def test_repeated_render_and_profile_origin_switch_always_use_fresh_templates(renderer, tmp_path):
    templates = {name: (DEPLOY / name).read_bytes() for name in (
        "runs.json", "overview.json", "datasources.yaml", "datasources.minimal.yaml")}
    renderer.render(DEPLOY, tmp_path, "http://public.test", datasource_filename="datasources.minimal.yaml")
    paths = [tmp_path / "dashboards/runs.json", tmp_path / "dashboards/overview.json",
             tmp_path / "provisioning/datasources/perf.yaml"]
    first = {path: path.read_bytes() for path in paths}
    for path in paths:
        path.write_text("stale generated file, not a template")
    renderer.render(DEPLOY, tmp_path, "http://public.test", datasource_filename="datasources.minimal.yaml")
    assert {path: path.read_bytes() for path in paths} == first
    renderer.render(DEPLOY, tmp_path, "https://changed.public.test", "http://host.internal:18189",
                    datasource_filename="datasources.yaml")
    assert all("http://host.internal:18189" in path.read_text() for path in paths)
    assert all(DEFAULT not in path.read_text() for path in paths)
    renderer.render(DEPLOY, tmp_path, "http://public.test", datasource_filename="datasources.minimal.yaml")
    assert {path: path.read_bytes() for path in paths} == first
    assert {name: (DEPLOY / name).read_bytes() for name in templates} == templates


@pytest.mark.parametrize("loki_uid,loki_read_only,expected", [
    ("operator-logs", 0, ["Pyroscope"]),
    ("loki", 0, ["Pyroscope"]),
    ("loki", 1, ["Loki", "Pyroscope"]),
])
def test_minimal_deletes_only_verified_full_profile_datasources(renderer, tmp_path, loki_uid, loki_read_only, expected):
    database = tmp_path / "grafana.db"
    with sqlite3.connect(database) as connection:
        connection.execute("""CREATE TABLE data_source (
            org_id INTEGER, name TEXT, uid TEXT, type TEXT, url TEXT, read_only INTEGER
        )""")
        connection.executemany("INSERT INTO data_source VALUES (?, ?, ?, ?, ?, ?)", [
            (1, "Loki", loki_uid, "loki", "http://127.0.0.1:3100", loki_read_only),
            (1, "Pyroscope", "pyroscope", "grafana-pyroscope-datasource", "http://127.0.0.1:4040", 1),
            (2, "Loki", "loki", "loki", "http://127.0.0.1:3100", 1),
        ])
    before = database.read_bytes()
    renderer.render(DEPLOY, tmp_path, "https://public.example.test",
                    datasource_filename="datasources.minimal.yaml", grafana_database=database)
    sources = yaml.safe_load((tmp_path / "provisioning/datasources/perf.yaml").read_text())
    assert sources.get("deleteDatasources", []) == [{"name": name, "orgId": 1} for name in expected]
    assert database.read_bytes() == before


@pytest.mark.parametrize("malformed", [False, True])
def test_minimal_skips_cleanup_when_datasource_ownership_cannot_be_verified(renderer, tmp_path, capsys, malformed):
    database = tmp_path / "grafana.db"
    if malformed:
        database.write_bytes(b"unreadable database")
    else:
        with sqlite3.connect(database) as connection:
            connection.execute("CREATE TABLE data_source (name TEXT)")
    renderer.render(DEPLOY, tmp_path, "https://public.example.test",
                    datasource_filename="datasources.minimal.yaml", grafana_database=database)
    sources = yaml.safe_load((tmp_path / "provisioning/datasources/perf.yaml").read_text())
    assert "deleteDatasources" not in sources
    assert "Grafana datasource cleanup skipped" in capsys.readouterr().err


@pytest.mark.parametrize("origin", [
    "", "ftp://example.test", "http:///", "https://user:secret@example.test",
    "https://@example.test", "https://:@example.test", "http://example.test/path",
    "https://example.test/?q=x", "https://example.test/#run", "http://example.test?",
    "http://example.test#", "http://example.test:0", "http://example.test:70000",
    "http://example.test:-1", "http://example.test:no", "http://example.test:",
    "http://example.test/\n", " http://example.test", "http://example .test",
    "http://example.test\t", "http://example.test\x00", "http://example.test\\other",
])
@pytest.mark.parametrize("field", ["public_url", "internal_url"])
def test_invalid_origins_do_not_create_or_change_any_generated_file(renderer, tmp_path, field, origin):
    existing = tmp_path / "dashboards/runs.json"
    existing.parent.mkdir()
    existing.write_text("retain existing generated bytes")
    before = {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    kwargs = {"public_url": "http://public.test", "internal_url": "http://internal.test:8088", field: origin}
    with pytest.raises(ValueError):
        renderer.render(DEPLOY, tmp_path, datasource_filename="datasources.yaml", **kwargs)
    after = {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    assert after == before


@pytest.mark.parametrize("origin", ["http://results", "https://results:1", "https://results:65535/", "http://[::1]"])
def test_valid_origin_ports_and_ipv6_render_without_adding_a_second_host(renderer, tmp_path, origin):
    renderer.render(DEPLOY, tmp_path, origin, origin, datasource_filename="datasources.minimal.yaml")
    source = yaml.safe_load((tmp_path / "provisioning/datasources/perf.yaml").read_text())["datasources"][0]
    assert source["jsonData"]["allowedHosts"] == [origin.rstrip("/")]
