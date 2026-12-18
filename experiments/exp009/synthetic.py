"""Generate tiny, deliberately compressed, synthetic timelines. Never read media."""


def build():
    t = dict(scope="synthetic-v1", manifest=[], scenes=[], games=[], rallies=[], groups=[], hits=[])
    p = dict(scenes=[], rallies=[], groups=[], hits=[])
    reviews = []
    classes = ["singles", "doubles", "training"]
    for i in range(20):
        src = f"s{i:02}"
        t["manifest"].append(dict(id=src, venue="v1", event="e"+src, origin="o"+src,
                                  split="validation", duration=16100))
        for j, label in enumerate(classes):
            start = j * 5000
            t["scenes"].append(dict(src=src, start=start, end=start+5000, label=label))
            p["scenes"].extend([
                dict(src=src, start=start, end=start+3600, label=label),
                dict(src=src, start=start+3600, end=start+4000, label=classes[(j+1) % 3]),
                dict(src=src, start=start+4000, end=start+4500, label="pending"),
            ])
        t["scenes"].extend([
            dict(src=src, start=15000, end=16000, label="rest"),
            dict(src=src, start=16000, end=16100, label="dispute"),
        ])
        if i < 10:
            game = f"g{i:02}"
            offset = 0 if i < 5 else 5000
            t["games"].append(dict(id=game, src=src, start=offset, end=offset+5000,
                                   target=15, final=[15, 5], complete=True))
            winners = list("A"*14 + "B"*5 + "A")
            reviews.append(dict(game=game, points=[], winners=winners, swaps=0, elapsed_ms=7000))
            for n, side in enumerate(winners[:-1] + ["let", winners[-1]]):
                start = offset + n * 200
                row = dict(id=f"r{i:02}_{n:02}", src=src, start=start, end=start+200,
                           game=game, winner=side)
                t["rallies"].append(row)
                if side != "let":
                    reviews[-1]["points"].append(row["id"])
                if n < 18 or (side == "let" and i < 2):
                    p["rallies"].append(dict(row, id="p"+row["id"],
                                             winner="A" if side == "let" else side if n < 14 else None))
        player = "x"+src
        group = "u"+src
        t["groups"].append(dict(id=group, player=player, src=src, start=10000, end=15000,
                                attempts=["ok"]*5 + ["fail", "miss", "bad_feed", "wait", "occluded"]))
        if i < 19:
            p["groups"].append(dict(id="p"+group, group=group, player=player, src=src,
                                    count=8 if i < 18 else 9))
        for n in range(6):
            row = dict(id=f"h{i:02}_{n}", player=player, src=src, at=10200+700*n,
                       kind="drive" if n % 2 else "drop")
            t["hits"].append(dict(row, visible=n < 5))
            if n < 5 and i < 19:
                p["hits"].append(dict(row, id="p"+row["id"], at=row["at"]+(100 if i < 18 else 101)))
    t["manifest"].append(dict(id="dev", venue="v0", event="dev", origin="dev",
                              split="tune", duration=16100))
    return t, p, reviews
