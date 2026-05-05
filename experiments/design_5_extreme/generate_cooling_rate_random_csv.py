import subprocess


subprocess.run(
    [
        "python3",
        "generate_cooling_rate_vs_twl_csv.py",
        "--mode",
        "random",
        "--design",
        "design_5_extreme",
        "--output",
        "experiments/design_5_extreme/cooling_rate_vs_twl_random.csv",
    ],
    check=True,
)
