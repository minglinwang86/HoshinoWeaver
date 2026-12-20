"""GUI completion must accept video-only results and allow another run."""
import asyncio
import os
import platform
import runpy
import shlex
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import cv2
import numpy as np
import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')
from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from hoshicore.engine.executor import DAGExecutionError
from hoshicore.engine.preflight import CheckResult, PreflightFix, PreflightIssue
from ui import UIUtils
from ui.output_panel import _SequenceOutputRegion
from hoshicore.engine.output_presets import VIDEO_FORMAT_PRESETS, with_format_extension
from ui.panel_builder import PanelSchema
from ui.widgets import create_config_row

ROOT = Path(__file__).resolve().parents[1]
LIGHT = '亮场'


def test_video_only_completion_can_run_twice(monkeypatch):
    video = {'path': 'result.mp4'}
    run = AsyncMock(return_value={'video': video})
    monkeypatch.setattr(UIUtils, 'run_from_yaml', run)
    monkeypatch.setattr(UIUtils, 'QtSignalTracker', lambda: SimpleNamespace(
        progress_updated=Mock(), finished=Mock()))
    monkeypatch.setattr(UIUtils, 'QMessageBox', Mock(
        side_effect=AssertionError('successful video export must not show an error')))
    window = SimpleNamespace(
        _preview_useable=True, _current_meta_yaml_path='workflow.yaml',
        _input_files={'亮场': ['input.tif']}, _status_n={},
        img_view_label=Mock(), view_next_img=Mock(), view_pre_img=Mock(),
        config_panel=SimpleNamespace(collect_configs=lambda: {},
                                     collect_route_choices=lambda: {}),
        output_panel=SimpleNamespace(
            collect_outputs=lambda: {'enable_sequence_export': False,
                                     'enable_video_export': True,
                                     'video_output_filename': video['path']},
            set_video_result=Mock()))
    handler = SimpleNamespace(
        window=window, set_widget_handleable=Mock(),
        _set_start_btn_stop_mode=Mock(), update_status_display=Mock(),
        update_progress_bar=Mock())
    handler.view_file = lambda *args, **kwargs: UIUtils.SlotHandler.view_file(
        handler, *args, **kwargs)

    async def twice():
        for _ in range(2):
            await UIUtils.SlotHandler.start_task(handler)
            assert window._status == 'successed'
            assert window._status_n['status'] == '任务完成'
            assert window._last_output_path == video['path']
            assert window.output_panel.set_video_result.call_args.args == (video,)
            assert handler.set_widget_handleable.call_args.kwargs == {'handleable': True}

    asyncio.run(twice())
    assert run.await_count == 2
    window.img_view_label.initImg.assert_not_called()
    assert window._preview_img == ['', None]


# Main window: file list, preview and task flow


@pytest.fixture(scope="module")
def desktop():
    app = QApplication.instance() or QApplication([])
    yield runpy.run_path(str(ROOT / "HoshinoWeaver desktop.py"), run_name="hnw_desktop")
    app.processEvents()


@pytest.fixture
def window(desktop, monkeypatch, tmp_path):
    for key in ("HOME", "USERPROFILE", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(key, str(tmp_path / "home"))
    instance = desktop["HNW_window"]()
    instance.update_config("guide_always_display", False)
    yield instance
    instance._status = "notStart"
    instance.close()


@pytest.fixture
def slot_errors(monkeypatch):
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda kind, value, tb: errors.append(value))
    return errors


@pytest.fixture
def images(tmp_path):
    folder = tmp_path / "images"
    folder.mkdir()
    paths = []
    for index in range(3):
        path = folder / f"IMG_{index}.png"
        assert cv2.imwrite(str(path), np.full((20, 30, 3), index + 1, np.uint8))
        paths.append(path.as_posix())
    return paths


