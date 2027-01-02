import { useState, useEffect } from 'react';
import { MousePointerClick, Layers, BarChart2, AlertCircle, ChevronRight, ChevronLeft, X, Map } from 'lucide-react';
import { useUIStore } from '@/stores/uiStore';

const STORAGE_KEY = 'calm_map_tour_seen';

interface Step {
  icon: React.ReactNode;
  title: string;
  description: string;
  highlight?: string; // optional label shown in a pill under the description
}

const STEPS: Step[] = [
  {
    icon: <MousePointerClick size={28} className="text-blue-400" />,
    title: 'Click Anywhere on the Map',
    description:
      'Tap any point on the map to pull live atmospheric data for that location. CALM fetches CAPE, helicity, wind shear, lapse rate, STP, SCP, and more — the same ingredients our AI evaluates when assessing tornado risk.',
    highlight: 'Environmental Panel → Indices tab',
  },
  {
    icon: <Layers size={28} className="text-purple-400" />,
    title: 'Radar, SRV & Hodograph',
    description:
      'After clicking a location, use the tabs in the Environmental Panel to view the nearest NEXRAD radar reflectivity, Storm-Relative Velocity (SRV) for rotation detection, wind hodograph for shear profile, and atmospheric sounding.',
    highlight: 'Environmental Panel → NEXRAD / SRV / Hodograph / Sounding tabs',
  },
  {
    icon: <AlertCircle size={28} className="text-yellow-400" />,
    title: 'Prediction Markers',
    description:
      'Colored markers on the map represent active CALM predictions. Click any marker to open its full prediction card — showing risk level, probability, atmospheric ingredients, and the NWS warning status if one has been issued.',
    highlight: 'Red = Extreme  ·  Orange = High  ·  Yellow = Moderate',
  },
  {
    icon: <Map size={28} className="text-green-400" />,
    title: 'Map Controls',
    description:
      'Use the controls in the top-right corner of the map to toggle radar overlay, SPC outlooks, storm tracks, and heatmap layers. The time range slider lets you replay predictions from the last 24–48 hours.',
    highlight: 'Top-right corner of the map',
  },
  {
    icon: <BarChart2 size={28} className="text-primary" />,
    title: 'Dashboard & Sidebar',
    description:
      'The sidebar shows your active prediction list and watch zones. Click "Dashboard" at the bottom to open accuracy metrics and recent model performance. Predictions update automatically every few minutes.',
    highlight: 'Sidebar (left)  ·  Dashboard button (bottom bar)',
  },
];

export function MapTourModal() {
  const tourOpen   = useUIStore((s) => s.tourOpen);
  const setTourOpen = useUIStore((s) => s.setTourOpen);
  const [step, setStep] = useState(0);

  // Auto-show on first visit
  useEffect(() => {
    if (!localStorage.getItem(STORAGE_KEY)) {
      setTourOpen(true);
    }
  }, []);

  // Reset to step 0 whenever the modal opens
  useEffect(() => {
    if (tourOpen) setStep(0);
  }, [tourOpen]);

  function close() {
    localStorage.setItem(STORAGE_KEY, '1');
    setTourOpen(false);
  }

  const open = tourOpen;

  function next() {
    if (step < STEPS.length - 1) setStep(s => s + 1);
    else close();
  }

  function prev() {
    setStep(s => Math.max(0, s - 1));
  }

  if (!open) return null;

  const current = STEPS[step];
  const isLast  = step === STEPS.length - 1;

  return (
    <div className="fixed inset-0 z-[1500] flex items-center justify-center p-4 pointer-events-none">
      {/* Semi-transparent backdrop — still lets map render beneath */}
      <div className="absolute inset-0 bg-black/60 backdrop-blur-sm pointer-events-auto" />

      <div className="relative w-full max-w-md pointer-events-auto">
        {/* Card */}
        <div className="bg-base-200 border border-base-300 rounded-2xl shadow-2xl overflow-hidden max-h-[90vh] flex flex-col">
          {/* Progress bar */}
          <div className="h-1 bg-base-300">
            <div
              className="h-full bg-primary transition-all duration-300"
              style={{ width: `${((step + 1) / STEPS.length) * 100}%` }}
            />
          </div>

          <div className="px-7 py-6 overflow-y-auto flex-1">
            {/* Close */}
            <button
              onClick={close}
              className="absolute top-4 right-4 btn btn-xs btn-ghost btn-circle text-base-content/40 hover:text-base-content"
              aria-label="Skip tour"
            >
              <X size={14} />
            </button>

            {/* Step counter */}
            <p className="text-[11px] text-base-content/40 font-medium mb-4 tracking-wide uppercase">
              Step {step + 1} of {STEPS.length}
            </p>

            {/* Icon + title */}
            <div className="flex items-center gap-4 mb-4">
              <div className="flex-shrink-0 w-12 h-12 rounded-xl bg-base-300/60 flex items-center justify-center">
                {current.icon}
              </div>
              <h2 className="text-base font-bold text-base-content leading-snug">
                {current.title}
              </h2>
            </div>

            {/* Description */}
            <p className="text-sm text-base-content/70 leading-relaxed mb-4">
              {current.description}
            </p>

            {/* Highlight pill */}
            {current.highlight && (
              <div className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-primary/10 border border-primary/20 mb-5">
                <span className="text-[11px] font-semibold text-primary">{current.highlight}</span>
              </div>
            )}

            {/* Navigation */}
            <div className="flex items-center justify-between mt-2">
              <button
                onClick={prev}
                disabled={step === 0}
                className="btn btn-sm btn-ghost gap-1 disabled:opacity-30"
              >
                <ChevronLeft size={15} />
                Back
              </button>

              {/* Dot indicators */}
              <div className="flex gap-1.5">
                {STEPS.map((_, i) => (
                  <button
                    key={i}
                    onClick={() => setStep(i)}
                    className={`w-1.5 h-1.5 rounded-full transition-all ${
                      i === step ? 'bg-primary w-4' : 'bg-base-content/20'
                    }`}
                  />
                ))}
              </div>

              <button
                onClick={next}
                className={`btn btn-sm gap-1 ${isLast ? 'btn-primary' : 'btn-ghost'}`}
              >
                {isLast ? 'Get Started' : 'Next'}
                {!isLast && <ChevronRight size={15} />}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
