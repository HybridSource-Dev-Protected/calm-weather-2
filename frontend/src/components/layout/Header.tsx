import React, { useEffect, useRef, useState } from 'react';
import { NavLink, Link } from 'react-router-dom';
import { CloudLightning, Crosshair, RefreshCw, AlertCircle, CheckCircle, Clock, Home, Map, BarChart2, Brain, Info, Menu, Bell, BellOff, Tornado, Settings } from 'lucide-react';
import { useModelStatus, usePredictions } from '@/hooks/useQueries';
import { useMapStore } from '@/stores/mapStore';
import { useUIStore } from '@/stores/uiStore';
import { formatPercent } from '@/utils/format';
import { useNotifications, useNotificationWatcher } from '@/hooks/useNotifications';

const SCAN_INTERVAL_SECONDS = 5 * 60;

function ModelStatusPill() {
  const { data, isLoading } = useModelStatus();

  if (isLoading) {
    return (
      <div className="badge badge-neutral gap-2 py-3 px-3">
        <span className="loading loading-ring loading-xs" />
        <span className="text-xs">Loading...</span>
      </div>
    );
  }

  if (!data) {
    return (
      <div className="badge badge-error badge-outline gap-1.5 py-3 px-3">
        <AlertCircle size={11} />
        <span className="text-xs">Model Offline</span>
      </div>
    );
  }

  const isLoaded = data.model_loaded ?? data.model_trained ?? data.model_exists;
  const dotColor = !isLoaded ? 'bg-error' : data.retrain_recommended ? 'bg-warning' : 'bg-success';
  const badgeStyle = !isLoaded ? 'badge-error' : data.retrain_recommended ? 'badge-warning' : 'badge-success';

  return (
    <div className={`badge ${badgeStyle} badge-outline gap-2 py-3 px-3`}>
      <span className={`w-1.5 h-1.5 rounded-full ${dotColor} animate-pulse`} />
      <span className="text-xs font-medium">
        {isLoaded ? (
          <>
            v{data.version}
            {data.baseline_accuracy ? (
              <span className="opacity-70 ml-1">· {formatPercent(data.baseline_accuracy, 1)}</span>
            ) : null}
          </>
        ) : (
          'Not Loaded'
        )}
      </span>
      {isLoaded && <CheckCircle size={10} />}
    </div>
  );
}

function ScanCountdown() {
  const { data } = usePredictions();

  // Compute initial remaining seconds from the server's cache_time so a page
  // refresh picks up where the real countdown left off instead of resetting to 5:00.
  function getInitialSeconds() {
    const cacheTime = data?.cache_time;
    if (!cacheTime) return SCAN_INTERVAL_SECONDS;
    const elapsed = Math.floor((Date.now() - new Date(cacheTime).getTime()) / 1000);
    return Math.max(0, SCAN_INTERVAL_SECONDS - elapsed);
  }

  const [seconds, setSeconds] = useState<number>(getInitialSeconds);

  // Reset when cache_time changes (new scan completed server-side)
  useEffect(() => {
    setSeconds(getInitialSeconds());
  }, [data?.cache_time]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const interval = setInterval(() => {
      setSeconds((s) => (s <= 1 ? SCAN_INTERVAL_SECONDS : s - 1));
    }, 1000);
    return () => clearInterval(interval);
  }, []);

  const minutes = Math.floor(seconds / 60);
  const secs = seconds % 60;

  return (
    <div className="hidden md:flex items-center gap-1.5 text-xs text-base-content/40">
      <Clock size={11} />
      <span>
        Next scan{' '}
        <span className="text-base-content/70 font-mono font-semibold">
          {minutes}:{secs.toString().padStart(2, '0')}
        </span>
      </span>
    </div>
  );
}

function NotificationBell() {
  const { permission, requestPermission } = useNotifications();
  const [notifEnabled, setNotifEnabled] = useState(false);

  useNotificationWatcher(notifEnabled && permission === 'granted');

  const toggle = async () => {
    if (permission === 'unsupported') return;
    if (permission !== 'granted') await requestPermission();
    setNotifEnabled((v) => !v);
  };

  const insecure = !window.isSecureContext;
  if (permission === 'unsupported' && !insecure) return null;

  const active = notifEnabled && permission === 'granted';
  const denied = permission === 'denied';
  const Icon   = active ? Bell : BellOff;
  const tip    = insecure
    ? 'Alerts require HTTPS'
    : denied
    ? 'Notifications blocked — reset in browser address bar'
    : active
    ? 'Alerts ON — click to disable'
    : 'Enable tornado & warning alerts';

  return (
    <button
      onClick={toggle}
      disabled={denied || insecure}
      title={tip}
      className={`btn btn-sm gap-1.5 min-h-[44px] ${
        active
          ? 'btn-warning'
          : 'btn-ghost text-base-content/50 hover:text-base-content'
      } disabled:opacity-30`}
    >
      <Icon size={13} className={active ? 'animate-pulse' : ''} />
      <span className="hidden sm:inline text-xs">{active ? 'Alerts ON' : 'Alerts'}</span>
    </button>
  );
}

