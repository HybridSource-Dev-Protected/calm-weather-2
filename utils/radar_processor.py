import numpy as np
from typing import Dict, Any, Optional, Tuple, List
from datetime import datetime
import cv2
from scipy import ndimage
# NOTE: do not import matplotlib.pyplot here. app.py imports this module at
# line 11, which is BEFORE it calls matplotlib.use('Agg') — so a pyplot import
# here selects a backend early and defeats that guard. `feature` and
# `segmentation` were also imported but never used.
from skimage import measure, morphology, filters

class RadarProcessor:
    """Class for processing and analyzing radar data to detect tornadic signatures."""
    
    def __init__(self):
        """Initialize the radar processor."""
        self.reflectivity_threshold = 35  # Reduced from 40 dBZ
        self.velocity_threshold = 12      # Reduced from 15 m/s
        self.hook_reflectivity_threshold = 30  # Reduced from 35 dBZ
        
    def process_radar_data(self, radar_data: Dict[str, Any]) -> Dict[str, Any]:
        """Process radar data and detect weather features.
        
        Args:
            radar_data: Dictionary containing radar data arrays
            
        Returns:
            Dictionary containing processed results with detected features
        """
        try:
            # Extract data arrays
            reflectivity = np.array(radar_data.get('reflectivity', []))
            velocity = np.array(radar_data.get('velocity', []))
            spectrum_width = np.array(radar_data.get('spectrum_width', []))
            
            # Check for empty arrays
            if reflectivity.size == 0 or velocity.size == 0:
                return self._default_empty_results()
            
            # Detect mesocyclones from velocity data
            mesocyclone = self.detect_mesocyclones(velocity, spectrum_width)
            
            # Detect hook echoes from reflectivity data
            hook_echo = self.detect_hook_echoes(reflectivity)
            
            # Calculate storm motion
            storm_motion = self.calculate_storm_motion(radar_data.get('timestamps', []), reflectivity)
            
            # Calculate rotation metrics
            rotation_metrics = self.calculate_rotation_metrics(velocity)
            
            return {
                'mesocyclone': mesocyclone,
                'hook_echo': hook_echo,
                'storm_motion': storm_motion,
                'rotation_metrics': rotation_metrics
            }
            
        except Exception as e:
            print(f"Error processing radar data: {str(e)}")
            return self._default_empty_results()
    
    def _default_empty_results(self) -> Dict[str, Any]:
        """Return default empty results when processing fails."""
        return {
            'mesocyclone': {'detected': False, 'strength': 0.0, 'location': (0, 0), 'diameter': 0, 'depth': 0},
            'hook_echo': {'detected': False, 'confidence': 0.0, 'location': (0, 0)},
            'storm_motion': (0, 0),
            'rotation_metrics': {'max_rotation': 0, 'mean_rotation': 0, 'rotation_area': 0}
        }
    
    def detect_mesocyclones(self, velocity: np.ndarray, spectrum_width: np.ndarray = None) -> Dict[str, Any]:
        """Detect mesocyclones in radar velocity data.
        
        A mesocyclone is characterized by a velocity couplet (adjacent regions of 
        winds moving in opposite directions) in radar velocity data.
        
        Args:
            velocity: Doppler velocity data array (m/s)
            spectrum_width: Optional spectrum width data for additional filtering
            
        Returns:
            Dictionary with mesocyclone detection results
        """
        # Ensure we have a 2D array (use the latest scan if it's 3D)
        if len(velocity.shape) > 2:
            velocity_scan = velocity[-1]  # Use the latest scan
        else:
            velocity_scan = velocity
            
        # Apply Gaussian smoothing to reduce noise
        smoothed = filters.gaussian(velocity_scan, sigma=1.0)
        
        # Calculate the gradient of the velocity field
        # This highlights areas where velocity changes rapidly (potential rotation)
        gradient_y, gradient_x = np.gradient(smoothed)
        rotation = gradient_x - gradient_y  # Simplified rotation calculation
        
        # Find regions of strong rotation - LOWERED THRESHOLD
        rotation_threshold = 0.15  # Reduced from 0.2
        rotation_mask = np.abs(rotation) > rotation_threshold
        
        # Apply morphological operations to clean up the mask
        cleaned_mask = morphology.remove_small_objects(rotation_mask, max_size=3)  # Reduced from 5
        
        # Label connected regions
        labeled_mask, num_features = ndimage.label(cleaned_mask)
        
        if num_features == 0:
            return {'detected': False, 'strength': 0.0, 'location': (0, 0), 'diameter': 0, 'depth': 0}
        
        # Find the strongest rotation region
        rotation_strengths = []
        locations = []
        diameters = []
        
        for i in range(1, num_features + 1):
            region = labeled_mask == i
            region_rotation = np.abs(rotation[region]).mean()
            rotation_strengths.append(region_rotation)
            
            # Calculate centroid and size
            props = measure.regionprops(region.astype(int))[0]
            y, x = props.centroid
            area = props.area
            diameter = 2 * np.sqrt(area / np.pi)  # Estimate diameter
            
            locations.append((y, x))
            diameters.append(diameter)
        
        # Find the strongest mesocyclone
        if rotation_strengths:
            max_idx = np.argmax(rotation_strengths)
            max_strength = rotation_strengths[max_idx]
            max_location = locations[max_idx]
            max_diameter = diameters[max_idx]
            
            # Normalize strength to 0-1 range with lower threshold for detection
            normalized_strength = min(max_strength / 0.4, 1.0)  # Reduced from 0.5
            
            return {
                'detected': normalized_strength > 0.4,  # Reduced from 0.5
                'strength': float(normalized_strength),
                'location': (float(max_location[1]), float(max_location[0])),  # Convert to lon, lat format
                'diameter': float(max_diameter * 100),  # Scale to realistic diameter in meters
                'depth': float(3000 + 2000 * normalized_strength)  # Estimate depth based on strength
            }
        else:
            return {'detected': False, 'strength': 0.0, 'location': (0, 0), 'diameter': 0, 'depth': 0}
    
    def detect_hook_echoes(self, reflectivity: np.ndarray) -> Dict[str, Any]:
        """Detect hook echoes in reflectivity data.
        
        Hook echoes are curved appendages on the right rear of a supercell,
        often indicating the presence of a mesocyclone and potentially a tornado.
        
        Args:
            reflectivity: Radar reflectivity data array (dBZ)
            
        Returns:
            Dictionary with hook echo detection results
        """
        # Ensure we have a 2D array (use the latest scan if it's 3D)
        if len(reflectivity.shape) > 2:
            reflectivity_scan = reflectivity[-1]  # Use the latest scan
        else:
            reflectivity_scan = reflectivity
        
        # Threshold reflectivity to identify significant precipitation
        binary = reflectivity_scan > self.hook_reflectivity_threshold
        
        # Clean up the binary image
        binary = morphology.remove_small_objects(binary, max_size=7)  # Reduced from 10
        binary = morphology.closing(binary, morphology.disk(2))
        
        # Label connected storm cells
        labeled, num_cells = ndimage.label(binary)
        
        if num_cells == 0:
            return {'detected': False, 'confidence': 0.0, 'location': (0, 0)}
        
        # Analyze shape of each cell to look for hook-like formations
        hook_scores = []
        hook_locations = []
        
        for i in range(1, num_cells + 1):
            cell = labeled == i
            
            # Skip small cells - reduced minimum size
            if np.sum(cell) < 15:  # Reduced from 20
                continue
                
            # Get cell contour
            contours = measure.find_contours(cell.astype(float), 0.5)
            
            if not contours:
                continue
                
            # Get the longest contour
            longest_contour = max(contours, key=len)
            
            # Calculate curvature along the contour
            dx = np.gradient(longest_contour[:, 1])
            dy = np.gradient(longest_contour[:, 0])
            
            # Second derivatives
            ddx = np.gradient(dx)
            ddy = np.gradient(dy)
            
            # Curvature calculation
            curvature = np.abs(ddx * dy - dx * ddy) / (dx**2 + dy**2)**1.5
            
            # Look for high curvature regions (potential hooks) - lower percentile threshold
            high_curvature = curvature > np.percentile(curvature, 85)  # Reduced from 90
            curvature_regions, num_regions = ndimage.label(high_curvature)
            
            # Calculate cell convexity - hook echoes typically create concavities
            hull = morphology.convex_hull_image(cell)
            convexity_defects = hull & ~cell
            convexity_score = np.sum(convexity_defects) / np.sum(cell)
            
            # Calculate hook score based on curvature and convexity
            hook_score = convexity_score * np.mean(curvature[high_curvature]) if np.any(high_curvature) else 0
            
            # Find centroid of the cell
            props = measure.regionprops(cell.astype(int))[0]
            y, x = props.centroid
            
            hook_scores.append(hook_score)
            hook_locations.append((y, x))
        
        # Find the best hook echo candidate
        if hook_scores:
            max_idx = np.argmax(hook_scores)
            max_score = hook_scores[max_idx]
            max_location = hook_locations[max_idx]
            
            # Normalize to 0-1: use 0.5 divisor so 100% is reserved for very strong signatures.
            # Raw score >= 0.25 => detected; >= 0.5 => 100% (avoids overconfident "100%" on marginal cases).
            confidence = min(max_score / 0.5, 1.0)
            
            return {
                'detected': confidence > 0.5,
                'confidence': float(confidence),
                'location': (float(max_location[1]), float(max_location[0]))  # Convert to lon, lat format
            }
        else:
            return {'detected': False, 'confidence': 0.0, 'location': (0, 0)}
    
    def calculate_rotation_metrics(self, velocity: np.ndarray) -> Dict[str, float]:
        """Calculate rotation metrics from velocity data.
        
        Args:
            velocity: Doppler velocity data
            
        Returns:
            Dictionary of rotation metrics
        """
        # Ensure we have a 2D array
        if len(velocity.shape) > 2:
            velocity_scan = velocity[-1]  # Use the latest scan
        else:
            velocity_scan = velocity
            
        # Calculate rotation as curl of velocity field
        gradient_y, gradient_x = np.gradient(velocity_scan)
        rotation = gradient_x - gradient_y
        
        # Calculate metrics
        max_rotation = float(np.max(np.abs(rotation)))
        mean_rotation = float(np.mean(np.abs(rotation)))
        
        # Calculate area of significant rotation
        rotation_area = float(np.sum(np.abs(rotation) > 0.2))
        
        return {
            'max_rotation': max_rotation,
            'mean_rotation': mean_rotation,
            'rotation_area': rotation_area
        }
        
    def calculate_storm_motion(self, timestamps: List[datetime], reflectivity: np.ndarray) -> Tuple[float, float]:
        """Calculate storm motion vector using cross-correlation between consecutive frames.
        
        Args:
            timestamps: List of timestamp objects for each radar scan
            reflectivity: 3D array of reflectivity data with time as first dimension
            
        Returns:
            Tuple of (u, v) components of storm motion in m/s
        """
        # Check if we have enough data for motion calculation
        if len(reflectivity.shape) < 3 or reflectivity.shape[0] < 2:
            return (0.0, 0.0)
            
        # Take two consecutive frames
        frame1 = reflectivity[-2]
        frame2 = reflectivity[-1]
        
        # Use OpenCV's phase correlation method to find the shift
        try:
            # Ensure frames are properly formatted for OpenCV
            frame1_norm = cv2.normalize(frame1, None, 0, 1, cv2.NORM_MINMAX, cv2.CV_32F)
            frame2_norm = cv2.normalize(frame2, None, 0, 1, cv2.NORM_MINMAX, cv2.CV_32F)
            
            # Calculate phase correlation
            shift, response = cv2.phaseCorrelate(frame1_norm, frame2_norm)
            
            # Convert shift to velocity
            # Assuming radar images are ~100km across and timestamps are in order
            dx, dy = shift
            
            # Calculate time difference in seconds (default to 5 minutes if timestamps unavailable)
            if len(timestamps) >= 2:
                dt = (timestamps[-1] - timestamps[-2]).total_seconds()
            else:
                dt = 300  # Default to 5 minutes
                
            # Scale factors (pixel to meters)
            scale = 100000 / max(frame1.shape)  # Assuming 100km across
            
            # Calculate velocity components
            u = dx * scale / dt
            v = dy * scale / dt
            
            return (float(u), float(v))
            
        except Exception as e:
            print(f"Error calculating storm motion: {str(e)}")
            return (0.0, 0.0)

    # ------------------------------------------------------------------
    # Storm-cell segmentation (Option B scan architecture)
    # ------------------------------------------------------------------

    def segment_storm_cells(self, radar_arr: np.ndarray,
                            center_lat: float, center_lon: float) -> list:
        """Segment discrete storm cells from a (H, W, 3) NEXRAD array.

        Each NEXRAD image covers center ± 0.5° (from nexrad_fetcher.py).
        Cells are classified as 'discrete' (compact supercell) or 'linear'
        (squall line / MCS).  For discrete cells one hot-spot is returned at
        the reflectivity maximum; for linear cells up to 3 spatially-separated
        hot-spots are returned so each dangerous feature along the line is
        evaluated independently.

        Args:
            radar_arr:   (H, W, 3) float32 — Ch0=reflectivity(0..1), Ch1/2=SRV
            center_lat:  Geographic centre latitude  (degrees)
            center_lon:  Geographic centre longitude (degrees)

        Returns:
            List of dicts with keys:
                lat, lon        – centroid lat/lon of the cell
                cell_type       – 'discrete' | 'linear'
                eccentricity    – shape eccentricity [0..1]
                area_px         – pixel count
                hot_spots       – list of (lat, lon) tuples
        """
        try:
            extent = 0.5          # each image covers centre ± 0.5°
            H, W   = radar_arr.shape[:2]
            refl   = radar_arr[:, :, 0]   # normalised reflectivity

            # 40 dBZ → (40+20)/100 = 0.60 in normalised units
            binary = refl > 0.60
            binary = morphology.remove_small_objects(binary, max_size=49)
            binary = morphology.closing(binary, morphology.disk(3))

            labeled, n_cells = ndimage.label(binary)
            if n_cells == 0:
                return []

            def _px_to_ll(row, col):
                lat = (center_lat - extent) + (row / max(H - 1, 1)) * (2 * extent)
                lon = (center_lon - extent) + (col / max(W - 1, 1)) * (2 * extent)
                return float(lat), float(lon)

            cells = []
            for i in range(1, n_cells + 1):
                mask = labeled == i
                if mask.sum() < 50:        # skip noise / tiny cells
                    continue

                props    = measure.regionprops(mask.astype(np.uint8))[0]
                cy, cx   = props.centroid
                ecc      = float(props.eccentricity)
                area     = int(props.area)
                cell_lat, cell_lon = _px_to_ll(cy, cx)

                if ecc < 0.88:
                    # Compact / discrete cell — one hot-spot at reflectivity peak
                    masked_refl = np.where(mask, refl, 0.0)
                    hy, hx      = np.unravel_index(masked_refl.argmax(), refl.shape)
                    hot_spots   = [_px_to_ll(hy, hx)]
                    cell_type   = 'discrete'
                else:
                    # Linear cell (squall line / MCS) — multiple hot-spots
                    hot_spots = self._linear_hotspots(refl, mask, _px_to_ll)
                    cell_type = 'linear'

                cells.append({
                    'lat':          cell_lat,
                    'lon':          cell_lon,
                    'cell_type':    cell_type,
                    'eccentricity': ecc,
                    'area_px':      area,
                    'hot_spots':    hot_spots,
                })

            return cells

        except Exception as exc:
            print(f"segment_storm_cells error: {exc}")
            return []

    def _linear_hotspots(self, refl: np.ndarray, mask: np.ndarray,
                         px_to_ll, max_spots: int = 3) -> list:
        """Return up to *max_spots* local reflectivity maxima inside *mask*.

        A 30-pixel suppression window (~14 km at NEXRAD resolution) ensures
        returned spots are well-separated so each represents a distinct
        dangerous feature (bow echo, embedded supercell, etc.).
        """
        from scipy.ndimage import maximum_filter

        masked_refl   = np.where(mask, refl, 0.0)
        local_max_map = maximum_filter(masked_refl, size=30)
        peak_mask     = (masked_refl == local_max_map) & mask & (masked_refl > 0.55)

        if not np.any(peak_mask):
            # No strong local peaks — fall back to single global maximum
            hy, hx = np.unravel_index(masked_refl.argmax(), refl.shape)
            return [px_to_ll(hy, hx)]

        rows, cols = np.where(peak_mask)
        vals       = masked_refl[rows, cols]
        order      = np.argsort(vals)[::-1]

        spots = []
        for idx in order:
            lat, lon = px_to_ll(rows[idx], cols[idx])
            # Enforce minimum separation: skip if within ~14 km of an existing spot
            too_close = any(
                abs(lat - s[0]) < 0.12 and abs(lon - s[1]) < 0.12
                for s in spots
            )
            if not too_close:
                spots.append((lat, lon))
            if len(spots) >= max_spots:
                break

        return spots if spots else [px_to_ll(rows[order[0]], cols[order[0]])]