import React from 'react';
import { Link } from 'react-router-dom';
import {
  Map, BarChart2, Brain, CloudLightning, CheckCircle,
  Zap, RefreshCw, ShieldCheck, Activity,
} from 'lucide-react';
import { PageLayout } from '@/components/layout/PageLayout';
import { useModelStatus, useSpcReports } from '@/hooks/useQueries';
import { useQuery } from '@tanstack/react-query';
import { api } from '@/api/client';
import { formatPercent } from '@/utils/format';

function HeroSection() {
  return (
    <section className="hero min-h-[560px] relative overflow-hidden border-b border-base-300">
      <div className="absolute inset-0 bg-gradient-to-br from-primary/20 via-base-100 to-secondary/10 pointer-events-none" />
      <div className="hero-content text-center relative z-10 flex-col max-w-4xl">
        <div className="badge badge-primary badge-outline gap-1.5 mb-4 py-3 px-4">
          <Activity size={12} />
          Real-time ML Predictions Active
        </div>
        <h1 className="text-5xl sm:text-6xl font-extrabold mb-4 bg-gradient-to-r from-primary via-secondary to-accent bg-clip-text text-transparent leading-snug pb-1">
          Climate Assessment<br />&amp; Logging Monitor
        </h1>
        <p className="text-lg text-base-content/60 max-w-2xl mb-8 leading-relaxed">
          Machine-learning tornado prediction with real-time radar, NWS alerts,
          and continuous model validation against SPC storm reports.
        </p>
        <div className="flex flex-col sm:flex-row items-center gap-3">
          <Link to="/tornado" className="btn btn-primary btn-lg gap-2 shadow-lg">
            <Map size={18} />
            Open Live Map
          </Link>
          <Link to="/stats" className="btn btn-outline btn-lg gap-2">
            <BarChart2 size={18} />
            View Statistics
          </Link>
        </div>
      </div>
    </section>
  );
}

