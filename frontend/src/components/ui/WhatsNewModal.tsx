import { useState, useEffect } from 'react';
import { Sparkles, X, Zap, Clock, ScanSearch, ShieldCheck } from 'lucide-react';

// Bump this string whenever you add new features — users who have already seen
// the previous version will see the modal once more with the updated content.
const WHATS_NEW_VERSION = '2025-04-11-v1';
const STORAGE_KEY = `calm_whats_new_${WHATS_NEW_VERSION}`;
const DISCLAIMER_KEY = 'calm_disclaimer_v2_accepted';

const FEATURES: Array<{
  icon: React.ReactNode;
  title: string;
  description: string;
}> = [
  {
    icon: <Zap size={16} className="text-yellow-400" />,
    title: 'SVR-triggered instant scan',
    description:
      'When NWS issues a new Severe Thunderstorm Warning, CALM immediately runs an extra ML scan on that location — no more waiting up to 5 minutes.',
  },
  {
    icon: <Clock size={16} className="text-slate-400" />,
    title: 'Extended alert indicator',
    description:
      'Predictions active for over 2 hours now show an "Extended" badge so you know it\'s a persistent environment, not a fresh imminent threat. Alerts automatically expire and reissue after 3 hours.',
  },
  {
    icon: <ScanSearch size={16} className="text-primary" />,
    title: 'Atmosphere inspector',
    description:
      'Hover over any area on the map with the inspector tool enabled to see live CAPE, SRH, wind shear, STP, and SCP values in a floating panel.',
  },
  {
    icon: <ShieldCheck size={16} className="text-green-400" />,
    title: 'Smarter false-positive gates',
    description:
      'New rotation gates prevent high-CAPE / low-shear Gulf Coast environments from triggering HIGH risk predictions when helicity and STP don\'t support it.',
  },
];

export function WhatsNewModal() {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    // Only show after disclaimer has been accepted, and only once per version
    const disclaimerAccepted = !!localStorage.getItem(DISCLAIMER_KEY);
    const alreadySeen = !!localStorage.getItem(STORAGE_KEY);
    if (disclaimerAccepted && !alreadySeen) {
      // Small delay so it doesn't compete with the disclaimer on first visit
      const t = setTimeout(() => setOpen(true), 400);
      return () => clearTimeout(t);
    }
  }, []);

  function dismiss() {
    localStorage.setItem(STORAGE_KEY, Date.now().toString());
    setOpen(false);
  }

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-[1900] flex items-center justify-center p-4">
      <div className="absolute inset-0 bg-black/70 backdrop-blur-sm" onClick={dismiss} />

      <div className="relative w-full max-w-md bg-base-200 border border-base-300 rounded-2xl shadow-2xl overflow-hidden">
        {/* Top accent */}
        <div className="h-1 w-full bg-gradient-to-r from-primary via-blue-400 to-cyan-400 flex-shrink-0" />

        <div className="px-6 py-5 space-y-4">
          {/* Header */}
          <div className="flex items-start justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="w-10 h-10 rounded-full bg-primary/15 border border-primary/30 flex items-center justify-center flex-shrink-0">
                <Sparkles size={18} className="text-primary" />
              </div>
              <div>
                <h2 className="text-base font-bold text-base-content">What's New in CALM</h2>
                <p className="text-xs text-base-content/40">Latest improvements</p>
              </div>
            </div>
            <button
              onClick={dismiss}
              className="btn btn-ghost btn-sm btn-circle text-base-content/40 hover:text-base-content"
            >
              <X size={16} />
            </button>
          </div>

          {/* Feature list */}
          <div className="space-y-3">
            {FEATURES.map((f, i) => (
              <div key={i} className="flex gap-3 p-3 rounded-lg bg-base-300/60 border border-base-300">
                <div className="w-7 h-7 rounded-md bg-base-200 flex items-center justify-center flex-shrink-0 mt-0.5">
                  {f.icon}
                </div>
                <div>
                  <div className="text-sm font-semibold text-base-content mb-0.5">{f.title}</div>
                  <div className="text-xs text-base-content/55 leading-relaxed">{f.description}</div>
                </div>
              </div>
            ))}
          </div>

          {/* Dismiss */}
          <button onClick={dismiss} className="btn btn-primary btn-sm w-full font-semibold">
            Got it — let's go
          </button>

          <p className="text-[10px] text-base-content/25 text-center">
            You won't see this again until the next update.
          </p>
        </div>
      </div>
    </div>
  );
}
