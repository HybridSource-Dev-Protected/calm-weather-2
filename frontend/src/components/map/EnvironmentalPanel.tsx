import React, { useState, useEffect } from 'react';
import { createPortal } from 'react-dom';
import { X, MapPin, Loader2, AlertCircle, Maximize2 } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { useMapStore } from '@/stores/mapStore';
import { api } from '@/api/client';

type Tab = 'indices' | 'radar' | 'srv' | 'hodograph' | 'sounding';

const TABS: { id: Tab; label: string }[] = [
  { id: 'indices',   label: 'Indices'   },
  { id: 'radar',     label: 'NEXRAD'    },
  { id: 'srv',       label: 'SRV'       },
  { id: 'hodograph', label: 'Hodograph' },
  { id: 'sounding',  label: 'Sounding'  },
];

function IndexRow({ label, value, decimals = 1, unit }: { label: string; value: number | undefined | null; decimals?: number; unit?: string }) {
  const display = value != null ? `${value.toFixed(decimals)}${unit ?? ''}` : '--';
  return (
    <div className="flex items-center justify-between py-1.5 border-b border-base-300/50 last:border-0">
      <span className="text-[11px] text-base-content/50">{label}</span>
      <span className="text-[11px] font-semibold text-base-content tabular-nums">{display}</span>
    </div>
  );
}

