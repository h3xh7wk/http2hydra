from http2hydra.wordlists import discover_wordlists, pick_preferred_wordlist


def test_pick_preferred_wordlist_prefers_rockyou(tmp_path):
    (tmp_path / "alpha.txt").write_text("alpha", encoding="utf-8")
    (tmp_path / "rockyou.txt").write_text("rockyou", encoding="utf-8")

    found = discover_wordlists([tmp_path])
    preferred = pick_preferred_wordlist(found)

    assert preferred is not None
    assert preferred.name == "rockyou.txt"


def test_discover_wordlists_includes_nested(tmp_path):
    nested = tmp_path / "lists"
    nested.mkdir()
    inner = nested / "custom.txt"
    inner.write_text("data", encoding="utf-8")

    found = discover_wordlists([tmp_path])

    assert inner in found
