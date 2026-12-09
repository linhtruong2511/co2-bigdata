"""Backup file: gương tăng dần của các bucket S3 (`raw`, `processed`, `products`, `models`).

Một lần chạy: liệt kê từng bucket và lập kế hoạch → kiểm dung lượng trống **trước khi chép** → chép phần mới
hoặc đã đổi → ghi chỉ mục và hồ sơ `files/runs/<id>.json` (lịch sử cho giao diện). Lỗi từng object không
làm dừng cả lượt: lượt đó có trạng thái `partial` và những object lỗi sẽ được chép lại ở lần sau.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from co2.backup import s3mirror
from co2.backup.config import BackupSettings, check_bucket_name
from co2.backup.errors import BackupError
from co2.backup.layout import Layout, check_id
from co2.backup.s3mirror import BucketPlan, BucketResult, human_bytes
from co2.backup.status import StatusWriter

log = logging.getLogger(__name__)

VERIFY_FILE = "verify.json"


def _fs(fs: Any | None) -> Any:
    if fs is not None:
        return fs
    from co2.storage.s3 import get_filesystem

    return get_filesystem()


def _buckets(
    settings: BackupSettings, requested: tuple[str, ...] | list[str] | None
) -> tuple[str, ...]:
    names = tuple(dict.fromkeys(requested or settings.buckets))
    for b in names:
        check_bucket_name(b)
    return names


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# ---------------------------------------------------------------- lịch sử + thống kê gương
def list_runs(layout: Layout, limit: int = 50) -> list[dict[str, Any]]:
    """Hồ sơ các lần backup file, mới nhất trước."""
    if not layout.runs_dir.is_dir():
        return []
    out = []
    for p in sorted(layout.runs_dir.glob("*.json"), key=lambda p: p.name, reverse=True)[:limit]:
        data = _read_json(p)
        if data is not None:
            out.append(data)
    return out


def get_run(layout: Layout, run_id: str) -> dict[str, Any] | None:
    check_id(run_id)
    return _read_json(layout.run_file(run_id))


def last_verify(layout: Layout) -> dict[str, Any] | None:
    return _read_json(layout.files_root / VERIFY_FILE)


def mirror_stats(layout: Layout, buckets: tuple[str, ...]) -> list[dict[str, Any]]:
    """Số object/byte của gương từng bucket, theo chỉ mục (không quét đĩa)."""
    names = list(buckets)
    if layout.index_dir.is_dir():
        names += [p.stem for p in sorted(layout.index_dir.glob("*.jsonl")) if p.stem not in names]
    out = []
    for b in names:
        path = layout.index_file(b)
        if not path.is_file():
            out.append({"bucket": b, "objects": 0, "bytes": 0, "last_sync": None})
            continue
        idx = s3mirror.read_index(path)
        out.append(
            {
                "bucket": b,
                "objects": len(idx),
                "bytes": sum(o.size for o in idx.values()),
                "last_sync": datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(),
            }
        )
    return out


# ---------------------------------------------------------------- tạo
def _totals(results: list[BucketResult], failed: dict[str, str]) -> dict[str, int]:
    return {
        "listed": sum(r.listed for r in results),
        "copied": sum(r.copied for r in results),
        "skipped": sum(r.skipped for r in results),
        "pruned": sum(r.pruned for r in results),
        "bytes_copied": sum(r.bytes_copied for r in results),
        "bytes_total": sum(r.bytes_total for r in results),
        "errors": sum(r.error_count for r in results) + len(failed),
    }


def create_files_backup(
    settings: BackupSettings,
    layout: Layout,
    status: StatusWriter,
    *,
    fs: Any | None = None,
    buckets: tuple[str, ...] | list[str] | None = None,
    prune: bool = False,
    trigger: str = "cli",
) -> dict[str, Any]:
    fs = _fs(fs)
    names = _buckets(settings, buckets)
    run_id = status.run_id
    started = datetime.now(UTC)
    t0 = time.monotonic()
    results: list[BucketResult] = []
    failed: dict[str, str] = {}

    def record(state: str, error: str | None = None) -> dict[str, Any]:
        rec = {
            "id": run_id,
            "state": state,
            "trigger": trigger,
            "prune": prune,
            "started_at": started.isoformat(),
            "finished_at": datetime.now(UTC).isoformat(),
            "duration_s": round(time.monotonic() - t0, 1),
            "buckets": [r.as_dict() for r in results],
            "failed_buckets": failed,
            "totals": _totals(results, failed),
            "error": error,
        }
        layout.runs_dir.mkdir(parents=True, exist_ok=True)
        layout.run_file(run_id).write_text(
            json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return rec

    try:
        plans: list[BucketPlan] = []
        for i, b in enumerate(names):
            status.update("liệt kê", f"Liệt kê bucket {b} ({i + 1}/{len(names)})", 0, force=True)
            try:
                plans.append(
                    s3mirror.plan_bucket(fs, b, layout, prune=prune, workers=settings.workers)
                )
            except BackupError as exc:
                failed[b] = str(exc)
                log.warning("%s", exc)
        if not plans:
            raise BackupError("Không bucket nào đọc được: " + "; ".join(failed.values()))

        need = sum(p.bytes_to_copy for p in plans)
        status.update(
            "kiểm tra",
            f"Cần chép {sum(len(p.to_copy) for p in plans)} object ({human_bytes(need)})",
            0,
            force=True,
        )
        s3mirror.check_free_space(layout.files_root, need)

        done_bytes = 0
        done_objects = 0
        total_objects = sum(len(p.to_copy) for p in plans)
        for p in plans:

            def progress(nbytes: int, bucket: str = p.bucket) -> None:
                nonlocal done_bytes, done_objects
                done_bytes += nbytes
                done_objects += 1
                status.update(
                    "chép",
                    f"{bucket}: {done_objects}/{total_objects} object, "
                    f"{human_bytes(done_bytes)}/{human_bytes(need)}",
                    100 * done_bytes / need if need else 100,
                )

            results.append(
                s3mirror.execute_plan(fs, p, layout, workers=settings.workers, progress=progress)
            )
    except BackupError as exc:
        record("error", str(exc))
        raise
    except BaseException as exc:
        record("error", f"{type(exc).__name__}: {exc}")
        raise

    totals = _totals(results, failed)
    state = "partial" if totals["errors"] else "ok"
    rec = record(state)
    return {
        "state": state,
        "message": (
            f"Chép {totals['copied']} object ({human_bytes(totals['bytes_copied'])}), "
            f"bỏ qua {totals['skipped']}"
            + (f", {totals['errors']} lỗi" if totals["errors"] else "")
        ),
        "summary": {"id": run_id, **totals},
        "run": rec,
    }


# ---------------------------------------------------------------- kiểm tra
def verify_files_backup(
    settings: BackupSettings,
    layout: Layout,
    status: StatusWriter,
    *,
    fs: Any | None = None,
    buckets: tuple[str, ...] | list[str] | None = None,
    deep: bool = False,
) -> dict[str, Any]:
    fs = _fs(fs)
    names = _buckets(settings, buckets)
    reports: list[dict[str, Any]] = []
    for i, b in enumerate(names):
        status.update(
            "verify",
            f"Kiểm tra bucket {b} ({i + 1}/{len(names)})",
            100 * i / len(names),
            force=True,
        )
        try:
            reports.append(
                s3mirror.verify_bucket(fs, b, layout, deep=deep, workers=settings.workers)
            )
        except BackupError as exc:
            reports.append({"bucket": b, "ok": False, "error": str(exc)})
    ok = all(r["ok"] for r in reports)
    result = {
        "checked_at": datetime.now(UTC).isoformat(),
        "deep": deep,
        "ok": ok,
        "up_to_date": all(r.get("up_to_date", False) for r in reports),
        "buckets": reports,
    }
    layout.files_root.mkdir(parents=True, exist_ok=True)
    (layout.files_root / VERIFY_FILE).write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    bad = [r["bucket"] for r in reports if not r["ok"]]
    return {
        "state": "ok" if ok else "error",
        "message": "Gương nguyên vẹn" if ok else f"Gương có vấn đề ở: {', '.join(bad)}",
        "summary": result,
        "report": result,
    }


# ---------------------------------------------------------------- khôi phục
def restore_files_backup(
    settings: BackupSettings,
    layout: Layout,
    status: StatusWriter,
    *,
    fs: Any | None = None,
    buckets: tuple[str, ...] | list[str] | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    fs = _fs(fs)
    names = _buckets(settings, buckets)
    out: list[dict[str, Any]] = []
    errors = 0
    for i, b in enumerate(names):
        status.update(
            "khôi phục",
            f"Khôi phục bucket {b} ({i + 1}/{len(names)})",
            100 * i / len(names),
            force=True,
        )
        try:
            r = s3mirror.restore_bucket(
                fs, b, layout, overwrite=overwrite, workers=settings.workers
            )
        except BackupError as exc:
            out.append({"bucket": b, "error": str(exc)})
            errors += 1
            continue
        out.append(r)
        errors += r["errors"]
    copied = sum(r.get("copied", 0) for r in out)
    state = "ok" if not errors else ("partial" if copied else "error")
    return {
        "state": state,
        "message": f"Đã đưa {copied} object về bucket" + (f", {errors} lỗi" if errors else ""),
        "summary": {"overwrite": overwrite, "buckets": out},
    }
