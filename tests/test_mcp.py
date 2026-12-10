import asyncio
import base64
import io
import json
import sys
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters
from PIL import Image

from czepeku_mcp.preview import fetch_preview
from czepeku_mcp.server import create_server


class ImageFetcher:
    def __init__(self):
        self.calls = []

    async def fetch(self, url):
        self.calls.append(url)
        data = io.BytesIO()
        Image.new('RGB', (2400, 1200), 'green').save(data, 'WEBP')
        return data.getvalue(), 'image/webp'


async def test_preview_bytes_size_cache_and_invalid_ids(catalog):
    catalog.fetcher = ImageFetcher()
    record = catalog.data['maps'][0]
    variant = record['variations'][0]
    data, meta = await fetch_preview(catalog, record['id'], variant['id'], 1000)
    assert meta['variation_name'] == 'Original Day'
    assert Image.open(io.BytesIO(data)).size == (1000, 500)
    cached, _ = await fetch_preview(catalog, record['id'], variant['id'], 1000)
    assert cached == data and len(catalog.fetcher.calls) == 1
    with pytest.raises(ValueError):
        await fetch_preview(catalog, record['id'], 'https://untrusted.example/image')
    with pytest.raises(ValueError):
        await fetch_preview(catalog, record['id'], variant['id'], 10000)
    assert len(catalog.fetcher.calls) == 1


async def verify_tools(client):
    tools = await client.list_tools()
    assert {t.name for t in tools.tools} == {'search_maps', 'get_map', 'fetch_map_preview',
                                            'list_tags', 'catalog_status', 'refresh_catalog',
                                            'find_foundry_module'}
    status = await client.call_tool('catalog_status')
    assert status.structured_content['state'] == 'ready'
    found = await client.call_tool('search_maps', {'query': 'wizard pri'})
    assert found.structured_content['total'] == 1
    detail = await client.call_tool('get_map', {'map_id': 'fantasy/wizard-prison-part-1'})
    assert len(detail.structured_content['variations']) == 23
    bad = await client.call_tool('get_map', {'map_id': 'nonexistent'})
    assert bad.is_error


async def test_in_process_mcp_contract(catalog):
    async with Client(create_server(catalog.cache_dir)) as client:
        await verify_tools(client)


async def test_stdio_and_real_image_content(catalog):
    # A pre-cached image makes this protocol test deterministic and offline.
    record = catalog.data['maps'][0]
    variant = record['variations'][0]
    folder = catalog.cache_dir / 'previews'
    folder.mkdir()
    Image.new('RGB', (500, 300), 'green').save(folder / f"{variant['id']}-1600.jpg", 'JPEG')
    params = StdioServerParameters(command=sys.executable,
                                   args=[str(Path(__file__).parents[1] / 'server.py'),
                                         '--cache-dir', str(catalog.cache_dir)])
    async with Client(params) as client:
        await verify_tools(client)
        result = await client.call_tool('fetch_map_preview',
                                       {'map_id': record['id'], 'variation_id': variant['id']})
        assert not result.is_error
        images = [c for c in result.content if c.type == 'image']
        assert len(images) == 1
        assert images[0].mime_type == 'image/jpeg'
        assert Image.open(io.BytesIO(base64.b64decode(images[0].data))).size == (500, 300)
        assert json.loads(result.content[0].text)['variation_name'] == 'Original Day'


async def test_refresh_catalog_tool_starts_background_task(catalog, monkeypatch):
    # Regression: as a sync tool it ran in a worker thread with no event loop,
    # failed, and left catalog_status stuck at "refreshing" with no task.
    from czepeku_mcp.catalog import Catalog
    release = asyncio.Event()

    async def fake_refresh(self, manual=True):
        await release.wait()

    monkeypatch.setattr(Catalog, 'refresh', fake_refresh)
    async with Client(create_server(catalog.cache_dir)) as client:
        result = await client.call_tool('refresh_catalog')
        assert not result.is_error
        assert result.structured_content['started'] is True
        assert result.structured_content['state'] == 'refreshing'
        again = await client.call_tool('refresh_catalog')
        assert again.structured_content['started'] is False
        release.set()