def answer(monkeypatch, label, shown=None):
    """Make modal message boxes return as if the labelled button was clicked."""
    def run(box):
        if shown is not None:
            shown.append(box.text())
        button = next((b for b in box.buttons() if b.text() == label), None)
        monkeypatch.setattr(QMessageBox, "clickedButton", lambda self: button)
        return 0
    monkeypatch.setattr(QMessageBox, "exec", run)


def add(window, paths):
    for path in paths:
        window.slot_handler.add_file_to_tree(path, LIGHT)
    window.slot_handler.detect_status()


def set_output(window, path):
    window.output_panel._regions[0]._path_edit.setText(str(path))
    window.slot_handler.detect_status()


# ── Preview and file list ────────────────────────────────────────────────────


def test_preview_arrows_without_a_preview_do_nothing(window, images, slot_errors):
    add(window, images)
    window.view_next_img.click()
    window.view_pre_img.click()
    assert slot_errors == [] and window._preview_img == ["", None]


def test_context_menu_preview_supports_navigation(window, images, slot_errors):
    add(window, images)
    item = window.star_trail_file_tree_l.child(1)
    window.slot_handler.trigger_file_tree_item_menu("预览", item)
    window.view_next_img.click()
    assert window._preview_img == [LIGHT, images[2]]
    window.view_next_img.click()  # already at the end
    assert window._preview_img == [LIGHT, images[2]]
    window.view_pre_img.click()
    assert window._preview_img == [LIGHT, images[1]]
    assert slot_errors == []


def test_removing_the_last_unpreviewed_file(window, images, slot_errors):
    add(window, images[:1])
    window.star_trail_file_tree_l.child(0)._remove_btn.click()
    assert slot_errors == [] and window._input_files[LIGHT] == []
    assert window._status_n["tips"] == "请添加图像文件"


def test_removing_the_previewed_file_moves_to_its_neighbour(window, images):
    add(window, images)
    window.slot_handler.view_file(images[1], LIGHT)
    window.slot_handler.remove_file_from_tree(window.star_trail_file_tree_l.child(1))
    assert window._preview_img == [LIGHT, images[2]]
    window.slot_handler.remove_file_from_tree(window.star_trail_file_tree_l.child(1))
    assert window._preview_img == [LIGHT, images[0]]


def test_corrupt_image_preview_is_reported(window, tmp_path, slot_errors):
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not an image")
    add(window, [broken.as_posix()])
    window.star_trail_file_tree_l.child(0)._view_btn.click()
    assert slot_errors == [] and "broken.png" in window.star_trial_tips.text()


@pytest.mark.parametrize("label, expected", [
    ("仅添加该文件夹", ["IMG_1.png", "IMG_2.png", "IMG_10.png"]),
    ("包含子文件夹", ["IMG_1.png", "IMG_2.png", "IMG_10.png", "old.png"]),
    ("取消", []),
])
def test_folder_images_are_sorted_and_filtered(window, tmp_path, monkeypatch, label, expected):
    folder = tmp_path / "card"
    (folder / "output").mkdir(parents=True)
    for name in ("IMG_10.png", "IMG_2.png", "IMG_1.png", "._IMG_1.png", "notes.txt",
                 "output/old.png"):
        (folder / name).write_bytes(b"x")
    answer(monkeypatch, label)
    window.slot_handler.add_file_to_tree_from_floder(str(folder), LIGHT)
    assert [Path(p).name for p in window._input_files[LIGHT]] == expected


def test_folder_with_only_nested_images_needs_no_question(window, tmp_path, monkeypatch):
    nested = tmp_path / "DCIM/100CANON"
    nested.mkdir(parents=True)
    (nested / "a.fts").write_bytes(b"x")
    monkeypatch.setattr(QMessageBox, "exec", lambda box: pytest.fail("unexpected question"))
    window.slot_handler.add_file_to_tree_from_floder(str(tmp_path / "DCIM"), LIGHT)
    assert [Path(p).name for p in window._input_files[LIGHT]] == ["a.fts"]


