"""Runtime evidence for deferred/typed-scaffold Canvas acceptance only."""

from __future__ import annotations

from typing import Any

from app.forge.build.canvas_scaffold import MARKER
from app.forge.design_doc import coerce_design_doc
from app.forge.engine_router import normalize_engine_id

# A disconnected scratch 2-D canvas samples the actual content of a visible
# canvas without obtaining or changing the game's rendering context.
_SNAPSHOT = """
() => Array.from(document.querySelectorAll('canvas')).map((c, index) => {
  const key = c.id ? ('id:' + c.id) : ('index:' + index);
  const r = c.getBoundingClientRect();
  let visible = c.isConnected && c.width > 0 && c.height > 0 &&
    r.width > 0 && r.height > 0 && r.right > 0 && r.bottom > 0 &&
    r.left < window.innerWidth && r.top < window.innerHeight;
  for (let n = c; visible && n; n = n.parentElement) {
    const st = window.getComputedStyle(n);
    visible = st.display !== 'none' && st.visibility !== 'hidden' &&
      st.visibility !== 'collapse' && Number(st.opacity) > 0;
  }
  if (!visible) return { key, visible: false, readable: false, rendered: false, frame: null };
  try {
    const probe = document.createElement('canvas'); probe.width = 32; probe.height = 32;
    const ctx = probe.getContext('2d', { willReadFrequently: true });
    ctx.drawImage(c, 0, 0, 32, 32);
    const bytes = ctx.getImageData(0, 0, 32, 32).data;
    let nonuniform = false, hash = 2166136261;
    for (let i = 0; i < bytes.length; i++) {
      if (i >= 4 && bytes[i] !== bytes[i % 4]) nonuniform = true;
      hash = Math.imul(hash ^ bytes[i], 16777619);
    }
    return { key, visible: true, readable: true, rendered: nonuniform,
      frame: (hash >>> 0).toString(16) };
  } catch (_) {
    return { key, visible: true, readable: false, rendered: false, frame: null };
  }
})
"""


def canvas_runtime_required(html: str, design_doc: dict[str, Any] | None) -> bool:
    if not design_doc:
        return False
    doc = coerce_design_doc(design_doc)
    if normalize_engine_id((doc.get("engine") or {}).get("id")) != "canvas":
        return False
    return "<canvas" not in html.lower() or MARKER in html


async def canvas_render_snapshot(page: Any) -> list[dict[str, Any]]:
    return await page.evaluate(_SNAPSHOT)


async def canvas_render_evidence(page: Any, before_input: list[dict[str, Any]]) -> dict[str, Any]:
    """Require an actually visible, readable, non-uniform bitmap.
    Preserve the existing input-injection and motion-signal checks separately.
    Pixel changes are recorded as further evidence, not substituted for an old gate.
    """
    first = await canvas_render_snapshot(page)
    await page.wait_for_timeout(250)
    second = await canvas_render_snapshot(page)
    snapshots = [before_input, first, second]
    post = first + second
    rendered_keys = sorted(
        {x["key"] for x in post if x["visible"] and x["readable"] and x["rendered"]}
    )
    frames: dict[str, set[str]] = {}
    for snap in snapshots:
        for row in snap:
            if row["visible"] and row["readable"] and row["frame"] is not None:
                frames.setdefault(row["key"], set()).add(row["frame"])
    return {
        "visible_post_input": len({x["key"] for x in post if x["visible"]}),
        "rendered_post_input": len(rendered_keys),
        "rendered_keys": rendered_keys,
        "pixel_changed": any(len(frames.get(k, ())) > 1 for k in rendered_keys),
    }
