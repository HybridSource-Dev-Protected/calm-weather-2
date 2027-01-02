// narrativeLib.js — Plain-language narrative generator for CALM risk estimates.
// Single source of truth for all user-facing prediction text in the web preview
// and (via the frequency_frame field served from app.py) the iOS app.
//
// Design principles:
//  1. Write for a non-meteorologist. A person at home should immediately
//     understand what is happening and what to do.
//  2. Technical terms are only used when they are immediately explained in plain
//     language in the same phrase. Never drop an acronym naked.
//  3. One clear paragraph per prediction: opening → what CALM found → what it
//     means for you → what to do next.
//  4. Avoid starting with "CALM risk estimate: …" — the UI already shows the
//     risk level badge. The narrative should add meaning, not repeat metadata.

// ─── Signal phrase library ────────────────────────────────────────────────────
// Each entry is a plain-English description of a signal, suitable for embedding
// in a sentence like "CALM detected [phrase]".

const SIGNAL_PHRASES = {
  // Instability (CAPE)
  cape_extreme:  'an extreme amount of energy available to storm updrafts — conditions that historically produce violent, long-track tornadoes',
  cape_high:     'a large amount of energy available to storm updrafts — favorable for strong rotating thunderstorms',
  cape_moderate: 'enough atmospheric energy to support organized thunderstorms',
  cape_low:      'limited atmospheric energy, though storms are still possible',

  // Low-level rotation potential (SRH)
  srh_extreme:   'intense wind spinning near the ground — the kind of rotation pattern that feeds tornado formation',
  srh_high:      'strong wind rotation at low levels — a key ingredient in tornado-producing storms',
  srh_moderate:  'elevated wind rotation near the ground — conditions that support developing tornadoes',

  // STP composite
  stp_high:      'all the main ingredients for a dangerous tornado environment are present at the same time',
  stp_moderate:  'multiple tornado-support ingredients are present simultaneously',
  stp_threshold: 'conditions have crossed the threshold historically associated with tornado-producing storms',

  // Storm organization (SCP)
  scp_active:    'conditions are highly favorable for an organized rotating thunderstorm (supercell)',

  // Radar rotation (Vrot)
  vrot_extreme:  'extremely strong rotation confirmed directly on radar — an active, intense mesocyclone',
  vrot_high:     'significant rotation confirmed on radar — a well-developed mesocyclone is present',
  vrot_moderate: 'moderate rotation detected on radar — a developing mesocyclone',
  vrot_low:      'weak rotation detected on radar — early signs of a developing mesocyclone',

  // TDS
  tds_confirmed: 'what appears to be tornado debris on radar — a tornado may already be on the ground',

  // NWS overlap
  nws_warning:   'an official NWS Tornado Warning is currently active for this area',
  nws_watch:     'an official NWS Tornado Watch is in effect for this area',
};

// ─── Opening sentences by risk tier ──────────────────────────────────────────
// Multiple options per tier so consecutive predictions in the same session don't
// all start the same way. The caller picks one using a stable hash of the
// prediction ID so the same prediction always gets the same sentence.

const OPENINGS = {
  extreme: [
    'CALM has detected an extremely dangerous tornado environment near {location}.',
    'Conditions near {location} represent one of the highest-risk tornado environments CALM monitors.',
    'The atmosphere near {location} is showing extreme tornado-threat signals.',
  ],
  high: [
    'CALM has flagged a high-risk tornado environment near {location}.',
    'The atmosphere near {location} is showing strong signals associated with tornado development.',
    'Multiple serious tornado-support indicators are active near {location}.',
  ],
  moderate: [
    'CALM is watching a developing storm environment near {location}.',
    'Storm conditions near {location} have crossed multiple indicators CALM watches for tornado risk.',
    'The atmosphere near {location} shows a combination of factors that warrant attention.',
  ],
  low: [
    'CALM detects a marginal tornado environment near {location}.',
    'Conditions near {location} are worth monitoring — some tornado-support ingredients are present.',
    'CALM has picked up early-stage atmospheric signals near {location}.',
  ],
  'very-low': [
    'CALM is tracking an early-stage atmospheric signal near {location}.',
    'Conditions near {location} show early-stage activity — no immediate threat detected.',
  ],
};

