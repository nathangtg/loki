from __future__ import annotations

from src.graph.nodes.observe import _format_locator_elements
from src.tools.macui_tools import _did_ax_insert
from src.tools.utils.ax_locator import AXNode, _parse_pos_val, _parse_size_val, verify_ax_node_fresh


def _make_node(
    role: str,
    *,
    title: str = "",
    value: str = "",
    subrole: str = "",
    position: tuple[int, int] | None = (100, 100),
    size: tuple[int, int] | None = (80, 24),
    enabled: bool = True,
    parent: AXNode | None = None,
    ax_ref: object | None = None,
) -> AXNode:
    node = AXNode(
        role=role,
        title=title,
        description="",
        value=value,
        identifier="",
        role_description="",
        position=position,
        size=size,
        subrole=subrole,
        enabled=enabled,
        focused=False,
        parent=parent,
        _ax_ref=ax_ref,
    )
    if parent is not None:
        parent.children.append(node)
    return node


def test_secure_field_never_exposes_value_in_label():
    pw = _make_node("AXTextField", subrole="AXSecureTextField", value="s3cr3t!", title="")
    assert pw.is_secure is True
    assert pw.label == ""


def test_transient_sheet_dialog_context_skips_secure_fields():
    win = _make_node("AXWindow", title="Mail")
    sheet = _make_node("AXSheet", title="Confirm Delete", parent=win)
    _make_node("AXStaticText", value="Delete 'Report 12'? This cannot be undone.", parent=sheet)
    _make_node("AXTextField", subrole="AXSecureTextField", value="topsecret", parent=sheet)
    ok_btn = _make_node("AXButton", title="OK", parent=sheet)

    layer, dialog_text = ok_btn.transient_layer()
    assert layer == "sheet"
    assert "Confirm Delete" in dialog_text
    assert "Delete 'Report 12'?" in dialog_text
    assert "topsecret" not in dialog_text


def test_format_locator_elements_prioritizes_transient_layers_and_builds_snapshots():
    locators = [
        {"locator": "AXApp/AXButton[Bg]", "role": "AXButton", "label": "Background", "interactable": True, "center_x": 400, "center_y": 400},
        {
            "locator": "AXApp/AXSheet/AXButton[Delete]",
            "role": "AXButton",
            "label": "Delete",
            "interactable": True,
            "layer": "sheet",
            "dialog_text": "Delete item?",
            "center_x": 300,
            "center_y": 200,
        },
    ]
    formatted, loc_map, coords_map, snapshots = _format_locator_elements(locators)
    lines = formatted.splitlines()
    assert lines[0].startswith("[00]")
    assert "Delete (in open sheet)" in lines[0]
    assert loc_map["0"] == "AXApp/AXSheet/AXButton[Delete]"
    assert coords_map["0"] == (300, 200, "Delete")
    assert snapshots["0"]["layer"] == "sheet"
    assert snapshots["0"]["dialog_text"] == "Delete item?"


def test_verify_ax_node_fresh_detects_role_disabled_and_movement(monkeypatch):
    node = _make_node("AXButton", title="Save", position=(100, 100), size=(60, 24), ax_ref=object())

    monkeypatch.setattr(
        "src.tools.utils.ax_locator.ax_attrs_batch",
        lambda ref, attrs: {"AXRole": "AXButton", "AXEnabled": True, "AXPosition": "x:101 y:100", "AXSize": "w:60 h:24"},
    )
    assert verify_ax_node_fresh(node) is None

    monkeypatch.setattr(
        "src.tools.utils.ax_locator.ax_attrs_batch",
        lambda ref, attrs: {"AXRole": "AXButton", "AXEnabled": False, "AXPosition": "x:100 y:100", "AXSize": "w:60 h:24"},
    )
    assert verify_ax_node_fresh(node) == "element disabled"

    monkeypatch.setattr(
        "src.tools.utils.ax_locator.ax_attrs_batch",
        lambda ref, attrs: {"AXRole": "AXButton", "AXEnabled": True, "AXPosition": "x:150 y:100", "AXSize": "w:60 h:24"},
    )
    assert verify_ax_node_fresh(node) == "position moved"

    monkeypatch.setattr(
        "src.tools.utils.ax_locator.ax_attrs_batch",
        lambda ref, attrs: {"AXRole": None},
    )
    assert verify_ax_node_fresh(node) == "element gone"


