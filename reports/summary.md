# PR Compliance Audit Summary

**Repository:** `home-assistant/core`  
**Window Covered:** 2026-12-07 01:12 UTC to 2026-12-13 23:19 UTC (607 merged PRs)

## Headline Results

| Metric | Passed / Count | Rate |
|---|---|---|
| **Overall Compliant** (review + checks) | 540 / 607 | **89.0%** |
| **Code Review Passed** | 589 / 607 | 97.0% |
| **Automated Checks Passed** | 556 / 607 | 91.6% |
| Non-compliant: review only | 16 | 2.6% |
| Non-compliant: checks only | 49 | 8.1% |
| Non-compliant: both failed | 2 | 0.3% |

![PR Compliance Overview](compliance_chart.png)

## Key Findings & Risk Signals

* **Merge speed:** Median time from open to merge was **7.38 hours** (average: **140.7 hours**).
* **Unresolved change requests:** **1** PR was merged while a reviewer still had an open change request.
* **Stale approvals:** **24** PR(s) were approved on an earlier commit, then updated before merge without a fresh approval.
* **Self-merged without review:** **11** PR(s) were merged by their own author with zero qualifying human approvals.
* **Bot-authored PRs:** **24** PR(s) were opened by automation/bots (bots are excluded from counting as human reviewers).
* **Check reliability:** **315** PR(s) required at least one CI check re-run; **0** PRs had zero checks configured.

## Top 5 Authors with Non-Compliant Merges

| Author | Non-Compliant PRs | Total Merged PRs | Non-Compliance Rate | Failure Breakdown |
|---|---|---|---|---|
| `emontnemery` | 8 | 34 | 23.5% | 5 review, 4 checks |
| `chemelli74` | 4 | 18 | 22.2% | 0 review, 4 checks |
| `joostlek` | 4 | 17 | 23.5% | 1 review, 3 checks |
| `frenck` | 3 | 3 | 100.0% | 0 review, 3 checks |
| `renovate[bot]` | 2 | 24 | 8.3% | 0 review, 2 checks |

## Non-Compliant Pull Requests

