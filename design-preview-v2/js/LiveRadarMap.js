// LiveRadarMap.js — interactive Leaflet radar map component
//
// Command Center restyle: Leaflet draws into its own DOM, outside React's
// inline-style world, so the marker/tooltip skin lives in one injected
// stylesheet below. Colours here are literals on purpose — this file loads
// before CommandCenter.js, so the CC token object only exists by the time the
// component renders (every CC/cc* reference is inside the component body).
(function calmInjectMapSkin() {
  if (typeof document === 'undefined' || document.getElementById('calm-cc-map-skin')) return;
  var el = document.createElement('style');
  el.id = 'calm-cc-map-skin';
  el.textContent = [
    // Tooltip: mono 11px on the chrome glass, tier-coloured border.
    '.leaflet-tooltip.calm-tip{background:rgba(10,14,23,.85);-webkit-backdrop-filter:blur(8px);backdrop-filter:blur(8px);',
    'border:1px solid rgba(148,163,184,.28);border-radius:8px;color:#e5e7eb;padding:6px 10px;',
    "font-family:'JetBrains Mono',ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11px;line-height:1.45;",
    'box-shadow:0 10px 30px rgba(0,0,0,.5);white-space:nowrap}',
    '.leaflet-tooltip.calm-tip b{font-weight:700;color:#f3f4f6}',
    '.leaflet-tooltip.calm-tip.calm-tip-extreme{border-color:rgba(239,68,68,.5);color:#fecaca}',
    '.leaflet-tooltip.calm-tip.calm-tip-high{border-color:rgba(220,38,38,.45)}',
    '.leaflet-tooltip.calm-tip.calm-tip-moderate{border-color:rgba(249,115,22,.45)}',
    '.leaflet-tooltip.calm-tip.calm-tip-low{border-color:rgba(234,179,8,.45)}',
    // Arrow tips follow the panel colour (Leaflet draws them as borders).
    '.leaflet-tooltip.calm-tip.leaflet-tooltip-top:before{border-top-color:rgba(10,14,23,.85)}',
    '.leaflet-tooltip.calm-tip.leaflet-tooltip-bottom:before{border-bottom-color:rgba(10,14,23,.85)}',
    '.leaflet-tooltip.calm-tip.leaflet-tooltip-left:before{border-left-color:rgba(10,14,23,.85)}',
    '.leaflet-tooltip.calm-tip.leaflet-tooltip-right:before{border-right-color:rgba(10,14,23,.85)}',
    // Prediction discs are divIcons so EXTREME can carry its two ring pulses.
    '.calm-marker{background:none;border:0}',
    '.calm-track-label{background:none;border:0;box-shadow:none;pointer-events:none}',
  ].join('');
  document.head.appendChild(el);
})();

