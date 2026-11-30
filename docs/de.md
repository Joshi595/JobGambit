---
title: JobGambit auf Deutsch
description: Open-Source-Jobsuche auf dem eigenen Computer. Findet Stellen bei der Bundesagentur für Arbeit, StepStone, Hochschulen und auf Karriereseiten und schreibt für jede Stelle Lebenslauf und Anschreiben, mit dem KI-Abo, das du schon hast.
lang: de
---

# JobGambit

**Stellen finden und jeder Bewerbung einen Lebenslauf und ein Anschreiben schicken, die für genau diese Stelle
geschrieben sind, mit dem KI-Abo, das du schon bezahlst.**
Läuft auf deinem eigenen Computer. Kein Server, kein Konto, kein Tracking. Kostenlos und Open Source (MIT).

<video src="images/demo.mp4" width="100%" autoplay loop muted playsinline poster="images/board.png">
  <img src="images/demo.gif" alt="JobGambit: die Stellen, eine Bewerbung, die geschrieben wird, die Änderungskarten und die fertigen PDFs">
</video>

[English](./) · [Quellcode auf GitHub](https://github.com/Joshi595/JobGambit) · [Fragen und Feedback](https://github.com/Joshi595/JobGambit/discussions)

## Für die Jobsuche in Deutschland

Neben LinkedIn, Indeed, Glassdoor und den Karriereseiten der Unternehmen durchsucht JobGambit:

- die **Bundesagentur für Arbeit**, StepStone, Arbeitnow, service.bund.de und karriere.nrw;
- **Forschungsinstitute** (Fraunhofer, DLR) und **Universitäten** (TU Berlin, TU Dresden, FAU, TU Braunschweig,
  Uni Bonn);
- die **Stellenwerk**-Börsen für Studentenjobs in zehn Hochschulstädten;
- auf Wunsch gezielt nach Werkstudentenstellen, Praktika und Abschlussarbeiten.

Die App gibt es auf Deutsch (Einstellungen › Darstellung › App-Sprache). Lebenslauf und Anschreiben schreibt sie in
der Sprache der Stellenanzeige.

## Was JobGambit macht

- **Stellen:** alle gefundenen Anzeigen, sortiert danach, wie gut sie zu dir passen, mit Begründung. Aussortierte
  Anzeigen gehen nicht verloren, sie stehen mit ihrem Grund unter „Weniger relevant“.
- **Bewerben:** ein KI-Durchgang passt deinen Lebenslauf an die Anzeige an und schreibt ein einseitiges Anschreiben,
  ein zweiter liest beides wie die Personalverantwortlichen. Etwa eine Minute.
- **Du entscheidest:** jede Änderung ist eine Karte, die zeigt, welche Wörter sich geändert haben und warum. Nichts
  wird verwendet, bevor du es annimmst.
- **Nur Wahres:** JobGambit formuliert nur um, was in deinem Lebenslauf steht. Erfundene Zahlen werden vor dem
  Absenden markiert.
- **Meine Bewerbungen:** jede Bewerbung nach Stand, die Antworten aus deinem Postfach, Erinnerungen an Vorstellungs-
  gespräche aufs Handy, und **Üben** für das nächste Gespräch, aus dem, was du geschickt hast.

## Was du brauchst

- Windows 10/11, macOS oder Linux.
- Ein bezahltes KI-Abo: **Claude** (Pro oder Max) oder **ChatGPT** (Plus oder Pro). Google AI Pro ist in der Beta.
- Etwa 15 Minuten für die Einrichtung.

## Installieren

**Windows:** PowerShell öffnen, diese Zeile einfügen und Enter drücken:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/Joshi595/JobGambit/main/install.ps1 | iex"
```

**macOS oder Linux:** das Terminal öffnen, diese Zeile einfügen und Enter drücken:

```sh
curl -LsSf https://raw.githubusercontent.com/Joshi595/JobGambit/main/install.sh | sh
```

Danach öffnet sich JobGambit im Browser.

## Deine Daten

Lebenslauf, Bewerbungen und PDFs bleiben auf deinem Computer, Passwörter im Passwortspeicher deines Systems. An die
KI geht nur der Text, den ein Schritt braucht, und zwar über dein eigenes Konto bei diesem Anbieter. Mehr dazu (auf
Englisch): [Privacy](privacy.html).
