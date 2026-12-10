import json

import pytest
from mcp import Client

from czepeku_mcp.foundry import FoundryLinks, match_key, parse_post, save_links
from czepeku_mcp.server import create_server

# Fake URLs only: real manifest links stay in the user's local cache.
POST = """<html><body><h2>Map Module Links</h2>
<p><strong>Wizard Prison Part 1</strong> <a href="https://example.test/a/module.json?dl=1">JSON</a></p>
<p><strong>Command Bridgee</strong> <a href="https://example.test/b/module.json">JSON</a></p>
<p><strong>Totally New Map</strong> <a href="https://example.test/c/czepeku-fantasy-maps-new.json">JSON</a></p>
<p><strong>Duplicate</strong> <a href="https://example.test/a/module.json?dl=1">JSON</a></p>
<p><a href="https://example.test/not-a-manifest.zip">ZIP</a></p>
</body></html>"""


def test_parse_post_extracts_named_manifest_links():
    entries = parse_post(POST)
    assert [e["name"] for e in entries] == ["Wizard Prison Part 1", "Command Bridgee", "Totally New Map"]
    assert entries[0]["manifest_url"] == "https://example.test/a/module.json?dl=1"
    with pytest.raises(ValueError):
        parse_post("<html><p>Locked post</p></html>")


def test_match_key_normalizes_publisher_spellings():
    assert match_key("Wizard Prison Pt. 1") == match_key("Wizard Prison Part 1")
    assert match_key("The Crystal Veil") == match_key("Crystal Veil")
    assert match_key("Archon’s Villa & Catacombs") == "archons villa and catacombs"


def test_links_resolve_against_catalog(catalog):
    save_links(catalog.cache_dir, parse_post(POST), "post.html")
    links = FoundryLinks(catalog.cache_dir)
    data = catalog.require()
    scifi = next(m for m in data["maps"] if m["genre"] == "scifi")
    assert links.for_map("fantasy/wizard-prison-part-1", data) == [
        {"name": "Wizard Prison Part 1", "manifest_url": "https://example.test/a/module.json?dl=1"}]
    summary = links.summary(data)
    assert summary["matched"] == 2 and summary["unmatched"] == ["Totally New Map"]
    assert summary["fuzzy"] == [("Command Bridgee", scifi["id"])]
    unmatched = links.find("new map", data)["results"]
    assert unmatched == [{"name": "Totally New Map", "map_id": None, "map_name": None,
                          "manifest_url": "https://example.test/c/czepeku-fantasy-maps-new.json"}]


def test_fuzzy_matching_fixes_typos_but_not_different_words():
    maps = {"blue dragon lair": ["fantasy/blue-dragon-lair"], "village bakery": ["fantasy/village-bakery"]}
    slugs = {"blue-dragon-lair": ["fantasy/blue-dragon-lair"], "village-bakery": ["fantasy/village-bakery"]}
    resolve = lambda name: FoundryLinks._resolve({"name": name, "manifest_url": "https://example.test/m.json"},
                                                  maps, slugs)["map_id"]
    assert resolve("Villlage Bakery") == "fantasy/village-bakery"
    assert resolve("Black Dragon Lair") is None


async def test_mcp_tools_expose_links_only_after_import(catalog):
    async with Client(create_server(catalog.cache_dir)) as client:
        detail = await client.call_tool("get_map", {"map_id": "fantasy/wizard-prison-part-1"})
        assert "foundry_modules" not in detail.structured_content
        missing = await client.call_tool("find_foundry_module", {"query": "wizard"})
        assert missing.is_error
        save_links(catalog.cache_dir, parse_post(POST), "post.html")
        detail = await client.call_tool("get_map", {"map_id": "fantasy/wizard-prison-part-1"})
        assert detail.structured_content["foundry_modules"][0]["manifest_url"].endswith("dl=1")
        found = await client.call_tool("find_foundry_module", {"query": "wizard prison"})
        assert found.structured_content["results"][0]["map_id"] == "fantasy/wizard-prison-part-1"
