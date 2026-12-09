import importlib.machinery
import importlib.util
import os
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI_PATH = os.path.join(ROOT, "bin", "omarchy-tablet-mode")


def load_cli(home):
    """Import the CLI with its paths pointed into a throwaway HOME."""
    env = {"HOME": home, "XDG_CONFIG_HOME": "", "XDG_STATE_HOME": "",
           "HYPRLAND_INSTANCE_SIGNATURE": "sig-now"}
    with mock.patch.dict(os.environ, env):
        loader = importlib.machinery.SourceFileLoader("tablet_mode_cli", CLI_PATH)
        spec = importlib.util.spec_from_loader(loader.name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
    return module


def kernel_device(name, switches=0, **props):
    return {"name": name, "switches": switches, "props": props}


class CliTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.cli = load_cli(self.home)
        env = mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "sig-now"})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.tmp.cleanup)

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as handle:
            handle.write(text)

    def read(self, path):
        with open(path) as handle:
            return handle.read()


class PositionsTest(CliTestCase):
    def test_named_and_relative_positions(self):
        resolve = self.cli.resolve_position
        self.assertEqual(resolve("left", 0), 3)
        self.assertEqual(resolve("next", 3), 0)
        self.assertEqual(resolve("prev", 0), 3)
        self.assertEqual(resolve("2", 0), 2)
        self.assertIsNone(resolve("4", 0))
        self.assertIsNone(resolve("sideways", 0))

    def test_every_mapping_is_a_permutation(self):
        for name, mapping in self.cli.MAPPINGS.items():
            self.assertEqual(sorted(mapping), sorted(self.cli.ORIENTATIONS), name)
            self.assertEqual(sorted(mapping.values()), [0, 1, 2, 3], name)


class MappingTest(CliTestCase):
    def test_standard_turns_the_way_gnome_and_iio_hyprland_do(self):
        # mutter's meta_orientation_to_transform: left-up is 90 degrees, right-up 270.
        standard = self.cli.MAPPINGS["standard"]
        self.assertEqual((standard["left-up"], standard["right-up"]), (1, 3))

    def test_each_mounting_is_standard_with_its_named_mirror(self):
        m = self.cli.MAPPINGS
        s = m["standard"]
        self.assertEqual(m["portrait-swapped"], dict(s, **{"right-up": s["left-up"],
                                                          "left-up": s["right-up"]}))
        self.assertEqual(m["landscape-swapped"], dict(s, **{"normal": s["bottom-up"],
                                                           "bottom-up": s["normal"]}))
        self.assertEqual(m["rotated-180"], {k: (v + 2) % 4 for k, v in s.items()})

    def test_a_named_mounting_is_used(self):
        self.assertEqual(self.cli.resolve_mapping("portrait-swapped"), "portrait-swapped")

    def test_anything_else_is_standard(self):
        for name in ("auto", None, "", "sideways"):
            self.assertEqual(self.cli.resolve_mapping(name), "standard", name)


class SettingsTest(CliTestCase):
    def test_settings_are_read_from_the_entry_in_the_bar_layout(self):
        self.write(self.cli.SHELL_JSON, """{"bar": {"layout": {"right": [
            {"id": "omarchy.tray"},
            {"id": "andreiyurik.tablet-mode", "mapping": "rotated-180"}]}}}""")
        self.assertEqual(self.cli.plugin_entry()["mapping"], "rotated-180")
        self.assertTrue(self.cli.plugin_enabled())

    def test_a_mention_elsewhere_does_not_count_as_enabled(self):
        self.write(self.cli.SHELL_JSON, '{"note": "andreiyurik.tablet-mode", "plugins": []}')
        self.assertFalse(self.cli.plugin_enabled())

    def test_a_broken_shell_json_means_disabled(self):
        self.write(self.cli.SHELL_JSON, "{not json")
        self.assertIsNone(self.cli.plugin_entry())


class DesiredTransformTest(CliTestCase):
    def desired(self, **kwargs):
        args = {"mapping": self.cli.MAPPINGS["standard"], "is_locked": False, "is_folded": True, "orientation": "left-up",
                "recorded": 0}
        args.update(kwargs)
        return self.cli.desired_transform(**args)

    def test_folded_follows_the_sensor(self):
        self.assertEqual(self.desired(), 1)

    def test_open_stands_upright(self):
        self.assertEqual(self.desired(is_folded=False, recorded=1), 0)

    def test_a_lock_holds_what_was_recorded_even_after_a_reload_straightened_it(self):
        self.assertEqual(self.desired(is_locked=True, recorded=3), 3)

    def test_no_sensor_reading_holds_what_was_recorded(self):
        self.assertEqual(self.desired(orientation=None, recorded=2), 2)
        self.assertEqual(self.desired(orientation="undefined", recorded=2), 2)

    def test_an_unknown_fold_follows_the_sensor(self):
        self.assertEqual(self.desired(is_folded=None), 1)


class ConfTest(CliTestCase):
    def test_round_trip(self):
        conf = {"panel": "eDP-1", "mode": "1920x1200@60.026", "transform": 1,
                "touch": ["wacom-finger", "wacom-pen"], "internal": ["kbd"]}
        self.assertTrue(self.cli.write_conf(conf))
        read = self.cli.read_conf()
        self.assertEqual(read["panel"], "eDP-1")
        self.assertEqual(read["mode"], "1920x1200@60.026")
        self.assertEqual(read["transform"], "1")
        self.assertEqual(read["touch"], ["wacom-finger", "wacom-pen"])

    def test_unchanged_conf_is_not_rewritten(self):
        conf = {"panel": "eDP-1", "touch": [], "internal": []}
        self.assertTrue(self.cli.write_conf(conf))
        self.assertFalse(self.cli.write_conf(conf))

    def test_a_newline_in_a_device_name_cannot_forge_a_line(self):
        self.cli.write_conf({"panel": "eDP-1", "touch": ["evil\npanel=HDMI-A-1"],
                             "internal": []})
        self.assertEqual(self.cli.read_conf()["panel"], "eDP-1")
        self.assertEqual(self.cli.read_conf()["touch"], [])

    def test_lua_string_escapes_quotes_and_backslashes(self):
        self.assertEqual(self.cli.lua_string('a"b\\c'), '"a\\"b\\\\c"')


