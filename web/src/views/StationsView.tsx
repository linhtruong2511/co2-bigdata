import React, { useState, useMemo, useEffect, useRef, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Map as MapLibreMap,
  Marker,
  Popup,
  setWorkerUrl,
  type StyleSpecification,
  type ErrorEvent,
} from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';

// Cấu hình URL Worker cho MapLibre GL trong môi trường Vite
setWorkerUrl(workerUrl);

import {
  Radio,
  MapPin,
  Search,
  RefreshCw,
  Sparkles,
  Clock,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Plus,
  Minus,
  Scan,
  ArrowRight,
  Building2,
  X,
} from 'lucide-react';
import { useCo2Store } from '../store/useCo2Store.ts';
import type { IGroundStationItem } from '../types/co2.ts';

// Utility for safely escaping HTML strings to prevent XSS / formatting issues
const escapeHtml = (str: string) => {
  const div = document.createElement('div');
  div.textContent = str;
  return div.innerHTML;
};

// Cấu hình style sáng Carto Positron và fallback raster
const DEFAULT_LIGHT_STYLE_URL = 'https://basemaps.cartocdn.com/gl/positron-gl-style/style.json';

const FALLBACK_RASTER_STYLE: StyleSpecification = {
  version: 8,
  sources: {
    'carto-positron-raster': {
      type: 'raster',
      tiles: [
        'https://a.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png',
        'https://b.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png',
        'https://c.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png',
      ],
      tileSize: 256,
      attribution:
        '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> &copy; <a href="https://carto.com/attributions">CARTO</a>',
    },
  },
  layers: [
    {
      id: 'carto-positron-raster-layer',
      type: 'raster',
      source: 'carto-positron-raster',
      minzoom: 0,
      maxzoom: 20,
    },
  ],
};

// Tọa độ trung tâm Việt Nam
const VIETNAM_CENTER: [number, number] = [108.0, 16.0];
const DEFAULT_ZOOM = 5.5;
const PAGE_SIZE = 12;

type DataFilterType = 'ALL' | 'HAS_DATA' | 'NO_DATA';
type StatusFilterType = 'ALL' | 'ACTIVE' | 'INACTIVE';

