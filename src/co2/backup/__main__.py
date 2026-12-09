"""CLI sao lưu: ``python -m co2.backup <db|files|all> <lệnh> [tùy chọn]``.

Hai loại backup độc lập (xem docstring của package):

  python -m co2.backup db create [--keep N] [--database co2 ...]      # snapshot pg_dump
  python -m co2.backup db list
  python -m co2.backup db verify [ID] [--no-restore]                  # diễn tập khôi phục vào CSDL tạm
  python -m co2.backup db restore --snapshot ID --database co2 --target co2_khoiphuc --yes [--replace]

  python -m co2.backup files create [--bucket raw ...] [--prune]      # gương tăng dần của S3
  python -m co2.backup files list
  python -m co2.backup files verify [--bucket raw ...] [--deep]
  python -m co2.backup files restore [--bucket raw ...] [--overwrite] --yes

  python -m co2.backup all                                            # db create rồi files create

Cần `BACKUP_DIR` (hoặc `--dir`). Trong Docker: ``docker compose exec api python -m co2.backup ...``.
Backup KHÔNG chứa `deploy/.env`: hãy lưu riêng, nhất là AIRFLOW_FERNET_KEY (mất khóa này thì connection và
variable đã mã hóa trong airflow.dump không đọc lại được).

Mã thoát: 0 ổn; 1 chạy xong nhưng có lỗi hoặc kiểm tra không đạt; 2 sai tham số/cấu hình; 3 đang có lần
chạy cùng loại.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from co2.backup import db as dbmod
from co2.backup import files as filesmod
from co2.backup.config import BackupSettings
from co2.backup.errors import BackupBusy, BackupError
from co2.backup.jobs import EXIT_BUSY, EXIT_FAILED, EXIT_OK, EXIT_USAGE, run_job
from co2.backup.layout import Layout
from co2.backup.s3mirror import human_bytes
from co2.storage.config import ConfigError, Settings


def _load_env(files: list[Path]) -> None:
    """Nạp .env (nếu có python-dotenv); biến đã có trong môi trường không bị ghi đè."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    for f in files:
        if f.exists():
            load_dotenv(f, override=False)


def _hidden(parser: argparse.ArgumentParser) -> None:
    """Tham số nội bộ do API truyền khi khởi chạy tiến trình con."""
    parser.add_argument("--trigger", default="cli", choices=("cli", "api"), help=argparse.SUPPRESS)
    parser.add_argument("--run-id", default=None, help=argparse.SUPPRESS)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m co2.backup", description=__doc__.split("\n")[0])
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--env-file", type=Path, action="append", help="nạp thêm tệp .env")
    ap.add_argument("--dir", type=Path, help="thư mục backup (thay cho BACKUP_DIR)")
    kinds = ap.add_subparsers(dest="kind", required=True)

    # ---- db
    db = kinds.add_parser("db", help="backup CSDL Postgres (snapshot pg_dump)")
    ops = db.add_subparsers(dest="op", required=True)
    c = ops.add_parser("create", help="tạo snapshot mới")
    c.add_argument(
        "--keep", type=int, help="số snapshot giữ lại (0 = không giới hạn) [BACKUP_KEEP]"
    )
    c.add_argument("--database", action="append", help="chỉ sao lưu CSDL này (lặp lại được)")
    _hidden(c)
    ops.add_parser("list", help="liệt kê snapshot").add_argument("--json", action="store_true")
    v = ops.add_parser("verify", help="kiểm SHA-256 và diễn tập khôi phục vào CSDL tạm")
    v.add_argument("snapshot", nargs="?", help="mã snapshot (mặc định: mới nhất)")
    v.add_argument(
        "--no-restore", action="store_true", help="chỉ kiểm SHA-256, không khôi phục thử"
    )
    r = ops.add_parser("restore", help="khôi phục một CSDL từ snapshot")
    r.add_argument("--snapshot", required=True)
    r.add_argument("--database", required=True, help="CSDL trong snapshot (co2, airflow, mlflow)")
    r.add_argument("--target", required=True, help="tên CSDL đích")
    r.add_argument("--replace", action="store_true", help="xóa CSDL đích nếu đã tồn tại")
    r.add_argument("--yes", action="store_true", help="xác nhận thực hiện")

    # ---- files
    fl = kinds.add_parser("files", help="backup file (gương tăng dần của các bucket S3)")
    ops = fl.add_subparsers(dest="op", required=True)
    c = ops.add_parser("create", help="đồng bộ S3 -> gương")
    c.add_argument(
        "--bucket", action="append", help="chỉ bucket này (lặp lại được) [BACKUP_BUCKETS]"
    )
    c.add_argument("--prune", action="store_true", help="xóa khỏi gương file đã biến mất ở nguồn")
    _hidden(c)
    ops.add_parser("list", help="thống kê gương và lịch sử").add_argument(
        "--json", action="store_true"
    )
    v = ops.add_parser("verify", help="so gương với chỉ mục và với bucket thật")
    v.add_argument("--bucket", action="append")
    v.add_argument("--deep", action="store_true", help="băm MD5 từng file (chậm) và so với ETag")
    r = ops.add_parser("restore", help="chép gương ngược lên bucket")
    r.add_argument("--bucket", action="append")
    r.add_argument("--overwrite", action="store_true", help="ghi đè cả object khác kích thước")
    r.add_argument("--yes", action="store_true", help="xác nhận thực hiện")

    # ---- all
    a = kinds.add_parser("all", help="db create rồi files create (DB trước, file sau)")
    a.add_argument("--keep", type=int)
    a.add_argument("--bucket", action="append")
    a.add_argument("--prune", action="store_true")
    return ap