class FoldTest(CliTestCase):
    def detect_as(self, model, product_name=None):
        cli = self.cli
        with mock.patch.object(cli, "detect_model", return_value=model), \
                mock.patch.object(cli, "detect_product_name", return_value=product_name), \
                mock.patch.object(cli, "hyprctl", return_value={}), \
                mock.patch.object(cli, "kernel_input_devices", return_value=[]), \
                mock.patch.object(cli, "detect_panel", return_value=None), \
                mock.patch.object(cli, "detect_tablet_switches", return_value=["HP WMI hotkeys"]), \
                mock.patch.object(cli, "detect_tablet_sysfs", return_value="/sys/devices/platform/hp-wmi/tablet"):
            return cli.detect()

    def test_a_model_whose_fold_goes_unreported_has_no_fold_sensor(self):
        conf = self.detect_as("HP ENVY x360 Convertible 13-ar0xxx")
        self.assertEqual(conf["tablet_switch"], [])
        self.assertIsNone(conf["tablet_sysfs"])
        self.assertFalse(self.cli.has_fold_sensor(conf))

    def test_a_placeholder_product_version_does_not_hide_the_model(self):
        conf = self.detect_as("Type1ProductConfigId",
                              "HP Envy x360 2-in-1 Laptop 16-ad0xxx")
        self.assertEqual(conf["tablet_switch"], [])
        self.assertIsNone(conf["tablet_sysfs"])

    def test_other_models_keep_their_fold_sensor(self):
        conf = self.detect_as("HP ENVY x360 Convertible 15-ee0xxx")
        self.assertEqual(conf["tablet_switch"], ["HP WMI hotkeys"])
        self.assertEqual(conf["tablet_sysfs"], "/sys/devices/platform/hp-wmi/tablet")
        self.assertTrue(self.cli.has_fold_sensor(conf))

    def test_sysfs_wins_over_a_switch_event(self):
        sysfs = os.path.join(self.home, "tablet_mode")
        self.write(sysfs, "0\n")
        self.write(self.cli.FOLD_FILE, "sig-now 1\n")
        conf = {"tablet_sysfs": sysfs, "tablet_switch": ["Switch"]}
        self.assertIs(self.cli.folded(conf), False)

    def test_hp_wmi_stuck_open_uses_intel_hid_tent_event(self):
        conf = {"tablet_sysfs": "/sys/devices/platform/hp-wmi/tablet",
                "tablet_switch": ["Intel HID switches"]}
        with mock.patch.object(self.cli, "fold_event", return_value=True), \
                mock.patch.object(self.cli, "read_text", return_value="0"):
            self.assertIs(self.cli.folded(conf), True)
        with mock.patch.object(self.cli, "fold_event", return_value=False), \
                mock.patch.object(self.cli, "read_text", return_value="1"):
            self.assertIs(self.cli.folded(conf), False)

    def test_hp_wmi_with_intel_hid_and_no_event_uses_sysfs(self):
        conf = {"tablet_sysfs": "/sys/devices/platform/hp-wmi/tablet",
                "tablet_switch": ["Intel HID switches"]}
        with mock.patch.object(self.cli, "fold_event", return_value=None), \
                mock.patch.object(self.cli, "read_text", return_value="0"):
            self.assertIs(self.cli.folded(conf), False)

    def test_hp_wmi_without_intel_hid_keeps_sysfs_priority(self):
        conf = {"tablet_sysfs": "/sys/devices/platform/hp-wmi/tablet",
                "tablet_switch": ["HP WMI hotkeys"]}
        with mock.patch.object(self.cli, "fold_event", return_value=True), \
                mock.patch.object(self.cli, "read_text", return_value="0"):
            self.assertIs(self.cli.folded(conf), False)

    def test_hp_intel_hid_confirmed_tent_ignores_stale_hp_wmi(self):
        conf = {"tablet_sysfs": "/sys/devices/platform/hp-wmi/tablet",
                "tablet_switch": ["Intel HID switches"]}
        with mock.patch.object(self.cli, "read_conf", return_value=conf), \
                mock.patch.object(self.cli, "fold_event", return_value=True), \
                mock.patch.object(self.cli, "read_text", return_value="0"), \
                mock.patch.object(self.cli, "hyprctl", return_value=[]):
            self.assertTrue(self.cli.fold_still_held())

    def test_hp_wmi_without_intel_hid_still_prevents_unsafe_input_disable(self):
        conf = {"tablet_sysfs": "/sys/devices/platform/hp-wmi/tablet",
                "tablet_switch": ["HP WMI hotkeys"]}
        with mock.patch.object(self.cli, "read_conf", return_value=conf), \
                mock.patch.object(self.cli, "fold_event", return_value=True), \
                mock.patch.object(self.cli, "read_text", return_value="0"), \
                mock.patch.object(self.cli, "hyprctl", return_value=[]):
            self.assertFalse(self.cli.fold_still_held())

    def test_switch_event_from_this_session_counts(self):
        self.write(self.cli.FOLD_FILE, "sig-now 1\n")
        self.assertIs(self.cli.folded({"tablet_switch": ["Switch"]}), True)

    def test_switch_event_from_an_earlier_session_does_not(self):
        self.write(self.cli.FOLD_FILE, "sig-before 1\n")
        self.assertIs(self.cli.folded({"tablet_switch": ["Switch"]}), False)

    def test_no_sensor_at_all_is_unknown(self):
        self.assertIsNone(self.cli.folded({"touch": [], "internal": [], "tablet_switch": []}))

    def test_a_switch_without_an_event_yet_starts_open(self):
        self.assertIs(self.cli.folded({"tablet_switch": ["Switch"]}), False)

    def test_an_event_from_a_switch_detection_never_saw_still_counts(self):
        # intel-hid registers its switch device only on the first fold.
        self.write(self.cli.FOLD_FILE, "sig-now 1\n")
        self.assertIs(self.cli.folded({"tablet_switch": []}), True)
        self.assertTrue(self.cli.has_fold_sensor({"tablet_switch": []}))

    def fold_with(self, action, sysfs_after, monitors=(), later_event=None):
        """Run `fold`, with sysfs (and maybe a later switch event) as they
        stand once the confirmation wait is over."""
        sysfs = os.path.join(self.home, "tablet_mode")
        self.write(sysfs, "0\n")
        self.write(self.cli.SHELL_JSON, '{"bar": {"layout": {"right": [{"id": "%s"}]}}}'
                   % self.cli.PLUGIN_ID)
        self.cli.write_conf({"tablet_sysfs": sysfs, "internal": ["kbd"]})

        def wait(_seconds):
            self.write(sysfs, sysfs_after)
            if later_event is not None:
                self.write(self.cli.FOLD_FILE, "sig-now %d\n" % later_event)

        with mock.patch.object(self.cli, "apply_input") as apply_input, \
                mock.patch.object(self.cli.time, "sleep", side_effect=wait) as sleep, \
                mock.patch.object(self.cli, "hyprctl", return_value=list(monitors)):
            self.cli.cmd_fold(action)
        return apply_input, sleep

    def test_a_fold_that_holds_switches_the_keyboard_off_once_sysfs_catches_up(self):
        apply_input, sleep = self.fold_with("on", "1\n")
        sleep.assert_called_once_with(self.cli.FOLD_CONFIRM_SECONDS)
        apply_input.assert_called_once_with(True)

    def test_a_momentary_fold_on_opening_the_lid_leaves_the_keyboard_on(self):
        apply_input, _ = self.fold_with("on", "0\n")
        self.assertFalse(apply_input.called)

    def test_a_fold_undone_by_a_later_event_leaves_the_keyboard_on(self):
        apply_input, _ = self.fold_with("on", "1\n", later_event=0)
        self.assertFalse(apply_input.called)

    def test_a_fold_while_a_display_is_black_leaves_the_keyboard_on(self):
        black = {"name": "HDMI-A-1", "width": 0, "height": 0, "disabled": False}
        apply_input, _ = self.fold_with("on", "1\n", monitors=[black])
        self.assertFalse(apply_input.called)

    def test_opening_gives_the_keyboard_back_at_once(self):
        apply_input, sleep = self.fold_with("off", "0\n")
        self.assertFalse(sleep.called)
        apply_input.assert_called_once_with(False)


