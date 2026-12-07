"""Test cây phân vùng sounding (U2.5) trên thư mục cục bộ có Parquet thật (không cần S3/Docker)."""

from __future__ import annotations

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from co2.api import partitions as part_mod
from co2.api.partitions import PartitionError, PartitionStore

pytestmark = pytest.mark.anyio

URL = "/api/v1/admin/partitions"


def write(root, source, year, month, day, rows):
    d = root / "processed/soundings" / f"source={source}/year={year:04d}/month={month:02d}"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"part-{year:04d}{month:02d}{day:02d}.parquet"
    pq.write_table(pa.table({"xco2": [400.0 + i for i in range(rows)]}), f)
    return f


@pytest.fixture
def lake_root(tmp_path):
    write(tmp_path, "oco2", 2026, 8, 31, 3)
    write(tmp_path, "oco2", 2026, 9, 1, 5)
    write(tmp_path, "oco2", 2026, 9, 3, 7)
    write(tmp_path, "oco2", 2025, 12, 31, 2)
    write(tmp_path, "gosat2", 2026, 9, 2, 4)
    # rác không đúng bố cục: phải bị bỏ qua
    (tmp_path / "processed/soundings/README.txt").write_text("x")
    (tmp_path / "processed/soundings/source=oco2/year=2026/month=09/part-bad.parquet").write_bytes(
        b""
    )
    return tmp_path


@pytest.fixture
async def client(make_client, dead_engine, lake_root):
    store = PartitionStore(root=lake_root)
    async with make_client(engine=dead_engine, partition_store=store) as c:
        c.store = store
        yield c


async def test_tree_groups_source_year_month_file(client):
    body = (await client.get(URL)).json()
    assert [s["source"] for s in body["sources"]] == ["gosat2", "oco2"]
    oco2 = body["sources"][1]
    assert [y["year"] for y in oco2["years"]] == [2025, 2026]
    y26 = oco2["years"][1]
    assert [m["month"] for m in y26["months"]] == [8, 9]
    sep = y26["months"][1]
    assert [(f["name"], f["day"], f["n_soundings"]) for f in sep["files"]] == [
        ("part-20260901.parquet", "2026-09-01", 5),
        ("part-20260903.parquet", "2026-09-03", 7),
    ]
    assert sep["n_files"] == 2 and sep["n_soundings"] == 12 and sep["n_unreadable"] == 0
    assert sep["size_bytes"] == sum(f["size_bytes"] for f in sep["files"]) > 0


async def test_totals_roll_up(client):
    body = (await client.get(URL)).json()
    oco2 = next(s for s in body["sources"] if s["source"] == "oco2")
    assert oco2["n_files"] == 4 and oco2["n_soundings"] == 3 + 5 + 7 + 2
    y26 = next(y for y in oco2["years"] if y["year"] == 2026)
    assert y26["n_files"] == 3 and y26["n_soundings"] == 15


async def test_source_filter(client):
    body = (await client.get(URL, params={"source": "gosat2"})).json()
    assert [s["source"] for s in body["sources"]] == ["gosat2"]
    assert (await client.get(URL, params={"source": "../x"})).status_code == 422
    assert (await client.get(URL, params={"source": "nope"})).json() == {"sources": []}


async def test_empty_lake_is_empty_list(make_client, dead_engine, tmp_path):
    async with make_client(engine=dead_engine, partition_store=PartitionStore(root=tmp_path)) as c:
        assert (await c.get(URL)).json() == {"sources": []}


async def test_corrupt_footer_is_reported_per_file_not_fatal(client, lake_root):
    bad = write(lake_root, "oco2", 2026, 10, 1, 1)
    bad.write_bytes(b"not parquet at all")
    body = (await client.get(URL)).json()
    oct_ = next(m for y in body["sources"][1]["years"] for m in y["months"] if m["month"] == 10)
    f = oct_["files"][0]
    assert f["n_soundings"] is None and "footer" in f["error"]
    assert oct_["n_unreadable"] == 1 and oct_["n_soundings"] == 0


async def test_footer_cache_skips_unchanged_and_rereads_overwritten(client, lake_root, monkeypatch):
    calls = []
    real = pq.ParquetFile
    monkeypatch.setattr(part_mod.pq, "ParquetFile", lambda f: calls.append(1) or real(f))
    await client.get(URL)
    first = len(calls)
    assert first == 5
    await client.get(URL)
    assert len(calls) == first  # không đọc lại footer tệp không đổi
    write(lake_root, "oco2", 2026, 9, 1, 11)  # ghi đè: kích thước đổi
    body = (await client.get(URL)).json()
    assert len(calls) == first + 1
    f = next(
        f
        for m in body["sources"][1]["years"][1]["months"]
        for f in m["files"]
        if f["day"] == "2026-09-01"
    )
    assert f["n_soundings"] == 11


async def test_new_file_shows_immediately(client, lake_root):
    await client.get(URL)
    write(lake_root, "oco2", 2026, 9, 4, 6)
    body = (await client.get(URL)).json()
    sep = body["sources"][1]["years"][1]["months"][1]
    assert sep["n_files"] == 3


async def test_storage_failure_is_503_without_details(
    make_client, dead_engine, lake_root, monkeypatch
):
    store = PartitionStore(root=lake_root)

    def boom(self, source):
        raise RuntimeError("secret-key-123 at http://internal:9000")

    monkeypatch.setattr(PartitionStore, "_list", boom)
    async with make_client(engine=dead_engine, partition_store=store) as c:
        r = await c.get(URL)
    assert r.status_code == 503
    assert "secret" not in r.text and "internal" not in r.text


def test_error_class_is_runtime_error():
    assert issubclass(PartitionError, RuntimeError)


async def test_requires_login(make_client, dead_engine, lake_root):
    async with make_client(
        engine=dead_engine, partition_store=PartitionStore(root=lake_root), authenticated=False
    ) as c:
        assert (await c.get(URL)).status_code == 401