# ---------------------------------------------------------------- hiển thị
def _print_db_list(items: list[dict[str, Any]]) -> None:
    if not items:
        print("Chưa có snapshot DB nào.")
        return
    print(f"{'ID':<18} {'Dung lượng':>11}  {'CSDL':<24} Kiểm tra")
    for m in items:
        v = m.get("verify")
        check = (
            "-"
            if not v
            else ("đạt" if v.get("ok") else "KHÔNG đạt")
            + (" (khôi phục thử)" if v.get("restore_drill") else " (SHA-256)")
        )
        names = ",".join(e["name"] for e in m["databases"])
        print(f"{m['id']:<18} {human_bytes(m['total_bytes']):>11}  {names:<24} {check}")


def _print_files_list(stats: list[dict[str, Any]], runs: list[dict[str, Any]]) -> None:
    print("Gương hiện có:")
    for s in stats:
        print(
            f"  {s['bucket']:<10} {s['objects']:>8} object  {human_bytes(s['bytes']):>10}  "
            f"đồng bộ lần cuối: {s['last_sync'] or '-'}"
        )
    print("\nLịch sử các lần chạy (mới nhất trước):")
    if not runs:
        print("  (chưa có)")
    for r in runs[:15]:
        t = r["totals"]
        print(
            f"  {r['id']}  {r['state']:<8} chép {t['copied']:>6} ({human_bytes(t['bytes_copied'])}), "
            f"bỏ qua {t['skipped']}, lỗi {t['errors']}, {r['duration_s']} s"
        )


def _print_result(result: dict[str, Any]) -> None:
    print(result.get("message", ""))


# ---------------------------------------------------------------- lệnh
def _db_create(a, settings: BackupSettings) -> dict[str, Any]:
    pg = Settings.from_env().postgres
    return run_job(
        settings,
        "db",
        lambda layout, status: dbmod.create_db_backup(
            settings,
            pg,
            layout,
            status,
            databases=tuple(a.database) if a.database else None,
            keep=a.keep,
            trigger=a.trigger,
        ),
        op="create",
        trigger=a.trigger,
        run_id=a.run_id,
    )


def _files_create(a, settings: BackupSettings) -> dict[str, Any]:
    return run_job(
        settings,
        "files",
        lambda layout, status: filesmod.create_files_backup(
            settings,
            layout,
            status,
            buckets=a.bucket,
            prune=a.prune,
            trigger=a.trigger,
        ),
        op="create",
        trigger=a.trigger,
        run_id=a.run_id,
    )


def _require_yes(a, what: str) -> int | None:
    if a.yes:
        return None
    print(f"CẢNH BÁO: {what}\nThêm --yes để thực hiện.", file=sys.stderr)
    return EXIT_USAGE


