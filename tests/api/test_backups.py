"""`/admin/backups`: xem lịch sử, bấm tạo backup (khởi chạy CLI ở tiến trình con), hai loại độc lập.

Tiến trình con bị thay bằng bản giả ở hầu hết test (không cần Postgres/S3); một test chạy tiến trình con
thật để kiểm đường khởi chạy + phát hiện thoát lỗi.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest
from fsspec.implementations.memory import MemoryFileSystem
from tests.backup.conftest import EtagMemoryFS, put
from tests.backup.test_backup_db import PG, FakePg

from co2.api import backups as backups_api
from co2.api.config import ApiSettings
from co2.backup import db as dbmod
from co2.backup import files as filesmod
from co2.backup import lock
from co2.backup.config import BackupSettings
from co2.backup.jobs import run_job
from co2.backup.layout import Layout
from co2.backup.status import StatusWriter

pytestmark = pytest.mark.anyio

DB = "/api/v1/admin/backups/db"
FILES = "/api/v1/admin/backups/files"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("BACKUP_KEEP", "BACKUP_BUCKETS", "BACKUP_DATABASES", "BACKUP_WORKERS"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def bk(tmp_path):
    return tmp_path / "bk"


@pytest.fixture
def mem_fs():
    """Kho S3 giả (cùng loại với tests/backup/conftest.py; fixture của conftest đó không thấy được từ đây)."""
    MemoryFileSystem.store.clear()
    MemoryFileSystem.pseudo_dirs[:] = [""]
    yield EtagMemoryFS(skip_instance_cache=True)
    MemoryFileSystem.store.clear()
    MemoryFileSystem.pseudo_dirs[:] = [""]


@pytest.fixture
async def bclient(make_client, dead_engine, bk):
    """Client có cấu hình thư mục backup (Postgres 'tắt': endpoint backup không dùng CSDL)."""
    async with make_client(settings=ApiSettings(backup_dir=str(bk)), engine=dead_engine) as c:
        yield c


@pytest.fixture
def spawned(monkeypatch):
    """Thay `jobs.spawn`/`wait_started`: ghi lại lần gọi, không chạy tiến trình thật."""
    calls = []
    out = SimpleNamespace(calls=calls, outcome="started")

    def fake_spawn(settings, kind, args, *, run_id):
        calls.append((kind, list(args), run_id))
        return SimpleNamespace(pid=1)

    monkeypatch.setattr(backups_api.jobs, "spawn", fake_spawn)
    monkeypatch.setattr(backups_api.jobs, "wait_started", lambda *a, **k: out.outcome)
    return out


def settings_for(bk) -> BackupSettings:
    return BackupSettings(root=bk, keep=7)


# ---------------------------------------------------------------- cấu hình
@pytest.mark.parametrize(
    ("method", "url"), [("get", DB), ("post", DB), ("get", FILES), ("post", FILES)]
)
async def test_unconfigured_backup_dir_is_503(make_client, dead_engine, method, url):
    async with make_client(settings=ApiSettings(), engine=dead_engine) as c:
        r = await getattr(c, method)(url)
    assert r.status_code == 503 and "BACKUP_DIR" in r.json()["detail"]


async def test_unwritable_backup_dir_is_503(make_client, dead_engine, tmp_path):
    blocker = tmp_path / "tep"
    blocker.write_text("x")
    async with make_client(
        settings=ApiSettings(backup_dir=str(blocker / "con")), engine=dead_engine
    ) as c:
        r = await c.get(DB)
    assert r.status_code == 503 and "Không tạo được thư mục backup" in r.json()["detail"]


def test_backup_dir_setting_reads_api_var_then_plain_var():
    assert ApiSettings.from_env({}).backup_dir == ""
    assert ApiSettings.from_env({"BACKUP_DIR": "/b"}).backup_dir == "/b"
    assert ApiSettings.from_env({"BACKUP_DIR": "/b", "API_BACKUP_DIR": "/a"}).backup_dir == "/a"


# ---------------------------------------------------------------- backup DB
async def test_db_list_is_empty_at_first(bclient):
    r = await bclient.get(DB)
    assert r.status_code == 200
    body = r.json()
    assert body["snapshots"] == [] and body["job"] is None
    assert (body["keep"], body["databases"]) == (7, ["co2", "airflow", "mlflow"])
    assert (
        body["disk"]["free_bytes"] > 0 and body["disk"]["total_bytes"] >= body["disk"]["free_bytes"]
    )


async def test_db_list_and_detail_show_snapshot_job_and_verify(bclient, bk, monkeypatch):
    FakePg(monkeypatch)
    s = settings_for(bk)
    for sid in ("20260101T000000Z", "20260102T000000Z"):
        run_job(s, "db", lambda lay, st: dbmod.create_db_backup(s, PG, lay, st), run_id=sid)
    run_job(
        s,
        "db",
        lambda lay, st: dbmod.verify_db_backup(s, PG, lay, st, snapshot_id="20260102T000000Z"),
        op="verify",
    )

    body = (await bclient.get(DB)).json()
    assert [x["id"] for x in body["snapshots"]] == ["20260102T000000Z", "20260101T000000Z"]
    newest = body["snapshots"][0]
    assert [d["name"] for d in newest["databases"]] == ["co2", "airflow"]
    assert newest["skipped"] == ["mlflow"] and newest["total_bytes"] > 0
    assert newest["verify"]["ok"] is True and newest["verify"]["restore_drill"] is True
    assert body["snapshots"][1]["verify"] is None
    assert body["job"]["op"] == "verify" and body["job"]["state"] == "ok"  # lần chạy gần nhất

    one = await bclient.get(f"{DB}/20260101T000000Z")
    assert one.status_code == 200 and one.json()["id"] == "20260101T000000Z"
    assert (await bclient.get(f"{DB}/20250101T000000Z")).status_code == 404
    assert (await bclient.get(f"{DB}/khong-hop-le")).status_code == 422


async def test_db_post_spawns_cli_and_returns_202(bclient, spawned):
    r = await bclient.post(DB)
    assert r.status_code == 202
    body = r.json()
    assert (body["kind"], body["state"]) == ("db", "running")
    assert spawned.calls == [("db", [], body["id"])]


async def test_db_post_is_409_while_a_db_backup_is_running_but_files_is_free(bclient, bk, spawned):
    layout = Layout(bk)
    layout.ensure()
    with lock.locked(layout.lock_file("db"), "db"):
        r = await bclient.post(DB)
        assert r.status_code == 409 and "backup 'db' chạy" in r.json()["detail"]
        assert spawned.calls == []  # không khởi chạy tiến trình thứ hai
        assert (await bclient.post(FILES)).status_code == 202  # loại khác không bị chặn


async def test_post_409_when_child_loses_the_lock_race(bclient, spawned):
    spawned.outcome = "busy"  # tiến trình con thoát với EXIT_BUSY
    assert (await bclient.post(DB)).status_code == 409


async def test_post_500_when_child_dies_on_startup(bclient, spawned):
    spawned.outcome = "failed"
    r = await bclient.post(DB)
    assert r.status_code == 500 and "logs/db-" in r.json()["detail"]


async def test_running_job_progress_and_interrupted_state(bclient, bk):
    layout = Layout(bk)
    layout.ensure()
    w = StatusWriter(layout, "db", "20260101T000000Z", trigger="api", min_interval=0)
    w.start()
    w.update("dump", "pg_dump co2 (1/2)", 40)
    # có ghi "running" nhưng không ai giữ khóa -> interrupted
    job = (await bclient.get(DB)).json()["job"]
    assert (job["state"], job["trigger"], job["progress"]) == ("interrupted", "api", 40.0)
    with lock.locked(layout.lock_file("db"), "db"):
        job = (await bclient.get(DB)).json()["job"]
        assert (job["state"], job["phase"], job["message"]) == (
            "running",
            "dump",
            "pg_dump co2 (1/2)",
        )


# ---------------------------------------------------------------- backup file
async def test_files_list_shows_runs_mirror_and_buckets(bclient, bk, mem_fs):
    s = replace(settings_for(bk), buckets=("raw", "products"))
    put(mem_fs, "raw", "a.nc4", b"aaaa")
    put(mem_fs, "products", "m.tif", b"tif")
    run_job(
        s,
        "files",
        lambda lay, st: filesmod.create_files_backup(s, lay, st, fs=mem_fs, trigger="api"),
        run_id="20260101T000000Z",
    )
    body = (await bclient.get(FILES)).json()
    assert body["buckets"] == [
        "raw",
        "processed",
        "products",
        "models",
    ]  # cấu hình của API (mặc định)
    mirror = {m["bucket"]: m for m in body["mirror"]}
    assert (mirror["raw"]["objects"], mirror["raw"]["bytes"]) == (1, 4)
    assert mirror["products"]["last_sync"] is not None
    assert mirror["models"]["objects"] == 0 and mirror["models"]["last_sync"] is None
    [run] = body["runs"]
    assert (run["id"], run["state"], run["trigger"]) == ("20260101T000000Z", "ok", "api")
    assert run["totals"]["copied"] == 2 and run["buckets"][0]["bucket"] == "raw"
    assert body["job"]["kind"] == "files" and body["job"]["state"] == "ok"

    one = await bclient.get(f"{FILES}/20260101T000000Z")
    assert one.status_code == 200 and one.json()["totals"]["bytes_copied"] == 7
    assert (await bclient.get(f"{FILES}/20250101T000000Z")).status_code == 404
    assert (await bclient.get(f"{FILES}/..%2Fx")).status_code in (404, 422)


async def test_files_post_defaults_pass_no_arguments(bclient, spawned):
    r = await bclient.post(FILES)
    assert r.status_code == 202 and r.json()["kind"] == "files"
    assert spawned.calls[0][:2] == ("files", [])


async def test_files_post_forwards_buckets_and_prune(bclient, spawned):
    r = await bclient.post(FILES, json={"buckets": ["raw", "products"], "prune": True})
    assert r.status_code == 202
    assert spawned.calls[0][1] == ["--bucket", "raw", "--bucket", "products", "--prune"]


@pytest.mark.parametrize(
    "body",
    [
        {"buckets": []},
        {"buckets": ["tmp"]},  # hợp lệ về tên nhưng không nằm trong danh sách sao lưu
        {"buckets": ["../etc"]},
        {"buckets": ["raw", "Bad Name"]},
        {"buckets": "raw"},
    ],
)
async def test_files_post_rejects_bad_buckets(bclient, spawned, body):
    r = await bclient.post(FILES, json=body)
    assert r.status_code == 422
    assert spawned.calls == []


async def test_files_post_honours_configured_bucket_list(bclient, spawned, monkeypatch):
    monkeypatch.setenv("BACKUP_BUCKETS", "raw")
    assert (await bclient.post(FILES, json={"buckets": ["products"]})).status_code == 422
    assert (await bclient.post(FILES, json={"buckets": ["raw"]})).status_code == 202


# ---------------------------------------------------------------- tiến trình con thật
@pytest.mark.slow
async def test_real_child_that_fails_fast_is_reported_as_500_with_log(bclient, bk, monkeypatch):
    """Không mock: khởi chạy `python -m co2.backup db create` thật, Postgres trỏ vào cổng chết nên tiến
    trình con thoát lỗi ngay; API phải báo 500 (không treo, không báo 'đã khởi chạy') và có nhật ký."""
    monkeypatch.setenv("POSTGRES_USER", "u")
    monkeypatch.setenv("POSTGRES_PASSWORD", "pw")
    monkeypatch.setenv("POSTGRES_HOST", "127.0.0.1")
    monkeypatch.setenv("POSTGRES_PORT", "1")
    monkeypatch.setenv("S3_ACCESS_KEY", "k")
    monkeypatch.setenv("S3_SECRET_KEY", "s")
    monkeypatch.setattr(
        backups_api.jobs, "wait_started", _wait_longer(backups_api.jobs.wait_started)
    )
    r = await bclient.post(DB)
    assert r.status_code == 500
    [log] = (bk / "logs").glob("db-*.log")
    text = log.read_text(encoding="utf-8")
    assert "LỖI" in text and "pw" not in text.replace("pwd", "")  # không lộ mật khẩu
    # khóa đã được nhả: lần bấm sau không bị 409
    assert lock.holder(Layout(bk).lock_file("db")) is None


def _wait_longer(real):
    def wait(proc, layout, kind, **kw):
        return real(proc, layout, kind, timeout=60.0)

    return wait
