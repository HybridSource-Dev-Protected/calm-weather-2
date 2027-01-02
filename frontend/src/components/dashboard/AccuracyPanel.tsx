import React from 'react';
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  Cell,
} from 'recharts';
import { TrendingUp, TrendingDown, Minus } from 'lucide-react';
import { useAccuracy } from '@/hooks/useQueries';
import { Badge } from '@/components/ui/Badge';
import { Skeleton } from '@/components/ui/Skeleton';
import { formatPercent, formatTimestamp, formatMiles } from '@/utils/format';
import type { RiskLevel } from '@/api/types';

interface MetricCardProps {
  label: string;
  value: number | undefined;
  description: string;
  higherIsBetter?: boolean;
  format?: (v: number) => string;
}

function MetricCard({ label, value, description, higherIsBetter = true, format = (v) => formatPercent(v, 1) }: MetricCardProps) {
  const display = value !== undefined ? format(value) : '--';
  const isGood = value !== undefined ? (higherIsBetter ? value > 0.6 : value < 0.3) : null;
  return (
    <div className="stat bg-base-200 border border-base-300 rounded-xl p-4">
      <div className="stat-title text-[10px] uppercase tracking-wider">{label}</div>
      <div className={`stat-value text-2xl ${isGood === true ? 'text-success' : isGood === false ? 'text-error' : 'text-base-content'}`}>
        {display}
      </div>
      <div className="stat-desc text-[10px] leading-tight">{description}</div>
    </div>
  );
}

interface AccuracyPanelProps {
  days: number;
}

