import type {
  PredictionsResponse,
  AlertsResponse,
  ModelStatus,
  AccuracyMetrics,
  HistoryResponse,
  RainviewerResponse,
  IndicesResponse,
  SpcReportsResponse,
  NwsWarningsResponse,
  LeadTimesResponse,
  TornadoesResponse,
  TimelineResponse,
} from './types';

async function get<T>(url: string): Promise<T> {
  const response = await fetch(url, {
    headers: {
      Accept: 'application/json',
    },
  });

  if (!response.ok) {
    throw new Error(`API request failed: ${response.status} ${response.statusText} (${url})`);
  }

  return response.json() as Promise<T>;
}

export interface HistoryFilters {
  risk_level?: string;
  outcome?: string;
  days?: number;
}

export const api = {
  predictions(): Promise<PredictionsResponse> {
    return get<PredictionsResponse>('/api/tornado/predictions?batch=all');
  },

  alerts(): Promise<AlertsResponse> {
    return get<AlertsResponse>('/api/weather/alerts');
  },

  modelStatus(): Promise<ModelStatus> {
    return get<ModelStatus>('/api/model/status');
  },

  spcOutlook(day: 1 | 2 | 3): Promise<GeoJSON.FeatureCollection> {
    return get<GeoJSON.FeatureCollection>(`/api/spc/outlook?day=${day}`);
  },

  rainviewerFrames(): Promise<RainviewerResponse> {
    return get<RainviewerResponse>('/api/rainviewer/frames');
  },

  iemFrames(): Promise<{ frames: { time: number; utc: string }[] }> {
    return get('/api/iem/frames');
  },

  accuracy(days = 30): Promise<AccuracyMetrics> {
    return get<AccuracyMetrics>(`/api/model/accuracy?days=${days}`);
  },

  history(page = 1, perPage = 25, filters: HistoryFilters = {}): Promise<HistoryResponse> {
    const params = new URLSearchParams({
      page: String(page),
      per_page: String(perPage),
    });
    if (filters.risk_level) params.set('risk_level', filters.risk_level);
    if (filters.outcome) params.set('outcome', filters.outcome);
    if (filters.days) params.set('days', String(filters.days));
    return get<HistoryResponse>(`/api/predictions/history?${params.toString()}`);
  },

  predictionsCount(): Promise<{ total: number | null; dedup_count: number | null }> {
    return get<{ total: number | null; dedup_count: number | null }>('/api/predictions/summary');
  },

  indicesAtPoint(lat: number, lon: number): Promise<IndicesResponse> {
    return get<IndicesResponse>(`/api/tornado/indices/json?lat=${lat}&lon=${lon}`);
  },

  spcReports(days = 30): Promise<SpcReportsResponse> {
    return get<SpcReportsResponse>(`/api/spc/reports?days=${days}`);
  },

  nwsWarnings(days = 30): Promise<NwsWarningsResponse> {
    return get<NwsWarningsResponse>(`/api/nws/warnings?days=${days}`);
  },

  leadTimes(days = 90): Promise<LeadTimesResponse> {
    return get<LeadTimesResponse>(`/api/model/lead-times?days=${days}`);
  },

  tornadoes(params: { year?: string; state?: string; ef?: string } = {}): Promise<TornadoesResponse> {
    const q = new URLSearchParams();
    if (params.year)  q.set('year',  params.year);
    if (params.state) q.set('state', params.state);
    if (params.ef)    q.set('ef',    params.ef);
    return get<TornadoesResponse>(`/api/tornadoes?${q.toString()}`);
  },

  predictionTimeline(lat: number, lon: number, hours = 24): Promise<TimelineResponse> {
    return get<TimelineResponse>(
      `/api/predictions/timeline?lat=${lat}&lon=${lon}&hours=${hours}`
    );
  },
};
