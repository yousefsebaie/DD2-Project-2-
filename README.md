# Structured ASIC Simulated-Annealing Placer

This project implements a structured ASIC placement tool that parses the provided multi-section netlist format, creates legal initial placements on the typed master-tile fabric, and minimizes total wire length using simulated annealing.

The placer supports:

- fixed perimeter pins
- legal core placement for cell types `T0`, `T1`, `T2`, and `T3`
- same-type swaps between movable cells
- same-type moves into empty legal sites
- total wire length evaluation using HPWL/TWL
- browser visualization of the placement grid and annealing progress
- baseline and optimized simulated-annealing experiments

## Repository Layout

```text
.
├── designs/                         # Input benchmark netlists
├── experiments/                     # Baseline experiment CSV/SVG outputs
├── optimized/                       # Optimized experiment CSV/SVG outputs
├── gui_viewer_initial_random.py     # Random initial placement + baseline SA viewer
├── gui_viewer_initail_rationale.py  # Rationale-based initial placement + baseline SA viewer
├── optimized.py                     # Random initial placement + optimized SA viewer
├── optimized_rationale.py           # Rationale initial placement + optimized SA viewer
├── generate_temp_vs_twl_csv.py      # Baseline temperature-vs-TWL data generator
├── generate_cooling_rate_vs_twl_csv.py
├── generate_hpwl_svgs.py
└── generate_cooling_rate_svgs.py
```

## Requirements

The implementation uses Python 3 and the standard library only for the core placer and web viewers.

Optional graph/report scripts may require local plotting or PDF tooling, depending on how the results are regenerated.

## Running the Viewers

Run commands from the project root.

Random initial placement with baseline simulated annealing:

```bash
python3 gui_viewer_initial_random.py
```

Open:

```text
http://127.0.0.1:8000
```

Rationale-based initial placement with baseline simulated annealing:

```bash
python3 gui_viewer_initail_rationale.py 8001
```

Open:

```text
http://127.0.0.1:8001
```

Random initial placement with optimized simulated annealing:

```bash
python3 optimized.py
```

Open:

```text
http://127.0.0.1:8002
```

Rationale-based initial placement with optimized simulated annealing:

```bash
python3 optimized_rationale.py
```

Open:

```text
http://127.0.0.1:8003
```

To load one design first, pass the design path and port:

```bash
python3 optimized.py designs/design_1_small.txt 8002
```

## Regenerating Results

Baseline temperature-vs-TWL CSV:

```bash
python3 generate_temp_vs_twl_csv.py --mode both --design all --output temp_vs_twl_cr_0_95.csv
```

Baseline cooling-rate sweep CSV:

```bash
python3 generate_cooling_rate_vs_twl_csv.py
```

Baseline SVG graphs:

```bash
python3 generate_hpwl_svgs.py
python3 generate_cooling_rate_svgs.py
```

Optimized temperature-vs-TWL CSVs:

```bash
python3 optimized/generate_temp_vs_twl_csv.py
```

Optimized SVG graphs:

```bash
python3 optimized/generate_hpwl_svgs.py
```

## Algorithm Summary

The netlist parser reads the global header, fixed pins, movable design cells, and net connectivity. Fixed pins are locked to the perimeter. Movable cells are placed only in the core, and each cell can occupy only a site matching its type.

The baseline annealer uses two legal move classes: swapping two cells of the same type, or moving one cell into an empty legal site of the same type. The cost function is total HPWL over all nets. For efficiency, each accepted or rejected move recomputes only the nets incident to the moved cells.

The optimized annealer keeps the same legality rules and cooling schedule, but improves move selection. Instead of evaluating one random candidate move per attempt, it samples a batch of eight legal candidates, computes each candidate's localized HPWL delta, and applies the best candidate through the same Metropolis acceptance rule. This improves final TWL while preserving the simulated-annealing framework.

## Outputs

The experiment folders contain CSV traces and SVG plots for:

- temperature step vs. TWL at cooling rate `0.95`
- cooling rate vs. final TWL for the baseline runs
- optimized temperature step vs. TWL at cooling rate `0.95`

The project report summarizes the implementation, baseline results, optimized extension, and comparison between optimized and non-optimized simulated annealing.
