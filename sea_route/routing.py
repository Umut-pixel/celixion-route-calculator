"""Sea routes between waypoints, on top of searoute-py."""
from __future__ import annotations

import warnings
from dataclasses import dataclass
from functools import lru_cache

import searoute as sr
from searoute.searoute import setup_M

from .geo import foot_on_arc, great_circle_nm
from .zones import eca_distance_nm, land_distance_nm, piracy_distance_nm

# Passages a caller may close. Kept explicit so a typo fails instead of being ignored.
AVOIDABLE_PASSAGES = frozenset(
    {
        "babalmandab",
        "bering",
        "bosporus",
        "chili",
        "gibraltar",
        "malacca",
        "ormuz",
        "panama",
        "south_africa",
        "suez",
        "sunda",
    }
)

# searoute closes the Northwest Passage only by default: passing any list drops that default, and a
# closed Suez then sends Istanbul -> Shanghai through the Arctic. It stays closed on every request.
ALWAYS_CLOSED = ("northwest",)

# Further than this from the sea network, a waypoint may be inland or mistyped. Many real ports are this far out:
# the network is coarse, so the warning asks for a check and does not say the point is wrong.
SNAP_WARNING_NM = 50.0

# The network distance leaves out the two straight stretches between the real points and the network. Together
# they are worth saying out loud above this. The Fleet Desk used the same number before the service counted them.
OFF_NETWORK_NOTE_NM = 25.0

# Ports sit on the coast and the land data is simplified, so this much of a stretch over land is not a crossing.
LAND_TOLERANCE_NM = 3.0

# searoute labels these edges with a passage although they only lead up to it. Ports that snap to them would count
# as being in the strait: Istanbul could not sail south with the Bosporus closed. Only the strait keeps its label.
APPROACH_EDGES = (
    ((28.977708, 40.971568), (28.995, 41.027893)),  # bosporus, Marmara end
    ((34.5, 27), (33.75, 27.9)),  # suez, Gulf of Suez
    ((33.75, 27.9), (32.6, 29.7)),
    ((-80, 7), (-79.5, 8.6)),  # panama, Pacific side
    ((-79.5, 8.6), (-79.494118, 8.796576)),
    ((-79.494118, 8.796576), (-79.585922, 8.992656)),
    ((-80, 9.75), (-79.900612, 9.208176)),  # panama, Caribbean side
    ((106.8, -5.2), (106.5793, -5.3345)),  # sunda, both ends
    ((104, -7), (105.4331, -6.230303)),
    ((56.4, 26.4), (56.547226, 26.511054)),  # ormuz, Gulf end
)


class RouteError(ValueError):
    """The request cannot produce a route."""


@dataclass(frozen=True)
class Point:
    lon: float
    lat: float


@dataclass(frozen=True)
class OffNetwork:
    """The straight stretches between the two real points and the sea network."""

    origin_nm: float
    destination_nm: float
    # Ends whose nearest node lay behind them, so the route joins the network further along instead: 0, 1 or 2.
    passed_nodes: int
    # The whole leg is one straight line, because both ends sit on one network point.
    straight_line: bool
    land_checked: bool
    # None where there is no land data to check against.
    crosses_land: bool | None
    # A straight stretch that was not checked against land, or that crosses it, makes the distance a lower bound.
    lower_bound: bool
    significant: bool


@dataclass(frozen=True)
class RouteLeg:
    """distance_nm, eca_nm, piracy_nm, coordinates and warnings follow the basis the caller asked for: the sea
    network alone, as before, or with the straight stretches counted. The last four fields are always there."""

    distance_nm: float
    eca_nm: float
    piracy_nm: float
    passages: tuple[str, ...]
    coordinates: tuple[tuple[float, float], ...]
    warnings: tuple[str, ...]
    # The distance before the correction: along the network, or the straight line where both ends share one node.
    network_nm: float
    # The network part that is sailed plus the two straight stretches.
    corrected_nm: float
    off_network_nm: float
    off_network: OffNetwork


@lru_cache(maxsize=1)
def prepare_network() -> None:
    """Clear the approach labels once. Each searoute call copies this graph shallowly, so the change carries over."""
    network = setup_M()
    for one, other in APPROACH_EDGES:
        # searoute stores each direction as its own edge.
        network.get_edge_data(one, other).pop("passage", None)
        network.get_edge_data(other, one).pop("passage", None)


def _in_frame(point: tuple[float, float], neighbour: tuple[float, float]) -> tuple[float, float]:
    """The point on the same turn of the world as its neighbour, since the line unrolls past +/-180."""
    return (point[0] + 360 * round((neighbour[0] - point[0]) / 360), point[1])


def closed_passages(avoid: list[str] | tuple[str, ...]) -> list[str]:
    unknown = sorted(set(avoid) - AVOIDABLE_PASSAGES)
    if unknown:
        raise RouteError(f"Unknown passage: {', '.join(map(ascii, unknown))}")
    return sorted(set(avoid) | set(ALWAYS_CLOSED))


def _over_land(a: tuple[float, float], b: tuple[float, float]) -> bool | None:
    """Whether the straight stretch runs over land. None where there is no land data."""
    land_nm = land_distance_nm([a, b])
    return None if land_nm is None else land_nm > LAND_TOLERANCE_NM


