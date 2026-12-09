"""M1 cho nguồn ngoài OCO-2: ACOS GOSAT và OCO-3 (cùng định dạng Lite, Earthdata).

Phần đầu không cần hạ tầng (connector với ``earthaccess`` giả). Phần sau chạy trên Postgres + S3 thật
(đánh dấu ``integration``): mỗi test dùng ``version`` ngẫu nhiên nên object nằm dưới
``raw/<nguồn>/<version>/`` riêng và được xóa sau test.
"""

from __future__ import annotations

import uuid
from datetime import date

import pytest

from co2 import domain
from co2.ingestion import ingest_local_file, run_ingest
from co2.ingestion.base import RemoteFile, SourceConnector
from co2.ingestion.connectors import EarthdataConnector, make_connector
from co2.ingestion.pipeline import get_watermark
from co2.ingestion.validator import validate_lite
from co2.storage import get_filesystem, list_raw_files

pytest.importorskip("earthaccess")
from tests.ingestion.test_earthdata_connector import FakeEA, FakeGranule

BASE = "https://data.gesdisc.earthdata.nasa.gov/data"


@pytest.fixture(autouse=True)
def creds(monkeypatch):
    monkeypatch.setenv("EARTHDATA_USERNAME", "u")
    monkeypatch.setenv("EARTHDATA_PASSWORD", "p")
    monkeypatch.delenv("EARTHDATA_TOKEN", raising=False)


def oco3(day: str) -> str:
    return f"oco3_LtCO2_{day}_B11100Ar_221019213056s.nc4"


def acos(day: str) -> str:
    return f"acos_LtCO2_{day}_v11000_230125081212s.nc4"


# -- connector theo nguồn (không cần hạ tầng) -----------------------------------------------


@pytest.mark.parametrize("source", ["oco2", "oco3", "acos"])
def test_connector_searches_with_the_concept_id_of_its_source(source):
    ea = FakeEA()
    EarthdataConnector(source=source, client=ea).search(date(2026, 9, 1), date(2026, 9, 3))
    assert ea.search_kwargs["concept_id"] == domain.SOURCES[source].concept_id


def test_concept_id_can_still_be_overridden():
    ea = FakeEA()
    EarthdataConnector(source="oco3", concept_id="C9", client=ea).search(
        date(2026, 9, 1), date(2026, 9, 1)
    )
    assert ea.search_kwargs["concept_id"] == "C9"


def test_search_derives_day_from_each_sources_own_file_name():
    gs = [FakeGranule(oco3("260903")), FakeGranule(oco3("260901"))]
    out = EarthdataConnector(source="oco3", client=FakeEA(gs)).search(
        date(2026, 9, 1), date(2026, 9, 3)
    )
    assert [(f.day, f.name) for f in out] == [
        (date(2026, 9, 1), oco3("260901")),
        (date(2026, 9, 3), oco3("260903")),
    ]
    gs = [FakeGranule(acos("260902"))]
    out = EarthdataConnector(source="acos", client=FakeEA(gs)).search(
        date(2026, 9, 1), date(2026, 9, 3)
    )
    assert [f.day for f in out] == [date(2026, 9, 2)]


def test_search_skips_granules_of_another_source():
    """Tệp OCO-2 lọt vào kết quả của collection OCO-3 thì bị bỏ qua, không được tính là OCO-3."""
    gs = [
        FakeGranule("oco2_LtCO2_260901_B11300Ar_260529211516s.nc4"),
        FakeGranule(oco3("260902")),
    ]
    out = EarthdataConnector(source="oco3", client=FakeEA(gs)).search(
        date(2026, 9, 1), date(2026, 9, 3)
    )
    assert [f.name for f in out] == [oco3("260902")]


def test_connector_rejects_non_earthdata_source():
    for source in ("gosat2", "era5"):
        with pytest.raises(ValueError, match="không tải qua Earthdata"):
            EarthdataConnector(source=source)


def test_make_connector_picks_class_and_source():
    for source in ("oco2", "oco3", "acos"):
        c = make_connector(source, client=FakeEA())
        assert isinstance(c, EarthdataConnector) and c.source == source
    with pytest.raises(ValueError, match="nguồn không hỗ trợ"):
        make_connector("khac")


# -- run_ingest(source=...) trên hạ tầng thật -----------------------------------------------

integration = pytest.mark.integration


class FakeLiteConnector(SourceConnector):
    """Nguồn giả cho ``source``: tên tệp theo mẫu của nguồn, nội dung là tệp Lite giả."""

    def __init__(self, source, tmp_path, make_lite_file, days):
        self.source, self.tmp, self.make, self.days = source, tmp_path, make_lite_file, list(days)
        self.downloads: list[str] = []

    def name(self, day: date) -> str:
        return {"oco3": oco3, "acos": acos}[self.source](f"{day:%y%m%d}")

    def search(self, start, end):
        return [RemoteFile(self.name(d), d, ref=d) for d in sorted(self.days) if start <= d <= end]

    def download(self, file, out_dir):
        self.downloads.append(file.name)
        p = out_dir / file.name
        self.make(p, day=file.ref)
        return p

    def validate(self, path, file=None):
        return validate_lite(path)


@pytest.fixture
def cleanup():
    """Xóa object RAW của các nguồn mới sau test (``raw/<nguồn>/<version>/``)."""
    made: list[str] = []
    yield made
    fs = get_filesystem()
    fs.invalidate_cache()
    for prefix in made:
        if fs.exists(prefix):
            fs.rm(prefix, recursive=True)