def test_tree_click_toggles_once_on_arrow_and_title(window, images):
    window.show()
    add(window, images)
    tree, item = window.star_trail_file_tree, window.star_trail_file_tree_l
    item.setExpanded(False)
    QApplication.processEvents()
    rect = tree.visualItemRect(item)
    for x in (max(1, rect.left() - 5), rect.center().x()):
        before = item.isExpanded()
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(x, rect.center().y()))
        assert item.isExpanded() is not before
        item.setExpanded(False)


def test_zoom_is_proportional_and_does_not_allocate_the_enlarged_image(window, images):
    view = window.img_view_label
    view.resize(300, 200)
    view.initImg(images[0])
    start = view.scale_factor

    def wheel(dx, dy):
        view.wheelEvent(QWheelEvent(
            QPointF(5, 5), QPointF(5, 5), QPoint(dx, dy), QPoint(dx, dy),
            Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False))

    view.min_scale = start / 4
    wheel(40, 0)
    assert view.scale_factor == start
    for _ in range(30):
        wheel(0, 4)  # one mouse notch in total
    assert view.scale_factor == pytest.approx(min(start * 1.15, view.max_scale))
    view.scale_factor = 10.0
    grabbed = view.grab().toImage()
    assert view._scaled_pixmap is None
    assert grabbed.pixelColor(150, 100).getRgb()[:3] == (1, 1, 1)


# ── Task flow ────────────────────────────────────────────────────────────────


def test_unreadable_inputs_are_listed_before_starting(window, images, tmp_path, monkeypatch):
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"\x89PNG\r\n\x1a\n")
    add(window, [*images, broken.as_posix(), (tmp_path / "gone.png").as_posix()])
    set_output(window, tmp_path / "out.tif")
    shown = []
    answer(monkeypatch, None, shown)
    window.slot_handler.star_trail_start_process()
    assert window._task is None
    assert "broken.png" in shown[0] and "gone.png" in shown[0]
    assert "IMG_0.png" not in shown[0]


@pytest.mark.parametrize("name, reason", [
    ("DSC_0001.NEF", "不支持该相机型号"), ("project.json", "不是支持的图像格式")])
def test_unreadable_reason_is_specific(window, images, tmp_path, monkeypatch, name, reason):
    path = tmp_path / name
    path.write_bytes(b"II*\x00" + bytes(4096))
    add(window, [*images, path.as_posix()])
    set_output(window, tmp_path / "out.tif")
    shown = []
    answer(monkeypatch, None, shown)
    window.slot_handler.star_trail_start_process()
    assert reason in shown[0] and ("DNG" in shown[0]) is name.endswith("NEF")
    window.slot_handler.view_file(path.as_posix(), LIGHT)
    assert reason in window.star_trial_tips.text()


def test_photoshop_backend_may_start_with_raw_unknown_to_libraw(window, tmp_path, monkeypatch):
    copies = [tmp_path / f"DSC_000{i}.NEF" for i in range(1, 4)]
    for path in copies:
        path.write_bytes(b"II*\x00" + bytes(4096))
    add(window, [path.as_posix() for path in copies])
    set_output(window, tmp_path / "out.tif")
    configs = window.config_panel.collect_configs()
    assert configs["raw_backend"] == "native"
    monkeypatch.setattr(window.config_panel, "collect_configs",
                        lambda: {**configs, "raw_backend": "photoshop"})
    tasks = []
    monkeypatch.setattr(UIUtils.asyncio, "create_task", lambda coro: tasks.append(coro.close()))
    window.slot_handler.star_trail_start_process()
    assert len(tasks) == 1


@pytest.mark.parametrize("label, started", [("取消", False), ("覆盖", True)])
def test_existing_output_needs_confirmation(window, images, tmp_path, monkeypatch, label, started):
    output = tmp_path / "out.tif"
    output.write_bytes(b"previous result")
    add(window, images)
    set_output(window, output)
    shown, tasks = [], []
    answer(monkeypatch, label, shown)
    monkeypatch.setattr(UIUtils.asyncio, "create_task", lambda coro: tasks.append(coro.close()))
    window.slot_handler.star_trail_start_process()
    assert len(shown) == 1 and "out.tif" in shown[0]
    assert bool(tasks) is started


