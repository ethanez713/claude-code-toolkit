"""Widget faults the checker must report, on synthetic Android modules."""
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import check_remoteviews

NS = 'xmlns:android="http://schemas.android.com/apk/res/android"'


class CheckRemoteViewsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.module = Path(tmp.name) / "app"
        self.write("src/main/res/xml/widget_info.xml",
                   f'<appwidget-provider {NS} android:initialLayout="@layout/widget"/>')
        self.write("src/main/res/layout/widget.xml", f"<LinearLayout {NS}/>")

    def write(self, relative, text):
        path = self.module / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def check(self):
        out = io.StringIO()
        with mock.patch("sys.argv", ["check_remoteviews.py", str(self.module)]), redirect_stdout(out):
            code = check_remoteviews.main()
        return code, out.getvalue()

    def test_given_only_allowed_classes_when_checked_then_the_module_is_clean(self):
        self.write("src/main/res/layout/widget.xml",
                   f"<LinearLayout {NS}>\n  <!-- <View/> -->\n  <android.widget.TextView/>\n</LinearLayout>")
        self.assertEqual(self.check(), (0, "remoteviews: clean\n"))

    def test_given_a_plain_view_when_checked_then_its_line_fails(self):
        self.write("src/main/res/layout/widget.xml", f"<LinearLayout {NS}>\n  <View/>\n</LinearLayout>")
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("widget.xml:2: <View>", out)

    def test_given_a_tag_after_another_on_one_line_when_checked_then_it_fails(self):
        self.write("src/main/res/layout/widget.xml", f"<LinearLayout {NS}><TextView/><View/></LinearLayout>")
        self.assertEqual(self.check()[0], 1)

    def test_given_a_custom_class_named_like_an_allowed_one_when_checked_then_it_fails(self):
        self.write("src/main/res/layout/widget.xml", f"<LinearLayout {NS}><com.example.TextView/></LinearLayout>")
        self.assertEqual(self.check()[0], 1)

    def test_given_a_fault_in_an_included_layout_when_checked_then_it_fails(self):
        self.write("src/main/res/layout/widget.xml",
                   f'<LinearLayout {NS}><include layout="@layout/row"/></LinearLayout>')
        self.write("src/main/res/layout/row.xml", '<merge><include layout="@layout/row"/><View/></merge>')
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("row.xml:1: <View>", out)

    def test_given_a_fault_only_in_a_qualified_layout_when_checked_then_it_fails(self):
        self.write("src/main/res/layout-night/widget.xml", "<LinearLayout><View/></LinearLayout>")
        self.assertIn("layout-night/widget.xml:1: <View>", self.check()[1])

    def test_given_a_missing_layout_when_checked_then_it_warns(self):
        (self.module / "src/main/res/layout/widget.xml").unlink()
        code, out = self.check()
        self.assertEqual(code, 0)
        self.assertIn("warn: widget.xml", out)

    def test_given_a_malformed_layout_when_checked_then_it_fails(self):
        self.write("src/main/res/layout/widget.xml", "<LinearLayout>")
        self.assertEqual(self.check()[0], 1)

    def test_given_a_checkbox_when_min_sdk_is_below_31_then_it_fails(self):
        self.write("src/main/res/layout/widget.xml", "<LinearLayout><CheckBox/></LinearLayout>")
        for line in ("minSdk = 26", "minSdk 26", "minSdkVersion 26", "minSdkVersion(26)"):
            with self.subTest(line=line):
                self.write("build.gradle.kts", line)
                self.assertEqual(self.check()[0], 1)

    def test_given_a_checkbox_when_min_sdk_is_31_then_it_is_clean(self):
        self.write("src/main/res/layout/widget.xml", "<LinearLayout><CheckBox/></LinearLayout>")
        self.write("build.gradle", "minSdkVersion 31")
        self.assertEqual(self.check()[0], 0)

    def test_given_an_unlisted_setter_when_checked_then_each_source_layout_warns(self):
        call = 'RemoteViews v;\nv.setInt(\n    R.id.bar,\n    "setIndeterminateTint",\n    c)'
        for path in ("src/main/java/W.kt", "src/main/kotlin/W.kt", "src/main/java/W.java"):
            with self.subTest(path=path):
                self.write(path, call)
                code, out = self.check()
                self.assertEqual(code, 0)
                self.assertIn(f'{path}:2: "setIndeterminateTint"', out)
                (self.module / path).unlink()

    def test_given_a_known_setter_when_checked_then_the_module_is_clean(self):
        self.write("src/main/java/W.kt", 'RemoteViews(p, l).setInt(R.id.a, "setMaxLines", 2)')
        self.assertEqual(self.check(), (0, "remoteviews: clean\n"))


if __name__ == "__main__":
    unittest.main()
