"""Design-system conformance tests.

These run inside the required backend CI job (`.github/workflows/backend-ci.yml`
-> `python manage.py test`), so they are a hard gate on every pull request. They
enforce the rules in `docs/DESIGN_SYSTEM.md` (see ADR-0012) that stop the
historical UI regressions from returning:

  * token drift between `tokens.json` and the generated CSS/WXSS + app.json
  * decorative gradients behind content
  * outline buttons in page-header partials (rule 4)
  * references to CSS variables that no longer exist
  * the retired olive brand colour leaking back into the chrome
  * buttons hidden with `opacity: 0`
  * raw hex colours in the shared/core design-system files

Both WeChat mini programs (`miniprogram/` and `hongwen-miniprogram/`) are
covered; the mini-program checks iterate `MINIPROGRAM_DIRS`.

The checks are intentionally static (read files, regex) so they need no database
and run in well under a second. Rule 5 (single-row nav) needs a real layout
engine and lives in the sibling module `tests/test_design_nav_layout.py`
(Playwright/Chromium, same required CI job).
"""
import importlib.util
import json
import os
import re
from fnmatch import fnmatch
from pathlib import Path

from django.test import SimpleTestCase

BASE_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_CSS_DIR = BASE_DIR / "static" / "css"
MINIPROGRAM_DIR = BASE_DIR / "miniprogram"
HONGWEN_MINIPROGRAM_DIR = BASE_DIR / "hongwen-miniprogram"
MINIPROGRAM_DIRS = [MINIPROGRAM_DIR, HONGWEN_MINIPROGRAM_DIR]
TOKENS_JSON = BASE_DIR / "static" / "design" / "tokens.json"
APP_JSONS = [directory / "app.json" for directory in MINIPROGRAM_DIRS]
GENERATOR_PATH = BASE_DIR / "scripts" / "build_design_tokens.py"

# Shared/core files must be token-pure (no raw hex colours at all).
CORE_HEX_FREE_FILES = [
    STATIC_CSS_DIR / "waypost.css",
    TEMPLATES_DIR / "base" / "base.html",
    MINIPROGRAM_DIR / "app.wxss",
    HONGWEN_MINIPROGRAM_DIR / "app.wxss",
]
CORE_HEX_FREE_GLOBS = [
    (TEMPLATES_DIR / "base" / "partials", "*.html"),
    (MINIPROGRAM_DIR / "components", "*.wxss"),
    (HONGWEN_MINIPROGRAM_DIR / "components", "*.wxss"),
]

# Generated files legitimately contain hex (they ARE the token values).
GENERATED_FILES = {"tokens.css", "tokens.wxss", "tokens.json"}

HEX_COLOR_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b")
GRADIENT_RE = re.compile(r"linear-gradient\s*\(")
OLIVE_RE = re.compile(r"#4[fF]6228\b")
LEGACY_VAR_RE = re.compile(
    r"var\(\s*--(primary-color|secondary-color|accent-color|success-color|"
    r"warning-color|info-color|light-color|dark-color|border-radius)\b"
)
STYLE_BLOCK_RE = re.compile(r"<style[^>]*>(.*?)</style>", re.DOTALL | re.IGNORECASE)
STYLE_ATTR_RE = re.compile(r"style\s*=\s*\"([^\"]*)\"", re.IGNORECASE)
CSS_RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}")
OPACITY_ZERO_RE = re.compile(r"opacity\s*:\s*0(?:\.0+)?\s*(?:;|!|\}|$)")
OPACITY_DIM_RE = re.compile(r"opacity\s*:\s*(?:0(?:\.\d+)?|\.\d+)\s*(?:;|!|\}|$)", re.IGNORECASE)
KEYFRAMES_RE = re.compile(r"@keyframes[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", re.DOTALL)
WXML_STYLE_RE = re.compile(r"style\s*=\s*\"([^\"]*)\"")
WXML_STATIC_RPX_RE = re.compile(r"[0-9.]+rpx")
SWITCH_TAG_RE = re.compile(r"<switch\b[^>]*>")
SVG_HEX_FILL_RE = re.compile(r'fill="(#[0-9a-fA-F]{3,8})"')
HONGWEN_ACTION_ICONS = (
    "message-action-like.svg",
    "message-action-dislike.svg",
    "message-action-regenerate.svg",
    "message-action-speak.svg",
)


