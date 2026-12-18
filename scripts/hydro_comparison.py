"""Compare committed area balances, report regional displacement and conservative stock charges."""

import numpy as np

from scripts.hydro_ledger import STEP, TOL, check, require


def attribute(book, old, new):
    """Supply reductions are positive contributions to an increase in unmet MWh."""
    lost = new["unserved"]-old["unserved"]
    generation = (book.offers @ (old["generation"]-new["generation"]).T).T
    imports = (book.incidence @ (old["exchange"]-new["exchange"]).T).T
    release = (book.sites @ (old["discharge"]-new["discharge"]).T).T
    pumping = (book.sites @ (new["charge"]-old["charge"]).T).T
    error = check("matched physical explanation", abs(lost-generation-imports-release-pumping))
    rows = {}
    for tag, mask in (("higher", lost > 0), ("lower", lost < 0)):
        for field, a in (("unmet", lost), ("generation", generation), ("imports", imports),
                         ("release", release), ("pumping", pumping)):
            rows[f"{tag}_{field}_mwh"] = STEP*np.where(mask, a, 0).sum(axis=0)
    return rows, error


def record(book, q, old, prior):
    water, area, errors = book.account(q, prior)
    attribution, residual = attribute(book, old, q)
    errors["attribution_mw"] = residual
    total = q["unserved"].sum(axis=1)
    return dict(water=water, area={**area, **attribution}, errors=errors,
                duration=STEP*int((total > TOL).sum()), peak=float(total.max()))


def combine(rows):
    require(len(rows) > 0, "Empty ledger")
    return {k: np.stack([r[k] for r in rows]) for k in rows[0]}


def section(days):
    energy = combine([r["area"] for r in days])
    return dict(unserved_mwh=float(energy["unmet_mwh"].sum()), system_hours=sum(r["duration"] for r in days),
                area_hours=float(energy["shortage_hours"].sum()), peak_mw=max(r["peak"] for r in days),
                gross_increase_mwh=float(energy["higher_unmet_mwh"].sum()),
                gross_decrease_mwh=-float(energy["lower_unmet_mwh"].sum()))


def close_case(book, rows, reference_end, bound, deficit):
    require(len(rows) == 14 and bound.shape == (14*96, 4), "Incomplete matched case")
    by_area = combine([r["area"] for r in rows])
    summary = section(rows)
    error = {k: float(max(r["errors"][k] for r in rows)) for k in rows[0]["errors"]}
    water = combine([r["water"] for r in rows])
    draw = np.maximum(0., reference_end-water["closing_mwh"][-1])*book.discharge_efficiency
    results = dict(**summary, quarters=len(bound), errors=error, first_week=section(rows[:7]),
                   second_week=section(rows[7:]), terminal_draw_mwh=float(draw.sum()),
                   adjusted_mwh=summary["unserved_mwh"]+float(draw.sum()),
                   stock_deficit_checkpoint_mwh=float(deficit.sum()), areas={}, stores={})
    keys = ("unlimited_at_power", "directed_at_power", "unlimited_at_usable_stock", "directed_at_usable_stock")
    results["optimistic_unmet_mwh"] = {name: float(column.sum()*STEP) for name, column in zip(keys, bound.T, strict=True)}
    for i, area in enumerate(book.areas):
        row = {k: float(array[:, i].max() if k == "peak_unserved_mw" else array[:, i].sum())
               for k, array in by_area.items()}
        for direction in ("higher", "lower"):
            parts = sum(row[direction+"_"+key+"_mwh"] for key in ("generation", "imports", "release", "pumping"))
            check("area energy attribution", abs(parts-row[direction+"_unmet_mwh"]))
        results["areas"][area] = row
    for i, name in enumerate(book.names):
        results["stores"][name] = dict(opening_mwh=float(water["opening_mwh"][0, i]),
                                       intermediate_mwh=float(water["closing_mwh"][6, i]),
                                       closing_mwh=float(water["closing_mwh"][-1, i]),
                                       terminal_draw_mwh=float(draw[i]), deficit_checkpoint_mwh=float(deficit[i]))
    return results


def select(cases, windows):
    """The full test is a challenge to the original, never a deployment decision."""
    roles = ("control", "water_value", "soft_stock")
    require(set(cases) == set(windows) and len(windows) == 6 and
            all(set(case) == set(roles) for case in cases.values()), "Missing episode or alternative")
    total = {}
    for role in roles:
        rows = [cases[k][role] for k in windows]
        require(all(r["quarters"] == 1344 and max(r["errors"].values()) <= TOL for r in rows),
                "Incomplete clock or failed physical checks")
        sums = {field: sum(row[field] for row in rows) for field in
                ("quarters", "unserved_mwh", "system_hours", "area_hours", "terminal_draw_mwh", "adjusted_mwh",
                 "gross_increase_mwh", "gross_decrease_mwh")}
        gains = np.array([cases[k]["control"]["unserved_mwh"]-cases[k][role]["unserved_mwh"] for k in windows])
        sums.update(episode_gain_mwh=gains.tolist(), leave_one_out_gain_mwh=(gains.sum()-gains).tolist(),
                    first_week_unserved_mwh=sum(r["first_week"]["unserved_mwh"] for r in rows),
                    second_week_unserved_mwh=sum(r["second_week"]["unserved_mwh"] for r in rows))
        total[role] = sums

    def ranking(k):
        return tuple(round(total[k][field], 5) for field in ("adjusted_mwh", "unserved_mwh", "system_hours"))

    return dict(roles=total, challenger=min(roles[1:], key=ranking),
                action="freeze a full reference comparison", qualification="pending")
