# PathVD

**Path-Guided Interprocedural Evidence Extraction for Function-Level Vulnerability Detection**

PathVD traces dependencies across C/C++ functions to recover evidence relevant to a target function. It summarizes the selected evidence and inserts the summary as a source-code comment above the target function for a downstream detector. The study evaluates PathVD on BigVul and Devign using CodeBERT, GraphCodeBERT, UniXcoder, and LineVul.

## Release scope

This initial source release covers **summary augmentation** and **metric computation**.

| Script | Purpose |
| --- | --- |
| [`src/summary_augmentation.py`](src/summary_augmentation.py) | Inserts a prepared summary before the target function. An omitted or blank summary yields the original function input. |
| [`src/evaluate_predictions.py`](src/evaluate_predictions.py) | Computes Accuracy, Precision, Recall, and F1 from binary predictions and reports the confusion-matrix counts. |

Reproducing the full study requires the graph construction, evidence extraction, summary generation, and detector training stages, as well as the corresponding datasets and experiment configurations.

## Usage

Run these commands from the repository root with Python 3.10 or later. The scripts use the Python standard library.

### Add an evidence summary

Provide a UTF-8 target function, a prepared summary, and a new output filename.

```bash
python src/summary_augmentation.py --target target.c --summary evidence_summary.txt --output target_with_summary.c
```

### Evaluate predictions

Provide a JSON Lines file with one prediction per line. Each record requires binary `label` and `pred` fields. The value `1` denotes the positive class.

```bash
python src/evaluate_predictions.py --predictions predictions.jsonl
```

The evaluation script reports metrics as JSON. It represents a metric with a zero denominator as `0.0`.
