import hashlib, json, os, queue, re, shutil, subprocess, sys, threading, time, uuid
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote
from urllib.request import Request, urlopen
import minecraft_launcher_lib as mll

# ===== НАСТРОЙКИ =====
REPO = "markusik666/Beyond-the-Stars"   # репозиторий на GitHub
BRANCH = "main"
NAME = "BtS Launcher"
MC = "1.21.1"
BUILD = 0  # номер версии ставит GitHub при сборке
# =====================

DIR = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent / "game"  # рядом с лаунчером
SETTINGS, STATE = DIR / "launcher.json", DIR / "sync.json"
SYNC = ("mods/", "mods_extra/", "config/", "defaultconfigs/", "kubejs/", "resourcepacks/", "shaderpacks/")
RAW = f"https://raw.githubusercontent.com/{REPO}"
NOWINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

def fetch(url):
    with urlopen(Request(url, headers={"User-Agent": "launcher"}), timeout=60) as r:
        return r.read()

def manifest():
    return json.loads(fetch(f"{RAW}/manifest/manifest.json"))

def load(path, default):
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return default

def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), "utf-8")

def git_sha(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()

def sync(log, light=False):
    log("Проверяю обновления...")
    data = manifest()
    head = data["head"]
    files = {p: sha for p, sha in data["files"].items()
             if p.startswith(SYNC) or p in ("pack.json", "options.txt", "servers.dat")}
    # mods_extra ставится в mods; в оптимизированной сборке пропускается
    source, extra = {}, {}
    for p in list(files):
        if p.startswith("mods_extra/"):
            local, sha = "mods/" + p[len("mods_extra/"):], files.pop(p)
            extra[local] = (p, sha)
    for local, (p, sha) in extra.items():
        if not light:
            files[local], source[local] = sha, p
    # отключённые моды откладываются в mods_off, чтобы не качать заново
    off = DIR / "mods_off"
    for local, (p, sha) in extra.items():
        have, stash = DIR / local, off / local[len("mods/"):]
        src, dst = (have, stash) if light else (stash, have)
        if local not in files or not light:
            if src.is_file() and not (light and local in files):
                dst.parent.mkdir(parents=True, exist_ok=True)
                src.replace(dst)
    if not any(p.startswith("mods/") for p in files):
        raise RuntimeError("В репозитории нет папки mods")
    old = load(STATE, {})
    todo = []
    for path, sha in files.items():
        local = DIR / path
        if path.startswith("mods/"):
            need = not local.is_file() or git_sha(local.read_bytes()) != sha
        elif path in ("options.txt", "servers.dat"):
            need = not local.exists()          # не затираем настройки игрока
        else:
            need = not local.is_file() or old.get(path) != sha
        if need:
            todo.append((path, sha))
    def download(path, sha):
        url = f"{RAW}/{head}/{quote(source.get(path, path))}"
        for attempt in range(4):                # повтор при обрыве связи
            try:
                data = fetch(url)
                break
            except OSError:
                if attempt == 3:
                    raise
                time.sleep(2 * (attempt + 1))
        if git_sha(data) != sha:
            raise RuntimeError(f"Файл повреждён или залит через Git LFS: {path}")
        local = DIR / path
        local.parent.mkdir(parents=True, exist_ok=True)
        tmp = local.with_name(local.name + ".part")
        tmp.write_bytes(data)
        tmp.replace(local)
        return local.name

    pool = ThreadPoolExecutor(8)
    try:
        jobs = [pool.submit(download, *item) for item in todo]
        for i, job in enumerate(as_completed(jobs), 1):
            log(f"Скачано {i}/{len(todo)} ({i * 100 // len(todo)}%): {job.result()}")
    finally:
        pool.shutdown(cancel_futures=True)
    # лишние моды удаляются, остальное только если раньше пришло из репозитория
    for jar in (DIR / "mods").rglob("*.jar"):
        if jar.relative_to(DIR).as_posix() not in files:
            jar.unlink()
    for path in old:
        if path not in files and path.startswith(SYNC):
            (DIR / path).unlink(missing_ok=True)
    save(STATE, files)

def history():
    try:
        return manifest()["news"]
    except Exception as e:
        return f"Не удалось загрузить список обновлений: {e}"

def self_update(log):
    """Скачивает новый лаунчер. Возвращает True, если нужно перезапуститься."""
    if not getattr(sys, "frozen", False) or not BUILD:
        return False
    exe = Path(sys.executable)
    old, new = exe.with_suffix(".old"), exe.with_suffix(".new")
    try:
        old.unlink(missing_ok=True)
    except OSError:
        pass
    base = f"https://github.com/{REPO}/releases/download/launcher"
    try:
        build, digest = fetch(base + "/version.txt").decode().split()
        if int(build) <= BUILD:
            return False
        log("Обновляю лаунчер...")
        data = fetch(base + "/BtSLauncher.exe")
        if hashlib.sha256(data).hexdigest() != digest:
            return False
        new.write_bytes(data)
        exe.replace(old)            # запущенный exe можно переименовать
        try:
            new.replace(exe)
        except OSError:
            old.replace(exe)
            raise
        return True
    except (OSError, ValueError):
        return False

def reset():
    # миры, скриншоты и options.txt не трогаем
    for name in ("mods", "mods_off", "config", "defaultconfigs", "kubejs"):
        if (DIR / name).exists():
            shutil.rmtree(DIR / name)
    for path in (STATE, DIR / "installed.json"):
        path.unlink(missing_ok=True)

def open_folder(path):
    path.mkdir(parents=True, exist_ok=True)
    os.startfile(path)

def play(nick, ram, light, log):
    sync(log, light)
    pack = load(DIR / "pack.json", {})
    status = {"setStatus": lambda s: log(str(s))}
    log("Устанавливаю Minecraft...")
    mll.install.install_minecraft_version(MC, str(DIR), callback=status)
    runtime = mll.runtime.get_version_runtime_information(MC, str(DIR))["name"]
    java = mll.runtime.get_executable_path(runtime, str(DIR))
    loader = mll.mod_loader.get_mod_loader("neoforge")
    wanted = pack.get("neoforge") or loader.get_latest_loader_version(MC)
    done = load(DIR / "installed.json", {})
    if done.get("loader") != wanted:
        log(f"Устанавливаю NeoForge {wanted}...")
        version = loader.install(MC, str(DIR), loader_version=wanted, callback=status, java=java)
        done = {"loader": wanted, "version": version}
        save(DIR / "installed.json", done)
    options = {
        "username": nick,
        "uuid": str(uuid.uuid3(uuid.NAMESPACE_DNS, nick)),
        "token": "0",
        "jvmArguments": [f"-Xmx{ram}M", f"-Xms{min(ram, 2048)}M"],
        "gameDirectory": str(DIR),
    }
    if pack.get("server"):
        options["quickPlayMultiplayer"] = pack["server"]
    command = mll.command.get_minecraft_command(done["version"], str(DIR), options)
    log("Игра запущена")
    (DIR / "logs").mkdir(exist_ok=True)
    with open(DIR / "logs" / "launcher.log", "w") as out:
        code = subprocess.run(command, cwd=DIR, stdout=out, stderr=subprocess.STDOUT,
                              creationflags=NOWINDOW).returncode
    log("Готов" if code == 0 else f"Игра упала, лог: {DIR / 'logs' / 'launcher.log'}")

def main():
    DIR.mkdir(parents=True, exist_ok=True)
    cfg = load(SETTINGS, {"nick": "", "ram": 6144})
    if cfg["ram"] < 100:                        # старая настройка в ГБ
        cfg["ram"] *= 1024
    root = tk.Tk()
    root.title(NAME)
    root.geometry("720x580")
    root.minsize(640, 420)
    messages = queue.Queue()
    ttk.Label(root, text=NAME, font=("Segoe UI", 20, "bold")).pack(pady=8)
    news = scrolledtext.ScrolledText(root, wrap="word", font=("Segoe UI", 10))
    light = tk.BooleanVar(value=cfg.get("light", False))
    check = ttk.Checkbutton(root, text="Оптимизированная сборка (только основные моды)",
                            variable=light)
    bar = ttk.Frame(root)
    button = ttk.Button(bar, text="ИГРАТЬ")
    button.pack(side="right", ipadx=20, ipady=6)
    ttk.Label(bar, text="Ник").pack(side="left")
    nick = tk.StringVar(value=cfg["nick"])
    ttk.Entry(bar, textvariable=nick, width=18).pack(side="left", padx=6)
    ttk.Label(bar, text="ОЗУ, МБ").pack(side="left")
    ram = tk.IntVar(value=cfg["ram"])
    ttk.Spinbox(bar, from_=2048, to=32768, increment=512, textvariable=ram, width=7).pack(side="left", padx=6)
    ram.set(cfg["ram"])
    status = ttk.Label(root, text="Готов")

    def refresh():
        messages.put(("news", history()))

    def worker(name, gb, light):
        try:
            play(name, gb, light, lambda s: messages.put(("status", s)))
        except Exception as e:
            messages.put(("status", f"Ошибка: {e}"))
        messages.put(("done", None))
        refresh()

    def repair(gb_light):
        try:
            reset()
            sync(lambda s: messages.put(("status", s)), gb_light)
            messages.put(("status", "Сборка переустановлена"))
        except Exception as e:
            messages.put(("status", f"Ошибка: {e}"))
        messages.put(("done", None))

    def busy():
        for b in (button, reinstall):
            b["state"] = "disabled"

    def reinstall_click():
        if messagebox.askyesno(NAME, "Скачать сборку заново?\nНастройки модов сбросятся. Миры останутся.\nСначала закрой игру."):
            busy()
            threading.Thread(target=repair, args=(light.get(),), daemon=True).start()

    tools = ttk.Frame(root)
    ttk.Button(tools, text="Папка игры", command=lambda: open_folder(DIR)).pack(side="left")
    ttk.Button(tools, text="Папка логов", command=lambda: open_folder(DIR / "logs")).pack(side="left", padx=6)
    reinstall = ttk.Button(tools, text="Переустановить сборку", command=reinstall_click)
    reinstall.pack(side="right")

    status.pack(side="bottom", fill="x", padx=12, pady=(0, 8))
    tools.pack(side="bottom", fill="x", padx=12, pady=(0, 6))
    bar.pack(side="bottom", fill="x", padx=12, pady=8)
    check.pack(side="bottom", anchor="w", padx=12, pady=(8, 0))
    news.pack(fill="both", expand=True, padx=12)

    def start():
        name = nick.get().strip()
        if not re.fullmatch(r"[A-Za-z0-9_]{3,16}", name):
            status["text"] = "Ник: 3–16 символов, латиница, цифры, _"
            return
        save(SETTINGS, {"nick": name, "ram": ram.get(), "light": light.get()})
        busy()
        threading.Thread(target=worker, args=(name, ram.get(), light.get()), daemon=True).start()

    def poll():
        while not messages.empty():
            kind, value = messages.get()
            if kind == "status":
                status["text"] = value
                if value == "Игра запущена":
                    root.withdraw()             # прячемся на время игры
            elif kind == "restart":
                subprocess.Popen([sys.executable], env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})
                root.destroy()
                return
            elif kind == "done":
                button["state"] = reinstall["state"] = "normal"
                root.deiconify()
            else:
                news.configure(state="normal")
                news.delete("1.0", "end")
                news.insert("1.0", value)
                news.configure(state="disabled")
        root.after(100, poll)

    button["command"] = start

    def check_update():
        if self_update(lambda s: messages.put(("status", s))):
            messages.put(("restart", None))
        else:
            messages.put(("status", "Готов"))
            messages.put(("done", None))

    busy()
    threading.Thread(target=check_update, daemon=True).start()
    threading.Thread(target=refresh, daemon=True).start()
    poll()
    root.mainloop()

if __name__ == "__main__":
    main()