class DebounceFoldTest(CliTestCase):
    def test_a_fold_counts_only_once_it_has_held(self):
        debounce = self.cli.debounce_fold
        self.assertEqual(debounce(True, False, None, 10.0, hold=2), (False, 10.0))
        self.assertEqual(debounce(True, False, 10.0, 11.0, hold=2), (False, 10.0))
        self.assertEqual(debounce(True, False, 10.0, 12.0, hold=2), (True, None))

    def test_a_break_in_the_fold_starts_the_wait_over(self):
        debounce = self.cli.debounce_fold
        self.assertEqual(debounce(False, False, 10.0, 11.0, hold=2), (False, None))
        self.assertEqual(debounce(True, False, None, 11.5, hold=2), (False, 11.5))

    def test_opening_counts_at_once(self):
        self.assertEqual(self.cli.debounce_fold(False, True, None, 0.0), (False, None))

    def test_a_confirmed_fold_stays_confirmed(self):
        self.assertEqual(self.cli.debounce_fold(True, True, None, 0.0), (True, None))

    def test_an_unknown_fold_stays_unknown(self):
        self.assertEqual(self.cli.debounce_fold(None, None, None, 0.0), (None, None))


class DetectionTest(CliTestCase):
    kernel = [
        kernel_device("AT Translated Set 2 keyboard",
                      ID_INTEGRATION="internal", ID_INPUT_KEYBOARD="1"),
        kernel_device("Power Button", ID_INTEGRATION="internal", ID_INPUT_KEY="1"),
        kernel_device("ThinkPad Extra Buttons", switches=0xa,
                      ID_INTEGRATION="internal", ID_INPUT_KEY="1", ID_INPUT_SWITCH="1"),
        kernel_device("Lid Switch", switches=0x1, ID_INTEGRATION="internal"),
        kernel_device("Intel HID switches", switches=0x2, ID_INTEGRATION="internal"),
        kernel_device("SYNA8008:00 06CB:CE58 Touchpad",
                      ID_INTEGRATION="internal", ID_INPUT_TOUCHPAD="1"),
        kernel_device("Wacom HID 5276 Finger",
                      ID_INTEGRATION="internal", ID_INPUT_TOUCHSCREEN="1"),
        kernel_device("Wacom Intuos Pro M Pen",
                      ID_INTEGRATION="external", ID_INPUT_TABLET="1"),
        kernel_device("Logitech MX Master 3",
                      ID_INTEGRATION="external", ID_INPUT_KEYBOARD="1", ID_INPUT_MOUSE="1"),
    ]
    devices = {
        "keyboards": [{"name": "at-translated-set-2-keyboard"}, {"name": "power-button"},
                      {"name": "thinkpad-extra-buttons"}, {"name": "logitech-mx-master-3"}],
        "mice": [{"name": "syna8008:00-06cb:ce58-touchpad"},
                 {"name": "logitech-mx-master-3-1"}],
        "touch": [{"name": "wacom-hid-5276-finger"}],
        "tablets": [{"name": "wacom-intuos-pro-m-pen"}, {"address": "0x1"}],
        "switches": [{"name": "Lid Switch"}, {"name": "ThinkPad Extra Buttons"},
                     {"name": "Intel HID switches"}],
    }

    def test_internal_input_is_the_builtin_keyboard_and_pointers_only(self):
        self.assertEqual(self.cli.detect_internal_devices(self.devices, self.kernel),
                         ["at-translated-set-2-keyboard", "syna8008:00-06cb:ce58-touchpad"])

    def test_an_external_drawing_tablet_does_not_turn_with_the_panel(self):
        self.assertEqual(self.cli.detect_touch_devices(self.devices, self.kernel),
                         ["wacom-hid-5276-finger"])

    def test_every_tablet_switch_is_found_by_its_capability_not_its_name(self):
        self.assertEqual(self.cli.detect_tablet_switches(self.devices, self.kernel),
                         ["ThinkPad Extra Buttons", "Intel HID switches"])

    def test_without_udev_names_are_the_fallback(self):
        kernel = [dict(d, props={}) for d in self.kernel]
        self.assertEqual(self.cli.detect_internal_devices(self.devices, kernel),
                         ["at-translated-set-2-keyboard", "syna8008:00-06cb:ce58-touchpad"])


