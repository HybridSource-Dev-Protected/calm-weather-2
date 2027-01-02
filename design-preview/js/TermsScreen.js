// TermsScreen.js — Terms of Use screen

function TermsScreen({ T, tk, setScreen }) {
  const accent = T.accent;
  const Section = ({ title, children }) => (
    <section style={{ marginBottom: 32 }}>
      <h2 style={{ fontSize: 14, fontWeight: 700, color: T.fg, marginBottom: 12, paddingBottom: 10, borderBottom: `1px solid ${T.divider}` }}>{title}</h2>
      <div style={{ fontSize: 13, color: T.mutedStrong, lineHeight: 1.7 }}>{children}</div>
    </section>
  );
  const Li = ({ children }) => (
    <div style={{ display: 'flex', gap: 10, marginBottom: 6 }}>
      <span style={{ color: T.muted, flexShrink: 0 }}>•</span>
      <span>{children}</span>
    </div>
  );
  return (
    <div style={{ position: 'absolute', inset: 0, overflowY: 'auto', background: T.bg, fontFamily: tk.typeface, color: T.fg }}>
      <div style={{ maxWidth: 760, margin: '0 auto', padding: '80px 24px 60px' }}>

        <div style={{ display: 'flex', alignItems: 'center', gap: 14, marginBottom: 6 }}>
          <div style={{ width: 42, height: 42, borderRadius: '50%', background: 'rgba(234,179,8,0.15)', display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0, fontSize: 20 }}>⚠</div>
          <h1 style={{ fontSize: 26, fontWeight: 800, letterSpacing: -0.5, color: T.fg }}>Terms of Use &amp; Disclaimer</h1>
        </div>
        <div style={{ fontSize: 12, color: T.muted, marginBottom: 36, marginLeft: 56 }}>Last updated: April 9, 2026</div>

        <div style={{ background: 'rgba(220,38,38,0.1)', border: '1px solid rgba(220,38,38,0.3)', borderRadius: 12, padding: '16px 20px', display: 'flex', gap: 14, marginBottom: 36 }}>
          <span style={{ fontSize: 18, flexShrink: 0, marginTop: 1 }}>🛡</span>
          <div style={{ fontSize: 13, lineHeight: 1.6, color: T.mutedStrong }}>
            <div style={{ fontWeight: 700, color: '#f87171', marginBottom: 4 }}>Life-Safety Warning</div>
            CALM is <strong style={{ color: T.fg }}>not an official weather warning service</strong>. For all tornado and severe weather emergencies, rely on the{' '}
            <a href="https://www.weather.gov" target="_blank" rel="noopener noreferrer" style={{ color: accent, textDecoration: 'underline' }}>National Weather Service</a>,
            NOAA Weather Radio, local emergency management, and Wireless Emergency Alerts (WEA) on your mobile device.
          </div>
        </div>

        <Section title="1. Nature of the Service">
          <p>CALM (Climate Assessment &amp; Logging Monitor) is an <strong style={{ color: T.fg }}>experimental, research-grade artificial intelligence system</strong> designed to assist in the identification of atmospheric conditions that may be associated with tornado formation. CALM is provided for <strong style={{ color: T.fg }}>informational and educational purposes only</strong>.</p>
          <p style={{ marginTop: 10 }}>CALM predictions are calculated from weather conditions and radar data using a method that is still being refined. These predictions are probabilistic estimates — not forecasts, not warnings, and not guarantees of any weather event occurring or not occurring.</p>
        </Section>

        <Section title="2. No Liability for Damages">
          <p><strong style={{ color: T.fg }}>CALM, its developers, operators, contributors, and affiliates expressly disclaim all liability</strong> for any loss, injury, death, property damage, evacuation costs, or any other harm arising from:</p>
          <div style={{ marginTop: 10 }}>
            <Li>Reliance on any CALM prediction, alert, or data display</Li>
            <Li>Failure of CALM to predict a tornado or severe weather event</Li>
            <Li>Inaccurate, delayed, or missing predictions</Li>
            <Li>System downtime, data errors, or technical failures</Li>
            <Li>Any decision made, or not made, based on information from this platform</Li>
          </div>
          <p style={{ marginTop: 10 }}>You use CALM entirely <strong style={{ color: T.fg }}>at your own risk</strong>. CALM is not a substitute for professional meteorological services or official government weather warnings.</p>
        </Section>

        <Section title="3. Not a Substitute for Official NWS Warnings">
          <p>The National Weather Service (NWS) is the sole official authority for issuing tornado warnings, watches, and advisories in the United States. CALM does not have the authority, capability, or intent to replace NWS products.</p>
          <p style={{ marginTop: 10 }}><strong style={{ color: T.fg }}>Always follow official NWS tornado warnings.</strong> If a tornado warning is issued for your area, take immediate shelter regardless of what CALM displays. Conversely, the absence of a CALM alert does not mean conditions are safe.</p>
          <p style={{ marginTop: 10 }}>Official NWS resources:</p>
          <div style={{ marginTop: 8 }}>
            <Li><a href="https://www.weather.gov" target="_blank" rel="noopener noreferrer" style={{ color: accent, textDecoration: 'underline' }}>weather.gov</a></Li>
            <Li>NOAA Weather Radio All Hazards</Li>
            <Li>Wireless Emergency Alerts (WEA) on your mobile device</Li>
            <Li>Local TV and radio broadcasters</Li>
          </div>
        </Section>

        <Section title="4. Prediction Accuracy &amp; Limitations">
          <p>CALM's risk estimates have the following known limitations:</p>
          <div style={{ marginTop: 10 }}>
            <Li><strong style={{ color: T.fg }}>False positives</strong> — CALM may indicate elevated risk in areas where no tornado develops.</Li>
            <Li><strong style={{ color: T.fg }}>False negatives</strong> — CALM may fail to detect conditions that result in a tornado.</Li>
            <Li><strong style={{ color: T.fg }}>Geographic coverage</strong> — Model accuracy varies by region and is optimized for CONUS (continental United States).</Li>
            <Li><strong style={{ color: T.fg }}>Data latency</strong> — Predictions depend on third-party data feeds (HRRR, NWS, RainViewer) that may be delayed or unavailable.</Li>
            <Li><strong style={{ color: T.fg }}>Experimental status</strong> — The scoring method is still being refined and its performance characteristics will change over time.</Li>
          </div>
        </Section>

        <Section title="5. No Warranty">
          <p>CALM is provided <strong style={{ color: T.fg }}>"as is" and "as available"</strong> without warranty of any kind, express or implied, including but not limited to warranties of merchantability, fitness for a particular purpose, accuracy, reliability, or non-infringement. We do not warrant that the service will be uninterrupted, error-free, or free of harmful components.</p>
        </Section>

        <Section title="6. Limitation of Liability">
          <p>To the fullest extent permitted by applicable law, in no event shall CALM or its developers be liable for any indirect, incidental, special, consequential, or punitive damages, including but not limited to loss of life, personal injury, property damage, loss of data, or loss of revenue, even if CALM has been advised of the possibility of such damages.</p>
        </Section>

        <Section title="7. User Responsibility">
          <p>By using CALM, you agree to:</p>
          <div style={{ marginTop: 10 }}>
            <Li>Use CALM as a supplemental tool only, never as a primary or sole source of severe weather information</Li>
            <Li>Always maintain awareness of official NWS warnings and local emergency guidance</Li>
            <Li>Have an established shelter plan that does not depend on any digital tool</Li>
            <Li>Not redistribute or present CALM predictions as official forecasts</Li>
          </div>
        </Section>

        <Section title="8. Changes to These Terms">
          <p>We reserve the right to update these terms at any time. Continued use of CALM following any update constitutes acceptance of the revised terms. The date at the top of this page reflects when these terms were last updated.</p>
        </Section>

        <Section title="9. Contact">
          <p>Questions about these terms or CALM's methodology can be directed to the CALM development team at <a href="https://calmweather.io" style={{ color: accent, textDecoration: 'underline' }}>calmweather.io</a>.</p>
        </Section>

        <div style={{ background: 'rgba(234,179,8,0.1)', border: '1px solid rgba(234,179,8,0.3)', borderRadius: 12, padding: '16px 20px', textAlign: 'center', marginBottom: 32 }}>
          <div style={{ fontWeight: 700, color: '#fbbf24', marginBottom: 4 }}>Remember</div>
          <div style={{ fontSize: 13, color: T.mutedStrong, lineHeight: 1.6 }}>If a tornado warning is issued for your area — <strong style={{ color: T.fg }}>take shelter immediately</strong>. Do not wait for CALM or any other app to confirm it.</div>
        </div>

        <div style={{ display: 'flex', justifyContent: 'center' }}>
          <div onClick={() => setScreen('about')} style={{ padding: '11px 22px', border: `1px solid ${T.divider}`, borderRadius: 10, fontSize: 13, fontWeight: 600, cursor: 'pointer', color: T.muted }}>‹ Back to About</div>
        </div>
      </div>
    </div>
  );
}
Object.assign(window, { TermsScreen });
