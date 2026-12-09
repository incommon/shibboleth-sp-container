"""Hub metadata-helper checks: baked LocalDynamic + opt-in InCommon MDQ.

See docs/metadata-helpers.md. Static checks inspect the built image; runtime
checks boot the Hub (default and INCOMMON_MDQ=true) and confirm it loads the
resulting metadata-providers.xml (the Agent Status handler only goes OK once the
Hub is up) with the expected providers.
"""

from __future__ import annotations

import subprocess
import time

import pytest

from conftest import BOOT_TIMEOUT, STATUS_URL

pytestmark = pytest.mark.container

MP = "/opt/shibboleth-idp/conf/metadata-providers.xml"


def _run(cmd, **kwargs):
    kwargs.setdefault("text", True)
    kwargs.setdefault("capture_output", True)
    return subprocess.run(cmd, **kwargs)


# ---- static: baked image ----------------------------------------------------
def test_localdynamic_baked(image_under_test):
    cp = _run(["docker", "run", "--rm", "--entrypoint", "cat", image_under_test, MP])
    assert cp.returncode == 0, f"metadata-providers.xml missing:\n{cp.stderr}"
    assert 'xsi:type="LocalDynamicMetadataProvider"' in cp.stdout
    assert 'sourceDirectory="%{idp.home}/metadata/dynamic"' in cp.stdout
    # MDQ is NOT baked in -- it is injected only when INCOMMON_MDQ is set. Match the
    # real element/URL, not the bare type name (which also appears in a comment).
    assert 'xsi:type="DynamicHTTPMetadataProvider"' not in cp.stdout
    assert "mdq.incommon.org" not in cp.stdout
    # the injection marker is present in the baked file.
    assert "@INCOMMON_MDQ@" in cp.stdout


def test_dynamic_dir_present(image_under_test):
    cp = _run(["docker", "run", "--rm", "--entrypoint", "sh", image_under_test,
               "-c", "test -d /opt/shibboleth-idp/metadata/dynamic && echo OK"])
    assert "OK" in cp.stdout, f"dynamic dir missing:\n{cp.stdout}{cp.stderr}"


def test_mdq_cert_present(image_under_test):
    cp = _run(["docker", "run", "--rm", "--entrypoint", "sh", image_under_test,
               "-c", "test -f /opt/shibboleth-idp/credentials/inc-md-cert-mdq.pem && echo OK"])
    assert "OK" in cp.stdout, f"MDQ cert missing:\n{cp.stdout}{cp.stderr}"


# ---- runtime: default mode (no env) -----------------------------------------
def test_default_mode_no_mdq(running_sp):
    """Default boot: LocalDynamic active, no MDQ, marker stripped; Hub up (running_sp = Status OK)."""
    cp = _run(["docker", "exec", running_sp, "cat", MP])
    assert cp.returncode == 0
    assert "LocalDynamicMetadataProvider" in cp.stdout
    # the real MDQ element/URL must be absent (the bare type name is in a comment)
    assert 'xsi:type="DynamicHTTPMetadataProvider"' not in cp.stdout
    assert "mdq.incommon.org" not in cp.stdout
    assert "@INCOMMON_MDQ@" not in cp.stdout  # marker stripped at boot


# ---- runtime: INCOMMON_MDQ=true ---------------------------------------------
@pytest.fixture(scope="module")
def mdq_sp(image_under_test):
    """Boot with INCOMMON_MDQ=true; ready when the Agent Status handler is OK
    (which only happens once the Hub has loaded the injected metadata config)."""
    cp = _run(["docker", "run", "-d", "-e", "INCOMMON_MDQ=true", image_under_test])
    if cp.returncode != 0:
        pytest.fail(f"could not start with INCOMMON_MDQ=true:\n{cp.stderr}")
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
            logs = _run(["docker", "logs", "--tail", "150", cid]).stdout
            pytest.fail(f"Status not OK within {BOOT_TIMEOUT}s with INCOMMON_MDQ=true\n{logs}")
        yield cid
    finally:
        _run(["docker", "kill", cid])
        _run(["docker", "rm", "-f", cid])


def test_mdq_injected_and_hub_boots(mdq_sp):
    cp = _run(["docker", "exec", mdq_sp, "cat", MP])
    assert cp.returncode == 0
    assert 'xsi:type="DynamicHTTPMetadataProvider"' in cp.stdout, "MDQ provider not injected"
    assert "https://mdq.incommon.org/" in cp.stdout
    assert "LocalDynamicMetadataProvider" in cp.stdout  # both providers present
    assert "@INCOMMON_MDQ@" not in cp.stdout  # marker replaced
