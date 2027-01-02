import React, { memo } from 'react';
import { CircleMarker, Polygon, Tooltip } from 'react-leaflet';
import type { Prediction, RiskLevel } from '@/api/types';
import { RISK_CONFIG } from '@/utils/riskColors';
import { formatPercent, formatLatLon } from '@/utils/format';
import { usePredictions, useAlerts } from '@/hooks/useQueries';
import { useMapStore } from '@/stores/mapStore';

/** Ray-casting point-in-polygon — polygon is [[lat,lon],...] */
function pointInPolygon(lat: number, lon: number, polygon: [number, number][]): boolean {
  let inside = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const [yi, xi] = polygon[i];
    const [yj, xj] = polygon[j];
    if ((yi > lat) !== (yj > lat) && lon < ((xj - xi) * (lat - yi)) / (yj - yi) + xi) {
      inside = !inside;
    }
  }
  return inside;
}

const RISK_RADIUS: Record<RiskLevel, number> = {
  extreme: 20,
  high: 16,
  moderate: 13,
  low: 10,
  'very-low': 8,
};

interface MarkerProps {
  prediction: Prediction;
  isSelected: boolean;
  overlappingAlerts: import('@/api/types').Alert[];
}

const PredictionMarker = memo(function PredictionMarker({ prediction, isSelected, overlappingAlerts }: MarkerProps) {
  const selectPrediction = useMapStore((s) => s.selectPrediction);
  const selectAlert      = useMapStore((s) => s.selectAlert);
  const setCenter        = useMapStore((s) => s.setCenter);
  const riskCfg = RISK_CONFIG[prediction.risk_level];
  const radius = RISK_RADIUS[prediction.risk_level];
  const isPulsing = prediction.risk_level === 'extreme' || prediction.risk_level === 'high';
  const isCluster = (prediction.cluster_size ?? 1) > 1;

  const locationLabel =
    prediction.nearest_city && prediction.state
      ? `${prediction.nearest_city}, ${prediction.state}`
      : formatLatLon(prediction.lat, prediction.lon);

  const handleClick = (e: { originalEvent: Event }) => {
    // Stop propagation so the underlying alert polygon click doesn't also fire.
    e.originalEvent.stopPropagation();
    setCenter([prediction.lat, prediction.lon], 9);
    selectPrediction(prediction);
    // Pre-load the first overlapping alert into the store so PredictionModal can show it.
    selectAlert(overlappingAlerts[0] ?? null);
  };

  return (
    <>
      {/* Cluster area polygon */}
      {prediction.polygon && prediction.polygon.length >= 3 && (
        <Polygon
          positions={prediction.polygon as [number, number][]}
          pathOptions={{
            fillColor: riskCfg.bg,
            fillOpacity: isSelected ? 0.18 : 0.10,
            color: riskCfg.bg,
            weight: isSelected ? 2 : 1.5,
            opacity: isSelected ? 0.7 : 0.45,
            dashArray: isCluster ? undefined : '4 4',
          }}
          eventHandlers={{ click: handleClick as never }}
        />
      )}

      {/* Centre marker */}
      <CircleMarker
        center={[prediction.lat, prediction.lon]}
        radius={isSelected ? radius + 4 : radius}
        pathOptions={{
          fillColor: riskCfg.bg,
          fillOpacity: isPulsing ? 0.85 : 0.75,
          color: isSelected ? '#ffffff' : riskCfg.border,
          weight: isSelected ? 3 : 2,
          opacity: 0.95,
        }}
        eventHandlers={{ click: handleClick as never }}
      >
        <Tooltip direction="top" offset={[0, -8]}>
          <div className="min-w-[140px]">
            <div className="font-bold text-xs mb-0.5" style={{ color: riskCfg.bg }}>
              {(prediction.risk_level.charAt(0).toUpperCase() + prediction.risk_level.slice(1).replace('-', ' ')).toUpperCase()}
              {isCluster && (
                <span className="ml-1 text-text-muted font-normal">
                  ({prediction.cluster_size} areas)
                </span>
              )}
            </div>
            <div className="text-sm font-bold text-text-DEFAULT">
              {formatPercent(prediction.tornado_probability, 1)}
            </div>
            <div className="text-xs text-text-secondary mt-0.5">{locationLabel}</div>
          </div>
        </Tooltip>
      </CircleMarker>
    </>
  );
});

export function PredictionMarkers() {
  const { data: predData } = usePredictions();
  const { data: alertData } = useAlerts();
  const selectedPrediction = useMapStore((s) => s.selectedPrediction);

  const predictions = (predData?.predictions ?? []).filter((p) => p.is_ml_prediction);
  const alerts = alertData?.alerts ?? [];
  const alertsWithPolygons = alerts.filter((a) => a.polygon && a.polygon.length >= 3);

  return (
    <>
      {predictions.map((prediction) => {
        const overlapping = alertsWithPolygons.filter((a) =>
          pointInPolygon(prediction.lat, prediction.lon, a.polygon as [number, number][])
        );
        return (
          <PredictionMarker
            key={prediction.id}
            prediction={prediction}
            isSelected={selectedPrediction?.id === prediction.id}
            overlappingAlerts={overlapping}
          />
        );
      })}
    </>
  );
}
