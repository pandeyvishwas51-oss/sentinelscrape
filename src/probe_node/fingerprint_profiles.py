"""Helpers for building and mutating probe fingerprint profiles."""

from __future__ import annotations

from typing import List

from src.shared.models import FingerprintProfile

# Stealth init script injected into every page
STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'plugins', {
  get: () => [1, 2, 3, 4, 5],
});
Object.defineProperty(navigator, 'languages', {
  get: () => ['en-US', 'en'],
});
window.chrome = window.chrome || { runtime: {} };
"""

CANVAS_NOISE_JS = """
(() => {
  const original = HTMLCanvasElement.prototype.toDataURL;
  HTMLCanvasElement.prototype.toDataURL = function(...args) {
    const ctx = this.getContext('2d');
    if (ctx) {
      const { width, height } = this;
      try {
        const imageData = ctx.getImageData(0, 0, Math.min(width, 16), Math.min(height, 16));
        for (let i = 0; i < imageData.data.length; i += 4) {
          imageData.data[i] ^= 1;
        }
        ctx.putImageData(imageData, 0, 0);
      } catch (e) {}
    }
    return original.apply(this, args);
  };
})();
"""


def default_profiles() -> List[FingerprintProfile]:
    return [
        FingerprintProfile(tls_stack="chrome_126", browser_engine="chromium", canvas_mode="real"),
        FingerprintProfile(
            tls_stack="chrome_126", browser_engine="firefox", canvas_mode="real"
        ),
        FingerprintProfile(
            tls_stack="python_requests",
            browser_engine="chromium",
            canvas_mode="noise_injected",
            behavioral_profile="instant",
        ),
    ]


def injection_scripts(profile: FingerprintProfile) -> List[str]:
    scripts = [STEALTH_JS]
    if not profile.has_webdriver:
        scripts.append(
            "Object.defineProperty(navigator, 'webdriver', { get: () => false });"
        )
    if profile.canvas_mode == "noise_injected":
        scripts.append(CANVAS_NOISE_JS)
    if profile.device_memory:
        scripts.append(
            f"Object.defineProperty(navigator, 'deviceMemory', {{ get: () => {profile.device_memory} }});"
        )
    if profile.hardware_concurrency:
        scripts.append(
            f"Object.defineProperty(navigator, 'hardwareConcurrency', {{ get: () => {profile.hardware_concurrency} }});"
        )
    if profile.webgl_renderer:
        renderer = profile.webgl_renderer.replace("'", "\\'")
        vendor = (profile.webgl_vendor or "Intel Inc.").replace("'", "\\'")
        scripts.append(
            f"""
            (() => {{
              const getParameter = WebGLRenderingContext.prototype.getParameter;
              WebGLRenderingContext.prototype.getParameter = function(param) {{
                if (param === 37445) return '{vendor}';
                if (param === 37446) return '{renderer}';
                return getParameter.apply(this, arguments);
              }};
            }})();
            """
        )
    return scripts