class PanelTest(CliTestCase):
    edp = {"name": "eDP-1", "width": 1920, "height": 1200, "refreshRate": 60.0,
           "x": 0, "y": 0, "scale": 1.25, "transform": 0, "disabled": False}
    hdmi = {"name": "HDMI-A-1", "width": 2560, "height": 1440, "refreshRate": 60.0,
            "x": 0, "y": 0, "scale": 1, "transform": 0, "disabled": False}

    def monitors(self, *monitors):
        return mock.patch.object(self.cli, "hyprctl", return_value=list(monitors))

    def test_an_external_monitor_is_never_taken_for_the_panel(self):
        with self.monitors(self.hdmi):
            self.assertIsNone(self.cli.detect_panel())

    def test_a_panel_switched_off_is_still_found(self):
        with self.monitors(self.hdmi, dict(self.edp, disabled=True)):
            self.assertEqual(self.cli.detect_panel()["name"], "eDP-1")

    def rotate_with(self, panel, hdmi=None, recovering=False, expect=0):
        with self.monitors(hdmi or self.hdmi, panel), mock.patch.object(self.cli, "log"), \
                mock.patch.object(self.cli, "omarchy_recovering", return_value=recovering), \
                mock.patch.object(self.cli, "refresh_conf",
                                  side_effect=lambda updates=None: (dict(updates or {}), False)) \
                as refresh_conf, \
                mock.patch.object(self.cli, "hypr_eval", return_value=True) as hypr_eval:
            self.assertEqual(self.cli.apply_rotation(1), expect)
        self.refresh_conf = refresh_conf
        return hypr_eval

    def test_the_panel_is_not_turned_while_an_external_display_has_no_mode(self):
        hypr_eval = self.rotate_with(self.edp, hdmi=dict(self.hdmi, width=0, height=0),
                                     expect=1)
        self.assertFalse(hypr_eval.called)

    def test_a_panel_without_a_mode_is_neither_turned_nor_recorded(self):
        hypr_eval = self.rotate_with(dict(self.edp, width=0, height=0), expect=1)
        self.assertFalse(hypr_eval.called)
        self.assertFalse(self.refresh_conf.called)

    def test_the_panel_is_not_turned_while_omarchy_recovers_a_monitor(self):
        self.assertFalse(self.rotate_with(self.edp, recovering=True, expect=1).called)

    def test_a_disabled_display_without_a_mode_does_not_block(self):
        off = dict(self.hdmi, width=0, height=0, disabled=True)
        self.assertIsNone(self.cli.rotation_blocker([self.edp, off], False))

    def test_omarchys_recovery_lock_is_seen_while_held(self):
        import fcntl
        path = os.path.join(self.home, "modeless.lock")
        with mock.patch.object(self.cli, "OMARCHY_MODELESS_LOCK", path):
            self.assertFalse(self.cli.omarchy_recovering())
            with open(path, "a") as held:
                fcntl.flock(held, fcntl.LOCK_EX)
                # flock locks are per open file, so a second open contends.
                self.assertTrue(self.cli.omarchy_recovering())
            self.assertFalse(self.cli.omarchy_recovering())

    def test_a_panel_the_compositor_has_off_is_not_turned(self):
        self.assertFalse(self.rotate_with(dict(self.edp, disabled=True)).called)

    def test_a_panel_omarchy_holds_off_is_not_turned(self):
        self.write(os.path.join(self.cli.OMARCHY_TOGGLES, "internal-monitor-clamshell.lua"),
                   'hl.monitor({ output = "eDP-1", disabled = true })\n')
        self.assertFalse(self.rotate_with(self.edp).called)

    def test_an_enabled_panel_is_turned(self):
        self.assertTrue(self.rotate_with(self.edp).called)

    def test_a_turned_panel_is_kept_for_config_reloads(self):
        self.rotate_with(self.edp)
        lua = self.read(self.cli.ROTATION_FILE)
        self.assertIn('hl.monitor({ output = "eDP-1", mode = "1920x1200@60.0", '
                      'position = "0x0", scale = 1.25, transform = 1 })', lua)

    def test_while_a_display_is_black_the_turn_is_kept_for_the_next_reload(self):
        # Omarchy reloads over and over to recover the display; each of those
        # reloads must bring the panel up turned, without a modeset of ours.
        hypr_eval = self.rotate_with(self.edp, hdmi=dict(self.hdmi, width=0, height=0),
                                     expect=1)
        self.assertFalse(hypr_eval.called)
        self.assertIn("transform = 1", self.read(self.cli.ROTATION_FILE))

    def test_while_omarchy_recovers_the_turn_is_kept_for_the_next_reload(self):
        self.assertFalse(self.rotate_with(self.edp, recovering=True, expect=1).called)
        self.assertTrue(os.path.exists(self.cli.ROTATION_FILE))

    def test_a_panel_without_a_mode_leaves_no_rotation_file(self):
        self.rotate_with(dict(self.edp, width=0, height=0), expect=1)
        self.assertFalse(os.path.exists(self.cli.ROTATION_FILE))

    def test_standing_upright_removes_the_rotation_file(self):
        self.rotate_with(self.edp)
        with self.monitors(self.hdmi, dict(self.edp, transform=1)), \
                mock.patch.object(self.cli, "log"), \
                mock.patch.object(self.cli, "omarchy_recovering", return_value=False), \
                mock.patch.object(self.cli, "refresh_conf",
                                  side_effect=lambda updates=None: (dict(updates or {}), False)), \
                mock.patch.object(self.cli, "hypr_eval", return_value=True) as hypr_eval:
            self.assertEqual(self.cli.apply_rotation(0), 0)
        self.assertTrue(hypr_eval.called)
        self.assertFalse(os.path.exists(self.cli.ROTATION_FILE))

    def test_disabling_removes_the_rotation_file_even_with_the_panel_off(self):
        self.rotate_with(self.edp)
        with self.monitors(self.hdmi, dict(self.edp, disabled=True)), \
                mock.patch.object(self.cli, "log"), \
                mock.patch.object(self.cli, "apply_input"):
            self.cli.restore()
        self.assertFalse(os.path.exists(self.cli.ROTATION_FILE))

    def run_rotation_file(self):
        """Run the rotation file with a stub `hl`, and return what it called."""
        import shutil
        lua = shutil.which("lua") or shutil.which("luajit")
        if not lua:
            self.skipTest("no Lua interpreter")
        import subprocess
        script = ('calls = {} hl = { monitor = function(r) calls[#calls + 1] = "monitor" end, '
                  'device = function(r) calls[#calls + 1] = "device" end } '
                  'dofile(%s) print(table.concat(calls, ","))'
                  % self.cli.lua_string(self.cli.ROTATION_FILE))
        return subprocess.run([lua, "-e", script], capture_output=True, text=True,
                              check=True).stdout.strip()

    def test_the_rotation_file_turns_the_panel_and_its_touchscreen(self):
        self.cli.write_rotation_file(self.cli.rotation_statements(
            "eDP-1", {"mode": "1920x1200@60", "position": "0x0", "scale": 1.25,
                      "touch": ["wacom-finger"]}, 2))
        self.assertEqual(self.run_rotation_file(), "monitor,device")

    def test_the_rotation_file_yields_to_omarchy_holding_the_panel_off(self):
        # Omarchy's clamshell toggle sorts, and so loads, before this file.
        self.cli.write_rotation_file(self.cli.rotation_statements(
            "eDP-1", {"mode": "1920x1200@60", "position": "0x0", "scale": 1}, 2))
        self.write(os.path.join(self.cli.OMARCHY_TOGGLES, "internal-monitor-clamshell.lua"),
                   'hl.monitor({ output = "eDP-1", disabled = true })\n')
        self.assertEqual(self.run_rotation_file(), "")

    def test_the_rotation_file_does_nothing_once_the_plugin_is_gone(self):
        with mock.patch.object(self.cli, "CLI", os.path.join(self.home, "gone", "cli")):
            self.cli.write_rotation_file(self.cli.rotation_statements(
                "eDP-1", {"mode": "1920x1200@60", "position": "0x0", "scale": 1}, 2))
        self.assertEqual(self.run_rotation_file(), "")


