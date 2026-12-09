# Shibboleth SP v4 container (Agent + Hub, all-in-one)

[![Build](https://github.com/incommon/shibboleth-sp-container/actions/workflows/build-push-dockerhub.yml/badge.svg)](https://github.com/incommon/shibboleth-sp-container/actions/workflows/build-push-dockerhub.yml)

Internet2 / InCommon upstream **Shibboleth Service Provider v4** container, published as
`i2incommon/shibboleth_sp`. It is the successor to the 3.x `shibboleth_sp` image and keeps the
same drop-in pattern — downstream application images start with
`FROM i2incommon/shibboleth_sp:<tag>` and inherit a working SP.

> ⚠️ **Pre-release — not for production yet.** The SP4 **Agent** is a release candidate (rc1), and the **Hub**
> plugins are still nightly SNAPSHOT builds. Use this for evaluation and migration prep, not
> to protect important resources. Tags/behavior will change.

## What's different in v4

Shibboleth SP v4 implements the old SP into two pieces:

- an **Agent** — a native Apache module (`mod_shib4`) that does no SAML itself, and
- a **Hub** — a set of Java plugins running inside a Shibboleth **IdP** that does the SAML/OIDC
  work the old `shibd` daemon used to do.

To preserve the "inherit a complete SP by `FROM`" model, **this image is an all-in-one**: it is
built `FROM i2incommon/shib-idp` and contains both the Agent (Apache `mod_shib4`) **and** a
co-located Hub (Shibboleth IdP 5.3 + the `net.shibboleth.plugin.shibd` / `.saml` plugins). The
Agent talks to the Hub over the loopback interface, so a container runs a complete SP on its own.

| | 3.x image | this v4 image |
|---|---|---|
| SAML engine | `shibd` (C++ daemon) | Hub = IdP 5.3 + `shibd` plugins (JVM/Tomcat) |
| Web module | `mod_shib` | `mod_shib4` |
| Main config | `shibboleth2.xml` | `agent.ini` (+ `handlers.ini`, `request-map.xml`) and the Hub's `conf/sp/*` |
| SP keys/entityID | supplied per downstream | live on the **Hub** side |
| Base OS | — | Rocky Linux 10, multi-arch (amd64 + arm64) |

## How it runs

- **httpd (Agent)** serves **443** (public); **Tomcat (Hub)** listens on **127.0.0.1:8080** (the
  Hub's default). The Agent reaches the Hub at `http://127.0.0.1:8080/idp/profile/sp/`.
- `supervisord` runs `tomcat`, `httpd`, and `cron`; all logs go to **stdout** (InCommon "TIER"
  format, tagged with the `ENV` / `USERTOKEN` env vars).
- **Healthcheck / status:** `curl -k https://localhost/Shibboleth.sso/Status` — reports `OK` once
  the Agent has reached the Hub.

## Quick start

```bash
docker run -d -p 443:443 i2incommon/shibboleth_sp:<tag>
# give Tomcat ~30s to deploy the Hub, then:
curl -k https://localhost/Shibboleth.sso/Status
# -> <StatusHandler>...<RemotingService><OK/></RemotingService><Status><OK/></Status></StatusHandler>
```

Out of the box it runs the loopback all-in-one with **no secrets and no mounts required**.

## Using it as a base for your application

The image is **files-first**: it ships complete, working defaults, and your downstream image
**overlays** whatever it needs by `COPY` (build time) or bind-mount (run time). An overlaid file
always wins. A few knobs can also be set from environment variables (see below) — but only while
the baked default file is unmodified, so env settings never clobber a file you supplied.

A minimal downstream `Dockerfile`:

```dockerfile
FROM i2incommon/shibboleth_sp:4.0.0rc1_12092026_rocky10_multiarch

# 1. Your application content (served behind the Agent)
COPY myapp/ /var/www/html/

# 2. Protect the path(s) your app lives under (see "Protecting your app")
COPY shib4-protect.conf /etc/httpd/conf.d/shib4-protect.conf

# 3. A real TLS cert for httpd on 443 (replace the built-in self-signed one)
COPY tls/server.crt /etc/pki/tls/certs/localhost.crt
COPY tls/server.key /etc/pki/tls/private/localhost.key

# 4. Your server name (or set it with the SERVER_NAME env var at run time)
#    and your Hub / SAML configuration (see "The Hub (SAML identity)")
```

What you will typically configure:

| Need | How |
|---|---|
| Server name (FQDN) | `SERVER_NAME` env var, **or** overlay `/etc/httpd/conf.d/00_servername.conf`, **or** set `ServerName` in your own vhost |
| TLS cert on 443 | replace `/etc/pki/tls/certs/localhost.crt` + `/etc/pki/tls/private/localhost.key` |
| Which paths require login | overlay `/etc/httpd/conf.d/shib4-protect.conf` (or add `<Location>` rules in your vhost) |
| SAML identity (entityID, keys, metadata, attributes) | the **Hub** side — `/opt/shibboleth-idp/conf/sp/*` and `/opt/shibboleth-idp/credentials/` |
| Log tags | `ENV` and `USERTOKEN` env vars |

### Optional environment variables

These tweak the common knobs **only when the baked `agent.ini` / `00_servername.conf` are
unmodified** (a file you overlay is left untouched):

| Variable | Default | Purpose |
|---|---|---|
| `HUB_MODE` | `local` | `local` runs the co-located Hub (Tomcat) on loopback:8080; `external` **disables** it so the image runs as a pure Agent against an external Hub (see below) |
| `AGENT_ID` | `localhost` | Agent identity presented to the Hub |
| `HUB_BASEURL` | `http://127.0.0.1:8080/idp/profile/sp/` | Hub remoting endpoint |
| `AGENT_AUTH_METHOD` | `none` | `none` for the loopback Hub; `basic` for a networked Hub |
| `AGENT_SECRET_ENV` | `AGENT_SECRET` | name of the env var holding the shared secret (networked Hub) |
| `HUB_CA_FILE` | — | PEM trust bundle for a networked Hub's TLS cert |
| `SHIB_LOG_LEVEL` | `INFO` | Agent log level |
| `SERVER_NAME` | `localhost` | httpd `ServerName` |
| `SESSION_CACHE` | `cookie` (local Hub) / `filesystem` (external Hub) | Agent session store: `cookie` (encrypted, stateless), `filesystem`, or `storage` (see [Sessions](#sessions)) |
| `INCOMMON_MDQ` | — | set truthy (`true`/`1`/`yes`/`on`) to pre-wire the InCommon MDQ metadata provider on the Hub (see [Metadata helpers](#metadata-helpers-localdynamic--incommon-mdq)) |
| `ENV`, `USERTOKEN` | `dev`, `nothing` | InCommon log-format tags |

### Protecting your app

`mod_shib4` and the `/Shibboleth.sso/*` handlers are already loaded (by the RPM's
`/etc/httpd/conf.d/shib4.conf`). To require a login for a path, give it `AuthType shibboleth`,
force a session, and require a valid session:

```apache
<Location /secure>
    AuthType shibboleth
    ShibRequestSetting requireSession 1
    require shib-session
</Location>
```

(Use `require shib-session` for "any valid session"; `ShibCompatValidUser` is `Off` by default,
so `require valid-user` would need extra configuration. The image ships this example as
`shib4-protect.conf` for you to overlay.)

### The Hub (SAML identity)

Because the Hub is a Shibboleth IdP, the SAML identity lives on that side:

- `/opt/shibboleth-idp/conf/sp/` — `sp.properties`, `agents.xml`, `credentials.xml`, `saml.properties`
- `/opt/shibboleth-idp/conf/attribute-filter.xml` — which attributes reach your app (see below)
- `/opt/shibboleth-idp/credentials/` — signing/encryption keys (the SP's SAML keypair lives under
  `credentials/sp/`)

**Releasing attributes to your app.** The Hub decodes the attributes in the incoming assertion and
then runs them through its **inbound** attribute filter (`conf/attribute-filter.xml`) before the Agent
exposes them to your application (as request environment variables, keyed by each attribute's internal
id). The image ships the stock Shibboleth **example** filter, which releases almost nothing by default,
so you normally **supply your own `attribute-filter.xml`** permitting the attributes your app needs.
Note that `sp.saml.acceptUnfilteredAttributes` (in `conf/sp/saml.properties`) only lets through
attributes that have **no** rule — an attribute the filter *does* mention is still subject to its rule,
so e.g. `mail` is decoded but dropped unless your filter permits it. (An attribute also has to match a
transcoding rule in `conf/attributes/` to be decoded at all; the registry keys on the internal
attribute id, e.g. `sn` → `urn:oid:2.5.4.4`.)

> **Known limitation (pre-release):** the Hub's SAML signing keypair is generated at image
> **build** time using the build host's hostname as the certificate CN. For a real deployment you
> must regenerate/supply that keypair (and set your entityID + metadata) at container start —
> similar to how the base IdP image handles its own credentials. This is being worked out as the
> Hub firms up toward GA.

### Sessions

The Agent keeps the user's logged-in session in a session cache. This image defaults to
**encrypted, stateless `cookie` sessions**: session data lives in the client (in one or more
encrypted cookies), so there's no plaintext session state on disk and it's naturally cluster-ready.
The Agent delegates the encrypt/decrypt to the co-located Hub, which the image already authorizes
for the Hub's `sealer` utility operation (`sp.agent.authz.utilityOperations = sealer` in
`conf/sp/sp.properties` — these Hub operations are blocked by default).

**With an external Hub (`HUB_MODE=external`) the default flips to `filesystem`.** Cookie (and
`storage`) sessions need the Hub to authorize the `sealer` operation, and we can't assume a Hub we
don't control does so. `filesystem` is the only option that needs no Hub cooperation. If your
external Hub *is* configured to authorize `sealer` for this Agent, set `SESSION_CACHE=cookie`
explicitly.

| `SESSION_CACHE` | Store | Needs Hub authz? |
|---|---|---|
| `cookie` | encrypted data in client cookies (default with co-located Hub) | yes — `sealer` |
| `filesystem` | files under `/var/cache/shibboleth-sp/sessions` (default with external Hub) | no |
| `storage` | Hub-mediated `StorageService` (advanced) | yes — plus a StorageService bean on the Hub |

```bash
# Force plaintext file sessions even with the co-located Hub:
docker run -d -p 443:443 -e SESSION_CACHE=filesystem i2incommon/shibboleth_sp:<this-branch>
```

See [`docs/sessions.md`](docs/sessions.md) for details.

### Metadata helpers (LocalDynamic + InCommon MDQ)

The image ships a Hub `metadata-providers.xml` that pre-wires two helpers so you rarely have to
write one from scratch. (As with every baked file, if you **overlay** your own
`metadata-providers.xml` the entrypoint leaves it alone — yours wins.) See
[`docs/metadata-helpers.md`](docs/metadata-helpers.md) for details.

**1. LocalDynamic (always on).** The Hub loads metadata on demand from
`/opt/shibboleth-idp/metadata/dynamic`. Map one `<EntityDescriptor>` per XML file into that
directory (bind-mount at runtime, or `COPY` in a downstream image) and it's picked up automatically
on first use — no restart. **File naming matters:** each file must be named the lowercase hex SHA-1
of the entityID, suffixed `.xml`:

```bash
printf '%s' 'https://idp.example.org/idp/shibboleth' | openssl sha1
# -> 2f1e...<hash>  ->  save the metadata as 2f1e...<hash>.xml in metadata/dynamic/
```

LocalDynamic is listed first, so a local file overrides the same entity from InCommon.

**2. InCommon MDQ (opt-in).** Set `INCOMMON_MDQ=true` (or `1`/`yes`/`on`) and the entrypoint injects
the InCommon per-entity MDQ provider (`https://mdq.incommon.org/`), validated with the baked InCommon
MDQ signing cert at `/opt/shibboleth-idp/credentials/inc-md-cert-mdq.pem`. Unset, no MDQ is wired and
only LocalDynamic is active.

```bash
docker run -d -p 443:443 -e INCOMMON_MDQ=true i2incommon/shibboleth_sp:<this-branch>
```

### Pointing at an external (shared) Hub — advanced

The all-in-one's embedded Hub is the default. To instead point the Agent at a separate, networked
Hub, overlay `agent.ini` (or set the env vars) with `AGENT_AUTH_METHOD=basic`, `HUB_BASEURL`
pointing at that Hub, `AGENT_ID`, the secret via `AGENT_SECRET`, and `HUB_CA_FILE` for TLS trust.
The secret should come from an env var or a mount — **never baked into an image layer**.

**Turn off the local Hub with `HUB_MODE=external`.** Pointing `HUB_BASEURL` at a remote Hub only
changes *where the Agent sends its remoting traffic* — by itself it does **not** stop the
co-located Tomcat/IdP Hub, which keeps starting on loopback:8080 and consuming the JVM/heap and
boot time for nothing. Set `HUB_MODE=external` to run as a **pure Agent**: Tomcat is not started,
only httpd (the Agent) on 443. External mode requires a Hub target — set `HUB_BASEURL` (or overlay
`agent.ini`), or the container exits at start with an error rather than boot an Agent aimed at the
Hub it just disabled.

```dockerfile
# Downstream: Agent-only image pointed at a shared Hub
FROM i2incommon/shibboleth_sp:<this-branch>
ENV HUB_MODE=external \
    AGENT_ID=sp.example.edu \
    HUB_BASEURL=https://hub.example.edu/idp/profile/sp/ \
    AGENT_AUTH_METHOD=basic \
    AGENT_SECRET_ENV=AGENT_SECRET
# ...plus your app content, a real 443 cert, and HUB_CA_FILE for the Hub's TLS trust.
# Supply AGENT_SECRET at run time (env or mount) — never bake it into a layer.
```

```bash
# Or entirely at run time:
docker run -d -p 443:443 \
  -e HUB_MODE=external \
  -e AGENT_ID=sp.example.edu \
  -e HUB_BASEURL=https://hub.example.edu/idp/profile/sp/ \
  -e AGENT_AUTH_METHOD=basic \
  -e AGENT_SECRET=... \
  i2incommon/shibboleth_sp:<this-branch>
```

> **Note (current image):** `HUB_MODE=external` suppresses the Tomcat process and the :8080
> listener — the big savings (no JVM, no Hub heap). The IdP war is still rebuilt once at start
> (inherited from the base image's `startup.sh`); that minor cost, and a truly slim Agent-only
> image built from a non-IdP base, are tracked in [`docs/agent-only-mode.md`](docs/agent-only-mode.md).

## Migrating a 3.x downstream to v4

If your application image today starts with
`FROM i2incommon/shibboleth_sp:3.6.1_11302026_rocky10_multiarch` and copies `shibboleth2.xml`,
`attribute-map.xml`, keys and metadata into `/etc/shibboleth/`, note that v4 **relocates almost all
of that**: the SAML work now runs in the Hub (a Shibboleth IdP), and `/etc/shibboleth/*` no longer
exists. Your application content and Apache protection rules mostly carry over unchanged; the SAML
configuration moves to the Hub side.

### What moves where

| 3.x (`/etc/shibboleth/…`, `mod_shib`) | v4 equivalent |
|---|---|
| `shibboleth2.xml` — entityID, default IdP, sessions | **Agent** `/etc/shibboleth-sp/agent.ini` (+ `handlers.ini`, `request-map.xml`); **Hub** `/opt/shibboleth-idp/conf/sp/sp.properties` — `sp.issuer` = your entityID, `sp.defaultAuthority` = your IdP |
| `attribute-map.xml` — SAML attribute → env/header id | **Gone on the SP side.** The Hub decodes attributes via its transcoding registry (`conf/attributes/`) and gates release with `conf/attribute-filter.xml`. Attributes reach your app as request environment variables keyed by each attribute's internal id (`mail`, `givenName`, `sn`, `eduPersonPrincipalName`, …) |
| SP signing / encryption keys (`sp-*.pem`) | **Hub** `/opt/shibboleth-idp/credentials/sp/`, with paths set in `conf/sp/saml.properties` |
| IdP / federation metadata (`<MetadataProvider>`) | **Hub** `conf/metadata-providers.xml` (+ files under `/opt/shibboleth-idp/metadata/`) |
| Apache `<Location>` protection (`mod_shib`) | Same directives, now `mod_shib4` (`AuthType shibboleth` / `ShibRequestSetting requireSession 1` / `require shib-session`). `<RequestMapper>` / `<RequestMap>` protection → `/etc/shibboleth-sp/request-map.xml` |
| ACS endpoint `/Shibboleth.sso/SAML2/POST` | `/Shibboleth.sso/Validate` by default — **see the metadata note below** |

### Keep your existing IdP / federation metadata working

v4's default assertion-consumer endpoint is `/Shibboleth.sso/Validate`, so the SP endpoints your IdP
or federation already has on file no longer match. Your **entityID can stay the same**; for the
endpoints you have two choices:

- **Re-register / refresh your SP metadata** with the new v4 endpoints, or
- **Turn on the SP3-compatible endpoints** so your existing metadata keeps working unchanged: overlay
  `/etc/shibboleth-sp/handlers.ini` and uncomment the *"Legacy SSO/SLO endpoints for SP3
  compatibility"* block (`[SAML2/POST]`, `[SAML2/Artifact]`, `[SAML2/POST-SimpleSign]`,
  `[SLO/Redirect]`, `[SLO/POST]`). The Agent then still answers at the old `/Shibboleth.sso/SAML2/POST`
  (etc.) paths your federation metadata points to.

### Before / after

```dockerfile
# --- 3.x downstream (before) ---
FROM i2incommon/shibboleth_sp:3.6.1_11302026_rocky10_multiarch
COPY shibboleth2.xml   /etc/shibboleth/shibboleth2.xml
COPY attribute-map.xml /etc/shibboleth/attribute-map.xml
COPY sp-signing.crt sp-signing.key sp-encrypt.crt sp-encrypt.key /etc/shibboleth/
COPY idp-metadata.xml  /etc/shibboleth/
COPY httpd-shib.conf   /etc/httpd/conf.d/
COPY myapp/            /var/www/html/
```

```dockerfile
# --- v4 downstream (after) ---
FROM i2incommon/shibboleth_sp:4.0.0rc1_12092026_rocky10_multiarch

# App content + Apache protection — largely unchanged
COPY myapp/             /var/www/html/
COPY shib4-protect.conf /etc/httpd/conf.d/shib4-protect.conf
COPY tls/server.crt     /etc/pki/tls/certs/localhost.crt
COPY tls/server.key     /etc/pki/tls/private/localhost.key

# SAML identity now lives on the Hub
COPY sp.properties saml.properties /opt/shibboleth-idp/conf/sp/
COPY credentials/sp/               /opt/shibboleth-idp/credentials/sp/
COPY metadata-providers.xml        /opt/shibboleth-idp/conf/metadata-providers.xml
COPY idp-metadata.xml              /opt/shibboleth-idp/metadata/

# Which attributes reach your app
COPY attribute-filter.xml          /opt/shibboleth-idp/conf/attribute-filter.xml

# Optional: reuse your existing federation metadata (see note above)
COPY handlers.ini                  /etc/shibboleth-sp/handlers.ini
```

### Before you ship

- **Re-test attribute consumption.** Attribute env-var names now come from the Hub's registry
  (internal ids), not your old `attribute-map.xml`, and release is gated by the Hub's
  `attribute-filter.xml` (see "Releasing attributes to your app"). Confirm the names your app reads —
  and `REMOTE_USER` — still arrive.
- **Supply your real SP keypair** under `credentials/sp/`; the built-in one is a self-signed
  placeholder named for the build host (see Known limitations).
- **Budget for the Hub.** The image carries a full IdP + JVM + Tomcat (~1 GB, default `-Xmx3000m`):
  more RAM, and Tomcat needs ~30 s to deploy before `/Shibboleth.sso/Status` goes green.
- **SELinux is not supported** by the v4 Agent.
- **Pre-release:** the Agent is a release candidate (rc1) and the Hub plugins are SNAPSHOT (0.0.5) — migrate and evaluate now, but
  don't protect production yet.

## Image tags & architecture

- Multi-arch manifests for **linux/amd64** and **linux/arm64**.
- The tag is the build **branch name**, e.g. `4.0.0rc1_12092026_rocky10_multiarch`
  (`<SP4 version>_<MMDDYYYY>_<os>_multiarch`). **Pin a specific tag** in your downstream `FROM`.

## Building the image (maintainers)

```bash
docker build \
  --build-arg IDP_BASE=i2incommon/shib-idp:<idp-tag> \
  --build-arg HUB_SHIBD_URL=<sp-dist snapshot .tar.gz> \
  --build-arg HUB_SAML_URL=<sp-saml-dist snapshot .tar.gz> \
  -t i2incommon/shibboleth_sp:<tag> .
```

`IDP_BASE` defaults to the current shib-idp release tag. The Hub plugin snapshot URLs rotate
(one build kept per version); CI resolves the latest from `maven-metadata.xml` and passes them as
build args. CI/CD is GitHub Actions (`.github/workflows/`): a reusable gate builds, runs the
pytest container checks, Trivy-scans, and publishes the multi-arch image on both arches. When the
Hub reaches GA, the Dockerfile switches from snapshot tarballs to `plugin.sh -I <plugin>`.

## Known limitations

- **Pre-release:** Agent is rc1; Hub plugins are SNAPSHOT 0.0.5 (require IdP 5.3). Not for production.
- The Hub's SAML keypair is build-host-named (see above) — regenerate at runtime.
- Heavier than the 3.x image: it contains a full IdP + JVM + Tomcat (default heap `-Xmx3000m`,
  tune down for a per-app sidecar). For an external-Hub deployment, `HUB_MODE=external` avoids
  running the JVM/Tomcat entirely (the image still *contains* the IdP; a non-IdP-based slim Agent
  image is future work — see [`docs/agent-only-mode.md`](docs/agent-only-mode.md)).
- SELinux is **not** supported by the SP4 Agent.
