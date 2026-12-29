import pytest

from smarthome.setup import parse_selection


def test_selection_keeps_order_and_drops_repeats():
    assert parse_selection("3, 1,3", 3) == [2, 0]
    assert parse_selection("", 2) == [0, 1]


@pytest.mark.parametrize("text", ["0", "4", "-1", "one"])
def test_selection_rejects_bad_input(text):
    with pytest.raises(ValueError):
        parse_selection(text, 3)
