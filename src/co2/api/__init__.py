"""M6 – API (`/api/v1`): cửa ngõ duy nhất ra ngoài của nền tảng.

Quy ước phụ thuộc (kiểm bởi `tests/test_package_layout.py`): `co2.api` được import `co2.storage`
và `co2.domain`, nhưng **không module nào khác import `co2.api`**. Cần extra `api` của
`pyproject.toml`; import gói này không được kéo `h5py`/`earthaccess`/`distributed`.

Điểm vào: `python -m co2.api` (uvicorn) hoặc `co2.api.app.create_app()`.
"""
