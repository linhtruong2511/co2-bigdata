import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Map as MapLibreMap,
  setWorkerUrl,
  type StyleSpecification,
  type ErrorEvent,
  type GeoJSONSource,
} from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';

// Cấu hình URL Worker cho MapLibre GL trong môi trường Vite
setWorkerUrl(workerUrl);
import {
  Layers,
  Plus,
  Minus,
  Compass,
  Box,
  Loader2,
  Scan,
  Maximize2,
} from 'lucide-react';
import { useCo2Store } from '../../store/useCo2Store.ts';
import { DeckGlOverlay } from './DeckGlOverlay.tsx';
import { ColorLegend } from './ColorLegend.tsx';
import { SoundingTooltip, type SoundingHoverInfo } from './SoundingTooltip.tsx';
import { GridLegend } from '../grid/GridLegend.tsx';
import { GridTooltip, type GridHoverInfo } from '../grid/GridTooltip.tsx';
import { useGridStore } from '../../store/useGridStore.ts';
import { buildGridCells, gridDomain } from '../../utils/gridColor.ts';
import type { GridLayerProps } from './DeckGlOverlay.tsx';
import { AOI_CENTER, AOI_ZOOM } from '../../config/domain.ts';
import type { IProvinceFeature } from '../../types/co2.ts';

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

// Tâm bản đồ = tâm AOI (Việt Nam + vùng đệm)
const STUDY_AREA_CENTER: [number, number] = AOI_CENTER;
const STUDY_AREA_ZOOM = AOI_ZOOM;

const PROVINCE_SOURCE = 'province-boundary';

/** Căn khung nhìn vào một tỉnh, chừa chỗ cho hai bảng nổi hai bên (trái: bộ lọc, phải: phân tích). */
function fitProvince(map: MapLibreMap, feature: IProvinceFeature, duration = 1000): void {
  const [west, south, east, north] = feature.properties.bbox;
  const width = map.getContainer().clientWidth;
  const side = Math.min(400, Math.round(width * 0.28));
  map.fitBounds(
    [
      [west, south],
      [east, north],
    ],
    { padding: { top: 90, bottom: 150, left: side, right: side }, duration, maxZoom: 10 },
  );
}

export interface MapViewerProps {
  className?: string;
  enableViewportFilterDefault?: boolean;
}

