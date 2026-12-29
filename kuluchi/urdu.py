"""Urdu in its two kinds of letters.

Kuluchi's voice can only read Urdu that is written in Devanagari, the letters of
Hindi, so that is how Claude writes what he says in Urdu. You read Urdu in Urdu
letters, and his ears write those too. This turns the one into the other:

    in_urdu_letters("जी, मौसम अच्छा है।")  ->  "جی، موسم اچھا ہے۔"    for the window, and to recognise his own voice
    for_the_voice("ہاں، 25 لوگ")            ->  "हाँ, पच्चीस लोग"       in case Claude slips

Devanagari says how a word sounds, not how Urdu spells it: "सही" is صحیح. So
words are looked up in urdu_words.txt, a list made from Wiktionary and wordfreq
(CC BY-SA 4.0). The few that aren't there are spelled by rule, or like a common
Urdu word that sounds the same.
"""

from __future__ import annotations

import functools
import re
import unicodedata
from datetime import datetime
from itertools import islice
from pathlib import Path

_DOT, _JOIN = "\u093c", "\u094d"  # the dot under a letter, and the sign that joins two consonants
_HINDI = "\u0900-\u0963\u0970-\u097f"
_ARABIC = "\u0620-\u065f\u066e-\u06d3\u06d5-\u06dc\u06ee\u06ef\u06fa-\u06ff\u0750-\u077f"
_LETTERS = re.compile(f"[{_HINDI}{_ARABIC}]")
_WORD = re.compile(f"[{_HINDI}{_ARABIC}]+")

_CONSONANTS = {
    "क": "ک", "ख": "کھ", "ग": "گ", "घ": "گھ", "ङ": "ن", "च": "چ", "छ": "چھ", "ज": "ج", "झ": "جھ", "ञ": "ن",
    "ट": "ٹ", "ठ": "ٹھ", "ड": "ڈ", "ढ": "ڈھ", "ण": "ن", "त": "ت", "थ": "تھ", "द": "د", "ध": "دھ", "न": "ن",
    "प": "پ", "फ": "پھ", "ब": "ب", "भ": "بھ", "म": "م", "य": "ی", "र": "ر", "ल": "ل", "व": "و",
    "श": "ش", "ष": "ش", "स": "س", "ह": "ہ",
    "क़": "ق", "ख़": "خ", "ग़": "غ", "ज़": "ز", "झ़": "ژ", "ड़": "ڑ", "ढ़": "ڑھ", "फ़": "ف",
}  # fmt: skip
_CONSONANTS = {unicodedata.normalize("NFD", hindi): urdu for hindi, urdu in _CONSONANTS.items()}
_FIRST_VOWELS = {
    "अ": "ا", "आ": "آ", "इ": "ا", "ई": "ای", "उ": "ا", "ऊ": "او", "ए": "ای", "ऐ": "ای", "ओ": "او", "औ": "او",
    "ऑ": "آ", "ऋ": "ر", "ऍ": "ای",
}  # fmt: skip
_VOWEL_SIGNS = {
    "ा": "ا", "ि": "", "ी": "ی", "ु": "", "ू": "و", "े": "ی", "ै": "ی", "ो": "و", "ौ": "و", "ॉ": "ا", "ॅ": "ی", "ृ": "ر",
}  # fmt: skip


def is_urdu(text: str) -> bool:
    """Is there any Urdu in it, in either kind of letters?"""
    return bool(_LETTERS.search(text))


# ---- Devanagari to Urdu letters ----


@functools.cache
def _tables() -> tuple[dict[str, str], dict[str, str]]:
    """How Hindi words are spelled in Urdu, the most common ones first; and more Urdu words by their sound."""
    lines = Path(__file__).with_name("urdu_words.txt").read_text(encoding="utf-8").splitlines()
    spellings = dict(line.split("\t") for line in lines if "\t" in line)
    return spellings, {_sound(line): line for line in lines if "\t" not in line}


@functools.cache
def common_words() -> frozenset[str]:
    """The two thousand or so that make up most of what is said in Urdu."""
    return frozenset(word for spelled in islice(_tables()[0].values(), 2300) for word in spelled.split())