def test_did_ax_insert_normalizes_nbsp_and_crlf():
    assert _did_ax_insert("hello world", "\n", "hello\u00a0world\n") is True
    assert _did_ax_insert("line1\nline2", "", "line1\r\nline2") is True
    assert _did_ax_insert("same", "same", "same") is False
    assert _did_ax_insert("foo", "foo", "foo foo", require_count_increase=True) is True
    assert _did_ax_insert("foo", "foo", "foo bar", require_count_increase=True) is False


def _count_nodes(root):
    count = 0
    stack = [root]
    while stack:
        node = stack.pop()
        count += 1
        stack.extend(node.children)
    return count


def _fake_batch_attrs(element):
    return {
        "AXRole": "AXGroup",
        "AXTitle": "",
        "AXDescription": "",
        "AXValue": None,
        "AXIdentifier": "",
        "AXRoleDescription": "",
        "AXSubrole": "",
        "AXEnabled": True,
        "AXFocused": False,
        "AXPosition": None,
        "AXSize": None,
        "AXChildren": element["children"],
    }


def _make_synthetic_tree(depth):
    if depth == 0:
        return {"children": []}
    return {"children": [_make_synthetic_tree(depth - 1), _make_synthetic_tree(depth - 1)]}


def test_build_node_enforces_node_budget(monkeypatch):
    import src.tools.utils.ax_locator as ax_locator

    monkeypatch.setattr(ax_locator, "ax_attrs_batch", _fake_batch_attrs)
    root_el = _make_synthetic_tree(6)  # 127 nodes without a budget

    tree = ax_locator._build_node(
        root_el, depth=0, max_depth=22, use_batch_ipc=True, prune_menus=False, remaining=[5]
    )
    assert tree is not None
    assert _count_nodes(tree) == 5


def test_build_node_without_budget_walks_whole_tree(monkeypatch):
    import src.tools.utils.ax_locator as ax_locator

    monkeypatch.setattr(ax_locator, "ax_attrs_batch", _fake_batch_attrs)
    root_el = _make_synthetic_tree(3)  # 15 nodes

    tree = ax_locator._build_node(
        root_el, depth=0, max_depth=22, use_batch_ipc=True, prune_menus=False, remaining=None
    )
    assert tree is not None
    assert _count_nodes(tree) == 15


def test_locator_cache_is_generation_based_not_time_based(monkeypatch):
    import src.tools.utils.ax_locator as ax_locator

    app = _make_node("AXApplication", title="App")
    app.locator_segment = "AXApplication[App]"
    app.locator_path = app.locator_segment
    btn = _make_node("AXButton", title="Save", parent=app)
    btn.locator_segment = "AXButton[Save]"
    btn.locator_path = f"{app.locator_path}/{btn.locator_segment}"

    ax_locator.cache_locator_tree(app, pid=42)
    # Arbitrarily long elapsed time: the old 5 s timer would have expired the cache here.
    monkeypatch.setattr(ax_locator.time, "monotonic", lambda: 1_000_000.0)
    assert ax_locator.get_cached_ax_node(btn.locator_path) is btn

    ax_locator.clear_locator_cache()
    assert ax_locator.get_cached_ax_node(btn.locator_path) is None

    # A fresh observe re-caches under the new generation and the node is reachable again.
    ax_locator.cache_locator_tree(app, pid=42)
    assert ax_locator.get_cached_ax_node(btn.locator_path) is btn
    ax_locator.clear_locator_cache()


class _Point:
    def __init__(self, x: float, y: float):
        self.x = x
        self.y = y


class _Size:
    def __init__(self, w: float, h: float):
        self.width = w
        self.height = h


_POINT_TYPE = "point"
_SIZE_TYPE = "size"


def _fake_ax_value_funcs(result):
    def fake_get(value, type_, out):
        return result

    return (fake_get, _POINT_TYPE, _SIZE_TYPE)


def test_parse_pos_val_prefers_axvaluegetvalue(monkeypatch):
    monkeypatch.setattr(
        "src.tools.utils.ax_locator._get_ax_value_funcs",
        lambda: _fake_ax_value_funcs((True, _Point(12.4, 34.9))),
    )
    assert _parse_pos_val(object()) == (12, 34)


