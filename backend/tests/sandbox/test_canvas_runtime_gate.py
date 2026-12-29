from pathlib import Path

import pytest

from app.forge.design_doc import coerce_design_doc
from app.sandbox.acceptance_gate import design_acceptance_errors
from app.sandbox.playtest import run_playtest_dist


def _doc(**extra):
    return coerce_design_doc(
        {
            "title": "Canvas runtime contract",
            "gameplay": "local fixture",
            "engine": {"id": "canvas"},
            **extra,
        }
    )


def test_missing_static_canvas_deferred_only_by_explicit_dist_contract():
    html = "<html><body><div id='root'></div></body></html>"
    assert any("canvas" in e for e in design_acceptance_errors(html, _doc()))
    assert not any(
        "canvas" in e for e in design_acceptance_errors(html, _doc(), defer_canvas_to_runtime=True)
    )
    errors = design_acceptance_errors(
        html, _doc(controls=["keyboard"]), defer_canvas_to_runtime=True
    )
    assert errors, "Other static input requirements must still reject"


def _write(tmp_path: Path, script: str, static: str = ""):
    d = tmp_path / "dist"
    d.mkdir()
    (d / "index.html").write_text(
        f"<!doctype html><html><body>{static}<script>{script}</script></body></html>",
        encoding="utf8",
    )
    return d


@pytest.mark.integration
@pytest.mark.asyncio
async def test_dynamic_canvas_requires_actual_rendered_visible_bitmap(tmp_path):
    script = """
const c=document.createElement('canvas');c.width=160;c.height=100;document.body.appendChild(c);
const ctx=c.getContext('2d');let x=0;
function frame(){
  ctx.fillStyle='black';ctx.fillRect(0,0,160,100);ctx.fillStyle='red';
  ctx.fillRect(x%130,20,30,30);x+=3;requestAnimationFrame(frame);
}
document.addEventListener('keydown',()=>{x+=10;});frame();
"""
    r = await run_playtest_dist(_write(tmp_path, script), design_doc=_doc())
    assert r.ok, r.errors
    assert any(
        "CANVAS_RUNTIME_EVIDENCE" in x and '"rendered_post_input": 1' in x for x in r.console_logs
    )
    assert any("keydown ArrowRight + Space ok" in x for x in r.console_logs)


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["absent", "hidden", "blank", "scaffold_blank"])
async def test_raf_alone_not_enough_for_missing_hidden_or_blank_canvas(tmp_path, mode):
    static = ""
    script = "function frame(){requestAnimationFrame(frame);}frame();"
    if mode in ("hidden", "blank"):
        s = (
            "const c=document.createElement('canvas');c.width=160;c.height=100;"
            "document.body.appendChild(c);"
        )
        if mode == "hidden":
            s += "c.style.display='none';const ctx=c.getContext('2d');ctx.fillRect(0,0,40,40);"
        script = s + script
    elif mode == "scaffold_blank":
        static = '<canvas id="game" data-gameforge-scaffold="typed-canvas"></canvas>'
    r = await run_playtest_dist(_write(tmp_path, script, static), design_doc=_doc())
    assert not r.ok, mode
    assert any("CANVAS_RUNTIME_INVALID" in x for x in r.errors), r.errors
