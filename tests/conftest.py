"""Shared pytest fixtures for the shib-sp SP4 (Agent + co-located Hub) image.

Container checks (test_container.py) boot one ``docker run`` of the image under
test and assert the Agent is serving and has reached the co-located Hub. They use
the ``running_sp`` fixture.

The image under test is named by the ``SP_TEST_IMAGE`` env var (the CI workflow
sets it to the freshly-built ``shibboleth_sp_<tag>``); it defaults to a local
build tag so a bare ``pytest`` works after a ``docker build``.

Readiness is polled (Tomcat/Hub war deploy is ~30-60s, longer emulated) rather
than slept on. The full SAML login e2e (Playwright + test-compose) is added
separately.
"""

from __future__ import annotations

import os
import subprocess
import time

import pytest

DEFAULT_IMAGE = "shibboleth_sp:sp4-local"
IMAGE = os.environ.get("SP_TEST_IMAGE", DEFAULT_IMAGE)

# Agent (httpd) is up quickly, but /Shibboleth.sso/Status only reports OK once the
# Hub's Tomcat war has deployed and the Agent's remoting ping succeeds.
BOOT_TIMEOUT = int(os.environ.get("SP_BOOT_TIMEOUT", "240"))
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
    """One bare ``docker run`` of the image, ready once the Status handler is OK.

    Yields the container id; killed and removed afterwards.
    """
    cp = _run(["docker", "run", "-d", image_under_test])
    if cp.returncode != 0:
        pytest.fail(f"could not start {image_under_test}:\n{cp.stderr}")
    cid = cp.stdout.strip()

    try:
        deadline = time.time() + BOOT_TIMEOUT
        ready = False
        while time.time() < deadline:
            probe = _run(
                ["docker", "exec", cid, "curl", "-skf", "-o", "/dev/null", STATUS_URL]
            )
            if probe.returncode == 0:
                ready = True
                break
            time.sleep(3)
        if not ready:
            logs = _run(["docker", "logs", "--tail", "120", cid]).stdout
            pytest.fail(
                f"{image_under_test} Status handler not OK within {BOOT_TIMEOUT}s\n{logs}"
            )
        yield cid
    finally:
        _run(["docker", "kill", cid])
        _run(["docker", "rm", "-f", cid])
