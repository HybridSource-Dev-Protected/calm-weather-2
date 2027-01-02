import React from 'react';
import 'leaflet/dist/leaflet.css';
import L from 'leaflet';
import { MapContainer, TileLayer, CircleMarker, useMapEvents, useMap } from 'react-leaflet';
import { RadarLayer } from './RadarLayer';
import { SPCLayer } from './SPCLayer';
import { PredictionMarkers } from './PredictionMarkers';
import { AlertPolygons } from './AlertPolygons';
import { AlertModal } from './AlertModal';
import { AlertFiltersControl } from './AlertFiltersControl';
import { HeatmapLayer } from './HeatmapLayer';
import { StormTrackLayer } from './StormTrackLayer';
import { HrrrOverlayLayer, HrrrLegend } from './HrrrOverlayLayer';
import { RadarControls } from './RadarControls';
import { MrmsLayer } from './MrmsLayer';
import { InspectorLayer } from './InspectorLayer';
import { InspectorPanel } from './InspectorPanel';
import { useMapStore } from '@/stores/mapStore';
import { usePredictions } from '@/hooks/useQueries';
import { SPC_COLORS } from '@/utils/riskColors';
import { Modal } from '@/components/ui/Modal';

const SPC_DESCRIPTIONS: Record<string, string> = {
  HIGH: 'A significant severe weather outbreak is expected. Widespread violent tornadoes, damaging winds, and very large hail are all likely over a large area.',
  MDT: 'Numerous severe thunderstorms are expected. A significant severe weather event is likely with potential for many intense storms.',
  ENH: 'Numerous severe thunderstorms are possible with isolated significant severe storms likely across the area.',
  SLGT: 'Organized severe thunderstorms are expected, but typically in lower coverage or intensity than higher categories.',
  MRGL: 'Isolated severe thunderstorms are possible. Threats are limited in coverage and intensity.',
  TSTM: 'Thunderstorm activity is expected, but significant severe weather is not anticipated.',
};

const SPC_HAZARDS: Record<string, string[]> = {
  HIGH:  ['Violent tornadoes (EF4–EF5 possible)', 'Widespread damaging winds (75+ mph)', 'Very large hail (2"+ diameter)', 'Significant flash flooding'],
  MDT:   ['Strong tornadoes likely', 'Damaging winds (60+ mph)', 'Large hail (1.75"+)', 'Heavy rainfall'],
  ENH:   ['Tornadoes possible', 'Damaging winds (58+ mph)', 'Large hail (1"+)', 'Heavy rainfall possible'],
  SLGT:  ['Isolated tornado threat', 'Damaging wind gusts possible', 'Hail up to 1" possible', 'Heavy rainfall'],
  MRGL:  ['Isolated severe storms possible', 'Small hail', 'Brief gusty winds'],
  TSTM:  ['Non-severe thunderstorms', 'Lightning', 'Brief heavy rain', 'Localized gusty winds'],
};

function formatDateTime(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleString('en-US', {
    weekday: 'short', month: 'short', day: 'numeric',
    hour: 'numeric', minute: '2-digit', timeZoneName: 'short',
  });
}

// Fix Leaflet default icon issue
delete (L.Icon.Default.prototype as unknown as Record<string, unknown>)._getIconUrl;
L.Icon.Default.mergeOptions({
  iconUrl: 'https://unpkg.com/leaflet@1.9.4/dist/images/marker-icon.png',
  iconRetinaUrl: 'https://unpkg.com/leaflet@1.9.4/dist/images/marker-icon-2x.png',
  shadowUrl: 'https://unpkg.com/leaflet@1.9.4/dist/images/marker-shadow.png',
});

const TILE_LAYERS = {
  street: {
    url: 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  },
  satellite: {
    url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
    attribution: '&copy; Esri, DigitalGlobe, GeoEye, i-cubed, USDA FSA, USGS, AEX, Getmapping, Aerogrid, IGN, IGP, swisstopo, and the GIS User Community',
  },
  topo: {
    url: 'https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png',
    attribution:
      '&copy; <a href="https://opentopomap.org">OpenTopoMap</a> (<a href="https://creativecommons.org/licenses/by-sa/3.0/">CC-BY-SA</a>)',
  },
};

