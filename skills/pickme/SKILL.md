---
name: pickme
description: "Ask someone else — a PO, designer, developer, QA, or anyone who owns the call — to decide open decisions through a shared HTML page: the requester optionally picks first, the AI recommendation is marked, the decider makes the final pick, and the result comes back to the agent. Use when the user types /pickme or $pickme, or asks to get decisions from a PO, designer, or another developer."
argument-hint: "[topic or ticket key]"
---

# Pickme

Collect the decisions you cannot make alone, publish them as one HTML page, and run the
rounds through it. The requester (the user) picks first when that round is wanted, then the
decider makes the final pick over it. Skip the requester round and the page opens on the decider phase
directly.

The page is a single file. Data lives in a JSON file next to it, and a small JS renderer
builds every card from that data. Only the data changes between rounds — the URL does not.

## Setup

When the user types `/pickme setup` or asks for pickme setup, run this section alone and
stop. It asks two questions and saves the answers.

**Question 1.** Where the requester page opens. The requester round is local to this
machine, so the page opens here. Offer `auto` (recommended: an Orca tab inside an Orca
terminal, otherwise the system default browser), `browser` (always the system default
browser), `orca` (always an Orca tab), or `none` (print the address only). In Claude Code
use AskUserQuestion; in Codex ask in plain text and wait for the answer. Save the answer:

```bash
python3 <skill-dir>/config.py set open <value>
```

`auto` means the run detects the environment itself: an Orca terminal (the `ORCA_WORKTREE_ID`
variable is set, or `TERM_PROGRAM` is `Orca`) with the `orca` command installed opens an Orca
tab, and anything else opens the system browser. If the Orca tab fails, the browser is tried.

**Question 2.** Where the decider page is published. The default path needs nothing: with
no publisher of your own, `deliver.sh` falls through to a locked page you publish as a
Claude artifact. The built-in `share` setting chooses the channel before that fallback:
`auto` (default: an Orca artifact inside an Orca terminal, otherwise the Claude artifact),
`orca` (always an Orca artifact), or `artifact` (always the Claude artifact). Save it with
`python3 <skill-dir>/config.py set share <value>` when the user asks to change it.
When the user names a skill, CLI or command they already use for sharing, build a publisher
for it:

1. Read that skill's `SKILL.md` or the CLI's `--help` yourself to find the upload command,
   how to tell whether the session is authenticated, and the shape of the URL it returns.
   Never guess from the name.
2. Write an executable file to
   `${PICKME_PUBLISHERS_DIR:-$HOME/.config/pickme/publishers}/NN-<name>.sh` that follows the
   publisher contract in **Publishing channels** below: five arguments in, and on success
   exit code 0 with `delivered: <url>` as the last line of stdout (add ` pin=NNNN` when the
   page it published is PIN-locked), on failure a non-zero exit with `skip: <reason>` as the
   last line. A one-time step such as a login or a VPN goes in the reason as
   `(run: <command>)`, and the login is never automated. Publish the unlocked `--page` only
   when the user confirms the host is reachable from the internal network alone; otherwise
   publish `--locked-page` and keep the PIN. Never guess a URL after a failed upload.
3. `chmod +x` the file, then, with the user's approval, render `example.json` to a test page,
   run the publisher once, and check that the `delivered:` line comes out. Tell the user how
   to delete the test post when the host allows it.

Run `/pickme setup` again to change an answer. When the publisher file already exists, show
it and ask before overwriting it.

## 1. Collect

First fix who decides. Read the role and the name from the user's request — a PO, a
designer, a developer, a QA, anyone who owns the call. When you cannot tell, ask: in Claude
Code use AskUserQuestion; in Codex ask in plain text and wait for the answer. Record them as
`meta.decider_role` (for example "PO", "디자이너", "개발자", "QA") and `meta.decider` (the
name). The role is what the page says on screen, so use the wording the team uses.

Then gather open decisions from three places:

- **Design docs** — open questions and undecided items in a PRD, a design spec, a Figma
  file, an API contract, or an ADR (`origin: "prd"`, or `origin: "doc"` with an
  `origin_label` such as "Figma" or "API 명세" when the chip should name the document type)
- **Tickets** — unresolved items on the ticket (`origin: "jira"`)
- **This session** — blockers you hit that only the user or the decider can settle
  (`origin: "session"`)

For each decision record:

