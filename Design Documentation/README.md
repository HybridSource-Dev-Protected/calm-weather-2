# CALM Design Documentation

Living index of design documents for the CALM tornado prediction system. All FP-mitigation and CSI-uplift planning lives here.

## Current documents

| Document | Scope | Status | Last updated |
| --- | --- | --- | --- |
| `CALM_FP_Mitigation_Plan.docx` | Master plan — 6 sprints, targets, metrics definitions, change log | Active | 2026-04-23 |
| `CALM_Sprint1_Plan.docx` | Sprint 1 detail — calibration, thresholds, shadow deploy, rollout | Planned (May 11–22) | 2026-04-23 |
| `CHANGELOG.md` | Running change log across all design docs and sprint work | Live | 2026-04-24 |

## Planned documents (by sprint)

| Doc | Sprint | Owner | Due |
| --- | --- | --- | --- |
| `CALM_Sprint0_Plan.docx` | S0 diagnostic foundation | ML | Apr 27 |
| `S1_calibration_method_memo.md` | S1 calibration decision | ML | May 13 |
| `S1_retro.md` | S1 retrospective | All | May 22 |
| `CALM_Sprint2_Plan.docx` | S2 feature gates & regional priors | ML | May 22 |
| `CALM_Sprint3_Plan.docx` | S3 localization & dedup | ML | Jun 5 |
| `CALM_Sprint4_Plan.docx` | S4 retraining | ML | Jun 19 |
| `CALM_Sprint5_Plan.docx` | S5 validate & promote | Product | Jul 3 |
| `runbook_calibration.md` | S1 operational runbook | Ops | May 20 |

## Headline targets

| Metric | Today | S1 exit | Program exit |
| --- | --- | --- | --- |
| FAR | 92.8% | ≤ 78% | ≤ 50% |
| CSI | 7.2% | ≥ 15% | ≥ 45% |
| POD | 93.5% | ≥ 90% | ≥ 85% |

## How to update

1. Open the relevant `.docx` in Word.
2. Make edits. Every plan has an Appendix "Change log" table at the end — add a row with date, author, and what changed.
3. Save in place. This folder is the source of truth; don't fork copies.
4. If a whole new document is needed, drop it here and add a row to the table above so the folder stays navigable.
