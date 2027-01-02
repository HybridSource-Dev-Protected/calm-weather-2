import React from 'react';
import { NavLink, Link } from 'react-router-dom';
import { CloudLightning, Home, Map, BarChart2, Brain, Info, Tornado, ShieldAlert } from 'lucide-react';
import { useModelStatus } from '@/hooks/useQueries';

const NAV_ITEMS = [
  { to: '/',           label: 'Home',      icon: Home      },
  { to: '/tornado',    label: 'Live Map',  icon: Map       },
  { to: '/stats',      label: 'Stats',     icon: BarChart2 },
  { to: '/model',      label: 'Model',     icon: Brain     },
  { to: '/tornadoes',  label: 'Historical', icon: Tornado   },
  { to: '/about',      label: 'About',     icon: Info      },
];

function SiteNav() {
  const { data } = useModelStatus();
  const isLive = (data?.model_loaded ?? data?.model_trained ?? data?.model_exists);

  return (
    <header className="sticky top-0 z-50 bg-base-200/95 backdrop-blur border-b border-base-300">
      <div className="navbar max-w-6xl mx-auto px-4 min-h-16">
        {/* Mobile dropdown */}
        <div className="navbar-start">
          <div className="dropdown">
            <label tabIndex={0} className="btn btn-ghost md:hidden">
              <svg xmlns="http://www.w3.org/2000/svg" className="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M4 6h16M4 12h8m-8 6h16" />
              </svg>
            </label>
            <ul tabIndex={0} className="menu menu-sm dropdown-content mt-3 z-[1] p-2 shadow bg-base-300 rounded-box w-48">
              {NAV_ITEMS.map(({ to, label, icon: Icon }) => (
                <li key={to}>
                  <NavLink to={to} end={to === '/'} className={({ isActive }) => isActive ? 'active' : ''}>
                    <Icon size={14} />{label}
                  </NavLink>
                </li>
              ))}
            </ul>
          </div>
          {/* Logo */}
          <Link to="/" className="flex items-center gap-2 hover:opacity-80 transition-opacity ml-1">
            <div className="w-8 h-8 rounded-lg bg-primary/15 border border-primary/30 flex items-center justify-center">
              <CloudLightning size={18} className="text-primary" />
            </div>
            <div className="hidden sm:block">
              <div className="text-sm font-bold text-base-content leading-tight">CALM</div>
              <div className="text-[10px] text-base-content/40 leading-tight">Climate Assessment &amp; Logging Monitor</div>
            </div>
          </Link>
        </div>

        {/* Center nav - desktop */}
        <div className="navbar-center hidden md:flex">
          <ul className="menu menu-horizontal px-1 gap-0.5">
            {NAV_ITEMS.map(({ to, label, icon: Icon }) => (
              <li key={to}>
                <NavLink
                  to={to}
                  end={to === '/'}
                  className={({ isActive }) =>
                    `flex items-center gap-1.5 text-sm font-medium rounded-lg transition-all ${
                      isActive ? 'bg-primary/15 text-primary' : 'text-base-content/50 hover:text-base-content hover:bg-base-300'
                    }`
                  }
                >
                  <Icon size={14} />{label}
                </NavLink>
              </li>
            ))}
          </ul>
        </div>

        {/* Right: live status */}
        <div className="navbar-end">
          <div className={`badge gap-1.5 py-3 px-3 ${isLive ? 'badge-success badge-outline' : 'badge-neutral'}`}>
            <span className={`w-1.5 h-1.5 rounded-full ${isLive ? 'bg-success animate-pulse' : 'bg-base-content/30'}`} />
            <span className="text-xs hidden sm:inline">{isLive ? 'Model Live' : 'Offline'}</span>
          </div>
        </div>
      </div>
    </header>
  );
}

function Footer() {
  return (
    <footer className="border-t border-base-300 bg-base-200 mt-auto">
      {/* Safety notice bar */}
      <div className="border-b border-yellow-500/20 bg-yellow-500/5 py-2 px-4">
        <div className="max-w-6xl mx-auto flex items-center justify-center gap-2 text-center">
          <ShieldAlert size={13} className="text-yellow-500/70 flex-shrink-0" />
          <p className="text-[11px] text-base-content/40 leading-tight">
            CALM is an experimental ML tool — <strong className="text-base-content/60">not an official warning service</strong>.
            For emergencies, always follow{' '}
            <a href="https://www.weather.gov" target="_blank" rel="noopener noreferrer"
              className="text-blue-400/70 underline underline-offset-2 hover:text-blue-400 transition-colors">
              NWS warnings
            </a>
            {' '}and local emergency management.{' '}
            <Link to="/terms" className="text-blue-400/70 underline underline-offset-2 hover:text-blue-400 transition-colors">
              Terms &amp; Disclaimer
            </Link>
          </p>
        </div>
      </div>

      <div className="py-6">
        <div className="max-w-6xl mx-auto px-4 flex flex-col sm:flex-row items-center justify-between gap-4">
          <div className="flex items-center gap-2 text-base-content/40 text-sm">
            <CloudLightning size={14} className="text-primary" />
            <span>CALM — Climate Assessment &amp; Logging Monitor</span>
          </div>
          <nav className="flex flex-wrap justify-center gap-4 text-sm text-base-content/40">
            {NAV_ITEMS.map(({ to, label }) => (
              <Link key={to} to={to} className="hover:text-base-content/70 transition-colors">{label}</Link>
            ))}
            <Link to="/terms" className="hover:text-base-content/70 transition-colors">Terms</Link>
          </nav>
          <p className="text-xs text-base-content/30">&copy; {new Date().getFullYear()} CALM. All rights reserved.</p>
        </div>
      </div>
    </footer>
  );
}

interface PageLayoutProps {
  children: React.ReactNode;
  className?: string;
}

export function PageLayout({ children, className = '' }: PageLayoutProps) {
  return (
    <div className="min-h-screen flex flex-col bg-base-100 text-base-content overflow-x-hidden">
      <SiteNav />
      <main className={`flex-1 ${className}`}>
        {children}
      </main>
      <Footer />
    </div>
  );
}
