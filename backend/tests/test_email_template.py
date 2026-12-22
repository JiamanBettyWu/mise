"""Layout of the item photos in the daily outfit email."""

import re

import pytest

from services.email_template import render_outfit_email

WEATHER = {
    "temp_high_c": 24,
    "temp_low_c": 15,
    "conditions": "clear",
    "precip_chance": 0.1,
    "wind_kmh": 10,
}


def _rows(count):
    """Photos and total cells in each table row, for an outfit of `count` items."""
    items = [{"name": f"Item {i}", "photo_url": f"http://x/{i}"} for i in range(count)]
    html = render_outfit_email(WEATHER, [{"items": items}], "Today")
    assert re.findall(r'alt="([^"]+)"', html) == [i["name"] for i in items]
    rows = re.findall(r"<tr>(.*?)</tr>", html, re.S)
    return [(row.count("<img"), row.count("<td")) for row in rows]


@pytest.mark.parametrize(
    "count, rows",
    [
        (1, [(1, 2)]),
        (2, [(2, 2)]),
        (3, [(3, 3)]),
        (4, [(2, 2), (2, 2)]),
        (5, [(3, 3), (2, 3)]),
        (6, [(3, 3), (3, 3)]),
        (7, [(3, 3), (3, 3), (1, 3)]),
    ],
)
def test_items_wrap_into_rows_of_equal_width_cells(count, rows):
    assert _rows(count) == rows
