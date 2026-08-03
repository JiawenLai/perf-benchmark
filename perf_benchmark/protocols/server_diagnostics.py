import hashlib
from typing import NamedTuple

import aiohttp


MEDIA_TYPES = ("text/plain", "application/openmetrics-text")
PARSER_VERSION = "prometheus-text-v1"


class PrometheusSnapshot(NamedTuple):
    body_hash: str
    content_type: str
    series: dict[tuple[str, str], float]
    restart_marker: float | None


async def fetch_prometheus_snapshot(
    url: str,
    headers: dict[str, str],
    timeout_s: float,
    limit: int,
    names: tuple[str, ...],
) -> PrometheusSnapshot:
    async with aiohttp.ClientSession(trust_env=True) as session, session.get(
        url, headers=headers, timeout=aiohttp.ClientTimeout(total=timeout_s)
    ) as response:
        content_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
        if response.status != 200:
            raise ValueError(f"http_{response.status}")
        if content_type not in MEDIA_TYPES:
            raise ValueError("content_type")
        body = bytearray()
        while chunk := await response.content.read(min(65536, limit + 1 - len(body))):
            body.extend(chunk)
            if len(body) > limit:
                raise ValueError("response_too_large")
    return parse_prometheus(bytes(body), content_type, names)


def parse_prometheus(
    body: bytes, content_type: str, names: tuple[str, ...]
) -> PrometheusSnapshot:
    wanted, series, types = set(names), {}, {}
    for line in body.decode("utf-8").splitlines():
        if line.startswith("# TYPE "):
            parts = line.split()
            if len(parts) == 4:
                types[parts[2]] = parts[3]
            continue
        if not line or line.startswith("#"):
            continue
        parts = line.rsplit(None, 1)
        if len(parts) != 2:
            raise ValueError("invalid_sample")
        sample, raw_value = parts
        name = sample.split("{", 1)[0]
        if name in wanted:
            try:
                series[(name, sample)] = float(raw_value)
            except ValueError as error:
                raise ValueError("invalid_sample") from error
    sampled = {key[0] for key in series}
    typed = {name for name in wanted if name in types or name.removesuffix("_total") in types}
    if wanted.difference(sampled).union(wanted.difference(typed)):
        raise ValueError("missing_counter")
    if any(types.get(name, types.get(name.removesuffix("_total"))) != "counter" for name in wanted):
        raise ValueError("not_counter")
    restart_marker = next((
        float(line.rsplit(None, 1)[1])
        for line in body.decode("utf-8").splitlines()
        if line.startswith("process_start_time_seconds ")
    ), None)
    return PrometheusSnapshot(
        hashlib.sha256(body).hexdigest(), content_type, series, restart_marker
    )
