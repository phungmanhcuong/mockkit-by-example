# Recipes

Twelve Lambda functions that are hard to get right, each complete in its own folder. Copy one and change it.

| File | Holds |
|---|---|
| `app.py` | The function, about 100 lines |
| `role.json` | Its IAM role. The last test of each recipe shows that nothing in it is missing or to spare |
| `test_<name>.py` | The tests. Read the names first: they are the list of what can go wrong |
| `mocks/*.json` | What is there before a test starts: tables, queues, buckets, addresses |

`conftest.py` has what all share: `run(event)` calls the function with its role and with an empty memory.

```bash
uv run pytest recipes/chat
uv run pytest recipes --mockkit-weather=rough
```

## Which one do I need?

| Recipe | The function | What can go wrong, and is tested | mockkit in use |
|---|---|---|---|
| [assistant](assistant/app.py) | A model on Bedrock looks up orders and pays money back | It is talked into another customer's order, asks for ever, is slow or busy, refunds twice | `answer` with a script for the model, `together`, `meet` |
| [importer](importer/app.py) | Reads a price list of any size from S3 into DynamoDB | Time runs out, part of a batch is not written, bad rows, the file is replaced halfway | `story.on("lambda:...")`, the clock, `weather="rough"` |
| [seats](seats/app.py) | Holds seats for ten minutes, then sells them | Two want the same seat, a request comes twice, a conflict, a late payment | `together`, `clock.frozen()`, an error with its reasons (`extra`) |
| [accounts](accounts/app.py) | Moves money in a MySQL database | Deadlock, dead connection, new password, failover, no answer to `COMMIT` | `mysql` stubs, `mysql.committed`, `drop_connections()`, `failover()` |
| [search](search/app.py) | Keeps OpenSearch the same as a table | Records twice or late, one that never works, OpenSearch is busy | A stream in a story, `bulk_errors`, `require_sigv4` |
| [login](login/app.py) | Checks tokens for API Gateway | Forged tokens, new keys, the issuer is down, a flood of unknown keys | HTTP stubs, faults, `clock.frozen()` |
| [rotate](rotate/app.py) | Changes a partner's API key in four steps | A step fails or runs twice, the new key does not work | moto's Secrets Manager, HTTP stubs in order |
| [chat](chat/app.py) | Sends a message to everybody in a room | Some are gone, the room is large, API Gateway is busy | `answer`, `meet`, `strict_pages` |
| [saga](saga/app.py) | Stock, payment and parcel for one order | It dies between any two steps, a company says no, an answer is lost | An SQS poller in a story, faults, `weather="rough"` |
| [moves](moves/app.py) | Books stock movements in order | One fails and takes the good ones behind it along, a movement comes twice | A FIFO queue in a story, `messages` |
| [athena](athena/app.py) | A report from a slow query | It takes too long, fails, comes twice; empty cells | Stubs for a job and its states, `strict_pages`, the clock |
| [stack](stack/app.py) | Empties a bucket before CloudFormation deletes it | No answer, files that stay, too many files, somebody else's bucket | Stubs in front of moto, faults, a role without one action |

## How they work

A model with tools. The rules are in the tools, not in the prompt:

```mermaid
sequenceDiagram
  Customer->>assistant: "o-1 is broken"
  assistant->>Bedrock: the conversation and the tools
  Bedrock-->>assistant: use refund(o-1, broken)
  assistant->>DynamoDB: Ann's order? delivered? then REFUNDED
  assistant->>Bedrock: refunded, 42.00
  Bedrock-->>assistant: "You get your money back."
  assistant-->>Customer: the answer
```

An order at three companies. Every step is written down, so the function can die anywhere:

```mermaid
flowchart LR
  Q[SQS orders] --> S{{saga}}
  S -->|1| A[reserve stock] -->|2| B[charge the card] -->|3| C[send the parcel] --> D([DONE])
  C -.->|refused| B2[pay back] -.-> A2[put back] -.-> X([CANCELLED])
  S <-->|a note after each step| T[(sagas)]
```

A file too large for one run:

```mermaid
flowchart LR
  F[(S3 file)] -->|event| I{{importer}}
  I -->|25 rows at a time| P[(prices)]
  I -->|bad rows| R[(rejected/)]
  I -.->|"time is short: go on at byte n"| I
```

## Learned while writing them

- **One bad message in a FIFO queue takes the good ones behind it along.** They go back with it, each return counts as a
  try, and all of them end in the dead-letter queue. `moves` takes the bad one out itself.
- **`except client.exceptions.X` works only with the client that made the call.** Two threads that ask a `@cache`d
  function for a client at the same moment get two. Keep the client in a variable, and make it before the threads start.

## What they are not

- The recipes have not been on AWS, and there is no Terraform for them. How AWS answers comes from its documentation,
  from moto and from the answers mockkit was checked with.
- mockkit starts no Lambda environment, runs no SQL and no model: a test gives the answers.
- Two actions are in the roles though mockkit cannot check them: `es:ESHttpPost` (a plain web request) and
  `execute-api:ManageConnections`. The tests say so.
- `accounts` needs PyMySQL and `login` needs cryptography. Lambda does not bring them: put them into the package or a layer.