export function AccuracyPanel({ days }: AccuracyPanelProps) {
  const { data, isLoading } = useAccuracy(days);

  if (isLoading) {
    return (
      <div className="p-4 space-y-4">
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          {[0, 1, 2, 3].map((i) => (
            <Skeleton key={i} variant="rect" height={100} />
          ))}
        </div>
        <Skeleton variant="rect" height={200} />
      </div>
    );
  }

  if (!data) {
    return (
      <div className="flex items-center justify-center h-40 text-base-content/40 text-sm">
        No accuracy data available
      </div>
    );
  }

  const overall = data.overall ?? {};
  const calibrationData = (data.calibration ?? []).map((c) => ({
    bin: c.prob_range,
    predicted: c.predicted_count,
    actual: c.actual_rate ?? 0,
  }));

  const riskRows = [
    { key: 'moderate', label: 'Moderate' },
    { key: 'high', label: 'High' },
    { key: 'extreme', label: 'Extreme' },
  ];

  return (
    <div className="p-4 space-y-5 overflow-y-auto h-full">
      {/* Metric cards */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        <MetricCard
          label="POD"
          value={overall.pod ?? undefined}
          description="Probability of Detection"
          higherIsBetter={true}
        />
        <MetricCard
          label="FAR"
          value={overall.far ?? undefined}
          description="False Alarm Ratio"
          higherIsBetter={false}
        />
        <MetricCard
          label="CSI"
          value={overall.csi ?? undefined}
          description="Critical Success Index"
          higherIsBetter={true}
        />
        <MetricCard
          label="Hits"
          value={overall.total_hits !== undefined ? overall.total_hits / Math.max(1, (overall.total_hits + overall.total_false_alarms + overall.false_negatives)) : undefined}
          description={`${overall.total_hits ?? 0} hits / ${overall.total_false_alarms ?? 0} FA (${overall.event_false_alarms ?? '?'} events)`}
          higherIsBetter={true}
        />
      </div>

      {/* Risk tier table */}
      {data.by_risk && (
        <div>
          <h3 className="text-sm font-semibold text-base-content mb-3">By Risk Tier</h3>
          <div className="overflow-x-auto">
            <table className="table table-sm w-full">
              <thead>
                <tr className="border-b border-base-300">
                  <th className="text-left py-2 pr-4 text-base-content/40 font-medium">Risk</th>
                  <th className="text-right py-2 px-3 text-base-content/40 font-medium">POD</th>
                  <th className="text-right py-2 px-3 text-base-content/40 font-medium">FAR</th>
                  <th className="text-right py-2 px-3 text-base-content/40 font-medium">CSI</th>
                  <th className="text-right py-2 px-3 text-base-content/40 font-medium">Hits</th>
                  <th className="text-right py-2 pl-3 text-base-content/40 font-medium">FA</th>
                </tr>
              </thead>
              <tbody>
                {riskRows.map(({ key, label }) => {
                  const tier = data.by_risk?.[key];
                  return (
                    <tr key={key} className="border-b border-base-300/50">
                      <td className="py-2 pr-4">
                        <Badge risk={key as RiskLevel} size="sm">{label}</Badge>
                      </td>
                      <td className="text-right py-2 px-3 text-base-content/70">
                        {tier?.pod != null ? formatPercent(tier.pod, 0) : '--'}
                      </td>
                      <td className="text-right py-2 px-3 text-base-content/70">
                        {tier?.far != null ? formatPercent(tier.far, 0) : '--'}
                      </td>
                      <td className="text-right py-2 px-3 text-base-content/70">
                        {tier?.csi != null ? formatPercent(tier.csi, 0) : '--'}
                      </td>
                      <td className="text-right py-2 px-3 text-base-content/70">
                        {tier?.hits ?? '--'}
                      </td>
                      <td className="text-right py-2 pl-3 text-base-content/70">
                        {tier?.false_alarms ?? '--'}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Calibration chart */}
      {calibrationData.length > 0 && (
        <div>
          <h3 className="text-sm font-semibold text-base-content mb-3">Probability Calibration</h3>
          <div className="h-48">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={calibrationData} margin={{ left: 0, right: 12, top: 4, bottom: 4 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#263347" vertical={false} />
                <XAxis
                  dataKey="bin"
                  tick={{ fill: '#6b7280', fontSize: 10 }}
                  axisLine={{ stroke: '#263347' }}
                  tickLine={false}
                />
                <YAxis
                  tick={{ fill: '#6b7280', fontSize: 10 }}
                  axisLine={false}
                  tickLine={false}
                  tickFormatter={(v) => `${(v * 100).toFixed(0)}%`}
                />
                <Tooltip
                  contentStyle={{
                    backgroundColor: '#131927',
                    border: '1px solid #1e2a3a',
                    borderRadius: 8,
                    color: '#f3f4f6',
                    fontSize: 12,
                  }}
                  formatter={(value: number, name: string) => [
                    formatPercent(value, 1),
                    name === 'predicted' ? 'Predicted' : 'Actual',
                  ]}
                />
                <Bar dataKey="predicted" fill="#3b82f6" radius={[4, 4, 0, 0]} opacity={0.8} name="predicted" />
                <Bar dataKey="actual" fill="#22c55e" radius={[4, 4, 0, 0]} opacity={0.8} name="actual" />
              </BarChart>
            </ResponsiveContainer>
          </div>
          <div className="flex gap-6 justify-center mt-2 text-[10px] text-base-content/40">
            <span className="flex items-center gap-1.5">
              <span className="w-3 h-2 rounded-sm bg-primary inline-block" />
              Predicted
            </span>
            <span className="flex items-center gap-1.5">
              <span className="w-3 h-2 rounded-sm bg-green-500 inline-block" />
              Actual
            </span>
          </div>
        </div>
      )}

      {/* Recent validations */}
      {data.recent_validations && data.recent_validations.length > 0 && (
        <div>
          <h3 className="text-sm font-semibold text-base-content mb-3">Recent Validations</h3>
          <div className="overflow-x-auto">
            <table className="table table-sm w-full">
              <thead>
                <tr className="border-b border-base-300">
                  <th className="text-left py-2 pr-3 text-base-content/40 font-medium">Time</th>
                  <th className="text-left py-2 pr-3 text-base-content/40 font-medium">Location</th>
                  <th className="text-left py-2 pr-3 text-base-content/40 font-medium">Risk</th>
                  <th className="text-right py-2 pr-3 text-base-content/40 font-medium">Prob</th>
                  <th className="text-left py-2 pr-3 text-base-content/40 font-medium">Outcome</th>
                  <th className="text-left py-2 pr-3 text-base-content/40 font-medium">EF</th>
                  <th className="text-right py-2 text-base-content/40 font-medium">mi</th>
                </tr>
              </thead>
              <tbody>
                {data.recent_validations.slice(0, 10).map((v, i) => (
                  <tr key={i} className="border-b border-base-300/50">
                    <td className="py-1.5 pr-3 text-base-content/40 whitespace-nowrap">
                      {formatTimestamp(v.prediction_time ?? v.timestamp ?? '')}
                    </td>
                    <td className="py-1.5 pr-3 text-base-content/70 truncate max-w-[120px]">
                      {v.location ?? (v.lat != null ? `${v.lat.toFixed(1)}, ${v.lon.toFixed(1)}` : '—')}
                    </td>
                    <td className="py-1.5 pr-3">
                      <Badge risk={v.risk_level} size="sm">
                        {v.risk_level}
                      </Badge>
                    </td>
                    <td className="py-1.5 pr-3 text-right text-base-content/70">
                      {v.probability != null ? formatPercent(v.probability, 0) : '—'}
                    </td>
                    <td className="py-1.5 pr-3">
                      <span
                        className={`text-[10px] font-medium ${
                          v.outcome === 'hit' ? 'text-success' : v.outcome === 'false_alarm' ? 'text-error' : 'text-base-content/40'
                        }`}
                      >
                        {v.outcome === 'hit' ? 'HIT' : v.outcome === 'false_alarm' ? 'FALSE ALARM' : 'NO EVENT'}
                      </span>
                    </td>
                    <td className="py-1.5 pr-3 text-base-content/70">{v.ef_rating ?? '--'}</td>
                    <td className="py-1.5 text-right text-base-content/70">
                      {v.distance_km != null ? formatMiles(v.distance_km as number) : '--'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
