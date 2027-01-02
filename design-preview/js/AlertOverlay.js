// AlertOverlay.js — emergency alert overlay component

function AlertOverlay({ T, tk, intensity, onDismiss, onOpen, liveAlerts = [] }) {
  const accent = '#C4463B'; // always red — emergency alert
  if (intensity === 'hidden') return null;

  // Pick the most severe active warning/watch to display
  const sevOrder = ['warning', 'svr', 'watch', 'flood'];
  const activeAlert = liveAlerts
    .filter(a => sevOrder.includes(a.sev))
    .sort((a, b) => sevOrder.indexOf(a.sev) - sevOrder.indexOf(b.sev))[0] || null;

  const alertLabel   = activeAlert ? activeAlert.label : 'Active Warning';
  const alertWhere   = activeAlert ? activeAlert.where  : null;
  const alertBody    = activeAlert ? (activeAlert.body || activeAlert.label) : null;
  const alertExpires = activeAlert ? activeAlert.expires : null;

  if (intensity === 'subtle') {
    const leftEdge = tk.sidebar === 'left' ? 352 : (tk.density === 'compact' ? 12 : 20);
    const rightEdge = tk.sidebar === 'right' ? 352 : (tk.density === 'compact' ? 12 : 20);
    return (
      <div onClick={onOpen} style={{
        position: 'absolute', top: tk.density === 'compact' ? 66 : 80,
        left: leftEdge, right: rightEdge,
        padding: '10px 16px', zIndex: 18,
        background: accent, color: '#fff',
        borderRadius: 10, cursor: 'pointer',
        display: 'flex', alignItems: 'center', justifyContent: 'space-between',
        boxShadow: '0 2px 14px rgba(0,0,0,0.12)', fontFamily: tk.typeface,
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <PulseDot color="#fff" size={7} />
          <span style={{ fontSize: 12, fontWeight: 700, letterSpacing: 0.6, textTransform: 'uppercase' }}>{alertLabel}</span>
          {alertWhere && <span style={{ fontSize: 13, fontWeight: 500, opacity: 0.95 }}>{alertWhere} — seek shelter immediately</span>}
        </div>
        <div style={{ fontSize: 11, opacity: 0.8 }}>View details ›</div>
      </div>
    );
  }

  return (
    <div style={{
      position: 'absolute', inset: 0, zIndex: 40,
      background: 'rgba(14, 16, 18, 0.45)', backdropFilter: 'blur(4px)',
      display: 'grid', placeItems: 'center', fontFamily: tk.typeface,
    }}>
      <div style={{ width: 540, background: '#fafaf5', borderRadius: 16, overflow: 'hidden', boxShadow: '0 30px 80px rgba(0,0,0,0.3)' }}>
        <div style={{ padding: '18px 24px', background: accent, color: '#fff', display: 'flex', alignItems: 'center', gap: 12 }}>
          <PulseDot color="#fff" size={8} />
          <div style={{ fontSize: 12, fontWeight: 700, letterSpacing: 1, textTransform: 'uppercase' }}>{alertLabel}</div>
        </div>
        <div style={{ padding: '24px 28px 20px', color: '#1a1e1a' }}>
          <div style={{ fontSize: 26, fontWeight: 500, letterSpacing: -0.5, lineHeight: 1.2, marginBottom: 14 }}>
            {alertWhere ? `Active ${alertLabel} for ${alertWhere}.` : 'Seek shelter immediately.'}
          </div>
          <div style={{ fontSize: 14, color: '#5a5a52', lineHeight: 1.55, marginBottom: 20 }}>
            {alertBody
              ? <span>{alertBody.length > 240 ? alertBody.slice(0, 237) + '…' : alertBody}</span>
              : 'Move to an interior room on the lowest floor — a basement, storm cellar, or a small windowless room away from windows.'
            }
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10, marginBottom: 8 }}>
            <div style={{ padding: 14, background: '#f0ede0', borderRadius: 10 }}>
              <div style={{ fontSize: 10, fontWeight: 600, letterSpacing: 0.8, color: '#8a8a80', textTransform: 'uppercase', marginBottom: 6 }}>Alert area</div>
              <div style={{ fontSize: 14, fontWeight: 600 }}>{alertWhere || '—'}</div>
              <div style={{ fontSize: 12, color: '#5a5a52' }}>See full alert for details</div>
            </div>
            <div style={{ padding: 14, background: '#f0ede0', borderRadius: 10 }}>
              <div style={{ fontSize: 10, fontWeight: 600, letterSpacing: 0.8, color: '#8a8a80', textTransform: 'uppercase', marginBottom: 6 }}>Expires</div>
              <div style={{ fontSize: 14, fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace' }}>{alertExpires || '—'}</div>
              <div style={{ fontSize: 12, color: '#5a5a52' }}>Always follow NWS guidance</div>
            </div>
          </div>
        </div>
        <div style={{ padding: '16px 24px', borderTop: '1px solid #e6e3d3', background: '#fff', display: 'flex', gap: 10 }}>
          <div onClick={onOpen} style={{ flex: 1, textAlign: 'center', padding: '13px 18px', background: '#1a1e1a', color: '#fff', borderRadius: 10, fontSize: 14, fontWeight: 600, cursor: 'pointer' }}>View alert details</div>
          <div onClick={onDismiss} style={{ padding: '13px 18px', background: 'transparent', color: '#1a1e1a', borderRadius: 10, fontSize: 14, fontWeight: 600, cursor: 'pointer', border: '1px solid #d6d3c3' }}>Dismiss</div>
        </div>
      </div>
    </div>
  );
}
Object.assign(window, { AlertOverlay });
