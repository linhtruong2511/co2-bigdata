import React, { useState, useEffect, useMemo, useCallback, useRef } from 'react';
import {
  X,
  UploadCloud,
  CheckCircle2,
  AlertCircle,
  ExternalLink,
  Layers,
  Sparkles,
  Database,
  Cpu,
  Globe2,
  Check,
  Copy,
  RotateCcw,
  Compass,
  MapPin,
} from 'lucide-react';
import { useCo2Store } from '../../store/useCo2Store.ts';
import { co2Service } from '../../services/co2Api.ts';
import type { IPublishRequest } from '../../types/co2.ts';
import {
  ExportMapPreview,
  calculateArcGisResolution,
  type BBoxCoords,
} from './ExportMapPreview.tsx';

export interface PublishModalProps {
  isOpen?: boolean;
  onClose?: () => void;
}

// Spatial scope options
export type LayerType = 'raster' | 'vector';
export type SpatialScopeType = 'current_bbox' | 'vietnam' | 'custom';
export type GridResolutionType = string;
export type TemporalAggregationType = 'yearly' | 'monthly' | 'seasonal';
export type InterpolationMethodType = 'idw' | 'kriging' | 'nearest';
export type PublishStep = 'idle' | 'submitting' | 'polling' | 'success' | 'error';

const VIETNAM_BBOX: BBoxCoords = {
  min_lat: 8.0,
  max_lat: 24.0,
  min_lon: 102.0,
  max_lon: 110.0,
};

