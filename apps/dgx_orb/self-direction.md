# Francis can choose a goal

Start in Reply with **“What are you trying to accomplish?”** Francis can choose an aim even with no assignment. He gives a reason, proposes a first test and says what would count as progress. You can correct him in ordinary language. The current aim follows the retained Reply conversation across [model switches](model-switching.md).

| In Reply | What it does |
| --- | --- |
| `/goal` | Recall the active aim without generating another one |
| `/goal new` or `/goal rethink` | Choose a new aim or reconsider the current one |
| `/goal done` or `/goal clear` | Finish the aim or set it aside in this conversation |
| `/business` | See ATOM’s next test, the latest evidence and the priority venture |
| `/venture new` | Have Francis choose a buyer, problem, offer, test and success criterion, then save a private preview |
| `/paper` | See the portfolio simulator commands |

Home uses its own verified records. Its review can propose a goal based on an obstacle, dependency or missing evidence. With review enabled, the desktop also checks the saved ATOM evidence about once a minute when idle. It pauses on mute or STOP. This review reads local files only. It cannot change an account, launch an offer or trade.

## ATOM goes first

The outcome is **one paying customer who activates ATOM, completes a first build and can inspect the handoff**. Track how much support the customer needed and the cost of delivering that build before expanding.

Use `/business check` for a dated reading of [ATOM’s public notice](https://buildwithatom.com/#access). The parser recognizes a limited set of phrases for launch pricing, target dates and closed access. Confirm availability separately before drawing conclusions about purchases or activation.

### Proposed first week

1. **Days 1–2** — Verify the signup route for a first-time visitor. If public access is intentionally closed, use a test environment and record what remains gated.
2. **Days 3–4** — In test mode, confirm one subscription grants exactly one license. Check that an eligible test account can download and activate on a clean device.
3. **Days 5–6** — Complete a first build from a sample project. Open the handoff and record failures, elapsed time and support needed.
4. **Day 7** — Decide whether a paid pilot is ready. Keep test runs out of real customer totals. A successful rehearsal leaves actual paid use unverified.

`/business check` makes one request to the public homepage. It reads the launch notice without logging in or following links. Unrecognized wording yields an unknown status. A current closure notice takes priority over older customer counts.

To record real results, use `/business cohort YYYY-MM-DD VISITS SIGNUPS PAID ACTIVATED BUILDS`. Supply cumulative counts of unique people from the same starting group, in order. Exclude staff, test accounts and duplicates. Only the latest group is retained. Francis highlights the first step with zero completions or the lowest observed conversion rate. Small groups give tentative signals.

## Example venture

[Open the Release Handoff Builder](release-handoff-builder.html) after downloading the file.

The builder helps independent software consultants turn test evidence and unresolved issues into a client report. Try the sample, edit the checks and review the report. Save the Markdown or print to PDF before closing the tab. The builder operates offline and does not retain your entries.

Try `/venture new A release handoff service for independent consultants`. A possible test is to see whether six of ten consultants request another use within seven days using sample data. Drafts and results are local to each installation. Substitute the ID returned by Francis for the example ID below.

Use `/venture show 1` for the brief and `/venture log 1 VIEWS INTERESTED` for cumulative distinct reviewer and interest counts. For this pilot count only explicit requests for another use as interest. The general ranking suggests estimating pilot costs at ten or more reviewers with at least 20% interest. The example pilot’s six-of-ten criterion is stricter. Neither measure establishes willingness to pay.

Use `/venture new` with an optional short brief to draft another offer, `/venture list 2` for the second page and `/venture pause 1` or `/venture resume 1` to change which offers Francis considers. Keep identifying details out of briefs. The tracker was tested with 1,001 separate draft records in temporary storage. Building and operating a company still requires delivery, customer support and financial controls.

## Paper portfolios

Each command below adds to or reads a local simulation. Run them one at a time only if you want to keep the example.

```text
/paper new demo 1000
/paper buy demo SIM-RED 10 20 1
/paper mark demo SIM-RED 21
/paper show demo
/paper compare
```

The example uses a fictional price change and a $1 fee. The expected value is $799 in cash plus $210 in holdings. The simulator supports eight portfolios with up to eight open positions each. You enter the prices and fees. It has no market feed, strategy execution or brokerage connection. Simulated gains cannot establish that a strategy will earn money.

## Storage and verification

The local `~/.local/share/francis/operations` folder persists separately from Reply. Deleting a chat leaves the business records in place. Business commands and receipts are excluded from ordinary model history selection. New venture generation receives its brief separately.

See [the test instructions](README.md#try-it-locally) and the checks for [model handoff](tests/direction_live.py), [ventures](tests/test_ventures.py), [ATOM evidence](tests/test_atom_check.py) and [paper accounting](tests/test_paper.py).
