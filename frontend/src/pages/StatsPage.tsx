import React, { useState } from 'react';
import {
  BarChart2, TrendingUp, TrendingDown, Minus,
  CheckCircle, XCircle, AlertTriangle,
} from 'lucide-react';
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer,
} from 'recharts';
import { PageLayout } from '@/components/layout/PageLayout';
import { useAccuracy, useHistory, useSpcReports, useNwsWarnings, useLeadTimes } from '@/hooks/useQueries';
import { formatPercent, formatTimestamp, formatMiles } from '@/utils/format';
import type { RiskLevel, RiskMetrics, SpcReport, NwsWarning } from '@/api/types';

const RISK_COLORS: Record<string, string> = {
  extreme: '#7f1d1d',
  high: '#dc2626',
  moderate: '#f97316',
  low: '#eab308',
  'very-low': '#166534',
};

function MetricCard({
  value, label, sub, trend,
}: { value: string; label: string; sub?: string; trend?: 'up' | 'down' | 'neutral' }) {
  const TrendIcon = trend === 'up' ? TrendingUp : trend === 'down' ? TrendingDown : Minus;
  const trendColor = trend === 'up' ? 'text-success' : trend === 'down' ? 'text-error' : 'text-base-content/40';
  return (
    <div className="card bg-base-200 border border-base-300 rounded-xl p-5">
      <div className="flex items-start justify-between mb-1">
        <div className="text-2xl font-bold text-base-content">{value}</div>
        <TrendIcon size={16} className={trendColor} />
      </div>
      <div className="text-sm font-medium text-base-content/70">{label}</div>
      {sub && <div className="text-xs text-base-content/40 mt-0.5">{sub}</div>}
    </div>
  );
}

function OutcomeBadge({ outcome }: { outcome?: string | null }) {
  if (!outcome || outcome === 'pending') {
    return <span className="text-base-content/40 text-xs italic">pending</span>;
  }
  const cfg: Record<string, { label: string; badgeClass: string; Icon: typeof CheckCircle }> = {
    hit:         { label: 'Verified',    badgeClass: 'badge badge-sm badge-success',  Icon: CheckCircle   },
    false_alarm: { label: 'False Alarm', badgeClass: 'badge badge-sm badge-error',    Icon: XCircle       },
    no_event:    { label: 'No Event',    badgeClass: 'badge badge-sm badge-ghost',    Icon: Minus         },
    spc_fn:      { label: 'Missed',      badgeClass: 'badge badge-sm badge-warning',  Icon: AlertTriangle },
  };
  const c = cfg[outcome] ?? cfg.no_event;
  const { Icon } = c;
  return (
    <span className={`inline-flex items-center gap-1 ${c.badgeClass}`}>
      <Icon size={10} />
      {c.label}
    </span>
  );
}

