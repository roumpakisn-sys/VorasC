import ast
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import streamlit_embeds as embeds


class StreamlitEmbedTests(unittest.TestCase):
    def test_modern_hidden_embeds_use_positive_dimensions_and_scoped_css(self):
        for kind, title in embeds._HIDDEN_TITLES.items():
            with self.subTest(kind=kind):
                st = SimpleNamespace(html=Mock(), iframe=Mock())
                legacy = Mock()
                with patch.dict(sys.modules, {"streamlit": st, "streamlit.components.v1": SimpleNamespace(html=legacy)}):
                    embeds.render_hidden_script("<script>test()</script>", kind=kind)
                st.iframe.assert_called_once_with("<script>test()</script>", width=1, height=1, tab_index=-1, alt=title)
                self.assertIn(f'[data-testid="stElementContainer"]:has(iframe[title="{title}"])', st.html.call_args.args[0])
                self.assertIn("display:none!important", st.html.call_args.args[0])
                legacy.assert_not_called()

    def test_modern_documents_keep_iframe_height_and_use_accessible_title(self):
        st = SimpleNamespace(iframe=Mock())
        with patch.dict(sys.modules, {"streamlit": st}):
            embeds.render_document("<html>test</html>", title="ΔΕΕ TRUEWORK")
        st.iframe.assert_called_once_with("<html>test</html>", width="stretch", height=680, alt="ΔΕΕ TRUEWORK")

    def test_minimum_supported_version_preserves_legacy_behaviour(self):
        st = SimpleNamespace()
        html = Mock()
        with patch.dict(sys.modules, {"streamlit": st, "streamlit.components.v1": SimpleNamespace(html=html)}):
            embeds.render_hidden_script("<script>test()</script>", kind="clock")
            html.assert_called_once_with("<script>test()</script>", width=0, height=0)
            html.reset_mock()
            embeds.render_document("<html>test</html>", title="ΔΕΕ")
            html.assert_called_once_with("<html>test</html>", height=680, scrolling=True)

    def test_running_pages_no_longer_call_obsolete_html_or_width_arguments(self):
        root = Path(__file__).resolve().parents[1]
        paths = [*root.glob("*.py"), *(root / "pages").glob("*.py")]
        for path in paths:
            if path.name in {"streamlit_embeds.py", "old_version_backup.py"}:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    # The existing login entrypoint needs a separate security
                    # review. Do not silently allow other deprecated arguments.
                    existing_login_button = (
                        path.name == "streamlit_app.py"
                        and ast.unparse(node.func) == "st.form_submit_button"
                        and len(node.args) == 1
                        and isinstance(node.args[0], ast.Constant)
                        and node.args[0].value == "Είσοδος"
                    )
                    if not existing_login_button:
                        self.assertFalse(any(kw.arg == "use_container_width" for kw in node.keywords),
                                         f"{path.name}:{node.lineno}")
                    self.assertNotEqual(ast.unparse(node.func), "components.html",
                                        f"{path.name}:{node.lineno}")
                if isinstance(node, ast.ImportFrom) and node.module == "streamlit.components.v1":
                    self.assertNotIn("html", [item.name for item in node.names], path.name)
