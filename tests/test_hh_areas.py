"""hh.ru hududlarini o'zbekcha lotin nomga o'girish testlari."""

import json
import re
from pathlib import Path

import pytest

from app.sources.hh_areas import AREA_UZ, area_uz

FIXTURE = Path(__file__).parent / "fixtures" / "hh" / "areas_97.json"
CYRILLIC = re.compile(r"[\u0400-\u04FF]")


def _flatten(node: dict) -> list[dict]:
    out = []
    for child in node.get("areas") or []:
        out.append(child)
        out.extend(_flatten(child))
    return out


AREAS = _flatten(json.loads(FIXTURE.read_text(encoding="utf-8")))


def test_fixture_not_empty():
    assert len(AREAS) > 100


@pytest.mark.parametrize("area", AREAS, ids=lambda a: f"{a['id']}-{a['name']}")
def test_every_fixture_id_mapped(area):
    assert area["id"] in AREA_UZ
    val = area_uz({"id": area["id"], "name": area["name"]})
    assert val and val.strip() == val
    assert not CYRILLIC.search(val), val
    assert "(" not in val and ")" not in val, val


def test_all_mapping_values_clean():
    for k, v in AREA_UZ.items():
        assert v, k
        assert not CYRILLIC.search(v), (k, v)
        assert "(" not in v and ")" not in v, (k, v)
        assert "ʻ" not in v and "ʼ" not in v and "‘" not in v and "’" not in v, (k, v)


@pytest.mark.parametrize(
    "ru,uz",
    [
        ("Ташкент", "Toshkent"),
        ("Фергана", "Farg'ona"),
        ("Самарканд", "Samarqand"),
        ("Коканд", "Qo'qon"),
        ("Нукус", "Nukus"),
        ("Андижан", "Andijon"),
        ("Акташ (Узбекистан)", "Oqtosh"),
    ],
)
def test_spot_checks(ru, uz):
    area = next(a for a in AREAS if a["name"] == ru)
    assert area_uz({"id": area["id"], "name": area["name"]}) == uz


def test_fallback_unknown_id():
    val = area_uz({"id": "999999", "name": "Новый город (Тест)"})
    assert val == "Noviy gorod"
    assert not CYRILLIC.search(val)
    assert "(" not in val and ")" not in val


def test_fallback_lowercase_gets_capitalized():
    assert area_uz({"id": "1", "name": "город"}) == "Gorod"


def test_none_and_empty():
    assert area_uz(None) is None
    assert area_uz({}) is None
    assert area_uz({"id": "999999"}) is None
    assert area_uz({"id": "999999", "name": ""}) is None
    assert area_uz({"id": "999999", "name": "(Тест)"}) is None


def test_int_id_works():
    assert area_uz({"id": 2759, "name": "Ташкент"}) == "Toshkent"
