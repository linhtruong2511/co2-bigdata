"""desktop.core.backup_inspect: quét snapshot DB và gương S3 theo bố cục của co2.backup."""

from __future__ import annotations

import json

from desktop.core import backup_inspect as bi

NEW = "20261209T080000Z"
OLD = "20261201T080000Z"


def test_missing_directory_is_reported_not_raised(tmp_path):
    scan = bi.scan_backup_dir(tmp_path / "khong-co")
    assert not scan.exists and not scan.is_backup
    assert scan.snapshots == () and scan.buckets == ()
    assert "không tồn tại" in scan.warnings[0]


def test_empty_directory_is_not_a_backup(tmp_path):
    scan = bi.scan_backup_dir(tmp_path)
    assert scan.exists and not scan.is_backup
    assert any("không phải thư mục backup" in w for w in scan.warnings)
    assert scan.selectable_buckets == ()


def test_snapshots_are_listed_newest_first_with_their_databases(make_backup):
    root = make_backup(
        snapshots={
            OLD: {"co2": b"old-co2"},
            NEW: {"co2": b"new-co2-data", "airflow": b"af"},
        }
    )
    scan = bi.scan_backup_dir(root)
    assert [s.id for s in scan.snapshots] == [NEW, OLD]
    newest = scan.snapshots[0]
    assert newest.manifest_ok and newest.database_names == ("co2", "airflow")
    assert newest.restorable_databases == ("co2", "airflow")
    assert newest.server_version == "15.8" and newest.skipped == ("mlflow",)
    assert newest.total_bytes == len(b"new-co2-data") + len(b"af")
    assert newest.problems == () and newest.verified is None
    assert scan.is_backup


def test_partial_and_foreign_directories_are_ignored(make_backup):
    root = make_backup(snapshots={NEW: {"co2": b"x"}})
    (root / "db" / "20261210T000000Z.partial").mkdir()
    (root / "db" / "random-folder").mkdir()
    (root / "db" / "20261211T000000Z.txt").write_text("không phải thư mục", encoding="utf-8")
    assert [s.id for s in bi.scan_backup_dir(root).snapshots] == [NEW]


def test_missing_dump_file_makes_that_database_unrestorable(make_backup):
    root = make_backup(snapshots={NEW: {"co2": b"co2-data", "airflow": b"af"}})
    (root / "db" / NEW / "airflow.dump").unlink()
    scan = bi.scan_backup_dir(root)
    snap = scan.snapshots[0]
    assert snap.restorable_databases == ("co2",)
    assert any("airflow: thiếu tệp" in p for p in snap.problems)
    assert any(NEW in w for w in scan.warnings)


def test_size_mismatch_makes_database_unrestorable(make_backup):
    root = make_backup(snapshots={NEW: {"co2": b"12345678"}})
    (root / "db" / NEW / "co2.dump").write_bytes(b"123")
    snap = bi.scan_backup_dir(root).snapshots[0]
    assert snap.restorable_databases == ()
    assert "kích thước" in snap.problems[0]


def test_sha256_is_only_computed_on_request(make_backup):
    root = make_backup(snapshots={NEW: {"co2": b"aaaaaaaa"}})
    (root / "db" / NEW / "co2.dump").write_bytes(b"bbbbbbbb")  # cùng kích thước, khác nội dung
    fast = bi.scan_backup_dir(root).snapshots[0]
    assert fast.databases[0].checksum_ok is None
    assert fast.restorable_databases == ("co2",)  # kiểm nhanh không phát hiện được
    deep = bi.scan_backup_dir(root, check_sha256=True).snapshots[0]
    assert deep.databases[0].checksum_ok is False
    assert deep.restorable_databases == ()
    assert any("SHA-256" in p for p in deep.problems)


def test_sha256_check_accepts_intact_dump(make_backup):
    root = make_backup(snapshots={NEW: {"co2": b"intact"}})
    snap = bi.scan_backup_dir(root, check_sha256=True).snapshots[0]
    assert snap.databases[0].checksum_ok is True and snap.restorable_databases == ("co2",)


def test_verify_json_result_is_exposed(make_backup):
    root = make_backup(snapshots={NEW: {"co2": b"x"}, OLD: {"co2": b"y"}})
    (root / "db" / NEW / "verify.json").write_text(
        json.dumps({"ok": True, "checked_at": "2026-12-09T09:00:00+00:00"})
    )
    (root / "db" / OLD / "verify.json").write_text(json.dumps({"ok": False}))
    scan = bi.scan_backup_dir(root)
    assert scan.snapshot(NEW).verified is True
    assert scan.snapshot(NEW).verified_at == "2026-12-09T09:00:00+00:00"
    assert scan.snapshot(OLD).verified is False


def test_corrupt_manifest_is_listed_but_not_restorable(make_backup):
    root = make_backup(snapshots={NEW: {"co2": b"x"}})
    (root / "db" / NEW / "manifest.json").write_text("{không phải json", encoding="utf-8")
    snap = bi.scan_backup_dir(root).snapshots[0]
    assert not snap.manifest_ok and snap.restorable_databases == ()
    assert "manifest" in snap.problems[0]


def test_manifest_cannot_point_outside_the_snapshot_directory(make_backup, tmp_path):
    root = make_backup(snapshots={NEW: {"co2": b"x"}})
    outside = tmp_path / "ngoai.dump"
    outside.write_bytes(b"x")
    manifest_path = root / "db" / NEW / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["databases"][0]["file"] = "../../../ngoai.dump"
    manifest_path.write_text(json.dumps(manifest))
    snap = bi.scan_backup_dir(root).snapshots[0]
    assert snap.databases == () and snap.restorable_databases == ()
    assert any("không hợp lệ" in p for p in snap.problems)


