import React, { useState } from 'react';
import { Layers, Radio, Cloud, RefreshCw, Crosshair, FlaskConical, SlidersHorizontal, X, HelpCircle, BarChart2, ScanSearch, Rotate3D } from 'lucide-react';
import { useMapStore } from '@/stores/mapStore';
import { useUIStore } from '@/stores/uiStore';
import type { BaseLayer, SpcDay, HrrrVar, RadarSource } from '@/stores/mapStore';
import { HRRR_LABELS } from './HrrrOverlayLayer';
import { useQueryClient } from '@tanstack/react-query';
import type { Prediction } from '@/api/types';

const SAMPLE_PREDICTION: Prediction = {
  id: 'sample-001',
  lat: 35.467,
  lon: -97.516,
  risk_level: 'high',
  tornado_probability: 0.72,
  severity_index: 7.4,
  cape: 2800,
  helicity: 320,
  wind_shear: 48,
  storm_motion: 35,
  temp: 298,
  dewpoint: 289,
  humidity: 71,
  pressure: 99800,
  stp: 3.2,
  scp: 5.8,
  lapse_rate: 8.4,
  uncertainty: { mean: 0.72, std: 0.09, p10: 0.58, p90: 0.85 },
  feature_attribution: [
    { name: 'STP', contribution: 32, direction: 'positive', value: 3.2 },
    { name: 'CAPE', contribution: 25, direction: 'positive', value: 2800 },
    { name: 'Helicity', contribution: 22, direction: 'positive', value: 320 },
    { name: 'Shear', contribution: 14, direction: 'positive', value: 48 },
    { name: 'Lapse Rate', contribution: 7, direction: 'positive', value: 8.4 },
  ],
  timestamp: new Date().toISOString(),
  is_ml_prediction: true,
  tds_detected: false,
  nearest_city: 'Oklahoma City',
  state: 'OK',
};

