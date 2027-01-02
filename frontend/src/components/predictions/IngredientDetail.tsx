import React, { useState } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';

// ─── Ingredient definitions ──────────────────────────────────────────────────

interface Zone {
  label: string;
  color: string;   // tailwind bg color or hex
  max: number;     // upper bound of zone (Infinity for last zone)
}

interface IngredientDef {
  key: string;
  label: string;
  unit: string;
  zones: Zone[];
  scaleMin: number;   // value at left edge of bar (default 0)
  scaleMax: number;   // value at right edge of bar
  blurb: string;
}

const INGREDIENTS: Record<string, IngredientDef> = {
  cape: {
    key: 'cape', label: 'CAPE', unit: 'J/kg',
    scaleMin: 0, scaleMax: 4000,
    zones: [
      { label: 'Negligible', color: '#6b7280', max: 250 },
      { label: 'Weak',       color: '#22c55e', max: 1000 },
      { label: 'Moderate',   color: '#eab308', max: 2000 },
      { label: 'Strong',     color: '#f97316', max: 3000 },
      { label: 'Extreme',    color: '#dc2626', max: Infinity },
    ],
    blurb: `CAPE stands for Convective Available Potential Energy — think of it as the fuel in the tank for a thunderstorm. It measures how much energy the atmosphere has stored up to launch air parcels skyward. The stronger the updraft, the more likely a storm can develop and sustain the violent rotation needed for a tornado. Below 500 J/kg is weak; above 2,000 J/kg is when storms can really go. Very high CAPE alone doesn't guarantee a tornado — it needs to be paired with rotation — but without it, even the best-organized storm runs out of power quickly.`,
  },
  helicity: {
    key: 'helicity', label: 'SRH 0–3km', unit: 'm²/s²',
    scaleMin: 0, scaleMax: 600,
    zones: [
      { label: 'Weak',        color: '#6b7280', max: 75 },
      { label: 'Marginal',    color: '#22c55e', max: 150 },
      { label: 'Significant', color: '#eab308', max: 300 },
      { label: 'Strong',      color: '#f97316', max: 450 },
      { label: 'Extreme',     color: '#dc2626', max: Infinity },
    ],
    blurb: `Storm-Relative Helicity (SRH) measures how much the wind rotates and gains spin as you move from the surface up to 3 km (about 10,000 ft). Rotation is the single most important ingredient for tornadoes — without it, even a very powerful storm can't spin up a twister. Think of it like a figure skater pulling in their arms: when wind at different heights is blowing in different directions, that shear gets converted into spin inside the storm. Above 150 is where rotating storms (supercells) become common; above 300 is when significant and violent tornadoes become a real threat.`,
  },
  srh_01km: {
    key: 'srh_01km', label: 'SRH 0–1km', unit: 'm²/s²',
    scaleMin: 0, scaleMax: 300,
    zones: [
      { label: 'Weak',        color: '#6b7280', max: 40 },
      { label: 'Marginal',    color: '#22c55e', max: 100 },
      { label: 'Moderate',    color: '#eab308', max: 150 },
      { label: 'Strong',      color: '#f97316', max: 200 },
      { label: 'Extreme',     color: '#dc2626', max: Infinity },
    ],
    blurb: `Low-level Storm-Relative Helicity (0–1 km SRH) is the most critical rotation indicator for tornado forecasting. Unlike the full 0–3 km SRH, this layer captures the spin right near the surface — the crucial zone where rotating updrafts must stretch downward to produce a tornado. Research from SPC shows that 0–1 km SRH above 100 m²/s² dramatically increases tornado probability, and above 150 m²/s² is associated with significant (EF2+) tornadoes. A strong 0–3 km SRH with a weak 0–1 km SRH often means the rotation is elevated and may not reach the ground — the reason storms can look dangerous on radar without producing a tornado.`,
  },
  wind_shear: {
    key: 'wind_shear', label: 'Wind Shear', unit: 'kt',
    scaleMin: 0, scaleMax: 70,
    zones: [
      { label: 'Weak',     color: '#6b7280', max: 15 },
      { label: 'Marginal', color: '#22c55e', max: 25 },
      { label: 'Moderate', color: '#eab308', max: 35 },
      { label: 'Strong',   color: '#f97316', max: 50 },
      { label: 'Extreme',  color: '#dc2626', max: Infinity },
    ],
    blurb: `Wind shear is the change in wind speed and/or direction as you go higher in the atmosphere. It's what causes a thunderstorm to tilt rather than stand straight up — and that tilt is critical. When a storm is upright, its own rain falls back into the updraft and chokes it. A tilted storm separates the updraft from the downdraft, allowing it to grow stronger and longer-lived. This "0–6km bulk shear" measures the difference in winds from the surface to about 20,000 ft. Above 35 knots strongly supports organized, long-lived supercells.`,
  },
  stp: {
    key: 'stp', label: 'STP', unit: '',
    scaleMin: 0, scaleMax: 6,
    zones: [
      { label: 'Low',         color: '#6b7280', max: 0.5 },
      { label: 'Marginal',    color: '#22c55e', max: 1 },
      { label: 'Moderate',    color: '#eab308', max: 2 },
      { label: 'Significant', color: '#f97316', max: 4 },
      { label: 'Extreme',     color: '#dc2626', max: Infinity },
    ],
    blurb: `The Significant Tornado Parameter (STP) is NOAA's Storm Prediction Center formula that combines CAPE, helicity, wind shear, storm-relative winds, and the lifting condensation level into a single number. It was specifically designed to identify environments favorable for significant tornadoes (EF2 or stronger). A value of 1 or more is the widely used threshold where conditions credibly support significant tornado activity. Think of STP as the "all-in" score — if CAPE, helicity, and shear are all decent, STP goes up; if any key ingredient is missing, it stays low.`,
  },
  scp: {
    key: 'scp', label: 'SCP', unit: '',
    scaleMin: 0, scaleMax: 10,
    zones: [
      { label: 'Low',      color: '#6b7280', max: 1 },
      { label: 'Moderate', color: '#22c55e', max: 4 },
      { label: 'High',     color: '#eab308', max: 8 },
      { label: 'Extreme',  color: '#dc2626', max: Infinity },
    ],
    blurb: `The Supercell Composite Parameter (SCP) rates how favorable the environment is for supercell thunderstorms — the rotating, long-lived storms responsible for most significant tornadoes. While STP focuses specifically on tornado likelihood, SCP is broader: it tells you whether conditions favor organized rotating storms in general. A high SCP with a low STP might mean conditions support dangerous supercells that produce large hail and damaging winds but not necessarily tornadoes. Values above 4 are considered high; above 8 is exceptional.`,
  },
  lapse_rate: {
    key: 'lapse_rate', label: 'Lapse Rate', unit: '°C/km',
    scaleMin: 0, scaleMax: 10,
    zones: [
      { label: 'Stable',     color: '#6b7280', max: 6 },
      { label: 'Marginal',   color: '#22c55e', max: 7 },
      { label: 'Moderate',   color: '#eab308', max: 8 },
      { label: 'Steep',      color: '#f97316', max: 9 },
      { label: 'Very Steep', color: '#dc2626', max: Infinity },
    ],
    blurb: `Lapse rate is how quickly the temperature drops as you go higher in the atmosphere. Steeper lapse rates mean the air at the surface is much warmer than the air above it — like heating the bottom of a pot of water. This instability helps storms grow explosively because warm surface air wants to shoot upward rapidly. The mid-level (around 3–6 km) lapse rate is especially important for tornado-producing storms; steep lapse rates there enhance the intensity of downdrafts and the overall storm organization.`,
  },
  storm_motion: {
    key: 'storm_motion', label: 'Storm Motion', unit: 'kt',
    scaleMin: 0, scaleMax: 60,
    zones: [
      { label: 'Slow',     color: '#22c55e', max: 20 },
      { label: 'Moderate', color: '#eab308', max: 35 },
      { label: 'Fast',     color: '#f97316', max: 50 },
      { label: 'Very Fast',color: '#dc2626', max: Infinity },
    ],
    blurb: `Storm motion is how fast the storm as a whole is moving across the ground. It feeds directly into the SRH calculation — a storm moving at the right speed and direction relative to the low-level winds can "harvest" more spin from the environment. Very slow-moving storms can produce extreme rainfall and flooding; fast-moving ones cover more ground quickly. For tornadoes, the ideal is a storm moving at moderate speed in a direction that maximizes the difference between it and the surface winds.`,
  },
  temp: {
    key: 'temp', label: 'Temperature', unit: '°C',
    scaleMin: 0, scaleMax: 35,
    zones: [
      { label: 'Cool',     color: '#6b7280', max: 15 },
      { label: 'Mild',     color: '#22c55e', max: 22 },
      { label: 'Warm',     color: '#eab308', max: 27 },
      { label: 'Hot',      color: '#f97316', max: 32 },
      { label: 'Very Hot', color: '#dc2626', max: Infinity },
    ],
    blurb: `Surface temperature is the starting point for storm energy. Warmer air at the surface is lighter and more buoyant — it wants to rise, feeding the storm's updraft. In classic US tornado setups, you often see a warm, moist "tongue" of Gulf air pushing northward at the surface while cold dry air sits above. That clash between the warm surface and the cold air aloft is what creates the instability that fuels explosive storm development.`,
  },
  dewpoint: {
    key: 'dewpoint', label: 'Dewpoint', unit: '°C',
    scaleMin: 0, scaleMax: 25,
    zones: [
      { label: 'Dry',      color: '#6b7280', max: 8 },
      { label: 'Marginal', color: '#22c55e', max: 13 },
      { label: 'Moist',    color: '#eab308', max: 18 },
      { label: 'Very Moist', color: '#f97316', max: 21 },
      { label: 'Humid',    color: '#dc2626', max: Infinity },
    ],
    blurb: `Dewpoint is the single best measure of moisture in the low levels of the atmosphere. It's the temperature at which air becomes saturated and dew or fog forms. High dewpoints mean there's a lot of water vapor near the surface — critical fuel for severe storms. Historically, major tornado outbreaks in the US Plains and South occur when dewpoints push above 15–18°C (60–65°F), bringing rich Gulf moisture into a volatile atmospheric setup. Low dewpoints starve storms of moisture and dramatically reduce tornado potential.`,
  },
  humidity: {
    key: 'humidity', label: 'Humidity', unit: '%',
    scaleMin: 0, scaleMax: 100,
    zones: [
      { label: 'Dry',        color: '#6b7280', max: 30 },
      { label: 'Moderate',   color: '#22c55e', max: 55 },
      { label: 'Humid',      color: '#eab308', max: 75 },
      { label: 'Very Humid', color: '#f97316', max: 90 },
      { label: 'Saturated',  color: '#dc2626', max: Infinity },
    ],
    blurb: `Relative humidity tells you how close the air is to being fully saturated with water vapor. High surface humidity combined with dry air aloft creates a sharp contrast — meteorologists call this a "loaded gun" setup. The dry air above prevents small clouds from forming (keeping the atmosphere capped), but when that cap breaks, the release of energy is explosive. Low-level humidity feeds the storm's updraft; dry mid-levels enhance the strength of downdrafts.`,
  },
  vrot_kt: {
    key: 'vrot_kt', label: 'Vrot', unit: 'kt',
    scaleMin: 0, scaleMax: 100,
    zones: [
      { label: 'Weak',        color: '#6b7280', max: 20 },
      { label: 'Marginal',    color: '#22c55e', max: 40 },
      { label: 'Significant', color: '#eab308', max: 60 },
      { label: 'Strong',      color: '#f97316', max: 80 },
      { label: 'Violent',     color: '#dc2626', max: Infinity },
    ],
    blurb: `Rotational Velocity (Vrot) is the actual observed rotation inside a storm cell, measured directly from Doppler radar velocity data. Unlike SRH which forecasts available spin in the atmosphere, Vrot tells you whether a storm is actively rotating right now. It's calculated as the difference between the fastest inbound and outbound wind speeds within the storm. NWS meteorologists use Vrot operationally — above 40 kt rotation is significant and warrants close attention; above 60 kt is associated with strong to violent tornado production. Values here are from the nearest NEXRAD station's Storm-Relative Velocity scan.`,
  },
  pressure: {
    key: 'pressure', label: 'Pressure', unit: 'hPa',
    scaleMin: 955, scaleMax: 1035,
    zones: [
      { label: 'Deep Low',  color: '#dc2626', max: 985 },
      { label: 'Low',       color: '#f97316', max: 1000 },
      { label: 'Near Avg',  color: '#eab308', max: 1015 },
      { label: 'High',      color: '#22c55e', max: 1025 },
      { label: 'Very High', color: '#6b7280', max: Infinity },
    ],
    blurb: `Surface pressure gives context to the large-scale weather pattern. Low pressure systems act as the organizer for severe weather — converging winds spiral into the center, forcing air upward and creating the conditions where storms can develop. Deep low pressure systems (below 990 hPa) can dramatically enhance tornado threat by strengthening wind shear and low-level rotation. The position of a prediction relative to a low-pressure center often determines whether conditions favor supercells or less organized storm modes.`,
  },
};

