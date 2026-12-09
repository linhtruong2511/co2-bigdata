"""Đồng bộ tăng dần S3 <-> gương (co2.backup.s3mirror) trên filesystem bộ nhớ."""

from __future__ import annotations

import shutil
from collections import namedtuple

import pytest
from tests.backup.conftest import EtagMemoryFS, mirror_bytes, put

from co2.backup import s3mirror
from co2.backup.errors import BackupError
from co2.backup.s3mirror import ObjInfo, human_bytes, local_path


def sync(fs, layout, bucket="raw", *, prune=False, workers=2, progress=None):
    plan = s3mirror.plan_bucket(fs, bucket, layout, prune=prune)
    return plan, s3mirror.execute_plan(fs, plan, layout, workers=workers, progress=progress)


@pytest.fixture
def raw(mem_fs):
    put(mem_fs, "raw", "oco2/v11/2026/01/01/a.nc4", b"aaaa")
    put(mem_fs, "raw", "oco2/v11/2026/01/02/b.nc4", b"bbbbbb")
    put(mem_fs, "raw", "stations/v1/c.csv", b"c")
    return mem_fs


# ---------------------------------------------------------------- list / path
def test_list_bucket_strips_bucket_and_reads_size_etag(raw):
    got = s3mirror.list_bucket(raw, "raw")
    assert set(got) == {
        "oco2/v11/2026/01/01/a.nc4",
        "oco2/v11/2026/01/02/b.nc4",
        "stations/v1/c.csv",
    }
    assert got["stations/v1/c.csv"].size == 1
    assert len(got["stations/v1/c.csv"].etag) == 32  # MD5, đã bỏ dấu nháy


def test_list_bucket_missing_bucket_is_backup_error():
    class Gone:
        def find(self, *a, **k):
            raise FileNotFoundError

    with pytest.raises(BackupError, match="không tồn tại"):
        s3mirror.list_bucket(Gone(), "nope")


@pytest.mark.parametrize("key", ["../x", "a/../b", "/abs", "a//b", "a\\b", "a/./b", ""])
def test_local_path_rejects_escaping_keys(tmp_path, key):
    with pytest.raises(BackupError):
        local_path(tmp_path, key)


def test_local_path_nested_key(tmp_path):
    assert local_path(tmp_path, "a/b/c.nc") == tmp_path / "a" / "b" / "c.nc"


def test_human_bytes():
    assert human_bytes(0) == "0 B"
    assert human_bytes(1536) == "1.5 KB"
    assert human_bytes(5 * 1024**3) == "5.0 GB"


# ---------------------------------------------------------------- đồng bộ tăng dần
def test_first_sync_copies_everything_and_writes_index(raw, layout):
    _plan, res = sync(raw, layout)
    assert (res.listed, res.copied, res.skipped, res.error_count) == (3, 3, 0, 0)
    assert res.bytes_copied == 4 + 6 + 1
    assert mirror_bytes(layout, "raw", "oco2/v11/2026/01/02/b.nc4") == b"bbbbbb"
    idx = s3mirror.read_index(layout.index_file("raw"))
    assert idx["stations/v1/c.csv"].size == 1 and idx["stations/v1/c.csv"].etag


def test_second_sync_copies_nothing(raw, layout):
    sync(raw, layout)
    plan, res = sync(raw, layout)
    assert plan.to_copy == []
    assert (res.copied, res.skipped, res.bytes_copied) == (0, 3, 0)


def test_new_object_is_copied_incrementally(raw, layout):
    sync(raw, layout)
    put(raw, "raw", "oco2/v11/2026/01/03/d.nc4", b"dd")
    plan, res = sync(raw, layout)
    assert plan.to_copy == ["oco2/v11/2026/01/03/d.nc4"]
    assert (res.copied, res.skipped) == (1, 3)


def test_changed_size_is_recopied(raw, layout):
    sync(raw, layout)
    put(raw, "raw", "stations/v1/c.csv", b"cccccc")
    _, res = sync(raw, layout)
    assert res.copied == 1
    assert mirror_bytes(layout, "raw", "stations/v1/c.csv") == b"cccccc"


def test_same_size_but_different_etag_is_recopied(raw, layout):
    sync(raw, layout)
    put(raw, "raw", "oco2/v11/2026/01/01/a.nc4", b"zzzz")  # cùng 4 byte, nội dung khác
    plan, _res = sync(raw, layout)
    assert plan.to_copy == ["oco2/v11/2026/01/01/a.nc4"]
    assert mirror_bytes(layout, "raw", "oco2/v11/2026/01/01/a.nc4") == b"zzzz"


def test_missing_mirror_file_is_recopied(raw, layout):
    sync(raw, layout)
    (layout.mirror("raw") / "stations/v1/c.csv").unlink()
    plan, res = sync(raw, layout)
    assert plan.to_copy == ["stations/v1/c.csv"] and res.copied == 1


