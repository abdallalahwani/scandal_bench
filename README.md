# ScandalBench

ScandalBench is a research project on investigating corporate relationships using public records. The [graph-based case creator](pilot/creator/g2/) searches for dated relationships and tests whether adding one simulated link would give an investigator a specific reason to follow up.

**Research status.** No benchmark case is approved for launch. Both earlier pilots are retired. A structural match alone cannot establish misconduct.

## Public source snapshot

This snapshot includes graph discovery, evaluation and validation software, Harbor templates and development tests. The private study records, task packages, case inputs, answers, run logs and bulk datasets are excluded. Some legacy scripts and tests depend on those inputs and cannot run from this snapshot alone.

To run the G2 software checks from the repository root with Python 3.11, use the following command.

```sh
python3.11 -B -S -m unittest $(git ls-files 'pilot/creator/g2/*test_*.py' | sed 's/\.py$//;s|/|.|g')
```

This project builds on [scandal-bench-v1](https://github.com/georgejammal/scandal-bench-v1).
