import json, os, pathlib, shutil, subprocess, sys, tempfile, unittest, zipfile
ROOT = pathlib.Path(__file__).resolve().parents[1]
CLI = ROOT / "releasecheck.py"

def invoke(*args):
    p = subprocess.run([sys.executable, str(CLI), *map(str,args)], capture_output=True, text=True, timeout=60)
    try: return p.returncode, json.loads(p.stdout)
    except json.JSONDecodeError: raise AssertionError(f"Expected JSON; exit={p.returncode}, stdout={p.stdout!r}, stderr={p.stderr!r}")

def apk(path, entries=None):
    if entries is None:
        entries = [("AndroidManifest.xml", b"fixture"), ("classes.dex", b"fixture"),
                   ("lib/arm64-v8a/libgodot_android.so", b"fixture"), ("assets/game.pck", b"fixture")]
    with zipfile.ZipFile(path,"w") as z:
        for name, data in entries: z.writestr(name,data)

class Acceptance(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
    def tearDown(self): self.tmp.cleanup()
    def test_valid_structure_without_signature_claim(self):
        f=self.root/"ok.apk"; apk(f)
        code, result=invoke("apk",f)
        self.assertEqual(code,0)
        self.assertEqual(result["status"],"pass")
        self.assertEqual(result["signature"],"not_checked")
        self.assertEqual(result["abis"],["arm64-v8a"])
    def test_invalid_zip(self):
        f=self.root/"bad.apk"; f.write_text("not an archive")
        code,result=invoke("apk",f)
        self.assertEqual(code,1)
        self.assertEqual(result["status"],"fail")
    def test_missing_native_lib(self):
        f=self.root/"bad.apk"; apk(f,[("AndroidManifest.xml",b"x"),("classes.dex",b"x")])
        code,result=invoke("apk",f)
        self.assertEqual(code,1)
        self.assertIn("godot_native_library",result["failed_checks"])
    def test_traversal_is_rejected(self):
        f=self.root/"bad.apk"; apk(f,[("../escape",b"x"),("AndroidManifest.xml",b"x")])
        code,result=invoke("apk",f)
        self.assertEqual(code,1)
        self.assertIn("safe_entry_names",result["failed_checks"])
    def test_required_abi(self):
        f=self.root/"abi.apk"; apk(f)
        code,result=invoke("apk",f,"--abi","x86_64")
        self.assertEqual(code,1)
        self.assertIn("required_abi",result["failed_checks"])
    def test_signature_required_without_verifier(self):
        f=self.root/"unsigned.apk"; apk(f)
        code,result=invoke("apk",f,"--require-signature")
        self.assertEqual(code,1)
        self.assertIn("signature",result["failed_checks"])
    def test_size_limit(self):
        f=self.root/"big.apk"; apk(f)
        code,result=invoke("apk",f,"--max-expanded-bytes","3")
        self.assertEqual(code,1)
        self.assertIn("expanded_size",result["failed_checks"])
    def test_corrupted_crc(self):
        f=self.root/"crc.apk"; apk(f)
        data=f.read_bytes().replace(b"fixture",b"changed",1)
        f.write_bytes(data)
        code,result=invoke("apk",f)
        self.assertEqual(code,1)
        self.assertIn("archive_crc",result["failed_checks"])
    def test_absent_project(self):
        code,result=invoke("project",self.root,"--godot","godot")
        self.assertEqual(code,1)
        self.assertIn("project_file",result["failed_checks"])
    @unittest.skipUnless(shutil.which("godot"),"Godot not installed")
    def test_real_godot_smoke(self):
        p=self.root/"game"; shutil.copytree(ROOT/"examples/minimal",p)
        before={x.relative_to(p):x.read_bytes() for x in p.rglob("*") if x.is_file()}
        code,result=invoke("project",p,"--godot","godot","--frames","15")
        self.assertEqual(code,0,result)
        self.assertEqual(result["status"],"pass")
        after={x.relative_to(p):x.read_bytes() for x in p.rglob("*") if x.is_file()}
        self.assertEqual(before,after)
    @unittest.skipUnless(shutil.which("godot"),"Godot not installed")
    def test_real_godot_parse_error(self):
        p=self.root/"game"; shutil.copytree(ROOT/"examples/minimal",p)
        (p/"main.gd").write_text("extends Node\nfunc _ready( broken syntax\n")
        code,result=invoke("project",p,"--godot","godot","--frames","15")
        self.assertEqual(code,1,result)
        self.assertTrue(set(result["failed_checks"]) & {"editor_import","game_smoke"})
    def test_empty_manifest_rejected(self):
        f=self.root/"empty.apk"; apk(f,[("AndroidManifest.xml",b""),("classes.dex",b"x"),("lib/arm64-v8a/libgodot_android.so",b"x")])
        code,result=invoke("apk",f)
        self.assertEqual(code,1)
        self.assertIn("android_manifest",result["failed_checks"])
    def test_duplicate_names_rejected(self):
        import warnings
        f=self.root/"duplicate.apk"
        with warnings.catch_warnings():
            warnings.simplefilter("ignore",UserWarning)
            apk(f,[("AndroidManifest.xml",b"x"),("classes.dex",b"x"),("classes.dex",b"y"),("lib/arm64-v8a/libgodot_android.so",b"x")])
        code,result=invoke("apk",f)
        self.assertEqual(code,1)
        self.assertIn("unique_entries",result["failed_checks"])
    @unittest.skipUnless(shutil.which("godot"),"Godot not installed")
    def test_real_godot_runtime_error(self):
        p=self.root/"game"; shutil.copytree(ROOT/"examples/minimal",p)
        (p/"main.gd").write_text("extends Node\nfunc _ready() -> void:\n    push_error(\"intentional smoke failure\")\n")
        code,result=invoke("project",p,"--godot","godot","--frames","15")
        self.assertEqual(code,1,result)
        self.assertIn("game_smoke",result["failed_checks"])
        self.assertIn("intentional smoke failure",next(x["detail"] for x in result["checks"] if x["name"]=="game_smoke"))
if __name__=="__main__": unittest.main()
