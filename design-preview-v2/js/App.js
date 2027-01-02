// App.js — App root, DisclaimerModal, TutorialModal, and ReactDOM.createRoot render

// ── Hash routing ─────────────────────────────────────────────────────────────
// The app had no History API integration at all, so every screen change was
// invisible to the browser: there was only ever one history entry and pressing
// Back left the site entirely. Screens are now mirrored into location.hash.
const CALM_SCREENS = ['home', 'map', 'alerts', 'detail', 'stats', 'about', 'terms'];

function CALM_ROUTE_FROM_HASH() {
  let raw = '';
  try { raw = (window.location.hash || '').replace(/^#\/?/, ''); } catch (_) {}
  const parts = raw.split('/');
  const screen = CALM_SCREENS.indexOf(parts[0]) !== -1 ? parts[0] : 'home';
  let selected = null;
  if (screen === 'detail' && parts[1]) {
    try { selected = decodeURIComponent(parts.slice(1).join('/')); } catch (_) { selected = parts[1]; }
  }
  return { screen, selected };
}

function CALM_HASH_FOR(screen, selected) {
  return (screen === 'detail' && selected)
    ? `#detail/${encodeURIComponent(selected)}`
    : `#${screen}`;
}

function App() {
  const isMobile = useIsMobile();
  const [tk, setTkState] = React.useState(() => {
    try { const s = localStorage.getItem('calm-preview-tk'); if (s) return { ...TWEAK_DEFAULTS, ...JSON.parse(s) }; } catch {}
    return { ...TWEAK_DEFAULTS };
  });
  // Screen state is mirrored into the URL hash (see the history effect below) so
  // the browser/mouse Back button moves within the app instead of leaving the
  // site. Hash routing keeps this entirely client-side — nginx serves /preview
  // for any hash, so deep links and refreshes work with no server changes.
  const [screen, setScreen] = React.useState(() => CALM_ROUTE_FROM_HASH().screen);
  const [selected, setSelected] = React.useState(() => CALM_ROUTE_FROM_HASH().selected);
  const [tweaksVisible, setTweaksVisible] = React.useState(false);
  const [alertShown, setAlertShown] = React.useState(false);

  // Radar frames — lifted to App so they survive screen navigation
  const [radarFrames, setRadarFrames] = React.useState([]);
  React.useEffect(() => {
    let cancelled = false;
    function fetchFrames() {
      fetchFreshRadarFrames()
        .then(f => {
          if (!cancelled && f.length) setRadarFrames(f);
        })
        .catch(() => {});
    }
    fetchFrames();
    const t = setInterval(fetchFrames, RADAR_FRAME_REFRESH_MS);
    return () => { cancelled = true; clearInterval(t); };
  }, []);

  // Live data state
  const [livePredictions, setLivePredictions] = React.useState([]);
  const [liveAlerts, setLiveAlerts] = React.useState([]);
  const [liveDataSource, setLiveDataSource] = React.useState('loading'); // 'loading' | 'mock' | 'live'
  const [scanMeta, setScanMeta] = React.useState({});

  // Pre-fetched storm indices cache: { [id]: indicesData }
  const [indicesCache, setIndicesCache] = React.useState({});

  // Proximity notifications
  const [tutorialSeen, setTutorialSeen] = React.useState(() => !!localStorage.getItem(TUTORIAL_KEY));
  // "What's new" for returning users: they already dismissed the tour, so the
  // updated tour would never reach them. Read the disclaimer state once at
  // mount so a first-time user (still on the disclaimer) can't get both.
  const [whatsNewSeen, setWhatsNewSeen] = React.useState(() => !!localStorage.getItem(WHATSNEW_KEY));
  const disclaimerDoneAtMount = React.useRef(!!localStorage.getItem(DISCLAIMER_KEY));
  const markWhatsNewSeen = React.useCallback(() => {
    try { localStorage.setItem(WHATSNEW_KEY, '1'); } catch (_) {}
    setWhatsNewSeen(true);
  }, []);

  // ── Push notification state ────────────────────────────────────────────────
  const [pushState, setPushState] = React.useState('loading'); // 'unsupported'|'default'|'subscribed'|'denied'|'loading'
  const swRegRef = React.useRef(null);

  React.useEffect(() => {
    if (!('serviceWorker' in navigator) || !('PushManager' in window)) {
      setPushState('unsupported'); return;
    }
    const timeout = setTimeout(() => setPushState('default'), 6000);
    navigator.serviceWorker.register('/static/sw.js').then(reg => {
      swRegRef.current = reg;
      return navigator.serviceWorker.ready;
    }).then(reg => {
      swRegRef.current = reg;
      return reg.pushManager.getSubscription();
    }).then(sub => {
      clearTimeout(timeout);
      setPushState(sub ? 'subscribed' : (Notification.permission === 'denied' ? 'denied' : 'default'));
    }).catch(() => { clearTimeout(timeout); setPushState('default'); });
  }, []);

  const togglePush = React.useCallback(async () => {
    if (pushState === 'unsupported') { alert('Push notifications are not supported in this browser.'); return; }
    if (pushState === 'denied') { alert('Notifications blocked. Enable them in browser settings, then try again.'); return; }
    if (pushState === 'loading') return;

    if (pushState === 'subscribed') {
      try {
        const reg = swRegRef.current || await navigator.serviceWorker.ready;
        const sub = await reg.pushManager.getSubscription();
        if (sub) {
          await fetch('/api/preview/push/unsubscribe', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(sub.toJSON()) });
          await sub.unsubscribe();
        }
        setPushState('default');
      } catch (e) { console.warn('Push unsubscribe error', e); }
      return;
    }

    const perm = await Notification.requestPermission();
    if (perm !== 'granted') { setPushState('denied'); return; }
    try {
      setPushState('loading');
      const keyRes = await fetch('/api/preview/push/vapid-key');
      if (!keyRes.ok) { console.warn('Push not available:', keyRes.status); setPushState('default'); return; }
      const { public_key } = await keyRes.json();
      if (!public_key) { console.warn('No VAPID key returned'); setPushState('default'); return; }
      const reg = swRegRef.current || await navigator.serviceWorker.ready;
      const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: urlBase64ToUint8Array(public_key) });
      await fetch('/api/preview/push/subscribe', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(sub.toJSON()) });
      setPushState('subscribed');
    } catch (e) { console.warn('Push subscribe error', e); setPushState('default'); }
  }, [pushState]);

  // ── In-app alert popups (2026-08-16) ───────────────────────────────────────
  // Proximity alerts render as toasts INSIDE the app instead of browser
  // Notification popups — no notification permission needed (the bell now only
  // asks for location). Web Push stays separate for closed-tab delivery.
  const [toasts, setToasts] = React.useState([]);
  const toastTimers = React.useRef({});
  const dismissToast = React.useCallback((tid) => {
    setToasts(ts => ts.filter(t => t.tid !== tid));
    const h = toastTimers.current[tid];
    if (h) { clearTimeout(h); delete toastTimers.current[tid]; }
  }, []);
  const pushToast = React.useCallback((t) => {
    const tid = `${t.id || 'toast'}-${Date.now()}-${Math.floor(Math.random() * 1e4)}`;
    setToasts(ts => [{ ...t, tid }, ...ts].slice(0, 3));
    // Warnings stay until dismissed; everything else auto-clears.
    if (t.sev !== 'warning') {
      toastTimers.current[tid] = setTimeout(() => dismissToast(tid), 12000);
    }
  }, [dismissToast]);
  // Debug/support hook: window.__calmToast({sev:'warning', title:'…', body:'…'})
  React.useEffect(() => {
    window.__calmToast = pushToast;
    return () => { if (window.__calmToast === pushToast) delete window.__calmToast; };
  }, [pushToast]);

  // Proximity notifications
  const [notifEnabled, setNotifEnabled] = React.useState(false);
  const [userPos, setUserPos] = React.useState(null); // { lat, lon }
  const notifiedIds = React.useRef(new Set());

  const toggleNotif = React.useCallback(() => {
    if (notifEnabled) { setNotifEnabled(false); return; }
    if (!navigator.geolocation) { alert('Geolocation is not supported in this browser.'); return; }
    navigator.geolocation.getCurrentPosition(
      pos => {
        const lat = pos.coords.latitude, lon = pos.coords.longitude;
        setUserPos({ lat, lon });
        setNotifEnabled(true);
        pushToast({ sev: 'low', title: 'Proximity alerts on', body: 'You\'ll see a popup here when a warning or risk estimate is within 30 mi.' });
        if (pushState === 'subscribed') {
          navigator.serviceWorker.ready.then(reg => reg.pushManager.getSubscription()).then(sub => {
            if (!sub) return;
            fetch('/api/preview/push/location', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ endpoint: sub.endpoint, lat, lon }),
            }).catch(() => {});
          }).catch(() => {});
        }
      },
      () => { alert('Location access is required for proximity alerts.'); }
    );
  }, [notifEnabled, pushState, pushToast]);

  // Check proximity whenever live data refreshes
  React.useEffect(() => {
    if (!notifEnabled || !userPos) return;
    const RADIUS_MI = 30;
    const MI_PER_DEG = 69;
    const check = (items, labelFn, sevFn) => {
      items.forEach(item => {
        const lat = item.centroid_lat ?? item.lat;
        const lon = item.centroid_lon ?? item.lon;
        if (lat == null || lon == null) return;
        const dist = Math.sqrt(
          Math.pow((lat - userPos.lat) * MI_PER_DEG, 2) +
          Math.pow((lon - userPos.lon) * MI_PER_DEG * Math.cos(userPos.lat * Math.PI / 180), 2)
        );
        if (dist <= RADIUS_MI && !notifiedIds.current.has(item.id)) {
          notifiedIds.current.add(item.id);
          pushToast({
            id: item.id,
            sev: sevFn(item),
            title: labelFn(item),
            body: `${Math.round(dist)} mi away${(item.where || item.location) ? ' · ' + (item.where || item.location) : ''}` +
                  (item.calm_flagged ? ` · CALM flagged ${item.calm_flagged.minutes}m earlier` : ''),
          });
        }
      });
    };
    check(liveAlerts,       a => a.label,                                    a => a.sev);
    check(livePredictions,  p => `${(p.risk_level||p.sev||'').toUpperCase()} risk prediction`, p => p.sev);
  }, [liveAlerts, livePredictions, notifEnabled, userPos, pushToast]);

  // Fetch live data from preview API endpoints
  React.useEffect(() => {
    const isFile = window.location.protocol === 'file:';
    if (isFile) return;

    const fetchLive = async () => {
      try {
        const [predRes, alertRes] = await Promise.all([
          fetch('/api/preview/data/predictions'),
          fetch('/api/preview/data/alerts'),
        ]);
        if (predRes.ok) {
          const d = await predRes.json();
          setLiveDataSource('live');
          setScanMeta({
            scan_complete: d.scan_complete !== false,
            partial: !!d.partial,
            scan_phase: d.scan_phase,
            scan_in_progress: !!d.scan_in_progress,
            partial_available: !!d.partial_available,
            partial_scan_phase: d.partial_scan_phase,
            cache_time: d.cache_time,
            cached_at: d.cached_at,
            estimates_offline: !!d.estimates_offline,
            counts: d.counts || {},
            scan: d.scan || {},
          });
          if (d.scan_complete === false || d.partial) {
            setLiveDataSource('live');
          } else if (Array.isArray(d.predictions)) {
            setLivePredictions(d.predictions);
          }
        }
        if (alertRes.ok) {
          const d = await alertRes.json();
          if (d.alerts && d.alerts.length > 0) setLiveAlerts(d.alerts);
        }
      } catch (e) {
        console.warn('CALM preview: API unavailable, using mock data');
        setLiveDataSource(s => s === 'loading' ? 'mock' : s);
      }
    };
    fetchLive();
    const interval = setInterval(fetchLive, 60000);
    return () => clearInterval(interval);
  }, []);

  // Background storm-indices prefetch — top 8 items, staggered 1.5s apart, refresh every 5 min
  React.useEffect(() => {
    if (window.location.protocol === 'file:') return;
    if (!livePredictions.length && !liveAlerts.length) return;

    const alertItems = [...liveAlerts]
      .sort((a, b) => (a.sev === 'warning' ? -1 : b.sev === 'warning' ? 1 : 0))
      .slice(0, 4)
      .map(a => ({ id: a.id, lat: a.centroid_lat, lon: a.centroid_lon }))
      .filter(x => x.lat && x.lon);

    const predItems = [...livePredictions]
      .sort((a, b) => (b.conf || 0) - (a.conf || 0))
      .slice(0, 4)
      .map(p => ({ id: p.id, lat: p.lat, lon: p.lon }))
      .filter(x => x.lat && x.lon);

    const items = [...alertItems, ...predItems].slice(0, 8);

    let cancelled = false;
    const timers = [];

    const fetchOne = (item, delay) => {
      const t = setTimeout(async () => {
        if (cancelled) return;
        try {
          const r = await fetch(`/api/tornado/indices/json?lat=${item.lat}&lon=${item.lon}`);
          if (!r.ok || cancelled) return;
          const data = await r.json();
          if (data && !data.error) {
            setIndicesCache(prev => ({ ...prev, [item.id]: data }));
          }
        } catch (_) {}
      }, delay);
      timers.push(t);
    };

    items.forEach((item, i) => fetchOne(item, i * 1500));

    const refreshInterval = setInterval(() => {
      if (cancelled) return;
      items.forEach((item, i) => fetchOne(item, i * 1500));
    }, 5 * 60 * 1000);

    return () => {
      cancelled = true;
      timers.forEach(clearTimeout);
      clearInterval(refreshInterval);
    };
  }, [livePredictions, liveAlerts]);

  const accent = '#3b82f6';
  const T = useTheme(tk.theme, accent);
  const tkFull = { ...tk, typeface: TYPEFACES[tk.type] };

  const setTk = (next) => {
    setTkState(next);
    try { localStorage.setItem('calm-preview-tk', JSON.stringify(next)); } catch {}
  };

  React.useEffect(() => { localStorage.setItem('calm-preview-screen', screen); }, [screen]);

  // Per-screen document titles — hash routes are one URL to crawlers, but
  // distinct titles feed GA4 page tracking, browser history, and social UX.
  React.useEffect(() => {
    const titles = {
      home:   'CALM — Live Tornado Risk Map & Severe Weather Tracker',
      map:    'Live Storm Map · CALM',
      alerts: 'Active Weather Alerts · CALM',
      detail: 'Storm Detail · CALM',
      stats:  'Forecast Accuracy · CALM',
      about:  'How CALM Works · CALM',
      terms:  'Terms · CALM',
    };
    document.title = titles[screen] || 'CALM';
  }, [screen]);

  // Mirror screen/selected into browser history. `fromPopRef` suppresses the
  // push when the change *came from* Back/Forward, which would otherwise
  // re-push the entry the user just navigated away from and trap them.
  const fromPopRef = React.useRef(false);
  const histReadyRef = React.useRef(false);
  React.useEffect(() => {
    const hash = CALM_HASH_FOR(screen, selected);
    if (fromPopRef.current) { fromPopRef.current = false; return; }
    try {
      if (!histReadyRef.current) {
        // First render: replace, never push — otherwise the very first Back
        // press would land on a duplicate entry instead of leaving the app.
        histReadyRef.current = true;
        window.history.replaceState({ screen, selected }, '', hash);
        return;
      }
      if (window.location.hash !== hash) {
        window.history.pushState({ screen, selected }, '', hash);
      } else {
        window.history.replaceState({ screen, selected }, '', hash);
      }
    } catch (_) {}
  }, [screen, selected]);

  React.useEffect(() => {
    const onPop = (e) => {
      const st = e && e.state;
      const next = (st && st.screen && CALM_SCREENS.indexOf(st.screen) !== -1)
        ? { screen: st.screen, selected: st.selected != null ? st.selected : null }
        : CALM_ROUTE_FROM_HASH();   // hash typed by hand, or state lost
      fromPopRef.current = true;
      setScreen(next.screen);
      setSelected(next.selected);
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  // Detail is a floating overlay (2026-08-25): the previous screen stays
  // mounted underneath so the map/home shows through the blurred backdrop.
  // Hash routing (#detail/id), history, and deep links are unchanged — a
  // direct #detail load gets the map as its backdrop.
  const lastScreenRef = React.useRef('map');
  React.useEffect(() => { if (screen !== 'detail') lastScreenRef.current = screen; }, [screen]);
  const underScreen = screen === 'detail' ? lastScreenRef.current : screen;

  const showAlertOnMap = screen === 'map' && alertShown;
  const activePreds = livePredictions.filter(p => p && p.is_ml_prediction !== false && p.active);
  const activeCount = activePreds.length;

  return (
    <div style={{ position: 'fixed', inset: 0, top: 0, background: T.bg, color: T.fg, fontFamily: tkFull.typeface, overflow: 'hidden' }}>
      <DisclaimerModal T={T} tk={tkFull} />
      {screen === 'map' && !tutorialSeen && <TutorialModal T={T} tk={tkFull} onDone={() => { setTutorialSeen(true); markWhatsNewSeen(); }} />}
      {disclaimerDoneAtMount.current && tutorialSeen && !whatsNewSeen && (screen === 'home' || screen === 'map') && (
        <WhatsNewModal T={T} tk={tkFull}
          onDone={markWhatsNewSeen}
          onTour={() => {
            markWhatsNewSeen();
            try { localStorage.removeItem(TUTORIAL_KEY); } catch (_) {}
            setTutorialSeen(false);
            setScreen('map');
          }} />
      )}
      {underScreen === 'home'   && <HomeScreen T={T} tk={tkFull} setScreen={setScreen} setSelected={setSelected} livePredictions={livePredictions} liveAlerts={liveAlerts} liveDataSource={liveDataSource} scanMeta={scanMeta} indicesCache={indicesCache} userPos={userPos} />}
      {underScreen === 'map'    && <MapScreen T={T} tk={tkFull} setScreen={setScreen} selected={selected} setSelected={setSelected} alertShown={showAlertOnMap} setAlertShown={setAlertShown} livePredictions={livePredictions} liveAlerts={liveAlerts} liveDataSource={liveDataSource} scanMeta={scanMeta} radarFrames={radarFrames} userPos={userPos} indicesCache={indicesCache} />}
      {underScreen === 'alerts' && <AlertsScreen T={T} tk={tkFull} setScreen={setScreen} setSelected={setSelected} liveAlerts={liveAlerts} livePredictions={livePredictions} scanMeta={scanMeta} />}
      {underScreen === 'stats'  && <StatsScreen T={T} tk={tkFull} />}
      {underScreen === 'about'  && <AboutScreen T={T} tk={tkFull} setScreen={setScreen} />}
      {underScreen === 'terms'  && <TermsScreen T={T} tk={tkFull} setScreen={setScreen} />}
      {screen === 'detail' && <DetailScreen T={T} tk={tkFull} setScreen={setScreen} selectedId={selected} indicesCache={indicesCache} onClose={() => setScreen(lastScreenRef.current || 'map')} />}

      <TopBar screen={screen} setScreen={setScreen} tk={tkFull} T={T} alertCount={activeCount} activePreds={activePreds} liveDataSource={liveDataSource} scanMeta={scanMeta} notifEnabled={notifEnabled} onNotifToggle={toggleNotif} userPos={userPos} liveAlerts={liveAlerts} livePredictions={livePredictions} pushState={pushState} onPushToggle={togglePush} />

      <ToastStack toasts={toasts} T={T} tk={tkFull}
        onDismiss={dismissToast}
        onView={(t) => { dismissToast(t.tid); if (t.id) { setSelected(t.id); setScreen('detail'); } }} />

      {scanMeta && scanMeta.estimates_offline && (
        <div role="status" style={{
          position: 'fixed', left: '50%', transform: 'translateX(-50%)', bottom: isMobile ? 84 : 16, zIndex: 998,
          width: 'max-content', maxWidth: 'calc(100vw - 32px)', boxSizing: 'border-box', padding: '9px 16px', borderRadius: 10,
          background: 'rgba(10,14,23,.94)', border: `1px solid ${CC.warn}`, boxShadow: CC.shadowChrome,
          fontSize: 12.5, lineHeight: 1.45, color: CC.fg, textAlign: 'center', pointerEvents: 'none',
        }}>
          <strong style={{ color: CC.warn }}>CALM risk estimates are offline.</strong> Official NWS alerts are still shown.
        </div>
      )}

      {!isMobile && <div onClick={() => setTweaksVisible(v => !v)}
        style={{
          position: 'fixed', left: 16, bottom: 16, zIndex: 999,
          padding: '8px 14px', borderRadius: 10,
          background: 'rgba(10,14,23,.8)', backdropFilter: 'blur(12px)', WebkitBackdropFilter: 'blur(12px)',
          border: `1px solid ${CC.border2}`, boxShadow: CC.shadowChrome,
          fontSize: 11, fontWeight: 600, color: CC.text2, cursor: 'pointer',
          fontFamily: CC.mono, letterSpacing: '.04em',
        }}>
        ⚙ TWEAKS
      </div>}

      {!isMobile && <TweaksPanel tk={tk} setTk={setTk} visible={tweaksVisible} />}
    </div>
  );
}

// ── ToastStack — in-app alert popups (proximity alerts, status notices) ──────
// Fixed under the TopBar, severity-colored, newest on top. Warnings persist
// until dismissed; other severities auto-clear after 12 s (see pushToast).
function ToastStack({ toasts, onDismiss, onView, T, tk }) {
  if (!toasts.length) return null;
  const sevColor = s => ccColor(s);
  return (
    <div style={{
      position: 'fixed', top: 78, left: '50%', transform: 'translateX(-50%)',
      zIndex: 7000, display: 'flex', flexDirection: 'column', gap: 8,
      width: 'min(430px, calc(100vw - 20px))', fontFamily: CC.sans,
      pointerEvents: 'none',
    }}>
      {toasts.map(t => {
        const c = sevColor(t.sev);
        const fg = ccTextColor(t.sev);
        return (
          <div key={t.tid} style={{
            pointerEvents: 'auto', display: 'flex', alignItems: 'center', gap: 10,
            padding: '12px 14px', borderRadius: 14,
            background: CC.glassStrong, backdropFilter: 'blur(14px)', WebkitBackdropFilter: 'blur(14px)',
            border: `1px solid ${CC.divider}`, borderLeft: `4px solid ${c}`,
            boxShadow: '0 10px 40px rgba(0,0,0,.5)',
            animation: 'calmToastIn 0.25s ease',
          }}>
            <CCBlinkDot color={c} size={8} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <CCEyebrow size={11} spacing=".12em" color={fg} style={{ marginBottom: 3 }}>{t.title}</CCEyebrow>
              {t.body && <div style={{ fontSize: 12, color: CC.text3, lineHeight: 1.4, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{t.body}</div>}
            </div>
            {t.id && <CCButton variant="tinted" size="sm" onClick={() => onView(t)}>View</CCButton>}
            <div onClick={() => onDismiss(t.tid)} style={{ fontSize: 14, color: CC.muted, cursor: 'pointer', padding: '6px 8px', flexShrink: 0, lineHeight: 1 }}>✕</div>
          </div>
        );
      })}
    </div>
  );
}

const DISCLAIMER_KEY_MODAL = DISCLAIMER_KEY; // alias for clarity

function DisclaimerModal({ T, tk }) {
  const [open, setOpen]       = React.useState(false);
  const [checked, setChecked] = React.useState(false);
  React.useEffect(() => { if (!localStorage.getItem(DISCLAIMER_KEY)) setOpen(true); }, []);
  function accept() {
    if (!checked) return;
    localStorage.setItem(DISCLAIMER_KEY, Date.now().toString());
    setOpen(false);
  }
  if (!open) return null;

  const items = [
    { icon: '🧪', title: 'Experimental system',        body: "CALM scores storms from weather conditions and radar, and the method is still being refined. Its estimates are probabilities — not official forecasts." },
    { icon: '⚠️', title: 'False positives and misses occur', body: 'CALM may alert in areas with no tornado and may miss events that do occur. Never rely on it exclusively.' },
    { icon: '🚨', title: 'No liability for damages',      body: 'CALM and its developers accept no responsibility for any injury, death, property damage, or loss arising from use of this platform.' },
    { icon: '🛡️', title: 'Supplemental tool only',        body: 'CALM is designed to supplement — never replace — official NWS warnings, Wireless Emergency Alerts, and emergency guidance.' },
  ];

  return (
    <div style={{ position: 'fixed', inset: 0, zIndex: 9000, display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 16, background: 'rgba(10,14,23,.82)', backdropFilter: 'blur(6px)', WebkitBackdropFilter: 'blur(6px)' }}>
      <div style={{ width: '100%', maxWidth: 500, background: CC.disc, border: `1px solid ${CC.divider}`, borderRadius: 20, overflow: 'hidden', boxShadow: '0 32px 80px rgba(0,0,0,.55)', fontFamily: CC.sans, color: CC.fg, maxHeight: '92vh', display: 'flex', flexDirection: 'column', animation: 'rise .5s ease-out both' }}>
        <div style={{ height: 4, background: 'linear-gradient(to right, #eab308, #f97316, #ef4444)', flexShrink: 0 }} />
        <div style={{ padding: '24px 28px 20px', overflowY: 'auto', flex: 1 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 14, marginBottom: 20 }}>
            <div style={{ width: 42, height: 42, borderRadius: '50%', background: ccAlpha(CC.tiers.low, .15), border: `1px solid ${ccAlpha(CC.tiers.low, .35)}`, display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 20, flexShrink: 0 }}>⚠️</div>
            <div>
              <CCEyebrow spacing=".14em" color={CC.warn}>Before you continue</CCEyebrow>
              <div style={{ fontSize: 16, fontWeight: 700, color: CC.fg, marginTop: 4 }}>Important Safety Disclaimer</div>
              <div style={{ fontSize: 11, color: CC.muted, marginTop: 2 }}>Read carefully before continuing</div>
            </div>
          </div>
          <div style={{ background: ccAlpha(CC.danger, .1), border: `1px solid ${ccAlpha(CC.danger, .4)}`, borderRadius: 10, padding: '12px 16px', marginBottom: 20, display: 'flex', gap: 10 }}>
            <span style={{ flexShrink: 0, marginTop: 1 }}>🛡️</span>
            <p style={{ fontSize: 12, color: CC.dangerSoft, lineHeight: 1.6, margin: 0 }}>
              <strong>CALM is NOT an official weather warning service.</strong> Always follow{' '}
              <a href="https://www.weather.gov" target="_blank" rel="noopener noreferrer" style={{ color: CC.accent2, textDecoration: 'underline' }}>National Weather Service</a>{' '}
              warnings, NOAA Weather Radio, and local emergency management for all life-safety decisions.
            </p>
          </div>
          {items.map(item => (
            <div key={item.title} style={{ display: 'flex', gap: 12, marginBottom: 14 }}>
              <span style={{ fontSize: 15, flexShrink: 0, marginTop: 1 }}>{item.icon}</span>
              <p style={{ fontSize: 13, color: CC.text2, lineHeight: 1.55, margin: 0 }}>
                <span style={{ fontWeight: 600, color: CC.fg }}>{item.title} — </span>{item.body}
              </p>
            </div>
          ))}
          <CCRule style={{ margin: '18px 0' }} />
          <label style={{ display: 'flex', alignItems: 'flex-start', gap: 12, cursor: 'pointer', marginBottom: 16 }}>
            <input type="checkbox" checked={checked} onChange={e => setChecked(e.target.checked)}
              style={{ width: 16, height: 16, marginTop: 2, cursor: 'pointer', accentColor: '#eab308', flexShrink: 0 }} />
            <span style={{ fontSize: 12, color: CC.muted, lineHeight: 1.65 }}>
              I understand that CALM is an experimental research tool, not an official warning service, and I will not rely on it exclusively for emergency decisions. I accept full responsibility for my use of this platform.
            </span>
          </label>
          {/* The accept button keeps its amber gate colour — it is the one
              control in the app that must not read as a routine primary CTA. */}
          <button onClick={accept} disabled={!checked} style={{
            width: '100%', padding: '13px', borderRadius: 10, fontSize: 14, fontWeight: 700,
            cursor: checked ? 'pointer' : 'not-allowed', border: `1px solid ${checked ? '#eab308' : CC.border2}`,
            background: checked ? '#eab308' : CC.soft, color: checked ? '#000' : CC.muted,
            boxShadow: checked ? '0 8px 30px rgba(234,179,8,.35)' : 'none',
            transition: 'all 0.15s', fontFamily: CC.sans,
          }}>
            I Understand — Continue to CALM
          </button>
          <p style={{ fontSize: 10, color: CC.muted, textAlign: 'center', marginTop: 12 }}>
            This acknowledgement is saved in your browser. You won't see it again unless you clear site data.
          </p>
        </div>
      </div>
    </div>
  );
}

// What's-new panel for returning users (2026-08). Shown once to anyone who
// already dismissed the tour, so features added since don't stay hidden.
// Bump WHATSNEW_KEY's date suffix and rewrite `items` for the next batch.
function WhatsNewModal({ T, tk, onDone, onTour }) {
  const accent = '#3b82f6';
  const items = [
    { icon: '⚡', title: 'Live lightning',
      body: 'GOES-East satellite total lightning on the map — including the in-cloud flashes ground networks miss — plus a "Lightning near you" card on Home.' },
    { icon: '📡', title: 'Local radar, four ways',
      body: 'Switch from the national mosaic to the nearest NEXRAD site and animate reflectivity, velocity, CC or ZDR. Pin a site or let AUTO follow the map.' },
    { icon: '◧', title: 'Regrouped controls',
      body: 'Radar, Alerts and Layers now live in tidy dropdowns on desktop and a Layers sheet on mobile — no more cryptic chip row.' },
    { icon: '🕐', title: '"CALM flagged early" badges',
      body: 'When CALM identified a warned area before the official NWS warning, the alert now says so — and by how many minutes.' },
    { icon: '🔔', title: 'In-app alert popups',
      body: 'Proximity alerts appear inside CALM instead of as browser notifications. Location permission is all they need now.' },
    { icon: '👆', title: 'Floating detail cards',
      body: 'Storms, alerts and map taps open over the map instead of replacing it. Press Esc or tap outside to close.' },
  ];

  return (
    <div style={{ position: 'fixed', inset: 0, zIndex: 8500, display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 16, background: 'rgba(10,14,23,.72)', backdropFilter: 'blur(6px)', WebkitBackdropFilter: 'blur(6px)' }}>
      <div style={{ width: '100%', maxWidth: 520, background: CC.disc, border: `1px solid ${CC.divider}`, borderRadius: 20, overflow: 'hidden', boxShadow: '0 32px 80px rgba(0,0,0,.55)', fontFamily: CC.sans, color: CC.fg, maxHeight: '92vh', display: 'flex', flexDirection: 'column', animation: 'rise .5s ease-out both' }}>
        <div style={{ height: 4, background: `linear-gradient(to right, ${accent}, #6f9bd3, #FFD700)`, flexShrink: 0 }} />
        <div style={{ padding: '24px 28px 8px', flexShrink: 0 }}>
          <CCEyebrow spacing=".14em" color={CC.accentFg}>New in CALM</CCEyebrow>
          <div style={{ fontSize: 21, fontWeight: 700, color: CC.fg, letterSpacing: '-.02em', marginTop: 8 }}>A few things have changed</div>
          <div style={{ fontSize: 13, color: CC.text2, marginTop: 6, lineHeight: 1.55 }}>
            Here's what's landed since you were last shown around.
          </div>
        </div>
        <div style={{ padding: '14px 28px 4px', overflowY: 'auto', flex: 1 }}>
          {items.map(it => (
            <div key={it.title} style={{ display: 'flex', gap: 13, marginBottom: 16 }}>
              <div style={{ width: 34, height: 34, borderRadius: 10, background: CC.soft, border: `1px solid ${CC.divider}`, display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 15, flexShrink: 0 }}>{it.icon}</div>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontSize: 13.5, fontWeight: 700, color: CC.fg, marginBottom: 3 }}>{it.title}</div>
                <div style={{ fontSize: 12.5, color: CC.text2, lineHeight: 1.55 }}>{it.body}</div>
              </div>
            </div>
          ))}
        </div>
        <div style={{ display: 'flex', gap: 10, padding: '14px 28px 22px', borderTop: `1px solid ${CC.divider}`, flexShrink: 0 }}>
          <CCButton variant="secondary" onClick={onTour}>Take the tour</CCButton>
          <CCButton variant="primary" onClick={onDone} style={{ flex: 1 }}>Got it</CCButton>
        </div>
      </div>
    </div>
  );
}

function TutorialModal({ T, tk, onDone }) {
  const [step, setStep] = React.useState(0);
  const accent = '#3b82f6';

  const steps = [
    {
      icon: '🌪️',
      title: 'Welcome to CALM',
      body: 'CALM is a real-time tornado and severe weather monitoring platform built on live radar and weather data. Here\'s a quick tour of what the map shows and how to use it.',
      note: null,
    },
    {
      icon: '🤖',
      title: 'Risk Estimates',
      body: 'Colored circles on the map are CALM\'s tornado risk estimates. Each one is a scan point where CALM evaluated live radar and atmospheric conditions. Tap any circle to open its full breakdown.',
      detail: [
        { color: '#22c55e', label: 'Very Low / Low', desc: 'Minimal tornado threat. Conditions are generally calm.' },
        { color: '#eab308', label: 'Moderate', desc: 'Elevated threat. Monitor conditions closely.' },
        { color: '#f97316', label: 'High', desc: 'Significant risk. Take precautions.' },
        { color: '#ef4444', label: 'Extreme', desc: 'Dangerous conditions. Seek shelter.' },
      ],
      note: null,
    },
    {
      icon: '🚨',
      title: 'NWS Alerts',
      body: 'Colored polygons show active National Weather Service alerts. These are official government-issued warnings and watches — always prioritize these for safety decisions. Use the Alerts control to filter which types appear.',
      detail: [
        { color: '#ef4444', label: 'Tornado Warning', desc: 'A tornado has been detected or is imminent. Take shelter NOW.' },
        { color: '#f97316', label: 'Severe T-Storm Warning', desc: 'Severe thunderstorm with damaging winds or large hail.' },
        { color: '#eab308', label: 'Tornado Watch', desc: 'Conditions favorable for tornado development. Stay alert.' },
        { color: '#a855f7', label: 'Other Alerts', desc: 'Flood warnings, winter storms, and other hazards.' },
      ],
      note: 'When CALM had flagged a warned area before the NWS warning arrived, the alert carries a "CALM flagged early" badge showing how many minutes ahead.',
    },
    {
      icon: '📡',
      title: 'Radar — National & Local',
      body: 'The map animates NEXRAD radar so you can watch storms move. The Radar control switches between the national mosaic and a single nearby radar site.',
      bullets: [
        'National: full-country loop — scrub it with the timeline at the bottom',
        'Local: the nearest site in REF (reflectivity), VEL (velocity), CC or ZDR',
        'AUTO follows the map as you pan, or pin a specific radar site',
        'Bright reds and purples mark the heaviest precipitation',
      ],
      note: null,
    },
    {
      icon: '◧',
      title: 'Map Layers',
      body: 'Open the Layers control to stack extra data over the radar. Everything is off by default — turn on only what you want to see.',
      bullets: [
        'SPC outlooks — Day 1/2/3 severe-weather risk areas; tap a region for details',
        'Rotation track — 60-minute swath of measured low-level rotation',
        'HD radar — 1 km MRMS imagery that stays sharp when you zoom in',
        'CALM monitoring zones — a soft field showing where CALM is watching',
      ],
      note: null,
    },
    {
      icon: '⚡',
      title: 'Lightning',
      body: 'CALM tracks total lightning from the GOES-East satellite — both cloud-to-ground strikes and the in-cloud flashes that ground networks miss.',
      bullets: [
        'Turn on the Lightning layer to see live flashes on the map',
        'The "Lightning near you" card on Home gives distance, direction and trend',
        'Satellite lightning is total lightning — individual flashes aren\'t typed',
      ],
      note: null,
    },
    {
      icon: '🔔',
      title: 'Alerts Near You',
      body: 'Tap the bell in the top bar and CALM will pop up an alert inside the app whenever a warning or risk estimate lands within 30 miles of you.',
      bullets: [
        'Only location permission is needed — no browser notification prompt',
        'Warnings stay until you dismiss them; lesser alerts clear themselves',
        'Tap "View" on a popup to jump straight to that storm',
        'The second bell adds push notifications for when CALM isn\'t open',
      ],
      note: null,
    },
    {
      icon: '👆',
      title: 'Tap Anywhere',
      body: 'Tap any point on the map to inspect it: CAPE, shear, tornado parameters and live radar imagery for that exact spot — no storm required.',
      bullets: [
        'Tap a storm, alert or risk estimate for its full detail card',
        'Cards float over the map — press Esc or tap outside to close',
      ],
      note: null,
    },
    {
      icon: '⚠️',
      title: 'One important reminder',
      body: 'CALM is an experimental research tool — not an official warning system. Always rely on official NWS warnings, NOAA Weather Radio, and local emergency management for life-safety decisions.',
      note: 'Curious how well it actually works? The Stats screen shows CALM\'s real performance against SPC storm reports and NWS warnings.',
    },
  ];

  const s = steps[step];
  const isLast = step === steps.length - 1;
  const progress = ((step + 1) / steps.length) * 100;

  return (
    <div style={{ position: 'fixed', inset: 0, zIndex: 8000, display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 20, background: 'rgba(10,14,23,.68)', backdropFilter: 'blur(6px)', WebkitBackdropFilter: 'blur(6px)' }}>
      <div style={{ width: '100%', maxWidth: 480, background: CC.disc, border: `1px solid ${CC.divider}`, borderRadius: 20, overflow: 'hidden', boxShadow: '0 32px 80px rgba(0,0,0,.55)', fontFamily: CC.sans, color: CC.fg, animation: 'rise .5s ease-out both' }}>
        <div style={{ height: 3, background: CC.divider }}>
          <div style={{ height: '100%', width: `${progress}%`, background: accent, boxShadow: CC.glowAccent, transition: 'width 0.3s ease' }} />
        </div>
        <div style={{ padding: '28px 30px 24px' }}>
          <CCMono size={11} weight={700} color={CC.muted} style={{ display: 'block', letterSpacing: '.1em', marginBottom: 16 }}>Step {step + 1} of {steps.length}</CCMono>
          <div style={{ display: 'flex', alignItems: 'center', gap: 14, marginBottom: 16 }}>
            <div style={{ width: 48, height: 48, borderRadius: 14, background: ccAlpha(accent, .12), border: `1px solid ${ccAlpha(accent, .3)}`, display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 24, flexShrink: 0 }}>{s.icon}</div>
            <div style={{ fontSize: 20, fontWeight: 700, color: CC.fg, lineHeight: 1.2, letterSpacing: '-.01em' }}>{s.title}</div>
          </div>
          <div style={{ fontSize: 14, color: CC.text2, lineHeight: 1.65, marginBottom: s.detail || s.bullets ? 18 : 0 }}>{s.body}</div>
          {s.detail && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {s.detail.map(d => (
                <CCTile key={d.label} radius={10} padding="10px 14px" style={{ display: 'flex', alignItems: 'flex-start', gap: 10, border: `1px solid ${CC.divider}` }}>
                  <div style={{ width: 12, height: 12, borderRadius: '50%', background: d.color, boxShadow: `0 0 10px ${d.color}`, flexShrink: 0, marginTop: 3 }} />
                  <div>
                    <div style={{ fontSize: 12, fontWeight: 700, color: CC.fg }}>{d.label}</div>
                    <div style={{ fontSize: 11.5, color: CC.muted, marginTop: 1, lineHeight: 1.5 }}>{d.desc}</div>
                  </div>
                </CCTile>
              ))}
            </div>
          )}
          {s.bullets && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {s.bullets.map(b => (
                <div key={b} style={{ display: 'flex', gap: 10, alignItems: 'flex-start' }}>
                  <div style={{ width: 5, height: 5, borderRadius: '50%', background: accent, flexShrink: 0, marginTop: 6 }} />
                  <div style={{ fontSize: 13, color: CC.text2, lineHeight: 1.55 }}>{b}</div>
                </div>
              ))}
            </div>
          )}
          {s.note && (
            <div style={{ marginTop: 16, padding: '12px 16px', borderRadius: 10, background: ccAlpha(accent, .1), border: `1px solid ${ccAlpha(accent, .3)}`, fontSize: 12.5, color: CC.text3, lineHeight: 1.6 }}>
              💡 {s.note}
            </div>
          )}
        </div>
        <div style={{ display: 'flex', gap: 10, padding: '0 30px 24px', alignItems: 'center' }}>
          {step > 0 && <CCButton variant="secondary" size="sm" onClick={() => setStep(s => s - 1)}>← Back</CCButton>}
          <div style={{ flex: 1 }} />
          <div onClick={() => { localStorage.setItem(TUTORIAL_KEY, '1'); onDone(); }} style={{ fontSize: 12, color: CC.muted, cursor: 'pointer', textDecoration: 'underline', textUnderlineOffset: 3 }}>Skip tour</div>
          <CCButton variant="primary" size="sm"
            style={isLast ? { background: '#16a34a', boxShadow: '0 8px 30px rgba(22,163,74,.4)' } : {}}
            onClick={() => { if (isLast) { localStorage.setItem(TUTORIAL_KEY, '1'); onDone(); } else setStep(s => s + 1); }}>
            {isLast ? 'Start exploring →' : 'Next →'}
          </CCButton>
        </div>
      </div>
    </div>
  );
}

ReactDOM.createRoot(document.getElementById('root')).render(<App />);
