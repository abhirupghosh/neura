"""Unit tests for the project 033 labelling sample + scoring (spec "Validation")."""

from __future__ import annotations

import csv
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

from neura.telemetry.labeling import (
    PROMPT_RULES,
    cohens_kappa,
    parse_label,
    sample_modes,
    sample_prompts,
    score_band,
    score_mode_sample,
    score_prompt_sample,
    score_rule,
    wilson_interval,
)

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "score_labels.py"
_spec = importlib.util.spec_from_file_location("score_labels", _SCRIPT)
assert _spec is not None and _spec.loader is not None
score_labels = importlib.util.module_from_spec(_spec)
sys.modules["score_labels"] = score_labels
_spec.loader.exec_module(score_labels)


def _prompt_row(i: int, user: str, tool: str, **feats) -> dict:
    base = {
        "session_id": f"00000000-0000-0000-0000-{i:012d}",
        "prompt_index": 1,
        "user_id": user,
        "tool": tool,
        "specificity_score": (i * 7) % 100,
        "path_refs": 0,
        "identifier_refs": 0,
        "has_error_trace": False,
        "acceptance_criteria": 0,
        "verification": 0,
        "constraints": 0,
        "code_fences": 0,
        "example_markers": 0,
        "has_repro_steps": False,
        "link_refs": 0,
        "vague_hits": 0,
        "asks": 1,
        "mood": "imperative",
    }
    base.update(feats)
    return base


def _corpus() -> list[dict]:
    rows = []
    for i in range(600):
        feats = {}
        if i % 50 == 0:
            feats["has_error_trace"] = True
        if i % 3 == 0:
            feats["path_refs"] = 1
        rows.append(_prompt_row(i, f"u{i % 5}", ("claude", "codex", "grok")[i % 3], **feats))
    return rows


# ----------------------------------------------------------------- sampling


def test_sample_prompts_is_seeded_and_sized():
    rows = _corpus()
    a = sample_prompts(rows, n=100, seed=1)
    b = sample_prompts(rows, n=100, seed=1)
    c = sample_prompts(rows, n=100, seed=2)
    key = lambda s: [(r["session_id"], r["reason"]) for r in s]  # noqa: E731
    assert key(a) == key(b) and key(a) != key(c)
    assert len(a) == 100


def test_sample_prompts_quota_then_strata():
    sample = sample_prompts(_corpus(), n=120, per_rule_positives=5, seed=3)
    quota = [r for r in sample if r["reason"].startswith("quota:")]
    assert sum(r["pred_error_trace"] for r in quota) >= 5
    strat = [r for r in sample if r["reason"] == "stratified"]
    assert {r["user_id"] for r in strat} == {f"u{i}" for i in range(5)}
    assert {r["tool"] for r in strat} == {"claude", "codex", "grok"}
    assert all(f"pred_{rule}" in sample[0] for rule in PROMPT_RULES)


def test_sample_prompts_small_corpus():
    rows = _corpus()[:10]
    assert len(sample_prompts(rows, n=200)) == 10


def test_sample_modes_quota_per_mode_and_negatives():
    dets = [
        {"session_id": f"s{i}", "mode": mode, "user_id": f"u{i % 3}", "tool": "claude"}
        for mode, k in (("retry_spiral", 50), ("scope_creep", 5))
        for i in range(k)
    ]
    negs = [
        {"session_id": f"n{i}", "mode": "retry_spiral", "user_id": "u1", "tool": "codex"}
        for i in range(30)
    ]
    rows = sample_modes(dets, negs, n=40, negatives_per_mode=4, seed=9)
    by = {}
    for r in rows:
        by.setdefault((r["mode"], r["pred"]), []).append(r)
    assert len(by[("scope_creep", 1)]) == 5
    assert len(by[("retry_spiral", 1)]) == 20
    assert len(by[("retry_spiral", 0)]) == 4
    assert {r["user_id"] for r in by[("retry_spiral", 1)]} == {"u0", "u1", "u2"}


@pytest.mark.parametrize(
    ("score", "band"), [(0, "0-19"), (19, "0-19"), (40, "40-59"), (99, "60-100")]
)
def test_score_band(score, band):
    assert score_band(score) == band


# ----------------------------------------------------------------- statistics


@pytest.mark.parametrize(
    ("value", "parsed"),
    [("1", 1), ("Yes", 1), (" n ", 0), ("false", 0), (True, 1), (0, 0), ("", None), ("?", None)],
)
def test_parse_label(value, parsed):
    assert parse_label(value) == parsed


