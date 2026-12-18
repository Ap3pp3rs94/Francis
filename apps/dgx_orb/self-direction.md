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

## Live activity on the map

Open the Orb map. The pinned strip stays in place while you pan or zoom. During a turn it shows the current step and the local model when known. It also covers goal selection, background preparation, independent reviews, prediction outcomes, private offers, ATOM checks and paper simulations. A model process starting is separate from a successful reply.

Use **Find → Live activity** on the main map. Leave it open while Francis works. The panel follows active steps, shows the latest review topic and suggests a check. Scroll for the timing of each Reply step and recent outcomes in local time. With the optional shell update, clicking the strip opens or closes this panel where space permits.

The map uses broad descriptions so private evidence stays in Reply. Ask **“What should we test next?”** for the actual proposal. To inspect an earlier review, use its number in Reply, for example `/judgment show 3`.

- **LIVE** means the step has a recent signal from the same running process. The timer measures time in the displayed step.
- **LAST** shows a finished step. **CHECK** flags a missed prediction, unverified result or discarded proposal.
- **PAUSED** and **WAITING** describe the named activity. **QUIET** means no recent activity was reported. **STALE** means the display needs a fresh sample.

The display samples about four times a second. The timeline keeps up to 12 transitions from a Reply, including steps that finish between samples. A quick status lookup can leave the last model run visible. Durations measure the recorded steps. A busy writer can drop updates, so the map may miss a step.

The feed stores fixed activity codes, broad topics, engine names, review numbers, process identifiers and timing under `~/.local/share/francis/activity`. It excludes messages, tool arguments, amounts, customer records and model prose. Each category has one current step and up to two recent outcomes. The map ignores active signals older than 150 seconds, outcomes older than a day and records from a prior boot.

## Independent judgment

Ask **“What changed your mind?”** in Reply. Francis compares fresh access notices, the weakest step in the latest ATOM customer group and interest in active drafts. He considers conflicting evidence, small samples, possible alternative explanations and the cost of testing a proposal. A notice that signup is closed can reflect an intentional pilot. A different offer with repeatable demand can take priority.

| In Reply | What it does |
| --- | --- |
| `/judgment` or “What are you curious about?” | See the current question, evidence, competing explanation, proposed test and reversal condition |
| `/judgment changes` or “What changed since the last review?” | Compare the latest assessment with the previous one |
| `/judgment why` or “Why did you pick that priority?” | See the evidence, competing explanation and suggested test |
| `/judgment gaps` or “What’s still unverified?” | Check for unresolved assumptions, missing outcomes and pending predictions |
| `/judgment next` or “What should we test next?” | See the proposed experiment and its rationale |
| `/judgment reversal` or “What evidence would change your mind?” | Learn which result would make Francis reconsider |
| `/challenge` | Ask the current local model to reconsider the priorities and save a new hypothesis if it passes validation |
| `/challenge We should build every feature before testing demand.` | Examine any premise once, without supplying business records or adding it to the notebook |
| `/judgment history` and `/judgment show 2` | Review the last five entries or inspect an earlier decision by its number |
| `/judgment result 2 refuted` | Record the outcome for that review. Replace 2 with the actual ID. Other choices are `supported` and `unclear` |
| `/judgment predictions` | Inspect which numerical predictions held up, missed, remain pending or proved inconclusive |
| `/judgment pause` and `/judgment resume` | Control future independent review |
| `/judgment forget` | Clear this notebook and pause it. Reply history and business records remain separate |

A reported failure retires that line of inquiry under the same evidence. A successful test still needs replication. The notebook keeps the latest 96 reviews, including the dated basis for changes. The three local engines can consult the same review. A user correction or saved goal still takes precedence. Outcome tracking changes the ranking of future questions without changing model weights.

### What happens without a prompt

While the desktop is running with local review enabled, the controls and **Home → Now** can show a question from saved local evidence. A lightweight comparison runs about once a minute when the Orb is free. After 90 seconds without Reply activity, a separate worker can draft a competing hypothesis. Auto uses Qwen for this step. Explicit model pins are honored. The worker requires 16 GiB of spare memory above the model minimum, yields to active turns and respects mute, snooze and STOP. It has a 65-second time limit and waits at least 30 minutes between attempts. At most one idle hypothesis is saved per day. An unchanged, untested model proposal waits for evidence.

The worker receives aggregate observations and recent review summaries. It has no access to action tools, chat transcripts, venture descriptions, customer identities or brokerage data. It makes no website requests. Use `/business check` to refresh the public reading. The business notebook is stored in `~/.local/share/francis/operations/judgment.json`. A one-time challenge remains visible in its Reply conversation.

### Testing the predictions

Francis records a numerical prediction when the selected evidence supports a comparison. A later ATOM group must start after the prediction date. A uniquely weakest transition needs at least ten entrants. For a venture, the first qualifying follow-up needs at least ten additional reviewers. Late interest from earlier reviewers can make the result inconclusive. A missed prediction reduces the weight of that signal in subsequent decisions. An unchanged sample cannot count as confirmation.

Model proposals are fallible. A proposed test and its outcome are separate records. A full month without new observations can leave a question open. The desktop never launches a product, changes billing, contacts a customer or places an order through this review.

## ATOM customer path

One measurable outcome is **one paying customer who activates ATOM, completes a first build and can inspect the handoff**. Track how much support the customer needed and the cost of delivering that build before expanding.

Use `/business check` for a dated reading of [ATOM’s public notice](https://buildwithatom.com/#access). The parser recognizes a limited set of phrases for launch pricing, target dates and closed access. Confirm availability separately before drawing conclusions about purchases or activation.

### Proposed first week

1. **Days 1–2** — Verify the signup route for a first-time visitor. If public access is intentionally closed, use a test environment and record what remains gated.
2. **Days 3–4** — In test mode, confirm one subscription grants exactly one license. Check that an eligible test account can download and activate on a clean device.
3. **Days 5–6** — Complete a first build from a sample project. Open the handoff and record failures, elapsed time and support needed.
4. **Day 7** — Decide whether a paid pilot is ready. Keep test runs out of real customer totals. A successful rehearsal leaves actual paid use unverified.

`/business check` makes one request to the public homepage. It reads the launch notice without logging in or following links. Unrecognized wording yields an unknown status. An apparent mismatch between a closure and reported use triggers a check of dates and access routes.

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
