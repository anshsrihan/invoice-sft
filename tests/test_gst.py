from decimal import Decimal

import pytest

from core.gst import resolve_tax_split


def test_matching_states_use_equally_split_cgst_and_sgst():
    split = resolve_tax_split("Maharashtra", "Maharashtra", 18, 1000)

    assert split == {
        "type": "intra",
        "cgst": Decimal("90.00"),
        "sgst": Decimal("90.00"),
        "igst": Decimal("0.00"),
    }


def test_different_states_use_igst_only():
    split = resolve_tax_split("Maharashtra", "Karnataka", 5, "120.50")

    assert split["type"] == "inter"
    assert split["cgst"] == Decimal("0.00")
    assert split["sgst"] == Decimal("0.00")
    assert split["igst"] == Decimal("6.03")


def test_states_are_required():
    with pytest.raises(ValueError, match="place of supply"):
        resolve_tax_split("Maharashtra", "", 18, 100)


def test_18_percent_on_100000_intra_and_inter():
    intra = resolve_tax_split("Delhi", "Delhi", 18, 100000)
    assert intra == {
        "type": "intra",
        "cgst": Decimal("9000.00"),
        "sgst": Decimal("9000.00"),
        "igst": Decimal("0.00"),
    }

    inter = resolve_tax_split("Delhi", "Maharashtra", 18, 100000)
    assert inter == {
        "type": "inter",
        "cgst": Decimal("0.00"),
        "sgst": Decimal("0.00"),
        "igst": Decimal("18000.00"),
    }


def test_18_percent_on_odd_amount_rounds_per_component():
    intra = resolve_tax_split("Delhi", "Delhi", 18, "100.33")
    assert intra["cgst"] == Decimal("9.03")
    assert intra["sgst"] == Decimal("9.03")
    assert intra["igst"] == Decimal("0.00")

    inter = resolve_tax_split("Delhi", "Maharashtra", 18, "100.33")
    assert inter["igst"] == Decimal("18.06")


def test_zero_percent_rate():
    split = resolve_tax_split("Delhi", "Delhi", 0, "100000")
    assert split == {
        "type": "intra",
        "cgst": Decimal("0.00"),
        "sgst": Decimal("0.00"),
        "igst": Decimal("0.00"),
    }