function AccuracySection({ days }: { days: number }) {
  const { data, isLoading, error } = useAccuracy(days);
  const { data: leadData } = useLeadTimes(days);

  if (isLoading) return <div className="text-center py-16 text-base-content/40">Loading accuracy metrics…</div>;
  if (error || !data) return <div className="text-center py-16 text-error">Failed to load accuracy data. Check that predictions have been validated against SPC reports.</div>;

  const overall = data.overall ?? {};
  const riskRows = Object.entries(data.by_risk ?? {}) as [string, RiskMetrics][];
  const calibration = (data.calibration ?? []).map((c) => ({
    bin: c.prob_range,
    predicted: c.predicted_count,
    actual: c.actual_rate ?? 0,
  }));

  return (
    <div className="space-y-8">
      {/* Overall metrics */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-4">
        <MetricCard
          value={overall.pod != null ? formatPercent(overall.pod, 0) : '—'}
          label="POD"
          sub="Probability of Detection"
          trend={overall.pod != null ? (overall.pod > 0.6 ? 'up' : 'down') : 'neutral'}
        />
        <MetricCard
          value={overall.far != null ? formatPercent(overall.far, 0) : '—'}
          label="FAR"
          sub="False Alarm Ratio"
          trend={overall.far != null ? (overall.far < 0.4 ? 'up' : 'down') : 'neutral'}
        />
        <MetricCard
          value={overall.csi != null ? formatPercent(overall.csi, 0) : '—'}
          label="CSI"
          sub="Critical Success Index"
          trend={overall.csi != null ? (overall.csi > 0.4 ? 'up' : 'down') : 'neutral'}
        />
        <MetricCard
          value={overall.auprc != null ? overall.auprc.toFixed(3) : '—'}
          label="AU-PRC"
          sub="Area Under Precision-Recall"
          trend={overall.auprc != null ? (overall.auprc > 0.3 ? 'up' : 'down') : 'neutral'}
        />
        <MetricCard
          value={String(overall.total_hits ?? '—')}
          label="Verified Hits"
          sub={`${overall.total_false_alarms ?? 0} FA (${overall.event_false_alarms ?? '?'} events)`}
          trend="neutral"
        />
        {(() => {
          let advPct: number | null = null;
          if (leadData && leadData.count > 0) {
            const lateBucket = leadData.buckets.find((b) => b.label.startsWith('Late'));
            const lateCount = lateBucket?.count ?? 0;
            advPct = Math.round(((leadData.count - lateCount) / leadData.count) * 100);
          }
          return (
            <MetricCard
              value={advPct != null ? `${advPct}%` : '—'}
              label="Advance Warning"
              sub="Hits with >0 min lead time"
              trend={advPct != null ? (advPct > 70 ? 'up' : 'down') : 'neutral'}
            />
          );
        })()}
      </div>

      {/* SPC events summary */}
      {data.spc_events && (
        <div className="grid grid-cols-3 gap-4">
          {[
            { v: data.spc_events.total,    label: 'SPC Events (period)' },
            { v: data.spc_events.detected, label: 'Detected by CALM'    },
            { v: data.spc_events.missed,   label: 'Missed by CALM'      },
          ].map(({ v, label }) => (
            <div key={label} className="card bg-base-200 border border-base-300 rounded-xl p-4 text-center">
              <div className="text-xl font-bold text-base-content">{v ?? '—'}</div>
              <div className="text-xs text-base-content/40 mt-1">{label}</div>
            </div>
          ))}
        </div>
      )}

      {/* Calibration chart */}
      {calibration.length > 0 && calibration.some((c) => c.predicted > 0) && (
        <div className="card bg-base-200 border border-base-300 rounded-xl p-6">
          <h3 className="text-sm font-semibold mb-4">Calibration — Prediction Counts by Probability Bin</h3>
          <ResponsiveContainer width="100%" height={200}>
            <BarChart data={calibration} margin={{ top: 0, right: 8, left: -16, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1e2a3a" />
              <XAxis dataKey="bin" tick={{ fill: '#6b7280', fontSize: 11 }} />
              <YAxis tick={{ fill: '#6b7280', fontSize: 11 }} />
              <Tooltip
                contentStyle={{ background: '#131927', border: '1px solid #1e2a3a', borderRadius: 8, fontSize: 12 }}
              />
              <Bar dataKey="predicted" name="Predictions" fill="#3b82f6" radius={[3, 3, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}

      {/* Lead time histogram */}
      {leadData && leadData.count > 0 && (
        <div className="card bg-base-200 border border-base-300 rounded-xl p-6">
          <div className="flex items-center justify-between mb-4 flex-wrap gap-2">
            <h3 className="text-sm font-semibold">Lead Time Distribution — Verified Hits</h3>
            <div className="flex items-center gap-4 text-xs text-base-content/50">
              {leadData.avg_minutes != null && (
                <span>Avg <span className="text-base-content/80 font-medium">{Math.round(leadData.avg_minutes)} min</span></span>
              )}
              {leadData.median_minutes != null && (
                <span>Median <span className="text-base-content/80 font-medium">{Math.round(leadData.median_minutes)} min</span></span>
              )}
              <span>n={leadData.count}</span>
            </div>
          </div>
          <ResponsiveContainer width="100%" height={180}>
            <BarChart data={leadData.buckets} margin={{ top: 0, right: 8, left: -16, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1e2a3a" />
              <XAxis dataKey="label" tick={{ fill: '#6b7280', fontSize: 11 }} />
              <YAxis tick={{ fill: '#6b7280', fontSize: 11 }} allowDecimals={false} />
              <Tooltip
                contentStyle={{ background: '#131927', border: '1px solid #1e2a3a', borderRadius: 8, fontSize: 12 }}
                formatter={(v: number) => [v, 'Events']}
              />
              <Bar dataKey="count" name="Events" fill="#22c55e" radius={[3, 3, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}

      {/* By risk tier */}
      {riskRows.length > 0 && (
        <div className="card bg-base-200 border border-base-300 rounded-xl overflow-hidden">
          <div className="px-6 py-4 border-b border-base-300">
            <h3 className="text-sm font-semibold">Accuracy by Risk Tier</h3>
          </div>
          <div className="overflow-x-auto">
            <table className="table table-sm w-full">
              <thead>
                <tr className="border-b border-base-300">
                  {['Risk', 'POD', 'FAR', 'CSI', 'Hits', 'False Alarms', 'Predicted'].map((h) => (
                    <th key={h} className="px-4 py-3 text-left text-xs text-base-content/40 font-medium">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {riskRows.map(([risk, m]) => (
                  <tr key={risk} className="border-b border-base-300/50 hover:bg-base-300">
                    <td className="px-4 py-3">
                      <span className="px-2 py-0.5 rounded-full text-xs font-semibold text-base-content"
                        style={{ backgroundColor: RISK_COLORS[risk] ?? '#374151' }}>
                        {risk.charAt(0).toUpperCase() + risk.slice(1)}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-base-content/70">{m.pod != null ? formatPercent(m.pod, 0) : '—'}</td>
                    <td className="px-4 py-3 text-base-content/70">{m.far != null ? formatPercent(m.far, 0) : '—'}</td>
                    <td className="px-4 py-3 text-base-content/70">{m.csi != null ? formatPercent(m.csi, 0) : '—'}</td>
                    <td className="px-4 py-3 text-base-content/70">{m.hits}</td>
                    <td className="px-4 py-3 text-base-content/70">{m.false_alarms}</td>
                    <td className="px-4 py-3 text-base-content/70">{m.predicted}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* No data state */}
      {riskRows.length === 0 && calibration.every((c) => c.predicted === 0) && (
        <div className="card bg-base-200 border border-base-300 rounded-xl p-10 text-center">
          <BarChart2 size={32} className="text-base-content/40 mx-auto mb-3" />
          <p className="text-base-content/60 text-sm">No validated predictions yet for this period.</p>
          <p className="text-base-content/40 text-xs mt-1">
            SPC storm reports are matched hourly. Validation data appears the day after predictions are made.
          </p>
        </div>
      )}

      {/* Recent validations */}
      {data.recent_validations && data.recent_validations.length > 0 && (
        <div className="card bg-base-200 border border-base-300 rounded-xl overflow-hidden">
          <div className="px-6 py-4 border-b border-base-300">
            <h3 className="text-sm font-semibold">Recent Validations</h3>
          </div>
          <div className="overflow-x-auto">
            <table className="table table-sm w-full">
              <thead>
                <tr className="border-b border-base-300">
                  {['Time', 'Location', 'Risk', 'Probability', 'Outcome', 'EF', 'Distance'].map((h) => (
                    <th key={h} className="px-4 py-3 text-left text-xs text-base-content/40 font-medium whitespace-nowrap">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.recent_validations.map((v, i) => (
                  <tr key={i} className="border-b border-base-300/50 hover:bg-base-300">
                    <td className="px-4 py-3 text-xs text-base-content/60 whitespace-nowrap">
                      {formatTimestamp(v.prediction_time ?? v.timestamp ?? '')}
                    </td>
                    <td className="px-4 py-3 text-xs text-base-content/60">{v.location ?? (v.lat != null ? `${v.lat.toFixed(2)}, ${v.lon.toFixed(2)}` : '—')}</td>
                    <td className="px-4 py-3">
                      <span className="px-2 py-0.5 rounded-full text-xs font-semibold text-base-content"
                        style={{ backgroundColor: RISK_COLORS[v.risk_level] ?? '#374151' }}>
                        {v.risk_level}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-base-content/70">{v.probability != null ? formatPercent(v.probability, 0) : '—'}</td>
                    <td className="px-4 py-3"><OutcomeBadge outcome={v.outcome ?? v.validation_outcome} /></td>
                    <td className="px-4 py-3 text-xs text-base-content/60">{v.ef_rating ?? '—'}</td>
                    <td className="px-4 py-3 text-xs text-base-content/60">
                      {v.distance_km != null ? formatMiles(v.distance_km as number, 0) : '—'}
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

function HistorySection() {
  const [page, setPage] = useState(1);
  const [riskFilter, setRiskFilter] = useState('');
  const [outcomeFilter, setOutcomeFilter] = useState('');
  const { data, isLoading } = useHistory(page, 25, {
    risk_level: riskFilter || undefined,
    outcome: outcomeFilter || undefined,
  });

  return (
    <div className="space-y-4">
      <div className="flex gap-3 flex-wrap">
        <select
          value={riskFilter}
          onChange={(e) => { setRiskFilter(e.target.value); setPage(1); }}
          className="select select-sm select-bordered bg-base-200 text-base-content"
        >
          <option value="">All risk levels</option>
          {['extreme', 'high', 'moderate', 'low', 'very-low'].map((r) => (
            <option key={r} value={r}>{r.charAt(0).toUpperCase() + r.slice(1)}</option>
          ))}
        </select>
        <select
          value={outcomeFilter}
          onChange={(e) => { setOutcomeFilter(e.target.value); setPage(1); }}
          className="select select-sm select-bordered bg-base-200 text-base-content"
        >
          <option value="">All outcomes</option>
          <option value="hit">Hits</option>
          <option value="false_alarm">False Alarms</option>
          <option value="no_event">No Event</option>
        </select>
      </div>

      {isLoading && <div className="text-center py-12 text-base-content/40">Loading history…</div>}

      {data && (
        <>
          <div className="card bg-base-200 border border-base-300 rounded-xl overflow-hidden">
            <div className="overflow-x-auto">
              <table className="table table-sm w-full">
                <thead>
                  <tr className="border-b border-base-300">
                    {['Time', 'Location', 'Risk', 'Prob %', 'STP', 'CAPE', 'Outcome'].map((h) => (
                      <th key={h} className="px-4 py-3 text-left text-xs text-base-content/40 font-medium whitespace-nowrap">{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {data.predictions.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="px-4 py-10 text-center text-base-content/40 text-sm">No predictions found.</td>
                    </tr>
                  ) : data.predictions.map((p) => (
                    <tr key={p.id} className="border-b border-base-300/50 hover:bg-base-300">
                      <td className="px-4 py-3 text-xs text-base-content/40 whitespace-nowrap">
                        {formatTimestamp(p.prediction_time)}
                      </td>
                      <td className="px-4 py-3 text-xs text-base-content/60 whitespace-nowrap">
                        {p.location ?? (p.lat != null ? `${p.lat.toFixed(2)}°, ${Math.abs(p.lon).toFixed(2)}°` : '—')}
                      </td>
                      <td className="px-4 py-3">
                        <span className="px-2 py-0.5 rounded-full text-xs font-semibold text-base-content"
                          style={{ backgroundColor: RISK_COLORS[p.risk_level] ?? '#374151' }}>
                          {p.risk_level}
                        </span>
                      </td>
                      <td className="px-4 py-3 text-base-content/70">{formatPercent(p.probability, 0)}</td>
                      <td className="px-4 py-3 text-base-content/60">{p.stp?.toFixed(1) ?? '—'}</td>
                      <td className="px-4 py-3 text-base-content/60">{p.cape ?? '—'}</td>
                      <td className="px-4 py-3"><OutcomeBadge outcome={p.validation_outcome} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="flex items-center justify-between text-sm">
            <span className="text-base-content/40">{data.pages} page{data.pages !== 1 ? 's' : ''} total</span>
            <div className="flex gap-2">
              <button
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                disabled={page === 1}
                className="btn btn-sm btn-outline"
              >
                Previous
              </button>
              <span className="px-3 py-1.5 text-base-content/60">Page {page} / {data.pages}</span>
              <button
                onClick={() => setPage((p) => p + 1)}
                disabled={page >= (data.pages ?? 1)}
                className="btn btn-sm btn-outline"
              >
                Next
              </button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

const SPC_STATUS_CFG = {
  caught:    { label: 'CAUGHT',    badgeClass: 'badge badge-sm badge-success' },
  near_miss: { label: 'NEAR MISS', badgeClass: 'badge badge-sm badge-warning' },
  missed:    { label: 'MISSED',    badgeClass: 'badge badge-sm badge-error'   },
} as const;

function EfBadge({ ef }: { ef: string }) {
  if (!ef || ef === 'UNK' || ef === 'Unknown') {
    return <span className="badge badge-sm badge-ghost text-base-content/40">UNK</span>;
  }
  const num = parseInt(ef.replace(/\D/g, ''), 10);
  const cls = num >= 3 ? 'badge-error' : num >= 1 ? 'badge-warning' : 'badge-neutral';
  return <span className={`badge badge-sm font-bold ${cls}`}>{ef}</span>;
}

function SpcStatusBadge({ status }: { status: SpcReport['status'] }) {
  const cfg = SPC_STATUS_CFG[status];
  return (
    <span className={`inline-flex items-center ${cfg.badgeClass}`}>
      {cfg.label}
    </span>
  );
}

function SpcSection({ days }: { days: number }) {
  const [statusFilter, setStatusFilter] = useState('');
  const { data, isLoading, error } = useSpcReports(days);

  if (isLoading) return <div className="text-center py-16 text-base-content/40">Loading SPC reports…</div>;
  if (error || !data) return <div className="text-center py-16 text-error">Failed to load SPC reports.</div>;

  const filtered = statusFilter ? data.reports.filter((r) => r.status === statusFilter) : data.reports;
  const detRate  = data.total ? Math.round((data.caught / data.total) * 100) : null;
  const covRate  = data.total ? Math.round(((data.caught + data.near_miss) / data.total) * 100) : null;

  const summaryCards = [
    { label: 'SPC Tornadoes',      value: data.total,    color: 'text-base-content' },
    { label: 'Caught (≤30 mi)',    value: data.caught,   color: data.caught   > 0 ? 'text-success'  : 'text-base-content/60' },
    { label: 'Near Miss (≤75 mi)', value: data.near_miss, color: data.near_miss > 0 ? 'text-warning' : 'text-base-content/60' },
    { label: 'Missed',             value: data.missed,   color: data.missed   > 0 ? 'text-error'    : 'text-success' },
    { label: 'Detection Rate',     value: detRate != null ? `${detRate}%` : 'N/A', color: detRate != null ? (detRate >= 60 ? 'text-success' : detRate >= 30 ? 'text-warning' : 'text-error') : 'text-base-content/60' },
    { label: 'Coverage Rate',      value: covRate != null ? `${covRate}%` : 'N/A', color: covRate != null ? (covRate >= 75 ? 'text-success' : covRate >= 50 ? 'text-warning' : 'text-error') : 'text-base-content/60' },
  ];

  return (
    <div className="space-y-6">
      {/* Summary stats */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        {summaryCards.map((c) => (
          <div key={c.label} className="bg-base-200 border border-base-300 rounded-xl px-4 py-3">
            <div className="text-xs text-base-content/40 mb-1">{c.label}</div>
            <div className={`text-2xl font-bold ${c.color}`}>{c.value}</div>
          </div>
        ))}
      </div>

      {/* Filter + backfill */}
      <div className="flex gap-3 items-center flex-wrap">
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="select select-sm select-bordered bg-base-200 text-base-content"
        >
          <option value="">All statuses</option>
          <option value="caught">Caught</option>
          <option value="near_miss">Near Miss</option>
          <option value="missed">Missed</option>
        </select>
        <span className="text-sm text-base-content/40">{filtered.length} report{filtered.length !== 1 ? 's' : ''}</span>
        <button
          className="btn btn-xs btn-outline ml-auto"
          onClick={() => fetch('/api/admin/backfill-spc', { method: 'POST' })
            .then((r) => r.json())
            .then((d) => alert(`Backfill complete: ${d.rows_updated ?? 0} rows updated`))
            .catch(() => alert('Backfill failed'))
          }
          title="Re-parse EF/casualties from comment text for stored SPC reports"
        >
          Re-parse EF data
        </button>
      </div>

      {filtered.length === 0 ? (
        <div className="card bg-base-200 border border-base-300 rounded-xl p-10 text-center">
          <AlertTriangle size={28} className="text-base-content/40 mx-auto mb-3" />
          <p className="text-base-content/60 text-sm">No SPC tornado reports found for this period.</p>
          <p className="text-base-content/40 text-xs mt-1">Reports are fetched automatically every 6 hours from NOAA SPC.</p>
        </div>
      ) : (
        <div className="card bg-base-200 border border-base-300 rounded-xl overflow-hidden">
          <div className="overflow-x-auto">
            <table className="table table-sm w-full">
              <thead>
                <tr className="border-b border-base-300">
                  {['Date', 'Time', 'Location', 'EF', 'Path (mi)', 'Width (yd)', 'Fat.', 'Inj.', 'CALM Status', 'Nearest Prediction', 'Comments'].map((h) => (
                    <th key={h} className="px-4 py-3 text-left text-xs text-base-content/40 font-medium whitespace-nowrap">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {filtered.map((r) => (
                  <tr key={r.id} className="border-b border-base-300/50 hover:bg-base-300 align-top">
                    <td className="px-4 py-3 text-xs text-base-content/60 whitespace-nowrap">{r.date}</td>
                    <td className="px-4 py-3 text-xs text-base-content/60 whitespace-nowrap">{r.time || '—'}</td>
                    <td className="px-4 py-3 text-xs text-base-content/60 whitespace-nowrap">{r.county ? `${r.county}, ` : ''}{r.state}</td>
                    <td className="px-4 py-3 whitespace-nowrap"><EfBadge ef={r.ef_rating} /></td>
                    <td className="px-4 py-3 text-xs text-base-content/60">{r.path_length_mi > 0 ? r.path_length_mi : '—'}</td>
                    <td className="px-4 py-3 text-xs text-base-content/60">{r.path_width_yd > 0 ? r.path_width_yd : '—'}</td>
                    <td className={`px-4 py-3 text-xs font-medium ${r.fatalities > 0 ? 'text-error' : 'text-base-content/60'}`}>{r.fatalities}</td>
                    <td className={`px-4 py-3 text-xs font-medium ${r.injuries > 0 ? 'text-warning' : 'text-base-content/60'}`}>{r.injuries}</td>
                    <td className="px-4 py-3 whitespace-nowrap"><SpcStatusBadge status={r.status} /></td>
                    <td className="px-4 py-3 text-xs min-w-[180px]">
                      {r.nearest_prediction ? (
                        <>
                          <span className="font-semibold" style={{ color: RISK_COLORS[r.nearest_prediction.risk_level] ?? '#aaa' }}>
                            {r.nearest_prediction.risk_level.toUpperCase()}
                          </span>
                          {' — '}{r.nearest_prediction.location}
                          <div className="text-base-content/40 mt-0.5">
                            <span className="text-primary">{formatMiles(r.nearest_prediction.distance_km)}</span> from report
                            {r.nearest_prediction.probability != null && (
                              <> &nbsp;|&nbsp; {Math.round(r.nearest_prediction.probability * 100)}% prob</>
                            )}
                          </div>
                        </>
                      ) : (
                        <span className="text-base-content/40">None within 75 mi</span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-xs text-base-content/40 max-w-[220px]">
                      <details>
                        <summary className="cursor-pointer text-base-content/60 truncate max-w-[200px]">
                          {r.comments ? r.comments.slice(0, 60) + (r.comments.length > 60 ? '…' : '') : '—'}
                        </summary>
                        {r.comments && <p className="mt-1 whitespace-normal">{r.comments}</p>}
                      </details>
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

function NwsStatusBadge({ status, note }: { status: NwsWarning['status']; note?: string }) {
  const cfg: Record<string, { label: string; badgeClass: string }> = {
    predicted:   { label: 'Predicted',   badgeClass: 'badge badge-sm badge-success' },
    near_miss:   { label: 'Near Miss',   badgeClass: 'badge badge-sm badge-warning' },
    missed:      { label: 'Missed',      badgeClass: 'badge badge-sm badge-error'   },
    maintenance: { label: 'Maintenance', badgeClass: 'badge badge-sm badge-neutral' },
  };
  const c = cfg[status] ?? { label: status, badgeClass: 'badge badge-sm badge-ghost' };
  return (
    <span className={`inline-flex items-center ${c.badgeClass}`} title={note}>
      {c.label}
    </span>
  );
}

function NwsSection({ days }: { days: number }) {
  const [statusFilter, setStatusFilter] = useState('');
  const { data, isLoading, error } = useNwsWarnings(days);

  if (isLoading) return <div className="text-center py-16 text-base-content/40">Loading NWS warnings… (fetching from NWS API)</div>;
  if (error || !data) return <div className="text-center py-16 text-error">Failed to load NWS warning data.</div>;

  const filtered = statusFilter ? data.warnings.filter((w) => w.status === statusFilter) : data.warnings;
  const predRate = data.pred_rate;

  const avgLead = data.avg_lead_minutes;
  const summaryCards = [
    { label: 'NWS Tornado Warnings',    value: data.total,           color: 'text-base-content' },
    { label: 'Predicted (≤30 mi)',       value: data.predicted,       color: data.predicted > 0 ? 'text-success'  : 'text-base-content/60' },
    { label: 'Near Miss (≤75 mi)',       value: data.near_miss,       color: data.near_miss > 0 ? 'text-warning' : 'text-base-content/60' },
    { label: 'Missed',                   value: data.missed,          color: data.missed    > 0 ? 'text-error'    : 'text-success' },
    ...(data.maintenance > 0 ? [{ label: 'Maintenance (excl.)', value: data.maintenance, color: 'text-base-content/50' }] : []),
    { label: 'Prediction Rate',
      value: predRate != null ? `${predRate}%` : 'N/A',
      color: predRate != null ? (predRate >= 60 ? 'text-success' : predRate >= 30 ? 'text-warning' : 'text-error') : 'text-base-content/60',
    },
    { label: 'Avg Lead Time vs NWS',
      value: avgLead != null ? (avgLead >= 0 ? `+${avgLead} min` : `${avgLead} min`) : 'N/A',
      color: avgLead != null ? (avgLead > 0 ? 'text-success' : avgLead === 0 ? 'text-base-content/60' : 'text-error') : 'text-base-content/60',
    },
  ];

  return (
    <div className="space-y-6">
      <p className="text-base-content/60 text-sm">
        Compares CALM ML predictions against official NWS Tornado Warnings. A warning is "predicted" if CALM had an
        ML prediction within 30 mi and 2 hours before the warning. Data is fetched from the NWS Alerts API (up to 7 days back)
        and stored for longer-term comparison. <span className="text-primary">Lead Time</span> shows how many minutes
        before the NWS issued its warning that CALM first flagged the area.
      </p>

      {/* Summary cards */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        {summaryCards.map((c) => (
          <div key={c.label} className="card bg-base-200 border border-base-300 rounded-xl p-4 text-center">
            <div className={`text-2xl font-bold ${c.color}`}>{c.value}</div>
            <div className="text-xs text-base-content/40 mt-1">{c.label}</div>
          </div>
        ))}
      </div>

      {/* Filter */}
      <div className="flex gap-3 items-center">
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="select select-sm select-bordered bg-base-200 text-base-content"
        >
          <option value="">All statuses</option>
          <option value="predicted">Predicted</option>
          <option value="near_miss">Near Miss</option>
          <option value="missed">Missed</option>
          <option value="maintenance">Maintenance</option>
        </select>
        <span className="text-sm text-base-content/40">{filtered.length} warning{filtered.length !== 1 ? 's' : ''}</span>
      </div>

      {filtered.length === 0 ? (
        <div className="card bg-base-200 border border-base-300 rounded-xl p-10 text-center">
          <AlertTriangle size={28} className="text-base-content/40 mx-auto mb-3" />
          <p className="text-base-content/60 text-sm">No NWS tornado warnings found for this period.</p>
          <p className="text-base-content/40 text-xs mt-1">
            NWS data is fetched automatically for the past 7 days. Older periods rely on previously cached data.
          </p>
        </div>
      ) : (
        <div className="card bg-base-200 border border-base-300 rounded-xl overflow-hidden">
          <div className="overflow-x-auto">
            <table className="table table-sm w-full">
              <thead>
                <tr className="border-b border-base-300">
                  {['Issued', 'Area', 'State', 'CALM Status', 'Lead Time', 'Nearest Prediction'].map((h) => (
                    <th key={h} className="px-4 py-3 text-left text-xs text-base-content/40 font-medium whitespace-nowrap">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {filtered.map((w) => (
                  <tr key={w.id} className="border-b border-base-300/50 hover:bg-base-300 align-top">
                    <td className="px-4 py-3 text-xs text-base-content/60 whitespace-nowrap">{w.sent || w.warning_date}</td>
                    <td className="px-4 py-3 text-xs text-base-content/60 max-w-[260px]">
                      <span title={w.area_desc} className="line-clamp-2">{w.area_desc || '—'}</span>
                    </td>
                    <td className="px-4 py-3 text-xs text-base-content/60 whitespace-nowrap">{w.state || '—'}</td>
                    <td className="px-4 py-3 whitespace-nowrap"><NwsStatusBadge status={w.status} note={w.maintenance_note} /></td>
                    <td className="px-4 py-3 text-xs whitespace-nowrap">
                      {w.lead_minutes != null ? (
                        <span className={w.lead_minutes > 0 ? 'text-success' : w.lead_minutes < 0 ? 'text-error' : 'text-base-content/60'}>
                          {w.lead_minutes > 0 ? `+${w.lead_minutes} min` : w.lead_minutes < 0 ? `${w.lead_minutes} min` : 'Same time'}
                        </span>
                      ) : (
                        <span className="text-base-content/40">—</span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-xs min-w-[180px]">
                      {w.nearest_prediction ? (
                        <>
                          <span className="font-semibold" style={{ color: RISK_COLORS[w.nearest_prediction.risk_level] ?? '#aaa' }}>
                            {w.nearest_prediction.risk_level.toUpperCase()}
                          </span>
                          {' — '}{w.nearest_prediction.location}
                          <div className="text-base-content/40 mt-0.5">
                            <span className="text-primary">{formatMiles(w.nearest_prediction.distance_km)}</span> from warning
                            {w.nearest_prediction.probability != null && (
                              <> &nbsp;|&nbsp; {Math.round(w.nearest_prediction.probability * 100)}% prob</>
                            )}
                          </div>
                        </>
                      ) : w.status === 'maintenance' ? (
                        <span className="text-base-content/40 italic">{w.maintenance_note || 'System down for maintenance'}</span>
                      ) : (
                        <span className="text-base-content/40">None within 75 mi</span>
                      )}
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

export default function StatsPage() {
  const [days, setDays] = useState(30);
  const [tab, setTab] = useState<'spc' | 'nws'>('spc');

  return (
    <PageLayout className="max-w-6xl mx-auto px-4 py-10">
      <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4 mb-8">
        <div>
          <div className="flex items-center gap-2 mb-1">
            <BarChart2 size={20} className="text-primary" />
            <h1 className="text-2xl font-bold">Prediction Statistics</h1>
          </div>
          <p className="text-base-content/60 text-sm">
            Accuracy metrics from ML predictions matched against SPC tornado storm reports and NWS tornado warnings.
          </p>
        </div>
        <select
          value={days}
          onChange={(e) => setDays(Number(e.target.value))}
          className="select select-sm select-bordered bg-base-200 text-base-content"
        >
          {[7, 14, 30, 90].map((d) => <option key={d} value={d}>Last {d} days</option>)}
        </select>
      </div>

      <div className="tabs tabs-bordered mb-8">
        {(['spc', 'nws'] as const).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={`tab ${tab === t ? 'tab-active' : ''}`}
          >
            {t === 'spc' ? 'SPC Ground Truth' : 'NWS Warnings'}
          </button>
        ))}
      </div>

      {tab === 'spc' && <SpcSection days={days} />}
      {tab === 'nws' && <NwsSection days={days} />}
    </PageLayout>
  );
}
