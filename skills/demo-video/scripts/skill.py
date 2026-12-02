"""The skill's own files: the self-test, the zip for claude.ai, and the overlay."""

import re
import sys
import zipfile
from pathlib import Path

from work import ROOT, prune

HERE = Path(__file__).parent
# claude.ai rejects a SKILL.md whose frontmatter has a key outside this set.
PORTABLE = {
    "name",
    "description",
    "license",
    "compatibility",
    "metadata",
    "allowed-tools",
}
OLD_SELFTESTS = 3  # the earlier self-test folders that stay, for a comparison


def selftest() -> None:
    import build
    import check
    import edit
    import kit

    out = ROOT / "selftest"
    if out.exists():
        out.rename(ROOT / f"selftest-old-{int(out.stat().st_mtime)}")
        prune(list(ROOT.glob("selftest-old-*")), OLD_SELFTESTS)
    out.mkdir(parents=True)
    source = (HERE / "selftest" / "scenes.py").read_text()
    (out / "scenes.py").write_text(
        source.replace("PAGE_URL", (HERE / "selftest" / "page.html").as_uri())
    )
    kit.record(out, None, scale=2)
    edit.edit(out, "product")
    build.build(out, None)
    check.check(out)


def package(target: str | None) -> None:
    """Zips the skill folder for the claude.ai upload: 1 folder named like the skill."""
    skill = HERE.parent
    head = (skill / "SKILL.md").read_text().split("---")[1]
    keys = set(re.findall(r"^([\w-]+):", head, re.MULTILINE))
    if keys - PORTABLE:
        sys.exit(f"SKILL.md has keys claude.ai rejects: {sorted(keys - PORTABLE)}")
    zipped = Path(target or ROOT / f"{skill.name}.zip").expanduser().resolve()
    zipped.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zipped, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(skill.rglob("*")):
            inside = path.relative_to(skill)
            # Caches and hidden files: __pycache__, .ruff_cache, .DS_Store.
            hidden = any(part.startswith((".", "__")) for part in inside.parts)
            if path.is_file() and not hidden:
                archive.write(path, Path(skill.name) / inside)
    print(zipped, f"{zipped.stat().st_size / 1024:.0f} KB")


def overlay() -> None:
    """Prints the drawn cursor that follows the clicks of a browser tool.

    Claude in Chrome clicks a page without the real mouse, so the user's
    recorder would film no pointer. Run the printed script in the page after
    each page load; the cursor keeps its place across loads.
    """
    print((HERE / "overlay.js").read_text().rstrip() + "\nwindow.__demo.follow();")
