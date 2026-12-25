import { create } from 'zustand';
import { normalizeErrorMessage } from '../utils/errorMessage';

export interface ToastItem {
  id: string;
  type: 'success' | 'error' | 'info' | 'warning';
  message: string;
  duration?: number;
}

interface UIState {
  sidebarOpen: boolean;
  toasts: ToastItem[];

  toggleSidebar: () => void;
  setSidebarOpen: (open: boolean) => void;
  addToast: (message: unknown, type?: 'success' | 'error' | 'info' | 'warning', duration?: number) => void;
  removeToast: (id: string) => void;
}

export const useUIStore = create<UIState>((set) => ({
  sidebarOpen: false,
  toasts: [],

  toggleSidebar: () => set((state) => ({ sidebarOpen: !state.sidebarOpen })),
  setSidebarOpen: (open: boolean) => set({ sidebarOpen: open }),

  addToast: (message: unknown, type = 'info', duration = 4000) => {
    const id = Math.random().toString(36).substring(2, 9);
    const safeMessage = normalizeErrorMessage(message);
    set((state) => ({
      toasts: [...state.toasts, { id, type, message: safeMessage, duration }],
    }));

    if (duration > 0) {
      setTimeout(() => {
        set((state) => ({
          toasts: state.toasts.filter((t) => t.id !== id),
        }));
      }, duration);
    }
  },

  removeToast: (id: string) => {
    set((state) => ({
      toasts: state.toasts.filter((t) => t.id !== id),
    }));
  },
}));