def _sound(word: str) -> str:
    """The same for words that sound the same: Urdu has four letters for z, three for s and two for t and h."""
    word = re.sub("(?<=[وی])ع$", "", re.sub("(?<=.)ع?ہ$", "ا", re.sub("^عا", "آ", word)))
    return word.translate(str.maketrans("صثذضظطحع", "سسزززتہا"))


def in_urdu_letters(text: str) -> str:
    if not is_urdu(text):
        return text
    text = unicodedata.normalize("NFD", text).replace("\u200c", "").replace("\u200d", "").replace("ँ", "ं")
    text = re.sub(f"(?<=[{_HINDI}])-ए[- ](?=[{_HINDI}])", " ", text)  # वज़ीर-ए-आज़म, وزیر اعظم
    text = re.sub(f"(?<=[{_HINDI}])-ओ[- ](?=[{_HINDI}])", " و ", text)  # आब-ओ-हवा, آب و ہوا
    text = re.sub(f"(?<=[{_HINDI}])-उल-(?=[{_HINDI}])", " अल ", text)  # ईद-उल-फ़ित्र, عید الفطر
    text = re.sub(f"(?<=[{_HINDI}])-ब-(?=[{_HINDI}])", " ब", text)  # रोज़-ब-रोज़, روز بروز
    text = re.sub(f"(?<=[{_HINDI}])-(?=[{_HINDI}])", " ", text)  # खाना-पीना
    text = _WORD.sub(lambda word: _spelled(word[0]), text)
    text = re.sub(rf"(?<![{_ARABIC}])(ال|عبدال) (?=[{_ARABIC}])", r"\1", text)
    text = text.replace("السلام و علیکم", "السلام علیکم").replace("دار الحکومت", "دارالحکومت")
    text = re.sub(rf"(?<=[{_ARABIC}])\.(?!\w)", "۔", text)
    return unicodedata.normalize("NFC", text.translate(str.maketrans("।?,;", "۔؟،؛")))


def _spelled(word: str) -> str:
    if not re.search(f"[{_HINDI}]", word):
        return word
    if re.search(f"[{_ARABIC}]", word):  # half and half
        return re.sub(f"[{_HINDI}]+", lambda part: _by_rule(part[0]), word)
    return " ".join(_looked_up(part) or _by_ear(part) for part in _parts(word))


def _looked_up(word: str) -> str:
    """The spelling in the table. A dot too many or too few doesn't matter."""
    spellings, _ = _tables()
    return spellings.get(word) or spellings.get(word.replace(_DOT, ""), "")


def _by_ear(word: str) -> str:
    spelled = _by_rule(word)
    if len(spelled) < 3 or re.search("[ऑॉऍॅ]", word):  # too short to tell, or English
        return spelled
    return _tables()[1].get(_sound(spelled), spelled)


# Hindi joins some words that Urdu writes apart: करूंगा is کروں گا, and घरवाले is گھر والے.
_FUTURE = re.compile(r"(.*(?:[ूेोऊएओ]|[ूेोऊएओ]ं))(गा|गी|गे)")
_ENDINGS = "का की के को से में पर ने तक कर वाला वाली वाले".split()


def _parts(word: str) -> list[str]:
    if _looked_up(word):
        return [word]
    if match := _FUTURE.fullmatch(word):
        return [match[1], match[2]]
    for ending in _ENDINGS:
        start = word.removesuffix(ending)
        if start != word and len(start) > 1 and start[-1] != _JOIN and _looked_up(start):
            return [start, ending]
    return [word]


