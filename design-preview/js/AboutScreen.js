// AboutScreen.js — ArchNode + AboutScreen components

function ArchNode({ T, title, sub, tag, accent, arrow, center }) {
  return (
    <div style={{ position: 'relative' }}>
      {arrow && <div style={{ position: 'absolute', left: -14, top: '50%', transform: 'translateY(-50%)', fontSize: 14, color: T.muted }}>→</div>}
      <div style={{ background: T.soft, border: `1px solid ${T.divider}`, borderLeft: `3px solid ${accent}`, borderRadius: 10, padding: '12px 14px' }}>
        <div style={{ fontSize: 13, fontWeight: 700, color: T.fg, marginBottom: 2 }}>{title}</div>
        <div style={{ fontSize: 11, color: T.muted, marginBottom: 6 }}>{sub}</div>
        <div style={{ fontSize: 10, fontWeight: 600, color: accent, letterSpacing: 0.4 }}>{tag}</div>
      </div>
    </div>
  );
}

function AboutScreen({ T, tk, setScreen }) {
  const isMobile = useIsMobile();
  const accent = T.accent;
  const [openTier, setOpenTier] = React.useState(0);
  const [openFaq, setOpenFaq] = React.useState(null);
  const [ingredientModal, setIngredientModal] = React.useState(null);

  const riskTiers = [
    { k: 'VERY LOW', fg: '#2e6b4a', bg: '#dfeee4', action: 'Normal vigilance. Atmospheric conditions are not favorable for tornado development at this time.' },
    { k: 'LOW',      fg: '#8a6b1c', bg: '#f3ead0', action: 'Watch-level signal. Monitor developing storms and stay weather-aware.' },
    { k: 'MODERATE', fg: '#c47c2b', bg: '#f5dcbd', action: 'Favorable environment. Know your shelter location. Be ready to act quickly.' },
    { k: 'HIGH',     fg: '#c4463b', bg: '#f3d9d3', action: 'Tornado formation likely. Move to your shelter now if storms are in the area.' },
    { k: 'EXTREME',  fg: '#7b2b23', bg: '#e8c1bb', action: 'CALM identifies very high tornado risk based on radar and atmospheric conditions. Seek your shelter location and monitor official NWS warnings immediately.' },
  ];

  const howItWorks = [
    { icon: '📡', title: 'Radar analysis', body: 'CALM continuously monitors live NEXRAD Doppler radar data across the continental U.S., looking for rotation signatures and storm structure associated with tornadic supercells.' },
    { icon: '🌩️', title: 'Atmospheric assessment', body: 'Alongside radar, CALM analyzes real-time upper-air data — instability, wind shear, low-level rotation potential, and composite severe weather indices — to understand whether the environment can support tornado development.' },
    { icon: '🧮', title: 'Risk scoring', body: 'CALM combines storm energy, wind shear, low-level spin, measured radar rotation and an AI that reads radar images into a single tornado risk estimate, then checks those estimates against official Storm Prediction Center tornado reports.' },
    { icon: '✅', title: 'Quality filtering', body: 'Before any alert reaches you, CALM applies meteorological quality filters that cross-check each signal against the atmospheric environment. Signals that lack supporting evidence are suppressed to reduce false alarms.' },
    { icon: '🔔', title: 'Urgency-based alerting', body: 'CALM only generates push notifications for High and Extreme risk estimates. Lower-risk signals remain visible in the map but do not generate push notifications.' },
    { icon: '📊', title: 'Continuous validation', body: 'Every CALM risk estimate is automatically compared against official SPC storm reports the following day. This measures how the live model actually performs — including its false alarms — and publishes transparent, auditable metrics on the Stats page.' },
  ];

  const weatherCards = [
    {
      k: 'CAPE', unit: 'J/kg', name: 'Convective Available Potential Energy',
      levels: [{ l: 'Marginal', c: '#b5912a' }, { l: 'Moderate', c: '#c47c2b' }, { l: 'Large', c: '#c4463b' }, { l: 'Extreme', c: '#7b2b23' }],
      emoji: '🔥',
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

  const Section = ({ title, sub, children, style: s = {} }) => (
    <div style={{ marginBottom: 52, ...s }}>
      <div style={{ fontSize: 22, fontWeight: 600, letterSpacing: -0.4, color: T.fg, marginBottom: 4 }}>{title}</div>
      {sub && <div style={{ fontSize: 14, color: T.mutedStrong, marginBottom: 20, lineHeight: 1.6, maxWidth: 720 }}>{sub}</div>}
      {children}
    </div>
  );

  return (
    <div style={{ position: 'absolute', inset: 0, background: T.bg, overflow: 'auto', fontFamily: tk.typeface, color: T.fg, paddingTop: isMobile ? 68 : 90 }}>
      {/* Hero */}
      <div style={{ maxWidth: 820, margin: '0 auto', padding: isMobile ? '24px 16px 20px' : '40px 32px 24px', textAlign: 'center' }}>
        {/* Circle background matches the logo artwork's own navy (#0e3262) so the
            source image's opaque square edge is invisible inside the circle. */}
        <div style={{ width: 64, height: 64, margin: '0 auto 20px', borderRadius: '50%', background: '#0e3262', border: '2px solid rgba(255,255,255,0.12)', display: 'flex', alignItems: 'center', justifyContent: 'center', overflow: 'hidden', boxShadow: '0 4px 24px rgba(0,0,0,0.4)' }}>
          <img src="/preview/logo" alt="CALM" style={{ width: 58, height: 58, objectFit: 'contain', display: 'block' }} />
        </div>
        <div style={{ fontSize: isMobile ? 32 : 48, fontWeight: 500, letterSpacing: -1.4, lineHeight: 1.05, marginBottom: 14 }}>
          About <span style={{ color: accent }}>CALM</span>
        </div>
        <div style={{ fontSize: isMobile ? 15 : 18, color: T.mutedStrong, lineHeight: 1.65, maxWidth: 600, margin: '0 auto 24px' }}>
          An independent platform for tornado risk assessment — built to give you earlier awareness, not to replace official warnings.
        </div>
        <div style={{ display: 'flex', gap: 8, justifyContent: 'center', flexWrap: 'wrap', marginBottom: 8 }}>
          {['Radar Analysis', 'Atmospheric Modeling', 'Storm Ingredients', 'Real-time Alerts', 'Daily Validation'].map(t => (
            <span key={t} style={{ fontSize: 11, fontWeight: 600, letterSpacing: 0.4, padding: '5px 12px', borderRadius: 999, border: `1px solid ${T.divider}`, background: T.card, color: T.mutedStrong }}>{t}</span>
          ))}
        </div>
      </div>

      <div style={{ maxWidth: 1080, margin: '0 auto', padding: isMobile ? '16px 16px 80px' : '40px 32px 60px' }}>

        <Section title="Our mission">
          <div style={{ background: T.card, border: `1px solid ${T.divider}`, borderRadius: 14, padding: '28px 32px', fontSize: 15, lineHeight: 1.75, color: T.mutedStrong, display: 'flex', flexDirection: 'column', gap: 16 }}>
            <p style={{ margin: 0 }}>Tornadoes remain one of the most difficult weather phenomena to predict with precision. Despite advances in radar technology and numerical weather modeling, the gap between "favorable conditions" and an official warning can still be 10–15 minutes — time that matters enormously for people in a storm's path.</p>
            <p style={{ margin: 0 }}>CALM was built to close that gap. By combining live Doppler radar analysis with real-time atmospheric data and established severe-weather formulas, CALM aims to surface meaningful tornado signals earlier.</p>
            <p style={{ margin: 0 }}>Every risk estimate CALM generates is automatically validated against official Storm Prediction Center tornado reports. That validation is published on the Stats page — false alarms included — and is what governs whether a change to the method is worth making. CALM does not hide its misses.</p>
          </div>
        </Section>

        <Section title="How CALM works" sub="Six steps from raw data to your alert — every 5 minutes, around the clock.">
          <div style={{ display: 'grid', gridTemplateColumns: isMobile ? '1fr' : '1fr 1fr', gap: 12 }}>
            {howItWorks.map((step, i) => (
              <div key={i} style={{ background: T.card, border: `1px solid ${T.divider}`, borderRadius: 12, padding: '20px 22px', display: 'flex', gap: 16, alignItems: 'flex-start' }}>
                <div style={{ fontSize: 24, lineHeight: 1, flexShrink: 0, marginTop: 2 }}>{step.icon}</div>
                <div>
                  <div style={{ fontSize: 14, fontWeight: 700, color: T.fg, marginBottom: 6 }}>{step.title}</div>
                  <div style={{ fontSize: 13, color: T.mutedStrong, lineHeight: 1.6 }}>{step.body}</div>
                </div>
              </div>
            ))}
          </div>
        </Section>

        <Section title="Understanding risk levels" sub="Every CALM risk estimate is assigned one of five risk tiers. Click a tier to learn what it means for you.">
          <div style={{ background: T.card, border: `1px solid ${T.divider}`, borderRadius: 14, padding: 20 }}>
            <div style={{ display: 'grid', gridTemplateColumns: isMobile ? 'repeat(3, 1fr)' : 'repeat(5, 1fr)', gap: 8, marginBottom: 16 }}>
              {riskTiers.map((r, i) => (
                <div key={r.k} onClick={() => setOpenTier(i)}
                  style={{ padding: '18px 12px', borderRadius: 10, cursor: 'pointer', background: r.bg, color: r.fg, outline: openTier === i ? `2px solid ${r.fg}` : 'none', outlineOffset: openTier === i ? 1 : 0, transition: 'all 0.12s', textAlign: 'center' }}>
                  <div style={{ fontSize: 12, fontWeight: 700, letterSpacing: 0.8 }}>{r.k}</div>
                </div>
              ))}
            </div>
            <div style={{ padding: '16px 20px', borderRadius: 10, background: T.soft, fontSize: 13.5, color: T.mutedStrong, lineHeight: 1.6 }}>
              <b style={{ color: riskTiers[openTier].fg, marginRight: 6 }}>{riskTiers[openTier].k}</b>{riskTiers[openTier].action}
            </div>
          </div>
        </Section>

        <Section title="What you see on the map" sub="A key to every symbol CALM draws on the live map — what it means, and which ones come from CALM versus the National Weather Service.">
          <div style={{ display: 'grid', gridTemplateColumns: isMobile ? '1fr' : '1fr 1fr', gap: 12 }}>
            {mapSymbols.map(s => (
              <div key={s.name} style={{ background: T.card, border: `1px solid ${T.divider}`, borderRadius: 12, padding: '18px 20px', display: 'flex', gap: 16, alignItems: 'flex-start' }}>
                <div style={{ flexShrink: 0, marginTop: 2, lineHeight: 0 }}>{s.swatch}</div>
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 6 }}>
                    <span style={{ fontSize: 14, fontWeight: 700, color: T.fg }}>{s.name}</span>
                    {s.calm && (
                      <span style={{ fontSize: 9, fontWeight: 700, letterSpacing: 0.6, padding: '2px 7px', borderRadius: 999, color: accent, border: `1px solid ${accent}55`, background: `${accent}12` }}>CALM</span>
                    )}
                  </div>
                  <div style={{ fontSize: 13, color: T.mutedStrong, lineHeight: 1.6 }}>{s.body}</div>
                  {s.note && (
                    <div style={{ fontSize: 12, color: T.muted, lineHeight: 1.55, marginTop: 8, paddingLeft: 10, borderLeft: `2px solid ${T.divider}` }}>{s.note}</div>
                  )}
                </div>
              </div>
            ))}
          </div>
        </Section>

        <Section title="Weather ingredients explained" sub="CALM analyzes these six atmospheric parameters to understand whether the environment supports tornado development. Tap any card for a detailed explanation.">
          <div style={{ display: 'grid', gridTemplateColumns: isMobile ? '1fr 1fr' : 'repeat(3, 1fr)', gap: 12 }}>
            {weatherCards.map(w => (
              <div key={w.k} onClick={() => setIngredientModal(w)}
                style={{ background: T.card, border: `1px solid ${T.divider}`, borderRadius: 12, padding: '18px 20px', display: 'flex', flexDirection: 'column', gap: 10, cursor: 'pointer', transition: 'border-color 0.15s' }}
                onMouseEnter={e => e.currentTarget.style.borderColor = accent}
                onMouseLeave={e => e.currentTarget.style.borderColor = T.divider}>
                <div>
                  <div style={{ fontSize: 15, fontWeight: 700, color: T.fg }}>{w.emoji} {w.k}</div>
                  <div style={{ fontSize: 10, color: T.muted, fontFamily: '"IBM Plex Mono", ui-monospace, monospace', letterSpacing: 0.4 }}>{w.unit}</div>
                </div>
                <div style={{ fontSize: 13, color: T.mutedStrong, lineHeight: 1.45 }}>{w.simple}</div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                  {w.levels.map(lv => (
                    <span key={lv.l} style={{ fontSize: 10, fontWeight: 600, padding: '3px 8px', borderRadius: 999, color: lv.c, border: `1px solid ${lv.c}55`, background: `${lv.c}10` }}>{lv.l}</span>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </Section>

        <Section title="Frequently asked questions" sub="Common questions about how CALM works, what to do with its alerts, and its limitations.">
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {faqs.map((faq, i) => (
              <div key={i} style={{ background: T.card, border: `1px solid ${openFaq === i ? accent : T.divider}`, borderRadius: 12, overflow: 'hidden', transition: 'border-color 0.15s' }}>
                <div onClick={() => setOpenFaq(openFaq === i ? null : i)}
                  style={{ padding: '16px 20px', display: 'flex', justifyContent: 'space-between', alignItems: 'center', cursor: 'pointer', gap: 12 }}>
                  <div style={{ fontSize: 14, fontWeight: 600, color: T.fg, lineHeight: 1.4 }}>{faq.q}</div>
                  <div style={{ color: T.muted, fontSize: 18, flexShrink: 0, transform: openFaq === i ? 'rotate(45deg)' : 'none', transition: 'transform 0.15s' }}>+</div>
                </div>
                {openFaq === i && (
                  <div style={{ padding: '0 20px 18px', fontSize: 13.5, color: T.mutedStrong, lineHeight: 1.7, borderTop: `1px solid ${T.dividerSoft}`, paddingTop: 14 }}>
                    {faq.a}
                  </div>
                )}
              </div>
            ))}
          </div>
        </Section>

        {/* Ingredient detail modal */}
        {ingredientModal && (
          <div onClick={() => setIngredientModal(null)} style={{ position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.55)', zIndex: 900, display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 24 }}>
            <div onClick={e => e.stopPropagation()} style={{ background: T.bg, border: `1px solid ${T.divider}`, borderRadius: 18, width: '100%', maxWidth: 560, maxHeight: '85vh', overflow: 'auto', padding: '32px 36px', fontFamily: tk.typeface }}>
              <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', marginBottom: 20 }}>
                <div>
                  <div style={{ fontSize: 28 }}>{ingredientModal.emoji}</div>
                  <div style={{ fontSize: 22, fontWeight: 700, color: T.fg, marginTop: 6 }}>{ingredientModal.k}</div>
                  <div style={{ fontSize: 12, color: T.muted, fontFamily: '"IBM Plex Mono", ui-monospace, monospace', letterSpacing: 0.4 }}>{ingredientModal.unit} · {ingredientModal.name}</div>
                </div>
                <div onClick={() => setIngredientModal(null)} style={{ cursor: 'pointer', color: T.muted, fontSize: 22, lineHeight: 1, padding: 4 }}>✕</div>
              </div>
              <div style={{ fontSize: 15, fontWeight: 600, color: T.fg, lineHeight: 1.5, marginBottom: 12 }}>{ingredientModal.simple}</div>
              <div style={{ fontSize: 13.5, color: T.mutedStrong, lineHeight: 1.65, marginBottom: 24 }}>{ingredientModal.detail}</div>
              <div style={{ fontSize: 11, fontWeight: 700, letterSpacing: 0.8, textTransform: 'uppercase', color: T.muted, marginBottom: 12 }}>Threshold guide</div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {ingredientModal.ranges.map(r => (
                  <div key={r.l} style={{ display: 'grid', gridTemplateColumns: '110px 1fr', gap: 12, padding: '12px 16px', borderRadius: 10, background: T.card, border: `1px solid ${T.divider}` }}>
                    <div>
                      <div style={{ fontSize: 12, fontWeight: 700, color: T.fg }}>{r.l}</div>
                      <div style={{ fontSize: 11, color: T.muted, fontFamily: '"IBM Plex Mono", ui-monospace, monospace', marginTop: 2 }}>{r.v}</div>
                    </div>
                    <div style={{ fontSize: 12.5, color: T.mutedStrong, lineHeight: 1.5 }}>{r.desc}</div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}

        {/* CTA */}
        <div style={{ display: 'flex', justifyContent: 'center', gap: 12, marginTop: 48 }}>
          <div onClick={() => setScreen('map')} style={{ padding: '13px 24px', background: accent, color: '#fff', borderRadius: 10, fontSize: 14, fontWeight: 600, cursor: 'pointer' }}>Open the Live Map →</div>
          <div onClick={() => setScreen('terms')} style={{ padding: '13px 22px', border: `1px solid ${T.divider}`, borderRadius: 10, fontSize: 14, fontWeight: 600, cursor: 'pointer', color: T.muted }}>Terms of Use</div>
        </div>

        <div style={{ marginTop: 28, padding: '14px 20px', background: '#f3ead0', border: '1px solid #e4d6a3', borderRadius: 10, fontSize: 12, color: '#6a5a1c', lineHeight: 1.6 }}>
          <b>⚠ Important:</b> CALM is an experimental research tool — <b>not an official warning service</b>. Never rely solely on CALM for life-safety decisions. Always follow NWS tornado warnings, NOAA Weather Radio, and local emergency management guidance.
        </div>
      </div>
    </div>
  );
}
Object.assign(window, { AboutScreen, ArchNode });