class PanelTurnsTest(CliTestCase):
    panel = {"name": "eDP-1", "description": "AU Optronics 0xD291 (eDP-1)"}

    def turns(self, text):
        return self.cli.panel_turns_in(text, self.panel)

    def test_a_saved_layout_that_turns_the_panel_by_description_is_found(self):
        text = ("-- Generated by hyprmoncfg\n\nhl.monitor({\n"
                '  output = "desc:AU Optronics 0xD291",\n  mode = "1920x1200@60.03",\n'
                "  transform = 2,\n  vrr = 0,\n})\n")
        self.assertEqual(self.turns(text), [(6, 2)])

    def test_a_rule_by_connector_name_is_found(self):
        self.assertEqual(self.turns('hl.monitor({ output = "eDP-1", transform = 1 })'), [(1, 1)])

    def test_upright_rules_and_rules_without_a_transform_are_not(self):
        text = ('hl.monitor({ output = "eDP-1", transform = 0 })\n'
                'hl.monitor({ output = "eDP-1", mode = "preferred" })\n')
        self.assertEqual(self.turns(text), [])

    def test_other_monitors_are_left_alone(self):
        text = ('hl.monitor({ output = "HDMI-A-1", transform = 1 })\n'
                'hl.monitor({ output = "desc:BNQ BenQ LCD", transform = 3 })\n')
        self.assertEqual(self.turns(text), [])

    def test_a_commented_out_rule_does_not_count(self):
        self.assertEqual(self.turns('-- hl.monitor({ output = "eDP-1", transform = 2 })'), [])

    def test_only_lua_files_in_the_hypr_config_are_searched(self):
        rule = 'hl.monitor({ output = "eDP-1", transform = 2 })\n'
        self.write(os.path.join(self.cli.HYPR_CONFIG_DIR, "monitors.lua"), "\n" + rule)
        self.write(os.path.join(self.cli.HYPR_CONFIG_DIR, "monitors.lua.bak.1"), rule)
        found = self.cli.panel_turns(self.panel)
        self.assertEqual([(os.path.basename(p), l, t) for p, l, t in found],
                         [("monitors.lua", 2, 2)])

    def test_the_warning_names_the_file_and_line(self):
        _headline, body = self.cli.panel_turns_warning(
            [("/home/u/.config/hypr/hyprmoncfg-monitors.lua", 8, 2)], "eDP-1")
        self.assertIn("hyprmoncfg-monitors.lua:8", body)
        self.assertIn("eDP-1", body)


class EventsTest(CliTestCase):
    def test_a_hotplug_waits_for_the_monitors_to_settle(self):
        for event in ("monitoradded", "monitoraddedv2", "monitorremoved", "monitorremovedv2"):
            self.assertEqual(self.cli.event_actions(event, False), {"settle", "sync"}, event)

    def test_a_reload_on_its_own_rewires_checks_and_turns_the_panel_back_at_once(self):
        self.assertEqual(self.cli.event_actions("configreloaded", False),
                         {"rewire", "check", "sync"})

    def test_a_reload_during_a_hotplug_starts_the_wait_over(self):
        self.assertIn("settle", self.cli.event_actions("configreloaded", True))

    def test_other_events_are_ignored(self):
        self.assertEqual(self.cli.event_actions("workspace", True), set())


class RotationPlanTest(CliTestCase):
    edp = {"name": "eDP-1", "width": 1920, "height": 1200, "transform": 0, "disabled": False}
    hdmi = {"name": "HDMI-A-1", "width": 2560, "height": 1440, "disabled": False}

    def plan(self, target=0, panel=None, monitors=None, recovering=False, settling=False,
             has_file=False, blocked=None):
        panel = self.edp if panel is None else panel
        monitors = [self.hdmi, panel] if monitors is None else monitors
        return self.cli.rotation_plan(target, panel, monitors, recovering, settling,
                                      has_file, blocked)

    def test_a_panel_a_reload_turned_upside_down_is_turned_back_at_once(self):
        self.assertEqual(self.plan(0, dict(self.edp, transform=2)), (True, 0, None))

    def test_nothing_turns_while_the_monitors_settle(self):
        self.assertEqual(self.plan(1, settling=True), (False, 0, None))

    def test_without_a_target_or_a_panel_nothing_happens(self):
        self.assertEqual(self.plan(None), (False, 0, None))
        self.assertEqual(self.cli.rotation_plan(1, None, [], False, False, False, None),
                         (False, 0, None))

    def test_a_panel_that_is_off_stays_as_it_is(self):
        self.assertEqual(self.plan(1, dict(self.edp, disabled=True)), (False, 0, None))

    def test_a_black_display_records_the_turn_once_and_retries_in_seconds(self):
        black = dict(self.hdmi, width=0, height=0)
        first = self.plan(1, monitors=[black, self.edp])
        self.assertEqual(first[:2], (True, self.cli.RETRY_SECONDS))
        again = self.plan(1, monitors=[black, self.edp], blocked=first[2])
        self.assertEqual(again[:2], (False, self.cli.RETRY_SECONDS))

    def test_omarchy_checking_after_a_reload_holds_the_turn_only_a_moment(self):
        # Omarchy's watcher takes its recovery lock on every reload to check.
        first = self.plan(0, dict(self.edp, transform=2), recovering=True)
        self.assertEqual(first[1], self.cli.CHECK_RETRY_SECONDS)
        # The next reload holds it back for the same reason: still only a moment.
        again = self.plan(0, dict(self.edp, transform=2), recovering=True, blocked=first[2])
        self.assertEqual(again[:2], (False, self.cli.CHECK_RETRY_SECONDS))
        self.assertLess(self.cli.CHECK_RETRY_SECONDS, 0.5)

    def test_the_turn_goes_ahead_once_the_display_is_back(self):
        self.assertEqual(self.plan(1, blocked=("HDMI-A-1 has no mode yet", 1)),
                         (True, 0, None))

    def test_a_turned_panel_without_its_rotation_file_gets_one(self):
        self.assertEqual(self.plan(1, dict(self.edp, transform=1)), (True, 0, None))

    def test_an_upright_panel_with_a_leftover_rotation_file_loses_it(self):
        self.assertEqual(self.plan(0, has_file=True), (True, 0, None))

    def test_a_panel_standing_right_is_left_alone(self):
        self.assertEqual(self.plan(1, dict(self.edp, transform=1), has_file=True),
                         (False, 0, None))


