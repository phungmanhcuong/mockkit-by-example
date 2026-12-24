"""A script without a single function: everything happens when it is loaded. So the test loads it."""

import runpy
from pathlib import Path

import pytest

SCRIPT = Path(__file__).with_name("app.py")
pytestmark = pytest.mark.mockkit("mocks/orders.json")


@pytest.fixture
def export(monkeypatch):
    """`export("2026-12-23")` is `python app.py 2026-12-23`."""

    def run(*arguments):
        monkeypatch.setattr("sys.argv", [str(SCRIPT), *arguments])
        runpy.run_path(str(SCRIPT), run_name="__main__")

    return run


def test_the_orders_of_one_day_from_all_pages(export, capsys):
    """Not the ones of another day and not the cancelled one. A name with a semicolon gets quotes."""
    import boto3

    export("2026-12-23")
    body = boto3.client("s3").get_object(Bucket="shop-export", Key="2026/12/23/orders.csv")["Body"].read()
    assert body.decode("latin-1") == 'o-1;ann;00004200\r\no-3;"Jürgen; Söhne";00000005\r\n'
    assert capsys.readouterr().out == "2 orders exported\n"


def test_a_day_without_orders(export, mockkit, capsys):
    """Exit code 3: whoever starts the script may rely on it."""
    with pytest.raises(SystemExit) as end:
        export("2020-01-01")
    assert end.value.code == 3
    assert capsys.readouterr().out == "nothing to export for 2020-01-01\n"
    assert mockkit.objects("shop-export") == {}


def test_odd_one_name_stops_the_whole_day(export, mockkit):
    """The file is written in latin-1, which has no Ł. Nothing of that day is exported."""
    with pytest.raises(UnicodeEncodeError):
        export("2026-12-21")
    assert mockkit.objects("shop-export") == {}
