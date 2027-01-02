// AboutScreen.js — ArchNode + AboutScreen components (Command Center restyle)
//
// Layout follows the "05 About" artboard of the design handoff: orbiting rings
// behind a centred gradient title, the six-step pipeline with an animated
// dashed connector, then the risk-tier / ingredient pair. Everything the old
// About page carried that the artboard doesn't draw (mission, map key, FAQ,
// disclaimer, CTAs) follows below as glass cards. Copy is unchanged.

/**
 * Pipeline step node: numbered mono circle + title + one-line body.
 * `tag` is the step number ("01"), `accent` the ring colour, `center` fills
 * the circle solid (the highlighted ML step). Signature kept from the old
 * architecture diagram so existing call sites keep compiling.
 */
function ArchNode({ T, title, sub, tag, accent, arrow, center }) {
  const c = accent || CC.accent;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', textAlign: 'center', gap: 10, position: 'relative' }}>
      {arrow && <div style={{ position: 'absolute', left: -14, top: 20, fontSize: 14, color: CC.muted }}>→</div>}
      <div style={{
        width: 56, height: 56, borderRadius: '50%', display: 'grid', placeItems: 'center',
        background: center ? c : CC.bg,
        border: center ? 'none' : `1px solid ${ccAlpha(c, .6)}`,
        boxShadow: center ? `0 0 28px ${ccAlpha(c, .7)}` : `0 0 20px ${ccAlpha(c, c === CC.good ? .3 : .35)}`,
        fontFamily: CC.mono, fontWeight: 700, fontSize: 14, color: center ? '#fff' : (c === CC.accent ? CC.accentFg : c),
      }}>{tag}</div>
      <div style={{ fontSize: 13, fontWeight: 600, color: CC.fg }}>{title}</div>
      <div style={{ fontSize: 11, color: CC.muted, lineHeight: 1.45 }}>{sub}</div>
    </div>
  );
}

