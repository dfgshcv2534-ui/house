"""평면도 공통 도구: 주택형 이름 짝짓기, 그림 다듬기·저장, 공고에 붙이기.

평면도가 틀린 타입에 붙으면 없는 것만 못하다. 그래서 '숫자가 비슷하다'가 아니라
공고에 실제로 있는 주택형 이름(84A, 59 등)이 파일 이름·설명·쪽 글자에 나올 때만 짝짓는다.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Iterator
from urllib.parse import unquote, urlparse

from .common import log

_UNIT = r"(?:㎡|m²|m2|형|타입|type|t)?"
# 평면도에 적히는 방 이름. 이 중 여러 개가 한 쪽에 짧게 나오면 평면도다
ROOMS = re.compile(r"침\s*실|거\s*실|주\s*방|식\s*당|욕\s*실|현\s*관|발\s*코\s*니|드레스\s*룸|대피\s*공간|다용도\s*실|팬트리|안\s*방|알파\s*룸|실외기")


def split_type(label: str | None) -> tuple[str, str] | None:
    """'84A' → ('84', 'A'), '46A-s(주거약자용)' → ('46', 'AS'), '16형(대학생/청년)' → ('16', ''). 숫자가 없으면 None."""
    m = re.match(r"\s*0*(\d{2,3})(?:\.\d+)?\s*(?:㎡|형|타입)?\s*([A-Za-z]{0,4}\d{0,2}(?:S\b|-[A-Za-z]\b)?)", label or "")
    return (m.group(1), m.group(2).upper().replace("-", "")) if m else None


def _pattern(num: str, suffix: str) -> re.Pattern:
    if suffix:
        letters = r"[\s_\-]*".join(re.escape(c) for c in suffix) if len(suffix) > 1 else re.escape(suffix)
        return re.compile(rf"(?<![\d.])0*{num}(?:\.\d+)?\s*{_UNIT}[\s_\-]*{letters}(?![A-Za-z0-9])", re.I)
    # 숫자뿐인 주택형: '59㎡'·'59타입'처럼 단위가 붙거나, '_59.jpg'처럼 앞뒤가 끊긴 숫자만. 뒤에 글자가 이어지면(59A) 다른 타입이다
    return re.compile(rf"(?<![\dA-Za-z.])0*{num}(?:\.\d+)?(?:\s*(?:㎡|m²|m2|형|타입|type)(?!\s*[A-Za-z](?![a-z]))|(?![\d.A-Za-z㎡])(?!\s+[A-Z](?![A-Za-z])))", re.I)


def types_in(text: str | None, types: list[str]) -> list[str]:
    """글에 나오는 주택형. 공고에 있는 주택형(types) 이름으로만 찾는다."""
    out = []
    for t in types:
        key = split_type(t)
        if key and _pattern(*key).search(text or ""):
            out.append(t)
    return out


def types_in_url(url: str, types: list[str]) -> list[str]:
    """이미지 주소의 파일 이름에서, 없으면 바로 위 폴더 이름에서 주택형을 찾는다 ('cyber/84A/unit_plan.jpg')."""
    parts = [re.sub(r"\.(?:jpe?g|png|webp|gif|avif)$", "", p, flags=re.I) for p in unquote(urlparse(url).path).split("/") if p]
    for part in list(reversed(parts))[:3]:
        found = types_in(part, types)
        if found:
            return found
    return []


def numbers_in(text: str) -> list[float]:
    """면적처럼 소수점이 있는 숫자들 (49.96, 72.5400)."""
    return [float(m) for m in re.findall(r"(?<![\d.])\d{1,3}\.\d{2,4}(?![\d.])", text or "")]


def types_by_area(text: str, models: list[dict]) -> list[str]:
    """쪽에 적힌 전용·공용·공급면적이 공고의 주택형 면적과 맞아떨어지는 것.

    팸플릿은 49C1·49C2 로, 공고는 49C·49D 로 부르는 식으로 이름이 달라도 면적으로 정확히 짝지을 수 있다.
    """
    nums = numbers_in(text)

    def has(value: float, tol: float = 0.011) -> bool:
        return any(abs(n - value) <= tol for n in nums)

    out = []
    for m in models:
        excl, area = m.get("excl"), m.get("area")
        if not excl or not area or float(excl).is_integer():
            continue
        if has(excl) and (has(area) or has(area - excl)):
            out.append(m["type"])
    return out


def types_by_excl(text: str, models: list[dict]) -> list[str]:
    """'전용면적 49.37㎡' 처럼 이름을 붙여 적은 전용면적이 딱 한 주택형과 맞을 때 그 주택형."""
    sizes = {float(v) for v in re.findall(r"전\s*용\s*(?:면\s*적)?\s*:?\s*(\d{2,3}\.\d{2,4})", text or "")}
    found = {m["type"] for m in models if m.get("type") and m.get("excl") and any(abs(float(m["excl"]) - v) <= 0.006 for v in sizes)}
    return list(found) if len(sizes) == 1 and len(found) == 1 else []


def covers_all(model: dict, models: list[dict], book: list[str]) -> bool:
    """'55O' 처럼 55㎡ 타입 전부를 묶어 부르는 이름인지: LH 잔여세대 공고는 '055.0000O' 하나로 신청받고 55A·55B·55C 가운데 추첨으로 정해 준다."""
    key = split_type(model.get("type"))
    if not key or key[1] != "O" or sum(1 for m in models if (split_type(m.get("type")) or ("",))[0] == key[0]) > 1:
        return False
    same = {k[1] for k in map(split_type, book) if k and k[0] == key[0]}
    return bool(same) and "O" not in same


def types_by_label(labels: list[str], models: list[dict], book: list[str] = ()) -> list[str]:
    """쪽의 큰 이름표('46A', '46AS') → 공고의 주택형. 공고가 '16형'처럼 숫자로만 부르면 그 숫자의 이름표(16A·16B)가 모두 해당한다.

    book: 그 문서에 나오는 이름표 전부. 공고에서는 '49C' 하나인데 평면도는 '49C1'·'49C2' 로 나뉜 문서를 알아보는 데 쓴다.
    """
    keys = {k for k in map(split_type, labels) if k}
    numbers = {number for number, _ in keys}
    found = [m["type"] for m in models if (key := split_type(m.get("type")))
             and (key in keys or key[0] in numbers and (not key[1] or covers_all(m, models, book or labels)))]
    if not found and book:
        def stems(names) -> set:
            return {(k[0], re.sub(r"(?<=[A-Z])\d$", "", k[1])) for k in map(split_type, names) if k}
        mine, all_stems, kinds = stems(labels), stems(book), [m["type"] for m in models if m.get("type")]
        # 49D 의 이름표가 따로 없는 문서라면 49C2 가 49D 일 수도 있으니, 같은 숫자의 주택형이 모두 문서에 있을 때만 믿는다
        found = [t for t in kinds if split_type(t) in mine and all(k in all_stems for k in map(split_type, kinds) if k and k[0] == split_type(t)[0])]
    return list(dict.fromkeys(found))


def types_in_ocr(text: str, types: list[str]) -> list[str]:
    """그림에서 읽은 글자(잡음이 많다)에서 주택형 찾기: '84A'·'84 A'·'84㎡A' 처럼 붙어 있는 대문자 이름만 믿는다."""
    out = []
    for t in types:
        key = split_type(t)
        if not key:
            continue
        num, suffix = key
        tail = rf"\s?(?:㎡|m²|m2)?\s?{re.escape(suffix)}(?![A-Za-z0-9])" if suffix else r"\s?(?:㎡|m²|m2|TYPE|Type|type|형|타입)(?!\s?[A-Z](?![A-Za-z]))"
        if re.search(rf"(?<![\d.,]){num}{tail}", text or ""):
            out.append(t)
    return out


def types_for_page(text: str, models: list[dict], *, read: bool = False) -> list[str]:
    """팸플릿·공고문 한 쪽(또는 그림 하나)이 어느 주택형의 평면도인지. 면적이 맞으면 면적 우선, 아니면 이름.

    read=True 는 그림에서 읽어 낸 글자라서 이름을 더 엄격하게 본다.
    """
    names = [m["type"] for m in models if m.get("type")]
    by_name, by_area = (types_in_ocr if read else types_in)(text, names), types_by_area(text, models)
    both = [t for t in by_area if t in by_name]
    if both:
        return list(dict.fromkeys(both))
    if by_area and len(set(by_area)) <= 3:
        return list(dict.fromkeys(by_area))
    return list(dict.fromkeys(by_name))


# ---- 그림 다듬기·저장 ------------------------------------------------------

def background_share(image) -> float:
    """그림에서 가장 넓은 한 가지 색의 비율. 도면은 바탕색이 절반을 넘고, 사진은 20%가 안 된다."""
    small = image.convert("RGB")
    small.thumbnail((200, 200))
    data = small.tobytes()
    colors = Counter((data[i] >> 4, data[i + 1] >> 4, data[i + 2] >> 4) for i in range(0, len(data), 3))
    return max(colors.values()) / (small.width * small.height)


def open_picture(data: bytes | None):
    """받은 그림을 연다. 투명한 바탕은 흰색으로. 그림이 아니면 None."""
    from PIL import Image
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
        if image.mode in ("RGBA", "LA", "P"):
            rgba = image.convert("RGBA")
            image = Image.new("RGB", rgba.size, (255, 255, 255))
            image.paste(rgba, mask=rgba.split()[-1])
        return image.convert("RGB")
    except Exception:
        return None


MAX_SIDE = 1500


def trim(image):
    """둘레의 흰 여백을 잘라낸다 (평면도가 화면에서 크게 보이도록)."""
    from PIL import Image, ImageChops
    rgb = image.convert("RGB")
    diff = ImageChops.difference(rgb, Image.new("RGB", rgb.size, (255, 255, 255))).convert("L").point(lambda v: 255 if v > 18 else 0)
    box = diff.getbbox()
    if not box:
        return rgb
    pad = 16
    box = (max(0, box[0] - pad), max(0, box[1] - pad), min(rgb.width, box[2] + pad), min(rgb.height, box[3] + pad))
    if (box[2] - box[0]) < 200 or (box[3] - box[1]) < 200:
        return rgb
    return rgb.crop(box)


def save_webp(image, path: Path, side: int = MAX_SIDE) -> None:
    image = trim(image)
    image.thumbnail((side, side))
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "WEBP", quality=76, method=5)


def _tesseract(image, args: list[str], timeout: int) -> str:
    """그림 속 글자 읽기. 설치돼 있지 않거나 실패하면 빈 글."""
    if not shutil.which("tesseract"):
        return ""
    buf = io.BytesIO()
    image.convert("L").save(buf, "PNG")
    try:
        # 여러 개를 나란히 돌릴 때 코어를 두고 다투면 수십 배 느려진다 → 하나에 코어 하나
        run = subprocess.run(["tesseract", "stdin", "stdout", *args], input=buf.getvalue(), capture_output=True, timeout=timeout,
                             env={**os.environ, "OMP_THREAD_LIMIT": "1"})
        return run.stdout.decode("utf-8", "ignore")
    except Exception as e:
        log.info("그림 글자 읽기 실패: %s", str(e)[:100])
        return ""


def ocr(image, *, lang: str = "eng", psm: int = 11, timeout: int = 40, allow: str = "") -> str:
    """그림 속 글자를 한 줄로. allow: 이 글자들만 나온다고 알려 주고 읽는다."""
    only = ["-c", f"tessedit_char_whitelist={allow}"] if allow else []
    return re.sub(r"\s+", " ", _tesseract(image, ["-l", lang, "--psm", str(psm), *only], timeout)).strip()


def ocr_words(image, *, lang: str = "eng", psm: int = 11, timeout: int = 60) -> list[dict]:
    """그림 속 낱말과 자리: [{text, conf, x, y, w, h}]."""
    out = []
    for line in _tesseract(image, ["-l", lang, "--psm", str(psm), "tsv"], timeout).splitlines()[1:]:
        cells = line.split("\t")
        if len(cells) == 12 and cells[11].strip():
            x, y, w, h = (int(v) for v in cells[6:10])
            out.append({"text": cells[11].strip(), "conf": float(cells[10]), "x": x, "y": y, "w": w, "h": h})
    return out


# ---- 따로 띄워서 처리하기 ----------------------------------------------------
# 홈페이지나 PDF 하나가 멈춰 버려도 전체 수집이 멈추지 않게, 하나씩 따로 띄운 프로세스에서 처리하고 시간이 지나면 끊는다.

def _isolated(module: str, job: dict, seconds: int) -> dict:
    root = Path(__file__).resolve().parent.parent
    proc = subprocess.Popen([sys.executable, "-m", module], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            cwd=root, start_new_session=True)
    try:
        out, err = proc.communicate(json.dumps(job).encode(), timeout=seconds)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)  # 함께 띄운 브라우저까지
        proc.communicate()
        raise RuntimeError(f"{seconds}초가 지나 끊음")
    lines = out.decode("utf-8", "ignore").strip().splitlines()
    if proc.returncode or not lines:
        tail = err.decode("utf-8", "ignore").strip().splitlines()
        raise RuntimeError(next((x for x in reversed(tail) if re.search(r"Error|오류", x)), tail[-1] if tail else "결과 없음")[:200])
    return json.loads(lines[-1])


def run_jobs(module: str, jobs: list[dict], *, workers: int, each: int, total: int) -> Iterator[tuple[dict, dict | None, str]]:
    """(일감, 결과, 오류)를 차례로. total 초가 지나면 남은 일감은 (일감, None, '') 로 돌려준다 → 다음 실행에서 이어서."""
    until = time.monotonic() + total

    def work(job: dict) -> tuple[dict, dict | None, str]:
        if time.monotonic() > until:
            return job, None, ""
        try:
            return job, _isolated(module, job, each), ""
        except Exception as e:
            return job, None, str(e) or type(e).__name__

    with ThreadPoolExecutor(workers) as pool:
        yield from pool.map(work, jobs)


def serve(handle) -> None:
    """따로 띄운 프로세스 쪽: 표준입력으로 일감(JSON)을 받아 결과(JSON)를 마지막 줄에 찍는다."""
    print("\n" + json.dumps(handle(json.loads(sys.stdin.read())), ensure_ascii=False))


# ---- 공고에 붙이기 ---------------------------------------------------------

OLD_FIELDS = ("homePlans", "planPages", "plans")


def reset(item: dict) -> None:
    """평면도는 매번 저장해 둔 결과에서 다시 붙인다 (지난 데이터에 남은 옛 형식·틀린 짝을 지운다)."""
    for key in OLD_FIELDS:
        item.pop(key, None)
    for m in item.get("models") or []:
        m.pop("plan", None)
        m.pop("covers", None)
    for im in item.get("images") or []:
        im.pop("moved", None)


def add(item: dict, plans: list[dict]) -> None:
    """plans: [{url, types, src, kind?, page?, site?}] 를 공고에 더한다. 한 단지에 같은 그림은 한 번만."""
    have = item.setdefault("plans", [])
    seen = {(p["url"], p.get("site")) for p in have}
    for p in plans:
        if (key := (p["url"], p.get("site"))) not in seen:
            seen.add(key)
            have.append(p)
    if not have:
        item.pop("plans")


def from_images(item: dict) -> None:
    """공고에 딸린 단지 이미지 중 평면도(이름에 '평면'이 있거나, 수집기가 주택형을 이미 맞춰 둔 것)를 옮긴다."""
    models, found = [m for m in item.get("models") or [] if m.get("type")], []
    for im in item.get("images") or []:
        if "ImageView" in im["url"] or not (im.get("types") or "평면" in f"{im.get('label')} {im.get('name')}"):
            continue
        site = im.get("site")
        mine = [m for m in models if not site or not m.get("site") or m["site"] == site]
        types = im.get("types") or types_in(im.get("name"), list(dict.fromkeys(m["type"] for m in mine)))
        homes = {m.get("site") for m in mine if m["type"] in types}
        if not site and len(homes) > 1:  # 같은 이름의 주택형이 여러 단지에 있는데 어느 단지 그림인지 모른다
            types = []
        found.append({"url": im["url"], "types": types, "src": f"{item.get('source')} 공고", **({"site": site} if site else {}),
                      **({"label": im["label"]} if im.get("label") and (im.get("types") or not types) else {})})
    add(item, found)


COPIED_HOSTS = ("apply-cdn.gh.or.kr", "apply.lh.or.kr")  # 원본이 한 장에 몇 MB 이거나, 다른 사이트에서 열어 줄지 알 수 없는 그림 서버
THUMB_SIDE, COPY_SECONDS = 480, 300


def keep_copies(notices: list[dict], docs_dir: Path, fetch) -> None:
    """COPIED_HOSTS 의 평면도는 줄인 사본을, 조감도 같은 단지 이미지는 작은 썸네일을 docs/plans/pic-*.webp 로 둔다.

    썸네일을 누르면 원본을 연다 (동호배치도처럼 글자가 작은 그림이 많다). fetch(주소) → 그림 파일 내용.
    """
    folder, used, stop = docs_dir / "plans", set(), time.monotonic() + COPY_SECONDS
    folder.mkdir(parents=True, exist_ok=True)

    def copy(url: str, side: int) -> str | None:
        path = folder / f"pic-{hashlib.sha1(url.encode()).hexdigest()[:14]}{'' if side == MAX_SIDE else 's'}.webp"
        if not path.exists():
            if time.monotonic() > stop:  # 나머지는 다음 실행에
                return None
            try:
                image = open_picture(fetch(url))
            except Exception as e:
                log.info("그림을 받지 못함(%s): %s", url[-60:], str(e)[:120])
                image = None
            if image is None:
                return None  # 원본 주소를 그대로 쓴다
            save_webp(image, path, side)
        used.add(path.name)
        return f"plans/{path.name}"

    def ours(rows: list[dict]) -> list[dict]:
        return [r for r in rows if urlparse(r["url"]).hostname in COPIED_HOSTS and "ImageView" not in r["url"]]
    for n in notices:
        for p in ours(n.get("plans") or []):
            p["url"] = copy(from_url := p["url"], MAX_SIDE) or from_url
            for im in n.get("images") or []:
                if im["url"] == from_url:  # 화면의 단지 이미지에서는 빠지지만, 출처가 응답하지 않는 날 지난 데이터에서 다시 평면도로 옮길 수 있게 남긴다
                    im["moved"] = True
                    im.pop("thumb", None)
    for n in notices:
        for im in ours(n.get("images") or []):
            if not im.get("moved") and (small := copy(im["url"], THUMB_SIDE)):
                im["thumb"] = small
    for path in folder.glob("pic-*.webp"):
        if path.name not in used:
            path.unlink()


def fits(plan: dict, model: dict) -> bool:
    """이 그림이 이 주택형의 것인지. 같은 이름의 주택형이 단지마다 있을 수 있어서 단지도 맞아야 한다."""
    return model.get("type") in (plan.get("types") or []) and (not plan.get("site") or not model.get("site") or plan["site"] == model["site"])


def finish(item: dict) -> None:
    """주택형마다 대표 평면도 하나를 정한다: 평면(입체 아님) > 그 타입만 담은 그림 > 먼저 찾은 것."""
    plans, models = item.get("plans") or [], item.get("models") or []
    for m in models:
        mine = [p for p in plans if fits(p, m)]
        if mine:
            m["plan"] = min(mine, key=lambda p: (p.get("kind") == "입체", len(p["types"]), plans.index(p)))["url"]
            names = list(dict.fromkeys(x for p in mine for x in (p.get("label") or "").split("·") if x))
            if (split_type(m["type"]) or ("", ""))[1] == "O" and names and m["type"] not in names:
                m["covers"] = names  # '55O' = 55A·55B·55C 를 묶은 이름 (covers_all)
    if models and all(m.get("plan") for m in models):  # 모든 타입의 평면도를 찾았으면 어느 타입인지 모르는 그림은 뺀다
        plans[:] = [p for p in plans if p["types"] or p.get("kind") == "도면"]
    plans.sort(key=lambda p: next((i for i, m in enumerate(models) if fits(p, m)), 1000))
