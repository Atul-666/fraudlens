"""Generate small fake Amazon-Reviews-2023-style JSONL files for local testing.

Same field names as the real raw files. Some reviewers are deliberately suspicious ("planted"), and the ids
are saved to planted_anomalies.json so we can check the pipeline ranks them high. This is only a sanity
check of the pipeline, NOT an accuracy number for the real data.
"""
import argparse
import json
import random
from pathlib import Path

TS_2018 = 1514764800000
TS_2020 = 1577836800000
TS_2023 = 1688169600000
DAY = 86_400_000

WORDS = ("great good bad cheap broke works fast slow battery sound screen cable charger quality price "
         "recommend return refund love hate perfect okay poor sturdy light heavy bright dim easy hard "
         "install setup fit size color happy sad value gift quick delay arrived packaging").split()


def uid(i, prefix="AG"):
    return f"{prefix}{i:06d}XYZ".ljust(28, "Q")


def sentence(rng, n=None):
    n = n or rng.randint(6, 40)
    return " ".join(rng.choice(WORDS) for _ in range(n)).capitalize() + "."


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/raw")
    ap.add_argument("--users", type=int, default=6000)
    ap.add_argument("--products", type=int, default=800)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    rng = random.Random(a.seed)
    out = Path(a.out)
    (out / "reviews").mkdir(parents=True, exist_ok=True)
    (out / "metadata").mkdir(parents=True, exist_ok=True)

    stores = [f"Store {i}" for i in range(60)]
    products = []
    for p in range(a.products):
        products.append({
            "parent_asin": f"B0{p:07d}",
            "store": rng.choice(stores) if rng.random() > 0.05 else None,
            "main_category": rng.choice(["Electronics", "Computers", "Cell Phones", "Audio"]),
            "title": f"Product {p}",
            "average_rating": round(min(5, max(1, rng.gauss(4.1, 0.5))), 1),
            "rating_number": rng.randint(5, 5000),
            "price": rng.choice([round(rng.uniform(5, 500), 2), str(round(rng.uniform(5, 500), 2)), None, "None"]),
            "features": ["a", "b"], "description": ["x"], "images": [], "videos": [],
            "categories": [], "details": {}, "bought_together": None,
        })

    reviews = []

    def add(user, prod, ts, rating, verified, text, helpful=0):
        reviews.append({
            "rating": float(rating), "title": sentence(rng, 3), "text": text,
            "images": [], "asin": prod["parent_asin"], "parent_asin": prod["parent_asin"],
            "user_id": user, "timestamp": ts, "helpful_vote": helpful, "verified_purchase": verified,
        })

    # --- normal reviewers: mostly 1-4 reviews, some heavier but honest ---
    for i in range(a.users):
        n = 1 + int(rng.expovariate(0.55))
        if rng.random() < 0.03:
            n += rng.randint(8, 25)  # honest power users
        start = rng.randint(TS_2018, TS_2023 - 200 * DAY)
        for _ in range(n):
            prod = rng.choice(products)
            ts = start + rng.randint(0, 500) * DAY + rng.randint(0, DAY - 1)
            rating = min(5, max(1, round(rng.gauss(prod["average_rating"], 1.0))))
            add(uid(i), prod, ts, rating, rng.random() < 0.82, sentence(rng), rng.choice([0, 0, 0, 1, 2, 5]))

    planted = {"burst_spammer": [], "duplicate_text": [], "high_volume": [], "honest_superfan": []}
    base = a.users

    # burst spammers: 25-45 five-star unverified reviews on a single day, templated text, few stores
    for k in range(12):
        u = uid(base + k, "AB")
        day = rng.randint(TS_2020, TS_2023)
        picks = rng.sample(products, 4)
        for j in range(rng.randint(25, 45)):
            add(u, rng.choice(picks), day + rng.randint(0, 3600_000 * 5), 5, False,
                "Amazing product, five stars, highly recommend to everyone!")
        planted["burst_spammer"].append(u)
    base += 12

    # duplicate-text accounts: same review pasted over many products over months, mixed verification
    for k in range(10):
        u = uid(base + k, "AD")
        text = sentence(rng, 20)
        start = rng.randint(TS_2020, TS_2023 - 300 * DAY)
        for j in range(rng.randint(12, 20)):
            add(u, rng.choice(products), start + j * rng.randint(2, 15) * DAY, rng.choice([4, 5]),
                rng.random() < 0.3, text)
        planted["duplicate_text"].append(u)
    base += 10

    # high-volume accounts: 3+ reviews a day for a couple of weeks, unverified
    for k in range(10):
        u = uid(base + k, "AH")
        start = rng.randint(TS_2020, TS_2023 - 60 * DAY)
        for d in range(14):
            for _ in range(rng.randint(3, 6)):
                add(u, rng.choice(products), start + d * DAY + rng.randint(0, DAY - 1), rng.choice([1, 5]),
                    False, sentence(rng))
        planted["high_volume"].append(u)
    base += 10

    # decoys: honest super-fans (many verified, varied reviews over years). Should NOT rank at the very top.
    for k in range(10):
        u = uid(base + k, "AF")
        start = rng.randint(TS_2020, TS_2020 + 100 * DAY)
        for j in range(rng.randint(40, 70)):
            prod = rng.choice(products)
            add(u, prod, start + j * rng.randint(5, 20) * DAY, min(5, max(1, round(rng.gauss(prod["average_rating"], 0.9)))),
                True, sentence(rng), rng.choice([0, 1, 3, 8]))
        planted["honest_superfan"].append(u)

    # messiness the pipeline must clean: exact duplicates, missing keys
    dupes = [dict(r) for r in rng.sample(reviews, 200)]
    bad = [dict(r, user_id=None) for r in rng.sample(reviews, 40)] + [dict(r, parent_asin=None) for r in rng.sample(reviews, 40)]
    reviews = reviews + dupes + bad
    rng.shuffle(reviews)

    n_files = 3
    for f in range(n_files):
        with open(out / "reviews" / f"part-{f}.jsonl", "w") as fh:
            for r in reviews[f::n_files]:
                fh.write(json.dumps(r) + "\n")
    with open(out / "metadata" / "meta_part.jsonl", "w") as fh:
        for p in products + products[:20]:  # duplicated product rows on purpose
            fh.write(json.dumps(p) + "\n")
    Path(out / "planted_anomalies.json").write_text(json.dumps(planted, indent=2))
    print(f"wrote {len(reviews)} review rows, {len(products)} products -> {out}")


if __name__ == "__main__":
    main()
