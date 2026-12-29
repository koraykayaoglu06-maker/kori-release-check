#!/usr/bin/env python3
"""Local, dependency-free release checks for Godot 4 projects and Android ZIP packages."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile

VERSION = "0.1.0"
ABIS = ("arm64-v8a", "armeabi-v7a", "x86", "x86_64")
ERROR_LINE = re.compile(r"^\s*(?:SCRIPT ERROR|ERROR|Parse Error):", re.MULTILINE)
IGNORE = {".git", ".godot", ".svn", ".hg", ".venv", "__pycache__", ".env", "export_presets.cfg"}

class Report:
    def __init__(self, kind):
        self.data = {"schema_version": 1, "tool_version": VERSION, "kind": kind, "checks": []}
    def check(self, name, passed, detail=""):
        self.data["checks"].append({"name": name, "pass": bool(passed), "detail": str(detail)})
        return passed
    def finish(self):
        failed = [x["name"] for x in self.data["checks"] if not x["pass"]]
        self.data.update(status="fail" if failed else "pass", failed_checks=failed)
        return self.data

def safe_name(name):
    parts = name.rstrip("/").split("/")
    return bool(name and all(part not in ("", ".", "..") for part in parts)
                and "\\" not in name and ":" not in name and "\x00" not in name
                and not PurePosixPath(name).is_absolute())

def run(argv, deadline, cwd=None, env=None):
    # Bound the runtime; retain only a diagnostic tail, never use shell interpolation.
    with tempfile.TemporaryFile() as log:
        try:
            p = subprocess.run(argv, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT,
                               timeout=deadline, check=False)
            log.seek(0)
            found = False
            for line in log:
                if ERROR_LINE.search(line.decode("utf-8", "replace")):
                    found = True
            end = log.tell()
            log.seek(max(0, end-12000))
            return p.returncode, log.read().decode("utf-8", "replace"), found
        except subprocess.TimeoutExpired:
            return None, "Execution timed out", True
        except OSError as exc:
            return None, f"Execution unavailable: {exc}", True

def check_apk(args):
    r = Report("apk_structure")
    r.data.update(signature="not_checked", abis=[])
    path = Path(args.path)
    if not r.check("input_file", path.is_file(), "Input must be a regular file"):
        return r.finish()
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            names = [x.filename for x in infos]
            safe = all(safe_name(x.orig_filename) and
                       not stat.S_ISLNK(x.external_attr >> 16) and
                       not x.flag_bits & 1 for x in infos)
            r.check("safe_entry_names", safe, "No traversal, symbolic links or encrypted entries")
            unique = r.check("unique_entries", len(names)==len(set(names)), "Duplicate ZIP entries are ambiguous")
            total = sum(x.file_size for x in infos)
            bounded = r.check("expanded_size", 0 <= total <= args.max_expanded_bytes,
                              f"{total} bytes (limit {args.max_expanded_bytes})")
            nonempty = {x.filename for x in infos if not x.is_dir() and x.file_size > 0}
            r.check("android_manifest", "AndroidManifest.xml" in nonempty)
            r.check("dex", any(re.fullmatch(r"classes(?:[2-9]|[1-9][0-9]+)?\.dex", x) for x in nonempty))
            found = [abi for abi in ABIS if f"lib/{abi}/libgodot_android.so" in nonempty]
            r.data["abis"] = found
            r.check("godot_native_library", bool(found), "Godot Android native library")
            if args.abi:
                r.check("required_abi", set(args.abi).issubset(found), ", ".join(args.abi))
            if safe and bounded and unique:
                try:
                    bad = z.testzip()
                    r.check("archive_crc", bad is None, bad or "All ZIP entry CRCs match")
                except (OSError, RuntimeError, zipfile.BadZipFile, NotImplementedError) as exc:
                    r.check("archive_crc", False, type(exc).__name__)
            else:
                r.check("archive_crc", False, "Skipped: unsafe, duplicate or oversized archive")
    except (OSError, zipfile.BadZipFile, ValueError) as exc:
        r.check("zip_archive", False, str(exc))
        return r.finish()
    if args.apksigner:
        code, out, _ = run([args.apksigner, "verify", "--verbose", str(path.resolve())], args.timeout)
        r.data["signature"] = "verified" if code == 0 else "failed"
        r.check("signature", code == 0, out)
    elif args.require_signature:
        r.check("signature", False, "Provide Android SDK apksigner with --apksigner")
    return r.finish()

def copy_project(source, target, cap):
    used = 0
    for directory, dirs, files in os.walk(source, followlinks=False):
        dirs[:] = [d for d in dirs if d not in IGNORE]
        current = Path(directory)
        rel = current.relative_to(source)
        dest = target / rel
        dest.mkdir(parents=True, exist_ok=True)
        for name in dirs + files:
            path = current / name
            if path.is_symlink():
                raise ValueError(f"Symbolic link unsupported: {rel / name}")
        for name in files:
            if name in IGNORE or name.startswith(".env.") or name.endswith((".keystore", ".jks", ".p12", ".apk", ".aab")):
                continue
            path = current / name
            if not path.is_file():
                raise ValueError(f"Nonregular file unsupported: {rel / name}")
            used += path.stat().st_size
            if used > cap:
                raise ValueError(f"Project exceeds copy limit ({cap} bytes)")
            shutil.copyfile(path, dest / name)

def check_project(args):
    r = Report("godot_headless")
    source = Path(args.path).resolve()
    if not r.check("project_file", (source/"project.godot").is_file()):
        return r.finish()
    with tempfile.TemporaryDirectory(prefix="godot-releasecheck-") as temp:
        root = Path(temp)
        project = root / "project"
        try:
            copy_project(source, project, args.max_copy_bytes)
        except (OSError, ValueError) as exc:
            r.check("isolated_copy", False, str(exc))
            return r.finish()
        r.check("isolated_copy", True, "Original project left untouched")
        # Do not inherit API keys, Git credentials or ordinary model/provider environment variables.
        # This is a clean working copy, NOT an OS security sandbox for untrusted scripts.
        env = {k:v for k,v in os.environ.items() if k.upper() in
               {"PATH","SYSTEMROOT","WINDIR","COMSPEC","PATHEXT","LD_LIBRARY_PATH","LANG","LC_ALL","DISPLAY"}}
        for name in ("home","cache","config","data","tmp"):
            (root/name).mkdir()
        env.update(HOME=str(root/"home"), USERPROFILE=str(root/"home"),
                   XDG_CACHE_HOME=str(root/"cache"), XDG_CONFIG_HOME=str(root/"config"),
                   XDG_DATA_HOME=str(root/"data"), APPDATA=str(root/"data"),
                   LOCALAPPDATA=str(root/"cache"), TEMP=str(root/"tmp"), TMP=str(root/"tmp"),
                   GODOT_SILENCE_ROOT_WARNING="1")
        executable = shutil.which(args.godot) or args.godot
        if Path(executable).is_file():
            executable = str(Path(executable).resolve())
        prefix = [executable,"--headless","--path",str(project)]
        code,out,bad = run(prefix+["--editor","--import","--quit"],args.timeout,cwd=project,env=env)
        if not r.check("editor_import", code==0 and not bad, out):
            return r.finish()
        code,out,bad = run(prefix+["--quit-after",str(args.frames)],args.timeout,cwd=project,env=env)
        r.check("game_smoke", code==0 and not bad, out)
    return r.finish()

def positive(s):
    n=int(s)
    if n<1: raise argparse.ArgumentTypeError("Must be positive")
    return n

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version",action="version",version=VERSION)
    sub=p.add_subparsers(dest="kind",required=True)
    a=sub.add_parser("apk",help="APK ZIP integrity, ABI and optional signature check")
    a.add_argument("path")
    a.add_argument("--abi",action="append",choices=ABIS)
    a.add_argument("--apksigner",help="Explicit Android SDK apksigner executable")
    a.add_argument("--require-signature",action="store_true")
    a.add_argument("--max-expanded-bytes",type=positive,default=1024**3)
    a.add_argument("--timeout",type=positive,default=30)
    g=sub.add_parser("project",help="Import and boot a trusted Godot project copy")
    g.add_argument("path")
    g.add_argument("--godot",default="godot")
    g.add_argument("--frames",type=positive,default=30)
    g.add_argument("--timeout",type=positive,default=30)
    g.add_argument("--max-copy-bytes",type=positive,default=1024**3)
    args=p.parse_args()
    result=check_apk(args) if args.kind=="apk" else check_project(args)
    print(json.dumps(result,ensure_ascii=True,indent=2))
    return 0 if result["status"]=="pass" else 1
if __name__=="__main__":
    raise SystemExit(main())
