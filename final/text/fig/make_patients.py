#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Рисунок с примерами аксиальных срезов КТ из набора MICCAI 2016 (MD Anderson).

Для четырёх пациентов выборки моделирования берётся аксиальный срез с
наибольшей площадью первичной опухоли (GTVp), окно 40/400 HU, контуры
GTVp (красный) и GTVn (голубой). Результат: fig/patients.png рядом со
скриптом. Запуск: ../.venv/bin/python make_patients.py
"""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
from matplotlib import font_manager
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import SimpleITK as sitk

_LM = "/usr/local/texlive/2025/texmf-dist/fonts/opentype/public/cm-unicode/cmunrm.otf"
font_manager.fontManager.addfont(_LM)           # Computer Modern Unicode (кириллица есть)
plt.rcParams["font.family"] = "CMU Serif"

HERE = Path(__file__).resolve().parent          # final/text/fig
FINAL = HERE.parent.parent                      # final
RAW = Path("/Users/a1pha/oropharynx_cancer_data") / "Training"
analytic = pd.read_csv(FINAL / "analytic_table.csv")

# два пациента с рецидивом и два без, оба с маской GTVn, по возрастанию номера
_ids = sorted(int(p.name.split("_")[1]) for p in RAW.glob("Case_*")
              if (p / "GTVn.nii.gz").exists())
_labeled = set(analytic["Patient_ID"])
_rec = [i for i in _ids if i in _labeled
        and int(analytic.loc[analytic["Patient_ID"] == i, "Target_local_recurrence"].iloc[0]) == 1][:2]
_norec = [i for i in _ids if i in _labeled
          and int(analytic.loc[analytic["Patient_ID"] == i, "Target_local_recurrence"].iloc[0]) == 0][:2]
PATIENTS = sorted(_rec + _norec)                # два с рецидивом и два без
WW, WL = 400.0, 40.0                            # ширина и уровень окна HU

fig, axes = plt.subplots(1, len(PATIENTS), figsize=(12.4, 3.5))
for ax, pid in zip(axes, PATIENTS):
    folder = RAW / f"Case_{pid}"
    ct = sitk.GetArrayFromImage(sitk.ReadImage(str(folder / "CT.nii.gz")))
    gtv_p = sitk.GetArrayFromImage(sitk.ReadImage(str(folder / "GTVp.nii.gz"))) > 0
    gtv_n_path = folder / "GTVn.nii.gz"
    gtv_n = sitk.GetArrayFromImage(sitk.ReadImage(str(gtv_n_path))) > 0 if gtv_n_path.exists() else np.zeros_like(gtv_p)
    k = int(np.argmax(gtv_p.sum(axis=(1, 2))))  # срез с наибольшей площадью GTVp
    sl, p, n = ct[k], gtv_p[k], gtv_n[k]
    ax.imshow(sl, cmap="gray", vmin=WL - WW / 2, vmax=WL + WW / 2)
    ax.contour(p, levels=[0.5], colors="#d62728", linewidths=1.4)
    if n.any():
        ax.contour(n, levels=[0.5], colors="#17becf", linewidths=1.4)
    fold = "обучающая" if pid in set(analytic["Patient_ID"]) else "тестовая"
    rec = int(analytic.loc[analytic["Patient_ID"] == pid, "Target_local_recurrence"].iloc[0])
    ax.set_title(f"Пациент {pid}, {fold}\nисход: {'рецидив' if rec == 1 else 'без рецидива'}", fontsize=13)
    ax.set_axis_off()
fig.tight_layout(pad=0.4)
fig.savefig(HERE / "patients.png", dpi=200, bbox_inches="tight")
print("готово:", HERE / "patients.png")