- `origin` and at least one source: a `path:line`, a ticket key, or the literal "this session"
- `background` — the paragraphs that let someone decide without reopening the source
- 2–4 options, each with the `effect` of picking it
- one `recommended` option and a one-or-two sentence `rationale`
- `allow_custom: true` when the answer might not be on the list (adds a custom-input option)

Write the background in the decider's own terms: for a designer, the screen and interaction
impact; for a PO, the user and business impact; for a developer, the implementation and
operations impact.

Leave out anything already decided. A page with three real decisions beats one with twelve.

**Writing the page text.** These rules apply to every title, question, background paragraph,
option, and copy block you write for the page:

- R1 A table's first column holds the meaning, not a document code. A code goes in the last
  column if it is needed at all.
- R2 Never list more than 4 color values in one cell. Put many colors on their own line.
- R3 Show a file name only; the full path goes in a code block or a details box.
- R4 Link text says what it is (「DEMO-17 리뷰 댓글」). No bare URLs in body text; a source's
  `label` is its link text and its `url` is used only as the href.
- R5 Tables: 4 columns or fewer, 60 characters or fewer per cell. Split the table or use a list
  beyond that.
- R6 No emoji and no symbol icons (✓ ✕ ⚠ ⏳) in text. Say the state in words instead.

## 2. Write data

Write `~/.pickme/<name>/decisions.json`, with `<name>` lowercase letters, digits and
hyphens. That directory is the state directory; everything else is written beside it.

The schema is in `example.json`. The only field that changes between rounds is
`requester_picks` (plus `requester_memos` and `requester_note`): **empty or absent renders
the requester phase, present renders the decider phase.**

Set `meta.lang` to `ko` (default) or `en` to pick the language of everything the page says —
titles, buttons, the lock screen and the copied text. Choose the language the decider reads.

Set `"skip_requester": true` when there is no requester round. The page then opens on the
decider phase from the start, with no requester column, and the decider reply records no
`diff_from_requester`.

A decision may carry optional `copy_blocks` — `[{"label": ..., "text": ...}]`. Use them for
text the other side has to paste back as written: a template message, a draft of the
request. Each block shows up below the background with its own copy button, and the blocks
stay out of the copied result.

Keep the previous round's answers in `requester_draft` —
`{"picks": ..., "memos": ..., "note": ...}` — when you add a question and bump the version:
it pre-fills the requester page so the requester does not pick the same answers again. Once
`apply` records the requester reply, the draft is gone.

If the state directory already exists and the questions changed, bump `meta.version`.
A reply carrying an older version is refused, so stale pages cannot corrupt the data.

## 3. Ask, then publish

Before publishing, ask the user whether the requester picks first. In Claude Code use
AskUserQuestion; in Codex ask in plain text and wait for the answer.

The requester is the user, on this machine, so that round does not go to a shared host. Leave
`skip_requester` out and open the page locally instead — the local server also takes the
answer back, so nothing is copied or pasted. The page it opens carries a **요청자 확인**
(`Confirm as requester`) button, and pressing it hands the reply straight to the agent:

```bash
python3 <skill-dir>/serve.py --dir ~/.pickme/<name> --timeout 600
```

`serve.py` opens the page itself, using the setting from `/pickme setup` (or `--open <mode>`
to override it for one run), and prints `opened: <mode>` or `open-failed: <mode> <reason>`
after the `serving:` line. Opening happens on a background thread, so that line can also come
last, after `submitted:` or `timeout`. `--timeout 600` gives the local page ten minutes before
you send the requester a page file as described below, so always pass it for this round.
In Claude Code start the command with
`run_in_background`, give the user the `serving:` URL, and report an `open-failed:` reason in
one line so the user can open the URL by hand. In Codex run the command in the foreground and
wait for it to end. Before the first start, run `python3 <skill-dir>/config.py get open`; when
it prints `unset` in Claude Code, ask question 1 of the Setup section once and save the
answer, then start the server. When that command exits with code 2 the config file is broken:
tell the user in one line, ask them to run `/pickme setup` to save it again, and start the
server with `--open none` so they can still get the URL.

The page ends the wait by itself. When the process prints `submitted:` and exits 0, the reply
is in `<dir>/requester-reply.txt`: apply it and publish the decider phase right away.

```bash
<skill-dir>/render.py apply ~/.pickme/<name>/decisions.json ~/.pickme/<name>/requester-reply.txt
```

#### When the local wait times out

