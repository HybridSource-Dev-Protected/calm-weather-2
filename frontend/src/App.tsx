import React, { Component, ReactNode, lazy, Suspense } from 'react';
import { Routes, Route, Navigate } from 'react-router-dom';
import { AlertTriangle } from 'lucide-react';
import { ToastContainer } from '@/components/ui/ToastContainer';
import { SettingsModal } from '@/components/settings/SettingsModal';
import { DisclaimerModal } from '@/components/ui/DisclaimerModal';
import { WhatsNewModal } from '@/components/ui/WhatsNewModal';
import { useUIStore } from '@/stores/uiStore';
import { useSSE } from '@/hooks/useSSE';

// Lazy-load pages to keep the initial bundle small
const MapPage        = lazy(() => import('@/pages/MapPage'));
const HomePage       = lazy(() => import('@/pages/HomePage'));
const StatsPage      = lazy(() => import('@/pages/StatsPage'));
const ModelPage      = lazy(() => import('@/pages/ModelPage'));
const AboutPage      = lazy(() => import('@/pages/AboutPage'));
const TornadoesPage  = lazy(() => import('@/pages/TornadoesPage'));
const MobileLanding    = lazy(() => import('@/pages/MobileLanding'));
const MobileAboutPage  = lazy(() => import('@/pages/MobileAboutPage'));
const TermsPage        = lazy(() => import('@/pages/TermsPage'));

const isMobile = /Android|iPhone|iPad|iPod|Opera Mini|IEMobile|WPDesktop/i.test(navigator.userAgent);

class ErrorBoundary extends Component<
  { children: ReactNode; label?: string },
  { error: Error | null }
> {
  constructor(props: { children: ReactNode; label?: string }) {
    super(props);
    this.state = { error: null };
  }
  static getDerivedStateFromError(error: Error) { return { error }; }
  componentDidCatch(error: Error) {
    // Chunk load failures mean the server has a newer build — reload to get fresh assets.
    if (error.message.includes('dynamically imported module') || error.message.includes('Loading chunk')) {
      window.location.reload();
    }
  }
  render() {
    if (this.state.error) {
      return (
        <div className="flex flex-col items-center justify-center h-full gap-3 p-8 text-center">
          <AlertTriangle size={32} className="text-error" />
          <p className="text-sm text-base-content/60">{this.props.label ?? 'Component'} failed to load</p>
          <p className="text-xs text-base-content/40">{this.state.error.message}</p>
          <button onClick={() => window.location.reload()} className="text-xs text-primary hover:underline">
            Reload page
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

function PageLoader() {
  return (
    <div className="flex items-center justify-center h-screen bg-base-100">
      <div className="flex flex-col items-center gap-3">
        <div className="w-8 h-8 border-2 border-blue-500 border-t-transparent rounded-full animate-spin" />
        <span className="text-sm text-base-content/40">Loading…</span>
      </div>
    </div>
  );
}

function SSEConnector() {
  useSSE();
  return null;
}

function GlobalModals() {
  const settingsOpen    = useUIStore((s) => s.settingsOpen);
  const setSettingsOpen = useUIStore((s) => s.setSettingsOpen);
  return (
    <>
      <DisclaimerModal />
      <WhatsNewModal />
      <SettingsModal open={settingsOpen} onClose={() => setSettingsOpen(false)} />
    </>
  );
}

export default function App() {
  return (
    <ErrorBoundary label="App">
      <SSEConnector />
      <ToastContainer />
      <GlobalModals />
      <Suspense fallback={<PageLoader />}>
        <Routes>
          {isMobile ? (
            <>
              <Route path="/"      element={<MobileLanding />} />
              <Route path="/about" element={<MobileAboutPage />} />
              <Route path="/terms" element={<TermsPage />} />
              <Route path="*"      element={<Navigate to="/" replace />} />
            </>
          ) : (
            <>
              <Route path="/"          element={<HomePage />} />
              <Route path="/tornado"   element={<MapPage />} />
              <Route path="/stats"     element={<StatsPage />} />
              <Route path="/model"     element={<ModelPage />} />
              <Route path="/about"     element={<AboutPage />} />
              <Route path="/tornadoes" element={<TornadoesPage />} />
              <Route path="/model-stats" element={<Navigate to="/model" replace />} />
              <Route path="/terms"     element={<TermsPage />} />
              <Route path="*"          element={<Navigate to="/" replace />} />
            </>
          )}
        </Routes>
      </Suspense>
    </ErrorBoundary>
  );
}
