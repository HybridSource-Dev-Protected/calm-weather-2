// TweaksPanel.js — layout tweaks (Command Center is single-look, so theme and
// typography are no longer options; sidebar / alert intensity / density remain).

function TweaksPanel({ tk, setTk, visible }) {
  if (!visible) return null;
  const Row = ({ label, children }) => (
    <div style={{ marginBottom: 14 }}>
      <CCEyebrow style={{ marginBottom: 8 }}>{label}</CCEyebrow>
      {children}
    </div>
  );
  const Seg = ({ value, onChange, options }) => (
    <CCSegmented pad={3} value={value} onChange={onChange} options={options.map(o => ({ value: o.v, label: o.l }))} style={{ display: 'flex', width: '100%' }} />
  );
  return (
    <CCGlass strong padding="18px 18px 16px" style={{ position: 'fixed', right: 16, bottom: 16, width: 280, boxShadow: CC.shadowChrome, fontFamily: CC.sans, zIndex: 1000, color: CC.fg }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 16 }}>
        <div style={{ fontSize: 14, fontWeight: 600, letterSpacing: -0.2 }}>Tweaks</div>
        <CCMono size={10} color={CC.muted}>CALM · command center</CCMono>
      </div>
      <Row label="Sidebar position"><Seg value={tk.sidebar} onChange={v => setTk({ ...tk, sidebar: v })} options={[{ v: 'left', l: 'Left' }, { v: 'right', l: 'Right' }, { v: 'bottom', l: 'Bottom' }]} /></Row>
      <Row label="Alert intensity"><Seg value={tk.alert} onChange={v => setTk({ ...tk, alert: v })} options={[{ v: 'subtle', l: 'Subtle' }, { v: 'prominent', l: 'Alarming' }, { v: 'hidden', l: 'Off' }]} /></Row>
      <Row label="Density"><Seg value={tk.density} onChange={v => setTk({ ...tk, density: v })} options={[{ v: 'spacious', l: 'Spacious' }, { v: 'compact', l: 'Pro' }]} /></Row>
    </CCGlass>
  );
}
Object.assign(window, { TweaksPanel });
