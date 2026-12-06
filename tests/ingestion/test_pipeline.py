"""Pipeline thu nhận tăng dần/backfill: connector giả + Postgres tạm + S3 thật.

Cần `docker compose up -d` trong deploy/. Mỗi test dùng `version` ngẫu nhiên (object nằm dưới
`raw/oco2/<version>/`, được xóa sau test).
"""

from __future__ import annotations

import uuid
from datetime import date

import pytest

from co2 import domain
from co2.ingestion import (
    AuthenticationError,
    DownloadError,
    NoWatermarkError,
    RemoteFile,
    SourceConnector,
    TransientDownloadError,
    run_ingest,
    validate_lite,
)
from co2.ingestion.pipeline import get_watermark
from co2.storage import get_filesystem, list_raw_files

# --- pipeline trên hạ tầng thật ------------------------------------------------------------


class FakeConnector(SourceConnector):
    """Nguồn giả: ``days`` là các ngày có tệp; ``plan[name]`` kịch bản lỗi khi tải."""

    def __init__(self, tmp_path, make_lite_file, days, *, plan=None, search_error=None):
        self.make = make_lite_file
        self.src = tmp_path / "remote"
        self.days = list(days)
        self.plan = plan or {}
        self.search_error = search_error
        self.downloads: list[str] = []
        self.searches: list[tuple[date, date]] = []
        self.bad: set[str] = set()  # tên tệp trả nội dung hỏng

    @staticmethod
    def name(day: date) -> str:
        return f"oco2_LtCO2_{day:%y%m%d}_B11300Ar_260529211516s.nc4"

    def search(self, start, end):
        self.searches.append((start, end))
        if self.search_error:
            raise self.search_error
        return [RemoteFile(self.name(d), d, ref=d) for d in sorted(self.days) if start <= d <= end]

    def download(self, file, out_dir):
        self.downloads.append(file.name)
        action = self.plan.get(file.name)
        if isinstance(action, list):
            action = action.pop(0) if action else None
        if isinstance(action, Exception):
            raise action
        p = out_dir / file.name
        if file.name in self.bad:
            p.write_bytes(b"khong phai hdf5")
        else:
            self.make(p, day=file.ref)
        return p

    def validate(self, path, file=None):
        return validate_lite(path)


@pytest.fixture
def version():
    v = f"vtest{uuid.uuid4().hex[:8]}"
    yield v
    fs = get_filesystem()
    fs.invalidate_cache()
    if fs.exists(f"raw/oco2/{v}"):
        fs.rm(f"raw/oco2/{v}", recursive=True)


@pytest.fixture
def run(migrated, version, tmp_path):
    def _run(connector, **kw):
        kw.setdefault("sleep", lambda s: None)
        kw.setdefault("today", date(2026, 1, 10))
        kw.setdefault("tmp_root", tmp_path)
        return run_ingest(connector=connector, version=version, engine=migrated, **kw)

    return _run


@pytest.fixture
def mk(tmp_path, make_lite_file):
    return lambda days, **kw: FakeConnector(tmp_path, make_lite_file, days, **kw)


def _leftovers(tmp_path):
    return [p for p in tmp_path.glob("co2_ingest_*")]


D = date
pytestmark = pytest.mark.integration


def test_backfill_registers_all_and_rerun_downloads_nothing(run, mk, tmp_path, migrated, version):
    c = mk([D(2026, 1, 1), D(2026, 1, 2), D(2026, 1, 3)])
    s = run(c, start=D(2026, 1, 1), end=D(2026, 1, 3))
    assert (s.mode, s.found, s.skipped, s.registered) == ("backfill", 3, 0, 3)
    assert s.exit_code == 0 and not s.failed and not s.rejected
    assert len(list_raw_files(version=version, status="REGISTERED", engine=migrated)) == 3
    assert not _leftovers(tmp_path)  # thư mục tạm đã dọn

    c.downloads.clear()
    s2 = run(c, start=D(2026, 1, 1), end=D(2026, 1, 3))
    assert (s2.found, s2.skipped, s2.registered) == (3, 3, 0)
    assert c.downloads == []  # idempotent: không tải lại
    assert len(list_raw_files(version=version, engine=migrated)) == 3


