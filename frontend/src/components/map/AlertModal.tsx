import React from 'react';
import { AlertTriangle, ExternalLink, X } from 'lucide-react';
import { useMapStore } from '@/stores/mapStore';

const PANEL_W = 320; // px — must match max-w below
const PANEL_H = 220; // px — approximate height for edge clamping
const OFFSET   = 12; // gap between cursor and panel edge

function getAccentColor(event: string): string {
  const e = event.toLowerCase();
  if (e.includes('tornado warning'))             return '#ef4444';
  if (e.includes('tornado watch'))               return '#f59e0b';
  if (e.includes('severe thunderstorm warning')) return '#f97316';
  if (e.includes('severe thunderstorm watch'))   return '#f472b6';
  if (e.includes('flash flood'))                 return '#60a5fa';
  return '#eab308';
}

export function AlertModal() {
  const selectedAlert      = useMapStore((s) => s.selectedAlert);
  const selectedPrediction = useMapStore((s) => s.selectedPrediction);
  const alertClickPos      = useMapStore((s) => s.alertClickPos);
  const selectAlert        = useMapStore((s) => s.selectAlert);

  // Only show standalone when there's an alert but no prediction modal is open
  if (!selectedAlert || selectedPrediction) return null;

  const accentColor = getAccentColor(selectedAlert.event);

  const now   = Date.now();
  const expMs = new Date(selectedAlert.expires).getTime() - now;
  const timeLeft = expMs <= 0 ? 'Expired' : (() => {
    const s = Math.floor(expMs / 1000);
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    return h > 0 ? `${h}h ${m}m remaining` : `${m}m remaining`;
  })();

  // Position near click, clamped so the panel never goes offscreen
  let posStyle: React.CSSProperties;
  if (alertClickPos) {
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    let left = alertClickPos.x + OFFSET;
    let top  = alertClickPos.y + OFFSET;
    // Flip horizontally if too close to right edge
    if (left + PANEL_W > vw - 8) left = alertClickPos.x - PANEL_W - OFFSET;
    // Flip vertically if too close to bottom edge
    if (top + PANEL_H > vh - 8) top = alertClickPos.y - PANEL_H - OFFSET;
    // Hard clamp to keep inside viewport
    left = Math.max(8, Math.min(left, vw - PANEL_W - 8));
    top  = Math.max(8, Math.min(top,  vh - PANEL_H - 8));
    posStyle = { position: 'fixed', left, top };
  } else {
    // Fallback: bottom-center
    posStyle = { position: 'fixed', bottom: 24, left: '50%', transform: 'translateX(-50%)' };
  }

  return (
    <div
      style={{ ...posStyle, width: PANEL_W, zIndex: 1000, pointerEvents: 'auto' }}
    >
      <div
        className="rounded-xl border shadow-2xl p-4 backdrop-blur-md"
        style={{ borderColor: accentColor + '66', backgroundColor: '#1a1a2eee' }}
      >
        {/* Header */}
        <div className="flex items-start justify-between gap-3 mb-3">
          <div className="flex items-center gap-2">
            <AlertTriangle size={16} style={{ color: accentColor }} />
            <span className="font-bold text-sm" style={{ color: accentColor }}>
              {selectedAlert.event}
            </span>
          </div>
          <button
            onClick={() => selectAlert(null)}
            className="text-base-content/40 hover:text-base-content/80 transition-colors flex-shrink-0"
          >
            <X size={16} />
          </button>
        </div>

        {/* Headline */}
        {selectedAlert.headline && (
          <p className="text-xs text-base-content/70 leading-relaxed mb-3">
            {selectedAlert.headline}
          </p>
        )}

        {/* Area + countdown */}
        <div className="flex items-center justify-between text-xs text-base-content/50 mb-3">
          <span className="truncate mr-2">{selectedAlert.area}</span>
          <span
            className="font-semibold whitespace-nowrap"
            style={{ color: expMs <= 0 ? '#6b7280' : '#fbbf24' }}
          >
            {timeLeft}
          </span>
        </div>

        {/* Expiry */}
        <div className="text-xs text-base-content/40 mb-3">
          Expires: {new Date(selectedAlert.expires).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })} CDT
        </div>

        {/* NWS link */}
        {selectedAlert.nws_url && (
          <a
            href={selectedAlert.nws_url}
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center gap-1 text-xs text-blue-400 hover:text-blue-300 transition-colors"
          >
            View on NWS <ExternalLink size={10} />
          </a>
        )}
      </div>
    </div>
  );
}
