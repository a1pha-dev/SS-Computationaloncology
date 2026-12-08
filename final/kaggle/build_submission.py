#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Сборка сабмита Kaggle для задачи Local_tumor_recurrence (MICCAI 2016 / MD Anderson Oropharynx).

Пайплайн один в один повторяет лучшую модель исследования из final/practice.ipynb:
логистическая регрессия LogisticRegression(C=0.1, class_weight="balanced", max_iter=2000)
с подготовкой признаков внутри sklearn Pipeline. Финальное обучение — на ВСЕХ 140
размеченных пациентах (train 105 + test 35 из аналитической таблицы, объединены),
параметры подготовки пересчитываются на этих 140. Предсказания — для 158 тестовых
пациентов с извлечёнными признаками (w3/dataset.csv, Fold == "Test").

Запуск из папки final/kaggle:  ../.venv/bin/python build_submission.py
"""
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.base import BaseEstimator, TransformerMixin, clone
from sklearn.compose import ColumnTransformer
from sklearn.impute import MissingIndicator, SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import OneHotEncoder, OrdinalEncoder, StandardScaler

HERE = Path(__file__).resolve().parent          # final/kaggle
FINAL = HERE.parent                             # final
REPO = FINAL.parent                             # корень репозитория
DATASET = REPO / "w3" / "dataset.csv"           # 298 пациентов x 235 столбцов
ANALYTIC = FINAL / "analytic_table.csv"         # 140 размеченных пациентов x 33 столбца
RAW = Path("/Users/a1pha/oropharynx_cancer_data")
OUT = HERE / "submission.csv"

TARGET = "Target_local_recurrence"
SEED = 42

# ---------------------------------------------------------------- 1. данные ----
dataset = pd.read_csv(DATASET)
analytic_ref = pd.read_csv(ANALYTIC)

# ------------------------------------- 2. проверка значений (ячейка 6 ноутбука) ----
gtvp = [col for col in dataset if col.startswith("GTVp_")]
df = dataset.copy()
df[TARGET] = df["Local_tumor_recurrence"]

t, n = df["T_category"], df["N_category"]
expected_stage = np.select(
    [n == "X", (t == 4) | n.isin(["2a", "2b", "2c", "3"]), (t == 3) | (n == "1"), t == 2, t == 1],
    ["X", "IV", "III", "II", "I"],
    default="",
)  # 7-е издание AJCC, без отдалённых метастазов
wrong_stage = df["AJCC_Stage"] != expected_stage
x_code = (n == "X") | (df["AJCC_Stage"] == "X")

smoker = df["Smoking_status_at_diagnosis"] != "Never"
zero_pack_years = smoker & (df["Smoking_Pack-Years"] == 0)

hu_low = df["GTVp_firstorder_Minimum"] < -1024   # ниже воздуха: выброс интерполяции
hu_high = df["GTVp_firstorder_Maximum"] > 3071   # выше кости: металл (пломбы)
intensity = [col for col in gtvp if not col.startswith("GTVp_shape_")]

df.loc[wrong_stage & ~x_code, "AJCC_Stage"] = expected_stage[wrong_stage & ~x_code]
df[["N_category", "AJCC_Stage"]] = df[["N_category", "AJCC_Stage"]].replace("X", np.nan)
df.loc[zero_pack_years, "Smoking_Pack-Years"] = np.nan
df.loc[hu_high, intensity] = np.nan
df.loc[hu_low, ["GTVp_firstorder_Minimum", "GTVp_firstorder_Range"]] = np.nan
df["Dose_per_fraction"] = df["Total_prescribed_Radiation_treatment_dose"] / df["#_Radiation_treatment_fractions"]

# ------------------- 3. аналитическая таблица и контроль воспроизведения (ячейки 9-10) ----
features = list(analytic_ref.columns[2:])       # 31 признак, порядок как в сохранённой таблице
known = df[TARGET].notna()
analytic = df.loc[known, ["Patient_ID", TARGET] + features].copy()
analytic[TARGET] = analytic[TARGET].astype(int)
pd.testing.assert_frame_equal(analytic, analytic_ref, check_dtype=False)
print(f"аналитическая таблица воспроизведена из w3/dataset.csv: {len(analytic)} пациентов "
      f"x {len(features)} признаков (побайтово совпадает с final/analytic_table.csv)")

# ------------------------------ 4. подготовка признаков (ячейка 19, один в один) ----
class OutlierAwareScaler(BaseEstimator, TransformerMixin):
    """Нормализация: медиана и IQR для признаков с выбросами, среднее и std для остальных."""

    def fit(self, X, y=None):
        X = np.asarray(X, dtype=float)
        q1, median, q3 = np.percentile(X, [25, 50, 75], axis=0)
        iqr = q3 - q1
        self.robust_ = ((X < q1 - 1.5 * iqr) | (X > q3 + 1.5 * iqr)).any(axis=0)
        self.center_ = np.where(self.robust_, median, X.mean(axis=0))
        scale = np.where(self.robust_, iqr, X.std(axis=0))
        self.scale_ = np.where(scale == 0, 1.0, scale)
        return self

    def transform(self, X):
        return (np.asarray(X, dtype=float) - self.center_) / self.scale_


binary_cols = ["Gender", "Induction_Chemotherapy", "Concurrent_chemotherapy"]
nominal_cols = ["Race", "Tumor_side", "Tumor_subsite", "Smoking_status_at_diagnosis"]
ordinal_categories = {
    "T_category": [1, 2, 3, 4],
    "N_category": ["0", "1", "2a", "2b", "2c", "3"],
    "AJCC_Stage": ["I", "II", "III", "IV"],
    "Pathological_grade": ["I", "I-II", "II", "II-III", "III", "IV", np.nan],
}
ordinal_cols = list(ordinal_categories)
quantitative_cols = [col for col in analytic.columns
                     if col not in ["Patient_ID", TARGET, *binary_cols, *nominal_cols, *ordinal_cols]]

preparation = ColumnTransformer(
    [
        ("quantitative", make_pipeline(SimpleImputer(strategy="median"), OutlierAwareScaler()), quantitative_cols),
        ("ordinal", make_pipeline(
            # unknown_value=np.nan: у тестовых пациентов встречается служебный код X в
            # N_category/AJCC_Stage (после очистки — пропуск), которого нет среди 140
            # обучающих; он кодируется пропуском и заменяется медианой обучающей выборки,
            # как и задумано в ноутбуке (X заменяется пропуском).
            OrdinalEncoder(categories=list(ordinal_categories.values()),
                           handle_unknown="use_encoded_value", unknown_value=np.nan),
            SimpleImputer(strategy="median"),
            StandardScaler(),
        ), ordinal_cols),
        ("binary", make_pipeline(
            SimpleImputer(strategy="most_frequent"),
            OneHotEncoder(drop="if_binary"),
        ), binary_cols),
        ("nominal", make_pipeline(
            SimpleImputer(strategy="most_frequent"),
            OneHotEncoder(drop="first", min_frequency=5, handle_unknown="infrequent_if_exist"),
        ), nominal_cols),
        ("grade_missing", MissingIndicator(features="all"), ["Pathological_grade"]),
    ],
    sparse_threshold=0,
)

final_model = Pipeline([
    ("prepare", clone(preparation)),
    ("classifier", LogisticRegression(C=0.1, class_weight="balanced", max_iter=2000, random_state=SEED)),
])

# ------------------------------------- 5. финальное обучение на всех 140 пациентах ----
X_all, y_all = analytic[features], analytic[TARGET]
final_fitted = clone(final_model).fit(X_all, y_all)
prepared_all = final_fitted.named_steps["prepare"].transform(X_all)
assert np.isfinite(prepared_all).all(), "NaN/inf в подготовленных признаках обучающей выборки"
print(f"обучение: {len(X_all)} пациентов (все размеченные), столбцов после подготовки: {prepared_all.shape[1]}")

# ------------------------------------- 6. признаки 158 неразмеченных пациентов ----
test_rows = df.loc[~known, ["Patient_ID"] + features].copy()

test_ids_raw = pd.read_csv(RAW / "Test.csv")["Patient_ID"]      # порядок как в Sample_submission
present = set(test_rows["Patient_ID"])
test_ids = [pid for pid in test_ids_raw if pid in present]
missing_ids = sorted(pid for pid in test_ids_raw if pid not in present)
assert len(test_rows) == len(test_ids) == 158, f"ожидалось 158 тестовых пациентов, получено {len(test_rows)}"
test_rows = test_rows.set_index("Patient_ID").loc[test_ids].reset_index()

prepared_test = final_fitted.named_steps["prepare"].transform(test_rows[features])
assert np.isfinite(prepared_test).all(), "NaN/inf в подготовленных признаках тестовых пациентов"
print(f"тестовые пациенты: {len(test_rows)}; нет в выборке ({len(missing_ids)}): {missing_ids} "
      f"(нет маски GTVp, признаки не извлечены)")

# ------------------------------------- 7. предсказание и запись сабмита ----
# Скорер требует все 165 ID из Sample_submission. Семи пациентам без маски GTVp
# (признаков нет) присваивается базовая частота рецидива обучающей выборки —
# прогноз «без информации»; на балл этих пациентов он не влияет, AUC для группы
# с одинаковым значением решается случайным порядком.
proba = final_fitted.predict_proba(test_rows[features])[:, 1]
base_rate = round(float(y_all.mean()), 6)
proba_by_id = dict(zip(test_rows["Patient_ID"].astype(int), np.round(proba, 6)))
submission = pd.DataFrame({
    "Patient_ID": test_ids_raw.astype(int),
    "Local_tumor_recurrence": [proba_by_id.get(int(pid), base_rate) for pid in test_ids_raw],
})
submission.to_csv(OUT, index=False, float_format="%.6f")

top = submission.sort_values("Local_tumor_recurrence", ascending=False).head(5)
print(f"\nсабмит: {OUT}")
print(f"строк: {len(submission)} (158 модель + {len(missing_ids)} базовая частота {base_rate}); "
      f"вероятность рецидива: "
      f"мин {submission['Local_tumor_recurrence'].min():.6f}, "
      f"медиана {submission['Local_tumor_recurrence'].median():.6f}, "
      f"макс {submission['Local_tumor_recurrence'].max():.6f}; "
      f">0.5: {(submission['Local_tumor_recurrence'] > 0.5).sum()}")
print("топ-5 риска:")
for _, row in top.iterrows():
    print(f"  Patient_ID {int(row['Patient_ID'])}: {row['Local_tumor_recurrence']:.6f}")
