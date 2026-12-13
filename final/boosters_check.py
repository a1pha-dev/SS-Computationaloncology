#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Разовая проверка градиентного бустинга на задаче статьи.

Протокол повторяет статью: повторная стратифицированная
кросс-валидация 5 блоков x 10 повторов, зерно 42, 50 оценок на
модель, подготовка признаков настраивается по обучающим блокам,
порог 0,5 без подбора, веса классов вместо ресемплинга.
Гиперпараметры заданы вручную без перебора, как и у моделей статьи.
Запуск: .venv/bin/python final/boosters_check.py
"""
import warnings

import lightgbm as lgb
import numpy as np
import pandas as pd
import xgboost as xgb
from catboost import CatBoostClassifier
from sklearn.impute import SimpleImputer
from sklearn.metrics import (accuracy_score, balanced_accuracy_score,
                             f1_score, precision_score, recall_score,
                             roc_auc_score)
from sklearn.model_selection import RepeatedStratifiedKFold
from sklearn.preprocessing import OneHotEncoder
from xgboost import XGBClassifier

warnings.filterwarnings("ignore")

T = pd.read_csv("/Users/a1pha/SS-Computationaloncology/final/analytic_table.csv")
y = T["Target_local_recurrence"].to_numpy()
X = T.drop(columns=["Patient_ID", "Target_local_recurrence"])
CAT = [c for c in X.columns if X[c].dtype == "string"]
NUM = [c for c in X.columns if c not in CAT]


def blocks(X, y):
    """Обучающие/оцениваемые части одного блока кросс-валидации."""
    itr, ite = split
    return X.iloc[itr], y[itr], X.iloc[ite], y[ite]


def prepare_onehot(Xtr, Xte):
    """Медианы по обучающему блоку, one-hot с пропуском неизвестных."""
    im = SimpleImputer(strategy="median").fit(Xtr[NUM])
    a, b = im.transform(Xtr[NUM]), im.transform(Xte[NUM])
    oh = OneHotEncoder(handle_unknown="ignore", sparse_output=False).fit(Xtr[CAT].astype(str))
    return np.hstack([a, oh.transform(Xtr[CAT].astype(str))]), np.hstack([b, oh.transform(Xte[CAT].astype(str))])


def prepare_catboost(Xtr, Xte):
    """Медианы по обучающему блоку, категории строками с заполнением пропуска."""
    im = SimpleImputer(strategy="median").fit(Xtr[NUM])
    a, b = im.transform(Xtr[NUM]), im.transform(Xte[NUM])
    f = lambda d: d[CAT].astype(str).fillna("пропуск").to_numpy()
    return np.hstack([a, f(Xtr)]), np.hstack([b, f(Xte)])


def metrics(yte, p, pred):
    return dict(
        Accuracy=accuracy_score(yte, pred),
        Precision=precision_score(yte, pred, zero_division=0),
        Recall=recall_score(yte, pred, zero_division=0),
        Specificity=recall_score(1 - yte, 1 - pred, zero_division=0),
        F1=f1_score(yte, pred, zero_division=0),
        Balanced_Accuracy=balanced_accuracy_score(yte, pred),
        ROC_AUC=roc_auc_score(yte, p),
    )


def spw(ytr):
    return (ytr == 0).sum() / max((ytr == 1).sum(), 1)


results = {}
rskf = RepeatedStratifiedKFold(n_splits=5, n_repeats=10, random_state=42)
for split in rskf.split(X, y):
    Xtr, ytr, Xte, yte = blocks(X, y)

    # XGBoost
    a, b = prepare_onehot(Xtr, Xte)
    m = XGBClassifier(n_estimators=300, max_depth=3, learning_rate=0.05,
                      subsample=0.8, colsample_bytree=0.8, reg_lambda=5.0,
                      scale_pos_weight=spw(ytr), tree_method="hist",
                      eval_metric="auc", random_state=42, n_jobs=1, verbosity=0)
    m.fit(a, ytr)
    results.setdefault("XGBoost", []).append(metrics(yte, m.predict_proba(b)[:, 1], m.predict(b)))

    # LightGBM
    a, b = prepare_onehot(Xtr, Xte)
    m = lgb.LGBMClassifier(n_estimators=300, max_depth=3, num_leaves=7,
                           learning_rate=0.05, min_child_samples=10,
                           scale_pos_weight=spw(ytr), random_state=42,
                           verbosity=-1, n_jobs=1)
    m.fit(a, ytr)
    results.setdefault("LightGBM", []).append(metrics(yte, m.predict_proba(b)[:, 1], m.predict(b)))

    # CatBoost
    a, b = prepare_catboost(Xtr, Xte)
    m = CatBoostClassifier(iterations=300, depth=3, learning_rate=0.05,
                           l2_leaf_reg=5.0, scale_pos_weight=spw(ytr),
                           random_seed=42, verbose=0, allow_writing_files=False)
    m.fit(a, ytr, cat_features=list(range(a.shape[1] - len(CAT), a.shape[1])))
    results.setdefault("CatBoost", []).append(metrics(yte, m.predict_proba(b)[:, 1], m.predict(b)))

order = ["ROC_AUC", "Recall", "Accuracy", "Specificity", "Balanced_Accuracy", "Precision", "F1"]
print(f"{'Модель':<10}", *(f"{k:>20}" for k in order))
for name, rows in results.items():
    vals = [np.array([r[k] for r in rows], dtype=float) for k in order]
    print(f"{name:<10}", *(f"{v.mean():>8.3f} ± {v.std():>6.3f}" for v in vals))
print()
print("Для сравнения по статье (весовая компенсация дисбаланса):")
print("  Логистическая регрессия: ROC AUC 0,581 ± 0,160, Recall 0,223 ± 0,281, Accuracy 0,739, Specificity 0,788, BalAcc 0,506")
print("  Случайный лес: ROC AUC 0,594 ± 0,180, Нейронная сеть: ROC AUC 0,596 ± 0,173, Дерево: 0,495 ± 0,143")
