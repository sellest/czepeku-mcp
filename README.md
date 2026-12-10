# Czepeku Maps MCP

Python stdio MCP server for Claude Code. Searches a local catalog of fantasy and
sci-fi battlemaps, lists every named variation, and returns a selected public
preview as an MCP image that Claude can inspect.

## Run in this project

The local `.venv` and `.mcp.json` are configured for this Windows workspace.
Open Claude Code here and enable the `czepeku` server when prompted. Project MCP
configuration is documented in [Claude Code's MCP guide](https://code.claude.com/docs/en/mcp).

On an empty cache, the server starts building both catalogs in the background.
MCP initialization stays responsive; `catalog_status` reports progress. Allow
several minutes before the first search. Later launches and searches use only
the saved catalog. Public previews download on demand and are cached separately.

To install on another machine, use Python 3.10+:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe server.py
```

Then register the server with your MCP client, replacing `C:\path\to\czepeku-mcp`
with the folder you cloned into:

- **Claude Code**: copy [examples/claude.mcp.json](examples/claude.mcp.json) to
  `.mcp.json` in the project root (it is gitignored, since it holds local paths).
- **Codex**: add the block from [examples/codex-config.toml](examples/codex-config.toml)
  to `~/.codex/config.toml`.

On macOS/Linux, use `.venv/bin/python` and forward-slash paths.
`CZEPEKU_CACHE_DIR` sets the cache location; `--cache-dir` overrides it. Without
either, the default is `.czepeku-cache` in the working directory. The project
configuration uses an absolute path so launching from another directory uses
the same snapshot.

## Tools

| Tool | Purpose |
| --- | --- |
| `search_maps` | Partial name or description, any supplied tag, optional genre, compact results, pagination |
| `get_map` | Full description, all variations, tags, themes, series |
| `fetch_map_preview` | One actual JPEG image plus source metadata |
| `list_tags` | Discover publisher tags and map counts |
| `catalog_status` | Timestamp, counts, availability, refresh progress/errors |
| `refresh_catalog` | Start an explicitly requested manual refresh |
| `find_foundry_module` | Foundry VTT manifest URL by partial map name (after import) |

Example search arguments:

```json
{"query": "prison", "tags": ["portal", "astral"], "genre": "fantasy", "limit": 10}
```

The query matches case-insensitive substrings in map names, variation names,
and full map descriptions. Descriptions use the publisher's original language
(usually English); search does not translate queries or perform semantic matching.
Tags match exact canonical tags or the website's aliases; multiple tags use OR.
With a query and tags, a variation must match the tag filter and either its name
or its map's name/description must match the query.

Search results contain only `id`, `name`, `description` (the first sentence,
capped at 200 characters), `tags`, and `variation_count`. Full descriptions,
themes, series, links, and all variations are available through `get_map`.
IDs are unambiguous:
`fantasy/wizard-prison-part-1` identifies a map, and its variations use publisher
image IDs.

Search and detail calls return metadata without image bytes. Claude is instructed
to fetch a preview when the user requests a visual check or it is confident the
variation fits and wants to verify it. When unsure about the match, it should ask
before checking a preview. This is agent guidance, not an enforceable judgment
inside the server. Default previews have a longest edge of 1600 pixels;
`max_size` accepts 256–2048.

## Foundry VTT module links

If you're a Czepeku patron, you can import the Foundry VTT manifest links from the
"Foundry VTT Modules - Master Post" on Patreon. In your browser, open the post while
logged in, save it with Ctrl+S as "Webpage, HTML only", then run:

```powershell
.\.venv\Scripts\python.exe server.py --cache-dir .czepeku-cache --import-foundry "path\to\saved-post.html"
```

The links are written to `foundry_links.json` in the cache directory. They are
patron content, so they never go into the repository. The import reports how
many links matched catalog maps. Matching happens at lookup time, so a later
catalog refresh picks up maps that are newer than your snapshot. Re-run the
import whenever the post gets new maps.

After the import, `get_map` includes `foundry_modules` (name and `manifest_url`),
and `find_foundry_module` looks a link up by partial name, including entries the
catalog doesn't have (`map_id: null`). Paste a manifest URL into Foundry under
*Add-on Modules → Install Module → Manifest URL*.

Matching normalizes spellings such as `Pt.`/`Part`, a leading "The" and
apostrophes. Fuzzy matching applies only to near-identical spellings with the
same word count (typos like "Villlage Bakery"), never to different words.

## Manual refresh

Use `/refresh-czepeku-catalog` in Claude Code or `$refresh-czepeku-catalog` in
Codex (or just ask either one to refresh the catalog). The project skill calls
`refresh_catalog`, checks progress, and reports completion or failure.

The same skill ships in two places: `.claude/skills` for Claude Code (see the
[Claude Code skills guide](https://code.claude.com/docs/en/skills)) and
`.agents/skills` for Codex. Keep both copies identical; `tests/test_skills.py`
fails if they drift.

The refresh tool returns immediately. An existing catalog stays searchable while
both catalogs are rebuilt. A snapshot is replaced atomically only after every
map detail page succeeds; failed refreshes preserve the previous catalog. An OS
lock coordinates multiple processes sharing the cache, and running servers
reload snapshots written by another process. An interrupted first build can be
restarted with the refresh tool; it starts the crawl again.

You can also refresh or inspect status outside MCP:

```powershell
.\.venv\Scripts\python.exe server.py --refresh
.\.venv\Scripts\python.exe server.py --status
```

## Extraction and limitations

The extractor reads public Next.js Flight data embedded in catalog/detail HTML.
It decodes JSON without evaluating JavaScript. Variations and their tags come
from the publisher's map records; missing tags stay empty. Theme labels are
derived by matching those tags against the website's theme presets. Series
links come from the map's indexed collections.

Only named public variations and previews are collected. The catalog omits
animation and grid/gridless export choices. No account or download-pack access
is needed. Preview URLs use the site's public image CDN transformation route.
The initial snapshot has 409 fantasy maps and 130 sci-fi maps, with 11,910 named
variations. Twelve sci-fi maps currently have no publisher tags and can be found
by name. These counts can change after a refresh.

Catalog requests are limited to four concurrent workers, paced to four requests
per second, with bounded retries for transient errors. Website layout/data
changes produce extraction errors rather than silently replacing the catalog
with empty results. Images are fetched only for a catalog variation ID.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Offline tests cover real structured page fixtures from both genres, tag and
variation matching, first-launch caching, failed-refresh preservation,
concurrent refresh coordination, image resizing/caching, and MCP
tool calls over an actual stdio subprocess. No live crawl runs during tests.
