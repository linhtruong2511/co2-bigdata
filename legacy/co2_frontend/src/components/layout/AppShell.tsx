import React from 'react';
import { Header } from './Header.tsx';
import { Sidebar } from './Sidebar.tsx';
import { Outlet } from 'react-router-dom';

export const AppShell: React.FC = () => {
  return (
    <div className="h-screen w-screen flex flex-col bg-slate-50 overflow-hidden font-sans text-slate-800">
      {/* Top Header */}
      <Header />

      {/* Main Layout Area */}
      <div className="flex flex-1 overflow-hidden relative">
        {/* Navigation Sidebar */}
        <Sidebar />

        {/* Dynamic View Content Area */}
        <main className="flex-1 relative flex flex-col overflow-hidden bg-slate-50">
          <Outlet />
        </main>
      </div>
    </div>
  );
};
