#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
qPCR relative standard curve analyzer.

Public demonstration adapted from an R-to-Python qPCR workflow.
All default genes and experimental labels are fictitious.

Calculation method:
  A = target gene Quantity
  B = A / housekeeper Quantity from the same sample
  C = mean(B) in the reference group
  D = B / C, shown as mean(D) +/- SE(D)

Required packages:
  pandas, numpy, openpyxl

Optional packages for graph and PowerPoint output:
  matplotlib, python-pptx
"""

from __future__ import annotations

import argparse
import importlib.util
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence, cast


REQUIRED_IMPORTS = ("numpy", "pandas", "openpyxl")


def _python_executable_in_venv(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def _can_import_required_packages(python_executable: Path) -> bool:
    code = "import " + ", ".join(REQUIRED_IMPORTS)
    completed = subprocess.run(
        [str(python_executable), "-c", code],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return completed.returncode == 0


def _find_parent_venv_python(start_dir: Path) -> Path | None:
    for directory in [start_dir, *start_dir.parents]:
        python_executable = _python_executable_in_venv(directory / ".venv")
        if python_executable.exists():
            return python_executable
    return None


def _bootstrap_python_environment() -> None:
    missing = [name for name in REQUIRED_IMPORTS if importlib.util.find_spec(name) is None]
    if not missing:
        return

    current_python = Path(sys.executable).resolve()
    script_dir = Path(__file__).resolve().parent
    venv_python = _find_parent_venv_python(script_dir)
    if venv_python is not None and venv_python.resolve() != current_python:
        if _can_import_required_packages(venv_python):
            completed = subprocess.run([str(venv_python), str(Path(__file__).resolve()), *sys.argv[1:]], check=False)
            raise SystemExit(completed.returncode)

    missing_text = ", ".join(missing)
    raise ModuleNotFoundError(
        f"Required Python packages are missing: {missing_text}. "
        "Use the project .venv Python, or run this once in the project folder: "
        "python -m pip install numpy pandas openpyxl matplotlib python-pptx"
    )


_bootstrap_python_environment()

import numpy as np
import pandas as pd


class MissingOptionalDependency(RuntimeError):
    """Raised when an optional plotting/export dependency is unavailable."""


@dataclass
class Config:
    input_dir: Path = Path(".")
    output_dir: Path = Path("qpcr_output")
    results_sheet_name: str = "Results"
    manual_files: list[str] = field(default_factory=list)
    strict_input_file_count: bool = False
    expected_input_file_count: int = 3

    primer_catalog: list[str] = field(default_factory=lambda: ["Ref_A", "Ref_B", "Gene_A", "Gene_B"])
    housekeepers: list[str] = field(default_factory=lambda: ["Ref_A", "Ref_B"])

    reference_mode: str = "local"  # "local" or "global"
    ref_treatment: str = "Control"
    ref_cell: str = "Cell_Model"

    ct_limit: float = 35
    technical_sd_limit: float = 0.5
    include_parseable_non_unknown: bool = True

    all_plot_width: float = 13.333
    all_plot_height: float = 7.5
    single_plot_width: float = 13.333
    single_plot_height: float = 7.5
    plot_dpi: int = 300
    fixed_y_padding: float = 1.08

    stat_test_method: str = "Welch t-test"
    stat_star_p_column: str = "p_value"  # "p_value" or "p_adj_BH"
    show_ns_on_plot: bool = False
    stat_label_padding_fraction: float = 0.08
    auto_comparisons_if_planned_missing: bool = True

    create_plots: bool = True
    create_pptx: bool = True

    @property
    def primer_order(self) -> list[str]:
        return [x for x in self.primer_catalog if x not in self.housekeepers]

    @property
    def planned_comparisons(self) -> pd.DataFrame:
        return pd.DataFrame(
            [
                ("Control", "Treatment_A", "Treatment_A vs Control"),
                ("Treatment_A", "Treatment_B", "Treatment_B vs Treatment_A"),
            ],
            columns=["group1", "group2", "comparison_label"],
        )


def clean_name(value: object) -> str:
    value = "" if value is None else str(value)
    value = value.strip().lower()
    value = re.sub(r"[\s.\-]+", "_", value)
    value = re.sub(r"[^0-9A-Za-z_]+", "_", value)
    value = re.sub(r"_+", "_", value).strip("_")
    if not value:
        value = "x"
    if re.match(r"^\d", value):
        value = f"x{value}"
    return value


def clean_columns(data: pd.DataFrame) -> pd.DataFrame:
    data = data.copy()
    seen: dict[str, int] = {}
    columns: list[str] = []
    for column in data.columns:
        base = clean_name(column)
        count = seen.get(base, 0) + 1
        seen[base] = count
        columns.append(base if count == 1 else f"{base}_{count}")
    data.columns = columns
    return data


def rename_first(data: pd.DataFrame, new_name: str, candidates: Sequence[str]) -> pd.DataFrame:
    data = data.copy()
    for old_name in candidates:
        if old_name in data.columns:
            if old_name != new_name and new_name not in data.columns:
                data = data.rename(columns={old_name: new_name})
            return data
    return data


def to_numeric_qpcr(series: pd.Series) -> pd.Series:
    text = series.astype("string")
    text = text.str.replace(",", "", regex=False)
    text = text.str.replace(r"[^0-9eE+\-.]", "", regex=True)
    return pd.to_numeric(text, errors="coerce")


def as_trimmed_string(series: pd.Series) -> pd.Series:
    return series.astype("string").str.strip().astype(object).where(series.notna(), np.nan)


def normalize_sample_names(series: pd.Series) -> pd.Series:
    text = series.astype("string").str.strip()
    numbers = pd.to_numeric(text, errors="coerce")
    output = text.astype(object)
    mask = numbers.notna()
    output.loc[mask] = numbers.loc[mask].map(lambda value: f"{value:g}")
    return output.where(text.notna(), np.nan)


def geometric_mean(values: Iterable[float]) -> float:
    array = pd.to_numeric(pd.Series(list(values)), errors="coerce").dropna()
    array = array[array > 0]
    if array.empty:
        return np.nan
    return float(np.exp(np.log(array).mean()))


def safe_filename(value: object) -> str:
    text = "" if is_missing_scalar(value) else str(value)
    text = re.sub(r'[\\/:*?"<>|]', "_", text)
    return re.sub(r"\s+", "_", text)


def is_missing_scalar(value: object) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(cast(Any, value)))
    except (TypeError, ValueError):
        return False


def ordered_levels(values: Iterable[object], first_level: str | None = None) -> list[str]:
    observed: list[str] = []
    for value in values:
        if is_missing_scalar(value):
            continue
        text = str(value)
        if text == "" or text in observed:
            continue
        observed.append(text)

    if first_level is not None and first_level in observed:
        return [first_level] + [x for x in observed if x != first_level]
    return observed


def make_treatment_palette(levels: Sequence[str]) -> dict[str, str]:
    base_colors = [
        "#fbb4ae",
        "#b3cde3",
        "#ccebc5",
        "#decbe4",
        "#fed9a6",
        "#ffffcc",
        "#e5d8bd",
        "#fddaec",
        "#f2f2f2",
    ]
    if not levels:
        return {}
    if len(levels) <= len(base_colors):
        colors = base_colors[: len(levels)]
    else:
        colors = [base_colors[i % len(base_colors)] for i in range(len(levels))]
    return dict(zip(levels, colors))


def choose_planned_comparisons(cfg: Config, observed_treatment_levels: Sequence[str]) -> pd.DataFrame:
    planned = cfg.planned_comparisons.copy()
    observed = set(observed_treatment_levels)
    planned_groups = set(planned["group1"]).union(set(planned["group2"]))

    if planned_groups.issubset(observed) or not cfg.auto_comparisons_if_planned_missing:
        return planned

    fallback_rows = []
    for treatment in observed_treatment_levels:
        if treatment == cfg.ref_treatment:
            continue
        fallback_rows.append(
            {
                "group1": cfg.ref_treatment,
                "group2": treatment,
                "comparison_label": f"{treatment} effect vs {cfg.ref_treatment}",
            }
        )

    if fallback_rows:
        return pd.DataFrame(fallback_rows, columns=["group1", "group2", "comparison_label"])
    return planned


def p_to_stars(p_value: float) -> str | float:
    if pd.isna(p_value):
        return np.nan
    if p_value < 0.0001:
        return "****"
    if p_value < 0.001:
        return "***"
    if p_value < 0.01:
        return "**"
    if p_value < 0.05:
        return "*"
    return "ns"


def regularized_incomplete_beta(x: float, a: float, b: float) -> float:
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0

    def beta_continued_fraction(x_value: float, a_value: float, b_value: float) -> float:
        max_iter = 200
        eps = 3.0e-14
        tiny = 1.0e-300
        qab = a_value + b_value
        qap = a_value + 1.0
        qam = a_value - 1.0
        c = 1.0
        d = 1.0 - qab * x_value / qap
        if abs(d) < tiny:
            d = tiny
        d = 1.0 / d
        h = d

        for m in range(1, max_iter + 1):
            m2 = 2 * m
            aa = m * (b_value - m) * x_value / ((qam + m2) * (a_value + m2))
            d = 1.0 + aa * d
            if abs(d) < tiny:
                d = tiny
            c = 1.0 + aa / c
            if abs(c) < tiny:
                c = tiny
            d = 1.0 / d
            h *= d * c

            aa = -((a_value + m) * (qab + m) * x_value) / ((a_value + m2) * (qap + m2))
            d = 1.0 + aa * d
            if abs(d) < tiny:
                d = tiny
            c = 1.0 + aa / c
            if abs(c) < tiny:
                c = tiny
            d = 1.0 / d
            delta = d * c
            h *= delta
            if abs(delta - 1.0) < eps:
                break
        return h

    log_term = (
        math.lgamma(a + b)
        - math.lgamma(a)
        - math.lgamma(b)
        + a * math.log(x)
        + b * math.log1p(-x)
    )
    beta_front = math.exp(log_term)
    threshold = (a + 1.0) / (a + b + 2.0)
    if x < threshold:
        return beta_front * beta_continued_fraction(x, a, b) / a
    return 1.0 - beta_front * beta_continued_fraction(1.0 - x, b, a) / b


def student_t_cdf(t_value: float, df: float) -> float:
    if pd.isna(t_value) or pd.isna(df) or df <= 0:
        return np.nan
    x = df / (df + t_value * t_value)
    ibeta = regularized_incomplete_beta(x, df / 2.0, 0.5)
    if t_value >= 0:
        return 1.0 - 0.5 * ibeta
    return 0.5 * ibeta


def welch_ttest_pvalue(x_values: Iterable[object], y_values: Iterable[object]) -> float:
    x = pd.to_numeric(pd.Series(x_values), errors="coerce").dropna().to_numpy(dtype=float)
    y = pd.to_numeric(pd.Series(y_values), errors="coerce").dropna().to_numpy(dtype=float)
    if len(x) < 2 or len(y) < 2:
        raise ValueError("each group needs at least n = 2")

    mean_x = float(np.mean(x))
    mean_y = float(np.mean(y))
    var_x = float(np.var(x, ddof=1))
    var_y = float(np.var(y, ddof=1))
    se2 = var_x / len(x) + var_y / len(y)
    if not np.isfinite(se2) or se2 <= 0:
        raise ValueError("data are essentially constant")

    t_value = (mean_x - mean_y) / math.sqrt(se2)
    df_denominator = (var_x / len(x)) ** 2 / (len(x) - 1) + (var_y / len(y)) ** 2 / (len(y) - 1)
    if df_denominator <= 0:
        raise ValueError("could not estimate Welch degrees of freedom")
    df = se2**2 / df_denominator
    cdf = student_t_cdf(abs(t_value), df)
    if pd.isna(cdf):
        raise ValueError("could not compute t distribution probability")
    return float(max(0.0, min(1.0, 2.0 * (1.0 - cdf))))


def p_adjust_bh(p_values: pd.Series) -> pd.Series:
    p = pd.to_numeric(p_values, errors="coerce")
    adjusted = pd.Series(np.nan, index=p.index, dtype=float)
    valid = p.dropna()
    n = len(valid)
    if n == 0:
        return adjusted

    ordered = valid.sort_values(kind="mergesort")
    ranks = np.arange(1, n + 1, dtype=float)
    raw = ordered.to_numpy(dtype=float) * n / ranks
    raw = np.minimum(raw, 1.0)
    monotone = np.minimum.accumulate(raw[::-1])[::-1]
    adjusted.loc[ordered.index] = monotone
    return adjusted


def run_one_planned_ttest(
    data: pd.DataFrame,
    group1: str,
    group2: str,
    comparison_label: str,
    comparison_id: int,
    cfg: Config,
) -> dict[str, object]:
    treatment = data["treatment"].astype("string")
    x = pd.to_numeric(data.loc[treatment == group1, "relative_quantity"], errors="coerce").dropna()
    y = pd.to_numeric(data.loc[treatment == group2, "relative_quantity"], errors="coerce").dropna()

    n_group1 = int(len(x))
    n_group2 = int(len(y))
    mean_group1 = float(x.mean()) if n_group1 > 0 else np.nan
    mean_group2 = float(y.mean()) if n_group2 > 0 else np.nan
    sd_group1 = float(x.std(ddof=1)) if n_group1 > 1 else np.nan
    sd_group2 = float(y.std(ddof=1)) if n_group2 > 1 else np.nan
    fold_change = mean_group2 / mean_group1 if pd.notna(mean_group1) and mean_group1 != 0 else np.nan

    if n_group1 < 2 or n_group2 < 2:
        p_value = np.nan
        test_note = "Not tested: each group needs at least n = 2."
    else:
        try:
            p_value = welch_ttest_pvalue(x.to_list(), y.to_list())
            test_note = "OK"
        except Exception as exc:  # noqa: BLE001 - report the test failure in the output sheet.
            p_value = np.nan
            test_note = f"Test failed: {exc}"

    return {
        "comparison_id": comparison_id,
        "comparison_label": comparison_label,
        "group1": group1,
        "group2": group2,
        "n_group1": n_group1,
        "n_group2": n_group2,
        "mean_group1": mean_group1,
        "mean_group2": mean_group2,
        "sd_group1": sd_group1,
        "sd_group2": sd_group2,
        "fold_change_group2_vs_group1": fold_change,
        "p_value": p_value,
        "test_method": cfg.stat_test_method,
        "test_note": test_note,
    }


def excel_signature_format(path: Path) -> str | None:
    suffix = path.suffix.lower().lstrip(".")
    if suffix in {"xlsx", "xlsm", "xltx", "xltm"}:
        return "xlsx"
    if suffix == "xls":
        return "xls"

    try:
        signature = path.read_bytes()[:8]
    except OSError:
        return None

    if signature[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(path) as zf:
                if "xl/workbook.xml" in zf.namelist():
                    return "xlsx"
        except zipfile.BadZipFile:
            return None

    if signature == bytes.fromhex("d0cf11e0a1b11ae1"):
        return "xls"

    return None


def is_excel_like_file(path: Path) -> bool:
    return excel_signature_format(path) is not None


def convert_xls_to_xlsx_with_excel(path: Path) -> Path | None:
    if os.name != "nt":
        return None

    output_path = Path(tempfile.mkstemp(suffix=".xlsx")[1])
    powershell_script = Path(tempfile.mkstemp(suffix=".ps1")[1])
    script_text = r"""
