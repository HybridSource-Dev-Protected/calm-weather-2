// CommandCenter.js — design tokens + shared primitives for the Command Center
// restyle (no import/export; Babel Standalone global scope).
//
// NOTE: never use object-rest (`...rest`) in parameter destructuring in this
// bundle — Babel Standalone emits a top-level `_excluded` helper per file and
// all files share one global scope, so two files doing it throw a SyntaxError.
//
// Everything here mirrors the "Foundations" sheet of the design handoff:
// surfaces, accent/status colours, CALM tiers, NWS severities, validation
// colours, type, radii, motion. Screens compose these instead of re-declaring
// the values so the look stays consistent and a token change lands everywhere.

const CC = {
  // surfaces
  bg: '#0a0e17', map: '#0d1320',
  glass: 'rgba(19,25,39,.7)', glassStrong: 'rgba(19,25,39,.8)', glassChrome: 'rgba(10,14,23,.8)',
  soft: 'rgba(30,42,58,.5)', soft2: 'rgba(30,42,58,.6)',
  divider: '#1e2a3a', border2: '#263347', disc: '#131927',
  fg: '#f3f4f6', text2: '#9ca3af', muted: '#6b7280', text3: '#d1d5db',
  // accent + status
  accent: '#3b82f6', accentFg: '#93c5fd', accent2: '#60a5fa',
  good: '#4ade80', warn: '#fbbf24', warn2: '#f97316',
  danger: '#ef4444', dangerFg: '#f87171', dangerSoft: '#fca5a5',
  // CALM risk tiers (badge/marker fill) and their text variants
  tiers:    { very_low: '#166534', low: '#eab308', moderate: '#f97316', high: '#dc2626', extreme: '#7f1d1d' },
  tierText: { very_low: '#4ade80', low: '#fbbf24', moderate: '#fb923c', high: '#f87171', extreme: '#f87171' },
  tierGlow: { very_low: 'rgba(22,101,52,.6)', low: 'rgba(234,179,8,.6)', moderate: 'rgba(249,115,22,.7)', high: 'rgba(220,38,38,.7)', extreme: 'rgba(220,38,38,.9)' },
  tierRing: { extreme: '#ef4444', high: '#f87171' },
  // NWS severities (unchanged from the codebase)
  nws: { warning: '#C4463B', watch: '#d97a3a', svr: '#c9a84a', flood: '#6f9bd3', other: '#6f9bd3' },
  nwsText: { warning: '#f87171', watch: '#fb923c', svr: '#fbbf24', flood: '#93c5fd', other: '#93c5fd' },
  spcEnh: '#ff8000',
  tds: '#c4b5fd', tdsBorder: 'rgba(167,139,250,.5)',
  // validation
  caught: '#4ade80', near: '#fbbf24', missed: '#f87171',
  caughtBg: 'rgba(74,222,128,.14)', nearBg: 'rgba(251,191,36,.14)', missedBg: 'rgba(248,113,113,.14)',
  // type
  mono: "'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace",
  sans: "'Space Grotesk', -apple-system, system-ui, sans-serif",
  // chrome geometry
  topbarH: 56, topbarTop: 16, inset: 20, tabbarH: 76,
  // shadows
  shadowChrome: '0 10px 40px rgba(0,0,0,.4)',
  glowAccent: '0 0 16px rgba(59,130,246,.45)',
  glowPrimary: '0 8px 30px rgba(59,130,246,.45)',
};

// ── helpers ──────────────────────────────────────────────────────────────────

