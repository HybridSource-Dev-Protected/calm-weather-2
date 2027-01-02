# CALM Feature Roadmap: Model Updates & Better Predictions

Prioritized ideas for model updates and richer prediction elements, based on the current codebase.

---

## 1. Model updates & training

### 1.1 Manual “Check for retrain” / “Train now” (Model page)
- **Current:** Retraining runs only automatically after validation when accuracy drops or enough new validations exist. No UI to trigger or inspect.
- **Add:** On the **Model** page (`/model-stats`):
  - **“Check if retrain needed”** button → calls an API that runs `check_if_retraining_needed()` and returns a short message (e.g. “Retrain recommended: accuracy dropped 8%” or “No retrain needed”).
  - **“Start retrain (validation data)”** button → calls `POST /api/model/train` with a validation-based payload (or a dedicated `POST /api/model/retrain-from-validation`) so power users can trigger retraining when they want.
- **Optional:** Show “Last retrained: &lt;date&gt;” and “Current baseline accuracy: X%” from `tornado_ai.previous_accuracy` (or a small `/api/model/status` that returns that).

### 1.2 Model version / last-trained timestamp
- **Current:** Model is saved to `models/saved/tornado_ai_*.h5`; no version or date exposed.
- **Add:** When saving after train/retrain, write a small JSON (e.g. `tornado_ai_meta.json`) with `version`, `last_trained_utc`, `epochs`, `validation_accuracy`, `samples_used`. Expose via `/api/model/info` or `/api/model/status` and show on the Model page (e.g. “Model v2, last trained 2026-03-01, 78% validation accuracy”).

### 1.3 Scheduled retrain (optional)
- **Current:** Retrain only when validation runs and logic in `check_if_retraining_needed()` says so.
- **Add:** Optional background job (e.g. weekly) that:
  - Runs validation for the last 1–2 days.
  - Calls `check_if_retraining_needed()` and, if true, `retrain_model_with_validation_data()`.
- Keeps the same logic; just runs it on a schedule so the model can improve over time without manual steps.

---

## 2. Better prediction elements

### 2.1 Expose 0–1 km SRH and 0–6 km shear in API & UI
- **Current:** STP/SCP are computed from pressure-level data (MetPy) but only the composite values are returned; 0–1 km SRH and 0–6 km bulk shear are not exposed.
- **Add:**
  - In `_compute_sig_tornado_from_pl` / `_compute_supercell_composite_from_pl` (or a shared helper), return a small dict that includes 0–1 km SRH and 0–6 km shear (e.g. `srh_01_km`, `shear_06_km_knots`) in addition to STP/SCP.
  - In `convert_weather_conditions_to_severity` and `_get_indices_json`, pass these through and include them in the indices API response.
  - In the NEXRAD/sounding modal and any “indices” line, show them (e.g. “0–1 km SRH: 180 m²/s²; 0–6 km shear: 35 kt”). Helps users understand *why* STP/SCP are high.

### 2.2 Prediction “valid for” time window
- **Current:** Predictions are a snapshot (e.g. “High risk at 32.5, -97.2”); no explicit validity window.
- **Add:** When creating a prediction (e.g. in `log_prediction` or the payload returned to the frontend), add optional `valid_from_utc` and `valid_until_utc` (e.g. now and now+2h). Frontend can show “Valid until 4:00 PM CT” so users know how long the snapshot is intended to apply.

### 2.3 Confidence / uncertainty in the prediction list
- **Current:** Indices already have `confidence_rating` (high/medium/low) and `cape_source`; these are shown in the modal.
- **Add:** In the **map popup** and **Predictions card list**, show a short confidence line (e.g. “Confidence: High (profile-based)” or “Low (estimate)”) and optionally a small icon or badge so users can quickly see which predictions are better supported by data.

### 2.4 “Why this location?” short reason in list
- **Current:** List shows location, severity, formation chance; “reason” is sometimes in an expandable or backend text.
- **Add:** When rendering each prediction in the Predictions card, include a one-line “reason” (e.g. “Elevated STP + hook echo” or “High CAPE, 0–1 km SRH &gt; 150”) from the backend so users don’t have to open the modal to get a hint.

---

## 3. Other high-value items

### 3.1 Validation feedback from the map
- **Current:** Validation is done in batch (e.g. daily) against NWS reports; user validation feedback may exist in DB.
- **Add:** From the map or prediction list, “Was this correct?” (Yes/No) that writes to `user_validation_feedback` or extends validation so operators can correct false positives/negatives. That data can then feed into “model updates” (e.g. used in retrain logic or as a separate feedback metric).

### 3.2 Export predictions with indices
- **Current:** CSV/GeoJSON export exists for predictions.
- **Add:** Optional columns or properties: `confidence_rating`, `cape_source`, and (once added) `srh_01_km`, `shear_06_km`, `stp`, `scp` so analysts can filter and analyze by data quality and indices.

### 3.3 Model page: training history
- **Current:** No history of when the model was trained or how accuracy evolved.
- **Add:** Store a short “training run” log (date, accuracy, sample count, trigger: auto vs manual) in DB or a JSON file and show a small “Training history” table or timeline on the Model page.

---

## Suggested implementation order

1. **Quick wins (UI + small API):**  
   - Model page: “Check retrain” + “Retrain from validation” buttons and a small `/api/model/status` (or extend `/api/model/info`) with last-trained time and baseline accuracy.  
   - Model version / `tornado_ai_meta.json` + expose in API and Model page.

2. **Prediction quality (backend + UI):**  
   - Expose 0–1 km SRH and 0–6 km shear in indices API and in the NEXRAD/sounding modal.  
   - Add confidence (and optionally one-line reason) to the prediction list and map popup.

3. **Ongoing improvement:**  
   - Optional scheduled validation + retrain job.  
   - “Was this correct?” feedback from the map and (if desired) use in retrain or reporting.

If you tell me which area you want to tackle first (model updates vs prediction elements), I can outline concrete code changes and API shapes next.
