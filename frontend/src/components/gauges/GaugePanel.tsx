import React from 'react';
import { ChevronDown, ChevronUp, MapPin } from 'lucide-react';
import { Gauge } from './Gauge';
import { useUIStore } from '@/stores/uiStore';

export interface GaugeData {
  cape: number;
  helicity: number;
  srh_01km?: number;
  wind_shear: number;
  stp: number;
  scp: number;
  lapse_rate: number;
  source?: string;
}

interface GaugePanelProps {
  data: GaugeData | null;
}

const BASE_GAUGE_DEFS = [
  { key: 'cape'       as const, label: 'CAPE',        unit: 'J/kg',   min: 0, max: 4000, decimals: 0 },
  { key: 'helicity'   as const, label: 'SRH 0-3km',   unit: 'm²/s²',  min: 0, max: 500,  decimals: 0 },
  { key: 'srh_01km'  as const, label: 'SRH 0-1km',   unit: 'm²/s²',  min: 0, max: 300,  decimals: 0 },
  { key: 'wind_shear' as const, label: 'Bulk Shear',  unit: 'kt',     min: 0, max: 60,   decimals: 0 },
  { key: 'stp'        as const, label: 'STP',         unit: '',       min: 0, max: 10,   decimals: 1 },
  { key: 'scp'        as const, label: 'SCP',         unit: '',       min: 0, max: 10,   decimals: 1 },
  { key: 'lapse_rate' as const, label: 'Lapse Rate',  unit: '°C/km',  min: 0, max: 12,   decimals: 1 },
];

export function GaugePanel({ data }: GaugePanelProps) {
  const gaugeOpen  = useUIStore((s) => s.gaugeOpen);
  const toggleGauge = useUIStore((s) => s.toggleGauge);

  return (
    <div className="border-t border-base-300 bg-base-200 flex-shrink-0">

      {/* Toggle header */}
      <button
        onClick={toggleGauge}
        className="w-full flex items-center justify-between px-4 py-2.5 text-xs font-medium text-base-content/50 hover:text-base-content hover:bg-neutral/60 transition-colors"
      >
        <div className="flex items-center gap-2">
          <span className="font-bold text-base-content/80 uppercase tracking-widest text-[10px]">Ingredients</span>
          {data?.source && (
            <span className="flex items-center gap-1 text-base-content/40 text-[10px]">
              <MapPin size={10} />
              {data.source}
            </span>
          )}
        </div>
        {gaugeOpen ? <ChevronDown size={14} /> : <ChevronUp size={14} />}
      </button>

      {/* Gauges */}
      {gaugeOpen && (
        <div className="px-3 pb-3">
          {data ? (
            <div className="grid grid-cols-3 sm:grid-cols-4 lg:grid-cols-7 gap-1">
              {BASE_GAUGE_DEFS
                // Hide SRH 0-1km gauge when no data is available for that field
                .filter((def) => def.key !== 'srh_01km' || (data.srh_01km != null && data.srh_01km > 0))
                .map((def) => (
                <Gauge
                  key={def.key}
                  label={def.label}
                  value={data[def.key] ?? 0}
                  min={def.min}
                  max={def.max}
                  unit={def.unit}
                  decimals={def.decimals}
                />
              ))}
            </div>
          ) : (
            <div className="flex flex-col justify-center items-center h-24 gap-2 text-base-content/30">
              <MapPin size={16} />
              <span className="text-[11px]">Click the map or a prediction to load ingredients</span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