/** Normalise any tier-ish string ("EXTREME", "very low", "Very_Low") → key or null. */
function ccTier(sev) {
  const s = String(sev || '').toLowerCase().trim().replace(/[\s-]+/g, '_');
  if (!s) return null;
  if (s.startsWith('very')) return 'very_low';
  if (s === 'extreme' || s === 'high' || s === 'moderate' || s === 'low') return s;
  return null;
}
function ccNws(sev) {
  const s = String(sev || '').toLowerCase().trim();
  if (s === 'warning' || s === 'watch' || s === 'svr' || s === 'flood') return s;
  if (s.includes('tornado warning') || s.includes('tor warn')) return 'warning';
  if (s.includes('watch')) return 'watch';
  if (s.includes('severe') || s.includes('thunder')) return 'svr';
  if (s.includes('flood')) return 'flood';
  return null;
}
/** Fill colour for a CALM tier or NWS severity. */
function ccColor(sev) {
  const t = ccTier(sev); if (t) return CC.tiers[t];
  const n = ccNws(sev);  if (n) return CC.nws[n];
  return CC.accent;
}
/** Readable text colour for the same input. */
function ccTextColor(sev) {
  const t = ccTier(sev); if (t) return CC.tierText[t];
  const n = ccNws(sev);  if (n) return CC.nwsText[n];
  return CC.accentFg;
}
function ccGlow(sev) {
  const t = ccTier(sev); if (t) return CC.tierGlow[t];
  return 'rgba(59,130,246,.5)';
}
function ccTierLabel(sev) {
  const t = ccTier(sev);
  return t ? t.replace('_', ' ').toUpperCase() : String(sev || '').toUpperCase();
}
/** Marker disc size by tier: 16/14/12/10 (extreme → low). */
function ccMarkerSize(sev) {
  return ({ extreme: 16, high: 14, moderate: 12, low: 10, very_low: 8 })[ccTier(sev)] || 10;
}
/** Probability ring: conic gradient string for `pct` in the given colour. */
function ccRingGradient(pct, color) {
  const p = Math.max(0, Math.min(100, Math.round(Number(pct) || 0)));
  return `conic-gradient(${color} 0 ${p}%, rgba(255,255,255,.08) ${p}%)`;
}
/** rgba() helper for hex colours: ccAlpha('#3b82f6', .16) */
function ccAlpha(hex, a) {
  const h = String(hex || '').replace('#', '');
  if (h.length !== 6) return hex;
  const r = parseInt(h.slice(0, 2), 16), g = parseInt(h.slice(2, 4), 16), b = parseInt(h.slice(4, 6), 16);
  return `rgba(${r},${g},${b},${a})`;
}
/** Stagger helper: `ccRise(i)` → animation string for the i-th card. */
function ccRise(i = 0, base = 0.7) { return `rise ${base}s ${(i * 0.1).toFixed(2)}s ease-out both`; }

// ── primitives ───────────────────────────────────────────────────────────────

/** Glass card. `strong` → .8 alpha / blur 14. Pass any extra style/props. */
function CCGlass({ strong = false, radius = 14, padding, style = {}, children, onClick, title, className, id }) {
  return (
    <div onClick={onClick} title={title} className={className} id={id} style={{
      background: strong ? CC.glassStrong : CC.glass,
      backdropFilter: strong ? 'blur(14px)' : 'blur(10px)',
      WebkitBackdropFilter: strong ? 'blur(14px)' : 'blur(10px)',
      border: `1px solid ${CC.divider}`, borderRadius: radius,
      padding, boxSizing: 'border-box', ...style,
    }}>{children}</div>
  );
}

/** Soft inner tile (rgba(30,42,58,.5), r8–12). */
function CCTile({ radius = 10, padding = 12, style = {}, children, onClick, title }) {
  return <div onClick={onClick} title={title} style={{ background: CC.soft, borderRadius: radius, padding, boxSizing: 'border-box', ...style }}>{children}</div>;
}

/** Eyebrow label: 10–11px, 700, uppercase, tracked. */
function CCEyebrow({ size = 10, color = CC.muted, spacing = '.14em', style = {}, children, onClick, title }) {
  return <div onClick={onClick} title={title} style={{ fontSize: size, fontWeight: 700, letterSpacing: spacing, textTransform: 'uppercase', color, ...style }}>{children}</div>;
}

/** Mono span for numerals / times / coords. */
function CCMono({ size, weight, color, style = {}, children, onClick, title }) {
  return <span onClick={onClick} title={title} style={{ fontFamily: CC.mono, fontSize: size, fontWeight: weight, color, ...style }}>{children}</span>;
}

