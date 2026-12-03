# Ideas

Things we have considered but not committed to.

## GUI front end

**Verdict:** worthwhile eventually, but only as an optional layer. The CLI stays the core.

**What a GUI would add**
- Choosing between MusicBrainz editions from a list with cover art, country and year, instead of typing a number.
- Fixing tags before ripping in a form, instead of with `--artist` and `--album` flags.
- Clearer progress and error reporting.

**Why not yet**
- The CLI's strength is scripting and batch work (for example `organize` over a large folder), where a GUI adds little.
- Mature GUI rippers already exist (Sound Juicer, Asunder, Exact Audio Copy). The niche here is a clean, scriptable pipeline.
- Ripping has not yet been tested end to end on a real disc. Do that first, then decide.

**Prerequisite refactor** (small, and it also benefits the CLI)
- Give `rip_cd` progress callbacks and a way to cancel.
- Move the edition prompt out of `cli.py` into a replaceable function, so a GUI can supply its own chooser.

**Suggested approach**
- Ship it as an optional extra (`pip install 'cd-ripper[gui]'`) built on the same functions. The CLI must never depend on it.
- Use a small local web page (a minimal Flask or FastAPI server opened in the browser): no desktop toolkit is needed, and MusicBrainz serves cover art. Tkinter is the lighter alternative but looks dated.
