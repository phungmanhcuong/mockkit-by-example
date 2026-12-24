# Old code without tests

Three programs as one finds them: no tests, everything in one place, addresses in the middle of the code. The files
`app.py` are messy on purpose. Each has its tests **without a change to the code**.

| Folder | The code | How the tests get in |
|---|---|---|
| [old_invoices](old_invoices/app.py) | One Lambda function of 60 lines: a bank's address in it, a global that remembers, every error swallowed | Through the handler. `hosts=` answers for the bank |
| [old_orders](old_orders/app.py) | A class that connects to MySQL and a web address when it is made, and one object of it for everybody | Through `place_order`, with `hosts=` for both. The rules alone: on an object that was never made (`object.__new__`) |
| [old_export](old_export/app.py) | A script without a function | `runpy.run_path`, with its argument in `sys.argv` |

```bash
uv run pytest legacy
```

## Where do I begin?

```bash
uv run mockkit scan legacy/old_invoices/app.py
```

```text
1. START HERE: nobody in these files calls them, so what they do is what users see

  old_invoices.app.lambda_handler  (legacy/old_invoices/app.py:20, 64 lines, 20 branches, 21 with what it calls)
    mock    dynamodb.Scan  (line 25)
    mock    POST https://pay.oldbank.example  (line 59)
    ...
    in the way: time.sleep() (line 63)
        do not wait: `monkeypatch.setattr("time.sleep", lambda s: None)`
```

It reads the code and never runs it. It also prints a first test. Then `pytest --mockkit-fill` writes down what the function
asks, and you type the answers.

## old_invoices, step by step

| Step | File | What happens |
|---|---|---|
| 1. Hold on to what it does today | [test_as_it_is.py](old_invoices/test_as_it_is.py) | Tests from outside: tables, bank, report. Nobody asks yet whether it is right |
| 2. Clean, and change nothing else | [tidy.py](old_invoices/tidy.py) | The same tests run on the old and on the new code |
| 3. Cut out the rules | [fees.py](old_invoices/fees.py) | They call nothing any more |
| 4. Test the rules directly | [fees.cases.json](old_invoices/fees.cases.json) | One line for each limit, no mock |
| 5. Decide about the odd ones | `test_odd_...` | Each repair is a change of its own, with its test |

```mermaid
flowchart LR
  T[test_as_it_is.py] --> A[app.py: old] & B[tidy.py: new]
  B --> F[fees.py: rules]
  C[fees.cases.json] --> F
```

**What the tests found in the old code**, still in both versions:

- A bank that answers 201 instead of 200 is asked again every night, and the customer pays again each time.
- Only the first page of the table is billed: from 1 MB on, invoices are forgotten.
- After one bad night, `last_error` names the old error for as long as the Lambda environment lives.
- In `old_orders`, 100 pieces cost less than 99. In `old_export`, one name with an `Ł` stops the export of the whole day.

The full guide is in mockkit: [code without tests](https://github.com/phungmanhcuong/mockkit/blob/88b6c5b9dce9cf5bb41eeef198ade87de9f151f1/docs/legacy.md). What to aim
for when cleaning: [blueprint](../blueprint/README.md).