def test_truncated_mirror_file_is_recopied(raw, layout):
    sync(raw, layout)
    (layout.mirror("raw") / "oco2/v11/2026/01/02/b.nc4").write_bytes(b"b")
    _, res = sync(raw, layout)
    assert res.copied == 1
    assert mirror_bytes(layout, "raw", "oco2/v11/2026/01/02/b.nc4") == b"bbbbbb"


def test_deleted_at_source_is_kept_without_prune(raw, layout):
    sync(raw, layout)
    raw.rm("/raw/stations/v1/c.csv")
    _plan, res = sync(raw, layout)
    assert res.pruned == 0
    assert (layout.mirror("raw") / "stations/v1/c.csv").exists()
    assert "stations/v1/c.csv" in s3mirror.read_index(layout.index_file("raw"))


def test_prune_removes_file_index_entry_and_empty_dirs(raw, layout):
    sync(raw, layout)
    raw.rm("/raw/stations/v1/c.csv")
    _, res = sync(raw, layout, prune=True)
    assert res.pruned == 1
    assert not (layout.mirror("raw") / "stations").exists()  # thư mục rỗng được dọn
    assert "stations/v1/c.csv" not in s3mirror.read_index(layout.index_file("raw"))


def test_scan_files_matches_os_walk_on_a_deep_tree(tmp_path):
    expected = {}
    for i in range(30):
        p = tmp_path / f"v{i % 3}" / "c" / str(i) / "0" / "1"
        p.mkdir(parents=True, exist_ok=True)
        (p / "chunk").write_bytes(b"x" * i)
        expected[(p / "chunk").relative_to(tmp_path).as_posix()] = i
    (tmp_path / "empty" / "dir").mkdir(parents=True)
    (tmp_path / "top.bin").write_bytes(b"abc")
    expected["top.bin"] = 3
    (tmp_path / "v0" / ("x" + s3mirror.PARTIAL_SUFFIX)).write_bytes(b"tmp")

    for workers in (1, 8):
        assert s3mirror.local_files(tmp_path, workers) == expected
    assert s3mirror.local_files(tmp_path / "absent") == {}
    assert len(s3mirror.scan_files(tmp_path, 4)) == len(expected) + 1  # cả tệp tạm


def test_leftover_partial_files_are_cleaned(raw, layout):
    sync(raw, layout)
    junk = layout.mirror("raw") / "oco2" / ("x.nc4" + s3mirror.PARTIAL_SUFFIX)
    junk.write_bytes(b"do dang")
    sync(raw, layout)
    assert not junk.exists()
    assert "x.nc4" not in "".join(s3mirror.local_files(layout.mirror("raw")))


# ---------------------------------------------------------------- lỗi
class FlakyFS(EtagMemoryFS):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fail_on: set = set()  # key (bucket/key) làm get_file ném OSError
        self.short_on: set = set()  # key làm tệp tải về bị cắt còn 1 byte

    def get_file(self, rpath, lpath, **kwargs):
        key = rpath.lstrip("/")
        if key in self.fail_on:
            raise OSError("mạng đứt")
        super().get_file(rpath, lpath, **kwargs)
        if key in self.short_on:
            with open(lpath, "r+b") as f:
                f.truncate(1)


@pytest.fixture
def flaky(mem_fs):
    fs = FlakyFS(skip_instance_cache=True)
    put(fs, "raw", "a", b"aaaa")
    put(fs, "raw", "b", b"bbbb")
    put(fs, "raw", "c", b"cccc")
    return fs


def test_one_failing_object_does_not_stop_the_rest(flaky, layout):
    flaky.fail_on = {"raw/b"}
    _, res = sync(flaky, layout)
    assert (res.copied, res.error_count) == (2, 1)
    assert "raw" not in "".join(res.error_samples) or "b:" in res.error_samples[0]
    idx = s3mirror.read_index(layout.index_file("raw"))
    assert set(idx) == {"a", "c"}  # object lỗi KHÔNG vào chỉ mục
    assert not (layout.mirror("raw") / "b").exists()

    flaky.fail_on = set()  # lần sau chỉ chép lại object lỗi
    plan, res = sync(flaky, layout)
    assert plan.to_copy == ["b"] and res.copied == 1 and res.error_count == 0


def test_size_mismatch_after_download_is_an_error_and_leaves_no_file(flaky, layout):
    flaky.short_on = {"raw/a"}
    _, res = sync(flaky, layout)
    assert res.error_count == 1 and "tải về 1 byte" in res.error_samples[0]
    assert not (layout.mirror("raw") / "a").exists()
    assert not list(layout.mirror("raw").glob("*" + s3mirror.PARTIAL_SUFFIX))


def test_interrupted_run_keeps_progress_in_index(flaky, layout):
    calls = []
    real = FlakyFS.get_file

    def get_file(self, rpath, lpath, **kw):
        calls.append(rpath)
        if len(calls) == 3:
            raise KeyboardInterrupt
        return real(self, rpath, lpath, **kw)

    FlakyFS.get_file = get_file
    try:
        with pytest.raises(KeyboardInterrupt):
            sync(flaky, layout, workers=1)
    finally:
        FlakyFS.get_file = real
    idx = s3mirror.read_index(layout.index_file("raw"))
    assert set(idx) == {"a", "b"}  # hai object chép xong trước khi bị ngắt đã được ghi nhận
    plan, res = sync(flaky, layout)
    assert plan.to_copy == ["c"] and res.copied == 1