export const MapViewer: React.FC<MapViewerProps> = ({
  className = '',
  enableViewportFilterDefault = false,
}) => {
  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const [mapInstance, setMapInstance] = useState<MapLibreMap | null>(null);
  const [mapLoaded, setMapLoaded] = useState<boolean>(false);

  // Store state
  const points = useCo2Store((state) => state.points);
  const isLoading = useCo2Store((state) => state.isLoading);
  const setViewportBbox = useCo2Store((state) => state.setViewportBbox);
  const setCurrentCameraBbox = useCo2Store((state) => state.setCurrentCameraBbox);
  const selectedRasterLayer = useCo2Store((state) => state.selectedRasterLayer);
  const rasterOpacity = useCo2Store((state) => state.rasterOpacity);
  const provinces = useCo2Store((state) => state.provinces);
  const provinceCode = useCo2Store((state) => state.filters.province);
  const selectedProvince = useMemo(
    () => (provinceCode ? provinces.find((p) => p.properties.code === provinceCode) : undefined),
    [provinces, provinceCode],
  );

  // Map view & overlay state
  const [renderMode] = useState<'scatter' | 'heatmap'>('scatter');
  const [is3D, setIs3D] = useState<boolean>(false);
  const [bearing, setBearing] = useState<number>(0);
  const [pitch, setPitch] = useState<number>(0);
  const [hoverInfo, setHoverInfo] = useState<SoundingHoverInfo | null>(null);
  const [syncViewport, setSyncViewport] = useState<boolean>(enableViewportFilterDefault);

  // Lớp lưới ngày/tháng (U-3): chế độ khác 'sounding' thì vẽ ô vuông thay cho điểm
  const gridMode = useGridStore((s) => s.mode);
  const gridSlice = useGridStore((s) => s.slice);
  const gridVariable = useGridStore((s) => s.variable);
  const gridSelected = useGridStore((s) => s.selectedCell);
  const gridLoading = useGridStore((s) => s.isLoading);
  const selectGridCell = useGridStore((s) => s.selectCell);
  const [gridHover, setGridHover] = useState<GridHoverInfo | null>(null);
  const inGridMode = gridMode !== 'sounding';
  const gridCells = useMemo(() => buildGridCells(gridSlice), [gridSlice]);
  const gridDom = useMemo(() => gridDomain(gridVariable, gridSlice), [gridVariable, gridSlice]);
  const gridLayer = useMemo<GridLayerProps | null>(
    () =>
      inGridMode
        ? {
            cells: gridCells,
            variable: gridVariable,
            domain: gridDom,
            selected: gridSelected,
            onHover: setGridHover,
            onSelect: (cell) => void selectGridCell(cell),
          }
        : null,
    [inGridMode, gridCells, gridVariable, gridDom, gridSelected, selectGridCell],
  );

  // Refs để lưu trữ trạng thái đồng bộ và debounce timer mà không làm khởi tạo lại bản đồ
  const syncViewportRef = useRef<boolean>(syncViewport);
  const debounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    syncViewportRef.current = syncViewport;
  }, [syncViewport]);

  // Khởi tạo MapLibre GL duy nhất một lần khi mount
  useEffect(() => {
    if (!mapContainerRef.current) return;

    let styleLoaded = false;

    const map = new MapLibreMap({
      container: mapContainerRef.current,
      style: DEFAULT_LIGHT_STYLE_URL,
      center: STUDY_AREA_CENTER,
      zoom: STUDY_AREA_ZOOM,
      pitch: 0,
      bearing: 0,
      maxPitch: 60,
      attributionControl: false,
    });

    mapRef.current = map;

    // Xử lý fallback nếu style vector carto không tải được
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
      setMapInstance(map);
      const bounds = map.getBounds();
      setCurrentCameraBbox({
        min_lat: Math.round(bounds.getSouth() * 10000) / 10000,
        max_lat: Math.round(bounds.getNorth() * 10000) / 10000,
        min_lon: Math.round(bounds.getWest() * 10000) / 10000,
        max_lon: Math.round(bounds.getEast() * 10000) / 10000,
      });
    });

    // Lắng nghe thay đổi góc nhìn camera
    map.on('rotate', () => {
      setBearing(Math.round(map.getBearing()));
    });

    map.on('pitch', () => {
      const currentPitch = Math.round(map.getPitch());
      setPitch(currentPitch);
      setIs3D(currentPitch > 10);
    });

    // Lắng nghe di chuyển xong để cập nhật bbox với debounce 300ms nếu đang bật lọc theo khung nhìn
    map.on('moveend', () => {
      const currentBounds = map.getBounds();
      setCurrentCameraBbox({
        min_lat: Math.round(currentBounds.getSouth() * 10000) / 10000,
        max_lat: Math.round(currentBounds.getNorth() * 10000) / 10000,
        min_lon: Math.round(currentBounds.getWest() * 10000) / 10000,
        max_lon: Math.round(currentBounds.getEast() * 10000) / 10000,
      });
      if (!syncViewportRef.current) return;

      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
      }

      debounceTimerRef.current = setTimeout(() => {
        if (!mapRef.current) return;
        const bounds = mapRef.current.getBounds();
        setViewportBbox({
          min_lat: bounds.getSouth(),
          max_lat: bounds.getNorth(),
          min_lon: bounds.getWest(),
          max_lon: bounds.getEast(),
        });
      }, 300);
    });

    // Hỗ trợ tự động căn chỉnh kích thước khi container thay đổi (ResizeObserver)
    const resizeObserver = new ResizeObserver(() => {
      map.resize();
    });
    if (mapContainerRef.current) {
      resizeObserver.observe(mapContainerRef.current);
    }

    return () => {
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
      }
      resizeObserver.disconnect();
      map.remove();
      mapRef.current = null;
      setMapInstance(null);
    };
  }, [setViewportBbox, setCurrentCameraBbox]);

  // Đồng bộ lớp nền raster từ GeoNode
  useEffect(() => {
    if (!mapLoaded || !mapRef.current) return;
    const map = mapRef.current;

    const sourceId = 'geonode-raster-source';
    const layerId = 'geonode-raster-layer';

    if (selectedRasterLayer) {
      const styleParam = selectedRasterLayer.default_style
        ? `&styles=${encodeURIComponent(selectedRasterLayer.default_style)}`
        : '';
      const wmsUrl = `/geoserver/ows?service=WMS&version=1.1.1&request=GetMap&layers=${encodeURIComponent(
        selectedRasterLayer.alternate
      )}${styleParam}&format=image/png&transparent=true&width=256&height=256&srs=EPSG:3857&bbox={bbox-epsg-3857}`;

      if (map.getLayer(layerId)) {
        map.removeLayer(layerId);
      }
      if (map.getSource(sourceId)) {
        map.removeSource(sourceId);
      }

      map.addSource(sourceId, {
        type: 'raster',
        tiles: [wmsUrl],
        tileSize: 256,
      });

      map.addLayer({
        id: layerId,
        type: 'raster',
        source: sourceId,
        paint: {
          'raster-opacity': rasterOpacity,
        },
      });
    } else {
      if (map.getLayer(layerId)) {
        map.removeLayer(layerId);
      }
      if (map.getSource(sourceId)) {
        map.removeSource(sourceId);
      }
    }
  }, [mapLoaded, selectedRasterLayer]);

  // Đường biên tỉnh/thành đang lọc + căn khung nhìn vào tỉnh đó
  useEffect(() => {
    if (!mapLoaded || !mapRef.current) return;
    const map = mapRef.current;
    const data = {
      type: 'FeatureCollection' as const,
      features: selectedProvince ? [selectedProvince] : [],
    };
    const source = map.getSource(PROVINCE_SOURCE) as GeoJSONSource | undefined;
    if (source) {
      source.setData(data as never);
    } else {
      map.addSource(PROVINCE_SOURCE, { type: 'geojson', data: data as never });
      map.addLayer({
        id: 'province-boundary-fill',
        type: 'fill',
        source: PROVINCE_SOURCE,
        paint: { 'fill-color': '#059669', 'fill-opacity': 0.06 },
      });
      map.addLayer({
        id: 'province-boundary-line',
        type: 'line',
        source: PROVINCE_SOURCE,
        paint: { 'line-color': '#047857', 'line-width': 2, 'line-dasharray': [3, 2] },
      });
    }
    if (selectedProvince) fitProvince(map, selectedProvince);
  }, [mapLoaded, selectedProvince]);

  // Cập nhật độ mờ đục (Opacity) tức thời qua GPU
  useEffect(() => {
    if (!mapLoaded || !mapRef.current) return;
    const map = mapRef.current;
    const layerId = 'geonode-raster-layer';
    if (map.getLayer(layerId)) {
      map.setPaintProperty(layerId, 'raster-opacity', rasterOpacity);
    }
  }, [mapLoaded, rasterOpacity]);

  // Chuyển đổi trạng thái Sync Viewport Bbox
  const toggleSyncViewport = () => {
    const nextSync = !syncViewport;
    setSyncViewport(nextSync);
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
    }
    if (nextSync && mapRef.current) {
      const bounds = mapRef.current.getBounds();
      setViewportBbox({
        min_lat: bounds.getSouth(),
        max_lat: bounds.getNorth(),
        min_lon: bounds.getWest(),
        max_lon: bounds.getEast(),
      });
    } else {
      setViewportBbox(null);
    }
  };

  // Các thao tác điều khiển camera
  const handleZoomIn = () => mapRef.current?.zoomIn({ duration: 300 });
  const handleZoomOut = () => mapRef.current?.zoomOut({ duration: 300 });

  const handleToggle3D = () => {
    if (!mapRef.current) return;
    const targetPitch = is3D ? 0 : 45;
    mapRef.current.easeTo({ pitch: targetPitch, duration: 600 });
    setIs3D(!is3D);
  };

  const handleResetBearing = () => {
    if (!mapRef.current) return;
    mapRef.current.easeTo({ bearing: 0, pitch: 0, duration: 600 });
  };

  const handleResetStudyAreaView = () => {
    if (!mapRef.current) return;
    if (selectedProvince) {
      fitProvince(mapRef.current, selectedProvince, 1200);
      return;
    }
    mapRef.current.flyTo({
      center: STUDY_AREA_CENTER,
      zoom: STUDY_AREA_ZOOM,
      bearing: 0,
      pitch: 0,
      duration: 1200,
    });
  };

  const rawSoundings = points?.data || [];
  const pointsCount = inGridMode ? gridCells.length : (points?.count ?? rawSoundings.length);

  return (
    <div className={`relative w-full h-full min-h-[500px] overflow-hidden bg-slate-100 ${className}`}>
      {/* Khung chứa canvas MapLibre GL */}
      <div ref={mapContainerRef} className="absolute inset-0 w-full h-full" />

      {/* Layer Deck.gl WebGL Overlay */}
      {mapLoaded && mapInstance && (
        <DeckGlOverlay
          map={mapInstance}
          points={rawSoundings}
          mode={renderMode}
          onHover={setHoverInfo}
          grid={gridLayer}
        />
      )}

      {/* Floating Hover Tooltip */}
      {!inGridMode && renderMode === 'scatter' && <SoundingTooltip info={hoverInfo} />}
      {inGridMode && <GridTooltip info={gridHover} kind={gridMode} />}

      {/* Loading Indicator Top-Center */}
      {(inGridMode ? gridLoading : isLoading) && (
        <div className="absolute top-16 left-1/2 -translate-x-1/2 z-30 pointer-events-none">
          <div className="flex items-center gap-2 px-3 py-1.5 rounded-full bg-white/95 backdrop-blur-sm border border-slate-200 shadow-md text-xs font-medium text-slate-700 animate-in fade-in">
            <Loader2 className="h-3.5 w-3.5 text-emerald-600 animate-spin" />
            <span>Đang nạp dữ liệu viễn thám...</span>
          </div>
        </div>
      )}


      {/* Thanh công cụ bản đồ: xếp ngang ở góc dưới trái để không chiếm chiều cao của bảng bộ lọc (ExplorerView) */}
      <div className="absolute bottom-10 left-5 z-20 bg-white/95 backdrop-blur-sm border border-slate-200 shadow-sm rounded-xl p-1 flex flex-row items-center gap-1">
        {/* Zoom In */}
        <button
          type="button"
          onClick={handleZoomIn}
          className="p-2 rounded-lg text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition-colors"
          title="Phóng to bản đồ"
          aria-label="Phóng to"
        >
          <Plus className="h-4 w-4" />
        </button>

        {/* Zoom Out */}
        <button
          type="button"
          onClick={handleZoomOut}
          className="p-2 rounded-lg text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition-colors"
          title="Thu nhỏ bản đồ"
          aria-label="Thu nhỏ"
        >
          <Minus className="h-4 w-4" />
        </button>

        <div className="w-px h-5 bg-slate-200 mx-0.5" />

        {/* 3D Tilt Toggle */}
        <button
          type="button"
          onClick={handleToggle3D}
          className={`p-2 rounded-lg transition-colors ${
            is3D
              ? 'bg-emerald-50 text-emerald-600 border border-emerald-200'
              : 'text-slate-600 hover:text-slate-900 hover:bg-slate-100'
          }`}
          title={is3D ? 'Quay lại góc nhìn 2D (0°)' : 'Nghiêng góc nhìn 3D (45°)'}
          aria-label="Góc nhìn 3D"
        >
          <Box className="h-4 w-4" />
        </button>

        {/* Reset Compass / North */}
        <button
          type="button"
          onClick={handleResetBearing}
          className="p-2 rounded-lg text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition-colors relative"
          title="Đặt lại hướng Bắc & độ nghiêng"
          aria-label="Đặt lại hướng Bắc"
        >
          <Compass
            className="h-4 w-4 transition-transform duration-300"
            style={{ transform: `rotate(${-bearing}deg)` }}
          />
        </button>

        {/* Center Study Area */}
        <button
          type="button"
          onClick={handleResetStudyAreaView}
          className="p-2 rounded-lg text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition-colors"
          title="Căn giữa Vùng nghiên cứu"
          aria-label="Căn giữa Vùng nghiên cứu"
        >
          <Scan className="h-4 w-4" />
        </button>

        <div className="w-px h-5 bg-slate-200 mx-0.5" />

        {/* Filter by Viewport Bbox Toggle */}
        <button
          type="button"
          onClick={toggleSyncViewport}
          className={`p-2 rounded-lg transition-colors ${
            syncViewport
              ? 'bg-blue-50 text-blue-600 border border-blue-200'
              : 'text-slate-600 hover:text-slate-900 hover:bg-slate-100'
          }`}
          title={syncViewport ? 'Đang bật lọc theo khung nhìn' : 'Bật lọc điểm theo khung nhìn'}
          aria-label="Lọc theo khung nhìn"
        >
          <Maximize2 className="h-4 w-4" />
        </button>
      </div>

      {/* Floating Color Legend (Góc dưới bên phải) */}
      <div className="absolute bottom-5 right-5 z-20">
        {inGridMode ? (
          <GridLegend variable={gridVariable} slice={gridSlice} />
        ) : (
          <ColorLegend totalPoints={pointsCount} />
        )}
      </div>

      {/* Thông tin bản đồ & bản quyền gọn gàng (Góc dưới bên trái) */}
      <div className="absolute bottom-2 left-2 z-10 flex items-center gap-2 text-[10px] text-slate-500 bg-white/80 backdrop-blur-xs px-2 py-0.5 rounded border border-slate-200/80 shadow-2xs pointer-events-auto">
        <span>MapLibre GL + Deck.gl WebGL</span>
        <span>•</span>
        <span>Carto Positron Light Basemap</span>
        {pitch > 0 && (
          <>
            <span>•</span>
            <span className="font-mono">Nghiêng: {pitch}°</span>
          </>
        )}
      </div>

      {/* Thông báo khi không có điểm dữ liệu nào */}
      {!(inGridMode ? gridLoading : isLoading) && mapLoaded && pointsCount === 0 && !inGridMode && (
        <div className="absolute inset-0 flex items-center justify-center pointer-events-none z-10">
          <div className="bg-white/90 backdrop-blur-sm border border-slate-200 rounded-xl px-4 py-3 shadow-sm text-center max-w-sm pointer-events-auto">
            <Layers className="h-6 w-6 text-slate-400 mx-auto mb-1.5" />
            <h4 className="text-xs font-semibold text-slate-800">
              Không tìm thấy điểm quét vệ tinh
            </h4>
            <p className="text-[11px] text-slate-500 mt-1">
              Thử chọn tháng hoặc năm khác, mở rộng bộ lọc hoặc điều chỉnh phạm vi không gian.
            </p>
          </div>
        </div>
      )}
    </div>
  );
};