function GuideSection({ items }: { items: { term: string; desc: string }[] }) {
  const [open, setOpen] = useState(false);
  return (
    <div className={`collapse collapse-arrow mt-3 border border-base-300/60 rounded-xl bg-neutral/40 ${open ? 'collapse-open' : ''}`}>
      <div
        className="collapse-title text-[11px] font-semibold text-base-content/60 py-2 px-3 min-h-0 cursor-pointer"
        onClick={() => setOpen(o => !o)}
      >
        How to read this chart
      </div>
      <div className="collapse-content px-3 py-0">
        <div className="space-y-2 py-2">
          {items.map(({ term, desc }) => (
            <div key={term}>
              <span className="text-[11px] font-semibold text-info">{term}: </span>
              <span className="text-[11px] text-base-content/50">{desc}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

const HODOGRAPH_GUIDE = [
  { term: 'Shape',            desc: 'A large, clockwise-curving loop indicates strong directional shear — the primary ingredient for supercell rotation and tornadoes.' },
  { term: 'Segments',         desc: 'Red = surface to 1 km, yellow = 1–3 km, green = 3–6 km. Longer segments mean faster wind speeds at that layer.' },
  { term: 'SRH (area)',       desc: 'Storm-Relative Helicity is the area swept inside the hodograph curve. >150 m²/s² is notable; >300 m²/s² is significant.' },
  { term: 'Backing winds',    desc: 'Winds that veer (turn clockwise) with height (SE→S→SW→W) are strongly favorable for right-moving supercells in the Northern Hemisphere.' },
  { term: 'Storm motion dot', desc: 'The plotted storm-motion vector shows how far the storm is from the origin — longer offset = greater storm-relative inflow.' },
];

const SOUNDING_GUIDE = [
  { term: 'Red line (Temp)',            desc: 'Temperature profile from surface (bottom) upward. Skewed to the right with altitude — read along diagonal lines.' },
  { term: 'Green/blue line (Dewpoint)', desc: 'Dewpoint trace. When close to the temperature line = nearly saturated air. Large gap = dry air.' },
  { term: 'CAPE (shaded area)',         desc: 'Convective Available Potential Energy — the area between the temperature curve and the moist adiabat above the LFC. Larger area = more instability. >1000 J/kg is notable.' },
  { term: 'LCL',                        desc: 'Lifting Condensation Level — where rising air becomes saturated and clouds form. Lower LCL (<1000 m) favors tornadoes.' },
  { term: 'LFC / EL',                   desc: 'Level of Free Convection (storms ignite here) and Equilibrium Level (storm top). Greater separation = more updraft depth.' },
  { term: 'Wind barbs (right side)',    desc: 'Each full barb = 10 kt, half barb = 5 kt, pennant = 50 kt. Rapid veering with height indicates strong wind shear.' },
  { term: 'CIN (negative area)',        desc: 'Convective Inhibition — energy needed to trigger convection. A small CIN cap with large CAPE can produce explosive storms once lifting occurs.' },
];

interface ImageLightboxProps {
  src: string;
  alt: string;
  title: string;
  description?: string;
  guide?: { term: string; desc: string }[];
}

function ImageWithLightbox({ src, alt, title, description, guide }: ImageLightboxProps) {
  const [loaded, setLoaded]             = useState(false);
  const [error, setError]               = useState(false);
  const [lightboxOpen, setLightboxOpen] = useState(false);

  useEffect(() => {
    if (!lightboxOpen) return;
    const handler = (e: KeyboardEvent) => { if (e.key === 'Escape') setLightboxOpen(false); };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [lightboxOpen]);

  return (
    <>
      <div className="relative group">
        <div className="flex items-center justify-center min-h-[180px] bg-base-300/30 rounded-xl overflow-hidden border border-base-300/50">
          {!loaded && !error && (
            <div className="flex flex-col items-center gap-2 text-base-content/40">
              <Loader2 size={20} className="animate-spin" />
              <span className="text-xs">Loading...</span>
            </div>
          )}
          {error && (
            <div className="flex flex-col items-center gap-2 text-base-content/40">
              <AlertCircle size={20} />
              <span className="text-xs">Image unavailable</span>
            </div>
          )}
          <img
            src={src}
            alt={alt}
            className={`w-full rounded-xl cursor-zoom-in transition-opacity ${loaded ? 'block opacity-100' : 'hidden opacity-0'}`}
            onLoad={() => setLoaded(true)}
            onError={() => { setError(true); setLoaded(false); }}
            onClick={() => loaded && setLightboxOpen(true)}
          />
        </div>
        {loaded && (
          <button
            onClick={() => setLightboxOpen(true)}
            className="absolute top-2 right-2 btn btn-xs btn-ghost bg-black/60 hover:bg-black/80 text-white/70 hover:text-white opacity-0 group-hover:opacity-100 transition-opacity border border-white/10"
            title="View full size"
          >
            <Maximize2 size={12} />
          </button>
        )}
      </div>

      {lightboxOpen && createPortal(
        <div
          className="fixed inset-0 z-[9000] flex items-center justify-center p-4 md:p-8"
          onClick={() => setLightboxOpen(false)}
        >
          <div className="absolute inset-0 bg-black/85 backdrop-blur-sm" />
          <div
            className="relative z-10 flex flex-col card bg-base-200 border border-base-300 shadow-2xl max-w-4xl w-full max-h-[90vh]"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between px-5 py-3 border-b border-base-300 flex-shrink-0">
              <div>
                <div className="text-sm font-semibold">{title}</div>
                {description && <div className="text-[11px] text-base-content/40 mt-0.5">{description}</div>}
              </div>
              <button onClick={() => setLightboxOpen(false)} className="btn btn-sm btn-ghost btn-circle">
                <X size={16} />
              </button>
            </div>
            <div className="flex-1 overflow-auto p-4 min-h-0">
              <img
                src={src}
                alt={alt}
                className={`max-w-full object-contain rounded-xl mx-auto block ${guide ? 'max-h-[55vh]' : 'max-h-full'}`}
              />
              {guide && <GuideSection items={guide} />}
            </div>
            <div className="px-5 py-2 border-t border-base-300/50 flex-shrink-0">
              <span className="text-[10px] text-base-content/30">Click outside or press Esc to close</span>
            </div>
          </div>
        </div>,
        document.body
      )}
    </>
  );
}

export function EnvironmentalPanel() {
  const clickedPoint    = useMapStore((s) => s.clickedPoint);
  const setClickedPoint = useMapStore((s) => s.setClickedPoint);
  const [activeTab, setActiveTab] = useState<Tab>('indices');

  const { data: indices, isLoading, error } = useQuery({
    queryKey: ['indices', clickedPoint?.lat, clickedPoint?.lon],
    queryFn:  () => api.indicesAtPoint(clickedPoint!.lat, clickedPoint!.lon),
    enabled:  !!clickedPoint,
    staleTime: 5 * 60 * 1000,
  });

  React.useEffect(() => {
    const handler = (e: KeyboardEvent) => { if (e.key === 'Escape') setClickedPoint(null); };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [setClickedPoint]);

  if (!clickedPoint) return null;

  const { lat, lon } = clickedPoint;
  const nexradSrc    = `/api/tornado/nexrad?lat=${lat}&lon=${lon}`;
  const srvSrc       = `/api/tornado/nexrad-srv?lat=${lat}&lon=${lon}`;
  const hodographSrc = `/api/tornado/hodograph?lat=${lat}&lon=${lon}`;
  const soundingSrc  = `/api/tornado/sounding?lat=${lat}&lon=${lon}`;
  const coordLabel   = lat != null ? `${lat.toFixed(3)}°N, ${lon.toFixed(3)}°` : '';

  return (
    <div className="
      pointer-events-auto flex flex-col bg-base-200 shadow-2xl z-[500]
      fixed bottom-0 left-0 right-0 max-h-[70vh] rounded-t-2xl border-t border-base-300
      md:absolute md:inset-auto md:top-0 md:right-0 md:h-full md:w-80 md:rounded-none md:border-t-0 md:border-l md:border-r-0
    ">
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-3 border-b border-base-300 flex-shrink-0">
        <div className="flex items-center gap-2">
          <div className="w-7 h-7 rounded-lg bg-warning/15 border border-warning/30 flex items-center justify-center">
            <MapPin size={13} className="text-warning" />
          </div>
          <div>
            <div className="text-xs font-bold text-base-content uppercase tracking-wider">Environmental Details</div>
            <div className="text-[10px] text-base-content/40 font-mono">{coordLabel}</div>
          </div>
        </div>
        <button onClick={() => setClickedPoint(null)} className="btn btn-xs btn-ghost btn-circle text-base-content/40">
          <X size={14} />
        </button>
      </div>

      {/* Tabs */}
      <div className="tabs tabs-bordered flex-shrink-0 border-b border-base-300 bg-base-300/20">
        {TABS.map((tab) => (
          <button
            key={tab.id}
            role="tab"
            onClick={() => setActiveTab(tab.id)}
            className={`tab tab-sm ${activeTab === tab.id ? 'tab-active text-primary font-semibold' : 'text-base-content/40 hover:text-base-content/70'}`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {/* Content */}
      <div className="flex-1 overflow-y-auto p-4">

        {activeTab === 'indices' && (
          <div>
            {isLoading && (
              <div className="flex items-center gap-2 text-base-content/40 py-8 justify-center">
                <span className="loading loading-dots loading-sm" />
                <span className="text-xs">Fetching atmospheric data...</span>
              </div>
            )}
            {error && (
              <div className="alert alert-error text-xs py-2">
                <AlertCircle size={14} />
                Failed to load indices for this point
              </div>
            )}
            {indices && (
              <div className="space-y-4">
                {indices.confidence_rating && (
                  <div className="flex items-center gap-2 text-[10px]">
                    <span className="text-base-content/40">Data quality:</span>
                    <span className={`badge badge-sm font-bold ${
                      indices.confidence_rating === 'high'   ? 'badge-success'
                      : indices.confidence_rating === 'medium' ? 'badge-warning'
                      : 'badge-neutral'
                    }`}>
                      {indices.confidence_rating.toUpperCase()}
                    </span>
                    {indices.cape_source && (
                      <span className="text-base-content/40">({indices.cape_source})</span>
                    )}
                  </div>
                )}
                <div>
                  <div className="text-[10px] font-bold text-base-content/40 uppercase tracking-widest mb-2">Composite Indices</div>
                  <IndexRow label="STP (Significant Tornado Param)" value={indices.significant_tornado}   decimals={2} />
                  <IndexRow label="SCP (Supercell Composite Param)" value={indices.supercell_composite}   decimals={2} />
                </div>
                <div>
                  <div className="text-[10px] font-bold text-base-content/40 uppercase tracking-widest mb-2">Thermodynamics</div>
                  <IndexRow label="CAPE" value={indices.cape_j_kg} decimals={0} unit=" J/kg" />
                </div>
                <div>
                  <div className="text-[10px] font-bold text-base-content/40 uppercase tracking-widest mb-2">Kinematics</div>
                  <IndexRow label="0–3 km SRH" value={indices.helicity_m2_s2 ?? indices.srh_03_km_m2_s2} decimals={0} unit=" m²/s²" />
                  <IndexRow label="0–1 km SRH" value={indices.srh_01km ?? indices.srh_01_km_m2_s2} decimals={0} unit=" m²/s²" />
                  <IndexRow label="Bulk Wind Shear (0–6 km)" value={indices.shear_06_km_knots ?? indices.wind_shear_knots} decimals={1} unit=" kts" />
                  {indices.shear_03_km_knots != null && (
                    <IndexRow label="Shear (0–3 km)" value={indices.shear_03_km_knots} decimals={1} unit=" kts" />
                  )}
                  {indices.shear_01_km_knots != null && (
                    <IndexRow label="Shear (0–1 km)" value={indices.shear_01_km_knots} decimals={1} unit=" kts" />
                  )}
                </div>
                {indices.data_time && (
                  <div className="text-[10px] text-base-content/30 pt-2 border-t border-base-300/40 font-mono">
                    Data valid: {indices.data_time}
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {activeTab === 'radar' && (
          <div className="space-y-3">
            <div className="text-[10px] text-base-content/40">
              Nearest NEXRAD Level 3 reflectivity — click image to expand
            </div>
            <ImageWithLightbox
              src={nexradSrc}
              alt="NEXRAD Level 3 Reflectivity"
              title="NEXRAD Level 3 Reflectivity"
              description={`${coordLabel} · nearest WSR-88D site`}
            />
          </div>
        )}

        {activeTab === 'srv' && (
          <div className="space-y-3">
            <div className="text-[10px] text-base-content/40">
              Storm-Relative Velocity (SRV) — green = inbound, red = outbound. Click image to expand.
            </div>
            <ImageWithLightbox
              src={srvSrc}
              alt="Storm-Relative Velocity"
              title="Storm-Relative Velocity (SRV)"
              description={`${coordLabel} · nearest WSR-88D site`}
            />
          </div>
        )}

        {activeTab === 'hodograph' && (
          <div className="space-y-3">
            <div className="text-[10px] text-base-content/40">
              Storm-relative wind hodograph — click image to expand
            </div>
            <ImageWithLightbox
              src={hodographSrc}
              alt="Wind Hodograph"
              title="Wind Hodograph"
              description={`${coordLabel} · from pressure-level wind data`}
              guide={HODOGRAPH_GUIDE}
            />
          </div>
        )}

        {activeTab === 'sounding' && (
          <div className="space-y-3">
            <div className="text-[10px] text-base-content/40">
              Skew-T log-P sounding — click image to expand
            </div>
            <ImageWithLightbox
              src={soundingSrc}
              alt="Skew-T Sounding"
              title="Skew-T Log-P Sounding"
              description={`${coordLabel} · from pressure-level data`}
              guide={SOUNDING_GUIDE}
            />
          </div>
        )}
      </div>

      {/* Hidden preload */}
      <div className="hidden" aria-hidden="true">
        <img src={nexradSrc} alt="" />
        <img src={srvSrc} alt="" />
        <img src={hodographSrc} alt="" />
        <img src={soundingSrc} alt="" />
      </div>
    </div>
  );
}
