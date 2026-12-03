# `_legacy/` — retired one-off scripts

Nothing in this directory is called by the build. It holds the one-shot
`fix-*` / `verify-*` / `probe-*` scripts that were written while debugging
a specific app and were then superseded by the consolidated scripts one level
up (`provision-base.sh`, `install-app.sh`, `install-all-apps.sh`,
`fix-install.sh`, `fix-postsetup.sh`, `lib/common.sh`, the seeders and
`verify-deployment.sh`).

**Rule: do not cite or extend anything in here.** When you hit a new problem,
write a current script in `sandbox/scripts/` — or better, fold the general
lesson into `lib/common.sh` (see `sandbox/recipes/README.md` for the same
split between generic logic and app-specific facts).

It is kept only as debugging history. If you need something back, `git log`
still has it either way:

```bash
git log --oneline -- sandbox/scripts/_legacy
```

The old `sandbox/scripts/archive/` directory was merged into this one
(December 2026) so there is a single place for retired scripts.
