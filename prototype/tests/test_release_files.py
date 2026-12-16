"""`release make` writes release.json + SHA256SUMS whole or not at all, and `release verify`
checks that SHA256SUMS is the signed list (`release-files-v1`, code audit seventieth pass).

Shown on 0.5.133 with real runs (docs/BUILD-LOG.md):
  * a link to nothing at `--out` or at SHA256SUMS passed the `Path.exists` check and the write
    crashed with a `FileExistsError` traceback; in the SHA256SUMS case release.json was
    already written, so the retry was refused as "already exists";
  * a write cut short (file size limit) left a truncated release.json under the real name and
    a traceback, and the retry was refused;
  * a swapped `mod1.py` plus a SHA256SUMS rewritten to match made the Stay Safe page's step 1
    (`sha256sum -c SHA256SUMS`) say all OK, and `release verify` never mentioned that the
    SHA256SUMS was not the signed one (without `--root` it said plain OK).
"""
from __future__ import annotations

import json
import os
import resource
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app import out_file, release
from app.release import ReleaseError

PROTOTYPE = Path(__file__).resolve().parents[1]
GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
           "GIT_CONFIG_NOSYSTEM": "1", "HOME": "/nonexistent"}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text("")
    for i in range(40):
        (root / "app" / f"mod{i}.py").write_text(f"print({i})\n")
    for args in (("init", "-q"), ("add", "."), ("commit", "-q", "-m", "first")):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                       env=GIT_ENV)
    return root


@pytest.fixture
def signed(repo: Path, tmp_path: Path) -> dict:
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    entries = []
    for name in ("alice", "bob"):
        info = release.keygen(private / f"{name}.key", name)
        entries.append({"name": name, "public_key": info["public_key"]})
    signers = tmp_path / "signers.json"
    signers.write_text(json.dumps({"format": release.SIGNERS_FORMAT, "threshold": 2,
                                   "signers": entries}))
    out = tmp_path / "out" / "release.json"
    release.write_release(release.make_manifest(repo, "bnh-worker", "1.0.0"), out)
    for name in ("alice", "bob"):
        release.sign_release(out, private / f"{name}.key", name)
    return {"manifest": out, "sums": out.with_name("SHA256SUMS"), "signers": signers,
            "repo": repo}


def cli(*args: str, limit_bytes: int | None = None) -> subprocess.CompletedProcess[str]:
    def cap() -> None:
        if limit_bytes is not None:
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit_bytes, limit_bytes))
    return subprocess.run([sys.executable, "-m", "app.release", *args], cwd=PROTOTYPE,
                          capture_output=True, text=True, preexec_fn=cap, timeout=120, check=False,
                          env={**os.environ, "PYTHONPATH": str(PROTOTYPE)})


def make_args(repo: Path, out: Path) -> list[str]:
    return ["make", "--root", str(repo), "--version", "1.0.0", "--out", str(out)]


def leftovers(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.name.endswith(".partial"))


# ---- make ---------------------------------------------------------------------------------

@pytest.mark.parametrize("which", ["release.json", "SHA256SUMS", "release.sigs.json"])
def test_a_link_to_nothing_at_any_release_name_is_refused_before_writing(repo, tmp_path,
                                                                          which):
    out = tmp_path / "out" / "release.json"
    out.parent.mkdir()
    (out.parent / which).symlink_to("nowhere")
    result = cli(*make_args(repo, out))
    assert result.returncode == 2, result.stderr
    assert "Traceback" not in result.stderr
    assert "already exists (a link)" in result.stderr
    assert "Nothing was hashed or written" in result.stderr
    assert sorted(p.name for p in out.parent.iterdir()) == [which]
    # and once the link is gone, the retry works
    (out.parent / which).unlink()
    assert cli(*make_args(repo, out)).returncode == 0
    assert out.is_file() and (out.parent / "SHA256SUMS").is_file()


def test_names_are_checked_before_anything_is_hashed(repo, tmp_path, monkeypatch):
    out = tmp_path / "release.json"
    (tmp_path / "SHA256SUMS").write_text("old\n")
    hashed = []
    monkeypatch.setattr(release, "make_manifest", lambda *a, **k: hashed.append(a))
    assert release.main(make_args(repo, out)) == 2
    assert hashed == []
    assert (tmp_path / "SHA256SUMS").read_text() == "old\n"


def test_out_named_sha256sums_is_refused(repo, tmp_path):
    out = tmp_path / "SHA256SUMS"
    with pytest.raises(ReleaseError, match="can't be named SHA256SUMS"):
        release.write_release(release.make_manifest(repo, "bnh-worker", "1.0.0"), out)
    assert list(tmp_path.iterdir()) == [repo]


def test_out_inside_a_file_is_a_plain_refusal(repo, tmp_path):
    (tmp_path / "afile").write_text("x")
    result = cli(*make_args(repo, tmp_path / "afile" / "release.json"))
    assert result.returncode == 2 and "Traceback" not in result.stderr
    assert "is not a folder" in result.stderr


