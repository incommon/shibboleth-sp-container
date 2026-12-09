"""Agent-only / external-Hub mode (HUB_MODE=external) checks.

These assert that the co-located Hub (Tomcat) is suppressed when
HUB_MODE=external, while the Agent (httpd on 443) still runs, and that the
switch fails fast when no external Hub target is given. See
docs/agent-only-mode.md.
"""

from __future__ import annotations

import subprocess
import time

import pytest

from conftest import BOOT_TIMEOUT

pytestmark = pytest.mark.container

# An unreachable TEST-NET-2 address (RFC 5737) so nothing real is contacted; the
# Agent boots and serves 443 regardless of whether the Hub is reachable.
EXTERNAL_HUB_URL = "http://198.51.100.1:8080/idp/profile/sp/"


def _run(cmd, **kwargs):
    kwargs.setdefault("text", True)
    kwargs.setdefault("capture_output", True)
    return subprocess.run(cmd, **kwargs)


def _port_open(cid, port):
    return _run(
        ["docker", "exec", cid, "sh", "-c",
         f"cat < /dev/null > /dev/tcp/127.0.0.1/{port}"]
    ).returncode == 0


@pytest.fixture(scope="module")
def agent_only_sp(image_under_test):
    """Run the image in external-Hub mode; ready once httpd answers on 443.

    We can't wait on Shibboleth.sso/Status here (it needs a reachable Hub, and
    ours is deliberately unreachable), so readiness is 'port 443 listening'.
    """
    cp = _run([
        "docker", "run", "-d",
        "-e", "HUB_MODE=external",
        "-e", f"HUB_BASEURL={EXTERNAL_HUB_URL}",
        image_under_test,
    ])
    if cp.returncode != 0:
        pytest.fail(f"could not start {image_under_test} in external mode:\n{cp.stderr}")
    cid = cp.stdout.strip()
    try:
        deadline = time.time() + BOOT_TIMEOUT
        while time.time() < deadline:
            if _port_open(cid, 443):
                break
            time.sleep(3)
        else:
            logs = _run(["docker", "logs", "--tail", "120", cid]).stdout
            pytest.fail(f"httpd not listening on 443 within {BOOT_TIMEOUT}s\n{logs}")
        yield cid
    finally:
        _run(["docker", "kill", cid])
        _run(["docker", "rm", "-f", cid])


# the Agent (httpd) still runs on 443 -----------------------------------------
def test_agent_httpd_up(agent_only_sp):
    assert _port_open(agent_only_sp, 443), "Agent httpd not listening on 443"


# the co-located Hub (Tomcat) is suppressed -----------------------------------
def test_local_hub_disabled(agent_only_sp):
    assert not _port_open(agent_only_sp, 8080), (
        "Tomcat/Hub is listening on 8080, but HUB_MODE=external should disable it"
    )


# the toggle actually landed in the inherited supervisord config --------------
def test_tomcat_autostart_false(agent_only_sp):
    cp = _run([
        "docker", "exec", agent_only_sp, "sh", "-c",
        "sed -n '/^\\[program:tomcat\\]/,/^\\[/p' /etc/supervisor/supervisord.conf",
    ])
    assert "autostart=false" in cp.stdout, (
        f"tomcat autostart not false:\n{cp.stdout}\n{cp.stderr}"
    )


# external mode with no Hub target fails fast ---------------------------------
def test_external_mode_requires_hub_target(image_under_test):
    """HUB_MODE=external with no HUB_BASEURL (baked-default agent.ini) must exit."""
    cp = _run(["docker", "run", "--rm", "-e", "HUB_MODE=external", image_under_test])
    assert cp.returncode != 0, "expected non-zero exit when no external Hub target given"
    combined = cp.stdout + cp.stderr
    assert "HUB_MODE=external requires HUB_BASEURL" in combined, (
        f"missing fail-fast message:\n{combined}"
    )