// ─── Scale bar component ──────────────────────────────────────────────────────

function ScaleBar({ def, value }: { def: IngredientDef; value: number }) {
  const scaleMin = def.scaleMin ?? 0;
  const range = def.scaleMax - scaleMin;
  const clampedValue = Math.min(Math.max(value, scaleMin), def.scaleMax);
  const pct = ((clampedValue - scaleMin) / range) * 100;

  // Find which zone the value falls in
  const activeZone = def.zones.find((z) => value < z.max) ?? def.zones[def.zones.length - 1];

  // Build zone widths proportionally
  let prev = scaleMin;
  const zoneWidths = def.zones.map((z) => {
    const end = Math.min(z.max === Infinity ? def.scaleMax : z.max, def.scaleMax);
    const w = ((end - prev) / range) * 100;
    prev = end;
    return w;
  });

  return (
    <div className="space-y-3">
      {/* Current reading */}
      <div className="flex items-baseline gap-2">
        <span className="text-2xl font-bold tabular-nums" style={{ color: activeZone.color }}>
          {Number.isInteger(value) ? value : value.toFixed(2)}
        </span>
        {def.unit && <span className="text-sm text-base-content/40">{def.unit}</span>}
        <span
          className="ml-auto text-sm font-semibold px-2 py-0.5 rounded"
          style={{ backgroundColor: activeZone.color + '25', color: activeZone.color }}
        >
          {activeZone.label}
        </span>
      </div>

      {/* Zone bar */}
      <div className="relative">
        <div className="flex h-4 rounded-full overflow-hidden">
          {def.zones.map((z, i) => (
            <div
              key={i}
              style={{ width: `${zoneWidths[i]}%`, backgroundColor: z.color, opacity: 0.7 }}
            />
          ))}
        </div>

        {/* Marker */}
        <div
          className="absolute top-0 w-0.5 h-4 bg-white rounded-full shadow-lg transition-all duration-300"
          style={{ left: `${Math.min(pct, 98)}%`, transform: 'translateX(-50%)' }}
        />
        {/* Marker dot on top */}
        <div
          className="absolute -top-1 w-2.5 h-2.5 rounded-full border-2 border-white shadow-lg transition-all duration-300"
          style={{
            left: `${Math.min(pct, 98)}%`,
            transform: 'translateX(-50%)',
            backgroundColor: activeZone.color,
          }}
        />
      </div>

      {/* Zone labels */}
      <div className="flex justify-between">
        {def.zones.map((z, i) => (
          <div
            key={i}
            className="text-[9px] font-medium text-center leading-tight"
            style={{
              width: `${zoneWidths[i]}%`,
              color: z.color,
              opacity: activeZone.label === z.label ? 1 : 0.45,
            }}
          >
            {z.label}
          </div>
        ))}
      </div>

      {/* Scale end labels */}
      <div className="flex justify-between text-[9px] text-base-content/25 font-mono">
        <span>{scaleMin}{def.unit && ` ${def.unit}`}</span>
        <span>{def.scaleMax}+{def.unit && ` ${def.unit}`}</span>
      </div>
    </div>
  );
}

