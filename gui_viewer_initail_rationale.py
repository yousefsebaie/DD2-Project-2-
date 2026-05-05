import glob
import json
import math
import random
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse


MASTER_TILE = [
    ["T0", "T1", "T0", "T2", "T0"],
    ["T1", "T0", "T1", "T0", "T1"],
    ["T0", "T2", "T3", "T0", "T2"],
    ["T1", "T0", "T1", "T0", "T0"],
    ["T0", "T0", "T0", "T0", "T0"],
]


@dataclass
class Component:
    cid: int
    kind: str
    cell_type: Optional[str] = None
    x: Optional[int] = None
    y: Optional[int] = None


@dataclass
class Design:
    path: str
    num_components: int
    num_nets: int
    ny: int
    nx: int
    num_fixed_pins: int
    components: Dict[int, Component]
    nets: List[List[int]]
    warnings: List[str]


@dataclass
class PlacementRecord:
    cid: int
    cell_type: str
    x: int
    y: int
    estimate_x: float
    estimate_y: float
    order: int
    anchor_count: int
    pin_anchor_count: int
    used_fallback: bool


def clean_line(line: str) -> str:
    return line.strip()


def parse_netlist(path: str) -> Design:
    with open(path, "r", encoding="utf-8") as f:
        lines = []
        for line in f:
            cleaned = clean_line(line)
            if cleaned:
                lines.append(cleaned)

    if not lines:
        raise ValueError("Input file is empty.")

    header = lines[0].split()
    if len(header) != 5:
        raise ValueError("Header must be: NumCells NumNets ny nx NumFixedPins")

    num_components = int(header[0])
    num_nets = int(header[1])
    ny = int(header[2])
    nx = int(header[3])
    num_fixed_pins = int(header[4])

    components: Dict[int, Component] = {}
    warnings: List[str] = []
    index = 1

    for _ in range(num_components):
        parts = lines[index].split()
        index += 1

        if len(parts) == 4 and parts[3] == "P":
            cid = int(parts[0])
            x = int(parts[1])
            y = int(parts[2])
            components[cid] = Component(cid=cid, kind="pin", x=x, y=y)

            if not (x == 0 or y == 0 or x == nx - 1 or y == ny - 1):
                warnings.append(f"Pin {cid} is not on perimeter: ({x}, {y})")
        elif len(parts) == 2 and parts[1] in {"T0", "T1", "T2", "T3"}:
            cid = int(parts[0])
            components[cid] = Component(cid=cid, kind="cell", cell_type=parts[1])
        else:
            raise ValueError(f"Invalid component line: {' '.join(parts)}")

    nets: List[List[int]] = []
    for net_index in range(num_nets):
        parts = lines[index].split()
        index += 1
        declared_count = int(parts[0])
        net_ids = [int(x) for x in parts[1:]]

        if declared_count != len(net_ids):
            warnings.append(
                f"Net {net_index} says {declared_count} connections, "
                f"but has {len(net_ids)} IDs."
            )

        for cid in net_ids:
            if cid not in components:
                warnings.append(f"Net {net_index} references missing component ID {cid}")

        nets.append(net_ids)

    actual_pins = sum(1 for c in components.values() if c.kind == "pin")
    if actual_pins != num_fixed_pins:
        warnings.append(
            f"Header says {num_fixed_pins} fixed pins, but parsed {actual_pins}."
        )

    return Design(
        path=path,
        num_components=num_components,
        num_nets=num_nets,
        ny=ny,
        nx=nx,
        num_fixed_pins=num_fixed_pins,
        components=components,
        nets=nets,
        warnings=warnings,
    )


def is_perimeter(x: int, y: int, nx: int, ny: int) -> bool:
    return x == 0 or y == 0 or x == nx - 1 or y == ny - 1


def site_type_at(x: int, y: int, nx: int, ny: int) -> str:
    if is_perimeter(x, y, nx, ny):
        return "P"
    return MASTER_TILE[(y - 1) % 5][(x - 1) % 5]


def legal_sites_by_type(nx: int, ny: int) -> Dict[str, List[Tuple[int, int]]]:
    sites: Dict[str, List[Tuple[int, int]]] = {
        "T0": [],
        "T1": [],
        "T2": [],
        "T3": [],
    }
    for y in range(ny):
        for x in range(nx):
            stype = site_type_at(x, y, nx, ny)
            if stype in sites:
                sites[stype].append((x, y))
    return sites


def build_net_membership(design: Design) -> Dict[int, List[List[int]]]:
    memberships: Dict[int, List[List[int]]] = defaultdict(list)
    for net in design.nets:
        for cid in net:
            memberships[cid].append(net)
    return memberships


def nearest_legal_site(available_sites: List[Tuple[int, int]], estimate_x: float, estimate_y: float) -> Tuple[int, int]:
    best_site = available_sites[0]
    best_key = None

    for pos in available_sites:
        distance2 = (pos[0] - estimate_x) ** 2 + (pos[1] - estimate_y) ** 2
        manhattan = abs(pos[0] - estimate_x) + abs(pos[1] - estimate_y)
        current_key = (distance2, manhattan, pos[1], pos[0])
        if best_key is None or current_key < best_key:
            best_key = current_key
            best_site = pos

    return best_site


