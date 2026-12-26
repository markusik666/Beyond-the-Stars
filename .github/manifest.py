import json, subprocess

def git(*args):
    return subprocess.check_output(["git", "-c", "core.quotepath=false", *args], text=True, encoding="utf-8")

files = {}
for line in git("ls-tree", "-r", "HEAD").splitlines():
    info, path = line.split("\t", 1)
    files[path] = info.split()[2]
marks = {"A": "+ добавлен", "D": "− удалён", "M": "~ обновлён"}
news = []
for block in git("log", "-10", "--no-renames", "--name-status", "--date=short", "--format=%x01%ad  %s").split("\x01")[1:]:
    title, *rows = block.strip().splitlines()
    for row in rows:
        status, _, path = row.partition("\t")
        if path.startswith(("mods/", "mods_extra/")):
            title += f"\n   {marks.get(status, '~')}: {path.split('/', 1)[1]}"
    news.append(title)
with open("/tmp/manifest.json", "w", encoding="utf-8") as out:
    json.dump({"head": git("rev-parse", "HEAD").strip(), "files": files, "news": "\n\n".join(news)}, out, ensure_ascii=False)
