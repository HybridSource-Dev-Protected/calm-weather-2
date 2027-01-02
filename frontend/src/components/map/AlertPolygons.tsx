import React, { memo, useState, useEffect } from 'react';
import { Polygon } from 'react-leaflet';
import type { Alert } from '@/api/types';
import { useAlerts } from '@/hooks/useQueries';
import { useMapStore, eventToKey } from '@/stores/mapStore';

// ── Styling ──────────────────────────────────────────────────────────────────

interface AlertStyle {
  fillColor: string;
  fillOpacity: number;
  color: string;
  weight: number;
  dashArray?: string;
  priority: number; // higher = rendered on top / more prominent label
}

function getAlertStyle(event: string): AlertStyle {
  const ev = event.toLowerCase();
  if (ev.includes('tornado warning'))
    return { fillColor: '#ef4444', fillOpacity: 0.25, color: '#ef4444', weight: 2.5, priority: 4 };
  if (ev.includes('tornado watch'))
    return { fillColor: '#f59e0b', fillOpacity: 0.15, color: '#f59e0b', weight: 2, dashArray: '6 4', priority: 3 };
  if (ev.includes('severe thunderstorm warning'))
    return { fillColor: '#f97316', fillOpacity: 0.18, color: '#f97316', weight: 2, priority: 2 };
  if (ev.includes('severe thunderstorm watch'))
    return { fillColor: '#f472b6', fillOpacity: 0.15, color: '#f472b6', weight: 2, dashArray: '6 4', priority: 1 };
  if (ev.includes('flash flood'))
    return { fillColor: '#60a5fa', fillOpacity: 0.15, color: '#60a5fa', weight: 1.5, priority: 1 };
  return { fillColor: '#eab308', fillOpacity: 0.1, color: '#eab308', weight: 1, priority: 0 };
}

// ── Countdown helpers ─────────────────────────────────────────────────────────

function useCountdown(expires: string): number {
  const [secs, setSecs] = useState(() =>
    Math.max(0, Math.floor((new Date(expires).getTime() - Date.now()) / 1000))
  );
  useEffect(() => {
    const tick = () => setSecs(Math.max(0, Math.floor((new Date(expires).getTime() - Date.now()) / 1000)));
    const id = setInterval(tick, 10000); // 10s is fine — only used for expired fade
    return () => clearInterval(id);
  }, [expires]);
  return secs;
}

// ── Per-alert component ───────────────────────────────────────────────────────

const AlertPolygon = memo(function AlertPolygon({ alert }: { alert: Alert }) {
  const selectAlert = useMapStore((s) => s.selectAlert);

  if (!alert.polygon || alert.polygon.length < 3) return null;
  const style   = getAlertStyle(alert.event);
  const secs    = useCountdown(alert.expires);
  const expired = secs === 0;

  return (
    <Polygon
      positions={alert.polygon}
      pathOptions={{
        ...style,
        fillOpacity: expired ? style.fillOpacity * 0.4 : style.fillOpacity,
        opacity:     expired ? 0.4 : 0.9,
      }}
      eventHandlers={{
        click: (e) => selectAlert(alert, { x: e.originalEvent.clientX, y: e.originalEvent.clientY }),
      }}
    />
  );
});

// ── Export ────────────────────────────────────────────────────────────────────

export function AlertPolygons() {
  const { data } = useAlerts();
  const alertFilters = useMapStore((s) => s.alertFilters);
  const alerts = (data?.alerts ?? [])
    .filter((a) => {
      if (!a.polygon || a.polygon.length < 3) return false;
      const key = eventToKey(a.event);
      return key ? alertFilters.has(key) : true;
    })
    .sort((a, b) => getAlertStyle(a.event).priority - getAlertStyle(b.event).priority);

  return (
    <>
      {alerts.map((alert) => (
        <AlertPolygon key={alert.id} alert={alert} />
      ))}
    </>
  );
}
