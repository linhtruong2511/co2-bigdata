import React, { useEffect, useRef, useCallback } from 'react';
import type { Map as MapLibreMap, IControl } from 'maplibre-gl';
import { MapboxOverlay } from '@deck.gl/mapbox';
import { ScatterplotLayer, PolygonLayer } from '@deck.gl/layers';
import { HeatmapLayer } from '@deck.gl/aggregation-layers';
import { getXco2Color, HEATMAP_COLOR_RANGE } from '../../utils/colorScale.ts';
import type { SoundingHoverInfo } from './SoundingTooltip.tsx';
import type { GridVar, IGridCell } from '../../types/grid.ts';
import type { GridHoverInfo } from '../grid/GridTooltip.tsx';
import { gridColor } from '../../utils/gridColor.ts';

/** Lớp lưới (U-3). Có `cells` thì thay lớp sounding bằng các ô vuông. */
export interface GridLayerProps {
  cells: IGridCell[];
  variable: GridVar;
  domain: [number, number];
  selected: { i: number; j: number } | null;
  onHover: (info: GridHoverInfo | null) => void;
  onSelect: (cell: { i: number; j: number } | null) => void;
}

export interface DeckGlOverlayProps {
  map: MapLibreMap | null;
  points: (number | string)[][];
  mode: 'scatter' | 'heatmap';
  onHover: (info: SoundingHoverInfo | null) => void;
  grid?: GridLayerProps | null;
  radiusScale?: number;
}

