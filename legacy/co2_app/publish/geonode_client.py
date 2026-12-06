import os
import requests
from typing import Any, Dict, Optional

GEONODE_INTERNAL_URL = os.getenv("GEONODE_INTERNAL_URL", "http://django:8000").rstrip("/")

def upload_to_geonode(
    file_path: str,
    layer_name: str,
    sessionid: str,
    csrftoken: str,
    display_title: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Uploads a spatial file (.tif or .geojson) to GeoNode's official Importer API (/uploads/upload).
    Forwards user's sessionid and csrftoken so the dataset belongs to the active user.
    The multipart filename matches layer_name so GeoNode registers the dataset with the user-defined name.
    """
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"File not found: {file_path}")

    upload_url = f"{GEONODE_INTERNAL_URL}/uploads/upload"
    ext = os.path.splitext(file_path)[1]
    upload_filename = f"{layer_name}{ext}"

    headers = {
        "X-CSRFToken": csrftoken or "",
        "Referer": f"{GEONODE_INTERNAL_URL}/",
    }
    cookies = {
        "sessionid": sessionid or "",
        "csrftoken": csrftoken or "",
    }

    data = {
        "store_spatial_files": "true",
        "skip_existing_layers": "false",
        "action": "upload",
    }

    content_type = "image/tiff" if ext.lower() in (".tif", ".tiff") else "application/geo+json"

    with open(file_path, "rb") as f:
        files = {
            "base_file": (upload_filename, f, content_type)
        }
        resp = requests.post(
            upload_url,
            headers=headers,
            cookies=cookies,
            data=data,
            files=files,
            timeout=60,
        )

    if resp.status_code not in (200, 201):
        raise RuntimeError(
            f"GeoNode Importer error (HTTP {resp.status_code}): {resp.text[:300]}"
        )

    res_data = resp.json()
    execution_id = res_data.get("execution_id")
    if not execution_id:
        raise ValueError("GeoNode upload succeeded but returned no execution_id")

    return {
        "status": "submitted",
        "execution_id": str(execution_id),
        "layer_name": layer_name,
        "display_title": display_title,
    }

def check_execution_status(
    execution_id: str,
    sessionid: str,
    csrftoken: str,
    layer_name: Optional[str] = None,
    display_title: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Polls GeoNode execution status via GET /api/v2/executionrequest/{execution_id}.
    Returns normalized status, progress percentage, and final dataset URLs.
    When execution is finished and display_title is provided, updates dataset title via PATCH /api/v2/datasets/{resource_id}/.
    """
    status_url = f"{GEONODE_INTERNAL_URL}/api/v2/executionrequest/{execution_id}"
    headers = {
        "X-CSRFToken": csrftoken or "",
        "Referer": f"{GEONODE_INTERNAL_URL}/",
    }
    cookies = {
        "sessionid": sessionid or "",
        "csrftoken": csrftoken or "",
    }

    resp = requests.get(status_url, headers=headers, cookies=cookies, timeout=15)
    if resp.status_code != 200:
        return {
            "execution_id": execution_id,
            "status": "failed",
            "progress_percent": 0,
            "step_message": f"Lỗi kết nối GeoNode: HTTP {resp.status_code}",
            "error": resp.text[:300],
        }

    raw = resp.json()
    req_data = raw.get("request", raw)
    status = req_data.get("status", "running")
    raw_step = str(req_data.get("step", ""))
    log = req_data.get("log")

    # Map raw step to user-friendly Vietnamese text
    step_message = "Đang xử lý nạp dữ liệu..."
    progress_percent = 50

    if status == "ready":
        step_message = "Đã xếp hàng đợi xử lý..."
        progress_percent = 30
    elif status == "running":
        progress_percent = 70
        if "geoserver" in raw_step.lower() or "import" in raw_step.lower():
            step_message = "Đang đăng ký Layer lên GeoServer WMS/WCS..."
            progress_percent = 85
        elif "style" in raw_step.lower():
            step_message = "Đang áp dụng style màu bản đồ..."
            progress_percent = 90
        else:
            step_message = "Đang trích xuất dữ liệu không gian..."
    elif status == "finished":
        step_message = "Xuất bản thành công lên GeoNode!"
        progress_percent = 100
    elif status == "failed":
        step_message = "Xuất bản thất bại."
        progress_percent = 0

    resource_id = None
    detail_url = None
    output_params = req_data.get("output_params")
    if isinstance(output_params, dict):
        resources = output_params.get("resources", [])
        if resources and isinstance(resources, list) and len(resources) > 0:
            resource_id = resources[0].get("id")
            detail_url = resources[0].get("detail_url")
    if not resource_id and req_data.get("geonode_resource"):
        res_val = req_data.get("geonode_resource")
        if isinstance(res_val, dict):
            resource_id = res_val.get("id")
        elif isinstance(res_val, (int, str)):
            resource_id = res_val

    # If execution finished, patch display title if requested
    if status == "finished" and display_title and resource_id:
        try:
            patch_url = f"{GEONODE_INTERNAL_URL}/api/v2/datasets/{resource_id}/"
            patch_headers = {
                "X-CSRFToken": csrftoken or "",
                "Referer": f"{GEONODE_INTERNAL_URL}/",
                "Content-Type": "application/json",
            }
            requests.patch(
                patch_url,
                headers=patch_headers,
                cookies=cookies,
                json={"title": display_title},
                timeout=10,
            )
        except Exception as e:
            # Non-blocking error if PATCH fails
            pass

    resolved_layer = layer_name or (str(resource_id) if resource_id else execution_id)
    dataset_url = detail_url or f"/catalogue/#/dataset/{resolved_layer}"
    wms_url = f"http://localhost/geoserver/geonode/wms?service=WMS&version=1.3.0&request=GetMap&layers=geonode:{resolved_layer}"

    return {
        "execution_id": execution_id,
        "status": status,
        "progress_percent": progress_percent,
        "step_message": step_message,
        "layer_name": resolved_layer,
        "resource_id": resource_id,
        "dataset_url": dataset_url,
        "wms_url": wms_url,
        "error": log if status == "failed" else None,
    }
