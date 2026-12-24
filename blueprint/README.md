# A structure that is easy to test

A small Lambda function: a customer pays for an order with a gift card. The code is ordinary. What matters is **what is
where**. For the opposite, see [legacy](../legacy/README.md).

```text
blueprint/
├── src/giftcards/
│   ├── handler.py     the door: event in, answer out; puts the parts together
│   ├── work.py        the order of the work: ask, decide, write
│   ├── rules.py       what is right and what is not; calls nothing
│   ├── cards.py       the only file that knows DynamoDB
│   ├── shop.py        the only file that knows the shop's web API
│   └── settings.py    the only file that reads the environment
├── tests/             one test file for each of them
└── role.json          the IAM role, tested like code
```

```mermaid
flowchart LR
  H[handler] --> W[work] --> R[rules]
  H -->|makes and hands over| C[cards] & S[shop]
  W -.->|uses what it is given| C & S
  C --> D[(DynamoDB)]
  S --> A([web API])
```

## Where does a test go?

| Question | Test in | mockkit? | How many |
|---|---|---|---|
| Is this price, limit or date right? | `giftcard_rules.cases.json` | No | Many: one for each limit |
| Does a "no" stop the work? What if somebody was faster? | `test_giftcard_work.py` | No: parts of a few lines of Python | One for each turn |
| Is it stored and read correctly? | `test_giftcard_table.py` | Yes: a table | One for each thing the file can do |
| What if the company is slow, down or says no? | `test_giftcard_shop.py` | Yes: HTTP stubs and faults | One for each kind of answer |
| Do the files fit together? Is the role enough? Two clicks at once? | `test_giftcard_handler.py` | Yes: everything | Few |
| Is the structure still like this? | `test_giftcard_structure.py` | `mockkit scan` | One for each border |

**A mistake should fail in one place, and the place says what is wrong.** A wrong limit fails in the rules, a renamed
attribute in the table test, a missing permission in the handler test.

## Six habits that make the difference

| Habit | Why it helps a test | In old code instead |
|---|---|---|
| Rules get values and give values | No mock. A new rule is one line of JSON | Rules between two calls: every test needs all mocks |
| Each outside thing has one file | Its odd answers are tested once. The rest gets a `Card` or an `int` | The address and the retries in the middle of a loop |
| The work gets its parts as arguments | A test gives it others, without patching | The function makes its own client |
| Settings are read when they are needed | `env=` is enough | `os.environ` at the top: the import fails |
| Today is an argument | A test names a day | `datetime.now()` in a rule |
| Errors have names: `Refused`, `NoAnswer`, `Changed` | A test says which one it expects, the handler turns each into an answer | `except Exception` and a counter |

## When it is too much

Six files for a function of 20 lines are too many. Begin with one `app.py`, as the [recipes](../recipes/README.md) do, and
keep the rules in functions that call nothing. Split when a second function needs a part, or when a test needs a mock
only to reach a rule.
