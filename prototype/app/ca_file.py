"""Who else can change the certificates an https connection trusts (`ca-file-v1`, code
audit ninety-sixth pass).

httpx, like curl and most HTTP libraries, trusts the certificate authorities in the file
named by `SSL_CERT_FILE` (or, when that is unset, the folder named by `SSL_CERT_DIR`)
*instead of* its built-in list. Company machines, conda and some lab setups set one for
everyone. The ninety-fifth pass (`proxy-env-v1`) asked which settings from the shell can
carry a request somewhere else; this pass asks the same of the setting that decides which
server counts as the real coordinator. Shown on 0.5.170 on this cloud machine, with a real
second account (`nobody`) and an impostor https server on 192.0.2.2 whose certificate was
signed by `nobody`'s own certificate authority:

    SSL_CERT_FILE=/tmp/shared-certs/corp-ca.pem      (folder 0777, file 0644 root's)
    OPERATOR_TOKEN=... python -m app.submit send --url https://192.0.2.2:48443 ...
        -> ConnectError (certificate not trusted: the right answer)

    nobody: cp corp+evil bundle to /tmp/shared-certs/.new; mv .new corp-ca.pem
    the same command again:
        impostor saw: POST /v1/jobs  X-Operator-Token: bnho_SECRET_operator_token

The file's own permissions were fine; the folder let another account swap the file. The
same swap lets it pose as the coordinator to `challenge_pool issue` (hidden tests *with
their answers*), `rehearsal --url`, a rig's worker (its one-time code and worker key, by
relaying to the real coordinator so the pinned key still matches) and `model_registry
download` (a different model file, when no `--expect-sha256` is given). And a
`SSL_CERT_FILE` naming a file that doesn't exist (a laptop moved off the company network)
crashed the worker with a traceback, even for the Quick start's plain http to this machine,
where certificates are never used.

The rule now, for the worker, every tool built on `OperatorClient` and model downloads:

  * **plain http** (this machine, or `--allow-plain-http`): certificate settings are not
    read at all; there is nothing to check, so a broken or unsafe one changes nothing;
  * **https**: the file `SSL_CERT_FILE` names (else each folder in `SSL_CERT_DIR`, split on
    `:` like OpenSSL does) is checked like `run-files-v1` checks llama-cli: the real file
    is a regular file belonging to this user or root that nobody else can change, and no
    folder from `/` down to it (as written and behind links) lets others add or swap
    files, except sticky ones like /tmp. A certificate *folder* must not let others add
    files even with the sticky bit (adding a new certificate is all it takes), and every
    certificate file OpenSSL would read from it (`<8 hex>.<n>` or `.r<n>`) is checked too.
    A problem stops the run before anything is sent, naming the variable and the fix
    ("Nothing was sent"); a file with no certificates in it is refused the same way.
  * with neither set, httpx's built-in list (certifi) is used, as before. For the worker
    and the coordinator, `code-files-v1` already checks that file with the rest of the
    Python packages.

The client is then given the checked list itself (an `ssl.SSLContext`), so what was checked
is what is used, whatever a future httpx does with the variables. Which variable wins
(`SSL_CERT_FILE` first) follows httpx 0.28, the locked version.

Honest limits: like `run-files-v1`, this guards against *other accounts* on the machine,
not against root or anything running as you. It can't tell a certificate authority you
chose on purpose (a company proxy's) from a bad one; it only makes sure nobody else changed
the list. `vuln_check`, `site_check` and `deps_check` talk to public sites with no secret
to lose and are not covered. Windows keeps permissions differently; there only the
"regular file" rule applies.

`keylog-v1` (code audit ninety-seventh pass, 0.5.173): Python's own
`ssl.create_default_context()` reads `SSLKEYLOGFILE` and appends every session's secrets
to the file it names (a debugging aid for Wireshark). Anyone who can read that file and
record the traffic can decrypt it. Shown on 0.5.172 on this machine: the `nobody` account
made `/tmp/.../tls-keys.log` (readable by it) beforehand, `SSLKEYLOGFILE` named it, and
`submit send` over checked https appended its secrets there; `nobody` then decrypted a
recording of the connection and read `X-Operator-Token: bnho_...`. The worker (its
one-time code and worker key), `challenge_pool issue` (hidden tests with their answers),
`rehearsal --url` and model downloads used the same contexts. Every context here is now
made by `client_context`, which sets everything `create_default_context` sets except the
key log, so this project's https never writes session keys anywhere; when the variable is
set, the worker and operator tools say so in one note (the variable's name, not its
value). Honest limit: with `https_proxy=https://...` (a proxy reached over TLS itself, rare)
httpx makes the outer tunnel's context on its own; the coordinator's traffic inside that
tunnel is still protected by `client_context`.
"""
from __future__ import annotations