// ─── Individual clickable ingredient card ─────────────────────────────────────

interface IngredientCardProps {
  defKey: string;
  value: number | null | undefined;
  isOpen: boolean;
  onToggle: () => void;
}

export function IngredientCard({ defKey, value, isOpen, onToggle }: IngredientCardProps) {
  const def = INGREDIENTS[defKey];
  if (!def) return null;

  const hasValue = value != null && !isNaN(value);
  const activeZone = hasValue
    ? def.zones.find((z) => (value as number) < z.max) ?? def.zones[def.zones.length - 1]
    : null;

  return (
    <div
      className={`rounded-lg border transition-all duration-200 overflow-hidden ${
        isOpen
          ? 'border-base-content/20 bg-base-300/80'
          : 'border-base-300 bg-base-300 hover:border-base-content/20 cursor-pointer'
      }`}
    >
      {/* Header row — always visible, clicking toggles detail */}
      <button
        className="w-full text-left p-3 flex items-center justify-between gap-2"
        onClick={onToggle}
        disabled={!hasValue}
      >
        <div>
          <div className="text-[10px] text-base-content/40 uppercase tracking-wider mb-0.5">
            {def.label}
          </div>
          <div className="text-sm font-semibold text-base-content">
            {hasValue
              ? <>
                  <span style={{ color: activeZone?.color }}>
                    {Number.isInteger(value) ? value : (value as number).toFixed(2)}
                  </span>
                  {def.unit && (
                    <span className="text-base-content/40 font-normal text-xs ml-1">{def.unit}</span>
                  )}
                </>
              : <span className="text-base-content/30">—</span>
            }
          </div>
        </div>
        {hasValue && (
          <div className="flex items-center gap-1.5 flex-shrink-0">
            <span
              className="text-[9px] font-semibold px-1.5 py-0.5 rounded"
              style={{ backgroundColor: (activeZone?.color ?? '#6b7280') + '22', color: activeZone?.color ?? '#6b7280' }}
            >
              {activeZone?.label}
            </span>
            {isOpen ? <ChevronUp size={12} className="text-base-content/30" /> : <ChevronDown size={12} className="text-base-content/30" />}
          </div>
        )}
      </button>

      {/* Expanded detail panel */}
      {isOpen && hasValue && (
        <div className="px-4 pb-4 space-y-4 border-t border-base-300">
          <div className="pt-3">
            <ScaleBar def={def} value={value as number} />
          </div>
          <p className="text-xs text-base-content/60 leading-relaxed">
            {def.blurb}
          </p>
        </div>
      )}
    </div>
  );
}

