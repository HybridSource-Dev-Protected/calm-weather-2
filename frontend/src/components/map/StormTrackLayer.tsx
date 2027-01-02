import React from 'react';
import { Polyline, Marker, Tooltip } from 'react-leaflet';
import L from 'leaflet';
import { useQuery } from '@tanstack/react-query';
import { RISK_CONFIG } from '@/utils/riskColors';
import type { RiskLevel } from '@/api/types';

interface Position { lat: number; lon: number; }
interface Motion {
  bearing_deg: number;
  speed_kmh: number;
  speed_mph: number;
  projected_15m: Position;
  projected_30m: Position;
}
interface StormTrack {
  risk_level: string;
  probability: number;
  positions: Position[];
  motion: Motion;
}

async function fetchStormTracks(): Promise<{ tracks: StormTrack[] }> {
  const res = await fetch('/api/tornado/storm-tracks');
  if (!res.ok) throw new Error('storm-tracks fetch failed');
  return res.json();
}

// Cardinal direction from bearing
function cardinal(deg: number): string {
  return ['N','NE','E','SE','S','SW','W','NW'][Math.round(deg / 45) % 8];
}

// Animated arrowhead DivIcon at projected endpoint
function arrowIcon(bearingDeg: number, color: string): L.DivIcon {
  const html = `
    <div style="
      transform:rotate(${bearingDeg}deg);
      color:${color};
      font-size:20px;
      line-height:1;
      filter:drop-shadow(0 1px 3px rgba(0,0,0,0.7));
      pointer-events:none;
    ">▲</div>`;
  return L.divIcon({ html, className: '', iconAnchor: [10, 10] });
}

// Mid-track speed label DivIcon
function speedIcon(speedMph: number, dir: string, color: string): L.DivIcon {
  const html = `
    <div style="
      background:rgba(10,14,23,0.85);
      border:1px solid ${color};
      border-radius:5px;
      padding:2px 6px;
      font-size:10px;
      font-weight:700;
      color:${color};
      white-space:nowrap;
      pointer-events:none;
      box-shadow:0 2px 6px rgba(0,0,0,0.5);
    ">${speedMph} mph ${dir}</div>`;
  return L.divIcon({ html, className: '', iconAnchor: [0, 10] });
}

function SingleTrack({ track }: { track: StormTrack }) {
  const cfg   = RISK_CONFIG[track.risk_level as RiskLevel] ?? RISK_CONFIG['low'];
  const color = cfg.bg;
  const { positions, motion } = track;

  const pastLine = positions.map((p) => [p.lat, p.lon] as [number, number]);
  const projLine: [number, number][] = [
    [positions[positions.length - 1].lat, positions[positions.length - 1].lon],
    [motion.projected_15m.lat, motion.projected_15m.lon],
    [motion.projected_30m.lat, motion.projected_30m.lon],
  ];

  // Speed label at midpoint of projected track
  const midLat = (projLine[0][0] + projLine[2][0]) / 2;
  const midLon = (projLine[0][1] + projLine[2][1]) / 2;
  const dir    = cardinal(motion.bearing_deg);

  return (
    <>
      {/* Past track — solid */}
      <Polyline
        positions={pastLine}
        pathOptions={{ color, weight: 3, opacity: 0.85, lineCap: 'round', lineJoin: 'round' }}
      />

      {/* Projected track — dashed */}
      <Polyline
        positions={projLine}
        pathOptions={{ color, weight: 2, opacity: 0.55, dashArray: '8 6', lineCap: 'round' }}
      >
        <Tooltip sticky>
          {Math.round(track.probability * 100)}% probability · {motion.speed_mph} mph {dir}
        </Tooltip>
      </Polyline>

      {/* Arrowhead at 30-min projected position */}
      <Marker
        position={[motion.projected_30m.lat, motion.projected_30m.lon]}
        icon={arrowIcon(motion.bearing_deg, color)}
        interactive={false}
      />

      {/* Speed label */}
      <Marker
        position={[midLat, midLon]}
        icon={speedIcon(motion.speed_mph, dir, color)}
        interactive={false}
      />
    </>
  );
}

interface Props { enabled: boolean; }

export function StormTrackLayer({ enabled }: Props) {
  const { data, isLoading } = useQuery({
    queryKey: ['stormTracks'],
    queryFn: fetchStormTracks,
    enabled,
    refetchInterval: 5 * 60 * 1000,
    staleTime:       4 * 60 * 1000,
  });

  if (!enabled) return null;

  const tracks = data?.tracks ?? [];

  return (
    <>
      {tracks.map((track, i) => (
        <SingleTrack key={i} track={track} />
      ))}

      {/* Overlay message when enabled but no tracks available */}
      {enabled && !isLoading && tracks.length === 0 && (
        <div
          className="absolute top-14 left-1/2 -translate-x-1/2 z-[450] pointer-events-none"
          style={{ maxWidth: 340 }}
        >
          <div className="bg-black/75 backdrop-blur border border-cyan-800/50 rounded-xl px-4 py-3 text-center shadow-lg">
            <div className="text-xs font-semibold text-cyan-400 mb-1">No active storm tracks</div>
            <div className="text-[10px] text-text-muted leading-snug">
              Storm tracking requires the same area to be flagged across 2+ consecutive 5-minute scans.
              Tracks appear automatically during active severe weather.
            </div>
          </div>
        </div>
      )}
    </>
  );
}
