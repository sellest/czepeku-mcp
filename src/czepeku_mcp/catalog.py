"""Atomic local catalog snapshots, refresh lifecycle, and offline search."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import unicodedata
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from .extract import GENRES, SITE, catalog_index, map_detail, theme_presets
from .network import Fetcher

log = logging.getLogger(__name__)
SCHEMA_VERSION = 1


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold().strip()
    return " ".join(text.replace("-", " ").split())


def description_summary(text: str) -> str:
    first_sentence = re.split(r"(?<=[.!?])\s+", " ".join(text.split()), maxsplit=1)[0]
    return first_sentence if len(first_sentence) <= 200 else first_sentence[:197].rstrip() + "..."


@asynccontextmanager
async def refresh_lock(path: Path):
    # Advisory locks are released by the OS on process exit. Keep the file to
    # avoid unlinking a lock held by a different Claude Code session.
    handle = path.open("a+b")
    if handle.seek(0, 2) == 0:
        handle.write(b"0")
        handle.flush()
    if os.name == "nt":
        import msvcrt

        def acquire():
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

        def release():
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        def acquire():
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

        def release():
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    acquired = False
    try:
        while not acquired:
            try:
                acquire()
                acquired = True
            except (BlockingIOError, PermissionError):
                await asyncio.sleep(0.5)
        yield
    finally:
        if acquired:
            release()
        handle.close()


class Catalog:
    def __init__(self, cache_dir: Path, fetcher: Fetcher | None = None):
        self.cache_dir = cache_dir
        self.path = cache_dir / "catalog.json"
        self.fetcher = fetcher or Fetcher()
        self.data: dict | None = None
        self._stamp: tuple[int, int] | None = None
        self.task: asyncio.Task | None = None
        self.state = "empty"
        self.completed = 0
        self.total = 0
        self.error: str | None = None

    def load(self):
        if not self.path.exists():
            return
        stat = self.path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        if stamp == self._stamp:
            return
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if data.get("schema_version") != SCHEMA_VERSION or not data.get("maps"):
            raise ValueError("Catalog is invalid or outdated; run refresh_catalog")
        if {m["genre"] for m in data["maps"]} != set(GENRES):
            raise ValueError("Catalog does not include both genres; run refresh_catalog")
        # Older snapshots remain usable without a network refresh.
        for record in data["maps"]:
            for variant in record["variations"]:
                variant.pop("dimensions", None)
        self.data, self._stamp = data, stamp
        if self.state in {"empty", "ready"}:
            self.state = "ready"

    def status(self) -> dict:
        try:
            self.load()
        except (ValueError, OSError) as exc:
            self.error = str(exc)
            if not self.is_refreshing:
                self.state = "error"
        counts = {g: sum(m["genre"] == g for m in self.data["maps"]) for g in GENRES} if self.data else {}
        return {"state": self.state, "catalog_available": self.data is not None,
                "updated_at": self.data["updated_at"] if self.data else None,
                "map_counts": counts,
                "variation_count": sum(len(m["variations"]) for m in self.data["maps"]) if self.data else 0,
                "refresh_completed": self.completed, "refresh_total": self.total,
                "error": self.error}

    @property
    def is_refreshing(self) -> bool:
        return self.task is not None and not self.task.done()

    def start(self, manual: bool = False) -> bool:
        if self.is_refreshing:
            return False
        self.status()
        if not manual and (self.data is not None or self.path.exists()):
            return False
        # Create the task first so a failure cannot leave a phantom "refreshing" state.
        self.task = asyncio.create_task(self._run_refresh(manual))
        self.state = "refreshing"
        self.error = None
        self.completed = self.total = 0
        return True

    async def _run_refresh(self, manual: bool):
        try:
            await self.refresh(manual)
        except Exception as exc:
            self.state, self.error = "error", f"{type(exc).__name__}: {exc}"
            log.exception("Catalog refresh failed; previous snapshot preserved")

    async def refresh(self, manual: bool = True):
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.state, self.error = "refreshing", None
        async with refresh_lock(self.cache_dir / "refresh.lock"):
            if not manual and self.path.exists():
                self.load()
                self.state = "ready"
                return
            maps, aliases, themes = [], {}, {}
            indexes = {}
            for genre in GENRES:
                index_html = await self.fetcher.html(f"{SITE}/{genre}/maps")
                indexes[genre] = catalog_index(index_html, genre)
                aliases[genre] = indexes[genre]["aliases"]
                themes[genre] = theme_presets(await self.fetcher.html(f"{SITE}/{genre}/maps/themes"), genre)
            self.total = sum(len(i["groups"]) for i in indexes.values())
            # Four workers bound memory and requests, even for a large catalog.
            queue = asyncio.Queue()
            for genre, index in indexes.items():
                for group in index["groups"]:
                    queue.put_nowait((genre, group["slug"]))

            async def worker():
                while not queue.empty():
                    genre, slug = queue.get_nowait()
                    html = await self.fetcher.html(f"{SITE}/{genre}/maps/{slug}")
                    maps.append(map_detail(html, genre, slug, themes[genre]))
                    self.completed += 1
                    if self.completed % 25 == 0 or self.completed == self.total:
                        log.info("Catalog: %s/%s maps", self.completed, self.total)

            workers = [asyncio.create_task(worker()) for _ in range(4)]
            try:
                await asyncio.gather(*workers)
            finally:
                for task in workers:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*workers, return_exceptions=True)
            snapshot = {"schema_version": SCHEMA_VERSION,
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                        "aliases": aliases, "themes": themes,
                        "maps": sorted(maps, key=lambda m: (m["genre"], m["name"].casefold()))}
            temp = self.path.with_suffix(f".{uuid.uuid4().hex}.tmp")
            try:
                with temp.open("w", encoding="utf-8") as handle:
                    json.dump(snapshot, handle, ensure_ascii=False, separators=(",", ":"))
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp, self.path)
            finally:
                temp.unlink(missing_ok=True)
            self.load()
            self.state, self.error = "ready", None

    def require(self) -> dict:
        self.load()
        if self.data is None:
            raise ValueError("Catalog is not ready. Use catalog_status to check first-launch progress; "
                             "if refresh failed, run refresh_catalog to retry.")
        return self.data

    def get_map(self, map_id: str) -> dict:
        for record in self.require()["maps"]:
            if record["id"] == map_id:
                return record
        raise ValueError(f"Unknown map_id: {map_id}. Use search_maps to find the exact ID.")

    def search(self, query: str = "", tags: list[str] | None = None, genre: str | None = None,
               limit: int = 10, offset: int = 0) -> dict:
        if genre is not None and genre not in GENRES:
            raise ValueError("genre must be fantasy, scifi, or omitted")
        if not 1 <= limit <= 50 or offset < 0:
            raise ValueError("limit must be 1..50 and offset must be nonnegative")
        data = self.require()
        name_query = normalize(query)
        tag_queries = [normalize(t) for t in tags or [] if normalize(t)]
        results = []
        for record in data["maps"]:
            if genre and record["genre"] != genre:
                continue
            # A tag query matches an exact canonical tag or publisher alias.
            resolved = set(tag_queries)
            for alias, targets in data["aliases"].get(record["genre"], {}).items():
                if normalize(alias) in resolved:
                    resolved.update(normalize(t) for t in targets)
            map_name_matches = not name_query or name_query in normalize(record["name"])
            description_matches = bool(name_query) and name_query in normalize(record["description"])
            matching = []
            for variant in record["variations"]:
                text_matches = map_name_matches or description_matches or name_query in normalize(variant["name"])
                tag_matches = not tag_queries or bool(resolved.intersection(normalize(t) for t in variant["tags"]))
                if text_matches and tag_matches:
                    matching.append(variant)
            if not matching:
                continue
            results.append({"id": record["id"], "name": record["name"],
                            "description": description_summary(record["description"]),
                            "tags": record["tags"], "variation_count": len(record["variations"])})
        results.sort(key=lambda r: (normalize(r["name"]) != name_query,
                                    name_query not in normalize(r["name"]), normalize(r["name"]), r["id"]))
        return {"total": len(results), "offset": offset, "limit": limit,
                "next_offset": offset + limit if offset + limit < len(results) else None,
                "results": results[offset:offset + limit]}

    def list_tags(self, query: str = "", genre: str | None = None) -> dict:
        if genre is not None and genre not in GENRES:
            raise ValueError("genre must be fantasy, scifi, or omitted")
        data = self.require()
        counts: dict[str, int] = {}
        for record in data["maps"]:
            if not genre or record["genre"] == genre:
                for tag in record["tags"]:
                    if normalize(query) in normalize(tag):
                        counts[tag] = counts.get(tag, 0) + 1
        return {"tags": [{"tag": t, "map_count": n} for t, n in sorted(counts.items())]}
