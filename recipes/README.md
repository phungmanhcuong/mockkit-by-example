# Recipes

Fourteen Lambda functions that are hard to get right, each complete in its own folder. Copy one and change it.
Is yours spread over many files? Start with [checkout](#one-function-in-many-files).

| File | Holds |
|---|---|
| `app.py` | The function, about 100 lines |
| `role.json` | Its IAM role. The last test of each recipe shows that nothing in it is missing or to spare |
| `test_<name>.py` | The tests. Read the names first: they are the list of what can go wrong |
| `mocks/*.json` | What is there before a test starts: tables, queues, buckets, addresses. In `reminders` they are [Jsonnet](#mock-files-in-jsonnet) |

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
| [reminders](reminders/app.py) | Each night, a letter to everybody whose invoice is late | A letter comes twice, the list has several pages, it is paid meanwhile, time runs out | Mock files in Jsonnet, `values`, `*.cases.jsonnet`, `meet` |
| [checkout](checkout/app.py) | An order: price, voucher, stock, payment, in many files that three functions share | See [below](#one-function-in-many-files) | `include`, `*.cases.json`, `create_autospec`, `as_role`, `clock.frozen()` |
| [stack](stack/app.py) | Empties a bucket before CloudFormation deletes it | No answer, files that stay, too many files, somebody else's bucket | Stubs in front of moto, faults, a role without one action |

## One function in many files

`checkout` is one Lambda function whose code is split by subject. Two more functions use the same files: `cancel` takes
an order back, `sweep` gives up orders that nobody finished.

```mermaid
flowchart TB
  subgraph H[the handlers: the order of the work]
    app & cancel & sweep
  end
  subgraph P[the parts: one subject each, they do not know each other]
    catalog & customers & shipping & vouchers & stock & payment & orders & news
  end
  subgraph R[the rules: no AWS, no clock]
    basket & pricing & money
  end
  app --> P
  app --> R
  cancel & sweep --> orders
  app & cancel & sweep --> undo --> payment & stock & vouchers
```

The tests have three levels. A mistake should fail on the lowest one that can see it:

| Level | What is real | What it finds | Tests |
|---|---|---|---|
| 1. A file alone | One file, and only its own tables or its own company | Wrong rules, wrong answers of AWS or of a company, doing it twice | `test_money.py`, `pricing.cases.json` (no Python at all), `test_basket.py`, `test_catalog_and_customers.py`, `test_shipping.py`, `test_vouchers_and_stock.py`, `test_payment.py`, `test_orders.py`, `test_news_and_undo.py` |
| 2. The handler alone | `app.py` and the rules; the parts are replaced | The wrong order of the work, a "no" that does not stop it | `test_app_alone.py` |
| 3. All together | All files, tables and companies | Files that do not fit: grams against kilograms, a refund that names another charge, a stop between two files | `test_app_together.py`, `test_cancel_and_sweep.py` |
| The borders | The text of the files | `stock` starts to import `payment`; a function without a variable it needs now | `test_borders.py` |

What helps:

- **One mock file for each part**, and `shop.json`, which only includes them. A test of `stock` has the table `stock` and no
  other: if the file reads something else, the test fails.
- **`create_autospec` for replaced files.** It knows the real functions. A plain `Mock` stays green when a neighbour changes.
- **Empty the memory of all files between two tests**, not only that of `app.py`: `load_anew` in `checkout/conftest.py`. Also
  between two functions: on AWS they do not share a memory.
- **A role for each function.** Shared files can do more than each function may.
- **Let it die between any two files** (`test_it_dies_and_the_customer_sends_again`): before and after each step, then the
  same request again.

## Mock files in Jsonnet

[Jsonnet](https://jsonnet.org) is JSON with variables, functions and loops. `reminders` uses it because its tests need much
similar data:

| File | What it saves |
|---|---|
| [`mocks/shop.jsonnet`](reminders/mocks/shop.jsonnet) | One file for 18 tests. Each says what is different: `values={"days": 14, "language": "de"}` |
| [`mocks/many.jsonnet`](reminders/mocks/many.jsonnet) | 120 invoices as the content of a table and as three pages: 50 lines with the library, instead of 354 lines of compact JSON |
| [`mocks/shop.libsonnet`](reminders/mocks/shop.libsonnet) | The functions both use, such as `invoice(...)` and `pages(...)` |
| [`letters.cases.jsonnet`](reminders/letters.cases.jsonnet) | The day before, on and after each limit. A new letter is one more line |

See what a file becomes: `uv run mockkit render recipes/reminders/mocks/shop.jsonnet --value days=14`

**When plain JSON is better:** the file is short and one test uses it. With its library, Jsonnet is smaller only from
about the fourth variant of a file on. JSON has nothing to learn, and `--mockkit-fill`
and `--mockkit-record` write it for you; they do not write Jsonnet. That is why the other recipes use JSON. To see JSON and Jsonnet side by side: [styles](../styles/README.md).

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

- **A mistake between two files shows only when both are real.** While `checkout` was written, each file passed its own
  tests. Together, in rough weather and with two clicks at once, a voucher was refused because the customer's own order
  had used it, and `sweep` needed a permission that only a shared file asks for.

## What they are not

- The recipes have not been on AWS, and there is no Terraform for them. How AWS answers comes from its documentation,
  from moto and from the answers mockkit was checked with.
- mockkit starts no Lambda environment, runs no SQL and no model: a test gives the answers.
- Two actions are in the roles though mockkit cannot check them: `es:ESHttpPost` (a plain web request) and
  `execute-api:ManageConnections`. The tests say so. Of `ses:SendEmail` it checks the action, not the address.
- `accounts` needs PyMySQL and `login` needs cryptography. Lambda does not bring them: put them into the package or a layer.
