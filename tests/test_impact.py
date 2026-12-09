import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from shellora import impact  # noqa: E402


def text(effect):
    return "\n".join(f"{label} {line}" for label, line in effect.rows)


class ImpactTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, rel, content="x"):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(content)
        return path

    def pv(self, command):
        return impact.preview(command, self.root)

    # ---- rm
    def test_rm_glob_counts_matches_and_changes_nothing(self):
        for name in ("a.log", "b.log", "c.log", "keep.txt"):
            self.make(name, "12345")
        e = self.pv("rm *.log")
        self.assertIn("Deletes 3 files", text(e))
        self.assertEqual(e.deleted, 3)
        self.assertEqual(sorted(os.listdir(self.root)), ["a.log", "b.log", "c.log", "keep.txt"])

    def test_rm_recursive_counts_nested_content(self):
        self.make("proj/a.txt", "1234567890")
        self.make("proj/sub/b.txt", "12345")
        e = self.pv("rm -rf proj")
        self.assertIn("Deletes 2 files and 2 folders", text(e))
        self.assertIn("15 B", text(e))
        self.assertTrue(os.path.exists(os.path.join(self.root, "proj", "sub", "b.txt")))

    def test_rm_quoted_glob_is_not_expanded(self):
        self.make("a.log")
        self.assertIn("Nothing matches", text(self.pv('rm "*.log"')))

    def test_rm_folder_without_r_is_skipped(self):
        self.make("dir/a.txt")
        out = text(self.pv("rm dir"))
        self.assertIn("folders need -r", out)

    def test_rm_after_cd(self):
        self.make("sub/x.tmp")
        self.make("sub/y.tmp")
        self.assertIn("Deletes 2 files", text(self.pv("cd sub && rm *.tmp")))

    def test_rm_with_sudo_prefix(self):
        self.make("a.log")
        self.assertIn("Deletes 1 file", text(self.pv("sudo rm a.log")))

    def test_rm_unset_variable_is_reported_not_guessed(self):
        os.environ.pop("SHELLORA_TEST_UNSET", None)
        self.assertIn("Cannot preview", text(self.pv("rm $SHELLORA_TEST_UNSET/x")))

    def test_rm_command_substitution_is_reported(self):
        self.assertIn("Cannot preview", text(self.pv("rm $(ls)")))

    # ---- mv / cp
    def test_mv_overwrite_is_flagged(self):
        self.make("a.txt", "new")
        self.make("b.txt", "old content")
        out = text(self.pv("mv a.txt b.txt"))
        self.assertIn("OVERWRITES 1 existing file", out)

    def test_mv_into_folder_flags_name_clashes(self):
        self.make("a.txt")
        self.make("dest/a.txt")
        self.assertIn("OVERWRITES 1", text(self.pv("mv a.txt dest/")))

    def test_mv_without_conflict_is_quiet(self):
        self.make("a.txt")
        self.assertEqual(self.pv("mv a.txt c.txt").rows, [])

    def test_cp_no_clobber_does_not_warn(self):
        self.make("a.txt")
        self.make("b.txt")
        self.assertEqual(self.pv("cp -n a.txt b.txt").rows, [])

    # ---- redirects / tee / sed
    def test_redirect_overwrite(self):
        self.make("notes.txt", "important")
        self.assertIn("Overwrites", text(self.pv("echo hi > notes.txt")))

    def test_append_and_new_file_are_quiet(self):
        self.make("notes.txt", "important")
        self.assertEqual(self.pv("echo hi >> notes.txt").rows, [])
        self.assertEqual(self.pv("echo hi > brand_new.txt").rows, [])
        self.assertEqual(self.pv("ls 2>&1 > /dev/null").rows, [])

    def test_sed_in_place(self):
        self.make("conf.txt", "a")
        out = text(self.pv("sed -i 's/a/b/' conf.txt"))
        self.assertIn("Edits 1 file in place", out)
        self.assertIn("No backup", out)

    def test_sed_with_backup_suffix(self):
        self.make("conf.txt", "a")
        self.assertNotIn("No backup", text(self.pv("sed -i.bak 's/a/b/' conf.txt")))

    def test_tee_overwrite(self):
        self.make("out.txt", "keep me")
        self.assertIn("Overwrites", text(self.pv("echo x | tee out.txt")))
        self.assertEqual(self.pv("echo x | tee -a out.txt").rows, [])

    # ---- chmod / find
    def test_chmod_recursive_counts(self):
        self.make("d/a")
        self.make("d/s/b")
        self.assertIn("2 files and 2 folders", text(self.pv("chmod -R 755 d")))

    def test_find_delete_is_a_dry_run(self):
        self.make("one.tmp")
        self.make("sub/two.tmp")
        self.make("keep.txt")
        e = self.pv("find . -name '*.tmp' -delete")
        self.assertIn("would remove 2 items", text(e))
        self.assertTrue(os.path.exists(os.path.join(self.root, "one.tmp")))   # nothing was deleted
        self.assertTrue(os.path.exists(os.path.join(self.root, "sub", "two.tmp")))

    def test_find_exec_is_never_run(self):
        self.make("a.tmp")
        out = text(self.pv("find . -name '*.tmp' -exec rm {} \\;"))
        self.assertIn("Cannot preview", out)
        self.assertTrue(os.path.exists(os.path.join(self.root, "a.tmp")))

    # ---- robustness
    def test_unknown_and_broken_input_never_raises(self):
        for command in ["", "ls", "echo 'unbalanced", "rm", "mv", "cp a", ";;;", "rm -rf", "cd", "\n"]:
            self.assertIsInstance(impact.preview(command, self.root), impact.Impact)

    def test_large_delete_sets_deleted_count(self):
        for i in range(120):
            self.make(f"f{i}.dat")
        self.assertGreaterEqual(self.pv("rm *.dat").deleted, 100)


if __name__ == "__main__":
    unittest.main()
