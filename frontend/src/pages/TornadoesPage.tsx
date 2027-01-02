import React, { useMemo, useState, useCallback, useEffect } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { MapContainer, TileLayer, CircleMarker, useMap } from 'react-leaflet';
import { LatLngBounds } from 'leaflet';
import 'leaflet/dist/leaflet.css';
import {
  Wind, AlertTriangle, X, MapPin, Ruler,
  Users, Activity, ChevronDown, Filter, RefreshCw, Download, Database,
} from 'lucide-react';
import { useTornadoes } from '@/hooks/useQueries';
import { formatPercent } from '@/utils/format';
import type { TornadoEvent } from '@/api/types';
import { Header } from '@/components/layout/Header';

// ─── EF color palette ────────────────────────────────────────────────────────
const EF_CFG: Record<string, { color: string; bg: string; label: string }> = {
  EF0: { color: '#eab308', bg: 'bg-yellow-500/20 border-yellow-500/40 text-yellow-400', label: 'EF0' },
  EF1: { color: '#f97316', bg: 'bg-orange-500/20 border-orange-500/40 text-orange-400', label: 'EF1' },
  EF2: { color: '#ef4444', bg: 'bg-red-500/20 border-red-500/40 text-red-400', label: 'EF2' },
  EF3: { color: '#dc2626', bg: 'bg-red-600/20 border-red-600/40 text-red-300', label: 'EF3' },
  EF4: { color: '#991b1b', bg: 'bg-red-800/20 border-red-800/40 text-red-200', label: 'EF4' },
  EF5: { color: '#7f1d1d', bg: 'bg-red-900/20 border-red-900/40 text-red-100', label: 'EF5' },
  UNK: { color: '#6b7280', bg: 'bg-base-300 border-base-300 text-base-content/50', label: 'UNK' },
};

function efCfg(ef: string) {
  return EF_CFG[ef?.toUpperCase()] ?? EF_CFG.UNK;
}

function markerRadius(path: number) {
  if (path <= 0) return 6;
  if (path < 1)  return 7;
  if (path < 5)  return 9;
  if (path < 15) return 12;
  return 16;
}

// ─── US map bounds reset ──────────────────────────────────────────────────────
const US_BOUNDS = new LatLngBounds([24, -125], [50, -66]);

function ResetViewButton() {
  const map = useMap();
  return (
    <button
      onClick={() => map.fitBounds(US_BOUNDS, { padding: [10, 10] })}
      className="absolute bottom-4 right-3 z-[400] btn btn-xs btn-neutral gap-1 shadow"
      title="Reset map to full US"
    >
      <RefreshCw size={11} />
      Reset view
    </button>
  );
}

