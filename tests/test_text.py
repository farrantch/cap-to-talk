from cap_to_talk.text import normalize_for_typing, strip_wrapping_quotes


def test_normalizes_typography_onto_one_line():
    value = "  Hello   “world”…  \r\n\n\nSecond —\tparagraph. "

    assert normalize_for_typing(value) == 'Hello "world"... Second - paragraph.'


def test_strips_only_matching_wrapping_quotes():
    assert strip_wrapping_quotes('"hello"') == "hello"
    assert strip_wrapping_quotes("'hello'") == "hello"
    assert strip_wrapping_quotes("\"hello'") == "\"hello'"
