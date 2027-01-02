// hooks.js — shared React hooks (no import/export; Babel Standalone global scope)
//
// Command Center edition: the theme is single-look (dark, full-bleed, glass).
// `useTheme` keeps every token name the screens already read (T.fg, T.card,
// T.chromeBg …) so untouched code keeps working, and adds the Command Center
// vocabulary (T.glass, T.mono, T.accentFg, tier colours …) for restyled code.

function useIsMobile() {
  const [mobile, setMobile] = React.useState(() => window.innerWidth < 640);
  React.useEffect(() => {
    const fn = () => setMobile(window.innerWidth < 640);
    window.addEventListener('resize', fn);
    return () => window.removeEventListener('resize', fn);
  }, []);
  return mobile;
}

function useTheme(theme, accent) {
  return React.useMemo(() => ({
    // ── legacy token names (kept so every screen keeps rendering) ──────────
    accent: accent || '#3b82f6',
    bg: '#0a0e17', fg: '#f3f4f6', muted: '#9ca3af', mutedStrong: '#d1d5db',
    card: '#131927', soft: 'rgba(30,42,58,.5)', divider: '#1e2a3a', dividerSoft: '#182130',
    chromeBg: 'rgba(10,14,23,.7)', chromeBgSolid: '#0a0e17',
    chromeShadow: '0 10px 40px rgba(0,0,0,.4)', chromeBorder: '1px solid rgba(30,42,58,.9)',
    panelBg: 'rgba(19,25,39,.8)', brandBg: 'rgba(59,130,246,.15)', brandFg: '#93c5fd',
    navActiveBg: 'rgba(59,130,246,.16)', navActiveFg: '#93c5fd', rowActive: 'rgba(59,130,246,.08)', scrubFill: '#3b82f6',

    // ── Command Center vocabulary ──────────────────────────────────────────
    mapBg: '#0d1320',
    glass: 'rgba(19,25,39,.7)', glassStrong: 'rgba(19,25,39,.8)', glassChrome: 'rgba(10,14,23,.8)',
    soft2: 'rgba(30,42,58,.6)', border2: '#263347', text2: '#9ca3af', dim: '#6b7280', disc: '#131927',
    accentFg: '#93c5fd', accent2: '#60a5fa', good: '#4ade80', warn: '#fbbf24', warn2: '#f97316',
    danger: '#ef4444', dangerFg: '#f87171', dangerSoft: '#fca5a5',
    mono: "'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace",
    sans: "'Space Grotesk', -apple-system, system-ui, sans-serif",
    blur: 'blur(12px)',
    glowAccent: '0 0 16px rgba(59,130,246,.45)',
    glowPrimary: '0 8px 30px rgba(59,130,246,.45)',
  }), [theme, accent]);
}

Object.assign(window, { useIsMobile, useTheme });
