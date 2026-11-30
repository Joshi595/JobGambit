---
title: JobGambit
description: Open-source job search on your own computer. Finds postings on job boards and companies' career sites, and writes a CV and cover letter for each one with the AI plan you already pay for.
---

# JobGambit

**Find jobs, and send each one a CV and cover letter written for it, with the AI plan you already pay for.**
Runs on your own computer. No server, no account, no tracking. Free and open source (MIT).

<video src="images/demo.mp4" width="100%" autoplay loop muted playsinline poster="images/board.png">
  <img src="images/demo.gif" alt="JobGambit: the Board, an application being written, the review cards and the finished PDFs">
</video>

[Deutsch](de.html) · [Source code on GitHub](https://github.com/Joshi595/JobGambit) · [Questions and feedback](https://github.com/Joshi595/JobGambit/discussions)

## What it does

- **Finds jobs** on LinkedIn, Indeed, Glassdoor, remote-job sites and companies' own career pages, in the countries
  you choose, and ranks them by how well they fit you, with the reasons.
- **Writes for one job at a time:** your CV reworded and reordered for the posting, and a one-page cover letter in the
  posting's language. A second AI pass reads it as the hiring manager.
- **You decide:** every change is a card that shows the words changed and why. Nothing is used until you accept it.
- **Truthful by design:** it only rewords what is in your CV. Invented numbers are flagged before you send.
- **Keeps track:** your applications by stage, the replies in your inbox, interview reminders on your phone, and
  interview prep built from what you sent.
- **A Germany pack:** Bundesagentur für Arbeit, StepStone, research institutes, universities and the student-job
  boards of ten university cities.

## What you need

- Windows 10/11, macOS or Linux.
- A paid AI plan: **Claude** (Pro or Max) or **ChatGPT** (Plus or Pro). Google AI Pro is in beta.
- About 15 minutes for setup.

## Install

**Windows:** open PowerShell, paste this line and press Enter:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/Joshi595/JobGambit/main/install.ps1 | iex"
```

**macOS or Linux:** open Terminal, paste this line and press Enter:

```sh
curl -LsSf https://raw.githubusercontent.com/Joshi595/JobGambit/main/install.sh | sh
```

JobGambit opens in your browser when it's done.

## More

- [Frequently asked questions](faq.html)
- [Privacy: what goes where](privacy.html)
- [CV designs](designs.html)
- [Add your country](country-packs.html)
- [AI adapters](adapters.html)
- [How a search works](architecture.html)
- [What changed in each version](https://github.com/Joshi595/JobGambit/releases)
