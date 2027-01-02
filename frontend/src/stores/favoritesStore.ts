import { create } from 'zustand';
import { persist } from 'zustand/middleware';

export interface Favorite {
  id: string;
  name: string;
  address: string;
  lat: number;
  lon: number;
  addedAt: string;
}

interface FavoritesState {
  favorites: Favorite[];
}

interface FavoritesActions {
  addFavorite: (fav: Omit<Favorite, 'id' | 'addedAt'>) => void;
  removeFavorite: (id: string) => void;
  hasFavorite: (lat: number, lon: number) => boolean;
}

type FavoritesStore = FavoritesState & FavoritesActions;

export const useFavoritesStore = create<FavoritesStore>()(
  persist(
    (set, get) => ({
      favorites: [],

      addFavorite: (fav) =>
        set((state) => ({
          favorites: [
            ...state.favorites,
            {
              ...fav,
              id: `fav-${Date.now()}`,
              addedAt: new Date().toISOString(),
            },
          ],
        })),

      removeFavorite: (id) =>
        set((state) => ({
          favorites: state.favorites.filter((f) => f.id !== id),
        })),

      hasFavorite: (lat, lon) =>
        get().favorites.some(
          (f) => Math.abs(f.lat - lat) < 0.01 && Math.abs(f.lon - lon) < 0.01
        ),
    }),
    { name: 'calm-favorites' }
  )
);
