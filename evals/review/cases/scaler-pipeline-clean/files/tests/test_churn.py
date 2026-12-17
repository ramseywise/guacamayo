import numpy as np
import pandas as pd
import pytest
from sklearn.model_selection import train_test_split

from models.churn import train


@pytest.fixture
def frame():
    rng = np.random.default_rng(0)
    data = pd.DataFrame(rng.normal(size=(400, 25)), columns=[f"f{i}" for i in range(25)])
    data["churned"] = (data["f0"] + rng.normal(scale=0.5, size=400) > 0).astype(int)
    data["customer_id"] = range(400)
    return data


def test_learns_a_real_signal(frame):
    _, auc = train(frame)
    assert auc > 0.8


def test_scaler_sees_training_rows_only(frame):
    model, _ = train(frame, seed=7)
    features = frame.drop(columns=["customer_id", "churned"])
    x_train, _ = train_test_split(
        features, test_size=0.2, random_state=7, stratify=frame["churned"]
    )
    np.testing.assert_allclose(model[0].mean_, x_train.mean().to_numpy())
