// TopBar.js — floating Command Center topbar (desktop) + glass pill and
// bottom tab bar (mobile). Prop contract is unchanged from the original.

function useClockText() {
  const fmt = () => new Date().toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZoneName: 'short' });
  const [txt, setTxt] = React.useState(fmt);
  React.useEffect(() => { const t = setInterval(() => setTxt(fmt()), 30000); return () => clearInterval(t); }, []);
  return txt;
}

// Push icon: broadcast/signal tower (kept from the original bar)
function PushIcon({ color, off }) {
  return (
    <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke={color} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      {off ? (
        <React.Fragment>
          <line x1="2" y1="2" x2="22" y2="22" />
          <path d="M6.6 6.6A8 8 0 0 0 4 12c0 2.2.9 4.2 2.3 5.7"/>
          <path d="M17.4 17.4A8 8 0 0 0 20 12c0-2.2-.9-4.2-2.3-5.7"/>
          <path d="M12 12m-2 0a2 2 0 1 0 4 0a2 2 0 1 0 -4 0"/>
          <line x1="12" y1="14" x2="12" y2="21"/>
        </React.Fragment>
      ) : (
        <React.Fragment>
          <path d="M6.3 6.3A8 8 0 0 0 4 12a8 8 0 0 0 2.3 5.7"/>
          <path d="M17.7 6.3A8 8 0 0 1 20 12a8 8 0 0 1-2.3 5.7"/>
          <path d="M9.5 9.5A4 4 0 0 0 8 12a4 4 0 0 0 1.5 3.1"/>
          <path d="M14.5 9.5A4 4 0 0 1 16 12a4 4 0 0 1-1.5 3.1"/>
          <circle cx="12" cy="12" r="1" fill={color}/>
          <line x1="12" y1="13" x2="12" y2="21"/>
        </React.Fragment>
      )}
    </svg>
  );
}

// Locate icon: ◎ target
function LocateIcon({ color, size = 15 }) {
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke={color} strokeWidth="2" strokeLinecap="round">
      <circle cx="12" cy="12" r="7" />
      <circle cx="12" cy="12" r="2.2" fill={color} stroke="none" />
      <line x1="12" y1="2" x2="12" y2="5" /><line x1="12" y1="19" x2="12" y2="22" />
      <line x1="2" y1="12" x2="5" y2="12" /><line x1="19" y1="12" x2="22" y2="12" />
    </svg>
  );
}

// Tab-bar icons (inline SVG, stroke = currentColor)
function TabIcon({ name, size = 14 }) {
  const p = { viewBox: '0 0 24 24', width: size, height: size, fill: 'none', stroke: 'currentColor', strokeWidth: 2, strokeLinecap: 'round', strokeLinejoin: 'round' };
  switch (name) {
    case 'home':   return <svg {...p}><path d="M3 11l9-8 9 8v9a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z"/></svg>;
    case 'map':    return <svg {...p}><circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="2.5"/><line x1="12" y1="4" x2="12" y2="7"/><line x1="12" y1="17" x2="12" y2="20"/></svg>;
    case 'alerts': return <svg {...p}><path d="M12 3a6 6 0 0 0-6 6v4l-2 3h16l-2-3V9a6 6 0 0 0-6-6z"/><path d="M10 19a2 2 0 0 0 4 0"/></svg>;
    case 'stats':  return <svg {...p}><line x1="4" y1="20" x2="20" y2="20"/><rect x="6" y="11" width="3" height="7"/><rect x="11" y="6" width="3" height="12"/><rect x="16" y="9" width="3" height="9"/></svg>;
    case 'about':  return <svg {...p}><circle cx="12" cy="12" r="9"/><line x1="12" y1="11" x2="12" y2="16"/><circle cx="12" cy="8" r=".6" fill="currentColor"/></svg>;
    default: return null;
  }
}

