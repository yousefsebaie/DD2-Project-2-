import subprocess


subprocess.run(
    [
        "python3",
        "generate_temp_vs_twl_csv.py",
        "--mode",
        "random",
        "--design",
        "design_1_small",
        "--output",
        "experiments/design_1_small/temp_vs_twl_cr_0_95_random.csv",
    ],
    check=True,
)
