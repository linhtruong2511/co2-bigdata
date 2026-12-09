"""Fixture dùng chung cho test `desktop.core`: repo giả, cây backup giả, Popen/Runner giả (không cần Docker)."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import threading
from pathlib import Path

import pytest

REAL_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(tmp_path) -> Path:
    """Repo giả chỉ có `deploy/.env.example` thật và `deploy/docker-compose.yml` rỗng."""
    root = tmp_path / "repo"
    (root / "deploy").mkdir(parents=True)
    example = (REAL_ROOT / "deploy" / ".env.example").read_bytes()
    (root / "deploy" / ".env.example").write_bytes(example)
    (root / "deploy" / "docker-compose.yml").write_text("name: co2-platform\nservices: {}\n")
    return root


# ---------------------------------------------------------------- cây backup giả
def _write_snapshot(db_root: Path, sid: str, dbs: dict[str, bytes], *, skip_files=(), extra=None):
    d = db_root / sid
    d.mkdir(parents=True)
    entries = []
    for name, data in dbs.items():
        if name not in skip_files:
            (d / f"{name}.dump").write_bytes(data)
        entries.append(
            {
                "name": name,
                "file": f"{name}.dump",
                "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        )
    manifest = {
        "version": 1,
        "id": sid,
        "created_at": "2026-12-08T10:00:00+00:00",
        "server_version": "15.8",
        "databases": entries,
        "skipped": ["mlflow"],
        "total_bytes": sum(len(v) for v in dbs.values()),
        **(extra or {}),
    }
    (d / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return d


@pytest.fixture
def make_backup(tmp_path):
    """Dựng thư mục backup theo bố cục `co2.backup`; trả `Path` gốc.

    Tham số: `snapshots` {id: {tên_csdl: bytes}}, `buckets` {bucket: {key: bytes}} (có cả chỉ mục + gương),
    `index_only` {bucket: {key: size}} (chỉ mục không có tệp trên đĩa).
    """

    def build(snapshots=None, buckets=None, index_only=None, name="backup") -> Path:
        root = tmp_path / name
        (root / "db").mkdir(parents=True)
        for sid, dbs in (snapshots or {}).items():
            _write_snapshot(root / "db", sid, dbs)
        index_dir = root / "files" / "index"
        index_dir.mkdir(parents=True)
        for bucket, objects in (buckets or {}).items():
            lines = []
            for key, data in objects.items():
                f = root / "files" / "mirror" / bucket / key
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(data)
                lines.append(json.dumps({"key": key, "size": len(data), "etag": "x"}))
            (index_dir / f"{bucket}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        for bucket, objects in (index_only or {}).items():
            lines = [json.dumps({"key": k, "size": v, "etag": "x"}) for k, v in objects.items()]
            (index_dir / f"{bucket}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return root

    return build


# ---------------------------------------------------------------- Popen giả
class FakePopen:
    """Thay `subprocess.Popen`: đầu ra dựng sẵn; `block=True` thì `wait()` treo đến khi `terminate()`/`kill()`."""

    def __init__(self, cmd, *, out="", err="", rc=0, block=False, **kwargs):
        self.cmd = list(cmd)
        self.kwargs = kwargs
        self.stdout = io.StringIO(out)
        self.stderr = io.StringIO(err)
        self.stdin = _FakeStdin() if kwargs.get("stdin") == subprocess.PIPE else None
        self._rc = rc
        self.returncode = None
        self._done = threading.Event()
        if not block:
            self._done.set()
        self.terminated = False
        self.killed = False

    def poll(self):
        return self._rc if self._done.is_set() else None

    def wait(self, timeout=None):
        self._done.wait(timeout)
        self.returncode = self._rc
        return self.returncode

    def terminate(self):
        self.terminated = True
        self._rc = -15
        self._done.set()

    def kill(self):
        self.killed = True
        self._rc = -9
        self._done.set()


class _FakeStdin:
    def __init__(self):
        self.data = ""
        self.closed = False

    def write(self, text):
        self.data += text

    def flush(self):
        pass

    def close(self):
        self.closed = True


@pytest.fixture
def popen_factory():
    """Tạo hàm `popen` giả: `script` là danh sách `dict(out=, err=, rc=, block=)` trả lần lượt (hoặc một dict dùng mãi)."""

    def make(script):
        made: list[FakePopen] = []
        queue = list(script) if isinstance(script, list) else None

        def popen(cmd, **kwargs):
            spec = (queue.pop(0) if queue else {}) if queue is not None else script
            proc = FakePopen(cmd, **spec, **kwargs)
            made.append(proc)
            return proc

        popen.made = made
        return popen

    return make


@pytest.fixture
def make_runner(repo, popen_factory):
    """`ComposeRunner` dùng Popen giả: `make_runner(script)` -> (runner, popen)."""
    from desktop.core.compose import ComposeRunner

    def make(script=None, **kw):
        popen = popen_factory(script if script is not None else {})
        runner = ComposeRunner(
            repo, popen=popen, base_env={"PATH": "x"}, sleep=lambda s: None, **kw
        )
        return runner, popen

    return make


# ---------------------------------------------------------------- Runner giả cho luồng init
class FakeRunner:
    """Thay `ComposeRunner` cho test `init_flow`/`user_setup`: ghi lại mọi lệnh theo thứ tự."""

    def __init__(self, repo_root: Path, *, ps_states=None):
        from desktop.core.compose import CommandResult, ServiceStatus

        self._CommandResult = CommandResult
        self._ServiceStatus = ServiceStatus
        self.repo_root = repo_root
        self.project_dir = repo_root / "deploy"
        self.calls: list[tuple] = []
        self.cancelled = False
        self.results: dict[str, list] = {}  # khóa "up"/"run_once"/"exec"/"stop" -> kết quả tuần tự
        self.running = list(ps_states or [])
        self.wait_result = None
        self.cancel_after: str | None = None

    # --- cấu hình kết quả
    def queue(self, kind: str, *results):
        self.results.setdefault(kind, []).extend(results)

    def _next(self, kind: str):
        queue = self.results.get(kind)
        res = queue.pop(0) if queue else self._CommandResult(0)
        if self.cancel_after == kind:
            self.cancelled = True
        return res

    # --- API giống ComposeRunner
    def reset_cancel(self):
        self.cancelled = False

    def cancel(self):
        self.cancelled = True

    def ps(self, **kw):
        self.calls.append(("ps",))
        return [self._ServiceStatus(service=s, state="running") for s in self.running]

    def up(self, **kw):
        self.calls.append(("up", kw))
        return self._next("up")

    def stop(self, services=None, **kw):
        self.calls.append(("stop", list(services or [])))
        return self._next("stop")

    def exec_cmd(self, service, command, **kw):
        self.calls.append(("exec", service, list(command), kw))
        return self._next("exec")

    def run_once(self, service, command, **kw):
        self.calls.append(("run_once", service, list(command), kw))
        return self._next("run_once")

    def wait_for_services(self, **kw):
        from desktop.core.compose import WaitResult

        self.calls.append(("wait", kw))
        return self.wait_result or WaitResult(True, "ok")

    def kinds(self) -> list[str]:
        return [c[0] for c in self.calls]


@pytest.fixture
def fake_runner(repo):
    return FakeRunner(repo)
