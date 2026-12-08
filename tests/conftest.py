"""Shared pytest fixtures for the shib-sp SP4 (Agent + co-located Hub) image.

Two kinds of test share this file:

* ``container`` tests (test_container.py) assert things about the built image
  directly; they use the ``running_sp`` fixture (one bare ``docker run``).

* the ``e2e`` test (test_e2e_login.py) drives a real SAML login through headless
  Chromium against the full SP4 + IdP + LDAP federation; it uses the
  ``sp_federation`` fixture (``docker compose up`` of test-compose/, with the
  ``sp`` service rebuilt FROM the image under test via the BASE_IMAGE arg).

The image under test is named by ``SP_TEST_IMAGE`` (CI sets it to the freshly
built ``shibboleth_sp_<tag>``); it defaults to a local build tag so a bare
``pytest`` works after ``docker build``.

Roles are SWAPPED vs the shib-idp repo (our image is the SP). To keep the Agent's
natural :443 URLs, the SP and IdP use SEPARATE loopback IPs, both on 443:
idp.example.edu -> 127.0.0.1, sptest.example.edu -> 127.0.0.2.
"""

from __future__ import annotations

import os
import socket
import subprocess
import time
from pathlib import Path

import pytest
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

REPO_ROOT = Path(__file__).resolve().parent.parent
TEST_COMPOSE_DIR = REPO_ROOT / "test-compose"

DEFAULT_IMAGE = "shibboleth_sp:sp4-local"
IMAGE = os.environ.get("SP_TEST_IMAGE", DEFAULT_IMAGE)

# The fixed login IdP the SP authenticates against. CI may point this at a
# just-built shib-idp image; otherwise the published release is used.
IDP_IMAGE = os.environ.get("IDP_IMAGE", "i2incommon/shib-idp:latest5")

# Compose derives built-image names as "<project>-<service>"; the project name
# defaults to the compose dir basename ("test-compose"). We pre-build to these
# exact tags (see _build_images) so `compose up --no-build` finds them.
COMPOSE_PROJECT = "test-compose"

IDP_HOST = "idp.example.edu"
SP_HOST = "sptest.example.edu"
IDP_STATUS_URL = f"https://{IDP_HOST}/idp/status"
SP_SECURE_URL = f"https://{SP_HOST}/secure/"

# IdP + Hub (Tomcat) are slow to come up; keep generous (larger under QEMU).
BOOT_TIMEOUT = int(os.environ.get("SP_BOOT_TIMEOUT", "300"))
STATUS_URL = "https://127.0.0.1/Shibboleth.sso/Status"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _run(cmd, **kwargs):
    kwargs.setdefault("text", True)
    kwargs.setdefault("capture_output", True)
    return subprocess.run(cmd, **kwargs)


def _compose(*args, check=True):
    """Invoke `docker compose` for the test-compose project (orchestration only).

    Images are built separately by _build_images() with plain `docker build`, and
    the stack is started with `up --no-build`, so this never drives a compose
    build. That keeps the harness working on any buildx version: `docker compose
    build` needs buildx >= 0.17, but plain `docker build` (and `up --no-build`)
    do not. SP_TEST_IMAGE/IDP_IMAGE are still passed so compose resolves the
    service image names consistently.
    """
    env = {**os.environ, "SP_TEST_IMAGE": IMAGE, "IDP_IMAGE": IDP_IMAGE}
    cp = _run(
        ["docker", "compose", "-f", "docker-compose.yml", *args],
        cwd=str(TEST_COMPOSE_DIR),
        env=env,
    )
    if check and cp.returncode != 0:
        raise RuntimeError(
            f"`docker compose {' '.join(args)}` failed ({cp.returncode}):\n"
            f"{cp.stdout}\n{cp.stderr}"
        )
    return cp


