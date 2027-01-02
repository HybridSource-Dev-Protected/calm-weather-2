import React, { useState } from 'react';
import { Brain, CheckCircle, AlertTriangle, RefreshCw, Layers, Cpu, Database, Clock } from 'lucide-react';
import { PageLayout } from '@/components/layout/PageLayout';
import { useModelStatus } from '@/hooks/useQueries';
import { formatPercent, formatTimestamp } from '@/utils/format';
import { useQuery } from '@tanstack/react-query';
import { api } from '@/api/client';

function StatusCard() {
  const { data, isLoading } = useModelStatus();
  const { data: accuracy } = useQuery({
    queryKey: ['accuracy', 30],
    queryFn: () => api.accuracy(30),
    staleTime: 60_000,
  });

  if (isLoading) return (
    <div className="card bg-base-200 border border-base-300 rounded-2xl p-8 animate-pulse">
      <div className="h-6 bg-base-300 rounded w-48 mb-4" />
      <div className="h-4 bg-base-300 rounded w-32" />
    </div>
  );

  if (!data) return (
    <div className="card bg-base-200 border border-error/40 rounded-2xl p-8 text-error">
      Could not load model status.
    </div>
  );

  const isHealthy = (data.model_loaded ?? data.model_trained ?? data.model_exists);
  const needsRetrain = data.retrain_recommended;

  // Prefer live CSI from real predictions; fall back to training meta accuracy
  const liveCSI = accuracy?.overall?.csi;
  const accuracyValue = liveCSI != null
    ? formatPercent(liveCSI, 1)
    : data.baseline_accuracy != null
    ? formatPercent(data.baseline_accuracy / 100, 1)
    : '—';
  const accuracyLabel = liveCSI != null ? 'CSI (30d)' : 'Train Acc';

  return (
    <div className={`card bg-base-200 border rounded-2xl p-8 ${
      isHealthy ? 'border-success/40' : 'border-error/40'
    }`}>
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <div className="flex items-center gap-3 mb-2">
            <div className={`w-3 h-3 rounded-full ${isHealthy ? 'bg-success' : 'bg-error'} animate-pulse`} />
            <h2 className="text-xl font-bold">{isHealthy ? 'Model Online' : 'Model Offline'}</h2>
            {needsRetrain && (
              <span className="flex items-center gap-1 px-2 py-0.5 bg-warning/10 border border-warning/30 text-warning text-xs rounded-full">
                <AlertTriangle size={10} /> Retrain Recommended
              </span>
            )}
          </div>
          <p className="text-base-content/60 text-sm">
            {isHealthy
              ? 'The dual-branch neural network is loaded and generating predictions.'
              : 'Model is not loaded. Check logs or trigger a retrain.'}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {isHealthy
            ? <CheckCircle size={28} className="text-success" />
            : <AlertTriangle size={28} className="text-error" />
          }
        </div>
      </div>

      <div className="stats stats-horizontal bg-base-100 border border-base-300 rounded-xl mt-8 w-full overflow-x-auto">
        {[
          { label: 'Version',      value: data.version ? `v${data.version}` : '—' },
          { label: accuracyLabel,  value: accuracyValue },
          { label: 'Last Trained', value: data.last_trained_utc ? formatTimestamp(data.last_trained_utc) : 'Never' },
          { label: 'Status',       value: data.status ?? 'online' },
        ].map(({ label, value }) => (
          <div key={label} className="stat px-5 py-4">
            <div className="stat-title text-xs">{label}</div>
            <div className="stat-value text-sm font-semibold truncate" title={value}>{value}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

function ArchitectureSection() {
  const branches = [
    {
      icon: Layers,
      color: 'text-primary',
      title: 'Radar Branch',
      subtitle: 'ResNet50V2 CNN',
      desc: 'Processes 224×224 radar reflectivity images from RainViewer or NEXRAD Level-3. Pre-trained on ImageNet, fine-tuned on tornadic radar patterns. Output: 512-dim feature vector.',
      specs: ['Input: 224×224×3 radar image', 'Base: ResNet50V2 (ImageNet weights)', 'Global Average Pooling', 'Dense 512 → ReLU', 'Output: 512-dim embedding'],
    },
    {
      icon: Cpu,
      color: 'text-purple-400',
      title: 'Weather Branch',
      subtitle: '12-Feature Dense Network',
      desc: 'Processes a 12-feature weather vector from Open-Meteo, HRRR, and NWS APIs. Features are standardized with a per-fit scaler saved to disk.',
      specs: [
        'CAPE (J/kg)', 'Storm-relative helicity (m²/s²)',
        'Bulk wind shear (kt)', 'Storm motion (kt)',
        'Temperature & Dewpoint (°C)', 'Relative humidity (%)',
        'Surface pressure (hPa)', 'Precipitable water (mm)',
        'Lapse rate (°C/km)', 'STP & SCP composites',
      ],
    },
    {
      icon: Brain,
      color: 'text-success',
      title: 'Fusion Head',
      subtitle: 'Concatenate → Dense → Output',
      desc: 'Both branch outputs are concatenated and passed through dropout layers (MC Dropout for uncertainty). Final sigmoid outputs tornado probability 0–1.',
      specs: ['Concatenate [512 + 12] = 524-dim', 'Dense 256 → ReLU → Dropout 0.4', 'Dense 128 → ReLU → Dropout 0.3', 'Dense 64 → ReLU', 'Tornado probability (sigmoid)', 'Severity index (softmax, 4 classes)'],
    },
  ];

  return (
    <div className="grid md:grid-cols-3 gap-6">
      {branches.map(({ icon: Icon, color, title, subtitle, desc, specs }) => (
        <div key={title} className="card bg-base-200 border border-base-300 rounded-xl p-6">
          <div className="flex items-center gap-3 mb-3">
            <Icon size={20} className={color} />
            <div>
              <div className="font-semibold text-sm">{title}</div>
              <div className="text-xs text-base-content/40">{subtitle}</div>
            </div>
          </div>
          <p className="text-xs text-base-content/60 leading-relaxed mb-4">{desc}</p>
          <div className="flex flex-wrap gap-1.5 mt-auto">
            {specs.map((s) => (
              <span key={s} className="badge badge-xs badge-outline text-base-content/50">{s}</span>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

function UncertaintySection() {
  return (
    <div className="grid md:grid-cols-2 gap-6">
      <div className="card bg-base-200 border border-base-300 rounded-xl p-6">
        <h3 className="font-semibold mb-3 flex items-center gap-2">
          <RefreshCw size={16} className="text-primary" />
          MC Dropout Uncertainty
        </h3>
        <p className="text-sm text-base-content/60 leading-relaxed mb-3">
          During inference, dropout is kept active and the model runs N=15 forward passes.
          The distribution of outputs gives a confidence interval around each prediction.
        </p>
        <div className="bg-base-100 rounded-lg p-4 font-mono text-xs text-base-content/60 space-y-1">
          <div>n_samples = 15</div>
          <div>samples = [model(x, training=True) for _ in range(n_samples)]</div>
          <div>mean = np.mean(samples)    <span className="text-base-content/30"># point estimate</span></div>
          <div>std  = np.std(samples)     <span className="text-base-content/30"># uncertainty</span></div>
          <div>p10  = np.percentile(samples, 10)</div>
          <div>p90  = np.percentile(samples, 90)</div>
        </div>
      </div>

      <div className="card bg-base-200 border border-base-300 rounded-xl p-6">
        <h3 className="font-semibold mb-3 flex items-center gap-2">
          <Database size={16} className="text-purple-400" />
          Feature Attribution
        </h3>
        <p className="text-sm text-base-content/60 leading-relaxed mb-3">
          Gradient × Input attribution computed with TensorFlow GradientTape.
          Shows which weather features most influenced each prediction.
        </p>
        <div className="bg-base-100 rounded-lg p-4 font-mono text-xs text-base-content/60 space-y-1">
          <div>with tf.GradientTape() as tape:</div>
          <div className="pl-4">tape.watch(weather_tensor)</div>
          <div className="pl-4">out = model([radar, weather_tensor])</div>
          <div>grads = tape.gradient(out, weather_tensor)</div>
          <div>attribution = grads * weather_tensor</div>
          <div><span className="text-base-content/30"># normalize to contribution %</span></div>
        </div>
      </div>
    </div>
  );
}

function ValidationSection() {
  return (
    <div className="card bg-base-200 border border-base-300 rounded-xl p-6">
      <h3 className="font-semibold mb-4 flex items-center gap-2">
        <Clock size={16} className="text-success" />
        Automated Validation &amp; Retraining Pipeline
      </h3>
      <ul className="steps steps-horizontal w-full mb-8">
        {['SPC Fetch', 'Validate', 'Score', 'Retrain'].map((s) => (
          <li key={s} className="step step-primary text-xs">{s}</li>
        ))}
      </ul>
      <div className="grid sm:grid-cols-4 gap-4">
        {[
          { color: 'bg-blue-600',   title: 'SPC Fetch', desc: 'Every 6 hours: download SPC daily tornado CSV for past 3 days. Parse EF rating, time, lat/lon, path length.' },
          { color: 'bg-purple-600', title: 'Validate',  desc: 'Every hour: match predictions to SPC reports within 75 km / 4 hours. Assign hit / false_alarm / no_event.' },
          { color: 'bg-orange-600', title: 'Score',     desc: 'Compute POD, FAR, CSI by risk tier. Write outcomes to labeled_events table with all 12 weather features.' },
          { color: 'bg-green-600',  title: 'Retrain',   desc: '≥20 events triggers optional retrain. ≥50 forces retrain. Uses all 12 features + EF→severity mapping.' },
        ].map(({ color, title, desc }) => (
          <div key={title} className="card bg-base-100 border border-base-300 rounded-xl p-4 gap-2 flex flex-col">
            <div className={`w-2 h-2 ${color} rounded-full`} />
            <div className="font-semibold text-sm">{title}</div>
            <div className="text-xs text-base-content/40 leading-relaxed">{desc}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

export default function ModelPage() {
  const [tab, setTab] = useState<'status' | 'architecture' | 'uncertainty' | 'validation'>('status');

  const tabs = [
    { id: 'status',        label: 'Status'        },
    { id: 'architecture',  label: 'Architecture'  },
    { id: 'uncertainty',   label: 'Uncertainty'   },
    { id: 'validation',    label: 'Validation'    },
  ] as const;

  return (
    <PageLayout className="max-w-6xl mx-auto px-4 py-10">
      {/* Page header */}
      <div className="flex items-center gap-3 mb-8">
        <Brain size={24} className="text-purple-400" />
        <div>
          <h1 className="text-2xl font-bold">Model</h1>
          <p className="text-base-content/60 text-sm">Dual-branch neural network for tornado probability prediction</p>
        </div>
      </div>

      {/* Tabs */}
      <div className="tabs tabs-bordered mb-8">
        {tabs.map((t) => (
          <button
            key={t.id}
            onClick={() => setTab(t.id)}
            className={`tab ${tab === t.id ? 'tab-active' : ''}`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {tab === 'status'       && <StatusCard />}
      {tab === 'architecture' && <ArchitectureSection />}
      {tab === 'uncertainty'  && <UncertaintySection />}
      {tab === 'validation'   && <ValidationSection />}
    </PageLayout>
  );
}
