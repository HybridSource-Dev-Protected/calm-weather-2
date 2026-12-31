# Vision

<!-- The founder's loose rules for this project. Contributors and their AI tools read this before
they change anything, and the HybridSource App checks each pull request against it. Keep it to a page.
Changes to this file go through the lead. -->

CALM (Climate Assessment & Logging Monitor) helps people understand tornado and severe-weather risk where they live. It brings radar, weather models and official National Weather Service (NWS) alerts into one view, adds its own risk estimate, and shows what that estimate is based on.

This file says what CALM is for, what it will not become, and how it plans to pay for itself. CALM is Fair Source, not open source: anyone can read the code and help improve it, and CALM is offered to users as one hosted site. If you want to contribute, read this first. When an idea and this file disagree, open an issue before you write code.

**CALM is not a warning service.** Always follow NWS warnings and your local emergency officials. Never rely on CALM alone for a safety decision.

## The goal

When severe weather is possible, most people have three questions: Am I safe? When could it reach me? What should I do? CALM should answer them in plain language, on a phone, in seconds. The meteorology behind the answer should be one tap away for people who want it.

CALM is for:

1. People in tornado-prone areas who want a clear answer without learning the jargon.
2. Storm chasers and weather enthusiasts who want the ingredients, radar and reasoning in one place.
3. Emergency managers, broadcasters and researchers who want a second screen, an archive or an API.

When their needs conflict on a main screen, the first group wins. Detail for the others goes one level deeper.

## Principles

These decide what gets merged.

- **Official warnings come first.** NWS alerts are always shown, never hidden, delayed or reworded to look less serious. CALM adds to them and does not compete with them.
- **Honest about uncertainty.** Main screens show risk tiers, not precise-looking percentages. If data is missing, say so. Never fill a gap with an invented value.
- **Every estimate can be explained.** A user should be able to see which ingredients and radar signals raised the risk.
- **Evidence before scoring changes.** Anything that can change a risk score is replayed against past storms before it goes live. A good idea is not enough.
- **Reject bad data.** One implausible radar reading must not create an extreme alert. A filter must also be shown not to hide real rotation.
- **Publish the misses.** Hits, misses and false alarms are public, including the unflattering ones.
- **Safety is never behind a paywall.** See Membership.
- **It has to work on the worst day.** Speed, memory use and recovery from failed data sources matter most during an outbreak, when the load is highest.

## What CALM will not be

- A replacement for NWS warnings, a weather radio or a shelter plan.
- An app that claims to "predict tornadoes", quotes a single accuracy percentage, or says it beats the NWS. Say "risk", "estimate" and "likelihood".
- A source of alarming notifications designed to drive engagement or upgrades.
- A business that sells personal data or location history.
- A product you install and host yourself. There is one CALM for users, and it is the hosted site.
- A general weather app, until the tornado and severe-storm experience is solid.

## Where it stands today

CALM is an early, working project. It currently has:

- a live map with radar, NWS alerts and Storm Prediction Center (SPC) outlooks
- risk estimates built from weather ingredients and a radar model trained on the TorNet dataset
- soundings, hodographs and storm details
- saved places and push notifications
- a statistics page that compares CALM with SPC tornado reports and NWS warnings
- a Docker setup, automated tests and a release process

The weak spots are just as important to know:

- **It misses many storms.** In a December 2026 replay of 150 NWS tornado warnings from 2026, CALM had flagged about a third of them 20 minutes before the warning.
- **The combined neural network is not in use.** No trustworthy trained version exists, and its retraining code has a known fault, so automatic retraining is turned off. Some older pages and docs still describe that network as if it were running.
- **Busy days are slow.** A large scan can take 5 to 9 minutes and nearly fill a 12 GB memory limit.
- **Tornado watches are checked in the wrong place.** CALM uses the center of a state rather than the counties in the watch.
- **Results can vary.** The same weather can score differently between scans, depending on which data finishes downloading first.

## Where help matters most

### 1. Make it trustworthy

- Check watches against the counties they cover.
- Make scans give the same result every time.
- Make large scans faster and lighter.
- Give contributors a replay benchmark they can run on a public sample of past storms.

### 2. Improve the science

- Fix model training so the model that is saved is the one that was trained and tested.
- Evaluate better radar models. In an offline test on held-out storms, MIT Lincoln Laboratory's open TorNet baseline raised far fewer false alarms than CALM's own radar model.
- Test rotation detection that combines several radars.
- Estimate hail and damaging wind, not only tornado risk.

### 3. Make it useful to everyone

- A plain "what should I do right now?" card.
- Storm arrival estimates for a saved place.
- A shelter finder and a family check-in.
- Accessibility: screen readers, color-blind-safe radar and large text.
- Spanish, and a lightweight page for slow connections.

### 4. Broaden carefully

- Better mobile apps, then flash floods, winter storms, heat and smoke.

You do not need to be a meteorologist or a machine-learning engineer. Design, writing, testing, accessibility and documentation are all needed. See ROADMAP.md for more ideas. Where the two differ, this file wins.

## Membership

**Status: planned.** Accounts and payments do not exist yet. Prices and features may change before launch.

Collecting radar, running models and sending alerts costs money every month. A paid membership is meant to cover that and fund development.