export const DeckGlOverlay: React.FC<DeckGlOverlayProps> = ({
  map,
  points,
  mode,
  onHover,
  grid = null,
  radiusScale = 1,
}) => {
  const overlayRef = useRef<MapboxOverlay | null>(null);

  // Tính bán kính điểm theo mức zoom hiện tại của bản đồ
  const calculateRadius = useCallback(
    (zoom: number): number => {
      // Zoom 4: ~16,000m; Zoom 5: ~10,000m; Zoom 7: ~5,000m; Zoom 10+: ~1,500m
      const baseRadius = 14000 / Math.pow(1.4, Math.max(0, zoom - 4));
      return Math.max(1200, Math.min(20000, baseRadius)) * radiusScale;
    },
    [radiusScale]
  );

  // Cập nhật các layer WebGL cho Deck.gl mà không làm mất WebGL context
  const updateLayers = useCallback(() => {
    if (!overlayRef.current || !map) return;

    if (grid) {
      const { cells, variable, domain, selected } = grid;
      const isSelected = (d: IGridCell) => selected?.i === d.i && selected?.j === d.j;
      const gridLayer = new PolygonLayer<IGridCell>({
        id: 'xco2-grid-layer',
        data: cells,
        pickable: true,
        filled: true,
        stroked: true,
        extruded: false,
        getPolygon: (d) => d.polygon,
        getFillColor: (d) => gridColor(variable, d.values[variable], domain),
        getLineColor: (d) => (isSelected(d) ? [15, 23, 42, 255] : [255, 255, 255, 90]),
        getLineWidth: (d) => (isSelected(d) ? 2.5 : 0.5),
        lineWidthUnits: 'pixels',
        autoHighlight: true,
        highlightColor: [255, 255, 255, 120],
        onHover: (info) => {
          if (info.object) {
            grid.onHover({ x: info.x, y: info.y, cell: info.object as IGridCell });
          } else {
            grid.onHover(null);
          }
        },
        onClick: (info) => {
          const cell = info.object as IGridCell | undefined;
          grid.onSelect(cell && !isSelected(cell) ? { i: cell.i, j: cell.j } : null);
        },
        updateTriggers: {
          getFillColor: [variable, domain[0], domain[1]],
          getLineColor: [selected?.i, selected?.j],
          getLineWidth: [selected?.i, selected?.j],
        },
      });
      overlayRef.current.setProps({ layers: [gridLayer] });
      onHover(null);
      return;
    }

    if (!points || points.length === 0) {
      overlayRef.current.setProps({ layers: [] });
      return;
    }

    const currentZoom = map.getZoom();
    const radiusMeters = calculateRadius(currentZoom);

    if (mode === 'scatter') {
      const scatterLayer = new ScatterplotLayer<(number | string)[]>({
        id: 'xco2-scatterplot-layer',
        data: points,
        pickable: true,
        opacity: 0.85,
        stroked: false,
        filled: true,
        radiusUnits: 'meters',
        radiusMinPixels: 2.5,
        radiusMaxPixels: 25,
        getRadius: radiusMeters,
        getPosition: (d: (number | string)[]) => [Number(d[1]), Number(d[0])], // [lon, lat]
        getFillColor: (d: (number | string)[]) => getXco2Color(Number(d[2])),
        autoHighlight: true,
        highlightColor: [255, 255, 255, 160],
        onHover: (info) => {
          if (info.object) {
            onHover({
              x: info.x,
              y: info.y,
              object: info.object as (number | string)[],
            });
          } else {
            onHover(null);
          }
        },
        updateTriggers: {
          getRadius: [radiusMeters],
        },
      });

      overlayRef.current.setProps({ layers: [scatterLayer] });
    } else {
      // Chế độ Heatmap phân bố mật độ nồng độ XCO2
      const heatmapLayer = new HeatmapLayer<(number | string)[]>({
        id: 'xco2-heatmap-layer',
        data: points,
        getPosition: (d: (number | string)[]) => [Number(d[1]), Number(d[0])],
        getWeight: (d: (number | string)[]) => {
          const xco2 = Number(d[2]);
          // Trọng số nồng độ: 395 ppm -> 0.2, 415 ppm -> 1.0, 435 ppm -> 2.5
          return Math.max(0.1, Math.pow(Math.max(0.1, (xco2 - 390) / 25), 1.6));
        },
        radiusPixels: 38,
        intensity: 1.3,
        threshold: 0.05,
        colorRange: HEATMAP_COLOR_RANGE,
        aggregation: 'MEAN',
      });

      overlayRef.current.setProps({ layers: [heatmapLayer] });
      // Ở chế độ heatmap không hover vào từng điểm đơn lẻ
      onHover(null);
    }
  }, [map, points, mode, grid, calculateRadius, onHover]);

  const updateLayersRef = useRef<() => void>(updateLayers);
  useEffect(() => {
    updateLayersRef.current = updateLayers;
  }, [updateLayers]);

  // Effect 1 (Lifecycle): Chỉ phụ thuộc duy nhất vào [map]. Khởi tạo và giải phóng MapboxOverlay.
  useEffect(() => {
    if (!map) return;

    const overlay = new MapboxOverlay({
      interleaved: false,
      layers: [],
    });

    try {
      map.addControl(overlay as unknown as IControl);
      overlayRef.current = overlay;
    } catch (err) {
      console.error('Không thể đính kèm MapboxOverlay vào MapLibre:', err);
    }

    // Lắng nghe zoomend để tính toán lại bán kính điểm tối ưu khi zoom
    const handleZoomEnd = () => {
      updateLayersRef.current();
    };
    map.on('zoomend', handleZoomEnd);

    // Kích hoạt render layer ban đầu nếu dữ liệu đã có sẵn
    updateLayersRef.current();

    return () => {
      map.off('zoomend', handleZoomEnd);
      if (overlayRef.current) {
        try {
          map.removeControl(overlayRef.current as unknown as IControl);
        } catch {
          // Bỏ qua nếu map container đã bị unmount trước
        }
        overlayRef.current = null;
      }
    };
  }, [map]);

  // Effect 2 (Layer update): Phụ thuộc vào [updateLayers].
  // Chỉ cập nhật props của layer mà không phá hủy/tạo lại instance MapboxOverlay hay WebGL context.
  useEffect(() => {
    if (!overlayRef.current) return;
    updateLayers();
  }, [updateLayers]);

  return null;
};
