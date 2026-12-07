"""Container-level checks for the SP4 all-in-one Agent+Hub image.

No federation; these only need the built image. The full SAML login e2e is a
separate test (Playwright + test-compose), added later.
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


# key files baked into the image (Agent module/config + inherited Hub tooling) -
def test_key_files_present(running_sp):
    expected = [
        "/usr/lib64/shibboleth-sp/mod_shib4.so",
        "/etc/shibboleth-sp/agent.ini",
        "/etc/httpd/conf.d/shib4.conf",
        "/opt/shibboleth-idp/bin/plugin.sh",
        "/usr/bin/java",
    ]
    cp = _run(["docker", "exec", running_sp, "find", *expected])
    assert cp.returncode == 0, f"a key file is missing:\n{cp.stdout}\n{cp.stderr}"


# the Hub plugins are installed into the inherited IdP -------------------------
def test_hub_plugins_installed(running_sp):
    cp = _run(["docker", "exec", running_sp, "/opt/shibboleth-idp/bin/plugin.sh", "-l"])
    out = cp.stdout + cp.stderr
    assert "net.shibboleth.plugin.shibd" in out, f"shibd plugin missing:\n{out}"
    assert "net.shibboleth.plugin.shibd.saml" in out, f"saml plugin missing:\n{out}"


# port 443 (the Agent) is listening ------------------------------------------
def test_port_443_listening(running_sp):
    cp = _run(
        ["docker", "exec", running_sp, "sh", "-c",
         "cat < /dev/null > /dev/tcp/127.0.0.1/443"]
    )
    assert cp.returncode == 0, "nothing listening on 443 inside the container"


# the Agent reached the co-located Hub (Status reports OK) --------------------
def test_agent_status_ok(running_sp):
    cp = _run(
        ["docker", "exec", running_sp, "curl", "-sk",
         "https://127.0.0.1/Shibboleth.sso/Status"]
    )
    assert cp.returncode == 0, "Status handler request failed"
    assert "<Status><OK/></Status>" in cp.stdout, f"Agent Status not OK:\n{cp.stdout}"
