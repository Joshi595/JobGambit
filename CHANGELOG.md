# Changelog

## 0.49.3 (2026-12-01)

- **Needs you no longer says the email check is broken when it isn't.** With the check set to run every 5 hours, the
  red "hasn't worked since …" line came up 3 hours after each check, for 2 of every 5 hours. It now waits as long as the
  app's own watchdog does: the check's interval and an hour more.


## 0.49.1 (2026-11-30)

- Two libraries updated for their security fixes: soupsieve (4.1.3) and opentelemetry-api (1.45.2).
- `jobgambit source-test` also runs the feeds only PhD seekers get, instead of reporting them as empty.
- The code passes its lint checks again.

## 0.49.0 (2026-11-29)

- **Help › Give feedback** opens the project's Discussions, where you can say what broke or what is missing, and
  **Star on GitHub** opens the project page.
- **A web page for JobGambit, in English and German** (joshi595.github.io/JobGambit), and a demo clip at the top of the
  README. The README now says what is true since 0.23: ChatGPT works as your AI plan; Google's stays in beta.
- The installers take `JOBGAMBIT_AI=1`-`4` as the answer to "Which AI plan do you have?", for installs no one watches.
  Each change is now tested by installing it on clean Windows, macOS and Linux machines.







## 0.44.0 (2026-11-26)

- **The email check no longer runs at every app start** when you set it to every few hours: the watchdog that catches
  a stopped check now waits for its interval and an hour more (it ran a full check, with its AI reading, after 3 hours).
- **Installing an update compacts the database** once the app is stopped and backed up (37% of its 1 GB was free space).



## 0.41.0 (2026-11-26)

- A request that takes over a second is written to the log, with its address and time.

## 0.40.6 (2026-11-25)

- **A CV entry with no bullet points may end a page before a new section.** The layout check called it a title cut
  off from its lines and stopped the application.

## 0.40.5 (2026-11-25)

- The install script waits for a search or email check that runs without the app window, instead of stopping it.






## 0.39.0 (2026-11-24)

**Installing, backing up and restoring**
- **There is a restore now:** quit the app, then `jobgambit restore <backup.zip>`. The data folder it replaces is kept
  beside it, and the browser sign-ins and uploads carry over. A backup from a newer version is refused.
- A backup is written beside its final name and takes that name only when complete: a failure never leaves half a
  backup. It now includes the email check's memory (a restore without it read two weeks of mail again).
- The log keeps its history: past 1 MB it becomes `app.log.1` and a new one starts (it used to wipe itself).

**Lists that scale, and failures you can see**
- **Less relevant opens in under a second.** It loaded all 89,000 hidden postings at once (81 MB); it now loads 100 at
  a time (about 80 KB), filtered and sorted by JobGambit, and each reason shows how many postings it holds.
- The Board remembers its section, filters and scroll position, also after a reload.
- A page that can't load says so, with Try again, instead of showing the previous page. Backup, open folder, exports,
  the problem report and quitting say when they fail. A toast with choices stays 20 seconds, and while you point at it.
- An application without a link opens its details with the keyboard too.

**Nothing lost between the app and its scheduled runs**
- The search, the re-judge, the email check and the alert outbox each run once at a time across the app and its
  scheduled tasks, with a lock the computer frees even when a run is killed (a stale lock could block every search).
  An alert can no longer go out twice.
- Adding a posting by link, changing the search time and deleting everything no longer freeze the app meanwhile.
  Quitting during a search asks first. An update stops after 10 minutes instead of waiting forever.

