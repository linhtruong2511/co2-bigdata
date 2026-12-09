# CO2 Desktop Launcher (Windows)

Ứng dụng giao diện nhỏ dùng `Tkinter` để kiểm tra môi trường Windows/Docker, cấu hình `deploy/.env`, khởi tạo dữ liệu (từ bản sao lưu `co2.backup` hoặc khởi tạo trắng) và điều khiển stack Docker Compose mà **không đính kèm sẵn dữ liệu** trong bộ cài.

## Chạy từ mã nguồn (dev)

```powershell
.venv\Scripts\python -m desktop
# Hoặc chỉ định thư mục dự án:
.venv\Scripts\python -m desktop --repo D:\Research\BigData\AirFlow
```

## Nạp dữ liệu vệ tinh từ thư mục trên máy (Tab 6)

Sau khi bật hệ thống ở Tab 4, Tab 6 nạp tệp OCO-2 (`.nc4`) và GOSAT-2 (`.h5`) có sẵn trên máy: chọn thư mục (quét cả thư mục con), tùy chọn lọc theo nguồn, khoảng ngày, số tệp tối đa, ghi đè phiên bản, nạp lại tệp `REJECTED`, và xử lý luôn thành lưới ngày + tháng. Nút **Quét thử** chỉ liệt kê tệp sẽ nạp (không ghi gì); nút **Nạp vào hệ thống** tải tệp lên bucket `raw` và đăng ký vào CSDL. Nạp lại cùng thư mục là an toàn: tệp đã có bị bỏ qua. Bên dưới là lệnh `python -m co2.ingestion local` chạy trong container `dask-worker` (thư mục máy được gắn chỉ đọc); chi tiết ở `docs/session.md`.

## Kiểm thử đơn vị (không cần Docker)

```powershell
.venv\Scripts\python -m pytest tests/desktop -v
```

## Đóng gói `.exe` cho Windows

Cài `pyinstaller` (không bắt buộc cài vào môi trường chạy stack):

```powershell
.venv\Scripts\python -m pip install pyinstaller
powershell -ExecutionPolicy Bypass -File desktop\build_exe.ps1
```

Tệp xuất ra nằm tại `desktop/dist/CO2Launcher.exe` (đã nằm trong `.gitignore` và `.dockerignore`).
Nếu đặt `CO2Launcher.exe` bên ngoài thư mục dự án, hãy chọn thư mục chứa `deploy/docker-compose.yml` ở thanh trên cùng khi mở ứng dụng.
