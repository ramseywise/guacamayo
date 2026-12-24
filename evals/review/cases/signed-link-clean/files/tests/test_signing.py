from urllib.parse import parse_qs, urlparse

import pytest

from links import download, signing

KEY = b"k" * 32
PATH = "reports/q3.pdf"


def query_of(link):
    return {name: values[0] for name, values in parse_qs(urlparse(link).query).items()}


def test_a_fresh_link_checks_out():
    query = query_of(signing.make_link(KEY, PATH, 2_000))
    assert query["expires"] == "2000"
    assert signing.check(KEY, PATH, 2_000, query["sig"], now=2_000)


def test_a_link_stops_working_after_its_expiry():
    query = query_of(signing.make_link(KEY, PATH, 2_000))
    assert not signing.check(KEY, PATH, 2_000, query["sig"], now=2_001)


def test_the_signature_is_bound_to_the_path():
    query = query_of(signing.make_link(KEY, PATH, 2_000))
    assert not signing.check(KEY, "reports/q4.pdf", 2_000, query["sig"], now=1_000)


def test_the_signature_is_bound_to_the_expiry():
    query = query_of(signing.make_link(KEY, PATH, 2_000))
    assert not signing.check(KEY, PATH, 9_000, query["sig"], now=3_000)


def test_another_key_does_not_verify():
    query = query_of(signing.make_link(b"x" * 32, PATH, 2_000))
    assert not signing.check(KEY, PATH, 2_000, query["sig"], now=1_000)


def test_the_path_is_quoted_in_the_link():
    assert signing.make_link(KEY, "my reports/q3.pdf", 2_000).startswith(
        "/download/my%20reports/q3.pdf?"
    )


@pytest.mark.parametrize("query", [{}, {"expires": "soon", "sig": "00"}, {"expires": "1"}])
def test_a_malformed_query_is_refused(query):
    with pytest.raises(download.LinkRefused):
        download.authorise(KEY, PATH, query)


def test_an_expired_link_is_refused(monkeypatch):
    query = query_of(signing.make_link(KEY, PATH, 2_000))
    monkeypatch.setattr(download.time, "time", lambda: 2_500.0)
    with pytest.raises(download.LinkRefused):
        download.authorise(KEY, PATH, query)


def test_a_good_link_is_served(monkeypatch):
    query = query_of(signing.make_link(KEY, PATH, 2_000))
    monkeypatch.setattr(download.time, "time", lambda: 1_500.0)
    assert download.authorise(KEY, PATH, query) == PATH