class PanelPositionTest(CliTestCase):
    # The laptop's panel, 1536x960 at scale 1.25, and a 2560x1440 monitor.
    edp = {"name": "eDP-1", "width": 1920, "height": 1200, "scale": 1.25,
           "x": 0, "y": 0, "transform": 0, "disabled": False}
    ext = {"name": "HDMI-A-1", "width": 2560, "height": 1440, "scale": 1,
           "transform": 0, "disabled": False}

    def position(self, panel, transform, ext_at, home=None):
        ext = dict(self.ext, x=ext_at[0], y=ext_at[1])
        return self.cli.panel_position(panel, transform, [panel, ext], home)

    def test_with_the_monitor_above_the_turned_panel_stays_where_it_is(self):
        self.assertEqual(self.position(dict(self.edp, x=512, y=1440), 1, (0, 0)), "512x1440")

    def test_a_monitor_below_is_not_covered_by_the_taller_turned_panel(self):
        # Upright the panel ends at y=960; turned it would reach y=1536.
        self.assertEqual(self.position(self.edp, 1, (0, 960)), "0x-576")

    def test_a_monitor_beside_is_not_covered_by_the_wider_upright_panel(self):
        portrait = dict(self.edp, transform=1)
        self.assertEqual(self.position(portrait, 0, (960, 0), home=(0, 0)), "0x0")

    def test_turning_back_upright_goes_home_after_moving_aside(self):
        moved = dict(self.edp, x=0, y=-576, transform=1)
        self.assertEqual(self.position(moved, 0, (0, 960), home=(0, 0)), "0x0")

    def test_a_turn_to_180_keeps_the_position(self):
        self.assertEqual(self.position(self.edp, 2, (0, 960)), "0x0")

    def test_displays_already_on_top_of_each_other_upright_are_left_so(self):
        self.assertEqual(self.position(self.edp, 1, (0, 0)), "0x0")

    def test_alone_the_panel_never_moves(self):
        self.assertEqual(self.cli.panel_position(self.edp, 3, [self.edp], None), "0x0")

    def test_a_turned_panel_records_its_upright_home(self):
        conf = {}
        panel = dict(self.edp, refreshRate=60.0, x=100, y=200)
        with mock.patch.object(self.cli, "hyprctl", return_value=[panel]), \
                mock.patch.object(self.cli, "log"), \
                mock.patch.object(self.cli, "refresh_conf",
                                  side_effect=lambda u=None: (conf.update(u) or conf, False)), \
                mock.patch.object(self.cli, "hypr_eval", return_value=True):
            self.cli.apply_rotation(1)
        self.assertEqual((conf["home"], conf["position"]), ("100x200", "100x200"))


class InputTest(CliTestCase):
    def test_unfolding_leaves_omarchys_disabled_touchpad_alone(self):
        self.write(self.cli.OMARCHY_DISABLED_INPUT[0], "touchpad\n")
        with mock.patch.object(self.cli, "hypr_eval", return_value=True) as hypr_eval:
            self.cli.apply_input(False, {"internal": ["keyboard", "touchpad"]})
        self.assertEqual(hypr_eval.call_args[0][0],
                         ['hl.device({ name = "keyboard", enabled = true })'])

    def test_folding_switches_everything_off(self):
        self.write(self.cli.OMARCHY_DISABLED_INPUT[0], "touchpad\n")
        with mock.patch.object(self.cli, "hypr_eval", return_value=True) as hypr_eval:
            self.cli.apply_input(True, {"internal": ["keyboard", "touchpad"]})
        self.assertEqual(len(hypr_eval.call_args[0][0]), 2)
        self.assertTrue(all("enabled = false" in s for s in hypr_eval.call_args[0][0]))


class BindsTest(CliTestCase):
    def test_every_switch_and_the_lazily_registered_intel_ones_are_bound(self):
        lua = "\n".join(self.cli.bind_statements({"tablet_switch": ["ThinkPad Extra Buttons"]}))
        for name in ("ThinkPad Extra Buttons", "Intel HID switches", "Intel Virtual Switches"):
            for state in ("on", "off"):
                self.assertIn('"switch:%s:%s"' % (state, name), lua)
        self.assertEqual(lua.count("hl.bind("), 6)
        self.assertIn("{ locked = true }", lua)

    def test_a_switch_named_twice_is_bound_once(self):
        lua = "\n".join(self.cli.bind_statements({"tablet_switch": ["Intel HID switches"]}))
        self.assertEqual(lua.count('"switch:on:Intel HID switches"'), 1)

    def test_the_binds_of_an_earlier_daemon_come_down_first(self):
        statements = self.cli.bind_statements({"tablet_switch": []})
        unbind = next(i for i, s in enumerate(statements) if ":unbind()" in s)
        first_bind = next(i for i, s in enumerate(statements) if "hl.bind(" in s)
        self.assertLess(unbind, first_bind)

    def test_disabling_puts_things_back_and_reloads_last(self):
        calls = []
        with mock.patch.object(self.cli, "apply_rotation", lambda t: calls.append(("rotate", t))), \
                mock.patch.object(self.cli, "apply_input", lambda f: calls.append(("input", f))), \
                mock.patch.object(self.cli, "hyprctl",
                                  lambda *a, parse_json=True: calls.append(a)):
            self.cli.set_lock(True)
            self.cli.restore()
        # Reading the monitors back changes nothing; the reload is the last change.
        changes = [c for c in calls if c != ("monitors", "all")]
        self.assertEqual(changes, [("rotate", 0), ("input", False), ("reload",)])
        self.assertFalse(self.cli.locked())

    def test_disabling_says_which_rule_of_the_users_keeps_the_panel_turned(self):
        self.write(os.path.join(self.cli.HYPR_CONFIG_DIR, "monitors.lua"),
                   'hl.monitor({ output = "eDP-1", transform = 2 })\n')
        panel = {"name": "eDP-1", "description": "AU Optronics 0xD291", "disabled": True}
        with mock.patch.object(self.cli, "apply_rotation"), \
                mock.patch.object(self.cli, "apply_input"), \
                mock.patch.object(self.cli, "hyprctl"), \
                mock.patch.object(self.cli, "detect_panel", return_value=panel), \
                mock.patch.object(self.cli, "log"), \
                mock.patch.object(self.cli, "notify") as notify:
            self.cli.restore()
        self.assertIn("monitors.lua:1", notify.call_args[0][1])

    def test_the_cli_path_is_quoted_for_the_shell_and_for_lua(self):
        with mock.patch.object(self.cli, "CLI", "/home/o'neil/bin/tablet mode"):
            lua = "\n".join(self.cli.bind_statements({"tablet_switch": []}))
        self.assertIn('hl.dsp.exec_cmd("\'/home/o\'\\\\\'\'neil/bin/tablet mode\' fold on")', lua)

    def test_a_quote_in_a_switch_name_stays_inside_the_string(self):
        lua = "\n".join(self.cli.bind_statements({"tablet_switch": ['Odd "Switch"']}))
        self.assertIn('"switch:on:Odd \\"Switch\\""', lua)


