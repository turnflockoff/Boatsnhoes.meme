"""Tests for `netlify-config-v1`: `_redirects` and `netlify.toml` are read in Netlify's order
(first matching rule wins, `_redirects` first, a rule without `force` doesn't hide files that
exist), each private folder is really hidden, and no security header is set outside
`_headers`."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from app import netlify_rules as nr
from app import site_check as sc

REPO = Path(__file__).resolve().parents[2]
PROTO = REPO / "prototype"
ORIGIN = "https://example.test"


def rule(folder: str, extra: str = "", to: str = "/404.html", status: int = 404, force: bool = True) -> str:
    text = f'[[redirects]]\n  from = "/{folder}/*"\n  to = "{to}"\n  status = {status}\n'
    if force:
        text += "  force = true\n"
    return text + extra + "\n"


GOOD = '[build]\n  publish = "."\n\n' + "".join(rule(f) for f in nr.PRIVATE)


def site(tmp_path: Path, toml: str | None = GOOD, redirects: str | None = None,
         folders=nr.PRIVATE) -> Path:
    root = tmp_path / "site"
    root.mkdir(parents=True)
    for name in folders:
        (root / name).mkdir()
        (root / name / "secret.md").write_text("internal")
    if toml is not None:
        (root / "netlify.toml").write_text(toml)
    if redirects is not None:
        (root / "_redirects").write_text(redirects)
    (root / "404.html").write_text("<!doctype html><html><head></head><body>lost</body></html>")
    (root / "index.html").write_text("<!doctype html><html><head></head><body>x</body></html>")
    return root


def fails(root: Path) -> list[str]:
    return [d for s, d in nr.check(root) if s == "fail"]


def site_check_fails(root: Path) -> list[str]:
    result = sc.static_check(root, origin=ORIGIN)
    return [c["detail"] for c in result["checks"] if c["status"] == "fail" and c["name"] == "netlify"]


# ---------------------------------------------------------------- the real site

def test_the_real_repo_passes():
    assert fails(REPO) == []
    assert sorted(nr.hidden_prefixes(REPO)) == sorted(f"/{f}/" for f in nr.PRIVATE)


def test_the_real_repo_has_every_private_folder_and_no_redirects_file():
    for name in nr.PRIVATE:
        assert (REPO / name).is_dir()
    assert not (REPO / "_redirects").exists()


def test_a_good_site_passes_and_the_site_check_shows_it(tmp_path):
    root = site(tmp_path)
    assert fails(root) == []
    assert site_check_fails(root) == []
    result = sc.static_check(root, origin=ORIGIN)
    assert any(c["name"] == "netlify" and c["status"] == "pass" and nr.RULE in c["detail"]
               for c in result["checks"])


# ---------------------------------------------------------------- what 0.5.285 passed

def test_a_404_rule_without_force_doesnt_hide_files_that_exist(tmp_path):
    toml = GOOD.replace(rule("docs"), rule("docs", force=False))
    root = site(tmp_path, toml)
    found = site_check_fails(root)
    assert any("/docs/* has no force = true" in f for f in found)
    assert "/docs/" not in sc.hidden_prefixes(root)


def test_a_redirects_file_rule_is_read_first(tmp_path):
    root = site(tmp_path, redirects="/docs/*  /docs/:splat  200!\n")
    found = site_check_fails(root)
    assert any("_redirects line 1" in f and "answers 200, not 404" in f for f in found)
    assert "/docs/" not in sc.hidden_prefixes(root)


def test_a_redirects_file_catch_all_is_read_before_netlify_toml(tmp_path):
    root = site(tmp_path, redirects="/*  /index.html  200\n")
    found = fails(root)
    assert len([f for f in found if "_redirects line 1 (/* -> /index.html) is read before" in f]) == len(nr.PRIVATE)


def test_a_catch_all_rule_above_the_404_rules_wins(tmp_path):
    toml = '[[redirects]]\n  from = "/*"\n  to = "/index.html"\n  status = 200\n  force = true\n\n' + GOOD
    found = fails(site(tmp_path, toml))
    assert len([f for f in found if "#1 (/* -> /index.html) is read before" in f]) == len(nr.PRIVATE)


@pytest.mark.parametrize("pattern", ["/:section/*", "/docs/:page", "/docs", "/docs/", "/do*",
                                     "/DOCS/*", "/%64ocs/*", "/docs/old/*"])
def test_an_earlier_rule_that_could_match_counts(tmp_path, pattern):
    toml = f'[[redirects]]\n  from = "{pattern}"\n  to = "/x"\n  status = 301\n\n' + GOOD
    found = fails(site(tmp_path, toml, folders=("docs",)))
    assert any("read before any rule that hides /docs/" in f for f in found), found


@pytest.mark.parametrize("pattern", ["/", "/about", "/assets/*", "/doc/*", "/docsx/*", "/a/docs/*"])
def test_an_earlier_rule_elsewhere_doesnt_count(tmp_path, pattern):
    toml = f'[[redirects]]\n  from = "{pattern}"\n  to = "/x"\n  status = 301\n\n' + GOOD
    assert fails(site(tmp_path, toml, folders=("docs",))) == []


@pytest.mark.parametrize("extra,word", [
    ('  conditions = {Country = ["US"]}\n', "conditions"),
    ('  conditions = {Language = ["en"]}\n', "conditions"),
    ('  query = {id = ":id"}\n', "query"),
    ('  signed = "API_SIGNATURE_TOKEN"\n', "signed"),
])
def test_a_404_rule_with_conditions_hides_only_from_some(tmp_path, extra, word):
    toml = GOOD.replace(rule("docs"), rule("docs", extra))
    found = fails(site(tmp_path, toml))
    assert any(f"has {word}" in f for f in found)


def test_conditions_in_the_redirects_file_count_too(tmp_path):
    root = site(tmp_path, toml=None, redirects="".join(
        f"/{f}/*  /404.html  404!  Country=us\n" for f in nr.PRIVATE))
    assert len([f for f in fails(root) if "has Country" in f]) == len(nr.PRIVATE)


@pytest.mark.parametrize("to", ["/docs/:splat", "/prototype/README.md", "/.github/x", "https://evil.test/",
                                "/:splat", "/*"])
def test_a_404_rule_must_show_a_plain_public_page(tmp_path, to):
    toml = GOOD.replace(rule("docs"), rule("docs", to=to))
    found = fails(site(tmp_path, toml))
    assert any("/docs/* shows" in f for f in found), found


@pytest.mark.parametrize("status", [200, 301, 302, 410])
def test_the_hiding_rule_must_answer_404(tmp_path, status):
    toml = GOOD.replace(rule("docs"), rule("docs", status=status))
    assert any(f"answers {status}, not 404" in f for f in fails(site(tmp_path, toml)))


@pytest.mark.parametrize("folder", nr.PRIVATE)
def test_a_deleted_rule_fails(tmp_path, folder):
    toml = GOOD.replace(rule(folder), "")
    found = fails(site(tmp_path, toml))
    assert any(f"nothing hides /{folder}/" in f for f in found)


def test_no_netlify_toml_at_all_fails_for_every_private_folder(tmp_path):
    assert len([f for f in fails(site(tmp_path, toml=None)) if "nothing hides" in f]) == len(nr.PRIVATE)


def test_only_private_folders_that_exist_are_required(tmp_path):
    root = site(tmp_path, toml='[build]\n  publish = "."\n\n' + rule("docs"), folders=("docs",))
    assert fails(root) == []


def test_a_broken_netlify_toml_fails_instead_of_crashing(tmp_path):
    root = site(tmp_path, toml='[[redirects]]\n  from = "/docs/*\n')
    found = site_check_fails(root)
    assert any("doesn't parse" in f for f in found)
    assert sc.hidden_prefixes(root) == []


@pytest.mark.parametrize("bad", ['  status = "404"\n', '  force = "true"\n', "  status = true\n"])
def test_wrong_types_fail(tmp_path, bad):
    text = f'[[redirects]]\n  from = "/docs/*"\n  to = "/404.html"\n{bad}'
    if "status" not in bad:
        text += "  status = 404\n"
    if "force" not in bad:
        text += "  force = true\n"
    found = fails(site(tmp_path, text, folders=("docs",)))
    assert any("must be" in f for f in found), found


def test_a_redirects_line_without_a_target_fails(tmp_path):
    root = site(tmp_path, redirects="/docs/*\n")
    assert any("no target" in f for f in fails(root))


def test_redirects_file_rules_that_hide_correctly_count(tmp_path):
    root = site(tmp_path, toml=None, redirects="# private\n" + "".join(
        f"/{f}/*   /404.html   404!\n" for f in nr.PRIVATE))
    assert fails(root) == []
    assert sorted(nr.hidden_prefixes(root)) == sorted(f"/{f}/" for f in nr.PRIVATE)


def test_redirects_file_404_without_bang_isnt_forced(tmp_path):
    root = site(tmp_path, toml=None, redirects="/docs/* /404.html 404\n", folders=("docs",))
    assert any("no force = true" in f for f in fails(root))


def test_other_forced_404_folders_still_count_as_hidden(tmp_path):
    root = site(tmp_path, toml=GOOD + rule("drafts"))
    (root / "drafts").mkdir()
    (root / "drafts" / "x.html").write_text("<!doctype html><html><body>x</body></html>")
    assert "/drafts/" in sc.hidden_prefixes(root)
    assert "drafts/x.html" not in sc._list_pages(root, sc.hidden_prefixes(root))


def test_a_folder_not_really_hidden_is_listed_as_pages(tmp_path):
    toml = GOOD.replace(rule("docs"), rule("docs", force=False))
    root = site(tmp_path, toml)
    (root / "docs" / "page.html").write_text("<!doctype html><html><body>x</body></html>")
    assert "docs/page.html" in sc._list_pages(root, sc.hidden_prefixes(root))


# ---------------------------------------------------------------- headers, publish, contexts

@pytest.mark.parametrize("name", ["Strict-Transport-Security", "strict-transport-security",
                                  "Content-Security-Policy", "Referrer-Policy", "X-Frame-Options",
                                  "X-Content-Type-Options", "Permissions-Policy"])
def test_security_headers_in_netlify_toml_fail(tmp_path, name):
    toml = GOOD + f'[[headers]]\n  for = "/old"\n  [headers.values]\n    "{name}" = "x"\n'
    found = site_check_fails(site(tmp_path, toml))
    assert any(f"sets {name}" in f and "live in _headers only" in f for f in found)


def test_other_headers_in_netlify_toml_are_fine(tmp_path):
    toml = GOOD + '[[headers]]\n  for = "/assets/*"\n  [headers.values]\n    Cache-Control = "max-age=60"\n'
    assert fails(site(tmp_path, toml)) == []


@pytest.mark.parametrize("publish,ok", [(".", True), ("./", True), ("site", False), ("dist/", False)])
def test_publish_must_be_the_root(tmp_path, publish, ok):
    toml = GOOD.replace('publish = "."', f'publish = "{publish}"')
    assert (fails(site(tmp_path, toml)) == []) is ok


@pytest.mark.parametrize("key,value", [("publish", '"dist"'), ("edge_functions", '"x"')])
def test_a_context_may_not_change_what_is_checked(tmp_path, key, value):
    toml = GOOD + f"[context.production]\n  {key} = {value}\n"
    assert any("[context.production] changes" in f for f in fails(site(tmp_path, toml)))


def test_a_context_redirects_list_fails(tmp_path):
    toml = GOOD + '[[context.deploy-preview.redirects]]\n  from = "/docs/*"\n  to = "/docs/:splat"\n'
    assert any("[context.deploy-preview] changes redirects" in f for f in fails(site(tmp_path, toml)))


def test_a_context_with_only_an_environment_is_fine(tmp_path):
    toml = GOOD + '[context.production.environment]\n  FOO = "1"\n'
    assert fails(site(tmp_path, toml)) == []


def test_edge_functions_fail(tmp_path):
    root = site(tmp_path)
    (root / "netlify" / "edge-functions").mkdir(parents=True)
    assert any("edge functions" in f for f in fails(root))
    root2 = site(tmp_path / "b", GOOD + '[[edge_functions]]\n  path = "/*"\n  function = "x"\n')
    assert any("edge functions" in f for f in fails(root2))


# ---------------------------------------------------------------- matching on its own

@pytest.mark.parametrize("pattern,folder,expected", [
    ("/*", "docs", True), ("/docs/*", "docs", True), ("/docs", "docs", True),
    ("/:a/*", "docs", True), ("/:a", "docs", True), ("/", "docs", False),
    ("/about", "docs", False), ("/a/b/*", "a", True), ("/a/*", "a/b", True),
    ("/a/c/*", "a/b", False), ("https://x.test/docs/*", "docs", True),
])
def test_could_match_inside(pattern, folder, expected):
    assert nr.could_match_inside(pattern, folder) is expected


def test_strict_matching_is_case_sensitive_like_netlify():
    assert nr.could_match_inside("/DOCS/*", "docs", loose=False) is False
    assert nr.could_match_inside("/DOCS/*", "docs") is True


# ---------------------------------------------------------------- live check samples

def test_live_check_samples_a_private_folder_even_when_its_rule_is_broken(tmp_path):
    toml = GOOD.replace(rule("docs"), rule("docs", force=False))
    root = site(tmp_path, toml)
    (root / "_headers").write_text((REPO / "_headers").read_text(encoding="utf-8"))
    asked = []

    def fetch(url):
        asked.append(url)
        return None

    sc.live_check("https://example.test", root=root, fetch=fetch)
    assert any("/docs/secret.md" in u for u in asked)


# ---------------------------------------------------------------- the command

def test_the_command_runs_on_plain_python():
    out = subprocess.run([sys.executable, "-S", "-m", "app.netlify_rules"], cwd=PROTO,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stdout + out.stderr
    assert nr.RULE in out.stdout and "FAIL" not in out.stdout


def test_the_command_fails_on_a_bad_site(tmp_path):
    root = site(tmp_path, toml=None)
    out = subprocess.run([sys.executable, "-S", "-m", "app.netlify_rules", "--root", str(root)],
                         cwd=PROTO, capture_output=True, text=True, timeout=60)
    assert out.returncode == 1 and "FAIL" in out.stdout


def test_standard_library_only():
    text = (PROTO / "app" / "netlify_rules.py").read_text(encoding="utf-8")
    imports = {line.split()[1].split(".")[0] for line in text.splitlines()
               if line.startswith(("import ", "from "))}
    assert imports <= {"__future__", "argparse", "re", "sys", "tomllib", "urllib", "dataclasses",
                       "pathlib", "app"}