def initial_place(design: Design) -> Tuple[Dict[int, PlacementRecord], Dict[str, int]]:
    available_sites = legal_sites_by_type(design.nx, design.ny)
    net_membership = build_net_membership(design)
    known_positions: Dict[int, Tuple[float, float]] = {}
    for comp in design.components.values():
        if comp.kind == "pin":
            known_positions[comp.cid] = (float(comp.x), float(comp.y))

    unplaced = set()
    for comp in design.components.values():
        if comp.kind == "cell":
            unplaced.add(comp.cid)
    placements: Dict[int, PlacementRecord] = {}
    fallback_count = 0
    order = 0
    center_x = (design.nx - 1) / 2.0
    center_y = (design.ny - 1) / 2.0

    while unplaced:
        best_cid = None
        best_estimate_x = 0.0
        best_estimate_y = 0.0
        best_anchor_count = 0
        best_pin_anchor_count = 0

        for cid in sorted(unplaced):
            anchors: List[Tuple[float, float]] = []
            pin_anchor_count = 0
            for net in net_membership.get(cid, []):
                for other_cid in net:
                    if other_cid == cid or other_cid not in known_positions:
                        continue
                    anchors.append(known_positions[other_cid])
                    if design.components[other_cid].kind == "pin":
                        pin_anchor_count += 1

            if anchors:
                estimate_x = sum(x for x, _ in anchors) / len(anchors)
                estimate_y = sum(y for _, y in anchors) / len(anchors)
                anchor_count = len(anchors)

                should_update = False
                if best_cid is None:
                    should_update = True
                elif anchor_count > best_anchor_count:
                    should_update = True
                elif anchor_count == best_anchor_count and pin_anchor_count > best_pin_anchor_count:
                    should_update = True
                elif anchor_count == best_anchor_count and pin_anchor_count == best_pin_anchor_count and cid < best_cid:
                    should_update = True

                if should_update:
                    best_cid = cid
                    best_estimate_x = estimate_x
                    best_estimate_y = estimate_y
                    best_anchor_count = anchor_count
                    best_pin_anchor_count = pin_anchor_count

        if best_cid is not None:
            cid = best_cid
            estimate_x = best_estimate_x
            estimate_y = best_estimate_y
            anchor_count = best_anchor_count
            pin_anchor_count = best_pin_anchor_count
            used_fallback = False
        else:
            cid = min(unplaced)
            estimate_x = center_x
            estimate_y = center_y
            used_fallback = True
            anchor_count = 0
            pin_anchor_count = 0
            fallback_count += 1

        comp = design.components[cid]
        site = nearest_legal_site(available_sites[comp.cell_type], estimate_x, estimate_y)
        available_sites[comp.cell_type].remove(site)
        known_positions[cid] = (float(site[0]), float(site[1]))
        placements[cid] = PlacementRecord(
            cid=cid,
            cell_type=comp.cell_type,
            x=site[0],
            y=site[1],
            estimate_x=estimate_x,
            estimate_y=estimate_y,
            order=order,
            anchor_count=anchor_count,
            pin_anchor_count=pin_anchor_count,
            used_fallback=used_fallback,
        )
        unplaced.remove(cid)
        order += 1

    metadata = {
        "placed_cells": len(placements),
        "fallback_cells": fallback_count,
    }
    return placements, metadata


def build_position_map(design: Design, placements: Dict[int, PlacementRecord]) -> Dict[int, Tuple[int, int]]:
    positions: Dict[int, Tuple[int, int]] = {}

    for comp in design.components.values():
        if comp.kind == "pin":
            positions[comp.cid] = (comp.x, comp.y)

    for cid, record in placements.items():
        positions[cid] = (record.x, record.y)

    return positions


def net_hpwl(net: List[int], positions: Dict[int, Tuple[int, int]]) -> int:
    first_x, first_y = positions[net[0]]
    min_x = first_x
    max_x = first_x
    min_y = first_y
    max_y = first_y

    for cid in net[1:]:
        x, y = positions[cid]
        if x < min_x:
            min_x = x
        if x > max_x:
            max_x = x
        if y < min_y:
            min_y = y
        if y > max_y:
            max_y = y

    return (max_x - min_x) + (max_y - min_y)


def total_hpwl(design: Design, positions: Dict[int, Tuple[int, int]]) -> int:
    total = 0
    for net in design.nets:
        total += net_hpwl(net, positions)
    return total


def placement_to_cell_map(placements: Dict[int, PlacementRecord]) -> Dict[str, object]:
    placement_map = {}
    for record in placements.values():
        key = f"{record.x},{record.y}"
        placement_map[key] = {
            "cid": record.cid,
            "type": record.cell_type,
            "order": record.order,
            "estimate": [round(record.estimate_x, 3), round(record.estimate_y, 3)],
            "anchors": record.anchor_count,
            "pin_anchors": record.pin_anchor_count,
            "fallback": record.used_fallback,
        }
    return placement_map


