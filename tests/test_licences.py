"""A stranger can tell from the repository what they may do with every file
in it: the licence is there, everything that is not the project's own has
its notice next to it, and the list of what gets installed is the real one."""

import importlib.metadata
import pathlib
import re
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "lastread" / "web" / "static"
NOTICES = (ROOT / "THIRD-PARTY-NOTICES.md").read_text()
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]


def test_the_licence_is_mit_and_the_package_says_so():
    text = (ROOT / "LICENSE").read_text()
    assert text.startswith("MIT License") and "Permission is hereby granted, free of charge" in text
    assert re.search(r"Copyright \(c\) \d{4} \S", text)
    assert PROJECT["license"] == "MIT" and set(PROJECT["license-files"]) == {"LICENSE", "THIRD-PARTY-NOTICES.md"}
    assert PROJECT["authors"][0]["name"] in text
    readme = (ROOT / "README.md").read_text()
    assert "](LICENSE)" in readme and "](THIRD-PARTY-NOTICES.md)" in readme
    assert "LICENSE" in (ROOT / "Dockerfile").read_text()  # the image is built from the package, licence included


def test_every_font_travels_with_its_full_licence():
    fonts = sorted((STATIC / "fonts").glob("*.woff2"))
    assert len(fonts) == 12  # the page's two families, and the two the Mac app's packaging still uses
    for f in fonts:
        family = f.name.split("-")[0]
        licence = (STATIC / "fonts" / f"{family}-LICENSE.txt").read_text()
        # "SourceSerif4" in the file name is "Source Serif 4" in its notice, "SchibstedGrotesk" "Schibsted-Grotesk",
        # "AtkinsonHyperlegibleNext" "Atkinson Hyperlegible Next".
        assert licence.startswith("Copyright ") and family in re.sub(r"[ -]", "", licence.splitlines()[0]), f.name
        assert "SIL OPEN FONT LICENSE Version 1.1" in licence and "PERMISSION & CONDITIONS" in licence and "TERMINATION" in licence
        assert f.name in NOTICES and licence.splitlines()[0] in NOTICES and f.name in (STATIC / "fonts" / "README.txt").read_text()
    assert not {p.suffix for p in (STATIC / "fonts").iterdir()} - {".woff2", ".txt"}  # nothing in there without a notice


def test_the_page_carries_no_pictures_but_its_own_icon():
    # The page has no photographs (DESIGN.md): nothing under another licence
    # but the fonts. Book covers are fetched while it runs, not shipped. The
    # site (site/, not installed) has its Unsplash photographs, listed in
    # their own section of the notices and nowhere else.
    assert not list(STATIC.glob("img/*"))
    before, site_section = NOTICES.split("### Photographs on the site")
    site_section = site_section.split("\n## ")[0]
    assert "Unsplash" not in before and "Unsplash" not in NOTICES.replace(site_section, "")
    for photo in sorted(p.name for p in (STATIC.parents[3] / "site" / "img").glob("photo-*.jpg")):
        assert f"`site/img/{photo}`" in site_section, photo
    # The project's own artwork is the icon, and only that.
    assert sorted(p.name for p in STATIC.iterdir() if p.is_file()) == ["apple-touch-icon.png", "favicon.svg", "kobo.css", "kobo.js"]


def installed_with_it() -> set[str]:
    """The names of the packages a user gets, from the lock file."""
    packages = {p["name"]: p for p in tomllib.loads((ROOT / "uv.lock").read_text())["package"]}
    seen: set[str] = set()
    todo = [d["name"] for d in packages["lastread"].get("dependencies", [])]
    while todo:
        name = todo.pop()
        if name not in seen:
            seen.add(name)
            todo += [d["name"] for d in packages[name].get("dependencies", [])]
    return seen


def test_the_list_of_what_is_installed_next_to_it_is_the_real_one():
    """With the licence each package declares in the version the lock pins: a
    newer version under the same licence changes nothing here (Dependabot
    brings one each week), one under another licence does."""
    section = NOTICES.split("## Installed next to it")[1].split("\n## ")[0]
    listed = dict(re.findall(r"^\| ([a-z0-9-]+) \| ([^|]+?) \|$", section, re.M))
    real = installed_with_it()
    assert len(real) > 10
    assert set(listed) == real  # a new package: look up its licence, then add it to the table
    permissive = re.compile(r"^(MIT|MIT-0|BSD-3-Clause|BSD-2-Clause|Apache-2\.0|PSF-2\.0|ISC)( OR (MIT|BSD-3-Clause|Apache-2\.0))?$")
    for name, licence in listed.items():
        about = importlib.metadata.metadata(name)
        assert licence == (about.get("License-Expression") or about.get("License")), name
        assert permissive.match(licence), f"{name}: {licence} needs a look before it is passed on"


def test_nothing_a_user_gets_can_send_telemetry():
    """FastAPI brings opentelemetry-api: the names a program can report through,
    which do nothing by themselves. What would send something somewhere is the
    SDK or an exporter, and neither is among what is installed (README: "There
    is no telemetry")."""
    real = installed_with_it()
    assert [n for n in real if n.startswith("opentelemetry")] == ["opentelemetry-api"]
    assert not [n for n in real if "sentry" in n or "exporter" in n or "instrumentation" in n]


def test_the_kepubify_in_the_mac_app_travels_with_every_licence_it_needs():
    notices = (ROOT / "packaging" / "macos" / "kepubify-NOTICES.txt").read_text()
    for holder in ("Patrick Gaskin", "The Go Authors", "Brett Vickers", "Russ Ross", "Alex Ogier"):
        assert holder in notices, holder
    assert notices.count("====================") == 10  # five full texts, each under its heading
    build = (ROOT / "packaging" / "macos" / "build.sh").read_text()
    assert "kepubify-NOTICES.txt" in build and re.search(r"KEPUBIFY_SHA256=[0-9a-f]{64}\n", build)
    assert "kepubify" in NOTICES and "kepubify-NOTICES.txt" in NOTICES