function MapClickHandler() {
  const setClickedPoint = useMapStore((s) => s.setClickedPoint);
  useMapEvents({
    click: (e) => {
      const { lat, lng } = e.latlng;
      setClickedPoint({ lat, lon: lng });
    },
  });
  return null;
}

function ClickMarker() {
  const clickedPoint = useMapStore((s) => s.clickedPoint);
  if (!clickedPoint) return null;
  return (
    <CircleMarker
      center={[clickedPoint.lat, clickedPoint.lon]}
      radius={6}
      pathOptions={{
        fillColor: '#f59e0b',
        fillOpacity: 1,
        color: '#ffffff',
        weight: 2,
      }}
    />
  );
}

function MapCenterController() {
  const center = useMapStore((s) => s.center);
  const zoom = useMapStore((s) => s.zoom);
  const map = useMap();

  React.useEffect(() => {
    map.setView(center, zoom, { animate: true });
  }, [center, zoom, map]);

  return null;
}

function UserLocationMarker() {
  const userLocation = useMapStore((s) => s.userLocation);
  if (!userLocation) return null;

  return (
    <CircleMarker
      center={[userLocation.lat, userLocation.lon]}
      radius={8}
      pathOptions={{
        fillColor: '#3b82f6',
        fillOpacity: 0.9,
        color: '#ffffff',
        weight: 2,
      }}
    />
  );
}

function SPCLegend() {
  const spcEnabled = useMapStore((s) => s.spcEnabled);
  const spcDay = useMapStore((s) => s.spcDay);

  if (!spcEnabled) return null;

  return (
    <div className="bg-black/70 backdrop-blur-md border border-border-DEFAULT rounded-xl p-3 shadow-lg pointer-events-none">
      <div className="text-[10px] font-bold text-text-secondary uppercase tracking-wider mb-2">
        SPC Day {spcDay} Outlook
      </div>
      {Object.entries(SPC_COLORS).map(([key, val]) => (
        <div key={key} className="flex items-center gap-2 text-[10px] text-text-secondary mb-1">
          <div
            className="w-4 h-3 rounded-sm border flex-shrink-0"
            style={{
              backgroundColor: val.fill,
              borderColor: val.stroke,
            }}
          />
          {val.label}
        </div>
      ))}
    </div>
  );
}

