import React, { useState } from 'react';
import { MapPin, Radio, CheckCircle, XCircle, ChevronDown, ChevronUp, Activity, ExternalLink, AlertTriangle } from 'lucide-react';
import type { Prediction, Alert } from '@/api/types';
import { RISK_CONFIG } from '@/utils/riskColors';
import { formatPercent, formatTimestamp, formatLatLon } from '@/utils/format';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Modal } from '@/components/ui/Modal';
import { IngredientsGrid } from './IngredientDetail';
import { useMapStore } from '@/stores/mapStore';
import { useUIStore } from '@/stores/uiStore';


function SkewTPanel({ lat, lon }: { lat: number; lon: number }) {
  const [open, setOpen] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState(false);
  const src = `/api/tornado/sounding?lat=${lat}&lon=${lon}`;

  return (
    <div className="bg-base-300/50 rounded-xl border border-base-300 overflow-hidden">
      <button
        className="w-full flex items-center justify-between px-4 py-3 hover:bg-base-300/80 transition-colors"
        onClick={() => setOpen((o) => !o)}
      >
        <div className="flex items-center gap-2">
          <Activity size={14} className="text-primary" />
          <span className="text-sm font-semibold text-base-content">Atmospheric Sounding (Skew-T)</span>
          <span className="text-[10px] text-base-content/40 bg-base-300 px-1.5 py-0.5 rounded">Power user</span>
        </div>
        {open ? <ChevronUp size={14} className="text-base-content/40" /> : <ChevronDown size={14} className="text-base-content/40" />}
      </button>

      {open && (
        <div className="border-t border-base-300">
          {error ? (
            <div className="p-6 text-center text-sm text-base-content/40">
              Sounding data unavailable for this location.
            </div>
          ) : (
            <div className="relative">
              {!loaded && (
                <div className="absolute inset-0 flex items-center justify-center bg-base-300/60 z-10 min-h-[200px]">
                  <div className="flex flex-col items-center gap-2">
                    <span className="loading loading-spinner loading-md text-primary" />
                    <span className="text-xs text-base-content/40">Building sounding…</span>
                  </div>
                </div>
              )}
              <img
                src={src}
                alt="Skew-T sounding chart"
                className="w-full rounded-b-xl"
                style={{ minHeight: loaded ? undefined : '200px', display: 'block' }}
                onLoad={() => setLoaded(true)}
                onError={() => { setError(true); setLoaded(true); }}
              />
            </div>
          )}
          <div className="px-4 py-2 border-t border-base-300 bg-base-300/30">
            <p className="text-[10px] text-base-content/30 leading-relaxed">
              Skew-T/Log-P diagram showing temperature (red), dewpoint (green), parcel trace (yellow dashed),
              CAPE (orange fill), CIN (purple fill), and wind barbs. Source: HRRR analysis.
            </p>
          </div>
        </div>
      )}
    </div>
  );
}

// ── Inline alert banner shown at the top of PredictionModal when the
// prediction point falls inside an active NWS warning polygon ────────────────

function AlertBanner({ alert }: { alert: Alert }) {
  const isTornado = alert.event.toLowerCase().includes('tornado warning');
  const accentColor = isTornado ? '#ef4444' : '#f97316';

  const now = Date.now();
  const expMs = new Date(alert.expires).getTime() - now;
  const timeLeft = expMs <= 0 ? 'Expired' : (() => {
    const s = Math.floor(expMs / 1000);
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    return h > 0 ? `${h}h ${m}m remaining` : `${m}m remaining`;
  })();

  return (
    <div
      className="rounded-xl p-4 border flex flex-col gap-2"
      style={{ borderColor: accentColor + '55', backgroundColor: accentColor + '18' }}
    >
      <div className="flex items-center gap-2">
        <AlertTriangle size={14} style={{ color: accentColor }} />
        <span className="text-sm font-bold" style={{ color: accentColor }}>{alert.event}</span>
      </div>
      {alert.headline && (
        <p className="text-xs text-base-content/70 leading-relaxed">{alert.headline}</p>
      )}
      <div className="flex items-center justify-between text-xs text-base-content/50">
        <span>{alert.area}</span>
        <span className="font-semibold" style={{ color: expMs <= 0 ? '#6b7280' : '#fbbf24' }}>
          {timeLeft}
        </span>
      </div>
      {alert.nws_url && (
        <a
          href={alert.nws_url}
          target="_blank"
          rel="noopener noreferrer"
          className="flex items-center gap-1 text-xs text-blue-400 hover:text-blue-300 mt-1"
        >
          View on NWS <ExternalLink size={10} />
        </a>
      )}
    </div>
  );
}