/** Tier badge: 10px/700/.1em uppercase, white on tier colour (LOW → #111 text). */
function CCTierBadge({ sev, children, style = {} }) {
  const t = ccTier(sev);
  const bg = t ? CC.tiers[t] : ccColor(sev);
  return (
    <span style={{
      display: 'inline-block', fontSize: 10, fontWeight: 700, letterSpacing: '.1em', textTransform: 'uppercase',
      padding: '4px 8px', borderRadius: 6, background: bg, color: t === 'low' ? '#111' : '#fff', whiteSpace: 'nowrap', ...style,
    }}>{children || ccTierLabel(sev)}</span>
  );
}

/** Outline chip (TDS, "Active 38m", etc.). */
function CCOutlineChip({ color = CC.text2, border, size = 10, weight = 600, style = {}, children }) {
  return (
    <span style={{ display: 'inline-block', fontSize: size, fontWeight: weight, padding: '3px 7px', borderRadius: 6, border: `1px solid ${border || ccAlpha(color, .5)}`, color, whiteSpace: 'nowrap', ...style }}>{children}</span>
  );
}

/** Tinted chip (type chip on alert cards, "Experimental"). */
function CCTintChip({ color = CC.accentFg, bg, size = 11, style = {}, children }) {
  return (
    <span style={{ display: 'inline-block', fontSize: size, fontWeight: 700, padding: '4px 9px', borderRadius: 6, background: bg || ccAlpha(color, .15), color, whiteSpace: 'nowrap', ...style }}>{children}</span>
  );
}

/** LIVE tag. `tone` = 'good' (default) | 'warn'. */
function CCLiveTag({ children = 'LIVE', tone = 'good', style = {} }) {
  const c = tone === 'warn' ? CC.warn : CC.good;
  return <span style={{ fontSize: 10, padding: '2px 7px', borderRadius: 4, background: ccAlpha(c, .15), color: c, fontWeight: 700, letterSpacing: '.04em', whiteSpace: 'nowrap', ...style }}>{children}</span>;
}

/** Blinking live dot. */
function CCBlinkDot({ color = CC.danger, size = 6, speed = 1.4, style = {} }) {
  return <span style={{ display: 'inline-block', width: size, height: size, borderRadius: '50%', background: color, animation: `blink ${speed}s infinite`, flexShrink: 0, ...style }} />;
}

/** Status pill: red (active), green (clear), amber (near). */
function CCStatusPill({ tone = 'red', size = 12, dot = true, style = {}, children, onClick, title }) {
  const c = tone === 'green' ? CC.good : tone === 'amber' ? CC.warn : CC.danger;
  const fg = tone === 'green' ? CC.good : tone === 'amber' ? CC.warn : CC.dangerSoft;
  return (
    <div onClick={onClick} title={title} style={{
      display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: size, color: fg,
      border: `1px solid ${ccAlpha(c, .35)}`, padding: '5px 12px', borderRadius: 999, background: ccAlpha(c, .08),
      whiteSpace: 'nowrap', ...style,
    }}>{dot && <CCBlinkDot color={c} />}{children}</div>
  );
}

/** Buttons: primary / secondary / tinted / danger. */
function CCButton({ variant = 'primary', size = 'md', onClick, style = {}, children, title, disabled = false, id, className }) {
  const [hover, setHover] = React.useState(false);
  const pad = size === 'lg' ? '14px 24px' : size === 'sm' ? '8px 14px' : '12px 20px';
  const fs = size === 'lg' ? 15 : size === 'sm' ? 12 : 14;
  const base = { display: 'inline-flex', alignItems: 'center', justifyContent: 'center', gap: 8, padding: pad, borderRadius: 10, fontSize: fs, fontWeight: 600, cursor: disabled ? 'not-allowed' : 'pointer', userSelect: 'none', transition: 'background .15s, color .15s, transform .05s', fontFamily: CC.sans, whiteSpace: 'nowrap', opacity: disabled ? .55 : 1, boxSizing: 'border-box' };
  const v = variant === 'primary'
    ? { background: hover ? '#4f8ff7' : CC.accent, color: '#fff', boxShadow: CC.glowPrimary, border: '1px solid transparent' }
    : variant === 'tinted'
    ? { background: ccAlpha(CC.accent, hover ? .22 : .16), color: hover ? '#bfdbfe' : CC.accentFg, border: `1px solid ${ccAlpha(CC.accent, .35)}`, fontSize: fs - 1, padding: size === 'md' ? '10px 18px' : pad }
    : variant === 'danger'
    ? { background: hover ? '#ef4444' : '#dc2626', color: '#fff', border: '1px solid transparent', fontFamily: CC.mono, fontSize: 12, padding: '8px 14px', borderRadius: 8 }
    : { background: hover ? 'rgba(19,25,39,.85)' : 'rgba(19,25,39,.6)', color: CC.fg, border: `1px solid ${CC.border2}`, fontWeight: 500 };
  return (
    <div role="button" title={title} onClick={disabled ? undefined : onClick}
      onMouseEnter={() => setHover(true)} onMouseLeave={() => setHover(false)}
      id={id} className={className} style={{ ...base, ...v, ...style }}>{children}</div>
  );
}

