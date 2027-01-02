import React, { useEffect } from 'react';
import { X, MapPin, AlertTriangle } from 'lucide-react';
import { useToastStore } from '@/stores/toastStore';
import { useMapStore } from '@/stores/mapStore';
import { useUIStore } from '@/stores/uiStore';
import { RISK_CONFIG } from '@/utils/riskColors';

const AUTO_DISMISS_MS = {
  high:    10_000,
  extreme: 0, // stays until manually dismissed
};

function ToastItem({ id }: { id: string }) {
  const toast       = useToastStore((s) => s.toasts.find((t) => t.id === id));
  const removeToast = useToastStore((s) => s.removeToast);
  const setCenter   = useMapStore((s) => s.setCenter);
  const setSidebarOpen = useUIStore((s) => s.setSidebarOpen);

  useEffect(() => {
    if (!toast) return;
    const delay = AUTO_DISMISS_MS[toast.risk_level];
    if (!delay) return;
    const t = setTimeout(() => removeToast(id), delay);
    return () => clearTimeout(t);
  }, [id, toast, removeToast]);

  if (!toast) return null;

  const riskCfg = RISK_CONFIG[toast.risk_level];
  const pct     = Math.round(toast.probability * 100);
  const isExtreme = toast.risk_level === 'extreme';

  function handleGoTo() {
    setCenter([toast!.lat, toast!.lon], 10);
    setSidebarOpen(false);
    removeToast(id);
  }

  return (
    <div
      className="alert shadow-xl border flex-col items-start gap-1.5 w-80 animate-in slide-in-from-right"
      style={{ borderColor: riskCfg.bg, borderLeftWidth: '4px', backgroundColor: 'hsl(var(--b2))' }}
    >
      {/* Header row */}
      <div className="flex items-center justify-between w-full gap-2">
        <div className="flex items-center gap-1.5">
          <AlertTriangle size={14} style={{ color: riskCfg.bg }} />
          <span className="font-black text-sm tracking-wide uppercase" style={{ color: riskCfg.bg }}>
            {isExtreme ? 'EXTREME' : 'HIGH'} tornado risk
          </span>
        </div>
        <button
          onClick={() => removeToast(id)}
          className="btn btn-xs btn-ghost btn-circle opacity-60 hover:opacity-100"
        >
          <X size={12} />
        </button>
      </div>

      {/* Body */}
      <div className="w-full">
        <div className="flex items-center gap-1 text-xs text-base-content/70 mb-2">
          <MapPin size={10} className="flex-shrink-0" />
          <span className="truncate">{toast.location}</span>
        </div>

        {/* Probability bar */}
        <div className="flex items-center gap-2 mb-2">
          <progress
            className="progress flex-1 h-1.5"
            value={pct}
            max={100}
            style={{ '--progress-color': riskCfg.bg } as React.CSSProperties}
          />
          <span className="text-xs font-black tabular-nums flex-shrink-0" style={{ color: riskCfg.bg }}>
            {pct}%
          </span>
        </div>

        <button
          onClick={handleGoTo}
          className="btn btn-xs btn-outline w-full"
          style={{ borderColor: riskCfg.bg, color: riskCfg.bg }}
        >
          View on map
        </button>
      </div>
    </div>
  );
}

export function ToastContainer() {
  const toasts = useToastStore((s) => s.toasts);
  if (!toasts.length) return null;

  return (
    <div className="fixed top-4 right-4 z-[500] flex flex-col gap-2">
      {toasts.map((t) => (
        <ToastItem key={t.id} id={t.id} />
      ))}
    </div>
  );
}
