import pandas as pd
import pytest

from euroenergy import forecast_development
from euroenergy.day_ahead import AVAILABLE, DELIVERY
from euroenergy.forecast_benchmark import ACTUAL, AS_OF, MODEL_FEATURES, _read_evaluation_prices


def test_development_evaluation_leaves_holdout_prices_unparsed(tmp_path):
    source = tmp_path / "outcomes.csv"
    pd.DataFrame({
        "area": ["DE-LU", "DE-LU"],
        DELIVERY: ["2026-04-12T21:45Z", "2026-04-12T22:00Z"],
        ACTUAL: ["25", "sealed"],
    }).to_csv(source, index=False)
    window = (forecast_development.DEVELOPMENT_START, forecast_development.DEVELOPMENT_END)

    observations = _read_evaluation_prices(source, delivery_window=window)

    assert observations[ACTUAL].tolist() == [25]


def test_development_price_capture_must_be_available_before_the_holdout(tmp_path):
    source = tmp_path / "revisions.csv"
    pd.DataFrame({
        "area": ["DE-LU"],
        DELIVERY: ["2026-04-12T21:45Z"],
        AVAILABLE: ["2026-04-12T22:00Z"],
        ACTUAL: [25.0],
    }).to_csv(source, index=False)

    with pytest.raises(ValueError, match="before the holdout"):
        forecast_development.run_de_lu_development(
            tmp_path, tmp_path / "outcomes.csv", tmp_path / "results", price_revisions=source,
        )


def test_daily_refit_uses_only_labels_recorded_by_that_forecast_cutoff(monkeypatch):
    delivery = pd.date_range("2026-03-15T23:00Z", periods=3, freq="D")
    cutoffs = delivery - pd.Timedelta(hours=13)
    forecasts = pd.DataFrame({"area": "DE-LU", DELIVERY: delivery, AS_OF: cutoffs})
    forecasts = forecasts.assign(**dict.fromkeys(MODEL_FEATURES, 1.0))
    prices = pd.DataFrame({"area": "DE-LU", DELIVERY: delivery[[0, 0, 1, 2]],
                           AVAILABLE: [cutoffs[1], cutoffs[2], cutoffs[2], cutoffs[2]],
                           ACTUAL: [10.0, 20.0, 30.0, 90.0]})
    learn = []

    def remember(training, target, features, *, include_hybrid):
        learn.append(training[ACTUAL].tolist())
        target["ridge"] = target["gradient_boosting"] = training[ACTUAL].mean()

    monkeypatch.setattr(forecast_development, "_fit_prices", remember)
    predictions, fits = forecast_development._walk_forward(forecasts, prices, forecasts.iloc[1:])

    assert learn == [[10.0], [20.0, 30.0]]
    assert predictions.ridge_walk_forward.tolist() == [10.0, 25.0]
    assert [fit["training_intervals"] for fit in fits] == [1, 2]


def test_merit_order_freezes_prices_before_residual_training_and_clears_a_monotone_curve():
    delivery = pd.date_range("2026-03-05T23:00Z", periods=192, freq="15min")
    boundary = delivery[96]
    cutoff = boundary - pd.Timedelta(hours=13)
    fit = pd.DataFrame({"area": "DE-LU", DELIVERY: delivery, AS_OF: delivery - pd.Timedelta(hours=13),
                        "demand_mw": 100 + delivery.minute / 15})
    revisions = fit.iloc[:96][["area", DELIVERY]].assign(**{AVAILABLE: cutoff,
                                                          ACTUAL: -20 + 10 * delivery[:96].minute / 15})
    revised = revisions.assign(**{AVAILABLE: cutoff + pd.Timedelta(seconds=1), ACTUAL: 500.0})
    training, selected = forecast_development._merit_order_inputs(fit, pd.concat([revisions, revised]), boundary)

    assert selected == cutoff
    assert len(training) == 96
    assert training[ACTUAL].max() == 10
    bids = forecast_development._estimate_offers(training)
    target = pd.DataFrame({DELIVERY: [boundary] * 2, "demand_mw": [100.1, 102.9]})
    prices = forecast_development._clear_merit_order(target, bids)
    assert prices.iloc[0] < prices.iloc[1] < 500