/** Filter pill (8px 14px, r8, 12px/500). */
function CCFilterPill({ on = false, onClick, color = CC.accent, style = {}, children, title }) {
  return (
    <span title={title} onClick={onClick} style={{
      display: 'inline-flex', alignItems: 'center', gap: 6, padding: '8px 14px', borderRadius: 8, fontSize: 12, fontWeight: 500, cursor: 'pointer', userSelect: 'none', whiteSpace: 'nowrap',
      background: on ? ccAlpha(color, .18) : 'transparent', color: on ? (color === CC.accent ? CC.accentFg : color) : CC.text2,
      border: `1px solid ${on ? ccAlpha(color, .4) : CC.border2}`, transition: 'background .15s, color .15s', ...style,
    }}>{children}</span>
  );
}

/** Layer chip (6px 10px, r999, 11px). */
function CCLayerChip({ on = false, onClick, color = CC.accent, style = {}, children, title }) {
  return (
    <span title={title} onClick={onClick} style={{
      display: 'inline-flex', alignItems: 'center', gap: 6, padding: '6px 10px', borderRadius: 999, fontSize: 11, cursor: 'pointer', userSelect: 'none', whiteSpace: 'nowrap',
      background: on ? ccAlpha(color, .2) : CC.glassStrong, color: on ? (color === CC.accent ? CC.accentFg : color) : CC.text2,
      border: `1px solid ${on ? ccAlpha(color, .5) : CC.border2}`, transition: 'background .15s, color .15s', ...style,
    }}>{children}</span>
  );
}

/** Mono freshness chip: "Radar <good>1m</good>". */
function CCMonoChip({ style = {}, border = CC.divider, children }) {
  return <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, padding: '6px 10px', borderRadius: 8, background: CC.glassChrome, backdropFilter: 'blur(8px)', WebkitBackdropFilter: 'blur(8px)', border: `1px solid ${border}`, color: CC.text2, fontSize: 11, fontFamily: CC.mono, whiteSpace: 'nowrap', ...style }}>{children}</span>;
}

/** Segmented control (glass pill, padding 3–5, active segment tinted). */
function CCSegmented({ options = [], value, onChange, pad = 5, style = {}, mono = false }) {
  return (
    <div style={{ display: 'inline-flex', gap: 4, background: 'rgba(19,25,39,.75)', backdropFilter: 'blur(14px)', WebkitBackdropFilter: 'blur(14px)', border: `1px solid ${CC.divider}`, borderRadius: 12, padding: pad, ...style }}>
      {options.map(o => {
        const on = o.value === value;
        return (
          <div key={o.value} onClick={() => onChange && onChange(o.value)} style={{
            flex: 1, textAlign: 'center', fontSize: 12, fontWeight: on ? 600 : 500, padding: '8px 12px', borderRadius: 8, cursor: 'pointer', userSelect: 'none', whiteSpace: 'nowrap',
            background: on ? ccAlpha(CC.accent, .18) : 'transparent', color: on ? CC.accentFg : CC.text2, transition: 'background .15s, color .15s',
          }}>{o.label}{o.count != null && <span style={{ fontFamily: CC.mono, marginLeft: 5, opacity: .9 }}>{o.count}</span>}</div>
        );
      })}
    </div>
  );
}

