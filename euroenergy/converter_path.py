"""Identify the feasible flow interval of one isolated two-terminal DC path at fixed injections."""

import numpy as np

from euroenergy.grid import EQUATION_TOLERANCE_MW


GB_LINK = "relation/15775538-600-DC"
GB_LINE = "way/635640632-400"


class ConverterPath:
    def __init__(self, routing, grid, link):
        """Keep all other controls fixed. Derive the full AC response to 1 MW on the link."""
        lines = grid.branches
        self.routing = routing
        self.link = lines.index.get_loc(link)
        if lines.iloc[self.link].kind != "links" or self.link not in routing.controls:
            raise ValueError("Expected a controllable DC link")
        response = np.zeros(routing.m)
        response[self.link] = 1.
        self.terminals = []
        for bus in lines.loc[link, ["bus0", "bus1"]]:
            incident = lines.index[lines.bus0.eq(bus) | lines.bus1.eq(bus)].drop(link)
            if len(incident) != 1 or lines.loc[incident[0], "kind"] != "converters":
                raise ValueError("Expected one converter at each isolated DC terminal")
            terminal = lines.index.get_loc(incident[0])
            pos = grid.buses.index.get_loc(bus)
            response[terminal] = -routing.incidence[pos, self.link] / routing.incidence[pos, terminal]
            self.terminals.append(incident[0])
        if len(set(self.terminals)) != 2:
            raise ValueError("Expected different converter terminals")
        response[routing.ac] = routing.passive_flows(-(routing.incidence @ response))
        if np.max(np.abs(routing.incidence @ response)) > 1e-7:
            raise ValueError("Unbalanced DC path response")
        self.response = response

    def bounds(self, flow):
        """Intersect the limits of all branches, including the two converters and the AC network."""
        net = self.routing.incidence @ flow
        self.routing.audit(flow, net)
        mask = np.abs(self.response) > 1e-11
        a = (-self.routing.ratings[mask]-flow[mask])/self.response[mask]
        b = (self.routing.ratings[mask]-flow[mask])/self.response[mask]
        low, high = float(np.minimum(a, b).max()), float(np.maximum(a, b).min())
        if low > high or low > EQUATION_TOLERANCE_MW or high < -EQUATION_TOLERANCE_MW:
            raise ValueError("Inconsistent branch limits around a feasible dispatch")
        points = np.stack([flow+x*self.response for x in (low, high)])
        for point in points:
            self.routing.audit(point, net)
        return points


def gb_check(grid, routing, left, right, cuts):
    path = ConverterPath(routing, grid, GB_LINK)
    line = grid.branches.index.get_loc(GB_LINE)
    if (left.shape != right.shape or left.ndim != 2 or left.shape[1] != routing.m
            or not len(left) or not np.isfinite([left, right]).all()):
        raise ValueError("Different or invalid solver flow arrays")
    gap = right-left
    change = gap[:, path.link, None]*path.response
    limits, ranges, peak = [], [], 0.
    for block in (left, right):
        sample = np.stack([path.bounds(flow) for flow in block])
        low, high = sample[:, 0, path.link], sample[:, 1, path.link]
        limits.append(np.column_stack((low, high)))
        ranges.append(sample[:, :, line])
        for v in cuts.values():
            peak = max(peak, float(np.max(np.abs((sample[:, 1]-sample[:, 0]) @ v))))
    limits = np.array(limits)
    ranges = np.array(ranges)
    adjustment = np.clip(0., limits[:, :, 0], limits[:, :, 1]) - np.stack([left[:, path.link], right[:, path.link]])
    corrected = gap + (adjustment[1]-adjustment[0])[:, None]*path.response
    rating = float(grid.branches.loc[GB_LINK, "rating_mw"])
    tol = EQUATION_TOLERANCE_MW
    return {"link": GB_LINK, "converters": path.terminals, "line": GB_LINE,
            "link_rating_mw": rating, "line_response_mw_per_mw": float(path.response[line]),
            "verified_endpoints": int(limits.size), "solver_quarters": int(limits.size//2),
            "solver_quarters_full_range": int(((limits[:, :, 0] <= -rating+tol) &
                                               (limits[:, :, 1] >= rating-tol)).sum()),
            "solver_quarters_zero_feasible": int(((limits[:, :, 0] <= 0.) & (limits[:, :, 1] >= 0.)).sum()),
            "min_line_span_mw": float(np.min(np.abs(ranges[:, :, 1]-ranges[:, :, 0]))),
            "max_line_span_mw": float(np.max(np.abs(ranges[:, :, 1]-ranges[:, :, 0]))),
            "max_regional_border_span_mw": peak, "max_link_difference_mw": float(np.abs(gap[:, path.link]).max()),
            "max_line_difference_mw": float(np.abs(gap[:, line]).max()),
            "full_reversals": int((np.abs(gap[:, path.link]) >= 2*rating-tol).sum()),
            "max_line_difference_after_link_response_mw": float(np.abs((gap-change)[:, line]).max()),
            "max_line_difference_at_minimum_abs_link_mw": float(np.abs(corrected[:, line]).max()),
            "max_any_difference_at_minimum_abs_link_mw": float(np.abs(corrected).max())}
