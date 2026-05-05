import subprocess


subprocess.run(
    [
        "python3",
        "generate_cooling_rate_vs_twl_csv.py",
        "--mode",
        "rationale",
        "--design",
        "design_4_dense",
        "--output",
        "experiments/design_4_dense/cooling_rate_vs_twl_rationale.csv",
    ],
    check=True,
)
