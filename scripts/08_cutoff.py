"""
Step 7: Find roads (and so the places along them) that get cut off when flood-prone roads close.

The roads are treated as a network. For each closure scenario the most susceptible segments
(cutoff.closure_top_pct, by score percentile) are removed, and every remaining segment is
classed by where it can still drive to:

    connected    can still reach the hub (downtown Jackson)
    out_only     cannot reach the hub, but can leave the county on a state route
    cut_off      can do neither
    closed       removed in this scenario
    no_link      not connected even with every road open (not counted as cut off)

The scenarios are "what if the worst N% of roads are closed", not particular storms. Each is run
with bridge and culvert segments allowed to close, and again with them held open. When bridge
data is in the scores (05_score.py), a third run closes culverts by their own score but closes a
bridge only if the road approaching it is closed.

Input:  data/processed/<county>_road_scores.gpkg   (from 05_score.py)
Output: data/processed/<county>_road_cutoff.gpkg   (layer "segments"; status columns per scenario)
        outputs/analysis/<county>_cutoff.md

Usage:
    python scripts/08_cutoff.py
    python scripts/08_cutoff.py --overwrite
Then rebuild the map to show the result: python scripts/07_map.py --overwrite
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.ops import substring

from floodrisk.config import load_config
from floodrisk.pipeline import rel, run_step

SNAP_FT = 3  # road ends closer than this are the same intersection


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Find roads cut off when flood-prone roads close.")
    p.add_argument("--overwrite", action="store_true", help="Recompute outputs that already exist")
    return p.parse_args()


class Groups:
    """Union-find: tracks which items are joined together."""

    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self, a: int, b: int) -> None:
        self.parent[self.find(a)] = self.find(b)


def build_network(seg: gpd.GeoDataFrame) -> tuple[gpd.GeoDataFrame, np.ndarray]:
    """Split segments where another road ends partway along them, and number the intersections.

    Returns the pieces (with columns u, v = node at each end) and the node coordinates.
    """
    seg = seg.sort_values(["road_id", "part"]).reset_index(drop=True)
    first = seg.groupby("road_id").head(1).index
    last = seg.groupby("road_id").tail(1).index
    road_ends = np.concatenate([shapely.get_point(seg.geometry.values[first], 0),
                                shapely.get_point(seg.geometry.values[last], -1)])

    pt_i, seg_i = seg.sindex.query(road_ends, predicate="dwithin", distance=SNAP_FT)
    cuts: dict[int, list[float]] = {}
    for p, s in zip(pt_i, seg_i):
        line = seg.geometry.values[s]
        d = line.project(road_ends[p])
        if SNAP_FT < d < line.length - SNAP_FT:
            cuts.setdefault(s, []).append(d)

    rows, geoms = [], []
    for i, line in enumerate(seg.geometry.values):
        marks = [0.0]
        for d in sorted(cuts.get(i, [])):
            if d - marks[-1] > SNAP_FT:
                marks.append(d)
        marks.append(line.length)
        for a, b in zip(marks[:-1], marks[1:]):
            rows.append(i)
            geoms.append(substring(line, a, b))
    net = gpd.GeoDataFrame(seg.drop(columns="geometry").iloc[rows].reset_index(drop=True),
                           geometry=geoms, crs=seg.crs)
    net["length_ft"] = net.length

    ends = np.concatenate([shapely.get_point(net.geometry.values, 0),
                           shapely.get_point(net.geometry.values, -1)])
    tree = shapely.STRtree(ends)
    a, b = tree.query(ends, predicate="dwithin", distance=SNAP_FT)
    g = Groups(len(ends))
    for x, y in zip(a, b):
        g.join(x, y)
    _, keep, node = np.unique([g.find(i) for i in range(len(ends))], return_index=True, return_inverse=True)
    net["u"], net["v"] = node[: len(net)], node[len(net):]
    return net, shapely.get_coordinates(ends[keep])


def classify(net: gpd.GeoDataFrame, n_nodes: int, open_: np.ndarray, hub: int,
             exits: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Status of every piece with the given pieces open, and its connected-group id (-1 if closed)."""
    g = Groups(n_nodes)
    for u, v in zip(net["u"].to_numpy()[open_], net["v"].to_numpy()[open_]):
        g.join(u, v)
    root = np.array([g.find(i) for i in range(n_nodes)])
    group = np.where(open_, root[net["u"].to_numpy()], -1)
    status = np.full(len(net), "cut_off", dtype=object)
    status[np.isin(group, root[exits])] = "out_only"
    status[group == root[hub]] = "connected"
    status[~open_] = "closed"
    return status, group


