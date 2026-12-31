"""Build, sign and inspect a Wails APK from the staged poker client on Linux x86_64."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from package_windows import verify_bundle

MODULE = "github.com/wailsapp/wails/v3"
SMOKE_SITE = "http://127.0.0.1:19795"
SDK = Path(os.getenv("ANDROID_HOME", Path.home() / "Android/Sdk"))
NDK = Path(os.getenv("ANDROID_NDK_HOME", SDK / "ndk/26.3.11579264"))
TOOLS = SDK / "build-tools/36.0.0"
ENV = dict(os.environ, GOWORK="off", ANDROID_HOME=str(SDK))
ALIAS = "pokerclient"


def replace(path, start, end, replacement):
    text = path.read_text()
    if text.count(start) != 1:
        raise SystemExit(f"Unexpected Wails template in {path}: {start}")
    pos = text.index(start)
    stop = text.index(end, pos) if end else pos + len(start)
    path.write_text(text[:pos] + replacement + text[stop:])


def prepare(out, app_id, abi, version):
    info = json.loads(subprocess.check_output(
        ["go", "mod", "download", "-json", MODULE], cwd=ROOT, env=ENV))
    if info["Version"] != "v3.2.0":
        raise SystemExit("Recheck the Android host template before upgrading Wails")
    template = Path(info["Dir"]) / "internal/commands/build_assets/android"
    shutil.copytree(template, out, dirs_exist_ok=True, copy_function=shutil.copyfile,
                    ignore=shutil.ignore_patterns("main_android.go", "Taskfile.yml", "scripts"))
    for item in [out, *out.rglob("*")]:
        if item.is_dir():
            item.chmod(0o700)
    src = out / "app/src/main"
    java = src / "java/com/wails/app"
    for name in ("LocalContent.java", "PokerHost.java"):
        shutil.copyfile(HERE / name, java / name)
    activity = java / "MainActivity.java"
    replace(activity, "        bridge = new WailsBridge(this);", None,
            "        bridge = new WailsBridge(this);\n        new PokerHost(this, this::loadApplication);")
    replace(activity, "        loadApplication();", None, "        // Go will load after native binding.")
    replace(activity, "        super.onDestroy();", None,
            "        PokerHost.detach(this);\n        super.onDestroy();")
    replace(activity, "    @Override\n    public void onBackPressed()", "\n}", "")
    replace(activity, "        // Set up asset loader", "            @Override\n            public void onPageFinished",
            "        if (android.os.Build.VERSION.SDK_INT >= 26) webView.setImportantForAutofill(\n"
            "                android.view.View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);\n"
            "        webView.setWebViewClient(new LocalContent(bridge) {\n")
    replace(activity, 'java.util.Collections.singleton("*")', None,
            'java.util.Collections.singleton("https://wails.localhost")')
    replace(java / "WailsBridge.java", "        if ((activity.getApplicationInfo().flags",
            "\n    }", "        return null;")  # No intent-selected dev server.
    manifest = src / "AndroidManifest.xml"
    replace(manifest, "    <!-- Internet permission", "    <application",
            '    <uses-permission android:name="android.permission.INTERNET" />\n'
            '    <uses-permission android:name="android.permission.ACCESS_NETWORK_STATE" />\n'
            '    <uses-permission android:name="android.permission.REQUEST_INSTALL_PACKAGES" />\n'
            '    <uses-permission android:name="android.permission.USE_BIOMETRIC" tools:node="remove" />\n'
            '    <uses-permission android:name="android.permission.USE_FINGERPRINT" tools:node="remove" />\n\n')
    replace(manifest, 'android:allowBackup="true"', None,
            'android:allowBackup="false" android:usesCleartextTraffic="false"')
    replace(manifest, "        <service", "    </application>", "")
    (src / "res/drawable").mkdir(exist_ok=True)
    shutil.copyfile(HERE / "icon.xml", src / "res/drawable/poker_icon.xml")
    for icon in ("ic_launcher_round", "ic_launcher"):
        replace(manifest, f'"@mipmap/{icon}"', None, '"@drawable/poker_icon"')
        for old in (src / "res").glob(f"mipmap-*/{icon}.png"):
            old.unlink()
    (src / "res/xml/file_paths.xml").write_text(
        '<paths><cache-path name="updates" path="updates/" /></paths>\n')
    replace(src / "res/values/strings.xml", ">Wails App<", None,
            ">德州扑克<" if abi == "arm64-v8a" else ">德州扑克（测试）<")
    gradle = out / "app/build.gradle"
    replace(gradle, 'applicationId = "com.wails.app"', None, f'applicationId = "{app_id}"')
    replace(gradle, "versionCode = 1", None, f"versionCode = {version}")
    replace(gradle, 'versionName = "1.0"', None, f'versionName = "{version}"')
    replace(gradle, "abiFilters 'arm64-v8a', 'x86_64'", None, f"abiFilters '{abi}'")
    # Never inherit a debug signer or place the real signing password in Gradle.
    replace(gradle, "    def keystoreFile", "    buildTypes", "")
    replace(gradle, "            signingConfig = hasKeystore ? signingConfigs.release : signingConfigs.debug",
            None, "")
    with (out / "gradle/wrapper/gradle-wrapper.properties").open("a") as wrapper:
        wrapper.write("\ndistributionSha256Sum=72f44c9f8ebcb1af43838f45ee5c4aa9c5444898b3468ab3f4af7b6076c5bc3f\n")


def pins(directory):
    result = {}
    for name, pattern in (("online", "04[0-9a-f]{128}"), ("release", "0[23][0-9a-f]{64}")):
        path = directory / (name + ".pub")
        if path.is_symlink() or directory.is_symlink() or not path.is_file():
            raise ValueError(f"Missing regular public pin: {name}")
        value = path.read_text(encoding="ascii").strip()
        if not re.fullmatch(pattern, value):
            raise ValueError(f"Invalid public pin: {name}")
        result[name] = value
    return result


def compile_app(out, abi, keys, args):
    arch, triple = ("arm64", "aarch64") if abi == "arm64-v8a" else ("amd64", "x86_64")
    cc = NDK / "toolchains/llvm/prebuilt/linux-x86_64/bin" / f"{triple}-linux-android21-clang"
    for required in (cc, SDK / "platforms/android-36/android.jar", TOOLS / "apksigner"):
        if not required.is_file():
            raise SystemExit(f"Missing Android toolchain file: {required}")
    lib = out / "app/src/main/jniLibs" / abi / "libwails.so"
    lib.parent.mkdir(parents=True)
    env = dict(ENV, GOOS="android", GOARCH=arch, CGO_ENABLED="1", CC=str(cc), CXX=str(cc) + "++")
    # NDK 26 defaults to 4 KiB ELF segments. Support 16 KiB devices too.
    flags = "-s -w -extldflags=-Wl,-z,max-page-size=16384,-z,common-page-size=16384"
    flags += f" -X main.seedSequence={args.seq} -X main.exeVersion={args.exe_version}"
    for name, value in keys.items():
        flags += f" -X main.{name}Public={value}"
    if args.site:
        flags += f" -X main.site={args.site}"
    subprocess.run(["go", "build", "-mod=readonly", "-buildmode=c-shared", "-tags=production",
                    "-trimpath", "-buildvcs=false", "-ldflags=" + flags, "-o", lib, "."],
                   cwd=ROOT, env=env, check=True)
    licenses = out / "app/src/main/assets/licenses"
    licenses.mkdir(parents=True)
    goroot = subprocess.check_output(["go", "env", "GOROOT"], cwd=ROOT, env=env, text=True).strip()
    shutil.copyfile(Path(goroot) / "LICENSE", licenses / "Go.txt")
    template = "{{with .Module}}{{if not .Main}}{{.Path}} {{.Dir}}{{end}}{{end}}"
    modules = subprocess.check_output(["go", "list", "-mod=readonly", "-tags=production",
                                       "-deps", "-f", template, "."], cwd=ROOT, env=env, text=True)
    for entry in set(modules.splitlines()) - {""}:
        module, directory = entry.split(" ", 1)
        file = Path(directory) / "LICENSE"
        if not file.is_file():
            file = Path(directory) / "LICENSE.txt"
        shutil.copyfile(file, licenses / (module.replace("/", "-") + ".txt"))
    subprocess.run(["sh", "gradlew", "--no-daemon", "--build-cache", "--max-workers=2", ":app:assembleRelease"],
                   cwd=out, env=ENV, check=True)
    return out / "app/build/outputs/apk/release/app-release-unsigned.apk"


def signing_files(emulator, initialize):
    folder = Path.home() / ".local/share/pokerclient" / (
        "android-emulator-signing" if emulator else "android-signing")
    keystore = folder / "client.p12"
    password = folder / "password"
    if folder.resolve().is_relative_to(ROOT.parent.parent):
        raise SystemExit("Signing keys must stay outside the repository")
    # Replacing the signer would prevent in-place updates on existing devices.
    if initialize or (emulator and not folder.exists()):
        previous = os.umask(0o077)
        try:
            folder.mkdir(mode=0o700, parents=True, exist_ok=False)
            with password.open("x") as file:
                file.write(secrets.token_hex(32) + "\n")
            subprocess.run(["keytool", "-genkeypair", "-storetype", "PKCS12", "-keystore", keystore,
                            "-storepass:file", password, "-alias", ALIAS, "-keyalg", "RSA",
                            "-keysize", "3072", "-sigalg", "SHA256withRSA", "-validity", "11000",
                            "-dname", "CN=PokerClient Emulator" if emulator else "CN=PokerClient",
                            "-noprompt"], check=True)
        finally:
            os.umask(previous)
    if not folder.is_dir() or not keystore.is_file() or not password.is_file():
        raise SystemExit("Restore the release keystore. For the first release only, use --init-signing-key")
    for file in (folder, keystore, password):
        if file.is_symlink() or file.stat().st_uid != os.getuid() or file.stat().st_mode & 0o077:
            raise SystemExit(f"Unsafe signing file permissions: {file}")
    return keystore, password


def sign_verify(unsigned, signer, app_id, abi, version, objects, keys):
    keystore, password = signer
    apk = unsigned.with_name("signed.apk")
    subprocess.run([TOOLS / "apksigner", "sign", "--ks", keystore, "--ks-pass", f"file:{password}",
                    "--ks-key-alias", ALIAS, "--v4-signing-enabled", "false", "--out", apk, unsigned],
                   check=True)
    certificate = subprocess.check_output(["keytool", "-exportcert", "-keystore", keystore,
                                           "-alias", ALIAS, "-storepass:file", password])
    digest = sha256(certificate).hexdigest()
    report = subprocess.check_output([TOOLS / "apksigner", "verify", "--verbose", "--print-certs", apk],
                                     text=True)
    if f"Signer #1 certificate SHA-256 digest: {digest}" not in report or "Verified using v2 scheme (APK Signature Scheme v2): true" not in report:
        raise ValueError("APK signer mismatch")
    subprocess.run([TOOLS / "zipalign", "-c", "-P", "16", "4", apk], check=True)
    info = subprocess.check_output([TOOLS / "aapt", "dump", "badging", apk], text=True)
    if (f"package: name='{app_id}' versionCode='{version}'" not in info
            or f"native-code: '{abi}'" not in info or "application-debuggable" in info
            or "android.permission.REQUEST_INSTALL_PACKAGES" not in info):
        raise ValueError("Unexpected APK manifest or ABI")
    with ZipFile(apk) as package:
        if package.testzip() is not None or "assets/licenses/Go.txt" not in package.namelist():
            raise ValueError("Damaged or incomplete APK")
        library = package.read(f"lib/{abi}/libwails.so")
        required = [b"Java_com_wails_app_PokerHost_register", b"Java_com_wails_app_PokerHost_blocksBack",
                    *(v.encode() for v in keys.values())]
        if any(data not in library for data in required + list(objects.values())):
            raise ValueError("Missing JNI, embedded public key or frontend file")
    print(f"Signer SHA256 {digest}")
    return apk


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seq", type=int, required=True)
    parser.add_argument("--exe-version", type=int, required=True)
    parser.add_argument("--init-signing-key", action="store_true", help="only on first ARM64 build")
    parser.add_argument("--abi", choices=("arm64", "x86_64"), default="arm64")
    parser.add_argument("--pins", type=Path, help="test public pins for the x86_64 emulator")
    parser.add_argument("--site", choices=[SMOKE_SITE], help="loopback smoke site for x86_64")
    args = parser.parse_args()
    if not 0 < args.seq < 2**64 or not 0 < args.exe_version <= 2_100_000_000:
        parser.error("Invalid release sequence or Android versionCode")
    emulator = args.abi == "x86_64"
    if emulator:
        if args.init_signing_key or args.pins is None or args.site is None:
            parser.error("x86_64 requires --pins and --site, and has its own automatic test signer")
    elif args.pins is not None or args.site is not None:
        parser.error("Production ARM64 does not accept --pins or --site")
    app_id = "org.poker.client.emulator" if emulator else "org.poker.client"
    abi = "x86_64" if emulator else "arm64-v8a"
    build, objects = verify_bundle()
    keys = pins(args.pins or ROOT / "pins")
    destination = ROOT / "out" / f"PokerVerify-android-{args.abi}.apk"
    destination.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="android-", dir=destination.parent) as work:
        prepare(Path(work), app_id, abi, args.exe_version)
        unsigned = compile_app(Path(work), abi, keys, args)
        signer = signing_files(emulator, args.init_signing_key)
        apk = sign_verify(unsigned, signer, app_id, abi, args.exe_version, objects, keys)
        apk.chmod(0o644)
        apk.replace(destination)
        print(f"{destination} {app_id} seq={args.seq} versionCode={args.exe_version} build={build}")
        print("APK SHA256", sha256(destination.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