// ─── EF badge ────────────────────────────────────────────────────────────────
function EfBadge({ ef }: { ef: string }) {
  const cfg = efCfg(ef);
  return (
    <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-bold border ${cfg.bg}`}>
      {cfg.label}
    </span>
  );
}

// ─── Detail panel ─────────────────────────────────────────────────────────────
function DetailPanel({ event, onClose }: { event: TornadoEvent; onClose: () => void }) {
  const cfg = efCfg(event.ef_rating);
  const riskColors: Record<string, string> = {
    extreme: 'text-red-400', high: 'text-orange-400',
    moderate: 'text-yellow-400', low: 'text-green-400',
  };

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="flex items-start justify-between p-5 border-b border-base-300 gap-3">
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2 mb-1 flex-wrap">
            <EfBadge ef={event.ef_rating} />
            {event.calm_caught && (
              <span className="badge badge-success badge-xs gap-0.5">
                <Activity size={9} /> CALM Caught
              </span>
            )}
          </div>
          <h2 className="font-bold text-base leading-tight">
            {event.county ? `${event.county} County, ` : ''}{event.state}
          </h2>
          <p className="text-xs text-base-content/50 mt-0.5">
            {event.date}{event.time ? ` · ${event.time} UTC` : ''}
          </p>
        </div>
        <button onClick={onClose} className="btn btn-ghost btn-xs btn-circle flex-shrink-0">
          <X size={14} />
        </button>
      </div>

      {/* Scrollable body */}
      <div className="flex-1 overflow-y-auto p-5 space-y-5">

        {/* Key stats */}
        <div className="grid grid-cols-2 gap-3">
          {[
            { icon: Ruler,   label: 'Path Length', value: event.path_length_mi > 0 ? `${event.path_length_mi.toFixed(1)} mi` : '—' },
            { icon: Ruler,   label: 'Path Width',  value: event.path_width_yd > 0  ? `${event.path_width_yd.toFixed(0)} yd` : '—' },
            { icon: Users,   label: 'Fatalities',  value: event.fatalities > 0 ? String(event.fatalities) : '0',
              cls: event.fatalities > 0 ? 'text-error' : undefined },
            { icon: AlertTriangle, label: 'Injuries',
              value: event.injuries > 0 ? String(event.injuries) : '0',
              cls: event.injuries > 0 ? 'text-warning' : undefined },
          ].map(({ icon: Icon, label, value, cls }) => (
            <div key={label} className="card bg-base-200 border border-base-300 rounded-xl p-3">
              <div className="flex items-center gap-1.5 mb-1 text-base-content/40">
                <Icon size={12} />
                <span className="text-[10px] uppercase tracking-wide">{label}</span>
              </div>
              <div className={`text-lg font-bold ${cls ?? 'text-base-content'}`}>{value}</div>
            </div>
          ))}
        </div>

        {/* Location */}
        <div className="card bg-base-200 border border-base-300 rounded-xl p-3">
          <div className="flex items-center gap-1.5 mb-2 text-base-content/40">
            <MapPin size={12} />
            <span className="text-[10px] uppercase tracking-wide">Location</span>
          </div>
          <div className="text-sm font-mono text-base-content/70">
            {event.lat.toFixed(3)}°, {event.lon.toFixed(3)}°
          </div>
        </div>

        {/* CALM prediction */}
        {event.calm_probability != null && (
          <div className="card bg-base-200 border border-base-300 rounded-xl p-3">
            <div className="flex items-center gap-1.5 mb-2 text-base-content/40">
              <Activity size={12} />
              <span className="text-[10px] uppercase tracking-wide">CALM Prediction</span>
            </div>
            <div className="flex items-center justify-between">
              <div>
                <div className={`text-2xl font-bold ${riskColors[event.calm_risk ?? ''] ?? 'text-base-content'}`}>
                  {formatPercent(event.calm_probability, 0)}
                </div>
                <div className="text-xs text-base-content/50 capitalize">
                  {event.calm_risk} risk
                  {event.calm_location ? ` · ${event.calm_location}` : ''}
                </div>
              </div>
              <div
                className="radial-progress text-sm font-bold"
                style={{
                  '--value': Math.round(event.calm_probability * 100),
                  '--size': '3.5rem',
                  '--thickness': '4px',
                  color: riskColors[event.calm_risk ?? '']?.replace('text-', '') ?? '#6b7280',
                } as React.CSSProperties}
              >
                {Math.round(event.calm_probability * 100)}%
              </div>
            </div>
          </div>
        )}

        {/* Weather ingredients */}
        {(event.cape != null || event.helicity != null || event.stp != null) && (
          <div>
            <div className="text-[10px] uppercase tracking-wide text-base-content/40 mb-2">Weather Ingredients</div>
            <div className="grid grid-cols-2 gap-2">
              {[
                { label: 'CAPE', value: event.cape, unit: 'J/kg', warn: 2000 },
                { label: 'SRH', value: event.helicity, unit: 'm²/s²', warn: 300 },
                { label: 'Shear', value: event.wind_shear, unit: 'kt', warn: 50 },
                { label: 'STP', value: event.stp, unit: '', warn: 1 },
                { label: 'SCP', value: event.scp, unit: '', warn: 4 },
              ].filter((r) => r.value != null).map(({ label, value, unit, warn }) => (
                <div key={label} className="flex items-center justify-between bg-base-100 border border-base-300 rounded-lg px-3 py-2">
                  <span className="text-xs text-base-content/50">{label}</span>
                  <span className={`text-sm font-semibold tabular-nums ${(value ?? 0) >= warn ? 'text-warning' : 'text-base-content/70'}`}>
                    {typeof value === 'number' ? value.toLocaleString() : value}{unit ? ` ${unit}` : ''}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Comments */}
        {event.comments && (
          <div>
            <div className="text-[10px] uppercase tracking-wide text-base-content/40 mb-2">SPC Notes</div>
            <p className="text-xs text-base-content/50 leading-relaxed bg-base-100 border border-base-300 rounded-xl p-3">
              {event.comments}
            </p>
          </div>
        )}
      </div>
    </div>
  );
}

// ─── Summary stats bar ────────────────────────────────────────────────────────
function SummaryBar({ events }: { events: TornadoEvent[] }) {
  const total     = events.length;
  const caught    = events.filter((e) => e.calm_caught).length;
  const fatalities = events.reduce((s, e) => s + (e.fatalities ?? 0), 0);
  const injuries   = events.reduce((s, e) => s + (e.injuries ?? 0), 0);
  const worstEF   = (['EF5','EF4','EF3','EF2','EF1','EF0'] as const).find(
    (ef) => events.some((e) => e.ef_rating.toUpperCase() === ef)
  ) ?? null;

  return (
    <div className="grid grid-cols-3 sm:grid-cols-5 gap-2 flex-shrink-0">
      {[
        { label: 'Tornadoes',   value: total.toLocaleString() },
        { label: 'CALM Caught', value: total > 0 ? `${caught} (${Math.round(caught/total*100)}%)` : '—' },
        { label: 'Worst EF',   value: worstEF ?? '—' },
        { label: 'Fatalities', value: fatalities.toLocaleString() },
        { label: 'Injuries',   value: injuries.toLocaleString() },
      ].map(({ label, value }) => (
        <div key={label} className="bg-base-200 border border-base-300 rounded-xl px-3 py-2">
          <div className="text-[10px] uppercase tracking-wide text-base-content/40">{label}</div>
          <div className="text-base font-bold truncate">{value}</div>
        </div>
      ))}
    </div>
  );
}

// ─── Data load status + trigger ──────────────────────────────────────────────
interface HistoricalStatus {
  total: number;
  by_year: { year: number; count: number; fatalities: number; injuries: number }[];
}

function DataStatusBar({ onLoaded }: { onLoaded: () => void }) {
  const [status, setStatus] = useState<HistoricalStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [fetching, setFetching] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetch('/api/admin/historical-status');
      const data = await res.json();
      setStatus(data);
    } catch { /* ignore */ }
    finally { setLoading(false); }
  }, []);

  useEffect(() => { refresh(); }, [refresh]);

  const handleFetch = async () => {
    setFetching(true);
    setMessage(null);
    try {
      const res = await fetch('/api/admin/fetch-historical', { method: 'POST',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({}) });
      const data = await res.json();
      if (data.status === 'success') {
        setMessage(`Loaded ${data.inserted.toLocaleString()} events from SPC archive (${data.years_fetched?.join(', ')}).`);
        await refresh();
        onLoaded();
      } else {
        setMessage(`Error: ${data.message}`);
      }
    } catch (e: unknown) {
      setMessage(`Network error: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setFetching(false);
    }
  };

  const hasData = (status?.total ?? 0) > 0;

  return (
    <div className={`px-4 py-3 border-b border-base-300 flex-shrink-0 ${hasData ? '' : 'bg-warning/5'}`}>
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <div className="flex items-center gap-2 min-w-0">
          <Database size={13} className={hasData ? 'text-success' : 'text-warning'} />
          <span className="text-xs text-base-content/60 truncate">
            {loading ? 'Checking…'
              : hasData
              ? `${status!.total.toLocaleString()} historical events in DB (${status!.by_year.map(r => `${r.year}: ${r.count}`).join(', ')})`
              : 'No historical data loaded yet'}
          </span>
        </div>
        <button
          onClick={handleFetch}
          disabled={fetching}
          className="btn btn-xs btn-primary gap-1 flex-shrink-0"
          title="Download last 5 years from SPC tornado archive"
        >
          {fetching
            ? <><span className="loading loading-spinner loading-xs" /> Loading…</>
            : <><Download size={11} /> {hasData ? 'Refresh' : 'Load Data'}</>}
        </button>
      </div>
      {message && (
        <p className={`text-[10px] mt-1.5 ${message.startsWith('Error') ? 'text-error' : 'text-success'}`}>
          {message}
        </p>
      )}
    </div>
  );
}

