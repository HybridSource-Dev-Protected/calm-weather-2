import React, { memo, useEffect, useState } from 'react';
import { MapPin, Clock, CheckCircle, XCircle, Radio } from 'lucide-react';
import { clsx } from 'clsx';
import type { Prediction } from '@/api/types';
import { RISK_CONFIG } from '@/utils/riskColors';
import { formatPercent, formatRelative, formatWallClock } from '@/utils/format';
import { Badge } from '@/components/ui/Badge';
import { useMapStore } from '@/stores/mapStore';
import { useUIStore } from '@/stores/uiStore';
import { PredictionSparkline } from './PredictionSparkline';

interface PredictionCardProps {
  prediction: Prediction;
  isSelected?: boolean;
}

const EXTENDED_THRESHOLD_MS = 2 * 60 * 60 * 1000; // 2 hours

function activeDuration(firstSeenUtc: string): { label: string; extended: boolean } | null {
  const ms = Date.now() - new Date(firstSeenUtc).getTime();
  if (!isFinite(ms) || ms < 15 * 60 * 1000) return null;
  const h = Math.floor(ms / 3600000);
  const m = Math.floor((ms % 3600000) / 60000);
  const label = h > 0 ? `${h}h ${m}m` : `${m}m`;
  return { label, extended: ms >= EXTENDED_THRESHOLD_MS };
}

/** Ticks every 60 s so relative-time labels ("Active 4m", "1m ago") stay current. */
function useMinuteTick() {
  const [, setTick] = useState(0);
  useEffect(() => {
    const id = setInterval(() => setTick((t) => t + 1), 60_000);
    return () => clearInterval(id);
  }, []);
}

