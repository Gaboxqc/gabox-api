import json
from pathlib import Path
from typing import Any

import pytest

from api.vendor.matching import ProductKey, product_key, same_product

DATA = Path(__file__).parent / "data"
TITLES = json.loads((DATA / "titles.json").read_text(encoding="utf-8"))
PAIRS: list[dict[str, Any]] = json.loads(
    (DATA / "matching_pairs.json").read_text(encoding="utf-8")
)["pairs"]
REAL_TITLES = set(TITLES["dealnews"]) | {
    row["title"] for shop in ("siman", "walmart") for row in TITLES[shop]
}


def match(a: str, b: str) -> bool:
    return same_product(product_key(a), product_key(b))


def test_there_are_at_least_40_pairs_and_both_answers_are_tested() -> None:
    assert len(PAIRS) >= 40
    assert sum(p["match"] for p in PAIRS) >= 10
    assert sum(not p["match"] for p in PAIRS) >= 30


def test_every_pair_uses_real_titles() -> None:
    assert [t for p in PAIRS for t in (p["a"], p["b"]) if t not in REAL_TITLES] == []


@pytest.mark.parametrize("pair", PAIRS, ids=[p["why"] for p in PAIRS])
def test_real_pair_gives_the_right_answer(pair: dict[str, Any]) -> None:
    assert match(pair["a"], pair["b"]) == pair["match"]
    assert match(pair["b"], pair["a"]) == pair["match"]


# Every title in a group is the same product, checked by hand: one shop listing it in several
# colors, or DealNews posting the same deal twice. Any two titles of a group may match.
SAME_PRODUCT_GROUPS = [
    [
        "Celular Apple Iphone 18 Pro Max Azul 256GB Almacenamiento",
        "Celular Apple Iphone 18 Pro Max Burgundy 256GB Almacenamiento",
        "Celular Apple Iphone 18 Pro Max Negro 256GB Almacenamiento",
        "Celular Apple Iphone 18 Pro Max Plata 256GB Almacenamiento",
    ],
    [
        "Control PlayStation 5 Dualsense original Color Azul Cromado",
        "Control PlayStation 5 Dualsense original Color Morado Galactico",
        "Control PlayStation 5 Dualsense original Color Negro Obscuro",
        "Sony PS5 DualSense Wireless Controller for $55 + free shipping",
    ],
    [
        "JBL Vibe Beam True Wireless Headphones for $30 + free shipping",
        "JBL Vibe Beam True Wireless Headphones for $30 + free shipping w/ Prime",
    ],
    ["Mouse Logitech Inalambrico Color Azul M170", "Mouse Logitech Inalámbrico M170"],
    [
        "Samsung P9 Express 512GB microSDXC Memory Card for $100 + free shipping",
        "Samsung P9 Express 512GB microSDXC Memory Card for $92 + free shipping",
    ],
]


def test_no_two_different_real_products_match_by_accident() -> None:
    """Every pair of real titles that matches is a labelled true pair or in a group."""
    allowed = {frozenset((p["a"], p["b"])) for p in PAIRS if p["match"]}
    allowed |= {frozenset((a, b)) for group in SAME_PRODUCT_GROUPS for a in group for b in group}
    keys = [(t, product_key(t)) for t in sorted(REAL_TITLES)]
    unexpected = [
        (a, b)
        for i, (a, ka) in enumerate(keys)
        for b, kb in keys[i + 1 :]
        if same_product(ka, kb) and frozenset((a, b)) not in allowed
    ]
    assert unexpected == []


@pytest.mark.parametrize(
    "title",
    [
        "Audífonos tipo AirPods Pro 3 con cancelación de ruido",
        "Funda para AirPods Pro 3",
        "Apple AirPods Pro 3 (Renewed)",
        "Apple AirPods Pro 3 - Open Box",
        "iPhone 17 Pro case compatible with MagSafe",
        "Samsung Galaxy S26 Ultra reacondicionado 256GB",
        "Apple Black Friday Deals at Amazon: Up to 55% off + free shipping w/ Prime",
    ],
)
def test_copies_accessories_used_and_offers_have_no_key(title: str) -> None:
    assert product_key(title) is None


def test_airpods_pro_3_never_match_airpods_3() -> None:
    assert not match("Apple AirPods Pro 3", "Apple AirPods 3")
    assert not match("Apple AirPods Pro (3rd Generation)", "Apple AirPods (3rd Generation)")


def test_generation_written_in_english_or_spanish_is_the_same() -> None:
    assert match("Apple AirPods Pro (3rd Generation)", "Audífonos Apple AirPods Pro 3")
    assert match("Apple AirPods Pro 3rd Gen", "Apple AirPods Pro 3.ª generación")


def test_storage_and_size_are_read_in_any_spelling() -> None:
    key = product_key("Samsung 55-inch QN90F Neo QLED TV 1 TB")
    assert key is not None
    assert (key.storage, key.size) == ("1tb", "55in")
    assert match('Samsung 55" QN90F Neo QLED TV', "Televisor Samsung QN90F Neo QLED 55 pulgadas")
    assert not match('Samsung 55" QN90F Neo QLED TV', 'Samsung 65" QN90F Neo QLED TV')


def test_a_part_known_on_one_side_only_is_no_match() -> None:
    assert not match("Apple iPhone 17 256GB", "Apple iPhone 17")
    assert not match('Samsung 55" QN90F Neo QLED TV', "Samsung QN90F Neo QLED TV")


def test_a_title_naming_two_brands_or_none_has_no_key() -> None:
    assert product_key("Sony Samsung WH-1000XM6") is None
    assert product_key("Wireless Earbuds Pro 3") is None


def test_the_key_reads_as_text() -> None:
    key = product_key("Celular Apple Iphone 18 Pro Max Azul 256GB Almacenamiento")
    assert key == ProductKey("apple", "18 iphone", "max pro", "256gb", None)
    assert key.text == "apple|18 iphone|max pro|256gb|"
