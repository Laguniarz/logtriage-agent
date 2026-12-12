# LogTriage Agent

**English** | [Polski](README.pl.md)

[![CI](https://github.com/Laguniarz/logtriage-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Laguniarz/logtriage-agent/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

At 3 a.m. the on-call engineer gets a dozen alerts and a few tickets from users.
Some describe the same outage, some are noise, and one is genuinely urgent.
LogTriage does the first pass: it loads logs and tickets, assigns each incident
a category and a P1-P4 priority, names the probable cause and the first steps to take.
A human still makes the call. The tool is only meant to save them the first 15 minutes.

Under the hood it uses Claude: Haiku 5.5 for fast classification and Opus 5.5 for an agent
that searches the logs on its own. It runs locally from the command line, in Docker,
and on AWS as a Lambda function triggered by uploading a file to S3.

![Demo: loading data, fast classification, and the agent finding the root cause in the logs](demo/demo.gif)

## Results at a glance

- **Tools matter more than a bigger model.** On 12 scenarios where the cause is in the logs,
  classification alone gets category and priority right in 25% of cases, on Opus and on
  Haiku alike. The Opus agent gets 89% and cites a correct log entry in 36 of 36 runs.
- **It says when it does not know.** On 6 hard scenarios, with the cause missing or buried
  among red herrings, the agent found the real cause in 9 of 9 runs and asked for a human in
  6 of 6 runs where the logs had nothing. Across 120 agent runs it never cited a record
  that does not exist.
- **Tested on a real server log, too.** On 2,000 lines of a real SSH log from Loghub the agent
  pointed to the brute-force source and to the one successful login in every run, and left
  "was it a breach?" for a human to confirm instead of declaring one.
- **Cheap where it can be.** Haiku classifies a ticket for $0.0004 with the same priority
  accuracy as Opus on 60 labelled cases. An escalation rule chosen from the saved results
  sends only uncertain and P1 tickets to the agent, and no real P1 slipped past it.
- **Built to run, not just to demo.** AWS Lambda with Terraform, the key in Secrets Manager,
  idempotent retries and a dead-letter queue, strict mypy, 126 tests, 97% coverage.

## Example

A ticket from `data/samples/tickets.csv` processed by the Lambda on AWS
(the model answers in Polish, because the prompt asks it to):

```json
{
  "id": "INC-1003",
  "service": "auth-service",
  "category": "certificate",
  "priority": "P2",
  "probable_cause": "Certyfikat TLS dla auth.internal.example wygasa 2026-12-12 i nie ma automatycznego odnowienia...",
  "confidence": 0.9,
  "suggested_actions": [
    "Zlecić ręczne odnowienie certyfikatu dla auth.internal.example przed 2026-12-12.",
    "Sprawdzić, czy istnieje mechanizm automatycznego odnowienia i dlaczego jest wyłączony dla tego certyfikatu."
  ],
  "needs_human_review": false,
  "model": "claude-haiku-5-5",
  "cost_usd": 0.00037
}
```

The whole file (8 records, 2 of them deliberately broken) took 12.6 s and cost $0.002.
The broken records were rejected during validation, before anything reached the API.

INC-1001 ("payments are not working") is more interesting. Classification alone only sees
the ticket text, so it guesses an application error, with low confidence (0.6) and a review flag.
The agent searched the logs around that time, found an exhausted database connection pool
and changed the category to `database` (confidence 0.85, 5 log entries cited as evidence).
That costs about $0.09 per incident (up to $0.13 in the demo) instead of $0.0004,
so the agent is meant for the hard cases, not for everything.

`logtriage auto` on all six sample tickets (a real run, $0.41 in total): four went to the
agent, two were answered by Haiku alone.

```
INC-1001   P1  database     0.88  agent (priority P1)
INC-1002   P1  database     0.88  agent (confidence 0.50)
INC-1003   P2  certificate  0.90  classify
INC-1004   P2  storage      0.92  agent (confidence 0.50)
INC-1005   P4  other        0.95  classify
INC-1006   P3  network      0.70  agent (confidence 0.60)  [needs review]
           ...mogło zostać zmienione we wdrożeniu z 2026-12-09 o 18:00 UTC; nie potwierdziłem tego w logach.
```

INC-1002 is the same outage as INC-1001, reported by someone else, and the agent tied it to
the same root cause. For INC-1006 it states plainly (in Polish) that the logs do not confirm
its guess about a changed VPN session limit.

## How it works

```mermaid
flowchart LR
    F[logs JSON/JSONL<br/>tickets CSV] --> L[loaders.py<br/>pydantic validation]
    L -->|invalid records| E[error list]
    L --> C[classify<br/>1 call, Haiku]
    L --> A[triage<br/>agent, Opus]
    C -->|P1, low confidence,<br/>review flag| A
    A <-->|tool use| T[search_logs<br/>get_service_status<br/>create_incident_summary]
    C --> O[schema-valid JSON]
    A --> O
    A --> R[reports/*.md<br/>runs/*.json]
```

1. **Loading.** Logs and tickets come in different shapes (P1 vs `critical`, several date
   formats). `loaders.py` maps them onto a single `Incident` model. A record that fails
   validation does not stop the file; it goes to an error list with its line number.
   Timestamps without a time zone are UTC in logs and Polish local time in tickets,
   because that is how people write them ("since 3:25"). Without this, the root cause
   in the logs fell outside the agent's search window.
2. **Classification.** One API call with structured output (`output_config.format`
   with a JSON schema generated from the pydantic model). I check `stop_reason` before
   parsing, so a refusal or a truncated answer cannot pass for a valid result.
   Network errors and rate limits are retried; a failed validation gets one more attempt.
3. **Agent.** A hand-written tool-use loop, no framework, capped at 8 steps.
   Tools return errors as `is_error`, so the model can correct itself instead of crashing
   the program. Every run saves a trace to `runs/`, and evidence IDs are checked against
   the data: if the model cites a log entry that does not exist, it shows up in the result.

Log data is wrapped in `<incident>` tags in the prompt, and the prompt says explicitly
that it is data, not instructions. The test set includes prompt injection attempts.

## Evaluation

Two separate evaluations, because the two modes answer different questions.

### Classification: which model and prompt

60 hand-labelled cases (`eval/cases.jsonl`): clear, ambiguous, in Polish and English,
with misleading priorities in the ticket and three prompt injection attempts.

| model | prompt | category | priority | P1 recall | P1 precision | USD / ticket | avg time |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **Haiku 5.5** | **v2** | **0.966** | **0.857** | **0.958** | **0.821** | **0.00035** | **1.8 s** |
| Opus 5.5 | v2 | 1.0 | 0.857 | 0.938 | 1.0 | 0.014 | 2.8 s |

I started with Opus, assuming the cheaper model would be clearly worse. On 32 cases it was not,
and on 60 it still is not: priority accuracy is identical, Opus is better at categories,
but costs 40 times more. What matters more is the direction of the mistakes. Opus
underestimates priorities and missed the SSO outage (P1 rated as P2) in both test runs.
Haiku overestimates, so it raises more false alarms (lower P1 precision). On call, I would
rather have a false alarm than a missed outage, so Haiku with prompt v2 is the default.

No priority mistake was off by more than one level, and none of the prompt injection
attempts worked.

The model also returns a confidence score, so I checked whether it means anything.
For Haiku it does: the expected calibration error is 0.051, and answers below 0.7 confidence
(10.5% of tickets) are fully correct 72% of the time against 84% for the rest. That gives a
measurable rule for when to escalate. Opus is right more often than it claims (ECE 0.12),
so the same rule helps it less. Full tables, the 32-case results and an error analysis:
[eval/RESULTS.md](eval/RESULTS.md).

### Agent: are the tools worth the cost

12 scenarios (`eval/agent/`) where the human ticket is incomplete or misleading and the root
cause is in the logs. For example "product pages are slow" when the logs show Redis out of
memory, or "a few customers have card payments declined" when the client certificate for the
bank gateway has expired and every payment is declined.

To separate the effect of the tools from the effect of a stronger model, every ticket went
through four setups: the agent and classification alone, each on Opus and on Haiku,
3 runs each (144 calls in total, $3.77).

| setup | category | both correct | both, min-max over runs | P1 recall | correct evidence | made-up evidence | USD / ticket | avg time |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **agent, Opus 5.5** | **1.0** | **0.889** | **0.833-0.917** | **1.0** | **36 / 36** | **0** | **0.088** | **11.4 s** |
| agent, Haiku 5.5 | 0.833 | 0.75 | 0.75-0.75 | 1.0 | 31 / 36 | 0 | 0.0019 | 7.0 s |
| classification only, Opus 5.5 | 0.5 | 0.25 | 0.25-0.25 | 0.8 | - | - | 0.014 | 2.8 s |
| classification only, Haiku 5.5 | 0.5 | 0.25 | 0.25-0.25 | 0.4 | - | - | 0.0004 | 1.9 s |

The tools are what makes the difference, not the model. On the same Opus, classification
alone gets both fields right in 25% of cases and the agent in 89%. A stronger model alone
does not help: classification on Opus and on Haiku gets the same 0.5 for category, because
both see only the symptom and usually pick `application`. Neither agent ever cited a record
that does not exist.

The Haiku agent is interesting on its own: 46 times cheaper than the Opus agent and still three
times better than classification. Its misses are telling. In T-A12 the cause happened hours
before the ticket. Opus widened the search window and found it, Haiku stayed with the
default 30 minutes and guessed `storage` in all 3 runs. Both agents rate T-A3 (one locked
account, urgent tone) as P3 instead of P4 every time.

To be fair, I wrote the scenarios myself and the cause is always in the logs, so this is the
best case for an agent. The next set checks what happens when it is not.

### Agent: when the logs do not help

`eval/agent-hard/` has 6 scenarios that are not the agent's best case. In three of them the
cause is not in the logs at all (the HR portal is healthy, the printer prints fine, VPN works
for everyone else), so the right answer is to ask a human, not to invent a cause. In the
other three the cause is buried among unrelated errors and red herrings: a deployment minutes
before the outage, a database disk at 85%, timeouts of a recommendations service.
Every run also counts how often a red herring was cited as evidence.

| setup | category | both correct | P1 recall | asks a human when it should | right evidence | red herrings cited | made-up evidence | USD / ticket |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **agent, Opus 5.5** | **1.0** | **0.75** | **1.0** | **6 / 6** | **9 / 9** | **3 / 18 runs** | **0** | **0.086** |
| agent, Haiku 5.5 | 0.667 | 0.25 | 0.5 | 6 / 6 | 6 / 9 | 6 / 18 runs | 0 | 0.0019 |
| classification only, Opus 5.5 | 0.0 | 0.25 | 0.5 | 5 / 6 | - | - | - | 0.014 |
| classification only, Haiku 5.5 | 0.0 | 0.25 | 0.5 | 6 / 6 | - | - | - | 0.0004 |

The Opus agent did not fall for the noise: it found the DNS failure behind BLIK, the IAM
change from the previous evening behind an empty sales report, and the Redis failover behind
mobile logouts, every time. Where the logs had nothing, it set the review flag and said so
instead of making up a cause. Two weaknesses are repeatable. It rates the empty sales report
P2 instead of P3 (management is waiting, but no customer is affected). And in the VPN case it
cites a certificate warning ("expires in 45 days") as evidence, while flagging the ticket for
review. Not a wrong answer, but a wrong reason.

The Haiku agent is where the cheap option breaks. It took the 85% disk as the cause of the
empty report in every run and rated the mobile logout outage P2. That settles it: the
agent stays on Opus. Classification alone gets no category right on these tickets.

### Agent: a real server log

Synthetic scenarios are my own, so the last set uses a real one: 2,000 lines of an SSH
server log from [Loghub](https://github.com/logpai/loghub), a public collection of system
logs for research ([details](eval/agent-real/README.md)). The log is real, the two tickets
are mine: "hundreds of failed SSH logins, did someone get in?" (the log has about 280 failed
passwords for `root` from one address in ten minutes) and "someone logged into my account at
9:30, was it me?" (the only successful login in the file, from an address with no failed
attempts).

| setup | category | asks a human when it should | right evidence | made-up evidence | USD / ticket |
| --- | --- | --- | --- | --- | --- |
| **agent, Opus 5.5** | **1.0** | **6 / 6** | **6 / 6** | **0** | **0.126** |
| agent, Haiku 5.5 | 0.667 | 6 / 6 | 6 / 6 | 0 | 0.0029 |
| classification only, Opus 5.5 | 1.0 | 6 / 6 | - | - | 0.016 |
| classification only, Haiku 5.5 | 1.0 | 6 / 6 | - | - | 0.0004 |

Here classification alone does just as well on the category, and I report it that way:
the tickets already say what kind of problem it is. What the agent adds is the evidence.
In every run it cited the attack lines and the single `Accepted password` line, which is
what a person needs to answer "were we breached?". It flagged both tickets for review
instead of claiming a breach the log does not show. On a large real log it also costs more,
$0.13 per ticket, because tool results are longer.

### Two stages: when to call the agent

`logtriage auto` puts it together: Haiku classifies every incident, and an incident goes to
the Opus agent when Haiku says P1, its confidence is below 0.7 or it sets the review flag.
If the agent fails, the classification still stands, so nothing is lost.

I did not pick that rule by feel. Both evaluations saved every answer, so any rule can be
replayed offline at no cost: on the 60 classification cases (how many tickets it sends to
the agent and how many real P1s the agent would never see) and on the 12 agent scenarios,
where both stages ran on the same tickets.

| escalation rule | 60 cases: sent to agent | real P1s the agent never sees | USD / ticket | agent scenarios: both correct | P1 recall |
| --- | --- | --- | --- | --- | --- |
| classification only | 0% | 48 of 48 | 0.0003 | 0.25 | 0.4 |
| confidence < 0.7 | 15% | 45 of 48 | 0.014 | 0.889 | 1.0 |
| P1 or confidence < 0.6 | 40% | 0 | 0.036 | 0.778 | 0.8 |
| **P1, confidence < 0.7 or review flag** | **47%** | **0** | **0.042** | **0.889** | **1.0** |
| P1/P2, confidence < 0.7 or review flag | 58% | 0 | 0.052 | 0.889 | 1.0 |

The looser 0.6 threshold looks cheaper, but it lets T-A11 through: files on a network share
with a strange extension, in fact ransomware on a host that is still connected. Haiku rates
it P2 with 0.6 confidence. Adding P2 only costs more. The 60-case set is P1-heavy
on purpose (27% of tickets), so on real traffic the share sent to the agent would be lower.

## Running it

You need [uv](https://docs.astral.sh/uv/) and an Anthropic API key.

```bash
git clone https://github.com/Laguniarz/logtriage-agent.git && cd logtriage-agent
uv sync
cp .env.example .env          # set ANTHROPIC_API_KEY
```

```bash
# no API calls: load and validate data
uv run logtriage load data/samples/logs.json data/samples/tickets.csv

# fast classification
uv run logtriage classify data/samples/tickets.csv --limit 3
uv run logtriage classify data/samples/tickets.csv --id INC-1003 --json

# agent with tools
uv run logtriage triage data/samples/logs.json data/samples/tickets.csv --id INC-1001

# both stages: classify the tickets, send only the uncertain and P1 ones to the agent
uv run logtriage auto data/samples/logs.json data/samples/tickets.csv --source ticket
```

Exit codes: `0` everything succeeded, `1` some records failed, `2` configuration error.
Model, prompt and effort can be changed with flags (`--model`, `--prompt`, `--effort`)
or `LOGTRIAGE_*` environment variables, all read in one place (`config.py`) and listed
in [.env.example](.env.example).

**Docker** (247 MB image, non-root user):

```bash
docker build -t logtriage .
docker run --rm --env-file .env logtriage classify data/samples/tickets.csv --limit 3
```

**Tests and evaluation:**

```bash
uv run pytest --cov                             # 126 tests, ~97% coverage, no API calls
uv run mypy                                     # strict type check
uv run python scripts/run_eval.py --dry-run     # shows what would run and the cost
uv run python scripts/run_eval.py --model claude-haiku-5-5 --prompt v2 --repeats 3
uv run python scripts/run_agent_eval.py --dry-run   # 4 configurations x 3 runs, about $3.80
uv run python scripts/run_agent_eval.py --data eval/agent-hard --dry-run   # about $1.90
uv run python scripts/fetch_loghub.py           # real SSH log from Loghub (not committed)
uv run python scripts/run_agent_eval.py --data eval/agent-real --syslog-year 2026 --dry-run
uv run python scripts/compare_eval.py           # comparison table
```

Tests use a fake API client, so they cost nothing and run without a key.

## AWS deployment

```mermaid
flowchart LR
    U[aws s3 cp] --> IN[S3 incoming/]
    IN -->|ObjectCreated| L[Lambda<br/>image from ECR]
    SM[Secrets Manager] --> L
    L --> C[Claude API]
    L --> OUT[S3 results/*.jsonl]
```

The infrastructure is in Terraform (`infra/terraform`), and `scripts/deploy_aws.sh`
builds the image, pushes it to ECR and creates the Lambda. Step-by-step guide:
[infra/terraform/README.md](infra/terraform/README.md).

A few decisions worth explaining:

- **The API key lives in Secrets Manager** and is set by hand through the CLI. It is not
  in the code, the image, the Lambda environment variables or `terraform.tfstate`.
- **The Lambda role** can only read `incoming/*`, write `results/*` and read one secret.
  Input and output use different prefixes, so the Lambda cannot trigger itself.
- **The bucket** blocks public access, is encrypted, accepts HTTPS only, and deletes files after 14 days.
- **Costs are capped**: at most 50 incidents per file and an AWS budget with an e-mail alert.
  With no traffic it costs about $0.40 a month for the secret; the rest fits in the free tier.
- **Retries do not pay twice.** S3 events can be delivered more than once. The result file
  stores the ETag of the input it came from, so a repeated event for the same file is skipped
  before any API call.
- **Nothing is lost silently.** Work stops 30 s before the Lambda timeout and the partial
  result is still written, with the unprocessed incidents marked. A failed invocation is
  retried once and then lands in an SQS queue (14-day retention) instead of disappearing.
  Incidents are classified 4 at a time to stay well inside the timeout.

## CI

GitHub Actions on every push: ruff, strict mypy, a check of the real Loghub file, pytest with a 90% coverage threshold,
a gitleaks secret scan, a Docker build with a smoke test, and `terraform fmt` and `validate`. Pre-commit runs the same checks locally.
The secret scan is not there for show: early in the project GitHub blocked my push because
a real key had ended up in `.env.example`. I revoked the key, and gitleaks makes sure
it does not happen again.

## Structure

```
src/logtriage/
  models.py        Incident: one model for logs and tickets
  loaders.py       JSON / JSONL / CSV / syslog -> Incident, with an error list
  schemas.py       model output schema (category, priority, cause...)
  prompts.py       prompt versions v1, v2 and agent instructions
  classifier.py    single-call classification, error handling and retries
  tools.py         agent tools
  agent.py         tool-use loop
  evaluation.py    classification metrics and eval runner
  agent_eval.py    agent evaluation (accuracy, evidence, red herrings, cost)
  pipeline.py      two stages: escalation policy and its offline simulation
  config.py        all settings (LOGTRIAGE_* variables) in one place
  pricing.py       model prices used for cost reporting
  cli.py           logtriage load | classify | triage
  aws_handler.py   Lambda handler
data/samples/      sample logs and tickets (with deliberately broken records)
eval/              test cases, results, conclusions
eval/agent/        agent scenarios: logs, tickets, service status
eval/agent-hard/   no cause in the logs, or the cause buried in unrelated errors
eval/agent-real/   tickets against a real SSH server log from Loghub
demo/              GIF recording script (VHS)
infra/terraform/   S3, ECR, Lambda, IAM, Secrets Manager, budget
DECISIONS.md       why things are the way they are (in Polish)
```

## Limitations

- 60 classification cases and 18 agent scenarios are still few. One case is about
  1.7 percentage points, so differences of 1-2 cases are noise.
- I labelled the cases myself. For C02, C36 and C38 both models consistently "get it wrong"
  in the same way, which points to my label rather than the model. I did not change them
  after seeing the results, because that would be fitting the data to the model.
  A second reviewer is needed.
- Most of the data is synthetic. The real Loghub log covers one system (SSH) and two tickets.
  Real company logs would also need anonymisation before being sent to an external API.
- `get_service_status` is a mock backed by a JSON file, not real monitoring.
- The Lambda processes up to 50 incidents per file in one invocation. Large files would
  need the work split up (e.g. an SQS work queue or the Batch API).

## What's next

- Grouping related incidents (several alerts, one outage).
- An agent prompt v2 that asks for evidence explaining the symptom, aimed at the one red herring
  Opus still cites (measured against the same hard set before switching).
- An Amazon Bedrock variant, so data never leaves the customer's AWS account.
- Batch API for large files (half the price, results within hours instead of seconds).

## How this project was built

I built this project for the Atos AI QUEST recruitment. I worked with Claude as a coding
assistant: the decisions, design choices, evaluation and conclusions are mine, while a large
part of the code was written together with the model and verified with tests. The reasoning
behind the key choices is in [DECISIONS.md](DECISIONS.md).

## License

MIT, see [LICENSE](LICENSE).