/** Probability ring: conic gradient of `color` to pct%, inner disc, mono label. */
function CCProbRing({ pct = 0, size = 56, color, sev, inset = 5, fontSize, label, style = {} }) {
  const c = color || ccTextColor(sev) || CC.danger;
  const inner = size - inset * 2;
  return (
    <div style={{ width: size, height: size, borderRadius: '50%', background: ccRingGradient(pct, c), display: 'grid', placeItems: 'center', flexShrink: 0, ...style }}>
      <div style={{ width: inner, height: inner, borderRadius: '50%', background: CC.disc, display: 'grid', placeItems: 'center', fontFamily: CC.mono, fontWeight: 700, fontSize: fontSize || Math.max(11, Math.round(size / 4)), color: c }}>
        {label != null ? label : `${Math.round(pct)}%`}
      </div>
    </div>
  );
}

/** Thin progress bar with growX. `pct` 0–100. */
function CCBar({ pct = 0, color = CC.accent, height = 3, delay = 0.4, glow = false, track = CC.divider, style = {} }) {
  const w = Math.max(0, Math.min(100, Number(pct) || 0));
  return (
    <div style={{ height, background: track, borderRadius: 2, overflow: 'hidden', ...style }}>
      <div style={{ width: `${w}%`, height: '100%', background: color, borderRadius: 2, transformOrigin: 'left', animation: `growX 1s ${delay}s ease-out both`, boxShadow: glow ? `0 0 8px ${color}` : 'none' }} />
    </div>
  );
}

/** Stat card: eyebrow / mono 30px / footnote. */
function CCStatCard({ label, value, foot, color = CC.fg, valueSize = 30, radius = 12, padding = '16px 18px', style = {}, onClick }) {
  return (
    <CCGlass radius={radius} padding={padding} onClick={onClick} style={{ cursor: onClick ? 'pointer' : 'default', ...style }}>
      <CCEyebrow spacing=".12em">{label}</CCEyebrow>
      <div style={{ fontFamily: CC.mono, fontSize: valueSize, fontWeight: 700, color, marginTop: 6, letterSpacing: '-.02em', lineHeight: 1.1 }}>{value}</div>
      {foot != null && <div style={{ fontSize: 11, color: CC.muted, marginTop: 4 }}>{foot}</div>}
    </CCGlass>
  );
}

/**
 * Radar scope: concentric rings + crosshair + conic sweep + risk dots.
 * dots: [{ x: 0–1, y: 0–1, sev|color, size, ring: bool, delay }]
 * children render centred (countdown, "next scan"…).
 */
function CCScope({ size = 400, dots = [], sweep = true, crosshair = true, style = {}, children }) {
  const ring1 = Math.round(size * 0.125), ring2 = Math.round(size * 0.25);
  return (
    <div style={{ position: 'relative', width: size, height: size, flexShrink: 0, ...style }}>
      <div style={{ position: 'absolute', inset: 0, borderRadius: '50%', border: `1px solid ${ccAlpha(CC.accent, .3)}` }} />
      <div style={{ position: 'absolute', inset: ring1, borderRadius: '50%', border: `1px dashed ${ccAlpha(CC.accent, .25)}` }} />
      <div style={{ position: 'absolute', inset: ring2, borderRadius: '50%', border: `1px solid ${ccAlpha(CC.accent, .2)}` }} />
      {crosshair && <React.Fragment>
        <div style={{ position: 'absolute', left: '50%', top: 0, bottom: 0, width: 1, background: ccAlpha(CC.accent, .15) }} />
        <div style={{ position: 'absolute', top: '50%', left: 0, right: 0, height: 1, background: ccAlpha(CC.accent, .15) }} />
      </React.Fragment>}
      {sweep && <div style={{ position: 'absolute', inset: 0, borderRadius: '50%', background: `conic-gradient(from 0deg, transparent, ${ccAlpha(CC.accent, .5)} 18%, transparent 20%)`, animation: 'sweep 4s linear infinite' }} />}
      {dots.map((d, i) => {
        const c = d.color || (ccTier(d.sev) ? ({ extreme: '#dc2626', high: '#dc2626', moderate: '#f97316', low: '#eab308', very_low: '#166534' })[ccTier(d.sev)] : CC.accent);
        const s = d.size || (ccTier(d.sev) === 'extreme' ? 14 : ccTier(d.sev) === 'high' ? 12 : ccTier(d.sev) === 'moderate' ? 10 : 8);
        return (
          <div key={i} title={d.title} onClick={d.onClick} style={{ position: 'absolute', left: `${d.x * 100}%`, top: `${d.y * 100}%`, width: s, height: s, marginLeft: -s / 2, marginTop: -s / 2, borderRadius: '50%', background: c, boxShadow: `0 0 ${Math.round(s * 1.3)}px ${c}`, cursor: d.onClick ? 'pointer' : 'default' }}>
            {d.ring && <div style={{ position: 'absolute', inset: 0, borderRadius: '50%', border: `2px solid ${c}`, animation: `ring ${d.ringSpeed || 2}s ${d.delay || 0}s ease-out infinite` }} />}
          </div>
        );
      })}
      {children != null && <div style={{ position: 'absolute', inset: 0, display: 'grid', placeItems: 'center', textAlign: 'center', pointerEvents: 'none' }}>{children}</div>}
    </div>
  );
}

