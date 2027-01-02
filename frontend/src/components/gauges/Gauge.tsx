import React, { useEffect, useState } from 'react';
import { clsx } from 'clsx';

interface GaugeProps {
  label: string;
  value: number;
  min?: number;
  max: number;
  unit: string;
  decimals?: number;
}

function getGaugeColor(fillPct: number): string {
  if (fillPct >= 0.85) return '#ef4444'; // red
  if (fillPct >= 0.65) return '#f97316'; // orange
  if (fillPct >= 0.4) return '#eab308';  // yellow
  return '#22c55e'; // green
}

export function Gauge({ label, value, min = 0, max, unit, decimals = 0 }: GaugeProps) {
  const [animatedPct, setAnimatedPct] = useState(0);
  const fillPct = Math.min(1, Math.max(0, (value - min) / (max - min)));

  useEffect(() => {
    const timer = setTimeout(() => setAnimatedPct(fillPct), 50);
    return () => clearTimeout(timer);
  }, [fillPct]);

  const color = getGaugeColor(fillPct);
  const displayValue = isNaN(value) ? '--' : value.toFixed(decimals);

  return (
    <div className="flex flex-col items-center gap-1">
      {/* Bar */}
      <div className="w-8 h-20 bg-base-100 rounded-full overflow-hidden border border-base-300 relative">
        <div
          className="absolute bottom-0 left-0 right-0 rounded-full transition-all duration-1000 ease-out"
          style={{
            height: `${animatedPct * 100}%`,
            backgroundColor: color,
            boxShadow: `0 0 8px ${color}80`,
          }}
        />
        {/* Tick marks */}
        <div className="absolute inset-0 flex flex-col justify-between py-1 pointer-events-none">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="w-2 h-px bg-base-300 mx-auto opacity-50" />
          ))}
        </div>
      </div>

      {/* Value */}
      <div
        className="text-xs font-bold leading-tight font-mono"
        style={{ color }}
      >
        {displayValue}
      </div>

      {/* Label */}
      <div className="text-[10px] text-base-content/40 text-center leading-tight max-w-[60px]">
        {label}
      </div>

      {/* Unit */}
      <div className="text-[9px] text-base-content/40 opacity-70">{unit}</div>
    </div>
  );
}
