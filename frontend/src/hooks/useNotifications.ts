import { useEffect, useRef, useState } from 'react';
import { usePredictions, useAlerts } from './useQueries';
import type { Prediction, Alert } from '@/api/types';
import { useSettingsStore } from '@/stores/settingsStore';

const KM_PER_MI = 1.60934;

function haversineKm(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const R     = 6371;
  const dLat  = (lat2 - lat1) * (Math.PI / 180);
  const dLon  = (lon2 - lon1) * (Math.PI / 180);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(lat1 * (Math.PI / 180)) *
    Math.cos(lat2 * (Math.PI / 180)) *
    Math.sin(dLon / 2) ** 2;
  return R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

/** Return the centroid of a polygon (array of [lat, lon] pairs). */
function polygonCentroid(poly: [number, number][]): [number, number] {
  const lat = poly.reduce((s, p) => s + p[0], 0) / poly.length;
  const lon = poly.reduce((s, p) => s + p[1], 0) / poly.length;
  return [lat, lon];
}

export type NotifPermission = 'default' | 'granted' | 'denied' | 'unsupported';

const ICON = '/favicon.ico';

function swSend(title: string, body: string, tag: string, requireInteraction = false) {
  if ('serviceWorker' in navigator && navigator.serviceWorker.controller) {
    // Show via SW so it works when tab is in background
    navigator.serviceWorker.ready.then((reg) => {
      reg.showNotification(title, {
        body,
        icon: ICON,
        badge: ICON,
        tag,
        requireInteraction,
        data: { url: '/tornado' },
      });
    });
  } else {
    // Fallback: direct Notification API
    new Notification(title, { body, icon: ICON, tag, requireInteraction });
  }
}

function riskEmoji(risk: string) {
  return risk === 'extreme' ? '🚨' : '⚠️';
}

function bearingToCardinal(deg: number): string {
  const dirs = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
  return dirs[Math.round(deg / 45) % 8];
}

export function useNotifications() {
  const [permission, setPermission] = useState<NotifPermission>(() => {
    if (!window.isSecureContext) return 'unsupported';
    if (!('Notification' in window)) return 'unsupported';
    return Notification.permission as NotifPermission;
  });

  // Register service worker once (only on secure contexts)
  useEffect(() => {
    if (window.isSecureContext && 'serviceWorker' in navigator) {
      navigator.serviceWorker.register('/sw.js').catch(() => {/* non-fatal */});
    }
  }, []);

  const requestPermission = async () => {
    if (!window.isSecureContext || !('Notification' in window)) return;
    try {
      const result = await Notification.requestPermission();
      setPermission(result as NotifPermission);
    } catch {
      setPermission('denied');
    }
  };

  return { permission, requestPermission };
}

// ── Watcher: fires notifications when new data arrives ────────────────────────

export function useNotificationWatcher(enabled: boolean) {
  const { data: predData }  = usePredictions();
  const { data: alertData } = useAlerts();

  const {
    notificationThreshold,
    watchZoneEnabled,
    watchZoneLat,
    watchZoneLon,
    watchZoneRadiusMi,
  } = useSettingsStore();

  const seenPredIds  = useRef(new Set<string>());
  const seenAlertIds = useRef(new Set<string>());
  const initialized  = useRef(false);

  /** Returns true if the given lat/lon is within the user's watch zone (or if watch zone is off). */
  function inWatchZone(lat: number, lon: number): boolean {
    if (!watchZoneEnabled || watchZoneLat === null || watchZoneLon === null) return true;
    return haversineKm(watchZoneLat, watchZoneLon, lat, lon) <= watchZoneRadiusMi * KM_PER_MI;
  }

  // Prediction watcher
  useEffect(() => {
    if (!enabled || !predData) return;
    const preds = predData.predictions;

    if (!initialized.current) {
      preds.forEach((p) => seenPredIds.current.add(p.id));
      initialized.current = true;
      return;
    }

    for (const p of preds) {
      if (seenPredIds.current.has(p.id)) continue;
      seenPredIds.current.add(p.id);

      // Apply probability threshold
      if (p.tornado_probability < notificationThreshold) continue;

      // Apply watch zone filter
      if (!inWatchZone(p.lat, p.lon)) continue;

      const loc = p.nearest_city && p.state
        ? `${p.nearest_city}, ${p.state}`
        : p.lat != null
        ? `${p.lat.toFixed(2)}°, ${p.lon.toFixed(2)}°`
        : 'unknown location';
      const pct   = Math.round(p.tornado_probability * 100);
      const emoji = riskEmoji(p.risk_level);
      swSend(
        `${emoji} CALM: ${p.risk_level.toUpperCase()} tornado risk`,
        `${pct}% probability near ${loc}. Tap to view map.`,
        `pred-${p.id}`,
        p.risk_level === 'extreme',
      );
    }
  }, [enabled, predData, notificationThreshold, watchZoneEnabled, watchZoneLat, watchZoneLon, watchZoneRadiusMi]);

  // Alert watcher
  useEffect(() => {
    if (!enabled || !alertData) return;

    for (const a of alertData.alerts) {
      if (seenAlertIds.current.has(a.id)) continue;
      seenAlertIds.current.add(a.id);

      const ev = a.event.toLowerCase();
      const isTorWarn  = ev.includes('tornado warning');
      const isTorWatch = ev.includes('tornado watch');
      if (!isTorWarn && !isTorWatch) continue;

      // Watch zone filter for alerts: use polygon centroid when available
      if (watchZoneEnabled && watchZoneLat !== null && watchZoneLon !== null) {
        if (a.polygon && a.polygon.length > 0) {
          const [cLat, cLon] = polygonCentroid(a.polygon);
          if (!inWatchZone(cLat, cLon)) continue;
        }
        // If no polygon geometry, let the alert through (can't determine location)
      }

      const secs = Math.max(0, Math.floor((new Date(a.expires).getTime() - Date.now()) / 1000));
      const h    = Math.floor(secs / 3600);
      const m    = Math.floor((secs % 3600) / 60);
      const timeStr = h > 0 ? `${h}h ${m}m` : `${m} min`;

      swSend(
        isTorWarn ? '🌪️ TORNADO WARNING' : '⚠️ Tornado Watch',
        `${a.area}. Expires in ${timeStr}. Tap to view map.`,
        `alert-${a.id}`,
        isTorWarn,
      );
    }
  }, [enabled, alertData, watchZoneEnabled, watchZoneLat, watchZoneLon, watchZoneRadiusMi]);
}

export { bearingToCardinal };
