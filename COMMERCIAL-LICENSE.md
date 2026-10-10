# Commercial License — $2,000/year

Not legal advice; terms below, have counsel review before selling. Required
for any use `LICENSE` doesn't cover for free (Section 1) — in short, any use
inside or on behalf of a for-profit entity.

## What $2,000/year covers
- A site-wide license: unlimited internal seats at one company, one fork.
- Commercial use: embedding this checkpoint/fork/compare mechanism in your
  own agent tooling, internal or customer-facing, without the noncommercial
  restriction in `LICENSE` §1.
- Source access and the right to modify and keep a private fork.
- Email support: best-effort replies within 3 business days.
- Updates: any new release published to the template repository during the
  license year.

## What it does NOT cover (stated plainly, same honesty bar as the Gumroad
listing this template extends)
- A real model loop. `scripted_agent()` in `main.py` is still a deterministic
  stand-in — see README "Bringing your own model" for the one function you
  replace. No model integration work is included in the license fee.
- Checkpoints written into your own repo's `.git`. The store is still a
  separate bare repo (`runs/<root>/store.git`); wiring `refs/checkpoints/*`
  into your target repo is on the roadmap, not shipped.
- A hosted service, SLA, or on-call support. This is a source license, not a
  SaaS contract.
- Redistribution rights. You may not resell or relicense the Software itself
  to third parties under this license.

## How to buy
Open a GitHub Issue in this repository titled "Commercial license" with your
company name and the GitHub handle(s) to grant fork access to.
[TODO before this repo goes public: add a direct sales email here if you
want one — John to decide which address, not guessed by this build.]
Invoiced annually; license year starts on payment date.

## Multi-year / multi-company
Not offered yet — ask.