// ─── Basis context phrases ────────────────────────────────────────────────────
// Explains *what CALM actually found* — is this radar-based, environment-only, etc.

const BASIS_PHRASES = {
  // Environment supportive, no radar rotation yet
  env_only_active:    'No radar-confirmed rotation has been detected yet. This is an early-awareness signal — the atmosphere is primed for tornado development, but no tornado-producing rotation has been identified in the active storms.',
  env_only_marginal:  'This estimate is based on atmospheric conditions alone. Active storms are present, but no tornado-producing rotation has been confirmed at this time.',

  // Persistent rotation — MRMS multi-radar, >=3 consecutive scans (display badge)
  rotation_persistent: 'Multi-radar analysis has measured rotation in this storm across several consecutive scans (about 30+ minutes) — sustained low-level rotation, not a single-scan blip. This does not confirm a tornado, but sustained rotation is how tornado-producing storms often behave.',

  // Sub-threshold rotation (below vrot_override level)
  rotation_sub:       'Radar is showing early signs of rotation developing in this storm. It has not yet reached the level of a confirmed mesocyclone, but the situation may evolve quickly.',

  // Some measured rotation nearby (rotation-track panel exists / run 1-2),
  // but not sustained — the honest middle between "persistent" and "none".
  rotation_watch:     'Multi-radar analysis shows some low-level rotation in or near these storms, but it has not been strong or sustained enough to signal tornado development. CALM is watching for rotation that persists across consecutive radar scans.',

  // Full vrot override — confirmed rotation
  rotation_confirmed: 'Radar directly confirms rotation in this storm. This is based on measured wind speeds inside the storm, not just atmospheric conditions.',

  // NWS warning is active
  nws_overlap:        'An official NWS Tornado Warning is active for this area. Always follow official NWS guidance — CALM is a supplemental tool and does not replace emergency management instructions.',

  // TDS — debris detected
  tds_detected:       'Radar has detected what appears to be tornado debris lofted into the air. This is a strong indicator that a tornado may already be on the ground near this location.',

  // Multi-signal agreement
  multi_signal:       'CALM\'s model is picking up agreement across multiple independent signals — the environment, radar rotation, and official alerts are all pointing in the same direction.',

  // Model-only / informational
  model_only:         'This is a model-only estimate with no direct radar or official alert support. Treat as background awareness only.',
};

// ─── Action guidance by tier ─────────────────────────────────────────────────

const ACTIONS = {
  extreme:    'Take shelter immediately in a sturdy building — move to the lowest floor, to an interior room, away from windows. Do not wait for further confirmation.',
  high:       'Move to your designated shelter now. If you are outdoors or in a mobile home, get to a sturdy building immediately. Do not wait for an official warning if you are in the direct path of this storm.',
  moderate:   'Know where your shelter is and be ready to move quickly. Keep local NWS alerts active and check them often over the next 30–60 minutes.',
  low:        'Stay aware of changing conditions. Keep your weather app or NOAA Weather Radio active and watch for any NWS updates.',
  'very-low': 'No immediate action is required. Monitor conditions and watch for any NWS updates.',
};

// ─── Helper: stable index from prediction ID ─────────────────────────────────
// Returns a number 0–N based on the prediction ID so the same prediction always
// maps to the same opening sentence.

function _stableIndex(predId, arrayLength) {
  if (!predId || arrayLength <= 1) return 0;
  let hash = 0;
  for (let i = 0; i < predId.length; i++) {
    hash = ((hash << 5) - hash) + predId.charCodeAt(i);
    hash |= 0; // Convert to 32bit integer
  }
  return Math.abs(hash) % arrayLength;
}

// ─── Helper: normalize risk tier ─────────────────────────────────────────────

