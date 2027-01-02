import React, { useState } from 'react';
import { Wind, ChevronDown, ChevronUp, Radar } from 'lucide-react';
import { usePredictions } from '@/hooks/useQueries';
import { useMapStore } from '@/stores/mapStore';
import { PredictionCard } from './PredictionCard';
import { SkeletonCard } from '@/components/ui/Skeleton';
import { Badge } from '@/components/ui/Badge';
import { RISK_CONFIG } from '@/utils/riskColors';
import type { Prediction } from '@/api/types';

const GROUP_THRESHOLD = 3; // collapse when a state has this many or more predictions

function extractState(location: string): string {
  if (!location) return 'Unknown';
  const parts = location.split(',');
  const last = parts[parts.length - 1].trim();
  // State abbreviations are 2 uppercase letters
  return /^[A-Z]{2}$/.test(last) ? last : last.length <= 4 ? last : 'Unknown';
}

interface StateGroupProps {
  state: string;
  predictions: Prediction[];
  selectedId: string | undefined;
}

function StateGroup({ state, predictions, selectedId }: StateGroupProps) {
  const [expanded, setExpanded] = useState(false);

  // Top prediction by probability
  const top = predictions.reduce((a, b) =>
    (b.tornado_probability ?? 0) > (a.tornado_probability ?? 0) ? b : a
  );
  const riskCfg = RISK_CONFIG[top.risk_level];
  const hasSelected = predictions.some((p) => p.id === selectedId);

  return (
    <div className="flex flex-col gap-1.5">
      {/* Group header */}
      <button
        className="w-full text-left bg-base-200 border border-base-300 rounded-xl px-3.5 py-2.5 flex items-center gap-2 hover:border-base-content/20 transition-colors"
        onClick={() => setExpanded((v) => !v)}
      >
        <div
          className="w-1 self-stretch rounded-full flex-shrink-0"
          style={{ backgroundColor: riskCfg.bg }}
        />
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-1.5 flex-wrap">
            <span className="text-xs font-semibold text-base-content">{state}</span>
            <Badge risk={top.risk_level} size="sm">{riskCfg.label}</Badge>
            <span className="badge badge-sm badge-neutral">{predictions.length} areas</span>
            {hasSelected && (
              <span className="badge badge-sm badge-primary badge-outline">selected</span>
            )}
          </div>
          <div className="text-[10px] text-base-content/40 mt-0.5">
            Highest: {Math.round((top.tornado_probability ?? 0) * 100)}% · {expanded ? 'collapse' : `show ${predictions.length} predictions`}
          </div>
        </div>
        {expanded
          ? <ChevronUp size={14} className="text-base-content/40 flex-shrink-0" />
          : <ChevronDown size={14} className="text-base-content/40 flex-shrink-0" />
        }
      </button>

      {/* Expanded cards */}
      {expanded && (
        <div className="flex flex-col gap-1.5 pl-2 border-l-2 border-base-300 ml-1">
          {predictions.map((p) => (
            <PredictionCard key={p.id} prediction={p} isSelected={selectedId === p.id} />
          ))}
        </div>
      )}
    </div>
  );
}

export function PredictionList() {
  const { data, isLoading, isError } = usePredictions();
  const selectedPrediction = useMapStore((s) => s.selectedPrediction);

  if (isLoading) {
    return (
      <div className="flex flex-col gap-2 p-3">
        <SkeletonCard />
        <SkeletonCard />
        <SkeletonCard />
      </div>
    );
  }

  if (isError) {
    return (
      <div className="flex flex-col items-center justify-center h-32 gap-2 px-4 text-center">
        <Wind size={32} className="text-base-content/40" />
        <p className="text-sm text-base-content/70">Failed to load predictions</p>
        <p className="text-xs text-base-content/40">Check your connection and try again</p>
      </div>
    );
  }

  const predictions = (data?.predictions ?? []).filter((p) => p.is_ml_prediction);

  if (predictions.length === 0) {
    // Actively scanning — show a spinner instead of the empty state
    if (data?.scan_complete === false) {
      return (
        <div className="flex flex-col items-center justify-center h-48 gap-4 px-4 text-center">
          <div className="relative w-14 h-14">
            {/* Spinning ring */}
            <svg className="absolute inset-0 w-full h-full animate-spin" viewBox="0 0 56 56" fill="none">
              <circle cx="28" cy="28" r="24" stroke="currentColor" strokeWidth="3"
                className="text-base-300" />
              <path d="M28 4 A24 24 0 0 1 52 28" stroke="currentColor" strokeWidth="3"
                strokeLinecap="round" className="text-primary" />
            </svg>
            {/* Static radar icon in center */}
            <div className="absolute inset-0 flex items-center justify-center">
              <Radar size={20} className="text-primary/70" />
            </div>
          </div>
          <div>
            <p className="text-sm font-medium text-base-content/70">Scanning for Severe Weather</p>
            <p className="text-xs text-base-content/40 mt-1">
              Analyzing radar and atmospheric conditions&hellip;
            </p>
          </div>
        </div>
      );
    }

    return (
      <div className="flex flex-col items-center justify-center h-48 gap-3 px-4 text-center">
        <div className="w-12 h-12 rounded-full bg-base-200 border border-base-300 flex items-center justify-center">
          <Wind size={24} className="text-base-content/40" />
        </div>
        <div>
          <p className="text-sm font-medium text-base-content/70">No Active Predictions</p>
          <p className="text-xs text-base-content/40 mt-1">
            Conditions are calm. Predictions will appear when severe weather is detected.
          </p>
        </div>
      </div>
    );
  }

  // Group by state
  const groups = new Map<string, Prediction[]>();
  for (const p of predictions) {
    const state = extractState(p.location ?? '');
    const existing = groups.get(state) ?? [];
    groups.set(state, [...existing, p]);
  }

  // Sort groups: highest max-probability group first
  const sortedGroups = [...groups.entries()].sort(([, a], [, b]) => {
    const maxA = Math.max(...a.map((p) => p.tornado_probability ?? 0));
    const maxB = Math.max(...b.map((p) => p.tornado_probability ?? 0));
    return maxB - maxA;
  });

  return (
    <div className="flex flex-col gap-2 p-3">
      {data?.scan_complete === false && (
        <div className="flex items-center justify-center gap-1.5 py-1">
          <span className="w-1.5 h-1.5 rounded-full bg-primary animate-pulse" />
          <span className="text-[10px] text-primary">Updating scan&hellip;</span>
        </div>
      )}
      {sortedGroups.map(([state, preds]) =>
        preds.length < GROUP_THRESHOLD ? (
          preds.map((p) => (
            <PredictionCard
              key={p.id}
              prediction={p}
              isSelected={selectedPrediction?.id === p.id}
            />
          ))
        ) : (
          <StateGroup
            key={state}
            state={state}
            predictions={preds}
            selectedId={selectedPrediction?.id}
          />
        )
      )}
    </div>
  );
}
