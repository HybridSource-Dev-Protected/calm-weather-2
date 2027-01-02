import { useMapEvents } from 'react-leaflet';
import { useMapStore } from '@/stores/mapStore';

export function InspectorLayer() {
  const inspectorEnabled  = useMapStore((s) => s.inspectorEnabled);
  const setInspectorPoint = useMapStore((s) => s.setInspectorPoint);

  useMapEvents({
    mousemove: (e) => {
      if (!inspectorEnabled) return;
      setInspectorPoint({ lat: e.latlng.lat, lon: e.latlng.lng });
    },
    mouseout: () => setInspectorPoint(null),
  });

  return null;
}