function _normalizeTier(riskLevel, urgencyLevel) {
  // Accept 'moderate', 'high', 'extreme', 'low', 'very-low', 'very_low',
  // or fall back to urgency mapping.
  const raw = (riskLevel || urgencyLevel || '').toLowerCase().replace(/_/g, '-');
  if (['extreme', 'high', 'moderate', 'low', 'very-low'].includes(raw)) return raw;

  // Map urgency labels to tiers
  const urgencyMap = {
    immediate:     'extreme',
    significant:   'high',
    elevated:      'moderate',
    monitor:       'low',
    informational: 'very-low',
  };
  return urgencyMap[raw] || 'low';
}

// ─── Helper: build the "what CALM found" sentence ────────────────────────────

function _buildFoundSentence(signals) {
  // signals: array of plain-language strings collected by buildNarrative
  if (!signals || signals.length === 0) return '';
  if (signals.length === 1) {
    return `CALM detected ${signals[0]}.`;
  }
  const last = signals[signals.length - 1];
  const rest = signals.slice(0, -1);
  return `CALM detected ${rest.join(', ')} and ${last}.`;
}

// ─── Main export: buildNarrative(prediction) ─────────────────────────────────
//
// prediction fields consumed:
//   id, risk_level, urgency_level, urgency_label, basis, basis_signals,
//   location, calm_probability_percent, formation_chance,
//   stp / significant_tornado, cape / cape_j_kg,
//   helicity / helicity_m2_s2 / srh,
//   supercell_composite / scp,
//   vrot_override, vrot_kt, vrot_site, vrot_range_km, vrot_quality,
//   confidence_rating, tds_detected,
//   liveIndices (optional — merged caller-side before passing)

