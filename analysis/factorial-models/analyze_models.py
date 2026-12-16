#!/usr/bin/env python3
"""Compare equivalence judgments and test sets across students and executions.

Reads scripts/slms.txt, every complete factorial-<model> directory under
programs/<student>/exec-XX/, the hand classification of equivalent mutants,
and each student's hardware-configuration.txt. Averages each model across
the executions that exist, and compares those results with the machines.
Writes CSV tables, TikZ figures, and report.tex.
"""

from __future__ import annotations

import argparse
import csv
import math
import re
import statistics
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
Z95 = 1.959963984540054

SEED_REPORT = "FACTORIAL_20261120-201401.lst"
SCORE_RE = re.compile(r"MUTATION SCORE:\s*([0-9.]+)")
COUNT_RE = {
    "total": re.compile(r"TOTAL MUTANTS:\s*(\d+)"),
    "anomalous": re.compile(r"ANOMALOUS MUTANTS:\s*(\d+)"),
    "alive": re.compile(r"ALIVE MUTANTS:\s*(\d+)"),
    "equivalent_proteum": re.compile(r"EQUIVALENT MUTANTS:\s*(\d+)"),
}


def latex_escape(text: str) -> str:
    return (
        str(text)
        .replace("\\", "\\textbackslash{}")
        .replace("&", "\\&")
        .replace("%", "\\%")
        .replace("_", "\\_")
        .replace("#", "\\#")
    )


def parse_models(path: Path) -> list[dict[str, str]]:
    """One model per line: provider, model, reasoning. A repeated provider column is ignored."""
    models = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        text = line.split("#", 1)[0].strip()
        if not text:
            continue
        fields = [field.strip() for field in text.split(",") if field.strip()]
        if fields and fields[-1].lower() in {"true", "false"}:
            fields = fields[:-1]
        if len(fields) >= 3 and fields[1] == fields[0]:
            fields = [fields[0], *fields[2:]]
        if len(fields) < 2:
            raise SystemExit(f"{path}:{line_number} needs a provider and a model")
        provider = fields[0]
        model = fields[1]
        models.append({"provider": provider, "model": model, "order": str(len(models) + 1)})
    if not models:
        raise SystemExit(f"No models in {path}")
    return models


def slug(model: str) -> str:
    return model.replace("/", "-").replace(":", "-")


def find_program(programs: Path, provider: str, model: str) -> Path | None:
    names = [
        f"factorial-{slug(model)}",
        f"factorial-{slug(model.split('/')[-1])}",
        f"factorial-{provider}-{slug(model)}",
    ]
    for name in names:
        path = programs / name
        if path.is_dir():
            return path
    return None


def find_csv(program: Path, provider: str, model: str) -> Path:
    result = program / "result"
    stem = f"{provider}__{model.replace('/', '__').replace(':', '-')}"
    direct = result / f"{stem}.csv"
    if direct.is_file():
        return direct
    matches = [
        path
        for path in result.glob("*.csv")
        if path.name != "FACTORIAL-mutant-status.csv" and slug(model.split("/")[-1]) in path.name
    ]
    if len(matches) == 1:
        return matches[0]
    return None


def latest_report(program: Path) -> Path | None:
    reports = sorted(path for path in program.glob("FACTORIAL_*.lst") if path.name != SEED_REPORT)
    if not reports:
        return None
    return reports[-1]


def parse_report(path: Path) -> dict[str, float]:
    text = path.read_text(encoding="utf-8", errors="replace")
    score = SCORE_RE.search(text)
    if not score:
        raise SystemExit(f"No mutation score in {path}")
    values: dict[str, float] = {"mutation_score": float(score.group(1))}
    for key, pattern in COUNT_RE.items():
        found = pattern.search(text)
        if not found:
            raise SystemExit(f"No {key} count in {path}")
        values[key] = int(found.group(1))
    return values


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def load_hand(path: Path) -> dict[int, str]:
    status = {}
    for row in read_csv_rows(path):
        status[int(row["mutant_number"])] = row["status"].strip().lower()
    if not status:
        raise SystemExit(f"Hand classification is empty: {path}")
    return status


