# How a search works

One page: the steps from search words to the Board, the module that does each, and what each posting keeps.

## The pipeline

| Step | What happens | Module (`jobgambit/core/`) |
|---|---|---|
| 1. Queries | The person's titles and search words per job type and board; how far each search looks back; a word cut off at a board's cap goes first | `queries.py` |
| 2. Boards and sites | Every board searched with the words (in parallel), the feeds once a run, each company career site scanned whole (at most once a day) | `search.py` (`run`, `_run`), `boards.py` (JobSpy boards, caps, remote feeds), `ats.py` (hiring-system readers, `SCANNERS`, detection), `pages.py` (plain pages, sitemaps), `net.py` (fetching), `countries/<cc>/sources.py` (the country's boards and feeds), `sites.py` (which career sites) |
| 3. Store | New postings only: one job on several boards is stored once, with every source that found it; postings abroad are filed away | `store.py`, `sources.py` (`job`, `job_key`, `slug`, `clean_title`) |
| 4. Judge | Each posting scored: title, skills (from its text), level, and how like the CV it is; a reason when it is filed under Less relevant | `score.py` (`Matcher.assess`), `lines.py` (a text as weighted lines), `places.py` (cities, countries, distance, language, deadline), `skillmap.py` |
| 5. Read | Texts fetched for postings that came without one (closest to the CV first), and judged again from them; open Board postings re-checked | `enrich.py`, `liveness.py` (is it still open) |
| 6. Second look | One AI run over the borderline postings filtered today; it only adds | `second_look.py` |
| 7. Board | The open postings, the Less relevant list with its reasons, each score's parts | `app/jobs_api.py`, `pages/tabs/board.html` |
| 8. Audit | 10 hidden postings a day to label; from the labels, what the filter still hides | `audit.py`, `app/coverage_api.py` |
| — | Judging every stored posting again after a settings or CV change, or once after an update | `rescore.py` |
| — | The Coverage page: what each source finds, cut-off words, career sites, the audit's estimate | `coverage.py` |

State between runs: `jobs/search_state.json` (`last_q`: when each word last ran; `queries`: what each search found and
whether it hit the cap; `health`: each source's last result; `probed`: company names checked on hiring systems).

## What a posting keeps (`jobs.data`)

| Key | Meaning |
|---|---|
| `language` | The posting's language |
| `fit` | The score's parts: title, experience, skills (or none before the text is read), level, evidence (`text` / `title`), quotes |
| `seen` | Every other source that found it, with the first date |
| `site_url`, `apply_url` | The company's own page for it; the board's apply link |
| `checked` | When a re-check last found it open |
| `read` | The page answered without a text: not asked again |
| `kept` | The person put it on the Board: a re-judge never hides it again |
| `pick`, `looked` | The AI second look brought it back (and why) / looked at it |
| `audit` | Drawn for the daily audit: day, group, group size, score, and the person's label |
| `skip` | Why the person skipped it, when they said |
| `ai` | The optional AI ranking's score and why |
| `applicants` | How many applied (LinkedIn) |
| `missed`, `missed_why` | Added by hand because the search had missed it |

## Personal-only

Some parts are for the developer's own use and are left out of the public release.
