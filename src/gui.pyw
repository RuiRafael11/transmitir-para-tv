"""Transmitir para a TV — janela simples com «Começar a transmitir» / «Parar».

Finds the LG TV on the home network, starts the local streaming server (server.py) and opens the
stream page in the TV's browser through the webOS API. «Parar» stops everything and puts the TV
back on what it was showing before.
"""
import ctypes, json, os, queue, subprocess, sys, threading, time, urllib.request
import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import lgtv  # noqa: E402

CONFIG = ROOT / "config.json"
PORT = 8765
NO_WINDOW = 0x08000000
BROWSER = "com.webos.app.browser"
PROFILES = {
    # label, width, height, fps, bitrate
    "smooth": ("Estável · 720p · 30 imagens/s", 1280, 720, 30, "6M"),
    "fullhd": ("Mais detalhe · Full HD (1080p) · 30 imagens/s", 1920, 1080, 30, "12M"),
    "fast": ("Movimento rápido · 720p · 60 imagens/s", 1280, 720, 60, "6M"),
    "hd60": ("Baixo atraso · Full HD (1080p) · 60 imagens/s", 1920, 1080, 60, "12M"),
}

GREEN, RED, GREY = "#1f7a3a", "#b3261e", "#5f6368"


def load_cfg():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_cfg(cfg):
    try:
        CONFIG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def python_exe():
    exe = Path(sys.executable)
    cand = exe.with_name("python.exe")          # console build, so stdout can be piped
    return str(cand if cand.exists() else exe)


def monitor_count():
    try:
        return max(1, ctypes.windll.user32.GetSystemMetrics(80))   # SM_CMONITORS
    except Exception:
        return 1


