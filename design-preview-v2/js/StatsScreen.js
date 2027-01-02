// StatsScreen.js — risk estimate statistics screen (Command Center restyle)
//
// Same data + behaviour as before (/api/preview/data/stats?range=…, SPC / NWS
// tab split, status filter, maintenance-window rows, local-time footnote);
// only the layout and skin changed to the "04 Stats" sheet of the handoff.

function StatsScreen({ T, tk }) {
  const isMobile = useIsMobile();
  const [tab, setTab] = React.useState('spc');
  const [range, setRange] = React.useState('30d');
  const [filter, setFilter] = React.useState('All');
  const [liveStats, setLiveStats] = React.useState(null);
  const [statsLoading, setStatsLoading] = React.useState(true);
  const [statsError, setStatsError] = React.useState(false);

  React.useEffect(() => {
    setStatsLoading(true);
    setStatsError(false);
    setLiveStats(null);
    fetch(`/api/preview/data/stats?range=${range}`)
      .then(r => r.ok ? r.json() : null)
      .then(d => { if (d) setLiveStats(d); else setStatsError(true); })
      .catch(() => setStatsError(true))
      .finally(() => setStatsLoading(false));
  }, [range]);

  // ── status vocabulary (validation colours from the CC token sheet) ──────
  const status = {
    caught:      { c: CC.caught, bg: CC.caughtBg, name: 'Caught' },
    near:        { c: CC.near,   bg: CC.nearBg,   name: 'Near miss' },
    missed:      { c: CC.missed, bg: CC.missedBg, name: 'Missed' },
    predicted:   { c: CC.caught, bg: CC.caughtBg, name: 'Predicted' },
    maint:       { c: CC.muted,  bg: 'rgba(107,114,128,.14)', name: 'Maintenance' },
    maintenance: { c: CC.muted,  bg: 'rgba(107,114,128,.14)', name: 'Under maintenance' },
  };
  const hlColor = (hl) => hl === 'good' ? CC.good : hl === 'warn' ? CC.warn : hl === 'bad' ? CC.missed : CC.text2;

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
    } catch { return { date: iso.slice(0, 10), time: '' }; }
  };

  const allRows = tab === 'spc' ? spcRows : nwsRows;
  const rows = filter === 'All' ? allRows : allRows.filter(r => r.st === filter);
  const stats = tab === 'spc' ? spcStats : nwsStats;
  const total = tab === 'spc' ? spcTotal : nwsTotal;

  // ── Archive coverage ───────────────────────────────────────────────────────
  // The backend reports how much of the selected window the stored records
  // actually cover. When a chunk is missing, a rate computed over what is left
  // is still labelled "30d"/"90d"/"YTD", which overstates the sample — so say
  // so, and don't print the headline rate as if it stood for the whole period.
  // This clears itself: once the archive is refilled, `complete` goes true and
  // every trace of the notice disappears.
  const coverage = (liveStats && liveStats[tab] && liveStats[tab].coverage) || null;
  const coverageShort = !!(coverage && coverage.complete === false && coverage.largest_gap_days > 0);
  const fmtDay = iso => {
    if (!iso) return '—';
    const d = new Date(iso + 'T00:00:00Z');
    return isNaN(d) ? iso : d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
  };
  const rangeLabel = ({ '7d': 'last 7 days', '30d': 'last 30 days', '90d': 'last 90 days', YTD: 'year to date' })[range] || range;

  // ── metric card: eyebrow / mono 34 / 3px bar (growX stagger) ────────────
  const barPct = (s) => {
    if (s.kind === 'pct') { const n = parseFloat(String(s.v)); return isNaN(n) ? 0 : Math.max(0, Math.min(100, n)); }
    if (typeof s.v === 'number' && total > 0) return Math.min(100, s.v / total * 100);
    return typeof s.v === 'number' && s.v > 0 ? 100 : 0;
  };
  const isHeadline = (s) => s.k === 'Detection rate' || s.k === 'Prediction rate' || s.k === 'Risk estimate rate';
  // `partial` marks a rate whose window is only partly covered by the archive:
  // the number is still true of the records held, so it stays visible, but it is
  // shown in muted type with a "partial period" footnote rather than in the
  // confident headline treatment that implies a full 30/90/YTD sample.
  const MetricCard = ({ s, i, partial = false }) => {
    const color = partial ? CC.text2 : (s.hl ? hlColor(s.hl) : CC.fg);
    const bar = partial ? CC.border2 : (s.hl ? hlColor(s.hl) : CC.text2);
    const head = isHeadline(s) && !partial;
    return (
      <CCGlass radius={14} padding="16px 18px" style={{ border: `1px solid ${head ? 'rgba(74,222,128,.4)' : CC.divider}`, minWidth: 0 }}>
        <CCEyebrow size={10} spacing=".1em" style={{ fontWeight: 600, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{s.k}</CCEyebrow>
        <div style={{ fontFamily: CC.mono, fontSize: isMobile ? 28 : 34, fontWeight: 600, marginTop: 10, letterSpacing: '-.03em', lineHeight: 1.1, color, whiteSpace: 'nowrap' }}>{s.v}</div>
        <CCBar pct={barPct(s)} color={bar} delay={0.5 + i * 0.1} glow={head} style={{ marginTop: 12 }} />
        {partial && <div style={{ fontSize: 10, color: CC.warn, marginTop: 6, letterSpacing: '.04em' }}>partial period</div>}
      </CCGlass>
    );
  };

  // ── status pill: tinted, 5px dot ────────────────────────────────────────
  const StatusPill = ({ k }) => {
    const s = status[k] || status.caught;
    return (
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '3px 9px', borderRadius: 999, background: s.bg, color: s.c, fontSize: 11, fontWeight: 600, lineHeight: 1.35, maxWidth: '100%', boxSizing: 'border-box' }}>
        <span style={{ width: 5, height: 5, borderRadius: '50%', background: s.c, flexShrink: 0 }} />{s.name}
      </span>
    );
  };

  const NearestPrediction = ({ p, st }) => {
    if (st === 'maintenance') return <div style={{ color: CC.muted, fontSize: 12, fontStyle: 'italic', lineHeight: 1.45 }}>CALM was offline — not counted</div>;
    if (!p) return <div style={{ color: CC.muted, fontSize: 12, fontStyle: 'italic', lineHeight: 1.45 }}>No risk estimate issued</div>;
    return (
      <div style={{ fontSize: 12, lineHeight: 1.5 }}>
        <b style={{ color: ccTextColor(p.c), letterSpacing: '.02em' }}>{p.c}</b>
        <span style={{ color: CC.text2 }}> — {p.areas}</span>
        <div style={{ fontFamily: CC.mono, fontSize: 11, color: CC.muted }}>
          <span style={{ color: CC.accentFg }}>{Number(p.d).toFixed(1)} mi</span> from {tab === 'spc' ? 'report' : 'warning'}
        </div>
      </div>
    );
  };

  const leadColor = (lead) => !lead || lead === '—' ? CC.muted : lead.startsWith('+') ? CC.good : CC.accentFg;

  // ── hit matrix: one square per scored report / warning in the range ─────
  const MATRIX_CAP = 192;
  const matrixRows = allRows.slice(0, MATRIX_CAP);
  const counts = allRows.reduce((a, r) => { a[r.st] = (a[r.st] || 0) + 1; return a; }, {});
  const legend = tab === 'spc'
    ? [['caught', 'Caught'], ['near', 'Near miss'], ['missed', 'Missed'], ['maintenance', 'Maintenance']]
    : [['predicted', 'Predicted'], ['near', 'Near miss'], ['missed', 'Missed'], ['maintenance', 'Maintenance']];
  const dotColor = (st) => (status[st] || status.caught).c;
  const noun = tab === 'spc' ? 'reports' : 'warnings';
  const HitMatrix = () => (
    <CCGlass radius={14} padding="16px 18px" style={{ alignSelf: 'start' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
        <CCEyebrow size={10}>
          {statsLoading ? 'loading…' : allRows.length > MATRIX_CAP
            ? `most recent ${MATRIX_CAP} of ${allRows.length} ${noun} · ${rangeLabel}`
            : `${allRows.length} ${noun} · ${rangeLabel}`}
        </CCEyebrow>
        <CCEyebrow size={10} color={CC.text2}>1 dot = 1 {tab === 'spc' ? 'tornado' : 'warning'}</CCEyebrow>
      </div>
      {matrixRows.length === 0 ? (
        <div style={{ marginTop: 14, padding: '22px 0', textAlign: 'center', fontSize: 12, color: CC.muted }}>{statsLoading ? 'Scoring…' : `No ${noun} in this range.`}</div>
      ) : (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(16, 1fr)', gap: 6, marginTop: 14 }}>
          {matrixRows.map((r, i) => (
            <div key={i} title={`${(status[r.st] || status.caught).name} · ${tab === 'spc' ? r.loc : r.area}`}
              style={{ aspectRatio: '1', borderRadius: 3, background: dotColor(r.st), animation: `pop .4s ${(0.5 + i * 0.02).toFixed(2)}s both` }} />
          ))}
        </div>
      )}
      <div style={{ display: 'flex', gap: 16, marginTop: 14, fontSize: 11, color: CC.text2, flexWrap: 'wrap' }}>
        {legend.filter(([k]) => k !== 'maintenance' || counts[k]).map(([k, l]) => (
          <span key={k} style={{ whiteSpace: 'nowrap' }}>
            <span style={{ display: 'inline-block', width: 8, height: 8, borderRadius: 2, background: dotColor(k), marginRight: 6, verticalAlign: 'middle' }} />
            {l} <CCMono>{counts[k] || 0}</CCMono>
          </span>
        ))}
      </div>
    </CCGlass>
  );

  // ── validation table ────────────────────────────────────────────────────
  // minmax(0, …) on every fr track: a grid item's default min-width is `auto`,
  // so a long cell (the maintenance note, a wide status pill) would otherwise
  // overflow its track and bleed into the neighbouring column.
  const spcCols = '130px minmax(0, 1fr) 44px 136px minmax(0, 1.6fr) minmax(0, 1.3fr)';
  const nwsCols = '130px minmax(0, 1.3fr) 50px 136px 100px minmax(0, 1.8fr)';
  const headStyle = { display: 'grid', gap: 14, padding: '12px 18px', background: 'rgba(30,42,58,.4)', fontSize: 10, fontWeight: 700, letterSpacing: '.1em', textTransform: 'uppercase', color: CC.muted };
  const rowStyle = (last) => ({ display: 'grid', gap: 14, padding: '12px 18px', borderBottom: last ? 'none' : `1px solid ${CC.divider}`, fontSize: 12, alignItems: 'center', color: CC.text3, overflowWrap: 'anywhere' });
  const IssuedCell = ({ iso }) => { const f = fmtIso(iso); return <div style={{ fontFamily: CC.mono, color: CC.text2, lineHeight: 1.45 }}><div>{f.date}</div><div style={{ fontSize: 11, color: CC.muted }}>{f.time}</div></div>; };
  const Empty = () => <div style={{ padding: '28px 16px', textAlign: 'center', fontSize: 13, color: CC.muted }}>{statsLoading ? 'Scoring…' : 'No records for this filter.'}</div>;

  const Table = () => (
    <CCGlass radius={14} padding={0} style={{ overflow: isMobile ? 'visible' : 'hidden', display: 'flex', flexDirection: 'column', minWidth: 0 }}>
      {isMobile ? (
        <div>
          {rows.length === 0 && <Empty />}
          {rows.map((r, i) => {
            const f = fmtIso(r.iso);
            return (
              <div key={i} style={{ padding: '12px 14px', borderBottom: i === rows.length - 1 ? 'none' : `1px solid ${CC.divider}` }}>
                <div style={{ display: 'flex', gap: 10, fontSize: 11, color: CC.text2, fontFamily: CC.mono, flexWrap: 'wrap', marginBottom: 4 }}>
                  <span>{f.date} · {f.time}</span>
                  {tab === 'spc' && <span>{r.ef}</span>}
                  {tab === 'nws' && r.state && <span>{r.state}</span>}
                  {tab === 'nws' && <span style={{ color: leadColor(r.lead), fontWeight: 600 }}>Lead {r.lead}</span>}
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 10, marginBottom: 6 }}>
                  <div style={{ fontSize: 13, fontWeight: 500, color: CC.fg }}>{tab === 'spc' ? r.loc : r.area}</div>
                  <StatusPill k={r.st} />
                </div>
                <NearestPrediction p={r.pred} st={r.st} />
                {tab === 'spc' && r.note && <div style={{ marginTop: 6, fontSize: 11, color: CC.muted, lineHeight: 1.45 }}>▸ {r.note}</div>}
              </div>
            );
          })}
        </div>
      ) : tab === 'spc' ? (
        <div>
          <div style={{ ...headStyle, gridTemplateColumns: spcCols }}>
            <div>Issued</div><div>Location</div><div>EF</div><div>Status</div><div>Nearest risk estimate</div><div>Comments</div>
          </div>
          {rows.length === 0 && <Empty />}
          {rows.map((r, i) => (
            <div key={i} style={{ ...rowStyle(i === rows.length - 1), gridTemplateColumns: spcCols, alignItems: 'start' }}>
              <IssuedCell iso={r.iso} />
              <div style={{ fontWeight: 500, color: CC.fg }}>{r.loc}</div>
              <div style={{ fontFamily: CC.mono, color: CC.text2 }}>{r.ef}</div>
              <div><StatusPill k={r.st} /></div>
              <div><NearestPrediction p={r.pred} st={r.st} /></div>
              <div style={{ color: CC.text2, lineHeight: 1.45 }}>▸ {r.note}</div>
            </div>
          ))}
        </div>
      ) : (
        <div>
          <div style={{ ...headStyle, gridTemplateColumns: nwsCols }}>
            <div>Issued</div><div>Area</div><div>State</div><div>Status</div><div>Lead time</div><div>Nearest risk estimate</div>
          </div>
          {rows.length === 0 && <Empty />}
          {rows.map((r, i) => (
            <div key={i} style={{ ...rowStyle(i === rows.length - 1), gridTemplateColumns: nwsCols, alignItems: 'start' }}>
              <IssuedCell iso={r.iso} />
              <div style={{ fontWeight: 500, color: CC.fg, lineHeight: 1.45 }}>{r.area}</div>
              <div style={{ fontFamily: CC.mono, color: CC.text2 }}>{r.state}</div>
              <div><StatusPill k={r.st} /></div>
              <div style={{ fontFamily: CC.mono, fontWeight: 600, color: leadColor(r.lead) }}>{r.lead}</div>
              <div><NearestPrediction p={r.pred} st={r.st} /></div>
            </div>
          ))}
        </div>
      )}
    </CCGlass>
  );

  const filterOptions = tab === 'spc'
    ? [{ value: 'All', label: 'All' }, { value: 'caught', label: 'Caught' }, { value: 'near', label: 'Near miss' }, { value: 'missed', label: 'Missed' }, { value: 'maintenance', label: 'Maintenance' }]
    : [{ value: 'All', label: 'All' }, { value: 'predicted', label: 'Flagged early' }, { value: 'near', label: 'Near miss' }, { value: 'missed', label: 'Missed' }, { value: 'maintenance', label: 'Maintenance' }];

  return (
    <div style={{ position: 'absolute', inset: 0, background: CC.bg, overflow: 'auto', fontFamily: CC.sans, color: CC.fg }}>
      <div style={{ position: 'relative', minHeight: '100%' }}>
        <CCBackdrop glows={[
          { x: '20%', y: '10%', w: '50%', h: '40%', color: 'rgba(74,222,128,.08)' },
          { x: '90%', y: '90%', w: '50%', h: '50%', color: 'rgba(59,130,246,.14)' },
        ]} />

        <div style={{ position: 'relative', maxWidth: 1440, margin: '0 auto', padding: isMobile ? '68px 14px 100px' : '100px 72px 60px', boxSizing: 'border-box' }}>

          {/* header */}
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: isMobile ? 'stretch' : 'flex-end', gap: 16, flexDirection: isMobile ? 'column' : 'row', animation: 'rise .7s ease-out both' }}>
            <div style={{ minWidth: 0 }}>
              <CCEyebrow size={11} spacing=".16em">Risk estimate statistics</CCEyebrow>
              <div style={{ fontSize: isMobile ? 26 : 38, fontWeight: 700, letterSpacing: '-.02em', lineHeight: 1.1, marginTop: 6 }}>How accurate are our tornado forecasts?</div>
              <div style={{ fontSize: 14, color: CC.text2, marginTop: 8, maxWidth: 640, lineHeight: 1.55 }}>
                CALM's risk estimates matched against <b style={{ color: '#e5e7eb' }}>SPC tornado storm reports</b> and <b style={{ color: '#e5e7eb' }}>NWS tornado warnings</b>. Numbers update nightly.
              </div>
            </div>
            <CCSegmented pad={3} value={range} onChange={setRange} style={{ flexShrink: 0, borderRadius: 10, width: isMobile ? '100%' : undefined, boxSizing: 'border-box' }}
              options={[{ value: '7d', label: '7d' }, { value: '30d', label: '30d' }, { value: '90d', label: '90d' }, { value: 'YTD', label: 'YTD' }]} />
          </div>

          {/* tabs */}
          <div style={{ display: 'flex', borderBottom: `1px solid ${CC.divider}`, marginTop: isMobile ? 20 : 34, animation: 'rise .7s .1s ease-out both' }}>
            {[
              { v: 'spc', l: 'SPC Ground Truth', sub: statsLoading ? 'loading…' : `${spcTotal} confirmed tornadoes` },
              { v: 'nws', l: 'NWS Warnings',     sub: statsLoading ? 'loading…' : `${nwsTotal} official warnings` },
            ].map(t => {
              const on = tab === t.v;
              return (
                <div key={t.v} onClick={() => { setTab(t.v); setFilter('All'); }} style={{ padding: isMobile ? '10px 12px 12px' : '10px 20px 12px', cursor: 'pointer', userSelect: 'none', borderBottom: `2px solid ${on ? CC.accent : 'transparent'}`, marginBottom: -1, flex: isMobile ? 1 : 'none' }}>
                  <div style={{ fontSize: 14, fontWeight: 600, color: on ? CC.fg : CC.muted }}>{t.l}</div>
                  <div style={{ fontSize: 11, color: CC.muted, fontFamily: CC.mono, marginTop: 2 }}>{t.sub}</div>
                </div>
              );
            })}
          </div>

          {statsError && (
            <CCTile radius={12} padding="12px 16px" style={{ marginTop: 16, fontSize: 12, color: CC.dangerSoft, border: `1px solid ${ccAlpha(CC.danger, .35)}` }}>
              Couldn't load statistics for this range — showing empty counts. Try another range or reload.
            </CCTile>
          )}

          {tab === 'nws' && (
            <CCTile radius={12} padding="14px 18px" style={{ marginTop: 20, fontSize: 13, lineHeight: 1.55, color: CC.text3 }}>
              A warning is counted as <b style={{ color: CC.fg }}>flagged early</b> if CALM identified elevated risk within 30 miles and 2 hours before the warning. <span style={{ color: CC.accentFg, fontWeight: 600 }}>Lead time</span> shows how many minutes before the NWS issued its warning that CALM first flagged the area.
            </CCTile>
          )}

          {coverageShort && (
            <CCTile radius={12} padding="14px 18px" style={{ marginTop: 20, fontSize: 13, lineHeight: 1.6, color: CC.text3, border: `1px solid ${ccAlpha(CC.warn, .35)}`, background: ccAlpha(CC.warn, .07) }}>
              <CCEyebrow size={10} color={CC.warn} style={{ marginBottom: 6 }}>{noun === 'warnings' ? 'Warning history incomplete' : 'Report history incomplete'}</CCEyebrow>
              Our archive of {noun === 'warnings' ? 'official NWS tornado warnings' : 'SPC storm reports'} is missing up to{' '}
              <b style={{ color: CC.fg }}>{coverage.largest_gap_days} days</b> of this period following a data loss on our side.
              The records we still hold run from <CCMono size={12} color={CC.fg}>{fmtDay(coverage.first)}</CCMono> to{' '}
              <CCMono size={12} color={CC.fg}>{fmtDay(coverage.last)}</CCMono>, so the figures below are drawn from a
              shorter span than the {rangeLabel} label suggests and are not representative of the whole period.
              {tab === 'nws' && ' SPC ground truth on the other tab is unaffected and complete.'}
            </CCTile>
          )}

          {/* metric cards */}
          <div style={{ display: 'grid', gridTemplateColumns: isMobile ? 'repeat(2, minmax(0, 1fr))' : `repeat(${stats.length}, minmax(0, 1fr))`, gap: 10, marginTop: 20, animation: 'rise .8s .2s ease-out both' }}>
            {stats.map((s, i) => <MetricCard key={s.k} s={s} i={i} partial={coverageShort && s.kind === 'pct'} />)}
          </div>

          {/* filter + count */}
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, marginTop: 20, flexWrap: 'wrap', animation: 'rise .8s .3s ease-out both' }}>
            <CCSegmented pad={3} value={filter} onChange={setFilter} options={filterOptions} style={{ borderRadius: 10, maxWidth: '100%', overflowX: 'auto' }} />
            <CCMono size={12} color={CC.muted}>
              {statsLoading ? 'loading…' : `${rows.length} shown · ${total} scored ${noun}`}
            </CCMono>
          </div>

          {/* hit matrix + table */}
          <div style={{ display: 'grid', gridTemplateColumns: isMobile ? '1fr' : '400px minmax(0, 1fr)', gap: 14, marginTop: 14, alignItems: 'start', animation: 'rise .8s .4s ease-out both' }}>
            <HitMatrix />
            <Table />
          </div>

          {/* footnotes */}
          <div style={{ marginTop: 18, display: 'flex', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap', fontSize: 11, color: CC.muted, lineHeight: 1.5 }}>
            <div style={{ maxWidth: 720 }}>
              {tab === 'spc'
                ? <React.Fragment><b style={{ color: CC.text2 }}>Caught</b> = a CALM risk estimate within 30 mi of the SPC report · <b style={{ color: CC.text2 }}>Near miss</b> = within 75 mi · <b style={{ color: CC.text2 }}>Missed</b> = none nearby. Reports that fell inside a declared CALM maintenance window are listed as <b style={{ color: CC.text2 }}>Under maintenance</b> and excluded from every rate.</React.Fragment>
                : <React.Fragment><b style={{ color: CC.text2 }}>Predicted</b> = CALM flagged the area within 30 mi and up to 2 h before the warning · <b style={{ color: CC.text2 }}>Near miss</b> = within 75 mi · <b style={{ color: CC.text2 }}>Missed</b> = none nearby. Successive updates for the same storm are collapsed. Warnings issued during a declared CALM maintenance window are listed as <b style={{ color: CC.text2 }}>Under maintenance</b> and excluded from every rate.</React.Fragment>}
            </div>
            <CCMono size={11} color={CC.muted} style={{ whiteSpace: 'nowrap' }}>Times shown in your local timezone ({tzAbbr}) · source: NOAA/SPC + NWS Alerts API</CCMono>
          </div>
        </div>
      </div>
    </div>
  );
}
Object.assign(window, { StatsScreen });
