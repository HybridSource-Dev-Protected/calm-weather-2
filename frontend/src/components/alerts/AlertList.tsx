import React, { useState, useMemo } from 'react';
import { ShieldCheck } from 'lucide-react';
import { useAlerts } from '@/hooks/useQueries';
import { AlertCard } from './AlertCard';
import { SkeletonCard } from '@/components/ui/Skeleton';

// Higher number = higher priority (shown first)
const ALERT_PRIORITY: Record<string, number> = {
  'tornado warning':            6,
  'tornado watch':              5,
  'severe thunderstorm warning':4,
  'severe thunderstorm watch':  3,
  'flash flood warning':        2,
  'flash flood watch':          1,
};

function alertPriority(event: string): number {
  const lower = event.toLowerCase();
  for (const [key, val] of Object.entries(ALERT_PRIORITY)) {
    if (lower.includes(key)) return val;
  }
  return 0;
}

const FILTER_OPTIONS = [
  { label: 'All',       match: null },
  { label: 'Tornado',   match: 'tornado' },
  { label: 'Tstorm',    match: 'severe thunderstorm' },
  { label: 'Flood',     match: 'flood' },
  { label: 'Other',     match: 'other' },
] as const;

type FilterKey = typeof FILTER_OPTIONS[number]['match'];
type SortKey = 'severity' | 'latest';

const VISIBLE_COUNT = 5;
const SORT_OPTIONS: SortKey[] = ['severity', 'latest'];

export function AlertList() {
  const { data, isLoading, isError } = useAlerts();
  const [activeFilter, setActiveFilter] = useState<FilterKey>(null);
  const [sortBy, setSortBy] = useState<SortKey>('severity');

  const alerts = useMemo(() => {
    const raw = data?.alerts ?? [];

    let filtered = [...raw];
    if (activeFilter === 'other') {
      filtered = filtered.filter((a) => alertPriority(a.event) === 0);
    } else if (activeFilter) {
      filtered = filtered.filter((a) => a.event.toLowerCase().includes(activeFilter));
    }

    if (sortBy === 'latest') {
      filtered.sort((a, b) => {
        const tA = new Date((a.onset ?? a.effective ?? '0') as string).getTime();
        const tB = new Date((b.onset ?? b.effective ?? '0') as string).getTime();
        return tB - tA;
      });
    } else {
      filtered.sort((a, b) => alertPriority(b.event) - alertPriority(a.event));
    }

    return filtered;
  }, [data, activeFilter, sortBy]);

  if (isLoading) {
    return (
      <div className="flex flex-col gap-2 p-3">
        <SkeletonCard />
        <SkeletonCard />
      </div>
    );
  }

  if (isError) {
    return (
      <div className="flex flex-col items-center justify-center h-32 gap-2 px-4 text-center">
        <p className="text-sm text-base-content/70">Failed to load alerts</p>
      </div>
    );
  }

  const allAlerts = data?.alerts ?? [];

  const filterBarCls = (active: boolean) =>
    active
      ? 'btn btn-xs rounded-full px-2.5 transition-all btn-primary'
      : 'btn btn-xs rounded-full px-2.5 transition-all btn-ghost border border-base-content/20 text-base-content/60 hover:text-base-content';

  const sortBtnCls = (active: boolean) =>
    active
      ? 'btn btn-xs rounded-full px-2.5 capitalize transition-all btn-secondary'
      : 'btn btn-xs rounded-full px-2.5 capitalize transition-all btn-ghost border border-base-content/20 text-base-content/60 hover:text-base-content';

  return (
    <div className="flex flex-col">
      {/* Filter bar */}
      <div className="flex gap-1.5 px-3 pt-3 pb-2 flex-wrap">
        {FILTER_OPTIONS.map((opt) => {
          const count =
            opt.match === null
              ? allAlerts.length
              : opt.match === 'other'
              ? allAlerts.filter((a) => alertPriority(a.event) === 0).length
              : allAlerts.filter((a) => a.event.toLowerCase().includes(opt.match!)).length;
          const active = activeFilter === opt.match;
          return (
            <button
              key={String(opt.match)}
              onClick={() => setActiveFilter(opt.match)}
              className={filterBarCls(active)}
            >
              {opt.label}
              <span className={active ? 'ml-1 text-[10px] opacity-80' : 'ml-1 text-[10px] opacity-50'}>
                {count}
              </span>
            </button>
          );
        })}
      </div>

      {/* Sort toggle */}
      <div className="flex items-center gap-1.5 px-3 pb-2">
        <span className="text-[10px] text-base-content/40 uppercase tracking-wide mr-0.5">Sort:</span>
        {SORT_OPTIONS.map((mode) => (
          <button
            key={mode}
            onClick={() => setSortBy(mode)}
            className={sortBtnCls(sortBy === mode)}
          >
            {mode}
          </button>
        ))}
        {alerts.length > VISIBLE_COUNT && (
          <span className="ml-auto text-[10px] text-base-content/40">
            {alerts.length} total &middot; scroll for more
          </span>
        )}
      </div>

      {/* Alert list */}
      {alerts.length === 0 ? (
        <div className="flex flex-col items-center justify-center h-48 gap-3 px-4 text-center">
          <div className="w-12 h-12 rounded-full bg-base-200 border border-base-300 flex items-center justify-center">
            <ShieldCheck size={24} className="text-success opacity-80" />
          </div>
          <div>
            <p className="text-sm font-medium text-base-content/70">
              {activeFilter ? 'No matching alerts' : 'No Active Alerts'}
            </p>
            <p className="text-xs text-base-content/40 mt-1">
              {activeFilter
                ? 'Try a different filter or view all alerts.'
                : 'No NWS severe weather alerts are currently active in the monitored area.'}
            </p>
          </div>
        </div>
      ) : (
        <div
          className="flex flex-col gap-2 px-3 pb-3 overflow-y-auto"
          style={{ maxHeight: VISIBLE_COUNT * 72 + 'px' }}
        >
          {alerts.map((alert) => (
            <AlertCard key={alert.id} alert={alert} />
          ))}
        </div>
      )}
    </div>
  );
}
