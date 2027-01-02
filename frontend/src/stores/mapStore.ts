import { create } from 'zustand';
import type { Prediction, Alert } from '@/api/types';

export type BaseLayer = 'street' | 'satellite' | 'topo';
export type SpcDay = 1 | 2 | 3;
export type HrrrVar = 'cape' | 'helicity' | 'shear' | 'dewpoint' | 'stp';
export type RadarSource = 'rainviewer' | 'iem';

export const NWS_ALERT_TYPES = [
  { key: 'tornado_warning',             label: 'Tornado Warning',              color: '#ef4444' },
  { key: 'tornado_watch',               label: 'Tornado Watch',                color: '#f59e0b' },
  { key: 'severe_thunderstorm_warning', label: 'SVR Thunderstorm Warning',     color: '#f97316' },
  { key: 'severe_thunderstorm_watch',   label: 'SVR Thunderstorm Watch',       color: '#f472b6' },
  { key: 'flash_flood_warning',         label: 'Flash Flood Warning',          color: '#60a5fa' },
  { key: 'flash_flood_watch',           label: 'Flash Flood Watch',            color: '#93c5fd' },
] as const;

export type AlertTypeKey = typeof NWS_ALERT_TYPES[number]['key'];

export function eventToKey(event: string): AlertTypeKey | null {
  const e = event.toLowerCase();
  if (e.includes('tornado warning'))             return 'tornado_warning';
  if (e.includes('tornado watch'))               return 'tornado_watch';
  if (e.includes('severe thunderstorm warning')) return 'severe_thunderstorm_warning';
  if (e.includes('severe thunderstorm watch'))   return 'severe_thunderstorm_watch';
  if (e.includes('flash flood warning'))         return 'flash_flood_warning';
  if (e.includes('flash flood watch'))           return 'flash_flood_watch';
  return null;
}

interface UserLocation {
  lat: number;
  lon: number;
}

interface ClickedPoint {
  lat: number;
  lon: number;
}

export interface SpcSelectedFeature {
  label: string;
  properties: Record<string, unknown>;
}

interface MapState {
  center: [number, number];
  zoom: number;
  baseLayer: BaseLayer;
  radarEnabled: boolean;
  radarSource: RadarSource;
  mrmsEnabled: boolean;
  spcEnabled: boolean;
  spcDay: SpcDay;
  heatmapEnabled: boolean;
  tracksEnabled: boolean;
  hrrrEnabled: boolean;
  hrrrVar: HrrrVar;
  radarFrameIndex: number;
  radarFrameCount: number;
  radarFrameTimes: number[];
  radarPlaying: boolean;
  alertFilters: Set<AlertTypeKey>;
  selectedPrediction: Prediction | null;
  selectedAlert: Alert | null;
  alertClickPos: { x: number; y: number } | null;
  hoveredPrediction: string | null;
  userLocation: UserLocation | null;
  clickedPoint: ClickedPoint | null;
  spcSelected: SpcSelectedFeature | null;
  inspectorEnabled: boolean;
  inspectorPoint: { lat: number; lon: number } | null;
}

interface MapActions {
  setCenter: (center: [number, number], zoom?: number) => void;
  setZoom: (zoom: number) => void;
  setBaseLayer: (layer: BaseLayer) => void;
  toggleRadar: () => void;
  setRadarSource: (source: RadarSource) => void;
  toggleMrms: () => void;
  toggleSpc: () => void;
  setSpcDay: (day: SpcDay) => void;
  toggleHeatmap: () => void;
  toggleTracks: () => void;
  toggleHrrr: () => void;
  setHrrrVar: (v: HrrrVar) => void;
  setRadarFrameIndex: (i: number) => void;
  setRadarFrameCount: (n: number) => void;
  setRadarFrameTimes: (times: number[]) => void;
  setRadarPlaying: (p: boolean) => void;
  toggleAlertFilter: (key: AlertTypeKey) => void;
  selectPrediction: (prediction: Prediction | null) => void;
  selectAlert: (alert: Alert | null, pos?: { x: number; y: number }) => void;
  setHoveredPrediction: (id: string | null) => void;
  setUserLocation: (location: UserLocation | null) => void;
  setClickedPoint: (point: ClickedPoint | null) => void;
  setSpcSelected: (feature: SpcSelectedFeature | null) => void;
  toggleInspector: () => void;
  setInspectorPoint: (point: { lat: number; lon: number } | null) => void;
}