/** Sparkline bars (8 bars, yellow→red by height, last bar glows). values: 0–100. */
function CCSparkBars({ values = [], height = 34, colorFor, style = {} }) {
  const max = Math.max(1, ...values.map(v => Number(v) || 0));
  const pick = colorFor || ((v) => v >= 85 ? '#ef4444' : v >= 65 ? '#dc2626' : v >= 45 ? '#f97316' : '#eab308');
  return (
    <div style={{ display: 'flex', alignItems: 'flex-end', gap: 3, height, transformOrigin: 'bottom', animation: 'grow 1s .4s ease-out both', ...style }}>
      {values.map((v, i) => {
        const h = Math.max(6, Math.round((Number(v) || 0) / max * 100));
        const last = i === values.length - 1;
        return <div key={i} style={{ flex: 1, height: `${h}%`, background: pick(v), borderRadius: 2, boxShadow: last ? `0 0 10px ${pick(v)}` : 'none' }} />;
      })}
    </div>
  );
}

/** Section divider line. */
function CCRule({ style = {} }) { return <div style={{ height: 1, background: CC.divider, ...style }} />; }

/** Full-page background: bg colour + radial glows (+ optional grid). */
function CCBackdrop({ glows = [], grid = false, gridSize = 48, gridMask, style = {} }) {
  const bgs = glows.map(g => `radial-gradient(ellipse ${g.w || '50%'} ${g.h || '40%'} at ${g.x} ${g.y}, ${g.color}, transparent 70%)`).join(',');
  return (
    <React.Fragment>
      {bgs && <div style={{ position: 'absolute', inset: 0, background: bgs, pointerEvents: 'none', ...style }} />}
      {grid && <div style={{ position: 'absolute', inset: 0, pointerEvents: 'none', backgroundImage: `linear-gradient(${ccAlpha(CC.accent, .07)} 1px, transparent 1px), linear-gradient(90deg, ${ccAlpha(CC.accent, .07)} 1px, transparent 1px)`, backgroundSize: `${gridSize}px ${gridSize}px`, maskImage: gridMask, WebkitMaskImage: gridMask }} />}
    </React.Fragment>
  );
}

/** Hover-able icon button (30px, r8) used in the topbar and map chrome. */
function CCIconButton({ active = false, size = 30, onClick, title, style = {}, children }) {
  return (
    <div onClick={onClick} title={title} style={{
      width: size, height: size, borderRadius: 8, cursor: 'pointer', display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0,
      background: active ? ccAlpha(CC.accent, .15) : 'transparent',
      border: `1px solid ${active ? ccAlpha(CC.accent, .35) : CC.border2}`, transition: 'all .15s', ...style,
    }}>{children}</div>
  );
}

Object.assign(window, {
  CC, ccTier, ccNws, ccColor, ccTextColor, ccGlow, ccTierLabel, ccMarkerSize, ccRingGradient, ccAlpha, ccRise,
  CCGlass, CCTile, CCEyebrow, CCMono, CCTierBadge, CCOutlineChip, CCTintChip, CCLiveTag, CCBlinkDot, CCStatusPill,
  CCButton, CCFilterPill, CCLayerChip, CCMonoChip, CCSegmented, CCProbRing, CCBar, CCStatCard, CCScope, CCSparkBars,
  CCRule, CCBackdrop, CCIconButton,
});
