import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Brain, Wind, CloudLightning, Database, ShieldCheck,
  ChevronDown, ChevronUp, ArrowLeft,
} from 'lucide-react';

const APP_STORE_URL = 'https://apps.apple.com/app/calm-weather/id0000000000';
const PLAY_STORE_URL = 'https://play.google.com/store/apps/details?id=io.calmweather.app';

function Accordion({ title, icon: Icon, color, children }: {
  title: string;
  icon: React.ElementType;
  color: string;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="border border-[#1e2a3a] rounded-2xl overflow-hidden mb-3">
      <button
        className="w-full flex items-center justify-between px-4 py-4 bg-[#1a2535] active:opacity-80"
        onClick={() => setOpen(o => !o)}
      >
        <div className="flex items-center gap-3">
          <div className={`w-8 h-8 rounded-lg flex items-center justify-center`} style={{ backgroundColor: color + '22' }}>
            <Icon size={16} style={{ color }} />
          </div>
          <span className="text-sm font-700 text-white font-semibold">{title}</span>
        </div>
        {open ? <ChevronUp size={16} className="text-gray-500" /> : <ChevronDown size={16} className="text-gray-500" />}
      </button>
      {open && (
        <div className="bg-[#111d2b] px-4 py-4 text-sm text-gray-400 leading-relaxed space-y-3">
          {children}
        </div>
      )}
    </div>
  );
}

function Pill({ children }: { children: React.ReactNode }) {
  return (
    <span className="inline-block bg-[#0f1923] border border-[#1e2a3a] text-gray-400 text-xs font-medium px-2.5 py-1 rounded-full mr-1.5 mb-1.5">
      {children}
    </span>
  );
}

function RiskRow({ color, label, range, desc }: { color: string; label: string; range: string; desc: string }) {
  return (
    <div className="flex items-center gap-3 py-2 border-b border-[#1e2a3a] last:border-0">
      <span className="w-2 h-2 rounded-full flex-shrink-0" style={{ backgroundColor: color }} />
      <span className="text-xs font-bold text-white w-20 flex-shrink-0">{label}</span>
      <span className="text-xs text-gray-500 w-14 flex-shrink-0 font-mono">{range}</span>
      <span className="text-xs text-gray-500">{desc}</span>
    </div>
  );
}

