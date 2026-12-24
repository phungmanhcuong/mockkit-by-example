"""A class that connects to everything when it is made, and one object of it for the whole program.

Two ways to test it without a change:
1. `place_order`, as the program calls it. The database, the rates and the mail server are answered.
2. One method alone, on an object that was never made (`object.__new__`): no constructor, so no connection.
"""

import pytest

from old_orders.app import OrderManager, place_order

outside = pytest.mark.mockkit(
    "mocks/shop.json", hosts=["mysql://db.shop.internal", "http://rates.shop.internal"]
)


@pytest.fixture(autouse=True)
def nobody_made_one_yet(monkeypatch):
    monkeypatch.setattr(OrderManager, "_instance", None)


@pytest.fixture
def mails(monkeypatch):
    """mockkit speaks no SMTP, so this one is replaced in Python."""
    sent = []

    class Mail:
        def __init__(self, host):
            self.host = host

        def sendmail(self, sender, to, text):
            sent.append((self.host, to, text))

        def quit(self):
            pass

    monkeypatch.setattr("smtplib.SMTP", Mail)
    return sent


@pytest.fixture
def product(mockkit):
    def is_there(sku, cents, stock):
        columns = [{"name": "cents", "type": "INT"}, {"name": "stock", "type": "INT"}]
        ask = f"SELECT cents, stock FROM products WHERE sku = '{sku}'"
        mockkit.load_doc({"mysql": [{"sql": ask, "columns": columns, "rows": [[cents, stock]]}]})

    return is_there


@pytest.fixture
def takes(mockkit):
    """The database takes these writes, and only these."""
    return lambda *statements: mockkit.load_doc(
        {"mysql": [{"sql": s, "affected_rows": 1} for s in statements]}
    )


@outside
def test_an_order_from_outside(product, takes, mockkit, mails):
    product("kettle", 4200, 5)
    less = "UPDATE products SET stock = stock - 2 WHERE sku = 'kettle'"
    into = "INSERT INTO orders (customer, sku, qty, price, currency)"
    order = f"{into} VALUES ('ann', 'kettle', 2, 9240, 'USD')"
    takes(less, order)
    assert place_order("ann", "kettle", 2, "USD") == 9240
    assert [getattr(s, "sql", s) for s in mockkit.mysql.committed] == [less, order]
    assert mails == []


@outside
def test_too_few_left(product, mails, mockkit):
    product("kettle", 4200, 1)
    assert place_order("ann", "kettle", 2) == "short"
    assert mails == [("mail.shop.internal", "buying@shop.example", "kettle is short: 1 left, 2 wanted")]
    assert mockkit.mysql.committed == []


@outside
def test_a_product_nobody_knows(mockkit, mails):
    ask = "SELECT cents, stock FROM products WHERE sku = 'cup'"
    mockkit.load_doc({"mysql": [{"sql": ask, "columns": ["cents", "stock"], "rows": []}]})
    assert place_order("ann", "cup", 1) == "unknown"
    assert mockkit.mysql.committed == mails == []


@outside
def test_the_second_order_uses_the_same_object(product, mails, mockkit):
    product("kettle", 4200, 0)
    place_order("ann", "kettle", 1)
    place_order("bob", "kettle", 1)
    assert mockkit.verify("GET /latest")  # the rates were asked for once: they can be days old


@pytest.fixture
def alone():
    """An order manager without a constructor: only what `place` uses. Its `q` writes down it is asked."""
    manager = object.__new__(OrderManager)
    manager.rates = {"USD": 1.1}
    manager.asked = []
    manager.db = type("Db", (), {"commit": lambda self: manager.asked.append("COMMIT")})()

    def q(sql, *args):
        manager.asked.append(args)
        return ((100, 1000),) if sql.startswith("SELECT") else ()

    manager.q = q
    return manager


@pytest.mark.parametrize("qty, price", [(1, 100), (9, 900), (10, 950), (99, 9405), (100, 8550)])
def test_each_limit_of_the_discount(alone, qty, price):
    """100 pieces get both discounts, 5 % and then 10 % of the rest, so they cost less than 99."""
    assert alone.place("ann", "kettle", qty) == price
    assert alone.asked[-1] == "COMMIT"


def test_a_currency_nobody_knows(alone):
    """It fails before the first write: the stock stays as it is."""
    with pytest.raises(KeyError, match="GBP"):
        alone.place("ann", "kettle", 1, "GBP")
    assert alone.asked == [("kettle",)]
