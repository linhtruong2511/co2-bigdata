"""M5 – Chiết xuất XCO2: nội suy lưới thưa thành bản đồ liên tục + độ bất định.

Hiện có baseline IDW (``idw``), kiểm định chéo theo khối không gian (``evaluate``) và sinh COG +
đăng ký ``products`` cho lưới tháng (``product``). Kriging, XGBoost/RF, MLflow thêm sau theo cùng
giao diện ``fit()/predict()``.

Chỉ phụ thuộc ``co2.storage`` và ``co2.domain``; không import ingestion/processing/orchestration/api.
"""