import os
import re
import ssl
import stat
import sys
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

from . import run_files
from .env_file import _others, _ours, _shown

RULE = "ca-file-v1"

FILE_VAR = "SSL_CERT_FILE"
DIR_VAR = "SSL_CERT_DIR"

KEYLOG_RULE = "keylog-v1"
KEYLOG_VAR = "SSLKEYLOGFILE"

# OpenSSL only ever opens files named after a certificate's hash in a certificate folder:
# eight hex digits, a dot, then a number (certificates) or "r" and a number (revocations).
HASH_NAME_RE = re.compile(r"[0-9a-f]{8}\.r?[0-9]+")  # whole name: fullmatch

# A folder with more entries than this is not a certificate folder anyone meant.
MAX_DIR_ENTRIES = 20_000

_POSIX = os.name == "posix"


class CertFileError(ValueError):
    """The certificate list https would trust can't be used safely. Nothing was sent."""


def in_use(environ: Mapping[str, str] | None = None) -> tuple[str, str] | None:
    """(variable, value) that httpx would take trusted certificates from, or None for its
    built-in list. httpx 0.28: a non-empty SSL_CERT_FILE wins, then a non-empty
    SSL_CERT_DIR."""
    env = os.environ if environ is None else environ
    for name in (FILE_VAR, DIR_VAR):
        value = env.get(name, "")
        if value:
            return name, value
    return None


def _folder_problems(folder: Path) -> list[str]:
    """A certificate folder: belongs to this user or root, nobody else may add files to it
    (the sticky bit doesn't help: a *new* certificate is all it takes), the folders above
    it as in run-files-v1, and every file OpenSSL would read from it."""
    what = f"certificate folder named by {DIR_VAR}"
    try:
        info = os.stat(folder)
    except OSError as exc:
        return [f"the {what} ({_shown(folder)}) can't be checked ({exc.strerror or 'error'})"]
    if not stat.S_ISDIR(info.st_mode):
        return [f"the {what} ({_shown(folder)}) is not a folder"]
    if not _POSIX:
        return []
    found: list[str] = []
    if not _ours(info):
        found.append(f"the {what} ({_shown(folder)}) belongs to another user (uid "
                     f"{info.st_uid}), who can add certificates to it; use your own copy")
    elif _others(info, 0o222, folder):
        found.append(f"other users can add certificates to the {what} ({_shown(folder)}); "
                     f"run: chmod go-w {_shown(folder.resolve())}")
    for above in run_files._folders(folder):
        problem = run_files._folder_problem(above, what)
        if problem is not None:
            found.append(problem)
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name)
    except OSError as exc:
        found.append(f"the {what} ({_shown(folder)}) can't be listed "
                     f"({exc.strerror or 'error'})")
        return found
    if len(entries) > MAX_DIR_ENTRIES:
        found.append(f"the {what} ({_shown(folder)}) holds more than {MAX_DIR_ENTRIES:,} "
                     f"entries; point {DIR_VAR} at a real certificate folder")
        return found
    for entry in entries:
        if not HASH_NAME_RE.fullmatch(entry.name):
            continue  # OpenSSL never opens it
        path = Path(entry.path)
        if entry.is_symlink() and not os.path.exists(path):
            # A link to nothing is skipped by OpenSSL; it only matters if someone else
            # could create what it points at.
            for above in run_files._folders(Path(os.path.realpath(path))):
                problem = run_files._folder_problem(above, "certificate file")
                if problem is not None:
                    found.append(problem)
            continue
        if entry.is_dir():
            continue
        found.extend(run_files.problems(path, "certificate file"))
    return found


def problems(environ: Mapping[str, str] | None = None) -> list[str]:
    """Every problem with the certificate list https would trust (empty when it is safe,
    or when the built-in list is used)."""
    chosen = in_use(environ)
    if chosen is None:
        return []
    name, value = chosen
    if name == FILE_VAR:
        return list(dict.fromkeys(
            run_files.problems(value, f"certificate file named by {FILE_VAR}")))
    found: list[str] = []
    for part in value.split(":"):
        if part:
            found.extend(_folder_problems(Path(part)))
    return list(dict.fromkeys(found))


