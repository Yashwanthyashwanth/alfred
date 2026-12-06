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

Consequences: first run needs git, Chrome and internet; upgrades are a change of `interface.ref`;
barehands' own gesture tuning lives in its repo.