Every plan, including Free, is for the hosted CALM site. There is no self-hosted plan, no self-hosted edition and no support for running CALM as your own service. One hosted site means everyone sees the same tested version, and fixes reach everyone at once.

### Always free

These will not move to a paid plan:

- every NWS watch and warning, on the map and as a notification
- CALM's current risk estimates, at every tier, with the reasons behind them
- notifications for High and Extreme CALM estimates near your saved places
- live radar and the current SPC outlook
- safety guidance, including what to do now and where to shelter
- CALM's accuracy record
- accessibility features and supported languages

Free alerts are sent as quickly as paid ones. During dangerous weather there are no upgrade prompts on alert or storm screens. If the free plan ever carries ads, they will not appear on those screens.

### Planned plans

| | Free | Pro | Enterprise |
|---|---|---|---|
| Planned price | $0 | $7.99 a month or $69.99 a year | From $149 a month |
| For | Everyone | Chasers, enthusiasts, larger families | Emergency managers, broadcasters, organizations |
| Everything under "Always free" | Yes | Yes | Yes |
| Saved places | 3 | Unlimited | Unlimited |
| CALM notifications | High and Extreme | Also lower tiers, with custom thresholds | Also custom areas drawn on a map |
| SPC outlooks | Day 1 | Days 1 to 3 | Days 1 to 3 |
| Weather model map layers | CAPE | CAPE, helicity, shear, dewpoint and STP | All layers |
| Soundings, hodographs, radar detail | Basic indices | Full | Full |
| Storm track history | Today | 7 days | 30 days |
| CALM estimate history | 6 hours | 30 days | Full archive |
| Past tornado archive | No | 5 years | 5 years |
| Ads | Possible, never on alert or storm screens | None | None |
| Early access to beta features | No | Yes | Yes |
| API, webhooks and data export | No | No | Yes |
| Team accounts | No | No | Up to 10 people |
| Priority support | No | No | Yes |

Also planned:

- A developer API with a free tier of 1,000 calls a month and paid tiers for more.
- Custom branding as an Enterprise add-on. The safety notice must stay visible.

### The test for a paid feature

A feature can be paid if it adds depth, history, convenience or scale. It must be free if someone without it could be less safe tonight. When it is unclear, it is free.

### Before charging anyone

- Paid features are only available through a paid account on the hosted site.
- Accounts, a privacy policy, terms and an easy way to cancel are in place.
- Every data source allows commercial use, or has been licensed or replaced. For example, RainViewer's public API is for personal and educational use, and Open-Meteo's free API is for non-commercial use.
- The hosted service has shown it can stay up during a major outbreak.

## License

CALM uses the Functional Source License, FSL-1.1-ALv2. The full terms are in LICENSE.md, and they decide if this summary differs.

- You can read the code, change it, share it, and run it for your own internal use, including to develop and test a contribution.
- You cannot offer it to others as a commercial product or service that competes with CALM.
- Each version becomes open source under Apache 2.0 two years after it is released.

Running a copy is allowed by the license, but it is not a CALM plan. It comes without membership features, support or any promise that its alerts work. Use the hosted site for real weather.

## Contributing within the vision

Running CALM locally is for development and testing. See the README for setup.

Go ahead and open a pull request for bug fixes, tests, documentation, accessibility, translations and performance work that does not change results.

Open an issue first for anything that:

- changes risk scores, tiers, alert rules or model weights
- changes when or how people are notified
- adds a data source, a paid service or a large dependency
- collects or stores personal data
- redesigns a main screen
- affects what is free and what is paid

### Changes that affect scoring

Include in the pull request:

1. The problem, with at least one real storm that shows it.
2. A before-and-after replay on past NWS tornado warnings and on storms that did not produce a tornado. Report warnings caught, how early, and false alarms.
3. Results on storms that were not used to tune the change.
4. Any storm that got worse. A change that hides real rotation will usually be declined, even if the average improves.
5. A way to turn the change off.

Never tune on the storms you use to report results, and never build training inputs from the answer.

### Every change

- Keep pull requests small and focused, and add tests for behavior you change.
- Use a pull request title that starts with `feat:`, `fix:`, `docs:`, `ci:` or `chore:`.
- Do not commit keys, personal data, databases or large data files.
- Check that the license of any data, model or code you add allows CALM to use it, including in a paid hosted service.
- Before your first change is merged, you will be asked to accept a short contributor agreement. You keep the copyright to your work and give CALM permission to use it in the hosted service, including paid plans, and to license it with the rest of the code.
- AI-assisted work is welcome. You are responsible for understanding and testing it.

## How decisions are made

CALM is led by its maintainer, darkmatter91, who has the final say on direction, scoring changes, releases, pricing and what runs on the official service. Discussion is open, and decisions that turn down a proposal should come with a reason.

Merging a change does not put it live. Releases are separate, and scoring changes go live only after the maintainer has seen the replay results.

Regular contributors with good judgment may be invited to review or maintain an area. Paying for a membership does not buy influence over safety or scoring decisions.

Forks are allowed within the license. The license does not cover CALM's name or logo, so give a fork its own name. Keep a clear notice that it is not an official warning service.

## Changing this file

Propose changes in an issue. The "Always free" list and the principles are promises to users, so they should change rarely, in public and with an explanation.
