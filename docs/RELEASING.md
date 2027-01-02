# Releases

1. **Open a PR** into `main`. Its title starts with a type: `feat:` (new, raises the
   middle number), `fix:` (raises the last number), or `docs:`, `ci:`, `chore:` (no new
   version by themselves). Add `!` (`feat!:`) for a breaking change.
2. **CI runs**: the app image is built, tested and started, the web build runs, and the
   deploy script is tested.
3. **Merge as many PRs as you like.** Release Please keeps one open PR, "chore(main):
   release X.Y.Z", listing everything merged since the last version.
4. **Merge the release PR** when the bundle is ready. That updates `version.txt` and
   `CHANGELOG.md`, tags the commit and publishes the GitHub release.
5. **Deploy** on the server: `scripts/deploy_release.sh` (`--check` to preview). It backs
   up the database, restarts, checks health and version, and goes back if that fails.
   To return to an earlier release, name it: `scripts/deploy_release.sh v1.1.0`.

The running version is shown at `/health`.

GitHub setting this needs: Settings > Actions > General > Workflow permissions >
"Allow GitHub Actions to create and approve pull requests".
