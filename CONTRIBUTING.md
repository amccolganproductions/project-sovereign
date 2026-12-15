# Contributing to Project Sovereign

## Source-Available, Fork-First, No Unsolicited PRs

Let's be honest and friendly up front so nobody wastes their time or feels ignored:

**Project Sovereign is a solo passion project.** I build it in creative bursts for the joy of deep medieval simulation systems — not as a commercial product with a team, roadmap, release schedule, or support SLA. I may work intensely on it for weeks and then step away for months when life or focus shifts. Everything is offered **as-is** as **source-available software (free to play, mod, and fork for non-commercial use — not for resale)** under the PolyForm Noncommercial License 1.0.0 (see [LICENSE](LICENSE)).

### Pull Requests Are Closed by Default

Please **do not open unsolicited pull requests** (and especially no drive-by or AI-generated PRs). They will be closed without review.

This is not because your work isn't good — it's an honest boundary for a solo dev:
- Reviewing external code against Sovereign's subtle invariants (especially our Kuzu 0.11.3 graph rules and simulation laws in `AGENTS.md`) costs more energy than writing features directly.
- Every merged PR becomes code I have to maintain long-term.
- An inbox of waiting PRs turns a joyful hobby into unpaid project management.

### Community Forks Are Warmly Encouraged!

Because Project Sovereign is **source-available (PolyForm Noncommercial 1.0.0)**, you have full freedom to fork the repository and take it anywhere you want for free, non-commercial use:

- Want to polish the UI, add sound & music, rebalance the economy, port to Linux/macOS, or maintain an active free community edition? **Please fork it and run with it!**
- Pick your own distinct name for your fork (see [TRADEMARK.md](TRADEMARK.md)) and keep it non-commercial with the required notices (see [LICENSE](LICENSE)).
- **Share your fork in GitHub Discussions!** If you build a mod, patch, or thriving community fork, post it in Discussions so other players can find it — great community forks may even be linked from the project page.

### Peer Help & Discussion

Use **GitHub Discussions** to:
- Help each other troubleshoot GPUs, VRAM tiers, and local or cloud models.
- Share generated worlds, stories, tips, and custom GGUF findings.
- Showcase your forks, tools, or mods.

There is no guarantee the author will reply to every thread, so please help one another out!

### Reporting Bugs

The easiest and safest way to report a bug is to **press `F8` in-game**:
- Screenshots and recent dialogue prompts are opt-in, and secrets/local paths are automatically scrubbed.
- When configured in official releases, `F8` sends the report anonymously to a private write-only drop-box that I pull and triage whenever I'm in a fixing mood.
- **Please never post `API_KEYS.json` or unscrubbed log files publicly** on GitHub or anywhere else.
