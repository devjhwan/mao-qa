from hypothesis import given, settings

from lib.data import ODD_STRINGS, empty_text, long_text, odd_unicode, unique, unusual_text, whitespace_text


def test_unique_names_differ_and_keep_the_prefix():
    names = {unique("res") for _ in range(100)}
    assert len(names) == 100 and all(n.startswith("res-") for n in names)


@given(empty_text)
def test_empty_text(value):
    assert value == ""


@given(whitespace_text)
def test_whitespace_text(value):
    assert value and not value.strip()


@settings(max_examples=5)
@given(long_text)
def test_long_text(value):
    assert len(value) >= 1_000


@given(odd_unicode)
def test_odd_unicode_is_nonempty_text(value):
    assert isinstance(value, str) and value
    value.encode("utf-8")  # no lone surrogates: every value can be sent as JSON


def test_odd_strings_have_no_lone_surrogates():
    for value in ODD_STRINGS:
        value.encode("utf-8")


@given(unusual_text)
def test_unusual_text_is_text(value):
    assert isinstance(value, str)
