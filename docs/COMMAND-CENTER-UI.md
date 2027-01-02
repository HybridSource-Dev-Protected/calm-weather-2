# Command Center UI (design-preview-v2)

A full visual redesign of every route of the CALM web UI, implemented from the
`design_handoff_command_center` spec. Same routes, same data, same components —
restyled and re-laid-out. **No backend endpoints were added or changed.**

The overriding design constraint was that it must be trivial to undo. It is now
live, and the UI it replaced is still on disk, unmodified — one flag switches
back to it.

---

## How it is isolated

| Thing | Previous UI | Command Center |
|---|---|---|
| Bundle directory | `design-preview/` | `design-preview-v2/` |
| Served at | nothing, while `CALM_UI_V2=1` | `/`, `/preview`, `/preview2` |
| JS route | `/preview/js/<file>` | `/preview2/js/<file>` |
| Flask view | `serve_preview()` | `serve_preview_v2()` |

`design-preview/` — the bundle that was live before this change — **was not
touched**. The two bundles share no files. `design-preview-v2/index.html` references its
scripts by absolute `/preview2/js/...` paths, so it renders identically whether
it is reached at `/preview2` or promoted to `/preview`.

nginx needs no change: `location /preview` is a prefix match, so it already
proxies `/preview2` to Flask.

---

## Reviewing it

To iterate on the UI without restarting anything, run the dev proxy. It serves
the bundle from the working tree and proxies every `/api/...` call to the
running stack, so you review the new UI against real live data:

```bash
python scripts/dev_preview_proxy.py
```

Then open <http://localhost:8790/preview2>. Point it at the previous bundle to
compare the two side by side on a second port:

```bash
python scripts/dev_preview_proxy.py --dir design-preview --port 8791
```

---

## Status: LIVE since 2026-09-12

`CALM_UI_V2=1` is set on the `app` service in `docker-compose.yml`, so `/preview`
— and therefore `/` — serves the Command Center bundle. The original bundle is
still on disk, untouched, and is what the site falls back to the moment the flag
goes away.

## Rolling it back

**The kill-switch.** Set `CALM_UI_V2=0` in the `app` service environment (or
delete the line) and restart. The old UI returns immediately; nothing else is
affected, because the original bundle was never modified.

```bash
docker compose up -d app
```

Restarting the `app` service is the same operation used for every other env
flag in this project. It takes a few seconds and the container reports healthy
again on its own.

**Removing the new UI entirely.** Roll the flag back first, confirm the old UI
is serving, then revert the two commits on `feat/command-center-design` — they
add `design-preview-v2/`, one hunk of `blueprints/preview_bp.py`, and the
compose flag. Nothing else in the repo depends on them.

---

## What changed inside the bundle

`design-preview-v2/js/CommandCenter.js` is new: the design tokens (`CC`) and the
shared primitives every screen composes — glass cards, eyebrows, tier badges,
probability rings, radar scopes, filter pills, segmented controls, stat cards,
bars, buttons. Colours live there, not in the screens, so a token change lands
everywhere at once.

`hooks.js` still exports `useTheme` with every token name the old screens read
(`T.fg`, `T.card`, `T.chromeBg` …) so nothing breaks, but the Command Center is
single-look: the light theme and the typeface picker are gone from the Tweaks
panel. Type is Space Grotesk for UI and JetBrains Mono for every numeral, time
and coordinate.

### Gotcha: no object-rest destructuring

Babel Standalone transpiles each file separately but they all share one global
scope, and object-rest destructuring (`({ a, ...rest })`) makes it emit a
top-level `const _excluded`. Two files doing that throws
`Identifier '_excluded' has already been declared` and the whole app fails to
boot with a blank screen. Object spread inside literals (`{...style}`) and JSX
spread (`<div {...props}>`) are fine — it is only destructuring that breaks.

### Honesty about data

Sample values in the spec (92%, 3240 J/kg, Grady Co) are illustrative. Every
number in the implementation is wired to the field the screen already fetched.
Where a value does not exist, the UI shows an em dash or omits the element
rather than inventing one — the radar scope reads `NO SCAN DATA` when there are
no predictions, and the sparkline is omitted when a storm carries no history.

The tiers-only policy is preserved: probability percentages are not
reintroduced to any primary surface that does not already show them.
