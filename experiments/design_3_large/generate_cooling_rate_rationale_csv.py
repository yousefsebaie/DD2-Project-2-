import subprocess


subprocess.run(
    [
        "python3",
        "generate_cooling_rate_vs_twl_csv.py",
        "--mode",
        "rationale",
        "--design",
        "design_3_large",
        "--output",
        "experiments/design_3_large/cooling_rate_vs_twl_rationale.csv",
    ],
    check=True,
)