export function Header() {
  const setUserLocation = useMapStore((s) => s.setUserLocation);
  const setCenter       = useMapStore((s) => s.setCenter);
  const toggleSidebar   = useUIStore((s) => s.toggleSidebar);
  const sidebarOpen     = useUIStore((s) => s.sidebarOpen);
  const setSettingsOpen = useUIStore((s) => s.setSettingsOpen);
  const [locating, setLocating] = useState(false);
  const [geoError, setGeoError] = useState<string | null>(null);

  const handleMyLocation = () => {
    if (!navigator.geolocation) { setGeoError('Geolocation not supported'); return; }
    if (!window.isSecureContext) { setGeoError('Location requires HTTPS'); return; }
    setGeoError(null);
    setLocating(true);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const { latitude: lat, longitude: lon } = pos.coords;
        setUserLocation({ lat, lon });
        setCenter([lat, lon], 9);
        setLocating(false);
      },
      (err) => {
        setLocating(false);
        setGeoError(
          err.code === err.PERMISSION_DENIED  ? 'Location blocked — allow in browser address bar'
          : err.code === err.POSITION_UNAVAILABLE ? 'Location unavailable'
          : 'Location timed out'
        );
        setTimeout(() => setGeoError(null), 4000);
      },
      { timeout: 10000, maximumAge: 60000 }
    );
  };

  const NAV = [
    { to: '/',           label: 'Home',      icon: Home      },
    { to: '/tornado',    label: 'Live Map',  icon: Map       },
    { to: '/stats',      label: 'Stats',     icon: BarChart2 },
    { to: '/model',      label: 'Model',     icon: Brain     },
    { to: '/tornadoes',  label: 'Historical', icon: Tornado   },
    { to: '/about',      label: 'About',     icon: Info      },
  ];

  return (
    <div className="navbar flex-shrink-0 min-h-14 h-14 bg-base-200 border-b border-base-300 px-3 gap-2 z-50">

      {/* Mobile hamburger */}
      <button
        onClick={toggleSidebar}
        className={`md:hidden btn btn-sm btn-ghost flex-shrink-0 min-h-[44px] min-w-[44px] ${sidebarOpen ? 'text-primary' : 'text-base-content/50'}`}
        aria-label="Toggle sidebar"
      >
        <Menu size={18} />
      </button>

      {/* Logo */}
      <Link to="/" className="flex items-center gap-2 flex-shrink-0 hover:opacity-80 transition-opacity">
        <div className="w-8 h-8 rounded-lg bg-primary/15 border border-primary/30 flex items-center justify-center shadow-glow-blue">
          <CloudLightning size={18} className="text-primary" />
        </div>
        <div className="hidden md:block leading-tight">
          <div className="text-sm font-extrabold tracking-widest text-white uppercase">CALM</div>
          <div className="text-[9px] text-base-content/40 tracking-wide">Climate Assessment &amp; Logging Monitor</div>
        </div>
      </Link>

      {/* Nav links */}
      <nav className="flex items-center gap-0.5 ml-1">
        {NAV.map(({ to, label, icon: Icon }) => (
          <NavLink
            key={to}
            to={to}
            end={to === '/'}
            className={({ isActive }) =>
              `btn btn-xs btn-ghost gap-1 min-h-[44px] ${isActive ? 'text-primary bg-primary/10' : 'text-base-content/40 hover:text-base-content'}`
            }
          >
            <Icon size={12} />
            <span className="hidden lg:inline">{label}</span>
          </NavLink>
        ))}
      </nav>

      {/* Spacer */}
      <div className="flex-1 flex items-center justify-center gap-4">
        <ModelStatusPill />
        <ScanCountdown />
      </div>

      {/* Right actions */}
      <div className="flex items-center gap-1.5 flex-shrink-0">
        <button
          onClick={() => setSettingsOpen(true)}
          className="btn btn-sm btn-ghost gap-1.5 text-base-content/50 hover:text-base-content min-h-[44px]"
          title="Alert settings"
        >
          <Settings size={13} />
          <span className="hidden sm:inline text-xs">Settings</span>
        </button>
        <NotificationBell />
        <div className="relative">
          <button
            onClick={handleMyLocation}
            disabled={locating}
            className="btn btn-sm btn-ghost gap-1.5 text-base-content/50 hover:text-base-content disabled:opacity-40 min-h-[44px]"
            title="Go to my location"
          >
            {locating
              ? <RefreshCw size={13} className="animate-spin" />
              : <Crosshair size={13} />}
            <span className="hidden sm:inline text-xs">My Location</span>
          </button>
          {geoError && (
            <div className="absolute right-0 top-full mt-1.5 z-[600] w-max max-w-[220px] alert alert-error text-[10px] py-1.5 px-2.5 shadow-lg pointer-events-none rounded-lg">
              {geoError}
            </div>
          )}
        </div>
      </div>

    </div>
  );
}
