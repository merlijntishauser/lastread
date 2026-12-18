"""The package as a whole: its layering, its command, its packaged files."""

import os
import pathlib
import re

import lastread
from lastread import cli
from lastread.engine import job, state

PKG = pathlib.Path(lastread.__file__).parent


def test_the_engine_imports_nothing_from_the_page_the_server_or_the_command():
    for f in (PKG / "engine").glob("*.py"):
        src = f.read_text()
        assert not re.search(r"^\s*from \.\.|^\s*(from|import) lastread", src, re.M), f.name


def test_the_page_files_are_part_of_the_package():
    static = PKG / "web" / "static"
    for name in ("kobo.css", "kobo.js", "favicon.svg", "fonts/SchibstedGrotesk-latin.woff2", "fonts/SourceSerif4-latin.woff2"):
        assert (static / name).is_file(), name


def test_version_and_help(capsys):
    for flag in ("--version", "--help"):
        try:
            cli.main([flag])
        except SystemExit as ex:
            assert ex.code == 0
    out = capsys.readouterr().out
    assert "lastread" in out and "serve" in out and "import" in out


def test_serve_listens_on_loopback_unless_told_otherwise(monkeypatch):
    import uvicorn

    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda target, **kw: calls.append((target, kw)))
    cli.main(["serve"])
    cli.main(["serve", "--host", "0.0.0.0", "--port", "3012"])
    # proxy_headers off: the address the app checks is the one that really connected.
    # No access log: it would hold file names and search words (tests/test_proxy.py).
    assert calls[0] == ("lastread.web.app:app", {"host": "127.0.0.1", "port": 3012, "proxy_headers": False, "access_log": False})
    assert calls[1][1]["host"] == "0.0.0.0"


def test_a_sync_without_a_token_fails_with_a_plain_reason(tmp_path):
    db = str(tmp_path / "state.db")
    state.connect(db)
    r = job.run(db, "nobody", live=True)  # no client, no token handed over
    assert r["status"] == "failed" and "Not connected to Hardcover yet" in r["fatal"]
    con = state.connect(db)
    assert con.execute("select status from job where reader='nobody'").fetchone()[0] == "failed"
    assert os.path.exists(db)


def test_what_ci_tests_is_what_the_package_says_it_supports():
    import tomllib

    root = pathlib.Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    promised = sorted(c.rsplit(" ", 1)[1] for c in project["classifiers"] if c.startswith("Programming Language :: Python :: 3."))
    workflow = (root / ".github" / "workflows" / "test.yml").read_text()
    tested = sorted(re.findall(r'"(3\.\d+)"', re.search(r"python: \[(.*?)\]", workflow).group(1)))
    assert promised == tested and project["requires-python"] == f">={promised[0]}"
    assert project["urls"]["Homepage"] == "https://lastread.app/"  # the site, since 2026-10-31
    for name in ("Repository", "Changelog", "Issues"):
        assert project["urls"][name].startswith("https://github.com/merlijntishauser/lastread")


def test_the_readme_pypi_shows_has_no_link_that_leads_nowhere():
    """PyPI cannot follow a link to a file in the repository. The build
    rewrites them (pyproject.toml); this applies the same rules."""
    import tomllib

    root = pathlib.Path(__file__).resolve().parents[1]
    hook = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["hatch"]["metadata"]["hooks"]["fancy-pypi-readme"]
    text = (root / hook["fragments"][0]["path"]).read_text()
    relative = r"\]\((?!https?://|#)[^)]+\)|src=\"(?!https?://)[^\"]+"
    assert len(re.findall(relative, text)) > 8  # the repository's own README links to its files
    for rule in hook["substitutions"]:
        text = re.sub(rule["pattern"], rule["replacement"].replace("$HFPR_VERSION", "9.9.9"), text)
    assert re.findall(relative, text) == []
    assert "https://raw.githubusercontent.com/merlijntishauser/lastread/v9.9.9/docs/img/books.png" in text
    assert "(https://github.com/merlijntishauser/lastread/blob/v9.9.9/docs/sync-rules.md)" in text
    assert "](#the-collection-on-the-kobo)" in text  # a link within the page stays as it is


