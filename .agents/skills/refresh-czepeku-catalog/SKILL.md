---
name: refresh-czepeku-catalog
description: Refresh the local Czepeku fantasy and sci-fi map catalog when the user asks to update or resync its data. Do not refresh as part of ordinary map searches.
---

Call the Czepeku MCP server's `refresh_catalog` tool once. It starts a background
refresh and returns immediately. If `started` is false and state is `refreshing`,
join the existing refresh instead of starting another one.

Check `catalog_status` periodically until state is `ready` or `error`; allow time
between checks (about 10 seconds). A full refresh can take several minutes.
Existing catalog data remains searchable while the refresh runs.

On success, report the catalog timestamp and map counts by genre. On failure,
report the error and whether `catalog_available` is true: an existing snapshot
is preserved. Do not retry automatically or claim the catalog was updated.

If the MCP server is unavailable, use the project's Python environment to run
`server.py --refresh` from the project root, using the same `CZEPEKU_CACHE_DIR`
configured for the server. Check the exit code and final status. Do not change
MCP configuration or refresh a different cache directory as a workaround.
