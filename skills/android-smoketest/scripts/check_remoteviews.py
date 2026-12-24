#!/usr/bin/env python3
"""Catch RemoteViews faults that compile cleanly and fail only in the host process.

A widget's layout is inflated, and its actions dispatched, inside the launcher — by
reflection, against allow-lists that exist nowhere in the build. So a bare <View> and a
setInt(id, "setIndeterminateTint", c) are both valid XML and valid Kotlin, both survive
gradle and lint, and both fail the ENTIRE widget at runtime with a W-level log in a
process no app-side check reads.

Two checks, no device:
  1. every class in a layout an <appwidget-provider> names, or one it includes, must be
     @RemoteView-annotated
  2. every reflective RemoteViews setter must name a @RemotableViewMethod

Usage: check_remoteviews.py <android-module-dir>   # e.g. android/app
Exit 1 on a definite fault, 0 otherwise. Warnings do not fail.
"""
import re
import sys
from pathlib import Path
from xml.etree import ElementTree
from xml.parsers import expat

ANDROID = "{http://schemas.android.com/apk/res/android}"

# AOSP classes carrying @RemoteView. Anything else fails inflation with
# "Class not allowed to be inflated". <include>/<merge>/<requestFocus> are directives.
REMOTE_VIEWS = {
    "AbsoluteLayout", "AdapterViewFlipper", "AnalogClock", "Button", "Chronometer",
    "FrameLayout", "GridLayout", "GridView", "ImageButton", "ImageView", "LinearLayout",
    "ListView", "ProgressBar", "RelativeLayout", "StackView", "TextClock", "TextView",
    "ViewFlipper", "ViewStub",
}
DIRECTIVES = {"include", "merge", "requestFocus", "tag"}
# Allowed only from API 31. Flagged when minSdk is lower.
REMOTE_VIEWS_31 = {"CheckBox", "RadioButton", "RadioGroup", "Switch"}

# @RemotableViewMethod setters reachable through RemoteViews.setInt/setBoolean/setFloat/
# setString/setCharSequence. Not exhaustive: an unlisted name is reported as unverified,
# not as a fault, because the cost of a false failure here is higher than a second look.
REMOTABLE = {
    "setBackgroundColor", "setBackgroundResource", "setColorFilter", "setImageAlpha",
    "setImageLevel", "setImageResource", "setMaxLines", "setMinLines", "setLines",
    "setEllipsize", "setTextColor", "setTextScaleX", "setEnabled", "setVisibility",
    "setDisplayedChild", "setImageURI", "setMax", "setProgress", "setIndeterminate",
    "setChecked", "setSelected", "setContentDescription", "setLabelFor", "setInputType",
    "setGravity", "setHeight", "setWidth", "setAlpha", "setBackgroundTintList",
    "setCompoundDrawablePadding", "setSingleLine", "setBase", "setFormat", "setStarted",
    "setTimeZone", "setFormat12Hour", "setFormat24Hour", "setScrollPosition",
}
SETTER_CALL = re.compile(
    r"""\bset(?:Int|Boolean|Float|Long|Char|Byte|Short|Double|String|CharSequence|Bundle|Intent|Uri|Icon)\s*\(\s*[^,]+,\s*["']([A-Za-z0-9_]+)["']"""
)


def layout_name(ref: str | None) -> str | None:
    return ref.rsplit("/", 1)[-1] if ref else None


def provider_layouts(module: Path) -> set[str]:
    names: set[str] = set()
    for xml in (module / "src/main/res/xml").glob("*.xml"):
        try:
            root = ElementTree.parse(xml).getroot()
        except ElementTree.ParseError:
            continue
        if root.tag != "appwidget-provider":
            continue
        for attr in ("initialLayout", "previewLayout"):
            name = layout_name(root.get(ANDROID + attr))
            if name:
                names.add(name)
    return names


def min_sdk(module: Path) -> int:
    for build in module.glob("build.gradle*"):
        m = re.search(r"minSdk(?:Version)?\s*[=(]?\s*(\d+)", build.read_text(encoding="utf-8"))
        if m:
            return int(m.group(1))
    return 0


def elements(layout: Path) -> list[tuple[int, str, dict[str, str]]]:
    """(line, tag, attributes) of each element; ElementTree does not keep line numbers."""
    found: list[tuple[int, str, dict[str, str]]] = []
    parser = expat.ParserCreate()
    parser.StartElementHandler = lambda tag, attrs: found.append((parser.CurrentLineNumber, tag, attrs))
    parser.Parse(layout.read_bytes(), True)
    return found


def tag_fault(tag: str, sdk: int) -> str | None:
    cls = tag.removeprefix("android.widget.")
    if tag in DIRECTIVES or cls in REMOTE_VIEWS:
        return None
    if cls in REMOTE_VIEWS_31:
        if 0 < sdk < 31:
            return f"is only RemoteViews-allowed from API 31, but minSdk is {sdk}"
        return None
    return ('is not a @RemoteView class — inflation fails with "Class not allowed to be '
            'inflated", taking the whole widget with it')


def check_layouts(module: Path, faults: list[str], warns: list[str]) -> None:
    sdk = min_sdk(module)
    queue = sorted(provider_layouts(module))
    seen = set(queue)
    while queue:
        name = queue.pop(0)
        paths = sorted((module / "src/main/res").glob(f"layout*/{name}.xml"))
        if not paths:
            warns.append(f"{name}.xml: used by a widget but not found")
        for path in paths:
            try:
                found = elements(path)
            except expat.ExpatError as err:
                faults.append(f"{path}: not well-formed XML: {err}")
                continue
            for num, tag, attrs in found:
                fault = tag_fault(tag, sdk)
                if fault:
                    faults.append(f"{path}:{num}: <{tag}> {fault}")
                included = layout_name(attrs.get("layout")) if tag == "include" else None
                if included and included not in seen:
                    seen.add(included)
                    queue.append(included)


def check_setters(module: Path, warns: list[str]) -> None:
    for src in sorted((module / "src/main").rglob("*")):
        if src.suffix not in {".kt", ".java"}:
            continue
        text = src.read_text(encoding="utf-8")
        if "RemoteViews" not in text:
            continue
        for call in SETTER_CALL.finditer(text):
            method = call.group(1)
            if method not in REMOTABLE:
                num = text.count("\n", 0, call.start()) + 1
                warns.append(
                    f"{src}:{num}: \"{method}\" is not a known @RemotableViewMethod. "
                    f"If it is not annotated, RemoteViews throws ActionException and the "
                    f"ENTIRE update is dropped. Verify against AOSP or set it in the layout."
                )


def main() -> int:
    module = Path(sys.argv[1] if len(sys.argv) > 1 else "android/app")
    if not (module / "src/main").is_dir():
        print(f"not an android module: {module}", file=sys.stderr)
        return 2
    faults: list[str] = []
    warns: list[str] = []
    check_layouts(module, faults, warns)
    check_setters(module, warns)
    for w in warns:
        print(f"warn: {w}")
    for f in faults:
        print(f"FAIL: {f}")
    if not faults and not warns:
        print("remoteviews: clean")
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main())
