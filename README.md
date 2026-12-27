# Boatsnhoes.meme

**Boats N Hoes ($BOATS)**: an experimental meme project about useful GPU compute. Step one is proving the hardware in public, before any chain or token exists.

> Status: early design and hardware-validation stage. No working miner, verified compute network, deployed token, audited contract, live rewards, or guaranteed payouts are claimed. Rewards in the prototype are simulated, off-chain points only.

## Website

**Deployment:** Netlify (project `boatsnhoes-dik6`) publishes whatever is on the `main` branch of this repository to **https://boatsnhoes.meme**. The owner set this up and confirmed the domain's DNS on 2026-11-21. Pages on any other branch are not live until they are merged into `main`.

**Not yet checked automatically:** the live security headers, the http→https and www→bare-domain redirects and the share image. A checker for them exists (`python -m app.site_check live` in `prototype/`, or one click in GitHub: Actions > site-check > Run workflow) but has not been run against the live site yet. CI checks every page's links, files, share cards and accessibility offline on every push.

Pages (static HTML at the repository root, no build step):

| Page | What it is |
|------|------------|
| [`index.html`](index.html) | Home (the owner's orange/black design) |
| [`contribute.html`](contribute.html) | Contribute a GPU: browser and Linux checks, tester sign-up (Netlify Forms) |
| [`mine.html`](mine.html) | Mine: what exists today and what is planned (draft) |
| [`tokenomics.html`](tokenomics.html) | Tokenomics: proposed numbers, each labeled with its status (draft) |
| [`litepaper.html`](litepaper.html) | Litepaper: technical draft with built/tested/planned labels |
| [`casino.html`](casino.html) | Casino: information only, not open, no sign-up, no games |
| [`meme-lab.html`](meme-lab.html) | Meme Lab: make a meme in the browser and send it in for review |
| [`stay-safe.html`](stay-safe.html) | Stay Safe: there is no coin or sale yet; the only official places; how to spot fakes |
| [`reports/index.html`](reports/index.html) | Public logbook for signed reports of simulated points and their ledger copies |
| [`thanks.html`](thanks.html), [`meme-thanks.html`](meme-thanks.html) | Form confirmation pages |
| [`404.html`](404.html) | Not-found page |

Search engines get [`sitemap.xml`](sitemap.xml) (every public page, nothing else) and [`robots.txt`](robots.txt) (points to it, blocks nothing); CI fails if the sitemap and the pages drift apart (`sitemap-v1`). Graphics live in [`assets/`](assets/), security headers in [`_headers`](_headers), Netlify settings (including keeping `docs/`, `prototype/` and `prompts/` off the public site) in [`netlify.toml`](netlify.toml).

## GPU worker prototype

[`prototype/`](prototype/README.md) holds a local coordinator and worker for useful AI compute on two AMD RX 470 cards: a durable SQLite job queue with leases and retries, signed jobs, per-worker keys, hidden re-check audits and known-answer tests, and signed reports of **simulated** off-chain points. The [Quick start](prototype/README.md#quick-start-ubuntu) runs it on one machine with a CPU demo job, and CI runs that guide word for word on every push.

What is **implemented and tested** is software only: the full test suite runs in CI on every push, with fake GPUs and a fake `llama-cli`. What is **not done**: nothing has run on the RX 470 cards yet, no model file is downloaded or pinned, and no real AI job has been checked. GPU compatibility is not claimed until the cards pass tests on the real machine. See the prototype's [Not implemented](prototype/README.md#not-implemented) list.

## Where things are

- [`docs/plan/README.md`](docs/plan/README.md): the source of truth for decisions, constraints, security and the changelog.
- [`docs/plan/TASKS.md`](docs/plan/TASKS.md) and [`docs/plan/USER_TODO.md`](docs/plan/USER_TODO.md): what is done, what is next, and the steps only the owner can take.
- [`docs/ROADMAP.md`](docs/ROADMAP.md): the milestone checklist.
- [`docs/BUILD-LOG.md`](docs/BUILD-LOG.md): a dated log of every build session, with proof and plain-language notes.
- [`docs/AI-USEFUL-COMPUTE-PROTOTYPE.md`](docs/AI-USEFUL-COMPUTE-PROTOTYPE.md): hardware, architecture, verification limits and the reward boundary.
- [`docs/VERIFICATION-THREAT-MODEL.md`](docs/VERIFICATION-THREAT-MODEL.md) and [`docs/INCIDENT-RESPONSE.md`](docs/INCIDENT-RESPONSE.md): how cheating is caught, and what to do when something goes wrong.

## Important distinctions

- Ethereum Mainnet uses proof-of-stake; it is not GPU-mined.
- This prototype is not Ethereum consensus and should not be marketed as Ethereum mining.
- Useful AI work is not automatically proof that a worker ran a model. Results require independent, task-specific verification; hashes and self-reported runtimes alone are not proof.
- Token issuance, reward rules, and any future chain or settlement are separate from the GPU compute prototype, and no token will be deployed as part of it.

## Earlier hash-mining research

[`docs/POW-ARCHITECTURE.md`](docs/POW-ARCHITECTURE.md) is retained as historical research into a separate GPU hash-mining rewards design. It is not the current prototype direction.

## Next milestone

Validate both RX 470 cards on the actual Ubuntu machine (start with `python -m app.hw_inventory` in `prototype/`), then complete one small Vulkan inference smoke test per card, recorded with `python -m app.gpu_run`.
