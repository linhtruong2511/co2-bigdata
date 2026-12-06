"""
Quản lý tác vụ xử lý chạy nền.

Mỗi tác vụ chạy trong MỘT TIẾN TRÌNH RIÊNG (python -m processing.runner <job_id>) để:
  - không chặn FastAPI khi huấn luyện mô hình học sâu (có thể mất hàng chục phút),
  - huỷ được tác vụ (kill tiến trình),
  - lỗi của tác vụ không làm sập dịch vụ API.
Trạng thái lưu trong jobs/<id>/job.json, nhật ký trong jobs/<id>/log.txt.
"""
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .paths import JOB_DIR, ensure_dirs, safe_name

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

JOB_TYPES = {
    "imputation_benchmark": "Đánh giá phương pháp khôi phục dữ liệu thiếu",
    "imputation_run": "Khôi phục dữ liệu thiếu cho trạm",
    "co_model_train": "Huấn luyện mô hình CO → CO2",
    "co_to_co2": "Chuyển đổi CO → CO2 tại trạm",
    "xco2_model_train": "Huấn luyện mô hình XCO2 → CO2",
    "xco2_to_co2": "Chuyển đổi XCO2 → CO2 theo vùng",
    "co2_map": "Nội suy bản đồ CO2 mặt đất",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def job_path(job_id: str) -> str:
    return os.path.join(JOB_DIR, safe_name(job_id))


def _write(job_id: str, data: Dict[str, Any]) -> None:
    p = os.path.join(job_path(job_id), "job.json")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, default=str)
    os.replace(tmp, p)


def read_job(job_id: str) -> Optional[Dict[str, Any]]:
    p = os.path.join(job_path(job_id), "job.json")
    if not os.path.exists(p):
        return None
    for _ in range(5):
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except json.JSONDecodeError:
            time.sleep(0.05)
    return None


def update_job(job_id: str, **fields: Any) -> Dict[str, Any]:
    data = read_job(job_id) or {}
    data.update(fields)
    data["updated_at"] = _now()
    _write(job_id, data)
    return data


_PROCS: Dict[int, subprocess.Popen] = {}


def _pid_alive(pid: Optional[int]) -> bool:
    if not pid:
        return False
    proc = _PROCS.get(pid)
    if proc is not None and proc.poll() is not None:   # thu hồi tiến trình đã kết thúc (tránh zombie)
        _PROCS.pop(pid, None)
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    # tiến trình zombie (đã kết thúc nhưng chưa được thu hồi) coi như đã chết
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split()[2] != "Z"
    except Exception:
        return True


def _refresh(job: Dict[str, Any]) -> Dict[str, Any]:
    """Tác vụ 'running' mà tiến trình đã chết (vd. container khởi động lại) → đánh dấu lỗi."""
    if job.get("status") in ("queued", "running") and not _pid_alive(job.get("pid")):
        started = job.get("started_at") or job.get("created_at")
        try:
            age = time.time() - datetime.fromisoformat(started).timestamp()
        except Exception:
            age = 999
        if age > 15:
            job = update_job(job["id"], status="failed",
                             error="Tiến trình xử lý đã dừng bất thường (container khởi động lại hoặc hết bộ nhớ).",
                             finished_at=_now())
    return job


def create_job(job_type: str, params: Dict[str, Any], user: str = "admin") -> Dict[str, Any]:
    if job_type not in JOB_TYPES:
        raise ValueError(f"Loại tác vụ không hợp lệ: {job_type}")
    ensure_dirs()
    job_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    os.makedirs(job_path(job_id), exist_ok=True)
    job = {"id": job_id, "type": job_type, "type_label": JOB_TYPES[job_type], "params": params,
           "status": "queued", "progress": 0, "message": "Đang chờ khởi chạy", "user": user,
           "created_at": _now(), "updated_at": _now(), "files": [], "result": None, "error": None}
    _write(job_id, job)
    log = open(os.path.join(job_path(job_id), "log.txt"), "ab")
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    proc = subprocess.Popen([sys.executable, "-m", "processing.runner", job_id], cwd=APP_ROOT,
                            stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=True)
    _PROCS[proc.pid] = proc
    return update_job(job_id, pid=proc.pid)


def list_jobs(limit: int = 100) -> List[Dict[str, Any]]:
    ensure_dirs()
    ids = sorted(os.listdir(JOB_DIR), reverse=True)[:limit]
    out = []
    for i in ids:
        j = read_job(i)
        if j:
            out.append(_refresh(j))
    return out


def get_job(job_id: str) -> Optional[Dict[str, Any]]:
    j = read_job(job_id)
    return _refresh(j) if j else None


def read_log(job_id: str, tail: int = 400) -> str:
    p = os.path.join(job_path(job_id), "log.txt")
    if not os.path.exists(p):
        return ""
    with open(p, encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    return "".join(lines[-tail:])


def cancel_job(job_id: str) -> Dict[str, Any]:
    j = read_job(job_id)
    if not j:
        raise KeyError(job_id)
    if j.get("status") in ("queued", "running") and _pid_alive(j.get("pid")):
        try:
            os.killpg(os.getpgid(j["pid"]), signal.SIGTERM)
        except Exception:
            try:
                os.kill(j["pid"], signal.SIGTERM)
            except Exception:
                pass
    return update_job(job_id, status="cancelled", message="Đã huỷ bởi quản trị viên", finished_at=_now())


def delete_job(job_id: str) -> None:
    import shutil
    j = read_job(job_id)
    if j and j.get("status") in ("queued", "running") and _pid_alive(j.get("pid")):
        cancel_job(job_id)
    shutil.rmtree(job_path(job_id), ignore_errors=True)


class JobContext:
    """Đối tượng truyền cho hàm xử lý: ghi tiến độ, nhật ký, đăng ký file kết quả."""

    def __init__(self, job_id: str):
        self.id = job_id
        self.dir = job_path(job_id)
        self.files: List[Dict[str, Any]] = []

    def log(self, msg: str) -> None:
        print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)

    def progress(self, pct: float, message: str = "") -> None:
        update_job(self.id, progress=int(max(0, min(100, pct))), message=message)
        if message:
            self.log(message)

    def out(self, name: str) -> str:
        return os.path.join(self.dir, safe_name(name))

    def add_file(self, name: str, label: str = "", kind: str = "") -> None:
        p = self.out(name)
        if not os.path.exists(p):
            return
        if not kind:
            ext = name.rsplit(".", 1)[-1].lower()
            kind = {"csv": "table", "tif": "raster", "png": "image", "geojson": "vector",
                    "json": "json", "txt": "text"}.get(ext, "file")
        self.files = [f for f in self.files if f["name"] != name]
        self.files.append({"name": name, "label": label or name, "kind": kind,
                           "size": os.path.getsize(p)})
        update_job(self.id, files=self.files)
