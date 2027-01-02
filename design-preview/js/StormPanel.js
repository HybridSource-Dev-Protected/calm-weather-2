// StormPanel.js — predictions/alerts sidebar panel
//
// Mobile (2026-08-15 QOL redesign): a 3-snap bottom sheet (peek / half / full)
// with a unified severity-sorted threat list (ML + NWS interleaved, source
// badges) behind compact segment pills All · ML · NWS · ★. The old 3-tab
// layout landed users on "Risk Estimates: 0" while alerts hid one tab over.
// Desktop keeps the original tabs + layout untouched.

function StormPanel({ T, tk, setScreen, setSelected, selected, livePredictions = [], liveAlerts = [], liveDataSource = 'mock', scanMeta = {}, onInspect, onCollapse, onHeightChange, alertFilters = null }) {
  const accent = T.accent;
  const isMobile = useIsMobile();
  const [collapsed, setCollapsed] = React.useState(false);          // desktop-bottom collapse (legacy)
  const [sheet, setSheet] = React.useState('half');                 // mobile: 'peek' | 'half' | 'full'
  const [tab, setTab] = React.useState(isMobile ? 'all' : 'predictions');
  const isLive    = liveDataSource === 'live';
  const isLoading = liveDataSource === 'loading';

  // ── Favorites state ──────────────────────────────────────────────────────
  const [favorites, setFavorites] = React.useState(() => {
    try { return JSON.parse(localStorage.getItem(FAVORITES_KEY) || '[]'); } catch { return []; }
  });
  const [favSearch, setFavSearch] = React.useState('');
  const [favResults, setFavResults] = React.useState([]);
  const [favSearching, setFavSearching] = React.useState(false);
  const favSearchRef = React.useRef(null);

  const saveFavorites = (list) => {
    setFavorites(list);
    try { localStorage.setItem(FAVORITES_KEY, JSON.stringify(list)); } catch {}
  };

  const addFavorite = (result) => {
    if (favorites.find(f => f.place_id === result.place_id)) return;
    saveFavorites([...favorites, { place_id: result.place_id, name: result.display_name.split(',').slice(0,2).join(',').trim(), lat: parseFloat(result.lat), lon: parseFloat(result.lon) }]);
    setFavSearch(''); setFavResults([]);
  };

  const removeFavorite = (place_id) => saveFavorites(favorites.filter(f => f.place_id !== place_id));

  // Debounced Nominatim search
  React.useEffect(() => {
    if (!favSearch.trim()) { setFavResults([]); return; }
    const t = setTimeout(async () => {
      setFavSearching(true);
      try {
        const r = await fetch(`https://nominatim.openstreetmap.org/search?format=json&q=${encodeURIComponent(favSearch)}&countrycodes=us&limit=5`, { headers: { 'Accept-Language': 'en' } });
        const d = await r.json();
        setFavResults(d || []);
      } catch { setFavResults([]); }
      setFavSearching(false);
    }, 500);
    return () => clearTimeout(t);
  }, [favSearch]);

  // ── Model scorecard (fetched once per panel mount, refreshed every 5 min) ─
  const [scorecard, setScorecard] = React.useState(null);
  React.useEffect(() => {
    if (!isLive) return;
    let cancelled = false;
    const load = () => {
      fetch('/api/preview/data/scorecard')
        .then(r => r.ok ? r.json() : null)
        .then(d => { if (!cancelled && d) setScorecard(d); })
        .catch(() => {});
    };
    load();
    const timer = setInterval(load, 5 * 60 * 1000);
    return () => { cancelled = true; clearInterval(timer); };
  }, [isLive]);
  const scorecard30 = scorecard && scorecard.periods && scorecard.periods.find(p => p.days === 30);

  const rawPredictions = isLive ? livePredictions : (isLoading ? [] : MOCK_PREDICTIONS);
  // Only show true ML predictions in Predictions tab; NWS-derived entries (URN IDs) belong in Alerts tab
  const predictions = rawPredictions.filter(p => p.sev !== 'low' && p.is_ml_prediction !== false);
  const nwsAlertsRaw = isLive ? liveAlerts : (isLoading ? [] : MOCK_NWS_ALERTS);
  const scanUpdating = !!(scanMeta?.scan_in_progress || scanMeta?.partial_available);
  const scanPhase = scanMeta?.partial_scan_phase || scanMeta?.scan?.phase || scanMeta?.scan_phase || 'complete';
  const partialMl = scanMeta?.counts?.partial_ml || 0;

  const sevColor = (s) => ({
    extreme: '#a0392b', high: '#e05c3a', moderate: '#d97a3a', low: '#b5912a',
    warning: '#C4463B', watch: '#d97a3a', svr: '#c9a84a', flood: '#6f9bd3',
  }[s] || T.muted);

  // ── NWS Alerts tab: type filter + severity/time sort ────────────────────
  const [nwsFilter, setNwsFilter] = React.useState('all');

  const NWS_FILTERS = [
    { key: 'all',       label: 'All' },
    { key: 'tor_warn',  label: 'TOR Warn',  color: '#C4463B' },
    { key: 'tor_watch', label: 'TOR Watch', color: '#d97a3a' },
    { key: 'svr',       label: 'Severe',    color: '#c9a84a' },
    { key: 'flood',     label: 'Flood',     color: '#6f9bd3' },
  ];

  const nwsFilterMatch = (a, key) => {
    if (key === 'all') return true;
    const lbl = (a.label || '').toLowerCase();
    if (key === 'tor_warn')  return lbl.includes('tornado warning');
    if (key === 'tor_watch') return lbl.includes('tornado watch');
    if (key === 'svr')       return lbl.includes('severe') || lbl.includes('thunderstorm');
    if (key === 'flood')     return lbl.includes('flood');
    return true;
  };

  const nwsTier = (a) => {
    const lbl = (a.label || '').toLowerCase();
    if (lbl.includes('tornado warning'))             return 6;
    if (lbl.includes('tornado watch'))               return 5;
    if (lbl.includes('severe thunderstorm warning')) return 4;
    if (lbl.includes('severe thunderstorm watch'))   return 3;
    if (lbl.includes('flash flood warning'))         return 2;
    if (lbl.includes('flood'))                       return 1;
    return ({ warning: 4, watch: 2, svr: 3, flood: 1 }[a.sev] || 0);
  };
  const nwsWhen = (a) => {
    const tryParse = (s) => {
      const t = Date.parse(s || '');
      return Number.isFinite(t) ? t : null;
    };
    return tryParse(a.sent) ?? tryParse(a.expires_iso) ?? tryParse(a.issued) ?? 0;
  };

  // On mobile the map's filter strip (alertFilters: Set of filter keys owned
  // by MapScreen) also filters the panel list — one filter, everywhere.
  const STRIP_SEV = { tornado_warning: 'warning', tornado_watch: 'watch', svr: 'svr', flood: 'flood' };
  const stripSevs = new Set();
  if (alertFilters) alertFilters.forEach(k => { const s = STRIP_SEV[k]; if (s) stripSevs.add(s); });
  const stripMatch = (a) => !isMobile || stripSevs.size === 0 || stripSevs.has(a.sev);

  const nwsAlerts = [...nwsAlertsRaw]
    .filter(a => nwsFilterMatch(a, isMobile ? 'all' : nwsFilter))
    .filter(stripMatch)
    .sort((a, b) => {
      const ta = nwsTier(a), tb = nwsTier(b);
      if (ta !== tb) return tb - ta;
      return nwsWhen(b) - nwsWhen(a);
    });

  // Unified mobile list: ML predictions + NWS alerts, one severity order.
  // Tiers interleave so an extreme ML signal outranks everything except an
  // actual NWS tornado warning.
  const predTier = (p) => ({ extreme: 5.8, high: 4.6, moderate: 2.6, low: 1 }[p.sev] || 0);
  const unified = [
    ...predictions.map(p => ({ ...p, _pred: true, _tier: predTier(p) })),
    ...nwsAlerts.map(a => ({ ...a, _pred: false, _tier: nwsTier(a) })),
  ].sort((a, b) => (b._tier - a._tier) || (nwsWhen(b) - nwsWhen(a)));

  const items = tab === 'all' ? unified : tab === 'predictions' ? predictions : nwsAlerts;
  const count = tab === 'favorites' ? favorites.length : items.length;
  const tabs = [
    { v: 'predictions', l: 'Risk Estimates', n: predictions.length, sub: 'CALM' },
    { v: 'nws', l: 'NWS Alerts', n: nwsAlerts.length, sub: 'Official' },
    { v: 'favorites', l: 'Favorites', n: favorites.length, sub: 'Saved' },
  ];
  const MOBILE_TABS = [
    { v: 'all',         l: 'All',     n: unified.length },
    { v: 'predictions', l: 'CALM', n: predictions.length },
    { v: 'nws',         l: 'NWS',     n: nwsAlerts.length },
    { v: 'favorites',   l: '★',       n: favorites.length },
  ];

  // ── Mobile sheet heights ─────────────────────────────────────────────────
  const PEEK_H = 54;
  const HALF_H = 300;
  const fullH = () => Math.min(Math.round((window.innerHeight || 700) * 0.68), 560);
  const sheetH = sheet === 'peek' ? PEEK_H : sheet === 'half' ? HALF_H : fullH();

  React.useEffect(() => {
    if (!isMobile) return;
    onCollapse && onCollapse(sheet === 'peek');
    onHeightChange && onHeightChange(sheetH);
  }, [sheet, isMobile]);

  // Peek summary: lead with the worst thing on the board.
  const warnN  = nwsAlertsRaw.filter(a => a.sev === 'warning').length;
  const svrN   = nwsAlertsRaw.filter(a => a.sev === 'svr').length;
  const worstSev = warnN > 0 ? 'warning' : svrN > 0 ? 'svr'
    : nwsAlertsRaw.length ? 'watch' : predictions.length ? predictions[0].sev : null;
  const peekParts = [];
  if (warnN) peekParts.push(`${warnN} warning${warnN > 1 ? 's' : ''}`);
  const otherN = nwsAlertsRaw.length - warnN;
  if (otherN > 0) peekParts.push(`${otherN}${warnN ? ' other' : ' active'} alert${otherN > 1 ? 's' : ''}`);
  if (predictions.length) peekParts.push(`${predictions.length} CALM`);
  const peekText = peekParts.length ? peekParts.join(' · ') : (isLive ? (scanMeta?.estimates_offline ? 'No NWS alerts' : 'All clear') : 'Connecting…');

  const panelStyle = (() => {
    if (isMobile) return { position: 'absolute', bottom: 0, left: 0, right: 0, height: sheetH, borderRadius: '20px 20px 0 0', transition: 'height 0.25s ease' };
    if (tk.sidebar === 'left') return { position: 'absolute', top: 90, left: 20, bottom: 90, width: 300 };
    if (tk.sidebar === 'right') return { position: 'absolute', top: 90, right: 20, bottom: 90, width: 300 };
    return { position: 'absolute', bottom: 0, left: 0, right: 0, height: 280, borderRadius: '20px 20px 0 0' };
  })();

  // ── Mobile peek bar ──────────────────────────────────────────────────────
  if (isMobile && sheet === 'peek') {
    return (
      <div onClick={() => setSheet('half')} style={{
        position: 'absolute', bottom: 0, left: 0, right: 0, height: PEEK_H,
        background: T.panelBg, backdropFilter: 'blur(16px)',
        borderRadius: '20px 20px 0 0', boxShadow: T.chromeShadow,
        border: T.chromeBorder, zIndex: 15,
        display: 'flex', flexDirection: 'column', alignItems: 'center',
        fontFamily: tk.typeface, cursor: 'pointer', paddingTop: 8,
      }}>
        <div style={{ width: 36, height: 4, background: T.divider, borderRadius: 2, marginBottom: 8 }} />
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, minHeight: 20 }}>
          {worstSev
            ? <PulseDot color={sevColor(worstSev)} size={8} />
            : <span style={{ width: 8, height: 8, borderRadius: '50%', background: '#3d8b5e', display: 'inline-block' }} />}
          <span style={{ fontSize: 13, fontWeight: 600, color: T.fg }}>{peekText}</span>
          <span style={{ fontSize: 13, color: T.muted }}>↑</span>
        </div>
      </div>
    );
  }

  // Desktop collapse. Side-docked panels shrink to a compact summary card
  // (2026-08-25 "shrink the estimates" rework); bottom mode keeps its bar.
  if (!isMobile && collapsed && (tk.sidebar === 'left' || tk.sidebar === 'right')) {
    return (
      <div onClick={() => { setCollapsed(false); onCollapse && onCollapse(false); }}
        title="Expand Risk Estimates & Alerts" style={{
        position: 'absolute', top: 90, ...(tk.sidebar === 'left' ? { left: 20 } : { right: 20 }),
        background: T.panelBg, backdropFilter: 'blur(16px)', borderRadius: 12,
        boxShadow: T.chromeShadow, border: T.chromeBorder, zIndex: 15,
        padding: '10px 14px', display: 'flex', alignItems: 'center', gap: 9,
        fontFamily: tk.typeface, cursor: 'pointer',
      }}>
        {worstSev ? <PulseDot color={sevColor(worstSev)} size={8} />
          : <span style={{ width: 8, height: 8, borderRadius: '50%', background: '#3d8b5e', display: 'inline-block' }} />}
        <span style={{ fontSize: 12, fontWeight: 600, color: T.fg }}>
          {predictions.length} CALM · {nwsAlertsRaw.length} NWS
        </span>
        <span style={{ fontSize: 12, color: T.muted }}>⤢</span>
      </div>
    );
  }
  // Desktop-bottom legacy collapse (unchanged behavior)
  if (!isMobile && collapsed) {
    return (
      <div onClick={() => { setCollapsed(false); onCollapse && onCollapse(false); }} style={{
        position: 'absolute', bottom: 0, left: 0, right: 0, height: 38,
        background: T.panelBg, backdropFilter: 'blur(16px)',
        borderRadius: '20px 20px 0 0', boxShadow: T.chromeShadow,
        border: T.chromeBorder, zIndex: 15,
        display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 10,
        fontFamily: tk.typeface, cursor: 'pointer',
      }}>
        <div style={{ width: 36, height: 4, background: T.divider, borderRadius: 2 }} />
        <span style={{ fontSize: 12, color: T.muted }}>Risk Estimates & Alerts</span>
        <span style={{ fontSize: 14, color: T.muted }}>↑</span>
      </div>
    );
  }

  return (
    <div style={{
      ...panelStyle,
      background: T.panelBg, backdropFilter: 'blur(16px)',
      borderRadius: tk.sidebar === 'bottom' ? '20px 20px 0 0' : 14,
      boxShadow: T.chromeShadow, border: T.chromeBorder,
      display: 'flex', flexDirection: tk.sidebar === 'bottom' ? 'row' : 'column',
      overflow: 'hidden', zIndex: 15, fontFamily: tk.typeface,
    }}>
      <div style={{
        padding: 0,
        borderBottom: tk.sidebar === 'bottom' ? 'none' : `1px solid ${T.divider}`,
        borderRight: tk.sidebar === 'bottom' ? `1px solid ${T.divider}` : 'none',
        flexShrink: 0,
        width: tk.sidebar === 'bottom' ? 300 : 'auto',
      }}>
        {isMobile ? (
          /* In-flow header row: [spacer | grab handle | sheet controls].
             The controls were absolutely positioned before and collided with
             the segment pills / ★ on narrow phones — the grid reserves their
             space at every width. */
          <div style={{ display: 'grid', gridTemplateColumns: '1fr auto 1fr', alignItems: 'center', padding: '8px 10px 2px' }}>
            <div />
            <div onClick={() => setSheet(s => s === 'half' ? 'full' : 'half')}
              style={{ padding: '6px 24px', cursor: 'pointer' }}>
              <div style={{ width: 36, height: 4, background: T.divider, borderRadius: 2 }} />
            </div>
            <div style={{ display: 'flex', gap: 6, justifySelf: 'end' }}>
              <div onClick={() => setSheet(s => s === 'full' ? 'half' : 'full')} style={{
                fontSize: 11, color: T.muted, cursor: 'pointer', padding: '5px 9px',
                borderRadius: 6, background: T.soft, lineHeight: 0,
              }} title={sheet === 'full' ? 'Shrink' : 'Expand'}>
                <svg width="14" height="14" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" style={{ transform: sheet === 'full' ? 'rotate(180deg)' : 'none' }}><path d="M4 10l4-4 4 4" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/></svg>
              </div>
              <div onClick={() => setSheet('peek')} style={{
                fontSize: 11, color: T.muted, cursor: 'pointer', padding: '5px 9px',
                borderRadius: 6, background: T.soft, lineHeight: 0,
              }} title="Minimize">
                <svg width="14" height="14" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M4 6l4 4 4-4" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/></svg>
              </div>
            </div>
          </div>
        ) : tk.sidebar === 'bottom' ? (
          <div style={{ padding: '10px 0 2px' }}>
            <div style={{ width: 36, height: 4, background: T.divider, borderRadius: 2, margin: '0 auto' }} />
          </div>
        ) : null}

        {/* Mobile: compact segment pills. Desktop: original tabs. */}
        {isMobile ? (
          <div style={{ display: 'flex', gap: 6, padding: '6px 12px 10px' }}>
            {MOBILE_TABS.map(t => {
              const active = tab === t.v;
              const isFav = t.v === 'favorites';
              return (
                <div key={t.v} onClick={() => setTab(t.v)} style={{
                  flex: isFav ? '0 0 auto' : 1,
                  minHeight: 38, padding: isFav ? '0 14px' : '0 8px',
                  display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 6,
                  borderRadius: 10, cursor: 'pointer',
                  background: active ? T.navActiveBg : T.soft,
                  color: active ? T.navActiveFg : T.mutedStrong,
                  border: `1px solid ${active ? 'transparent' : T.divider}`,
                  transition: 'background 0.15s, color 0.15s',
                }}>
                  <span style={{ fontSize: 12.5, fontWeight: 600 }}>{t.l}</span>
                  {t.n > 0 && (
                    <span style={{
                      fontSize: 10, fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace',
                      padding: '1px 6px', borderRadius: 8,
                      background: active ? 'rgba(255,255,255,0.18)' : T.dividerSoft,
                    }}>{t.n}</span>
                  )}
                </div>
              );
            })}
          </div>
        ) : (
          <div style={{ display: 'flex', padding: '4px 4px 0' }}>
            {tabs.map(t => {
              const active = tab === t.v;
              return (
                <div key={t.v} onClick={() => setTab(t.v)} style={{
                  flex: 1, padding: '12px 10px 10px', cursor: 'pointer',
                  borderBottom: `2px solid ${active ? accent : 'transparent'}`,
                  marginBottom: -1,
                }}>
                  <div style={{ display: 'flex', alignItems: 'baseline', gap: 6 }}>
                    <span style={{ fontSize: 13, fontWeight: 600, color: active ? T.fg : T.muted, letterSpacing: -0.1 }}>{t.l}</span>
                    <span style={{
                      fontSize: 10, fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace',
                      color: active ? accent : T.muted,
                      padding: '1px 6px', borderRadius: 8,
                      background: active ? `${accent}14` : T.dividerSoft,
                    }}>{t.n}</span>
                  </div>
                  <div style={{ fontSize: 10, color: T.muted, marginTop: 2, letterSpacing: 0.3 }}>{t.sub}</div>
                </div>
              );
            })}
            {(tk.sidebar === 'left' || tk.sidebar === 'right') && (
              <div onClick={() => { setCollapsed(true); onCollapse && onCollapse(true); }}
                title="Collapse panel"
                style={{ alignSelf: 'center', padding: '6px 9px', margin: '0 2px', cursor: 'pointer', color: T.muted, fontSize: 13, borderRadius: 6 }}>
                —
              </div>
            )}
          </div>
        )}

        {!isMobile && tab === 'nws' && (
          <div style={{
            display: 'flex', gap: 4, rowGap: 5, flexWrap: 'wrap',
            padding: '6px 8px 8px',
            borderTop: `1px solid ${T.dividerSoft}`,
          }}>
            {NWS_FILTERS.map(f => {
              const active = nwsFilter === f.key;
              const n = nwsAlertsRaw.filter(a => nwsFilterMatch(a, f.key)).length;
              const showCount = active || f.key === 'all' || n > 0;
              return (
                <div key={f.key} onClick={() => setNwsFilter(f.key)} style={{
                  padding: '3px 7px', borderRadius: 6,
                  fontSize: 10.5, fontWeight: 600, fontFamily: tk.typeface,
                  cursor: 'pointer', whiteSpace: 'nowrap', flexShrink: 0,
                  background: active ? (f.color || T.navActiveBg) : 'transparent',
                  color:      active ? '#fff' : T.muted,
                  border:     active ? '1px solid transparent' : `1px solid ${T.divider}`,
                  transition: 'background 0.15s, color 0.15s',
                  display: 'flex', alignItems: 'center', gap: 4,
                }}>
                  <span>{f.label}</span>
                  {showCount && (
                    <span style={{
                      fontSize: 9, fontFamily: 'IBM Plex Mono, monospace',
                      opacity: active ? 0.85 : 0.55,
                    }}>{n}</span>
                  )}
                </div>
              );
            })}
          </div>
        )}

      </div>

      <div style={{
        flex: 1, overflow: 'auto',
        display: tab !== 'favorites' && tk.sidebar === 'bottom' ? 'grid' : 'block',
        gridTemplateColumns: tab !== 'favorites' && tk.sidebar === 'bottom' ? `repeat(${count}, 1fr)` : undefined,
      }}>
        {isLoading && items.length === 0 && (
          <div style={{ padding: '32px 18px', textAlign: 'center' }}>
            <div style={{ fontSize: 11, color: T.muted }}>Connecting to live data…</div>
          </div>
        )}
        {isLive && scanUpdating && (tab === 'predictions' || tab === 'all') && (
          <div style={{ margin: '10px 12px 6px', padding: '9px 11px', borderRadius: 8, background: T.soft, border: `1px solid ${T.dividerSoft}`, color: T.mutedStrong, fontSize: 11, lineHeight: 1.4 }}>
            Scan updating: showing last complete CALM inventory. {partialMl > 0 ? `${partialMl} warning-first CALM signal${partialMl > 1 ? 's' : ''} are being evaluated.` : `Phase: ${scanPhase}.`}
          </div>
        )}
        {isLive && tab !== 'favorites' && items.length === 0 && (
          <div style={{ padding: '32px 18px', textAlign: 'center' }}>
            <div style={{ fontSize: 22, marginBottom: 8 }}>✓</div>
            <div style={{ fontSize: 13, fontWeight: 600, color: T.fg, marginBottom: 4 }}>
              {tab === 'predictions' ? (scanMeta?.estimates_offline ? 'Estimates offline' : 'All clear') : tab === 'all' ? 'Nothing active' : 'No active alerts'}
            </div>
            <div style={{ fontSize: 11, color: T.muted, lineHeight: 1.5 }}>
              {tab === 'predictions'
                ? 'No elevated tornado risk estimates at moderate+ level right now. Atmospheric ingredients are below threshold. Check the NWS Alerts tab for official warnings.'
                : tab === 'all'
                  ? (stripSevs.size > 0 ? 'Nothing matches the active filters. Tap All in the filter bar to clear them.' : 'No CALM risk estimates and no NWS alerts right now.')
                  : 'No NWS tornado alerts in your area.'}
            </div>
          </div>
        )}
        {/* ── Favorites tab ── */}
        {tab === 'favorites' && (
          <div style={{ padding: '12px 14px' }}>
            {/* Search box */}
            <div style={{ position: 'relative', marginBottom: 10 }}>
              <input
                ref={favSearchRef}
                value={favSearch}
                onChange={e => setFavSearch(e.target.value)}
                placeholder="Search city, address, zip…"
                style={{
                  width: '100%', boxSizing: 'border-box',
                  padding: '9px 12px 9px 32px',
                  borderRadius: 8, border: `1px solid ${T.divider}`,
                  background: T.soft, color: T.fg, fontSize: 12,
                  fontFamily: 'inherit', outline: 'none',
                }}
              />
              <svg viewBox="0 0 24 24" width="13" height="13" fill={T.muted} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', pointerEvents: 'none' }}>
                <path d="M21 21l-4.35-4.35M17 11A6 6 0 1 1 5 11a6 6 0 0 1 12 0z" stroke={T.muted} strokeWidth="2" fill="none" strokeLinecap="round"/>
              </svg>
              {favSearching && <div style={{ position: 'absolute', right: 10, top: '50%', transform: 'translateY(-50%)', fontSize: 10, color: T.muted }}>…</div>}
            </div>

            {/* Search results dropdown */}
            {favResults.length > 0 && (
              <div style={{ background: T.card, border: `1px solid ${T.divider}`, borderRadius: 8, marginBottom: 10, overflow: 'hidden' }}>
                {favResults.map(r => (
                  <div key={r.place_id} onClick={() => addFavorite(r)}
                    style={{ padding: '9px 12px', cursor: 'pointer', borderBottom: `1px solid ${T.dividerSoft}`, fontSize: 12, color: T.fg, lineHeight: 1.4 }}
                    onMouseEnter={e => e.currentTarget.style.background = T.soft}
                    onMouseLeave={e => e.currentTarget.style.background = 'transparent'}>
                    <div style={{ fontWeight: 600 }}>{r.display_name.split(',').slice(0, 2).join(',').trim()}</div>
                    <div style={{ fontSize: 10, color: T.muted, marginTop: 2 }}>{r.display_name.split(',').slice(2, 4).join(',').trim()}</div>
                  </div>
                ))}
              </div>
            )}

            {/* Saved favorites list */}
            {favorites.length === 0 && !favSearch && (
              <div style={{ textAlign: 'center', paddingTop: 24 }}>
                <div style={{ fontSize: 22, marginBottom: 8 }}>★</div>
                <div style={{ fontSize: 13, fontWeight: 600, color: T.fg, marginBottom: 4 }}>No saved locations</div>
                <div style={{ fontSize: 11, color: T.muted, lineHeight: 1.5 }}>Search for a city or address above to save it here.</div>
              </div>
            )}
            {favorites.map(fav => (
              <div key={fav.place_id}
                style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '10px 12px', borderRadius: 8, marginBottom: 6, background: T.card, border: `1px solid ${T.divider}`, cursor: 'pointer' }}
                onMouseEnter={e => e.currentTarget.style.borderColor = accent}
                onMouseLeave={e => e.currentTarget.style.borderColor = T.divider}>
                <div onClick={() => onInspect && onInspect(fav.lat, fav.lon)} style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 13, fontWeight: 600, color: T.fg, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{fav.name}</div>
                  <div style={{ fontSize: 10, color: T.muted, fontFamily: 'IBM Plex Mono, monospace', marginTop: 2 }}>{fav.lat.toFixed(3)}°N {Math.abs(fav.lon).toFixed(3)}°W · tap to inspect</div>
                </div>
                <div onClick={e => { e.stopPropagation(); removeFavorite(fav.place_id); }}
                  title="Remove" style={{ fontSize: 16, color: T.muted, cursor: 'pointer', padding: '2px 4px', flexShrink: 0 }}>✕</div>
              </div>
            ))}
          </div>
        )}

        {tab !== 'favorites' && items.map(s => {
          const isSel = s.id === selected;
          const isPred = tab === 'all' ? !!s._pred : tab === 'predictions';
          const nwsOverlap = isPred && !!(s.official_overlap && s.official_overlap.nws);
          const predLabel = nwsOverlap ? 'NWS warning + CALM' : s.label;
          return (
            <div key={s.id}
              onClick={() => { setSelected(s.id); setScreen('detail'); }}
              style={{
                padding: tk.density === 'compact' ? '10px 14px' : '14px 18px',
                borderBottom: tk.sidebar === 'bottom' ? 'none' : `1px solid ${T.dividerSoft}`,
                borderRight: tk.sidebar === 'bottom' ? `1px solid ${T.dividerSoft}` : 'none',
                background: isSel ? T.rowActive : 'transparent',
                borderLeft: tk.sidebar !== 'bottom' ? (isSel ? `3px solid ${accent}` : '3px solid transparent') : undefined,
                borderTop: tk.sidebar === 'bottom' && isSel ? `2px solid ${accent}` : undefined,
                cursor: 'pointer',
              }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', marginBottom: 6 }}>
                <div style={{ display: 'flex', alignItems: 'baseline', gap: 6, minWidth: 0 }}>
                  {tab === 'all' && (
                    <span style={{
                      fontSize: 8.5, fontWeight: 700, letterSpacing: 0.4, flexShrink: 0,
                      padding: '1px 5px', borderRadius: 4,
                      background: isPred ? 'rgba(59,130,246,0.15)' : 'rgba(196,70,59,0.15)',
                      color: isPred ? '#3b82f6' : '#C4463B',
                    }}>{isPred ? 'CALM' : 'NWS'}</span>
                  )}
                  <div style={{ fontSize: 13, fontWeight: 600, color: T.fg, letterSpacing: -0.1, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{s.where}</div>
                </div>
                <div style={{ fontSize: 10, color: T.muted, fontFamily: 'IBM Plex Mono, monospace', flexShrink: 0, marginLeft: 8 }}>{s.time}</div>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 6 }}>
                <span style={{ width: 6, height: 6, borderRadius: '50%', background: sevColor(s.sev), flexShrink: 0 }} />
                <span style={{
                  fontSize: 11, color: s.active ? sevColor(s.sev) : T.muted,
                  fontWeight: s.active ? 600 : 500,
                  whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
                }}>{predLabel}</span>
                {nwsOverlap && (
                  <span style={{
                    fontSize: 9, fontWeight: 700, color: '#fff',
                    background: '#C4463B', borderRadius: 5,
                    padding: '1px 5px', flexShrink: 0,
                  }}>NWS</span>
                )}
              </div>
              <div style={{ display: 'flex', gap: 8, fontSize: 11, color: T.mutedStrong, fontFamily: 'IBM Plex Mono, monospace', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                <span>{s.distance}</span>
                <span>·</span>
                {isPred
                  ? <span>Experimental CALM · urgency {s.urgency_label || 'Monitor'}</span>
                  : <span>official NWS · exp {s.expires}</span>}
              </div>
              {isPred && s.lead_minutes > 0 && (
                <div style={{ marginTop: 5, display: 'inline-flex', alignItems: 'center', gap: 4,
                  padding: '2px 8px', borderRadius: 6, fontSize: 10, fontWeight: 700,
                  background: 'rgba(59,130,246,0.12)', color: '#3b82f6', border: '1px solid rgba(59,130,246,0.25)',
                  fontFamily: 'IBM Plex Mono, monospace',
                }}>
                  ⚡ +{s.lead_minutes}m before NWS
                </div>
              )}
              {!isPred && s.calm_flagged && (
                <div style={{ marginTop: 5, display: 'inline-flex', alignItems: 'center', gap: 4,
                  padding: '2px 8px', borderRadius: 6, fontSize: 10, fontWeight: 700,
                  background: 'rgba(59,130,246,0.12)', color: '#3b82f6', border: '1px solid rgba(59,130,246,0.25)',
                  fontFamily: 'IBM Plex Mono, monospace',
                }}>
                  ⚡ CALM flagged +{s.calm_flagged.minutes}m early
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
Object.assign(window, { StormPanel });
