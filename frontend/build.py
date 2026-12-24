from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
OUT_DIR = ROOT.parent / "outputs"

html = (DIST / "index.html").read_text(encoding="utf8")
css = (DIST / "style.css").read_text(encoding="utf8")
html = re.sub(
    r"""<link\s+rel=["']?stylesheet["']?\s+href=["']?style\.css["']?\s*/?>""",
    lambda _: f"<style>{css}</style>",
    html,
)

bundled_scripts: list[str] = []


def _inline_script(match: re.Match[str]) -> str:
    src = match.group(1)
    bundled_scripts.append(src)
    body = (DIST / src).read_text(encoding="utf8").replace("</script>", r"<\/script>")
    return f"<script>{body}</script>"


html = re.sub(
    r"""<script\s+src=["']?([^"'>\s]+)["']?\s*></script>""",
    _inline_script,
    html,
)
html = html.replace(
    "<script>",
    "<script>window.GUARDIAN_STANDALONE_PREVIEW=true;</script><script>",
    1,
)

OUT_DIR.mkdir(exist_ok=True)
out_file = OUT_DIR / "Guardian-Warehouse.html"
out_file.write_text(html, encoding="utf8")
print(f"Bundled {len(bundled_scripts)} scripts ({', '.join(bundled_scripts)}) -> {out_file} ({len(html)} chars)")
