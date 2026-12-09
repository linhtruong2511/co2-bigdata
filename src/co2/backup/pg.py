"""Gọi công cụ PostgreSQL (`pg_dump`, `pg_restore`) và vài truy vấn quản trị.

Mật khẩu chỉ đi qua biến môi trường `PGPASSWORD` của tiến trình con, **không** vào dòng lệnh hay nhật ký.
`pg_dump` phải **cùng major** với server (image `api` cài `postgresql-client-15` cho server 15): dump từ
client mới hơn có thể không khôi phục được vào server cũ hơn.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from pathlib import Path

import psycopg
from psycopg import sql

from co2.backup.config import check_database_name
from co2.backup.errors import BackupError
from co2.storage.config import PostgresSettings

log = logging.getLogger(__name__)

MAINTENANCE_DB = "postgres"

# Bảng đếm dòng trong manifest để so khi diễn tập khôi phục (chỉ CSDL `co2`).
COUNTED_DB = "co2"
COUNTED_TABLES = ("raw_files", "processing_runs", "products", "stations", "users")


def tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise BackupError(
            f"Không tìm thấy '{name}'. Chạy trong container api (đã cài postgresql-client) hoặc "
            "cài PostgreSQL client cùng major với server."
        )
    return path


def pg_env(pg: PostgresSettings) -> dict[str, str]:
    env = dict(os.environ)
    env["PGPASSWORD"] = pg.password
    env["PGCONNECT_TIMEOUT"] = "10"
    return env


def _conn_args(pg: PostgresSettings) -> list[str]:
    return ["-h", pg.host, "-p", str(pg.port), "-U", pg.user]


def client_version(binary: str = "pg_dump") -> str:
    out = subprocess.run(
        [tool(binary), "--version"], capture_output=True, text=True, check=False
    ).stdout.strip()
    return out or "?"


def _major(version_text: str) -> int | None:
    """`pg_dump (PostgreSQL) 15.14 (Debian 15.14-0+deb12u1)` -> 15 (lấy số đứng sau `(PostgreSQL)`)."""
    m = re.search(r"\(PostgreSQL\)\s+(\d+)", version_text) or re.search(r"(\d+)\.\d+", version_text)
    return int(m.group(1)) if m else None


def connect(pg: PostgresSettings, dbname: str = MAINTENANCE_DB, *, autocommit: bool = True):
    return psycopg.connect(
        host=pg.host,
        port=pg.port,
        user=pg.user,
        password=pg.password,
        dbname=dbname,
        connect_timeout=10,
        autocommit=autocommit,
    )


def server_version(pg: PostgresSettings) -> tuple[int, str]:
    """(major, chuỗi phiên bản đầy đủ) của server."""
    try:
        with connect(pg) as conn:
            num = conn.info.server_version  # vd 150013
            return num // 10000, f"{num // 10000}.{num % 10000}"
    except psycopg.Error as exc:
        raise BackupError(f"Không kết nối được Postgres: {type(exc).__name__}") from exc


def check_client(pg: PostgresSettings) -> tuple[int, str]:
    """Kiểm `pg_dump` có sẵn và không cũ hơn server. Trả (major server, phiên bản server).

    Client mới hơn chỉ cảnh báo (dump được, nhưng khôi phục vào server này có thể lỗi)."""
    major, version = server_version(pg)
    client = client_version("pg_dump")
    cmajor = _major(client)
    if cmajor is not None and cmajor < major:
        raise BackupError(f"{client} cũ hơn server PostgreSQL {version}: cần client >= {major}")
    if cmajor is not None and cmajor > major:
        log.warning(
            "%s mới hơn server %s: dump được nhưng khôi phục có thể lỗi; nên dùng client %s",
            client,
            version,
            major,
        )
    return major, version


def _run(cmd: list[str], pg: PostgresSettings, what: str) -> None:
    proc = subprocess.run(cmd, env=pg_env(pg), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        tail = "\n".join((proc.stderr or proc.stdout or "").strip().splitlines()[-12:])
        raise BackupError(f"{what} lỗi (mã {proc.returncode}):\n{tail}")


def list_databases(pg: PostgresSettings) -> set[str]:
    with connect(pg) as conn:
        rows = conn.execute("SELECT datname FROM pg_database WHERE NOT datistemplate").fetchall()
    return {r[0] for r in rows}


def dump_database(pg: PostgresSettings, dbname: str, out: Path) -> None:
    """`pg_dump -Fc` (nén, dùng được với `pg_restore`); không ghi chủ sở hữu/quyền để khôi phục
    được dưới tài khoản khác."""
    check_database_name(dbname)
    _run(
        [
            tool("pg_dump"),
            "--format=custom",
            "--no-owner",
            "--no-privileges",
            *_conn_args(pg),
            "--dbname",
            dbname,
            "--file",
            str(out),
        ],
        pg,
        f"pg_dump {dbname}",
    )


def create_database(pg: PostgresSettings, name: str) -> None:
    check_database_name(name)
    with connect(pg) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


def drop_database(pg: PostgresSettings, name: str) -> None:
    """Xóa CSDL, đuổi các kết nối đang mở (`WITH (FORCE)`, PostgreSQL >= 13)."""
    check_database_name(name)
    with connect(pg) as conn:
        conn.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        )


def restore_database(pg: PostgresSettings, dbname: str, dump: Path) -> None:
    """`pg_restore` vào CSDL **đã tồn tại và còn trống** (do `create_database` vừa tạo)."""
    check_database_name(dbname)
    _run(
        [
            tool("pg_restore"),
            "--no-owner",
            "--no-privileges",
            "--exit-on-error",
            *_conn_args(pg),
            "--dbname",
            dbname,
            str(dump),
        ],
        pg,
        f"pg_restore {dbname}",
    )


def has_extension(pg: PostgresSettings, dbname: str, extension: str) -> bool:
    with connect(pg, dbname) as conn:
        row = conn.execute("SELECT 1 FROM pg_extension WHERE extname = %s", (extension,)).fetchone()
    return row is not None


def table_counts(
    pg: PostgresSettings, dbname: str, tables: tuple[str, ...] = COUNTED_TABLES
) -> dict[str, int | None]:
    """Số dòng từng bảng (None nếu bảng chưa tồn tại). Tên bảng là hằng của ta, vẫn đi qua `Identifier`."""
    out: dict[str, int | None] = {}
    with connect(pg, dbname) as conn:
        for t in tables:
            exists = conn.execute("SELECT to_regclass(%s)", (t,)).fetchone()[0]
            if exists is None:
                out[t] = None
                continue
            out[t] = conn.execute(
                sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(t))
            ).fetchone()[0]
    return out
