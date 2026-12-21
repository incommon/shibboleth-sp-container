# =============================================================================
# Shibboleth SP 4.x "all-in-one" Agent + Hub container
# -----------------------------------------------------------------------------
# Successor to the 3.x i2incommon/shibboleth_sp base image. Preserves the
# downstream drop-in pattern:
#
#       FROM i2incommon/shibboleth_sp:<this-branch>
#
# ...but "the SP" is now an SP4 *Agent* (Apache mod_shib4) PLUS a co-located
# *Hub* (Shibboleth IdP 5.3 + the net.shibboleth.plugin.shibd* plugins),
# talking to each other over the loopback interface.
#
# Built FROM the maintained i2incommon/shib-idp image so the Hub side (JVM,
# Tomcat, IdP 5.3, plugin.sh, supervisord, TIER plumbing, OS/CVE patching) is
# INHERITED rather than reinvented. We add only: the Apache Agent, the Hub
# plugins, and the wiring between them.
#
# STATUS: GA. Builds the released Shibboleth SP Agent 4.0.0 RPM plus the released
# SAML Hub 1.0.0 IdP plugins (net.shibboleth.plugin.shibd[.saml]). The branch name
# is the published Docker Hub tag.
# =============================================================================

# The shib-idp image is tagged by its (sanitized) BRANCH NAME, not a version
# string. Point this at whatever shib-idp release tag is actually published
# (e.g. today's branch build i2incommon/shib-idp:ghec-migration-rocky10, or a
# release branch i2incommon/shib-idp:5.3.0_20261202_rocky10_multiarch).
# Override at build time with:  --build-arg IDP_BASE=...
ARG IDP_BASE=i2incommon/shib-idp:5.3.0_20261202_rocky10_multiarch
FROM --platform=$TARGETPLATFORM ${IDP_BASE}

ARG maintainer=i2incommon
ARG imagename=shibboleth_sp
# SP4 Agent product version (Apache module / RPM) and the "SAML Hub" IdP plugin
# version. Both are pinned for reproducible builds: the Agent via the RPM version
# here, the Hub plugins via versioned tarball URLs in section 2.
ARG AGENT_VERSION=4.0.0
ARG HUB_PLUGIN_VERSION=1.0.0
ARG TIERVERSION=20261221_rocky10_multiarch

LABEL Vendor="Internet2" \
      ImageType="Shibboleth SP4 Agent+Hub (all-in-one)" \
      ImageName=$imagename \
      ImageOS=rocky10 \
      Version=$AGENT_VERSION

# -----------------------------------------------------------------------------
# 1. Shibboleth SP4 Agent (Apache side)
#    The official shibboleth-sp RPM integrates with the OS stock httpd. It is a
#    DIFFERENT package from the 3.x "shibboleth" (and will not upgrade it) and
#    installs:
#       - mod_shib4.so  -> /usr/lib64/shibboleth-sp
#       - config        -> /etc/shibboleth-sp   (agent.ini, handlers.ini)
#       - apache conf   -> /etc/httpd/conf.d/shib4.conf
#    Reuses the existing rockylinux10 mirrorlist repo file from the 3.x tree.
#    Pinned to the GA RPM via AGENT_VERSION (shibboleth-sp-4.0.0), published for
#    el9 + el10 on both x86_64 and aarch64.
# -----------------------------------------------------------------------------
COPY container_files/shibboleth/shibboleth.repo /etc/yum.repos.d/security:shibboleth.repo
# diffutils provides `cmp`, used by sp4-entrypoint.sh's overlay-wins guard. It is
# NOT present on the minimal Rocky 9 base (and only incidentally on Rocky 10), so
# install it explicitly on both for deterministic behavior.
RUN dnf -y --nobest install httpd mod_ssl openssl diffutils \
    && dnf -y install shibboleth-sp-${AGENT_VERSION} \
    && dnf clean all

# Self-signed cert for httpd's TLS vhost (the base image only had a Tomcat cert).
# Downstream images are expected to replace this with a real cert.
RUN openssl req -new -nodes -newkey rsa:2048 -subj "/commonName=localhost.localdomain" \
        -batch -keyout /etc/pki/tls/private/localhost.key -out /tmp/localhost.csr \
    && openssl x509 -req -days 1825 -in /tmp/localhost.csr \
        -signkey /etc/pki/tls/private/localhost.key -out /etc/pki/tls/certs/localhost.crt \
    && rm -f /tmp/localhost.csr

