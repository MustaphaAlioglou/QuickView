"""Read VS Code colours. Registry requests run only in the Settings helper."""
import hashlib
from io import BytesIO
import json
from pathlib import Path
import posixpath
import re
import zipfile

MAX_PACK = 12 << 20
MAX_THEME = 1 << 20
REGISTRY = "https://open-vsx.org/api/"
CUSTOM = re.compile(r"vs-[0-9a-f]{64}")
COLOURS = ("editor.background", "editor.foreground", "sideBar.background", "button.background",
           "button.foreground", "button.secondaryBackground", "input.background", "input.border",
           "panel.border", "focusBorder", "editorWidget.background", "list.hoverBackground")


def _rgb(value):
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{3,8}", value):
        return None
    if (len(value) == 5 and value.endswith("0")) or (len(value) == 9 and value.endswith("00")):
        return None
    if len(value) in (4, 5):
        return "#" + "".join(c * 2 for c in value[1:4])
    return value[:7] if len(value) in (7, 9) else None


def fetch(url):
    from urllib.request import HTTPRedirectHandler, build_opener

    class RegistryRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not newurl.startswith((REGISTRY, "https://openvsx.eclipsecontent.org/")):
                raise ValueError("Unexpected registry redirect.")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    if not url.startswith(REGISTRY):
        raise ValueError("Only Open VSX downloads are supported.")
    with build_opener(RegistryRedirect).open(url, timeout=12) as response:
        data = response.read(MAX_PACK + 1)
    if len(data) > MAX_PACK:
        raise ValueError("Theme package exceeds 12 MiB.")
    return data


def search(query):
    from urllib.parse import urlencode

    params = urlencode(dict(query=query, category="Themes", size=30, sortBy="downloadCount", sortOrder="desc"))
    results = []
    for item in json.loads(fetch(REGISTRY + "-/search?" + params))["extensions"]:
        url = item.get("files", {}).get("download", "")
        if url.startswith(REGISTRY) and not item.get("deprecated"):
            identity = item["namespace"] + "." + item["name"]
            title = item.get("displayName")
            results.append([f"{title}  ·  {identity}" if title else identity, url])
    return results


def _json(data):
    # VS Code allows comments and trailing commas. Leave quoted strings intact.
    text = data.decode("utf-8-sig")
    string = r'"(?:[^"\\]|\\.)*"'
    text = re.sub(string + r'|//[^\n]*|/\*.*?\*/',
                  lambda m: m[0] if m[0].startswith('"') else " ", text, flags=re.S)
    return json.loads(re.sub(string + r'|,(?=\s*[}\]])',
                             lambda m: "" if m[0] == "," else m[0], text))


def _theme(doc, name, kind, base=None):
    colours = dict(base["colors"]) if base else {}
    rules = list(base["tokenColors"]) if base else []
    for key in COLOURS:
        if colour := _rgb(doc.get("colors", {}).get(key)):
            colours[key] = colour
    for rule in doc.get("tokenColors", []):
        scope = rule.get("scope")
        ink = _rgb(rule.get("settings", {}).get("foreground"))
        if isinstance(scope, str):
            scope = [s.strip() for s in scope.split(",") if s.strip()]
        if ink and isinstance(scope, list) and scope and all(isinstance(s, str) for s in scope):
            rules.append({"scope": scope, "settings": {"foreground": ink}})
    if not rules:
        raise ValueError("No TextMate syntax colours found.")
    label = " ".join((name or doc.get("name") or "Imported Theme").split())[:100]
    light = kind in ("vs", "hc-light") or doc.get("type") == "light"
    result = dict(name=label, type="light" if light else "dark", colors=colours, tokenColors=rules)
    if len(json.dumps(result)) > 128 * 1024:
        raise ValueError("Too many syntax rules.")
    return result


def read_themes(data):
    if len(data) > MAX_PACK:
        raise ValueError("Theme package exceeds 12 MiB.")
    if not data.startswith(b"PK"):
        if len(data) > MAX_THEME:
            raise ValueError("Theme exceeds 1 MiB.")
        doc = _json(data)
        if doc.get("include"):
            raise ValueError("Import the VSIX to include related files.")
        return [_theme(doc, None, None)]

    with zipfile.ZipFile(BytesIO(data)) as archive:
        def load(path):
            if not path.startswith("extension/") or archive.getinfo(path).file_size > MAX_THEME:
                raise ValueError("Invalid theme path or size.")
            return _json(archive.read(path))

        def variant(path, name, kind, depth=0):
            if depth > 5:
                raise ValueError("Too many nested theme includes.")
            doc = load(path)
            base = None
            if doc.get("include"):
                target = posixpath.normpath(posixpath.join(posixpath.dirname(path), doc["include"]))
                base = variant(target, name, kind, depth + 1)
            return _theme(doc, name, kind, base)

        items = load("extension/package.json").get("contributes", {}).get("themes", [])
        themes = []
        for item in items[:64]:
            try:
                path = posixpath.normpath(posixpath.join("extension", item["path"]))
                themes.append(variant(path, item.get("label"), item.get("uiTheme")))
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
        if not themes:
            raise ValueError("No supported syntax themes in this extension. Try a colour theme pack.")
        return themes


def directory():
    from qv.desktop import config
    return Path(config.CONFIG_FILE).parent / "themes"


def identifier(theme):
    return "vs-" + hashlib.sha256(json.dumps(theme, sort_keys=True).encode()).hexdigest()


def editor_colours(theme):
    light = theme["type"] == "light"
    bg = theme["colors"].get("editor.background", "#ffffff" if light else "#1c1c1c")
    fg = theme["colors"].get("editor.foreground", "#242424" if light else "#ebebeb")
    return bg, fg


def editor_style(theme):
    if not isinstance(theme, dict):
        return ""
    bg, fg = editor_colours(theme)
    return f"QPlainTextEdit {{ background-color: {bg}; color: {fg}; }}"


def syntax(name, panel, dark):
    if name != "auto":
        return resolve(name)
    selected = resolve(panel)
    if isinstance(selected, dict):
        return selected
    return "github-dark" if dark else "github-light"


def resolve(key):
    if not isinstance(key, str) or not CUSTOM.fullmatch(key):
        return key
    try:
        path = directory() / (key + ".json")
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 128 * 1024:
            return None
        doc = json.loads(path.read_bytes())
        if identifier(doc) == key:
            return _theme(doc, None, None)
    except (OSError, ValueError, AttributeError, TypeError, RecursionError):
        pass
    return None


if __name__ == "__main__":
    import resource
    import sys

    resource.setrlimit(resource.RLIMIT_AS, (768 << 20, 768 << 20))
    try:
        action, value = sys.argv[1:]
        if action == "search":
            result = search(value)
        elif action == "file":
            with open(value, "rb") as source:
                result = read_themes(source.read(MAX_PACK + 1))
        else:
            result = read_themes(fetch(value))
        print(json.dumps(result))
    except (ValueError, OSError) as exc:
        sys.exit(str(exc)[:200])
    except Exception:
        sys.exit("Could not read the theme or registry response.")
