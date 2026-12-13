import unittest
from unittest.mock import patch
from pathlib import Path
from screentime.setup_helper import execute, validate
from screentime.setup_gui import parse_event

class SetupTests(unittest.TestCase):
    def request(self):
        return {"url": "https://zeitfarm.de/app", "user": "child", "code": "a"*32, "start": False}

    def test_validation(self):
        for key, value in (("url", "http://example.org"), ("code", "bad"), ("user", "../root"), ("start", "yes")):
            data = self.request()
            data[key] = value
            with self.assertRaises(ValueError):
                validate(data)

    def test_no_secret_in_report(self):
        events = []
        with patch("screentime.setup_helper.pair_client.pair", side_effect=RuntimeError("secret")):
            self.assertEqual(execute(self.request(), lambda *event: events.append(event)), 1)
        self.assertEqual(events, [("admin", "ok"), ("key", "failed")])
        self.assertIsNone(parse_event('{"step":"secret","status":"ok"}'))

    def test_success_without_start(self):
        events = []
        with patch("screentime.setup_helper.pair_client.pair", return_value=Path("/fake")), patch("screentime.setup_helper.broker_check"):
            self.assertEqual(execute(self.request(), lambda *event: events.append(event)), 0)
        self.assertIn(("service", "skipped"), events)
        self.assertIn(("broker", "ok"), events)


    def test_blank_code_selects_qr(self):
        data = self.request()
        data["code"] = ""
        with patch("screentime.setup_helper.device_pair.pair_qr", return_value=Path("/fake")) as qr, patch("screentime.setup_helper.broker_check"):
            self.assertEqual(execute(data, lambda *event: None), 0)
            qr.assert_called_once()


    def test_translation_function_not_shadowed_in_gui_callbacks(self):
        import ast
        import inspect
        from screentime import setup_gui
        tree = ast.parse(inspect.getsource(setup_gui))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = node.args
                parameters = args.posonlyargs + args.args + args.kwonlyargs
                parameters += [arg for arg in (args.vararg, args.kwarg) if arg is not None]
                self.assertNotIn("_", [arg.arg for arg in parameters], node.name)

    def test_new_pairing_defaults_to_gnome_and_respects_opt_out(self):
        for opt_out in (False, True):
            data = self.request()
            if opt_out:
                data["gnome"] = False
            with patch("screentime.setup_helper.pair_client.pair", return_value=Path("/fake")), \
                 patch("screentime.setup_helper.broker_check"), \
                 patch("screentime.setup_helper.setup_gnome.configure", return_value="enabled") as configure:
                self.assertEqual(execute(data, lambda *event: None), 0)
                if opt_out:
                    configure.assert_not_called()
                else:
                    configure.assert_called_once_with("child", "enable")

    def test_explicit_activation_modes_pass_through_both_pairing_flows(self):
        from screentime.setup_gui import PAIR_MODES
        self.assertEqual(PAIR_MODES, ((False, True), (True, True), (True, False)))
        for start, enforce in PAIR_MODES:
            for qr in (False, True):
                data = self.request()
                data.update(start=start, enforce=enforce, gnome=False)
                if qr:
                    data["code"] = ""
                target = ("screentime.setup_helper.device_pair.pair_qr" if qr else
                          "screentime.setup_helper.pair_client.pair")
                with patch(target, return_value=Path("/fake")) as pair, patch("screentime.setup_helper.broker_check"):
                    self.assertEqual(execute(data, lambda *event: None), 0)
                    args = pair.call_args.args[0]
                    self.assertIs(args.enforce, enforce)
                    self.assertIs(args.start, start)
        self.assertFalse(validate(self.request()).enforce)
        with self.assertRaises(ValueError):
            validate(dict(self.request(), enforce="true"))
