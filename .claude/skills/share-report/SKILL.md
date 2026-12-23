---
name: share-report
description: Use when the user types /share-report or asks to share, send, package or hand over a test report, its recordings or test results with someone (a teammate, a manager, a partner, a customer). Builds one zip on this machine; never uploads or sends it.
---

# Share a report

## Overview

People hand test results to someone else all the time, and a voice report is awkward to hand
over: one HTML file per round, each 20 to 40 MB because every call's recording is inside it, and
written for the person who ran the test (cost, scores, judge, call ids). `share` packs them into
one zip, a capsule, built for a business user: it holds one folder, and in it one file to open,
`Open this - <title>.html`. That page opens on the latest test, with each earlier test a tab
away, every recording playing inside it. It works on its own, even double-clicked from inside
the zip without unzipping. Beside it: `Extras/` (files the user adds) and `Details/MANIFEST.txt`
(sizes and checksums).

It is free and reads only the project folder. **It never uploads or sends anything**, and you
never do either: where the capsule goes is the user's decision (CLAUDE.md).

`ID` is the project's id; the command is `uv run th <ID> share`. Exit 0 written, 2 refused
(nothing written).

## 1. Who it is for

Ask, unless the user already said:

- **Their team** (a colleague, a manager, a partner working on the AVA): `--for team`. The
  page carries each round's voice report as `voice-report` wrote it, one tab per round, with
  every recording inside. These are internal pages: they show cost, scores, judge models, call
  ids and the test org. Say so in one line.
- **The customer**: `--for customer`. The page carries the customer reports (newest first, one
  tab each) and the zip the latest one's PDF, never a voice report. Recordings go in only when
  the user asks for them (`--with-recordings`, with the rounds named), as plain mp3 files.

If the user wants a customer to hear calls, confirm they mean the recordings alone (mp3s), not the
internal voice report.

## 2. Which rounds

By default a team capsule carries every voice report of the AVA on this machine, the highest
round first. To carry only some, name them with `--round` (repeat it or use commas:
`--round R07,R08,R09`). `uv run th <ID> status` lists the AVA's records.

Each round's voice report must exist first. If `share` refuses with "no voice report for ...",
run the command it names (`uv run th <ID> voice-report --ava <KEY> --round <R>`, free), then
share again. For a customer capsule with no customer report yet, run
`uv run th <ID> customer-report` first (free).

## 3. Anything extra

The user may add their own files with `--extra FILE` (repeatable): a scores table, a summary, a
spreadsheet. It takes csv, xlsx, pdf, md, txt, html, json, mp3 and wav, regular files only (not
links). Every text file going in is scanned for what looks like a secret; a match refuses the
capsule without printing it. If that happens, tell the user which file, and let them clean it:
never open a file that may hold a secret to look.

For a customer capsule, an extra is the user's own choice: remind them in one line to check it
holds nothing internal (test org names, version labels, costs, internal scores).

`--title "..."` sets the page's and the folder's title (default: the AVA's name and "test results").

## 4. Build it

```bash
uv run th <ID> share --ava <KEY> --extra ~/path/scores.csv
uv run th <ID> share --ava <KEY> --round R07,R08,R09 --title "Order Desk retest, Dec 14"
uv run th <ID> share --ava <KEY> --for customer
uv run th <ID> share --ava <KEY> --for customer --round R07 --with-recordings
```

It writes `projects/<ID>/share/<ava>-<for>-<day>.zip` (or `--out FILE`) and prints which test
the page opens on and what else the zip holds.

## 5. Hand it over

Tell the user where the zip is (its full path), its size, and what the reader will do: open the
zip, double-click `Open this - ...html`, and use the tabs; recordings play inside the page,
offline, with nothing to install. Do this in the same reply that built it, even when the user
asked for other things in the same message.

For a customer capsule, pass on every `READ BEFORE SENDING` line `share` (or `customer-report`)
printed, word for word, before the path: a tool that failed every time it was used, or texts that reached
another version, frame every result in the report, and the user must know before it goes out.

- **Past 20 MB** (most team capsules are), the command says it is too large for most email:
  suggest their company file share (OneDrive, SharePoint, Google Drive) and a link.
- Never upload it, attach it, publish it as a web page or send it yourself, and never suggest a
  public file host. Results may hold customer material.
- To check a capsule arrived intact, the reader compares files against `MANIFEST.txt`.