export const PublishModal: React.FC<PublishModalProps> = ({
  isOpen: propIsOpen,
  onClose: propOnClose,
}) => {
  const storeIsOpen = useCo2Store((state) => state.isPublishModalOpen);
  const storeClose = useCo2Store((state) => state.closePublishModal);
  const filters = useCo2Store((state) => state.filters);
  const stats = useCo2Store((state) => state.stats);
  const points = useCo2Store((state) => state.points);
  const currentCameraBbox = useCo2Store((state) => state.currentCameraBbox);

  const isModalOpen = propIsOpen !== undefined ? propIsOpen : storeIsOpen;
  const handleClose = useCallback(() => {
    if (propOnClose) {
      propOnClose();
    } else {
      storeClose();
    }
  }, [propOnClose, storeClose]);

  // Tab state: Raster vs Vector
  const [layerType, setLayerType] = useState<LayerType>('raster');

  // Computed defaults based on active filters
  const defaultLayerName = useMemo(() => {
    const year = filters.year || 2023;
    const month = filters.month && filters.month !== 'all' ? `_m${filters.month}` : '';
    const sat = filters.satellites?.[0]?.toLowerCase() || 'oco2';
    const prefix = layerType === 'raster' ? 'raster' : 'vector';
    return `${sat}_${prefix}_vn_${year}${month}`.toLowerCase();
  }, [filters.year, filters.month, filters.satellites, layerType]);

  const defaultDisplayTitle = useMemo(() => {
    const year = filters.year || 2023;
    const monthLabel =
      filters.month && filters.month !== 'all' ? ` Tháng ${filters.month}` : '';
    const typeLabel = layerType === 'raster' ? 'Lưới Raster Nội suy' : 'Điểm quan trắc Vector';
    return `${typeLabel} Nồng độ CO2 Việt Nam Năm ${year}${monthLabel}`;
  }, [filters.year, filters.month, layerType]);

  // Form states
  const [customLayerName, setCustomLayerName] = useState<string | null>(null);
  const [customDisplayTitle, setCustomDisplayTitle] = useState<string | null>(null);
  const layerName = customLayerName !== null ? customLayerName : defaultLayerName;
  const displayTitle = customDisplayTitle !== null ? customDisplayTitle : defaultDisplayTitle;

  const [spatialScope, setSpatialScope] = useState<SpatialScopeType>('vietnam');
  const [customBbox, setCustomBbox] = useState<BBoxCoords>({
    min_lat: 8.5,
    max_lat: 23.5,
    min_lon: 102.1,
    max_lon: 109.8,
  });

  // ArcGIS Grid Resolution settings
  const [resolutionUnit, setResolutionUnit] = useState<'km' | 'm'>('km');
  const [resolutionValue, setResolutionValue] = useState<number>(10);
  const [isUserOverriddenRes, setIsUserOverriddenRes] = useState<boolean>(false);

  // IDW tuning settings
  const [idwPower, setIdwPower] = useState<number>(2.0);
  const [idwNeighbors, setIdwNeighbors] = useState<number>(15);

  // Vector settings
  const [maxVectorFeatures, setMaxVectorFeatures] = useState<number>(25000);

  // Publishing & Polling states
  const [publishStep, setPublishStep] = useState<PublishStep>('idle');
  const [progress, setProgress] = useState<number>(0);
  const [statusMessage, setStatusMessage] = useState<string>('');
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [datasetUrl, setDatasetUrl] = useState<string>('');
  const [wmsUrl, setWmsUrl] = useState<string>('');
  const [copiedWms, setCopiedWms] = useState<boolean>(false);
  const pollingRef = useRef<number | null>(null);

  // Clear polling interval on unmount
  useEffect(() => {
    return () => {
      if (pollingRef.current) {
        window.clearInterval(pollingRef.current);
      }
    };
  }, []);

  // Close on Escape key
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (
        e.key === 'Escape' &&
        isModalOpen &&
        publishStep !== 'submitting' &&
        publishStep !== 'polling'
      ) {
        handleClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isModalOpen, publishStep, handleClose]);

  // Sanitize layer name: keep only lowercase alphanumeric & underscores
  const handleLayerNameChange = (val: string) => {
    const sanitized = val.toLowerCase().replace(/[^a-z0-9_]/g, '_');
    setCustomLayerName(sanitized);
  };

  // Get active bounding box based on selected scope
  const activeBbox = useMemo<BBoxCoords>(() => {
    if (spatialScope === 'vietnam') {
      return VIETNAM_BBOX;
    }
    if (spatialScope === 'current_bbox') {
      if (currentCameraBbox) {
        return currentCameraBbox;
      }
      if (
        filters.min_lat !== undefined &&
        filters.max_lat !== undefined &&
        filters.min_lon !== undefined &&
        filters.max_lon !== undefined
      ) {
        return {
          min_lat: filters.min_lat,
          max_lat: filters.max_lat,
          min_lon: filters.min_lon,
          max_lon: filters.max_lon,
        };
      }
      return VIETNAM_BBOX;
    }
    return customBbox;
  }, [spatialScope, currentCameraBbox, filters, customBbox]);

  // Tự động tính toán và điền sẵn độ phân giải ô lưới ArcGIS khi phạm vi BBox thay đổi
  useEffect(() => {
    if (!isUserOverriddenRes) {
      const optimalKm = calculateArcGisResolution(activeBbox);
      setResolutionValue(resolutionUnit === 'm' ? optimalKm * 1000 : optimalKm);
    }
  }, [activeBbox, isUserOverriddenRes, resolutionUnit]);

  // Chuyển đổi qua lại giữa đơn vị Kilomet (km) và Met (m)
  const handleToggleUnit = (newUnit: 'km' | 'm') => {
    if (newUnit === resolutionUnit) return;
    if (newUnit === 'm') {
      setResolutionValue((prev) => Math.round(prev * 1000));
    } else {
      setResolutionValue((prev) => Math.max(1, Math.round((prev / 1000) * 10) / 10));
    }
    setResolutionUnit(newUnit);
  };

  const handleResolutionChange = (val: number) => {
    setIsUserOverriddenRes(true);
    setResolutionValue(val);
  };

  const handleResetAutoResolution = () => {
    setIsUserOverriddenRes(false);
    const optimalKm = calculateArcGisResolution(activeBbox);
    setResolutionValue(resolutionUnit === 'm' ? optimalKm * 1000 : optimalKm);
  };

  // Giá trị độ phân giải thực tế tính theo Kilomet để gửi cho backend
  const effectiveResolutionKm = useMemo(() => {
    const rawKm = resolutionUnit === 'm' ? resolutionValue / 1000 : resolutionValue;
    return Math.max(0.1, isNaN(rawKm) ? 10 : rawKm);
  }, [resolutionUnit, resolutionValue]);

  // Projected CRS detection
  const isVietnamCRS = useMemo(() => {
    return (
      activeBbox.min_lat >= 6.0 &&
      activeBbox.max_lat <= 25.0 &&
      activeBbox.min_lon >= 101.0 &&
      activeBbox.max_lon <= 112.0
    );
  }, [activeBbox]);

  const targetCrsDisplay = isVietnamCRS
    ? 'VN-2000 / UTM Zone 48N (EPSG:3405)'
    : 'WGS 84 / UTM Zone tự động';

  // Calculate dynamic resource estimates & raster matrix properties
  const estimates = useMemo(() => {
    const resKm = effectiveResolutionKm;
    const latKm = Math.max(1.0, (activeBbox.max_lat - activeBbox.min_lat) * 111.0);
    const lonKm = Math.max(1.0, (activeBbox.max_lon - activeBbox.min_lon) * 105.0);

    const rows = Math.max(1, Math.round(latKm / resKm));
    const cols = Math.max(1, Math.round(lonKm / resKm));
    const totalPixels = rows * cols;

    const rawBytes = totalPixels * 4;
    const compressedBytes = Math.max(200000, Math.round(rawBytes * 0.4));
    const fileSizeMB = (compressedBytes / (1024 * 1024)).toFixed(1);

    const timeSeconds = Math.max(1.0, Math.min(30.0, totalPixels / 15000));
    const soundings = stats?.total_soundings ?? 10000;

    return {
      fileSize: layerType === 'raster' ? `~${fileSizeMB} MB` : `~${(Math.min(soundings, maxVectorFeatures) * 0.0003).toFixed(1)} MB`,
      time: `~${timeSeconds.toFixed(1)}s`,
      dimensions: layerType === 'raster' ? `${cols} × ${rows} ô lưới` : `${Math.min(soundings, maxVectorFeatures).toLocaleString('vi-VN')} điểm`,
      cols,
      rows,
      totalPixels,
      soundingsFormatted: soundings.toLocaleString('vi-VN'),
    };
  }, [activeBbox, effectiveResolutionKm, layerType, maxVectorFeatures, stats?.total_soundings]);

  // Execute Real Publish Pipeline
  const handleStartPublish = async () => {
    setPublishStep('submitting');
    setProgress(15);
    setStatusMessage('Đang chuẩn bị trích xuất dữ liệu từ Parquet Data Lake...');
    setErrorMessage(null);

    const payload: IPublishRequest = {
      layer_type: layerType,
      layer_name: layerName,
      display_title: displayTitle,
      min_lat: activeBbox.min_lat,
      max_lat: activeBbox.max_lat,
      min_lon: activeBbox.min_lon,
      max_lon: activeBbox.max_lon,
      year: filters.year || 2023,
      month: filters.month && filters.month !== 'all' ? filters.month : undefined,
      satellites: filters.satellites && filters.satellites.length > 0 ? filters.satellites : ['OCO2'],
      quality_flag: filters.quality_flag !== undefined ? filters.quality_flag : 0,
      resolution_km: effectiveResolutionKm,
      interpolation_method: 'idw',
      idw_power: idwPower,
      idw_k_neighbors: idwNeighbors,
      max_features: maxVectorFeatures,
    };

    try {
      const res = await co2Service.publishDataset(payload);
      const execId = res.execution_id;

      setProgress(40);
      setPublishStep('polling');
      setStatusMessage('Đã chuyển tệp sang GeoNode Importer. Đang xếp hàng xử lý...');

      if (pollingRef.current) {
        window.clearInterval(pollingRef.current);
      }

      pollingRef.current = window.setInterval(async () => {
        try {
          const statusRes = await co2Service.getPublishStatus(execId, layerName, displayTitle);
          setProgress(statusRes.progress_percent || 50);
          setStatusMessage(statusRes.step_message || 'Đang xử lý...');

          if (statusRes.status === 'finished') {
            if (pollingRef.current) window.clearInterval(pollingRef.current);
            setPublishStep('success');
            setProgress(100);
            setStatusMessage('Xuất bản thành công lên GeoNode Spatial CMS!');
            setDatasetUrl(statusRes.dataset_url || `/catalogue/#/dataset/${layerName}`);
            setWmsUrl(
              statusRes.wms_url ||
                `http://localhost/geoserver/geonode/wms?service=WMS&version=1.3.0&request=GetMap&layers=geonode:${layerName}`
            );
          } else if (statusRes.status === 'failed') {
            if (pollingRef.current) window.clearInterval(pollingRef.current);
            setPublishStep('error');
            setErrorMessage(statusRes.error || 'Quá trình nạp dữ liệu tại GeoNode bị lỗi.');
          }
        } catch (err: any) {
          console.warn('Polling status warning:', err);
        }
      }, 1500);
    } catch (err: any) {
      setPublishStep('error');
      const detail = err.response?.data?.detail || err.message || 'Lỗi khi gửi yêu cầu xuất bản';
      setErrorMessage(detail);
    }
  };

  const handleCopyWms = () => {
    const finalUrl =
      wmsUrl ||
      `http://localhost/geoserver/geonode/wms?service=WMS&version=1.3.0&request=GetMap&layers=geonode:${layerName}`;
    navigator.clipboard.writeText(finalUrl);
    setCopiedWms(true);
    setTimeout(() => setCopiedWms(false), 2500);
  };

  const handleReset = () => {
    if (pollingRef.current) window.clearInterval(pollingRef.current);
    setPublishStep('idle');
    setProgress(0);
    setStatusMessage('');
    setErrorMessage(null);
    setCustomLayerName(null);
    setCustomDisplayTitle(null);
    setIsUserOverriddenRes(false);
  };

  if (!isModalOpen) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 backdrop-blur-xs p-4 animate-in fade-in duration-200 select-none overflow-y-auto"
      onClick={(e) => {
        if (
          e.target === e.currentTarget &&
          publishStep !== 'submitting' &&
          publishStep !== 'polling'
        ) {
          handleClose();
        }
      }}
      role="dialog"
      aria-modal="true"
      aria-labelledby="publish-modal-title"
    >
      <div
        className={`relative bg-white border border-slate-200 shadow-2xl rounded-2xl text-slate-800 overflow-hidden flex flex-col my-auto transition-all duration-300 animate-in zoom-in-95 ${
          publishStep === 'idle' && spatialScope === 'custom'
            ? 'max-w-6xl w-full'
            : 'max-w-2xl w-full'
        }`}
      >
        {/* Modal Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-200 bg-slate-50/80">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-50 text-emerald-600 border border-emerald-200 shadow-xs">
              <UploadCloud className="h-5 w-5" />
            </div>
            <div>
              <h2
                id="publish-modal-title"
                className="text-base font-bold text-slate-900 leading-tight"
              >
                Xuất Bản Lớp Dữ Liệu Lên GeoNode Spatial CMS
              </h2>
              <p className="text-xs text-slate-500 font-medium">
                Tích hợp tự động GeoNode Importer &amp; GeoServer OGC Services
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={handleClose}
            disabled={publishStep === 'submitting' || publishStep === 'polling'}
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-600 hover:bg-slate-200/60 disabled:opacity-30 disabled:pointer-events-none transition-colors"
            title="Đóng cửa sổ"
            aria-label="Đóng"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Modal Body */}
        <div className="p-6 overflow-y-auto max-h-[calc(85vh-130px)] space-y-5">
          {/* Format Selection Tabs (Only in Idle State) */}
          {publishStep === 'idle' && (
            <div className="flex items-center bg-slate-100 p-1 rounded-xl gap-1 border border-slate-200">
              <button
                type="button"
                onClick={() => {
                  setLayerType('raster');
                  setCustomLayerName(null);
                  setCustomDisplayTitle(null);
                }}
                className={`flex-1 flex items-center justify-center gap-2 py-2 px-3 rounded-lg text-xs font-semibold transition-all ${
                  layerType === 'raster'
                    ? 'bg-white text-emerald-700 shadow-xs ring-1 ring-slate-200/50'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                <Layers className="h-4 w-4 text-emerald-600" />
                <span>Bản đồ Nội suy Raster (GeoTIFF)</span>
              </button>
              <button
                type="button"
                onClick={() => {
                  setLayerType('vector');
                  setCustomLayerName(null);
                  setCustomDisplayTitle(null);
                }}
                className={`flex-1 flex items-center justify-center gap-2 py-2 px-3 rounded-lg text-xs font-semibold transition-all ${
                  layerType === 'vector'
                    ? 'bg-white text-blue-700 shadow-xs ring-1 ring-slate-200/50'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                <MapPin className="h-4 w-4 text-blue-600" />
                <span>Điểm quan trắc Vector (GeoJSON)</span>
              </button>
            </div>
          )}

          {/* Success View */}
          {publishStep === 'success' ? (
            <div className="space-y-6 py-2 animate-in fade-in zoom-in-95 duration-200">
              <div className="flex flex-col items-center text-center p-6 bg-emerald-50/60 border border-emerald-200 rounded-2xl shadow-xs">
                <div className="h-14 w-14 rounded-full bg-emerald-100 text-emerald-600 flex items-center justify-center mb-3 ring-8 ring-emerald-50 animate-bounce">
                  <CheckCircle2 className="h-8 w-8" />
                </div>
                <h3 className="text-lg font-bold text-slate-900">
                  Xuất Bản {layerType === 'raster' ? 'Raster GeoTIFF' : 'Vector GeoJSON'} Thành Công!
                </h3>
                <p className="text-xs text-slate-600 max-w-md mt-1 leading-relaxed">
                  Lớp dữ liệu nồng độ CO2 đã được đăng ký tự động lên GeoServer và cổng thông tin GeoNode.
                </p>

                {/* Published Layer Info Box */}
                <div className="w-full mt-4 p-3.5 bg-white border border-emerald-200 rounded-xl text-left space-y-2 text-xs shadow-xs">
                  <div className="flex items-center justify-between pb-2 border-b border-slate-100">
                    <span className="text-slate-500 font-medium">Tên lớp dữ liệu:</span>
                    <span className="font-mono font-semibold text-emerald-800 bg-emerald-50 px-2 py-0.5 rounded border border-emerald-200">
                      {layerName}
                    </span>
                  </div>
                  <div className="flex items-center justify-between pb-2 border-b border-slate-100">
                    <span className="text-slate-500 font-medium">Tiêu đề (Title):</span>
                    <span className="font-medium text-slate-800 truncate max-w-[280px]">
                      {displayTitle}
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-2 pt-1 text-[11px] text-slate-600">
                    <div>
                      <span className="text-slate-400">Định dạng: </span>
                      <strong className="text-slate-700 uppercase">{layerType}</strong>
                    </div>
                    <div>
                      <span className="text-slate-400">Hệ toạ độ: </span>
                      <strong className="text-slate-700">{targetCrsDisplay}</strong>
                    </div>
                    <div>
                      <span className="text-slate-400">Độ phân giải: </span>
                      <strong className="text-slate-700">
                        {layerType === 'raster' ? `${effectiveResolutionKm} km` : 'Điểm toạ độ thực'}
                      </strong>
                    </div>
                    <div>
                      <span className="text-slate-400">Quy mô: </span>
                      <strong className="text-slate-700">{estimates.dimensions}</strong>
                    </div>
                  </div>
                </div>
              </div>

              {/* Action Buttons for Success */}
              <div className="flex flex-col sm:flex-row items-center gap-3">
                <a
                  href={datasetUrl || `http://localhost/catalogue/#/dataset/${layerName}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="w-full sm:flex-1 inline-flex items-center justify-center gap-2 px-4 py-2.5 bg-emerald-600 hover:bg-emerald-700 active:bg-emerald-800 text-white font-semibold text-xs rounded-xl shadow-sm transition-all text-center"
                >
                  <ExternalLink className="h-4 w-4" />
                  <span>Mở trên GeoNode Portal</span>
                </a>
                <button
                  type="button"
                  onClick={handleCopyWms}
                  className="w-full sm:w-auto inline-flex items-center justify-center gap-1.5 px-4 py-2.5 bg-white border border-slate-300 hover:bg-slate-50 active:bg-slate-100 text-slate-700 font-semibold text-xs rounded-xl transition-all"
                >
                  {copiedWms ? (
                    <>
                      <Check className="h-4 w-4 text-emerald-600" />
                      <span className="text-emerald-700">Đã sao chép!</span>
                    </>
                  ) : (
                    <>
                      <Copy className="h-4 w-4 text-slate-500" />
                      <span>Sao chép WMS</span>
                    </>
                  )}
                </button>
                <button
                  type="button"
                  onClick={handleReset}
                  className="w-full sm:w-auto inline-flex items-center justify-center gap-1.5 px-4 py-2.5 bg-white border border-slate-300 hover:bg-slate-50 active:bg-slate-100 text-slate-700 font-semibold text-xs rounded-xl transition-all"
                >
                  <RotateCcw className="h-4 w-4 text-slate-500" />
                  <span>Cấu hình lớp mới</span>
                </button>
              </div>
            </div>
          ) : publishStep === 'error' ? (
            /* Error View */
            <div className="py-6 px-4 space-y-5 text-center animate-in fade-in duration-200">
              <div className="flex flex-col items-center p-5 bg-rose-50 border border-rose-200 rounded-2xl">
                <AlertCircle className="h-10 w-10 text-rose-600 mb-2" />
                <h3 className="text-sm font-bold text-rose-900">Xuất bản thất bại</h3>
                <p className="text-xs text-rose-700 mt-1 max-w-md font-mono break-words">
                  {errorMessage || 'Đã xảy ra lỗi không xác định trong quá trình xuất bản.'}
                </p>
              </div>
              <div className="flex justify-center gap-3">
                <button
                  type="button"
                  onClick={handleReset}
                  className="px-4 py-2 text-xs font-semibold rounded-lg bg-white border border-slate-300 text-slate-700 hover:bg-slate-50"
                >
                  Quay lại cấu hình
                </button>
                <button
                  type="button"
                  onClick={handleStartPublish}
                  className="px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 text-white hover:bg-emerald-700"
                >
                  Thử lại
                </button>
              </div>
            </div>
          ) : publishStep === 'submitting' || publishStep === 'polling' ? (
            /* Live Progress View */
            <div className="py-8 px-4 space-y-6 text-center animate-in fade-in duration-200">
              <div className="max-w-md mx-auto space-y-3">
                <div className="flex items-center justify-between text-xs font-semibold text-slate-700">
                  <span className="flex items-center gap-1.5 text-emerald-700">
                    <Sparkles className="h-4 w-4 animate-spin text-emerald-600" />
                    <span>
                      Tiến trình xuất bản {layerType === 'raster' ? 'Raster IDW' : 'Vector Soundings'}
                    </span>
                  </span>
                  <span className="font-mono text-emerald-700 font-bold">{progress}%</span>
                </div>

                {/* Progress bar container */}
                <div className="w-full bg-slate-100 rounded-full h-3.5 overflow-hidden p-0.5 border border-slate-200 shadow-inner">
                  <div
                    className="bg-gradient-to-r from-emerald-500 to-teal-500 h-full rounded-full transition-all duration-500 ease-out shadow-xs"
                    style={{ width: `${progress}%` }}
                  />
                </div>

                <p className="text-xs font-medium text-slate-600">{statusMessage}</p>
              </div>

              {/* 3 Step Badges */}
              <div className="grid grid-cols-3 gap-2.5 max-w-lg mx-auto pt-2">
                <div
                  className={`p-3 rounded-xl border text-left transition-all ${
                    progress >= 30
                      ? 'bg-emerald-50 border-emerald-300 text-emerald-900'
                      : 'bg-slate-50 border-slate-200 text-slate-400'
                  }`}
                >
                  <div className="flex items-center gap-1.5 font-bold text-xs mb-1">
                    <Database className="h-3.5 w-3.5" />
                    <span>Bước 1</span>
                  </div>
                  <div className="text-[11px] leading-tight">DuckDB Filter &amp; Export</div>
                </div>

                <div
                  className={`p-3 rounded-xl border text-left transition-all ${
                    progress >= 85
                      ? 'bg-emerald-50 border-emerald-300 text-emerald-900'
                      : progress >= 30
                      ? 'bg-blue-50 border-blue-300 text-blue-900 animate-pulse'
                      : 'bg-slate-50 border-slate-200 text-slate-400'
                  }`}
                >
                  <div className="flex items-center gap-1.5 font-bold text-xs mb-1">
                    <Cpu className="h-3.5 w-3.5" />
                    <span>Bước 2</span>
                  </div>
                  <div className="text-[11px] leading-tight">
                    {layerType === 'raster' ? 'Nội suy Lưới Metric IDW' : 'Chuẩn hóa OGC GeoJSON'}
                  </div>
                </div>

                <div
                  className={`p-3 rounded-xl border text-left transition-all ${
                    progress >= 100
                      ? 'bg-emerald-50 border-emerald-300 text-emerald-900'
                      : progress >= 85
                      ? 'bg-blue-50 border-blue-300 text-blue-900 animate-pulse'
                      : 'bg-slate-50 border-slate-200 text-slate-400'
                  }`}
                >
                  <div className="flex items-center gap-1.5 font-bold text-xs mb-1">
                    <Globe2 className="h-3.5 w-3.5" />
                    <span>Bước 3</span>
                  </div>
                  <div className="text-[11px] leading-tight">GeoNode &amp; GeoServer WMS</div>
                </div>
              </div>

              <div className="text-[11px] text-slate-400 italic">
                Hệ thống đang đồng bộ với GeoNode Importer API qua nền tảng Celery...
              </div>
            </div>
          ) : (
            /* Idle Form View - Adaptive 1 or 2 Columns */
            <div className={spatialScope === 'custom' ? 'grid grid-cols-1 lg:grid-cols-12 gap-5' : 'space-y-4'}>
              {/* Left Column: Form Fields Section */}
              <div className={spatialScope === 'custom' ? 'lg:col-span-5 space-y-4 max-h-[calc(85vh-200px)] overflow-y-auto pr-1' : 'space-y-4'}>
                {/* 1. Layer Name & Display Title */}
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label
                      htmlFor="layer-name-input"
                      className="block text-xs font-semibold text-slate-700 mb-1"
                    >
                      Tên Layer (GeoNode Identifier) <span className="text-rose-500">*</span>
                    </label>
                    <input
                      id="layer-name-input"
                      type="text"
                      value={layerName}
                      onChange={(e) => handleLayerNameChange(e.target.value)}
                      placeholder="co2_raster_vn_2023"
                      className="w-full px-3 py-1.5 text-xs font-mono rounded-lg border border-slate-300 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-500 focus:border-emerald-500 transition-all text-slate-800"
                    />
                    <span className="text-[10px] text-slate-500 mt-0.5 block truncate">
                      VD: <code>{defaultLayerName}</code>
                    </span>
                  </div>

                  <div>
                    <label
                      htmlFor="display-title-input"
                      className="block text-xs font-semibold text-slate-700 mb-1"
                    >
                      Tiêu đề hiển thị (Display Title) <span className="text-rose-500">*</span>
                    </label>
                    <input
                      id="display-title-input"
                      type="text"
                      value={displayTitle}
                      onChange={(e) => setCustomDisplayTitle(e.target.value)}
                      placeholder="Bản đồ Nồng độ CO2 Việt Nam 2023"
                      className="w-full px-3 py-1.5 text-xs rounded-lg border border-slate-300 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-500 focus:border-emerald-500 transition-all text-slate-800"
                    />
                    <span className="text-[10px] text-slate-500 mt-0.5 block truncate">
                      Hiển thị danh mục Dataset
                    </span>
                  </div>
                </div>

                {/* 2. Spatial Scope Selection */}
                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1.5">
                    Phạm vi không gian xuất bản (Spatial Scope)
                  </label>
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                    <button
                      type="button"
                      onClick={() => setSpatialScope('current_bbox')}
                      className={`p-2.5 text-left rounded-xl border transition-all text-xs flex flex-col justify-between ${
                        spatialScope === 'current_bbox'
                          ? 'border-emerald-500 bg-emerald-50/70 text-emerald-950 ring-1 ring-emerald-500 font-semibold'
                          : 'border-slate-200 bg-white hover:bg-slate-50 text-slate-700'
                      }`}
                    >
                      <div className="flex items-center justify-between mb-1">
                        <span className="font-semibold">BBox đang xem</span>
                        {spatialScope === 'current_bbox' && (
                          <Check className="h-3.5 w-3.5 text-emerald-600" />
                        )}
                      </div>
                      <span className="text-[11px] text-slate-500 truncate">
                        {currentCameraBbox
                          ? `${currentCameraBbox.min_lat.toFixed(1)}°-${currentCameraBbox.max_lat.toFixed(1)}°N`
                          : 'Khung nhìn hiện tại'}
                      </span>
                    </button>

                    <button
                      type="button"
                      onClick={() => setSpatialScope('vietnam')}
                      className={`p-2.5 text-left rounded-xl border transition-all text-xs flex flex-col justify-between ${
                        spatialScope === 'vietnam'
                          ? 'border-emerald-500 bg-emerald-50/70 text-emerald-950 ring-1 ring-emerald-500 font-semibold'
                          : 'border-slate-200 bg-white hover:bg-slate-50 text-slate-700'
                      }`}
                    >
                      <div className="flex items-center justify-between mb-1">
                        <span className="font-semibold">Toàn lãnh thổ VN</span>
                        {spatialScope === 'vietnam' && (
                          <Check className="h-3.5 w-3.5 text-emerald-600" />
                        )}
                      </div>
                      <span className="text-[11px] text-slate-500">8° - 24°N • 102° - 110°E</span>
                    </button>

                    <button
                      type="button"
                      onClick={() => setSpatialScope('custom')}
                      className={`p-2.5 text-left rounded-xl border transition-all text-xs flex flex-col justify-between ${
                        spatialScope === 'custom'
                          ? 'border-emerald-500 bg-emerald-50/70 text-emerald-950 ring-1 ring-emerald-500 font-semibold'
                          : 'border-slate-200 bg-white hover:bg-slate-50 text-slate-700'
                      }`}
                    >
                      <div className="flex items-center justify-between mb-1">
                        <span className="font-semibold">Tùy chỉnh tọa độ</span>
                        {spatialScope === 'custom' && (
                          <Check className="h-3.5 w-3.5 text-emerald-600" />
                        )}
                      </div>
                      <span className="text-[11px] text-slate-500">Kéo vẽ trên bản đồ</span>
                    </button>
                  </div>

                  {/* Custom Bounding Box Numeric Inputs */}
                  {spatialScope === 'custom' && (
                    <div className="mt-2.5 p-3 bg-slate-50 rounded-xl border border-slate-200 grid grid-cols-2 gap-2 text-xs">
                      <div>
                        <span className="text-[10px] text-slate-500 block mb-0.5">Vĩ độ Nam (Min Lat)</span>
                        <input
                          type="number"
                          step="0.01"
                          value={customBbox.min_lat}
                          onChange={(e) =>
                            setCustomBbox({ ...customBbox, min_lat: parseFloat(e.target.value) || 0 })
                          }
                          className="w-full px-2 py-1 text-xs border border-slate-300 rounded-lg bg-white text-slate-800 font-mono"
                        />
                      </div>
                      <div>
                        <span className="text-[10px] text-slate-500 block mb-0.5">Vĩ độ Bắc (Max Lat)</span>
                        <input
                          type="number"
                          step="0.01"
                          value={customBbox.max_lat}
                          onChange={(e) =>
                            setCustomBbox({ ...customBbox, max_lat: parseFloat(e.target.value) || 0 })
                          }
                          className="w-full px-2 py-1 text-xs border border-slate-300 rounded-lg bg-white text-slate-800 font-mono"
                        />
                      </div>
                      <div>
                        <span className="text-[10px] text-slate-500 block mb-0.5">Kinh độ Tây (Min Lon)</span>
                        <input
                          type="number"
                          step="0.01"
                          value={customBbox.min_lon}
                          onChange={(e) =>
                            setCustomBbox({ ...customBbox, min_lon: parseFloat(e.target.value) || 0 })
                          }
                          className="w-full px-2 py-1 text-xs border border-slate-300 rounded-lg bg-white text-slate-800 font-mono"
                        />
                      </div>
                      <div>
                        <span className="text-[10px] text-slate-500 block mb-0.5">Kinh độ Đông (Max Lon)</span>
                        <input
                          type="number"
                          step="0.01"
                          value={customBbox.max_lon}
                          onChange={(e) =>
                            setCustomBbox({ ...customBbox, max_lon: parseFloat(e.target.value) || 0 })
                          }
                          className="w-full px-2 py-1 text-xs border border-slate-300 rounded-lg bg-white text-slate-800 font-mono"
                        />
                      </div>
                    </div>
                  )}
                </div>

                {/* 3. Controls specific to Raster vs Vector */}
                {layerType === 'raster' ? (
                  <>
                    {/* Grid Resolution Selection (ArcGIS Style) */}
                    <div className="p-3 bg-slate-50 rounded-xl border border-slate-200 space-y-2.5">
                      <div className="flex items-center justify-between">
                        <label htmlFor="resolution-input" className="block text-xs font-semibold text-slate-700">
                          Độ phân giải ô lưới (Cell Size)
                        </label>
                        <div className="flex items-center gap-1.5">
                          <span className="text-[10px] text-slate-400">Đơn vị:</span>
                          <div className="inline-flex rounded-lg border border-slate-300 p-0.5 bg-white text-[11px] font-semibold">
                            <button
                              type="button"
                              onClick={() => handleToggleUnit('km')}
                              className={`px-2 py-0.5 rounded-md transition-all ${
                                resolutionUnit === 'km'
                                  ? 'bg-emerald-600 text-white shadow-xs'
                                  : 'text-slate-600 hover:text-slate-900'
                              }`}
                            >
                              km
                            </button>
                            <button
                              type="button"
                              onClick={() => handleToggleUnit('m')}
                              className={`px-2 py-0.5 rounded-md transition-all ${
                                resolutionUnit === 'm'
                                  ? 'bg-emerald-600 text-white shadow-xs'
                                  : 'text-slate-600 hover:text-slate-900'
                              }`}
                            >
                              m
                            </button>
                          </div>
                        </div>
                      </div>

                      <div className="flex items-center gap-2">
                        <div className="relative flex-1">
                          <input
                            id="resolution-input"
                            type="number"
                            min={resolutionUnit === 'km' ? 0.5 : 500}
                            step={resolutionUnit === 'km' ? 0.5 : 100}
                            value={resolutionValue}
                            onChange={(e) => handleResolutionChange(parseFloat(e.target.value) || 0)}
                            className="w-full px-3 py-1.5 text-xs font-mono font-bold rounded-lg border border-slate-300 bg-white text-slate-800 focus:outline-none focus:ring-2 focus:ring-emerald-500 focus:border-emerald-500 transition-all pr-12"
                          />
                          <span className="absolute right-3 top-1/2 -translate-y-1/2 text-xs font-semibold text-slate-400 pointer-events-none uppercase">
                            {resolutionUnit}
                          </span>
                        </div>

                        {isUserOverriddenRes && (
                          <button
                            type="button"
                            onClick={handleResetAutoResolution}
                            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-[11px] font-semibold text-emerald-700 shadow-xs transition-colors shrink-0"
                            title="Đặt lại theo độ phân giải tự động tính chuẩn ArcGIS"
                          >
                            <RotateCcw className="h-3 w-3" />
                            <span>Tự tính lại</span>
                          </button>
                        )}
                      </div>

                      {/* Real-time Raster Matrix Info */}
                      <div className="p-2 bg-white rounded-lg border border-slate-200/80 grid grid-cols-3 gap-2 text-center text-[11px]">
                        <div>
                          <span className="text-[10px] text-slate-400 block">Số cột (Cols)</span>
                          <strong className="text-slate-800 font-mono font-semibold">{estimates.cols} px</strong>
                        </div>
                        <div>
                          <span className="text-[10px] text-slate-400 block">Số hàng (Rows)</span>
                          <strong className="text-slate-800 font-mono font-semibold">{estimates.rows} px</strong>
                        </div>
                        <div>
                          <span className="text-[10px] text-slate-400 block">Tổng ô lưới</span>
                          <strong className="text-emerald-700 font-mono font-semibold">{estimates.totalPixels.toLocaleString('vi-VN')}</strong>
                        </div>
                      </div>

                      <div className="flex items-center justify-between text-[10px] text-slate-500">
                        <span>
                          {isUserOverriddenRes ? (
                            <span className="text-amber-600 font-medium">⚠️ Đang dùng độ phân giải tự nhập</span>
                          ) : (
                            <span className="text-emerald-600 font-medium">✨ Tự động tối ưu theo chuẩn ArcGIS</span>
                          )}
                        </span>
                        <span className="font-mono">{effectiveResolutionKm >= 1.0 ? `${effectiveResolutionKm} km/cell` : `${Math.round(effectiveResolutionKm * 1000)} m/cell`}</span>
                      </div>
                    </div>

                    {/* IDW Tuning Parameters */}
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 p-3 bg-slate-50 rounded-xl border border-slate-200">
                      <div>
                        <label className="block text-[11px] font-semibold text-slate-700 mb-1">
                          Hệ số suy giảm khoảng cách (p = {idwPower})
                        </label>
                        <input
                          type="range"
                          min="1.0"
                          max="4.0"
                          step="0.5"
                          value={idwPower}
                          onChange={(e) => setIdwPower(parseFloat(e.target.value))}
                          className="w-full accent-emerald-600"
                        />
                        <div className="flex justify-between text-[10px] text-slate-400">
                          <span>1.0 (Mịn)</span>
                          <span>2.0 (Chuẩn)</span>
                          <span>4.0 (Tập trung)</span>
                        </div>
                      </div>

                      <div>
                        <label className="block text-[11px] font-semibold text-slate-700 mb-1">
                          Số điểm tham chiếu (k = {idwNeighbors})
                        </label>
                        <input
                          type="range"
                          min="5"
                          max="30"
                          step="5"
                          value={idwNeighbors}
                          onChange={(e) => setIdwNeighbors(parseInt(e.target.value, 10))}
                          className="w-full accent-emerald-600"
                        />
                        <div className="flex justify-between text-[10px] text-slate-400">
                          <span>5 điểm</span>
                          <span>15 điểm</span>
                          <span>30 điểm</span>
                        </div>
                      </div>
                    </div>
                  </>
                ) : (
                  /* Vector Configuration */
                  <div className="p-3 bg-slate-50 rounded-xl border border-slate-200 space-y-2">
                    <label className="block text-xs font-semibold text-slate-700">
                      Giới hạn số lượng điểm xuất bản (Max Soundings)
                    </label>
                    <div className="flex items-center gap-3">
                      <input
                        type="range"
                        min="1000"
                        max="25000"
                        step="1000"
                        value={maxVectorFeatures}
                        onChange={(e) => setMaxVectorFeatures(parseInt(e.target.value, 10))}
                        className="flex-1 accent-blue-600"
                      />
                      <span className="font-mono text-xs font-bold text-blue-800 bg-blue-50 border border-blue-200 px-2 py-1 rounded">
                        {maxVectorFeatures.toLocaleString('vi-VN')} điểm
                      </span>
                    </div>
                    <p className="text-[11px] text-slate-500">
                      Nếu dữ liệu trong vùng vượt quá giới hạn, hệ thống sẽ lấy mẫu đại diện đều (uniform downsampling) để bảo vệ hiệu năng PostGIS.
                    </p>
                  </div>
                )}

                {/* 4. Resource Estimation Box */}
                <div className="p-3.5 bg-slate-50 border border-slate-200 rounded-xl space-y-2">
                  <div className="flex items-center justify-between text-xs font-bold text-slate-700 border-b border-slate-200 pb-1.5">
                    <span className="flex items-center gap-1.5">
                      <Compass className="h-4 w-4 text-emerald-600" />
                      <span>Thống kê tài nguyên ước tính (Resource Estimation)</span>
                    </span>
                    <span className="text-[10px] font-normal text-slate-500">
                      Tính toán từ cấu hình hiện tại
                    </span>
                  </div>

                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs pt-1">
                    <div className="p-2 bg-white rounded-lg border border-slate-200">
                      <span className="text-[10px] text-slate-500 block">Dung lượng ước tính</span>
                      <strong className="text-slate-900 font-semibold">{estimates.fileSize}</strong>
                    </div>

                    <div className="p-2 bg-white rounded-lg border border-slate-200">
                      <span className="text-[10px] text-slate-500 block">Điểm quét khả dụng</span>
                      <strong className="text-slate-900 font-semibold">{estimates.soundingsFormatted}</strong>
                    </div>

                    <div className="p-2 bg-white rounded-lg border border-slate-200">
                      <span className="text-[10px] text-slate-500 block">Thời gian xử lý</span>
                      <strong className="text-slate-900 font-semibold">{estimates.time}</strong>
                    </div>

                    <div className="p-2 bg-white rounded-lg border border-slate-200">
                      <span className="text-[10px] text-slate-500 block">Quy mô đầu ra</span>
                      <strong className="text-slate-900 font-semibold">{estimates.dimensions}</strong>
                    </div>
                  </div>
                </div>
              </div>

              {/* Right Column: Interactive Map Preview (Only in Custom Scope) */}
              {spatialScope === 'custom' && (
                <div className="lg:col-span-7 flex flex-col min-h-[460px] h-full">
                  <ExportMapPreview
                    bbox={customBbox}
                    onBboxChange={setCustomBbox}
                    points={points?.data || []}
                    className="h-full min-h-[460px] shadow-xs"
                  />
                </div>
              )}
            </div>
          )}
        </div>

        {/* Modal Footer */}
        {publishStep === 'idle' && (
          <div className="flex items-center justify-between px-6 py-3.5 border-t border-slate-200 bg-slate-50/80">
            <span className="text-[11px] text-slate-500 flex items-center gap-1">
              <Layers className="h-3.5 w-3.5 text-slate-400" />
              <span>Hệ toạ độ xuất bản: {isVietnamCRS ? 'EPSG:3405' : 'UTM'}</span>
            </span>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleClose}
                className="px-4 py-2 text-xs font-semibold rounded-lg bg-white border border-slate-300 text-slate-700 hover:bg-slate-50 active:bg-slate-100 transition-colors shadow-xs"
              >
                Hủy bỏ
              </button>
              <button
                type="button"
                onClick={handleStartPublish}
                disabled={!layerName.trim() || !displayTitle.trim()}
                className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-700 active:bg-emerald-800 disabled:opacity-50 text-white shadow-sm transition-all focus:outline-none focus:ring-2 focus:ring-emerald-500 focus:ring-offset-1 cursor-pointer"
              >
                <UploadCloud className="h-4 w-4" />
                <span>Bắt đầu xuất bản ({layerType === 'raster' ? 'Raster' : 'Vector'})</span>
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
