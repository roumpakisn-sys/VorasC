"""Embed bundled WebP assets in live and exported Gantt HTML."""

from base64 import b64encode
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=2)
def background_url(asset="gantt-preview-background.webp"):
    image = Path(__file__).with_name("assets") / asset
    return "data:image/webp;base64," + b64encode(image.read_bytes()).decode("ascii")
