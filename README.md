# mockkit by example

1,062 tests that show how to use [mockkit](https://github.com/phungmanhcuong/mockkit) on a realistic AWS project, without
an AWS account and without a network. New here? Start with [your first Lambda test](#your-first-lambda-test) and
`tests/quoting/test_1_one_function.py`, then `test_a_starts_b_starts_c` in `tests/test_chain.py`. Looking for a hard
Lambda function like yours? [recipes](recipes/README.md) has fourteen, each in a folder of its own.
Is your function split into many files? See [One function in many files](recipes/README.md#one-function-in-many-files).
**Which style of test?** [styles](styles/README.md) tests one function in five ways. **Old code without tests?** [legacy](legacy/README.md) says where to begin. **New code?** [blueprint](blueprint/README.md) shows
a structure that is easy to test, and which test goes where.

The project is a small order service: an HTTP API takes orders, and a chain of functions ships, announces, invoices and
mails them. A second flow takes goods back and refunds them. A third one makes price quotes, with functions that call
each other.

```mermaid
flowchart LR
  C[Client] -->|"POST /orders, GET /orders/{id}"| G[API Gateway<br>HTTP API, IAM auth]
  G --> A[Lambda api]
  A -->|save, read| D[(DynamoDB<br>orders)]
  A -->|order_id| Q[SQS ship]
  Q -->|up to 5| W[Lambda worker]
  Q -.->|after 5 tries| X[SQS ship-dead] -.-> AL[Alarm]
  W -->|read, finish| D
  W -->|token| P[SSM parameter]
  W -->|buy a label| E[Carrier's web API]
  D -->|stream| N[Lambda announce]
  N -->|OrderShipped| B{{Event bus}}
  B -->|rule| I[Lambda invoice]
  I -->|invoices/ID.json| S[(S3 documents)]
  S -->|notification| M[Lambda mail]
  M --> SES[SES]
  T([every night]) --> R[Lambda report] -->|reports/DATE.json| S
  N & I & M & R -.->|after all tries| F[SQS failures] -.-> AL
```

| Folder | Holds |
|---|---|
| `src/orders` | Six Lambda handlers (`api`, `worker`, `announce`, `invoice`, `mail`, `report`), the table (`store.py`), the carrier's API (`carrier.py`) |
| `src/returns` | Eleven Lambda handlers of the return flow, its rules (`rules.py`) and the payment provider's API (`payment.py`) |
| `src/quotes` | Five small Lambda handlers that call each other, and how they do it (`call.py`) |
| `tests` | The tests; `tests/mocks` has JSON files with what AWS and the carrier answer; a short answer stands in the test itself. `tests/returning` has those of the return flow, `tests/quoting` those of the quotes |
| `styles` | One small function tested in five styles: stub, JSON, Jsonnet, Given/When/Then, cases without Python |
| `legacy` | Three messy programs, tested without changing them, and one of them cleaned |
| `blueprint` | A small function with an ideal structure, and a test file for each part |
| `recipes` | Fourteen hard Lambda functions on their own: one in many files, a model with tools, a MySQL transaction, and more |
| `terraform` | All AWS resources; `terraform/policies` has the IAM policy of each function |
| `.gitlab-ci.yml` | Checks on every merge request; plan and deploy only after you set them up |

## Your first Lambda test

A handler is a plain Python function. The test sets the environment variables that Terraform sets on AWS (`env`), says what
AWS answers, calls the handler, and looks at the result:

```python
@pytest.mark.mockkit(env={"PRICES_TABLE": "prices"})
def test_the_same_answer_in_one_line(mockkit):
    # what the function must ask DynamoDB, and what DynamoDB answers
    question = {"TableName": "prices", "Key": {"pk": "kettle"}}
    mockkit.stub("dynamodb.GetItem", question, {"Item": {"cents": 4200}})

    # the Lambda function runs here
    assert mockkit.invoke(discount.handler, ONE_KETTLE) == {"net_cents": [4200]}
```

```mermaid
flowchart LR
  T[test] -->|"mockkit.invoke(handler, event)"| H["discount.handler(event, context)"]
  H -->|boto3: GetItem| M{{mockkit}}
  M -->|the answer of the stub| H
  H -->|what it returns| T
```

`mockkit.invoke` makes the `context` and calls the handler as Lambda does. Many tests here hide that line in a small helper:
`run("discount", event)`, or `story.when("Ann orders", mockkit.invoke, api.handler, event)`, which calls it for you.

**When the function has a bug**, the test shows what it sent. Here it asks for `KETTLE`:

```text
E     test_1_one_function.py:66: stub dynamodb.GetItem: match.Key.pk.S: stub wants 'kettle', request has 'KETTLE'
------------------------------ mockkit: what was sent ------------------------------
#1 dynamodb.GetItem {"TableName": "prices", "Key": {"pk": "KETTLE"}}
   no stub answered
```

| Where the answer of AWS stands | Good for | Example |
|---|---|---|
| In the test: `mockkit.stub(...)` | A short answer of one test | `test_the_same_answer_in_one_line` |
| In a JSON file: `@pytest.mark.mockkit("mocks/one_price.json")` | Long answers, answers for many tests, tables and queues | `test_one_answer_of_aws_written_down`, the same test |
| In a table that works: `resources` in the JSON file | A function that writes and reads again | `test_a_table_with_items` |

## Run the checks

Needs [uv](https://docs.astral.sh/uv/) and git.

```bash
uv sync
uv run pytest --cov
uv run pytest recipes/chat                # one recipe
uv run pytest --mockkit-weather=rough     # AWS on a bad day: messages twice, throttling, stale reads
uv run ruff check . && uv run mypy
cd terraform && terraform init -backend=false && terraform validate
```

## How the tests use mockkit

### A starts B starts C

`tests/test_chain.py` calls only the first function. mockkit takes each message, stream record, event and
notification that comes out, and runs the next function with it:

```text
A api -> SQS -> B worker -> table stream -> C announce -> event bus -> D invoice -> S3 -> E mail
```

| Test | Shows |
|---|---|
| `test_a_starts_b_starts_c` | The smallest chain. Start here |
| `test_one_order_runs_through_all_five_links` | The whole chain, with messages late, at once and twice |
| `test_the_links_run_in_this_order` | `in_order` over AWS calls and web calls of all functions |
| `test_two_orders_do_not_mix` | Two orders in one run, with labels made from each request |
| `test_a_refused_order_goes_no_further_than_the_news` | A chain that ends early on purpose: `story.dropped` |
| `test_a_link_that_keeps_failing_leaves_a_note` | Three tries, then the failure record in a queue |
| `test_a_link_that_fails_once_does_not_break_the_chain` | An outage, and `mockkit.clock` to let nine minutes pass |
| `test_a_link_whose_role_misses_a_permission` | D may not write to the bucket: where the chain stops, and what the failure note says |
| `test_the_last_link_tries_again_and_mails_once` | A retry of the last function without a second mail |
| `test_step_by_step` | `delivery = "manual"`: what the world looks like between two links |
| `test_the_chain_in_bad_weather` | Eight kinds of bad AWS weather, the same result |

Each function runs with its own role. `test_a_link_cannot_borrow_a_permission` shows why: with one role for all of them,
a permission that the last function lacks goes unnoticed, because another one has it.

### One Lambda, and Lambdas that call each other

```mermaid
flowchart LR
  C[Client] -->|POST /quotes| Q[quote]
  Q ==>|"waits: up to 4 at once"| D[discount] --> P[(DynamoDB<br>prices)]
  Q ==>|"waits: alias live"| T[tax]
  Q -.->|"does not wait"| A[audit] --> R[(DynamoDB<br>quotes)]
  N([every night]) --> L[reprice] ==> D & T
  L -.-> A
  L -.->|"the rest of a long list"| L
  A & L -.->|after 3 tries| F[SQS failures]
```

The files in `tests/quoting` go from easy to hard:

| File | Shows |
|---|---|
| `test_1_one_function.py` | One handler alone: event, context, environment, an error, one answer in the test or in a file, a table, what stays in memory between two calls |
| `test_2_calls_and_waits.py` | A asks B: the real B or an answer written down; B fails and the call still says 200; B is busy, breaks, or answers something else; four calls at the same time |
| `test_3_does_not_wait.py` | A -> B -> C without waiting: the tries after one and two minutes, the note after the last one, an event twice or too late |
| `test_4_limits.py` | 6 MB and 1 MB, a function that stops before its time is up and calls itself with the rest, and why that must end |
| `test_5_front_doors.py` | One function behind an HTTP API, a REST API, a function URL and a load balancer |
| `test_6_roles_and_races.py` | A role for each function, nothing missing and nothing to spare; the right function with the wrong alias; several calls at once |

How `run`, `real` and `ask` work is in `tests/quoting/conftest.py`: the function that is asked runs its real code, with its
own role. mockkit starts no Lambda environment: "in memory" means the variables of the Python module. This flow has not
been on AWS yet. How `Invoke` answers comes from AWS's documentation and from answers recorded on AWS.

### A role with enough permissions, or one too few

`tests/test_permissions.py` runs each function as its own IAM role. The roles are the policy files Terraform deploys.

| Test | Shows |
|---|---|
| `test_the_role_is_enough` | Each function does its whole work with its role |
| `test_no_permission_is_there_for_nothing` | Each permission is taken away in turn, and the work must fail. A permission nobody needs fails the test too |
| `test_the_right_action_on_the_wrong_folder` | The action is allowed, but on another resource |
| `test_a_deny_wins_over_an_allow` | An explicit `Deny` |
| `test_the_role_cannot_do_the_work_of_another` | `mockkit.as_role()`: one call as the role, without a function |
| `test_an_order_is_saved_though_the_api_may_not_send` and the two after it | What a missing permission leaves behind |

`roles.change(role, action)` makes a role without one permission; `roles.change(role, action, resource)` moves it.
mockkit does not check who may assume a role, conditions, bucket and queue policies, or which address may be mailed.

### Returning goods: more services, and three companies outside AWS

```mermaid
flowchart LR
  C[Customer] -->|POST /returns| A[claims] -->|link| C
  C -->|uploads the receipt| R[(S3 receipts)] --> B[scan] --> X[Textract]
  X -->|SNS: done| D[decide]
  D -->|approved| F
  D -->|doubtful| P[Staff] -->|approves| F
  subgraph F[Step Functions]
    direction LR
    F1[refund and wait] --> F2[restock] --> F3[tell]
    F2 -.->|fails| F4[undo]
  end
  F1 -->|refund| V[Payment provider] -->|signed call| W[webhook, KMS] -->|task token| F1
  F3 -->|SNS, by filter| M[mail] & Q[SQS] & P
  Q --> G[partner] -->|STS: role in their account| L[Logistics partner]
  F3 -->|Kinesis| J[figures]
```

| File in `tests/returning` | Shows |
|---|---|
| `test_returns_rules.py` | A decision table without AWS: days, amounts, receipts that are hard to read |
| `test_returns_claims.py` | A request, a presigned link, an approval by a person |
| `test_returns_services.py` | Textract jobs in pages, SNS filters, a role in another account, a Kinesis stream, a DynamoDB transaction |
| `test_returns_outside.py` | The payment provider both ways: our calls, a rotated key, and its signed calls to us |
| `test_returns_workflow.py` | The workflow file itself: waiting for a token, retries, results that cross, undoing in reverse order |
| `test_returns_flow.py` | From the claim to the figures, also in bad weather and with two customers at the same moment |
| `test_returns_permissions.py` | Every role: enough, and one permission too few |

`machine.py` runs `terraform/workflows/refund.asl.json` with the real functions, because mockkit answers the calls of
Step Functions but runs no workflow. It is a small imitation of the states we use. This flow has not been on AWS yet.

### Fourteen recipes

| [Recipe](recipes/README.md) | One hard thing it shows |
|---|---|
| `checkout` | One function in many files, shared with two others: how to test a file alone, the handler alone, and all together |
| `assistant` | A model on Bedrock that uses tools, and a customer who tries to talk it into a refund |
| `importer` | A file too large for one run: the function goes on at the right byte |
| `seats` | A DynamoDB transaction, and ten customers for the last seat |
| `accounts` | MySQL: a deadlock, a failover, and a lost answer to `COMMIT` |
| `search` | A table's stream into OpenSearch, with signed requests and records that never work |
| `login` | An authorizer that checks real signed tokens, and forged ones |
| `rotate` | A new API key in four steps, each of which may run twice |
| `chat` | WebSockets: a message to 122 people, some of them gone |
| `saga` | Three companies, one order, and a function that dies at each of its notes |
| `moves` | A FIFO queue, and what one bad message does to the good ones behind it |
| `athena` | A slow query: wait, stop in time, read the pages |
| `stack` | A CloudFormation resource that must always answer |
| `reminders` | Letters each night, none of them twice; its mock files are written in Jsonnet |

### One feature at a time

| To see | Read |
|---|---|
| **One answer of AWS in one line** (`mockkit.stub`), errors too | `tests/quoting/test_1_one_function.py`, `tests/returning/test_returns_services.py` |
| A rule instead of a value: a function in `match` | `test_a_function_says_which_question_fits` |
| Tables, queues and buckets set up and checked in JSON | `test_api.py` and `mocks/test_api` |
| **The IAM policies Terraform deploys, tested** | `roles.py`, used by most tests |
| One permission taken away (`deny`) | `test_retries.py` |
| boto3's real retries: tries and waiting time | `test_retries.py` |
| A web API held to its OpenAPI contract, answers made from the request | `test_carrier.py`, `specs/carrier.yaml` |
| A connection reset, an empty answer, a slow server | `test_carrier.py` |
| Records of a DynamoDB stream, a batch that half fails, a function as the answer (`answer`) | `test_announce.py` |
| S3 events, a write that must happen once, keys with spaces | `test_documents.py` |
| A schedule, a listing in pages with an empty page, chosen weather | `test_report.py` |
| Tests written in JSON only | `read_order.cases.json` |
| Names that code and Terraform must share | `test_terraform.py` |
| An outside system: wrong answers, redirects, lost answers, HTTPS | `test_external.py` |
| Several functions at the same moment, with a race that happens every time | `test_concurrent.py` |
| A MySQL server that breaks in the middle of a transaction | `recipes/accounts` |
| **Where to test old code** (`mockkit scan`), addresses written into the code (`hosts=`) | [legacy](legacy/README.md) |
| Which test goes where, and code that makes it easy | [blueprint](blueprint/README.md) |
| **The same test in five styles**, and which mistakes each of them notices | [styles](styles/README.md) |
| **Given, When, Then** for one large function | `recipes/checkout/test_story.py` |
| **Mock files in Jsonnet**: loops, functions, one file for many tests | `styles/test_3_jsonnet.py`, `test_jsonnet.py`, `recipes/reminders` ([when it helps](recipes/README.md#mock-files-in-jsonnet)) |
| Mock files put together from smaller ones (`include`) | `recipes/checkout/mocks/shop.json` |
| OpenSearch: `_bulk`, errors of single documents, signatures | `recipes/search` |
| The clock of the test for the code, too (`mockkit.clock.frozen`) | `recipes/seats`, `recipes/login` |
| A FIFO queue | `recipes/moves` |

Three tests are marked `xfail`: they show two known bugs of the worker, an empty label and a changed token.

A run of all tests also fails when a request is looked at by no test: a wrong one would pass them all. That is how the
missing check in `recipes/athena` was found, that the results belong to the query that was started.

To add a test, write the call and the assertion, then let mockkit write the stubs:
`uv run pytest --mockkit-fill -k your_test`, and fill in the answers.

## Choices worth knowing

- **Sending the same order twice makes one order.** With an `Idempotency-Key` header, a repeated `POST` returns the
  first order. It also sends the queue message again if the first try stopped between the table and the queue.
- **The worker can see a message twice.** It skips finished orders, closes an order only while it is `NEW`, and gives
  the carrier the order's id as its idempotency key.
- **The API is not public.** Requests need SigV4 signatures (`execute-api`), and the stage is limited to 10 requests a second.
- **Every later link can run twice.** An invoice is written only if there is none, and a mail is claimed on the order first.
  If the function dies between the claim and the mail, that mail is lost: better than mailing twice.
- **The carrier's token is not in Terraform**, so it is not in the state either.

## Deploying

Nothing is deployed now, and the pipeline does not touch AWS until these steps are done:

1. In AWS, create an IAM role that trusts GitLab's OIDC provider for this project's `main` branch only, with the
   permissions for the resources in `terraform/`.
2. In AWS, create the token: `aws ssm put-parameter --type SecureString --name /order-service/carrier-token --value ...`
3. In AWS, verify the sender's address in SES, and put prices into the `prices` table: `pk` is the sku, `cents` a number.
4. For the return flow: put the payment provider's API key into the secret `order-service/payment-key`, import the HMAC key
   agreed on with them into KMS, and give their address and the partner's role, external id and bucket to Terraform.
5. In GitLab, set the CI/CD variables `AWS_ROLE_ARN`, `AWS_REGION`, `CARRIER_URL`, `MAIL_FROM`, `MAIL_TO`, `PAYMENT_URL`
   and `PARTNER` (protected; `PARTNER` is JSON).
6. The next pipeline on `main` shows a plan. Read it, then press `deploy`.

On 2026-12-23 the Terraform of the order flow (without returns) was applied to a real account (us-east-1), the chain was run and compared with the tests,
and everything was deleted again. That was done by hand; the `plan` and `deploy` jobs have not run yet. The orders table is
protected against deletion: turn that off first if you want to destroy everything.

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) has the setup and the checks. Security: [SECURITY.md](SECURITY.md).
