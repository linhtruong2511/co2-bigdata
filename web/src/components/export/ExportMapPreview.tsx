import React, { useEffect, useRef, useState, useCallback } from 'react';
import {
  Map as MapLibreMap,
  setWorkerUrl,
  type StyleSpecification,
  type ErrorEvent,
  type MapMouseEvent,
} from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';
import { Square, Maximize, RotateCcw, Crosshair } from 'lucide-react';
import { DeckGlOverlay } from '../map/DeckGlOverlay.tsx';

// Cấu hình URL Worker cho MapLibre GL trong môi trường Vite
setWorkerUrl(workerUrl);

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

export interface BBoxCoords {
  min_lat: number;
  max_lat: number;
  min_lon: number;
  max_lon: number;
}

/**
 * Tính toán độ phân giải ô lưới khuyến nghị theo tiêu chuẩn không gian ArcGIS:
 * Cell Size = min(Extent Width, Extent Height) / 250
 * Làm tròn theo thang số GIS phù hợp, cận dưới 1.0 km (1000m) theo giới hạn backend rasterizer.
 */
export const calculateArcGisResolution = (bbox: BBoxCoords): number => {
  const latKm = Math.max(1.0, Math.abs(bbox.max_lat - bbox.min_lat) * 111.0);
  const lonKm = Math.max(1.0, Math.abs(bbox.max_lon - bbox.min_lon) * 105.0);
  const shortestExtentKm = Math.min(latKm, lonKm);
  const rawOptimalKm = shortestExtentKm / 250;

  if (rawOptimalKm >= 20) {
    return Math.max(1.0, Math.round(rawOptimalKm / 5) * 5);
  }
  if (rawOptimalKm >= 5) {
    return Math.max(1.0, Math.round(rawOptimalKm));
  }
  if (rawOptimalKm >= 1) {
    return Math.max(1.0, Math.round(rawOptimalKm * 2) / 2);
  }
  return 1.0;
};

export interface ExportMapPreviewProps {
  bbox: BBoxCoords;
  onBboxChange: (bbox: BBoxCoords) => void;
  points: (number | string)[][];
  className?: string;
}

const BBOX_SOURCE_ID = 'export-preview-bbox-source';
const BBOX_FILL_LAYER_ID = 'export-preview-bbox-fill';
const BBOX_LINE_LAYER_ID = 'export-preview-bbox-line';

