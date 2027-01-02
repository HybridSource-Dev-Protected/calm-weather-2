// TermsScreen.js — Terms of Use (Command Center restyle, artboard "08 Terms")
//
// Single ~640px column: eyebrow, 34px title, amber life-safety box, then the
// numbered sections separated by 1px #1e2a3a rules. Every section and every
// word of the legal copy is unchanged — only the shell around it is new.

function TermsScreen({ T, tk, setScreen }) {
  const isMobile = useIsMobile();

  // One numbered section: rule on top, 14px/600 heading, 13px/1.55 body.
  const Section = ({ title, last, children }) => (
    <section style={{
      padding: '14px 0',
      borderTop: `1px solid ${CC.divider}`,
      borderBottom: last ? `1px solid ${CC.divider}` : 'none',
    }}>
      <div style={{ fontSize: 14, fontWeight: 600, color: CC.fg }}>{title}</div>
      <div style={{ fontSize: 13, lineHeight: 1.55, color: CC.text2, marginTop: 6 }}>{children}</div>
    </section>
  );
  const P = ({ children, top = 0 }) => (
    <p style={{ margin: `${top}px 0 0`, fontSize: 13, lineHeight: 1.55, color: CC.text2 }}>{children}</p>
  );
  const Li = ({ children }) => (
    <div style={{ display: 'flex', gap: 10, marginBottom: 6 }}>
      <span style={{ color: CC.muted, flexShrink: 0 }}>•</span>
      <span>{children}</span>
    </div>
  );
  const Strong = ({ children }) => <strong style={{ color: CC.fg }}>{children}</strong>;
  const A = ({ href, children }) => (
    <a href={href} target="_blank" rel="noopener noreferrer" style={{ color: CC.accentFg, textDecoration: 'underline' }}>{children}</a>
  );

  return (
    <div style={{ position: 'absolute', inset: 0, overflowY: 'auto', background: CC.bg, fontFamily: tk.typeface, color: CC.fg }}>
      <CCBackdrop glows={[{ x: '50%', y: '0%', w: '55%', h: '35%', color: 'rgba(234,179,8,.10)' }]} />

      <div style={{
        position: 'relative', maxWidth: 640, margin: '0 auto',
        padding: isMobile ? '76px 20px 100px' : '100px 24px 56px',
        animation: 'rise .7s ease-out both',
      }}>
        <CCEyebrow size={11} spacing=".16em">08 · #terms</CCEyebrow>
        <div style={{ fontSize: isMobile ? 28 : 34, fontWeight: 700, letterSpacing: '-.02em', marginTop: 10 }}>
          Terms of Use &amp; Disclaimer
        </div>

        {/* Life-safety warning — amber box from the artboard. */}
        <div style={{
          marginTop: 16, padding: '14px 16px', borderRadius: 12,
          background: 'rgba(234,179,8,.08)', border: '1px solid rgba(234,179,8,.35)',
          fontSize: 13, lineHeight: 1.55, color: '#fde68a',
        }}>
          <b>⚠ Life-Safety Warning.</b> CALM is <b>not an official weather warning service</b>. For all tornado and severe
          weather emergencies, rely on the{' '}
          <a href="https://www.weather.gov" target="_blank" rel="noopener noreferrer" style={{ color: '#fde68a', textDecoration: 'underline' }}>National Weather Service</a>,
          NOAA Weather Radio, local emergency management, and Wireless Emergency Alerts (WEA) on your mobile device.
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', marginTop: 18 }}>
          <Section title="1. Nature of the Service">
            <P>CALM (Climate Assessment &amp; Logging Monitor) is an <Strong>experimental, research-grade artificial intelligence system</Strong> designed to assist in the identification of atmospheric conditions that may be associated with tornado formation. CALM is provided for <Strong>informational and educational purposes only</Strong>.</P>
            <P top={10}>CALM predictions are calculated from weather conditions and radar data using a method that is still being refined. These predictions are probabilistic estimates — not forecasts, not warnings, and not guarantees of any weather event occurring or not occurring.</P>
          </Section>

          <Section title="2. No Liability for Damages">
            <P><Strong>CALM, its developers, operators, contributors, and affiliates expressly disclaim all liability</Strong> for any loss, injury, death, property damage, evacuation costs, or any other harm arising from:</P>
            <div style={{ marginTop: 10 }}>
              <Li>Reliance on any CALM prediction, alert, or data display</Li>
              <Li>Failure of CALM to predict a tornado or severe weather event</Li>
              <Li>Inaccurate, delayed, or missing predictions</Li>
              <Li>System downtime, data errors, or technical failures</Li>
              <Li>Any decision made, or not made, based on information from this platform</Li>
            </div>
            <P top={10}>You use CALM entirely <Strong>at your own risk</Strong>. CALM is not a substitute for professional meteorological services or official government weather warnings.</P>
          </Section>

          <Section title="3. Not a Substitute for Official NWS Warnings">
            <P>The National Weather Service (NWS) is the sole official authority for issuing tornado warnings, watches, and advisories in the United States. CALM does not have the authority, capability, or intent to replace NWS products.</P>
            <P top={10}><Strong>Always follow official NWS tornado warnings.</Strong> If a tornado warning is issued for your area, take immediate shelter regardless of what CALM displays. Conversely, the absence of a CALM alert does not mean conditions are safe.</P>
            <P top={10}>Official NWS resources:</P>
            <div style={{ marginTop: 8 }}>
              <Li><A href="https://www.weather.gov">weather.gov</A></Li>
              <Li>NOAA Weather Radio All Hazards</Li>
              <Li>Wireless Emergency Alerts (WEA) on your mobile device</Li>
              <Li>Local TV and radio broadcasters</Li>
            </div>
          </Section>

          <Section title="4. Prediction Accuracy &amp; Limitations">
            <P>CALM's risk estimates have the following known limitations:</P>
            <div style={{ marginTop: 10 }}>
              <Li><Strong>False positives</Strong> — CALM may indicate elevated risk in areas where no tornado develops.</Li>
              <Li><Strong>False negatives</Strong> — CALM may fail to detect conditions that result in a tornado.</Li>
              <Li><Strong>Geographic coverage</Strong> — Model accuracy varies by region and is optimized for CONUS (continental United States).</Li>
              <Li><Strong>Data latency</Strong> — Predictions depend on third-party data feeds (HRRR, NWS, RainViewer) that may be delayed or unavailable.</Li>
              <Li><Strong>Experimental status</Strong> — The scoring method is still being refined and its performance characteristics will change over time.</Li>
            </div>
          </Section>

          <Section title="5. No Warranty">
            <P>CALM is provided <Strong>"as is" and "as available"</Strong> without warranty of any kind, express or implied, including but not limited to warranties of merchantability, fitness for a particular purpose, accuracy, reliability, or non-infringement. We do not warrant that the service will be uninterrupted, error-free, or free of harmful components.</P>
          </Section>

          <Section title="6. Limitation of Liability">
            <P>To the fullest extent permitted by applicable law, in no event shall CALM or its developers be liable for any indirect, incidental, special, consequential, or punitive damages, including but not limited to loss of life, personal injury, property damage, loss of data, or loss of revenue, even if CALM has been advised of the possibility of such damages.</P>
          </Section>

          <Section title="7. User Responsibility">
            <P>By using CALM, you agree to:</P>
            <div style={{ marginTop: 10 }}>
              <Li>Use CALM as a supplemental tool only, never as a primary or sole source of severe weather information</Li>
              <Li>Always maintain awareness of official NWS warnings and local emergency guidance</Li>
              <Li>Have an established shelter plan that does not depend on any digital tool</Li>
              <Li>Not redistribute or present CALM predictions as official forecasts</Li>
            </div>
          </Section>

          <Section title="8. Changes to These Terms">
            <P>We reserve the right to update these terms at any time. Continued use of CALM following any update constitutes acceptance of the revised terms. The date at the top of this page reflects when these terms were last updated.</P>
          </Section>

          <Section title="9. Contact" last>
            <P>Questions about these terms or CALM's methodology can be directed to the CALM development team at <a href="https://calmweather.io" style={{ color: CC.accentFg, textDecoration: 'underline' }}>calmweather.io</a>.</P>
          </Section>
        </div>

        {/* Closing reminder — kept from the old page, restyled to the amber box. */}
        <div style={{
          marginTop: 18, padding: '14px 16px', borderRadius: 12, textAlign: 'center',
          background: 'rgba(234,179,8,.08)', border: '1px solid rgba(234,179,8,.35)',
          fontSize: 13, lineHeight: 1.55, color: '#fde68a',
        }}>
          <div style={{ fontWeight: 700, marginBottom: 4 }}>Remember</div>
          If a tornado warning is issued for your area — <b>take shelter immediately</b>. Do not wait for CALM or any other app to confirm it.
        </div>

        {/* Footer: mono "Last updated" + tinted back button. */}
        <div style={{
          marginTop: 24, display: 'flex', alignItems: 'center', gap: 12,
          justifyContent: isMobile ? 'center' : 'space-between',
          flexWrap: 'wrap', textAlign: 'center',
        }}>
          <CCMono size={12} color={CC.muted}>Last updated: April 9, 2026</CCMono>
          <CCButton variant="tinted" onClick={() => setScreen('about')}>‹ About CALM</CCButton>
        </div>
      </div>
    </div>
  );
}
Object.assign(window, { TermsScreen });
