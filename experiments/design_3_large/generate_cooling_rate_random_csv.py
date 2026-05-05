import subprocess


subprocess.run(
    [
        "python3",
        "generate_cooling_rate_vs_twl_csv.py",
        "--mode",
        "random",
        "--design",
        "design_3_large",
        "--output",
        "experiments/design_3_large/cooling_rate_vs_twl_random.csv",
    ],
    check=True,
)
