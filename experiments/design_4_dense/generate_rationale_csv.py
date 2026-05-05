import subprocess


subprocess.run(
    [
        "python3",
        "generate_temp_vs_twl_csv.py",
        "--mode",
        "rationale",
        "--design",
        "design_4_dense",
        "--output",
        "experiments/design_4_dense/temp_vs_twl_cr_0_95_rationale.csv",
    ],
    check=True,
)
