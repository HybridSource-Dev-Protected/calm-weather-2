import React, { memo, useState } from 'react';
import { AlertTriangle, ExternalLink, Clock } from 'lucide-react';
import type { Alert } from '@/api/types';
import { formatTimestamp } from '@/utils/format';

interface AlertCardProps {
  alert: Alert;
}

function getAlertColor(event: string): { bg: string; border: string; text: string; icon: string } {
  const lower = event.toLowerCase();
  if (lower.includes('tornado warning')) {
    return { bg: '#7f1d1d', border: '#991b1b', text: '#fca5a5', icon: '#ef4444' };
  }
  if (lower.includes('tornado watch')) {
    return { bg: '#78350f', border: '#92400e', text: '#fcd34d', icon: '#f59e0b' };
  }
  if (lower.includes('severe thunderstorm warning')) {
    return { bg: '#713f12', border: '#854d0e', text: '#fde68a', icon: '#f59e0b' };
  }
  if (lower.includes('flash flood')) {
    return { bg: '#1e3a5f', border: '#1e40af', text: '#93c5fd', icon: '#60a5fa' };
  }
  return { bg: '#1f2937', border: '#374151', text: '#d1d5db', icon: '#9ca3af' };
}

export const AlertCard = memo(function AlertCard({ alert }: AlertCardProps) {
  const [expanded, setExpanded] = useState(false);
  const colors = getAlertColor(alert.event);

  return (
    <div
      className={`collapse collapse-arrow border overflow-hidden rounded-xl ${expanded ? 'collapse-open' : ''}`}
      style={{ borderColor: colors.border, backgroundColor: `${colors.bg}33` }}
    >
      <div
        className="collapse-title p-0 min-h-0"
        onClick={() => setExpanded(!expanded)}
      >
        <div className="p-3 flex items-start gap-2.5">
          <AlertTriangle
            size={16}
            className="flex-shrink-0 mt-0.5"
            style={{ color: colors.icon }}
          />
          <div className="flex-1 min-w-0">
            <div
              className="text-xs font-bold uppercase tracking-wide mb-0.5"
              style={{ color: colors.text }}
            >
              {alert.event}
            </div>
            <div className="text-xs text-base-content/70 line-clamp-2 leading-snug">
              {alert.headline}
            </div>
            <div className="text-[10px] text-base-content/40 mt-1 truncate">{alert.area}</div>
            <div className="flex items-center gap-1 text-[10px] text-base-content/40 mt-1">
              <Clock size={9} />
              <span>Until {formatTimestamp(alert.expires)}</span>
            </div>
          </div>
        </div>
      </div>

      <div className="collapse-content px-0 pb-0">
        <div
          className="px-3 pb-3 border-t"
          style={{ borderColor: `${colors.border}66` }}
        >
          {alert.description && (
            <p className="text-xs text-base-content/70 mt-2 leading-relaxed whitespace-pre-wrap max-h-40 overflow-y-auto">
              {alert.description}
            </p>
          )}

          <div className="grid grid-cols-3 gap-2 mt-3">
            <div>
              <div className="text-[9px] text-base-content/40 uppercase">Severity</div>
              <div className="text-[11px] text-base-content/70 font-medium">{alert.severity}</div>
            </div>
            <div>
              <div className="text-[9px] text-base-content/40 uppercase">Certainty</div>
              <div className="text-[11px] text-base-content/70 font-medium">{alert.certainty}</div>
            </div>
            <div>
              <div className="text-[9px] text-base-content/40 uppercase">Urgency</div>
              <div className="text-[11px] text-base-content/70 font-medium">{alert.urgency}</div>
            </div>
          </div>

          {alert.onset && (
            <div className="mt-2 text-[10px] text-base-content/40">
              Onset: {formatTimestamp(alert.onset)}
            </div>
          )}

          {alert.nws_url && (
            <a
              href={alert.nws_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 mt-2 text-[11px] text-info hover:text-info/80 transition-colors"
              onClick={(e) => e.stopPropagation()}
            >
              <ExternalLink size={11} />
              View on NWS
            </a>
          )}
        </div>
      </div>
    </div>
  );
});