def _by_rule(word: str) -> str:
    word = re.sub("(?<=.)[ेो](?=ह[क-ह])", "", re.sub("^ए(?=ह[क-ह])", "अ", word))  # these are short, and not written: मेहनत, محنت
    word = re.sub("ाव$", "ाओ", word)  # बचाव, بچاؤ
    word = re.sub("[िी]यर$", "ीइर", re.sub(f"(?<={_JOIN}व)ि(?=.)", "इ", word))  # करियर, کریئر, and स्विच, سوئچ
    letters = re.findall(f".{_DOT}?", word)
    out: list[str] = []
    for i, letter in enumerate(letters):
        first, last, before = i == 0, i == len(letters) - 1, letters[i - 1] if i else ""
        if letter in _CONSONANTS:
            urdu = _CONSONANTS[letter]
            if before == _JOIN and i > 1 and _CONSONANTS.get(letters[i - 2]) == urdu.rstrip("ھ"):
                out[-1] = ""  # a doubled letter is written once: अच्छा, اچھا
            out.append(urdu)
        elif letter in _VOWEL_SIGNS:
            if last and before == "य" and letter in "ीे" and i > 1 and letters[i - 2] in {"ा", "आ", *_CONSONANTS}:
                out[-1] = "ئ"  # गयी, गये
            if last and letter in "ेै":
                out.append("ے")
            elif last and i > 1 and letter in "िु":
                out.append("ی" if letter == "ि" else "و")
            elif letter == "ु" and letters[i + 1 : i + 2] and letters[i + 1] in _FIRST_VOWELS:  # पहलुओं, پہلوؤں
                out.append("و")
            else:
                out.append(_VOWEL_SIGNS[letter])
        elif letter in _FIRST_VOWELS:
            if first:
                out.append("اے" if last and letter in "एऐ" else _FIRST_VOWELS[letter])
            elif letter in "इई":  # भाई, بھائی
                out.append("ئی" if letter == "ई" else "ئ")
            elif letter in "एऐ":  # जाए is جائے, but लिए is لیے
                out.append(("ی" if before in {"ि", "इ"} else "ئ") + ("ے" if last else "ی"))
            elif letter in "उऊओऔ":  # जाओ is جاؤ, but जियो is جیو
                out.append("ؤ" if before in {"ा", "आ", "ो", "ू", "ु"} else "و")
            else:
                out.append("ا" if letter in "अआ" else _FIRST_VOWELS[letter])
        elif letter in "ंँ":
            out.append("ں" if last else "ن")
        elif letter == "ः":
            out.append("ہ" if last else "")
    if letters[-2:] == ["ी", "य"]:
        out[-1] = "ہ"
    return "".join(out)


# His ears sometimes slip into the other kind of letters in the middle of a word: "کrوم" is meant to be "کروم".
_HALF_LATIN = re.compile(rf"\S*(?:[{_ARABIC}][A-Za-z]|[A-Za-z][{_ARABIC}])\S*")
_LATIN = dict(zip("abcdefghijklmnopqrstuvwxyz", "ا ب ک ڈ ے ف گ ہ ی ج ک ل م ن و پ ق ر س ٹ و و و کس ی ز".split()))


def whole_words(text: str) -> str:
    text = _HALF_LATIN.sub(lambda word: "".join(_LATIN.get(letter.lower(), letter) for letter in word[0]), text)
    return re.sub(rf"ے(?=[{_ARABIC}])", "ی", text)  # this letter only ever comes last


# ---- what the voice reads ----

_UNITS = """सिफ़र एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस बीस इक्कीस बाईस तेईस
चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस चालीस इकतालीस बयालीस तैंतालीस
चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरपन चव्वन पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ इकसठ बासठ तिरसठ
चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उनासी अस्सी इक्यासी बयासी तिरासी
चौरासी पचासी छियासी सतासी अठासी नवासी नव्वे इक्यानवे बानवे तिरानवे चौरानवे पचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे""".split()
_SCALES = ((10**9, "अरब"), (10**7, "करोड़"), (10**5, "लाख"), (1000, "हज़ार"), (100, "सौ"))


def number(n: int) -> str:
    """A whole number in words."""
    if n < 100:
        return _UNITS[n]
    if 1100 <= n < 2000:  # بارہ سو پچاس, and years: انیس سو سینتالیس
        rest = n % 100
        return f"{_UNITS[n // 100]} सौ" + (f" {_UNITS[rest]}" if rest else "")
    if n >= 10**11:
        return " ".join(_UNITS[int(digit)] for digit in str(n))
    size, name = next(scale for scale in _SCALES if n >= scale[0])
    return f"{number(n // size)} {name}" + (f" {number(n % size)}" if n % size else "")


def clock(hour: int, minute: int) -> str:
    """The time the way people say it, without "o'clock": 4:45 is "a quarter to five"."""
    hour = (hour - 1) % 12 + 1
    if minute == 30:
        return {1: "डेढ़", 2: "ढाई"}.get(hour, f"साढ़े {_UNITS[hour]}")
    if minute == 45:
        return "पौन" if hour == 12 else f"पौने {_UNITS[hour % 12 + 1]}"
    if minute == 15:
        return "सवा" if hour == 1 else f"सवा {_UNITS[hour]}"
    return _UNITS[hour] + (f" बज कर {_UNITS[minute]} मिनट" if minute else "")


