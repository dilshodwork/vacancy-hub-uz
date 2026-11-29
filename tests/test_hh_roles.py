"""hh.ru rollari -> kategoriya jadvali testlari."""

import json
from pathlib import Path

import pytest

from app.schema import Category
from app.sources.hh_roles import ROLE_CATEGORY, category_for

FIXTURE = Path(__file__).parent / "fixtures" / "hh" / "professional_roles.json"


def _fixture_roles() -> dict[str, str]:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    roles: dict[str, str] = {}
    for cat in data["categories"]:
        for role in cat["roles"]:
            roles.setdefault(str(role["id"]), role["name"])
    return roles


def test_every_fixture_role_is_mapped():
    roles = _fixture_roles()
    missing = {rid: name for rid, name in roles.items() if rid not in ROLE_CATEGORY}
    assert not missing, f"jadvalda yo'q rollar: {missing}"


def test_no_extra_ids():
    assert set(ROLE_CATEGORY) == set(_fixture_roles())


def test_all_values_are_valid_categories():
    valid = {c.value for c in Category}
    bad = {rid: v for rid, v in ROLE_CATEGORY.items() if v not in valid}
    assert not bad, bad


def test_keys_are_strings():
    assert all(isinstance(k, str) for k in ROLE_CATEGORY)


@pytest.mark.parametrize(
    "role_id, expected",
    [
        ("96", "it"),  # Программист, разработчик
        ("124", "it"),  # Тестировщик
        ("73", "it"),  # Менеджер продукта
        ("18", "finance"),  # Бухгалтер
        ("21", "logistics"),  # Водитель, экспедитор
        ("94", "service"),  # Повар, пекарь, кондитер
        ("132", "education"),  # Учитель, преподаватель, педагог
        ("24", "medicine"),  # Врач
        ("70", "sales"),  # Менеджер по продажам
        ("146", "legal"),  # Юрист
        ("69", "hr_admin"),  # Менеджер по персоналу
        ("118", "hr_admin"),  # Специалист по подбору персонала
        ("40", "other"),  # Другое
    ],
)
def test_spot_checks(role_id, expected):
    assert ROLE_CATEGORY[role_id] == expected
    assert category_for([{"id": role_id, "name": "x"}]) == expected


def test_category_for_empty_and_none():
    assert category_for([]) == "other"
    assert category_for(None) == "other"


def test_category_for_unknown_id():
    assert category_for([{"id": "999999", "name": "?"}]) == "other"


def test_category_for_first_known_role_wins():
    roles = [{"id": "999999"}, {"id": "18"}, {"id": "96"}]
    assert category_for(roles) == "finance"


def test_category_for_int_id():
    assert category_for([{"id": 96}]) == "it"