def node_failure():
    return DAGExecutionError([("image_saver", OSError("disk full"))])


@pytest.mark.parametrize("error, status, tip", [
    (lambda: asyncio.CancelledError(), "任务取消", "已停止叠加"),
    (lambda: RuntimeError("bad input"), "任务失败", "处理失败"),
    (node_failure, "任务失败", "处理失败"),
])
def test_unsuccessful_task_never_reports_completion(
        window, images, tmp_path, monkeypatch, error, status, tip):
    async def run(*args, tracker, **kwargs):
        tracker.create_bar("node", 10)
        tracker.update("node", 4)
        assert window.star_trail_process_bar.value() == 40
        tracker.close_all()  # the engine closes the tracker on every outcome
        raise error()

    answer(monkeypatch, None)
    monkeypatch.setattr(UIUtils, "run_from_yaml", run)
    add(window, images)
    set_output(window, tmp_path / "out.tif")
    asyncio.run(window.slot_handler.start_task())
    assert window.status_text.text() == status
    assert tip in window.star_trial_tips.text() and "完成" not in window.star_trial_tips.text()
    assert window.star_trail_process_bar.value() == 0
    assert ("200,0,0" in window.status_text.styleSheet()) is (status == "任务失败")


def test_successful_task_reports_completion(window, images, tmp_path, monkeypatch):
    async def run(*args, **kwargs):
        return {}

    monkeypatch.setattr(UIUtils, "run_from_yaml", run)
    add(window, images)
    set_output(window, tmp_path / "out.tif")  # never written: preview must not fail the task
    asyncio.run(window.slot_handler.start_task())
    assert window.status_text.text() == "任务完成"
    assert "已完成" in window.star_trial_tips.text() and "out.tif" in window.star_trial_tips.text()
    assert window.star_trail_process_bar.value() == 100


@pytest.mark.parametrize("source", [".fits", ".fts", ".bmp", ".png", ".tif", ".jpg"])
@pytest.mark.parametrize("target", [".tif", ".png", ".jpg"])
def test_every_input_format_runs_through_the_real_pipeline(
        window, tmp_path, monkeypatch, source, target):
    dtype = np.uint8 if source in (".bmp", ".jpg") else np.uint16
    paths = []
    for index, value in enumerate((20, 120, 60)):
        path = tmp_path / f"in_{index}{source}"
        image = np.full((32, 48, 3), value * (1 if dtype is np.uint8 else 257), dtype)
        if source in (".fits", ".fts"):
            from astropy.io import fits
            fits.writeto(path, image.transpose(2, 0, 1))
        else:
            assert cv2.imwrite(str(path), image)
        paths.append(path.as_posix())
    shown = []
    answer(monkeypatch, None, shown)
    add(window, paths)
    region = window.output_panel._regions[0]
    region._format_combo.setCurrentText({".tif": "TIFF", ".png": "PNG", ".jpg": "JPG"}[target])
    output = tmp_path / f"result{target}"
    set_output(window, output)

    async def scenario():
        window.slot_handler.star_trail_start_process()
        await window._task

    asyncio.run(scenario())
    assert (window.status_text.text(), shown) == ("任务完成", [])
    result = cv2.imread(str(output), cv2.IMREAD_UNCHANGED)
    scale = 257 if result.dtype == np.uint16 else 1
    np.testing.assert_allclose(result / scale, 120, atol=1.5)


def split_command(command):
    """Split a command line the way the platform's shell and C runtime do."""
    if os.name != "nt":
        return shlex.split(command)
    import ctypes
    from ctypes import wintypes
    parse = ctypes.windll.shell32.CommandLineToArgvW
    parse.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    parse.restype = ctypes.POINTER(wintypes.LPWSTR)
    count = ctypes.c_int()
    return parse(command, ctypes.byref(count))[:count.value]


