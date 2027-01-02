import math
import threading
import numpy as np
import tensorflow as tf
from tensorflow.keras import layers, models, applications
from tensorflow.keras.preprocessing.image import load_img, img_to_array
from tensorflow.keras.callbacks import ModelCheckpoint, EarlyStopping
from tensorflow.keras.optimizers import Adam
from tensorflow.keras.models import Model

from models._legacy_h5 import load_h5_model
from sklearn.preprocessing import StandardScaler, MinMaxScaler
import os
import re
import json
import logging
import hashlib
from datetime import datetime
from typing import Dict, Any, Optional, List, Tuple
from PIL import Image
import io
import requests
import time
import pandas as pd

logger = logging.getLogger(__name__)

# ── P0 model-stability constants ──────────────────────────────────────────────
# Focal loss gamma — down-weights easy negatives (the dominant class at ~0.1%
# positive rate) so gradient signal comes from the hard boundary cases.
# gamma=2 is the standard value from Lin et al. (RetinaNet 2017).
FOCAL_LOSS_GAMMA = float(os.getenv("FOCAL_LOSS_GAMMA", "2.0"))


class CriticalSuccessIndex(tf.keras.metrics.Metric):
    """CSI = TP / (TP + FP + FN) — the standard operational metric for rare-event
    binary classifiers.  Unlike accuracy, CSI is 0 when the model predicts all
    negatives, so it cannot be gamed by the class-imbalance shortcut.

    NWS human forecasters benchmark ~0.30–0.35 CSI on tornado warnings.
    Research ML models reach 0.25–0.45 depending on EF threshold.
    """

    def __init__(self, threshold=0.5, name='csi', **kwargs):
        super().__init__(name=name, **kwargs)
        self.threshold = threshold
        self._tp = self.add_weight(name='tp', initializer='zeros')
        self._fp = self.add_weight(name='fp', initializer='zeros')
        self._fn = self.add_weight(name='fn', initializer='zeros')

    def update_state(self, y_true, y_pred, sample_weight=None):
        y_pred_bin = tf.cast(tf.squeeze(y_pred, axis=-1) >= self.threshold, tf.float32)
        y_true_f   = tf.cast(tf.squeeze(y_true, axis=-1), tf.float32)
        self._tp.assign_add(tf.reduce_sum(y_true_f * y_pred_bin))
        self._fp.assign_add(tf.reduce_sum((1.0 - y_true_f) * y_pred_bin))
        self._fn.assign_add(tf.reduce_sum(y_true_f * (1.0 - y_pred_bin)))

    def result(self):
        denom = self._tp + self._fp + self._fn
        return tf.math.divide_no_nan(self._tp, denom)

    def reset_state(self):
        self._tp.assign(0.0)
        self._fp.assign(0.0)
        self._fn.assign(0.0)

    def get_config(self):
        return {**super().get_config(), 'threshold': self.threshold}


def _tornado_metrics():
    """Return the standard metric list for the tornado_probability output.

    Ordered: AUC-PR (primary operational metric), AUC-ROC (secondary),
    CSI (operational benchmark), accuracy (human-readable reference only).
    EarlyStopping and ModelCheckpoint should monitor val_tornado_probability_auc_pr.
    """
    return [
        tf.keras.metrics.AUC(curve='PR',  name='auc_pr'),   # primary — can't be gamed by all-negative
        tf.keras.metrics.AUC(curve='ROC', name='auc_roc'),  # secondary
        CriticalSuccessIndex(name='csi'),                    # operational benchmark
        'accuracy',                                          # human reference
    ]


# Platt scaling safety rails - see models/_platt_validation.py for rationale.
# These guardrails protect against the a=0.113 regression that collapsed
# high-confidence outputs to ~73%. S0-1.
from models._platt_validation import (  # noqa: E402
    _is_valid_platt,
    _platt_bypass_enabled,
    _PLATT_A_MIN,
    _PLATT_A_MAX,
    _PLATT_MIN_TRAIN_SAMPLES,
    _platt_cohort_quality_gate,
)


def _to_np(x):
    """Coerce a Keras/TF model output to a numpy array defensively.

    S0-2: predict_tornet used to call ``.numpy()`` unconditionally on layer
    outputs. Depending on the saved-model format (``tf.saved_model`` vs
    ``keras.save``) and on whether a Keras layer runs in eager or symbolic
    mode, an "output" can come back as either a ``tf.Tensor`` (has
    ``.numpy()``) or a bare ``np.ndarray`` (raises
    ``AttributeError: 'numpy.ndarray' object has no attribute 'numpy'``).
    This helper accepts either and always returns a numpy array.
    """
    if hasattr(x, "numpy"):
        return x.numpy()
    return np.asarray(x)


def _check_finite(label, arr):
    """Inspect a tensor for NaN/Inf and log only when corruption is found.

    S0-3 (2026-04-25): predict_tornet was returning NaN on every call after
    the severity-head fix. Symptom-only fixes papered over the crash but
    didn't surface *where* the NaN originated. This helper instruments the
    forward pass so the first non-finite stage is logged at WARNING level
    with shape, nan/inf counts, finite range, and finite-percentage. Healthy
    calls stay quiet; corrupted calls produce one diagnostic line per
    affected stage so the birth point is unambiguous.

    Set ``CALM_TORNET_DIAG_VERBOSE=1`` to additionally log a one-line OK
    summary on every clean stage (useful for confirming the fix once we
    know what to look for).

    Returns True if clean, False if any non-finite values present. Always
    returns True on internal errors so a broken diagnostic can never block
    inference.
    """
    try:
        a = _to_np(arr) if not isinstance(arr, np.ndarray) else arr
        if not np.issubdtype(a.dtype, np.floating):
            return True
        nan_count = int(np.isnan(a).sum())
        inf_count = int(np.isinf(a).sum())
        if nan_count == 0 and inf_count == 0:
            if os.getenv('CALM_TORNET_DIAG_VERBOSE', '0') == '1':
                finite = a[np.isfinite(a)]
                if finite.size:
                    logger.info(
                        "predict_tornet[diag] %s OK shape=%s range=[%.4g, %.4g]",
                        label, a.shape, float(finite.min()), float(finite.max()),
                    )
                else:
                    logger.info("predict_tornet[diag] %s OK shape=%s (empty)",
                                label, a.shape)
            return True
        finite = a[np.isfinite(a)]
        size = max(int(a.size), 1)
        if finite.size:
            logger.warning(
                "predict_tornet[diag] %s NON-FINITE shape=%s nan=%d inf=%d "
                "finite_pct=%.1f%% finite_range=[%.4g, %.4g]",
                label, a.shape, nan_count, inf_count,
                100.0 * finite.size / size,
                float(finite.min()), float(finite.max()),
            )
        else:
            logger.warning(
                "predict_tornet[diag] %s ALL NON-FINITE shape=%s nan=%d inf=%d",
                label, a.shape, nan_count, inf_count,
            )
        return False
    except Exception as _e:
        logger.warning("predict_tornet[diag] %s: helper failed (%s)", label, _e)
        return True  # Never let a broken diagnostic block inference.


def _append_jsonl(path: str, payload: Dict[str, Any]) -> None:
    base_dir = os.path.dirname(path)
    if base_dir:
        os.makedirs(base_dir, exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(payload, sort_keys=True) + "\n")


def _platt_rejection_log_path(model_path: str) -> str:
    return os.path.join(os.path.dirname(model_path), "_platt_rejections.jsonl")


def _platt_attempt_log_path(model_path: str) -> str:
    return os.path.join(os.path.dirname(model_path), "_platt_attempt_log.jsonl")


def _platt_rejection_hash_seen(model_path: str, sha256: str) -> bool:
    path = _platt_rejection_log_path(model_path)
    if not os.path.exists(path):
        return False
    try:
        with open(path) as f:
            for line in f:
                try:
                    if json.loads(line).get("sha256") == sha256:
                        return True
                except json.JSONDecodeError:
                    continue
    except OSError:
        return False
    return False


def _quarantine_rejected_platt(platt_path: str) -> Optional[str]:
    if not os.path.exists(platt_path):
        return None
    stamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    base, ext = os.path.splitext(platt_path)
    dst = f"{base}.rejected-{stamp}{ext or '.json'}"
    counter = 1
    while os.path.exists(dst):
        dst = f"{base}.rejected-{stamp}-{counter}{ext or '.json'}"
        counter += 1
    os.replace(platt_path, dst)
    return dst


