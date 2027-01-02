import { Pause, Play, SkipForward } from 'lucide-react';
import { useMapStore } from '@/stores/mapStore';

function formatTime(unix: number) {
  return new Date(unix * 1000).toLocaleTimeString([], {
    hour: '2-digit', minute: '2-digit', hour12: true,
  });
}

export function RadarControls() {
  const radarEnabled  = useMapStore((s) => s.radarEnabled);
  const radarSource   = useMapStore((s) => s.radarSource);
  const frameIndex    = useMapStore((s) => s.radarFrameIndex);
  const frameCount    = useMapStore((s) => s.radarFrameCount);
  const frameTimes    = useMapStore((s) => s.radarFrameTimes);
  const playing       = useMapStore((s) => s.radarPlaying);
  const setFrameIndex = useMapStore((s) => s.setRadarFrameIndex);
  const setPlaying    = useMapStore((s) => s.setRadarPlaying);

  if (!radarEnabled) return null;

  // IEM is always live — no frame history to scrub
  if (radarSource === 'iem') {
    return (
      <div
        className="absolute bottom-16 left-1/2 -translate-x-1/2 z-[400] pointer-events-auto"
        onClick={(e) => e.stopPropagation()}
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-2 bg-black/70 backdrop-blur-md border border-base-300/40 rounded-xl px-3 py-1.5 shadow-xl select-none">
          <span className="flex items-center gap-1.5 text-[11px] font-bold text-error">
            <span className="w-1.5 h-1.5 rounded-full bg-error animate-pulse" />
            LIVE · current frame only · no loop
          </span>
        </div>
      </div>
    );
  }

  // RainViewer — show playback controls only once frames are loaded
  if (frameCount === 0) return null;

  const isLatest    = frameIndex === frameCount - 1;
  const currentTime = frameTimes[frameIndex];

  return (
    <div
      className="absolute bottom-16 left-1/2 -translate-x-1/2 z-[400] pointer-events-auto"
      onClick={(e) => e.stopPropagation()}
      onMouseDown={(e) => e.stopPropagation()}
    >
      <div className="flex items-center gap-2 bg-black/70 backdrop-blur-md border border-base-300/40 rounded-xl px-3 py-2 shadow-xl select-none">
        <button
          onClick={() => setPlaying(!playing)}
          className="btn btn-xs btn-ghost btn-circle text-base-content/80 hover:text-base-content"
          title={playing ? 'Pause' : 'Play'}
        >
          {playing ? <Pause size={13} /> : <Play size={13} />}
        </button>

        <input
          type="range"
          min={0}
          max={frameCount - 1}
          value={frameIndex}
          onChange={(e) => {
            setPlaying(false);
            setFrameIndex(Number(e.target.value));
          }}
          className="range range-xs range-primary w-32 sm:w-48"
        />

        <span className="text-[11px] font-mono text-base-content/70 w-16 text-center tabular-nums">
          {currentTime ? formatTime(currentTime) : '--:--'}
        </span>

        {!isLatest && (
          <button
            onClick={() => { setFrameIndex(frameCount - 1); setPlaying(true); }}
            className="btn btn-xs btn-ghost btn-circle text-base-content/50 hover:text-base-content"
            title="Jump to latest"
          >
            <SkipForward size={13} />
          </button>
        )}

        {isLatest && (
          <span className="flex items-center gap-1 text-[10px] font-bold text-error">
            <span className={`w-1.5 h-1.5 rounded-full bg-error ${playing ? 'animate-pulse' : ''}`} />
            LIVE
          </span>
        )}
      </div>
    </div>
  );
}
