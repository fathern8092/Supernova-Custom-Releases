"""Promote only the unchanged, manually selected draft. Never run uploaded code."""
import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

REPO = "fathern8092/Supernova-Custom-Releases"
PACKAGE = "com.supernova.launcher.custom"
APK = "Supernova-Custom.apk"
SOURCE = "Supernova-Custom-source.zip"
SUMS = "SHA256SUMS"
SHA256 = r"[0-9a-f]{64}"


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def field(name, pattern):
    value = os.environ.get(name, "")
    require(re.fullmatch(pattern, value), f"Invalid {name}")
    return value


def digest(data):
    return hashlib.sha256(data).hexdigest()


def api(path, patch=None):
    command = ["gh", "api", f"repos/{REPO}/{path}"]
    if patch is not None:
        command += ["--method", "PATCH", "--input", "-"]
    return json.loads(subprocess.check_output(
        command, input=json.dumps(patch).encode() if patch is not None else None
    ))


def check_history(draft_id, code):
    page = 1
    while True:
        entries = api(f"releases?per_page=100&page={page}")
        for previous in entries:
            if previous["id"] == draft_id:
                continue
            match = re.fullmatch(r"custom-([1-9][0-9]*)", previous["tag_name"])
            if match:
                old = int(match[1])
                require(old != code and (previous["draft"] or old < code),
                        "This release code is already used or superseded")
        if len(entries) < 100:
            return
        page += 1


def metadata(release, signer):
    require(release["id"] == int(field("DRAFT_ID", r"[1-9][0-9]*"))
            and release["draft"] is True and release["prerelease"] is False,
            "Expected the selected unpublished stable draft")
    tag = re.fullmatch(r"custom-([1-9][0-9]*)", release["tag_name"])
    title = re.fullmatch(r"Supernova Custom ([0-9]+\.[0-9]+\.[0-9]+)", release["name"])
    require(tag and title, "Unexpected release tag or title")
    require(release["target_commitish"] in ("main", os.environ["GITHUB_SHA"]),
            "Draft must target the reviewed public channel revision")
    source_commit = field("SOURCE_COMMIT", r"[0-9a-f]{40}")
    hashes = {APK: field("APK_SHA256", SHA256), SOURCE: field("SOURCE_SHA256", SHA256)}
    body = (release["body"] or "").lower()
    for expected in (source_commit, signer, hashes[APK]):
        require(re.search(r"(?<![0-9a-f])" + expected + r"(?![0-9a-f])", body),
                "Include source commit, APK digest and certificate fingerprint in release notes")
    sums = "".join(f"{sha}  {name}\n" for name, sha in hashes.items()).encode()
    hashes[SUMS] = digest(sums)
    assets = {entry["name"]: entry for entry in release["assets"]}
    require(len(release["assets"]) == len(hashes) and assets.keys() == hashes.keys(),
            "Unexpected or missing release assets")
    for name, sha in hashes.items():
        asset = assets[name]
        require(asset["state"] == "uploaded" and 0 < asset["size"] <= 200 * 1024 * 1024
                and asset["digest"] == "sha256:" + sha, f"Unverified asset: {name}")
    return tag[1], title[1], assets


def snapshot(release):
    # Downloads change counters. Bind promotion to all release content and asset IDs.
    values = {k: release[k] for k in ("id", "tag_name", "name", "target_commitish", "body")}
    values["assets"] = sorted((a["id"], a["name"], a["size"], a["digest"]) for a in release["assets"])
    return digest(json.dumps(values, sort_keys=True).encode())


def fetch_assets(directory, release, assets):
    directory.mkdir(mode=0o700)
    for name, asset in assets.items():
        with (directory / name).open("xb") as out:
            subprocess.run(["gh", "api", "-H", "Accept: application/octet-stream",
                            f"repos/{REPO}/releases/assets/{int(asset['id'])}"],
                           stdout=out, check=True)
    (directory / "draft.json").write_text(json.dumps(release))


