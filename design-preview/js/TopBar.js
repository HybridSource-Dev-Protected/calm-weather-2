// TopBar.js — top navigation bar component

function TopBar({ screen, setScreen, tk, T, alertCount, activePreds = [], liveDataSource = 'mock', scanMeta = {}, notifEnabled = false, onNotifToggle, userPos = null, liveAlerts = [], livePredictions = [], pushState = 'unsupported', onPushToggle }) {
  const isMobile = useIsMobile();
  const navItems = ['Home', 'Map', 'Alerts', 'Stats', 'About'];
  const mapNav = { Home: 'home', Map: 'map', Alerts: 'alerts', Stats: 'stats', About: 'about' };
  const activeLabel = Object.keys(mapNav).find(k => mapNav[k] === screen) || 'Map';
  const [mobileMenuOpen, setMobileMenuOpen] = React.useState(false);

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

  const pushColor = pushState === 'subscribed' ? '#3b82f6' : T.muted;
  const pushTitle = pushState === 'subscribed' ? 'Push alerts ON — tap to disable'
    : pushState === 'denied' ? 'Notifications blocked in browser settings'
    : pushState === 'unsupported' ? 'Push not supported'
    : 'Enable push alerts for tornado risk estimates';
  const calmCount = scanMeta?.counts?.calm_clusters ?? livePredictions.filter(p => p && p.is_ml_prediction !== false).length;
  const calmActive = scanMeta?.counts?.calm_active ?? alertCount;
  const officialCount = liveAlerts.length;
  const scanUpdating = !!(scanMeta?.scan_in_progress || scanMeta?.partial_available);
  const statusText = scanUpdating
    ? `Updating · ${calmCount} CALM · ${officialCount} NWS`
    : `${calmActive} active · ${calmCount} CALM · ${officialCount} NWS`;

  // Push icon: broadcast/signal tower
  const PushIcon = ({ color, off }) => (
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

  if (isMobile) {
    return (
      <React.Fragment>
        <div style={{
          position: 'absolute', top: 10, left: 12, right: 12,
          display: 'flex', alignItems: 'center', justifyContent: 'space-between',
          padding: '10px 14px',
          background: T.chromeBg, backdropFilter: 'blur(14px)',
          borderRadius: 14, boxShadow: T.chromeShadow, border: T.chromeBorder,
          zIndex: 20, fontFamily: tk.typeface,
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <img src="/preview/logo" alt="CALM" style={{ width: 32, height: 32, borderRadius: '50%', objectFit: 'cover', flexShrink: 0 }} />
            <div onClick={() => setScreen('alerts')} style={{ display: 'flex', alignItems: 'center', gap: 7, cursor: 'pointer' }}>
              <PulseDot color={calmActive > 0 ? '#C4463B' : T.accent} size={6} />
              <span style={{ fontSize: 12, fontWeight: 600, color: calmActive > 0 ? '#e05c3a' : T.muted, whiteSpace: 'nowrap' }}>
                {calmCount > 0 || officialCount > 0 ? `${calmCount} CALM · ${officialCount} NWS` : (scanMeta?.estimates_offline ? 'No NWS alerts' : 'All clear')}
              </span>
            </div>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            {/* Push bell */}
            {pushState !== 'unsupported' && (
              <div onClick={onPushToggle} title={pushTitle} style={{
                width: 34, height: 34, borderRadius: 8, cursor: pushState === 'loading' ? 'wait' : 'pointer',
                display: 'flex', alignItems: 'center', justifyContent: 'center',
                background: pushState === 'subscribed' ? 'rgba(59,130,246,0.15)' : 'transparent',
                border: pushState === 'subscribed' ? '1px solid rgba(59,130,246,0.35)' : '1px solid transparent',
              }}>
                <PushIcon color={pushColor} off={pushState === 'denied'} />
              </div>
            )}
            {/* Proximity bell */}
            <div onClick={onNotifToggle} title={notifEnabled ? 'Disable proximity alerts' : 'Enable proximity alerts'} style={{
              width: 34, height: 34, borderRadius: 8, cursor: 'pointer',
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              background: notifEnabled ? `${T.accent}22` : 'transparent',
              border: notifEnabled ? `1px solid ${T.accent}55` : '1px solid transparent',
            }}>
              <svg viewBox="0 0 24 24" width="15" height="15" fill={notifEnabled ? T.accent : T.muted}>
                <path d="M12 2C8.13 2 5 5.13 5 9c0 5.25 7 13 7 13s7-7.75 7-13c0-3.87-3.13-7-7-7zm0 9.5c-1.38 0-2.5-1.12-2.5-2.5s1.12-2.5 2.5-2.5 2.5 1.12 2.5 2.5-1.12 2.5-2.5 2.5z"/>
              </svg>
            </div>
            {/* Hamburger */}
            <div onClick={() => setMobileMenuOpen(v => !v)} style={{
              width: 34, height: 34, borderRadius: 8, cursor: 'pointer',
              display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 4,
              background: mobileMenuOpen ? T.navActiveBg : 'transparent',
            }}>
              {[0,1,2].map(i => <div key={i} style={{ width: 16, height: 2, background: T.fg, borderRadius: 1 }} />)}
            </div>
          </div>
        </div>
        {/* Mobile nav drawer */}
        {mobileMenuOpen && (
          <div onClick={() => setMobileMenuOpen(false)} style={{
            position: 'absolute', top: 68, left: 12, right: 12,
            background: T.chromeBg, backdropFilter: 'blur(14px)',
            borderRadius: 14, boxShadow: T.chromeShadow, border: T.chromeBorder,
            zIndex: 25, overflow: 'hidden', fontFamily: tk.typeface,
          }}>
            {navItems.map((t, i) => (
              <div key={t} onClick={() => { setScreen(mapNav[t]); }} style={{
                padding: '14px 18px', fontSize: 14, fontWeight: mapNav[t] === screen ? 700 : 500,
                color: mapNav[t] === screen ? T.fg : T.muted,
                background: mapNav[t] === screen ? T.navActiveBg : 'transparent',
                borderBottom: i < navItems.length - 1 ? `1px solid ${T.dividerSoft}` : 'none',
                cursor: 'pointer',
              }}>{t}</div>
            ))}
          </div>
        )}
      </React.Fragment>
    );
  }

  return (
    <div style={{
      position: 'absolute', top: tk.density === 'compact' ? 10 : 16,
      left: tk.density === 'compact' ? 12 : 20,
      right: tk.density === 'compact' ? 12 : 20,
      display: 'flex', alignItems: 'center', justifyContent: 'space-between',
      padding: tk.density === 'compact' ? '8px 14px' : '12px 18px',
      background: T.chromeBg, backdropFilter: 'blur(14px)',
      borderRadius: 14, boxShadow: T.chromeShadow, border: T.chromeBorder,
      zIndex: 20, fontFamily: tk.typeface,
    }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
        <img src="/preview/logo" alt="CALM" style={{ width: 36, height: 36, borderRadius: '50%', objectFit: 'cover', flexShrink: 0 }} />
        <div style={{ display: 'flex', gap: 2, marginLeft: 12 }}>
          {navItems.map(t => (
            <div key={t} onClick={() => setScreen(mapNav[t])} style={{
              padding: '6px 12px', borderRadius: 8, fontSize: 13,
              fontWeight: activeLabel === t ? 600 : 500,
              background: activeLabel === t ? T.navActiveBg : 'transparent',
              color: activeLabel === t ? T.navActiveFg : T.muted,
              cursor: 'pointer', transition: 'background 0.15s',
            }}>{t}</div>
          ))}
        </div>
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, fontSize: 12, color: T.muted }}>
        <div onClick={() => setScreen('alerts')} style={{
          display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer',
          padding: '6px 10px', borderRadius: 8,
          background: screen === 'alerts' ? T.navActiveBg : 'transparent',
          color: screen === 'alerts' ? T.navActiveFg : T.muted,
        }}>
          <PulseDot color={calmActive > 0 ? '#C4463B' : T.accent} size={6} />
          <span style={{ fontWeight: 500, whiteSpace: 'nowrap' }}>
            {calmCount > 0 || officialCount > 0 ? statusText : 'No active predictions'}
          </span>
        </div>

        {/* Near-me summary badge */}
        {notifEnabled && userPos && (
          <div onClick={() => setScreen('alerts')} style={{
            display: 'flex', alignItems: 'center', gap: 5, cursor: 'pointer',
            padding: '4px 10px', borderRadius: 8, fontSize: 11, fontWeight: 600,
            background: nearCount > 0 ? 'rgba(196,70,59,0.15)' : 'rgba(46,107,74,0.12)',
            color: nearCount > 0 ? '#e05c3a' : '#3d8b5e',
            border: `1px solid ${nearCount > 0 ? 'rgba(196,70,59,0.3)' : 'rgba(61,139,94,0.25)'}`,
          }}>
            <span>{nearCount > 0 ? `${nearCount} within 30 mi` : 'Clear within 30 mi'}</span>
          </div>
        )}

        <div style={{ width: 1, height: 20, background: T.divider }} />
        <div style={{ fontFamily: 'IBM Plex Mono, monospace', fontSize: 11 }}>{new Date().toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZoneName: 'short' })}</div>
        {liveDataSource === 'live' && (
          <div style={{ fontSize: 10, padding: '2px 7px', borderRadius: 4, background: '#dfeee4', color: '#2e6b4a', fontWeight: 700, letterSpacing: 0.3 }}>LIVE</div>
        )}
        <div style={{ width: 1, height: 20, background: T.divider }} />

        {/* Push bell */}
        {pushState !== 'unsupported' && (
          <div onClick={onPushToggle} title={pushTitle} style={{
            width: 30, height: 30, borderRadius: 8, cursor: pushState === 'loading' ? 'wait' : 'pointer',
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            background: pushState === 'subscribed' ? 'rgba(59,130,246,0.15)' : 'transparent',
            border: pushState === 'subscribed' ? '1px solid rgba(59,130,246,0.35)' : '1px solid transparent',
            transition: 'all 0.15s',
          }}>
            <PushIcon color={pushColor} off={pushState === 'denied'} />
          </div>
        )}

        {/* Proximity bell */}
        <div onClick={onNotifToggle} title={notifEnabled ? 'Disable proximity alerts' : 'Enable proximity alerts (30 mi)'} style={{
          width: 30, height: 30, borderRadius: 8, cursor: 'pointer',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          background: notifEnabled ? `${T.accent}22` : 'transparent',
          border: notifEnabled ? `1px solid ${T.accent}55` : '1px solid transparent',
          transition: 'all 0.15s',
        }}>
          <svg viewBox="0 0 24 24" width="15" height="15" fill={notifEnabled ? T.accent : T.muted}>
            {notifEnabled
              ? <path d="M12 22c1.1 0 2-.9 2-2h-4c0 1.1.9 2 2 2zm6-6v-5c0-3.07-1.64-5.64-4.5-6.32V4c0-.83-.67-1.5-1.5-1.5s-1.5.67-1.5 1.5v.68C7.63 5.36 6 7.92 6 11v5l-2 2v1h16v-1l-2-2z"/>
              : <path d="M12 22c1.1 0 2-.9 2-2h-4c0 1.1.9 2 2 2zm6-6v-5c0-3.07-1.64-5.64-4.5-6.32V4c0-.83-.67-1.5-1.5-1.5s-1.5.67-1.5 1.5v.68C7.63 5.36 6 7.92 6 11v5l-2 2v1h16v-1l-2-2zM12 2C6.48 2 2 6.48 2 12h2c0-4.41 3.59-8 8-8s8 3.59 8 8h2c0-5.52-4.48-10-10-10z"/>
            }
          </svg>
        </div>
      </div>
    </div>
  );
}
Object.assign(window, { TopBar });
