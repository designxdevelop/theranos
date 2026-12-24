import pytest


@pytest.fixture
def ledger(tmp_path):
    log = tmp_path / "audit.txt"
    log.write_text("9007199254740992")
    return log


@pytest.mark.parametrize("delta,expected", [(1, 9007199254740993), (-1, 9007199254740991)])
def test_audit(ledger, delta, expected):
    assert int(ledger.read_text()) + delta == expected


def test_imaginary_funding():
    with pytest.raises(ValueError, match="invalid literal"):
        int("unicorn")
