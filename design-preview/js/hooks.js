// hooks.js — shared React hooks (no import/export; Babel Standalone global scope)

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
  return React.useMemo(() => {
    if (theme === 'dark') return {
      accent, bg: '#16181c', fg: '#e8eaec', muted: '#8b93a3', mutedStrong: '#b8c0cc',
      card: '#1d2026', soft: '#23272f', divider: '#2a2f38', dividerSoft: '#242830',
      chromeBg: 'rgba(24,26,32,0.82)', chromeBgSolid: '#1a1d22',
      chromeShadow: '0 4px 24px rgba(0,0,0,0.35)', chromeBorder: '1px solid rgba(255,255,255,0.06)',
      panelBg: 'rgba(22,24,28,0.92)', brandBg: '#e8eaec', brandFg: '#15171b',
      navActiveBg: '#2a2f38', navActiveFg: '#e8eaec', rowActive: 'rgba(196,70,59,0.08)', scrubFill: '#3a414d',
    };
    return {
      accent, bg: '#f4f2ea', fg: '#1a1e1a', muted: '#8a8a80', mutedStrong: '#5a5a52',
      card: '#ffffff', soft: '#f7f5ec', divider: '#e6e3d3', dividerSoft: '#efece0',
      chromeBg: 'rgba(255,255,255,0.88)', chromeBgSolid: '#ffffff',
      chromeShadow: '0 2px 16px rgba(0,0,0,0.08)', chromeBorder: '1px solid rgba(0,0,0,0.04)',
      panelBg: 'rgba(255,255,255,0.92)', brandBg: '#1a1e1a', brandFg: '#ffffff',
      navActiveBg: '#1a1e1a', navActiveFg: '#ffffff', rowActive: '#faf7e8', scrubFill: '#d6d3c3',
    };
  }, [theme, accent]);
}

Object.assign(window, { useIsMobile, useTheme });
