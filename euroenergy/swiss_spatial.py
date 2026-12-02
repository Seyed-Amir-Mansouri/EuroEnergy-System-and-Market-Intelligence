"""Use metered canton production and consumption to place Swiss zonal injections."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.swiss_balance import _read_swissgrid_power


CANTON_GROUPS = (
    "AG", "FR", "GL", "GR", "LU", "NE", "SO", "SG", "TI", "TG", "VS",
    "AI, AR", "BL, BS", "BE, JU", "SZ, ZG", "OW, NW, UR", "GE, VD", "SH, ZH",
)


def _ring_contains(points, ring):
    """Apply the even-odd rule to one polygon ring in longitude and latitude."""
    vertices = np.asarray(ring, dtype=float)
    if vertices.ndim != 2 or vertices.shape[1] < 2 or len(vertices) < 4:
        raise ValueError("A canton boundary needs valid polygon rings")
    xa, ya = vertices[:, :2].T
    xb, yb = np.roll(xa, 1), np.roll(ya, 1)
    # Horizontal edges never cross the ray. Remove them before dividing.
    rising = ya != yb
    xa, ya, xb, yb = (axis[rising] for axis in (xa, ya, xb, yb))
    x = points[:, 0, None]
    y = points[:, 1, None]
    intersects = ((ya > y) != (yb > y)) & (x < xa + (xb - xa) * (y - ya) / (yb - ya))
    return np.count_nonzero(intersects, axis=1) % 2 == 1


def _match_cantons(buses, geojson):
    if geojson.get("type") != "FeatureCollection":
        raise ValueError("Expected a canton GeoJSON FeatureCollection")
    crs = geojson.get("crs")
    if crs is not None and crs.get("properties", {}).get("name") != "urn:ogc:def:crs:OGC:1.3:CRS84":
        raise ValueError("Canton coordinates must use longitude and latitude in CRS84")
    points = buses[["x", "y"]].to_numpy(dtype=float)
    matches = {}
    for feature in geojson["features"]:
        canton = feature["properties"]["canton"]
        geometry = feature["geometry"]
        if geometry["type"] not in ("Polygon", "MultiPolygon"):
            raise ValueError("Canton geometries must be Polygon or MultiPolygon features")
        polygons = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
        matched = matches.setdefault(canton, np.zeros(len(points), dtype=bool))
        for outer, *holes in polygons:
            inside = _ring_contains(points, outer)
            for hole in holes:
                inside &= ~_ring_contains(points, hole)
            matched |= inside
    membership = pd.DataFrame(matches, index=buses.index)
    return membership.idxmax(axis=1).where(membership.sum(axis=1).eq(1))


def _group_weights(metered, membership, base):
    if not np.isfinite(metered.to_numpy()).all() or metered.lt(0).any().any() or metered.sum(axis=1).le(0).any():
        raise ValueError("Every canton interval needs a positive total and finite nonnegative metered quantities")
    fractions = metered.div(metered.sum(axis=1), axis=0)
    weights = {}
    fallback = []
    for group in metered:
        canton_shape = base.where(membership.isin(group.split(", ")), 0.0)
        amount = canton_shape.sum()
        weights[group] = canton_shape / amount if amount else base
        if not amount:
            fallback.append(group)
    by_group = pd.DataFrame(weights, index=base.index).T
    allocated = fractions @ by_group
    residual = fractions[fallback].sum(axis=1)
    return allocated, float(residual.mean())


def load_swiss_spatial_weights(boundaries_path, workbook_path, timeline, swiss_buses, base):
    source = Path(boundaries_path).read_bytes()
    membership = _match_cantons(swiss_buses, json.loads(source))
    if not membership.notna().any():
        raise ValueError("No Swiss grid buses could be matched to the supplied canton boundaries")
    fields = {
        kind: {
            **{f"{kind} Canton{'s' if ', ' in group else ''} {group}": group for group in CANTON_GROUPS},
            f"{kind} across Cantons": "across cantons",
            f"{kind} control area CH - foreign territories": "foreign territories",
        } for kind in ("Production", "Consumption")
    }
    data = _read_swissgrid_power(workbook_path, timeline, [key for names in fields.values() for key in names])
    production, gen_residual = _group_weights(
        data[list(fields["Production"])].rename(columns=fields["Production"]), membership, base,
    )
    load, load_residual = _group_weights(
        data[list(fields["Consumption"])].rename(columns=fields["Consumption"]), membership, base,
    )
    provenance = {
        "canton_boundaries_sha256": hashlib.sha256(source).hexdigest(),
        "swiss_allocation_buses": len(membership),
        "swiss_canton_matched_buses": int(membership.notna().sum()),
        "production_mean_fraction_using_uniform_fallback": gen_residual,
        "consumption_mean_fraction_using_uniform_fallback": load_residual,
    }
    return production, load, provenance