@pytest.mark.parametrize("mode, workflow", [
    ("星轨叠加", "startrail"), ("堆栈降噪", "stack"), ("对齐叠加", "aligned_stack"),
    ("延时降噪", "norma_bundle_window"), ("星轨延时", "timelapse_startrail")])
def test_logged_command_line_reproduces_the_gui_run(window, images, monkeypatch, mode, workflow):
    import launcher
    from loguru import logger

    window.slot_handler.change_mode(mode)
    assert Path(window._current_meta_yaml_path).name == f"{workflow}.meta.yaml"
    configs = {**window.config_panel.collect_configs(), "loader_configs": {"a b": [1, None]}}
    monkeypatch.setattr(window.config_panel, "collect_configs", lambda: dict(configs))
    add(window, images)
    runs, messages = [], []

    async def capture(yaml_path, inputs, run_configs, *args, route_choices, **kwargs):
        inputs = {key: [Path(name) for name in names] for key, names in inputs.items()}
        runs.append((Path(yaml_path), inputs, run_configs, route_choices))
        return {}

    handler = logger.add(lambda message: messages.append(message.record["message"]))
    try:
        monkeypatch.setattr(UIUtils, "run_from_yaml", capture)
        asyncio.run(window.slot_handler.start_task())
    finally:
        logger.remove(handler)
    command = next(m for m in messages if m.startswith("Equivalent command line"))
    command = command.split("\n", 1)[1].replace("\\\n", "").strip()

    monkeypatch.setattr(launcher, "run_from_yaml", capture)
    monkeypatch.setattr(launcher, "init_logger", lambda logger, *args, **kwargs: logger)
    monkeypatch.setattr(sys, "argv", split_command(command)[1:])
    launcher.main()
    assert runs[1] == runs[0]


def test_command_line_input_never_claims_more_than_the_selection(images, tmp_path):
    def value(paths):
        return UIUtils._cli_input_value(paths)

    folder = str(Path(images[0]).parent)
    assert Path(value(images)) == Path(folder)
    (Path(folder) / "notes.txt").write_text("ignored by the directory rule")
    assert Path(value(images)) == Path(folder)
    assert value(images[:1]) == images[0]
    for selection in (images[:2], images[::-1], [*images, str(tmp_path / "other.png")]):
        assert value(selection).startswith("@<") and f"共 {len(selection)} 张" in value(selection)


def test_command_line_quoting_follows_the_platform():
    def line(configs, windows, fnames="D:/in"):
        return UIUtils._equivalent_command_line(
            "a b.yaml", {"fnames": fnames}, configs, {"stacker": "mean"}, windows=windows)

    configs = {"mask": None, "flag": True, "out": "D:/R&D/o.tif", "opts": {"k": [1, 2]}}
    assert line(configs, True) == (
        'python launcher.py "a b.yaml" --route stacker=mean --input fnames=D:/in '
        '--config mask=null --config flag=true --config "out=D:/R&D/o.tif" '
        '--config "opts={\\"k\\": [1, 2]}"')
    assert line(configs, False) == (
        "python launcher.py 'a b.yaml' --route stacker=mean --input fnames=D:/in "
        "--config mask=null --config flag=true --config 'out=D:/R&D/o.tif' "
        "--config 'opts={\"k\": [1, 2]}'")
    assert '--input "fnames=@<' in line({}, True, ["x/1.png", "x/2.png"])


