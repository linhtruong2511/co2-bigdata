import { create } from 'zustand';
import type {
  IMetadataResponse,
  ICo2FilterState,
  ICo2Stats,
  ITimeSeriesPoint,
  IHistogramBin,
  ISoundingCompactData,
  ActiveViewType,
  AdminTabType,
  IGroundStationItem,
  IStationDetail,
  IStationMeasurementResponse,
  IStationFilterState,
  IStationMeasurementQueryParams,
  IRasterLayerItem,
  IProvinceFeature,
} from '../types/co2.ts';
import { co2Service } from '../services/co2Api.ts';
import { STUDY_PROVINCE } from '../config/domain.ts';
import { clampPeriod } from '../utils/period.ts';

export interface ICo2Store {
  // Satellite & Global State
  metadata: IMetadataResponse | null;
  filters: ICo2FilterState;
  /** 34 tỉnh/thành (ranh giới + bbox) cho bộ lọc hành chính; rỗng đến khi tải xong. */
  provinces: IProvinceFeature[];
  stats: ICo2Stats | null;
  timeseries: ITimeSeriesPoint[];
  histogram: IHistogramBin[];
  points: ISoundingCompactData | null;
  isLoading: boolean;
  activeView: ActiveViewType;
  adminTab: AdminTabType;
  setAdminTab: (tab: AdminTabType) => void;
  isPublishModalOpen: boolean;
  currentCameraBbox: { min_lat: number; max_lat: number; min_lon: number; max_lon: number } | null;

  // Raster Basemap State
  rasterLayers: IRasterLayerItem[];
  selectedRasterLayer: IRasterLayerItem | null;
  rasterOpacity: number;
  isRasterLayersLoading: boolean;

  // Ground Station State
  stationsList: IGroundStationItem[];
  isStationsLoading: boolean;
  selectedStationCode: string | null;
  selectedStationDetail: IStationDetail | null;
  selectedStationMeasurements: IStationMeasurementResponse | null;
  isStationDetailLoading: boolean;
  stationsFilter: IStationFilterState;

  // Satellite & Global Actions
  fetchMetadata: () => Promise<void>;
  fetchStats: () => Promise<void>;
  fetchTimeseries: () => Promise<void>;
  fetchHistogram: () => Promise<void>;
  fetchPoints: () => Promise<void>;
  refreshAll: () => Promise<void>;
  fetchProvinces: () => Promise<void>;
  setFilters: (partial: Partial<ICo2FilterState>) => Promise<void>;
  setViewportBbox: (bbox: { min_lat: number; max_lat: number; min_lon: number; max_lon: number } | null) => Promise<void>;
  setActiveView: (view: ActiveViewType) => void;
  openPublishModal: () => void;
  closePublishModal: () => void;
  setCurrentCameraBbox: (bbox: { min_lat: number; max_lat: number; min_lon: number; max_lon: number } | null) => void;

  // Raster Basemap Actions
  fetchRasterLayers: () => Promise<void>;
  setSelectedRasterLayer: (layer: IRasterLayerItem | null) => void;
  setRasterOpacity: (opacity: number) => void;

  // Ground Station Actions
  fetchStations: (searchQuery?: string, active?: boolean, hasData?: boolean) => Promise<void>;
  selectStation: (code: string) => Promise<void>;
  setSelectedStationCode: (code: string | null) => void;
  fetchStationMeasurements: (
    code: string,
    params?: IStationMeasurementQueryParams
  ) => Promise<void>;
  clearSelectedStation: () => void;
  setStationsFilter: (filter: Partial<IStationFilterState>) => void;
}

const initialFilters: ICo2FilterState = {
  satellites: ['OCO2'],
  // Năm/tháng chỉ là giá trị tạm: fetchMetadata ghi đè bằng `default_selection` (tháng mới nhất có dữ liệu).
  year: new Date().getFullYear(),
  month: 'all',
  // Khu vực nghiên cứu = Quảng Ninh: lọc theo ranh giới tỉnh (server tự lấy bbox của đa giác)
  province: STUDY_PROVINCE,
};

const initialStationsFilter: IStationFilterState = {
  q: '',
  active: null,
  has_data: null,
};

// Module-level sequence counter to prevent race conditions during rapid filter/scrub updates
let latestRequestId = 0;

