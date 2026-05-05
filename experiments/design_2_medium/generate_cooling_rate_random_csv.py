import subprocess


subprocess.run(
    [
        "python3",
        "generate_cooling_rate_vs_twl_csv.py",
        "--mode",
        "random",
        "--design",
        "design_2_medium",
        "--output",
        "experiments/design_2_medium/cooling_rate_vs_twl_random.csv",
    ],
    check=True,
)
