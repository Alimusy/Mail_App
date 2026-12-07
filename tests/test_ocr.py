import os

import pytest

from core.ocr import available, parse_typed_codes, read_backup_codes

HERE = os.path.join(os.path.dirname(__file__), "fixtures")


@pytest.mark.skipif(not available(), reason="text reader not installed")
def test_reads_all_ten_fake_codes_in_order():
    expected = open(os.path.join(HERE, "fake_backup_codes.txt")).read().split()
    got = read_backup_codes(open(os.path.join(HERE, "fake_backup_codes.png"), "rb").read())
    assert [c["code"] for c in got] == expected


def test_typed_codes():
    assert parse_typed_codes("PM6f8S stBqJq\nF3XWXL, wczuBY backup 12345") == ["PM6f8S", "stBqJq", "F3XWXL", "wczuBY"]
