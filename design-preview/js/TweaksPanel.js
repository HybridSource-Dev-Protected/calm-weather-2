// TweaksPanel.js — design tweaks panel component

function TweaksPanel({ tk, setTk, visible }) {
  if (!visible) return null;
  const Row = ({ label, children }) => (
    <div style={{ marginBottom: 14 }}>
      <div style={{ fontSize: 10, fontWeight: 700, color: '#8a8a80', letterSpacing: 0.9, textTransform: 'uppercase', marginBottom: 8 }}>{label}</div>
      {children}
    </div>
  );
  const Seg = ({ value, onChange, options }) => (
    <div style={{ display: 'flex', background: '#f0ede0', borderRadius: 8, padding: 3 }}>
      {options.map(o => (
        <div key={o.v} onClick={() => onChange(o.v)} style={{
          flex: 1, padding: '7px 10px', fontSize: 11, fontWeight: 500, textAlign: 'center',
          borderRadius: 6, cursor: 'pointer',
          background: value === o.v ? '#fff' : 'transparent',
          color: value === o.v ? '#1a1e1a' : '#6a6a60',
          boxShadow: value === o.v ? '0 1px 2px rgba(0,0,0,0.06)' : 'none',
        }}>{o.l}</div>
      ))}
    </div>
  );
  return (
    <div style={{ position: 'fixed', right: 16, bottom: 16, width: 280, background: '#fffef8', borderRadius: 14, boxShadow: '0 12px 40px rgba(0,0,0,0.16)', border: '1px solid #e6e3d3', padding: '18px 18px 16px', fontFamily: '"Inter Tight", -apple-system, sans-serif', zIndex: 1000, color: '#1a1e1a' }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 16 }}>
        <div style={{ fontSize: 14, fontWeight: 600, letterSpacing: -0.2 }}>Tweaks</div>
        <div style={{ fontSize: 10, color: '#8a8a80', fontFamily: 'IBM Plex Mono, monospace' }}>CALM · alpha</div>
      </div>
      <Row label="Theme"><Seg value={tk.theme} onChange={v => setTk({ ...tk, theme: v })} options={[{ v: 'light', l: 'Light' }, { v: 'dark', l: 'Dark' }]} /></Row>
      <Row label="Sidebar position"><Seg value={tk.sidebar} onChange={v => setTk({ ...tk, sidebar: v })} options={[{ v: 'left', l: 'Left' }, { v: 'right', l: 'Right' }, { v: 'bottom', l: 'Bottom' }]} /></Row>
      <Row label="Alert intensity"><Seg value={tk.alert} onChange={v => setTk({ ...tk, alert: v })} options={[{ v: 'subtle', l: 'Subtle' }, { v: 'prominent', l: 'Alarming' }, { v: 'hidden', l: 'Off' }]} /></Row>
      <Row label="Density"><Seg value={tk.density} onChange={v => setTk({ ...tk, density: v })} options={[{ v: 'spacious', l: 'Spacious' }, { v: 'compact', l: 'Pro' }]} /></Row>
      <Row label="Typography"><Seg value={tk.type} onChange={v => setTk({ ...tk, type: v })} options={[{ v: 'humanist', l: 'Humanist' }, { v: 'mono', l: 'Mono' }, { v: 'condensed', l: 'Cond' }]} /></Row>
    </div>
  );
}
Object.assign(window, { TweaksPanel });