export const ExportMapPreview: React.FC<ExportMapPreviewProps> = ({
  bbox,
  onBboxChange,
  points,
  className = '',
}) => {
  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const [mapInstance, setMapInstance] = useState<MapLibreMap | null>(null);
  const [mapLoaded, setMapLoaded] = useState<boolean>(false);
  const [isDrawing, setIsDrawing] = useState<boolean>(false);
  const isDrawingRef = useRef<boolean>(false);
  const drawStartRef = useRef<{ lng: number; lat: number } | null>(null);

  isDrawingRef.current = isDrawing;

  // Build GeoJSON Feature for Bounding Box
  const getBBoxFeature = useCallback((b: BBoxCoords) => {
    return {
      type: 'Feature' as const,
      geometry: {
        type: 'Polygon' as const,
        coordinates: [
          [
            [b.min_lon, b.min_lat],
            [b.max_lon, b.min_lat],
            [b.max_lon, b.max_lat],
            [b.min_lon, b.max_lat],
            [b.min_lon, b.min_lat],
          ],
        ],
      },
      properties: {},
    };
  }, []);

  // Initialize MapLibre GL
  useEffect(() => {
    if (!mapContainerRef.current) return;

    let styleLoaded = false;
    const centerLon = (bbox.min_lon + bbox.max_lon) / 2;
    const centerLat = (bbox.min_lat + bbox.max_lat) / 2;

    const map = new MapLibreMap({
      container: mapContainerRef.current,
      style: DEFAULT_LIGHT_STYLE_URL,
      center: [centerLon, centerLat],
      zoom: 5,
      attributionControl: false,
    });

    mapRef.current = map;

    map.on('error', (e: ErrorEvent) => {
      if (!styleLoaded && (e.error?.message?.includes('style') || e.error?.message?.includes('fetch'))) {
        try {
          map.setStyle(FALLBACK_RASTER_STYLE);
          styleLoaded = true;
        } catch (err) {
          console.error('Error switching to fallback raster:', err);
        }
      }
    });

    map.on('load', () => {
      styleLoaded = true;
      setMapLoaded(true);
      setMapInstance(map);

      // Add BBox GeoJSON source & layers
      if (!map.getSource(BBOX_SOURCE_ID)) {
        map.addSource(BBOX_SOURCE_ID, {
          type: 'geojson',
          data: {
            type: 'FeatureCollection',
            features: [getBBoxFeature(bbox)],
          },
        });

        map.addLayer({
          id: BBOX_FILL_LAYER_ID,
          type: 'fill',
          source: BBOX_SOURCE_ID,
          paint: {
            'fill-color': '#10b981',
            'fill-opacity': 0.18,
          },
        });

        map.addLayer({
          id: BBOX_LINE_LAYER_ID,
          type: 'line',
          source: BBOX_SOURCE_ID,
          paint: {
            'line-color': '#059669',
            'line-width': 2,
            'line-dasharray': [2, 2],
          },
        });
      }

      // Initial fit bounds
      try {
        map.fitBounds(
          [
            [bbox.min_lon, bbox.min_lat],
            [bbox.max_lon, bbox.max_lat],
          ],
          { padding: 35, duration: 0 }
        );
      } catch (err) {
        console.warn('fitBounds error on init:', err);
      }
    });

    // Resize map when container layout stabilizes
    const resizeTimer = setTimeout(() => {
      if (map) map.resize();
    }, 200);

    return () => {
      clearTimeout(resizeTimer);
      map.remove();
      mapRef.current = null;
      setMapInstance(null);
      setMapLoaded(false);
    };
  }, []);

  // Update GeoJSON layer when bbox changes externally
  useEffect(() => {
    if (!mapInstance || !mapLoaded) return;
    const source = mapInstance.getSource(BBOX_SOURCE_ID) as any;
    if (source && typeof source.setData === 'function') {
      source.setData({
        type: 'FeatureCollection',
        features: [getBBoxFeature(bbox)],
      });
    }
  }, [mapInstance, mapLoaded, bbox, getBBoxFeature]);

  // Handle Box Drawing
  useEffect(() => {
    if (!mapInstance || !mapLoaded) return;

    const canvas = mapInstance.getCanvas();

    const onMouseDown = (e: MapMouseEvent) => {
      if (!isDrawingRef.current) return;
      e.preventDefault();
      drawStartRef.current = { lng: e.lngLat.lng, lat: e.lngLat.lat };
      mapInstance.dragPan.disable();
    };

    const onMouseMove = (e: MapMouseEvent) => {
      if (!isDrawingRef.current || !drawStartRef.current) return;
      const start = drawStartRef.current;
      const current = e.lngLat;

      const tempBbox: BBoxCoords = {
        min_lat: Math.min(start.lat, current.lat),
        max_lat: Math.max(start.lat, current.lat),
        min_lon: Math.min(start.lng, current.lng),
        max_lon: Math.max(start.lng, current.lng),
      };

      const source = mapInstance.getSource(BBOX_SOURCE_ID) as any;
      if (source && typeof source.setData === 'function') {
        source.setData({
          type: 'FeatureCollection',
          features: [getBBoxFeature(tempBbox)],
        });
      }
    };

    const onMouseUp = (e: MapMouseEvent) => {
      if (!isDrawingRef.current || !drawStartRef.current) return;
      const start = drawStartRef.current;
      const current = e.lngLat;
      drawStartRef.current = null;
      mapInstance.dragPan.enable();
      setIsDrawing(false);

      const minLat = Math.round(Math.min(start.lat, current.lat) * 10000) / 10000;
      const maxLat = Math.round(Math.max(start.lat, current.lat) * 10000) / 10000;
      const minLon = Math.round(Math.min(start.lng, current.lng) * 10000) / 10000;
      const maxLon = Math.round(Math.max(start.lng, current.lng) * 10000) / 10000;

      // Ignore trivial single-click boxes (< 0.05 degrees)
      if (maxLat - minLat > 0.05 && maxLon - minLon > 0.05) {
        onBboxChange({
          min_lat: minLat,
          max_lat: maxLat,
          min_lon: minLon,
          max_lon: maxLon,
        });
      }
    };

    mapInstance.on('mousedown', onMouseDown);
    mapInstance.on('mousemove', onMouseMove);
    mapInstance.on('mouseup', onMouseUp);

    if (isDrawing) {
      canvas.style.cursor = 'crosshair';
    } else {
      canvas.style.cursor = '';
    }

    return () => {
      mapInstance.off('mousedown', onMouseDown);
      mapInstance.off('mousemove', onMouseMove);
      mapInstance.off('mouseup', onMouseUp);
      mapInstance.dragPan.enable();
      canvas.style.cursor = '';
    };
  }, [mapInstance, mapLoaded, isDrawing, onBboxChange, getBBoxFeature]);

  // Fit bounds to current BBox
  const handleFitBounds = () => {
    if (!mapInstance) return;
    mapInstance.fitBounds(
      [
        [bbox.min_lon, bbox.min_lat],
        [bbox.max_lon, bbox.max_lat],
      ],
      { padding: 40, duration: 600 }
    );
  };

  // Reset to Vietnam territory
  const handleResetVietnam = () => {
    onBboxChange({
      min_lat: 8.0,
      max_lat: 24.0,
      min_lon: 102.0,
      max_lon: 110.0,
    });
    if (mapInstance) {
      mapInstance.fitBounds(
        [
          [102.0, 8.0],
          [110.0, 24.0],
        ],
        { padding: 30, duration: 600 }
      );
    }
  };

  return (
    <div className={`relative flex flex-col h-full min-h-[380px] rounded-xl overflow-hidden border border-slate-200 bg-slate-100 ${className}`}>
      {/* Top Map Action Toolbar */}
      <div className="absolute top-2.5 left-2.5 right-2.5 z-10 flex items-center justify-between pointer-events-none">
        <div className="pointer-events-auto flex items-center gap-1.5 bg-white/95 backdrop-blur-xs p-1 rounded-lg border border-slate-200 shadow-md">
          <button
            type="button"
            onClick={() => setIsDrawing((prev) => !prev)}
            className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-md text-xs font-semibold transition-all ${
              isDrawing
                ? 'bg-emerald-600 text-white shadow-xs ring-2 ring-emerald-300'
                : 'bg-slate-50 hover:bg-slate-100 text-slate-700'
            }`}
            title="Nhấn để kéo chuột vẽ khung chữ nhật trên bản đồ"
          >
            <Crosshair className="h-3.5 w-3.5" />
            <span>{isDrawing ? 'Đang vẽ (Kéo chuột)...' : 'Vẽ vùng chọn'}</span>
          </button>

          <button
            type="button"
            onClick={handleFitBounds}
            className="inline-flex items-center gap-1 px-2 py-1.5 rounded-md text-xs font-medium text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition-colors"
            title="Khớp khung nhìn vào vùng đã chọn"
          >
            <Maximize className="h-3.5 w-3.5" />
            <span>Khớp vùng</span>
          </button>

          <button
            type="button"
            onClick={handleResetVietnam}
            className="inline-flex items-center gap-1 px-2 py-1.5 rounded-md text-xs font-medium text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition-colors"
            title="Đặt lại toàn cảnh Việt Nam"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            <span>Toàn VN</span>
          </button>
        </div>

        {/* Live Coordinate Badge */}
        <div className="pointer-events-auto bg-slate-900/80 backdrop-blur-xs text-white text-[11px] font-mono px-2.5 py-1 rounded-md shadow-sm border border-slate-700/50">
          {bbox.min_lat.toFixed(2)}°N - {bbox.max_lat.toFixed(2)}°N • {bbox.min_lon.toFixed(2)}°E - {bbox.max_lon.toFixed(2)}°E
        </div>
      </div>

      {/* Map Container */}
      <div ref={mapContainerRef} className="w-full h-full min-h-[380px]" />

      {/* Deck.gl Overlay for CO2 Soundings */}
      {mapInstance && (
        <DeckGlOverlay
          map={mapInstance}
          points={points}
          mode="scatter"
          onHover={() => {}}
          radiusScale={0.7}
        />
      )}

      {/* Bottom Hint Banner */}
      <div className="absolute bottom-2 left-2 right-2 z-10 pointer-events-none">
        <div className="bg-white/90 backdrop-blur-xs py-1 px-2.5 rounded-md border border-slate-200/80 shadow-xs text-[11px] text-slate-600 flex items-center justify-between">
          <span className="flex items-center gap-1">
            <Square className="h-3 w-3 text-emerald-600" />
            <span>Khung chữ nhật màu xanh lá là phạm vi dữ liệu sẽ xuất bản</span>
          </span>
          <span className="text-[10px] text-slate-400 font-mono">
            {points.length.toLocaleString('vi-VN')} điểm CO2
          </span>
        </div>
      </div>
    </div>
  );
};