If it ends with `timeout` and exit 3 instead, nobody submitted locally within ten minutes.
The requester's pre-pick is optional, but send the same page to the requester as a file they
open themselves before giving up (Claude Code only; in Codex continue straight to the decider
delivery and say the requester step timed out).

1. Render the lock-free requester page. It carries `paste: true`, so its primary button copies
   the result instead of sending it:

   ```bash
   <skill-dir>/render.py render ~/.pickme/<name>/decisions.json \
     --out ~/.pickme/<name>/page-requester-paste.html --paste
   ```

   `--paste` refuses `--pin`, `--pin-value`, `--remote` and `--submit-url`, and refuses data
   with `skip_requester`.
2. Send the file to the requester with a notifier:

   ```bash
   <skill-dir>/notify.sh --name <name> --dir ~/.pickme/<name> \
     --file ~/.pickme/<name>/page-requester-paste.html --role requester
   ```

   Notifiers are executable files in `${PICKME_NOTIFIERS_DIR:-$HOME/.config/pickme/notifiers}`,
   tried in filename order. `notify.sh` takes either `--url <URL> --pin <PIN>` or `--file
   <path>`. A notifier receives the same arguments: with `--file <path>` it sends that file to
   the requester — as an attachment in a message thread, for example — and prints `notified:
   <where>` as its last line; the rest are skipped (`skip: <reason>` on stderr). `notify.sh`
   prints `notified: <notifier-file> <where>`. When nothing notifies it prints `notify: none`
   and exits 3: then give the user the file path in the chat yourself, and use
   PushNotification when it is available.
3. Wait. After a `notified:` line, probe that notifier with `--probe`. When it prints `wait:
   supported`, run the same notifier with the same arguments plus `--wait` using
   `run_in_background`. Its last line is `replied: ...` or `clicked: ...` (both exit 0),
   `timeout` (exit 3), or `error: ...` (exit 2). On `replied:`, the line just above it is
   `reply-file: <path>`, a file holding the requester's copied text. The notifier writes the
   raw text, turning messenger markup — HTML entities and link syntax — back into the
   original characters. Apply it:

   ```bash
   <skill-dir>/render.py apply ~/.pickme/<name>/decisions.json <reply-file>
   ```

   `apply` finds the `선택 코드:` (or `Selection code:`) line inside the pasted text. When it
   exits 2 — no code line, a name mismatch, or a version mismatch — tell the user the reason
   in one line and run `--wait` again. On `clicked:` there is no reply file, so run `--wait`
   again too. If the notifier does not support waiting, ask the user to reply "done" in the
   chat when they have pasted the result.
4. When the reply applied and the notifier's `--probe` printed `resolve: supported`, run the
   same notifier with the same arguments plus `--resolve done` to mark the original message
   done. When the requester round is skipped and you move on without a reply (a timeout, for
   example), run `--resolve returned` instead.
5. Then publish the decider phase with `deliver.sh` below. If the wait ends with `timeout`,
   nobody answered: continue to the decider delivery without the requester pick and say so in
   the reply — the requester pre-pick is optional. A pasted reply still works before
   publishing: apply it as in step 3, since the file page keeps the copy button.

When the user does not want a requester round, add `"skip_requester": true` to the data first,
and the publish below goes straight to the decider phase. That page is shared, so it is
published as it always was.

```bash
<skill-dir>/deliver.sh --name <name> --dir ~/.pickme/<name>
```

### Publishing channels

`deliver.sh` tries the user's own publishers first, then the built-in channel the `share`
setting allows: an Orca artifact (when `share` is `orca`, or `auto` inside an Orca terminal),
and otherwise a Claude artifact. Report any `skip: <channel> <reason>` line in one line, so a
silent downgrade is visible. A failed Orca publish falls through to the Claude artifact.

An imshare publisher can be added under
`${PICKME_PUBLISHERS_DIR:-$HOME/.config/pickme/publishers}` too, but its pages are only
reachable on the internal network — do not create one unless the user asks.

**Publishers.** Executable files in `${PICKME_PUBLISHERS_DIR:-$HOME/.config/pickme/publishers}`
are tried in filename order (`10-intranet.sh`, `20-team-wiki.sh`). A missing or empty
directory skips the whole step silently. Each publisher is called as:

```
<publisher> --name <name> --dir <state dir> --page <page.html> --locked-page <page-locked.html> --pin <NNNN>
```

