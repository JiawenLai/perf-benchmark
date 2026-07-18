from __future__ import annotations

import base64
import mimetypes
from pathlib import Path


def inline_local_image(item: dict) -> None:
    image = item.get("image_url")
    if item.get("type") != "image_url" or not isinstance(image, dict):
        return
    value = image.get("url")
    path = Path(value) if isinstance(value, str) else None
    if path is not None and path.is_file():
        mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        image["url"] = f"data:{mime};base64,{encoded}"