def test_incremental_starts_from_watermark_with_lookback(run, mk, migrated, version):
    c = mk([D(2026, 1, d) for d in range(1, 9)])
    run(c, start=D(2026, 1, 1), end=D(2026, 1, 5))
    wm = get_watermark(
        source=domain.OCO2_SOURCE, product=domain.OCO2_SHORT_NAME, version=version, engine=migrated
    )
    assert wm.date() == D(2026, 1, 5)

    c.searches.clear()
    c.downloads.clear()
    s = run(c, lookback_days=2, today=D(2026, 1, 8))
    assert (s.mode, s.start, s.end) == ("incremental", D(2026, 1, 3), D(2026, 1, 8))
    # 3,4,5 đã có → bỏ qua; 6,7,8 là mới
    assert (s.found, s.skipped, s.registered) == (6, 3, 3)
    assert sorted(c.downloads) == [c.name(D(2026, 1, d)) for d in (6, 7, 8)]


def test_incremental_picks_up_late_arriving_older_day(run, mk, migrated, version):
    c = mk([D(2026, 1, 1), D(2026, 1, 3)])
    run(c, start=D(2026, 1, 1), end=D(2026, 1, 3))
    c.days.append(D(2026, 1, 2))  # NASA đăng ngày 2 muộn, sau ngày 3
    s = run(c, lookback_days=3, today=D(2026, 1, 4))
    assert s.registered == 1 and c.downloads[-1] == c.name(D(2026, 1, 2))


def test_incremental_without_catalog_requires_start(run, mk):
    c = mk([D(2026, 1, 1)])
    with pytest.raises(NoWatermarkError):
        run(c)
    assert c.searches == []  # chưa chạm tới mạng


def test_watermark_ignores_rejected_rows(run, mk, migrated, version):
    c = mk([D(2026, 1, 1), D(2026, 1, 2)])
    c.bad.add(c.name(D(2026, 1, 2)))
    run(c, start=D(2026, 1, 1), end=D(2026, 1, 2))
    wm = get_watermark(
        source=domain.OCO2_SOURCE, product=domain.OCO2_SHORT_NAME, version=version, engine=migrated
    )
    assert wm.date() == D(2026, 1, 1)  # tệp REJECTED không đẩy watermark


def test_dry_run_lists_but_downloads_and_registers_nothing(run, mk, migrated, version):
    c = mk([D(2026, 1, 1), D(2026, 1, 2)])
    s = run(c, start=D(2026, 1, 1), end=D(2026, 1, 2), dry_run=True)
    assert s.pending == [c.name(D(2026, 1, 1)), c.name(D(2026, 1, 2))]
    assert c.downloads == [] and list_raw_files(version=version, engine=migrated) == []
    assert "dry-run" in s.format()


def test_corrupt_file_is_rejected_and_does_not_block_others(run, mk, migrated, version):
    c = mk([D(2026, 1, 1), D(2026, 1, 2), D(2026, 1, 3)])
    c.bad.add(c.name(D(2026, 1, 2)))
    s = run(c, start=D(2026, 1, 1), end=D(2026, 1, 3))
    assert s.registered == 2 and len(s.rejected) == 1 and s.exit_code == 1
    assert s.rejected[0][0] == c.name(D(2026, 1, 2)) and s.rejected[0][1]
    st = {r.file_name: r.status for r in list_raw_files(version=version, engine=migrated)}
    assert list(st.values()).count("REJECTED") == 1


def test_rejected_is_skipped_unless_retry_rejected(run, mk, migrated, version):
    c = mk([D(2026, 1, 1)])
    c.bad.add(c.name(D(2026, 1, 1)))
    run(c, start=D(2026, 1, 1), end=D(2026, 1, 1))

    c.downloads.clear()
    s = run(c, start=D(2026, 1, 1), end=D(2026, 1, 1))
    assert s.skipped == 1 and c.downloads == [] and s.exit_code == 0

    c.bad.clear()  # nguồn đã sửa tệp
    s = run(c, start=D(2026, 1, 1), end=D(2026, 1, 1), retry_rejected=True)
    assert s.registered == 1 and len(c.downloads) == 1
    (rec,) = list_raw_files(version=version, engine=migrated)
    assert rec.status == "REGISTERED"


def test_transient_failure_is_retried_with_increasing_delays(run, mk):
    name = FakeConnector.name(D(2026, 1, 1))
    c = mk([D(2026, 1, 1)], plan={name: [TransientDownloadError("rớt mạng")] * 2})
    sleeps = []
    s = run(c, start=D(2026, 1, 1), end=D(2026, 1, 1), sleep=sleeps.append)
    assert s.registered == 1 and not s.failed
    assert c.downloads == [name] * 3 and sleeps == [1.0, 4.0]


