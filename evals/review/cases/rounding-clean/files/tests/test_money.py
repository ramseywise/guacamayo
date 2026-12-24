from decimal import Decimal as D

from pricing.invoice import invoice_total, line_total, tax
from pricing.money import to_cents


def test_rounds_to_the_nearest_cent():
    assert to_cents(D("1.234")) == D("1.23")
    assert to_cents(D("1.236")) == D("1.24")


def test_halves_round_up():
    assert to_cents(D("0.135")) == D("0.14")
    assert to_cents(D("2.675")) == D("2.68")
    assert to_cents(D("0.015")) == D("0.02")
    assert to_cents(D("0.125")) == D("0.13")
    assert to_cents(D("2.665")) == D("2.67")


def test_whole_cents_are_left_alone():
    assert to_cents(D("19.99")) == D("19.99")
    assert to_cents(D("0")) == D("0")


def test_line_total_is_price_times_quantity():
    assert line_total(D("19.99"), D("3")) == D("59.97")
    assert line_total(D("0.333"), D("3")) == D("1.00")


def test_tax_is_rounded_to_cents():
    assert tax(D("100.00"), D("0.19")) == D("19.00")
    assert tax(D("10.10"), D("0.07")) == D("0.71")


def test_invoice_total_adds_tax_on_the_net():
    lines = iter([(D("10.00"), D("2")), (D("5.00"), D("1"))])
    assert invoice_total(lines, D("0.19")) == D("29.75")
