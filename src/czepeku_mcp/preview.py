"""Fetch one selected public preview, cache it, and return image bytes."""
from __future__ import annotations

import asyncio
import io
import os
import uuid

from PIL import Image as PILImage

from .catalog import Catalog
from .extract import preview_url


def jpeg_preview(data: bytes, max_size: int) -> bytes:
    with PILImage.open(io.BytesIO(data)) as image:
        image.thumbnail((max_size, max_size))
        result = io.BytesIO()
        image.convert("RGB").save(result, format="JPEG", quality=85)
        return result.getvalue()


async def fetch_preview(catalog: Catalog, map_id: str, variation_id: str, max_size: int = 1600) -> tuple[bytes, dict]:
    if not 256 <= max_size <= 2048:
        raise ValueError("max_size must be between 256 and 2048 pixels")
    record = catalog.get_map(map_id)
    variant = next((v for v in record["variations"] if v["id"] == variation_id), None)
    if variant is None:
        raise ValueError("Unknown variation_id for this map. Use get_map to list its variations.")
    # IDs come only from the catalog, never accept an arbitrary fetch URL.
    url = preview_url(variation_id, max_size)
    path = catalog.cache_dir / "previews" / f"{variation_id}-{max_size}.jpg"
    if path.exists():
        data = path.read_bytes()
    else:
        body, content_type = await catalog.fetcher.fetch(url)
        if not content_type.startswith("image/"):
            raise ValueError(f"Preview endpoint returned {content_type}")
        data = await asyncio.to_thread(jpeg_preview, body, max_size)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        try:
            temp.write_bytes(data)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    return data, {"map_id": map_id, "map_name": record["name"], "variation_id": variation_id,
                  "variation_name": variant["name"], "source_url": url, "map_url": variant["url"]}