def test_exhausted_retries_fail_one_file_and_continue(run, mk, migrated, version):
    bad = FakeConnector.name(D(2026, 1, 2))
    c = mk(
        [D(2026, 1, 1), D(2026, 1, 2), D(2026, 1, 3)],
        plan={bad: [TransientDownloadError("rớt mạng")] * 10},
    )
    sleeps = []
    s = run(c, start=D(2026, 1, 1), end=D(2026, 1, 3), sleep=sleeps.append)
    assert s.registered == 2 and [n for n, _ in s.failed] == [bad] and s.exit_code == 1
    assert c.downloads.count(bad) == 4 and sleeps == [1.0, 4.0, 16.0]
    assert len(list_raw_files(version=version, engine=migrated)) == 2  # tệp lỗi không có dòng

    # lần sau tải lại đúng tệp lỗi (không bị coi là đã có)
    c.plan.clear()
    s = run(c, start=D(2026, 1, 1), end=D(2026, 1, 3))
    assert (s.skipped, s.registered) == (2, 1)


def test_permanent_error_is_not_retried(run, mk):
    name = FakeConnector.name(D(2026, 1, 1))
    c = mk([D(2026, 1, 1), D(2026, 1, 2)], plan={name: DownloadError("404")})
    sleeps = []
    s = run(c, start=D(2026, 1, 1), end=D(2026, 1, 2), sleep=sleeps.append)
    assert c.downloads.count(name) == 1 and sleeps == []
    assert s.registered == 1 and len(s.failed) == 1


def test_auth_error_during_download_stops_whole_run_without_retry(run, mk, tmp_path):
    first = FakeConnector.name(D(2026, 1, 2))
    c = mk([D(2026, 1, 1), D(2026, 1, 2), D(2026, 1, 3)], plan={first: AuthenticationError("401")})
    sleeps = []
    s = run(c, start=D(2026, 1, 1), end=D(2026, 1, 3), sleep=sleeps.append)
    assert s.auth_error == "401" and s.exit_code == 2
    assert c.downloads == [FakeConnector.name(D(2026, 1, 1)), first]  # tệp 3 không được thử
    assert sleeps == [] and s.registered == 1
    assert not _leftovers(tmp_path)


def test_auth_error_at_search_stops_before_anything(run, mk):
    c = mk([D(2026, 1, 1)], search_error=AuthenticationError("sai mật khẩu"))
    s = run(c, start=D(2026, 1, 1), end=D(2026, 1, 1))
    assert s.auth_error == "sai mật khẩu" and s.exit_code == 2 and c.downloads == []
    assert "XÁC THỰC" in s.format()


def test_name_not_matching_content_day_is_rejected_not_crash(run, mk, make_lite_file, migrated):
    class Mismatch(FakeConnector):
        def download(self, file, out_dir):
            self.downloads.append(file.name)
            p = out_dir / file.name
            self.make(p, day=D(2026, 3, 3))  # nội dung của ngày khác
            return p

    c = mk([D(2026, 1, 1)])
    c.__class__ = Mismatch
    s = run(c, start=D(2026, 1, 1), end=D(2026, 1, 1))
    assert len(s.rejected) == 1 and s.registered == 0


def test_published_checksum_mismatch_is_rejected_after_retries(run, mk):
    class Published(FakeConnector):
        def search(self, start, end):
            return [
                RemoteFile(f.name, f.day, f.ref, checksum="0" * 64)
                for f in super().search(start, end)
            ]

    c = mk([D(2026, 1, 1)])
    c.__class__ = Published
    s = run(c, start=D(2026, 1, 1), end=D(2026, 1, 1))
    assert len(s.failed) == 1 and c.downloads.count(c.name(D(2026, 1, 1))) == 4


def test_transient_search_error_is_retried(run, mk):
    c = mk([D(2026, 1, 1)])
    calls = {"n": 0}
    real = c.search

    def flaky(start, end):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise TransientDownloadError("CMR 503")
        return real(start, end)

    c.search = flaky
    sleeps = []
    s = run(c, start=D(2026, 1, 1), end=D(2026, 1, 1), sleep=sleeps.append)
    assert s.registered == 1 and sleeps == [1.0, 4.0]


def test_permanent_search_error_propagates_without_retry(run, mk):
    c = mk([D(2026, 1, 1)], search_error=DownloadError("400"))
    sleeps = []
    with pytest.raises(DownloadError):
        run(c, start=D(2026, 1, 1), end=D(2026, 1, 1), sleep=sleeps.append)
    assert sleeps == []
