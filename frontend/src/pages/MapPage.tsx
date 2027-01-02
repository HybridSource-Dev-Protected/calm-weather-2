import React, { Component, ReactNode, useEffect } from 'react';
import { BarChart2, AlertTriangle, ShieldAlert, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import { Header } from '@/components/layout/Header';
import { Sidebar } from '@/components/layout/Sidebar';
import { MapView } from '@/components/map/MapView';
import { MapControls } from '@/components/map/MapControls';
import { EnvironmentalPanel } from '@/components/map/EnvironmentalPanel';
import { Dashboard } from '@/components/dashboard/Dashboard';
import { PredictionModal } from '@/components/predictions/PredictionModal';
import { MapTourModal } from '@/components/map/MapTourModal';
import { useUIStore } from '@/stores/uiStore';
import { useMapStore } from '@/stores/mapStore';

class ErrorBoundary extends Component<
  { children: ReactNode; label?: string },
  { error: Error | null }
> {
  constructor(props: { children: ReactNode; label?: string }) {
    super(props);
    this.state = { error: null };
  }
  static getDerivedStateFromError(error: Error) { return { error }; }
  render() {
    if (this.state.error) {
      return (
        <div className="flex flex-col items-center justify-center h-full gap-3 text-center p-8">
          <AlertTriangle size={32} className="text-error" />
          <p className="text-sm text-base-content/60">{this.props.label ?? 'Component'} failed to load</p>
          <p className="text-xs text-base-content/40">{this.state.error.message}</p>
          <button onClick={() => this.setState({ error: null })} className="text-xs text-primary hover:underline">
            Try again
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

const SAFETY_BANNER_KEY = 'calm_safety_banner_dismissed';

function SafetyBanner() {
  const [visible, setVisible] = React.useState(false);

  useEffect(() => {
    if (!sessionStorage.getItem(SAFETY_BANNER_KEY)) {
      setVisible(true);
    }
  }, []);

  if (!visible) return null;

  return (
    <div className="flex-shrink-0 bg-yellow-500/10 border-b border-yellow-500/20 flex items-center gap-2 px-3 py-1.5">
      <ShieldAlert size={12} className="text-yellow-500/80 flex-shrink-0" />
      <p className="text-[11px] text-base-content/50 flex-1 leading-tight">
        <strong className="text-base-content/70">Experimental ML — not an official warning service.</strong>
        {' '}Always follow{' '}
        <a href="https://www.weather.gov" target="_blank" rel="noopener noreferrer"
          className="text-blue-400/70 underline underline-offset-2 hover:text-blue-400">
          NWS tornado warnings
        </a>
        {' '}for life-safety decisions.{' '}
        <Link to="/terms" className="text-blue-400/70 underline underline-offset-2 hover:text-blue-400">
          Disclaimer
        </Link>
      </p>
      <button
        onClick={() => { sessionStorage.setItem(SAFETY_BANNER_KEY, '1'); setVisible(false); }}
        className="text-base-content/30 hover:text-base-content/60 transition-colors flex-shrink-0"
        aria-label="Dismiss"
      >
        <X size={13} />
      </button>
    </div>
  );
}

function BottomBar() {
  const toggleDashboard = useUIStore((s) => s.toggleDashboard);
  const dashboardOpen   = useUIStore((s) => s.dashboardOpen);
  return (
    <div className="flex-shrink-0 bg-base-200 border-t border-base-300 flex items-center px-4 min-h-[44px]">
      <button
        onClick={toggleDashboard}
        className={`btn btn-xs gap-1.5 min-h-[44px] ${dashboardOpen ? 'btn-primary' : 'btn-ghost text-base-content/50 hover:text-base-content'}`}
      >
        <BarChart2 size={13} />
        Dashboard
      </button>
    </div>
  );
}

function MapPageInner() {
  const setCenter = useMapStore((s) => s.setCenter);

  // Reset to full US view whenever the map page is opened
  useEffect(() => {
    setCenter([38.5, -95.5], 4);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="flex flex-col h-screen bg-base-100 overflow-hidden">
      <Header />
      <SafetyBanner />
      <div className="flex flex-1 overflow-hidden min-h-0">
        <ErrorBoundary label="Sidebar">
          <Sidebar />
        </ErrorBoundary>
        <main className="flex-1 flex flex-col overflow-hidden min-w-0">
          <div className="flex-1 relative overflow-hidden">
            <ErrorBoundary label="Map">
              <MapView />
            </ErrorBoundary>
            <MapControls />
            <EnvironmentalPanel />
          </div>
          <BottomBar />
        </main>
      </div>
      <ErrorBoundary label="Dashboard">
        <Dashboard />
      </ErrorBoundary>
      <PredictionModal />
      <MapTourModal />
    </div>
  );
}

export default function MapPage() {
  return <MapPageInner />;
}
