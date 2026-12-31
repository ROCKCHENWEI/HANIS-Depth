# [INPUT]: Electron、Apple 子模块、目标平台依赖和固定权重清单。
# [OUTPUT]: 生成含平台运行时、权重和许可的离线安装包。
# [POS]: HANIS 科研包构建入口，签名证书由原生构建环境提供。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile


DESKTOP = Path(__file__).resolve().parent
REPO = DESKTOP.parent
PYTHON = "3.12.12"
VERSION = json.loads((DESKTOP / "package.json").read_text())["version"]
ELECTRON = json.loads((DESKTOP / "package.json").read_text())["devDependencies"]["electron"]
MEDIA_FILES = ("LICENSE", "LICENSES.chromium.html")
UPSTREAM = REPO / "vendor/depth-pro-2"
WEIGHTS = json.loads((DESKTOP / "model-hashes.json").read_text(encoding="utf-8"))
APP_FILES = ("package.json", "main.cjs", "runtime.cjs", "preload.cjs", "media.cjs",
             "renderer.js", "index.html", "style.css")


def call(*args):
    subprocess.run(list(map(str,args)), check=True)


def sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def download(url, destination, expected=None):
    if not destination.exists():
        with TemporaryDirectory(dir=destination.parent, prefix=".download-") as scratch:
            partial = Path(scratch) / destination.name
            with urlopen(url, timeout=60) as remote, partial.open("wb") as output:
                shutil.copyfileobj(remote, output)
            if expected and sha(partial) != expected:
                raise ValueError(f"下载指纹不符 {destination.name}")
            partial.rename(destination)
    if expected and sha(destination) != expected:
        raise ValueError(f"缓存指纹不符 {destination.name}")