class TornadoAI:
    """Deep learning model for tornado prediction using radar imagery and weather data."""
    
    def __init__(self, model_path: Optional[str] = None):
        """Initialize the TornadoAI model.
        
        Args:
            model_path: Optional path to a saved model.
        """
        self.model = None
        self.radar_model = None
        self.weather_model = None
        self.combined_model = None
        self.weather_scaler = StandardScaler()
        self.model_path = model_path or 'models/saved/tornado_ai'
        self.radar_image_size = (224, 224)  # Standard size for pretrained models
        self._radar_cache = {}
        self._radar_cache_ttl_seconds = 300
        self._radar_cache_max = int(os.getenv('CALM_RADAR_CACHE_MAX', '256'))  # ~150 MB
        self._model_lock = threading.Lock()  # Serialise TF forward passes (not thread-safe)
        # Platt scaling calibrator: {'a': float, 'b': float} or None
        self._platt_a: Optional[float] = None
        self._platt_b: Optional[float] = None
        # Temperature scaling calibrator (preferred over Platt — single parameter,
        # more robust on small cohorts).  T > 1 softens confidence; T < 1 sharpens.
        self._temp_T: Optional[float] = None
        # S0-P0: True only if _load_model() successfully loaded weights from disk.
        # False means we fell back to _build_model() (untrained). Used by predict()
        # to warn loudly and by health endpoints to surface degraded state.
        self._model_is_trained: bool = False
        self._untrained_warn_count: int = 0  # S0-P0: throttle untrained warnings
        self._radar_processor = None  # lazy-init RadarProcessor for hook echo detection
        self._tornet_branch   = None  # TorNet Keras H5 branch (legacy)
        self._tornet_onnx     = None  # TorNet ONNX session (newer PyTorch-trained model)
        self._tornet_meta     = None  # TorNet normalisation metadata
        self._tornet_mode     = None
        self._tornet_artifact = None
        self._tornet_providers = []
        self._tornet_status_lock = threading.Lock()
        self._tornet_counters = {
            'ok': 0,
            'not_loaded': 0,
            'preprocess_failed': 0,
            'onnx_failed': 0,
            'keras_failed': 0,
            'weather_head_failed': 0,
            'combined_head_failed': 0,
            'non_finite_output': 0,
            'main_model_untrained': 0,
            'unexpected_error': 0,
        }
        self._tornet_last_reason = None
        self._tornet_last_error = None
        self._tornet_last_success_utc = None
        
        # Create model directory if it doesn't exist
        os.makedirs(os.path.dirname(self.model_path), exist_ok=True)
        
        # Load model if it exists
        self._load_model()

    def _load_model(self):
        """Load the model from disk if it exists."""
        try:
            if os.path.exists(f"{self.model_path}_combined.h5"):
                logger.info("Loading saved TornadoAI model...")
                loaded = load_h5_model(f"{self.model_path}_combined.h5",
                                   custom_objects={'CriticalSuccessIndex': CriticalSuccessIndex})

                # Validate weather input shape — input 1 must be (None, 12)
                try:
                    weather_input_shape = loaded.inputs[1].shape[-1]
                except Exception:
                    weather_input_shape = None

                if weather_input_shape != 12:
                    logger.warning(
                        "Saved model has weather input shape (%s), expected 12 — discarding and rebuilding.",
                        weather_input_shape
                    )
                    self._build_model()
                    self._load_tornet_branch()
                    return False

                self.combined_model = loaded
                if not getattr(loaded, "compiled", True):
                    self._compile_combined()  # converted from Keras 2
                self.model = self.combined_model

                # Load component models if they exist
                if os.path.exists(f"{self.model_path}_radar.h5"):
                    self.radar_model = load_h5_model(f"{self.model_path}_radar.h5",
                                                  custom_objects={'CriticalSuccessIndex': CriticalSuccessIndex})
                if os.path.exists(f"{self.model_path}_weather.h5"):
                    self.weather_model = load_h5_model(f"{self.model_path}_weather.h5",
                                                    custom_objects={'CriticalSuccessIndex': CriticalSuccessIndex})

                # Load scaler if it exists and matches the current feature count (12)
                if os.path.exists(f"{self.model_path}_scaler.json"):
                    with open(f"{self.model_path}_scaler.json", 'r') as f:
                        scaler_data = json.load(f)
                    if scaler_data.get('n_features_in') == 12:
                        self.weather_scaler.mean_ = np.array(scaler_data['mean'])
                        self.weather_scaler.scale_ = np.array(scaler_data['scale'])
                        self.weather_scaler.var_ = np.array(scaler_data['var'])
                        self.weather_scaler.n_features_in_ = 12
                    else:
                        logger.warning("Saved scaler has %d features, expected 12 — discarding (model retrain needed)",
                                       scaler_data.get('n_features_in', '?'))

                # Reset calibrator state before (re)loading from disk: an absent
                # calibrator file must mean "no calibration", not "keep the previous
                # in-memory fit". This matters when restoring a rollback snapshot that
                # predates any calibrator — otherwise stale coefficients would keep
                # being applied to the restored (older) weights.
                self._platt_a = None
                self._platt_b = None
                self._temp_T = None

                # Load Platt calibrator if available - rejects pathological fits
                # like a=0.113 that can sneak in from small-sample retrains. S0-1.
                platt_path = f"{self.model_path}_platt.json"
                if os.path.exists(platt_path):
                    try:
                        with open(platt_path, 'rb') as f:
                            platt_bytes = f.read()
                        platt_hash = hashlib.sha256(platt_bytes).hexdigest()
                        platt = json.loads(platt_bytes.decode('utf-8'))
                        a = float(platt['a'])
                        b = float(platt['b'])
                        if _is_valid_platt(a, b):
                            self._platt_a = a
                            self._platt_b = b
                            logger.info(
                                "Platt calibrator loaded: a=%.4f b=%.4f (bypass=%s)",
                                a, b, _platt_bypass_enabled(),
                            )
                        else:
                            seen = _platt_rejection_hash_seen(self.model_path, platt_hash)
                            quarantined_path = None
                            try:
                                quarantined_path = _quarantine_rejected_platt(platt_path)
                            except OSError as quarantine_err:
                                logger.warning(
                                    "Platt calibrator rejected but quarantine failed: %s",
                                    quarantine_err,
                                )
                            payload = {
                                "ts": datetime.utcnow().isoformat() + "Z",
                                "sha256": platt_hash,
                                "a": a,
                                "b": b,
                                "reason": "coefficient_out_of_range",
                                "source_path": platt_path,
                                "quarantined_path": quarantined_path,
                            }
                            try:
                                _append_jsonl(_platt_rejection_log_path(self.model_path), payload)
                            except OSError as log_err:
                                logger.warning("Could not record Platt rejection: %s", log_err)
                            log_fn = logger.info if seen else logger.warning
                            log_fn(
                                "Platt calibrator REJECTED (a=%.4f outside [%.2f, %.2f]); "
                                "raw sigmoid will be used. Quarantined=%s.",
                                a, _PLATT_A_MIN, _PLATT_A_MAX, quarantined_path or "not_available",
                            )
                    except Exception as platt_err:
                        logger.warning("Could not load Platt calibrator: %s", platt_err)

                # Load temperature scaling calibrator if available
                temp_path = f"{self.model_path}_temp_scaling.json"
                if os.path.exists(temp_path):
                    try:
                        with open(temp_path) as f:
                            ts = json.load(f)
                        T = float(ts.get('T', 1.0))
                        if T > 5.0:
                            # Sentinel value from a failed or pre-retrain fit — do not activate.
                            # Call POST /api/admin/fit-temperature-scaler to produce a valid T.
                            logger.warning(
                                "Temperature scaling T=%.4f looks like a sentinel value "
                                "(fitted on stale/poisoned weights) — skipped. "
                                "Call /api/admin/fit-temperature-scaler to refit.",
                                T,
                            )
                        elif 0.1 <= T <= 5.0:
                            self._temp_T = T
                            logger.info(
                                "Temperature scaling loaded: T=%.4f (bypass=%s)",
                                T, _platt_bypass_enabled(),
                            )
                        else:
                            logger.warning("Temperature scaling T=%.4f out of range [0.1, 5.0] — ignored", T)
                    except Exception as te:
                        logger.warning("Could not load temperature scaling: %s", te)

                self._load_tornet_branch()

                self._model_is_trained = True
                logger.info("Model loaded successfully (trained weights active)")
                return True
            else:
                logger.warning("No saved combined model found. Creating new UNTRAINED model.")
                self._build_model()
                self._load_tornet_branch()
                return False
        except Exception as e:
            # S0-P0: this fallback used to happen silently at INFO level. When
            # tornado_ai_combined.h5 corrupted on 2026-04-24, the app ran on an
            # untrained ResNet50V2 for hours and nobody noticed because the
            # physics-blend layer masked the garbage model output. Never again.
            logger.critical(
                "MODEL LOAD FAILED: %s. Falling back to untrained _build_model(). "
                "Predictions will be meaningless until the saved weights are "
                "restored. Restore from backup_pre_*/ or trigger retrain.",
                e,
            )
            self._build_model()
            self._model_is_trained = False
            self._load_tornet_branch()
            return False

    def _load_tornet_branch(self):
        """Load the TorNet radar branch.

        Independent of the combined model: this used to run only after
        tornado_ai_combined.h5 loaded, so losing that one file also silently
        disabled a perfectly good radar model.
        """
        # ── TorNet radar branch ────────────────────────────────────────
        # Prefer a newer ONNX model (PyTorch-trained, more samples) when
        # available; fall back to the legacy Keras H5 branch.
        #
        # Discovery: glob models/saved/tornet_radar_*_meta.json, pick the
        # most recently modified.  The old tornet_radar_meta.json (no
        # numeric suffix) does not match the glob and is never selected.
        import glob as _glob
        _model_dir = os.path.dirname(self.model_path)
        _onnx_metas = sorted(
            _glob.glob(os.path.join(_model_dir, 'tornet_radar_*_meta.json')),
            key=os.path.getmtime,
            reverse=True,
        )
        _loaded_tornet = False
        for _onnx_meta_path in _onnx_metas:
            try:
                with open(_onnx_meta_path) as _f:
                    _onnx_meta = json.load(_f)
                _artifact = _onnx_meta.get('artifact', '')
                # Resolve relative path from project root
                if not os.path.isabs(_artifact):
                    _artifact = os.path.join(_model_dir, '..', '..', _artifact)
                    _artifact = os.path.normpath(_artifact)
                    if not os.path.exists(_artifact):
                        # Try relative to cwd
                        _artifact = os.path.normpath(_onnx_meta.get('artifact', ''))
                if not os.path.exists(_artifact):
                    logger.debug("TorNet ONNX artifact not found: %s", _artifact)
                    continue
                import onnxruntime as _ort
                _providers = ['CUDAExecutionProvider', 'CPUExecutionProvider']
                self._tornet_onnx  = _ort.InferenceSession(_artifact, providers=_providers)
                self._tornet_meta  = _onnx_meta
                self._tornet_branch = None  # ONNX takes precedence
                self._tornet_mode = 'onnx'
                self._tornet_artifact = os.path.basename(_artifact)
                try:
                    self._tornet_providers = list(self._tornet_onnx.get_providers())
                except Exception:
                    self._tornet_providers = []
                logger.info(
                    "TorNet ONNX branch loaded: %s (val_auc=%.4f epochs=%d)",
                    os.path.basename(_artifact),
                    _onnx_meta.get('history', [{}])[-1].get('val_auc', 0),
                    len(_onnx_meta.get('history', [])),
                )
                _loaded_tornet = True
                break
            except Exception as _oe:
                logger.warning("TorNet ONNX load failed (%s): %s", _onnx_meta_path, _oe)

        if not _loaded_tornet:
            # Fallback: legacy Keras H5 branch
            tornet_branch_path = f"{self.model_path.replace('tornado_ai', 'tornet_radar')}_branch.h5"
            if os.path.exists(tornet_branch_path):
                try:
                    self._tornet_branch = load_h5_model(tornet_branch_path,
                                                     custom_objects={'CriticalSuccessIndex': CriticalSuccessIndex})
                    tornet_meta_path = tornet_branch_path.replace('_branch.h5', '_meta.json')
                    if os.path.exists(tornet_meta_path):
                        with open(tornet_meta_path) as f:
                            self._tornet_meta = json.load(f)
                    self._tornet_mode = 'keras'
                    self._tornet_artifact = os.path.basename(tornet_branch_path)
                    self._tornet_providers = []
                    logger.info("TorNet Keras branch loaded from %s", tornet_branch_path)
                except Exception as te:
                    logger.warning("TorNet Keras branch load failed: %s", te)
                    self._tornet_branch = None
                    self._tornet_meta   = None
                    self._tornet_mode = None
                    self._tornet_artifact = None
            else:
                self._tornet_branch = None
                self._tornet_meta   = None
                self._tornet_mode = None
                self._tornet_artifact = None

    def _compile_combined(self):
        """Set the losses, metrics and optimizer used to train the combined model."""
        # Compile with a conservative learning rate suitable for fine-tuning.
        # The unfrozen ResNet50V2 layers need a lower LR than a from-scratch head
        # to avoid destroying the pretrained weights.
        # Focal loss (gamma=2) replaces binary_crossentropy: it down-weights the
        # easy negatives that dominate at ~0.1% positive rate, so the gradient
        # signal comes from the hard cases near the decision boundary rather than
        # from the trivially-correct all-negative majority.
        self.combined_model.compile(
            optimizer=Adam(learning_rate=1e-4),
            loss={
                'tornado_probability': tf.keras.losses.BinaryFocalCrossentropy(
                    gamma=FOCAL_LOSS_GAMMA, from_logits=False
                ),
                'severity': 'categorical_crossentropy'
            },
            metrics={
                'tornado_probability': _tornado_metrics(),
                'severity': ['accuracy']
            }
        )

    def _build_model(self):
        """Build the deep learning model architecture."""
        logger.info("Building TornadoAI model...")
        
        # 1. Radar Image Processing Model (CNN-based)
        base_model = applications.ResNet50V2(
            include_top=False,
            weights='imagenet',
            input_shape=(*self.radar_image_size, 3)
        )

        # Freeze all pretrained layers first, then unfreeze the top 30 so the
        # network can adapt its high-level features to meteorological imagery.
        # Lower layers retain general edge/texture detectors from ImageNet.
        for layer in base_model.layers:
            layer.trainable = False
        for layer in base_model.layers[-30:]:
            layer.trainable = True

        # Add custom layers on top
        radar_input = layers.Input(shape=(*self.radar_image_size, 3))
        x = base_model(radar_input, training=False)  # keep BN in inference mode for frozen layers
        x = layers.GlobalAveragePooling2D()(x)
        x = layers.Dense(256, activation='relu')(x)
        x = layers.Dropout(0.3)(x)
        radar_output = layers.Dense(128, activation='relu')(x)

        # Create the radar model
        self.radar_model = Model(inputs=radar_input, outputs=radar_output, name="radar_model")
        
        # 2. Weather Data Processing Model (Dense Neural Network)
        # Input features: CAPE, Helicity, Wind Shear, Storm Motion, Temperature,
        # Dewpoint, Humidity, Pressure, Precipitable Water, Lapse Rate, STP, SCP
        weather_input = layers.Input(shape=(12,), name="weather_input")
        y = layers.Dense(64, activation='relu')(weather_input)
        y = layers.BatchNormalization()(y)
        y = layers.Dense(32, activation='relu')(y)
        y = layers.Dropout(0.2)(y)
        weather_output = layers.Dense(32, activation='relu')(y)
        
        # Create the weather model
        self.weather_model = Model(inputs=weather_input, outputs=weather_output, name="weather_model")
        
        # 3. Combined Model
        combined_input = [radar_input, weather_input]
        combined = layers.Concatenate()([self.radar_model.output, self.weather_model.output])
        z = layers.Dense(128, activation='relu')(combined)
        z = layers.BatchNormalization()(z)
        z = layers.Dense(64, activation='relu')(z)
        z = layers.Dropout(0.3)(z)
        
        # Output layers for different predictions
        tornado_probability = layers.Dense(1, activation='sigmoid', name='tornado_probability')(z)
        severity_output = layers.Dense(4, activation='softmax', name='severity')(z)  # [Low, Moderate, High, Extreme]
        
        # Create the combined model
        self.combined_model = Model(
            inputs=combined_input,
            outputs=[tornado_probability, severity_output],
            name="tornado_prediction_model"
        )
        
        self._compile_combined()

        # Set the main model
        self.model = self.combined_model
        logger.info("TornadoAI model built successfully")

    def preprocess_radar_image(self, radar_data: np.ndarray) -> np.ndarray:
        """Preprocess radar image data for the model.
        
        Args:
            radar_data: Raw radar data or image array
            
        Returns:
            Preprocessed image array ready for model input
        """
        try:
            # Special handling for empty arrays (from failed downloads)
            if isinstance(radar_data, np.ndarray) and np.all(radar_data == 0):
                # Return a properly formatted empty image with correct dimensions
                return np.zeros((1, *self.radar_image_size, 3), dtype=np.float32)
                
            # Handle different input types
            if isinstance(radar_data, str):
                # URL or file path
                if radar_data.startswith(('http://', 'https://')):
                    response = requests.get(radar_data)
                    img = Image.open(io.BytesIO(response.content))
                else:
                    img = Image.open(radar_data)
                
                # Convert to RGB if the image has alpha channel (RGBA)
                if img.mode == 'RGBA':
                    img = img.convert('RGB')
                
                img = img.resize(self.radar_image_size)
                img_array = img_to_array(img)
            elif isinstance(radar_data, Image.Image):
                # PIL Image
                if radar_data.mode == 'RGBA':
                    radar_data = radar_data.convert('RGB')
                img = radar_data.resize(self.radar_image_size)
                img_array = img_to_array(img)
            elif isinstance(radar_data, np.ndarray):
                # NumPy array
                # Check if we have an RGBA array (4 channels) and convert to RGB (3 channels)
                if len(radar_data.shape) == 3 and radar_data.shape[2] == 4:
                    # Convert RGBA to RGB by dropping the alpha channel
                    radar_data = radar_data[:, :, :3]
                
                # If single-channel, convert to RGB
                if len(radar_data.shape) == 3 and radar_data.shape[2] == 1:
                    radar_data = np.repeat(radar_data, 3, axis=2)
                elif radar_data.shape[0] == 1 and len(radar_data.shape) == 3:
                    # Single channel - convert to RGB
                    radar_data = np.repeat(radar_data, 3, axis=0)
                
                # Resize if needed
                if radar_data.shape[1:3] != self.radar_image_size or len(radar_data.shape) < 3 or radar_data.shape[2] != 3:
                    try:
                        # Ensure array is uint8 for PIL
                        radar_data_uint8 = np.uint8(np.clip(radar_data, 0, 255))
                        
                        # Convert to PIL Image for easy resizing
                        if len(radar_data.shape) == 2:  # If 2D array, create grayscale image
                            img = Image.fromarray(radar_data_uint8, mode='L').convert('RGB')
                        else:
                            img = Image.fromarray(radar_data_uint8)
                            if img.mode != 'RGB':
                                img = img.convert('RGB')
                        
                        img = img.resize(self.radar_image_size)
                        img_array = img_to_array(img)
                    except Exception as e:
                        logger.error(f"Error resizing array: {e}")
                        return np.zeros((1, *self.radar_image_size, 3), dtype=np.float32)
                else:
                    img_array = radar_data
                    
                # Ensure we have exactly 3 channels
                if len(img_array.shape) == 3 and img_array.shape[2] != 3:
                    if img_array.shape[2] == 4:  # RGBA
                        img_array = img_array[:, :, :3]
                    elif img_array.shape[2] == 1:  # Grayscale
                        img_array = np.repeat(img_array, 3, axis=2)
            else:
                logger.error(f"Unsupported radar data type: {type(radar_data)}")
                return np.zeros((1, *self.radar_image_size, 3), dtype=np.float32)
            
            # Final check to ensure we have exactly 3 channels
            if len(img_array.shape) == 3 and img_array.shape[2] != 3:
                logger.error(f"Invalid image shape after processing: {img_array.shape}")
                return np.zeros((1, *self.radar_image_size, 3), dtype=np.float32)
            
            # Normalize
            img_array = img_array / 255.0
            
            # Ensure correct shape (batch dimension)
            if len(img_array.shape) == 3:
                img_array = np.expand_dims(img_array, axis=0)
                
            # Ensure float32 data type
            img_array = img_array.astype(np.float32)
            
            # Final verification of shape
            if img_array.shape[3] != 3:
                logger.error(f"Invalid final image shape: {img_array.shape}, expected 3 channels")
                return np.zeros((1, *self.radar_image_size, 3), dtype=np.float32)
                
            return img_array
            
        except Exception as e:
            logger.error(f"Error preprocessing radar image: {e}")
            # Return empty array with correct shape and dtype
            return np.zeros((1, *self.radar_image_size, 3), dtype=np.float32)

    def preprocess_weather_data(self, weather_metrics: Dict[str, Any]) -> np.ndarray:
        """Preprocess weather data for the model.
        
        Args:
            weather_metrics: Dictionary of weather metrics
            
        Returns:
            Preprocessed weather data array ready for model input
        """
        try:
            # Extract relevant features and ensure consistent order (12 features)
            # These must match the model's weather_input shape=(12,)
            features = [
                weather_metrics.get('cape', 0),                          # 0  CAPE (J/kg)
                weather_metrics.get('helicity', 0),                      # 1  0-3 km SRH (m²/s²)
                weather_metrics.get('wind_shear', 0),                    # 2  Wind shear (knots)
                weather_metrics.get('storm_motion', 0),                  # 3  Storm motion speed
                weather_metrics.get('temperature', 70),                  # 4  Temperature (F)
                weather_metrics.get('dewpoint', 50),                     # 5  Dewpoint (F)
                weather_metrics.get('humidity', 50),                     # 6  Relative humidity (%)
                weather_metrics.get('pressure', 1013.25),                # 7  Pressure (hPa)
                weather_metrics.get('precipitable_water', 25),           # 8  Precipitable water (mm)
                weather_metrics.get('lapse_rate', 6.5),                  # 9  Lapse rate (C/km)
                weather_metrics.get('significant_tornado', 0) or 0,     # 10 STP (MetPy)
                weather_metrics.get('supercell_composite', 0) or 0,     # 11 SCP (MetPy)
            ]
            
            # Convert string or other types to float
            for i, feature in enumerate(features):
                if isinstance(feature, str):
                    # Extract numeric value from string like "30 knots" or "25.5 knots"
                    match = re.search(r'[-+]?\d*\.?\d+', feature)
                    features[i] = float(match.group()) if match else 0
                elif not isinstance(feature, (int, float)):
                    features[i] = 0
            
            # Convert to numpy array
            features_array = np.array(features, dtype=np.float32).reshape(1, -1)

            # Scale the features if the model has been trained
            if hasattr(self.weather_scaler, 'mean_'):
                features_array = self.weather_scaler.transform(features_array)
                # Zero out Temperature (index 4) in scaled space so it contributes
                # nothing to the prediction. Temperature is a warm-season proxy that
                # causes false positives in favorable environments with no storms.
                features_array[0, 4] = 0.0

            return features_array
            
        except Exception as e:
            logger.error(f"Error preprocessing weather data: {e}")
            # Return zero array with correct shape on error
            return np.zeros((1, 12), dtype=np.float32)

    def preprocess_l3_for_tornet(self, dbz_array,
                                   vel_array: Optional[np.ndarray] = None) -> np.ndarray:
        """Convert raw Level 3 dBZ and velocity arrays into a TorNet-normalised input.

        Args:
            dbz_array: 2D reflectivity array in dBZ (any shape — will be resized to 120×120)
            vel_array: 2D radial velocity array in m/s (same shape as dbz_array)

        Returns:
            float32 array (1, 120, 120, 2) ready for the TorNet radar branch.
        """
        from PIL import Image as _PILImage
        DBZ_MEAN, DBZ_STD = 18.0, 25.0
        VEL_MEAN, VEL_STD =  0.0, 20.0
        target_h = target_w = 120
        target_c = 2
        # Read normalisation stats and target shape from meta when available
        # (covers both ONNX and Keras paths; meta is always loaded alongside model)
        if self._tornet_meta:
            try:
                _ms = self._tornet_meta.get('input_shape', [])
                if len(_ms) >= 3:
                    target_h = int(_ms[0]); target_w = int(_ms[1]); target_c = int(_ms[2])
                DBZ_MEAN = float(self._tornet_meta.get('dbz_mean', DBZ_MEAN))
                DBZ_STD  = float(self._tornet_meta.get('dbz_std',  DBZ_STD))
                VEL_MEAN = float(self._tornet_meta.get('vel_mean', VEL_MEAN))
                VEL_STD  = float(self._tornet_meta.get('vel_std',  VEL_STD))
            except Exception:
                pass
        else:
            try:
                ishape = getattr(self._tornet_branch, "input_shape", None)
                if isinstance(ishape, list):
                    ishape = ishape[0]
                if ishape and len(ishape) >= 4:
                    target_h = int(ishape[1] or target_h)
                    target_w = int(ishape[2] or target_w)
                    target_c = int(ishape[3] or target_c)
            except Exception:
                pass

        def _resize(arr):
            img = _PILImage.fromarray(arr.astype(np.float32))
            img = img.resize((target_w, target_h), resample=_PILImage.BILINEAR)
            return np.array(img, dtype=np.float32)

        if isinstance(dbz_array, dict):
            contract = dbz_array
            arr = None
            if target_c >= 7 and contract.get('tensor_7ch') is not None:
                arr = contract['tensor_7ch']
            elif target_c == 3 and contract.get('tensor_3ch') is not None:
                arr = contract['tensor_3ch']
            elif contract.get('tensor_3ch') is not None:
                arr = contract['tensor_3ch']
            else:
                raw = contract.get('raw_fields') or {}
                dbz_array = raw.get('reflectivity')
                vel_array = raw.get('velocity')

            if arr is not None:
                arr = np.nan_to_num(np.asarray(arr, dtype=np.float32), nan=0.0, posinf=1.0, neginf=0.0)
                arr = np.clip(arr, 0.0, 1.0)
                if arr.shape[0] != target_h or arr.shape[1] != target_w:
                    arr = np.stack([_resize(arr[:, :, i]) for i in range(arr.shape[-1])], axis=-1)
                if arr.shape[-1] > target_c:
                    arr = arr[:, :, :target_c]
                elif arr.shape[-1] < target_c:
                    pad = np.zeros((target_h, target_w, target_c - arr.shape[-1]), dtype=np.float32)
                    arr = np.concatenate([arr, pad], axis=-1)
                return arr[np.newaxis, ...].astype(np.float32)

        if vel_array is None:
            vel_array = np.zeros_like(dbz_array, dtype=np.float32)

        dbz_r = _resize(dbz_array)
        vel_r = _resize(vel_array)

        # Fill NaN (outside radar coverage) with 0 before z-scoring.
        # Without this, NaN propagates through Conv2D and saturates the
        # entire 128-d embedding to NaN on every inference call.
        dbz_r = np.nan_to_num(dbz_r, nan=0.0)
        vel_r = np.nan_to_num(vel_r, nan=0.0)

        if target_c == 3:
            dbz_n = np.clip((dbz_r + 20.0) / 80.0, 0.0, 1.0)
            vel_pos = np.clip(vel_r / 30.0, 0.0, 1.0)
            vel_neg = np.clip(-vel_r / 30.0, 0.0, 1.0)
            stacked = np.stack([dbz_n, vel_pos, vel_neg], axis=-1)
        else:
            dbz_n = (dbz_r - DBZ_MEAN) / DBZ_STD
            vel_n = (vel_r - VEL_MEAN) / VEL_STD
            stacked = np.stack([dbz_n, vel_n], axis=-1)
            if target_c > 2:
                pad = np.zeros((target_h, target_w, target_c - 2), dtype=np.float32)
                stacked = np.concatenate([stacked, pad], axis=-1)
            elif target_c < 2:
                stacked = stacked[:, :, :target_c]
        return stacked[np.newaxis, ...].astype(np.float32)

    def _record_tornet_result(self, reason: str, error: Optional[Any] = None) -> None:
        with self._tornet_status_lock:
            self._tornet_counters[reason] = self._tornet_counters.get(reason, 0) + 1
            self._tornet_last_reason = reason
            self._tornet_last_error = str(error)[:200] if error is not None else None
            if reason == 'ok':
                self._tornet_last_success_utc = datetime.utcnow().isoformat() + "Z"

    def get_tornet_status(self) -> Dict[str, Any]:
        """Return operator-facing TorNet load/runtime status for health checks."""
        with self._tornet_status_lock:
            counters = dict(self._tornet_counters)
            last_reason = self._tornet_last_reason
            last_error = self._tornet_last_error
            last_success = self._tornet_last_success_utc
        history = []
        try:
            history = list((self._tornet_meta or {}).get('history') or [])
        except Exception:
            history = []
        return {
            'loaded': bool(self._tornet_branch is not None or self._tornet_onnx is not None),
            'mode': self._tornet_mode,
            'artifact': self._tornet_artifact,
            'providers': list(self._tornet_providers or []),
            'val_auc': (history[-1].get('val_auc') if history else None),
            'epochs': len(history),
            'last_reason': last_reason,
            'last_error': last_error,
            'last_success_utc': last_success,
            'counters': counters,
        }

    def predict_tornet(self, dbz_array, vel_array: Optional[np.ndarray] = None,
                       weather_data: Optional[Dict[str, Any]] = None) -> Optional[float]:
        """Run the TorNet radar branch + combined head for a single location.

        Returns tornado probability (float 0-1) or None if branch not loaded.
        Falls back to the standard predict() path when TorNet branch is unavailable.

        Args:
            dbz_array: 2D raw reflectivity (dBZ) from Level 3 N0Q/N0B
            vel_array: 2D radial velocity (m/s) from Level 3 SRV
            weather_data: Optional weather metrics dict (same format as predict())
        """
        if self._tornet_branch is None and self._tornet_onnx is None:
            self._record_tornet_result('not_loaded')
            return None

        try:
            try:
                x_radar = self.preprocess_l3_for_tornet(dbz_array, vel_array)
            except Exception as _pe:
                self._record_tornet_result('preprocess_failed', _pe)
                logger.warning("predict_tornet preprocessing failed: %s", _pe)
                return None
            # x_radar shape: (1, H, W, C) NHWC from preprocessing
            _check_finite("x_radar", x_radar)

            # Unless the trained combined network is in use, the embedding must not
            # be scored through its fusion head. The ONNX export
            # carries its own trained classifier output — use that directly.
            # Combined-model calibration does not apply to this score.
            if not self.uses_network():
                _names = ([o.name for o in self._tornet_onnx.get_outputs()]
                          if self._tornet_onnx is not None else [])
                if 'logit' not in _names:
                    self._record_tornet_result('main_model_untrained')
                    return None
                try:
                    _feed = {self._tornet_onnx.get_inputs()[0].name:
                             x_radar.transpose(0, 3, 1, 2).astype(np.float32)}
                    _logit = float(np.asarray(
                        self._tornet_onnx.run(['logit'], _feed)[0]).ravel()[0])
                except Exception as _oe:
                    self._record_tornet_result('onnx_failed', _oe)
                    logger.warning("predict_tornet ONNX inference failed: %s", _oe)
                    return None
                if not np.isfinite(_logit):
                    self._record_tornet_result('non_finite_output', _logit)
                    return None
                self._record_tornet_result('ok')
                return float(1.0 / (1.0 + np.exp(-np.clip(_logit, -60.0, 60.0))))

            # ── ONNX inference path (preferred when ONNX session is loaded) ──
            if self._tornet_onnx is not None:
                try:
                    # ONNX model expects NCHW: transpose (1,H,W,C) → (1,C,H,W)
                    x_nchw = x_radar.transpose(0, 3, 1, 2).astype(np.float32)
                    _onnx_inputs = {self._tornet_onnx.get_inputs()[0].name: x_nchw}
                    _onnx_out = self._tornet_onnx.run(['embedding'], _onnx_inputs)
                    embedding = np.asarray(_onnx_out[0], dtype=np.float32)  # (1, 128)
                    if embedding.ndim == 1:
                        embedding = embedding[np.newaxis, :]
                    _check_finite("embedding (TorNet ONNX)", embedding)
                except Exception as _oe:
                    self._record_tornet_result('onnx_failed', _oe)
                    logger.warning("predict_tornet ONNX inference failed: %s", _oe)
                    return None
            else:
                # ── Legacy Keras H5 path ─────────────────────────────────────
                try:
                    with self._model_lock:
                        _raw = self._tornet_branch(x_radar, training=False)
                except Exception as _ke:
                    self._record_tornet_result('keras_failed', _ke)
                    logger.warning("predict_tornet Keras branch failed: %s", _ke)
                    return None
                # S0-2: defensive .numpy() — _raw may already be an ndarray
                # depending on save format; see _to_np() docstring.
                embedding = _to_np(_raw[0] if isinstance(_raw, (list, tuple)) else _raw)  # (1, 128)
            # S0-3 diag: if embedding is NaN but x_radar was clean, the
            # _tornet_branch weights/BN-stats are corrupted.
            _check_finite("embedding (TorNet branch)", embedding)

            # Feed embedding through the combined head if the full combined model is available
            # by substituting the TorNet embedding for the ResNet branch output.
            # We construct a temporary forward pass through the weather + combined head.
            if self.combined_model is not None and weather_data is not None:
                try:
                    w_input = self.preprocess_weather_data(weather_data)        # (1, 12)
                except Exception as _we:
                    self._record_tornet_result('weather_head_failed', _we)
                    logger.warning("predict_tornet weather preprocessing failed: %s", _we)
                    return None
                # S0-3 diag: NaN here means preprocess_weather_data is producing
                # NaN (likely an unhandled None metric or a NaN scaler stat).
                _check_finite("w_input (weather features)", w_input)
                try:
                    with self._model_lock:
                        _w_raw = self.weather_model(w_input, training=False)
                except Exception as _we:
                    self._record_tornet_result('weather_head_failed', _we)
                    logger.warning("predict_tornet weather head failed: %s", _we)
                    return None

                # weather_model may have been retrained with two outputs [prob, severity].
                # Extract the intermediate Dense(32) embedding layer instead.
                if isinstance(_w_raw, (list, tuple)):
                    try:
                        _embed_layer = next(
                            (l for l in reversed(self.weather_model.layers)
                             if l.__class__.__name__ == 'Dense'
                             and l.get_config().get('units') == 32),
                            None
                        )
                        if _embed_layer is not None:
                            _em = tf.keras.Model(self.weather_model.input, _embed_layer.output)
                            with self._model_lock:
                                w_embed = _to_np(_em(w_input, training=False))
                        else:
                            w_embed = np.zeros((1, 32), dtype=np.float32)
                    except Exception:
                        w_embed = np.zeros((1, 32), dtype=np.float32)
                else:
                    # (1, 32) — original single-output weather model.
                    # S0-2: defensive coercion — some save formats return ndarray directly.
                    w_embed = _to_np(_w_raw)
                # S0-3 diag: NaN here = corrupted weather_model weights.
                _check_finite("w_embed (weather Dense32)", w_embed)

                combined_vec = np.concatenate([embedding, w_embed], axis=-1)  # (1, 160)
                # S0-3 diag: redundant if either parent was NaN, but cheap.
                _check_finite("combined_vec", combined_vec)

                # Extract the dense head layers from combined_model
                # (layers after the Concatenate layer)
                head_layers = []
                found_concat = False
                for layer in self.combined_model.layers:
                    # Match any concatenation layer regardless of suffix
                    # (e.g. 'combined_concat_078807', 'concatenate', 'concatenate_1')
                    _ln = layer.name.lower()
                    if 'concat' in _ln:
                        found_concat = True
                        continue
                    if found_concat:
                        head_layers.append(layer)

                # S0-3 (2026-04-24): the combined model has *parallel* output
                # heads — `tornado_probability` (Dense(1, sigmoid)) and
                # `severity` (Dense(4, softmax)) — both branching off the same
                # shared upstream tensor. Iterating layers sequentially
                # collapses x to (1,1) once `tornado_probability` runs, then
                # tries to feed that (1,1) into `severity`, which demands
                # last-dim == 32 and raises ValueError. The observed symptom
                # was every TorNet call returning NaN in prod (see Garvin Co.
                # OK tornado warning on 2026-04-24 where every priority-area
                # scan ended in "cannot convert float NaN to integer").
                #
                # Fix: read the model's output layer names, treat
                # `tornado_probability` as our target head, skip sibling
                # output heads, and stop iteration once the target head runs.
                try:
                    _output_names = set(self.combined_model.output_names or [])
                except Exception:
                    _output_names = set()
                _prob_head_name = (
                    'tornado_probability' if 'tornado_probability' in _output_names else None
                )
                _sibling_outputs = _output_names - (
                    {_prob_head_name} if _prob_head_name else set()
                )

                x = combined_vec
                prob_tensor = None
                for layer in head_layers:
                    _lname = getattr(layer, "name", "") or ""
                    # Skip parallel output heads (e.g. `severity`) — they
                    # branch off an earlier tensor, not from our running x.
                    if _lname in _sibling_outputs:
                        continue
                    if not hasattr(layer, 'call'):
                        continue
                    # S0-3 diag: snapshot input cleanliness so we can detect
                    # a NaN *born* in this layer (input clean → output NaN
                    # ⇒ this layer's weights are the source).
                    _x_in_clean = _check_finite(
                        "head[%s] input" % (_lname or "?"), x
                    )
                    try:
                        x = layer(x, training=False)
                    except (TypeError, ValueError) as _layer_err:
                        # S0-2: previously ``except Exception: pass`` —
                        # silently swallowing errors here meant x stayed
                        # as the numpy ``combined_vec`` and the final
                        # ``.numpy()`` call below threw the exact
                        # "numpy.ndarray object has no attribute numpy"
                        # seen on Apr 22–23. Only skip the well-known
                        # Input-layer shape mismatches; let real bugs
                        # surface so they can be diagnosed.
                        logger.warning(
                            "predict_tornet: skipped head layer %s (%s: %s)",
                            _lname or repr(layer),
                            type(_layer_err).__name__,
                            _layer_err,
                        )
                        continue
                    except Exception as _head_err:
                        self._record_tornet_result('combined_head_failed', _head_err)
                        logger.warning(
                            "predict_tornet combined head failed at %s: %s",
                            _lname or repr(layer),
                            _head_err,
                        )
                        return None
                    # S0-3 diag: check post-layer cleanliness. If input was
                    # clean and output is NOT, this layer is the NaN birth
                    # point — log it loudly.
                    _x_out_clean = _check_finite(
                        "head[%s] output" % (_lname or "?"), x
                    )
                    if _x_in_clean and not _x_out_clean:
                        logger.error(
                            "predict_tornet[diag] NaN BIRTH at head layer '%s' "
                            "(input was clean, output is non-finite) — likely "
                            "corrupted weights or BatchNorm stats in this layer",
                            _lname or repr(layer),
                        )
                    # Stop as soon as we've evaluated the tornado-prob head —
                    # anything after it is a sibling we don't want to chain.
                    if _prob_head_name and _lname == _prob_head_name:
                        prob_tensor = x
                        break

                # Prefer the explicit prob-head output if we captured it;
                # otherwise fall back to whatever x ended up as (covers older
                # single-output checkpoints).
                final = prob_tensor if prob_tensor is not None else x
                # S0-2: defensive coercion — x may be ndarray already.
                if isinstance(final, (list, tuple)):
                    prob = float(_to_np(final[0]).ravel()[0])
                else:
                    prob = float(_to_np(final).ravel()[0])
                # S0-3: surface a clean None rather than letting NaN leak
                # into the blending pipeline in app.py.
                if not np.isfinite(prob):
                    self._record_tornet_result('non_finite_output', prob)
                    logger.warning(
                        "predict_tornet: non-finite prob (%s) — returning None",
                        prob,
                    )
                    return None
                # If value is outside [0, 1] the output layer uses a linear
                # activation and we received a raw logit — apply sigmoid.
                if not (0.0 <= prob <= 1.0):
                    prob = float(1.0 / (1.0 + np.exp(-prob)))
                prob = float(np.clip(prob, 0.0, 1.0))
            else:
                # No combined model — use a simple linear probe on the embedding
                prob = float(np.clip(np.mean(embedding), 0, 1))

            # Apply calibration if available and not bypassed.
            # Temperature scaling is preferred over Platt: one parameter, more
            # robust on small cohorts.  Falls back to Platt if T is not loaded.
            if not _platt_bypass_enabled():
                if self._temp_T is not None:
                    prob_clipped = float(np.clip(prob, 1e-7, 1 - 1e-7))
                    logit = float(np.log(prob_clipped / (1.0 - prob_clipped)))
                    prob  = float(1.0 / (1.0 + np.exp(-logit / self._temp_T)))
                elif self._platt_a is not None and self._platt_b is not None:
                    logit = self._platt_a * prob + self._platt_b
                    prob  = float(1.0 / (1.0 + np.exp(-logit)))

            self._record_tornet_result('ok')
            return prob

        except Exception as e:
            self._record_tornet_result('unexpected_error', e)
            logger.warning("predict_tornet failed: %s", e)
            return None

    def is_model_trained(self) -> bool:
        """S0-P0: returns True iff _load_model() loaded weights from disk.

        Health endpoints should fail fast when this is False — the model
        is running on a fresh untrained network and predictions are meaningless.
        """
        return bool(self._model_is_trained)

    def _warn_if_untrained(self) -> None:
        """S0-P0: warn loudly on each of the first N predictions made against an
        untrained model. Throttled so we don't flood the log once the operator
        is aware. Also emits once every 1000 calls thereafter as a heartbeat."""
        if self._model_is_trained:
            return
        self._untrained_warn_count += 1
        n = self._untrained_warn_count
        if n <= 5 or n % 1000 == 0:
            logger.warning(
                "UNTRAINED MODEL: prediction #%d is running against a freshly-built "
                "network (no trained weights loaded). Output is meaningless. "
                "Restore tornado_ai_combined.h5 from backup or retrain immediately.",
                n,
            )

    def uses_network(self) -> bool:
        """True when the combined neural network contributes to scores.

        Off by default. CALM_ESTIMATE_MODE=model turns it on, and only if
        trained weights are actually loaded.
        """
        return (self._estimate_mode() == 'model' and self.model is not None
                and self._model_is_trained)

    # CALM_ESTIMATE_MODE: radar (default) = weather formulas + TorNet radar AI;
    # ingredients = weather formulas and measured radar only; model = also the
    # combined network. Replayed on 300 NWS warnings from 2026, 20 min ahead,
    # radar mode flagged 35% of tornado warnings (6% of severe-only ones) and
    # ingredients mode 24% (8%). Re-run that comparison before changing this.
    @staticmethod
    def _estimate_mode() -> str:
        mode = os.getenv('CALM_ESTIMATE_MODE', 'radar').strip().lower()
        return mode if mode in ('radar', 'ingredients', 'model') else 'radar'

    def uses_radar_ai(self) -> bool:
        """True when the TorNet radar network contributes to scores."""
        return (self._estimate_mode() != 'ingredients'
                and (self._tornet_branch is not None or self._tornet_onnx is not None))

    # The lost combined network returned about 0.55 for nearly every storm, and
    # the 80/20 blend and its thresholds were tuned around that. Radar mode keeps
    # the constant so scores behave as they did, without needing the network.
    NETWORK_STAND_IN = 0.55

    # Storm score = log(1 + 4*STP) + 2*TorNet, mapped onto the 0-1 scale the site
    # uses: 2.4 -> 0.45 (kept), 2.8 -> 0.50 (moderate), 3.8 -> 0.70 (high). It stays
    # below 0.85 because EXTREME needs measured rotation (Vrot override).
    # Tuned on 520 NWS warnings from 2026, 20 min ahead, then frozen and checked on
    # 1,180 others from different days. Both scan paths together, before -> after:
    # tornado warnings kept 34% -> 37%, severe-only storms 11.4% -> 8.6%.
    # CALM_STORM_SCORE_DISABLED=true restores the previous formula.
    STORM_SCORE_POINTS = ((0.0, 2.4, 2.8, 3.8, 5.2), (0.0, 0.45, 0.50, 0.70, 0.84))

    @classmethod
    def storm_score(cls, stp, tornet_prob) -> Optional[float]:
        """0-1 score from STP and the TorNet radar AI, or None if either is missing."""
        if os.getenv('CALM_STORM_SCORE_DISABLED', 'false').strip().lower() in ('1', 'true', 'yes'):
            return None
        try:
            stp, tornet_prob = float(stp), float(tornet_prob)
        except (TypeError, ValueError):
            return None
        if not (math.isfinite(stp) and math.isfinite(tornet_prob)):
            return None
        raw = math.log1p(4.0 * max(0.0, stp)) + 2.0 * min(1.0, max(0.0, tornet_prob))
        return float(np.interp(raw, *cls.STORM_SCORE_POINTS))

    @classmethod
    def storm_score_reachable(cls, stp) -> bool:
        """False when no TorNet value could lift this STP to the 0.45 cutoff."""
        best = cls.storm_score(stp, 1.0)
        return best is not None and best >= 0.45

    @staticmethod
    def severity_for(probability: float) -> str:
        """Tier for a score; same cutoffs as predict()."""
        return ('LOW' if probability < 0.5 else 'MODERATE' if probability < 0.7
                else 'HIGH' if probability < 0.85 else 'EXTREME')

    def rescore(self, prediction: Dict[str, Any], stp, tornet_prob) -> Optional[float]:
        """Replace predict()'s score and tier with the storm score.

        Returns the new score, or None (prediction untouched) when it does not
        apply: radar AI off, STP or TorNet missing, or no storm echo.
        """
        if (self._estimate_mode() != 'radar' or prediction.get('status') != 'success'
                or not (prediction.get('raw_output') or {}).get('has_reflectivity')):
            return None
        score = self.storm_score(stp, tornet_prob)
        if score is not None:
            prediction['probability'] = score
            prediction['severity'] = self.severity_for(score)
            prediction['raw_output']['method'] = 'storm_score'
        return score

    @staticmethod
    def _ingredient_score(cape: float, helicity: float, wind_shear: float) -> float:
        """Starting score when no tornado-favourable pattern is met.

        Geometric blend of instability, 0-3 km SRH and deep-layer shear: zero if
        any one is missing. The floors and caps in predict() then apply.
        """
        parts = (max(0.0, cape) / 3000, max(0.0, helicity) / 300, max(0.0, wind_shear) / 50)
        product = 1.0
        for part in parts:
            product *= min(1.0, part)
        return 0.6 * product ** 0.5

    def predict(self, radar_data: Optional[np.ndarray] = None,
                weather_data: Optional[Dict[str, Any]] = None,
                tornet_prob: Optional[float] = None) -> Dict[str, Any]:
        """Make a prediction using the model.

        Args:
            radar_data:   Optional radar image tensor.
            weather_data: Optional atmospheric metrics dict.
            tornet_prob:  Optional TorNet ONNX probability (0–1) already computed
                          by the caller via predict_tornet().  When supplied this
                          replaces the unreliable morphological hook-echo detector
                          with TorNet's learned radar-structure assessment — the
                          correct way to ask 'does this radar patch look tornadic?'

        Returns:
            Dictionary with prediction results
        """
        try:
            use_network = self.uses_network()

            # If both data sources are None, return error
            if radar_data is None and weather_data is None:
                logger.error("No data provided for prediction")
                return {
                    'status': 'error',
                    'message': 'No data provided for prediction'
                }
            
            tornado_prob = severity = severity_confidence = None
            tornado_probability = 0.0  # set from the ingredients below
            severity_mapping = {0: 'low', 1: 'moderate', 2: 'high', 3: 'extreme'}
            if use_network:
                # Preprocess radar data (or use fallback empty image)
                if radar_data is not None:
                    processed_radar = self.preprocess_radar_image(radar_data)
                else:
                    # Create an empty radar image
                    processed_radar = np.zeros((1, *self.radar_image_size, 3), dtype=np.float32)
                    logger.warning("Using empty radar data for prediction")
            
                # Preprocess weather data (or use fallback values)
                if weather_data is not None:
                    processed_weather = self.preprocess_weather_data(weather_data)
                else:
                    # Create empty weather data with zeros
                    processed_weather = np.zeros((1, 12), dtype=np.float32)
                    logger.warning("Using empty weather data for prediction")
            
                # Make prediction — lock serialises concurrent TF calls (BatchNorm is not thread-safe)
                with self._model_lock:
                    tornado_prob, severity = self.model.predict([processed_radar, processed_weather], verbose=0)
            
                # Interpret results
                tornado_probability = float(tornado_prob[0][0])
                severity_index = np.argmax(severity[0])
                severity_label = severity_mapping.get(severity_index, 'unknown')

                # Apply calibration (temperature scaling preferred; Platt as fallback).
                if not _platt_bypass_enabled():
                    if self._temp_T is not None:
                        _p = float(np.clip(tornado_probability, 1e-7, 1 - 1e-7))
                        _logit = float(np.log(_p / (1.0 - _p)))
                        tornado_probability = float(1.0 / (1.0 + np.exp(-_logit / self._temp_T)))
                        logger.debug("Temp scaling applied: T=%.4f -> p=%.3f", self._temp_T, tornado_probability)
                    elif self._platt_a is not None and self._platt_b is not None:
                        logit = self._platt_a * tornado_probability + self._platt_b
                        tornado_probability = float(1.0 / (1.0 + np.exp(-logit)))
                        logger.debug("Platt applied: a=%.4f b=%.4f -> p=%.3f",
                                     self._platt_a, self._platt_b, tornado_probability)
                else:
                    logger.debug("Using raw sigmoid probability: %.3f (Platt bypassed)",
                                 tornado_probability)

                # Confidence in the severity class chosen by the model (not overall prediction confidence)
                severity_confidence = float(np.max(severity[0]))

            # ----------------------------------------------------------------
            # Extract all tornado ingredients from weather_data
            # ----------------------------------------------------------------
            cape     = weather_data.get('cape', 0) if weather_data else 0
            helicity = weather_data.get('helicity', 0) if weather_data else 0   # 0-3 km SRH
            wind_shear = weather_data.get('wind_shear', 0) if weather_data else 0  # 0-6 km bulk shear (kt)
            stp      = float(weather_data.get('significant_tornado', 0) or 0) if weather_data else 0
            scp      = float(weather_data.get('supercell_composite', 0) or 0) if weather_data else 0
            # 0-1 km SRH (key low-level rotation indicator; may come from HRRR or MetPy)
            # Key variants: 'srh_01km' = canonical (DB + both paths), 'srh_01km_m2_s2' = HRRR alias,
            # 'srh_01_km_m2_s2' = MetPy alias. Check canonical first so no path is silently zeroed.
            srh_01km = float(
                weather_data.get('srh_01km')
                or weather_data.get('srh_01km_m2_s2')
                or weather_data.get('srh_01_km_m2_s2')
                or 0
            ) if weather_data else 0
            # 850-500 mb lapse rate (°C/km) from HRRR; None/0 means data unavailable
            lapse_rate = float(weather_data.get('lapse_rate') or 0) if weather_data else 0

            if isinstance(wind_shear, str):
                match = re.search(r'[-+]?\d*\.?\d+', wind_shear)
                wind_shear = float(match.group()) if match else 0

            stand_in = not use_network and self._estimate_mode() != 'ingredients'
            if stand_in:
                tornado_probability = self.NETWORK_STAND_IN if weather_data else 0.0
            elif not use_network:
                tornado_probability = self._ingredient_score(cape, helicity, wind_shear)

            # ----------------------------------------------------------------
            # Reflectivity stats upfront — used by floors and confirmation gate.
            # Only channel 0 (reflectivity) indicates actual storm presence.
            # SRV channels (1+2) have non-zero values from background wind everywhere.
            # ----------------------------------------------------------------
            storm_echo_pct = 0.0
            has_reflectivity = False
            if radar_data is not None and hasattr(radar_data, 'shape') and radar_data.ndim == 3 and radar_data.shape[2] >= 1:
                storm_echo_pct = float(np.mean(radar_data[:, :, 0] > 0.35))
                has_reflectivity = storm_echo_pct >= 0.03  # ≥3% moderate-or-greater echo

            # ----------------------------------------------------------------
            # SRV couplet — local neighborhood approach.
            # Global max() is always 1.0 whenever any SRV data exists.
            # Instead: dilate each channel by 15 pixels (≈7 km) then take the
            # pixel-wise minimum of the two local maxima.  High value only when
            # strong inbound AND strong outbound co-exist nearby (actual rotation).
            # ----------------------------------------------------------------
            srv_couplet_kt = 0.0
            _couplet_peak_rc = None  # (row, col) pixel of strongest couplet — used for hook co-location
            if radar_data is not None and hasattr(radar_data, 'shape') and radar_data.ndim == 3 and radar_data.shape[2] >= 3:
                try:
                    from scipy.ndimage import maximum_filter
                    _nbr = 15
                    local_max_in  = maximum_filter(radar_data[:, :, 1], size=_nbr)
                    local_max_out = maximum_filter(radar_data[:, :, 2], size=_nbr)
                    couplet_field = np.minimum(local_max_in, local_max_out)
                    # 99.5th percentile isolates the strongest couplet region
                    # 30 m/s normalization × 1.94384 kt/ms⁻¹
                    srv_couplet_kt = float(np.percentile(couplet_field, 99.5)) * 30.0 * 1.94384
                    if srv_couplet_kt >= 30:
                        _couplet_peak_rc = np.unravel_index(np.argmax(couplet_field), couplet_field.shape)
                except Exception:
                    srv_couplet_kt = 0.0

            # ----------------------------------------------------------------
            # Hook echo detection — morphological curvature/convexity analysis
            # of the reflectivity field.  When the hook echo location is also
            # spatially collocated with the SRV velocity couplet that is the
            # classic dual-confirmation tornadic mesocyclone signature.
            # ----------------------------------------------------------------
            hook_confidence = 0.0
            hook_confirmed_by_srv = False
            if has_reflectivity and radar_data is not None:
                try:
                    if self._radar_processor is None:
                        from utils.radar_processor import RadarProcessor
                        self._radar_processor = RadarProcessor()
                    # Denormalise Ch0 back to dBZ for the morphology algorithm
                    ref_dbz = radar_data[:, :, 0] * 100.0 - 20.0
                    hook_result = self._radar_processor.detect_hook_echoes(ref_dbz)
                    hook_confidence = hook_result.get('confidence', 0.0)
                    # Co-location check: hook echo within ~40 px of peak SRV couplet
                    if hook_confidence > 0.5 and _couplet_peak_rc is not None:
                        hx, hy = hook_result.get('location', (0, 0))  # detect_hook_echoes returns (col, row)
                        dist_px = float(np.hypot(_couplet_peak_rc[0] - hy, _couplet_peak_rc[1] - hx))
                        if dist_px < 40:
                            hook_confirmed_by_srv = True
                            logger.info(
                                "Hook echo + SRV couplet co-located (dist=%.0fpx conf=%.2f srv=%.0fkt)",
                                dist_px, hook_confidence, srv_couplet_kt,
                            )
                except Exception:
                    pass

            # ----------------------------------------------------------------
            # OVERRIDE: Raise probability when composite ingredients favor tornadoes.
            # Priority order: STP (best single discriminator) > classic CAPE/SRH/shear > nocturnal LLJ.
            # ----------------------------------------------------------------
            h_factor  = min(1.0, helicity / 300)
            c_factor  = min(1.0, cape / 3000)
            s_factor  = min(1.0, wind_shear / 50)
            stp_factor = min(1.0, stp / 4.0)

            nocturnal_tornado_env = helicity >= 200 and wind_shear >= 30 and has_reflectivity
            classic_tornado_env   = helicity >= 150 and cape >= 1200 and wind_shear >= 20 and has_reflectivity
            stp_tornado_env       = stp >= 1.0

            if stp_tornado_env or classic_tornado_env or nocturnal_tornado_env:
                if stp_tornado_env:
                    # STP-driven path.  Scale forced probability from STP with a steeper
                    # curve so high-STP environments clearly separate from marginal ones:
                    #   STP=1.0 → 0.40   STP=1.5 → 0.48   STP=2.0 → 0.55
                    #   STP=3.0 → 0.68   STP=4.0 → 0.75
                    #
                    # Ceiling lowered from 0.85 → 0.75 so STP alone caps out at
                    # HIGH (< 0.85 severity band), not EXTREME. EXTREME requires
                    # radar-confirmed rotation (Vrot override ≥ 80 kt). This was
                    # producing uniform 80%/EXTREME predictions on every warning
                    # area whose STP saturated the blend.
                    forced_probability = min(0.75, 0.25 + stp_factor * 0.50)
                    logger.info(f"STP override path: STP={stp:.2f}, forced={forced_probability:.2f}")
                elif nocturnal_tornado_env and not classic_tornado_env:
                    c_factor = max(c_factor, 0.3)
                    raw_prob = (h_factor * c_factor * s_factor) ** 0.5
                    forced_probability = 0.1 + (raw_prob * 0.6)
                    logger.info(f"NOCTURNAL override path: helicity={helicity}, wind_shear={wind_shear}, CAPE={cape}")
                else:
                    raw_prob = (h_factor * c_factor * s_factor) ** 0.5
                    forced_probability = 0.1 + (raw_prob * 0.6)

                # Always blend physics with the model — do not gate on forced > model.
                # The main model's raw sigmoid is poorly calibrated post-training and
                # outputs ~0.55 for virtually all MODERATE-range inputs regardless of
                # ingredient strength.  The `forced > model` guard prevented the physics
                # formula from ever firing, collapsing every prediction to 55%.
                # Using a high physics weight (0.80) lets STP/CAPE/SRH drive the value
                # while the model contributes a 20% correction signal.
                override_weight = float(os.getenv("MODEL_OVERRIDE_WEIGHT", "0.80"))
                override_weight = max(0.0, min(1.0, override_weight)) if (use_network or stand_in) else 1.0
                _model_raw = tornado_probability
                tornado_probability = (1.0 - override_weight) * _model_raw + override_weight * forced_probability
                logger.info(f"PHYSICS BLEND: base={_model_raw:.2f} forced={forced_probability:.2f} "
                            f"→ {tornado_probability:.2f} (STP={stp:.2f} SRH={helicity:.0f} "
                            f"shear={wind_shear:.0f} weight={override_weight:.2f})")

            # ----------------------------------------------------------------
            # SRV couplet floor: detected rotation in NEXRAD SRV raises probability floor.
            # Requires minimum CAPE (1000 J/kg) — below this threshold a velocity couplet
            # is almost certainly non-convective (stratiform banding, QLCS bow, LLJ shear,
            # or noise) and should not elevate tornado probability.
            # 200 J/kg was too permissive → raised to 500 → raised to 1000 to reduce false positives
            # in marginal spring environments (500-900 J/kg with strong shear but no real convection).
            # ----------------------------------------------------------------
            if cape >= 750:
                if srv_couplet_kt >= 70:
                    tornado_probability = max(tornado_probability, 0.55)
                    logger.info(f"SRV couplet {srv_couplet_kt:.0f} kt — floor raised to 0.55")
                elif srv_couplet_kt >= 50:
                    tornado_probability = max(tornado_probability, 0.45)
                    logger.info(f"SRV couplet {srv_couplet_kt:.0f} kt — floor raised to 0.45")
                # Below 50 kt: pre-rotation only, no floor applied
            else:
                if srv_couplet_kt >= 50:
                    logger.info(f"SRV couplet {srv_couplet_kt:.0f} kt ignored — CAPE={cape} J/kg < 1000 J/kg floor for convective tornado")

            # ── Radar structure quality floor ────────────────────────────────
            # TorNet (when available) replaces the hand-crafted morphological
            # hook-echo detector.  TorNet was trained on tens of thousands of
            # real NEXRAD tornadic patches and has *learned* what hook echoes,
            # tight rotation, and supercell structure look like — far more
            # reliably than curvature/convexity math on a normalised image.
            #
            # The morphological detector stays only for the dual-confirmation
            # path (hook + co-located SRV couplet), which is physically sound
            # regardless of TorNet availability.
            if hook_confirmed_by_srv:
                # Dual confirmation: morphology + velocity couplet co-located
                tornado_probability = max(tornado_probability, 0.60)
                logger.info("Hook echo confirmed by SRV couplet — floor raised to 0.60")
            elif tornet_prob is not None and math.isfinite(float(tornet_prob)):
                # TorNet radar assessment — tiered floor based on model confidence
                tp = float(tornet_prob)
                if tp >= 0.65:
                    tornado_probability = max(tornado_probability, 0.55)
                    logger.info("TorNet radar structure floor: p=%.3f → floor 0.55", tp)
                elif tp >= 0.45:
                    tornado_probability = max(tornado_probability, 0.40)
                    logger.info("TorNet radar structure floor: p=%.3f → floor 0.40", tp)
                elif tp >= 0.30:
                    tornado_probability = max(tornado_probability, 0.28)
                    logger.info("TorNet radar structure floor: p=%.3f → floor 0.28", tp)
                # Below 0.30: TorNet sees no meaningful tornado structure — no floor
            else:
                # TorNet unavailable — standalone morphological hook echo
                # floor disabled (was generating 100+ false positives per session
                # by detecting shape irregularity in ordinary storm precipitation).
                # Only the dual-confirmation path above (hook + SRV co-located) is
                # used as the morphological floor when TorNet is not loaded.
                if hook_confidence >= 0.8:
                    logger.debug(
                        "Hook echo (conf=%.2f) detected but TorNet unavailable — "
                        "standalone floor suppressed to avoid false positives",
                        hook_confidence,
                    )

            # ----------------------------------------------------------------
            # STP & SCP probability floors (composite parameters used explicitly)
            # ----------------------------------------------------------------
            if stp >= 8.0:
                tornado_probability = max(tornado_probability, 0.70)
            elif stp >= 4.0:
                tornado_probability = max(tornado_probability, 0.55)
            elif stp >= 2.0:
                tornado_probability = max(tornado_probability, 0.40)
            elif stp >= 1.0:
                tornado_probability = max(tornado_probability, 0.25)

            # SCP floors only meaningful when convection is actually occurring AND there
            # is sufficient CAPE.  High SCP with low CAPE typically reflects strong shear
            # in a cap-suppressed environment — not an active tornado threat.
            if has_reflectivity and cape >= 1000:
                if scp >= 8.0:
                    tornado_probability = max(tornado_probability, 0.50)
                elif scp >= 4.0:
                    tornado_probability = max(tornado_probability, 0.30)

            # ----------------------------------------------------------------
            # 0-1 km SRH floor: direct low-level rotation indicator.
            # Only applies when there is actual storm echo AND sufficient CAPE.
            # SRH01 > 150 in spring is common across the Ohio Valley with LLJ setups
            # that have no convective instability — without CAPE the rotation is
            # environmental (not storm-relative) and does not indicate a tornado threat.
            # ----------------------------------------------------------------
            if has_reflectivity and cape >= 1000:
                if srh_01km >= 200:
                    tornado_probability = max(tornado_probability, 0.45)
                    logger.info(f"SRH01 {srh_01km:.0f} m²/s² — floor raised to 0.45")
                elif srh_01km >= 150:
                    tornado_probability = max(tornado_probability, 0.35)
                    logger.info(f"SRH01 {srh_01km:.0f} m²/s² — floor raised to 0.35")
                # Below 150 m²/s²: insufficient low-level rotation, no floor applied
            elif has_reflectivity and srh_01km >= 150:
                logger.info(f"SRH01 {srh_01km:.0f} m²/s² floor ignored — CAPE={cape} J/kg insufficient")

            # ----------------------------------------------------------------
            # Upper-bound constraints — relax when STP or SRV indicate real threat.
            # ----------------------------------------------------------------
            nocturnal_relaxed = helicity >= 200 and wind_shear >= 30
            high_stp          = stp >= 2.0   # STP ≥ 2 bypasses weaker ingredient caps
            # strong_rotation: use ONLY hook_confirmed_by_srv (morphological hook echo +
            # velocity couplet co-location).  The SRV couplet metric (srv_couplet_kt) is
            # derived from normalized [0-1] rendered-image pixels and max out at ~58 kt
            # regardless of input — background environmental wind shear routinely reaches
            # the >= 50 kt threshold, making srv_couplet_kt a false positive for rotation
            # in every MODERATE+ CAPE environment.  Removing it restores proper helicity
            # differentiation and prevents all predictions from collapsing to 55%.
            strong_rotation   = hook_confirmed_by_srv and cape >= 1000

            # CAPE caps (relaxed if STP is high — MUCAPE may be distributed aloft)
            # Classic tornado envs (cape 1200-1500 J/kg with strong SRH/shear + storm echo)
            # are common in the Ohio Valley / Southeast and should not be hard-capped at 0.35.
            if cape < 800 and not high_stp and not strong_rotation:
                cap = 0.3 if (nocturnal_relaxed or srh_01km >= 100) else 0.1
                tornado_probability = min(tornado_probability, cap)
            elif cape < 1500 and not (high_stp or strong_rotation):
                cap = 0.55 if classic_tornado_env else 0.35
                tornado_probability = min(tornado_probability, cap)
            elif cape < 2500 and not high_stp:
                tornado_probability = min(tornado_probability, 0.55)

            # Helicity caps (relaxed if STP or SRV compensates)
            if helicity < 100 and not (high_stp or strong_rotation):
                tornado_probability = min(tornado_probability, 0.1)
            elif helicity < 200 and not (high_stp or strong_rotation):
                tornado_probability = min(tornado_probability, 0.35)
            elif helicity < 300 and not high_stp:
                tornado_probability = min(tornado_probability, 0.65)

            # Wind shear caps
            if wind_shear < 20 and not (high_stp or strong_rotation):
                tornado_probability = min(tornado_probability, 0.1)
            elif wind_shear < 30 and not high_stp:
                tornado_probability = min(tornado_probability, 0.35)
            elif wind_shear < 40 and not high_stp:
                tornado_probability = min(tornado_probability, 0.60)

            # ----------------------------------------------------------------
            # Lapse rate cap: a stable or near-isothermal mid-level profile
            # (850-500 mb lapse rate < 5.0 °C/km) strongly suppresses convective
            # development regardless of SRH or shear.  Only applied when we have a
            # valid HRRR lapse rate (> 0) — a value of 0 means data was unavailable
            # and we should not penalise based on missing data.
            # STP >= 2 is allowed to bypass (elevated instability may exist aloft).
            # ----------------------------------------------------------------
            if 0 < lapse_rate < 5.0 and not high_stp:
                tornado_probability = min(tornado_probability, 0.15)
                logger.info(f"Lapse rate {lapse_rate:.1f} °C/km — stable profile, capped at 0.15")
            elif 0 < lapse_rate < 6.0 and not high_stp:
                tornado_probability = min(tornado_probability, 0.30)
                logger.info(f"Lapse rate {lapse_rate:.1f} °C/km — marginal profile, capped at 0.30")

            # Extreme-risk cap: require composite support (STP or raw ingredients)
            if stp < 4.0 and (cape < 3000 or helicity < 300 or wind_shear < 45):
                tornado_probability = min(tornado_probability, 0.70)

            # ----------------------------------------------------------------
            # Radar confirmation gate: without storm echoes cap the probability.
            # Only channel 0 (reflectivity) is used — SRV channels (1+2) have
            # non-zero values wherever there is any wind and are not a storm indicator.
            # ----------------------------------------------------------------
            if not has_reflectivity:
                # No storm echo: cap based on how extreme the composite parameters are.
                # High STP (≥ 2) may reflect an elevated-storm environment — allow moderate risk.
                if stp >= 2.0:
                    tornado_probability = min(tornado_probability, 0.25)
                elif stp >= 1.0:
                    tornado_probability = min(tornado_probability, 0.18)
                else:
                    tornado_probability = min(tornado_probability, 0.12)

            # ----------------------------------------------------------------
            # Climatological base-rate adjustment (Nadocast-inspired)
            # _climo_prob = avg tornadoes/yr for this 1° cell + month.
            # Areas with low historical tornado frequency get a soft
            # probability discount; historically active areas allow higher
            # confidence.  30% weight so expert gates still dominate.
            # ----------------------------------------------------------------
            climo_prob = float(weather_data.get('_climo_prob') or 0.0) if weather_data else 0.0
            if climo_prob >= 0:
                national_avg = 0.004  # ~0.4 tornadoes/yr per 1° CONUS cell
                climo_rate = climo_prob if climo_prob > 0 else national_avg * 0.1
                climo_factor = max(0.25, min(2.5, climo_rate / national_avg))
                climo_factor_capped = min(1.0, climo_factor)  # only discount, never boost
                blended = tornado_probability * (0.70 + 0.30 * climo_factor_capped)
                blended = max(0.0, min(1.0, blended))
                if abs(blended - tornado_probability) > 0.01:
                    logger.debug(
                        "Climo adjustment: %.3f → %.3f (factor=%.2f capped=%.2f rate/yr=%.4f)",
                        tornado_probability, blended, climo_factor, climo_factor_capped, climo_prob,
                    )
                tornado_probability = blended

            # ----------------------------------------------------------------
            # Derive severity from final probability (always consistent)
            # ----------------------------------------------------------------
            if tornado_probability < 0.5:
                severity_index = 0   # LOW  — hidden from predictions tab
            elif tornado_probability < 0.7:
                severity_index = 1   # MODERATE
            elif tornado_probability < 0.85:
                severity_index = 2   # HIGH
            else:
                severity_index = 3   # EXTREME
            severity_label = severity_mapping.get(severity_index, 'unknown')

            logger.info(
                "Prediction: prob=%.2f sev=%s | CAPE=%d SRH03=%d shear=%d STP=%.2f SCP=%.2f SRH01=%d SRV=%.0fkt",
                tornado_probability, severity_label, cape, helicity, wind_shear,
                stp, scp, srh_01km, srv_couplet_kt,
            )

            # MC Dropout uncertainty — BatchNorm frozen to inference mode, band
            # anchored on the surfaced probability (2026-06-27 rebuild).
            uncertainty = self.predict_with_uncertainty(
                radar_data, weather_data,
                displayed_probability=min(1.0, max(0.0, tornado_probability)),
            ) if use_network else None

            # Gradient-based feature attribution
            attribution = (self.compute_feature_attribution(radar_data, weather_data)
                           if use_network else [])

            return {
                'status': 'success',
                'probability': min(1.0, max(0.0, tornado_probability)),
                'severity': severity_label.upper(),
                'severity_confidence': severity_confidence,
                'uncertainty': uncertainty,
                'feature_attribution': attribution,
                'raw_output': {
                    'method': 'model' if use_network else 'radar' if stand_in else 'ingredients',
                    'tornado_prob': float(tornado_prob[0][0]) if use_network else None,
                    'severity_scores': [float(s) for s in severity[0]] if use_network else None,
                    'cape': cape,
                    'helicity': helicity,
                    'wind_shear': wind_shear,
                    'stp': stp,
                    'scp': scp,
                    'srh_01km': srh_01km,
                    'srv_couplet_kt': srv_couplet_kt,
                    'has_reflectivity': has_reflectivity,
                }
            }
            
        except Exception as e:
            logger.error(f"Error making prediction: {e}")
            return {
                'status': 'error',
                'message': f'Error making prediction: {str(e)}',
                'probability': 0.1,  # Default low probability
                'severity': 'LOW',   # Default low severity
                'confidence': 0.5    # Default moderate confidence
            }

    # ------------------------------------------------------------------ #
    #  Feature 9 – MC Dropout uncertainty estimation                       #
    # ------------------------------------------------------------------ #
    def predict_with_uncertainty(
        self,
        radar_data: Optional[np.ndarray] = None,
        weather_data: Optional[Dict[str, Any]] = None,
        n_samples: Optional[int] = None,
        displayed_probability: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Run N stochastic forward passes (Dropout active, BatchNorm frozen to
        inference mode) to estimate prediction uncertainty.

        2026-06-27 rebuild — fixes two faults from the methodology audit:
          • BatchNorm corruption: the two head BN layers ran with batch statistics
            on a batch of 1 (training=True), so the spread was BN noise, not Dropout
            uncertainty. We pin every BatchNormalization layer to inference mode for
            the passes (trainable=False makes BN use moving mean/var even under
            training=True — documented Keras behavior), then restore the flags.
            Dropout stays stochastic.
          • Band excluded the shown number: the raw sigmoid sampled here is
            re-weighted ~80% by the physics blend downstream, so the raw band rarely
            bracketed the surfaced probability. When `displayed_probability` is given
            we anchor the band on it (additive shift of the Dropout-derived spread),
            so the interval always contains the shown value. Conservative: in the
            blend regime the true displayed spread is narrower, so this can slightly
            over-state uncertainty (the safe direction).

        Known limitation: only the combined CNN is sampled — the scan-path TorNet
        (ONNX) blend and any Vrot override are deterministic here, so their
        uncertainty is not captured. Persisting the band to the DB (A.2) lets us
        later measure empirical coverage and tighten this.

        Returns dict with mean, std, p10, p90 (probabilities in [0, 1]).
        """
        _anchor = None
        if displayed_probability is not None:
            try:
                _anchor = float(min(1.0, max(0.0, displayed_probability)))
            except Exception:
                _anchor = None
        fallback = {
            'mean': _anchor if _anchor is not None else 0.1, 'std': 0.0,
            'p10': _anchor if _anchor is not None else 0.1,
            'p90': _anchor if _anchor is not None else 0.1,
        }
        if self.model is None:
            return fallback

        if n_samples is None:
            try:
                n_samples = int(os.getenv("MC_DROPOUT_PASSES", "20"))
            except Exception:
                n_samples = 20
        n_samples = max(5, min(100, int(n_samples)))

        # Collect every BatchNormalization layer, recursing into nested sub-models
        # (radar_model / weather_model / ResNet backbone), so we can pin them to
        # inference mode during the stochastic passes.
        def _collect_bn(layer, acc):
            if isinstance(layer, layers.BatchNormalization):
                acc.append(layer)
            for sub in getattr(layer, 'layers', []):
                _collect_bn(sub, acc)

        bn_layers = []
        try:
            for lyr in self.model.layers:
                _collect_bn(lyr, bn_layers)
        except Exception:
            bn_layers = []
        saved_trainable = [bn.trainable for bn in bn_layers]

        try:
            radar_in = tf.constant(
                self.preprocess_radar_image(radar_data)
                if radar_data is not None
                else np.zeros((1, *self.radar_image_size, 3), dtype=np.float32),
                dtype=tf.float32,
            )
            weather_in = tf.constant(
                self.preprocess_weather_data(weather_data)
                if weather_data is not None
                else np.zeros((1, 12), dtype=np.float32),
                dtype=tf.float32,
            )
            probs = []
            with self._model_lock:
                try:
                    for bn in bn_layers:
                        bn.trainable = False  # inference-mode BN under training=True
                    for _ in range(n_samples):
                        # training=True keeps Dropout active; BN uses moving stats.
                        out = self.model([radar_in, weather_in], training=True)
                        probs.append(float(out[0][0][0]))
                finally:
                    for bn, t in zip(bn_layers, saved_trainable):
                        try:
                            bn.trainable = t
                        except Exception:
                            pass
            probs = np.array(probs, dtype=np.float32)
            raw_mean = float(np.mean(probs))
            raw_std  = float(np.std(probs))
            raw_p10  = float(np.percentile(probs, 10))
            raw_p90  = float(np.percentile(probs, 90))

            if _anchor is not None:
                # Shift the Dropout-derived spread so its centre lands on the
                # surfaced probability — the band then always contains the shown number.
                offset = _anchor - raw_mean
                _clip = lambda v: float(min(1.0, max(0.0, v + offset)))
                lo, hi = _clip(raw_p10), _clip(raw_p90)
                return {'mean': _anchor, 'std': raw_std, 'p10': min(lo, hi), 'p90': max(lo, hi)}
            return {'mean': raw_mean, 'std': raw_std, 'p10': raw_p10, 'p90': raw_p90}
        except Exception as e:
            logger.warning(f"MC Dropout uncertainty failed: {e}")
            return fallback

    # ------------------------------------------------------------------ #
    #  Platt scaling calibrator                                            #
    # ------------------------------------------------------------------ #
    def _record_platt_attempt(self, payload: Dict[str, Any]) -> None:
        payload = dict(payload)
        payload.setdefault("ts", datetime.utcnow().isoformat() + "Z")
        try:
            _append_jsonl(_platt_attempt_log_path(self.model_path), payload)
        except OSError as e:
            logger.warning("Could not write Platt attempt log: %s", e)

    def train_platt_calibrator_with_quality_gate(
        self, raw_probs: List[float], labels: List[int]
    ) -> bool:
        """Compatibility wrapper for callers/tests that want the gated path."""
        return self.train_platt_calibrator(raw_probs, labels)

    def train_platt_calibrator(self, raw_probs: List[float], labels: List[int]) -> bool:
        """Fit a Platt scaling logistic regression on (raw_prob, is_tornado) pairs.

        Saves coefficients to `<model_path>_platt.json` and updates self._platt_a/b
        so the next predict() call uses the freshly-trained calibrator.

        Args:
            raw_probs: Raw sigmoid outputs from the model (before any overrides).
            labels: Ground-truth binary labels (1 = tornado confirmed, 0 = false alarm).

        Returns:
            True on success, False on failure.
        """
        try:
            from sklearn.linear_model import LogisticRegression
            gate = _platt_cohort_quality_gate(raw_probs, labels)
            if not gate.get("ok"):
                logger.warning(
                    "Platt calibrator skipped: cohort failed quality gate "
                    "(reason=%s n=%s pos=%s neg=%s auc=%s sep=%s range=[%s,%s])",
                    gate.get("reason"),
                    gate.get("n"),
                    gate.get("n_pos"),
                    gate.get("n_neg"),
                    gate.get("auc"),
                    gate.get("separation"),
                    gate.get("prob_min"),
                    gate.get("prob_max"),
                )
                self._record_platt_attempt({**gate, "accepted": False})
                return False
            # S0-1: raised from 10 to 200. The a=0.113 collapse came from a 500-sample
            # fit; even 200 is barely enough, but 10 is how we got here.
            if len(raw_probs) < _PLATT_MIN_TRAIN_SAMPLES:
                logger.warning(
                    "Platt calibration skipped: only %d samples (need ≥%d)",
                    len(raw_probs), _PLATT_MIN_TRAIN_SAMPLES,
                )
                return False

            raw_arr = np.array(raw_probs, dtype=np.float64)
            y_arr = np.array(labels, dtype=np.int32)

            # Logit transform of raw probabilities as the single feature
            raw_clipped = np.clip(raw_arr, 1e-6, 1 - 1e-6)
            X = np.log(raw_clipped / (1.0 - raw_clipped)).reshape(-1, 1)

            lr = LogisticRegression(C=1e10, solver='lbfgs', max_iter=1000)
            lr.fit(X, y_arr)

            a = float(lr.coef_[0][0])
            b = float(lr.intercept_[0])

            # S0-1: reject pathological fits before persisting or activating them.
            if not _is_valid_platt(a, b):
                logger.warning(
                    "Platt calibration REJECTED: a=%.4f outside [%.2f, %.2f] "
                    "(n=%d). Raw sigmoid stays in effect.",
                    a, _PLATT_A_MIN, _PLATT_A_MAX, len(raw_probs),
                )
                self._record_platt_attempt({
                    **gate,
                    "a": a,
                    "b": b,
                    "accepted": False,
                    "reason": "coefficient_out_of_range",
                })
                return False

            platt_path = f"{self.model_path}_platt.json"
            with open(platt_path, 'w') as f:
                json.dump({'a': a, 'b': b, 'n_samples': len(raw_probs)}, f)

            self._platt_a = a
            self._platt_b = b
            self._record_platt_attempt({
                **gate,
                "a": a,
                "b": b,
                "accepted": True,
            })
            logger.info("Platt calibrator trained: a=%.4f b=%.4f (n=%d)", a, b, len(raw_probs))
            return True
        except Exception as e:
            logger.error("train_platt_calibrator failed: %s", e)
            return False

    def train_temperature_scaler(self, raw_probs: List[float], labels: List[int]) -> bool:
        """Fit temperature scaling: find scalar T minimising NLL on (prob, label) pairs.

        Temperature scaling (Guo et al. 2017) is a post-hoc calibration method that
        divides logits by a single scalar T before the sigmoid:
            p_cal = σ(logit / T)
        T > 1 softens (lowers confidence); T < 1 sharpens.

        Advantages over Platt scaling:
        - One parameter vs two → more robust on small cohorts (< 500 samples)
        - Preserves accuracy (monotonic transformation, same argmax)
        - Optimises directly on the quantity we care about (NLL on held-out data)

        Saves T to <model_path>_temp_scaling.json and activates immediately.
        Returns True on success, False on failure (caller falls back to raw sigmoid).
        """
        try:
            from scipy.optimize import minimize_scalar
            probs_arr = np.asarray(raw_probs, dtype=np.float64)
            y_arr     = np.asarray(labels,    dtype=np.int32)

            if probs_arr.size < 50:
                logger.warning("Temperature scaling skipped: only %d samples (need ≥50)", probs_arr.size)
                return False
            n_pos = int((y_arr == 1).sum())
            if n_pos < 5:
                logger.warning("Temperature scaling skipped: only %d positives (need ≥5)", n_pos)
                return False

            probs_clipped = np.clip(probs_arr, 1e-7, 1 - 1e-7)
            logits = np.log(probs_clipped / (1.0 - probs_clipped))

            def nll(T: float) -> float:
                if T <= 0.0:
                    return 1e9
                p_cal = 1.0 / (1.0 + np.exp(-logits / T))
                p_cal = np.clip(p_cal, 1e-7, 1 - 1e-7)
                return -float(np.mean(y_arr * np.log(p_cal) + (1.0 - y_arr) * np.log(1.0 - p_cal)))

            result = minimize_scalar(nll, bounds=(0.1, 10.0), method='bounded')
            T = float(result.x)

            if not (0.1 <= T <= 10.0):
                logger.warning("Temperature scaling T=%.4f out of range — rejected", T)
                return False

            temp_path = f"{self.model_path}_temp_scaling.json"
            with open(temp_path, 'w') as f:
                json.dump({'T': T, 'n_samples': len(raw_probs), 'n_positives': n_pos}, f)

            self._temp_T = T
            logger.info("Temperature scaling fitted: T=%.4f (n=%d pos=%d)", T, len(raw_probs), n_pos)
            return True

        except ImportError:
            logger.warning("scipy not available — temperature scaling skipped; install scipy")
            return False
        except Exception as e:
            logger.error("train_temperature_scaler failed: %s", e)
            return False

    # ------------------------------------------------------------------ #
    #  Feature 10 – Gradient-based feature attribution                     #
    # ------------------------------------------------------------------ #

    # Human-readable names matching the 12-feature vector in preprocess_weather_data
    _WEATHER_FEATURE_NAMES: List[str] = [
        'CAPE', 'SRH', 'Wind Shear', 'Storm Motion',
        '_Temperature', 'Dewpoint', 'Humidity', 'Pressure',
        'Precip Water', 'Lapse Rate', 'STP', 'SCP',
    ]

    def compute_feature_attribution(
        self,
        radar_data: Optional[np.ndarray] = None,
        weather_data: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """Compute gradient × input attribution for each weather feature.

        Uses GradientTape to differentiate the tornado probability output
        w.r.t. the weather input tensor.  Importance = |grad × input|,
        normalised to percentages so all contributions sum to 100 %.

        Returns a list of dicts sorted by contribution (descending):
            name         – feature label
            contribution – percentage of total absolute attribution (0-100)
            direction    – 'up' (positive effect) or 'down' (suppressing)
            value        – the raw unscaled feature value for display
        """
        if self.model is None:
            return []
        try:
            radar_in = tf.constant(
                self.preprocess_radar_image(radar_data)
                if radar_data is not None
                else np.zeros((1, *self.radar_image_size, 3), dtype=np.float32),
                dtype=tf.float32,
            )
            raw_weather = (
                self.preprocess_weather_data(weather_data)
                if weather_data is not None
                else np.zeros((1, 12), dtype=np.float32)
            )
            weather_var = tf.Variable(raw_weather, dtype=tf.float32)

            with self._model_lock:
                with tf.GradientTape() as tape:
                    tape.watch(weather_var)
                    out = self.model([radar_in, weather_var], training=False)
                    prob = out[0][0][0]
                grads = tape.gradient(prob, weather_var)
            if grads is None:
                return []

            # Gradient × input (Grad-CAM-style for tabular data)
            importance = grads.numpy()[0] * weather_var.numpy()[0]
            total_abs = float(np.sum(np.abs(importance)))
            if total_abs == 0:
                return []

            # Unscaled raw values for display (before StandardScaler)
            raw_vals: Dict[str, float] = {}
            if weather_data:
                for k, v in weather_data.items():
                    if isinstance(v, (int, float)):
                        raw_vals[k] = round(float(v), 2)

            display_vals = [
                raw_vals.get('cape', 0), raw_vals.get('helicity', 0),
                raw_vals.get('wind_shear', 0), raw_vals.get('storm_motion', 0),
                raw_vals.get('temperature', 0), raw_vals.get('dewpoint', 0),
                raw_vals.get('humidity', 0), raw_vals.get('pressure', 0),
                raw_vals.get('precipitable_water', 0), raw_vals.get('lapse_rate', 0),
                raw_vals.get('significant_tornado', 0), raw_vals.get('supercell_composite', 0),
            ]

            attributions = []
            for i, (name, imp) in enumerate(zip(self._WEATHER_FEATURE_NAMES, importance)):
                if name.startswith('_'):  # skip neutralized features (e.g. _Temperature)
                    continue
                attributions.append({
                    'name': name,
                    'contribution': round(float(abs(imp)) / total_abs * 100, 1),
                    'direction': 'up' if float(imp) >= 0 else 'down',
                    'value': display_vals[i],
                })

            attributions.sort(key=lambda x: x['contribution'], reverse=True)
            return attributions

        except Exception as e:
            logger.warning(f"Feature attribution failed: {e}")
            return []

    def train(self, training_data: Dict[str, Any], validation_split: float = 0.2,
              epochs: int = 50, batch_size: int = 32,
              sample_weight: list = None) -> Dict[str, Any]:
        """Train the tornado prediction model.
        
        Args:
            training_data: Dictionary with training data arrays
            validation_split: Fraction of data to use for validation
            epochs: Number of epochs to train
            batch_size: Batch size for training
            
        Returns:
            Dictionary with training results
        """
        try:
            # Check if this is validation-based training (may not have radar data)
            is_validation_based = training_data.get('validation_based', False)
            
            # Get the data
            if is_validation_based and 'radar_images' not in training_data:
                # For validation-based training without radar data, we only train the weather model
                logger.info("Starting validation-based training (weather model only)")
                weather_metrics = training_data.get('weather_metrics', [])
                labels = training_data.get('labels', [])
                
                # Validate that we have data
                if not weather_metrics or not labels or len(weather_metrics) != len(labels):
                    return {
                        'status': 'error',
                        'message': 'Invalid validation-based training data format'
                    }
                
                # Extract labels
                tornado_labels = np.array([label.get('tornado', 0) for label in labels], dtype=np.float32)
                severity_values = np.array([label.get('severity', 0) for label in labels], dtype=np.int32)
                
                # One-hot encode severity (0=low, 1=moderate, 2=high, 3=extreme)
                severity_one_hot = np.zeros((len(severity_values), 4), dtype=np.float32)
                for i, severity in enumerate(severity_values):
                    severity_one_hot[i, severity] = 1.0
                
                # Convert weather metrics to numpy array — must match the 12-feature
                # order used in the full training path (lines ~1187-1200).
                weather_array = []
                for metrics in weather_metrics:
                    values = [
                        metrics.get('cape', 0),
                        metrics.get('helicity', 0),
                        metrics.get('wind_shear', 0),
                        metrics.get('storm_motion', 25),
                        # accept both key spellings from app.py retrain helper
                        metrics.get('temperature', metrics.get('temp', 70)),
                        metrics.get('dewpoint', 60),
                        metrics.get('humidity', 50),
                        metrics.get('pressure', 1010),
                        metrics.get('precipitable_water', metrics.get('precip_water', 25)),
                        metrics.get('lapse_rate', 6.5),
                        metrics.get('significant_tornado', 0) or 0,   # STP
                        metrics.get('supercell_composite', 0) or 0,   # SCP
                    ]
                    weather_array.append(values)
                
                weather_array = np.array(weather_array, dtype=np.float32)
                
                # Scale the weather data
                if not hasattr(self, 'weather_scaler') or not isinstance(self.weather_scaler, StandardScaler):
                    self.weather_scaler = StandardScaler()
                    weather_array_scaled = self.weather_scaler.fit_transform(weather_array)
                elif not hasattr(self.weather_scaler, 'mean_'):
                    # Scaler exists but was never fitted (e.g. fresh container init)
                    weather_array_scaled = self.weather_scaler.fit_transform(weather_array)
                else:
                    # Use existing scaler for consistent scaling
                    weather_array_scaled = self.weather_scaler.transform(weather_array)

                # Create indices for train/validation split
                indices = np.arange(len(weather_metrics))
                np.random.shuffle(indices)
                
                split_idx = int(len(indices) * (1 - validation_split))
                train_idx, val_idx = indices[:split_idx], indices[split_idx:]
                
                # Training data
                train_weather = weather_array_scaled[train_idx]
                train_tornado = tornado_labels[train_idx]
                train_severity = severity_one_hot[train_idx]
                
                # Validation data
                val_weather = weather_array_scaled[val_idx]
                val_tornado = tornado_labels[val_idx]
                val_severity = severity_one_hot[val_idx]
                
                # If we already have a trained weather model, use that as starting point
                if not self.weather_model:
                    self._build_model()
                
                # Setup callbacks for weather model only
                callbacks = [
                    EarlyStopping(
                        monitor='val_loss',
                        patience=8,
                        restore_best_weights=True
                    )
                ]
                
                # Compute balanced class weights for the validation-based path.
                # With ~93% FP / 7% TP in production data, without weighting the model
                # learns to predict "no tornado" for almost everything.
                # Also multiply by any lead-time weights passed from app.py (1.0–2.0x).
                n_pos_v = int(train_tornado.sum())
                n_neg_v = len(train_tornado) - n_pos_v
                if n_pos_v > 0 and n_neg_v > 0:
                    # Use sqrt ratio weighting: gentler than balanced (n/2n_pos),
                    # avoids over-predicting positives with focal loss. Cap at 5.0.
                    _MAX_POS_W = float(os.getenv("RETRAIN_MAX_POS_WEIGHT", "5.0"))
                    w_pos_v = min(np.sqrt(float(n_neg_v) / float(n_pos_v)), _MAX_POS_W)
                    w_neg_v = 1.0
                    base_sw = np.where(train_tornado == 1, w_pos_v, w_neg_v).astype(np.float32)
                    logger.info(
                        "Validation-path sample weights — tornado: %.2fx, non-tornado: %.2fx",
                        w_pos_v, w_neg_v,
                    )
                    if sample_weight is not None:
                        sw_arr = np.array(sample_weight, dtype=np.float32)
                        if len(sw_arr) == len(tornado_labels):
                            base_sw = base_sw * sw_arr[train_idx]
                else:
                    base_sw = None

                # Train only the weather component of the model
                logger.info(f"Training weather model with {len(train_idx)} samples, validating with {len(val_idx)} samples")

                # Create inputs and outputs for the weather model.
                # Use a timestamp suffix to avoid Keras duplicate-layer-name errors
                # when train() is called more than once in the same session.
                import time as _time
                _sfx = str(int(_time.time()))[-6:]
                weather_input = layers.Input(shape=(train_weather.shape[1],), name=f'weather_input_{_sfx}')
                weather_dense = layers.Dense(64, activation='relu', name=f'w_dense64_{_sfx}')(weather_input)
                weather_dense = layers.Dropout(0.3, name=f'w_drop_{_sfx}')(weather_dense)
                weather_dense = layers.Dense(32, activation='relu', name=f'w_dense32_{_sfx}')(weather_dense)

                tornado_prob = layers.Dense(1, activation='sigmoid', name='tornado_probability')(weather_dense)
                severity_output = layers.Dense(4, activation='softmax', name='severity')(weather_dense)

                weather_model = Model(inputs=weather_input, outputs=[tornado_prob, severity_output])
                
                # Compile the weather model with focal loss + AUC-PR primary metric
                weather_model.compile(
                    optimizer='adam',
                    loss={
                        'tornado_probability': tf.keras.losses.BinaryFocalCrossentropy(
                            gamma=FOCAL_LOSS_GAMMA, from_logits=False
                        ),
                        'severity': 'categorical_crossentropy'
                    },
                    metrics={
                        'tornado_probability': _tornado_metrics(),
                        'severity': ['accuracy']
                    }
                )
                
                # Train the weather model
                history = weather_model.fit(
                    train_weather,
                    # Keras 3 needs (n, 1) labels to match the sigmoid output.
                    [train_tornado[:, None], train_severity],
                    validation_data=(val_weather, [val_tornado[:, None], val_severity]),
                    epochs=epochs,
                    batch_size=batch_size,
                    callbacks=callbacks,
                    sample_weight=base_sw,
                )
                
                # Save the new weather model
                self.weather_model = weather_model
                
                # Update the combined model to use the new weather model
                if self.radar_model:
                    # Rebuild combined model with updated weather model
                    radar_features = self.radar_model.output
                    weather_features = self.weather_model.layers[-3].output  # Get the features before final outputs
                    
                    # Combine the features — unique names to avoid Keras name collisions
                    combined = layers.Concatenate(name=f'combined_concat_{_sfx}')([radar_features, weather_features])
                    combined = layers.Dense(64, activation='relu', name=f'combined_dense64_{_sfx}')(combined)
                    combined = layers.Dropout(0.3, name=f'combined_drop_{_sfx}')(combined)
                    combined = layers.Dense(32, activation='relu', name=f'combined_dense32_{_sfx}')(combined)

                    # Final outputs
                    tornado_output = layers.Dense(1, activation='sigmoid', name='tornado_probability')(combined)
                    severity_output = layers.Dense(4, activation='softmax', name='severity')(combined)
                    
                    # Create combined model
                    self.combined_model = Model(
                        inputs=[self.radar_model.input, self.weather_model.input],
                        outputs=[tornado_output, severity_output]
                    )
                    
                    # Compile the combined model with focal loss + AUC-PR primary metric
                    self.combined_model.compile(
                        optimizer='adam',
                        loss={
                            'tornado_probability': tf.keras.losses.BinaryFocalCrossentropy(
                                gamma=FOCAL_LOSS_GAMMA, from_logits=False
                            ),
                            'severity': 'categorical_crossentropy'
                        },
                        metrics={
                            'tornado_probability': _tornado_metrics(),
                            'severity': ['accuracy']
                        }
                    )
                else:
                    # Just use the weather model as the combined model if no radar model
                    self.combined_model = self.weather_model

                sanity_weather = val_weather if len(val_weather) else train_weather
                if len(sanity_weather):
                    sanity_weather = sanity_weather[:32]
                    # For weather-branch retraining, validate the weather model alone
                    # using real weather inputs rather than zero-padded radar. Zero radar
                    # drives ReLU activations near-zero in the combined model, causing a
                    # false-negative sanity failure even when the weather branch is healthy.
                    ok, message = self._post_train_sanity_check_weather(
                        weather_model, sanity_weather
                    )
                    if not ok:
                        logger.error("Post-train sanity guard blocked save: %s", message)
                        return {'status': 'error', 'message': message}
                
                # Save the model
                self._save_model()
                self._model_is_trained = True
                val_auc_pr = history.history.get('val_tornado_probability_auc_pr')
                val_acc    = history.history.get('val_tornado_probability_accuracy')
                self._write_meta(
                    validation_accuracy=round((val_auc_pr[-1] if val_auc_pr else (val_acc[-1] if val_acc else 0)) * 100, 2),
                    samples_used=len(weather_metrics),
                    epochs_completed=len(history.history['loss']),
                    trigger='validation_based'
                )
                # Return training metrics
                _h = history.history
                return {
                    'status': 'success',
                    'message': 'Weather model trained successfully using validation data',
                    'metrics': {
                        'auc_pr':                _h.get('tornado_probability_auc_pr',     [None])[-1],
                        'val_auc_pr':            _h.get('val_tornado_probability_auc_pr', [None])[-1],
                        'accuracy':              _h.get('tornado_probability_accuracy',     [None])[-1],
                        'val_accuracy':          _h.get('val_tornado_probability_accuracy', [None])[-1],
                        'severity_accuracy':     _h.get('severity_accuracy',               [None])[-1],
                        'val_severity_accuracy': _h.get('val_severity_accuracy',           [None])[-1],
                    },
                    'epochs_completed': len(history.history['loss'])
                }
            
            # Standard training with both radar and weather data
            radar_images = training_data.get('radar_images', [])
            weather_metrics = training_data.get('weather_metrics', [])
            labels = training_data.get('labels', [])
            
            # Validate that we have data
            if not radar_images or not weather_metrics or not labels:
                return {
                    'status': 'error',
                    'message': 'Missing required training data'
                }
                
            if len(radar_images) != len(weather_metrics) or len(radar_images) != len(labels):
                return {
                    'status': 'error',
                    'message': 'Mismatch in training data sizes'
                }
            
            # Extract labels
            tornado_labels = np.array([label.get('tornado', 0) for label in labels], dtype=np.float32)
            severity_values = np.array([label.get('severity', 0) for label in labels], dtype=np.int32)
            
            # One-hot encode severity (0=low, 1=moderate, 2=high, 3=extreme)
            severity_one_hot = np.zeros((len(severity_values), 4), dtype=np.float32)
            for i, severity in enumerate(severity_values):
                severity_one_hot[i, severity] = 1.0
            
            # Convert radar images to numpy array
            radar_array = np.array(radar_images, dtype=np.float32)
            
            # Normalize radar images if needed
            if radar_array.max() > 1.0:
                radar_array = radar_array / 255.0
            
            # Convert weather metrics to numpy array — must match the 12-feature
            # order used in preprocess_weather_data() and the saved scaler.
            weather_array = []
            for metrics in weather_metrics:
                values = [
                    metrics.get('cape', 0),
                    metrics.get('helicity', 0),
                    metrics.get('wind_shear', 0),
                    metrics.get('storm_motion', 25),
                    metrics.get('temperature', 70),
                    metrics.get('dewpoint', 60),
                    metrics.get('humidity', 50),
                    metrics.get('pressure', 1010),
                    metrics.get('precipitable_water', 25),
                    metrics.get('lapse_rate', 6.5),
                    metrics.get('significant_tornado', 0) or 0,   # STP
                    metrics.get('supercell_composite', 0) or 0,   # SCP
                ]
                weather_array.append(values)
            
            weather_array = np.array(weather_array, dtype=np.float32)
            
            # Scale the weather data
            if not hasattr(self, 'weather_scaler') or not isinstance(self.weather_scaler, StandardScaler):
                self.weather_scaler = StandardScaler()
                weather_array_scaled = self.weather_scaler.fit_transform(weather_array)
            elif not hasattr(self.weather_scaler, 'mean_'):
                # Scaler exists but was never fitted (e.g. new instance)
                weather_array_scaled = self.weather_scaler.fit_transform(weather_array)
            else:
                # Use existing scaler for consistent scaling
                weather_array_scaled = self.weather_scaler.transform(weather_array)
            
            # Create indices for train/validation split
            indices = np.arange(len(radar_images))
            np.random.shuffle(indices)
            
            split_idx = int(len(indices) * (1 - validation_split))
            train_idx, val_idx = indices[:split_idx], indices[split_idx:]
            
            # Build the model if it doesn't exist
            if not self.combined_model:
                self._build_model()
            
            # Get training and validation data
            train_radar = radar_array[train_idx]
            train_weather = weather_array_scaled[train_idx]
            train_tornado = tornado_labels[train_idx]
            train_severity = severity_one_hot[train_idx]
            
            # Validation data
            val_radar = radar_array[val_idx]
            val_weather = weather_array_scaled[val_idx]
            val_tornado = tornado_labels[val_idx]
            val_severity = severity_one_hot[val_idx]
            
            # Setup callbacks — monitor AUC-PR (not accuracy) as the primary quality gate.
            # AUC-PR cannot be gamed by predicting all negatives; it forces the model
            # to improve precision and recall simultaneously on the positive class.
            callbacks = [
                ModelCheckpoint(
                    filepath=f"{self.model_path}_best.h5",
                    monitor='val_tornado_probability_auc_pr',
                    save_best_only=True,
                    mode='max'
                ),
                EarlyStopping(
                    monitor='val_tornado_probability_auc_pr',
                    patience=10,
                    restore_best_weights=True,
                    mode='max'
                )
            ]
            
            # Per-sample weights to handle tornado/non-tornado imbalance (typically 1:8 in TorNet).
            # class_weight is not supported for multi-output models, so use sample_weight instead.
            n_pos = int(train_tornado.sum())
            n_neg = len(train_tornado) - n_pos
            if n_pos > 0 and n_neg > 0:
                w_pos = len(train_tornado) / (2.0 * n_pos)
                w_neg = len(train_tornado) / (2.0 * n_neg)
                sample_weight = np.where(train_tornado == 1, w_pos, w_neg).astype(np.float32)
                logger.info(f"Sample weights — tornado: {w_pos:.2f}x, non-tornado: {w_neg:.2f}x")
            else:
                sample_weight = None

            # Train the model
            logger.info(f"Training model with {len(train_idx)} samples, validating with {len(val_idx)} samples")
            history = self.model.fit(
                [train_radar, train_weather],
                # Keras 3 needs (n, 1) labels to match the sigmoid output.
                [train_tornado[:, None], train_severity],
                validation_data=([val_radar, val_weather], [val_tornado[:, None], val_severity]),
                epochs=epochs,
                batch_size=batch_size,
                callbacks=callbacks,
                sample_weight=sample_weight,
            )

            sanity_radar = val_radar if len(val_radar) else train_radar
            sanity_weather = val_weather if len(val_weather) else train_weather
            if len(sanity_radar) and len(sanity_weather):
                ok, message = self._post_train_sanity_check(
                    [sanity_radar[:32], sanity_weather[:32]]
                )
                if not ok:
                    logger.error("Post-train sanity guard blocked save: %s", message)
                    return {'status': 'error', 'message': message}
            
            # Save the trained model
            self._save_model()
            self._model_is_trained = True
            # Primary metric is AUC-PR; scale to 0–100 for backward-compatible meta field.
            val_auc_pr = history.history.get('val_tornado_probability_auc_pr')
            val_acc    = history.history.get('val_tornado_probability_accuracy')
            self._write_meta(
                validation_accuracy=round((val_auc_pr[-1] if val_auc_pr else (val_acc[-1] if val_acc else 0)) * 100, 2),
                samples_used=len(weather_metrics),
                epochs_completed=len(history.history['loss']),
                trigger='full'
            )
            # Return training metrics
            return {
                'status': 'success',
                'message': 'Model trained successfully',
                'metrics': {
                    'auc_pr':     (val_auc_pr[-1]  if val_auc_pr  else None),
                    'val_auc_pr': (val_auc_pr[-1]  if val_auc_pr  else None),
                    'accuracy':   (val_acc[-1]     if val_acc     else None),
                    'val_accuracy': (val_acc[-1]   if val_acc     else None),
                    'severity_accuracy':     history.history.get('severity_accuracy',     [None])[-1],
                    'val_severity_accuracy': history.history.get('val_severity_accuracy', [None])[-1],
                },
                'epochs_completed': len(history.history['loss'])
            }
            
        except Exception as e:
            logger.error(f"Error training model: {e}")
            return {
                'status': 'error',
                'message': f'Error training model: {str(e)}'
            }

    def _post_train_sanity_check_weather(self, weather_model, sanity_weather,
                                          min_positive_rate=0.02,
                                          max_positive_rate=0.80) -> Tuple[bool, str]:
        """Sanity-check the weather branch alone — avoids zero-radar false failures."""
        try:
            raw = weather_model.predict(sanity_weather, verbose=0)
            prob_output = raw[0] if isinstance(raw, (list, tuple)) else raw
            probs = np.asarray(prob_output, dtype=np.float64).reshape(-1)
            if probs.size == 0:
                return False, "post-train sanity failed: weather model output is empty"
            if not np.isfinite(probs).all():
                return False, "post-train sanity failed: non-finite weather model output"
            positive_rate = float(np.mean(probs >= 0.5))
            if positive_rate < min_positive_rate or positive_rate > max_positive_rate:
                return (
                    False,
                    f"post-train sanity failed: weather model predicted positive rate "
                    f"{positive_rate:.1%} outside [{min_positive_rate:.0%}, {max_positive_rate:.0%}]",
                )
            logger.info(
                "Post-train sanity passed (weather branch): n=%d range=[%.4f, %.4f] "
                "positive_rate=%.1f%%",
                probs.size, float(np.min(probs)), float(np.max(probs)), positive_rate * 100.0,
            )
            return True, "post-train sanity passed"
        except Exception as e:
            return False, f"post-train sanity failed: {e}"

    def _post_train_sanity_check(self, model_inputs, min_positive_rate=0.02,
                                 max_positive_rate=0.80) -> Tuple[bool, str]:
        """Refuse to persist checkpoints with non-probability head output."""
        if self.combined_model is None:
            return False, "post-train sanity failed: combined model is missing"
        try:
            raw = self.combined_model.predict(model_inputs, verbose=0)
            prob_output = raw[0] if isinstance(raw, (list, tuple)) else raw
            probs = np.asarray(prob_output, dtype=np.float64).reshape(-1)
            if probs.size == 0:
                return False, "post-train sanity failed: probability output is empty"
            if not np.isfinite(probs).all():
                return False, "post-train sanity failed: non-finite probability output"
            p_min = float(np.min(probs))
            p_max = float(np.max(probs))
            if p_min < 0.0 or p_max > 1.0:
                return (
                    False,
                    "post-train sanity failed: probability output outside [0, 1] "
                    f"(range=[{p_min:.4g}, {p_max:.4g}])",
                )
            positive_rate = float(np.mean(probs >= 0.5))
            if positive_rate < min_positive_rate or positive_rate > max_positive_rate:
                return (
                    False,
                    "post-train sanity failed: predicted positive rate "
                    f"{positive_rate:.1%} outside "
                    f"[{min_positive_rate:.0%}, {max_positive_rate:.0%}]",
                )
            logger.info(
                "Post-train sanity passed: n=%d range=[%.4f, %.4f] positive_rate=%.1f%%",
                probs.size, p_min, p_max, positive_rate * 100.0,
            )
            return True, "post-train sanity passed"
        except Exception as e:
            return False, f"post-train sanity failed: {e}"

    def _save_model(self):
        """Save the model to disk."""
        try:
            # Save the combined model
            self.combined_model.save(f"{self.model_path}_combined.h5")
            
            # Save component models
            if self.radar_model:
                self.radar_model.save(f"{self.model_path}_radar.h5")
            if self.weather_model:
                self.weather_model.save(f"{self.model_path}_weather.h5")
            
            # Save the scaler parameters
            if hasattr(self.weather_scaler, 'mean_'):
                scaler_data = {
                    'mean': self.weather_scaler.mean_.tolist(),
                    'scale': self.weather_scaler.scale_.tolist(),
                    'var': self.weather_scaler.var_.tolist(),
                    'n_features_in': self.weather_scaler.n_features_in_
                }
                with open(f"{self.model_path}_scaler.json", 'w') as f:
                    json.dump(scaler_data, f)
            
            logger.info(f"Model saved to {self.model_path}")
            return True
        except Exception as e:
            logger.error(f"Error saving model: {e}")
            return False

    def _write_meta(self, validation_accuracy=None, samples_used=None, epochs_completed=None, trigger='manual', retrain_recommended=False):
        """Write tornado_ai_meta.json with version and last-trained info."""
        try:
            meta_path = os.path.join(os.path.dirname(self.model_path), 'tornado_ai_meta.json')
            base_dir = os.path.dirname(meta_path)
            if base_dir:
                os.makedirs(base_dir, exist_ok=True)
            version = getattr(self, '_meta_version', 1)
            meta = {
                'version': version,
                'last_trained_utc': datetime.utcnow().isoformat() + 'Z',
                'validation_accuracy': validation_accuracy,
                'samples_used': samples_used,
                'epochs_completed': epochs_completed,
                'trigger': trigger,
                'radar_source': 'nexrad_l3_srv',
                # 2026-06-27 fix: was hardcoded True, so every trained model flagged itself
                # as needing retrain → permanently forced raw_probability_reliable=False
                # downstream (app.py). A freshly written model does not need immediate retrain.
                'retrain_recommended': bool(retrain_recommended),
            }
            with open(meta_path, 'w') as f:
                json.dump(meta, f, indent=2)
            logger.info(f"Model meta written to {meta_path}")
        except Exception as e:
            logger.warning(f"Could not write model meta: {e}")

    def download_radar_image(self, lat: float, lon: float, zoom: int = 8,
                             reflectivity_only: bool = False) -> np.ndarray:
        """Fetch real NEXRAD L3 reflectivity + radial velocity; return (224, 224, 3) array.

        Velocity is BASE radial velocity (N0G preferred — matches the raw L2
        VEL the radar branch trained on; storm-relative N0S is last-resort).

        Channel layout:
          Ch0 = reflectivity normalised  (dBZ −20..80 → 0..1)
          Ch1 = velocity inbound         (0..+30 m/s → 0..1)
          Ch2 = velocity outbound        (0..−30 m/s → 0..1)

        Falls back to zeros on fetch/parse failure (same behaviour as before for missing radar).

        reflectivity_only leaves both velocity channels at zero and skips their
        download. It is for finding storm cells, never for model input, so the
        result is not cached.
        """
        try:
            from datetime import datetime, timezone
            from utils.nexrad_fetcher import (
                get_nearest_nexrad_sites,
                fetch_nexrad_l3_bytes,
                nexrad_l3_to_array,
                model_velocity_products,
            )

            cache_key = (round(lat, 2), round(lon, 2))
            cached = self._radar_cache.get(cache_key)
            if cached:
                cached_time, cached_image = cached
                if (datetime.utcnow() - cached_time).total_seconds() < self._radar_cache_ttl_seconds:
                    return cached_image

            now = datetime.now(timezone.utc)
            sites = get_nearest_nexrad_sites(lat, lon, 3)
            size = self.radar_image_size[0]  # 224

            # Fetch reflectivity and SRV in parallel — cuts ~15 s sequential
            # S3 I/O to ~8 s (limited by the slower of the two products).
            from concurrent.futures import ThreadPoolExecutor as _NexPool

            def _fetch_ref():
                b, _ = fetch_nexrad_l3_bytes(sites, 'N0B', now)
                if b is None:
                    b, _ = fetch_nexrad_l3_bytes(sites, 'N0Q', now)
                return b

            def _fetch_srv():
                # 2026-08-15: BASE velocity first (N0G) — the radar branch was
                # trained on raw Level 2 VEL; storm-relative N0S shifts the
                # field by storm motion and posterizes it to 16 data levels.
                # Order + rollback switch live in model_velocity_products().
                for _prod in model_velocity_products():
                    b, _ = fetch_nexrad_l3_bytes(sites, _prod, now)
                    if b is not None:
                        return b, _prod
                return None, None

            _np = _NexPool(max_workers=2)
            _rf = _np.submit(_fetch_ref)
            _sf = None if reflectivity_only else _np.submit(_fetch_srv)
            try:
                ref_bytes = _rf.result(timeout=30)
            except Exception:
                ref_bytes = None
            try:
                srv_bytes, srv_product = _sf.result(timeout=30) if _sf else (None, None)
            except Exception:
                srv_bytes, srv_product = None, None
            _np.shutdown(wait=False)  # don't block if S3 fetch is still hanging

            ref_arr = nexrad_l3_to_array(ref_bytes, lat, lon, size) if ref_bytes else None
            srv_arr = nexrad_l3_to_array(srv_bytes, lat, lon, size) if srv_bytes else None

            zeros = np.zeros((size, size), dtype=np.float32)
            if ref_arr is None:
                ref_arr = zeros
            if srv_arr is None:
                srv_arr = zeros

            # Normalise reflectivity: dBZ −20..80 → 0..1
            ref_norm = np.clip((ref_arr + 20.0) / 100.0, 0.0, 1.0).astype(np.float32)
            # Split velocity into positive (inbound) and negative (outbound) channels
            srv_pos = np.clip(srv_arr / 30.0, 0.0, 1.0).astype(np.float32)
            srv_neg = np.clip(-srv_arr / 30.0, 0.0, 1.0).astype(np.float32)

            img_array = np.stack([ref_norm, srv_pos, srv_neg], axis=-1)  # (224, 224, 3)
            if reflectivity_only:
                return img_array
            self._radar_cache[cache_key] = (datetime.utcnow(), img_array)
            # 588 KB per entry, keyed on a 0.01 deg grid — this had no eviction
            # path, so distinct scan locations accumulated for the process
            # lifetime (~1 GB across a CONUS season). Drop expired entries, then
            # cap oldest-first.
            if len(self._radar_cache) > self._radar_cache_max:
                _now = datetime.utcnow()
                for _k in [k for k, (t, _) in list(self._radar_cache.items())
                           if (_now - t).total_seconds() > self._radar_cache_ttl_seconds]:
                    self._radar_cache.pop(_k, None)
                if len(self._radar_cache) > self._radar_cache_max:
                    for _k, _ in sorted(self._radar_cache.items(),
                                        key=lambda kv: kv[1][0])[:len(self._radar_cache) - self._radar_cache_max]:
                        self._radar_cache.pop(_k, None)
            logger.debug(
                "NEXRAD ML input built for %.4f, %.4f — ref_max=%.1f srv_range=[%.1f,%.1f] vel_product=%s",
                lat, lon,
                float(ref_arr.max()),
                float(srv_arr.min()), float(srv_arr.max()),
                srv_product or 'none',
            )
            return img_array

        except Exception as e:
            logger.error("download_radar_image failed: %s", e)
            return None

    def generate_training_data(self, nws_data_path: str, 
                              save_path: Optional[str] = None,
                              tornet_max_samples: Optional[int] = 5000,
                              tornet_years: Optional[List[int]] = None,
                              ) -> Dict[str, Any]:
        """Generate training data from TorNet or NWS historical data.
        
        If nws_data_path is a directory that looks like a TorNet dataset root
        (contains catalog.csv or train/ with .nc files), loads TorNet radar samples
        and returns radar_images, weather_metrics (dummy), and labels for training.
        Otherwise treats as NWS CSV path (not implemented).
        
        Args:
            nws_data_path: Path to TorNet root directory (or NWS data CSV)
            save_path: Optional path to save processed data (unused for TorNet)
            tornet_max_samples: Max TorNet samples to load (default 5000)
            tornet_years: Optional list of years to include (e.g. [2018, 2019, 2020])
            
        Returns:
            Dictionary with status, and on success: radar_images, weather_metrics, labels
        """
        try:
            if not os.path.exists(nws_data_path):
                return {'status': 'error', 'message': f'Data path not found: {nws_data_path}'}

            # TorNet: directory with catalog.csv or train/*.nc
            try:
                from utils.tornet_loader import is_tornet_root, build_tornet_training_data
            except ImportError:
                from tornet_loader import is_tornet_root, build_tornet_training_data

            if os.path.isdir(nws_data_path) and is_tornet_root(nws_data_path):
                out = build_tornet_training_data(
                    nws_data_path,
                    max_samples=tornet_max_samples,
                    years=tornet_years,
                    split='train',
                )
                if out.get('status') == 'success':
                    return out
                return out

            # NWS CSV path (legacy / not implemented)
            if os.path.isfile(nws_data_path) and nws_data_path.endswith('.csv'):
                try:
                    df = pd.read_csv(nws_data_path)
                    logger.info(f"Loaded {len(df)} rows from {nws_data_path}")
                except Exception as e:
                    return {'status': 'error', 'message': str(e)}
                return {
                    'status': 'not_implemented',
                    'message': 'Training data generation from NWS CSV is not yet implemented. Use a TorNet dataset directory (see docs) to train the radar model.',
                }

            return {
                'status': 'error',
                'message': 'Unrecognized data path. Use a TorNet root directory (with catalog.csv or train/*.nc) or an NWS CSV file.',
            }

        except Exception as e:
            logger.error(f"Error generating training data: {e}")
            return {
                'status': 'error',
                'message': f'Error generating training data: {str(e)}'
            } 
