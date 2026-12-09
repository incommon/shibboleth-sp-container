# Agent sessions (encrypted cookie default)

**Status:** implemented; shipped on branch `sp4-enhancements`.

Makes the Agent's default session cache **encrypted cookie** sessions for the
co-located all-in-one, with a mode-aware fallback to `filesystem` for an external
Hub, plus a `SESSION_CACHE` override. Based on direct guidance from the Shibboleth
SP developer. See the upstream
[Sessions](https://shibboleth.atlassian.net/wiki/spaces/spagent4/pages/4551999489/Sessions)
and
[UtilityOperations](https://shibboleth.atlassian.net/wiki/spaces/sphub1/pages/5705367562/UtilityOperations)
pages.

## Background

The Agent persists session data one of three ways (`[session-cache] type` in
`agent.ini`):

| type | store | needs the Hub to authorize a utility op? |
|---|---|---|
| `filesystem` | plaintext files under `/var/cache/shibboleth-sp/sessions` | no |
| `cookie` | session data in encrypted client cookies | **yes** — `sealer` (encrypt/decrypt) |
| `storage` | Hub-mediated `StorageService` (memcache/JDBC/in-memory) | **yes** — `session-cache` + a StorageService bean |

The upstream default was `filesystem` (plaintext, "subject to change"). Only
`filesystem` is fully self-contained on the Agent; the other two delegate work to
the Hub, which **blocks** those utility operations by default. They're authorized
with `sp.agent.authz.utilityOperations` in the Hub's `conf/sp/sp.properties`.

## What this image does

1. **Default to `cookie`.** The baked `agent.ini` sets `[session-cache] type =
   cookie` — encrypted, stateless, no plaintext on disk, cluster-ready.
2. **Authorize the co-located Hub.** The Dockerfile sets
   `sp.agent.authz.utilityOperations = sealer` in the Hub's `conf/sp/sp.properties`
   so the cookie cache's encrypt/decrypt works out of the box.
3. **Mode-aware fallback.** `sp4-entrypoint.sh` chooses the session type when it
   (re)generates `agent.ini`:

   | `HUB_MODE` | `SESSION_CACHE` | resulting type |
   |---|---|---|
   | `local` (default) | unset | `cookie` |
   | `external` | unset | `filesystem` |
   | any | `cookie`/`filesystem`/`storage` | that value |

   **Why external ⇒ filesystem:** cookie/storage need the Hub to authorize a
   utility operation. We bake that authz into the *co-located* Hub, but in
   `HUB_MODE=external` the Agent points at a Hub we don't control, so we can't
   assume `sealer` is permitted. `filesystem` needs no Hub cooperation and always
   works. A deployer whose external Hub *is* set up for `sealer` can set
   `SESSION_CACHE=cookie`.

   (The baked `agent.ini` already says `cookie`, which covers the pure-default
   local run where the entrypoint doesn't regenerate the file. Any override var,
   or `HUB_MODE=external`, triggers regeneration and the table above applies. A
   downstream-overlaid `agent.ini` is left untouched, as always.)

## Caveats

- **Cookie size:** large sessions are chunked across cookies (`chunkedCookieSize`,
  default 3072 bytes).
- **Apache prefork:** per-process locality can inflate the periodic session
  "check-in" traffic to the Hub (governed by `storageAccessInterval`); true of the
  non-plaintext options generally.
- **`storage`** is accepted but not fully pre-wired — beyond `session-cache`
  authz it needs a StorageService bean configured on the Hub (the co-located Hub's
  default in-memory StorageService works for non-clustered use).

## Testing

- `tests/test_sessions.py` (marker `container`):
  - static: baked `agent.ini` is `type = cookie`; Hub `sp.properties` authorizes
    `sealer`;
  - runtime: local regen defaults to `cookie`; `HUB_MODE=external` defaults to
    `filesystem`; `SESSION_CACHE` override is honored.
- End-to-end: `tests/test_e2e_login.py` now performs a full SAML login with the
  **cookie** cache by default (the test Hub's `sp.properties` authorizes `sealer`),
  so a passing e2e proves encrypted cookie sessions establish and resolve.