export const PredictionCard = memo(function PredictionCard({
  prediction,
  isSelected,
}: PredictionCardProps) {
  useMinuteTick();
  const riskCfg = RISK_CONFIG[prediction.risk_level];
  const selectPrediction  = useMapStore((s) => s.selectPrediction);
  const setCenter         = useMapStore((s) => s.setCenter);
  const setNexradModalOpen = useUIStore((s) => s.setNexradModalOpen);
  const setSidebarOpen    = useUIStore((s) => s.setSidebarOpen);

  const handleClick = () => {
    setCenter([prediction.lat, prediction.lon]);
    selectPrediction(prediction);
    setSidebarOpen(false);
  };

  const handleNexrad = (e: React.MouseEvent) => {
    e.stopPropagation();
    setNexradModalOpen(true, { lat: prediction.lat, lon: prediction.lon });
  };

  const handleViewDetails = (e: React.MouseEvent) => {
    e.stopPropagation();
    selectPrediction(prediction);
  };

  function formatLocationLabel(pred: typeof prediction): string {
    const raw =
      pred.location ||
      (pred.nearest_city && pred.state ? `${pred.nearest_city}, ${pred.state}` : null);
    if (!raw) return `${pred.lat.toFixed(2)}, ${pred.lon.toFixed(2)}`;
    const parts = raw.split(/;\s*|,\s*(?=[A-Z]{2}\b)/).map((p) => p.trim()).filter(Boolean);
    if (parts.length <= 3) return parts.join('; ');
    return `${parts.slice(0, 3).join('; ')} +${parts.length - 3} more`;
  }

  const locationLabel = formatLocationLabel(prediction);
  const activeFor = prediction.first_seen_utc ? activeDuration(prediction.first_seen_utc) : null;

  return (
    <div
      className={clsx(
        'card bg-base-200 border cursor-pointer transition-all duration-200 group overflow-hidden',
        isSelected
          ? 'border-primary shadow-lg'
          : 'border-base-300 hover:border-base-content/20 hover:shadow-md'
      )}
      style={{
        borderLeftColor: riskCfg.bg,
        borderLeftWidth: '3px',
        boxShadow: isSelected ? `0 0 16px ${riskCfg.glow}, 0 4px 24px rgba(0,0,0,0.4)` : undefined,
      }}
      onClick={handleClick}
    >
      <div className="card-body p-3.5 gap-0">

        {/* Top row: badge + radial-progress probability */}
        <div className="flex items-start justify-between gap-2 mb-2">
          <div className="flex items-center gap-1.5 flex-wrap">
            <Badge risk={prediction.risk_level} size="sm">
              {riskCfg.label}
            </Badge>
            {(prediction.cluster_size ?? 1) > 1 && (
              <span className="badge badge-sm badge-neutral font-medium">
                {prediction.cluster_size} areas
              </span>
            )}
            {activeFor && !activeFor.extended && (
              <span className="badge badge-sm badge-warning badge-outline font-medium">
                Active {activeFor.label}
              </span>
            )}
            {activeFor?.extended && (
              <span
                className="badge badge-sm font-medium"
                style={{ backgroundColor: 'rgba(100,116,139,0.25)', borderColor: 'rgba(148,163,184,0.4)', color: '#94a3b8' }}
                title="Persistent environment — active for over 2 hours. Conditions remain elevated but no imminent event confirmed."
              >
                Extended · {activeFor.label}
              </span>
            )}
            {prediction.tds_detected && (
              <span className="badge badge-sm font-medium"
                style={{ backgroundColor: 'rgba(147,51,234,0.3)', borderColor: 'rgba(167,139,250,0.5)', color: '#c4b5fd' }}>
                TDS
              </span>
            )}
          </div>
          <div
            className="radial-progress flex-shrink-0"
            style={{
              '--value': Math.round(prediction.tornado_probability * 100),
              '--size': '3.5rem',
              '--thickness': '3px',
              color: riskCfg.bg,
            } as React.CSSProperties}
            role="progressbar"
          >
            <span className="text-[11px] font-black tabular-nums" style={{ color: riskCfg.bg }}>
              {Math.round(prediction.tornado_probability * 100)}%
            </span>
          </div>
        </div>

        {/* Location */}
        <div className="flex items-center gap-1 text-xs text-base-content/60 mb-1.5">
          <MapPin size={11} className="text-base-content/40 flex-shrink-0" />
          <span className="truncate">{locationLabel}</span>
        </div>

        {/* Time */}
        <div className="flex items-center gap-1 flex-wrap text-[10px] text-base-content/35 mb-3">
          <Clock size={10} className="flex-shrink-0" />
          {prediction.is_continuation && prediction.first_seen_utc ? (
            <>
              <span>First seen {formatWallClock(prediction.first_seen_utc)}</span>
              <span className="text-base-content/20">·</span>
              <span>updated {formatWallClock(prediction.timestamp)}</span>
              <span className="text-base-content/20">·</span>
              <span>{formatRelative(prediction.timestamp)}</span>
            </>
          ) : (
            <>
              <span>Issued {formatWallClock(prediction.timestamp)}</span>
              <span className="text-base-content/20">·</span>
              <span>{formatRelative(prediction.timestamp)}</span>
            </>
          )}
        </div>

        {/* Key indices — mini stat grid */}
        <div className="grid grid-cols-4 gap-1 mb-3">
          {[
            { label: 'CAPE', value: prediction.cape?.toFixed(0),       unit: '' },
            { label: 'SRH',  value: prediction.helicity?.toFixed(0),   unit: '' },
            { label: 'Shr',  value: prediction.wind_shear?.toFixed(0), unit: 'kt' },
            { label: 'STP',  value: prediction.stp?.toFixed(1),        unit: '' },
          ].map(({ label, value, unit }) => (
            <div key={label} className="bg-base-300/60 rounded-lg py-1.5 px-1 text-center">
              <div className="text-[9px] text-base-content/40 uppercase tracking-wider leading-none mb-0.5">{label}</div>
              <div className="text-xs font-bold tabular-nums text-base-content">
                {value ?? '--'}
                {unit && <span className="text-base-content/40 font-normal text-[9px]"> {unit}</span>}
              </div>
            </div>
          ))}
        </div>

        {/* Probability trend sparkline — shown when we have ≥2 history points */}
        {(prediction.is_continuation || (prediction.probability_history?.length ?? 0) >= 2) && (
          <PredictionSparkline
            prediction={prediction}
            riskColor={riskCfg.bg}
          />
        )}

        {/* Validation outcome */}
        {prediction.validation_outcome && (
          <div className="mb-2">
            {prediction.validation_outcome === 'hit' ? (
              <div className="flex items-center gap-1 text-[10px] text-success font-medium">
                <CheckCircle size={11} />
                Verified Hit
              </div>
            ) : prediction.validation_outcome === 'false_alarm' ? (
              <div className="flex items-center gap-1 text-[10px] text-error font-medium">
                <XCircle size={11} />
                False Alarm
              </div>
            ) : null}
          </div>
        )}

        {/* Actions */}
        <div className="flex gap-1.5 pt-2 border-t border-base-300">
          <button
            className="btn btn-xs btn-ghost flex-1 text-[11px]"
            onClick={handleViewDetails}
          >
            Details
          </button>
          <button
            className="btn btn-xs btn-ghost flex-1 text-[11px] text-primary hover:text-primary"
            onClick={handleNexrad}
          >
            <Radio size={11} />
            NEXRAD
          </button>
        </div>
      </div>
    </div>
  );
});
