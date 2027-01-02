import { useEffect, useRef } from 'react';
import { useMap } from 'react-leaflet';
import L from 'leaflet';
import { useRainViewerFrames, type RainViewerFrame } from '@/hooks/useQueries';
import { useMapStore } from '@/stores/mapStore';

const RADAR_OPACITY = 0.75;
const FRAME_MS      = 600;
const TILE_SIZE     = 512;

// IEM NEXRAD composite — MRMS-based multi-radar mosaic, updated every ~5 min.
// Cleaner composite than single-site renders; no animation API so it's always "now".
const IEM_TILE_URL = 'https://mesonet.agron.iastate.edu/cache/tile.py/1.0.0/nexrad-n0q-900913/{z}/{x}/{y}.png';
const IEM_REFRESH_MS = 5 * 60 * 1000; // 5 min

const BLANK_PNG =
  'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==';

// Tiles go through our backend proxy which Redis-caches each tile.
// After first loop all tiles serve from nginx disk cache — no more 429s.
function proxyUrl(frame: RainViewerFrame): string {
  const path = frame.path.startsWith('/') ? frame.path.slice(1) : frame.path;
  return `/api/rainviewer/tile/${path}/{z}/{x}/{y}`;
}

function makeLayer(map: L.Map, frame: RainViewerFrame, opacity: number): L.TileLayer {
  return L.tileLayer(proxyUrl(frame), {
    opacity,
    zIndex: 200,
    tileSize: TILE_SIZE,
    zoomOffset: -1,
    minZoom: 1,
    maxNativeZoom: 8,
    maxZoom: 18,
    errorTileUrl: BLANK_PNG,
    attribution: '&copy; <a href="https://www.rainviewer.com/">RainViewer</a>',
  }).addTo(map);
}

// ── IEM static layer ──────────────────────────────────────────────────────────
function IemLayer() {
  const map = useMap();
  const layerRef = useRef<L.TileLayer | null>(null);

  useEffect(() => {
    const buildUrl = () =>
      IEM_TILE_URL + `?ts=${Math.floor(Date.now() / IEM_REFRESH_MS)}`;

    layerRef.current = L.tileLayer(buildUrl(), {
      opacity: RADAR_OPACITY,
      zIndex: 200,
      tileSize: 256,
      minZoom: 1,
      maxNativeZoom: 8,
      maxZoom: 18,
      errorTileUrl: BLANK_PNG,
      attribution: '&copy; <a href="https://mesonet.agron.iastate.edu/">IEM / MRMS</a>',
    }).addTo(map);

    // Auto-refresh every 5 min by swapping the URL (forces tile re-fetch)
    const timer = setInterval(() => {
      layerRef.current?.setUrl(buildUrl());
    }, IEM_REFRESH_MS);

    // Signal to controls: IEM has no frame history — use 0 frames
    useMapStore.getState().setRadarFrameCount(0);
    useMapStore.getState().setRadarFrameTimes([]);

    return () => {
      clearInterval(timer);
      if (layerRef.current) {
        map.removeLayer(layerRef.current);
        layerRef.current = null;
      }
      useMapStore.getState().setRadarFrameCount(0);
      useMapStore.getState().setRadarFrameTimes([]);
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return null;
}

// ── RainViewer animated layer ─────────────────────────────────────────────────
function RainViewerLayer({ frames }: { frames: RainViewerFrame[] }) {
  const map = useMap();

  useEffect(() => {
    if (frames.length === 0) return;

    let cur = frames.length - 1;

    let active  = makeLayer(map, frames[cur], RADAR_OPACITY);
    let standby = makeLayer(map, frames[(cur + 1) % frames.length], 0);

    let standbyReady = false;
    const onStandbyLoad = () => { standbyReady = true; };
    standby.on('load', onStandbyLoad);

    let timer: ReturnType<typeof setInterval> | null = null;

    const showFrame = (i: number) => {
      if (!standbyReady) return;
      standby.setOpacity(RADAR_OPACITY);
      active.setOpacity(0);
      [active, standby] = [standby, active];
      standbyReady = false;
      standby.off('load', onStandbyLoad);
      standby.on('load', onStandbyLoad);
      standby.setUrl(proxyUrl(frames[(i + 1) % frames.length]));
      cur = i;
      useMapStore.getState().setRadarFrameIndex(i);
    };

    const startTicker = () => {
      if (timer !== null) return;
      timer = setInterval(() => showFrame((cur + 1) % frames.length), FRAME_MS);
    };

    const stopTicker = () => {
      if (timer !== null) { clearInterval(timer); timer = null; }
    };

    useMapStore.getState().setRadarFrameCount(frames.length);
    useMapStore.getState().setRadarFrameTimes(frames.map((f) => f.time));
    useMapStore.getState().setRadarPlaying(true);
    startTicker();

    const unsub = useMapStore.subscribe((state) => {
      if (state.radarPlaying) {
        startTicker();
      } else {
        stopTicker();
        if (state.radarFrameIndex !== cur) {
          active.setUrl(proxyUrl(frames[state.radarFrameIndex]));
          standby.setUrl(proxyUrl(frames[(state.radarFrameIndex + 1) % frames.length]));
          cur = state.radarFrameIndex;
        }
      }
    });

    return () => {
      stopTicker();
      unsub();
      map.removeLayer(active);
      map.removeLayer(standby);
      useMapStore.getState().setRadarFrameCount(0);
      useMapStore.getState().setRadarFrameTimes([]);
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [frames.map((f) => f.path).join(',')]);

  return null;
}

// ── Public component ──────────────────────────────────────────────────────────
export function RadarLayer() {
  const radarEnabled = useMapStore((s) => s.radarEnabled);
  const radarSource  = useMapStore((s) => s.radarSource);
  const { data }     = useRainViewerFrames(radarEnabled && radarSource === 'rainviewer');

  const frames = data?.frames ?? [];

  useEffect(() => {
    if (radarEnabled) return;
    useMapStore.getState().setRadarFrameCount(0);
    useMapStore.getState().setRadarFrameTimes([]);
  }, [radarEnabled]);

  if (!radarEnabled) return null;

  if (radarSource === 'iem') return <IemLayer />;

  return <RainViewerLayer frames={frames} />;
}
