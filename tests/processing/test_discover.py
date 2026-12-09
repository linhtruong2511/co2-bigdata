"""`discover`: chọn tệp RAW từ danh mục ``raw_files`` (Postgres tạm), theo ngày trong tên tệp."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from co2 import domain
from co2.processing.discover import RawTask, discover
from co2.storage import register_raw_file

pytestmark = pytest.mark.integration

PRODUCT = domain.OCO2_SHORT_NAME


def name(day: date, stamp: str = "260529211516") -> str:
    return f"oco2_LtCO2_{day:%y%m%d}_B11300Ar_{stamp}s.nc4"


@pytest.fixture
def reg(migrated):
    """``reg(day, stamp=..., status=..., start=...)`` đăng ký một dòng raw_files."""

    def _reg(day, *, stamp="260529211516", status="REGISTERED", start=None, version="vt"):
        t0 = start or datetime(day.year, day.month, day.day, 1, tzinfo=UTC)
        fields = {}
        if status == "REGISTERED":
            fields = {"time_start": t0, "time_end": t0 + timedelta(minutes=30)}
        return register_raw_file(
            source=domain.OCO2_SOURCE,
            product=PRODUCT,
            version=version,
            file_name=name(day, stamp),
            object_key=f"raw/oco2/{version}/{day:%Y/%m/%d}/{name(day, stamp)}",
            size_bytes=10,
            checksum=f"{day.toordinal():064x}",
            status=status,
            reject_reason=None if status == "REGISTERED" else "hỏng",
            engine=migrated,
            **fields,
        )

    return _reg


def _discover(migrated, start, end, **kw):
    return discover(start, end, version=kw.pop("version", "vt"), engine=migrated, **kw)


def test_returns_registered_files_in_range_sorted_by_day(migrated, reg):
    for d in (3, 1, 2, 5):
        reg(date(2026, 1, d))
    tasks = _discover(migrated, date(2026, 1, 1), date(2026, 1, 4))
    assert [t.day for t in tasks] == [date(2026, 1, d) for d in (1, 2, 3)]
    t = tasks[0]
    assert isinstance(t, RawTask) and t.file_name == name(date(2026, 1, 1))
    assert t.object_key == f"raw/oco2/vt/2026/01/01/{t.file_name}" and t.raw_file_id > 0
    assert t.checksum and t.size_bytes == 10


def test_range_is_inclusive_on_both_ends(migrated, reg):
    for d in (1, 2, 3):
        reg(date(2026, 1, d))
    assert len(_discover(migrated, date(2026, 1, 2), date(2026, 1, 2))) == 1
    assert len(_discover(migrated, date(2026, 1, 1), date(2026, 1, 3))) == 3


def test_rejected_files_are_never_selected(migrated, reg):
    reg(date(2026, 1, 1))
    reg(date(2026, 1, 2), status="REJECTED")
    assert [t.day for t in _discover(migrated, date(2026, 1, 1), date(2026, 1, 5))] == [
        date(2026, 1, 1)
    ]


def test_day_comes_from_file_name_not_time_start(migrated, reg):
    # Tệp ngày 01-02 mà sounding đầu tiên lúc 23:59:59 ngày 01-01 (có thật trong dữ liệu NASA)
    early = datetime(2026, 1, 1, 23, 59, 59, tzinfo=UTC)
    reg(date(2026, 1, 2), start=early)
    assert _discover(migrated, date(2026, 1, 1), date(2026, 1, 1)) == []  # không bị xếp vào ngày 1
    assert [t.day for t in _discover(migrated, date(2026, 1, 2), date(2026, 1, 2))] == [
        date(2026, 1, 2)
    ]


def test_reissued_file_same_day_picks_latest_processing_stamp(migrated, reg, caplog):
    reg(date(2026, 1, 1), stamp="260529211516")
    reg(date(2026, 1, 1), stamp="261104201122")  # phát hành lại, mốc xử lý mới hơn
    with caplog.at_level("WARNING"):
        tasks = _discover(migrated, date(2026, 1, 1), date(2026, 1, 1))
    assert [t.file_name for t in tasks] == [name(date(2026, 1, 1), "261104201122")]
    assert "2 tệp" in caplog.text


def test_filters_by_version_and_product(migrated, reg):
    reg(date(2026, 1, 1), version="vt")
    reg(date(2026, 1, 1), version="vother")
    assert len(_discover(migrated, date(2026, 1, 1), date(2026, 1, 1))) == 1
    assert len(_discover(migrated, date(2026, 1, 1), date(2026, 1, 1), version="vother")) == 1
    assert _discover(migrated, date(2026, 1, 1), date(2026, 1, 1), product="OTHER") == []


def test_discover_all_versions_picks_latest_version_for_same_day(migrated, reg):
    d = date(2026, 1, 1)
    reg(d, stamp="240918000000", version="v11.2r")
    reg(d, stamp="260529000000", version="v11.3r")
    tasks = discover(d, d, version=None, engine=migrated)
    assert len(tasks) == 1
    assert tasks[0].version == "v11.3r" and tasks[0].source == domain.OCO2_SOURCE


def test_empty_catalog_and_bad_range(migrated):
    assert _discover(migrated, date(2026, 1, 1), date(2026, 1, 31)) == []
    with pytest.raises(ValueError, match="sau end"):
        _discover(migrated, date(2026, 2, 1), date(2026, 1, 1))


def test_task_is_picklable_for_dask(migrated, reg):
    import pickle

    reg(date(2026, 1, 1))
    (t,) = _discover(migrated, date(2026, 1, 1), date(2026, 1, 1))
    assert pickle.loads(pickle.dumps(t)) == t
