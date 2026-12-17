"""Churn model training."""

import pandas as pd
from sklearn.feature_selection import SelectKBest, f_classif
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import StandardScaler


def train(frame: pd.DataFrame, seed: int = 7) -> tuple[Pipeline, float]:
    """Train on 80% of the rows and return the model with its AUC on the rest.

    ``frame`` has one row per customer, so a random split keeps customers apart. Feature
    columns are numeric, complete, and number at least 20.
    """
    features = frame.drop(columns=["customer_id", "churned"])
    target = frame["churned"]
    x_train, x_test, y_train, y_test = train_test_split(
        features, target, test_size=0.2, random_state=seed, stratify=target
    )
    model = make_pipeline(
        StandardScaler(), SelectKBest(f_classif, k=20), LogisticRegression(max_iter=1000)
    )
    model.fit(x_train, y_train)
    auc = roc_auc_score(y_test, model.predict_proba(x_test)[:, 1])
    return model, auc
