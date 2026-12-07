"""Precomputed geometry helpers for inline SVG dashboard charts."""

from __future__ import annotations

import math
from typing import Any

from app.schemas.alerts import (
    DailyMovementStat,
    ExpiryBucketStat,
    FormStockStat,
)


def _nice_ceiling(value: int) -> int:
    """Round an upper bound up to a clean axis tick ceiling."""
    if value <= 4:
        return 4
    magnitude = 10 ** int(math.floor(math.log10(value)))
    normalized = value / magnitude
    if normalized <= 1:
        nice = 1
    elif normalized <= 2:
        nice = 2
    elif normalized <= 5:
        nice = 5
    else:
        nice = 10
    return int(nice * magnitude)


def build_movement_trend_chart(trend: list[DailyMovementStat]) -> dict[str, Any]:
    """Build inline SVG bar coordinates for daily stock-in vs stock-out quantities."""
    width = 680
    height = 220
    pad_left = 44
    pad_right = 14
    pad_top = 14
    pad_bottom = 34
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom

    raw_max = max((max(day.in_qty, day.out_qty) for day in trend), default=0)
    max_val = _nice_ceiling(raw_max) if raw_max > 0 else 10
    has_activity = any(day.in_qty > 0 or day.out_qty > 0 or day.adjust_net != 0 for day in trend)

    y_ticks = []
    for step in (0, 0.25, 0.5, 0.75, 1.0):
        tick_val = int(round(max_val * step))
        y_pos = round(pad_top + plot_h * (1.0 - step), 2)
        y_ticks.append({"value": tick_val, "y": y_pos})

    n = max(len(trend), 1)
    slot_w = plot_w / n
    bar_w = max(4.0, min(18.0, slot_w * 0.34))
    gap = max(2.0, min(6.0, slot_w * 0.08))
    label_every = 1 if n <= 10 else (2 if n <= 16 else 5)

    bars = []
    for idx, day in enumerate(trend):
        center_x = pad_left + (idx + 0.5) * slot_w
        in_h = round((day.in_qty / max_val) * plot_h, 2) if day.in_qty > 0 else 0.0
        out_h = round((day.out_qty / max_val) * plot_h, 2) if day.out_qty > 0 else 0.0

        # Ensure tiny non-zero values remain visible as a 2px sliver
        if day.in_qty > 0 and in_h < 2.0:
            in_h = 2.0
        if day.out_qty > 0 and out_h < 2.0:
            out_h = 2.0

        in_x = round(center_x - bar_w - gap / 2, 2)
        out_x = round(center_x + gap / 2, 2)
        in_y = round(pad_top + plot_h - in_h, 2)
        out_y = round(pad_top + plot_h - out_h, 2)

        show_label = (idx % label_every == 0) or (idx == n - 1)
        bars.append(
            {
                "date_iso": day.date.isoformat(),
                "date_label": day.date.strftime("%b %d"),
                "show_label": show_label,
                "label_x": round(center_x, 2),
                "in_qty": day.in_qty,
                "out_qty": day.out_qty,
                "adjust_net": day.adjust_net,
                "movement_count": day.movement_count,
                "in_x": in_x,
                "in_y": in_y,
                "in_h": in_h,
                "out_x": out_x,
                "out_y": out_y,
                "out_h": out_h,
                "bar_w": round(bar_w, 2),
            }
        )

    return {
        "width": width,
        "height": height,
        "pad_left": pad_left,
        "pad_right": pad_right,
        "pad_top": pad_top,
        "baseline_y": pad_top + plot_h,
        "plot_right": width - pad_right,
        "y_ticks": y_ticks,
        "bars": bars,
        "has_activity": has_activity,
    }


def build_expiry_donut_chart(breakdown: list[ExpiryBucketStat]) -> dict[str, Any]:
    """Build stroke-dasharray segments for an inline SVG expiry status donut chart."""
    radius = 58
    circumference = 2.0 * math.pi * radius
    total_batches = sum(item.batch_count for item in breakdown)

    meta = {
        "ok": {"label": "Healthy (>90d)", "color": "#15803D"},
        "expiring_90": {"label": "Expiring 61–90d", "color": "#0F766E"},
        "expiring_60": {"label": "Expiring 31–60d", "color": "#D97706"},
        "expiring_30": {"label": "Expiring ≤30d", "color": "#B45309"},
        "expired": {"label": "Expired", "color": "#B42318"},
    }

    segments = []
    offset = 0.0
    for item in breakdown:
        info = meta[item.bucket]
        pct = (item.batch_count / total_batches) if total_batches > 0 else 0.0
        arc_len = round(pct * circumference, 3)
        segments.append(
            {
                "bucket": item.bucket,
                "label": info["label"],
                "color": info["color"],
                "batch_count": item.batch_count,
                "total_quantity": item.total_quantity,
                "percent": round(pct * 100, 1),
                "arc_len": arc_len,
                "circumference": round(circumference, 3),
                "dashoffset": round(-offset, 3),
            }
        )
        offset += arc_len

    return {
        "radius": radius,
        "circumference": round(circumference, 3),
        "total_batches": total_batches,
        "segments": segments,
    }


def build_form_distribution_chart(stock_by_form: list[FormStockStat]) -> dict[str, Any]:
    """Build horizontal SVG bar chart geometry for stock grouped by dosage form."""
    items = stock_by_form[:6]
    max_qty = max((item.total_quantity for item in items), default=0)
    bar_max_w = 240
    row_h = 34
    width = 480
    height = max(len(items) * row_h + 12, 48)

    rows = []
    for idx, item in enumerate(items):
        y = idx * row_h + 8
        bar_w = round((item.total_quantity / max_qty) * bar_max_w, 2) if max_qty > 0 else 0.0
        if item.total_quantity > 0 and bar_w < 3.0:
            bar_w = 3.0
        rows.append(
            {
                "form": item.form,
                "medicine_count": item.medicine_count,
                "total_quantity": item.total_quantity,
                "inventory_value": item.inventory_value,
                "y": y,
                "bar_w": bar_w,
            }
        )

    return {
        "width": width,
        "height": height,
        "bar_x": 112,
        "bar_max_w": bar_max_w,
        "rows": rows,
    }
