import { useEffect, useRef, useState } from 'react';
import { useMapStore } from '@/stores/mapStore';

interface Indices {
  cape_j_kg: number;
  helicity_m2_s2: number;
  srh_01km?: number;
  srh_01_km_m2_s2?: number;
  srh_03_km_m2_s2?: number;
  wind_shear_knots: number;
  shear_06_km_knots?: number;
  significant_tornado: number;
  supercell_composite: number;
  confidence_rating: string;
  cape_source: string;
}

function stpColor(v: number) {
  if (v >= 4) return '#ff4444';
  if (v >= 2) return '#ff8800';
  if (v >= 1) return '#ffcc00';
  if (v >= 0.5) return '#88cc44';
  return '#888888';
}

function capeColor(v: number) {
  if (v >= 3000) return '#ff4444';
  if (v >= 2000) return '#ff8800';
  if (v >= 1000) return '#ffcc00';
  if (v >= 500)  return '#88cc44';
  return '#888888';
}

function srhColor(v: number) {
  if (v >= 400) return '#ff4444';
  if (v >= 250) return '#ff8800';
  if (v >= 150) return '#ffcc00';
  if (v >= 75)  return '#88cc44';
  return '#888888';
}

function shearColor(v: number) {
  if (v >= 50) return '#ff4444';
  if (v >= 35) return '#ff8800';
  if (v >= 20) return '#ffcc00';
  if (v >= 10) return '#88cc44';
  return '#888888';
}

function Row({ label, value, color, unit }: { label: string; value: string | number; color?: string; unit?: string }) {
  return (
    <div className="flex justify-between items-center gap-4 py-0.5">
      <span className="text-xs text-white/50 whitespace-nowrap">{label}</span>
      <span className="text-xs font-mono font-semibold" style={{ color: color ?? '#ffffff' }}>
        {value}{unit ? <span className="text-white/40 font-normal ml-0.5">{unit}</span> : null}
      </span>
    </div>
  );
}

