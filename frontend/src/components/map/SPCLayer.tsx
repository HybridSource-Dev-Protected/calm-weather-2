import { GeoJSON } from 'react-leaflet';
import type { Layer, PathOptions } from 'leaflet';
import { useSpcOutlook } from '@/hooks/useQueries';
import { useMapStore } from '@/stores/mapStore';
import { SPC_COLORS } from '@/utils/riskColors';

export function SPCLayer() {
  const spcEnabled = useMapStore((s) => s.spcEnabled);
  const spcDay = useMapStore((s) => s.spcDay);
  const setSpcSelected = useMapStore((s) => s.setSpcSelected);
  const { data } = useSpcOutlook(spcDay, spcEnabled);

  if (!spcEnabled || !data) return null;

  const style = (feature?: GeoJSON.Feature): PathOptions => {
    const label: string = (feature?.properties as { LABEL?: string })?.LABEL ?? '';
    const colors = SPC_COLORS[label] ?? SPC_COLORS['TSTM'];
    return {
      fillColor: colors.fill.replace(/rgba\(([^)]+)\)/, 'rgb($1)'),
      fillOpacity: 0.25,
      color: colors.stroke,
      weight: 2,
      opacity: 0.9,
    };
  };

  const onEachFeature = (feature: GeoJSON.Feature, layer: Layer) => {
    const label: string = (feature.properties as { LABEL?: string })?.LABEL ?? '';
    const config = SPC_COLORS[label];
    if (config) {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      (layer as any).bindTooltip(`SPC Day ${spcDay}: ${config.label} Risk`, { sticky: true });
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      (layer as any).on('click', (e: any) => {
        e.originalEvent?.stopPropagation();
        setSpcSelected({
          label,
          properties: (feature.properties ?? {}) as Record<string, unknown>,
        });
      });
    }
  };

  return (
    <GeoJSON
      key={`spc-${spcDay}-${JSON.stringify(data).slice(0, 50)}`}
      data={data}
      style={style}
      onEachFeature={onEachFeature}
    />
  );
}
