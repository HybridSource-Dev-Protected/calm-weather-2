import { ImageOverlay } from 'react-leaflet';
import { useMapStore } from '@/stores/mapStore';
import type { HrrrVar } from '@/stores/mapStore';

// Fixed CONUS bounds matching the server-side render
const CONUS_BOUNDS: [[number, number], [number, number]] = [[24, -125], [50, -66]];

export const HRRR_LABELS: Record<HrrrVar, string> = {
  cape:     'CAPE (J/kg)',
  helicity: 'Helicity (m²/s²)',
  shear:    'Wind Shear (kt)',
  dewpoint: 'Dewpoint (°F)',
  stp:      'STP Index',
};

export const HRRR_GRADIENT: Record<HrrrVar, string> = {
  cape:     'linear-gradient(to right, #000080, #0000ff, #00ffff, #ffff00, #ff0000)',
  helicity: 'linear-gradient(to right, #440154, #31688e, #35b779, #fde725)',
  shear:    'linear-gradient(to right, #f7fbff, #6baed6, #08519c)',
  dewpoint: 'linear-gradient(to right, #ffffb2, #fd8d3c, #bd0026)',
  stp:      'linear-gradient(to right, #ffffff, #ffff00, #ff8c00, #ff0000, #8b0000)',
};

export function HrrrOverlayLayer() {
  const hrrrEnabled = useMapStore((s) => s.hrrrEnabled);
  const hrrrVar     = useMapStore((s) => s.hrrrVar);

  if (!hrrrEnabled) return null;

  // Cache-bust every 55 min by rounding to nearest 55-min window
  const slot = Math.floor(Date.now() / (55 * 60 * 1000));
  const url = `/api/overlay/hrrr?var=${hrrrVar}&format=png&_=${slot}`;

  return (
    <ImageOverlay
      url={url}
      bounds={CONUS_BOUNDS}
      opacity={0.75}
      zIndex={300}
    />
  );
}

export function HrrrLegend() {
  const hrrrEnabled = useMapStore((s) => s.hrrrEnabled);
  const hrrrVar     = useMapStore((s) => s.hrrrVar);

  if (!hrrrEnabled) return null;

  return (
    <div className="bg-black/70 backdrop-blur-md border border-border-DEFAULT rounded-xl p-3 shadow-lg pointer-events-none">
      <div className="text-[10px] font-bold text-text-secondary uppercase tracking-wider mb-2">
        {HRRR_LABELS[hrrrVar]}
      </div>
      <div
        className="h-3 w-32 rounded"
        style={{ background: HRRR_GRADIENT[hrrrVar] }}
      />
      <div className="flex justify-between text-[9px] text-text-secondary mt-1">
        <span>Low</span>
        <span>High</span>
      </div>
    </div>
  );
}