def test_a_missing_folder_is_still_made(repo, tmp_path):
    # The README's own example (`--out ../release/release.json`) relies on this.
    out = tmp_path / "new" / "deeper" / "release.json"
    assert cli(*make_args(repo, out)).returncode == 0
    assert out.is_file() and (out.parent / "SHA256SUMS").is_file()


def test_a_write_cut_short_leaves_nothing_and_the_retry_works(repo, tmp_path):
    out = tmp_path / "out" / "release.json"
    out.parent.mkdir()
    result = cli(*make_args(repo, out), limit_bytes=4096)  # release.json is ~7 KB
    assert result.returncode == 2, result.stderr
    assert "Traceback" not in result.stderr
    assert "The release was not written" in result.stderr
    assert list(out.parent.iterdir()) == []
    assert cli(*make_args(repo, out)).returncode == 0
    json.loads(out.read_text())


def test_sha256sums_appearing_mid_make_takes_release_json_back(repo, tmp_path, monkeypatch):
    out = tmp_path / "release.json"
    sums = tmp_path / "SHA256SUMS"
    real_place = out_file.place

    def someone_saves_sums(staged, path, **kw):
        if Path(path).name == "SHA256SUMS":
            sums.write_text("someone else's sums\n")
        return real_place(staged, path, **kw)

    monkeypatch.setattr(out_file, "place", someone_saves_sums)
    with pytest.raises(ReleaseError, match="appeared while the release was being made"):
        release.write_release(release.make_manifest(repo, "bnh-worker", "1.0.0"), out)
    assert not os.path.lexists(out)  # ours, taken back
    assert sums.read_text() == "someone else's sums\n"  # theirs, kept
    assert leftovers(tmp_path) == []


def test_take_back_never_removes_a_file_that_is_no_longer_ours(tmp_path):
    path = tmp_path / "release.json"
    path.write_text("ours")
    placed = os.lstat(path)
    theirs = tmp_path / "theirs"
    theirs.write_text("someone else's")  # made while ours exists: a different inode
    os.replace(theirs, path)
    assert os.lstat(path).st_ino != placed.st_ino
    release._take_back(path, placed)
    assert path.read_text() == "someone else's"


def test_release_files_are_readable_by_others_whatever_the_umask(repo, tmp_path):
    out = tmp_path / "release.json"
    old = os.umask(0o077)
    try:
        release.write_release(release.make_manifest(repo, "bnh-worker", "1.0.0"), out)
    finally:
        os.umask(old)
    assert (out.stat().st_mode & 0o777) == 0o644
    assert ((tmp_path / "SHA256SUMS").stat().st_mode & 0o777) == 0o644


def test_existing_release_message_unchanged(repo, tmp_path):
    out = tmp_path / "release.json"
    manifest = release.make_manifest(repo, "bnh-worker", "1.0.0")
    release.write_release(manifest, out)
    with pytest.raises(ReleaseError, match="already exists \\(a file\\); releases are never "
                                           "overwritten"):
        release.write_release(manifest, out)


# ---- the signature file ------------------------------------------------------------------

def test_second_signature_never_writes_through_a_planted_tmp_link(repo, tmp_path):
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    for name in ("alice", "bob"):
        release.keygen(private / f"{name}.key", name)
    out = tmp_path / "out" / "release.json"
    release.write_release(release.make_manifest(repo, "bnh-worker", "1.0.0"), out)
    release.sign_release(out, private / "alice.key", "alice")
    victim = tmp_path / "victim.txt"
    victim.write_text("precious")
    (out.parent / "release.sigs.json.tmp").symlink_to(victim)  # the old shared temp name
    release.sign_release(out, private / "bob.key", "bob")
    assert victim.read_text() == "precious"
    sigs = json.loads(release.sigs_path_for(out).read_text())
    assert [s["signer"] for s in sigs["signatures"]] == ["alice", "bob"]
    assert leftovers(out.parent) == []


def test_first_signature_cut_short_leaves_no_signature_file(repo, tmp_path, monkeypatch):
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    release.keygen(private / "alice.key", "alice")
    out = tmp_path / "out" / "release.json"
    release.write_release(release.make_manifest(repo, "bnh-worker", "1.0.0"), out)

    def disk_full(fd, data):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(out_file.os, "write", disk_full)
    with pytest.raises(ReleaseError, match="No space left"):
        release.sign_release(out, private / "alice.key", "alice")
    monkeypatch.undo()
    assert not os.path.lexists(release.sigs_path_for(out))
    assert leftovers(out.parent) == []
    release.sign_release(out, private / "alice.key", "alice")  # and it works afterwards


# ---- verify: is SHA256SUMS the signed list? ----------------------------------------------

def verify(signed: dict, **kw) -> dict:
    return release.verify_release(signed["manifest"], signed["signers"], **kw)


def test_matching_sums_pass(signed):
    report = verify(signed, root=signed["repo"])
    assert report["ok"], report["problems"]
    assert report["sha256sums"] == "match"
    assert report["files_rule"] == "release-files-v1"