def reason(name: str, found: list[str]) -> str:
    """One paragraph: what the variable does, every problem, the way out."""
    return (f"{RULE}: {name} names the certificates this run trusts for https, and they "
            f"can't be trusted: " + "; ".join(found) + f". Anyone who can change that list "
            f"can pose as the coordinator and read what is sent to it. Fix it, or unset "
            f"{name} to use the built-in list. Nothing was sent.")


def uses_certificates(url: str) -> bool:
    return urlsplit(url).scheme.lower() == "https"


def client_context(cafile: str | None = None, capath: str | None = None) -> ssl.SSLContext:
    """What `ssl.create_default_context(cafile=..., capath=...)` makes for a client, minus
    the key log (`keylog-v1`): that function reads SSLKEYLOGFILE and appends every
    session's secrets to the file it names, so it is never called here. The same
    certificate and host-name checks, flags and protocol limits; a test compares the two
    on whichever Python runs it."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.check_hostname = True
    if sys.version_info >= (3, 13):  # what 3.13's create_default_context added
        ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN | ssl.VERIFY_X509_STRICT
    ctx.load_verify_locations(cafile=cafile, capath=capath)
    return ctx


def keylog_note(url: str, environ: Mapping[str, str] | None = None) -> str | None:
    """One line for stderr when SSLKEYLOGFILE is set and `url` is https, else None. Names
    the variable, never its value."""
    env = os.environ if environ is None else environ
    if not uses_certificates(url) or not env.get(KEYLOG_VAR):
        return None
    return (f"Note ({KEYLOG_RULE}): {KEYLOG_VAR} is set, but this run never writes its "
            f"https session keys to a file (anyone who can read that file could decrypt "
            f"the traffic, token and keys included).")


def _built_in() -> ssl.SSLContext:
    import certifi  # httpx's own dependency, locked with it
    return client_context(cafile=certifi.where())


def tls_context(url: str, environ: Mapping[str, str] | None = None) -> ssl.SSLContext:
    """The `verify=` for an httpx client that talks to `url`, after the checks above.
    Raises CertFileError (one paragraph, nothing sent) when https would trust a list other
    accounts can change, or one that can't be loaded."""
    if not uses_certificates(url):
        # Plain http never checks a certificate. Not reading the settings means a missing
        # or unsafe one can't stop a run that never uses it.
        return _built_in()
    chosen = in_use(environ)
    if chosen is None:
        return _built_in()
    name, value = chosen
    parts = [value] if name == FILE_VAR else [p for p in value.split(":") if p]
    missing = [p for p in parts if not os.path.lexists(p)]
    if missing:
        raise CertFileError(f"{RULE}: {name} names {_shown(missing[0])}, which doesn't "
                            f"exist, so https can't check any certificate; fix it, or "
                            f"unset {name} to use the built-in list. Nothing was sent.")
    found = problems(environ)
    if found:
        raise CertFileError(reason(name, found))
    try:
        if name == FILE_VAR:
            return client_context(cafile=value)
        return client_context(capath=value)
    except OSError as exc:  # ssl.SSLError (no certificates in it) is an OSError too
        detail = getattr(exc, "reason", None) or exc.strerror or type(exc).__name__
        raise CertFileError(f"{RULE}: {name} names certificates that can't be loaded "
                            f"({_shown(str(detail))}); fix it, or unset {name} to use the "
                            f"built-in list. Nothing was sent.") from None


def check(url: str, environ: Mapping[str, str] | None = None) -> None:
    """Raise CertFileError when `tls_context(url)` would; return None otherwise."""
    tls_context(url, environ)


def main(argv: list[str] | None = None) -> int:
    """`python -m app.ca_file`: check this shell's certificate setting on its own, the
    same way an https run would, without sending anything. CI runs it after closing the
    runner's system certificates (GitHub's image leaves /usr/share open to others)."""
    import argparse
    parser = argparse.ArgumentParser(
        prog="python -m app.ca_file",
        description=f"Check that no other account on this machine can change the "
                    f"certificates https would trust ({FILE_VAR} or {DIR_VAR}; {RULE}).")
    parser.parse_args(argv)
    chosen = in_use()
    if chosen is None:
        print(f"OK ({RULE}): neither {FILE_VAR} nor {DIR_VAR} is set; https uses the "
              f"built-in list.")
        return 0
    name, value = chosen
    found = problems()
    if found:
        print(f"{len(found)} problem(s) ({RULE}):\n{reason(name, found)}")
        return 1
    print(f"OK ({RULE}): no other account can change the certificates {name} names "
          f"({_shown(value)}).")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