function buildNarrative(prediction, liveIndices) {
  if (!prediction) return '';

  // ── Extract raw values ────────────────────────────────────────────────────
  const id         = prediction.id || '';
  const location   = prediction.location || prediction.name || 'your area';
  const riskLevel  = (prediction.risk_level || prediction.risk || '').toLowerCase();
  const urgency    = (prediction.urgency_level || '').toLowerCase();
  const basis      = (prediction.basis || '').toLowerCase();
  const basisSignals = prediction.basis_signals || [];
  const tdsDetected  = !!(prediction.tds_detected);
  const vrotOverride = !!(prediction.vrot_override);
  const persistentRotation = !!(prediction.persistent_rotation) ||
                             basisSignals.some(s => s.key === 'persistent_rotation');
  const rotationRun = parseInt(prediction.persistent_rotation_run || 0, 10) || 0;
  const hasRotationTrack = !!(prediction.has_rotation_snapshot);
  const vrotKt       = parseFloat(prediction.vrot_kt || 0);
  const vrotSite     = prediction.vrot_site || '';
  const vrotRangeKm  = prediction.vrot_range_km != null ? Math.round(prediction.vrot_range_km) : null;
  const vrotQuality  = (prediction.vrot_quality || '').toLowerCase();
  const conf         = (prediction.confidence_rating || '').toLowerCase();

  // Merge live indices on top of stored values (liveIndices wins unless it's zero
  // and stored is non-zero — use same preferStoredWhenLiveZero logic)
  const _pick = (liveKey, storedKey, opts = {}) => {
    const lv = liveIndices ? parseFloat(liveIndices[liveKey] ?? liveIndices[storedKey] ?? NaN) : NaN;
    const sv = parseFloat(prediction[storedKey] ?? prediction[liveKey] ?? NaN);
    if (opts.preferStoredWhenLiveZero && lv === 0 && !isNaN(sv) && sv > 0) return sv;
    return !isNaN(lv) ? lv : (!isNaN(sv) ? sv : 0);
  };

  const stp  = _pick('significant_tornado', 'stp', { preferStoredWhenLiveZero: true });
  const cape = _pick('cape_j_kg', 'cape');
  const srh  = _pick('helicity_m2_s2', 'helicity', { preferStoredWhenLiveZero: true });
  const scp  = _pick('supercell_composite', 'scp', { preferStoredWhenLiveZero: true });

  // NWS overlap flags
  const nwsWarning = basisSignals.some(s => s.key === 'nws_warning_overlap') ||
                     basis.includes('nws warning') ||
                     (prediction.official_overlap && prediction.official_overlap.nws);

  const tier = _normalizeTier(riskLevel, urgency);

  // ── Opening ───────────────────────────────────────────────────────────────
  const openingList = OPENINGS[tier] || OPENINGS['low'];
  const openingIdx  = _stableIndex(id, openingList.length);
  const opening     = openingList[openingIdx].replace('{location}', location);

  // ── Collect signals into plain-language phrases ───────────────────────────
  const signals = [];

  // Radar rotation (highest-priority signal)
  if (vrotOverride && vrotKt > 0) {
    let rotDesc;
    if (vrotKt >= 80)      rotDesc = SIGNAL_PHRASES.vrot_extreme;
    else if (vrotKt >= 60) rotDesc = SIGNAL_PHRASES.vrot_high;
    else if (vrotKt >= 45) rotDesc = SIGNAL_PHRASES.vrot_moderate;
    else                   rotDesc = SIGNAL_PHRASES.vrot_low;

    if (vrotSite) {
      const rangePart = vrotRangeKm != null ? ` (${vrotRangeKm} km from the ${vrotSite} radar)` : ` on the ${vrotSite} radar`;
      signals.push(`${rotDesc}${rangePart}`);
    } else {
      signals.push(rotDesc);
    }
  }

  // TDS — tornado debris
  if (tdsDetected) {
    signals.push(SIGNAL_PHRASES.tds_confirmed);
  }

  // NWS warning
  if (nwsWarning) {
    signals.push(SIGNAL_PHRASES.nws_warning);
  }

  // STP composite
  if (stp >= 3.0)       signals.push(SIGNAL_PHRASES.stp_high);
  else if (stp >= 1.5)  signals.push(SIGNAL_PHRASES.stp_moderate);
  else if (stp >= 1.0)  signals.push(SIGNAL_PHRASES.stp_threshold);

  // CAPE (only add if STP didn't already cover it — avoid signal pile-up)
  if (stp < 1.0) {
    if (cape >= 3000)      signals.push(SIGNAL_PHRASES.cape_extreme);
    else if (cape >= 1500) signals.push(SIGNAL_PHRASES.cape_high);
    else if (cape >= 500)  signals.push(SIGNAL_PHRASES.cape_moderate);
  }

  // SRH (add when meaningful and not already captured in an STP phrase)
  if (stp < 1.5) {
    if (srh >= 400)      signals.push(SIGNAL_PHRASES.srh_extreme);
    else if (srh >= 250) signals.push(SIGNAL_PHRASES.srh_high);
    else if (srh >= 150) signals.push(SIGNAL_PHRASES.srh_moderate);
  }

  // SCP (only add when no rotation or STP already called it)
  if (!vrotOverride && stp < 1.0 && scp >= 1.0) {
    signals.push(SIGNAL_PHRASES.scp_active);
  }

  // ── Found sentence ────────────────────────────────────────────────────────
  const foundSentence = _buildFoundSentence(signals);

  // ── Basis / context sentence ──────────────────────────────────────────────
  let basisPhrase;
  const signalCount = basisSignals.length;
  if (tdsDetected) {
    basisPhrase = BASIS_PHRASES.tds_detected;
  } else if (vrotOverride && nwsWarning) {
    basisPhrase = BASIS_PHRASES.multi_signal;
  } else if (signalCount >= 3) {
    basisPhrase = BASIS_PHRASES.multi_signal;
  } else if (vrotOverride) {
    basisPhrase = BASIS_PHRASES.rotation_confirmed;
  } else if (persistentRotation) {
    // MRMS persistence badge: sustained measured rotation. Must win over the
    // "no radar-confirmed rotation" environment phrasing or the alert
    // contradicts its own badge.
    basisPhrase = BASIS_PHRASES.rotation_persistent;
  } else if (basis.includes('developing rotation') || (!vrotOverride && vrotKt >= 25)) {
    basisPhrase = BASIS_PHRASES.rotation_sub;
  } else if (nwsWarning) {
    basisPhrase = BASIS_PHRASES.nws_overlap;
  } else if (rotationRun >= 1 || hasRotationTrack) {
    // Rotation has been MEASURED (the rotation-track panel exists), just not
    // sustained. Without this branch the env phrasing below says "no
    // tornado-producing rotation has been identified" right next to a panel
    // showing a rotation swath — contradictory.
    basisPhrase = BASIS_PHRASES.rotation_watch;
  } else if (basis === 'environment-only' || basis.includes('environment')) {
    const isActive = stp >= 1.0 || srh >= 200 || cape >= 1000;
    basisPhrase = isActive ? BASIS_PHRASES.env_only_active : BASIS_PHRASES.env_only_marginal;
  } else if (basis === 'model-only' || basis.includes('model')) {
    basisPhrase = BASIS_PHRASES.model_only;
  } else {
    basisPhrase = BASIS_PHRASES.env_only_active;
  }

  // ── Action guidance ───────────────────────────────────────────────────────
  const action = ACTIONS[tier] || ACTIONS['low'];

  // ── Assemble the final paragraph ──────────────────────────────────────────
  // Pattern: [Opening]. [What CALM found]. [Basis context]. [Action].
  const parts = [opening];
  if (foundSentence) parts.push(foundSentence);
  parts.push(basisPhrase);
  parts.push(action);

  return parts.join(' ');
}

