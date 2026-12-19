"""Compare new fixed synthetic inputs with full sequential previews, without user media."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.exp022 import series


EXPECTED = {
    "closed": {
        "bytes": 1838213,
        "plan_sha256": "3041bccc0cfc212017e0a349dacb1d49fa7fa93290c2890f4bad3199a78bb63b",
        "probe_sha256": "1e866df0347fc63f84005a85b2200b19ac4b13322ba0782bbbbe4d0a7d701521",
        "sha256": "867c81651f3198620e24df7449a4dc4ae532defb4f1f63149093270082de7c16"
    },
    "open": {
        "bytes": 985575,
        "plan_sha256": "068ea5a31cf4e4fad226ce7e385682f79a1cf9ca7c6a910a49e9858dea13a47e",
        "probe_sha256": "86d6396256c3ad5060e0a852f4fc7690debcdebd3e2ccf92c4f8c75cdc89e0b6",
        "sha256": "572e672c084e218660e7adc418c12735c50363f8ae3269ca361398a9a10c44e5"
    },
    "offset": {
        "bytes": 1131651,
        "plan_sha256": "ea7b81c581a5f4896a62ba181834e362dcabe063e7600f08bdc76650aece8b4d",
        "probe_sha256": "a5f63f9b764d7f65e631182f30513b554703e251f2434533d4d1bf05edc23c2c",
        "sha256": "a31df8f2defd98b5157da3c7ad3fe33f1a8590b10b99bad0e0bb06d86e33546e"
    },
    "variable": {
        "bytes": 1506802,
        "plan_sha256": "05258d59cf73dd982947296252efb7f3cac3899b59070750f00ffab2b5a7d942",
        "probe_sha256": "23d5b43cd6b2a6c91db8cec02eb5385a655f9344fd259ee675dfdb334b62fbc3",
        "sha256": "0a6715c7969f9a0dd70ee85ce7fe26fcfd805caafaa7904a8d42a3787b7603d8"
    }
}


if __name__ == "__main__":
    series.require(len(sys.argv) == 1, "no arguments")
    series.measure(EXPECTED)
