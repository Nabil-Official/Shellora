import io
import os
import sys
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from shellora import cli, config, llm, ui  # noqa: E402


class LogoTests(unittest.TestCase):
    def test_rows_are_equal_width_and_spell_a_word(self):
        rows = ui.logo_rows()
        self.assertEqual(len(rows), 3)
        self.assertEqual({len(r) for r in rows}, {24})              # 8 letters x 3 columns

    def test_logo_prints_credit_and_version(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            ui.logo("9.9.9")
        out = buf.getvalue()
        self.assertIn("Nabil Rahman", out)
        self.assertIn("v9.9.9", out)
        self.assertIn("╔═╗╦ ╦╔═╗╦  ╦  ╔═╗╦═╗╔═╗", out)

    def test_screen_is_cleared_only_on_a_real_terminal(self):
        buf = io.StringIO()                                           # not a tty
        with redirect_stdout(buf):
            ui.logo("1.0.0")
        self.assertNotIn("\033[2J", buf.getvalue())

        class TTY(io.StringIO):
            def isatty(self):
                return True

        tty = TTY()
        old = os.environ.pop("SHELLORA_NO_CLEAR", None)
        try:
            with redirect_stdout(tty):
                ui.logo("1.0.0")
        finally:
            if old is not None:
                os.environ["SHELLORA_NO_CLEAR"] = old
        out = tty.getvalue()
        self.assertIn("\033[2J", out)
        self.assertIn("\033[3J", out)                      # scrollback too, so nothing old stays above the logo
        self.assertTrue(out.index("\033[H") < out.index("SHELLORA") if "SHELLORA" in out else True)

    def test_clear_can_be_disabled(self):
        class TTY(io.StringIO):
            def isatty(self):
                return True

        tty = TTY()
        os.environ["SHELLORA_NO_CLEAR"] = "1"
        try:
            with redirect_stdout(tty):
                ui.logo("1.0.0")
        finally:
            del os.environ["SHELLORA_NO_CLEAR"]
        self.assertNotIn("\033[2J", tty.getvalue())


class SetupPromptTests(unittest.TestCase):
    def test_provider_prompt_says_select(self):
        import tempfile
        seen = []
        orig = cli._ask_input
        old_env = dict(os.environ)
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["XDG_CONFIG_HOME"] = tmp
            try:
                cli._ask_input = lambda prompt: seen.append(prompt)      # returns None -> setup stops
                with redirect_stdout(io.StringIO()):
                    cli.setup()
            finally:
                cli._ask_input = orig
                os.environ.clear()
                os.environ.update(old_env)
        self.assertIn("Select :", seen[0])
        self.assertNotIn("Number", seen[0])


class ModelListTests(unittest.TestCase):
    OR = "https://openrouter.ai/api/v1"

    def test_openrouter_preset_is_the_free_model(self):
        presets = {name: model for name, _u, model, _k in config.PROVIDERS}
        self.assertEqual(presets["OpenRouter"], "nvidia/nemotron-3.5-lightning:free")

    def test_free_models_come_first_only_on_openrouter(self):
        models = ["a/paid", "b/other:free", "c/paid2", "d/more:free"]
        self.assertEqual(cli._order_models(self.OR, models), ["b/other:free", "d/more:free", "a/paid", "c/paid2"])
        self.assertEqual(cli._order_models("https://api.groq.com/openai/v1", models), models)

    def test_free_label_is_shown_for_openrouter_only(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli._print_model_list(self.OR, ["x:free", "y"], ["x:free", "y"])
        lines = buf.getvalue().splitlines()
        self.assertIn("free", lines[0].split("x:free")[1])
        self.assertNotIn("free", lines[1].replace("y", ""))
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli._print_model_list("https://api.groq.com/openai/v1", ["x:free"], ["x:free"])
        self.assertEqual(buf.getvalue().count("free"), 1)             # just the model name itself

    def test_default_survives_when_preset_is_beyond_the_first_30(self):
        names = [f"vendor/model-{i:03d}" for i in range(80)]
        preset = "zzz/target:free"
        orig_list, orig_input = llm.list_models, cli._ask_input
        seen = {}
        try:
            llm.list_models = lambda cfg: names + [preset]
            cli._ask_input = lambda prompt: seen.setdefault("prompt", prompt) and ""   # user presses Enter
            with redirect_stdout(io.StringIO()):
                chosen = cli._choose_model("https://api.example.com/v1", "k", preset)
        finally:
            llm.list_models, cli._ask_input = orig_list, orig_input
        self.assertEqual(chosen, preset)
        self.assertIn(f"[{preset}]", seen["prompt"])                    # shown as the default, not "[required]"

    def test_openrouter_free_preset_is_listed_first_and_default(self):
        models = ["openai/gpt-4o"] * 3 + ["nvidia/nemotron-3.5-lightning:free"]
        orig_list, orig_input = llm.list_models, cli._ask_input
        seen = {}
        try:
            llm.list_models = lambda cfg: models
            cli._ask_input = lambda prompt: seen.setdefault("prompt", prompt) and ""
            buf = io.StringIO()
            with redirect_stdout(buf):
                chosen = cli._choose_model(self.OR, "k", "nvidia/nemotron-3.5-lightning:free")
        finally:
            llm.list_models, cli._ask_input = orig_list, orig_input
        self.assertEqual(chosen, "nvidia/nemotron-3.5-lightning:free")
        self.assertIn("[nvidia/nemotron-3.5-lightning:free]", seen["prompt"])
        first_item = [l for l in buf.getvalue().splitlines() if l.strip().startswith("1")][0]
        self.assertIn("nemotron", first_item)


if __name__ == "__main__":
    unittest.main()