def test_parse_size_val_prefers_axvaluegetvalue(monkeypatch):
    monkeypatch.setattr(
        "src.tools.utils.ax_locator._get_ax_value_funcs",
        lambda: _fake_ax_value_funcs((True, _Size(80, 24))),
    )
    assert _parse_size_val(object()) == (80, 24)


def test_parse_pos_val_falls_back_when_axvaluegetvalue_fails(monkeypatch):
    monkeypatch.setattr(
        "src.tools.utils.ax_locator._get_ax_value_funcs",
        lambda: _fake_ax_value_funcs((False, None)),
    )

    class _PosObj:
        x = 7
        y = 9

    assert _parse_pos_val(_PosObj()) == (7, 9)


def test_parse_pos_val_handles_none_output_via_regex_fallback(monkeypatch):
    monkeypatch.setattr(
        "src.tools.utils.ax_locator._get_ax_value_funcs",
        lambda: _fake_ax_value_funcs((True, None)),
    )
    assert _parse_pos_val("x:5.5 y:6.5") == (5, 6)


def test_parse_pos_val_none_input_returns_none():
    assert _parse_pos_val(None) is None


def test_parse_size_val_zero_size_returns_none(monkeypatch):
    monkeypatch.setattr(
        "src.tools.utils.ax_locator._get_ax_value_funcs",
        lambda: _fake_ax_value_funcs((True, _Size(0, 0))),
    )
    assert _parse_size_val(object()) is None


def test_resolve_frontmost_target_pid_skips_loki_orb(monkeypatch):
    import sys
    import types
    import src.tools.utils.ax_locator as ax_locator
    from src.tools.utils.cgevent_poster import WindowEntry

    class _FrontApp:
        def processIdentifier(self):
            return 999

        def bundleIdentifier(self):
            return "com.loki.assistant"

        def localizedName(self):
            return "LokiOrb"

    class _Workspace:
        @staticmethod
        def sharedWorkspace():
            return types.SimpleNamespace(frontmostApplication=lambda: _FrontApp())

    monkeypatch.setenv("LOKI_MAC_BRIDGE", "0")
    monkeypatch.setattr(ax_locator.platform, "system", lambda: "Darwin")
    monkeypatch.setitem(sys.modules, "Cocoa", types.SimpleNamespace(NSWorkspace=_Workspace))
    monkeypatch.setattr(
        "src.tools.utils.cgevent_poster.list_on_screen_windows",
        lambda: [
            WindowEntry(1, 999, "LokiOrb", layer=0, x=0, y=0, width=400, height=400, alpha=1.0),
            WindowEntry(2, 4242, "Safari", layer=0, x=0, y=0, width=1200, height=800, alpha=1.0),
        ],
    )
    assert ax_locator.resolve_frontmost_target_pid() == 4242


def test_ax_click_tool_raises_and_retries_when_occluded(monkeypatch):
    import src.tools.macui_tools as macui_mod
    from src.tools.utils.cgevent_poster import PostResult

    node = _make_node("AXButton", title="Play", position=(100, 100), size=(60, 24))
    node.locator_path = "AXApplication[Music]/AXButton[Play]"

    monkeypatch.setattr(macui_mod, "_resolve_ax_node", lambda *a, **k: (node, None))
    monkeypatch.setattr(macui_mod, "verify_ax_node_fresh", lambda *a, **k: None)
    monkeypatch.setattr(macui_mod, "_perform_ax_click", lambda *a, **k: None)
    monkeypatch.setattr(macui_mod, "execution_mode", lambda: "drive")
    monkeypatch.setattr(macui_mod, "find_app_pid", lambda name: 777 if name == "Music" else None)

    activated: list[int] = []
    monkeypatch.setattr(macui_mod, "activate_pid", lambda pid, **k: activated.append(pid) or True)

    attempts: list[tuple[float, float, int | None, str | None]] = []

    class _FakePoster:
        def click(self, x, y, *, target_pid=None, mode=None, click_count=1):
            attempts.append((x, y, target_pid, mode))
            if len(attempts) == 1:
                return PostResult(False, "none", error="off_target_window: blocked by Terminal")
            return PostResult(True, "hid-events", message="Clicked")

    monkeypatch.setattr(macui_mod, "get_poster", lambda: _FakePoster())

    out = macui_mod.AXLocatorClickTool()._run("Play")
    assert out.startswith("Clicked 'Play' at (130,112) via hid-events.")
    assert activated == [777]
    assert len(attempts) == 2