def anneal_stream(
    design: Design,
    placements: Dict[int, PlacementRecord],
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

    legal_sites = legal_sites_by_type(design.nx, design.ny)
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

    current_positions = build_position_map(design, placements)
    current_cost = total_hpwl(design, current_positions)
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
            "best_cells": placement_to_cell_map(placements),
        }
        return

    initial_temperature = 500.0 * initial_cost
    # Using 5 x 10^-5 from the project formula.
    final_temperature = (5.0e-5 * initial_cost) / design.num_nets
    moves_per_temperature = 20 * len(placements)
    total_temperature_steps = 0
    probe_temperature = initial_temperature
    while probe_temperature > final_temperature:
        total_temperature_steps += 1
        probe_temperature *= cooling_rate
    total_moves = total_temperature_steps * moves_per_temperature

    rng = random.Random(0)
    net_membership = build_net_membership(design)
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
    }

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
                old_cost += net_hpwl(net, current_positions)

            current_positions[cid_a] = new_pos_a
            if not do_move:
                current_positions[cid_b] = new_pos_b

            new_cost = 0
            for net in affected_nets:
                new_cost += net_hpwl(net, current_positions)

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
                    best_cell_positions = dict(current_cell_positions)

                if do_move:
                    yield {
                        "kind": "move",
                        "cid": cid_a,
                        "x": current_positions[cid_a][0],
                        "y": current_positions[cid_a][1],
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
                    }
                else:
                    current_cell_positions[cid_b] = current_positions[cid_b]
                    yield {
                        "kind": "swap",
                        "cid_a": cid_a,
                        "cid_b": cid_b,
                        "x_a": current_positions[cid_a][0],
                        "y_a": current_positions[cid_a][1],
                        "x_b": current_positions[cid_b][0],
                        "y_b": current_positions[cid_b][1],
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
                    }
            else:
                current_positions[cid_a] = old_pos_a
                if not do_move:
                    current_positions[cid_b] = old_pos_b

        temperature *= cooling_rate
        temperature_steps += 1

    final_placements: Dict[int, PlacementRecord] = {}
    for cid, record in placements.items():
        x, y = best_cell_positions[cid]
        final_placements[cid] = PlacementRecord(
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
        "best_cells": placement_to_cell_map(final_placements),
    }


def design_summary(design: Design) -> Dict[str, object]:
    pins = []
    cells = []
    for comp in design.components.values():
        if comp.kind == "pin":
            pins.append(comp)
        elif comp.kind == "cell":
            cells.append(comp)

    cell_counts = Counter(c.cell_type for c in cells)
    site_counts = Counter()
    for y in range(design.ny):
        for x in range(design.nx):
            stype = site_type_at(x, y, design.nx, design.ny)
            if stype != "P":
                site_counts[stype] += 1

    net_degrees = Counter(len(net) for net in design.nets)
    pin_map = {}
    for comp in design.components.values():
        if comp.kind == "pin":
            key = f"{comp.x},{comp.y}"
            pin_map[key] = comp.cid

    placements, placement_meta = initial_place(design)
    placement_map = placement_to_cell_map(placements)
    initial_cost = total_hpwl(design, build_position_map(design, placements))

    cell_count_map = {}
    for cell_type in ["T0", "T1", "T2", "T3"]:
        cell_count_map[cell_type] = cell_counts[cell_type]

    site_count_map = {}
    for cell_type in ["T0", "T1", "T2", "T3"]:
        site_count_map[cell_type] = site_counts[cell_type]

    degree_map = {}
    for degree in sorted(net_degrees):
        degree_map[degree] = net_degrees[degree]

    return {
        "path": design.path,
        "basename": Path(design.path).name,
        "grid": {"nx": design.nx, "ny": design.ny},
        "num_components": design.num_components,
        "num_nets": design.num_nets,
        "num_fixed_pins": len(pins),
        "num_movable_cells": len(cells),
        "cell_counts": cell_count_map,
        "site_counts": site_count_map,
        "net_degrees": degree_map,
        "placement": placement_meta,
        "initial_cost": initial_cost,
        "warnings": design.warnings,
        "pins": pin_map,
        "initial_cells": placement_map,
    }


def build_design_list(design_files: List[str]) -> Dict[str, object]:
    designs = []
    for index, path in enumerate(design_files):
        designs.append(
            {
                "index": index,
                "basename": Path(path).name,
            }
        )
    return {"designs": designs}


HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Structured ASIC Viewer</title>
  <style>
    :root {
      --bg: #f6f1e8;
      --panel: rgba(255, 252, 247, 0.92);
      --ink: #1e2430;
      --muted: #5a6575;
      --line: #d2c4af;
      --grid-line: rgba(104, 88, 70, 0.26);
      --major-line: rgba(73, 58, 39, 0.48);
      --accent: #bc5b2c;
      --accent-soft: #f1c7a1;
      --t0: #ede7de;
      --t1: #aacdf5;
      --t2: #b4e4b8;
      --t3: #ffd778;
      --pin: #111111;
    }

    * {
      box-sizing: border-box;
    }

    body {
      margin: 0;
      font-family: "Trebuchet MS", "Segoe UI", sans-serif;
      color: var(--ink);
      background:
        radial-gradient(circle at top left, rgba(255, 223, 177, 0.65), transparent 38%),
        linear-gradient(135deg, #f7f2e9 0%, #ede4d6 48%, #e6d9c6 100%);
      min-height: 100vh;
    }

    .shell {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 360px;
      gap: 18px;
      padding: 18px;
      min-height: 100vh;
    }

    .panel {
      background: var(--panel);
      border: 1px solid rgba(106, 78, 46, 0.12);
      border-radius: 18px;
      box-shadow: 0 18px 40px rgba(73, 49, 28, 0.12);
      backdrop-filter: blur(12px);
    }

    .viewer-panel {
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }

    .viewer-grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 18px;
      padding: 14px 18px 0;
      flex: 1;
      min-height: 0;
    }

    .toolbar {
      display: flex;
      gap: 10px;
      align-items: center;
      padding: 16px 18px;
      border-bottom: 1px solid rgba(106, 78, 46, 0.12);
      flex-wrap: wrap;
    }

    h1 {
      margin: 0 18px 6px;
      padding-top: 18px;
      font-size: 1.6rem;
      letter-spacing: 0.02em;
    }

    .subhead {
      margin: 0 18px 12px;
      color: var(--muted);
      font-size: 0.96rem;
    }

    select, button {
      border: 1px solid var(--line);
      border-radius: 10px;
      padding: 10px 12px;
      font: inherit;
      background: white;
      color: var(--ink);
    }

    button {
      cursor: pointer;
      transition: transform 120ms ease, box-shadow 120ms ease;
    }

    button:hover {
      transform: translateY(-1px);
      box-shadow: 0 8px 18px rgba(79, 55, 31, 0.12);
    }

    .spacer {
      flex: 1;
    }

    .toggle {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 8px 10px;
      border-radius: 10px;
      background: rgba(255, 255, 255, 0.6);
      border: 1px solid rgba(106, 78, 46, 0.1);
    }

    .status-pill {
      display: inline-flex;
      align-items: center;
      padding: 8px 12px;
      border-radius: 999px;
      border: 1px solid rgba(106, 78, 46, 0.12);
      background: rgba(255, 255, 255, 0.72);
      color: var(--ink);
      font-size: 0.92rem;
    }

    .canvas-card {
      display: flex;
      flex-direction: column;
      min-height: 0;
    }

    .canvas-title {
      margin: 0 0 8px;
      font-size: 0.98rem;
      color: var(--muted);
    }

    .canvas-subtitle {
      margin: 0 0 10px;
      font-size: 0.9rem;
      color: var(--ink);
    }

    .canvas-wrap {
      overflow: auto;
      flex: 1;
      background:
        radial-gradient(circle at top left, rgba(255, 255, 255, 0.7), transparent 36%),
        linear-gradient(180deg, rgba(233, 224, 212, 0.75), rgba(243, 237, 228, 0.55));
      border-radius: 14px;
    }

    canvas {
      display: block;
      background:
        linear-gradient(180deg, rgba(255, 255, 255, 0.96), rgba(249, 246, 241, 0.96));
      border: 1px solid rgba(106, 78, 46, 0.12);
      border-radius: 14px;
      box-shadow:
        inset 0 0 0 1px rgba(230, 220, 205, 0.65),
        0 16px 30px rgba(89, 64, 39, 0.08);
      image-rendering: auto;
    }

    .status {
      padding: 12px 18px 16px;
      color: var(--muted);
      font-size: 0.95rem;
      border-top: 1px solid rgba(106, 78, 46, 0.12);
      background: linear-gradient(180deg, rgba(255, 255, 255, 0), rgba(240, 231, 220, 0.65));
    }

    .side-panel {
      padding: 18px;
      overflow: auto;
    }

    .card {
      background: rgba(255, 255, 255, 0.82);
      border: 1px solid rgba(106, 78, 46, 0.1);
      border-radius: 14px;
      padding: 14px;
      margin-bottom: 14px;
    }

    .card h2 {
      margin: 0 0 10px;
      font-size: 1rem;
    }

    .metric {
      display: flex;
      justify-content: space-between;
      gap: 10px;
      padding: 6px 0;
      border-bottom: 1px dashed rgba(106, 78, 46, 0.16);
    }

    .metric:last-child {
      border-bottom: none;
    }

    .mono {
      font-family: "SFMono-Regular", Consolas, monospace;
      font-size: 0.9rem;
      word-break: break-word;
    }

    .legend-row {
      display: flex;
      align-items: center;
      gap: 8px;
      padding: 4px 0;
    }

    .swatch {
      width: 16px;
      height: 16px;
      border-radius: 4px;
      border: 1px solid rgba(0, 0, 0, 0.12);
    }

    ul {
      margin: 8px 0 0;
      padding-left: 18px;
    }

    @media (max-width: 980px) {
      .shell {
        grid-template-columns: 1fr;
      }
    }
  </style>