function TopBar({ screen, setScreen, tk, T, alertCount, activePreds = [], liveDataSource = 'mock', scanMeta = {}, notifEnabled = false, onNotifToggle, userPos = null, liveAlerts = [], livePredictions = [], pushState = 'unsupported', onPushToggle }) {
  const isMobile = useIsMobile();
  const navItems = ['Home', 'Map', 'Alerts', 'Stats', 'About'];
  const mapNav = { Home: 'home', Map: 'map', Alerts: 'alerts', Stats: 'stats', About: 'about' };
  const activeLabel = Object.keys(mapNav).find(k => mapNav[k] === screen) || 'Map';
  const clock = useClockText();

  // Count alerts + predictions within 30 mi of user
  const nearCount = React.useMemo(() => {
    if (!userPos || !notifEnabled) return 0;
    const MI = 69;
    const cos = Math.cos(userPos.lat * Math.PI / 180);
    const within = (lat, lon) => {
      if (lat == null || lon == null) return false;
      return Math.sqrt(Math.pow((lat - userPos.lat) * MI, 2) + Math.pow((lon - userPos.lon) * MI * cos, 2)) <= 30;
    };
    const a = liveAlerts.filter(x => within(x.centroid_lat ?? x.lat, x.centroid_lon ?? x.lon)).length;
    const p = livePredictions.filter(x => within(x.lat, x.lon)).length;
    return a + p;
  }, [userPos, notifEnabled, liveAlerts, livePredictions]);

  const pushTitle = pushState === 'subscribed' ? 'Push alerts ON — tap to disable'
    : pushState === 'denied' ? 'Notifications blocked in browser settings'
    : pushState === 'unsupported' ? 'Push not supported'
    : 'Enable push alerts for tornado risk estimates';
  const calmCount = scanMeta?.counts?.calm_clusters ?? livePredictions.filter(p => p && p.is_ml_prediction !== false).length;
  const calmActive = scanMeta?.counts?.calm_active ?? alertCount;
  const officialCount = liveAlerts.length;
  const warningCount = liveAlerts.filter(a => a && a.sev === 'warning').length;
  const scanUpdating = !!(scanMeta?.scan_in_progress || scanMeta?.partial_available);
  const quiet = calmActive === 0 && officialCount === 0 && calmCount === 0;
  const estimatesOffline = !!scanMeta?.estimates_offline;
  const quietText = estimatesOffline ? 'No NWS alerts' : 'All clear';
  const statusText = scanUpdating
    ? `Updating · ${calmCount} CALM · ${officialCount} NWS`
    : quiet ? quietText : `${calmActive} active · ${calmCount} CALM · ${officialCount} NWS`;
  const statusTone = quiet ? (estimatesOffline ? 'amber' : 'green') : calmActive > 0 ? 'red' : 'amber';
  const pushColor = pushState === 'subscribed' ? CC.accentFg : CC.text2;

  // ── Mobile: 48px glass pill + 76px bottom tab bar ─────────────────────────
  if (isMobile) {
    const tabs = [
      { key: 'home', label: 'Home', icon: 'home' },
      { key: 'map', label: 'Map', icon: 'map' },
      { key: 'alerts', label: 'Alerts', icon: 'alerts', badge: warningCount || calmActive || 0 },
      { key: 'stats', label: 'Stats', icon: 'stats' },
      { key: 'about', label: 'About', icon: 'about' },
    ];
    const current = screen === 'detail' || screen === 'terms' ? null : screen;
    return (
      <React.Fragment>
        <div style={{
          position: 'absolute', top: 10, left: 12, right: 12, height: 48,
          display: 'flex', alignItems: 'center', gap: 10, padding: '0 12px', boxSizing: 'border-box',
          border: '1px solid rgba(30,42,58,.9)', borderRadius: 14,
          background: 'rgba(10,14,23,.75)', backdropFilter: 'blur(14px)', WebkitBackdropFilter: 'blur(14px)',
          boxShadow: CC.shadowChrome, zIndex: 20, fontFamily: CC.sans,
        }}>
          <div onClick={() => setScreen('home')} style={{ width: 28, height: 28, borderRadius: '50%', background: ccAlpha(CC.accent, .15), border: `1px solid ${ccAlpha(CC.accent, .45)}`, boxShadow: CC.glowAccent, display: 'grid', placeItems: 'center', flexShrink: 0, cursor: 'pointer', overflow: 'hidden' }}>
            <img src="/preview/logo" alt="CALM" style={{ width: 22, height: 22, borderRadius: '50%', objectFit: 'cover' }} />
          </div>
          <CCStatusPill tone={statusTone} size={11} onClick={() => setScreen('alerts')} style={{ padding: '4px 10px', cursor: 'pointer', overflow: 'hidden', textOverflow: 'ellipsis', maxWidth: '55%' }}>
            {quiet ? quietText : (notifEnabled && userPos)
              ? `${calmActive} active · ${nearCount} near`
              : `${calmCount} CALM · ${officialCount} NWS`}
          </CCStatusPill>
          <div style={{ flex: 1 }} />
          {liveDataSource === 'live' && <CCLiveTag />}
          {pushState !== 'unsupported' && (
            <CCIconButton size={28} active={pushState === 'subscribed'} onClick={onPushToggle} title={pushTitle} style={{ cursor: pushState === 'loading' ? 'wait' : 'pointer' }}>
              <PushIcon color={pushColor} off={pushState === 'denied'} />
            </CCIconButton>
          )}
          <CCIconButton size={28} active={notifEnabled} onClick={onNotifToggle} title={notifEnabled ? 'Disable proximity alerts' : 'Enable proximity alerts (30 mi)'}>
            <LocateIcon color={notifEnabled ? CC.accentFg : CC.text2} size={14} />
          </CCIconButton>
        </div>

        {/* Bottom tab bar */}
        <div style={{
          position: 'fixed', left: 0, right: 0, bottom: 0, height: CC.tabbarH,
          paddingBottom: 'env(safe-area-inset-bottom, 0px)', boxSizing: 'content-box',
          background: 'rgba(10,14,23,.95)', backdropFilter: 'blur(14px)', WebkitBackdropFilter: 'blur(14px)',
          borderTop: `1px solid ${CC.divider}`, display: 'grid', gridTemplateColumns: 'repeat(5, 1fr)',
          padding: '8px 8px 0', zIndex: 30, fontFamily: CC.sans,
        }}>
          {tabs.map(t => {
            const on = current === t.key;
            return (
              <div key={t.key} onClick={() => setScreen(t.key)} style={{
                color: on ? CC.accentFg : CC.muted, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'flex-start', gap: 4,
                fontSize: 10, fontWeight: 600, position: 'relative', cursor: 'pointer', userSelect: 'none', paddingTop: 4,
              }}>
                <span style={{
                  width: 22, height: 22, boxSizing: 'border-box', display: 'grid', placeItems: 'center',
                  borderRadius: t.key === 'map' ? '50%' : 6,
                  background: on ? ccAlpha(CC.accent, .2) : 'transparent',
                  border: `1.5px solid ${on ? CC.accent : 'currentColor'}`,
                }}><TabIcon name={t.icon} size={12} /></span>
                {t.label}
                {t.key === 'alerts' && t.badge > 0 && (
                  <span style={{ position: 'absolute', top: 0, left: 'calc(50% + 6px)', background: CC.danger, color: '#fff', fontSize: 9, fontWeight: 700, padding: '1px 5px', borderRadius: 8, fontFamily: CC.mono, lineHeight: 1.3 }}>{t.badge}</span>
                )}
              </div>
            );
          })}
        </div>
      </React.Fragment>
    );
  }

  // ── Desktop: floating 56px glass bar ──────────────────────────────────────
  return (
    <div style={{
      position: 'absolute', top: CC.topbarTop, left: CC.inset, right: CC.inset, height: CC.topbarH,
      display: 'flex', alignItems: 'center', gap: 20, padding: '0 18px', boxSizing: 'border-box',
      border: '1px solid rgba(30,42,58,.9)', borderRadius: 14,
      background: 'rgba(10,14,23,.7)', backdropFilter: 'blur(14px)', WebkitBackdropFilter: 'blur(14px)',
      boxShadow: CC.shadowChrome, zIndex: 20, fontFamily: CC.sans,
    }}>
      {/* Logo ring */}
      <div onClick={() => setScreen('home')} title="CALM" style={{ width: 34, height: 34, borderRadius: '50%', background: ccAlpha(CC.accent, .15), border: `1px solid ${ccAlpha(CC.accent, .45)}`, boxShadow: CC.glowAccent, display: 'grid', placeItems: 'center', flexShrink: 0, cursor: 'pointer', overflow: 'hidden' }}>
        <img src="/preview/logo" alt="CALM" style={{ width: 26, height: 26, borderRadius: '50%', objectFit: 'cover', display: 'block' }} />
      </div>
      {/* Nav */}
      <div style={{ display: 'flex', gap: 4, fontSize: 13 }}>
        {navItems.map(t => {
          const on = activeLabel === t;
          return (
            <div key={t} onClick={() => setScreen(mapNav[t])} style={{
              padding: '6px 12px', borderRadius: 8, fontWeight: on ? 600 : 500,
              background: on ? ccAlpha(CC.accent, .16) : 'transparent',
              color: on ? CC.accentFg : CC.text2, cursor: 'pointer', transition: 'background .15s, color .15s', userSelect: 'none',
            }}>{t}</div>
          );
        })}
      </div>
      <div style={{ flex: 1 }} />

      {/* Status pill */}
      <CCStatusPill tone={statusTone} onClick={() => setScreen('alerts')} style={{ cursor: 'pointer' }}>
        {statusText}
      </CCStatusPill>

      {/* Near-me chip */}
      {notifEnabled && userPos && (
        <div onClick={() => setScreen('alerts')} style={{
          fontSize: 11, fontWeight: 600, padding: '4px 10px', borderRadius: 8, cursor: 'pointer', whiteSpace: 'nowrap',
          color: nearCount > 0 ? CC.warn : CC.good,
          border: `1px solid ${nearCount > 0 ? 'rgba(234,179,8,.4)' : ccAlpha(CC.good, .3)}`,
          background: nearCount > 0 ? 'rgba(234,179,8,.08)' : ccAlpha(CC.good, .08),
        }}>{nearCount > 0 ? `${nearCount} within 30 mi` : 'Clear within 30 mi'}</div>
      )}

      <div style={{ fontFamily: CC.mono, fontSize: 11, color: CC.text2, whiteSpace: 'nowrap' }}>{clock}</div>
      {liveDataSource === 'live' && <CCLiveTag />}

      <div style={{ display: 'flex', gap: 6 }}>
        {pushState !== 'unsupported' && (
          <CCIconButton active={pushState === 'subscribed'} onClick={onPushToggle} title={pushTitle} style={{ cursor: pushState === 'loading' ? 'wait' : 'pointer' }}>
            <PushIcon color={pushColor} off={pushState === 'denied'} />
          </CCIconButton>
        )}
        <CCIconButton active={notifEnabled} onClick={onNotifToggle} title={notifEnabled ? 'Disable proximity alerts' : 'Enable proximity alerts (30 mi)'}>
          <LocateIcon color={notifEnabled ? CC.accentFg : CC.text2} />
        </CCIconButton>
      </div>
    </div>
  );
}
Object.assign(window, { TopBar, TabIcon, LocateIcon, PushIcon });