export function InspectorPanel() {
  const inspectorEnabled = useMapStore((s) => s.inspectorEnabled);
  const inspectorPoint   = useMapStore((s) => s.inspectorPoint);

  const [cursor, setCursor]   = useState<{ x: number; y: number } | null>(null);
  const [data, setData]       = useState<Indices | null>(null);
  const [loading, setLoading] = useState(false);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastFetchRef = useRef<{ lat: number; lon: number } | null>(null);

  // Track raw cursor screen position
  useEffect(() => {
    const onMove = (e: MouseEvent) => setCursor({ x: e.clientX, y: e.clientY });
    window.addEventListener('mousemove', onMove);
    return () => window.removeEventListener('mousemove', onMove);
  }, []);

  // Fetch indices when lat/lon changes meaningfully
  useEffect(() => {
    if (!inspectorEnabled || !inspectorPoint) {
      setData(null);
      return;
    }

    const { lat, lon } = inspectorPoint;

    // Skip if within ~5km of last fetch
    if (lastFetchRef.current) {
      const dlat = Math.abs(lat - lastFetchRef.current.lat);
      const dlon = Math.abs(lon - lastFetchRef.current.lon);
      if (dlat < 0.05 && dlon < 0.05) return;
    }

    if (debounceRef.current) clearTimeout(debounceRef.current);
    // Clear immediately so stale values don't linger while the new point loads
    setData(null);
    setLoading(true);
    debounceRef.current = setTimeout(async () => {
      lastFetchRef.current = { lat, lon };
      try {
        const res = await fetch(`/api/tornado/indices/json?lat=${lat.toFixed(4)}&lon=${lon.toFixed(4)}`);
        if (res.ok) setData(await res.json());
      } catch {
        // network error — leave blank
      } finally {
        setLoading(false);
      }
    }, 350);
  }, [inspectorEnabled, inspectorPoint]);

  // Clear when inspector turned off
  useEffect(() => {
    if (!inspectorEnabled) { setData(null); lastFetchRef.current = null; }
  }, [inspectorEnabled]);

  if (!inspectorEnabled || !inspectorPoint || !cursor) return null;

  // Offset panel from cursor so it doesn't cover what you're hovering
  const panelW = 220;
  const panelH = 240;
  const offsetX = 18;
  const offsetY = 18;
  let left = cursor.x + offsetX;
  let top  = cursor.y + offsetY;
  if (left + panelW > window.innerWidth  - 8) left = cursor.x - panelW - offsetX;
  if (top  + panelH > window.innerHeight - 8) top  = cursor.y - panelH - offsetY;

  const srh03 = data?.srh_03_km_m2_s2 ?? data?.helicity_m2_s2 ?? null;
  const srh01 = data?.srh_01km ?? data?.srh_01_km_m2_s2 ?? null;
  const shear = data?.shear_06_km_knots ?? data?.wind_shear_knots ?? null;

  return (
    <div
      className="fixed z-[9999] pointer-events-none select-none"
      style={{ left, top }}
    >
      <div
        className="rounded-lg border border-white/10 shadow-2xl text-white"
        style={{
          background: 'rgba(14, 18, 28, 0.93)',
          backdropFilter: 'blur(8px)',
          width: panelW,
          padding: '10px 12px',
        }}
      >
        {/* Header */}
        <div className="flex items-center justify-between mb-2">
          <span className="text-[10px] font-semibold uppercase tracking-widest text-white/40">
            Inspector
          </span>
          <span className="text-[10px] font-mono text-white/30">
            {inspectorPoint.lat.toFixed(3)}, {inspectorPoint.lon.toFixed(3)}
          </span>
        </div>

        {loading && (
          <div className="space-y-0.5 animate-pulse">
            {[60, 80, 70, 75, null, 50, 55, null].map((w, i) =>
              w === null ? (
                <div key={i} className="border-t border-white/10 my-1.5" />
              ) : (
                <div key={i} className="flex justify-between items-center py-0.5">
                  <div className="h-2.5 rounded bg-white/10" style={{ width: `${w - 20}%` }} />
                  <div className="h-2.5 rounded bg-white/15" style={{ width: `${100 - w}%`, maxWidth: 56 }} />
                </div>
              )
            )}
            <div className="border-t border-white/10 my-1.5" />
            <div className="flex justify-between">
              <div className="h-2 w-10 rounded bg-white/10" />
              <div className="h-2 w-14 rounded bg-white/10" />
            </div>
          </div>
        )}

        {!loading && data && (
          <div className="space-y-0.5">
            <Row
              label="CAPE"
              value={Math.round(data.cape_j_kg)}
              color={capeColor(data.cape_j_kg)}
              unit=" J/kg"
            />
            {srh03 !== null && (
              <Row
                label="SRH 0–3km"
                value={Math.round(srh03)}
                color={srhColor(srh03)}
                unit=" m²/s²"
              />
            )}
            {srh01 !== null && (
              <Row
                label="SRH 0–1km"
                value={Math.round(srh01)}
                color={srhColor(srh01)}
                unit=" m²/s²"
              />
            )}
            {shear !== null && (
              <Row
                label="Shear 0–6km"
                value={Math.round(shear)}
                color={shearColor(shear)}
                unit=" kt"
              />
            )}

            <div className="border-t border-white/10 my-1.5" />

            <Row
              label="STP"
              value={data.significant_tornado.toFixed(1)}
              color={stpColor(data.significant_tornado)}
            />
            <Row
              label="SCP"
              value={data.supercell_composite.toFixed(1)}
              color={stpColor(data.supercell_composite / 2)}
            />

            <div className="border-t border-white/10 my-1.5" />

            <div className="flex justify-between items-center pt-0.5">
              <span className="text-[10px] text-white/25">
                {data.cape_source === 'hrrr' ? 'HRRR' : data.cape_source?.toUpperCase() ?? ''}
              </span>
              <span
                className="text-[10px]"
                style={{
                  color: data.confidence_rating === 'high' ? '#88cc44'
                       : data.confidence_rating === 'medium' ? '#ffcc00'
                       : '#888888',
                }}
              >
                {data.confidence_rating} conf
              </span>
            </div>
          </div>
        )}

        {!loading && !data && (
          <div className="text-[11px] text-white/30 text-center py-3">
            Outside CONUS or data unavailable
          </div>
        )}
      </div>
    </div>
  );
}
