"""Money assertions shared by basket and catalog UI tests."""
import re
from decimal import Decimal
from urllib.parse import urlsplit

from playwright.sync_api import expect


def money(value):
    return Decimal(str(value))


def primary_unit(good):
    # On a contracted buyer account both mode displays net first and VAT below.
    mode = good.get("priceDisplayMode") or "both"
    assert mode in ("without_vat", "both", "with_vat"), f"Unknown display mode: {mode}"
    return money(good["priceWithTaxes" if mode == "with_vat" else "price"])


def expect_money(locator, amount):
    # Ignore locale grouping and decimal separator, but not a single kopeck.
    integer, fraction = format(amount, ".2f").split(".")
    grouped = r"\s*".join(integer)
    expect(locator).to_have_text(re.compile(rf"^\s*{grouped}[.,]{fraction}\s*₽\s*$"))


def api_response(base_url, path, method):
    origin = urlsplit(base_url)
    def matches(response):
        url = urlsplit(response.url)
        return (url.scheme, url.netloc, url.path, response.request.method) == (
            origin.scheme, origin.netloc, path, method
        )
    return matches
