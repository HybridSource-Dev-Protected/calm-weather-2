// SpcOutlookModal.js — SPC outlook modal (Command Center restyle)
//
// Same data and behaviour as before: SPC_RISK_INFO drives the category label,
// description and the header-strip colour; the footer still links out to the
// SPC product page. Only the chrome changed — glass card, eyebrow, mono meta
// tiles, tinted close button — so it matches the restyled screens.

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

  // Header strip stays in the SPC category colour. The brighter categories
  // (SLGT #c8c800, MRGL #00c800) need dark text to stay readable.
  const stripFg = ['SLGT', 'MRGL'].includes(lbl) ? '#111' : '#fff';

  return (
    <div onClick={onClose} style={{
      position: 'absolute', inset: 0, zIndex: 50,
      background: 'rgba(10,14,23,.6)', backdropFilter: 'blur(6px)', WebkitBackdropFilter: 'blur(6px)',
      display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 16, boxSizing: 'border-box',
      fontFamily: CC.sans, color: CC.fg,
    }}>
      <div onClick={e => e.stopPropagation()} style={{
        width: 'min(440px, 100%)', boxSizing: 'border-box',
        background: CC.glassStrong, backdropFilter: 'blur(14px)', WebkitBackdropFilter: 'blur(14px)',
        border: `1px solid ${CC.divider}`, borderRadius: 16, overflow: 'hidden',
        boxShadow: '0 32px 80px rgba(0,0,0,.55)', animation: 'rise .5s ease-out both',
      }}>
        {/* Header strip — SPC category colour */}
        <div style={{ padding: '16px 20px', background: info.color, display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
          <div style={{ minWidth: 0 }}>
            <CCEyebrow size={10} spacing=".14em" color={stripFg === '#111' ? 'rgba(0,0,0,.62)' : 'rgba(255,255,255,.82)'}>
              SPC Day {day} Outlook
            </CCEyebrow>
            <div style={{ fontSize: 22, fontWeight: 700, color: stripFg, letterSpacing: '-.02em', marginTop: 4 }}>{info.label}</div>
          </div>
          <div onClick={onClose} title="Close" style={{
            width: 28, height: 28, borderRadius: 8, flexShrink: 0, cursor: 'pointer',
            display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 13, lineHeight: 1,
            background: stripFg === '#111' ? 'rgba(0,0,0,.16)' : 'rgba(255,255,255,.2)', color: stripFg,
          }}>✕</div>
        </div>

        {/* Body */}
        <div style={{ padding: '20px 20px 22px' }}>
          <p style={{ fontSize: 14, color: CC.text2, lineHeight: 1.65, margin: '0 0 18px' }}>{info.desc}</p>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, marginBottom: 14 }}>
            {[
              { k: 'Outlook Day', v: `Day ${day}` },
              { k: 'Risk Level', v: info.label },
              { k: 'Valid', v: fmtSpcDate(valid) || '—' },
              { k: 'Expires', v: fmtSpcDate(expires) || '—' },
            ].map(({ k, v }) => (
              <CCTile key={k} radius={10} padding="10px 12px">
                <CCEyebrow spacing=".12em">{k}</CCEyebrow>
                <CCMono size={12.5} weight={700} color={CC.fg} style={{ display: 'block', marginTop: 5, lineHeight: 1.35 }}>{v}</CCMono>
              </CCTile>
            ))}
          </div>

          <CCTile radius={8} padding="10px 12px" style={{ fontSize: 11, color: CC.muted, lineHeight: 1.55 }}>
            Source: NOAA Storm Prediction Center. SPC outlooks are issued multiple times daily.
            Always refer to official NWS/SPC products for life-safety decisions.
          </CCTile>
        </div>

        {/* Footer */}
        <div style={{ padding: '12px 20px 16px', borderTop: `1px solid ${CC.divider}`, display: 'flex', gap: 10 }}>
          <a href="https://www.spc.noaa.gov/products/outlook/" target="_blank" rel="noopener noreferrer"
            style={{ flex: 1, textDecoration: 'none' }}>
            <CCButton variant="primary" size="sm" style={{ width: '100%' }}>View on SPC ↗</CCButton>
          </a>
          <CCButton variant="tinted" size="sm" onClick={onClose}>Close</CCButton>
        </div>
      </div>
    </div>
  );
}
Object.assign(window, { SpcOutlookModal });
