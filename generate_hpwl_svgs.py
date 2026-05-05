import csv
import html
from pathlib import Path


CSV_FILES = sorted(Path("experiments").glob("**/*.csv"))

WIDTH = 1200
HEIGHT = 700
MARGIN_LEFT = 110
MARGIN_RIGHT = 40
MARGIN_TOP = 60
MARGIN_BOTTOM = 90


def read_rows(csv_path: Path):
    rows = []
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(
                {
                    "temperature_step": int(row["temperature_step"]),
                    "current_twl": float(row["current_twl"]),
                    "best_twl": float(row["best_twl"]),
                    "design": row["design"],
                    "placement_mode": row["placement_mode"],
                }
            )
    return rows


def scale_x(value: float, min_x: float, max_x: float):
    plot_width = WIDTH - MARGIN_LEFT - MARGIN_RIGHT
    if max_x == min_x:
        return MARGIN_LEFT
    return MARGIN_LEFT + ((value - min_x) / (max_x - min_x)) * plot_width


def scale_y(value: float, min_y: float, max_y: float):
    plot_height = HEIGHT - MARGIN_TOP - MARGIN_BOTTOM
    if max_y == min_y:
        return HEIGHT - MARGIN_BOTTOM
    return HEIGHT - MARGIN_BOTTOM - ((value - min_y) / (max_y - min_y)) * plot_height


def build_polyline(rows, key, min_x, max_x, min_y, max_y):
    points = []
    for row in rows:
        x = scale_x(row["temperature_step"], min_x, max_x)
        y = scale_y(row[key], min_y, max_y)
        points.append(f"{x:.2f},{y:.2f}")
    return " ".join(points)


def tick_values(min_value: float, max_value: float, count: int):
    if count <= 1 or max_value == min_value:
        return [min_value]
    step = (max_value - min_value) / (count - 1)
    values = []
    for i in range(count):
        values.append(min_value + i * step)
    return values


def y_tick_values(min_value: float, max_value: float, count: int):
    if count <= 1 or max_value == min_value:
        return [min_value]

    values = [min_value]
    for i in range(1, count - 1):
        fraction = i / (count - 1)
        value = min_value + (max_value - min_value) * fraction
        values.append(float(int(round(value))))
    values.append(max_value)
    return values


def format_tick(value: float):
    rounded = round(value)
    if abs(value - rounded) < 1e-9:
        return str(int(rounded))
    return f"{value:.2f}"


def generate_svg(csv_path: Path):
    rows = read_rows(csv_path)
    if not rows:
        return

    min_x = min(row["temperature_step"] for row in rows)
    max_x = max(row["temperature_step"] for row in rows)
    min_y = min(row["best_twl"] for row in rows)
    max_y = max(max(row["current_twl"], row["best_twl"]) for row in rows)

    current_polyline = build_polyline(rows, "current_twl", min_x, max_x, min_y, max_y)
    best_polyline = build_polyline(rows, "best_twl", min_x, max_x, min_y, max_y)

    design_name = rows[0]["design"]
    placement_mode = rows[0]["placement_mode"].capitalize()
    title = f"HPWL over annealing steps"
    subtitle = f"{design_name} - {placement_mode} initial placement"

    x_ticks = tick_values(min_x, max_x, 6)
    y_ticks = y_tick_values(min_y, max_y, 6)

    parts = []
    parts.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}">')
    parts.append('<rect width="100%" height="100%" fill="white"/>')
    parts.append(f'<text x="{MARGIN_LEFT}" y="38" font-size="26" font-weight="700" font-family="serif">{html.escape(title)}</text>')
    parts.append(f'<text x="{MARGIN_LEFT}" y="62" font-size="16" fill="#555" font-family="serif">{html.escape(subtitle)}</text>')

    for value in y_ticks:
        y = scale_y(value, min_y, max_y)
        parts.append(f'<line x1="{MARGIN_LEFT}" y1="{y:.2f}" x2="{WIDTH - MARGIN_RIGHT}" y2="{y:.2f}" stroke="#e7e7e7" stroke-width="1"/>')
        parts.append(f'<text x="{MARGIN_LEFT - 12}" y="{y + 5:.2f}" text-anchor="end" font-size="14" fill="#555" font-family="serif">{html.escape(format_tick(value))}</text>')

    for value in x_ticks:
        x = scale_x(value, min_x, max_x)
        parts.append(f'<line x1="{x:.2f}" y1="{MARGIN_TOP}" x2="{x:.2f}" y2="{HEIGHT - MARGIN_BOTTOM}" stroke="#efefef" stroke-width="1"/>')
        parts.append(f'<text x="{x:.2f}" y="{HEIGHT - MARGIN_BOTTOM + 28}" text-anchor="middle" font-size="14" fill="#555" font-family="serif">{html.escape(format_tick(value))}</text>')

    parts.append(f'<rect x="{MARGIN_LEFT}" y="{MARGIN_TOP}" width="{WIDTH - MARGIN_LEFT - MARGIN_RIGHT}" height="{HEIGHT - MARGIN_TOP - MARGIN_BOTTOM}" fill="none" stroke="#d0d0d0" stroke-width="1.2"/>')

    parts.append(f'<polyline fill="none" stroke="#b8b0a8" stroke-width="2.5" points="{current_polyline}"/>')
    parts.append(f'<polyline fill="none" stroke="#3b6ea5" stroke-width="3" points="{best_polyline}"/>')

    legend_x = WIDTH - MARGIN_RIGHT - 290
    legend_y = MARGIN_TOP + 22
    parts.append(f'<line x1="{legend_x}" y1="{legend_y}" x2="{legend_x + 80}" y2="{legend_y}" stroke="#b8b0a8" stroke-width="2.5"/>')
    parts.append(f'<text x="{legend_x + 95}" y="{legend_y + 5}" font-size="16" fill="#666" font-family="serif">Current HPWL</text>')
    parts.append(f'<line x1="{legend_x}" y1="{legend_y + 28}" x2="{legend_x + 80}" y2="{legend_y + 28}" stroke="#3b6ea5" stroke-width="3"/>')
    parts.append(f'<text x="{legend_x + 95}" y="{legend_y + 33}" font-size="16" fill="#666" font-family="serif">Best-so-far HPWL</text>')

    x_axis_x = (MARGIN_LEFT + WIDTH - MARGIN_RIGHT) / 2
    parts.append(f'<text x="{x_axis_x}" y="{HEIGHT - 28}" text-anchor="middle" font-size="18" font-family="serif">Temperature step</text>')

    y_axis_y = (MARGIN_TOP + HEIGHT - MARGIN_BOTTOM) / 2
    parts.append(f'<text x="28" y="{y_axis_y}" text-anchor="middle" font-size="18" font-family="serif" transform="rotate(-90 28 {y_axis_y})">HPWL</text>')

    parts.append("</svg>")

    output_path = csv_path.with_suffix(".svg")
    output_path.write_text("\n".join(parts), encoding="utf-8")
    print(f"Wrote {output_path}")


def main():
    for csv_path in CSV_FILES:
        generate_svg(csv_path)


if __name__ == "__main__":
    main()