// ─── Plain-language short summary (one sentence) for iOS frequency_frame ─────
// Used by app.py to generate the `frequency_frame` / `short_description` field.
// This JS version is the reference; app.py has a Python mirror of the same logic.

function buildShortSummary(prediction, liveIndices) {
  if (!prediction) return '';

  const location  = prediction.location || prediction.name || 'your area';
  const riskLevel = (prediction.risk_level || prediction.risk || '').toLowerCase();
  const urgency   = (prediction.urgency_level || '').toLowerCase();
  const tier      = _normalizeTier(riskLevel, urgency);

  const vrotOverride = !!(prediction.vrot_override);
  const vrotKt       = parseFloat(prediction.vrot_kt || 0);
  const tdsDetected  = !!(prediction.tds_detected);
  const nwsWarning   = (prediction.official_overlap && prediction.official_overlap.nws) ||
                       (prediction.basis_signals || []).some(s => s.key === 'nws_warning_overlap');

  if (tdsDetected) {
    return `Tornado debris detected near ${location} — a tornado may be on the ground. Follow NWS guidance immediately.`;
  }
  if (vrotOverride && nwsWarning) {
    return `Radar confirms rotation and an NWS warning is active near ${location}. Take shelter now.`;
  }
  if (vrotOverride && vrotKt > 0) {
    const strength = vrotKt >= 60 ? 'strong' : vrotKt >= 45 ? 'moderate' : 'developing';
    return `Radar shows ${strength} rotation near ${location}. Move to shelter and monitor NWS alerts.`;
  }
  if (nwsWarning) {
    return `An official NWS Tornado Warning is active near ${location}. Take shelter immediately.`;
  }

  // Environment-based summaries by tier
  const summaries = {
    extreme:    `Extremely dangerous tornado conditions detected near ${location}. Take shelter now.`,
    high:       `High tornado risk detected near ${location}. Know where your shelter is and be ready to move.`,
    moderate:   `CALM is watching a developing tornado-support environment near ${location}. Stay alert and monitor NWS.`,
    low:        `Marginal tornado risk near ${location}. Monitor conditions and keep NWS alerts active.`,
    'very-low': `Early-stage atmospheric activity detected near ${location}. No immediate action required.`,
  };
  return summaries[tier] || summaries['low'];
}

// Export for non-module (Babel/UMD) environments used by the design preview
if (typeof window !== 'undefined') {
  window.narrativeLib = { buildNarrative, buildShortSummary, SIGNAL_PHRASES, OPENINGS, BASIS_PHRASES, ACTIONS };
}
