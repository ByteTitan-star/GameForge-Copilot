from app.forge.build.manifest import merge_workspace
from app.forge.build.routing import BuildRouting


def _route():
    return BuildRouting(build="vite", renderer="canvas")


def test_typed_canvas_id_materialized_only_for_missing_index():
    for target in ("game", "game-canvas"):
        source = {
            "src/main.ts": (
                f"const canvas = document.getElementById('{target}') as HTMLCanvasElement;\n"
                "canvas.getContext('2d');"
            )
        }
        merged = merge_workspace(_route(), source)
        assert (
            f'<canvas id="{target}" data-gameforge-scaffold="typed-canvas">' in merged["index.html"]
        )
        assert merged["src/main.ts"] == source["src/main.ts"]
        assert merged["index.html"].count("<canvas") == 1


def test_dynamic_explicit_and_ambiguous_canvas_do_not_rewrite_template():
    dyn = {
        "src/main.ts": "const canvas = document.createElement('canvas');\ncanvas.getContext('2d');"
    }
    assert "<canvas" not in merge_workspace(_route(), dyn)["index.html"]
    provided = {
        "index.html": "<html><body id='custom'></body></html>",
        "src/main.ts": "const c = document.getElementById('game') as HTMLCanvasElement;",
    }
    assert merge_workspace(_route(), provided)["index.html"] == provided["index.html"]
    ambiguous = {
        "src/main.ts": (
            "const a = document.getElementById('game') as HTMLCanvasElement;\n"
            "const b = document.getElementById('game-canvas') as HTMLCanvasElement;"
        )
    }
    assert "<canvas" not in merge_workspace(_route(), ambiguous)["index.html"]
    comment = {
        "src/main.ts": "/*\nconst a = document.getElementById('game') as HTMLCanvasElement;\n*/"
    }
    assert "<canvas" not in merge_workspace(_route(), comment)["index.html"]
