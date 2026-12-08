"""Container-level checks for the 3.x shibboleth_sp (C++ SP) image.

No federation; these only need the built image. They replace the old bats suite
(tests/image.bats) with the same coverage -- shibd binary, the stock
/etc/shibboleth config (shibboleth2.xml, attribute-map.xml, InCommon cert) and
the startup script -- plus a running-shibd check (port 443 + Status reports OK),
which bats never did.
"""

from __future__ import annotations

import subprocess

import pytest

pytestmark = pytest.mark.container


def _run(cmd, **kwargs):
    kwargs.setdefault("text", True)
    kwargs.setdefault("capture_output", True)
    return subprocess.run(cmd, **kwargs)


# image present ---------------------------------------------------------------
def test_image_present(image_under_test):
    cp = _run(["docker", "image", "inspect", image_under_test])
    assert cp.returncode == 0, f"{image_under_test} not found:\n{cp.stderr}"


# key files baked into the image (shibd binary + stock /etc/shibboleth config) -
def test_key_files_present(running_sp):
    expected = [
        "/usr/sbin/shibd",
        "/etc/shibboleth",
        "/etc/shibboleth/shibboleth2.xml",
        "/etc/shibboleth/attribute-map.xml",
        "/etc/shibboleth/inc-md-cert.pem",
        "/usr/local/bin/startup.sh",
    ]
    cp = _run(["docker", "exec", running_sp, "find", *expected])
    assert cp.returncode == 0, f"a key file is missing:\n{cp.stdout}\n{cp.stderr}"


# port 443 (mod_shib behind httpd) is listening ------------------------------
def test_port_443_listening(running_sp):
    cp = _run(
        ["docker", "exec", running_sp, "sh", "-c",
         "cat < /dev/null > /dev/tcp/127.0.0.1/443"]
    )
    assert cp.returncode == 0, "nothing listening on 443 inside the container"


# shibd is running and healthy (Status handler reports OK) --------------------
def test_shibd_status_ok(running_sp):
    cp = _run(
        ["docker", "exec", running_sp, "curl", "-sk",
         "https://127.0.0.1/Shibboleth.sso/Status"]
    )
    assert cp.returncode == 0, "Status handler request failed"
    assert "<OK/>" in cp.stdout, f"shibd Status not OK:\n{cp.stdout}"
