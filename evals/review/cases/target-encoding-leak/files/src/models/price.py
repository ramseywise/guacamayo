"""House price model."""

import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.metrics import mean_absolute_error

FEATURES = ["area_m2", "rooms", "year_built", "city_mean_price"]


def train(frame: pd.DataFrame, cutoff: str) -> tuple[GradientBoostingRegressor, float]:
    """Train on sales before ``cutoff``; return the model and its error on later sales."""
    frame = frame.sort_values("sold_on").copy()
    frame["city_mean_price"] = frame.groupby("city")["price"].transform("mean")
    train_rows = frame[frame["sold_on"] < cutoff]
    test_rows = frame[frame["sold_on"] >= cutoff]
    model = GradientBoostingRegressor(random_state=0)
    model.fit(train_rows[FEATURES], train_rows["price"])
    error = mean_absolute_error(test_rows["price"], model.predict(test_rows[FEATURES]))
    return model, error
