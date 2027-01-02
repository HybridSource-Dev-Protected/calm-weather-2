import { useEffect, useRef } from 'react';
import { useMap } from 'react-leaflet';
import L from 'leaflet';
import { useMapStore } from '@/stores/mapStore';

// IEM MRMS Hybrid Scan Reflectivity — MRMS multi-sensor composite, updated every ~2 min.
// Better gap-filling than single-site NEXRAD, especially in beam-blockage areas.
// Note: MRMS rotation/azimuthal shear is not publicly available as a tile layer from IEM.
const MRMS_TILE_URL =
  'https://mesonet.agron.iastate.edu/cache/tile.py/1.0.0/q2-hsr/{z}/{x}/{y}.png';

const MRMS_REFRESH_MS = 2 * 60 * 1000; // 2 min — matches MRMS update cycle

const BLANK_PNG =
  'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==';

export function MrmsLayer() {
  const map         = useMap();
  const mrmsEnabled = useMapStore((s) => s.mrmsEnabled);
  const layerRef    = useRef<L.TileLayer | null>(null);

  useEffect(() => {
    if (!mrmsEnabled) {
      if (layerRef.current) {
        map.removeLayer(layerRef.current);
        layerRef.current = null;
      }
      return;
    }

    const buildUrl = () =>
      MRMS_TILE_URL + `?ts=${Math.floor(Date.now() / MRMS_REFRESH_MS)}`;

    layerRef.current = L.tileLayer(buildUrl(), {
      opacity: 0.85,
      zIndex: 210,   // above radar (200), below markers
      tileSize: 256,
      minZoom: 1,
      maxNativeZoom: 8,
      maxZoom: 18,
      errorTileUrl: BLANK_PNG,
      attribution: '&copy; <a href="https://mesonet.agron.iastate.edu/">IEM / MRMS</a>',
    }).addTo(map);

    const timer = setInterval(() => {
      layerRef.current?.setUrl(buildUrl());
    }, MRMS_REFRESH_MS);

    return () => {
      clearInterval(timer);
      if (layerRef.current) {
        map.removeLayer(layerRef.current);
        layerRef.current = null;
      }
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mrmsEnabled]);

  return null;
}
