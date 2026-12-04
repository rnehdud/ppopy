"""상세페이지 PDF 스냅샷 → 엑셀 입력값 추출.

발견 (2026-08-03): 올리브영 상품 페이지를 브라우저 인쇄로 PDF 저장하면, 마케팅 배너는
전부 이미지지만 **「상품정보 제공고시」 표는 텍스트로 살아 있다.** 거기에 우리가 손으로
치려던 것들이 그대로 들어 있다 —

    · 화장품법에 따라 기재해야 하는 모든 성분  → full_ingredients
    · 화장품제조업자 / 화장품책임판매업자        → manufacturer
    · 내용물의 용량 또는 중량                  → volume_ml
    · 1페이지 가격 블록 (정가 / 할인율 / 판매가) → price_krw (+ 정가는 검증용)

그래서 시딩의 손입력 부담이 크게 줄고, **PDF 원본을 지워도 근거 텍스트는 남는다**
(PDF는 제품당 6~8MB라 60개면 400MB를 넘는다 — git에 넣을 크기가 아니다).

사용법:
    python -m tools.extract_snapshot                      # snapshots/*.pdf 전부
    python -m tools.extract_snapshot --file "웰라쥬....pdf"
    python -m tools.extract_snapshot --write-text          # .txt 근거 파일도 저장

⚠️ 추출값은 **초안**이다. 카테고리·제형·표시 클레임은 이미지라 못 읽으므로 사람이 채운다.
   전성분도 반드시 눈으로 한 번 대조할 것 — 표 파싱은 페이지 레이아웃에 의존한다.
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SNAP = ROOT / "data" / "snapshots"
AUTO_PREV_LEDGER = ROOT / "docs" / "launch_evidence" / "ledger" / "auto_prev.json"
LEGACY_AUTO_PREV = ROOT / "build" / "auto_prev.json"

# 「상품정보 제공고시」 표의 항목명 → 우리 필드
FIELD_PATTERNS = {
    "full_ingredients": r"화장품법에\s*따라\s*기재해야\s*하는\s*모든\s*성분",
    "volume_raw": r"내용물의\s*용량\s*또는\s*중량",
    "manufacturer_raw": r"화장품제조업자\s*,?\s*화장품책임판매업자\s*및\s*맞춤형화장품판매업자",
    "spec_raw": r"제품\s*주요\s*사양",
    "expiry_raw": r"사용기한",
    "usage_raw": r"사용방법",
    "origin_raw": r"제조국",
}
# 표에서 값의 끝을 알리는 다음 항목명들.
# ⚠️ 전성분이 표의 **마지막 행**인 상품이 있어서(웰라쥬) 문서 끝 `\Z` 도 종료로 인정해야 한다.
#    안 그러면 lookahead가 실패해 전성분을 통째로 놓친다.
_STOPS = "|".join(FIELD_PATTERNS.values()) + (
    r"|본\s*상품\s*정보의\s*내용은|상품설명\s*접기|상품정보\s*제공고시"
    r"|기능성화장품|기능성\s*화장품|식품의약품안전처|사용할\s*때의?\s*주의사항"
    r"|품질보증기준|소비자상담|고객서비스센터|\Z"
)


def read_pdf_text(path: Path) -> tuple[str, int]:
    try:
        from pypdf import PdfReader
    except ImportError:  # pypdf 이전 이름
        from PyPDF2 import PdfReader  # type: ignore
    reader = PdfReader(str(path))
    pages = [p.extract_text() or "" for p in reader.pages]
    return unicodedata.normalize("NFC", "\n".join(pages)), len(pages)


def clean(s: str) -> str:
    """PDF 추출 텍스트의 낱글자 사이 공백을 정리한다.

    pypdf는 한글 조판 때문에 공백을 흩뿌린다. 핵심 규칙은 하나 —
    **원문에서 공백을 동반한 쉼표만 성분 구분자**로 본다. 성분명 내부의 쉼표는
    `1,2-헥산다이올`·`1,000ppm`처럼 공백 없이 붙어 있기 때문이다.
    (이 구분을 안 하면 `메틸글루세스-20, 1,2-헥산다이올`이 한 성분으로 붙어버린다.)
    """
    s = re.sub(r"\s*\n\s*", " ", s)
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\s+,\s*", ", ", s)                  # ' , ' 만 구분자
    s = re.sub(r"\s*([·/])\s*", r"\1", s)            # 카프릴릭/ 카프릭 → 카프릴릭/카프릭
    s = re.sub(r"\s*([()（）\[\]])\s*", r"\1", s)
    s = re.sub(r"\s*-\s*", "-", s)                   # 메틸글루세스 -20 / 4- 터피네올
    s = re.sub(r"(?<=[가-힣])\s+(?=[가-힣])", "", s)   # 한글-한글 사이 공백 제거
    s = re.sub(r"(?<=\d)\s+(?=[가-힣%])", "", s)      # 30 개월 → 30개월
    s = re.sub(r"(?<=[가-힣])\s+(?=\d)", "", s)
    return s.strip(" ,")


# 기획세트는 여러 제품의 전성분이 한 칸에 합쳐져 온다. 실측된 구분 형태 세 가지.
_COMPONENT_SPLITTERS = [
    re.compile(r"●\s*([^:●\[]{2,40}?)\s*:\s*"),          # ● 로션 : 정제수, ...
    re.compile(r"\[([^\]]{2,40})\]\s*"),                  # [크림]정제수, ...
    re.compile(r"(?:^|\s)(\d+)\.\s*[^,]{2,60}?\)\s*"),   # 1. 그린마일드업선플러스50ml(본품+구성품)정제수, ...
]

# 전성분 1위로 흔한 것들. 품질 경고에서 첫 성분의 개연성을 확인할 때만 쓴다.
# ⛔ 라벨 제거 기준으로 재사용하면 `병풀추출물` 안의 `물`처럼 정상 성분을 자르게 된다.
_KNOWN_FIRST = ["정제수", "물", "워터", "water", "글리세린", "다이프로필렌글라이콜",
                "부틸렌글라이콜", "프로판다이올", "에탄올", "변성알코올"]
# 식물수·추출물이 1위인 제품도 흔하다(약모밀꽃/잎/줄기수 77%, 토마토수, 녹차수 …)
_PLAUSIBLE_FIRST = re.compile(r"(수|워터|추출물|오일|액|즙|발효물|여과물|글라이콜|글리세린|알코올)\s*(\(|$)")

# PDF 표 레이아웃이 `토너정제수`처럼 구성품 라벨과 첫 성분을 붙이는 경우만 제거한다.
# 성분명 목록을 기준으로 중간 위치를 찾지 않는다. 애매하면 라벨을 남기는 편이 무손실이다.
_LEADING_LABEL = re.compile(
    r"^\s*(?:"
    r"\[\s*(?P<bracket>전\s*성분|토너|로션|크림|앰플|세럼|에센스|클렌저|본품|구성품|[12]\s*제|step\s*\d+)\s*\]"
    r"|(?P<plain>전\s*성분|토너|로션|크림|앰플|세럼|에센스|클렌저|본품|구성품|[12]\s*제|step\s*\d+)\s*[:：-]?"
    r")\s*",
    re.I,
)
_LEADING_COLON_LABEL = re.compile(r"^\s*(?P<label>[^,\n:：]{1,80})\s*[:：]\s*")
_LEADING_VOLUME_LABEL = re.compile(
    r"^\s*(?P<label>[^,\n]{2,80}?\d+(?:\.\d+)?\s*(?:ml|g))\s+(?="
    r"정제수|물(?:\s|,|$)|워터|water|글리세린|다이프로필렌글라이콜|"
    r"부틸렌글라이콜|프로판다이올|에탄올|변성알코올)",
    re.I,
)


def split_components(s: str) -> list[tuple[str | None, str]]:
    """합쳐진 전성분을 구성품별로 나눈다. [(라벨, 전성분), ...]"""
    for rx in _COMPONENT_SPLITTERS:
        marks = list(rx.finditer(s))
        if len(marks) >= 2:
            out = []
            for i, m in enumerate(marks):
                end = marks[i + 1].start() if i + 1 < len(marks) else len(s)
                out.append((m.group(1).strip(), s[m.end():end].strip(" ,")))
            return [(lab, ing) for lab, ing in out if ing]
        if len(marks) == 1 and marks[0].start() <= 2:
            return [(marks[0].group(1).strip(), s[marks[0].end():].strip(" ,"))]
    return [(None, s)]


def strip_leading_label_with_evidence(s: str) -> tuple[str, str | None]:
    """화이트리스트 라벨이 문자열 맨 앞에 있을 때만 제거하고 근거를 돌려준다."""

    raw = (s or "").lstrip(" \"'“”‘’")
    match = _LEADING_LABEL.match(raw) or _LEADING_COLON_LABEL.match(raw) or _LEADING_VOLUME_LABEL.match(raw)
    if not match:
        return raw, None
    cleaned = raw[match.end():]
    if not cleaned.strip():
        return raw, None
    groups = match.groupdict()
    label = (groups.get("bracket") or groups.get("plain") or groups.get("label") or "").strip()
    return cleaned, label


def strip_leading_label(s: str) -> str:
    """`토너정제수`·`전성분정제수`처럼 확인된 라벨 접두사만 제거한다."""

    return strip_leading_label_with_evidence(s)[0]


def clean_ingredients_with_meta(s: str | None) -> tuple[str | None, list[str], dict[str, str]]:
    """전성분 문자열을 카탈로그에 바로 붙여넣을 수 있게 다듬는다.

    반환: (본품 전성분, 함께 실려 있던 다른 구성품 라벨들)

    ⚠️ 기획세트는 본품 외 구성품의 전성분까지 한 칸에 들어온다. 그대로 두면 **다른 제품의
    성분이 우리 등급 판정에 섞인다** — 순위 추정이 통째로 망가지므로 반드시 분리해야 한다.
    """
    if not s:
        return None, [], {}
    parts = split_components(s)
    primary_label = parts[0][0]
    body = parts[0][1]
    others = [lab for lab, _ in parts[1:] if lab]

    body = re.sub(r"\s*\*+", "", body)             # 원산지 각주 표시(*, **) 제거
    before_label = body
    body, removed_label = strip_leading_label_with_evidence(body)
    # ⚠️ 쉼표를 일괄 정규화하면 안 된다. `1,2-헥산다이올`·`1,000ppm` 의 쉼표는
    #    성분 구분자가 아니고, catalog_build.split_ingredients 는 "숫자 사이 쉼표"만
    #    예외로 둔다. 그래서 **쉼표 뒤가 숫자면 손대지 않는다.**
    body = re.sub(r"\s+,", ",", body)
    body = re.sub(r",(?![\s\d])", ", ", body)
    body = re.sub(r",\s*(?=,|$)", "", body)
    meta: dict[str, str] = {}
    removed_label = removed_label or primary_label
    if removed_label:
        meta = {
            "removed_label": removed_label,
            "before": before_label,
            "after": body,
        }
    return body.strip(" ,") or None, others, meta


def clean_ingredients(s: str | None) -> tuple[str | None, list[str]]:
    """기존 공개 계약을 유지하는 전성분 정리 함수."""

    cleaned, others, _ = clean_ingredients_with_meta(s)
    return cleaned, others


def strip_page_noise(text: str) -> str:
    """인쇄 머리말·꼬리말(날짜·URL·페이지번호)을 지운다."""
    out = []
    for line in text.split("\n"):
        if re.search(r"https?://|\d+/\d+$|오늘드림으로|^\d{2}\.\s*\d+\.\s*\d+\.", line.strip()):
            continue
        out.append(line)
    return "\n".join(out)


def extract_field(text: str, pattern: str) -> str | None:
    m = re.search(pattern + r"\s*(.*?)(?=" + _STOPS + r")", text, re.S)
    if not m:
        return None
    v = clean(m.group(1))
    v = v.lstrip("■ ").strip()
    return v or None


def parse_manufacturer(raw: str | None) -> str | None:
    """'화장품제조업자 : 한국콜마(주)/ 화장품책임판매업자 : 씨제이올리브영' → '한국콜마(주)/씨제이올리브영'.

    항목명 접두어는 어차피 컬럼 이름에 들어 있으므로 뺀다. **둘 다 남기는 것**이 중요한데,
    2단계 OEM/ODM 탐색에서 쓸 값은 제조업자 쪽이고 책임소재는 책임판매업자 쪽이다.
    """
    if not raw:
        return None
    s = raw.replace("■", "").strip()
    s = re.sub(r"(화장품)?(제조업자|책임판매업자|맞춤형화장품판매업자)\s*[:：]\s*", "", s)
    s = re.sub(r"\s*/\s*", " / ", s)
    return re.sub(r"\s+", " ", s).strip(" /") or None


def parse_volume(raw: str | None) -> tuple[str | None, str]:
    """'앰플: 100ml+60ml, 수딩크림: 30ml' → ('100+60', 원문).

    ⚠️ 우리 규칙: 본품 + **같은 제품** 리필만 합산하고, 다른 카테고리 사은품은 뺀다.
    그래서 첫 번째 용량 덩어리만 취한다. 여러 규격(50mL+25mL / 25ml 단품 ...)이 나열된
    상품은 자동 판정하지 않고 원문을 그대로 돌려 사람이 고르게 한다.
    """
    if not raw:
        return None, ""
    # 'A: 100ml+60ml, B: 30ml' 에서 첫 콜론 뒤 덩어리
    head = re.split(r"[,/]", raw)[0]
    nums = re.findall(r"(\d+(?:\.\d+)?)\s*(?:ml|mL|ML|g|G)", head)
    if not nums:
        return None, raw
    if len(re.findall(r"[/]", raw)) >= 2:   # 규격이 여러 개인 상품 → 사람이 판단
        return None, raw
    return "+".join(nums), raw


def _volume_tokens(text: str) -> list[float]:
    """`70ml*2ea` → [70,70] · `50+50mL` → [50,50] · `50ml` → [50]

    ⚠️ `50+50mL` 은 앞 숫자에 단위가 없다. 단위를 요구하면 절반을 놓친다(메디힐 실측).
    """
    text = re.sub(r"(\d+(?:\.\d+)?)\s*\+\s*(?=\d+(?:\.\d+)?\s*(?:ml|mL|ML|g|G))",
                  lambda m: f"{m.group(1)}ml+", text)
    out = []
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(?:ml|mL|ML|g|G)\s*(?:[*xX×]\s*(\d+))?", text):
        out += [float(m.group(1))] * int(m.group(2) or 1)
    return out


# 같은 제품을 N개 주는 표현. ⚠️ `3종`은 **종류 선택**이지 배수가 아니다(아렌시아 떡솝).
_MULTIPLIER = [
    (re.compile(r"트리플|1\s*\+\s*1\s*\+\s*1|3\s*입|3\s*ea", re.I), 3),
    (re.compile(r"더블|듀오|1\s*\+\s*1|2\s*입|2\s*ea|2\s*개", re.I), 2),
]
# 리필·추가분을 뜻하는 말. 이게 붙어 있으면 제품 유형 단어가 있어도 **같은 제품**으로 본다.
_REFILL_WORDS = re.compile(r"리필|추가|증정|더블|본품")


def parse_volume_from_name(name: str) -> tuple[str | None, str]:
    """제품명에서 **본품 용량**을 뽑는다. 고시표보다 이쪽이 안정적이다.

    규칙 ([본인] 검수 → 실측 교정, 2026-08-03):
      ① 괄호 **밖** 용량이 본품. 여러 개면(`50ml+50ml`, `50+50mL`) 전부 합산한다.
      ② `더블`·`1+1`·`2입`·`듀오` 같은 배수 표현이 있으면 본품을 그만큼 곱한다.
         ⚠️ `3종`은 종류 선택이라 배수가 아니다.
      ③ 괄호 **안**은 증정품이다. 다만 세 경우는 합산한다 —
           · 한글 설명이 없다 (`+70ml`, `+10ml*2ea`)
           · `리필`·`추가` 같은 말이 붙어 있다 (`+350ml 리필팩`)
           · 본품명에 그대로 들어 있는 3자 이상 이름 (`겔크림 플러스 20ml`)
         `크림 80ml (+ 토너 25ml)` 처럼 **다른 제품이면 뺀다.**
      ④ 괄호 안 첫 값이 본품 값과 같으면 그건 **구성 명세**다(`60ml 기획 (60ml+30ml)`).
         본품을 중복으로 세지 않는다.
    """
    outer = core_name(name)
    main = _volume_tokens(outer)
    if not main:
        # `달바 … 듀오 기획 (50ml+50ml)` 처럼 괄호 밖에 용량이 없는 표기.
        inner_all = [v for g in re.findall(r"[（(\[]([^）)\]]*)[）)\]]", name)
                     for v in _volume_tokens(g)]
        if inner_all:
            return "+".join(f"{v:g}" for v in inner_all), "괄호 안 구성 명세 사용"
        return None, "제품명에 용량 없음"

    # ⚠️ 배수 표현은 괄호 **밖**에서만 찾는다. 괄호 안 `클렌징폼 3g*3EA` 의 `*3` 을
    #    본품 배수로 오인하면 80 이 80+80+80 이 된다(실측).
    mult = 1
    for rx, n in _MULTIPLIER:
        if rx.search(outer):
            mult = n
            break

    outer_type = next((w for w in TYPE_WORDS if w in outer.replace(" ", "")), None)
    extra, dropped = [], []
    for inner in re.findall(r"[（(\[]([^）)\]]*)[）)\]]", name):
        chunks = [c for c in re.split(r"[+,·]", inner) if _volume_tokens(c)]
        vals = [v for c in chunks for v in _volume_tokens(c)]
        # ④ 구성 명세 — 괄호 안 첫 값이 본품과 같으면 본품을 다시 세지 않는다
        if vals and main and vals[0] == main[0] and len(vals) > 1:
            main, extra = [vals[0]], vals[1:]
            break
        for chunk in chunks:
            flat = chunk.replace(" ", "")
            words = re.sub(r"[\d.]+\s*(?:ml|mL|ML|g|G)?|[*xX×]|ea|EA", "", flat)
            words = re.sub(r"[^가-힣]", "", words)
            same = (not words) or _REFILL_WORDS.search(words) or (
                len(words) >= 3 and words in outer.replace(" ", ""))
            (extra if same else dropped).append(chunk.strip())
        extra = [v for c in extra for v in _volume_tokens(c)] if extra and isinstance(
            extra[0], str) else extra

    # `70ml(+70ml) 더블기획` — 배수 표현과 명시적 추가분이 **같은 사실**을 두 번 말한다.
    # 추가분이 있으면 그쪽을 믿고 배수는 적용하지 않는다.
    # 중복은 추가분이 **본품과 같은 용량**일 때만이다.
    #   `70ml(+70ml) 더블기획` → 추가 70 == 본품 70 → 같은 사실을 두 번 말한 것
    #   `50ml 1+1 기획 (+10ml)` → 추가 10 ≠ 본품 50 → 서로 다른 사실 → 둘 다 반영
    dup = bool(extra) and all(v == main[0] for v in extra)
    if len(main) == 1 and mult > 1 and not dup:
        main = main * mult
    elif mult > 1 and dup:
        note_mult = " (배수 표현과 추가분이 같은 사실 — 중복 계산 방지)"
    parts = main + extra
    note = "본품 " + "+".join(f"{v:g}" for v in main)
    note += locals().get("note_mult", "")
    if mult > 1 and not extra:
        note += f" (×{mult} 배수 표현)"
    if extra:
        note += " + 추가 " + "+".join(f"{v:g}" for v in extra)
    if dropped:
        note += " / 제외(다른 제품): " + ", ".join(dropped)
    return "+".join(f"{v:g}" for v in parts), note


def parse_price(text: str) -> dict:
    """1페이지 가격 블록. '50,000원 42%29,000원 (10ml당 1,813원)'"""
    head = strip_page_noise(text[:2500])
    out: dict = {}
    m = re.search(r"([\d,]+)\s*원\s*~?\s*\n?\s*(\d+)\s*%\s*([\d,]+)\s*원", head)
    if m:
        out["list_price_krw"] = int(m.group(1).replace(",", ""))
        out["discount_pct"] = int(m.group(2))
        out["price_krw"] = int(m.group(3).replace(",", ""))
    else:
        m2 = re.search(r"([\d,]+)\s*원", head)
        if m2:
            out["price_krw"] = int(m2.group(1).replace(",", ""))
    m3 = re.search(r"\(\s*(\d+)\s*ml당\s*([\d,]+)\s*원", head)
    if m3:
        out["site_per_unit"] = f"{m3.group(2).replace(',', '')}원/{m3.group(1)}ml"
    return out


def parse_url(text: str) -> str | None:
    m = re.search(r"(https://www\.oliveyoung\.co\.kr/store/goods/getGoodsDetail\.do\?goodsNo=[A-Z0-9]+)", text)
    return m.group(1) if m else None



# ---------------------------------------------------------------- 1페이지 헤더

# 제품명 키워드 → 카테고리. **순서가 중요하다** — '선세럼'이 serum으로 새지 않도록
# 선크림·스팟을 먼저 본다.
CATEGORY_HINTS = [
    ("sunscreen",   ["선크림", "선스틱", "선세럼", "선에센스", "선쿠션", "선블록", "선앰플",
                     "썬스크린", "선스크린", "자외선차단", "톤업선", "spf"]),
    ("spot",        ["스팟", "트러블패치", "여드름패치", "스팟케어"]),
    ("cleanser",    ["클렌징폼", "폼클렌", "클렌저", "클렌징젤", "클렌징오일", "클렌징워터",
                     "페이셜폼", "페이셜워시", "세안", "버블폼", "팩폼", "워시", "솝", "비누",
                     "무쌍", "무싼", "젤무쌍", "클렌징"]),
    # ⚠️ '스킨' 단독을 넣으면 `올인원 스킨밀크`·`스킨로션`이 토너로 간다([본인] 검수).
    ("toner",       ["토너", "스킨토너", "패드", "엑스폴리언트", "필링액"]),
    ("serum",       ["세럼", "앰플", "에센스", "부스터", "컨센트레이트", "드롭", "%"]),
    # 올인원(스킨+로션 겸용)은 실질이 로션·에멀전이라 moisturizer 로 둔다
    ("moisturizer", ["크림", "로션", "모이스처", "수분젤", "밤", "올인원", "에멀전", "밀크"]),
]

# 제품명 → 제형. ⚠️ **추정**이며 사람이 확인해야 한다(notes 에 표시).
FORM_HINTS = [
    # ⚠️ 젤크림·겔크림은 실제 제형이 젤이다. '크림제'보다 **먼저** 걸러야 한다.
    ("젤제",   ["젤크림", "겔크림", "수분젤", "젤타입"]),
    ("스틱",   ["스틱"]),
    ("밤",     ["밤 ", "밤,", "밤(", "balm"]),
    ("패드",   ["패드", "토너패드"]),
    ("파우더", ["파우더", "가루"]),
    ("오일",   ["오일", "클렌징오일"]),
    ("폼",     ["폼", "무스", "버블", "워시", "솝", "비누"]),
    ("크림제", ["크림", "선크림", "밤 b5", "겔크림"]),
    ("로션제", ["로션", "에멀전", "밀크", "올인원"]),
    ("젤제",   ["젤", "겔"]),
    ("액제",   ["토너", "스킨", "앰플", "세럼", "에센스", "미스트", "액", "워터", "드롭"]),
]


def guess_form(name: str, category: str | None) -> str | None:
    n = " " + core_name(name).lower() + " "
    for form, words in FORM_HINTS:
        if any(w in n for w in words):
            return form
    # 이름에 단서가 없으면 카테고리 기본값
    return {"cleanser": "폼", "toner": "액제", "serum": "액제",
            "moisturizer": "크림제", "sunscreen": "크림제", "spot": "액제"}.get(category or "")


# 제품 유형 단어. 증정품이 본품과 다른 제품인지 가르는 데 쓴다.
TYPE_WORDS = ["클렌저", "클렌징", "폼", "겔크림", "젤크림", "크림", "토너", "세럼", "앰플",
              "에센스", "로션", "패드", "미스트", "젤", "겔", "밤", "스틱", "오일",
              "마스크", "팩", "밀크", "스킨"]


def core_name(name: str) -> str:
    """괄호 안 증정품 문구를 걷어낸 **본품 이름**.

    ⚠️ 이걸 안 하면 판정이 통째로 틀어진다(2026-08-03 [본인] 검수에서 17건 적발) —
    `토리든 … 세럼 50ml 기획 (+ 멀티 패드 10매)` 가 '패드'로,
    `에스트라 … 크림 80ml 기획 (+ 토너 25ml + 클렌징폼 3g)` 가 '클렌징폼'으로 갔다.
    """
    return re.sub(r"[（(\[][^）)\]]*[）)\]]", " ", name)


# ⚠️ 우리 서비스는 **얼굴** 사진으로 트러블을 본다. 바디·헤어 제품은 스코프 밖이다.
#    AHA 성분으로 검색하면 바디 스크럽·샤워젤이 대량으로 딸려 온다(2026-08-03 실측 21건 중 8건).
OUT_OF_SCOPE = [
    ("바디", re.compile(r"바디|body|샤워|바스|스크럽워시|핸드|풋크림")),
    ("헤어", re.compile(r"샴푸|트리트먼트|헤어|두피")),
    ("마스크시트", re.compile(r"마스크\s*팩|시트\s*마스크|마스크\s*\d+\s*매|뽑아쓰는")),
]


def out_of_scope(name: str) -> str | None:
    for label, rx in OUT_OF_SCOPE:
        if rx.search(name):
            return label
    return None


def guess_category(name: str) -> str | None:
    n = core_name(name).replace(" ", "").lower()
    for cat, words in CATEGORY_HINTS:
        if any(w in n for w in words):
            return cat
    return None


# 제품명에 농도가 박힌 제품이 흔하다 — `8% 아하 젤`, `나이아신아마이드 10% + 징크 1%`.
# 순위 추정보다 훨씬 정확한 근거라 놓치면 아깝다.
_PCT_KEYS = [("aha", r"아하|AHA|글라이콜릭|락틱|만델릭"),
             ("niacinamide", r"나이아신아마이드|나이아신"),
             ("salicylic_acid", r"바하|BHA|살리실릭")]


def declared_pct_from_name(name: str) -> str | None:
    """`폴라초이스 스킨 퍼펙팅 8% 아하 젤` → `aha=8.0%:active`"""
    out = []
    for key, word in _PCT_KEYS:
        m = (re.search(rf"(\d+(?:\.\d+)?)\s*%\s*(?:{word})", name, re.I)
             or re.search(rf"(?:{word})\s*(\d+(?:\.\d+)?)\s*%", name, re.I))
        if m:
            out.append(f"{key}={float(m.group(1)):g}%:active")
    return ";".join(out) or None


def parse_header(text: str) -> dict:
    """1페이지 상단 — 제품명·브랜드·조사일.

    브랜드는 **가격 첫 줄 바로 앞 줄**에 있다(올리브영 레이아웃). 제품명은 첫 줄이며
    파일명보다 정확하다(파일명에는 ' _ 올리브영' 같은 꼬리가 붙는다).
    """
    lines = [l.strip() for l in strip_page_noise(text[:2500]).split("\n") if l.strip()]
    out: dict = {}

    def tidy(s: str) -> str:
        """제품명·브랜드용 가벼운 정리. clean()은 한글 사이 공백까지 지워서 못 쓴다."""
        s = re.sub(r"\s+", " ", s).strip()
        s = re.sub(r"^\[[^\]]*\]\s*", "", s)   # [8월올영픽/3일진정세럼] 같은 프로모션 태그 제거
        return s.strip()

    # 브랜드는 가격 첫 줄 바로 앞. 제품명은 그 위쪽에서 **브랜드명을 포함한 가장 긴 줄**.
    # 1페이지 맨 위에 배너 문구('올영의 NEW 웰니스 플랫폼')가 끼는 경우가 있어
    # lines[0] 을 그냥 쓰면 제품 5건이 전부 같은 이름이 된다(실측).
    noise = re.compile(r"^올영의|명이\s*보고|쿠폰|오늘드림|BEST|리뷰|^\d+:\d+|^오특")
    brand_i = None
    for i, l in enumerate(lines):
        if re.fullmatch(r"[\d,]+\s*원\s*~?", l) and i > 0:
            out["brand"] = tidy(lines[i - 1])
            brand_i = i - 1
            break
    cands = [l for l in lines[:brand_i] if not noise.search(l)] if brand_i else []
    if cands:
        brand = out.get("brand", "")
        with_brand = [c for c in cands if brand and brand.replace(" ", "") in c.replace(" ", "")]
        out["name"] = tidy(max(with_brand or cands, key=len))
    elif lines:
        out["name"] = tidy(lines[0])
    m = re.search(r"(\d{2})\.\s*(\d{1,2})\.\s*(\d{1,2})\.", text[:3000])
    if m:
        y, mo, d = int(m.group(1)) + 2000, int(m.group(2)), int(m.group(3))
        out["collected_at"] = f"{y:04d}-{mo:02d}-{d:02d}"
    g = re.search(r"goodsNo=([A-Z0-9]+)", text)
    if g:
        out["_goods_no"] = g.group(1)
    return out


def quality_flags(rec: dict) -> list[str]:
    """자동 추출을 그대로 믿으면 안 되는 신호들.

    표 파싱은 페이지 레이아웃에 의존하므로, 사이트나 상품에 따라 조용히 어긋날 수 있다.
    **조용한 실패가 가장 위험**하므로 의심스러우면 소리를 낸다.
    """
    f = []
    ing = rec.get("full_ingredients") or ""
    items = [x.strip() for x in re.split(r",(?!\d)", ing) if x.strip()]
    if not ing:
        f.append("전성분 추출 실패 — 직접 복사 필요")
    else:
        if len(ing) > 120 and ing.count(",") < 3:
            f.append("⛔ 전성분에 구분자가 없습니다 — 원문에 쉼표가 없어 파싱 불가. 직접 입력 필요")
        elif len(items) < 5:
            f.append(f"전성분이 {len(items)}종뿐 — 표가 잘렸을 수 있음")
        head = items[0] if items else ""
        known = any(head.replace(" ", "").lower().startswith(k) for k in _KNOWN_FIRST + ["아쿠아"])
        if head and not known and not _PLAUSIBLE_FIRST.search(head):
            f.append(f"첫 성분이 '{head[:16]}' — 앞이 잘렸는지 확인")
        long_tokens = [x for x in items if len(x) > 45]
        if long_tokens:
            f.append(f"비정상적으로 긴 성분명 {len(long_tokens)}개 — 구분자 파싱 확인")
    if rec.get("_out_of_scope"):
        f.append(f"⛔ 스코프 밖 추정({rec['_out_of_scope']}) — 얼굴용이 아니면 excluded.txt 로")
    if rec.get("_other_components"):
        f.append("기획세트 — 본품만 남기고 분리함(" + ", ".join(rec["_other_components"][:3]) + ")")
    if rec.get("_leading_label_cleanup"):
        event = rec["_leading_label_cleanup"]
        before = str(event.get("before") or "")[:40]
        after = str(event.get("after") or "")[:40]
        f.append(
            f"전성분 선두 라벨 '{event.get('removed_label')}' 제거 — 원문 `{before}` → `{after}`; 축약 여부 확인"
        )
    if not rec.get("manufacturer"):
        f.append("제조사 추출 실패")
    if not rec.get("volume_ml"):
        f.append("용량 자동 판정 불가 — 규격을 직접 골라주세요")
    elif rec.get("_volume_conflict"):
        f.append("용량: " + rec["_volume_conflict"])
    if not rec.get("price_krw"):
        f.append("가격 추출 실패")
    if not rec.get("category"):
        f.append("카테고리를 제품명에서 추정하지 못함")
    if rec.get("_name_from_filename"):
        f.append("제품명을 1페이지에서 읽지 못해 파일명을 썼습니다 — 확인 필요")
    return f


def extract(path: Path) -> dict:
    text, npages = read_pdf_text(path)
    body = strip_page_noise(text)

    rec: dict = {"_file": path.name, "_pages": npages,
                 "_size_mb": round(path.stat().st_size / 1e6, 2)}
    for key, pat in FIELD_PATTERNS.items():
        v = extract_field(body, pat)
        if v:
            rec[key] = v

    rec["_full_ingredients_raw"] = rec.get("full_ingredients")
    (
        rec["full_ingredients"],
        rec["_other_components"],
        rec["_leading_label_cleanup"],
    ) = clean_ingredients_with_meta(rec.get("full_ingredients"))
    rec["manufacturer"] = parse_manufacturer(rec.pop("manufacturer_raw", None))
    vol_gosi, vol_raw = parse_volume(rec.get("volume_raw"))
    rec.update(parse_price(text))
    rec["source_url"] = parse_url(text)

    rec.update(parse_header(text))
    if not rec.get("name"):
        # 1페이지 파싱 실패 → 파일명으로 폴백. 파일명이 `3.pdf` 같은 숫자면 이름이 없는
        # 것과 같으므로 조용히 넘기지 않고 플래그를 남긴다.
        fallback = unicodedata.normalize(
            "NFC", re.sub(r"\s*_\s*올리브영\.pdf$", "", path.stem)).strip()
        rec["name"] = fallback
        rec["_name_from_filename"] = True

    rec["category"] = guess_category(rec["name"])
    rec["form"] = guess_form(rec["name"], rec["category"])
    rec["declared_pct"] = declared_pct_from_name(rec["name"])

    # ⭐ 용량은 **제품명 우선**. 고시표는 증정품까지 뭉뚱그려 적는 경우가 많아
    #    `80ML(내장증정 : 토너25ml + 클렌징폼3g*3)` 같은 표기에서 본품을 놓친다.
    vol_name, vol_note = parse_volume_from_name(rec["name"])
    rec["volume_ml"] = vol_name or vol_gosi
    rec["_volume_note"] = vol_note
    if rec["volume_ml"] is None and vol_raw:
        rec["_volume_needs_review"] = vol_raw
    elif vol_name and vol_gosi and vol_name != vol_gosi:
        rec["_volume_conflict"] = f"제품명 {vol_name} vs 고시표 {vol_gosi} (원문: {vol_raw})"
    rec["source_type"] = "market"
    rec["source_snapshot"] = path.name
    rec["verified_by_owner"] = "false"   # ⚠️ 자동 채움은 절대 검증이 아니다
    if rec.get("_goods_no"):
        brand = re.sub(r"[^가-힣A-Za-z0-9]", "", rec.get("brand") or "")
        rec["product_id"] = f"{brand or 'ITEM'}-{rec['_goods_no'][-6:]}"
    rec["_out_of_scope"] = out_of_scope(rec["name"])
    rec["_flags"] = quality_flags(rec)
    return rec


def report(recs: list[dict]) -> str:
    lines = ["# 스냅샷 추출 결과", "",
             "> `python -m tools.extract_snapshot` 자동 생성 · **초안입니다**",
             "> 카테고리·제형·표시 클레임은 상세페이지가 이미지라 못 읽습니다 — 사람이 채웁니다.",
             "> ⚠️ 전성분은 반드시 눈으로 한 번 대조하세요(표 파싱은 레이아웃에 의존).", ""]
    for r in recs:
        lines += [f"## {r['name']}", "",
                  f"- 파일 `{r['_file']}` · {r['_pages']}p · {r['_size_mb']}MB", ""]
        rows = [
            ("manufacturer", r.get("manufacturer")),
            ("volume_ml", r.get("volume_ml") or f"⚠️ 확인 필요 — 원문: {r.get('_volume_needs_review')}"),
            ("price_krw", r.get("price_krw")),
            ("(정가)", r.get("list_price_krw")),
            ("(할인율)", f"{r['discount_pct']}%" if "discount_pct" in r else None),
            ("(사이트 단가)", r.get("site_per_unit")),
            ("source_url", r.get("source_url")),
            ("사용기한", r.get("expiry_raw")),
            ("주요 사양", r.get("spec_raw")),
        ]
        lines.append("| 필드 | 값 |")
        lines.append("|---|---|")
        for k, v in rows:
            if v not in (None, ""):
                lines.append(f"| `{k}` | {v} |")
        lines.append("")
        ing = r.get("full_ingredients")
        if ing:
            n = len([x for x in ing.split(",") if x.strip()])
            lines += [f"**전성분** ({n}종 추정) — 아래를 그대로 복사해 엑셀에 붙여넣으세요", "",
                      "```", ing, "```", ""]
        else:
            lines += ["⚠️ **전성분을 찾지 못했습니다.** 상세페이지에서 직접 복사하세요.", ""]
    return "\n".join(lines)



def stable_filename(rec: dict) -> str | None:
    """내용에서 뽑은 안정적인 파일명. ASCII만 써서 인코딩·공백 문제를 원천 차단한다.

    저장은 `1.pdf` 처럼 아무렇게나 하시고, 이 함수가 `oy-200646.pdf` 로 바꿔준다.
    순번은 나중에 순서가 바뀌면 의미가 어긋나지만 goodsNo 는 상품에 고정이라 안 흔들린다.
    """
    gno = rec.get("_goods_no")
    if not gno:
        return None
    return f"oy-{gno[-6:]}.pdf"


def rename_snapshots(recs: list[dict]) -> list[tuple[str, str]]:
    """추출 결과를 바탕으로 스냅샷 파일명을 정리한다. 이미 맞으면 건드리지 않는다."""
    done = []
    for rec in recs:
        new = stable_filename(rec)
        if not new:
            continue
        old_path = SNAP / rec["_file"]
        new_path = SNAP / new
        if old_path.name == new or not old_path.exists():
            continue
        if new_path.exists():          # 같은 상품을 두 번 찍은 경우 — 덮어쓰지 않는다
            continue
        old_path.rename(new_path)
        txt = old_path.with_suffix(".txt")
        if txt.exists():
            txt.rename(new_path.with_suffix(".txt"))
        rec["_file"] = new
        rec["source_snapshot"] = new
        done.append((old_path.name, new))
    return done


def load_excluded() -> set[str]:
    """`data/snapshots/excluded.txt` — 스코프 밖 상품 목록.

    틴티드 선크림·커버크림처럼 **색조(메이크업)** 제품은 스킨케어 스코프가 아니다.
    지우면 다시 들어오도록 파일로 관리해 이유가 남게 한다.
    """
    f = SNAP / "excluded.txt"
    if not f.exists():
        return set()
    out = set()
    for line in f.read_text("utf-8").splitlines():
        token = line.split("#")[0].strip()
        if token:
            out.add(token.replace(".pdf", ""))
    return out


# ---------------------------------------------------------------- 중복 제품

def dedupe_by_ingredients(recs: list[dict]) -> tuple[list[dict], list[list[dict]]]:
    """전성분이 같으면 같은 제품으로 본다.

    같은 제품이 **기획 구성·세일가만 달리해서** 여러 상품번호로 팔린다(실측 5그룹).
    goodsNo 로는 못 잡고 전성분으로만 잡힌다.

    대표는 **원/ml 가 가장 싼 구성**을 고른다 — price_tier 의 목적이 순응도(지속 구매
    가능성)이고, 소비자는 같은 제품이면 유리한 구성을 사기 때문.
    """
    groups: dict[str, list[dict]] = {}
    singles = []
    for r in recs:
        ing = (r.get("full_ingredients") or "").replace(" ", "")
        if len(ing) < 80:
            singles.append(r)
            continue
        groups.setdefault(ing, []).append(r)

    kept, dup_groups = list(singles), []
    for members in groups.values():
        if len(members) == 1:
            kept.append(members[0])
            continue

        def per_ml(r):
            total, _, _ = parse_volume_expr(r.get("volume_ml"))
            price = r.get("price_krw")
            return price / total if (total and price) else float("inf")

        # ⚠️ tie-break 필수. 원/ml 가 같으면 정렬이 불안정해져 실행할 때마다 대표가 바뀌고,
        #    그러면 엑셀에 형제가 새 행으로 또 들어간다(2026-08-03 실제 발생).
        members.sort(key=lambda r: (per_ml(r), r["_file"]))
        best = members[0]
        best["_sibling_goods"] = [_goods_no(m.get("source_url")) for m in members[1:]]
        best.setdefault("_flags", []).append(
            f"동일 전성분 {len(members)}건 중 원/ml 최저 구성 선택 "
            f"(제외: {', '.join(m['_file'] for m in members[1:])})")
        kept.append(best)
        dup_groups.append(members)
    return kept, dup_groups


def parse_volume_expr(expr) -> tuple[float | None, float | None, list[float]]:
    """`100+60` → (160, 100, [100, 60]). catalog_build 와 같은 규칙."""
    s = str(expr or "").strip()
    if not s:
        return None, None, []
    parts = []
    for chunk in s.split("+"):
        try:
            parts.append(float(chunk.strip()))
        except ValueError:
            return None, None, []
    return (sum(parts), parts[0], parts) if parts else (None, None, [])


# ---------------------------------------------------------------- 엑셀 반영

AUTO_FIELDS = ["product_id", "brand", "name", "manufacturer", "category", "form",
               "declared_pct",
               "volume_ml", "price_krw", "full_ingredients",
               "source_type", "source_url", "source_snapshot",
               "collected_at", "verified_by_owner"]

# 자동으로 채울 수 없는 칸. 상세페이지의 해당 정보가 전부 **이미지**라 텍스트가 없다.
MANUAL_FIELDS = {
    "label_claims": "표시 클레임 — 저자극테스트/논코메도제닉 등. 상세페이지가 이미지라 자동 추출이 안 됩니다",
}
REVIEW_FILL = "FFF2CC"    # 확인이 필요한 칸
AUTO_FILL = "E8F5E9"      # 자동으로 채운 칸


def _goods_no(*vals) -> str | None:
    for v in vals:
        m = re.search(r"goodsNo=([A-Z0-9]+)", str(v or ""))
        if m:
            return m.group(1)
    return None


def _load_auto_prev_ledger(path: Path, *, required: bool) -> list[dict]:
    """사람 편집 보호 원장을 읽는다. refresh에서는 누락·손상을 빈 값으로 대체하지 않는다."""
    if not path.is_file():
        if required:
            raise FileNotFoundError(
                "사람 편집 보호 원장이 없어 --refresh를 중단합니다. "
                f"추적 원장을 복구하거나 명시적 마이그레이션을 실행하세요: {path}"
            )
        return []
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"사람 편집 보호 원장을 읽을 수 없어 중단합니다: {path}") from exc
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ValueError(f"사람 편집 보호 원장은 객체 배열이어야 합니다: {path}")
    return value


def migrate_auto_prev_ledger(
    legacy_path: Path = LEGACY_AUTO_PREV,
    ledger_path: Path = AUTO_PREV_LEDGER,
) -> Path:
    """전환기에만 쓰는 명시적 1회 복사. refresh 경로에는 자동 폴백이 없다."""
    if ledger_path.exists():
        _load_auto_prev_ledger(ledger_path, required=True)
        return ledger_path
    legacy = _load_auto_prev_ledger(legacy_path, required=True)
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = ledger_path.with_suffix(ledger_path.suffix + ".tmp")
    temporary.write_text(json.dumps(legacy, ensure_ascii=False, indent=1), encoding="utf-8")
    temporary.replace(ledger_path)
    return ledger_path


def _merge_auto_prev(existing: list[dict], recs: list[dict]) -> list[dict]:
    """부분 추출도 다른 제품의 provenance를 지우지 않도록 식별자 기준으로 병합한다."""
    merged = [dict(item) for item in existing]
    positions: dict[str, int] = {}
    for index, item in enumerate(merged):
        for token in (
            item.get("source_snapshot"),
            _goods_no(item.get("source_url"), item.get("source_snapshot")),
        ):
            if token:
                positions[str(token)] = index
    for rec in recs:
        clean_rec = {key: value for key, value in rec.items() if not key.startswith("_")}
        tokens = (
            clean_rec.get("source_snapshot"),
            _goods_no(clean_rec.get("source_url"), clean_rec.get("source_snapshot")),
        )
        found = next((positions[str(token)] for token in tokens if token and str(token) in positions), None)
        if found is None:
            found = len(merged)
            merged.append(clean_rec)
        else:
            merged[found] = clean_rec
        for token in tokens:
            if token:
                positions[str(token)] = found
    return merged


def _write_auto_prev_ledger(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8")
    temporary.replace(path)


def write_to_excel(
    recs: list[dict],
    target: Path,
    refresh: bool = False,
    *,
    ledger_path: Path = AUTO_PREV_LEDGER,
):
    """추출 결과를 「제품입력」 시트에 반영한다.

    ⚠️ **사람이 넣은 값을 절대 덮어쓰지 않는다.** 같은 상품(goodsNo 또는 스냅샷 파일명)이
    이미 있으면 **빈 칸만 채우고**(보강), 값이 있는 칸은 손대지 않는다. 자동 추출이 사람의
    판단을 덮는 것이 이 파이프라인에서 가장 위험한 실패다.
    """
    from openpyxl import load_workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Font, PatternFill

    # 직전 자동 추출 결과 — "사람이 고친 값"과 "자동값"을 구분하는 기준이 된다.
    prev_records = _load_auto_prev_ledger(ledger_path, required=refresh)
    prev_auto: dict[str, dict] = {}
    for item in prev_records:
        for token in (
            item.get("source_snapshot"),
            _goods_no(item.get("source_url"), item.get("source_snapshot")),
        ):
            if token:
                prev_auto[str(token)] = item
    protected: list[str] = []

    wb = load_workbook(target)
    ws = wb["제품입력"]
    keys = {ws.cell(2, c).value: c for c in range(1, ws.max_column + 1)}
    auto_fill = PatternFill("solid", fgColor=AUTO_FILL)
    review_fill = PatternFill("solid", fgColor=REVIEW_FILL)

    index: dict[str, int] = {}
    next_row = 4
    for r in range(4, ws.max_row + 1):
        snap = ws.cell(r, keys["source_snapshot"]).value
        url = ws.cell(r, keys["source_url"]).value
        pid = ws.cell(r, keys["product_id"]).value
        for token in (_goods_no(url, snap), str(snap) if snap else None):
            if token:
                index[token] = r
        if pid or snap or url:
            next_row = r + 1

    def mark_manual(row: int, rec: dict):
        # ⚠️ **셀마다 코멘트를 붙이지 않는다.** 105행 × 1개만 돼도 VML 이 99KB 가 되고
        #    맥 엑셀이 눈에 띄게 버벅인다(실측). 설명은 헤더 코멘트와 「작성 안내」 시트에
        #    이미 있으므로, 여기서는 **배경색으로만** "확인 필요"를 표시한다.
        for f in MANUAL_FIELDS:
            c = ws.cell(row, keys[f])
            if c.value in (None, ""):
                c.fill = review_fill
        for f in ("category", "volume_ml"):
            c = ws.cell(row, keys[f])
            if c.value in (None, ""):
                c.fill = review_fill
        # 용량은 "어느 규격인지"라는 고유 정보가 있어 코멘트를 남긴다(대상이 13건뿐).
        vc = ws.cell(row, keys["volume_ml"])
        if rec.get("_volume_needs_review") and vc.value in (None, "") and vc.comment is None:
            vc.comment = Comment(
                "규격이 여러 개입니다. 조사하신 것을 골라 `50+25` 형태로:\n\n"
                + rec["_volume_needs_review"], "extract_snapshot")

    def notes_for(rec: dict) -> str:
        n = []
        guessed = [f"{k}={rec[k]}" for k in ("category", "form") if rec.get(k)]
        if guessed:
            n.append("제품명 기반 **추정**: " + ", ".join(guessed))
        n += rec.get("_flags", [])
        if rec.get("list_price_krw"):
            n.append(f"정가 {rec['list_price_krw']:,}원 · {rec.get('discount_pct')}% 할인")
        return " / ".join(n)

    # ⛔ 2026-08-03 사고 — `full_ingredients`·`volume_ml` 을 여기 넣었다가 [본인]이 손으로
    #    고쳐놓은 값을 자동값으로 덮어썼다(전성분 3건 소실). **되돌릴 수 없었다.**
    #    두 칸은 "자동 산출"처럼 보이지만 **사람이 가장 많이 손보는 칸**이다 —
    #    파싱이 실패한 전성분을 직접 채우고, 여러 규격 중 어느 걸 조사했는지 고른다.
    #    → 갱신 대상에서 영구 제외. 빈 칸 채우기(보강)로만 들어간다.
    REFRESHABLE = ["name", "brand", "manufacturer", "category", "form",
                   "price_krw", "source_url", "source_snapshot"]
    NEVER_REFRESH = ["full_ingredients", "volume_ml", "label_claims", "declared_pct",
                     "ph_declared", "ph_measured", "owner_override",
                     "verified_by_owner", "notes"]
    added = enriched = untouched = refreshed = 0
    changes: list[str] = []
    for rec in recs:
        token = _goods_no(rec.get("source_url"), rec.get("source_snapshot")) or rec.get("source_snapshot")
        row = index.get(token) if token else None
        if row is None:
            # 같은 제품의 다른 구성(형제)이 이미 들어가 있으면 그 행을 쓴다.
            for sib in rec.get("_sibling_goods") or []:
                if sib and sib in index:
                    row = index[sib]
                    break

        if row and refresh:
            hit = 0
            prev = {}
            for previous_token in (
                rec.get("source_snapshot"),
                _goods_no(rec.get("source_url"), rec.get("source_snapshot")),
            ):
                if previous_token and str(previous_token) in prev_auto:
                    prev = prev_auto[str(previous_token)]
                    break
            for f in REFRESHABLE:
                v = rec.get(f)
                c = ws.cell(row, keys[f])
                if v in (None, "") or str(c.value) == str(v):
                    continue
                # ⭐ 사람 편집 보호: 현재 엑셀 값이 **직전 자동값과 다르면** 사람이 고친 것이다.
                #    자동값끼리의 차이일 때만 갱신한다.
                if f in prev and c.value not in (None, "") and str(c.value) != str(prev[f]):
                    protected.append(f"  {row:>4} {str(ws.cell(row, keys['name']).value)[:30]:<32} "
                                     f"{f:<14} 직접 고치신 값이라 그대로 둡니다: {str(c.value)[:40]}")
                    continue
                changes.append(f"  {row:>4} {str(ws.cell(row, keys['name']).value)[:34]:<36} "
                               f"{f:<17} {str(c.value)[:22]:<24} → {str(v)[:30]}")
                c.value = v
                c.font = Font("Arial", 10)
                c.fill = auto_fill
                hit += 1
            mark_manual(row, rec)
            refreshed += bool(hit)
            continue

        if row:   # 이미 있는 상품 → 빈 칸만 보강
            filled = 0
            for f in AUTO_FIELDS:
                if f in ("product_id", "verified_by_owner"):
                    continue          # 사람이 정한 ID·검증 상태는 건드리지 않는다
                v = rec.get(f)
                c = ws.cell(row, keys[f])
                # ⚠️ source_snapshot 만은 값이 있어도 갱신한다. 이건 사람의 판단이 아니라
                #    **파일 포인터**라서, --rename 으로 파일명이 바뀌면 옛 값은 깨진 링크다.
                #    깨진 포인터를 남기는 쪽이 덮어쓰는 쪽보다 나쁘다.
                if f == "source_snapshot" and v and c.value != v:
                    c.value = v
                    c.font = Font("Arial", 10)
                    c.fill = auto_fill
                    filled += 1
                    continue
                if v not in (None, "") and c.value in (None, ""):
                    c.value = v
                    c.font = Font("Arial", 10)
                    c.fill = auto_fill
                    filled += 1
            mark_manual(row, rec)
            if filled:
                enriched += 1
            else:
                untouched += 1
            continue

        for f in AUTO_FIELDS:            # 새 행
            v = rec.get(f)
            if v in (None, ""):
                continue
            c = ws.cell(next_row, keys[f], v)
            c.font = Font("Arial", 10)
            c.fill = auto_fill
        mark_manual(next_row, rec)
        note = notes_for(rec)
        if note:
            ws.cell(next_row, keys["notes"], note).font = Font("Arial", 10)
        index[token] = next_row
        next_row += 1
        added += 1

    wb.save(target)
    _write_auto_prev_ledger(ledger_path, _merge_auto_prev(prev_records, recs))
    if protected:
        print("\n🛡  직접 고치신 값이라 건드리지 않은 칸:")
        print("\n".join(protected))
    if changes:
        print("\n갱신 내역:")
        print("\n".join(changes))
    return added, enriched, untouched, refreshed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", help="특정 PDF만")
    ap.add_argument("--write-text", action="store_true",
                    help="추출 텍스트를 .txt 로도 저장(PDF를 지워도 근거가 남는다)")
    ap.add_argument("--outdir", default=str(ROOT / "build"))
    ap.add_argument("--rename", action="store_true",
                    help="스냅샷 파일명을 내용 기반 안정 이름(oy-200646.pdf)으로 정리")
    ap.add_argument("--refresh", action="store_true",
                    help="이미 있는 행의 **자동 산출 필드**를 최신 추출값으로 갱신 "
                         "(사람이 넣는 칸 — 표시 클레임·pH·농도·검증 — 은 건드리지 않음)")
    ap.add_argument("--to-excel", action="store_true",
                    help="추출 결과를 data/제품카탈로그_입력.xlsx 「제품입력」 시트에 행으로 추가")
    ap.add_argument(
        "--migrate-auto-prev-ledger",
        action="store_true",
        help="전환기에 build/auto_prev.json을 추적 원장으로 명시적으로 1회 복사하고 종료",
    )
    args = ap.parse_args()

    if args.migrate_auto_prev_ledger:
        migrated = migrate_auto_prev_ledger()
        print(f"auto_prev 원장 확인: {migrated}")
        return

    files = ([SNAP / args.file] if args.file
             else sorted(p for p in SNAP.iterdir() if p.suffix.lower() == ".pdf"))
    if not files:
        print(f"{SNAP} 에 PDF가 없습니다"); return

    excluded = load_excluded()
    recs = []
    seen_goods: dict[str, str] = {}
    n_excluded = 0
    for p in files:
        rec = extract(p)
        gno_raw = rec.get("_goods_no") or ""
        if p.stem in excluded or (gno_raw and f"oy-{gno_raw[-6:]}" in excluded):
            n_excluded += 1
            continue
        rec["_text"] = strip_page_noise(read_pdf_text(p)[0]) if args.write_text else None
        gno = rec.get("_goods_no")
        if gno and gno in seen_goods:
            # 같은 상품을 두 번 찍으면 엑셀의 스냅샷 포인터가 둘 사이를 오간다.
            print(f"  ⚠️ 같은 상품의 스냅샷이 둘입니다 — {seen_goods[gno]} / {p.name} (하나만 남기세요)")
        elif gno:
            seen_goods[gno] = p.name
        recs.append(rec)

    if args.rename:
        for old, new in rename_snapshots(recs):
            print(f"  이름 변경: {old}  →  {new}")

    if n_excluded:
        print(f"  excluded.txt 로 {n_excluded}건 제외")
    recs, dup_groups = dedupe_by_ingredients(recs)
    if dup_groups:
        print(f"\n같은 제품(전성분 동일)이 {len(dup_groups)}그룹 있습니다 — 원/ml 최저 구성만 남깁니다:")
        for g in dup_groups:
            for i, m in enumerate(g):
                t, _, _ = parse_volume_expr(m.get("volume_ml"))
                unit = f"{m['price_krw']/t:.0f}원/ml" if (t and m.get("price_krw")) else "단가불명"
                print(f"   {'✅' if i == 0 else '  '} {m['_file']:<12} {m['name'][:36]:<38} {unit}")
        print()

    if args.write_text:
        for rec in recs:
            if rec.get("_text"):
                (SNAP / (Path(rec["_file"]).stem + ".txt")).write_text(rec["_text"], "utf-8")
    for rec in recs:
        rec.pop("_text", None)

    out = Path(args.outdir); out.mkdir(parents=True, exist_ok=True)
    (out / "snapshot_extract.md").write_text(report(recs), "utf-8")
    (out / "snapshot_extract.json").write_text(
        json.dumps(recs, ensure_ascii=False, indent=2), "utf-8")

    total = sum(r["_size_mb"] for r in recs)
    print(f"{len(recs)}건 추출 · PDF 합계 {total:.1f}MB")
    for r in recs:
        ing = r.get("full_ingredients")
        print(f"  · {r['name'][:34]:<36} 성분 {'✅' if ing else '❌'} "
              f"제조사 {'✅' if r.get('manufacturer') else '❌'} "
              f"용량 {r.get('volume_ml') or '⚠️'} 가격 {r.get('price_krw') or '❌'}")
    print(f"→ {out / 'snapshot_extract.md'}")

    if args.to_excel:
        target = ROOT / "data" / "제품카탈로그_입력.xlsx"
        added, enriched, untouched, refreshed = write_to_excel(recs, target, args.refresh)
        parts = [f"{added}행 추가"]
        if refreshed:
            parts.append(f"{refreshed}행 갱신")
        if enriched:
            parts.append(f"{enriched}행 빈 칸 보강")
        if untouched:
            parts.append(f"{untouched}행은 이미 다 차 있어 그대로")
        print("엑셀 반영: " + " · ".join(parts))
        print("   🟩 초록 = 자동 입력 · 🟨 노랑 = 확인 필요(제형·표시 클레임 등)")
        print("   ⚠️ verified_by_owner 는 false 로 둡니다 — 전성분을 눈으로 대조하신 뒤 true 로.")


if __name__ == "__main__":
    main()
