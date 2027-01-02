// AlertOverlay.js — emergency alert banner (Command Center restyle)
//
// Behaviour is unchanged: 'hidden' renders nothing, the most severe active
// warning/watch is the one shown, clicking the banner (or "View") calls
// onOpen, and onDismiss still clears it. Only the chrome changed — the
// full-screen cream modal is now a slim glass banner under the topbar in the
// red status-pill language, and 'prominent' adds the EXTREME gradient strip
// plus the `glow` pulse instead of taking over the map.

function AlertOverlay({ T, tk, intensity, onDismiss, onOpen, liveAlerts = [] }) {
  const isMobile = useIsMobile();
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

  const prominent = intensity !== 'subtle';

  // Sits under the topbar (and under the map's alert-filter strip), clearing
  // whichever side the storm panel is docked to.
  const sideInset = CC.inset + 350 + 16;
  const leftEdge  = isMobile ? 10 : (tk.sidebar === 'left'  ? sideInset : (tk.density === 'compact' ? 12 : CC.inset));
  const rightEdge = isMobile ? 10 : (tk.sidebar === 'right' ? sideInset : (tk.density === 'compact' ? 12 : CC.inset));
  const topEdge   = isMobile ? 74 : (tk.density === 'compact' ? 110 : 128);

  return (
    <div onClick={onOpen} style={{
      position: 'absolute', top: topEdge, left: leftEdge, right: rightEdge, zIndex: 18,
      borderRadius: 14, overflow: 'hidden', cursor: 'pointer', boxSizing: 'border-box',
      background: CC.glassStrong, backdropFilter: 'blur(14px)', WebkitBackdropFilter: 'blur(14px)',
      border: `1px solid ${prominent ? 'rgba(239,68,68,.45)' : ccAlpha(CC.danger, .35)}`,
      boxShadow: prominent ? CC.shadowChrome : '0 10px 30px rgba(0,0,0,.35)',
      fontFamily: CC.sans, color: CC.fg,
      animation: prominent
        ? 'glow 2.4s ease-in-out infinite, rise .5s ease-out both'
        : 'rise .5s ease-out both',
    }}>
      {/* EXTREME gradient strip — prominent only */}
      {prominent && <div style={{ height: 4, background: 'linear-gradient(90deg,#7f1d1d,#dc2626)' }} />}

      <div style={{
        padding: isMobile ? '10px 12px' : '10px 16px',
        display: 'flex', alignItems: 'center', gap: 12, flexWrap: isMobile ? 'wrap' : 'nowrap',
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 9, minWidth: 0, flex: 1 }}>
          <CCBlinkDot color={CC.danger} size={7} />
          <span style={{
            fontSize: 11, fontWeight: 700, letterSpacing: '.12em', textTransform: 'uppercase',
            color: CC.dangerSoft, whiteSpace: 'nowrap', flexShrink: 0,
          }}>{alertLabel}</span>
          {alertWhere && (
            <span style={{
              fontSize: 13, fontWeight: 500, color: CC.text3, minWidth: 0,
              whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
            }}>{alertWhere} — seek shelter immediately</span>
          )}
        </div>

        {prominent && alertExpires && !isMobile && (
          <CCMono size={11} color={CC.muted} style={{ whiteSpace: 'nowrap', flexShrink: 0 }}>exp {alertExpires}</CCMono>
        )}

        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0, marginLeft: 'auto' }}>
          <CCButton variant="tinted" size="sm" onClick={(e) => { if (e) e.stopPropagation(); onOpen && onOpen(); }}>View</CCButton>
          {prominent && (
            <div onClick={(e) => { e.stopPropagation(); onDismiss && onDismiss(); }} title="Dismiss" style={{
              width: 26, height: 26, borderRadius: 8, cursor: 'pointer', flexShrink: 0,
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              border: `1px solid ${CC.border2}`, color: CC.muted, fontSize: 12, lineHeight: 1,
            }}>✕</div>
          )}
        </div>
      </div>

      {/* Prominent keeps the safety copy the old modal carried. */}
      {prominent && (
        <div style={{
          padding: isMobile ? '0 12px 10px' : '0 16px 11px',
          fontSize: 12, color: CC.text2, lineHeight: 1.5,
        }}>
          {alertBody
            ? (alertBody.length > 240 ? alertBody.slice(0, 237) + '…' : alertBody)
            : 'Move to an interior room on the lowest floor — a basement, storm cellar, or a small windowless room away from windows.'}
        </div>
      )}
    </div>
  );
}
Object.assign(window, { AlertOverlay });