export function MapView() {
  const center = useMapStore((s) => s.center);
  const zoom = useMapStore((s) => s.zoom);
  const baseLayer = useMapStore((s) => s.baseLayer);
  const heatmapEnabled = useMapStore((s) => s.heatmapEnabled);
  const tracksEnabled  = useMapStore((s) => s.tracksEnabled);
  const spcDay = useMapStore((s) => s.spcDay);
  const spcSelected = useMapStore((s) => s.spcSelected);
  const setSpcSelected = useMapStore((s) => s.setSpcSelected);
  const tileConfig = TILE_LAYERS[baseLayer];
  const { data: predictionsData } = usePredictions();

  const spcConfig = spcSelected ? SPC_COLORS[spcSelected.label] : null;

  return (
    <div className="relative w-full h-full">
      <MapContainer
        center={center}
        zoom={zoom}
        style={{ width: '100%', height: '100%' }}
        zoomControl={true}
        preferCanvas={false}
      >
        <TileLayer
          key={baseLayer}
          url={tileConfig.url}
          attribution={tileConfig.attribution}
          maxZoom={19}
        />
        <RadarLayer />
        <MrmsLayer />
        <HrrrOverlayLayer />
        <SPCLayer />
        <HeatmapLayer
          predictions={(predictionsData?.predictions ?? []).filter(
            (p) => p.is_ml_prediction && (p.tornado_probability ?? 0) > 0
          )}
          enabled={heatmapEnabled}
        />
        <StormTrackLayer enabled={tracksEnabled} />
        <AlertPolygons />
        <PredictionMarkers />
        <UserLocationMarker />
        <ClickMarker />
        <MapClickHandler />
        <MapCenterController />
        <InspectorLayer />
      </MapContainer>

      <RadarControls />
      <InspectorPanel />
      <AlertModal />

      {/* Right-side overlays: stack SPC legend + NWS filter vertically */}
      {/* z-[1001] keeps this above Leaflet's panes (max z-700), EnvironmentalPanel (z-500), and sidebar (z-300) */}
      <div className="absolute top-3 right-3 z-[1001] flex flex-col items-end gap-2">
        <SPCLegend />
        <HrrrLegend />
        <AlertFiltersControl />
      </div>

      <Modal
        open={!!spcSelected}
        onClose={() => setSpcSelected(null)}
        title={`SPC Day ${spcDay} Outlook`}
        size="md"
      >
        {spcSelected && spcConfig && (() => {
          const p = spcSelected.properties;
          const validFrom  = p.VALID_ISO  ? formatDateTime(String(p.VALID_ISO))  : null;
          const validUntil = p.EXPIRE_ISO ? formatDateTime(String(p.EXPIRE_ISO)) : null;
          const issuedAt   = p.ISSUE_ISO  ? formatDateTime(String(p.ISSUE_ISO))  : null;
          const forecaster = p.FORECASTER ? String(p.FORECASTER) : null;
          const hazards    = SPC_HAZARDS[spcSelected.label] ?? [];
          return (
            <div className="p-6 space-y-5">
              {/* Header */}
              <div className="flex items-center gap-3">
                <div
                  className="w-4 h-4 rounded-full flex-shrink-0"
                  style={{ backgroundColor: spcConfig.stroke }}
                />
                <span className="text-xl font-semibold text-text-DEFAULT">
                  {spcConfig.label} Risk
                </span>
                <span className="text-xs text-text-muted ml-auto font-mono bg-bg-accent px-2 py-0.5 rounded">
                  {spcSelected.label}
                </span>
              </div>

              {/* Description */}
              <p className="text-text-secondary text-sm leading-relaxed">
                {SPC_DESCRIPTIONS[spcSelected.label] ?? 'No description available.'}
              </p>

              {/* Time window */}
              {(validFrom || validUntil) && (
                <div className="rounded-lg bg-bg-accent/60 border border-border-DEFAULT divide-y divide-border-DEFAULT text-sm">
                  {validFrom && (
                    <div className="flex justify-between items-center px-4 py-2.5">
                      <span className="text-text-muted font-medium">Valid from</span>
                      <span className="text-text-DEFAULT">{validFrom}</span>
                    </div>
                  )}
                  {validUntil && (
                    <div className="flex justify-between items-center px-4 py-2.5">
                      <span className="text-text-muted font-medium">Expires</span>
                      <span className="text-text-DEFAULT">{validUntil}</span>
                    </div>
                  )}
                  {issuedAt && (
                    <div className="flex justify-between items-center px-4 py-2.5">
                      <span className="text-text-muted font-medium">Issued</span>
                      <span className="text-text-DEFAULT">{issuedAt}</span>
                    </div>
                  )}
                  {forecaster && (
                    <div className="flex justify-between items-center px-4 py-2.5">
                      <span className="text-text-muted font-medium">Forecaster</span>
                      <span className="text-text-DEFAULT">{forecaster}</span>
                    </div>
                  )}
                </div>
              )}

              {/* Hazards */}
              {hazards.length > 0 && (
                <div>
                  <p className="text-xs font-semibold uppercase tracking-wide text-text-muted mb-2">
                    Primary Threats
                  </p>
                  <ul className="space-y-1.5">
                    {hazards.map((h) => (
                      <li key={h} className="flex items-start gap-2 text-sm text-text-secondary">
                        <span
                          className="mt-1 w-2 h-2 rounded-full flex-shrink-0"
                          style={{ backgroundColor: spcConfig.stroke }}
                        />
                        {h}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {/* SPC link */}
              <a
                href="https://www.spc.noaa.gov/products/outlook/"
                target="_blank"
                rel="noopener noreferrer"
                className="block text-center text-xs text-blue-400 hover:text-blue-300 underline underline-offset-2"
              >
                View full SPC outlook at spc.noaa.gov →
              </a>
            </div>
          );
        })()}
      </Modal>
    </div>
  );
}