// ─── Filter panel ─────────────────────────────────────────────────────────────
const EF_OPTIONS = ['EF0','EF1','EF2','EF3','EF4','EF5','UNK'];

function FilterPanel({
  years, states,
  year, state, efSet,
  onYear, onState, onEfToggle, onClear,
}: {
  years: string[]; states: string[];
  year: string; state: string; efSet: Set<string>;
  onYear: (v: string) => void;
  onState: (v: string) => void;
  onEfToggle: (ef: string) => void;
  onClear: () => void;
}) {
  const hasFilters = year || state || efSet.size > 0;

  return (
    <div className="flex flex-col gap-3 p-4 border-b border-base-300 flex-shrink-0">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2 text-sm font-semibold">
          <Filter size={14} className="text-base-content/40" />
          Filters
        </div>
        {hasFilters && (
          <button onClick={onClear} className="btn btn-xs btn-ghost text-base-content/50 gap-1">
            <X size={10} /> Clear
          </button>
        )}
      </div>

      {/* Year + State */}
      <div className="grid grid-cols-2 gap-2">
        <div>
          <label className="text-[10px] uppercase tracking-wide text-base-content/40 block mb-1">Year</label>
          <div className="relative">
            <select
              value={year}
              onChange={(e) => onYear(e.target.value)}
              className="select select-sm select-bordered w-full pr-7 text-xs"
            >
              <option value="">All years</option>
              {years.map((y) => <option key={y} value={y}>{y}</option>)}
            </select>
            <ChevronDown size={12} className="absolute right-2 top-1/2 -translate-y-1/2 pointer-events-none text-base-content/40" />
          </div>
        </div>
        <div>
          <label className="text-[10px] uppercase tracking-wide text-base-content/40 block mb-1">State</label>
          <div className="relative">
            <select
              value={state}
              onChange={(e) => onState(e.target.value)}
              className="select select-sm select-bordered w-full pr-7 text-xs"
            >
              <option value="">All states</option>
              {states.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
            <ChevronDown size={12} className="absolute right-2 top-1/2 -translate-y-1/2 pointer-events-none text-base-content/40" />
          </div>
        </div>
      </div>

      {/* EF category */}
      <div>
        <label className="text-[10px] uppercase tracking-wide text-base-content/40 block mb-1.5">EF Category</label>
        <div className="flex flex-wrap gap-1.5">
          {EF_OPTIONS.map((ef) => {
            const active = efSet.size === 0 || efSet.has(ef);
            const cfg = efCfg(ef);
            return (
              <button
                key={ef}
                onClick={() => onEfToggle(ef)}
                className={`px-2 py-0.5 rounded-full text-xs font-semibold border transition-opacity ${
                  active ? cfg.bg : 'bg-base-300/30 border-base-300/30 text-base-content/30'
                }`}
              >
                {ef}
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}

// ─── Event list item ──────────────────────────────────────────────────────────
function EventListItem({
  event, selected, onClick,
}: {
  event: TornadoEvent; selected: boolean; onClick: () => void;
}) {
  return (
    <button
      onClick={onClick}
      className={`w-full text-left px-4 py-3 border-b border-base-300/50 hover:bg-base-300/30 transition-colors flex items-start gap-3 ${
        selected ? 'bg-primary/10 border-l-2 border-l-primary' : ''
      }`}
    >
      <div className="flex-shrink-0 mt-0.5">
        <EfBadge ef={event.ef_rating} />
      </div>
      <div className="flex-1 min-w-0">
        <div className="text-xs font-semibold truncate">
          {event.county ? `${event.county}, ` : ''}{event.state}
        </div>
        <div className="text-[10px] text-base-content/40">{event.date}</div>
        {(event.fatalities > 0 || event.injuries > 0) && (
          <div className="flex gap-2 mt-0.5">
            {event.fatalities > 0 && (
              <span className="text-[10px] text-error">{event.fatalities} fatal</span>
            )}
            {event.injuries > 0 && (
              <span className="text-[10px] text-warning">{event.injuries} inj</span>
            )}
          </div>
        )}
      </div>
      {event.calm_caught && (
        <div className="flex-shrink-0 w-1.5 h-1.5 rounded-full bg-success mt-2" title="CALM caught this" />
      )}
    </button>
  );
}

// ─── Main page ─────────────────────────────────────────────────────────────────
export default function TornadoesPage() {
  const [year,  setYear]  = useState('');
  const [state, setState] = useState('');
  const [efSet, setEfSet] = useState<Set<string>>(new Set());
  const [selected, setSelected] = useState<TornadoEvent | null>(null);
  const [leftCollapsed, setLeftCollapsed] = useState(false);
  const queryClient = useQueryClient();

  const efParam = efSet.size > 0 ? Array.from(efSet).join(',') : undefined;
  const { data, isLoading } = useTornadoes({ year: year || undefined, state: state || undefined, ef: efParam });

  const handleDataLoaded = useCallback(() => {
    queryClient.invalidateQueries({ queryKey: ['tornadoes'] });
  }, [queryClient]);

  const events   = data?.events ?? [];
  const years    = data?.available_years ?? [];
  const states   = data?.available_states ?? [];

  // Filter EF locally (for toggling without re-fetching every click)
  const displayed = useMemo(() => {
    if (efSet.size === 0) return events;
    return events.filter((e) => efSet.has(e.ef_rating.toUpperCase()) || (efSet.has('UNK') && !EF_OPTIONS.slice(0,6).includes(e.ef_rating.toUpperCase())));
  }, [events, efSet]);

  const handleEfToggle = useCallback((ef: string) => {
    setEfSet((prev) => {
      const next = new Set(prev);
      if (next.has(ef)) next.delete(ef); else next.add(ef);
      // If all 7 selected, reset to "all"
      if (next.size === EF_OPTIONS.length) return new Set();
      return next;
    });
  }, []);

  const handleClear = useCallback(() => {
    setYear(''); setState(''); setEfSet(new Set()); setSelected(null);
  }, []);

  const handleMarkerClick = useCallback((ev: TornadoEvent) => {
    setSelected((prev) => prev?.id === ev.id ? null : ev);
  }, []);

  return (
    <div className="flex flex-col h-screen bg-base-100 overflow-hidden">
      <Header />

      <div className="flex flex-1 min-h-0 overflow-hidden">

        {/* ── Left panel: filters + list ─────────────────────────── */}
        <aside className={`
          flex flex-col bg-base-200 border-r border-base-300 flex-shrink-0
          transition-all duration-200
          ${leftCollapsed ? 'w-0 overflow-hidden' : 'w-[280px]'}
        `}>
          <DataStatusBar onLoaded={handleDataLoaded} />
          <FilterPanel
            years={years} states={states}
            year={year} state={state} efSet={efSet}
            onYear={setYear} onState={setState}
            onEfToggle={handleEfToggle} onClear={handleClear}
          />

          {/* Summary */}
          <div className="px-4 py-3 border-b border-base-300 flex-shrink-0">
            <SummaryBar events={displayed} />
          </div>

          {/* Event list */}
          <div className="flex-1 overflow-y-auto min-h-0">
            {isLoading && (
              <div className="flex items-center justify-center py-10 gap-2 text-base-content/40 text-sm">
                <span className="loading loading-spinner loading-sm" />
                Loading…
              </div>
            )}
            {!isLoading && displayed.length === 0 && (
              <div className="p-6 text-center text-sm text-base-content/40">
                No tornado reports found for the selected filters.
              </div>
            )}
            {displayed.map((ev) => (
              <EventListItem
                key={ev.id}
                event={ev}
                selected={selected?.id === ev.id}
                onClick={() => handleMarkerClick(ev)}
              />
            ))}
          </div>
        </aside>

        {/* ── Toggle sidebar button ──────────────────────────────── */}
        <button
          onClick={() => setLeftCollapsed((v) => !v)}
          className="flex items-center justify-center w-5 bg-base-200 border-r border-base-300 hover:bg-base-300 transition-colors z-10 text-base-content/30 hover:text-base-content flex-shrink-0"
          title={leftCollapsed ? 'Show filter panel' : 'Hide filter panel'}
        >
          <Wind size={12} className={`transition-transform ${leftCollapsed ? 'rotate-180' : ''}`} />
        </button>

        {/* ── Map + detail panel ─────────────────────────────────── */}
        <div className="flex flex-1 min-w-0 min-h-0 relative">
          <div className="flex-1 relative">
            <MapContainer
              bounds={US_BOUNDS}
              boundsOptions={{ padding: [10, 10] }}
              style={{ height: '100%', width: '100%', background: '#0f1923' }}
              zoomControl
            >
              <TileLayer
                url="https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png"
                attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors &copy; <a href="https://carto.com/attributions">CARTO</a>'
                subdomains="abcd"
                maxZoom={19}
              />

              {displayed.map((ev) => {
                const cfg = efCfg(ev.ef_rating);
                const isSelected = selected?.id === ev.id;
                return (
                  <CircleMarker
                    key={ev.id}
                    center={[ev.lat, ev.lon]}
                    radius={markerRadius(ev.path_length_mi)}
                    pathOptions={{
                      color: cfg.color,
                      fillColor: cfg.color,
                      fillOpacity: isSelected ? 0.95 : 0.65,
                      weight: isSelected ? 2.5 : 1,
                      opacity: 1,
                    }}
                    eventHandlers={{ click: () => handleMarkerClick(ev) }}
                  >
                  </CircleMarker>
                );
              })}

              <ResetViewButton />
            </MapContainer>

            {/* Legend overlay */}
            <div className="absolute bottom-12 left-3 z-[400] bg-black/70 backdrop-blur border border-base-300/30 rounded-xl px-3 py-2.5 pointer-events-none select-none">
              <div className="text-[10px] uppercase tracking-wide text-base-content/40 mb-1.5">EF Scale</div>
              <div className="flex flex-col gap-1">
                {Object.entries(EF_CFG).filter(([k]) => k !== 'UNK').map(([ef, c]) => (
                  <div key={ef} className="flex items-center gap-1.5">
                    <span className="w-3 h-3 rounded-full flex-shrink-0" style={{ background: c.color }} />
                    <span className="text-[10px] text-base-content/60">{ef}</span>
                  </div>
                ))}
                <div className="flex items-center gap-1.5">
                  <span className="w-3 h-3 rounded-full flex-shrink-0 bg-gray-500" />
                  <span className="text-[10px] text-base-content/60">Unknown</span>
                </div>
              </div>
            </div>

            {/* CALM indicator */}
            <div className="absolute top-3 left-3 z-[400] flex items-center gap-1.5 bg-black/70 backdrop-blur border border-base-300/30 rounded-full px-3 py-1.5 pointer-events-none">
              <span className="w-2 h-2 rounded-full bg-success animate-pulse" />
              <span className="text-[10px] text-base-content/60">Green dot = CALM caught</span>
            </div>
          </div>

          {/* ── Detail panel ──────────────────────────────────────── */}
          <div className={`
            flex-shrink-0 bg-base-200 border-l border-base-300
            transition-all duration-200 overflow-hidden
            ${selected ? 'w-[320px]' : 'w-0'}
          `}>
            {selected && (
              <DetailPanel event={selected} onClose={() => setSelected(null)} />
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