def test_wilson_interval_known_values():
    lo, hi = wilson_interval(8, 10)
    assert lo == pytest.approx(0.490, abs=1e-3) and hi == pytest.approx(0.943, abs=1e-3)
    lo, hi = wilson_interval(0, 5)
    assert lo == 0.0 and hi == pytest.approx(0.434, abs=1e-3)
    assert wilson_interval(0, 0) is None


def test_cohens_kappa_known_values():
    # Classic 2x2: a=20 (yes/yes), b=5, c=10, d=15 -> kappa 0.4
    pairs = [(1, 1)] * 20 + [(1, 0)] * 5 + [(0, 1)] * 10 + [(0, 0)] * 15
    assert cohens_kappa(pairs) == pytest.approx(0.4)
    assert cohens_kappa([(1, 1), (1, 1)]) == 1.0
    assert cohens_kappa([]) is None


def test_score_rule_truth_precedence_and_recall_filter():
    rows = [
        {"pred": "1", "a": "1", "b": "1", "gold": "", "reason": "stratified"},  # TP
        {"pred": "1", "a": "1", "b": "0", "gold": "0", "reason": "quota"},  # gold wins: FP
        {"pred": "0", "a": "1", "b": "1", "gold": "", "reason": "stratified"},  # FN
        {"pred": "0", "a": "", "b": "0", "gold": "", "reason": "stratified"},  # TN via b
        {"pred": "1", "a": "", "b": "", "gold": "", "reason": "stratified"},  # unlabelled
    ]
    s = score_rule(
        "x",
        rows,
        pred_col="pred",
        a_col="a",
        b_col="b",
        gold_col="gold",
        recall_filter=lambda r: r["reason"] == "stratified",
    )
    assert (s.labelled, s.tp, s.fp, s.fn, s.tn) == (4, 1, 1, 1, 1)
    assert s.precision == 0.5 and s.recall == 0.5 and s.recall_rows == 2
    assert s.kappa_rows == 3


def test_score_prompt_and_mode_samples():
    prompt_rows = [
        {"reason": "stratified", "pred_vague": 1, "a_vague": "1", "b_vague": "1"},
        {"reason": "stratified", "pred_vague": 0, "a_vague": "0", "b_vague": "0"},
    ]
    vague = next(s for s in score_prompt_sample(prompt_rows) if s.rule == "vague")
    assert vague.precision == 1.0 and vague.recall == 1.0 and vague.kappa == 1.0
    mode_rows = [
        {"mode": "retry_spiral", "pred": 1, "label_a": "y", "label_b": "n"},
        {"mode": "scope_creep", "pred": 1, "label_a": "n", "label_b": "n"},
    ]
    scores = {s.rule: s for s in score_mode_sample(mode_rows)}
    assert scores["retry_spiral"].precision == 1.0
    assert scores["scope_creep"].precision == 0.0


def test_score_labels_script_reads_csv_and_jsonl(tmp_path, capsys):
    prompts = tmp_path / "prompts.csv"
    with prompts.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["reason", "pred_path_ref", "a_path_ref", "b_path_ref"])
        w.writeheader()
        w.writerow({"reason": "stratified", "pred_path_ref": 1, "a_path_ref": 1, "b_path_ref": 1})
        w.writerow({"reason": "stratified", "pred_path_ref": 1, "a_path_ref": 0, "b_path_ref": 0})
    modes = tmp_path / "modes.jsonl"
    modes.write_text(json.dumps({"mode": "thrashing", "pred": 1, "label_a": 1, "label_b": 1}))
    out = tmp_path / "scores.json"
    assert (
        score_labels.main(["--prompts", str(prompts), "--modes", str(modes), "--json", str(out)])
        == 0
    )
    printed = capsys.readouterr().out
    assert "| path_ref | 2 | 1 | 1 | 0 | 0.50" in printed
    assert "| thrashing | 1 | 1 |" in printed
    report = json.loads(out.read_text())
    assert {r["rule"] for r in report["modes"]} == {"thrashing"}
    assert score_labels.main([]) == 2


# ---------------------------------------------------------------- design weights (HT)


def _weighted_mode_sample() -> list[dict]:
    """100 detections (all sampled, all true) + 50 of 900 non-detections, 25 true misses.

    Population: 100 TP and 900 * 25/50 = 450 misses, so true recall is
    100 / 550 ~= 18%. Unweighted, the 25 sampled misses look like 100/125 = 80%.
    """
    dets = [
        {"session_id": f"d{i}", "mode": "retry_spiral", "user_id": "u", "tool": "claude"}
        for i in range(100)
    ]
    negs = [
        {"session_id": f"n{i}", "mode": "retry_spiral", "user_id": "u", "tool": "claude"}
        for i in range(900)
    ]
    rows = sample_modes(
        dets, negs, n=100, negatives_per_mode=50, seed=1, negative_population={"retry_spiral": 900}
    )
    misses = 0
    for r in rows:
        if r["pred"] == 1:
            r["label_a"] = "1"
        else:
            r["label_a"] = "1" if misses < 25 else "0"
            misses += 1
    return rows


