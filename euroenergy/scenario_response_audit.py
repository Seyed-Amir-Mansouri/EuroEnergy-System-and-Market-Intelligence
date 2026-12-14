"""Check archived activation budgets over UTC days, including split commits."""

from math import isclose

import numpy as np
import pandas as pd

from euroenergy.chronological import HOURS, POWER_TOLERANCE, WEIGHTED_RESPONSE_HOURS_TOLERANCE
from euroenergy.scenario_run import PER_DAY, _opening_response_usage, _response_budgets, _timeline_profiles


BUDGET_KEYS = ("demand_response_max_daily_hours_by_profile", "demand_response_max_daily_weighted_hours_by_profile")


class DemandResponseAudit:
    """Accumulate the active quarters and equivalent full-activation hours of each offer."""

    def __init__(self, config, offers, start, end):
        timeline = pd.date_range(start, end, freq="15min", inclusive="left")
        profiles = config["profiles"]
        labels = _timeline_profiles(config["phases"], profiles, timeline)
        quarter = (timeline.hour.to_numpy() * 60 + timeline.minute.to_numpy()) // 15
        duration, weighted = _response_budgets(config, offers, profiles, timeline, labels, quarter)
        opening_duration, opening_weighted = _opening_response_usage(
            config, offers, start, labels[0], quarter[0], duration, weighted,
        )
        day_starts = np.r_[0, 1 + np.flatnonzero(quarter[1:] == 0)]
        self.days = timeline[day_starts].normalize()
        self.offers = offers
        self.partial_days = sorted({
            day.date().isoformat() for day in (start, end) if day != day.normalize()
        })
        self.columns = {}
        self.limits = {}
        self.used = {}
        for mode, caps, carried, scale in (("duration", duration, opening_duration, HOURS),
                                           ("weighted", weighted, opening_weighted, 1.0)):
            columns = sorted({offer for limit in caps.values() for offer in limit})
            limits = np.full((len(self.days), len(columns)), np.inf)
            positions = {offer: i for i, offer in enumerate(columns)}
            for name, budgets in caps.items():
                day_rows = labels[day_starts] == name
                for offer, limit in budgets.items():
                    limits[day_rows, positions[offer]] = limit * scale
            for offer, used in carried.items():
                limits[0, positions[offer]] -= used * scale
            self.columns[mode] = np.asarray(columns, dtype=int)
            self.limits[mode] = limits
            self.used[mode] = np.zeros_like(limits)

    def usage(self, data):
        """Read only the declared offers from a committed solve payload."""
        duration = data["generation"][:, self.columns["duration"]]
        dispatched = data["generation"][:, self.columns["weighted"]]
        available = data["available"][:, self.columns["weighted"]]
        fraction = np.divide(dispatched, available, out=np.zeros_like(dispatched, dtype=float),
                             where=available > POWER_TOLERANCE)
        return {"duration": (duration > POWER_TOLERANCE) * HOURS, "weighted": fraction * HOURS}

    def append(self, start, usage):
        day = (start.normalize() - self.days[0]).days
        # A committed window is no longer than a day and can straddle one UTC midnight.
        before_midnight = PER_DAY - (start.hour * 60 + start.minute) // 15
        for mode, hours in usage.items():
            self.used[mode][day] += hours[:before_midnight].sum(axis=0)
            if before_midnight < len(hours):
                self.used[mode][day + 1] += hours[before_midnight:].sum(axis=0)

    def report(self, summary):
        report = {"partial_utc_days": self.partial_days}
        for mode, tolerance, summary_key in (
            ("duration", 0.0, "duration_limited_demand_response_hours"),
            ("weighted", WEIGHTED_RESPONSE_HOURS_TOLERANCE, "weighted_demand_response_hours"),
        ):
            limits = self.limits[mode]
            used = self.used[mode]
            excess = used - limits
            over = np.argwhere(excess > tolerance)
            if over.size:
                day, column = over[0]
                offer = self.offers[self.columns[mode][column]]
                date = self.days[day].date().isoformat()
                raise ValueError(f"{mode} demand-response budget for {offer} on {date} UTC exceeded: "
                                 f"{used[day, column]:g} hours used with a {limits[day, column]:g}-hour limit")
            enabled = np.isfinite(limits)
            total = np.where(enabled, used, 0).sum(axis=0)
            totals = {self.offers[offer]: float(hours) for offer, hours in zip(self.columns[mode], total, strict=True)}
            if summary_key in summary:
                declared = summary[summary_key]
                if (totals.keys() != declared.keys()
                        or any(not isclose(hours, declared[offer], rel_tol=1e-12, abs_tol=1e-6)
                               for offer, hours in totals.items())):
                    raise ValueError(f"Recomputed {summary_key} differs from the declared activation totals")
            report[mode] = {
                "checked_offer_days": int(enabled.sum()),
                "maximum_budget_excess_hours": float(excess.max(initial=0)),
                "used_hours_by_offer": totals,
            }
        return report