function StatsBar() {
  const REFETCH_MS = 60_000;
  const { data: model } = useModelStatus();
  const { data: accuracy } = useQuery({
    queryKey: ['accuracy', 30],
    queryFn: () => api.accuracy(30),
    staleTime: REFETCH_MS,
    refetchInterval: REFETCH_MS,
  });
  const { data: predCount } = useQuery({
    queryKey: ['predictions-summary'],
    queryFn: () => api.predictionsCount(),
    staleTime: REFETCH_MS,
    refetchInterval: REFETCH_MS,
  });
  const { data: spc } = useSpcReports(30);

  // Model accuracy: prefer baseline_accuracy, fall back to CSI (most balanced metric)
  const accuracyValue =
    model?.baseline_accuracy != null
      ? formatPercent(model.baseline_accuracy, 1)
      : accuracy?.overall?.csi != null
      ? formatPercent(accuracy.overall.csi, 1)
      : '—';

  // Detection rate from SPC ground truth: caught tornadoes / total reported
  const detectionRate =
    spc?.total ? `${Math.round((spc.caught / spc.total) * 100)}%` : '—';

  return (
    <section className="border-b border-base-300 bg-base-200/60">
      <div className="max-w-6xl mx-auto px-4 py-8">
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
          {[
            { icon: BarChart2,  color: 'text-primary', title: 'Model Accuracy',     value: accuracyValue,                                    desc: 'critical success index'     },
            { icon: CheckCircle,color: 'text-success', title: 'Detection Rate',     value: detectionRate,                                    desc: 'SPC tornadoes caught (30d)' },
            { icon: Activity,   color: 'text-info',    title: 'Predictions Logged', value: predCount?.dedup_count?.toLocaleString() ?? '—',  desc: 'unique storm locations'     },
            { icon: RefreshCw,  color: 'text-warning', title: 'Scan Interval',      value: '5 min',                                          desc: 'continuous monitoring'      },
          ].map(({ icon: Icon, color, title, value, desc }) => (
            <div key={title} className="bg-base-200 border border-base-300 rounded-xl p-4 flex flex-col gap-1">
              <div className="flex items-center justify-between mb-1">
                <span className="text-xs text-base-content/50 font-medium">{title}</span>
                <Icon size={20} className={color} strokeWidth={1.5} />
              </div>
              <div className={`text-2xl font-bold ${color}`}>{value}</div>
              <div className="text-[11px] text-base-content/40">{desc}</div>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

function FeaturesSection() {
  const features = [
    {
      icon: Map,
      color: 'text-primary',
      bg: 'bg-primary/10',
      title: 'Live Tornado Map',
      desc: 'Interactive Leaflet map with ML prediction markers, NWS alert polygons, RainViewer radar overlay, and SPC convective outlook. Click any point for NEXRAD sounding and weather indices.',
      action: { label: 'Open Map', to: '/tornado' },
    },
    {
      icon: Brain,
      color: 'text-secondary',
      bg: 'bg-secondary/10',
      title: 'Dual-Branch Neural Network',
      desc: 'ResNet50V2 radar branch + 12-feature weather branch. Monte Carlo Dropout for uncertainty quantification. Gradient-based feature attribution explains each prediction.',
      action: { label: 'View Model', to: '/model' },
    },
    {
      icon: BarChart2,
      color: 'text-success',
      bg: 'bg-success/10',
      title: 'Prediction Statistics',
      desc: 'POD, FAR, and CSI computed automatically by matching predictions against SPC storm reports. Calibration charts, history table, and auto-retrain triggers.',
      action: { label: 'See Stats', to: '/stats' },
    },
  ];

  return (
    <section className="max-w-6xl mx-auto px-4 py-20">
      <h2 className="text-3xl font-bold text-center mb-3">Powerful Features</h2>
      <p className="text-base-content/60 text-center mb-12 max-w-xl mx-auto">
        Everything you need to monitor, predict, and validate severe weather events in one app.
      </p>
      <div className="grid sm:grid-cols-3 gap-6">
        {features.map(({ icon: Icon, color, bg, title, desc, action }) => (
          <div key={title} className="card bg-base-200 border border-base-300 hover:-translate-y-1 transition-transform shadow-lg">
            <figure className={`h-36 flex items-center justify-center border-b border-base-300 ${bg}`}>
              <Icon size={52} className={color} strokeWidth={1.25} />
            </figure>
            <div className="card-body">
              <h3 className="card-title text-lg">{title}</h3>
              <p className="text-sm text-base-content/60 leading-relaxed">{desc}</p>
              <div className="card-actions justify-start mt-2">
                <Link to={action.to} className="btn btn-sm btn-outline gap-1.5">{action.label}</Link>
              </div>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

function TechnologySection() {
  const capabilities = [
    'ResNet50V2 CNN for radar image analysis',
    '12-feature weather vector (CAPE, SRH, STP, SCP, shear, lapse rate…)',
    'Monte Carlo Dropout uncertainty quantification',
    'Gradient-tape feature attribution per prediction',
    'Hourly SPC storm report validation (POD/FAR/CSI)',
    'Auto-retrain from accumulated labeled events',
    'RainViewer radar tiles + loop playback',
    'SPC Day 1/2/3 convective outlook overlay',
    'NEXRAD Level-3 sounding + hodograph on demand',
  ];

  return (
    <section className="bg-base-200 border-y border-base-300 py-20">
      <div className="max-w-6xl mx-auto px-4 grid md:grid-cols-2 gap-12 items-center">
        <div>
          <h2 className="text-3xl font-bold mb-4">Cutting-edge technology</h2>
          <p className="text-base-content/60 mb-6 leading-relaxed">
            CALM combines deep learning with meteorological domain knowledge.
            The dual-branch architecture processes both radar imagery and numerical
            weather data simultaneously, validated continuously against official
            storm reports from the Storm Prediction Center.
          </p>
          <div className="flex flex-col gap-2">
            {capabilities.map((item) => (
              <div key={item} className="flex items-start gap-3 text-sm text-base-content/70">
                <CheckCircle size={15} className="text-success flex-shrink-0 mt-0.5" />
                {item}
              </div>
            ))}
          </div>
        </div>
        <div className="grid grid-cols-2 gap-4">
          {[
            { icon: Zap,            label: 'Real-time',      desc: 'Continuous 5-minute prediction scans'  },
            { icon: ShieldCheck,    label: 'Validated',      desc: 'Matched against SPC storm reports'     },
            { icon: RefreshCw,      label: 'Self-improving', desc: 'Auto-retrain from validated events'    },
            { icon: CloudLightning, label: 'Multi-source',   desc: 'Radar + NWS + Open-Meteo + HRRR'      },
          ].map(({ icon: Icon, label, desc }) => (
            <div key={label} className="card bg-base-200 border border-base-300 p-5">
              <Icon size={24} className="text-primary mb-3" strokeWidth={1.5} />
              <div className="font-semibold text-sm mb-1">{label}</div>
              <div className="text-xs text-base-content/40">{desc}</div>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

function CTASection() {
  return (
    <section className="max-w-6xl mx-auto px-4 py-20 text-center">
      <div className="card bg-gradient-to-br from-primary/20 to-secondary/10 border border-primary/20 shadow-xl">
        <div className="card-body text-center items-center py-16">
          <h2 className="card-title text-3xl mb-4 justify-center">Ready to explore?</h2>
          <p className="text-base-content/60 mb-8 max-w-lg">
            Open the live map to see current tornado risk predictions, NWS alerts, and radar — updated every 5 minutes.
          </p>
          <Link to="/tornado" className="btn btn-primary btn-lg gap-2 shadow-lg shadow-primary/30">
            <Map size={18} />Open Tornado Map
          </Link>
        </div>
      </div>
    </section>
  );
}

export default function HomePage() {
  return (
    <PageLayout>
      <HeroSection />
      <StatsBar />
      <FeaturesSection />
      <TechnologySection />
      <CTASection />
    </PageLayout>
  );
}