def road_names(df: pd.DataFrame, n: int = 3) -> str:
    """The n longest road names in a set of pieces."""
    lbl, name = df["ROUTE_LBL"].fillna(""), df["RD_NAME"].fillna("")
    label = name.where(name != "", lbl)
    top = df["length_ft"].groupby(label).sum().sort_values(ascending=False)
    more = f" +{len(top) - n} more" if len(top) > n else ""
    return ", ".join(top.index[:n]) + more


def md_table(df: pd.DataFrame) -> str:
    cols = [str(c) for c in df.columns]
    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    lines += ["| " + " | ".join(str(v) for v in row) + " |" for row in df.itertuples(index=False)]
    return "\n".join(lines)


def analyze(cfg, scores: Path, out_gpkg: Path, report: Path) -> None:
    c = cfg.raw.get("cutoff", {})
    pcts = [float(p) for p in c.get("closure_top_pct", [5, 10, 20])]
    min_mi = float(c.get("min_list_mi", 0.5))

    seg = gpd.read_file(scores, layer="segments")
    net, nodes = build_network(seg)
    node_pts = gpd.GeoSeries(shapely.points(nodes), crs=net.crs)

    hub_pt = gpd.GeoSeries(shapely.points([c.get("hub", [-83.383, 37.553])]), crs=4326).to_crs(net.crs)[0]
    hub = int(node_pts.distance(hub_pt).idxmin())
    county = gpd.read_file(cfg.boundary).to_crs(cfg.crs).union_all()
    at_edge = np.flatnonzero(shapely.dwithin(node_pts.values, county.boundary, 30))
    state = net["ROUTE_TYPE"].isin(c.get("exit_route_types", ["KY"]))
    exits = np.intersect1d(at_edge, np.concatenate([net.loc[state, "u"], net.loc[state, "v"]]))

    base, _ = classify(net, len(nodes), np.ones(len(net), bool), hub, exits)
    no_link = base == "cut_off"
    mi = net["length_ft"] / 5280
    print(f"       network: {len(net):,} pieces, {len(nodes):,} nodes, {len(exits)} state-route exits; "
          f"{mi[no_link].sum():,.1f} mi not connected even with all roads open")

    # Every scenario is run twice. Bridges and culverts often score high partly because the
    # elevation data has no bridge decks, and they decide much of the result.
    crossing = net["is_crossing"].astype(bool).to_numpy()
    has_bridges = "is_bridge" in net and bool(net["is_bridge"].any())
    bridge = net["is_bridge"].astype(bool).to_numpy() if has_bridges else np.zeros(len(net), bool)
    modes = ["close", "open"] + (["approach"] if has_bridges else [])
    suffixes = {"close": "", "open": "_crossings_open", "approach": "_bridges_by_approach"}
    labels = {"close": "can close", "open": "stay open",
              "approach": "bridges follow approaches, culverts by score"}
    map_pct = float(c.get("map_top_pct", 5))
    map_mode = "close" if bool(c.get("map_crossings_close", False)) else "open"
    summary, detail = [], []
    for pct in pcts:
        for mode in modes:
            open_ = (net["score_pctile"] <= 100 - pct).to_numpy()
            if mode == "open":
                open_ = open_ | crossing
            elif mode == "approach":
                approach_open = (net["approach_pctile"].fillna(net["score_pctile"]) <= 100 - pct).to_numpy()
                open_ = np.where(bridge, approach_open, open_)
            status, group = classify(net, len(nodes), open_, hub, exits)
            status[no_link & open_] = "no_link"
            net[f"status_top{pct:g}{suffixes[mode]}"] = status
            total = lambda s: round(mi[status == s].sum(), 1)
            summary.append({"Closed (highest scores)": f"top {pct:g}%",
                            "Bridges and culverts": labels[mode],
                            "Closed mi": total("closed"), "Still reach Jackson (mi)": total("connected"),
                            "Can only leave county (mi)": total("out_only"), "Cut off (mi)": total("cut_off")})

            if pct != map_pct or mode != map_mode:
                continue
            closed = net[~open_]
            rows = []
            for gid in np.unique(group[status == "cut_off"]):
                part = net[(group == gid) & (status == "cut_off")]
                miles = part["length_ft"].sum() / 5280
                if miles < min_mi:
                    continue
                ends = set(part["u"]) | set(part["v"])
                touching = closed[closed["u"].isin(ends) | closed["v"].isin(ends)]
                rows.append({"Cut-off roads": road_names(part), "Miles": round(miles, 1),
                             "Closed next to it": road_names(touching, 2)})
            rows.sort(key=lambda r: -r["Miles"])
            how = labels[mode]
            detail += [f"## Cut-off areas: top {pct:g}% closed, bridges and culverts {how}", "",
                       f"{len(rows)} areas with at least {min_mi:g} mi of road; largest 15:", "",
                       md_table(pd.DataFrame(rows[:15])) if rows else "None.", ""]

    net.to_file(out_gpkg, driver="GPKG", layer="segments")
    lines = [f"# {cfg.county} County: roads cut off when flood-prone roads close", "",
             "Generated by `scripts/08_cutoff.py`. Each scenario closes the highest-scoring road "
             "segments and checks which remaining roads can still reach downtown Jackson, or leave "
             "the county on a state route.", "",
             md_table(pd.DataFrame(summary)), "",
             f"{mi[no_link].sum():.1f} mi have no link even with all roads open and are left out "
             "of the cut-off miles.", "",
             *detail,
             "## Limitations", "",
             "- These are what-if closures by score rank, not a forecast of any storm.",
             "- A high score does not mean a road will close. Bridges can score high because the "
             "elevation data has no bridge decks, and one wrong closure can isolate a whole valley.",
             "- Bridge locations come from the files in `bridges.sources`. Bridge files may miss short "
             "spans and small culverts, which are then scored as ordinary crossings. 'Bridges follow "
             "approaches' assumes a bridge survives unless the road on either side of it closes; "
             "it ignores scour and washout of the bridge itself.",
             "- Miles of road, not people or homes: no population or address data is used yet.",
             "- Only roads inside the county are used. A route that leaves the county and comes back "
             "in is not followed, and the roads beyond the county line may also be flooded.",
             "- Roads that cross without sharing an endpoint are treated as not connected (overpasses).", ""]
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    args = parse_args()
    cfg = load_config()
    slug = cfg.county_slug
    scores = cfg.processed_dir / f"{slug}_road_scores.gpkg"
    if not scores.exists():
        sys.exit(f"ERROR: {rel(scores)} not found. Run scripts/05_score.py first.")
    out_gpkg = cfg.processed_dir / f"{slug}_road_cutoff.gpkg"
    report = cfg.outputs_dir / "analysis" / f"{slug}_cutoff.md"

    run_step("Cut-off analysis", report, args.overwrite, lambda: analyze(cfg, scores, out_gpkg, report))
    print(f"\n{report.read_text(encoding='utf-8')}")


if __name__ == "__main__":
    main()
