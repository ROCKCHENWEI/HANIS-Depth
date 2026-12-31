# [INPUT]: 官方模型源和 model-hashes.json 中的 SHA-256。
# [OUTPUT]: 通过校验的本地权重、模型卡和运行时清单。
# [POS]: 首次安装入口。与离线打包复用下载校验。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

import shutil

from package_offline import DESKTOP, REPO, WEIGHTS, download


SOURCES = {
    "hplus": "https://ml-site.cdn-apple.com/models/depth-pro-2/",
    "v2": "https://huggingface.co/depth-anything/Depth-Anything-V2-Large-hf/resolve/"
          "7581137eff8d4e94f6e796d3baea0e9fa79b22d2/",
}


def main():
    root = REPO / "models"
    for relative, expected in WEIGHTS.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        print(f"核验 {relative}", flush=True)
        download(SOURCES[target.parent.name] + target.name, target, expected)
    download(SOURCES["v2"] + "README.md", root / "v2/README.md")
    manifest = root / "manifest.json"
    reference = DESKTOP / "model-hashes.json"
    if manifest.exists() and manifest.read_bytes() != reference.read_bytes():
        raise ValueError("现有清单与此版本不同。请先备份模型目录。")
    if not manifest.exists():
        shutil.copyfile(reference, manifest)
    print("五个模型文件通过 SHA-256 校验。")


if __name__ == "__main__":
    main()