export function PredictionModal() {
  const prediction = useMapStore((s) => s.selectedPrediction);
  const selectedAlert = useMapStore((s) => s.selectedAlert);
  const selectPrediction = useMapStore((s) => s.selectPrediction);
  const selectAlert = useMapStore((s) => s.selectAlert);
  const setNexradModalOpen = useUIStore((s) => s.setNexradModalOpen);

  const handleClose = () => { selectPrediction(null); selectAlert(null); };
  const handleNexrad = () => {
    if (!prediction) return;
    setNexradModalOpen(true, { lat: prediction.lat, lon: prediction.lon });
    handleClose();
  };

  if (!prediction) return null;

  const riskCfg = RISK_CONFIG[prediction.risk_level];
  const locationLabel =
    prediction.nearest_city && prediction.state
      ? `${prediction.nearest_city}, ${prediction.state}`
      : formatLatLon(prediction.lat, prediction.lon);

  return (
    <Modal open={!!prediction} onClose={handleClose} size="xl">
      <div className="p-6 space-y-6">
        {/* Active NWS alert banner — shown when prediction overlaps a warning */}
        {selectedAlert && <AlertBanner alert={selectedAlert} />}

        {/* Header */}
        <div className="flex items-start justify-between gap-4">
          <div>
            <div className="flex items-center gap-3 mb-2">
              <Badge risk={prediction.risk_level} size="lg">
                {riskCfg.label} Risk
              </Badge>
              {prediction.tds_detected && (
                <span className="px-2 py-1 bg-purple-900/40 border border-purple-700/40 rounded-full text-xs text-purple-300 font-medium">
                  TDS Detected
                </span>
              )}
            </div>
            <div
              className="text-4xl font-bold mb-1"
              style={{ color: riskCfg.bg }}
            >
              {formatPercent(prediction.tornado_probability, 1)}
            </div>
            <div className="text-sm text-base-content/40">Tornado Probability</div>
          </div>
          <div className="text-right">
            <div className="flex items-center gap-1.5 text-sm text-base-content/70 mb-1">
              <MapPin size={14} />
              {locationLabel}
            </div>
            <div className="text-xs text-base-content/40 font-mono">
              {formatLatLon(prediction.lat, prediction.lon)}
            </div>
            <div className="text-xs text-base-content/40 mt-1">
              {formatTimestamp(prediction.timestamp)}
            </div>
          </div>
        </div>

        {/* Weather indices — clickable ingredient cards with scales */}
        <div>
          <h3 className="text-sm font-semibold text-base-content mb-3">Weather Ingredients</h3>
          <IngredientsGrid
            cape={prediction.cape}
            helicity={prediction.helicity}
            srh_01km={prediction.srh_01km}
            wind_shear={prediction.wind_shear}
            storm_motion={prediction.storm_motion}
            temp={prediction.temp}
            dewpoint={prediction.dewpoint}
            humidity={prediction.humidity}
            pressure={prediction.pressure}
            stp={prediction.stp}
            scp={prediction.scp}
            lapse_rate={prediction.lapse_rate}
            vrot_kt={prediction.vrot_kt}
            vrot_quality={prediction.vrot_quality}
            vrot_site={prediction.vrot_site}
            vrot_range_km={prediction.vrot_range_km}
          />
        </div>

        {/* Skew-T sounding */}
        <SkewTPanel lat={prediction.lat} lon={prediction.lon} />

        {/* Validation outcome */}
        {prediction.validation_outcome && (
          <div className="bg-base-300/50 rounded-xl p-4 border border-base-300">
            <h3 className="text-sm font-semibold text-base-content mb-2">Validation Outcome</h3>
            {prediction.validation_outcome === 'hit' ? (
              <div className="flex items-center gap-2 text-success">
                <CheckCircle size={16} />
                <span className="text-sm font-medium">Verified Hit — Tornado was confirmed</span>
              </div>
            ) : prediction.validation_outcome === 'false_alarm' ? (
              <div className="flex items-center gap-2 text-error">
                <XCircle size={16} />
                <span className="text-sm font-medium">False Alarm — No tornado occurred</span>
              </div>
            ) : (
              <div className="text-sm text-base-content/70">No tornado event recorded</div>
            )}
          </div>
        )}

        {/* Actions */}
        <div className="flex gap-3 pt-2 border-t border-base-300">
          <Button variant="primary" onClick={handleNexrad} className="gap-2">
            <Radio size={14} />
            Open NEXRAD
          </Button>
          <Button variant="secondary" onClick={handleClose}>
            Close
          </Button>
        </div>
      </div>
    </Modal>
  );
}
