import subprocess


subprocess.run(
    [
        "python3",
        "generate_cooling_rate_vs_twl_csv.py",
        "--mode",
        "rationale",
        "--design",
        "design_1_small",
        "--output",
        "experiments/design_1_small/cooling_rate_vs_twl_rationale.csv",
    ],
    check=True,
)