@pytest.fixture
def ver(cleanup):
    v = f"vtest{uuid.uuid4().hex[:8]}"
    cleanup.extend(f"raw/{s}/{v}" for s in domain.SOUNDING_SOURCES)  # v đã có tiền tố "v"
    return v


@integration
@pytest.mark.parametrize("source", ["oco3", "acos"])
def test_run_ingest_registers_under_the_source_and_is_idempotent(
    source, ver, migrated, tmp_path, make_lite_file
):
    days = [date(2026, 1, 1), date(2026, 1, 2)]
    conn = FakeLiteConnector(source, tmp_path, make_lite_file, days)
    kw = {"source": source, "version": ver, "engine": migrated, "connector": conn,
          "tmp_root": tmp_path, "sleep": lambda s: None, "today": date(2026, 1, 10)}  # fmt: skip
    s = run_ingest(start=date(2026, 1, 1), **kw)
    assert (s.source, s.mode, s.found, s.registered) == (source, "backfill", 2, 2)
    assert f"[{source} backfill]" in s.format()

    rows = list_raw_files(source=source, engine=migrated)
    spec = domain.SOURCES[source]
    assert {(r.source, r.product, r.version, r.status) for r in rows} == {
        (source, spec.product, ver, "REGISTERED")
    }
    assert {r.object_key for r in rows} == {
        f"raw/{source}/{ver}/2026/01/0{d}/{conn.name(date(2026, 1, d))}" for d in (1, 2)
    }
    assert get_filesystem().exists(rows[0].object_key)

    again = run_ingest(start=date(2026, 1, 1), **kw)  # chạy lại: không tải gì, không trùng dòng
    assert (again.skipped, again.registered, len(conn.downloads)) == (2, 0, 2)
    assert len(list_raw_files(source=source, engine=migrated)) == 2


@integration
def test_watermark_is_kept_separately_per_source(ver, migrated, tmp_path, make_lite_file):
    """Tệp OCO-3 không được kéo watermark của ACOS (và ngược lại): mỗi nguồn một mốc."""
    for source, day in (("oco3", date(2026, 1, 5)), ("acos", date(2026, 1, 2))):
        conn = FakeLiteConnector(source, tmp_path, make_lite_file, [day])
        run_ingest(source=source, version=ver, engine=migrated, connector=conn, tmp_root=tmp_path,
                   start=day, today=date(2026, 1, 10))  # fmt: skip
    spec = domain.SOURCES
    wm = {
        s: get_watermark(source=s, product=spec[s].product, version=ver, engine=migrated)
        for s in ("oco3", "acos", "oco2")
    }
    assert wm["oco3"].date() == date(2026, 1, 5) and wm["acos"].date() == date(2026, 1, 2)
    assert wm["oco2"] is None

    conn = FakeLiteConnector("acos", tmp_path, make_lite_file, [date(2026, 1, 2), date(2026, 1, 3)])
    s = run_ingest(source="acos", version=ver, engine=migrated, connector=conn, tmp_root=tmp_path,
                   lookback_days=0, today=date(2026, 1, 10))  # fmt: skip
    assert (s.mode, s.start) == ("incremental", date(2026, 1, 2))  # mốc ACOS, không phải 01-05


@integration
@pytest.mark.parametrize(("source", "name_fn"), [("oco3", oco3), ("acos", acos)])
def test_ingest_local_file_autodetects_new_sources(
    source, name_fn, tmp_path, make_lite_file, migrated, ver
):
    p = make_lite_file(tmp_path / name_fn("260101"), day=date(2026, 1, 1))
    r = ingest_local_file(p, version=ver, engine=migrated)
    assert r.status == "REGISTERED" and r.object_key.startswith(f"raw/{source}/")
    rec = list_raw_files(source=source, engine=migrated)[0]
    assert rec.product == domain.SOURCES[source].product


@integration
def test_ingest_local_file_uses_spec_version_when_name_has_none(
    tmp_path, make_lite_file, migrated, cleanup
):
    cleanup.append(f"raw/oco3/v{domain.OCO3_VERSION}/2026")
    p = make_lite_file(tmp_path / oco3("260101"), day=date(2026, 1, 1))
    r = ingest_local_file(p, engine=migrated)
    try:
        assert r.object_key == f"raw/oco3/v{domain.OCO3_VERSION}/2026/01/01/{oco3('260101')}"
    finally:
        get_filesystem().rm(r.object_key)


@integration
def test_local_dir_scan_separates_oco2_oco3_and_acos_by_name(tmp_path, make_lite_file):
    from co2.ingestion.local import scan_local_files

    make_lite_file(tmp_path / "a" / oco3("260101"), day=date(2026, 1, 1))
    make_lite_file(tmp_path / "a" / acos("260102"), day=date(2026, 1, 2))
    make_lite_file(
        tmp_path / "b" / "oco2_LtCO2_260103_B11300Ar_260529211516s.nc4", day=date(2026, 1, 3)
    )
    by_source = {
        s: [c.path.name for c in scan_local_files(tmp_path, source=s).candidates]
        for s in ("oco2", "oco3", "acos")
    }
    assert by_source == {
        "oco2": ["oco2_LtCO2_260103_B11300Ar_260529211516s.nc4"],
        "oco3": [oco3("260101")],
        "acos": [acos("260102")],
    }
    everything = scan_local_files(tmp_path, source="all")
    assert {c.source for c in everything.candidates} == {"oco2", "oco3", "acos"}
    assert everything.ignored == []
