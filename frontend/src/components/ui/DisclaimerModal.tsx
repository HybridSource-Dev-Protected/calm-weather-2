import { useState, useEffect } from 'react';
import { AlertTriangle, ShieldAlert, ExternalLink } from 'lucide-react';
import { Link } from 'react-router-dom';

const STORAGE_KEY = 'calm_disclaimer_v2_accepted';

export function DisclaimerModal() {
  const [open, setOpen] = useState(false);
  const [checked, setChecked] = useState(false);

  useEffect(() => {
    if (!localStorage.getItem(STORAGE_KEY)) {
      setOpen(true);
    }
  }, []);

  function accept() {
    if (!checked) return;
    localStorage.setItem(STORAGE_KEY, Date.now().toString());
    setOpen(false);
  }

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-[2000] flex items-center justify-center p-4">
      <div className="absolute inset-0 bg-black/85 backdrop-blur-sm" />

      <div className="relative w-full max-w-lg bg-base-200 border border-base-300 rounded-2xl shadow-2xl overflow-hidden max-h-[92vh] flex flex-col">
        {/* Top accent */}
        <div className="h-1 w-full bg-gradient-to-r from-yellow-500 via-orange-400 to-red-500 flex-shrink-0" />

        <div className="px-6 py-5 overflow-y-auto flex-1 space-y-4">
          {/* Header */}
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-full bg-yellow-500/15 flex items-center justify-center flex-shrink-0">
              <AlertTriangle size={20} className="text-yellow-400" />
            </div>
            <div>
              <h2 className="text-lg font-bold text-base-content">Important Safety Disclaimer</h2>
              <p className="text-xs text-base-content/40">Read carefully before continuing</p>
            </div>
          </div>

          {/* Life-safety warning box */}
          <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 flex gap-2.5">
            <ShieldAlert size={16} className="text-red-400 flex-shrink-0 mt-0.5" />
            <p className="text-xs text-red-300 leading-relaxed">
              <strong>CALM is NOT an official weather warning service.</strong> Always follow{' '}
              <a
                href="https://www.weather.gov"
                target="_blank"
                rel="noopener noreferrer"
                className="underline underline-offset-2 inline-flex items-center gap-0.5"
              >
                National Weather Service <ExternalLink size={10} />
              </a>{' '}
              warnings, NOAA Weather Radio, and local emergency management for all
              life-safety decisions.
            </p>
          </div>

          {/* Points */}
          <div className="space-y-3 text-sm text-base-content/75 leading-relaxed">
            <Item icon="🧪" title="Experimental AI system">
              CALM's machine learning models are actively trained and refined. Predictions are
              probabilistic estimates — not official forecasts.
            </Item>
            <Item icon="⚠️" title="False positives and misses occur">
              CALM may alert in areas with no tornado, and may miss events that do occur.
              Never rely on it exclusively.
            </Item>
            <Item icon="🚨" title="No liability for damages">
              CALM and its developers accept <strong>no responsibility</strong> for any injury,
              death, property damage, or loss arising from use or non-use of this platform.
              You use CALM entirely at your own risk.
            </Item>
            <Item icon="🛡️" title="Supplemental tool only">
              CALM is designed to supplement — never replace — official NWS tornado warnings,
              Wireless Emergency Alerts (WEA), and shelter-in-place guidance from local authorities.
            </Item>
          </div>

          {/* Divider */}
          <div className="border-t border-base-300" />

          {/* Checkbox acknowledgement */}
          <label className="flex items-start gap-3 cursor-pointer group">
            <input
              type="checkbox"
              className="checkbox checkbox-warning checkbox-sm mt-0.5 flex-shrink-0"
              checked={checked}
              onChange={(e) => setChecked(e.target.checked)}
            />
            <span className="text-xs text-base-content/60 leading-relaxed group-hover:text-base-content/80 transition-colors">
              I understand that CALM is an experimental research tool, not an official warning
              service, and I will not rely on it exclusively for emergency decisions. I accept
              full responsibility for my use of this platform and agree to the{' '}
              <Link
                to="/terms"
                className="text-blue-400 underline underline-offset-2"
                onClick={() => {
                  localStorage.setItem(STORAGE_KEY, Date.now().toString());
                  setOpen(false);
                }}
              >
                Terms of Use &amp; Disclaimer
              </Link>
              .
            </span>
          </label>

          {/* Accept button */}
          <button
            onClick={accept}
            disabled={!checked}
            className={`btn w-full font-semibold transition-all ${
              checked
                ? 'btn-warning'
                : 'btn-disabled opacity-40 cursor-not-allowed'
            }`}
          >
            I Understand — Continue to CALM
          </button>

          <p className="text-[10px] text-base-content/25 text-center">
            This acknowledgement is saved in your browser. You won't see it again unless you clear site data.
          </p>
        </div>
      </div>
    </div>
  );
}

function Item({ icon, title, children }: { icon: string; title: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-2.5">
      <span className="text-base flex-shrink-0 leading-tight">{icon}</span>
      <p>
        <span className="font-semibold text-base-content">{title} — </span>
        {children}
      </p>
    </div>
  );
}