def test_sample_modes_exports_inclusion_probabilities():
    rows = _weighted_mode_sample()
    det = next(r for r in rows if r["pred"] == 1)
    neg = next(r for r in rows if r["pred"] == 0)
    assert det["inclusion_prob"] == pytest.approx(1.0) and det["weight"] == pytest.approx(1.0)
    assert neg["inclusion_prob"] == pytest.approx(50 / 900)
    assert neg["weight"] == pytest.approx(18.0)


def test_weighted_recall_corrects_unequal_quotas():
    s = score_mode_sample(_weighted_mode_sample())[0]
    assert (s.tp, s.fn) == (100, 25)  # raw counts unchanged
    assert s.recall == pytest.approx(100 / 550, abs=0.005)  # ~18%, not 80%
    assert s.recall_ci is not None and s.recall_ci[0] < s.recall < s.recall_ci[1]
    assert s.precision == pytest.approx(1.0)
    assert s.weighted


def test_unweighted_rows_keep_old_behaviour():
    rows = [
        {"mode": "m", "pred": 1, "label_a": "1"},
        {"mode": "m", "pred": 0, "label_a": "1"},
    ]
    s = score_mode_sample(rows)[0]
    assert s.recall == 0.5 and not s.weighted


def test_weighted_scores_read_back_from_csv(tmp_path, capsys):
    path = tmp_path / "modes.csv"
    rows = _weighted_mode_sample()
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["mode", "pred", "weight", "label_a"])
        w.writeheader()
        for r in rows:
            w.writerow({k: r[k] for k in ("mode", "pred", "weight", "label_a")})
    assert score_labels.main(["--modes", str(path)]) == 0
    assert "| retry_spiral | 150 | 100 | 0 | 25 | 1.00" in capsys.readouterr().out


def test_sample_prompts_exports_weights():
    rows = sample_prompts(_corpus(), n=60, per_rule_positives=4, seed=3)
    assert all(0 < r["inclusion_prob"] <= 1 for r in rows)
    assert all(r["weight"] == pytest.approx(1 / r["inclusion_prob"]) for r in rows)


# ---------------------------------------------------------------- private export dir

_EXPORT = Path(__file__).resolve().parents[1] / "scripts" / "export_labeling_sample.py"
_espec = importlib.util.spec_from_file_location("export_labeling_sample_unit", _EXPORT)
assert _espec is not None and _espec.loader is not None
export_script = importlib.util.module_from_spec(_espec)
_espec.loader.exec_module(export_script)


def test_export_default_dir_is_private_mkdtemp(monkeypatch, tmp_path):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    old = os.umask(0o022)
    try:
        out = export_script.prepare_output_dir(None)
        export_script._write(out / "prompts", [{"text": "secret"}], ["text"])
    finally:
        os.umask(old)
    assert out.parent == tmp_path and out.name.startswith("prompt-quality-labels-")
    assert out.stat().st_mode & 0o777 == 0o700
    assert (out / "prompts.csv").stat().st_mode & 0o777 == 0o600
    assert (out / "prompts.jsonl").stat().st_mode & 0o777 == 0o600


def test_export_explicit_dir_created_private_and_existing_rejected(tmp_path):
    old = os.umask(0o022)
    try:
        out = export_script.prepare_output_dir(tmp_path / "new")
    finally:
        os.umask(old)
    assert out.stat().st_mode & 0o777 == 0o700
    with pytest.raises(SystemExit):
        export_script.prepare_output_dir(tmp_path / "new")  # exists
    target = tmp_path / "elsewhere"
    target.mkdir()
    link = tmp_path / "link"
    link.symlink_to(target)
    with pytest.raises(SystemExit):
        export_script.prepare_output_dir(link)
    with pytest.raises(SystemExit):
        export_script.prepare_output_dir(link / "child")  # symlinked parent


def test_export_refuses_preplanted_symlink_file(tmp_path):
    out = export_script.prepare_output_dir(tmp_path / "x")
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    (out / "prompts.csv").symlink_to(victim)
    with pytest.raises(OSError):
        export_script._write(out / "prompts", [{"text": "secret"}], ["text"])
    assert victim.read_text() == "keep"


def test_export_privacy_warning_text():
    assert "PRIVATE" in export_script.PRIVACY_WARNING.format(path="/x")
