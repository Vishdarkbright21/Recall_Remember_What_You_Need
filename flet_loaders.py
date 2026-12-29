"""Reusable Material 3 loader, progress bar, busy button, and skeleton helpers for Flet 1.2.1."""

from __future__ import annotations

from typing import Any, Callable, List, Optional

import flet as ft

from theme_tokens import RADIUS_MD, RADIUS_PILL, RecallPalette


def loading_bar(p: RecallPalette, value: Optional[float] = None, height: int = 3) -> ft.ProgressBar:
    return ft.ProgressBar(
        value=value,
        bar_height=height,
        color=p.accent,
        bgcolor=p.border,
        border_radius=RADIUS_PILL,
    )


def busy_ring(color: str, size: int = 14, stroke_width: float = 2) -> ft.ProgressRing:
    return ft.ProgressRing(width=size, height=size, stroke_width=stroke_width, color=color)


def busy_row(label: str, color: str, size: int = 14) -> ft.Row:
    return ft.Row(
        [busy_ring(color, size=size), ft.Text(label, size=12, color=color, weight=ft.FontWeight.W_500)],
        spacing=8,
        tight=True,
        alignment=ft.MainAxisAlignment.CENTER,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )


def status_banner(
    label: str,
    p: RecallPalette,
    value: Optional[float] = None,
    detail: str = "",
) -> ft.Container:
    controls: List[ft.Control] = [
        ft.Row(
            [
                busy_ring(p.accent, size=16),
                ft.Text(label, size=12, weight=ft.FontWeight.W_600, color=p.ink, expand=True),
            ],
            spacing=10,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
    ]
    if detail:
        controls.append(ft.Text(detail, size=11, color=p.muted))
    if value is not None:
        controls.append(loading_bar(p, value=max(0.0, min(1.0, float(value))), height=4))
    return ft.Container(
        padding=12,
        border_radius=RADIUS_MD,
        bgcolor=p.surface,
        border=ft.Border.all(1, p.border),
        content=ft.Column(controls, spacing=6),
    )


def busy_filled_button(
    label: str,
    busy_label: str,
    busy: bool,
    on_click: Callable[..., Any],
    p: RecallPalette,
    on_primary: str,
    icon: Optional[ft.IconData] = None,
    height: Optional[int] = None,
    expand: bool = False,
) -> ft.FilledButton:
    return ft.FilledButton(
        content=busy_row(busy_label, on_primary) if busy else ft.Text(label),
        icon=None if busy else icon,
        bgcolor=p.accent,
        color=on_primary,
        disabled=busy,
        height=height,
        expand=expand,
        on_click=on_click,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=RADIUS_MD)),
    )


def busy_outlined_button(
    label: str,
    busy_label: str,
    busy: bool,
    on_click: Callable[..., Any],
    p: RecallPalette,
    icon: Optional[ft.IconData] = None,
) -> ft.OutlinedButton:
    return ft.OutlinedButton(
        content=busy_row(busy_label, p.accent) if busy else ft.Text(label),
        icon=None if busy else icon,
        disabled=busy,
        on_click=on_click,
    )


def skeleton_block(
    p: RecallPalette,
    width: Optional[float] = None,
    height: float = 12,
    radius: int = 6,
) -> ft.Container:
    return ft.Container(
        width=width,
        height=height,
        border_radius=radius,
        bgcolor=p.sidebar,
    )


def skeleton_cards(p: RecallPalette, count: int = 4) -> List[ft.Control]:
    cards: List[ft.Control] = []
    for idx in range(count):
        cards.append(
            ft.Container(
                padding=14,
                border_radius=RADIUS_MD,
                bgcolor=p.surface,
                border=ft.Border.all(1, p.border),
                content=ft.Column(
                    [
                        skeleton_block(p, width=210 - (idx % 2) * 40, height=14),
                        skeleton_block(p, height=10),
                        skeleton_block(p, width=150, height=10),
                    ],
                    spacing=8,
                ),
            )
        )
    return cards


def skeleton_reader(p: RecallPalette) -> List[ft.Control]:
    return [
        skeleton_block(p, width=240, height=22, radius=8),
        ft.Container(height=6),
        skeleton_block(p, height=12),
        skeleton_block(p, height=12),
        skeleton_block(p, width=280, height=12),
        ft.Container(height=8),
        skeleton_block(p, width=180, height=16, radius=6),
        skeleton_block(p, height=12),
        skeleton_block(p, height=12),
        skeleton_block(p, width=220, height=12),
    ]
