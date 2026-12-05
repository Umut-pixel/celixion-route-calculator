"""Build sea_route/data/land.geojson.

Usage: python scripts/build_land.py <ne_10m_land.geojson>

The input is the Natural Earth land layer at 1:10m (public domain), as GeoJSON:
https://github.com/nvkelso/natural-earth-vector/blob/master/geojson/ne_10m_land.geojson

The service works without the output file. The straight stretches between a point and the sea network are then
not checked against land and are reported as a lower bound. LAND_TOLERANCE_NM in sea_route/routing.py goes with
the simplification here: a coarser coastline needs a larger tolerance.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from shapely.geometry import mapping, shape
from shapely.ops import unary_union

OUTPUT = Path(__file__).resolve().parent.parent / "sea_route" / "data" / "land.geojson"
SIMPLIFY_DEGREES = 0.01  # about half a nautical mile


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    source = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    land = unary_union([shape(feature["geometry"]) for feature in source["features"]])
    # Islets that vanish at this scale are dropped: a stretch is a straight line, not a pilotage plan.
    parts = [part.simplify(SIMPLIFY_DEGREES) for part in getattr(land, "geoms", [land])]
    features = [
        {"type": "Feature", "properties": {"source": "Natural Earth 1:10m land, public domain"}, "geometry": mapping(part)}
        for part in parts
        if not part.is_empty
    ]
    OUTPUT.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":")), encoding="utf-8"
    )
    print(f"{len(features)} land areas written to {OUTPUT}")


if __name__ == "__main__":
    main()
