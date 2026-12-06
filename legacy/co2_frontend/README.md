# CO2 Satellite Spatiotemporal Dashboard (`co2_frontend`)

Nền tảng giao diện web phân tích và trực quan hóa dữ liệu vệ tinh khí quyển CO2 (NASA OCO-2 & JAXA GOSAT-2) tích hợp hệ thống **GeoNode 4.x** và động cơ **DuckDB OLAP**.

---

## 1. Công nghệ cốt lõi

- **Framework:** React 18+ với Vite & TypeScript
- **Phong cách:** 100% Light Theme (Tailwind CSS v3)
- **Bản đồ nền:** MapLibre GL (Carto Positron vector tiles)
- **Trực quan hóa Big Data:** Deck.gl WebGL (`ScatterplotLayer` và `HeatmapLayer`) render mượt mà hàng triệu điểm quan trắc
- **Biểu đồ phân tích:** Apache ECharts (`echarts-for-react`) cho biểu đồ chuỗi thời gian đối chiếu vệ tinh và phân phối tần suất
- **Quản lý trạng thái:** Zustand Store kết nối API FastAPI DuckDB
- **Xác thực:** Single Sign-On (SSO) tự động thông qua GeoNode `sessionid` cookie

---

## 2. Hướng dẫn chạy môi trường phát triển (Local Development)

```powershell
# Di chuyển vào thư mục frontend
cd co2_frontend

# Cài đặt thư viện
npm install

# Khởi chạy dev server (cổng 5173 với proxy tự động tới Nginx http://localhost/api/co2)
npm run dev

# Kiểm tra kiểu dữ liệu và linter
npx tsc --noEmit
npm run lint

# Build bản phát hành (Production bundle)
npm run build
```

---

## 3. Cấu trúc thư mục

```text
co2_frontend/
├── src/
│   ├── types/               # TypeScript interfaces khớp với Backend Pydantic models
│   ├── services/            # Axios API client gọi /api/co2/* (withCredentials: true)
│   ├── store/               # Zustand store quản lý state toàn cục & chống race condition
│   ├── utils/               # Tiện ích dải màu khoa học (colorScale.ts)
│   ├── components/
│   │   ├── layout/          # AppShell, Header sáng và Sidebar điều hướng
│   │   ├── map/             # MapLibre GL, DeckGlOverlay, ColorLegend, SoundingTooltip
│   │   ├── controls/        # FilterPanel phân tầng ("Bộ lọc chuyên sâu") & TimelineSlider
│   │   ├── analytics/       # KpiCards, TimeSeriesChart, HistogramChart
│   │   └── export/          # PublishModal cấu hình xuất bản Raster chọn lọc
│   └── views/
│       ├── ExplorerView.tsx # Màn hình chính phân tích bản đồ CO2
│       ├── StationsView.tsx # Danh mục trạm mặt đất (Phase 2 preview)
│       └── SettingsView.tsx # Cấu hình nạp dữ liệu (Phase 2 preview)
```