def _build_images():
    """Build the three service images with plain `docker build`.

    We build here (instead of `docker compose build`) because a current compose
    requires buildx >= 0.17 for its build path, while plain `docker build` works
    on every buildx. Images are tagged "<project>-<service>" so the subsequent
    `compose up --no-build` finds them. The build args MIRROR docker-compose.yml;
    keep the two in sync if either changes.
    """
    builds = [
        ["docker", "build", "-t", f"{COMPOSE_PROJECT}-data", "./data/"],
        [
            "docker", "build", "-t", f"{COMPOSE_PROJECT}-idp",
            "--build-arg", f"BASE_IMAGE={IDP_IMAGE}",
            "--build-arg", "TOMCFG=./container_files/config/tomcat",
            "--build-arg", "TOMCERT=./container_files/credentials/tomcat",
            "--build-arg", "TOMWWWROOT=./container_files/wwwroot",
            "--build-arg", "SHBCFG=./container_files/config/shib-idp/conf",
            "--build-arg", "SHBCREDS=./container_files/credentials/shib-idp",
            "--build-arg", "SHBVIEWS=./container_files/config/shib-idp/views",
            "--build-arg", "SHBMD=./container_files/config/shib-idp/metadata",
            "./idp/",
        ],
        [
            "docker", "build", "-t", f"{COMPOSE_PROJECT}-sp",
            "--build-arg", f"BASE_IMAGE={IMAGE}",
            "./sp/",
        ],
    ]
    for cmd in builds:
        cp = _run(cmd, cwd=str(TEST_COMPOSE_DIR))
        if cp.returncode != 0:
            raise RuntimeError(
                f"`{' '.join(cmd)}` failed ({cp.returncode}):\n"
                f"{cp.stdout}\n{cp.stderr}"
            )


def _wait_http(url, timeout, accept=lambda r: r.status_code < 500):
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        try:
            r = requests.get(url, verify=False, timeout=5, allow_redirects=True)
            if accept(r):
                return r
            last = f"HTTP {r.status_code}"
        except requests.RequestException as exc:
            last = str(exc)
        time.sleep(3)
    raise TimeoutError(f"{url} not ready within {timeout}s (last: {last})")


def _ensure_hosts():
    """Require idp.example.edu->127.0.0.1 and sptest.example.edu->127.0.0.2.

    CI adds these before pytest; if missing and we're root, add them, else fail
    with the fix.
    """
    want = {IDP_HOST: "127.0.0.1", SP_HOST: "127.0.0.2"}
    missing = []
    for host, ip in want.items():
        try:
            if socket.gethostbyname(host) != ip:
                missing.append((host, ip))
        except socket.gaierror:
            missing.append((host, ip))
    if not missing:
        return
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        with open("/etc/hosts", "a", encoding="utf-8") as fh:
            for host, ip in missing:
                fh.write(f"\n{ip} {host}\n")
        return
    raise RuntimeError(
        "These hostnames must resolve for the SAML flow: "
        + ", ".join(f"{ip} {h}" for h, ip in want.items())
        + ".  Add them to /etc/hosts."
    )


# --------------------------------------------------------------------------- #
# fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="session")
def image_under_test():
    return IMAGE


@pytest.fixture(scope="session")
def running_sp(image_under_test):
    """One bare `docker run` of the image, ready once the Status handler is OK."""
    cp = _run(["docker", "run", "-d", image_under_test])
    if cp.returncode != 0:
        pytest.fail(f"could not start {image_under_test}:\n{cp.stderr}")
    cid = cp.stdout.strip()
    try:
        deadline = time.time() + BOOT_TIMEOUT
        ready = False
        while time.time() < deadline:
            if _run(["docker", "exec", cid, "curl", "-skf", "-o", "/dev/null", STATUS_URL]).returncode == 0:
                ready = True
                break
            time.sleep(3)
        if not ready:
            logs = _run(["docker", "logs", "--tail", "120", cid]).stdout
            pytest.fail(f"{image_under_test} Status not OK within {BOOT_TIMEOUT}s\n{logs}")
        yield cid
    finally:
        _run(["docker", "kill", cid])
        _run(["docker", "rm", "-f", cid])


@pytest.fixture(scope="session")
def sp_federation(image_under_test):
    """Bring up the full SP4 + IdP + LDAP stack for the e2e login.

    The sp service is rebuilt FROM the image under test. Yields the URLs the
    browser drives; tears the stack (and the LDAP volume) down afterwards.
    """
    _ensure_hosts()
    _compose("down", "-v", check=False)  # clear any leftover stack first
    _build_images()                      # plain `docker build` (any buildx)
    _compose("up", "-d", "--no-build")
    try:
        _wait_http(IDP_STATUS_URL, BOOT_TIMEOUT)
        # SP is up once it answers at all (it 302s to the IdP when unauthenticated).
        _wait_http(SP_SECURE_URL, BOOT_TIMEOUT, accept=lambda r: True)
        yield {
            "idp_status_url": IDP_STATUS_URL,
            "sp_secure_url": SP_SECURE_URL,
            "idp_host": IDP_HOST,
            "sp_host": SP_HOST,
        }
    except Exception:
        logs = _compose("logs", "--no-color", check=False).stdout
        print("\n=== docker compose logs ===\n" + (logs or "")[-8000:])
        raise
    finally:
        _compose("down", "-v", check=False)
