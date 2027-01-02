import { create } from 'zustand';
import { persist } from 'zustand/middleware';

interface SettingsState {
  /** Minimum tornado probability (0-1) to trigger a browser/toast notification. Default 0.5 */
  notificationThreshold: number;
  /** When true, notifications are filtered to events within the watch zone */
  watchZoneEnabled: boolean;
  /** Watch zone centre latitude (null = not set) */
  watchZoneLat: number | null;
  /** Watch zone centre longitude (null = not set) */
  watchZoneLon: number | null;
  /** Watch zone radius in miles. Default 50 */
  watchZoneRadiusMi: number;
  /** Human-readable label for the watch zone centre (e.g. favourite name or "My Location") */
  watchZoneLabel: string | null;
}

interface SettingsActions {
  setNotificationThreshold: (v: number) => void;
  setWatchZoneEnabled: (v: boolean) => void;
  setWatchZone: (lat: number, lon: number, radiusMi: number, label?: string) => void;
  clearWatchZone: () => void;
  setWatchZoneRadiusMi: (r: number) => void;
}

type SettingsStore = SettingsState & SettingsActions;

export const useSettingsStore = create<SettingsStore>()(
  persist(
    (set) => ({
      notificationThreshold: 0.5,
      watchZoneEnabled: false,
      watchZoneLat: null,
      watchZoneLon: null,
      watchZoneRadiusMi: 50,
      watchZoneLabel: null,

      setNotificationThreshold: (notificationThreshold) => set({ notificationThreshold }),

      setWatchZoneEnabled: (watchZoneEnabled) => set({ watchZoneEnabled }),

      setWatchZone: (lat, lon, radiusMi, label) =>
        set({
          watchZoneLat: lat,
          watchZoneLon: lon,
          watchZoneRadiusMi: radiusMi,
          watchZoneLabel: label ?? null,
          watchZoneEnabled: true,
        }),

      clearWatchZone: () =>
        set({
          watchZoneLat: null,
          watchZoneLon: null,
          watchZoneLabel: null,
          watchZoneEnabled: false,
        }),

      setWatchZoneRadiusMi: (watchZoneRadiusMi) => set({ watchZoneRadiusMi }),
    }),
    { name: 'calm-settings' }
  )
);