class KeyboardTest(CliTestCase):
    def enable(self, *ids):
        entries = ", ".join('{"id": "%s"}' % i for i in ids)
        self.write(self.cli.SHELL_JSON, '{"bar": {"layout": {"right": [%s]}}}' % entries)

    def test_no_keyboard_plugin_means_none(self):
        self.enable("andreiyurik.tablet-mode")
        self.assertIsNone(self.cli.find_keyboard())
        self.assertFalse(self.cli.run_keyboard("show"))

    def test_the_first_known_keyboard_enabled_is_used(self):
        self.enable("io.github.frostmute.tablet-keyboard", "io.github.abdxdev.onscreen-keyboard")
        self.assertEqual(self.cli.find_keyboard()[0], "io.github.abdxdev.onscreen-keyboard")

    def test_the_tested_keyboard_wins_over_an_untested_one(self):
        self.enable("io.github.mtolhuys.onscreen-keyboard", "io.github.abdxdev.onscreen-keyboard")
        self.assertEqual(self.cli.find_keyboard()[0], "io.github.abdxdev.onscreen-keyboard")

    def test_the_readme_lists_the_keyboards_in_the_order_they_are_used(self):
        with open(os.path.join(ROOT, "README.md")) as handle:
            readme = handle.read()
        positions = [readme.index("`%s`" % k[0]) for k in self.cli.KEYBOARDS]
        self.assertEqual(positions, sorted(positions))

    def test_a_panel_keyboard_is_summoned_and_hidden_through_the_shell(self):
        keyboard = next(k for k in self.cli.KEYBOARDS if k[0].endswith("abdxdev.onscreen-keyboard"))
        self.assertEqual(self.cli.keyboard_command(keyboard, "show"),
                         ["omarchy-shell", "shell", "summon", keyboard[0], "{}"])
        self.assertEqual(self.cli.keyboard_command(keyboard, "hide"),
                         ["omarchy-shell", "shell", "hide", keyboard[0]])

    def test_a_keyboard_with_its_own_ipc_target_is_asked_directly(self):
        keyboard = next(k for k in self.cli.KEYBOARDS if k[0].endswith("mtolhuys.onscreen-keyboard"))
        self.assertEqual(self.cli.keyboard_command(keyboard, "toggle"),
                         ["omarchy-shell", "onscreen-keyboard", "toggle"])

    def run_with_monitors(self, monitors, **kwargs):
        self.enable("io.github.abdxdev.onscreen-keyboard")
        calls = []

        def hyprctl(*args, parse_json=True):
            calls.append(args)
            return monitors if args[0] == "monitors" else ""

        with mock.patch.object(self.cli, "hyprctl", side_effect=hyprctl), \
                mock.patch.object(self.cli.subprocess, "Popen") as popen:
            self.assertTrue(self.cli.run_keyboard("show", **kwargs))
        self.assertEqual(popen.call_args[0][0][:3], ["omarchy-shell", "shell", "summon"])
        return [c for c in calls if c[0] == "dispatch"]

    def test_a_fold_moves_the_focus_to_the_panel_before_the_keyboard_opens(self):
        monitors = [{"name": "HDMI-A-1", "focused": True},
                    {"name": "eDP-1", "focused": False, "disabled": False}]
        self.assertEqual(self.run_with_monitors(monitors, on_panel=True),
                         [("dispatch", 'hl.dsp.focus({ monitor = "eDP-1" })')])

    def test_a_focused_panel_is_left_as_it_is(self):
        monitors = [{"name": "eDP-1", "focused": True, "disabled": False}]
        self.assertEqual(self.run_with_monitors(monitors, on_panel=True), [])

    def test_opening_by_hand_does_not_move_the_focus(self):
        monitors = [{"name": "HDMI-A-1", "focused": True}, {"name": "eDP-1", "focused": False}]
        self.assertEqual(self.run_with_monitors(monitors), [])

    def run_command(self, action, is_folded):
        with mock.patch.object(self.cli, "folded", return_value=is_folded), \
                mock.patch.object(self.cli, "run_keyboard", return_value=True) as run, \
                mock.patch.object(self.cli.sys, "argv", ["omarchy-tablet-mode", "keyboard", action]):
            self.assertEqual(self.cli.main(), 0)
        return run.call_args.kwargs["on_panel"]

    def test_the_keyboard_button_opens_on_the_panel_while_folded(self):
        self.assertTrue(self.run_command("toggle", True))
        self.assertTrue(self.run_command("show", True))

    def test_the_keyboard_button_opens_where_the_focus_is_as_a_laptop(self):
        self.assertFalse(self.run_command("toggle", False))
        self.assertFalse(self.run_command("toggle", None))

    def test_hiding_the_keyboard_moves_no_focus(self):
        self.assertFalse(self.run_command("hide", True))

    def test_opening_the_machine_puts_the_keyboard_away_and_lets_go_of_the_lock(self):
        self.cli.set_lock(True)
        with mock.patch.object(self.cli, "run_keyboard") as run, \
                mock.patch.object(self.cli, "log"):
            self.cli.on_opened()
        run.assert_called_once_with("hide")
        self.assertFalse(self.cli.locked())

    def test_status_names_the_keyboard(self):
        self.enable("io.github.frostmute.tablet-keyboard")
        with mock.patch.object(self.cli, "hyprctl", return_value=[]):
            self.assertEqual(self.cli.status({})["keyboard"], "Omaqwerty")


