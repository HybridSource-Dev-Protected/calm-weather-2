import React, { useState } from 'react';
import { TriangleAlert, ChevronDown, ChevronUp } from 'lucide-react';
import { useMapStore, NWS_ALERT_TYPES } from '@/stores/mapStore';

export function AlertFiltersControl() {
  const [open, setOpen] = useState(false);
  const alertFilters = useMapStore((s) => s.alertFilters);
  const toggleAlertFilter = useMapStore((s) => s.toggleAlertFilter);

  const activeCount = alertFilters.size;
  const totalCount  = NWS_ALERT_TYPES.length;

  return (
    <div
      className="pointer-events-auto select-none flex flex-col items-end"
      onClick={(e) => e.stopPropagation()}
    >
      {/* Header / toggle button */}
      <button
        className="flex items-center gap-2 bg-black/70 backdrop-blur-md border border-base-300/60 rounded-xl px-3 py-2 shadow-lg text-xs font-medium text-base-content/70 hover:text-base-content hover:border-base-content/30 transition-all"
        onClick={() => setOpen((v) => !v)}
      >
        <TriangleAlert size={13} className="text-amber-400 flex-shrink-0" />
        <span>NWS Alerts</span>
        <span className="text-[10px] text-base-content/40">
          ({activeCount}/{totalCount})
        </span>
        {open ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
      </button>

      {/* Dropdown */}
      {open && (
        <div className="mt-1.5 bg-black/80 backdrop-blur-md border border-base-300/60 rounded-xl p-3 shadow-xl min-w-[210px]">
          <div className="flex flex-col gap-2">
            {NWS_ALERT_TYPES.map(({ key, label, color }) => {
              const on = alertFilters.has(key);
              return (
                <label key={key} className="flex items-center gap-2.5 cursor-pointer group">
                  {/* Toggle switch — kept as-is: uses dynamic colors from alert type config */}
                  <div
                    className="relative w-8 h-4 rounded-full transition-colors flex-shrink-0 cursor-pointer"
                    style={{
                      backgroundColor: on ? `${color}44` : '#1e293b',
                      border: `1px solid ${on ? color : '#374151'}`,
                    }}
                    onClick={() => toggleAlertFilter(key)}
                  >
                    <div
                      className="absolute top-0.5 w-3 h-3 rounded-full transition-all duration-150"
                      style={{
                        left: on ? '16px' : '2px',
                        backgroundColor: on ? color : '#4b5563',
                      }}
                    />
                  </div>
                  {/* Color dot + label */}
                  <div
                    className="w-2 h-2 rounded-full flex-shrink-0"
                    style={{ backgroundColor: color }}
                  />
                  <span className="text-[11px] text-base-content/70 group-hover:text-base-content transition-colors">
                    {label}
                  </span>
                </label>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