// ─── Full ingredients grid ────────────────────────────────────────────────────

interface IngredientsGridProps {
  cape?: number | null;
  helicity?: number | null;
  srh_01km?: number | null;
  wind_shear?: number | null;
  storm_motion?: number | null;
  temp?: number | null;
  dewpoint?: number | null;
  humidity?: number | null;
  pressure?: number | null;
  stp?: number | null;
  scp?: number | null;
  lapse_rate?: number | null;
  vrot_kt?: number | null;
  vrot_quality?: string | null;
  vrot_site?: string | null;
  vrot_range_km?: number | null;
}

export function IngredientsGrid(props: IngredientsGridProps) {
  const [openKey, setOpenKey] = useState<string | null>(null);

  const items: Array<{ key: string; value: number | null | undefined }> = [
    { key: 'vrot_kt',     value: props.vrot_kt },
    { key: 'cape',        value: props.cape },
    { key: 'helicity',    value: props.helicity },
    { key: 'srh_01km',    value: props.srh_01km },
    { key: 'wind_shear',  value: props.wind_shear },
    { key: 'stp',         value: props.stp },
    { key: 'scp',         value: props.scp },
    { key: 'lapse_rate',  value: props.lapse_rate },
    { key: 'storm_motion',value: props.storm_motion },
    { key: 'temp',        value: props.temp },
    { key: 'dewpoint',    value: props.dewpoint },
    { key: 'humidity',    value: props.humidity },
    { key: 'pressure',    value: props.pressure },
  ];

  return (
    <div className="space-y-2">
      <p className="text-[10px] text-base-content/30 mb-3">
        Tap any ingredient to see where it falls and what it means.
      </p>
      <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
        {items.map(({ key, value }) => (
          <div
            key={key}
            className={openKey === key ? 'col-span-2 sm:col-span-3' : ''}
          >
            <IngredientCard
              defKey={key}
              value={value}
              isOpen={openKey === key}
              onToggle={() => setOpenKey(openKey === key ? null : key)}
            />
            {/* Vrot data quality note shown when card is expanded */}
            {key === 'vrot_kt' && openKey === 'vrot_kt' && props.vrot_site && (
              <div className="mt-1.5 flex items-center gap-2 px-2">
                <span className={`text-[10px] font-medium px-1.5 py-0.5 rounded ${
                  props.vrot_quality === 'good'     ? 'bg-green-500/15 text-green-400' :
                  props.vrot_quality === 'degraded' ? 'bg-yellow-500/15 text-yellow-400' :
                                                      'bg-red-500/15 text-red-400'
                }`}>
                  {props.vrot_quality === 'good' ? 'Good quality' :
                   props.vrot_quality === 'degraded' ? 'Degraded — beam overshooting possible' :
                   'Far range — low confidence'}
                </span>
                <span className="text-[10px] text-base-content/30">
                  {props.vrot_site} · {props.vrot_range_km != null ? `${props.vrot_range_km} km` : ''}
                </span>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
