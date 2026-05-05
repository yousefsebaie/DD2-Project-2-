import glob
import json
import math
import random
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import gui_viewer_initial_random as base


GREEDY_CANDIDATE_COUNT = 8

HTML_PAGE = (
    base.HTML_PAGE
    .replace("Structured ASIC Viewer", "Structured ASIC Viewer - Optimized")
    .replace(
        "Typed placement grid browser for the provided benchmark netlists.",
        "Random initial placement with greedy multi-proposal simulated annealing.",
    )
)


def affected_nets_for_cells(
    net_membership: Dict[int, List[List[int]]],
    cid_a: int,
    cid_b: Optional[int] = None,
) -> List[List[int]]:
    affected_nets: List[List[int]] = []
    seen_nets = set()

    for net in net_membership[cid_a]:
        net_id = id(net)
        if net_id not in seen_nets:
            seen_nets.add(net_id)
            affected_nets.append(net)

    if cid_b is not None:
        for net in net_membership[cid_b]:
            net_id = id(net)
            if net_id not in seen_nets:
                seen_nets.add(net_id)
                affected_nets.append(net)

    return affected_nets


def evaluate_candidate(
    current_positions: Dict[int, Tuple[int, int]],
    net_membership: Dict[int, List[List[int]]],
    cid_a: int,
    new_pos_a: Tuple[int, int],
    cid_b: Optional[int] = None,
    new_pos_b: Optional[Tuple[int, int]] = None,
) -> Tuple[int, List[List[int]]]:
    affected_nets = affected_nets_for_cells(net_membership, cid_a, cid_b)

    old_cost = 0
    for net in affected_nets:
        old_cost += base.net_hpwl(net, current_positions)

    old_pos_a = current_positions[cid_a]
    current_positions[cid_a] = new_pos_a

    old_pos_b = None
    if cid_b is not None and new_pos_b is not None:
        old_pos_b = current_positions[cid_b]
        current_positions[cid_b] = new_pos_b

    new_cost = 0
    for net in affected_nets:
        new_cost += base.net_hpwl(net, current_positions)

    current_positions[cid_a] = old_pos_a
    if cid_b is not None and old_pos_b is not None:
        current_positions[cid_b] = old_pos_b

    return new_cost - old_cost, affected_nets


def sample_candidate(
    rng: random.Random,
    movable_types: List[str],
    type_cells: Dict[str, List[int]],
    empty_sites: Dict[str, List[Tuple[int, int]]],
):
    cell_type = rng.choice(movable_types)
    cells = type_cells[cell_type]
    can_swap = len(cells) >= 2
    can_move = len(empty_sites[cell_type]) >= 1

    do_move = False
    if can_move and can_swap:
        do_move = rng.random() < 0.5
    elif can_move:
        do_move = True

    if do_move:
        cid_a = cells[rng.randrange(len(cells))]
        return {
            "kind": "move",
            "cell_type": cell_type,
            "cid_a": cid_a,
            "cid_b": None,
            "new_pos_a": empty_sites[cell_type][rng.randrange(len(empty_sites[cell_type]))],
            "new_pos_b": None,
        }

    first_index = rng.randrange(len(cells))
    second_index = rng.randrange(len(cells))
    while second_index == first_index:
        second_index = rng.randrange(len(cells))

    cid_a = cells[first_index]
    cid_b = cells[second_index]
    return {
        "kind": "swap",
        "cell_type": cell_type,
        "cid_a": cid_a,
        "cid_b": cid_b,
        "new_pos_a": None,
        "new_pos_b": None,
    }


