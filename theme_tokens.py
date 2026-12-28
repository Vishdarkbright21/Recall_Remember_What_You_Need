"""Recall Android (Flet) design tokens — 1:1 parity with static/styles.css.

Drop this file into your Flet Android project and call `apply_theme(page, "light")`
(supports "light", "sepia", and "dark").
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple

import flet as ft


@dataclass(frozen=True)
class RecallPalette:
    name: str
    bg: str
    surface: str
    sidebar: str
    border: str
    ink: str
    muted: str
    accent: str
    accent_hover: str
    accent_soft: str
    amber: str
    amber_soft: str
    add_bg: str
    add_ink: str
    del_bg: str
    del_ink: str
    danger: str
    danger_hover: str
    danger_soft: str
    danger_ink: str
    online_dot: str = "#16A34A"
    offline_dot: str = "#D97706"


LIGHT = RecallPalette(
    name="light",
    bg="#FAF9F6",
    surface="#FFFFFF",
    sidebar="#F3F1EC",
    border="#E4E0D7",
    ink="#1C1917",
    muted="#6B645C",
    accent="#0F766E",
    accent_hover="#0D5E58",
    accent_soft="#E6F4F1",
    amber="#B45309",
    amber_soft="#FEF3C7",
    add_bg="#DCFCE7",
    add_ink="#166534",
    del_bg="#FEE2E2",
    del_ink="#991B1B",
    danger="#DC2626",
    danger_hover="#B91C1C",
    danger_soft="#FEE2E2",
    danger_ink="#FFFFFF",
)

SEPIA = RecallPalette(
    name="sepia",
    bg="#F4ECD8",
    surface="#FBF6E9",
    sidebar="#ECE1C6",
    border="#D9CBB0",
    ink="#3C2F1E",
    muted="#6E5A42",
    accent="#8B5A2B",
    accent_hover="#6E4520",
    accent_soft="#1F8B5A2B",
    amber="#9A5200",
    amber_soft="#29C47A12",
    add_bg="#2915803D",
    add_ink="#14532D",
    del_bg="#24B91C1C",
    del_ink="#7F1D1D",
    danger="#B91C1C",
    danger_hover="#991B1B",
    danger_soft="#24B91C1C",
    danger_ink="#FFFFFF",
)

DARK = RecallPalette(
    name="dark",
    bg="#141412",
    surface="#1D1D1A",
    sidebar="#181815",
    border="#2E2D28",
    ink="#F2EFE9",
    muted="#A39D92",
    accent="#2DD4BF",
    accent_hover="#14B8A6",
    accent_soft="#242DD4BF",
    amber="#FBBF24",
    amber_soft="#29FBBF24",
    add_bg="#3316A34A",
    add_ink="#86EFAC",
    del_bg="#38DC2626",
    del_ink="#FCA5A5",
    danger="#DC2626",
    danger_hover="#EF4444",
    danger_soft="#33DC2626",
    danger_ink="#FFFFFF",
)

PALETTES: Dict[str, RecallPalette] = {
    "light": LIGHT,
    "sepia": SEPIA,
    "dark": DARK,
}

# Spacing, radius, and layout constants (dp)
SPACE_XS = 4
SPACE_SM = 8
SPACE_MD = 12
SPACE_LG = 16
SPACE_XL = 24

RADIUS_SM = 8
RADIUS_MD = 12
RADIUS_LG = 16
RADIUS_PILL = 999

FONT_SANS = "Inter"
FONT_SERIF = "Newsreader"
FONT_MONO = "JetBrains Mono"

SUPPORTED_LANGUAGES: List[Tuple[str, str]] = [
    ("en-IN", "English (India)"),
    ("hi-IN", "Hindi (हिन्दी)"),
    ("hinglish", "Hinglish (Code-Mixed)"),
    ("bn-IN", "Bengali (বাংলা)"),
    ("ta-IN", "Tamil (தமிழ்)"),
    ("te-IN", "Telugu (తెలుగు)"),
    ("mr-IN", "Marathi (मराठी)"),
    ("gu-IN", "Gujarati (ગુજરાતી)"),
    ("kn-IN", "Kannada (ಕನ್ನಡ)"),
    ("ml-IN", "Malayalam (മലയാളം)"),
    ("pa-IN", "Punjabi (ਪੰਜਾਬੀ)"),
    ("od-IN", "Odia (ଓଡ଼ିଆ)"),
    ("as-IN", "Assamese (অসমীয়া)"),
    ("brx-IN", "Bodo (बड़ो)"),
    ("doi-IN", "Dogri (डोगरी)"),
    ("kok-IN", "Konkani (कोंकणी)"),
    ("ks-IN", "Kashmiri (كٲشُر)"),
    ("mai-IN", "Maithili (मैथिली)"),
    ("mni-IN", "Manipuri (ꯃꯩꯇꯩꯂꯣꯟ)"),
    ("ne-IN", "Nepali (नेपाली)"),
    ("sa-IN", "Sanskrit (संस्कृतम्)"),
    ("sat-IN", "Santali (ᱥᱟᱱᱛᱟᱲᱤ)"),
    ("sd-IN", "Sindhi (سنڌي)"),
    ("ur-IN", "Urdu (اردو)"),
]

TTS_SUPPORTED_CODES = {
    "en-IN", "hi-IN", "hinglish", "bn-IN", "ta-IN", "te-IN",
    "mr-IN", "gu-IN", "kn-IN", "ml-IN", "pa-IN", "od-IN",
}


def is_tts_supported(lang_code: str) -> bool:
    code = (lang_code or "en-IN").strip()
    return code in TTS_SUPPORTED_CODES

TRANSLATE_STYLES: List[Tuple[str, str]] = [
    ("formal", "Formal (Textbook)"),
    ("colloquial", "Spoken (Natural)"),
    ("code-mixed", "Code-Mixed (Hinglish)"),
]

TTS_SPEEDS: List[float] = [0.8, 1.0, 1.25, 1.5]


def get_palette(theme_name: str = "light") -> RecallPalette:
    return PALETTES.get(theme_name.lower(), LIGHT)


def build_flet_theme(theme_name: str = "light") -> ft.Theme:
    p = get_palette(theme_name)
    return ft.Theme(
        font_family=FONT_SANS,
        color_scheme_seed=p.accent,
        color_scheme=ft.ColorScheme(
            primary=p.accent,
            on_primary="#111111" if p.name == "dark" else "#FFFFFF",
            primary_container=p.accent_soft,
            on_primary_container=p.accent,
            surface=p.surface,
            on_surface=p.ink,
            surface_container_highest=p.sidebar,
            outline=p.border,
            error=p.danger,
            on_error=p.danger_ink,
        ),
        card_theme=ft.CardTheme(
            color=p.surface,
            elevation=0,
            shape=ft.RoundedRectangleBorder(radius=RADIUS_MD),
        ),
        navigation_bar_theme=ft.NavigationBarTheme(
            bgcolor=p.sidebar,
            indicator_color=p.accent_soft,
            label_behavior=ft.NavigationBarLabelBehavior.ALWAYS_SHOW,
        ),
    )


def apply_theme(page: ft.Page, theme_name: str = "light") -> RecallPalette:
    p = get_palette(theme_name)
    page.theme_mode = ft.ThemeMode.DARK if p.name == "dark" else ft.ThemeMode.LIGHT
    page.bgcolor = p.bg
    page.theme = build_flet_theme(p.name)
    page.update()
    return p
