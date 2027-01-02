import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '@/api/client';
import type { HistoryFilters } from '@/api/client';

export function usePredictions() {
  const queryClient = useQueryClient();
  return useQuery({
    queryKey: ['predictions'],
    queryFn: () => api.predictions(),
    // Keep showing the previous predictions while a refetch is in flight.
    // Without this, a scan cycle that returns [] causes all markers to disappear
    // for the duration of the next fetch.
    placeholderData: (prev) => prev,
    refetchInterval: (query) => {
      const data = query.state.data;
      // Always poll quickly while a scan cycle is running so we catch
      // the transition to "all clear" or "new predictions" promptly.
      if (data?.scan_complete === false) return 30 * 1000;
      // Poll every 30s when there are active tornado or SVR warnings
      const alertsData = queryClient.getQueryData<{ alerts: Array<{ event: string }> }>(['alerts']);
      const hasActiveWarning = alertsData?.alerts?.some(
        (a) => a.event === 'Tornado Warning' || a.event === 'Severe Thunderstorm Warning'
      );
      if (hasActiveWarning) return 30 * 1000;
      // Poll every 60s when predictions are active — storms evolve quickly
      // and we need to catch dissipation within a reasonable window.
      const hasML = data?.predictions.some((p) => p.is_ml_prediction);
      if (hasML) return 60 * 1000;
      // No predictions, no scan running — poll every 30s to detect the
      // next scan cycle starting.
      return 30 * 1000;
    },
    select: (data) => ({
      ...data,
      predictions: [...data.predictions].sort(
        (a, b) => b.tornado_probability - a.tornado_probability
      ),
    }),
  });
}

export function useAlerts() {
  return useQuery({
    queryKey: ['alerts'],
    queryFn: () => api.alerts(),
    refetchInterval: (query) => {
      const alerts = query.state.data?.alerts ?? [];
      const hasActiveWarning = alerts.some(
        (a) =>
          a.event === 'Tornado Warning' ||
          a.event === 'Severe Thunderstorm Warning'
      );
      // Poll every 30s when warnings are active, otherwise every 2 minutes
      return hasActiveWarning ? 30 * 1000 : 2 * 60 * 1000;
    },
  });
}

export function useModelStatus() {
  return useQuery({
    queryKey: ['modelStatus'],
    queryFn: () => api.modelStatus(),
    refetchInterval: 60 * 1000,
  });
}

export function useSpcOutlook(day: 1 | 2 | 3, enabled: boolean) {
  return useQuery({
    queryKey: ['spcOutlook', day],
    queryFn: () => api.spcOutlook(day),
    enabled,
    staleTime: 30 * 60 * 1000,
  });
}

export function useRainviewerFrames(enabled: boolean) {
  return useQuery({
    queryKey: ['rainviewerFrames'],
    queryFn: () => api.rainviewerFrames(),
    enabled,
    refetchInterval: 2 * 60 * 1000,
  });
}

export type RainViewerFrame = { time: number; path: string };
export type RainViewerData  = { host: string; frames: RainViewerFrame[] };

export function useRainViewerFrames(enabled: boolean) {
  return useQuery({
    queryKey: ['rainviewerFrames'],
    queryFn: async (): Promise<RainViewerData> => {
      const res = await fetch('/api/rainviewer/frames');
      if (!res.ok) throw new Error('Radar frames fetch failed');
      const json = await res.json();
      // existing endpoint returns the raw RainViewer response
      return {
        host:   json.host ?? 'https://tilecache.rainviewer.com',
        frames: (json.radar?.past ?? []).map((f: { time: number; path: string }) => ({
          time: f.time,
          path: f.path,
        })),
      };
    },
    enabled,
    refetchInterval: 2 * 60 * 1000,
    staleTime: 90 * 1000,
  });
}

export function useAccuracy(days: number) {
  return useQuery({
    queryKey: ['accuracy', days],
    queryFn: () => api.accuracy(days),
    staleTime: 5 * 60 * 1000,
  });
}

export function useHistory(page: number, perPage: number, filters: HistoryFilters) {
  return useQuery({
    queryKey: ['history', page, perPage, filters],
    queryFn: () => api.history(page, perPage, filters),
    staleTime: 2 * 60 * 1000,
  });
}

export function useSpcReports(days: number) {
  return useQuery({
    queryKey: ['spcReports', days],
    queryFn: () => api.spcReports(days),
    staleTime: 5 * 60 * 1000,
  });
}

export function useNwsWarnings(days: number) {
  return useQuery({
    queryKey: ['nwsWarnings', days],
    queryFn: () => api.nwsWarnings(days),
    staleTime: 10 * 60 * 1000,
  });
}

export function useLeadTimes(days: number) {
  return useQuery({
    queryKey: ['leadTimes', days],
    queryFn: () => api.leadTimes(days),
    staleTime: 10 * 60 * 1000,
  });
}

export function useTornadoes(params: { year?: string; state?: string; ef?: string }) {
  return useQuery({
    queryKey: ['tornadoes', params.year, params.state, params.ef],
    queryFn: () => api.tornadoes(params),
    staleTime: 5 * 60 * 1000,
  });
}

export function useIndicesAtPoint(lat: number | null, lon: number | null) {
  return useQuery({
    queryKey: ['indices', lat, lon],
    queryFn: () => api.indicesAtPoint(lat!, lon!),
    enabled: lat !== null && lon !== null,
    staleTime: 60 * 1000,
  });
}