def check_source(source, code, version):
    prefix = f"Supernova-Custom-{code}/"
    with zipfile.ZipFile(source) as archive:
        require(archive.comment == os.environ["SOURCE_COMMIT"].encode(),
                "The git archive commit does not match")
        names = archive.namelist()
        require(len(names) == len(set(names)), "Duplicate entries in source archive")
        for name in names:
            parts = name.split("/")
            require(name.startswith(prefix) and ".." not in parts and ".git" not in parts
                    and "\\" not in name and not name.lower().endswith(
                        (".p12", ".jks", ".pfx", ".pk8", ".keystore", "/keystore.properties")),
                    "Unexpected source archive path")
        for name in ("LICENSE", "gradlew", "app/build.gradle.kts", "app/src/main/AndroidManifest.xml",
                     f"custom/changelogs/{code}.txt", "custom/version.properties"):
            require(0 < archive.getinfo(prefix + name).file_size <= 1024 * 1024,
                    "Missing or invalid source file")
        properties = archive.read(prefix + "custom/version.properties").decode().splitlines()
        require(properties == [f"versionCode={code}", f"versionName={version}"],
                "Source version does not match draft")


def check_apk(apk, signer, code, version):
    tools = Path(os.environ["ANDROID_HOME"]) / "build-tools" / "36.0.0"
    output = subprocess.check_output([tools / "apksigner", "verify", "--min-sdk-version", "24", "--verbose", "--print-certs", apk],
                                     text=True)
    for scheme in (2, 3):
        require(re.search(rf"^Verified using v{scheme} scheme .*: true$", output, re.M),
                f"Missing APK signature scheme v{scheme}")
    certs = re.findall(r"^(?:V[0-9.]+ )?Signer #[0-9]+ certificate SHA-256 digest: ([0-9a-f]{64})$",
                       output, re.M)
    require(certs == [signer], "Wrong signing certificate or signer count")
    manifest = subprocess.check_output([tools / "aapt", "dump", "badging", apk], text=True)
    identity = f"package: name='{PACKAGE}' versionCode='{code}' versionName='{version}'"
    require(manifest.startswith(identity) and "application-debuggable" not in manifest
            and "android.permission.INTERNET" not in manifest,
            "Wrong package, version or build type")


def main(mode):
    require(os.environ["GITHUB_REPOSITORY"] == REPO and os.environ["GITHUB_REF"] == "refs/heads/main",
            "Wrong repository or branch")
    signer = Path("SIGNER.sha256").read_text().strip().lower()
    require(re.fullmatch(SHA256, signer), "Bad pinned certificate fingerprint")
    location = "releases/" + field("DRAFT_ID", r"[1-9][0-9]*")
    directory = Path(os.environ["RUNNER_TEMP"]) / "custom-draft"
    if mode == "verify":
        release = json.loads((directory / "draft.json").read_text())
        code, version, assets = metadata(release, signer)
        for name, asset in assets.items():
            path = directory / name
            require(path.stat().st_size == asset["size"] and
                    "sha256:" + digest(path.read_bytes()) == asset["digest"], f"Bad download: {name}")
        check_apk(directory / APK, signer, code, version)
        check_source(directory / SOURCE, code, version)
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print(f"snapshot={snapshot(release)}", file=output)
        print(f"Verified Supernova Custom {version}, build {code}, certificate {signer}")
        return
    require(mode in ("download", "publish"), "Unknown operation")
    release = api(location)
    code, _, assets = metadata(release, signer)
    if mode == "download":
        fetch_assets(directory, release, assets)
        return
    check_history(release["id"], int(code))
    require(api("git/ref/heads/main")["object"]["sha"] == os.environ["GITHUB_SHA"], "Stale channel")
    # A draft may reference a tag that was created early. It must identify this exact revision.
    for ref in api(f"git/matching-refs/tags/custom-{code}"):
        if ref["ref"] == f"refs/tags/custom-{code}":
            require(ref["object"]["sha"] == os.environ["GITHUB_SHA"], "Tag points elsewhere")
    release = api(location)
    metadata(release, signer)
    require(snapshot(release) == field("VERIFIED_SNAPSHOT", SHA256), "Draft changed after validation")
    result = api(location, {"draft": False, "prerelease": False, "make_latest": "true"})
    require(not result["draft"] and not result["prerelease"] and result["id"] == release["id"],
            "GitHub did not confirm publication")
    print(f"Published https://github.com/{REPO}/releases/tag/custom-{code}")


if __name__ == "__main__":
    main(sys.argv[1])
