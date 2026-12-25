import pytest

from uyemanager.domain.versions import (
    TitleKey,
    parse_title,
)


@pytest.mark.parametrize(
    "title",
    [
        "Untrue",
        "UNTRUE",
        "Untrue (Explicit)",
        "Untrue [Clean]",
        "Untrue (Album Version)",
        "Untrue - Single",
        "Untrue (feat. Guest)",
    ],
)
def test_the_same_work(title: str) -> None:
    assert parse_title(title) == TitleKey("untrue")


@pytest.mark.parametrize(
    "title",
    [
        "Untrue (Deluxe Edition)",
        "Untrue (2011 Remaster)",
        "Untrue - Remastered 2011",
        "Untrue (Remastered) [Expanded]",
        "Untrue (10th Anniversary)",
        "Untrue (Bonus Track Version)",
    ],
)
def test_a_reissue_is_the_same_work_and_says_so(title: str) -> None:
    assert parse_title(title) == TitleKey("untrue", is_reissue=True)


@pytest.mark.parametrize(
    ("title", "variant"),
    [
        ("Untrue (Live)", "live:live"),
        ("Untrue (Live at Leeds)", "live:live at leeds"),
        ("Untrue - Live", "live:live"),
        ("Untrue (Remixes)", "remix:remixes"),
        ("Untrue (Kode9 Remix)", "remix:kode9 remix"),
        ("Untrue (Instrumental)", "instrumental"),
        ("Untrue (Instrumentals)", "instrumental"),
        ("Untrue (Acoustic)", "acoustic"),
        ("Untrue (Demos)", "demo"),
        ("Untrue (Radio Edit)", "edit"),
        ("Untrue (Extended Mix)", "extended"),
        ("Untrue (Mono)", "alternate"),
    ],
)
def test_another_version_is_another_work(title: str, variant: str) -> None:
    parsed = parse_title(title)
    assert (parsed.key, parsed.variant) == ("untrue", variant)


def test_a_live_reissue_is_both() -> None:
    parsed = parse_title("Untrue (Live) [Remastered]")
    assert parsed == TitleKey("untrue", variant="live:live", is_reissue=True)


@pytest.mark.parametrize("title", ["Kindred EP", "Kindred (EP)", "Kindred - EP", "Kindred E.P."])
def test_ep_is_a_type_not_a_name(title: str) -> None:
    assert parse_title(title) == TitleKey("kindred", is_ep=True)


@pytest.mark.parametrize(
    ("title", "key"),
    [
        ("Группа крови", "группа крови"),
        ("Something (Part 1)", "something part 1"),
        ("Hits Vol. 2", "hits volume 2"),
        ("1989 (Taylor's Version)", "1989 taylor s version"),
        ("(Live)", "live"),
        ("???", "???"),
        ("", ""),
    ],
)
def test_keys(title: str, key: str) -> None:
    assert parse_title(title).key == key
