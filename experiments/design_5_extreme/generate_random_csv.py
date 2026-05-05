import subprocess


subprocess.run(
    [
        "python3",
        "generate_temp_vs_twl_csv.py",
        "--mode",
        "random",
        "--design",
        "design_5_extreme",
        "--output",
        "experiments/design_5_extreme/temp_vs_twl_cr_0_95_random.csv",
    ],
    check=True,
)
