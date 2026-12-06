# 0006: The hand-controlled board runs as a separate program

Date: 2026-12-06 - Status: accepted

Context: Yashwanth wants the "Jarvis" board from jaredrhod.com (hand-tracked 3D props over the
webcam) on top of Alfred. That code (barehands) is free but licensed AGPL-3.0, and Alfred's GitHub
repository is public.

Decision: Alfred never contains barehands code. On first use it `git clone`s the pinned commit into
`interface/` (git-ignored), runs its server as a separate process and talks to it over localhost
(`/cmd`, `/props`, `/state`, and the `state/state` file for the ring). Alfred's own code stays under
its own terms; barehands keeps its licence and copyright headers, and is credited in the docs.

Weighed: copying it in (simplest, but would pull Alfred under AGPL and mix two code bases); a
fork (same licence problem plus maintenance); a native rewrite (days of work for something that
already works). Hand tracking stays in Chrome (MediaPipe, ~30 fps, no cloud quota); Gemini Live
only decides what to show and sees the board through the shared window.

Branding: the board's loading screen, window title and toast said "barehands / by jaredrhod". Alfred now
writes a copy of the page (`alfred-stage.html`, four edited lines plus a "modified by Alfred" comment) and opens that;
the original `stage.html`, its copyright and licence header and `LICENSE` stay untouched in the downloaded folder, and
the copy keeps the header too. Legally (not legal advice): for a copy used only on this laptop the AGPL asks for nothing
to be shown on screen; the copyright notice and licence must stay in the source, the credit stays in these docs, and if
the modified board were ever shared with others or run as a service for them, its source and notices must go with it.
The sample notes inside the board still say "barehands".

Consequences: first run needs git, Chrome and internet; upgrades are a change of `interface.ref`;
barehands' own gesture tuning lives in its repo.
