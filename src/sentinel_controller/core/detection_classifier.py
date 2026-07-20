"""
Detection classifier: treats bot detection as a supervised learning problem.

Trains a random forest on probe results to identify which fingerprint signals
correlate with blocks vs success, and detects drift when the site's logic changes.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.preprocessing import LabelEncoder

from src.sentinel_controller.config import settings
from src.shared.models import FingerprintProfile, ProbeResult

logger = logging.getLogger(__name__)

# Categorical features used as detection vectors
FEATURE_FIELDS = [
    "tls_stack",
    "http2_settings",
    "browser_engine",
    "browser_version",
    "canvas_mode",
    "webgl_renderer",
    "webgl_vendor",
    "behavioral_profile",
    "platform",
    "language",
    "timezone",
    "has_plugins",
    "has_webdriver",
    "cookie_enabled",
    "touch_support",
    "device_memory",
    "hardware_concurrency",
    "fonts_count",
    "consistency_score",
]


class DetectionClassifier:
    """
    Per-domain random forest that maps fingerprint features → success/block.

    Public API (used by scheduler + tests):
      - fit(results)
      - predict(profile) / predict_proba
      - detect_change(new_results)
      - is_trained
      - model.feature_importances_
      - feature_names
    """

    def __init__(self, site_domain: str, drift_threshold: Optional[float] = None):
        self.site_domain = site_domain
        self.drift_threshold = (
            drift_threshold if drift_threshold is not None else settings.CLASSIFIER_DRIFT_THRESHOLD
        )
        self.model: Optional[RandomForestClassifier] = None
        self.encoders: Dict[str, LabelEncoder] = {}
        self.feature_names: List[str] = list(FEATURE_FIELDS)
        self.is_trained: bool = False
        self._baseline_importance: Optional[np.ndarray] = None
        self._sample_count: int = 0

    def fit(self, results: List[ProbeResult]) -> "DetectionClassifier":
        if len(results) < 2:
            logger.warning(
                "Not enough samples to train classifier for %s (%d)",
                self.site_domain,
                len(results),
            )
            return self

        X, y = self._vectorize(results, fit_encoders=True)
        if X.shape[0] < 2 or len(set(y.tolist())) < 2:
            # Need both classes for a meaningful forest
            logger.warning(
                "Classifier for %s needs both success/fail classes; got labels=%s",
                self.site_domain,
                set(y.tolist()),
            )
            # Still fit a model if possible for API completeness
            if X.shape[0] < 2:
                return self

        self.model = RandomForestClassifier(
            n_estimators=100,
            max_depth=8,
            random_state=42,
            n_jobs=-1,
            class_weight="balanced_subsample",
        )
        self.model.fit(X, y)
        self.is_trained = True
        self._sample_count = len(results)

        if self._baseline_importance is None:
            self._baseline_importance = self.model.feature_importances_.copy()

        logger.info(
            "Trained classifier for %s on %d samples. Top features: %s",
            self.site_domain,
            len(results),
            self.top_features(5),
        )
        return self

    def predict(self, profile: FingerprintProfile, consistency_score: float = 1.0) -> int:
        if not self.is_trained or self.model is None:
            raise RuntimeError("Classifier is not trained")
        X = self._vectorize_profiles([profile], consistency_scores=[consistency_score])
        return int(self.model.predict(X)[0])

    def predict_proba(
        self, profile: FingerprintProfile, consistency_score: float = 1.0
    ) -> float:
        if not self.is_trained or self.model is None:
            raise RuntimeError("Classifier is not trained")
        X = self._vectorize_profiles([profile], consistency_scores=[consistency_score])
        proba = self.model.predict_proba(X)[0]
        # Probability of success (class 1)
        classes = list(self.model.classes_)
        if 1 in classes:
            return float(proba[classes.index(1)])
        return 0.0

    def detect_change(self, new_results: List[ProbeResult]) -> Dict[str, Any]:
        """
        Detect whether the site's detection logic has shifted.

        Strategy:
        1. Train a temporary model on the new window.
        2. Compare feature importances to baseline.
        3. Also check if baseline model accuracy collapsed on new data.
        """
        if not self.is_trained or self.model is None or self._baseline_importance is None:
            return {
                "detection_changed": False,
                "changed_features": [],
                "confidence": 0.0,
                "recommended_action": "insufficient_baseline",
            }

        if len(new_results) < 10:
            return {
                "detection_changed": False,
                "changed_features": [],
                "confidence": 0.0,
                "recommended_action": "insufficient_new_samples",
            }

        # Accuracy collapse check on new data with baseline model
        X_new, y_new = self._vectorize(new_results, fit_encoders=False)
        baseline_acc = float(self.model.score(X_new, y_new)) if len(set(y_new.tolist())) else 1.0

        # Retrain on new window to get current importance ranking
        temp = DetectionClassifier(site_domain=f"{self.site_domain}:window")
        temp.fit(new_results)
        if not temp.is_trained or temp.model is None:
            return {
                "detection_changed": False,
                "changed_features": [],
                "confidence": 0.0,
                "recommended_action": "could_not_train_window_model",
            }

        new_imp = temp.model.feature_importances_
        baseline_imp = self._baseline_importance

        # Align lengths
        n = min(len(new_imp), len(baseline_imp), len(self.feature_names))
        changed: List[Dict[str, Any]] = []
        for i in range(n):
            delta = float(new_imp[i] - baseline_imp[i])
            if abs(delta) >= self.drift_threshold:
                changed.append(
                    {
                        "feature": self.feature_names[i],
                        "baseline_importance": float(baseline_imp[i]),
                        "new_importance": float(new_imp[i]),
                        "delta": delta,
                    }
                )

        # Rank by absolute delta
        changed.sort(key=lambda x: abs(x["delta"]), reverse=True)

        # Also flag newly dominant features even if baseline was near zero
        top_new = int(np.argmax(new_imp))
        top_base = int(np.argmax(baseline_imp))
        if top_new != top_base:
            top_name = self.feature_names[top_new]
            if not any(c["feature"] == top_name for c in changed):
                changed.insert(
                    0,
                    {
                        "feature": top_name,
                        "baseline_importance": float(baseline_imp[top_new]),
                        "new_importance": float(new_imp[top_new]),
                        "delta": float(new_imp[top_new] - baseline_imp[top_new]),
                    },
                )

        accuracy_collapsed = baseline_acc < 0.65
        detection_changed = bool(changed) and (accuracy_collapsed or len(changed) >= 1)

        # Require meaningful shift: either accuracy collapse or large top-feature swap
        if not accuracy_collapsed and top_new == top_base and not any(
            abs(c["delta"]) >= self.drift_threshold for c in changed
        ):
            detection_changed = False

        # For adversarial drift tests: if top feature swapped, always flag
        if top_new != top_base and float(new_imp[top_new]) >= 0.15:
            detection_changed = True

        confidence = min(
            1.0,
            max(
                abs(float(new_imp[top_new] - baseline_imp[top_new])),
                1.0 - baseline_acc,
            ),
        )

        if detection_changed:
            action = (
                f"regenerate_patches_for:{','.join(c['feature'] for c in changed[:3])}"
            )
        else:
            action = "continue_monitoring"

        return {
            "detection_changed": detection_changed,
            "changed_features": changed,
            "confidence": confidence,
            "recommended_action": action,
            "baseline_accuracy_on_new": baseline_acc,
            "top_feature_baseline": self.feature_names[top_base],
            "top_feature_new": self.feature_names[top_new],
        }

    def top_features(self, n: int = 5) -> List[Dict[str, float]]:
        if not self.is_trained or self.model is None:
            return []
        imp = self.model.feature_importances_
        order = np.argsort(imp)[::-1][:n]
        return [
            {"feature": self.feature_names[i], "importance": float(imp[i])} for i in order
        ]

    # --- internal ---

    def _vectorize(
        self, results: List[ProbeResult], fit_encoders: bool
    ) -> tuple[np.ndarray, np.ndarray]:
        profiles = [r.profile for r in results]
        scores = [r.fingerprint_consistency_score for r in results]
        X = self._vectorize_profiles(profiles, scores, fit_encoders=fit_encoders)
        y = np.array([1 if r.success else 0 for r in results], dtype=int)
        return X, y

    def _vectorize_profiles(
        self,
        profiles: List[FingerprintProfile],
        consistency_scores: Optional[List[float]] = None,
        fit_encoders: bool = False,
    ) -> np.ndarray:
        if consistency_scores is None:
            consistency_scores = [1.0] * len(profiles)

        rows: List[List[float]] = []
        for profile, cscore in zip(profiles, consistency_scores):
            row: List[float] = []
            for field in self.feature_names:
                if field == "consistency_score":
                    row.append(float(cscore))
                    continue
                raw = getattr(profile, field, None)
                if isinstance(raw, bool):
                    row.append(1.0 if raw else 0.0)
                elif isinstance(raw, (int, float)) and not isinstance(raw, bool):
                    row.append(float(raw))
                else:
                    key = str(raw) if raw is not None else "__none__"
                    if fit_encoders:
                        enc = self.encoders.setdefault(field, LabelEncoder())
                        # Fit incrementally by expanding classes
                        classes = list(getattr(enc, "classes_", []))
                        if key not in classes:
                            classes.append(key)
                            enc.classes_ = np.array(classes)
                        row.append(float(list(enc.classes_).index(key)))
                    else:
                        enc = self.encoders.get(field)
                        if enc is None or key not in list(enc.classes_):
                            row.append(-1.0)
                        else:
                            row.append(float(list(enc.classes_).index(key)))
            rows.append(row)
        return np.array(rows, dtype=float)
