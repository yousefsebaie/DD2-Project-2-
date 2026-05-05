import csv
import importlib.util
import math
import random
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
OUTPUT_ROOT = ROOT / "optimized"
COOLING_RATE = 0.95
DESIGN_FILES = [
    ROOT / "designs" / "design_1_small.txt",
    ROOT / "designs" / "design_2_medium.txt",
    ROOT / "designs" / "design_3_large.txt",
    ROOT / "designs" / "design_4_dense.txt",
    ROOT / "designs" / "design_5_extreme.txt",
]

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def load_module(module_name: str, file_path: Path):
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def run_case(module, placement_mode: str, design_path: Path):
    design = module.base.parse_netlist(str(design_path))
    placements, _ = module.base.initial_place(design)

    type_cells = {
        "T0": [],
        "T1": [],
        "T2": [],
        "T3": [],
    }
    for cid, record in placements.items():
        type_cells[record.cell_type].append(cid)

    legal_sites = module.base.legal_sites_by_type(design.nx, design.ny)
    empty_sites = {
        "T0": [],
        "T1": [],
        "T2": [],
        "T3": [],
    }
    occupied_by_type = {
        "T0": set(),
        "T1": set(),
        "T2": set(),
        "T3": set(),
    }
    for record in placements.values():
        occupied_by_type[record.cell_type].add((record.x, record.y))

    for cell_type in ["T0", "T1", "T2", "T3"]:
        for site in legal_sites[cell_type]:
            if site not in occupied_by_type[cell_type]:
                empty_sites[cell_type].append(site)

    movable_types = []
    for cell_type in ["T0", "T1", "T2", "T3"]:
        has_swap = len(type_cells[cell_type]) >= 2
        has_move = len(type_cells[cell_type]) >= 1 and len(empty_sites[cell_type]) >= 1
        if has_swap or has_move:
            movable_types.append(cell_type)

    current_positions = module.base.build_position_map(design, placements)
    current_cost = module.base.total_hpwl(design, current_positions)
    best_cost = current_cost
    initial_cost = current_cost

    initial_temperature = 500.0 * initial_cost
    final_temperature = (5.0e-5 * initial_cost) / design.num_nets
    moves_per_temperature = 20 * len(placements)

    net_membership = module.base.build_net_membership(design)
    current_cell_positions = {}
    for cid, record in placements.items():
        current_cell_positions[cid] = (record.x, record.y)

    rng = random.Random(0)
    rows = []
    temperature = initial_temperature
    temperature_step = 0
    attempted_moves = 0
    accepted_moves = 0

    rows.append(
        {
            "placement_mode": placement_mode,
            "design": design_path.name,
            "temperature_step": temperature_step,
            "temperature": temperature,
            "current_twl": current_cost,
            "best_twl": best_cost,
            "attempted_moves": attempted_moves,
            "accepted_moves": accepted_moves,
            "candidate_batch_size": module.GREEDY_CANDIDATE_COUNT,
        }
    )

    while temperature > final_temperature:
        for _ in range(moves_per_temperature):
            best_candidate = None
            best_delta = None

            for _ in range(module.GREEDY_CANDIDATE_COUNT):
                candidate = module.sample_candidate(rng, movable_types, type_cells, empty_sites)
                cid_a = candidate["cid_a"]
                cid_b = candidate["cid_b"]

                if candidate["kind"] == "move":
                    delta, _ = module.evaluate_candidate(
                        current_positions,
                        net_membership,
                        cid_a,
                        candidate["new_pos_a"],
                    )
                else:
                    old_pos_a = current_positions[cid_a]
                    old_pos_b = current_positions[cid_b]
                    candidate["new_pos_a"] = old_pos_b
                    candidate["new_pos_b"] = old_pos_a
                    delta, _ = module.evaluate_candidate(
                        current_positions,
                        net_membership,
                        cid_a,
                        old_pos_b,
                        cid_b,
                        old_pos_a,
                    )

                candidate["delta"] = delta
                if best_delta is None or delta < best_delta:
                    best_delta = delta
                    best_candidate = candidate

            if best_candidate is None:
                continue

            cid_a = best_candidate["cid_a"]
            cid_b = best_candidate["cid_b"]
            new_pos_a = best_candidate["new_pos_a"]
            new_pos_b = best_candidate["new_pos_b"]
            old_pos_a = current_positions[cid_a]
            delta = best_candidate["delta"]
            attempted_moves += 1

            accept_move = False
            if delta <= 0:
                accept_move = True
            else:
                probability = math.exp(-float(delta) / temperature)
                if rng.random() < probability:
                    accept_move = True

            if not accept_move:
                continue

            accepted_moves += 1
            current_positions[cid_a] = new_pos_a
            current_cell_positions[cid_a] = new_pos_a
            current_cost += delta
            cell_type = best_candidate["cell_type"]

            if best_candidate["kind"] == "move":
                empty_sites[cell_type].append(old_pos_a)
                empty_sites[cell_type].remove(new_pos_a)
            else:
                current_positions[cid_b] = new_pos_b
                current_cell_positions[cid_b] = new_pos_b

            if current_cost < best_cost:
                best_cost = current_cost

        temperature_step += 1
        rows.append(
            {
                "placement_mode": placement_mode,
                "design": design_path.name,
                "temperature_step": temperature_step,
                "temperature": temperature,
                "current_twl": current_cost,
                "best_twl": best_cost,
                "attempted_moves": attempted_moves,
                "accepted_moves": accepted_moves,
                "candidate_batch_size": module.GREEDY_CANDIDATE_COUNT,
            }
        )
        temperature *= COOLING_RATE

    return rows


def write_rows(output_path: Path, rows):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "placement_mode",
                "design",
                "temperature_step",
                "temperature",
                "current_twl",
                "best_twl",
                "attempted_moves",
                "accepted_moves",
                "candidate_batch_size",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)


def main():
    optimized_random = load_module("optimized_random_module", ROOT / "optimized.py")
    optimized_rationale = load_module(
        "optimized_rationale_module", ROOT / "optimized_rationale.py"
    )

    runs = [
        (optimized_random, "random"),
        (optimized_rationale, "rationale"),
    ]

    total_files = 0
    for design_path in DESIGN_FILES:
        design_name = design_path.stem
        design_dir = OUTPUT_ROOT / design_name
        for module, placement_mode in runs:
            output_path = design_dir / f"temp_vs_twl_cr_0_95_{placement_mode}.csv"
            rows = run_case(module, placement_mode, design_path)
            write_rows(output_path, rows)
            total_files += 1
            print(f"Wrote {output_path} with {len(rows)} rows.")

    print(f"Generated {total_files} optimized CSV files.")


if __name__ == "__main__":
    main()
