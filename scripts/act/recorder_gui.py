"""Tk operator view on the main thread, with recording on a worker."""

from concurrent.futures import Future
from math import ceil
from pathlib import Path
from queue import Empty, SimpleQueue
import signal
import sys
import sysconfig
from threading import Event, Thread
from time import monotonic

from scripts.act.dataset import CAMERAS, dataset_path, list_datasets, read_manifest, totals


_PREVIEW_PERIOD = 1 / 30
_STATUS_INTERVAL_MS = 125


def _speed_text(xbox):
    if xbox.operational_team:
        title = f"입력 속도 · {xbox.team_step_mm:.2f} mm/tick"
    else:
        title = f"속도 {xbox.speed_level}/{xbox.SPEED_LEVELS}"
    return f"{title} · {xbox.translation_speed * 1000:g} mm/s · {xbox.rotation_speed:g} rad/s"


def _load_desktop_tk():
    # The standalone Tk omits Xft/fontconfig. Load Ubuntu's matching Tcl/Tk
    # before _tkinter so this process can see the installed desktop fonts.
    if sys.platform != "linux" or "_tkinter" in sys.modules:
        return
    from ctypes import CDLL, RTLD_GLOBAL

    libdir = Path("/usr/lib") / (sysconfig.get_config_var("MULTIARCH") or "")
    libraries = [libdir / f"lib{name}8.6.so" for name in ("tcl", "tk")]
    if all(path.is_file() for path in libraries):
        for path in libraries:
            CDLL(str(path), mode=RTLD_GLOBAL)


