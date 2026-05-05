import subprocess


subprocess.run(
    [
        "python3",
        "generate_cooling_rate_vs_twl_csv.py",
        "--mode",
        "random",
        "--design",
        "design_4_dense",
        "--output",
        "experiments/design_4_dense/cooling_rate_vs_twl_random.csv",
    ],
    check=True,
)
