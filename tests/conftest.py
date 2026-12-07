import json
from pathlib import Path

import pytest

from czepeku_mcp.catalog import Catalog, SCHEMA_VERSION
from czepeku_mcp.extract import map_detail

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def snapshot():
    themes = [{"name": "Stargazing", "url": "https://www.czepeku.com/fantasy/maps/search/astral",
               "tags": ["astral"]}]
    fantasy = map_detail((FIXTURES / "fantasy-detail.html").read_text(encoding="utf-8"),
                         "fantasy", "wizard-prison-part-1", themes)
    scifi = map_detail((FIXTURES / "scifi-detail.html").read_text(encoding="utf-8"),
                       "scifi", "command-bridge", [])
    return {"schema_version": SCHEMA_VERSION, "updated_at": "2026-10-04T12:00:00+00:00",
            "maps": [fantasy, scifi], "aliases": {"fantasy": {"stars": ["astral"]}, "scifi": {}},
            "themes": {"fantasy": themes, "scifi": []}}


@pytest.fixture
def catalog(tmp_path, snapshot):
    (tmp_path / "catalog.json").write_text(json.dumps(snapshot), encoding="utf-8")
    catalog = Catalog(tmp_path)
    catalog.load()
    return catalog
