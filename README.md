# Machine-Failure Triage

Rank machine runs by failure risk, so a fixed inspection budget
catches as many real failures as possible.

Data: AI4I 2020 Predictive Maintenance Dataset (UCI, CC BY 4.0),
10,000 synthetic rows. Synthetic, always labelled as such — this
says nothing about a real factory.
https://archive.ics.uci.edu/dataset/601/ai4i

## What the file actually shows (checked 2026-12-20)

- 339 failures in 10,000 rows (3.39%).
- The label does not perfectly match the five failure modes:
  27 rows disagree — 18 random-failure (RNF) rows are labelled
  no-failure, and 9 failures have no mode set.
- RNF appears 19 times, not the 5 the dataset page mentions.
- Product types are L 6,000 / M 2,997 / H 1,003, not 50/30/20.

## The leakage rule

TWF, HDF, PWF, OSF and RNF define the label, so they are never
features. Neither are the IDs. A test fails if they ever enter
the feature list. Only the six process inputs are used.

## Baseline result

Logistic regression on the six process inputs plus the fifteen
pairwise products of the five numeric ones, so the model can use
combinations like speed with torque. Stratified 80/20 split,
seed 42, failures weighted up. Accuracy is not reported: always
saying "no failure" scores 96.6% and catches nothing.

Inspecting the riskiest 5% of test runs (100 of 1,999) catches
45 of 67 failures — recall 67.2%. Random inspection would
catch about 5%. Average precision is 0.569. The plain model
without products caught 41/67 (61.2%, average precision 0.508)
on the same split, and the product model also won on three
other split seeds (average precision 0.528-0.611 against
0.447-0.515), so the gain is not one lucky split.

| Inspection budget | Failures caught | Recall |
| --- | --- | --- |
| Riskiest 1% (20 runs) | 17/67 | 25.4% |
| Riskiest 5% (100 runs) | 45/67 | 67.2% |
| Riskiest 10% (200 runs) | 50/67 | 74.6% |
| Riskiest 20% (400 runs) | 59/67 | 88.1% |

## Which failures it misses (checked 2026-12-22)

At the 5% budget, caught/total test failures by mode. A failure
can carry more than one mode, so these counts overlap:

- Overstrain (OSF): 22/23 — the easiest to rank.
- Power (PWF): 12/15.
- Heat dissipation (HDF): 16/28 — still the weak spot.
- Tool wear (TWF): 2/5 — too few test cases to judge firmly.
- Random (RNF): 0/0 in the test failures. Random failures are
  unpredictable by construction, so no claim is made about them.
- No mode set: 0/3 — the label disagreement above, still unexplained
  by the process inputs.

## Web page (added 2026-12-21)

    python3 web.py   # then open http://127.0.0.1:8000

Score one run, or paste a batch of runs and get them ranked for
inspection. The page carries weights trained on all 10,000 AI4I
rows, so it needs no dataset file; the evaluation above still
comes from the held-out split. The score ranks runs — it is not a
calibrated probability, and the page says so. Failure-mode
columns in a pasted batch are ignored, never scored. Nothing is
stored.

## Run it

Download `ai4i2020.csv` from UCI into this folder, then:

    python3 triage.py
    python3 -m unittest

Zero dependencies, Python standard library only. Next: deploy
the web page and check it on a phone.

## The logic, plainly

1. **Inputs:** product type, air/process temperature, speed, torque
   and tool wear — only what is known before a run fails.
2. **Leakage excluded:** TWF/HDF/PWF/OSF/RNF name the failure that
   already happened. Using them copies the answer, so they are banned
   from the features and ignored in pasted batches.
3. **Interaction features:** the fifteen pairwise products of the
   numeric inputs let the model see combinations (speed × torque is
   power; a small temperature gap at low speed is heat trouble).
   Recall at the 5% budget rose 61.2% → 67.2% with them.
4. **Risk score:** a ranking only. Higher = inspect earlier. It is
   not a calibrated probability, so 0.80 is not an 80% failure chance.
5. **5% inspection budget:** checking the riskiest 100 of 1,999
   held-out runs caught 45 of 67 failures. Recall 67.2% is that
   fraction; random checking catches about 5%. Average precision
   (0.569) summarises the ranking at every budget.
6. **Weak spot:** heat-dissipation failures, 16/28 caught. A low
   score does not clear a hot, slow run.
7. **Limits:** AI4I is synthetic. Retrain and recheck on real
   machine data before trusting this anywhere real.