def normalize_input(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def unique_tests(program: Path) -> list[dict[str, str]]:
    testset = program / "testset"
    numbered: dict[int, dict[str, str]] = {}
    if testset.is_dir():
        for path in sorted(testset.glob("*.tes")):
            match = re.fullmatch(r"(input|tec)(\d+)\.tes", path.name)
            if not match:
                continue
            kind, number = match.group(1), int(match.group(2))
            slot = numbered.setdefault(number, {"command": "", "keyboard": ""})
            field = "command" if kind == "input" else "keyboard"
            slot[field] = normalize_input(path.read_text(encoding="utf-8"))
    seen: set[tuple[str, str]] = set()
    unique = []
    for number in sorted(numbered):
        command = numbered[number]["command"]
        keyboard = numbered[number]["keyboard"]
        if not command and not keyboard:
            continue
        key = (command, keyboard)
        if key in seen:
            continue
        seen.add(key)
        unique.append({"test_number": str(number), "command": command, "keyboard": keyboard})
    return unique


def wilson(successes: int, total: int) -> tuple[float, float, float]:
    """Point estimate and 95% Wilson interval. Undefined when total is zero."""
    if total <= 0:
        return (math.nan, math.nan, math.nan)
    proportion = successes / total
    denom = 1 + Z95**2 / total
    center = (proportion + Z95**2 / (2 * total)) / denom
    margin = Z95 * math.sqrt(proportion * (1 - proportion) / total + Z95**2 / (4 * total**2)) / denom
    return proportion, max(0.0, center - margin), min(1.0, center + margin)


def rankdata(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    cursor = 0
    while cursor < len(order):
        end = cursor
        while end + 1 < len(order) and values[order[end + 1]] == values[order[cursor]]:
            end += 1
        average = (cursor + 1 + end + 1) / 2
        for index in order[cursor : end + 1]:
            ranks[index] = average
        cursor = end + 1
    return ranks


def pearson(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    den_x = math.sqrt(sum((x - mean_x) ** 2 for x in xs))
    den_y = math.sqrt(sum((y - mean_y) ** 2 for y in ys))
    if den_x == 0 or den_y == 0:
        return math.nan
    return num / (den_x * den_y)


def spearman(xs: list[float], ys: list[float]) -> float:
    return pearson(rankdata(xs), rankdata(ys))


def fmt(value: float, digits: int = 3) -> str:
    if isinstance(value, float) and math.isnan(value):
        return "NA"
    return f"{value:.{digits}f}"


def pct(value: float) -> str:
    if isinstance(value, float) and math.isnan(value):
        return "NA"
    return f"{100 * value:.1f}\\%"


def csv_cell(value) -> str:
    if isinstance(value, float):
        if math.isnan(value):
            return "NA"
        return repr(value) if abs(value) < 1e-6 else f"{value:.10g}"
    return str(value)


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: csv_cell(row.get(key, "")) for key in fields})


def format_bar_value(value: float) -> str:
    """Print an integer when the bar is a count, otherwise three decimals."""
    rounded = round(value)
    if abs(value - rounded) < 1e-9:
        return str(int(rounded))
    return f"{value:.3f}"


def bar_chart(path: Path, ylabel: str, labels: list[str], values: list[float], lows: list[float] | None, highs: list[float] | None, ymax: float | None) -> None:
    """Write a pgfplots bar chart. Optional lows and highs are Wilson bounds."""
    path.parent.mkdir(parents=True, exist_ok=True)
    kept = [
        (index, value)
        for index, value in enumerate(values)
        if not (isinstance(value, float) and math.isnan(value))
    ]
    placed = []
    for index, value in kept:
        plus = 0.0
        if highs is not None and not math.isnan(highs[index]):
            plus = max(0.0, highs[index] - value)
        placed.append((index, value, plus))
    peak = max((value + plus for _index, value, plus in placed), default=1.0)
    if ymax is None:
        axis_ymax = peak * 1.22 if peak else 1.0
    else:
        axis_ymax = max(ymax, peak) * 1.16
    lines = [
        "\\begin{tikzpicture}",
        "\\begin{axis}[",
        "  ybar,",
        "  bar width=7pt,",
        "  bar shift=0pt,",
        "  width=\\textwidth,",
        "  height=8.2cm,",
        f"  ylabel={{{ylabel}}},",
        "  xtick={" + ",".join(str(index) for index, _value, _plus in placed) + "},",
        "  xticklabels={" + ",".join(latex_escape(labels[index]) for index, _value, _plus in placed) + "},",
        "  x tick label style={rotate=90, anchor=east, font=\\scriptsize, inner sep=1pt, yshift=-4pt},",
        "  y tick label style={font=\\scriptsize},",
        "  label style={font=\\small},",
        "  ymin=0,",
        f"  ymax={axis_ymax:.6f},",
        "  enlarge x limits=0.08,",
        "  tick align=outside,",
        "  clip=false,",
        "]",
    ]
    if lows is None:
        body = " ".join(f"({index},{value:.6f})" for index, value, _plus in placed)
        lines.append("\\addplot+[bar shift=0pt] coordinates {" + body + "};")
    else:
        rows = ["x y minus plus"]
        for index, value, plus in placed:
            minus = 0.0 if math.isnan(lows[index]) else max(0.0, value - lows[index])
            rows.append(f"{index} {value:.6f} {minus:.6f} {plus:.6f}")
        lines.extend(
            [
                "\\addplot+[",
                "  bar shift=0pt,",
                "  error bars/.cd,",
                "  y dir=both,",
                "  y explicit,",
                "  error bar style={thin}",
                "] table[x=x,y=y,y error minus=minus,y error plus=plus] {",
                *rows,
                "};",
            ]
        )
    label_rows = ["x y label"]
    for index, value, plus in placed:
        label_rows.append(f"{index} {value + plus:.6f} {{{format_bar_value(value)}}}")
    lines.extend(
        [
            "\\addplot[",
            "  only marks,",
            "  mark=none,",
            "  bar shift=0pt,",
            "  forget plot,",
            "  nodes near coords,",
            "  point meta=explicit symbolic,",
            "  every node near coord/.append style={font=\\tiny, rotate=90, anchor=west, inner sep=1.5pt, yshift=5pt, fill=white, fill opacity=0.9, text opacity=1},",
            "] table[x=x,y=y,meta=label] {",
            *label_rows,
            "};",
            "\\end{axis}",
            "\\end{tikzpicture}",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def scatter_chart(path: Path, rows: list[dict]) -> None:
    coords = " ".join(f"({row['unique_tests']},{float(row['mutation_score']):.6f})" for row in rows)
    path.write_text(
        "\n".join(
            [
                "\\begin{tikzpicture}",
                "\\begin{axis}[",
                "  width=0.82\\textwidth,",
                "  height=7.2cm,",
                "  xlabel={Unique test cases},",
                "  ylabel={Mutation score},",
                "  xmin=-0.4,",
                "  ymin=0,",
                "  ymax=1,",
                "  tick align=outside,",
                "  label style={font=\\small},",
                "  tick label style={font=\\scriptsize},",
                "  only marks,",
                "  mark size=1.8pt,",
                "]",
                "\\addplot coordinates {" + coords + "};",
                "\\end{axis}",
                "\\end{tikzpicture}",
                "",
            ]
        ),
        encoding="utf-8",
    )


def mean_sd(values: list[float]) -> tuple[float, float]:
    clean = [float(value) for value in values if not (isinstance(value, float) and math.isnan(value))]
    if not clean:
        return math.nan, math.nan
    if len(clean) == 1:
        return clean[0], math.nan
    return statistics.mean(clean), statistics.stdev(clean)


def band(center: float, spread: float) -> tuple[float, float]:
    if isinstance(center, float) and math.isnan(center):
        return math.nan, math.nan
    if isinstance(spread, float) and math.isnan(spread):
        return math.nan, math.nan
    return max(0.0, center - spread), center + spread


def count_fmt(value: float) -> str:
    if isinstance(value, float) and math.isnan(value):
        return "NA"
    if abs(value - round(value)) < 1e-6:
        return str(int(round(value)))
    return f"{value:.1f}"


def seconds(value: float) -> str:
    if isinstance(value, float) and math.isnan(value):
        return "NA"
    return f"{value:.0f}"


def locate_executions(programs: Path) -> list[tuple[str, str, Path]]:
    programs = programs.resolve()
    nested = [path for path in sorted(programs.glob("up*/exec-*")) if path.is_dir()]
    if nested:
        return [(path.parent.name, path.name, path) for path in nested]
    student_execs = [path for path in sorted(programs.glob("exec-*")) if path.is_dir()]
    if student_execs:
        return [(programs.name, path.name, path) for path in student_execs]
    if any(path.is_dir() for path in programs.glob("factorial-*")):
        return [(programs.parent.name, programs.name, programs)]
    raise SystemExit(f"No executions under {programs}")


def parse_hardware(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    cpu = ""
    model_name = re.search(r"Model name:\s*(.+)", text)
    if model_name:
        cpu = model_name.group(1).strip()
    else:
        processor = re.search(r"1\) Processor\s*\n(.+)", text)
        if processor:
            cpu = processor.group(1).strip()
    memory = ""
    docker = re.search(
        r"([\d.]+\s*GB) installed.*?Docker Desktop WSL2 VM:\s*([\d.]+\s*GiB)",
        text,
        re.S,
    )
    if docker:
        memory = f"{docker.group(1)} host; {docker.group(2)} Docker VM"
    else:
        mem = re.search(r"Mem:\s+(\S+)", text)
        if mem:
            memory = mem.group(1)
    system = ""
    description = re.search(r"Description:\s*(.+)", text)
    if description:
        system = description.group(1).strip()
        kernel = re.search(r"Kernel version\s*\n+\s*(\S+)", text)
        if kernel:
            system = f"{system}, kernel {kernel.group(1)}"
    else:
        windows = re.search(r"(Microsoft Windows[^\n]*)", text)
        if windows:
            system = windows.group(1).strip()
            wsl = re.search(r"(?m)^WSL2[^\n]*", text)
            if wsl:
                system = f"{system}; {wsl.group(0).strip()}"
    gpu = ""
    card = re.search(r"(NVIDIA GeForce RTX[^,\n]*)", text)
    if card:
        gpu = card.group(1).strip()
    dedicated = re.search(r"Dedicated video memory:\s*(\d+\s*MB)", text)
    if dedicated:
        vram = dedicated.group(1)
    else:
        listed = re.search(r"NVIDIA GeForce RTX[^,\n]*,\s*(\d+\s*MiB)", text)
        vram = listed.group(1) if listed else ""
    if gpu and vram:
        gpu = f"{gpu}, {vram}"
    return {"cpu": cpu, "memory": memory, "gpu": gpu, "os": system, "present": "yes"}


def load_machines(students: list[str]) -> list[dict[str, str]]:
    machines = []
    for student in students:
        path = ROOT / "programs" / student / "hardware-configuration.txt"
        if path.is_file():
            info = parse_hardware(path)
            info["path"] = str(path.relative_to(ROOT))
        else:
            info = {"cpu": "", "memory": "", "gpu": "", "os": "", "present": "no", "path": ""}
        info["student"] = student
        machines.append(info)
    return machines


def total_time(rows: list[dict[str, str]]) -> float:
    if not rows or "time_spent" not in rows[0]:
        return math.nan
    total = 0.0
    seen = False
    for row in rows:
        text = (row.get("time_spent") or "").strip()
        if not text:
            continue
        total += float(text)
        seen = True
    return total if seen else math.nan


def scatter_by_student(path: Path, runs: list[dict]) -> None:
    students = sorted({run["student"] for run in runs})
    marks = ["*", "square*", "triangle*", "diamond*", "pentagon*"]
    lines = [
        "\\begin{tikzpicture}",
        "\\begin{axis}[",
        "  width=0.82\\textwidth,",
        "  height=7.2cm,",
        "  xlabel={Unique test cases},",
        "  ylabel={Mutation score},",
        "  xmin=-0.4,",
        "  ymin=0,",
        "  ymax=1,",
        "  tick align=outside,",
        "  label style={font=\\small},",
        "  tick label style={font=\\scriptsize},",
        "  legend style={font=\\scriptsize, at={(0.02,0.98)}, anchor=north west},",
        "  legend cell align={left},",
        "]",
    ]
    for index, student in enumerate(students):
        chosen = [run for run in runs if run["student"] == student]
        coords = " ".join(
            f"({run['unique_tests']},{float(run['mutation_score']):.6f})" for run in chosen
        )
        mark = marks[index % len(marks)]
        lines.append(
            f"\\addplot+[only marks, mark={mark}, mark size=1.8pt] coordinates {{{coords}}};"
        )
        lines.append(f"\\addlegendentry{{{latex_escape(student)}}}")
    lines.extend(["\\end{axis}", "\\end{tikzpicture}", ""])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def table_tex(rows: list[dict]) -> str:
    lines = [
        "\\begin{tabular}{@{}llrrrrrrrr@{}}",
        "\\toprule",
        "Provider & Model & Runs & Sugg. & Rate & TP & FP & Prec. & Score & Tests \\\\",
        "\\midrule",
    ]
    for row in rows:
        lines.append(
            " & ".join(
                [
                    latex_escape(row["provider"]),
                    latex_escape(row["label"]),
                    str(row["n_runs"]),
                    count_fmt(row["suggestions"]),
                    pct(row["suggestion_rate"]),
                    count_fmt(row["true_positive"]),
                    count_fmt(row["false_positive"]),
                    pct(row["precision"]),
                    fmt(row["mutation_score"], 3),
                    count_fmt(row["unique_tests"]),
                ]
            )
            + " \\\\"
        )
    lines.extend(["\\bottomrule", "\\end{tabular}"])
    return "\n".join(lines)


def machines_tex(machines: list[dict]) -> str:
    lines = [
        "\\begin{tabular}{@{}lp{3.4cm}p{3.2cm}p{3.6cm}p{3.4cm}@{}}",
        "\\toprule",
        "Student & Processor & Memory & Video & System \\\\",
        "\\midrule",
    ]
    for machine in machines:
        if machine["present"] == "yes":
            cells = [machine["cpu"], machine["memory"], machine["gpu"], machine["os"]]
        else:
            cells = ["hardware file absent", "", "", ""]
        lines.append(
            " & ".join([latex_escape(machine["student"]), *[latex_escape(cell) for cell in cells]])
            + " \\\\"
        )
    lines.extend(["\\bottomrule", "\\end{tabular}"])
    return "\n".join(lines)


def time_tex(ratios: list[dict]) -> str:
    lines = [
        "\\begin{tabular}{@{}lrlrlr@{}}",
        "\\toprule",
        "Model & Faster student & Fast (s) & Slower student & Slow (s) & Ratio \\\\",
        "\\midrule",
    ]
    for row in ratios:
        lines.append(
            " & ".join(
                [
                    latex_escape(row["label"]),
                    latex_escape(row["fast_student"]),
                    seconds(row["fast_mean"]),
                    latex_escape(row["slow_student"]),
                    seconds(row["slow_mean"]),
                    f"{row['ratio']:.1f}",
                ]
            )
            + " \\\\"
        )
    lines.extend(["\\bottomrule", "\\end{tabular}"])
    return "\n".join(lines)


def gap_tex(gaps: list[dict]) -> str:
    lines = [
        "\\begin{tabular}{@{}lrrrr@{}}",
        "\\toprule",
        "Model & Other student & Score & Repeated range & Tests \\\\",
        "\\midrule",
    ]
    for gap in gaps:
        lines.append(
            " & ".join(
                [
                    latex_escape(gap["label"]),
                    latex_escape(gap["student"]),
                    fmt(gap["other_mean"]),
                    f"{fmt(gap['ref_min'])}--{fmt(gap['ref_max'])}",
                    f"{count_fmt(gap['other_tests'])} / {count_fmt(gap['ref_tests'])}",
                ]
            )
            + " \\\\"
        )
    lines.extend(["\\bottomrule", "\\end{tabular}"])
    return "\n".join(lines)


def model_phrase(row: dict) -> str:
    return f"{latex_escape(row['label'])} ({latex_escape(row['provider'])})"


def spread_phrase(value: float, spread: float, as_percent: bool) -> str:
    shown = pct(value) if as_percent else fmt(value)
    if isinstance(spread, float) and math.isnan(spread):
        return shown
    if abs(spread) < 5e-4:
        return f"{shown} (the same value on every execution)"
    extra = pct(spread) if as_percent else fmt(spread)
    return f"{shown} (sample standard deviation {extra})"


def write_report(
    path: Path,
    rows: list[dict],
    runs: list[dict],
    hand_equivalent: list[int],
    judged_hand: list[int],
    removed_hand: list[int],
    rho: float,
    rho_within: float,
    n_exec_rho: int,
    machines: list[dict],
    gaps: list[dict],
    ratios: list[dict],
    time_by_student: list[dict],
    executions: list[tuple[str, str, Path]],
    models: list[dict],
    incomplete: list[str],
) -> None:
    single = all(row["n_runs"] == 1 for row in rows)
    by_score = sorted(rows, key=lambda row: (-row["mutation_score"], row["label"]))
    defined = [row for row in rows if not math.isnan(row["precision"])]
    by_precision = sorted(defined, key=lambda row: (-row["precision"], -row["true_positive"], row["label"]))
    by_suggestions = max(rows, key=lambda row: (row["suggestions"], row["label"]))
    fewest = min(rows, key=lambda row: (row["suggestions"], row["label"]))
    best_score = by_score[0]
    lowest_score = by_score[-1]
    most_tests = max(rows, key=lambda row: (row["unique_tests"], row["label"]))
    undefined = [row["label"] for row in rows if math.isnan(row["precision"])]
    ollama_n = sum(1 for spec in models if spec["provider"] == "ollama")
    openrouter = [spec for spec in models if spec["provider"] == "openrouter"]
    openrouter_names = ", ".join(latex_escape(spec["model"]) for spec in openrouter)
    judged_counts = sorted({int(run["judged"]) for run in runs})
    if len(judged_counts) == 1:
        judged_sentence = f"Each included execution submitted {judged_counts[0]} mutants to the model."
    else:
        listed = ", ".join(str(count) for count in judged_counts)
        judged_sentence = f"The executions submitted {listed} mutants, depending on the run."
    removed_text = ", ".join(str(item) for item in removed_hand) if removed_hand else "none"
    students = []
    for student, _exec_name, _path in executions:
        if student not in students:
            students.append(student)
    n_exec = len(executions)
    done = {(run["student"], run["exec"], run["model"]) for run in runs}
    coverage = []
    for student in students:
        execs = [exec_name for owner, exec_name, _path in executions if owner == student]
        counts = ", ".join(
            f"{exec_name} ({sum(1 for run in runs if run['student'] == student and run['exec'] == exec_name)} models)"
            for exec_name in execs
        )
        absent = [
            spec["model"].split("/")[-1]
            for spec in models
            if all((student, exec_name, spec["model"]) not in done for exec_name in execs)
        ]
        sentence = f"{latex_escape(student)} completed {counts}."
        if absent:
            names = ", ".join(latex_escape(name) for name in absent)
            sentence += f" Catalog models absent from every execution in that directory: {names}."
        coverage.append(sentence)
    if incomplete:
        coverage.append(
            "Directories that contain a model folder but no finished equivalence CSV and execution report were left out: "
            + ", ".join(latex_escape(item) for item in incomplete)
            + "."
        )
    outside = [gap for gap in gaps if gap["outside"]]
    inside_n = sum(1 for gap in gaps if not gap["outside"])
    ref_students = sorted({gap["ref_student"] for gap in gaps})
    ref_name = ref_students[0] if len(ref_students) == 1 else "the student with the most executions of that model"
    if by_precision:
        best_precision = by_precision[0]
        tied = [
            row
            for row in by_precision
            if abs(row["precision"] - best_precision["precision"]) < 1e-12
        ]
        pieces = []
        for row in tied:
            if row["n_runs"] == 1:
                detail = (
                    f"{model_phrase(row)} ({count_fmt(row['true_positive'])} of "
                    f"{count_fmt(row['suggestions'])}, recall {pct(row['recall'])})"
                )
            else:
                noun = "execution" if row["precision_n"] == 1 else "executions"
                detail = (
                    f"{model_phrase(row)} (mean {count_fmt(row['true_positive'])} true positives "
                    f"out of mean {count_fmt(row['suggestions'])} suggestions, "
                    f"mean recall {pct(row['recall'])}, precision averaged over "
                    f"{row['precision_n']} {noun} that made a suggestion)"
                )
            pieces.append(detail)
        if len(tied) == 1 and tied[0]["n_runs"] == 1:
            precision_sentence = (
                f"{model_phrase(best_precision)} has the highest precision, "
                f"{pct(best_precision['precision'])}, from {count_fmt(best_precision['true_positive'])} "
                f"correct suggestions out of {count_fmt(best_precision['suggestions'])}. "
                f"Its recall on the {len(judged_hand)} judged hand-equivalent mutants is "
                f"{pct(best_precision['recall'])}."
            )
        elif len(tied) == 1:
            precision_sentence = (
                f"The highest mean precision is {pct(best_precision['precision'])}, from {pieces[0]}."
            )
        else:
            precision_sentence = (
                f"The highest mean precision is {pct(best_precision['precision'])}, shared by "
                + "; ".join(pieces)
                + "."
            )
    else:
        precision_sentence = "Every model has an undefined precision because no execution suggested an equivalent mutant."
    if len(undefined) == 1:
        undefined_sentence = (
            f" Precision is undefined for {latex_escape(undefined[0])} because that model "
            "suggested no equivalent mutant."
        )
    elif undefined:
        names = ", ".join(latex_escape(name) for name in undefined)
        undefined_sentence = (
            f" Precision is undefined for {names} because those models suggested no equivalent mutant."
        )
    else:
        undefined_sentence = ""
    if single:
        rate_caption = (
            "Suggestion rate among the mutants submitted to the model. "
            "The number on each bar is the rate. The intervals are 95\\% Wilson intervals."
        )
        count_caption = "Equivalent mutants suggested by each model. The number on each bar is the suggestion count."
        score_caption = "Proteum mutation score after executing the test set generated by each model. The number on each bar is the score."
        test_caption = "Distinct test inputs exported for each model. The number on each bar is the count."
        precision_caption = (
            "Precision of equivalent suggestions against the hand classification. "
            "The number on each bar is the precision. The intervals are 95\\% Wilson intervals. "
            "Models with no suggestions are omitted."
        )
        weight_sentence = "Each model in this report comes from one execution, so the mean is that execution's value."
        interval_sentence = (
            "The interval on a suggestion rate or a precision is a 95\\% Wilson interval."
        )
    else:
        rate_caption = (
            "Mean suggestion rate across executions. The number on each bar is the mean. "
            "The interval is a 95\\% Wilson interval when the model has one execution, "
            "and one sample standard deviation when it has more."
        )
        count_caption = (
            "Mean number of equivalent mutants suggested across executions. "
            "The number on each bar is the mean. The interval is one sample standard deviation when two or more executions exist."
        )
        score_caption = (
            "Mean Proteum mutation score across executions. The number on each bar is the mean. "
            "The interval is one sample standard deviation when two or more executions exist."
        )
        test_caption = (
            "Mean number of distinct test inputs across executions. "
            "The number on each bar is the mean. The interval is one sample standard deviation when two or more executions exist."
        )
        precision_caption = (
            "Mean precision of equivalent suggestions against the hand classification. "
            "The number on each bar is the mean. The interval is a 95\\% Wilson interval when one execution made a suggestion, "
            "and one sample standard deviation when several did. Models with no suggestions are omitted."
        )
        weight_sentence = (
            "The model mean gives every execution the same weight, so a student who repeated the execution "
            "contributes one value per repetition. A model that was run once keeps that execution's value."
        )
        interval_sentence = (
            "When a model has one execution, the interval on its suggestion rate and its precision is a 95\\% Wilson interval. "
            "When it has more than one execution, the interval drawn on the figure is one sample standard deviation around the mean."
        )
    alive_word = "mutants still alive" if best_score["n_runs"] == 1 else "mutants still alive on average"
    suggestion_span = (
        f"The models suggested between {count_fmt(fewest['suggestions'])} and "
        f"{count_fmt(by_suggestions['suggestions'])} equivalent mutants"
        + ("" if single else " on average")
        + f". {model_phrase(by_suggestions)} suggested the most, {count_fmt(by_suggestions['suggestions'])} "
        f"({pct(by_suggestions['suggestion_rate'])} of the mutants it judged). "
        f"{model_phrase(fewest)} suggested the fewest, {count_fmt(fewest['suggestions'])}."
    )
    score_span = (
        f"The {'mutation score' if single else 'mean mutation score'} ranged from "
        f"{fmt(lowest_score['mutation_score'])} to {fmt(best_score['mutation_score'])}. "
        f"The highest is {model_phrase(best_score)}, {spread_phrase(best_score['mutation_score'], best_score['mutation_score_sd'], False)}, "
        f"with {count_fmt(best_score['alive'])} {alive_word}."
    )
    time_sentence = "No execution recorded \\texttt{time\\_spent}."
    if time_by_student:
        bits = [
            f"{seconds(row['median'])} seconds on {latex_escape(row['student'])} ({row['n']} model executions)"
            for row in time_by_student
        ]
        time_sentence = "The median total \\texttt{time\\_spent} is " + "; ".join(bits) + "."
    timed_labels = {
        run["label"]
        for run in runs
        if not (isinstance(run["total_time"], float) and math.isnan(run["total_time"]))
    }
    untimed = [row["label"] for row in rows if row["label"] not in timed_labels]
    untimed_sentence = ""
    if untimed:
        untimed_sentence = (
            " These models have no \\texttt{time\\_spent} values in the collected CSV files: "
            + ", ".join(latex_escape(label) for label in untimed)
            + "."
        )
    if ratios:
        ratio_sentence = (
            f"For the {len(ratios)} models with \\texttt{{time\\_spent}} on at least two students, "
            f"the slower student mean divided by the faster student mean ranges from "
            f"{ratios[-1]['ratio']:.1f} to {ratios[0]['ratio']:.1f}. "
            "Table~\\ref{tab:time} lists that ratio. The seconds are the mean, over that student's executions, "
            "of the sum of \\texttt{time\\_spent} in the equivalence CSV."
        )
    else:
        ratio_sentence = "No model recorded \\texttt{time\\_spent} on two students, so there is no between-machine time ratio."
    if gaps:
        gap_sentence = (
            f"The repeated machine for this comparison is {latex_escape(ref_name)}. "
            f"Of {len(gaps)} student means compared with that machine's executions, {inside_n} lie inside "
            "the scores already observed there (a margin of 0.01 is allowed). "
            "The comparison uses each student's mean, so three executions on one machine count as one machine."
        )
    else:
        gap_sentence = "Every model ran on one student, so there is no between-machine score comparison."
    if outside:
        details = []
        for gap in outside:
            noun = "execution" if gap["other_n"] == 1 else "executions"
            if abs(gap["ref_max"] - gap["ref_min"]) < 5e-4:
                stayed = f"stayed at {fmt(gap['ref_min'])}"
            else:
                stayed = f"stayed between {fmt(gap['ref_min'])} and {fmt(gap['ref_max'])}"
            details.append(
                f"{latex_escape(gap['label'])} on {latex_escape(gap['student'])} scored "
                f"{fmt(gap['other_mean'])} in {gap['other_n']} {noun}, with "
                f"{count_fmt(gap['other_tests'])} unique tests. The {gap['ref_n']} executions on "
                f"{latex_escape(gap['ref_student'])} {stayed}, with a mean of "
                f"{count_fmt(gap['ref_tests'])} unique tests."
            )
        outside_sentence = (
            " The student means outside that range are in Table~\\ref{tab:gaps}. "
            "The tests column is the other student's mean unique tests, then the repeated student's. "
            + " ".join(details)
        )
    else:
        outside_sentence = ""
    wide = []
    seen_wide = set()
    for gap in gaps:
        if gap["label"] in seen_wide or gap["ref_max"] - gap["ref_min"] <= 0.05:
            continue
        seen_wide.add(gap["label"])
        wide.append(
            f"{latex_escape(gap['label'])} ({fmt(gap['ref_min'])} to {fmt(gap['ref_max'])})"
        )
    if wide:
        verb = "varies" if len(wide) == 1 else "vary"
        outside_sentence += (
            " On the repeated machine, "
            + ", ".join(wide)
            + f" already {verb} by more than 0.05 across executions, so a difference of that size on another machine stays inside the run-to-run range."
        )
    openrouter_sentence = ""
    open_rows = [row for row in rows if row["provider"] == "openrouter"]
    if open_rows and all(row["n_students"] == 1 for row in open_rows):
        hosts = sorted({row["students"] for row in open_rows})
        host = hosts[0] if len(hosts) == 1 else ", ".join(hosts)
        openrouter_sentence = (
            f" The OpenRouter models ran only in {latex_escape(host)}. "
            "Those calls leave the machine and use the provider's hardware. "
            "The local video card is the device that runs the Ollama models."
        )
    hand_caveat = (
        "The hand file includes mutants 197 and 203. Both are operator \\texttt{u-VDTR} and replace an operand "
        "with \\texttt{TRAP\\_ON\\_ZERO} applied to \\texttt{fat}. Keyboard input 42 overflows the 32-bit factorial "
        "and the original program prints 0, so that input can kill both mutants. Precision in this report follows "
        "the hand file, and a suggestion of either mutant counts as a true positive."
    )
    rho_sentence = (
        f"Across the {len(rows)} models, the Spearman rank correlation between the "
        f"{'number' if single else 'mean number'} of unique test cases and the "
        f"{'mutation score' if single else 'mean mutation score'} is {fmt(rho)}. "
        "Each model contributes one pair."
    )
    if n_exec_rho > 1 and not (isinstance(rho_within, float) and math.isnan(rho_within)):
        rho_sentence += (
            f" The mean of the Spearman correlations computed inside each execution is {fmt(rho_within)} "
            f"({n_exec_rho} executions)."
        )
    lines = [
        "\\documentclass[11pt]{article}",
        "\\usepackage[margin=1in]{geometry}",
        "\\usepackage{booktabs}",
        "\\usepackage{pgfplots}",
        "\\usepackage{siunitx}",
        "\\pgfplotsset{compat=1.17}",
        "\\usepackage[T1]{fontenc}",
        "\\usepackage{lmodern}",
        "",
        "\\title{Equivalence judgments and mutation scores\\\\for the factorial program}",
        "\\author{Generated from the collected model runs}",
        "\\date{\\today}",
        "",
        "\\begin{document}",
        "\\sloppy",
        "\\maketitle",
        "",
        "\\section{Question and data}",
        "",
        (
            f"The catalog \\texttt{{scripts/slms.txt}} lists {len(models)} models. "
            f"{ollama_n} use Ollama. {len(openrouter)} use OpenRouter: {openrouter_names}."
        ),
        "",
        (
            f"The collected data contain {len(runs)} complete model executions from {len(students)} students "
            f"and {n_exec} execution directories. A complete execution has an equivalence CSV in \\texttt{{result/}} "
            f"and a Proteum report \\texttt{{FACTORIAL\\_*.lst}} written after the test set ran. "
            f"The prepared-session report \\texttt{{{latex_escape(SEED_REPORT)}}} is left out of the score. "
            "Results live in \\texttt{programs/<student>/exec-XX/factorial-<model>}. "
            "A hardware description, when the student supplied one, is \\texttt{programs/<student>/hardware-configuration.txt}."
        ),
        "",
        " ".join(coverage) + openrouter_sentence,
        "",
        (
            f"The hand classification marks {len(hand_equivalent)} of 242 mutants equivalent: "
            f"{', '.join(str(item) for item in hand_equivalent)}. "
            f"Mutants withheld as \\texttt{{equivalent-trivial}} in every collected execution: {removed_text}. "
            f"The models could judge {len(judged_hand)} hand-equivalent mutants. "
            "Thirty further mutants are anomalous and were also withheld. "
            "A suggestion is a mutant whose model status is \\texttt{equivalent}. "
            "Statuses \\texttt{equivalent-trivial} and \\texttt{anomalous} are not model suggestions."
        ),
        "",
        (
            "The suggestion rate of one execution is its suggestions divided by the mutants that execution submitted. "
            f"{judged_sentence} "
            "Precision is the number of suggestions that are in the hand-equivalent set, divided by the number of suggestions. "
            "Recall is the fraction of the judged hand-equivalent mutants that the execution suggested. "
            "The mutation score is the value Proteum printed. It equals the mutants killed by the executed test set "
            "divided by the mutants that remain after anomalous and Proteum-equivalent mutants are removed. "
            "Unique test cases are distinct keyboard and command-line inputs in \\texttt{testset/}. "
            f"{weight_sentence} {interval_sentence} "
            "Precision averages the executions that suggested at least one equivalent mutant."
        ),
        "",
        "\\section{Equivalence suggestions}",
        "",
        (
            f"{suggestion_span} Figure~\\ref{{fig:suggestions}} shows the counts. "
            "The rate is in Table~\\ref{tab:summary} and Figure~\\ref{fig:rate}."
        ),
        "",
        "\\begin{figure}[ht]",
        "\\centering",
        "\\input{figures/suggestion-count.tex}",
        f"\\caption{{{count_caption}}}",
        "\\label{fig:suggestions}",
        "\\end{figure}",
        "",
        "\\begin{figure}[ht]",
        "\\centering",
        "\\input{figures/suggestion-rate.tex}",
        f"\\caption{{{rate_caption}}}",
        "\\label{fig:rate}",
        "\\end{figure}",
        "",
        "\\section{Precision against the hand classification}",
        "",
        precision_sentence + undefined_sentence,
        "",
        (
            "A high suggestion count is a different quantity from a high precision. "
            "A model that calls every judged mutant equivalent records a suggestion rate of 100\\% and a precision "
            "equal to the prevalence of hand-equivalent mutants in that judged set. "
            "Figure~\\ref{fig:precision} shows the defined precisions."
        ),
        "",
        "\\begin{figure}[ht]",
        "\\centering",
        "\\input{figures/precision.tex}",
        f"\\caption{{{precision_caption}}}",
        "\\label{fig:precision}",
        "\\end{figure}",
        "",
        hand_caveat,
        "",
        "\\section{Mutation score}",
        "",
        (
            f"{score_span} Figure~\\ref{{fig:score}} orders the models by that score. "
            "The score already excludes the anomalous mutants and the mutants Proteum holds as equivalent."
        ),
        "",
        "\\begin{figure}[ht]",
        "\\centering",
        "\\input{figures/mutation-score.tex}",
        f"\\caption{{{score_caption}}}",
        "\\label{fig:score}",
        "\\end{figure}",
        "",
        "\\section{Unique test cases}",
        "",
        (
            f"The exported test sets contain between {count_fmt(min(row['unique_tests'] for row in rows))} and "
            f"{count_fmt(most_tests['unique_tests'])} distinct inputs"
            + ("" if single else " on average")
            + f". {model_phrase(most_tests)} produced the largest set. "
            f"{rho_sentence} Figure~\\ref{{fig:tests}} shows the counts. Figure~\\ref{{fig:scatter}} plots the two quantities. "
            "The association is descriptive: each model contributes one pair, and the test inputs are not a random sample."
        ),
        "",
        "\\begin{figure}[ht]",
        "\\centering",
        "\\input{figures/unique-tests.tex}",
        f"\\caption{{{test_caption}}}",
        "\\label{fig:tests}",
        "\\end{figure}",
        "",
        "\\begin{figure}[ht]",
        "\\centering",
        "\\input{figures/score-vs-tests.tex}",
        "\\caption{Mutation score against the number of unique test cases. Each point is one model"
        + ("." if single else ", using the mean of its executions.")
        + "}",
        "\\label{fig:scatter}",
        "\\end{figure}",
        "",
        "\\section{Hardware}",
        "",
        (
            "Each student directory can contain \\texttt{hardware-configuration.txt}. "
            "Table~\\ref{tab:machines} records the processor, memory, video, and operating system that were written down. "
            "Figure~\\ref{fig:hardware} plots every execution, with the mark showing the student."
        ),
        "",
        "\\begin{table}[ht]",
        "\\centering",
        "\\caption{Machines recorded with the collected executions.}",
        "\\label{tab:machines}",
        "\\scriptsize",
        machines_tex(machines),
        "\\end{table}",
        "",
        "\\begin{figure}[ht]",
        "\\centering",
        "\\input{figures/score-by-student.tex}",
        "\\caption{Mutation score and unique test cases for every execution. The mark is the student directory.}",
        "\\label{fig:hardware}",
        "\\end{figure}",
        "",
        "\\subsection{Time}",
        "",
        time_sentence + untimed_sentence + " " + ratio_sentence,
        "",
    ]
    if ratios:
        lines.extend(
            [
                "\\begin{table}[ht]",
                "\\centering",
                "\\caption{Mean total \\texttt{time\\_spent} by student. The ratio is the slower mean divided by the faster mean.}",
                "\\label{tab:time}",
                "\\scriptsize",
                time_tex(ratios),
                "\\end{table}",
                "",
            ]
        )
    lines.extend(
        [
            "\\subsection{Mutation score across machines}",
            "",
            gap_sentence + outside_sentence,
            "",
        ]
    )
    if outside:
        lines.extend(
            [
                "\\begin{table}[ht]",
                "\\centering",
                "\\caption{Student mean mutation scores that fall outside the range of the repeated executions.}",
                "\\label{tab:gaps}",
                "\\scriptsize",
                gap_tex(outside),
                "\\end{table}",
                "",
            ]
        )
    lines.extend(
        [
            "\\section{Summary}",
            "",
            (
                "Table~\\ref{tab:summary} collects the quantities. Suggestions and the suggestion rate answer how many "
                "equivalent mutants each model detected. True positives, false positives, and precision answer how many "
                "of those detections match the hand classification. The mutation score is the Proteum score after the "
                "model's test set ran. Tests is the number of unique inputs in that test set. "
                + (
                    "Each row is one execution."
                    if single
                    else "Each row is the unweighted mean of the executions of that model. Runs is the number of executions in the mean. One run leaves the mean equal to that execution."
                )
            ),
            "",
            "\\begin{table}[ht]",
            "\\centering",
            "\\caption{Equivalence suggestions, precision, mutation score, and unique tests. Rate and precision are percentages.}",
            "\\label{tab:summary}",
            "\\scriptsize",
            "\\input{tables/summary.tex}",
            "\\end{table}",
            "",
            "\\appendix",
            "\\section{Reproducing the tables}",
            "",
            "From the repository root:",
            "",
            "\\begin{verbatim}",
            "python3 analysis/factorial-models/analyze_models.py",
            "Rscript analysis/factorial-models/analyze_models.R",
            "cd analysis/factorial-models && pdflatex report.tex",
            "\\end{verbatim}",
            "",
            (
                "The default reads every \\texttt{programs/up*/exec-*} directory. "
                "One student or one execution is selected with \\texttt{--programs programs/<student>} "
                "or \\texttt{--programs programs/<student>/exec-01}. "
                "The Python script writes \\texttt{data/run-summary.csv} with one row per execution, "
                "\\texttt{data/model-summary.csv} with the model means, the TikZ figures, and this report. "
                "The R script reads the model means and writes the Spearman correlation between mean unique tests and mean mutation score."
            ),
            "",
            "\\end{document}",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def evaluate_run(spec: dict, program: Path, student: str, exec_name: str, hand: dict[int, str], hand_equivalent: list[int]) -> tuple[dict, list[dict], list[dict]]:
    csv_rows = read_csv_rows(find_csv(program, spec["provider"], spec["model"]))
    report = parse_report(latest_report(program))
    label = spec["model"].split("/")[-1]
    judged_ids = []
    suggestions = []
    decisions = []
    for row in csv_rows:
        mutant = int(row["mutant_number"])
        status = row["status"].strip()
        hand_status = hand.get(mutant, "")
        judged = status not in {"anomalous", "equivalent-trivial"}
        suggested = status == "equivalent"
        if judged:
            judged_ids.append(mutant)
        if suggested:
            suggestions.append(mutant)
        decisions.append(
            {
                "student": student,
                "exec": exec_name,
                "provider": spec["provider"],
                "model": spec["model"],
                "mutant_number": mutant,
                "operator": row.get("operator", ""),
                "model_status": status,
                "hand_status": hand_status,
                "judged": int(judged),
                "suggested_equivalent": int(suggested),
                "hand_equivalent": int(hand_status == "equivalent"),
            }
        )
    judged_hand = [mutant for mutant in hand_equivalent if mutant in set(judged_ids)]
    true_positive = len(set(suggestions) & set(hand_equivalent))
    false_positive = len(suggestions) - true_positive
    false_negative = len(set(judged_hand) - set(suggestions))
    rate, rate_low, rate_high = wilson(len(suggestions), len(judged_ids))
    precision, prec_low, prec_high = wilson(true_positive, len(suggestions))
    recall, recall_low, recall_high = wilson(true_positive, len(judged_hand))
    denom = report["total"] - report["anomalous"] - report["equivalent_proteum"]
    killed = denom - report["alive"]
    score_check = killed / denom if denom else math.nan
    case_rows = unique_tests(program)
    tests = [
        {
            "student": student,
            "exec": exec_name,
            "provider": spec["provider"],
            "model": spec["model"],
            "label": label,
            **case,
        }
        for case in case_rows
    ]
    try:
        program_text = str(program.relative_to(ROOT))
    except ValueError:
        program_text = str(program)
    record = {
        "order": spec["order"],
        "student": student,
        "exec": exec_name,
        "provider": spec["provider"],
        "model": spec["model"],
        "label": label,
        "program": program_text,
        "judged": len(judged_ids),
        "suggestions": len(suggestions),
        "suggestion_rate": rate,
        "suggestion_low": rate_low,
        "suggestion_high": rate_high,
        "true_positive": true_positive,
        "false_positive": false_positive,
        "false_negative": false_negative,
        "precision": precision,
        "precision_low": prec_low,
        "precision_high": prec_high,
        "recall": recall,
        "recall_low": recall_low,
        "recall_high": recall_high,
        "mutation_score": report["mutation_score"],
        "score_check": score_check,
        "alive": report["alive"],
        "proteum_equivalent": report["equivalent_proteum"],
        "anomalous": report["anomalous"],
        "total_mutants": report["total"],
        "unique_tests": len(case_rows),
        "judged_hand_equivalents": len(judged_hand),
        "total_time": total_time(csv_rows),
    }
    return record, decisions, tests


def aggregate(group: list[dict]) -> dict:
    base = group[0]

    def avg(key: str) -> tuple[float, float]:
        return mean_sd([float(item[key]) for item in group])

    suggestions, suggestions_sd = avg("suggestions")
    rate, rate_sd = avg("suggestion_rate")
    true_positive, _true_sd = avg("true_positive")
    false_positive, _false_sd = avg("false_positive")
    false_negative, _fn_sd = avg("false_negative")
    recall, recall_sd = avg("recall")
    score, score_sd = avg("mutation_score")
    score_check, _check_sd = avg("score_check")
    alive, _alive_sd = avg("alive")
    tests, tests_sd = avg("unique_tests")
    judged, _judged_sd = avg("judged")
    time_mean, time_sd = avg("total_time")
    defined = [item for item in group if not math.isnan(item["precision"])]
    precision, precision_sd = mean_sd([item["precision"] for item in defined])
    if len(group) == 1:
        rate_low = group[0]["suggestion_low"]
        rate_high = group[0]["suggestion_high"]
    else:
        rate_low, rate_high = band(rate, rate_sd)
    if len(defined) == 1:
        precision_low = defined[0]["precision_low"]
        precision_high = defined[0]["precision_high"]
    else:
        precision_low, precision_high = band(precision, precision_sd)
    score_low, score_high = band(score, score_sd)
    students = sorted({item["student"] for item in group})
    return {
        "order": base["order"],
        "provider": base["provider"],
        "model": base["model"],
        "label": base["label"],
        "program": base["program"] if len(group) == 1 else "",
        "students": " ".join(students),
        "n_runs": len(group),
        "n_students": len(students),
        "precision_n": len(defined),
        "judged": judged,
        "suggestions": suggestions,
        "suggestions_sd": suggestions_sd,
        "suggestion_rate": rate,
        "suggestion_rate_sd": rate_sd,
        "suggestion_low": rate_low,
        "suggestion_high": rate_high,
        "true_positive": true_positive,
        "false_positive": false_positive,
        "false_negative": false_negative,
        "precision": precision,
        "precision_sd": precision_sd,
        "precision_low": precision_low,
        "precision_high": precision_high,
        "recall": recall,
        "recall_sd": recall_sd,
        "recall_low": band(recall, recall_sd)[0],
        "recall_high": band(recall, recall_sd)[1],
        "mutation_score": score,
        "mutation_score_sd": score_sd,
        "mutation_score_low": score_low,
        "mutation_score_high": score_high,
        "mutation_score_min": min(float(item["mutation_score"]) for item in group),
        "mutation_score_max": max(float(item["mutation_score"]) for item in group),
        "score_check": score_check,
        "alive": alive,
        "proteum_equivalent": statistics.mean(float(item["proteum_equivalent"]) for item in group),
        "anomalous": statistics.mean(float(item["anomalous"]) for item in group),
        "total_mutants": statistics.mean(float(item["total_mutants"]) for item in group),
        "unique_tests": tests,
        "unique_tests_sd": tests_sd,
        "judged_hand_equivalents": statistics.mean(float(item["judged_hand_equivalents"]) for item in group),
        "total_time": time_mean,
        "total_time_sd": time_sd,
    }


def score_gaps(runs: list[dict]) -> list[dict]:
    grouped: dict[str, list[dict]] = defaultdict(list)
    for run in runs:
        grouped[run["label"]].append(run)
    gaps = []
    for label, items in grouped.items():
        by_student: dict[str, list[dict]] = defaultdict(list)
        for item in items:
            by_student[item["student"]].append(item)
        if len(by_student) < 2:
            continue
        ref = sorted(by_student, key=lambda student: (-len(by_student[student]), student))[0]
        ref_scores = [float(item["mutation_score"]) for item in by_student[ref]]
        ref_min = min(ref_scores)
        ref_max = max(ref_scores)
        ref_tests = statistics.mean(float(item["unique_tests"]) for item in by_student[ref])
        for student, group in sorted(by_student.items()):
            if student == ref:
                continue
            other_mean = statistics.mean(float(item["mutation_score"]) for item in group)
            other_tests = statistics.mean(float(item["unique_tests"]) for item in group)
            outside = other_mean > ref_max + 0.01 or other_mean < ref_min - 0.01
            gaps.append(
                {
                    "label": label,
                    "provider": group[0]["provider"],
                    "ref_student": ref,
                    "ref_n": len(by_student[ref]),
                    "ref_min": ref_min,
                    "ref_max": ref_max,
                    "ref_mean": statistics.mean(ref_scores),
                    "ref_tests": ref_tests,
                    "student": student,
                    "other_n": len(group),
                    "other_mean": other_mean,
                    "other_tests": other_tests,
                    "outside": int(outside),
                }
            )
    return gaps


def time_ratios(runs: list[dict]) -> list[dict]:
    grouped: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for run in runs:
        if isinstance(run["total_time"], float) and math.isnan(run["total_time"]):
            continue
        grouped[run["label"]][run["student"]].append(float(run["total_time"]))
    ratios = []
    for label, students in grouped.items():
        means = []
        for student, times in students.items():
            means.append((statistics.mean(times), student, len(times)))
        if len(means) < 2:
            continue
        fast = min(means)
        slow = max(means)
        if fast[0] <= 0:
            continue
        ratios.append(
            {
                "label": label,
                "fast_student": fast[1],
                "fast_mean": fast[0],
                "fast_n": fast[2],
                "slow_student": slow[1],
                "slow_mean": slow[0],
                "slow_n": slow[2],
                "ratio": slow[0] / fast[0],
            }
        )
    ratios.sort(key=lambda row: (-row["ratio"], row["label"]))
    return ratios


def student_times(runs: list[dict]) -> list[dict]:
    grouped: dict[str, list[float]] = defaultdict(list)
    for run in runs:
        if isinstance(run["total_time"], float) and math.isnan(run["total_time"]):
            continue
        grouped[run["student"]].append(float(run["total_time"]))
    rows = []
    for student, times in sorted(grouped.items()):
        rows.append(
            {
                "student": student,
                "n": len(times),
                "median": statistics.median(times),
                "min": min(times),
                "max": max(times),
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze factorial model runs.")
    parser.add_argument("--models", type=Path, default=ROOT / "scripts" / "slms.txt")
    parser.add_argument(
        "--programs",
        type=Path,
        default=ROOT / "programs",
        help="programs root, one student directory, or one execution directory",
    )
    parser.add_argument(
        "--hand",
        type=Path,
        default=ROOT / "analysis" / "factorial-models" / "data" / "hand-equivalents.csv",
        help="hand classification CSV with mutant_number and status columns",
    )
    args = parser.parse_args()
    hand = load_hand(args.hand)
    hand_equivalent = sorted(mutant for mutant, status in hand.items() if status == "equivalent")
    models = parse_models(args.models)
    executions = locate_executions(args.programs)

    runs = []
    decisions = []
    tests = []
    incomplete = []
    for spec in models:
        for student, exec_name, exec_dir in executions:
            program = find_program(exec_dir, spec["provider"], spec["model"])
            if program is None:
                continue
            csv_path = find_csv(program, spec["provider"], spec["model"])
            report_path = latest_report(program)
            if csv_path is None or report_path is None:
                incomplete.append(f"{student}/{exec_name}/{program.name}")
                continue
            record, run_decisions, run_tests = evaluate_run(
                spec, program, student, exec_name, hand, hand_equivalent
            )
            runs.append(record)
            decisions.extend(run_decisions)
            tests.extend(run_tests)
    if not runs:
        raise SystemExit(f"No complete model executions under {args.programs}")

    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for run in runs:
        grouped[(run["provider"], run["model"])].append(run)
    summary = [aggregate(grouped[(spec["provider"], spec["model"])]) for spec in models if (spec["provider"], spec["model"]) in grouped]

    status_by_mutant: dict[int, set[str]] = defaultdict(set)
    for item in decisions:
        if item["hand_equivalent"]:
            status_by_mutant[item["mutant_number"]].add(item["model_status"])
    removed_hand = [
        mutant
        for mutant in hand_equivalent
        if status_by_mutant.get(mutant) == {"equivalent-trivial"}
    ]
    judged_hand = [mutant for mutant in hand_equivalent if mutant not in set(removed_hand)]
    rho = spearman(
        [float(row["unique_tests"]) for row in summary],
        [float(row["mutation_score"]) for row in summary],
    )
    exec_rho_rows = []
    by_exec: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for run in runs:
        by_exec[(run["student"], run["exec"])].append(run)
    for (student, exec_name), items in sorted(by_exec.items()):
        if len(items) < 3:
            continue
        value = spearman(
            [float(item["unique_tests"]) for item in items],
            [float(item["mutation_score"]) for item in items],
        )
        exec_rho_rows.append({"student": student, "exec": exec_name, "rho": value, "n": len(items)})
    usable_rho = [row["rho"] for row in exec_rho_rows if not (isinstance(row["rho"], float) and math.isnan(row["rho"]))]
    rho_within = statistics.mean(usable_rho) if usable_rho else math.nan

    students = []
    for student, _exec_name, _path in executions:
        if student not in students:
            students.append(student)
    machines = load_machines(students)
    machine_by_student = {machine["student"]: machine for machine in machines}
    for run in runs:
        machine = machine_by_student.get(run["student"], {})
        run["cpu"] = machine.get("cpu", "")
        run["memory"] = machine.get("memory", "")
        run["gpu"] = machine.get("gpu", "")
        run["os"] = machine.get("os", "")
    gaps = score_gaps(runs)
    ratios = time_ratios(runs)
    time_by_student = student_times(runs)

    data = OUT / "data"
    figures = OUT / "figures"
    tables = OUT / "tables"
    tables.mkdir(parents=True, exist_ok=True)
    summary_fields = [
        "order",
        "provider",
        "model",
        "label",
        "students",
        "n_runs",
        "n_students",
        "precision_n",
        "program",
        "judged",
        "suggestions",
        "suggestions_sd",
        "suggestion_rate",
        "suggestion_rate_sd",
        "suggestion_low",
        "suggestion_high",
        "true_positive",
        "false_positive",
        "false_negative",
        "precision",
        "precision_sd",
        "precision_low",
        "precision_high",
        "recall",
        "recall_sd",
        "recall_low",
        "recall_high",
        "mutation_score",
        "mutation_score_sd",
        "mutation_score_low",
        "mutation_score_high",
        "mutation_score_min",
        "mutation_score_max",
        "score_check",
        "alive",
        "proteum_equivalent",
        "anomalous",
        "total_mutants",
        "unique_tests",
        "unique_tests_sd",
        "judged_hand_equivalents",
        "total_time",
        "total_time_sd",
    ]
    run_fields = [
        "order",
        "student",
        "exec",
        "provider",
        "model",
        "label",
        "program",
        "cpu",
        "memory",
        "gpu",
        "os",
        "judged",
        "suggestions",
        "suggestion_rate",
        "suggestion_low",
        "suggestion_high",
        "true_positive",
        "false_positive",
        "false_negative",
        "precision",
        "precision_low",
        "precision_high",
        "recall",
        "recall_low",
        "recall_high",
        "mutation_score",
        "score_check",
        "alive",
        "proteum_equivalent",
        "anomalous",
        "total_mutants",
        "unique_tests",
        "judged_hand_equivalents",
        "total_time",
    ]
    write_csv(data / "model-summary.csv", summary, summary_fields)
    write_csv(data / "run-summary.csv", runs, run_fields)
    write_csv(
        data / "mutant-decisions.csv",
        decisions,
        [
            "student",
            "exec",
            "provider",
            "model",
            "mutant_number",
            "operator",
            "model_status",
            "hand_status",
            "judged",
            "suggested_equivalent",
            "hand_equivalent",
        ],
    )
    write_csv(
        data / "unique-tests.csv",
        tests,
        ["student", "exec", "provider", "model", "label", "test_number", "command", "keyboard"],
    )
    write_csv(
        data / "hand-equivalents.csv",
        [
            {
                "mutant_number": mutant,
                "status": "equivalent",
                "shown_to_model": int(mutant in judged_hand),
            }
            for mutant in hand_equivalent
        ],
        ["mutant_number", "status", "shown_to_model"],
    )
    write_csv(
        data / "spearman.csv",
        [
            {"scope": "model_means", "x": "unique_tests", "y": "mutation_score", "rho": rho, "n": len(summary)},
            {
                "scope": "within_execution_mean",
                "x": "unique_tests",
                "y": "mutation_score",
                "rho": rho_within,
                "n": len(usable_rho),
            },
        ],
        ["scope", "x", "y", "rho", "n"],
    )
    write_csv(data / "spearman-by-execution.csv", exec_rho_rows, ["student", "exec", "rho", "n"])
    write_csv(
        data / "hardware.csv",
        machines,
        ["student", "present", "cpu", "memory", "gpu", "os", "path"],
    )
    write_csv(
        data / "hardware-scores.csv",
        gaps,
        [
            "label",
            "provider",
            "ref_student",
            "ref_n",
            "ref_min",
            "ref_max",
            "ref_mean",
            "ref_tests",
            "student",
            "other_n",
            "other_mean",
            "other_tests",
            "outside",
        ],
    )
    write_csv(
        data / "hardware-time.csv",
        ratios,
        ["label", "fast_student", "fast_mean", "fast_n", "slow_student", "slow_mean", "slow_n", "ratio"],
    )

    labels = [row["label"] for row in summary]
    count_low, count_high = [], []
    test_low, test_high = [], []
    for row in summary:
        low, high = band(row["suggestions"], row["suggestions_sd"])
        count_low.append(low)
        count_high.append(high)
        low, high = band(row["unique_tests"], row["unique_tests_sd"])
        test_low.append(low)
        test_high.append(high)
    bar_chart(
        figures / "suggestion-count.tex",
        "Mean equivalent suggestions",
        labels,
        [row["suggestions"] for row in summary],
        count_low,
        count_high,
        None,
    )
    bar_chart(
        figures / "suggestion-rate.tex",
        "Mean suggestion rate",
        labels,
        [row["suggestion_rate"] for row in summary],
        [row["suggestion_low"] for row in summary],
        [row["suggestion_high"] for row in summary],
        1,
    )
    precision_rows = [row for row in summary if not math.isnan(row["precision"])]
    bar_chart(
        figures / "precision.tex",
        "Mean precision",
        [row["label"] for row in precision_rows],
        [row["precision"] for row in precision_rows],
        [row["precision_low"] for row in precision_rows],
        [row["precision_high"] for row in precision_rows],
        1,
    )
    ordered = sorted(summary, key=lambda row: (-row["mutation_score"], row["label"]))
    bar_chart(
        figures / "mutation-score.tex",
        "Mean mutation score",
        [row["label"] for row in ordered],
        [row["mutation_score"] for row in ordered],
        [row["mutation_score_low"] for row in ordered],
        [row["mutation_score_high"] for row in ordered],
        1,
    )
    bar_chart(
        figures / "unique-tests.tex",
        "Mean unique test cases",
        labels,
        [row["unique_tests"] for row in summary],
        test_low,
        test_high,
        None,
    )
    scatter_chart(figures / "score-vs-tests.tex", summary)
    scatter_by_student(figures / "score-by-student.tex", runs)
    (tables / "summary.tex").write_text(table_tex(summary), encoding="utf-8")
    write_report(
        OUT / "report.tex",
        summary,
        runs,
        hand_equivalent,
        judged_hand,
        removed_hand,
        rho,
        rho_within,
        len(usable_rho),
        machines,
        gaps,
        ratios,
        time_by_student,
        executions,
        models,
        incomplete,
    )

    mismatches = [
        f"{run['student']}/{run['exec']}/{run['label']}"
        for run in runs
        if abs(run["mutation_score"] - run["score_check"]) > 0.0005
    ]
    print(f"Wrote {len(runs)} executions and {len(summary)} models to {data}")
    if mismatches:
        print("Score check differed for:", ", ".join(mismatches))
    outside_n = sum(1 for gap in gaps if gap["outside"])
    print(f"Spearman rho (mean unique tests, mean mutation score) = {rho:.4f}")
    print(f"Mean within-execution Spearman rho = {rho_within:.4f} over {len(usable_rho)} executions")
    print(f"Hardware score comparisons outside the repeated range: {outside_n} of {len(gaps)}")


if __name__ == "__main__":
    main()
