import React from 'react';
import { Link } from 'react-router-dom';


const CAPS = [
  'ResNet50V2 radar CNN',
  'MC Dropout uncertainty',
  'CAPE · SRH · STP · SCP',
  'SPC auto-validation',
  'NEXRAD Level-3 imagery',
  'HRRR + Open-Meteo data',
];

export default function MobileLanding() {
  return (
    <div className="min-h-screen bg-[#0f1923] flex flex-col px-5 py-8 font-sans">

      {/* Hero */}
      <div className="flex-1 flex flex-col justify-center">
        <div className="flex items-center gap-2 mb-5">
          <span className="w-2 h-2 rounded-full bg-green-400 animate-pulse" />
          <span className="text-xs font-bold text-green-400 tracking-wide uppercase">Real-time Predictions Active</span>
        </div>

        <h1 className="text-6xl font-black text-white tracking-tight leading-none mb-1">CALM</h1>
        <p className="text-2xl font-bold text-blue-400 mb-4 leading-tight">
          Climate Assessment<br />& Logging Monitor
        </p>
        <p className="text-sm text-gray-500 leading-relaxed mb-8">
          Machine-learning tornado prediction with real-time radar,
          NWS alerts, and continuous validation against SPC storm reports.
          Please access on desktop for the full experience. Mobile support is coming soon! 
        </p>

        {/* Mobile app coming soon notice */}
        <div className="flex flex-col gap-3 mb-8">
          <div className="flex items-center gap-3 bg-[#1a2535] border border-[#1e2a3a] rounded-2xl py-4 px-5">
            <div className="w-8 h-8 rounded-full bg-blue-500/20 flex items-center justify-center flex-shrink-0">
              <svg viewBox="0 0 24 24" className="w-4 h-4 fill-blue-400">
                <path d="M17 2H7C5.9 2 5 2.9 5 4v16c0 1.1.9 2 2 2h10c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2zm0 14H7V4h10v12zm-5 4c-.55 0-1-.45-1-1s.45-1 1-1 1 .45 1 1-.45 1-1 1z"/>
              </svg>
            </div>
            <div>
              <p className="text-sm font-semibold text-white">Mobile app coming soon</p>
              <p className="text-xs text-gray-400 mt-0.5">iOS &amp; Android releases planned. For now, open CALM on a desktop or tablet for the full experience.</p>
            </div>
          </div>
        </div>

        {/* Capability pills */}
        <div className="flex flex-wrap gap-2 mb-8">
          {CAPS.map((c) => (
            <span key={c} className="bg-[#1a2535] border border-[#1e2a3a] text-gray-400 text-xs font-medium px-3 py-1.5 rounded-full">
              {c}
            </span>
          ))}
        </div>

        {/* About link */}
        <Link
          to="/about"
          className="text-center text-sm text-blue-400 underline underline-offset-2"
        >
          Learn more about CALM →
        </Link>
      </div>

      {/* Footer */}
      <p className="text-center text-xs text-gray-700 mt-8 leading-relaxed">
        CALM is an experimental ML research tool. Always rely on official NWS
        warnings for life-safety decisions.
      </p>
    </div>
  );
}
