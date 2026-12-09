"""Sao lưu dữ liệu nền tảng: hai loại độc lập, cùng ghi vào một thư mục `BACKUP_DIR`.

- **Backup DB** (`co2.backup.db`): snapshot `pg_dump` của Postgres (`co2`, `airflow`, `mlflow`), mỗi lần một
  thư mục có phiên bản, giữ N bản gần nhất.
- **Backup file** (`co2.backup.files`): gương **tăng dần** của các bucket S3 (`raw`, `processed`, `products`,
  `models`), chỉ chép object mới hoặc đã đổi.

Điều khiển bằng CLI `python -m co2.backup ...` hoặc API `/admin/backups/*` (API chỉ khởi chạy đúng CLI đó
trong một tiến trình con). Package chỉ phụ thuộc `co2.storage`, không import `ingestion`, `processing`,
`orchestration` hay `api` (có test); `co2.api.backups` mới được import package này.

Chi tiết thiết kế: `docs/architecture.md` (mục "Sao lưu").
"""