It chooses for itself whether to publish the locked or the unlocked page — a host that only
the internal network can reach is fine unlocked. Success is exit code 0 with `delivered: <url>`
as the last line of stdout (add ` pin=NNNN` when the published page is PIN-locked). Any other
exit is a failure; when its last line is `skip: <reason>` that reason is passed through.

If a reason carries `(run: <command>)`, the publisher is telling you the dependency needs a
one-time step — a login, a VPN. Run that command, show the user what it asks for and wait for
their approval, then run `deliver.sh` once more with `--start publisher:<file>`. Never
automate the login.

**Built-in channels.** When no publisher delivers, the same run ends at an Orca artifact or
at a locked local file, which you publish as a Claude artifact. Branch on the last line of
stdout:

- `delivered: publisher:<file> <url>` — send the URL as is (with the PIN if one is printed).
- `delivered: orca-artifact <url> pin=NNNN` — the page was published as an Orca artifact;
  send the URL and the PIN.
- `fallback: claude-artifact <file> pin=NNNN` — publish that locked file with the Claude
  Code `Artifact` tool (icon `checklist`) and send the resulting link plus the PIN. In Codex
  there is no Artifact tool: give the user the local path and the PIN and stop there.

A Claude artifact is always PIN-locked; a publisher is locked only when it says so.

If the page you published is already the decider phase, it is finished work: tell the user
the decider is ready to share — the link and the PIN if there is one — and stop. Sending it
to the decider is the user's step, so do not draft the message for them.

## 4. Requester reply

The local server normally applies the reply on its own (section 3): it writes
`<dir>/requester-reply.txt` and the agent runs `apply` on that file. This section is the
fallback for when the page could not reach the server and the user pasted the copied text
into the chat. Save it to a scratch file and run:

```bash
<skill-dir>/render.py apply ~/.pickme/<name>/decisions.json <file>
```

Then publish again with the same `--name` and `--dir` and no `--start`. `deliver.sh` reads
the channel and PIN back from `state.json`, so the requester keeps the same link and PIN, and
the same publisher is tried first. For a Claude artifact, run the `Artifact` tool again on the
same path (`<dir>/page-locked.html`) so the URL does not change. If a `skip:` line means the
channel fell back to a different one, tell the user the new link and PIN. The page now opens
on the decider phase: tell the user the decider is ready to share — the link and the PIN if
there is one — and stop; sending it to the decider is the user's step. A requester reply is
not a decider decision, so nothing is settled until the decider's own reply arrives.

## 5. Decider reply

Apply the pasted text the same way. For a decider reply this writes `decision-result.json`
beside `decisions.json` and prints the final label per item.

Summarize the items where the decider differed from the requester first, or, when the
requester round was skipped (`skip_requester`), the decider picks as they are; then **continue
the work that was blocked** — update the spec or the ticket, unblock the session, and say
which decision moved. If `apply` exits 2 with a version mismatch, do not apply it; tell the
user the page and the reply are different versions.

## Limits

- The PIN is four digits, so it only resists casual access, not offline brute force. Never
  put customer personal data or secrets on a page, locked or not.
- `render.py` is standard-library-only. `lock.mjs` needs node (v26, built-in `webcrypto`).
  `render --pin` calls it through a subprocess.
- A reply from a page published before the decider phase was renamed still carries the old
  `po` phase, and data written then carries `meta.po` instead of `meta.decider`. Both are
  accepted: `po` is read as the decider phase, and `meta.po` is read as the decider name with
  the role "PO".

## Files

| File | Role |
|---|---|
| `SKILL.md` | This procedure |
| `template.html` | Page template; data is injected as JSON and rendered by JS |
| `render.py` | `render`, `apply` and `ingest` subcommands; `--paste` renders the lock-free requester page, `--remote` the db-backed one |
| `serve.py` | Opens the requester page on 127.0.0.1, opens it in a browser or an Orca tab, and writes the reply it submits |
| `config.py` | `get`, `set` and `path` for the settings `/pickme setup` writes (`open`, `share`) |
| `lock.mjs` | PBKDF2-SHA256 → AES-GCM-256 encryption of the data blob |
| `deliver.sh` | Publish chain: user publishers → Orca artifact → Claude artifact |
| `notify.sh` | Notifier chain for the requester page (URL + PIN, or a file) and its wait/resolve contract |
| `example.json` | Example data (a multi-part decision, a session origin, a custom-input decision) |
| `test_render.py`, `test_serve.py`, `test_config.py`, `test_deliver.sh`, `test_notify.sh` | Unit tests and stubbed publish/notify-chain tests |
