"""Phân hệ Xử lý dữ liệu CO2 (port từ `legacy/co2_app/processing`, giữ nguyên hợp đồng API cho giao diện).

Khác `co2.processing` (M4: QC → lưới từ RAW vệ tinh): đây là quy trình nghiên cứu của báo cáo TNMT
(khôi phục dữ liệu trạm, CO → CO2, XCO2 → CO2, nội suy bản đồ CO2 mặt đất), chạy theo tác vụ nền
trong tiến trình con và lưu file ở thư mục cục bộ (`ANALYSIS_DIR`, xem `paths`).

Quy ước phụ thuộc: chỉ import `co2.storage` và `co2.domain`; **không** import `co2.api`,
`co2.ingestion`, `co2.processing`, `co2.orchestration` (có test). Thư viện nặng (scikit-learn,
PyTorch…) chỉ import bên trong hàm xử lý để API không phải tải chúng.
"""
