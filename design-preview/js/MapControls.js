// MapControls.js — MapControls + MapTimeline components

function MapControls({ T, tk, alertShown, mapApi }) {
  const right = tk.sidebar === 'right' ? 336 : 20;
  const top = alertShown && tk.alert === 'subtle' ? 148 : 90;
  const btn = (label, title, onClick) => (
    <div key={label} onClick={onClick} title={title} style={{
      width: 36, height: 34, display: 'grid', placeItems: 'center',
      fontSize: 18, color: T.muted, cursor: 'pointer',
      borderBottom: label !== '⌖' ? `1px solid ${T.divider}` : 'none',
      transition: 'color 0.1s',
    }}>{label}</div>
  );
  return (
    <div style={{ position: 'absolute', top, right, zIndex: 15, transition: 'top 0.2s' }}>
      <div style={{ background: T.chromeBg, backdropFilter: 'blur(12px)', borderRadius: 10, padding: '2px 0', boxShadow: T.chromeShadow, border: T.chromeBorder, display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
        {btn('+', 'Zoom in',       () => mapApi && mapApi.zoomIn())}
        {btn('−', 'Zoom out',      () => mapApi && mapApi.zoomOut())}
        {btn('⌖', 'My location',   () => mapApi && mapApi.locate())}
      </div>
    </div>
  );
}

function MapTimeline({ T, tk, playing, onPlayPause, frameIndex, frameCount, onScrub, frameTime }) {
  const isMobile = useIsMobile();
  if (isMobile) return null;
  const leftEdge = tk.sidebar === 'left' ? 320 : 20;
  const rightEdge = tk.sidebar === 'right' ? 320 : 20;
  const bottomEdge = tk.sidebar === 'bottom' ? 280 : 20;
  const t = frameCount > 1 ? frameIndex / (frameCount - 1) : 1;
  const timeLabel = frameTime
    ? frameTime.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', hour12: true })
    : '—';
  return (
    <div style={{
      position: 'absolute', bottom: bottomEdge, left: leftEdge, right: rightEdge,
      background: T.chromeBg, backdropFilter: 'blur(12px)',
      borderRadius: 10, border: T.chromeBorder, boxShadow: T.chromeShadow,
      padding: '10px 16px', display: 'flex', alignItems: 'center', gap: 14,
      fontFamily: 'IBM Plex Mono, monospace', zIndex: 15,
    }}>
      <div onClick={onPlayPause} style={{ fontSize: 13, color: T.fg, cursor: 'pointer', width: 16, textAlign: 'center', userSelect: 'none' }}>
        {playing ? '⏸' : '▶'}
      </div>
      <div style={{ fontSize: 10, color: T.muted, width: 40 }}>−2h</div>
      <div style={{ flex: 1, height: 6, background: T.divider, borderRadius: 3, position: 'relative', cursor: 'pointer' }}
           onClick={(e) => {
             const r = e.currentTarget.getBoundingClientRect();
             const pct = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
             onScrub(Math.round(pct * (frameCount - 1)));
           }}>
        <div style={{ position: 'absolute', left: 0, width: `${t * 100}%`, height: '100%', background: T.scrubFill, borderRadius: 3 }} />
        {frameCount > 0 && Array.from({ length: frameCount }).map((_, i) => (
          <div key={i} style={{
            position: 'absolute', left: `${(i / (frameCount - 1)) * 100}%`,
            top: 1, width: 2, height: 4, background: T.mutedStrong, opacity: 0.4,
            transform: 'translateX(-50%)',
          }} />
        ))}
        <div style={{
          position: 'absolute', left: `${t * 100}%`, top: '50%',
          transform: 'translate(-50%, -50%)',
          width: 14, height: 14, borderRadius: '50%',
          background: T.accent, border: `2px solid ${T.chromeBgSolid}`,
          boxShadow: '0 1px 4px rgba(0,0,0,0.15)',
        }} />
      </div>
      <div style={{ fontSize: 10, color: T.muted, width: 40, textAlign: 'right' }}>NOW</div>
      <div style={{ fontSize: 11, color: T.fg, width: 72, textAlign: 'right' }}>{timeLabel}</div>
    </div>
  );
}

Object.assign(window, { MapControls, MapTimeline });