# httpd config: our TLS vhost (overwrites the stock mod_ssl ssl.conf so there is
# only one :443 vhost), the TIER env/logging confs (reused from the 3.x tree,
# routing httpd logs to /tmp/logpipe), and an example protected location.
COPY container_files/httpd/ssl.conf              /etc/httpd/conf.d/ssl.conf
COPY container_files/httpd/09_i2inc_env.conf     /etc/httpd/conf.d/
COPY container_files/httpd/09_i2inc_logging.conf /etc/httpd/conf.d/
COPY container_files/httpd/shib4-protect.conf    /etc/httpd/conf.d/
# Silence the stock access log (09_i2inc_logging.conf logs to /tmp/logpipe instead).
RUN sed -i '/^[[:space:]]*CustomLog/s/^/#/' /etc/httpd/conf/httpd.conf

# -----------------------------------------------------------------------------
# 2. Hub plugins (IdP side) -- the "SAML Hub"
#    Installed into the inherited IdP at /opt/shibboleth-idp -- the same place
#    the base image installs the nashorn plugin. These are RELEASED, signed IdP
#    plugins (SAML Hub, pinned to HUB_PLUGIN_VERSION). We install from the
#    versioned distribution tarball URL (`plugin.sh -i <url>`) rather than by
#    plugin ID (`-I <id>`), so a given image tag always resolves the SAME plugin
#    version instead of whatever is latest at build time -- matching how the Agent
#    RPM is pinned. plugin.sh verifies each distribution's GPG signature against a
#    truststore; for an unattended (--noPrompt) install the signing key must
#    already be trusted, so we point --truststore at the Shibboleth developer
#    keyring (PGP_KEYS) -- exactly how the base image installs nashorn. We rebuild
#    the war once, after both are in.
#       java-plugin-shibd       (net.shibboleth.plugin.shibd)      -> core Hub (required)
#       java-plugin-shibd-saml  (net.shibboleth.plugin.shibd.saml) -> SAML 2.0 support
#    (net.shibboleth.plugin.shibd.oidc, OIDC support, is not GA yet -- expected
#     ~Q1 2027; add a third plugin.sh -i line here when it ships if OIDC is needed.)
# -----------------------------------------------------------------------------
RUN curl -fsSL -o /opt/shibboleth-idp/credentials/PGP_KEYS https://shibboleth.net/downloads/PGP_KEYS \
    && mkdir -p /opt/shibboleth-idp/credentials/sp \
    && /opt/shibboleth-idp/bin/plugin.sh --noPrompt --noRebuild --truststore /opt/shibboleth-idp/credentials/PGP_KEYS -i https://shibboleth.net/downloads/identity-provider/plugins/shibd/${HUB_PLUGIN_VERSION}/java-plugin-shibd-${HUB_PLUGIN_VERSION}.tar.gz \
    && /opt/shibboleth-idp/bin/plugin.sh --noPrompt --noRebuild --truststore /opt/shibboleth-idp/credentials/PGP_KEYS -i https://shibboleth.net/downloads/identity-provider/plugins/shibd-saml/${HUB_PLUGIN_VERSION}/java-plugin-shibd-saml-${HUB_PLUGIN_VERSION}.tar.gz \
    && /opt/shibboleth-idp/bin/build.sh -q -Didp.target.dir=/opt/shibboleth-idp

