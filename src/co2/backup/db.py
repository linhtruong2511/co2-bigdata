"""Backup DB: snapshot `pg_dump` có phiên bản của Postgres (`co2`, `airflow`, `mlflow`).

Mỗi lần chạy tạo một thư mục `db/<id>/` gồm một tệp `<csdl>.dump` (định dạng custom của `pg_dump`) cho từng
CSDL và `manifest.json` (thời điểm, phiên bản, kích thước, SHA-256, khoảng số dòng của các bảng chính).
Thư mục được dựng dưới tên `<id>.partial` rồi đổi tên khi xong, nên snapshot dở dang không bao giờ hiện
trong danh sách. Giữ `keep` snapshot gần nhất (xóa sau khi bản mới đã hoàn tất).

`verify` là **diễn tập khôi phục**: khôi phục từng dump vào CSDL tạm, so số dòng với manifest rồi xóa CSDL tạm.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import secrets
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from co2.backup import pg as pgmod
from co2.backup.config import BackupSettings, check_database_name
from co2.backup.errors import BackupError
from co2.backup.layout import Layout, check_id
from co2.backup.status import StatusWriter
from co2.storage.config import PostgresSettings

log = logging.getLogger(__name__)

MANIFEST = "manifest.json"
VERIFY = "verify.json"
MANIFEST_VERSION = 1


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _is_snapshot_dir(path: Path) -> bool:
    if not path.is_dir() or path.name.endswith(".partial"):
        return False
    try:
        check_id(path.name)
    except BackupError:
        return False
    return True


# ---------------------------------------------------------------- liệt kê
def list_db_backups(layout: Layout) -> list[dict[str, Any]]:
    """Các snapshot đã hoàn tất, mới nhất trước; mỗi mục là manifest kèm `verify` (kết quả diễn tập
    khôi phục gần nhất, hoặc None)."""
    if not layout.db_root.is_dir():
        return []
    out = []
    for d in sorted(layout.db_root.iterdir(), key=lambda p: p.name, reverse=True):
        if not _is_snapshot_dir(d):
            continue
        manifest = _read_json(d / MANIFEST)
        if manifest is None:
            continue
        out.append({**manifest, "verify": _read_json(d / VERIFY)})
    return out


def get_db_backup(layout: Layout, snapshot_id: str) -> dict[str, Any] | None:
    d = layout.db_snapshot(snapshot_id)
    manifest = _read_json(d / MANIFEST) if _is_snapshot_dir(d) else None
    return None if manifest is None else {**manifest, "verify": _read_json(d / VERIFY)}


def _remove_partials(layout: Layout) -> None:
    """Dọn snapshot dở của lần chạy bị ngắt (gọi khi đang giữ khóa `db`, nên không có ai đang ghi)."""
    if layout.db_root.is_dir():
        for d in layout.db_root.glob("*.partial"):
            shutil.rmtree(d, ignore_errors=True)


def apply_retention(layout: Layout, keep: int) -> list[str]:
    """Xóa snapshot cũ, chỉ giữ `keep` bản mới nhất; `keep <= 0` là không giới hạn. Trả mã đã xóa."""
    if keep <= 0 or not layout.db_root.is_dir():
        return []
    done = sorted(d for d in layout.db_root.iterdir() if _is_snapshot_dir(d))
    removed = []
    for d in done[:-keep]:
        shutil.rmtree(d, ignore_errors=True)
        removed.append(d.name)
    return removed


# ---------------------------------------------------------------- tạo
def _row_ranges(
    before: dict[str, int | None] | None, after: dict[str, int | None] | None
) -> dict[str, list[int] | None] | None:
    """Khoảng [min, max] số dòng của từng bảng, lấy trước và sau lúc dump: pipeline có thể ghi giữa hai
    thời điểm đó, nên số dòng trong bản dump nằm trong khoảng này (bảng chỉ thêm dòng)."""
    if before is None or after is None:
        return None
    out: dict[str, list[int] | None] = {}
    for table, b in before.items():
        values = [v for v in (b, after.get(table)) if v is not None]
        out[table] = [min(values), max(values)] if values else None
    return out


def create_db_backup(
    settings: BackupSettings,
    pg: PostgresSettings,
    layout: Layout,
    status: StatusWriter,
    *,
    databases: tuple[str, ...] | None = None,
    keep: int | None = None,
    trigger: str = "cli",
) -> dict[str, Any]:
    t0 = time.monotonic()
    status.update("kiểm tra", "Kiểm tra kết nối Postgres và pg_dump", force=True)
    _server_major, server_version = pgmod.check_client(pg)
    client = pgmod.client_version("pg_dump")

    wanted = tuple(databases or settings.databases)
    for name in wanted:
        check_database_name(name)
    existing = pgmod.list_databases(pg)
    targets = [d for d in wanted if d in existing]
    skipped = [d for d in wanted if d not in existing]
    if not targets:
        raise BackupError(f"Không có CSDL nào để sao lưu (yêu cầu: {', '.join(wanted)})")

    sid = status.run_id
    _remove_partials(layout)
    partial = layout.db_partial(sid)
    partial.mkdir(parents=True)
    entries: list[dict[str, Any]] = []
    rows = None
    try:
        for i, name in enumerate(targets):
            status.update(
                "dump",
                f"pg_dump {name} ({i + 1}/{len(targets)})",
                100 * i / len(targets),
                force=True,
            )
            counted = name == pgmod.COUNTED_DB
            before = pgmod.table_counts(pg, name) if counted else None
            out = partial / f"{name}.dump"
            pgmod.dump_database(pg, name, out)
            after = pgmod.table_counts(pg, name) if counted else None
            if counted:
                rows = _row_ranges(before, after)
            entries.append(
                {
                    "name": name,
                    "file": out.name,
                    "size_bytes": out.stat().st_size,
                    "sha256": sha256_file(out),
                }
            )
        manifest = {
            "version": MANIFEST_VERSION,
            "id": sid,
            "created_at": datetime.now(UTC).isoformat(),
            "duration_s": round(time.monotonic() - t0, 1),
            "trigger": trigger,
            "server_version": server_version,
            "client_version": client,
            "databases": entries,
            "skipped": skipped,  # CSDL được yêu cầu nhưng chưa tồn tại (vd mlflow)
            "rows": rows,
            "total_bytes": sum(e["size_bytes"] for e in entries),
        }
        _write_json(partial / MANIFEST, manifest)
        status.update("hoàn tất", "Đổi tên snapshot", 99, force=True)
        os.replace(partial, layout.db_snapshot(sid))
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise

    removed = apply_retention(layout, settings.keep if keep is None else keep)
    summary = {
        "id": sid,
        "databases": [e["name"] for e in entries],
        "skipped": skipped,
        "total_bytes": manifest["total_bytes"],
        "removed": removed,
    }
    return {
        "state": "ok",
        "message": f"Đã tạo snapshot {sid} ({len(entries)} CSDL)",
        "summary": summary,
        "manifest": manifest,
    }


# ---------------------------------------------------------------- kiểm tra (diễn tập khôi phục)
def _pick(layout: Layout, snapshot_id: str | None) -> dict[str, Any]:
    if snapshot_id is None:
        items = list_db_backups(layout)
        if not items:
            raise BackupError("Chưa có snapshot DB nào")
        return items[0]
    m = get_db_backup(layout, snapshot_id)
    if m is None:
        raise BackupError(f"Không có snapshot DB {snapshot_id}")
    return m


def _check_rows(
    expected: dict[str, list[int] | None] | None, got: dict[str, int | None]
) -> tuple[dict[str, Any], bool]:
    report: dict[str, Any] = {}
    ok = True
    for table, rng in (expected or {}).items():
        n = got.get(table)
        good = (rng is None and n is None) or (
            rng is not None and n is not None and rng[0] <= n <= rng[1]
        )
        report[table] = {"restored": n, "expected": rng, "ok": good}
        ok = ok and good
    return report, ok


def verify_db_backup(
    settings: BackupSettings,
    pg: PostgresSettings,
    layout: Layout,
    status: StatusWriter,
    *,
    snapshot_id: str | None = None,
    restore: bool = True,
) -> dict[str, Any]:
    """Kiểm kích thước + SHA-256 từng dump; nếu `restore`, khôi phục vào CSDL tạm `verify_*` rồi xóa."""
    m = _pick(layout, snapshot_id)
    sdir = layout.db_snapshot(m["id"])
    if restore:
        pgmod.check_client(pg)
    report_dbs: list[dict[str, Any]] = []
    total = max(len(m["databases"]), 1)
    for i, entry in enumerate(m["databases"]):
        name = entry["name"]
        status.update("verify", f"Kiểm tra {name} ({i + 1}/{total})", 100 * i / total, force=True)
        dump = sdir / entry["file"]
        r: dict[str, Any] = {
            "name": name,
            "checksum_ok": False,
            "restored": None,
            "postgis": None,
            "rows": None,
            "error": None,
            "ok": False,
        }
        report_dbs.append(r)
        if not dump.is_file():
            r["error"] = "thiếu tệp dump"
            continue
        r["checksum_ok"] = (
            dump.stat().st_size == entry["size_bytes"] and sha256_file(dump) == entry["sha256"]
        )
        if not r["checksum_ok"]:
            r["error"] = "kích thước hoặc SHA-256 không khớp manifest"
            continue
        if not restore:
            r["ok"] = True
            continue
        tmp = f"verify_{name}_{secrets.token_hex(3)}"
        try:
            pgmod.create_database(pg, tmp)
            pgmod.restore_database(pg, tmp, dump)
            r["restored"] = True
            good = True
            if name == pgmod.COUNTED_DB:
                r["postgis"] = pgmod.has_extension(pg, tmp, "postgis")
                r["rows"], rows_ok = _check_rows(m.get("rows"), pgmod.table_counts(pg, tmp))
                good = rows_ok and r["postgis"]
                if not good:
                    r["error"] = "số dòng hoặc extension postgis không khớp"
            r["ok"] = good
        except BackupError as exc:
            r.update(restored=False, error=str(exc))
        finally:
            try:
                pgmod.drop_database(pg, tmp)
            except Exception as exc:  # noqa: BLE001 - lỗi dọn dẹp không được che kết quả kiểm tra
                log.warning("Không xóa được CSDL tạm %s: %s", tmp, type(exc).__name__)

    ok = all(r["ok"] for r in report_dbs)
    result = {
        "checked_at": datetime.now(UTC).isoformat(),
        "restore_drill": restore,
        "ok": ok,
        "databases": report_dbs,
    }
    _write_json(sdir / VERIFY, result)
    bad = [r["name"] for r in report_dbs if not r["ok"]]
    return {
        "state": "ok" if ok else "error",
        "message": (
            f"Snapshot {m['id']} đạt"
            + (" (có diễn tập khôi phục)" if restore else " (chỉ kiểm SHA-256)")
            if ok
            else f"Snapshot {m['id']} KHÔNG đạt: {', '.join(bad)}"
        ),
        "summary": {"id": m["id"], **result},
        "report": result,
    }


# ---------------------------------------------------------------- khôi phục
def restore_db(
    settings: BackupSettings,
    pg: PostgresSettings,
    layout: Layout,
    status: StatusWriter,
    *,
    snapshot_id: str,
    database: str,
    target: str,
    replace: bool = False,
) -> dict[str, Any]:
    """Khôi phục dump của `database` trong snapshot vào CSDL `target`.

    `target` chưa có thì tạo mới. Đã có thì phải `replace=True` (xóa hẳn rồi tạo lại, đuổi các kết nối
    đang mở): với `co2`/`airflow` nên dừng các dịch vụ dùng nó trước.
    """
    check_database_name(database)
    check_database_name(target)
    if target == pgmod.MAINTENANCE_DB:
        raise BackupError(f"Không khôi phục vào CSDL hệ thống '{pgmod.MAINTENANCE_DB}'")
    m = get_db_backup(layout, snapshot_id)
    if m is None:
        raise BackupError(f"Không có snapshot DB {snapshot_id}")
    entry = next((e for e in m["databases"] if e["name"] == database), None)
    if entry is None:
        have = ", ".join(e["name"] for e in m["databases"])
        raise BackupError(f"Snapshot {snapshot_id} không có CSDL '{database}' (có: {have})")
    dump = layout.db_snapshot(snapshot_id) / entry["file"]
    status.update("kiểm tra", f"Kiểm tra SHA-256 {entry['file']}", 5, force=True)
    if not dump.is_file() or sha256_file(dump) != entry["sha256"]:
        raise BackupError(f"Tệp {entry['file']} thiếu hoặc hỏng (SHA-256 không khớp manifest)")

    pgmod.check_client(pg)
    existed = target in pgmod.list_databases(pg)
    if existed and not replace:
        raise BackupError(
            f"CSDL '{target}' đã tồn tại. Thêm --replace để XÓA nó rồi khôi phục (mất dữ liệu hiện có), "
            "hoặc chọn --target khác."
        )
    if existed:
        status.update("xóa", f"Xóa CSDL '{target}' (đuổi mọi kết nối)", 20, force=True)
        pgmod.drop_database(pg, target)
    status.update("khôi phục", f"pg_restore {entry['file']} -> {target}", 40, force=True)
    pgmod.create_database(pg, target)
    try:
        pgmod.restore_database(pg, target, dump)
    except BackupError:
        if not existed:  # không để lại CSDL rỗng/dở do chính ta tạo
            with contextlib.suppress(Exception):
                pgmod.drop_database(pg, target)
        raise
    return {
        "state": "ok",
        "message": f"Đã khôi phục '{database}' từ {snapshot_id} vào '{target}'",
        "summary": {"id": snapshot_id, "database": database, "target": target, "replaced": existed},
    }
