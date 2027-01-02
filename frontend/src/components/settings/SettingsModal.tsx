import React, { useCallback } from 'react';
import { MapPin, Bell, Shield, Star } from 'lucide-react';
import { Modal } from '@/components/ui/Modal';
import { useSettingsStore } from '@/stores/settingsStore';
import { useMapStore } from '@/stores/mapStore';
import { useFavoritesStore } from '@/stores/favoritesStore';

interface SettingsModalProps {
  open: boolean;
  onClose: () => void;
}

export function SettingsModal({ open, onClose }: SettingsModalProps) {
  const {
    notificationThreshold,
    setNotificationThreshold,
    watchZoneEnabled,
    setWatchZoneEnabled,
    watchZoneLat,
    watchZoneLon,
    watchZoneRadiusMi,
    watchZoneLabel,
    setWatchZone,
    clearWatchZone,
    setWatchZoneRadiusMi,
  } = useSettingsStore();

  const userLocation = useMapStore((s) => s.userLocation);
  const favorites    = useFavoritesStore((s) => s.favorites);

  const handleUseMyLocation = useCallback(() => {
    if (!userLocation) return;
    setWatchZone(userLocation.lat, userLocation.lon, watchZoneRadiusMi, 'My Location');
  }, [userLocation, watchZoneRadiusMi, setWatchZone]);

  const handleUseFavorite = useCallback(
    (e: React.ChangeEvent<HTMLSelectElement>) => {
      const fav = favorites.find((f) => f.id === e.target.value);
      if (!fav) return;
      setWatchZone(fav.lat, fav.lon, watchZoneRadiusMi, fav.name);
    },
    [favorites, watchZoneRadiusMi, setWatchZone]
  );

  const thresholdPct = Math.round(notificationThreshold * 100);
  const zoneSet      = watchZoneLat !== null && watchZoneLon !== null;

  return (
    <Modal open={open} onClose={onClose} title="Alert Settings" size="sm">
      <div className="px-6 py-5 space-y-6">

        {/* ── Notification Threshold ────────────────────────────── */}
        <section>
          <div className="flex items-center gap-2 mb-2">
            <Bell size={13} className="text-warning" />
            <span className="text-xs font-semibold text-base-content uppercase tracking-wider">
              Notification Threshold
            </span>
          </div>
          <p className="text-[11px] text-base-content/50 mb-3">
            Only notify when tornado probability reaches or exceeds this value.
          </p>

          <div className="flex items-center justify-between mb-1.5">
            <span className="text-[10px] text-base-content/40">10%</span>
            <span
              className="text-sm font-black tabular-nums"
              style={{ color: thresholdPct >= 70 ? '#dc2626' : thresholdPct >= 50 ? '#f97316' : '#eab308' }}
            >
              {thresholdPct}%
            </span>
            <span className="text-[10px] text-base-content/40">90%</span>
          </div>

          <input
            type="range"
            min={10}
            max={90}
            step={5}
            value={thresholdPct}
            onChange={(e) => setNotificationThreshold(Number(e.target.value) / 100)}
            className="range range-xs range-warning w-full"
          />

          <div className="flex justify-between text-[10px] text-base-content/30 mt-1">
            {[10, 30, 50, 70, 90].map((v) => (
              <span key={v}>{v}</span>
            ))}
          </div>
        </section>

        <div className="divider my-0" />

        {/* ── Watch Zone ───────────────────────────────────────── */}
        <section>
          <div className="flex items-center justify-between mb-2">
            <div className="flex items-center gap-2">
              <Shield size={13} className="text-primary" />
              <span className="text-xs font-semibold text-base-content uppercase tracking-wider">
                Watch Zone
              </span>
            </div>
            <input
              type="checkbox"
              checked={watchZoneEnabled && zoneSet}
              disabled={!zoneSet}
              onChange={(e) => setWatchZoneEnabled(e.target.checked)}
              className="toggle toggle-xs toggle-primary"
            />
          </div>

          <p className="text-[11px] text-base-content/50 mb-3">
            When enabled, only send alerts for events within this zone.
          </p>

          {/* Current zone status */}
          {zoneSet ? (
            <div className="bg-primary/10 border border-primary/20 rounded-lg px-3 py-2 mb-3 flex items-center justify-between">
              <div>
                <div className="text-[11px] font-medium text-primary">{watchZoneLabel ?? 'Custom location'}</div>
                <div className="text-[10px] text-base-content/40 font-mono">
                  {watchZoneLat!.toFixed(3)}, {watchZoneLon!.toFixed(3)}
                </div>
              </div>
              <button
                onClick={clearWatchZone}
                className="btn btn-xs btn-ghost text-error"
                title="Clear watch zone"
              >
                ✕
              </button>
            </div>
          ) : (
            <div className="bg-base-300/60 rounded-lg px-3 py-2 mb-3 text-[11px] text-base-content/40 text-center">
              No centre location set
            </div>
          )}

          {/* Location pickers */}
          <div className="space-y-2">
            <button
              onClick={handleUseMyLocation}
              disabled={!userLocation}
              className="btn btn-xs btn-outline btn-primary w-full gap-1.5"
              title={!userLocation ? 'Use My Location button in the header first' : undefined}
            >
              <MapPin size={11} />
              Use My Location
            </button>

            {favorites.length > 0 && (
              <div className="relative">
                <Star size={11} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-base-content/30 pointer-events-none" />
                <select
                  className="select select-xs select-bordered w-full pl-7 text-[11px]"
                  defaultValue=""
                  onChange={handleUseFavorite}
                >
                  <option value="" disabled>Use a saved favourite…</option>
                  {favorites.map((f) => (
                    <option key={f.id} value={f.id}>{f.name}</option>
                  ))}
                </select>
              </div>
            )}
          </div>

          {/* Radius slider */}
          {zoneSet && (
            <div className="mt-4">
              <div className="flex items-center justify-between mb-1.5">
                <span className="text-[11px] text-base-content/50">Radius</span>
                <span className="text-xs font-bold tabular-nums text-primary">{watchZoneRadiusMi} mi</span>
              </div>
              <input
                type="range"
                min={25}
                max={300}
                step={25}
                value={watchZoneRadiusMi}
                onChange={(e) => {
                  const r = Number(e.target.value);
                  setWatchZoneRadiusMi(r);
                  if (zoneSet) setWatchZone(watchZoneLat!, watchZoneLon!, r, watchZoneLabel ?? undefined);
                }}
                className="range range-xs range-primary w-full"
              />
              <div className="flex justify-between text-[10px] text-base-content/30 mt-1">
                <span>25</span><span>100</span><span>200</span><span>300 mi</span>
              </div>
            </div>
          )}
        </section>

        <p className="text-[10px] text-base-content/30 text-center pt-1">
          Settings are saved locally to this browser.
        </p>
      </div>
    </Modal>
  );
}