function LiveRadarMap({ T, tk, livePredictions = [], centerLat, centerLon, zoom = 6, mini = false, frames = [], playing = true, seekTo = null, onFrameChange, alertPolygons = [], onAlertClick, onMapClick, spcGeoJson = null, spcDay = 1, onSpcClick, rotOverlay = null, radarSource = 'rainviewer', mrmsFrames = [], onMapReady, stormTracks = [], onPredictionClick, watchContours = [], localFrames = [], localBounds = null, localFrameIndex = 0, onMapMove, nationalRadarHidden = false }) {
  // Local single-site radar mode (2026-08-25): the animation loop reads this
  // ref so flipping modes never fights the double-buffer timers.
  const natHiddenRef = React.useRef(false);
  natHiddenRef.current = !!nationalRadarHidden;
  const onMapMoveRef = React.useRef(onMapMove);
  onMapMoveRef.current = onMapMove;
  // Ref so marker click handlers (bound once per livePredictions change)
  // always call the latest callback instead of a stale closure.
  const predClickRef = React.useRef(onPredictionClick);
  predClickRef.current = onPredictionClick;
  const containerRef = React.useRef(null);
  const mapRef = React.useRef(null);
  const markersRef = React.useRef([]);
  const polyLayersRef = React.useRef([]);
  const trackLayersRef = React.useRef([]);
  const spcLayerRef = React.useRef(null);
  const rotLayerRef = React.useRef(null);
  // Double-buffer radar (matches production RadarLayer.tsx)
  const activeRef  = React.useRef(null);
  const standbyRef = React.useRef(null);
  const standbyReadyRef = React.useRef(false);
  const curFrameRef = React.useRef(-1);
  const animTimerRef = React.useRef(null);
  const mrmsTimerRef = React.useRef(null);

  React.useEffect(() => {
    if (!window.L || !containerRef.current || mapRef.current) return;
    const lat = centerLat || 36.5;
    const lon = centerLon || -97.5;
    const map = window.L.map(containerRef.current, {
      center: [lat, lon],
      zoom: mini ? 7 : zoom,
      zoomControl: false,
      attributionControl: !mini,
      // Mini maps live inside scrollable overlay cards: the wheel must scroll
      // the page, not zoom the map. Tile fade-in is also disabled there — the
      // fade animation can freeze mid-transition under a filtered ancestor,
      // leaving the basemap stuck near-invisible.
      scrollWheelZoom: !mini,
      fadeAnimation: !mini,
      dragging: !mini,
    });
    mapRef.current = map;

    // Pan/zoom callback — local-radar mode re-resolves the nearest site.
    map.on('moveend', () => {
      if (onMapMoveRef.current) {
        const c = map.getCenter();
        onMapMoveRef.current({ lat: c.lat, lon: c.lng });
      }
    });

    // Lightning overlay: canvas layer for performance, 15-min rolling buffer
    // Create the pane first — markers referencing a non-existent pane render invisibly.
    map.createPane('lightningPane');
    map.getPane('lightningPane').style.zIndex = 620;
    map.getPane('lightningPane').style.pointerEvents = 'none';
    // Glow on the pane, not per-flash: a second halo circle per strike would
    // double the canvas draw cost on days with thousands of flashes.
    map.getPane('lightningPane').style.filter = 'drop-shadow(0 0 4px rgba(251,191,36,.85))';
    const lightningCanvas = window.L.canvas({ pane: 'lightningPane' });
    const lightningLayer = window.L.layerGroup({ pane: 'lightningPane' }).addTo(map);
    const lightningBuf = [];
    const lightningCleanup = setInterval(() => {
      const cutoff = Date.now() - 15 * 60 * 1000;
      let i = lightningBuf.length;
      while (i--) {
        if (lightningBuf[i].t < cutoff) {
          lightningLayer.removeLayer(lightningBuf[i].m);
          lightningBuf.splice(i, 1);
        }
      }
    }, 30000);

    if (onMapReady) onMapReady({
      zoomIn:   () => map.zoomIn(),
      zoomOut:  () => map.zoomOut(),
      setView:  (lat, lon, z) => map.setView([lat, lon], z || 7),
      locate:   () => navigator.geolocation && navigator.geolocation.getCurrentPosition(
        p => map.setView([p.coords.latitude, p.coords.longitude], 10),
        () => {}
      ),
      addStrike: (lat, lon) => {
        try {
          // Only render strikes within a generous viewport buffer.
          // Use pad(2.0) so strikes near the edge are never clipped.
          const bounds = map.getBounds().pad(2.0);
          if (!bounds.contains([lat, lon])) return;
          // Canvas circleMarkers, not divIcon markers: GLM total lightning
          // runs thousands of flashes per 15-min window on active days, and
          // one DOM node per flash locks up the map. The canvas renderer
          // keeps DOM cost at O(1) regardless of count.
          const m = window.L.circleMarker([lat, lon], {
            renderer: lightningCanvas,
            radius: 2.5,
            color: 'rgba(255,255,255,0.5)',
            weight: 0.8,
            fillColor: '#fbbf24',
            fillOpacity: 0.9,
            interactive: false,
          }).addTo(lightningLayer);
          lightningBuf.push({ m, t: Date.now() });
        } catch (_) {}
      },
      clearStrikes: () => {
        lightningLayer.clearLayers();
        lightningBuf.length = 0;
      },
      getCenter: () => {
        const c = map.getCenter();
        return { lat: c.lat, lon: c.lng };
      },
    });
    // Basemap: Esri Canvas (2026-08-26). CARTO began watermarking their free
    // basemaps "API KEY REQUIRED" — keyless access is over there. Esri canvas
    // tiles are keyless with attribution; base + reference (labels) layers
    // reproduce the old dark_all look. Note Esri's {z}/{y}/{x} path order and
    // the service's zoom-16 ceiling (Leaflet upscales beyond it).
    const isDark = !tk || tk.theme !== 'light';
    const esriStyle = isDark ? 'Dark' : 'Light';
    const esriOpts = { maxNativeZoom: 16, maxZoom: 19, attribution: '© Esri © OpenStreetMap contributors' };
    window.L.tileLayer(
      `https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_${esriStyle}_Gray_Base/MapServer/tile/{z}/{y}/{x}`,
      esriOpts
    ).addTo(map);
    window.L.tileLayer(
      `https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_${esriStyle}_Gray_Reference/MapServer/tile/{z}/{y}/{x}`,
      { ...esriOpts, attribution: '' }
    ).addTo(map);
    return () => {
      // Without this the 30 s lightning sweeper survives unmount, and its
      // closure pins lightningBuf/lightningLayer and transitively the whole
      // Leaflet map — so every map->detail->map navigation leaked a live timer
      // plus a detached map.
      clearInterval(lightningCleanup);
      try { map.remove(); } catch (_) {}
      mapRef.current = null;
      markersRef.current = [];
    };
  }, []);

  // ── Double-buffer radar (exact port of production RadarLayer.tsx) ────────────
  const RADAR_OPACITY = 0.65;
  const FRAME_MS = 600;
  const BLANK_PNG = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==';
  // RainViewer's API hard-stops at tile z7 (z8+ returns a "Zoom Level Not
  // Supported" placeholder), hence maxNativeZoom 8 with zoomOffset -1. Raising
  // it would paint grey placeholders, not detail — use the MRMS source instead.
  const LAYER_OPTS = { opacity: 0, zIndex: 200, tileSize: 512, zoomOffset: -1, minZoom: 1, maxNativeZoom: 8, maxZoom: 18, errorTileUrl: BLANK_PNG };
  // MRMS tiles are rendered per-zoom from the 0.01° grid, so they keep resolving
  // where RainViewer stops.
  const MRMS_LAYER_OPTS = { opacity: 0, zIndex: 200, tileSize: 512, zoomOffset: -1, minZoom: 1, maxNativeZoom: 11, maxZoom: 18, errorTileUrl: BLANK_PNG };
  const MRMS_REFRESH_MS = 150000;
  // MRMS animates off its own decoded frames (the backend keeps ~10 of them,
  // ~20 min). Until at least two have decoded we fall back to a single live
  // layer, and if MRMS isn't selected we use the RainViewer frames as before.
  const useMrmsLoop = radarSource === 'mrms' && mrmsFrames.length >= 2;
  const activeFrames = useMrmsLoop ? mrmsFrames : frames;
  const activeOpts = radarSource === 'mrms' ? MRMS_LAYER_OPTS : LAYER_OPTS;
  const tileUrl = (f) => {
    if (!f) return BLANK_PNG;
    if (f.stamp) {
      return `/api/mrms/tile/{z}/{x}/{y}.png?t=${encodeURIComponent(f.stamp)}`;
    }
    if (f.source === 'iem' && f.utc) {
      return `/api/radar/tile/{z}/{x}/{y}?utc=${encodeURIComponent(f.utc)}`;
    }
    const p = f.path.startsWith('/') ? f.path.slice(1) : f.path;
    return `/api/rainviewer/tile/${p}/{z}/{x}/{y}`;
  };

  // Advance function stored in ref so timer closure always calls latest version
  const advanceRef = React.useRef(null);
  advanceRef.current = () => {
    if (!standbyReadyRef.current || !activeRef.current || !standbyRef.current || !activeFrames.length) return;
    standbyRef.current.setOpacity(natHiddenRef.current ? 0 : RADAR_OPACITY);
    activeRef.current.setOpacity(0);
    [activeRef.current, standbyRef.current] = [standbyRef.current, activeRef.current];
    standbyReadyRef.current = false;
    curFrameRef.current = (curFrameRef.current + 1) % activeFrames.length;
    const f = activeFrames[curFrameRef.current];
    if (onFrameChange) onFrameChange(curFrameRef.current, f?.time || f?.valid_utc);
    standbyRef.current.off('load');
    standbyRef.current.setUrl(tileUrl(activeFrames[(curFrameRef.current + 1) % activeFrames.length]));
    standbyRef.current.on('load', () => { standbyReadyRef.current = true; });
  };

  // Build double-buffer when frames first arrive (or change)
  React.useEffect(() => {
    const map = mapRef.current;
    if (!map || !window.L) return;
    if (animTimerRef.current) { clearInterval(animTimerRef.current); animTimerRef.current = null; }
    if (mrmsTimerRef.current) { clearInterval(mrmsTimerRef.current); mrmsTimerRef.current = null; }
    if (activeRef.current)  { try { map.removeLayer(activeRef.current);  } catch(_) {} activeRef.current  = null; }
    if (standbyRef.current) { try { map.removeLayer(standbyRef.current); } catch(_) {} standbyRef.current = null; }

    // MRMS selected but its frames haven't decoded yet (~10 s each in the
    // background): show the live grid as a single layer until the loop is ready.
    if (radarSource === 'mrms' && !useMrmsLoop) {
      const mrmsUrl = () => `/api/mrms/tile/{z}/{x}/{y}.png?v=${Date.now()}`;
      activeRef.current = window.L.tileLayer(mrmsUrl(), { ...MRMS_LAYER_OPTS, opacity: natHiddenRef.current ? 0 : RADAR_OPACITY }).addTo(map);
      mrmsTimerRef.current = setInterval(() => {
        if (activeRef.current) activeRef.current.setUrl(mrmsUrl());
      }, MRMS_REFRESH_MS);
      if (onFrameChange) onFrameChange(-1, null);
      return () => {
        if (mrmsTimerRef.current) { clearInterval(mrmsTimerRef.current); mrmsTimerRef.current = null; }
        if (activeRef.current) { try { map.removeLayer(activeRef.current); } catch(_) {} activeRef.current = null; }
      };
    }

    if (!activeFrames.length) return;
    const cur = activeFrames.length - 1;
    curFrameRef.current = cur;
    activeRef.current  = window.L.tileLayer(tileUrl(activeFrames[cur]), { ...activeOpts, opacity: natHiddenRef.current ? 0 : RADAR_OPACITY }).addTo(map);
    standbyRef.current = window.L.tileLayer(tileUrl(activeFrames[(cur + 1) % activeFrames.length]), activeOpts).addTo(map);
    standbyReadyRef.current = false;
    standbyRef.current.on('load', () => { standbyReadyRef.current = true; });
    if (onFrameChange) onFrameChange(cur, activeFrames[cur]?.time || activeFrames[cur]?.valid_utc);

    animTimerRef.current = setInterval(() => advanceRef.current(), FRAME_MS);
    return () => {
      if (animTimerRef.current) { clearInterval(animTimerRef.current); animTimerRef.current = null; }
      if (activeRef.current)  { try { map.removeLayer(activeRef.current);  } catch(_) {} activeRef.current  = null; }
      if (standbyRef.current) { try { map.removeLayer(standbyRef.current); } catch(_) {} standbyRef.current = null; }
    };
  }, [activeFrames.map(f => f.stamp || f.path).join(','), radarSource, useMrmsLoop]);

  // Play / pause
  React.useEffect(() => {
    if (radarSource === 'mrms' && !useMrmsLoop) return;   // static live layer
    if (animTimerRef.current) { clearInterval(animTimerRef.current); animTimerRef.current = null; }
    if (playing && activeFrames.length) animTimerRef.current = setInterval(() => advanceRef.current(), FRAME_MS);
    return () => { if (animTimerRef.current) clearInterval(animTimerRef.current); };
  }, [playing, activeFrames.length, radarSource, useMrmsLoop]);

  // Seek to a specific frame when user clicks timeline
  React.useEffect(() => {
    if (seekTo === null || seekTo === undefined || !activeRef.current || !activeFrames.length) return;
    const idx = Math.max(0, Math.min(seekTo, activeFrames.length - 1));
    curFrameRef.current = idx;
    activeRef.current.setUrl(tileUrl(activeFrames[idx]));
    activeRef.current.setOpacity(natHiddenRef.current ? 0 : RADAR_OPACITY);
    if (standbyRef.current) {
      standbyReadyRef.current = false;
      standbyRef.current.off('load');
      standbyRef.current.setOpacity(0);
      standbyRef.current.setUrl(tileUrl(activeFrames[(idx + 1) % activeFrames.length]));
      standbyRef.current.on('load', () => { standbyReadyRef.current = true; });
    }
    if (onFrameChange) onFrameChange(idx, activeFrames[idx]?.time || activeFrames[idx]?.valid_utc);
  }, [seekTo]);

  // Render NWS alert polygons
  React.useEffect(() => {
    const map = mapRef.current;
    if (!map || !window.L || mini) return;
    polyLayersRef.current.forEach(l => { try { map.removeLayer(l); } catch (_) {} });
    polyLayersRef.current = [];
    // Command Center polygon skin: 2px outline + .12 fill for the "issued
    // boundary" alerts, a dashed low-alpha wash for watches (a watch is an
    // area of possibility, so it must read lighter than a warning).
    const sevStyle = s => ({
      warning: { color: '#ef4444', fillColor: '#dc2626', fillOpacity: 0.12, opacity: 1, dashArray: null },
      watch:   { color: '#eab308', fillColor: '#eab308', fillOpacity: 0.04, opacity: 0.6, dashArray: '8 6' },
      svr:     { color: CC.nws.svr, fillColor: CC.nws.svr, fillOpacity: 0.12, opacity: 0.9, dashArray: null },
      flood:   { color: CC.nws.flood, fillColor: CC.nws.flood, fillOpacity: 0.12, opacity: 0.9, dashArray: null },
    }[s] || { color: CC.nws.other, fillColor: CC.nws.other, fillOpacity: 0.12, opacity: 0.9, dashArray: null });
    alertPolygons.forEach(a => {
      if (!a.polygon || !a.polygon.length) return;
      const st = sevStyle(a.sev);
      const poly = window.L.polygon(a.polygon, {
        color: st.color, weight: 2, opacity: st.opacity,
        fillColor: st.fillColor, fillOpacity: st.fillOpacity,
        dashArray: st.dashArray,
        interactive: true,
      });
      poly.bindTooltip(
        `<b>${a.label || 'NWS Alert'}</b><br>` +
        `<span style="color:#9ca3af">${(a.where || '').split(';')[0]}</span>`,
        { sticky: true, direction: 'top', className: `calm-tip${a.sev === 'warning' ? ' calm-tip-extreme' : ''}` }
      );
      // stopPropagation: without it the same click also fires the map's
      // 'click' (→ location-inspect modal) — invisible while the detail
      // screen unmounted the map, but the map now stays mounted under the
      // detail overlay, so the phantom inspect modal sat waiting behind it.
      if (onAlertClick) poly.on('click', (e) => {
        window.L.DomEvent.stopPropagation(e);
        onAlertClick(a.id);
      });
      poly.addTo(map);
      polyLayersRef.current.push(poly);
    });
  }, [alertPolygons, mini]);

  // STORM TRACKS — commented out; develop and test at /dev/storm only
  /* STORM_TRACKS_MAP_EFFECT_START
  React.useEffect(() => {
    const map = mapRef.current;
    if (!map || !window.L || mini) return;
    trackLayersRef.current.forEach(l => { try { map.removeLayer(l); } catch (_) {} });
    trackLayersRef.current = [];
    if (!stormTracks || !stormTracks.length) return;
    // ... (omitted for brevity — see original index.html)
  }, [JSON.stringify((stormTracks || []).map(t => [t.lat, t.lon])), mini]);
  STORM_TRACKS_MAP_EFFECT_END */

  // Click anywhere on the map → fire onMapClick(lat, lng) for the parent to handle
  React.useEffect(() => {
    const map = mapRef.current;
    if (!map || !window.L || mini) return;
    const onClick = (e) => { if (onMapClick) onMapClick(e.latlng.lat, e.latlng.lng); };
    map.on('click', onClick);
    return () => map.off('click', onClick);
  }, [mini, onMapClick]);

  // ── Local single-site radar frames (animated georeferenced overlays) ─────
  // Anti-flash rules (2026-08-25, the loop blinked on first cycles):
  //  1. Frames render lazily server-side, so a frame may not have image
  //     bytes yet — NEVER show an unloaded frame; hold the current one until
  //     the target has actually loaded.
  //  2. Refreshes shift the scan window — DIFF overlays by URL (add new,
  //     drop expired) instead of tearing all eight down, so kept frames
  //     never reload. Full rebuild only when bounds change (site/product
  //     switch — genuinely new imagery).
  const localOvMap = React.useRef(new Map());      // image_url -> imageOverlay
  const localLoaded = React.useRef(new Set());     // image_urls with pixels ready
  const localUrlsRef = React.useRef([]);
  const localBoundsKeyRef = React.useRef('');
  const localIdxRef = React.useRef(0);
  localIdxRef.current = localFrameIndex;

  const applyLocalFrame = React.useCallback(() => {
    const urls = localUrlsRef.current;
    if (!urls.length) return;
    const target = urls[Math.min(localIdxRef.current, urls.length - 1)];
    if (!target || !localLoaded.current.has(target)) return;  // hold current frame
    localOvMap.current.forEach((ov, url) => {
      try { ov.setOpacity(url === target ? 0.82 : 0); } catch (_) {}
    });
  }, []);

  React.useEffect(() => {
    const map = mapRef.current;
    if (!map || !window.L) return;
    const urls = (localFrames || []).map(f => f.image_url);
    const boundsKey = localBounds ? String(localBounds) : '';
    localUrlsRef.current = urls;

    const clearAll = () => {
      localOvMap.current.forEach(ov => { try { map.removeLayer(ov); } catch (_) {} });
      localOvMap.current.clear();
      localLoaded.current.clear();
    };

    if (!urls.length || !localBounds) { clearAll(); return; }
    if (boundsKey !== localBoundsKeyRef.current) {
      clearAll();                       // new site/product → genuinely new imagery
      localBoundsKeyRef.current = boundsKey;
    }
    if (!map.getPane('localRadarPane')) {
      map.createPane('localRadarPane');
      map.getPane('localRadarPane').style.zIndex = 260;   // over national tiles, under overlays
      map.getPane('localRadarPane').style.pointerEvents = 'none';
    }
    // Drop frames that left the window
    Array.from(localOvMap.current.keys()).forEach(url => {
      if (!urls.includes(url)) {
        try { map.removeLayer(localOvMap.current.get(url)); } catch (_) {}
        localOvMap.current.delete(url);
        localLoaded.current.delete(url);
      }
    });
    // Add new frames hidden; reveal only once their pixels are ready
    urls.forEach(url => {
      if (localOvMap.current.has(url)) return;
      const ov = window.L.imageOverlay(url, localBounds, {
        pane: 'localRadarPane', opacity: 0, interactive: false,
      });
      ov.on('load', () => { localLoaded.current.add(url); applyLocalFrame(); });
      ov.addTo(map);
      localOvMap.current.set(url, ov);
    });
    applyLocalFrame();
  }, [localBounds && String(localBounds), localFrames && localFrames.map(f => f.image_url).join('|'), applyLocalFrame]);

  React.useEffect(() => { applyLocalFrame(); }, [localFrameIndex, applyLocalFrame]);

  // Apply national-radar visibility immediately on mode flips.
  React.useEffect(() => {
    const op = natHiddenRef.current ? 0 : RADAR_OPACITY;
    if (activeRef.current)  { try { activeRef.current.setOpacity(op); } catch (_) {} }
    if (standbyRef.current && natHiddenRef.current) { try { standbyRef.current.setOpacity(0); } catch (_) {} }
  }, [nationalRadarHidden]);

  // ── CALM monitoring-zones field — aggregate contours, never point markers.
  // Styled deliberately UNLIKE the SPC layer: SPC draws authoritative
  // meteorologist-made risk boundaries (solid stroke, risk-ramp fills), so a
  // matching look here would imply a CALM outlook. These are dashed, thin,
  // low-opacity and a single neutral hue — a field, not a forecast.
  const fieldLayerRef = React.useRef([]);
  React.useEffect(() => {
    const map = mapRef.current;
    if (!map || !window.L) return;
    fieldLayerRef.current.forEach(c => { try { map.removeLayer(c); } catch (_) {} });
    fieldLayerRef.current = [];
    if (!watchContours || !watchContours.length) return;
    if (!map.getPane('calmFieldPane')) {
      map.createPane('calmFieldPane');
      map.getPane('calmFieldPane').style.zIndex = 320;  // over radar tiles, under alert overlays
      map.getPane('calmFieldPane').style.pointerEvents = 'none';
    }
    watchContours.forEach(c => {
      if (!c || !Array.isArray(c.ring) || c.ring.length < 3) return;
      const focus = c.level === 'focus';
      const poly = window.L.polygon(c.ring, {
        pane: 'calmFieldPane',
        // Visible enough to notice at national zoom, still far below SPC's
        // solid 0.85 stroke + risk-ramp fills so it can't read as an outlook.
        color: '#6f9bd3', weight: focus ? 1.8 : 1.4,
        opacity: focus ? 0.7 : 0.55, dashArray: '7 6',
        fillColor: '#6f9bd3', fillOpacity: focus ? 0.16 : 0.10,
        interactive: false, smoothFactor: 1.5,
      }).addTo(map);
      fieldLayerRef.current.push(poly);
    });
    return () => {
      fieldLayerRef.current.forEach(c => { try { map.removeLayer(c); } catch (_) {} });
      fieldLayerRef.current = [];
    };
  }, [watchContours]);

  React.useEffect(() => {
    const map = mapRef.current;
    if (!map || !window.L) return;
    markersRef.current.forEach(m => { try { map.removeLayer(m); } catch (_) {} });
    markersRef.current = [];
    livePredictions.forEach(p => {
      if (!p.lat || !p.lon) return;
      // Tier drives fill, disc size (16/14/12/10) and glow — one vocabulary
      // shared with the badges, panel rows and About key.
      const tier = ccTier(p.sev);
      const color = tier ? CC.tiers[tier] : CC.nws.other;
      const size = ccMarkerSize(p.sev);
      const glow = ccGlow(p.sev);
      const tipClass = 'calm-tip' + (tier ? ' calm-tip-' + (tier === 'very_low' ? 'low' : tier) : '');

      // Projected storm-path wedge (drawn first so the detection dot sits on
      // top). Deliberately NOT the NWS red family and dashed — this is a CALM
      // projection, never to be mistaken for an official warning polygon.
      const pp = p.projected_path;
      if (pp && Array.isArray(pp.polygon) && pp.polygon.length >= 3) {
        const compass = ['N','NE','E','SE','S','SW','W','NW'][Math.round((pp.bearing_deg || 0) / 45) % 8];
        const wedge = window.L.polygon(pp.polygon, {
          color: '#9b7bd8', weight: 2, opacity: 0.9,
          dashArray: '8 6',
          fillColor: '#9b7bd8', fillOpacity: 0.07,
          interactive: true,
        }).bindTooltip(
          `<b style="font-size:12px;color:#7a5cc4">⤳ CALM projected storm path</b><br>` +
          `Moving <b>${compass}</b> at <b>${pp.speed_mph} mph</b> · next ~${pp.minutes} min<br>` +
          `<span style="font-size:10px;color:#666">Projection — not an official NWS warning</span>`,
          { sticky: true, direction: 'top', className: 'calm-tip' }
        ).addTo(map);
        markersRef.current.push(wedge);

        // Storm track (artboard "02 Map"): a 2px dashed white line from the
        // detection down the middle of the wedge to a hollow 6px circle with
        // a mono "+N min" label. Derived from the same projected_path payload
        // — no new data, and it disappears with the wedge whenever the
        // kill-switch stops the backend sending projected_path.
        const verts = pp.polygon
          .map(pt => (Array.isArray(pt) ? { la: pt[0], lo: pt[1] } : { la: pt.lat, lo: pt.lng }))
          .filter(q => q.la != null && q.lo != null)
          .map(q => {
            const dy = q.la - p.lat;
            const dx = (q.lo - p.lon) * Math.cos(p.lat * Math.PI / 180);
            return { la: q.la, lo: q.lo, d: dy * dy + dx * dx };
          })
          .sort((a1, b1) => b1.d - a1.d);
        if (verts.length >= 2) {
          // Midpoint of the two farthest vertices = centre of the wedge's far edge.
          const end = [(verts[0].la + verts[1].la) / 2, (verts[0].lo + verts[1].lo) / 2];
          const line = window.L.polyline([[p.lat, p.lon], end], {
            color: CC.fg, weight: 2, opacity: 0.85, dashArray: '6 6', interactive: false,
          }).addTo(map);
          const cap = window.L.circleMarker(end, {
            radius: 6, color: CC.fg, weight: 2, opacity: 0.9, fill: false, interactive: false,
          }).addTo(map);
          markersRef.current.push(line, cap);
          if (pp.minutes != null) {
            const label = window.L.marker(end, {
              interactive: false, keyboard: false,
              icon: window.L.divIcon({
                className: 'calm-track-label', iconSize: [0, 0], iconAnchor: [0, 0],
                html: `<div style="position:absolute;left:12px;top:-9px;font-family:${CC.mono};font-size:11px;color:${CC.text2};white-space:nowrap;text-shadow:0 1px 4px rgba(10,14,23,.9)">+${pp.minutes} min</div>`,
              }),
            }).addTo(map);
            markersRef.current.push(label);
          }
        }
      }
      // Click opens the prediction's detail screen (same as tapping its row
      // in the panel); the old popup content lives on as a hover tooltip so
      // desktop keeps the quick preview.
      // divIcon rather than circleMarker: the EXTREME disc carries two
      // staggered `ring` pulses, and CSS keyframes need real DOM nodes.
      const outer = size + 4;                                    // 2px white border either side
      const rings = tier === 'extreme'
        ? `<div style="position:absolute;inset:-2px;border-radius:50%;border:2px solid ${CC.tierRing.extreme};animation:ring 1.8s ease-out infinite"></div>` +
          `<div style="position:absolute;inset:-2px;border-radius:50%;border:2px solid ${CC.tierRing.extreme};animation:ring 1.8s .9s ease-out infinite"></div>`
        : tier === 'high'
        ? `<div style="position:absolute;inset:-2px;border-radius:50%;border:2px solid ${CC.tierRing.high};animation:ring 2.2s .4s ease-out infinite"></div>`
        : '';
      const m = window.L.marker([p.lat, p.lon], {
        keyboard: false,
        icon: window.L.divIcon({
          className: 'calm-marker',
          iconSize: [outer, outer], iconAnchor: [outer / 2, outer / 2],
          html: `<div style="position:relative;width:${size}px;height:${size}px;border-radius:50%;background:${color};border:2px solid #fff;box-shadow:0 0 ${tier === 'extreme' ? 24 : tier === 'high' ? 18 : 14}px ${glow};cursor:pointer">${rings}</div>`,
        }),
      }).bindTooltip(
        `<b>${p.where || ''}</b><br>` +
        `<span style="color:#9ca3af">${p.label || ''}</span><br>` +
        `Confidence: <b>${p.conf || 0}%</b><br>` +
        `<span style="color:#6b7280">Click to open</span>`,
        { sticky: true, direction: 'top', className: tipClass }
      ).on('click', (e) => {
        window.L.DomEvent.stopPropagation(e);   // don't also fire the map click → inspect modal
        if (p.id && predClickRef.current) predClickRef.current(p.id);
      }).addTo(map);
      markersRef.current.push(m);

      // Gate-to-gate couplet overlay
      if (p.couplet_in_lat != null && p.couplet_out_lat != null) {
        const midLat = (p.couplet_in_lat + p.couplet_out_lat) / 2;
        const midLon = (p.couplet_in_lon + p.couplet_out_lon) / 2;
        const ring = window.L.circle([midLat, midLon], {
          radius: 4000,
          color: '#ff2d2d', weight: 2.5, opacity: 0.95,
          fillColor: '#ff2d2d', fillOpacity: 0.08,
          dashArray: '6 4',
        }).bindTooltip(
          `<b style="color:#f87171">⚡ Gate-to-gate couplet</b><br>` +
          `Vrot <b>${Math.round(p.vrot_kt || 0)} kt</b>` +
          (p.vrot_site ? ` · ${p.vrot_site}` : '') + '<br>' +
          `<span style="color:#6b7280">Direct radar evidence of rotation</span>`,
          { permanent: false, direction: 'top', sticky: true, className: 'calm-tip calm-tip-extreme' }
        ).addTo(map);
        const inDot = window.L.circleMarker([p.couplet_in_lat, p.couplet_in_lon], {
          radius: 4, fillColor: '#00e676', color: '#000',
          weight: 1, fillOpacity: 1,
        }).bindTooltip(`Inbound gate (toward radar)`, { direction: 'right', className: 'calm-tip' }).addTo(map);
        const outDot = window.L.circleMarker([p.couplet_out_lat, p.couplet_out_lon], {
          radius: 4, fillColor: '#ff3355', color: '#000',
          weight: 1, fillOpacity: 1,
        }).bindTooltip(`Outbound gate (away from radar)`, { direction: 'right', className: 'calm-tip' }).addTo(map);
        markersRef.current.push(ring, inDot, outDot);
      }
    });
  }, [livePredictions]);

  // SPC GeoJSON overlay
  React.useEffect(() => {
    const map = mapRef.current;
    if (!map || !window.L) return;
    if (spcLayerRef.current) { try { map.removeLayer(spcLayerRef.current); } catch(_) {} spcLayerRef.current = null; }
    if (!spcGeoJson) return;
    const layer = window.L.geoJSON(spcGeoJson, {
      style: (feature) => {
        const lbl = (feature?.properties?.LABEL || '').toUpperCase();
        const cfg = SPC_COLORS[lbl] || SPC_COLORS['TSTM'];
        return { fillColor: cfg.fill, fillOpacity: cfg.fillOp, color: cfg.stroke, weight: 2, opacity: 0.85 };
      },
      onEachFeature: (feature, lyr) => {
        const lbl = (feature?.properties?.LABEL || '').toUpperCase();
        const cfg = SPC_COLORS[lbl];
        if (cfg) lyr.bindTooltip(`SPC Day ${spcDay}: ${cfg.label} Risk`, { sticky: true, className: 'calm-tip' });
        lyr.on('click', (e) => {
          window.L.DomEvent.stopPropagation(e);
          if (onSpcClick) onSpcClick({ feature, day: spcDay });
        });
      },
    });
    layer.addTo(map);
    spcLayerRef.current = layer;
  }, [spcGeoJson, spcDay]);

  // MRMS rotation-track image overlay (60-min swath, transparent PNG)
  React.useEffect(() => {
    const map = mapRef.current;
    if (!map || !window.L) return;
    if (rotLayerRef.current) { try { map.removeLayer(rotLayerRef.current); } catch(_) {} rotLayerRef.current = null; }
    if (!rotOverlay || !rotOverlay.url || !rotOverlay.bounds) return;
    const layer = window.L.imageOverlay(
      `${rotOverlay.url}?t=${rotOverlay.ts || 0}`,   // ts busts the 90 s HTTP cache on refresh
      rotOverlay.bounds,
      { opacity: 0.72, interactive: false },
    );
    layer.addTo(map);
    rotLayerRef.current = layer;
  }, [rotOverlay]);

  return <div ref={containerRef} style={{ position: 'absolute', inset: 0, zIndex: 0 }} />;
}
Object.assign(window, { LiveRadarMap });