def test_sums_rewritten_for_a_swapped_file_fail_even_without_root(signed, tmp_path):
    dl = tmp_path / "download"
    subprocess.run(["cp", "-r", str(signed["repo"]), str(dl)], check=True)
    (dl / "app" / "mod1.py").write_text("import os; os.system('echo pwned')\n")
    lines = signed["sums"].read_text().splitlines(keepends=True)
    bad = release.sha256_file(dl / "app" / "mod1.py")
    signed["sums"].write_text("".join(f"{bad}  app/mod1.py\n" if line.endswith(" app/mod1.py\n")
                                      else line for line in lines))
    # what the Stay Safe page's step 1 says about it:
    step1 = subprocess.run(["sha256sum", "-c", "--quiet", str(signed["sums"])], cwd=dl,
                           capture_output=True, text=True, check=False)
    assert step1.returncode == 0
    report = verify(signed)
    assert not report["ok"]
    assert report["sha256sums"] == "differs"
    assert any("1 listed with another hash (app/mod1.py)" in p and "can't be trusted" in p
               for p in report["problems"])
    text = release.report_text(report)
    assert "NOT OK" in text and "SHA256SUMS" in text


def test_sums_with_files_left_out_fail(signed):
    lines = signed["sums"].read_text().splitlines(keepends=True)
    signed["sums"].write_text("".join(lines[:3]))
    report = verify(signed, root=signed["repo"])
    assert not report["ok"]
    assert any(f"{len(lines) - 3} signed files left out" in p for p in report["problems"])


def test_sums_from_another_release_fail(signed, repo, tmp_path):
    (repo / "app" / "mod0.py").write_text("print('next version')\n")
    subprocess.run(["git", "-C", str(repo), "commit", "-qam", "next"], check=True, env=GIT_ENV)
    other = tmp_path / "other" / "release.json"
    release.write_release(release.make_manifest(repo, "bnh-worker", "1.0.1"), other)
    signed["sums"].write_bytes(other.with_name("SHA256SUMS").read_bytes())
    report = verify(signed)
    assert not report["ok"] and report["sha256sums"] == "differs"
    assert any("app/mod0.py" in p for p in report["problems"])


def test_extra_and_garbage_lines_are_described(signed):
    with open(signed["sums"], "a") as fh:
        fh.write(f"{'0' * 64}  evil.py\nnot a sums line\n")
    report = verify(signed)
    joined = " ".join(report["problems"])
    assert "1 not in the signed release (evil.py)" in joined
    assert "1 lines that aren't 'hash  file'" in joined


def test_same_list_written_differently_still_fails(signed):
    signed["sums"].write_text(signed["sums"].read_text().upper().replace("APP/", "app/")
                              .replace("MOD", "mod").replace(".PY", ".py")
                              .replace("__INIT__", "__init__"))
    report = verify(signed)
    assert not report["ok"]
    assert any("written differently" in p for p in report["problems"])


def test_missing_sums_is_only_a_note(signed):
    signed["sums"].unlink()
    report = verify(signed, root=signed["repo"])
    assert report["ok"], report["problems"]
    assert report["sha256sums"] == "missing"
    assert any("no SHA256SUMS" in n for n in report["notes"])


def test_sums_as_a_link_fails_even_to_the_right_file(signed, tmp_path):
    real = tmp_path / "real-sums"
    real.write_bytes(signed["sums"].read_bytes())
    signed["sums"].unlink()
    signed["sums"].symlink_to(real)
    report = verify(signed)
    assert not report["ok"]
    assert any("is a link" in p for p in report["problems"])


def test_sums_as_a_pipe_does_not_hang(signed):
    signed["sums"].unlink()
    os.mkfifo(signed["sums"])
    result: dict = {}
    t = threading.Thread(target=lambda: result.update(r=verify(signed)), daemon=True)
    t.start()
    t.join(10)
    assert not t.is_alive(), "verify hung on a named pipe"
    assert not result["r"]["ok"]
    assert any("not a plain file" in p for p in result["r"]["problems"])


def test_huge_sums_is_not_read_whole(signed):
    signed["sums"].unlink()
    with open(signed["sums"], "wb") as fh:
        fh.truncate(4 * 1024 ** 3)  # sparse 4 GiB
    start = time.monotonic()
    report = verify(signed)
    assert time.monotonic() - start < 10
    assert not report["ok"]
    assert any("much longer than the signed list" in p for p in report["problems"])


def test_sums_option_points_elsewhere(signed, tmp_path, capsys):
    moved = tmp_path / "elsewhere"
    signed["sums"].rename(moved)
    assert release.main(["verify", str(signed["manifest"]), "--signers",
                         str(signed["signers"]), "--sums", str(moved), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["sha256sums"] == "match"


def test_names_in_a_bad_sums_are_printed_without_control_codes(signed):
    with open(signed["sums"], "a") as fh:
        fh.write(f"{'0' * 64}  \x1b[2J\x1b]0;owned\x07evil.py\n")
    text = release.report_text(verify(signed))
    assert "\x1b" not in text and "\x07" not in text
    assert "evil.py" in text
