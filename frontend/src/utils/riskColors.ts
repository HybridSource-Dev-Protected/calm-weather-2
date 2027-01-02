import type { RiskLevel } from '@/api/types';

interface RiskConfig {
  bg: string;
  text: string;
  border: string;
  dot: string;
  label: string;
  glow: string;
}

export const RISK_CONFIG: Record<RiskLevel, RiskConfig> = {
  extreme: {
    bg: '#7f1d1d',
    text: '#ffffff',
    border: '#991b1b',
    dot: '#ef4444',
    label: 'Extreme',
    glow: 'rgba(127, 29, 29, 0.6)',
  },
  high: {
    bg: '#dc2626',
    text: '#ffffff',
    border: '#b91c1c',
    dot: '#f87171',
    label: 'High',
    glow: 'rgba(220, 38, 38, 0.5)',
  },
  moderate: {
    bg: '#f97316',
    text: '#ffffff',
    border: '#ea580c',
    dot: '#fb923c',
    label: 'Moderate',
    glow: 'rgba(249, 115, 22, 0.4)',
  },
  low: {
    bg: '#eab308',
    text: '#111111',
    border: '#ca8a04',
    dot: '#fbbf24',
    label: 'Low',
    glow: 'rgba(234, 179, 8, 0.3)',
  },
  'very-low': {
    bg: '#166534',
    text: '#ffffff',
    border: '#15803d',
    dot: '#4ade80',
    label: 'Very Low',
    glow: 'rgba(22, 101, 52, 0.3)',
  },
};

export function riskColor(level: RiskLevel): RiskConfig {
  return RISK_CONFIG[level] ?? RISK_CONFIG['very-low'];
}

export const SPC_COLORS: Record<string, { fill: string; stroke: string; label: string }> = {
  HIGH: { fill: 'rgba(255, 0, 0, 0.3)', stroke: '#ff0000', label: 'High' },
  MDT: { fill: 'rgba(255, 0, 0, 0.2)', stroke: '#ff4400', label: 'Moderate' },
  ENH: { fill: 'rgba(255, 128, 0, 0.2)', stroke: '#ff8000', label: 'Enhanced' },
  SLGT: { fill: 'rgba(255, 255, 0, 0.15)', stroke: '#ffff00', label: 'Slight' },
  MRGL: { fill: 'rgba(0, 200, 0, 0.15)', stroke: '#00c800', label: 'Marginal' },
  TSTM: { fill: 'rgba(192, 192, 192, 0.1)', stroke: '#c0c0c0', label: 'General Thunder' },
};
