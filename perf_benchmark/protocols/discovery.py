import logging

import aiohttp


async def preflight_model(
    base_url: str,
    model: str,
    api_key: str,
    extra_headers: dict[str, str],
    timeout_s: float,
) -> str:
    logging.getLogger(__name__).debug(
        "model_preflight_start base_url=%s configured=%s", base_url, bool(model)
    )
    headers = {**extra_headers, **({"Authorization": f"Bearer {api_key}"} if api_key else {})}
    try:
        async with aiohttp.ClientSession(trust_env=True) as session, session.get(
            f"{base_url.rstrip('/')}/v1/models",
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=min(float(timeout_s), 30.0)),
        ) as response:
            if response.status in {404, 405} and model:
                return logging.getLogger(__name__).warning(
                    "model_discovery_unsupported using_configured_model=%s", model
                ) or model
            if response.status != 200:
                raise ValueError(f"GET /v1/models returned HTTP {response.status}")
            payload = await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as error:
        raise ValueError(f"model service preflight failed for {base_url}: {error}") from error
    data = payload.get("data", ()) if isinstance(payload, dict) else ()
    models = tuple(item["id"] for item in data if isinstance(item, dict) and item.get("id"))
    if not models and not model:
        raise ValueError("model service preflight returned no model IDs")
    resolved = model or str(models[0])
    if not model and len(models) > 1:
        logging.getLogger(__name__).warning(
            "multiple_models_discovered selected=%s count=%s", resolved, len(models)
        )
    logging.getLogger(__name__).debug(
        "model_preflight_complete model=%s count=%s", resolved, len(models)
    )
    return resolved
