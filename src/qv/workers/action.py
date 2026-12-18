"""File actions run with the same single input descriptor as a preview."""

import csv
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

MAX_OUTPUT = 60 << 20


def digest(file):
    sha = hashlib.sha256()
    for chunk in iter(lambda: file.read(1 << 20), b""):
        sha.update(chunk)
    return sha.hexdigest()


def folder(fd, action):
    groups = {}
    data = io.BytesIO()
    count = total = 0

    def fail(exc):
        raise exc

    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        for root, dirs, files, parent in os.fwalk(".", dir_fd=fd, onerror=fail):
            count += len(dirs) + len(files)
            if count > 20000:
                raise ValueError("Folder exceeds the 20,000 entry limit.")
            if root != "." and action == "Create Archive":
                archive.writestr(root[2:] + "/", b"")
            for name in files:
                info = os.stat(name, dir_fd=parent, follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode):
                    continue
                relative = os.path.join(root, name)[2:]
                with os.fdopen(
                    os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent), "rb"
                ) as file:
                    if action == "Find Duplicates":
                        groups.setdefault(digest(file), []).append(relative)
                    else:
                        total += info.st_size
                        if total > 256 << 20:
                            raise ValueError("Use an archive manager for folders over 256 MiB.")
                        with archive.open(relative, "w") as entry:
                            for chunk in iter(lambda: file.read(1 << 20), b""):
                                entry.write(chunk)
                                if data.tell() > MAX_OUTPUT:
                                    raise ValueError("The archive exceeds 60 MiB.")
    if action == "Find Duplicates":
        matches = ["\n".join(sorted(names)) for names in groups.values() if len(names) > 1]
        return ("\n\n".join(matches) or "No duplicates found.").encode()
    return data.getvalue()


def format_code(source, ext):
    if ext in (".py", ".pyi", ".pyw"):
        return subprocess.run(
            [sys.executable, "-m", "ruff", "format", "--isolated", "-"],
            input=source.encode(),
            capture_output=True,
            check=True,
            timeout=8,
        ).stdout
    if ext == ".sql":
        import sqlparse

        return sqlparse.format(source, reindent=True, keyword_case="upper").encode()
    import jsbeautifier

    return jsbeautifier.beautify(source).encode()


def structured(source, ext, action):
    is_yaml = ext in (".yaml", ".yml")
    if is_yaml or action == "Convert":
        import yaml
    if is_yaml:
        from qv.documents.structured import load

        documents = list(load(source, "yaml").values())
        doc = documents if len(documents) > 1 else next(iter(documents), None)
    else:
        doc = json.loads(source)
        json.dumps(doc, allow_nan=False)
    if action == "Validate":
        return b"Valid YAML" if is_yaml else b"Valid JSON"
    compact = action == "Minify"
    if is_yaml != (action == "Convert"):
        return yaml.safe_dump_all(
            documents if is_yaml else [doc],
            sort_keys=False,
            allow_unicode=True,
            default_flow_style=compact,
            width=1_000_000 if compact else 100,
        ).encode()
    return json.dumps(
        doc,
        indent=None if compact else 2,
        separators=(",", ":") if compact else None,
        ensure_ascii=False,
        default=str,
        allow_nan=False,
    ).encode()


def perform(fd, job):
    action = job["action"]
    ext = Path(job["name"]).suffix.lower()
    if action in ("Create Archive", "Find Duplicates"):
        return folder(fd, action)
    if action == "Extract Selected":
        from qv.rendering.renderers import read_archive_member

        return read_archive_member(fd, job["member"], archive_name=job.get("name", ""), password=job.get("password"))
    if action == "Checksum":
        with os.fdopen(os.dup(fd), "rb") as file:
            return ("SHA-256\n" + digest(file)).encode()
    if action in ("View Dependencies", "Test Archive", "Copy Text", "Extract Images", "Export Page"):
        path = f"/proc/self/fd/{fd}"

        def run(*args):
            return subprocess.run(
                args,
                pass_fds=(fd,),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=True,
                timeout=15,
            ).stdout

        if action == "View Dependencies":
            return run("readelf", "-d", path)
        if action == "Test Archive":
            run("7z", "t", "-bd", "-y", "-p-", path)
            return b"Archive test passed."
        if action == "Copy Text":
            return run("pdftotext", "-enc", "UTF-8", path, "-")
        if action == "Export Page":
            page = str(int(job["page"]))
            return run(
                "pdftoppm", "-f", page, "-l", page, "-singlefile", "-scale-to", "2400", "-png", path
            )
        with tempfile.TemporaryDirectory() as tmp:
            run("pdfimages", "-png", path, tmp + "/image")
            images = sorted(Path(tmp).iterdir())
            if not images:
                raise ValueError("No embedded images found.")
            output = io.BytesIO()
            with zipfile.ZipFile(output, "w") as archive:
                for image in images:
                    if output.tell() + image.stat().st_size > MAX_OUTPUT:
                        raise ValueError("Embedded images exceed 60 MiB.")
                    archive.write(image, image.name)
            return output.getvalue()

    with os.fdopen(os.dup(fd), "rb") as file:
        raw = file.read((4 << 20) + 1)
    if len(raw) > 4 << 20:
        raise ValueError("This tool supports files up to 4 MiB.")
    source = raw.decode("utf-8-sig")
    if action == "Compare Files":
        return source.encode()
    if action == "Format Code":
        return format_code(source, ext)
    if action == "Export JSON":
        from qv.rendering.renderers import table_delimiter, table_has_header

        sample = source[:65536]
        reader = csv.reader(
            io.StringIO(source, newline=""), delimiter=table_delimiter(job["name"], sample), strict=True
        )
        records = [row for row in reader if row]
        if not records:
            raise ValueError("This table is empty.")
        header = table_has_header(sample, records)
        if (
            not header
            and len(set(records[0])) < len(records[0])
            and all(v.isalpha() for v in records[0])
        ):
            raise ValueError("Ambiguous header. Check for duplicate column names before exporting.")
        fields = records.pop(0) if header else [f"Column {i + 1}" for i in range(len(records[0]))]
        if len(set(fields)) != len(fields) or "" in fields:
            raise ValueError("The table needs unique column names.")
        rows = []
        for row in records:
            if len(row) != len(fields):
                raise ValueError("Inconsistent row length.")
            rows.append(dict(zip(fields, row)))
        return json.dumps(rows, ensure_ascii=False, indent=2).encode()
    return structured(source, ext, action)
