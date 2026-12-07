import asyncio
import json

import pytest

from czepeku_mcp.catalog import Catalog, description_summary
from czepeku_mcp.extract import ExtractionError, SITE, catalog_index, map_detail
from conftest import FIXTURES


def flight(value):
    return '<script>self.__next_f.push(' + json.dumps([1, '2a:' + json.dumps(value) + '\n']) + ')</script>'


class FakeFetcher:
    def __init__(self, broken=False):
        self.calls = []
        self.broken = broken

    async def html(self, url):
        self.calls.append(url)
        await asyncio.sleep(0)
        genre = 'fantasy' if '/fantasy/' in url else 'scifi'
        slug = 'wizard-prison-part-1' if genre == 'fantasy' else 'command-bridge'
        if url.endswith('/themes'):
            return f'<a href="/{genre}/maps/search/astral+portal"><span>Stargazing</span></a>'
        if url.endswith('/maps'):
            return flight({'allMapGroups': [{'slug': slug, 'perspective': 'MAP', 'genre': genre.upper()}],
                           'aliases': [{'slug': 'stars', 'tagSlugs': ['astral']}]})
        if self.broken and genre == 'scifi':
            return '<html>Temporary error page</html>'
        return (FIXTURES / f'{genre}-detail.html').read_text(encoding='utf-8')


def test_real_detail_data_and_stream_boundaries(snapshot):
    fantasy, scifi = snapshot['maps']
    assert len(fantasy['variations']) == 23
    assert len(scifi['variations']) == 20
    assert all('dimensions' not in v for m in snapshot['maps'] for v in m['variations'])
    assert fantasy['series'][0]['name'] == 'Wizard Prison'
    assert fantasy['themes'][0]['name'] == 'Stargazing'
    assert scifi['variations'][0]['tags'] == []  # Never invent missing publisher tags.


def test_site_format_errors_do_not_become_empty_catalogs():
    with pytest.raises(ExtractionError):
        catalog_index('<html>Oops</html>', 'scifi')
    with pytest.raises(ExtractionError):
        map_detail('<html>Oops</html>', 'fantasy', 'wizard-prison-part-1', [])


def test_legacy_dimensions_do_not_reach_tool_responses(tmp_path, snapshot):
    for record in snapshot['maps']:
        for variant in record['variations']:
            variant['dimensions'] = {'columns': 37, 'rows': 60}
    (tmp_path / 'catalog.json').write_text(json.dumps(snapshot), encoding='utf-8')
    catalog = Catalog(tmp_path)
    detail = catalog.get_map('fantasy/wizard-prison-part-1')
    search = catalog.search(query='wizard')
    assert 'dimensions' not in json.dumps(detail)
    assert 'dimensions' not in json.dumps(search)


def test_partial_names_any_tags_and_variant_scope(catalog):
    assert catalog.search(query='WIZARD PRI')['total'] == 1
    assert catalog.search(query='black hole')['results'][0]['id'] == 'scifi/command-bridge'
    result = catalog.search(tags=['portal', 'nonexistent'])
    assert result['total'] == 1
    assert 'portal' in result['results'][0]['tags']
    assert catalog.search(tags=['stars'])['total'] == 1
    assert catalog.search(query='Command', tags=['portal'])['total'] == 0
    assert catalog.search(query='Original Night', tags=['portal'])['total'] == 1
    assert catalog.search(genre='scifi')['total'] == 1


def test_compact_search_keeps_full_details_in_card(catalog):
    result = catalog.search(query='wizard')['results'][0]
    assert set(result) == {'id', 'name', 'description', 'tags', 'variation_count'}
    assert result['description'] == 'Welcome to the outer approach of the enigmatic Wizard Prison, the first installment in an enthralling series.'
    detail = catalog.get_map(result['id'])
    assert len(detail['description']) > len(result['description'])
    assert detail['themes'] and detail['series'] and len(detail['variations']) == 23
    assert len(description_summary('x' * 500)) == 200
    assert description_summary('First sentence!\nSecond sentence.') == 'First sentence!'
    assert description_summary('') == ''


def test_description_search_and_tag_intersection(catalog):
    # These words occur only in the description, not any map/variation name.
    result = catalog.search(query='POWERFUL   TALISMANS', tags=['portal', 'unknown'])
    assert result['total'] == 1
    assert result['results'][0]['id'] == 'fantasy/wizard-prison-part-1'
    assert catalog.search(query='powerful talismans', tags=['unknown'])['total'] == 0
    assert catalog.search(query='powerful talismans', genre='scifi')['total'] == 0
    assert catalog.search(query='floating seed vault', genre='scifi')['total'] == 1


def test_pagination_and_validation(catalog):
    first = catalog.search(limit=1)
    second = catalog.search(limit=1, offset=first['next_offset'])
    assert first['total'] == 2 and second['next_offset'] is None
    assert first['results'][0]['id'] != second['results'][0]['id']
    with pytest.raises(ValueError):
        catalog.search(genre='unknown')
    with pytest.raises(ValueError):
        catalog.search(limit=0)
    with pytest.raises(ValueError):
        catalog.get_map('made-up')
    assert catalog.list_tags(query='PORT')['tags'][0]['tag'] == 'portal'


async def test_first_launch_and_cached_restart(tmp_path):
    fetcher = FakeFetcher()
    catalog = Catalog(tmp_path, fetcher)
    assert catalog.start()
    await catalog.task
    assert catalog.status()['state'] == 'ready'
    assert catalog.status()['map_counts'] == {'fantasy': 1, 'scifi': 1}
    calls = len(fetcher.calls)
    restarted = Catalog(tmp_path, fetcher)
    assert not restarted.start()
    assert len(fetcher.calls) == calls
    assert restarted.search(query='prison')['total'] == 1


async def test_failed_refresh_preserves_catalog(catalog):
    original = catalog.path.read_bytes()
    catalog.fetcher = FakeFetcher(broken=True)
    assert catalog.start(manual=True)
    assert not catalog.start(manual=True)
    assert catalog.search(query='bridge')['total'] == 1
    await catalog.task
    assert catalog.status()['state'] == 'error'
    assert catalog.status()['catalog_available']
    assert catalog.path.read_bytes() == original
    assert catalog.search(query='prison')['total'] == 1


async def test_other_sessions_reload_refreshed_snapshot(catalog):
    other = Catalog(catalog.cache_dir)
    other.load()
    catalog.fetcher = FakeFetcher()
    await catalog.refresh()
    assert other.status()['updated_at'] == catalog.status()['updated_at']


async def test_concurrent_first_launch_crawls_once(tmp_path):
    fetcher = FakeFetcher()
    one, two = Catalog(tmp_path, fetcher), Catalog(tmp_path, fetcher)
    one.start()
    two.start()
    await asyncio.gather(one.task, two.task)
    assert len(fetcher.calls) == 6
    assert one.status()['map_counts'] == two.status()['map_counts']
