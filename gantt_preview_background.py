"""Embed the bundled preview image in live and exported Gantt HTML."""

from base64 import b64encode
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def background_url():
    image = Path(__file__).with_name("assets") / "gantt-preview-background.webp"
    return "data:image/webp;base64," + b64encode(image.read_bytes()).decode("ascii")
