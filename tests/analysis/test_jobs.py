"""Tác vụ nền: vòng đời job, runner, huỷ, và nhận diện tiến trình chết (không dùng os.kill(pid, 0) trên Windows)."""

from __future__ import annotations

import subprocess
import sys
import time

import pytest

from co2.analysis import jobs, runner
from co2.analysis.paths import safe_name


def _new_job(job_type="imputation_run", params=None):
    """Tạo job.json như `create_job` nhưng KHÔNG chạy tiến trình con."""
    jid = "20260101-000000-abc123"
    import os

    os.makedirs(jobs.job_path(jid), exist_ok=True)
    jobs._write(
        jid,
        {
            "id": jid,
            "type": job_type,
            "type_label": jobs.JOB_TYPES[job_type],
            "params": params or {},
            "status": "queued",
            "progress": 0,
            "files": [],
            "result": None,
            "error": None,
        },
    )
    return jid


def test_runner_success_records_result_and_files(monkeypatch):
    jid = _new_job()

    def handler(ctx, params):
        ctx.progress(50, "nửa chừng")
        with open(
            ctx.out("kq.csv"), "w", encoding="utf-8", newline="\n"
        ) as f:  # 8 byte trên mọi HĐH
            f.write("a,b\n1,2\n")
        ctx.add_file("kq.csv", "Kết quả")
        return {"n": 1}

    monkeypatch.setattr(runner, "_dispatch", lambda t: handler)
    assert runner.main(jid) == 0
    j = jobs.read_job(jid)
    assert j["status"] == "completed" and j["progress"] == 100 and j["result"] == {"n": 1}
    assert j["files"] == [{"name": "kq.csv", "label": "Kết quả", "kind": "table", "size": 8}]
    assert j["started_at"] and j["finished_at"] and "duration_s" in j


def test_runner_failure_is_recorded(monkeypatch):
    jid = _new_job()

    def boom(ctx, params):
        raise ValueError("hỏng")

    monkeypatch.setattr(runner, "_dispatch", lambda t: boom)
    assert runner.main(jid) == 2
    j = jobs.read_job(jid)
    assert j["status"] == "failed" and j["error"] == "ValueError: hỏng"


def test_runner_unknown_job():
    assert runner.main("khong-co") == 1


def test_add_file_ignores_missing_and_dedupes():
    jid = _new_job()
    ctx = jobs.JobContext(jid)
    ctx.add_file("khong_co.png")
    assert ctx.files == []
    for _ in range(2):
        with open(ctx.out("a.png"), "wb") as f:
            f.write(b"x")
        ctx.add_file("a.png")
    assert [f["name"] for f in ctx.files] == ["a.png"] and ctx.files[0]["kind"] == "image"


def test_create_job_rejects_unknown_type():
    with pytest.raises(ValueError):
        jobs.create_job("xyz", {})


def test_create_job_spawns_real_subprocess_and_failure_is_reported():
    """Tiến trình con thật: loại tác vụ chưa port (module chưa có) phải kết thúc `failed`, không treo."""
    assert (
        "co_to_co2" not in jobs.IMPLEMENTED_JOB_TYPES
    )  # nếu đã port thì đổi sang loại khác chưa port
    j = jobs.create_job("co_to_co2", {}, user="tester")
    assert j["status"] in ("queued", "running", "failed") and j["pid"]
    deadline = time.time() + 60
    while time.time() < deadline:
        cur = jobs.get_job(j["id"])
        if cur["status"] in ("failed", "completed"):
            break
        time.sleep(0.3)
    assert cur["status"] == "failed", cur
    assert "ModuleNotFoundError" in cur["error"] or "ImportError" in cur["error"]
    assert "Traceback" in jobs.read_log(j["id"])


def test_pid_alive_for_dead_and_running_process():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert jobs._pid_alive(p.pid) is True  # tiến trình ngoài `_PROCS`
        jobs._kill(p.pid)
        p.wait(timeout=15)
        assert jobs._pid_alive(p.pid) is False
    finally:
        if p.poll() is None:
            p.kill()
    assert jobs._pid_alive(None) is False and jobs._pid_alive(0) is False


def test_cancel_marks_cancelled_and_kills():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        jid = _new_job()
        jobs.update_job(jid, status="running", pid=p.pid)
        out = jobs.cancel_job(jid)
        assert out["status"] == "cancelled"
        p.wait(timeout=15)
    finally:
        if p.poll() is None:
            p.kill()


def test_refresh_marks_dead_running_job_failed():
    jid = _new_job()
    jobs.update_job(
        jid, status="running", pid=2**22 + 12345, started_at="2020-01-01T00:00:00+00:00"
    )
    assert jobs.get_job(jid)["status"] == "failed"


def test_cancel_unknown():
    with pytest.raises(KeyError):
        jobs.cancel_job("khong-co")


def test_job_path_blocks_traversal():
    assert jobs.job_path("../../x").endswith("x")
    with pytest.raises(ValueError):
        safe_name("..")
