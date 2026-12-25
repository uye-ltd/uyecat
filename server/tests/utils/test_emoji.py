from uyemanager.utils.emoji import (
    Emoji,
)


def test_emoji_values() -> None:
    assert Emoji.ROCKET.value == "🚀"
    assert Emoji.STOP_SIGN.value == "🛑"
    assert Emoji.SUNGLASSES.value == "😎"
    assert Emoji.PRAY.value == "🙏"
    assert {e.name for e in Emoji} == {"ROCKET", "STOP_SIGN", "SUNGLASSES", "PRAY"}
