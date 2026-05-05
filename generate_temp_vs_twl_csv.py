import argparse
import csv
import math
import random
from pathlib import Path

import gui_viewer_initail_rationale as rationale
import gui_viewer_initial_random as random_init


DESIGN_FILES = [
    "designs/design_1_small.txt",
    "designs/design_2_medium.txt",
    "designs/design_3_large.txt",
    "designs/design_4_dense.txt",
    "designs/design_5_extreme.txt",
]

COOLING_RATE = 0.95


def run_case(module, placement_mode: str, design_path: str):
    design = module.parse_netlist(design_path)
    placements, _ = module.initial_place(design)

    type_cells = {
        "T0": [],
        "T1": [],
        "T2": [],
        "T3": [],
    }
    for cid, record in placements.items():
        type_cells[record.cell_type].append(cid)

    legal_sites = module.legal_sites_by_type(design.nx, design.ny)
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

    current_positions = module.build_position_map(design, placements)
    current_cost = module.total_hpwl(design, current_positions)
    best_cost = current_cost
    initial_cost = current_cost

    initial_temperature = 500.0 * initial_cost
    final_temperature = (5.0e-5 * initial_cost) / design.num_nets
    moves_per_temperature = 20 * len(placements)

    net_membership = module.build_net_membership(design)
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
            "design": Path(design_path).name,
            "temperature_step": temperature_step,
            "temperature": temperature,
            "current_twl": current_cost,
            "best_twl": best_cost,
            "attempted_moves": attempted_moves,
            "accepted_moves": accepted_moves,
        }
    )

    while temperature > final_temperature:
        for _ in range(moves_per_temperature):
            cell_type = rng.choice(movable_types)
            cells = type_cells[cell_type]
            can_swap = len(cells) >= 2
            can_move = len(empty_sites[cell_type]) >= 1

            do_move = False
            if can_move and can_swap:
                do_move = rng.random() < 0.5
            elif can_move:
                do_move = True

            cid_a = 0
            cid_b = 0
            old_pos_a = (0, 0)
            old_pos_b = (0, 0)
            new_pos_a = (0, 0)
            new_pos_b = (0, 0)

            if do_move:
                first_index = rng.randrange(len(cells))
                cid_a = cells[first_index]
                old_pos_a = current_positions[cid_a]
                empty_index = rng.randrange(len(empty_sites[cell_type]))
                new_pos_a = empty_sites[cell_type][empty_index]
            else:
                first_index = rng.randrange(len(cells))
                second_index = rng.randrange(len(cells))
                while second_index == first_index:
                    second_index = rng.randrange(len(cells))

                cid_a = cells[first_index]
                cid_b = cells[second_index]
                old_pos_a = current_positions[cid_a]
                old_pos_b = current_positions[cid_b]
                new_pos_a = old_pos_b
                new_pos_b = old_pos_a

            affected_nets = []
            seen_nets = set()
            for net in net_membership[cid_a]:
                net_id = id(net)
                if net_id not in seen_nets:
                    seen_nets.add(net_id)
                    affected_nets.append(net)

            if not do_move:
                for net in net_membership[cid_b]:
                    net_id = id(net)
                    if net_id not in seen_nets:
                        seen_nets.add(net_id)
                        affected_nets.append(net)

            old_cost = 0
            for net in affected_nets:
                old_cost += module.net_hpwl(net, current_positions)

            current_positions[cid_a] = new_pos_a
            if not do_move:
                current_positions[cid_b] = new_pos_b

            new_cost = 0
            for net in affected_nets:
                new_cost += module.net_hpwl(net, current_positions)

            delta = new_cost - old_cost
            attempted_moves += 1

            accept_move = False
            if delta <= 0:
                accept_move = True
            else:
                probability = math.exp(-float(delta) / temperature)
                if rng.random() < probability:
                    accept_move = True

            if accept_move:
                accepted_moves += 1
                current_cost += delta
                current_cell_positions[cid_a] = current_positions[cid_a]
                if do_move:
                    empty_sites[cell_type].append(old_pos_a)
                    empty_sites[cell_type].remove(new_pos_a)
                else:
                    current_cell_positions[cid_b] = current_positions[cid_b]

                if current_cost < best_cost:
                    best_cost = current_cost
            else:
                current_positions[cid_a] = old_pos_a
                if not do_move:
                    current_positions[cid_b] = old_pos_b

        temperature_step += 1
        rows.append(
            {
                "placement_mode": placement_mode,
                "design": Path(design_path).name,
                "temperature_step": temperature_step,
                "temperature": temperature,
                "current_twl": current_cost,
                "best_twl": best_cost,
                "attempted_moves": attempted_moves,
                "accepted_moves": accepted_moves,
            }
        )
        temperature *= COOLING_RATE

    return rows


def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode",
        choices=["rationale", "random", "both"],
        default="rationale",
    )
    parser.add_argument(
        "--output",
        default="temp_vs_twl_cr_0_95.csv",
    )
    parser.add_argument(
        "--design",
        choices=[
            "design_1_small",
            "design_2_medium",
            "design_3_large",
            "design_4_dense",
            "design_5_extreme",
            "all",
        ],
        default="all",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    runs = []
    if args.mode in {"rationale", "both"}:
        runs.append((rationale, "rationale"))
    if args.mode in {"random", "both"}:
        runs.append((random_init, "random"))

    selected_designs = []
    if args.design == "all":
        selected_designs = DESIGN_FILES
    else:
        selected_designs = [f"designs/{args.design}.txt"]

    row_count = 0
    with open(args.output, "w", newline="", encoding="utf-8") as f:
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
            ],
        )
        writer.writeheader()

        for module, placement_mode in runs:
            for design_path in selected_designs:
                rows = run_case(module, placement_mode, design_path)
                writer.writerows(rows)
                row_count += len(rows)
                f.flush()
                print(f"finished {placement_mode} {Path(design_path).name}: {len(rows)} rows")

    print(f"Wrote {args.output} with {row_count} rows.")


if __name__ == "__main__":
    main()
