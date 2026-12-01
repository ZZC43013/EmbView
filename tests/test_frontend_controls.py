"""Static contracts for every clickable control in the single-page frontend."""

import re
from pathlib import Path


HTML_PATH = Path(__file__).resolve().parents[1] / "frontend" / "index.html"


def _source() -> str:
    return HTML_PATH.read_text(encoding="utf-8") + "\n" + (HTML_PATH.parent / "app.js").read_text(encoding="utf-8")


def test_all_inline_click_handlers_exist() -> None:
    source = _source()
    handlers = set(re.findall(r'onclick="([A-Za-z_$][\w$]*)\s*\(', source))
    assert handlers, "expected inline click handlers"
    missing = {
        name
        for name in handlers
        if not re.search(rf"(?:async\s+)?function\s+{re.escape(name)}\s*\(", source)
    }
    assert not missing, f"undefined click handlers: {sorted(missing)}"


def test_every_static_button_has_a_binding_contract() -> None:
    source = _source()
    buttons = re.findall(r"<button\b([^>]*)>", source)
    assert len(buttons) >= 30

    delegated_classes = {"nav-btn", "filter-btn", "sort-btn"}
    bound_ids = {
        "aiToggle",
        "aiSearchBtn",
        "chatClearBtn",
        "chatSendBtn",
        "pdfViewerClose",
        "pdfPrevBtn",
        "pdfNextBtn",
    }
    unbound = []
    for attrs in buttons:
        if "onclick=" in attrs:
            continue
        class_match = re.search(r'class="([^"]+)"', attrs)
        classes = set(class_match.group(1).split()) if class_match else set()
        if classes & delegated_classes:
            continue
        id_match = re.search(r'id="([^"]+)"', attrs)
        if id_match and id_match.group(1) in bound_ids:
            continue
        unbound.append(attrs.strip())

    assert not unbound, f"buttons without a binding contract: {unbound}"
    for css_class in delegated_classes:
        assert f"querySelectorAll('.{css_class}')" in source
    for element_id in bound_ids:
        assert f"getElementById('{element_id}')" in source


def test_api_calls_use_one_explicit_response_contract() -> None:
    source = _source()
    assert "window.fetch =" not in source
    assert "function fetchApiJson" in source
    assert "../backend/pdf_list.json" not in source
    assert "`${API_BASE}/search_pdf`" not in source
    assert "`${API_BASE}/get_chapter_content`" not in source
    assert "`${API_BASE}/api/search_pdf`" in source
    assert "`${API_BASE}/api/chapter_content`" in source


def test_reinitialization_and_retry_paths_are_idempotent() -> None:
    source = _source()
    assert "if (_viewSwitchInitialized) return;" in source
    assert "_pendingUploadType === 'ds'" in source
    assert "_pendingUploadType === 'svd'" in source
    assert "_pendingUploadType = 'rm'" in source

