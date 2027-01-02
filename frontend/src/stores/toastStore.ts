import { create } from 'zustand';

export interface Toast {
  id: string;
  risk_level: 'high' | 'extreme';
  location: string;
  probability: number;
  lat: number;
  lon: number;
  createdAt: number;
}

interface ToastStore {
  toasts: Toast[];
  addToast: (toast: Omit<Toast, 'createdAt'>) => void;
  removeToast: (id: string) => void;
}

export const useToastStore = create<ToastStore>((set) => ({
  toasts: [],
  addToast: (toast) =>
    set((state) => ({
      toasts: [
        ...state.toasts.filter((t) => t.id !== toast.id), // dedupe by prediction id
        { ...toast, createdAt: Date.now() },
      ].slice(-5), // keep at most 5
    })),
  removeToast: (id) =>
    set((state) => ({ toasts: state.toasts.filter((t) => t.id !== id) })),
}));
