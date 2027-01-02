import { useState } from 'react';
import { AlertTriangle, X } from 'lucide-react';
import { usePredictions } from '@/hooks/useQueries';

export function MaintenanceBanner() {
  const { data } = usePredictions();
  const [dismissed, setDismissed] = useState(false);

  const msg = (data as { maintenance_banner?: string } | undefined)?.maintenance_banner;
  if (!msg || dismissed) return null;

  return (
    <div className="absolute top-0 left-0 right-0 z-[500] pointer-events-auto">
      <div className="flex items-center gap-3 bg-yellow-500/95 backdrop-blur-sm px-4 py-2.5 shadow-lg">
        <AlertTriangle size={16} className="text-yellow-900 flex-shrink-0" />
        <span className="text-yellow-900 text-sm font-medium flex-1 text-center">
          {msg}
        </span>
        <button
          onClick={() => setDismissed(true)}
          className="text-yellow-900/70 hover:text-yellow-900 flex-shrink-0"
          title="Dismiss"
        >
          <X size={16} />
        </button>
      </div>
    </div>
  );
}