def test_progress_callback_reports_bytes(raw, layout):
    seen = []
    sync(raw, layout, progress=seen.append)
    assert sorted(seen) == [1, 4, 6]


def test_check_free_space(monkeypatch, tmp_path):
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(100, 90, 10))
    s3mirror.check_free_space(tmp_path / "d", 5)  # 5 × 1,1 <= 10
    with pytest.raises(BackupError, match="Không đủ dung lượng"):
        s3mirror.check_free_space(tmp_path / "d", 10)


# ---------------------------------------------------------------- verify
def test_verify_clean_mirror_is_ok_and_up_to_date(raw, layout):
    sync(raw, layout)
    r = s3mirror.verify_bucket(raw, "raw", layout)
    assert r["ok"] and r["up_to_date"]
    assert (r["lost"], r["corrupt"], r["objects_in_index"]) == (0, 0, 3)


def test_verify_detects_lost_and_truncated_files(raw, layout):
    sync(raw, layout)
    (layout.mirror("raw") / "stations/v1/c.csv").unlink()
    (layout.mirror("raw") / "oco2/v11/2026/01/02/b.nc4").write_bytes(b"b")
    r = s3mirror.verify_bucket(raw, "raw", layout)
    assert not r["ok"]
    assert r["lost"] == 1 and r["samples"]["lost"] == ["stations/v1/c.csv"]
    assert r["corrupt"] == 1 and r["samples"]["corrupt"] == ["oco2/v11/2026/01/02/b.nc4"]


def test_verify_deep_catches_same_size_bit_rot(raw, layout):
    sync(raw, layout)
    p = layout.mirror("raw") / "oco2/v11/2026/01/01/a.nc4"
    p.write_bytes(b"xxxx")  # cùng 4 byte
    assert s3mirror.verify_bucket(raw, "raw", layout)["ok"]  # kiểm nhanh (size) không thấy
    deep = s3mirror.verify_bucket(raw, "raw", layout, deep=True)
    assert not deep["ok"] and deep["corrupt"] == 1 and deep["deep_checked"] == 3


def test_verify_reports_source_changes_without_failing(raw, layout):
    sync(raw, layout)
    put(raw, "raw", "new.nc", b"n")  # mới
    put(raw, "raw", "stations/v1/c.csv", b"CCC")  # sửa
    raw.rm("/raw/oco2/v11/2026/01/01/a.nc4")  # xóa ở nguồn
    r = s3mirror.verify_bucket(raw, "raw", layout)
    assert r["ok"] and not r["up_to_date"]
    assert (r["not_backed_up"], r["changed"], r["deleted_at_source"]) == (1, 1, 1)


# ---------------------------------------------------------------- khôi phục
def test_restore_puts_back_only_missing_objects_by_default(raw, layout):
    sync(raw, layout)
    raw.rm("/raw/stations/v1/c.csv")  # mất
    put(raw, "raw", "oco2/v11/2026/01/02/b.nc4", b"NEWER-VERSION")  # khác size: có thể mới hơn
    r = s3mirror.restore_bucket(raw, "raw", layout)
    assert (r["copied"], r["kept_different"], r["errors"]) == (1, 1, 0)
    assert raw.cat_file("/raw/stations/v1/c.csv") == b"c"
    assert raw.cat_file("/raw/oco2/v11/2026/01/02/b.nc4") == b"NEWER-VERSION"  # không bị ghi đè


def test_restore_overwrite_replaces_different_size(raw, layout):
    sync(raw, layout)
    put(raw, "raw", "oco2/v11/2026/01/02/b.nc4", b"NEWER-VERSION")
    r = s3mirror.restore_bucket(raw, "raw", layout, overwrite=True)
    assert r["copied"] == 1
    assert raw.cat_file("/raw/oco2/v11/2026/01/02/b.nc4") == b"bbbbbb"


def test_restore_requires_existing_bucket_and_mirror(mem_fs, layout):
    with pytest.raises(BackupError, match="chưa tồn tại"):
        s3mirror.restore_bucket(mem_fs, "raw", layout)
    put(mem_fs, "raw", "a", b"a")  # bucket có, nhưng chưa có gương
    with pytest.raises(BackupError, match="Gương .* trống"):
        s3mirror.restore_bucket(mem_fs, "raw", layout)


def test_obj_info_equality_ignores_missing_etag():
    assert s3mirror._same(ObjInfo(3, None), ObjInfo(3, "abc"))
    assert s3mirror._same(ObjInfo(3, "abc"), ObjInfo(3, None))
    assert not s3mirror._same(ObjInfo(3, "abc"), ObjInfo(3, "abd"))
    assert not s3mirror._same(ObjInfo(3, "abc"), ObjInfo(4, "abc"))
    assert not s3mirror._same(None, ObjInfo(3, "abc"))
