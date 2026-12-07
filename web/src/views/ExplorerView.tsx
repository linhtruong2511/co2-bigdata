import React from 'react';
import { MapViewer } from '../components/map/MapViewer.tsx';
import { FilterPanel } from '../components/controls/FilterPanel.tsx';
import { AnalyticsPanel } from '../components/analytics/AnalyticsPanel.tsx';
import { TimelineSlider } from '../components/controls/TimelineSlider.tsx';
import { FEATURES } from '../features.ts';
import { PublishModal } from '../components/export/PublishModal.tsx';

export const ExplorerView: React.FC = () => {
  return (
    <div className="relative w-full h-full overflow-hidden select-none">
      {/* 1. Fullscreen Background Satellite Map (MapLibre GL + Deck.gl WebGL) */}
      <MapViewer className="w-full h-full" />

      {/* 2. Floating Tiered Filter Panel (Top-Left) */}
      <FilterPanel className="absolute top-4 left-4 z-20" />

      {/* 3. Floating Analytics Panel with KPI Cards, TimeSeries & Histogram (Top-Right) */}
      <AnalyticsPanel className="absolute top-4 right-4 z-20" />

      {/* 4. Floating Dynamic Timeline Slider with Orbit Playback (Bottom-Center) */}
      <TimelineSlider className="absolute bottom-6 left-1/2 -translate-x-1/2 z-20" />

      {/* 5. Selective GeoTIFF Export to GeoNode Modal */}
      {FEATURES.publish && <PublishModal />}
    </div>
  );
};
