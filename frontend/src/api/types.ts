export type RiskLevel = 'extreme' | 'high' | 'moderate' | 'low' | 'very-low';

export interface ConfidenceInterval {
  mean: number;
  std: number;
  p10: number;
  p90: number;
}

export interface Attribution {
  name: string;
  contribution: number;
  direction: string;
  value: number;
}

export interface Prediction {
  id: string;
  lat: number;
  lon: number;
  risk_level: RiskLevel;
  tornado_probability: number;
  severity_index: number;
  cape: number;
  helicity: number;
  wind_shear: number;
  storm_motion: number;
  temp: number;
  dewpoint: number;
  humidity: number;
  pressure: number;
  stp: number;
  scp: number;
  lapse_rate: number;
  srh_01km?: number | null;
  confidence?: number | null;
  uncertainty?: ConfidenceInterval | null;
  attribution?: Attribution[] | null;
  feature_attribution?: Attribution[] | null;
  polygon?: [number, number][] | null;
  cluster_size?: number | null;
  timestamp: string;
  first_seen_utc?: string | null;
  update_count?: number | null;
  is_continuation?: boolean | null;
  probability_history?: Array<{ timestamp: string; probability: number | null; risk_level: string }> | null;
  is_ml_prediction: boolean;
  tds_detected: boolean;
  vrot_kt?: number | null;
  vrot_quality?: 'good' | 'degraded' | 'far' | null;
  vrot_site?: string | null;
  vrot_range_km?: number | null;
  validation_outcome?: 'hit' | 'false_alarm' | 'no_event' | null;
  location?: string | null;
  nearest_city?: string;
  county?: string;
  state?: string;
}

export interface Alert {
  id: string;
  event: string;
  headline: string;
  description?: string;
  severity: string;
  certainty: string;
  urgency: string;
  area: string;
  polygon?: [number, number][];
  onset: string;
  expires: string;
  effective?: string;
  nws_url?: string;
}

export interface ModelStatus {
  status?: string;
  model_loaded?: boolean;
  model_trained?: boolean;
  model_exists?: boolean;
  version?: string | null;
  last_trained_utc?: string | null;
  last_modified?: string | null;
  baseline_accuracy?: number | null;
  retrain_recommended?: boolean;
  model_path?: string;
  model_size_mb?: number;
}

export interface RiskMetrics {
  pod: number | null;
  far: number | null;
  csi: number | null;
  bias: number | null;
  hits: number;
  false_alarms: number;
  predicted: number;
}

export interface AccuracyMetrics {
  status: string;
  period_days: number;
  overall: {
    pod: number | null;
    far: number | null;
    csi: number | null;
    total_hits: number;
    total_false_alarms: number;
    event_false_alarms: number;
    false_negatives: number;
    auprc: number | null;
  };
  lead_time?: {
    buckets: Record<string, number>;
    total_hits: number;
    advance_warning_pct: number | null;
  };
  by_risk: Record<string, RiskMetrics>;
  calibration: Array<{
    prob_range: string;
    predicted_count: number;
    actual_rate: number | null;
  }>;
  recent_validations: Array<{
    lat: number;
    lon: number;
    location?: string;
    risk_level: RiskLevel;
    probability?: number | null;
    outcome: string | null;
    validation_outcome?: string;
    ef_rating?: string | null;
    distance_km?: number | null;
    prediction_time?: string;
    timestamp?: string;
  }>;
  spc_events: {
    total: number;
    detected: number;
    missed: number;
  };
}

export interface HistoryEntry {
  id: string;
  prediction_time: string;
  lat: number;
  lon: number;
  location?: string;
  risk_level: RiskLevel;
  probability: number;
  formation_chance?: number;
  stp: number;
  cape?: number;
  helicity?: number;
  tds_detected: boolean;
  validated: boolean;
  outcome: string | null;
  validation_outcome: string;
  ef_rating?: string | null;
  distance_km?: number | null;
}