function AboutScreen({ T, tk, setScreen }) {
  const isMobile = useIsMobile();
  const [openTier, setOpenTier] = React.useState(4);
  const [openFaq, setOpenFaq] = React.useState(null);
  const [ingredientModal, setIngredientModal] = React.useState(null);

  // Tier bar colours follow the artboard exactly; text/tint variants come from CC.
  const riskTiers = [
    { k: 'VERY LOW', key: 'very_low', bar: '#166534', text: CC.tierText.very_low, action: 'Normal vigilance. Atmospheric conditions are not favorable for tornado development at this time.' },
    { k: 'LOW',      key: 'low',      bar: '#a16207', text: CC.tierText.low,      action: 'Watch-level signal. Monitor developing storms and stay weather-aware.' },
    { k: 'MODERATE', key: 'moderate', bar: '#c2410c', text: CC.tierText.moderate, action: 'Favorable environment. Know your shelter location. Be ready to act quickly.' },
    { k: 'HIGH',     key: 'high',     bar: '#dc2626', text: CC.tierText.high,     action: 'Tornado formation likely. Move to your shelter now if storms are in the area.' },
    { k: 'EXTREME',  key: 'extreme',  bar: '#7f1d1d', text: CC.tierText.extreme,  action: 'CALM identifies very high tornado risk based on radar and atmospheric conditions. Seek your shelter location and monitor official NWS warnings immediately.' },
  ];

  const howItWorks = [
    { icon: '📡', title: 'Radar analysis', short: 'Live NEXRAD rotation signatures across CONUS.', body: 'CALM continuously monitors live NEXRAD Doppler radar data across the continental U.S., looking for rotation signatures and storm structure associated with tornadic supercells.' },
    { icon: '🌩️', title: 'Atmospheric assessment', short: 'Instability, shear, low-level rotation, composite indices.', body: 'Alongside radar, CALM analyzes real-time upper-air data — instability, wind shear, low-level rotation potential, and composite severe weather indices — to understand whether the environment can support tornado development.' },
    { icon: '🧮', title: 'Risk scoring', short: 'Validated against SPC reports, one risk estimate.', center: true, body: 'CALM combines storm energy, wind shear, low-level spin, measured radar rotation and an AI that reads radar images into a single tornado risk estimate, then checks those estimates against official Storm Prediction Center tornado reports.' },
    { icon: '✅', title: 'Quality filtering', short: 'Signals without environmental support are suppressed.', body: 'Before any alert reaches you, CALM applies meteorological quality filters that cross-check each signal against the atmospheric environment. Signals that lack supporting evidence are suppressed to reduce false alarms.' },
    { icon: '🔔', title: 'Urgency-based alerting', short: 'Push only for High and Extreme.', body: 'CALM only generates push notifications for High and Extreme risk estimates. Lower-risk signals remain visible in the map but do not generate push notifications.' },
    { icon: '📊', title: 'Continuous validation', short: 'Compared against SPC reports the next day.', accent: CC.good, body: 'Every CALM risk estimate is automatically compared against official SPC storm reports the following day. This measures how the live model actually performs — including its false alarms — and publishes transparent, auditable metrics on the Stats page.' },
  ];

  const weatherCards = [
    {
      k: 'CAPE', unit: 'J/kg', name: 'Convective Available Potential Energy',
      levels: [{ l: 'Marginal', c: '#b5912a' }, { l: 'Moderate', c: '#c47c2b' }, { l: 'Large', c: '#c4463b' }, { l: 'Extreme', c: '#7b2b23' }],
      emoji: '🔥',
      short: 'Fuel: how violently air rises.',
      simple: 'Think of CAPE as the fuel in the atmosphere. It measures how much energy is available for thunderstorms to grow tall and powerful.',
      detail: 'When the sun heats the ground, warm moist air near the surface wants to rise — but sometimes a "cap" of warmer air above traps it. CAPE measures how violently that air will shoot upward once it breaks free. Low CAPE = weak storms. High CAPE = explosive thunderstorm growth, which can spin up tornadoes.',
      ranges: [
        { l: 'Marginal', v: '< 1,000 J/kg', desc: 'Weak storms possible. Unlikely to produce tornadoes on its own.' },
        { l: 'Moderate', v: '1,000–2,500 J/kg', desc: 'Decent fuel for supercells. Tornadoes possible with other ingredients.' },
        { l: 'Large', v: '2,500–4,000 J/kg', desc: 'Strong fuel. Supercell thunderstorms likely.' },
        { l: 'Extreme', v: '> 4,000 J/kg', desc: 'Explosive storm potential. Major tornado outbreak possible.' },
      ],
    },
    {
      k: 'SRH 0–1 km', unit: 'm²/s²', name: 'Storm-Relative Helicity',
      levels: [{ l: 'Weak', c: '#2e6b4a' }, { l: 'Moderate', c: '#c47c2b' }, { l: 'Large', c: '#c4463b' }, { l: 'Extreme', c: '#7b2b23' }],
      emoji: '🌀',
      short: 'Spin available near the ground.',
      simple: 'SRH measures how much spin is available near the ground for a tornado to form. More spin = more tornado-ready atmosphere.',
      detail: 'Tornadoes need rotation. SRH captures how the wind changes both speed and direction in the lowest kilometer of the atmosphere. When wind near the surface blows from one direction and wind higher up blows from another — and the storm moves through this pattern — it can tilt horizontal spinning air upright into a vertical funnel.',
      ranges: [
        { l: 'Weak', v: '< 150 m²/s²', desc: 'Little low-level spin. Tornadoes unlikely even with strong supercells.' },
        { l: 'Moderate', v: '150–300 m²/s²', desc: 'Enough rotation for supercells to produce brief tornadoes.' },
        { l: 'Large', v: '300–500 m²/s²', desc: 'Strong rotation. Significant tornadoes possible.' },
        { l: 'Extreme', v: '> 500 m²/s²', desc: 'Violent rotation. Long-track violent tornadoes possible.' },
      ],
    },
    {
      k: 'Bulk Shear 0–6 km', unit: 'kt', name: 'Deep-layer wind shear',
      levels: [{ l: 'Weak', c: '#2e6b4a' }, { l: 'Moderate', c: '#c47c2b' }, { l: 'Strong', c: '#c4463b' }, { l: 'Extreme', c: '#7b2b23' }],
      emoji: '💨',
      short: 'Organizes a storm into a supercell.',
      simple: 'Wind shear is the change in wind speed and direction from the ground up to about 4 miles high. It\'s what organizes a thunderstorm into a long-lived rotating supercell.',
      detail: 'Without wind shear, a thunderstorm\'s rain falls back into its own updraft and kills itself within an hour. When winds change direction and speed with height, the storm tilts — keeping the updraft and downdraft separate. This organization is what allows a supercell to persist for hours and produce tornadoes.',
      ranges: [
        { l: 'Weak', v: '< 25 kt', desc: 'Storms tend to be short-lived and disorganized.' },
        { l: 'Moderate', v: '25–40 kt', desc: 'Supercell potential. Organized severe storms likely.' },
        { l: 'Strong', v: '40–60 kt', desc: 'Classic supercell environment. Long-track storms possible.' },
        { l: 'Extreme', v: '> 60 kt', desc: 'Highly organized storm environment. Violent tornado risk.' },
      ],
    },
    {
      k: 'STP', unit: 'dimensionless', name: 'Significant Tornado Parameter',
      levels: [{ l: 'Near zero', c: '#2e6b4a' }, { l: 'Low', c: '#b5912a' }, { l: 'Moderate', c: '#c47c2b' }, { l: 'High', c: '#c4463b' }],
      emoji: '🌪️',
      short: 'One tornado threat score.',
      simple: 'STP is a single number that combines instability, spin, and shear into one tornado threat score. It\'s one of the most trusted tools in severe weather forecasting.',
      detail: 'Developed by the Storm Prediction Center, STP combines multiple atmospheric ingredients into a single composite index. A value above 1 indicates a favorable environment for significant tornadoes (EF2+). CALM weighs STP heavily when assessing whether a signal reflects a genuine tornado threat.',
      ranges: [
        { l: 'Near zero', v: '< 0.5', desc: 'Atmosphere is not tornado-favorable. Very unlikely.' },
        { l: 'Low', v: '0.5–1.0', desc: 'Marginal. Brief weak tornadoes cannot be ruled out.' },
        { l: 'Moderate', v: '1.0–3.0', desc: 'Favorable. Significant tornadoes (EF2+) are possible.' },
        { l: 'High', v: '> 3.0', desc: 'Strongly favorable. Violent tornadoes are a serious threat.' },
      ],
    },
    {
      k: 'SCP', unit: 'dimensionless', name: 'Supercell Composite Parameter',
      levels: [{ l: 'Near zero', c: '#2e6b4a' }, { l: 'Weak', c: '#b5912a' }, { l: 'Moderate', c: '#c47c2b' }, { l: 'Strong', c: '#c4463b' }],
      emoji: '⛈️',
      short: 'Can the atmosphere sustain a supercell?',
      simple: 'SCP measures how likely it is that a rotating supercell thunderstorm will form — the type of storm that produces almost all violent tornadoes.',
      detail: 'While STP focuses on tornado probability specifically, SCP tells you whether the atmosphere can sustain a supercell at all. A high SCP means the environment strongly supports rotating storms — which is the necessary precursor to most significant tornadoes.',
      ranges: [
        { l: 'Near zero', v: '< 1', desc: 'Supercells are unlikely. Non-tornadic storms possible.' },
        { l: 'Weak', v: '1–4', desc: 'Supercell environment. Rotating storms possible.' },
        { l: 'Moderate', v: '4–8', desc: 'Good supercell environment. Tornadoes possible.' },
        { l: 'Strong', v: '> 8', desc: 'Excellent supercell environment. High tornado threat.' },
      ],
    },
    {
      k: 'Lapse Rate', unit: '°C/km', name: '700–500 hPa temperature gradient',
      levels: [{ l: 'Stable', c: '#2e6b4a' }, { l: 'Moderate', c: '#c47c2b' }, { l: 'Steep', c: '#c4463b' }, { l: 'Very steep', c: '#7b2b23' }],
      emoji: '🌡️',
      short: 'How fast air cools with height.',
      simple: 'Lapse rate describes how quickly the air cools as you go higher up. Steeper = more unstable = more explosive storm growth.',
      detail: 'Temperature normally decreases with altitude. The faster it decreases (steep lapse rate), the more unstable the atmosphere becomes. Dry air from elevated terrain flowing over moist surface air can create extremely steep lapse rates, supercharging storm intensity and tornado potential.',
      ranges: [
        { l: 'Stable', v: '< 6 °C/km', desc: 'Atmosphere resists vertical motion. Storms struggle to develop.' },
        { l: 'Moderate', v: '6–7 °C/km', desc: 'Normal. Storms can develop with adequate moisture.' },
        { l: 'Steep', v: '7–8 °C/km', desc: 'Unstable mid-levels. Explosive storm growth likely.' },
        { l: 'Very steep', v: '> 8 °C/km', desc: 'Highly unstable. Dramatic storm intensification possible.' },
      ],
    },
  ];

  // Live-map symbols. Swatches are drawn to match what LiveRadarMap actually
  // renders — same colors, same dash patterns — so the page stays a real key.
  const mapSymbols = [
    {
      name: 'Risk estimate',
      swatch: (
        <svg viewBox="0 0 44 44" width="44" height="44">
          <circle cx="22" cy="22" r="9" fill="#C4463B" stroke="#fff" strokeWidth="2" />
        </svg>
      ),
      body: 'A filled dot marks where CALM identified tornado risk. Its color follows the risk tier and its size grows with severity. This is a measured position — the storm CALM analyzed was there at scan time.',
    },
    {
      name: 'Projected storm path',
      calm: true,
      swatch: (
        <svg viewBox="0 0 44 44" width="44" height="44">
          <polygon points="8,17 8,27 40,37 40,7" fill="#9b7bd8" fillOpacity="0.14"
                   stroke="#9b7bd8" strokeWidth="1.7" strokeDasharray="4 3" />
          <circle cx="10" cy="22" r="4.5" fill="#C4463B" stroke="#fff" strokeWidth="1.6" />
        </svg>
      ),
      body: 'A dashed violet wedge extends from the dot along the direction the storm is travelling, covering roughly the next 40 minutes (about 15–30 miles). It widens with distance because the further ahead you project, the less certain the direction becomes. Storms move — by the time a warning is issued, the threat is downstream of where it was detected, and the wedge shows that ground.',
      note: 'A projection, not a warning. It is dashed and violet specifically so it can never be mistaken for a solid red NWS warning polygon.',
    },
    {
      name: 'Storm speed and direction',
      swatch: (
        <svg viewBox="0 0 44 44" width="44" height="44">
          <line x1="7" y1="30" x2="33" y2="14" stroke="#9b7bd8" strokeWidth="2" />
          <polygon points="37,11 29,12 33,19" fill="#9b7bd8" />
          <circle cx="7" cy="30" r="3.5" fill="#9b7bd8" />
        </svg>
      ),
      body: 'When CALM reports that a storm is "moving E at 32 mph", that vector normally comes from the WSR-88D radar itself — the Storm Cell Identification and Tracking algorithm correlates each storm\'s position across successive volume scans and publishes its motion. It is the same storm-motion estimate NWS forecasters see for that cell, not a number CALM invents.',
      note: 'If no radar-tracked cell is near the detection, CALM falls back to measuring displacement across its own prior scans — and if neither source is reliable, it draws no wedge and claims no speed.',
    },
    {
      name: 'Gate-to-gate couplet',
      calm: true,
      swatch: (
        <svg viewBox="0 0 44 44" width="44" height="44">
          <circle cx="22" cy="22" r="13" fill="#ff2d2d" fillOpacity="0.08"
                  stroke="#ff2d2d" strokeWidth="1.8" strokeDasharray="4 3" />
          <circle cx="16" cy="22" r="3.2" fill="#00e676" stroke="#000" strokeWidth="0.8" />
          <circle cx="28" cy="22" r="3.2" fill="#ff3355" stroke="#000" strokeWidth="0.8" />
        </svg>
      ),
      body: 'A dashed red ring with two small dots marks direct radar evidence of rotation. The green dot is air moving toward the radar, the red dot is air moving away — when those extremes sit side by side in adjacent radar beams, the air between them is spinning. The rotational velocity is shown in knots.',
      note: 'This is the strongest single signal CALM has: measured rotation rather than inferred environment.',
    },
    {
      name: 'Rotation track',
      swatch: (
        <svg viewBox="0 0 44 44" width="44" height="44">
          <defs>
            <linearGradient id="calm-rot-swatch" x1="0" y1="0" x2="1" y2="0">
              <stop offset="0%" stopColor="#0d0887" /><stop offset="35%" stopColor="#7e03a8" />
              <stop offset="65%" stopColor="#cc4778" /><stop offset="100%" stopColor="#f0f921" />
            </linearGradient>
          </defs>
          <rect x="5" y="17" width="34" height="10" rx="5" fill="url(#calm-rot-swatch)" />
        </svg>
      ),
      body: 'An optional heat-map overlay (the ⟳ ROT button) showing where low-level rotation has been measured over the past 60 minutes, from the MRMS national radar mosaic. Brighter colors mean stronger rotation. It reveals the history of a storm\'s rotation rather than a single instant.',
    },
    {
      name: 'NWS alert polygon',
      swatch: (
        <svg viewBox="0 0 44 44" width="44" height="44">
          <polygon points="8,13 35,8 38,31 13,37" fill="#C4463B" fillOpacity="0.16"
                   stroke="#C4463B" strokeWidth="2" />
        </svg>
      ),
      body: 'Solid polygons are official National Weather Service alerts — tornado warnings in red, watches in orange, severe thunderstorm and flood alerts in their own colors. These are government-issued, drawn by meteorologists, and always take priority over anything CALM shows.',
      note: 'If a CALM symbol and an NWS polygon ever disagree, follow the NWS polygon.',
    },
  ];

  const faqs = [
    { q: 'Is CALM an official weather service?', a: 'No. CALM is an experimental research tool and is not affiliated with NOAA, the National Weather Service, or the Storm Prediction Center. For official warnings and life-safety decisions, always follow NWS alerts and local emergency management instructions.' },
    { q: 'How is CALM different from NWS tornado warnings?', a: 'NWS tornado warnings are issued by trained meteorologists and represent the official, actionable alert you should respond to. CALM is a complementary tool that attempts to identify favorable tornado environments and radar signatures before — or in areas not yet covered by — an official warning. Think of CALM as an additional layer of situational awareness, not a replacement.' },
    { q: 'How often does CALM update?', a: 'CALM scans the continental U.S. approximately every 5 minutes during active weather, pulling the latest radar data and upper-air analysis. The map and sidebar refresh automatically as new risk estimates arrive.' },
    { q: 'Why does CALM show a risk tier instead of a probability percentage?', a: 'CALM shows a risk tier (Moderate / High / Extreme) and the underlying ingredients rather than a single probability number. Validation against SPC storm reports showed the raw percentage was systematically overconfident and did not reliably track how often tornadoes actually occurred, so a precise-looking number would have been misleading. The tier reflects how strongly current radar and atmospheric conditions favor a tornado; always treat High and Extreme seriously, even if no tornado ultimately forms.' },
    { q: 'Why does CALM sometimes show elevated risk where NWS has no warning?', a: 'CALM may flag a developing storm environment before NWS meteorologists issue a formal warning. This can represent genuine early awareness — or it can be a false alarm. CALM\'s validation against SPC storm reports helps measure how often each scenario occurs, and that data is reflected on the Stats page.' },
    { q: 'What should I do when CALM shows a High or Extreme risk estimate?', a: 'Monitor the situation and check official NWS alerts immediately. Move to your pre-planned shelter if a tornado warning is issued for your county. CALM is a supplemental awareness tool — always follow official NWS warnings.' },
    { q: 'How accurate is CALM?', a: 'CALM\'s accuracy is tracked daily on the Stats page using three standard metrics: Probability of Detection (POD), False Alarm Rate (FAR), and Critical Success Index (CSI), all measured against official SPC storm reports. The scoring method does not change on its own — validation measures how it actually performs, and changes are only made after review. That means the metrics on the Stats page always describe the method you are currently seeing. Like other tornado guidance, CALM performs better in classic Great Plains supercell environments and less well for marginal or QLCS tornado events, and its false alarm rate is substantially higher than an official warning service — which is why CALM supplements NWS warnings rather than replacing them.' },
    { q: 'Does CALM cover the entire United States?', a: 'CALM focuses on the continental U.S. (CONUS), with highest scan density across the traditional tornado belt — from the Southern Plains through the Midwest and Southeast. Coverage is tied to NEXRAD radar availability and upper-air data resolution.' },
    { q: 'Why do some risk estimates disappear quickly?', a: 'CALM risk estimates expire once the atmospheric risk window closes — typically 45 minutes from the original scan, extended to 60 minutes when radar directly measures rotation in the storm, and to 90 minutes when radar also detects a debris signature. Expired risk estimates are automatically removed from the live view. They remain on the Stats page for validation and historical reference.' },
    { q: 'Can I use CALM to protect my family?', a: 'CALM can help you stay aware of developing severe weather, but it should always be used alongside — never instead of — official NWS warnings. Have a shelter plan, a NOAA Weather Radio, and know your local emergency alert system. No app replaces preparedness.' },
  ];

  const gutter = isMobile ? 16 : 72;
  const tier = riskTiers[openTier];

  // Section heading row: 20px title + 12px muted sub (artboard "How CALM works" row).
  const Heading = ({ title, sub, size = 20 }) => (
    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 16, flexWrap: 'wrap' }}>
      <div style={{ fontSize: size, fontWeight: 600, color: CC.fg }}>{title}</div>
      {sub && <div style={{ fontSize: 12, color: CC.muted, lineHeight: 1.45 }}>{sub}</div>}
    </div>
  );

  const Paragraph = ({ children }) => (
    <p style={{ margin: 0, fontSize: 14, lineHeight: 1.65, color: CC.text2 }}>{children}</p>
  );

  return (
    <div style={{ position: 'absolute', inset: 0, background: CC.bg, overflow: 'auto', fontFamily: tk.typeface, color: CC.fg }}>
      {/* Backdrop: top glow + two orbiting rings, clipped so they sit behind the title only. */}
      <div style={{ position: 'absolute', left: 0, right: 0, top: 0, height: isMobile ? 360 : 440, overflow: 'hidden', pointerEvents: 'none' }}>
        <div style={{ position: 'absolute', inset: 0, background: 'radial-gradient(ellipse 50% 45% at 50% 0%, rgba(59,130,246,.22), transparent 70%)' }} />
        <div style={{ position: 'absolute', left: '50%', top: -260, width: 620, height: 620, marginLeft: -310, borderRadius: '50%', border: `1px solid ${ccAlpha(CC.accent, .18)}`, animation: 'orbit 60s linear infinite' }}>
          <div style={{ position: 'absolute', left: '50%', top: -4, width: 8, height: 8, marginLeft: -4, borderRadius: '50%', background: CC.accent, boxShadow: `0 0 12px ${CC.accent}` }} />
        </div>
        <div style={{ position: 'absolute', left: '50%', top: -180, width: 460, height: 460, marginLeft: -230, borderRadius: '50%', border: `1px dashed ${ccAlpha(CC.accent, .22)}`, animation: 'orbit 40s linear infinite reverse' }}>
          <div style={{ position: 'absolute', left: '50%', bottom: -4, width: 8, height: 8, marginLeft: -4, borderRadius: '50%', background: CC.danger, boxShadow: `0 0 12px ${CC.danger}` }} />
        </div>
      </div>

      <div style={{ position: 'relative', paddingTop: isMobile ? 76 : 108, paddingBottom: isMobile ? 100 : 48 }}>
        {/* Hero */}
        <div style={{ textAlign: 'center', padding: `0 ${gutter}px`, animation: 'rise .8s ease-out both' }}>
          <div style={{ fontSize: isMobile ? 36 : 52, fontWeight: 700, letterSpacing: '-.03em', lineHeight: 1 }}>
            About <span style={{ background: 'linear-gradient(90deg,#60a5fa,#3b82f6)', WebkitBackgroundClip: 'text', backgroundClip: 'text', color: 'transparent' }}>CALM</span>
          </div>
          <p style={{ margin: '14px auto 0', fontSize: isMobile ? 15 : 17, lineHeight: 1.55, color: CC.text2, maxWidth: 600, textWrap: 'pretty' }}>
            An independent platform for tornado risk assessment — built to give you earlier awareness, not to replace official warnings.
          </p>
          <div style={{ display: 'flex', gap: 8, justifyContent: 'center', flexWrap: 'wrap', marginTop: 18, fontSize: 11, fontWeight: 600, letterSpacing: '.04em' }}>
            {['Radar Analysis', 'Atmospheric Modeling', 'Storm Ingredients', 'Real-time Alerts', 'Daily Validation'].map(t => (
              <span key={t} style={{ padding: '5px 12px', borderRadius: 999, border: `1px solid ${CC.border2}`, background: CC.glass, color: CC.text2 }}>{t}</span>
            ))}
          </div>
        </div>

        {/* Pipeline */}
        <div style={{ padding: `${isMobile ? 40 : 56}px ${gutter}px 0`, animation: 'rise .8s .2s ease-out both' }}>
          <Heading title="How CALM works" sub="Six steps from raw data to your alert — every 5 minutes, around the clock." />
          <div style={{ position: 'relative', marginTop: 18 }}>
            {!isMobile && (
              <div style={{ position: 'absolute', left: 40, right: 40, top: 28, height: 2, background: 'repeating-linear-gradient(90deg,#3b82f6 0 14px,transparent 14px 20px)', animation: 'flow 1s linear infinite', opacity: .7 }} />
            )}
            <div style={{ display: 'grid', gridTemplateColumns: isMobile ? 'repeat(2, 1fr)' : 'repeat(6, 1fr)', gap: isMobile ? 20 : 12, position: 'relative' }}>
              {howItWorks.map((s, i) => (
                <ArchNode key={s.title} T={T} tag={String(i + 1).padStart(2, '0')} title={s.title} sub={s.short}
                  accent={s.accent || CC.accent} center={!!s.center} />
              ))}
            </div>
          </div>

          {/* Full step descriptions (the artboard only carries the one-liners). */}
          <CCGlass padding={18} style={{ marginTop: 18 }}>
            <Heading title="The six steps in detail" size={14} />
            <div style={{ display: 'grid', gridTemplateColumns: isMobile ? '1fr' : 'repeat(3, 1fr)', gap: 8, marginTop: 14 }}>
              {howItWorks.map((s, i) => (
                <CCTile key={s.title} padding={12} style={{ border: `1px solid ${CC.divider}` }}>
                  <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
                    <CCMono size={11} weight={700} color={s.accent ? CC.good : CC.accentFg}>{String(i + 1).padStart(2, '0')}</CCMono>
                    <span style={{ fontSize: 13, fontWeight: 600, color: CC.fg }}>{s.icon} {s.title}</span>
                  </div>
                  <div style={{ fontSize: 12, color: CC.text2, lineHeight: 1.55, marginTop: 6 }}>{s.body}</div>
                </CCTile>
              ))}
            </div>
          </CCGlass>
        </div>

        {/* Tiers + ingredients */}
        <div style={{ padding: `${isMobile ? 24 : 32}px ${gutter}px 0`, display: 'grid', gridTemplateColumns: isMobile ? '1fr' : '1fr 1.4fr', gap: 14, animation: 'rise .8s .4s ease-out both' }}>
          {/* (a) Understanding risk levels */}
          <CCGlass padding={18}>
            <div style={{ fontSize: 14, fontWeight: 600 }}>Understanding risk levels</div>
            <div style={{ fontSize: 11, color: CC.muted, marginTop: 4, lineHeight: 1.45 }}>Every CALM risk estimate is assigned one of five risk tiers. Tap a tier to learn what it means for you.</div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(5, 1fr)', gap: 4, marginTop: 14, height: 34 }}>
              {riskTiers.map((r, i) => (
                <div key={r.k} onClick={() => setOpenTier(i)} title={r.k} style={{
                  background: r.bar, cursor: 'pointer',
                  borderRadius: i === 0 ? '6px 0 0 6px' : i === 4 ? '0 6px 6px 0' : 0,
                  outline: i === openTier ? '2px solid #fff' : 'none', outlineOffset: 2,
                  transformOrigin: 'left', animation: `growX .5s ${(0.6 + i * 0.1).toFixed(1)}s both`,
                }} />
              ))}
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(5, 1fr)', gap: 4, marginTop: 6, fontSize: 9, fontWeight: 700, letterSpacing: '.08em', textAlign: 'center' }}>
              {riskTiers.map((r, i) => (
                <span key={r.k} onClick={() => setOpenTier(i)} style={{ color: i === openTier ? CC.fg : CC.text2, cursor: 'pointer' }}>{r.k}</span>
              ))}
            </div>
            <div style={{ marginTop: 12, padding: '12px 14px', borderRadius: 10, background: ccAlpha(tier.bar, .25), border: `1px solid ${ccAlpha(tier.key === 'extreme' ? CC.danger : tier.text, .35)}`, fontSize: 12, lineHeight: 1.5, color: '#e5e7eb' }}>
              <b style={{ color: tier.text }}>{tier.k}</b> — {tier.action}
            </div>
            <div style={{ marginTop: 12, display: 'flex', flexDirection: 'column', gap: 6 }}>
              {riskTiers.map((r, i) => i !== openTier && (
                <div key={r.k} onClick={() => setOpenTier(i)} style={{ display: 'flex', gap: 10, alignItems: 'flex-start', padding: '8px 10px', borderRadius: 8, background: CC.soft, cursor: 'pointer', fontSize: 12, lineHeight: 1.5, color: CC.text2 }}>
                  <span style={{ width: 8, height: 8, borderRadius: '50%', background: r.bar, flexShrink: 0, marginTop: 5 }} />
                  <span><b style={{ color: r.text, letterSpacing: '.04em' }}>{r.k}</b> — {r.action}</span>
                </div>
              ))}
            </div>
          </CCGlass>

          {/* (b) Weather ingredients explained */}
          <CCGlass padding={18}>
            <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
              <div style={{ fontSize: 14, fontWeight: 600 }}>Weather ingredients explained</div>
              <div style={{ fontSize: 11, color: CC.muted }}>Tap any card for thresholds</div>
            </div>
            <div style={{ fontSize: 11, color: CC.muted, marginTop: 4, lineHeight: 1.45 }}>CALM analyzes these six atmospheric parameters to understand whether the environment supports tornado development.</div>
            <div style={{ display: 'grid', gridTemplateColumns: isMobile ? '1fr 1fr' : 'repeat(3, 1fr)', gap: 8, marginTop: 14 }}>
              {weatherCards.map(w => (
                <CCTile key={w.k} padding={12} onClick={() => setIngredientModal(w)}
                  style={{ border: `1px solid ${CC.divider}`, cursor: 'pointer', transition: 'border-color .15s' }}
                  onMouseEnter={e => e.currentTarget.style.borderColor = CC.accent}
                  onMouseLeave={e => e.currentTarget.style.borderColor = CC.divider}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 6 }}>
                    <b style={{ fontSize: 13, fontWeight: 600 }}>{w.k}</b>
                    <CCMono size={10} color={CC.muted}>{w.unit === 'dimensionless' ? 'index' : w.unit}</CCMono>
                  </div>
                  <div style={{ fontSize: 11, color: CC.text2, marginTop: 4, lineHeight: 1.4 }}>{w.short}</div>
                  <div style={{ display: 'flex', gap: 3, marginTop: 8, height: 4 }}>
                    {w.levels.map(lv => <span key={lv.l} title={lv.l} style={{ flex: 1, background: lv.c, borderRadius: 2 }} />)}
                  </div>
                </CCTile>
              ))}
            </div>
          </CCGlass>
        </div>

        {/* Everything else the About page carries, as glass cards. */}
        <div style={{ padding: `${isMobile ? 24 : 32}px ${gutter}px 0`, display: 'grid', gridTemplateColumns: isMobile ? '1fr' : '1fr 1fr', gap: 14 }}>
          <CCGlass padding={isMobile ? 18 : 24} style={{ animation: ccRise(5, .8) }}>
            <Heading title="Our mission" />
            <div style={{ display: 'flex', flexDirection: 'column', gap: 14, marginTop: 14 }}>
              <Paragraph>Tornadoes remain one of the most difficult weather phenomena to predict with precision. Despite advances in radar technology and numerical weather modeling, the gap between "favorable conditions" and an official warning can still be 10–15 minutes — time that matters enormously for people in a storm's path.</Paragraph>
              <Paragraph>CALM was built to close that gap. By combining live Doppler radar analysis with real-time atmospheric data and established severe-weather formulas, CALM aims to surface meaningful tornado signals earlier.</Paragraph>
              <Paragraph>Every risk estimate CALM generates is automatically validated against official Storm Prediction Center tornado reports. That validation is published on the Stats page — false alarms included — and is what governs whether a change to the method is worth making. CALM does not hide its misses.</Paragraph>
            </div>
          </CCGlass>

          <CCGlass padding={isMobile ? 18 : 24} style={{ animation: ccRise(6, .8), display: 'flex', flexDirection: 'column', gap: 14 }}>
            <Heading title="Before you rely on CALM" />
            <div style={{ padding: '14px 16px', borderRadius: 12, background: 'rgba(234,179,8,.08)', border: '1px solid rgba(234,179,8,.35)', fontSize: 13, lineHeight: 1.55, color: '#fde68a' }}>
              <b>⚠ Important:</b> CALM is an experimental research tool — <b>not an official warning service</b>. Never rely solely on CALM for life-safety decisions. Always follow NWS tornado warnings, NOAA Weather Radio, and local emergency management guidance.
            </div>
            <Paragraph>CALM only generates push notifications for High and Extreme risk estimates. Lower-risk signals remain visible in the map but do not generate push notifications.</Paragraph>
            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginTop: 'auto' }}>
              <CCButton variant="primary" onClick={() => setScreen('map')}>Open the Live Map →</CCButton>
              <CCButton variant="tinted" onClick={() => setScreen('terms')}>Terms of Use</CCButton>
            </div>
          </CCGlass>

          <CCGlass padding={isMobile ? 18 : 24} style={{ gridColumn: '1 / -1', animation: ccRise(7, .8) }}>
            <Heading title="What you see on the map" sub="A key to every symbol CALM draws on the live map — what it means, and which ones come from CALM versus the National Weather Service." />
            <div style={{ display: 'grid', gridTemplateColumns: isMobile ? '1fr' : '1fr 1fr', gap: 10, marginTop: 14 }}>
              {mapSymbols.map(s => (
                <CCTile key={s.name} padding="14px 16px" style={{ border: `1px solid ${CC.divider}`, display: 'flex', gap: 14, alignItems: 'flex-start' }}>
                  <div style={{ flexShrink: 0, lineHeight: 0, background: CC.map, borderRadius: 10, border: `1px solid ${CC.divider}` }}>{s.swatch}</div>
                  <div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 6 }}>
                      <span style={{ fontSize: 14, fontWeight: 600, color: CC.fg }}>{s.name}</span>
                      {s.calm && <CCOutlineChip color={CC.accentFg} border={ccAlpha(CC.accent, .5)} size={9} weight={700} style={{ letterSpacing: '.06em', padding: '2px 7px', borderRadius: 999 }}>CALM</CCOutlineChip>}
                    </div>
                    <div style={{ fontSize: 13, color: CC.text2, lineHeight: 1.55 }}>{s.body}</div>
                    {s.note && (
                      <div style={{ fontSize: 12, color: CC.muted, lineHeight: 1.5, marginTop: 8, paddingLeft: 10, borderLeft: `2px solid ${CC.border2}` }}>{s.note}</div>
                    )}
                  </div>
                </CCTile>
              ))}
            </div>
          </CCGlass>

          <CCGlass padding={isMobile ? 18 : 24} style={{ gridColumn: '1 / -1', animation: ccRise(8, .8) }}>
            <Heading title="Frequently asked questions" sub="Common questions about how CALM works, what to do with its alerts, and its limitations." />
            <div style={{ display: 'flex', flexDirection: 'column', marginTop: 14 }}>
              {faqs.map((faq, i) => (
                <div key={i} style={{ borderTop: `1px solid ${CC.divider}`, borderBottom: i === faqs.length - 1 ? `1px solid ${CC.divider}` : 'none' }}>
                  <div onClick={() => setOpenFaq(openFaq === i ? null : i)}
                    style={{ padding: '14px 4px', display: 'flex', justifyContent: 'space-between', alignItems: 'center', cursor: 'pointer', gap: 12 }}>
                    <div style={{ fontSize: 14, fontWeight: 600, color: openFaq === i ? CC.accentFg : CC.fg, lineHeight: 1.4 }}>{faq.q}</div>
                    <CCMono size={16} color={CC.muted} style={{ flexShrink: 0, display: 'inline-block', transform: openFaq === i ? 'rotate(45deg)' : 'none', transition: 'transform .15s' }}>+</CCMono>
                  </div>
                  {openFaq === i && (
                    <div style={{ padding: '0 4px 16px', fontSize: 13, color: CC.text2, lineHeight: 1.65, animation: 'fade .3s ease-out both' }}>{faq.a}</div>
                  )}
                </div>
              ))}
            </div>
          </CCGlass>
        </div>

        {/* Footer */}
        <div style={{ padding: `${isMobile ? 24 : 32}px ${gutter}px 0`, display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap', animation: ccRise(9, .8) }}>
          <CCMono size={12} color={CC.muted}>calmweather.io · experimental research tool</CCMono>
          <CCButton variant="tinted" onClick={() => setScreen('terms')}>Terms of Use ›</CCButton>
        </div>
      </div>

      {/* Ingredient detail modal */}
      {ingredientModal && (
        <div onClick={() => setIngredientModal(null)} style={{ position: 'fixed', inset: 0, background: 'rgba(0,0,0,.6)', backdropFilter: 'blur(4px)', WebkitBackdropFilter: 'blur(4px)', zIndex: 900, display: 'flex', alignItems: 'center', justifyContent: 'center', padding: isMobile ? 16 : 24, animation: 'fade .2s ease-out both' }}>
          <CCGlass strong radius={18} padding={isMobile ? 22 : '30px 34px'} onClick={e => e.stopPropagation()} style={{ width: '100%', maxWidth: 560, maxHeight: '85vh', overflow: 'auto', fontFamily: tk.typeface, boxShadow: CC.shadowChrome, animation: 'rise .35s ease-out both' }}>
            <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', marginBottom: 18 }}>
              <div>
                <div style={{ fontSize: 28 }}>{ingredientModal.emoji}</div>
                <div style={{ fontSize: 22, fontWeight: 700, color: CC.fg, marginTop: 6 }}>{ingredientModal.k}</div>
                <CCMono size={12} color={CC.muted}>{ingredientModal.unit} · {ingredientModal.name}</CCMono>
              </div>
              <CCIconButton onClick={() => setIngredientModal(null)} title="Close"><span style={{ color: CC.text2, fontSize: 14, lineHeight: 1 }}>✕</span></CCIconButton>
            </div>
            <div style={{ fontSize: 15, fontWeight: 600, color: CC.fg, lineHeight: 1.5, marginBottom: 12 }}>{ingredientModal.simple}</div>
            <div style={{ fontSize: 13.5, color: CC.text2, lineHeight: 1.65, marginBottom: 22 }}>{ingredientModal.detail}</div>
            <CCEyebrow size={11} spacing=".12em" style={{ marginBottom: 10 }}>Threshold guide</CCEyebrow>
            <div style={{ display: 'flex', gap: 3, height: 4, marginBottom: 12 }}>
              {ingredientModal.levels.map(lv => <span key={lv.l} style={{ flex: 1, background: lv.c, borderRadius: 2 }} />)}
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {ingredientModal.ranges.map((r, i) => (
                <CCTile key={r.l} padding="12px 14px" style={{ display: 'grid', gridTemplateColumns: isMobile ? '1fr' : '120px 1fr', gap: isMobile ? 4 : 12, borderLeft: `3px solid ${(ingredientModal.levels[i] || {}).c || CC.accent}` }}>
                  <div>
                    <div style={{ fontSize: 12, fontWeight: 700, color: CC.fg }}>{r.l}</div>
                    <CCMono size={11} color={CC.muted} style={{ display: 'block', marginTop: 2 }}>{r.v}</CCMono>
                  </div>
                  <div style={{ fontSize: 12.5, color: CC.text2, lineHeight: 1.5 }}>{r.desc}</div>
                </CCTile>
              ))}
            </div>
          </CCGlass>
        </div>
      )}
    </div>
  );
}
Object.assign(window, { AboutScreen, ArchNode });