def test_closing_during_a_task_confirms_then_cancels(window, images, tmp_path, monkeypatch):
    async def run(*args, cancel_event, **kwargs):
        await cancel_event.wait()
        await asyncio.sleep(0)

    monkeypatch.setattr(UIUtils, "run_from_yaml", run)
    add(window, images)
    set_output(window, tmp_path / "out.tif")
    window.show()

    async def scenario():
        window._task = asyncio.create_task(window.slot_handler.start_task())
        await asyncio.sleep(0.01)
        answer(monkeypatch, "继续处理")
        assert not window.close() and not window._cancel_event.is_set()
        answer(monkeypatch, "停止并退出")
        assert not window.close() and window._cancel_event.is_set()
        await window._task

    asyncio.run(scenario())
    assert window.isVisible() and window._status == "cancelled"
    QTest.qWait(20)
    assert not window.isVisible()


@pytest.mark.parametrize("fix", [None, PreflightFix("buffer_mode", "memory", "disk", "内存不足")])
def test_escape_aborts_preflight(window, fix):
    result = CheckResult("资源检查", [PreflightIssue("warning", "x", "内存不足", fix)])

    def press():
        box = next(w for w in QApplication.topLevelWidgets()
                   if isinstance(w, QMessageBox) and w.isVisible())
        QTest.keyClick(box, Qt.Key_Escape)

    QTimer.singleShot(50, press)
    assert UIUtils._gui_preflight_callback(result) == "abort"


# ── Output names, defaults, startup ──────────────────────────────────────────


def test_sequence_template_follows_the_selected_format(window, tmp_path):
    window.slot_handler.change_mode("星轨延时")
    region = next(r for r in window.output_panel._regions if isinstance(r, _SequenceOutputRegion))
    region._format_combo.setCurrentText("TIFF")
    region._template_edit.setText("trip.2026_{index:05d}.tiff")
    assert region.collect()["output_template"] == "trip.2026_{index:05d}.tiff"
    region._format_combo.setCurrentText("JPG")
    assert region._template_edit.text() == "trip.2026_{index:05d}.jpg"
    assert region.collect()["output_template"] == "trip.2026_{index:05d}.jpg"

    region._dir_edit.setText(str(tmp_path))
    for name in ("trip.2026_00001.jpg", "trip.2026_00001.tif", "other.jpg"):
        (tmp_path / name).write_bytes(b"x")
    assert [Path(p).name for p in region.existing_outputs()] == ["trip.2026_00001.jpg"]
    region._template_edit.setText("frame")
    (tmp_path / "frame_0001.jpg").write_bytes(b"x")
    assert [Path(p).name for p in region.existing_outputs()] == ["frame_0001.jpg"]


def test_format_extension_preserves_dots_in_names():
    assert with_format_extension("trip.2026", "MP4", VIDEO_FORMAT_PRESETS) == "trip.2026.mp4"
    assert with_format_extension("trip.2026.mp4", "AVI", VIDEO_FORMAT_PRESETS) == "trip.2026.avi"
    assert with_format_extension("a.JPEG", "JPG") == "a.JPEG"


@pytest.mark.parametrize("workflow", [
    "startrail", "stack", "aligned_stack", "norma_bundle_window", "timelapse_startrail"])
def test_numeric_widgets_show_the_yaml_default(desktop, workflow):
    meta = ROOT / f"hoshicore/dag/{workflow}.meta.yaml"
    schema = PanelSchema.from_yaml(meta, meta.with_name(f"{workflow}.ui.yaml"))
    specs = [*schema.configs, *(spec for options in schema.route_configs.values()
                                for group in options.values() for spec in group)]
    checked = 0
    for spec in specs:
        if (spec.hidden or spec.transform or spec.default is None
                or spec.widget not in ("slider", "input") or spec.type not in ("int", "float")):
            continue
        row, getter, setter = create_config_row(spec)
        assert getter() == pytest.approx(spec.default, abs=1e-9), spec.key
        setter(spec.max if spec.max is not None else spec.default)
        setter(spec.default)
        assert getter() == pytest.approx(spec.default, abs=1e-9), spec.key
        checked += 1
    assert checked or workflow == "timelapse_startrail"


def test_window_starts_on_linux(desktop, monkeypatch, tmp_path):
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    window = desktop["HNW_window"]()
    assert (tmp_path / "xdg/HoshiNoWeaver/config").is_file()
    window.update_config("guide_always_display", False)
    window.close()