</head>
<body>
  <div class="shell">
    <section class="panel viewer-panel">
      <h1>Structured ASIC Viewer</h1>
      <p class="subhead">Typed placement grid browser for the provided benchmark netlists.</p>
      <div class="toolbar">
        <label>
          <span>Design</span>
          <select id="designSelect"></select>
        </label>
        <button id="zoomOut">Zoom -</button>
        <button id="zoomIn">Zoom +</button>
        <button id="fit">Fit</button>
        <label class="toggle"><input id="gridToggle" type="checkbox" checked> Grid</label>
        <label class="toggle"><input id="coordsToggle" type="checkbox"> Coords</label>
        <div class="spacer"></div>
        <span class="status-pill" id="annealStatus">SA: idle</span>
        <span id="zoomLabel">Zoom 100%</span>
      </div>
      <div class="viewer-grid">
        <div class="canvas-card">
          <h2 class="canvas-title">Initial Placement</h2>
          <div class="canvas-subtitle" id="initialTwlLabel">Initial TWL: -</div>
          <div class="canvas-wrap">
            <canvas id="initialCanvas"></canvas>
          </div>
        </div>
        <div class="canvas-card">
          <h2 class="canvas-title">Simulated Annealing</h2>
          <div class="canvas-subtitle" id="saTwlLabel">Current TWL: -</div>
          <div class="canvas-wrap">
            <canvas id="saCanvas"></canvas>
          </div>
        </div>
      </div>
      <div class="status" id="statusLine">Loading designs...</div>
    </section>
    <aside class="panel side-panel">
      <div class="card">
        <h2>Summary</h2>
        <div id="summary"></div>
      </div>
      <div class="card">
        <h2>Legend</h2>
        <div class="legend-row"><span class="swatch" style="background: var(--pin);"></span> Fixed pin</div>
        <div class="legend-row"><span class="swatch" style="background: var(--t0);"></span> T0 site</div>
        <div class="legend-row"><span class="swatch" style="background: var(--t1);"></span> T1 site</div>
        <div class="legend-row"><span class="swatch" style="background: var(--t2);"></span> T2 site</div>
        <div class="legend-row"><span class="swatch" style="background: var(--t3);"></span> T3 site</div>
      </div>
      <div class="card">
        <h2>Warnings</h2>
        <div id="warnings"></div>
      </div>
    </aside>
  </div>
  <script>
    const TYPE_COLORS = {
      P: getComputedStyle(document.documentElement).getPropertyValue("--pin").trim(),
      T0: getComputedStyle(document.documentElement).getPropertyValue("--t0").trim(),
      T1: getComputedStyle(document.documentElement).getPropertyValue("--t1").trim(),
      T2: getComputedStyle(document.documentElement).getPropertyValue("--t2").trim(),
      T3: getComputedStyle(document.documentElement).getPropertyValue("--t3").trim()
    };
    const GRID_LINE = getComputedStyle(document.documentElement).getPropertyValue("--grid-line").trim();
    const MAJOR_LINE = getComputedStyle(document.documentElement).getPropertyValue("--major-line").trim();

    const masterTile = [
      ["T0", "T1", "T0", "T2", "T0"],
      ["T1", "T0", "T1", "T0", "T1"],
      ["T0", "T2", "T3", "T0", "T2"],
      ["T1", "T0", "T1", "T0", "T0"],
      ["T0", "T0", "T0", "T0", "T0"]
    ];

    const state = {
      zoom: 100,
      showGrid: true,
      showCoords: false,
      designList: [],
      designCache: {},
      currentIndex: 0,
      initialCells: {},
      saCells: {},
      annealMeta: null,
      eventSource: null,
      annealStartedAt: 0,
      elapsedTimer: null,
      lastGridDrawAt: 0,
      hoverActive: false
    };

    const initialCanvas = document.getElementById("initialCanvas");
    const initialCtx = initialCanvas.getContext("2d");
    const saCanvas = document.getElementById("saCanvas");
    const saCtx = saCanvas.getContext("2d");
    const select = document.getElementById("designSelect");
    const statusLine = document.getElementById("statusLine");
    const summary = document.getElementById("summary");
    const warningsBox = document.getElementById("warnings");
    const zoomLabel = document.getElementById("zoomLabel");
    const initialTwlLabel = document.getElementById("initialTwlLabel");
    const saTwlLabel = document.getElementById("saTwlLabel");
    const annealStatus = document.getElementById("annealStatus");

    function siteTypeAt(x, y, nx, ny) {
      if (x === 0 || y === 0 || x === nx - 1 || y === ny - 1) {
        return "P";
      }
      return masterTile[(y - 1) % 5][(x - 1) % 5];
    }

    function currentDesign() {
      return state.designCache[state.currentIndex];
    }

    function formatDuration(seconds) {
      const whole = Math.max(0, Math.floor(seconds));
      const minutes = Math.floor(whole / 60);
      const secs = whole % 60;
      return `${minutes}:${String(secs).padStart(2, "0")}`;
    }

    function defaultStatusText() {
      if (state.eventSource) {
        return "Simulated annealing is running. Move over the grids to inspect sites, fixed pins, and placed cells.";
      }
      return "Move over the grids to inspect sites, fixed pins, and placed cells.";
    }

    function loadDesign(index) {
      state.currentIndex = index;
      state.initialCells = {};
      state.saCells = {};
      state.annealMeta = null;

      if (state.eventSource) {
        state.eventSource.close();
        state.eventSource = null;
      }
      if (state.elapsedTimer) {
        clearInterval(state.elapsedTimer);
        state.elapsedTimer = null;
      }
      state.annealStartedAt = 0;
      state.hoverActive = false;
      annealStatus.textContent = "SA: idle";

      if (state.designCache[index]) {
        applyLoadedDesign(state.designCache[index]);
        return;
      }

      statusLine.textContent = "Loading selected design...";
      fetch(`/api/design?index=${index}`)
        .then((response) => response.json())
        .then((design) => {
          state.designCache[index] = design;
          applyLoadedDesign(design);
        })
        .catch((error) => {
          statusLine.textContent = `Failed to load selected design: ${error}`;
        });
    }

    function applyLoadedDesign(design) {
      state.initialCells = JSON.parse(JSON.stringify(design.initial_cells));
      state.saCells = JSON.parse(JSON.stringify(design.initial_cells));
      state.annealMeta = {
        initial_cost: design.initial_cost,
        best_cost: design.initial_cost,
        current_cost: design.initial_cost,
        cooling_rate: 0.95,
        moves_per_temperature: 0,
        temperature_steps: 0,
        accepted_moves: 0,
        attempted_moves: 0
      };
      draw();
      startAnnealing(state.currentIndex);
    }

    function startAnnealing(index) {
      statusLine.textContent = "Running simulated annealing...";
      annealStatus.textContent = "SA: running";
      state.annealStartedAt = performance.now();
      if (state.elapsedTimer) {
        clearInterval(state.elapsedTimer);
      }
      state.elapsedTimer = setInterval(function () {
        if (state.annealMeta && state.annealStartedAt > 0 && state.eventSource) {
          state.annealMeta.live_elapsed_seconds = (performance.now() - state.annealStartedAt) / 1000.0;
          updatePanels();
        }
      }, 200);
      state.eventSource = new EventSource(`/api/anneal?index=${index}`);

      state.eventSource.onmessage = function (event) {
        const message = JSON.parse(event.data);

        if (message.kind === "start") {
          state.annealMeta = Object.assign({}, state.annealMeta || {}, message);
          draw();
          return;
        }

        if (message.kind === "swap") {
          applySwapMessage(message);
          state.annealMeta = Object.assign({}, state.annealMeta || {}, message);
          redrawForSwap();
          return;
        }

        if (message.kind === "move") {
          applyMoveMessage(message);
          state.annealMeta = Object.assign({}, state.annealMeta || {}, message);
          redrawForSwap();
          return;
        }

        if (message.kind === "done") {
          state.annealMeta = Object.assign({}, state.annealMeta || {}, message);
          state.saCells = message.best_cells;
          statusLine.textContent = "Simulated annealing finished.";
          annealStatus.textContent = "SA: done";
          if (state.elapsedTimer) {
            clearInterval(state.elapsedTimer);
            state.elapsedTimer = null;
          }
          draw();
          state.eventSource.close();
          state.eventSource = null;
        }
      };

      state.eventSource.onerror = function () {
        statusLine.textContent = "Annealing stream ended.";
        annealStatus.textContent = "SA: done";
        if (state.eventSource) {
          state.eventSource.close();
          state.eventSource = null;
        }
        if (state.elapsedTimer) {
          clearInterval(state.elapsedTimer);
          state.elapsedTimer = null;
        }
      };
    }

    function redrawForSwap() {
      updatePanels();
      const now = performance.now();
      if (now - state.lastGridDrawAt >= 150) {
        draw();
      }
    }

    function applySwapMessage(message) {
      let cellA = null;
      let cellB = null;
      let keyA = "";
      let keyB = "";

      for (const [key, cell] of Object.entries(state.saCells)) {
        if (cell.cid === message.cid_a) {
          cellA = cell;
          keyA = key;
        } else if (cell.cid === message.cid_b) {
          cellB = cell;
          keyB = key;
        }
      }

      if (!cellA || !cellB) {
        return;
      }

      delete state.saCells[keyA];
      delete state.saCells[keyB];
      state.saCells[`${message.x_a},${message.y_a}`] = cellA;
      state.saCells[`${message.x_b},${message.y_b}`] = cellB;
    }

    function applyMoveMessage(message) {
      let movedCell = null;
      let oldKey = "";

      for (const [key, cell] of Object.entries(state.saCells)) {
        if (cell.cid === message.cid) {
          movedCell = cell;
          oldKey = key;
          break;
        }
      }

      if (!movedCell) {
        return;
      }

      delete state.saCells[oldKey];
      state.saCells[`${message.x},${message.y}`] = movedCell;
    }

    function baseCellSize(design) {
      const maxDim = Math.max(design.grid.nx, design.grid.ny);
      return Math.max(8, Math.min(16, Math.floor(700 / maxDim)));
    }

    function cellSize(design) {
      return Math.max(4, Math.floor(baseCellSize(design) * state.zoom / 100));
    }

    function configureCanvas(canvas, ctx2d, pixelWidth, pixelHeight) {
      const dpr = window.devicePixelRatio || 1;
      canvas.width = Math.max(1, Math.floor(pixelWidth * dpr));
      canvas.height = Math.max(1, Math.floor(pixelHeight * dpr));
      canvas.style.width = `${pixelWidth}px`;
      canvas.style.height = `${pixelHeight}px`;
      ctx2d.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx2d.imageSmoothingEnabled = false;
    }

    function fillSite(ctx2d, x1, y1, size, siteType) {
      ctx2d.fillStyle = TYPE_COLORS[siteType];
      ctx2d.fillRect(x1, y1, size, size);

      if (size >= 8 && siteType !== "P") {
        ctx2d.fillStyle = "rgba(255, 255, 255, 0.24)";
        const inset = Math.max(1, Math.floor(size * 0.18));
        const inner = Math.max(2, size - inset * 2);
        ctx2d.fillRect(x1 + inset, y1 + inset, inner, inner);
      }
    }

    function strokeGrid(ctx2d, design, size) {
      if (!state.showGrid) {
        return;
      }

      ctx2d.save();
      ctx2d.beginPath();
      ctx2d.strokeStyle = GRID_LINE;
      ctx2d.lineWidth = 1;

      for (let x = 0; x <= design.grid.nx; x++) {
        const lineX = Math.round(x * size) + 0.5;
        ctx2d.moveTo(lineX, 0);
        ctx2d.lineTo(lineX, design.grid.ny * size);
      }

      for (let y = 0; y <= design.grid.ny; y++) {
        const lineY = Math.round(y * size) + 0.5;
        ctx2d.moveTo(0, lineY);
        ctx2d.lineTo(design.grid.nx * size, lineY);
      }
      ctx2d.stroke();

      if (size >= 8) {
        ctx2d.beginPath();
        ctx2d.strokeStyle = MAJOR_LINE;
        for (let x = 0; x <= design.grid.nx; x++) {
          if (x % 5 !== 1 && x !== 0 && x !== design.grid.nx) {
            continue;
          }
          const lineX = Math.round(x * size) + 0.5;
          ctx2d.moveTo(lineX, 0);
          ctx2d.lineTo(lineX, design.grid.ny * size);
        }
        for (let y = 0; y <= design.grid.ny; y++) {
          if (y % 5 !== 1 && y !== 0 && y !== design.grid.ny) {
            continue;
          }
          const lineY = Math.round(y * size) + 0.5;
          ctx2d.moveTo(0, lineY);
          ctx2d.lineTo(design.grid.nx * size, lineY);
        }
        ctx2d.stroke();
      }
      ctx2d.restore();
    }

    function renderSummary(design) {
      const rows = [
        ["Components", String(design.num_components)],
        ["Nets", String(design.num_nets)],
        ["Fixed pins", String(design.num_fixed_pins)],
        ["Movable cells", String(design.num_movable_cells)],
        ["Placed cells", String(design.placement.placed_cells)],
        ["Fallback placements", String(design.placement.fallback_cells)],
        ["Initial TWL", String(design.initial_cost)]
      ];

      if (state.annealMeta) {
        rows.push(["Current SA TWL", String(state.annealMeta.current_cost)]);
        rows.push(["Best SA TWL", String(state.annealMeta.best_cost)]);
        rows.push(["Cooling rate", String(state.annealMeta.cooling_rate)]);
        rows.push(["Moves / temp", String(state.annealMeta.moves_per_temperature)]);
        rows.push(["Total moves", String(state.annealMeta.total_moves)]);
        rows.push(["Moves left", String(state.annealMeta.moves_left)]);
        rows.push(["Temp steps", String(state.annealMeta.temperature_steps)]);
        rows.push(["Accepted moves", String(state.annealMeta.accepted_moves)]);
        if (state.eventSource && state.annealMeta.live_elapsed_seconds !== undefined) {
          rows.push(["Time so far", formatDuration(state.annealMeta.live_elapsed_seconds)]);
        }
        if (state.annealMeta.elapsed_seconds !== undefined) {
          rows.push(["SA time", formatDuration(state.annealMeta.elapsed_seconds)]);
        }
      }

      for (const type of ["T0", "T1", "T2", "T3"]) {
        rows.push([`Cells ${type}`, String(design.cell_counts[type])]);
      }
      for (const [degree, count] of Object.entries(design.net_degrees)) {
        rows.push([`${degree}-pin nets`, String(count)]);
      }

      let html = "";
      for (const row of rows) {
        const label = row[0];
        const value = row[1];
        html += `<div class="metric"><span>${label}</span><strong class="mono">${value}</strong></div>`;
      }
      summary.innerHTML = html;

      if (design.warnings.length === 0) {
        warningsBox.innerHTML = "<div class='mono'>none</div>";
      } else {
        let warningsHtml = "<ul>";
        for (const warning of design.warnings) {
          warningsHtml += `<li>${warning}</li>`;
        }
        warningsHtml += "</ul>";
        warningsBox.innerHTML = warningsHtml;
      }
    }

    function drawGrid(canvas, ctx2d, design, cells) {
      const size = cellSize(design);
      const logicalWidth = design.grid.nx * size;
      const logicalHeight = design.grid.ny * size;
      configureCanvas(canvas, ctx2d, logicalWidth, logicalHeight);
      ctx2d.clearRect(0, 0, logicalWidth, logicalHeight);

      for (let y = 0; y < design.grid.ny; y++) {
        for (let x = 0; x < design.grid.nx; x++) {
          const siteType = siteTypeAt(x, y, design.grid.nx, design.grid.ny);
          const x1 = x * size;
          const y1 = y * size;
          fillSite(ctx2d, x1, y1, size, siteType);

          if (state.showCoords && size >= 14) {
            ctx2d.fillStyle = "#6a6a6a";
            ctx2d.font = `${Math.max(5, Math.floor(size / 4))}px monospace`;
            ctx2d.textAlign = "center";
            ctx2d.textBaseline = "middle";
            ctx2d.fillText(`${x},${y}`, x1 + size / 2, y1 + size / 2);
          }
        }
      }
      strokeGrid(ctx2d, design, size);

      for (const [key, cell] of Object.entries(cells)) {
        const [x, y] = key.split(",").map(Number);
        const x1 = x * size;
        const y1 = y * size;
        const inset = Math.max(1, Math.floor(size * 0.22));
        const inner = Math.max(2, size - inset * 2);
        ctx2d.fillStyle = cell.fallback ? "rgba(188, 91, 44, 0.92)" : "rgba(33, 44, 61, 0.88)";
        ctx2d.fillRect(x1 + inset, y1 + inset, inner, inner);

        if (size >= 12) {
          ctx2d.strokeStyle = "rgba(255, 255, 255, 0.5)";
          ctx2d.lineWidth = 1;
          ctx2d.strokeRect(x1 + inset + 0.5, y1 + inset + 0.5, Math.max(1, inner - 1), Math.max(1, inner - 1));
        }
      }

      for (const [key] of Object.entries(design.pins)) {
        const [x, y] = key.split(",").map(Number);
        const x1 = x * size;
        const y1 = y * size;
        ctx2d.fillStyle = TYPE_COLORS.P;
        ctx2d.fillRect(x1, y1, size, size);
        if (size >= 12) {
          ctx2d.strokeStyle = "rgba(255, 255, 255, 0.28)";
          ctx2d.lineWidth = 1;
          ctx2d.strokeRect(x1 + 1, y1 + 1, Math.max(1, size - 2), Math.max(1, size - 2));
        }
        if (size >= 10) {
          ctx2d.fillStyle = "white";
          ctx2d.font = `bold ${Math.max(6, Math.floor(size / 2))}px sans-serif`;
          ctx2d.textAlign = "center";
          ctx2d.textBaseline = "middle";
          ctx2d.fillText("P", x1 + size / 2, y1 + size / 2);
        }
      }
    }

    function draw() {
      const design = currentDesign();
      if (!design) {
        return;
      }

      drawGrid(initialCanvas, initialCtx, design, state.initialCells);
      drawGrid(saCanvas, saCtx, design, state.saCells);
      state.lastGridDrawAt = performance.now();
      updatePanels();
    }

    function updatePanels() {
      const design = currentDesign();
      if (!design) {
        return;
      }

      zoomLabel.textContent = `Zoom ${state.zoom}%`;
      initialTwlLabel.textContent = `Initial TWL: ${design.initial_cost}`;
      if (state.annealMeta) {
        saTwlLabel.textContent = `Current TWL: ${state.annealMeta.current_cost}`;
        if (state.annealMeta.moves_left !== undefined) {
          saTwlLabel.textContent += ` | Moves left: ${state.annealMeta.moves_left}`;
        }
        if (state.eventSource && state.annealMeta.live_elapsed_seconds !== undefined) {
          saTwlLabel.textContent += ` | Time so far: ${formatDuration(state.annealMeta.live_elapsed_seconds)}`;
        }
        if (state.annealMeta.elapsed_seconds !== undefined) {
          saTwlLabel.textContent += ` | Time: ${formatDuration(state.annealMeta.elapsed_seconds)}`;
        }
      } else {
        saTwlLabel.textContent = "Current TWL: -";
      }

      renderSummary(design);
      if (!state.hoverActive) {
        statusLine.textContent = defaultStatusText();
      }
    }

    function clampZoom(nextZoom) {
      state.zoom = Math.max(50, Math.min(250, nextZoom));
    }

    function handleCanvasMove(canvas, cells, event) {
      const design = currentDesign();
      if (!design) {
        return;
      }
      state.hoverActive = true;

      const rect = canvas.getBoundingClientRect();
      const size = cellSize(design);
      const x = Math.floor((event.clientX - rect.left) / size);
      const y = Math.floor((event.clientY - rect.top) / size);

      if (x < 0 || y < 0 || x >= design.grid.nx || y >= design.grid.ny) {
        statusLine.textContent = "Outside design bounds.";
        return;
      }

      const siteType = siteTypeAt(x, y, design.grid.nx, design.grid.ny);
      const pinId = design.pins[`${x},${y}`];
      const cell = cells[`${x},${y}`];
      if (pinId !== undefined) {
        statusLine.textContent = `(${x}, ${y}) site=${siteType} fixed pin id=${pinId}`;
        return;
      }
      if (cell !== undefined) {
        statusLine.textContent =
          `(${x}, ${y}) site=${siteType} cell id=${cell.cid} type=${cell.type} order=${cell.order} anchors=${cell.anchors} estimate=(${cell.estimate[0]}, ${cell.estimate[1]})` +
          (cell.fallback ? " fallback=yes" : "");
        return;
      }
      statusLine.textContent = `(${x}, ${y}) site=${siteType}`;
    }

    initialCanvas.addEventListener("mousemove", function (event) {
      handleCanvasMove(initialCanvas, state.initialCells, event);
    });

    saCanvas.addEventListener("mousemove", function (event) {
      handleCanvasMove(saCanvas, state.saCells, event);
    });

    initialCanvas.addEventListener("mouseleave", function () {
      state.hoverActive = false;
      statusLine.textContent = defaultStatusText();
    });

    saCanvas.addEventListener("mouseleave", function () {
      state.hoverActive = false;
      statusLine.textContent = defaultStatusText();
    });

    document.getElementById("zoomIn").addEventListener("click", function () {
      clampZoom(state.zoom + 10);
      draw();
    });

    document.getElementById("zoomOut").addEventListener("click", function () {
      clampZoom(state.zoom - 10);
      draw();
    });

    document.getElementById("fit").addEventListener("click", function () {
      state.zoom = 100;
      draw();
    });

    document.getElementById("gridToggle").addEventListener("change", function (event) {
      state.showGrid = event.target.checked;
      draw();
    });

    document.getElementById("coordsToggle").addEventListener("change", function (event) {
      state.showCoords = event.target.checked;
      draw();
    });

    select.addEventListener("change", function () {
      loadDesign(Number(select.value));
    });

    fetch("/api/designs")
      .then((response) => response.json())
      .then((payload) => {
        state.designList = payload.designs;
        let options = "";
        for (let index = 0; index < payload.designs.length; index += 1) {
          const design = payload.designs[index];
          options += `<option value="${design.index}">${design.basename}</option>`;
        }
        select.innerHTML = options;
        loadDesign(0);
      })
      .catch((error) => {
        statusLine.textContent = `Failed to load design data: ${error}`;
      });

    window.addEventListener("resize", function () {
      if (currentDesign()) {
        draw();
      }
    });
  </script>
</body>
</html>
"""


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
            body = build_design_list(self.design_files)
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
                design = parse_netlist(self.design_files[index])
                self.design_cache[index] = design_summary(design)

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

            design = parse_netlist(self.design_files[index])
            placements, _ = initial_place(design)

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
            port = int(sys.argv[2]) if len(sys.argv) > 2 else 8000
    else:
        port = 8000

    if not design_files:
        print("No design files found.")
        print("Put your files inside the designs/ folder.")
        print("Example: designs/design_1_small.txt")
        sys.exit(1)

    ViewerHandler.design_files = design_files
    ViewerHandler.design_cache = {}
    server = ThreadingHTTPServer(("127.0.0.1", port), ViewerHandler)
    print(f"Structured ASIC web UI running at http://127.0.0.1:{port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