def time_of_day(when: datetime) -> str:
    part = "रात" if when.hour < 4 or when.hour >= 19 else "सुबह" if when.hour < 12 else "दोपहर" if when.hour < 16 else "शाम"
    exact = when.minute % 15 != 0
    return f"{part} {clock(when.hour, when.minute)} {'पर' if exact else 'बजे'}"


def weekday(when: datetime) -> str:
    """The day, in the form that goes with "on"."""
    return ("पीर", "मंगल", "बुध", "जुमेरात", "जुमे", "हफ़्ते", "इतवार")[when.weekday()]


def for_the_voice(text: str) -> str:
    """Makes sure that the voice can read it: only Devanagari and Latin letters, and numbers as words."""
    # Numbers in names are said in English: Windows 11, K2, 4G.
    text = re.sub(r"(\b[A-Z]\w* |[A-Za-z]-?)(\d+)(?![\d:]|[.,]\d)", lambda m: f"{m[1].rstrip(' -')} {_in_english(m[2])}", text)
    text = re.sub(r"\b(\d+)(?=[A-Z])", lambda m: f"{_in_english(m[1])} ", text)
    text = re.sub(r"(\d{1,2}):(\d\d)(?!\d)", _time_in_words, text)
    text = re.sub(r"(?<![\d.])\d[\d,]*(?:\.\d+)?", _number_in_words, text)
    text = _WORD.sub(lambda word: _in_devanagari(word[0]) if re.search(f"[{_ARABIC}]", word[0]) else word[0], text)
    return text.translate(str.maketrans("۔؟،؛٪", "।?,;%"))


_ENGLISH = """zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen
eighteen nineteen""".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()


def _in_english(digits: str) -> str:
    n = int(digits)
    if n < 20:
        return _ENGLISH[n]
    if n < 100:
        return _TENS[n // 10 - 2] + (f" {_ENGLISH[n % 10]}" if n % 10 else "")
    return " ".join(_ENGLISH[int(digit)] for digit in digits)


def _time_in_words(match: re.Match[str]) -> str:
    hour, minute = int(match[1]), int(match[2])
    return clock(hour, minute) if hour < 24 and minute < 60 else match[0]


def _number_in_words(match: re.Match[str]) -> str:
    whole, _, part = match[0].replace(",", "").partition(".")
    words, part = number(int(whole)), part.rstrip("0")
    if not part:
        return words
    if part == "5":  # two and a half has a word of its own
        return {0: "आधा", 1: "डेढ़", 2: "ढाई"}.get(int(whole), f"साढ़े {words}")
    return f"{words} पॉइंट {' '.join(_UNITS[int(digit)] for digit in part)}"


@functools.cache
def _table_back() -> dict[str, str]:
    back: dict[str, str] = {}
    for hindi, urdu in _tables()[0].items():
        back.setdefault(_same_letters(urdu), hindi)
    return back


def _same_letters(word: str) -> str:
    """One way of writing for letters that look the same but are stored differently."""
    word = unicodedata.normalize("NFC", word).translate(str.maketrans("يىكهةأإ", "ییکہہاا"))
    return re.sub("[\u064b-\u065f\u0670\u200c]", "", word)


_BACK = {urdu: hindi for hindi, urdu in reversed(_CONSONANTS.items())} | {
    "ث": "स", "ص": "स", "ح": "ह", "ذ": "ज़", "ض": "ज़", "ظ": "ज़", "ط": "त", "ع": "", "ا": "ा", "آ": "आ", "و": "ो", "ؤ": "ओ",
    "ی": "ी", "ے": "े", "ئ": "इ", "ں": "ं", "ء": "", "ھ": "ह",
}  # fmt: skip


def _in_devanagari(word: str) -> str:
    urdu = _same_letters(_spelled(unicodedata.normalize("NFD", word)))
    if found := _table_back().get(urdu):
        return found
    # Urdu doesn't write short vowels, so this is only roughly how it sounds.
    out = "".join(_BACK.get(letter, "") for letter in re.findall(".ھ?", urdu))
    return re.sub("^[ािीुूेैोौ]", lambda sign: {"ा": "अ", "ी": "य", "ो": "व", "े": "ए"}.get(sign[0], ""), out)
