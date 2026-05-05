import subprocess


subprocess.run(
    [
        "python3",
        "generate_temp_vs_twl_csv.py",
        "--mode",
        "random",
        "--design",
        "design_2_medium",
        "--output",
        "experiments/design_2_medium/temp_vs_twl_cr_0_95_random.csv",
    ],
    check=True,
)
