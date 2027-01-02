import { useEffect, useRef } from 'react';
import { useMap } from 'react-leaflet';
import type { Prediction } from '@/api/types';

// RGB tuples for each risk level
const RISK_RGB: Record<string, [number, number, number]> = {
  extreme:    [220,  38,  38],
  high:       [249, 115,  22],
  moderate:   [234, 179,   8],
  low:        [74,  222,  128],
  'very-low': [96,  165, 250],
};

// Geographic blob radius in metres — large enough to show regional risk
const BLOB_RADIUS_M = 150_000;

function metersToPixels(map: ReturnType<typeof useMap>, lat: number, meters: number): number {
  const zoom = map.getZoom();
  // metres per pixel at this latitude and zoom
  const mpp = (40075016.686 * Math.cos((lat * Math.PI) / 180)) / Math.pow(2, zoom + 8);
  return meters / mpp;
}

function drawHeatmap(
  ctx: CanvasRenderingContext2D,
  map: ReturnType<typeof useMap>,
  predictions: Prediction[],
) {
  const size = map.getSize();
  ctx.canvas.width  = size.x;
  ctx.canvas.height = size.y;
  ctx.clearRect(0, 0, size.x, size.y);

  for (const p of predictions) {
    const rgb   = RISK_RGB[p.risk_level] ?? [180, 180, 180];
    const prob  = Math.max(0.05, Math.min(1, p.tornado_probability));
    const pt    = map.latLngToContainerPoint([p.lat, p.lon]);
    const r     = metersToPixels(map, p.lat, BLOB_RADIUS_M);

    const grad = ctx.createRadialGradient(pt.x, pt.y, 0, pt.x, pt.y, r);
    grad.addColorStop(0,   `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${(prob * 0.55).toFixed(2)})`);
    grad.addColorStop(0.35,`rgba(${rgb[0]},${rgb[1]},${rgb[2]},${(prob * 0.30).toFixed(2)})`);
    grad.addColorStop(0.7, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${(prob * 0.10).toFixed(2)})`);
    grad.addColorStop(1,   `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0)`);

    ctx.beginPath();
    ctx.arc(pt.x, pt.y, r, 0, Math.PI * 2);
    ctx.fillStyle = grad;
    ctx.fill();
  }
}

interface Props {
  predictions: Prediction[];
  enabled: boolean;
}

export function HeatmapLayer({ predictions, enabled }: Props) {
  const map = useMap();
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    if (!enabled || predictions.length === 0) {
      if (canvasRef.current) {
        canvasRef.current.remove();
        canvasRef.current = null;
      }
      return;
    }

    // Create canvas in the overlay pane so it sits above tiles but below markers
    if (!canvasRef.current) {
      const canvas = document.createElement('canvas');
      canvas.style.cssText = [
        'position:absolute',
        'top:0',
        'left:0',
        'pointer-events:none',
        'z-index:200',
      ].join(';');
      map.getPanes().overlayPane!.appendChild(canvas);
      canvasRef.current = canvas;
    }

    const ctx = canvasRef.current.getContext('2d')!;

    const redraw = () => drawHeatmap(ctx, map, predictions);

    map.on('move zoom resize viewreset', redraw);
    redraw();

    return () => {
      map.off('move zoom resize viewreset', redraw);
      if (canvasRef.current) {
        canvasRef.current.remove();
        canvasRef.current = null;
      }
    };
  }, [map, predictions, enabled]);

  return null;
}
