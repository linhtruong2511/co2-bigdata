"""
Kho mô hình đã huấn luyện (pretrained).

models/<model_id>/
    meta.json      – nhiệm vụ, phương pháp, khoá dữ liệu, tham số, chỉ số đánh giá, thời điểm huấn luyện
    model.joblib   – mô hình sklearn / mạng PyTorch nhỏ (ResMLP, FT-Transformer, MLP)
    pypots/        – mô hình PyPOTS (BRITS, SAITS) lưu bằng model.save()

Quy tắc dùng lại: tác vụ tính `key` từ (phương pháp + dữ liệu + siêu tham số). Nếu đã có mô hình
cùng key và người dùng không yêu cầu huấn luyện lại → nạp mô hình cũ; ngược lại → huấn luyện & lưu.
"""

import hashlib
import json
import os
import shutil
from datetime import UTC, datetime
from typing import Any

from .paths import model_dir, safe_name


def make_key(**parts: Any) -> str:
    raw = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _dir(model_id: str) -> str:
    return os.path.join(model_dir(), safe_name(model_id))


def list_models(task: str | None = None) -> list[dict[str, Any]]:
    root = model_dir()
    os.makedirs(root, exist_ok=True)
    out = []
    for mid in sorted(os.listdir(root), reverse=True):
        p = os.path.join(root, mid, "meta.json")
        if not os.path.exists(p):
            continue
        try:
            with open(p, encoding="utf-8") as f:
                m = json.load(f)
        except (
            OSError,
            ValueError,
        ):  # meta.json hỏng/đang ghi dở: bỏ qua mô hình đó, không làm hỏng danh sách
            continue
        if task and m.get("task") != task:
            continue
        size = 0
        for base, _, files in os.walk(os.path.join(root, mid)):
            size += sum(os.path.getsize(os.path.join(base, x)) for x in files)
        m["size"] = size
        out.append(m)
    return out


def find(task: str, key: str) -> dict[str, Any] | None:
    for m in list_models(task):
        if m.get("key") == key and m.get("complete"):
            return m
    return None


def new_model_dir(task: str, method: str, key: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    slug = "".join(ch if ch.isalnum() else "-" for ch in method)[:24].strip("-")
    mid = f"{task}-{slug}-{stamp}-{key[:6]}"
    os.makedirs(_dir(mid), exist_ok=True)
    return mid


def model_path(model_id: str, name: str = "") -> str:
    return os.path.join(_dir(model_id), name) if name else _dir(model_id)


def save_meta(model_id: str, meta: dict[str, Any]) -> dict[str, Any]:
    meta = dict(meta)
    meta["id"] = model_id
    meta.setdefault("created_at", datetime.now(UTC).isoformat())
    meta["complete"] = True
    with open(os.path.join(_dir(model_id), "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2, default=str)
    return meta


def get_meta(model_id: str) -> dict[str, Any] | None:
    p = os.path.join(_dir(model_id), "meta.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save_object(model_id: str, obj: Any, name: str = "model.joblib") -> None:
    import joblib

    joblib.dump(obj, os.path.join(_dir(model_id), name), compress=3)


def load_object(model_id: str, name: str = "model.joblib") -> Any:
    import joblib

    return joblib.load(os.path.join(_dir(model_id), name))


def delete_model(model_id: str) -> None:
    shutil.rmtree(_dir(model_id), ignore_errors=True)
