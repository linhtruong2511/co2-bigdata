import React from 'react';
import { Outlet } from 'react-router-dom';

/** Khung cuộn có đệm cho các màn dạng trang (Tổng quan, Kho dữ liệu, Pipeline, ...).
 *  Explorer/Trạm không dùng khung này vì tự quản lý bố cục toàn màn hình. */
export const ScrollPage: React.FC = () => (
  <div className="flex-1 h-full overflow-y-auto bg-slate-50 p-6 lg:p-8 min-h-0 min-w-0">
    <Outlet />
  </div>
);