class LockTest(CliTestCase):
    def test_a_lock_holds_in_its_own_session(self):
        self.cli.set_lock(True)
        self.assertTrue(self.cli.locked())
        self.cli.set_lock(False)
        self.assertFalse(self.cli.locked())

    def test_a_lock_from_an_earlier_session_does_not(self):
        self.write(self.cli.LOCK_FILE, "sig-before\n")
        self.assertFalse(self.cli.locked())

    def test_a_lock_file_from_before_1_6_does_not(self):
        self.write(self.cli.LOCK_FILE, "")
        self.assertFalse(self.cli.locked())

    def test_only_opening_a_folded_machine_counts(self):
        released = self.cli.opened
        self.assertTrue(released(True, False))
        self.assertFalse(released(False, True))
        self.assertFalse(released("unknown", False))  # the daemon's first reading
        self.assertFalse(released(None, False))


class CleanupTest(CliTestCase):
    def test_cleanup_command_runs_the_cleanup_handler(self):
        with mock.patch.object(self.cli.sys, "argv",
                               ["omarchy-tablet-mode", "cleanup"]), \
                mock.patch.object(self.cli, "cmd_cleanup", return_value=0) as cleanup:
            self.assertEqual(self.cli.main(), 0)
        cleanup.assert_called_once_with()

    def test_cleanup_does_nothing_while_the_plugin_is_enabled(self):
        with mock.patch.object(self.cli, "plugin_enabled", return_value=True), \
                mock.patch.object(self.cli, "restore") as restore:
            self.assertEqual(self.cli.cmd_cleanup(), 0)
        restore.assert_not_called()

    def test_cleanup_waits_for_the_daemon_lock_before_restoring(self):
        import fcntl

        os.makedirs(self.cli.STATE_DIR, exist_ok=True)
        holder = open(self.cli.DAEMON_LOCK, "a+")
        self.addCleanup(holder.close)
        fcntl.flock(holder, fcntl.LOCK_EX)

        def release_daemon(_seconds):
            fcntl.flock(holder, fcntl.LOCK_UN)

        with mock.patch.object(self.cli, "plugin_enabled", return_value=False), \
                mock.patch.object(self.cli.time, "monotonic", side_effect=[0, 0.1]), \
                mock.patch.object(self.cli.time, "sleep", side_effect=release_daemon), \
                mock.patch.object(self.cli, "restore") as restore:
            self.assertEqual(self.cli.cmd_cleanup(timeout=1), 0)
        restore.assert_called_once_with()

    def test_cleanup_does_not_restore_after_the_plugin_is_reenabled(self):
        import fcntl

        os.makedirs(self.cli.STATE_DIR, exist_ok=True)
        holder = open(self.cli.DAEMON_LOCK, "a+")
        self.addCleanup(holder.close)
        fcntl.flock(holder, fcntl.LOCK_EX)

        with mock.patch.object(self.cli, "plugin_enabled", side_effect=[False, True]), \
                mock.patch.object(self.cli.time, "monotonic", return_value=0), \
                mock.patch.object(self.cli, "restore") as restore:
            self.assertEqual(self.cli.cmd_cleanup(timeout=1), 0)
        restore.assert_not_called()

    def test_cleanup_times_out_without_restoring_while_the_daemon_is_alive(self):
        import fcntl

        os.makedirs(self.cli.STATE_DIR, exist_ok=True)
        holder = open(self.cli.DAEMON_LOCK, "a+")
        self.addCleanup(holder.close)
        fcntl.flock(holder, fcntl.LOCK_EX)

        with mock.patch.object(self.cli, "plugin_enabled", return_value=False), \
                mock.patch.object(self.cli.time, "monotonic", side_effect=[0, 1]), \
                mock.patch.object(self.cli, "log"), \
                mock.patch.object(self.cli, "restore") as restore:
            self.assertEqual(self.cli.cmd_cleanup(timeout=0.5), 1)
        restore.assert_not_called()


class SensorProxyTest(CliTestCase):
    def test_status_says_whether_iio_sensor_proxy_is_installed(self):
        policy = os.path.join(self.home, "net.hadess.SensorProxy.conf")
        with mock.patch.object(self.cli, "SENSOR_PROXY_POLICY", policy), \
                mock.patch.object(self.cli, "hyprctl", return_value=[]):
            self.assertIs(self.cli.status({})["sensorInstalled"], False)
            self.write(policy, "<busconfig/>\n")
            self.assertIs(self.cli.status({})["sensorInstalled"], True)


class DaemonLockTest(CliTestCase):
    def test_the_daemon_takes_the_lock_and_records_its_pid(self):
        handle = self.cli.take_daemon_lock()
        self.addCleanup(handle.close)
        self.assertEqual(self.read(self.cli.DAEMON_LOCK).strip(), str(os.getpid()))

    def test_a_stale_pid_left_in_the_file_does_not_block(self):
        self.write(self.cli.DAEMON_LOCK, "999999999\n")
        handle = self.cli.take_daemon_lock()
        self.addCleanup(handle.close)
        self.assertEqual(self.read(self.cli.DAEMON_LOCK).strip(), str(os.getpid()))

    def test_only_a_daemon_of_this_plugin_is_ever_stopped(self):
        import fcntl
        os.makedirs(self.cli.STATE_DIR, exist_ok=True)
        held = open(self.cli.DAEMON_LOCK, "a+")
        self.addCleanup(held.close)
        fcntl.flock(held, fcntl.LOCK_EX)
        held.write("1\n")  # init: not ours, never to be signalled
        held.flush()
        with mock.patch.object(self.cli.os, "kill") as kill, \
                mock.patch.object(self.cli, "log"):
            handle = self.cli.take_daemon_lock(timeout=0.3)
        self.addCleanup(handle.close)
        self.assertFalse(kill.called)

    def test_a_daemon_is_recognised_by_its_command_line(self):
        self.assertFalse(self.cli.is_daemon(os.getpid()))
        self.assertFalse(self.cli.is_daemon(999999999))


if __name__ == "__main__":
    unittest.main()