$src = [System.IO.Path]::GetFullPath($args[0])
$dst = [System.IO.Path]::GetFullPath($args[1])
$excel = $null
$workbook = $null
try {
  $excel = New-Object -ComObject Excel.Application
  $excel.Visible = $false
  $excel.DisplayAlerts = $false
  $workbook = $excel.Workbooks.Open($src)
  $workbook.SaveAs($dst, 51)
  $workbook.Close($false)
  $excel.Quit()
  exit 0
} catch {
  if ($workbook -ne $null) { $workbook.Close($false) | Out-Null }
  if ($excel -ne $null) { $excel.Quit() | Out-Null }
  Write-Error $_
  exit 1
}
"""
    try:
        powershell_script.write_text(script_text, encoding="utf-8")
        completed = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(powershell_script),
                str(path.resolve()),
                str(output_path.resolve()),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if completed.returncode == 0 and output_path.exists() and output_path.stat().st_size > 0:
            return output_path
        return None
    finally:
        try:
            powershell_script.unlink(missing_ok=True)
        except OSError:
            pass


def readxl_ready_path(path: Path) -> Path:
    file_format = excel_signature_format(path)
    suffix = path.suffix.lower().lstrip(".")
    if file_format is None:
        return path

    if file_format == "xlsx" and suffix not in {"xlsx", "xlsm", "xltx", "xltm"}:
        temp_path = Path(tempfile.mkstemp(suffix=".xlsx")[1])
        shutil.copy2(path, temp_path)
        return temp_path

    if file_format == "xls" and suffix != "xls":
        temp_path = Path(tempfile.mkstemp(suffix=".xls")[1])
        shutil.copy2(path, temp_path)
        return temp_path

    if file_format == "xls" and importlib.util.find_spec("xlrd") is None:
        converted_path = convert_xls_to_xlsx_with_excel(path)
        if converted_path is not None:
            return converted_path
        raise RuntimeError(
            "This file is an old .xls workbook. Python cannot read .xls with openpyxl. "
            "Automatic conversion through Microsoft Excel was not available or failed. "
            "Save the file once as .xlsx, or install xlrd with: python -m pip install xlrd"
        )

    return path


def discover_input_files(input_dir: Path) -> list[Path]:
    excluded_output_pattern = re.compile(
        r"Relative_Standard_Curve_Report|Relative_Standard_Curve_Graphs|"
        r"Analysis_Report|Calculated_Data|Summary|Check|stats|Master|Final|"
        r"All_Primers|single_primer|graph_images",
        flags=re.IGNORECASE,
    )
    files: list[Path] = []
    for path in input_dir.iterdir():
        if not path.is_file():
            continue
        if path.name.startswith("~$"):
            continue
        if excluded_output_pattern.search(path.name):
            continue
        if is_excel_like_file(path):
            files.append(path)
    return files


def read_excel_safely(path: Path, sheet: str, skip: int = 0) -> pd.DataFrame:
    try:
        return pd.read_excel(path, sheet_name=sheet, skiprows=skip, dtype=object)
    except Exception:
        return pd.DataFrame()


def standardize_columns(data: pd.DataFrame, source_file: Path) -> pd.DataFrame:
    data = clean_columns(data)
    rename_map = [
        ("sample_name", ["sample_name", "sample", "sample_id", "sampleid"]),
        ("cell", ["cell", "cell_type", "cell_line", "cell_model"]),
        ("treatment", ["treatment", "condition", "drug", "group"]),
        ("bio_rep", ["bio_rep", "biorep", "biological_replicate", "replicate", "rep"]),
        ("target_name", ["target_name", "target", "gene", "primer"]),
        ("quantity", ["quantity", "qty", "relative_quantity"]),
        ("ct", ["ct", "cq", "c_t", "ct_mean", "cq_mean", "c_t_mean", "ct_value", "cq_value"]),
        ("task", ["task"]),
    ]
    for new_name, candidates in rename_map:
        data = rename_first(data, new_name, candidates)

    if "task" not in data.columns:
        data["task"] = "UNKNOWN"
    if "sample_name" not in data.columns:
        data["sample_name"] = np.nan
    if "ct" not in data.columns:
        data["ct"] = np.nan

    data["source_file"] = source_file.name
    data["sample_name"] = normalize_sample_names(data["sample_name"])
    data["target_name"] = as_trimmed_string(data["target_name"])
    data["quantity"] = to_numeric_qpcr(data["quantity"])
    data["ct"] = to_numeric_qpcr(data["ct"])
    data["task"] = data["task"].astype("string").str.strip().str.upper().astype(object).where(data["task"].notna(), np.nan)
    return data


def parse_sample_name_if_needed(data: pd.DataFrame) -> pd.DataFrame:
    data = data.copy()
    if {"cell", "treatment", "bio_rep"}.issubset(data.columns):
        return data

    matches = data["sample_name"].astype("string").str.extract(r"(.+)\((.+)\)(\d+)", expand=True)
    data["cell"] = matches[0]
    data["treatment"] = matches[1]
    data["bio_rep"] = matches[2]
    return data


def read_one_qpcr_file(path: Path, cfg: Config) -> pd.DataFrame:
    try:
        read_path = readxl_ready_path(path)
        sheets = pd.ExcelFile(read_path).sheet_names
    except Exception as exc:  # noqa: BLE001
        return pd.DataFrame(
            {
                "source_file": [path.name],
                "read_error": [True],
                "read_error_reason": [f"Could not read workbook: {exc}"],
            }
        )

    if cfg.results_sheet_name not in sheets:
        return pd.DataFrame(
            {
                "source_file": [path.name],
                "read_error": [True],
                "read_error_reason": [f"Sheet '{cfg.results_sheet_name}' was not found"],
            }
        )

    for skip_rows in range(51):
        candidate = clean_columns(read_excel_safely(read_path, cfg.results_sheet_name, skip=skip_rows))
        if {"sample_name", "target_name", "quantity"}.issubset(candidate.columns):
            return standardize_columns(candidate, path)

    return pd.DataFrame(
        {
            "source_file": [path.name],
            "read_error": [True],
            "read_error_reason": [
                f"Sheet '{cfg.results_sheet_name}' did not contain Sample Name, Target Name, and Quantity columns"
            ],
        }
    )


def normalize_path(path: Path) -> str:
    return path.name


def unique_join(series: pd.Series) -> str:
    values = sorted(str(x) for x in series.dropna().unique())
    return ", ".join(values)


def unique_nonempty_sorted(series: pd.Series) -> list[str]:
    values = [str(x) for x in series.dropna().unique() if str(x) != ""]
    return sorted(set(values))


def excel_safe(data: pd.DataFrame) -> pd.DataFrame:
    data = data.copy()
    for column in data.columns:
        if isinstance(data[column].dtype, pd.CategoricalDtype):
            data[column] = data[column].astype(object)
    return data


def write_excel_report(sheets: dict[str, pd.DataFrame], report_path: Path) -> None:
    with pd.ExcelWriter(report_path, engine="openpyxl") as writer:
        for sheet_name, data in sheets.items():
            excel_safe(data).to_excel(writer, sheet_name=sheet_name[:31], index=False)


def require_matplotlib():
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import Patch
    except ImportError as exc:
        raise MissingOptionalDependency(
            "Graph output requires matplotlib. Install it with: pip install matplotlib"
        ) from exc
    return plt, Patch


def string_equals(series: pd.Series, value: object) -> pd.Series:
    return series.astype("string") == str(value)


def numeric_max(values: Sequence[pd.Series | np.ndarray | list[float]]) -> float:
    arrays: list[np.ndarray] = []
    for value in values:
        array = pd.to_numeric(pd.Series(value), errors="coerce").dropna().to_numpy(dtype=float)
        if array.size:
            arrays.append(array[np.isfinite(array)])
    arrays = [array for array in arrays if array.size]
    if not arrays:
        return np.nan
    return float(np.max(np.concatenate(arrays)))


def y_axis_major_step(y_max: float) -> float:
    if not np.isfinite(y_max) or y_max <= 0:
        return 0.5
    if y_max <= 2.5:
        return 0.5
    if y_max <= 5:
        return 1.0
    if y_max <= 10:
        return 2.0
    if y_max <= 20:
        return 5.0
    return 10.0


def apply_y_axis_ticks(ax, y_max: float) -> None:
    if not np.isfinite(y_max) or y_max <= 0:
        y_max = 1.0
    step = y_axis_major_step(y_max)
    top_tick = math.ceil(y_max / step) * step
    ticks = np.arange(0, top_tick + step * 0.5, step)
    ax.set_yticks(ticks)


def make_relative_plot(
    summary_data: pd.DataFrame,
    point_data: pd.DataFrame,
    title: str,
    subtitle: str,
    cell_levels: Sequence[str],
    treatment_levels: Sequence[str],
    treatment_palette: dict[str, str],
    width: float,
    height: float,
    facet_ncol: int | None = None,
    y_max: float | None = None,
    facet_y_max_map: dict[str, float] | None = None,
    base_size: int = 13,
    stat_label_data: pd.DataFrame | None = None,
):
    plt, Patch = require_matplotlib()

    facet_values = ordered_levels(summary_data["target_name"])
    if not facet_values:
        facet_values = ordered_levels(point_data["target_name"])
    if not facet_values:
        facet_values = ["All"]

    n_facets = len(facet_values)
    ncol = facet_ncol or n_facets
    nrow = int(math.ceil(n_facets / ncol))
    fig, axes = plt.subplots(nrow, ncol, figsize=(width, height), squeeze=False)
    axes_flat = axes.ravel()
    rng = np.random.default_rng(12345)
    bar_width = 0.7 / max(1, len(treatment_levels))
    offsets = {
        treatment: (index - (len(treatment_levels) - 1) / 2) * bar_width
        for index, treatment in enumerate(treatment_levels)
    }

    for axis_index, facet_value in enumerate(facet_values):
        ax = axes_flat[axis_index]
        facet_summary = summary_data[string_equals(summary_data["target_name"], facet_value)].copy()
        facet_points = point_data[string_equals(point_data["target_name"], facet_value)].copy()
        if stat_label_data is not None and not stat_label_data.empty:
            facet_labels = stat_label_data[string_equals(stat_label_data["target_name"], facet_value)].copy()
        else:
            facet_labels = pd.DataFrame()

        x_positions = np.arange(len(cell_levels), dtype=float)
        plotted_values: list[np.ndarray] = []

        for treatment in treatment_levels:
            treatment_offset = offsets[treatment]
            for cell_index, cell in enumerate(cell_levels):
                rows = facet_summary[
                    string_equals(facet_summary["cell"], cell) & string_equals(facet_summary["treatment"], treatment)
                ]
                if rows.empty:
                    continue
                row = rows.iloc[0]
                mean_value = pd.to_numeric(pd.Series([row["mean_relative_quantity"]]), errors="coerce").iloc[0]
                if pd.isna(mean_value):
                    continue
                se_value = pd.to_numeric(pd.Series([row["se_relative_quantity"]]), errors="coerce").iloc[0]
                if pd.isna(se_value):
                    se_value = 0.0
                x = x_positions[cell_index] + treatment_offset
                ax.bar(
                    x,
                    mean_value,
                    width=bar_width * 0.9,
                    color=treatment_palette.get(treatment, "#cccccc"),
                    edgecolor="black",
                    linewidth=0.8,
                    alpha=0.82,
                )
                lower = mean_value - max(0.0, mean_value - se_value)
                upper = se_value
                ax.errorbar(x, mean_value, yerr=[[lower], [upper]], fmt="none", ecolor="black", capsize=3, linewidth=0.9)
                plotted_values.append(np.array([mean_value + upper], dtype=float))

            point_rows = facet_points[string_equals(facet_points["treatment"], treatment)]
            for cell_index, cell in enumerate(cell_levels):
                values = pd.to_numeric(
                    point_rows.loc[string_equals(point_rows["cell"], cell), "relative_quantity"], errors="coerce"
                ).dropna()
                if values.empty:
                    continue
                jitter = rng.uniform(-bar_width * 0.22, bar_width * 0.22, size=len(values))
                xs = x_positions[cell_index] + treatment_offset + jitter
                ax.scatter(
                    xs,
                    values.to_numpy(dtype=float),
                    s=18,
                    facecolors=treatment_palette.get(treatment, "#cccccc"),
                    edgecolors="0.25",
                    linewidths=0.5,
                    alpha=0.72,
                    zorder=3,
                )
                plotted_values.append(values.to_numpy(dtype=float))

        if not facet_labels.empty:
            for _, label_row in facet_labels.iterrows():
                cell = str(label_row["cell"])
                treatment = str(label_row["treatment"])
                if cell not in cell_levels:
                    continue
                x = x_positions[cell_levels.index(cell)] + offsets.get(treatment, 0.0)
                y = pd.to_numeric(pd.Series([label_row["y_position"]]), errors="coerce").iloc[0]
                if pd.isna(y):
                    continue
                ax.text(x, y, str(label_row["plot_label"]), ha="center", va="bottom", fontsize=base_size * 0.35)
                plotted_values.append(np.array([float(y)], dtype=float))

        ax.set_title(str(facet_value), fontsize=base_size * 0.8)
        ax.set_xticks(x_positions)
        ax.set_xticklabels(cell_levels, rotation=30, ha="right")
        ax.set_xlabel("Cell")
        ax.set_ylabel("Relative Quantity")
        ax.set_ylim(bottom=0)
        ax.grid(axis="y", color="0.88", linewidth=0.7)
        ax.set_axisbelow(True)

        facet_specific_ymax = None
        if facet_y_max_map and str(facet_value) in facet_y_max_map:
            facet_specific_ymax = facet_y_max_map[str(facet_value)]
        elif y_max is not None:
            facet_specific_ymax = y_max

        if facet_specific_ymax is not None and np.isfinite(facet_specific_ymax):
            ax.set_ylim(0, facet_specific_ymax)
            apply_y_axis_ticks(ax, facet_specific_ymax)
        else:
            local_max = numeric_max(plotted_values)
            local_y_max = local_max * 1.12 if np.isfinite(local_max) and local_max > 0 else 1
            ax.set_ylim(0, local_y_max)
            apply_y_axis_ticks(ax, local_y_max)

    for unused_axis in axes_flat[n_facets:]:
        unused_axis.axis("off")

    legend_handles = [
        Patch(facecolor=treatment_palette.get(treatment, "#cccccc"), edgecolor="black", label=treatment)
        for treatment in treatment_levels
    ]
    fig.suptitle(title, fontsize=base_size * 1.05, y=0.985)
    fig.text(0.5, 0.945, subtitle, ha="center", va="top", fontsize=base_size * 0.75)
    fig.legend(handles=legend_handles, loc="lower center", ncol=max(1, min(len(legend_handles), 6)), frameon=False)
    fig.tight_layout(rect=(0.03, 0.10, 0.98, 0.91))
    return fig


def save_figure(fig, path: Path, dpi: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=dpi, bbox_inches="tight")
    try:
        import matplotlib.pyplot as plt

        plt.close(fig)
    except ImportError:
        pass


def write_powerpoint_from_images(ppt_path: Path, image_paths: Sequence[Path], width: float, height: float) -> None:
    try:
        from pptx import Presentation
        from pptx.util import Inches
    except ImportError as exc:
        raise MissingOptionalDependency(
            "PowerPoint output requires python-pptx. Install it with: pip install python-pptx"
        ) from exc

    prs = Presentation()
    prs.slide_width = Inches(width)
    prs.slide_height = Inches(height)
    blank_layout = prs.slide_layouts[6]
    zero = Inches(0)
    for image_path in image_paths:
        if not image_path.exists():
            continue
        slide = prs.slides.add_slide(blank_layout)
        slide.shapes.add_picture(str(image_path), zero, zero, width=prs.slide_width, height=prs.slide_height)
    ppt_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(ppt_path))


def resolve_input_files(cfg: Config) -> list[Path]:
    if cfg.manual_files:
        files = []
        for file_name in cfg.manual_files:
            path = Path(file_name)
            files.append(path if path.is_absolute() else cfg.input_dir / path)
        return files
    return discover_input_files(cfg.input_dir)


def build_analysis(cfg: Config) -> dict[str, object]:
    cfg.output_dir.mkdir(parents=True, exist_ok=True)
    input_files = resolve_input_files(cfg)
    if not input_files:
        raise RuntimeError("No input Excel files found. Put qPCR files in the input directory or set manual_files.")

    if cfg.strict_input_file_count and len(input_files) != cfg.expected_input_file_count:
        found = "\n".join(path.name for path in input_files)
        raise RuntimeError(
            f"Expected exactly {cfg.expected_input_file_count} input Excel files, but found {len(input_files)}.\n"
            "This strict mode is useful when you want to prevent accidental mixing with old files. "
            "If the file count is intentional, set strict_input_file_count to False.\nFiles found:\n"
            f"{found}"
        )

    input_files_sheet = pd.DataFrame(
        {
            "file_no": range(1, len(input_files) + 1),
            "file_path": [normalize_path(path) for path in input_files],
            "file_name": [path.name for path in input_files],
            "results_sheet_used": cfg.results_sheet_name,
        }
    )

    merged_raw = pd.concat([read_one_qpcr_file(path, cfg) for path in input_files], ignore_index=True)
    if "read_error" in merged_raw.columns:
        read_error = merged_raw["read_error"].eq(True).fillna(False)
        failed_files = merged_raw.loc[read_error].copy()
        merged_raw = merged_raw.loc[~read_error].copy()
    else:
        failed_files = pd.DataFrame()

    if merged_raw.empty and not failed_files.empty:
        reasons = []
        for row in failed_files.itertuples(index=False):
            source_file = getattr(row, "source_file", "(unknown file)")
            reason = getattr(row, "read_error_reason", "(no reason reported)")
            reasons.append(f"- {source_file}: {reason}")
        raise RuntimeError(
            "No input Excel files could be read.\n"
            + "\n".join(reasons)
            + "\n\nIf these are old .xls files, either save them once as .xlsx in Excel, "
            "or install xlrd with: python -m pip install xlrd"
        )

    missing_cols = [column for column in ["target_name", "quantity"] if column not in merged_raw.columns]
    if missing_cols:
        extra = ""
        if not failed_files.empty:
            extra = "\nRead failures:\n" + "\n".join(
                f"- {row.source_file}: {row.read_error_reason}" for row in failed_files.itertuples(index=False)
            )
        raise RuntimeError(
            f"Missing required columns: {', '.join(missing_cols)}. "
            f"Check that sheet '{cfg.results_sheet_name}' has Sample Name, Target Name, and Quantity columns."
            + extra
        )

    target_rows = merged_raw[merged_raw["target_name"].notna() & (merged_raw["target_name"].astype(str) != "")]
    if target_rows.empty:
        targets_by_file = pd.DataFrame(columns=["source_file", "targets_found"])
        target_counts_by_file = pd.DataFrame(columns=["source_file", "target_name", "row_count"])
    else:
        targets_by_file = (
            target_rows.groupby("source_file", dropna=False)["target_name"]
            .agg(lambda value: ", ".join(sorted(set(str(x) for x in value.dropna()))))
            .reset_index(name="targets_found")
        )
        target_counts_by_file = (
            target_rows.groupby(["source_file", "target_name"], dropna=False)
            .size()
            .reset_index(name="row_count")
            .sort_values(["target_name", "source_file"])
            .reset_index(drop=True)
        )

    observed_targets = unique_nonempty_sorted(merged_raw["target_name"])
    unknown_observed_targets = [target for target in observed_targets if target not in cfg.primer_catalog]
    target_names_for_check = sorted(set(cfg.primer_catalog).union(observed_targets))
    target_presence_check = pd.DataFrame({"target_name": target_names_for_check})
    target_presence_check["in_primer_catalog"] = target_presence_check["target_name"].isin(cfg.primer_catalog)
    target_presence_check["observed_in_files"] = target_presence_check["target_name"].isin(observed_targets)
    target_presence_check["used_in_expression_graph"] = (
        target_presence_check["observed_in_files"] & ~target_presence_check["target_name"].isin(cfg.housekeepers)
    )
    target_presence_check["qc_note"] = np.select(
        [
            ~target_presence_check["in_primer_catalog"] & target_presence_check["observed_in_files"],
            target_presence_check["in_primer_catalog"] & ~target_presence_check["observed_in_files"],
            target_presence_check["target_name"].isin(cfg.housekeepers) & target_presence_check["observed_in_files"],
        ],
        [
            "Observed target is not in primer_catalog. Check spelling or add it to primer_catalog.",
            "Not observed this time. This is OK if the primer was not used in this experiment.",
            "Housekeeper observed; used for normalization, not graphed as target.",
        ],
        default="OK",
    )

    checked_raw = parse_sample_name_if_needed(merged_raw)
    for column in ["cell", "treatment", "bio_rep", "target_name"]:
        checked_raw[column] = as_trimmed_string(checked_raw[column])
    checked_raw["is_housekeeper"] = checked_raw["target_name"].isin(cfg.housekeepers)
    checked_raw["is_unknown"] = checked_raw["task"].astype("string").eq("UNKNOWN").fillna(False)
    checked_raw["naming_ok"] = checked_raw["cell"].notna() & checked_raw["treatment"].notna() & checked_raw["bio_rep"].notna()
    checked_raw["quantity_ok"] = checked_raw["quantity"].notna() & (checked_raw["quantity"] > 0)
    checked_raw["ct_high"] = checked_raw["ct"].notna() & (checked_raw["ct"] >= cfg.ct_limit)
    checked_raw["used_for_analysis"] = checked_raw["naming_ok"] & checked_raw["quantity_ok"] & (
        checked_raw["is_unknown"] | cfg.include_parseable_non_unknown
    )

    checked_raw["qc_note"] = np.select(
        [
            ~checked_raw["naming_ok"],
            ~checked_raw["quantity_ok"],
            ~checked_raw["is_unknown"] & cfg.include_parseable_non_unknown,
            ~checked_raw["is_unknown"],
            checked_raw["ct_high"],
        ],
        [
            "Sample name could not be parsed as Cell(Treatment)BioRep",
            "Quantity is missing, zero, or negative",
            "Task is not UNKNOWN, but parseable sample name was included",
            "Task is not UNKNOWN, excluded from analysis",
            f"Ct is >= {cfg.ct_limit:g} (QC flag only; not excluded)",
        ],
        default="OK",
    )
    qc_check_cols = [
        "source_file",
        "sample_name",
        "cell",
        "treatment",
        "bio_rep",
        "target_name",
        "task",
        "quantity",
        "ct",
        "is_housekeeper",
        "used_for_analysis",
        "qc_note",
    ]
    qc_check = checked_raw[qc_check_cols].copy()

    analysis_rows = checked_raw[checked_raw["used_for_analysis"]].copy()
    if analysis_rows.empty:
        raise RuntimeError("No UNKNOWN rows with valid sample names and Quantity values were found.")

    technical_average = (
        analysis_rows.groupby(["sample_name", "cell", "treatment", "bio_rep", "target_name"], dropna=False)
        .agg(
            source_files=("source_file", unique_join),
            quantity_mean=("quantity", "mean"),
            quantity_sd=("quantity", lambda value: value.std(ddof=1)),
            ct_mean=("ct", "mean"),
            ct_sd=("ct", lambda value: value.std(ddof=1)),
            technical_n=("quantity", "size"),
        )
        .reset_index()
    )
    technical_average["is_housekeeper"] = technical_average["target_name"].isin(cfg.housekeepers)
    technical_average["technical_ct_sd_high"] = (
        technical_average["ct_sd"].notna() & (technical_average["ct_sd"] > cfg.technical_sd_limit)
    )

    hk_rows = technical_average[technical_average["is_housekeeper"]].copy()
    if hk_rows.empty:
        housekeeper_factor = pd.DataFrame(
            columns=["sample_name", "cell", "treatment", "bio_rep", "normalization_factor", "housekeepers_found", "housekeeper_count"]
        )
    else:
        housekeeper_factor = (
            hk_rows.groupby(["sample_name", "cell", "treatment", "bio_rep"], dropna=False)
            .agg(
                normalization_factor=("quantity_mean", geometric_mean),
                housekeepers_found=("target_name", unique_join),
                housekeeper_count=("target_name", lambda value: value.dropna().nunique()),
            )
            .reset_index()
        )

    housekeeper_normalized = technical_average[~technical_average["is_housekeeper"]].copy()
    housekeeper_normalized = housekeeper_normalized.merge(
        housekeeper_factor,
        how="left",
        on=["sample_name", "cell", "treatment", "bio_rep"],
    )
    housekeeper_normalized["missing_housekeeper"] = housekeeper_normalized["normalization_factor"].isna()
    housekeeper_normalized["A_target_quantity"] = housekeeper_normalized["quantity_mean"]
    housekeeper_normalized["housekeeper_quantity"] = housekeeper_normalized["normalization_factor"]
    housekeeper_normalized["normalized_quantity"] = housekeeper_normalized["quantity_mean"] / housekeeper_normalized["normalization_factor"]

    if not housekeeper_normalized.empty and housekeeper_normalized["normalization_factor"].notna().sum() == 0:
        raise RuntimeError(
            "No housekeeper values could be matched to target samples. "
            f"Observed targets were: {', '.join(observed_targets) or '(none)'}. "
            f"At least one of these housekeepers is required: {', '.join(cfg.housekeepers)}. "
            "Check that the Ref_A/Ref_B file is in the input directory and that sample names match."
        )

    if cfg.reference_mode == "global":
        reference_rows = housekeeper_normalized[
            (housekeeper_normalized["cell"] == cfg.ref_cell) & (housekeeper_normalized["treatment"] == cfg.ref_treatment)
        ]
        reference_average = (
            reference_rows.groupby("target_name", dropna=False)
            .agg(
                reference_mean=("normalized_quantity", "mean"),
                reference_n=("normalized_quantity", lambda value: value.notna().sum()),
            )
            .reset_index()
        )
        final_relative_quantity = housekeeper_normalized.merge(reference_average, how="left", on="target_name")
    else:
        reference_rows = housekeeper_normalized[housekeeper_normalized["treatment"] == cfg.ref_treatment]
        reference_average = (
            reference_rows.groupby(["cell", "target_name"], dropna=False)
            .agg(
                reference_mean=("normalized_quantity", "mean"),
                reference_n=("normalized_quantity", lambda value: value.notna().sum()),
            )
            .reset_index()
        )
        final_relative_quantity = housekeeper_normalized.merge(reference_average, how="left", on=["cell", "target_name"])

    if reference_average.empty:
        raise RuntimeError("No reference samples were found. Check ref_treatment/ref_cell and sample names.")

    final_relative_quantity["relative_quantity"] = (
        final_relative_quantity["normalized_quantity"] / final_relative_quantity["reference_mean"]
    )
    final_relative_quantity["B_housekeeper_normalized_quantity"] = final_relative_quantity["normalized_quantity"]
    final_relative_quantity["C_reference_group_average"] = final_relative_quantity["reference_mean"]
    final_relative_quantity["D_relative_quantity"] = final_relative_quantity["relative_quantity"]
    final_relative_quantity["reference_mode"] = cfg.reference_mode
    final_relative_quantity["reference_treatment"] = cfg.ref_treatment

    target_names = unique_nonempty_sorted(final_relative_quantity["target_name"])
    target_levels = [x for x in cfg.primer_order if x in target_names] + [x for x in target_names if x not in cfg.primer_order]
    treatment_levels = ordered_levels(final_relative_quantity["treatment"], first_level=cfg.ref_treatment)
    cell_levels = ordered_levels(final_relative_quantity["cell"])
    treatment_palette = make_treatment_palette(treatment_levels)

    final_relative_quantity["cell"] = pd.Categorical(final_relative_quantity["cell"], categories=cell_levels, ordered=True)
    final_relative_quantity["treatment"] = pd.Categorical(
        final_relative_quantity["treatment"], categories=treatment_levels, ordered=True
    )
    final_relative_quantity["target_name"] = pd.Categorical(
        final_relative_quantity["target_name"], categories=target_levels, ordered=True
    )

    summary_for_plot = (
        final_relative_quantity.groupby(["cell", "treatment", "target_name"], observed=True, dropna=False)
        .agg(
            mean_relative_quantity=("relative_quantity", "mean"),
            sd_relative_quantity=("relative_quantity", lambda value: value.std(ddof=1)),
            biological_n=("relative_quantity", lambda value: value.notna().sum()),
        )
        .reset_index()
    )
    summary_for_plot["se_relative_quantity"] = summary_for_plot["sd_relative_quantity"] / np.sqrt(
        summary_for_plot["biological_n"].replace(0, np.nan)
    )
    summary_for_plot = summary_for_plot[
        ["cell", "treatment", "target_name", "mean_relative_quantity", "se_relative_quantity", "sd_relative_quantity", "biological_n"]
    ]

    planned_comparisons = choose_planned_comparisons(cfg, treatment_levels)
    planned_comparisons["comparison_id"] = np.arange(1, len(planned_comparisons) + 1)

    test_rows: list[dict[str, object]] = []
    tmp_final = final_relative_quantity.copy()
    tmp_final["cell"] = tmp_final["cell"].astype("string")
    tmp_final["treatment"] = tmp_final["treatment"].astype("string")
    tmp_final["target_name"] = tmp_final["target_name"].astype("string")
    for (cell, target_name), group in tmp_final.groupby(["cell", "target_name"], dropna=False, sort=False):
        for _, comparison in planned_comparisons.iterrows():
            row = run_one_planned_ttest(
                data=group,
                group1=comparison["group1"],
                group2=comparison["group2"],
                comparison_label=comparison["comparison_label"],
                comparison_id=int(comparison["comparison_id"]),
                cfg=cfg,
            )
            row["cell"] = cell
            row["target_name"] = target_name
            test_rows.append(row)
    statistical_tests = pd.DataFrame(test_rows)
    if not statistical_tests.empty:
        first_cols = ["cell", "target_name"]
        statistical_tests = statistical_tests[first_cols + [c for c in statistical_tests.columns if c not in first_cols]]
        statistical_tests["p_adj_BH"] = p_adjust_bh(statistical_tests["p_value"])
        statistical_tests["significance_raw_p"] = statistical_tests["p_value"].map(p_to_stars)
        statistical_tests["significance_BH"] = statistical_tests["p_adj_BH"].map(p_to_stars)
        if cfg.stat_star_p_column == "p_adj_BH":
            statistical_tests["significance_for_plot"] = statistical_tests["significance_BH"]
            statistical_tests["p_used_for_plot"] = statistical_tests["p_adj_BH"]
        else:
            statistical_tests["significance_for_plot"] = statistical_tests["significance_raw_p"]
            statistical_tests["p_used_for_plot"] = statistical_tests["p_value"]

    target_cell_ymax = summary_for_plot.copy()
    target_cell_ymax["cell"] = target_cell_ymax["cell"].astype("string")
    target_cell_ymax["target_name"] = target_cell_ymax["target_name"].astype("string")
    target_cell_ymax["ymax_candidate"] = pd.to_numeric(
        target_cell_ymax["mean_relative_quantity"], errors="coerce"
    ) + pd.to_numeric(target_cell_ymax["se_relative_quantity"], errors="coerce").fillna(0)
    target_cell_ymax = (
        target_cell_ymax.groupby(["cell", "target_name"], dropna=False)["ymax_candidate"]
        .max()
        .reset_index(name="target_cell_ymax")
    )
    target_cell_ymax["target_cell_ymax"] = pd.to_numeric(target_cell_ymax["target_cell_ymax"], errors="coerce")
    finite_ymax = np.isfinite(target_cell_ymax["target_cell_ymax"].to_numpy(dtype=float, na_value=np.nan))
    target_cell_ymax.loc[~finite_ymax, "target_cell_ymax"] = 1.0

    if statistical_tests.empty:
        stat_plot_labels = pd.DataFrame(
            columns=[
                "cell",
                "treatment",
                "target_name",
                "comparison_id",
                "comparison_label",
                "group1",
                "group2",
                "p_value",
                "p_adj_BH",
                "significance_for_plot",
                "y_position",
                "plot_label",
            ]
        )
    else:
        stat_plot_labels = statistical_tests[statistical_tests["significance_for_plot"].notna()].copy()
        if not cfg.show_ns_on_plot:
            stat_plot_labels = stat_plot_labels[stat_plot_labels["significance_for_plot"] != "ns"].copy()
        stat_plot_labels = stat_plot_labels.merge(target_cell_ymax, how="left", on=["cell", "target_name"])
        stat_plot_labels["treatment"] = stat_plot_labels["group2"]
        stat_plot_labels["y_position"] = pd.to_numeric(
            stat_plot_labels["target_cell_ymax"], errors="coerce"
        ) * (
            1 + cfg.stat_label_padding_fraction * pd.to_numeric(stat_plot_labels["comparison_id"], errors="coerce")
        )
        stat_plot_labels["plot_label"] = stat_plot_labels["significance_for_plot"]
        stat_plot_labels = stat_plot_labels[
            [
                "cell",
                "treatment",
                "target_name",
                "comparison_id",
                "comparison_label",
                "group1",
                "group2",
                "p_value",
                "p_adj_BH",
                "significance_for_plot",
                "y_position",
                "plot_label",
            ]
        ]

    plot_points = final_relative_quantity
    plot_summary = summary_for_plot
    global_y_max_observed = numeric_max(
        [
            plot_summary["mean_relative_quantity"] + plot_summary["se_relative_quantity"].fillna(0),
            plot_points["relative_quantity"],
            stat_plot_labels["y_position"] if "y_position" in stat_plot_labels.columns else [],
        ]
    )
    global_y_max = global_y_max_observed * cfg.fixed_y_padding if np.isfinite(global_y_max_observed) else np.nan

    axis_settings = pd.DataFrame(
        {
            "axis_pattern": ["current_free_y", "common_fixed_y"],
            "description": [
                "Each graph/facet uses its own automatic y-axis, matching the previous output style.",
                "All graphs use the same y-axis maximum based on the largest relative expression across all primers.",
            ],
            "y_min": [0, 0],
            "y_max": [np.nan, global_y_max],
        }
    )

    ppt_path = cfg.output_dir / "qPCR_Relative_Standard_Curve_Graphs.pptx"
    plot_image_dir = cfg.output_dir / "graph_images"
    all_plot_free_path = plot_image_dir / "qPCR_All_Primers_Current_Y_Axis.png"
    all_plot_fixed_path = plot_image_dir / "qPCR_All_Primers_Common_Y_Axis.png"
    single_plot_dir = plot_image_dir / "single_primer_comparison_slides"

    actual_targets = ordered_levels(plot_summary.loc[plot_summary["biological_n"] > 0, "target_name"])
    graph_outputs = pd.concat(
        [
            pd.DataFrame(
                {
                    "output_type": ["powerpoint", "all_primers_png", "all_primers_png"],
                    "target_name": [np.nan, "All", "All"],
                    "axis_pattern": ["both", "current_free_y", "common_fixed_y"],
                    "file_path": [
                        normalize_path(ppt_path),
                        normalize_path(all_plot_free_path),
                        normalize_path(all_plot_fixed_path),
                    ],
                }
            ),
            pd.DataFrame(
                {
                    "output_type": ["single_primer_png"] * len(actual_targets),
                    "target_name": actual_targets,
                    "axis_pattern": ["current_free_y_and_common_fixed_y"] * len(actual_targets),
                    "file_path": [
                        normalize_path(single_plot_dir / f"qPCR_{safe_filename(target)}_Y_Axis_Comparison.png")
                        for target in actual_targets
                    ],
                }
            ),
        ],
        ignore_index=True,
    )

    settings_sheet = pd.DataFrame(
        {
            "setting": [
                "results_sheet_name",
                "housekeepers",
                "reference_mode",
                "ref_treatment",
                "ref_cell",
                "ct_limit",
                "technical_sd_limit",
                "include_parseable_non_unknown",
                "treatment_order",
                "cell_order",
                "primer_order_used",
                "strict_input_file_count",
                "expected_input_file_count",
                "primer_catalog",
                "observed_targets",
                "unknown_observed_targets",
                "stat_test_method",
                "stat_star_p_column",
                "show_ns_on_plot",
                "auto_comparisons_if_planned_missing",
                "planned_comparisons",
            ],
            "value": [
                cfg.results_sheet_name,
                ", ".join(cfg.housekeepers),
                cfg.reference_mode,
                cfg.ref_treatment,
                cfg.ref_cell,
                str(cfg.ct_limit),
                str(cfg.technical_sd_limit),
                str(cfg.include_parseable_non_unknown),
                ", ".join(treatment_levels),
                ", ".join(cell_levels),
                ", ".join(target_levels),
                str(cfg.strict_input_file_count),
                str(cfg.expected_input_file_count),
                ", ".join(cfg.primer_catalog),
                ", ".join(observed_targets),
                ", ".join(unknown_observed_targets),
                cfg.stat_test_method,
                cfg.stat_star_p_column,
                str(cfg.show_ns_on_plot),
                str(cfg.auto_comparisons_if_planned_missing),
                "; ".join(
                    f"{row.group1} vs / {row.group2} vs / {row.comparison_label}"
                    for row in planned_comparisons.itertuples(index=False)
                ),
            ],
        }
    )

    calculation_method = pd.DataFrame(
        {
            "step": [
                "A",
                "Ref_A",
                "B",
                "C",
                "D",
                "Graph mean",
                "Graph SE",
                "Statistical test",
                "Multiple-testing adjustment",
                "Graph stars",
            ],
            "value_name": [
                "A_target_quantity",
                "housekeeper_quantity",
                "B_housekeeper_normalized_quantity",
                "C_reference_group_average",
                "D_relative_quantity",
                "mean_relative_quantity",
                "se_relative_quantity",
                "p_value",
                "p_adj_BH",
                "significance_for_plot",
            ],
            "formula": [
                "Target gene Quantity from Results sheet",
                "Matching Ref_A Quantity from the same sample_name / cell / treatment / bio_rep",
                "A_target_quantity / housekeeper_quantity",
                "Mean of B_housekeeper_normalized_quantity in the reference group; default is each Cell's Control group",
                "B_housekeeper_normalized_quantity / C_reference_group_average",
                "Mean of D_relative_quantity within each cell / treatment / target_name group",
                "sd(D_relative_quantity) / sqrt(number of non-NA biological replicates)",
                "Welch t-test for each planned comparison within each cell / target_name",
                "Benjamini-Hochberg FDR adjustment across all planned tests in this run",
                "Stars are based on stat_star_p_column: ns >= 0.05, * < 0.05, ** < 0.01, *** < 0.001, **** < 0.0001",
            ],
        }
    )

    sheets = {
        "0_Calculation_Method": calculation_method,
        "0_Settings": settings_sheet,
        "0_Input_Files": input_files_sheet,
        "1_Merged_Raw_Data": merged_raw,
        "1A_Targets_By_File": targets_by_file,
        "1B_Target_Counts_By_File": target_counts_by_file,
        "1C_Target_Presence_Check": target_presence_check,
        "2_QC_Check": qc_check,
        "3_Technical_Average": technical_average,
        "4_Housekeeper_Factor": housekeeper_factor,
        "5_Housekeeper_Normalized": housekeeper_normalized,
        "6_Reference_Average": reference_average,
        "7_Final_Relative_Quantity": final_relative_quantity,
        "8_Summary_For_Graph": summary_for_plot,
        "8A_Statistical_Tests": statistical_tests,
        "8B_Stat_Plot_Labels": stat_plot_labels,
        "9_Axis_Settings": axis_settings,
        "10_Graph_Outputs": graph_outputs,
        "11_Failed_Read_Files": failed_files,
    }

    return {
        "sheets": sheets,
        "report_path": cfg.output_dir / "qPCR_Relative_Standard_Curve_Report.xlsx",
        "ppt_path": ppt_path,
        "plot_image_dir": plot_image_dir,
        "all_plot_free_path": all_plot_free_path,
        "all_plot_fixed_path": all_plot_fixed_path,
        "single_plot_dir": single_plot_dir,
        "actual_targets": actual_targets,
        "plot_summary": plot_summary,
        "plot_points": plot_points,
        "stat_plot_labels": stat_plot_labels,
        "global_y_max": global_y_max,
        "reference_label": (
            f"Reference: {cfg.ref_cell} {cfg.ref_treatment}"
            if cfg.reference_mode == "global"
            else f"Reference: each cell's {cfg.ref_treatment}"
        ),
        "cell_levels": cell_levels,
        "treatment_levels": treatment_levels,
        "treatment_palette": treatment_palette,
    }


def create_graph_outputs(results: dict[str, object], cfg: Config) -> list[Path]:
    plot_image_dir = cast(Path, results["plot_image_dir"])
    single_plot_dir = cast(Path, results["single_plot_dir"])
    plot_image_dir.mkdir(parents=True, exist_ok=True)
    single_plot_dir.mkdir(parents=True, exist_ok=True)

    plot_summary = cast(pd.DataFrame, results["plot_summary"])
    plot_points = cast(pd.DataFrame, results["plot_points"])
    stat_plot_labels = cast(pd.DataFrame, results["stat_plot_labels"])

    cell_levels = cast(list[str], results["cell_levels"])
    treatment_levels = cast(list[str], results["treatment_levels"])
    treatment_palette = cast(dict[str, str], results["treatment_palette"])
    reference_label = str(results["reference_label"])
    global_y_max_series = pd.to_numeric(pd.Series([results["global_y_max"]]), errors="coerce")
    global_y_max_value = global_y_max_series.iloc[0]
    global_y_max = float(global_y_max_value) if not is_missing_scalar(global_y_max_value) else np.nan
    all_plot_free_path = cast(Path, results["all_plot_free_path"])
    all_plot_fixed_path = cast(Path, results["all_plot_fixed_path"])
    actual_targets = cast(list[str], results["actual_targets"])

    plot_all_primers_free = make_relative_plot(
        summary_data=plot_summary,
        point_data=plot_points,
        title="All Primers - Current Y-Axis",
        subtitle=reference_label,
        cell_levels=cell_levels,
        treatment_levels=treatment_levels,
        treatment_palette=treatment_palette,
        width=cfg.all_plot_width,
        height=cfg.all_plot_height,
        facet_ncol=3,
        base_size=12,
        stat_label_data=stat_plot_labels,
    )
    save_figure(plot_all_primers_free, all_plot_free_path, cfg.plot_dpi)

    plot_all_primers_fixed = make_relative_plot(
        summary_data=plot_summary,
        point_data=plot_points,
        title="All Primers - Common Y-Axis",
        subtitle=f"{reference_label} | Y-axis max is shared across all primers",
        cell_levels=cell_levels,
        treatment_levels=treatment_levels,
        treatment_palette=treatment_palette,
        width=cfg.all_plot_width,
        height=cfg.all_plot_height,
        facet_ncol=3,
        y_max=global_y_max,
        base_size=12,
        stat_label_data=stat_plot_labels,
    )
    save_figure(plot_all_primers_fixed, all_plot_fixed_path, cfg.plot_dpi)

    single_plot_paths: list[Path] = []
    axis_mode_levels = ["Current y-axis", "Common y-axis"]
    for target in actual_targets:
        single_summary = plot_summary[string_equals(plot_summary["target_name"], target)].copy()
        single_points = plot_points[string_equals(plot_points["target_name"], target)].copy()
        single_stat_labels = stat_plot_labels[string_equals(stat_plot_labels["target_name"], target)].copy()

        single_summary_modes = pd.concat(
            [
                single_summary.assign(target_name=axis_mode_levels[0]),
                single_summary.assign(target_name=axis_mode_levels[1]),
            ],
            ignore_index=True,
        )
        single_points_modes = pd.concat(
            [
                single_points.assign(target_name=axis_mode_levels[0]),
                single_points.assign(target_name=axis_mode_levels[1]),
            ],
            ignore_index=True,
        )
        if not single_stat_labels.empty:
            single_stat_labels_modes = pd.concat(
                [
                    single_stat_labels.assign(target_name=axis_mode_levels[0]),
                    single_stat_labels.assign(target_name=axis_mode_levels[1]),
                ],
                ignore_index=True,
            )
        else:
            single_stat_labels_modes = single_stat_labels

        single_plot = make_relative_plot(
            summary_data=single_summary_modes,
            point_data=single_points_modes,
            title=f"{target} - Y-Axis Comparison",
            subtitle=f"{reference_label} | Left: current scale, Right: common scale",
            cell_levels=cell_levels,
            treatment_levels=treatment_levels,
            treatment_palette=treatment_palette,
            width=cfg.single_plot_width,
            height=cfg.single_plot_height,
            facet_ncol=2,
            facet_y_max_map={axis_mode_levels[1]: global_y_max},
            base_size=13,
            stat_label_data=single_stat_labels_modes,
        )
        single_plot_path = single_plot_dir / f"qPCR_{safe_filename(target)}_Y_Axis_Comparison.png"
        save_figure(single_plot, single_plot_path, cfg.plot_dpi)
        single_plot_paths.append(single_plot_path)

    return single_plot_paths


def parse_args() -> Config:
    parser = argparse.ArgumentParser(description="Analyze qPCR relative standard curve Excel output files.")
    parser.add_argument("--input-dir", default=None, help="Directory containing qPCR Excel files. Default: current directory.")
    parser.add_argument("--output-dir", default=None, help="Output directory. Default: qpcr_output.")
    parser.add_argument("--manual-file", action="append", default=None, help="Specific Excel file to read. Repeat as needed.")
    parser.add_argument("--reference-mode", choices=["local", "global"], default=None)
    parser.add_argument("--ref-treatment", default=None)
    parser.add_argument("--ref-cell", default=None)
    parser.add_argument("--strict-input-file-count", action="store_true")
    parser.add_argument("--expected-input-file-count", type=int, default=None)
    parser.add_argument("--no-plots", action="store_true", help="Write only the Excel report.")
    parser.add_argument("--no-pptx", action="store_true", help="Skip PowerPoint output.")
    args = parser.parse_args()

    cfg = Config()
    if args.input_dir:
        cfg.input_dir = Path(args.input_dir)
    if args.output_dir:
        cfg.output_dir = Path(args.output_dir)
    if args.manual_file:
        cfg.manual_files = args.manual_file
    if args.reference_mode:
        cfg.reference_mode = args.reference_mode
    if args.ref_treatment:
        cfg.ref_treatment = args.ref_treatment
    if args.ref_cell:
        cfg.ref_cell = args.ref_cell
    if args.strict_input_file_count:
        cfg.strict_input_file_count = True
    if args.expected_input_file_count is not None:
        cfg.expected_input_file_count = args.expected_input_file_count
    if args.no_plots:
        cfg.create_plots = False
        cfg.create_pptx = False
    if args.no_pptx:
        cfg.create_pptx = False
    return cfg


def main() -> None:
    cfg = parse_args()
    results = build_analysis(cfg)
    report_path = cast(Path, results["report_path"])
    sheets = cast(dict[str, pd.DataFrame], results["sheets"])
    write_excel_report(sheets, report_path)

    single_plot_paths: list[Path] = []
    if cfg.create_plots:
        try:
            single_plot_paths = create_graph_outputs(results, cfg)
        except MissingOptionalDependency as exc:
            print(f"Graph output skipped: {exc}")

    if cfg.create_pptx:
        image_paths = [
            cast(Path, results["all_plot_free_path"]),
            cast(Path, results["all_plot_fixed_path"]),
        ] + single_plot_paths
        image_paths = [path for path in image_paths if isinstance(path, Path) and path.exists()]
        if image_paths:
            try:
                write_powerpoint_from_images(
                    ppt_path=cast(Path, results["ppt_path"]),
                    image_paths=image_paths,
                    width=cfg.all_plot_width,
                    height=cfg.all_plot_height,
                )
            except MissingOptionalDependency as exc:
                print(f"PowerPoint output skipped: {exc}")

    print("Analysis complete.")
    print(f"Excel report: {normalize_path(report_path)}")
    ppt_path = cast(Path, results["ppt_path"])
    plot_image_dir = cast(Path, results["plot_image_dir"])
    if isinstance(ppt_path, Path) and ppt_path.exists():
        print(f"PowerPoint graphs: {normalize_path(ppt_path)}")
    else:
        print("PowerPoint graphs: not created")
    if isinstance(plot_image_dir, Path) and plot_image_dir.exists():
        print(f"Graph images: {normalize_path(plot_image_dir)}")
    else:
        print("Graph images: not created")


if __name__ == "__main__":
    main()
