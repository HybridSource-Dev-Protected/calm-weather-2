// MapControls.js — MapControls + MapTimeline components (Command Center restyle)
//
// MapControls: 36px glass squares (r10). Mobile: stacked top-right under the
// 48px pill. Desktop: stacked bottom-right (mirrored when the storm panel is
// on the right), in the gap the timeline leaves under the ingredients rail.
// MapTimeline: glass bar, 32px play circle with glow, 6px gradient track,
// 16px white thumb, mono readout. Prop contracts are unchanged; MapControls
// gains optional `playing` / `onPlayPause` / `showPlay` for the mobile stack.

function MapCtlBtn({ title, onClick, children, size = 36, style = {} }) {
  const [hover, setHover] = React.useState(false);
  return (
    <div onClick={onClick} title={title} role="button"
      onMouseEnter={() => setHover(true)} onMouseLeave={() => setHover(false)}
      style={{
        width: size, height: size, borderRadius: 10, cursor: 'pointer', userSelect: 'none',
        background: hover ? 'rgba(19,25,39,.95)' : 'rgba(10,14,23,.85)',
        backdropFilter: 'blur(10px)', WebkitBackdropFilter: 'blur(10px)',
        border: `1px solid ${hover ? ccAlpha(CC.accent, .45) : CC.border2}`,
        display: 'grid', placeItems: 'center', color: hover ? CC.fg : CC.text3,
        fontSize: 16, lineHeight: 1, transition: 'background .15s, border-color .15s, color .15s',
        boxShadow: '0 4px 16px rgba(0,0,0,.35)', ...style,
      }}>{children}</div>
  );
}

function MapControls({ T, tk, alertShown, mapApi, playing = true, onPlayPause, showPlay = false }) {
  const isMobile = useIsMobile();
  const pos = isMobile
    ? { top: 10 + 48 + 8, right: 12 }
    : tk.sidebar === 'right'
      ? { left: CC.inset, bottom: CC.inset }
      : { right: CC.inset, bottom: tk.sidebar === 'bottom' ? 280 : CC.inset };
  return (
    <div style={{ position: 'absolute', ...pos, zIndex: 15, display: 'flex', flexDirection: 'column', gap: 6, transition: 'top 0.2s' }}>
      <MapCtlBtn title="Zoom in"  onClick={() => mapApi && mapApi.zoomIn()}>+</MapCtlBtn>
      <MapCtlBtn title="Zoom out" onClick={() => mapApi && mapApi.zoomOut()}>−</MapCtlBtn>
      <MapCtlBtn title="My location" onClick={() => mapApi && mapApi.locate()}>
        <LocateIcon color="currentColor" size={15} />
      </MapCtlBtn>
      {showPlay && (
        <MapCtlBtn title={playing ? 'Pause radar loop' : 'Play radar loop'} onClick={onPlayPause} style={{ fontSize: 12 }}>
          {playing ? '⏸' : '▶'}
        </MapCtlBtn>
      )}
    </div>
  );
}

function MapTimeline({ T, tk, playing, onPlayPause, frameIndex, frameCount, onScrub, frameTime }) {
  const isMobile = useIsMobile();
  if (isMobile) return null;
  // Rail (236) + inset (20) + gap (20) = 276 on the rail side; storm panel
  // (350) + inset (20) + gap (20) = 390 on the panel side.
  const leftEdge = tk.sidebar === 'left' ? 390 : tk.sidebar === 'right' ? 276 : CC.inset;
  const rightEdge = tk.sidebar === 'right' ? 390 : 276;
  const bottomEdge = tk.sidebar === 'bottom' ? 280 : CC.inset;
  const t = frameCount > 1 ? frameIndex / (frameCount - 1) : 1;
  const timeLabel = frameTime
    ? frameTime.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', hour12: true })
    : '—';
  const atLatest = frameCount > 0 && frameIndex >= frameCount - 1;
  return (
    <CCGlass strong radius={14} padding="12px 16px" style={{
      position: 'absolute', bottom: bottomEdge, left: leftEdge, right: rightEdge,
      display: 'flex', alignItems: 'center', gap: 16, zIndex: 15,
      animation: 'rise .7s .3s ease-out both',
    }}>
      {/* Play / pause circle */}
      <div onClick={onPlayPause} title={playing ? 'Pause' : 'Play'} style={{
        width: 32, height: 32, borderRadius: '50%', background: CC.accent, flexShrink: 0,
        display: 'grid', placeItems: 'center', cursor: 'pointer', userSelect: 'none',
        boxShadow: '0 0 14px rgba(59,130,246,.6)',
      }}>
        {playing
          ? <div style={{ display: 'flex', gap: 3 }}><div style={{ width: 3, height: 12, background: '#fff', borderRadius: 1 }} /><div style={{ width: 3, height: 12, background: '#fff', borderRadius: 1 }} /></div>
          : <div style={{ width: 0, height: 0, borderLeft: '10px solid #fff', borderTop: '6px solid transparent', borderBottom: '6px solid transparent', marginLeft: 3 }} />}
      </div>
      {/* Track */}
      <div style={{ flex: 1, position: 'relative', height: 6, background: 'rgba(30,42,58,.9)', borderRadius: 3, cursor: 'pointer' }}
           onClick={(e) => {
             const r = e.currentTarget.getBoundingClientRect();
             const pct = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
             onScrub(Math.round(pct * (frameCount - 1)));
           }}>
        <div style={{ position: 'absolute', left: 0, top: 0, bottom: 0, width: `${t * 100}%`, background: 'linear-gradient(90deg, rgba(59,130,246,.3), #3b82f6)', borderRadius: 3 }} />
        {frameCount > 1 && Array.from({ length: frameCount }).map((_, i) => (
          <div key={i} style={{
            position: 'absolute', left: `${(i / (frameCount - 1)) * 100}%`,
            top: 1, width: 2, height: 4, background: CC.text3, opacity: 0.3,
            transform: 'translateX(-50%)',
          }} />
        ))}
        <div style={{
          position: 'absolute', left: `${t * 100}%`, top: -5,
          width: 16, height: 16, borderRadius: '50%', background: '#fff',
          boxShadow: '0 0 10px rgba(59,130,246,.9)', transform: 'translateX(-50%)',
        }} />
      </div>
      {/* Readout */}
      <div style={{ fontFamily: CC.mono, fontSize: 12, color: CC.fg, whiteSpace: 'nowrap' }}>
        {timeLabel}
        <span style={{ color: CC.muted }}>
          {frameCount > 1 ? ` · ${frameCount}-frame loop` : ''}
          {atLatest && frameCount > 0 ? ' · latest' : ''}
        </span>
      </div>
    </CCGlass>
  );
}

Object.assign(window, { MapControls, MapTimeline, MapCtlBtn });
