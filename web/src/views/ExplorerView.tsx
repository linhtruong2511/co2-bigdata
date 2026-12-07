import React from 'react';
import { MapViewer } from '../components/map/MapViewer.tsx';
import { FilterPanel } from '../components/controls/FilterPanel.tsx';
import { AnalyticsPanel } from '../components/analytics/AnalyticsPanel.tsx';
import { TimelineSlider } from '../components/controls/TimelineSlider.tsx';
import { FEATURES } from '../features.ts';
import { PublishModal } from '../components/export/PublishModal.tsx';
import { GridModeSwitch } from '../components/grid/GridModeSwitch.tsx';
import { GridPanel } from '../components/grid/GridPanel.tsx';
import { GridCellPanel } from '../components/grid/GridCellPanel.tsx';
import { useGridStore } from '../store/useGridStore.ts';

export const ExplorerView: React.FC = () => {
  const inGridMode = useGridStore((s) => s.mode !== 'sounding');

  return (
    <div className="relative w-full h-full overflow-hidden select-none">
      {/* 1. Fullscreen Background Satellite Map (MapLibre GL + Deck.gl WebGL) */}
      <MapViewer className="w-full h-full" />

      {/* Chế độ dữ liệu: Sounding | Lưới ngày | Lưới tháng (U-3) */}
      <GridModeSwitch className="absolute top-16 left-1/2 -translate-x-1/2 z-20" />

      {inGridMode ? (
        <>
          {/* Lưới: chọn thời điểm/biến (trái) và chuỗi thời gian của ô được bấm (phải) */}
          <GridPanel className="absolute top-4 left-4 z-20" />
          <GridCellPanel className="absolute top-4 right-4 z-20" />
        </>
      ) : (
        <>
          {/* 2. Floating Tiered Filter Panel (Top-Left) */}
          <FilterPanel className="absolute top-4 left-4 z-20" />

          {/* 3. Floating Analytics Panel with KPI Cards, TimeSeries & Histogram (Top-Right) */}
          <AnalyticsPanel className="absolute top-4 right-4 z-20" />

          {/* 4. Floating Dynamic Timeline Slider with Orbit Playback (Bottom-Center) */}
          <TimelineSlider className="absolute bottom-6 left-1/2 -translate-x-1/2 z-20" />
        </>
      )}

      {/* 5. Selective GeoTIFF Export to GeoNode Modal */}
      {FEATURES.publish && <PublishModal />}
    </div>
  );
};
