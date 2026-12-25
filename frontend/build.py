from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
OUT_DIR = ROOT.parent / "outputs"

html = (DIST / "index.html").read_text(encoding="utf8")
css = re.sub(r"</(style)", r"<\/\1", (DIST / "style.css").read_text(encoding="utf8"), flags=re.I)
html = re.sub(
    r"""<link\s+rel=["']?stylesheet["']?\s+href=["']?style\.css["']?\s*/?>""",
    lambda _: f"<style>{css}</style>",
    html,
    flags=re.I,
)

bundled_scripts: list[str] = []


def _inline_script(match: re.Match[str]) -> str:
    src = match.group(1)
    bundled_scripts.append(src)
    body = re.sub(r"</(script)", r"<\/\1", (DIST / src).read_text(encoding="utf8"), flags=re.I)
    return f"<script>{body}</script>"


html = re.sub(
    r"""<script\s+src=["']?([^"'>\s]+)["']?\s*></script>""",
    _inline_script,
    html,
    flags=re.I,
)
html = re.sub(
    r"<script(?=\s|>)",
    "<script>window.GUARDIAN_STANDALONE_PREVIEW=true;</script><script",
    html,
    count=1,
    flags=re.I,
)

OUT_DIR.mkdir(exist_ok=True)
out_file = OUT_DIR / "Guardian-Warehouse.html"
out_file.write_text(html, encoding="utf8")
print(f"Bundled {len(bundled_scripts)} scripts ({', '.join(bundled_scripts)}) -> {out_file} ({len(html)} chars)")