def _join(point: tuple[float, float], nodes: list[tuple[float, float]]) -> tuple[tuple[float, float], float]:
    """Where a point joins its route, and how many miles of the first hop that leaves out.

    searoute starts at the node nearest to the point, and that node can lie behind it: sailing there first adds
    miles that are never sailed. The route then joins at the nearest place on the first hop instead. That
    straight stretch is never longer than the one to the node, so it is no more likely to cross land. A point
    level with the node or behind it joins at the node, as before.
    """
    node = nodes[0]
    ahead = foot_on_arc(point, node, nodes[1]) if len(nodes) > 1 else None
    if ahead is None or round(ahead[1], 1) == 0:
        return node, 0.0
    # With land data, the shorter stretch must not be the one that runs over land.
    if _over_land(point, ahead[0]) and not _over_land(point, node):
        return node, 0.0
    return ahead


def route_leg(
    origin: Point,
    destination: Point,
    avoid: list[str] | tuple[str, ...] = (),
    include_off_network: bool = False,
) -> RouteLeg:
    """One leg. searoute measures along the sea network, from the node nearest to each point.

    Without include_off_network the leg is what it always was: that network distance, and a line that also reaches
    the two points. With it, the distance, the zone miles and the line count the straight stretches between the
    points and the network, and do not sail back to a node the point has already passed. Either way the leg
    carries both distances and the size of the stretches.
    """
    prepare_network()
    start, end = (origin.lon, origin.lat), (destination.lon, destination.lat)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)  # a blocked route is reported below
        feature = sr.searoute(
            list(start),
            list(end),
            units="naut",
            restrictions=closed_passages(avoid),
            return_passages=True,
        )

    # A blocked route has no points at all. One point means both ends sit on the same network node.
    line = [tuple(point) for point in feature.geometry["coordinates"]]
    if not line:
        raise RouteError("No sea route between these points with the selected passages closed")

    notes = []
    for label, point, snapped in (("Origin", start, line[0]), ("Destination", end, line[-1])):
        gap = great_circle_nm(point, snapped)
        if gap > SNAP_WARNING_NM:
            notes.append(f"{label} is {gap:.0f} nm from the sea network. Check the location")

    # Two nearby ports can snap to one node, which measures zero miles along the network.
    apart_nm = great_circle_nm(start, end)
    shared_node = len(line) == 1 and apart_nm > 0
    if shared_node:
        notes.append("Both ends share one sea network point. The distance is a straight line, not a sea route")
    network_nm = round(apart_nm if shared_node else feature.properties["length"], 1)

    if apart_nm == 0:
        joined, stretches, sailed_nm, passed = line, [], 0.0, 0
        origin_nm = destination_nm = 0.0
    elif shared_node:
        # Neither end is on the network, so the straight line is split evenly between the two.
        joined, stretches, sailed_nm, passed = [], [(start, end)], 0.0, 0
        origin_nm = destination_nm = apart_nm / 2
    else:
        (first, left_out_first), (last, left_out_last) = _join(start, line), _join(end, line[::-1])
        joined = [first, *line[1:-1], last]
        stretches = [(start, first), (last, end)]
        sailed_nm = max(0.0, feature.properties["length"] - left_out_first - left_out_last)
        passed = (left_out_first > 0) + (left_out_last > 0)
        origin_nm, destination_nm = great_circle_nm(start, first), great_circle_nm(last, end)

    off_network_nm = origin_nm + destination_nm
    corrected_nm = round(sailed_nm + off_network_nm, 1)
    over_land = [_over_land(a, b) for a, b in stretches]
    land_checked = bool(over_land) and None not in over_land
    crosses_land = any(over_land) if land_checked else None
    lower_bound = off_network_nm > 0 and (not land_checked or bool(crosses_land))
    off_network = OffNetwork(
        origin_nm=round(origin_nm, 1),
        destination_nm=round(destination_nm, 1),
        passed_nodes=passed,
        straight_line=shared_node,
        land_checked=land_checked,
        crosses_land=crosses_land,
        lower_bound=lower_bound,
        significant=off_network_nm > OFF_NETWORK_NOTE_NM,
    )

    if include_off_network:
        distance_nm = corrected_nm
        if joined:
            drawn = (_in_frame(start, joined[0]), *joined, _in_frame(end, joined[-1]))
        else:
            drawn = (_in_frame(start, line[0]), _in_frame(end, line[0]))
        measured = list(drawn)
        if lower_bound and off_network.significant:
            reason = "crosses land" if crosses_land else "is not checked against land"
            notes.append(
                f"{off_network_nm:.0f} nm of this leg is a straight line off the sea network that {reason}. "
                "That part is a lower bound"
            )
    else:
        distance_nm = network_nm
        drawn = (_in_frame(start, line[0]), *line, _in_frame(end, line[-1]))
        measured = [start, end] if shared_node else line

    return RouteLeg(
        distance_nm=distance_nm,
        eca_nm=min(eca_distance_nm(measured), distance_nm),
        piracy_nm=min(piracy_distance_nm(measured), distance_nm),
        passages=tuple(sorted(feature.properties.get("traversed_passages") or ())),
        coordinates=drawn,
        warnings=tuple(notes),
        network_nm=network_nm,
        corrected_nm=corrected_nm,
        off_network_nm=round(off_network_nm, 1),
        off_network=off_network,
    )
