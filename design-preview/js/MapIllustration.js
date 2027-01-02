// MapIllustration.js — SVG map illustration component

function MapIllustration({ theme = 'light', accent = '#C4463B', showCone = true, showSupercell = true, showLabels = true, style = {} }) {
  const colors = theme === 'dark' ? {
    bg: '#16181c', land: '#1e2128', landAlt: '#23262e', water: '#111316',
    road: '#2a2f38', roadMajor: '#3a414d', border: '#2d323c', state: '#3d4452',
    city: '#8b93a3', cityDot: '#c9ced8', graticule: 'rgba(255,255,255,0.03)',
    label: 'rgba(255,255,255,0.5)',
  } : {
    bg: '#eef0e8', land: '#f5f4ec', landAlt: '#efeee4', water: '#dfe6e4',
    road: '#e4e2d6', roadMajor: '#d6d3c3', border: '#cec9b6', state: '#b8b3a0',
    city: '#6b6860', cityDot: '#3a3832', graticule: 'rgba(0,0,0,0.03)',
    label: 'rgba(0,0,0,0.45)',
  };
  return (
    <svg viewBox="0 0 1400 900" preserveAspectRatio="xMidYMid slice"
      style={{ width: '100%', height: '100%', display: 'block', background: colors.bg, ...style }}>
      <defs>
        <pattern id="graticule" width="80" height="80" patternUnits="userSpaceOnUse">
          <path d="M80 0H0V80" fill="none" stroke={colors.graticule} strokeWidth="1" />
        </pattern>
        <radialGradient id="coneFade" cx="20%" cy="50%" r="90%">
          <stop offset="0%" stopColor={accent} stopOpacity="0.55" />
          <stop offset="60%" stopColor={accent} stopOpacity="0.28" />
          <stop offset="100%" stopColor={accent} stopOpacity="0.05" />
        </radialGradient>
        <radialGradient id="hookEcho" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor={accent} stopOpacity="0.9" />
          <stop offset="40%" stopColor={accent} stopOpacity="0.55" />
          <stop offset="100%" stopColor={accent} stopOpacity="0" />
        </radialGradient>
        <radialGradient id="stormCell" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#f0c04a" stopOpacity="0.7" />
          <stop offset="40%" stopColor="#d97a3a" stopOpacity="0.55" />
          <stop offset="80%" stopColor={accent} stopOpacity="0.4" />
          <stop offset="100%" stopColor={accent} stopOpacity="0" />
        </radialGradient>
      </defs>
      <rect width="1400" height="900" fill={colors.land} />
      <rect width="1400" height="900" fill="url(#graticule)" />
      <path d="M 0 380 Q 200 360, 380 420 T 760 470 T 1100 540 T 1400 600"
        fill="none" stroke={colors.water} strokeWidth="6" opacity="0.7" />
      <path d="M 0 380 Q 200 360, 380 420 T 760 470 T 1100 540 T 1400 600"
        fill="none" stroke={colors.water} strokeWidth="2" />
      <ellipse cx="280" cy="610" rx="34" ry="18" fill={colors.water} opacity="0.85" />
      <ellipse cx="920" cy="320" rx="42" ry="22" fill={colors.water} opacity="0.85" />
      <g stroke={colors.state} strokeWidth="1.2" fill="none" opacity="0.8" strokeDasharray="4 3">
        <path d="M 0 250 L 1400 250" /><path d="M 0 550 L 1400 550" />
        <path d="M 350 0 L 350 900" /><path d="M 720 0 L 720 900" /><path d="M 1050 0 L 1050 900" />
      </g>
      <g stroke={colors.roadMajor} strokeWidth="2.5" fill="none" opacity="0.7">
        <path d="M 0 720 L 1400 680" /><path d="M 480 0 L 520 900" />
        <path d="M 0 180 Q 400 200, 800 170 T 1400 160" />
      </g>
      <g stroke={colors.road} strokeWidth="1.5" fill="none" opacity="0.6">
        <path d="M 0 440 L 1400 460" /><path d="M 180 0 L 220 900" />
        <path d="M 840 0 L 860 900" /><path d="M 1180 0 L 1220 900" /><path d="M 0 820 L 1400 800" />
      </g>
      {[
        { x: 420, y: 430, name: 'OKLAHOMA CITY', size: 'lg' },
        { x: 820, y: 260, name: 'WICHITA', size: 'md' },
        { x: 680, y: 680, name: 'DALLAS', size: 'lg' },
        { x: 280, y: 610, name: 'AMARILLO', size: 'sm' },
        { x: 980, y: 520, name: 'TULSA', size: 'md' },
        { x: 1180, y: 350, name: 'KANSAS CITY', size: 'md' },
        { x: 540, y: 200, name: 'ENID', size: 'sm' },
        { x: 380, y: 760, name: 'LAWTON', size: 'sm' },
      ].map((c, i) => {
        const r = c.size === 'lg' ? 5 : c.size === 'md' ? 3.5 : 2.5;
        return (
          <g key={i}>
            <circle cx={c.x} cy={c.y} r={r + 2} fill={colors.bg} />
            <circle cx={c.x} cy={c.y} r={r} fill={colors.cityDot} />
            {showLabels && (
              <text x={c.x + r + 6} y={c.y + 4}
                fontSize={c.size === 'lg' ? 13 : 11}
                fontWeight={c.size === 'lg' ? 600 : 500}
                fontFamily="ui-sans-serif, system-ui"
                letterSpacing="0.04em"
                fill={colors.city}>{c.name}</text>
            )}
          </g>
        );
      })}
      {showCone && (
        <g>
          <path d="M 420 430 L 1400 140 L 1400 720 Z" fill="url(#coneFade)" opacity="0.5" />
          <path d="M 420 430 L 820 260 L 1180 350 L 1260 500 L 980 520 L 680 500 Z"
            fill={accent} fillOpacity="0.2" stroke={accent} strokeWidth="1.5" strokeOpacity="0.6" />
          <path d="M 420 430 Q 700 370, 980 390 T 1300 420"
            fill="none" stroke={accent} strokeWidth="2.5" strokeDasharray="8 6" opacity="0.85" />
          {[
            { x: 620, y: 408, t: '+15m' }, { x: 820, y: 388, t: '+30m' },
            { x: 1020, y: 393, t: '+45m' }, { x: 1220, y: 413, t: '+60m' },
          ].map((m, i) => (
            <g key={i}>
              <circle cx={m.x} cy={m.y} r="5" fill={colors.bg} stroke={accent} strokeWidth="2" />
              {showLabels && (
                <text x={m.x} y={m.y - 12} fontSize="10" fontFamily="ui-monospace, monospace"
                  fontWeight="600" textAnchor="middle" fill={accent}>{m.t}</text>
              )}
            </g>
          ))}
        </g>
      )}
      {showSupercell && (
        <g>
          <ellipse cx="440" cy="420" rx="140" ry="90" fill="url(#stormCell)" />
          <g transform="translate(420 430)">
            <ellipse cx="0" cy="0" rx="55" ry="42" fill="url(#hookEcho)" />
            <path d="M -10 -30 Q 25 -38, 30 -5 Q 28 22, 0 18 Q -22 15, -18 -5"
              fill="none" stroke={accent} strokeWidth="3" opacity="0.85" />
          </g>
          <g transform="translate(420 430)">
            <polygon points="0,-10 9,6 -9,6" fill={accent} stroke={theme === 'dark' ? '#1a1a1a' : '#fff'} strokeWidth="2" />
          </g>
        </g>
      )}
      {showLabels && (
        <text x="1388" y="888" fontSize="9" fontFamily="ui-monospace, monospace"
          textAnchor="end" fill={colors.label}>© CALM · NEXRAD · OpenStreetMap</text>
      )}
    </svg>
  );
}
Object.assign(window, { MapIllustration });
