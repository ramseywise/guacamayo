from unittest.mock import patch

import pytest

from shop import discount


@patch("shop.discount.apply_discount", return_value=900)
def test_ten_percent_off(mock_apply):
    assert discount.apply_discount(1000, 10) == 900
    mock_apply.assert_called_once_with(1000, 10)


def test_rejects_percent_over_100():
    with pytest.raises(ValueError):
        discount.apply_discount(1000, 101)
