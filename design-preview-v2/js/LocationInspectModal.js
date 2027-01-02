// LocationInspectModal.js — location inspection modal

function LocationInspectModal({ T, tk, lat, lon, livePredictions, liveAlerts, onClose }) {
  const isMobile = useIsMobile();
  const accent = CC.accent;
  const [data, setData]             = React.useState(null);
  const [loading, setLoading]       = React.useState(true);
  const [nexradTab, setNexradTab]   = React.useState('reflectivity');
  const [nexradLoaded,   setNexradLoaded]   = React.useState(false);
  const [srvLoaded,      setSrvLoaded]      = React.useState(false);
  const [nexradErr,  setNexradErr]  = React.useState(false);
  const [srvErr,     setSrvErr]     = React.useState(false);
  // Which velocity product the server actually returned. The endpoint falls back
  // N0S -> N0U -> N0V and only N0S is storm-relative, so the label is read from
  // the response headers rather than assumed.
  const [srvProduct, setSrvProduct] = React.useState(null);
  const [srvBlobUrl, setSrvBlobUrl] = React.useState(null);

  const [locationName, setLocationName] = React.useState(null);

  React.useEffect(() => {
    setLoading(true); setData(null); setLocationName(null);
    setNexradLoaded(false); setSrvLoaded(false);
    setNexradErr(false); setSrvErr(false);

    // Reverse geocode via Nominatim (free, no key)
    fetch(`https://nominatim.openstreetmap.org/reverse?format=json&lat=${lat.toFixed(5)}&lon=${lon.toFixed(5)}`, {
      headers: { 'Accept-Language': 'en' },
    })
      .then(r => r.ok ? r.json() : null)
      .then(geo => {
        if (!geo || !geo.address) return;
        const a = geo.address;
        const place = a.city || a.town || a.village || a.hamlet || a.county || '';
        const state = a.state_code || a.state || '';
        if (place) setLocationName(state ? `${place}, ${state}` : place);
      })
      .catch(() => {});

    fetch(`/api/tornado/indices/json?lat=${lat.toFixed(4)}&lon=${lon.toFixed(4)}`)
      .then(r => r.ok ? r.json() : null)
      .then(d => { setData(d && !d.error ? d : null); setLoading(false); })
      .catch(() => setLoading(false));
  }, [lat, lon]);

  // Esc dismisses — this is an overlay, not a page.
  React.useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose && onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const d = data ? {
    cape:  data.cape  ?? data.cape_j_kg         ?? null,
    // Use 0-1km SRH (tornado-relevant) — not 0-3km helicity
    srh:   data.srh_01_km_m2_s2 ?? data.srh_01km ?? data.srh_01_km ?? null,
    stp:   data.stp   ?? data.significant_tornado ?? null,
    scp:   data.scp   ?? data.supercell_composite ?? null,
    shear: data.wind_shear ?? data.wind_shear_knots ?? null,
  } : null;

  const stpVal    = d ? (parseFloat(d.stp) || 0) : 0;
  const stpRisk   = stpVal >= 4 ? 'EXTREME' : stpVal >= 2 ? 'HIGH' : stpVal >= 1 ? 'MODERATE' : 'LOW';

  // Cross-reference active model predictions near this click point
  const nearbyPred = React.useMemo(() => {
    if (!Array.isArray(livePredictions)) return null;
    const rank = { extreme: 4, high: 3, moderate: 2, low: 1 };
    let best = null;
    for (const p of livePredictions) {
      if (p.lat == null || p.lon == null) continue;
      const miles = Math.hypot(
        (p.lat - lat) * 69,
        (p.lon - lon) * 69 * Math.cos(lat * Math.PI / 180)
      );
      if (miles > 25) continue;
      const r = (p.risk_level || p.sev || 'low').toLowerCase();
      if (!best || (rank[r] || 0) > (rank[(best.risk_level||best.sev||'low').toLowerCase()] || 0)) {
        best = { ...p, _miles: miles };
      }
    }
    return best;
  }, [livePredictions, lat, lon]);

  const predRisk  = nearbyPred ? (nearbyPred.risk_level || nearbyPred.sev || '').toUpperCase() : null;
  const nearbyPredChance = React.useMemo(() => {
    if (!nearbyPred) return null;
    const percentRaw = nearbyPred.calm_probability_percent ?? nearbyPred.conf ?? nearbyPred.formation_chance ?? nearbyPred.chance;
    if (percentRaw != null && percentRaw !== '') {
      const pct = Number(percentRaw);
      if (Number.isFinite(pct)) return Math.round(pct <= 1 ? pct * 100 : pct);
    }
    const probabilityRaw = nearbyPred.calm_probability ?? nearbyPred.tornado_probability ?? nearbyPred.probability;
    if (probabilityRaw != null && probabilityRaw !== '') {
      const prob = Number(probabilityRaw);
      if (Number.isFinite(prob)) return Math.round(prob <= 1 ? prob * 100 : prob);
    }
    return null;
  }, [nearbyPred]);
  const rankMap   = { EXTREME: 4, HIGH: 3, MODERATE: 2, LOW: 1 };
  const riskLabel = (predRisk && (rankMap[predRisk] || 0) > (rankMap[stpRisk] || 0)) ? predRisk : stpRisk;
  const headerBg  = riskLabel === 'EXTREME' ? '#7b2b23' : riskLabel === 'HIGH' ? '#C4463B' : riskLabel === 'MODERATE' ? '#d97a3a' : '#1e3a5f';

  const nearbyAlerts = liveAlerts.filter(a => {
    if (!a.centroid_lat || !a.centroid_lon) return false;
    return Math.hypot((a.centroid_lat - lat) * 69, (a.centroid_lon - lon) * 69 * Math.cos(lat * Math.PI / 180)) < 125;
  });
  const hasAlert = nearbyAlerts.length > 0;
  const alertHeaderBg = hasAlert
    ? ({ warning: '#C4463B', svr: '#c9a84a', watch: '#d97a3a', flood: '#6f9bd3' }[nearbyAlerts[0].sev] || '#C4463B')
    : headerBg;

  const heroCards = [
    { k: 'CAPE',  v: d ? (d.cape  != null ? `${Math.round(d.cape)} J/kg`   : '—') : '—', sub: 'Convective potential' },
    { k: 'SRH',   v: d ? (d.srh   != null ? `${Math.round(d.srh)} m²/s²`  : '—') : '—', sub: '0–1km helicity' },
    { k: 'STP',   v: d ? (d.stp   != null ? `${(+d.stp).toFixed(1)}`       : '—') : '—', sub: 'Tornado parameter' },
    { k: 'SCP',   v: d ? (d.scp   != null ? `${(+d.scp).toFixed(1)}`       : '—') : '—', sub: 'Supercell composite' },
  ];

  // Qualitative level per ingredient. Thresholds match the "Weather ingredients
  // explained" tables on the About page so the two never disagree. Without
  // these the panel was a verbatim repeat of the hero cards above it, and the
  // raw numbers ("2560 J/kg", "85 m²/s²") mean nothing to a non-forecaster.
  const _lvl = (val, bands) => {
    if (val == null) return null;
    for (const [limit, label, color] of bands) if (val < limit) return { label, color };
    const last = bands[bands.length - 1];
    return { label: last[1], color: last[2] };
  };
  const CAPE_BANDS  = [[1000, 'Marginal', '#b5912a'], [2500, 'Moderate', '#c47c2b'], [4000, 'Large', '#c4463b'], [Infinity, 'Extreme', '#7b2b23']];
  const SRH_BANDS   = [[150, 'Weak', '#2e6b4a'], [300, 'Moderate', '#c47c2b'], [500, 'Large', '#c4463b'], [Infinity, 'Extreme', '#7b2b23']];
  const STP_BANDS   = [[0.5, 'Near zero', '#2e6b4a'], [1, 'Low', '#b5912a'], [3, 'Moderate', '#c47c2b'], [Infinity, 'High', '#c4463b']];
  const SCP_BANDS   = [[1, 'Near zero', '#2e6b4a'], [4, 'Weak', '#b5912a'], [8, 'Moderate', '#c47c2b'], [Infinity, 'Strong', '#c4463b']];
  const SHEAR_BANDS = [[25, 'Weak', '#2e6b4a'], [40, 'Moderate', '#c47c2b'], [60, 'Strong', '#c4463b'], [Infinity, 'Extreme', '#7b2b23']];

  const ingredients = d ? [
    { k: 'CAPE',       v: d.cape  != null ? Math.round(d.cape)  : null, u: 'J/kg',  pct: Math.min(99, Math.round((d.cape||0)/40)),   lvl: _lvl(d.cape,  CAPE_BANDS) },
    { k: '0–1km SRH',  v: d.srh   != null ? Math.round(d.srh)   : null, u: 'm²/s²', pct: Math.min(99, Math.round((d.srh||0)/3)),     lvl: _lvl(d.srh,   SRH_BANDS) },
    { k: 'STP',        v: d.stp   != null ? (+d.stp).toFixed(1) : null, u: '',      pct: Math.min(99, Math.round((d.stp||0)*10)),    lvl: _lvl(d.stp   != null ? +d.stp   : null, STP_BANDS) },
    { k: 'SCP',        v: d.scp   != null ? (+d.scp).toFixed(1) : null, u: '',      pct: Math.min(99, Math.round((d.scp||0)*10)),    lvl: _lvl(d.scp   != null ? +d.scp   : null, SCP_BANDS) },
    { k: 'Wind Shear', v: d.shear != null ? Math.round(d.shear) : null, u: 'kt',    pct: Math.min(99, Math.round((d.shear||0)*2)),   lvl: _lvl(d.shear != null ? +d.shear : null, SHEAR_BANDS) },
  ] : [];

  const qLat = lat.toFixed(4), qLon = lon.toFixed(4);
  const nexradSrc    = `/api/tornado/nexrad?lat=${qLat}&lon=${qLon}`;
  const srvSrc       = `/api/tornado/nexrad-srv?lat=${qLat}&lon=${qLon}`;

  // Load the velocity image via fetch (not <img src>) so the X-CALM-Radar-*
  // response headers are readable — that's how the panel knows whether it is
  // showing storm-relative or base velocity instead of guessing "SRV".
  React.useEffect(() => {
    let cancelled = false;
    let objUrl = null;
    setSrvBlobUrl(null); setSrvProduct(null); setSrvErr(false); setSrvLoaded(false);
    fetch(srvSrc)
      .then(r => {
        if (!r.ok) throw new Error('velocity unavailable');
        const codeRaw = r.headers.get('X-CALM-Radar-Product-Code');
        const meta = {
          product:       r.headers.get('X-CALM-Radar-Product') || null,
          code:          codeRaw ? parseInt(codeRaw, 10) : null,
          // Trust the server's explicit flag; fall back to the product code.
          stormRelative: (r.headers.get('X-CALM-Radar-Storm-Relative') || '') === 'true',
          label:         r.headers.get('X-CALM-Radar-Label') || null,
          site:          r.headers.get('X-CALM-Radar-Site') || null,
          scanTime:      r.headers.get('X-CALM-Radar-Scan-Time') || null,
        };
        return r.blob().then(blob => ({ blob, meta }));
      })
      .then(({ blob, meta }) => {
        if (cancelled) return;
        objUrl = URL.createObjectURL(blob);
        setSrvBlobUrl(objUrl);
        setSrvProduct(meta);
        setSrvLoaded(true);
      })
      .catch(() => { if (!cancelled) { setSrvErr(true); setSrvLoaded(true); } });
    return () => {
      cancelled = true;
      if (objUrl) URL.revokeObjectURL(objUrl);   // don't leak blobs across clicks
    };
  }, [srvSrc]);

  // "Velocity" only until we know; then name the real product.
  const velLabel = srvProduct
    ? (srvProduct.label || (srvProduct.stormRelative ? 'SRV' : 'Base Velocity'))
    : 'Velocity';

  // Reflectivity scan time. The image burns in a UTC stamp ("Created: ...Z")
  // which most users can't read and which hides staleness, so fetch the
  // header and render it in the viewer's own timezone with an age.
  const [refScanTime, setRefScanTime] = React.useState(null);
  React.useEffect(() => {
    let cancelled = false;
    setRefScanTime(null);
    fetch(nexradSrc, { method: 'GET' })
      .then(r => { if (r.ok) return r.headers.get('X-CALM-Radar-Scan-Time'); return null; })
      .then(ts => { if (!cancelled && ts) setRefScanTime(ts); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [nexradSrc]);

  const fmtScan = (iso) => {
    if (!iso) return null;
    const dt = new Date(iso);
    if (isNaN(dt.getTime())) return null;
    const mins = Math.max(0, Math.round((Date.now() - dt.getTime()) / 60000));
    const clock = dt.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZoneName: 'short' });
    const age = mins < 1 ? 'just now' : mins === 1 ? '1 min ago' : `${mins} min ago`;
    return { clock, age, stale: mins >= 15 };
  };
  const activeScan = fmtScan(nexradTab === 'srv'
    ? (srvProduct && srvProduct.scanTime)
    : refScanTime);

  const now = new Date().toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZoneName: 'short' });

  // Rich plain-English caption
  const inspectCaption = (() => {
    if (loading) return 'Querying NOAA HRRR/RAP for live atmospheric data at this point…';
    if (!d) return 'No atmospheric data available for this location. This point may be outside the continental U.S. or data is temporarily unavailable.';

    const vrotOverride = nearbyPred && nearbyPred.vrot_override;
    const tdsDetected  = nearbyPred && nearbyPred.tds_detected;
    const vrotKt       = nearbyPred && nearbyPred.vrot_kt ? Math.round(nearbyPred.vrot_kt) : null;
    const vrotSite     = nearbyPred ? nearbyPred.vrot_site : null;
    const predClose    = nearbyPred && nearbyPred._miles < 5;
    const predMiles    = nearbyPred ? Math.round(nearbyPred._miles) : null;
    const torWarn      = nearbyAlerts.some(a => a.sev === 'warning');
    const svrWarn      = nearbyAlerts.some(a => a.sev === 'svr');
    const alertCount   = nearbyAlerts.length;

    const cape = d.cape != null ? parseFloat(d.cape) : null;
    const stp  = d.stp  != null ? parseFloat(d.stp)  : 0;
    const scp  = d.scp  != null ? parseFloat(d.scp)  : 0;
    const srh  = d.srh  != null ? parseFloat(d.srh)  : 0;

    const capeWord = cape == null ? null
      : cape >= 3000 ? 'extreme instability' : cape >= 2000 ? 'very strong instability'
      : cape >= 1500 ? 'strong instability'  : cape >= 1000 ? 'moderate instability'
      : 'limited instability';

    const stpWord = stp >= 2 ? 'strongly supportive of significant tornado development'
      : stp >= 1 ? 'supportive of tornado development'
      : stp >= 0.5 ? 'marginally supportive of tornado development'
      : 'below tornado-favorable threshold';

    const alertSuffix = torWarn
      ? ' An official NWS tornado warning is active in this area.'
      : svrWarn
        ? ` ${alertCount} severe thunderstorm warning${alertCount > 1 ? 's are' : ' is'} active within 125 miles.`
        : alertCount > 0
          ? ` ${alertCount} NWS alert${alertCount > 1 ? 's are' : ' is'} active within 125 miles.`
          : ' No active NWS warnings near this point.';

    // Tier 1: TDS + Vrot — tornado physically confirmed on ground
    if (vrotOverride && tdsDetected) {
      const ktStr   = vrotKt   ? ` at ${vrotKt} kt`    : '';
      const siteStr = vrotSite ? ` on ${vrotSite}` : '';
      return `A tornado debris signature was detected${siteStr}${ktStr} — debris lofting is consistent with a tornado in progress near this area. Monitor official NWS alerts immediately. The atmosphere is ${stpWord}.`;
    }

    // Tier 2: Vrot override — direct radar evidence of rotation
    if (vrotOverride) {
      const ktStr   = vrotKt   ? ` (${vrotKt} kt)`  : '';
      const siteStr = vrotSite ? ` on ${vrotSite}` : '';
      return `CALM detected a gate-to-gate velocity couplet${ktStr}${siteStr} — radar indicates strong rotation near this area. The environment${capeWord ? ` has ${capeWord} and` : ' is'} ${stpWord}. ${torWarn ? 'A tornado warning is in effect.' : 'Be prepared to shelter immediately and watch for official warnings.'}`;
    }

    // Tier 3: High or Extreme CALM signal nearby. Only attribute to CALM when the
    // nearby prediction is a genuine CALM detection (model or radar) — never an NWS
    // warning echoed into the prediction set, so we don't pass off a relayed NWS
    // warning as an independent CALM model call.
    const predIsCalmDetection = nearbyPred
      && nearbyPred.is_ml_prediction !== false
      && nearbyPred.detection_source !== 'nws_warning';
    if (predIsCalmDetection && (riskLabel === 'EXTREME' || riskLabel === 'HIGH')) {
      const distStr   = predClose ? 'at this point' : `${predMiles} mi from here`;
      const chanceStr = '';  // probability % hidden — risk tier carries the signal (calibration showed the % was overconfident/uninformative)
      const envStr    = capeWord ? `The atmosphere has ${capeWord}${scp >= 1 ? ' with an organized storm environment' : ''}.` : '';
      const srcStr    = nearbyPred.detection_source === 'calm_radar'
        ? "CALM's radar analysis flagged" : "CALM's model flagged";
      return `${srcStr} ${riskLabel.toLowerCase()} tornado risk ${distStr}${chanceStr}. ${envStr}${alertSuffix} Know your shelter and be ready to act.`;
    }

    // Tier 4: Active NWS tornado warning but no model signal
    if (torWarn) {
      const envStr = stp >= 0.5
        ? `The atmosphere is ${stpWord} (STP ${stp.toFixed(1)}).`
        : 'Current atmospheric conditions are marginal for tornado development.';
      return `An official NWS tornado warning is active near this area. ${envStr} Follow NWS guidance immediately.`;
    }

    // Tier 5: Moderate signal or supportive environment with alerts
    if ((nearbyPred && riskLabel === 'MODERATE') || stp >= 0.5 || scp >= 1) {
      const envParts = [];
      if (capeWord) envParts.push(capeWord);
      // Article must match the adjective — this was hardcoded "an", so every
      // strong-supercell case (scp >= 4, the ones that matter most) rendered
      // "an good supercell-capable environment".
      if (scp >= 1) {
        const scpWord = scp >= 4 ? 'a good' : 'a developing';
        envParts.push(`${scpWord} supercell-capable environment`);
      }
      if (srh >= 100) envParts.push(`moderate low-level rotation potential`);
      const envStr = envParts.length > 0
        ? `The atmosphere shows ${envParts.slice(0,2).join(' and ')}.`
        : '';
      // Name the threat the user actually faces. A strong supercell environment
      // with low STP is a wind/hail day, not a tornado day — saying only
      // "moderately supportive of storm development" left people under an
      // active severe thunderstorm warning with no idea what was coming.
      const severeCapable = scp >= 4 || cape >= 2000 || svrWarn;
      const leadStr = severeCapable
        ? (stp < 1
            ? 'Conditions here support strong to severe thunderstorms. Damaging wind and large hail are the main threats; the tornado parameter is low.'
            : 'Conditions here support severe thunderstorms, and the tornado parameter is elevated.')
        : 'Conditions here are moderately supportive of storm development.';
      return `${leadStr} ${envStr}${alertSuffix} Stay weather-aware and know your shelter location.`;
    }

    // Tier 6: Marginal or low environment
    const missing = [];
    if (stp  < 0.5) missing.push('the tornado composite parameter is below threshold');
    if (srh  < 100) missing.push('low-level wind shear is limited');
    if (cape != null && cape < 500) missing.push('atmospheric instability is weak');
    const missStr = missing.length > 0
      ? ` Key tornado ingredients are missing — ${missing.slice(0,2).join(' and ')}.`
      : '';
    return `Atmospheric conditions near this point are not currently supportive of tornado development.${missStr}${alertSuffix}`;
  })();

  const coordStr = `${Math.abs(lat).toFixed(3)}°${lat >= 0 ? 'N' : 'S'} ${Math.abs(lon).toFixed(3)}°${lon >= 0 ? 'E' : 'W'}`;
  const plainStrip = !hasAlert;
  const stripBg = plainStrip ? CC.soft2 : alertHeaderBg;
  const stripFg = plainStrip ? CC.text3 : (alertHeaderBg === CC.nws.svr ? '#111' : '#fff');
  const stripDot = plainStrip ? CC.accent : (stripFg === '#111' ? 'rgba(0,0,0,.75)' : 'rgba(255,255,255,.9)');
  const stripBtn = plainStrip ? CC.glassChrome : (stripFg === '#111' ? 'rgba(0,0,0,.12)' : 'rgba(255,255,255,.18)');

  return (
    // Floating overlay (2026-08-25): this was a full opaque page, which made a
    // quick "what's here?" click feel like navigation. Now the map stays
    // visible behind a dimmed blur; backdrop click, ✕, and Esc all dismiss.
    //
    // 2026-09-13: this used to wrap its cards in a second opaque glass panel,
    // so a click-a-spot inspection looked heavier and less transparent than the
    // card you get from clicking an NWS alert or a CALM estimate. It now renders
    // through DetailShell, the same shell DetailScreen uses — one dimmed blur
    // over the map and a transparent column of glass cards, with the shell's own
    // floating ✕.
    <DetailShell T={T} tk={tk} isMobile={isMobile} onClose={onClose} showClose={false}>


        {/* Hero card */}
        <CCGlass strong radius={16} style={{ overflow: 'hidden', border: `1px solid ${plainStrip ? CC.divider : ccAlpha(alertHeaderBg, .45)}`, animation: ccRise(0) }}>
          <div style={{ height: 44, background: stripBg, color: stripFg, display: 'flex', alignItems: 'center', padding: isMobile ? '0 14px' : '0 24px', gap: 10, borderBottom: plainStrip ? `1px solid ${CC.divider}` : 'none' }}>
            <CCBlinkDot color={stripDot} size={7} speed={1.2} />
            <span style={{ fontSize: 11, fontWeight: 700, letterSpacing: '.14em', textTransform: 'uppercase', flex: 1, minWidth: 0, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
              {hasAlert
                ? `${nearbyAlerts[0].label} · ${(nearbyAlerts[0].where||'').split(';')[0].trim()}`
                : `Inspect · ${riskLabel} environment`}
            </span>
            {!isMobile && <CCMono size={11} style={{ marginLeft: 'auto', color: plainStrip ? CC.muted : (stripFg === '#111' ? 'rgba(17,17,17,.75)' : 'rgba(255,255,255,.85)'), flexShrink: 0 }}>{coordStr} · {now}</CCMono>}
            <div onClick={onClose} title="Close (Esc)" style={{
              marginLeft: isMobile ? 'auto' : 12, width: 26, height: 26, borderRadius: 7,
              display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer',
              background: stripBtn, color: stripFg, fontSize: 12.5, lineHeight: 1, flexShrink: 0,
              border: plainStrip ? `1px solid ${CC.border2}` : 'none',
            }}>✕</div>
          </div>

          <div style={{ display: isMobile ? 'block' : 'grid', gridTemplateColumns: '1fr 340px' }}>
            <div style={{ padding: isMobile ? '16px 16px 14px' : '24px 24px 22px', borderRight: isMobile ? 'none' : `1px solid ${CC.divider}` }}>
              <div style={{ fontSize: isMobile ? 19 : 23, fontWeight: 700, lineHeight: 1.3, marginBottom: 12, color: CC.fg, display: 'flex', alignItems: 'center', gap: 14, letterSpacing: '-.01em' }}>
                <span style={{ flex: 1, minWidth: 0 }}>
                  {loading
                    ? 'Fetching storm environment…'
                    : locationName
                      ? `Storm environment near ${locationName}`
                      : `Storm environment at ${lat.toFixed(3)}°N, ${Math.abs(lon).toFixed(3)}°W`}
                </span>
                {loading && <LoadingIndicator size={32} accent={CC.accent} muted={CC.muted} />}
              </div>
              <div style={{ fontSize: 13, color: CC.text2, lineHeight: 1.65, marginBottom: 16 }}>
                {inspectCaption}
              </div>

              {/* Nearby storms / alerts — tier badge for CALM's nearest estimate,
                  tinted chips for the NWS alerts already counted in the caption. */}
              {(nearbyPred || hasAlert) && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 16 }}>
                  <CCEyebrow spacing=".12em">Nearby</CCEyebrow>
                  {nearbyPred && (
                    <CCTile radius={10} padding="9px 11px" style={{ display: 'flex', alignItems: 'center', gap: 9 }}>
                      <CCTierBadge sev={nearbyPred.risk_level || nearbyPred.sev || 'low'} />
                      <span style={{ fontSize: 12, color: CC.fg, minWidth: 0, flex: 1, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                        {nearbyPred.where || 'CALM risk estimate'}
                      </span>
                      <CCMono size={11} color={CC.muted} style={{ flexShrink: 0 }}>{Math.round(nearbyPred._miles)} mi</CCMono>
                    </CCTile>
                  )}
                  {nearbyAlerts.slice(0, 3).map((a, i) => (
                    <CCTile key={a.id || i} radius={10} padding="9px 11px" style={{ display: 'flex', alignItems: 'center', gap: 9 }}>
                      <CCTintChip color={ccTextColor(a.sev)} bg={ccAlpha(ccColor(a.sev), .18)} size={10}
                        style={{ letterSpacing: '.06em', textTransform: 'uppercase' }}>{a.label || 'NWS alert'}</CCTintChip>
                      <span style={{ fontSize: 12, color: CC.text2, minWidth: 0, flex: 1, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                        {(a.where || '').split(';')[0].trim()}
                      </span>
                      {a.expires && <CCMono size={11} color={CC.muted} style={{ flexShrink: 0 }}>exp {a.expires}</CCMono>}
                    </CCTile>
                  ))}
                </div>
              )}

              <div style={{ display: 'flex', gap: 10 }}>
                <CCButton variant="tinted" size="sm" onClick={onClose}>Close</CCButton>
              </div>
            </div>

            {/* 4 info tiles — desktop only */}
            {!isMobile && (
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gridTemplateRows: '1fr 1fr', gap: 8, padding: 12, alignContent: 'start' }}>
                {heroCards.map(c => (
                  <CCTile key={c.k} radius={12} padding="14px 14px">
                    <CCEyebrow spacing=".12em">{c.k}</CCEyebrow>
                    <CCMono size={19} weight={700} color={loading ? CC.muted : CC.fg} style={{ display: 'block', marginTop: 6, letterSpacing: '-.02em' }}>{loading ? '…' : c.v}</CCMono>
                    <div style={{ fontSize: 11, color: CC.muted, marginTop: 4 }}>{c.sub}</div>
                  </CCTile>
                ))}
              </div>
            )}
          </div>
        </CCGlass>

        {/* NEXRAD + Storm Ingredients */}
        <div style={{ display: 'grid', gridTemplateColumns: isMobile ? '1fr' : '1fr 400px', gap: 16 }}>

          {/* NEXRAD panel */}
          <CCGlass radius={16} style={{ overflow: 'hidden' }}>
            <div style={{ padding: '10px 14px', borderBottom: `1px solid ${CC.divider}`, display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
              {/* Header follows the active tab — it used to read "Reflectivity"
                  even while the velocity image was showing. The exact product
                  (storm-relative vs base velocity) is stated in the image's own
                  title, which the backend derives from the L3 product code. */}
              <div style={{ flex: 1, minWidth: 140 }}>
                <CCEyebrow size={11} spacing=".12em">
                  NEXRAD · {nexradTab === 'srv' ? velLabel : 'Reflectivity'} · 0.5°
                  {nexradTab === 'srv' && srvProduct && srvProduct.product
                    ? <span style={{ fontWeight: 600, opacity: .75 }}> · {srvProduct.product}</span>
                    : null}
                </CCEyebrow>
                {activeScan && (
                  <CCMono size={10.5} color={activeScan.stale ? CC.warn2 : CC.text2} style={{ display: 'block', marginTop: 4 }}>
                    {activeScan.clock} ({activeScan.age})
                  </CCMono>
                )}
              </div>
              <CCSegmented pad={3} value={nexradTab} onChange={setNexradTab}
                options={[{ value: 'reflectivity', label: 'Reflectivity' }, { value: 'srv', label: velLabel }]} />
            </div>
            <div style={{ background: CC.bg, minHeight: 300, position: 'relative' }}>
              {/* Reflectivity */}
              <div style={{ display: nexradTab === 'reflectivity' ? 'block' : 'none' }}>
                {nexradErr
                  ? <div style={{ padding: '60px 0', textAlign: 'center', color: CC.muted, fontSize: 13 }}>NEXRAD unavailable for this location.</div>
                  : <>
                      {!nexradLoaded && (
                        <div style={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                          <LoadingIndicator accent={CC.accent} muted={CC.muted} size={44} label="Loading NEXRAD…" />
                        </div>
                      )}
                      <img src={nexradSrc} alt="NEXRAD Reflectivity" style={{ width: '100%', display: 'block', opacity: nexradLoaded ? 1 : 0, transition: 'opacity 0.2s' }}
                        onLoad={() => setNexradLoaded(true)} onError={() => { setNexradErr(true); setNexradLoaded(true); }} />
                    </>}
              </div>
              {/* SRV */}
              <div style={{ display: nexradTab === 'srv' ? 'block' : 'none' }}>
                {srvErr
                  ? <div style={{ padding: '60px 0', textAlign: 'center', color: CC.muted, fontSize: 13 }}>Velocity data unavailable for this location.</div>
                  : <>
                      {!srvLoaded && (
                        <div style={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                          <LoadingIndicator accent={CC.accent} muted={CC.muted} size={44} label="Loading velocity…" />
                        </div>
                      )}
                      {srvBlobUrl && (
                        <img src={srvBlobUrl} alt={`NEXRAD ${velLabel}`}
                          style={{ width: '100%', display: 'block', opacity: srvLoaded ? 1 : 0, transition: 'opacity 0.2s' }} />
                      )}
                      {srvLoaded && srvProduct && (
                        <div style={{ padding: '10px 14px', fontSize: 10.5, color: CC.muted, lineHeight: 1.55, borderTop: `1px solid ${CC.divider}` }}>
                          Green is motion toward the radar, red is away — rotation appears as a
                          tight green/red pair.{' '}
                          {srvProduct.stormRelative
                            ? <>This is <b style={{ color: CC.text3 }}>storm-relative velocity</b> ({srvProduct.product || 'N0S'}
                              {srvProduct.site ? ` · ${srvProduct.site}` : ''}): the storm's own motion has been
                              subtracted, so rotation stands out against a near-zero background.</>
                            : <>This radar is not currently publishing storm-relative velocity, so this is{' '}
                              <b style={{ color: CC.text3 }}>base velocity</b> ({srvProduct.product || 'N0U/N0V'}
                              {srvProduct.site ? ` · ${srvProduct.site}` : ''}) with the storm's motion still
                              included — a fast-moving storm can look one-sided even when it is rotating.</>}
                        </div>
                      )}
                    </>}
              </div>
            </div>
          </CCGlass>

          {/* Storm Ingredients */}
          <CCGlass radius={16} padding={isMobile ? '16px 16px' : '18px 20px'} style={{ display: 'flex', flexDirection: 'column' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 16 }}>
              <CCEyebrow size={11} spacing=".12em">Storm Ingredients · Live HRRR/RAP</CCEyebrow>
              {data && !loading && <CCLiveTag>LIVE</CCLiveTag>}
              {loading && <CCLiveTag tone="warn">FETCHING</CCLiveTag>}
            </div>
            {loading && (
              <div style={{ padding: '24px 0', flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                <LoadingIndicator accent={CC.accent} muted={CC.muted} size={44} label="Fetching live data…" sub="Querying HRRR/RAP atmospheric model" />
              </div>
            )}
            {!loading && !d && <div style={{ fontSize: 13, color: CC.muted, padding: '32px 0', textAlign: 'center', flex: 1 }}>No data for this location.</div>}
            {ingredients.map((item, i) => {
              const hot = item.pct > 85;
              return (
                <div key={item.k} style={{ marginBottom: 14 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', marginBottom: 6, gap: 8 }}>
                    <span style={{ fontSize: 12.5, color: CC.fg, fontWeight: 500 }}>
                      {item.k}
                      {item.lvl && (
                        <CCOutlineChip color={item.lvl.color} border={`${item.lvl.color}88`}
                          style={{ marginLeft: 7, borderRadius: 999, background: `${item.lvl.color}1f`, padding: '2px 7px' }}>
                          {item.lvl.label}
                        </CCOutlineChip>
                      )}
                    </span>
                    <CCMono size={12.5} weight={600} color={CC.fg} style={{ whiteSpace: 'nowrap' }}>
                      {item.v != null ? item.v : '—'}{item.u && <span style={{ color: CC.muted, fontWeight: 400, fontSize: 11 }}> {item.u}</span>}
                    </CCMono>
                  </div>
                  <CCBar pct={item.pct} height={4} color={hot ? CC.accent : CC.warn2} glow={hot} delay={0.3 + i * 0.1} />
                </div>
              );
            })}
            <div style={{ marginTop: 'auto', paddingTop: 12, fontSize: 10, color: CC.muted, borderTop: `1px solid ${CC.divider}`, lineHeight: 1.5 }}>
              Bar &gt; 85% of scale renders accent blue; otherwise orange. Source: NOAA HRRR/RAP ·{' '}
              <CCMono size={10} color={CC.muted}>{lat.toFixed(3)}°N {Math.abs(lon).toFixed(3)}°W</CCMono>
            </div>
          </CCGlass>
        </div>

        {/* Skew-T sounding and hodograph panels removed 2026-07-31: expert-level
            charts most users never opened, each costing a MetPy/matplotlib
            render on expand. The same air is described in Storm Ingredients. */}
    </DetailShell>
  );
}
Object.assign(window, { LocationInspectModal });