class App:
    def __init__(self, root):
        self.root = root
        self.cfg = load_cfg()
        self.q = queue.Queue()
        self.server = None
        self.streaming = False
        self.busy = False
        self.tv_info = None
        self.prev_app = None
        self.last_stat = None
        self.clock_win = None
        self.streaming_ok = False
        self.pc_ip = None

        root.title("Transmitir para a TV")
        root.minsize(480, 515)
        try:
            root.iconbitmap(default=str(HERE / "logo.ico"))
            self.logo = tk.PhotoImage(file=str(HERE / "logo.png"))   # keep a reference or Tk drops it
        except tk.TclError:
            self.logo = None
        root.configure(bg="white")
        style = ttk.Style()
        try:
            style.theme_use("vista")
        except tk.TclError:
            pass
        f = tk.Frame(root, bg="white", padx=20, pady=16)
        f.pack(fill="both", expand=True)

        head = tk.Frame(f, bg="white")
        head.pack(fill="x", pady=(0, 12))
        if self.logo:
            tk.Label(head, image=self.logo, bg="white").pack(side="left", padx=(0, 12))
        titles = tk.Frame(head, bg="white")
        titles.pack(side="left", fill="x", expand=True)
        tk.Label(titles, text="Transmitir o ecrã do PC para a TV", font=("Segoe UI", 15, "bold"),
                 bg="white", anchor="w").pack(fill="x")
        self.tv_lbl = tk.Label(titles, text="À procura da TV…", font=("Segoe UI", 10), fg=GREY,
                               bg="white", anchor="w")
        self.tv_lbl.pack(fill="x", pady=(2, 0))

        self.btn = tk.Button(f, text="▶  Começar a transmitir", font=("Segoe UI", 14, "bold"),
                             fg="white", bg=GREEN, activebackground=GREEN, activeforeground="white",
                             relief="flat", cursor="hand2", height=2, command=self.toggle)
        self.btn.pack(fill="x")

        self.status = tk.Label(f, text="", font=("Segoe UI", 10), bg="white", anchor="w",
                               justify="left", wraplength=430)
        self.status.pack(fill="x", pady=(10, 4))
        self.stats = tk.Label(f, text="", font=("Segoe UI", 9), fg=GREY, bg="white", anchor="w")
        self.stats.pack(fill="x")

        opts = tk.LabelFrame(f, text=" Opções ", font=("Segoe UI", 9), bg="white", padx=10, pady=6)
        opts.pack(fill="x", pady=(10, 0))
        self.sound = tk.BooleanVar(value=self.cfg.get("sound", True))
        tk.Checkbutton(opts, text="Enviar também o som do PC", variable=self.sound, bg="white",
                       font=("Segoe UI", 10), anchor="w").pack(fill="x")
        saved = self.cfg.get("mode")
        self.mode = tk.StringVar(value=saved if saved in PROFILES else "smooth")
        for key, profile in PROFILES.items():
            tk.Radiobutton(opts, text=profile[0], variable=self.mode, value=key,
                           bg="white", font=("Segoe UI", 10), anchor="w").pack(fill="x")
        self.monitor = tk.IntVar(value=self.cfg.get("monitor", 0))
        n = monitor_count()
        if n > 1:
            row = tk.Frame(opts, bg="white"); row.pack(fill="x", pady=(4, 0))
            tk.Label(row, text="Ecrã a transmitir:", bg="white", font=("Segoe UI", 10)).pack(side="left")
            for i in range(min(n, 4)):
                tk.Radiobutton(row, text=f"{i + 1}" + (" (principal)" if i == 0 else ""),
                               variable=self.monitor, value=i, bg="white",
                               font=("Segoe UI", 10)).pack(side="left", padx=4)
        self.opt_widgets = [w for w in opts.winfo_children()] + \
            [w for r in opts.winfo_children() if isinstance(r, tk.Frame) for w in r.winfo_children()]

        bottom = tk.Frame(f, bg="white"); bottom.pack(fill="x", side="bottom")
        tk.Button(bottom, text="Relógio de teste", font=("Segoe UI", 9), relief="flat", fg=GREY,
                  bg="white", cursor="hand2", command=self.toggle_clock).pack(side="right")

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self.poll)
        self.run_bg(self.find_tv)

    # ---------- helpers ----------
    def run_bg(self, fn, *a):
        threading.Thread(target=self._safe, args=(fn,) + a, daemon=True).start()

    def _safe(self, fn, *a):
        try:
            fn(*a)
        except Exception as e:
            self.q.put(("error", str(e)))

    def say(self, text, color="black"):
        self.q.put(("status", (text, color)))

    def poll(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "status":
                    self.status.config(text=val[0], fg=val[1])
                elif kind == "tv":
                    self.tv_lbl.config(text=val)
                elif kind == "state":
                    self.set_state(val)
                elif kind == "stats":
                    self.stats.config(text=val)
                elif kind == "error":
                    self.status.config(text="Erro: " + val, fg=RED)
                    self.set_state("idle")
        except queue.Empty:
            pass
        self.root.after(150, self.poll)

    def set_state(self, s):
        self.streaming = s == "streaming"
        self.busy = s in ("starting", "stopping")
        if s == "streaming":
            self.btn.config(text="■  Parar", bg=RED, activebackground=RED, state="normal")
        elif s == "idle":
            self.btn.config(text="▶  Começar a transmitir", bg=GREEN, activebackground=GREEN, state="normal")
            self.stats.config(text="")
        else:
            self.btn.config(text="A ligar…" if s == "starting" else "A parar…", bg=GREY,
                            activebackground=GREY, state="disabled")
        for w in self.opt_widgets:
            try:
                w.config(state="normal" if s == "idle" else "disabled")
            except tk.TclError:
                pass

    # ---------- TV ----------
    def find_tv(self):
        tvs = lgtv.discover()
        if tvs:
            self.tv_info = tvs[0]
            self.cfg.update(tv_ip=self.tv_info["ip"], tv_mac=self.tv_info["mac"] or self.cfg.get("tv_mac", ""),
                            tv_name=self.tv_info["name"])
            save_cfg(self.cfg)
            self.q.put(("tv", f"TV: {self.tv_info['name']}  ({self.tv_info['ip']})"))
            return True
        if self.cfg.get("tv_ip"):
            self.tv_info = {"ip": self.cfg["tv_ip"], "mac": self.cfg.get("tv_mac", ""),
                            "name": self.cfg.get("tv_name", "TV LG")}
            self.q.put(("tv", f"TV: {self.tv_info['name']} — parece desligada"))
        else:
            self.q.put(("tv", "Não encontrei nenhuma TV LG na rede. Ligue a TV."))
        return False

    def ensure_tv_on(self):
        ip = self.tv_info["ip"] if self.tv_info else None
        if ip and lgtv.reachable(ip):
            return ip
        mac = (self.tv_info or {}).get("mac") or self.cfg.get("tv_mac")
        if mac:
            self.say("A TV parece desligada. A tentar ligá-la pela rede…")
            for _ in range(3):
                lgtv.wake(mac, ip)
                for _ in range(10):
                    time.sleep(1)
                    if self.find_tv() and lgtv.reachable(self.tv_info["ip"]):
                        return self.tv_info["ip"]
        if self.find_tv() and lgtv.reachable(self.tv_info["ip"]):
            return self.tv_info["ip"]
        raise RuntimeError("Não consegui chegar à TV. Ligue a TV com o comando e carregue outra vez em "
                           "«Começar a transmitir».")

    def tv_session(self, ip):
        def prompt():
            self.say("Na TV apareceu um pedido de ligação.\nCarregue em «Aceitar» com o comando da TV.", "#8a5300")
        last = None
        for _ in range(4):        # the TV prompt disappears after a few seconds; ask again
            tv = lgtv.TV(ip, self.cfg.get("client_key"), on_prompt=prompt)
            try:
                key = tv.open(pair_timeout=30)
                if key != self.cfg.get("client_key"):
                    self.cfg["client_key"] = key; save_cfg(self.cfg)
                return tv
            except TimeoutError as e:
                last = e; tv.close()
        raise RuntimeError("O pedido de ligação não foi aceite na TV.") from last

    # ---------- start / stop ----------
    def toggle(self):
        if self.busy:
            return
        if self.streaming:
            self.set_state("stopping"); self.run_bg(self.stop)
        else:
            self.cfg.update(sound=self.sound.get(), mode=self.mode.get(), monitor=self.monitor.get())
            save_cfg(self.cfg)
            self.set_state("starting"); self.run_bg(self.start)

    def start(self):
        self.say("À procura da TV…")
        if not self.tv_info:
            self.find_tv()
        ip = self.ensure_tv_on()
        pc_ip = lgtv.local_ip_towards(ip)
        self.say("A preparar a transmissão…")
        self.start_server(pc_ip)
        try:
            tv = self.tv_session(ip)
        except Exception:
            self.stop_server()
            raise
        try:
            try:
                app = tv.foreground_app()
                self.prev_app = app if app and app != BROWSER else None
            except Exception:
                self.prev_app = None
            self.say("A abrir o ecrã do PC na TV…")
            url = f"http://{pc_ip}:{PORT}/" + ("" if self.sound.get() else "?noaudio=1")
            tv.open_url(url)
        except Exception:
            self.stop_server()
            raise
        finally:
            tv.close()
        # wait for the TV to connect
        end = time.time() + 25
        while time.time() < end:
            if self.streaming_ok:
                self.q.put(("state", "streaming"))
                self.say("A transmitir. O que estiver no ecrã do PC aparece na TV.\n"
                         "Para acabar, carregue em «Parar».", GREEN)
                return
            if self.server and self.server.poll() is not None:
                raise RuntimeError("O programa de captura parou inesperadamente.")
            time.sleep(0.3)
        self.stop_server()
        raise RuntimeError("A TV não abriu a página da transmissão. Tente outra vez.")

    def start_server(self, pc_ip):
        self.stop_server()
        self.streaming_ok = False
        self.pc_ip = pc_ip
        _, width, height, fps, bitrate = PROFILES[self.mode.get()]
        self.last_stat = None
        args = [python_exe(), "-I", str(HERE / "server.py"), "--host", pc_ip, "--port", str(PORT),
                "--width", str(width), "--height", str(height), "--fps", str(fps),
                "--bitrate", bitrate, "--output", str(self.monitor.get())]
        if self.tv_info:
            args.extend(["--viewer", self.tv_info["ip"]])
        if not self.sound.get():
            args.append("--no-audio")
        self.server = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        threading.Thread(target=self.read_server, args=(self.server,), daemon=True).start()

    def read_server(self, proc):
        try:   # keep the previous session's log too, so a problem can still be diagnosed after a restart
            os.replace(ROOT / "ultima-transmissao.log", ROOT / "transmissao-anterior.log")
        except OSError:
            pass
        log = open(ROOT / "ultima-transmissao.log", "w", encoding="utf-8")
        for raw in proc.stdout:
            line = raw.decode(errors="replace").strip()
            log.write(line + "\n"); log.flush()
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            e = ev.get("event")
            if e == "stat" and proc is self.server:
                if ev.get("ct", 0) > 0 and not ev.get("paused"):
                    self.streaming_ok = True
                self.show_stats(ev)
            elif e == "viewer_gone" and self.streaming and proc is self.server:
                self.say("A TV deixou de receber (mudou de app ou desligou?). "
                         "Carregue em «Parar» e depois em «Começar» para voltar a ligar.", "#8a5300")
        log.close()

    def show_stats(self, ev):
        buf, shown = ev.get("buffer_ms"), ev.get("total")
        prev, self.last_stat = self.last_stat, ev
        fps = None
        if prev and shown is not None and prev.get("total") is not None and ev["ts"] > prev["ts"]:
            fps = (shown - prev["total"] - (ev.get("dropped", 0) - prev.get("dropped", 0))) / (ev["ts"] - prev["ts"])
        if buf is None:
            return
        frame = 1000 / PROFILES[self.mode.get()][3]
        est = buf + (4 + ev.get("queue", 0)) * frame + (ev.get("delivery_ms") or 10)
        txt = f"Atraso estimado ≈ {int(round(est, -1))} ms"
        if fps is not None:
            txt += f"  ·  {fps:.0f} imagens/s na TV"
        self.q.put(("stats", txt))

    def stop(self):
        self.stop_server()
        ip = self.tv_info["ip"] if self.tv_info else None
        if ip and lgtv.reachable(ip):
            try:
                tv = self.tv_session(ip)
                try:
                    if tv.foreground_app() == BROWSER:
                        tv.launch(self.prev_app or "com.webos.app.home")
                finally:
                    tv.close()
            except Exception:
                pass
        self.q.put(("state", "idle"))
        self.say("Transmissão parada.")

    def stop_server(self):
        p, self.server = self.server, None
        if p and p.poll() is None:
            try:
                urllib.request.urlopen(urllib.request.Request(
                    f"http://{self.pc_ip}:{PORT}/quit", method="POST"), timeout=1)
            except Exception:
                pass
            try:
                p.wait(2)
            except subprocess.TimeoutExpired:
                p.kill()

    # ---------- test clock (for measuring delay with a photo) ----------
    def toggle_clock(self):
        if self.clock_win:
            self.clock_win.destroy(); self.clock_win = None; return
        w = tk.Toplevel(self.root); w.title("Relógio de teste"); w.attributes("-topmost", True)
        w.geometry("520x150+60+60"); w.configure(bg="black")
        lbl = tk.Label(w, font=("Consolas", 64, "bold"), fg="white", bg="black"); lbl.pack(expand=True)
        def tick():
            if not self.clock_win:
                return
            t = time.time()
            lbl.config(text=time.strftime("%S", time.localtime(t)) + f".{int(t * 1000) % 1000:03d}")
            w.after(5, tick)
        self.clock_win = w
        w.protocol("WM_DELETE_WINDOW", self.toggle_clock)
        tick()

    def on_close(self):
        if self.streaming or self.server:
            self.btn.config(state="disabled")
            self.say("A parar antes de fechar…")
            def bye():
                try:
                    self.stop()
                finally:
                    self.root.after(0, self.root.destroy)
            self.run_bg(bye)
        else:
            self.root.destroy()


def main():
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\TransmitirParaATV")
    if ctypes.windll.kernel32.GetLastError() == 183:
        ctypes.windll.user32.MessageBoxW(None, "A janela «Transmitir para a TV» já está aberta.",
                                         "Transmitir para a TV", 0x40)
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    try:   # own taskbar identity, so Windows shows our icon instead of Python's
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TransmitirParaATV")
    except Exception:
        pass
    root = tk.Tk()
    App(root)
    root.mainloop()
    del mutex


if __name__ == "__main__":
    main()