export function MapControls() {
  const [mobileOpen, setMobileOpen] = useState(false);
  const baseLayer = useMapStore((s) => s.baseLayer);
  const setBaseLayer = useMapStore((s) => s.setBaseLayer);
  const radarEnabled   = useMapStore((s) => s.radarEnabled);
  const toggleRadar    = useMapStore((s) => s.toggleRadar);
  const radarSource    = useMapStore((s) => s.radarSource);
  const setRadarSource = useMapStore((s) => s.setRadarSource);
  const mrmsEnabled    = useMapStore((s) => s.mrmsEnabled);
  const toggleMrms     = useMapStore((s) => s.toggleMrms);
  const spcEnabled = useMapStore((s) => s.spcEnabled);
  const toggleSpc = useMapStore((s) => s.toggleSpc);
  const spcDay = useMapStore((s) => s.spcDay);
  const setSpcDay = useMapStore((s) => s.setSpcDay);
  const setUserLocation = useMapStore((s) => s.setUserLocation);
  const setCenter = useMapStore((s) => s.setCenter);
  const heatmapEnabled = useMapStore((s) => s.heatmapEnabled);
  const toggleHeatmap  = useMapStore((s) => s.toggleHeatmap);
  const tracksEnabled  = useMapStore((s) => s.tracksEnabled);
  const toggleTracks   = useMapStore((s) => s.toggleTracks);
  const hrrrEnabled      = useMapStore((s) => s.hrrrEnabled);
  const toggleHrrr       = useMapStore((s) => s.toggleHrrr);
  const hrrrVar          = useMapStore((s) => s.hrrrVar);
  const setHrrrVar       = useMapStore((s) => s.setHrrrVar);
  const inspectorEnabled = useMapStore((s) => s.inspectorEnabled);
  const toggleInspector  = useMapStore((s) => s.toggleInspector);

  const selectPrediction = useMapStore((s) => s.selectPrediction);
  const setDashboardOpen = useUIStore((s) => s.setDashboardOpen);
  const setTourOpen      = useUIStore((s) => s.setTourOpen);
  const queryClient = useQueryClient();

  const handleSamplePrediction = () => {
    setCenter([SAMPLE_PREDICTION.lat, SAMPLE_PREDICTION.lon], 9);
    selectPrediction(SAMPLE_PREDICTION);
    setDashboardOpen(false);
  };

  const baseLayers: { id: BaseLayer; label: string }[] = [
    { id: 'street', label: 'Street' },
    { id: 'satellite', label: 'Satellite' },
    { id: 'topo', label: 'Topo' },
  ];

  const handleRefreshRadar = () => {
    queryClient.invalidateQueries({ queryKey: ['rainviewerFrames'] });
  };

  const handleMyLocation = () => {
    if (!navigator.geolocation) return;
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const { latitude: lat, longitude: lon } = pos.coords;
        setUserLocation({ lat, lon });
        setCenter([lat, lon], 9);
      },
      () => {},
      { timeout: 10000, maximumAge: 60000 }
    );
  };

  return (
    <div className="absolute bottom-14 left-4 z-[400]">
      {/* Mobile toggle button — only visible on small screens when panel is closed */}
      {!mobileOpen && (
        <button
          onClick={() => setMobileOpen(true)}
          className="md:hidden w-11 h-11 flex items-center justify-center bg-black/70 backdrop-blur border border-base-300/40 rounded-xl shadow-xl text-base-content/70 hover:text-base-content mb-2"
          title="Map layers"
        >
          <SlidersHorizontal size={18} />
        </button>
      )}

      <div className={`${mobileOpen ? 'flex' : 'hidden'} md:block bg-black/60 backdrop-blur-md border border-base-300/40 rounded-2xl shadow-xl overflow-hidden`}>

        {/* Mobile close button */}
        <div className="flex items-center justify-between px-3 pt-2 pb-1 md:hidden">
          <span className="text-[10px] font-semibold text-base-content/50 uppercase tracking-wider">Map Layers</span>
          <button onClick={() => setMobileOpen(false)} className="btn btn-xs btn-ghost btn-circle text-base-content/40">
            <X size={13} />
          </button>
        </div>

        {/* Base Layer */}
        <div className="px-3 pt-3 pb-2">
          <div className="flex items-center gap-1.5 mb-2">
            <Layers size={12} className="text-base-content/40" />
            <span className="text-[10px] font-semibold text-base-content/70 uppercase tracking-wider">
              Base Layer
            </span>
          </div>
          <div className="join w-full">
            {baseLayers.map(({ id, label }) => (
              <button
                key={id}
                onClick={() => setBaseLayer(id)}
                className={`join-item btn btn-xs flex-1 ${
                  baseLayer === id
                    ? 'btn-primary'
                    : 'btn-ghost text-base-content/60'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        <div className="divider my-0 px-3 h-px bg-base-300/30" />

        {/* Radar */}
        <div className="px-3 py-2">
          <div className="flex items-center justify-between">
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                className="toggle toggle-primary toggle-sm"
                checked={radarEnabled}
                onChange={toggleRadar}
              />
              <div className="flex items-center gap-1.5">
                <Cloud size={12} className="text-info" />
                <span className="text-xs font-medium text-base-content">Radar</span>
              </div>
            </label>
            {radarEnabled && (
              <button
                onClick={handleRefreshRadar}
                className="btn btn-xs btn-ghost btn-square"
                title="Refresh radar"
              >
                <RefreshCw size={12} />
              </button>
            )}
          </div>

          {radarEnabled && (
            <div className="mt-2 space-y-2">
              {/* Source selector */}
              <div className="join w-full">
                {([
                  { id: 'rainviewer' as RadarSource, label: 'RainViewer', title: 'Animated — past 2 h' },
                  { id: 'iem'        as RadarSource, label: 'IEM MRMS',   title: 'Live NEXRAD composite mosaic — better coverage, no animation' },
                ] as const).map((s) => (
                  <button
                    key={s.id}
                    title={s.title}
                    onClick={() => setRadarSource(s.id)}
                    className={`join-item btn btn-xs flex-1 ${
                      radarSource === s.id ? 'btn-primary' : 'btn-ghost text-base-content/60'
                    }`}
                  >
                    {s.label}
                  </button>
                ))}
              </div>

              {/* MRMS Hybrid Scan Reflectivity overlay */}
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  className="toggle toggle-warning toggle-sm"
                  checked={mrmsEnabled}
                  onChange={toggleMrms}
                />
                <div className="flex items-center gap-1.5">
                  <Rotate3D size={12} className="text-warning" />
                  <span className="text-xs font-medium text-base-content">MRMS Overlay</span>
                </div>
              </label>
              {mrmsEnabled && (
                <p className="text-[10px] text-base-content/40 pl-0.5">
                  Multi-sensor hybrid scan · fills radar gaps · 2 min updates
                </p>
              )}
            </div>
          )}
        </div>

        <div className="divider my-0 px-3 h-px bg-base-300/30" />

        {/* SPC Outlook */}
        <div className="px-3 py-2">
          <label className="flex items-center gap-2 cursor-pointer mb-2">
            <input
              type="checkbox"
              className="toggle toggle-primary toggle-sm"
              checked={spcEnabled}
              onChange={toggleSpc}
            />
            <div className="flex items-center gap-1.5">
              <Radio size={12} className="text-base-content/40" />
              <span className="text-xs font-medium text-base-content">SPC Outlook</span>
            </div>
          </label>
          {spcEnabled && (
            <div className="join w-full">
              {([1, 2, 3] as SpcDay[]).map((day) => (
                <button
                  key={day}
                  onClick={() => setSpcDay(day)}
                  className={`join-item btn btn-xs flex-1 ${
                    spcDay === day
                      ? 'btn-primary'
                      : 'btn-ghost text-base-content/60'
                  }`}
                >
                  D{day}
                </button>
              ))}
            </div>
          )}

          {/* Inspector toggle — hover any point to see CAPE, SRH, shear, STP */}
          <label className="flex items-center gap-2 cursor-pointer mt-2">
            <input
              type="checkbox"
              className="toggle toggle-primary toggle-sm"
              checked={inspectorEnabled}
              onChange={toggleInspector}
            />
            <div className="flex items-center gap-1.5">
              <ScanSearch size={12} className="text-base-content/40" />
              <span className="text-xs font-medium text-base-content">Inspector</span>
            </div>
          </label>
          {inspectorEnabled && (
            <p className="text-[10px] text-base-content/40 mt-0.5 pl-0.5">
              Hover the map to see CAPE, SRH, shear & STP
            </p>
          )}
        </div>

        <div className="divider my-0 px-3 h-px bg-base-300/30" />

        {/* HRRR Overlay */}
        <div className="px-3 py-2">
          <label className="flex items-center gap-2 cursor-pointer mb-2">
            <input
              type="checkbox"
              className="toggle toggle-primary toggle-sm"
              checked={hrrrEnabled}
              onChange={toggleHrrr}
            />
            <div className="flex items-center gap-1.5">
              <BarChart2 size={12} className="text-base-content/40" />
              <span className="text-xs font-medium text-base-content">HRRR Overlay</span>
            </div>
          </label>
          {hrrrEnabled && (
            <select
              className="select select-xs select-bordered w-full text-xs"
              value={hrrrVar}
              onChange={(e) => setHrrrVar(e.target.value as HrrrVar)}
            >
              {(Object.keys(HRRR_LABELS) as HrrrVar[]).map((v) => (
                <option key={v} value={v}>{HRRR_LABELS[v]}</option>
              ))}
            </select>
          )}
        </div>

        <div className="divider my-0 px-3 h-px bg-base-300/30" />

        {/* Actions */}
        <div className="px-3 py-2 flex flex-col gap-1.5">
          <button
            onClick={handleMyLocation}
            className="btn btn-sm btn-ghost w-full justify-start gap-2 text-xs"
            title="My location"
          >
            <Crosshair size={14} />
            <span className="hidden sm:inline">My Location</span>
          </button>
          <button
            onClick={handleSamplePrediction}
            className="btn btn-sm btn-warning btn-outline w-full justify-start gap-2 text-xs"
            title="Load sample prediction for testing"
          >
            <FlaskConical size={14} />
            <span className="hidden sm:inline">Sample</span>
          </button>
          <button
            onClick={() => setTourOpen(true)}
            className="btn btn-sm btn-ghost w-full justify-start gap-2 text-xs text-blue-400 hover:text-blue-300"
            title="How to use the map"
          >
            <HelpCircle size={14} />
            <span className="hidden sm:inline">How To</span>
          </button>
        </div>

      </div>
    </div>
  );
}
