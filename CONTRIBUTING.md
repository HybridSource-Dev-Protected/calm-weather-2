# Contributing to CALM

Thanks for helping. Read [VISION.md](VISION.md) before you start: it says what CALM is for and what gets merged. If this guide and VISION.md disagree, VISION.md wins.

## Pick an issue

Comment `/claim` on an open issue to take it, or `/unclaim` to let it go.

## Set up

Follow the [setup section in the README](README.md#setup). Running CALM locally is for development and testing only.

## Pull request or issue first?

Go straight to a pull request for bug fixes, tests, documentation, accessibility, translations and performance work that does not change results.

Open an issue before you write code for anything that:

- changes risk scores, tiers, alert rules or model weights
- changes when or how people are notified
- adds a data source, a paid service or a large dependency
- collects or stores personal data
- redesigns a main screen
- affects what is free and what is paid

Changes that affect scoring also need replay evidence. See [Changes that affect scoring](VISION.md#changes-that-affect-scoring).

## Open a pull request

- Keep it small and focused, and add tests for behavior you change.
- Start the title with `feat:`, `fix:`, `docs:`, `ci:` or `chore:`.
- Put `Closes #N` in the description, with the issue's number.
- Do not commit keys, personal data, databases or large data files.
- Check that the license of any data, model or code you add allows CALM to use it, including in a paid hosted service.

Before your first change is merged, you will be asked to accept a short contributor agreement.

AI-assisted work is welcome. You are responsible for understanding and testing it.
