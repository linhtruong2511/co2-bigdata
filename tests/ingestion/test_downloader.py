"""Retry giãn cách tăng dần và kiểm tra kích thước/checksum khi tải (không cần mạng/CSDL)."""

from __future__ import annotations

import hashlib
from datetime import date

import pytest

from co2.ingestion.base import RemoteFile, SourceConnector
from co2.ingestion.downloader import download_with_retry, with_retry
from co2.ingestion.errors import (
    AuthenticationError,
    DownloadError,
    TransientDownloadError,
)


class Flaky:
    def __init__(self, fails, exc=TransientDownloadError):
        self.calls = 0
        self.fails = fails
        self.exc = exc

    def __call__(self):
        self.calls += 1
        if self.calls <= self.fails:
            raise self.exc(f"lần {self.calls}")
        return "ok"


def test_succeeds_without_retry():
    sleeps = []
    f = Flaky(0)
    assert with_retry(f, sleep=sleeps.append) == "ok"
    assert f.calls == 1 and sleeps == []


def test_retries_with_increasing_delays_then_succeeds():
    sleeps = []
    f = Flaky(3)
    assert with_retry(f, sleep=sleeps.append) == "ok"
    assert f.calls == 4
    assert sleeps == [1.0, 4.0, 16.0]


def test_gives_up_after_three_retries():
    sleeps = []
    f = Flaky(99)
    with pytest.raises(TransientDownloadError, match="lần 4"):
        with_retry(f, sleep=sleeps.append)
    assert f.calls == 4  # 1 lần đầu + 3 lần retry
    assert sleeps == [1.0, 4.0, 16.0]


@pytest.mark.parametrize("exc", [AuthenticationError, DownloadError, ValueError])
def test_non_transient_errors_are_not_retried(exc):
    sleeps = []
    f = Flaky(99, exc)
    with pytest.raises(exc):
        with_retry(f, sleep=sleeps.append)
    assert f.calls == 1 and sleeps == []


class WriteConnector(SourceConnector):
    """Mỗi lần download ghi nội dung theo kịch bản (để mô phỏng tải cụt)."""

    def __init__(self, contents):
        self.contents = list(contents)
        self.calls = 0

    def search(self, start, end):  # pragma: no cover
        raise NotImplementedError

    def validate(self, path, file=None):  # pragma: no cover
        raise NotImplementedError

    def download(self, file, out_dir):
        data = self.contents[min(self.calls, len(self.contents) - 1)]
        self.calls += 1
        p = out_dir / file.name
        p.write_bytes(data)
        return p


def test_truncated_download_is_retried_by_size(tmp_path):
    good = b"x" * 100
    conn = WriteConnector([b"x" * 40, good])
    f = RemoteFile("a.nc4", date(2026, 1, 1), size_bytes=100)
    sleeps = []
    p = download_with_retry(conn, f, tmp_path, sleep=sleeps.append)
    assert p.read_bytes() == good and conn.calls == 2 and sleeps == [1.0]


def test_checksum_mismatch_is_retried_and_bad_file_removed(tmp_path):
    good = b"hello"
    conn = WriteConnector([b"hellO", good])
    f = RemoteFile("a.nc4", date(2026, 1, 1), checksum=hashlib.sha256(good).hexdigest())
    p = download_with_retry(conn, f, tmp_path, sleep=lambda s: None)
    assert p.read_bytes() == good and conn.calls == 2


def test_persistent_corruption_raises_and_leaves_no_file(tmp_path):
    conn = WriteConnector([b"bad"])
    f = RemoteFile("a.nc4", date(2026, 1, 1), size_bytes=100)
    with pytest.raises(TransientDownloadError):
        download_with_retry(conn, f, tmp_path, sleep=lambda s: None)
    assert conn.calls == 4
    assert list(tmp_path.iterdir()) == []


def test_no_size_or_checksum_means_no_check(tmp_path):
    conn = WriteConnector([b"anything"])
    f = RemoteFile("a.nc4", date(2026, 1, 1))
    assert download_with_retry(conn, f, tmp_path).read_bytes() == b"anything"
    assert conn.calls == 1


def test_size_tolerance_accepts_rounded_published_size_but_not_truncation(tmp_path):
    # Nguồn công bố kích thước làm tròn (ACOS: MB thập phân ~6 chữ số): lệch vài byte vẫn nhận
    f = RemoteFile("a.nc4", date(2026, 1, 1), size_bytes=1000, size_tolerance=16)
    assert download_with_retry(WriteConnector([b"x" * 1010]), f, tmp_path).stat().st_size == 1010
    conn = WriteConnector([b"x" * 900])  # cụt hàng trăm byte: vẫn bị bắt
    with pytest.raises(TransientDownloadError):
        download_with_retry(conn, f, tmp_path, sleep=lambda s: None)
    assert conn.calls == 4
