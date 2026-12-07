import React from 'react';
import { Network, Lock } from 'lucide-react';

export const ServiceTopology: React.FC = () => {
  const services = [
    { name: 'Nginx Reverse Proxy', port: 'Port 80/443', status: 'healthy' },
    { name: 'CO2 FastAPI + DuckDB', port: 'Port 8001', status: 'healthy' },
    { name: 'GeoNode Django CMS', port: 'Port 8000', status: 'healthy' },
    { name: 'GeoServer OGC Services', port: 'Port 8080', status: 'healthy' },
  ];

  return (
    <div className="bg-white rounded-2xl border border-slate-200 p-6 shadow-xs flex flex-col justify-between">
      <div>
        <div className="flex items-center gap-2.5 pb-4 border-b border-slate-100">
          <div className="w-8 h-8 rounded-lg bg-emerald-50 text-emerald-600 flex items-center justify-center text-sm border border-emerald-100">
            <Network className="h-4 w-4" />
          </div>
          <div>
            <h2 className="text-sm font-bold text-slate-900 uppercase tracking-wider">
              Trạng Thái Cụm Dịch Vụ
            </h2>
            <p className="text-[11px] text-slate-500">
              Kiến trúc 2 tầng (Two-Tier Platform)
            </p>
          </div>
        </div>

        <div className="mt-4 space-y-2.5">
          {services.map((svc) => (
            <div
              key={svc.name}
              className="flex items-center justify-between p-3 rounded-xl bg-slate-50 border border-slate-200/80"
            >
              <div className="flex items-center gap-2.5">
                <span className="w-2.5 h-2.5 rounded-full bg-emerald-500 animate-pulse" />
                <span className="text-xs font-semibold text-slate-800">{svc.name}</span>
              </div>
              <span className="text-[11px] font-mono text-emerald-700 font-medium bg-emerald-50 px-2 py-0.5 rounded border border-emerald-200">
                {svc.port}
              </span>
            </div>
          ))}
        </div>
      </div>

      <div className="mt-6 pt-3 border-t border-slate-100 text-[11px] text-slate-400 flex items-center gap-1.5 font-medium">
        <Lock className="h-3.5 w-3.5 text-slate-400" />
        <span>Xác thực SSO tự động qua GeoNode Session Cookie</span>
      </div>
    </div>
  );
};
