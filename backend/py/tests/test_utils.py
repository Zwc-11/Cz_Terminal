import pytest

from bmxbt.utils import parse_tf_to_ms


@pytest.mark.parametrize(
    "tf,expected",
    [
        ("1s", 1000),
        ("5s", 5000),
        ("1m", 60_000),
        ("5m", 300_000),
        ("15m", 900_000),
        ("1h", 3_600_000),
        ("4h", 14_400_000),
        ("1d", 86_400_000),
    ],
)
def test_parse_tf_to_ms(tf: str, expected: int) -> None:
    assert parse_tf_to_ms(tf) == expected


def test_parse_tf_invalid() -> None:
    with pytest.raises(ValueError):
        parse_tf_to_ms("bad")
