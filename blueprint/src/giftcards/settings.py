"""What differs between two places the code runs in. Read when it is needed, not when a file is loaded: so a
test can set it, and a missing one fails where it is used."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    cards_table: str
    shop_url: str

    @classmethod
    def read(cls) -> "Settings":
        return cls(cards_table=os.environ["CARDS_TABLE"], shop_url=os.environ["SHOP_URL"])
