import React, { memo, useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { TrendingUp, TrendingDown, Minus } from 'lucide-react';
import { api } from '@/api/client';
import type { TimelinePoint, Prediction } from '@/api/types';
import { SPC_COLORS } from '@/utils/riskColors';

// Maps risk_level string → display color
const RISK_COLORS: Record<string, string> = {
  high:     '#dc2626',
  moderate: '#f97316',
  enhanced: '#f97316',
  slight:   '#eab308',
  low:      '#22c55e',
  'very-low': '#6b7280',
};

interface PredictionSparklineProps {
  prediction: Prediction;
  riskColor: string;
}

/** Round to 0.4° grid so nearby-prediction cards share the same React Query cache entry */
function gridRound(v: number) {
  return Math.round(v / 0.4) * 0.4;
}

type Point = { timestamp: string; probability: number; risk_level: string };

function buildPath(points: Point[], width: number, height: number): string {
  if (points.length < 2) return '';
  const probs = points.map((p) => p.probability);
  const minP = Math.min(...probs);
  const maxP = Math.max(...probs);
  const range = maxP - minP || 0.01;

  const pad = 4;
  return points
    .map((p, i) => {
      const x = pad + (i / (points.length - 1)) * (width - pad * 2);
      const y = pad + (1 - (p.probability - minP) / range) * (height - pad * 2);
      return `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join('');
}

function toPoint(r: TimelinePoint): Point {
  return {
    timestamp:   r.timestamp,
    probability: r.probability,
    risk_level:  r.risk_level ?? 'low',
  };
}

function TrendIcon({ points, color }: { points: Point[]; color: string }) {
  if (points.length < 3) return null;
  const recent = points.slice(-4);
  const delta  = recent[recent.length - 1].probability - recent[0].probability;
  if (Math.abs(delta) < 0.03) return <Minus size={10} style={{ color }} />;
  return delta > 0
    ? <TrendingUp  size={10} style={{ color }} />
    : <TrendingDown size={10} style={{ color }} />;
}

function formatAge(ts: string): string {
  const ms = Date.now() - new Date(ts).getTime();
  const m = Math.round(ms / 60000);
  if (m < 60) return `${m}m`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

export const PredictionSparkline = memo(function PredictionSparkline({
  prediction,
  riskColor,
}: PredictionSparklineProps) {
  const gridLat = gridRound(prediction.lat);
  const gridLon = gridRound(prediction.lon);

  // Embedded history from server (per-scan snapshots, up to 20 entries)
  const embeddedPoints: Point[] = useMemo(() => {
    const h = prediction.probability_history;
    if (!h || h.length < 2) return [];
    return h
      .filter((e) => e.probability != null)
      .map((e) => ({
        timestamp:   e.timestamp,
        probability: e.probability as number,
        risk_level:  e.risk_level ?? 'low',
      }));
  }, [prediction.probability_history]);

  // DB timeline fallback — only fetch if no embedded history
  const { data: dbData } = useQuery({
    queryKey:  ['predictionTimeline', gridLat, gridLon],
    queryFn:   () => api.predictionTimeline(gridLat, gridLon, 24),
    staleTime: 5 * 60 * 1000,
    retry:     false,
    enabled:   embeddedPoints.length < 2,
  });

  const points: Point[] = useMemo(() => {
    if (embeddedPoints.length >= 2) return embeddedPoints;
    return (dbData?.points ?? []).filter((p) => p.probability != null).map(toPoint);
  }, [embeddedPoints, dbData]);

  if (points.length < 2) return null;

  const W = 200;
  const H = 36;
  const path = buildPath(points, W, H);

  // Compute Y for the last dot
  const probs = points.map((p) => p.probability);
  const minP  = Math.min(...probs);
  const maxP  = Math.max(...probs);
  const range = maxP - minP || 0.01;
  const lastP = points[points.length - 1].probability;
  const lastX = (W - 4).toFixed(1);
  const lastY = (4 + (1 - (lastP - minP) / range) * (H - 8)).toFixed(1);

  // Check if risk level changed across the history
  const riskLevels = [...new Set(points.map((p) => p.risk_level))];
  const hadRiskChange = riskLevels.length > 1;
  const firstTs = points[0].timestamp;
  const spanLabel = formatAge(firstTs);

  // Compute trend delta for label
  const firstP = points[0].probability;
  const deltaP = Math.round((lastP - firstP) * 100);

  return (
    <div className="mb-2">
      {/* Header row */}
      <div className="flex items-center justify-between mb-1">
        <span className="text-[9px] uppercase tracking-widest text-base-content/30 font-semibold">
          Trend · {spanLabel}
        </span>
        <div className="flex items-center gap-1">
          {hadRiskChange && (
            <span className="text-[9px] text-base-content/40">
              {riskLevels.map((rl, i) => (
                <span key={rl}>
                  {i > 0 && <span className="text-base-content/20 mx-0.5">→</span>}
                  <span style={{ color: RISK_COLORS[rl] ?? riskColor }}>
                    {rl.charAt(0).toUpperCase() + rl.slice(1)}
                  </span>
                </span>
              ))}
            </span>
          )}
          {Math.abs(deltaP) >= 3 && (
            <span
              className="text-[9px] font-mono font-semibold"
              style={{ color: deltaP > 0 ? '#ef4444' : '#22c55e' }}
            >
              {deltaP > 0 ? '+' : ''}{deltaP}%
            </span>
          )}
          <TrendIcon points={points} color={riskColor} />
        </div>
      </div>

      {/* Sparkline */}
      <div className="overflow-hidden rounded" style={{ height: H }}>
        <svg
          viewBox={`0 0 ${W} ${H}`}
          preserveAspectRatio="none"
          width="100%"
          height={H}
          aria-hidden="true"
        >
          {/* Faint fill */}
          <path
            d={`${path}L${lastX},${H - 4}L4,${H - 4}Z`}
            fill={riskColor}
            fillOpacity={0.07}
          />
          {/* Coloured line segments — one per risk level transition */}
          {points.slice(1).map((p, i) => {
            const prev = points[i];
            const segColor = RISK_COLORS[p.risk_level] ?? riskColor;
            const x1 = (4 + (i       / (points.length - 1)) * (W - 8)).toFixed(1);
            const y1 = (4 + (1 - (prev.probability - minP) / range) * (H - 8)).toFixed(1);
            const x2 = (4 + ((i + 1) / (points.length - 1)) * (W - 8)).toFixed(1);
            const y2 = (4 + (1 - (p.probability   - minP) / range) * (H - 8)).toFixed(1);
            return (
              <line
                key={i}
                x1={x1} y1={y1}
                x2={x2} y2={y2}
                stroke={segColor}
                strokeWidth="1.5"
                strokeLinecap="round"
              />
            );
          })}
          {/* Dot at latest point */}
          <circle cx={lastX} cy={lastY} r="2.5" fill={riskColor} />
        </svg>
      </div>

      {/* Probability labels: first → current */}
      <div className="flex justify-between text-[9px] font-mono text-base-content/30 mt-0.5">
        <span>{Math.round(firstP * 100)}%</span>
        <span style={{ color: riskColor }}>{Math.round(lastP * 100)}%</span>
      </div>
    </div>
  );
});
