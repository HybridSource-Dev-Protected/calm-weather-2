import React from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { Tabs } from '@/components/ui/Tabs';
import { PredictionList } from '@/components/predictions/PredictionList';
import { AlertList } from '@/components/alerts/AlertList';
import { FavoritesPanel } from '@/components/favorites/FavoritesPanel';
import { GaugePanel } from '@/components/gauges/GaugePanel';
import { useUIStore } from '@/stores/uiStore';
import { useMapStore } from '@/stores/mapStore';
import { useFavoritesStore } from '@/stores/favoritesStore';
import { usePredictions, useAlerts } from '@/hooks/useQueries';
import { api } from '@/api/client';
import type { GaugeData } from '@/components/gauges/GaugePanel';

export function Sidebar() {
  const sidebarTab = useUIStore((s) => s.sidebarTab);
  const setSidebarTab = useUIStore((s) => s.setSidebarTab);
  const sidebarOpen = useUIStore((s) => s.sidebarOpen);
  const setSidebarOpen = useUIStore((s) => s.setSidebarOpen);
  const toggleSidebar = useUIStore((s) => s.toggleSidebar);
  const selectedPrediction = useMapStore((s) => s.selectedPrediction);
  const clickedPoint = useMapStore((s) => s.clickedPoint);

  const { data: predictionsData } = usePredictions();
  const { data: alertsData } = useAlerts();
  const favCount = useFavoritesStore((s) => s.favorites.length);

  // Fetch indices for the clicked map point to drive the gauge panel
  const { data: clickedIndices } = useQuery({
    queryKey: ['indices', clickedPoint?.lat, clickedPoint?.lon],
    queryFn: () => api.indicesAtPoint(clickedPoint!.lat, clickedPoint!.lon),
    enabled: !!clickedPoint,
    staleTime: 5 * 60 * 1000,
  });

  const predCount  = predictionsData?.predictions.filter((p) => p.is_ml_prediction).length ?? 0;
  const alertCount = alertsData?.alerts.length ?? 0;

  const topPrediction =
    selectedPrediction ?? (predictionsData?.predictions[0] ?? null);

  // Clicked-point indices take priority over prediction data
  const gaugeData: GaugeData | null = clickedIndices
    ? {
        cape: clickedIndices.cape_j_kg ?? 0,
        helicity: clickedIndices.helicity_m2_s2 ?? clickedIndices.srh_03_km_m2_s2 ?? 0,
        srh_01km: clickedIndices.srh_01km ?? clickedIndices.srh_01_km_m2_s2 ?? 0,
        wind_shear: clickedIndices.shear_06_km_knots ?? clickedIndices.wind_shear_knots ?? 0,
        stp: clickedIndices.significant_tornado ?? 0,
        scp: clickedIndices.supercell_composite ?? 0,
        lapse_rate: 0,
        source: `${clickedPoint!.lat.toFixed(2)}°, ${clickedPoint!.lon.toFixed(2)}°`,
      }
    : topPrediction
    ? {
        cape: topPrediction.cape ?? 0,
        helicity: topPrediction.helicity ?? 0,
        srh_01km: topPrediction.srh_01km ?? 0,
        wind_shear: topPrediction.wind_shear ?? 0,
        stp: topPrediction.stp ?? 0,
        scp: topPrediction.scp ?? 0,
        lapse_rate: topPrediction.lapse_rate ?? 0,
        source: topPrediction.nearest_city
          ? `${topPrediction.nearest_city}, ${topPrediction.state ?? ''}`
          : topPrediction.lat != null
          ? `${topPrediction.lat.toFixed(2)}°, ${topPrediction.lon.toFixed(2)}°`
          : 'unknown location',
      }
    : null;

  const tabs = [
    { id: 'predictions', label: 'Predictions', count: predCount },
    { id: 'alerts',      label: 'Alerts',      count: alertCount },
    { id: 'favorites',   label: 'Favorites',   count: favCount },
  ];

  return (
    <>
      {/* Mobile backdrop */}
      {sidebarOpen && (
        <div
          className="fixed inset-0 z-[290] bg-black/60 backdrop-blur-sm md:hidden"
          onClick={() => setSidebarOpen(false)}
        />
      )}

      {/* Sidebar panel */}
      <aside
        className={`
          flex-col overflow-hidden bg-base-200 border-r border-base-300
          fixed top-14 bottom-0 left-0 z-[300] w-[85vw] max-w-[380px]
          transform transition-transform duration-200 ease-in-out
          md:relative md:top-auto md:bottom-auto md:z-auto
          md:transition-all md:duration-200
          ${sidebarOpen
            ? 'flex translate-x-0 md:w-[380px] md:flex-shrink-0'
            : '-translate-x-full md:translate-x-0 md:w-0 md:flex-shrink-0 md:border-r-0'}
        `}
      >
        {/* Tab bar with collapse button */}
        <div className="flex items-center border-b border-base-300 flex-shrink-0 bg-base-300/20">
          <div className="flex-1">
            <Tabs
              tabs={tabs}
              active={sidebarTab}
              onChange={(id) => setSidebarTab(id as 'predictions' | 'alerts' | 'favorites')}
            />
          </div>
          {/* Desktop collapse button */}
          <button
            onClick={toggleSidebar}
            className="hidden md:flex items-center justify-center w-8 self-stretch flex-shrink-0 text-base-content/30 hover:text-base-content hover:bg-neutral/60 transition-colors border-l border-base-300"
            title="Collapse panel"
          >
            <ChevronLeft size={14} />
          </button>
        </div>

        {/* Scrollable content */}
        <div className="flex-1 overflow-y-auto min-h-0">
          {sidebarTab === 'predictions' && <PredictionList />}
          {sidebarTab === 'alerts'      && <AlertList />}
          {sidebarTab === 'favorites'   && <FavoritesPanel />}
        </div>

        {/* Gauge panel at bottom — hide on favorites tab */}
        {sidebarTab !== 'favorites' && <GaugePanel data={gaugeData} />}
      </aside>

      {/* Desktop expand button — shown when sidebar is collapsed */}
      {!sidebarOpen && (
        <button
          onClick={toggleSidebar}
          className="hidden md:flex items-center justify-center w-6 h-full bg-base-200 border-r border-base-300 text-base-content/30 hover:text-base-content hover:bg-neutral/60 transition-colors z-[300] flex-shrink-0"
          title="Expand panel"
        >
          <ChevronRight size={14} />
        </button>
      )}
    </>
  );
}
