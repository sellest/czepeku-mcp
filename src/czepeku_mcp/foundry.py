"""Foundry VTT module manifest links imported from a saved Patreon post.

The links stay in the local cache directory and never in the repository. Entries
are stored as raw name/URL pairs and matched to catalog maps at lookup time, so
a catalog refresh picks up maps that are newer than the import.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path

from bs4 import BeautifulSoup

FILENAME = "foundry_links.json"
MANIFEST_HREF = re.compile(r"\.json(?:[?#]|$)", re.IGNORECASE)
URL_SLUG = re.compile(r"czepeku-(?:fantasy|scifi)-maps-([a-z0-9-]+)\.json", re.IGNORECASE)
FUZZY_CUTOFF = 0.9


def match_key(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold()
    text = re.sub(r"['’`]", "", text.replace("&", " and "))
    words = re.sub(r"[^a-z0-9]+", " ", text).split()
    words = ["part" if w == "pt" else w for w in words]
    if words[:1] == ["the"]:
        words = words[1:]
    return " ".join(words)


def parse_post(html: str) -> list[dict]:
    """Extract {name, url} pairs from a saved post: <p><strong>Name</strong> <a href=...json>."""
    soup = BeautifulSoup(html, "html.parser")
    entries, seen = [], set()
    for anchor in soup.find_all("a", href=MANIFEST_HREF):
        url = anchor["href"].strip()
        if not url.startswith("https://") or url in seen:
            continue
        block = anchor.find_parent(["p", "li"])
        label = block.find("strong") if block else None
        name = " ".join((label or block or anchor).get_text(" ", strip=True).split())
        if not name or name.casefold() == "json":
            continue
        seen.add(url)
        entries.append({"name": name, "manifest_url": url})
    if not entries:
        raise ValueError("No Foundry manifest links found; save the post as 'Webpage, HTML only' while logged in")
    return entries


def save_links(cache_dir: Path, entries: list[dict], source: str) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / FILENAME
    temp = cache_dir / f".{FILENAME}.{uuid.uuid4().hex}.tmp"
    payload = {"imported_at": datetime.now(timezone.utc).isoformat(), "source": source, "entries": entries}
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temp, path)
    return path


class FoundryLinks:
    def __init__(self, cache_dir: Path):
        self.path = cache_dir / FILENAME
        self._stamp = None
        self._catalog_key = None
        self.entries: list[dict] = []
        self.by_map: dict[str, list[dict]] = {}
        self.names: dict[str, str] = {}

    @property
    def available(self) -> bool:
        return self.path.exists()

    def _load(self, catalog: dict):
        maps = catalog["maps"]
        if not self.path.exists():
            self._stamp, self.entries, self.by_map, self.names = None, [], {}, {}
            return
        stat = self.path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        catalog_key = catalog["updated_at"]
        if stamp == self._stamp and catalog_key == self._catalog_key:
            return
        raw = json.loads(self.path.read_text(encoding="utf-8"))["entries"]
        by_key: dict[str, list[str]] = {}
        by_slug: dict[str, list[str]] = {}
        for record in maps:
            by_key.setdefault(match_key(record["name"]), []).append(record["id"])
            by_slug.setdefault(record["id"].split("/", 1)[1], []).append(record["id"])
        self.names = {m["id"]: m["name"] for m in maps}
        self.entries = [{**e, **self._resolve(e, by_key, by_slug)} for e in raw]
        self.by_map = {}
        for entry in self.entries:
            if entry["map_id"]:
                self.by_map.setdefault(entry["map_id"], []).append(entry)
        self._stamp, self._catalog_key = stamp, catalog_key

    @staticmethod
    def _resolve(entry: dict, by_key: dict, by_slug: dict) -> dict:
        key = match_key(entry["name"])
        found = by_key.get(key) or by_slug.get(key.replace(" ", "-"))
        if not found and (m := URL_SLUG.search(entry["manifest_url"])):
            found = by_slug.get(m.group(1).lower())
        if found and len(found) == 1:
            return {"map_id": found[0], "match": "exact"}
        if not found:
            # Typos only: same word count and a very close spelling, with a single best candidate.
            words = len(key.split())
            candidates = [k for k in by_key if len(k.split()) == words and len(by_key[k]) == 1]
            close = difflib.get_close_matches(key, candidates, n=2, cutoff=FUZZY_CUTOFF)
            if len(close) == 1:
                return {"map_id": by_key[close[0]][0], "match": "fuzzy"}
        return {"map_id": None, "match": None}

    def for_map(self, map_id: str, catalog: dict) -> list[dict]:
        self._load(catalog)
        return [{"name": e["name"], "manifest_url": e["manifest_url"]} for e in self.by_map.get(map_id, [])]

    def find(self, query: str, catalog: dict, limit: int = 10) -> dict:
        if not self.available:
            raise ValueError("No Foundry links imported. Run: server.py --import-foundry <saved post .html>")
        if not 1 <= limit <= 50:
            raise ValueError("limit must be 1..50")
        self._load(catalog)
        names = self.names
        key = match_key(query)
        hits = [e for e in self.entries
                if key in match_key(e["name"]) or (e["map_id"] and key in match_key(names[e["map_id"]]))]
        hits.sort(key=lambda e: (match_key(e["name"]) != key, e["name"]))
        return {"total": len(hits), "results": [
            {"name": e["name"], "manifest_url": e["manifest_url"], "map_id": e["map_id"],
             "map_name": names.get(e["map_id"])} for e in hits[:limit]]}

    def summary(self, catalog: dict) -> dict:
        self._load(catalog)
        return {"entries": len(self.entries),
                "matched": sum(bool(e["map_id"]) for e in self.entries),
                "fuzzy": [(e["name"], e["map_id"]) for e in self.entries if e["match"] == "fuzzy"],
                "unmatched": [e["name"] for e in self.entries if not e["map_id"]]}
