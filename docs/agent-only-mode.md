# Agent-only / external-Hub mode (`HUB_MODE=external`)

**Status:** Phase 1 implemented; shipped on branch `sp4-enhancements` (consolidated with
the metadata-helpers feature). Originally developed on the now-retired `agent-only-mode`
branch. Phases 2–3 proposed.

## Goal

Let a downstream run the all-in-one image as a **pure Agent** that talks to an
**external Hub**, without the co-located Tomcat/IdP Hub starting on loopback
`:8080`. Opt-in, backward-compatible, honoring the existing "files-first,
overlay-always-wins" contract.

## Background: why a switch is needed

The env vars that configure the Agent (`HUB_BASEURL`, `AGENT_AUTH_METHOD`, …)
only rewrite the Agent's `/etc/shibboleth-sp/agent.ini` — i.e. *where the Apache
`mod_shib4` Agent sends its remoting requests*. Nothing in that path gates the
Hub. The Hub starts unconditionally, inherited from the base `shib-idp` image:

- `startup.sh` runs `build.sh` → rebuilds the IdP/Hub war at every boot.
- `/etc/supervisor/supervisord.conf` has `[program:tomcat]` … `autostart=true`.

So pointing `HUB_BASEURL` at a remote Hub leaves a **redundant local Hub** running
idle on loopback — harmless (only `443` is exposed) but wasting the JVM heap,
memory, and boot time. There was no "off switch."

## Non-goals

- A separate slim image with a non-IdP base (bigger change — see Phase 3).
- Changing default behavior. Unset ⇒ today's co-located Hub, byte-for-byte.

## Environment interface

| Var | Values | Default | Meaning |
|---|---|---|---|
| `HUB_MODE` | `local` \| `external` | `local` | `external` ⇒ do **not** start the local Hub; Agent uses an external Hub. |
| `HUB_BASEURL` | URL | `http://127.0.0.1:8080/idp/profile/sp/` | Existing. In `external` mode, the external Hub endpoint. |
| `AGENT_AUTH_METHOD`, `AGENT_SECRET_ENV`, `HUB_CA_FILE` | — | — | Existing; reused unchanged (a remote Hub normally needs `basic` + secret + TLS CA). |

**Decoupling principle:** `HUB_MODE` governs *whether Tomcat starts*; the
`agent.ini` env knobs govern *where the Agent points*. They are independent, so
`HUB_MODE=external` disables the Hub whether the operator configures the Agent via
env vars **or** by overlaying `agent.ini`.

We chose a string `HUB_MODE` (extensible) over a `DISABLE_LOCAL_HUB=true` boolean;
a boolean alias can be added later if wanted.

## Behavior matrix

| `HUB_MODE` | Hub target provided? | Result |
|---|---|---|
| unset / `local` | — | **Unchanged.** Local Hub on `:8080`; Agent → `127.0.0.1:8080`. |
| `local` | remote URL set | **Unchanged (legacy wasteful case).** Local Hub still runs idle; Agent → remote. |
| `external` | `HUB_BASEURL` set, **or** `agent.ini` overlaid | **New clean mode.** Tomcat disabled; Agent → external Hub. |
| `external` | nothing (baked-default `agent.ini`, no `HUB_BASEURL`) | **Fail fast** (non-zero exit, clear message). |
| `external` | `HUB_BASEURL` is loopback | Boot, but **warn loudly** (almost certainly a mistake). |

## Implementation (Phase 1)

All logic lives in `container_files/bin/sp4-entrypoint.sh`; no Dockerfile change
is required.

1. **Normalize + validate** `HUB_MODE` (default `local`; reject anything other
   than `local`/`external`).
2. **Fail fast** in `external` mode when there is no Hub target: if `HUB_BASEURL`
   is unset *and* `agent.ini` is still the baked default (not overlaid), exit
   non-zero with a clear message. Warn (don't fail) if `HUB_BASEURL` is loopback.
3. **Regenerate `agent.ini`** in `external` mode too (sets the trigger), still
   guarded by the existing "only if the live file is the baked default or our own
   autogen" check — an overlaid `agent.ini` is never clobbered.
4. **Toggle Tomcat** in the inherited base `/etc/supervisor/supervisord.conf`:
   set `autostart=false` (external) or `true` (local) **in place**, scoped to the
   `[program:tomcat]` block. supervisord errors on a duplicate `[program:tomcat]`
   across an `[include]`d file, so a conf.d override can't redefine it; an
   idempotent in-place edit is the least-invasive mechanism. A defensive guard
   injects an `autostart=` line if a future base image ever ships the block
   without one, so external mode cannot silently fall back to `true`.

### What does **not** change
- **Healthcheck** (`curl -k -f https://127.0.0.1/Shibboleth.sso/Status`) already
  reflects the Agent's *configured* Hub, so in external mode it naturally tracks
  the external Hub's reachability. No change.
- **Ports:** only `443` is `EXPOSED`; `:8080` was always loopback-only.
- The base `startup.sh` log pipe `/tmp/logtomcat` is still created; it just stays
  idle. Harmless.

### Known cost in Phase 1 (honest)
`build.sh` (the IdP war rebuild) lives inside the base `startup.sh`, which we
still `exec`, so the war is still rebuilt once at boot in external mode (a few
seconds, idempotent, war already baked into the image). **The big costs are
gone:** no JVM, no Tomcat process, no `:8080` listener, no Hub heap.

## Testing

- `tests/test_agent_only.py` (marker: `container`):
  - run with `HUB_MODE=external` + a dummy unreachable `HUB_BASEURL`; ready when
    httpd answers on `443` (can't wait on `Shibboleth.sso/Status` — the dummy Hub
    is unreachable by design);
  - assert httpd is up on `443`;
  - assert **nothing** listens on `:8080` (Tomcat/Hub suppressed);
  - assert `autostart=false` landed in the `[program:tomcat]` block (catches a
    base-image drift that defeats the edit);
  - assert `HUB_MODE=external` with no Hub target **exits non-zero** with the
    fail-fast message.
- Regression: the default run (no `HUB_MODE`) still passes the existing
  `container` + `e2e` suite unchanged.

## Phasing

- **Phase 1 (this branch):** `HUB_MODE` switch + Tomcat suppression + validation +
  README + tests. Contained to `sp4-entrypoint.sh`.
- **Phase 2 (optional):** also skip the war rebuild in external mode. Requires a
  trimmed startup path instead of execing the base `startup.sh` (duplicates the
  base log-pipe setup → more coupling for a marginal gain). Defer unless boot
  time matters.
- **Phase 3 (optional, later):** a genuinely slim Agent-only image `FROM` a plain
  Rocky base with only the `shibboleth-sp` RPM — no IdP/JVM/plugins baked at all.
  The "right" answer for pure-Agent deployments, but a new build target, not an
  env switch.

## Open question

- Variable name: `HUB_MODE=local|external` (chosen) vs. a `DISABLE_LOCAL_HUB=true`
  boolean alias (could be added alongside later).
