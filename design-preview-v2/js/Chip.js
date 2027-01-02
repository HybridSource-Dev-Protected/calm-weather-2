// Chip.js — Chip, PulseDot, LoadingIndicator UI primitives

function Chip({ children, color, bg, strong, style = {} }) {
  return (
    <span style={{
      display: 'inline-flex', alignItems: 'center', gap: 6,
      padding: '3px 8px', borderRadius: 6,
      fontSize: 10, fontWeight: 700, letterSpacing: '0.1em',
      textTransform: 'uppercase',
      color: color || '#9ca3af',
      background: bg || 'transparent',
      border: strong ? 'none' : '1px solid currentColor',
      borderColor: strong ? undefined : 'rgba(148,163,184,0.25)',
      ...style,
    }}>{children}</span>
  );
}

function PulseDot({ color, size = 8 }) {
  return (
    <span style={{
      display: 'inline-block', width: size, height: size, borderRadius: '50%',
      background: color, color: color, position: 'relative',
      boxShadow: `0 0 0 0 ${color}`,
      animation: 'calmPulse 2s ease-out infinite',
    }} />
  );
}

/**
 * LoadingIndicator
 *   Reusable loading placeholder shown anywhere data is in-flight.
 *   - variant="radar" (default): rotating conic-gradient ring with pulsing
 *     centre dot — visually on-theme for a weather/radar app.
 *   - variant="dots": compact inline three-dot bounce — use inside tight
 *     spots like collapsible panels.
 *
 *   Props:
 *     label   — optional text displayed under / beside the animation.
 *     size    — diameter of the spinner in px (default 44 for radar, ignored for dots).
 *     accent  — the colour of the sweep/dots (defaults to the page accent red).
 *     sub     — optional second line of smaller muted text.
 *     inline  — when true, renders a compact horizontal layout instead of centred.
 */
function LoadingIndicator({ variant = 'radar', label, sub, size = 44, accent = '#3b82f6', inline = false, muted = '#6b7280', minHeight }) {
  if (variant === 'dots') {
    return (
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 10, fontSize: 12, color: muted }}>
        <span style={{ display: 'inline-flex', gap: 3 }}>
          {[0, 1, 2].map(i => (
            <span key={i} style={{
              width: 5, height: 5, borderRadius: '50%', background: accent,
              animation: `calmDotBounce 1.2s ease-in-out ${i * 0.16}s infinite`,
            }} />
          ))}
        </span>
        {label && <span>{label}</span>}
      </span>
    );
  }
  // radar variant
  const ring = (
    <span style={{
      position: 'relative', display: 'inline-block',
      width: size, height: size, flexShrink: 0,
    }}>
      {/* Sweep — conic gradient that rotates. */}
      <span style={{
        position: 'absolute', inset: 0, borderRadius: '50%',
        background: `conic-gradient(from 0deg, transparent 0deg, transparent 220deg, ${accent}66 310deg, ${accent} 360deg)`,
        animation: 'calmRadarSweep 1.4s linear infinite',
        maskImage:       'radial-gradient(circle, transparent 36%, #000 38%, #000 100%)',
        WebkitMaskImage: 'radial-gradient(circle, transparent 36%, #000 38%, #000 100%)',
      }} />
      {/* Concentric ring outline */}
      <span style={{
        position: 'absolute', inset: 0, borderRadius: '50%',
        border: `1px solid ${accent}33`,
        boxSizing: 'border-box',
      }} />
      {/* Inner ring outline */}
      <span style={{
        position: 'absolute', inset: size * 0.22, borderRadius: '50%',
        border: `1px solid ${accent}22`,
        boxSizing: 'border-box',
      }} />
      {/* Centre pulsing dot */}
      <span style={{
        position: 'absolute', top: '50%', left: '50%',
        width: Math.max(6, Math.round(size * 0.16)),
        height: Math.max(6, Math.round(size * 0.16)),
        marginLeft: -Math.max(3, Math.round(size * 0.08)),
        marginTop:  -Math.max(3, Math.round(size * 0.08)),
        borderRadius: '50%', background: accent,
        boxShadow: `0 0 6px ${accent}`,
        animation: 'calmRadarPing 1.8s ease-out infinite',
      }} />
    </span>
  );
  if (inline) {
    return (
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 12 }}>
        {ring}
        {(label || sub) && (
          <span style={{ display: 'inline-flex', flexDirection: 'column', gap: 2 }}>
            {label && <span style={{ fontSize: 13, color: muted, fontWeight: 500 }}>{label}</span>}
            {sub   && <span style={{ fontSize: 11, color: muted, opacity: 0.75 }}>{sub}</span>}
          </span>
        )}
      </span>
    );
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 14, padding: '20px 16px', minHeight: minHeight || undefined, width: '100%' }}>
      {ring}
      {(label || sub) && (
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 4, textAlign: 'center' }}>
          {label && <div style={{ fontSize: 13, color: muted, fontWeight: 500 }}>{label}</div>}
          {sub   && <div style={{ fontSize: 11, color: muted, opacity: 0.75, maxWidth: 300 }}>{sub}</div>}
        </div>
      )}
    </div>
  );
}

Object.assign(window, { Chip, PulseDot, LoadingIndicator });
