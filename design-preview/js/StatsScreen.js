// StatsScreen.js — risk estimate statistics screen

function StatsScreen({ T, tk }) {
  const isMobile = useIsMobile();
  const accent = T.accent;
  const [tab, setTab] = React.useState('spc');
  const [range, setRange] = React.useState('30d');
  const [filter, setFilter] = React.useState('All');
  const [liveStats, setLiveStats] = React.useState(null);
  const [statsLoading, setStatsLoading] = React.useState(true);

  React.useEffect(() => {
    setStatsLoading(true);
    setLiveStats(null);
    fetch(`/api/preview/data/stats?range=${range}`)
      .then(r => r.ok ? r.json() : null)
      .then(d => { if (d) setLiveStats(d); })
      .catch(() => {})
      .finally(() => setStatsLoading(false));
  }, [range]);

  const status = {
    caught:    { fg: '#2e6b4a', bg: '#dfeee4', name: 'Caught' },
    near:      { fg: '#8a6b1c', bg: '#f3ead0', name: 'Near miss' },
    missed:    { fg: '#a0392b', bg: '#f3d9d3', name: 'Missed' },
    predicted: { fg: '#2e6b4a', bg: '#dfeee4', name: 'Predicted' },
    maint:       { fg: '#6a6a60', bg: '#ececdf', name: 'Maintenance' },
    maintenance: { fg: '#6a6a60', bg: '#ececdf', name: 'Under maintenance' },
  };
  const conf = { EXTREME: '#a0392b', HIGH: '#c4463b', MODERATE: '#d97a3a', LOW: '#b5912a' };

  const MOCK_SPC_STATS = [
    { k: 'SPC tornadoes', v: 0, kind: 'num' },
    { k: 'Caught (≤30 mi)', v: 0, kind: 'num', hl: 'good' },
    { k: 'Near miss (≤75 mi)', v: 0, kind: 'num', hl: 'warn' },
    { k: 'Missed', v: 0, kind: 'num', hl: 'bad' },
    { k: 'Detection rate', v: '—', kind: 'pct', hl: 'good' },
    { k: 'Coverage rate', v: '—', kind: 'pct', hl: 'good' },
  ];
  const MOCK_NWS_STATS = [
    { k: 'NWS tornado warnings', v: 0, kind: 'num' },
    { k: 'Predicted (≤30 mi)', v: 0, kind: 'num', hl: 'good' },
    { k: 'Near miss (≤75 mi)', v: 0, kind: 'num', hl: 'warn' },
    { k: 'Missed', v: 0, kind: 'num', hl: 'bad' },
    { k: 'Risk estimate rate', v: '—', kind: 'pct', hl: 'good' },
    { k: 'Avg lead time vs NWS', v: '—', kind: 'pct', hl: 'good' },
  ];

  const spcStats = liveStats ? liveStats.spc.stats  : MOCK_SPC_STATS;
  const spcRows  = liveStats ? liveStats.spc.rows   : [];
  const nwsStats = liveStats ? liveStats.nws.stats  : MOCK_NWS_STATS;
  const nwsRows  = liveStats ? liveStats.nws.rows   : [];
  const spcTotal = liveStats ? liveStats.spc.total  : 0;
  const nwsTotal = liveStats ? liveStats.nws.total  : 0;

  const userTz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const tzAbbr = (() => {
    try {
      const s = new Intl.DateTimeFormat('en-US', { timeZoneName: 'short', timeZone: userTz }).format(new Date());
      return s.split(' ').pop();
    } catch { return 'Local'; }
  })();
  const fmtIso = (iso) => {
    if (!iso) return { date: '—', time: '—' };
    try {
      const d = new Date(iso);
      const date = d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: userTz });
      const time = d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZone: userTz });
      return { date, time };
    } catch { return { date: iso.slice(0,10), time: '' }; }
  };

  const StatCard = ({ s }) => {
    const hlColor = s.hl === 'good' ? '#2e6b4a' : s.hl === 'warn' ? '#c47c2b' : s.hl === 'bad' ? accent : T.fg;
    return (
      <div style={{ background: T.card, border: `1px solid ${T.divider}`, borderRadius: 14, padding: '16px 18px', display: 'flex', flexDirection: 'column', gap: 10, minHeight: 96 }}>
        <div style={{ fontSize: 11, fontWeight: 600, color: T.muted, letterSpacing: 0.6, textTransform: 'uppercase' }}>{s.k}</div>
        <div style={{ fontSize: 32, fontWeight: 500, letterSpacing: -0.8, color: hlColor, fontFamily: '"IBM Plex Mono", ui-monospace, monospace', lineHeight: 1 }}>{s.v}</div>
      </div>
    );
  };

  const StatusPill = ({ k }) => {
    const s = status[k] || status.caught;
    return (
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '4px 10px', borderRadius: 999, background: s.bg, color: s.fg, fontSize: 11, fontWeight: 600, whiteSpace: 'nowrap' }}>
        <span style={{ width: 6, height: 6, borderRadius: '50%', background: s.fg }} />{s.name}
      </span>
    );
  };

  const NearestPrediction = ({ p, st }) => {
    if (st === 'maintenance') return <span style={{ color: T.muted, fontSize: 12, fontStyle: 'italic' }}>CALM was offline — not counted</span>;
    if (!p) return <span style={{ color: T.muted, fontSize: 12, fontStyle: 'italic' }}>No risk estimate issued</span>;
    return (
      <div style={{ fontSize: 12, lineHeight: 1.5 }}>
        <span style={{ fontWeight: 700, color: conf[p.c], letterSpacing: 0.3 }}>{p.c}</span>
        <span style={{ color: T.mutedStrong }}> — {p.areas}</span>
        <div style={{ marginTop: 4, fontFamily: '"IBM Plex Mono", ui-monospace, monospace', fontSize: 11, color: T.muted }}>
          <span style={{ color: accent }}>{p.d.toFixed(1)} mi</span> from {tab === 'spc' ? 'report' : 'warning'}
        </div>
      </div>
    );
  };

  const Segmented = ({ value, onChange, options }) => (
    <div style={{ display: 'inline-flex', background: T.soft, borderRadius: 10, padding: 3, border: `1px solid ${T.divider}` }}>
      {options.map(o => (
        <div key={o.v} onClick={() => onChange(o.v)} style={{
          padding: '7px 14px', fontSize: 12, fontWeight: 600, borderRadius: 7, cursor: 'pointer',
          background: value === o.v ? T.card : 'transparent',
          color: value === o.v ? T.fg : T.muted,
          boxShadow: value === o.v ? '0 1px 2px rgba(0,0,0,0.05)' : 'none',
          transition: 'all 0.12s',
        }}>{o.l}</div>
      ))}
    </div>
  );

  const allRows = tab === 'spc' ? spcRows : nwsRows;
  const rows = filter === 'All' ? allRows : allRows.filter(r => r.st === filter);
  const stats = tab === 'spc' ? spcStats : nwsStats;

  return (
    <div style={{ position: 'absolute', inset: 0, background: T.bg, overflow: 'auto', fontFamily: tk.typeface, color: T.fg, paddingTop: isMobile ? 68 : 90 }}>
      <div style={{ maxWidth: 1280, margin: '0 auto', padding: isMobile ? '12px 14px 80px' : '20px 32px 60px' }}>
        <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 16, marginBottom: 20, flexWrap: 'wrap' }}>
          <div style={{ flex: '1 1 280px', minWidth: 0 }}>
            <div style={{ fontSize: 11, fontWeight: 700, color: T.muted, letterSpacing: 1, textTransform: 'uppercase', marginBottom: 6 }}>Risk estimate statistics</div>
            <div style={{ fontSize: isMobile ? 20 : 34, fontWeight: 500, letterSpacing: -0.8, lineHeight: 1.1, marginBottom: 8 }}>How accurate are our tornado forecasts?</div>
            <div style={{ fontSize: 14, color: T.mutedStrong, lineHeight: 1.55, maxWidth: 680 }}>
              Accuracy metrics from CALM's risk estimates matched against <span style={{ color: T.fg, fontWeight: 600 }}>SPC tornado storm reports</span> and <span style={{ color: T.fg, fontWeight: 600 }}>NWS tornado warnings</span>. Numbers update nightly.
            </div>
          </div>
          <div style={{ display: 'flex', gap: 10, flexShrink: 0 }}>
            <Segmented value={range} onChange={setRange} options={[{ v: '7d', l: '7d' }, { v: '30d', l: '30d' }, { v: '90d', l: '90d' }, { v: 'YTD', l: 'YTD' }]} />
          </div>
        </div>

        <div style={{ display: 'flex', gap: 0, borderBottom: `1px solid ${T.divider}`, marginBottom: 24 }}>
          {[
            { v: 'spc', l: 'SPC Ground Truth', sub: statsLoading ? 'loading…' : `${spcTotal} confirmed tornadoes` },
            { v: 'nws', l: 'NWS Warnings',     sub: statsLoading ? 'loading…' : `${nwsTotal} official warnings` },
          ].map(t => (
            <div key={t.v} onClick={() => setTab(t.v)} style={{ padding: '12px 20px 14px', cursor: 'pointer', borderBottom: `2px solid ${tab === t.v ? accent : 'transparent'}`, marginBottom: -1 }}>
              <div style={{ fontSize: 14, fontWeight: 600, color: tab === t.v ? T.fg : T.muted, marginBottom: 2 }}>{t.l}</div>
              <div style={{ fontSize: 11, color: T.muted, fontFamily: '"IBM Plex Mono", ui-monospace, monospace' }}>{t.sub}</div>
            </div>
          ))}
        </div>

        {tab === 'nws' && (
          <div style={{ background: T.soft, border: `1px solid ${T.divider}`, borderRadius: 12, padding: '16px 18px', marginBottom: 24, fontSize: 13, lineHeight: 1.55, color: T.mutedStrong }}>
            A warning is counted as <b style={{ color: T.fg }}>flagged early</b> if CALM identified elevated risk within 30 miles and 2 hours before the warning. <span style={{ color: accent, fontWeight: 600 }}>Lead time</span> shows how many minutes before the NWS issued its warning that CALM first flagged the area.
          </div>
        )}

        <div style={{ display: 'grid', gridTemplateColumns: isMobile ? 'repeat(2, 1fr)' : `repeat(${stats.length}, minmax(0, 1fr))`, gap: 10, marginBottom: 24 }}>
          {stats.map(s => <StatCard key={s.k} s={s} />)}
        </div>

        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 16, marginBottom: 14, flexWrap: 'wrap' }}>
          <Segmented value={filter} onChange={setFilter} options={
            tab === 'spc'
              ? [{ v: 'All', l: 'All' }, { v: 'caught', l: 'Caught' }, { v: 'near', l: 'Near miss' }, { v: 'missed', l: 'Missed' }, { v: 'maintenance', l: 'Maintenance' }]
              : [{ v: 'All', l: 'All' }, { v: 'predicted', l: 'Flagged early' }, { v: 'near', l: 'Near miss' }, { v: 'missed', l: 'Missed' }, { v: 'maintenance', l: 'Maintenance' }]
          } />
          <div style={{ fontSize: 12, color: T.muted, fontFamily: '"IBM Plex Mono", ui-monospace, monospace' }}>
            {statsLoading ? 'loading…' : `${rows.length} shown · ${tab === 'spc' ? spcTotal : nwsTotal} scored ${tab === 'spc' ? 'reports' : 'warnings'}`}
          </div>
        </div>

        <div style={{ background: T.card, border: `1px solid ${T.divider}`, borderRadius: 14, overflow: isMobile ? 'visible' : 'hidden' }}>
          {isMobile ? (
            <div>
              {rows.length === 0 && (
                <div style={{ padding: '28px 16px', textAlign: 'center', fontSize: 13, color: T.muted }}>No records for this filter.</div>
              )}
              {rows.map((r, i) => {
                const f = fmtIso(r.iso);
                const leadColor = tab === 'nws' ? (r.lead && r.lead.startsWith('+') ? '#2e6b4a' : r.lead === '—' ? T.muted : accent) : null;
                return (
                  <div key={i} style={{ padding: '12px 14px', borderBottom: i === rows.length - 1 ? 'none' : `1px solid ${T.dividerSoft}` }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 6 }}>
                      <div style={{ fontSize: 13, fontWeight: 600, color: T.fg }}>{tab === 'spc' ? r.loc : r.area}</div>
                      <StatusPill k={r.st} />
                    </div>
                    <div style={{ display: 'flex', gap: 10, fontSize: 11, color: T.muted, fontFamily: '"IBM Plex Mono", ui-monospace, monospace', marginBottom: 6, flexWrap: 'wrap' }}>
                      <span>{f.date}</span>
                      <span>{f.time}</span>
                      {tab === 'spc' && <span>EF: {r.ef}</span>}
                      {tab === 'nws' && r.state && <span>{r.state}</span>}
                      {tab === 'nws' && <span style={{ color: leadColor, fontWeight: 600 }}>Lead: {r.lead}</span>}
                    </div>
                    <NearestPrediction p={r.pred} st={r.st} />
                  </div>
                );
              })}
            </div>
          ) : tab === 'spc' ? (
            <div>
              <div style={{ display: 'grid', gridTemplateColumns: '160px 1fr 70px 110px 1.8fr 1.4fr', gap: 16, padding: '14px 20px', background: T.soft, borderBottom: `1px solid ${T.divider}`, fontSize: 10, fontWeight: 700, color: T.muted, letterSpacing: 0.8, textTransform: 'uppercase' }}>
                <div>Issued</div><div>Location</div><div>EF</div><div>Status</div><div>Nearest risk estimate</div><div>Comments</div>
              </div>
              {rows.map((r, i) => (
                <div key={i} style={{ display: 'grid', gridTemplateColumns: '160px 1fr 70px 110px 1.8fr 1.4fr', gap: 16, padding: '14px 20px', borderBottom: i === rows.length - 1 ? 'none' : `1px solid ${T.dividerSoft}`, fontSize: 12, color: T.mutedStrong, alignItems: 'start', fontFamily: '"IBM Plex Mono", ui-monospace, monospace' }}>
                  {(() => { const f = fmtIso(r.iso); return <div style={{ lineHeight: 1.5 }}><div>{f.date}</div><div style={{ fontSize: 11, color: T.muted }}>{f.time}</div></div>; })()}
                  <div style={{ fontFamily: tk.typeface, color: T.fg, fontWeight: 500 }}>{r.loc}</div>
                  <div>{r.ef}</div>
                  <div><StatusPill k={r.st} /></div>
                  <div style={{ fontFamily: tk.typeface }}><NearestPrediction p={r.pred} st={r.st} /></div>
                  <div style={{ fontFamily: tk.typeface, color: T.mutedStrong, lineHeight: 1.45 }}>▸ {r.note}</div>
                </div>
              ))}
            </div>
          ) : (
            <div>
              <div style={{ display: 'grid', gridTemplateColumns: '160px 1.3fr 60px 120px 110px 2.2fr', gap: 16, padding: '14px 20px', background: T.soft, borderBottom: `1px solid ${T.divider}`, fontSize: 10, fontWeight: 700, color: T.muted, letterSpacing: 0.8, textTransform: 'uppercase' }}>
                <div>Issued</div><div>Area</div><div>State</div><div>Status</div><div>Lead time</div><div>Nearest risk estimate</div>
              </div>
              {rows.map((r, i) => {
                const leadColor = r.lead.startsWith('+') ? '#2e6b4a' : r.lead === '—' ? T.muted : accent;
                return (
                  <div key={i} style={{ display: 'grid', gridTemplateColumns: '160px 1.3fr 60px 120px 110px 2.2fr', gap: 16, padding: '14px 20px', borderBottom: i === rows.length - 1 ? 'none' : `1px solid ${T.dividerSoft}`, fontSize: 12, color: T.mutedStrong, alignItems: 'start' }}>
                    {(() => { const f = fmtIso(r.iso); return <div style={{ fontFamily: '"IBM Plex Mono", ui-monospace, monospace', lineHeight: 1.5 }}><div>{f.date}</div><div style={{ fontSize: 11, color: T.muted }}>{f.time}</div></div>; })()}
                    <div style={{ color: T.fg, fontWeight: 500, lineHeight: 1.45 }}>{r.area}</div>
                    <div style={{ fontFamily: '"IBM Plex Mono", ui-monospace, monospace' }}>{r.state}</div>
                    <div><StatusPill k={r.st} /></div>
                    <div style={{ fontFamily: '"IBM Plex Mono", ui-monospace, monospace', fontWeight: 600, color: leadColor }}>{r.lead}</div>
                    <div><NearestPrediction p={r.pred} st={r.st} /></div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
        <div style={{ marginTop: 18, fontSize: 11, color: T.muted, fontFamily: '"IBM Plex Mono", ui-monospace, monospace', textAlign: 'right' }}>
          Times shown in your local timezone ({tzAbbr}) · source: NOAA/SPC + NWS Alerts API
        </div>
      </div>
    </div>
  );
}
Object.assign(window, { StatsScreen });
