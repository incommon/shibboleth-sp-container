# Hub metadata helpers (LocalDynamic + InCommon MDQ)

**Status:** implemented; shipped on branch `sp4-enhancements` (consolidated with the
agent-only / `HUB_MODE` feature). Originally developed on the now-retired
`metadata-helpers` branch.

Pre-wires two metadata providers into the all-in-one Hub's
`metadata-providers.xml` so deployers rarely have to author one, while keeping
the "files-first, overlay-always-wins" contract.

## What ships

`container_files/hub/metadata-providers.xml` is baked over the base IdP's stock
file (`/opt/shibboleth-idp/conf/metadata-providers.xml`) and saved as
`.metadata-providers.xml.default`. It contains a `ChainingMetadataProvider` with:

1. **LocalDynamic** (`LocalDynamicMetadataProvider`) — always present.
2. An **injection marker** (`<!-- @INCOMMON_MDQ@ -->`) where the entrypoint adds
   the InCommon MDQ provider when `INCOMMON_MDQ` is set.

The Dockerfile also:
- bakes the InCommon MDQ signing cert to
  `/opt/shibboleth-idp/credentials/inc-md-cert-mdq.pem`, and
- creates the LocalDynamic source dir `/opt/shibboleth-idp/metadata/dynamic`.

LocalDynamic is listed **first** in the chain, so a local file overrides the same
entity resolved from InCommon.

## 1. LocalDynamic (always on)

The Hub resolves metadata on demand from `%{idp.home}/metadata/dynamic`. Deployers
map one `<md:EntityDescriptor>` per XML file into that directory (bind-mount at
runtime, or `COPY` in a downstream image); new/changed files are seen on first
request, no restart.

**File naming (the one gotcha):** the file name must be the lowercase hex SHA-1
digest of the entityID, suffixed `.xml` (this is the IdP's default source-key
behavior for a `sourceDirectory`). Generate it with **`printf` (no trailing
newline)**, not `echo`:

```bash
printf '%s' 'https://idp.example.org/idp/shibboleth' | openssl sha1
# e.g. -> 2f1e8c...   ->   save metadata as 2f1e8c....xml in metadata/dynamic/
```

Baked provider config:

```xml
<MetadataProvider id="LocalDynamic" xsi:type="LocalDynamicMetadataProvider"
                  sourceDirectory="%{idp.home}/metadata/dynamic"
                  refreshDelayFactor="0.02" maxCacheDuration="PT8H" maxIdleEntityData="PT30M" />
```

## 2. InCommon MDQ (opt-in via `INCOMMON_MDQ`)

Set `INCOMMON_MDQ` truthy (`true`/`1`/`yes`/`on`) and `sp4-entrypoint.sh` replaces
the marker line with the InCommon per-entity MDQ provider; unset (or any other
value) removes the marker and no MDQ is wired. Injected block (the config InCommon
publishes):

```xml
<MetadataProvider id="incommon" xsi:type="DynamicHTTPMetadataProvider"
              maxCacheDuration="PT24H" minCacheDuration="PT10M">
  <MetadataFilter xsi:type="SignatureValidation" requireSignedRoot="true"
              certificateFile="%{idp.home}/credentials/inc-md-cert-mdq.pem" />
  <MetadataFilter xsi:type="RequiredValidUntil" maxValidityInterval="P14D" />
  <MetadataQueryProtocol>https://mdq.incommon.org/</MetadataQueryProtocol>
</MetadataProvider>
```

## Entrypoint behavior

On each boot `sp4-entrypoint.sh` regenerates `metadata-providers.xml` **from the
pristine default** (idempotent), choosing inject-vs-strip from `INCOMMON_MDQ`,
then saves the result as `.metadata-providers.xml.autogen`. It only does this
while the live file still equals the baked default or our last autogen — so a
**downstream-overlaid `metadata-providers.xml` is left untouched** (same guard as
`agent.ini`). Because the Hub reads `conf/` at runtime and the entrypoint runs
before `startup.sh` builds the war and starts Tomcat, the injected result is what
the Hub loads.

## Notes / decisions

- **Env var:** `INCOMMON_MDQ` (boolean). The MDQ URL (`https://mdq.incommon.org/`)
  and cert are baked for the InCommon use case; a general `MDQ_BASE_URL` + cert
  override could be added later for other federations.
- **Folder:** `metadata/dynamic` (per the Shibboleth wiki example), kept separate
  from the Hub's own `metadata/idp-metadata.xml`.
- **XML comments must not contain `--`** — the baked file and the injected block
  avoid double-hyphens so the IdP parser accepts the result.

## Testing

`tests/test_metadata_helpers.py` (marker `container`):
- static: LocalDynamic + `sourceDirectory` baked, marker present, MDQ **not**
  baked, dynamic dir exists, MDQ cert present;
- default boot: LocalDynamic active, no MDQ, marker stripped, Hub up (Status OK);
- `INCOMMON_MDQ=true` boot: MDQ provider injected (`DynamicHTTPMetadataProvider` +
  `mdq.incommon.org`), both providers present, marker gone, and **the Hub boots**
  (Status OK ⇒ the injected config is schema-valid and loads).
