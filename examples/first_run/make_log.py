#!/usr/bin/env python3
"""Write access.log: 100,000 made-up requests to a small web shop, the same on every machine."""
import random
from datetime import datetime, timedelta

PAGES = ["/", "/login", "/logout", "/cart", "/checkout", "/search", "/account", "/orders", "/help", "/about"]
PAGES += [f"/product/{n}" for n in range(1, 31)]


def main():
    rng = random.Random(7)
    now = datetime(2026, 3, 1)
    with open("access.log", "w") as out:
        for _ in range(100_000):
            now += timedelta(seconds=rng.randint(0, 4))
            page = rng.choice(PAGES[:10]) if rng.random() < 0.6 else rng.choice(PAGES[10:])
            visitor = f"10.{rng.randint(0, 3)}.{rng.randint(0, 9)}.{rng.randint(0, 249)}"
            status = rng.choices([200, 302, 404, 500], [92, 4, 3, 1])[0]
            millis = round(rng.lognormvariate(4, 0.6), 1)
            out.write(f'{visitor} [{now:%d/%b/%Y:%H:%M:%S}] "GET {page}" {status} {millis}\n')


if __name__ == "__main__":
    main()
