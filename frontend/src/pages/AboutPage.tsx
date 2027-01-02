import React, { useState } from 'react';
import {
  CloudLightning, Map, Brain, ShieldCheck, Zap,
  Database, Wind, Layers, Cpu, Thermometer, ChevronDown, RotateCcw, Mail, Bug, MessageSquare, Copy, Check, X,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import { PageLayout } from '@/components/layout/PageLayout';
import { Modal } from '@/components/ui/Modal';
import { Badge } from '@/components/ui/Badge';
import { RISK_CONFIG } from '@/utils/riskColors';
import type { RiskLevel } from '@/api/types';

// ─── contact modal ───────────────────────────────────────────────────────────

const SUPPORT_EMAIL = 'support@calmweather.io';

function ContactModal({ open, onClose, subject }: { open: boolean; onClose: () => void; subject: string }) {
  const [copied, setCopied] = useState(false);

  function copyEmail() {
    navigator.clipboard.writeText(SUPPORT_EMAIL).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  }

  return (
    <Modal open={open} onClose={onClose} size="sm">
      <div className="p-6 space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-lg bg-primary/10 border border-primary/20 flex items-center justify-center">
              <Mail size={16} className="text-primary" />
            </div>
            <div>
              <h3 className="font-semibold text-base-content">{subject}</h3>
              <p className="text-xs text-base-content/40">Email us directly</p>
            </div>
          </div>
          <button onClick={onClose} className="btn btn-ghost btn-sm btn-circle text-base-content/40">
            <X size={15} />
          </button>
        </div>

        <p className="text-sm text-base-content/60 leading-relaxed">
          Send us an email at the address below. We typically respond within 24–48 hours.
        </p>

        {/* Email display + copy */}
        <div className="flex items-center gap-2 bg-base-300 rounded-xl px-4 py-3 border border-base-300">
          <span className="flex-1 font-mono text-sm text-base-content select-all">{SUPPORT_EMAIL}</span>
          <button
            onClick={copyEmail}
            className="btn btn-ghost btn-xs gap-1.5 text-base-content/50 hover:text-base-content"
          >
            {copied ? <Check size={13} className="text-success" /> : <Copy size={13} />}
            {copied ? 'Copied' : 'Copy'}
          </button>
        </div>

        {/* Open in mail client as fallback */}
        <a
          href={`mailto:${SUPPORT_EMAIL}?subject=${encodeURIComponent(subject + ' — CALM')}`}
          className="btn btn-primary btn-sm w-full gap-2"
        >
          <Mail size={14} />
          Open in Mail App
        </a>

        <p className="text-[10px] text-base-content/30 text-center">
          For active weather emergencies always follow NWS warnings first.
        </p>
      </div>
    </Modal>
  );
}

// ─── helpers ──────────────────────────────────────────────────────────────────

function Section({ title, sub, children }: { title: string; sub?: string; children: React.ReactNode }) {
  return (
    <section className="mb-14">
      <div className="mb-5">
        <h2 className="text-xl font-bold text-base-content">{title}</h2>
        {sub && <p className="text-sm text-base-content/50 mt-1">{sub}</p>}
      </div>
      {children}
    </section>
  );
}

function Arrow({ color = 'base-content/20' }: { color?: string }) {
  return (
    <div className="flex items-center flex-none gap-0">
      <div className={`w-6 h-px bg-${color}`} />
      <div className={`w-0 h-0 border-y-[5px] border-y-transparent border-l-[8px] border-l-${color}`} />
    </div>
  );
}

// ─── architecture diagram ─────────────────────────────────────────────────────

interface ArchNode {
  id: string;
  label: string;
  sub: string;
  badge: string;
  badgeColor: string;
  icon: React.ElementType;
  iconColor: string;
  title: string;
  body: React.ReactNode;
}

const ARCH_NODES: ArchNode[] = [
  {
    id: 'radar-input',
    label: 'Radar Input',
    sub: '224×224 image',
    badge: 'CNN Branch',
    badgeColor: 'text-primary',
    icon: Layers,
    iconColor: 'text-primary',
    title: 'Radar Input — 224×224 RGB Image',
    body: (
      <div className="space-y-4 p-6">
        <p className="text-sm text-base-content/70 leading-relaxed">
          For each prediction point, CALM fetches the most recent radar reflectivity image from
          RainViewer or NEXRAD Level-3. The tile is resized to exactly 224×224 pixels using bilinear
          interpolation and normalized to [0, 1] before entering the CNN.
        </p>
        <div className="bg-base-100 rounded-lg p-4 space-y-2 font-mono text-xs text-base-content/60">
          <div>img = fetch_radar_tile(lat, lon)   <span className="text-base-content/30"># RGB PNG</span></div>
          <div>arr = img_to_array(img) / 255.0    <span className="text-base-content/30"># (224,224,3)</span></div>
          <div>inp = np.expand_dims(arr, 0)        <span className="text-base-content/30"># (1,224,224,3)</span></div>
        </div>
        <div className="flex flex-wrap gap-2">
          {['224×224×3 tensor', 'RainViewer tiles', 'NEXRAD L3 fallback', 'Bilinear resize'].map(s => (
            <span key={s} className="badge badge-sm badge-outline text-base-content/50">{s}</span>
          ))}
        </div>
      </div>
    ),
  },
  {
    id: 'resnet',
    label: 'ResNet50V2 CNN',
    sub: 'ImageNet → fine-tuned',
    badge: '512-dim output',
    badgeColor: 'text-primary',
    icon: Brain,
    iconColor: 'text-primary',
    title: 'ResNet50V2 CNN — Radar Feature Extractor',
    body: (
      <div className="space-y-4 p-6">
        <p className="text-sm text-base-content/70 leading-relaxed">
          ResNet50V2 pre-trained on ImageNet provides a powerful starting point for recognizing
          spatial patterns in radar imagery — hook echoes, bow echoes, and supercell structures
          activate learned edge and texture detectors, fine-tuned on tornadic radar examples.
        </p>
        <div className="space-y-2">
          {[
            { step: 'Input', desc: '224×224×3 normalized reflectivity image' },
            { step: 'Backbone', desc: 'ResNet50V2 conv layers (ImageNet weights, unfrozen top 20)' },
            { step: 'Pooling', desc: 'Global Average Pooling → 2048-dim feature map' },
            { step: 'Head', desc: 'Dense(512, activation=relu)' },
            { step: 'Output', desc: '512-dimensional embedding vector' },
          ].map(({ step, desc }) => (
            <div key={step} className="flex gap-3 text-sm">
              <span className="badge badge-xs badge-primary flex-none mt-0.5">{step}</span>
              <span className="text-base-content/60">{desc}</span>
            </div>
          ))}
        </div>
      </div>
    ),
  },
  {
    id: 'weather-input',
    label: 'Weather Input',
    sub: '12 features',
    badge: 'Weather Branch',
    badgeColor: 'text-purple-400',
    icon: Wind,
    iconColor: 'text-purple-400',
    title: 'Weather Input — 12-Feature Vector',
    body: (
      <div className="space-y-4 p-6">
        <p className="text-sm text-base-content/70 leading-relaxed">
          Each prediction point pulls a 12-feature atmospheric state vector from Open-Meteo,
          HRRR via Herbie, and derived composites. The vector is standardized with a
          per-fit <code className="text-primary">StandardScaler</code> saved alongside the model.
        </p>
        <div className="grid grid-cols-2 gap-1.5">
          {[
            'CAPE (J/kg)', 'SRH 0-1 km (m²/s²)', 'Bulk Shear 0-6 km (kt)',
            'Storm Motion (kt)', 'Temperature (°C)', 'Dewpoint (°C)',
            'Relative Humidity (%)', 'Surface Pressure (hPa)',
            'Precipitable Water (mm)', 'Lapse Rate (°C/km)',
            'STP composite', 'SCP composite',
          ].map(f => (
            <span key={f} className="badge badge-xs badge-outline text-base-content/50 justify-start">{f}</span>
          ))}
        </div>
      </div>
    ),
  },
  {
    id: 'dense',
    label: 'Dense Network',
    sub: 'BN + Dropout',
    badge: '12-dim output',
    badgeColor: 'text-purple-400',
    icon: Cpu,
    iconColor: 'text-purple-400',
    title: 'Dense Network — Weather Feature Processor',
    body: (
      <div className="space-y-4 p-6">
        <p className="text-sm text-base-content/70 leading-relaxed">
          A compact dense stack processes the 12-feature weather vector, applying Batch
          Normalization and MC Dropout. Its output is a learned 12-dimensional representation
          that encodes the interaction between atmospheric ingredients.
        </p>
        <div className="bg-base-100 rounded-lg p-4 font-mono text-xs text-base-content/60 space-y-1">
          <div>Dense(64, relu) → BatchNorm → Dropout(0.3)</div>
          <div>Dense(32, relu) → BatchNorm</div>
          <div>Output: 12-dim weather embedding</div>
        </div>
        <p className="text-xs text-base-content/40">
          Batch Normalization stabilizes training across the wide range of atmospheric values
          (CAPE can span 0–5000 J/kg; SRH spans 0–700 m²/s²). MC Dropout (kept active at
          inference) contributes to uncertainty estimation.
        </p>
      </div>
    ),
  },
  {
    id: 'fusion',
    label: 'Fusion Head',
    sub: 'Concatenate → Dense',
    badge: 'MC Dropout',
    badgeColor: 'text-success',
    icon: Brain,
    iconColor: 'text-success',
    title: 'Fusion Head — Combining Radar + Weather',
    body: (
      <div className="space-y-4 p-6">
        <p className="text-sm text-base-content/70 leading-relaxed">
          The 512-dim radar embedding and 12-dim weather embedding are concatenated into a
          524-dim vector and passed through two dense layers with MC Dropout.
          Running 15 forward passes with dropout active produces a distribution of outputs
          used to compute the probability estimate and its uncertainty.
        </p>
        <div className="bg-base-100 rounded-lg p-4 font-mono text-xs text-base-content/60 space-y-1">
          <div>x = Concatenate([radar_emb, weather_emb])  <span className="text-base-content/30"># 524-dim</span></div>
          <div>x = Dense(256, relu)(x) → Dropout(0.4)</div>
          <div>x = Dense(128, relu)(x) → Dropout(0.3)</div>
          <div>x = Dense(64, relu)(x)</div>
          <div>prob = Dense(1, sigmoid)(x)   <span className="text-base-content/30"># tornado P</span></div>
        </div>
        <div className="bg-base-100 rounded-lg p-4 font-mono text-xs text-base-content/60 space-y-1">
          <div className="text-base-content/40 mb-1"># MC Dropout uncertainty</div>
          <div>samples = [model(x, training=True) for _ in range(15)]</div>
          <div>prob = np.mean(samples)   <span className="text-base-content/30"># point estimate</span></div>
          <div>p10, p90 = np.percentile(samples, [10, 90])</div>
        </div>
      </div>
    ),
  },
  {
    id: 'output',
    label: 'Output',
    sub: 'Prob + Risk Level',
    badge: 'Prediction',
    badgeColor: 'text-warning',
    icon: CloudLightning,
    iconColor: 'text-warning',
    title: 'Output — Tornado Probability & Risk Level',
    body: (
      <div className="space-y-4 p-6">
        <p className="text-sm text-base-content/70 leading-relaxed">
          The sigmoid output is a tornado formation probability from 0 to 1. This is then
          passed through the false-alarm gate chain before being mapped to a risk level
          and broadcast via SSE to connected clients.
        </p>
        <div className="space-y-2">
          {([
            ['very-low', '< 40%',  'Very Low — no action'],
            ['low',      '40–59%', 'Low — monitor trends'],
            ['moderate', '60–74%', 'Moderate — elevated threat'],
            ['high',     '75–92%', 'High — serious tornado threat'],
            ['extreme',  '≥ 92%',  'Extreme — active outbreak'],
          ] as [RiskLevel, string, string][]).map(([level, range, desc]) => (
            <div key={level} className="flex items-center gap-3">
              <Badge risk={level} size="sm">{RISK_CONFIG[level].label}</Badge>
              <span className="font-mono text-xs text-base-content/50 w-14">{range}</span>
              <span className="text-xs text-base-content/40">{desc}</span>
            </div>
          ))}
        </div>
      </div>
    ),
  },
];

function ArchitectureDiagram() {
  const [open, setOpen] = useState<string | null>(null);
  const current = ARCH_NODES.find(n => n.id === open);

  function NodeBtn({ id }: { id: string }) {
    const n = ARCH_NODES.find(x => x.id === id)!;
    const Icon = n.icon;
    return (
      <button
        onClick={() => setOpen(id)}
        className="card bg-base-300/60 border border-base-300 hover:border-primary/50 hover:bg-neutral transition-all cursor-pointer text-left p-3 rounded-xl group w-full"
      >
        <div className="flex items-center gap-2 mb-1">
          <Icon size={14} className={n.iconColor} />
          <span className="text-xs font-semibold text-base-content group-hover:text-primary transition-colors">{n.label}</span>
        </div>
        <div className="text-[10px] text-base-content/40">{n.sub}</div>
        <div className={`text-[10px] font-medium mt-1 ${n.badgeColor}`}>{n.badge}</div>
      </button>
    );
  }

  return (
    <>
      <div className="card bg-base-200 border border-base-300 rounded-xl p-6 overflow-x-auto">
        <p className="text-xs text-base-content/30 text-center mb-5">Click any node for details</p>

        <div className="flex items-stretch gap-1 min-w-[520px]">
          {/* Input column */}
          <div className="flex flex-col gap-3 flex-1 min-w-[120px]">
            <NodeBtn id="radar-input" />
            <NodeBtn id="weather-input" />
          </div>

          {/* Arrows to processing */}
          <div className="flex flex-col justify-around flex-none px-1">
            <div className="flex items-center">
              <div className="w-5 h-px bg-primary/40" />
              <div className="w-0 h-0 border-y-[4px] border-y-transparent border-l-[6px] border-l-primary/40" />
            </div>
            <div className="flex items-center">
              <div className="w-5 h-px bg-purple-400/40" />
              <div className="w-0 h-0 border-y-[4px] border-y-transparent border-l-[6px] border-l-purple-400/40" />
            </div>
          </div>

          {/* Processing column */}
          <div className="flex flex-col gap-3 flex-1 min-w-[130px]">
            <NodeBtn id="resnet" />
            <NodeBtn id="dense" />
          </div>

          {/* Y-merge connector */}
          <div className="flex items-center justify-center flex-none px-1">
            <svg width="28" height="80" className="overflow-visible">
              <line x1="0" y1="20" x2="14" y2="40" stroke="oklch(var(--bc)/0.25)" strokeWidth="1.5"/>
              <line x1="0" y1="60" x2="14" y2="40" stroke="oklch(var(--bc)/0.25)" strokeWidth="1.5"/>
              <line x1="14" y1="40" x2="28" y2="40" stroke="oklch(var(--bc)/0.25)" strokeWidth="1.5"/>
              <polygon points="26,37 29,40 26,43" fill="oklch(var(--bc)/0.25)"/>
            </svg>
          </div>

          {/* Fusion column */}
          <div className="flex flex-col justify-center flex-1 min-w-[120px]">
            <NodeBtn id="fusion" />
          </div>

          {/* Arrow to output */}
          <div className="flex items-center flex-none px-1">
            <div className="w-5 h-px bg-warning/40" />
            <div className="w-0 h-0 border-y-[4px] border-y-transparent border-l-[6px] border-l-warning/40" />
          </div>

          {/* Output column */}
          <div className="flex flex-col justify-center flex-1 min-w-[110px]">
            <NodeBtn id="output" />
          </div>
        </div>
      </div>

      {current && (
        <Modal open={open !== null} onClose={() => setOpen(null)} title={current.title} size="md">
          {current.body}
        </Modal>
      )}
    </>
  );
}

// ─── what-if simulator ────────────────────────────────────────────────────────

interface SimState { cape: number; srh: number; stp: number; shear: number }
const SIM_DEFAULTS: SimState = { cape: 1500, srh: 150, stp: 1.0, shear: 25 };

function computeProb(s: SimState): number {
  const capeScore  = Math.min(1, s.cape / 3000);
  const srhScore   = Math.min(1, s.srh  / 400);
  const shearScore = Math.min(1, s.shear / 60);
  const stpScore   = Math.min(1, s.stp  / 6);
  const w = capeScore * 0.20 + srhScore * 0.30 + shearScore * 0.20 + stpScore * 0.30;
  const logit = 10 * (w - 0.45);
  let prob = 1 / (1 + Math.exp(-logit));
  if (s.stp < 0.5 && prob < 0.60)                          prob *= 0.50;
  if (s.stp * (s.cape / 1000) < 1.5 && prob < 0.70)       prob *= 0.65;
  return Math.min(0.99, Math.max(0.01, prob));
}

function probToRisk(p: number): RiskLevel {
  if (p >= 0.92) return 'extreme';
  if (p >= 0.75) return 'high';
  if (p >= 0.60) return 'moderate';
  if (p >= 0.40) return 'low';
  return 'very-low';
}

const SIM_SLIDERS = [
  { key: 'cape'  as const, label: 'CAPE',          unit: 'J/kg',  min: 0, max: 4000, step: 50,  color: 'range-warning',  desc: 'Convective Available Potential Energy — atmospheric instability' },
  { key: 'srh'   as const, label: 'SRH 0–1 km',   unit: 'm²/s²', min: 0, max: 600,  step: 10,  color: 'range-primary',  desc: 'Storm-Relative Helicity — low-level rotation potential' },
  { key: 'stp'   as const, label: 'STP',           unit: '',      min: 0, max: 10,   step: 0.1, color: 'range-error',    desc: 'Significant Tornado Parameter — composite gating variable' },
  { key: 'shear' as const, label: 'Shear 0–6 km', unit: 'kt',    min: 0, max: 80,   step: 1,   color: 'range-success',  desc: 'Deep-layer wind shear — storm organization and longevity' },
];

function WhatIfSimulator() {
  const [sim, setSim] = useState<SimState>(SIM_DEFAULTS);
  const prob = computeProb(sim);
  const risk = probToRisk(prob);
  const cfg  = RISK_CONFIG[risk];
  const pct  = Math.round(prob * 100);
  const stpGate      = sim.stp < 0.5 && prob < 0.60;
  const compositeGate = sim.stp * (sim.cape / 1000) < 1.5 && prob < 0.70;

  return (
    <div className="card bg-base-200 border border-base-300 rounded-xl p-6">
      <div className="flex flex-col lg:flex-row gap-8 items-start lg:items-center">

        {/* Sliders */}
        <div className="flex-1 space-y-5 w-full">
          {SIM_SLIDERS.map(({ key, label, unit, min, max, step, color, desc }) => (
            <div key={key}>
              <div className="flex justify-between items-baseline mb-1.5">
                <div>
                  <span className="text-sm font-semibold text-base-content">{label}</span>
                  <span className="text-xs text-base-content/40 ml-2">{desc}</span>
                </div>
                <span className="font-mono text-sm text-base-content/70 flex-none ml-3">
                  {key === 'stp' ? sim[key].toFixed(1) : sim[key]}{unit ? ` ${unit}` : ''}
                </span>
              </div>
              <input
                type="range"
                className={`range range-sm ${color} w-full`}
                min={min} max={max} step={step}
                value={sim[key]}
                onChange={(e) => setSim(prev => ({ ...prev, [key]: parseFloat(e.target.value) }))}
              />
              <div className="flex justify-between text-[10px] text-base-content/25 mt-0.5">
                <span>{min}</span>
                <span>{max}{unit}</span>
              </div>
            </div>
          ))}
        </div>

        {/* Gauge */}
        <div className="flex flex-col items-center gap-3 flex-none lg:w-44">
          <div
            className="radial-progress transition-all duration-500"
            style={{
              '--value': pct,
              '--size': '7rem',
              '--thickness': '6px',
              color: cfg.bg,
            } as React.CSSProperties}
            role="progressbar"
            aria-valuenow={pct}
          >
            <span className="text-2xl font-black tabular-nums" style={{ color: cfg.bg }}>
              {pct}%
            </span>
          </div>

          <Badge risk={risk} size="md">{cfg.label}</Badge>

          {/* Active gates */}
          <div className="space-y-1 w-full text-center">
            {stpGate && (
              <div className="badge badge-warning badge-outline badge-sm w-full">STP gate active</div>
            )}
            {compositeGate && (
              <div className="badge badge-warning badge-outline badge-sm w-full">Composite gate active</div>
            )}
          </div>

          <button
            className="btn btn-xs btn-ghost text-base-content/30 gap-1"
            onClick={() => setSim(SIM_DEFAULTS)}
          >
            <RotateCcw size={10} /> Reset
          </button>
        </div>
      </div>
    </div>
  );
}

// ─── weather ingredients ──────────────────────────────────────────────────────

interface Ingredient {
  id: string;
  label: string;
  short: string;
  icon: React.ElementType;
  iconColor: string;
  unit: string;
  thresholds: { label: string; value: string; color: string }[];
  summary: string;
  science: string;
}

const INGREDIENTS: Ingredient[] = [
  {
    id: 'cape', label: 'CAPE', short: 'Convective Available Potential Energy',
    icon: Zap, iconColor: 'text-warning', unit: 'J/kg',
    thresholds: [
      { label: 'Marginal', value: '< 500',     color: '#166534' },
      { label: 'Moderate', value: '500–1500',  color: '#eab308' },
      { label: 'Large',    value: '1500–3000', color: '#f97316' },
      { label: 'Extreme',  value: '> 3000',    color: '#dc2626' },
    ],
    summary: 'Measures buoyant energy available to a rising air parcel. High CAPE fuels explosive vertical development in supercell thunderstorms.',
    science: 'Computed by integrating the temperature excess of a parcel vs. the environment from the Level of Free Convection to the Equilibrium Level. Values above 1500 J/kg are considered "large" and support vigorous supercell development. CAPE alone is insufficient — it requires directional wind shear to produce organized rotation.',
  },
  {
    id: 'srh', label: 'SRH 0–1 km', short: 'Storm-Relative Helicity',
    icon: Wind, iconColor: 'text-primary', unit: 'm²/s²',
    thresholds: [
      { label: 'Weak',     value: '< 150',   color: '#166534' },
      { label: 'Moderate', value: '150–300', color: '#eab308' },
      { label: 'Large',    value: '300–450', color: '#f97316' },
      { label: 'Extreme',  value: '> 450',   color: '#dc2626' },
    ],
    summary: 'Measures low-level rotation potential relative to storm motion. The strongest predictor of tornadogenesis once a supercell exists.',
    science: 'SRH is the dot product of storm-relative wind shear and the 0–1 km hodograph area. The 0–1 km layer is critical because near-surface wind backing amplifies tilting of streamwise horizontal vorticity into the updraft, strengthening the mesocyclone at the level where tornadoes form.',
  },
  {
    id: 'shear', label: 'Bulk Shear 0–6 km', short: 'Deep-layer wind shear',
    icon: Layers, iconColor: 'text-cyan-400', unit: 'kt',
    thresholds: [
      { label: 'Weak',     value: '< 20', color: '#166534' },
      { label: 'Moderate', value: '20–40', color: '#eab308' },
      { label: 'Strong',   value: '40–60', color: '#f97316' },
      { label: 'Extreme',  value: '> 60',  color: '#dc2626' },
    ],
    summary: 'Vector difference in wind between the surface and 6 km AGL. Controls supercell organization and persistence.',
    science: 'Values above 40 kt are typically required for supercell thunderstorm development. Deep-layer shear tilts and stretches the initial updraft, separating the updraft from the downdraft and enabling a self-sustaining rotating storm. Without sufficient shear, convection remains disorganized.',
  },
  {
    id: 'stp', label: 'STP', short: 'Significant Tornado Parameter',
    icon: Brain, iconColor: 'text-error', unit: '',
    thresholds: [
      { label: 'Near zero', value: '< 0.5', color: '#166534' },
      { label: 'Low',       value: '0.5–1', color: '#eab308' },
      { label: 'Moderate',  value: '1–3',   color: '#f97316' },
      { label: 'High',      value: '> 3',   color: '#dc2626' },
    ],
    summary: 'SPC composite combining CAPE, SRH, shear, LCL height, and CIN. CALM\'s primary false-alarm gate — STP < 0.5 triggers automatic downgrade.',
    science: 'STP = (MLCAPE/1500) × (EBWD/12) × (MLSRH/150) × ((2000-MLLCL)/1000) × (MLCINH/−50). Each factor captures a key physical requirement for significant tornadoes. The LCL term penalizes environments where cloud bases are too high, which weakens the low-level mesocyclone.',
  },
  {
    id: 'scp', label: 'SCP', short: 'Supercell Composite Parameter',
    icon: CloudLightning, iconColor: 'text-purple-400', unit: '',
    thresholds: [
      { label: 'Near zero', value: '< 1', color: '#166534' },
      { label: 'Weak',      value: '1–4', color: '#eab308' },
      { label: 'Moderate',  value: '4–8', color: '#f97316' },
      { label: 'Strong',    value: '> 8', color: '#dc2626' },
    ],
    summary: 'Combines CAPE, SRH, and effective bulk wind difference to assess overall supercell potential. High values indicate long-lived organized supercells.',
    science: 'SCP = (MUCAPE/1000) × (EBWD/20) × (SRH03/50). Unlike STP, SCP focuses on supercell probability rather than tornado probability specifically. A high SCP with low STP indicates a supercell environment that\'s unfavorable for tornadoes — the model uses both to distinguish storm type.',
  },
  {
    id: 'lapse', label: 'Lapse Rate', short: '700–500 hPa temperature gradient',
    icon: Thermometer, iconColor: 'text-orange-400', unit: '°C/km',
    thresholds: [
      { label: 'Stable',     value: '< 6.5', color: '#166534' },
      { label: 'Moderate',   value: '6.5–7', color: '#eab308' },
      { label: 'Steep',      value: '7–8',   color: '#f97316' },
      { label: 'Very steep', value: '> 8',   color: '#dc2626' },
    ],
    summary: 'Rate of temperature decrease with altitude in the 700–500 hPa layer. Steep lapse rates strengthen updrafts and increase convective intensity.',
    science: 'The environmental lapse rate modulates CAPE by controlling the virtual temperature excess of a parcel. When midlevel lapse rates approach the dry adiabatic rate (~9.8°C/km), even modest surface-based instability can produce intense updrafts. Elevated mixed layers (EMLs) from the Rockies often transport steep lapse rates eastward ahead of severe weather outbreaks.',
  },
];

function WeatherIngredients() {
  const [open, setOpen] = useState<string | null>(null);
  const current = INGREDIENTS.find(i => i.id === open);

  return (
    <>
      <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-4">
        {INGREDIENTS.map((ing) => {
          const Icon = ing.icon;
          return (
            <button
              key={ing.id}
              onClick={() => setOpen(ing.id)}
              className="card bg-base-200 border border-base-300 hover:border-primary/40 hover:bg-neutral transition-all text-left p-5 rounded-xl cursor-pointer group"
            >
              <div className="flex items-center gap-3 mb-2">
                <Icon size={18} className={`${ing.iconColor} flex-none`} strokeWidth={1.5} />
                <div>
                  <div className="font-bold text-sm group-hover:text-primary transition-colors">{ing.label}</div>
                  <div className="text-[10px] text-base-content/40">{ing.unit || 'dimensionless'}</div>
                </div>
              </div>
              <p className="text-xs text-base-content/50 leading-relaxed mb-3 line-clamp-2">{ing.short}</p>
              <div className="flex flex-wrap gap-1">
                {ing.thresholds.map(t => (
                  <span
                    key={t.label}
                    className="badge badge-xs font-medium"
                    style={{ backgroundColor: t.color + '30', color: t.color, borderColor: t.color + '50' }}
                  >
                    {t.label}
                  </span>
                ))}
              </div>
            </button>
          );
        })}
      </div>

      {current && (
        <Modal open={open !== null} onClose={() => setOpen(null)} title={`${current.label} — ${current.short}`} size="md">
          <div className="p-6 space-y-5">
            <p className="text-sm text-base-content/70 leading-relaxed">{current.summary}</p>
            <div>
              <h4 className="text-xs font-semibold text-base-content/40 uppercase tracking-wider mb-3">Threshold Reference</h4>
              <div className="space-y-2">
                {current.thresholds.map(t => (
                  <div
                    key={t.label}
                    className="flex items-center justify-between px-4 py-2.5 rounded-lg border"
                    style={{ backgroundColor: t.color + '18', borderColor: t.color + '44' }}
                  >
                    <span className="text-sm font-semibold" style={{ color: t.color }}>{t.label}</span>
                    <span className="font-mono text-sm text-base-content/60">{t.value}{current.unit ? ` ${current.unit}` : ''}</span>
                  </div>
                ))}
              </div>
            </div>
            <div className="bg-base-100 rounded-xl p-4">
              <h4 className="text-xs font-semibold text-base-content/40 uppercase tracking-wider mb-2">Meteorological Background</h4>
              <p className="text-xs text-base-content/50 leading-relaxed">{current.science}</p>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}

// ─── prediction pipeline ──────────────────────────────────────────────────────

const PIPELINE = [
  {
    id: 'ingest', label: 'Data Ingestion', sub: 'Every 5 minutes', icon: Database, iconColor: 'text-blue-400',
    summary: 'Fetch radar image + 12 weather features for each grid scan point.',
    detail: (
      <ul className="text-xs text-base-content/50 space-y-1.5 leading-relaxed">
        <li>→ RainViewer or NEXRAD Level-3 → 224×224 PNG (bilinear resize)</li>
        <li>→ Open-Meteo: CAPE, temp, dewpoint, humidity, pressure, precip water</li>
        <li>→ HRRR via Herbie: SRH 0-1 km/0-3 km, bulk shear 0-6 km, storm motion</li>
        <li>→ Derived: STP, SCP, lapse rate (700–500 hPa)</li>
      </ul>
    ),
  },
  {
    id: 'preprocess', label: 'Preprocessing', sub: 'Normalize + scale', icon: Cpu, iconColor: 'text-purple-400',
    summary: 'Standardize the weather vector and normalize radar pixels to [0, 1].',
    detail: (
      <div className="bg-base-200 rounded-lg p-3 font-mono text-xs text-base-content/50 space-y-0.5">
        <div>radar_arr  = img_to_array(img) / 255.0</div>
        <div>weather_v  = scaler.transform([12_features])</div>
        <div>radar_inp  = np.expand_dims(radar_arr, 0)   <span className="text-base-content/30"># (1,224,224,3)</span></div>
        <div>weather_inp = np.expand_dims(weather_v, 0)  <span className="text-base-content/30"># (1,12)</span></div>
      </div>
    ),
  },
  {
    id: 'inference', label: 'MC Dropout Inference', sub: '15 forward passes', icon: Brain, iconColor: 'text-primary',
    summary: 'Run the dual-branch model 15× with dropout active to produce a probability distribution.',
    detail: (
      <div className="bg-base-200 rounded-lg p-3 font-mono text-xs text-base-content/50 space-y-0.5">
        <div>samples = [model([radar_inp, weather_inp], training=True)</div>
        <div className="pl-8">for _ in range(15)]</div>
        <div>prob = np.mean(samples)          <span className="text-base-content/30"># point estimate</span></div>
        <div>std  = np.std(samples)           <span className="text-base-content/30"># uncertainty</span></div>
        <div>p10, p90 = np.percentile(samples, [10, 90])</div>
      </div>
    ),
  },
  {
    id: 'gates', label: 'False-Alarm Gates', sub: 'Meteorological filters', icon: ShieldCheck, iconColor: 'text-warning',
    summary: 'STP gate + CAPE×STP composite gate suppress spurious predictions before logging.',
    detail: (
      <div className="bg-base-200 rounded-lg p-3 font-mono text-xs text-base-content/50 space-y-0.5">
        <div className="text-yellow-400/60"># Gate 1 — STP floor</div>
        <div>if stp &lt; 0.5 and prob &lt; 0.60:</div>
        <div className="pl-4">prob *= 0.5</div>
        <div className="text-yellow-400/60 mt-1"># Gate 2 — CAPE×STP composite</div>
        <div>if stp * (cape/1000) &lt; 1.5 and prob &lt; 0.70:</div>
        <div className="pl-4">prob *= 0.65</div>
        <div className="text-yellow-400/60 mt-1"># Gate 3 — Squall-line cluster dedup</div>
        <div>if existing_nearby(radius=2°, window=30min): skip</div>
      </div>
    ),
  },
  {
    id: 'attribution', label: 'Feature Attribution', sub: 'GradientTape', icon: Layers, iconColor: 'text-success',
    summary: 'Gradient × Input attribution shows which weather features drove this specific prediction.',
    detail: (
      <div className="bg-base-200 rounded-lg p-3 font-mono text-xs text-base-content/50 space-y-0.5">
        <div>with tf.GradientTape() as tape:</div>
        <div className="pl-4">tape.watch(weather_tensor)</div>
        <div className="pl-4">out = model([radar_inp, weather_tensor])</div>
        <div>grads      = tape.gradient(out, weather_tensor)</div>
        <div>attribution = grads * weather_tensor</div>
        <div>pct = attribution / attribution.sum()  <span className="text-base-content/30"># normalize</span></div>
      </div>
    ),
  },
  {
    id: 'store', label: 'Store + Broadcast', sub: 'SQLite + SSE', icon: Database, iconColor: 'text-success',
    summary: 'Persist prediction to SQLite, geocode to nearest city, push HIGH/EXTREME via SSE.',
    detail: (
      <ul className="text-xs text-base-content/50 space-y-1.5 leading-relaxed">
        <li>→ Written to <code className="text-primary/70">predictions.db</code> with all features, attribution, uncertainty</li>
        <li>→ Geocoded to nearest city + county (NWS reverse-geocode API)</li>
        <li>→ HIGH/EXTREME predictions broadcast to connected clients via Server-Sent Events</li>
        <li>→ Next-day job: match vs SPC tornado CSV within 75 km / 4 h</li>
        <li>→ Validated events accumulate as labeled training data for next retrain</li>
      </ul>
    ),
  },
];

function PredictionPipeline() {
  const [expanded, setExpanded] = useState<string | null>(null);

  return (
    <div className="card bg-base-200 border border-base-300 rounded-xl p-6">
      <ul className="steps steps-vertical w-full">
        {PIPELINE.map((step) => {
          const Icon = step.icon;
          const isOpen = expanded === step.id;
          return (
            <li key={step.id} className="step step-primary">
              <div className="ml-4 w-full pb-2">
                <button
                  className="w-full text-left"
                  onClick={() => setExpanded(isOpen ? null : step.id)}
                >
                  <div className="flex items-center justify-between py-1.5">
                    <div className="flex items-center gap-2">
                      <Icon size={14} className={step.iconColor} />
                      <span className="font-semibold text-sm">{step.label}</span>
                      <span className="badge badge-xs badge-neutral">{step.sub}</span>
                    </div>
                    <ChevronDown
                      size={13}
                      className={`text-base-content/30 transition-transform flex-none ${isOpen ? 'rotate-180' : ''}`}
                    />
                  </div>
                  <p className="text-xs text-base-content/40 pb-1">{step.summary}</p>
                </button>
                {isOpen && (
                  <div className="mt-2 mb-3 animate-fade-in">
                    {step.detail}
                  </div>
                )}
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

// ─── risk level gradient ──────────────────────────────────────────────────────

const RISK_SEGMENTS: { level: RiskLevel; range: string; desc: string }[] = [
  { level: 'very-low', range: '< 40%',  desc: 'No significant tornado threat. Environmental conditions do not support organized convection or rotation.' },
  { level: 'low',      range: '40–59%', desc: 'Marginal conditions. One or more ingredients are present but not fully aligned. Monitor for trends.' },
  { level: 'moderate', range: '60–74%', desc: 'Elevated tornado potential. Multiple ingredients favorable. STP > 0.5 confirms organized supercell environment.' },
  { level: 'high',     range: '75–92%', desc: 'High tornado probability. All major ingredients simultaneously favorable. Severe weather watches very likely.' },
  { level: 'extreme',  range: '≥ 92%',  desc: 'Rare outbreak-level conditions. All ingredients at maximum. Active tornado on the ground is highly probable.' },
];

function RiskGradient() {
  const [active, setActive] = useState<RiskLevel | null>(null);
  const seg = RISK_SEGMENTS.find(r => r.level === active);

  return (
    <div className="card bg-base-200 border border-base-300 rounded-xl p-6 space-y-4">
      <div className="flex rounded-xl overflow-hidden h-16 cursor-pointer select-none">
        {RISK_SEGMENTS.map(({ level }) => {
          const cfg = RISK_CONFIG[level];
          const isActive = active === level;
          return (
            <div
              key={level}
              className={`flex-1 flex flex-col items-center justify-center transition-all duration-200 ${
                isActive ? 'ring-2 ring-inset ring-white/30' : 'opacity-75 hover:opacity-100'
              }`}
              style={{ backgroundColor: cfg.bg, boxShadow: isActive ? `0 0 24px ${cfg.glow}` : undefined }}
              onClick={() => setActive(active === level ? null : level)}
            >
              <span className="text-white text-[10px] font-black uppercase tracking-wider drop-shadow">{cfg.label}</span>
              <span className="text-white/60 text-[9px] font-mono mt-0.5">
                {RISK_SEGMENTS.find(r => r.level === level)!.range}
              </span>
            </div>
          );
        })}
      </div>

      {seg ? (
        <div
          className="rounded-xl p-4 border animate-fade-in flex items-start gap-3"
          style={{ backgroundColor: RISK_CONFIG[seg.level].bg + '18', borderColor: RISK_CONFIG[seg.level].bg + '44' }}
        >
          <Badge risk={seg.level} size="md">{RISK_CONFIG[seg.level].label}</Badge>
          <div>
            <div className="font-mono text-sm mb-1" style={{ color: RISK_CONFIG[seg.level].bg }}>
              Tornado probability {seg.range}
            </div>
            <p className="text-sm text-base-content/60 leading-relaxed">{seg.desc}</p>
          </div>
        </div>
      ) : (
        <p className="text-xs text-base-content/30 text-center">Click any tier to see details</p>
      )}
    </div>
  );
}

// ─── page ─────────────────────────────────────────────────────────────────────

const STACK = [
  { icon: Brain,      color: 'text-purple-400', name: 'TensorFlow / Keras',     desc: 'Dual-branch neural network (ResNet50V2 + Dense). MC Dropout, GradientTape attribution.' },
  { icon: Map,        color: 'text-primary',    name: 'Leaflet / react-leaflet', desc: 'Interactive map, GeoJSON overlays, RainViewer radar tiles, SPC outlook.' },
  { icon: Zap,        color: 'text-warning',    name: 'Flask + FastAPI',         desc: 'Python backend. Flask routes wrapped by FastAPI/ASGI for uvicorn multi-worker support.' },
  { icon: Database,   color: 'text-success',    name: 'SQLite + Redis',          desc: 'SQLite for predictions, validations, SPC reports, labeled events. Redis for cache.' },
  { icon: Wind,       color: 'text-cyan-400',   name: 'Open-Meteo / HRRR',       desc: '12-feature weather vector: CAPE, SRH, shear, STP, SCP, lapse rate, temp, dewpoint, etc.' },
  { icon: Thermometer, color: 'text-orange-400', name: 'MetPy',                  desc: 'NOAA-backed meteorological Python library. Used for STP/SCP composite parameter calculation, skew-T thermodynamics, and storm-relative helicity derivations. Developed by Unidata.' },
  { icon: ShieldCheck, color: 'text-warning',   name: 'SPC Storm Reports',       desc: 'Daily CSV validation against Storm Prediction Center tornado reports. POD/FAR/CSI scoring.' },
];

const DATA_SOURCES = [
  { name: 'Open-Meteo',      desc: 'Hourly weather forecast data: CAPE, humidity, wind, temperature, lapse rate, precipitable water.' },
  { name: 'HRRR via Herbie', desc: 'High-Resolution Rapid Refresh model: upper-air profiles, storm-relative helicity, bulk shear.' },
  { name: 'NWS/NOAA API',    desc: 'Active weather alerts, tornado warnings and watches, county geometries.' },
  { name: 'RainViewer',      desc: 'Real-time radar tile cache (up to 2 hours of past frames). Used for radar overlay and sounding images.' },
  { name: 'SPC',             desc: 'Storm Prediction Center: daily tornado reports CSV, convective outlooks (Day 1/2/3 GeoJSON).' },
  { name: 'NEXRAD S3',       desc: 'AWS Open Data NEXRAD Level-3 products (N0Q reflectivity, N0S velocity) for sounding/hodograph.' },
];

export default function AboutPage() {
  const [contactModal, setContactModal] = useState<string | null>(null);

  return (
    <PageLayout className="max-w-4xl mx-auto px-4 py-12">
      <ContactModal
        open={!!contactModal}
        onClose={() => setContactModal(null)}
        subject={contactModal ?? 'Contact'}
      />

      {/* Hero */}
      <div className="text-center mb-16">
        <div className="w-16 h-16 rounded-2xl bg-blue-600/20 border border-blue-600/30 flex items-center justify-center mx-auto mb-4">
          <CloudLightning size={32} className="text-primary" />
        </div>
        <h1 className="text-4xl font-bold mb-3 bg-gradient-to-r from-blue-400 to-purple-400 bg-clip-text text-transparent">
          About CALM
        </h1>
        <p className="text-base-content/60 text-lg max-w-xl mx-auto">
          Climate Assessment &amp; Logging Monitor — an open-source machine-learning
          platform for tornado and severe weather prediction.
        </p>
        <div className="flex justify-center gap-3 mt-5 flex-wrap">
          {['Dual-Branch NN', 'MC Dropout', 'Auto-Validation', 'Continuous Retraining', 'Real-time SSE'].map(t => (
            <span key={t} className="badge badge-outline badge-sm text-base-content/50">{t}</span>
          ))}
        </div>
      </div>

      <Section title="What is CALM?">
        <div className="card bg-base-200 border border-base-300 rounded-xl p-6 text-base-content/70 leading-relaxed space-y-3 text-sm">
          <p>
            CALM is a full-stack severe weather monitoring application that combines deep learning
            with real-time meteorological data to estimate tornado formation probability across the
            continental United States.
          </p>
          <p>
            Every 5 minutes, the worker process scans a grid of high-priority geographic areas,
            fetches radar imagery and weather data for each point, and runs the dual-branch neural
            network to produce a tornado probability (0–100%) and risk level (Very Low → Extreme).
          </p>
          <p>
            Predictions are automatically validated the next day against official Storm Prediction
            Center tornado reports. Match criteria: within 48 km spatially and 2 hours temporally.
            Validation outcomes feed POD/FAR/CSI metrics and accumulate as labeled training data;
            a retrained model is promoted only after review, not automatically.
          </p>
        </div>
      </Section>

      <Section
        title="Neural Network Architecture"
        sub="Dual-branch model combining radar imagery and weather data. Click any node to explore."
      >
        <ArchitectureDiagram />
      </Section>

      <Section
        title="What-If Probability Simulator"
        sub="Adjust key atmospheric ingredients to see how the model responds. Mirrors production gates."
      >
        <WhatIfSimulator />
      </Section>

      <Section
        title="Weather Ingredients Explorer"
        sub="The six atmospheric parameters that drive the weather branch. Click any card for details."
      >
        <WeatherIngredients />
      </Section>

      <Section
        title="Prediction Pipeline"
        sub="From raw data ingestion to validated prediction. Click any step to expand."
      >
        <PredictionPipeline />
      </Section>

      <Section
        title="Risk Levels"
        sub="Each prediction maps to one of five tiers based on tornado probability. Click to explore."
      >
        <RiskGradient />
      </Section>

      <Section title="Technology Stack">
        <div className="grid sm:grid-cols-2 gap-4">
          {STACK.map(({ icon: Icon, color, name, desc }) => (
            <div key={name} className="card bg-base-200 border border-base-300 rounded-xl p-5 flex gap-4">
              <Icon size={22} className={`${color} flex-shrink-0 mt-0.5`} strokeWidth={1.5} />
              <div>
                <div className="font-semibold text-sm mb-1">{name}</div>
                <div className="text-xs text-base-content/40 leading-relaxed">{desc}</div>
              </div>
            </div>
          ))}
        </div>
      </Section>

      <Section title="Data Sources">
        <div className="card bg-base-200 border border-base-300 rounded-xl divide-y divide-base-300">
          {DATA_SOURCES.map(({ name, desc }) => (
            <div key={name} className="px-6 py-4 flex gap-4">
              <div className="font-medium text-sm text-base-content w-36 flex-shrink-0">{name}</div>
              <div className="text-sm text-base-content/40">{desc}</div>
            </div>
          ))}
        </div>
      </Section>

      <Section
        title="Bugs & Feedback"
        sub="Found something wrong? Have a feature idea? We want to hear it."
      >
        <div className="card bg-base-200 border border-base-300 rounded-xl overflow-hidden">
          <div className="grid sm:grid-cols-2 divide-y sm:divide-y-0 sm:divide-x divide-base-300">
            <div className="p-6 flex gap-4">
              <div className="w-9 h-9 rounded-lg bg-red-500/10 border border-red-500/20 flex items-center justify-center flex-shrink-0">
                <Bug size={16} className="text-red-400" />
              </div>
              <div>
                <div className="font-semibold text-sm text-base-content mb-1">Report a Bug</div>
                <p className="text-xs text-base-content/50 leading-relaxed mb-3">
                  Wrong prediction? Map not loading? Radar glitching? Let us know what happened
                  and what you expected to see.
                </p>
                <button
                  onClick={() => setContactModal('Bug Report')}
                  className="inline-flex items-center gap-1.5 text-xs font-semibold text-red-400 hover:text-red-300 transition-colors"
                >
                  <Mail size={12} />
                  support@calmweather.io
                </button>
              </div>
            </div>
            <div className="p-6 flex gap-4">
              <div className="w-9 h-9 rounded-lg bg-primary/10 border border-primary/20 flex items-center justify-center flex-shrink-0">
                <MessageSquare size={16} className="text-primary" />
              </div>
              <div>
                <div className="font-semibold text-sm text-base-content mb-1">Feature Requests & Feedback</div>
                <p className="text-xs text-base-content/50 leading-relaxed mb-3">
                  Have an idea for a new feature, or feedback on how CALM could be more useful?
                  We read every message.
                </p>
                <button
                  onClick={() => setContactModal('Feature Request & Feedback')}
                  className="inline-flex items-center gap-1.5 text-xs font-semibold text-primary hover:text-primary/80 transition-colors"
                >
                  <Mail size={12} />
                  support@calmweather.io
                </button>
              </div>
            </div>
          </div>
          <div className="border-t border-base-300 px-6 py-3 bg-base-300/30 flex items-center gap-2">
            <div className="w-1.5 h-1.5 rounded-full bg-green-400 animate-pulse" />
            <p className="text-[11px] text-base-content/40">
              We typically respond within 24–48 hours. For active weather emergencies always follow NWS guidance.
            </p>
          </div>
        </div>
      </Section>

      <div className="text-center mt-8 flex flex-wrap justify-center gap-3">
        <Link
          to="/tornado"
          className="inline-flex items-center gap-2 px-8 py-3.5 bg-primary hover:bg-primary/80 text-primary-content font-semibold rounded-xl transition-all text-sm"
        >
          <Map size={16} />
          Open the Live Map
        </Link>
        <button
          onClick={() => setContactModal('Contact Support')}
          className="inline-flex items-center gap-2 px-8 py-3.5 bg-base-200 hover:bg-base-300 border border-base-300 text-base-content/70 hover:text-base-content font-semibold rounded-xl transition-all text-sm"
        >
          <Mail size={16} />
          Contact Support
        </button>
      </div>

    </PageLayout>
  );
}
