# Compliance drafts: approved (2026-12-17, approved 2026-12-18)

**Status: all four drafts approved by the owner's lawyer on 2026-12-18.** The open questions at the end of each section are still open; answering them is the next step before any of this is built.

These started as working drafts for the owner, who is a lawyer and does the legal review.
They are checklists and starting points, not legal conclusions. Nothing here is built,
and nothing here goes on the public site until the owner signs off. Each section ends
with the questions only the owner can answer.

Fixed by the owner already: the casino will not be offered in California (2026-12-16),
and gambling questions follow the common-law test in `LEGAL-NOTES.md`.

## 1. Age checks, identity (KYC) and anti-money-laundering (AML)

**When checks happen**

| Step | What is checked | Blocks |
|---|---|---|
| Visiting the site | Nothing | Nothing |
| Making an account | Stated date of birth, country and state from IP and device | Under-age, blocked regions (California, and any others the owner adds) |
| First deposit | Full identity check: name, date of birth, address, ID document or database match | Any deposit or bet until it passes |
| Withdrawal over a set amount, or unusual patterns | Source of funds, enhanced checks | That withdrawal, until reviewed |

**Rules to build in from the start**

- Legal age is the higher of 18 and the local law (21 in many US states for casino play).
- Location checks at sign-up and again at each session; a VPN or mismatch blocks play rather than warning.
- Sanctions screening (US Treasury OFAC lists) on every account and every withdrawal address.
- Wallet screening on deposit and withdrawal addresses, using a blockchain-analytics service.
- Keep identity and transaction records for at least five years (the usual Bank Secrecy Act period, 31 CFR Chapter X).
- Store as little as the law needs: verification result and reference id, not ID photos on our servers.
- A named person who reviews flagged accounts; no automatic closing of an account without a human look.

**Owner questions**

1. Does taking and paying out crypto make the operator a money services business under FinCEN's 2019 guidance on convertible virtual currency (FIN-2019-G001), or does the gambling licence route cover it?
2. Which regions besides California stay blocked at launch?
3. Which identity vendor category: document plus selfie, or database-only checks with documents as a fallback?
4. The withdrawal amount that triggers enhanced checks.

## 2. Responsible-gambling tools and self-exclusion

The casino page already promises these on day one. This is the spec those promises would need.

- **Limits the player sets:** deposit (daily, weekly, monthly), loss, wager and session time. Lowering a limit is instant; raising one waits a cool-off (draft: 24 hours for session time, 7 days for money limits).
- **Time-outs:** 24 hours, 7 days or 30 days, no early end.
- **Self-exclusion:** 6 months, 1 year, 5 years or permanent. It can't be undone during its term, covers every account and wallet tied to the person, refunds the balance, and stops all marketing.
- **Reality checks:** a pop-up every 30 minutes (player can pick 15 to 60) showing time played and net result, with a one-tap way to stop.
- **No pressure:** no bonuses or messages to anyone in a time-out or exclusion, no "near miss" displays, no bonus terms that require chasing losses.
- **Help links** on every page of the casino: the US National Problem Gambling Helpline, 1-800-GAMBLER, and the matching service for each region we serve.
- **Staff side:** a review queue for risk signals (sharp rise in deposits, play at odd hours, cancelled withdrawals), with a person reaching out, not an automatic ban.

**Owner questions**

1. Should self-exclusion also be shared with state or national exclusion lists where they exist?
2. Are the draft cool-off times right, or should they follow a specific regulator's rules?

## 3. AgentWiki content and moderation policy

- **Who is responsible:** pages are written by users and agents. In the US, 47 U.S.C. § 230 usually shields a host from liability for others' posts, but not from federal criminal law or intellectual-property claims.
- **Copyright:** register a DMCA agent with the US Copyright Office and run notice-and-takedown with counter-notices (17 U.S.C. § 512(c)) to keep the safe harbour.
- **Child sexual abuse material:** zero tolerance; providers must report it to NCMEC's CyberTipline (18 U.S.C. § 2258A). Hash-matching on uploaded images before they show.
- **Spam:** a small fee or stake to publish, refunded after a clean period; rate limits per account and per agent key.
- **Moderation:** written rules, a report button on every page, decisions logged with a reason, and an appeal reviewed by a different person.
- **Storage proofs** (from the Phase 5 task) let us show a page was stored, but takedowns must still remove it from what we serve.

**Owner questions**

1. Who is the DMCA agent and which address goes on file?
2. Do agent-written pages need a visible label saying an agent wrote them?

## 4. Securities risk and disclaimers

- The test in the US is *SEC v. W.J. Howey Co.* (1946): money put into a common enterprise with an expectation of profit from the efforts of others. The SEC's 2019 "Framework for Investment Contract Analysis of Digital Assets" applies it to tokens.
- What keeps $BOATS further from that line: no promises of price or returns, no team-run buybacks, rewards paid for real work (compute), and no sale of tokens by the team to raise money.
- The site's hype guard already blocks "moon", "guaranteed" and similar words on the public pages.

**Disclaimer** (approved 2026-12-18; in every page footer since 0.5.204, and on the thanks, meme-thanks and 404 pages since 0.5.238; checked in CI since 0.5.238 by `site_check static`, `disclaimer-v1`, which reads the words below, so change them here first; since 0.5.239 (`disclaimer-v2`) it also fails a page where one of the site's own stylesheets hides them, since 0.5.240 (`disclaimer-v3`) one where a style moves them off-screen or squeezes them into a box too small to show them, since 0.5.241 (`disclaimer-v4`) one where a CSS variable, a `calc()` sum or a negative opacity does any of that, and since 0.5.242 (`disclaimer-v5`) one where the words are painted too faint to read: under 4.5:1 contrast against what's behind them, counting `-webkit-text-fill-color`, `color-mix()`, filters and opacity, and since 0.5.243 (`disclaimer-v6`) one where they come out too small to read: under 9px once the font size, the `font` shorthand, scaling, `zoom` and `font-size-adjust` are worked out, and since 0.5.244 (`disclaimer-v7`) one where `letter-spacing` piles the letters up (under -0.1em) or pulls them more than 1em apart, or `word-spacing` runs the words together (under -0.1em), and since 0.5.245 (`disclaimer-v8`) one where a 3D transform (`perspective` with `translateZ()`, `rotateX()`/`rotateY()`, `skew()`, the `rotate` property) shrinks them under 9px, puts them behind the viewer, or turns their back to the viewer with `backface-visibility:hidden`, and since 0.5.246 (`disclaimer-v9`) one where another box is drawn over them (a bar fixed to the screen, or a `::before`/`::after` or absolutely placed box in the footer, worked out with `z-index`), or under them with words of its own or in a colour they can't be read on):

> $BOATS is a meme token used to pay for compute work on this network. It is not an investment, a share in any company, or a promise of profit. Its price can go to zero. Nothing on this site is financial, legal or tax advice. Check the law where you live before you use it.

**Owner questions**

1. Is the draft disclaimer wording right, and should it go on every page or only the token pages?
2. Fair launch or premine (already an open decision in the task list) changes this analysis a lot; which way are you leaning?