export const useCo2Store = create<ICo2Store>((set, get) => ({
  // Satellite Initial State
  metadata: null,
  filters: initialFilters,
  provinces: [],
  stats: null,
  timeseries: [],
  histogram: [],
  points: null,
  isLoading: false,
  activeView: 'explorer',
  adminTab: 'overview',
  setAdminTab: (tab: AdminTabType) => set({ adminTab: tab }),
  isPublishModalOpen: false,
  currentCameraBbox: null,
  setCurrentCameraBbox: (bbox) => set({ currentCameraBbox: bbox }),

  // Raster Basemap Initial State
  rasterLayers: [],
  selectedRasterLayer: null,
  rasterOpacity: 0.8,
  isRasterLayersLoading: false,

  fetchRasterLayers: async () => {
    set({ isRasterLayersLoading: true });
    try {
      const layers = await co2Service.getRasterLayers();
      set({ rasterLayers: layers, isRasterLayersLoading: false });
    } catch (err) {
      console.error('Failed to fetch raster layers:', err);
      set({ isRasterLayersLoading: false });
    }
  },

  setSelectedRasterLayer: (layer) => set({ selectedRasterLayer: layer }),
  setRasterOpacity: (opacity) => set({ rasterOpacity: opacity }),

  // Ground Station Initial State
  stationsList: [],
  isStationsLoading: false,
  selectedStationCode: null,
  selectedStationDetail: null,
  selectedStationMeasurements: null,
  isStationDetailLoading: false,
  stationsFilter: initialStationsFilter,

  // Satellite Actions
  fetchProvinces: async () => {
    if (get().provinces.length > 0) return;
    try {
      const collection = await co2Service.getProvinces();
      set({ provinces: collection.features });
    } catch (err) {
      console.error('Failed to fetch provinces:', err);
    }
  },

  fetchMetadata: async () => {
    set({ isLoading: true });
    try {
      const metadata = await co2Service.getMetadata();
      const defaultSel = metadata.default_selection;
      const initialSat =
        defaultSel?.satellite || (metadata.satellites.length > 0 ? metadata.satellites[0] : 'OCO2');
      // Kho rỗng thì `default_selection` là null: giữ năm/tháng tạm của initialFilters.
      const initialYear =
        defaultSel?.year ||
        (metadata.available_years.length > 0
          ? metadata.available_years[metadata.available_years.length - 1]
          : get().filters.year);
      const initialMonth = defaultSel?.month || get().filters.month;

      set((state) => ({
        metadata,
        filters: {
          ...state.filters,
          satellites: [initialSat],
          year: initialYear,
          month: initialMonth,
        },
      }));

      await get().refreshAll();
    } catch (err) {
      console.error('Failed to fetch metadata:', err);
      set({ isLoading: false });
    }
  },

  fetchStats: async () => {
    try {
      const stats = await co2Service.getStats(get().filters);
      set({ stats });
    } catch (err) {
      console.error('Failed to fetch stats:', err);
    }
  },

  fetchTimeseries: async () => {
    try {
      const timeseries = await co2Service.getTimeseries(get().filters);
      set({ timeseries });
    } catch (err) {
      console.error('Failed to fetch timeseries:', err);
    }
  },

  fetchHistogram: async () => {
    try {
      const histogram = await co2Service.getHistogram(get().filters);
      set({ histogram });
    } catch (err) {
      console.error('Failed to fetch histogram:', err);
    }
  },

  fetchPoints: async () => {
    try {
      const points = await co2Service.getPoints(get().filters);
      set({ points });
    } catch (err) {
      console.error('Failed to fetch points:', err);
    }
  },

  refreshAll: async () => {
    const requestId = ++latestRequestId;
    set({ isLoading: true });
    const currentFilters = get().filters;
    try {
      const [stats, timeseries, histogram, points] = await Promise.all([
        co2Service.getStats(currentFilters),
        co2Service.getTimeseries(currentFilters),
        co2Service.getHistogram(currentFilters),
        co2Service.getPoints(currentFilters),
      ]);
      // Discard stale responses if a newer request was dispatched while waiting
      if (requestId !== latestRequestId) {
        return;
      }
      set({
        stats,
        timeseries,
        histogram,
        points,
        isLoading: false,
      });
    } catch (err) {
      if (requestId === latestRequestId) {
        console.error('Failed to refresh CO2 analytics data:', err);
        set({ isLoading: false });
      }
    }
  },

  setFilters: async (partial: Partial<ICo2FilterState>) => {
    set((state) => {
      const next = { ...state.filters, ...partial };
      // Đổi nguồn hoặc năm: kỳ quan sát cũ có thể không có dữ liệu ở nguồn mới → đưa về kỳ hợp lệ
      // (một lần cập nhật nên chỉ một lượt fetch, không gọi API với kỳ lỗi thời).
      if (partial.satellites !== undefined || partial.year !== undefined) {
        const { year, month } = clampPeriod(
          state.metadata?.timeline,
          next.satellites,
          next.year,
          next.month,
        );
        next.year = year;
        next.month = month;
      }
      return { filters: next };
    });
    await get().refreshAll();
  },

  setViewportBbox: async (bbox: { min_lat: number; max_lat: number; min_lon: number; max_lon: number } | null) => {
    if (bbox) {
      set((state) => ({
        filters: {
          ...state.filters,
          min_lat: Math.round(bbox.min_lat * 10000) / 10000,
          max_lat: Math.round(bbox.max_lat * 10000) / 10000,
          min_lon: Math.round(bbox.min_lon * 10000) / 10000,
          max_lon: Math.round(bbox.max_lon * 10000) / 10000,
        },
      }));
    } else {
      set((state) => {
        const nextFilters = { ...state.filters };
        delete nextFilters.min_lat;
        delete nextFilters.max_lat;
        delete nextFilters.min_lon;
        delete nextFilters.max_lon;
        return { filters: nextFilters };
      });
    }
    await get().refreshAll();
  },

  setActiveView: (view: ActiveViewType) => {
    set({ activeView: view });
  },

  openPublishModal: () => {
    set({ isPublishModalOpen: true });
  },

  closePublishModal: () => {
    set({ isPublishModalOpen: false });
  },

  // Ground Station Actions
  fetchStations: async (searchQuery?: string, active?: boolean, hasData?: boolean) => {
    set({ isStationsLoading: true });
    try {
      const currentFilter = get().stationsFilter;
      const effectiveFilter = {
        q: searchQuery !== undefined ? searchQuery : currentFilter.q,
        active: active !== undefined ? active : currentFilter.active,
        has_data: hasData !== undefined ? hasData : currentFilter.has_data,
      };

      const params: { q?: string; active?: boolean; has_data?: boolean } = {};
      if (effectiveFilter.q && effectiveFilter.q.trim()) {
        params.q = effectiveFilter.q.trim();
      }
      if (effectiveFilter.active !== null && effectiveFilter.active !== undefined) {
        params.active = effectiveFilter.active;
      }
      if (effectiveFilter.has_data !== null && effectiveFilter.has_data !== undefined) {
        params.has_data = effectiveFilter.has_data;
      }

      const stationsList = await co2Service.getGroundStations(params);
      set({
        stationsList,
        stationsFilter: effectiveFilter,
        isStationsLoading: false,
      });
    } catch (err) {
      console.error('Failed to fetch ground stations:', err);
      set({ isStationsLoading: false });
    }
  },

  selectStation: async (code: string) => {
    set({
      selectedStationCode: code,
      selectedStationDetail: null,
      selectedStationMeasurements: null,
      isStationDetailLoading: true,
    });
    try {
      const detail = await co2Service.getGroundStationDetail(code);
      if (get().selectedStationCode !== code) return;

      let measurements: IStationMeasurementResponse | null = null;
      if (detail.has_data) {
        const defaultParam =
          detail.available_parameters && detail.available_parameters.length > 0
            ? detail.available_parameters[0]
            : 'co';
        try {
          measurements = await co2Service.getGroundStationMeasurements(code, { parameter: defaultParam });
        } catch (measErr) {
          console.error(`Failed to fetch initial measurements for station ${code}:`, measErr);
        }
      }
      if (get().selectedStationCode !== code) return;

      set({
        selectedStationDetail: detail,
        selectedStationMeasurements: measurements,
        isStationDetailLoading: false,
      });
    } catch (err) {
      if (get().selectedStationCode === code) {
        console.error(`Failed to fetch station detail for ${code}:`, err);
        set({ isStationDetailLoading: false });
      }
    }
  },

  setSelectedStationCode: (code: string | null) => {
    if (code) {
      get().selectStation(code);
    } else {
      get().clearSelectedStation();
    }
  },

  fetchStationMeasurements: async (
    code: string,
    params?: IStationMeasurementQueryParams
  ) => {
    try {
      const measurements = await co2Service.getGroundStationMeasurements(code, params);
      if (get().selectedStationCode === code) {
        set({ selectedStationMeasurements: measurements });
      }
    } catch (err) {
      console.error(`Failed to fetch measurements for station ${code}:`, err);
    }
  },

  clearSelectedStation: () => {
    set({
      selectedStationCode: null,
      selectedStationDetail: null,
      selectedStationMeasurements: null,
      isStationDetailLoading: false,
    });
  },

  setStationsFilter: (filter: Partial<IStationFilterState>) => {
    set((state) => ({
      stationsFilter: {
        ...state.stationsFilter,
        ...filter,
      },
    }));
  },
}));