# ---------- how a release is made ----------
PUBLISHING = ("release.yml", "package.yml", "image.yml", "macos-app.yml")  # what a tag starts (docs/releasing.md)


def workflow(name):
    import yaml

    return yaml.safe_load((pathlib.Path(__file__).resolve().parents[1] / ".github" / "workflows" / name).read_text())


def jobs():
    return [(name, key, part) for name in PUBLISHING for key, part in workflow(name)["jobs"].items()]


def commands(part):
    return "\n".join(step.get("run", "") for step in part.get("steps", []))


def actions(part):
    return [step for step in part.get("steps", []) if "uses" in step]


def may_publish(part):
    return "environment" in part or "write" in (part.get("permissions") or {}).values()


def test_a_release_runs_no_action_that_can_change_under_it():
    """A tag or a branch of an action can be moved to other code; a commit cannot."""
    used = [step["uses"] for _, _, part in jobs() for step in actions(part)]
    assert len(used) > 10
    assert [u for u in used if not re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", u)] == []


def test_what_may_publish_runs_none_of_the_packages():
    """The right to upload, or the signing certificate, is never on a machine
    where the tests, the build or the tool itself ran: those are other people's
    code too. The image is built inside Docker, which is handed neither."""
    publishing = [(name, key, part) for name, key, part in jobs() if may_publish(part) and "steps" in part]
    assert {key for _, key, _ in publishing} == {"pypi", "github", "image", "macos-app", "sign", "upload"}
    for name, key, part in publishing:
        assert not re.search(r"\b(uvx?|pip|pytest|python3?|twine)\b", commands(part)), (name, key)
        assert not any("setup-uv" in step["uses"] for step in actions(part)), (name, key)


def test_the_files_published_are_the_files_that_were_built():
    """A job beside the build could put another file in its place: what is
    published is held to the sums the build gave."""
    release, mac = workflow("release.yml")["jobs"], workflow("macos-app.yml")["jobs"]
    assert "sha256sum" in commands(workflow("package.yml")["jobs"]["build"])
    for part, sums in (
        (release["pypi"], "${{ needs.package.outputs.sums }}"),
        (release["github"], "${{ needs.package.outputs.sums }}"),
        (mac["upload"], "${{ needs.sign.outputs.sum }}"),
    ):
        steps = part["steps"]
        checked = [n for n, step in enumerate(steps) if step.get("env", {}).get("SUMS") == sums and "sha256sum" in step["run"]]
        published = [n for n, step in enumerate(steps) if re.search(r"gh release|pypi-publish", step.get("run", "") + step.get("uses", ""))]
        assert len(checked) == 1 and published and checked[0] < min(published)
    assert set(release["pypi"]["needs"]) == {"tests", "package"}
    assert set(mac["upload"]["needs"]) == {"sign", "try"}  # not before the signed app has answered


def test_a_release_is_built_with_what_the_lock_pins():
    root = pathlib.Path(__file__).resolve().parents[1]
    script = (root / "packaging" / "wheel.sh").read_text()
    assert "--only-group build" in script and "--require-hashes" in script
    for name in (*PUBLISHING, "test.yml"):
        for key, part in workflow(name)["jobs"].items():
            assert not re.search(r"\buvx\b|\buv build\b|pip install", commands(part)), (name, key)
    for _, key, part in jobs():  # the cache is filled by runs of the tests
        for step in actions(part):
            if "setup-uv" in step["uses"]:
                assert step["with"]["enable-cache"] is False and step["with"]["version"] == "${{ steps.uv.outputs.version }}", key
    image = (root / "Dockerfile").read_text()
    assert "pip install --no-cache-dir ." not in image
    assert "--require-hashes" in image and "packaging/wheel.sh" in image and "uv.lock" in image
    assert re.search(r"astral-sh/uv:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}", image)
    allowed = (root / ".dockerignore").read_text().splitlines()
    assert "!uv.lock" in allowed and "!packaging/wheel.sh" in allowed


def test_a_release_takes_the_uv_the_image_is_built_with():
    """One place says which uv, so that one update moves it: the Dockerfile,
    which Dependabot reads. The workflows take the version from there."""
    import subprocess

    root = pathlib.Path(__file__).resolve().parents[1]
    asked = [(key, part) for _, key, part in jobs() if any("setup-uv" in step["uses"] for step in actions(part))]
    assert len(asked) == 4
    for key, part in asked:
        steps = part["steps"]
        (says,) = [n for n, step in enumerate(steps) if step.get("id") == "uv"]
        (takes,) = [n for n, step in enumerate(steps) if "setup-uv" in step.get("uses", "")]
        assert any("checkout" in step.get("uses", "") for step in steps[:says]) and says < takes, key
        env = {**os.environ, "GITHUB_OUTPUT": "/dev/stdout"}
        ran = subprocess.run(["bash", "-e", "-c", steps[says]["run"]], cwd=root, env=env, capture_output=True, text=True, check=True)
        said = re.fullmatch(r"version=(\d+\.\d+\.\d+)\n", ran.stdout)
        assert said and f"astral-sh/uv:{said[1]}@sha256:" in (root / "Dockerfile").read_text()


def test_a_release_without_a_version_of_uv_stops(tmp_path):
    """Asked for no version, setup-uv takes the newest."""
    import subprocess

    (tmp_path / "Dockerfile").write_text("FROM python:3.13-slim\n")
    env = {**os.environ, "GITHUB_OUTPUT": str(tmp_path / "out")}
    steps = [step["run"] for _, _, part in jobs() for step in part.get("steps", []) if step.get("id") == "uv"]
    assert len(steps) == 4 and len(set(steps)) == 1
    assert subprocess.run(["bash", "-e", "-c", steps[0]], cwd=tmp_path, env=env).returncode != 0


def test_something_moves_every_kind_of_pin():
    """Pins that nobody raises keep security fixes out (docs/releasing.md)."""
    import yaml

    root = pathlib.Path(__file__).resolve().parents[1]
    bot = yaml.safe_load((root / ".github" / "dependabot.yml").read_text())
    by = {u["package-ecosystem"]: u for u in bot["updates"]}
    assert bot["version"] == 2 and set(by) == {"uv", "github-actions", "docker"}
    for kind, update in by.items():
        assert update["directory"] == "/" and update["schedule"]["interval"] == "weekly", kind
        assert update["cooldown"]["default-days"] >= 7, kind  # a bad version is mostly found within days
    assert by["uv"]["allow"] == [{"dependency-type": "all"}]  # also what the packages need themselves
    # It looks a package up by its normalised name, and misses PyYAML for pyyaml.
    import tomllib

    project = tomllib.loads((root / "pyproject.toml").read_text())
    named = [*project["project"]["dependencies"], *(d for group in project["dependency-groups"].values() for d in group)]
    assert [n for d in named if (n := re.split(r"[=<>~! \[;]", d)[0]) != re.sub(r"[-_.]+", "-", n).lower()] == []
    # What it cannot read is a step before each tag.
    steps = (root / "docs" / "releasing.md").read_text().split("## The tag")[0]
    assert "PYTHON_BUILD" in steps and "KEPUBIFY" in steps and "Dependabot" in steps


def test_ci_checks_the_disk_image_of_a_release_that_has_one():
    """A new release has no disk image until the Mac app is signed, which
    waits for an approval. "The newest release" failed every push until then."""
    workflow = (pathlib.Path(__file__).parent.parent / ".github" / "workflows" / "test.yml").read_text()
    assert re.findall(r"gh release download (\S+)", workflow) == ['"$tag"']
    chosen = re.search(r"tag=\$\(gh api '[^']*/releases\?[^']*' --jq '([^']+)'\)", workflow)
    assert chosen and "select(any(.assets[]" in chosen[1] and "dmg" in chosen[1]
    assert 'test -n "$tag" ||' in workflow  # no such release: said, not a download of nothing
