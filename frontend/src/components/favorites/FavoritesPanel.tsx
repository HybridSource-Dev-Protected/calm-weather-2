import React, { useState, useRef, useEffect } from 'react';
import { Star, Search, MapPin, Trash2, Loader2, X } from 'lucide-react';
import { useFavoritesStore } from '@/stores/favoritesStore';
import { useMapStore } from '@/stores/mapStore';

interface NominatimResult {
  place_id: number;
  display_name: string;
  lat: string;
  lon: string;
  address?: {
    house_number?: string;
    road?: string;
    city?: string;
    town?: string;
    village?: string;
    county?: string;
    state?: string;
    country?: string;
  };
}

function getShortName(result: NominatimResult): string {
  const a = result.address;
  if (!a) return result.display_name.split(',')[0];
  // Use street address when available (e.g. "912 Picardy Pl, New Lenox")
  const street = [a.house_number, a.road].filter(Boolean).join(' ');
  const city = a.city || a.town || a.village || '';
  if (street && city) return `${street}, ${city}`;
  if (street) return street;
  return city || result.display_name.split(',')[0];
}

export function FavoritesPanel() {
  const { favorites, addFavorite, removeFavorite, hasFavorite } = useFavoritesStore();
  const setCenter = useMapStore((s) => s.setCenter);
  const setClickedPoint = useMapStore((s) => s.setClickedPoint);

  const [query, setQuery] = useState('');
  const [results, setResults] = useState<NominatimResult[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState('');
  const [showResults, setShowResults] = useState(false);

  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!query.trim() || query.length < 3) {
      setResults([]);
      setShowResults(false);
      return;
    }

    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(async () => {
      setSearching(true);
      setSearchError('');
      try {
        const url = `https://nominatim.openstreetmap.org/search?q=${encodeURIComponent(query)}&format=json&limit=5&addressdetails=1&countrycodes=us`;
        const res = await fetch(url, {
          headers: { 'Accept-Language': 'en' },
        });
        const data: NominatimResult[] = await res.json();
        setResults(data);
        setShowResults(true);
      } catch {
        setSearchError('Search failed. Check your connection.');
      } finally {
        setSearching(false);
      }
    }, 400);

    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
    };
  }, [query]);

  function handleSelectResult(result: NominatimResult) {
    const lat = parseFloat(result.lat);
    const lon = parseFloat(result.lon);
    setCenter([lat, lon], 10);
    setClickedPoint({ lat, lon });
    setQuery('');
    setShowResults(false);
  }

  function handleSaveFavorite(result: NominatimResult) {
    const lat = parseFloat(result.lat);
    const lon = parseFloat(result.lon);
    addFavorite({
      name: getShortName(result),
      address: result.display_name,
      lat,
      lon,
    });
    setQuery('');
    setShowResults(false);
  }

  function handleGoToFavorite(lat: number, lon: number) {
    setCenter([lat, lon], 10);
    setClickedPoint({ lat, lon });
  }

  return (
    <div className="flex flex-col h-full">
      {/* Search bar */}
      <div className="p-3 border-b border-base-300 relative">
        <div className="relative">
          <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-base-content/40 pointer-events-none" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search address or city..."
            className="w-full pl-8 pr-8 py-2 text-sm bg-base-200 border border-base-300 rounded text-base-content placeholder-base-content/40 focus:outline-none focus:border-primary"
          />
          {searching && (
            <Loader2 size={14} className="absolute right-2.5 top-1/2 -translate-y-1/2 text-base-content/40 animate-spin" />
          )}
          {!searching && query && (
            <button
              onClick={() => { setQuery(''); setShowResults(false); }}
              className="absolute right-2.5 top-1/2 -translate-y-1/2 text-base-content/40 hover:text-base-content"
            >
              <X size={14} />
            </button>
          )}
        </div>

        {/* Search results dropdown */}
        {showResults && results.length > 0 && (
          <div className="absolute left-3 right-3 top-full mt-1 bg-base-200 border border-base-300 rounded shadow-lg z-50 overflow-hidden">
            {results.map((r) => {
              const lat = parseFloat(r.lat);
              const lon = parseFloat(r.lon);
              const already = hasFavorite(lat, lon);
              return (
                <div
                  key={r.place_id}
                  className="flex items-start gap-2 px-3 py-2 hover:bg-base-300 border-b border-base-300 last:border-0"
                >
                  <button
                    onClick={() => handleSelectResult(r)}
                    className="flex-1 text-left min-w-0"
                  >
                    <div className="text-sm text-base-content font-medium truncate">
                      {getShortName(r)}
                    </div>
                    <div className="text-xs text-base-content/40 truncate">
                      {r.display_name}
                    </div>
                  </button>
                  <button
                    onClick={() => handleSaveFavorite(r)}
                    disabled={already}
                    title={already ? 'Already saved' : 'Save as favorite'}
                    className={`flex-shrink-0 mt-0.5 p-1 rounded transition-colors ${
                      already
                        ? 'text-warning cursor-default'
                        : 'text-base-content/40 hover:text-warning'
                    }`}
                  >
                    <Star size={14} fill={already ? 'currentColor' : 'none'} />
                  </button>
                </div>
              );
            })}
          </div>
        )}

        {showResults && !searching && results.length === 0 && query.length >= 3 && (
          <div className="absolute left-3 right-3 top-full mt-1 bg-base-200 border border-base-300 rounded shadow-lg z-50 px-3 py-2 text-sm text-base-content/40">
            No results found
          </div>
        )}

        {searchError && (
          <p className="mt-1 text-xs text-error">{searchError}</p>
        )}
      </div>

      {/* Favorites list */}
      <div className="flex-1 overflow-y-auto min-h-0">
        {favorites.length === 0 ? (
          <div className="flex flex-col items-center justify-center h-full gap-3 p-6 text-center">
            <Star size={32} className="text-base-content/40" />
            <p className="text-sm text-base-content/40">No saved favorites yet.</p>
            <p className="text-xs text-base-content/40">
              Search for a city or address above and click the star to save it.
            </p>
          </div>
        ) : (
          <ul className="divide-y divide-base-300">
            {favorites.map((fav) => (
              <li
                key={fav.id}
                className="flex items-center gap-2 px-3 py-2.5 hover:bg-base-300 group"
              >
                <button
                  onClick={() => handleGoToFavorite(fav.lat, fav.lon)}
                  className="flex items-center gap-2 flex-1 min-w-0 text-left"
                >
                  <MapPin size={14} className="flex-shrink-0 text-primary" />
                  <div className="min-w-0">
                    <div className="text-sm font-medium text-base-content truncate">
                      {fav.name}
                    </div>
                    <div className="text-xs text-base-content/40 truncate">
                      {fav.address}
                    </div>
                  </div>
                </button>
                <button
                  onClick={() => removeFavorite(fav.id)}
                  title="Remove favorite"
                  className="btn btn-xs btn-ghost btn-circle text-error opacity-0 group-hover:opacity-100 transition-all"
                >
                  <Trash2 size={13} />
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