def _dispatch(a, settings: BackupSettings) -> int:
    layout = Layout(settings.root)

    if a.kind == "db":
        if a.op == "create":
            res = _db_create(a, settings)
            m = res["manifest"]
            _print_result(res)
            print(
                f"  dung lượng {human_bytes(m['total_bytes'])}, {m['duration_s']} s"
                + (f"; bỏ qua (chưa có): {', '.join(m['skipped'])}" if m["skipped"] else "")
                + (
                    f"; đã xóa bản cũ: {', '.join(res['summary']['removed'])}"
                    if res["summary"]["removed"]
                    else ""
                )
            )
            return EXIT_OK
        if a.op == "list":
            items = dbmod.list_db_backups(layout)
            if a.json:
                print(json.dumps(items, ensure_ascii=False, indent=2))
            else:
                _print_db_list(items)
            return EXIT_OK
        if a.op == "verify":
            pg = Settings.from_env().postgres
            res = run_job(
                settings,
                "db",
                lambda lay, st: dbmod.verify_db_backup(
                    settings, pg, lay, st, snapshot_id=a.snapshot, restore=not a.no_restore
                ),
                op="verify",
            )
            _print_result(res)
            for r in res["report"]["databases"]:
                flag = "ok" if r["ok"] else "LỖI"
                extra = f" - {r['error']}" if r["error"] else ""
                print(
                    f"  [{flag}] {r['name']}: SHA-256 {'khớp' if r['checksum_ok'] else 'SAI'}, "
                    f"khôi phục thử: {r['restored']}{extra}"
                )
            return EXIT_OK if res["state"] == "ok" else EXIT_FAILED
        if a.op == "restore":
            denied = _require_yes(
                a,
                f"sẽ khôi phục '{a.database}' từ snapshot {a.snapshot} vào CSDL '{a.target}'"
                + (" (XÓA CSDL đích hiện có, đuổi mọi kết nối)" if a.replace else "")
                + ". Nên dừng các dịch vụ đang dùng CSDL đó trước.",
            )
            if denied is not None:
                return denied
            pg = Settings.from_env().postgres
            res = run_job(
                settings,
                "db",
                lambda lay, st: dbmod.restore_db(
                    settings,
                    pg,
                    lay,
                    st,
                    snapshot_id=a.snapshot,
                    database=a.database,
                    target=a.target,
                    replace=a.replace,
                ),
                op="restore",
            )
            _print_result(res)
            return EXIT_OK

    if a.kind == "files":
        if a.op == "create":
            res = _files_create(a, settings)
            _print_result(res)
            for b in res["run"]["buckets"]:
                print(
                    f"  {b['bucket']:<10} chép {b['copied']:>6}, bỏ qua {b['skipped']:>6}, "
                    f"xóa {b['pruned']}, lỗi {b['errors']}"
                )
                for msg in b["error_samples"][:3]:
                    print(f"      ! {msg}", file=sys.stderr)
            for name, msg in res["run"]["failed_buckets"].items():
                print(f"  {name:<10} KHÔNG ĐỌC ĐƯỢC: {msg}", file=sys.stderr)
            return EXIT_OK if res["state"] == "ok" else EXIT_FAILED
        if a.op == "list":
            stats = filesmod.mirror_stats(layout, settings.buckets)
            runs = filesmod.list_runs(layout)
            if a.json:
                print(json.dumps({"mirror": stats, "runs": runs}, ensure_ascii=False, indent=2))
            else:
                _print_files_list(stats, runs)
            return EXIT_OK
        if a.op == "verify":
            res = run_job(
                settings,
                "files",
                lambda lay, st: filesmod.verify_files_backup(
                    settings, lay, st, buckets=a.bucket, deep=a.deep
                ),
                op="verify",
            )
            _print_result(res)
            for r in res["report"]["buckets"]:
                if "error" in r:
                    print(f"  [LỖI] {r['bucket']}: {r['error']}")
                    continue
                print(
                    f"  [{'ok' if r['ok'] else 'LỖI'}] {r['bucket']}: mất {r['lost']}, hỏng {r['corrupt']}; "
                    f"nguồn đã đổi sau backup: mới {r['not_backed_up']}, sửa {r['changed']}, "
                    f"xóa {r['deleted_at_source']}"
                )
            return EXIT_OK if res["state"] == "ok" else EXIT_FAILED
        if a.op == "restore":
            denied = _require_yes(
                a,
                "sẽ chép gương ngược lên bucket "
                + (", ".join(a.bucket) if a.bucket else "mặc định")
                + (
                    " và GHI ĐÈ object khác kích thước"
                    if a.overwrite
                    else " (chỉ object còn thiếu)"
                ),
            )
            if denied is not None:
                return denied
            res = run_job(
                settings,
                "files",
                lambda lay, st: filesmod.restore_files_backup(
                    settings, lay, st, buckets=a.bucket, overwrite=a.overwrite
                ),
                op="restore",
            )
            _print_result(res)
            return EXIT_OK if res["state"] == "ok" else EXIT_FAILED

    if a.kind == "all":
        worst = EXIT_OK
        # DB trước, file sau: pipeline luôn upload S3 rồi mới ghi DB, nên mọi dòng trong dump đều có object
        # tương ứng trong gương (xem docs/architecture.md, mục Sao lưu).
        steps: list[tuple[str, Callable[[], dict[str, Any]]]] = [
            (
                "db",
                lambda: _db_create(
                    argparse.Namespace(database=None, keep=a.keep, trigger="cli", run_id=None),
                    settings,
                ),
            ),
            (
                "files",
                lambda: _files_create(
                    argparse.Namespace(bucket=a.bucket, prune=a.prune, trigger="cli", run_id=None),
                    settings,
                ),
            ),
        ]
        for name, step in steps:
            print(f"== backup {name} ==")
            try:
                res = step()
            except BackupBusy as exc:
                print(f"LỖI: {exc}", file=sys.stderr)
                worst = max(worst, EXIT_BUSY)
                continue
            except (BackupError, ConfigError) as exc:
                print(f"LỖI: {exc}", file=sys.stderr)
                worst = max(worst, EXIT_FAILED)
                continue
            _print_result(res)
            if res["state"] != "ok":
                worst = max(worst, EXIT_FAILED)
        return worst

    raise AssertionError("lệnh chưa được xử lý")  # argparse đã chặn lệnh lạ


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    a = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if a.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    _load_env(a.env_file or [Path(".env"), Path("deploy/.env")])
    env = dict(os.environ)
    if a.dir:
        env["BACKUP_DIR"] = str(a.dir)
    try:
        settings = BackupSettings.from_env(env)
        return _dispatch(a, settings)
    except ConfigError as exc:
        print(f"LỖI cấu hình: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except BackupBusy as exc:
        print(f"LỖI: {exc}", file=sys.stderr)
        return EXIT_BUSY
    except BackupError as exc:
        print(f"LỖI: {exc}", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