def _load_generator():
    """Import scripts/build_design_tokens.py without adding scripts/ to sys.path."""
    spec = importlib.util.spec_from_file_location("build_design_tokens", GENERATOR_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read(path):
    return path.read_text(encoding="utf-8")


def _iter_files(directory, pattern, exclude_generated=True):
    # os.walk with pruning, not rglob: node_modules inside the mini programs
    # must not be traversed (it made these static checks take ~30s locally).
    skipped = {"node_modules", ".venv", ".git"}
    for root, dirs, files in os.walk(directory):
        dirs[:] = sorted(name for name in dirs if name not in skipped)
        for name in sorted(files):
            if not fnmatch(name, pattern):
                continue
            if exclude_generated and name in GENERATED_FILES:
                continue
            path = Path(root) / name
            if path.is_file():
                yield path


def _css_chunks(path):
    """Return the CSS text to inspect for a file: whole file for .css, only the
    <style> blocks for HTML (so Django `{{ }}`/`{% %}` braces are not parsed)."""
    text = _read(path)
    if path.suffix.lower() == ".css":
        return [text]
    return STYLE_BLOCK_RE.findall(text)


MULTILINE_COMMENT_RE = re.compile(r"^[ \t]*\{#(?![^\n]*#\})", re.M)


class TokenDriftTests(SimpleTestCase):
    def test_generated_token_files_are_up_to_date(self):
        """tokens.css / tokens.wxss must match tokens.json (regenerate to fix)."""
        generator = _load_generator()
        problems = generator.check()
        self.assertEqual(
            problems, [],
            "Design token drift detected. Run `python scripts/build_design_tokens.py` "
            "and commit the result. Problems: " + "; ".join(problems),
        )

    def test_miniprogram_window_colours_match_tokens(self):
        """app.json chrome colours must equal the primary/canvas tokens so both
        mini programs visually match the web app (docs/DESIGN_SYSTEM.md §7)."""
        tokens = json.loads(_read(TOKENS_JSON))
        expected_nav = tokens["color"]["primary"].lower()
        expected_bg = tokens["color"]["bg"].lower()
        for app_json in APP_JSONS:
            rel = app_json.relative_to(BASE_DIR).as_posix()
            with self.subTest(app=rel):
                window = json.loads(_read(app_json)).get("window", {})
                self.assertEqual(
                    window.get("navigationBarBackgroundColor", "").lower(), expected_nav,
                    f"{rel}: navigationBarBackgroundColor must equal --wp-color-primary",
                )
                self.assertEqual(
                    window.get("backgroundColor", "").lower(), expected_bg,
                    f"{rel}: backgroundColor must equal --wp-color-bg",
                )


class TemplateHygieneTests(SimpleTestCase):
    def test_no_multiline_template_comments(self):
        """Django's lexer matches `{# ... #}` without DOTALL, so a comment that
        spans lines is emitted into the HTML as literal text. Keep every template
        comment on a single line."""
        offenders = []
        for path in _iter_files(TEMPLATES_DIR, "*.html"):
            text = _read(path)
            if MULTILINE_COMMENT_RE.search(text):
                offenders.append(path.relative_to(BASE_DIR).as_posix())
        self.assertEqual(
            offenders, [],
            "Multi-line {# ... #} comments leak into rendered HTML (Django only "
            "strips single-line comments); put each on one line: "
            + ", ".join(offenders),
        )

    def test_no_raw_hex_in_template_css(self):
        """No hardcoded hex colours in the CSS of any web template - neither in
        <style> blocks nor in style="" attributes. Colours must come from
        var(--wp-*) tokens so the whole UI stays on one palette. PDF templates
        are exempt (print media). Chart/JS colours live in <script> and are out
        of scope for this rule."""
        offenders = []
        for path in _iter_files(TEMPLATES_DIR, "*.html"):
            rel = path.relative_to(BASE_DIR).as_posix()
            if "pdf" in rel.lower():
                continue
            text = _read(path)
            css_chunks = list(STYLE_BLOCK_RE.findall(text))
            css_chunks += [m.group(1) for m in STYLE_ATTR_RE.finditer(text)]
            hits = set()
            for chunk in css_chunks:
                hits.update(HEX_COLOR_RE.findall(chunk))
            if hits:
                offenders.append(f"{rel} {sorted(hits)}")
        self.assertEqual(
            offenders, [],
            "Hardcoded hex colours in template CSS - use var(--wp-*) tokens "
            "(see docs/DESIGN_SYSTEM.md): " + "; ".join(offenders),
        )

    def test_no_decorative_gradients_in_templates(self):
        """No `linear-gradient(...)` in web templates or shared CSS. Gradients
        behind text/controls caused the low-contrast button bug. PDF templates
        are exempt (print media, not interactive UI)."""
        offenders = []
        for path in _iter_files(TEMPLATES_DIR, "*.html"):
            rel = path.relative_to(BASE_DIR).as_posix()
            if "pdf" in rel.lower():
                continue
            if GRADIENT_RE.search(_read(path)):
                offenders.append(rel)
        for path in _iter_files(STATIC_CSS_DIR, "*.css"):
            if GRADIENT_RE.search(_read(path)):
                offenders.append(path.relative_to(BASE_DIR).as_posix())
        self.assertEqual(
            offenders, [],
            "Decorative gradients are banned in web UI (use solid token colours): "
            + ", ".join(offenders),
        )

    def test_page_header_partials_avoid_outline_buttons(self):
        """Rule 4: header/toolbar actions default to filled btn-secondary;
        btn-outline-* on coloured headers caused the invisible-button bug.
        Row actions (§6.4) legitimately use btn-outline-* and are out of scope."""
        offenders = [
            name for name in ("_page_header.html", "_toolbar.html")
            if re.search(r"btn-outline", _read(TEMPLATES_DIR / "base" / "partials" / name))
        ]
        self.assertEqual(
            offenders, [],
            "Page-header partials must not use btn-outline-* (docs/DESIGN_SYSTEM.md rule 4): "
            + ", ".join(offenders),
        )

    def test_no_references_to_removed_css_variables(self):
        """The old base.html :root variables were removed; referencing them now
        silently breaks styling."""
        offenders = []
        search_dirs = [(TEMPLATES_DIR, "*.html"), (STATIC_CSS_DIR, "*.css")]
        for directory, pattern in search_dirs:
            for path in _iter_files(directory, pattern):
                if LEGACY_VAR_RE.search(_read(path)):
                    offenders.append(path.relative_to(BASE_DIR).as_posix())
        self.assertEqual(
            offenders, [],
            "These files reference removed CSS variables (migrate to --wp-* tokens): "
            + ", ".join(offenders),
        )

    def test_retired_brand_olive_not_used_in_chrome(self):
        """The olive #4F6228 was retired from the UI in favour of the shared
        palette. It may only live in the token source as an optional brand token."""
        offenders = []
        for path in _iter_files(TEMPLATES_DIR, "*.html"):
            if OLIVE_RE.search(_read(path)):
                offenders.append(path.relative_to(BASE_DIR).as_posix())
        for mp_dir in MINIPROGRAM_DIRS:
            for pattern in ("*.wxss", "*.wxml"):
                for path in _iter_files(mp_dir, pattern):
                    if "node_modules" in path.parts:
                        continue
                    if OLIVE_RE.search(_read(path)):
                        offenders.append(path.relative_to(BASE_DIR).as_posix())
        self.assertEqual(
            offenders, [],
            "Retired olive #4F6228 found (use --wp-color-* tokens): " + ", ".join(offenders),
        )

    def test_no_opacity_hidden_buttons(self):
        """A button must never be hidden/dimmed with opacity:0 (the chart gear
        button regression). Selectors containing `btn` may not set opacity to 0."""
        offenders = []
        targets = list(_iter_files(TEMPLATES_DIR, "*.html")) + list(_iter_files(STATIC_CSS_DIR, "*.css"))
        for path in targets:
            rel = path.relative_to(BASE_DIR).as_posix()
            for chunk in _css_chunks(path):
                for selector, body in CSS_RULE_RE.findall(chunk):
                    if "btn" in selector.lower() and OPACITY_ZERO_RE.search(body):
                        offenders.append(f"{rel} :: {selector.strip()[:60]}")
        self.assertEqual(
            offenders, [],
            "Buttons must not be hidden with opacity:0 (essential controls stay "
            "visible): " + "; ".join(offenders),
        )


class CoreTokenPurityTests(SimpleTestCase):
    def test_core_files_are_hex_free(self):
        """The shared design-system files must use var(--wp-*) only - no raw hex.
        Per-page templates are migrated incrementally and are not covered here."""
        files = list(CORE_HEX_FREE_FILES)
        for directory, pattern in CORE_HEX_FREE_GLOBS:
            if directory.exists():
                files.extend(_iter_files(directory, pattern))
        offenders = []
        for path in files:
            if not path.exists():
                self.fail(f"Expected core design-system file is missing: {path}")
            match = HEX_COLOR_RE.search(_read(path))
            if match:
                offenders.append(f"{path.relative_to(BASE_DIR).as_posix()} ({match.group(0)})")
        self.assertEqual(
            offenders, [],
            "Core design-system files must not contain raw hex colours (use "
            "var(--wp-*) tokens): " + ", ".join(offenders),
        )

    def test_miniprogram_wxss_uses_tokens_not_hex(self):
        """Every stylesheet of BOTH mini programs (except the generated
        tokens.wxss) must use var(--wp-*) tokens rather than raw hex, so neither
        mini program can drift from the web palette (docs/DESIGN_SYSTEM.md §7)."""
        offenders = []
        for mp_dir in MINIPROGRAM_DIRS:
            for path in _iter_files(mp_dir, "*.wxss"):
                if "node_modules" in path.parts:
                    continue
                match = HEX_COLOR_RE.search(_read(path))
                if match:
                    offenders.append(
                        f"{path.relative_to(BASE_DIR).as_posix()} ({match.group(0)})"
                    )
        self.assertEqual(
            offenders, [],
            "Mini program WXSS must use var(--wp-*) tokens, not raw hex: "
            + ", ".join(offenders),
        )


class MiniProgramGuardTests(SimpleTestCase):
    """Extra guards for both WeChat mini programs (docs/DESIGN_SYSTEM.md §7/§9)."""

    def test_miniprogram_wxss_never_dims_controls_with_opacity(self):
        """No `opacity < 1` outside @keyframes: disabled controls use a neutral
        fill at full opacity (the web button-matrix rule, applied to both MPs).
        The Hongwen record meter animates opacity via JS inline styles."""
        offenders = []
        for mp_dir in MINIPROGRAM_DIRS:
            for path in _iter_files(mp_dir, "*.wxss"):
                if "node_modules" in path.parts:
                    continue
                text = KEYFRAMES_RE.sub("", _read(path))
                for selector, body in CSS_RULE_RE.findall(text):
                    if OPACITY_DIM_RE.search(body):
                        offenders.append(
                            f"{path.relative_to(BASE_DIR).as_posix()} :: "
                            f"{selector.strip()[:60]}"
                        )
        self.assertEqual(
            offenders, [],
            "Mini program WXSS must not dim with opacity < 1 outside @keyframes "
            "(use a neutral fill for disabled): " + "; ".join(offenders),
        )

    def test_miniprogram_wxml_inline_styles_use_tokens(self):
        """WXML style="" attributes may not carry raw hex colours or static rpx
        values; tokenised classes own the styling. Dynamic bindings ({{ }}) are
        allowed - e.g. the Hongwen capsule-header px geometry."""
        offenders = []
        for mp_dir in MINIPROGRAM_DIRS:
            for path in _iter_files(mp_dir, "*.wxml"):
                if "node_modules" in path.parts:
                    continue
                for match in WXML_STYLE_RE.finditer(_read(path)):
                    value = match.group(1)
                    if "{{" in value:
                        continue
                    if HEX_COLOR_RE.search(value) or WXML_STATIC_RPX_RE.search(value):
                        offenders.append(
                            f"{path.relative_to(BASE_DIR).as_posix()}: {value[:60]}"
                        )
        self.assertEqual(
            offenders, [],
            "WXML inline styles must not contain raw hex or static rpx "
            "(use tokenised classes): " + "; ".join(offenders),
        )

    def test_native_switch_colours_match_success_token(self):
        """WeChat <switch color> cannot read CSS variables; the native switches
        carry the --wp-color-success hex literal (documented exception, §7)."""
        tokens = json.loads(_read(TOKENS_JSON))
        expected = tokens["color"]["success"].lower()
        offenders = []
        for mp_dir in MINIPROGRAM_DIRS:
            for path in _iter_files(mp_dir, "*.wxml"):
                if "node_modules" in path.parts:
                    continue
                for match in SWITCH_TAG_RE.finditer(_read(path)):
                    color = re.search(r'color="([^"]+)"', match.group(0))
                    value = color.group(1).lower() if color else "missing"
                    if value != expected:
                        offenders.append(
                            f"{path.relative_to(BASE_DIR).as_posix()}: {value}"
                        )
        self.assertEqual(
            offenders, [],
            f"<switch color> must equal the success token ({expected}): "
            + "; ".join(offenders),
        )

    def test_hongwen_action_icons_use_token_fill(self):
        """WeChat <image> renders SVGs standalone so CSS variables cannot reach
        the four message-action icons; their fill must equal --wp-color-text-muted."""
        tokens = json.loads(_read(TOKENS_JSON))
        expected = tokens["color"]["text-muted"].lower()
        icons_dir = HONGWEN_MINIPROGRAM_DIR / "static" / "icons"
        offenders = []
        for name in HONGWEN_ACTION_ICONS:
            path = icons_dir / name
            if not path.exists():
                self.fail(f"Expected icon is missing: {path}")
            fills = {fill.lower() for fill in SVG_HEX_FILL_RE.findall(_read(path))}
            if fills != {expected}:
                offenders.append(f"{name} fills={sorted(fills)}")
        self.assertEqual(
            offenders, [],
            f"Hongwen message-action SVG fills must equal text-muted ({expected}): "
            + "; ".join(offenders),
        )
