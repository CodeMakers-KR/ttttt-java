#!/usr/bin/env python3
"""러닝웍스 제출: 저장소의 소스를 zip 으로 묶어 GitHub 신분증(OIDC 토큰)과 함께 러닝웍스로 보낸다.

담는 파일의 기준(제외 폴더·형식·크기)은 러닝웍스 서버(RepoIntake)와 같다. 서버가 한 번 더 거르므로 이 스크립트를
고쳐도 서버가 받아 주는 범위는 바뀌지 않는다. 표준 라이브러리만 쓴다.
"""
import json
import os
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile

MAX_TOTAL = 20 * 1024 * 1024
MAX_TEXT = 200 * 1024
MAX_IMAGE = 5 * 1024 * 1024
MAX_LOG = 20000
MAX_UNIT_LOG = 10000
MAX_SKIPPED = 200

EXCLUDED_DIRS = {"node_modules", "target", "build", "dist", "out", "bin", ".git", ".gradle", ".github", ".idea", ".vscode",
                 ".next", ".cache", "__pycache__", "coverage"}
EXCLUDED_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "gradle.lockfile", ".ds_store", "thumbs.db"}
TEXT_EXT = {"java", "kt", "groovy", "gradle", "kts", "xml", "properties", "yml", "yaml", "json", "md", "txt", "sql", "html",
            "htm", "css", "scss", "sass", "less", "js", "mjs", "cjs", "jsx", "ts", "tsx", "vue", "svelte", "csv", "sh", "bat",
            "cmd", "py", "gitignore", "gitattributes", "editorconfig"}
TEXT_NAMES = {"dockerfile", "makefile", "gradlew", "mvnw", "readme", "license", "procfile"}
IMAGE_EXT = {"png", "jpg", "jpeg", "gif", "webp", "svg", "ico", "bmp", "avif"}


def limit_of(lower_name):
    """담을 수 있는 크기 한도. 담지 않는 형식이면 None."""
    if lower_name in TEXT_NAMES:
        return MAX_TEXT
    ext = lower_name.rsplit(".", 1)[1] if "." in lower_name else ""
    if ext in TEXT_EXT:
        return MAX_TEXT
    if ext in IMAGE_EXT:
        return MAX_IMAGE
    return None


def collect(root):
    files, skipped, total = [], [], 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames
                             if d.lower() not in EXCLUDED_DIRS and not os.path.islink(os.path.join(dirpath, d)))
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            lower = name.lower()
            if os.path.islink(full) or lower in EXCLUDED_NAMES or lower.startswith(".env"):
                continue
            rel = unicodedata.normalize("NFC", os.path.relpath(full, root).replace(os.sep, "/"))
            limit = limit_of(lower)
            size = os.path.getsize(full)
            reason = None
            if limit is None:
                reason = "지원하지 않는 형식"
            elif size > limit:
                reason = "크기 초과"
            elif total + size > MAX_TOTAL:
                reason = "총 용량 초과"
            if reason:
                if len(skipped) < MAX_SKIPPED:
                    skipped.append(rel + "\t" + reason)
                continue
            total += size
            files.append((rel, full))
    return files, skipped


def java_files(root):
    """저장소의 .java 파일을 (경로, 맨 위 폴더 이름) 목록으로 모은다. 제외 폴더는 건너뛴다."""
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in EXCLUDED_DIRS and not os.path.islink(os.path.join(dirpath, d)))
        for name in sorted(filenames):
            if name.endswith(".java"):
                rel = unicodedata.normalize("NFC", os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/"))
                found.append((rel, rel.split("/")[0] if "/" in rel else None))
    return found


def run_javac(sources, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    try:
        p = subprocess.run(["javac", "-encoding", "UTF-8", "-d", out_dir] + sources, capture_output=True, text=True, timeout=120)
        return ("OK" if p.returncode == 0 else "FAIL"), (p.stdout + p.stderr)
    except subprocess.TimeoutExpired:
        return "FAIL", "컴파일이 120초를 넘겨 중단했습니다."


def compile_java(root, temp):
    """저장소 맨 위 폴더(week1, week2 ...)마다 따로, 그리고 저장소 전체("")를 컴파일한다.
    과제 폴더 하나가 미완성이어도 다른 폴더의 결과에는 영향이 없다."""
    found = java_files(root)
    if not found:
        return {"": {"status": "FAIL", "log": "자바 파일(.java)이 없습니다."}}
    units = {"": [rel for rel, _ in found]}
    for rel, top in found:
        if top:
            units.setdefault(top, []).append(rel)
    result = {}
    for key, sources in units.items():
        status, log = run_javac(sources, os.path.join(temp, "out-" + (key or "_all")))
        print("컴파일 [%s] %s" % (key or "전체", status))
        if log:
            print(log)
        result[key] = {"status": status, "log": log[:MAX_UNIT_LOG]}
    return result


def read_log():
    path = os.environ.get("COMPILE_LOG_FILE")
    if not path or not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read(MAX_LOG)


def main():
    files, skipped = collect(os.getcwd())
    temp = os.environ.get("RUNNER_TEMP") or "/tmp"
    if os.environ.get("LW_COMPILE") == "java":
        compiles = compile_java(os.getcwd(), temp)
        whole = compiles[""]
        meta = {"compile": whole["status"], "log": whole["log"], "compiles": compiles, "skipped": skipped}
    else:
        compile_result = os.environ.get("COMPILE_RESULT", "NONE")
        if compile_result not in ("OK", "FAIL"):
            compile_result = "NONE"
        meta = {"compile": compile_result, "log": read_log(), "skipped": skipped}
    archive = os.path.join(temp, "lw-submit.zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(".lw-meta.json", json.dumps(meta, ensure_ascii=False))
        for rel, full in files:
            z.write(full, rel)
    print("보낼 파일 %d개, 담지 않은 파일 %d개" % (len(files), len(skipped)))

    token_url = os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"] + "&audience=" + urllib.parse.quote(os.environ["LW_AUDIENCE"], safe="")
    token_request = urllib.request.Request(token_url, headers={"Authorization": "bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]})
    with urllib.request.urlopen(token_request, timeout=30) as response:
        token = json.load(response)["value"]
    print("::add-mask::" + token)

    with open(archive, "rb") as f:
        body = f.read()
    request = urllib.request.Request(os.environ["LW_ENDPOINT"], data=body, method="POST",
                                     headers={"X-Repo-Token": token, "Content-Type": "application/zip"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            print("러닝웍스 응답:", response.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        print("제출하지 못했습니다(%d):" % e.code, e.read().decode("utf-8", errors="replace"))
        if e.code == 404:
            print("러닝웍스 과제 화면에 이 저장소의 주소를 등록했는지 확인해 주세요.")
        sys.exit(1)


if __name__ == "__main__":
    main()