export interface HistoryResponse {
  status?: string;
  predictions: HistoryEntry[];
  total?: number;
  page: number;
  per_page: number;
  pages: number;
}

export interface PredictionsResponse {
  status: string;
  predictions: Prediction[];
  cache_time: string;
  scan_complete: boolean;
}

export interface AlertsResponse {
  status: string;
  alerts: Alert[];
}

export interface RainviewerFrame {
  time: number;
  path: string;
}

export interface RainviewerResponse {
  host: string;
  radar: {
    past: RainviewerFrame[];
    nowcast?: RainviewerFrame[];
  };
}

export interface SpcReport {
  id: number;
  date: string;
  time: string;
  lat: number;
  lon: number;
  state: string;
  county: string;
  ef_rating: string;
  path_length_mi: number;
  path_width_yd: number;
  fatalities: number;
  injuries: number;
  comments: string;
  status: 'caught' | 'near_miss' | 'missed';
  nearest_prediction: {
    location: string;
    risk_level: string;
    probability: number | null;
    distance_km: number;
  } | null;
}

export interface SpcReportsResponse {
  status: string;
  period_days: number;
  total: number;
  caught: number;
  near_miss: number;
  missed: number;
  reports: SpcReport[];
}

export interface NwsWarning {
  id: string;
  event: string;
  sent: string;
  effective: string;
  expires: string;
  area_desc: string;
  state: string;
  lat: number;
  lon: number;
  warning_date: string;
  status: 'predicted' | 'near_miss' | 'missed' | 'maintenance';
  maintenance_note?: string;
  lead_minutes: number | null;
  nearest_prediction: {
    location: string;
    risk_level: string;
    probability: number | null;
    distance_km: number;
    lead_minutes: number | null;
  } | null;
}

export interface NwsWarningsResponse {
  status: string;
  period_days: number;
  total: number;
  predicted: number;
  near_miss: number;
  missed: number;
  maintenance: number;
  pred_rate: number | null;
  avg_lead_minutes: number | null;
  median_lead_minutes: number | null;
  max_lead_minutes: number | null;
  warnings: NwsWarning[];
}

export interface TornadoEvent {
  id: number;
  date: string;
  time: string | null;
  lat: number;
  lon: number;
  state: string;
  county: string | null;
  ef_rating: string;
  path_length_mi: number;
  path_width_yd: number;
  fatalities: number;
  injuries: number;
  comments: string | null;
  calm_caught: boolean;
  calm_probability: number | null;
  calm_risk: string | null;
  calm_location: string | null;
  cape: number | null;
  helicity: number | null;
  wind_shear: number | null;
  stp: number | null;
  scp: number | null;
}

export interface TornadoesResponse {
  status: string;
  count: number;
  events: TornadoEvent[];
  available_years: string[];
  available_states: string[];
}

export interface TimelinePoint {
  timestamp: string;
  probability: number;
  risk_level: string;
}

export interface TimelineResponse {
  status: string;
  points: TimelinePoint[];
}

export interface LeadTimeBucket {
  label: string;
  count: number;
}

export interface LeadTimesResponse {
  buckets: LeadTimeBucket[];
  count: number;
  avg_minutes: number | null;
  median_minutes: number | null;
}

export interface IndicesResponse {
  lat: number;
  lon: number;
  data_time?: string;
  cape_j_kg?: number;
  helicity_m2_s2?: number;
  wind_shear_knots?: number;
  significant_tornado?: number;
  supercell_composite?: number;
  srh_01km?: number;          // canonical key from backend
  srh_01_km_m2_s2?: number;  // legacy alias — same value
  srh_03_km_m2_s2?: number;
  shear_01_km_knots?: number;
  shear_03_km_knots?: number;
  shear_06_km_knots?: number;
  confidence_rating?: string;
  cape_source?: string;
  [key: string]: number | string | undefined;
}
