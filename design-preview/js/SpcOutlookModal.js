// SpcOutlookModal.js — SPC outlook modal (SPC_RISK_INFO is in constants.js)

function SpcOutlookModal({ T, tk, feature, day, onClose }) {
  if (!feature) return null;
  const lbl = (feature?.properties?.LABEL || '').toUpperCase();
  const info = SPC_RISK_INFO[lbl] || SPC_RISK_INFO['TSTM'];
  const props = feature.properties || {};
  const issued  = props.ISSUED  || props.issued  || null;
  const expires = props.EXPIRES || props.expires || null;
  const valid   = props.VALID   || props.valid   || null;
  const wfos    = props.IDPEXPR || props.CATEGORY || null;

  const fmtSpcDate = (s) => {
    if (!s) return null;
    if (s.length >= 12) {
      const yr = s.slice(0,4), mo = s.slice(4,6), dy = s.slice(6,8), hr = s.slice(8,10), mn = s.slice(10,12);
      try {
        return new Date(`${yr}-${mo}-${dy}T${hr}:${mn}:00Z`).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short' });
      } catch(_) { return s; }
    }
    return s;
  };

  return (
    <div onClick={onClose} style={{
      position: 'absolute', inset: 0, zIndex: 50,
      background: 'rgba(0,0,0,0.55)', backdropFilter: 'blur(3px)',
      display: 'flex', alignItems: 'center', justifyContent: 'center',
      fontFamily: tk.typeface,
    }}>
      <div onClick={e => e.stopPropagation()} style={{
        width: 420, background: T.bg, borderRadius: 16, overflow: 'hidden',
        boxShadow: '0 24px 64px rgba(0,0,0,0.5)', border: `1px solid ${T.divider}`,
      }}>
        {/* Header */}
        <div style={{ padding: '16px 22px', background: info.color, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div>
            <div style={{ fontSize: 10, fontWeight: 700, letterSpacing: 1.2, color: 'rgba(255,255,255,0.8)', textTransform: 'uppercase', marginBottom: 3 }}>
              SPC Convective Outlook · Day {day}
            </div>
            <div style={{ fontSize: 20, fontWeight: 700, color: '#fff', letterSpacing: -0.3 }}>{info.label}</div>
          </div>
          <div onClick={onClose} style={{ width: 28, height: 28, borderRadius: '50%', background: 'rgba(255,255,255,0.2)', display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer', fontSize: 14, color: '#fff', flexShrink: 0 }}>✕</div>
        </div>

        {/* Body */}
        <div style={{ padding: '20px 22px 24px' }}>
          <p style={{ fontSize: 14, color: T.mutedStrong, lineHeight: 1.65, marginBottom: 18, margin: '0 0 18px' }}>{info.desc}</p>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10, marginBottom: 16 }}>
            {[
              { k: 'Outlook Day', v: `Day ${day}` },
              { k: 'Risk Level', v: info.label },
              { k: 'Valid', v: fmtSpcDate(valid) || '—' },
              { k: 'Expires', v: fmtSpcDate(expires) || '—' },
            ].map(({ k, v }) => (
              <div key={k} style={{ padding: '10px 14px', background: T.soft, borderRadius: 10 }}>
                <div style={{ fontSize: 10, fontWeight: 600, letterSpacing: 0.8, color: T.muted, textTransform: 'uppercase', marginBottom: 4 }}>{k}</div>
                <div style={{ fontSize: 13, fontWeight: 600, color: T.fg, fontFamily: 'IBM Plex Mono, monospace' }}>{v}</div>
              </div>
            ))}
          </div>

          <div style={{ fontSize: 11, color: T.muted, lineHeight: 1.55, padding: '10px 14px', background: T.soft, borderRadius: 8 }}>
            Source: NOAA Storm Prediction Center. SPC outlooks are issued multiple times daily.
            Always refer to official NWS/SPC products for life-safety decisions.
          </div>
        </div>

        {/* Footer */}
        <div style={{ padding: '12px 22px', borderTop: `1px solid ${T.divider}`, display: 'flex', gap: 10 }}>
          <a href="https://www.spc.noaa.gov/products/outlook/" target="_blank" rel="noopener noreferrer"
            style={{ flex: 1, textAlign: 'center', padding: '10px 16px', background: info.color, color: '#fff', borderRadius: 8, fontSize: 13, fontWeight: 600, cursor: 'pointer', textDecoration: 'none', display: 'block' }}>
            View on SPC ↗
          </a>
          <div onClick={onClose} style={{ padding: '10px 16px', border: `1px solid ${T.divider}`, color: T.fg, borderRadius: 8, fontSize: 13, fontWeight: 600, cursor: 'pointer' }}>Close</div>
        </div>
      </div>
    </div>
  );
}
Object.assign(window, { SpcOutlookModal });
