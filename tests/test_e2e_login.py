"""End-to-end SAML login through a real headless browser.

    SP4 /secure  ->  IdP login (kwhite / password)  ->  attribute release
    ->  back to /secure, which must show (a) a live Shibboleth session and
    (b) a released attribute surfaced to the protected app.

What this proves: the all-in-one SP4 image's Agent + co-located Hub complete a
real SAML2 web-SSO against an external IdP -- the Agent builds the AuthnRequest,
the Hub consumes the (encrypted) assertion as a SAML SP, establishes a session,
and the released attributes are exported into the protected app's environment.

Attributes asserted: ``mail`` (kwhite@example.edu), ``givenName`` ("Karl") and
``sn`` ("White"). All three are emitted by the IdP, decoded by our Hub, and
surfaced to the app.

Delivering ``mail`` (and ``sn``) requires a Hub-side (inbound) attribute filter:
the base image ships the stock shib-idp example attribute-filter.xml whose only
``mail`` rule is gated on a metadata entity-attribute tag the fixture IdP does
not advertise, so with that filter ``mail`` is decoded but then dropped, while
``givenName`` survives only because it has no rule and
sp.saml.acceptUnfilteredAttributes=true lets unmentioned attributes through.
The test SP (test-compose/sp) therefore supplies its own attribute-filter.xml
permitting the attributes it consumes -- exactly what a real SP4 deployer does.

(``sn`` additionally required aligning the IdP fixture: its resolver originally
renamed LDAP ``sn`` to an internal id of ``surname``, which the stock transcoding
registry -- keyed on the internal id ``sn`` (urn:oid:2.5.4.4) -- had no rule for,
so it was never encoded. The resolver/filters now use the id ``sn`` throughout.)

Uses Playwright's bundled Chromium so the same test works on amd64 and arm64.
"""

from __future__ import annotations

import os

import pytest
from playwright.sync_api import TimeoutError as PWTimeout

pytestmark = pytest.mark.e2e

# The released attributes (name=value) the protected CGI must echo after login.
RELEASED_MAIL = "mail=kwhite@example.edu"
RELEASED_GIVENNAME = "givenName=Karl"
RELEASED_SN = "sn=White"
# Markers that a Shibboleth session was actually established by the Agent.
SESSION_MARKER = "AUTH_TYPE=shibboleth"
IDP_MARKER = "Shib_Identity_Provider=https://idp.example.edu/idp/shibboleth"


# pytest-playwright fixture overrides (session-scoped, matching the plugin) ----
@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    # The IdP and SP use self-signed certs; a stable desktop viewport too.
    return {
        **browser_context_args,
        "ignore_https_errors": True,
        "viewport": {"width": 1280, "height": 1024},
    }


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args):
    args = list(browser_type_launch_args.get("args", []))
    args.append("--disable-dev-shm-usage")
    # Chromium refuses to run as root with the sandbox on (CI containers).
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        args.append("--no-sandbox")
    return {**browser_type_launch_args, "args": args}


def test_saml_login_releases_attributes(page, sp_federation):
    page.set_default_timeout(20000)

    # Hit the SP's protected resource -> the Agent 302s to the IdP; the IdP's
    # client-storage page auto-submits (JS) to the username/password form.
    page.goto(sp_federation["sp_secure_url"], wait_until="domcontentloaded")
    page.wait_for_selector("input[name=j_username]", timeout=40000)
    page.fill("input[name=j_username]", "kwhite")
    page.fill("input[name=j_password]", "password")
    page.click("button[type=submit], input[type=submit]")

    # Advance through an optional attribute-release/consent page and the SAML
    # auto-POST form until the SP's protected page renders the attribute.
    for _ in range(6):
        try:
            page.wait_for_load_state("networkidle", timeout=10000)
        except PWTimeout:
            pass
        if RELEASED_MAIL in page.content():
            break
        if page.locator("input[name=j_password]").count():
            break  # bounced back to the login form -> auth failed
        advanced = False
        for sel in ("button[name=_eventId_proceed]", "button[type=submit]", "input[type=submit]"):
            loc = page.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.click()
                advanced = True
                break
        if not advanced:
            page.wait_for_timeout(1500)

    content = page.content()
    assert SESSION_MARKER in content and IDP_MARKER in content, (
        "SAML login did not establish a Shibboleth session at the SP. "
        f"Final URL: {page.url} — expected '{SESSION_MARKER}' and '{IDP_MARKER}' "
        "in the protected page."
    )
    for attr in (RELEASED_MAIL, RELEASED_GIVENNAME, RELEASED_SN):
        assert attr in content, (
            f"SAML login established a session but did not surface '{attr}' "
            f"to the protected app. Final URL: {page.url}."
        )