type MapStore = MapState & MapActions;

export const useMapStore = create<MapStore>((set) => ({
  center: [37.5, -95.0],
  zoom: 5,
  baseLayer: 'street',
  radarEnabled: false,
  radarSource: 'rainviewer',
  mrmsEnabled: false,
  spcEnabled: false,
  spcDay: 1,
  heatmapEnabled: false,
  tracksEnabled: false,
  hrrrEnabled: false,
  hrrrVar: 'cape',
  radarFrameIndex: 0,
  radarFrameCount: 0,
  radarFrameTimes: [],
  radarPlaying: true,
  alertFilters: new Set(NWS_ALERT_TYPES.map((t) => t.key)) as Set<AlertTypeKey>,
  selectedPrediction: null,
  selectedAlert: null,
  alertClickPos: null,
  hoveredPrediction: null,
  userLocation: null,
  clickedPoint: null,
  spcSelected: null,
  inspectorEnabled: false,
  inspectorPoint: null,

  setCenter: (center, zoom) =>
    set((state) => ({ center, zoom: zoom !== undefined ? zoom : state.zoom })),
  setZoom: (zoom) => set({ zoom }),
  setBaseLayer: (baseLayer) => set({ baseLayer }),
  toggleRadar: () => set((state) => ({ radarEnabled: !state.radarEnabled })),
  setRadarSource: (radarSource) => set({ radarSource }),
  toggleMrms: () => set((state) => ({ mrmsEnabled: !state.mrmsEnabled })),
  toggleSpc: () => set((state) => ({ spcEnabled: !state.spcEnabled })),
  setSpcDay: (spcDay) => set({ spcDay }),
  toggleHeatmap: () => set((state) => ({ heatmapEnabled: !state.heatmapEnabled })),
  toggleTracks:  () => set((state) => ({ tracksEnabled:  !state.tracksEnabled  })),
  toggleHrrr:    () => set((state) => ({ hrrrEnabled:    !state.hrrrEnabled    })),
  setHrrrVar:    (hrrrVar) => set({ hrrrVar }),
  setRadarFrameIndex: (radarFrameIndex) => set({ radarFrameIndex }),
  setRadarFrameCount: (radarFrameCount) => set({ radarFrameCount }),
  setRadarFrameTimes: (radarFrameTimes) => set({ radarFrameTimes }),
  setRadarPlaying:    (radarPlaying)    => set({ radarPlaying }),
  toggleAlertFilter: (key) =>
    set((state) => {
      const next = new Set(state.alertFilters);
      if (next.has(key)) next.delete(key); else next.add(key);
      return { alertFilters: next };
    }),
  selectPrediction: (selectedPrediction) => set({ selectedPrediction }),
  selectAlert: (selectedAlert, pos) => set({ selectedAlert, alertClickPos: pos ?? null }),
  setHoveredPrediction: (hoveredPrediction) => set({ hoveredPrediction }),
  setUserLocation: (userLocation) => set({ userLocation }),
  setClickedPoint: (clickedPoint) => set({ clickedPoint }),
  setSpcSelected: (spcSelected) => set({ spcSelected }),
  toggleInspector: () => set((state) => ({
    inspectorEnabled: !state.inspectorEnabled,
    inspectorPoint: null,
  })),
  setInspectorPoint: (inspectorPoint) => set({ inspectorPoint }),
}));
