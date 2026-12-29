# One function, five styles of tests

[`reserve.py`](reserve.py) is a small Lambda function: it takes goods from the shelf in DynamoDB and tells the packing team
over SQS. Its tests are written in five styles, so you can compare them and pick one.

```mermaid
flowchart TB
  Q{What does the test need?} -->|one short answer of AWS| A["1: mockkit.stub"]
  Q -->|a long answer, or one that tests share| B["2: JSON file"]
  Q -->|many variants, or long lists| C["3: Jsonnet file"]
  Q -->|people who do not read code read it| D["4: Given, When, Then"]
  Q -->|only input and output count| E["5: cases without Python"]
```

| Style | Where the answers of AWS stand | Look at |
|---|---|---|
| **1. Stub** | In the test, one line for each | [`test_1_stub.py`](test_1_stub.py) |
| **2. JSON file** | In a file. `--mockkit-fill` writes it for you | [`test_2_json_file.py`](test_2_json_file.py), [`mocks/reserved.json`](mocks/reserved.json) |
| **3. Jsonnet file** | In one file with parameters: ten tests share it | [`test_3_jsonnet.py`](test_3_jsonnet.py), [`mocks/reserve.jsonnet`](mocks/reserve.jsonnet) |
| **4. Given, When, Then** | In a table and a queue that work | [`test_4_given_when_then.py`](test_4_given_when_then.py) |
| **5. Cases** | In mock files, the rest is a list of cases | [`reserve.cases.jsonnet`](reserve.cases.jsonnet) |

The styles mix: a story can use a stub, and a JSON or Jsonnet file can hold tables.

## The same test in styles 1 to 4

```python
# 1. stub
def test_goods_are_reserved(buy, mockkit):
    mockkit.stub("dynamodb.UpdateItem", {"Key": {"sku": "kettle"}, "ExpressionAttributeValues": {":by": -2}})
    message = {"$json": {"sku": "kettle", "qty": 2}}
    mockkit.stub("sqs.SendMessage", {"QueueUrl": QUEUE, "MessageBody": message}, {"MessageId": "m-1"})
    assert buy("kettle", 2).status == 202


# 2. JSON file
@pytest.mark.mockkit("mocks/reserved.json")
def test_goods_are_reserved(buy):
    assert buy("kettle", 2).status == 202


# 3. Jsonnet file: `values` says what is different from the usual
@pytest.mark.mockkit("mocks/reserve.jsonnet", values={"sku": "mug", "qty": 1})
def test_any_goods(buy):
    assert buy("mug", 1).status == 202


# 4. Given, When, Then
def test_a_customer_reserves_kettles(story, in_stock, buy, mockkit):
    in_stock(kettle=12, mug=3)
    answer = story.when("a customer reserves 2 kettles", buy, "kettle", 2)
    with story.then("10 kettles and 3 mugs are left"):
        assert left(mockkit) == {"kettle": 10, "mug": 3}
```

`buy(...)` calls the Lambda function; it is in [`conftest.py`](conftest.py).

## Which mistakes does a test notice?

We put six mistakes into `reserve.py`, one at a time, and ran the tests of each style:

| Mistake | 1 Stub | 2 JSON | 3 Jsonnet | 4 Story | 5 Cases |
|---|---|---|---|---|---|
| The message says 1 instead of 2 | ✅ | ✅ | ✅ | ✅ | ✅ |
| The wrong article is taken | ✅ | ✅ | ✅ | ✅ | ✅ |
| 500 instead of 409 | ✅ | ✅ | ✅ | ✅ | ✅ |
| The queue is down, and the goods do not go back | ✅ | no test for it | ✅ | ✅ | no test for it |
| `qty > 2` instead of `qty >= 2`: the last piece is never sold | ❌ | ❌ | ✅ table | ✅ table | ❌ |
| No condition at all: more is sold than there is | ❌ | ❌ | ✅ table | ✅ table | ❌ |

**The last two lines matter most.** An answer that is written down comes whatever the condition says. Only a table that
works evaluates it. So when the function writes with a condition, have at least one test with a table: `resources` in a
JSON or Jsonnet file ([`mocks/hundred.jsonnet`](mocks/hundred.jsonnet)), or `mockkit.table(...)` in the test.

## Words for everybody

```bash
uv run pytest styles recipes/checkout --mockkit-stories=stories.md
```

writes a page from the tests of style 4:

> **✅ Goods that nobody will pack go back on the shelf.**
> - **Given** 12 kettles are in stock
> - **Given** the packing team cannot be reached
> - **When** a customer reserves 2 kettles
> - **Then** the customer is asked to try again
> - **Then** all 12 kettles are still there

`in_stock(kettle=12)` says the sentence and fills the table, so the words cannot differ from the data. A larger example:
[`recipes/checkout/test_story.py`](../recipes/checkout/test_story.py).