export const StationsView: React.FC = () => {
  const navigate = useNavigate();
  const stationsList = useCo2Store((state) => state.stationsList);
  const isStationsLoading = useCo2Store((state) => state.isStationsLoading);
  const fetchStations = useCo2Store((state) => state.fetchStations);
  const selectStation = useCo2Store((state) => state.selectStation);

  // Điều hướng sang trang chi tiết trạm quan trắc (StationDetailView)
  const handleViewDetail = useCallback(
    (stationCode: string) => {
      selectStation(stationCode);
      navigate(`/stations/${encodeURIComponent(stationCode)}`);
    },
    [selectStation, navigate]
  );

  // Bộ lọc tìm kiếm và trạng thái
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [dataFilter, setDataFilter] = useState<DataFilterType>('ALL');
  const [statusFilter, setStatusFilter] = useState<StatusFilterType>('ALL');
  const [currentPage, setCurrentPage] = useState<number>(1);

  // MapLibre references
  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const [mapLoaded, setMapLoaded] = useState<boolean>(false);
  const markersRef = useRef<Marker[]>([]);
  const markersMapRef = useRef<Map<string, { marker: Marker; popup: Popup; station: IGroundStationItem }>>(
    new Map()
  );

  // Handlers cho bộ lọc giúp tự động reset trang về 1 mà không cần useEffect set-state
  const handleSearchChange = (val: string) => {
    setSearchQuery(val);
    setCurrentPage(1);
  };

  const handleDataFilterChange = (val: DataFilterType) => {
    setDataFilter(val);
    setCurrentPage(1);
  };

  const handleStatusFilterChange = (val: StatusFilterType) => {
    setStatusFilter(val);
    setCurrentPage(1);
  };

  const handleResetAllFilters = () => {
    setSearchQuery('');
    setDataFilter('ALL');
    setStatusFilter('ALL');
    setCurrentPage(1);
  };

  // 1. Tải danh mục trạm khi mount nếu chưa có dữ liệu
  useEffect(() => {
    if (stationsList.length === 0) {
      fetchStations();
    }
  }, [fetchStations, stationsList.length]);

  // 2. Thống kê số lượng phục vụ Header & Filter chips
  const totalCount = stationsList.length;
  const hasDataCount = useMemo(() => stationsList.filter((s) => s.has_data).length, [stationsList]);
  const noDataCount = totalCount - hasDataCount;
  const activeCount = useMemo(() => stationsList.filter((s) => s.status === 0).length, [stationsList]);
  const inactiveCount = totalCount - activeCount;

  // 3. Lọc danh sách trạm theo thời gian thực (live search + filter chips + status)
  const filteredStations = useMemo(() => {
    return stationsList.filter((s) => {
      // Tìm kiếm theo tên trạm, mã trạm hoặc địa chỉ
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase().trim();
        const matchName = (s.station_name || '').toLowerCase().includes(q);
        const matchCode = (s.station_code || '').toLowerCase().includes(q);
        const matchAddr = (s.address || '').toLowerCase().includes(q);
        if (!matchName && !matchCode && !matchAddr) return false;
      }

      // Lọc theo dữ liệu đo
      if (dataFilter === 'HAS_DATA' && !s.has_data) return false;
      if (dataFilter === 'NO_DATA' && s.has_data) return false;

      // Lọc theo trạng thái hoạt động (0: Đang hoạt động, khác 0: Tạm dừng)
      if (statusFilter === 'ACTIVE' && s.status !== 0) return false;
      if (statusFilter === 'INACTIVE' && s.status === 0) return false;

      return true;
    });
  }, [stationsList, searchQuery, dataFilter, statusFilter]);

  // 4. Phân trang dữ liệu bảng
  const totalPages = Math.max(1, Math.ceil(filteredStations.length / PAGE_SIZE));
  const safePage = Math.min(currentPage, totalPages);
  const paginatedStations = useMemo(() => {
    const startIdx = (safePage - 1) * PAGE_SIZE;
    return filteredStations.slice(startIdx, startIdx + PAGE_SIZE);
  }, [filteredStations, safePage]);

  // 5. Khởi tạo MapLibre GL instance
  useEffect(() => {
    if (!mapContainerRef.current) return;

    let styleLoaded = false;

    const map = new MapLibreMap({
      container: mapContainerRef.current,
      style: DEFAULT_LIGHT_STYLE_URL,
      center: VIETNAM_CENTER,
      zoom: DEFAULT_ZOOM,
      attributionControl: false,
    });

    mapRef.current = map;

    // Fallback sang raster tiles nếu vector basemap gặp sự cố
    map.on('error', (e: ErrorEvent) => {
      if (!styleLoaded && (e.error?.message?.includes('style') || e.error?.message?.includes('fetch'))) {
        console.warn('Không thể tải vector style Carto, chuyển sang fallback raster:', e.error);
        try {
          map.setStyle(FALLBACK_RASTER_STYLE);
          styleLoaded = true;
        } catch (styleErr) {
          console.error('Lỗi thiết lập raster style:', styleErr);
        }
      }
    });

    map.on('load', () => {
      styleLoaded = true;
      setMapLoaded(true);
    });

    // ResizeObserver hỗ trợ auto-resize
    const resizeObserver = new ResizeObserver(() => {
      map.resize();
    });
    if (mapContainerRef.current) {
      resizeObserver.observe(mapContainerRef.current);
    }

    return () => {
      resizeObserver.disconnect();
      map.remove();
      mapRef.current = null;
      setMapLoaded(false);
    };
  }, []);

  // 6. Cập nhật Marker trạm trên bản đồ khi danh sách trạm hoặc bộ lọc thay đổi
  useEffect(() => {
    if (!mapLoaded || !mapRef.current) return;

    const map = mapRef.current;
    const addedMarkers: Marker[] = [];
    const addedMap = markersMapRef.current;
    addedMap.clear();

    filteredStations.forEach((station) => {
      // Kiểm tra an toàn tọa độ hợp lệ
      if (
        typeof station.longitude !== 'number' ||
        typeof station.latitude !== 'number' ||
        isNaN(station.longitude) ||
        isNaN(station.latitude)
      ) {
        return;
      }

      // Tạo phần tử DOM tùy chỉnh cho marker
      const el = document.createElement('div');
      el.className = 'station-map-marker cursor-pointer select-none';

      if (station.has_data) {
        // Emerald/Green glowing & pulsing pin cho trạm đã có số liệu đo
        el.innerHTML = `
          <div class="relative flex items-center justify-center group">
            <span class="absolute -inset-2 rounded-full bg-emerald-400 opacity-70 animate-ping"></span>
            <span class="absolute -inset-1 rounded-full bg-emerald-500/40 animate-pulse"></span>
            <div class="relative flex items-center justify-center w-7 h-7 rounded-full bg-emerald-600 text-white shadow-lg border-2 border-white transition-transform group-hover:scale-125">
              <svg class="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
                <path d="M4.9 19.1C1 15.2 1 8.8 4.9 4.9"/>
                <path d="M7.8 16.2c-2.3-2.3-2.3-6.1 0-8.5"/>
                <circle cx="12" cy="12" r="2"/>
                <path d="M16.2 7.8c2.3 2.3 2.3 6.1 0 8.5"/>
                <path d="M19.1 4.9C23 8.8 23 15.1 19.1 19"/>
              </svg>
            </div>
          </div>
        `;
      } else {
        // Slate/Gray pin cho trạm chờ đồng bộ telemetry
        el.innerHTML = `
          <div class="relative flex items-center justify-center group">
            <div class="w-4 h-4 rounded-full bg-slate-400/90 hover:bg-slate-600 text-white shadow-sm border-2 border-white transition-transform group-hover:scale-150 flex items-center justify-center">
              <div class="w-1.5 h-1.5 rounded-full bg-white"></div>
            </div>
          </div>
        `;
      }

      // Tạo MapLibre Popup hiển thị thông tin trạm
      const popupNode = document.createElement('div');
      popupNode.className = 'p-3 text-slate-800 font-sans min-w-[250px] max-w-[280px]';
      popupNode.innerHTML = `
        <div class="pb-2 border-b border-slate-100">
          <div class="flex items-center gap-1.5 mb-1">
            <span class="px-1.5 py-0.5 font-mono text-[10px] font-bold rounded bg-slate-100 text-slate-700 border border-slate-200">
              ${station.station_code}
            </span>
            <span class="px-2 py-0.5 rounded-full text-[10px] font-semibold ${
              station.status === 0
                ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                : 'bg-slate-100 text-slate-600 border border-slate-200'
            }">
              ${station.status === 0 ? '● Đang hoạt động' : '○ Tạm dừng'}
            </span>
          </div>
          <h4 class="font-bold text-xs text-slate-900 leading-snug">${escapeHtml(station.station_name)}</h4>
        </div>
        <div class="py-2 space-y-1.5 text-[11px]">
          <div class="text-slate-600">
            <span class="text-slate-400 font-medium">Địa chỉ:</span> ${
              station.address ? escapeHtml(station.address) : '<span class="italic text-slate-400">Chưa có thông tin</span>'
            }
          </div>
          <div class="flex items-center justify-between text-[11px] pt-0.5">
            <span class="text-slate-500 font-medium">Dữ liệu đo:</span>
            <span class="px-2 py-0.5 rounded-full text-[10px] font-semibold ${
              station.has_data
                ? 'bg-emerald-100 text-emerald-800 border border-emerald-200'
                : 'bg-amber-50 text-amber-700 border border-amber-200'
            }">
              ${station.has_data ? '✓ Có số liệu đo' : '⏳ Chờ đồng bộ'}
            </span>
          </div>
          ${
            station.has_data && station.records_count
              ? `<div class="text-[10px] text-emerald-700 font-medium bg-emerald-50 p-1.5 rounded border border-emerald-100">
                   Đã nạp ${station.records_count.toLocaleString()} bản ghi quan trắc
                 </div>`
              : ''
          }
          <div class="text-[10px] text-slate-400 font-mono">
            Tọa độ: ${station.latitude.toFixed(4)}°N, ${station.longitude.toFixed(4)}°E
          </div>
        </div>
        <div class="pt-2 border-t border-slate-100">
          <button type="button" class="view-station-detail-btn w-full flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold text-white bg-emerald-600 hover:bg-emerald-700 active:bg-emerald-800 transition-colors shadow-xs cursor-pointer">
            <span>${station.has_data ? 'Xem dữ liệu chi tiết →' : 'Xem thông tin trạm →'}</span>
          </button>
        </div>
      `;

      // Gắn sự kiện click vào nút "Xem dữ liệu chi tiết →" để chuyển trang sang StationDetailView
      const actionBtn = popupNode.querySelector('.view-station-detail-btn');
      if (actionBtn) {
        actionBtn.addEventListener('click', (e) => {
          e.preventDefault();
          e.stopPropagation();
          handleViewDetail(station.station_code);
        });
      }

      const popup = new Popup({
        offset: 14,
        closeButton: true,
        closeOnClick: false,
        maxWidth: '300px',
        className: 'station-maplibre-popup',
      }).setDOMContent(popupNode);

      const marker = new Marker({
        element: el,
        anchor: 'center',
      })
        .setLngLat([station.longitude, station.latitude])
        .setPopup(popup)
        .addTo(map);

      addedMarkers.push(marker);
      addedMap.set(station.station_code, { marker, popup, station });
    });

    markersRef.current = addedMarkers;

    return () => {
      addedMarkers.forEach((m) => m.remove());
      addedMap.clear();
    };
  }, [mapLoaded, filteredStations, handleViewDetail]);

  // Căn camera bản đồ đến trạm được chọn
  const handleFocusStation = (station: IGroundStationItem) => {
    if (
      typeof station.longitude === 'number' &&
      typeof station.latitude === 'number' &&
      !isNaN(station.longitude) &&
      !isNaN(station.latitude) &&
      mapRef.current
    ) {
      mapRef.current.flyTo({
        center: [station.longitude, station.latitude],
        zoom: 11,
        duration: 1200,
      });

      // Tự động mở popup của trạm
      const entry = markersMapRef.current.get(station.station_code);
      if (entry && !entry.popup.isOpen()) {
        entry.marker.togglePopup();
      }
    }
  };

  // Căn lại góc nhìn toàn cảnh Việt Nam
  const handleResetVietnamView = () => {
    if (!mapRef.current) return;
    mapRef.current.flyTo({
      center: VIETNAM_CENTER,
      zoom: DEFAULT_ZOOM,
      bearing: 0,
      pitch: 0,
      duration: 1000,
    });
  };

  // Thao tác zoom
  const handleZoomIn = () => mapRef.current?.zoomIn({ duration: 300 });
  const handleZoomOut = () => mapRef.current?.zoomOut({ duration: 300 });

  return (
    <div className="flex-1 w-full h-full overflow-y-auto bg-slate-50 p-4 lg:p-6 font-sans select-none text-slate-800">
      <div className="max-w-7xl mx-auto space-y-6">
        {/* Header Section */}
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 pb-4 border-b border-slate-200">
          <div className="flex items-start gap-3">
            <div className="p-2.5 rounded-xl bg-emerald-50 text-emerald-600 border border-emerald-100 shadow-xs">
              <Radio className="h-6 w-6" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-xl font-bold text-slate-900 tracking-tight">
                  Danh Mục Trạm Quan Trắc Mặt Đất
                </h1>
                <span className="px-2 py-0.5 rounded-full text-[11px] font-bold bg-emerald-100 text-emerald-700 border border-emerald-200">
                  121 Trạm Toàn Quốc
                </span>
              </div>
              <p className="mt-1 text-sm text-slate-500 max-w-3xl leading-relaxed">
                Mạng lưới trạm quan trắc khí quyển & môi trường mặt đất phục vụ chuẩn hóa chuỗi dữ liệu, đối sánh kiểm chứng (cross-validation) với vệ tinh OCO-2 & GOSAT-2.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 self-start sm:self-auto">
            <button
              type="button"
              onClick={() => fetchStations()}
              disabled={isStationsLoading}
              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold text-slate-700 bg-white border border-slate-200 hover:bg-slate-50 active:bg-slate-100 shadow-xs transition-colors cursor-pointer disabled:opacity-50"
              title="Tải lại danh sách trạm từ cơ sở dữ liệu"
            >
              <RefreshCw className={`h-3.5 w-3.5 text-slate-500 ${isStationsLoading ? 'animate-spin text-emerald-600' : ''}`} />
              <span>{isStationsLoading ? 'Đang tải...' : 'Làm mới dữ liệu'}</span>
            </button>
          </div>
        </div>

        {/* 4 KPI Cards: Network Summary */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          {/* Card 1: Tổng số trạm */}
          <div className="p-4 rounded-2xl bg-white border border-slate-200/90 shadow-xs flex flex-col justify-between">
            <div className="flex items-center justify-between text-slate-500">
              <span className="text-xs font-medium uppercase tracking-wider">Tổng số trạm</span>
              <div className="p-1.5 rounded-lg bg-emerald-50 text-emerald-600">
                <Building2 className="h-4 w-4" />
              </div>
            </div>
            <div className="mt-2">
              <span className="text-2xl font-extrabold text-slate-900 tracking-tight">
                {totalCount} trạm
              </span>
              <div className="mt-1 flex items-center gap-1.5 text-xs text-slate-500">
                <span className="font-semibold text-emerald-600">{activeCount} trạm</span> đang hoạt động
              </div>
            </div>
          </div>

          {/* Card 2: Trạm có dữ liệu đo */}
          <div className="p-4 rounded-2xl bg-white border border-slate-200/90 shadow-xs flex flex-col justify-between">
            <div className="flex items-center justify-between text-slate-500">
              <span className="text-xs font-medium uppercase tracking-wider">Đã có dữ liệu đo</span>
              <div className="p-1.5 rounded-lg bg-emerald-50 text-emerald-600">
                <Sparkles className="h-4 w-4" />
              </div>
            </div>
            <div className="mt-2">
              <span className="text-2xl font-extrabold text-emerald-700 tracking-tight">
                {hasDataCount} trạm
              </span>
              <div className="mt-1 flex items-center gap-1.5 text-xs text-emerald-600 font-medium">
                <span>Quảng Ninh (6,260 bản ghi 2025)</span>
              </div>
            </div>
          </div>

          {/* Card 3: Trạng thái hoạt động */}
          <div className="p-4 rounded-2xl bg-white border border-slate-200/90 shadow-xs flex flex-col justify-between">
            <div className="flex items-center justify-between text-slate-500">
              <span className="text-xs font-medium uppercase tracking-wider">Đang hoạt động</span>
              <div className="p-1.5 rounded-lg bg-blue-50 text-blue-600">
                <CheckCircle2 className="h-4 w-4" />
              </div>
            </div>
            <div className="mt-2">
              <span className="text-2xl font-extrabold text-slate-900 tracking-tight">
                {activeCount} trạm
              </span>
              <div className="mt-1 text-xs text-slate-500">
                {inactiveCount > 0 ? `${inactiveCount} trạm đang tạm dừng / bảo trì` : 'Tất cả trạm đều trực tuyến'}
              </div>
            </div>
          </div>

          {/* Card 4: Chờ đồng bộ telemetry */}
          <div className="p-4 rounded-2xl bg-white border border-slate-200/90 shadow-xs flex flex-col justify-between">
            <div className="flex items-center justify-between text-slate-500">
              <span className="text-xs font-medium uppercase tracking-wider">Chờ đồng bộ telemetry</span>
              <div className="p-1.5 rounded-lg bg-purple-50 text-purple-600">
                <Clock className="h-4 w-4" />
              </div>
            </div>
            <div className="mt-2">
              <span className="text-2xl font-extrabold text-slate-900 tracking-tight">
                {noDataCount} trạm
              </span>
              <div className="mt-1 text-xs text-slate-500">
                Sẵn sàng tiếp nhận luồng dữ liệu IoT
              </div>
            </div>
          </div>
        </div>

        {/* Map Section: Interactive MapLibre GL Visualizer */}
        <div className="bg-white rounded-2xl border border-slate-200/90 shadow-xs overflow-hidden p-4 space-y-3">
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
            <div>
              <h2 className="text-sm font-bold text-slate-900 flex items-center gap-2">
                <MapPin className="h-4 w-4 text-emerald-600" />
                <span>Bản đồ phân bố không gian 121 trạm quan trắc</span>
              </h2>
              <p className="text-xs text-slate-500 mt-0.5">
                Nhấp vào từng điểm ghim để xem chi tiết thông tin trạm và truy cập chuỗi số liệu đo lường.
              </p>
            </div>

            <div className="flex items-center gap-2 self-start sm:self-auto">
              <button
                type="button"
                onClick={handleResetVietnamView}
                className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium text-slate-700 bg-slate-100 hover:bg-slate-200 transition-colors cursor-pointer"
                title="Căn giữa bản đồ toàn cảnh Việt Nam"
              >
                <Scan className="h-3.5 w-3.5 text-slate-600" />
                <span>Căn giữa Việt Nam</span>
              </button>
            </div>
          </div>

          {/* Map canvas container */}
          <div className="relative w-full h-[450px] rounded-xl overflow-hidden border border-slate-200 bg-slate-100">
            <div ref={mapContainerRef} className="absolute inset-0 w-full h-full" />

            {/* Map Action Controls (Zoom in / Zoom out / Center) */}
            <div className="absolute top-3 right-3 z-10 flex flex-col gap-1 bg-white/95 backdrop-blur-sm border border-slate-200 shadow-sm rounded-xl p-1">
              <button
                type="button"
                onClick={handleZoomIn}
                className="p-1.5 rounded-lg text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition-colors cursor-pointer"
                title="Phóng to"
                aria-label="Phóng to"
              >
                <Plus className="h-4 w-4" />
              </button>
              <button
                type="button"
                onClick={handleZoomOut}
                className="p-1.5 rounded-lg text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition-colors cursor-pointer"
                title="Thu nhỏ"
                aria-label="Thu nhỏ"
              >
                <Minus className="h-4 w-4" />
              </button>
            </div>

            {/* Floating Map Legend (Bottom-Left) */}
            <div className="absolute bottom-3 left-3 z-10 bg-white/95 backdrop-blur-sm border border-slate-200 shadow-sm rounded-xl p-2.5 text-xs space-y-1.5">
              <div className="font-semibold text-slate-700 text-[11px] uppercase tracking-wider">
                Chú giải bản đồ
              </div>
              <div className="flex items-center gap-2">
                <div className="relative flex items-center justify-center w-4 h-4">
                  <span className="absolute -inset-0.5 rounded-full bg-emerald-400 opacity-70 animate-ping" />
                  <div className="w-3 h-3 rounded-full bg-emerald-600 border border-white" />
                </div>
                <span className="text-slate-700 font-medium">Trạm có dữ liệu đo liên tục ({hasDataCount})</span>
              </div>
              <div className="flex items-center gap-2">
                <div className="w-3 h-3 rounded-full bg-slate-400 border border-white" />
                <span className="text-slate-500">Trạm chờ đồng bộ telemetry ({noDataCount})</span>
              </div>
            </div>

            {/* Floating Station Count Badge (Top-Left) */}
            <div className="absolute top-3 left-3 z-10 bg-white/90 backdrop-blur-sm border border-slate-200 shadow-2xs rounded-lg px-2.5 py-1 text-xs text-slate-600 font-medium flex items-center gap-1.5">
              <MapPin className="h-3.5 w-3.5 text-emerald-600" />
              <span>Hiển thị <strong>{filteredStations.length}</strong> / {totalCount} trạm</span>
            </div>
          </div>
        </div>

        {/* Catalog Table Section: Search, Filters & Data Table */}
        <div className="bg-white rounded-2xl border border-slate-200/90 shadow-xs overflow-hidden">
          {/* Controls Bar: Search Input, Filter Tabs & Status Select */}
          <div className="p-4 border-b border-slate-200 flex flex-col lg:flex-row items-stretch lg:items-center justify-between gap-3">
            {/* Live Search Input */}
            <div className="relative w-full lg:w-96">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => handleSearchChange(e.target.value)}
                placeholder="Tìm kiếm theo mã trạm, tên trạm hoặc địa chỉ..."
                className="w-full pl-9 pr-8 py-2 rounded-xl border border-slate-200 text-xs text-slate-800 placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-emerald-500/20 focus:border-emerald-500 bg-slate-50/50"
              />
              {searchQuery && (
                <button
                  type="button"
                  onClick={() => handleSearchChange('')}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600 p-0.5 rounded-full hover:bg-slate-200 transition-colors cursor-pointer"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </div>

            {/* Filter Chips & Status Dropdown */}
            <div className="flex flex-wrap items-center gap-2">
              {/* Filter Tabs/Chips: All vs Has Data vs Awaiting */}
              <div className="flex items-center gap-1 bg-slate-100 p-1 rounded-xl text-xs font-medium">
                <button
                  type="button"
                  onClick={() => handleDataFilterChange('ALL')}
                  className={`px-3 py-1.5 rounded-lg transition-colors cursor-pointer ${
                    dataFilter === 'ALL'
                      ? 'bg-white text-slate-900 shadow-xs font-semibold'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  Tất cả trạm ({totalCount})
                </button>
                <button
                  type="button"
                  onClick={() => handleDataFilterChange('HAS_DATA')}
                  className={`px-3 py-1.5 rounded-lg transition-colors cursor-pointer flex items-center gap-1.5 ${
                    dataFilter === 'HAS_DATA'
                      ? 'bg-emerald-600 text-white shadow-xs font-semibold'
                      : 'text-slate-600 hover:text-emerald-700'
                  }`}
                >
                  <Sparkles className="h-3 w-3" />
                  <span>Đã có dữ liệu đo ({hasDataCount})</span>
                </button>
                <button
                  type="button"
                  onClick={() => handleDataFilterChange('NO_DATA')}
                  className={`px-3 py-1.5 rounded-lg transition-colors cursor-pointer ${
                    dataFilter === 'NO_DATA'
                      ? 'bg-white text-slate-900 shadow-xs font-semibold'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  Chờ đồng bộ ({noDataCount})
                </button>
              </div>

              {/* Status Select */}
              <select
                value={statusFilter}
                onChange={(e) => handleStatusFilterChange(e.target.value as StatusFilterType)}
                className="px-3 py-2 rounded-xl border border-slate-200 bg-slate-50/50 text-xs font-medium text-slate-700 focus:outline-none focus:ring-2 focus:ring-emerald-500/20 focus:border-emerald-500 cursor-pointer"
              >
                <option value="ALL">Tất cả trạng thái</option>
                <option value="ACTIVE">Đang hoạt động ({activeCount})</option>
                <option value="INACTIVE">Tạm dừng ({inactiveCount})</option>
              </select>
            </div>
          </div>

          {/* Table View */}
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="bg-slate-50/80 border-b border-slate-200 text-slate-600 font-semibold tracking-tight">
                  <th className="py-3.5 px-4 w-36">Mã trạm</th>
                  <th className="py-3.5 px-4">Tên trạm & Địa chỉ</th>
                  <th className="py-3.5 px-4 w-44">Tọa độ (Kinh độ / Vĩ độ)</th>
                  <th className="py-3.5 px-4 text-center w-32">Trạng thái</th>
                  <th className="py-3.5 px-4 text-center w-36">Dữ liệu đo</th>
                  <th className="py-3.5 px-4 text-right w-36">Hành động</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 font-medium text-slate-700">
                {paginatedStations.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="py-12 text-center text-slate-400">
                      <div className="max-w-xs mx-auto space-y-2">
                        <MapPin className="h-8 w-8 mx-auto text-slate-300" />
                        <p className="text-xs font-medium text-slate-600">
                          Không tìm thấy trạm quan trắc phù hợp với bộ lọc tìm kiếm.
                        </p>
                        <button
                          type="button"
                          onClick={handleResetAllFilters}
                          className="text-xs text-emerald-600 hover:text-emerald-700 font-semibold underline underline-offset-2 cursor-pointer"
                        >
                          Đặt lại toàn bộ bộ lọc
                        </button>
                      </div>
                    </td>
                  </tr>
                ) : (
                  paginatedStations.map((station) => {
                    const hasValidCoords =
                      typeof station.latitude === 'number' &&
                      typeof station.longitude === 'number' &&
                      !isNaN(station.latitude) &&
                      !isNaN(station.longitude);

                    return (
                      <tr
                        key={station.station_code}
                        className="hover:bg-slate-50/70 transition-colors"
                      >
                        {/* 1. Mã trạm */}
                        <td className="py-3 px-4">
                          <span className="font-mono font-bold text-slate-900 bg-slate-100 px-2 py-0.5 rounded text-[11px] border border-slate-200">
                            {station.station_code}
                          </span>
                        </td>

                        {/* 2. Tên trạm & Địa chỉ */}
                        <td className="py-3 px-4">
                          <div>
                            <button
                              type="button"
                              onClick={() => handleViewDetail(station.station_code)}
                              className="font-bold text-slate-900 leading-snug hover:text-emerald-700 text-left transition-colors cursor-pointer"
                              title={`Xem chi tiết chuỗi số liệu trạm ${station.station_code}`}
                            >
                              {station.station_name}
                            </button>
                            <div className="text-[11px] text-slate-500 mt-0.5 line-clamp-1" title={station.address || ''}>
                              {station.address || (
                                <span className="italic text-slate-400">Chưa có thông tin địa chỉ chi tiết</span>
                              )}
                            </div>
                          </div>
                        </td>

                        {/* 3. Tọa độ (Lat, Lon) */}
                        <td className="py-3 px-4">
                          {hasValidCoords ? (
                            <button
                              type="button"
                              onClick={() => handleFocusStation(station)}
                              className="group inline-flex items-center gap-1.5 font-mono text-[11px] text-slate-600 hover:text-emerald-700 transition-colors cursor-pointer"
                              title="Nhấp để định vị trạm này trên bản đồ"
                            >
                              <MapPin className="h-3.5 w-3.5 text-slate-400 group-hover:text-emerald-600" />
                              <span>
                                {station.latitude.toFixed(4)}°N, {station.longitude.toFixed(4)}°E
                              </span>
                            </button>
                          ) : (
                            <span className="text-[11px] text-slate-400 italic">
                              Chưa cập nhật tọa độ
                            </span>
                          )}
                        </td>

                        {/* 4. Trạng thái */}
                        <td className="py-3 px-4 text-center">
                          {station.status === 0 ? (
                            <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200">
                              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                              Hoạt động
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-semibold bg-slate-100 text-slate-600 border border-slate-200">
                              <span className="h-1.5 w-1.5 rounded-full bg-slate-400" />
                              Tạm dừng
                            </span>
                          )}
                        </td>

                        {/* 5. Dữ liệu đo */}
                        <td className="py-3 px-4 text-center">
                          {station.has_data ? (
                            <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-bold bg-emerald-100 text-emerald-800 border border-emerald-200">
                              <Sparkles className="h-3 w-3 text-emerald-600" />
                              <span>Có số liệu</span>
                              {station.records_count && (
                                <span className="text-[9px] opacity-80">
                                  ({station.records_count.toLocaleString()})
                                </span>
                              )}
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-medium bg-slate-50 text-slate-500 border border-slate-200">
                              <Clock className="h-3 w-3 text-slate-400" />
                              <span>Chờ đồng bộ</span>
                            </span>
                          )}
                        </td>

                        {/* 6. Hành động */}
                        <td className="py-3 px-4 text-right">
                          <button
                            type="button"
                            onClick={() => handleViewDetail(station.station_code)}
                            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-semibold text-emerald-700 bg-emerald-50 hover:bg-emerald-100 active:bg-emerald-200 border border-emerald-200 transition-colors shadow-2xs cursor-pointer"
                            title={`Xem chi tiết chuỗi số liệu trạm ${station.station_code}`}
                          >
                            <span>Xem chi tiết</span>
                            <ArrowRight className="h-3 w-3" />
                          </button>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>

          {/* Table Footer: Summary & Pagination */}
          <div className="p-3 bg-slate-50/70 border-t border-slate-200 flex flex-col sm:flex-row items-center justify-between gap-3 text-xs text-slate-500">
            <div>
              Hiển thị{' '}
              <strong>
                {filteredStations.length === 0
                  ? 0
                  : (safePage - 1) * PAGE_SIZE + 1}
              </strong>{' '}
              -{' '}
              <strong>
                {Math.min(safePage * PAGE_SIZE, filteredStations.length)}
              </strong>{' '}
              trên tổng số <strong>{filteredStations.length}</strong> trạm (Tổng mạng lưới: {totalCount})
            </div>

            {/* Pagination Controls */}
            {totalPages > 1 && (
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                  disabled={safePage === 1}
                  className="p-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 disabled:opacity-40 disabled:cursor-not-allowed transition-colors cursor-pointer"
                  aria-label="Trang trước"
                >
                  <ChevronLeft className="h-4 w-4" />
                </button>

                <div className="flex items-center gap-1 px-1 text-xs font-medium text-slate-700">
                  <span>Trang</span>
                  <span className="font-bold text-slate-900">{safePage}</span>
                  <span>/</span>
                  <span>{totalPages}</span>
                </div>

                <button
                  type="button"
                  onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
                  disabled={safePage === totalPages}
                  className="p-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 disabled:opacity-40 disabled:cursor-not-allowed transition-colors cursor-pointer"
                  aria-label="Trang sau"
                >
                  <ChevronRight className="h-4 w-4" />
                </button>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