def anneal_stream(
    design: base.Design,
    placements: Dict[int, base.PlacementRecord],
    cooling_rate: float = 0.95,
):
    algorithm_start = time.perf_counter()
    type_cells: Dict[str, List[int]] = {
        "T0": [],
        "T1": [],
        "T2": [],
        "T3": [],
    }
    for cid, record in placements.items():
        type_cells[record.cell_type].append(cid)

    legal_sites = base.legal_sites_by_type(design.nx, design.ny)
    empty_sites: Dict[str, List[Tuple[int, int]]] = {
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

    current_positions = base.build_position_map(design, placements)
    current_cost = base.total_hpwl(design, current_positions)
    initial_cost = current_cost

    if not movable_types or current_cost == 0 or design.num_nets == 0:
        yield {
            "kind": "done",
            "initial_cost": initial_cost,
            "best_cost": current_cost,
            "current_cost": current_cost,
            "cooling_rate": cooling_rate,
            "initial_temperature": 0.0,
            "final_temperature": 0.0,
            "moves_per_temperature": 0,
            "temperature_steps": 0,
            "accepted_moves": 0,
            "attempted_moves": 0,
            "elapsed_seconds": 0.0,
            "best_cells": base.placement_to_cell_map(placements),
        }
        return

    initial_temperature = 500.0 * initial_cost
    final_temperature = (5.0e-5 * initial_cost) / design.num_nets
    moves_per_temperature = 20 * len(placements)
    total_temperature_steps = 0
    probe_temperature = initial_temperature
    while probe_temperature > final_temperature:
        total_temperature_steps += 1
        probe_temperature *= cooling_rate
    total_moves = total_temperature_steps * moves_per_temperature

    rng = random.Random(0)
    net_membership = base.build_net_membership(design)
    current_cell_positions: Dict[int, Tuple[int, int]] = {}
    for cid, record in placements.items():
        current_cell_positions[cid] = (record.x, record.y)

    best_cell_positions = dict(current_cell_positions)
    best_cost = current_cost
    accepted_moves = 0
    attempted_moves = 0
    temperature_steps = 0
    temperature = initial_temperature

    yield {
        "kind": "start",
        "initial_cost": initial_cost,
        "current_cost": current_cost,
        "best_cost": best_cost,
        "cooling_rate": cooling_rate,
        "initial_temperature": initial_temperature,
        "final_temperature": final_temperature,
        "moves_per_temperature": moves_per_temperature,
        "total_moves": total_moves,
        "moves_left": total_moves,
        "candidate_batch_size": GREEDY_CANDIDATE_COUNT,
    }

    while temperature > final_temperature:
        for _ in range(moves_per_temperature):
            best_candidate = None
            best_delta = None

            for _ in range(GREEDY_CANDIDATE_COUNT):
                candidate = sample_candidate(rng, movable_types, type_cells, empty_sites)
                cid_a = candidate["cid_a"]
                cid_b = candidate["cid_b"]

                if candidate["kind"] == "move":
                    delta, _ = evaluate_candidate(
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
                    delta, _ = evaluate_candidate(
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
            old_pos_b = current_positions[cid_b] if cid_b is not None else None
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
                best_cell_positions = dict(current_cell_positions)

            if best_candidate["kind"] == "move":
                yield {
                    "kind": "move",
                    "cid": cid_a,
                    "x": new_pos_a[0],
                    "y": new_pos_a[1],
                    "current_cost": current_cost,
                    "best_cost": best_cost,
                    "temperature": temperature,
                    "cooling_rate": cooling_rate,
                    "moves_per_temperature": moves_per_temperature,
                    "temperature_steps": temperature_steps,
                    "total_moves": total_moves,
                    "moves_left": max(0, total_moves - attempted_moves),
                    "accepted_moves": accepted_moves,
                    "attempted_moves": attempted_moves,
                    "candidate_batch_size": GREEDY_CANDIDATE_COUNT,
                }
            else:
                yield {
                    "kind": "swap",
                    "cid_a": cid_a,
                    "cid_b": cid_b,
                    "x_a": new_pos_a[0],
                    "y_a": new_pos_a[1],
                    "x_b": new_pos_b[0],
                    "y_b": new_pos_b[1],
                    "current_cost": current_cost,
                    "best_cost": best_cost,
                    "temperature": temperature,
                    "cooling_rate": cooling_rate,
                    "moves_per_temperature": moves_per_temperature,
                    "temperature_steps": temperature_steps,
                    "total_moves": total_moves,
                    "moves_left": max(0, total_moves - attempted_moves),
                    "accepted_moves": accepted_moves,
                    "attempted_moves": attempted_moves,
                    "candidate_batch_size": GREEDY_CANDIDATE_COUNT,
                }

        temperature *= cooling_rate
        temperature_steps += 1

    final_placements: Dict[int, base.PlacementRecord] = {}
    for cid, record in placements.items():
        x, y = best_cell_positions[cid]
        final_placements[cid] = base.PlacementRecord(
            cid=record.cid,
            cell_type=record.cell_type,
            x=x,
            y=y,
            estimate_x=record.estimate_x,
            estimate_y=record.estimate_y,
            order=record.order,
            anchor_count=record.anchor_count,
            pin_anchor_count=record.pin_anchor_count,
            used_fallback=record.used_fallback,
        )

    yield {
        "kind": "done",
        "initial_cost": initial_cost,
        "best_cost": best_cost,
        "current_cost": current_cost,
        "cooling_rate": cooling_rate,
        "initial_temperature": initial_temperature,
        "final_temperature": final_temperature,
        "moves_per_temperature": moves_per_temperature,
        "temperature_steps": temperature_steps,
        "total_moves": total_moves,
        "moves_left": max(0, total_moves - attempted_moves),
        "accepted_moves": accepted_moves,
        "attempted_moves": attempted_moves,
        "elapsed_seconds": time.perf_counter() - algorithm_start,
        "best_cells": base.placement_to_cell_map(final_placements),
        "candidate_batch_size": GREEDY_CANDIDATE_COUNT,
    }


class ViewerHandler(BaseHTTPRequestHandler):
    design_files: List[str] = []
    design_cache: Dict[int, Dict[str, object]] = {}

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(HTML_PAGE.encode("utf-8"))
            return

        if parsed.path == "/api/designs":
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            body = base.build_design_list(self.design_files)
            self.wfile.write(json.dumps(body).encode("utf-8"))
            return

        if parsed.path == "/api/design":
            query = parse_qs(parsed.query)
            index_values = query.get("index", [])
            if not index_values:
                self.send_response(400)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"Missing design index")
                return

            try:
                index = int(index_values[0])
            except ValueError:
                self.send_response(400)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"Invalid design index")
                return

            if index < 0 or index >= len(self.design_files):
                self.send_response(404)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"Design not found")
                return

            if index not in self.design_cache:
                design = base.parse_netlist(self.design_files[index])
                self.design_cache[index] = base.design_summary(design)

            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps(self.design_cache[index]).encode("utf-8"))
            return

        if parsed.path == "/api/anneal":
            query = parse_qs(parsed.query)
            index_values = query.get("index", [])
            if not index_values:
                self.send_response(400)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"Missing design index")
                return

            try:
                index = int(index_values[0])
            except ValueError:
                self.send_response(400)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"Invalid design index")
                return

            if index < 0 or index >= len(self.design_files):
                self.send_response(404)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"Design not found")
                return

            design = base.parse_netlist(self.design_files[index])
            placements, _ = base.initial_place(design)

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()

            try:
                for message in anneal_stream(design, placements):
                    payload = json.dumps(message)
                    self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            return

        if parsed.path == "/health":
            query = parse_qs(parsed.query)
            body = {
                "status": "ok",
                "design_count": len(self.design_files),
                "requested": query,
            }
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode("utf-8"))
            return

        self.send_response(404)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Not found")

    def log_message(self, fmt: str, *args) -> None:
        return


def main() -> None:
    design_files = sorted(glob.glob("designs/*.txt"))

    if len(sys.argv) > 1:
        if sys.argv[1].isdigit():
            port = int(sys.argv[1])
        else:
            design_files = [sys.argv[1]] + [f for f in design_files if f != sys.argv[1]]
            port = int(sys.argv[2]) if len(sys.argv) > 2 else 8002
    else:
        port = 8002

    if not design_files:
        print("No design files found.")
        print("Put your files inside the designs/ folder.")
        print("Example: designs/design_1_small.txt")
        sys.exit(1)

    ViewerHandler.design_files = design_files
    ViewerHandler.design_cache = {}
    server = ThreadingHTTPServer(("127.0.0.1", port), ViewerHandler)
    print(f"Structured ASIC optimized web UI running at http://127.0.0.1:{port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
