"""Shared pytest fixtures for the 3.x shibboleth_sp (C++ SP) image.

Container-level checks only (no SAML federation): the ``running_sp`` fixture does
a bare ``docker run`` of the image under test and waits until shibd's Status
handler answers OK, then each test inspects the running container. This replaces
the old ``bats`` suite (tests/image.bats) with the same coverage, in pytest.

The image under test is named by ``SP_TEST_IMAGE`` (CI sets it to the freshly
built ``shibboleth_sp_<tag>``); it defaults to a local build tag so a bare
``pytest`` works after ``docker build``.
"""

from __future__ import annotations

import os
import subprocess
import time

import pytest

DEFAULT_IMAGE = "shibboleth_sp:3x-local"
IMAGE = os.environ.get("SP_TEST_IMAGE", DEFAULT_IMAGE)

# shibd + httpd come up under supervisord; give them room (slower under QEMU).
BOOT_TIMEOUT = int(os.environ.get("SP_BOOT_TIMEOUT", "180"))
STATUS_URL = "https://127.0.0.1/Shibboleth.sso/Status"


def _run(cmd, **kwargs):
    kwargs.setdefault("text", True)
    kwargs.setdefault("capture_output", True)
    return subprocess.run(cmd, **kwargs)


@pytest.fixture(scope="session")
def image_under_test():
    return IMAGE


@pytest.fixture(scope="session")
def running_sp(image_under_test):
    """One bare ``docker run`` of the image, ready once shibd's Status is OK."""
    cp = _run(["docker", "run", "-d", image_under_test])
    if cp.returncode != 0:
        pytest.fail(f"could not start {image_under_test}:\n{cp.stderr}")
    cid = cp.stdout.strip()
    try:
        deadline = time.time() + BOOT_TIMEOUT
        ready = False
        while time.time() < deadline:
            if _run(
                ["docker", "exec", cid, "curl", "-skf", "-o", "/dev/null", STATUS_URL]
            ).returncode == 0:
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