export default function MobileAboutPage() {
  return (
    <div className="min-h-screen bg-[#0f1923] px-4 py-6 font-sans">
      {/* Back */}
      <Link to="/" className="flex items-center gap-2 text-blue-400 text-sm mb-6">
        <ArrowLeft size={16} /> Back
      </Link>

      {/* Header */}
      <div className="mb-8">
        <h1 className="text-3xl font-black text-white mb-1">About CALM</h1>
        <p className="text-sm text-gray-500 leading-relaxed">
          CALM (Climate Assessment & Logging Monitor) is an experimental machine-learning
          system that predicts tornado formation probability in real time using radar imagery
          and atmospheric data.
        </p>
      </div>

      {/* How it works */}
      <h2 className="text-xs font-bold text-gray-600 uppercase tracking-widest mb-3">How It Works</h2>

      <Accordion title="Radar CNN — ResNet50V2" icon={Brain} color="#3b82f6">
        <p>
          For each prediction point, CALM fetches the latest radar reflectivity image from
          RainViewer or NEXRAD Level-3. The image is resized to 224×224 pixels and fed into
          a ResNet50V2 network pre-trained on ImageNet, fine-tuned to recognize tornado-related
          radar patterns like hook echoes, bow echoes, and supercell structures.
        </p>
        <div className="flex flex-wrap mt-2">
          <Pill>224×224×3 input</Pill>
          <Pill>ResNet50V2</Pill>
          <Pill>512-dim output</Pill>
          <Pill>NEXRAD L3 fallback</Pill>
        </div>
      </Accordion>

      <Accordion title="Atmospheric Data — 12 Features" icon={Wind} color="#a78bfa">
        <p>
          Alongside the radar image, CALM pulls 12 atmospheric measurements from Open-Meteo
          and HRRR model data, including CAPE, wind shear, storm-relative helicity, temperature,
          dewpoint, and composite indices like STP and SCP.
        </p>
        <div className="flex flex-wrap mt-2">
          <Pill>CAPE (J/kg)</Pill>
          <Pill>SRH 0-1km</Pill>
          <Pill>Bulk Shear 0-6km</Pill>
          <Pill>STP composite</Pill>
          <Pill>SCP composite</Pill>
          <Pill>Dewpoint</Pill>
          <Pill>Lapse Rate</Pill>
          <Pill>Precipitable Water</Pill>
        </div>
      </Accordion>

      <Accordion title="Fusion + MC Dropout" icon={Brain} color="#34d399">
        <p>
          The 512-dim radar embedding and 12-dim weather embedding are concatenated and passed
          through dense layers. CALM runs 15 forward passes with Monte Carlo Dropout active at
          inference — the spread of outputs gives an uncertainty estimate alongside the prediction.
        </p>
        <div className="bg-[#0f1923] rounded-xl p-3 font-mono text-xs text-gray-500 space-y-1 mt-2">
          <div>samples = [model(x, training=True) for _ in range(15)]</div>
          <div>prob = mean(samples)   # point estimate</div>
          <div>p10, p90 = percentile(samples, [10, 90])</div>
        </div>
      </Accordion>

      <Accordion title="Risk Levels" icon={CloudLightning} color="#f97316">
        <div className="mt-1">
          <RiskRow color="#9ca3af" label="Very Low"  range="< 40%"   desc="No action needed" />
          <RiskRow color="#4ade80" label="Low"       range="40–59%"  desc="Monitor trends" />
          <RiskRow color="#facc15" label="Moderate"  range="60–74%"  desc="Elevated threat" />
          <RiskRow color="#f97316" label="High"      range="75–92%"  desc="Serious tornado threat" />
          <RiskRow color="#DC2626" label="Extreme"   range="≥ 92%"   desc="Active outbreak" />
        </div>
      </Accordion>

      <Accordion title="Validation — SPC Ground Truth" icon={ShieldCheck} color="#f87171">
        <p>
          Every prediction is automatically validated against SPC (Storm Prediction Center) storm
          reports. CALM continuously tracks probability of detection (POD), false alarm ratio (FAR),
          and critical success index (CSI) and retrains on new data via an automated pipeline.
        </p>
        <div className="flex flex-wrap mt-2">
          <Pill>POD</Pill>
          <Pill>FAR</Pill>
          <Pill>CSI</Pill>
          <Pill>Auto-retrain</Pill>
          <Pill>SPC storm reports</Pill>
        </div>
      </Accordion>

      <Accordion title="Data Sources" icon={Database} color="#60a5fa">
        <div className="space-y-2">
          {[
            ['RainViewer', 'Radar tile imagery for map overlay'],
            ['NEXRAD Level-3', 'Radar reflectivity via AWS S3 / THREDDS'],
            ['HRRR (Herbie)', 'High-res atmospheric model data'],
            ['Open-Meteo', 'CAPE, wind, temperature, dewpoint'],
            ['NWS / NOAA', 'Active tornado warnings and watches'],
            ['SPC', 'Ground-truth storm reports for validation'],
          ].map(([name, desc]) => (
            <div key={name} className="flex gap-2">
              <span className="text-blue-400 font-semibold text-xs w-28 flex-shrink-0">{name}</span>
              <span className="text-xs text-gray-500">{desc}</span>
            </div>
          ))}
        </div>
      </Accordion>

      {/* Disclaimer */}
      <div className="bg-[#1a2535] border border-[#1e2a3a] rounded-2xl p-4 my-6">
        <p className="text-xs text-gray-500 leading-relaxed">
          <span className="text-amber-400 font-bold">⚠️ Research Tool</span>
          {' '}CALM is an experimental ML research platform and is not a substitute
          for official NWS warnings. Always rely on official severe weather sources for
          life-safety decisions.
        </p>
      </div>

      {/* Download CTA */}
      <h2 className="text-xs font-bold text-gray-600 uppercase tracking-widest mb-3">Get the App</h2>
      <div className="flex flex-col gap-3 mb-8">
        <a
          href={APP_STORE_URL}
          target="_blank"
          rel="noopener noreferrer"
          className="flex items-center justify-center gap-3 bg-white text-black rounded-2xl py-3.5 px-6 font-semibold text-base active:opacity-80"
        >
          <svg viewBox="0 0 24 24" className="w-5 h-5 fill-current flex-shrink-0">
            <path d="M18.71 19.5c-.83 1.24-1.71 2.45-3.05 2.47-1.34.03-1.77-.79-3.29-.79-1.53 0-2 .77-3.27.82-1.31.05-2.3-1.32-3.14-2.53C4.25 17 2.94 12.45 4.7 9.39c.87-1.52 2.43-2.48 4.12-2.51 1.28-.02 2.5.87 3.29.87.78 0 2.26-1.07 3.8-.91.65.03 2.47.26 3.64 1.98-.09.06-2.17 1.28-2.15 3.81.03 3.02 2.65 4.03 2.68 4.04-.03.07-.42 1.44-1.38 2.83M13 3.5c.73-.83 1.94-1.46 2.94-1.5.13 1.17-.34 2.35-1.04 3.19-.69.85-1.83 1.51-2.95 1.42-.15-1.15.41-2.35 1.05-3.11z"/>
          </svg>
          Download on the App Store
        </a>
        <a
          href={PLAY_STORE_URL}
          target="_blank"
          rel="noopener noreferrer"
          className="flex items-center justify-center gap-3 bg-[#1a2535] text-white border border-[#1e2a3a] rounded-2xl py-3.5 px-6 font-semibold text-base active:opacity-80"
        >
          <svg viewBox="0 0 24 24" className="w-5 h-5 fill-current flex-shrink-0">
            <path d="M3.18 23.76c.3.17.64.22.99.16l12.6-7.28-2.76-2.76-10.83 9.88zm-1.5-20.7C1.45 3.4 1.27 3.85 1.27 4.4v15.2c0 .55.18 1 .47 1.34l.07.07 8.52-8.52v-.2L1.68 3.06zm15.06 10.4-2.84-2.84-2.84 2.84 2.84 2.84 2.84-2.84zm1.6-9.38L6.74.8c-.35-.2-.72-.24-1.03-.1L16.34 11.34l2.76-2.76c.47-.47.47-1.23-.76-1.5z"/>
          </svg>
          Get it on Google Play
        </a>
      </div>

      <p className="text-center text-xs text-gray-700 pb-8">
        © {new Date().getFullYear()} CALM Weather · support@calmweather.io
      </p>
    </div>
  );
}