**Search**
- The Coverage page opens again in a blink (it took about 5 seconds every time) and finds your preferred employers'
  sites under their other names (RWTH's full name and karriere.nrw; KIT is no longer mistaken for another company).
- Career sites on Ashby, Lever and SmartRecruiters now say the country their hiring system names, so a job abroad
  listed as "Remote" is told.
- Readers for older SuccessFactors sites (IAV, EDAG) and for dSPACE's job finder.
- remoteok is no longer searched (nothing in 31 runs; mostly US-only jobs), and sources taken out leave the health list.

**Inside**
- Every push runs the lint, the tests that need no browser and the release check; a release is published only from a
  commit that passes them. `jobgambit source-test` ends with an error when a source found nothing.
- The README describes the app as it is now (German, Coverage, the score explanation, the check of hidden postings).

## 0.38.0 (2026-11-24)

- **The search no longer undoes what the app saved while it ran.** It saved the state it had loaded at its start, up
  to two hours later; a finished re-judge could be forgotten (and all postings judged again), or the once-only check of
  stored links run again on every search. Each part of the app now saves only its own part of that file.
- Postings hidden for a reason no score can change (abroad, excluded word, another job type, too old, expired) are
  decided first, before anything else is worked out for them.
- Counting and listing postings is quicker: the database has an index on what the Board and the counts ask for.

## 0.37.0 (2026-11-24)

- **A reply never undoes what you set by hand.** The email check reads your applications, then reads new mails for
  a few minutes; a status or note you changed meanwhile was overwritten by its old copy. It now records each reply on
  the application as it is at that moment, and the step a mail means (an interview, a rejection) follows your newer
  status.
- **Two interview reminders due in the same hour both go out.** One used to block the other, so the first was sent
  every hour and the second never.
- **A follow-up goes to an address this application's emails or its posting showed.** Any other address asks you
  first.

## 0.36.2 (2026-11-24)

- Inside: the tests can no longer reach the internet, a test that hangs ends the run after 5 minutes, and a lint
  check (`ruff`) catches misspelled and leftover names before they ship. `tools/check.ps1` runs both. Nothing changes
  in what you see.

## 0.36.1 (2026-11-22)

- **German jobs listed together with places abroad are back.** Since 0.35 a posting was judged by the first place it
  named, so "Paris / Amsterdam / Munich / London" or "Remote Canada; Remote Germany" went under Outside your countries,
  and so did "München, BY" (Bavaria's code was read as Belarus). A posting with any place in your country stays now.
  Stored postings are judged again once after the update.
- Searches that hit a board's limit no longer crowd out LinkedIn's other words, and a removed search word stops
  counting as cut off.
- A posting the AI second look brought back returns to the Board when the reason that hid it again goes away.
- The check of hidden postings counts a week as 7 days, draws no jobs abroad, and counts only applications, starred
  and queued postings as ones you went for.

## 0.36.0 (2026-11-22)

- Inside: the job sources and the score code are split by task as well (fetching pages, job boards, hiring systems,
  plain career pages, open or closed, places, a posting's lines). Nothing changes in what you see.

## 0.35.0 (2026-11-22)

- **More employers' own career sites are read:** FEV (its jobs abroad are now recognised as abroad), Mobileye (on
  Lever's European server), Forvia with Hella (a hiring system JobGambit couldn't read before), and Universität
  Stuttgart, whose site answered nothing to the country filter.
- Inside: the search code is split by task (what is searched, storing, reading postings, judging again, the AI's
  second look). Nothing changes in what you see.

## 0.34.1 (2026-11-22)

- **Porsche and Daimler Truck career sites are read.** Their sites run the same hiring system as Mercedes-Benz, but
  its country filter uses each company's own numbers, so they answered with nothing. Postings are now kept by their
  country's name: Porsche lists 639 German postings, Daimler Truck 286 (22 Nov).

## 0.34.0 (2026-11-22)

- **Only jobs in your countries.** Company career sites list jobs worldwide, and postings in "Brazil", "Canada" or
  "Newtown Square, us" reached the Board: only city names were recognised. Country names (English and German) and
  country codes count now, so a job abroad goes under Less relevant › Outside your countries (421 postings on 22 Nov).
  A place that can't be told ("Remote", "2 Locations") stays.

- **Check 10 hidden postings a day.** The Board shows 10 postings the filter hid this week, drawn at random from each
  kind of hiding (judged on the title, just under your minimum, off-topic, an excluded word…): mark each **Good one**,
  **Rightly hidden** or **Not sure**. A good one goes to your Board and stays. From your answers JobGambit estimates
  how many postings you'd want the filter still hides each week, with a range.
- **A skip can say why.** The Skipped message offers one-click reasons (too senior, language, not my field, place,
  company, other). Never required; your reasons will later set how much each warning counts.
- **The score explains itself.** Click a posting's score: four bars show what it is made of (title, skills, level,
  and how like your CV it is), and each warning quotes the words it rests on ("at least 5 years of experience…"). A
  posting judged on its title alone says **Title only** (its text isn't read yet) or **No text found**. Stored postings
  are judged again once after the update.
- **New Coverage page.** What the search sees and may miss: what each source found and what only it found, search
  words cut off at a board's limit or never searched, the share of fitting postings whose titles hold none of your
  words, how many career-site postings the boards also had, your preferred employers' career sites, postings waiting
  to be read, and the audit's estimate of what the filter hides.
- **Searches cut off at a board's limit come first.** A word whose search came back full (LinkedIn returns at most 50)
  is searched first next time and looks back only to its last search; boards other than LinkedIn get one more search
  a run for it. Each search's count is kept, and so is every source that found a posting.
- **GermanTechJobs** (about 1,300 tech postings with their texts) is read every run.
- Twice as many company names are looked up on the common hiring systems each run (120).

## 0.33.0 (2026-11-22)

- **A posting the AI second look brings back stays on the Board.** Its picks were filed away again by the next
  re-judge (none of the 7 runs in October left one). A pick now holds against the keyword rules it overruled; your own
  excluded words, job types and age limit still apply.
- **The AI second look sees what a posting asks for.** For a posting whose text was read, its three main requirements
  go along with its title.
- **Companies you add to `companies.yaml` later are scanned.** The file was read once only.

## 0.32.0 (2026-11-21)

- **Job descriptions are saved as they are read.** Since 31 Oct the Board check read thousands of posting pages and
  saved nothing: it kept every page for one write at the end, and no run got there. Now every 300 pages are saved, so
  postings filtered on their title alone are judged from their text again, and closed postings leave the Board.
  Postings up to your Maximum age (not only 14 days) are read; a page with no text is not asked again, and no site is
  asked for more than 200 pages a run.
- **Workday career sites are read in full, in your country.** Workday gives the number of postings on its first page
  only, so JobGambit read 40 postings of each Workday company (NVIDIA, Aptiv, Valeo, Magna, Airbus…), from anywhere in
  the world. It reads every page now, filtered to your country, and two Workday sites at a time (asked all at once,
  91 of 119 answered with empty pages on 21 Nov). SmartRecruiters and SuccessFactors sites filter by country too.
- A company whose career site keeps failing (a moved Personio address) is looked for again on the hiring systems.
- **A job posted again reaches the Board.** A repost of an expired or too-old posting, or a copy with a text of one
  judged on its title alone, is judged again instead of being skipped as already known.
- **"PhD & Postdoc positions" are no longer hidden by the word Postdoc.** An excluded word that is itself a job type
  spares a title that also names a type you look for; "Postdoc in Robotics" stays excluded.
- The years a posting asks for: "4-6 years" counts as 4 (it was read as 6), and number words count ("fünf Jahre",
  "three years").
- **The AI second look covers the borderline.** It now reads the postings of the last two days that the keyword rules
  filed as off-topic or weak, with or without a text, best first, each once (at most 300 a day, one economy-level
  answer). It only brings postings back; it never filters one.
- **Career sites without a hiring system.** A small firm's site built with Wix, Webflow or WordPress often lists its
  jobs only in its sitemap. "Add a company" with its careers page now finds them there (Spleenlab: 10 postings).
- The name check also looks at companies whose only posting was judged off-topic, and on join.com, Teamtailor, Breezy
  and BambooHR.
- A posting you add by link that the search had missed says whether the search had seen it (and filed it as what) or
  never saw it.

## 0.31.4 (2026-11-20)

- **One odd job page no longer stops the Board check.** A posting whose address came as a list inside a list ended
  the check of every Board posting (20 Nov); such an address is read now, and a page that still can't be read stays
  "not confirmed open" while the others are checked.
- A search started in the app that fails says why in app.log, as the scheduled one does.

## 0.31.3 (2026-11-20)

- **A search keeps the app open until it is done.** The app closes itself 10 minutes after its last tab closed; a
  search started from the app (Search now) with no tab left open was cut off before it re-checked the Board.



## 0.31.0 (2026-11-19)

- **A shorter Board: good, recent postings only.** Two new settings in Settings › Search: postings scoring under the
  *Minimum score* (35 by default) or posted more than *Maximum age* days ago (45 by default) go to Less relevant.
  Nothing is deleted, and postings you starred or moved to the Board yourself stay.
- **Closed postings leave sooner.** Board postings are checked every 3 days instead of weekly (no AI: one page
  request each). LinkedIn postings are checked on LinkedIn's public page, which says "No longer accepting
  applications", instead of the login wall that could never tell.
- A posting no check could confirm open for a week (a site that blocks checks) shows **Not confirmed open**.



## 0.30.0 (2026-11-19)

- **One log.** The daily search and the hourly email check, which run without a window, now write what they did and
  why they failed to app.log (Help's problem report includes it), as do the app's own background steps. Saved
  passwords never appear in it.
- The search no longer overwrites a posting you changed while it was reading it (marked applied, a note, a queue), and
  its state files are always written whole: a crash never leaves half a file.



## 0.28.0 (2026-11-18)

- **Claude and ChatGPT behave the same.** Every AI call keeps the cost level it was started with, also when several
  run at once; one test now holds both AIs to the same answers, errors and token figures.
- **At your AI's usage limit the email check stops asking it** for the rest of that check; the rules sort the other
  mails instead of trying the AI once per mail.
- ChatGPT's token use counts the size of the answer format it was given, as Claude's does.



## 0.23.0 (2026-11-12)

- **ChatGPT works as your AI plan**: JobGambit finds ChatGPT's Codex when it came with the ChatGPT VS Code extension,
  runs it with no tools, no web search and none of your own Codex settings, on a model your cost level picks, and shows
  its token use in Settings (ChatGPT reports no price). It is out of beta, and Help says whether it is signed in.


## 0.22.5 (2026-11-12)

- **Settings › AI usage lists AI calls only**: the app's own bookkeeping rows no longer show there as steps.








## 0.20.1 (2026-11-09)

- **Calmer pages.** On the Board, each posting's Apply is a quiet button that turns primary on the posting you're on;
  My applications' "Apply myself" and the Apply page's "Change the documents" are no longer primary next to the main
  action. Small grey text is darker, readable to WCAG AA in light and dark mode. Small icon buttons are finger-sized on
  touch screens.
- **Search reads more postings right.** A German date with the full year ("23.10.2026") counts for the 60-day age
  filter, and a page saying "nicht mehr vakant" marks the posting closed.





## 0.18.7 (2026-11-09)

- **A logo of its own**: two squares, the one left behind and the one moved to, a gambit's first move. It shows in the
  sidebar, the browser tab and the desktop shortcut (new installs; reinstall to get it on an existing shortcut).


## 0.18.5 (2026-11-08)

- oauthlib 4.0.1: fixes a known security issue (CVE-2026-49272) in a library that notifications (apprise) use.

## 0.18.4 (2026-11-07)

- A word in a mail's legal footer no longer files a receipt as a rejection ("anderweitig" now needs a decision around it).
- A receipt for an application kept as not sent moves it to applied: it went out.


## 0.17.18 (2026-11-06)

- A CV uses its pages: the word target now matches what two full pages hold (it was far too low), and automatic fixes cut only
  what runs over. With room left on the last page, lines the writer removed come back, courses first, and a page that stays
  half empty shows as a warning. No AI for any of this.
- A Profile with one flagged term stays the one written for this job, with a warning, instead of being replaced by the first
  summary of the master CV.
- The standard cost level writes the CV and letter on Sonnet too: under the new CV rules a blind comparison of 5 applications
  found them as good as Opus's, for 56% less. Premium still writes on Opus.
- Designs › Look › Text alignment: left, centred, right or justified, as in a word processor, for the Profile, the lines under
  each entry and the letter's paragraphs. Headings and dates keep the design's; left is the default, so nothing else moves.

## 0.17.17 (2026-11-06)

- AI usage includes every model and final thinking totals; incomplete usage and unknown cost are labelled explicitly.
- A draft interrupted during review is reused when its inputs match. Drafts receive page and length targets and one
  relevant approved wording per bullet; automatic repairs affect only failing documents and stop without progress.
- Review and automatic repair use medium effort. Opus drafting and the independent reviewer are retained.


## 0.17.8 (2026-11-03)

- **My applications:** an application not sent yet has **Apply myself**: it opens on the Apply page with its CV and
  letter (also put in the Current application folder); “I applied” there marks that same application sent.
- **Current application folder:** opening an application always takes the previous one's CV and letter out, also
  when the new one has no PDFs yet (they are made once its Review is done); Your documents says so.

## 0.17.7 (2026-11-03)

- **Your documents** (Profile › Application details) also lists the CV and cover letter of the application you
  have open, as they are in the upload folder.

## 0.17.6 (2026-11-03)

- **German:** Settings › Appearance › App language › Deutsch. Every page is in German; server messages, alerts and
  mail summaries follow later.
- **Fit score:** how much of what a posting requires you have, with reasons like "meets 5 of 6 skill requirements ·
  missing: AUTOSAR". Old postings and second listings of the same job go to Less relevant.
- **Honest keywords:** each keyword of a posting is checked against your skills (in your CV, you have it, related, not
  in your profile). A tailored CV never claims a skill you don't have.
- **Review:** each CV section before and after, side by side; the letter next to the facts it uses.
- **Writing** has its own place in the sidebar, with the AI helpers for your style, one letter-length setting and
  better default instructions.
- **CV upload:** protected PDFs and photos of a CV work; clear messages instead of server errors.
- **Email:** step-by-step help to connect Gmail, Outlook, Yahoo, iCloud, GMX, WEB.DE, Zoho and Fastmail. A refused
  password says to use an app password, instead of showing the provider's raw error.
- **Needs you:** a job alert is no longer taken for an interview invitation; "Not about an application" clears a mail
  in one click; a card's title opens the posting.
- **Board:** ⭐ moves a posting to the Starred list, with Undo. Once you applied, the same job listed under another
  name of the employer is hidden. Re-scoring postings can't be cut off halfway.

## 0.16.2 (2026-10-31)

- pypdf 6.21.4: fixes seven known security issues in reading PDF files (CVE-2026-119203 to -119209).

## 0.16.1 (2026-10-31)

- JobQuill is now **JobGambit**: the old name belongs to another product. The first start moves your data folder,
  documents and saved passwords over; the scheduled tasks are made again under the new name.
- Coming from 0.13–0.14: Help › Update can't install the renamed app. Run the installer once more (README), it removes
  the old JobQuill copy and keeps your data.

## 0.13.0 (2026-10-24)

- **CareerPilot is now JobQuill.** Thousands of projects on GitHub share the old name. The command is now `jobquill`,
  and the data folder and environment variables are named after JobQuill too (`JOBQUILL_HOME`).
- Updating from CareerPilot: run the installer again (the update button of 0.12 can't install the renamed app). It
  removes the old copy, and the first start moves your data folder, saved passwords and documents over. The old
  scheduled tasks are replaced by new ones.

## 0.12.4 (2026-10-24)

- Ready to be public: test examples use fictional employers, and the docs say exactly what a failed document check
  does (it is shown before you send; it doesn't stop you).

## 0.12.3 (2026-10-24)

- A version tag no longer tries to publish to PyPI (it failed, as no PyPI project is set up). Publishing waits for the
  repository variable PUBLISH_PYPI = true, set when the project goes public.

## 0.12.2 (2026-10-24)

- Updated: fastapi 0.156.8 (the local server) and httpx2 2.16.0 (used by the tests); the test machines' actions/checkout
  7.0.1 and setup-uv 10.3.1, still pinned to exact commits.

## 0.12.1 (2026-10-24)

- Review cards read as whole sentences: the new line in full with the added words marked, the original below it
  with the removed words struck through (the Documents step's changes too).
- A computer without a password store (Linux without a Secret Service) no longer breaks Needs you: it reads as
  nothing saved.
- Tests no longer need an AI app installed (they failed on CI).

## 0.12.0 (2026-10-24)

**Never miss an interview**
- New **Needs you** page: interviews coming up, mails to act on (each with a short summary and the mail itself), mails
  whose application isn't clear (every candidate with its reasons), and what CareerPilot filed by itself.
- Mails are linked by the job number in their text, not only by the role's words; receipts are filed by themselves.
- Interview, test, offer and "action needed" alerts are always on, are kept and sent again until they arrive, and
  also show on your desktop. Reminders the evening before, that morning and three hours before.
- English and numeric interview times are read ("October 26, 2026 at 2:00 PM", "26/10/2026 14:00").
- The hourly email check no longer depends on the daily search, repairs itself when its task is missing, and warns
  you when it stopped running.
- Optional AI for mail sorts the mails the rules can't.

**Applying**
- Review cards mark exactly which words changed, with a tag for the kind of change, a summary and filters.
- My applications: cleaner rows and drawer; the job description is shown for interviews.
- How many people already applied, where LinkedIn shows it publicly.

**Interview prep**
- Practice opens on your next interview: a brief on the job, STAR stories from your CV, a drill on every line you
  sent, and a mock interview with a timer and a summary.

**Search**
- Every search word now comes round within each board's look-back window; Settings › Search shows the coverage.
- Postings filtered on their title alone are judged again once their text is read; an optional AI second look.
- With several places in one country, the boards search the whole country and the distance decides; with one place,
  your radius is passed to the boards.
- Google Jobs is left out while the scraper gets no results.

**Security**
- The page opens only with a launch code, so other accounts on the same computer can't use it; one CareerPilot per
  data folder.
- Install and Update use tagged releases only. CI actions are pinned, dependencies audited.
- Prompts can't pull untrusted text out of its fence; documents with password- or key-shaped text fail their checks.
- The Current application folder is readable by your account only. Problem reports leave out your name, email,
  phone and home folder.

## 0.11.0 and earlier

See the commit history.
