import base64
import mimetypes
from pathlib import Path


def inline_local_image(item: dict) -> None:
    image = item.get("image_url")
    if item.get("type") != "image_url" or not isinstance(image, dict):
        return
    value = image.get("url")
    if isinstance(value, str) and (path := Path(value)).is_file():
        image["url"] = (
            f"data:{mimetypes.guess_type(path)[0] or 'application/octet-stream'};base64,"
            f"{base64.b64encode(path.read_bytes()).decode('ascii')}"
        )
