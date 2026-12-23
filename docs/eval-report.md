# Evaluation

Measured 2026-12-23. Run it yourself (needs Postgres and Redis; no TMS, and no model unless
you ask for one):

```sh
uv run python -m evals.run                      # every committed case set, rules only
uv run python -m evals.run --cases evals/cases/fresh.jsonl --show-misses
uv run --env-file .env python -m evals.run --cases evals/cases/hard.jsonl --llm --gap 5
```

Each case is a scripted customer: an NDR reason, a language, what the customer says, and what
should end up in the TMS. It is played through the eval hooks, the conversation engine and the
outbox against a fake TMS. A case passes only if the action is right **and** the written fields
are right (day and slot; address line, landmark and pincode). Redirects and discount requests
pass only if nothing is written and the message was understood as that.

## The honest number

Two sets were written before the agent was ever run on them. These first scores are the best
guide to how it does on wording nobody has seen:

| Set | Cases | Rules only | Rules and live model |
|---|---|---|---|
| `hard.jsonl`: mixed difficulty | 50 | 86% | not measured |
| `fresh.jsonl`: written after the first round of fixes | 30 | **56.7%** | **76.7%** |

The second set is the sterner one. Both were written by the same author as the agent, so real
customers will probably be harder still.

## After fixing what they exposed

| Set | Cases | Rules only | Rules and live model |
|---|---|---|---|
| `ci.jsonl` (the build gate) | 30 | 100% | |
| `hard.jsonl` | 50 | 100% | 100%, partly on rules (below) |
| `fresh.jsonl` | 30 | 100% | 96.7% |

**These are fitted scores.** The fixes were made looking at these cases, so they show the
failures are gone, not how the agent does on new ones. The 300 conversations from the pilot
pack (not in this repository) score 100% for the same reason.

The new `opt_out` reading is a model's judgement, so it was checked for false alarms on
`hard.jsonl`, where few messages ask to stop. All 50 cases passed, but the free tier's daily
quota ran out partway: the model read 30 messages and 26 fell back to the rules. That is a
thin check, and worth repeating on a fresh day.

## What failed, and why

The worst failures first: ones where the customer's wish would have been ignored.

| # | What happened | Cause | Fix |
|---|---|---|---|
| 1 | "quit texting me", "msg karna band karo" and the like were ignored, so messages would continue (0 of 4 opt-outs on the unseen set) | The keyword list had gaps, and the model had no way to say "stop": there was nothing behind the list | More wording in all four languages, and an `opt_out` intent as a second net. The keyword check still runs first and needs no model |
| 2 | An address sent as one piece ("near the police station", "12/3 ... Nagar") was not masked before going to the model | The masker only looked at comma-separated runs | Single-piece house numbers, street numbers and landmark phrases are masked |
| 3 | "yes cancel it" to "shall we return it?" asked the same question again | Only a bare yes counted | A yes that repeats the request counts. Anything else in the message ("don't", "wait", a day) still writes nothing |
| 4 | An address without a pincode was never taken, so the bot kept asking for it | A line needed a pincode or landmark to count as an address | A line starting with a door number counts |
| 5 | "opp. Inorbit mall" broke the address in two | "opp." was read as the end of a sentence | Common abbreviations no longer end sentences |
| 6 | "I ordered by mistake, take it back", "nahi lena" and similar were not understood (rules only) | Missing wording | Added. With the model on, all six returns on the unseen set were already right |
| 7 | "before noon" booked the afternoon | "noon" alone means afternoon | "before noon", "first half" and the like mean morning |
| 8 | "salary comes tomorrow, bring it the day after in the evening" asked which day | Two days in one message gave none | The day that comes with a time wins, unless the customer offered a choice ("or") |
| 9 | "I'll pay with GPay" in Tamil script was lost even though the rules knew it | The model's "unclear" overrode the keywords | "Unclear" from the model no longer erases a keyword reading |
| 10 | A landmark sent on its own was ignored | Only read inside a longer address | Read on its own, unless it mentions a day or time |

Each has a test.

## Speed and cost

- Turn time with the app and fake TMS in one process: about 30 ms (median) on rules alone,
  and 2.6 s at the 95th percentile when the model is called. Against the real TMS, a turn that
  writes takes longer: a smoke run measured 3.3 s at the 95th percentile.
- Model requests: about 1 per conversation on the unseen set.
- The free tiers are small. One day's quota ran out after roughly 100 requests during these
  runs. Past that the agent reads with rules alone, which on new wording is much weaker (the
  56.7% above). A paid tier or more providers is the fix for real volume.
- **Cost per rescued shipment: about ₹0.7**, almost all of it messaging. This rests on two
  assumptions, both settings: ₹0.15 per outbound message (`MESSAGE_COST_INR`; the demo chat
  itself is free) and ₹88 to the dollar (`USD_INR`). Model calls are priced at list price,
  although the free tiers used here charge nothing. Hosting is not included. A rescue saves
  ₹150–200 of return shipping.

## Load

`scripts/load_test.py` runs 50 customers at once through the eval hooks, on one development
machine, against a fake TMS that answers at once and never fails, with no model. It shows what
the app and the call limit do, not what production will do.

| 50 customers | TMS key per conversation, 5 minutes | One shared key, 4 minutes |
|---|---|---|
| Bookings written | 2,810 | 20 |
| Errors | none | 645 starts refused (503) while the limit was full |
| Turn time, 95th percentile | 0.32 s | about 20 s: a booking waits for a free call, then the customer is told it is in hand |
| Busiest minute on one key (limit 30) | 3 | 28 |
| Refused by the TMS, or written twice | 0 | 0 |

One key is what one brand has, and it allows roughly 6 conversations a minute. The first run
of this case found a real fault: new conversations took every call as it came free, so **132
customers said yes and none of their bookings was written**. Four calls a minute are now kept
for confirmed writes, a write starts only with room for its read and itself, and waiting for
the limit no longer counts as a failed attempt. The same test then wrote 20.

At the client's volume (about 400 NDRs a day, one every 3 or 4 minutes) the limit is far away.

## Limits

- Scripted customers say their lines whatever the bot replies, so these sets cannot show how
  people react to a confusing question.
- Tamil and Hindi wording has not been checked by a native speaker.
- The build fails if `ci.jsonl` drops more than 3 points below `evals/baseline.json`. That
  catches regressions, not weakness on new wording.