| PR | Author | Time to Merge (hrs) | Failure Reason | Title |
|---|---|---|---|---|
| [#188283](https://github.com/home-assistant/core/pull/188283) | `synesthesiam` | 1107.62 | Checks: 1 failed (Run tests Python 3.14.10 (8)) | Add audio input and output to conversation agents |
| [#188837](https://github.com/home-assistant/core/pull/188837) | `renovate[bot]` | 1071.88 | Checks: 1 failed (Run tests Python 3.14.10 (10)) | Update httpx2 to 2.17.0 |
| [#189493](https://github.com/home-assistant/core/pull/189493) | `jbouwh` | 1002.57 | Checks: 1 failed (codecov/project) | Add a notify entity to Kodi and deprecate the YAML notify platform |
| [#191872](https://github.com/home-assistant/core/pull/191872) | `joostlek` | 711.02 | Review: approved on older commit only | Add pylint check for tests creating flow handlers directly |
| [#192858](https://github.com/home-assistant/core/pull/192858) | `lboue` | 528.62 | Review: approved on older commit only, self-merged without review | Add Matter MeterIdentification cluster sensors |
| [#193354](https://github.com/home-assistant/core/pull/193354) | `XiyeNishino` | 440.23 | Checks: 1 failed (codecov/project) | Add Tuya meter raw phase channel sensors |
| [#193399](https://github.com/home-assistant/core/pull/193399) | `cereal2nd` | 429.46 | Checks: 1 failed (Run tests Python 3.14.10 (10)) | Add heat energy type to the energy dashboard |
| [#193823](https://github.com/home-assistant/core/pull/193823) | `Mephisto090` | 349.98 | Checks: 1 failed (codecov/project) | Add Tuya litter box controls |
| [#194401](https://github.com/home-assistant/core/pull/194401) | `DHaak93` | 289.82 | Checks: 1 failed (Run prek checks) | Add Tuya mc door sensor (jjjrjmwkan8ixzob) test fixture |
| [#194402](https://github.com/home-assistant/core/pull/194402) | `DHaak93` | 289.95 | Checks: 1 failed (codecov/project) | Add Tuya door contact binary sensor for mc category |
| [#195355](https://github.com/home-assistant/core/pull/195355) | `usarid` | 209.37 | Checks: 1 failed (Check mypy) | Bump opower to 0.25.0 |
| [#195733](https://github.com/home-assistant/core/pull/195733) | `Bre77` | 290.75 | Review: approved on older commit only | Refresh a rejected Teslemetry token before starting reauth |
| [#195947](https://github.com/home-assistant/core/pull/195947) | `XiyeNishino` | 123.31 | Review: approved on older commit only; Checks: 1 failed (codecov/project) | Add Tuya String breaker fixture |
| [#196101](https://github.com/home-assistant/core/pull/196101) | `MTrab` | 167.66 | Review: unresolved change request | Reload Fuelprices.dk once after config flow changes |
| [#196362](https://github.com/home-assistant/core/pull/196362) | `starkillerOG` | 198.38 | Checks: 1 failed (codecov/patch) | Invert the awning position in Motionblinds |
| [#196480](https://github.com/home-assistant/core/pull/196480) | `emontnemery` | 93.84 | Checks: 1 failed (Run prek checks) | Validate device automations with schema when config entry is not loaded |
| [#196486](https://github.com/home-assistant/core/pull/196486) | `Vortitron` | 241.13 | Checks: 1 failed (codecov/project) | Fix Trafikverket Train reauth looking up the station by name |
| [#196730](https://github.com/home-assistant/core/pull/196730) | `frenck` | 72.16 | Checks: 1 failed (Run tests Python 3.14.10 (4)) | 2026.12.1 |
| [#196736](https://github.com/home-assistant/core/pull/196736) | `MartinHjelmare` | 78.64 | Review: approved on older commit only, self-merged without review | Use new discovery schemas for remaining Z-Wave selects |
| [#196829](https://github.com/home-assistant/core/pull/196829) | `aryamangodara` | 41.83 | Checks: 2 failed (codecov/project, codecov/project) | Add diagnostics to MeteoAlarm |
| [#196868](https://github.com/home-assistant/core/pull/196868) | `cmatte` | 134.12 | Review: approved on older commit only | Let Z-Wave JS know the serial port of an external Z-Wave server |
| [#196874](https://github.com/home-assistant/core/pull/196874) | `tux1337` | 35.53 | Checks: 1 failed (Check hassfest) | Use the typed config entry throughout the Tasmota integration |
| [#197030](https://github.com/home-assistant/core/pull/197030) | `matrixd2` | 87.84 | Checks: 1 failed (codecov/patch) | Bump yolink-api to 0.7.2 and move device logic to the library |
| [#197066](https://github.com/home-assistant/core/pull/197066) | `emontnemery` | 4.16 | Review: approved on older commit only, self-merged without review; Checks: 1 failed (Run tests Python 3.14.10 (6)) | Make cv.renamed return a renamed copy instead of renaming in place |
| [#197068](https://github.com/home-assistant/core/pull/197068) | `emontnemery` | 3.66 | Review: approved on older commit only, self-merged without review | Don't mutate the config in place in cv.deprecated and cv.removed |
| [#197098](https://github.com/home-assistant/core/pull/197098) | `emontnemery` | 0.32 | Checks: 1 failed (Run prek checks) | Fix flaky fritz test |
| [#197101](https://github.com/home-assistant/core/pull/197101) | `emontnemery` | 3.84 | Checks: 1 failed (codecov/project) | Mark repair-issues as done in Enphase Envoy quality scale |
| [#197179](https://github.com/home-assistant/core/pull/197179) | `emontnemery` | 24.56 | Review: approved on older commit only, self-merged without review | Guard against public config validation validators mutating input |
| [#197320](https://github.com/home-assistant/core/pull/197320) | `epenet` | 1.26 | Checks: 1 failed (Run tests Python 3.14.10 (2)) | Deprecate the old button and input_button constants |
| [#197325](https://github.com/home-assistant/core/pull/197325) | `Noltari` | 1.09 | Checks: 1 failed (Run tests Python 3.14.10 (2)) | Update aioairzone to v1.2.1 |
| [#197365](https://github.com/home-assistant/core/pull/197365) | `emontnemery` | 27.29 | Review: approved on older commit only, self-merged without review | Log the file and line of automation and script validation errors |
| [#197372](https://github.com/home-assistant/core/pull/197372) | `alexdonzel` | 68.82 | Checks: 1 failed (codecov/patch) | Only offer the Alexa HLS camera stream when the camera has HLS |
| [#197418](https://github.com/home-assistant/core/pull/197418) | `varunbhandarii` | 21.75 | Checks: 1 failed (Build hassfest package) | Report zero DSMR event counters instead of unknown |
| [#197429](https://github.com/home-assistant/core/pull/197429) | `MartinHjelmare` | 14.29 | Review: approved on older commit only, self-merged without review | Offer only settable modes in the Z-Wave door lock mode select |
| [#197454](https://github.com/home-assistant/core/pull/197454) | `balloob` | 0.13 | Review: self-merged without review | Stabilize the ZoneMinder YAML import test for an existing entry |
| [#197462](https://github.com/home-assistant/core/pull/197462) | `synesthesiam` | 19.98 | Review: approved on older commit only | Add a Live voice agent to Google Generative AI |
| [#197468](https://github.com/home-assistant/core/pull/197468) | `balloob` | 14.52 | Checks: 1 failed (ha-bot) | Fix custom wake word and ffmpeg proxy errors of ESPHome satellites |
| [#197488](https://github.com/home-assistant/core/pull/197488) | `repires` | 35.38 | Checks: 1 failed (codecov/patch) | Retry Aprilaire setup when the connection drops during a setup read |
| [#197522](https://github.com/home-assistant/core/pull/197522) | `hasan2733` | 21.0 | Checks: 1 failed (codecov/project) | Fix Portainer device removal identifiers |
| [#197532](https://github.com/home-assistant/core/pull/197532) | `emontnemery` | 2.04 | Review: approved on older commit only, self-merged without review | Check device automation static schemas in tests |
| [#197580](https://github.com/home-assistant/core/pull/197580) | `noamokman` | 45.42 | Checks: 1 failed (Check pylint on tests) | Bump pyElectra to 2.5.0 |
| [#197590](https://github.com/home-assistant/core/pull/197590) | `jbouwh` | 22.9 | Review: approved on older commit only, self-merged without review | Report home zone in in_zones for MQTT tracker state topic |
| [#197601](https://github.com/home-assistant/core/pull/197601) | `joostlek` | 0.17 | Checks: 1 failed (codecov/patch) | Use self.coordinator in ld2410_ble entities |
| [#197605](https://github.com/home-assistant/core/pull/197605) | `joostlek` | 0.24 | Checks: 1 failed (codecov/patch) | Use self.coordinator in tado entities |
| [#197628](https://github.com/home-assistant/core/pull/197628) | `balloobbot` | 0.88 | Review: approved on older commit only | Bump ring-doorbell to 0.11.0 |
| [#197689](https://github.com/home-assistant/core/pull/197689) | `TimoPtr` | 1.67 | Checks: 1 failed (Audit licenses (3.14.10)) | Bump intesis-gw-modbus to 0.4.0 |
| [#197692](https://github.com/home-assistant/core/pull/197692) | `chemelli74` | 0.77 | Checks: 1 failed (Audit licenses (3.14.10)) | Bump aiovitesy to 1.4.9 |
| [#197693](https://github.com/home-assistant/core/pull/197693) | `chemelli74` | 0.73 | Checks: 1 failed (Audit licenses (3.14.10)) | Bump aiocomelit to 3.0.2 |
| [#197694](https://github.com/home-assistant/core/pull/197694) | `chemelli74` | 0.64 | Checks: 1 failed (Audit licenses (3.14.10)) | Bump midea-local to 15.5.0 |
| [#197695](https://github.com/home-assistant/core/pull/197695) | `chemelli74` | 0.58 | Checks: 1 failed (Audit licenses (3.14.10)) | Bump aiohpprinter to 3.9.0 |
| [#197772](https://github.com/home-assistant/core/pull/197772) | `frenck` | 0.42 | Checks: 1 failed (Run mysql:8.0.32 tests Python 3.14.10) | Use meteorjson as a drop-in replacement for orjson |
| [#197778](https://github.com/home-assistant/core/pull/197778) | `frenck` | 0.89 | Checks: 2 failed (Run mariadb:12.3.3 tests Python 3.14.10, Run tests Python 3.14.10 (4)) | 2026.12.2 |
| [#197788](https://github.com/home-assistant/core/pull/197788) | `kbickar` | 21.24 | Checks: 3 failed (Run mariadb:10.3.32 tests Python 3.14.10, Run mariadb:11.4.9 tests Python 3.14.10, Run mariadb:11.8.8 tests Python 3.14.10) | Bump asyncsleepiq to v1.9.2 |
| [#197794](https://github.com/home-assistant/core/pull/197794) | `joostlek` | 0.35 | Checks: 4 failed (Run mariadb:10.3.32 tests Python 3.14.10, Run mariadb:11.4.9 tests Python 3.14.10, Run mariadb:12.3.3 tests Python 3.14.10, Run mysql:8.0.32 tests Python 3.14.10) | Bump mill-local to 0.8.1 |
| [#197813](https://github.com/home-assistant/core/pull/197813) | `balloobbot` | 0.45 | Checks: 1 failed (Run mariadb:10.6.10 tests Python 3.14.10) | Bump hass-nabucasa to 2.10.0 |
| [#197817](https://github.com/home-assistant/core/pull/197817) | `Linkplay2020` | 7.07 | Checks: 1 failed (Run mariadb:11.8.8 tests Python 3.14.10) | Bump wiim to 0.4.2 |
| [#197834](https://github.com/home-assistant/core/pull/197834) | `erwindouna` | 2.61 | Checks: 1 failed (Check pylint on tests) | Bump pysma to 1.1.16 |
| [#197842](https://github.com/home-assistant/core/pull/197842) | `bieniu` | 8.7 | Checks: 1 failed (Check pylint on tests) | Bump accuweather to 6.0.0 |
| [#197860](https://github.com/home-assistant/core/pull/197860) | `Molier` | 6.46 | Checks: 1 failed (Check pylint on tests) | Bump energyid-webhooks to 0.0.18 |
| [#197897](https://github.com/home-assistant/core/pull/197897) | `natekspencer` | 1.87 | Checks: 1 failed (Run tests Python 3.14.10 (10)) | Bump pybalboa to 1.2.0 |
| [#197899](https://github.com/home-assistant/core/pull/197899) | `edenhaus` | 1.62 | Checks: 1 failed (Run postgres:18.7 tests Python 3.14.10) | Bump deebot-cleint to 18.9.0 |
| [#197916](https://github.com/home-assistant/core/pull/197916) | `natekspencer` | 20.07 | Checks: 1 failed (Run tests Python 3.14.10 (7)) | Bump pybalboa to 1.3.0 |
| [#197935](https://github.com/home-assistant/core/pull/197935) | `timlaing` | 33.78 | Checks: 1 failed (Run tests Python 3.14.10 (7)) | Bump pyicloud to 2026.12.0 |
| [#198001](https://github.com/home-assistant/core/pull/198001) | `zweckj` | 16.74 | Review: approved on older commit only, self-merged without review | Add water heater platform to La Marzocco |
| [#198060](https://github.com/home-assistant/core/pull/198060) | `renovate[bot]` | 8.41 | Checks: 1 failed (Run tests Python 3.14.10 (1)) | Update types-pexpect to 4.9.0.20261205 |
| [#198085](https://github.com/home-assistant/core/pull/198085) | `darkrain-nl` | 0.42 | Checks: 8 failed (Check pylint on tests, Run mariadb:10.11.2 tests Python 3.14.10, Run mariadb:10.3.32 tests Python 3.14.10, Run mariadb:10.6.10 tests Python 3.14.10, Run mariadb:11.4.9 tests Python 3.14.10, Run mariadb:11.8.8 tests Python 3.14.10, Run mariadb:12.3.3 tests Python 3.14.10, Run mysql:8.0.32 tests Python 3.14.10) | Bump sofar-modbus to 0.33.1 |
| [#198086](https://github.com/home-assistant/core/pull/198086) | `darkrain-nl` | 0.05 | Checks: 1 failed (Check pylint on tests) | Revert the apt cache action update to v2.0.3 |

## Data Quality

* **Duplicate PR rows:** 0
* **Missing `merged_at` timestamps:** 0
* **PRs with zero checks configured:** 0
* **Extract window (manifest):** 2026-12-07 to 2026-12-13
* **PRs found / fetched / cached:** 607 found — 0 fetched this run, 607 skipped (already saved)
* **Extract failures:** 0
* **API calls (latest run):** 7 (counts only PRs fetched in the latest run, not cached PRs)
* **Rate-limit waits (latest run):** 0
* **Extract finished at:** `2026-12-23T13:14:30.483141+00:00`

## Methodology & Limitations

* **Chart time buckets:** Used daily UTC buckets (auto-selected because the dataset spans 6.9 days; uses 6-hour up to 3 days and weekly above 21 days).
* **Pre-merge cutoff:** Only reviews submitted at or before `merged_at` are evaluated; bots, self-reviews, and plain comments cannot satisfy review approval.
* **Check deduplication:** Re-run GitHub Actions jobs are deduplicated by job `name` (keeping the highest numeric `id`). Both `success` and `skipped` count as passing.
* **Conservative check scope:** Branch-protection required-check rules typically require admin access to read via the GitHub API, so every reported check run and external commit status is evaluated rather than only required checks. Some check-only failures may therefore reflect non-blocking jobs.