# -----------------------------------------------------------------------------
# 2b. Hub metadata helpers (pre-wired in the Hub's metadata-providers.xml)
#   - LocalDynamic (always on): the Hub loads metadata on demand from
#     /opt/shibboleth-idp/metadata/dynamic. Deployers map one EntityDescriptor per
#     XML file into that dir at runtime (file name = lowercase hex SHA-1 of the
#     entityID + ".xml"; see the file header for the openssl one-liner).
#   - InCommon MDQ (opt-in): sp4-entrypoint.sh injects the InCommon
#     DynamicHTTPMetadataProvider at container start when INCOMMON_MDQ is set,
#     using the baked InCommon MDQ signing cert.
#   The baked file is saved as .default so the entrypoint leaves a downstream
#   overlay untouched (same guard as agent.ini).
# -----------------------------------------------------------------------------
COPY container_files/hub/metadata-providers.xml       /opt/shibboleth-idp/conf/metadata-providers.xml
COPY container_files/shibboleth/inc-md-cert-mdq.pem   /opt/shibboleth-idp/credentials/inc-md-cert-mdq.pem
RUN mkdir -p /opt/shibboleth-idp/metadata/dynamic \
    && cp /opt/shibboleth-idp/conf/metadata-providers.xml \
          /opt/shibboleth-idp/conf/.metadata-providers.xml.default

# -----------------------------------------------------------------------------
# 2c. Authorize the co-located Hub's "sealer" utility operation for Agents.
#   The Agent's default session cache is "cookie" (encrypted, stateless), which
#   delegates encrypt/decrypt to the Hub. These Hub utility operations are blocked
#   by default; authorize sealer globally so the cookie default works out of the
#   box. (For an EXTERNAL Hub, sp4-entrypoint.sh defaults sessions to filesystem,
#   since that Hub's authz is not ours to set.) See UtilityOperations.
# -----------------------------------------------------------------------------
RUN sed -i -E 's|^#?[[:space:]]*sp\.agent\.authz\.utilityOperations[[:space:]]*=.*|sp.agent.authz.utilityOperations = sealer|' \
        /opt/shibboleth-idp/conf/sp/sp.properties \
    && grep -q '^sp.agent.authz.utilityOperations = sealer' /opt/shibboleth-idp/conf/sp/sp.properties

# -----------------------------------------------------------------------------
# 3. Port split
#    Agent (httpd) owns 443 (public, browser-facing); Hub (Tomcat) moves to the
#    loopback at :8080 -- the Hub's own documented default. The agent reaches it
#    at http://127.0.0.1:8080/idp/profile/sp/ (set in agent.ini, step 4).
# -----------------------------------------------------------------------------
COPY container_files/tomcat/server-hub-loopback.xml /usr/local/tomcat/conf/server.xml

# -----------------------------------------------------------------------------
# 4. Supervise httpd alongside the inherited tomcat + cron.
# -----------------------------------------------------------------------------
COPY container_files/supervisord.d/10-httpd.ini /etc/supervisor/conf.d/

# -----------------------------------------------------------------------------
# 5. Agent config: baked defaults + optional env overrides
#    The image ships complete default config so it runs as-is (co-located
#    loopback Hub, no secret, example protected /secure). Downstream deployers
#    OVERLAY files -- COPY in a downstream Dockerfile, or bind-mount at runtime;
#    an overlaid file always wins. sp4-entrypoint.sh optionally tweaks a few
#    knobs from env (AGENT_ID, HUB_BASEURL, AGENT_AUTH_METHOD, SHIB_LOG_LEVEL,
#    SERVER_NAME), but ONLY while the baked defaults are unmodified, so it never
#    clobbers an overlaid file. A networked-Hub secret comes from an env var
#    (secretSourceType=Env) or a mount -- never baked into a layer.
# -----------------------------------------------------------------------------
COPY container_files/agent/agent.ini          /etc/shibboleth-sp/agent.ini
COPY container_files/httpd/00_servername.conf /etc/httpd/conf.d/00_servername.conf
RUN cp /etc/shibboleth-sp/agent.ini /etc/shibboleth-sp/.agent.ini.default
COPY container_files/bin/sp4-entrypoint.sh    /usr/local/bin/sp4-entrypoint.sh
RUN chmod +x /usr/local/bin/sp4-entrypoint.sh

EXPOSE 443

# Replace the base image's /idp/status healthcheck with the Agent's Status
# handler (which also pings the Hub). NOTE: this only goes green once a Hub is
# reachable -- in a build with no Hub wired yet, expect it to report the Hub as
# unreachable.
HEALTHCHECK --interval=1m --timeout=30s \
  CMD curl -k -f https://127.0.0.1/Shibboleth.sso/Status || exit 1

CMD ["/usr/local/bin/sp4-entrypoint.sh"]
