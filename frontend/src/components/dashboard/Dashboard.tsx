import React, { useState } from 'react';
import { X, BarChart2, Clock } from 'lucide-react';
import { useUIStore } from '@/stores/uiStore';
import { Tabs } from '@/components/ui/Tabs';
import { AccuracyPanel } from './AccuracyPanel';
import { HistoryPanel } from './HistoryPanel';

const DAY_OPTIONS = [7, 14, 30, 90];

export function Dashboard() {
  const dashboardOpen    = useUIStore((s) => s.dashboardOpen);
  const setDashboardOpen = useUIStore((s) => s.setDashboardOpen);
  const dashboardTab     = useUIStore((s) => s.dashboardTab);
  const setDashboardTab  = useUIStore((s) => s.setDashboardTab);
  const [accuracyDays, setAccuracyDays] = useState(30);

  if (!dashboardOpen) return null;

  const tabs = [
    { id: 'accuracy', label: 'Accuracy' },
    { id: 'history',  label: 'History'  },
  ];

  return (
    <div
      className="fixed bottom-0 left-0 right-0 z-[500] bg-base-200 border-t border-base-300 shadow-2xl flex flex-col animate-slide-up"
      style={{ height: 'min(60vh, calc(100vh - 7rem))' }}
    >
      {/* Dashboard header */}
      <div className="flex items-center justify-between px-4 py-2 border-b border-base-300 flex-shrink-0 flex-wrap gap-y-1 bg-base-300/30">
        <div className="flex items-center gap-2">
          <div className="w-6 h-6 rounded-lg bg-primary/15 border border-primary/30 flex items-center justify-center">
            <BarChart2 size={13} className="text-primary" />
          </div>
          <span className="text-sm font-bold tracking-wide">Dashboard</span>
        </div>

        <div className="flex items-center gap-3">
          {/* Days selector */}
          {dashboardTab === 'accuracy' && (
            <div className="flex items-center gap-1">
              <Clock size={11} className="text-base-content/30" />
              <div className="join">
                {DAY_OPTIONS.map((d) => (
                  <button
                    key={d}
                    onClick={() => setAccuracyDays(d)}
                    className={`join-item btn btn-xs ${
                      accuracyDays === d ? 'btn-primary' : 'btn-ghost text-base-content/40'
                    }`}
                  >
                    {d}d
                  </button>
                ))}
              </div>
            </div>
          )}

          <button
            onClick={() => setDashboardOpen(false)}
            className="btn btn-xs btn-ghost btn-circle text-base-content/40"
            aria-label="Close dashboard"
          >
            <X size={16} />
          </button>
        </div>
      </div>

      {/* Tabs */}
      <Tabs
        tabs={tabs}
        active={dashboardTab}
        onChange={(id) => setDashboardTab(id as 'accuracy' | 'history')}
      />

      {/* Content */}
      <div className="flex-1 overflow-hidden">
        {dashboardTab === 'accuracy'
          ? <AccuracyPanel days={accuracyDays} />
          : <HistoryPanel />}
      </div>
    </div>
  );
}
