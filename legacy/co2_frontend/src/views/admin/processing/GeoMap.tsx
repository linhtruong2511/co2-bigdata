import React, { useEffect, useRef, useState } from 'react';
import {
  Map as MapLibreMap,
  LngLatBounds,
  setWorkerUrl,
  type StyleSpecification,
  type MapMouseEvent,
  type GeoJSONSource,
} from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';

setWorkerUrl(workerUrl);

const RASTER_STYLE: StyleSpecification = {
  version: 8,
  sources: {
    carto: {
      type: 'raster',
      tiles: [
        'https://a.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png',
        'https://b.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png',
      ],
      tileSize: 256,
      attribution: '&copy; OpenStreetMap &copy; CARTO',
    },
  },
  layers: [{ id: 'carto', type: 'raster', source: 'carto' }],
};

const EMPTY = { type: 'FeatureCollection', features: [] } as any;

interface GeoMapProps {
  region?: any | null; // GeoJSON Feature/FeatureCollection của vùng
  points?: any | null; // FeatureCollection điểm
  valueField?: string; // thuộc tính dùng tô màu điểm
  drawBBox?: boolean; // bật chế độ kéo chuột vẽ khung
  onBBox?: (bbox: [number, number, number, number]) => void;
  height?: number;
}

function featureBounds(gj: any): LngLatBounds | null {
  const b = new LngLatBounds();
  let n = 0;
  const walk = (c: any) => {
    if (typeof c[0] === 'number') {
      b.extend([c[0], c[1]]);
      n += 1;
    } else c.forEach(walk);
  };
  const feats = gj?.type === 'FeatureCollection' ? gj.features : gj ? [gj] : [];
  feats.forEach((f: any) => f?.geometry?.coordinates && walk(f.geometry.coordinates));
  return n ? b : null;
}

export const GeoMap: React.FC<GeoMapProps> = ({ region, points, valueField = 'value', drawBBox = false, onBBox, height = 320 }) => {
  const ref = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const [ready, setReady] = useState(false);
  const drawRef = useRef<{ start: [number, number] | null; on: boolean }>({ start: null, on: false });
  const onBBoxRef = useRef(onBBox);
  onBBoxRef.current = onBBox;
  drawRef.current.on = drawBBox;

  useEffect(() => {
    if (!ref.current) return;
    const map = new MapLibreMap({
      container: ref.current,
      style: RASTER_STYLE,
      center: [106.2, 21.0],
      zoom: 6.3,
      attributionControl: false,
    });
    mapRef.current = map;
    map.on('load', () => {
      map.addSource('region', { type: 'geojson', data: EMPTY });
      map.addLayer({ id: 'region-fill', type: 'fill', source: 'region', paint: { 'fill-color': '#10b981', 'fill-opacity': 0.08 } });
      map.addLayer({ id: 'region-line', type: 'line', source: 'region', paint: { 'line-color': '#047857', 'line-width': 1.2 } });
      map.addSource('pts', { type: 'geojson', data: EMPTY });
      map.addLayer({
        id: 'pts',
        type: 'circle',
        source: 'pts',
        paint: {
          'circle-radius': 5,
          'circle-stroke-width': 0.8,
          'circle-stroke-color': '#1f2937',
          'circle-color': '#2563eb',
        },
      });
      map.addSource('draw', { type: 'geojson', data: EMPTY });
      map.addLayer({ id: 'draw', type: 'line', source: 'draw', paint: { 'line-color': '#dc2626', 'line-width': 2, 'line-dasharray': [2, 1] } });
      setReady(true);
    });

    const box = (a: [number, number], b: [number, number]) => ({
      type: 'Feature',
      properties: {},
      geometry: {
        type: 'LineString',
        coordinates: [
          [a[0], a[1]],
          [b[0], a[1]],
          [b[0], b[1]],
          [a[0], b[1]],
          [a[0], a[1]],
        ],
      },
    });
    map.on('mousedown', (e: MapMouseEvent) => {
      if (!drawRef.current.on) return;
      e.preventDefault();
      map.dragPan.disable();
      drawRef.current.start = [e.lngLat.lng, e.lngLat.lat];
    });
    map.on('mousemove', (e: MapMouseEvent) => {
      const s = drawRef.current.start;
      if (!s) return;
      (map.getSource('draw') as GeoJSONSource | undefined)?.setData(box(s, [e.lngLat.lng, e.lngLat.lat]) as any);
    });
    map.on('mouseup', (e: MapMouseEvent) => {
      const s = drawRef.current.start;
      if (!s) return;
      drawRef.current.start = null;
      map.dragPan.enable();
      const b: [number, number, number, number] = [
        Math.min(s[0], e.lngLat.lng),
        Math.min(s[1], e.lngLat.lat),
        Math.max(s[0], e.lngLat.lng),
        Math.max(s[1], e.lngLat.lat),
      ];
      (map.getSource('draw') as GeoJSONSource | undefined)?.setData(EMPTY);
      if (b[2] - b[0] > 1e-4 && b[3] - b[1] > 1e-4) onBBoxRef.current?.(b.map((v) => Number(v.toFixed(5))) as any);
    });
    return () => {
      map.remove();
      mapRef.current = null;
    };
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    (map.getSource('region') as GeoJSONSource).setData(region || EMPTY);
    const b = featureBounds(region) || featureBounds(points);
    if (b) map.fitBounds(b, { padding: 24, duration: 300, maxZoom: 12 });
  }, [region, ready, points]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    (map.getSource('pts') as GeoJSONSource).setData(points || EMPTY);
    const vals: number[] = (points?.features || [])
      .map((f: any) => Number(f?.properties?.[valueField]))
      .filter((v: number) => Number.isFinite(v));
    if (vals.length >= 2) {
      const sorted = [...vals].sort((a, b) => a - b);
      const lo = sorted[Math.floor(sorted.length * 0.05)];
      const hi = sorted[Math.ceil(sorted.length * 0.95) - 1];
      const mid = (lo + hi) / 2;
      if (hi > lo) {
        map.setPaintProperty('pts', 'circle-color', [
          'interpolate',
          ['linear'],
          ['to-number', ['get', valueField]],
          lo,
          '#fef3c7',
          mid,
          '#f97316',
          hi,
          '#991b1b',
        ]);
        return;
      }
    }
    map.setPaintProperty('pts', 'circle-color', '#2563eb');
  }, [points, ready, valueField]);

  useEffect(() => {
    const map = mapRef.current;
    if (map) map.getCanvas().style.cursor = drawBBox ? 'crosshair' : '';
  }, [drawBBox]);

  return <div ref={ref} className="w-full rounded-xl border border-slate-200 overflow-hidden" style={{ height }} />;
};