def test_settings_fall_back_to_the_user_directory(window, tmp_path, monkeypatch):
    from hoshicore.engine import wiring
    from ui.global_settings_dialog import GlobalSettingsDialog

    bundled = tmp_path / "bundle/default_settings.yaml"
    bundled.parent.mkdir()
    bundled.write_text("# header\njpg_quality: {enabled: true, value: 85}\n"
                       "new_key: {enabled: true, value: abc}\n", encoding="utf-8")
    user = tmp_path / "user/default_settings.yaml"
    monkeypatch.setattr(wiring, "_DEFAULT_SETTINGS_PATH", bundled)
    monkeypatch.setattr(wiring, "_USER_SETTINGS_PATH", user)

    write = wiring._write_settings

    def read_only_bundle(path, updates):
        if path == bundled:
            raise PermissionError("read-only")
        write(path, updates)

    monkeypatch.setattr(wiring, "_write_settings", read_only_bundle)
    dialog = GlobalSettingsDialog(window)
    next(setter for key, _, _, setter in dialog._rows if key == "jpg_quality")(60)
    dialog._on_accept()
    assert wiring._load_default_settings()["jpg_quality"] == 60
    assert wiring._load_default_settings()["new_key"] == "abc"
    assert "value: 85" in bundled.read_text(encoding="utf-8")


def test_nikon_sony_raw_filters_and_order(window, tmp_path, monkeypatch):
    from PySide6.QtCore import QDir, QUrl

    names = ['a1.NeF', 'a2.NRW', 'a3.ARW', 'a4.sRf', 'a5.Sr2', 'a10.aRq']
    for name in names + ['._a0.NRW', 'NRW', '.NEF', 'a.ARW.xmp', 'test.nrw.bak']:
        (tmp_path / name).touch()
    paths = [(tmp_path / name).as_posix() for name in names]
    direct, nested = UIUtils._find_folder_images(str(tmp_path))
    assert direct == paths and not nested

    dialog = Mock()
    dialog.exec_.return_value = UIUtils.QDialog.Accepted
    dialog.selectedUrls.return_value = [QUrl.fromLocalFile(p) for p in paths[::-1]]
    monkeypatch.setattr(UIUtils, 'QFileDialog', Mock(return_value=dialog))
    window.slot_handler.open_add_file_dialog(LIGHT)
    for label in dialog.setNameFilters.call_args.args[0][:2]:
        patterns = label.split('(')[1].rstrip(')').split()
        assert all(QDir.match(patterns, name) for name in names)
        assert not QDir.match(patterns, 'a.nrw.xmp')

    assert window._input_files[LIGHT] == paths
    window.slot_handler.add_file_to_tree_from_floder(str(tmp_path), LIGHT)
    assert window._input_files[LIGHT] == paths
    # The traditional CLI uses lexicographic order and needs an explicit list here.
    assert UIUtils._cli_input_value(paths).startswith('@<')


@pytest.mark.parametrize('ext', ['NeF', 'NRW', 'ARW', 'sRf', 'Sr2', 'aRq'])
def test_nikon_sony_raw_preview_uses_shared_decoder(window, monkeypatch, ext):
    from contextlib import nullcontext
    from ui import UILibs

    raw = Mock()
    raw.postprocess.return_value = np.full((2, 4, 3), [12, 34, 56], np.uint8)
    opener = Mock(return_value=nullcontext(raw))
    monkeypatch.setattr(UILibs, 'open_raw', opener, raising=False)
    preview = UILibs.imgDisplayQFrame(window)
    source = f'夜空.{ext}'
    preview.initImg(source)
    opener.assert_called_once_with(source)
    assert raw.postprocess.call_args.kwargs['output_bps'] == 8
    assert preview.pixmap.toImage().pixelColor(0, 0).getRgb() == (12, 34, 56, 255)
