import { create } from 'zustand';

export type SidebarTab = 'predictions' | 'alerts' | 'favorites';
export type DashboardTab = 'accuracy' | 'history';

interface NexradLocation {
  lat: number;
  lon: number;
}

interface UIState {
  sidebarTab: SidebarTab;
  sidebarOpen: boolean;
  dashboardOpen: boolean;
  dashboardTab: DashboardTab;
  nexradModalOpen: boolean;
  nexradLocation: NexradLocation | null;
  gaugeOpen: boolean;
  settingsOpen: boolean;
  tourOpen: boolean;
}

interface UIActions {
  setSidebarTab: (tab: SidebarTab) => void;
  setSidebarOpen: (open: boolean) => void;
  toggleSidebar: () => void;
  setDashboardOpen: (open: boolean) => void;
  toggleDashboard: () => void;
  setDashboardTab: (tab: DashboardTab) => void;
  setNexradModalOpen: (open: boolean, location?: NexradLocation) => void;
  setGaugeOpen: (open: boolean) => void;
  toggleGauge: () => void;
  setSettingsOpen: (open: boolean) => void;
  setTourOpen: (open: boolean) => void;
}

type UIStore = UIState & UIActions;

export const useUIStore = create<UIStore>((set) => ({
  sidebarTab: 'predictions',
  sidebarOpen: true,
  dashboardOpen: false,
  dashboardTab: 'accuracy',
  nexradModalOpen: false,
  nexradLocation: null,
  gaugeOpen: true,
  settingsOpen: false,
  tourOpen: false,

  setSidebarTab: (sidebarTab) => set({ sidebarTab }),
  setSidebarOpen: (sidebarOpen) => set({ sidebarOpen }),
  toggleSidebar: () => set((state) => ({ sidebarOpen: !state.sidebarOpen })),
  setDashboardOpen: (dashboardOpen) => set({ dashboardOpen }),
  toggleDashboard: () => set((state) => ({ dashboardOpen: !state.dashboardOpen })),
  setDashboardTab: (dashboardTab) => set({ dashboardTab }),
  setNexradModalOpen: (nexradModalOpen, location) =>
    set({ nexradModalOpen, nexradLocation: location ?? null }),
  setGaugeOpen: (gaugeOpen) => set({ gaugeOpen }),
  toggleGauge: () => set((state) => ({ gaugeOpen: !state.gaugeOpen })),
  setSettingsOpen: (settingsOpen) => set({ settingsOpen }),
  setTourOpen: (tourOpen) => set({ tourOpen }),
}));
