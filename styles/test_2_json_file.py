"""STYLE 2, the answers stand in a JSON file. For long answers, or answers that several tests share.

`uv run pytest --mockkit-fill -k your_test` writes such a file for you: you fill in what AWS answers.
"""

import pytest


@pytest.mark.mockkit("mocks/reserved.json")
def test_goods_are_reserved(buy):
    assert buy("kettle", 2).status == 202


@pytest.mark.mockkit("mocks/sold_out.json")
def test_not_enough_in_stock(buy):
    assert buy("kettle", 50).status == 409