class RecorderWindow:
    def __init__(self, root):
        self.root = root
        self.commands = SimpleQueue()
        self.buttons = SimpleQueue()
        self.closed = Event()
        self.pending_signal = None
        self.session = None
        self.cameras = {}
        self.message = ""

    def run(self, collect):
        result = Future()

        def work():
            try:
                result.set_result(collect())
            except BaseException as exc:
                result.set_exception(exc)

        def request_stop(signum, _frame):
            if self.pending_signal is None:
                self.pending_signal = signum

        worker = Thread(target=work, name="act-collector")
        handlers = {sig: signal.signal(sig, request_stop) for sig in (signal.SIGINT, signal.SIGTERM)}
        try:
            try:
                self._window(worker.start, result.done)
            except BaseException:
                request_stop(signal.SIGTERM, None)
                raise
            finally:
                # Closing only the window keeps Xbox and terminal controls active.
                self.closed.set()
                while worker.is_alive():
                    worker.join(timeout=0.125)
            return result.result()
        finally:
            for sig, handler in handlers.items():
                signal.signal(sig, handler)

    def take_command(self):
        try:
            return self.commands.get_nowait() if not self.closed.is_set() else ("", None)
        except Empty:
            return "", None

    def take_button(self, rows):
        try:
            if not self.closed.is_set():
                action, requested_rows = self.buttons.get_nowait()
                if requested_rows is rows:
                    return action
        except Empty:
            pass
        return None

    def _window(self, start_worker, worker_finished):
        _load_desktop_tk()
        import cv2
        import tkinter as tk
        from tkinter import font as tkfont, ttk
        from PIL import Image, ImageTk

        root = tk.Tk()
        root.title("Capstone ACT Recorder")
        # Leave space for desktop/window decorations at the initial size.
        width = min(1240, root.winfo_screenwidth() - 48)
        height = min(800, root.winfo_screenheight() - 80)
        root.minsize(min(690, width), min(520, height))
        root.geometry(f"{width}x{height}")

        background, white, ink, secondary = "#f3f5f8", "#ffffff", "#17223b", "#526179"
        blue, viewport = "#2454cc", "#121923"
        root.configure(background=background)
        available = set(tkfont.families(root))
        family = next((name for name in ("Noto Sans CJK KR", "NanumGothic", "Malgun Gothic", "맑은 고딕")
                       if name in available), tkfont.nametofont("TkDefaultFont", root=root).actual("family"))
        font_sizes = {"body": 16, "detail": 14, "button": 17, "title": 28, "state": 23, "clock": 42}
        fonts = {key: tkfont.Font(root=root, family=family, size=-size,
                                  weight="normal" if key in ("body", "detail", "clock") else "bold")
                 for key, size in font_sizes.items()}
        defaults = [tkfont.nametofont(name, root=root)
                    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont")]
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", font=fonts["body"], foreground=ink)
        style.configure("TFrame", background=background)
        style.configure("Card.TFrame", background=white)
        style.configure("TLabel", background=white, foreground=ink)
        style.configure("Title.TLabel", font=fonts["title"])
        style.configure("Clock.TLabel", font=fonts["clock"])
        style.configure("Secondary.TLabel", font=fonts["detail"], foreground=secondary)
        style.configure("Footer.TLabel", background=background, font=fonts["detail"], foreground=secondary)
        style.configure("Error.Footer.TLabel", foreground="#a32131")
        style.configure("Camera.TLabel", background=viewport, foreground="#e5edf7", font=fonts["button"])
        style.configure("Dataset.Treeview", background=white, fieldbackground=white, borderwidth=0)
        style.map("Dataset.Treeview", background=[("selected", "#dce8ff")], foreground=[("selected", "#183b87")])
        style.configure("Dataset.Treeview.Heading", background="#ecf1f8", foreground=ink, font=fonts["button"],
                        borderwidth=0, relief="flat")
        style.configure("TEntry", fieldbackground=white, foreground=ink)
        style.configure("TButton", background="#e8edf5", foreground=ink, font=fonts["button"],
                        relief="flat", borderwidth=0)
        style.map("TButton", background=[("disabled", "#eef1f5"), ("active", "#dbe4f2")],
                  foreground=[("disabled", "#657387")])
        style.configure("Primary.TButton", background=blue, foreground=white)
        style.map("Primary.TButton", background=[("disabled", "#eef1f5"), ("active", "#1d43a5")],
                  foreground=[("disabled", "#657387"), ("!disabled", white)])

        picker = ttk.Frame(root)
        picker.columnconfigure(0, weight=1)
        picker_card = ttk.Frame(picker, style="Card.TFrame")
        picker_card.grid(row=0, column=0, sticky="ew")
        picker_card.columnconfigure(0, weight=1)
        picker_title = ttk.Label(picker_card, text="데이터셋 선택", style="Title.TLabel")
        picker_title.grid(row=0, column=0, sticky="ew")
        picker_help = ttk.Label(picker_card, text="이어서 수집할 데이터셋을 열거나 새로 만드세요.",
                                style="Secondary.TLabel")
        picker_help.grid(row=1, column=0, sticky="ew")
        table = ttk.Frame(picker_card, style="Card.TFrame")
        table.grid(row=2, column=0, sticky="ew")
        table.columnconfigure(0, weight=1)
        choices = ttk.Treeview(table, columns=("name", "count"), show="headings", selectmode="browse",
                               style="Dataset.Treeview")
        choices.heading("name", text="데이터셋 이름", anchor="w")
        choices.heading("count", text="저장된 Episode")
        choices.column("name", stretch=True, anchor="w")
        choices.column("count", stretch=False, anchor="center")
        scrollbar = ttk.Scrollbar(table, orient="vertical", command=choices.yview)
        choices.configure(yscrollcommand=scrollbar.set)
        choices.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        empty_list = ttk.Label(picker_card, text="저장된 데이터셋이 없습니다. 아래에 새 이름을 입력하세요.",
                               style="Secondary.TLabel")
        empty_list.grid(row=2, column=0, sticky="ew")
        selection_bar = ttk.Frame(picker_card, style="Card.TFrame")
        selection_bar.grid(row=3, column=0, sticky="ew")
        selection_bar.columnconfigure(0, weight=1)
        refresh = ttk.Button(selection_bar, text="목록 새로고침")
        refresh.grid(row=0, column=0, sticky="w")
        open_button = ttk.Button(selection_bar, text="선택한 데이터셋 열기", style="Primary.TButton")
        open_button.grid(row=0, column=1, sticky="e")
        ttk.Label(picker_card, text="새 데이터셋 이름", style="Secondary.TLabel").grid(row=4, column=0, sticky="w")
        create_bar = ttk.Frame(picker_card, style="Card.TFrame")
        create_bar.grid(row=5, column=0, sticky="ew")
        create_bar.columnconfigure(0, weight=1)
        new_name = ttk.Entry(create_bar)
        new_name.grid(row=0, column=0, sticky="ew")
        create = ttk.Button(create_bar, text="새 데이터셋 만들기")
        create.grid(row=0, column=1, sticky="e")
        picker_message = ttk.Label(picker_card, style="Secondary.TLabel")
        picker_message.grid(row=6, column=0, sticky="ew")

        panel = ttk.Frame(root)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=1)
        header = ttk.Frame(panel, style="Card.TFrame")
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        dataset = ttk.Label(header, style="Title.TLabel")
        dataset.grid(row=0, column=0, sticky="ew")
        totals_label = ttk.Label(header, style="Secondary.TLabel")
        totals_label.grid(row=1, column=0, sticky="w")
        change = ttk.Button(header, text="데이터셋 변경", style="Compact.TButton")
        change.grid(row=0, column=1, rowspan=2, sticky="e")
        exit_button = ttk.Button(header, text="종료", style="Compact.TButton")
        exit_button.grid(row=0, column=2, rowspan=2, sticky="e")

        status = ttk.Frame(panel, style="Card.TFrame")
        status.grid(row=1, column=0, sticky="ew")
        status.columnconfigure(0, weight=1)
        state = ttk.Label(status, font=fonts["state"])
        state.grid(row=0, column=0, sticky="sw")
        clock = ttk.Label(status, style="Clock.TLabel")
        clock.grid(row=0, column=1, sticky="e")
        robot_info = ttk.Frame(status, style="Card.TFrame")
        robot_info.grid(row=1, column=0, sticky="w")
        phase = tk.Label(robot_info, font=fonts["button"])
        phase.pack(side="left")
        speed = ttk.Label(robot_info, style="Secondary.TLabel")
        speed.pack(side="left")
        metrics = ttk.Label(status)
        metrics.grid(row=1, column=1, sticky="e")

        previews = ttk.Frame(panel)
        previews.grid(row=2, column=0, sticky="nsew")
        boxes, canvases, captions = {}, {}, {}
        image_items, images, last_frames, canvas_sizes = {}, {}, {}, {}
        preview_counts = dict.fromkeys(CAMERAS, 0)
        preview_report_at = monotonic()
        for name in CAMERAS:
            box = boxes[name] = ttk.Frame(previews)
            box.columnconfigure(0, weight=1)
            box.rowconfigure(1, weight=1)
            caption = captions[name] = ttk.Label(box, text=name, style="Camera.TLabel")
            caption.grid(row=0, column=0, sticky="ew")
            canvas = canvases[name] = tk.Canvas(box, width=1, height=1, background=viewport, highlightthickness=0)
            canvas.grid(row=1, column=0, sticky="nsew")
            image_items[name] = canvas.create_image(0, 0, anchor="center")

        controls = ttk.Frame(panel)
        controls.grid(row=3, column=0, sticky="ew")
        actions = {}
        for col, (name, label, color, hover) in enumerate((
            ("record", "녹화", "#b42332", "#921e2a"),
            ("stop", "대기", blue, "#1d43a5"),
            ("save", "저장", "#126b4c", "#0d553c"),
            ("discard", "폐기", "#875032", "#6d4028"),
        )):
            button_style = f"{name}.Recorder.TButton"
            style.configure(button_style, background=color, foreground=white,
                            font=fonts["button"], relief="flat", borderwidth=0)
            style.map(button_style, background=[("disabled", "#e2e8ef"), ("active", hover)],
                      foreground=[("disabled", "#657387"), ("!disabled", "white")])
            button = actions[name] = ttk.Button(controls, text=label, style=button_style, state="disabled",
                                                command=lambda action=name: press(action))
            controls.columnconfigure(col, weight=1, uniform="actions")
            button.grid(row=0, column=col, sticky="ew")
        result = ttk.Label(panel, style="Footer.TLabel")
        result.grid(row=4, column=0, sticky="ew")
        pose = ttk.Label(panel, style="Footer.TLabel", justify="left")
        pose.grid(row=5, column=0, sticky="ew")

        screen = None
        requesting = False
        pending_rows = None
        busy = False
        last_manifest = None
        selected = None
        allowed = set()
        camera_layout = None
        resize_job = None
        scale = None
        window_size = None
        preview_area_size = None
        label_updates = {}

        def px(value):
            return round(value * (scale or 1.0))

        def update_label(widget, **options):
            if label_updates.get(widget) != options:
                widget.configure(**options)
                label_updates[widget] = options

        def show(view):
            nonlocal screen, preview_report_at
            if screen is not view:
                if screen is not None:
                    screen.pack_forget()
                screen = view
                view.pack(fill="both", expand=True)
                if screen is panel:
                    preview_report_at = monotonic()
                    for name in CAMERAS:
                        preview_counts[name] = 0
                        update_label(captions[name], text=name)

        def load_choices(active=None):
            current = next(iter(choices.selection()), None)
            if active is not None:
                current = active.manifest["dataset_id"]
            choices.delete(*choices.get_children())
            try:
                for dataset_id, label in list_datasets(self.root):
                    manifest = read_manifest(dataset_path(self.root, dataset_id))
                    choices.insert("", "end", iid=dataset_id, values=(label, len(manifest["episodes"])))
            except (OSError, KeyError, ValueError) as exc:
                self.message = str(exc)
            if current not in choices.get_children():
                current = next(iter(choices.get_children()), None)
            if current is not None:
                choices.selection_set(current)
                choices.focus(current)
                choices.see(current)
            size_table()

        def size_table():
            rows = len(choices.get_children())
            if not rows:
                table.grid_remove()
                empty_list.grid()
                return
            empty_list.grid_remove()
            table.grid()
            available_rows = max(1, (root.winfo_height() - px(280)) // px(38))
            visible = min(rows, 9, available_rows)
            choices.configure(height=visible)
            if rows > visible:
                scrollbar.grid()
            else:
                scrollbar.grid_remove()

        def open_picker():
            nonlocal requesting
            requesting = False
            self.message = ""
            load_choices(selected)
            show(picker)

        def request(command, value):
            nonlocal requesting
            if screen is not picker or not value or requesting or self.message == "Connecting devices…":
                return
            if command == "select" and selected is not None and value == selected.manifest["dataset_id"]:
                show(panel)
                return
            self.message = ""
            requesting = True
            self.commands.put((command, value))

        def choose(_event=None):
            request("select", next(iter(choices.selection()), ""))

        def reload_choices():
            self.message = ""
            load_choices()

        def exit_recorder():
            if self.pending_signal is None:
                self.pending_signal = signal.SIGINT  # Same request as Ctrl+C.
            exit_button.state(["disabled"])

        def press(action):
            nonlocal busy
            session = self.session
            if (busy or action not in allowed or session.phase == "home" or session._stopping
                    or session.saving_episode or (action == "record" and session.pending_episode)):
                return
            busy = True
            for widget in actions.values():
                widget.state(["disabled"])
            if action in ("record", "stop"):
                self.buttons.put((action, pending_rows))
            else:
                self.commands.put((action, pending_rows))

        open_button.configure(command=choose)
        refresh.configure(command=reload_choices)
        choices.bind("<Double-1>", choose)
        choices.bind("<Return>", choose)
        create.configure(command=lambda: request("create", new_name.get().strip()))
        new_name.bind("<Return>", lambda _event: request("create", new_name.get().strip()))
        change.configure(command=open_picker)
        exit_button.configure(command=exit_recorder)

        def resize():
            nonlocal camera_layout, resize_job, scale, window_size, preview_area_size
            resize_job = None
            width, height = root.winfo_width(), root.winfo_height()
            if min(width, height) < 2:
                return
            if (width, height) != window_size:
                window_size = width, height
                factor = round(min(width / 960, height / 660) * 20) / 20
                factor = max(0.80, min(1.85, factor))
                if factor != scale:
                    scale = factor
                    for key, font in fonts.items():
                        font.configure(size=-px(font_sizes[key]))
                    for font in defaults:
                        font.configure(family=family, size=-px(font_sizes["body"]))
                    style.configure("TButton", padding=(px(14), px(9)))
                    style.configure("Compact.TButton", padding=(px(12), px(7)))
                    for name in actions:
                        style.configure(f"{name}.Recorder.TButton", padding=(px(12), px(12)))
                    style.configure("TEntry", padding=(px(9), px(8)))
                    style.configure("Camera.TLabel", padding=(px(10), px(4)))
                    style.configure("Dataset.Treeview", rowheight=px(38))
                    style.configure("Dataset.Treeview.Heading", padding=(px(9), px(7)))
                    picker.configure(padding=px(22))
                    panel.configure(padding=px(14))
                    picker_card.configure(padding=px(20))
                    header.configure(padding=(px(15), px(9)))
                    status.configure(padding=(px(15), px(8)))
                    picker_help.grid_configure(pady=(px(4), px(15)))
                    selection_bar.grid_configure(pady=(px(9), px(16)))
                    create_bar.grid_configure(pady=(px(5), 0))
                    create.grid_configure(padx=(px(8), 0))
                    picker_message.grid_configure(pady=(px(8), 0))
                    status.grid_configure(pady=px(8))
                    change.grid_configure(padx=(px(10), 0))
                    exit_button.grid_configure(padx=(px(6), 0))
                    phase.configure(padx=px(7), pady=px(2))
                    speed.pack_configure(padx=(px(8), 0))
                    controls.grid_configure(pady=(px(9), px(4)))
                    for col, widget in enumerate(actions.values()):
                        widget.grid_configure(padx=(0, px(7)) if col < 3 else 0)
                    pose.grid_configure(pady=(px(3), 0))
                picker_width = max(100, width - px(88))
                count_width = px(158)
                choices.column("count", width=count_width, minwidth=count_width)
                choices.column("name", width=max(px(180), picker_width - count_width), minwidth=px(180))
                picker_help.configure(wraplength=picker_width)
                picker_message.configure(wraplength=picker_width)
                size_table()
                if height < 580:
                    pose.grid_remove()
                else:
                    pose.grid()
            w, h = previews.winfo_width(), previews.winfo_height()
            if min(w, h) < 2:
                return
            if (w, h, scale) == preview_area_size:
                return
            width_changed = preview_area_size is None or preview_area_size[0] != w
            preview_area_size = w, h, scale
            vertical = w * 3 < h * 4
            layout = vertical, scale
            if camera_layout != layout:
                camera_layout = layout
                for index, box in enumerate(boxes.values()):
                    row, col = (index, 0) if vertical else (0, index)
                    gap = (0, px(4)) if index == 0 else (px(4), 0)
                    box.grid(row=row, column=col, sticky="nsew", padx=0 if vertical else gap,
                             pady=gap if vertical else 0)
                for index in range(2):
                    previews.rowconfigure(index, weight=int(vertical or index == 0), uniform="preview-row")
                    previews.columnconfigure(index, weight=int(not vertical or index == 0), uniform="preview-col")
            if width_changed:
                result.configure(wraplength=w)
                pose.configure(wraplength=w)

        def queue_resize(event):
            nonlocal resize_job
            if event.widget is root:
                previous = window_size
            elif event.widget is previews:
                previous = preview_area_size[:2] if preview_area_size else None
            else:
                return
            if resize_job is None and (event.width, event.height) != previous:
                resize_job = root.after(40, resize)

        root.bind("<Configure>", queue_resize)
        previews.bind("<Configure>", queue_resize)

        def move_preview(event, name):
            size = event.width, event.height
            if canvas_sizes.get(name) != size:
                canvas_sizes[name] = size
                canvases[name].coords(image_items[name], event.width // 2, event.height // 2)

        for name, canvas in canvases.items():
            canvas.bind("<Configure>", lambda event, name=name: move_preview(event, name))

        def render_previews():
            if screen is not panel:
                root.after(_STATUS_INTERVAL_MS, render_previews)
                return
            started = monotonic()
            for name, camera in self.cameras.items():
                w, h = canvas_sizes.get(name, (0, 0))
                if min(w, h) < 2:
                    continue
                # A published RGB array stays valid without reading camera or timing state.
                source = camera.preview_rgb()
                old_source, old_size = last_frames.get(name, (None, None))
                if source is None or (source is old_source and old_size == (w, h)):
                    continue
                source_h, source_w = source.shape[:2]
                factor = min(w / source_w, h / source_h)
                size = max(1, round(source_w * factor)), max(1, round(source_h * factor))
                display = source if size == (source_w, source_h) else cv2.resize(source, size)
                image = Image.fromarray(display)
                preview, previous_size = images.get(name, (None, None))
                if size != previous_size:
                    preview = ImageTk.PhotoImage(image, master=root)
                    canvases[name].itemconfigure(image_items[name], image=preview)
                    images[name] = preview, size
                else:
                    preview.paste(image)
                last_frames[name] = source, (w, h)
                if source is not old_source:
                    preview_counts[name] += 1
            # Budget from this tick's start. Delays skip frames instead of accumulating work.
            delay = max(1, ceil((_PREVIEW_PERIOD - (monotonic() - started)) * 1000))
            root.after(delay, render_previews)

        def render():
            nonlocal pending_rows, busy, selected, last_manifest, allowed, requesting, preview_report_at
            if worker_finished():
                root.quit()
                return
            session = self.session
            active = session.dataset if session is not None else None
            allowed = set()
            if active is not None:
                if selected is not active:
                    selected = active
                    requesting = False
                    new_name.delete(0, "end")
                    show(panel)
                manifest = active.manifest
                if manifest is not last_manifest:
                    count, frames, seconds = totals(manifest)
                    dataset.configure(text=manifest["name"])
                    totals_label.configure(text=f"저장된 Episode {count}개 · {frames:,} 프레임 · {seconds:.1f}초")
                    last_manifest = manifest
                pending_rows = session._recording_timing.rows
                frame_count = len(pending_rows)
                elapsed = (pending_rows[frame_count - 1]["frame_host_s"] - pending_rows[0]["frame_host_s"]
                           if frame_count else 0.0)
                fps = (frame_count - 1) / elapsed if elapsed > 0 else 0
                recording = session.xbox.recording_active
                waiting_for_ack = recording and session.xbox.team_controller is not None and frame_count == 0
                pending, saving = session.pending_episode, session.saving_episode
                stopping = (session._stopping or session._soft_stopping
                            or session.phase == "armed" and not recording and not pending and not saving
                            and session.xbox.recording_finished and frame_count > 0)
                armed = session.phase == "armed"
                phase_text, phase_color = {
                    "armed": ("ARM", "#126b4c"), "disarmed": ("DISARM", "#42546b"),
                    "arming": ("ARM 전환 중", "#745021"), "home": ("자세 이동 중", "#42546b"),
                    "fault": ("오류", "#b42332"),
                }.get(session.phase, (session.phase.upper(), "#42546b"))
                update_label(phase, text=phase_text, background=phase_color, foreground="white")
                if self.pending_signal is not None:
                    state_text, color = "종료 중", secondary
                elif saving:
                    state_text, color = ("저장 중 · 텔레오프 가능" if armed else "저장 중"), "#126b4c"
                elif pending:
                    state_text, color = ("저장 대기 · 텔레오프 가능" if armed else "저장 대기"), "#8a5614"
                elif stopping:
                    state_text, color = "정지 중", "#8a5614"
                elif waiting_for_ack:
                    state_text, color = "첫 관절 ACK 대기", "#8a5614"
                elif recording:
                    state_text, color = "녹화 중", "#b42332"
                elif armed and session.operational_team:
                    state_text, color = "텔레오프 중 · 녹화 대기", "#126b4c"
                else:
                    state_text, color = "녹화 대기", secondary
                update_label(state, text=state_text, foreground=color)
                minutes, seconds = divmod(elapsed, 60)
                update_label(clock, text=f"{int(minutes):02d}:{seconds:04.1f}")
                episode_id = (session.data_collector.traj_num if session.operational_team and (pending or saving)
                              else active.next_episode)
                update_label(metrics, text=f"Episode {episode_id + 1}  ·  {frame_count:,} 프레임  ·  기록 {fps:.1f} FPS")
                update_label(speed, text=_speed_text(session.xbox))
                observation = session.latest_robot_state
                if observation is not None:
                    q = "  ".join(f"{value:.2f}" for value in observation["q"])
                    p = "  ".join(f"{value:.2f}" for value in observation["p"])
                    update_label(pose, text=f"관절 (°)  {q}\nTCP (mm, °)  {p}")
                capture_hint = "학습할 파지·개방은 첫 접근 동작 후 ‘녹화 중’이 표시되면 조작하세요." if waiting_for_ack else ""
                messages = (self.message, capture_hint, session.episode_result, session.error)
                update_label(result, text="\n".join(msg for msg in messages if msg),
                             style="Error.Footer.TLabel" if session.error else "Footer.TLabel")
                can_change = (session.phase == "disarmed" and not recording and not pending
                              and not saving and not session._collection_triggered and not session.shutdown
                              and self.pending_signal is None)
                change.state(["!disabled" if can_change else "disabled"])
                if screen is picker and not can_change:
                    show(panel)
                if (screen is panel and not session.shutdown and not saving and not stopping
                        and session.phase != "home" and self.pending_signal is None):
                    if pending:
                        allowed = {"save", "discard"}
                    elif armed and session._collection_triggered:
                        allowed = {"stop"} if recording else {"record"}
            if screen is picker:
                if self.message and self.message != "Connecting devices…":
                    requesting = False
                blocked = requesting or self.message == "Connecting devices…"
                update_label(picker_message, text=("장치 연결 중…" if self.message == "Connecting devices…"
                                                   else self.message or ("데이터셋 여는 중…" if requesting else "")))
                open_button.state(["!disabled" if not blocked and choices.selection() else "disabled"])
                for widget in (create, new_name, refresh):
                    widget.state(["disabled" if blocked else "!disabled"])
            else:
                now = monotonic()
                report_interval = now - preview_report_at
                if report_interval >= 1:
                    for name in last_frames:
                        update_label(captions[name], text=f"{name} · 표시 {preview_counts[name] / report_interval:.1f} FPS")
                        preview_counts[name] = 0
                    preview_report_at = now
            for action, widget in actions.items():
                widget.state(["!disabled" if action in allowed else "disabled"])
            busy = False
            root.after(_STATUS_INTERVAL_MS, render)

        root.protocol("WM_DELETE_WINDOW", root.quit)

        def callback_error(_kind, error, _trace):
            print(f"Recorder GUI: {error}", flush=True)
            root.quit()

        root.report_callback_exception = callback_error
        try:
            load_choices()
            show(picker)
            render()
            render_previews()
            start_worker()
            root.mainloop()
        finally:
            images.clear()
            root.destroy()
