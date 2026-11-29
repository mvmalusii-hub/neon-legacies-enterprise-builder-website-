# Industry packs — ready to deliver, generated from the published table

Three packs are complete and validated against the numbers on the website:

| Pack | Documents | Categories | Files |
|---|---|---|---|
| Construction | **84** | 9 | `construction/build/` |
| Healthcare | **92** | 10 | `healthcare/build/` |
| Retail | **76** | 8 | `retail/build/` |

Each `build/` folder is the deliverable, nothing else needed:

```
00-COVER-AND-SCOPE.md    what is included, what is not, the price, the disclaimer
01-DOCUMENT-ROADMAP.md   every document, numbered, grouped, with kind and status
02-FILE-STRUCTURE.md     the folder tree and the naming convention
03-INDEX.csv             the same list as a spreadsheet for the client's tracker
```

The other 23 industries show `not started` in `ceo packs list --all`: they have
the 18 core documents and nothing industry-specific yet. Nothing is invented to
make a number look full.

## Delivering one (about 10 minutes)

```bash
ceo packs validate --all                 # must print ok for all three
ceo packs build --industry construction --force
```

1. Open `00-COVER-AND-SCOPE.md`, read the **pro** count out loud to yourself. That
   is the number of items the client must take to a professional — say it before
   they ask.
2. Send the four files plus the folder tree. PDF the two markdown files if the
   client prefers (any browser → print → save as PDF).
3. Put the order in the ledger so finance and records see it:
   ```bash
   ceo add admin_manager "Deliver Construction pack - order #1" \
       --payload industry=Construction --payload price=R950 --priority 9
   ```
4. When they pay, log it: `chief_finance` only trusts the order log.

## When the client asks "so am I compliant now?"

The only honest answer, and the one the pack is written to support:

> "This is the document roadmap and the filing structure — every document you
> need, where it lives and who must sign it. The items marked **pro** need your
> accountant, lawyer or engineer. We draft and file; we do not certify, and
> nobody can sell you a certificate of compliance for a whole business."

That sentence is why the pack can be sold at R950–R1,200 without a professional
indemnity problem.

## Adding the remaining 23 industries

Copy the pattern — nothing else changes:

```
packs/<slug>/documents.tsv      # category<TAB>document<TAB>kind<TAB>status
```

```bash
ceo packs validate --industry finance     # tells you exactly how many are missing
ceo packs build --industry finance
```

`validate` refuses a pack that is the wrong size, has a duplicate, uses an unknown
kind/status, makes a claim we cannot support, or leaves a sector licence (from
`neon_agents/agents/neon_industries.json`) unrepresented. A pack that fails is
never written, so a client can never receive it.

## ⚠️ Where this folder lives

This repository is **public**. The full document lists are the product — a
competitor can read them. Two options, in order of preference:

1. **Move `packs/` to a private repository** and keep it there; the generator does
   not care where the repo lives. `git rm -r --cached packs` after copying it out.
2. **Keep it here** and accept that the lists are visible. Defensible: the site
   already advertises roadmap highlights, and execution (drafting, filing,
   delivery) is what the client is paying for — not the list.

Either way, `packs` is in `_config.yml`'s exclude list, so it is **never published
by GitHub Pages**, and `ceo security` fails the build if that exclusion is ever
removed. Verify after a deploy with `./cloudflare/waf-test.sh` — `/packs/` must
answer 404.
