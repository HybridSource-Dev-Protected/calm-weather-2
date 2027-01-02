import React, { useState } from 'react';
import { ChevronLeft, ChevronRight, Filter } from 'lucide-react';
import { useHistory } from '@/hooks/useQueries';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Skeleton } from '@/components/ui/Skeleton';
import { formatPercent, formatMiles } from '@/utils/format';
import type { RiskLevel } from '@/api/types';
import type { HistoryFilters } from '@/api/client';

const RISK_LEVELS: { value: string; label: string }[] = [
  { value: '', label: 'All Risks' },
  { value: 'extreme', label: 'Extreme' },
  { value: 'high', label: 'High' },
  { value: 'moderate', label: 'Moderate' },
  { value: 'low', label: 'Low' },
  { value: 'very-low', label: 'Very Low' },
];

const OUTCOMES: { value: string; label: string }[] = [
  { value: '', label: 'All Outcomes' },
  { value: 'hit', label: 'Hits' },
  { value: 'false_alarm', label: 'False Alarms' },
  { value: 'no_event', label: 'No Event' },
];

const DAY_OPTIONS = [7, 14, 30, 90];

export function HistoryPanel() {
  const [page, setPage] = useState(1);
  const [filters, setFilters] = useState<HistoryFilters>({ days: 30 });

  const { data, isLoading } = useHistory(page, 25, filters);

  const updateFilter = (key: keyof HistoryFilters, value: string | number | undefined) => {
    setFilters((prev) => ({ ...prev, [key]: value || undefined }));
    setPage(1);
  };

  return (
    <div className="flex flex-col h-full">
      {/* Filters */}
      <div className="flex items-center gap-2 px-4 py-3 border-b border-base-300 flex-shrink-0 flex-wrap">
        <Filter size={12} className="text-base-content/40" />
        <select
          value={filters.risk_level ?? ''}
          onChange={(e) => updateFilter('risk_level', e.target.value)}
          className="select select-sm select-bordered bg-base-200"
        >
          {RISK_LEVELS.map((r) => (
            <option key={r.value} value={r.value}>
              {r.label}
            </option>
          ))}
        </select>
        <select
          value={filters.outcome ?? ''}
          onChange={(e) => updateFilter('outcome', e.target.value)}
          className="select select-sm select-bordered bg-base-200"
        >
          {OUTCOMES.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
        <div className="flex items-center gap-1 ml-auto">
          <span className="text-[10px] text-base-content/40">Last:</span>
          {DAY_OPTIONS.map((d) => (
            <button
              key={d}
              onClick={() => updateFilter('days', d)}
              className={`text-xs px-2 py-0.5 rounded transition-all ${
                filters.days === d
                  ? 'bg-primary text-primary-content'
                  : 'text-base-content/40 hover:text-base-content'
              }`}
            >
              {d}d
            </button>
          ))}
        </div>
      </div>

      {/* Table */}
      <div className="flex-1 overflow-y-auto">
        {isLoading ? (
          <div className="p-4 space-y-2">
            {[...Array(8)].map((_, i) => (
              <Skeleton key={i} variant="rect" height={36} />
            ))}
          </div>
        ) : !data || data.predictions.length === 0 ? (
          <div className="flex items-center justify-center h-32 text-sm text-base-content/40">
            No history entries found
          </div>
        ) : (
          <table className="table table-sm w-full">
            <thead className="sticky top-0 bg-base-200 border-b border-base-300">
              <tr>
                <th className="text-left py-2 px-4 text-base-content/40 font-medium">Date</th>
                <th className="text-left py-2 px-2 text-base-content/40 font-medium">Location</th>
                <th className="text-left py-2 px-2 text-base-content/40 font-medium">Risk</th>
                <th className="text-right py-2 px-2 text-base-content/40 font-medium">Prob</th>
                <th className="text-right py-2 px-2 text-base-content/40 font-medium">STP</th>
                <th className="text-left py-2 px-2 text-base-content/40 font-medium">Outcome</th>
                <th className="text-left py-2 px-2 text-base-content/40 font-medium">EF</th>
                <th className="text-right py-2 px-2 text-base-content/40 font-medium">mi</th>
                <th className="text-right py-2 px-4 text-base-content/40 font-medium">Scans</th>
              </tr>
            </thead>
            <tbody>
              {data.predictions.map((entry) => (
                <tr
                  key={entry.id}
                  className="border-b border-base-300/50 hover:bg-base-200/50 transition-colors"
                >
                  <td className="py-2 px-4 text-base-content/40 whitespace-nowrap">
                    {entry.prediction_time ? entry.prediction_time.slice(0, 10) : '—'}
                  </td>
                  <td className="py-2 px-2 text-base-content/70 truncate max-w-[140px]">
                    {entry.location ?? (entry.lat != null ? `${entry.lat.toFixed(2)}, ${entry.lon.toFixed(2)}` : '—')}
                  </td>
                  <td className="py-2 px-2">
                    <Badge risk={entry.risk_level as RiskLevel} size="sm">
                      {entry.risk_level}
                    </Badge>
                  </td>
                  <td className="py-2 px-2 text-right text-base-content/70">
                    {formatPercent(entry.probability, 0)}
                  </td>
                  <td className="py-2 px-2 text-right text-base-content/70">
                    {entry.stp?.toFixed(1) ?? '--'}
                  </td>
                  <td className="py-2 px-2">
                    <span
                      className={`text-[10px] font-medium ${
                        entry.validation_outcome === 'hit'
                          ? 'text-success'
                          : entry.validation_outcome === 'false_alarm'
                          ? 'text-error'
                          : 'text-base-content/40'
                      }`}
                    >
                      {entry.validation_outcome === 'hit'
                        ? 'HIT'
                        : entry.validation_outcome === 'false_alarm'
                        ? 'FALSE ALARM'
                        : entry.validation_outcome === 'no_event'
                        ? 'NO EVENT'
                        : '--'}
                    </span>
                  </td>
                  <td className="py-2 px-2 text-base-content/70">{entry.ef_rating ?? '--'}</td>
                  <td className="py-2 px-2 text-right text-base-content/70">
                    {entry.distance_km != null ? formatMiles(entry.distance_km as number) : '--'}
                  </td>
                  <td className="py-2 px-4 text-right text-base-content/40">
                    {(entry as any).scan_count ?? 1}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {/* Pagination */}
      {data && data.pages > 1 && (
        <div className="flex items-center justify-between px-4 py-3 border-t border-base-300 flex-shrink-0">
          <div className="text-xs text-base-content/40">
            Page {data.page} of {data.pages} · {data.total} total
          </div>
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              variant="ghost"
              disabled={page <= 1}
              onClick={() => setPage((p) => p - 1)}
            >
              <ChevronLeft size={14} />
              Prev
            </Button>
            <Button
              size="sm"
              variant="ghost"
              disabled={page >= data.pages}
              onClick={() => setPage((p) => p + 1)}
            >
              Next
              <ChevronRight size={14} />
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