def test_malformed_manifest_entries_do_not_crash(make_backup):
    root = make_backup(snapshots={NEW: {"co2": b"x"}})
    manifest_path = root / "db" / NEW / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["databases"] = ["chuỗi", {"name": 5}, manifest["databases"][0]]
    manifest["created_at"] = 123
    manifest["total_bytes"] = "lớn"
    manifest["skipped"] = "mlflow"
    manifest_path.write_text(json.dumps(manifest))
    snap = bi.scan_backup_dir(root).snapshots[0]
    assert snap.restorable_databases == ("co2",)
    assert snap.created_at is None and snap.total_bytes == 0 and snap.skipped == ()


def test_latest_snapshot_with_requires_every_requested_database(make_backup):
    root = make_backup(snapshots={OLD: {"co2": b"a", "airflow": b"b"}, NEW: {"co2": b"c"}})
    scan = bi.scan_backup_dir(root)
    assert scan.latest_snapshot_with(("co2",)).id == NEW
    assert scan.latest_snapshot_with(("co2", "airflow")).id == OLD
    assert scan.latest_snapshot_with(("mlflow",)) is None
    assert scan.latest_snapshot_with().id == NEW


# ---------------------------------------------------------------- gương S3
def test_mirror_counts_objects_and_bytes_per_bucket(make_backup):
    root = make_backup(
        buckets={
            "processed": {"grid/a.zarr/0": b"1234", "soundings/p.parquet": b"123456"},
            "raw": {"oco2/x.nc4": b"1" * 100},
        }
    )
    scan = bi.scan_backup_dir(root)
    processed = scan.bucket("processed")
    assert (processed.indexed_objects, processed.indexed_bytes) == (2, 10)
    assert (processed.disk_files, processed.disk_bytes) == (2, 10)
    assert processed.has_data and processed.complete and processed.missing_objects == 0
    assert processed.last_sync is not None
    assert scan.bucket("raw").disk_bytes == 100
    assert scan.selectable_buckets == ("raw", "processed")


def test_bucket_with_index_but_no_files_on_disk_is_not_selectable(make_backup):
    # đúng tình huống của repo: backups/ có chỉ mục `raw` nhưng chưa có gương trên đĩa
    root = make_backup(
        buckets={"processed": {"a": b"x"}},
        index_only={"raw": {"oco2/x.nc4": 14_000_000_000}},
    )
    scan = bi.scan_backup_dir(root)
    raw = scan.bucket("raw")
    assert raw.indexed_objects == 1 and raw.indexed_bytes == 14_000_000_000
    assert raw.disk_files == 0 and not raw.has_data and not raw.complete
    assert "raw" not in scan.selectable_buckets
    assert scan.selectable_buckets == ("processed",)
    assert any("Bucket raw" in w for w in scan.warnings)


def test_partially_mirrored_bucket_is_selectable_but_flagged_incomplete(make_backup):
    root = make_backup(
        buckets={"models": {"a": b"x"}}, index_only={"products": {"p1": 1, "p2": 2, "p3": 3}}
    )
    (root / "files" / "mirror" / "products").mkdir()
    (root / "files" / "mirror" / "products" / "p1").write_bytes(b"x")
    scan = bi.scan_backup_dir(root)
    products = scan.bucket("products")
    assert products.has_data and not products.complete and products.missing_objects == 2
    assert scan.bucket("models").complete


def test_default_buckets_are_always_listed_even_when_absent(make_backup):
    scan = bi.scan_backup_dir(make_backup(snapshots={NEW: {"co2": b"x"}}))
    assert [b.bucket for b in scan.buckets] == ["raw", "processed", "products", "models"]
    assert all(not b.has_data and b.indexed_objects == 0 for b in scan.buckets)
    assert scan.is_backup  # có snapshot DB dù chưa có gương


def test_mirror_only_bucket_without_index_is_discovered(make_backup):
    root = make_backup()
    d = root / "files" / "mirror" / "custom-bucket" / "sub"
    d.mkdir(parents=True)
    (d / "f.bin").write_bytes(b"abc")
    custom = bi.scan_backup_dir(root).bucket("custom-bucket")
    assert custom.disk_files == 1 and custom.indexed_objects == 0 and custom.has_data


def test_unsafe_bucket_directory_names_are_ignored(make_backup):
    root = make_backup()
    (root / "files" / "mirror" / "Tên Lạ!").mkdir(parents=True)
    names = [b.bucket for b in bi.scan_backup_dir(root).buckets]
    assert all(n in bi.KNOWN_BUCKETS for n in names)


def test_corrupt_index_lines_are_skipped(make_backup):
    root = make_backup(buckets={"raw": {"a": b"12", "b": b"345"}})
    index = root / "files" / "index" / "raw.jsonl"
    index.write_text(
        index.read_text(encoding="utf-8") + "{dòng dở\n\n" + json.dumps({"key": "c"}) + "\n",
        encoding="utf-8",
    )
    raw = bi.scan_backup_dir(root).bucket("raw")
    assert (raw.indexed_objects, raw.indexed_bytes) == (2, 5)


def test_unreadable_subdirectory_does_not_abort_the_scan(make_backup, monkeypatch):
    root = make_backup(buckets={"raw": {"a/x": b"12", "b/y": b"345"}})
    real_scandir = bi.os.scandir

    def flaky(path):
        if str(path).endswith("a"):
            raise PermissionError("không đọc được")
        return real_scandir(path)

    monkeypatch.setattr(bi.os, "scandir", flaky)
    raw = bi.scan_backup_dir(root).bucket("raw")
    assert raw.disk_files == 1 and raw.disk_bytes == 3