def package_engine(resources, target, cache, model_source):
    for item in APP_FILES:
        (resources / "app").mkdir(exist_ok=True)
        shutil.copy2(DESKTOP / item, resources / "app")
    (resources / "default_app.asar").unlink(missing_ok=True)
    engine = resources / "engine"
    shutil.copytree(UPSTREAM / "src/depth_pro_2", engine / "src/depth_pro_2",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    web = engine / "web"
    web.mkdir()
    for name in ("hanis.py", "hanis_task.py", "hanis_models.py", "hanis_photo.py", "hanis_video.py", "hanis_deflicker.py",
                 "image_depth.py", "depth_anything.py", "mps_head.py", "depth_scale.py", "fusion_preset.py",
                 "regional_fusion.py", "recompute_regional.py"):
        shutil.copy2(REPO / "web" / name, web)
    install_runtime(resources / "runtime", target, cache)

    model_root = resources / "models"
    manifest = {}
    source_root = model_source or REPO / "models"
    for relative, expected in WEIGHTS.items():
        source = source_root / relative
        target_file = model_root / relative
        target_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target_file)
        manifest[relative] = sha(target_file)
        if manifest[relative] != expected:
            raise ValueError(f"模型复制后校验失败 {source.name}")
    (model_root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    license_dir = resources / "notices"
    license_dir.mkdir()
    for name in ("LICENSE", "LICENSE_MODEL", "ACKNOWLEDGEMENTS"):
        source = UPSTREAM / name
        if source.exists():
            shutil.copy2(source, license_dir / name)
    shutil.copy2(REPO / "LICENSE", license_dir / "HANIS-LICENSE")
    card = source_root / "v2/README.md"
    if not card.is_file():
        card = source_root.parent / "notices/V2-model-card.md"
    shutil.copy2(card, license_dir / "V2-model-card.md")
    cc = cache / "CC-BY-NC-4.0.txt"
    download("https://creativecommons.org/licenses/by-nc/4.0/legalcode.txt",cc)
    shutil.copy2(cc, license_dir)
    for name in MEDIA_FILES:
        source = DESKTOP / "node_modules/electron/dist" / name
        if source.is_file():
            shutil.copy2(source, license_dir / ("Electron-" + name))
    (license_dir / "README.txt").write_text(
        "HANIS Depth is built for non-commercial scientific research.\n"
        "Apple Machine Learning Research Model is licensed under the Apple Machine Learning Research Model License Agreement.\n"
        "Depth Anything V2 Large by the Depth Anything authors: CC BY-NC 4.0.\n"
        "https://github.com/DepthAnything/Depth-Anything-V2\n"
        "PyAV, FFmpeg, and libx264 retain their upstream notices.\n"
        "Video libraries are supplied by the pinned PyAV 19.0.2 wheel.\n"
        "Wheel build and source: https://github.com/PyAV-Org/PyAV/tree/v19.0.2\n"
        "FFmpeg sources: https://ffmpeg.org/releases/\n"
        "x264 sources: https://code.videolan.org/videolan/x264\n"
        "See the runtime's *.dist-info directories for Python package license files.\n",
        encoding="utf-8")


def install_runtime(runtime, target, cache):
    requirements = DESKTOP / "requirements-engine.txt"
    if target == "mac":
        if sys.platform != "darwin" or sys.version_info[:3] != (3, 12, 12):
            raise ValueError("Mac 构建需要本机 ARM64 CPython 3.12.12")
        shutil.copytree(Path(sys.base_prefix), runtime, symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
        site = runtime / "lib/python3.12/site-packages"
        call("uv","pip","install","--python",runtime / "bin/python3","--target",site,
             "--only-binary",":all:","-r",requirements)
        return
    release = "20251031"
    file = f"cpython-{PYTHON}+{release}-x86_64-pc-windows-msvc-install_only.tar.gz"
    python_archive = cache / file
    download("https://github.com/astral-sh/python-build-standalone/releases/download/"
             + release + "/" + file, python_archive,
             "cff398b3f520c442a1b085dd347126c10c1b03f01ccc0decd8c897a687e893f1")
    with TemporaryDirectory(dir=runtime.parent, prefix=".python-") as scratch:
        with tarfile.open(python_archive) as archive:
            archive.extractall(scratch,filter="data")
        (Path(scratch) / "python").rename(runtime)
    if not (runtime / "python.exe").is_file():
        raise ValueError("Windows Python 安装素材缺少入口")
    site = runtime / "Lib/site-packages"
    call("uv","pip","install","--python-version",PYTHON,"--python-platform","x86_64-pc-windows-msvc",
         "--target",site,"--only-binary",":all:","-r",DESKTOP / "windows/requirements-cuda.txt")


def mac(stage, cache, dest, identity, notarize, model_source):
    source = DESKTOP / "node_modules/electron/dist/Electron.app"
    volume = stage / "image"
    volume.mkdir()
    bundle = volume / "HANIS Depth.app"
    shutil.copytree(source,bundle,symlinks=True)
    info = bundle / "Contents/Info.plist"
    data = plistlib.loads(info.read_bytes())
    data.update(CFBundleIdentifier="local.hanis.depth", CFBundleName="HANIS Depth",
                CFBundleDisplayName="HANIS Depth", CFBundleShortVersionString=VERSION, LSMinimumSystemVersion="15.0")
    info.write_bytes(plistlib.dumps(data))
    package_engine(bundle / "Contents/Resources","mac",cache,model_source)
    os.symlink("/Applications", volume / "Applications")
    signing = ["--force","--deep","--sign",identity or "-"]
    signing += ["--options","runtime","--timestamp"] if identity else ["--timestamp=none"]
    call("codesign",*signing,bundle)
    call("codesign","--verify","--deep","--strict",bundle)
    name = f"HANIS-Depth-{VERSION}-mac-arm64" + ("" if identity and notarize else "-research-test")
    image = stage / (name + ".dmg")
    call("hdiutil","create","-fs","HFS+","-format","UDZO","-volname","HANIS Depth","-srcfolder",volume,image)
    if identity:
        call("codesign","--sign",identity,"--timestamp",image)
    if notarize:
        call("xcrun","notarytool","submit",image,"--keychain-profile",notarize,"--wait")
        call("xcrun","stapler","staple",image)
    image.rename(dest / image.name)
    bundle.rename(dest / bundle.name)
    print(dest / image.name,flush=True)


def windows(stage, cache, dest, inno, signtool, thumbprint, model_source):
    base = f"https://github.com/electron/electron/releases/download/v{ELECTRON}"
    name = f"electron-v{ELECTRON}-win32-x64.zip"
    sums = cache / f"electron-{ELECTRON}-SHASUMS256.txt"
    download(base+"/SHASUMS256.txt",sums)
    expected = next(line.split()[0] for line in sums.read_text().splitlines() if line.endswith(" *"+name))
    zipped = cache / name
    download(base+"/"+name,zipped,expected)
    payload = stage / "payload"
    with ZipFile(zipped) as archive:
        archive.extractall(payload)
    (payload / "electron.exe").rename(payload / "HANIS Depth.exe")
    package_engine(payload / "resources","windows",cache,model_source)
    tools = payload / "resources/windows"
    tools.mkdir()
    shutil.copy2(DESKTOP / "windows/smoke.py", tools)
    for item in ("Install-HANIS.cmd","Uninstall-HANIS.cmd","HANIS.iss"):
        shutil.copy2(DESKTOP / "windows" / item, stage)
    if inno:
        signer_args = []
        if signtool:
            sign = ["sign","/sha1",thumbprint,"/fd","SHA256","/tr",
                    "https://timestamp.digicert.com","/td","SHA256"]
            call(signtool,*sign,payload / "HANIS Depth.exe")
            command = subprocess.list2cmdline([str(signtool),*sign])
            signer_args = ["/DSignCommand=1","/ShanisSign="+command+" $f"]
        call(inno,*signer_args,"/DAppVersion="+VERSION,"/DPayload="+str(payload),
             "/O"+str(stage),stage / "HANIS.iss")
        installer = stage / "HANIS-Depth-Setup.exe"
        if not installer.is_file():
            raise ValueError("原生安装程序未生成")
        if signtool:
            call(signtool,"verify","/pa",installer)
    name = f"HANIS-Depth-{VERSION}-windows-x64-cuda"
    name += "-setup" if inno else ""
    name += ".zip" if signtool else "-research-test.zip"
    package = stage / name
    with ZipFile(package, "w", compression=ZIP_DEFLATED, compresslevel=2, allowZip64=True) as archive:
        files = stage.glob("HANIS-Depth-Setup*") if inno else stage.rglob("*")
        for item in files:
            if item.is_file() and item != package:
                compression = ZIP_STORED if item.suffix in (".pt",".safetensors",".bin") else ZIP_DEFLATED
                archive.write(item,item.relative_to(stage),compress_type=compression)
    package.rename(dest / name)
    print(dest / name,flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target",choices=("mac","windows"))
    parser.add_argument("--output",type=Path,default=DESKTOP/"dist/bundles")
    parser.add_argument("--model-root",type=Path,help="已有离线包的 resources/models 目录")
    parser.add_argument("--sign-identity",default=os.environ.get("HANIS_MAC_SIGN_IDENTITY"))
    parser.add_argument("--notary-profile",default=os.environ.get("HANIS_MAC_NOTARY_PROFILE"))
    parser.add_argument("--inno",type=Path,help="Windows 原生 Inno Setup 编译器")
    parser.add_argument("--signtool",type=Path,help="Windows 发布环境的 signtool.exe")
    parser.add_argument("--certificate-thumbprint",help="Windows 证书库中的签名证书指纹")
    args=parser.parse_args()
    if args.notary_profile and not args.sign_identity:
        parser.error("公证需要发布签名")
    if args.signtool or args.certificate_thumbprint:
        if not (args.inno and args.signtool and re.fullmatch(r"[A-Fa-f0-9]{40}",args.certificate_thumbprint or "")):
            parser.error("Windows 签名需要 Inno、signtool 和证书指纹")
    dest = args.output.resolve()
    dest.mkdir(parents=True,exist_ok=True)
    if (args.target == "mac" and (dest / "HANIS Depth.app").exists()) or any(dest.glob(f"*{args.target}*")):
        parser.error("发布目录已含同平台产物，请使用新目录")
    cache=DESKTOP/"dist/build-cache"
    cache.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=dest,prefix=".pack-") as temp:
        stage=Path(temp)
        if args.target=="mac":
            mac(stage,cache,dest,args.sign_identity,args.notary_profile,args.model_root)
        else:
            windows(stage,cache,dest,args.inno,args.signtool,args.certificate_thumbprint,args.model_root)


if __name__=="__main__":
    main()
