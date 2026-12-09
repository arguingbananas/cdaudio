# Code review: arguingbananas/beyond-the-purple-door

Scope: default branch (shallow clone). I read `tools/a2ts_bridge.mjs`, `tools/a2ts_ctl.mjs`, `tools/ips_apply.py`,
`tools/cp2_check.py`, `patches/apply_bcw_purple_door_patch.py`, `patches/dos33.py`, `tools/bcw_up.sh`, `bcw_down.sh`,
`verify.sh` and `.github/workflows/ci.yml`. I did not review the tests, docs, or the binary `.ips` patches. I did not run
the test suite (`pytest` is not installed here), and the game image is not in the repo, so the hash checks were not run.

## Summary

This is a small, tidy project with good defensive habits:

- Strict IPS parsing.
- Refusal to overwrite output files.
- Sector-level validation in the DOS 3.3 helpers.
- Pinned CI actions and least-privilege permissions.
- A local-only bridge with Host and Origin checks.

I verified the 6502 stub by hand. The branch offsets (`$0D`, `$09`, `$03`) are correct, and the `A=0` path sets the Z flag
just as the original `LDA $6B` would. The issues below are mostly robustness problems, with no critical defects.

## Findings

### Medium

1. **Bridge can hang or leak when a client has no event stream** (`a2ts_bridge.mjs`, `sendCommand`, ~L66-80).
   `/api/client/connect` registers `{res: null}` and `sendCommand` uses `[...clients.values()][0]` without checking
   `c.res`. If that client has not opened `/events`, `c.res.write` throws a `TypeError` inside the Promise executor.
   - The `setTimeout` is already armed and the `waiting` entry already stored, so both leak until the timeout.
   - The caller gets a generic 400.
   - Fix: pick the first client whose `res` is non-null, return `no emulator page connected` otherwise, and arm the
     timer only after a successful write.

2. **Any web page can register a rogue client.** The Origin check only applies when an `Origin` header is present, and
   cross-origin no-cors GETs (e.g. `<img src="http://127.0.0.1:8765/api/client/connect">`) send none. The Host check
   stops DNS rebinding but not this.
   - Impact: a malicious page can add a `{res:null}` client ahead of the real one, so command routing (issue 1) fails.
     This is a local denial of service.
   - Fix: require `Origin` or `Sec-Fetch-Site: same-origin`/`none` for all `/api/*` routes, or make state-changing
     endpoints POST-only. Also drop dead clients that never open `/events` within a few seconds.

3. **`dos33.file_entries` does not skip deleted catalog entries.** In DOS 3.3 a deleted file has `0xFF` in its first
   track byte (the original track moves to the last name byte). The code only skips entries with an empty name, so a
   deleted entry named `@FHR` or `^THINGS` would overwrite or shadow the live one, because later entries win in the
   dict. It also silently overwrites duplicate names.
   - Impact: unlikely on the known game image, but the patcher could then write to deleted sectors.
   - Fix: skip entries where `entry[0] in (0x00, 0xFF)` and raise on duplicate names.

### Low

4. **Request body handling** (`body()`):
   - It concatenates `Buffer` chunks into a string. Multi-byte UTF-8 split across chunks can corrupt, and
     `b.length` counts characters, not bytes, so the 64 MB cap is approximate. Collect `Buffer`s and use
     `Buffer.byteLength`.
   - There is no `req.on('error')` handler.
   - 64 MB of JSON held in memory per request is generous for a localhost tool.
5. **Argument parsing** (`arg()`): a missing `--dist` makes `path.resolve(undefined)` throw an opaque `TypeError`.
   `--port` with no value yields `Number(true) === 1`. Validate both and print usage.
6. **Static serving follows symlinks** inside `dist`. The prefix check is lexical. Use `fs.realpathSync` if `dist` is
   not fully trusted.
7. **`/disks/game.dsk` uses `readFileSync`** on every request, blocking the event loop. Read it once or stream it.
8. **`a2ts_ctl.mjs`**: unhandled `fetch` rejection when the bridge is down gives a stack trace instead of a message. It
   defines `call()` but duplicates the fetch inline for the main path, so reuse the helper.
9. **TOCTOU on "never overwrite"** (`ips_apply.py`, `apply_bcw_purple_door_patch.py`): `exists()` followed by
   `write`/`write_bytes`. Open with mode `"xb"` (or `Path.open("xb")`) to make the check atomic and to avoid leaving a
   partial file on a write error.
10. **`ips_apply.py`** ignores trailing bytes after `EOF`. That is fine for the IPS truncate extension, but if strictness
    is the goal, either reject or document it. A zero-length RLE record is also accepted.
11. **`bcw_up.sh` / `bcw_down.sh`**:
    - The pid file and log live at predictable `/tmp` paths (`${TMPDIR:-/tmp}/a2ts-bridge.*`) on shared machines. Use
      `mktemp -d` or `$XDG_RUNTIME_DIR`.
    - `sleep 5` and the retry loop are timing-based.
    - `bcw_down.sh` comments mention "Claude Code" specifically. This is harmless, but unrelated to users of the repo.
12. **CI**:
    - `tools/verify.sh` and the cp2 filesystem check never run in CI because the game image is absent, so
      patcher/IPS equivalence depends on local runs. Consider a synthetic minimal DOS 3.3 image fixture, so
      `dos33.py` and the patcher get end-to-end coverage in CI.
    - The matrix includes Python 3.15, which is fine for forward-compat checks but may break on pre-releases. Consider
      `continue-on-error` for that leg if it ever flakes.
    - There is no Node test step beyond `tools/test.sh`. Confirm it runs `tests/test_bridge.mjs`.

### Nits

- The Node and Python minimum-version guards are duplicated in four files. This is intentional and tested by
  `test_min_versions.py`, but a comment pointing to that test in each file would help.
- `MIME` lacks `wasm`, `webp` and `map`. If the Apple2TS build serves any of these, they get
  `application/octet-stream`. WebAssembly streaming compile needs `application/wasm`.
- `cp2_check.py` parses human-readable `cp2` output with regexes. It is guarded by "tested N files" and "usage counts"
  sanity checks, which is good. Pin the cp2 version in the docs.

## Positives

- Defense-in-depth on the bridge: loopback bind, Host allow-list, Origin check, path-prefix check, and errors logged
  rather than leaked to the client.
- Patcher refuses unexpected input at several points: image size, `@FHR` extent, padding bytes, and site bytes. It is
  also idempotent-safe, because a second run fails on the extent check.
- DOS 3.3 parsing detects catalog and T/S-list loops, counts sectors, and validates T/S addresses.
- Reproducible verification via SHA-256 prefixes, and CI actions pinned by commit SHA.

## Suggested priority

1. Fix `sendCommand` client selection and its timer/waiting cleanup (issues 1 and 2).
2. Skip deleted catalog entries and detect duplicate names (issue 3).
3. Make output creation atomic with `"xb"` (issue 9).
4. Harden `body()` and argument parsing (issues 4 and 5).
