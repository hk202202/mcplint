from mcplint.tokens import estimate_json_tokens, estimate_tokens


def test_empty_text_is_zero_tokens() -> None:
    assert estimate_tokens("") == 0


def test_estimate_rounds_up_every_four_characters() -> None:
    assert estimate_tokens("a") == 1
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("abcde") == 2
    assert estimate_tokens("a" * 1024) == 256
    assert estimate_tokens("a" * 1025) == 257


def test_estimate_counts_code_points_not_utf8_bytes() -> None:
    assert estimate_tokens("é") == 1


def test_json_token_estimate_is_stable() -> None:
    payload = {"name": "list_notes", "ok": True}
    assert estimate_json_tokens(payload) == estimate_tokens('{"name":"list_notes","ok":true}')
