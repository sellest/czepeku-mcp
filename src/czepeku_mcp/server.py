from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver import Image

from .catalog import Catalog
from .foundry import FoundryLinks, parse_post, save_links
from .preview import fetch_preview


def create_server(cache_dir: Path) -> MCPServer:
    catalog = Catalog(cache_dir)
    foundry = FoundryLinks(cache_dir)

    @asynccontextmanager
    async def lifespan(server):
        # Build in the background so stdio initialization never waits for a crawl.
        catalog.start()
        try:
            yield {"catalog": catalog}
        finally:
            if catalog.is_refreshing:
                catalog.task.cancel()
                await asyncio.gather(catalog.task, return_exceptions=True)

    mcp = MCPServer("Czepeku Maps", version="0.1.0", lifespan=lifespan, instructions=(
        "Search the local Czepeku catalog, then use get_map to inspect all named variations. "
        "Search and metadata tools do not fetch images. Fetch a preview only when the user "
        "requests an image check or you are confident the selected variation is a good match "
        "and want to verify it visually; otherwise ask the user whether to check it first. "
        "Do not inspect batches of previews speculatively. Refresh the catalog only when "
        "the user asks, using the refresh-czepeku-catalog skill. On first launch the catalog "
        "builds in the background; check catalog_status before searching if it is not ready. "
        "get_map includes foundry_modules (Foundry VTT manifest URLs) when the user has imported "
        "them; use find_foundry_module to look one up by name, including maps not in the catalog."
    ))

    @mcp.tool()
    def search_maps(query: str = "", tags: list[str] | None = None, genre: str | None = None,
                    limit: int = 10, offset: int = 0) -> dict[str, Any]:
        """Search cached names or descriptions by case-insensitive substring; match ANY supplied tag.

        Tags are exact publisher tags or aliases (list_tags helps discover them).
        Query matches a map name, variation name, or map description. With tags,
        a matching variation must have at least one requested tag. Descriptions
        are the publisher's original text, usually English; this is not semantic
        or translated search. genre: fantasy or scifi; omit for both.
        Compact results contain only id, name, first description sentence (max
        200 characters), tags, and variation_count. Use get_map for the full
        description, themes, series, and all variations. Empty filters browse the catalog.
        Images are fetched only by fetch_map_preview.
        """
        return catalog.search(query, tags, genre, limit, offset)

    @mcp.tool()
    def get_map(map_id: str) -> dict[str, Any]:
        """List ALL named variations, tags, description, themes, and series.

        Use the exact map ID from search_maps, e.g. fantasy/wizard-prison-part-1.
        Does not download images. Theme membership follows the website's tag presets.
        foundry_modules lists Foundry VTT manifest URLs (paste into Install Module >
        Manifest URL) when the user has imported them; it is omitted otherwise.
        """
        record = catalog.get_map(map_id)
        if foundry.available:
            record = {**record, "foundry_modules": foundry.for_map(map_id, catalog.require())}
        return record

    @mcp.tool()
    def find_foundry_module(query: str, limit: int = 10) -> dict[str, Any]:
        """Find Foundry VTT module manifest URLs by partial map name.

        Searches the user's imported module list, including entries that do not
        match a catalog map (map_id null). Give the manifest_url to the user to
        paste into Foundry's Install Module > Manifest URL field.
        """
        return foundry.find(query, catalog.require(), limit)

    @mcp.tool(structured_output=False)
    async def fetch_map_preview(map_id: str, variation_id: str, max_size: int = 1600) -> list:
        """Return the actual image of ONE selected variation for visual inspection.

        Use exact IDs from search_maps/get_map. Fetch when the user asks for a visual
        check or you are confident this variation fits and want to verify it. If
        uncertain about the match, ask the user whether to check the preview first.
        max_size is the longest image edge (256..2048); public previews are cached.
        """
        data, metadata = await fetch_preview(catalog, map_id, variation_id, max_size)
        return [json.dumps(metadata, ensure_ascii=False), Image(data=data, format="jpeg")]

    @mcp.tool()
    def list_tags(query: str = "", genre: str | None = None) -> dict[str, Any]:
        """Discover cached canonical tags using an optional partial tag name and genre filter."""
        return catalog.list_tags(query, genre)

    @mcp.tool()
    def catalog_status() -> dict[str, Any]:
        """Check catalog timestamp, counts, and first-launch/manual refresh progress without fetching."""
        return catalog.status()

    @mcp.tool()
    async def refresh_catalog() -> dict[str, Any]:
        # Async so it runs on the server's event loop: sync tools run in a worker
        # thread, where the background refresh task cannot be created.
        """Start a manual refresh of both catalogs ONLY when the user requests it.

        Returns immediately. Poll catalog_status until state is ready or error.
        Existing data stays searchable during refresh; failures preserve it.
        Calling this during an active refresh joins that refresh, without restarting it.
        """
        started = catalog.start(manual=True)
        return {"started": started, **catalog.status()}

    return mcp


def main():
    parser = argparse.ArgumentParser(description="Czepeku Maps MCP server (stdio)")
    parser.add_argument("--cache-dir", type=Path,
                        default=Path(os.environ.get("CZEPEKU_CACHE_DIR", ".czepeku-cache")))
    parser.add_argument("--refresh", action="store_true", help="Refresh catalog and exit")
    parser.add_argument("--status", action="store_true", help="Print local catalog status and exit")
    parser.add_argument("--import-foundry", type=Path, metavar="HTML",
                        help="Import Foundry manifest links from a saved Patreon post and exit")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.import_foundry:
        cache_dir = args.cache_dir.resolve()
        entries = parse_post(args.import_foundry.read_text(encoding="utf-8"))
        path = save_links(cache_dir, entries, args.import_foundry.name)
        catalog = Catalog(cache_dir)
        report = {"saved_to": str(path), "entries": len(entries)}
        if catalog.status()["catalog_available"]:
            report.update(FoundryLinks(cache_dir).summary(catalog.require()))
        print(json.dumps(report, indent=2, ensure_ascii=False))
    elif args.refresh or args.status:
        catalog = Catalog(args.cache_dir.resolve())
        if args.refresh:
            asyncio.run(catalog.refresh())
        print(json.dumps(catalog.status(), indent=2))
    else:
        create_server(args.cache_dir.resolve()).run(transport="stdio")


if __name__ == "__main__":
    main()
