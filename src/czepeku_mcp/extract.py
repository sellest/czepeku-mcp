"""Read structured public page data without evaluating site JavaScript."""
from __future__ import annotations

import json
import re
from typing import Any, Iterator
from urllib.parse import unquote, urljoin

from bs4 import BeautifulSoup

SITE = "https://www.czepeku.com"
CDN = "https://content.encounterkit.com"
GENRES = ("fantasy", "scifi")


class ExtractionError(ValueError):
    pass


def flight_records(html: str) -> Iterator[Any]:
    # Next.js splits its Flight stream across script tags, including inside JSON
    # strings. Join the decoded chunks before reading records. Never eval JS.
    chunks = re.findall(r'self\.__next_f\.push\((\[1,.*?\])\)</script>', html, re.S)
    try:
        stream = "".join(json.loads(chunk)[1] for chunk in chunks)
    except (ValueError, TypeError) as exc:
        raise ExtractionError("Invalid Next.js page data") from exc
    decoder = json.JSONDecoder()
    for match in re.finditer(r"(?m)^[0-9a-f]+:", stream):
        try:
            record, _ = decoder.raw_decode(stream[match.end():])
        except ValueError:
            continue  # Module references and Flight text records are not JSON.
        yield record


def dictionaries(value: Any) -> Iterator[dict]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from dictionaries(child)
    elif isinstance(value, list):
        for child in value:
            yield from dictionaries(child)


def catalog_index(html: str, genre: str) -> dict:
    for record in flight_records(html):
        for props in dictionaries(record):
            if isinstance(props.get("allMapGroups"), list):
                groups = [g for g in props["allMapGroups"]
                          if g.get("perspective") == "MAP" and g.get("genre", "").lower() == genre]
                if not groups:
                    raise ExtractionError(f"Empty {genre} map catalog")
                if len({g["slug"] for g in groups}) != len(groups):
                    raise ExtractionError(f"Duplicate {genre} map slugs")
                return {"groups": groups, "tags": props.get("tags", []),
                        "aliases": {a["slug"]: a["tagSlugs"] for a in props.get("aliases", [])}}
    raise ExtractionError(f"Missing structured {genre} catalog; site format may have changed")


def theme_presets(html: str, genre: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    prefix = f"/{genre}/maps/search/"
    themes = []
    for link in soup.find_all("a", href=True):
        href = link["href"]
        name = link.get_text(" ", strip=True)
        if href.startswith(prefix) and name:
            themes.append({"name": name, "url": urljoin(SITE, href),
                           "tags": unquote(href[len(prefix):]).split("+")})
    if not themes:
        raise ExtractionError(f"Missing {genre} theme presets")
    return themes


def preview_url(variant_id: str, size: int = 1600) -> str:
    if not re.fullmatch(r"[0-9a-f]{32}", variant_id):
        raise ExtractionError("Unexpected public preview identifier")
    return (f"{CDN}/cdn-cgi/image/width={size},quality=80,format=jpeg/"
            f"{CDN}/map/preview/{variant_id}.webp")


def map_detail(html: str, genre: str, slug: str, themes: list[dict]) -> dict:
    group = None
    for record in flight_records(html):
        for props in dictionaries(record):
            candidate = props.get("group")
            if isinstance(candidate, dict) and candidate.get("slug") == slug and "maps" in candidate:
                group = candidate
                break
        if group is not None:
            break
    if group is None or not group["maps"]:
        raise ExtractionError(f"Missing variations for {genre}/{slug}")
    if group.get("genre", "").lower() != genre:
        raise ExtractionError(f"Wrong genre for {genre}/{slug}")
    url = f"{SITE}/{genre}/maps/{slug}"
    variants = []
    for raw in group["maps"]:
        tags = sorted({t["tag"]["slug"] for t in raw.get("mapTags", [])})
        variant = {"id": raw["id"], "slug": raw["slug"], "name": raw["variant_name"],
                   "url": f"{url}/{raw['slug']}", "tags": tags,
                   "preview_url": preview_url(raw["id"])}
        variants.append(variant)
    if len({v["id"] for v in variants}) != len(variants):
        raise ExtractionError(f"Duplicate variations for {genre}/{slug}")
    tags = sorted({tag for v in variants for tag in v["tags"]})
    matched_themes = [{"name": t["name"], "url": t["url"]} for t in themes
                      if set(tags).intersection(t["tags"])]
    series = [{"name": c["name"], "url": f"{SITE}/{genre}/maps/series/{c['slug']}"}
              for c in group.get("indexedCollections", [])]
    return {"id": f"{genre}/{slug}", "name": group["name"], "genre": genre,
            "url": url, "description": group.get("description") or "",
            "released_on": group.get("releasedOn"), "tags": tags, "themes": matched_themes,
            "series": series, "variations": variants}
