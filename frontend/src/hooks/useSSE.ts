import { useEffect, useRef } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useToastStore } from '@/stores/toastStore';
import type { PredictionsResponse } from '@/api/types';

/**
 * Connects to the backend SSE stream.
 *
 * Handles three event types:
 *   - prediction   → toast for HIGH/EXTREME alerts
 *   - scan_start   → optimistically marks scan_complete=false so the scanning
 *                    spinner appears immediately without waiting for the next poll
 *   - scan_complete → invalidates the predictions query so clients refetch
 *                    the new results the moment the scan finishes
 *
 * Reconnects automatically on connection loss (exponential backoff, max 30s).
 */
export function useSSE() {
  const addToast   = useToastStore((s) => s.addToast);
  const queryClient = useQueryClient();
  const backoffRef  = useRef(1000);
  const timerRef    = useRef<ReturnType<typeof setTimeout> | null>(null);
  const esRef       = useRef<EventSource | null>(null);

  useEffect(() => {
    let cancelled = false;

    function connect() {
      if (cancelled) return;

      const es = new EventSource('/api/tornado/stream');
      esRef.current = es;

      // HIGH/EXTREME prediction alert → toast notification
      es.addEventListener('prediction', (e: MessageEvent) => {
        try {
          const data = JSON.parse(e.data);
          if (data.risk_level === 'high' || data.risk_level === 'extreme') {
            addToast({
              id:          String(data.id),
              risk_level:  data.risk_level,
              location:    data.location ?? `${Number(data.lat).toFixed(2)}°, ${Number(data.lon).toFixed(2)}°`,
              probability: data.probability ?? data.formation_chance ?? 0,
              lat:         data.lat,
              lon:         data.lon,
            });
          }
        } catch {
          // malformed SSE payload — ignore
        }
      });

      // Scan started → flip scan_complete to false immediately so the
      // scanning spinner shows without waiting for the next poll cycle.
      es.addEventListener('scan_start', () => {
        queryClient.setQueryData<PredictionsResponse>(['predictions'], (old) =>
          old ? { ...old, scan_complete: false } : old
        );
      });

      // Scan finished → pull fresh predictions right now instead of waiting
      // for the next poll interval (which could be up to 60s away).
      es.addEventListener('scan_complete', () => {
        queryClient.invalidateQueries({ queryKey: ['predictions'] });
      });

      es.addEventListener('open', () => {
        backoffRef.current = 1000; // reset backoff on successful connect
      });

      es.addEventListener('error', () => {
        es.close();
        if (!cancelled) {
          const delay = backoffRef.current;
          backoffRef.current = Math.min(backoffRef.current * 2, 30_000);
          timerRef.current = setTimeout(connect, delay);
        }
      });
    }

    connect();

    return () => {
      cancelled = true;
      esRef.current?.close();
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, [addToast, queryClient]);
}
